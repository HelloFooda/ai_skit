"""资产库清单：稳定 id、三态状态机、路径安全的读写原语。

## 目录口径

三类资产各有一个固定的中文分类目录，其下才是条目名目录，再往下才是文档：

```
assets/<小说名>/角色/<角色名>/<角色名>.md + <角色名>-图片提示词.md
assets/<小说名>/场景/<场景名>/...
assets/<小说名>/道具/<道具名>/...
assets/<小说名>/章节/<章节标题>/...
```

分类目录名固定（`CATEGORY_DIRS`），不参与撞名分配；道具一律进 `道具/`，不再挂到角色目录。

## 事实源分工

- **正文只在文件里**：`assets/<小说名>/<分类目录>/<条目名>/<条目名>-图片提示词.md` 是唯一事实源，
  清单不存正文，只存路径与 hash。手工改文件仍生效，清单只是索引。
- **清单记状态**：`assets/<小说名>/_manifest.json` 记每条提示词的 `id / img_id /
  category / asset_name / path / status / body_hash / updated_at`，让前端能列出、筛选、
  知道哪条被人工改过。

## 稳定 id 与两态

- `id = img-<category>-<hash8>`，`hash8 = sha1(f"{category}:{asset_name}")[:8]`。
  资产顺序变化不会让编辑挂错条目；`img_id`（`IMG-CHAR-001`）只做展示标签。
- `draft → edited`：`archive.py` 对 draft 覆盖、对 edited 跳过并写 `.generated.md` 对照副本；
  `regenerate` 用对照副本回到 draft。
- **没有 `approved`**：定稿已取消。它原先唯一独立的作用就是「归档不覆盖」，而 `edited`
  做的是同一件事（`archive.py` 里两个状态走同一分支）。用户的「完成度」不再由人手工声明，
  改由事实推导：条目出过图 = 完成，章节全部分镜都出过片 = 完成（`api/assets.py`）。

## 路径安全

所有来自 API 的 `novel` 与 `id` 都先经 `resolve()` 越界校验：解析后的路径必须仍在
`<asset_root>` 内，且 novel 只能是 asset_root 的直接子目录、id 只能命中清单里的条目。
禁止通过 id 读到 `<asset_root>` 外或清单未登记的文件。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from ..core.schemas import (
    AssetDocument,
    AssetManifest,
    ChapterDoc,
    ChapterEntry,
    MediaImageRecord,
    NovelAssetSummary,
    PromptDetail,
    PromptEntry,
)

MANIFEST_NAME = "_manifest.json"
GENERATED_SUFFIX = ".generated"
#: 允许**人工编辑**的章节文档白名单（相对 `章节/<章节标题>/`）。
#:
#: 只收 `分镜.md` / `角色站位.md`：这两份是创作文档、没有结构校验，人工改就是改主文件。
#: `视频提示词.md` **不在**这里——它有结构校验（`video_prompts.validate_video_body`）、
#: 保存后要置 `edited` 并刷新清单 hash，走 `PUT /api/assets/video-prompts/{id}`；
#: 若从本文档接口写它，清单里的 status / body_hash / items 会全部停在旧值，
#: 「已编辑不覆盖主文件」的保护也当场失效。所以这里显式拒绝并指向专用接口。
EDITABLE_CHAPTER_DOCS = frozenset({"分镜.md", "角色站位.md"})
#: 有专用接口的章节文档：从本文档接口写它会绕过结构校验与清单状态，所以显式拒绝并指路。
VIDEO_PROMPT_DOC = "视频提示词.md"
#: 单份章节文档的长度上限。分镜/站位是长文档（实测一份分镜约 10KB），给足余量。
MAX_DOCUMENT_CHARS = 200_000
#: 回收站目录（在 asset_root 根、跨小说一份）。删除一律移到这里而不是直接抹掉：
#: AGENTS.md 的纪律是「可归档、不可静默清理」，删除是最容易误操作的动作，
#: 必须留一条从磁盘找回的路。用户确认无用后可自行清空该目录。
TRASH_DIR = "_trash"
#: 回收站目录名里的分隔符。用 `~` 而不是 `-`：小说名/条目名本身常带 `-`，
#: 用 `-` 分隔会让反解出来的标签串成 `冒姓琅琊-冒姓琅琊` 这种没法读的样子。
TRASH_SEP = "~"
# 三类资产的固定分类目录名（同时也是 API category 的中文展示名）。
# 章节目录名「章节」同属保留名，由 archive.py 直接使用。
CATEGORY_DIRS: dict[str, str] = {"character": "角色", "scene": "场景", "prop": "道具"}
CHAPTER_DIR = "章节"
# 保留的顶层目录名：资产条目名撞上这些名字时加序号，避免把条目铺进分类目录里。
RESERVED_DIRS = frozenset([*CATEGORY_DIRS.values(), CHAPTER_DIR])
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_NAME_CHARS = 80
MAX_PROMPT_CHARS = 20_000


class AssetNotFound(ValueError):
    """清单里没有该小说或该提示词条目。"""


class InvalidPrompt(ValueError):
    """提示词正文不符合 IMG-... 结构契约。"""


class InvalidTransition(ValueError):
    """状态迁移非法（如对不存在的条目执行 regenerate）。"""


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _utc_from(mtime: float) -> str:
    return datetime.fromtimestamp(mtime, tz=UTC).isoformat(timespec="seconds")


def _safe_name(raw: str, fallback: str) -> str:
    text = _ILLEGAL.sub("_", str(raw or "")).strip().strip(".").strip()
    return (text or fallback)[:MAX_NAME_CHARS]


def stable_id(category: str, asset_name: str) -> str:
    """稳定 id：category + 资产名的 sha1 前 8 位；同名同类别永远得到同一个 id。"""
    digest = hashlib.sha1(f"{category}:{asset_name}".encode()).hexdigest()[:8]
    return f"img-{category}-{digest}"


def body_hash(text: str) -> str:
    return hashlib.sha256(text.rstrip().encode("utf-8")).hexdigest()


def generated_filename(path: str) -> str:
    """由主文件路径推出对照副本文件名：`X.md` → `X.generated.md`。"""
    candidate = Path(path)
    return str(candidate.with_name(candidate.stem + GENERATED_SUFFIX + candidate.suffix))


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".asset-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text.rstrip() + "\n")
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def resolve_root(root: str | Path | None) -> Path:
    """归档根目录：参数 > settings.asset_root > <仓库>/assets；相对路径按仓库根解析。"""
    from ..core.config import settings  # 延迟导入，避免 config 与生成层互相引用

    raw = root if root is not None else settings.asset_root
    repo = Path(__file__).resolve().parents[3]
    if not raw:
        return (repo / "assets").resolve()
    path = Path(raw).expanduser()
    return (path if path.is_absolute() else repo / path).resolve()


def novel_dir(root: str | Path | None, novel: str) -> Path:
    """解析并校验小说目录：必须是 asset_root 的直接子目录，不许越界。"""
    base = resolve_root(root)
    name = _safe_name(novel, "未命名小说")
    candidate = (base / name).resolve()
    if candidate.parent != base:
        raise AssetNotFound(f"小说名非法：{novel}")
    return candidate


def manifest_path(root: str | Path | None, novel: str) -> Path:
    return novel_dir(root, novel) / MANIFEST_NAME


def load_manifest(root: str | Path | None, novel: str) -> AssetManifest:
    path = manifest_path(root, novel)
    if not path.exists():
        return AssetManifest(novel=_safe_name(novel, "未命名小说"), entries=[])
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return AssetManifest.model_validate(payload)
    except (OSError, ValueError) as exc:
        raise AssetNotFound(f"小说「{novel}」的清单损坏：{exc}") from exc


def save_manifest(root: str | Path | None, novel: str, manifest: AssetManifest) -> None:
    manifest.updated_at = utc_now()
    path = manifest_path(root, novel)
    _atomic_write(path, manifest.model_dump_json(indent=2, ensure_ascii=False))


def list_novels(root: str | Path | None = None) -> list[NovelAssetSummary]:
    """列出 asset_root 下所有含清单的小说目录。清单不存在的不算资产库条目。

    只有章节目录、没有提示词条目的小说也算（`assets_only` 之外仍可能只落了章节），
    章节数按磁盘统计。
    """
    base = resolve_root(root)
    if not base.exists():
        return []
    summaries: list[NovelAssetSummary] = []
    for child in sorted(base.iterdir()):
        if not child.is_dir():
            continue
        try:
            manifest = load_manifest(base, child.name)
        except AssetNotFound:
            continue
        chapters = _count_chapters(base, child.name)
        if not manifest.entries and not chapters:
            continue
        counts: dict[str, int] = {"draft": 0, "edited": 0}
        for entry in manifest.entries:
            counts[entry.status] = counts.get(entry.status, 0) + 1
        summaries.append(
            NovelAssetSummary(
                name=child.name,
                title=manifest.novel,
                updated_at=manifest.updated_at or _utc_from(child.stat().st_mtime),
                entries=len(manifest.entries),
                draft=counts.get("draft", 0),
                edited=counts.get("edited", 0),
                chapters=chapters,
            )
        )
    return summaries


def list_prompts(root: str | Path | None, novel: str) -> list[PromptEntry]:
    """清单条目 + 「是否已出图」事实位。

    `has_image` 从 `manifest.images[]` 推导，不是人工声明——这就是取代「定稿」的东西：
    用户要看的是「这条做完了没有」，而「做完」在出图这条链路上有唯一客观答案：
    出过图就是做完了。原先的 `approved` 是人按一次按钮声明「我认可」，与事实无关。
    """
    manifest = load_manifest(root, novel)
    imaged = {item.prompt_id for item in manifest.images}
    entries = [
        entry.model_copy(update={"has_image": entry.id in imaged}) for entry in manifest.entries
    ]
    return sorted(entries, key=lambda e: (e.category, e.asset_name))


def _chapter_created_at(path: Path) -> float:
    """章节目录的创建时间，用于排序。

    优先 `st_birthtime`（macOS/BSD 有真创建时间，不受改文件影响）；
    没有就退回 `st_ctime`（Linux 上是 inode 变更时间，不够准但总比没有强），
    再退回 `st_mtime`。都取不到时返回 0，靠名字兜底。
    """
    try:
        stat = path.stat()
    except OSError:
        return 0.0
    return float(
        getattr(stat, "st_birthtime", None) or getattr(stat, "st_ctime", None) or stat.st_mtime
    )



def list_chapters(root: str | Path | None, novel: str) -> list[ChapterEntry]:
    """列出 `章节/<章节标题>/` 下的全部文档。

    章节不进清单（没有 `IMG-...` 编号、没有三态），文档列表直接读磁盘目录。只认 `章节/`
    这一层固定目录下的直接子目录，非目录与隐藏项跳过。

    但「本章出完片没有」这个事实要从清单推导（`_chapter_video_progress`）：章节自己
    不存状态，完成度由 `video_prompts[]` 的目标条目与 `videos[]` 的成片交叉比对得出。
    """
    base = novel_dir(root, novel)
    chapter_root = base / CHAPTER_DIR
    if not chapter_root.is_dir():
        return []
    # 章节本身不在清单里，但「出了多少片」的事实只存在于清单的 video_prompts[] / videos[]
    manifest = load_manifest(root, novel)
    entries: list[ChapterEntry] = []
    # 按**创建时间**排，不解析标题：用户会写「序章」「楔子」这类不好归类的节名，
    # 任何按标题猜序号的排序都会把它们排错。创建时间就是用户的输入顺序。
    # 同秒创建（批量落盘）时用名字兜底，保证顺序稳定、不会每次刷新都跳。
    for child in sorted(
        chapter_root.iterdir(), key=lambda p: (_chapter_created_at(p), p.name)
    ):
        if not child.is_dir() or child.name.startswith("."):
            continue
        docs: list[ChapterDoc] = []
        for doc in sorted(child.iterdir()):
            if not doc.is_file() or doc.suffix.lower() != ".md":
                continue
            docs.append(
                ChapterDoc(
                    name=doc.name,
                    path=f"{CHAPTER_DIR}/{child.name}/{doc.name}",
                    size=doc.stat().st_size,
                    updated_at=_utc_from(doc.stat().st_mtime),
                )
            )
        total, done = _chapter_video_progress(manifest, child.name)
        entries.append(
            ChapterEntry(
                title=child.name,
                path=f"{CHAPTER_DIR}/{child.name}",
                docs=docs,
                video_total=total,
                video_done=done,
                videos_complete=total > 0 and done >= total,
            )
        )
    return entries


def _chapter_video_progress(manifest: AssetManifest, chapter: str) -> tuple[int, int]:
    """本章「该出多少条片 / 已出多少条」。

    统计口径是**投产条目**，不是分镜数：碎片镜（<4s）不能独立投产，只能随 `GROUP-...`
    合生（`video_service.preview` 会明确拒绝并指出它属于哪个组）。所以被组吸收的
    `MOTION-...` 不计入分母——否则一条都出不了的碎片镜会让整章永远显示「未完成」。

    分母取《视频提示词.md》的 `items[]`（已排除组成员），分子是其中在
    `manifest.videos[]` 里已有成片的条目数。没有视频提示词 = 0/0，不算完成。

    判「被组吸收」只看 `item.group_id` 是否为空，**不能**拿 `item.id` 去和组的 id 集合比：
    `group_id` 存的是 `GROUP-EP001-01` 这种组号，`item.id` 是 `MOTION-EP001-008`，
    两者永不相等——那样写等于把全部碎片镜都算成投产目标（实测 19 条全算，实际 12 条）。
    """
    entries = [
        item for item in manifest.video_prompts if item.chapter == chapter and item.items
    ]
    if not entries:
        return 0, 0
    # 一章只应有一份《视频提示词.md》；多份时并集统计，宁可少报完成也不误报
    targets = {
        item.id
        for entry in entries
        for item in entry.items
        if item.kind == "GROUP" or not item.group_id
    }
    if not targets:
        return 0, 0
    # 成片也要按章收窄：`MOTION-EP001-001` 是章内编号，第2章同名条目不能给第1章充数（B-16）
    produced = {video.entry_id for video in manifest.videos if video.chapter == chapter}
    return len(targets), len(targets & produced)


def read_document(root: str | Path | None, novel: str, path: str) -> AssetDocument:
    """读小说目录下任意一份归档 Markdown（提示词正文走 `read_prompt`）。

    章节文档可人工编辑，但读接口仍只负责读：保存走 `save_document`（仅
    `分镜.md` / `角色站位.md`）或视频提示词专用接口。

    路径安全：解析后必须仍在小说目录内，且只接受 `.md`，禁止借 `..` 跳出。
    """
    base = novel_dir(root, novel)
    relative = str(path or "").replace("\\", "/").strip("/")
    if not relative:
        raise AssetNotFound("文档路径不能为空")
    target = (base / relative).resolve()
    if base not in target.parents:
        raise AssetNotFound(f"文档路径越界：{path}")
    if target.suffix.lower() != ".md":
        raise AssetNotFound(f"只允许读取 Markdown 文档：{path}")
    if not target.is_file():
        raise AssetNotFound(f"文档不存在：{path}")
    return AssetDocument(
        path=relative,
        name=target.name,
        body=target.read_text(encoding="utf-8"),
    )


def _chapter_doc_target(base: Path, path: str) -> tuple[Path, str]:
    """章节文档路径校验：必须是 `章节/<章节标题>/<白名单文档>`，解析后仍在小说目录内。

    返回 `(绝对路径, 归一化相对路径)`。**相对路径由解析结果反推**，不是原样回传用户
    传来的串——`章节/第一章/../第一章/分镜.md` 这种写法能过 resolve 校验，但回告里
    留着它会让前端把草稿挂到另一个 key 上。
    """
    relative = str(path or "").replace("\\", "/").strip("/")
    if not relative:
        raise AssetNotFound("文档路径不能为空")
    target = (base / relative).resolve()
    if base not in target.parents:
        raise AssetNotFound(f"文档路径越界：{path}")
    if target.suffix.lower() != ".md":
        raise AssetNotFound(f"只允许编辑 Markdown 文档：{path}")
    # 归一化：拿解析后的真实位置反推相对路径，挡住 `a/../b` 这类别名
    normalized = target.relative_to(base).as_posix()
    segments = normalized.split("/")
    if len(segments) != 3 or segments[0] != CHAPTER_DIR:
        raise AssetNotFound(f"只允许编辑章节文档（{CHAPTER_DIR}/<章节标题>/<文档>）：{path}")
    if segments[2] not in EDITABLE_CHAPTER_DOCS:
        if segments[2] == VIDEO_PROMPT_DOC:
            raise AssetNotFound(
                f"《{segments[2]}》不支持从文档接口保存；"
                "视频提示词请走 PUT /api/assets/video-prompts/{id}"
                "（需结构校验与状态置 edited）"
            )
        raise AssetNotFound(
            f"《{segments[2]}》不支持人工编辑；"
            f"章节文档只允许保存 {' / '.join(sorted(EDITABLE_CHAPTER_DOCS))}"
        )
    return target, normalized


def save_document(root: str | Path | None, novel: str, path: str, text: str) -> AssetDocument:
    """人工保存章节文档：**直接改主文件**，不做 `.generated.md` 对照副本。

    ## 与归档层的区别（语义必须分开）

    `archive.write_chapter_doc` 保护的是「重跑生成不覆盖已有内容」：文件存在且内容不同
    时主文件不动、另写 `.generated.md`。那是**模板产物 vs 已有内容**的冲突处理。

    这里是**人明确按了保存**：用户就是要改这份主文件。走归档那条规则会把用户的编辑
    写进 `.generated.md`、主文件纹丝不动——保存按钮看起来生效了、实际没改，这是最糟
    的一种失败。所以人工保存**不复用**归档写入函数、也不掺 `.generated.md` 逻辑，
    只做：路径安全校验 → 原子写主文件。

    章节不进 `_manifest.json`，所以没有 status / hash 要同步（`章节/` 的完成度由成片
    事实推导，与正文无关）。`视频提示词.md` 不在白名单里，它有清单状态要走专用接口。

    ## 失败语义

    路径越界 / 非 `.md` / 非章节文档 / 视频提示词 → `AssetNotFound`（400）；
    正文为空 → `InvalidPrompt`（400）；目标文件不存在 → `AssetNotFound`（400）。
    **不新建文件**：章节文档只能编辑已存在的，凭空造一份 `分镜.md` 会让归档层把它
    当成「已有内容」保护起来，之后重跑生成再也写不进去。
    """
    base = novel_dir(root, novel)
    target, normalized = _chapter_doc_target(base, path)
    body = str(text or "").strip()
    if not body:
        raise InvalidPrompt("章节文档正文不能为空")
    if len(body) > MAX_DOCUMENT_CHARS:
        raise InvalidPrompt(f"章节文档超过 {MAX_DOCUMENT_CHARS} 字符上限")
    if not target.is_file():
        raise AssetNotFound(f"文档不存在，不能保存：{normalized}")
    _atomic_write(target, body)
    return AssetDocument(path=normalized, name=target.name, body=body)


def _count_chapters(root: str | Path | None, novel: str) -> int:
    try:
        return len(list_chapters(root, novel))
    except (AssetNotFound, OSError):
        return 0


def _resolve_entry_path(root: str | Path | None, novel: str, entry: PromptEntry) -> Path:
    """清单里的相对路径 → 绝对路径，仍需在小说目录内。"""
    base = novel_dir(root, novel)
    target = (base / entry.path).resolve()
    if target.parent == base.parent or base not in target.parents:
        raise AssetNotFound(f"提示词路径越界：{entry.path}")
    return target


def _find_entry(root: str | Path | None, prompt_id: str) -> tuple[str, AssetManifest, PromptEntry]:
    """按 id 在全部小说清单里定位条目；id 必须命中清单，不接受任意路径。"""
    base = resolve_root(root)
    if not base.exists():
        raise AssetNotFound(f"未找到提示词：{prompt_id}")
    for child in sorted(base.iterdir()):
        if not child.is_dir():
            continue
        try:
            manifest = load_manifest(base, child.name)
        except AssetNotFound:
            continue
        for entry in manifest.entries:
            if entry.id == prompt_id:
                return child.name, manifest, entry
    raise AssetNotFound(f"未找到提示词：{prompt_id}")


def read_prompt(root: str | Path | None, prompt_id: str) -> PromptDetail:
    novel, _, entry = _find_entry(root, prompt_id)
    path = _resolve_entry_path(root, novel, entry)
    if not path.exists():
        raise AssetNotFound(f"提示词文件不存在：{entry.path}")
    body = path.read_text(encoding="utf-8")
    generated = Path(generated_filename(str(path)))
    detail = PromptDetail(
        **entry.model_dump(),
        body=body,
        generated_body=generated.read_text(encoding="utf-8") if generated.exists() else "",
    )
    return detail


def validate_body(text: str) -> str:
    """保存前校验：非空、长度上限、保留 `## IMG-...` 与 `### 可复制提示词` 结构。"""
    body = str(text or "").strip()
    if not body:
        raise InvalidPrompt("提示词正文不能为空")
    if len(body) > MAX_PROMPT_CHARS:
        raise InvalidPrompt(f"提示词正文超过 {MAX_PROMPT_CHARS} 字符上限")
    if not re.search(r"^## IMG-[A-Z]+-[0-9]{3}", body, re.MULTILINE):
        raise InvalidPrompt("正文缺少 `## IMG-...` 条目标题，结构校验失败")
    if "### 可复制提示词" not in body:
        raise InvalidPrompt("正文缺少 `### 可复制提示词` 段落，结构校验失败")
    return body


def save_prompt(root: str | Path | None, prompt_id: str, text: str) -> PromptDetail:
    """保存编辑：校验结构、原子写回、状态置 edited、刷新 hash。"""
    body = validate_body(text)
    novel, manifest, entry = _find_entry(root, prompt_id)
    path = _resolve_entry_path(root, novel, entry)
    _atomic_write(path, body)
    entry.body_hash = body_hash(body)
    entry.status = "edited"
    entry.updated_at = utc_now()
    save_manifest(root, novel, manifest)
    return PromptDetail(**entry.model_dump(), body=body, generated_body="")


def regenerate_prompt(root: str | Path | None, prompt_id: str) -> PromptDetail:
    """人工接受模板版本：用 `.generated.md` 覆盖主文件，状态回 draft。没有对照副本则拒绝。"""
    novel, manifest, entry = _find_entry(root, prompt_id)
    path = _resolve_entry_path(root, novel, entry)
    generated = Path(generated_filename(str(path)))
    if not generated.exists():
        raise InvalidTransition("没有模板对照版本，无法重渲染")
    body = generated.read_text(encoding="utf-8")
    _atomic_write(path, body)
    generated.unlink()
    entry.body_hash = body_hash(body)
    entry.status = "draft"
    entry.updated_at = utc_now()
    save_manifest(root, novel, manifest)
    return PromptDetail(**entry.model_dump(), body=body, generated_body="")


# ------------------------------------------------------------------ 删除（移入回收站）

def trash_dir(root: str | Path | None = None) -> Path:
    """回收站根目录：`<asset_root>/_trash/`。按需创建。"""
    path = resolve_root(root) / TRASH_DIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def _trash_manifest(
    target: Path, manifest: AssetManifest, *, entries: list[str], images: list[str]
) -> None:
    """把被删条目在清单里的索引一并写进回收站。

    ## 为什么必须存

    删除会同步摘掉 `_manifest.json` 里的 `entries[]` / `images[]`。手工把目录从
    回收站挪回去之后，磁盘上有文件、清单里却没有条目——资产库树上不显示，
    接口按 id 也找不到。实测踩到过：恢复三个条目后清单只剩 18 条。
    存一份 `_manifest.json` 快照，恢复时照着补索引即可。
    """
    payload = {
        "deleted_entries": [e.model_dump() for e in manifest.entries if e.id in entries],
        "deleted_images": [i.model_dump() for i in manifest.images if i.id in images],
    }
    _atomic_write(
        target / "_deleted_manifest.json",
        json.dumps(payload, ensure_ascii=False, indent=2),
    )


def _trash_move(source: Path, *, novel: str, label: str, root: str | Path | None = None) -> str:
    """把 `source` 整体移进回收站，返回相对 `<asset_root>` 的落点路径。

    - **同一文件系统用 `os.replace`**：原子、不留半截目录；跨设备时退化成
      `shutil.move`（回收站与资产通常同盘，退路只是保险）。
    - **落点带时间戳 + 原名**：同一天删两个同名条目也不会互相覆盖，
      且人能一眼看出什么时候删的、删的是什么。
    - **不删父目录**：删 `角色/王扬/` 后 `角色/` 必须还在，否则分类目录消失、
      下次归档又要重建，且资产库会短暂读不到该分类。
    """
    if not source.exists():
        raise AssetNotFound(f"要删除的目标不存在：{source}")
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    # 同一秒内删多个同名目标时加序号，避免撞名覆盖（回收站内部撞名就是真丢数据）
    trash = trash_dir(root)
    stem = f"{stamp}{TRASH_SEP}{_safe_name(novel, '未命名小说')}{TRASH_SEP}{label}"
    target = trash / stem
    seq = 2
    while target.exists():
        target = trash / f"{stem}{TRASH_SEP}{seq}"
        seq += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(source, target)
    except OSError:
        # 跨设备（回收站与资产不在同一分区）时 os.replace 会失败，退化成 move
        shutil.move(str(source), str(target))
    base = resolve_root(root)
    try:
        return target.relative_to(base).as_posix()
    except ValueError:  # pragma: no cover - trash_dir 一定在 base 下
        return str(target)


def delete_prompt(root: str | Path | None, prompt_id: str) -> dict:
    """删除单个资产条目：整个条目目录移入回收站，并从清单摘掉相关索引。

    ## 删的是「条目」而不是「一份提示词」

    `角色/王扬/` 下同时有 `王扬.md`（资产事实）、`王扬-图片提示词.md`（派生提示词）、
    `图片/`（已出图）与 `.bak` 副本。只删提示词会留下没有归属的资产事实与孤儿图片，
    资产库树上那行还在、点进去却没有正文——所以按**条目目录**整体删。

    ## 清单必须同步摘索引

    目录没了而 `entries[]` / `images[]` 还留着，会让列表显示幽灵条目、出图接口
    按 `prompt_id` 找到不存在的路径。这里三处一起清：`entries`、`images`、
    `videos`（视频挂章节，通常不涉及；但条目级删不碰章节，故只清前两类）。
    """
    novel, manifest, entry = _find_entry(root, prompt_id)
    directory = (novel_dir(root, novel) / entry.path).parent.resolve()
    # 越界兜底：条目目录必须是「小说目录/<分类>/<条目>」两层，不许是小说根或分类根
    novel_root = novel_dir(root, novel).resolve()
    if directory == novel_root or directory.parent == novel_root:
        raise AssetNotFound(f"条目路径异常，拒绝删除：{entry.path}")
    if not directory.is_relative_to(novel_root):
        raise AssetNotFound(f"条目路径越界，拒绝删除：{entry.path}")

    moved = _trash_move(
        directory,
        novel=novel,
        label=f"prompt{TRASH_SEP}{entry.category}{TRASH_SEP}{entry.asset_name}",
        root=root,
    )
    # 索引快照必须跟着进回收站，否则手工恢复目录后清单里查不到这条（见 _trash_manifest）
    _trash_manifest(
        resolve_root(root) / moved,
        manifest,
        entries=[prompt_id],
        images=[i.id for i in manifest.images if i.prompt_id == prompt_id],
    )

    kept_entries = [e for e in manifest.entries if e.id != prompt_id]
    kept_images = [i for i in manifest.images if i.prompt_id != prompt_id]
    removed_images = len(manifest.images) - len(kept_images)
    manifest.entries = kept_entries
    manifest.images = kept_images
    save_manifest(root, novel, manifest)
    return {
        "novel": novel,
        "deleted": "prompt",
        "asset_name": entry.asset_name,
        "category": entry.category,
        "removed_images": removed_images,
        "trash_path": moved,
    }


def delete_novel(root: str | Path | None, novel: str) -> dict:
    """删除整本小说：整个 `<asset_root>/<小说名>/` 移入回收站。

    ## 连带清掉什么

    小说目录里的**一切**：`角色/ 场景/ 道具/ 章节/`（创作文档）、`图片/ 视频/`
    （媒体产物）、`_media/jobs/`（任务记录）、`_media/trace.jsonl`（资损告警流）、
    `_manifest.json`（清单）。留着其中任何一部分都会变成无主孤儿，排查资损时
    反而更难对账。

    ## 刻意不动什么

    `assets/_media_ledger.json` 是**跨小说共用的全局计费账本**，不是这本小说的资产。
    删小说就抹掉它等于篡改历史花费记录——钱已经花出去了，账本必须留着。
    """
    directory = novel_dir(root, novel)
    if not directory.is_dir():
        raise AssetNotFound(f"小说不存在：{novel}")
    # 回收站目录本身不能被当成小说删掉
    if directory.name == TRASH_DIR:
        raise AssetNotFound(f"拒绝删除回收站目录：{novel}")
    manifest = load_manifest(root, novel)
    stats = {
        "entries": len(manifest.entries),
        "images": len(manifest.images),
        "videos": len(manifest.videos),
        "video_prompts": len(manifest.video_prompts),
        "chapters": _count_chapters(root, novel),
    }
    moved = _trash_move(directory, novel=novel, label=f"novel{TRASH_SEP}{novel}", root=root)
    # 小说目录自带 `_manifest.json`，整目录搬走时清单跟着走，无需额外快照。
    return {
        "novel": novel,
        "deleted": "novel",
        "trash_path": moved,
        **stats,
    }


def list_trash(root: str | Path | None = None) -> list[dict]:
    """列出回收站内容：删了什么、什么时候删的、里面还有多少东西。

    ## 为什么带 `kind` / `files` / `restorable`

    只回一个目录名的话，前端只能显示 `20261203-122104-冒姓琅琊-冒姓琅琊` 这种
    原始串——用户看不出删的是整本小说还是某个角色，也不知道能不能恢复。
    这里把目录名反解成结构化字段，并数一下里面剩多少文件。
    """
    root_path = resolve_root(root)
    base = root_path / TRASH_DIR
    if not base.is_dir():
        return []
    items: list[dict] = []
    for child in sorted(base.iterdir(), reverse=True):
        if not child.is_dir():
            continue
        # 目录名形如 `20261203-192800~冒姓琅琊~novel~冒姓琅琊`
        # 或 `20261203-192800~冒姓琅琊~prompt~character~王扬`（含可选 `~2` 去重序号）
        stamp, _, rest = child.name.partition(TRASH_SEP)
        if TRASH_SEP not in child.name:
            # 兼容旧命名 `20261203-122104-小说名-小说名`：分隔符是 `-`，无法反解
            # 出 novel/kind。只给能确定的（时间戳 + 文件数），kind 留 unknown，
            # 恢复靠 `_manifest.json` 是否存在判断。
            legacy = child.name
            m = re.match(r"^(\d{8}-\d{6})-(.+)$", legacy)
            stamp = m.group(1) if m else legacy
            rest = m.group(2) if m else legacy
            parts = []
        else:
            parts = rest.split(TRASH_SEP) if rest else []
        kind = parts[1] if len(parts) > 1 and parts[1] in ("novel", "prompt") else ""
        novel = parts[0] if parts else ""
        if kind == "novel":
            label = novel
        elif kind == "prompt":
            raw_cat = parts[2] if len(parts) > 2 else ""
            name = parts[3] if len(parts) > 3 else ""
            category = CATEGORY_DIRS.get(raw_cat, raw_cat)
            label = f"{name}（{category}）" if category else name
        else:
            label = rest or child.name
        # 数文件：让人知道这一格里有东西，不是空壳
        files = sum(1 for p in child.rglob("*") if p.is_file())
        items.append(
            {
                "name": child.name,
                "path": child.relative_to(root_path).as_posix(),
                "deleted_at": stamp,
                "label": label or child.name,
                "kind": kind or "unknown",
                "novel": novel,
                "category": CATEGORY_DIRS.get(parts[2], parts[2])
                if kind == "prompt" and len(parts) > 2
                else "",
                "files": files,
                # 有索引快照或整本小说（自带 _manifest.json）才能补回清单
                "restorable": (child / MANIFEST_NAME).is_file()
                or (child / "_deleted_manifest.json").is_file(),
            }
        )
    return items


def restore_trash(root: str | Path | None, name: str) -> dict:
    """把回收站里的一格挪回原位，并照索引快照补回清单。

    ## 为什么要按快照补索引

    删除时会从 `_manifest.json` 摘掉 `entries[]` / `images[]`。只把目录挪回去，
    磁盘上有文件、清单里却没有条目——资产库不显示、接口按 id 也找不到。
    所以恢复 = **挪目录 + 补索引**，两步都做完才算真的回来了。

    ## 为什么不覆盖已有条目

    如果同名条目在删除后又被重新生成，清单里已经有同 id 的记录了。这时不能
    直接 append（会出现两条同 id 的幽灵条目），按 id 去重、已存在就跳过。
    """
    root_path = resolve_root(root)
    base = root_path / TRASH_DIR
    # 只接受回收站里的直接子目录，挡掉 `../` 之类的越界尝试
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise AssetNotFound(f"回收站条目名非法：{name}")
    source = (base / name).resolve()
    if source.parent != base.resolve() or not source.is_dir():
        raise AssetNotFound(f"回收站里没有这一项：{name}")

    stamp, _, rest = name.partition(TRASH_SEP)
    parts = rest.split(TRASH_SEP) if rest else []
    novel = parts[0] if parts else ""
    kind = parts[1] if len(parts) > 1 else ""
    if not novel:
        raise AssetNotFound(f"回收站条目名无法解析：{name}")

    novel_root = novel_dir(root, novel)
    if kind == "novel":
        target = novel_root
        if target.exists():
            raise InvalidTransition(f"小说「{novel}」已经存在，不能恢复覆盖")
    elif kind == "prompt":
        if len(parts) < 4:
            raise AssetNotFound(f"回收站条目名无法解析：{name}")
        raw_cat = parts[2]
        asset_name = parts[3]
        folder = CATEGORY_DIRS.get(raw_cat, raw_cat)
        target = novel_root / folder / _safe_name(asset_name, "未命名")
        if target.exists():
            raise InvalidTransition(f"「{asset_name}」已经存在，不能恢复覆盖")
    else:
        raise AssetNotFound(f"回收站条目类型未知：{name}")

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(source, target)
    except OSError:
        # 跨设备（回收站与资产不在同一分区）时 os.replace 会失败，退化成 move
        shutil.move(str(source), str(target))

    # 补索引：快照里记着被摘掉的 entries / images
    restored_entries = 0
    restored_images = 0
    snapshot = target / "_deleted_manifest.json"
    if snapshot.is_file():
        try:
            payload = json.loads(snapshot.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        manifest = load_manifest(root, novel)
        known = {e.id for e in manifest.entries}
        for raw in payload.get("deleted_entries", []):
            try:
                entry = PromptEntry.model_validate(raw)
            except ValueError:
                continue
            if entry.id in known:  # 已经重新生成过，跳过而不是造重复条目
                continue
            manifest.entries.append(entry)
            known.add(entry.id)
            restored_entries += 1
        known_images = {i.id for i in manifest.images}
        for raw in payload.get("deleted_images", []):
            try:
                image = MediaImageRecord.model_validate(raw)
            except ValueError:
                continue
            if image.id in known_images:
                continue
            manifest.images.append(image)
            known_images.add(image.id)
            restored_images += 1
        save_manifest(root, novel, manifest)
        # 快照已消费，删掉避免下次误用
        snapshot.unlink()

    return {
        "restored": kind,
        "novel": novel,
        "path": target.relative_to(root_path).as_posix(),
        "entries": restored_entries,
        "images": restored_images,
        "deleted_at": stamp,
    }


def purge_trash(root: str | Path | None, name: str) -> dict:
    """彻底删除回收站里的一格：真删盘，不可恢复。

    ## 为什么要单独一个函数而不是给 `restore_trash` 加参数

    「恢复」和「抹掉」是两个方向相反、代价完全不同的动作，混在一个函数里靠布尔
    开关切换，读代码的人很容易看错默认值。分成两个函数，调用点必须显式选一个。

    ## 为什么必须能删

    回收站只进不出的话，删错了能找回，但删对了也永远清不掉——磁盘只涨不落，
    而且用户没法处理「确认没用的东西」。回收站要能当垃圾站用，就得有清运。

    ## 安全边界

    - 只接受 `_trash/` 的直接子目录，`../`、`/` 一律拒绝
    - 必须真是目录，不删文件（回收站里只有目录）
    - 不碰 `_trash/` 本身（那是容器，不是内容）
    """
    root_path = resolve_root(root)
    base = root_path / TRASH_DIR
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise AssetNotFound(f"回收站条目名非法：{name}")
    target = (base / name).resolve()
    if target.parent != base.resolve():
        raise AssetNotFound(f"回收站条目名非法：{name}")
    if not target.is_dir():
        raise AssetNotFound(f"回收站里没有这一项：{name}")

    # 先数一遍再删：回告要告诉用户「抹掉了多少东西」，事后就没法数了
    files = sum(1 for p in target.rglob("*") if p.is_file())
    stamp, _, rest = name.partition(TRASH_SEP)
    parts = rest.split(TRASH_SEP) if rest else []
    novel = parts[0] if parts else ""

    shutil.rmtree(target)

    return {
        "purged": 1,
        "name": name,
        "novel": novel,
        "files": files,
        "deleted_at": stamp,
    }


def purge_all_trash(root: str | Path | None = None) -> dict:
    """清空整个回收站：一次抹掉所有格子。

    同样真删盘。前端必须做二次确认（列出总项数与总文件数）——这是全项目
    唯一一个「一按下去很多东西永久消失」的入口。
    """
    root_path = resolve_root(root)
    base = root_path / TRASH_DIR
    if not base.is_dir():
        return {"purged": 0, "files": 0}
    items = [d for d in base.iterdir() if d.is_dir()]
    files = sum(1 for d in items for p in d.rglob("*") if p.is_file())
    for d in items:
        shutil.rmtree(d, ignore_errors=True)
    return {"purged": len(items), "files": files}
