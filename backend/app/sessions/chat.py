"""自由对话编排：四个只读工具 + 上下文组装 + SSE 流。

## 为什么复用 `chains.build_chain()` 而不新建一条链

`build_chain()` 返回的是「消息列表 → 纯文本」的 LCEL 链，正好就是聊天需要的。
「只返回 JSON」这条约束在**调用方**（`llm._parse_json` + Pydantic 校验），不在链里。
所以聊天与文生文的区别只是**不解析 JSON**，不是换一条链路。

## 工具为什么只有四个只读的

自由对话是「问答」，不是「操作」。工具一旦能写，模型就可能在一句「帮我改一下
第二章」里真的改了分镜——而创作文档是人工审核过的，改动必须由人按下保存。
四个工具全部复用 `asset_store` 的既有只读函数，路径安全（`resolve()` 越界校验）
直接继承，不在工具层重写一遍。

## 工具异常必须被模型消化

`asset_store.AssetNotFound` 是 `ValueError` 子类，而 `api/errors.py` 全局把
`ValueError` 映射成 400。若工具异常直接冒泡，问「一本已删除的小说」会让整条
SSE 流以 400 死掉，而不是回一句「这本书不存在」。

`create_agent` **没有** `handle_tool_errors` 形参（实测签名里没有），正确机制是
`ToolErrorMiddleware(on_error=...)`：回调返回字符串即把异常转成
`ToolMessage(status="error")` 交回模型；返回 `None` 则继续冒泡。
这里只把 `AssetNotFound` / `OSError` 转给模型（用户能自己纠正的），
其余异常仍冒泡——不能让模型看到内部堆栈。

## 轮次上限

`agent.py` 里**没有**任何轮次上限可复用（`asset_first_gate` 只管「资产未就绪时
拒绝分镜」，不计数）。这里用 `ModelCallLimitMiddleware` 单独加一道，
防止模型反复调同一个工具把额度烧光。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ToolErrorMiddleware
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.tools import tool
from loguru import logger

from ..core.config import settings
from ..generation import chains
from ..generation.asset_store import (
    AssetNotFound,
    list_chapters,
    list_novels,
    list_prompts,
    read_document,
)
from ..generation.prompts import CHAT_PROMPT_VERSION, CHAT_SYSTEM

#: 回放进上下文的消息条数上限。长会话全量回放会让 token 随轮数线性增长，
#: 而且越早的消息对当前问题越不重要。
MAX_CONTEXT_MESSAGES = 20
#: 回放的字符预算。20 条长消息也能超，所以两个上限都要。
MAX_CONTEXT_CHARS = 30_000
#: 单次工具输出的字符上限。一份分镜约 10KB，整份塞进上下文会挤掉历史消息。
MAX_TOOL_OUTPUT_CHARS = 8_000
#: 单轮对话的模型调用上限：4 次工具往返 + 收尾，留一点余量。
MAX_MODEL_CALLS = 8


# ---------------------------------------------------------------- 只读工具

@tool("chat_list_novels", parse_docstring=True)
def chat_list_novels() -> list[dict]:
    """列出资产库里所有已归档的小说。

    Returns:
        每项含 name（目录名）、title（小说名）、chapters（章节数）、entries（提示词条目数）。
    """
    return [
        {
            "name": row.name,
            "title": row.title,
            "chapters": row.chapters,
            "entries": row.entries,
        }
        for row in list_novels()
    ]


@tool("chat_list_chapters", parse_docstring=True)
def chat_list_chapters(novel: str) -> list[dict]:
    """列出某本小说的章节，以及每章下有哪些文档。

    Args:
        novel: 小说目录名（用 chat_list_novels 拿到的 name）。

    Returns:
        每项含 title（章节标题）、docs（文档文件名列表）。
    """
    return [
        {"title": row.title, "docs": [doc.name for doc in row.docs]}
        for row in list_chapters(None, novel)
    ]


@tool("chat_read_document", parse_docstring=True)
def chat_read_document(novel: str, path: str) -> dict:
    """读取某本小说下的一份 Markdown 文档。超长会截断。

    Args:
        novel: 小说目录名。
        path: 相对小说目录的路径，如「章节/第一章/分镜.md」。

    Returns:
        含 path、body（正文，可能已截断）、truncated（是否被截断）。
    """
    document = read_document(None, novel, path)
    body = document.body
    truncated = len(body) > MAX_TOOL_OUTPUT_CHARS
    return {
        "path": document.path,
        "body": body[:MAX_TOOL_OUTPUT_CHARS],
        "truncated": truncated,
    }


@tool("chat_list_prompts", parse_docstring=True)
def chat_list_prompts(novel: str) -> list[dict]:
    """列出某本小说的提示词条目，以及每条是否已出图。

    Args:
        novel: 小说目录名。

    Returns:
        每项含 id、category、asset_name、status、has_image。
    """
    return [
        {
            "id": row.id,
            "category": row.category,
            "asset_name": row.asset_name,
            "status": row.status,
            "has_image": row.has_image,
        }
        for row in list_prompts(None, novel)
    ]


CHAT_TOOLS = [chat_list_novels, chat_list_chapters, chat_read_document, chat_list_prompts]


# ---------------------------------------------------------------- 上下文

def build_context(messages: list[dict]) -> list[dict]:
    """会话消息 → 模型上下文。

    **只回放 `kind == "text"` 且 `content` 非空的消息**：`steps` 是进度条、
    `result` 的 content 是空（正文是指针卡），回放它们会让模型看到空 AI 消息
    （部分 provider 直接拒绝）。AIGC 的用户消息 content 是摘要行（非空），
    可以回放——它正好告诉模型「用户此前生成过什么」。

    截断顺序：先按条数取最近 N 条，再按字符预算从最旧丢。
    """
    usable = [
        message
        for message in messages
        if message.get("kind") == "text" and (message.get("content") or "").strip()
    ]
    recent = usable[-MAX_CONTEXT_MESSAGES:]

    # 从最新往回累加，超出预算就停——保留最近的对话，丢掉最早的开场白
    kept: list[dict] = []
    total = 0
    for message in reversed(recent):
        content = message["content"]
        if total + len(content) > MAX_CONTEXT_CHARS and kept:
            break
        kept.append({"role": message["role"], "content": content})
        total += len(content)
    kept.reverse()
    return kept


# ---------------------------------------------------------------- agent

def _chat_model():
    """真实模式用配置驱动的 ChatModel；mock 模式用脚本假模型，避免单测打网络。"""
    if settings.mock or not settings.api_key:
        from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
        from langchain_core.messages import AIMessage

        class _Fake(GenericFakeChatModel):
            def bind_tools(self, tools: Any, **kwargs: Any):
                return self

        return _Fake(messages=iter([AIMessage(content="（mock 回复）")]))
    return chains.build_chat_model()


def _tool_error_to_model(exc: Exception) -> str | None:
    """把「用户能自己纠正」的工具异常转成给模型看的错误文本。

    只转两类：
    - `AssetNotFound`：小说/文档/路径不存在，用户可能写错名字，模型可以据此回答
      「没有这本书」或改用 `chat_list_novels` 先查。
    - `OSError`：读盘失败，同样是可以回告的事实。

    其余异常返回 `None` 让它继续冒泡——内部错误不该被序列化给模型或最终用户。
    """
    if isinstance(exc, AssetNotFound):
        return f"查询失败：{exc}。请先确认小说名与文档路径是否正确。"
    if isinstance(exc, OSError):
        return f"读取失败：{exc}"
    return None


def build_chat_agent() -> Any:
    """装配对话 agent：四个只读工具 + 轮次上限 + 可纠正的工具异常交给模型。"""
    return create_agent(
        model=_chat_model(),
        tools=CHAT_TOOLS,
        system_prompt=CHAT_SYSTEM,
        middleware=[
            ModelCallLimitMiddleware(run_limit=MAX_MODEL_CALLS),
            ToolErrorMiddleware(on_error=_tool_error_to_model),
        ],
        name="ai_skit.chat_agent",
    )


def stream_chat(
    history: list[dict], text: str, *, run_id: str = "-"
) -> Iterator[tuple[str, dict]]:
    """跑一轮对话，产出 `(event, payload)` 元组。

    事件：`delta`（增量文本）、`tool`（工具调用摘要）、`done`（完整回复）、
    `error`（失败）。**异常不冒泡**——SSE 连接必须能正常收尾，否则前端会看到
    连接中断而不是一条错误消息。
    """
    messages = [*build_context(history), {"role": "user", "content": text}]
    collected: list[str] = []
    tools_used: list[dict] = []
    try:
        # `build_chat_agent()` 必须在 try 内：装配失败（缺凭据、provider 配置错）
        # 若发生在 try 外，异常会穿过生成器直接冒到路由层，SSE 变成「200 + 空 body」——
        # 前端 `readSse` 读到 EOF 正常返回、`onDone` 永不触发，气泡永远停在空白，
        # 历史里连用户那句提问都不会落库。实测过这条路径。
        agent = build_chat_agent()
        for mode, chunk in agent.stream({"messages": messages}, stream_mode=["messages", "updates"]):
            if mode == "messages":
                # `stream_mode="messages"` 会从**所有**节点产出 chunk，包括工具节点。
                # ToolMessage 的 content 是工具返回值（一段 JSON），把它当回复正文推给
                # 前端会让气泡里出现 `[{"name": "全球死考", ...}]` 这种乱码，而且会
                # 一并写进落库的助手消息（实测踩到）。所以只收 AIMessage / AIMessageChunk。
                message = chunk[0] if isinstance(chunk, tuple) else chunk
                if not isinstance(message, AIMessageChunk | AIMessage):
                    continue
                content = getattr(message, "content", "")
                if isinstance(content, str) and content:
                    collected.append(content)
                    yield "delta", {"text": content}
            elif mode == "updates" and isinstance(chunk, dict):
                # `updates` 每块形如 {"tools": {"messages": [ToolMessage, ...]}}。
                # 只报「调了哪些工具」，不把工具返回的正文塞进事件流——
                # 整份分镜可能上万字，推到前端既没用又撑爆消息气泡。
                for node, update in chunk.items():
                    if node != "tools" or not isinstance(update, dict):
                        continue
                    for message in update.get("messages") or []:
                        name = getattr(message, "name", "") or "tool"
                        summary = f"已调用 {name}"
                        tools_used.append({"name": name, "summary": summary})
                        yield "tool", {"name": name, "summary": summary}
        content = "".join(collected).strip()
        yield "done", {
            "content": content,
            "meta": {"tools": tools_used, "prompt_version": CHAT_PROMPT_VERSION},
        }
    except Exception as exc:  # noqa: BLE001 - SSE 必须能收尾，不能让连接无声断开
        logger.bind(event="chat_stream_error", run_id=run_id, error=str(exc)).exception(
            "chat stream failed"
        )
        # 外发只给分类文案，**异常详情只进日志**。
        # `f"{type(exc).__name__}: {exc}"` 会把内部路径、端点、凭据片段原样送到前端，
        # 而且这条 message 还会落进会话文件长期留存——与本模块
        # `_tool_error_to_model` 的「内部错误不该被序列化给最终用户」自相矛盾。
        yield "error", {"message": "对话服务暂时不可用，请稍后重试"}
