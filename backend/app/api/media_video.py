"""出片接口（S7 视频分支）：预览 → 确认 → 提交（SSE）→ 收集 / 查片 / 选定 / 读文件 / 对账。

## 为什么 SSE 而不是长轮询

视频动辄数分钟，且是异步任务制。前端已经有一套 `fetch` + `ReadableStream` 解析 SSE
的实现（生成主链路与出图在用），这里直接复用同一套协议：`progress` → `media` → `done` /
`error`，不新引入轮询接口或 WebSocket。

**关键差别**：出图的 SSE 是"发完请求等结果"，中间的静默可能几十秒；出片的 SSE 每轮
`poll` 都推一条 `progress`，所以连接始终有数据流过，不会被反向代理判死（PRD 5.4）。

## 为什么确认码由前端回传而不是服务端存

确认码是"人点了确认"的凭证。服务端只做**校验**（与当前指纹逐字比对），不做"记住你确认过"。
这样刷新页面、换浏览器都不会绕过确认，也不会有"上次确认过的状态还留着"的隐式放行。

## 路径安全

`/video/file` 的 `path` 必须是小说目录内的相对路径，后缀只允许 mp4/mov/webm，
`resolve()` 后仍须落在小说目录内；越界一律 400。
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse, StreamingResponse
from loguru import logger
from starlette.concurrency import iterate_in_threadpool

from ..core.schemas import (
    MediaVideoAuditResponse,
    MediaVideoCollectRequest,
    MediaVideoGenerateRequest,
    MediaVideoJobStatusResponse,
    MediaVideoPreviewRequest,
    MediaVideoPreviewResponse,
    MediaVideosResponse,
)
from ..media import video_service
from ..media.video_store import read_video_sidecar, resolve_video_file, select_video

router = APIRouter(prefix="/api/media", tags=["media-video"])


def _sse(event: str, payload) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _error_shape(exc: BaseException) -> tuple[str, bool]:
    """异常 → (category, retryable)。SSE 的 error 事件必须能区分"谁的错"。

    `MediaError` 自带分类，直接用；`ValueError` 是本层语义校验（未预览、确认码不匹配、
    额度熔断、找不到条目），归 `invalid_request` 且**不可盲目重试**——重试前得先改输入。
    """
    from ..media.contract import MediaError

    if isinstance(exc, MediaError):
        return exc.category, exc.retryable
    if isinstance(exc, ValueError):
        return "invalid_request", False
    return "provider_error", False


@router.post("/video/preview", response_model=MediaVideoPreviewResponse)
def video_preview(req: MediaVideoPreviewRequest):
    """算账不花钱：算指纹、给确认码、报阻塞项与今日视频额度（按秒）。"""
    result = video_service.preview(
        None,
        req.entry_id,
        novel=req.novel,
        chapter=req.chapter,
        duration=req.duration,
        seed=req.seed,
        first_frame_id=req.first_frame_id,
        last_frame_id=req.last_frame_id,
        reference_audio=req.reference_audio,
    )
    logger.bind(
        event="video.preview",
        job_id=result["job_id"],
        entry_id=req.entry_id,
        duration=result["duration"],
        blocking=len(result["blocking"]),
        cached=bool(result["cached"]),
    ).info("video preview")
    return result


@router.post("/video/generate")
async def video_generate(req: MediaVideoGenerateRequest):
    """提交出片。事件：`progress` 若干 → `media` → `done`；失败走 `error`。"""

    async def events():
        try:
            async for kind, payload in iterate_in_threadpool(
                video_service.generate_stream(
                    None,
                    req.entry_id,
                    req.confirmation,
                    novel=req.novel,
                    chapter=req.chapter,
                )
            ):
                yield _sse(kind, payload)
        except Exception as exc:  # noqa: BLE001 - SSE 用 error 事件回告，不能让连接无声断开
            logger.bind(event="video_stream_error", error=str(exc)).exception(
                "video stream failed"
            )
            # category 必须按异常类型分（P-9）：全写 provider_error 会让前端把
            # "确认码不对/参数非法"当成"厂商炸了"，重试策略完全相反。
            category, retryable = _error_shape(exc)
            yield _sse(
                "error",
                {
                    "message": f"{type(exc).__name__}: {exc}",
                    "category": category,
                    "retryable": retryable,
                    "submitted": getattr(exc, "submitted", False),
                },
            )

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/video/retry", response_model=MediaVideoPreviewResponse)
def video_retry(req: MediaVideoPreviewRequest):
    """失败分片单独重跑：只重新算账拿新确认码，**不自动提交**（M9-FR13）。

    与 preview 的差别只在于：它沿用失败任务当时的时长（用户不必重填），
    其余闸门完全一样。返回新确认码后仍需用户点"确认并出片"才花钱。
    """
    return video_service.retry_one(
        None,
        req.entry_id,
        novel=req.novel,
        chapter=req.chapter,
        duration=req.duration,
    )


@router.post("/video/collect")
def video_collect(req: MediaVideoCollectRequest):
    """只取既有远端结果，绝不重复提交（不重复计费）。落 `collected` 而非 `done`。"""
    return video_service.collect(None, req.novel, req.job_id)


@router.get("/video/jobs", response_model=MediaVideoJobStatusResponse)
def video_jobs(novel: str):
    """任务状态、资损告警与今日视频额度。前端按 `alerts` 标红。"""
    return video_service.job_status(None, novel)


@router.get("/video/audit", response_model=MediaVideoAuditResponse)
def video_audit(novel: str):
    """对账：任务记录 ↔ 清单 ↔ 磁盘字节。发现 orphaned 先 collect 再谈重试。"""
    return video_service.audit(None, novel)


@router.get("/videos", response_model=MediaVideosResponse)
def videos(novel: str, entry_id: str = ""):
    """某本小说已出的片子；带 `entry_id` 时只列该条目。"""
    return video_service.videos_for(None, novel, entry_id=entry_id)


@router.post("/videos/{video_id}/select")
def video_select(video_id: str):
    """选定当前版本；同条目其它版本自动取消选用（旧片不删）。"""
    record = select_video(None, video_id)
    logger.bind(event="video.selected", video_id=video_id).info("video selected")
    return record


@router.get("/videos/{video_id}/sidecar")
def video_sidecar(video_id: str):
    """单条片子的完整技术档案（指纹 / seed / 参数 / 成本 / 耗时 / 远端任务号）。"""
    return read_video_sidecar(None, video_id)


@router.get("/video/file")
def video_file(novel: str, path: str = Query(description="相对小说目录的视频路径")):
    """读视频本体。路径必须落在小说目录内，只允许 mp4/mov/webm。

    `Content-Disposition` 用 inline：`<video>` 要能直接播，不能触发下载。
    """
    target = resolve_video_file(None, novel, path)
    return FileResponse(
        target,
        media_type=None,
        filename=target.name,
        content_disposition_type="inline",
    )
