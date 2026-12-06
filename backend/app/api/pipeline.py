import json

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from loguru import logger
from starlette.concurrency import iterate_in_threadpool

from ..core.config import settings
from ..core.schemas import (
    ArchiveReport,
    ExtractAssetsRequest,
    ExtractAssetsResponse,
    NovelPipelineRequest,
    NovelPipelineResponse,
    ProgressEvent,
    SkillCatalogResponse,
    SkillInfo,
    VideoPromptRequest,
    VideoPromptResponse,
    chapter_output,
)
from ..generation import video_prompts
from ..generation.archive import archive_novel
from ..generation.chapter_titles import normalize_chapter_title
from ..generation.graph import PROGRESS, run_novel_pipeline, stream_novel_pipeline
from ..generation.llm import extract_assets
from ..knowledge.skills import catalog, load_all
from ..observability.logging import get_request_id, new_request_id

router = APIRouter(prefix="/api/pipeline", tags=["pipeline"])


def _run_id() -> str:
    """中间件入口已 set run_id；直接调路由函数的单测没有中间件，这里兜底生成。"""
    run_id = get_request_id()
    return new_request_id() if run_id == "-" else run_id


@router.get("/skills", response_model=SkillCatalogResponse)
def list_skills(categories: str | None = None):
    """技能菜单：只有元数据，不含正文。

    前端用它渲染多选；等阶段 03 接上 Function Calling，同一份菜单可以直接给模型
    做「自己决定加载哪个技能」的选项。categories 支持逗号分隔过滤，如 characters,scenes。
    """
    wanted = (
        {item.strip() for item in categories.split(",") if item.strip()} if categories else None
    )
    _, errors = load_all()
    return SkillCatalogResponse(
        skills=[SkillInfo(**item) for item in catalog(wanted)],
        errors=list(errors),
    )


@router.post("/generate", response_model=ExtractAssetsResponse)
@router.post("/extract-assets", response_model=ExtractAssetsResponse, deprecated=True)
def run(req: ExtractAssetsRequest):
    """章节 → 五类文生文产出：角色 / 角色道具 / 场景 / 站位 / 15s 分镜组表。

    `/generate` 是语义正确的主路径；`/extract-assets` 保留为兼容别名（老前端不用改）。
    一次请求内部按依赖顺序跑两段：盘资产 → 带着已定稿资产写站位与分镜。

    异常映射（400 / 500）由 `api/errors.py` 统一注册，这里只管业务。
    """
    run_id = _run_id()
    result = extract_assets(
        req.chapter,
        character_hint=req.character_hint,
        prop_hint=req.prop_hint,
        scene_hint=req.scene_hint,
        mode=req.mode,
        skills=req.skills,
        max_groups=req.max_groups,
        target_duration=req.target_duration,
        assets=req.assets,
        scene_filter=req.scene_filter,
    )

    pkg = result.package
    # INFO 摘要：一次请求的产出计数、token、耗时；不含章节原文与补充要求正文。
    logger.bind(
        event="generation_done",
        status=200,
        mode=result.mode,
        mock=result.mock,
        llm_calls=result.llm_calls,
        latency_ms=result.latency_ms,
        characters=len(pkg.characters),
        props=len(pkg.props),
        scenes=len(pkg.scenes),
        storyboards=len(pkg.storyboards),
        injection_warning=bool(result.injection_warning),
        gate_issues=len(result.gate_issues),
        skills_loaded=len(result.skills_loaded),
    ).info("generation done")
    return ExtractAssetsResponse(
        run_id=run_id,
        model=settings.model,
        mock=result.mock,
        characters=pkg.characters,
        props=pkg.props,
        scenes=pkg.scenes,
        blockings=pkg.blockings,
        storyboards=pkg.storyboards,
        latency_ms=result.latency_ms,
        prompt_version=result.prompt_version,
        mode=result.mode,
        llm_calls=result.llm_calls,
        hints_used=result.hints_used,
        injection_warning=result.injection_warning,
        skills_loaded=result.skills_loaded,
        skills_skipped=result.skills_skipped,
        skills_refs_expanded=result.skills_refs_expanded,
        skills_refs_skipped=result.skills_refs_skipped,
        stages=result.stages,
        gate_issues=result.gate_issues,
        total_groups_estimated=result.total_groups_estimated,
        truncated=result.truncated,
    )


def _novel_params(req: NovelPipelineRequest) -> dict:
    """多章请求 → 图表参数；老端点与流式端点共用，避免两处漂移。"""
    return {
        "character_hint": req.character_hint,
        "prop_hint": req.prop_hint,
        "scene_hint": req.scene_hint,
        "mode": req.mode,
        "target_duration": req.target_duration,
        "max_groups": req.max_groups,
        "skills": list(req.skills),
        "scene_filter": list(req.scene_filter),
    }


def _novel_chapters(req: NovelPipelineRequest) -> tuple[list[dict] | None, list[str]]:
    """结构化章节 → 图输入，同时返回 warnings。

    `chapters` 非空时忽略 `content`——但不能静默丢弃：用户可能两种输入都填了，
    悄悄用其中一份会让他以为另一份生效了。所以回一条 warning，前端能展示出来。

    标题在这里规范化（纯名字 → 「第二章：雨夜来客」），正文**逐字原样**透传。
    """
    if not req.chapters:
        return None, []
    items = [
        {"title": normalize_chapter_title(chapter.title, i + 1), "content": chapter.content}
        for i, chapter in enumerate(req.chapters)
    ]
    warnings = []
    if req.content.strip():
        warnings.append("已忽略 content：chapters 非空时以结构化章节为准")
    return items, warnings


def _archive_final(final: dict, run_id: str) -> ArchiveReport:
    """归档副作用：任何异常都只回告，不回滚生成、不抛 500。"""
    try:
        return archive_novel(final)
    except Exception as exc:  # noqa: BLE001 - 归档是副作用，任何异常都不该拖垮已成功的生成
        return ArchiveReport(
            root="", novel_dir="", errors=[f"归档异常：{type(exc).__name__}: {exc}"]
        )


def _build_novel_response(
    final: dict, report: ArchiveReport, run_id: str, warnings: list[str] | None = None
) -> NovelPipelineResponse:
    """final + 归档报告 → 响应契约；两条端点共用同一份组装逻辑。"""
    if report.errors:
        logger.bind(event="archive_degraded", run_id=run_id, errors=report.errors).warning(
            "asset archive partially failed"
        )
    logger.bind(
        event="novel_generation_done",
        status=200,
        novel_title_chars=len(final["novel_title"]),
        chapters=final["chapter_count"],
        llm_calls=final["total_llm_calls"],
        agent_calls=final["total_agent_calls"],
        latency_ms=final["total_latency_ms"],
        gate_issues=final["gate_issue_count"],
        archive_files=report.files_written,
    ).info("novel response ready")
    return NovelPipelineResponse(
        run_id=run_id,
        model=settings.model,
        mock=settings.mock or not settings.api_key,
        novel_title=final["novel_title"],
        chapter_count=final["chapter_count"],
        chapters=[chapter_output(item) for item in final["chapters"]],
        total_llm_calls=final["total_llm_calls"],
        total_agent_calls=final["total_agent_calls"],
        total_latency_ms=final["total_latency_ms"],
        total_characters=final["total_characters"],
        total_props=final["total_props"],
        total_scenes=final["total_scenes"],
        total_storyboards=final["total_storyboards"],
        injection_warning=final["injection_warning"],
        gate_issue_count=final["gate_issue_count"],
        warnings=list(warnings or []),
        archive=report,
    )


def _sse(event: str, payload) -> str:
    """一条 SSE 帧：event 名 + JSON data（ensure_ascii 便于中文直读）。"""
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


@router.post("/generate-novel", response_model=NovelPipelineResponse)
def run_novel(req: NovelPipelineRequest):
    """小说名 + 多章原文 → LangGraph 逐章编排 → 按章五类产出。

    章节边界由代码确定性识别并逐字回拼，模型不参与拆分；顺序由 StateGraph 的边决定，
    不在各节点里写「自约束」前置检查。旧的单章 `/generate` 保持不动。
    """
    run_id = _run_id()
    chapters, warnings = _novel_chapters(req)
    final = run_novel_pipeline(
        req.novel_title,
        req.content,
        _novel_params(req),
        run_id=run_id,
        chapters=chapters,
    )
    report = _archive_final(final, run_id)
    return _build_novel_response(final, report, run_id, warnings)


@router.post("/generate-novel/stream")
async def run_novel_stream(req: NovelPipelineRequest):
    """与 `/generate-novel` 结果完全相同，但用 SSE 逐阶段回报进度。

    事件顺序：若干 `progress`（阶段文案 + 步数）→ 一条 `done`（完整响应，与老端点同构）。
    异常走 `error` 事件而非断连。生成节点是同步的，用 starlette 线程池包装迭代器，
    避免阻塞事件循环；LangGraph 的进度事件依赖 contextvar，实测跨线程不丢失。
    """

    chapters, warnings = _novel_chapters(req)

    async def events():
        run_id = _run_id()
        try:
            final = None
            # 同步图在线程池里跑；iterate_in_threadpool 逐步产出 (kind, payload)。
            async for kind, payload in iterate_in_threadpool(
                stream_novel_pipeline(
                    req.novel_title,
                    req.content,
                    _novel_params(req),
                    run_id=run_id,
                    chapters=chapters,
                )
            ):
                if kind == "progress":
                    yield _sse("progress", ProgressEvent(**payload).model_dump())
                else:
                    final = payload

            if final is None:
                raise RuntimeError("生成图未返回最终结果")

            # 归档阶段在路由层（不在图节点内），单独报一条进度。
            yield _sse(
                "progress",
                ProgressEvent(phase="archive", text=PROGRESS["archive_start"], step=0, total=0).model_dump(),
            )
            report = _archive_final(final, run_id)
            response = _build_novel_response(final, report, run_id, warnings)
            yield _sse("done", response.model_dump(mode="json"))
        except Exception as exc:  # noqa: BLE001 - SSE 里用 error 事件回告，不能让连接无声断开
            logger.bind(event="novel_stream_error", run_id=run_id, error=str(exc)).exception(
                "novel stream failed"
            )
            yield _sse("error", {"message": f"{type(exc).__name__}: {exc}"})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/video-prompts", response_model=VideoPromptResponse)
def run_video_prompts(req: VideoPromptRequest):
    """S6：定稿分镜 → 视频提示词（`MOTION-...` + `GROUP-...`）。

    输入二选一：请求里带 `storyboards`（单章/调试），或按 `novel_title` + `chapter_title`
    回读归档的 `章节/<章节>/分镜.md`。资产同理：带 `assets` 或回读三类资产文档。

    本阶段是**编译器不是创作者**：起点/终点/时长/台词/参考图沿用分镜，只补动态化展开；
    `GROUP` 归组是纯函数（4–15s、同场次相邻、不重不漏），机检阻断即整份不落盘。
    """
    run_id = _run_id()
    storyboards = list(req.storyboards)
    assets = req.assets
    if not storyboards:
        if not (req.novel_title and req.chapter_title):
            raise ValueError("缺少 storyboards，也没有 novel_title + chapter_title 可回读分镜")
        storyboards = _load_storyboards(req.novel_title, req.chapter_title)
    if assets is None and req.novel_title:
        assets = video_prompts.load_assets_from_archive(None, req.novel_title)

    response = video_prompts.generate(
        storyboards,
        assets,
        options=video_prompts.CompileOptions(
            novel_title=req.novel_title,
            chapter_title=req.chapter_title,
            episode=req.episode,
            language=req.language,
            max_group_seconds=req.max_group_seconds,
            use_llm=req.use_llm,
            write=req.write,
        ),
        first_frames=req.first_frames,
        last_frames=req.last_frames,
        root=None,
    )
    logger.bind(
        event="video_prompts_done",
        run_id=run_id,
        novel=req.novel_title,
        chapter=req.chapter_title,
        motions=len(response.motions),
        groups=len(response.groups),
        written=response.written,
        issues=len(response.gate_issues),
        llm_calls=response.llm_calls,
    ).info("video prompts compiled")
    return response


def _load_storyboards(novel: str, chapter_title: str) -> list:
    """回读归档的 `章节/<章节>/分镜.md` 并解析成分镜组表。

    归档层写的是 `## G01 · 15.0s · 场景` + `### 镜 1 · 4.0s · 全景 / 平视` 这套人读格式，
    不是 `SHOT-...` 编号；M8 在这里桥接：解析后由编译层按集号合成 `SHOT-` / `MOTION-` 编号。
    """
    from ..generation.asset_store import read_document

    try:
        document = read_document(None, novel, f"章节/{chapter_title}/分镜.md")
    except Exception as exc:  # 归档缺失统一转成 400 业务错误
        raise ValueError(
            f"读不到 {novel}/章节/{chapter_title}/分镜.md：{exc}；请先完成 S4 分镜归档"
        ) from exc
    groups = video_prompts.parse_storyboard_markdown(document.body)
    if not groups:
        raise ValueError(f"{chapter_title} 的 分镜.md 里没有解析出任何分镜组，请检查归档格式")
    return groups
