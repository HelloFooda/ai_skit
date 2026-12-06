"""会话接口：列表 / 新建 / 详情 / 改名 / 追加消息 / 删除 / 恢复 / 彻底删除。

## 为什么单独一个 router

会话的数据源与资产库、生成链路都不同（JSON 文件 + 索引，不碰 `_manifest.json`、
不碰归档目录），分开挂便于独立测试与独立演进。前缀 `/api/sessions`。

## 状态码约定

- 会话不存在 → **404**（不是 400）：URL 里的 id 指代一个不存在的资源，
  语义上就是 Not Found。`AssetNotFound` 是 `ValueError` 子类，全局映射会把它
  变成 400，所以这里显式转成 `HTTPException(404)`。
- 请求体不合法（模式写错、标题空）→ **422**，由 Pydantic 与 `Field` 约束挡住，
  不写手工校验。

## 懒创建

前端点「+ 新建会话」时**不发请求**：只清空视图，第一条消息发出前才
`POST /api/sessions`。否则用户每点一次就多一个空会话，列表很快被占满。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..core.schemas import (
    SessionCreateRequest,
    SessionDeleteResult,
    SessionDetail,
    SessionMessage,
    SessionMessageRequest,
    SessionRenameRequest,
    SessionSummary,
)
from ..generation.asset_store import AssetNotFound
from ..sessions import service

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


def _detail(session: dict) -> SessionDetail:
    """会话 dict → 详情契约。`message_count` 与 `messages` 由同一份数据推出，不会漂移。"""
    messages = session.get("messages") or []
    return SessionDetail(
        id=session.get("id", ""),
        title=session.get("title", "新会话"),
        created_at=session.get("created_at", ""),
        updated_at=session.get("updated_at", ""),
        novel=session.get("novel", ""),
        chapters=session.get("chapters", 0),
        message_count=len(messages),
        deleted_at=session.get("deleted_at"),
        messages=[SessionMessage.model_validate(m) for m in messages],
    )


def _not_found(exc: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


@router.get("", response_model=list[SessionSummary])
def get_sessions(deleted: int = 0):
    """列会话。`?deleted=1` 列回收站里的，默认列正常的。

    两个视图互斥而不是「包含」：列表页与回收站是两个入口，混在一起
    会让前端不得不自己过滤，容易漏掉一边。
    """
    return service.list_sessions(None, include_deleted=bool(deleted))


@router.post("", response_model=SessionDetail)
def post_session(req: SessionCreateRequest):
    """新建空会话。前端懒创建，但保留这个端点给脚本与测试用。"""
    return _detail(service.create_session(None, title=req.title))


@router.get("/{session_id}", response_model=SessionDetail)
def get_session(session_id: str):
    try:
        return _detail(service.store.load_session(None, session_id))
    except AssetNotFound as exc:
        raise _not_found(exc) from exc


@router.patch("/{session_id}", response_model=SessionDetail)
def patch_session(session_id: str, req: SessionRenameRequest):
    try:
        return _detail(service.rename_session(None, session_id, req.title))
    except AssetNotFound as exc:
        raise _not_found(exc) from exc


@router.post("/{session_id}/messages", response_model=SessionMessage)
def post_message(session_id: str, req: SessionMessageRequest):
    """追加一条消息。AIGC 流程用它落用户提问与结果指针卡。"""
    try:
        message = service.append_message(
            None,
            session_id,
            role=req.role,
            kind=req.kind,
            mode=req.mode,
            content=req.content,
            meta=req.meta,
        )
    except AssetNotFound as exc:
        raise _not_found(exc) from exc
    return SessionMessage.model_validate(message)


@router.delete("/{session_id}", response_model=SessionDeleteResult)
def delete_session(session_id: str):
    """软删除：移入 `_sessions/_trash/`，可恢复。回告带 `trash_path`。"""
    try:
        return SessionDeleteResult(**service.delete_session(None, session_id))
    except AssetNotFound as exc:
        raise _not_found(exc) from exc


@router.post("/{session_id}/restore", response_model=SessionDeleteResult)
def restore_session(session_id: str):
    try:
        return SessionDeleteResult(**service.restore_session(None, session_id))
    except AssetNotFound as exc:
        raise _not_found(exc) from exc


@router.delete("/{session_id}/purge", response_model=SessionDeleteResult)
def purge_session(session_id: str):
    """彻底删除：真删盘、不可恢复。前端必须用独立确认框 + 红字警示。"""
    try:
        return SessionDeleteResult(**service.purge_session(None, session_id))
    except AssetNotFound as exc:
        raise _not_found(exc) from exc
