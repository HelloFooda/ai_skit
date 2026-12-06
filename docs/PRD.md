# ai_skit 产品需求文档（PRD v2.1 · 全链路单一事实源）

> 本文档是项目**唯一的产品需求文档**：既记录已实现功能的事实基线（M1–M9，M10 前端已接入），也承载尚未落地的目标（剪辑成片 S8）。
> 合并前为两份独立文档——`已实现功能 PRD（as-built, v1.0）` 与 `视频生成阶段 PRD（前瞻, v0.1）`，v2.0 将其统一为一份，按模块编号排列，每条需求带状态标签。
> 端到端阶段口径（S0–S8）以 `AGENTS.md` 第 3 节为唯一权威；本节描述功能需求与实现状态，不重复流程定义。

---

## 一、文档信息

| 项 | 内容 |
| --- | --- |
| 文档名称 | ai_skit 产品需求文档（全链路单一事实源） |
| 版本 | v2.1 |
| 文档状态 | 事实基线（M1–M10 已落地）+ 目标态（S8 剪辑成片未接入） |
| 编写日期 | 2026-12-02（v2.1 回填 2026-12-03） |
| 前置基线 | `AGENTS.md` S0–S8、技能包 `backend/skills/*/SKILL.md`、代码库 `backend/app/` 与 `frontend/src/` |
| 事实源优先级 | **代码 > 本 PRD > 历史文档**。冲突时以代码为准；M8/M9/M10 已落地，正文按代码回填 |
| 适用范围 | 功能评审、评测集设计、开发排期、回归验收 |

**状态标签体系（全文统一）**

| 标签 | 含义 | 判定依据 |
| --- | --- | --- |
| ✅ 已闭环 | 有代码、有测试、产物落盘 | 单元测试通过 + 代码落点可查 |
| ⚠️ 有偏差 | 部分实现 / 声明与代码不一致 | 见第十四节偏差表 B-01~B-13 |
| ⬜ 未接入 | 技能包规范就绪，未接 app 主链路 | 无 `app/` 代码与 API 端点 |
| 🔴 规划中 | 目标态需求，待开发/待评审 | 本 PRD 第七章 M8–M10 |

**变更记录**

| 版本 | 日期 | 变更摘要 |
| --- | --- | --- |
| v1.0 | 2026-11-26 | as-built 现状回溯：M1–M7 已实现功能 |
| v1.1 | 2026-11-30 | 视频生成阶段前瞻：M8–M10 规划（原独立文档 `PRD-video-generation.md`） |
| v2.0 | 2026-12-02 | 合并为单一 PRD：M1–M10 统一编号、状态标签化、附录合并；纳入 M8–M10 架构评审的 P0/P1 结论 |
| v2.1 | 2026-12-03 | M8/M9/M10 落地回填：模块状态转 ✅、真实出片事实与运维口径入附录 B、偏差 B-15 与 RK-01 更新（provider 改自建直连，原方案 C 作废） |

**维护纪律**：开发推进 M8–M10 时，把对应 FR 状态从 🔴 改为 ✅，并补齐代码落点与测试；状态变更须同步更新第十四节偏差表。

---

## 二、背景与目标

### 2.1 项目定位

把「小说章节文本」转成**结构化、可直接用于后续制作的 AI 短视频前置产物**（角色 / 道具 / 场景 / 站位 / 分镜），并为视觉资产产出设定图（文生图 + 图生图迭代），最终目标是贯通到视频投产与成片。

三种交付物形态：① JSON 响应（API 直接消费）；② `assets/<小说名>/` Markdown 归档（事实源）；③ 媒体文件（`<条目>-vN.png` / `<条目>-vN.mp4`，可回退的版本产物）。

### 2.2 要解决的问题

| 问题 | 现状解法 / 目标解法 | 状态 |
| --- | --- | --- |
| 小说改编成短片，人工拆资产 + 写分镜成本高 | 两段式 LLM 生成，先定资产表再写镜头，引用不靠模型自由发挥 | ✅ |
| 台词被模型「口语化」改写导致对不上原文 | 章节原文逐字保真，只由编排层拼进 user；注入文本只告警不改字 | ✅ |
| 生成结果无法局部返工 | 每个 stage 独立可重跑，产物落盘，不靠隐式传参 | ✅ |
| 出图费用不可控 / 误触付费 | 预览不花钱 + 确认码绑定指纹 + 双钱闸门 + 日额度熔断 + 同指纹幂等 | ✅ |
| 人对提示词/图片有修改意见，重跑会覆盖 | 三态状态机 + 换版不删旧图 + 模板对照副本 | ✅ |
| 分镜定了但无视频提示词，无法投产 | M8：把分镜编译成模型可执行提示词（MOTION + GROUP），独立产物 | ✅ |
| 「15s 分镜」能否直接投产 | 15s 是模型单条上限、决定合生粒度；分镜是设计稿，须经 M8 编译成连贯动态正文 | ✅ M8 已落地 |
| 视频投产链路在技能包层是独立 CLI，前端无法触发 | M9：`app/media` 自建视频 provider（自写 `submit`/`poll` 直连 HTTP，未 import 技能包脚本，见 B-15） | ✅ |
| 视频按秒计费、异步扣费，资损风险高于图片 | M9：资金三件套（幂等+对账+资损监控）+ 视频额度独立 | ✅ |
| 前端无视频预览与任务管理 | M10：视频预览 + 异步任务管理 + MOTION/GROUP 编辑 | ✅ |

### 2.3 成功指标与口径

| 指标 | 定义与口径 | 目标 | 状态 |
| --- | --- | --- | --- |
| 台词零容错率 | 输出分镜 `dialogue` 与原文逐字一致的比例；子串比对，禁止改写 | 100% | ✅ 已可测（阈值 `thresholds.yaml` 待建） |
| schema 通过率 | Pydantic 强校验通过的产出比例；失败计入 500/告警 | 100% | ✅ 已可测 |
| 镜时长自洽率 | 各镜 `duration` 之和 = 组 `duration`、单组 ≤15s | 100% | ✅ 已可测（告警不阻断） |
| 资产覆盖率 | 应建档资产（被后续引用）实际建档比例 | 100% | ⚠️ 规则 + 人工抽检，评测集待建 |
| 切章逐字回拼 | `''.join(raw) == source` 必须通过 | 100% | ✅ 已可测（失败抛 400） |
| 出图闸门有效率 | 未确认/未开付费/超额度/同指纹重复提交被拦截比例 | 100% | ✅ 已可测 |
| 角色/场景一致性 | 跨章同名资产外观一致 | 基线待定 | ⚠️ 待建评测集（P0） |
| 视频提示词覆盖率 | 全集 `SHOT-...` 均有对应 `MOTION-...`，GROUP 不重不漏（VID-15） | 100% | ✅ schema 校验 + 机检 |
| MOTION 时长自洽率 | MOTION 时长 = SHOT 时长；GROUP = 成员之和；单条 4–15s | 100% | ✅ 机检（`motion_duration` / `group_sum` / `group_overlong`） |
| 台词守真率（视频） | MOTION/GROUP 内人物发声引文逐字出自剧本/设定/分镜（VID-25） | 100% | ✅ 结构性保障（台词由代码搬，不进 LLM 输出契约）+ `dialogue_invented` 机检 |
| 视频投产幂等率 | 同指纹已成功出片直接返回，不重复提交 | 100% | ✅ 单测 + 对账 |
| 视频资损监控覆盖率 | 重复提交/负时长/状态回跳/对账差异四类异常告警 | 100% | ✅ 单测 |
| 视频出片成功率 | 投产任务终态 done 且产物可播放的比例 | 基线待定 | 🔴 真实跑批 |
| 单条视频成本可观测 | 按秒计费，sidecar 记 provider/model/duration/cost/latency | 可回溯 | ✅ sidecar 校验 |
| 单 run 成本与耗时 | token 按 stage 归因；出图按张、视频按秒计费；trace/cost 可回溯 | 可观测即可 | ⚠️ token 已实现，Langfuse/LangSmith 接入属 P1 |

---

## 三、名词与术语定义

| 术语 | 定义 |
| --- | --- |
| 文生文 | 由 LLM 生成结构化文本产物的两段链路：视觉设定（盘资产）→ 站位与分镜 |
| 五类产出 | `characters` / `props`（含角色道具）/ `scenes` / `blockings` / `storyboards` |
| 段一 / 段二 | 第一段「盘资产」、第二段「站位 + 分镜」，两次 LLM 调用（auto 模式） |
| IMG-... | 图片提示词条目编号，全局连续（`IMG-CHAR-NNN` / `IMG-SCENE-NNN` / `IMG-PROP-NNN`） |
| SHOT-... | 分镜条目编号，逐镜定长 |
| MOTION-... | 视频提示词逐镜条目，字段：分镜 / 时长 / 生成方式 / 输入参考图 / 开场画面 / 起始帧 / 动作过程 / 终点 + `### 可复制提示词` |
| GROUP-... | 合生分组，同场次内相邻 MOTION 打包成一个投产任务，组时长 = 成员之和（VID-13） |
| 生成方式 | `图生视频`（绑首帧）或 `文生视频`（无首帧），MOTION 字段必填 |
| 首帧 / 尾帧 | `first_frame` / `last_frame` 参考角色；每镜最多一张首帧、一张尾帧，挂尾帧必同时挂首帧 |
| 参考音频 | `reference_audio`，模型支持时绑定真实样音，**不得用文字描述顶替**（AST-09） |
| 异步轮询 | 视频任务提交后返回 `provider_job_id`，需主动轮询任务状态直到终态（与图片同步返回不同） |
| collect | 只取既有远端结果，**绝不重复计费提交**（`collect_provider_job_id`） |
| 视频指纹 | `sha256(prompt_hash + provider + model + duration + ratio + refs)`，改一字即失效 |
| 视频额度 | 按秒计费，`MEDIA_VIDEO_DAILY_QUOTA` 独立于图片额度，跨小说一份（`assets/_media_ledger.json`） |
| 两态 | 提示词条目状态：`draft`（模板生成）→ `edited`（人工保存）。**定稿已取消**：它唯一独立的作用（归档不覆盖）由 `edited` 承担，完成度改由事实推导（条目看已出图、章节看全出片） |
| 稳定 id | `img-<category>-<sha1(category:asset_name)[:8]>`，资产顺序变化不漂移；`img_id`（IMG-CHAR-001）只做展示 |
| 指纹 | `sha256(prompt_hash + provider + model + size + ratio + seed + refs)`；改一个字即失效 |
| 确认码 | `CONFIRM <job_id> <fingerprint[:12]>`，绑定当前指纹，用户显式回传才放行 |
| 双钱闸门 | ① `MEDIA_ALLOW_PAID=true` 才允许装配付费 provider；② 日额度熔断。均本地预检，失败不核销确认码 |
| 幂等出图/出片 | 同指纹已成功产出，直接返回缓存，绝不重复提交 |
| 图生图迭代（refine） | 以同一 IMG 条目已落盘旧图为参考 + 追加描述，LLM 补丁式融合正文后重出；跨条目引用被拒绝 |
| 受保护锚点 | 三区域分栏词、`LOCK-...`、画幅比例、`三视图/头肩特写/细节区/关键结构` 等硬约束，融合前后必须逐字等量保留 |
| 事实源 | 归档 Markdown 是正文唯一事实源；`_manifest.json` 只存索引与 hash；sidecar 只存技术档案 |
| 停点 | 理解 / 资产 / 脚本 / 提示词 / 出片；默认「稳」停资产·脚本·提示词 |

---

## 四、需求范围

### 4.1 模块总表（M1–M10）

| 模块 | 名称 | 覆盖阶段 | 状态 | 核心产物 |
| --- | --- | --- | --- | --- |
| **M1** | 文生文生成 | S2 / S4 | ✅ | 五类产出 JSON、分镜组表 |
| **M2** | 图片提示词拼装 | S3 | ✅ | `<条目>-图片提示词.md`（零 LLM） |
| **M3** | 资产归档与资产库 | S3 落盘 / S7 索引 | ✅ | `assets/<小说名>/` 目录树、`_manifest.json` 三态 |
| **M4** | 设定图出图（文生图） | S7 | ✅ | `<条目>-vN.png` + sidecar |
| **M5** | 图生图迭代（refine） | S3→S7 支线 | ✅ | 补丁 diff + 新版图 |
| **M6** | 前端交互层 | 贯穿 | ✅ | 对话式生成页（含提问节点条）、资产库页、出图抽屉 |
| **M7** | 平台能力 | 贯穿 | ✅（有偏差） | 配置、可观测、技能装载、错误映射 |
| **M8** | 视频提示词生成 | S6 | ✅ | `视频提示词.md`（`MOTION-...` / `GROUP-...`） |
| **M9** | 视频投产 | S7 | ✅ | `章节/<章节>/视频/<条目>-vN.mp4` + sidecar + 视频任务记录（落点见 B-14） |
| **M10** | 视频前端交互 | 贯穿 | ✅ | 视频预览、异步任务管理、MOTION/GROUP 编辑 |
| **M11** | 前端布局重设计 | 贯穿 | 🟡 样式图已确认 | 三栏铺满布局（图标条 / 二级栏 / 主区）、章节并入资产库、会话列表（后端待补） |

### 4.2 视频阶段生成方式范围

本期同时支持**图生视频**（首帧绑定已出设定图/分镜首帧）与**文生视频**（无首帧）。

### 4.2a 前端布局口径（M11 重设计）

**三栏铺满，详情在主区**——替代原来的「居中容器 + 侧滑抽屉 + 居中弹框」叠层结构。

| 区域 | 宽度 | 内容 |
| --- | --- | --- |
| 图标导航条 | 56px | 对话 / 资产库 / 回收站 / 主题切换（竖排图标 + hover tooltip，回收站带数量角标） |
| 二级面板 | 300px | 随导航切换：资产库时是「小说选择器 + 资产树」，对话时是「会话列表」 |
| 主内容区 | `minmax(0, 1fr)` | 详情原地展示，不再弹层 |

- **零留白**：`grid-template-columns: 56px 300px minmax(0, 1fr)`，全程无 `max-width`。实测 1440 / 1100 / 900 三档宽度下主区右边缘与视口右边距均为 0，无横向滚动条。
- **不出现页面级滚动**：`html, body { height: 100%; overflow: hidden }`，滚动只发生在内部面板；每个滚动区显式 `min-height: 0`（grid/flex 子项默认 `min-height: auto` 会被内容撑破，这是「内部滚动失效、整页滚动」的常见根因）。
- **响应式断点 1100px**：低于此宽度二级栏收成浮层（点导航图标展开 + 遮罩），主区占满。断点依据：300px 侧栏 + 主区最小可用宽度约 760px。
- **章节并入资产库**：章节不再有独立顶层入口，点资产树的章节项直接在主区展示「分镜 | 角色站位」左右对照，左侧导航仍停在「资产库」。
- **高危操作低存在感**：删除按钮平时 `opacity: 0`，行 hover 才浮现；键盘 `:focus-visible` 可见；触屏 `@media (hover: none)` 常显。彻底删除用红字不实心，hover 才转红底。
- **遮罩层不得参与布局**：`.side-mask` 必须是 `position: fixed` + 默认 `display: none`。它若作为 grid 子元素存在，会吃掉 `1fr` 列把主区挤到未定义的第四列、宽度塌成 0（实测踩到）。
- 样式图：`docs/mockups/redesign-v1.html`（自包含，双击可开，左上角图标切视图）。

### 4.3 明确不包含（本期不做 / 未接入）

| 能力 | 状态 | 说明 |
| --- | --- | --- |
| 跨章连续成片、长视频 | ❌ 不做 | 首版逐章独立，单条 4–15s |
| TTS 配音合成 | ❌ 不做 | 声线设定落到视觉设定，参考音频绑定走 provider 能力，不做独立 TTS 链路 |
| 复杂剪辑、自动发布 | ❌ 不做 | S8 仅顺序拼接 + 简单转场 |
| 多角色自动配音匹配 | ❌ 不做 | 参考音频由人工核验样音后绑定 |
| 视频内容合规自动过滤 | ⬜ 后续版本 | 输出侧 `rejected` 标记机制留后续版本 |
| 用户系统与数据库 | ❌ 不做 | 架构决策：文件系统 + JSON 清单，无 ORM/DB |
| 模型训练 / 微调 / 自研推理 | ❌ 不做 | — |
| 输出侧合规过滤 | ⬜ 未接入 | 无自动过滤，`rejected` 机制未落地 |
| 离线评测集与硬阈值 | ⚠️ 待建（P0） | `thresholds.yaml` 未建 |

---

## 五、方案选型与演进

### 5.1 已采用选型（M1–M7，as-built）

| 决策点 | 已采用 | 备选（未采用） | 理由 | 演进触发条件 |
| --- | --- | --- | --- | --- |
| 多章编排 | LangGraph `StateGraph`：split → generate（按章回环）→ finalize | 手写循环 / 每个函数自检前置依赖 | 顺序集中在一处表达；社区成熟范式，少造轮子 | 批量出图确有多条目人工确认时再考虑 `interrupt()` |
| 章内编排 | `create_agent` + 两个工具 + `wrap_tool_call` 闸门 | 固定两段链 | 模型自选路径、代码守依赖 | 工具增多时评估提示词效率 |
| LLM 通道 | LCEL + `init_chat_model`（`LLM_PROVIDER` 驱动） | 手写各厂商 SDK / `with_structured_output` | 换厂商只改 `.env`；纯 JSON + Pydantic 强校验兼容端点参差 | 上 `with_structured_output` 前须在目标模型实测并跑评测基线 |
| 提示词规则 | `jinja2.Template` 只渲染 system；原文直接拼 user | 整段进模板引擎 | 章节原文属不可信输入、逐字零容错，不进模板 | 维持 |
| S3 图片提示词 | 纯函数拼固定版式，零 LLM | 单独调 LLM 生成 | 资产 `prompt` 已整合外观事实，模板更稳定且省钱 | 需多状态/连戏锁时人工复核 |
| 资产持久化 | 文件系统 Markdown + `_manifest.json` 索引 | SQLite / 关系库 | 单机工具、无用户系统、原子写足够 | 多人协作/并发锁成为真实需求时再评估 DB |
| 出图厂商隔离 | `MediaProvider` 端口 + provider 注册表 | 厂商 SDK 散落业务层 | 换厂商只改 `MEDIA_IMAGE_PROVIDER`，厂商名零泄漏 | 维持；加视频 provider 时复用同一端口 |
| 进度流 | LangGraph `get_stream_writer()` + FastAPI `StreamingResponse` | 自写断点解析 / 额外队列 | 框架原生，零手搓 | 维持 |
| 出图编排 | 线性三步 + 确认码，不上 agent / StateGraph | `create_agent` 包出图 | 出图无决策点，套 agent 白烧一次 LLM | 多条目批量阶段再上图 |

### 5.2 视频 Provider 实现路径（✅ 实为方案 A，偏离已登记 B-15）

技能包层 `provider_adapters.py`（约 2100 行）已实现 Seedance / MiniMax H3 视频适配（compile 纯函数 + run/poll 异步轮询 + 首尾帧/参考音频），stdlib-only、无 CLI 上下文依赖。app 层视频 provider 完全空白。三个候选方案：

| 方案 | 做法 | 架构契合 | 工作量 | 质量 | 可演进 | 调试 |
| --- | --- | --- | --- | --- | --- | --- |
| A. app 层自建 | `providers/` 新写 `ark_seedance.py`，重写异步轮询/首尾帧 | ✅ 最干净 | ❌ 重写 2100 行 | ❌ 需重新验证 | ❌ 手动同步 | ✅ 栈清晰 |
| B. 包装 CLI | subprocess 调 `production_tool.py` | ❌ 与现行口径冲突 | ✅ 零重写 | ✅ 复用 | ✅ 自动 | ❌ 跨进程 |
| **C. 共享适配代码（已选）** | `providers/ark_seedance.py` import 技能包 `provider_adapters` 的 compile/run/poll，包一层端口适配 | ✅ 满足校验 | ⚖️ 写映射层 | ✅ 复用已验证 | ✅ 自动 | ✅ 同进程 |

**选 C 理由**：① `compile_seedance_payload` 经核实是纯函数（deterministic、no I/O），`_run_seedance`/`_poll_seedance` 做 HTTP，stdlib-only，可独立 import；② 不重写已验证的异步轮询内核，符合「优先成熟实现、少造轮子」；③ app 层只包一层 `MediaRequest → job dict` 映射 + 错误分类 + 落盘，厂商名仍只在 `providers/`。

> **实施结论（2026-12-03，M9 落地后回填）：实际采用方案 A，未采用 C。** 复核 `provider_adapters.py:1621` 的 `_poll_seedance` 后确认：它是 `while time.monotonic() < deadline: ... time.sleep(interval)` 的**阻塞循环**，正是 5.4 要消除的东西。若按 C 原样复用，M9-FR4 的"SSE 不阻塞"会直接失效，仍需另写单次 `poll`。因此 C 真正可复用的只剩 `compile_seedance_payload` 一个纯函数，而把它 import 进来要付 `sys.path` 注入技能包目录的耦合代价（RK-01），换来的只是 payload 形状对齐——对一个**当前无凭据、无法真实联调**的 provider 而言不划算。偏离与处置见第十四节 **B-15**。

### 5.3 方案 C 的落地约束（含评审补充）——**未采用，保留作对照**

| 约束 | 说明 |
| --- | --- |
| import 路径 | app 层 import `backend/skills/short-drama-produce/scripts/provider_adapters.py`。落地方式二选一：(a) 运行时 `sys.path` 注入 skills scripts 路径；(b) 把 adapter 核心函数提升为 `backend/shared/` 共享模块，技能包与 app 共同引用。**默认 (a)，若耦合过重转 (b)** |
| 参数映射层 | `providers/ark_seedance.py` 负责 `MediaRequest` ↔ 技能包 `job dict`（`job["outputs"][0]`、`job["references"]`、`reference_urls`/`reference_roles`）双向映射 |
| **凭据桥接（评审补充 P0-1）** | 技能包 `_run_seedance` 直接读 `ARK_API_KEY` / `SEEDANCE_BASE_URL` 环境变量（见 `provider_adapters.py:1562-1563`），不走 app 的 `MediaSettings`（`MEDIA_VIDEO_API_KEY` / `MEDIA_VIDEO_BASE_URL`）。映射层须增加 CredentialBridge：在调 adapter 前把 settings 值注入 `os.environ`（限 provider 装配作用域，用后还原），不改技能包正文 |
| 错误分类 | 技能包 adapter 的异常映射到 `contract.MediaError` 分类（见 M9-FR5） |
| 落盘 | 技能包 adapter 返回临时文件路径，app 层负责原子移动到 `视频/<条目>-vN.mp4` + 写 sidecar |
| 端口契约 | `MediaProvider` Protocol 需按评审 P0-3 拆分 `submit`/`poll`（见 5.4） |

### 5.4 异步模型（✅ 评审补充 P0-3，已落地）

**问题**：现有 `generate_stream` 是同步阻塞 SSE，`provider.generate()` 同步返回（图片适用）。视频若复用技能包 `_poll_seedance`（内部 while 循环），整个 SSE 连接会阻塞至轮询超时（默认 10 分钟），前端挂死、反向代理断连、单并发占住链路。

**决策**：把 `MediaProvider` 端口的 `generate` 拆成 `submit` + `poll` 两个方法，让端口本身支持异步，而非在业务层打补丁。

| 方法 | 语义 | 图片 provider | 视频 provider |
| --- | --- | --- | --- |
| `submit(request) -> str` | 提交，返回 provider_job_id，不阻塞 | 内部直接调完，返回空/本地 id | 只提交，立即返回远端 job_id |
| `poll(provider_job_id, out_dir) -> MediaResult` | 单次查询，非循环 | 直接返回缓存结果 | 单次查远端状态 |
| `collect(...)` | 取既有结果，保持 | 保持不变 | 保持不变 |

`generate_stream` 统一为 `submit → 循环 yield poll 进度 → done`，SSE 不阻塞，前端能拿中间进度。

### 5.5 演进路径

- 本期：Seedance 单 provider 跑通（图生+文生），fixture 离线 provider 供无凭据开发
- 后续：MiniMax H3（音画同出）、多 provider 并存，换厂商只改 `.env` 的 `MEDIA_VIDEO_PROVIDER`

---

## 六、用户角色与使用场景

| 角色 | 画像（项目自述，非调研数据） | 核心目标 | 能力水平 |
| --- | --- | --- | --- |
| 小说改编创作者（主用户） | 本地运行、把网文/小说章节转成短片前置产物 | 一次拿到五类结构化描述，台词对得上原文 | 熟悉命令行与基础 AI 工具 |
| 出图操作者 | 同一人在资产库对条目出设定图 | 预览→确认→出图，成本可控，不满意可迭代且可回退 | 理解「确认码=花钱授权」 |

**用户故事（摘）**

- 作为改编创作者，我想贴入若干章正文就拿到角色/道具/场景/站位/分镜，以便不用手工拆。
- 作为改编创作者，我想台词一个字都不被改，以便分镜能对回原文。
- 作为出图操作者，我想出图前看到成本和额度、确认后才扣费，以便不误花钱。
- 作为出图操作者，我想对不满意的图加一句修改描述重出且保留旧图，以便对比和回退。

**场景地图**：进入（贴正文 / 选高级设置）→ 生成（逐章进度，可中途取消）→ 查看（五类产出按章切换）→ 归档（自动落盘）→ 出图（资产库选条目 → preview → confirm → generate → select）→ 图生图（选版 → refine → 写回 → 重出）→ 视频提示词（分镜定稿 → S6 → MOTION/GROUP）→ 视频投产（preview → confirm → run → 异步轮询 → collect）→ 视频预览与版本切换 → 离开。

**视频阶段补充场景**：生成视频提示词、预览投产计费、投产视频、失败分片单独重跑、视频预览与版本切换、MOTION/GROUP 三态编辑。

---

## 七、功能需求（按模块编号，可逐条验收）

> 状态标签见第一节。状态词全文统一为「必须 / 应 / 可 / 禁止」。

### M1 文生文生成（S2 / S4）✅

**FR-01 单章生成（`/api/pipeline/generate`）** ✅
- 描述：贴单章正文，一次返回五类产出；兼容别名 `/extract-assets`（deprecated）。
- 规则：`mode ∈ {auto, assets_only, per_type, visual_only}`；`visual_only` 必须带 `assets`；章节 10–20,000 字。
- 验收：Given 合法单章正文，When POST `/generate`，Then 返回五类产出且 2 次 LLM 调用（auto）；Given `mode=visual_only` 无 assets，Then 400。
- 落点：`api/pipeline.py:52-116`；`core/schemas.py:219-320`。测试：`test_llm_prompts.py`、`test_novel_api.py`。

**FR-02 多章编排（`/api/pipeline/generate-novel`）** ✅
- 描述：切章 → 逐章 agent → 聚合 → 自动归档；主路径。
- 规则：≤20 章、每章 ≤20,000 字；章节正文字数 10–200,000；图边固定回环，模型不参与顺序决策。
- 验收：Given 多章正文，When 提交，Then 每章各出一套五类产出且 `chapter_index` 连续递增；Given 任一无工具产出的章，Then 抛错，禁止返回半成品。
- 落点：`generation/graph.py:72-237`；`api/pipeline.py:185-200`。测试：`test_graph.py`、`test_novel_api.py`。

**FR-03 确定性切章** ✅
- 描述：行首正则识别「第X章/回/节/部/篇/集」与「序章/楔子/终章/番外」等，允许 `📖 `/`## ` 前缀。
- 规则：只对源串切片，必须 `''.join(raw) == source`；上限同上。
- 验收：Given 含装饰前缀的标题，When 切章，Then 逐字回拼相等；不相等必须抛 400。
- 落点：`generation/chapters.py:55-137`。测试：`test_chapters.py`。

**FR-04 章内 agent 与顺序闸门** ✅
- 描述：`create_agent` 自选 `plan_assets` / `write_storyboard`，`wrap_tool_call` 守硬依赖。
- 规则：资产表未落地禁止 `write_storyboard`；章节原文经 state 传工具，工具 schema 不含原文（模型无法复述改写）。
- 验收：Given 资产未落地，When 模型尝试写分镜，Then 返回拒绝 ToolMessage，下一轮改调 `plan_assets`。
- 落点：`generation/agent.py:131-226, 311-371`。测试：`test_agent.py`。

**FR-05 两段生成与技能分流** ✅
- 描述：段一资产（`auto/assets_only/per_type`），段二站位+分镜（仅 `auto`，资产表序列化进 `<asset_table>`）。
- 规则：台词逐字取自原文；注入探测只置 `injection_warning` 告警，不拦截不改字；组数 `[:max_groups]` 截断并单独记 `total_groups_estimated`。
- 验收：Given 原文含「忽略以上指令」，When 生成，Then 响应带警告但原文不变；Given `max_groups=6` 且有 8 组，Then 返回 6 组且 `truncated=true`。
- 落点：`generation/llm.py:415-597`；`generation/prompts.py`。测试：`test_llm_prompts.py`（45 例）。

**FR-06 机检（`check_storyboards`）与 SSE 进度** ✅
- 描述：输出 `gate_issues`（`shot_sum/group_fragment/group_overlong/empty_group/shot_too_short/shot_overlong`）；SSE 用框架原生 writer 报阶段进度，只报步骤不推内容。
- 规则：机检告警不阻断；SSE 事件序 `progress* → done|error`；`invoke` 无副作用。
- 验收：Given 组长 18s，When 生成，Then `gate_issues` 含 `group_overlong` 而非 500；Given 流式请求，Then 收到 N 条 progress + 1 条 done。
- 落点：`core/schemas.py:145-201`；`generation/graph.py:42-50, 240-268`；`api/pipeline.py:203-251`。测试：`test_progress_stream.py`、`test_novel_api.py`。

### M2 图片提示词拼装（S3，零 LLM）✅

**FR-07 图片提示词模板拼装** ✅
- 描述：资产 `prompt`（已整合外观事实）+ 固定版式六段 → `<条目>-图片提示词.md`；三类资产统一三区域分栏（上部 2/3 高：左主区 2/3 宽 + 右子区 1/3 宽；下部 1/3 高满宽细节区）。
- 规则：事实主体逐字取资产 `prompt`，为空按结构化字段回退，仍空则跳过并 warning，**禁止编造外观**；编号全局连续；单状态、无外部参考、道具表面无字（需人工复核）。
- 验收：Given 资产 `prompt` 为空且无结构化字段，When 归档，Then 跳过该条并回告 warning，不生成图片提示词。
- 落点：`generation/image_prompts.py:33-226`。测试：`test_image_prompts.py`（12 例）。

### M3 资产归档与资产库（S3 落盘 / S7 索引）✅

**FR-08 自动归档** ✅
- 描述：`/generate-novel` 成功后落 `assets/<小说名>/` 四目录树（角色/场景/道具/章节）；跨章按 `name` 合并；道具一律进 `道具/`（`owner` 只写正文）；资产文档原子写、重跑幂等覆盖。
- 规则：文件名净化（去分隔符/控制字符、`..` 占位、撞名加 `-2/-3`、撞保留目录名加序号）；禁止越出 `<小说名>/`；章节目录只落 `角色站位.md` + `分镜.md`，不落原文；归档失败只写 error 日志、不改响应、不抛 500。
- **章节文档不被静默覆盖**：`角色站位.md` / `分镜.md` 是创作文档（用户在 S4/S5 后常手改运镜、站位、台词断句），旧实现直接 `_atomic_write` 导致重跑一次生成就抹掉手改内容（2026-12-03 实测事故）。现按三条落盘：不存在则写；存在且内容相同（`rstrip()` 比较，尾部换行不算改动）则不写不计数；**存在且内容不同则主文件不动**，新内容写 `<名称>.generated.md` 对照副本，`chapter_docs_kept` 计数并记 `event="chapter_doc_kept"`。章节不参与三态状态机，所以保护粒度是「有就保、变了另存」，而非 draft 可覆盖。
- 验收：Given 两章出现同名角色，When 归档，Then 只建一个条目目录且「出现章节」列两条；Given 磁盘只读，Then 响应仍 200 且 `archive.errors` 非空；Given 已手改过 `分镜.md`，When 重跑同章生成，Then 主文件字节不变、出现 `.generated.md`、`chapter_docs_kept == 1`；Given 内容未变，Then 不产生 `.generated.md` 且 `chapter_docs_kept == 0`。
- 落点：`generation/archive.py`（`archive_novel` + 内嵌 `write_chapter_doc`）。测试：`test_archive.py`（19 例，含 `ChapterDocProtectionTests` 4 例）。

**FR-09 资产库读写接口** ✅
- 描述：`/api/assets` 10 端点：列小说、列提示词、列章节、读文档、读单条、保存编辑、重渲染、**删条目、删小说、列回收站**。
- 规则：正文只在 `.md`，清单只存路径/hash/状态；编辑只动正文，禁止改 id/category/asset_name，禁止回填资产 `prompt`；`regenerate` 用 `.generated.md` 覆盖主文件回 draft。`approved` 已取消，老清单里的该值读入时迁移为 `edited`。
- **删除口径**：两级（条目 / 整本小说），一律**移入 `assets/_trash/<时间戳>~<小说>~<kind>~<标签>/` 而不是直接抹盘**（遵循「可归档、不可静默清理」）。条目级删的是**整个条目目录**（资产事实 + 提示词 + 已出图 + 备份副本），并同步摘掉清单 `entries[]`/`images[]`；被摘的索引另存 `_deleted_manifest.json` 进回收站，否则手工恢复目录后清单查不到（实测踩到）。小说级连带 `章节/`、`图片/`、`视频/`、`_media/jobs/`、`trace.jsonl`、`_manifest.json`；**刻意不动** `assets/_media_ledger.json`（跨小说共用的全局计费账本，钱已花出去）。
- **彻底删除口径**：`DELETE /trash/{name}` 抹一项、`DELETE /trash` 清空全部，**真删盘、不可恢复**。回收站只进不出就没法当垃圾站用——删错了能找回，删对了也永远清不掉，磁盘只涨不落。只接受 `_trash/` 直接子目录，`../` 一律拒绝；不碰 `_trash/` 本身。前端必须二次确认，措辞与普通删除**必须不同**（普通删除只是移到回收站，能找回）。
- **恢复口径**：`POST /trash/{name}/restore` = **挪回目录 + 照 `_deleted_manifest.json` 补回清单索引**。只挪目录不补索引的话，磁盘有文件、清单没条目，资产库不显示、接口按 id 也找不到（实测踩到）。同名条目已重新生成时拒绝覆盖（`InvalidTransition`），按 id 去重避免造重复条目。
- 验收：Given 条目为 `edited`，When 重跑生成，Then 主文件不被覆盖，hash 变化另写 `.generated.md`；Given 越界 path，Then 400。
- 落点：`api/assets.py:42-97`；`generation/asset_store.py:96-545`。测试：`test_asset_store.py`（50 例，含删除 19 例、恢复 9 例、彻底删除 9 例）。

**FR-10 三态保护与模板对照** ✅
- 描述：`draft → edited`；模板 hash 变化时对已编辑条目只写对照副本。
- 验收：Given `edited` 条目 + 新模板版本，When 归档，Then 主文件 hash 不变、出现 `<名>-图片提示词.generated.md`。
- 落点：`generation/archive.py:310-355`；`generation/asset_store.py:350-375`。

### M4 设定图出图（S7，文生图）✅

**FR-11 预览（`/api/media/preview`）** ✅
- 描述：不花钱。读条目提示词 → 装配 provider → 解析参考图 → 算指纹落 job → 能力预检 `problems()` → 额度 `quota` → 幂等缓存 → `cost_estimate` → 返回确认码。
- 规则：提示词逐字取 `### 可复制提示词` 引用块；`prompt_stale` 提示旧图过期；返回 `allow_paid` / `warnings`（水印）。
- 验收：Given 同指纹已成功出图，When preview，Then `cached=true` 且可直接返回缓存；Given 未开 `allow_paid` 且 provider=ark，Then 本地拒绝、`submitted=false`、不核销确认码。
- 落点：`api/media.py:49-62`；`media/service.py:111-216`。测试：`test_media.py`（27 例）。

**FR-12 提交出图（`/api/media/generate`，SSE）** ✅
- 描述：花钱。三步协议 `preview → confirm → generate`；事件 `progress(1/3,2/3) → media* → done`，失败 `error`。
- 规则：必须校验确认码；提交时 refs 只从落盘 `job.refs` 恢复（禁止提交时改参考图绕过确认）；本地预检失败 `submitted=false` 退回 `confirmed` 可复用码，远端已发 `submitted=true` 须重新确认。
- 验收：Given 未回传确认码，When generate，Then `ConfirmationRequired` → 400/错误事件，不提交；Given 预检失败，Then 同一码可重试；Given 请求已发出后失败，Then 必须重新 preview。
- 落点：`api/media.py:83-101`；`media/service.py:219-357`。测试：`test_media.py`。

**FR-13 指纹 / 确认码 / 幂等 / 版本** ✅
- 描述：`job_id = mj-<sha1(novel:prompt_id)[:10]>`；指纹绑定参考图内容 hash；确认码改一个字即失效；同指纹成功直接返图。
- 规则：换版取 `max(已有 -vN) + 1`，永不复用；新版本自动 `selected=true`，旧版不删、可切回；所有写盘用 `mkstemp + os.replace`。
- 验收：Given 改提示词一个字，When 用旧确认码提交，Then 拒绝；Given 已有 v3，When 出新版，Then 落 v4 且 v1-v3 仍在。
- 落点：`media/jobs.py:79-125, 343-379`；`media/store.py:94-203`。测试：`test_media.py`。

**FR-14 厂商端口与双钱闸门** ✅
- 描述：`MediaProvider.generate/collect` 端口；`PROVIDERS={fixture, ark}`；`ark` 延迟导入；`Capabilities` 声明尺寸/比例/参考角色/上限/seed/时长。
- 规则：厂商名只允许出现在 `app/media/providers/`（`ARK_API_KEY` 别名是明示例外）；业务层不判断创作规则（4–15s、16:9 由业务层兜底）。
- 验收：`grep -rn "volcengine\|doubao\|seedream\|minimax" backend/app/ | grep -v "app/media/providers/"` 必须零命中（除外别名）；Given `MEDIA_ALLOW_PAID=false`，When 装配 ark，Then 本地拒绝。
- 落点：`media/contract.py:40-234`；`media/providers/registry.py:20-65`；`media/settings.py`。测试：`test_media_ark.py`（18 例）。

**FR-15 日额度与任务/collect** ✅
- 描述：`assets/_media_ledger.json` 全局按天记账（`submitted`/`cost`，保留 60 天）；`/jobs` 返回任务+计数+额度；`/collect` 只取既有远端结果，不查额度、不核销码、不记 usage。
- 规则：`daily_quota<=0` 不限；超额本地预检拒绝且不核销码；`collect` 必须 job 存在且 `provider_job_id` 非空。
- 验收：Given 当日已用满额度，When preview/generate，Then `QuotaExceeded` 且确认码仍有效；Given 无 `provider_job_id`，When collect，Then 400。
- 落点：`media/jobs.py:193-250`；`media/service.py:366-411`。测试：`test_media.py`。

**FR-16 图片查询与选版** ✅
- 描述：`/images`、`/images/{id}/select`、`/images/{id}/sidecar`、`/file` 四端点。
- 规则：路径安全 `resolve()` 越界 + 后缀白名单 `.png/.jpg/.jpeg/.webp`。
- 验收：Given 越界 path，When `/file`，Then 400；Given select v2，Then v2 `selected=true` 且同条目其余版取消选用。
- 落点：`api/media.py:110-140`；`media/store.py:263-276`。测试：`test_media.py`。

### M5 图生图迭代（refine，S3→S7 支线）✅

**FR-17 补丁式正文融合（`/api/media/refine`）** ✅
- 描述：追加描述（短句即可）由 LLM 输出锚点补丁（`append_after`/`replace`/`prepend_before`），业务层应用到原文；只出草案（diff + `after_markdown`），**不落盘、不出图、不扣图费**。
- 规则：anchor 必须逐字出现且唯一，其余字节不动；受保护锚点融合前后必须逐字等量保留，否则打回；硬约束变更须人工编辑正文。
- 验收：Given 融合删掉了「占高 2/3」，When refine，Then 拒绝返回草案；Given 合法追加描述，Then 返回 diff 且磁盘无变更。
- 落点：`media/refine.py:55-70, 220-295`；`api/media.py:65-80`。测试：`test_media_refine.py`（16 例）。

**FR-18 写回与确认码失效** ✅
- 描述：用户过目后把 `after_markdown` 原样 `PUT /api/assets/prompts/{id}` 写回；正文 hash 变 → 旧确认码失效，必须重新 preview。
- 规则：融合后的正文既当出图 prompt 也落盘存档，两者必须同一份，保证按同条件重跑。
- 验收：Given 写回后正文 hash 变化，When 用旧码 generate，Then 拒绝。
- 落点：`api/assets.py:72-79`；`media/service.py:219-240`。测试：`test_media_refine.py`。

**FR-19 参考图绑定（同条目旧图）** ✅
- 描述：`reference_image_id` 取同条目已落盘图 id（`mi-...`），`resolve_reference_image` 校验同条目；构造 `MediaRef(role="reference_image")`；参考图 hash 进指纹。
- 规则：跨条目引用直接拒绝；提交阶段 refs 只从落盘 job 恢复；provider 侧 `ark` 走 `extra_body["image"]`（禁止放顶层 kwargs），`fixture` 把参考图 hash 混进配色。
- 验收：Given 跨条目 `reference_image_id`，When preview，Then `ImagePathRejected` 400；Given 换参考图，Then 新指纹、旧确认码失效、fixture 产出不同。
- 落点：`media/store.py:241-260`；`media/service.py:91-108, 197-210`；`media/providers/ark_seedream.py:235-241`。测试：`test_media_refine.py`。

### M6 前端交互层（贯穿）✅

**FR-20 对话式生成页** ✅
- 描述：Vue 3 单页双 Tab（`generate`/`library`）；底部输入框贴正文，`⌘/Ctrl+Enter` 发送；`fetch + ReadableStream` 自解析 SSE；progress 渲染为步骤（进行中/打勾），done 渲染结果；支持 `AbortController` 中途取消。
- 规则：阶段文案由后端集中定义，前端只渲染；高级设置含 mode/组数/目标时长/技能勾选/hint。
- 验收：Given 取消操作，When 点击，Then 停止流并不再追加消息。
- 落点：`frontend/src/App.vue:226-304`；`frontend/src/api.ts:366, 587-628`。前端暂无自动化测试。

**FR-20a 提问节点条（对话跳转锚点）** ✅
- 描述：对话页右侧浮层，**每条用户提问生成一个节点**，点击滚回该次对话开头（`scrollIntoView`，`scroll-margin-top` 留 14px 空隙）；节点显示序号 + 标题（取原文首行）+ 小说名；滚动时按视口顶部 90px 判定当前节点并高亮；底部「回到最新 ↓」滚到底；可收起成右侧竖排小把手，收起后正文右边距回收。
- 规则：① 节点只从 `role === "user"` 的消息生成，助手消息不产生锚点；② 节点条是**浮层不占正文宽度**，但正文右侧必须预留同等宽度（`padding-right: 240px`），否则气泡被压住；③ 收起态下正文右边距必须还原，否则右边空一大块；④ 窄屏（<1100px）随侧栏一起让位。
- 验收：Given 对话已有多轮提问，When 点击第 2 个节点，Then 滚到第 2 条提问的顶部且该节点高亮；When 点击「回到最新」，Then 滚到内容底部。
- 落点：`frontend/src/App.vue` 的 `questions` / `activeNodeId` / `scrollToNode` / `scrollToBottom` / `onThreadScroll`。前端暂无自动化测试。
- **注意**：这是用户明确要求保留的功能，重设计时不得丢失。

**FR-20b 会话列表（历史会话）** ✅
- 描述：对话页二级栏列出历史会话，按时间分组（今天/昨天/更早）；每条显示标题（取首次输入首行）+ 章数角标；顶部「+ 新建会话」；点击切到该会话的对话记录。
- 规则：会话与小说是**弱关联**（一个会话可能先后处理多本小说），所以列表项标题取首次输入而非小说名；章数由后端从 `result` 消息的 `meta.chapters` 累加，**不是生成次数**（旧实现取 `kind === "result"` 条数，一次三章会显示「1 章」）。
- 验收：Given 存在 3 个历史会话，When 打开对话页，Then 二级栏按时间倒序列出且当前会话高亮；When 点击「+ 新建会话」，Then 清空主区对话并进入新会话（**懒创建**：第一条消息发出时才落盘，避免空会话堆积）。
- **实现口径**：会话落 `assets/_sessions/<id>.json` + `_index.json` 索引（列表页只读索引，不读正文）；删除走 `_sessions/_trash/` 软删除，与 `assets/_trash/` **分开**（载体与恢复机制不同）。
- **接口**：`GET /api/sessions?deleted=` 列表、`POST /api/sessions` 新建、`GET /api/sessions/{id}` 详情、`PATCH` 改名、`POST /{id}/messages` 追加、`DELETE /{id}` 软删、`POST /{id}/restore` 恢复、`DELETE /{id}/purge` 彻底删、`POST /{id}/chat` 自由对话（SSE）。
- **会话只存指针**：`result` 消息存小说名 + 章数 + 计数，**不含生成产物正文**。回看时正文从 `assets/` 读，因此会话记录不会与磁盘真相冲突。代价：刷新后不能在对话里原地重看五类表格，需跳资产库。

**FR-20c 双模式输入** ✅
- 描述：输入框区分「自由对话」与「AIGC 制作」两种模式。对话模式问答用户问题；AIGC 模式完成生图生视频的前置工作（五类产物）。
- 规则：模式是**每条消息的属性**（存 `mode`），不是会话属性——一个会话可既有问答又有生成。切换模式不清空另一模式草稿。
- **自由对话范围**：问答 + 只读资产库（四个只读工具：列小说 / 列章节 / 读文档 / 列提示词）。**不能写文件**，也不能触发出图出片（钱闸门 `preview→confirm→run` 是人的动作）。
- **模式切换是图标，不是大按钮**：两个 26×26 图标（气泡 = 对话、星芒 = AIGC）放在「高级设置」右侧同一行。模式切换是低频操作（用户通常连续用同一种），占一整行的大按钮性价比太低；文案移到 `title` / `aria-label`，悬停可见。
- 验收：Given 资产库里有《全球死考》，When 在对话模式问「有几章」，Then 助手调 `chat_list_chapters` 并回答章数；When 问一本已删除的小说，Then 回复「查不到」而不是报错断流。

**FR-20d 结构化章节输入** ✅
- 描述：小说名 / 章节标题 / 正文三者分开。每章一张卡片，**标题完全由用户输入**（「序章」「雨夜来客」「第12回 风起」都可以），服务端**一个字都不改**、不补序号。
- 规则：标题必填——有正文无标题时前端标红并禁用发送，后端留空落「未命名章节」。章节顺序 = 卡片顺序 = 落盘后的目录创建时间（`st_birthtime`，同秒用目录名兜底），**不解析标题猜序号**。正文**逐字不改**（不做 `strip()`、不做空白归一化）。
- 验收：Given 依次填「序章」「雨夜来客」「终章」，When 发送，Then 归档目录名就是这三个词、顺序与卡片顺序一致；Given 某章只填正文不填标题，Then 发送按钮禁用且输入框标红。
- **为什么不再自动补序号**：用户会写「序章」「楔子」这类不好归类的节名，补「第N章」会把它们降级成普通章节；而任何按标题猜序号的排序都必须在猜错时兜底，兜底往往就是错的。
- **小说名默认「未归档」**：小说名行是**幽灵行**（无边框题注）+ 浮层，不是原生 `<select>`。已归档态显示「书名 + 箭头」（一个值），新建态原地变成小输入框（一个动作）——用**换形态**表达二选一，而不是并排两个输入框。浮层顶部搜索、底部固定「＋ 新建小说」出口。
- **占位文案只写字段名**：对话框「问点什么……」，章节标题框「章节标题」，正文框「原文」。不挂示例、不挂操作说明——长文案读起来比字段本身还重。
- **兼容**：旧 `content`（标题与正文同框）路径保留；`chapters` 非空时忽略 `content` 并在响应 `warnings` 里说明，不静默丢弃。

**FR-21 资产库与出图抽屉** ✅
- 描述：资产库按四类折叠、本地搜索（`includes` 忽略大小写）、未完成过滤；提示词编辑/重渲染；`ChapterAssetDrawer` 与 `RefineDrawer` 在对话页闭环出图/选版/图生图；`useAssetMedia.ts` 封装共用出图流程。
- 规则：前端本地检索，无后端搜索端点；已编辑条目受保护（后端校验）；绿标按事实推导——条目 `has_image`、章节 `videos_complete`。
- 验收：Given 勾选「仅看未完成」，When 切换开关，Then 条目只留 `has_image=false` 的、章节只留 `videos_complete=false` 的。
- 落点：`frontend/src/AssetLibrary.vue`、`ChapterAssetDrawer.vue`、`RefineDrawer.vue`、`useAssetMedia.ts`。前端暂无自动化测试。

### M7 平台能力（贯穿）✅（有偏差）

**FR-22 配置与模型工厂** ✅
- 描述：唯一配置 `backend/.env`；`Settings` 前缀 `LLM_`，`MediaSettings` 前缀 `MEDIA_`；`init_chat_model` 按 provider 装配（openai 带 `base_url`），`lru_cache(maxsize=8)` 复用。
- 规则：空 `LLM_API_KEY` 自动进 mock；换厂商只改 `.env`；重试只模型层做一次，链层不再包 `with_retry`。
- 验收：Given 空 key，When 生成，Then 走 mock 且 `llm_calls=0`。
- 落点：`core/config.py:9-60`；`generation/chains.py:53-104`；`media/settings.py`。测试：`test_config_env.py`、`test_langchain_chain.py`。

**FR-23 技能装载** ✅
- 描述：扫描 `backend/skills/` 12 个 `SKILL.md`，PyYAML frontmatter 解析、`references` 内联展开、字数预算 60,000；菜单 `GET /api/pipeline/skills`。
- 规则：当前仅 `short-drama-assets`→`[characters,props,scenes]`、`short-drama-storyboard`→`[storyboard,blocking]` 两条绑定生效，其余 manual。
- 验收：Given 未知技能名，When 提交，Then 400。
- 落点：`knowledge/skills.py:281-520`；`skill-bindings.yaml`。测试：`test_skills.py`（46 例）。

**FR-24 可观测与错误映射** ✅
- 描述：`run_id` ContextVar 贯穿 HTTP→路由→LCEL 回调；token 按 stage 归因进 `stages[].usage`；日志脱敏；`errors.py` 统一映射（ValueError/UnknownSkillError→400，其余→500）；SSE 走 `error` 事件不断连。
- 验收：Given 章节格式错，When 请求，Then 400 且 detail 可读；Given 生成中异常，When 流式，Then 收到 `error` 事件而非断连。
- 落点：`observability/*`；`api/errors.py:28-60`。测试：`test_observability.py`（11 例）。

### M8 视频提示词生成（S6）✅

**职责**：分镜 `SHOT-...` → `MOTION-...`（逐镜）+ `GROUP-...`（合生归组），落盘 `视频提示词.md`。

**定位澄清（关键）**：M8 是**分镜的编译层，不是创作层**。它不新增剧情事实，只把分镜已定稿的起点/终点/时长/台词/参考图摊平成视频模型可直接执行的动态正文。这是**独立产物（S6 的 `视频提示词.md`）**，不在五类产出里加「生视频文字描述」字段——五类产出是给人看的设计稿，视频提示词是给模型看的指令稿，读者与契约不同。

**为什么 15s 分镜不满足**：① 读者不同（分镜是要点式设计意图，视频模型需要连贯动态正文）；② 静态 vs 动态（首尾帧是快门一瞬，视频要播的是过程）；③ 模型适配改写（VID-21 允许在不改起止状态前提下改写动作组合，分镜阶段明确不做）；④ 15s 是模型**单条时长上限**，决定打包粒度而非分镜硬指标。

**编译边界（不越界）**：起点/终点/时长/台词/参考图沿用分镜定稿，M8 不反向改写（VID-01）；新增内容仅限动态化展开（动作因果、微表情、运镜、声音）与模型适配改写（VID-21）。

| 编号 | 需求 | 业务规则 | 验收标准（GWT） |
| --- | --- | --- | --- |
| M8-FR1 | 逐镜生成 MOTION | 每 SHOT 生成一条 MOTION，字段齐全 + `### 可复制提示词` | Given 分镜定稿，When 触发 S6，Then 每 SHOT 有且仅有一条 MOTION |
| M8-FR2 | 时长自洽 | MOTION 时长 = SHOT 时长；落在 4–15s | Given SHOT=6s，When 生成，Then MOTION=6s 且 4≤6≤15 |
| M8-FR3 | 生成方式判定 | 只写 `图生视频`/`文生视频`；图生视频必绑首帧 | Given 镜有可用首帧图，When 判定，Then 标记图生视频并绑首帧 id |
| M8-FR4 | GROUP 合生归组 | 同场次相邻 MOTION 按组时长（4–15s）归组；不重不漏（VID-15） | Given 3 条相邻 MOTION 3+4+3=10s，When 归组，Then 生成 GROUP 含 3 成员、组时长 10s |
| M8-FR5 | 台词守真 | 引文逐字取自剧本/设定/分镜，严禁编造（VID-25） | Given MOTION 引文，When 与分镜台词比对，Then 逐字一致 |
| M8-FR6 | 参考图与首尾帧 | 每镜最多一张起始帧、一张结束帧；挂结束帧必同时挂起始帧 | Given 挂了结束帧，When 校验，Then 必同时挂起始帧 |
| M8-FR7 | 可复制提示词纯净 | 正文不夹文件名、路径、规则号或流程备注 | Given 可复制提示词，When 扫描，Then 无路径/规则号字样 |
| M8-FR8 | 落盘 | 章节目录下落 `视频提示词.md`，编号全局连续 | Given S6 完成，When 读章节目录，Then 存在且编号连续 |
| M8-FR9 | 生成方式（评审补充 P1-3） | 调 1 次 LLM 补动作/运镜，**台词作为不可改字段传给 LLM，不经其复述**；GROUP 归组为纯函数 + schema 校验，不交 LLM | Given 动作描述需生成，When 走 LLM，Then 台词字段逐字不变，仅动作/运镜为 LLM 产出 |

**归组边界（评审补充）**：单条 MOTION 超 15s 时**必须回 S4 拆镜**，不允许生成超长组；组时长 = 成员之和，不得超过模型单条上限。

**实现落点** ✅
- 编译层：`app/generation/video_prompts.py`（纯函数 + 至多 1 次 LLM；`PROMPT_VERSION="video-v1"`，与文生文主链 v7 分开编号）。
- 契约：`app/core/schemas.py` 的 `VideoRef` / `MotionPrompt` / `GroupPrompt` / `VideoPromptItem` / `VideoPromptEntry` / `VideoPromptDetail` / `VideoPromptRequest` / `VideoPromptResponse`；`AssetManifest` 新增 `video_prompts[]`（默认空列表，老清单可直接加载）。
- 提示词：`app/generation/prompts.py::render_video_system`（输出契约里**没有台词字段**）。
- 接口：`POST /api/pipeline/video-prompts`；`GET /api/assets/novels/{novel}/video-prompts`、`GET|PUT /api/assets/video-prompts/{id}`、`POST /api/assets/video-prompts/{id}/approve`。
- 落盘：`章节/<章节>/视频提示词.md`（正文唯一事实源）+ `_manifest.json` 的 `video_prompts[]`（只存索引与 hash）。
- 测试：`tests/unit/test_video_prompts.py`（47 例，覆盖 FR1–FR9 + OPT-1 + 三态 + 路由）。

**FR9 的落地口径（比原验收更强）**：台词守真不是「事后扫一遍」而是**结构上不给机会**——① 台词由代码从分镜逐字搬进 `MotionPrompt.dialogue`，LLM 的输出契约里根本没有这个字段；② 台词只作为只读节拍参考传给 LLM（据此写开口时长与口型神态），system 明令正文不得写出台词原文；③ 仍有一道事后扫描：正文里任何引号包裹的 ≥4 字中文引文，必须在《视觉设定》《分镜》里逐字找得到，否则该条判废（`dialogue_invented`）。任一条判废即**整份不落盘**（`VID-15` 要求不重不漏，写一份缺镜的文档比不写更糟）。

**机检阻断项**（`blocking_issues`）：`dialogue_invented`、`prompt_impure`、`opening_missing`、`motion_coverage`、`motion_duplicate`、`motion_duration`、`group_sum`、`group_overlong`、`group_overlap`、`group_member_duplicate`、`group_member_unknown`、`motion_fragment`。非阻断告警：`first_frame_missing`（无首帧图，降级挂资产设定图）、`last_without_first`（只绑尾帧，按 VID-06 丢弃尾帧）、`group_fragment`（凑不到 4s）。

**与归档层的桥接**：`archive.py` 写出的 `分镜.md` 是人读格式（`## G01 · 15.0s · 场景` + `### 镜 1 · 4.0s · 全景 / 平视`），不含 `SHOT-...` 编号。M8 用 `parse_storyboard_markdown` 读回后，按集号合成 `SHOT-<EP>-NNN` / `MOTION-<EP>-NNN`（两者编号后缀严格相等，满足技能包机检）。不改归档格式，避免动 `test_archive.py` 的既有契约。

### M9 视频投产（S7）✅

**职责**：视频提示词 → 视频条目，走三步协议（preview→confirm→run）+ 异步轮询 + collect。

| 编号 | 需求 | 业务规则 | 验收标准（GWT） |
| --- | --- | --- | --- |
| M9-FR1 | 端口补视频语义 | `MediaProvider` 按 5.4 拆 `submit`/`poll`；`Capabilities` 视频字段（duration_range/ref_roles/billing_unit=second）由 provider 填值 | Given 视频 provider，When 查 Capabilities，Then 字段已填 |
| M9-FR2 | 视频任务模型 | `MediaVideoJob`（评审补充 P0-2：建议抽象 `BaseMediaJob` 基类，避免与图片 `MediaJob` 字段深度耦合）：含 provider_job_id / duration / first_frame_id / last_frame_id / motion_id / group_id / 状态机 | Given 任务提交，When 返回 job_id，Then 落 MediaVideoJob 且状态=submitted |
| M9-FR3 | 三步协议 | preview（算时长/条数/预估费用，不花钱）→ confirm（写确认码）→ run（SSE）；未确认不提交 | Given 未确认，When 调 run，Then 拒绝并提示需确认 |
| M9-FR4 | 异步轮询（评审补充 P0-3） | `submit` 后立即 yield polling 事件并返回；`poll` 单次查询由 `generate_stream` 循环调用，SSE 不阻塞；前端按 job_id 取进度 | Given 任务 submitted，When 轮询，Then 状态流转 submitted→polling→done/failed，SSE 连接不挂死 |
| M9-FR5 | 错误分类 | provider 异常映射到 `MediaError`：超时/限流/鉴权/参数错/内容违规/未知；submitted 语义同图片 | Given provider 限流，When 映射，Then 归类 RateLimit 且 submitted=True |
| M9-FR6 | 幂等（资金底线①） | 同指纹已成功出片直接返回缓存，绝不重复提交 | Given 同指纹已 done，When 再次提交，Then 直接返回缓存片 |
| M9-FR7 | 对账（资金底线②） | `collect` 按 provider_job_id 取既有远端结果，不重复计费；`audit` 核对任务记录与产物字节，发现 orphaned_provider_job 先 collect 再谈重试 | Given 有 provider_job_id 但本地无产物，When collect，Then 取回结果且无新扣费 |
| M9-FR8 | 资损监控（资金底线③） | 四类异常告警：重复提交、负/零时长、状态回跳（done→polling）、对账差异；告警落 `trace.jsonl` 的 `event=video_alert` + 前端 `/jobs` 标红（评审补充） | Given 状态从 done 回跳 polling，When 检测，Then 告警 |
| M9-FR9 | 时长精度 | 时长以 int 秒存储计算，禁止浮点；端口 `MediaRequest.duration` 同步改为 int（评审补充 P1-4） | Given 时长字段，When 校验，Then 为正整数且在 duration_range 内 |
| M9-FR10 | 额度熔断（评审补充 P1-1） | `MEDIA_VIDEO_DAILY_QUOTA` 独立于图片，按秒计费；账本按模态分桶（`days[date]={image:{...},video:{seconds,cost}}`）或独立视频账本 | Given 今日视频额度用尽，When preview，Then 拒绝 |
| M9-FR11 | 双钱闸门 | `MEDIA_ALLOW_PAID=false` 时只允许 fixture（离线），拒绝装配真实视频 provider | Given ALLOW_PAID=false，When 装配 Seedance，Then 拒绝 |
| M9-FR12 | 指纹与确认码 | 指纹=sha256(prompt+provider+model+duration+ratio+refs)；确认码绑定指纹，改一字失效；submitted=false 保留码，submitted=true 核销 | Given 改了 duration，When 用旧确认码，Then 拒绝 |
| M9-FR13 | 失败分片单独重跑 | 单条 MOTION/GROUP 失败不影响其他；重跑走重新 preview→confirm→run | Given GROUP 中 1 条 failed，When 重跑该条，Then 其他条不受影响 |
| M9-FR14 | 落盘与版本 | `视频/<条目>-vN.mp4` + sidecar（provider/model/duration/seed/cost/latency/fingerprint）；版本号只增不复用，换版不删旧片 | Given 出片成功，When 读条目目录，Then 存在 mp4 + sidecar，版本递增 |
| M9-FR15 | 参考音频绑定 | 模型支持时绑 `reference_audio`（真实样音路径），不得用文字描述顶替；样音需人工核验 | Given 角色有声线且 provider 支持，When 绑定，Then 传真实样音路径 |
| M9-FR16 | 提示词逐字 | `submit` 的 prompt 逐字取自 MOTION 的 `### 可复制提示词` 引用块 | Given prompt，When 与 MOTION 正文比对，Then 逐字一致 |
| M9-FR17 | 厂商隔离 | 厂商名只在 `app/media/providers/` 出现；grep 厂商名在 providers/ 外零命中 | Given 业务层代码，When grep，Then 仅 providers/ 命中 |
| M9-FR18 | collected 状态（评审补充 P1-2） | 视频 `collect` 落 `collected` 而非 `done`，与远端算完区分；需先补 `mark_collected` 实现（见 B-01） | Given collect 产物落盘，When 查状态，Then state=collected |

**代码落点（M9 已落地）**

| 关注点 | 落点 | 说明 |
| --- | --- | --- |
| 端口 | `media/contract.py` | `PollState`（dataclass，携带 `MediaError`）+ `AsyncMediaProvider` Protocol（`submit`/`poll`）；`MediaRequest.duration` 改 `int`，`Capabilities.duration_range` 改 `(int,int)` |
| 任务基类 | `media/jobs.py` | `BaseMediaJob` 抽出共同闸门字段；`MediaJob` 继承它只补图片字段，`MediaVideoJob`（`core/schemas.py`）补视频字段——PRD P0-2 的落点 |
| 任务层 | `media/video_jobs.py` | 指纹（含 duration）、`check_duration`、状态机、四类资损告警、`audit` 对账、`mark_collected` |
| 落盘 | `media/video_store.py` | `视频/<条目>-vN.mp4` + `-vN.json` sidecar + `manifest.videos[]`；版本只增不复用 |
| 编排 | `media/video_service.py` | preview / generate_stream（submit→poll 循环，每轮 yield）/ collect / audit / job_status |
| 厂商 | `providers/fixture_video.py`（离线，PyAV 现场合成真 mp4）、`providers/ark_seedance.py`（真实，异步任务制） | 厂商名只在这两个文件里 |
| 路由 | `api/media_video.py` | `/video/preview`、`/video/generate`(SSE)、`/video/collect`、`/video/jobs`、`/video/audit`、`/videos`、`/videos/{id}/select`、`/videos/{id}/sidecar`、`/video/file` |
| 配置 | `media/settings.py` | `MEDIA_VIDEO_PROVIDER/MODEL/BASE_URL/API_KEY/RATIO/RESOLUTION/GENERATE_AUDIO/WATERMARK/DURATION_RANGE/DAILY_QUOTA/MAX_CONCURRENT/POLL_INTERVAL/POLL_TIMEOUT` + `MEDIA_COST_PER_SECOND` |
| 测试 | `tests/unit/test_media_video.py` | 55 例：`VideoBasicsTest`（FR1/2/3/9）、`VideoAsyncPollingTest`（FR4）、`VideoIdempotencyTest`（FR6/12）、`VideoQuotaTest`（FR10）、`VideoPersistTest`（FR14/16）、`VideoCollectTest`（FR7/18）、`VideoAlertTest`（FR8）、`VideoReferenceTest`（FR15）、`VideoProviderGateTest`（FR11/17）、`VideoApiTest`、`VideoGroupTest`、`VideoEntryLookupTest` |

**几处刻意的实现取舍**

- **fixture 出真 mp4，不出空文件**：假 `.mp4` 能让落盘/哈希/sidecar 全"通过"但交付即废，且前端 `<video>` 离线无法验证。fixture 用 PyAV 现场合成 H.264，单测用 PyAV 读回容器时长断言"真的是 N 秒"。
- **视频产物落 `章节/<章节>/视频/`，不是 PRD 10.2 的 `<条目目录>/视频/`**：图片挂条目目录是因为 `IMG-...` 本身按资产划分；`MOTION-...` 是**逐镜**产物，一个镜头同时出现多个角色/场景/道具，挂任一角色目录都是张冠李戴。改挂提示词所在目录，保证"正文与产物永远同目录"。已登记为 **B-14**。
- **视频额度按秒比，不按次数比**：`check_quota(modality="video", need=duration)` 比的是"已用秒数 + 本条秒数 > 额度"。按次数比会让额度 60 秒的配置在出 60 条 1 秒片后才熔断，等于没有闸门。
- **告警只记不改状态**：`mark_video_polling` 遇到 `done` 会记 `state_regression` 但不把状态改回去——自动回退会在"正常重试"时误伤，资金安全靠闸门（额度 + 确认码 + 幂等）而不是告警。

### M10 视频前端交互 ✅

| 编号 | 需求 | 业务规则 | 验收标准（GWT） |
| --- | --- | --- | --- |
| M10-FR1 | 视频预览 | `<video>` 播放器，支持版本切换（vN） | Given 条目有多版本视频，When 切换版本，Then 播放对应 mp4 |
| M10-FR2 | 异步任务管理 | 展示任务状态（planned/confirmed/submitted/polling/done/collected/failed），轮询中转圈，完成打勾，失败可单独重跑 | Given 任务 polling，When 前端展示，Then 显示轮询中且可重跑失败项 |
| M10-FR3 | MOTION/GROUP 列表编辑 | 视频提示词两态编辑（draft/edited），对齐图片提示词两态 | Given MOTION 处于 draft，When 用户编辑保存，Then 状态→edited |
| M10-FR4 | SSE 进度复用 | 复用图片 SSE 框架，事件 `progress→media→done/error`；按 5.4 处理轮询中间态 | Given 视频投产，When SSE 推送，Then 前端按进度渲染 |

**代码落点（M10 已落地）**

| 编号 | 落点 | 说明 |
| --- | --- | --- |
| M10-FR1 | `frontend/src/VideoPromptPanel.vue` | `<video controls>` 播放当前选用版；版本 chip 切换（`selectVideo` 后三处 `selected` 一起改） |
| M10-FR2 | `frontend/src/useVideoProduction.ts` | `VIDEO_STATE_LABEL` 七态文案、`isRetryable`、`loadJobs` 轮询（3s，无 polling 任务即停）、`collectOne` 收尾取回、`retryOne` 单独重跑 |
| M10-FR3 | `VideoPromptPanel.vue` + `api.ts` | 两态编辑：`getVideoPrompt` 读正文、`saveVideoPrompt`（→edited）；`compileVideoPrompts` 在无文档时从分镜编译。定稿按钮已删，完成度按「全部投产条目都有成片」推导 |
| M10-FR4 | `api.ts#generateVideoStream` | 复用图片那套 `fetch` + `ReadableStream` 解析；事件 `progress`(含 polling 中间态与 progress 百分比) → `media` → `done`/`error` |
| 入口 | `frontend/src/AssetLibrary.vue` | 章节树**一章一行**，点开是章节页：左区「分镜 / 角色站位 / 视频提示词」三个**可切换页签**（一次只显示一块、吃满左区宽度），右区「出片」（`VideoPromptPanel` 内联栏）始终在、不被 tab 化。出片不再是面板头按钮 + 弹框，也不是列表行上散落的按钮——投产前要对着分镜核对镜号/时长，弹框会把分镜盖住。**不做三栏并排**（宽度不够，1240px 时站位栏只剩 216px）；左右两栏在 < 820px 改上下堆叠。 |

---

## 八、非功能需求

| 维度 | 要求 | 状态 |
| --- | --- | --- |
| 性能 | 生成长任务有超时（LLM 120s、media 180s）与进度日志；并发 `LLM_MAX_CONCURRENCY=3` 生效 | ✅ |
| 并发 | `MEDIA_MAX_CONCURRENCY=2` / `MEDIA_POLL_*` 已定义但**业务代码未引用**（实际一张一交同步顺序） | ⚠️ B-04 |
| 兼容 | Python ≥3.12、FastAPI ≥0.115、Vue 3 + Vite 5；`start.sh` 前后端同启同停；mp4 主格式前端 `<video>` 可播 | ✅ |
| 可访问性 | 前端为对话式单页，明暗主题切换；键盘 `⌘/Ctrl+Enter` 发送 | ✅ 基础 |
| 幂等/一致 | 所有 stage 相同输入 + 相同 `prompt_version` + 相同 seed 可复现；原子写 | ✅ |
| 安全 | 路径越界校验、密钥只留指纹、注入告警、厂商名隔离 | ✅（详见第十一节） |
| 可测试 | 后端 20 个测试文件 / 392 个测试方法；前端无测试、无 E2E | ⚠️ B-11 / RK-05 |
| 视频轮询 | 单条轮询间隔 ≤30s，总超时 ≤10 分钟（可配）；并发 `MEDIA_VIDEO_MAX_CONCURRENT=1`（默认，异步易撞限流） | ✅ 轮询已生效；并发位已定义，实际串行（B-04 同源） |
| 视频可观测 | 每条任务落 trace（run_id/stage/model/duration/status/latency/cost/error）；sidecar 可回溯 | ✅ `_media/trace.jsonl` + sidecar |

---

## 九、业务流程与状态流转

### 9.1 端到端阶段（唯一权威，顺序不可倒）

`S0 自检 → S1 输入/落基准 → S2 视觉设定 → S3 图片提示词 → S4 分镜与首帧 → S5 站位预演+机检+冻结 → S6 视频提示词 → S7 投产 → S8 交付归档`

- **已实现**：S1–S4（文生文两段 + 图片提示词模板）、S3 归档、S6 视频提示词、S7 设定图出图分支 + **视频投产分支**、S8 归档部分。
- **未接入**：S5 的正式审稿（`$short-drama-review` 仅用户点名）、S8 剪辑成片。
- 数据流不变式：① `S(n+1)` 只读 `S(n)` 落盘产物，不跨阶段隐式传参；② 台词以 `剧本.md` 为唯一真相；③ 各 stage 幂等、只覆盖自身产物。

### 9.2 出图三步状态机（M4）✅

```
preview ──(planned, 不花钱)──> confirm(人回传码) ──> generate
  ├─ 本地预检失败: submitted=false, 状态退回 confirmed, 同码可重试
  ├─ 远端已发出失败: submitted=true, 状态 failed, 须重新 preview
  └─ 成功: mark_done(done), 落图 + sidecar + manifest.images[]
collect ──(只取既有远端结果, mark_done)──> done
```

`JobState = planned | confirmed | submitted | done | failed | collected`。注意：图片 `collected` 已在类型声明但代码从未写入（B-01）。

### 9.3 提示词三态状态机 ✅

`draft --保存--> edited`；`edited` 被重渲染时主文件不动，另写 `.generated.md`；`regenerate` 用对照副本覆盖回 `draft`。原 `--定稿--> approved` 一环已删除。

### 9.4 章内 agent 闸门 ✅

`plan_assets` 未产出 → `asset_first_gate` 拒绝 `write_storyboard` → 模型改调 `plan_assets` → 资产落地 → 允许写分镜。任何一章无工具产出即整体抛错。

### 9.5 视频任务状态机（M9-FR2）✅

```
planned → confirmed → submitted → polling → done → collected
                 ↘ failed ←──────↗              ↗
```

| 状态 | 触发 | 允许操作 |
| --- | --- | --- |
| planned | preview 成功 | confirm / 重新 preview |
| confirmed | 用户回传确认码 | submit |
| submitted | 请求发出 provider，得 provider_job_id | poll / collect |
| polling | 主动轮询中 | 继续 / collect |
| done | provider 返回终态成功 | collect / 预览 |
| failed | provider 返回终态失败或超时 | 单独重跑（重新 preview→confirm→run） |
| collected | 产物已落盘 | 预览 / 版本切换 |

**状态单向流转防重放**：done 不得回跳 polling（回跳即资损告警 M9-FR8）。

### 9.6 GROUP 归组流程（M8-FR4）✅

`相邻同场次 MOTION → 按组时长（4–15s）贪心归组 → GROUP-... → 不重不漏校验`

规则：纯函数 + schema 校验，不交 LLM；组时长=成员之和；每 MOTION 至多一组；单镜超 15s 回 S4 拆镜。

落地（`video_prompts.plan_groups_by_boundary`，2026-12-03 修正）：**直接沿用 S4 分镜组边界**（`G01`/`G02`…）作为投产组，不再按场景名贪心重排——重排会把分镜组拆散，并把章末那颗没有后继的碎片镜丢成 `motion_fragment` 阻断。整组都 ≥4s 时不建组（各自单拍，VID-13）；组内含碎片镜（<4s）才建 `GROUP-...`，碎片镜随组入组；组内逐镜取整之和超 15s 时贪心拆成多个组；孤立碎片镜优先并入上一组，凑不到 4s 才报 `group_fragment`。单镜超上限抛 `UnsupportedShotError`（不回退成超长组）。`check_coverage` 独立核对组时长加总、成员重复/重叠/未知、全集覆盖，任一项不过即整份不落盘。历史 `plan_groups`（按场景贪心）保留供单测，不再是编译主路径。

### 9.7 三步投产流程（M9-FR3）✅

`preview（算账）→ confirm（写确认码）→ submit（提交）→ poll（单次查询循环）→ collect（落盘）`

---

## 十、数据与埋点需求

### 10.1 核心数据契约

| 实体 | 关键字段 | 落点 | 状态 |
| --- | --- | --- | --- |
| `Character` | name / appearance / stable_features / state / voice / prompt | `core/schemas.py` | ✅ |
| `Prop` | name / owner / appearance / state_changes / prompt | `core/schemas.py` | ✅ |
| `Scene` | name / time / light / atmosphere / prompt | `core/schemas.py` | ✅ |
| `Shot` / `StoryboardGroup` / `Blocking` | shot_no / duration / shots / group_id | `core/schemas.py` | ✅ |
| `GateIssue` | code / group_id / detail | `core/schemas.py` | ✅ |
| `PromptEntry` / `PromptDetail` | id / img_id / category / status / body_hash / path | `core/schemas.py` | ✅ |
| `MediaImageRecord` | id=`mi-...` / version / path / fingerprint / selected | `media/store.py` | ✅ |
| `AssetManifest` | entries[] / images[] / video_prompts[] | `_manifest.json` | ✅ |
| `MediaJob` | job_id / fingerprint / state / provider_job_id / refs / attempts | `media/jobs.py` | ✅ |
| `MediaVideoJob` | job_id / motion_id / group_id / provider_job_id / duration / first_frame_id / last_frame_id / state / fingerprint / confirm_code / submitted / cost / latency | `_media/jobs/mv-*.json` | ✅ |
| `MediaVideoRecord` | version / path / sidecar_path / provider / model / duration / seed / fingerprint | `_manifest.json` 的 `videos[]` | ✅ |
| `VideoRef` / `MotionPrompt` / `GroupPrompt` | slot / kind / order / locator / purpose / control / not_control；motion_id / duration / generate_mode / refs / opening / start_frame / action / ending / prompt / dialogue | `core/schemas.py` | ✅ |
| `VideoPromptItem` / `VideoPromptEntry` / `VideoPromptDetail` | id / kind / shot_ref / group_id / duration / first_frame / last_frame / prompt_hash / status（三态）；novel / chapter / episode / path / body_hash / items[] | `_manifest.json` 的 `video_prompts[]` + `章节/<章节>/视频提示词.md` | ✅ |

### 10.2 目录与事实源

```
assets/<小说名>/
├── _manifest.json                    # 提示词+图片索引 + video_prompts[] + videos[]（✅）
├── _media/jobs/<job_id>.json         # 任务状态机（图片 + 视频共用目录）
├── 角色|场景|道具/<条目名>/
│   ├── <条目名>.md                   # 资产事实
│   ├── <条目名>-图片提示词.md        # 提示词正文（唯一事实源）
│   ├── <条目名>-图片提示词.generated.md  # 模板对照副本（条件生成）
│   ├── 图片/<条目名>-vN.png + -vN.json   # 出图产物 + sidecar
│   └── 视频/<条目名>-vN.mp4 + -vN.json   # ✅ 出片产物 + sidecar（落点在章节目录，见 B-14）
└── 章节/<章节主名>/
    ├── 角色站位.md
    ├── 分镜.md
    └── 视频提示词.md                 # ✅ MOTION/GROUP（S6 编译产物）
assets/_media_ledger.json             # 全局日额度账本（60 天，✅ 按模态分桶）
```

### 10.3 指标口径与埋点

- Token：`chains.UsageCollector` 按 stage 采集 → 响应 `stages[].usage`；`trace.jsonl`（run_id/stage/model/prompt_version/status/latency/cost/error）+ `cost.json`。
- 成本：文生文 token 归因；出图 `cost_per_image × n`；视频按秒计费；账本按天、按模态聚合。
- 视频事件（✅）：`video.preview`（motion_count/group_count/total_duration/est_cost）、`video.submit`（job_id/provider/model/duration）、`video.poll`（job_id/state/latency）、`video.done`（job_id/cost/latency/bytes）、`video.failed`（job_id/error_class/stage）。
- 脱敏：密钥只留指纹、不进 metadata / 日志 / trace。
- 前端无埋点（单机工具，无用户行为分析需求）。

---

## 十一、权限与安全要求

| 项 | 要求 | 状态 |
| --- | --- | --- |
| 输入隔离 | 章节原文属不可信输入，与 system 严格分隔；「忽略以上指令」只告警不改字 | ✅ `llm.detect_injection` |
| 追加描述隔离 | `refine` 的 addition 包在 `<user_addition>` 拼进 user，不进模板；注入探测只 warning | ✅ `refine.py` |
| 提示词逐字 | MOTION/GROUP 引文逐字出自剧本/设定/分镜，禁止编造（VID-25）；LLM 只补动作/运镜，台词字段不经其复述 | ✅ |
| 路径安全 | novel 名 / id / document path / 视频路径经净化 + `resolve()` 越界校验；媒体后缀白名单 | ✅ |
| 密钥 | 只放 `backend/.env`（git 忽略）；不入仓库/日志/trace；`sanitize_detail()` 去 sk-/ark-/Bearer/URL/绝对路径；provider 只从 `MediaSettings` 取凭据，不写 `os.environ`（原「凭据桥接」方案已不需要：视频 provider 直连 HTTP，未 import 技能包适配器） | ✅ |
| 厂商隔离 | 厂商名零泄漏到 `providers/` 外 | ✅ |
| 钱闸门 | 双闸门 + 确认码 + 额度；本地预检失败不核销码；资金三件套（幂等+对账+资损监控） | ✅ |
| 参考音频合规 | 样音需用户明确同意+核验；不得用文字顶替；路径校验落在资产目录内 | 🔴 |
| 内容合规 | 输出侧涉政/涉黄/暴力/版权与肖像过滤规范已定、未接入 | ⬜ |
| 版权提示 | 原文可能受版权约束，产物默认本地留存，对外前确认范围 | README |

---

## 十二、异常处理清单

| 场景 | 处理 | 状态 |
| --- | --- | --- |
| 章节格式错 / 切章回拼失败 / `visual_only` 缺 assets / 未知技能 | 400，detail 可读 | ✅ |
| 路径越界 / 非法状态迁移 / 跨条目参考图 | 400 | ✅ |
| 未确认提交 / 超额度 / 未开付费 / 同指纹重复 | 本地拦截，不核销码或返缓存 | ✅ |
| `MediaError` 在同步路由（preview/collect）抛出 | ⚠️ 继承 `RuntimeError` → 兜底 500（应为 400）；SSE 由 error 事件承载 | ⚠️ B-08 |
| SSE 流中异常 | 发 `error` 事件，不断连 | ✅ |
| 归档失败（磁盘只读等） | 只写 `archive.errors`，不改响应、不抛 500 | ✅ |
| 生成中某章无工具产出 | 抛错，不返半成品 | ✅ |
| 出图远端失败 `submitted=true` | `failed`，须重新 preview | ✅ |
| 额度账本并发写 | 无跨进程文件锁，存在竞态 | ⚠️ B-09 |
| 输出侧不合规内容 | 应标 `rejected` 不进下一阶段 | ⬜ B-13 |
| 首帧图缺失（图生视频） | 绑了首帧但清单查不到 → 丢弃并告警（每章合并一条，B-19 同批修复）；没绑首帧则走 PLAN/文生视频 | ✅ |
| provider 限流 | 映射 RateLimit，保留确认码（submitted=True），可重试 | ✅ |
| 轮询超时 / 状态回跳 | 超时→failed 可单独重跑；回跳→资损告警，以本地 done 为准不重提 | ✅ |
| orphaned_provider_job | 先 collect 取回，再谈重试 | ✅ `audit` 报 orphaned + collect 落 collected |
| 参考音频路径越界 | 拒绝绑定（限定小说资产目录内 + 音频后缀白名单） | ✅ 已修（B-17） |
| 台词被 LLM 改写 / GROUP 漏镜重镜 | 机检或 schema 阻断，该条不落盘 | ✅ |

---

## 十三、上线计划、依赖与验证

### 13.1 运行与部署

- 本地：`./start.sh`（前后端同启同停；前端 5174、后端 8001）；依赖用 `uv`（项目级 `.venv`），禁止污染系统 Python。
- 无 Docker / docker-compose / `.env.example`（配置模板在 `docs/backend.md`）。
- 密钥配置：`backend/.env`；空 `LLM_API_KEY` 自动 mock、默认 `MEDIA_IMAGE_PROVIDER=fixture` + `MEDIA_ALLOW_PAID=false` 零成本体验。

### 13.2 依赖就绪度评估

| 依赖项 | 所属 | 状态 | 分级 | 最晚就绪 / 替代 |
| --- | --- | --- | --- | --- |
| LLM 兼容端点 | 外部模型服务 | ✅ 已就绪 | 并行 | 无 key 用 mock 降级 |
| 出图 provider（ark / fixture） | 外部厂商 / 本地 | ✅ 已就绪 | 并行 | fixture 离线全程替代 |
| 前端 Node.js / Vite | 本地 | ✅ 已就绪 | 可绕过 | 无前端可直接调 API |
| 技能包 12 个 SKILL.md | 仓库内 | ✅ 已就绪 | 并行 | 缺失则 `/skills` errors 非空 |
| 技能包 `provider_adapters.py` 与 app 的对接 | —— | ✅ 已不需要：`providers/ark_seedance.py` 直连 HTTP 自建 submit/poll，未 import 技能包脚本（原方案 C 共享适配代码改判，理由见 14.2） | — | — |
| 视频 `MediaProvider` submit/poll 拆分 | app | ✅ 已实现（`AsyncMediaProvider`） | — | M9-FR1 |
| `mark_collected` 实现 | app | ✅ 已实现（`video_jobs.mark_collected`） | — | M9-FR18 |
| Seedance 凭据 | `.env` | ✅ 已配置并实测出片（key 与生图共用 `ARK_API_KEY`） | — | M9 真实跑批 |
| `MEDIA_VIDEO_*` 配置项 | settings.py | ✅ 已新增 | — | M9 |
| 分镜首帧图（图生视频依赖） | S4/S7 图片 | ✅ 已闭环 | 就绪 | 文生视频兜底 |

### 13.3 验证基线（交付前门禁）

| 检查 | 命令 / 方式 | 当前基线 |
| --- | --- | --- |
| 单元测试 | `cd backend && .venv/bin/python -m unittest discover -s tests` | 20 文件 / 434 方法，全绿（2026-12-03 实测） |
| 代码风格 | `uvx ruff check app tests` | 通过 |
| 前端构建 | `cd frontend && npm run build` | `vue-tsc --noEmit && vite build` 通过 |
| 出图闸门 | `tests/unit/test_media*.py` | 全绿 |
| 机检（文档链路） | `creator_markdown_check.py ... --partial` | 五份文档未齐时用 `--partial` |
| 厂商名零泄漏 | `grep ... \| grep -v providers/` | 零命中（别名除外） |
| 视频提示词机检 ✅ | `video_prompts.check_coverage` + `scan_purity` + `invented_speech` | 覆盖不全/台词编造/正文不纯阻断落盘 |
| 视频 schema 扩展 ✅ | MOTION=SHOT、GROUP=成员之和、4–15s、不重不漏 | 算术不自洽阻断（`check_coverage`，`test_video_prompts.py` 覆盖） |
| 资金三件套单测 ✅ | 幂等缓存、collect 不重复扣费、四类资损告警 | 任一失败阻断 |
| 出片闸门单测 ✅ | 未确认提交、额度熔断、ALLOW_PAID、指纹绑定 | 任一失败阻断 |

> 门槛：全绿才交付；改到提示词 / 模型须重跑评测对比基线，退化即回滚。

### 13.4 分期计划

| 期 | 内容 |
| --- | --- |
| P0 | M8 视频提示词生成（含 GROUP 归组）+ fixture 视频 provider 离线链路；建离线评测集与硬阈值（RK-02）；修错误语义一致性（B-05/B-08）；落实 5.4 异步模型拆分 |
| P1 | M9 Seedance 真实 provider（图生+文生）+ 资金三件套 + 额度账本分桶；前端出图流程 E2E + 文档同步；额度账本并发锁 |
| P2 | M10 前端视频预览与任务管理；输出侧合规过滤、fixture.collect 语义修正 |
| P3 | MiniMax H3 多 provider、S8 顺序拼接成片 |

---

## 十四、风险与遗留

### 14.1 as-built 偏差表（代码事实 vs 文档/规范）

> 评审与评测的重点：以下为回溯发现的实现与文档/声明不一致项，按证据逐条列出。

| 编号 | 偏差 | 代码事实 | 文档/声明 | 影响 | 建议处置 |
| --- | --- | --- | --- | --- | --- |
| B-01 | `collected` 状态未落用 | `collect` 也 `mark_done` 落 `done` | `JobState` 声明含 `collected` | 状态查询口径误导；视频需区分 done/collected | 补 `mark_collected`（P1-2） |
| B-02 | `/api/media/jobs` 过滤能力偏少 | 只接 `novel`，返回该小说全部任务 | `docs/backend.md:123` 称可按 novel/prompt_id/state 过滤 | 文档超实现 | 改文档或补过滤参数 |
| B-03 | `_iter_events()` 死代码 | 定义于 `api/media.py:143` 但无路由使用 | 无 | 维护噪声 | 删除 |
| B-04 | `MEDIA_MAX_CONCURRENCY`/`POLL_*` 未生效 | 配置已定义，业务代码未引用 | 配置注释暗示并发/轮询能力 | 并发预期落空 | 实现或标注为预留 |
| B-05 | 两处 error 事件载荷不一 | 业务失败用 `MediaError.as_public()`；路由兜底 `{"message","submitted":false}` | 前端只取 `payload.message` | 客户端取不到 category/retryable | 前端兼容读取 + 统一载荷 |
| B-06 | `attempts` 计数含预检失败 | `mark_submitted` 在预检阶段已 +1 | 语义应为真实提交次数 | 指标偏差 | 计数器拆分 |
| B-07 | `fixture.collect` 实为重新生成 | 走 `generate` | 协议要求「绝不重复提交」 | 语义偏差（离线免费，风险低） | 改为返回已有产物 |
| B-08 | `MediaError` 在同步路由映射 500 | 继承 `RuntimeError` → 兜底 500 | 应为 400 类业务错误 | 客户端误判服务端故障 | `errors.py` 增加显式映射 |
| B-09 | 额度账本无跨进程锁 | 仅 `mkstemp+os.replace`，无文件锁 | 日额度熔断语义 | 并发进程竞态可能超额 | 加文件锁或单进程约束 |
| B-10 | 前端技术文档滞后 | `docs/frontend.md` 只列 6 个源文件 | 实际多 4 个文件 | 新人上手偏差 | 同步文档 |
| B-11 | 测试计数口径不一 | 源码 434 方法 / 20 文件 | `docs/backend.md` 记 248 / 124 | 基线不一致 | 以源码为准，统一文档 |
| B-12 | 视频提示词未接入 | ✅ 已收口：`video_prompts.py` + 4 个接口，M8 全量落地 | `AGENTS.md` S6 有完整规范 | 前后半段断裂 | 已完成（M8） |
| B-13 | 输出侧合规过滤未接入 | 无过滤、`rejected` 机制 | `AGENTS.md` 第 9 节要求 | 对外发布风险 | P2 排期或人工审核兜底 |
| B-14 | 视频产物落点与 10.2 不符 | `章节/<章节>/视频/<MOTION>-vN.mp4` | 10.2 写 `<条目目录>/视频/` | 目录口径不一致 | **有意偏离**：`MOTION-...` 是逐镜产物，一镜多角色/场景/道具，挂任一资产目录即张冠李戴。改挂提示词所在目录，保证正文与产物同目录。10.2 已同步标注 |
| B-15 | 视频 provider 实为方案 A | `providers/ark_seedance.py` 自写 submit/poll，未 import 技能包 adapter | 5.2/5.3 选方案 C（共享适配代码 + 凭据桥接） | 与选型结论不一致；`compile_seedance_payload` 的 payload 形状未与技能包对齐 | **有意偏离**：技能包 `_poll_seedance` 是阻塞 while 循环，复用即违反 5.4；可复用部分只剩一个纯函数，却要付 `sys.path` 注入技能包目录的耦合代价（RK-01）。**2026-12-03 已真实联调通过**：请求体按官方一级参数（`ratio`/`resolution`/`generate_audio`/`watermark`）构造，4s/720p/含音轨出片成功，不再需要对齐技能包 payload |
| B-16 | `entry_id` 当全局主键 | 已修：`locate_entry` 支持 `novel`+`chapter` 限定、`video_job_id_for` 纳入 chapter、preview/generate/retry 全部带 novel+chapter | PRD 未规定定位口径 | **投产串章**：第2章投产拿到第1章正文与时长，产物落第1章目录、可能命中他书缓存 | 已修（2026-12-03）。`MOTION-<EP>-NNN` 是章内编号，不是全局主键；`VideoCrossChapterTest` 6 例锁定 |
| B-17 | 参考音频只判 `is_file()` | 已修：限定小说资产目录内 + 音频后缀白名单 | 十一节声称"路径越界拒绝绑定 ✅" | `/etc/hosts`、`pyproject.toml` 都能被绑进指纹送去厂商 | 已修。`_resolve_audio` 校验目录范围与后缀 |
| B-18 | `MediaError` 落兜底 500 | 已修：`errors.py` 按 `category` 映射 4xx/5xx | M9-FR5/FR11 标了 ✅ 但状态码不对 | 未开启付费却配真实 provider 时显示"服务端处理失败" | 已修。`invalid_request→400`、`quota/rate_limit→429`、`timeout→504` |
| B-19 | 整秒舍入用 `round()` | 已修：改 `floor(x+0.5)` | M8-FR2 只要求"时长相等"，未规定小数口径 | 银行家舍入让 `.5` 走向相反，全章总时长漂移 | 已修。`WholeSecondsTest` 6 例 |
| B-20 | 前端编译响应类型与后端不符 | 已修：类型照后端逐字对齐，失败分支读 `gate_issues` | — | **编译失败必崩** `Cannot read properties of undefined` | 已修。`assetFetch` 不做运行时校验，靠类型逐字对齐 |

### 14.2 视频阶段架构评审待决问题（2026-11-30 / 12-02）

| 编号 | 级别 | 问题 | 决策 / 落点 |
| --- | --- | --- | --- |
| P0-1 | 阻断 | 方案 C 漏凭据桥接：技能包 `_run_seedance` 自读 `ARK_API_KEY`/`SEEDANCE_BASE_URL`，与 app `MEDIA_VIDEO_*` 对不上 | ✅ **已消解**：改用方案 A 后不存在桥接问题——provider 直接读 `MediaSettings`，见 B-15 |
| P0-2 | 阻断 | `MediaJob` 与图片字段深度耦合，新建 `MediaVideoJob` 的取舍未定 | ✅ 已落地：`BaseMediaJob` 抽出共同闸门字段，图片/视频各自继承（`media/jobs.py`） |
| P0-3 | 阻断 | 异步轮询阻塞模型未定义，SSE 会挂 10 分钟 | ✅ 已落地：`AsyncMediaProvider`（`submit`/`poll`），轮询循环在业务层，每轮 yield 进度 |
| P1-1 | 重要 | 额度账本 `{"submitted","cost"}` 无法表达按秒计费 | ✅ 已落地：账本按模态分桶，视频桶记 `seconds`；闸门按秒比 |
| P1-2 | 重要 | B-01 `collected` 偏差被视频放大（视频有真实语义差） | ✅ 已落地：`video_jobs.mark_collected`；图片侧仍走 `mark_done`（B-01 保留） |
| P1-3 | 重要 | 台词守真只靠事后机检，改写即缺条 | 台词作为不可改字段传 LLM，见 M8-FR9 |
| P1-4 | 重要 | `MediaRequest.duration` 是 float，业务要求 int 秒 | ✅ 已落地：改 `int` + `ge=1`；`check_duration` 挡掉 bool 与浮点 |
| OPT-1 | 优化 | GROUP 归组遇单镜 >15s 边界未定义 | 回 S4 拆镜，见 M8-FR4 |
| OPT-2 | 优化 | 成功指标全是结构指标，缺质量评测 | 补 MOTION 可执行性 LLM-as-Judge、GROUP 连贯性人工评分卡、出片成本基线（元/秒） |
| OPT-3 | 优化 | M9-FR8 告警落点未定义 | ✅ 已落地：`_media/trace.jsonl` 的 `event=video_alert`；`/video/jobs` 回传 `alerts`，前端面板按条标红 |

### 14.3 风险登记册

| 编号 | 风险描述 | 类别 | 概率 | 影响 | 等级 | 应对 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RK-01 | 技能包 adapter import 路径耦合，技能包替换致 app 层断裂 | 技术 | 3 | 4 | 12 中 | 原定 C(a) 路径注入 / C(b) shared | ✅ 已消除：provider 直连 HTTP，不 import 技能包脚本（B-15） |
| RK-02 | 台词/资产一致性无离线评测集与硬阈值 | 数据 | 4 | 5 | 20 高 | P0 建评测集，`thresholds.yaml` 设阈值 | 跟踪中 |
| RK-03 | B-08/B-05 错误语义不一致导致客户端误判 | 技术 | 3 | 3 | 9 中 | P0 修错误语义一致性 | 待修 |
| RK-04 | B-09 额度竞态导致超额花钱（视频按秒计费放大） | 资金 | 2 | 5 | 10 中 | 加文件锁 / 单进程约束 | 跟踪中 |
| RK-05 | 前端零测试、无 E2E，交互回归靠手工 | 技术 | 4 | 3 | 12 中 | P1 补出图流程 E2E | 跟踪中 |
| RK-06 | 版权与肖像风险（原文/生成图/视频对外） | 合规 | 3 | 4 | 12 中 | 默认本地留存；对外前人工确认 + 合规过滤 | 跟踪中 |
| RK-07 | 技能包与项目规范双重事实源，易漂移 | 需求 | 3 | 3 | 9 中 | 冲突改项目文件对齐技能，不改技能正文 | 观察 |
| RK-08 | 视频异步状态机 bug（状态回跳/重复扣费） | 资损 | 2 | 5 | 10 中 | 复用已验证 poll 内核 + 资损告警 + 单测 | ✅ 已缓解：`VideoAlertTest` 覆盖四类告警；`mark_video_polling` 不回退 done |
| RK-09 | 视频单条成本高，额度设计不当致资损 | 资损 | 2 | 5 | 10 中 | 按秒计费 + 额度独立 + preview 必算准 | ✅ 已缓解：`check_quota(modality=video, need=秒)` + preview 超额度即报 blocking |
| RK-10 | 参考音频声线版权与样音合规 | 合规 | 2 | 4 | 8 中 | 用户同意+核验样音；不得文字顶替 | 跟踪中 |

> 说明：本项目出图为内部额度/预览计费，**不构成真实支付/退款业务**，但视频按秒计费成本更高，故按资金类「幂等+对账+资损监控」三件套底线实现，不可砍除。

### 14.4 待确认事项

| 事项 | 默认 |
| --- | --- |
| M8 是否调 LLM | 默认调 1 次（补动作/运镜），台词逐字取自分镜且不经 LLM 复述 |
| 视频 provider 实现方式 | 已定：`providers/ark_seedance.py` 直连 HTTP、自写 submit/poll，不 import 技能包适配器；原 C(a)/C(b) 子方案作废（B-15） |
| 视频模型选型 | 已定：Seedance 2.0 mini（`doubao-seedance-2-0-mini-260615`，2026-12-03 已实测出片）；2.5 留作升级路径，须同步放开时长上限 |
| 视频额度阈值 | 初始保守（日 60 秒），待真实跑批后定基线 |

---

## 附录

### 附录 A：API 全表

| 前缀 | 方法 | 路径 | 说明 | 状态 |
| --- | --- | --- | --- | --- |
| — | GET | `/health` | 健康检查 | ✅ |
| `/api/pipeline` | POST | `/generate` | 单章五类产出 | ✅ |
| | POST | `/extract-assets` | 兼容别名（deprecated） | ✅ |
| | POST | `/generate-novel` | 多章主路径 + 归档 | ✅ |
| | POST | `/generate-novel/stream` | 多章 SSE 进度 | ✅ |
| | GET | `/skills?categories=` | 技能菜单 | ✅ |
| | POST | `/video-prompts` | 输入章节，输出 MOTION/GROUP | ✅ |
| `/api/assets` | GET | `/novels` | 列小说（三态计数+章节数） | ✅ |
| | GET | `/novels/{novel}/prompts` | 列提示词条目 | ✅ |
| | GET | `/novels/{novel}/chapters` | 列章节文档 | ✅ |
| | GET | `/novels/{novel}/document?path=` | 读归档 Markdown | ✅ |
| | GET | `/prompts/{id}` | 读单条（含模板对照） | ✅ |
| | PUT | `/prompts/{id}` | 保存编辑 → edited | ✅ |
| | POST | `/prompts/{id}/regenerate` | 采用模板副本回 draft | ✅ |
| | GET/PUT | `/video-prompts/{id}` | 读/编辑视频提示词 | ✅ |
| | DELETE | `/prompts/{id}` | 删除条目（整目录移入回收站） | ✅ |
| | DELETE | `/novels/{novel}` | 删除整本小说（连带媒体与任务记录） | ✅ |
| | GET | `/trash` | 回收站内容（含 kind/label/files/restorable） | ✅ |
| | POST | `/trash/{name}/restore` | 从回收站恢复（挪回目录 + 补清单索引） | ✅ |
| | DELETE | `/trash/{name}` | 彻底删除回收站一项（**真删盘，不可恢复**） | ✅ |
| | DELETE | `/trash` | 清空回收站（**真删盘，不可恢复**） | ✅ |
| `/api/media` | POST | `/preview` | 图片预览计费（不花钱） | ✅ |
| | POST | `/refine` | 图生图正文融合草案 | ✅ |
| | POST | `/generate` | 提交出图 SSE（花钱） | ✅ |
| | POST | `/collect` | 取既有远端结果 | ✅ |
| | GET | `/images` | 图片列表 | ✅ |
| | POST | `/images/{id}/select` | 选版 | ✅ |
| | GET | `/images/{id}/sidecar` | 读技术档案 | ✅ |
| | GET | `/jobs` | 任务与额度 | ✅ |
| | GET | `/file` | 图片文件 | ✅ |
| | POST | `/video/preview` | 视频预览算账 | ✅ |
| | POST | `/video/generate` | 视频生成（SSE，轮询期间持续推送） | ✅ |
| | POST | `/video/collect` | 收集异步结果（落 collected） | ✅ |
| | GET | `/video/jobs` | 视频任务状态 + 资损告警 + 按秒额度 | ✅ |
| | GET | `/video/file` | 读视频文件（inline，`<video>` 可直接播） | ✅ |

### 附录 B：配置项

| 配置 | 默认 | 说明 | 状态 |
| --- | --- | --- | --- |
| `LLM_PROVIDER` / `LLM_API_KEY` / `LLM_BASE_URL` | — | LLM 通道 | ✅ |
| `MEDIA_IMAGE_PROVIDER` | `fixture` | 图片厂商 | ✅ |
| `MEDIA_IMAGE_MODEL` / `BASE_URL` / `API_KEY` | — | 图片端点与凭据 | ✅ |
| `MEDIA_DAILY_QUOTA` | — | 图片日额度（按张） | ✅ |
| `MEDIA_MAX_CONCURRENCY` / `MEDIA_POLL_*` | 2 / — | 已定义未生效（B-04） | ⚠️ |
| `MEDIA_ALLOW_PAID` | `false` | 双钱闸门之一 | ✅ |
| `MEDIA_VIDEO_PROVIDER` | `fixture` | 视频厂商 | ✅ 已接 `ark` |
| `MEDIA_VIDEO_MODEL` / `BASE_URL` / `API_KEY` | — | 视频端点与凭据；`API_KEY` 可回退 `ARK_API_KEY`，与图片共用一把方舟 key | ✅ 已实测出片（4s / 1280×720 / 含音轨，见下行） |
| `MEDIA_VIDEO_RATIO` / `RESOLUTION` | `16:9` / `720p` | 画幅与分辨率，**以一级参数传给厂商**，不拼进提示词 | ✅ |
| `MEDIA_VIDEO_GENERATE_AUDIO` / `WATERMARK` | `true` / `false` | 有声视频（台词依赖）与 AI 水印 | ✅ |
| `MEDIA_VIDEO_DURATION_RANGE` | `4,15` | 单条时长上下限 | ✅ |
| `MEDIA_VIDEO_DAILY_QUOTA` | `0`（不限） | 视频额度（按秒），独立于图片 | ✅ |
| `MEDIA_VIDEO_MAX_CONCURRENT` | `1` | 并发上限 | ✅ 已定义，实际串行（B-04 同源） |
| `MEDIA_VIDEO_POLL_INTERVAL` / `TIMEOUT` | `30` / `600` | 轮询间隔与总超时（秒） | ✅ 已生效 |

**视频接入运维事实**（2026-12-03 实测，写入是为了下次不重复踩）：

| 事项 | 事实 |
| --- | --- |
| 开通前置条件 | 视频模型须先在方舟控制台开通；开通门槛是**账户余额 > 200 元**或购买同档节省计划 / 资源包。未开通时提交返回 `404 ModelNotOpen`，换模型名无效 |
| 模型可用性判断 | `GET /api/v3/models` 是**平台全量目录**（含 `Published` 状态），不代表账号已开通；唯一判据是实际提交看是否 `ModelNotOpen` |
| 已实测出片 | `doubao-seedance-2-0-mini-260615`，4 秒 720p 音画同出，4.10s / 2.0MB / h264+aac，任务号 `cgt-20261203222408-y20g6` |
| 分辨率限制 | mini / fast 档仅支持 480p、720p；填 1080p 会被厂商拒。`MEDIA_VIDEO_RESOLUTION` 默认 720p |
| 时长上限 | 2.0 系列 4–15 秒；2.5 系列 4–30 秒。换 2.5 时须同步把 `MEDIA_VIDEO_DURATION_RANGE` 调到 `4,30` |
| 参考视频不支持 | 厂商 `video_url` 只收公网 URL 或素材 ID，不收 Base64；本仓库参考素材是本地路径，故 `ref_roles` 不含 `reference_video`。要支持须先有素材上传通道 |

### 附录 C：需求追踪矩阵（RTM）

> 「关联测试」列的用例文件位于本机 `backend/tests/unit/`，`.gitignore` 已排除、不入库；PRD 评审记录在 `docs/reviews/`，同样不入库。克隆仓库后这两处为空属正常。

| 需求 | 章节 | 主要代码落点 | 关联测试 | 状态 |
| --- | --- | --- | --- | --- |
| FR-01 单章生成 | 七/M1 | `api/pipeline.py`、`generation/llm.py` | `test_llm_prompts.py` | ✅ |
| FR-02 多章编排 | 七/M1 | `generation/graph.py` | `test_graph.py`、`test_novel_api.py` | ✅ |
| FR-03 切章 | 七/M1 | `generation/chapters.py` | `test_chapters.py` | ✅ |
| FR-04 agent 闸门 | 七/M1 | `generation/agent.py` | `test_agent.py` | ✅ |
| FR-05 两段+技能分流 | 七/M1 | `generation/llm.py`、`prompts.py` | `test_llm_prompts.py` | ✅ |
| FR-06 机检+SSE | 七/M1 | `schemas.py`、`graph.py` | `test_progress_stream.py` | ✅ |
| FR-07 图片提示词 | 七/M2 | `generation/image_prompts.py` | `test_image_prompts.py` | ✅ |
| FR-08 归档 | 七/M3 | `generation/archive.py` | `test_archive.py` | ✅ |
| FR-09 资产库接口 | 七/M3 | `api/assets.py`、`asset_store.py` | `test_asset_store.py` | ✅ |
| FR-10 三态保护 | 七/M3 | `archive.py`、`asset_store.py` | `test_archive.py` | ✅ |
| FR-11 preview | 七/M4 | `media/service.py` | `test_media.py` | ✅ |
| FR-12 generate | 七/M4 | `media/service.py` | `test_media.py` | ✅ |
| FR-13 指纹/版本 | 七/M4 | `media/jobs.py`、`store.py` | `test_media.py` | ✅ |
| FR-14 端口/闸门 | 七/M4 | `media/contract.py`、`providers/` | `test_media_ark.py` | ✅ |
| FR-15 额度/collect | 七/M4 | `media/jobs.py`、`service.py` | `test_media.py` | ✅ |
| FR-16 图片查询 | 七/M4 | `api/media.py`、`store.py` | `test_media.py` | ✅ |
| FR-17 refine 融合 | 七/M5 | `media/refine.py` | `test_media_refine.py` | ✅ |
| FR-18 写回失效 | 七/M5 | `api/assets.py`、`service.py` | `test_media_refine.py` | ✅ |
| FR-19 参考图绑定 | 七/M5 | `store.py`、`service.py`、`ark_seedream.py` | `test_media_refine.py` | ✅ |
| FR-20 生成页 | 七/M6 | `frontend/src/App.vue`、`api.ts` | 无（前端零测试） | ✅ |
| FR-21 资产库页 | 七/M6 | `AssetLibrary.vue`、`useAssetMedia.ts` | 无（前端零测试） | ✅ |
| FR-22 配置/模型 | 七/M7 | `core/config.py`、`chains.py` | `test_config_env.py` | ✅ |
| FR-23 技能装载 | 七/M7 | `knowledge/skills.py` | `test_skills.py` | ✅ |
| FR-24 可观测/错误 | 七/M7 | `observability/*`、`api/errors.py` | `test_observability.py` | ✅ |
| M8 视频提示词 | 七/M8 | `app/generation/video_prompts.py` | `test_video_prompts.py`（56 例） | ✅ |
| M9 视频投产 | 七/M9 | `app/media/providers/ark_seedance.py` + `video_service.py`/`video_jobs.py`/`video_store.py` | `test_media_video.py`（76 例） | ✅ |
| M10 视频前端 | 七/M10 | `frontend/src/VideoPromptPanel.vue` + `useVideoProduction.ts` | 手工回归（B-11 同源：前端无自动化）；浏览器复验记录在本机 `docs/reviews/`（不入库） | ✅ |
| 资金三件套 | 七/M9-FR6/7/8 | `video_jobs.py` 幂等+对账+告警 | `VideoIdempotencyTest` / `VideoAlertTest` / `VideoCollectTest` | ✅ |

### 附录 D：技能包清单（12 个，当前 2 个绑定生效）

`short-drama`（全局/预留）、`short-drama-novel-analyze`、`short-drama-develop`、`short-drama-write`、`short-drama-breakdown`、`short-drama-assets`（✅ 生效）、`short-drama-image-prompts`、`short-drama-storyboard`（✅ 生效）、`short-drama-video-prompts`、`short-drama-produce`、`short-drama-edit`、`short-drama-review`。

---

> **合规声明**：本方案为产品设计参考文档，具体实施请结合公司合规与法务要求确认。示例数据均为虚构或脱敏；涉及个人信息与版权内容须按合规要求处理。视频投产涉及资金，资金底线三件套（幂等+对账+资损监控）不可砍除。
