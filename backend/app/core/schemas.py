"""数据契约：五类文生文产出。

对应 AGENTS.md 与技能包的口径：
- 角色 / 角色道具 / 场景  → S2 视觉设定（`剧集/<EP>/视觉设定.md` 的人物 / 地点 / 道具条目；
  技能里还有第四类「造型」，本项目把它挂在角色条目下输出，不另立一块）
- 站位 / 分镜组表          → S4 分镜（`分镜.md` 的 `SHOT-...` 逐镜条目）；站位写进每镜
  起点/终点，这里按组聚合出来单看，不重新生成

五类在**展示**上是五块，在**生成**上是两段：站位由分镜的 `blocking` 聚合（`build_blockings`），
跟分镜同一次调用产出；单独生成会写两遍且互相矛盾（见 llm.py 的分段说明）。
"""

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

# ---------------------------------------------------------------- 资产三类（S2）

class Character(BaseModel):
    name: str = Field(description="角色名，与原文一致")
    appearance: str = Field(description="外貌与服饰")
    stable_features: str = Field(
        description="跨场不变的「外观特征」（疤痕/痣/配饰/身形），跨分镜保持一致用"
    )
    state: str = Field(
        default="",
        description="「本集状态」：只写外观/造型的阶段性变化（换装、伤污、淋湿、持物、年龄跨度）"
        "+ 原因 + 起止场次；不是剧情摘要（「随后走到窗边」这类行程属动作，不写在这里）。"
        "与 stable_features 严格分开，无变化留空。技能里单立的「造型」条目也并入这里",
    )
    voice: str = Field(
        default="", description="声线依据：音域质地、语速、语气；无台词角色留空"
    )
    prompt: str = Field(
        default="",
        description="资产描述：把 appearance/stable_features/state 整合成一段可读的外观陈述，"
        "供下游写图片提示词时引用。不含版式（三视图/并排/姓名标签）、画幅、景别、机位"
        "——那些属图片提示词阶段（S3）",
    )


class Prop(BaseModel):
    name: str = Field(description="道具名")
    owner: str = Field(
        default="", description="归属角色名；环境陈设类道具留空（这是「角色道具」的判据）"
    )
    appearance: str = Field(description="外观")
    state_changes: str = Field(default="", description="状态变化，无则空")
    prompt: str = Field(
        default="",
        description="资产描述：轮廓尺寸、材质肌理、关键结构与字迹处理；不含版式、画幅、参考图说明",
    )


class Scene(BaseModel):
    name: str = Field(description="场景名")
    time: str = Field(description="时间")
    light: str = Field(description="光线（写具体光源，不写「光线昏暗」这类空话）")
    atmosphere: str = Field(description="氛围")
    prompt: str = Field(
        default="",
        description="资产描述：空间布局、固定陈设相对位置、材质与主光方位；不含版式、画幅、机位、参考图说明",
    )


class Assets(BaseModel):
    """第一段的中间结构：三类资产。第二段拿它的序列化结果当输入，
    保证分镜里出现的角色名、道具名、场景名与资产表一字不差。"""

    characters: list[Character] = Field(default_factory=list)
    props: list[Prop] = Field(default_factory=list)
    scenes: list[Scene] = Field(default_factory=list)


# ------------------------------------------------- 站位 + 分镜组表（S4/S5）
class Shot(BaseModel):
    """一个镜头。字段对应 `分镜.md` 里 `SHOT-...` 条目的「时长 / 景别·机位 / 运镜 /
    目的 / 起点·动作·终点 / 声音」，站位不是独立字段而是写进起点与终点。"""

    shot_no: int = Field(ge=1, description="组内镜号，从 1 起连续")
    # 字段级只挡「物理不可能」；1.2s 可拍下限这类规则交给机检报，不要让它变 500
    duration: float = Field(ge=0.1, le=120, description="本镜时长（秒），由声音与动作时间线推算")
    shot_size: str = Field(description="景别：远景/全景/中景/近景/特写")
    angle: str = Field(description="角度：平视/俯拍/仰拍/过肩/主观视角")
    camera: str = Field(description="运镜；固定机位也必须写「机位固定」")
    function: str = Field(description="目的：交代环境/推进/反应/转折/收尾")
    content: str = Field(description="起点→动作→终点，写能拍出来的动作与微表情")
    dialogue: str = Field(default="", description="台词，逐字取自原文；无则空")
    blocking: str = Field(
        description="站位：谁｜画面位置｜朝向｜机位在轴线哪一侧"
    )


class StoryboardGroup(BaseModel):
    """一个投产分组（合生分组 `GROUP-...`）：相邻镜打包成一个任务，4–15 秒。

    组只是投产视图，不改变每镜独立可核查；一章通常切多个组，不是一组。
    """

    group_id: str = Field(description="组号，G01 起")
    # 同上：15s 上限由机检判，这里只挡明显不可能的值，避免模型跑偏就整单 500
    duration: float = Field(ge=0.5, le=120, description="组时长（秒），应等于各镜时长之和")
    location: str = Field(description="所在场景名，必须是已登记的场景之一")
    summary: str = Field(default="", description="本组剧情节点一句话")
    shots: list[Shot] = Field(description="组成员镜，按分镜顺序紧邻")

    @property
    def shots_total(self) -> float:
        """各镜时长之和。组时长该不该等于它，由 check_storyboards 判，不在模型里抛错——
        抛错会让整次请求 500，而首版的门禁口径是「提示不阻断」。"""
        return round(sum(s.duration for s in self.shots), 2)


class Blocking(BaseModel):
    """站位预演（S5）：从分镜表的站位列抽出来单独看，方便查走位与轴线。

    不重新生成，只是把 shots[].blocking 按组聚合，保证两者永远一致。
    """

    group_id: str
    location: str = ""
    text: str = Field(description="该组站位：第一镜写全，后续只写变化；跨组须接得上")


# ---------------------------------------------------------------- 五类聚合

class ScriptPackage(BaseModel):
    characters: list[Character] = Field(default_factory=list)
    props: list[Prop] = Field(default_factory=list)
    scenes: list[Scene] = Field(default_factory=list)
    blockings: list[Blocking] = Field(default_factory=list)
    storyboards: list[StoryboardGroup] = Field(default_factory=list)


# ---------------------------------------------------------------- 机检（代码判，不上 LLM）

class GateIssue(BaseModel):
    """一条机检告警。首版只提示不阻断，S5 正式门禁再改为阻断。"""

    code: str = Field(description="规则码，如 shot_sum / shot_too_short")
    group_id: str = ""
    detail: str


def check_storyboards(groups: list[StoryboardGroup]) -> list[GateIssue]:
    """分镜的算术与可拍性门禁（代码判，不上 LLM）。

    规则只留「能算准的」：各镜之和 = 组时长、组落在 4–15 秒（模型单条上限）、
    单镜 1.2 秒可拍下限。镜数不设上下限——`SHT-03` 要求按表演节奏与信息量决定
    合并或拆镜，硬套 4–8 镜只会逼模型注水或砍戏。
    """
    issues: list[GateIssue] = []
    for g in groups:
        if not g.shots:
            issues.append(
                GateIssue(code="empty_group", group_id=g.group_id, detail="组内没有任何镜头")
            )
            continue
        total = g.shots_total
        if abs(total - g.duration) > 0.5:
            issues.append(
                GateIssue(
                    code="shot_sum",
                    group_id=g.group_id,
                    detail=f"各镜之和 {total}s ≠ 组时长 {g.duration}s",
                )
            )
        if total < 4:
            issues.append(
                GateIssue(
                    code="group_fragment",
                    group_id=g.group_id,
                    detail=f"组时长 {total}s < 4s，低于模型单条下限，应并入相邻组",
                )
            )
        if total > 15:
            issues.append(
                GateIssue(
                    code="group_overlong",
                    group_id=g.group_id,
                    detail=f"组时长 {total}s > 15s，超模型单条上限，应拆组",
                )
            )
        for s in g.shots:
            if s.duration < 1.2:
                issues.append(
                    GateIssue(
                        code="shot_too_short",
                        group_id=g.group_id,
                        detail=f"第 {s.shot_no} 镜 {s.duration}s < 1.2s，低于可拍下限",
                    )
                )
            elif s.duration > 15:
                issues.append(
                    GateIssue(
                        code="shot_overlong",
                        group_id=g.group_id,
                        detail=f"第 {s.shot_no} 镜 {s.duration}s > 15s",
                    )
                )
    return issues


def build_blockings(groups: list[StoryboardGroup]) -> list[Blocking]:
    """把分镜表的站位列抽成独立的「角色站位」一栏，不重新生成。"""
    out: list[Blocking] = []
    for g in groups:
        if not g.shots:
            continue
        lines = [f"{s.shot_no}. {s.blocking}" for s in g.shots if s.blocking.strip()]
        out.append(
            Blocking(group_id=g.group_id, location=g.location, text="\n".join(lines))
        )
    return out


# ---------------------------------------------------------------- 请求 / 响应

class ExtractAssetsRequest(BaseModel):
    """主接口的请求体。用户只需要填 chapter，其余全是可选。"""

    # 章节原文只做长度校验，绝不截断/改写（全程对账基准）
    chapter: str = Field(min_length=10, max_length=20_000, description="章节原文，逐字不改")

    # 「额外用户提示词」：默认全空 = 按 skill 与内置口径走，用户不用管
    character_hint: str = Field(default="", max_length=2_000, description="角色类补充要求")
    prop_hint: str = Field(default="", max_length=2_000, description="道具类补充要求")
    scene_hint: str = Field(default="", max_length=2_000, description="场景类补充要求")

    # auto=两段（资产→站位+分镜）；assets_only=只盘资产；per_type=三类资产并发（对照实验）；
    # visual_only=跳过盘资产，直接用请求里带回来的 assets 只重跑分镜（长章按场分片用）
    mode: Literal["auto", "assets_only", "per_type", "visual_only"] = Field(
        default="auto",
        description="auto 出全五类（2 次调用）；assets_only 只出三类资产（1 次）；"
        "per_type 三类并发（3 次）；visual_only 只重跑分镜（1 次，需带 assets）",
    )

    # visual_only 专用：把上一次 /generate 返回的三类资产原样带回来，保证分镜引用的名字不变
    assets: Assets | None = Field(
        default=None, description="已定稿的三类资产；仅 mode=visual_only 时需要、也只用它"
    )

    # 长章按场分片：只拆点名场次，组号仍从 G01 起。空=整章
    scene_filter: list[str] = Field(
        default_factory=list, max_length=20, description="只拆这些场景（逐字取资产表里的场景名）；空=整章"
    )

    # 合生分组：一章常常不止一组，用上限控制输出体量，超出只出前 N 组并标记 truncated
    target_duration: float = Field(
        default=15.0, ge=4, le=15, description="单组目标时长（秒），模型单条上限 4–15"
    )
    max_groups: int = Field(
        default=6, ge=1, le=20, description="本次最多产出几组；超出部分标记 truncated"
    )

    # 技能：留空=按「显式声明的类别」自动装载；显式点名则只装这些（名字不存在返回 400）
    skills: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="要装载的技能名，留空=按声明类别自动匹配（未声明类别的不自动装）",
    )

    @model_validator(mode="after")
    def _check_visual_only(self):
        """visual_only 没有资产表就无从保证名字一致，属请求错误，在边界上就挡掉。"""
        if self.mode == "visual_only" and self.assets is None:
            raise ValueError("mode=visual_only 必须同时提供 assets（上一次 /generate 返回的三类资产）")
        return self


class SkillInfo(BaseModel):
    """技能菜单条目：只有元数据，不含正文。"""

    name: str
    description: str
    # 显式声明的类别；空/未声明时为 ["manual"]，只按名字手动选择
    categories: list[str]
    version: str = ""
    license: str = ""
    display_name: str = ""
    body_chars: int = 0
    # 正文引用到的本地参考文件（装载时会内联展开）
    refs: list[str] = Field(default_factory=list)
    # 非致命提示，如 name 与目录名不一致
    notes: list[str] = Field(default_factory=list)


class ExtractAssetsResponse(BaseModel):
    run_id: str
    model: str
    mock: bool

    # 五类产出：资产三类 + 站位 + 分镜组表
    characters: list[Character] = Field(default_factory=list)
    props: list[Prop] = Field(default_factory=list)
    scenes: list[Scene] = Field(default_factory=list)
    blockings: list[Blocking] = Field(default_factory=list)
    storyboards: list[StoryboardGroup] = Field(default_factory=list)

    latency_ms: int
    # 可观测元数据：提示词版本 / 模式 / 实际调用次数 / 用到的补充要求 / 注入告警
    prompt_version: str
    mode: str
    llm_calls: int
    hints_used: list[str]
    injection_warning: bool
    # 本次真正装进系统提示词的技能，以及因篇幅预算被跳过的技能
    skills_loaded: list[str]
    skills_skipped: list[str]
    # references 内联展开情况（第三层渐进披露的降级实现）
    skills_refs_expanded: int = 0
    skills_refs_skipped: int = 0

    # 分段执行情况：每段耗时与产出条数，出问题时能定位是哪一段
    stages: list[dict] = Field(default_factory=list)
    # 机检结果（S4 硬规则的代码版），首版只提示不阻断
    gate_issues: list[GateIssue] = Field(default_factory=list)
    # 组数控制：模型预估本章需要多少组，本次实际出了多少，是否被上限截断
    total_groups_estimated: int = 0
    truncated: bool = False


class SkillCatalogResponse(BaseModel):
    skills: list[SkillInfo]
    errors: list[str] = Field(
        default_factory=list, description="格式不合法、已跳过的技能文件（不影响服务）"
    )


# ---------------------------------------------------------------- 小说名 + 多章输入（LangGraph 编排）

class ChapterInput(BaseModel):
    """一章的结构化输入：标题与正文分开。

    `title` 只是**名字**（「雨夜来客」），序号由服务端按位置补成「第二章：雨夜来客」；
    已含「第X章」或惯用节名（序章/楔子/终章）的原样保留。规范化只动标题这个元数据，
    **绝不碰正文**——正文的逐字保真是项目红线。

    `content` 的空白校验必须显式做：`Field(min_length=1)` 放得过 `"   "`，
    那样的空章会一路进模型、烧掉一次调用。
    """

    title: str = Field(default="", max_length=120, description="章节标题，可只写名字如「雨夜来客」")
    content: str = Field(min_length=1, max_length=20_000, description="章节正文，逐字不改")

    @model_validator(mode="after")
    def _body_not_blank(self) -> "ChapterInput":
        if not self.content.strip():
            raise ValueError("章节正文不能是空白")
        return self


class NovelPipelineRequest(BaseModel):
    """小说名 + 章节输入。`chapters` 与 `content` 二选一，`chapters` 优先。

    `content` 是旧路径（标题与正文同框，由行首「第X章」确定性切分），保留给既有
    调用方与回归测试；新前端走 `chapters`，标题单独一个字段，用户不用手打「第一章：」。
    """

    novel_title: str = Field(min_length=1, max_length=200, description="小说名，逐字保留供资产归档")
    chapters: list[ChapterInput] = Field(
        default_factory=list, max_length=20, description="结构化章节；非空时忽略 content"
    )
    content: str = Field(
        default="",
        max_length=200_000,
        description="旧路径：若干章的「标题行 + 正文」，标题独占一行、从「第X章」开头",
    )

    character_hint: str = Field(default="", max_length=2_000, description="角色类补充要求")
    prop_hint: str = Field(default="", max_length=2_000, description="道具类补充要求")
    scene_hint: str = Field(default="", max_length=2_000, description="场景类补充要求")

    # visual_only 依赖外部已定稿资产表，多章逐章生成时语义不成立，这里不放开
    mode: Literal["auto", "assets_only", "per_type"] = Field(
        default="auto", description="auto 出全五类；assets_only 只出资产；per_type 三类并发"
    )

    target_duration: float = Field(default=15.0, ge=4, le=15, description="单组目标时长（秒）")
    max_groups: int = Field(default=6, ge=1, le=20, description="每章最多产出几组")
    skills: list[str] = Field(default_factory=list, max_length=20, description="点名装载的技能")
    scene_filter: list[str] = Field(default_factory=list, max_length=20, description="只拆这些场景")

    @model_validator(mode="after")
    def _need_some_input(self) -> "NovelPipelineRequest":
        if not self.chapters and not self.content.strip():
            raise ValueError("chapters 与 content 不能都为空：请提供结构化章节或带标题行的正文")
        return self


class ChapterOutput(BaseModel):
    """一章的产出：五类内容 + 该章独立的成本/机检元数据。"""

    index: int
    title: str
    text_chars: int
    characters: list[Character] = Field(default_factory=list)
    props: list[Prop] = Field(default_factory=list)
    scenes: list[Scene] = Field(default_factory=list)
    blockings: list[Blocking] = Field(default_factory=list)
    storyboards: list[StoryboardGroup] = Field(default_factory=list)
    latency_ms: int
    prompt_version: str
    mode: str
    llm_calls: int
    # agent 编排自己发起的模型调用次数（选工具 / 收尾），与 llm_calls（生成）分开计，
    # 两者相加才是这一章的真实模型调用成本
    agent_calls: int = 0
    hints_used: list[str] = Field(default_factory=list)
    injection_warning: bool = False
    skills_loaded: list[str] = Field(default_factory=list)
    skills_skipped: list[str] = Field(default_factory=list)
    skills_refs_expanded: int = 0
    skills_refs_skipped: int = 0
    stages: list[dict] = Field(default_factory=list)
    gate_issues: list[GateIssue] = Field(default_factory=list)
    total_groups_estimated: int = 0
    truncated: bool = False


# ---------------------------------------------------------------- 资产库清单与两态

# 只有两态：`draft`（模板生成，重跑可覆盖）/ `edited`（人动过，重跑不覆盖）。
# 「定稿」已取消——它原先的独立作用只有「归档时不覆盖」，而 `edited` 做的是同一件事，
# 两个状态在保护逻辑里完全等价。用户要看的「完成度」由事实推导（已出图 / 已出完片），
# 不靠人手工声明，见 `app/api/assets.py` 的 `production` 字段。
PromptStatus = Literal["draft", "edited"]


class PromptEntry(BaseModel):
    """清单里的一条提示词索引：定位信息与状态，正文只在 md 文件里。"""

    id: str = Field(description="稳定 id：img-<category>-<hash8>，用于 API 寻址")
    img_id: str = Field(description="展示标签：IMG-CHAR-001 等，按渲染顺序编号")
    category: str = Field(description="character / scene / prop")
    asset_name: str = Field(description="资产名，跨章合并后的唯一名")
    path: str = Field(description="相对小说目录的提示词文件路径")
    status: PromptStatus = Field(default="draft", description="draft / edited")
    body_hash: str = Field(default="", description="正文 sha256，判断模板版本是否变化")
    updated_at: str = Field(default="", description="最近更新时间（UTC ISO）")
    has_image: bool = Field(
        default=False,
        description=(
            "是否已出过设定图（`manifest.images[]` 里有该条目的记录）。"
            "这是**事实**不是人工声明：取代原来的「定稿」，列表用它决定行是否标绿。"
        ),
    )

    @field_validator("status", mode="before")
    @classmethod
    def _migrate_legacy_approved(cls, value: object) -> object:
        """存量兼容：老清单里的 `approved` 一律读成 `edited`。

        定稿状态已取消，但磁盘上的 `_manifest.json` 可能还留着 `approved`。
        不迁移会让 Pydantic 校验直接抛错，整个清单读不出来——资产库整本书消失，
        比状态不准严重得多。`approved` 与 `edited` 在归档保护里本就等价
        （都走「不覆盖主文件」分支），读成 `edited` 不丢任何语义。
        """
        if value == "approved":
            return "edited"
        return value


class PromptDetail(PromptEntry):
    """单条提示词全文：正文 + 可选的模板对照副本。"""

    body: str = Field(default="", description="当前正文，从 md 文件读出")
    generated_body: str = Field(
        default="", description="`.generated.md` 模板对照版本；空串表示没有对照"
    )


class MediaImageRecord(BaseModel):
    """一张已落盘的设定图。清单里只存索引，完整技术档案在同目录 `-vN.json`。"""

    id: str = Field(description="稳定 id：mi-<hash10>，由 prompt_id + 版本派生，API 按它寻址")
    prompt_id: str = Field(description="所属提示词条目 id")
    novel: str = Field(description="小说目录名")
    category: str = Field(default="", description="character / scene / prop")
    asset_name: str = Field(default="", description="条目名，如「唐欣妍」")
    img_id: str = Field(default="", description="展示标签，如 IMG-CHAR-001")
    version: int = Field(default=1, ge=1, description="该条目的第几版；只增不减、不复用")
    path: str = Field(description="相对小说目录的图片路径，如 角色/唐欣妍/图片/唐欣妍-v1.png")
    sidecar: str = Field(default="", description="相对小说目录的技术档案路径")
    mime: str = Field(default="image/png")
    bytes: int = Field(default=0)
    sha256: str = Field(default="")
    width: int | None = None
    height: int | None = None
    provider: str = Field(default="", description="产出厂商名，如 fixture")
    model: str = Field(default="")
    size: str = Field(default="")
    ratio: str = Field(default="")
    seed: int | None = None
    fingerprint: str = Field(default="", description="生成时指纹；提示词一改就不再匹配")
    job_id: str = Field(default="")
    selected: bool = Field(default=False, description="是否为该条目的当前选用版本")
    created_at: str = Field(default="")


class MediaVideoRecord(BaseModel):
    """一条已落盘的视频。清单里只存索引，完整技术档案在同目录 `-vN.json`。

    与 `MediaImageRecord` 的差别只有视频特有的三样：`duration`（秒，整数）、
    `entry_id`（MOTION/GROUP）、`first_frame`/`last_frame`（参考槽位）。
    """

    id: str = Field(description="稳定 id：mv-<hash10>，由 entry_id + 版本派生")
    entry_id: str = Field(description="MOTION-... 或 GROUP-...；一条任务 = 一个条目")
    chapter: str = Field(default="", description="所属章节；章内编号跨章重号，定位必须靠它")
    kind: Literal["MOTION", "GROUP"] = Field(default="MOTION")
    prompt_id: str = Field(description="所属提示词条目 id（视频挂在条目目录的 视频/ 下）")
    novel: str = Field(description="小说目录名")
    category: str = Field(default="", description="character / scene / prop")
    asset_name: str = Field(default="", description="条目名")
    version: int = Field(default=1, ge=1, description="该条目的第几版；只增不减、不复用")
    path: str = Field(description="相对小说目录的视频路径，如 角色/唐欣妍/视频/唐欣妍-v1.mp4")
    sidecar: str = Field(default="", description="相对小说目录的技术档案路径")
    mime: str = Field(default="video/mp4")
    bytes: int = Field(default=0)
    sha256: str = Field(default="")
    duration: int = Field(default=0, ge=0, description="视频时长（整秒）；按秒计费的依据")
    width: int | None = None
    height: int | None = None
    provider: str = Field(default="", description="产出厂商名，如 fixture")
    model: str = Field(default="")
    ratio: str = Field(default="")
    seed: int | None = None
    first_frame: str = Field(default="", description="起始帧槽位/图片 id；空表示无")
    last_frame: str = Field(default="", description="结束帧槽位/图片 id；空表示无")
    fingerprint: str = Field(default="", description="生成时指纹；提示词一改就不再匹配")
    job_id: str = Field(default="")
    provider_job_id: str = Field(default="", description="远端任务号，collect 靠它找回")
    selected: bool = Field(default=False, description="是否为该条目的当前选用版本")
    created_at: str = Field(default="")


class MediaVideoJob(BaseModel):
    """一条视频投产任务的持久记录（M9-FR2）。

    与图片 `MediaJob` 共用 `BaseMediaJob` 的闸门字段（见 `media/jobs.py`），
    这里只声明视频特有的业务字段。正文不进任务文件，只存 hash 与指纹。
    """

    job_id: str = Field(description="稳定 id：mv-<sha1(novel:chapter:entry_id)[:10]>")
    novel: str
    entry_id: str = Field(description="MOTION-... 或 GROUP-...；一条任务 = 一个条目")
    chapter: str = Field(default="", description="所属章节；章内编号跨章重号，定位必须靠它")
    kind: Literal["MOTION", "GROUP"] = Field(default="MOTION")
    prompt_id: str = Field(default="", description="所属提示词条目 id，决定落盘目录")
    title: str = Field(default="")
    prompt_hash: str = Field(default="", description="提示词正文 sha256；正文本身不进任务文件")
    fingerprint: str = Field(default="", description="正文+provider+model+时长+画幅+seed+参考素材")
    provider: str = ""
    model: str = ""
    duration: int = Field(default=0, ge=0, description="视频时长（整秒）；M9-FR9 禁浮点")
    ratio: str = Field(default="")
    seed: int | None = None
    refs: list[dict[str, Any]] = Field(
        default_factory=list, description="参考素材（首帧/尾帧/参考图/参考音频）及其 sha256"
    )
    first_frame_id: str = Field(default="", description="起始帧图片 id（mi-...）；空表示无")
    last_frame_id: str = Field(default="", description="结束帧图片 id；挂尾帧必同时挂首帧")
    motion_id: str = Field(default="", description="单拍时的 MOTION-...")
    group_id: str = Field(default="", description="合生时的 GROUP-...")
    state: Literal[
        "planned", "confirmed", "submitted", "polling", "done", "failed", "collected"
    ] = "planned"
    provider_job_id: str | None = Field(default=None, description="远端任务号，断线后靠它 collect")
    output_dir: str = ""
    videos: list[dict[str, Any]] = Field(default_factory=list, description="产物索引（同清单口径）")
    progress: int = Field(default=0, ge=0, le=100, description="轮询进度 0–100")
    remote_state: str = Field(default="", description="远端自报状态，仅用于展示与排查")
    cost: float = Field(default=0.0, ge=0, description="本次实际成本（按秒计费时为秒数×单价）")
    latency_ms: int = Field(default=0, ge=0)
    error: dict[str, Any] | None = None
    attempts: int = 0
    created_at: str = ""
    updated_at: str = ""

    @property
    def confirmation(self) -> str:
        return f"CONFIRM {self.job_id} {self.fingerprint[:12]}"

    @property
    def submitted(self) -> bool:
        """确认码是否已核销：`planned`/`confirmed` 未核销，其余都算发出过。"""
        return self.state not in {"planned", "confirmed"}


class AssetManifest(BaseModel):
    """一本小说的 `_manifest.json`：提示词条目清单 + 已出图索引 + 视频提示词索引。"""

    novel: str = Field(description="小说名（净化后的目录名）")
    updated_at: str = Field(default="", description="清单最近更新时间（UTC ISO）")
    entries: list[PromptEntry] = Field(default_factory=list)
    images: list[MediaImageRecord] = Field(
        default_factory=list, description="已落盘设定图索引（正文与文件在 图片/ 下）"
    )
    video_prompts: list["VideoPromptEntry"] = Field(
        default_factory=list,
        description="章节级《视频提示词.md》索引（M8/S6）；正文只在文件里，这里存路径与逐镜索引",
    )
    videos: list[MediaVideoRecord] = Field(
        default_factory=list,
        description="已落盘视频索引（M9/S7）；完整技术档案在 视频/<条目>-vN.json",
    )


class AssetDeleteResult(BaseModel):
    """删除回告：删了什么、连带清了多少索引、落进回收站的哪一格。

    删除一律走回收站（不直接抹盘），所以回告必须带 `trash_path`——用户想找回时
    要能照着这个路径去磁盘上捞。见 `asset_store.TRASH_DIR`。
    """

    deleted: Literal["prompt", "novel"]
    novel: str
    trash_path: str = Field(description="相对 <asset_root> 的回收站落点，如 _trash/20261203-192800-…")
    asset_name: str = Field(default="", description="条目级删除时的资产名")
    category: str = Field(default="", description="条目级删除时的分类")
    removed_images: int = Field(default=0, description="条目级删除时连带摘掉的出图索引数")
    entries: int = Field(default=0, description="小说级删除时的条目数")
    images: int = Field(default=0, description="小说级删除时的出图索引数")
    videos: int = Field(default=0, description="小说级删除时的视频索引数")
    video_prompts: int = Field(default=0, description="小说级删除时的视频提示词索引数")
    chapters: int = Field(default=0, description="小说级删除时的章节数")


class TrashItem(BaseModel):
    """回收站里的一格：删了什么、何时删的、还剩多少文件、能不能恢复。

    前端要能回答用户的三个问题：「我删的是什么？」「里面还有东西吗？」
    「能找回来吗？」——所以这些字段都是必需的，不能只回一个目录名。
    """

    name: str = Field(description="回收站目录名，恢复接口按它寻址")
    path: str = Field(description="相对 <asset_root> 的路径")
    deleted_at: str = Field(default="", description="删除时间戳，形如 20261203-192800")
    label: str = Field(default="", description="可读标签，如「王扬（角色）」或小说名")
    kind: str = Field(default="unknown", description="novel / prompt / unknown")
    novel: str = Field(default="", description="所属小说目录名")
    category: str = Field(default="", description="条目级删除时的分类中文名")
    files: int = Field(default=0, description="这一格里还有多少文件")
    restorable: bool = Field(default=False, description="是否带索引快照（能补回清单）")


class AssetRestoreResult(BaseModel):
    """恢复回告：挪回了什么、补回多少索引。"""

    restored: str = Field(description="novel / prompt")
    novel: str = ""
    path: str = Field(default="", description="恢复到的相对路径")
    entries: int = Field(default=0, description="补回的清单条目数")
    images: int = Field(default=0, description="补回的出图索引数")
    deleted_at: str = ""


class TrashPurgeResult(BaseModel):
    """彻底删除回告：抹掉了什么、多少文件。

    `purged` 是 int（清空回收站时的项数）或 bool（单项时为 True）——统一用 int 表达，
    单项删除返回 1，避免前端要判两种类型。
    """

    purged: int = Field(default=0, description="抹掉的项数；单项删除为 1")
    files: int = Field(default=0, description="抹掉的文件总数")
    name: str = Field(default="", description="单项删除时的回收站目录名")
    novel: str = Field(default="", description="所属小说")
    deleted_at: str = Field(default="", description="原始删除时间戳")


class NovelAssetSummary(BaseModel):
    """小说列表的一项：目录名 + 状态计数。"""

    name: str = Field(description="归档目录名，API 用它定位")
    title: str = Field(description="清单记录的小说名")
    updated_at: str = Field(default="")
    entries: int = Field(default=0)
    draft: int = Field(default=0)
    edited: int = Field(default=0)
    chapters: int = Field(default=0, description="章节目录数（不在清单里，按磁盘统计）")


class ChapterDoc(BaseModel):
    """章节目录下的一份文档：`角色站位.md` / `分镜.md` / `视频提示词.md`。

    `分镜.md` 与 `角色站位.md` 可人工编辑（`PUT /novels/{novel}/document`）；
    `视频提示词.md` 有结构校验与清单状态，走 `PUT /video-prompts/{id}`。
    """

    name: str = Field(description="文件名，含 .md 后缀")
    path: str = Field(description="相对小说目录的路径，如 章节/第1章/分镜.md")
    size: int = Field(default=0, description="字节数")
    updated_at: str = Field(default="", description="文件 mtime（UTC ISO）")


class ChapterEntry(BaseModel):
    """一个章节目录：标题目录名 + 其下文档。

    章节不是提示词条目，没有 `IMG-...` 编号与三态状态，所以不进 `_manifest.json`，
    由 `asset_store.list_chapters` 直接读磁盘目录得到。
    """

    title: str = Field(description="章节目录名，如 第1章")
    path: str = Field(description="相对小说目录的路径，如 章节/第1章")
    docs: list[ChapterDoc] = Field(default_factory=list)
    video_total: int = Field(
        default=0,
        description=(
            "本章需要出片的**投产条目数**：视频提示词里的每个 MOTION/GROUP，"
            "去掉被 GROUP 吸收的碎片镜（碎片镜不能独立投产，只能随组合生，"
            "见 `video_service.preview` 的 group 提示）。"
        ),
    )
    video_done: int = Field(default=0, description="上述条目里已出过片的数量")
    videos_complete: bool = Field(
        default=False,
        description=(
            "本章是否已全部出片（`video_total > 0 且 video_done == video_total`）。"
            "取代原来的「定稿」，是**事实**不是人工声明。"
        ),
    )


class AssetDocument(BaseModel):
    """任意一份归档 Markdown 的正文（章节文档读写共用）。"""

    path: str = Field(description="相对小说目录的路径")
    name: str = Field(description="文件名")
    body: str = Field(default="", description="文件正文")


class AssetDocumentSaveRequest(BaseModel):
    """`PUT /api/assets/novels/{novel}/document?path=` 的请求体。

    章节文档是长文（实测一份分镜约 10KB），上限给足；真正的长度闸门在
    `asset_store.MAX_DOCUMENT_CHARS`，这里只挡明显异常的巨块。
    """

    body: str = Field(max_length=200_000, description="编辑后的完整 Markdown 正文")


class PromptSaveRequest(BaseModel):
    """PUT /api/assets/prompts/{id} 的请求体。"""

    body: str = Field(max_length=20_000, description="编辑后的完整 Markdown 正文")


# ---------------------------------------------------------------- 视频提示词（M8 / S6）

#: 参考槽位「用途」十项固定词表（技能包 `SHT-25` / `VID-24`）；一图只选唯一主作用，
#: 次要作用写进「控制」。词表是闭集：provider 侧要按它把槽位翻译成 first_frame /
#: last_frame / reference_image，自由文案翻译不了。
VideoRefPurpose = Literal[
    "外貌", "主体", "造型状态", "空间布局", "构图", "尺度", "效果", "起始帧", "结束帧", "风格"
]
#: 生成方式只有两个精确值（`VID-03`），多一个字都不认。
GenerateMode = Literal["图生视频", "文生视频"]


class VideoRef(BaseModel):
    """一个参考槽位：`REF-...`（真实图片）或 `PLAN-...`（外部自挂图计划）。

    文档里的写法由 `to_markdown()` 给出，逐字对齐技能包：
    `REF-<槽位>（顺序：<n>）· <路径>《<名称>》（用途：<用途>；控制：…；不得控制：…）`。
    """

    slot: str = Field(description="槽位 ID：REF-<CAT>-NNN / PLAN-<...>，只用大写字母数字与连字符")
    kind: Literal["REF", "PLAN"] = Field(default="REF", description="REF=真实图片，PLAN=外部挂图计划")
    order: int = Field(default=1, ge=1, description="同类参考项从 1 连续编号")
    locator: str = Field(description="REF 填项目相对路径（.png/.jpg/.webp）；PLAN 填 IMG-... / SHOT-...")
    name: str = Field(description="《…》里的名称，取资产名或镜头名")
    purpose: VideoRefPurpose = Field(description="十项词表里选唯一主作用")
    control: str = Field(default="", description="控制范围")
    not_control: str = Field(default="", description="不得控制范围；与控制互不重叠")

    def to_markdown(self) -> str:
        return (
            f"{self.slot}（顺序：{self.order}）· {self.locator}《{self.name}》"
            f"（用途：{self.purpose}；控制：{self.control or '本镜主体外观'}；"
            f"不得控制：{self.not_control or '本镜之外的其他镜头与动作'}）"
        )


class MotionPrompt(BaseModel):
    """一条 `MOTION-...`：分镜的编译结果，字段顺序与技能包一致。

    起点/终点/时长/台词/参考图沿用分镜定稿（`VID-01`）；本阶段只新增动态化展开
    （动作因果、微表情、运镜、声音）与模型适配改写（`VID-21`）。
    """

    motion_id: str = Field(description="MOTION-<EP>-NNN，与对应 SHOT 的编号一一对应")
    title: str = Field(description="条目标题名，取分镜镜头名")
    shot_ref: str = Field(description="来源分镜 SHOT-...")
    duration: int = Field(ge=1, le=15, description="本镜时长（整秒）；必须等于 SHOT 时长且落在 4–15s")
    generate_mode: GenerateMode = Field(description="图生视频 / 文生视频")
    refs: list[VideoRef] = Field(default_factory=list, description="输入参考图槽位，按顺序编号")
    opening: str = Field(default="", description="开场画面：起点那一刻的人物/造型/场景/构图/光线")
    start_frame: str = Field(default="", description="起始帧说明；未绑定写「无」")
    action: str = Field(description="动作过程：动态化展开，台词不在此复述")
    ending: str = Field(description="终点：沿用分镜终点状态，不反向改写")
    prompt: str = Field(description="可复制提示词正文，不夹文件名/路径/规则号/流程备注")
    dialogue: str = Field(default="", description="本镜台词，逐字取自剧本；仅用于对账，不进正文")

    def refs_markdown(self) -> str:
        if not self.refs:
            return "无（文生视频）"
        return "；".join(ref.to_markdown() for ref in self.refs)

    def to_markdown(self) -> str:
        return (
            f"## {self.motion_id} · {self.title}\n\n"
            f"- 分镜：{self.shot_ref}\n"
            f"- 时长：{self.duration}s\n"
            f"- 生成方式：{self.generate_mode}\n"
            f"- 输入参考图：{self.refs_markdown()}\n"
            f"- 开场画面：{self.opening or '无'}\n"
            f"- 起始帧：{self.start_frame or '无'}\n"
            f"- 台词：{self.dialogue.strip() or '无'}\n"
            f"- 动作过程：{self.action}\n"
            f"- 终点：{self.ending}\n\n"
            "### 可复制提示词\n\n"
            + "".join(f"> {line}\n" for line in self.prompt.splitlines())
        )


class GroupPrompt(BaseModel):
    """一个 `GROUP-...` 合生分组：同场次相邻 MOTION 的打包视图（`VID-13`）。"""

    group_id: str = Field(description="GROUP-<EP>-NN")
    title: str = Field(description="组标题名")
    members: list[str] = Field(description="成员 MOTION ID，按分镜顺序紧邻")
    duration: int = Field(ge=1, le=15, description="组时长 = 成员时长之和，落在 4–15s")
    refs: list[VideoRef] = Field(default_factory=list, description="可选的分组级参考图")
    reason: str = Field(default="", description="为什么这几镜可以合生")
    prompt: str = Field(description="可复制提示词正文，按镜头分段")

    def to_markdown(self) -> str:
        lines = [
            f"## {self.group_id} · {self.title}\n",
            f"- 成员：{'、'.join(self.members)}\n",
            f"- 时长：{self.duration}s\n",
        ]
        if self.refs:
            lines.append("- 输入参考图：" + "；".join(r.to_markdown() for r in self.refs) + "\n")
        if self.reason:
            lines.append(f"- 理由：{self.reason}\n")
        lines.append("\n### 可复制提示词\n\n")
        lines.extend(f"> {line}\n" for line in self.prompt.splitlines())
        return "".join(lines)


class VideoPromptItem(BaseModel):
    """清单里的一条逐镜/逐组索引：定位与状态，正文只在《视频提示词.md》里。"""

    id: str = Field(description="MOTION-... 或 GROUP-...")
    kind: Literal["MOTION", "GROUP"]
    shot_ref: str = Field(default="", description="MOTION 对应的 SHOT")
    group_id: str = Field(default="", description="MOTION 所属分组；空表示单拍")
    duration: int = Field(default=0)
    generate_mode: str = Field(default="")
    first_frame: str = Field(default="", description="起始帧槽位 ID；空表示无")
    last_frame: str = Field(default="", description="结束帧槽位 ID；空表示无")
    prompt_hash: str = Field(default="", description="该条可复制正文的 sha256")
    status: PromptStatus = Field(default="draft")


class VideoPromptEntry(BaseModel):
    """清单里的一份章节级《视频提示词.md》索引。"""

    id: str = Field(description="稳定 id：vp-<hash8>，由 novel+chapter 派生")
    novel: str
    chapter: str = Field(description="章节目录名，如 第一章")
    episode: str = Field(default="EP001")
    path: str = Field(description="相对小说目录的路径：章节/<章节>/视频提示词.md")
    status: PromptStatus = Field(default="draft")
    body_hash: str = Field(default="", description="整份正文 sha256")
    updated_at: str = Field(default="")
    items: list[VideoPromptItem] = Field(default_factory=list)

    @field_validator("status", mode="before")
    @classmethod
    def _migrate_legacy_approved(cls, value: object) -> object:
        """存量兼容：老清单里的 `approved` 一律读成 `edited`。

        与 `PromptEntry._migrate_legacy_approved` 同一口径，**不能只给提示词条目加**：
        定稿取消前 `video_prompts[].status` 也写过 `approved`。漏了这层，一份老清单
        会让 `AssetManifest` 整体校验失败 → `list_chapters` 抛「清单损坏」→
        资产库里这本书直接不显示。实测过。
        """
        if value == "approved":
            return "edited"
        return value


class VideoPromptDetail(VideoPromptEntry):
    """单份《视频提示词.md》全文 + 模板对照副本。"""

    body: str = Field(default="")
    generated_body: str = Field(default="")


class VideoPromptRequest(BaseModel):
    """`POST /api/pipeline/video-prompts`：把 S4 定稿分镜编译成 S6 视频提示词。

    `storyboards` 与 `novel_title`+`chapter_title` 二选一：前者直接编译请求里带的分镜
    （单章/调试路径），后者读归档目录里的 `章节/<章节>/分镜.md`（落盘产物路径）。
    """

    novel_title: str = Field(default="", max_length=200, description="小说名；留空则不落盘")
    chapter_title: str = Field(default="", max_length=200, description="章节标题；用于定位与落盘目录")
    episode: str = Field(default="EP001", max_length=16, description="集号，进 MOTION/GROUP 编号")
    storyboards: list[StoryboardGroup] = Field(
        default_factory=list, description="S4 定稿分镜组表；留空则从归档的 分镜.md 读"
    )
    assets: Assets | None = Field(
        default=None, description="视觉设定；用于出场设定与参考图绑定，留空则读归档资产文档"
    )
    language: Literal["zh", "en"] = Field(default="zh", description="可复制正文语言")
    max_group_seconds: int = Field(default=15, ge=4, le=15, description="合生组时长上限（模型单条上限）")
    use_llm: bool = Field(default=True, description="False 时只走确定性编译（零 LLM，便于回归）")
    write: bool = Field(default=True, description="是否落盘到 章节/<章节>/视频提示词.md")
    first_frames: dict[str, str] = Field(
        default_factory=dict,
        description="已落盘首帧图：键为 SHOT-EP001-001 或 G01:1，值为清单里的图片 id 或相对路径",
    )
    last_frames: dict[str, str] = Field(
        default_factory=dict, description="已落盘尾帧图，键同上；挂尾帧必同时挂首帧"
    )


class VideoPromptResponse(BaseModel):
    """M8 回告：逐镜/逐组结果 + 门禁 + 落盘情况。"""

    novel_title: str = ""
    chapter_title: str = ""
    episode: str = "EP001"
    motions: list[MotionPrompt] = Field(default_factory=list)
    groups: list[GroupPrompt] = Field(default_factory=list)
    document: str = Field(default="", description="整份《视频提示词.md》正文")
    video_id: str = Field(default="", description="清单里的稳定 id（vp-...），编辑/定稿按它寻址")
    path: str = Field(default="", description="落盘相对路径；未落盘为空")
    written: bool = False
    skipped_reason: str = Field(default="", description="未落盘原因（edited 保护、机检阻断等）")
    mock: bool = False
    llm_calls: int = 0
    prompt_version: str = ""
    latency_ms: int = 0
    stages: list[dict] = Field(default_factory=list)
    gate_issues: list[GateIssue] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    total_duration: int = 0


class ProgressEvent(BaseModel):
    """生成进度流的一条阶段事件：只报"做到哪一步"，不含任何生成内容。"""

    phase: str = Field(description="阶段标识：split / chapter / finalize / archive")
    text: str = Field(description="给人看的阶段文案，前端直接渲染")
    step: int = Field(default=0, ge=0, description="当前步序号；0 表示总数未知（如切分前）")
    total: int = Field(default=0, ge=0, description="总步数；0 表示不确定态")


# ---------------------------------------------------------------- 出图（S7 设定图投产）


class MediaPreviewRequest(BaseModel):
    """POST /api/media/preview：算账不花钱。"""

    prompt_id: str = Field(description="提示词条目 id（清单里的 img-<category>-<hash8>）")
    seed: int | None = Field(default=None, description="固定种子；留空则每次不同")
    reference_image_id: str = Field(
        default="",
        description="图生图参考图（同条目已落盘图片 id，如 mi-...）；空表示纯文生图",
    )


class MediaPreviewResponse(BaseModel):
    """预览回告：指纹 + 确认码 + 阻塞项 + 额度。确认码绑定当前指纹，改任何参数都会失效。"""

    job_id: str
    novel: str
    prompt_id: str
    img_id: str = ""
    title: str = ""
    category: str = ""
    confirmation: str = Field(description="确认码：CONFIRM <job_id> <fingerprint[:12]>")
    fingerprint: str = ""
    prompt_hash: str = ""
    prompt_chars: int = Field(default=0, description="可复制提示词正文字符数，供成本与长度判断")
    provider: str = ""
    model: str = ""
    size: str = ""
    ratio: str = ""
    seed: int | None = None
    n: int = 1
    reference_image_id: str = Field(default="", description="本次绑定的参考图 id；空为纯文生图")
    reference_image: dict | None = Field(default=None, description="参考图回显：id / label / path")
    state: str = Field(default="planned", description="planned / confirmed / submitted / done / failed")
    blocking: list[str] = Field(default_factory=list, description="非空表示现在提交必然失败")
    warnings: list[str] = Field(default_factory=list)
    cost_estimate: float | None = None
    allow_paid: bool = Field(default=False, description="False 时只允许离线 fixture")
    quota: dict = Field(default_factory=dict)
    cached: MediaImageRecord | None = Field(
        default=None, description="同指纹已有产物时直接给出，无需重跑"
    )
    images: list[MediaImageRecord] = Field(default_factory=list, description="该条目已有全部版本")
    prompt_stale: bool = Field(
        default=False, description="已有图不是按当前提示词出的（提示词改过）"
    )


class MediaGenerateRequest(BaseModel):
    """POST /api/media/generate：必须带上与当前指纹匹配的确认码。"""

    prompt_id: str
    confirmation: str = Field(description="预览返回的确认码，逐字回传")


class MediaRefineRequest(BaseModel):
    """POST /api/media/refine：用户追加描述 → LLM 补丁式融合，只出草案不落盘。"""

    prompt_id: str
    addition: str = Field(min_length=1, max_length=2000, description="用户追加的一句描述")
    reference_image_id: str = Field(
        default="", description="要迭代的已生成图 id（同条目旧版）；仅用于前端回显"
    )


class MediaRefineResponse(BaseModel):
    """融合草案：diff 给人看，after_markdown 供用户确认后写回。"""

    prompt_id: str
    novel: str
    title: str = ""
    addition: str = ""
    before_body: str = ""
    after_body: str = ""
    after_markdown: str = Field(description="确认后原样 PUT /api/assets/prompts/{id} 落盘")
    diff: list[str] = Field(default_factory=list, description="unified diff 行，前端逐行渲染")
    patches: list[dict] = Field(default_factory=list, description="LLM 实际输出的补丁，供回溯")
    base_hash: str = ""
    after_hash: str = ""
    usage: dict = Field(default_factory=dict, description="本次 LLM token 用量")
    prompt_version: str = ""
    warnings: list[str] = Field(default_factory=list)


class MediaImagesResponse(BaseModel):
    """GET /api/media/images：某本小说（可限定条目）已出的图。"""

    novel: str
    images: list[MediaImageRecord] = Field(default_factory=list)
    current_body_hash: dict[str, str] = Field(
        default_factory=dict, description="prompt_id → 当前正文 hash，用于判断旧图是否过期"
    )


class MediaSelectRequest(BaseModel):
    """POST /api/media/images/{id}/select。"""



class MediaJobStatusResponse(BaseModel):
    """GET /api/media/jobs：任务状态与额度。"""

    novel: str
    jobs: list[dict] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)
    quota: dict = Field(default_factory=dict)


class MediaVideoPreviewRequest(BaseModel):
    """POST /api/media/video/preview：算账不花钱。

    `novel` + `chapter` 必须给：`MOTION-...` / `GROUP-...` 是**章内编号**，跨章跨书重号，
    只按 entry_id 定位会拿到别的章/别的书的正文（P-1）。
    """

    entry_id: str = Field(description="MOTION-EP001-001 或 GROUP-EP001-01")
    novel: str = Field(default="", description="小说名；投产链路必填")
    chapter: str = Field(default="", description="章节标题；投产链路必填")
    duration: int | None = Field(
        default=None, ge=1, le=15, description="覆盖条目时长（整秒）；留空沿用 S6 定长"
    )
    seed: int | None = Field(default=None, description="固定种子；留空则每次不同")
    first_frame_id: str = Field(default="", description="起始帧图片 id（mi-...）；空表示不挂")
    last_frame_id: str = Field(default="", description="结束帧图片 id；挂尾帧必同时挂首帧")
    reference_audio: str = Field(
        default="", description="参考音频的真实样音路径（服务器可见路径）；空表示不挂"
    )


class MediaVideoPreviewResponse(BaseModel):
    """预览回告：指纹 + 确认码 + 阻塞项 + 今日视频额度（按秒）。"""

    job_id: str
    novel: str
    entry_id: str = ""
    kind: str = Field(default="MOTION", description="MOTION / GROUP")
    chapter: str = ""
    video_id: str = Field(default="", description="所属章节级《视频提示词.md》索引 id")
    title: str = ""
    confirmation: str = Field(description="确认码：CONFIRM <job_id> <fingerprint[:12]>")
    fingerprint: str = ""
    prompt_hash: str = ""
    prompt_chars: int = 0
    provider: str = ""
    model: str = ""
    duration: int = Field(default=0, description="本次投产时长（整秒）")
    duration_bounds: list[int] = Field(default_factory=list, description="provider 声明的时长上下限")
    ratio: str = ""
    seed: int | None = None
    first_frame_id: str = ""
    last_frame_id: str = ""
    reference_audio: str = ""
    first_frame: str = Field(default="", description="解析后的起始帧绝对路径")
    last_frame: str = ""
    state: str = "planned"
    blocking: list[str] = Field(default_factory=list, description="非空表示现在提交必然失败")
    cost_estimate: float | None = None
    billing_unit: str = Field(default="second", description="计费单元；视频按秒")
    allow_paid: bool = False
    quota: dict = Field(default_factory=dict)
    cached: MediaVideoRecord | None = Field(default=None, description="同指纹已有产物，无需重跑")
    videos: list[MediaVideoRecord] = Field(default_factory=list)


class MediaVideoGenerateRequest(BaseModel):
    """POST /api/media/video/generate：必须带上与当前指纹匹配的确认码。"""

    entry_id: str
    confirmation: str = Field(description="预览返回的确认码，逐字回传")
    novel: str = Field(default="", description="小说名；与 preview 一致")
    chapter: str = Field(default="", description="章节标题；与 preview 一致")


class MediaVideoCollectRequest(BaseModel):
    """POST /api/media/video/collect：只取既有远端结果，不重复提交。"""

    novel: str
    job_id: str


class MediaVideoSelectRequest(BaseModel):
    """POST /api/media/videos/{id}/select。"""

    video_id: str


class MediaVideosResponse(BaseModel):
    """GET /api/media/videos：某本小说已出的片子。"""

    novel: str
    videos: list[MediaVideoRecord] = Field(default_factory=list)


class MediaVideoJobStatusResponse(BaseModel):
    """GET /api/media/video/jobs：任务状态、资损告警与今日视频额度。"""

    novel: str
    jobs: list[dict] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)
    quota: dict = Field(default_factory=dict)
    alerts: list[dict] = Field(
        default_factory=list, description="资损告警（video_alert），前端据此标红"
    )


class MediaVideoAuditResponse(BaseModel):
    """GET /api/media/video/audit：任务记录与产物字节的对账结果。"""

    novel: str
    checked: int = 0
    ok: int = 0
    orphaned: list[str] = Field(default_factory=list, description="有远端任务号但本地无产物：先 collect")
    missing_files: list[str] = Field(default_factory=list)
    untracked_files: list[str] = Field(default_factory=list)
    state_regressions: list[str] = Field(default_factory=list)
    alerts: list[dict] = Field(default_factory=list)


class ArchiveReport(BaseModel):
    """资产归档回告：落了多少文件、聚合/实际写了多少条目、有没有局部失败。

    归档是生成成功后的副作用，失败只记 error，不改生成结果、不抛 500。
    """

    root: str = Field(description="归档根目录（已解析为绝对路径字符串）")
    novel_dir: str = Field(description="本次小说落盘的目录")
    files_written: int = 0
    characters: int = Field(default=0, description="跨章去重后的角色数")
    props: int = Field(default=0, description="跨章去重后的道具数")
    scenes: int = Field(default=0, description="跨章去重后的场景数")
    characters_written: int = 0
    props_written: int = 0
    scenes_written: int = 0
    image_prompt_entries: int = Field(
        default=0, description="由资产事实模板拼出的 IMG-... 条目数（零 LLM 调用）"
    )
    image_prompts_written: int = Field(default=0, description="本次实际写入主文件的提示词文档数")
    prompts_skipped: int = Field(
        default=0, description="因 edited 被跳过覆盖、改写对照副本的提示词数"
    )
    prompt_draft: int = Field(default=0, description="归档后 draft 状态的提示词总数")
    prompt_edited: int = Field(default=0, description="归档后 edited 状态的提示词总数")
    chapters: int = Field(default=0, description="落了站位或分镜的章数")
    chapter_docs_kept: int = Field(
        default=0,
        description=(
            "因已存在且内容不同而未覆盖的章节文档数（角色站位/分镜）。"
            "这些新内容改写到了 <名称>.generated.md 对照副本，主文件保持原样。"
        ),
    )
    errors: list[str] = Field(default_factory=list, description="局部失败说明；非空表示部分落盘")


class NovelPipelineResponse(BaseModel):
    run_id: str
    model: str
    mock: bool
    novel_title: str
    chapter_count: int
    chapters: list[ChapterOutput] = Field(default_factory=list)
    total_llm_calls: int = 0
    total_agent_calls: int = 0
    total_latency_ms: int = 0
    total_characters: int = 0
    total_props: int = 0
    total_scenes: int = 0
    total_storyboards: int = 0
    injection_warning: bool = False
    gate_issue_count: int = 0
    # 非致命提示（如「同时给了 chapters 与 content，已忽略后者」）。
    # 与 `archive.errors` 分开：那个表示落盘局部失败，这个是请求层面的取舍说明。
    warnings: list[str] = Field(default_factory=list)
    # 资产归档回告；未触发（如无章）时为 None，局部失败见 archive.errors
    archive: ArchiveReport | None = None


def chapter_output(item: dict) -> ChapterOutput:
    """把图中的章结果（package 是对象）压成响应契约（五类摊平）。

    `model_validate` 会忽略多余键（package），所以直接合并、交给 Pydantic 校验一次，
    不必逐字段手搬——少一处改字段忘记同步的地方。
    """
    return ChapterOutput.model_validate({**item, **item["package"].model_dump()})


# ---------------------------------------------------------------- 会话（M12）

class SessionMessage(BaseModel):
    """一条会话消息。`kind` 决定 `meta` 的形状：

    - `text`：正文在 `content`；AIGC 的用户消息额外带 `meta.chapters`（标题 + 字数）
    - `steps`：进度步骤在 `meta.steps`
    - `result`：**只存指针**（`meta.novel_title` / `run_id` / `chapters` / `counts`），
      不含任何生成产物正文——回看时正文从 `assets/` 读，因此不会与磁盘冲突
    - `error`：错误文案在 `content`
    """

    seq: int
    role: Literal["user", "assistant"]
    kind: Literal["text", "steps", "result", "error"]
    mode: Literal["chat", "aigc"]
    content: str = ""
    meta: dict = Field(default_factory=dict)
    created_at: str


class SessionSummary(BaseModel):
    """列表行。`messages` 是**条数**，不是列表——详情见 `SessionDetail`。"""

    id: str
    title: str
    created_at: str = ""
    updated_at: str = ""
    novel: str = ""
    chapters: int = 0
    messages: int = 0
    deleted_at: str | None = None


class SessionDetail(BaseModel):
    """会话详情。**不继承 `SessionSummary`**：父类的 `messages` 是条数（int），
    这里要的是消息列表（list），同名不同类型在 Pydantic 里无法覆写。
    列表接口用 `SessionSummary`，详情接口用 `SessionDetail`（`message_count` + `messages`）。
    """

    id: str
    title: str
    created_at: str = ""
    updated_at: str = ""
    novel: str = ""
    chapters: int = 0
    message_count: int = 0
    deleted_at: str | None = None
    #: 非致命提示。目前只有一种：消息数已达上限，建议开新会话。
    #: 不阻断对话（用户可能正说到一半），但必须让前端能提示出来——
    #: 单文件无限增长会让每次追加的重写成本线性上升。
    warning: str = ""
    messages: list[SessionMessage] = Field(default_factory=list)


class SessionCreateRequest(BaseModel):
    """新建会话。`title` 留空就回落到「新会话」。

    空白标题必须显式挡掉：`max_length` 管不到 `"   "`，放过去会落成一条列表里
    显示为一片空白的会话，用户点进去也分不清是哪一条。
    """

    title: str = Field(default="新会话", max_length=120)

    @model_validator(mode="after")
    def _title_not_blank(self) -> "SessionCreateRequest":
        if not self.title.strip():
            self.title = "新会话"
        return self


class SessionRenameRequest(BaseModel):
    """改名。空白标题在这里**不接受**——用户主动改名却给空白，说明是误操作，
    回落到默认标题会静默覆盖掉原来的名字。"""

    title: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def _title_not_blank(self) -> "SessionRenameRequest":
        if not self.title.strip():
            raise ValueError("标题不能是空白")
        return self


class SessionMessageRequest(BaseModel):
    """追加一条消息。`mode` 限定两个值——前端写错模式要在 422 挡住，
    而不是落库后才发现列表里混进一条没法渲染的消息。"""

    role: Literal["user", "assistant"]
    kind: Literal["text", "steps", "result", "error"]
    mode: Literal["chat", "aigc"]
    content: str = Field(default="", max_length=200_000)
    meta: dict = Field(default_factory=dict)


class SessionChatRequest(BaseModel):
    """自由对话一轮的输入。

    `min_length=1` 管不到 `"   \n  "`——空白提问会落成一条空白用户消息，还会白烧
    一次模型调用（`ChapterInput` 已经踩过同一个坑并显式校验）。正文本身**不 strip**：
    用户可能故意用空格对齐，那属于内容。
    """

    text: str = Field(min_length=1, max_length=20_000, description="用户问题，逐字不改")

    @model_validator(mode="after")
    def _text_not_blank(self) -> "SessionChatRequest":
        if not self.text.strip():
            raise ValueError("提问不能是空白")
        return self


class SessionDeleteResult(BaseModel):
    """删除/恢复/彻底删除的回告。`trash_path` 只在软删除时有值。"""

    id: str
    trash_path: str = ""
    files: int = 0
