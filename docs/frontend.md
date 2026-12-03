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
│   ├── App.vue              # 生成页：输入、高级设置、技能勾选、结果展示（对话形态）
│   ├── AssetLibrary.vue     # 资产库页：条目树、提示词编辑、章节弹框、出图（缩略图/版本条/确认抽屉）、删除
│   ├── ChapterAssetDrawer.vue # 章节页签下的资产抽屉（按章看角色/场景/道具）
│   ├── VideoPromptPanel.vue # 视频提示词 + 投产面板：MOTION/GROUP 列表、逐条投产、播放器与版本切换
│   ├── RefineDrawer.vue     # 图生图返修抽屉：以上一版为参考重出
│   ├── ResultView.vue       # 五类产出卡片
│   ├── useAssetMedia.ts     # 出图状态与请求（预览/提交/版本切换/sidecar）
│   ├── useVideoProduction.ts # 视频投产状态与请求（预览/提交/轮询/收尾取回/重跑/选版）
│   ├── api.ts               # 类型定义 + fetch / SSE 封装
│   ├── theme.ts             # 主题（深/浅）切换
│   ├── main.ts              # 挂载 Vue 应用
│   └── vite-env.d.ts        # Vite 环境类型
├── index.html
├── vite.config.ts           # /api 代理到 localhost:8001
└── tsconfig*.json
```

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

 mounting 时调 `listSkills()` 拉菜单，按「是否自动装载」排序：显式声明类别的排前面，`manual` 的排后面。前端默认不过滤，全部可见，方便手动点名装载。

`run()` 调 `generateNovel()`，请求体带上当前所有设置。结果顶部是章节页签（后端按「第X章」切分并逐字回拼后的顺序），点选后结果区五类卡片都读 `current`；`totalSeconds` 按当前章的分镜组时长求和，用于核对是否超出一章容量。

## API 封装（api.ts）

三个函数：

```ts
listSkills(categories?: string[]): Promise<SkillCatalogResponse>
generateNovel(req: NovelGenerateRequest): Promise<NovelGenerateResponse>   // 多章主路径
generatePackage(req: GenerateRequest): Promise<GenerateResponse>          // 单章兼容路径
```

都走相对路径 `/api/...`，由 Vite 代理到 8001。非 2xx 时解析 `detail` 字段作为错误信息抛出。

**多章请求字段**：`novel_title`、`content` 必填，其余可选——`character_hint` / `prop_hint` / `scene_hint`、`mode`、`target_duration`、`max_groups`、`skills`、`scene_filter`。`content` 里章节标题必须独占一行且以「第X章」开头，否则后端返回 400；正文里随口提到的章号不会误切。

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

## 删除交互（AssetLibrary.vue）

资产库有两级删除，入口分开、确认框共用：

| 颗粒度 | 入口 | 连带删掉 |
| --- | --- | --- |
| 单个资产 | 条目行右侧「删」按钮 | 整个条目目录：资产设定 + 提示词 + 已出图 + 备份副本 |
| 整本小说 | 顶栏「删除本小说」 | 全部资产、章节文档、设定图与视频、任务记录与资损告警流（全局额度账本保留） |

- **确认框必须把代价摆出来**：`detail` 逐项列出连带内容（`16 条资产 · 2 章文档 · 全部设定图与视频 · 任务记录…`），只写「确定删除吗」等于骗用户点。
- **必须说明可恢复**：文案固定写「删除后移入 `assets/_trash/`，不会立即从磁盘消失；需要时可手工挪回」。删除走回收站而非抹盘，用户不知道这点就会以为点了就没了。
- **删除后展示 `trash_path`**：回告里的 `trash_path`（如 `_trash/20261203-192800-冒姓琅琊-角色-王扬`）是找回数据的唯一线索，notice 里原样带出。
- **删的是当前打开的条目**：先 `close()` 再刷新，避免停留在已不存在的资源上；删整本小说后自动切到剩下的第一本。
- **回收站入口常驻可点**：顶栏一个「回收站」按钮，**空的时候也显示**。早先只在有内容时渲染一行灰字「回收站 N 项」，用户既不知道能点、空的时候又完全看不到这个功能——反馈就是「根本没看到回收站」。
- **回收站面板**：点开是居中大框，每项显示 `kind` 徽章（整本小说 / 资产）、可读标签、删除时间（`20261203-192800` → `2026-12-03 19:28`）、文件数、等宽字体的磁盘路径，右侧「恢复」按钮。空态显示「回收站是空的」。
- **恢复**：`restoreAssetTrash(name)` 后端会连带补回清单索引；成功后刷新回收站 + 条目列表，并 `emit("novels-changed")` 让对话页下拉同步。
- **彻底删除**：每项「彻底删除」+ 面板头「清空回收站」（无内容时隐藏）。走独立确认框（`.purge-card`，z-index 100），带 ⚠ 图标、红色警示块、按钮写「确认永久删除」——**措辞必须与普通删除区分**，否则用户会以为还能恢复。
- **`danger-ghost` 样式**：红字但不实心红底，hover 才转红底。彻底删除比恢复危险，但不该在列表里一直喊。
- **删小说后要通知 App**：对话页的「已归档小说」下拉由 `App.vue` 独立加载，`AssetLibrary` 通过 `@novels-changed` 事件通知它刷新；`goGenerate()` 切回对话页时也重新拉一次。否则删掉的小说会一直留在下拉里（「删了对话中还有」）。

> **踩过的坑**：`refreshList()` 原本只调 `loadNovels()`，而 `watch(selectedNovel, loadPrompts)` 在小说名没变时不触发——删除后列表停在旧数据上，删掉的条目还挂在树上、点进去 400。修法是显式再调一次 `loadPrompts()`，并在条目仍存在时恢复详情。

## 出图交互（AssetLibrary.vue）

资产库里每个条目行右侧是「缩略图 + 出图按钮」。已出过图的条目显示当前选用版的缩略图（带 `vN` 角标），点开看大图与 sidecar；没出过图的只显示「出图」入口。

出图走**预览 → 确认 → 提交**三步，对应后端的确认码协议：

| 步 | 前端动作 | 用户看到 |
| --- | --- | --- |
| ① 预览 | `previewMedia(promptId)` | 确认抽屉：厂商/模型、画幅、提示词字数、预估成本、今日额度、付费开关状态、阻塞项、确认码 |
| ② 确认 | 用户点「确认并生成」 | 确认码随请求原样回传；改过提示词就会失效，抽屉里会提示重新预览 |
| ③ 提交 | `generateMediaStream(...)` | 逐张回推，`media` 事件一到就更新缩略图；`done` 后刷新索引 |

**确认抽屉里必须显示的**（缺一项都算设计不完整）：

- **阻塞项**：`blocking` 非空时按钮直接禁用，并把原因列出来（如提示词缺 `### 可复制提示词`、额度已满）。
- **付费开关**：`allow_paid=false` 时明确写「已关闭（只允许离线 fixture）」，避免用户以为点了就会出真图。
- **预估成本与额度**：`cost_estimate` 为 `null` 时写「未配置（MEDIA_COST_PER_IMAGE）」，不要显示成 0。
- **水印警告**：`warnings` 里有水印提示时高亮，交付前必须关掉重出。
- **确认码**：可选中复制，并注明「改任何参数都会失效」。

**缓存提示**：`cached` 非空时抽屉显示「同参数已有成品（vN），确认后不会重复扣费」，按钮文案变成「确认（复用已有）」。

**版本条**：抽屉底部横向列出该条目所有版本，点一下切换当前选用版（旧图不删，随时可退）。`prompt_stale` 为真时提示「提示词在上次出图后改过，当前图不代表最新提示词」。

**读图**：一律走 `mediaFileUrl(novel, path)`（即 `/api/media/file?novel=&path=`），不直接拼磁盘路径；后端会校验越界与非图片后缀。

## 视频投产交互（VideoPromptPanel.vue + useVideoProduction.ts）

入口：资产库 → 点章节 → 章节弹框右上「出片」。面板以**章节**为单位组织，因为正文在 `章节/<章节>/视频提示词.md`，而 `MOTION-...` 是章内编号（跨章会重号）。

**面板结构**：左侧是条目列表，每条显示 `MOTION-EP001-001` / `GROUP-EP001-01`、`MOTION`/`GROUP` 徽章、时长、分镜号、生成方式；右侧是这份文档的正文（只读查看或「编辑正文」）。

**三态编辑**与图片提示词同款：`draft` → `edited`（改过）→ `approved`（定稿）。**改过或定稿的条目重跑编译不会被覆盖**——这条和图片侧共用同一套 `asset_store` 语义，否则一次重跑就把人工改的动作描述冲掉。

**逐条投产**（一条任务 = 一个 `MOTION` 或 `GROUP`），和后端确认码协议一一对应：

| 步 | 前端动作 | 用户看到 |
| --- | --- | --- |
| ① 预览 | `previewVideo(novel, entryId, chapter)` | 确认抽屉：模型/时长/画幅/预估费用/今日视频额度/确认码/阻塞项 |
| ② 确认 | 点「确认并出片」 | 确认码原样回传；改时长或正文即失效 |
| ③ 提交 | `generateVideoStream(...)` | 按 `phase` 推进度（`submit` → `submitted` → `polling` → `saving`），完成后该条下方直接出播放器 |

- **状态文案只有一份**：`VIDEO_STATE_LABEL`（待确认 / 已确认 / 已提交 / 轮询中 / 已完成 / 已收集 / 失败），列表、抽屉、详情三处共用，避免同一状态三种说法。
- **失败只重跑该条**：`isRetryable(state)` 为真才给「重跑」按钮，重跑走重新预览 → 确认，不直接复用旧确认码；其它条不受影响。
- **轮询中可收尾**：`submitted` / `polling` 状态给「收尾取回」按钮，调 `collect` 按 `provider_job_id` 取既有结果，**不重复计费**。
- **已出片**：该条下方是 `<video controls>` + 版本 chip（`v1` / `v2`…）+「档案」按钮。片源走 `videoFileUrl(novel, path)`，后端校验越界并支持 Range（拖动进度条不整段重下）。
- **切版**：点 chip 调 `/api/media/videos/{id}/select`，同条目其它版本自动取消选用；旧片不删，随时能退。
- **重新出片**：已有版本时按钮文案变「重新出片」，出的新版自动成为当前版。

**一个界面口径上的坑**：片库索引 `videos[]` 只在面板打开时由 `loadVideos(novel)` 一次性拉回并按 `entry_id` 分桶（`videosOf`）。所以**在面板之外产生的片子（例如脚本直调后补登记）必须重开面板才会出现**——面板不会自己轮询片库，它只轮询「还没到终态的任务」。
