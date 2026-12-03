"""出图任务闸门：指纹、确认码、状态机、日额度。

## 三条硬语义（对齐技能包 `$short-drama-produce` 的 prepare→confirm→run）

1. **不确认不提交**：`preview` 只算账、不花钱；必须拿到与当前指纹绑定的确认码
   `CONFIRM <job_id> <fingerprint[:12]>` 才允许 `generate`。
2. **改了东西旧码自动失效**：指纹 = sha256(提示词正文 hash + provider + model +
   size + ratio + seed + 参考图 hash)。改一个字、换个模型、换个尺寸，指纹就变，
   旧确认码立刻作废——不需要额外的失效通知。
3. **`submitted` 决定是否核销**：本地预检失败（缺 key / 缺模型 / 超额度 / 能力不符）
   一律 `submitted=False`，确认码保留，修好环境可直接重跑；请求一旦发出即为
   `submitted=True`，重试必须重新确认。这是防重复扣费的唯一闸门。

## 为什么状态落文件

出图是**付费且不可撤销**的动作，进程重启、前端刷新、SSE 断开都不该让"这张图到底
提交没有"变成一个谜。所以每次状态变化都原子写 `assets/<小说>/_media/jobs/<job_id>.json`，
`handle_path`（远端任务号）也落在这里——断线后能 `collect` 找回，而不是重新提交。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..generation.asset_store import novel_dir, resolve_root
from .contract import MediaRef, MediaRequest, sanitize_detail

#: 任务状态机。`polling` 是视频专有的中间态（图片同步出图不会停在这里）；
#: `collected` 表示"从远端找回的结果"，与"本地跑完的 done"区分开（M9-FR18）。
JobState = Literal[
    "planned", "confirmed", "submitted", "polling", "done", "failed", "collected"
]

MEDIA_DIR = "_media"
LEDGER_NAME = "_media_ledger.json"
MAX_JOBS = 500


class ConfirmationRequired(ValueError):
    """确认码与当前指纹不匹配（或没确认）。"""


class QuotaExceeded(ValueError):
    """日额度已用完，熔断提交。"""


class BaseMediaJob(BaseModel):
    """图片与视频任务的共同字段（PRD M9-FR2 的 P0-2：抽基类，避免字段深度耦合）。

    ## 为什么抽基类而不是复制一份

    图片与视频的**闸门语义完全一样**：指纹绑定、确认码、submitted 核销、attempts、
    原子落盘。差别只在业务字段（图片有 size/ratio，视频有 duration/首尾帧/motion_id）。
    复制一份 `MediaVideoJob` 会让"改闸门"变成改两处，而闸门是资金底线——漏改一次
    就是重复扣费。所以共同部分提到基类，差异部分由子类补。

    ## 字段口径

    - `prompt_hash` / `fingerprint`：正文本身**不进任务文件**，只存 hash；
    - `state`：`planned → confirmed → submitted → polling → done|failed → collected`；
    - `provider_job_id`：远端任务号，断线后靠它 `collect` 找回，而不是重新提交。
    """

    job_id: str
    novel: str
    prompt_hash: str = Field(description="提示词正文 sha256；正文本身不进任务文件")
    fingerprint: str = Field(description="业务参数 + provider + 参考素材的 sha256")
    provider: str = ""
    model: str = ""
    refs: list[dict[str, Any]] = Field(default_factory=list)
    state: JobState = "planned"
    provider_job_id: str | None = None
    output_dir: str = ""
    error: dict[str, Any] | None = None
    attempts: int = 0
    created_at: str = ""
    updated_at: str = ""

    @property
    def confirmation(self) -> str:
        return f"CONFIRM {self.job_id} {self.fingerprint[:12]}"


class MediaJob(BaseMediaJob):
    """一条出图任务的持久记录。"""

    prompt_id: str
    img_id: str = ""
    title: str = ""
    category: str = ""
    asset_name: str = ""
    size: str = ""
    ratio: str = ""
    seed: int | None = None
    images: list[dict[str, Any]] = Field(default_factory=list)


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def job_id_for(novel: str, prompt_id: str) -> str:
    """一条提示词条目 = 一条稳定任务；版本靠指纹区分，不靠 id 漂移。"""
    digest = hashlib.sha1(f"{novel}:{prompt_id}".encode()).hexdigest()[:10]
    return f"mj-{digest}"


def compute_fingerprint(
    *,
    prompt_hash: str,
    provider: str,
    model: str,
    size: str,
    ratio: str,
    seed: int | None,
    refs: list[dict[str, Any]],
) -> str:
    payload = json.dumps(
        {
            "prompt": prompt_hash,
            "provider": provider,
            "model": model,
            "size": size,
            "ratio": ratio,
            "seed": seed,
            "refs": sorted(
                [{"role": r.get("role"), "sha256": r.get("sha256")} for r in refs],
                key=lambda item: (str(item["role"]), str(item["sha256"])),
            ),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ 路径


def media_dir(root: str | Path | None, novel: str) -> Path:
    return novel_dir(root, novel) / MEDIA_DIR


def jobs_dir(root: str | Path | None, novel: str) -> Path:
    return media_dir(root, novel) / "jobs"


#: 图片任务 id 前缀。视频用 `mv-`，两类任务同住 `_media/jobs/`，靠前缀区分。
IMAGE_PREFIX = "mj-"
VIDEO_PREFIX = "mv-"


def job_path(
    root: str | Path | None, novel: str, job_id: str, *, prefix: str = IMAGE_PREFIX
) -> Path:
    """任务文件路径。id 必须带指定前缀且后缀纯字母数字——防止 `../` 之类的路径穿越。"""
    if not job_id.startswith(prefix) or not job_id[len(prefix) :].isalnum():
        raise ValueError("任务 id 非法")
    return jobs_dir(root, novel) / f"{job_id}.json"


def _atomic_json(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".media-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(document, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def load_job(root: str | Path | None, novel: str, job_id: str) -> MediaJob | None:
    path = job_path(root, novel, job_id)
    if not path.exists():
        return None
    try:
        return MediaJob.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_job(root: str | Path | None, job: MediaJob) -> MediaJob:
    job.updated_at = utc_now()
    _atomic_json(job_path(root, job.novel, job.job_id), job.model_dump(mode="json"))
    return job


def list_jobs(root: str | Path | None, novel: str) -> list[MediaJob]:
    directory = jobs_dir(root, novel)
    if not directory.is_dir():
        return []
    jobs: list[MediaJob] = []
    for path in sorted(directory.glob(f"{IMAGE_PREFIX}*.json")):
        try:
            jobs.append(MediaJob.model_validate_json(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return jobs


# ------------------------------------------------------------------ 日额度


def ledger_path(root: str | Path | None = None) -> Path:
    return resolve_root(root) / LEDGER_NAME


def read_ledger(root: str | Path | None = None) -> dict[str, Any]:
    path = ledger_path(root)
    if not path.exists():
        return {"days": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"days": {}}
    if not isinstance(payload, dict) or not isinstance(payload.get("days"), dict):
        return {"days": {}}
    return payload


def today_usage(root: str | Path | None = None, *, modality: str = "image") -> dict[str, Any]:
    """今日用量。`modality` 取 `image` / `video`，两个模态各自独立计数。

    ## 为什么按模态分桶

    图片按张计费、视频按秒计费，两者**不能共用一个计数器**：图片额度用完了，
    视频额度不该跟着熔断（反之亦然）。所以账本每天一条记录，里面按模态再分一层：

    ```
    {"days": {"2026-12-03": {"image": {"submitted": 3, "cost": 1.2},
                             "video": {"submitted": 1, "cost": 0.0, "seconds": 8}}}}
    ```

    旧账本（没有模态层的 `{"submitted": n, "cost": x}`）**按图片读**——那时只有图片，
    这样升级后历史额度不会被清零。
    """
    day = date.today().isoformat()
    raw = read_ledger(root)["days"].get(day) or {}
    entry = _bucket(raw, modality)
    quota = _quota_for(modality)
    submitted = int(entry.get("submitted") or 0)
    seconds = int(entry.get("seconds") or 0)
    # `remaining` 必须用**与额度同一量纲**的已用量来算：图片额度按张、视频额度按秒。
    # 视频这里若拿 submitted（次数）去减秒额度，会算出"还剩 77 秒"这种假余量（P-2）。
    used = seconds if modality == "video" else submitted
    return {
        "date": day,
        "modality": modality,
        "submitted": submitted,
        "seconds": seconds,
        "cost": float(entry.get("cost") or 0.0),
        "quota": quota,
        "remaining": max(0, quota - used) if quota else None,
    }


def _bucket(raw: dict[str, Any], modality: str) -> dict[str, Any]:
    """从一天的账本里取某个模态的桶；兼容没有模态层的旧格式。"""
    nested = raw.get(modality)
    if isinstance(nested, dict):
        return nested
    if modality == "image" and ("submitted" in raw or "cost" in raw):
        return raw  # 旧格式：只有图片，直接当图片桶
    return {}


def _quota_for(modality: str) -> int:
    from .settings import settings as media_settings

    if modality == "video":
        return int(getattr(media_settings, "video_daily_quota", 0) or 0)
    return int(media_settings.daily_quota or 0)


def check_quota(
    root: str | Path | None = None, *, modality: str = "image", need: int = 0
) -> None:
    """提交前调用。超限抛 `QuotaExceeded`——这属于本地预检，不核销确认码。

    ## 两个模态的额度单位不同

    图片按**张**计（额度 = 今天还能提交几次），视频按**秒**计（额度 = 今天还能出多少秒）。
    所以视频闸门比的是"已用秒数 + 本次秒数 > 额度"，而不是提交次数——按次数比会让
    额度 60 秒的配置在出了 60 条 1 秒片之后才熔断，等于没有闸门。
    """
    quota = _quota_for(modality)
    if quota <= 0:
        return
    usage = today_usage(root, modality=modality)
    if modality == "video":
        if usage["seconds"] + max(0, int(need)) > quota:
            raise QuotaExceeded(
                f"今日视频额度 {quota} 秒，已用 {usage['seconds']} 秒，本条约 {need} 秒，"
                "熔断停止；明日再跑或调整 MEDIA_VIDEO_DAILY_QUOTA"
            )
        return
    if usage["submitted"] >= quota:
        raise QuotaExceeded(
            f"今日提交已达上限 {quota} 次，熔断停止；明日再跑或调整 MEDIA_DAILY_QUOTA"
        )


def record_usage(
    root: str | Path | None,
    *,
    cost: float = 0.0,
    count: int = 1,
    seconds: int = 0,
    modality: str = "image",
) -> None:
    """只在请求**真正发出后**调用（成功或失败都算一次提交）。

    视频额外累计 `seconds`：按秒计费的额度闸门要的是"今天已经出/提交了多少秒"，
    不是"提交了几次"。两者都记，报表才说得清。
    """
    path = ledger_path(root)
    document = read_ledger(root)
    day = date.today().isoformat()
    day_entry = document["days"].setdefault(day, {})
    # 旧格式（无模态层）先原地升级成图片桶，避免历史数据被覆盖。
    if "submitted" in day_entry or "cost" in day_entry:
        legacy = {"submitted": day_entry.pop("submitted", 0), "cost": day_entry.pop("cost", 0.0)}
        day_entry.setdefault("image", legacy)
    bucket = day_entry.setdefault(modality, {})
    bucket["submitted"] = int(bucket.get("submitted") or 0) + count
    bucket["cost"] = round(float(bucket.get("cost") or 0.0) + cost, 4)
    if modality == "video":
        bucket["seconds"] = int(bucket.get("seconds") or 0) + int(seconds or 0)
    document["updated_at"] = utc_now()
    days = document["days"]
    for stale in sorted(days)[:-60]:
        days.pop(stale, None)
    _atomic_json(path, document)


# ------------------------------------------------------------------ 建任务


def build_job(
    *,
    novel: str,
    prompt_id: str,
    img_id: str,
    title: str,
    category: str,
    asset_name: str,
    body: str,
    provider: str,
    model: str,
    size: str,
    ratio: str,
    seed: int | None,
    refs: list[MediaRef],
    output_dir: str,
) -> MediaJob:
    """由提示词正文与当前配置算出一条任务；指纹变化即视为新版本。"""
    ref_payload: list[dict[str, Any]] = []
    for ref in refs:
        path = Path(ref.path)
        ref_payload.append(
            {
                "role": ref.role,
                "path": str(path),
                "label": ref.label,
                "sha256": _file_sha256(path),
            }
        )
    prompt_hash = sha256_text(body)
    return MediaJob(
        job_id=job_id_for(novel, prompt_id),
        novel=novel,
        prompt_id=prompt_id,
        img_id=img_id,
        title=title,
        category=category,
        asset_name=asset_name,
        prompt_hash=prompt_hash,
        fingerprint=compute_fingerprint(
            prompt_hash=prompt_hash,
            provider=provider,
            model=model,
            size=size,
            ratio=ratio,
            seed=seed,
            refs=ref_payload,
        ),
        provider=provider,
        model=model,
        size=size,
        ratio=ratio,
        seed=seed,
        refs=ref_payload,
        output_dir=output_dir,
        created_at=utc_now(),
        updated_at=utc_now(),
    )


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def to_request(job: MediaJob, prompt: str) -> MediaRequest:
    """任务记录 + 当前正文 → provider 请求。正文每次从文件读，任务里只有 hash。"""
    return MediaRequest(
        modality="image",
        prompt=prompt,
        refs=[
            MediaRef(
                # role 是 Literal 别名，不能当函数调用；交给 pydantic 校验取值。
                role=ref["role"],
                path=Path(ref["path"]),
                label=str(ref.get("label") or ""),
            )
            for ref in job.refs
        ],
        size=job.size,
        ratio=job.ratio,
        seed=job.seed,
        n=1,
    )


def check_confirmation(job: MediaJob, confirmation: str) -> None:
    """确认码必须与**当前**指纹逐字一致；不匹配一律拒绝，不做模糊匹配。"""
    expected = job.confirmation
    if (confirmation or "").strip() != expected:
        raise ConfirmationRequired(
            f"确认码不匹配。当前任务指纹已变化，请重新预览并确认：{expected}"
        )


def mark_submitted(root: str | Path | None, job: MediaJob) -> MediaJob:
    job.state = "submitted"
    job.attempts += 1
    job.error = None
    return save_job(root, job)


def mark_done(
    root: str | Path | None,
    job: MediaJob,
    *,
    images: list[dict[str, Any]],
    provider_job_id: str | None = None,
) -> MediaJob:
    job.state = "done"
    job.images = images
    job.provider_job_id = provider_job_id or job.provider_job_id
    job.error = None
    return save_job(root, job)


def mark_failed(
    root: str | Path | None, job: MediaJob, error: dict[str, Any], *, submitted: bool
) -> MediaJob:
    """`submitted=False` 的失败**不核销**：状态退回 confirmed，确认码仍有效。"""
    job.state = "failed" if submitted else "confirmed"
    job.error = {**error, "detail": sanitize_detail(error.get("detail"))}
    return save_job(root, job)
