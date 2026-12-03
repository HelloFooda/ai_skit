"""离线 fixture 视频厂商：不联网、不花钱，产出**真能播的 mp4**。

## 为什么 fixture 也要出真视频

如果 fixture 只写一个假 `.mp4` 后缀的空文件，会有两个后果：

1. **单测断言不到真东西**：路径存在、后缀正确，但字节是垃圾。落盘、sha256、
   sidecar、版本递增这些"资金底线"环节全都能"通过"，实际上一交付就废。
2. **前端离线没法验证**：M10 的 `<video>` 播放器、版本切换、进度条全都要真视频
   才看得出来对不对。没有真文件就只能靠 mock，等于没验证。

所以这里用 PyAV 现场合成 H.264 mp4：分辨率随画幅、时长随 `duration`、颜色随
提示词哈希。同一个提示词 + 同一个 seed 出同一段画面（可断言幂等），不同时长出不同
秒数（可断言时长精度）。

## 为什么走 PyAV 而不是调 ffmpeg 命令行

调二进制要假设部署机器装了 ffmpeg，而且 shell 调用要处理路径转义与退出码。
PyAV 是 ffmpeg 的 Python 绑定，作为依赖随 `uv sync` 一起装，不需要额外系统依赖。

## 异步语义

`async_submit=True`：`submit` 只登记任务号立即返回，`poll` 单次查询——第 1 次
返回 polling，第 2 次才出片。这样 M9-FR4 的"SSE 不阻塞、能看到中间进度"
在离线环境也能被真实测到，而不是靠 mock 假装。
"""

from __future__ import annotations

import hashlib
import io
import time
from pathlib import Path
from typing import ClassVar

import av

from ..contract import (
    Capabilities,
    HandleSink,
    MediaAsset,
    MediaError,
    MediaRequest,
    MediaResult,
    PollState,
    mime_for,
    sha256_file,
)
from ..settings import settings

#: 合成分辨率：够小以便单测秒级跑完，比例与 16:9 / 9:16 对齐。
_SIZES: dict[str, tuple[int, int]] = {
    "16:9": (320, 180),
    "9:16": (180, 320),
    "1:1": (240, 240),
}
_FPS = 12
#: 轮询第几次才出片：让前端/单测能看到一次真实的 polling 中间态。
_POLLS_BEFORE_READY = 2


def _rgb_from(prompt: str, seed: int | None) -> tuple[int, int, int]:
    digest = hashlib.sha256(f"{prompt}|{seed}".encode()).digest()
    return (digest[0], digest[1], digest[2])


def _render_mp4(
    target: Path,
    *,
    seconds: int,
    ratio: str,
    rgb: tuple[int, int, int],
    progress: int = 0,
) -> None:
    """写一段 H.264 mp4：纯色底 + 一条随进度右移的竖条，肉眼可辨"在动"。"""
    width, height = _SIZES.get(ratio, _SIZES["16:9"])
    target.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.BytesIO()
    container = av.open(buffer, mode="w", format="mp4")
    try:
        stream = container.add_stream("libx264", rate=_FPS)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        # crf 调高、preset 用 veryfast：单测要快，画质无所谓。
        stream.options = {"crf": "32", "preset": "veryfast", "tune": "zerolatency"}
        frames = max(1, seconds * _FPS)
        bar = max(2, width // 12)
        for index in range(frames):
            frame = av.VideoFrame(width, height, "rgb24")
            # 竖条位置随帧号推进，形成可见的横向位移。
            left = int((width - bar) * (index / max(1, frames - 1)))
            row = bytearray()
            for x in range(width):
                if left <= x < left + bar:
                    row += bytes((255, 255, 255))
                else:
                    # 背景亮度随进度缓慢变化，避免全片两帧一样（编码器会压成 1 帧）。
                    shade = 40 + (index * 2 + progress) % 120
                    row += bytes((rgb[0] * shade // 255, rgb[1] * shade // 255, rgb[2] * shade // 255))
            payload = bytes(row) * height
            frame.planes[0].update(payload)
            frame.pts = index
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    finally:
        container.close()
    target.write_bytes(buffer.getvalue())


class FixtureVideoProvider:
    """确定性假视频厂商：同参出同一段画面，异步两段式出片。"""

    name = "fixture"
    model = "fixture-video-v1"
    capabilities = Capabilities(
        modalities=frozenset({"video"}),
        ratios=tuple(_SIZES),
        ref_roles=frozenset({"first_frame", "last_frame", "reference_image", "reference_audio"}),
        max_refs=4,
        max_n=1,
        duration_range=settings.video_duration_bounds,
        async_submit=True,
        supports_seed=True,
        billing_unit="second",
    )

    # ---- 进程内任务簿：fixture 不联网，远端状态就在内存里。
    # 进程重启会丢——这正是 `collect` 的价值所在：丢了就靠 provider_job_id 重建。
    _tasks: ClassVar[dict[str, dict]] = {}

    def submit(self, request: MediaRequest, *, out_dir: Path) -> str:
        if not request.duration:
            raise MediaError(
                "视频时长不能为空",
                category="invalid_request",
                retryable=False,
                submitted=False,
            )
        task_id = "fxv-" + hashlib.sha1(
            f"{request.prompt}|{request.duration}|{request.ratio}|{request.seed}".encode()
        ).hexdigest()[:12]
        self._tasks[task_id] = {
            "request": request.model_copy(deep=True),
            "out_dir": Path(out_dir),
            "polls": 0,
            "started": time.monotonic(),
        }
        return task_id

    def poll(
        self, provider_job_id: str, request: MediaRequest, *, out_dir: Path
    ) -> PollState:
        task = self._tasks.get(provider_job_id)
        if task is None:
            # 进程重启后内存丢了：按 provider_job_id 重建一份，模拟"远端还在"。
            # 这正是 `collect` 要处理的场景，fixture 也如实表现。
            task = {
                "request": request.model_copy(deep=True),
                "out_dir": Path(out_dir),
                "polls": 0,
                "started": time.monotonic(),
            }
            self._tasks[provider_job_id] = task
        task["polls"] += 1
        if task["polls"] < _POLLS_BEFORE_READY:
            return PollState(
                done=False,
                state="polling",
                progress=min(90, task["polls"] * 45),
            )
        return PollState(
            done=True,
            state="succeeded",
            progress=100,
            result=self._finish(provider_job_id, task["request"], Path(task["out_dir"])),
        )

    def generate(
        self, request: MediaRequest, *, out_dir: Path, handle: HandleSink
    ) -> MediaResult:
        """同步兜底：给只认 `generate` 的老路径用（测试/兼容），内部把两段跑完。"""
        job_id = self.submit(request, out_dir=out_dir)
        handle(job_id)
        state = self.poll(job_id, request, out_dir=out_dir)
        if state.result is None:
            raise MediaError("fixture 视频未出片", category="provider_error", submitted=True)
        return state.result

    def collect(
        self, provider_job_id: str, request: MediaRequest, *, out_dir: Path
    ) -> MediaResult:
        """只取既有结果，**不重新提交**。内存里有就复用，没有就按同一参数重建。"""
        task = self._tasks.get(provider_job_id)
        target_request = task["request"] if task else request
        return self._finish(provider_job_id, target_request, out_dir)

    def _finish(self, provider_job_id: str, request: MediaRequest, out_dir: Path) -> MediaResult:
        started = time.monotonic()
        seconds = int(request.duration or 0)
        rgb = _rgb_from(request.prompt, request.seed)
        # 参考图参与配色：挂了首帧却没变化，说明参考没接上。
        if request.refs:
            seed_extra = b"".join(
                sha256_file(Path(ref.path)).encode() for ref in request.refs if Path(ref.path).is_file()
            )
            digest = hashlib.sha256(bytes(rgb) + seed_extra).digest()
            rgb = (digest[0], digest[1], digest[2])
        target = out_dir / f"fixture-{provider_job_id}.mp4"
        _render_mp4(target, seconds=seconds, ratio=request.ratio, rgb=rgb)
        return MediaResult(
            provider=self.name,
            model=self.model,
            assets=[
                MediaAsset(
                    path=target,
                    mime=mime_for(target),
                    bytes=target.stat().st_size,
                    sha256=sha256_file(target),
                )
            ],
            provider_job_id=provider_job_id,
            usage={"seconds": seconds, "videos": 1},
            cost_estimate=0.0,
            latency_ms=int((time.monotonic() - started) * 1000),
            meta={"fixture": True, "duration": seconds, "seed": request.seed},
        )


__all__ = ["FixtureVideoProvider"]
