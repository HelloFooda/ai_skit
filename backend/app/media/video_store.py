"""出片落盘：`视频/` 目录、版本号、sidecar、清单索引、路径安全。

## 目录与命名

```
assets/<小说名>/<分类目录>/<条目名>/
├── <条目名>.md
├── <条目名>-图片提示词.md
├── 图片/                        # 设定图（M4）
└── 视频/                        # ★ 本模块负责
    ├── <条目名>-v1.mp4
    ├── <条目名>-v1.json         # sidecar：完整技术档案
    └── <条目名>-v2.mp4
```

**换版不删旧片**：`<条目名>-v1.mp4` 留着能退。版本号取该条目已有最大版本 +1，
永不复用；因此"这条片子是哪次生成的"永远可回溯。

## 为什么视频也挂在条目目录而不是章节目录

一条 `MOTION-...` 可能被多个 `GROUP-...` 引用，而"这条片子属于谁"的稳定答案在条目
（角色/场景/道具）——章节只是提示词的组织方式。挂在条目下才能和 `图片/` 并排看，
也才能沿用同一套版本号与清单结构。

## 职责切分

- **manifest.videos[]**：索引，只放列表页要用的字段（路径 / 版本 / 时长 / 摘要 / 是否选用）；
- **sidecar `<条目名>-vN.json`**：单条片子的完整技术档案（指纹、seed、参数、耗时、成本、
  provider 追加尾巴、提示词 hash、远端任务号）。技术细节只在这里，清单不被撑爆。

## 路径安全

所有对外路径（`GET /api/media/video/file?path=`）都必须 resolve 后落在**该小说目录内**，
且后缀只允许 mp4/mov/webm；清单里没有登记的路径同样拒绝读。
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from ..core.schemas import MediaVideoRecord
from ..generation.asset_store import (
    load_manifest,
    novel_dir,
    resolve_root,
    save_manifest,
)
from .video_jobs import (
    ALLOWED_VIDEO_SUFFIXES,
    VIDEO_DIR,
    next_video_version,
    utc_now,
    video_id_for,
)


class VideoNotFound(ValueError):
    """清单里没有这条片子，或文件已不在磁盘上。"""


class VideoPathRejected(ValueError):
    """路径越界或后缀不允许。"""


def _atomic_json(path: Path, document: dict[str, Any]) -> None:
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".vid-", suffix=".tmp", dir=str(path.parent))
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


def _safe_relative(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError as exc:
        raise VideoPathRejected(f"路径越界：{path}") from exc


def save_video(
    root: str | Path | None,
    *,
    entry_id: str,
    chapter: str = "",
    kind: str,
    source: Path,
    job: dict[str, Any],
    provider_result: dict[str, Any],
    duration: int,
    first_frame: str = "",
    last_frame: str = "",
) -> MediaVideoRecord:
    """把 provider 产出的文件收进 `视频/`，写 sidecar，登记清单。

    `source` 是 provider 写在自己临时目录里的文件；这里**移动**（不是复制）到最终位置，
    避免同一条片子占两份磁盘。文件名由版本号决定，与源文件名无关。
    """
    from ..generation.video_prompts import locate_entry
    from .video_jobs import video_dir_for

    located = locate_entry(root, entry_id, chapter=chapter)
    if located is None:
        raise VideoNotFound(f"未找到视频提示词条目：{entry_id}（章节：{chapter or '不限'}）")
    novel, directory = video_dir_for(root, entry_id, chapter=chapter)
    manifest = load_manifest(root, novel)
    # 文件名取条目 id（MOTION-EP001-001-v1.mp4）：视频是逐镜产物，没有单一资产名可用。
    asset_name = entry_id
    directory.mkdir(parents=True, exist_ok=True)
    version = next_video_version(directory, asset_name)
    suffix = Path(source).suffix.lower() or ".mp4"
    if suffix not in ALLOWED_VIDEO_SUFFIXES:
        suffix = ".mp4"
    target = directory / f"{asset_name}-v{version}{suffix}"
    sidecar = directory / f"{asset_name}-v{version}.json"
    base = novel_dir(root, novel)

    # 同一文件系统内 rename 即可；跨盘退化为拷贝 + 删除。
    try:
        os.replace(source, target)
    except OSError:
        target.write_bytes(Path(source).read_bytes())
        try:
            Path(source).unlink()
        except OSError:
            pass

    content = target.read_bytes()
    record = MediaVideoRecord(
        id=video_id_for(entry_id, version),
        entry_id=entry_id,
        chapter=chapter or located.chapter,
        kind=kind,  # type: ignore[arg-type]
        prompt_id=located.video_id,
        novel=novel,
        category="",
        asset_name=asset_name,
        version=version,
        path=_safe_relative(target, base),
        sidecar=_safe_relative(sidecar, base),
        mime=str(provider_result.get("mime") or "video/mp4"),
        bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        duration=int(duration),
        width=provider_result.get("width"),
        height=provider_result.get("height"),
        provider=str(job.get("provider") or ""),
        model=str(job.get("model") or ""),
        ratio=str(job.get("ratio") or ""),
        seed=job.get("seed"),
        first_frame=first_frame,
        last_frame=last_frame,
        fingerprint=str(job.get("fingerprint") or ""),
        job_id=str(job.get("job_id") or ""),
        provider_job_id=str(job.get("provider_job_id") or ""),
        selected=False,
        created_at=utc_now(),
    )
    # 新出的版本即当前选用版（旧版留着能退）；人工可用 /select 切回任意旧版。
    # **先定选用标记、再写档案**：sidecar 是这条片子的完整技术档案，其中的 `selected`
    # 必须与清单一致；反过来写会让每一份档案都永久记着 `false`，看档案的人以为它不是当前版。
    record.selected = True
    for item in manifest.videos:
        if item.entry_id == entry_id:
            item.selected = False

    _atomic_json(
        sidecar,
        {
            **record.model_dump(mode="json"),
            "prompt_hash": str(job.get("prompt_hash") or ""),
            "usage": provider_result.get("usage") or {},
            "cost_estimate": provider_result.get("cost_estimate"),
            "latency_ms": provider_result.get("latency_ms"),
            "appended_suffix": provider_result.get("appended_suffix") or "",
            "meta": provider_result.get("meta") or {},
        },
    )
    manifest.videos = [item for item in manifest.videos if item.id != record.id] + [record]
    save_manifest(root, novel, manifest)
    return record


def list_videos(
    root: str | Path | None, novel: str, *, entry_id: str = ""
) -> list[MediaVideoRecord]:
    manifest = load_manifest(root, novel)
    items = [item for item in manifest.videos if not entry_id or item.entry_id == entry_id]
    return sorted(items, key=lambda item: (item.asset_name, item.version))


def _locate(root: str | Path | None, video_id: str) -> tuple[str, Any, MediaVideoRecord]:
    base = resolve_root(root)
    if not base.is_dir():
        raise VideoNotFound(f"未找到视频：{video_id}")
    for child in sorted(base.iterdir()):
        if not child.is_dir():
            continue
        try:
            manifest = load_manifest(base, child.name)
        except ValueError:
            continue
        for item in manifest.videos:
            if item.id == video_id:
                return child.name, manifest, item
    raise VideoNotFound(f"未找到视频：{video_id}")


def select_video(root: str | Path | None, video_id: str) -> MediaVideoRecord:
    """选定某条目的当前版本：同条目其它版本自动取消选用（一条目只有一个当前版）。"""
    novel, manifest, target = _locate(root, video_id)
    for item in manifest.videos:
        if item.entry_id == target.entry_id:
            item.selected = item.id == video_id
    save_manifest(root, novel, manifest)
    return target


def resolve_video_file(root: str | Path | None, novel: str, relative: str) -> Path:
    """`GET /api/media/video/file` 的路径校验：必须在小说目录内、后缀合法、文件存在。"""
    base = novel_dir(root, novel)
    raw = (relative or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or ".." in raw.split("/"):
        raise VideoPathRejected(f"路径非法：{relative}")
    target = (base / raw).resolve()
    if base not in target.parents:
        raise VideoPathRejected(f"路径越界：{relative}")
    if target.suffix.lower() not in ALLOWED_VIDEO_SUFFIXES:
        raise VideoPathRejected("只允许读取 mp4 / mov / webm")
    if not target.is_file():
        raise VideoNotFound(f"文件不存在：{relative}")
    return target


def read_video_sidecar(root: str | Path | None, video_id: str) -> dict[str, Any]:
    novel, _, record = _locate(root, video_id)
    path = (novel_dir(root, novel) / record.sidecar).resolve()
    if not path.is_file():
        return record.model_dump(mode="json")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return record.model_dump(mode="json")
    return payload if isinstance(payload, dict) else record.model_dump(mode="json")


def find_by_fingerprint(
    root: str | Path | None, novel: str, *, entry_id: str, fingerprint: str
) -> MediaVideoRecord | None:
    """同指纹已成功出片则直接返回——幂等（M9-FR6），绝不重复提交。"""
    for item in list_videos(root, novel):
        if item.entry_id == entry_id and item.fingerprint == fingerprint:
            return item
    return None


__all__ = [
    "VIDEO_DIR",
    "VideoNotFound",
    "VideoPathRejected",
    "find_by_fingerprint",
    "list_videos",
    "read_video_sidecar",
    "resolve_video_file",
    "save_video",
    "select_video",
]
