"""视频投产的任务层：`MediaVideoJob`、指纹、状态机、资损告警。

## 与图片任务的关系

共用 `jobs.py` 的闸门语义（指纹绑定、确认码、submitted 核销、原子落盘、日额度账本），
共同字段提到 `BaseMediaJob`（PRD M9-FR2 的 P0-2）。差异只有业务字段：

| | 图片 `MediaJob` | 视频 `MediaVideoJob` |
| --- | --- | --- |
| 定位 | `prompt_id` + `img_id` | `motion_id` / `group_id`（一条任务 = 一个 MOTION 或 GROUP） |
| 计量 | `n` 张 | `duration` 秒（整数，M9-FR9） |
| 技术参数 | `size` / `ratio` | `ratio` / `seed` / 首尾帧 id |
| 状态机 | planned→submitted→done/failed | 多一个 `polling` 中间态与 `collected` 终态 |

## 为什么视频多两个状态

- `polling`：视频是异步的，提交后要反复查。没有这个状态，"已提交但还没出片"和
  "远端已失败"在 UI 上就分不开，用户会以为卡死。
- `collected`：`collect` 取的是**远端已经算完**的结果，与本地跑完的 `done` 语义不同
  （M9-FR18 / B-01）。分开记才能回答"这条片子是谁先算完的"，也是资损排查的线索。

## 资损监控（M9-FR8）

四类异常各自落一条 `event=video_alert`，写进小说目录下的 `trace.jsonl`：

| 类别 | 判据 | 为什么危险 |
| --- | --- | --- |
| `duplicate_submit` | 同指纹已 submitted/done 还再次 submit | 重复扣费 |
| `zero_duration` | duration ≤ 0 或非整数 | 按秒计费算不出账 |
| `state_regression` | done/collected 回跳 polling/submitted | 远端重放或本地状态被覆盖 |
| `reconcile_mismatch` | 任务记录与实际产物对不上 | 有账无片或有片无账 |

告警**不改状态、不阻断流程**：它是给人看的信号，不是自动熔断。自动改状态会在
"其实是正常重试"时误伤，而资金安全靠的是闸门（额度 + 确认码 + 幂等），不是告警。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

from ..core.schemas import MediaVideoJob, MediaVideoRecord
from ..generation.asset_store import novel_dir
from .contract import MediaRef, MediaRequest, sanitize_detail
from .jobs import (
    VIDEO_PREFIX,
    BaseMediaJob,
    ConfirmationRequired,
    QuotaExceeded,
    _atomic_json,
    _file_sha256,
    check_confirmation,
    check_quota,
    job_path,
    jobs_dir,
    media_dir,
    read_ledger,
    record_usage,
    sha256_text,
    today_usage,
    utc_now,
)

VIDEO_DIR = "视频"
SIDECAR_SUFFIX = ".json"
ALLOWED_VIDEO_SUFFIXES = frozenset({".mp4", ".mov", ".webm"})
TRACE_NAME = "trace.jsonl"
MAX_VIDEO_JOBS = 500

#: 四类资损告警。字符串值直接进 `trace.jsonl` 的 `alert` 字段，便于 grep。
ALERT_DUPLICATE_SUBMIT = "duplicate_submit"
ALERT_ZERO_DURATION = "zero_duration"
ALERT_STATE_REGRESSION = "state_regression"
ALERT_RECONCILE_MISMATCH = "reconcile_mismatch"
ALERT_KINDS = (
    ALERT_DUPLICATE_SUBMIT,
    ALERT_ZERO_DURATION,
    ALERT_STATE_REGRESSION,
    ALERT_RECONCILE_MISMATCH,
)

#: 已进入"钱已经花出去"的状态；从这里回退到更早的状态即判状态回跳。
_SETTLED_STATES = frozenset({"done", "collected"})
_EARLY_STATES = frozenset({"planned", "confirmed", "submitted", "polling"})


class VideoJobNotFound(ValueError):
    """没有这条视频任务记录。"""


class VideoDurationInvalid(ValueError):
    """时长不是正整数，或超出 provider 声明的范围。"""


# ------------------------------------------------------------------ 路径


def video_dir_for(
    root: str | Path | None, entry_id: str, *, chapter: str = ""
) -> tuple[str, Path]:
    """视频落点：`章节/<章节>/视频/`——与《视频提示词.md》**同目录**。

    ## 为什么与 PRD 10.2 的 `<条目目录>/视频/` 不同

    图片挂条目目录是因为 `IMG-...` 本身就是按资产划分的（`IMG-CHAR-001` 只属于一个角色）。
    视频不一样：`MOTION-...` 是**逐镜**产物，一个镜头同时出现多个角色/场景/道具，
    放进任何一个条目目录都是张冠李戴；放多份又是多事实源。

    所以视频挂在它的**提示词所在目录**下——这保证了"正文与它的产物永远同目录"，
    也让 S8 剪辑按章节顺序取片时不用跨目录捞。这是对 PRD 10.2 的有意偏离，
    已登记为 B-14。
    """
    from ..generation.video_prompts import locate_entry

    located = locate_entry(root, entry_id, chapter=chapter)
    if located is None:
        raise VideoJobNotFound(f"未找到视频提示词条目：{entry_id}（章节：{chapter or '不限'}）")
    return located.novel, located.doc_dir / VIDEO_DIR


def trace_path(root: str | Path | None, novel: str) -> Path:
    return media_dir(root, novel) / TRACE_NAME


def append_trace(root: str | Path | None, novel: str, event: dict[str, Any]) -> None:
    """追加一行 JSON 到 `trace.jsonl`。

    append-only：写坏了只会坏最后一行，`read_trace` 跳过坏行即可继续读；
    用 rewrite 会在大文件上产生"写一半断电就全丢"的风险。
    """
    path = trace_path(root, novel)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"ts": utc_now(), **event}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")


def read_trace(root: str | Path | None, novel: str, *, limit: int = 200) -> list[dict[str, Any]]:
    """读最近的 trace 行，坏行跳过（半行 JSON 是 append-only 的正常副作用）。"""
    path = trace_path(root, novel)
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict):
            rows.append(payload)
    return rows[-limit:]


# ------------------------------------------------------------------ 告警


def raise_alert(
    root: str | Path | None,
    novel: str,
    kind: str,
    *,
    job_id: str = "",
    detail: str = "",
    **extra: Any,
) -> dict[str, Any]:
    """记一条资损告警：`trace.jsonl` 一行 + 日志一条。返回该行内容便于测试断言。"""
    row = {
        "event": "video_alert",
        "alert": kind,
        "job_id": job_id,
        "detail": sanitize_detail(detail) or "",
        **extra,
    }
    append_trace(root, novel, row)
    logger.bind(event="video_alert", alert=kind, job_id=job_id).warning("video alert")
    return row


def check_state_transition(
    root: str | Path | None,
    novel: str,
    previous: BaseMediaJob | None,
    next_state: str,
    *,
    job_id: str = "",
) -> None:
    """状态回跳检测：`done`/`collected` 不得回退到更早的状态。

    只告警不改写——调用方若确实要重跑，应该新建任务或先显式 `mark_failed`，
    而不是让状态悄悄倒退。这样"片子出过没有"这件事永远有据可查。
    """
    if previous is None:
        return
    if previous.state in _SETTLED_STATES and next_state in _EARLY_STATES:
        raise_alert(
            root,
            novel,
            ALERT_STATE_REGRESSION,
            job_id=job_id or previous.job_id,
            detail=f"状态从 {previous.state} 回跳到 {next_state}",
            previous_state=previous.state,
            next_state=next_state,
        )


# ------------------------------------------------------------------ 指纹


def compute_video_fingerprint(
    *,
    prompt_hash: str,
    provider: str,
    model: str,
    duration: int,
    ratio: str,
    seed: int | None,
    refs: list[dict[str, Any]],
    motion_id: str = "",
    group_id: str = "",
) -> str:
    """视频指纹：正文 hash + provider + model + **时长** + 画幅 + seed + 参考素材。

    时长必须进指纹（M9-FR12）：同样一句提示词出 5s 和出 10s 是两条不同的账单，
    共用指纹会让"改了时长却命中旧缓存"变成白送的重复计费。
    `motion_id` / `group_id` 也进指纹——同名正文属于不同条目时不该互相命中。
    """
    payload = json.dumps(
        {
            "prompt_hash": prompt_hash,
            "provider": provider,
            "model": model,
            "duration": int(duration),
            "ratio": ratio,
            "seed": seed,
            "refs": refs,
            "motion_id": motion_id,
            "group_id": group_id,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def video_job_id_for(novel: str, chapter: str, entry_id: str) -> str:
    """稳定 id：同一章的同一条 MOTION/GROUP 永远同一个任务 id，重跑只更新状态不产生新文件。

    **chapter 必须进 hash**（P-1）：`MOTION-EP001-001` / `GROUP-EP001-01` 是**章内编号**，
    第1章和第2章会重号。只用 novel+entry_id 会让两章共用一个任务文件——第2章提交时
    看到第1章的 `submitted`/指纹，既可能误命中缓存，也会把任务历史写串。
    """
    return VIDEO_PREFIX + hashlib.sha1(f"{novel}:{chapter}:{entry_id}".encode()).hexdigest()[:10]


def check_duration(duration: Any, bounds: tuple[int, int]) -> int:
    """时长必须是整数秒且落在范围内（M9-FR9）。

    `True`/`False` 是 `int` 的子类，会静默通过 `isinstance(x, int)`——单独挡掉，
    否则 `duration=True` 会变成 1 秒的真账单。
    """
    if isinstance(duration, bool) or not isinstance(duration, int):
        raise VideoDurationInvalid(f"时长必须是整数秒，收到 {duration!r}")
    if duration <= 0:
        raise VideoDurationInvalid(f"时长必须为正，收到 {duration}")
    low, high = bounds
    if not low <= duration <= high:
        raise VideoDurationInvalid(f"时长需在 {low}–{high} 秒之间，收到 {duration}")
    return duration


# ------------------------------------------------------------------ 任务读写


def load_video_job(root: str | Path | None, novel: str, job_id: str) -> MediaVideoJob | None:
    path = job_path(root, novel, job_id, prefix=VIDEO_PREFIX)
    if not path.exists():
        return None
    try:
        return MediaVideoJob.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_video_job(root: str | Path | None, job: MediaVideoJob) -> MediaVideoJob:
    job.updated_at = utc_now()
    _atomic_json(job_path(root, job.novel, job.job_id, prefix=VIDEO_PREFIX), job.model_dump(mode="json"))
    return job


def list_video_jobs(root: str | Path | None, novel: str) -> list[MediaVideoJob]:
    directory = jobs_dir(root, novel)
    if not directory.is_dir():
        return []
    jobs: list[MediaVideoJob] = []
    for path in sorted(directory.glob(f"{VIDEO_PREFIX}*.json")):
        try:
            jobs.append(MediaVideoJob.model_validate_json(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return jobs


def build_video_job(
    *,
    novel: str,
    chapter: str,
    entry_id: str,
    kind: str,
    prompt_id: str,
    title: str,
    body: str,
    provider: str,
    model: str,
    duration: int,
    ratio: str,
    seed: int | None,
    refs: list[MediaRef],
    first_frame_id: str = "",
    last_frame_id: str = "",
    motion_id: str = "",
    group_id: str = "",
    output_dir: str = "",
) -> MediaVideoJob:
    """由提示词正文与当前配置算出一条视频任务；指纹变化即视为新版本。"""
    ref_payload: list[dict[str, Any]] = []
    for ref in refs:
        path = Path(ref.path)
        ref_payload.append(
            {
                "role": ref.role,
                "path": str(path),
                "label": ref.label,
                "sha256": _file_sha256(path) if path.is_file() else "",
            }
        )
    prompt_hash = sha256_text(body)
    return MediaVideoJob(
        job_id=video_job_id_for(novel, chapter, entry_id),
        novel=novel,
        entry_id=entry_id,
        chapter=chapter,
        kind=kind,  # type: ignore[arg-type]
        prompt_id=prompt_id,
        title=title,
        prompt_hash=prompt_hash,
        fingerprint=compute_video_fingerprint(
            prompt_hash=prompt_hash,
            provider=provider,
            model=model,
            duration=duration,
            ratio=ratio,
            seed=seed,
            refs=ref_payload,
            motion_id=motion_id,
            group_id=group_id,
        ),
        provider=provider,
        model=model,
        duration=duration,
        ratio=ratio,
        seed=seed,
        refs=ref_payload,
        first_frame_id=first_frame_id,
        last_frame_id=last_frame_id,
        motion_id=motion_id,
        group_id=group_id,
        output_dir=output_dir,
        created_at=utc_now(),
        updated_at=utc_now(),
    )


def to_video_request(job: MediaVideoJob, prompt: str) -> MediaRequest:
    """任务记录 + 当前正文 → provider 请求。正文每次从文件读，任务里只有 hash。"""
    return MediaRequest(
        modality="video",
        prompt=prompt,
        refs=[
            MediaRef(
                role=ref["role"],
                path=Path(ref["path"]),
                label=str(ref.get("label") or ""),
            )
            for ref in job.refs
        ],
        ratio=job.ratio,
        seed=job.seed,
        duration=job.duration,
    )


def refs_from_job(job: MediaVideoJob) -> list[MediaRef]:
    """从**预览记录**恢复参考素材绑定，不信任提交阶段再传的参数。

    与图片同一条闸门：确认码绑定的是预览时的指纹（含 refs）。若允许提交阶段换参考图，
    等于绕过了确认——所以唯一真相是落盘的 `job.refs`。
    """
    return [
        MediaRef(role=ref["role"], path=Path(ref["path"]), label=str(ref.get("label") or ""))
        for ref in job.refs
    ]


# ------------------------------------------------------------------ 状态迁移


def mark_video_submitted(
    root: str | Path | None,
    job: MediaVideoJob,
    *,
    provider_job_id: str = "",
    previous: BaseMediaJob | None = None,
) -> MediaVideoJob:
    """请求已发出：核销确认码（attempts+1），记远端任务号。"""
    check_state_transition(root, job.novel, previous, "submitted", job_id=job.job_id)
    job.state = "submitted"
    job.attempts += 1
    job.error = None
    job.provider_job_id = provider_job_id or job.provider_job_id
    return save_video_job(root, job)


def mark_video_polling(
    root: str | Path | None,
    job: MediaVideoJob,
    *,
    progress: int = 0,
    remote_state: str = "",
) -> MediaVideoJob:
    """轮询中间态。`done`/`collected` 回跳到这里会触发告警（M9-FR8）。"""
    check_state_transition(root, job.novel, job, "polling", job_id=job.job_id)
    if job.state not in _SETTLED_STATES:
        job.state = "polling"
    job.progress = max(0, min(100, int(progress or 0)))
    if remote_state:
        job.remote_state = remote_state
    return save_video_job(root, job)


def mark_video_done(
    root: str | Path | None,
    job: MediaVideoJob,
    *,
    videos: list[dict[str, Any]],
    provider_job_id: str = "",
    cost: float = 0.0,
    latency_ms: int = 0,
) -> MediaVideoJob:
    job.state = "done"
    job.videos = videos
    job.progress = 100
    job.cost = float(cost or 0.0)
    job.latency_ms = int(latency_ms or 0)
    job.provider_job_id = provider_job_id or job.provider_job_id
    job.error = None
    return save_video_job(root, job)


def mark_collected(
    root: str | Path | None,
    job: MediaVideoJob,
    *,
    videos: list[dict[str, Any]],
    provider_job_id: str = "",
) -> MediaVideoJob:
    """`collect` 落 `collected` 而不是 `done`（M9-FR18 / B-01）。

    区别是语义而非程度：`done` = 本次请求跑完了；`collected` = 片子是远端先算完、
    我们事后取回的。两者都可能花了钱，但排查资损时要分得清是谁先算的。
    """
    job.state = "collected"
    job.videos = videos or job.videos
    job.progress = 100
    job.provider_job_id = provider_job_id or job.provider_job_id
    job.error = None
    return save_video_job(root, job)


def mark_video_failed(
    root: str | Path | None,
    job: MediaVideoJob,
    error: dict[str, Any],
    *,
    submitted: bool,
    previous: BaseMediaJob | None = None,
) -> MediaVideoJob:
    """`submitted=False` 的失败**不核销**：状态退回 confirmed，确认码仍有效。"""
    next_state = "failed" if submitted else "confirmed"
    check_state_transition(root, job.novel, previous, next_state, job_id=job.job_id)
    job.state = next_state  # type: ignore[assignment]
    job.error = {**error, "detail": sanitize_detail(error.get("detail"))}
    return save_video_job(root, job)


# ------------------------------------------------------------------ 对账


class ReconcileReport(BaseModel):
    """`audit` 的回告：任务记录与产物字节的差异清单。"""

    novel: str
    checked: int = 0
    ok: int = 0
    orphaned: list[str] = Field(
        default_factory=list, description="有 provider_job_id 但本地无产物：先 collect 再谈重试"
    )
    missing_files: list[str] = Field(default_factory=list, description="清单登记了但磁盘上没有")
    untracked_files: list[str] = Field(default_factory=list, description="磁盘上有但清单没登记")
    state_regressions: list[str] = Field(default_factory=list)
    alerts: list[dict[str, Any]] = Field(default_factory=list)


def audit(root: str | Path | None, novel: str) -> ReconcileReport:
    """核对视频任务记录、清单登记与磁盘字节三方一致（M9-FR7）。

    三种差异各有处置：

    - `orphaned`：远端可能已经算完、本地却没落盘 → **先 `collect`**，别急着重跑
      （重跑 = 再花一次钱）；
    - `missing_files`：清单有、磁盘无 → 产物被手工删了，需要重新出片；
    - `untracked_files`：磁盘有、清单无 → 落盘中断，可以补登记也可以清理。
    """
    from ..core.schemas import AssetManifest  # 局部导入，避免循环
    from ..generation.asset_store import load_manifest

    report = ReconcileReport(novel=novel)
    jobs = list_video_jobs(root, novel)
    try:
        manifest: AssetManifest = load_manifest(root, novel)
    except ValueError:
        manifest = AssetManifest(novel=novel)
    records = {item.id: item for item in manifest.videos}
    base = novel_dir(root, novel)

    for job in jobs:
        report.checked += 1
        if job.provider_job_id and job.state in {"submitted", "polling"} and not job.videos:
            report.orphaned.append(job.job_id)
            row = raise_alert(
                root,
                novel,
                ALERT_RECONCILE_MISMATCH,
                job_id=job.job_id,
                detail=f"任务 {job.state} 且有 provider_job_id 但无本地产物",
                provider_job_id=job.provider_job_id,
            )
            report.alerts.append(row)
            continue
        if job.state in _SETTLED_STATES and not job.videos:
            report.state_regressions.append(job.job_id)
            report.alerts.append(
                raise_alert(
                    root,
                    novel,
                    ALERT_RECONCILE_MISMATCH,
                    job_id=job.job_id,
                    detail=f"状态 {job.state} 但产物列表为空",
                )
            )
            continue
        report.ok += 1

    for record in records.values():
        target = base / record.path
        if not target.is_file():
            report.missing_files.append(record.path)
            report.alerts.append(
                raise_alert(
                    root,
                    novel,
                    ALERT_RECONCILE_MISMATCH,
                    job_id=record.job_id,
                    detail=f"清单登记的产物不存在：{record.path}",
                )
            )

    known = {record.path for record in records.values()}
    for job in jobs:
        for item in job.videos:
            path = str(item.get("path") or "")
            if path and path not in known:
                report.untracked_files.append(path)
    return report


def zero_duration_alert(
    root: str | Path | None, novel: str, *, job_id: str, duration: Any
) -> dict[str, Any] | None:
    """零/负时长告警：按秒计费时这种任务算不出账，且多半是上游数据错了。"""
    if isinstance(duration, bool) or not isinstance(duration, int) or duration <= 0:
        return raise_alert(
            root,
            novel,
            ALERT_ZERO_DURATION,
            job_id=job_id,
            detail=f"时长非法：{duration!r}",
            duration=str(duration),
        )
    return None


def duplicate_submit_alert(
    root: str | Path | None, novel: str, job: MediaVideoJob
) -> dict[str, Any]:
    """重复提交告警：同指纹已经提交过（submitted/polling）却又要提交一次。"""
    return raise_alert(
        root,
        novel,
        ALERT_DUPLICATE_SUBMIT,
        job_id=job.job_id,
        detail=f"同指纹任务已是 {job.state}，再次提交会重复计费",
        fingerprint=job.fingerprint[:12],
        state=job.state,
        attempts=job.attempts,
    )


def record_video_usage(
    root: str | Path | None, *, seconds: int, cost: float = 0.0, count: int = 1
) -> None:
    """视频额度按**秒**累计（M9-FR10）；与图片分桶，互不影响。"""
    record_usage(root, cost=cost, count=count, seconds=int(seconds), modality="video")


def video_usage(root: str | Path | None = None) -> dict[str, Any]:
    return today_usage(root, modality="video")


def check_video_quota(root: str | Path | None = None, *, need: int = 0) -> None:
    """视频额度按秒比：已用秒数 + 本条秒数 > 额度 即熔断（M9-FR10）。"""
    check_quota(root, modality="video", need=need)


def next_video_version(directory: Path, asset_name: str) -> int:
    """扫描同条目下已有 `-vN.mp4`，返回 max+1。版本号永不复用。"""
    if not directory.is_dir():
        return 1
    highest = 0
    prefix = f"{asset_name}-v"
    for path in directory.iterdir():
        if not path.is_file() or not path.name.startswith(prefix):
            continue
        tail = path.stem[len(prefix) :]
        if tail.isdigit():
            highest = max(highest, int(tail))
    return highest + 1


def video_id_for(entry_id: str, version: int) -> str:
    """稳定 id：同一条目同一版本永远同一个 id，重跑不产生重复登记。"""
    return "mv-" + hashlib.sha1(f"{entry_id}:v{version}".encode()).hexdigest()[:10]


__all__ = [
    "ALERT_KINDS",
    "ALLOWED_VIDEO_SUFFIXES",
    "VIDEO_DIR",
    "ConfirmationRequired",
    "MediaVideoJob",
    "MediaVideoRecord",
    "QuotaExceeded",
    "ReconcileReport",
    "VideoDurationInvalid",
    "VideoJobNotFound",
    "append_trace",
    "audit",
    "build_video_job",
    "check_confirmation",
    "check_duration",
    "check_video_quota",
    "compute_video_fingerprint",
    "duplicate_submit_alert",
    "list_video_jobs",
    "load_video_job",
    "mark_collected",
    "mark_video_done",
    "mark_video_failed",
    "mark_video_polling",
    "mark_video_submitted",
    "next_video_version",
    "raise_alert",
    "read_ledger",
    "read_trace",
    "record_video_usage",
    "refs_from_job",
    "save_video_job",
    "to_video_request",
    "trace_path",
    "video_dir_for",
    "video_id_for",
    "video_job_id_for",
    "video_usage",
    "zero_duration_alert",
]
