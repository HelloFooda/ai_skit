"""出片编排（S7 视频分支）：preview → confirm → submit → poll → collect。

## 与出图编排的关系

闸门语义完全复用 `media/jobs.py`（指纹、确认码、submitted 核销、日额度、原子落盘），
本层只补视频特有的三件事：

1. **异步驱动**：`submit` 拿远端任务号后**立即 yield 一条进度**，然后每轮 `poll` 再 yield
   一次——SSE 连接始终是活的，不会像同步轮询那样阻塞到超时（PRD 5.4 / P0-3）。
2. **按秒计量**：额度与成本都按 `duration` 累计，落 `video` 模态桶，与图片额度互不影响。
3. **资损监控**：四类异常落 `trace.jsonl` 的 `event=video_alert`（M9-FR8）。

## 为什么轮询循环写在业务层而不是 provider 里

provider 只做"单次查询"这一件没有歧义的事；"多久查一次、查多久放弃、进度怎么报给前端"
是**产品决策**，属于业务层。写在 provider 里会让每家厂商各自实现一遍循环，
换厂商就得重新调超时参数，而且测试无法在不联网的情况下验证"超时后怎么办"。

## 幂等（资金底线①）

同指纹已成功出片就直接返回那条片子，**绝不重复提交**。这既是省钱，也是
"重跑只覆盖该 stage 产物"不变式的实现。

## 一条任务 = 一个 MOTION 或一个 GROUP

这是技能包 S7 的硬口径，也是本项目三条不变式之一。`entry_id` 就是那个 MOTION/GROUP id，
任务 id 由它稳定派生——同一条目重跑只更新状态，不产生新任务文件。
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from loguru import logger

from ..core.schemas import MediaVideoJob, MediaVideoRecord
from ..generation.asset_store import AssetNotFound, novel_dir
from ..generation.video_prompts import LocatedEntry, locate_entry
from ..generation.video_prompts import group_of as vp_group_of
from . import video_jobs as vjobs
from .contract import MediaError, MediaResult, PollState
from .providers.registry import build_video_provider
from .settings import settings
from .video_store import find_by_fingerprint, list_videos, save_video

#: 单次 `generate_stream` 里轮询的硬上限保护：即使 provider 一直说"还在跑"，
#: 也不能无限转。真正的时长上限由 `video_poll_timeout` 控制。
_MAX_POLL_ROUNDS = 1000


def resolve(
    root: str | Path | None,
    entry_id: str,
    *,
    novel: str = "",
    chapter: str = "",
) -> LocatedEntry:
    """定位条目并把正文逐字读回——**不重新生成、不润色**（M9-FR16）。

    找不到条目直接抛错：宁可在 preview 阶段挡住，也不要拿空提示词去花钱。

    `novel` + `chapter` 用来把查找范围钉死到一份文档（P-1）。`MOTION-...` / `GROUP-...`
    是章内编号，第1章与第2章会重号、不同小说也会重号；不限定范围就会拿到别的章的正文，
    产出的片子正文与时长来自不同章节。
    """
    located = locate_entry(root, entry_id, novel=novel, chapter=chapter)
    if located is None:
        where = f"{novel}/{chapter}" if novel or chapter else "全库"
        raise ValueError(f"未找到视频提示词条目：{entry_id}（查找范围：{where}）")
    if not located.body.strip():
        raise ValueError(f"条目 {entry_id} 的可复制提示词为空，无法投产")
    return located


def _refs_for(
    root: str | Path | None,
    entry_id: str,
    *,
    novel: str = "",
    first_frame_id: str = "",
    last_frame_id: str = "",
    reference_audio: str = "",
) -> tuple[list[Any], str, str]:
    """按已落盘素材解析参考绑定：首帧 / 尾帧 / 参考音频。

    三条硬规则（都是技能包红线，不在 provider 侧判断）：

    - 挂尾帧必同时挂首帧（`SHT-25`）：只给尾帧说明用户漏了起点，直接拒绝；
    - 参考音频必须是**真实样音文件**（M9-FR15），不允许拿文字描述顶替；
    - 首帧/尾帧取同条目已落盘图片 id，经 store 校验，不信任前端传来的路径。
    """
    from .contract import MediaRef
    from .store import resolve_reference_image

    refs: list[Any] = []
    first_path = ""
    last_path = ""
    if last_frame_id and not first_frame_id:
        raise ValueError("挂结束帧必须同时挂起始帧（SHT-25）；请补起始帧或去掉结束帧")
    if first_frame_id:
        # 首帧/尾帧是**资产设定图**（IMG-... 出的图），按 image_id 解析；
        # 图片属于哪个 prompt_id 由调用方给，这里只做路径与归属校验。
        path, _record = resolve_reference_image(root, first_frame_id, prompt_id=entry_id)
        refs.append(MediaRef(role="first_frame", path=path, label=first_frame_id))
        first_path = str(path)
    if last_frame_id:
        path, _record = resolve_reference_image(root, last_frame_id, prompt_id=entry_id)
        refs.append(MediaRef(role="last_frame", path=path, label=last_frame_id))
        last_path = str(path)
    if reference_audio:
        audio = _resolve_audio(root, reference_audio, novel=novel)
        refs.append(MediaRef(role="reference_audio", path=audio, label=audio.name))
    return refs, first_path, last_path


#: 参考音频后缀白名单。只认真实音频容器——`.md` / `.txt` 这类"拿文字顶替样音"的做法
#: 在技能包里是明令禁止的（AST-09），要在绑定期就挡住，不能等厂商返回错误。
AUDIO_SUFFIXES = frozenset({".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"})


def _resolve_audio(
    root: str | Path | None, reference_audio: str, *, novel: str = ""
) -> Path:
    """解析参考音频：必须落在**本小说资产目录内**，且是白名单音频后缀（P-7）。

    原来的实现只判 `is_file()`，于是 `/etc/hosts`、`backend/pyproject.toml` 都能被绑进
    指纹并送去厂商——既越过资产边界（可能把无关文件外发），也让"参考音频路径越界
    拒绝绑定"这条承诺落空。这里把范围钉死在小说目录内。
    """
    audio = Path(reference_audio).expanduser()
    if not audio.is_file():
        raise ValueError(
            f"参考音频不存在：{reference_audio}（必须是真实样音，不接受文字描述）"
        )
    if audio.suffix.lower() not in AUDIO_SUFFIXES:
        raise ValueError(
            f"参考音频后缀不支持：{audio.suffix or '(无)'}；"
            f"只接受 {'/'.join(sorted(AUDIO_SUFFIXES))}"
        )
    if not novel:
        # 拿不到小说名就无从限定范围：宁可拒绝，也不放任任意路径外发。
        raise ValueError("绑定参考音频时必须指定小说，才能校验文件是否在资产目录内")
    try:
        base = novel_dir(root, novel).resolve()
    except (AssetNotFound, OSError) as exc:
        raise ValueError(f"小说「{novel}」资产目录不可用，无法校验参考音频：{exc}") from exc
    resolved = audio.resolve()
    if not resolved.is_relative_to(base):
        raise ValueError(
            f"参考音频必须放在小说资产目录内（{base}），收到目录外路径：{reference_audio}"
        )
    return resolved


def preview(
    root: str | Path | None,
    entry_id: str,
    *,
    novel: str = "",
    chapter: str = "",
    duration: int | None = None,
    seed: int | None = None,
    first_frame_id: str = "",
    last_frame_id: str = "",
    reference_audio: str = "",
) -> dict[str, Any]:
    """算账不花钱：算指纹、给确认码、报能力缺口与今日视频额度。

    时长缺省取条目自身时长（S6 编译时已按分镜定长），但**允许显式覆盖**——
    覆盖后进指纹，所以是"新账"，旧确认码自动失效。
    """
    located = resolve(root, entry_id, novel=novel, chapter=chapter)
    provider = build_video_provider()
    bounds = provider.capabilities.duration_range or settings.video_duration_bounds
    if duration is None:
        duration = located.duration or int(bounds[0])
    # 先校验再落 int：若先 int()，8.5 会被静默截成 8，绕过整数秒闸门（M9-FR9）。
    try:
        duration = vjobs.check_duration(duration, (int(bounds[0]), int(bounds[1])))
    except vjobs.VideoDurationInvalid as exc:
        # 碎片镜（<4s）是 S6 的合法产物，但单条不能投产——它只能通过 GROUP 合生。
        # 报错必须指出这条出路，否则用户会去改分镜（改错地方）。
        if duration < int(bounds[0]):
            group = vp_group_of(root, entry_id, chapter=located.chapter)
            if group:
                raise vjobs.VideoDurationInvalid(
                    f"{entry_id} 时长 {duration}s 低于单条下限 {int(bounds[0])}s，"
                    f"不能独立投产；它属于 {group}，请对该 GROUP 投产"
                ) from exc
        raise

    _, video_dir = vjobs.video_dir_for(root, entry_id, chapter=located.chapter)
    refs, first_path, last_path = _refs_for(
        root,
        entry_id,
        novel=located.novel,
        first_frame_id=first_frame_id,
        last_frame_id=last_frame_id,
        reference_audio=reference_audio,
    )

    job = vjobs.build_video_job(
        novel=located.novel,
        chapter=located.chapter,
        entry_id=entry_id,
        kind=located.kind,
        prompt_id=located.entry_id,
        title=located.title,
        body=located.body,
        provider=provider.name,
        model=provider.model,
        duration=duration,
        ratio=settings.video_ratio,
        seed=seed,
        refs=refs,
        first_frame_id=first_frame_id,
        last_frame_id=last_frame_id,
        motion_id=entry_id if located.kind == "MOTION" else "",
        group_id=entry_id if located.kind == "GROUP" else "",
        output_dir=str(video_dir),
    )
    previous = vjobs.load_video_job(root, job.novel, job.job_id)
    # 已有同指纹的完成记录 → 直接把状态带过来，前端可以显示"无需重跑"。
    if previous and previous.fingerprint == job.fingerprint and previous.state in {
        "done",
        "collected",
    }:
        job = previous
    else:
        vjobs.save_video_job(root, job)

    request = vjobs.to_video_request(job, located.body)
    issues = provider.capabilities.problems(request)
    usage = vjobs.video_usage(root)
    cached = find_by_fingerprint(
        root, job.novel, entry_id=entry_id, fingerprint=job.fingerprint
    )
    estimate = (
        round(settings.cost_per_second * duration, 4) if settings.cost_per_second else None
    )
    # 额度是本地预检：超限只报 blocking，**不核销**确认码。
    # 比的是**秒**不是提交次数（P-2 / M9-FR10）：额度配置本身就是秒数，拿次数去比
    # 会让 preview 说"能交、还剩 77 秒"，而提交时被 check_video_quota 熔断。
    if usage["quota"] and usage["seconds"] + duration > usage["quota"]:
        remaining = max(usage["quota"] - usage["seconds"], 0)
        issues.append(
            f"今日视频额度剩余 {remaining} 秒，本条约 {duration} 秒，提交会被熔断"
        )

    logger.bind(
        event="video.preview",
        job_id=job.job_id,
        entry_id=entry_id,
        duration=duration,
        est_cost=estimate,
    ).info("video preview")

    return {
        "job_id": job.job_id,
        "novel": job.novel,
        "entry_id": entry_id,
        "kind": located.kind,
        "chapter": located.chapter,
        "video_id": located.video_id,
        "title": located.title,
        "confirmation": job.confirmation,
        "fingerprint": job.fingerprint,
        "prompt_hash": job.prompt_hash,
        "prompt_chars": len(located.body),
        "provider": provider.name,
        "model": provider.model,
        "duration": duration,
        "duration_bounds": [int(bounds[0]), int(bounds[1])],
        "ratio": job.ratio,
        "seed": job.seed,
        "first_frame_id": first_frame_id,
        "last_frame_id": last_frame_id,
        "reference_audio": reference_audio,
        "first_frame": first_path,
        "last_frame": last_path,
        "state": job.state,
        "blocking": issues,
        "cost_estimate": estimate,
        "billing_unit": provider.capabilities.billing_unit,
        "allow_paid": settings.allow_paid,
        "quota": usage,
        "cached": cached.model_dump(mode="json") if cached else None,
        "videos": [item.model_dump(mode="json") for item in list_videos(root, job.novel)],
    }


def generate_stream(
    root: str | Path | None,
    entry_id: str,
    confirmation: str,
    *,
    novel: str = "",
    chapter: str = "",
) -> Iterator[tuple[str, dict[str, Any]]]:
    """提交出片，边等边报进度。产出 `(event, payload)` 供路由层包成 SSE。

    事件序列：`progress`(submit) → `progress`(polling)* → `media` → `done`；
    失败走 `error`。轮询每轮都 yield，所以连接不会长时间静默。

    `novel` + `chapter` 与 preview 保持一致，否则会读不到预览记录（job_id 含章节）。
    """
    located = resolve(root, entry_id, novel=novel, chapter=chapter)
    provider = build_video_provider()
    novel = located.novel

    job = vjobs.load_video_job(
        root, novel, vjobs.video_job_id_for(novel, located.chapter, entry_id)
    )
    if job is None:
        raise ValueError("没有预览记录，请先预览再确认")

    # 正文/参数可能在上次预览后被改过：指纹重算，旧确认码自然失效。
    fresh = vjobs.build_video_job(
        novel=novel,
        chapter=located.chapter,
        entry_id=entry_id,
        kind=located.kind,
        prompt_id=located.entry_id,
        title=located.title,
        body=located.body,
        provider=provider.name,
        model=provider.model,
        duration=job.duration,
        ratio=job.ratio,
        seed=job.seed,
        refs=vjobs.refs_from_job(job),
        first_frame_id=job.first_frame_id,
        last_frame_id=job.last_frame_id,
        motion_id=job.motion_id,
        group_id=job.group_id,
        output_dir=job.output_dir,
    )
    vjobs.check_confirmation(fresh, confirmation)

    # 幂等：同指纹已成功出片，直接返回，不再提交（资金底线①）。
    cached = find_by_fingerprint(root, novel, entry_id=entry_id, fingerprint=fresh.fingerprint)
    if cached is not None:
        yield (
            "progress",
            {
                "phase": "cache",
                "text": "命中同指纹的已有片子，未重新提交",
                "step": 1,
                "total": 3,
            },
        )
        yield ("media", cached.model_dump(mode="json"))
        yield ("done", {"cached": True, "video": cached.model_dump(mode="json")})
        return

    # 零/负时长是资损信号：按秒计费算不出账，先告警再拒绝。
    if vjobs.zero_duration_alert(root, novel, job_id=fresh.job_id, duration=fresh.duration):
        raise ValueError(f"时长非法：{fresh.duration}")

    request = vjobs.to_video_request(fresh, located.body)
    issues = provider.capabilities.problems(request)
    if issues:
        raise ValueError("；".join(issues))

    # 额度是本地闸门：超限时**不核销**确认码。
    vjobs.check_video_quota(root, need=fresh.duration)

    # 重复提交告警：同指纹已经在跑/已完成，再提交一次就是重复扣费。
    if job.fingerprint == fresh.fingerprint and job.state in {
        "submitted",
        "polling",
        "done",
        "collected",
    }:
        vjobs.duplicate_submit_alert(root, novel, job)

    yield (
        "progress",
        {
            "phase": "submit",
            "text": f"提交给 {provider.name} / {provider.model}（{fresh.duration}s）",
            "step": 1,
            "total": 3,
        },
    )

    started = time.monotonic()
    provider_job_id = ""
    result: MediaResult | None = None
    error: MediaError | None = None
    try:
        if getattr(provider.capabilities, "async_submit", False):
            provider_job_id = provider.submit(request, out_dir=Path(fresh.output_dir))  # type: ignore[attr-defined]
            # 请求已发出 → 核销确认码，记远端任务号（断线后靠它 collect）。
            fresh = vjobs.mark_video_submitted(
                root, fresh, provider_job_id=provider_job_id, previous=job
            )
            # 按秒计费：提交即计一次，秒数按本条时长累计（M9-FR10）。
            vjobs.record_video_usage(root, seconds=fresh.duration)
            yield (
                "progress",
                {
                    "phase": "submitted",
                    "text": f"已提交，远端任务 {provider_job_id}，开始轮询",
                    "step": 2,
                    "total": 3,
                },
            )
            for round_no in range(_MAX_POLL_ROUNDS):
                if time.monotonic() - started > settings.video_poll_timeout:
                    error = MediaError(
                        f"轮询超时（{settings.video_poll_timeout:.0f}s），可稍后用 collect 取回",
                        category="timeout",
                        retryable=True,
                        submitted=True,
                    )
                    break
                state: PollState = provider.poll(  # type: ignore[attr-defined]
                    provider_job_id, request, out_dir=Path(fresh.output_dir)
                )
                if state.done:
                    result = state.result
                    error = state.error
                    break
                fresh = vjobs.mark_video_polling(
                    root,
                    fresh,
                    progress=state.progress or _elapsed_progress(started),
                    remote_state=state.state,
                )
                yield (
                    "progress",
                    {
                        "phase": "polling",
                        "text": f"轮询中（{state.state or 'polling'}）第 {round_no + 1} 次",
                        "step": 2,
                        "total": 3,
                        "progress": fresh.progress,
                    },
                )
                time.sleep(max(0.0, settings.video_poll_interval))
        else:
            # 同步 provider（如 fixture 的同步兜底）：直接跑完，但同样核销与计量。
            provider_job_id = ""
            fresh = vjobs.mark_video_submitted(root, fresh, previous=job)
            vjobs.record_video_usage(root, seconds=fresh.duration)
            result = provider.generate(
                request, out_dir=Path(fresh.output_dir), handle=lambda _id: None
            )
    except MediaError as exc:
        error = exc
    except Exception as exc:  # noqa: BLE001 - 统一压成 failed，不能让 SSE 无声断开
        error = MediaError(
            f"{type(exc).__name__}: {exc}",
            category="provider_error",
            retryable=False,
            submitted=bool(provider_job_id),
        )

    latency = int((time.monotonic() - started) * 1000)
    if error is not None or result is None:
        payload = (
            error.as_public()
            if error is not None
            else MediaError("未取得产物", category="provider_error", submitted=True).as_public()
        )
        vjobs.mark_video_failed(
            root, fresh, payload, submitted=bool(provider_job_id), previous=job
        )
        logger.bind(
            event="video.failed",
            job_id=fresh.job_id,
            error_class=payload.get("category"),
        ).warning("video failed")
        yield ("error", payload)
        return

    yield ("progress", {"phase": "saving", "text": "落盘并登记清单", "step": 3, "total": 3})
    record = _persist(root, fresh, result)
    vjobs.mark_video_done(
        root,
        fresh,
        videos=[record.model_dump(mode="json")],
        provider_job_id=provider_job_id,
        cost=float(result.cost_estimate or 0.0),
        latency_ms=latency,
    )
    logger.bind(
        event="video.done",
        job_id=fresh.job_id,
        cost=result.cost_estimate,
        latency_ms=latency,
        bytes=record.bytes,
    ).info("video done")
    yield ("media", record.model_dump(mode="json"))
    yield ("done", {"cached": False, "video": record.model_dump(mode="json")})


def _elapsed_progress(started: float) -> int:
    """远端不报进度时按已等时长估算：最多到 90，剩下的 10 留给下载与落盘。"""
    elapsed = time.monotonic() - started
    span = max(1.0, settings.video_poll_timeout)
    return max(0, min(90, int(elapsed / span * 90)))


def _persist(
    root: str | Path | None, job: MediaVideoJob, result: MediaResult
) -> MediaVideoRecord:
    """把 provider 产物收进 `视频/`，写 sidecar，登记清单。"""
    if not result.assets:
        raise MediaError("provider 未返回任何产物", category="provider_error", submitted=True)
    asset = result.assets[0]
    return save_video(
        root,
        entry_id=job.entry_id,
        chapter=job.chapter,
        kind=job.kind,
        source=Path(asset.path),
        job=job.model_dump(mode="json"),
        provider_result={
            "mime": asset.mime,
            "width": asset.width,
            "height": asset.height,
            "usage": result.usage,
            "cost_estimate": result.cost_estimate,
            "latency_ms": result.latency_ms,
            "appended_suffix": result.appended_suffix,
            "meta": result.meta,
        },
        duration=job.duration,
        first_frame=job.first_frame_id,
        last_frame=job.last_frame_id,
    )


def collect(root: str | Path | None, novel: str, job_id: str) -> dict[str, Any]:
    """按 provider_job_id 取既有远端结果，**不重复计费**（资金底线② / M9-FR7）。

    落 `collected` 而不是 `done`：这条片子是远端先算完、我们事后取回的（M9-FR18）。
    """
    job = vjobs.load_video_job(root, novel, job_id)
    if job is None:
        raise vjobs.VideoJobNotFound(f"未找到视频任务：{job_id}")
    if not job.provider_job_id:
        raise ValueError("该任务没有 provider_job_id，无从收集；请先提交或直接重跑")
    if job.state in {"done", "collected"} and job.videos:
        # 已经收过了：直接回放，不再碰远端（避免重复下载与重复计费）。
        return {
            "job_id": job.job_id,
            "state": job.state,
            "collected": False,
            "reason": "已有本地产物，未重复收集",
            "videos": job.videos,
        }

    provider = build_video_provider()
    request = vjobs.to_video_request(job, _read_body(root, job))
    result = provider.collect(job.provider_job_id, request, out_dir=Path(job.output_dir))
    record = _persist(root, job, result)
    vjobs.mark_collected(
        root, job, videos=[record.model_dump(mode="json")], provider_job_id=job.provider_job_id
    )
    logger.bind(event="video.collected", job_id=job.job_id, bytes=record.bytes).info(
        "video collected"
    )
    return {
        "job_id": job.job_id,
        "state": "collected",
        "collected": True,
        "video": record.model_dump(mode="json"),
        "videos": [record.model_dump(mode="json")],
    }


def _read_body(root: str | Path | None, job: MediaVideoJob) -> str:
    """collect 时正文按条目 id 重新读回；读不到就用空串（collect 不靠正文）。"""
    located = locate_entry(root, job.entry_id, novel=job.novel, chapter=job.chapter)
    return located.body if located else ""


def audit(root: str | Path | None, novel: str) -> dict[str, Any]:
    """核对任务记录与产物字节（M9-FR7）：发现 orphaned 先 collect 再谈重试。"""
    return vjobs.audit(root, novel).model_dump(mode="json")


def job_status(root: str | Path | None, novel: str) -> dict[str, Any]:
    """任务状态、告警与今日视频额度。前端 `/jobs` 按 `alerts` 标红（M9-FR8）。"""
    jobs = vjobs.list_video_jobs(root, novel)
    counts: dict[str, int] = {}
    for job in jobs:
        counts[job.state] = counts.get(job.state, 0) + 1
    alerts = [row for row in vjobs.read_trace(root, novel) if row.get("event") == "video_alert"]
    return {
        "novel": novel,
        "jobs": [job.model_dump(mode="json") for job in jobs],
        "counts": counts,
        "quota": vjobs.video_usage(root),
        "alerts": alerts[-20:],
    }


def videos_for(root: str | Path | None, novel: str, *, entry_id: str = "") -> dict[str, Any]:
    items = list_videos(root, novel)
    if entry_id:
        items = [item for item in items if item.entry_id == entry_id]
    return {"novel": novel, "videos": [item.model_dump(mode="json") for item in items]}


def retry_one(
    root: str | Path | None,
    entry_id: str,
    *,
    novel: str = "",
    chapter: str = "",
    duration: int | None = None,
) -> dict[str, Any]:
    """失败分片单独重跑（M9-FR13）：只重新 preview 该条，不影响其他条。

    **它只做到 preview 为止**——刻意不复用旧确认码，因为重跑意味着"再花一次钱"，
    必须重新走人确认。所以前端拿到的是一个新的确认码，用户还得点一次"确认并出片"。
    把提交也包进来就等于绕过确认闸门，这条线不能省。

    仅当该条确实失败/未提交时沿用旧时长；已成功过的条目要重出，必须显式给新参数
    （否则会拿旧参数悄悄再花一次钱）。
    """
    located = resolve(root, entry_id, novel=novel, chapter=chapter)
    candidate = vjobs.load_video_job(
        root, located.novel, vjobs.video_job_id_for(located.novel, located.chapter, entry_id)
    )
    if candidate is not None and candidate.state not in {"failed", "planned", "confirmed"}:
        duration = duration or candidate.duration
    return preview(
        root, entry_id, novel=located.novel, chapter=located.chapter, duration=duration
    )


__all__ = [
    "audit",
    "collect",
    "generate_stream",
    "job_status",
    "preview",
    "resolve",
    "retry_one",
    "videos_for",
]
