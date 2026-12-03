"""火山方舟 Seedance 视频生成：异步任务，`submit` → `poll` → 落盘。

## 为什么这个 provider 必须实现 `submit` / `poll` 而不是 `generate`

Seedance 是**异步任务制**：提交拿到 `task_id`，之后靠轮询查状态，出片后返回临时 URL。
如果沿用同步 `generate`（内部 while 循环），整条 SSE 会阻塞到轮询超时（默认 10 分钟），
前端挂死、反代断连、单并发占满链路——这正是 PRD 5.4 / P0-3 要解决的问题。

所以这里严格两段式：

| 方法 | 做什么 | 阻塞 |
| --- | --- | --- |
| `submit` | `POST /contents/generations/tasks`，拿 `id` 立刻返回 | 否 |
| `poll` | `GET /contents/generations/tasks/{id}`，单次查询 | 否 |
| `collect` | 同 `poll` 的终态分支，**只下载不提交** | 否 |

业务层用统一循环驱动：`submit → while not done: poll → yield 进度`，
每轮 yield 一次 SSE 事件，连接始终是活的。

## 能力事实（provider 声明）

- 时长：整数秒，4–15（`--duration` 语义，不接受小数）；
- 参考素材：首帧 `first_frame` / 尾帧 `last_frame` / 参考图 `reference_image` / 参考音频 `reference_audio`；
  挂尾帧必同时挂首帧（`SHT-25`），这条由业务层挡，provider 只管收；
- 画幅 / 分辨率 / 有声 / 水印：走一级参数 `ratio` / `resolution` / `generate_audio` /
  `watermark`（官方「常规方式」），**提示词正文一个字不改**；`request.extra` 可透传
  2.5 专属参数（`output_format` / `omni_reference_task_type`），但不许覆盖 model/content；
- 计费单元：**秒**（`billing_unit="second"`），这是与图片 provider 最本质的差别；
- 产物是临时 URL，必须立刻下载落盘。

## 错误映射

`submitted` 的语义与图片一致：本地预检（缺 key / 缺模型 / 时长非法）为 False，不核销
确认码；一旦请求发出（无论成败）为 True。轮询阶段的错误一律 `submitted=True`——
任务已经在厂商那边跑起来了，钱已经算上了。

## 厂商名隔离

`seedance` / `volcengine` / `doubao` 这些字样只允许出现在本文件（`providers/` 下）。
业务层只认 `MediaProvider` 端口，换厂商 = 改 `.env` 的 `MEDIA_VIDEO_PROVIDER`。
"""

from __future__ import annotations

import time
from pathlib import Path

import httpx
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    OpenAI,
    RateLimitError,
)

from ..contract import (
    Capabilities,
    HandleSink,
    MediaAsset,
    MediaError,
    MediaRequest,
    MediaResult,
    PollState,
    mime_for,
    sanitize_detail,
    sha256_file,
)
from ..settings import settings

DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
#: 视频接口路径（相对 base_url）。方舟的视频任务是 `contents/generations/tasks`。
TASKS_PATH = "/contents/generations/tasks"


def _http_error_detail(response: httpx.Response) -> str:
    """取厂商错误响应里最有诊断价值的一句：`error.code/message` 优先，回退响应原文。

    方舟的错误体形如 `{"error": {"code": "InvalidEndpointOrModel.NotFound",
    "message": "The model or endpoint ... does not exist or you do not have access"}}`。
    只保留这句，才能分清「模型退役」「未开通」「参数被拒」——此前丢 body 只剩 404，
    等于把可诊断的失败变成不可诊断的失败。
    """
    try:
        body = response.json()
    except ValueError:
        return sanitize_detail(response.text)
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            code = str(error.get("code") or "").strip()
            message = str(error.get("message") or "").strip()
            if code or message:
                return sanitize_detail(f"{code}: {message}" if code else message)
        if isinstance(error, str) and error.strip():
            return sanitize_detail(error)
    return sanitize_detail(body)


def _error_code(response: httpx.Response) -> str:
    """取厂商错误体里的 `error.code`；取不到返回空串。"""
    try:
        body = response.json()
    except ValueError:
        return ""
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("code") or "").strip()
    return ""


def _map_error(exc: BaseException, *, submitted: bool) -> MediaError:
    """把 SDK/HTTP 异常压成统一分类；detail 已脱敏。"""
    # httpx 直连抛的 HTTPStatusError 必须先于 SDK 分支处理：它不在 openai 的异常族里，
    # 落到末尾兜底会把状态码与响应体一起丢掉（http_status=None、detail 只剩 URL）。
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        code = _error_code(exc.response)
        # 未开通模型是方舟返回 404 + ModelNotOpen，属配置缺口而非参数问题：
        # 文案直接给行动指引，别让人再从状态码反推「该去控制台开通」。
        if code == "ModelNotOpen":
            return MediaError(
                "该视频模型未开通：请到方舟控制台开通模型服务后再重试",
                category="invalid_request",
                retryable=False,
                submitted=submitted,
                http_status=status,
                detail=_http_error_detail(exc.response),
            )
        if status in (401, 403):
            category, message, retryable = "auth", "厂商鉴权失败，请检查视频 API Key", False
        elif status == 404:
            category, message, retryable = (
                "invalid_request",
                "厂商未找到该模型或接口（模型可能已退役或未开通）",
                False,
            )
        elif status == 429:
            category, message, retryable = "rate_limit", "厂商限流或视频额度不足", True
        elif status == 400:
            category, message, retryable = "content_policy", "视频请求被厂商拒绝（参数或内容审核）", False
        elif status >= 500:
            category, message, retryable = "provider_error", "厂商服务异常", True
        else:
            category, message, retryable = "provider_error", "厂商返回错误状态", False
        return MediaError(
            message,
            category=category,
            retryable=retryable,
            submitted=submitted,
            http_status=status,
            detail=_http_error_detail(exc.response),
        )
    if isinstance(exc, BadRequestError):
        return MediaError(
            "视频请求参数被厂商拒绝",
            category="invalid_request",
            retryable=False,
            submitted=submitted,
            http_status=getattr(exc, "status_code", None),
            request_id=getattr(exc, "request_id", None),
            detail=sanitize_detail(exc),
        )
    if isinstance(exc, AuthenticationError):
        return MediaError(
            "厂商鉴权失败，请检查视频 API Key",
            category="auth",
            retryable=False,
            submitted=submitted,
            http_status=getattr(exc, "status_code", None),
            detail=sanitize_detail(exc),
        )
    if isinstance(exc, RateLimitError):
        return MediaError(
            "厂商限流或视频额度不足",
            category="rate_limit",
            retryable=True,
            submitted=submitted,
            http_status=getattr(exc, "status_code", None),
            request_id=getattr(exc, "request_id", None),
            detail=sanitize_detail(exc),
        )
    if isinstance(exc, APITimeoutError):
        return MediaError(
            "厂商响应超时",
            category="timeout",
            retryable=True,
            submitted=submitted,
            detail=sanitize_detail(exc),
        )
    if isinstance(exc, APIConnectionError):
        return MediaError(
            "无法连接厂商服务",
            category="network",
            retryable=True,
            submitted=submitted,
            detail=sanitize_detail(exc),
        )
    if isinstance(exc, APIStatusError):
        status = getattr(exc, "status_code", None)
        # 400 在视频侧更常见的是内容违规（提示词/参考图被拒），与图片同口径。
        category = "content_policy" if status == 400 else "provider_error"
        return MediaError(
            "厂商返回错误状态",
            category=category,
            retryable=bool(status and status >= 500),
            submitted=submitted,
            http_status=status,
            request_id=getattr(exc, "request_id", None),
            detail=sanitize_detail(exc),
        )
    return MediaError(
        "厂商调用失败",
        category="provider_error",
        retryable=False,
        submitted=submitted,
        detail=sanitize_detail(exc),
    )


class ArkSeedanceProvider:
    """Seedance 实现。厂商名只出现在这个文件里。"""

    name = "ark"
    model = ""

    def __init__(
        self,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
    ) -> None:
        # None = 未传，回退配置；显式传 "" = 故意置空，用于触发本地预检。
        # 不能用 `or`：那样显式空串会被吞掉回退到 settings，导致缺 key 预检失效。
        self.model = settings.video_model if model is None else model
        configured_url = settings.video_base_url or DEFAULT_BASE_URL
        self._base_url = configured_url if base_url is None else base_url
        self._api_key = settings.video_api_key if api_key is None else api_key
        self.capabilities = Capabilities(
            modalities=frozenset({"video"}),
            ratios=("16:9", "9:16", "1:1", "4:3", "3:4", "21:9"),
            ref_roles=frozenset(
                {"first_frame", "last_frame", "reference_image", "reference_audio"}
            ),
            max_refs=4,
            max_n=1,
            duration_range=settings.video_duration_bounds,
            async_submit=True,
            supports_seed=True,
            billing_unit="second",
        )

    # ---------------------------------------------------------------- 预检
    def _client(self) -> OpenAI:
        """本地预检失败必须报 `submitted=False`，否则会白白烧掉确认码。"""
        if not self._api_key:
            raise MediaError(
                "缺少视频 API Key（MEDIA_VIDEO_API_KEY 或 ARK_API_KEY）",
                category="auth",
                retryable=False,
                submitted=False,
                detail="MEDIA_VIDEO_API_KEY or ARK_API_KEY is required",
            )
        if not self.model:
            raise MediaError(
                "缺少视频模型名（MEDIA_VIDEO_MODEL）",
                category="invalid_request",
                retryable=False,
                submitted=False,
                detail="MEDIA_VIDEO_MODEL is required",
            )
        return OpenAI(
            api_key=self._api_key,
            base_url=self._base_url,
            timeout=settings.timeout,
            max_retries=settings.max_retries,
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    # ---------------------------------------------------------------- 提交
    def submit(self, request: MediaRequest, *, out_dir: Path) -> str:
        """只提交，立即返回 task_id。**不轮询、不下载。**"""
        self._client()
        if not request.duration:
            raise MediaError(
                "视频时长不能为空",
                category="invalid_request",
                retryable=False,
                submitted=False,
                detail="duration is required",
            )
        # 画幅走一级参数 `ratio`（官方「常规方式」），提示词正文一个字不动。
        # 旧写法把 `画面比例 16:9。` 拼进正文，靠自然语言影响构图——那是 1.0 时代
        # 只有 `--rt` 弱校验参数时的退路，2.0 起官方支持一级参数，不该再污染正文。
        content: list[dict[str, object]] = [{"type": "text", "text": request.prompt}]
        # 参考素材按角色顺序拼进 content；首帧/尾帧用厂商的 image_url 角色字段。
        for ref in request.refs:
            path = Path(ref.path)
            if not path.is_file():
                raise MediaError(
                    f"参考素材不存在：{ref.role}",
                    category="invalid_request",
                    retryable=False,
                    submitted=False,
                )
            if ref.role == "reference_audio":
                content.append(
                    {"type": "audio_url", "audio_url": {"url": self._data_url(path)}}
                )
            else:
                role = "first_frame" if ref.role == "first_frame" else "reference_image"
                if ref.role == "last_frame":
                    role = "last_frame"
                content.append(
                    {"type": "image_url", "image_url": {"url": self._data_url(path)}, "role": role}
                )
        payload: dict[str, object] = {
            "model": self.model,
            "content": content,
            "duration": int(request.duration),
            "generate_audio": settings.video_generate_audio,
            "watermark": settings.video_watermark,
        }
        # 画幅：请求级优先，其次配置，留空/adaptive 则不传（厂商默认 adaptive）。
        ratio = (request.ratio or settings.video_ratio or "").strip()
        if ratio:
            payload["ratio"] = ratio
        # 分辨率：留空则不传，用厂商默认。2.0 fast/mini 仅支持 480p/720p。
        if settings.video_resolution:
            payload["resolution"] = settings.video_resolution
        if request.seed is not None:
            payload["seed"] = request.seed
        # provider 专属透传（如 2.5 的 output_format / omni_reference_task_type）；
        # 只允许覆盖参数位，不许替换 model/content，否则业务层就绕过了装配。
        for key, value in request.extra.items():
            if key not in {"model", "content"} and value is not None:
                payload[key] = value
        try:
            response = httpx.post(
                f"{self._base_url.rstrip('/')}{TASKS_PATH}",
                headers=self._headers(),
                json=payload,
                timeout=settings.timeout,
            )
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise _map_error(exc, submitted=True) from exc
        task_id = str(body.get("id") or "").strip()
        if not task_id:
            raise MediaError(
                "厂商未返回任务号",
                category="provider_error",
                retryable=False,
                submitted=True,
                detail=sanitize_detail(body),
            )
        return task_id

    # ---------------------------------------------------------------- 轮询
    def poll(
        self, provider_job_id: str, request: MediaRequest, *, out_dir: Path
    ) -> PollState:
        """单次查询。`done=True` 时产物已下载到 `out_dir`。**不重新提交。**"""
        self._client()
        try:
            response = httpx.get(
                f"{self._base_url.rstrip('/')}{TASKS_PATH}/{provider_job_id}",
                headers=self._headers(),
                timeout=settings.timeout,
            )
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            # 轮询阶段的失败一定是 submitted=True：任务已经在厂商侧跑起来了。
            # 只捕网络/解析异常（不是 blind except）：编程错误要照常抛出来。
            return PollState(done=True, state="failed", error=_map_error(exc, submitted=True))
        status = str(body.get("status") or "").lower()
        if status in {"queued", "running", "pending", "processing"}:
            return PollState(done=False, state=status or "polling", progress=_progress(body))
        if status in {"succeeded", "success", "completed", "done"}:
            try:
                return PollState(
                    done=True, state="succeeded", progress=100, result=self._save(body, request, out_dir)
                )
            except MediaError as exc:
                return PollState(done=True, state="failed", error=exc)
        if status in {"failed", "cancelled", "canceled", "expired", "error"}:
            return PollState(
                done=True,
                state=status,
                error=MediaError(
                    f"厂商任务终态为 {status}",
                    category="provider_error",
                    retryable=status in {"failed", "error"},
                    submitted=True,
                    detail=sanitize_detail(body.get("error") or body),
                ),
            )
        # 未知状态按"还在跑"处理，交给业务层的总超时兜底，不在这里猜。
        return PollState(done=False, state=status or "polling", progress=_progress(body))

    def generate(
        self, request: MediaRequest, *, out_dir: Path, handle: HandleSink
    ) -> MediaResult:
        """同步兜底：只为满足端口签名（业务层对 `async_submit=True` 的 provider 走 submit/poll）。

        刻意做成"提交一次就报错"，而不是内部轮询——内部轮询会把 SSE 拖死，
        正是 5.4 要消灭的东西。
        """
        job_id = self.submit(request, out_dir=out_dir)
        handle(job_id)
        raise MediaError(
            "异步视频 provider 不支持同步 generate，请用 submit/poll",
            category="invalid_request",
            retryable=False,
            submitted=True,
            detail="use submit/poll for async providers",
        )

    # ---------------------------------------------------------------- 收集
    def collect(
        self, provider_job_id: str, request: MediaRequest, *, out_dir: Path
    ) -> MediaResult:
        """只取既有结果，**绝不重新提交**（不重复计费）。"""
        state = self.poll(provider_job_id, request, out_dir=out_dir)
        if state.error is not None:
            raise state.error
        if state.result is None:
            raise MediaError(
                "远端任务尚未出片，稍后再 collect",
                category="timeout",
                retryable=True,
                submitted=True,
                detail=f"remote state={state.state}",
            )
        return state.result

    # ---------------------------------------------------------------- 落盘
    def _save(self, body: dict, request: MediaRequest, out_dir: Path) -> MediaResult:
        started = time.monotonic()
        content = body.get("content") or {}
        url = str(content.get("video_url") or body.get("video_url") or "").strip()
        if not url:
            raise MediaError(
                "厂商回告缺少视频地址",
                category="provider_error",
                retryable=True,
                submitted=True,
                detail=sanitize_detail(body),
            )
        data = self._download(url)
        target = out_dir / f"seedance-{str(body.get('id') or 'task')[:16]}.mp4"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        usage = body.get("usage") or {}
        seconds = int(usage.get("duration") or request.duration or 0)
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
            provider_job_id=str(body.get("id") or ""),
            usage={"seconds": seconds, "videos": 1, **usage},
            cost_estimate=round(seconds * settings.cost_per_second, 4)
            if settings.cost_per_second
            else None,
            latency_ms=int((time.monotonic() - started) * 1000),
            meta={"remote_status": body.get("status")},
        )

    @staticmethod
    def _data_url(path: Path) -> str:
        """参考素材内联成 data URL：厂商只收 URL，本地文件必须先编码。"""
        import base64

        suffix = path.suffix.lower().lstrip(".") or "png"
        mime = "audio/mpeg" if suffix in {"mp3", "wav", "m4a"} else f"image/{suffix}"
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{encoded}"

    @staticmethod
    def _download(url: str) -> bytes:
        try:
            response = httpx.get(url, timeout=settings.timeout, follow_redirects=True)
            response.raise_for_status()
        except (httpx.HTTPError, ValueError) as exc:
            raise MediaError(
                "下载视频失败",
                category="network",
                retryable=True,
                submitted=True,
                detail=sanitize_detail(exc),
            ) from exc
        return response.content


def _progress(body: dict) -> int:
    """厂商不保证给进度；有就取，没有填 0（业务层按已等时长自己估算）。"""
    for key in ("progress", "percent", "percentage"):
        value = body.get(key)
        if isinstance(value, int | float) and 0 <= float(value) <= 100:
            return int(value)
    return 0


__all__ = ["ArkSeedanceProvider"]
