# 后端技术文档

面向开发者：配置、接口契约、调用链、机检规则、技能装载、日志分析与目录结构。产品效果与启动方式见[根 README](../README.md)，项目约定与红线见[AGENTS.md](../AGENTS.md)。

后端当前做一件事：**贴一段小说章节，出五类文生文描述**——角色 / 角色道具 / 场景 / 角色站位 / 分镜组（每组合成 4–15 秒，模型单条上限）。内部按依赖顺序跑两段：先拆视觉设定，再带着已定稿的设定写站位与分镜。文生文走 LangChain 1.x，输出仍是「JSON 文本 + 容错解析 + Pydantic 强校验」。

## 开发环境（uv）

整个仓库只有 `backend/` 一个 Python 项目，环境是 `backend/.venv`，由 uv 单独管理：解释器是 uv 托管的 CPython 3.12.16（不装进系统），`pyvenv.cfg` 里 `include-system-site-packages=false`，site-packages 只有 venv 自己那一处，与系统 Python 和其它项目的 venv 互不相通。版本由 `backend/.python-version` 固定为 3.12。

```bash
cd backend
uv sync --frozen       # 按 uv.lock 精确安装运行依赖 + dev 工具，不重新解析、不改 lock
uv run python -V       # Python 3.12.16，别直接敲 python3
```

项目内的命令一律加 `uv run`（自动用这个 venv，无需手动 activate）：

```bash
uv run uvicorn app.main:app --reload --port 8001
uv run python -m unittest discover -s tests                 # 全量单测，124 个；tests/ 已 gitignore，不入库
uv run ruff check app tests                                # 门禁；ruff 已锁在 dev 组，不必再 uvx
uv run python skills/short-drama/scripts/creator_markdown_check.py 剧集/EP001 --project-root .. --partial
```

技能库脚本只依赖标准库，复用同一个 venv 即可，不需要再建一套环境，也不该落到系统 `python3` 上。

- 改依赖：`uv add <包>` / `uv add --dev <包>`，会同步更新 `pyproject.toml` 与 `uv.lock`，两个文件都要提交。
- 换机器或重建：`uv venv --clear --python 3.12 --prompt ai-skit-backend && uv sync --frozen`。`.venv` 已在 `backend/.gitignore` 里，不入库。
- PyCharm 2025.1：项目解释器注册为 `uv (ai_skit)`，指向 `backend/.venv/bin/python`；改完 SDK 配置要重启 IDE 才生效。

## 配置：`backend/.env`（全项目唯一一份）

运行时只读这一份 `.env`。配置类用绝对路径锚定 `backend/`，从仓库根目录或 `backend/` 启动读到的都是同一份。该文件已被忽略、不会入库；新克隆没有它也能跑——所有键都有默认值，空 key 会自动进 mock 模式。

按下面的骨架新建或补全：

```dotenv
# 文生文通道（LangChain）
# provider=openai 走 OpenAI 兼容端点；换成 anthropic / google_genai 等时
# 需另装对应集成包（如 uv add langchain-anthropic），base_url 对非兼容端点无效
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.deepseek.com
LLM_API_KEY=
LLM_MODEL=deepseek-flash
LLM_MOCK=false
# 单次调用：温度 / 超时秒数 / SDK 重试次数 / batch 并发上限
LLM_TEMPERATURE=0.2
LLM_TIMEOUT=120
LLM_MAX_RETRIES=2
LLM_MAX_CONCURRENCY=3
# 日志：默认只记 INFO 到 stderr；分析提示词时把 LEVEL 改成 DEBUG，
# 并给 LOG_DIR 一个目录即可追加 JSON 行日志（自带轮转，保留 7 天）
LLM_LOG_LEVEL=INFO
LLM_LOG_DIR=
LLM_LOG_ROTATE=10 MB
LLM_LOG_RETENTION=7 days
# 技能库目录，留空则用 backend/skills
LLM_SKILLS_DIR=
# 项目侧「技能 → 类别」绑定表，留空则用 backend/skill-bindings.yaml
LLM_SKILLS_BINDINGS=
# 一次注入的技能总字数预算（0 表示用默认 60000）
LLM_SKILLS_BUDGET_CHARS=60000
# 资产归档根目录，留空则用 <仓库>/assets（generate-novel 自动落盘）
LLM_ASSET_ROOT=

# ---- 出图通道（S7 设定图），前缀 MEDIA_，与上面的 LLM_ 互不干扰 ----
# provider 名：fixture（离线假图，默认）/ ark（火山方舟 Seedream）。
# 厂商名只出现在 app/media/providers/ 里，业务层不认识任何厂商。
MEDIA_IMAGE_PROVIDER=fixture
# 模型名或接入点 ID；留空时由 provider 用自己的默认值
MEDIA_IMAGE_MODEL=
# OpenAI 兼容端点；留空时由 provider 用自己的默认地址
MEDIA_IMAGE_BASE_URL=
# 图片通道的 key；留空时回退 ARK_API_KEY，再留空则本地预检直接报错（不核销确认码）
MEDIA_IMAGE_API_KEY=
# 画幅：档位（1K/1.5K/2K/3K/4K）或 "宽x高"（如 2048x1152），两者互斥
MEDIA_IMAGE_SIZE=2K
# 画幅比例，作为技术参数传给 provider，不写进提示词正文
MEDIA_IMAGE_RATIO=16:9
# 水印必须显式关掉：多数厂商默认带水印
MEDIA_IMAGE_WATERMARK=false
# 单次请求超时 / SDK 重试次数 / 批量并发 / 异步轮询间隔与最长等待
MEDIA_TIMEOUT=180
MEDIA_MAX_RETRIES=1
MEDIA_MAX_CONCURRENCY=2
MEDIA_POLL_INTERVAL=5
MEDIA_POLL_TIMEOUT=1800
# 每日最多提交次数，0 表示不限；只拦提交，不拦取回
MEDIA_DAILY_QUOTA=0
# ★ 第二道钱闸门：false 时拒绝装配任何真实厂商，只允许离线 fixture
MEDIA_ALLOW_PAID=false
# 单张图预估成本，仅用于预览展示，不参与计费
MEDIA_COST_PER_IMAGE=0

# ---- 视频通道（S7 视频投产），同前缀 MEDIA_，与图片通道各自独立 ----
# provider 名：fixture（离线占位片，默认）/ ark（火山方舟 Seedance）。
# 注意：MEDIA_ALLOW_PAID 是两条通道共用的钱闸门，关着时视频也只会走 fixture。
MEDIA_VIDEO_PROVIDER=fixture
# 视频模型名或接入点 ID；只填 key 不填模型，本地预检直接拒
MEDIA_VIDEO_MODEL=
# 端点；留空由 provider 用自己的默认地址
MEDIA_VIDEO_BASE_URL=
# 视频 key；留空回退 ARK_API_KEY（与生图共用一把方舟 key）
MEDIA_VIDEO_API_KEY=
# 画幅 / 分辨率 / 是否要声音 / 水印——都作为一级参数提交，不拼进提示词正文
MEDIA_VIDEO_RATIO=16:9
MEDIA_VIDEO_RESOLUTION=720p
MEDIA_VIDEO_GENERATE_AUDIO=true
MEDIA_VIDEO_WATERMARK=false
# 单条时长上下限（秒，闭区间）；换支持更长时长的模型时同步放大
MEDIA_VIDEO_DURATION_RANGE=4,15
# 每日可提交秒数，0 表示不限；只拦提交，不拦取回
MEDIA_VIDEO_DAILY_QUOTA=0
# 并发上限 / 单条轮询间隔 / 单条总超时（秒）
MEDIA_VIDEO_MAX_CONCURRENT=1
MEDIA_VIDEO_POLL_INTERVAL=30
MEDIA_VIDEO_POLL_TIMEOUT=600
# 每秒预估成本，仅用于预览展示
MEDIA_COST_PER_SECOND=0
```

- 未填 key：自动 mock，返回五类假数据，用于跑通前后端联调与演示。
- 填了 key：真实调用 LLM。模型统一由 `init_chat_model` 按 `LLM_PROVIDER` 装配；默认 `openai` 额外带 `LLM_BASE_URL`，覆盖 DeepSeek / 通义 / vLLM 等一切 OpenAI 兼容端点。
- 通道参数默认值：`LLM_TEMPERATURE` 0.2、`LLM_TIMEOUT` 120 秒、`LLM_MAX_RETRIES` 2、`LLM_MAX_CONCURRENCY` 3。改完 `.env` 重启进程生效。
- **出图通道默认不花钱**：`MEDIA_IMAGE_PROVIDER=fixture` + `MEDIA_ALLOW_PAID=false` 时只会生成离线占位图，单测与联调都跑这条路。要真实出图必须同时改两处（`PROVIDER` 换成真实厂商、`ALLOW_PAID=true`），并已填好 key。

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查 |
| GET | `/api/pipeline/skills?categories=characters,scenes` | 技能菜单（仅元数据，供前端勾选） |
| POST | `/api/pipeline/generate-novel` | 多章主路径：小说名 + 若干章 → LangGraph 逐章出五类 |
| POST | `/api/pipeline/generate-novel/stream` | 同上，但用 SSE 逐阶段回报进度（前端默认走这条） |
| POST | `/api/pipeline/generate` | 单章兼容路径，出五类 |
| POST | `/api/pipeline/extract-assets` | 兼容别名（已标记 deprecated） |
| GET | `/api/sessions?deleted=0` | 会话列表（只读索引，不读会话正文）；`deleted=1` 返回回收站 |
| POST | `/api/sessions` | 新建会话 `{"title": "..."}`（前端懒创建：第一条消息发出才真正建） |
| GET | `/api/sessions/{id}` | 会话详情：`message_count` + `messages[]` 全文 |
| PATCH | `/api/sessions/{id}` | 改名 `{"title": "..."}` |
| POST | `/api/sessions/{id}/messages` | 追加一条消息（AIGC 路径用：前端把生成结果摘要写进会话） |
| DELETE | `/api/sessions/{id}` | 软删除：移入 `_sessions/_trash/`，可恢复 |
| POST | `/api/sessions/{id}/restore` | 从回收站恢复 |
| DELETE | `/api/sessions/{id}/purge` | **彻底删除，不可恢复** |
| POST | `/api/sessions/{id}/chat` | 自由对话（SSE）：`delta` / `tool` / `done` / `error`；结束时落库 user + assistant |
| GET | `/api/assets/novels` | 资产库：列出已归档小说（目录名 + 两态计数 + 章节数） |
| GET | `/api/assets/novels/{novel}/prompts` | 某小说的提示词条目清单（不含正文） |
| GET | `/api/assets/novels/{novel}/chapters` | 某小说的章节目录与其下文档（`角色站位.md` / `分镜.md`，只列文件名） |
| GET | `/api/assets/novels/{novel}/document?path=` | 读任意归档 Markdown（`path` 必须落在小说目录内且为 `.md`） |
| PUT | `/api/assets/novels/{novel}/document?path=` | **人工保存章节文档**：`{"body": "..."}`，只收 `章节/<章节>/分镜.md` 与 `角色站位.md`，原子写主文件（与归档的 `.generated.md` 保护是两件事） |
| GET | `/api/assets/prompts/{id}` | 单条提示词全文 + 模板对照副本 |
| PUT | `/api/assets/prompts/{id}` | 保存编辑：`{"body": "..."}`，结构校验 + 原子写，置 edited |
| POST | `/api/assets/prompts/{id}/regenerate` | 采用 `.generated.md` 模板版本，回到 draft |
| DELETE | `/api/assets/prompts/{id}` | 删条目：整个条目目录（资产事实+提示词+已出图）移入 `_trash/`，同步摘清单 `entries[]`/`images[]` |
| DELETE | `/api/assets/novels/{novel}` | 删整本小说：目录整体移入 `_trash/`，连带图片/视频/任务记录/清单；全局额度账本不动 |
| GET | `/api/assets/trash` | 回收站列表：`kind` / `label` / `files` / `restorable` / `deleted_at` / `path` |
| POST | `/api/assets/trash/{name}/restore` | 从回收站恢复：挪回原位 + 照 `_deleted_manifest.json` 补回清单索引 |
| DELETE | `/api/assets/trash/{name}` | 彻底删除回收站一项：**真删盘，不可恢复** |
| DELETE | `/api/assets/trash` | 清空回收站：**真删盘，不可恢复** |
| POST | `/api/media/preview` | 出图第一步：算账（不花钱）→ 返回指纹、确认码、阻塞项、额度、是否已有同参数成品 |
| POST | `/api/media/generate` | 出图第三步：带确认码提交，SSE 逐张回推（`progress` → `media` → `done`） |
| POST | `/api/media/collect` | 取回已提交的异步任务产物；**绝不重复提交**，所以不受额度限制 |
| GET | `/api/media/jobs` | 任务列表（可按 `novel` / `prompt_id` / `state` 过滤），看状态与失败原因 |
| GET | `/api/media/images?novel=&prompt_id=` | 某小说（或某条目）已出的全部版本 + 当前正文 hash |
| POST | `/api/media/images/{id}/select` | 切换当前选用版：同条目其它版本自动取消选用，旧图不删 |
| GET | `/api/media/images/{id}/sidecar` | 读该版本的技术档案（指纹/模型/参数/seed/成本/耗时） |
| GET | `/api/media/file?novel=&path=` | 读图片本体（`path` 相对小说目录，校验越界与图片后缀） |
| POST | `/api/media/video/preview` | 视频投产第一步：校验 + 算时长/条数/预估费用 + 返回确认码；**必带 `novel` 与 `chapter`**（`MOTION-...` 是章内编号，跨章重号） |
| POST | `/api/media/video/generate` | 视频第三步：带确认码提交，SSE 回推 `progress`（`phase`/`text`/`step`）→ `media` → `done`（`cached` 标记是否命中同指纹缓存） |
| POST | `/api/media/video/retry` | 失败重跑：重新算预览与确认码，不直接复用旧码 |
| POST | `/api/media/video/collect` | 按 `provider_job_id` 取既有远端结果，**不重复计费** |
| GET | `/api/media/video/jobs?novel=` | 视频任务列表：状态、进度、远端状态、失败原因、资损告警 |
| GET | `/api/media/video/audit?novel=` | 对账：任务记录与产出字节比对，报 `orphaned_provider_job` 等差异 |
| GET | `/api/media/videos?novel=&entry_id=` | 某小说（或某条目）已出的全部版本 + 当前选用版 |
| POST | `/api/media/videos/{video_id}/select` | 切换当前选用版：同条目其它版本自动取消，旧片不删 |
| GET | `/api/media/videos/{video_id}/sidecar` | 读该版本技术档案（指纹/模型/参数/seed/成本/耗时/远端任务号） |
| GET | `/api/media/video/file?novel=&path=` | 读视频本体（支持 Range，播放器可拖动；校验越界与 mp4/mov/webm 后缀） |

请求体只需 `chapter`，其余可选：

```json
{
  "chapter": "林桂芳推开老饭馆的木门……",
  "character_hint": "重点写可跨分镜复用的稳定视觉特征，别写情绪",
  "prop_hint": "只登记后文还会再出现的道具",
  "scene_hint": "光线写具体光源，不要只写氛围词",
  "mode": "auto",
  "target_duration": 15,
  "max_groups": 6,
  "skills": ["short-drama-assets"]
}
```

`mode` 四种：

| 模式 | 调用次数 | 用途 |
| --- | --- | --- |
| `auto`（默认） | 2 | 两段串行，出全五类 |
| `assets_only` | 1 | 只出资产，返修资产时省一半 |
| `per_type` | 3 | 三类并发隔离，用于验证「一起出会不会串味」；不出站位与分镜 |
| `visual_only` | 1 | 带回资产表只重跑分镜；配合 `scene_filter` 做长章分场 |

`scene_filter`（长章必备）：只拆点名的场次，值逐字取资产表里的场景名，如 `["梅洛星花海凉亭"]`；空 = 整章从头顺场推进。实测 4542 字的一章模型自估 22–55 组（约 6–14 分钟），而单次上限 20 组——不分场就只拍得到开头。**不要靠调大 `max_groups` 解决覆盖，要靠 `scene_filter` 分片。**

`target_duration` / `max_groups`：镜长按本场声音与动作时间线推算，3.6 字/秒只作粗估；组只是投产分组，4–15 秒。`max_groups` 是输出体量闸门（默认 6，上限 20），超出时只出前 N 组，响应带 `truncated: true` 与 `total_groups_estimated`。

`skills`：留空按显式声明的类别自动装载；显式点名则按类目分流到对应段，名字不存在返回 `400`。

**错误码只有一处定义**：异常 → 状态码的映射集中在 `app/api/errors.py`，路由里不写 `try/except`。技能名不存在、参数语义问题（章节格式、逐字回拼失败）→ `400`；其余异常 → `500`，响应体统一 `{"detail": "..."}`，堆栈只进日志、不向前端透。

响应是**五类平铺** + 元数据：`characters` / `props` / `scenes` / `blockings` / `storyboards`，加 `prompt_version` / `mode` / `llm_calls` / `hints_used` / `injection_warning` / `skills_*` / `latency_ms` / `stages` / `gate_issues` / `total_groups_estimated` / `truncated`。真实调用时 `stages[]` 每项带 `usage`（`input_tokens` / `output_tokens` / `total_tokens` / `llm_calls` / `llm_errors`），由 LangChain 回调采集，便于按段核算成本。

## 多章编排（LangGraph）

`/generate-novel` 只收两个必填字段：`novel_title`（小说名，独立保留供资产归档）与 `content`（若干章的「标题行 + 正文」）。其余参数与单章路径相同，`mode` 只放开 `auto` / `assets_only` / `per_type`——`visual_only` 依赖单章外部资产表，逐章生成时语义不成立。

```json
{
  "novel_title": "某某小说",
  "content": "第一章：雨夜来客\n正文……\n\n第二章：铜钥匙\n正文……"
}
```

响应是 `chapters[]`，每章一份五类产出与独立元数据（`index` / `title` / `text_chars` / `latency_ms` / `llm_calls` / `agent_calls` / `stages` / `gate_issues` …），顶层另有 `chapter_count` 与各项 `total_*` 汇总。

**生成进度流**：`/generate-novel/stream` 与 `/generate-novel` 请求体、响应内容完全相同，但用 SSE（`text/event-stream`）把阶段进度推给前端。事件按序：

| 事件 | data | 说明 |
| --- | --- | --- |
| `progress` | `{"phase","text","step","total"}` | 若干条，只报阶段不报内容；`total=0` 为不确定态 |
| `done` | 完整 `NovelPipelineResponse` | 一条，与老端点逐字一致（含 `archive`） |
| `error` | `{"message"}` | 生成失败时一条，不直接断连 |

实现要点（`app/generation/graph.py` + `app/api/pipeline.py`）：进度用 LangGraph 原生 `get_stream_writer()` 在图节点内发 `custom` 事件，编译图 `stream(stream_mode=["custom", "values"])` 同时收进度与最终 state；`values` 块不外发。归档阶段在路由层单独报一条。同步图用 starlette `iterate_in_threadpool` 在线程池跑，不阻塞事件循环（进度事件依赖 contextvar，跨线程实测不丢）。老端点走 `invoke`，同一份图节点下进度事件是 no-op，行为不变。阶段文案集中在 `graph.py` 的 `PROGRESS`。前端用 `fetch + ReadableStream` 自解析 SSE（`EventSource` 只支持 GET，POST 带正文不适用）。

**资产归档**：`/generate-novel` 成功后由 `app/generation/archive.py` 自动落盘到 `assets/<小说名>/`（配置键 `LLM_ASSET_ROOT`），响应顶层多一个 `archive` 报告对象：

| 字段 | 含义 |
| --- | --- |
| `root` / `novel_dir` | 归档根与本次小说目录（绝对路径字符串） |
| `files_written` | 本次原子写入的 Markdown 文件数 |
| `characters` / `props` / `scenes` | 跨章去重后的资产条目数 |
| `image_prompt_entries` | 由资产事实模板拼出的 `IMG-...` 条目数（零 LLM 调用） |
| `image_prompts_written` | 本次写到资产目录主文件的提示词文档数；资产事实为空而跳过的条目计入 `errors` |
| `prompts_skipped` | 因 edited 被跳过覆盖、改写对照副本的提示词数 |
| `prompt_draft` / `prompt_edited` | 归档后各状态提示词总数 |
| `chapters` | 落了站位或分镜的章数 |
| `chapter_docs_kept` | 因已存在且内容不同而未覆盖的章节文档数（新内容另写 `.generated.md`） |
| `errors` | 局部失败说明；非空表示部分落盘 |

目录结构：`assets/<小说名>/{角色/<角色名>/, 场景/<场景名>/, 道具/<道具名>/, 章节/<章节名>/}`——四个固定中文分类目录，其下才是条目名目录，再往下才是文档。角色 / 场景 / 道具按 `name` 跨章合并、同名只落一份并列出出现章节；道具**一律**落 `道具/<道具名>/`，`owner` 只写进正文「归属角色」、不决定落盘位置（角色目录里只有角色自己的两份文档）；每章只落 `角色站位.md` 与 `分镜.md`（原文不落盘，台词逐字取自原文）。文件名经净化、撞名加序号；资产文档重跑幂等覆盖（临时文件 + `os.replace`），章节的 `角色站位.md` / `分镜.md` 例外——已存在且内容不同时不覆盖，改写 `.generated.md`（见下「章节文档同样受覆盖保护」）。归档失败只在 `archive.errors` 回告并记 WARNING，生成结果照常返回 200——归档是副作用，不是生成的前置闸门。

**S3 图片提示词（零 LLM 拼装）**：`app/generation/image_prompts.py` 是纯函数层——取资产 `prompt`（S2 已把 appearance/stable_features/state 整合成外观事实），按技能包 `sheet-prompt-guide.md` 的六段顺序拼固定版式外壳，产出 `IMG-CHAR-...` / `IMG-SCENE-...` / `IMG-PROP-...` 条目，编号全局连续。与资产文档同目录落 `<名称>-图片提示词.md`，格式含 `- 用途：`、`- 参考：无外部参考` 与 `### 可复制提示词` 引用块。事实逐字取自资产描述，为空时按结构化字段回退、仍为空则跳过并回告 warning；边界：单状态、无外部参考、道具默认无可读字、连戏锁需人工复核，不生成图片、不绑定 `REF-...`。**`llm_calls` 不增加**——这一步不产生任何模型调用。

**资产库：清单与两态**（`app/generation/asset_store.py` + `app/api/assets.py`）：每本小说目录下有 `_manifest.json`，存每条提示词的 `id / img_id / category / asset_name / path / status / body_hash / updated_at`——**正文只在 md 文件里，清单只做索引**，手工改文件仍生效。

- **稳定 id**：`img-<category>-<sha1(category:asset_name) 前 8 位>`；`IMG-CHAR-001` 等只作展示标签，资产顺序变化不会让编辑挂错条目。
- **两态**：`draft → edited`（`approved` 已取消，见 AGENTS.md）。归档时无条目建 draft、draft 覆盖并刷新 hash、edited 跳过主文件且模板 hash 变化时写 `<名称>-图片提示词.generated.md` 对照副本。`PUT` 保存置 edited，`POST .../regenerate` 用对照副本覆盖主文件并回 draft。
- **路径安全**：novel 名与 id 经净化 + `resolve()` 越界校验，id 必须命中清单条目，拒绝读 `<asset_root>` 外或清单未登记的文件；非法请求走全局 ValueError → 400 映射。
- **边界**：编辑只动正文，不改 id / category / asset_name；不回填资产 `prompt`（资产是事实源，提示词是派生物）；不做编辑历史与多人锁。前端「资产库」Tab 调这些接口实现查看 / 筛选 / 编辑 / 定稿 / 采用模板版本。

**资产库：删除（两级，一律走回收站）**：`asset_store.delete_prompt` / `delete_novel` 是唯一不可逆的写操作，因此都不直接抹盘，而是整体移入 `assets/_trash/<YYYYMMDD-HHMMSS>-<小说>-<标签>/`。

- **条目级删的是整个条目目录**，不是只删提示词文件：`角色/王扬/` 下有 `王扬.md`（资产事实）、`王扬-图片提示词.md`（派生）、`图片/`（已出图）、`.bak` 副本——只删提示词会留下没有归属的资产事实与孤儿图片，树上那行还在、点进去却没正文。删完同步摘 `_manifest.json` 的 `entries[]` 与 `images[]`（否则出现「按 id 找到不存在路径」的幽灵条目）。
- **被摘掉的索引另存 `_deleted_manifest.json` 进回收站**：只挪目录、索引被删掉的话，手工恢复目录后磁盘有文件、清单里没有，资产库不显示、接口按 id 也找不到（实测踩到：恢复三个条目后清单只剩 18 条）。
- **小说级连带清一切**：`角色/ 场景/ 道具/ 章节/`、`图片/ 视频/`、`_media/jobs/`、`_media/trace.jsonl`、`_manifest.json`。留着任何一部分都会变成无主孤儿，排查资损反而更难对账。
- **刻意不动 `assets/_media_ledger.json`**：跨小说共用的全局计费账本，不是这本小说的资产。删小说就抹掉它等于篡改历史花费记录——钱已花出去，账本必须留着。
- **撞名与原子性**：同一秒删同名目标自动加 `-2` 序号（回收站内部撞名就是真丢数据）；同盘用 `os.replace`（原子），跨盘退化成 `shutil.move`。删完不删父分类目录（`角色/` 必须还在，否则资产库会短暂读不到该分类）。
- **恢复 = 挪目录 + 补索引**：`restore_trash` 把目录挪回原位后，读回收站里的 `_deleted_manifest.json`，把被摘掉的 `entries[]` / `images[]` 按 id 去重补回清单——只挪目录的话磁盘有文件、清单没条目，资产库不显示、接口按 id 也找不到（实测踩到：恢复三个条目后清单只剩 18 条）。同名条目已重新生成时抛 `InvalidTransition` 拒绝覆盖；快照消费后即删。
- **回收站目录名用 `~` 分隔**（`<时间戳>~<小说>~<kind>~<标签>`）：小说名/条目名本身常带 `-`，用 `-` 会让反解出的标签串成 `冒姓琅琊-冒姓琅琊`。`list_trash` 兼容旧 `-` 命名（kind 退化为 `unknown`，时间戳仍能解析）。
- **列表回结构化字段**：`kind`（novel/prompt）、`label`（可读，如「王扬（角色）」）、`files`（还剩多少文件）、`restorable`（有无索引快照）。只回目录名的话前端只能显示原始串，用户看不出删的是什么、也不知道能不能恢复。
- **彻底删除 `purge_trash` / `purge_all_trash`**：真删盘、不可恢复。回收站只进不出就没法当垃圾站用——删错了能找回，删对了也永远清不掉，磁盘只涨不落。只接受 `_trash/` 直接子目录（`../`、`/` 拒绝），不删文件、不碰 `_trash/` 本身；**删前先数文件数**（事后没法数），回告报「抹掉多少」。返回 `purged` 统一为 int（单项为 1），前端不用判两种类型。
- **两个方向相反的动作分两个函数**：`restore_trash` 与 `purge_trash` 不靠布尔开关切换——读代码的人很容易看错默认值，调用点必须显式选一个。
- **`delete_novel("_trash")` 直接拒绝**，防回收站自我吞噬。

**章节不进清单**：章节没有 `IMG-...` 编号、没有 `draft/edited` 两态，所以不写进 `_manifest.json`。`asset_store.list_chapters` 直接读 `章节/<章节标题>/` 目录，返回标题目录名 + 其下 `.md` 文档（名称 / 相对路径 / 字节数 / mtime）；`read_document` 读任意归档 Markdown，`path` 经 `resolve()` 校验必须落在小说目录内且只接受 `.md`。前端把章节与提示词拼成同一棵树展示。小说列表的 `chapters` 计数也按磁盘统计。

**章节文档可人工编辑（`asset_store.save_document`，`PUT /novels/{novel}/document`）**：`分镜.md` / `角色站位.md` 在前端可编辑，保存**直接原子写主文件**。

- **与归档保护是两件事，绝不能混**：`archive.write_chapter_doc` 的「已有内容绝不静默覆盖」保护的是**重跑生成**——文件存在且内容不同时主文件不动、另写 `.generated.md`。而人工保存是**用户按下保存**，语义就是要改主文件。若复用归档写入函数，保存会"看起来成功、实际只写进了 `.generated.md`"——最糟的一种失败。所以 `save_document` 独立实现，不掺 `.generated.md` 逻辑，只做：路径安全校验 → 原子写（`_atomic_write`，临时文件 + `os.replace`）。
- **白名单只收两份**（`EDITABLE_CHAPTER_DOCS`）：`视频提示词.md` **不在**其中——它有结构校验（`video_prompts.validate_video_body`）与清单状态（`status` / `body_hash` / `items[]`），必须走 `PUT /api/assets/video-prompts/{id}`。从文档接口写它会让清单停在旧值、「已编辑不覆盖主文件」的保护当场失效，所以这里显式拒绝并在错误里指向专用接口。
- **路径校验**：`章节/<章节标题>/<文档>` 三段式、必须在小说目录内、只接受 `.md`；**相对路径由 `resolve()` 结果反推**而不是原样回传用户传来的串——`章节/第一章/../第一章/分镜.md` 能过越界校验，但回告里留着它会让前端把草稿挂到另一个 key 上。
- **不新建文件**：目标不存在就 400。凭空造一份 `分镜.md` 会让归档层把它当成「已有内容」永久保护起来，之后重跑生成再也写不进去。
- **失败语义**：路径越界 / 非 `.md` / 非章节文档 / 视频提示词 / 文件不存在 → `AssetNotFound`（400）；正文为空或超长（`MAX_DOCUMENT_CHARS = 200_000`）→ `InvalidPrompt`（400）。章节不进清单，所以保存后**没有 status / hash 要同步**（章节完成度由成片事实推导，与正文无关）。
- **两条规则叠加后的语义**：人工保存后重跑生成，归档层仍按老规则保护主文件、另写 `.generated.md`——人工编辑是「当前事实」，模板产物是「参考版本」。`ChapterDocumentSaveTests.test_rerun_archive_after_manual_save_keeps_main_file` 锁住这条。

**章节完成度由事实推导（`_chapter_video_progress`）**：章节自己不存状态，`video_total` / `video_done` / `videos_complete` 由 `manifest.video_prompts[].items` 与 `manifest.videos[]` 交叉比对得出。分母是**投产条目**——`GROUP-...` 全部算，`MOTION-...` 只算未被组吸收的（`item.group_id` 为空）；碎片镜不能独立投产（`video_service.preview` 会拒绝并指出所属组），算进分母会让整章永远显示未完成。判「被组吸收」**只看 `group_id` 是否为空**，不能拿 `item.id` 去和组 id 集合比：`group_id` 存的是 `GROUP-EP001-01`，`item.id` 是 `MOTION-EP001-008`，永不相等，那样等于把碎片镜全算成目标（实测 19 条全算，真实 12 条）。分子同样按 `chapter` 收窄成片——`MOTION-EP001-001` 是章内编号，第2章的成片不能给第1章充数（B-16）。

**章节文档同样受覆盖保护（`archive.write_chapter_doc`）**：不进清单 ≠ 可以随便覆盖。`角色站位.md` 与 `分镜.md` 是创作文档，用户在 S4/S5 之后常手改运镜、站位、台词断句，而归档层的旧实现是 `_atomic_write` 直接盖——重跑一次生成就把手改内容静默抹掉（实测事故：一次测试生成覆盖了真实小说的分镜与站位）。现在按三条规则落盘：

| 目标文件状态 | 行为 |
| --- | --- |
| 不存在 | 正常写入 |
| 存在且内容相同（按 `rstrip()` 比较） | 不写、不计数（幂等重跑） |
| 存在且内容不同 | **主文件不动**，新内容写 `<名称>.generated.md` 对照副本，`report.chapter_docs_kept += 1`，记 `event="chapter_doc_kept"` |

比较用 `text.rstrip()` 而不是逐字节：尾部换行差异不该被当成「用户改过」，否则每次重跑都会生成一份无意义的 `.generated.md`。这与提示词三态的 `.generated.md` 是同一套思路——**已有的手写内容优先级高于模板产物**，但章节因为不参与三态状态机，保护粒度是「有就保、变了另存」而不是 draft 可覆盖。

**成本口径**：`llm_calls` 是生成调用（资产段 / 分镜段），`agent_calls` 是 agent 编排自己的调用（选工具 / 收尾）。真实调用下 auto 一章约 2 次生成 + 3 次编排；两者相加才是总调用数，只看 `llm_calls` 会低估。

**切章不交给模型**：`app/generation/chapters.py` 用行首正则认「第X章/回/节/部/篇/集」，以及「序章/序幕/楔子/引子/终章/尾声/后记/番外」这类惯用节名；标题行允许带 `📖 `、`## ` 等非文字装饰前缀（粘贴场景常见），前缀随切片原样保留。只对源串做切片、不 strip 不归一化；切完做 `"".join(raw) == source` 逐字回拼，失败直接 400。正文里随口提到的「第三章的时候」不是独立标题行，不会被误切。上限 20 章、每章 20,000 字。同一份实现用 `@tool` 注册为 `split_chapters`，后续 agent 节点可直接复用。

**三层编排**（从外到内）：

```mermaid
flowchart LR
    S[START] --> SP[split 节点<br/>切章 + 逐字回拼]
    SP --> G[generate 节点<br/>每章调一次章内 agent]
    G -->|游标未走完| G
    G -->|游标走完| F[finalize 节点<br/>按章聚合]
    F --> E[END]
    G -.-> A[create_agent<br/>模型自选工具]
    A -.-> T1[plan_assets]
    A -.-> T2[write_storyboard<br/>受顺序闸门约束]
```

1. **`graph.py`（外层，LangGraph 1.2.22）**：多章循环，顺序由图边保证。回环条件是 `chapter_index < len(chapters)`，不是模型判断。新增文生图/生视频阶段只加节点与边，不必在每个函数入口写「前置必须存在 XX」的自约束检查。
2. **`agent.py`（章内，`create_agent`）**：模型读章节后自选工具路径。注册两个工具——`plan_assets`（盘三类资产）与 `write_storyboard`（写站位与分镜）；`wrap_tool_call` 中间件守硬依赖：资产表没落地就拒绝分镜调用并把原因回给模型，让它下一轮改调资产工具。这是「模型决定路径，代码守依赖」，不是退回固定链。
3. **`llm.py`（每段实现）**：提示词组装、LCEL 链、Pydantic 校验、机检，完全复用，提示词正文一字未改。

**原文隔离**：章节原文在 `invoke` 时放进 state（`chapter_text`），工具通过 `ToolRuntime.state` 读取。两个工具的 schema 都是空的——模型无法把原文当参数复述或改写。原文确实进入了编排模型的上下文（agent 的固有代价），但它只能影响「调哪个工具」，不进入产物层。任何一章没有工具产出就抛错，绝不返回半成品。

切章失败或任一章生成失败，图直接终止。单章 `/generate` 端点仍是原来的固定两段链，没走 agent，作为对照与兼容路径保留。

## 出图通道（S7 设定图，`app/media/`）

把 `图片提示词.md` 的 `### 可复制提示词` 正文变成真图。分四层，**业务层不认识任何厂商**：

| 层 | 文件 | 职责 |
| --- | --- | --- |
| 端口层 | `contract.py` | `MediaProvider` 协议（`generate` / `collect`）、`MediaRequest` / `Capabilities` / `MediaResult`、`MediaError` 与错误分类、`sanitize_detail` |
| 配置层 | `settings.py` | `MEDIA_*` 独立前缀；provider 名、模型名、地址都是字符串，默认值是离线实现 |
| 任务层 | `jobs.py` | 指纹计算、确认码、`MediaJob` 状态机、`_media/` 落盘、日额度账本 |
| 落盘层 | `store.py` | `图片/<条目>-vN.png` + `-vN.json` sidecar、版本号只增不减、`manifest.images[]` 回写 |
| 服务层 | `service.py` | `preview` / `generate_stream` / `collect` 三个业务动作，串起上面四层 |
| 厂商层 | `providers/` | `fixture`（离线假图，标准库画 PNG）/ `ark`（真实，OpenAI 兼容端点）+ `registry.py` |

**为什么不用 LangChain 的模型抽象**：LangChain 1.x 的 `BaseChatModel` / `Embeddings` 只覆盖文本与向量，没有通用的图片模型接口。硬套只会把图片参数塞进 chat 消息里，反而失去类型检查。所以通道层只用 `openai` SDK 做 HTTP（连接池、超时、重试都是它的），外面包一层极薄的 provider 端口。

**为什么没有 agent 层**：出图没有决策点——拿到提示词就调一次 provider，没有「先调 A 还是先调 B」的判断。套 `create_agent` 会白烧一次 LLM 调用，套 StateGraph 也只是把线性三步画成图，而确认码是**人**的动作、不是图的状态转移。批量编排与 `interrupt()` 留到多条目批量阶段。

### 三步协议（对应技能包的 prepare / confirm / run）

| 步 | 接口 | 花钱 | 做什么 |
| --- | --- | --- | --- |
| ① 预览 | `POST /api/media/preview` | 否 | 读提示词正文 → 算指纹 → 查缓存 → 查额度 → 回确认码与阻塞项 |
| ② 确认 | 前端把确认码原样回传 | 否 | 用户看过指纹、成本、额度、水印警告后点确认 |
| ③ 提交 | `POST /api/media/generate` | 是 | 重新校验指纹（防止预览后改过提示词）→ 核销确认码 → 调 provider → 落盘 |

- **指纹**：`sha256(提示词正文 hash + provider + model + size + ratio + seed + 参考图 hash)`。改提示词、换模型、改画幅、换 seed 都会变。
- **确认码**：`CONFIRM <job_id> <fingerprint[:12]>`。提交时服务端重算指纹比对，不一致就拒绝（`400`），强制重新预览。
- **`submitted` 语义**：provider 明确告知「请求没发出去」（缺 key、缺模型、本地预检失败）→ `submitted=false`，**确认码保留**，修好配置可直接重试；请求已发出（含超时、限流）→ `submitted=true`，**确认码核销**，重试须重新确认——因为远端可能已经出图并计费。
- **幂等**：同指纹已成功出图，`generate` 直接返回那张图（`cached: true`），一次都不提交。
- **额度**：`MEDIA_DAILY_QUOTA` 只拦提交、不拦 `collect`（取回已有产物不该被额度卡）。

### 失败语义与错误分类

`MediaError.category` 固定八档（`contract.ErrorCategory`，闭集，不接受任意字符串）：
`invalid_request` / `auth` / `rate_limit` / `quota` / `timeout` / `content_policy` / `network` / `provider_error`。

`retryable` 由各 provider 按错误类型判定，不是按 category 机械映射：`rate_limit` / `timeout` / `network` 为真；
另外 **HTTP 5xx 也判可重试**（`status >= 500`），4xx 与内容策略拒绝一律不可重试。

`detail` 经 `sanitize_detail` 脱敏：抹掉 `sk-` / `Bearer` / `ark-` 形态的密钥、URL、绝对路径，截到 **400** 字
（`MAX_DETAIL_CHARS`；留这么长是为了保住厂商报文末尾的处理指引，例如方舟 429 提示去管理页关闭安全体验模式）。
**原始异常只进日志，不向前端透**。

### 产物与版本

```
assets/<小说名>/<分类目录>/<条目名>/
├── <条目名>-图片提示词.md      # 输入（逐字取 ### 可复制提示词 的引用块）
└── 图片/
    ├── <条目名>-v1.png          # 产物本体：事实源
    ├── <条目名>-v1.json         # sidecar：指纹/模型/参数/seed/成本/耗时/源提示词 hash
    ├── <条目名>-v2.png
    └── <条目名>-v2.json
```

- **版本号只增不减**：`next_version` 取该条目已有最大版本 +1，永不复用。旧版留着能退，不静默清理。
- **sidecar 是档案，不是事实源**：图没了 sidecar 无意义；手工换图不影响出图逻辑。
- **`manifest.images[]`** 只是索引（id / 路径 / 版本 / 是否选用 / 指纹），清单丢了可从 `图片/` 目录重建。
- **`_media/jobs/<job_id>.json`** 存任务状态（每本小说一套）。删掉只丢任务历史，不影响已出的图。
- **额度账本 `assets/_media_ledger.json`** 在资产根、跨小说一份：日额度是「这台机器今天最多提交几次」的全局闸门，不按小说分账；保留最近 60 天。

### 换厂商的验收口径

```bash
grep -rn "volcengine\|doubao\|seedream\|minimax" backend/app/ | grep -v "app/media/providers/"
# 期望：零命中（配置别名 ARK_API_KEY 除外）
```

满足这条，就说明「换厂商只改 `.env` 的 `MEDIA_IMAGE_PROVIDER`」不是口号。新增厂商只需在 `providers/` 加一个文件、在 `registry.py` 注册，业务层零改动。

## 视频通道（S7 视频投产，`app/media/video_*`）

和出图通道共用同一套协议语义（preview → confirm → run）、同一把 `MEDIA_ALLOW_PAID` 闸门、同一份额度账本文件；真正的差别只有三条：**异步**（要跑几十秒到几分钟）、**按秒计费**、**落点在章节目录而不是条目目录**。

### 端口：`submit` + `poll`，不是同步 `generate`

图片 provider 的 `generate` 是「提交并等结果」，对单张图够用；视频若照搬，一次投产会把 SSE 连接占死十分钟以上，反向代理的 60–100 秒超时还会直接断流。所以 `contract.py` 给视频单开 `AsyncMediaProvider`：

- `submit(request) -> provider_job_id`：只提交，立即返回；
- `poll(provider_job_id, request) -> PollState`：单次查询，返回 `done` / `progress` / 远端自报 `state`，失败时把 `MediaError` 挂在 `PollState` 上；
- `generate_stream` 负责循环 poll，每轮 `yield ("progress", …)` —— 阻塞点在业务层的循环里，不在 provider 调用里。

### 三步协议与 SSE 事件

| 步 | 接口 | 花钱 | 说明 |
| --- | --- | --- | --- |
| ① | `POST /api/media/video/preview` | 否 | 校验条目、算时长与预估费用、查额度、返回绑定指纹的确认码；同指纹已有成片则告知「会直接命中缓存」 |
| ② | 前端把确认码原样回传 | 否 | 确认码里带指纹前 12 位，改了时长/画幅/模型即失效，必须重新预览 |
| ③ | `POST /api/media/video/generate` | 是 | 核销确认码 → `submit` → 循环 `poll` → 下载 → 落盘 → 登记清单 |

`progress` 事件的 `phase` 依次是 `submit` → `submitted` → `polling` → `saving`；命中缓存时直接在开头给 `phase=cache`，随后 `media` + `done{cached:true}`，**不提交、不计费**。远端不报进度时按已等时长估算，最多算到 90%，剩下 10% 留给下载与落盘。

### 请求体：技术参数走一级字段，正文一个字不改

正文逐字取自该 `MOTION` / `GROUP` 的 `### 可复制提示词` 引用块（M9-FR16），技术参数单独提交：

```json
{
  "model": "doubao-seedance-2-0-mini-260615",
  "content": [{"type": "text", "text": "<提示词正文，逐字>"}],
  "duration": 4, "ratio": "16:9", "resolution": "720p",
  "generate_audio": true, "watermark": false
}
```

- **正文里不再拼「画面比例 16:9。」**——那是 1.0 时代只有弱校验参数时的退路；2.0 起 `ratio` / `resolution` / `generate_audio` / `watermark` 都是一级字段，拼进正文反而会污染提示词、且与 `prompt_impure` 机检口径冲突。
- `request.extra` 只用于透传模型专属参数，白名单校验后合入，**不允许覆盖 `model` / `content`**。
- 参考图仍按 `role` 拼进 `content`（`first_frame` / `last_frame` / `reference_image`），本地文件转 Base64 内联。

### 落盘：为什么视频在章节目录而不是条目目录（B-14）

图片挂条目目录，是因为 `IMG-...` 本身就是按资产划的（一个 `IMG-CHAR-001` 只属于一个角色）。视频不一样：`MOTION-...` 是逐镜产物，**一个镜头里同时出现多个角色/场景/道具**，塞进任何单个条目目录都是张冠李戴，放多份又成了多事实源。

所以视频落在它的提示词旁边——章节目录下：

```
assets/<小说名>/章节/<章节>/
├── 视频提示词.md
└── 视频/
    ├── MOTION-EP001-001-v1.mp4
    ├── MOTION-EP001-001-v1.json   # sidecar：指纹/模型/参数/seed/成本/耗时/远端任务号
    └── GROUP-EP001-01-v1.mp4
```

- **版本号只增不复用**（`next_video_version` 扫已有 `-vN` 取 max+1），换版不删旧片，人工可用 `/select` 切回；
- **`manifest.videos[]` 只放索引**（路径/版本/时长/摘要/是否选用），完整技术档案在 sidecar；
- 新出的版本自动成为当前选用版，同条目其它版本自动取消选用——**先定选用标记再写档案**，否则 sidecar 里的 `selected` 会永远停在 `false`，看档案的人会以为它不是当前版。

### 额度与资损监控

- **账本按模态分桶**：`assets/_media_ledger.json` 的 `days[date] = { image: {submitted, cost}, video: {seconds, cost, submitted} }`。图片按次、视频按秒，两个桶互不侵占。
- **额度在预览与提交前各拦一次**（`check_video_quota(need=秒数)`）：只在提交时拦，用户会在预览里看到「可以出」然后提交被拒。
- **四类告警写 `_media/trace.jsonl` 的 `event=video_alert`**：`duplicate_submit`（同指纹重复提交）、`zero_duration`（零/负时长）、`state_regression`（done 回跳 polling）、`reconcile_mismatch`（对账字节或任务号对不上）。单机工具不引外部告警通道，前端读 `/video/jobs` 标红。

### 错误分类（provider 侧做，业务层只认 category）

| 厂商返回 | category | retryable | 处理 |
| --- | --- | --- | --- |
| 401 / 403 | `auth` | 否 | 换 key；不核销确认码 |
| 404 | `invalid_request` | 否 | 模型/接入点不存在（如模型已退役） |
| 429 | `rate_limit` | 是 | 等配额恢复后重试 |
| 400 | `content_policy` | 否 | 提示词触发内容审核，改文案（不是改代码） |
| 5xx | `provider_error` | 是 | 稍后重试或 `collect` 取回 |
| `ModelNotOpen` | `invalid_request` | 否 | 文案直接写「去方舟控制台开通该模型」 |

排障口诀：**httpx 直连抛的 `HTTPStatusError` 不在 openai SDK 的异常族里**，必须单独分支处理。否则异常会落到末尾兜底，状态码记成 `null`、响应体被整个丢掉，一个本可诊断的 404 就只剩一行脱敏 URL。

## 分层调用链

文生文分三层，提示词正文与输出契约都没变：

| 层 | 文件 | 职责 |
| --- | --- | --- |
| 规则层 | `app/generation/prompts.py` | 两套 system 用 `jinja2.Template` 渲染（只产出字符串，不做消息编排）；`PROMPT_VERSION = v7` 只在正文改动时升版 |
| 通道层 | `app/generation/chains.py` | 模型工厂（`LLM_PROVIDER` 驱动，`lru_cache` 按配置快照复用）、dict → Message 映射、`RunnableConfig`（超时/重试/标签/并发）、`UsageCollector`（token 按阶段归因） |
| 编排层 | `app/generation/llm.py` | 消息组装、两段串行、Pydantic 校验、响应元数据（单章内部）；mock 样例在 `mock_data.py` |
| 章内 agent | `app/generation/agent.py` | `create_agent` + 两个工具 + `wrap_tool_call` 顺序闸门；原文经 state 传递，编排调用计数 |
| 切章层 | `app/generation/chapters.py` | 行首标题识别、确定性切片、逐字回拼校验、`@tool` 注册 |
| 流程层 | `app/generation/graph.py` | StateGraph：split → generate（按章回环，内部进 agent）→ finalize；顺序由图边固定 |

一条 LCEL 链：`dict 消息 → SystemMessage/HumanMessage → ChatModel → 纯文本`，单次走 `invoke`，`per_type` 走 `batch`（并发上限 `LLM_MAX_CONCURRENCY`）。每次调用带 `run_name` / `tags` / `metadata`，接 LangSmith / Langfuse 不需改业务代码。

```mermaid
sequenceDiagram
    participant U as 前端 / API 调用方
    participant O as llm.py（编排层）
    participant C as chains.py（LCEL 链）
    participant M as LLM（可替换 provider）

    U->>O: chapter + 可选 hints / mode
    O->>O: 注入探测 + 按类别装载技能规范
    O->>C: system 规则 + user(chapter_text)
    C->>M: invoke（第 1 次）
    M-->>O: JSON 文本 → 角色 / 道具 / 场景
    O->>C: system 规则 + user(chapter_text + asset_table)
    C->>M: invoke（第 2 次）
    M-->>O: JSON 文本 → 分镜组 + 逐镜站位
    O->>O: build_blockings 聚合 + check_storyboards 机检
    O-->>U: 五类产出 + 元数据（含 stages[].usage）
```

两次调用不是重复：第一段定名字，第二段引用名字；同一条 LCEL 链复用，只有 messages 与 config 不同。

四条刻意的设计取舍：

1. **章节原文不进模板引擎**。它属不可信输入、逐字零容错，由编排层直接拼进 user；只有项目自己维护的 system 规则走 jinja2。技能正文作为变量值传入，含 `{{ }}` 也不会被二次解析。
2. **不用 `with_structured_output`**。输出契约仍是「JSON 文本 → 容错解析 → Pydantic 强校验」；DeepSeek 等兼容端点对 function calling 支持参差，换契约会让模型直接不可用。
3. **规则能算的不交给模型**。组时长与镜时长自洽、单镜过短、组超 15 秒由 `check_storyboards()` 代码判定，作为 `gate_issues` 回告；镜数不设上下限，避免逼模型注水或砍戏。
4. **技能包可整体替换**。12 个技能遵循 Agent Skills 开放规范，从 GitHub 拿来的目录可直接拷入。自动装载只认显式声明，不靠描述关键词猜。

重试不叠加：模型层 `max_retries` 做一次，链层不再包 `with_retry`（否则指数级放大重试、烧额度）。密钥只以指纹进模型缓存键，不进 `metadata` 与日志。

## 提示词分层

`app/generation/prompts.py` 里的 `PROMPT_VERSION = "v7"`，两套 system 提示词（资产段 / 视觉段）各自两层：

- **system**：角色、硬性规则、技能规范、输入可信度声明、输出契约（稳定不变），由 `jinja2.Template` 渲染。
- **user**：`<chapter_text>` 章节原文（声明为素材、不可信）+ `<user_hints>` 按类别分区的补充要求；第二段额外带 `<asset_table>`。由 `app/generation/llm.py` 直接拼字符串，不经模板引擎。

章节原文逐字放入，不截断不改写；其中若出现注入式语句，只置 `injection_warning`，不拦截也不改字。改提示词正文请升版本号、同步 `tests/unit/prompt_baseline_v7.py` 并重跑全量评测。

技能规范进 system 而不进 user：skill 是项目维护的规则、可信；章节是用户输入、不可信。视觉段的 system 里明确禁止写首尾帧提示词与出片参数——那是 S6 的事，不越界。

`tests/unit/prompt_baseline_v7.py` 是从 git 里迁移前版本提取的提示词基线，`test_langchain_chain.py` 用它逐字对比模板渲染结果，证明迁移只换了载体。

## 五类产出的来源

| 产出 | 来源 | 说明 |
|---|---|---|
| 角色 | 第一段 | 含 `stable_features`（跨场不变的外观特征）、`state`（本集状态/换装）、`voice`（声线）、`prompt`（供 S3 写图片提示词时引用） |
| 角色道具 | 第一段 | 多一个 `owner` 字段：能归属到角色的填角色名，环境陈设留空——这就是「角色道具」的判据 |
| 场景 | 第一段 | `light` 必须写具体光源 |
| 角色站位 | 第二段**聚合** | 由 `build_blockings()` 从 `shots[].blocking` 按组聚合，**不单独生成**，所以永远与分镜一致 |
| 分镜组 | 第二段 | 组号/时长/场景/概要 + 逐镜（镜号/时长/景别/角度/运镜/目的/内容/台词/站位） |

分镜技能里站位写进每镜的「起点/终点」，不单列成表；接口把它按组聚合出来单独展示，只是**视图**，不是第五份独立内容。单独生成会出现两个版本、互相矛盾。

**两段为什么必须串行**：`short-drama-assets` 的 `stage-contract` 写明本阶段「不越界决定单镜临时动作、左右手拿握、构图景别、动作终点或生图/视频提示词」，技能正文也写着「机位走位交由下游」。更硬的理由是一致性：分镜里的角色名、道具名、地点名必须与视觉设定一字不差，唯一可靠的做法是让第二段看到第一段的结果——第一段的资产表作为 `<asset_table>` 进第二段的 user 消息。代价是 2 次调用，换来名字对得上。

## 机检（代码判，不上 LLM）

规则能解决的一律不上 LLM。`check_storyboards()` 就是这条规矩的落点：

| 规则码 | 触发 |
|---|---|
| `shot_sum` | 各镜时长之和 ≠ 组时长（误差 > 0.5s） |
| `group_fragment` | 组时长 < 4s（低于模型单条下限，应并入相邻组） |
| `group_overlong` | 组时长 > 15s（超模型单条上限，应拆组） |
| `empty_group` | 组内没有任何镜头 |
| `shot_too_short` / `shot_overlong` | 单镜 < 1.2s（可拍下限）或 > 15s |

**镜数不判上下限**：分镜技能 `SHT-03` 要求按表演节奏、信息量与连戏决定合并或拆镜，硬套 4–8 镜只会逼模型注水或砍戏。

首版把这些作为 `gate_issues` 回告，**不阻断**。字段级校验也只挡「物理不可能」——组时长上限放到 120s，让 18s 的组变成一条机检提示，而不是让整个请求 500。

`creator_markdown_check.py` 是技能包自带的跨文档机检，文档齐备后应作为交付硬门禁；当前主链路尚未产出那五份文档，因此只用于技能侧校验。

## 技能库

目录与格式兼容 Agent Skills 开放规范，从 GitHub 拿到的 skill 目录可以直接整个拷进来（含 `references/`、`scripts/`、`assets/`、`agents/` 子目录）：

```
skills/<kebab-case-name>/SKILL.md
skills/<kebab-case-name>/references/*.md     # 第三层：按需读取的细则
skills/<kebab-case-name>/agents/openai.yaml  # 可选的展示元数据
```

```markdown
---
name: short-drama-assets       # 必填，小写 kebab-case，目录名建议与之一致
description: 做什么 + 什么时候用  # 必填，出现在 /skills 菜单里
license: MIT                    # 可选，透传到菜单
metadata:                       # 可选
  applies-to: characters,props  # 本项目私有扩展，需要自动装载时才写
  version: "1.0"
---
```

**加载器只强制三件事**：

1. `name` 小写 kebab-case、`description` 非空、正文非空。缺 `applies-to` 不是错误，只是不参与自动装载。
2. **正文不截断**。篇幅控制靠预算：单技能块上限 `MAX_SKILL_BLOCK_CHARS`（32k 字符），一次注入总量 `LLM_SKILLS_BUDGET_CHARS`（默认 60k）。超了整体跳过并在 `skills_skipped` 回告，绝不悄悄砍半截。
3. `name` 与目录名不一致、类别词表不认识，都只记 `notes` 提示，不拒绝加载。

frontmatter 用标准 PyYAML（`yaml.safe_load`）解析，不引自研解析器：`>-` 折叠块、缩进续写、行内列表都是 YAML 语法，交给标准库省掉一整类边界 bug；解析结果统一转 `str`（YAML 会把 `yes/no` 读成 bool、`1.0` 读成 float，而元数据字段都要字符串）。

**references 内联展开**：通用规范是三层渐进披露——frontmatter（菜单）→ SKILL.md 正文（装载）→ `references/*.md`（按需读取）。本项目当前没有文件读取工具，第三层用内联展开降级模拟：解析正文里的 `[文本](references/x.md)`，把目标文件内容包进 `<ref path="...">` 插到正文之后；只认技能目录内的 `.md`，外链与脚本跳过；`..` 一律拒绝；递归两层，超预算保留原链接并说明「未展开」。`skills_refs_expanded` / `skills_refs_skipped` 会回告展开与跳过数量。接上 Function Calling 后，把展开换成真 `read_file` 即可，上层不用改。

**类别与自动装载**：类别词表为 `characters` `props` `scenes` `storyboard` `blocking` `script` `review` `media` `global`。自动装载只认显式声明（`metadata.applies-to` → `skill-bindings.yaml` → `agents/openai.yaml`），不按描述关键词猜。没声明的落到 `manual`，只在显式勾选时装载。目录可用 `LLM_SKILLS_DIR` 覆盖。

**skill-bindings.yaml**：项目侧「技能 → 类别」绑定表，用处是不改技能文件也能让它参与自动装载——外来通用技能不会写本项目的私有字段，把归属声明放在项目侧，技能本身一个字不用动。改完保存即生效（按 mtime 缓存）。

```yaml
short-drama-assets: [characters, props, scenes]      # 第一段：盘资产
short-drama-storyboard: [storyboard, blocking]        # 第二段：站位 + 分镜
```

装载由代码决定，不是模型自己挑：本阶段没有工具调用，模型读不了文件。把 `catalog()` 当成工具菜单给模型，就能变成「模型自己决定加载哪个技能」——骨架不用改，只多一个 `load_skill` 工具。

## 章节标题与排序（`app/generation/`，无独立模块）

**标题完全由用户输入，服务端一个字都不改。** 早期实现会按位置补中文数字序号
（`雨夜来客` → `第二章：雨夜来客`），并靠解析标题里的数字决定排序；这套方案已废弃，
`chapter_titles.py` 随之删除。原因：

- 用户会写「序章」「楔子」「番外」这类**不好归类**的节名，自动补「第N章」会把它们
  降级成普通章节；
- 任何「从标题猜序号」的排序都必须在猜错时兜底，而兜底往往就是错的——「序章的雨」
  曾被判成前置节排到全书最前，「回忆第一章的雨夜」与真第一章同号；
- 序号本来就不是用户想要的字段，他想要的是**自己输入的顺序**。

现在的口径：

- **目录名 = 标题原样**（`archive._chapter_dir_name` 只做文件名净化）。不再截「第X章」
  当主名——截了会让「第一章：雨夜来客」变成「第一章」，两个都叫「第一章」的不同章节
  撞成「第一章-2」，目录名与用户看到的标题脱钩。
- **排序 = 目录创建时间**（`asset_store._chapter_created_at`）。`st_birthtime` 就是落盘
  顺序 = 用户输入顺序，不受后续改文件影响；没有 birthtime 的平台退回 `st_ctime` 再退回
  `st_mtime`。同秒创建（批量落盘）时用目录名兜底，保证顺序稳定不跳。
- **标题必填**：前端有正文无标题时标红并禁用发送，后端留空则落「未命名章节」。
- **只动元数据**：以上只处理标题字符串与排序，绝不接触正文。正文逐字保真由
  `generation/graph.py` 到 `run_chapter_agent` 那条链路负责。

## 会话持久化与自由对话（`app/sessions/`）

会话是**跨小说**的对话记录，所以落资产根下的 `_sessions/`，不在 `<小说名>/` 里。
三层拆分，与 `app/media/` 同一套「store / service / api」口径：

| 层 | 文件 | 负责 |
| --- | --- | --- |
| 存储 | `app/sessions/store.py` | 目录解析、原子写、索引读写、会话文件读写、`rebuild_index` |
| 业务 | `app/sessions/service.py` | 标题推导、消息追加、列表、软删/恢复/彻底删、改名 |
| 对话 | `app/sessions/chat.py` | 四个只读工具、上下文组装、SSE 流 |
| 接口 | `app/api/sessions.py` | 8 个 CRUD 路由 + `POST /{id}/chat`（SSE） |

### 落盘与索引

```
assets/_sessions/
├── _index.json          # 列表索引：只存 id/title/时间/novel/chapters/messages 计数
├── <id>.json            # 单个会话：{id, title, created_at, updated_at, novel, messages[]}
└── _trash/              # 软删除
```

- **列表只读索引**，不逐条打开会话文件——列表页要快，正文在点开时按 id 拉。
- **写会话文件在前、更新索引在后**：反过来的话，索引说存在、文件却写失败，列表会出现点不开的幽灵会话。
- **原子写**用 `mkstemp` + `os.fdopen` + `os.replace`，与 `asset_store._atomic_write` 同语义但不跨模块借私有名。
- **`rebuild_index()`** 从磁盘会话文件重建索引，用于索引损坏或手工删文件后的自愈。

### 数据口径

- **`messages` 是数组还是条数，看类型**：`SessionSummary.messages` 是 `int`（列表行），`SessionDetail.message_count` 是 `int`、`messages` 是数组（详情）。两者刻意不共用类型，避免「列表渲染成详情」这类误用。
- **`chapters` 是累计归档章数**，由 `result` 消息的 `meta.chapters` 累加，**不是生成次数**——一次生成三章算三章。
- **会话只存指针**：`result` 消息存小说名 + 章数 + 五类计数，不含产物正文。正文的事实源始终在 `assets/<小说名>/`，回看时去资产库读。代价是刷新后不能在对话里原地重看表格，但换来的是「会话记录不会与磁盘真相冲突」。
- **AIGC 用户消息存摘要行**（`《书名》 2 章`），不存章节原文。原文没有任何地方持久化，约 60KB/20 章的体积被省掉了；代价是刷新后不能一键重跑同一批章节。

### 标题推导

`service.derive_title()` 取首条用户消息首行、截 40 字。**只对默认标题「新会话」生效**——用户显式命名的标题不覆盖（前端懒创建时用默认标题建会话，首条提问才推导）。

### 自由对话（`chat.py`）

复用 `chains.build_chain()`：聊天与文生文的区别只是**不解析 JSON**，不是换一条链。工具全部只读，复用 `asset_store` 的既有只读函数，路径安全（`resolve()` 越界校验）直接继承：

| 工具 | 作用 |
| --- | --- |
| `chat_list_novels` | 列已归档小说（名字 / 标题 / 章数 / 条目数） |
| `chat_list_chapters` | 列某书的章节与每章文档名 |
| `chat_read_document` | 读一份 Markdown（超 8000 字截断） |
| `chat_list_prompts` | 列提示词条目与是否已出图 |

三条实现约束：

1. **工具必须只读**。工具一旦能写，模型就可能在一句「帮我改一下第二章」里真的改了分镜——创作文档的改动必须由人按下保存。测试断言工具名里不含 `save`/`delete`/`generate`/`purge`/`write`。
2. **工具异常要交给模型消化**，否则 `AssetNotFound`（`ValueError` 子类）会被 `api/errors.py` 全局映射成 **400**，让整条 SSE 流死掉。`create_agent` **没有** `handle_tool_errors` 形参（实测签名里没有），正确机制是 `ToolErrorMiddleware(on_error=...)`：回调返回字符串即转成 `ToolMessage(status="error")`，返回 `None` 则继续冒泡。只转 `AssetNotFound` / `OSError`（用户能自己纠正的），其余异常仍冒泡——内部堆栈不该序列化给模型。
3. **只收 `AIMessage` 的文本**。`stream_mode="messages"` 会从**所有**节点产出 chunk，包括工具节点；不过滤的话 `ToolMessage` 的 content（一段 JSON）会被当回复正文推给前端并写进落库消息（**实测踩到**，已加回归测试锁定）。

轮次上限用 `ModelCallLimitMiddleware(run_limit=8)`：`agent.py` 里没有任何轮次计数可复用（`asset_first_gate` 只管「资产未就绪时拒绝分镜」）。

上下文组装（`build_context`）只回放 `kind == "text"` 且 content 非空的消息：`steps` 是进度条、`result` 的 content 是空（正文是指针），回放它们会让模型看到空 AI 消息（部分 provider 直接拒绝）。截断两道：最近 20 条 + 30000 字符预算。

### SSE 协议

事件：`delta`（增量文本）、`tool`（工具调用摘要，不含工具返回正文）、`done`（完整回复 + meta）、`error`。**异常不冒泡**，SSE 连接必须能正常收尾。

落库在流末尾：模型输出完整后一次性写 user + assistant 两条，避免半截回复进历史；失败时也记一条 `kind="error"` 的 assistant 消息，用户回看能看到当时出过错。落库失败只记日志，不让已发出的流变成 500。

## 日志与提示词效率分析

`app/observability/logging.py` 用 loguru 做分级日志，两个钩子覆盖全程：

| 钩子 | 位置 | DEBUG / INFO / ERROR 各记什么 |
| --- | --- | --- |
| HTTP 中间件 | `app/observability/middleware.py` | DEBUG 请求进入（method / path / 请求体字节数，取 `content-length`）；INFO 请求完成（status / 耗时 / run_id）；ERROR 未捕获异常 |
| LangChain 回调 | `app/generation/chains.py` 的 `run_config` | DEBUG 每次模型调用起止（stage / mode / prompt_version / model / 字符数 / 输入·输出 token）；ERROR 模型异常 |

一次请求的所有日志带同一个 `run_id`（中间件 set 的 ContextVar，路由复用，回调读取），可用它把「HTTP 请求 → 两段模型调用」串成一条链。`run_id` 也回在 `/generate` 响应里，便于前后端对照。

设 `LLM_LOG_LEVEL=DEBUG`、`LLM_LOG_DIR=logs/`，跑几次请求后看 `logs/ai_skit.log`（JSON 行）：

```bash
LLM_LOG_LEVEL=DEBUG LLM_LOG_DIR=logs uv run uvicorn app.main:app --port 8001
jq -c 'select(.record.extra.event=="llm_end") | .record.extra' logs/ai_skit.log
```

`chars` 是拼接提示词字符数、`chars_each` 是逐条消息长度、`prompt_sha256` 是内容指纹（相同指纹说明两次喂的提示词一致），配合 `input_tokens` / `output_tokens` / `latency_ms` 就能判断「技能注入是不是太占 token」「换提示词后用量有没有涨」。

**脱敏是硬约束**：日志里只有字符数与哈希，没有章节原文、补充要求正文、system 规则全文或密钥。异常消息截 200 字、不记完整堆栈，防止请求体从局部变量漏进日志。默认 `LLM_LOG_LEVEL=INFO` 只输出请求摘要。

直接把 `app.generation.llm` 当库调用（脚本 / 定时任务，不经过 `main.py`）时，需自己调一次 `app.observability.logging.configure_logging()` 才会启用文件 sink；FastAPI 入口已自动调用。

## 目录结构

```
backend/
├── app/
│   ├── main.py              # FastAPI 入口 + CORS + 挂载日志中间件 + 启动日志配置
│   ├── api/                 # HTTP 接口层
│   │   ├── pipeline.py      # skills、generate-novel（+ /stream SSE 进度）、generate（+ extract-assets 别名）
│   │   ├── assets.py        # 资产库读写：列小说/提示词/读单条/保存/定稿/重渲染
│   │   ├── media.py         # 出图：preview / generate / collect / images 版本与 sidecar
│   │   ├── media_video.py   # 视频投产：preview / generate / retry / collect / jobs / audit / 片库与文件
│   │   ├── sessions.py      # 会话 CRUD + 自由对话 SSE
│   │   └── errors.py        # 异常 → 状态码的唯一映射（400 / 500）
│   ├── core/                # 核心层：配置与数据契约
│   │   ├── config.py        # 配置（provider / base_url / api_key / model / 调用参数 / 日志 / skills_*）
│   │   └── schemas.py       # Pydantic 契约（五类产出 + Shot/StoryboardGroup + 资产库清单 + 机检函数）
│   ├── generation/          # 生成层：切章 → 规则 → 链 → 单章 → agent → 多章编排
│   │   ├── prompts.py       # 两套 system 规则层（jinja2.Template）+ 输出契约
│   │   ├── chains.py        # 模型工厂 + LCEL 链 + RunnableConfig + UsageCollector
│   │   ├── llm.py           # 单章编排：消息组装 / 两段串行 / json 解析 / Pydantic 校验
│   │   ├── mock_data.py     # 无密钥联调用的样例产物（不出现在生产路径）
│   │   ├── chapters.py      # 多章切分：行首标题识别 / 逐字回拼 / @tool split_chapters
│   │   ├── agent.py         # 章内 create_agent：两个工具 + 顺序闸门 + 脚本假模型 + 编排调用计数
│   │   ├── graph.py         # LangGraph：split → generate（按章回环，内部进 agent）→ finalize；get_stream_writer 发进度；stream_novel_pipeline 流式入口
│   │   ├── archive.py       # 资产归档：final → assets/<小说名>/ 目录树（Markdown、跨章去重、原子写、尊重三态）
│   │   ├── image_prompts.py # S3 图片提示词：资产事实 + 固定版式模板 → IMG-...（纯函数、零 LLM）
│   │   ├── video_prompts.py # S6 视频提示词：分镜 → MOTION/GROUP 编译 + 机检 + 落盘（纯函数 + 1 次 LLM 补动作）
│   │   └── asset_store.py   # 资产库清单：_manifest.json 读写、稳定 id、三态迁移、路径安全
│   ├── sessions/            # 会话层：跨小说，落 assets/_sessions/
│   │   ├── store.py         # 目录解析 / 原子写 / 索引与会话文件读写 / rebuild_index
│   │   ├── service.py       # 标题推导 / 消息追加 / 列表 / 软删·恢复·彻底删 / 改名
│   │   └── chat.py          # 自由对话：四个只读工具 + 上下文组装 + SSE 流
│   ├── media/               # 出图层：端口 + provider + 任务层（图片 S7 设定图 / 视频 S7 投产）
│   │   ├── contract.py      # MediaProvider 与 AsyncMediaProvider 端口、请求/能力/结果契约、错误分类与脱敏
│   │   ├── settings.py      # MEDIA_* 配置（独立前缀，不认识具体厂商）
│   │   ├── jobs.py          # 图片任务：指纹、确认码、任务状态机（BaseMediaJob）、日额度账本（_media/）
│   │   ├── store.py         # 图片落盘：图片/<条目>-vN.png + sidecar + manifest.images[]
│   │   ├── service.py       # 出图三步协议：preview / generate_stream / collect
│   │   ├── refine.py        # 图生图返修：以上一版为参考重新出图
│   │   ├── video_jobs.py    # 视频任务：MediaVideoJob、指纹（含时长）、按秒额度、四类资损告警、audit
│   │   ├── video_service.py # 视频三步协议 + 异步轮询循环 + 缓存命中 + collect / retry
│   │   ├── video_store.py   # 视频落盘：章节/<章>/视频/<条目>-vN.mp4 + sidecar + manifest.videos[]
│   │   └── providers/       # 唯一允许出现厂商名的地方
│   │       ├── fixture.py   # 离线假图（标准库 zlib 画 PNG，零依赖）
│   │       ├── fixture_video.py # 离线占位片（跑通投产协议与播放器，不花钱）
│   │       ├── ark_seedream.py # 真实出图：OpenAI 兼容端点 + 载荷编译 + 错误映射
│   │       ├── ark_seedance.py # 真实出视频：submit/poll + 一级技术参数 + 错误码解析
│   │       └── registry.py  # 按名字装配；allow_paid=false 时拒绝真实厂商
│   ├── observability/       # 可观测层：分级日志、用量提取与请求中间件
│   │   ├── logging.py       # loguru 分级日志 + run_id ContextVar + LoggingCallback（脱敏落盘）
│   │   ├── usage.py         # token 用量提取（响应 stages 与日志共用一份规则）
│   │   └── middleware.py    # HTTP 中间件：绑定 run_id、记录请求起止
│   └── knowledge/           # 知识层：技能包加载
│       └── skills.py        # 扫描 SKILL.md、PyYAML 解析 frontmatter、references 内联展开、预算控制
├── skills/              # 技能库（每个技能一个目录 + SKILL.md + references/）
├── skill-bindings.yaml  # 项目侧「技能 → 类别」绑定表
├── tests/               # 本机测试目录，已 gitignore 不入库
│   ├── unit/            # 标准库 unittest 单测；prompt_baseline_v7.py 为迁移前提示词基线
│   └── manual/          # 手工试跑脚本（真实调用等，需凭据/网络，不参与 discover）
├── pyproject.toml       # 运行依赖 + dev 组（ruff），uv 项目定义
├── uv.lock              # 精确版本锁；uv sync --frozen 按它安装，不重新解析
├── .python-version      # 固定 Python 3.12
├── .env                 # 唯一配置文件，已 gitignore
└── .venv/               # uv 隔离环境，已 gitignore
```

## 验证与安全

```bash
cd backend
uv run python -m unittest discover -s tests   # 248 tests OK
uv run ruff check app tests                   # All checks passed
```

- 仓库内没有密钥。`backend/.env` 是唯一配置文件，已被忽略且从未进入 git 历史；空 key 自动走 mock。
- `backend/tests/`（测试用例）与 `docs/reviews/`（PRD 评审记录）属本机过程资产，仓库根 `.gitignore` 已排除，不入库。
- `.idea/`、`.workbuddy/`、`frontend/node_modules/` 由仓库根 `.gitignore` 排除，不依赖本机全局配置。
- 章节原文按不可信输入处理：与指令分隔、不进模板引擎、不改字。
- 小说原文可能受版权约束；产物默认仅本地留存。本仓库暂未指定统一许可证；各技能包在 `SKILL.md` frontmatter 中各自声明 `license`。
