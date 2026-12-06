# 前端技术文档

面向开发者：运行方式、组件结构、API 封装、响应字段。产品效果见[根 README](../README.md)，后端契约见[后端技术文档](backend.md)。

前端是一个 Vue 3 + Vite + TypeScript 的最小闭环：输入小说名与若干章原文 → 调后端 LangGraph 编排 → 按章切换并分栏展示五类结果；另有一个资产库页负责资产浏览、设定图出图与视频投产。没有路由库、状态库或 UI 框架——页面切换靠一个 `tab` 状态，跨组件复用的请求状态收在 `useAssetMedia` / `useVideoProduction` 两个 composable 里。

## 运行方式

```bash
cd frontend
npm install
npm run dev        # http://localhost:5174，/api 已代理到后端 8001
```

其余脚本：`npm run build`（先 `vue-tsc --noEmit` 再 `vite build`）、`npm run preview`（预览构建产物）。后端需先启动，配置见[后端技术文档](backend.md#开发环境uv)。

技术栈版本见 `package.json`：Vue 3.5、Vite 5.4、TypeScript 5.6、`@vitejs/plugin-vue` 5.1。

## 源码结构

```
frontend/
├── src/
│   ├── AppShell.vue         # 三栏外壳：图标导航条(56px) + 二级面板(300px) + 主内容区(1fr)，铺满无留白
│   ├── App.vue              # 生成页：双模式输入（自由对话 / AIGC 章节卡片）、高级设置、技能勾选、结果展示（对话形态）+ 提问节点条 + 会话列表（含回收站）
│   ├── AssetLibrary.vue     # 资产库页：左树栏(300px) + 右详情主区；提示词编辑、章节页（左三分镜/站位/视频提示词页签 + 右出片栏）、出图、删除
│   ├── TrashView.vue        # 回收站页：一级视图（图标条独立入口），跨小说恢复/彻底删除
│   ├── ChapterAssetDrawer.vue # 章节页签下的资产抽屉（按章看角色/场景/道具）
│   ├── VideoPromptPanel.vue # 章节页右栏「出片」：MOTION/GROUP 列表、逐条投产、播放器与版本切换（内联栏，非弹框；不显示正文，正文只在左区）
│   ├── ChapterVideoPrompts.vue # 章节页左区「视频提示词」页签：只有可编辑全文 + 保存/撤销（条目表在右栏）
│   ├── useToast.ts          # 全局轻量反馈（单例泡泡 + 重置计时）
│   ├── ToastHost.vue        # toast 的唯一渲染点（fixed、不吃点击、AppShell 挂一次）
│   ├── MediaConfirmDialog.vue # 出图确认弹窗：算账结果 + 确认码 + 确认按钮（文生图/图生图共用）
│   ├── RefineDrawer.vue     # 图生图返修抽屉：以上一版为参考重出（写回后落到确认弹窗）
│   ├── ResultView.vue       # 五类产出卡片
│   ├── useAssetMedia.ts     # 出图状态与请求（预览/提交/版本切换/sidecar）
│   ├── useVideoProduction.ts # 视频投产状态与请求（预览/提交/轮询/收尾取回/重跑/选版）
│   ├── api.ts               # 类型定义 + fetch / 通用 SSE 解析（readSse）/ 会话客户端
│   ├── theme.ts             # 主题（深/浅）切换
│   ├── main.ts              # 挂载 Vue 应用
│   └── vite-env.d.ts        # Vite 环境类型
├── index.html
├── vite.config.ts           # /api 代理到 localhost:8001
└── tsconfig*.json
```

## 布局（AppShell.vue）

三栏栅格铺满全屏，**没有任何 max-width**——旧版 `.wrap` 的 `max-width: 980px` 是宽屏下两侧大片空白的根因。

| 区域 | 宽度 | 内容 |
| --- | --- | --- |
| 图标导航条 | `--rail-w` = 56px | 对话 / 资产库 / 回收站（带数量角标）/ 主题切换（竖排图标 + hover tooltip） |
| 二级面板 | `--side-w` = 300px | 对话页：会话列表；资产库页：**隐藏**（AssetLibrary 自带树栏） |
| 主内容区 | `minmax(0, 1fr)` | 详情原地展示，不再用侧滑抽屉 / 居中弹框 |

- **`minmax(0, 1fr)` 而非 `1fr`**：grid 子项默认 `min-width: auto`，长路径、等宽代码块会把列撑出视口、出现横向滚动条。
- **`html, body, #app { overflow: hidden }`**：整页不滚，滚动只发生在内部面板。每个滚动区必须显式 `min-height: 0`——grid/flex 子项默认 `min-height: auto` 会被内容撑破，导致「内部滚动失效、整页滚动」。
- **侧栏隐藏时栅格必须同步变两列**（`.shell.no-side`）：否则 `.main` 会落进 300px 的二级栏列、宽度塌成 300px，右栏详情被挤成 0 宽（实测踩到）。
- **遮罩 `.side-mask` 必须 `position: fixed` + 默认 `display: none`**：它若参与 grid 布局会吃掉 `1fr` 列，把主区挤到未定义的第四列、宽度塌成 56px（实测踩到）。
- **断点 1100px**：低于此宽度二级栏收成浮层（点导航图标展开 + 遮罩），主区占满。依据是 300px 侧栏 + 主区最小可用宽度约 760px。
- **tooltip 必须 `pointer-events: none`**：它出现在图标右侧、正压在二级栏上，不关掉指针事件会把侧栏的点击全吃掉。

资产库内部是第二层两栏：`.lib-tree`（300px，小说选择 + 资产树）| `.lib-detail`（`minmax(0, 1fr)`，详情主区）。章节页与条目详情都是主区视图、互斥显示。

章节页内部是**左区页签 + 右区出片**两栏：左区 `minmax(0, 1.35fr)` | 出片 `minmax(320px, 1fr)`。
左区「分镜 / 角色站位 / 视频提示词」是**三个可切换页签**，同一时刻只显示一个、吃满左区宽度；
右区「出片」（`VideoPromptPanel`）**始终在、不被 tab 化**。两区各自内滚、整页不滚
（`.chapter-panel` / `.chapter-grid` 都带 `min-height: 0`）。

**不做三栏并排**——这是上一版的形态，宽度根本不够：实测 1240px 时站位栏只剩 216px，
Markdown 一行折成两三个字，三块并排不是「同屏对照」而是「三块都看不清」。

左区滚动容器只有一个（`.pane-scroll`），三个面板用 `v-show` 而非 `v-if`：`v-if` 会销毁 DOM，
切回来滚动位置归零、子组件还要重新拉接口。滚动位置**按页签分别记账**（`paneScrollTop`），
共用一个容器时不分开记就是「串位置」——分镜滚到 500px 切站位，站位会从 500px 开始。

**章节页自己的断点是 820px**，低于它左右两栏改上下堆叠（`grid-template-rows` 各占一半、各自内滚）。
**不是 1240px，也不是外壳的 1100px**：外壳收二级栏后主区反而**变宽**（300px 树栏让出来了），
实测 1101px 时左 371 / 右 320，1100px 反而变成左 569 / 421——在 1100px 处堆叠等于在「刚变宽」
的那一刻把并排拆掉。真正撑不住的是 820px 以下（左区掉到 390px 以下，等宽 Markdown 开始频繁折行）。

**左右两区看的是同一份《视频提示词.md》，刷新用共享计数、两边都刷**：编辑入口只在左区，但**右栏编译**仍会改这份文档。所以 `AssetLibrary` 持有一个 `videoPromptRefresh` 计数，两个方向都往它上面加：
- 右栏编译落盘 → `VideoPromptPanel` 发 `saved` → 父级 `+1` → 左区页签重取（否则用户对着过期正文核镜号）；
- 左区保存成功 → `ChapterVideoPrompts` 发 `saved` → 父级 `+1` → **右栏按同一个 `:refresh` 重取**（正文一改，该条出片确认码就失效，右栏不能还挂着旧正文）。

一个计数而不是两条事件互相通知：不会出现「一边刷了另一边没刷」，也不需要两个子组件互相认识。
**不能靠 `notify` 文案里的关键词判断**——早先就是这么写的（`message.includes("已编译")`），文案是给人看的，改一个字（「已编译…」→「编译完成…」）刷新就悄悄失效，而且不会报任何错。语义事件与展示文案分开，改文案不再牵连刷新。
**刷新不能吃掉草稿**：左区页签有未保存修改时，收到 `refresh` 只提示一句、不重取——`load()` 会用磁盘正文覆盖草稿，用户手上刚改的内容无声消失。

**正文只在左区，条目表只在右栏（2026-12-05）**：右栏「编辑正文 / 保存 / 取消」那套先被删掉，随后「正文（只读）」折叠块也一并删除——全文就在同一屏左边，右边再摆一份同样的字是重复，用户还得猜哪份是当前版本。反过来，左区「视频提示词」页签原来那张 MOTION / GROUP 条目表也搬到了右栏「出片」的**开头**：投产时要对着条目核镜号与时长，表在投产那一栏才顺手；左区三个页签口径因此完全一致——只有一份可编辑的 Markdown 正文。右栏结构：投产条目一览（常驻，不随卡片列表滚走）→ 逐条卡片（状态 / 播放器 / 版本 / 投产）→ 技术档案 → 钉底确认区。左区保存成功后父级递增 `refresh`，右栏重取索引（正文一改，该条的出片确认码就失效）。

**回收站是一级视图，不在资产库内部**：`assets/_trash/` 落在小说目录之外，它是跨小说、跨条目的全局视图——删掉整本小说后资产库里已经没有那本书，可回收站还要能看到它、能恢复它。塞进资产库内部在语义上就是错的。所以图标条上是第三个平级入口（带数量角标），二级栏列出各项，主区展示详情与「恢复 / 彻底删除」。

### 布局踩过的坑（都实测复现过）

| 现象 | 根因 | 修法 |
| --- | --- | --- |
| 主区宽度塌成 56px | `.side-mask` 作为 grid 子元素吃掉 `1fr` 列 | `position: fixed` + 默认 `display: none` |
| 资产库右栏宽度为 0 | 侧栏隐藏后栅格仍是三列，`.main` 落进 300px 列 | `.shell.no-side` 改两列 |
| 资产库高度塌成 161px | `height: 100%` 在 flex column 父级里不生效 | `flex: 1 1 auto` + `grid-template-rows: minmax(0, 1fr)` |
| 点提问节点不滚动 | `.thread` 上的 `scroll-behavior: smooth` 让直接设 `scrollTop` 也变平滑动画，无头/低性能环境不推进 | 删掉全局 `scroll-behavior`，偏移手算后直接赋 `scrollTop` |
| 搜索框高 220px | 树栏是 flex column，子项默认拉伸 | 行内控件放进 `.bar-row`（`display: flex`），再给 `.icon-btn { flex: none }` 钉住图标宽度 |
| 树栏按钮竖排占半屏 | 按钮直接放在 `flex-direction: column` 的 `.bar` 里 | 文字按钮改图标并归入 `.bar-row`，与同行控件横排 |
| 长条目名折成三行 | `.entry-dir` 没有截断规则 | `overflow: hidden; text-overflow: ellipsis; white-space: nowrap` |

## 组件逻辑（App.vue）

`<script setup lang="ts">` 里的响应式状态：

| 状态 | 作用 |
| --- | --- |
| `novelTitle` / `content` | 小说名独立输入；章节标题与正文同框，可贴多章 |
| `showAdvanced` | 高级设置开关，默认关闭，全部走后端默认口径 |
| `characterHint` / `propHint` / `sceneHint` | 三类资产的补充要求，分别送后端对应字段 |
| `mode` | 多章模式：`auto` / `assets_only` / `per_type`；`visual_only` 不适用 |
| `targetDuration` / `maxGroups` | 单组目标时长（默认 15 秒）、本次最多出几组（默认 6） |
| `skillOptions` / `selectedSkills` | 技能菜单与勾选结果 |
| `skillNotice` | 菜单加载失败或技能文件格式不合法时的提示 |
| `loading` / `error` / `novelResult` | 请求状态与按章结果 |
| `activeChapter` / `current` | 当前选中的章号与对应产出，结果区所有五类卡片都读 `current` |
| `questions` / `activeNodeId` / `railCollapsed` | 提问节点条：每条用户提问一个锚点，点击滚回该次对话开头 |
| `sessions` / `sessionGroups` / `activeSessionId` | 会话列表（前端预留，后端接口待补，见 PRD FR-20b） |

 mounting 时调 `listSkills()` 拉菜单，按「是否自动装载」排序：显式声明类别的排前面，`manual` 的排后面。前端默认不过滤，全部可见，方便手动点名装载。

`run()` 调 `generateNovel()`，请求体带上当前所有设置。结果顶部是章节页签（后端按「第X章」切分并逐字回拼后的顺序），点选后结果区五类卡片都读 `current`；`totalSeconds` 按当前章的分镜组时长求和，用于核对是否超出一章容量。

## API 封装（api.ts）

两组函数：

```ts
listSkills(categories?: string[]): Promise<SkillCatalogResponse>
generateNovel(req: NovelGenerateRequest): Promise<NovelGenerateResponse>   // 多章主路径
generatePackage(req: GenerateRequest): Promise<GenerateResponse>          // 单章兼容路径

// 会话（M12）
listSessions(includeDeleted = false): Promise<SessionSummary[]>
createSession(title = "新会话"): Promise<SessionDetail>
getSession(id): Promise<SessionDetail>
renameSession(id, title): Promise<SessionDetail>
appendSessionMessage(id, message): Promise<SessionMessage>
deleteSession(id): Promise<SessionDeleteResult>      // 软删，可恢复
restoreSession(id): Promise<SessionDeleteResult>
purgeSession(id): Promise<SessionDeleteResult>       // 彻底删除，不可恢复
chatStream(id, text, handlers): Promise<void>        // 自由对话 SSE
```

都走相对路径 `/api/...`，由 Vite 代理到 8001。非 2xx 时解析 `detail` 字段作为错误信息抛出。

**多章请求字段**：`novel_title` 必填；`chapters`（结构化）与 `content`（旧路径）二选一，`chapters` 优先。其余可选——`character_hint` / `prop_hint` / `scene_hint`、`mode`、`target_duration`、`max_groups`、`skills`、`scene_filter`。

- `chapters: ChapterInput[]`（`{title, content}`）：标题只写名字，序号由后端补。**正文逐字不改**。
- `content`（旧路径）：章节标题必须独占一行且以「第X章」开头，否则后端返回 422；正文里随口提到的章号不会误切。
- 两者都给时以 `chapters` 为准，后端在响应 `warnings[]` 里说明「已忽略 content」——不静默丢弃。

**响应新增 `warnings[]`**：请求层面的取舍说明（如上面那条）。与 `archive.errors` 分开——那个是落盘局部失败。

**响应字段**：`run_id` / `model` / `mock`；五类平铺 `characters` / `props` / `scenes` / `blockings` / `storyboards`；元数据 `latency_ms` / `prompt_version` / `mode` / `llm_calls` / `hints_used` / `injection_warning` / `skills_loaded` / `skills_skipped` / `skills_refs_expanded` / `skills_refs_skipped` / `stages` / `gate_issues` / `total_groups_estimated` / `truncated`。

类型定义与后端 `schemas.py` 的 Pydantic 契约一一对应，关键字段注释：

- `Character.stable_features`：跨场不变的外观特征（疤痕 / 痣 / 配饰 / 身形）。
- `Character.state`：本集状态，换装、伤污、淋湿、持物等阶段变化；无变化为空。
- `Prop.owner`：归属角色名；环境陈设留空——这是「角色道具」的判据。
- `Shot.blocking`：格式为 `谁｜画面位置｜朝向｜机位在轴线哪一侧`。
- `Blocking`：由 `shots[].blocking` 按组聚合而来，不是独立生成，因此与分镜永远一致。
- `stages[]`：每段耗时与产出条数；真实调用时还带 `usage` token 归因。
- `gate_issues[]`：代码机检结果，首版只提示不阻断。

接口语义与模式说明见[后端技术文档](backend.md#接口)。

## 双模式输入与会话（App.vue）

输入框有两种模式，**模式是每条消息的属性**（存进 `mode` 字段），不是会话属性——一个会话里可以既有问答又有生成，历史回看时才分得清哪条是什么。模式选择记在 `localStorage`，切模式不清空另一模式的草稿。

| 模式 | 输入 | 链路 | 产出 |
| --- | --- | --- | --- |
| 自由对话 | 一个文本框 | `POST /api/sessions/{id}/chat`（SSE） | 自然语言回答 |
| AIGC 制作 | 小说名 + 章节卡片 | `generate-novel/stream`（SSE） | 五类结构化产物 |

### 章节卡片

小说名 / 章节标题 / 正文三者分开，用户不用手打「第一章：」：

```ts
interface ChapterCard { key: number; title: string; content: string }
```

- **序号由位置决定**，卡片头显示「第 N 章」只是提示，真正的序号由后端按数组位置补成中文数字。
- **标题可留空**：留空则后端生成 `第N章`；填了名字则变成 `第N章：名字`；填「序章」这类惯用节名则原样保留。
- **提交时丢掉全空卡片**：用户点了几次「+ 添加章节」又没填，不该占一个章节位（`chaptersPayload()` 过滤 `content.trim()`）。
- **至少保留一张**：删到空会让输入区变成一片空白，用户不知道下一步该点什么。

### 会话列表接线

- **懒创建**：点「+ 新建会话」只清空视图、**不发请求**；第一条消息发出时才 `createSession()`。否则每点一次就在磁盘上多一个空会话，列表很快被占满。
- **切换前确认草稿**：`confirmLeaveComposer()` 检查当前输入框有没有未发送内容，有就问一句，别默默清掉。
- **历史消息按 `kind` 渲染**：`result` 消息的 content 是空的（正文存的是指针卡），渲染成一行摘要「已生成《书名》N 章（角色 3 · 道具 2 · …）。结果已归档，去资产库查看与编辑。」；`error` 消息渲染成红色错误气泡。
- **章数角标取 `s.chapters`**，不是 `kind === "result"` 的条数——一次生成三章算三章。
- **删除分两级**：软删（移入回收站、可恢复）与彻底删除（真删盘、不可恢复）用**不同的确认文案**，共用一套会让用户以为彻底删除还能恢复。回收站列表折叠在 `<details>` 里，每项「恢复 / 彻底删除」。

### 通用 SSE 解析（`readSse`）

三条链路（生成 / 出图 / 出片）原本各抄了一份**逐字相同**的解析循环，只有事件分派不同。聊天是第四个调用方，再抄一遍就该抽了：

```ts
readSse(res, (event, payload) => { /* 按 event 名分派 */ })
```

协议细节：帧以 `

` 分隔；一次 `read()` 可能含多帧或半帧，末段留到下一轮；`data:` 可能分多行按 SSE 规范拼接；帧里没有 `event` 或 `data` 就跳过（心跳、注释行）。

## 删除交互（AssetLibrary.vue）

资产库有两级删除，入口分开、确认框共用：

| 颗粒度 | 入口 | 连带删掉 |
| --- | --- | --- |
| 单个资产 | 条目行右侧「删」按钮 | 整个条目目录：资产设定 + 提示词 + 已出图 + 备份副本 |
| 整本小说 | 顶栏「删除本小说」 | 全部资产、章节文档、设定图与视频、任务记录与资损告警流（全局额度账本保留） |

- **确认框必须把代价摆出来**：`detail` 逐项列出连带内容（`16 条资产 · 2 章文档 · 全部设定图与视频 · 任务记录…`），只写「确定删除吗」等于骗用户点。
- **必须说明可恢复**：文案固定写「删除后移入 `assets/_trash/`，不会立即从磁盘消失；需要时可手工挪回」。删除走回收站而非抹盘，用户不知道这点就会以为点了就没了。
- **删除后展示 `trash_path`**：回告里的 `trash_path`（如 `_trash/20261203-192800-冒姓琅琊-角色-王扬`）是找回数据的唯一线索。**删整本小说时这条回告留在内联 notice**（要照着路径去磁盘找回，一闪而过就没了）；**条目级删除只弹一句 toast**（`已删除「王扬」`），它的恢复路径轻、不需要停在屏幕上。
- **整本小说要逐字输入小说名才能确认（2026-12-04）**：`deleteTarget.kind === "novel"` 时确认框多一个输入框（`deleteConfirmText`），必须与 `deleteTarget.key` **逐字相等**（`trim()` 只容错首尾空白，不忽略中间空格、不忽略大小写差异）才启用「确认删除」。条目级删除不加这道摩擦——单条删错了从回收站恢复很轻。
  - **比对的是 `key` 不是 `label`**：`key` 是小说**目录名**（也是 `DELETE /api/assets/novels/{novel}` 实际接受的那个串），`label` 取的是 `title`，两者可能不同。提示里用 `<code>` 显示 `key`，让用户照着输就能对上。
  - **关闭即清空**：取消 / 点遮罩 / 删除成功都走 `cancelDelete()` 或显式清空，否则下次打开会带着上次输的名字——等于绕过防误删。
  - **回车不触发删除**：输入框 `@keydown.enter.prevent`，`autocomplete="off"`；按钮点击是唯一确认路径。`confirmDelete()` 里再判一次 `deleteConfirmed`，程序触发也绕不过去。
  - **无障碍**：`<label for>` + `aria-describedby` 提示 + 不一致时 `aria-invalid`，读屏能听到「请输入小说名 X 以确认删除」。
- **删的是当前打开的条目**：先 `close()` 再刷新，避免停留在已不存在的资源上；删整本小说后自动切到剩下的第一本。
- **回收站入口常驻可点**：图标条上第三个一级入口，**空的时候也显示**（角标只在有内容时出现）。早先只在资产库顶栏写一行灰字「回收站 N 项」，用户既不知道能点、空的时候又完全看不到这个功能——反馈就是「根本没看到回收站」。后来虽然做成了资产库内面板，但位置仍然错了：它是跨小说的全局视图，不是某本小说的附属。
- **树栏只显示条目名**：一行一个条目名（`黄粱`、`夜林`、`永安监狱·重监室`），不再跟 `xxx.md` 文件名。文件名是磁盘细节，用户按名字找东西；要确认具体文件，点进去看详情页的路径面包屑。
- **树栏不显示统计小字**：`8 模板 / 1 已编辑 / 1 章` 这类计数对「找资产」没有帮助，只是噪音。「仅看未完成」这个筛选已经表达了完成度维度。
- **树栏顶栏三段、动作用图标**：`小说下拉 + 刷新图标` / `搜索框 + 展开·折叠图标` / `仅看未完成`。三个动作并排成文字按钮要占两行，而它们高频但不重要——图标 + `title` 够认出，省下的高度留给列表。刷新跟小说名（重载的是这本书），展开折叠跟搜索框（作用于下面这棵树）。
- **「删除本小说」钉在树栏最底部**：全页唯一「一按连带抹掉一本书全部资产」的入口。放在顶部按钮区与「刷新/展开」挤一排，误触代价太大；底部独立成区 + 上方分隔线，找得到但不顺手。
- **条目详情：提示词窄、设定图宽（`0.72fr : 1.28fr`）**：设定图是这页的主体（看图、选版、图生图），提示词是「需要时才读」的附属。1:1 平分会让图挤在半屏，放大还得再点一次大图弹层。现在大图占右栏整宽（实测 630px 栏内 624×435，`object-fit: contain` 不裁切——设定图要看三区域分栏，裁边等于看不到版式）。版本条格子同步放大到 112px，便于直接比对版本差异。窄屏（< 980px）仍退回上下堆叠。
- **树栏不再有缩略图**：46px 缩略图看不清版式，还把行高撑大、挤占名字宽度；看图集中在右侧大框里做。
- **回收站视图（`TrashView.vue`）**：三栏齐全——图标条入口带角标、二级栏「删除的记录」列出各项、主区平铺条目。每项显示 `kind` 徽章（整本小说 / 资产）、可读标签、删除时间（`20261203-192800` → `2026-12-03 19:28`）、文件数、等宽字体的磁盘路径，右侧「恢复 / 彻底删除」。主区头部显示「N 项 · M 个文件」与「清空回收站」。空态显示「回收站是空的」。
- **恢复**：`restoreAssetTrash(name)` 后端会连带补回清单索引；成功后刷新回收站 + 条目列表，并 `emit("novels-changed")` 让对话页下拉同步。
- **彻底删除**：每项「彻底删除」+ 面板头「清空回收站」（无内容时隐藏）。走独立确认框（`.purge-card`，z-index 100），带 ⚠ 图标、红色警示块、按钮写「确认永久删除」——**措辞必须与普通删除区分**，否则用户会以为还能恢复。
- **`danger-ghost` 样式**：红字但不实心红底，hover 才转红底。彻底删除比恢复危险，但不该在列表里一直喊。
- **删小说后要通知 App**：对话页的「已归档小说」下拉由 `App.vue` 独立加载，`AssetLibrary` 通过 `@novels-changed` 事件通知它刷新；`goGenerate()` 切回对话页时也重新拉一次。否则删掉的小说会一直留在下拉里（「删了对话中还有」）。

> **踩过的坑**：`refreshList()` 原本只调 `loadNovels()`，而 `watch(selectedNovel, loadPrompts)` 在小说名没变时不触发——删除后列表停在旧数据上，删掉的条目还挂在树上、点进去 400。修法是显式再调一次 `loadPrompts()`，并在条目仍存在时恢复详情。

## 出图交互（AssetLibrary.vue）

条目行右侧只有一个悬停才浮现的「删」按钮，**没有缩略图**——46px 的图看不清三区域分栏，还把行高撑大、挤掉名字宽度。看图集中在详情页右侧大框：已出过图的显示当前选用版（带 `vN` 角标），点开看大图与 sidecar；没出过图的显示「出图」入口。

出图走**预览 → 确认 → 提交**三步，对应后端的确认码协议：

| 步 | 前端动作 | 用户看到 |
| --- | --- | --- |
| ① 预览 | `previewMedia(promptId)` | 确认弹窗（`MediaConfirmDialog.vue`）：厂商/模型、画幅、提示词字数、预估成本、今日额度、付费开关状态、阻塞项、确认码 |
| ② 确认 | 用户点右下角「生成」 | 确认码随请求原样回传；改过提示词就会失效，弹窗里会提示重新算账 |
| ③ 提交 | `generateMediaStream(...)` | 逐张回推，`media` 事件一到就更新缩略图；`done` 后刷新索引 |

**确认弹窗（不是内联块）**：算账结果走 `MediaConfirmDialog.vue` 居中弹层，**不放在详情右栏底部**。早先它是内联区域：点完「文生图」屏幕上看不出变化，得往下滚过版本条才找得到「确认并生成」——花钱的动作不能藏在滚动条后面。现在与图生图（`RefineDrawer`）一致：左栏看「这一版会出什么」（当前版 + 版本条 + 本次是文生图还是图生图），右栏看账，**主按钮钉在弹窗右下角**，内容再长也在视口内。

- **一处组件、两条入口**：文生图与「图生图写回后的重新算账」都落到同一个弹窗，标题与 `kind` 徽章按 `preview.reference_image_id` 自动切成「文生图确认 / 图生图确认」，不复制两份确认界面。
- **关弹窗不提交**：`@click.self` 与「关闭」都只 `closeMedia()`，不发任何请求；`busy` 期间禁止关闭，避免生成中断在半路。
- **与图生图窗同宽同形、且同尺寸**：两个窗是同一件事的前后两步（图生图写完正文 → 出图确认），宽度 `min(1120px, 94vw)`、高度 `min(88vh, 900px)`、圆角 16px、内边距 `22px 26px` 全部一致，改尺寸必须同时改两处（两处注释里也各写了一遍）。**高度是固定的，不是自适应**——这是用户明确拍板的：两个窗必须看起来完全一样大，而自适应永远让内容少的那一边空着。固定高度后空出来的高度由左栏大图吃掉（`.hero { flex: 1 1 auto; min-height: 0 }` / `RefineDrawer` 的 `.source-frame`），**图容器不画底色**（`transparent`），否则 16:9 的图在更高的容器里 `contain` 上下留出两条色带，就成了「框里还有个框」。窄屏（`880px` / `860px` 断点）把高度放开到 `94vh`，保证 `footer` 按钮仍在视口内。
- **弹窗里不放产品自证式文案**：`footNote` 正常状态返回空串、`<span v-if="footNote">` 收起；文生图那句「只用提示词正文出图，不绑定参考图；旧版保留，新图会作为 vN 加入版本条」已删，`.hint` 只剩图生图的参考图说明（`v-if="isRefine && preview?.reference_image"`，文生图时整个 `<p>` 不渲染）。这类文案在同一个界面已经反复出现过，重复只会稀释真正需要注意的信息（阻塞项、水印警告、失败原因）。**保留** `busy`（「正在提交，别关窗口。」）与失败（「提交失败：确认码可能已失效，点『重新算一次账』拿新码再确认。」）两个分支——它们讲的是「此刻该做什么」，不是复述产品行为。
- **「重新算一次账」只在提交失败后出现**：弹窗打开时账刚算过，正常情况下再点一次与「关掉重开」完全等价，用户只能猜。失败后它才有不可替代的作用——确认码可能已被核销（`submitted=true` 后端记账并作废）、额度可能刚被别处用掉，必须重新 preview 才拿得到新码；此时底部提示同步改成「提交失败：确认码可能已失效，点『重新算一次账』拿新码再确认」。
- **主按钮统一叫「生成」，固定在右下角**：`MediaConfirmDialog` 与 `RefineDrawer` 的主按钮都在右下角、距右 26px / 距底 22px（同一套 `padding` + `justify-content: flex-end`）。两个窗是同一件事的前后两步，主按钮一个在左、一个在右会让手跟着换位置。文案不再写「确认并生成」「确认（复用已有）」——「确认」是内部流程词，用户要做的是「出这张图」。
- **`justify-content: flex-end` 不能省**：只靠左侧元素 `margin-right: auto` 把按钮顶到右边是不成立的，左侧没元素时按钮就在最左下角（实测踩过）。提示文字用 `margin-right: auto` 推到左端，其余元素一起靠右。
- **图生图窗只有一颗按钮，按阶段换动作**：没草案时是「生成」（融合追加描述，不落盘不扣费），有草案后变成「写回正文，去确认出图」。并排两颗会让「生成」和「写回」同时可见，用户容易在没看 diff 时就点写回——写回会真的改提示词正文。
- **图生图的描述框吃满右栏剩余高度**：`flex: 1 1 auto` + `min-height: 160px`，实测从 110px 变成 701px。弹窗固定 880px 高，右栏少说有 700px 可用，只给 110px 等于把空间空着让人在框里转圈。草案出现后描述框让位给 diff（`has-draft` 时固定 120px），diff 区接住剩余高度。
- **别用「算账」这种内部词做按钮文案**：图生图那一步的按钮写「写回正文，去确认出图」，直接说这一步做什么、下一步去哪，而不是「确认改动并重新算账」。

**确认弹窗里必须显示的**（缺一项都算设计不完整）：

- **阻塞项**：`blocking` 非空时按钮直接禁用，并把原因列出来（如提示词缺 `### 可复制提示词`、额度已满）。
- **付费开关**：`allow_paid=false` 时明确写「已关闭（只允许离线 fixture）」，避免用户以为点了就会出真图。
- **预估成本与额度**：`cost_estimate` 为 `null` 时写「未配置（MEDIA_COST_PER_IMAGE）」，不要显示成 0。
- **水印警告**：`warnings` 里有水印提示时高亮，交付前必须关掉重出。
- **确认码**：可选中复制，并注明「改任何参数都会失效」。

**缓存提示**：`cached` 非空时抽屉显示「同参数已有成品（vN），确认后不会重复扣费」，按钮文案变成「确认（复用已有）」。

**两个出图入口（文生图 / 图生图）**：条目行与条目详情头并排两个按钮，左「文生图」（出过图后叫「重新文生图」），右「图生图」。

- **语义必须分开**：「文生图」只吃提示词正文、不绑任何参考图；「图生图」以该条目**当前选中那一版**为参考图。两者在指纹上就不同（参考图 hash 进指纹），不是同一次请求换个说法。
- **为什么并排且图生图在右**：左到右是「从零出一张 → 拿这张改」的自然顺序；两个都是花钱动作，图生图用 accent 描边区分，免得被当成同一个按钮点两次。
- **`openMedia` 的参考图必须显式传**：`openMedia(promptId, referenceImageId = "")` 不再从 `activeReferenceId` 读残留——刚做过一次图生图再点「文生图」，残留参考图会让这次静默变成图生图（多花一次钱、也不是用户要的那张）。反过来「重新预览」必须传回 `activeReferenceId`，否则图生图会被降级成文生图。
- **没有图时图生图禁用**，`title` 写「还没有设定图，先用文生图出一张」。

**版本条只做选择**：缩略图下方**不再各挂一个按钮**——横向列出该条目所有版本，点一下只切换当前选用版（旧图不删，随时可退），选好后再点右上「图生图」以该版为参考。早先每格下面挂「迭代」，选版和动手是同一个位置，点错一格就是拿错参考图出一版废片（照样扣费）。`prompt_stale` 为真时提示「提示词在上次出图后改过，当前图不代表最新提示词」。
**选版不弹提示条**：`pickImage()` 只改 selected 标记 + 重载列表，不调 `notify`。选中结果已由缩略图的 `active` 描边 + `✓` 角标即时表达，再弹一条顶部横幅是重复反馈，还会把「保存编辑」这类真正需要注意的状态提示挤走。`notice` 仍承载出图完成、refine 写回、保存编辑、复制失败等状态变更反馈，不要顺手删掉机制本身。

**读图**：一律走 `mediaFileUrl(novel, path)`（即 `/api/media/file?novel=&path=`），不直接拼磁盘路径；后端会校验越界与非图片后缀。

## 轻量反馈：toast 泡泡（useToast.ts + ToastHost.vue）

「已复制」「保存成功」「出图完成」这类**看到了就够**的反馈走全局 toast，不再插进文档流。

- **为什么换**：原先这些消息走页面内联的 `notice` 条，插在内容里——一出现就把下面的正文顶下去、消失又弹回来。
  读长文时每复制一次抖一下，比没有反馈更烦。`position: fixed` 的泡泡不占文档流、`pointer-events: none` 不吃点击，
  出现与消失对布局零影响。
- **只此一处**：`useToast.ts` 是单例状态（一个 `message` ref），`ToastHost.vue` 是唯一渲染点，挂在 `AppShell.vue`
  根上。**不要**在三个组件里各写一份 fixed 泡泡——位置、层级、动画会各不一样。
- **单例 + 重置计时，不排队不叠加**：连续触发时直接用新文案覆盖旧的并重置计时器。连点三次复制不会在屏幕上
  叠三层同样的字——「同一个位置换了一句话」比「三条一模一样的话往下堆」清楚得多。停留 1800ms 后淡出。
- **位置与动效**：底部居中（离正文远、离刚刚的操作近，且不挡章节页底部的扣费确认区）。淡入淡出 + 6px 上浮；
  `prefers-reduced-motion: reduce` 下只留透明度变化、去掉位移。
- **无障碍**：`role="status"` + `aria-live="polite"`，读屏会念但不打断当前朗读；泡泡不接收焦点。

**哪些走 toast、哪些留在内联**（边界是「需不需要停下来读」）：

| 走 toast（即时确认） | 留在内联（要读、要照着做） |
| --- | --- |
| 复制成功 / 失败 | 接口报错（`.err` / `.block-line`）——要能读完、能复制原因去查 |
| 保存成功（图片提示词 / 章节文档 / 视频提示词） | 删整本小说的回告（带 `trash_path`，要照着去磁盘找回） |
| 出图完成、选版、图生图写回正文 | 保存失败的原因（后端结构校验的具体缺项） |
| 出片完成、取回、选用版本 | 回收站「恢复 / 彻底删除」的回告（带补回索引数、永久消失的文件数） |
| 条目级删除（`已删除「王扬」`） | 「有未保存的修改」提示条与未保存保护弹框 |

对应改动：`AssetLibrary.vue`、`ChapterAssetDrawer.vue` 的内联 `notice` 只剩「删整本小说的 `trash_path`」一处，
挂在 `main` 顶部（删完小说后详情区是空的，提示挂在详情里会看不见）；`TrashView.vue` 的 notice 整块保留。
**死代码一并清掉**：`.detail-panel > .notice` / `.chapter-panel > .notice` 的 `flex: none`、`ChapterAssetDrawer` 的
`.notice` 样式与 `.editor-drawer > .notice` 的 flex 规则都已删除。

## 提示词编辑器撑满（AssetLibrary.vue + ChapterAssetDrawer.vue）

「可复制提示词（Markdown）」那个 `<textarea class="editor">` 是**撑满容器剩余高度**的，不是固定 `rows` 的小方块。三处同一套口径，**必须一起改**：

| 位置 | 容器 | 实现 |
| --- | --- | --- |
| 资产库条目详情页左栏 | `.detail-panel .prompt-col` | 面板定高 → `.detail-grid` `flex: 1 1 auto` → 栏 flex column → textarea `flex: 1 1 auto` |
| 对话页章节资产抽屉 | `.editor-drawer`（`ChapterAssetDrawer.vue`） | 抽屉 flex column → textarea `flex: 1 1 auto` |
| 章节页左区三个页签 | `.pane-fill`（`AssetLibrary.vue` / `ChapterVideoPrompts.vue`） | 面板 flex column + `height: 100%` + `min-height: 0` + `overflow: hidden` → textarea `flex: 1 1 auto`；滚动归 textarea 自己，`.pane-scroll` 只当外框 |

**为什么选「左栏定高 + textarea 内滚」，不选「整页滚」**：

- 撑满的前提是**有确定高度可分**。`flex: 1` 在 `height: auto` 的父级里分配不到任何剩余高度，只会按 `rows="14"` 塌回那个小方块——所以必须先把面板/抽屉定高。
- 一旦 textarea 内部能滚，整页再滚就是**两套滚动条打架**：滚轮悬在 textarea 上滚正文、悬在外面滚页面，用户永远不知道自己滚到哪儿了。早先的口径正是「`.lib-detail` 整页滚 + `.detail-col { overflow-y: visible }`」，改撑满后必须一并收掉。
- 收掉整页滚之后顺带对上 `AGENTS.md` 的硬约束「整页不滚 + 滚动区 `min-height: 0`」，条目详情页和章节页（`.chapter-panel`）从此是同一套布局范式，不再有两种。

**几个不能省的细节**：

- `.detail-panel` 要 `flex: 1 1 auto`（跟 `.chapter-panel` 一样），子项 `.drawer-head` / `.path` 要 `flex: none`。否则视口一矮，flex 会先压缩标题行，把「返回」按钮和路径行挤成半高。
- `.detail-panel .detail-grid` 写 `min-height: 320px` 而**不是 `0`**：grid 项默认 `min-height: auto` 会被内容（十几屏提示词）撑破、定高当场失效，必须给显式下限盖掉 `auto`；而 `0` 会让极矮视口下两栏一起塌到看不见，320px 是「图还能看出三区域分栏、提示词还能读几行」的实测下限。视口再矮由 `.detail-panel` 自身 `overflow-y: auto` 兜底。
- textarea 的 `resize` 在定高模式下是 **`none`**：它已是 flex 项，手动拖出来的 `height` 会被 flex 重新分配覆盖，表现为「把手拖了没反应」——留一个拖不动的把手比没有更糟。窄屏/矮屏退回「按内容排」时才恢复 `resize: vertical`（那时没有剩余高度可分配，手动拖才有意义）。
- 旧的 `.detail-panel .editor { max-height: 46vh }` 必须删掉：那是为「整页滚」定的上限，留着会在高视口下把 textarea 又截回小方块。
- 「模板对照」块（`.compare`）插在 textarea 和按钮之间，展开时占一块高度：给 `flex: 0 1 auto` + 内滚 + `max-height: 40%`，让它自己滚而不是把 textarea 挤成 0。
- 章节页的 `.pane-fill` 额外要注意 **`height: 100%` 不能省**：`.pane-scroll` 是 `overflow: auto` 的块容器，子项默认按内容高排——只写 `flex: 1` 的话父级没有「剩余高度」可分，textarea 会塌回默认行数，看起来像「撑满没生效」。同时 `.pane-fill` 必须 `overflow: hidden`，否则它自己又变成一个滚动容器，和 textarea 的内滚打架。

**窄屏 / 矮屏回退**：

- 资产库 `< 900px`（沿用已有的 `.detail-grid` 堆叠断点，不新开）：两栏上下堆叠后没有并排栏高可分配，`.detail-grid` 退回 `flex: none`，textarea 回到固定高度（`height: 46vh` + `min-height: 240px` + `resize: vertical`），由 `.detail-panel` 整体滚。
- 章节资产抽屉用 `@media (max-height: 560px)`：抽屉高度不足以让「撑满」有意义时（手机横屏 + 软键盘），退回固定高度 + 可拖 + 抽屉整体滚。它按**高度**而不是宽度判断——抽屉宽度本来就随视口缩放，撑满失效的真正原因是高度不够；560px = 抽屉固定部分约 210px + 一个还能读的正文区（约 350px）再往下留的余量。

## 视频投产交互（章节页右栏 + useVideoProduction.ts）

**入口：资产库 → 章节 → 章节页右栏「出片」**。出片不是独立页面，也不是章节页头上的按钮——
它是章节这一步的出口，和左区的《分镜》《角色站位》《视频提示词》放在同一屏。面板以**章节**为单位组织，
因为正文在 `章节/<章节>/视频提示词.md`，而 `MOTION-...` 是章内编号（跨章会重号）。

**为什么从弹框搬进页面**：早先「出片」是章节面板头的一个按钮，点开弹一层 1240px 的居中大框，
把分镜整个盖住。而投产前恰恰要对着分镜核对这一条拍的是什么（镜号、时长、生成方式），于是
用户只能在「看分镜」和「点投产」之间反复关开。搬进页面后「读分镜 → 看站位 → 点投产」同屏完成。

**页面结构（`AssetLibrary.vue` 的 `.chapter-grid`）**：

| 栏 | 内容 | 说明 |
| --- | --- | --- |
| 左 | 三页签：《分镜.md》/《角色站位.md》/《视频提示词.md》**均可编辑** | `minmax(0, 1.35fr)`，一次只显示一块、吃满左区宽度 |
| 右 | 出片（`VideoPromptPanel.vue`） | `minmax(320px, 1fr)`，列表内滚 + 确认区钉底 |

**左区为什么是页签而不是三块并排**：并排是上一版的形态，实测宽度根本不够——1240px 时站位栏
只剩 216px，Markdown 一行折成两三个字；1101px 更是 137px。三块并排不是「同屏对照」，是
「三块都看不清」。改成页签后同屏仍然同屏（右边出片一直在），但每次只有一块占满宽度。

- **整页不滚**：`.chapter-panel` 是 `flex: 1 1 auto; min-height: 0; overflow: hidden`，`.chapter-grid`
  是 `flex: 1 1 auto; min-height: 0` 的栅格，两区各自 `min-height: 0` 内滚。子面板若按内容撑开，
  `<pre>` 里十几屏的分镜会把整页拉长、破掉「整页不滚」这条硬约束。
- **左区只有一个滚动容器**（`.pane-scroll`，`flex: 1 1 auto; min-height: 0; overflow: auto`）。
  三个面板用 `v-show` 挂载（`v-if` 会销毁 DOM，切回来滚动位置归零、`ChapterVideoPrompts` 还要
  重新拉接口）。共用容器就得**按页签分别记滚动位置**（`paneScrollTop`），否则分镜滚到 500px
  切站位，站位会从 500px 开始——那是「串位置」不是「记住位置」。
- **三个页签都可编辑（2026-12-04）**：分镜 / 角色站位 / 视频提示词从只读 `<pre>` 改成 `<textarea class="editor pane-editor">`，
  沿用本文档「提示词编辑器撑满」的同一套口径——但落点不同：章节页的滚动容器是 `.pane-scroll`（三页签共用、负责
  「切页签保留位置」），编辑器还要在面板内部再分配高度。两者不能同时当滚动容器，所以编辑面板加 `.pane-fill`
  （`display: flex; flex-direction: column; height: 100%; min-height: 0; overflow: hidden`），把高度让给 textarea，
  滚动交给 textarea 自己。**`height: 100%` 不能省**：`.pane-scroll` 是 `overflow: auto` 的块，子项默认按内容高排，
  textarea 的 `flex: 1` 分不到任何剩余高度，会塌回默认行数。
- **草稿状态按页签独立、放父级**：分镜 / 角色站位的草稿在 `chapterDrafts`（父级），视频提示词的草稿在子组件
  （它自己持有 id 与 `items[]`）。放父级而不是各页签里，是因为草稿要活得比「页签显示状态」更久：用户可能先改分镜、
  切去改站位、再切回来。草稿与磁盘正文（`chapterDocs`）**分开存**：`chapterDocs` 只作基线，否则一次误输入就把基线
  覆盖掉，「撤销修改」无从还原、也判断不出有没有改过。
- **未保存标记**：页签上有圆点（`.dirty-dot`，配 `.sr-only` 文本给读屏）、章节头有「未保存」徽标、编辑器标题行有
  「· 有未保存的修改」。**只给圆点不给数字**——它是提醒，不是任务清单。
- **未保存保护拦三个动作，不拦切页签**：切章 / 关章节页 / 切小说会弹确认框（留下继续编辑 / 丢弃修改 / 保存并离开）。
  切页签不弹：`v-show` 保住了草稿，切走再切回内容还在，弹框只会变成噪音。切小说时**必须先把下拉拨回去**再问用户
  （用一个一次性 `revertingNovel` 标记挡住 watch 自触发），否则 `selectedNovel` 一旦变成新书，`loadPrompts` 立刻
  按新书重拉、`openChapter` 被清掉，草稿既丢又可能被写到新书目录去。
- **两种保存走两个接口**：分镜 / 角色站位走 `PUT /api/assets/novels/{novel}/document?path=`（`saveAssetDocument`，
  直接改主文件）；视频提示词走 `PUT /api/assets/video-prompts/{id}`（`saveVideoPrompt`，后端做结构校验、置 `edited`、
  重解析 `items[]`）。**失败必须显示后端原因**（`chapterSaveError` / `saveError` 按文档分开存，不互相覆盖），
  不能吞成「保存失败」——`validate_video_body` 会指出缺哪个 `## MOTION-...`、缺 `### 可复制提示词`，那正是用户要补的。
- **对话页的章节文档抽屉仍只读**：`ChapterAssetDrawer.vue` 的「章节文档」弹层只是「生成完顺手看一眼」，编辑统一
  去资产库章节页。再放一个编辑器就是第二个入口，同一份文档两处可改，用户分不清哪边是当前版本。
- **章节文档只能编辑已存在的文件**：后端不接受新建。凭空造一份 `分镜.md` 会让归档层把它当成「已有内容」保护起来，
  之后重跑生成再也写不进去。所以面板在没有该文档时显示空态而不是空编辑框。
- **章节页断点是 820px**，低于它左右两栏改上下堆叠（`grid-template-rows: minmax(0,1fr) minmax(0,1fr)`，
  两块各自内滚）。**不是 1240px，也不是外壳的 1100px**：外壳收二级栏后主区反而**变宽**（300px 树栏
  让出来了）。实测（主区 = 视口 − 56 图标条 − [300 树栏] − 40 内边距 − 14 gap，左 1.35fr : 右 1fr）：
  1101px 时左 371 / 右 320，1100px 反而变成左 569 / 421——在 1100px 处堆叠等于在「刚变宽」的那一刻
  把并排拆掉。真正撑不住的是 820px 以下（左区掉到 390px 以下，等宽 Markdown 开始频繁折行）。
  **两个断点约束的对象不同**，不要为了「统一」把它们并成一个。

**出片栏结构**（自上而下）：顶部标题（**投产**条目数、已出/待投、合计秒数）+「重新编译」（**没有「编辑正文」**，编辑在左区）；
**投产条目一览表**（常驻在列表之上，不随卡片滚走）：条目 / 类型 / 时长 / 分镜 / 生成方式 / 分组一张表看全，
被 GROUP 吸收的碎片镜灰显（读得到、能对上正文，但不计入投产条目）；中间逐条卡片，
每条显示 `MOTION-EP001-001` / `GROUP-EP001-01`、`MOTION`/`GROUP` 徽章、时长、分镜号、生成方式、
任务状态、已出片播放器与版本 chip；底部确认区（预览回告）钉在栏底，滚列表时不会跑丢；
「技术档案」默认收起——这一栏要优先留给条目与确认。**正文（含只读）已整块移除**：全文在左区「视频提示词」页签里，同屏重复显示两份只会让人分不清哪份是当前版本。
**这张表原在左区**（2026-12-05 搬来）：投产时要对着条目核镜号与时长，表在投产那一栏才顺手；左区三个页签也因此口径一致——只有一份可编辑正文。
计数口径与后端 `_chapter_video_progress` 对齐：分母是投产条目（GROUP + 未被吸收的 MOTION），碎片镜不计入，否则「已出完片」永远不成立。

**两态编辑**与图片提示词同款：`draft` → `edited`（改过）。**改过的条目重跑编译不会被覆盖**——
这条和图片侧共用同一套 `asset_store` 语义，否则一次重跑就把人工改的动作描述冲掉。

**定稿已取消（2026-12-04）**：原先的 `approved` 状态、「定稿」按钮、「仅看未定稿」筛选全部删除。
理由：`approved` 唯一独立的作用是「归档不覆盖」，而 `edited` 做的是同一件事（`archive.py` 里两个
状态走同一分支），产出侧（`app/media/`）也从不检查它——所以它只是让人多点一次按钮。

**绿标改由事实推导**，不再由人手工声明：

| 对象 | 变绿条件 | 数据来源 |
| --- | --- | --- |
| 角色 / 场景 / 道具 | 出过设定图 | `PromptEntry.has_image`（后端从 `manifest.images[]` 推导） |
| 章节 | 本章该投产的条目全都有成片 | `ChapterEntry.videos_complete`（后端交叉比对 `video_prompts[].items` 与 `videos[]`） |

章节的分母是**投产条目**，不是分镜数：碎片镜（<4s）不能独立投产，只能随 `GROUP-...` 合生
（`video_service.preview` 会拒绝并指出它属于哪个组），算进分母会让整章永远显示未完成。
CSS 类名也从 `.entry-btn.approved` 改成 `.entry-btn.done`——它表达的是完成度，不是审批状态。

**逐条投产**（一条任务 = 一个 `MOTION` 或 `GROUP`），和后端确认码协议一一对应：

| 步 | 前端动作 | 用户看到 |
| --- | --- | --- |
| ① 预览 | `previewVideo(novel, entryId, chapter)` | 确认区：模型/时长/画幅/预估费用/今日视频额度/确认码/阻塞项 |
| ② 确认 | 点「确认并出片（扣费）」 | 确认码原样回传；改时长或正文即失效 |
| ③ 提交 | `generateVideoStream(...)` | 按 `phase` 推进度（`submit` → `submitted` → `polling` → `saving`），完成后该条下方直接出播放器 |

- **`novel` + `chapter` 必须一路带全**：`MOTION-EP001-001` 是**章内编号**，第1章和第2章都有，
  不同小说之间也会重号（AGENTS.md B-16）。组件的每个请求（编译 / 预览 / 提交 / 重跑 / 收尾）
  都把两者一起送出，绝不只传 `entry_id`；确认区头部也把章节名标出来，否则用户光看 id 分不清在投哪一章。
- **状态文案只有一份**：`VIDEO_STATE_LABEL`（待确认 / 已确认 / 已提交 / 轮询中 / 已完成 / 已收集 / 失败），
  列表、确认区、详情三处共用，避免同一状态三种说法。
- **失败只重跑该条**：`isRetryable(state)` 为真才给「重跑」按钮，重跑走重新预览 → 确认，不直接复用旧确认码；其它条不受影响。
- **轮询中可收尾**：`submitted` / `polling` 状态给「收尾取回」按钮，调 `collect` 按 `provider_job_id` 取既有结果，**不重复计费**。
- **已出片**：该条下方是 `<video controls>` + 版本 chip（`v1` / `v2`…）+「档案」按钮。片源走 `videoFileUrl(novel, path)`，后端校验越界并支持 Range。
- **切版**：点 chip 调 `/api/media/videos/{id}/select`，同条目其它版本自动取消选用；旧片不删，随时能退。
- **重新出片**：已有版本时按钮文案变「重新出片」，出的新版自动成为当前版。
- **切章/离开章节必须清确认区**：组件 `watch(novel, chapter)` 时调 `resetLocalState()` 关掉
  `videoPreview`、退出编辑态。`confirmVideo` 用的是后端回告的 novel/chapter（不会串章），
  但「界面上挂着别的章的确认码」本身就是误导；编辑态同理，留着会让下一次保存写错文档。

**一个界面口径上的坑**：片库索引 `videos[]` 只在章节页打开时由 `loadVideos(novel)` 一次性拉回并按
`entry_id` 分桶（`videosOf`）。所以**在章节页之外产生的片子（例如脚本直调后补登记）必须重开章节页才会出现**
——面板不会自己轮询片库，它只轮询「还没到终态的任务」。

