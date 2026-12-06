"""资产库读写接口：列小说 / 列提示词 / 读单条 / 保存编辑 / 定稿 / 重渲染。

## 为什么单独一个 router

骨架 `/api/pipeline` 只管"生成"，这里管"生成之后的人工维护"：读的是归档目录 + 清单，
写的是提示词 md。两者数据源不同（一个在内存链路，一个在磁盘），分开挂便于独立测试与
独立演进。异常 → 状态码沿用 `api/errors.py` 的全局映射：ValueError 子类统一 400。

## 路径安全

小说名与提示词 id 都不直接拼进文件系统：`asset_store` 层做 resolve() 越界校验，
id 必须命中清单条目，禁止读 `<asset_root>` 外或清单未登记的文件。
"""

from __future__ import annotations

from fastapi import APIRouter
from loguru import logger

from ..core.schemas import (
    AssetDeleteResult,
    AssetDocument,
    AssetDocumentSaveRequest,
    AssetRestoreResult,
    ChapterEntry,
    NovelAssetSummary,
    PromptDetail,
    PromptEntry,
    PromptSaveRequest,
    TrashItem,
    TrashPurgeResult,
    VideoPromptDetail,
    VideoPromptEntry,
)
from ..generation.asset_store import (
    delete_novel,
    delete_prompt,
    list_chapters,
    list_novels,
    list_prompts,
    list_trash,
    purge_all_trash,
    purge_trash,
    read_document,
    read_prompt,
    regenerate_prompt,
    restore_trash,
    save_document,
    save_prompt,
)
from ..generation.video_prompts import (
    list_video_prompts,
    read_video_prompt,
    save_video_prompt,
)

router = APIRouter(prefix="/api/assets", tags=["assets"])


@router.get("/novels", response_model=list[NovelAssetSummary])
def get_novels():
    """列出已归档的小说：目录名 + 提示词状态计数，供前端下拉选择。"""
    return list_novels()


@router.get("/novels/{novel}/prompts", response_model=list[PromptEntry])
def get_prompts(novel: str):
    """某本小说的全部提示词条目（正文不在这里，读单条才返回）。"""
    return list_prompts(None, novel)


@router.get("/novels/{novel}/chapters", response_model=list[ChapterEntry])
def get_chapters(novel: str):
    """某本小说的章节目录与文档清单（只列文件名，正文走 /document）。"""
    return list_chapters(None, novel)


@router.get("/novels/{novel}/document", response_model=AssetDocument)
def get_document(novel: str, path: str):
    """读小说目录下任意一份归档 Markdown。`path` 相对小说目录。

    章节的 `分镜.md` / `角色站位.md` 可人工编辑（保存见下面的 PUT）；提示词正文
    仍走 `/prompts/{id}` 与 `/video-prompts/{id}`，那里有结构校验与状态。
    """
    return read_document(None, novel, path)


@router.put("/novels/{novel}/document", response_model=AssetDocument)
def update_document(novel: str, path: str, req: AssetDocumentSaveRequest):
    """人工保存章节文档（`分镜.md` / `角色站位.md`）：**直接改主文件**。

    与归档层 `archive.write_chapter_doc` 是两件事，不能混：那条规则是「重跑生成
    不覆盖已有内容」（内容不同就另写 `.generated.md`）；这里是用户按下保存，
    就是要改这份主文件。混用会让保存"看起来成功、实际没改"。

    只接受 `章节/<章节标题>/分镜.md` 与 `章节/<章节标题>/角色站位.md`：
    `视频提示词.md` 有结构校验与清单状态（status / body_hash / items），
    必须走 `PUT /api/assets/video-prompts/{id}`，否则清单停在旧值、
    「已编辑不覆盖主文件」的保护当场失效。
    """
    document = save_document(None, novel, path, req.body)
    logger.bind(
        event="asset_document_saved", novel=novel, path=document.path, chars=len(document.body)
    ).info("asset chapter document saved")
    return document


@router.get("/prompts/{prompt_id}", response_model=PromptDetail)
def get_prompt(prompt_id: str):
    """单条提示词全文；`generated_body` 非空表示有模板对照版本。"""
    return read_prompt(None, prompt_id)


@router.put("/prompts/{prompt_id}", response_model=PromptDetail)
def update_prompt(prompt_id: str, req: PromptSaveRequest):
    """保存人工编辑：校验 IMG-... 结构、原子写回、状态置 edited。"""
    detail = save_prompt(None, prompt_id, req.body)
    logger.bind(event="asset_prompt_saved", prompt_id=prompt_id, chars=len(detail.body)).info(
        "asset prompt saved"
    )
    return detail


@router.post("/prompts/{prompt_id}/regenerate", response_model=PromptDetail)
def regenerate(prompt_id: str):
    """人工接受模板版本：用 `.generated.md` 覆盖主文件并回到 draft。"""
    detail = regenerate_prompt(None, prompt_id)
    logger.bind(event="asset_prompt_regenerated", prompt_id=prompt_id).info(
        "asset prompt regenerated"
    )
    return detail


# ---------------------------------------------------------------- 视频提示词（M8 / S6）

@router.get("/novels/{novel}/video-prompts", response_model=list[VideoPromptEntry])
def get_video_prompts(novel: str):
    """某本小说各章的视频提示词索引（逐镜/逐组状态在这里，正文读单份）。"""
    return list_video_prompts(None, novel)


@router.get("/video-prompts/{video_id}", response_model=VideoPromptDetail)
def get_video_prompt(video_id: str):
    """单份《视频提示词.md》全文；`generated_body` 非空表示有模板对照版本。"""
    return read_video_prompt(None, video_id)


@router.put("/video-prompts/{video_id}", response_model=VideoPromptDetail)
def update_video_prompt(video_id: str, req: PromptSaveRequest):
    """保存人工编辑：校验 MOTION 结构与可复制段落、原子写回、状态置 edited。"""
    detail = save_video_prompt(None, video_id, req.body)
    logger.bind(event="video_prompt_saved", video_id=video_id, chars=len(detail.body)).info(
        "video prompt saved"
    )
    return detail


# ------------------------------------------------------------------ 删除

@router.delete("/novels/{novel}", response_model=AssetDeleteResult)
def remove_novel(novel: str):
    """删除整本小说：目录整体移入回收站，连带图片/视频/任务记录/清单。

    **不删** `assets/_media_ledger.json`——那是跨小说共用的全局计费账本，
    钱已经花出去了，账本必须留着（见 `asset_store.delete_novel`）。
    """
    result = delete_novel(None, novel)
    logger.bind(event="asset_delete", target="novel", novel=novel).warning(
        "novel moved to trash: {} -> {}", novel, result["trash_path"]
    )
    return result


@router.delete("/prompts/{prompt_id}", response_model=AssetDeleteResult)
def remove_prompt(prompt_id: str):
    """删除单个资产条目：整个条目目录（资产事实 + 提示词 + 已出图 + 备份）移入回收站。

    按**条目目录**整体删而不是只删提示词文件——只删提示词会留下没有归属的资产
    事实与孤儿图片，资产库树上那行还在、点进去却没有正文。
    """
    result = delete_prompt(None, prompt_id)
    logger.bind(
        event="asset_delete", target="prompt", prompt_id=prompt_id, novel=result["novel"]
    ).warning("prompt entry moved to trash: {}", result["trash_path"])
    return result


@router.get("/trash", response_model=list[TrashItem])
def get_trash():
    """回收站内容：删了什么、何时删的、还剩多少文件、能否恢复。

    只回目录名是不够的——用户看不出删的是整本小说还是某个角色，也不知道
    能不能找回来。所以带上 `kind` / `label` / `files` / `restorable`。
    """
    return list_trash(None)


@router.post("/trash/{name}/restore", response_model=AssetRestoreResult)
def restore_from_trash(name: str):
    """从回收站恢复：挪回原位 + 照 `_deleted_manifest.json` 补回清单索引。

    只挪目录不补索引的话，磁盘上有文件、清单里没条目——资产库不显示、
    接口按 id 也找不到，等于恢复了个寂寞。
    """
    result = restore_trash(None, name)
    logger.bind(event="asset_restore", name=name).warning(
        "restored from trash: {} -> {}", name, result["path"]
    )
    return result


# ------------------------------------------------------------------ 彻底删除

@router.delete("/trash/{name}", response_model=TrashPurgeResult)
def purge_one_from_trash(name: str):
    """彻底删除回收站里的一项：**真删盘，不可恢复**。

    回收站只进不出就没法当垃圾站用——删错了能找回，删对了也永远清不掉。
    这一层是真删除，前端必须二次确认。
    """
    result = purge_trash(None, name)
    logger.bind(event="asset_purge", name=name).warning(
        "purged from trash: {} ({} files)", name, result["files"]
    )
    return result


@router.delete("/trash", response_model=TrashPurgeResult)
def purge_all_from_trash():
    """清空整个回收站：**真删盘，不可恢复**。

    全项目唯一一个「一按下去很多东西永久消失」的入口，前端必须列出总项数与
    总文件数再让用户确认。
    """
    result = purge_all_trash(None)
    logger.bind(event="asset_purge", name="*").warning(
        "purged whole trash: {} items / {} files", result["purged"], result["files"]
    )
    return result
