"""M8 / S6：把定稿分镜编译成视频提示词（`MOTION-...` + `GROUP-...`）。

## 这一层是「编译器」，不是「创作者」

分镜是给人看的设计稿，视频模型需要的是连贯动态正文。两者读者不同，所以 M8 是**独立产物**
（`章节/<章节>/视频提示词.md`），不是往五类产出里再加一个「生视频文字描述」字段。

编译边界（技能包 `VID-01`）：

| 沿用分镜定稿，不改 | 允许新增 |
| --- | --- |
| 起点 / 终点 / 时长 / 台词 / 参考图 | 动作因果与先后、微表情与呼吸、运镜与焦段、声音与环境底声（`VID-02`/`VID-08`） |

`VID-21` 允许在不改起止状态与剧本事实的前提下改写动作组合——这是「模型适配改写」，不是剧情创作。

## 台词为什么「不经 LLM 复述」（PRD M8-FR9 / P1-3）

只靠事后机检挡不住改写：模型写了什么就已经落进正文了。所以这里做的是**结构上不给机会**：

1. 台词由代码从分镜逐字搬进 `MotionPrompt.dialogue`，**LLM 的输出契约里根本没有这个字段**；
2. 台词作为只读节拍参考传给 LLM（它据此写开口时长与口型神态），system 明令正文不得写出台词原文；
3. 仍有一道事后扫描：正文里任何引号包裹的 ≥4 字中文引文，都必须在《剧本》《视觉设定》《分镜》
   里逐字找得到，否则该条判废（`VID-25`）。

任一条判废即**整份不落盘**：`VID-15` 要求全集不重不漏，写一份缺镜的文档比不写更糟。

## GROUP 归组是纯函数（FR4 / 9.6 / OPT-1）

4–15 秒是**投产单元**的时长，不是分镜的硬指标。所以：

- `MOTION` 时长 = `SHOT` 时长（整秒），单镜 > 15s 直接抛错要求回 S4 拆镜（OPT-1，绝不生成超长组）；
- 单镜已 ≥ 4s 的走「单拍」，不建组；
- 单镜 < 4s 的（碎片镜）向后贪心并组，组时长 = 成员之和，且 ≤ 15s；
- 每个 `MOTION` 至多进一个组，全集不重不漏。

`3s + 4s + 3s → GROUP 10s` 正是 PRD M8-FR4 的验收样例，贪心条件写成
「凑够 4s 之前必须继续吃；够 4s 之后只继续吃碎片镜」，得到的就是 10s 一组。

## 三态与落盘

正文只在 `章节/<章节>/视频提示词.md`，清单 `_manifest.json` 的 `video_prompts[]` 只存索引与 hash。
`draft` 覆盖重跑；`edited` / `approved` 不碰主文件，模板 hash 变了另写 `.generated.md` 对照副本。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger

from ..core.schemas import (
    AssetManifest,
    Assets,
    Character,
    GateIssue,
    GroupPrompt,
    MotionPrompt,
    Prop,
    Scene,
    Shot,
    StoryboardGroup,
    VideoPromptDetail,
    VideoPromptEntry,
    VideoPromptItem,
    VideoPromptResponse,
    VideoRef,
)
from ..knowledge.skills import build_skill_section
from . import chains, prompts
from .asset_store import (
    CHAPTER_DIR,
    GENERATED_SUFFIX,
    AssetNotFound,
    _atomic_write,
    body_hash,
    load_manifest,
    novel_dir,
    resolve_root,
    save_manifest,
    utc_now,
)

#: 本阶段的提示词版本。与文生文主链 v7 分开编号，便于单独回归（同 refine-v1 的口径）。
PROMPT_VERSION = "video-v1"

#: 模型单条时长上下限（技能包 `VID-13` / `model-and-delivery-profiles.md` 的 generic 档）。
MIN_SECONDS = 4
MAX_SECONDS = 15
#: 单镜可拍下限（与 `schemas.check_storyboards` 同口径，这里只用于告警文案）。
MIN_SHOT_SECONDS = 1.2

#: 参考槽位「用途」按资产类别分配：角色看脸与造型、道具看形制、场景看空间。
PURPOSE_BY_CATEGORY: dict[str, str] = {
    "character": "外貌",
    "prop": "主体",
    "scene": "空间布局",
}
#: 图片提示词文档里每类的标题后缀（与 `image_prompts.py` 的三个 body 模板一致），
#: PLAN 槽位指向 `IMG-...` 时《…》内的名称必须与《图片提示词.md》标题逐字相同。
IMAGE_TITLE_SUFFIX: dict[str, str] = {
    "character": "角色设定图",
    "scene": "空镜设定图",
    "prop": "道具设定图",
}
_IMG_PREFIX = {"character": "IMG-CHAR", "scene": "IMG-SCENE", "prop": "IMG-PROP"}
#: 槽位 ID 的类别缩写（技能包要求只用 `A-Z0-9-`，且同类按 `顺序` 连续编号）。
_SLOT_TAG = {"character": "CHAR", "scene": "SCENE", "prop": "PROP"}

#: 可复制正文的纯净度红线（`VID-22`）：内部编号、规则号、文件路径、流程备注都不许出现。
_IMPURE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("内部编号", re.compile(r"\b(?:IMG|SHOT|MOTION|GROUP|REF|PLAN)-[A-Z0-9-]+\b")),
    ("规则号", re.compile(r"\b(?:VID|SHT|CON|AST|IMG)-\d{1,2}\b")),
    ("连戏锁编号", re.compile(r"\bLOCK-[A-Z0-9-]+\b")),
    ("文件名", re.compile(r"[^\s，。；、]{1,60}\.(?:png|jpe?g|webp|mp4|mov|md|json)\b", re.IGNORECASE)),
    ("文件路径", re.compile(r"(?:[A-Za-z]:\\|(?:^|[\s（(])/(?:[^\s/]+/)+)")),
    ("流程备注", re.compile(r"(?:待补参考图|见参考图|上一版|重跑|返工|待定稿|TODO|FIXME)", re.IGNORECASE)),
)
#: 引号包裹的发声引文（与技能包 `creator_markdown_check.QUOTE_RE` 同口径）。
_QUOTE_RE = re.compile(r"「[^」]*」|『[^』]*』|“[^”]*”|\"[^\"]*\"")
#: 只有 ≥4 个连续汉字才算「一句台词」，更短的通常是画面里的标签与语气词。
_SPOKEN_RUN_RE = re.compile(r"[\u3400-\u9fff]{4,}")


class VideoPromptError(ValueError):
    """M8 的业务错误基类：统一由 `api/errors.py` 映射成 400。"""


class UnsupportedShotError(VideoPromptError):
    """单镜时长超出模型单条上限，必须回 S4 拆镜（OPT-1），不许生成超长组。"""


class PromptRejected(VideoPromptError):
    """编译结果没过机检（台词被改写、正文不纯、覆盖不全等），整份不落盘。"""


# ------------------------------------------------------------------ 时长与编号

def whole_seconds(value: object) -> int:
    """时长一律按**整秒**处理（M9-FR9 的端口口径），四舍五入，最小 1 秒。

    ## 为什么不用内置 `round()`

    `round()` 是**银行家舍入**（round-half-to-even）：3.5→4、4.5→4、2.5→2、5.5→6。
    同一章里两个都是 `.5` 的镜会走向相反方向，全章总时长随机漂移（实测第1章 23 镜
    原总时长 87.0s，编译后 89s）。分镜时长是**创作数据**，用户写的 4.5 秒就是想要
    "四秒半"，没有"取偶数"这层语义。

    所以改成 `floor(x + 0.5)`：一律向上进位到最近的整数，可预测、可解释。
    """
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1
    return max(1, math.floor(number + 0.5))


def motion_id_for(episode: str, index: int) -> str:
    """`MOTION-<EP>-NNN`：与同名 `SHOT-<EP>-NNN` 一一对应（技能包机检要求 ID 后缀相等）。"""
    return f"MOTION-{episode}-{index:03d}"


def shot_id_for(episode: str, index: int) -> str:
    return f"SHOT-{episode}-{index:03d}"


def group_id_for(episode: str, index: int) -> str:
    return f"GROUP-{episode}-{index:02d}"


def video_prompt_id(novel: str, chapter: str) -> str:
    """稳定 id：同一本小说同一章永远同一个 id，章节目录改名也不会张冠李戴。"""
    digest = hashlib.sha1(f"{novel}:{chapter}".encode()).hexdigest()[:8]
    return f"vp-{digest}"


# ------------------------------------------------------------------ 分镜.md 解析

_GROUP_HEAD = re.compile(r"^##[ \t\u3000]+(\S+)[ \t\u3000]*·[ \t\u3000]*([\d.]+)s[ \t\u3000]*·[ \t\u3000]*(.*)$")
_SHOT_HEAD = re.compile(r"^###[ \t\u3000]+镜[ \t\u3000]*(\d+)[ \t\u3000]*·[ \t\u3000]*([\d.]+)s[ \t\u3000]*·[ \t\u3000]*(.*)$")
_KV_LINE = re.compile(r"^[ \t\u3000]*[-*+][ \t\u3000]*(运镜|目的|画面|台词|站位)[ \t\u3000]*[：:][ \t\u3000]*(.*)$")
_SUMMARY_LINE = re.compile(r"^[ \t\u3000]*>[ \t\u3000]*(.*)$")


def parse_storyboard_markdown(text: str) -> list[StoryboardGroup]:
    """把归档的 `章节/<章节>/分镜.md` 读回 `StoryboardGroup` 列表。

    只认 `archive._render_storyboards` 写出的那套格式（`## G01 · 15.0s · 场景` /
    `### 镜 1 · 4.0s · 全景 / 平视` / `- 运镜：…`）。格式对不上就抛 `VideoPromptError`，
    不猜——猜错的代价是把别的字段当台词，那是事故级红线。
    """
    groups: list[StoryboardGroup] = []
    current: dict | None = None
    shot: dict | None = None

    def flush_shot() -> None:
        nonlocal shot
        if current is None or shot is None:
            shot = None
            return
        current["shots"].append(
            Shot(
                shot_no=int(shot["shot_no"]),
                duration=float(shot["duration"]),
                shot_size=shot.get("shot_size") or "中景",
                angle=shot.get("angle") or "平视",
                camera=shot.get("camera") or "机位固定",
                function=shot.get("function") or "推进",
                content=shot.get("content") or "",
                dialogue=shot.get("dialogue") or "",
                blocking=shot.get("blocking") or "",
            )
        )
        shot = None

    def flush_group() -> None:
        nonlocal current
        flush_shot()
        if current is None:
            return
        if not current["shots"]:
            current = None
            return
        total = round(sum(item.duration for item in current["shots"]), 2)
        groups.append(
            StoryboardGroup(
                group_id=current["group_id"],
                duration=current["duration"] or total,
                location=current["location"],
                summary=current["summary"],
                shots=current["shots"],
            )
        )
        current = None

    for raw in text.splitlines():
        line = raw.rstrip()
        group_head = _GROUP_HEAD.match(line)
        if group_head and not line.startswith("###"):
            flush_group()
            current = {
                "group_id": group_head.group(1),
                "duration": float(group_head.group(2)),
                "location": group_head.group(3).strip(),
                "summary": "",
                "shots": [],
            }
            continue
        shot_head = _SHOT_HEAD.match(line)
        if shot_head:
            flush_shot()
            if current is None:
                continue
            size_angle = [part.strip() for part in shot_head.group(3).split("/")]
            shot = {
                "shot_no": shot_head.group(1),
                "duration": shot_head.group(2),
                "shot_size": size_angle[0] if size_angle else "",
                "angle": size_angle[1] if len(size_angle) > 1 else "",
            }
            continue
        kv = _KV_LINE.match(line)
        if kv and shot is not None:
            key = {"运镜": "camera", "目的": "function", "画面": "content",
                   "台词": "dialogue", "站位": "blocking"}[kv.group(1)]
            shot[key] = kv.group(2).strip()
            continue
        summary = _SUMMARY_LINE.match(line)
        if summary and current is not None and not current["shots"] and not current["summary"]:
            current["summary"] = summary.group(1).strip()
    flush_group()
    return groups


# ------------------------------------------------------------------ 归档资产回读

_ASSET_HEAD = re.compile(
    r"^#[ \t\u3000]*(角色|场景|道具)[ \t\u3000]*·[ \t\u3000]*(.+?)[ \t\u3000]*$", re.MULTILINE
)
_ASSET_FIELD = re.compile(
    r"^[ \t\u3000]*[-*+][ \t\u3000]*(外貌与服饰|外观特征|本集状态|角色声线|资产描述|时间|光线|氛围|归属角色|外观|状态变化)"
    r"[ \t\u3000]*[：:][ \t\u3000]*(.*)$"
)


def load_assets_from_archive(root: str | Path | None, novel: str) -> Assets:
    """从归档目录回读三类资产（`角色/<名>/<名>.md` 等），供 M8 绑定参考图与出场设定。

    只读 `<名>.md` 里的固定字段；缺失字段留空，绝不猜。找不到小说目录就返回空资产表
    （此时 M8 仍可编译，只是没有参考图可绑，会走文生视频）。
    """
    from .asset_store import CATEGORY_DIRS

    assets = Assets()
    try:
        base = novel_dir(root, novel)
    except ValueError:
        return assets
    if not base.is_dir():
        return assets
    for category, dir_name in CATEGORY_DIRS.items():
        category_root = base / dir_name
        if not category_root.is_dir():
            continue
        for child in sorted(category_root.iterdir()):
            doc = child / f"{child.name}.md"
            if not child.is_dir() or not doc.is_file():
                continue
            try:
                text = doc.read_text(encoding="utf-8")
            except OSError:
                continue
            head = _ASSET_HEAD.search(text)
            if head is None:
                continue
            # 条目名以目录名为准（同名冲突时目录名带序号），标题只用来确认类别没串
            name = child.name
            fields: dict[str, str] = {}
            for line in text.splitlines():
                match = _ASSET_FIELD.match(line)
                if match:
                    fields[match.group(1)] = match.group(2).strip()
            if category == "character":
                assets.characters.append(
                    Character(
                        name=name,
                        appearance=fields.get("外貌与服饰", ""),
                        stable_features=fields.get("外观特征", ""),
                        state=fields.get("本集状态", ""),
                        voice=fields.get("角色声线", ""),
                        prompt=fields.get("资产描述", ""),
                    )
                )
            elif category == "scene":
                assets.scenes.append(
                    Scene(
                        name=name,
                        time=fields.get("时间", ""),
                        light=fields.get("光线", ""),
                        atmosphere=fields.get("氛围", ""),
                        prompt=fields.get("资产描述", ""),
                    )
                )
            else:
                assets.props.append(
                    Prop(
                        name=name,
                        owner=fields.get("归属角色", ""),
                        appearance=fields.get("外观", ""),
                        state_changes=fields.get("状态变化", ""),
                        prompt=fields.get("资产描述", ""),
                    )
                )
    return assets


# ------------------------------------------------------------------ 参考图规划

def _asset_names_in(text: str, names: Iterable[str]) -> list[str]:
    """出场判定：资产名在镜头的画面/站位文本里逐字出现，就算这一镜入画。

    确定性规则，不上 LLM——猜错出场只会让参考图多挂或少挂，正文仍会写全外观。
    """
    return [name for name in names if name and name in text]


def plan_refs(
    shot: Shot,
    assets: Assets,
    *,
    manifest: AssetManifest | None,
    location: str = "",
    first_frame: str = "",
    last_frame: str = "",
) -> tuple[list[VideoRef], list[GateIssue], str]:
    """给一镜规划参考槽位，返回 `(refs, issues, generate_mode)`。

    优先级（对应 FR3 / FR6 / VID-03 / VID-24）：

    1. 分镜绑了可用的首帧图 → `图生视频` + `起始帧` 槽位；绑了尾帧则补 `结束帧`；
    2. 否则，本镜出场资产里有已落盘图片 → `图生视频`，按类别挂 `外貌`/`主体`/`空间布局`；
    3. 否则，出场资产有 `IMG-...` 提示词条目 → `图生视频` + `PLAN-...` 挂图计划
       （创作者在外部工具按序挂图，比擅自降级成文生视频更诚实）；
    4. 都没有 → `文生视频`，必须给出非空开场画面。

    「挂结束帧必同时挂起始帧」在这里就挡掉：只绑尾帧时尾帧直接丢弃并报 `last_without_first`。
    """
    issues: list[GateIssue] = []
    text = f"{shot.content} {shot.blocking}"
    refs: list[VideoRef] = []
    images = {item.prompt_id: item for item in (manifest.images if manifest else [])}
    entries = {item.id: item for item in (manifest.entries if manifest else [])}

    if first_frame:
        record = _resolve_frame(manifest, first_frame)
        if record is None:
            issues.append(
                GateIssue(code="first_frame_missing", detail=f"首帧 {first_frame} 未在清单里登记，已忽略")
            )
        else:
            refs.append(
                VideoRef(
                    slot="REF-START",
                    order=1,
                    locator=record.path,
                    name=record.asset_name or record.img_id or "分镜首帧",
                    purpose="起始帧",
                    control="本镜起始构图、人物站位与外观",
                    not_control="本镜动作过程与运镜",
                )
            )
            if last_frame:
                last = _resolve_frame(manifest, last_frame)
                if last is None:
                    issues.append(
                        GateIssue(
                            code="last_frame_missing",
                            detail=f"尾帧 {last_frame} 未在清单里登记，已忽略",
                        )
                    )
                else:
                    refs.append(
                        VideoRef(
                            slot="REF-END",
                            order=2,
                            locator=last.path,
                            name=last.asset_name or last.img_id or "分镜尾帧",
                            purpose="结束帧",
                            control="本镜终点构图与落定姿态",
                            not_control="本镜动作过程与运镜",
                        )
                    )
    elif last_frame:
        issues.append(
            GateIssue(
                code="last_without_first",
                detail="只绑了结束帧、没有起始帧；按 SHT-25/FR6 丢弃结束帧",
            )
        )

    if refs:
        return refs, issues, "图生视频"

    # 出场资产：角色 → 外貌，道具 → 主体，场景（本组场景名）→ 空间布局。
    # `顺序` 按类别各自从 1 连续编号（VID-17），跨类别混编会让外部挂图对不上号。
    candidates: list[tuple[str, str, str]] = []  # (category, name, prompt_id)
    for name in _asset_names_in(text, [c.name for c in assets.characters]):
        candidates.append(("character", name, _prompt_id("character", name)))
    for name in _asset_names_in(text, [p.name for p in assets.props]):
        candidates.append(("prop", name, _prompt_id("prop", name)))
    for name in _asset_names_in(location or text, [s.name for s in assets.scenes]):
        candidates.append(("scene", name, _prompt_id("scene", name)))

    order_by_category: dict[str, int] = {}
    for category, name, prompt_id in candidates:
        order = order_by_category.get(category, 0) + 1
        record = images.get(prompt_id)
        if record is not None:
            refs.append(
                VideoRef(
                    slot=f"REF-{_SLOT_TAG[category]}-{order:02d}",
                    order=order,
                    locator=record.path,
                    name=name,
                    purpose=PURPOSE_BY_CATEGORY[category],
                    control=f"{name}的外观与关键结构",
                    not_control="本镜动作过程、机位与光线",
                )
            )
            order_by_category[category] = order
            continue
        entry = entries.get(prompt_id)
        if entry is not None:
            refs.append(
                VideoRef(
                    slot=f"PLAN-{_SLOT_TAG[category]}-{order:02d}",
                    kind="PLAN",
                    order=order,
                    locator=entry.img_id,
                    name=f"{name}{IMAGE_TITLE_SUFFIX[category]}",
                    purpose=PURPOSE_BY_CATEGORY[category],
                    control=f"{name}的外观与关键结构",
                    not_control="本镜动作过程、机位与光线",
                )
            )
            order_by_category[category] = order

    if refs:
        issues.append(
            GateIssue(
                code="first_frame_missing",
                detail="没有分镜首帧图，只能挂资产设定图；投产前建议先出本镜首帧",
            )
        )
        return refs, issues, "图生视频"
    return [], issues, "文生视频"


def _prompt_id(category: str, name: str) -> str:
    from .asset_store import stable_id

    return stable_id(category, name)


def _resolve_frame(manifest: AssetManifest | None, token: str):
    """首帧/尾帧 token 可以是图片 id（`mi-...`）也可以是清单里的图片路径。"""
    if manifest is None:
        return None
    for item in manifest.images:
        if item.id == token or item.path == token:
            return item
    return None


def img_id_for(category: str, index: int) -> str:
    return f"{_IMG_PREFIX[category]}-{index:03d}"


# ------------------------------------------------------------------ 正文纯净度与台词守真

def scan_purity(text: str) -> list[str]:
    """可复制正文纯净度扫描（FR7 / VID-22）：返回命中的问题描述，空列表即干净。"""
    problems: list[str] = []
    for label, pattern in _IMPURE_PATTERNS:
        match = pattern.search(text or "")
        if match:
            problems.append(f"{label}：{match.group(0)[:40]}")
    return problems


def quoted_speech(text: str) -> list[str]:
    """正文里引号包裹的、≥4 个汉字的引文（与技能包机检同口径）。"""
    found: list[str] = []
    for quoted in _QUOTE_RE.findall(text or ""):
        inner = quoted[1:-1]
        if _SPOKEN_RUN_RE.search(inner):
            found.append(inner.strip())
    return found


def invented_speech(text: str, sources: Sequence[str]) -> list[str]:
    """引文在上游文档里逐字找不到即视为编造（FR5 / VID-25）。"""
    return [run for run in quoted_speech(text) if not any(run in source for source in sources)]


# ------------------------------------------------------------------ 确定性编译（零 LLM / mock / LLM 失败兜底）

def _camera_phrase(camera: str) -> str:
    text = (camera or "").strip()
    if not text:
        return "机位固定"
    return text


def fallback_prompt(
    shot: Shot,
    *,
    mode: str,
    opening: str,
    ending: str,
    locks: Sequence[str] = (),
) -> str:
    """不用 LLM 也能写出一条合法正文：起手 → 动作 → 运镜 → 终点，全部来自分镜已有字段。

    这是 mock 通道与 LLM 缺字段时的兜底，**不编造任何分镜没有的信息**：所有句子都来自
    分镜已有字段，只补足「动态正文」必需的句式连接。同一句事实不重复写两遍。
    """
    parts: list[str] = []
    content = (shot.content or "").strip().rstrip("。")
    if mode == "文生视频" and opening:
        # 文生视频的开场画面已含人物/场景/光线/景别机位，正文直接承接，不再另起一句
        parts.append(opening.rstrip("。") + "。")
    else:
        parts.append(f"{shot.shot_size or '中景'}，{shot.angle or '平视'}视角。")
    camera = _camera_phrase(shot.camera)
    parts.append("机位固定。" if camera == "机位固定" else f"镜头{camera}。")
    if content:
        parts.append(content + "。")
    if locks:
        parts.append("；".join(lock for lock in locks if lock) + "。")
    tail = (ending or "").strip().rstrip("。")
    if tail and tail not in content:
        parts.append(f"最终停在{tail}。")
    return "".join(parts)


def _opening_for(shot: Shot, group: StoryboardGroup, assets: Assets) -> str:
    """文生视频的开场画面：起点人物 + 造型 + 场景 + 构图 + 光线，全部取自已有事实。"""
    text = f"{shot.content} {shot.blocking}"
    people = _asset_names_in(text, [c.name for c in assets.characters])
    scene = next((s for s in assets.scenes if s.name == group.location), None)
    parts: list[str] = []
    if people:
        parts.append("、".join(people) + "入画")
    parts.append(f"地点是{group.location or '本场空间'}")
    if scene is not None and scene.light:
        parts.append(f"光线为{scene.light.rstrip('。')}")
    parts.append(f"{shot.shot_size or '中景'}景别、{shot.angle or '平视'}机位")
    if shot.blocking:
        parts.append(f"站位：{shot.blocking}")
    return "，".join(parts) + "。"


def _ending_for(shot: Shot) -> str:
    """终点：分镜「画面」字段里 `起点→动作→终点` 的最后一段，原样沿用（VID-01）。"""
    content = (shot.content or "").strip().rstrip("。")
    if not content:
        return ""
    for separator in ("→", "->", "——"):
        if separator in content:
            return content.rsplit(separator, 1)[1].strip()
    return content


# ------------------------------------------------------------------ LLM 编译（1 次调用）

@dataclass
class _ShotPlan:
    """一镜的编译输入：LLM 只看到它，输出只能填 action/prompt/opening/ending。"""

    motion_id: str
    shot: Shot
    group: StoryboardGroup
    mode: str
    refs: list[VideoRef]
    opening: str
    ending: str

    def payload(self) -> dict:
        return {
            "motion_id": self.motion_id,
            "分镜时长": whole_seconds(self.shot.duration),
            "生成方式": self.mode,
            "景别": self.shot.shot_size,
            "角度": self.shot.angle,
            "运镜": self.shot.camera,
            "起点到终点": self.shot.content,
            "站位": self.shot.blocking,
            # 台词是只读节拍参考：输出契约里没有这个字段，正文也不许复述
            "台词（只读，禁止在正文复述）": self.shot.dialogue,
            "开场画面": self.opening,
            "终点": self.ending,
            "参考图": [ref.to_markdown() for ref in self.refs],
        }


def _llm_payload(plans: Sequence[_ShotPlan]) -> str:
    return json.dumps([plan.payload() for plan in plans], ensure_ascii=False, indent=2)


def _call_llm(
    plans: Sequence[_ShotPlan],
    *,
    language: str,
    collector: chains.UsageCollector,
    skill_text: str,
) -> dict[str, dict]:
    """一次 LLM 调用补动作/运镜，返回 `motion_id -> {action, prompt, opening, ending}`。

    输出契约里**没有台词字段**：模型在结构上就没有改写台词的机会（FR9 / P1-3）。
    """
    client = chains.build_chain()
    system = prompts.render_video_system(skill_text=skill_text, language=language)
    user = (
        "<storyboard_table>\n"
        + _llm_payload(plans)
        + "\n</storyboard_table>\n\n"
        "请严格按系统提示的输出契约，只返回 JSON 对象；motions 必须覆盖上面每一条 motion_id，"
        "一条不多一条不少。"
    )
    raw = client.invoke(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        config=chains.run_config(
            stage="video_prompts",
            mode="compile",
            prompt_version=PROMPT_VERSION,
            collector=collector,
        ),
    )
    from .llm import _parse_json  # 与主链共用同一份容错解析，不另写一套

    data = _parse_json(raw)
    items = data.get("motions") or []
    out: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, Mapping):
            continue
        motion_id = str(item.get("motion_id") or "").strip()
        if not motion_id:
            continue
        out[motion_id] = {
            "action": str(item.get("action") or "").strip(),
            "prompt": str(item.get("prompt") or "").strip(),
            "opening": str(item.get("opening") or "").strip(),
            "ending": str(item.get("ending") or "").strip(),
        }
    return out


# ------------------------------------------------------------------ GROUP 归组（纯函数）

def plan_groups(
    entries: Sequence[tuple[MotionPrompt, str]],
    *,
    episode: str,
    max_seconds: int = MAX_SECONDS,
) -> tuple[list[GroupPrompt], list[GateIssue]]:
    """同场次相邻 MOTION 贪心归组，返回 `(groups, issues)`。零 LLM。

    单镜 > 15s 直接抛 `UnsupportedShotError`（OPT-1：回 S4 拆镜，绝不生成超长组）。
    单镜已 ≥ 4s 的走单拍；< 4s 的碎片镜必须并组，凑不够 4s 就报 `group_fragment`。
    """
    groups: list[GroupPrompt] = []
    issues: list[GateIssue] = []
    for motion, _location in entries:
        if motion.duration > max_seconds:
            raise UnsupportedShotError(
                f"{motion.motion_id} 时长 {motion.duration}s 超过模型单条上限 {max_seconds}s；"
                "请回 S4 拆镜后再编译视频提示词（不允许生成超长组）"
            )

    index = 0
    group_no = 0
    total = len(entries)
    while index < total:
        motion, location = entries[index]
        if motion.duration >= MIN_SECONDS:
            index += 1
            continue
        members = [motion]
        seconds = motion.duration
        cursor = index + 1
        while cursor < total:
            nxt, nxt_location = entries[cursor]
            if nxt_location != location:
                break
            if seconds + nxt.duration > max_seconds:
                break
            # 凑够 4s 之前必须继续吃；够 4s 之后只继续吃碎片镜
            if seconds >= MIN_SECONDS and nxt.duration >= MIN_SECONDS:
                break
            members.append(nxt)
            seconds += nxt.duration
            cursor += 1
        if seconds < MIN_SECONDS:
            issues.append(
                GateIssue(
                    code="group_fragment",
                    detail=f"{motion.motion_id} 起连续镜头只能凑到 {seconds}s < 4s，"
                    "无法组成合生分组，请回 S4 合并相邻镜或加长",
                )
            )
            index = max(cursor, index + 1)
            continue
        group_no += 1
        groups.append(
            GroupPrompt(
                group_id=group_id_for(episode, group_no),
                title=f"{location or '本场'} · {members[0].title}–{members[-1].title}",
                members=[m.motion_id for m in members],
                duration=seconds,
                reason=f"同场次相邻、共 {len(members)} 镜，合计 {seconds}s 落在 4–15s",
                prompt="\n".join(
                    f"镜头{position}：{member.prompt}"
                    for position, member in enumerate(members, start=1)
                ),
            )
        )
        index = cursor
    return groups, issues


def plan_groups_by_boundary(
    entries: Sequence[tuple[MotionPrompt, str]],
    *,
    episode: str,
    max_seconds: int = MAX_SECONDS,
) -> tuple[list[GroupPrompt], list[GateIssue]]:
    """按分镜组边界归组（S6 主路径）：S4 定稿的 `G01`/`G02`… 就是投产组。

    与 `plan_groups` 的区别：后者按「场景名相邻 + 碎片镜贪心」重算，会把分镜组
    拆散，并把章末那颗没有后继的碎片镜丢成 `motion_fragment` 阻断（VID-15）。
    这里直接沿用分镜组边界，只在「组内逐镜取整之和 > 15s」时贪心拆成多个组。
    碎片镜作为组成员跟着进组——VID-15 只要求不重不漏，不要求组成员各自 ≥4s。
    """
    groups: list[GroupPrompt] = []
    issues: list[GateIssue] = []
    index = 0
    total = len(entries)
    while index < total:
        boundary = entries[index][1]
        block: list[MotionPrompt] = []
        while index < total and entries[index][1] == boundary:
            block.append(entries[index][0])
            index += 1

        # VID-13：GROUP 是给「碎片镜合生」用的。整组都 ≥4s 时各自单拍即可，
        # 不为凑组而建组——否则文档多出一条无投产价值的 GROUP，也不符合原语义。
        if all(m.duration >= MIN_SECONDS for m in block):
            continue

        cursor = 0
        while cursor < len(block):
            chunk = [block[cursor]]
            seconds = chunk[0].duration
            cursor += 1
            while cursor < len(block) and seconds + block[cursor].duration <= max_seconds:
                chunk.append(block[cursor])
                seconds += block[cursor].duration
                cursor += 1

            if len(chunk) == 1 and chunk[0].duration >= MIN_SECONDS:
                continue  # 单镜 ≥4s 走单拍，不建组
            if len(chunk) == 1 and chunk[0].duration < MIN_SECONDS:
                # 孤立碎片镜：能并进上一组就并，否则回 S4（单镜不足下限）
                if groups and groups[-1].duration + seconds <= max_seconds:
                    last = groups[-1]
                    last.members.append(chunk[0].motion_id)
                    last.duration += seconds
                    last.prompt += f"\n镜头{len(last.members)}：{chunk[0].prompt}"
                    continue
                issues.append(GateIssue(code="group_fragment", detail=(
                    f"{chunk[0].motion_id} 孤立碎片 {seconds}s < {MIN_SECONDS}s，"
                    "无法并入分镜组，请回 S4 合并相邻镜或加长"
                )))
                continue

            groups.append(
                GroupPrompt(
                    group_id=group_id_for(episode, len(groups) + 1),
                    title=f"{boundary or '本场'} · {chunk[0].title}–{chunk[-1].title}",
                    members=[m.motion_id for m in chunk],
                    duration=seconds,
                    reason=f"沿用分镜组 {boundary}，{len(chunk)} 镜合计 {seconds}s",
                    prompt="\n".join(
                        f"镜头{position}：{member.prompt}"
                        for position, member in enumerate(chunk, start=1)
                    ),
                )
            )
    return groups, issues


def check_coverage(
    motions: Sequence[MotionPrompt],
    groups: Sequence[GroupPrompt],
    *,
    shots: Sequence[Shot],
    max_seconds: int = MAX_SECONDS,
) -> list[GateIssue]:
    """全集不重不漏 + 组时长自洽（FR4 / VID-15），外加单拍碎片告警。"""
    issues: list[GateIssue] = []
    motion_ids = [m.motion_id for m in motions]
    if len(motion_ids) != len(set(motion_ids)):
        issues.append(GateIssue(code="motion_duplicate", detail="MOTION 编号重复"))
    if len(motions) != len(shots):
        issues.append(
            GateIssue(
                code="motion_coverage",
                detail=f"分镜 {len(shots)} 镜，视频提示词 {len(motions)} 条，未做到一镜一条",
            )
        )
    durations = {m.motion_id: m.duration for m in motions}
    owner: dict[str, str] = {}
    for group in groups:
        if len(group.members) != len(set(group.members)):
            issues.append(
                GateIssue(code="group_member_duplicate", group_id=group.group_id,
                          detail="同一组成员重复")
            )
        unknown = [m for m in group.members if m not in durations]
        if unknown:
            issues.append(
                GateIssue(code="group_member_unknown", group_id=group.group_id,
                          detail=f"成员不是已有的 MOTION：{'、'.join(unknown)}")
            )
        for member in group.members:
            if member in owner:
                issues.append(
                    GateIssue(code="group_overlap", group_id=group.group_id,
                              detail=f"{member} 已属于 {owner[member]}，一个镜头只能进一个组")
                )
            owner.setdefault(member, group.group_id)
        known = [durations[m] for m in group.members if m in durations]
        if known and sum(known) != group.duration:
            issues.append(
                GateIssue(code="group_sum", group_id=group.group_id,
                          detail=f"组时长 {group.duration}s ≠ 成员之和 {sum(known)}s")
            )
        if group.duration > max_seconds:
            issues.append(
                GateIssue(code="group_overlong", group_id=group.group_id,
                          detail=f"组时长 {group.duration}s > {max_seconds}s，超模型单条上限")
            )
        if group.duration < MIN_SECONDS:
            issues.append(
                GateIssue(code="group_fragment", group_id=group.group_id,
                          detail=f"组时长 {group.duration}s < {MIN_SECONDS}s，低于模型单条下限")
            )
    for motion in motions:
        if motion.duration < MIN_SECONDS and motion.motion_id not in owner:
            issues.append(
                GateIssue(code="motion_fragment", detail=(
                    f"{motion.motion_id} 只有 {motion.duration}s 且未归入任何合生分组；"
                    "单拍必须 ≥ 4s"
                ))
            )
    return issues


# ------------------------------------------------------------------ 文档

def build_document(
    *,
    chapter_title: str,
    motions: Sequence[MotionPrompt],
    groups: Sequence[GroupPrompt],
) -> str:
    """整份《视频提示词.md》：先逐镜 MOTION，再 GROUP 分组（技能包的结构顺序）。"""
    parts = [
        f"# 视频提示词 · {chapter_title}\n\n",
        (
            "> 由定稿分镜编译：起点、终点、时长、台词与参考图沿用分镜，未改一字；"
            "GROUP 为合生分组视图，组时长 = 成员之和。\n\n"
        ),
    ]
    for motion in motions:
        parts.append(motion.to_markdown())
        parts.append("\n")
    for group in groups:
        parts.append(group.to_markdown())
        parts.append("\n")
    return "".join(parts).rstrip() + "\n"


def _split_items(document: str) -> list[VideoPromptItem]:
    """从正文里抽逐条索引（清单只存索引与 hash，不存正文）。"""
    items: list[VideoPromptItem] = []
    blocks = re.split(r"(?m)^##[ \t\u3000]+(?=(?:MOTION|GROUP)-)", document)
    by_id: dict[str, VideoPromptItem] = {}
    group_members: dict[str, list[str]] = {}
    for block in blocks[1:]:
        head = re.match(r"^((?:MOTION|GROUP)-[A-Z0-9-]+)[ \t\u3000]*·[ \t\u3000]*(.*)", block)
        if head is None:
            continue
        item_id = head.group(1)
        body = block[head.end():]
        fields = {
            key: value.strip()
            for key, value in re.findall(
                r"(?m)^-[ \t\u3000]*([^：\n]+)[ \t\u3000]*[：:][ \t\u3000]*(.*)$", body
            )
        }
        copyable = re.search(r"(?m)^###[ \t\u3000]+可复制提示词[ \t\u3000]*$", body)
        prompt_text = body[copyable.end():] if copyable else ""
        prompt_text = "\n".join(
            line.lstrip(">").strip() for line in prompt_text.splitlines() if line.strip()
        ).strip()
        kind = "MOTION" if item_id.startswith("MOTION-") else "GROUP"
        refs_text = fields.get("输入参考图", "")
        first = re.search(
            r"(REF-[A-Z0-9-]+|PLAN-[A-Z0-9-]+)（顺序：\d+）[^；]*用途：起始帧", refs_text
        )
        last = re.search(
            r"(REF-[A-Z0-9-]+|PLAN-[A-Z0-9-]+)（顺序：\d+）[^；]*用途：结束帧", refs_text
        )
        item = VideoPromptItem(
            id=item_id,
            kind=kind,
            shot_ref=fields.get("分镜", ""),
            group_id="",
            duration=whole_seconds(re.sub(r"[^\d.]", "", fields.get("时长", "")) or 0),
            generate_mode=fields.get("生成方式", ""),
            first_frame=first.group(1) if first else "",
            last_frame=last.group(1) if last else "",
            prompt_hash=body_hash(prompt_text),
            status="draft",
        )
        items.append(item)
        by_id[item_id] = item
        if kind == "GROUP":
            group_members[item_id] = [
                member.strip()
                for member in re.split(r"[、,，]", fields.get("成员", ""))
                if member.strip()
            ]
    # 回填 MOTION 所属分组：每个 MOTION 至多一个组（VID-15）
    for group_id, members in group_members.items():
        for member in members:
            target = by_id.get(member)
            if target is not None and not target.group_id:
                target.group_id = group_id
    return items


# ------------------------------------------------------------------ 落盘与三态

def _chapter_dir_name(title: str) -> str:
    from .archive import _chapter_dir_name as normalize

    return normalize(title)


def resolve_chapter_dir(root: str | Path | None, novel: str, chapter_title: str) -> tuple[Path, str]:
    """章节目录：已存在的同名目录优先，否则按标题主名新建（不预建空文件）。"""
    base = novel_dir(root, novel)
    chapter_root = base / CHAPTER_DIR
    wanted = (chapter_title or "").strip()
    candidates = [wanted, _chapter_dir_name(wanted)] if wanted else ["未命名章节"]
    for candidate in candidates:
        target = chapter_root / candidate
        if candidate and target.is_dir():
            return target, candidate
    name = candidates[-1]
    return chapter_root / name, name


def save_video_prompts(
    root: str | Path | None,
    *,
    novel: str,
    chapter_title: str,
    document: str,
    episode: str = "EP001",
    force: bool = False,
) -> tuple[VideoPromptEntry, bool, str]:
    """落盘《视频提示词.md》并刷新清单索引，返回 `(entry, written, skipped_reason)`。

    三态保护与图片提示词同口径：`edited` / `approved` 不覆盖主文件，模板 hash 变了就写
    `.generated.md` 对照副本；`draft` 原子覆盖（幂等，重跑不叠加）。
    """
    chapter_dir, chapter_name = resolve_chapter_dir(root, novel, chapter_title)
    target = chapter_dir / "视频提示词.md"
    relative = f"{CHAPTER_DIR}/{chapter_name}/视频提示词.md"
    entry_id = video_prompt_id(novel, chapter_name)
    current_hash = body_hash(document)

    manifest = load_manifest(root, novel)
    prior = next((item for item in manifest.video_prompts if item.id == entry_id), None)
    skipped_reason = ""

    if prior is not None and prior.status in ("edited", "approved") and not force:
        generated = target.with_name(target.stem + GENERATED_SUFFIX + target.suffix)
        if prior.body_hash != current_hash:
            _atomic_write(generated, document)
        skipped_reason = (
            f"该章视频提示词已处于 {prior.status} 状态，主文件未覆盖"
            + ("；模板对照副本已写入 .generated.md" if prior.body_hash != current_hash else "")
        )
        return prior, False, skipped_reason

    _atomic_write(target, document)
    items = _split_items(document)
    if prior is None:
        prior = VideoPromptEntry(
            id=entry_id,
            novel=novel,
            chapter=chapter_name,
            episode=episode,
            path=relative,
            status="draft",
            body_hash=current_hash,
            updated_at=utc_now(),
            items=items,
        )
        manifest.video_prompts.append(prior)
    else:
        prior.path = relative
        prior.chapter = chapter_name
        prior.episode = episode
        prior.body_hash = current_hash
        prior.updated_at = utc_now()
        prior.items = items
        if force:
            prior.status = "draft"
    save_manifest(root, novel, manifest)
    return prior, True, skipped_reason


def _find_video_entry(root: str | Path | None, video_id: str) -> tuple[str, AssetManifest, VideoPromptEntry]:
    base = resolve_root(root)
    if not base.is_dir():
        raise PromptRejected(f"未找到视频提示词：{video_id}")
    for child in sorted(base.iterdir()):
        if not child.is_dir():
            continue
        try:
            manifest = load_manifest(base, child.name)
        except ValueError:
            continue
        for item in manifest.video_prompts:
            if item.id == video_id:
                return child.name, manifest, item
    raise PromptRejected(f"未找到视频提示词：{video_id}")


def _entry_bodies(document: str) -> dict[str, str]:
    """从正文里取出每个 MOTION/GROUP 的**可复制提示词**正文（逐字，含换行）。

    与 `_split_items` 同源解析，但只返回正文——M9 投产要的是能直接发给 provider
    的字符串，不是索引。两处都用同一个正则，避免"索引说一个 hash、正文却是另一份"。
    """
    bodies: dict[str, str] = {}
    blocks = re.split(r"(?m)^##[ \t\u3000]+(?=(?:MOTION|GROUP)-)", document)
    for block in blocks[1:]:
        head = re.match(r"^((?:MOTION|GROUP)-[A-Z0-9-]+)", block)
        if head is None:
            continue
        item_id = head.group(1)
        rest = block[head.end():]
        copyable = re.search(r"(?m)^###[ \t\u3000]+可复制提示词[ \t\u3000]*$", rest)
        if copyable is None:
            continue
        body = rest[copyable.end():]
        # 遇到下一个二级标题就截断（GROUP 段可能紧跟 MOTION 段）。
        stop = re.search(r"(?m)^##[ \t\u3000]+", body)
        if stop is not None:
            body = body[: stop.start()]
        lines = [line.lstrip(">").strip() for line in body.splitlines() if line.strip()]
        bodies[item_id] = "\n".join(lines).strip()
    return bodies


@dataclass(slots=True)
class LocatedEntry:
    """一个可投产的视频条目：把"它在哪、正文是什么、多长"一次查全。

    M9 的投产入口只需要这一个结构，不必自己拼 manifest 遍历。`doc_dir` 是
    《视频提示词.md》所在目录，视频产物落在它下面的 `视频/`——与 `图片/` 同构，
    保证"提示词正文与它的产物永远同目录"。
    """

    novel: str
    video_id: str = ""
    chapter: str = ""
    entry_id: str = ""
    kind: str = "MOTION"
    title: str = ""
    body: str = ""
    duration: int = 0
    doc_path: Path = Path()
    doc_dir: Path = Path()

    def to_markdown_row(self) -> dict[str, object]:
        return {
            "entry_id": self.entry_id,
            "kind": self.kind,
            "title": self.title,
            "duration": self.duration,
            "chapter": self.chapter,
        }


def locate_entry(
    root: str | Path | None,
    entry_id: str,
    *,
    novel: str = "",
    chapter: str = "",
) -> LocatedEntry | None:
    """按 `MOTION-...` / `GROUP-...` 定位条目：正文逐字读回，不重新生成（M9-FR16）。

    **必须带上 `novel` 与 `chapter`**（P-1）。`MOTION-<EP>-NNN` 是**章内编号**——
    第1章和第2章都有 `GROUP-EP001-01`，不同小说的同号条目也会撞车。只按 entry_id
    全局扫描会返回"第一个命中"，导致在 B 章点投产却拿到 A 章的正文与时长，产物还落到
    A 章目录、甚至命中另一本书的缓存。

    只给 `entry_id` 时仍允许全库扫描（离线脚本/审计的便利路径），但**投产链路一律
    走严格模式**：`novel` + `chapter` 都给齐，命中范围限定到那一份文档。

    找不到返回 None，由调用方决定报什么错（preview 报"未找到"、collect 允许降级）。
    """
    base = resolve_root(root)
    if not base.is_dir():
        return None
    if novel:
        # 指名了小说就只看这一本，不再往下扫别的书。小说名非法/目录不存在即视为未命中，
        # 不把 AssetNotFound 抛给投产链路（它只需要"找不到"这一个语义）。
        try:
            target_dir = novel_dir(base, novel)
        except AssetNotFound:
            return None
        candidates = [target_dir.name] if target_dir.is_dir() else []
    else:
        candidates = [child.name for child in sorted(base.iterdir()) if child.is_dir()]
    for name in candidates:
        try:
            manifest = load_manifest(base, name)
        except ValueError:
            continue
        for entry in manifest.video_prompts:
            if chapter and entry.chapter != chapter:
                continue
            target = next((item for item in entry.items if item.id == entry_id), None)
            if target is None:
                continue
            path = (novel_dir(base, name) / entry.path).resolve()
            if not path.is_file():
                return None
            document = path.read_text(encoding="utf-8")
            return LocatedEntry(
                novel=name,
                video_id=entry.id,
                chapter=entry.chapter,
                entry_id=entry_id,
                kind=target.kind,
                title=_entry_title(document, entry_id),
                body=_entry_bodies(document).get(entry_id, ""),
                duration=int(target.duration or 0),
                doc_path=path,
                doc_dir=path.parent,
            )
    return None


def group_of(root: str | Path | None, entry_id: str, *, chapter: str = "") -> str:
    """查某个 MOTION 归到哪个 GROUP；没有组返回空串。

    S6 允许 MOTION 短于 4s（它可能只是碎片镜），但 S7 的单条下限是 4s。
    这类条目**只能通过它的 GROUP 投产**——报错时要把这条出路说出来，否则用户
    看到"时长需在 4–15 秒"会以为要去改分镜，实际是让他改投 GROUP。
    """
    if not entry_id.startswith("MOTION-"):
        return ""
    base = resolve_root(root)
    if not base.is_dir():
        return ""
    for child in sorted(base.iterdir()):
        if not child.is_dir():
            continue
        try:
            manifest = load_manifest(base, child.name)
        except (ValueError, AssetNotFound):
            continue
        for entry in manifest.video_prompts:
            if chapter and entry.chapter != chapter:
                continue
            for item in entry.items:
                # MOTION 索引自己就带 group_id，不用反查 GROUP 的成员表。
                if item.id == entry_id and item.group_id:
                    return item.group_id
    return ""


def _entry_title(document: str, entry_id: str) -> str:
    """取条目标题（`## MOTION-... · <名称>` 里 `·` 之后的部分）；取不到就用 id。"""
    match = re.search(
        rf"(?m)^##[ \t\u3000]+{re.escape(entry_id)}[ \t\u3000]*·[ \t\u3000]*(.*)$", document
    )
    return match.group(1).strip() if match else entry_id


def entry_duration(root: str | Path | None, entry_id: str) -> int:
    """条目自身时长（整秒）：S6 编译时已按分镜定长，投产默认沿用它。"""
    located = locate_entry(root, entry_id)
    return located.duration if located else 0


def list_video_prompts(root: str | Path | None, novel: str) -> list[VideoPromptEntry]:
    try:
        manifest = load_manifest(root, novel)
    except ValueError:
        return []
    return sorted(manifest.video_prompts, key=lambda item: item.chapter)


def read_video_prompt(root: str | Path | None, video_id: str) -> VideoPromptDetail:
    novel, _, entry = _find_video_entry(root, video_id)
    path = (novel_dir(root, novel) / entry.path).resolve()
    if not path.is_file():
        raise PromptRejected(f"视频提示词文件不存在：{entry.path}")
    generated = path.with_name(path.stem + GENERATED_SUFFIX + path.suffix)
    return VideoPromptDetail(
        **entry.model_dump(),
        body=path.read_text(encoding="utf-8"),
        generated_body=generated.read_text(encoding="utf-8") if generated.exists() else "",
    )


def validate_video_body(text: str) -> str:
    """保存前校验：非空、长度上限、`## MOTION-... · <名称>` 与 `### 可复制提示词` 结构。"""
    body = str(text or "").strip()
    if not body:
        raise PromptRejected("视频提示词正文不能为空")
    if len(body) > 40_000:
        raise PromptRejected("视频提示词正文超过 40000 字符上限")
    if not re.search(r"(?m)^##[ \t\u3000]+MOTION-[A-Z0-9-]+[ \t\u3000]*·[ \t\u3000]*\S", body):
        raise PromptRejected("正文缺少 `## MOTION-... · <名称>` 条目标题")
    if "### 可复制提示词" not in body:
        raise PromptRejected("正文缺少 `### 可复制提示词` 段落")
    return body


def save_video_prompt(root: str | Path | None, video_id: str, text: str) -> VideoPromptDetail:
    """人工编辑：校验结构、原子写回、状态置 edited。"""
    body = validate_video_body(text)
    novel, manifest, entry = _find_video_entry(root, video_id)
    target = (novel_dir(root, novel) / entry.path).resolve()
    _atomic_write(target, body)
    entry.body_hash = body_hash(body)
    entry.status = "edited"
    entry.updated_at = utc_now()
    entry.items = _split_items(body)
    save_manifest(root, novel, manifest)
    return read_video_prompt(root, video_id)


def approve_video_prompt(root: str | Path | None, video_id: str) -> VideoPromptDetail:
    """定稿：只允许 edited → approved（draft 必须先人工保存一次）。"""
    novel, manifest, entry = _find_video_entry(root, video_id)
    if entry.status != "edited":
        raise PromptRejected(f"只有 edited 状态可定稿，当前为 {entry.status}")
    entry.status = "approved"
    entry.updated_at = utc_now()
    save_manifest(root, novel, manifest)
    return read_video_prompt(root, video_id)


# ------------------------------------------------------------------ 编排入口

@dataclass
class CompileOptions:
    novel_title: str = ""
    chapter_title: str = ""
    episode: str = "EP001"
    language: str = "zh"
    max_group_seconds: int = MAX_SECONDS
    use_llm: bool = True
    write: bool = True


@dataclass
class CompileResult:
    motions: list[MotionPrompt] = field(default_factory=list)
    groups: list[GroupPrompt] = field(default_factory=list)
    document: str = ""
    gate_issues: list[GateIssue] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    entry: VideoPromptEntry | None = None
    written: bool = False
    skipped_reason: str = ""
    mock: bool = False
    llm_calls: int = 0
    latency_ms: int = 0
    stages: list[dict] = field(default_factory=list)


def _flatten_shots(groups: Sequence[StoryboardGroup]) -> list[tuple[Shot, StoryboardGroup]]:
    flat: list[tuple[Shot, StoryboardGroup]] = []
    for group in groups:
        for shot in group.shots:
            flat.append((shot, group))
    return flat


def _sources_for(assets: Assets, storyboards: Sequence[StoryboardGroup]) -> list[str]:
    """台词守真的上游底本：《视觉设定》+《分镜》的全文（剧本原文不在本层，见 docstring）。"""
    payload = assets.model_dump_json()
    boards = json.dumps([g.model_dump() for g in storyboards], ensure_ascii=False)
    return [payload, boards]


def compile_video_prompts(
    storyboards: Sequence[StoryboardGroup],
    assets: Assets | None = None,
    *,
    options: CompileOptions | None = None,
    first_frames: Mapping[str, str] | None = None,
    last_frames: Mapping[str, str] | None = None,
    manifest: AssetManifest | None = None,
) -> CompileResult:
    """把分镜编译成视频提示词。**不落盘**，纯计算 + 至多 1 次 LLM 调用。

    `first_frames` / `last_frames`：`SHOT-...`（或 `G01:1`）→ 已落盘图片 id；空表示首帧未出。
    """
    opts = options or CompileOptions()
    assets = assets or Assets()
    result = CompileResult()
    started = time.time()
    flat = _flatten_shots(storyboards)
    if not flat:
        raise VideoPromptError("分镜为空，没有可编译的镜头")

    plans: list[_ShotPlan] = []
    missing_first = 0
    for index, (shot, group) in enumerate(flat, start=1):
        if whole_seconds(shot.duration) > opts.max_group_seconds:
            raise UnsupportedShotError(
                f"第 {index} 镜 {shot.duration}s 超过模型单条上限 {opts.max_group_seconds}s；"
                "请回 S4 拆镜后再编译（不允许生成超长组）"
            )
        motion_id = motion_id_for(opts.episode, index)
        key = f"{group.group_id}:{shot.shot_no}"
        first = (first_frames or {}).get(key) or (first_frames or {}).get(shot_id_for(opts.episode, index), "")
        last = (last_frames or {}).get(key) or (last_frames or {}).get(shot_id_for(opts.episode, index), "")
        refs, issues, mode = plan_refs(
            shot,
            assets,
            manifest=manifest,
            location=group.location,
            first_frame=first,
            last_frame=last,
        )
        # `first_frame_missing` 每镜都会报一次，23 镜就是 23 条同样的告警（P-5）。
        # 单独计数，循环结束后合并成一条"本章 N 镜无首帧"。
        if any(issue.code == "first_frame_missing" for issue in issues):
            missing_first += 1
            issues = [issue for issue in issues if issue.code != "first_frame_missing"]
        result.gate_issues.extend(issues)
        opening = _opening_for(shot, group, assets)
        ending = _ending_for(shot)
        plans.append(
            _ShotPlan(
                motion_id=motion_id,
                shot=shot,
                group=group,
                mode=mode,
                refs=refs,
                opening=opening,
                ending=ending,
            )
        )

    # ---- 至多 1 次 LLM：补动作/运镜。失败或 mock 走确定性兜底，不返半成品
    drafted: dict[str, dict] = {}
    if opts.use_llm and not _mock_mode():
        collector = chains.UsageCollector()
        try:
            section = build_skill_section(("media",), ["short-drama-video-prompts"])
            result.stages.append({"stage": "skills", "loaded": list(section.loaded),
                                  "skipped": list(section.skipped), "chars": section.chars})
            drafted = _call_llm(
                plans, language=opts.language, collector=collector, skill_text=section.text
            )
            result.llm_calls = 1
            result.stages.append(
                {"stage": "video_prompts", "ms": 0, "motions": len(plans),
                 "usage": collector.as_dict()}
            )
        except Exception as exc:  # noqa: BLE001 - LLM 跑偏不该让整份产物消失
            result.warnings.append(f"LLM 编译失败，改用确定性兜底：{type(exc).__name__}: {exc}")
            drafted = {}
    else:
        result.mock = True
        result.stages.append({"stage": "video_prompts", "mock": True, "motions": len(plans)})

    sources = _sources_for(assets, storyboards)
    for plan in plans:
        draft = drafted.get(plan.motion_id) or {}
        prompt_text = draft.get("prompt") or fallback_prompt(
            plan.shot,
            mode=plan.mode,
            opening=plan.opening,
            ending=plan.ending,
        )
        action_text = draft.get("action") or (plan.shot.content or "").strip()
        opening_text = draft.get("opening") or plan.opening
        ending_text = draft.get("ending") or plan.ending

        # FR5 / VID-25：引文必须逐字出自上游，编造即判废
        invented = invented_speech(prompt_text, sources)
        if invented:
            result.gate_issues.append(
                GateIssue(
                    code="dialogue_invented",
                    detail=f"{plan.motion_id} 正文引文在上游找不到：{'；'.join(invented)[:80]}",
                )
            )
        # FR7 / VID-22：正文不许夹内部编号、路径、规则号
        impure = scan_purity(prompt_text)
        if impure:
            result.gate_issues.append(
                GateIssue(
                    code="prompt_impure",
                    detail=f"{plan.motion_id} 正文不纯净：{'；'.join(impure)}",
                )
            )
        if plan.mode == "文生视频" and not opening_text.strip():
            result.gate_issues.append(
                GateIssue(code="opening_missing", detail=f"{plan.motion_id} 文生视频缺少开场画面")
            )
        start_frame = next((r for r in plan.refs if r.purpose == "起始帧"), None)
        result.motions.append(
            MotionPrompt(
                motion_id=plan.motion_id,
                title=_motion_title(plan.shot, flat),
                shot_ref=shot_id_for(opts.episode, len(result.motions) + 1),
                duration=whole_seconds(plan.shot.duration),
                generate_mode=plan.mode,  # type: ignore[arg-type]
                refs=plan.refs,
                opening=opening_text,
                start_frame=start_frame.to_markdown() if start_frame else "无",
                action=action_text,
                ending=ending_text,
                prompt=prompt_text,
                # 台词逐字取自分镜，**永远不取 LLM 的输出**
                dialogue=plan.shot.dialogue,
            )
        )

    # FR2 / FR4：时长自洽 + 归组
    for motion, plan in zip(result.motions, plans, strict=True):
        expected = whole_seconds(plan.shot.duration)
        if motion.duration != expected:
            result.gate_issues.append(
                GateIssue(code="motion_duration", detail=(
                    f"{motion.motion_id} 时长 {motion.duration}s ≠ 分镜 {expected}s"
                ))
            )
    if missing_first:
        result.gate_issues.append(
            GateIssue(
                code="first_frame_missing",
                detail=(
                    f"本章 {missing_first} 镜没有首帧图，只能挂资产设定图；"
                    "投产前建议先出本镜首帧"
                ),
            )
        )
    # FR4 / VID-13：沿用 S4 分镜组边界（G01/G02…），不再按场景名贪心重排。
    # 分镜组已在 S4 按剧情节点切好且时长 ≈15s；重排会把章末碎片镜丢成 motion_fragment。
    entries = [(motion, plan.group.group_id) for motion, plan in zip(result.motions, plans, strict=True)]
    result.groups, group_issues = plan_groups_by_boundary(
        entries, episode=opts.episode, max_seconds=opts.max_group_seconds
    )
    result.gate_issues.extend(group_issues)
    result.gate_issues.extend(
        check_coverage(
            result.motions,
            result.groups,
            shots=[shot for shot, _ in flat],
            max_seconds=opts.max_group_seconds,
        )
    )
    result.document = build_document(
        chapter_title=opts.chapter_title or "未命名章节",
        motions=result.motions,
        groups=result.groups,
    )
    result.latency_ms = int((time.time() - started) * 1000)
    return result


def _motion_title(shot: Shot, flat: Sequence[tuple[Shot, StoryboardGroup]]) -> str:
    """标题取分镜镜头的目的+景别，读起来能定位到是哪一镜。"""
    function = (shot.function or "").strip() or "镜头"
    size = (shot.shot_size or "").strip()
    return f"{function} · {size}" if size else function


def _mock_mode() -> bool:
    from ..core.config import settings

    return bool(settings.mock or not settings.api_key)


def blocking_issues(issues: Sequence[GateIssue]) -> list[GateIssue]:
    """哪些机检项必须阻断落盘：台词被改写、正文不纯、覆盖不全、组不自洽。"""
    blocking_codes = {
        "dialogue_invented",
        "prompt_impure",
        "opening_missing",
        "motion_coverage",
        "motion_duplicate",
        "motion_duration",
        "group_sum",
        "group_overlong",
        "group_overlap",
        "group_member_duplicate",
        "group_member_unknown",
        "motion_fragment",
    }
    return [issue for issue in issues if issue.code in blocking_codes]


def generate(
    storyboards: Sequence[StoryboardGroup],
    assets: Assets | None = None,
    *,
    options: CompileOptions | None = None,
    first_frames: Mapping[str, str] | None = None,
    last_frames: Mapping[str, str] | None = None,
    root: str | Path | None = None,
) -> VideoPromptResponse:
    """M8 唯一入口：编译 + 机检 + （可选）落盘。

    落盘口径：机检阻断项非空即**整份不落盘**（`VID-15` 要求不重不漏，缺镜的文档比没有更糟），
    把阻断项原样回告，让调用方回去改分镜或改提示词。
    """
    opts = options or CompileOptions()
    manifest = None
    if opts.novel_title:
        try:
            manifest = load_manifest(root, opts.novel_title)
        except ValueError:
            manifest = None
    result = compile_video_prompts(
        storyboards,
        assets,
        options=opts,
        first_frames=first_frames,
        last_frames=last_frames,
        manifest=manifest,
    )
    blockers = blocking_issues(result.gate_issues)
    written = False
    skipped = ""
    path = ""
    video_id = ""
    if blockers:
        skipped = "机检未通过，整份未落盘：" + "；".join(
            f"{issue.code}({issue.group_id or '-'})" for issue in blockers[:6]
        )
        logger.bind(event="video_prompts_rejected", novel=opts.novel_title,
                    chapter=opts.chapter_title, blockers=len(blockers)).warning(
            "video prompts rejected by gate"
        )
    elif opts.write and opts.novel_title and opts.chapter_title:
        entry, written, skipped = save_video_prompts(
            root,
            novel=opts.novel_title,
            chapter_title=opts.chapter_title,
            document=result.document,
            episode=opts.episode,
        )
        path = entry.path
        video_id = entry.id
        result.entry = entry
    elif opts.write:
        skipped = "缺少 novel_title 或 chapter_title，未落盘"

    return VideoPromptResponse(
        novel_title=opts.novel_title,
        chapter_title=opts.chapter_title,
        episode=opts.episode,
        motions=result.motions,
        groups=result.groups,
        document=result.document,
        video_id=video_id,
        path=path,
        written=written,
        skipped_reason=skipped,
        mock=result.mock,
        llm_calls=result.llm_calls,
        prompt_version=PROMPT_VERSION,
        latency_ms=result.latency_ms,
        stages=result.stages,
        gate_issues=result.gate_issues,
        warnings=result.warnings,
        total_duration=sum(motion.duration for motion in result.motions),
    )
