/** 五类文生文产出，字段口径与后端 schemas.py 一一对应 */

export interface Character {
  name: string;
  appearance: string;
  /** 跨场不变的「外观特征」（疤痕/痣/配饰/身形） */
  stable_features: string;
  /** 「本集状态」：换装、伤污、淋湿、持物等阶段变化；无变化为空 */
  state?: string;
  /** 声线依据：音域质地、语速、语气；无台词为空 */
  voice: string;
  /** 资产描述：供下游写图片提示词时引用；不含版式/画幅/景别（那些属 S3 阶段） */
  prompt: string;
}

export interface Prop {
  name: string;
  /** 归属角色名；环境陈设留空 —— 这就是「角色道具」的判据 */
  owner: string;
  appearance: string;
  state_changes: string;
  prompt: string;
}

export interface Scene {
  name: string;
  time: string;
  light: string;
  atmosphere: string;
  prompt: string;
}

export interface Shot {
  shot_no: number;
  duration: number;
  shot_size: string;
  angle: string;
  camera: string;
  function: string;
  content: string;
  dialogue: string;
  /** 谁｜画面位置｜朝向｜机位在轴线哪一侧 */
  blocking: string;
}

/** 一个 15s 组；一章通常切多组 */
export interface StoryboardGroup {
  group_id: string;
  duration: number;
  location: string;
  summary: string;
  shots: Shot[];
}

/** 站位：把分镜表的站位列按组聚合，与 shots[].blocking 永远一致 */
export interface Blocking {
  group_id: string;
  location: string;
  text: string;
}

export interface GateIssue {
  code: string;
  group_id: string;
  detail: string;
}

/** auto 出全五类（2 次调用）；assets_only 只出资产（1 次）；per_type 三类并发（3 次） */
export type ExtractMode = "auto" | "assets_only" | "per_type" | "visual_only";

/** 技能菜单条目（只有元数据，不含正文） */
export interface SkillInfo {
  name: string;
  description: string;
  /** 显式声明的类别；未声明时为 ["manual"]，只能按名字手动选择 */
  categories: string[];
  version: string;
  license: string;
  display_name: string;
  body_chars: number;
  /** 正文引用的参考文件，装载时会被内联展开 */
  refs: string[];
  /** 非致命提示，如 name 与目录名不一致 */
  notes: string[];
}

export interface SkillCatalogResponse {
  skills: SkillInfo[];
  /** 格式不合法、已被后端跳过的技能文件 */
  errors: string[];
}

/** 主路径只需要 chapter，其余全是可选 */
export interface GenerateRequest {
  chapter: string;
  character_hint?: string;
  prop_hint?: string;
  scene_hint?: string;
  mode?: ExtractMode;
  /** 单组目标时长（秒），默认 15 */
  target_duration?: number;
  /** 本次最多出几组，超出的标记 truncated */
  max_groups?: number;
  /** 留空 = 按声明类别自动装载；点名 = 只装这些 */
  skills?: string[];
  /** 仅 mode="visual_only" 时需要：把上次返回的三类资产原样带回来，只重跑分镜 */
  assets?: { characters: Character[]; props: Prop[]; scenes: Scene[] };
  /** 只拆这些场次（逐字取场景名），长章按场分片用；空 = 整章 */
  scene_filter?: string[];
}

export interface GenerateResponse {
  run_id: string;
  model: string;
  mock: boolean;

  characters: Character[];
  props: Prop[];
  scenes: Scene[];
  blockings: Blocking[];
  storyboards: StoryboardGroup[];

  latency_ms: number;
  prompt_version: string;
  mode: ExtractMode;
  llm_calls: number;
  /** agent 编排自己发起的模型调用（选工具 / 收尾），与生成的 llm_calls 分开计 */
  agent_calls: number;
  hints_used: string[];
  injection_warning: boolean;
  skills_loaded: string[];
  skills_skipped: string[];
  /** 已内联展开 / 因预算未展开的参考文件数量 */
  skills_refs_expanded: number;
  skills_refs_skipped: number;

  /** 每段的耗时与产出条数 */
  stages: Record<string, unknown>[];
  /** 机检结果（S4 硬规则的代码版），首版只提示不阻断 */
  gate_issues: GateIssue[];
  total_groups_estimated: number;
  truncated: boolean;
}

/** 资产库：清单条目与三态状态 */
export type PromptStatus = "draft" | "edited" | "approved";

export interface PromptEntry {
  id: string;
  img_id: string;
  category: string;
  asset_name: string;
  path: string;
  status: PromptStatus;
  body_hash: string;
  updated_at: string;
}

export interface PromptDetail extends PromptEntry {
  body: string;
  generated_body: string;
}

export interface NovelAssetSummary {
  name: string;
  title: string;
  updated_at: string;
  entries: number;
  draft: number;
  edited: number;
  approved: number;
  /** 章节目录数（章节不进清单，按磁盘统计） */
  chapters?: number;
}

/** 章节目录下的一份文档：角色站位.md / 分镜.md */
export interface ChapterDoc {
  name: string;
  path: string;
  size: number;
  updated_at: string;
}

/** 一个章节目录：标题名 + 其下文档 */
export interface ChapterEntry {
  title: string;
  path: string;
  docs: ChapterDoc[];
}

/** 任意归档 Markdown 的正文（章节文档只读） */
export interface AssetDocument {
  path: string;
  name: string;
  body: string;
}

async function assetFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "请求失败");
  }
  return res.json();
}

export function listAssetNovels(): Promise<NovelAssetSummary[]> {
  return assetFetch("/api/assets/novels");
}

export function listAssetPrompts(novel: string): Promise<PromptEntry[]> {
  return assetFetch(`/api/assets/novels/${encodeURIComponent(novel)}/prompts`);
}

/** 章节目录与文档清单（只列文件名，正文走 getAssetDocument） */
export function listAssetChapters(novel: string): Promise<ChapterEntry[]> {
  return assetFetch(`/api/assets/novels/${encodeURIComponent(novel)}/chapters`);
}

/** 读任意归档 Markdown（章节站位/分镜只读查看） */
export function getAssetDocument(novel: string, path: string): Promise<AssetDocument> {
  return assetFetch(
    `/api/assets/novels/${encodeURIComponent(novel)}/document?path=${encodeURIComponent(path)}`,
  );
}

export function getAssetPrompt(id: string): Promise<PromptDetail> {
  return assetFetch(`/api/assets/prompts/${encodeURIComponent(id)}`);
}

export function saveAssetPrompt(id: string, body: string): Promise<PromptDetail> {
  return assetFetch(`/api/assets/prompts/${encodeURIComponent(id)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ body }),
  });
}

export function approveAssetPrompt(id: string): Promise<PromptDetail> {
  return assetFetch(`/api/assets/prompts/${encodeURIComponent(id)}/approve`, {
    method: "POST",
  });
}

export function regenerateAssetPrompt(id: string): Promise<PromptDetail> {
  return assetFetch(`/api/assets/prompts/${encodeURIComponent(id)}/regenerate`, {
    method: "POST",
  });
}

/**
 * 删除回告。删除一律**移入回收站**而不是直接抹盘（AGENTS.md「可归档、不可静默清理」），
 * 所以 `trash_path` 是找回数据的唯一线索，前端必须展示出来。
 */
export interface AssetDeleteResult {
  deleted: "prompt" | "novel";
  novel: string;
  /** 相对 <asset_root> 的回收站落点，如 _trash/20261203-192800-冒姓琅琊-角色-王扬 */
  trash_path: string;
  asset_name?: string;
  category?: string;
  removed_images?: number;
  entries?: number;
  images?: number;
  videos?: number;
  video_prompts?: number;
  chapters?: number;
}

/** 删除单个资产条目（整个条目目录：资产事实 + 提示词 + 已出图） */
export function deleteAssetPrompt(id: string): Promise<AssetDeleteResult> {
  return assetFetch(`/api/assets/prompts/${encodeURIComponent(id)}`, { method: "DELETE" });
}

/** 删除整本小说（连带图片/视频/任务记录/清单；全局额度账本不动） */
export function deleteAssetNovel(novel: string): Promise<AssetDeleteResult> {
  return assetFetch(`/api/assets/novels/${encodeURIComponent(novel)}`, { method: "DELETE" });
}

export interface TrashItem {
  name: string;
  path: string;
  /** 形如 20261203-192800 */
  deleted_at: string;
  /** 可读标签，如「王扬（角色）」或小说名 */
  label: string;
  kind: "novel" | "prompt" | "unknown";
  novel: string;
  category: string;
  /** 这一格里还有多少文件 */
  files: number;
  /** 是否带索引快照，能补回清单 */
  restorable: boolean;
}

export interface AssetRestoreResult {
  restored: "novel" | "prompt";
  novel: string;
  path: string;
  /** 补回的清单条目数 */
  entries: number;
  images: number;
  deleted_at: string;
}

/** 回收站内容：删了什么、何时删的、还剩多少文件、能否恢复 */
export function listAssetTrash(): Promise<TrashItem[]> {
  return assetFetch("/api/assets/trash");
}

/** 从回收站恢复：挪回原位 + 照索引快照补回清单 */
export function restoreAssetTrash(name: string): Promise<AssetRestoreResult> {
  return assetFetch(`/api/assets/trash/${encodeURIComponent(name)}/restore`, {
    method: "POST",
  });
}

export interface TrashPurgeResult {
  /** 抹掉的项数；单项删除为 1 */
  purged: number;
  /** 抹掉的文件总数 */
  files: number;
  name: string;
  novel: string;
  deleted_at: string;
}

/** 彻底删除回收站里的一项：**真删盘，不可恢复** */
export function purgeAssetTrash(name: string): Promise<TrashPurgeResult> {
  return assetFetch(`/api/assets/trash/${encodeURIComponent(name)}`, {
    method: "DELETE",
  });
}

/** 清空整个回收站：**真删盘，不可恢复** */
export function purgeAllAssetTrash(): Promise<TrashPurgeResult> {
  return assetFetch("/api/assets/trash", { method: "DELETE" });
}

export async function listSkills(categories?: string[]): Promise<SkillCatalogResponse> {
  const query = categories?.length
    ? `?categories=${encodeURIComponent(categories.join(","))}`
    : "";
  const res = await fetch(`/api/pipeline/skills${query}`);
  if (!res.ok) {
    throw new Error("技能列表加载失败");
  }
  return res.json();
}

export async function generatePackage(req: GenerateRequest): Promise<GenerateResponse> {
  const res = await fetch("/api/pipeline/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "请求失败");
  }
  return res.json();
}

/** 多章编排只放开三种模式；visual_only 依赖单章外部资产表，逐章生成时语义不成立 */
export type NovelExtractMode = "auto" | "assets_only" | "per_type";

export interface NovelGenerateRequest {
  novel_title: string;
  /** 若干章的「标题行 + 正文」，标题独占一行、从「第X章」开头 */
  content: string;
  character_hint?: string;
  prop_hint?: string;
  scene_hint?: string;
  mode?: NovelExtractMode;
  target_duration?: number;
  max_groups?: number;
  skills?: string[];
  scene_filter?: string[];
}

export interface ChapterOutput {
  index: number;
  title: string;
  text_chars: number;
  characters: Character[];
  props: Prop[];
  scenes: Scene[];
  blockings: Blocking[];
  storyboards: StoryboardGroup[];
  latency_ms: number;
  prompt_version: string;
  mode: string;
  llm_calls: number;
  agent_calls: number;
  hints_used: string[];
  injection_warning: boolean;
  skills_loaded: string[];
  skills_skipped: string[];
  skills_refs_expanded: number;
  skills_refs_skipped: number;
  stages: Record<string, unknown>[];
  gate_issues: GateIssue[];
  total_groups_estimated: number;
  truncated: boolean;
}

export interface NovelGenerateResponse {
  run_id: string;
  model: string;
  mock: boolean;
  novel_title: string;
  chapter_count: number;
  chapters: ChapterOutput[];
  total_llm_calls: number;
  total_agent_calls: number;
  total_latency_ms: number;
  total_characters: number;
  total_props: number;
  total_scenes: number;
  total_storyboards: number;
  injection_warning: boolean;
  gate_issue_count: number;
  archive: {
    root: string;
    novel_dir: string;
    files_written: number;
    image_prompt_entries: number;
    image_prompts_written: number;
    prompts_skipped: number;
    prompt_draft: number;
    prompt_edited: number;
    prompt_approved: number;
    errors: string[];
  } | null;
}

/** 生成进度事件：只报阶段，不含内容；total=0 表示总数未知（不确定态） */
export interface ProgressEvent {
  phase: "split" | "chapter" | "finalize" | "archive" | string;
  text: string;
  step: number;
  total: number;
}

/** 进度流回调；done 拿到完整结果，error 拿到错误文案 */
export interface StreamHandlers {
  onProgress: (event: ProgressEvent) => void;
  onDone: (result: NovelGenerateResponse) => void;
  onError: (message: string) => void;
  /** 供取消生成用（AbortController.signal） */
  signal?: AbortSignal;
}

/** POST + ReadableStream 解析 SSE（EventSource 只支持 GET，带正文的请求不能用它） */
export async function generateNovelStream(
  req: NovelGenerateRequest,
  handlers: StreamHandlers,
): Promise<void> {
  const res = await fetch("/api/pipeline/generate-novel/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
    signal: handlers.signal,
  });
  if (!res.ok || !res.body) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "请求失败");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    // SSE 帧以空行分隔；一次 read 可能含多帧或半帧，按 \n\n 切，末段留到下一轮。
    let split: number;
    while ((split = buffer.indexOf("\n\n")) >= 0) {
      const frame = buffer.slice(0, split);
      buffer = buffer.slice(split + 2);
      let event = "";
      let data = "";
      for (const line of frame.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (!event || !data) continue;
      const payload = JSON.parse(data);
      if (event === "progress") handlers.onProgress(payload as ProgressEvent);
      else if (event === "done") handlers.onDone(payload as NovelGenerateResponse);
      else if (event === "error") handlers.onError(payload.message || "生成失败");
    }
  }
}

export async function generateNovel(req: NovelGenerateRequest): Promise<NovelGenerateResponse> {
  const res = await fetch("/api/pipeline/generate-novel", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "请求失败");
  }
  return res.json();
}

/** ---------------------------------------------------------------- 出图（S7 设定图投产） */

/** 一张已落盘的设定图；完整技术档案走 getMediaSidecar */
export interface MediaImageRecord {
  id: string;
  prompt_id: string;
  novel: string;
  category: string;
  asset_name: string;
  img_id: string;
  /** 该条目的第几版；只增不减，旧版留着能退 */
  version: number;
  /** 相对小说目录的路径，读图走 mediaFileUrl */
  path: string;
  sidecar: string;
  mime: string;
  bytes: number;
  sha256: string;
  width: number | null;
  height: number | null;
  provider: string;
  model: string;
  size: string;
  ratio: string;
  seed: number | null;
  fingerprint: string;
  job_id: string;
  /** 是否为该条目的当前选用版本 */
  selected: boolean;
  created_at: string;
}

/** 预览回告：算账不花钱，给确认码与阻塞项 */
export interface MediaPreview {
  job_id: string;
  novel: string;
  prompt_id: string;
  img_id: string;
  title: string;
  category: string;
  /** 确认码：CONFIRM <job_id> <fingerprint[:12]>，改任何参数都会失效 */
  confirmation: string;
  fingerprint: string;
  prompt_hash: string;
  prompt_chars: number;
  provider: string;
  model: string;
  size: string;
  ratio: string;
  seed: number | null;
  n: number;
  state: string;
  /** 非空表示现在提交必然失败 */
  blocking: string[];
  warnings: string[];
  cost_estimate: number | null;
  /** False 时只允许离线 fixture，真实厂商会被拒绝 */
  allow_paid: boolean;
  quota: { date: string; submitted: number; cost: number; quota: number; remaining: number | null };
  /** 同指纹已有产物时直接给出，无需重跑 */
  cached: MediaImageRecord | null;
  images: MediaImageRecord[];
  /** 已有图不是按当前提示词出的 */
  prompt_stale: boolean;
  /** 本次绑定的参考图（图生图时非空） */
  reference_image_id?: string;
  reference_image?: { id: string; label: string; path: string } | null;
}

export interface MediaRefineDraft {
  prompt_id: string;
  novel: string;
  title: string;
  addition: string;
  before_body: string;
  after_body: string;
  /** 用户确认后原样 PUT 到 /api/assets/prompts/{id} 落盘 */
  after_markdown: string;
  /** unified diff 行：+ 新增 / - 删除 / 空格 上下文 */
  diff: string[];
  /** LLM 实际输出的补丁，供回溯 */
  patches: Array<{ op: string; anchor: string; text: string }>;
  base_hash: string;
  after_hash: string;
  usage: { input_tokens: number; output_tokens: number; total_tokens: number; llm_calls: number; llm_errors: number };
  prompt_version: string;
  warnings: string[];
}

export interface MediaImagesResponse {
  novel: string;
  images: MediaImageRecord[];
  current_body_hash: Record<string, string>;
}

export interface MediaStreamHandlers {
  onProgress: (event: ProgressEvent) => void;
  /** 每落盘一张图推一条 */
  onMedia: (image: MediaImageRecord) => void;
  onDone: (payload: {
    cached: boolean;
    images?: MediaImageRecord[];
    image?: MediaImageRecord;
    latency_ms?: number;
    cost_estimate?: number | null;
    appended_suffix?: string;
  }) => void;
  onError: (message: string) => void;
  signal?: AbortSignal;
}

/** 读图片本体：路径相对小说目录，后端校验越界与后缀 */
export function mediaFileUrl(novel: string, path: string): string {
  return `/api/media/file?novel=${encodeURIComponent(novel)}&path=${encodeURIComponent(path)}`;
}

export function previewMedia(
  promptId: string,
  seed?: number | null,
  referenceImageId = "",
): Promise<MediaPreview> {
  return assetFetch("/api/media/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      prompt_id: promptId,
      seed: seed ?? null,
      reference_image_id: referenceImageId,
    }),
  });
}

/** 追加描述 → LLM 补丁式融合草案：不落盘、不出图、不扣图费 */
export function refineMedia(
  promptId: string,
  addition: string,
  referenceImageId = "",
): Promise<MediaRefineDraft> {
  return assetFetch("/api/media/refine", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      prompt_id: promptId,
      addition,
      reference_image_id: referenceImageId,
    }),
  });
}

export function listMediaImages(novel: string, promptId = ""): Promise<MediaImagesResponse> {
  const query = promptId ? `?novel=${encodeURIComponent(novel)}&prompt_id=${encodeURIComponent(promptId)}` : `?novel=${encodeURIComponent(novel)}`;
  return assetFetch(`/api/media/images${query}`);
}

export function selectMediaImage(imageId: string): Promise<MediaImageRecord> {
  return assetFetch(`/api/media/images/${encodeURIComponent(imageId)}/select`, { method: "POST" });
}

export function getMediaSidecar(imageId: string): Promise<Record<string, unknown>> {
  return assetFetch(`/api/media/images/${encodeURIComponent(imageId)}/sidecar`);
}

/**
 * 提交出图。事件：progress 若干 → media 每张一条 → done；失败走 error。
 * 与生成主链路共用同一套 SSE 解析手法（POST + ReadableStream）。
 */
export async function generateMediaStream(
  promptId: string,
  confirmation: string,
  handlers: MediaStreamHandlers,
): Promise<void> {
  const res = await fetch("/api/media/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ prompt_id: promptId, confirmation }),
    signal: handlers.signal,
  });
  if (!res.ok || !res.body) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "请求失败");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let split: number;
    while ((split = buffer.indexOf("\n\n")) >= 0) {
      const frame = buffer.slice(0, split);
      buffer = buffer.slice(split + 2);
      let event = "";
      let data = "";
      for (const line of frame.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (!event || !data) continue;
      const payload = JSON.parse(data);
      if (event === "progress") handlers.onProgress(payload as ProgressEvent);
      else if (event === "media") handlers.onMedia(payload as MediaImageRecord);
      else if (event === "done") handlers.onDone(payload);
      else if (event === "error") handlers.onError(payload.message || "出图失败");
    }
  }
}

/** ---------------------------------------------------------------- 视频提示词（S6） */

/** 清单里的一条逐镜/逐组索引：定位与状态，正文只在《视频提示词.md》里 */
export interface VideoPromptItem {
  id: string;
  kind: "MOTION" | "GROUP";
  shot_ref: string;
  /** MOTION 所属分组；空表示单拍 */
  group_id: string;
  duration: number;
  generate_mode: string;
  /** 起始帧槽位 ID；空表示无 */
  first_frame: string;
  last_frame: string;
  prompt_hash: string;
  status: PromptStatus;
}

/** 清单里的一份章节级《视频提示词.md》索引 */
export interface VideoPromptEntry {
  id: string;
  novel: string;
  chapter: string;
  episode: string;
  path: string;
  status: PromptStatus;
  body_hash: string;
  updated_at: string;
  items: VideoPromptItem[];
}

/** 单份全文 + 模板对照副本 */
export interface VideoPromptDetail extends VideoPromptEntry {
  body: string;
  generated_body: string;
}

export function listVideoPrompts(novel: string): Promise<VideoPromptEntry[]> {
  return assetFetch(`/api/assets/novels/${encodeURIComponent(novel)}/video-prompts`);
}

export function getVideoPrompt(videoId: string): Promise<VideoPromptDetail> {
  return assetFetch(`/api/assets/video-prompts/${encodeURIComponent(videoId)}`);
}

/** 保存人工编辑：后端校验 MOTION 结构与可复制段落，状态置 edited */
export function saveVideoPrompt(videoId: string, body: string): Promise<VideoPromptDetail> {
  return assetFetch(`/api/assets/video-prompts/${encodeURIComponent(videoId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ body }),
  });
}

/** S6：定稿分镜 → 视频提示词。回读归档的分镜.md，本阶段是编译器不是创作者 */
export interface VideoPromptCompileRequest {
  novel_title: string;
  chapter_title: string;
  episode?: string;
  language?: "zh" | "en";
  max_group_seconds?: number;
  /** False 时只走确定性编译（零 LLM），便于离线回归 */
  use_llm?: boolean;
  write?: boolean;
}

/**
 * 后端 `VideoPromptResponse` 的逐字映射（`app/core/schemas.py`）。
 *
 * 曾经这里写成 `novel/chapter/blocking/issues`，与后端 `novel_title/chapter_title/
 * gate_issues` 对不上；`assetFetch` 直接 `res.json()` 断言类型，`vue-tsc` 抓不到，
 * 于是「机检未通过」这条最常见的失败路径会在运行时炸
 * `Cannot read properties of undefined (reading 'length')`（P-3）。
 * 字段名一律照后端抄，不在这里做重命名。
 */
export interface VideoPromptCompileResponse {
  novel_title: string;
  chapter_title: string;
  episode: string;
  motions: Array<{
    motion_id: string;
    title?: string;
    shot_ref?: string;
    duration: number;
    generate_mode: string;
  }>;
  groups: Array<{ group_id: string; duration: number; members: string[] }>;
  /** 整份正文；未落盘时也有值（便于前端预览），但不代表已写盘 */
  document?: string;
  /** 清单里的稳定 id（vp-...）；落盘后才有 */
  video_id: string;
  /** 落盘相对路径；未落盘为空 */
  path: string;
  written: boolean;
  /** 未落盘原因（edited/approved 保护、机检阻断等） */
  skipped_reason?: string;
  mock?: boolean;
  llm_calls: number;
  prompt_version: string;
  /** 机检问题；**阻断项也在这一个数组里**，没有单独的 blocking 字段 */
  gate_issues: Array<{ code: string; group_id?: string; detail: string }>;
  warnings: string[];
  total_duration?: number;
  latency_ms?: number;
}

export function compileVideoPrompts(
  req: VideoPromptCompileRequest,
): Promise<VideoPromptCompileResponse> {
  return assetFetch("/api/pipeline/video-prompts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

/** 定稿：edited → approved；之后重跑不会再覆盖主文件 */
export function approveVideoPrompt(videoId: string): Promise<VideoPromptDetail> {
  return assetFetch(`/api/assets/video-prompts/${encodeURIComponent(videoId)}/approve`, {
    method: "POST",
  });
}

/** ---------------------------------------------------------------- 出片（S7 视频投产） */

/** 一条已落盘的视频；完整技术档案走 getVideoSidecar */
export interface MediaVideoRecord {
  id: string;
  /** MOTION-EP001-001 或 GROUP-EP001-01；一条任务 = 一个条目 */
  entry_id: string;
  kind: "MOTION" | "GROUP";
  prompt_id: string;
  novel: string;
  category: string;
  asset_name: string;
  /** 该条目的第几版；只增不减，旧片留着能退 */
  version: number;
  /** 相对小说目录的路径，读片走 videoFileUrl */
  path: string;
  sidecar: string;
  mime: string;
  bytes: number;
  sha256: string;
  /** 视频时长（整秒）；按秒计费的依据 */
  duration: number;
  width: number | null;
  height: number | null;
  provider: string;
  model: string;
  ratio: string;
  seed: number | null;
  first_frame: string;
  last_frame: string;
  fingerprint: string;
  job_id: string;
  provider_job_id: string;
  selected: boolean;
  created_at: string;
}

/** 视频任务状态：比图片多 polling 中间态与 collected 终态 */
export type VideoJobState =
  | "planned"
  | "confirmed"
  | "submitted"
  | "polling"
  | "done"
  | "collected"
  | "failed";

/** 预览回告：算账不花钱，给确认码与阻塞项 */
export interface MediaVideoPreview {
  job_id: string;
  novel: string;
  entry_id: string;
  kind: "MOTION" | "GROUP";
  chapter: string;
  video_id: string;
  title: string;
  /** 确认码：CONFIRM <job_id> <fingerprint[:12]>，改任何参数都会失效 */
  confirmation: string;
  fingerprint: string;
  prompt_hash: string;
  prompt_chars: number;
  provider: string;
  model: string;
  /** 本次投产时长（整秒） */
  duration: number;
  duration_bounds: number[];
  ratio: string;
  seed: number | null;
  first_frame_id: string;
  last_frame_id: string;
  reference_audio: string;
  first_frame: string;
  last_frame: string;
  state: VideoJobState;
  /** 非空表示现在提交必然失败 */
  blocking: string[];
  cost_estimate: number | null;
  /** 计费单元；视频按秒 */
  billing_unit: string;
  allow_paid: boolean;
  quota: {
    date: string;
    modality: string;
    submitted: number;
    seconds: number;
    cost: number;
    quota: number;
    remaining: number | null;
  };
  cached: MediaVideoRecord | null;
  videos: MediaVideoRecord[];
}

/** 一条视频任务的状态（前端按 state 渲染转圈/打勾/重跑） */
export interface MediaVideoJob {
  job_id: string;
  novel: string;
  entry_id: string;
  kind: "MOTION" | "GROUP";
  prompt_id: string;
  title: string;
  duration: number;
  ratio: string;
  seed: number | null;
  state: VideoJobState;
  provider_job_id: string | null;
  progress: number;
  remote_state: string;
  cost: number;
  latency_ms: number;
  attempts: number;
  error: Record<string, unknown> | null;
  videos: MediaVideoRecord[];
  created_at: string;
  updated_at: string;
}

/** 资损告警：四类异常，前端在 /jobs 标红 */
export interface VideoAlert {
  ts: string;
  event: string;
  alert: string;
  job_id: string;
  detail: string;
  [key: string]: unknown;
}

export interface MediaVideoJobStatusResponse {
  novel: string;
  jobs: MediaVideoJob[];
  counts: Record<string, number>;
  quota: MediaVideoPreview["quota"];
  alerts: VideoAlert[];
}

export interface MediaVideoAuditResponse {
  novel: string;
  checked: number;
  ok: number;
  /** 有远端任务号但本地无产物：先 collect 再谈重试 */
  orphaned: string[];
  missing_files: string[];
  untracked_files: string[];
  state_regressions: string[];
  alerts: VideoAlert[];
}

export interface MediaVideosResponse {
  novel: string;
  videos: MediaVideoRecord[];
}

export interface MediaVideoStreamHandlers {
  onProgress: (event: ProgressEvent & { progress?: number }) => void;
  /** 落盘后推一条 */
  onMedia: (video: MediaVideoRecord) => void;
  onDone: (payload: {
    cached: boolean;
    video?: MediaVideoRecord;
    videos?: MediaVideoRecord[];
  }) => void;
  onError: (message: string, detail?: Record<string, unknown>) => void;
  signal?: AbortSignal;
}

/** 读视频本体：路径相对小说目录，后端校验越界与后缀 */
export function videoFileUrl(novel: string, path: string): string {
  return `/api/media/video/file?novel=${encodeURIComponent(novel)}&path=${encodeURIComponent(path)}`;
}

export interface VideoPreviewOptions {
  /** 小说名；**投产链路必填**——`MOTION-...` 是章内编号，跨章跨书重号（P-1） */
  novel?: string;
  /** 章节标题；与 novel 一起把查找范围钉死到一份文档 */
  chapter?: string;
  duration?: number | null;
  seed?: number | null;
  first_frame_id?: string;
  last_frame_id?: string;
  reference_audio?: string;
}

export function previewVideo(
  entryId: string,
  options: VideoPreviewOptions = {},
): Promise<MediaVideoPreview> {
  return assetFetch("/api/media/video/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      entry_id: entryId,
      novel: options.novel ?? "",
      chapter: options.chapter ?? "",
      duration: options.duration ?? null,
      seed: options.seed ?? null,
      first_frame_id: options.first_frame_id ?? "",
      last_frame_id: options.last_frame_id ?? "",
      reference_audio: options.reference_audio ?? "",
    }),
  });
}

export function listVideos(novel: string, entryId = ""): Promise<MediaVideosResponse> {
  const query = entryId
    ? `?novel=${encodeURIComponent(novel)}&entry_id=${encodeURIComponent(entryId)}`
    : `?novel=${encodeURIComponent(novel)}`;
  return assetFetch(`/api/media/videos${query}`);
}

export function selectVideo(videoId: string): Promise<MediaVideoRecord> {
  return assetFetch(`/api/media/videos/${encodeURIComponent(videoId)}/select`, {
    method: "POST",
  });
}

export function getVideoSidecar(videoId: string): Promise<Record<string, unknown>> {
  return assetFetch(`/api/media/videos/${encodeURIComponent(videoId)}/sidecar`);
}

export function listVideoJobs(novel: string): Promise<MediaVideoJobStatusResponse> {
  return assetFetch(`/api/media/video/jobs?novel=${encodeURIComponent(novel)}`);
}

export function auditVideos(novel: string): Promise<MediaVideoAuditResponse> {
  return assetFetch(`/api/media/video/audit?novel=${encodeURIComponent(novel)}`);
}

/** 只取既有远端结果，绝不重复提交（不重复计费） */
export function collectVideo(
  novel: string,
  jobId: string,
): Promise<{ job_id: string; state: string; collected: boolean; reason?: string; videos: MediaVideoRecord[] }> {
  return assetFetch("/api/media/video/collect", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ novel, job_id: jobId }),
  });
}

/**
 * 提交出片。事件：progress 若干（含 polling 中间态）→ media → done；失败走 error。
 * 与出图共用同一套 SSE 解析手法；差别是轮询期间每轮都推 progress，连接不会静默。
 */
export async function generateVideoStream(
  entryId: string,
  confirmation: string,
  handlers: MediaVideoStreamHandlers & { novel?: string; chapter?: string },
): Promise<void> {
  const res = await fetch("/api/media/video/generate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      entry_id: entryId,
      confirmation,
      novel: handlers.novel ?? "",
      chapter: handlers.chapter ?? "",
    }),
    signal: handlers.signal,
  });
  if (!res.ok || !res.body) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "请求失败");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let split: number;
    while ((split = buffer.indexOf("\n\n")) >= 0) {
      const frame = buffer.slice(0, split);
      buffer = buffer.slice(split + 2);
      let event = "";
      let data = "";
      for (const line of frame.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (!event || !data) continue;
      const payload = JSON.parse(data);
      if (event === "progress") handlers.onProgress(payload as ProgressEvent);
      else if (event === "media") handlers.onMedia(payload as MediaVideoRecord);
      else if (event === "done") handlers.onDone(payload);
      else if (event === "error")
        handlers.onError(payload.message || "出片失败", payload as Record<string, unknown>);
    }
  }
}
