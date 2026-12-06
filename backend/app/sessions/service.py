"""会话业务规则：id、标题推导、追加消息、章数聚合、软删除与恢复。

## 为什么章数要在这里聚合

会话列表的角标显示「N 章」。旧前端（`App.vue` 的 `sessions` computed）取的是
**生成次数**（`messages.filter(kind === "result").length`）——一次生成三章会显示
「1 章」。章数必须由后端从 `result` 消息的 `meta.chapters` 里累加，且**在追加时
增量更新进索引**，列表接口不重算：否则每次打开列表都要把所有会话的消息读一遍。

## 标题规则

标题取**首条 user 消息**的首个非空行（截 40 字），之后不再被后续消息覆盖——
用户在会话里聊十轮，列表上仍然是开头那句，这才是"这条会话是关于什么的"。
显式传入的标题（`create_session(title=...)`）优先，不被推导覆盖。

## 软删除

删除 = 把文件挪进 `_sessions/_trash/`，并在索引里给该行打 `deleted_at`。
**索引行不删**，否则恢复时无从知道它原本叫什么、什么时候建的。
彻底删除才真删文件 + 摘掉索引行。
"""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path

from ..generation.asset_store import AssetNotFound
from . import store

#: 标题最大长度。列表栏 300px 宽，40 字已经要截断显示了。
MAX_TITLE_CHARS = 40
#: 会话内消息上限。超过后仍可继续对话，但前端应提示开新会话——
#: 单文件无限增长会让每次追加的重写成本线性上升。
MAX_MESSAGES = 200
#: 回收站目录名分隔符，与 `asset_store.TRASH_SEP` 同理由：标题常带 `-`。
TRASH_SEP = "~"

#: 按会话 id 的写锁。`append_message` 是「读整份文件 → 改 → 写回」，
#: 没有锁时并发追加会互相覆盖：实测 6 线程 × 10 条 = 60 条，只剩 13 条，零报错。
#: 这不是理论风险——前端 AIGC 的 `appendSessionMessage` 与自由对话的落库是两条
#: 独立请求，快速连点或流未结束就切模式都会并发写同一个会话文件。
#:
#: 用进程内锁而不是 `fcntl.flock`：本项目是单机单进程 uvicorn，跨进程并发不在
#: 支持范围内；`flock` 在 macOS 上语义还有坑（对同一 fd 重入不阻塞）。
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(session_id: str) -> threading.Lock:
    """取该会话的写锁，没有就建。"""
    with _LOCKS_GUARD:
        lock = _LOCKS.get(session_id)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[session_id] = lock
        return lock


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def derive_title(text: str) -> str:
    """首个非空行，截 40 字；全空则「新会话」。"""
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:MAX_TITLE_CHARS]
    return "新会话"


def new_session_id() -> str:
    """`s-<sha1[:12]>`。用时间戳 + 随机数做输入，避免同一秒建两个会话撞 id。"""
    seed = f"{_now()}:{secrets.token_hex(8)}"
    return f"s-{hashlib.sha1(seed.encode()).hexdigest()[:12]}"


def count_chapters(messages: list[dict]) -> int:
    """累计章数：所有 `kind == "result"` 消息的 `meta.chapters` 长度之和。"""
    total = 0
    for message in messages:
        if message.get("kind") != "result":
            continue
        chapters = (message.get("meta") or {}).get("chapters") or []
        if isinstance(chapters, list):
            total += len(chapters)
    return total


def _new_session(title: str) -> dict:
    stamp = _now()
    return {
        "version": store.INDEX_VERSION,
        "id": new_session_id(),
        "title": title or "新会话",
        "created_at": stamp,
        "updated_at": stamp,
        "novel": "",
        "chapters": 0,
        "deleted_at": None,
        "messages": [],
    }


def create_session(root: str | Path | None = None, title: str = "新会话") -> dict:
    """建一个空会话并写盘。返回完整会话 dict。"""
    session = _new_session(title)
    index = store.load_index(root)
    index["sessions"].insert(0, store._summary(session))
    store.save_session(root, session, index)
    return session


def append_message(
    root: str | Path | None,
    session_id: str,
    *,
    role: str,
    kind: str,
    mode: str,
    content: str = "",
    meta: dict | None = None,
) -> dict:
    """追加一条消息，刷新 `updated_at` / 标题 / 章数 / 小说，并同步索引。

    返回新消息本身（含 `seq`）。会话不存在抛 `AssetNotFound`。
    """
    with _lock_for(session_id):
        return _append_locked(
            root, session_id, role=role, kind=kind, mode=mode, content=content, meta=meta
        )


def _append_locked(
    root: str | Path | None,
    session_id: str,
    *,
    role: str,
    kind: str,
    mode: str,
    content: str,
    meta: dict | None,
) -> dict:
    """`append_message` 的实体，调用方必须已持有该会话的写锁。"""
    session = store.load_session(root, session_id)
    messages = session.setdefault("messages", [])
    message = {
        "seq": len(messages) + 1,
        "role": role,
        "kind": kind,
        "mode": mode,
        "content": content or "",
        "meta": meta or {},
        "created_at": _now(),
    }
    messages.append(message)
    session["updated_at"] = message["created_at"]
    session["chapters"] = count_chapters(messages)

    # 标题：只在首条 user 消息时由内容推导，且不覆盖显式标题
    if role == "user" and session.get("title") in ("", "新会话"):
        session["title"] = derive_title(content)
    # 小说：取最近一条带 novel_title 的消息，供列表筛选
    novel = (meta or {}).get("novel_title")
    if novel:
        session["novel"] = str(novel)

    index = store.load_index(root)
    _upsert(index, store._summary(session))
    store.save_session(root, session, index)
    return message


def _upsert(index: dict, row: dict) -> None:
    """按 id 替换或插入索引行，并保持 `updated_at` 倒序。"""
    rows = [r for r in index.get("sessions", []) if r.get("id") != row.get("id")]
    rows.append(row)
    rows.sort(key=lambda r: r.get("updated_at", ""), reverse=True)
    index["sessions"] = rows


def list_sessions(
    root: str | Path | None = None, include_deleted: bool = False
) -> list[dict]:
    """读索引。默认排除已删；`include_deleted=True` 时只返回回收站里的。

    `include_deleted` 不是"包含"，而是"只看已删"——列表页与回收站是两个视图，
    混在一起会让前端不得不自己过滤，容易漏掉一边。

    **索引为空时自动重建一次**：`load_index` 对损坏/缺失的索引返回空索引（列表空着
    比 500 好），但如果就此返回空列表，磁盘上的会话文件永远不会被发现——用户会以为
    所有会话都丢了，而且没有任何入口能找回。这里兜一道：索引里一条都没有、磁盘上
    却有会话文件时，说明索引丢了或坏了，扫盘重建。

    只在"索引空"时触发，不在"索引少几条"时触发：后者可能是并发写入的正常中间态，
    每次列表都扫盘会让列表页变成 O(文件数) 的磁盘遍历。
    """
    index = store.load_index(root)
    rows = index.get("sessions", [])
    if not rows:
        rebuilt = store.rebuild_index(root)
        if rebuilt.get("sessions"):
            rows = rebuilt["sessions"]
    if include_deleted:
        return [r for r in rows if r.get("deleted_at")]
    return [r for r in rows if not r.get("deleted_at")]


def _trash_path(root: str | Path | None, session: dict) -> Path:
    """回收站落点：`<时间戳>~<id>~<净化标题>.json`。同秒撞名加序号。"""
    base = store.sessions_dir(root) / store.TRASH_DIR
    base.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    title = "".join(c for c in str(session.get("title") or "") if c not in '<>:"/\\|?*')[:40]
    stem = f"{stamp}{TRASH_SEP}{session['id']}{TRASH_SEP}{title or '未命名'}"
    target = base / f"{stem}.json"
    seq = 2
    while target.exists():
        target = base / f"{stem}{TRASH_SEP}{seq}.json"
        seq += 1
    return target


def delete_session(root: str | Path | None, session_id: str) -> dict:
    """软删除：文件挪进回收站，索引行打 `deleted_at`（不摘除）。"""
    session = store.load_session(root, session_id)
    if session.get("deleted_at"):
        raise AssetNotFound(f"会话已在回收站：{session_id}")
    source = store.session_path(root, session_id)
    target = _trash_path(root, session)
    try:
        os.replace(source, target)
    except OSError:
        # 跨设备时 os.replace 失败，退化成 move（回收站与资产通常同盘，退路只是保险）
        shutil.move(str(source), str(target))

    session["deleted_at"] = _now()
    index = store.load_index(root)
    _upsert(index, store._summary(session))
    try:
        store.save_index(root, index)
    except BaseException:
        # 索引写失败必须把文件挪回来，否则留下一条「列表里活着、点进去 404」的幽灵行：
        # 文件已在回收站，索引却还说它没删。`save_session` 特意选了「先文件后索引」
        # 的安全顺序，这里挪文件在前是为了让「文件已进回收站」先成立，
        # 那就必须配一条回滚，否则两个顺序各留一种坏状态。
        try:
            os.replace(target, source)
        except OSError:
            pass
        raise
    relative = target.relative_to(store.sessions_dir(root)).as_posix()
    return {"id": session_id, "trash_path": f"{store.SESSIONS_DIR}/{relative}", "files": 1}


def restore_session(root: str | Path | None, session_id: str) -> dict:
    """从回收站恢复：文件挪回原位，`deleted_at` 清空。"""
    index = store.load_index(root)
    row = next((r for r in index.get("sessions", []) if r.get("id") == session_id), None)
    if row is None or not row.get("deleted_at"):
        raise AssetNotFound(f"回收站里没有这个会话：{session_id}")

    base = store.sessions_dir(root) / store.TRASH_DIR
    candidates = sorted(base.glob(f"*{TRASH_SEP}{session_id}{TRASH_SEP}*.json"))
    if not candidates:
        raise AssetNotFound(f"回收站里找不到会话文件：{session_id}")
    # 同一 id 可能被删过多次（删→恢复→再删），取**时间戳最新**的那份。
    # 文件名形如 `<YYYYMMDD-HHMMSS>~<id>~<标题>.json`，同秒撞名会加 `~2` 后缀，
    # 所以不能靠字符串排序猜——显式按前缀时间戳排，同秒再按完整名定序。
    source = max(
        candidates,
        key=lambda path: (path.name.split(TRASH_SEP, 1)[0], path.name),
    )
    destination = store.session_path(root, session_id)
    if destination.exists():
        raise AssetNotFound(f"会话文件已存在，不能恢复覆盖：{session_id}")
    try:
        os.replace(source, destination)
    except OSError:
        shutil.move(str(source), str(destination))

    session = store.load_session(root, session_id)
    session["deleted_at"] = None
    row["deleted_at"] = None
    _upsert(index, row)
    store.save_session(root, session, index)
    return {"id": session_id, "trash_path": "", "files": 1}


def purge_session(root: str | Path | None, session_id: str) -> dict:
    """彻底删除：真删文件（含回收站里那份），并从索引摘除。不可恢复。"""
    index = store.load_index(root)
    rows = index.get("sessions", [])
    row = next((r for r in rows if r.get("id") == session_id), None)
    if row is None:
        raise AssetNotFound(f"会话不存在：{session_id}")

    files = 0
    live = store.session_path(root, session_id)
    if live.is_file():
        live.unlink()
        files += 1
    base = store.sessions_dir(root) / store.TRASH_DIR
    if base.is_dir():
        for path in base.glob(f"*{TRASH_SEP}{session_id}{TRASH_SEP}*.json"):
            path.unlink()
            files += 1

    index["sessions"] = [r for r in rows if r.get("id") != session_id]
    store.save_index(root, index)
    return {"id": session_id, "trash_path": "", "files": files}


def list_trash_sessions(root: str | Path | None = None) -> list[dict]:
    """回收站列表：读索引里 `deleted_at` 非空的行。"""
    return list_sessions(root, include_deleted=True)


def rename_session(root: str | Path | None, session_id: str, title: str) -> dict:
    """改标题。空标题拒绝——列表上一条没有名字的会话没法辨认。"""
    cleaned = (title or "").strip()[:MAX_TITLE_CHARS]
    if not cleaned:
        raise AssetNotFound("会话标题不能为空")
    session = store.load_session(root, session_id)
    session["title"] = cleaned
    session["updated_at"] = _now()
    index = store.load_index(root)
    _upsert(index, store._summary(session))
    store.save_session(root, session, index)
    return session
