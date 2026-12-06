"""会话记录存储原语：JSON 文件 + 一份索引，路径安全、原子写、索引可重建。

## 为什么是 JSON 文件而不是数据库

会话是「高频追加、需要按时间排序」的数据，用 SQLite 当然更顺；但项目既有的架构
决策是「文件系统 + JSON 清单，无 ORM/DB」（PRD 4.3），资产、提示词、分镜全部只落文件。
为一个会话列表引入第二套存储形态，会让「正文只在文件里、清单只存索引」这条口径
在项目里出现例外。JSON 在单机单用户、几百个会话的量级下读写都是毫秒级，
还能直接 `git diff` 看内容。

代价是「追加一条消息要重写整份文件」——用**索引分离**解决：列表页只读 `_index.json`，
不扫目录、不读会话正文，写放大因此只发生在当前正在对话的那一个文件上。

## 两个文件的分工

```
<asset_root>/_sessions/
├── _index.json          # 所有会话的摘要（列表页只读它）
├── <session_id>.json    # 单个会话的完整消息
└── _trash/              # 软删除的会话（可恢复）
```

- **索引是缓存，不是事实源**：`<id>.json` 才是。索引损坏或与磁盘不一致时，
  `rebuild_index()` 扫一遍目录就能修好。
- **先写会话、再写索引**：会话写失败就整体失败（不产生半截状态）；
  索引写失败只意味着列表暂时看不到它，`rebuild_index()` 能补回来。

## 路径安全

`session_id` 只允许 `[A-Za-z0-9_-]`，且 `resolve()` 后父目录必须仍是 `_sessions/`。
禁止借 id 跳出目录读写 `<asset_root>` 之外的文件。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from ..core.config import settings
from ..generation.asset_store import AssetNotFound, resolve_root

#: 会话目录名。以 `_` 开头，与 `_manifest.json` / `_media/` / `_trash/` 同一约定；
#: `asset_store.list_novels()` 只认含 `_manifest.json` 的**目录**，不会把它误当小说。
SESSIONS_DIR = "_sessions"
INDEX_NAME = "_index.json"
TRASH_DIR = "_trash"
INDEX_VERSION = 1
#: 会话 id 白名单：生成侧用 `s-<hex>`，这里放宽到字母数字与下划线连字符。
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def sessions_dir(root: str | Path | None = None) -> Path:
    """会话根目录：`settings.session_dir` > `<asset_root>/_sessions`。

    走 `resolve_root` 打底，保证与资产同根——单测的 `asset_root` 隔离因此自动生效。
    """
    raw = settings.session_dir
    if raw:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = resolve_root(root).parent / path
        return path.resolve()
    return resolve_root(root) / SESSIONS_DIR


def session_path(root: str | Path | None, session_id: str) -> Path:
    """`<sessions_dir>/<id>.json`，校验 id 后返回。非法或越界抛 `AssetNotFound`。"""
    if not _ID_RE.match(str(session_id or "")):
        raise AssetNotFound(f"会话 id 非法：{session_id}")
    base = sessions_dir(root)
    target = (base / f"{session_id}.json").resolve()
    if target.parent != base.resolve():
        raise AssetNotFound(f"会话 id 越界：{session_id}")
    return target


def _atomic_write(path: Path, text: str) -> None:
    """临时文件 + `os.replace`：要么完整写入，要么原文件不动。

    与 `asset_store._atomic_write` 同一套语义（`mkstemp` + `os.fdopen` 而非
    `NamedTemporaryFile`，后者在 Windows 上文件句柄未关闭时无法 replace）。
    不直接 import 那个私有函数：跨模块借用私有名会让两个包互相绑死。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=".session-", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _empty_index() -> dict:
    return {"version": INDEX_VERSION, "sessions": []}


def load_index(root: str | Path | None = None) -> dict:
    """读索引。文件不存在或损坏都返回空索引——列表空着比 500 好，能靠 rebuild 修回。"""
    path = sessions_dir(root) / INDEX_NAME
    if not path.is_file():
        return _empty_index()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty_index()
    if not isinstance(payload, dict) or not isinstance(payload.get("sessions"), list):
        return _empty_index()
    return payload


def save_index(root: str | Path | None, index: dict) -> None:
    _atomic_write(
        sessions_dir(root) / INDEX_NAME,
        json.dumps(index, ensure_ascii=False, indent=2),
    )


def load_session(root: str | Path | None, session_id: str) -> dict:
    """读单个会话。不存在抛 `AssetNotFound`（路由层映射成 404）。"""
    path = session_path(root, session_id)
    if not path.is_file():
        raise AssetNotFound(f"会话不存在：{session_id}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AssetNotFound(f"会话文件损坏：{session_id}：{exc}") from exc
    if not isinstance(payload, dict):
        raise AssetNotFound(f"会话文件格式非法：{session_id}")
    payload.setdefault("messages", [])
    return payload


def save_session(root: str | Path | None, session: dict, index: dict) -> None:
    """先写会话文件，成功后再写索引。

    顺序不能反：索引里出现一条指向不存在文件的记录，列表就会显示点进去 404 的
    幽灵会话；反过来（文件在、索引没有）只是列表暂时少一条，`rebuild_index()` 能补。
    """
    _atomic_write(
        session_path(root, session["id"]),
        json.dumps(session, ensure_ascii=False, indent=2),
    )
    save_index(root, index)


#: 回收站文件名里的分隔符。与 `service.TRASH_SEP` 同值——store 不 import service
#: （service 依赖 store，反向会循环），这个字符只在两处出现，改动要一起改。
_TRASH_SEP = "~"


def rebuild_index(root: str | Path | None = None) -> dict:
    """扫 `_sessions/*.json` 与 `_sessions/_trash/*.json` 重建索引，跳过损坏文件。

    用于索引丢失、手工拷入会话文件、或索引与磁盘不一致的场景。
    按 `updated_at` 倒序，与列表页的展示顺序一致。

    **必须同时扫回收站**：只扫活会话的话，索引一丢，回收站里的会话就永久失联——
    文件还在磁盘上，但列表看不到、`restore` 报「没有这个会话」、`purge` 也删不掉。
    这正好是「索引丢失后用户以为全丢了」的反面：回收站成了单向黑洞。
    回收站文件名形如 `<时间戳>~<id>~<标题>.json`，id 从文件名反解。
    """
    base = sessions_dir(root)
    rows: list[dict] = []
    for path, deleted in _index_sources(base):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict) or not payload.get("id"):
            continue
        row = _summary(payload)
        if deleted and not row.get("deleted_at"):
            # 回收站文件里的 deleted_at 可能缺失（手工挪进来的），按文件名补一个
            row["deleted_at"] = _trash_stamp(path.name)
        rows.append(row)
    rows.sort(key=lambda r: r.get("updated_at", ""), reverse=True)
    index = {"version": INDEX_VERSION, "sessions": rows}
    save_index(root, index)
    return index


def _index_sources(base: Path):
    """产出 `(路径, 是否在回收站)`。"""
    if not base.is_dir():
        return
    for path in sorted(base.glob("*.json")):
        if path.name == INDEX_NAME:
            continue
        yield path, False
    trash = base / TRASH_DIR
    if trash.is_dir():
        for path in sorted(trash.glob("*.json")):
            yield path, True


def _trash_stamp(name: str) -> str:
    """从 `<YYYYMMDD-HHMMSS>~<id>~<标题>.json` 取时间戳，转成 ISO 便于排序。"""
    stamp = name.split(_TRASH_SEP, 1)[0]
    try:
        parsed = datetime.strptime(stamp, "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return ""
    return parsed.isoformat()


def _summary(session: dict) -> dict:
    """会话正文 → 索引行。字段与 `schemas.SessionSummary` 对齐。"""
    messages = session.get("messages") or []
    return {
        "id": session.get("id", ""),
        "title": session.get("title", "新会话"),
        "created_at": session.get("created_at", ""),
        "updated_at": session.get("updated_at", ""),
        "novel": session.get("novel", ""),
        "chapters": session.get("chapters", 0),
        "messages": len(messages),
        "deleted_at": session.get("deleted_at"),
    }
