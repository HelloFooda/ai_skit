<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import {
  deleteAssetNovel,
  deleteAssetPrompt,
  getAssetDocument,
  getAssetPrompt,
  listAssetChapters,
  listAssetNovels,
  listAssetPrompts,
  mediaFileUrl,
  regenerateAssetPrompt,
  saveAssetDocument,
  saveAssetPrompt,
  type AssetDeleteResult,
  type ChapterEntry,
  type MediaImageRecord,
  type NovelAssetSummary,
  type PromptDetail,
  type PromptEntry,
} from "./api";
import { useAssetMedia } from "./useAssetMedia";
import MediaConfirmDialog from "./MediaConfirmDialog.vue";
import RefineDrawer from "./RefineDrawer.vue";
import VideoPromptPanel from "./VideoPromptPanel.vue";
import ChapterVideoPrompts from "./ChapterVideoPrompts.vue";
import { hideToast, showToast } from "./useToast";

const props = withDefaults(defineProps<{ preferNovel?: string }>(), { preferNovel: "" });
/**
 * 小说增删要通知父组件：对话页的「已归档小说」下拉是 App 自己拉的，
 * 删完不通知它，下拉里就还留着已经删掉的小说。
 */
const emit = defineEmits<{ "novels-changed": [] }>();

const novels = ref<NovelAssetSummary[]>([]);
const selectedNovel = ref("");
const entries = ref<PromptEntry[]>([]);
const chapters = ref<ChapterEntry[]>([]);
// 「只看没做完的」：条目按 has_image、章节按 videos_complete 判断——都是事实，不是人工状态
const onlyUnfinished = ref(false);
const keyword = ref("");
const loading = ref(false);
const error = ref("");
const notice = ref("");

// 编辑抽屉：id → 详情（含正文与模板对照）
const openId = ref("");
const detail = ref<PromptDetail | null>(null);
const draft = ref("");
const saving = ref(false);
const showCompare = ref(false);

// 删除确认：两级（条目 / 整本小说）。删除不可逆，一律先过确认框。
const deleteTarget = ref<{
  kind: "prompt" | "novel";
  /** 条目删除用 prompt_id；小说删除用小说名 */
  key: string;
  label: string;
  /** 连带会删掉什么，写在确认框里让人看清代价 */
  detail: string;
} | null>(null);
const deleteBusy = ref(false);
/**
 * 整本小说删除的确认输入。只有 `kind === "novel"` 用它，条目级删除不加摩擦。
 *
 * 比对的是 `deleteTarget.key`（小说**目录名**，也是接口实际接受的那个串），
 * 不是展示用的 `label`——`label` 取的是 `title`，与目录名可能不同，拿它比对会让
 * 用户照着提示输也永远对不上。
 */
const deleteConfirmText = ref("");
const deleteConfirmed = computed(() => {
  const target = deleteTarget.value;
  if (!target) return false;
  if (target.kind !== "novel") return true; // 条目级：不需要输入
  return deleteConfirmText.value.trim() === target.key;
});
/** 最近一次删除的回告：留在页面上供用户照路径去磁盘找回 */
const lastDeleted = ref<AssetDeleteResult | null>(null);
// 章节页：左区三页签（分镜 / 角色站位 / 视频提示词）+ 右区出片，两块同屏
const openChapter = ref<ChapterEntry | null>(null);
/**
 * 章节目录名 → 文档名 → **磁盘上的**正文（保存成功或重新加载后更新）。
 *
 * 它只作「基线」：与草稿比对得出「有没有未保存修改」，也是「撤销修改」的还原点。
 * 用户在 textarea 里改的是 `chapterDrafts`，不直接动这里——否则一次误输入就把
 * 基线覆盖掉，撤销无从还原、也判断不出有没有改过。
 */
const chapterDocs = ref<Record<string, Record<string, string>>>({});
/**
 * 章节目录名 → 文档名 → 未保存的草稿。
 *
 * 草稿放在**父级**而不是各页签里：三个页签用 `v-show` 保 DOM，但用户可能先改
 * 分镜、切去改站位、再切回来——草稿必须活得比页签显示状态更久。放父级还让
 * 「切章/关页要不要拦」这件事只有一处判断，不用三个子组件各报一次。
 */
const chapterDrafts = ref<Record<string, Record<string, string>>>({});
/** 章节文档保存中的键（`章节/文档名`），用于按钮 loading 与重复提交保护 */
const chapterSaving = ref<Record<string, boolean>>({});
/** 章节文档保存失败的原因（按文档名），必须原样显示后端回给的原因 */
const chapterSaveError = ref<Record<string, string>>({});
/** 视频提示词页签的未保存状态：由子组件上报（它自己持有草稿） */
const videoPromptDirty = ref(false);
/** 子组件方法：切章/关页前要能替用户保存或丢弃 */
const videoPromptsRef = ref<InstanceType<typeof ChapterVideoPrompts> | null>(null);
/**
 * 未保存保护弹框。`null` 表示没有待决动作。
 *
 * 只拦「会真的丢内容」的三个动作：切章、关章节页、切小说。切页签**不拦**——
 * `v-show` 保住了草稿，切走再切回内容还在，弹框只会变成噪音。
 */
const leavePrompt = ref<{
  /** 用户想做的事：确认后执行 */
  action: () => void | Promise<void>;
  /** 提示里列出哪些文档有未保存修改 */
  docs: string[];
} | null>(null);
const chapterLoading = ref(false);
/**
 * 左区当前页签。**三块并排会让每一块都太窄**（1240px 时站位栏只剩 216px，
 * Markdown 一行折成两三个字），所以左区一次只显示一块、吃满左区宽度；
 * 右区「出片」始终在，不被 tab 化。
 */
type ChapterTab = "storyboard" | "blocking" | "video";
const chapterTab = ref<ChapterTab>("storyboard");
const CHAPTER_TABS: ReadonlyArray<{ key: ChapterTab; label: string }> = [
  { key: "storyboard", label: "分镜" },
  { key: "blocking", label: "角色站位" },
  { key: "video", label: "视频提示词" },
];
/**
 * 右栏编译/保存视频提示词后 +1，通知左区「视频提示词」页签重新取数。
 *
 * 两块看的是同一份 `视频提示词.md`：右边编译出新正文，左边不刷新就会停在旧全文上，
 * 而用户恰恰要对着左区核镜号/时长。计数器比事件总线简单，也不需要子组件互认。
 */
const videoPromptRefresh = ref(0);
/**
 * 左区滚动容器（三个页签共用一个滚动区，一次只显示一块）。
 *
 * 滚动位置**按页签分别记住**：共用一个容器时，分镜滚到第 500px 切到站位，
 * 站位会从第 500px 开始——那不是「记住位置」，是「串位置」。切回来也要回到
 * 分镜原来的位置，否则读长文时来回切一次就得重新找。切章时整组清零。
 */
const paneScrollEl = ref<HTMLElement | null>(null);
const paneScrollTop = ref<Record<ChapterTab, number>>({
  storyboard: 0,
  blocking: 0,
  video: 0,
});

function selectChapterTab(next: ChapterTab) {
  if (next === chapterTab.value) return;
  const el = paneScrollEl.value;
  if (el) paneScrollTop.value[chapterTab.value] = el.scrollTop;
  chapterTab.value = next;
  // 等 DOM 切到新面板（v-show 只切 display）再恢复它自己那一段位置
  void nextTick(() => {
    if (el) el.scrollTop = paneScrollTop.value[next] ?? 0;
  });
}

/**
 * 滚动时持续记账：「谁在滚就记谁」。
 *
 * 只在切页签那一刻读一次 `scrollTop` 也够用，但持续记账更稳：恢复位置本身会
 * 触发一次 `scroll` 事件，若只靠切页签时读取，就要额外区分「用户滚的」和
 * 「程序设的」；持续记账则写进去的值与当前 `chapterTab` 永远一致，不需要区分。
 */
function syncPaneScroll() {
  const el = paneScrollEl.value;
  if (el) paneScrollTop.value[chapterTab.value] = el.scrollTop;
}

/** 切章/关页：滚动位置整组清零，否则新章会继承上一章的滚动位置 */
function resetPaneScroll() {
  paneScrollTop.value = { storyboard: 0, blocking: 0, video: 0 };
  const el = paneScrollEl.value;
  if (el) el.scrollTop = 0;
}

/**
 * 右栏出片栏的通知：编译出新正文、或保存了正文之后，左区「视频提示词」页签
 * 必须重新取数——两块看的是同一份 `视频提示词.md`，右边编译完左边还停在旧全文，
 * 用户就会对着过期的条目表核镜号。
 *
 * 刷新走 `VideoPromptPanel` 的 `saved` 事件（见模板上的 `@saved`），不再靠
 * `notify` 文案里的关键词判断：文案是给人看的，改一个字（「已编译…」→「编译完成…」）
 * 就会让刷新悄悄失效，而且不会有任何报错。
 */
function onProduceNotify(message: string) {
  // 右栏的出片完成/选用版本这类即时反馈走 toast；接口错误仍在右栏内联（那里要读完）
  showToast(message);
}

/**
 * 《视频提示词.md》被改动（右栏编译落盘 / 左区保存成功）：**两边都刷新**。
 *
 * 两块看的是同一份文档：左区是编辑位、右区是投产位。任一边改完另一边停在旧正文，
 * 用户就会对着过期条目表核镜号、或者拿旧正文去投产。所以只用一个共享计数
 * `videoPromptRefresh`——左区页签按它重取，右栏按同一个值（`:refresh`）重取，
 * 不需要两条事件通道互相通知，也不会出现「一边刷了另一边没刷」。
 */
function onVideoPromptSaved() {
  videoPromptRefresh.value += 1;
}

/**
 * 页签键盘操作：WAI-ARIA tabs 模式（左右箭头换页签、Home/End 到首尾）。
 *
 * 只做点击不做键盘，键盘用户就只能靠 Tab 逐个穿过三个页签再回车，
 * 与「一组互斥页签」的语义不符。焦点跟随选中项（roving tabindex）。
 */
function onTabKeydown(event: KeyboardEvent) {
  const keys = CHAPTER_TABS.map((t) => t.key);
  const index = keys.indexOf(chapterTab.value);
  let next = index;
  if (event.key === "ArrowRight") next = (index + 1) % keys.length;
  else if (event.key === "ArrowLeft") next = (index - 1 + keys.length) % keys.length;
  else if (event.key === "Home") next = 0;
  else if (event.key === "End") next = keys.length - 1;
  else return;
  event.preventDefault();
  const key = keys[next];
  selectChapterTab(key);
  document.getElementById(`ch-tab-${key}`)?.focus();
}

// ---------------------------------------------------------------- 出图（S7 设定图）
// 出图状态与请求统一走共享层，和对话页资产抽屉共用同一套确认码 / 闸门逻辑。
const {
  imagesByPrompt,
  mediaPreview,
  mediaLoading,
  mediaBusy,
  mediaError,
  mediaStep,
  mediaSidecar,
  lightbox,
  refineSource,
  refineAddition,
  refineDraft,
  refineLoading,
  refineApplying,
  imagesOf,
  currentImage,
  loadImages,
  openMedia,
  confirmMedia,
  refineCurrent,
  activeReferenceId,
  buildRefineDraft,
  applyRefine,
  closeRefine,
  pickImage,
  showSidecar,
  closeMedia,
} = useAssetMedia((message) => {
  // 出图/选版/写回正文这类即时反馈走 toast（一闪而过、不挤布局）
  showToast(message);
});

/** 折叠状态：默认全部展开，只记被手动折叠的分类 */
const collapsed = ref<Record<string, boolean>>({});

const CATEGORY_LABELS: Record<string, string> = {
  character: "角色",
  scene: "场景",
  prop: "道具",
  chapter: "章节",
};
/*
 * 行底色表示**完成度**，不再是人工状态。
 *
 * 绿底 = 这条做完了，判据是事实：
 * - 条目：`entry.has_image`（出过设定图没有）
 * - 章节：`chapter.videos_complete`（本章该投产的条目全都有成片）
 *
 * 原先的绿底来自 `status === 'approved'`，也就是用户按过一次「定稿」按钮。
 * 那是人手工声明，与「有没有真的出图」无关——所以会出现「定稿了但一张图都没有」
 * 的绿行。定稿已取消（它唯一独立的作用「归档不覆盖」由 `edited` 承担），
 * 完成度改由事实推导，出图越多它越准。
 */

/** 分类目录的固定顺序，与后端 asset_store.CATEGORY_DIRS + CHAPTER_DIR 一致 */
const CATEGORY_ORDER = ["character", "scene", "prop", "chapter"];

/** 树上的一行：目录名 + 该行文档 + 可选清单条目（章节行没有条目） */
interface TreeRow {
  /** 条目名目录，如「唐欣妍」「第1章」 */
  dir: string;
  /** 目录里的文件名，如「唐欣妍-图片提示词.md」；章节行是汇总标签「分镜 + 站位」 */
  file: string;
  entry?: PromptEntry;
  docPath?: string;
  /**
   * 章节行：一个章节目录 = 一行，点开是章节页：分镜 / 角色站位 / 出片 三块同屏。
   * 之前是「一份文档一行」，同一章的 分镜/站位 散在两行、还各占一个出片按钮，
   * 既重复又容易点错——章节是**一个创作单元**，入口就该是一个。
   */
  chapter?: ChapterEntry;
}

/** 树上一个分类：固定中文目录名 + 其下条目 */
interface CategoryNode {
  key: string;
  /** 分类目录名，如「角色」——直接取 path 第一段，与磁盘一致 */
  folder: string;
  rows: TreeRow[];
}

/**
 * 按落盘层级拆条目：`角色/唐欣妍/唐欣妍-图片提示词.md` → 角色 › 唐欣妍 › 该文件。
 * 层级信息本来就写在清单的 `path` 里，前端只做拆解展示，不额外请求接口。
 * 章节不进清单，单独从 /chapters 接口读，拼成同样形状的第四组。
 */
const tree = computed<CategoryNode[]>(() => {
  const buckets = new Map<string, CategoryNode>();
  const kw = keyword.value.trim().toLowerCase();
  const hit = (...parts: string[]) =>
    !kw || parts.some((p) => p.toLowerCase().includes(kw));

  const list = onlyUnfinished.value
    ? entries.value.filter((e) => !e.has_image)
    : entries.value;
  for (const entry of list) {
    const segs = entry.path.split("/").filter(Boolean);
    const layered = segs.length >= 3;
    const folder = layered
      ? segs[0]
      : (CATEGORY_LABELS[entry.category] ?? entry.category);
    const dir = layered ? segs[1] : entry.asset_name;
    const file = layered ? segs.slice(2).join("/") : `${entry.asset_name}-图片提示词.md`;
    if (!hit(dir, file, entry.asset_name, entry.img_id)) continue;
    const node = buckets.get(entry.category) ?? {
      key: entry.category,
      folder,
      rows: [],
    };
    node.rows.push({ dir, file, entry });
    buckets.set(entry.category, node);
  }

  // 章节：**一个章节目录一行**（分镜 + 站位 + 出片合并进同一个章节页），按标题与文档名搜索
  for (const chapter of chapters.value) {
    // 「只看没做完的」：章节的完成度是「本章该投产的条目全都有成片」，由后端交叉比对
    // video_prompts[].items 与 videos[] 得出（videos_complete），前端不再自己猜。
    if (onlyUnfinished.value && chapter.videos_complete) continue;
    const names = chapter.docs.map((d) => d.name);
    if (!hit(chapter.title, ...names)) continue;
    const node = buckets.get("chapter") ?? { key: "chapter", folder: "章节", rows: [] };
    node.rows.push({
      dir: chapter.title,
      file: names.join(" + ") || "（空目录）",
      chapter,
    });
    buckets.set("chapter", node);
  }

  const rank = (key: string) => {
    const i = CATEGORY_ORDER.indexOf(key);
    return i < 0 ? CATEGORY_ORDER.length : i;
  };
  return [...buckets.values()]
    .sort((a, b) => rank(a.key) - rank(b.key))
    .map((node) => ({
      ...node,
      rows: node.rows.sort(
        (a, b) => a.dir.localeCompare(b.dir, "zh") || a.file.localeCompare(b.file, "zh"),
      ),
    }));
});

function toggle(key: string) {
  collapsed.value = { ...collapsed.value, [key]: !collapsed.value[key] };
}

function expandAll() {
  collapsed.value = {};
}

function collapseAll() {
  const next: Record<string, boolean> = {};
  for (const node of tree.value) next[node.key] = true;
  collapsed.value = next;
}

/** 抽屉里的面包屑：分类 › 条目 › 文件 */
const detailSegments = computed(() =>
  (detail.value?.path ?? "").split("/").filter(Boolean),
);

const selectedSummary = computed(() =>
  novels.value.find((n) => n.name === selectedNovel.value) ?? null,
);

/**
 * 清空所有「属于某本小说」的视图状态。
 *
 * **必须集中在一个函数里**：这些状态来自三个不同接口（`/novels` 摘要、`/prompts` 条目、
 * `/chapters` 章节），各自独立赋值。早先只清 `entries` 漏了 `chapters`，于是删完最后一本
 * 小说后页面一边显示「还没有归档资产」、一边把上一本的 3 个章节挂在树上。
 * 以后新增同类状态（比如出图索引），只要加进这里就不会再漏。
 */
function resetNovelView() {
  entries.value = [];
  chapters.value = [];
  openId.value = "";
  detail.value = null;
  openChapter.value = null;
  chapterDocs.value = {};
  clearChapterEditState();
}

/**
 * 清空章节编辑状态（草稿 / 保存错误 / 未保存标记 / 待决离开动作）。
 *
 * **必须与 `chapterDocs` 一起清**：草稿按「章节标题」为键，而「第一章」这种标题
 * 在每本书里都有——换了小说还留着草稿，新书的第一章会凭空显示上一本的修改。
 */
function clearChapterEditState() {
  chapterDrafts.value = {};
  chapterSaveError.value = {};
  chapterSaving.value = {};
  videoPromptDirty.value = false;
  leavePrompt.value = null;
}

async function loadNovels(prefer?: string) {
  loading.value = true;
  error.value = "";
  try {
    novels.value = await listAssetNovels();
    const target = prefer && novels.value.some((n) => n.name === prefer) ? prefer : novels.value[0]?.name;
    selectedNovel.value = target ?? "";
    // 一本小说都不剩（比如刚删完最后一本）：整块视图状态必须一起清，见 resetNovelView
    if (!target) resetNovelView();
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
}

async function loadPrompts() {
  if (!selectedNovel.value) {
    // 没有小说可读：清空而不是留旧值。裸 return 会让上一本的章节继续显示。
    resetNovelView();
    return;
  }
  loading.value = true;
  error.value = "";
  // 先清详情再拉列表：否则切换小说时右侧详情会短暂停在上一本的条目上。
  // entries / chapters 不在这里清——它们紧接着就被 Promise 结果覆盖，
  // 提前清会让列表闪一下空白。
  detail.value = null;
  openId.value = "";
  openChapter.value = null;
  chapterDocs.value = {};
  clearChapterEditState();
  try {
    const [promptList, chapterList] = await Promise.all([
      listAssetPrompts(selectedNovel.value),
      listAssetChapters(selectedNovel.value).catch(() => [] as ChapterEntry[]),
    ]);
    entries.value = promptList;
    chapters.value = chapterList;
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
  // 出图索引单独拉：失败也只降级为「没有图」，不影响提示词列表。
  await loadImages(selectedNovel.value);
}

/**
 * 切小说：章节页有未保存修改时先拦一道。
 *
 * **必须先把下拉拨回去**再问用户：草稿挂在「当前这本」的章节目录上，`selectedNovel`
 * 一旦变成新书，`loadPrompts` 会立刻按新书重拉、`openChapter` 被清掉，草稿既丢
 * 又可能被写到新书目录去。拨回时用一个一次性标记挡住自触发，否则 watch 会在
 * 「拨回 → 再次触发 → 再拨回」之间来回打转。
 */
let revertingNovel = false;
watch(selectedNovel, async (next, prev) => {
  if (revertingNovel) {
    revertingNovel = false;
    return;
  }
  if (prev && openChapter.value && chapterDirty.value) {
    revertingNovel = true;
    selectedNovel.value = prev;
    guardChapterLeave(() => {
      selectedNovel.value = next;
    });
    return;
  }
  await loadPrompts();
});

// 组件是 v-else 懒挂载：点 tab 那一次父组件的 ref 调用发生在挂载前会落空，
// 所以组件自己挂载时必须拉一次列表，否则首次进入资产库永远是空的。
onMounted(async () => {
  await loadNovels(props.preferNovel);
});

async function open(id: string) {
  // 从章节页点树上的条目：章节的未保存修改要先过一道，否则静默丢
  if (openChapter.value) {
    guardChapterLeave(() => openPromptDetail(id));
    return;
  }
  await openPromptDetail(id);
}

async function openPromptDetail(id: string) {
  openChapter.value = null;
  clearChapterEditState();
  openId.value = id;
  detail.value = null;
  draft.value = "";
  showCompare.value = false;
  loading.value = true;
  try {
    detail.value = await getAssetPrompt(id);
    draft.value = detail.value.body;
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
}

/**
 * 打开章节页：一次把该章所有文档拉齐，左区停在「分镜」页签。
 *
 * 左区三页签（分镜 / 角色站位 / 视频提示词）一次只显示一块、吃满左区宽度——
 * 三块并排时每块都太窄（实测 1240px 时站位栏只剩 216px，Markdown 一行折成两三个字），
 * 读起来很难受。右区「出片」始终在，因为投产前要对着左边核镜号/时长。
 */
async function openChapterDrawer(chapter: ChapterEntry) {
  if (!selectedNovel.value) return;
  openId.value = "";
  detail.value = null;
  openChapter.value = chapter;
  // 默认停分镜：它是 S6 的输入，也是进章节最先要看的东西；没有分镜就退站位
  chapterTab.value = chapter.docs.some((d) => d.name === "分镜.md")
    ? "storyboard"
    : "blocking";
  // 换章必须清滚动位置：否则新章会继承上一章的滚动位置
  resetPaneScroll();
  // 换章清空所有草稿/错误：它们都属于上一章，留着会串到这一章的文档上
  clearChapterEditState();
  await loadChapterDocs(chapter);
}

/**
 * 拉齐一章的全部文档正文，作为草稿基线。
 *
 * 一份失败不影响另一份：缺的显示空态而不是整框报错。`refresh` 为真时只覆盖
 * **没有未保存修改**的那几份——保存成功后的刷新不能把用户正在别处编辑的草稿冲掉。
 */
async function loadChapterDocs(chapter: ChapterEntry, onlyClean = false) {
  const title = chapter.title;
  chapterLoading.value = true;
  error.value = "";
  try {
    // 并发拉取：一份失败不影响另一份，缺的显示空态而不是整框报错
    const bodies = await Promise.all(
      chapter.docs.map(async (doc) => {
        try {
          const got = await getAssetDocument(selectedNovel.value, doc.path);
          return [doc.name, got.body] as const;
        } catch {
          return [doc.name, ""] as const;
        }
      }),
    );
    const fresh = Object.fromEntries(bodies);
    const merged: Record<string, string> = { ...(chapterDocs.value[title] ?? {}) };
    const nextDrafts: Record<string, string> = { ...(chapterDrafts.value[title] ?? {}) };
    for (const [name, body] of Object.entries(fresh)) {
      const draft = nextDrafts[name];
      // 有未保存修改的草稿保持不动：刷新是「读磁盘」，不该抹掉用户手上的输入
      if (onlyClean && draft !== undefined && draft !== merged[name]) continue;
      merged[name] = body;
      nextDrafts[name] = body;
    }
    chapterDocs.value = { ...chapterDocs.value, [title]: merged };
    chapterDrafts.value = { ...chapterDrafts.value, [title]: nextDrafts };
  } finally {
    chapterLoading.value = false;
  }
}

/** 当前章节某份文档的**草稿**正文（编辑框绑定的就是它） */
function chapterDraft(name: string): string {
  const title = openChapter.value?.title ?? "";
  return chapterDrafts.value[title]?.[name] ?? chapterDocs.value[title]?.[name] ?? "";
}

/** 写入草稿。不直接改基线——见 `chapterDocs` 的说明 */
function setChapterDraft(name: string, value: string) {
  const title = openChapter.value?.title;
  if (!title) return;
  const current = chapterDrafts.value[title] ?? {};
  chapterDrafts.value = { ...chapterDrafts.value, [title]: { ...current, [name]: value } };
  // 重新编辑就清掉上一次的保存失败提示：那是上一次动作的结论，不该一直挂着
  if (chapterSaveError.value[name]) {
    const next = { ...chapterSaveError.value };
    delete next[name];
    chapterSaveError.value = next;
  }
}

/** 该文档有没有未保存修改（草稿 ≠ 磁盘正文） */
function isDocDirty(name: string): boolean {
  const title = openChapter.value?.title ?? "";
  const draftText = chapterDrafts.value[title]?.[name];
  if (draftText === undefined) return false;
  return draftText !== (chapterDocs.value[title]?.[name] ?? "");
}

/** 本章当前有未保存修改的文档名（分镜 / 角色站位 / 视频提示词） */
function dirtyDocs(): string[] {
  const names: string[] = [];
  for (const name of ["分镜.md", "角色站位.md"]) {
    if (isDocDirty(name)) names.push(name);
  }
  if (videoPromptDirty.value) names.push("视频提示词.md");
  return names;
}

/** 整章有没有未保存修改：切章/关页/切小说前据此拦一道 */
const chapterDirty = computed(() => dirtyDocs().length > 0);

/** 某个页签有没有未保存修改（分镜/站位看草稿，视频提示词由子组件上报） */
function tabDirty(key: ChapterTab): boolean {
  if (key === "storyboard") return isDocDirty("分镜.md");
  if (key === "blocking") return isDocDirty("角色站位.md");
  return videoPromptDirty.value;
}

/**
 * 保存一份章节文档（`分镜.md` / `角色站位.md`）。
 *
 * 走 `PUT /api/assets/novels/{novel}/document`——**直接改主文件**，不是归档层的
 * `.generated.md` 保护那条路。失败必须显示后端原因（路径越界 / 非 .md / 文件
 * 不存在），不能吞成「保存失败」。
 */
async function saveChapterDoc(name: string): Promise<boolean> {
  const title = openChapter.value?.title;
  if (!title || chapterSaving.value[name]) return false;
  if (!isDocDirty(name)) return true;
  const doc = openChapter.value?.docs.find((d) => d.name === name);
  if (!doc) return false;
  chapterSaving.value = { ...chapterSaving.value, [name]: true };
  const nextError = { ...chapterSaveError.value };
  delete nextError[name];
  chapterSaveError.value = nextError;
  try {
    const saved = await saveAssetDocument(selectedNovel.value, doc.path, chapterDraft(name));
    // 基线跟草稿一起更新：保存后 dirty 必须归零，否则页签圆点永远亮着
    const baseDocs = { ...(chapterDocs.value[title] ?? {}), [name]: saved.body };
    chapterDocs.value = { ...chapterDocs.value, [title]: baseDocs };
    const drafts = { ...(chapterDrafts.value[title] ?? {}), [name]: saved.body };
    chapterDrafts.value = { ...chapterDrafts.value, [title]: drafts };
    showToast(`已保存《${name}》`);
    return true;
  } catch (e: unknown) {
    chapterSaveError.value = {
      ...chapterSaveError.value,
      [name]: e instanceof Error ? e.message : String(e),
    };
    return false;
  } finally {
    const done = { ...chapterSaving.value };
    delete done[name];
    chapterSaving.value = done;
  }
}

/** 放弃一份文档的未保存修改：退回磁盘基线 */
function discardChapterDoc(name: string) {
  const title = openChapter.value?.title;
  if (!title) return;
  const base = chapterDocs.value[title]?.[name] ?? "";
  const drafts = { ...(chapterDrafts.value[title] ?? {}), [name]: base };
  chapterDrafts.value = { ...chapterDrafts.value, [title]: drafts };
  const next = { ...chapterSaveError.value };
  delete next[name];
  chapterSaveError.value = next;
}

/**
 * 保存「所有」有未保存修改的文档（离开前的兜底选项）。
 *
 * 视频提示词由子组件自己存（它持有草稿与 id），父级只能通过暴露的方法调。
 * 任一份失败就返回 false，让调用方别继续离开——丢内容比多一次弹框糟得多。
 */
async function saveAllChapterDocs(): Promise<boolean> {
  let ok = true;
  for (const name of ["分镜.md", "角色站位.md"]) {
    if (isDocDirty(name)) ok = (await saveChapterDoc(name)) && ok;
  }
  if (videoPromptDirty.value) {
    const saved = await videoPromptsRef.value?.save();
    ok = Boolean(saved) && ok;
  }
  return ok;
}

/** 丢弃所有未保存修改（离开前的另一个选项） */
function discardAllChapterDocs() {
  for (const name of ["分镜.md", "角色站位.md"]) {
    if (isDocDirty(name)) discardChapterDoc(name);
  }
  if (videoPromptDirty.value) videoPromptsRef.value?.discard();
}

/**
 * 要离开章节页之前先过一道：有未保存修改就弹框，没有就直接执行。
 *
 * 拦三个动作（切章 / 关页 / 切小说），**不拦切页签**——`v-show` 保住了草稿，
 * 切走再切回内容还在，那里弹框只会变成噪音。
 */
function guardChapterLeave(action: () => void | Promise<void>) {
  const docs = dirtyDocs();
  if (!docs.length) {
    void action();
    return;
  }
  leavePrompt.value = { action, docs };
}

/** 离开保护弹框：先保存再走 */
async function leaveWithSave() {
  const prompt = leavePrompt.value;
  if (!prompt) return;
  const ok = await saveAllChapterDocs();
  if (!ok) return; // 保存失败：留在原地，错误已按文档显示出来
  leavePrompt.value = null;
  await prompt.action();
}

/** 离开保护弹框：丢弃修改直接走 */
async function leaveWithDiscard() {
  const prompt = leavePrompt.value;
  if (!prompt) return;
  discardAllChapterDocs();
  leavePrompt.value = null;
  await prompt.action();
}

/** 本章有没有《分镜.md》：出片栏据此决定「编译视频提示词」能不能点（S6 的输入是分镜） */
const chapterHasStoryboard = computed(() =>
  Boolean(openChapter.value?.docs.some((d) => d.name === "分镜.md")),
);

function close() {
  openId.value = "";
  detail.value = null;
  openChapter.value = null;
  notice.value = "";
  lightbox.value = null;
  clearChapterEditState();
  resetPaneScroll();
  closeMedia();
}

/** 关章节页：先过未保存保护 */
function requestCloseChapter() {
  guardChapterLeave(() => close());
}

/** 从树栏点开某一章：已在别的章节里且有未保存修改时先拦一道 */
function requestOpenChapter(chapter: ChapterEntry) {
  if (openChapter.value && openChapter.value.title === chapter.title) return;
  guardChapterLeave(() => openChapterDrawer(chapter));
}

// 迭代写回正文后，详情里的提示词编辑器要跟着刷新，否则用户看到的是旧正文。
// 只更新详情数据、不重建抽屉，避免详情闪一下消失。
watch(refineApplying, async (now, was) => {
  if (!was || now || !openId.value) return;
  try {
    const latest = await getAssetPrompt(openId.value);
    detail.value = latest;
    draft.value = latest.body;
  } catch {
    // 详情刷新失败不影响已经写回的正文，下次打开会重新读
  }
});

/**
 * 重新拉取小说摘要 + 当前小说的条目。
 *
 * **必须显式调 `loadPrompts`**：`loadNovels` 只刷新小说列表，而
 * `watch(selectedNovel, loadPrompts)` 在小说名没变时不会触发——只调 `loadNovels`
 * 会让删除/保存后列表停在旧数据上（删掉的条目还挂在树上，点进去 400）。
 */
async function refreshList() {
  const keepId = openId.value;
  await loadNovels(selectedNovel.value);
  await loadPrompts();
  if (keepId && entries.value.some((e) => e.id === keepId)) await open(keepId);
}

async function save() {
  if (!detail.value || !openId.value) return;
  saving.value = true;
  try {
    detail.value = await saveAssetPrompt(openId.value, draft.value);
    await refreshList();
    showToast("已保存为「已编辑」，重跑生成不会再覆盖这条");
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    saving.value = false;
  }
}

async function regenerate() {
  if (!openId.value) return;
  saving.value = true;
  try {
    await regenerateAssetPrompt(openId.value);
    await refreshList();
    showToast("已采用模板版本，状态回到「模板生成」");
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    saving.value = false;
  }
}

// ---------------------------------------------------------------- 删除

/** 打开条目删除确认：一个条目 = 一份资产事实 + 提示词 + 已出图 */
function askDeletePrompt(entry: PromptEntry) {
  // 每次打开都清空：残留上一次输入的名字等于绕过防误删
  deleteConfirmText.value = "";
  const images = imagesOf(entry.id).length;
  deleteTarget.value = {
    kind: "prompt",
    key: entry.id,
    label: entry.asset_name,
    detail: [
      `${entry.category === "character" ? "角色" : entry.category === "scene" ? "场景" : "道具"}条目目录整体删除`,
      "资产设定 + 提示词 + 备份副本",
      images ? `已出 ${images} 张设定图` : "无已出图",
    ].join(" · "),
  };
}

/** 打开整本小说删除确认：连带媒体与任务记录 */
function askDeleteNovel() {
  const s = selectedSummary.value;
  if (!s) return;
  deleteConfirmText.value = "";
  deleteTarget.value = {
    kind: "novel",
    key: s.name,
    label: s.title || s.name,
    detail: [
      `${s.entries} 条资产`,
      `${s.chapters} 章文档`,
      "全部设定图与视频",
      "任务记录与资损告警流",
      "（全局额度账本保留不动）",
    ].join(" · "),
  };
}

/** 关掉删除确认框：**必须清空输入**，否则下次打开会带着上次输的名字（等于绕过防误删） */
function cancelDelete() {
  if (deleteBusy.value) return;
  deleteTarget.value = null;
  deleteConfirmText.value = "";
}

async function confirmDelete() {
  const target = deleteTarget.value;
  if (!target || deleteBusy.value) return;
  // 双保险：按钮已 disabled，这里再挡一次（回车/程序触发都不该绕过）
  if (!deleteConfirmed.value) return;
  deleteBusy.value = true;
  error.value = "";
  try {
    const result =
      target.kind === "prompt"
        ? await deleteAssetPrompt(target.key)
        : await deleteAssetNovel(target.key);
    lastDeleted.value = result;
    deleteTarget.value = null;
    deleteConfirmText.value = "";
    // 删的是当前打开的条目 / 小说：先关掉详情，避免停留在已不存在的资源上
    if (target.kind === "prompt" && openId.value === target.key) close();
    if (target.kind === "novel") {
      close();
      const rest = novels.value.filter((n) => n.name !== target.key);
      selectedNovel.value = rest[0]?.name ?? "";
      await loadNovels(selectedNovel.value);
      // 通知 App 刷新对话页的候选下拉，否则删掉的小说还在那里
      emit("novels-changed");
    } else {
      await refreshList();
    }
    if (target.kind === "prompt") {
      // 条目删除的回告只是一句确认，走 toast
      showToast(`已删除「${target.label}」`);
    } else {
      // 删整本小说要留着 `trash_path`：用户要照着这个路径去磁盘找回，一闪而过就没了
      notice.value = `已删除小说「${target.label}」，可从 ${result.trash_path} 找回`;
    }
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    deleteBusy.value = false;
  }
}


/**
 * 复制：反馈走 toast。
 *
 * 「已复制」是纯确认——看到了就够，不需要停留、不需要操作，做成内联条会在读长文时
 * 每复制一次把下面内容顶下去再弹回来。失败同样走 toast（它也是即时动作反馈，
 * 不是需要照着排查的接口错误）。
 */
async function copy(text: string, key: string) {
  try {
    await navigator.clipboard.writeText(text);
    showToast(`已复制 ${key}`);
  } catch {
    showToast("复制失败，请手动选中文本");
  }
}

defineExpose({ loadNovels });
</script>

<template>
  <section class="library">
    <!--
      两栏：左树栏（小说选择 + 资产树），右详情主区。
      原来是「居中容器 + 侧滑抽屉」，详情压在列表上面、层级割裂；
      现在详情原地展示，选中什么就在右边看什么。
    -->
    <aside class="lib-tree">
      <div class="bar">
        <label for="novel-select">小说</label>
        <!--
          三个动作按钮改图标并各归其位：刷新跟小说名（重载的是这本书），
          展开/折叠跟搜索框（作用于下面这棵树）。文字按钮并排会占掉两行高度，
          而这三个都是高频但不重要的动作——图标 + title 足够认出。
        -->
        <div class="bar-row">
          <select id="novel-select" v-model="selectedNovel" :disabled="loading">
            <option v-for="n in novels" :key="n.name" :value="n.name">{{ n.title }}</option>
          </select>
          <button
            class="icon-btn"
            :disabled="loading || !novels.length"
            title="重新读取磁盘上的资产"
            aria-label="刷新"
            @click="loadNovels(selectedNovel)"
          >
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
              <path
                fill="none"
                stroke="currentColor"
                stroke-width="1.8"
                stroke-linecap="round"
                stroke-linejoin="round"
                d="M20 11a8 8 0 1 0-2.6 6M20 5v6h-6"
              />
            </svg>
          </button>
        </div>
        <div class="bar-row">
          <input
            v-model="keyword"
            class="search"
            type="search"
            placeholder="搜索角色 / 场景 / 道具 / 章节…"
            aria-label="搜索资产"
          />
          <button
            class="icon-btn"
            :disabled="!tree.length"
            title="全部展开"
            aria-label="全部展开"
            @click="expandAll"
          >
            <!-- 双层下折角：与「折叠」的双层上折角成对，一眼看出是同一组动作 -->
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
              <path
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
                d="M6 6l6 6 6-6M6 13l6 6 6-6"
              />
            </svg>
          </button>
          <button
            class="icon-btn"
            :disabled="!tree.length"
            title="全部折叠"
            aria-label="全部折叠"
            @click="collapseAll"
          >
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
              <path
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
                d="M6 18l6-6 6 6M6 11l6-6 6 6"
              />
            </svg>
          </button>
        </div>
        <label class="check">
          <input type="checkbox" v-model="onlyUnfinished" />
          仅看未完成
        </label>
      </div>

      <p v-if="!novels.length && !loading" class="empty">
        还没有归档资产。切到「生成」页，贴小说内容点一次生成，提示词会自动落到这里。
      </p>
      <p v-if="error" class="err">{{ error }}</p>

      <p v-if="novels.length && !tree.length && !loading" class="empty">
        <template v-if="keyword.trim()">没有匹配「{{ keyword.trim() }}」的条目。</template>
        <template v-else>当前筛选下没有条目。</template>
      </p>
      <!-- 层级与磁盘一致：分类目录 › 条目名目录 › 文档 -->
      <section v-for="node in tree" :key="node.key" class="category">
        <h2 class="block-title">
          <button
            class="fold"
            :aria-expanded="!collapsed[node.key]"
            :title="collapsed[node.key] ? '展开' : '折叠'"
            @click="toggle(node.key)"
          >
            <span class="caret" :class="{ closed: collapsed[node.key] }" aria-hidden="true">▾</span>
            <span class="folder-icon" aria-hidden="true">📁</span>
            {{ node.folder }}
            <span class="count">{{ node.rows.length }}</span>
          </button>
        </h2>
        <ul v-show="!collapsed[node.key]" class="entries">
          <li v-for="(item, i) in node.rows" :key="item.entry?.id ?? item.docPath ?? i" class="entry">
            <div v-if="item.entry" class="entry-row">
              <button
                class="entry-btn"
                :class="{ done: item.entry.has_image }"
                :title="`打开 ${item.entry.path}`"
                @click="open(item.entry.id)"
              >
                <span class="entry-main">
                  <span class="entry-dir">{{ item.dir }}</span>
                </span>
              </button>
              <!--
                删除：高危操作，所以做成「平时隐身、悬停才出现」的低存在感图标。
                20 个条目各摆一个粉色方块会把列表变成警告墙，真正想删的人反而不容易
                找到目标行——危险动作要克制，不能靠扎眼取胜。
                触摸设备没有 hover，用 @media (hover: none) 让它常驻但仍是灰的。
              -->
              <button
                class="row-action del"
                :title="`删除「${item.entry.asset_name}」及其提示词与已出图`"
                :aria-label="`删除「${item.entry.asset_name}」`"
                @click.stop="askDeletePrompt(item.entry)"
              >
                <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
                  <path
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.7"
                    stroke-linecap="round"
                    d="M5 7h14M10 7V5.5A1.5 1.5 0 0 1 11.5 4h1A1.5 1.5 0 0 1 14 5.5V7M6.5 7l.8 11.2A1.8 1.8 0 0 0 9.1 20h5.8a1.8 1.8 0 0 0 1.8-1.8L17.5 7"
                  />
                </svg>
              </button>
            </div>
            <!--
              章节行：一个章节目录一行。点开是章节页：分镜 / 角色站位 / 出片 三块同屏，
              章节的入口只留一个，不再在列表行上散落按钮。
            -->
            <div v-else class="entry-row">
              <button
                class="entry-btn doc"
                :class="{ done: item.chapter?.videos_complete }"
                :title="
                  item.chapter
                    ? `打开 ${item.dir}：分镜 + 角色站位 · 已出片 ${item.chapter.video_done}/${item.chapter.video_total}`
                    : `打开 ${item.dir}`
                "
                @click="item.chapter && requestOpenChapter(item.chapter)"
              >
                <span class="entry-main">
                  <span class="entry-dir">{{ item.dir }}</span>
                </span>
              </button>
            </div>
          </li>
        </ul>
      </section>
      <!--
        整本删除钉在树栏最底部：它是全页唯一「一按连带抹掉一本书全部资产」的入口，
        放在顶部按钮区里跟「刷新/展开」挤一排，误触代价太大。底部独立成区、上方留
        分隔线，既找得到又不顺手。
      -->
      <div v-if="selectedSummary" class="tree-foot">
        <button
          class="ghost danger"
          :disabled="loading"
          :title="`删除小说「${selectedSummary.title}」及其全部资产、图片、视频`"
          @click="askDeleteNovel"
        >
          删除本小说
        </button>
      </div>
    </aside>

    <main class="lib-detail">
      <!--
        内联提示条**只承载需要读、需要照着做的回告**（目前只有「删了整本小说，可从
        <trash_path> 找回」——用户要照这个路径去磁盘挪回来，一闪而过就没了）。
        复制成功、保存成功、出图完成这类即时反馈走全局 toast（`useToast`），
        不插进文档流，避免一出现就把下面内容顶下去。
        放在 `main` 顶部而不是某个视图内部：删完小说后详情区是空的，
        提示挂在详情里就看不见了。
      -->
      <p v-if="notice" class="notice">{{ notice }}</p>

      <div v-if="!openChapter && (!openId || !detail)" class="detail-empty">
        <p>从左边选一个条目或章节查看详情。</p>
        <p class="muted small">
          角色 / 场景 / 道具会显示提示词与已出图；章节会显示「分镜 | 角色站位 | 出片」。
        </p>
      </div>

      <!-- 条目详情：提示词 + 已出图 + 选版 + 迭代 + 算账确认，集中在一页 -->
      <div v-else-if="detail && !openChapter" class="detail-panel">
          <div class="drawer-head">
            <div>
              <b>{{ detail.asset_name }}</b>
              <span class="muted small"> · {{ detail.img_id }}</span>
            </div>
            <button class="ghost" @click="close">返回</button>
          </div>
          <p class="muted small path">
            <template v-for="(seg, i) in detailSegments" :key="i">
              <span :class="i < detailSegments.length - 1 ? 'seg-dir' : 'seg-file'">{{ seg }}</span
              ><span v-if="i < detailSegments.length - 1" class="sep">/</span>
            </template>
          </p>

          <div class="detail-grid">
            <!--
              左：提示词编辑。`prompt-col` 是「定高 + textarea 内滚」的挂载点：
              这一栏撑满面板高度，textarea 吃掉标题行与操作按钮之外的剩余高度（见样式里
              的说明）。`rows="14"` 保留，只作窄屏堆叠时的兜底高度。
            -->
            <section class="detail-col prompt-col">
              <div class="editor-head">
                <span>可复制提示词（Markdown）</span>
                <span class="actions-mini">
                  <button class="ghost" :disabled="saving" @click="copy(draft, '提示词')">复制</button>
                  <button
                    v-if="detail.generated_body"
                    class="ghost"
                    @click="showCompare = !showCompare"
                  >
                    {{ showCompare ? "收起对照" : "看模板对照" }}
                  </button>
                </span>
              </div>
              <textarea
                v-model="draft"
                class="editor"
                rows="14"
                spellcheck="false"
                aria-label="可复制提示词（Markdown）"
              ></textarea>

              <div v-if="showCompare && detail.generated_body" class="compare">
                <p class="muted small">模板最新版本（重跑生成时因你已编辑而未覆盖主文件）：</p>
                <pre>{{ detail.generated_body }}</pre>
                <button class="ghost" :disabled="saving" @click="regenerate">采用模板版本</button>
              </div>

              <div class="drawer-actions">
                <button :disabled="saving || draft === detail.body" @click="save">保存编辑</button>
              </div>
            </section>

            <!-- 右：设定图 Gallery + 算账确认，不跳第二个抽屉 -->
            <section class="detail-col">
              <div class="editor-head">
                <span>设定图 · 已出 {{ imagesOf(openId).length }} 版</span>
                <!--
                  两个出图入口，语义分开、位置相邻：
                  「文生图」只吃正文（不绑参考图），「图生图」以**当前选中那版**为参考。
                  图生图放在文生图右边——左到右是「从零出一张 → 拿这张改」的自然顺序。
                  缩略图不挂按钮：点图只负责选，选完再点这里，避免在版本条里点错一格。
                -->
                <span class="actions-mini">
                  <button
                    class="ghost small-btn"
                    :disabled="mediaBusy"
                    title="只用提示词正文出图，不绑定任何参考图"
                    @click="openMedia(openId)"
                  >
                    {{ imagesOf(openId).length ? "重新文生图" : "文生图" }}
                  </button>
                  <button
                    class="ghost small-btn refine-open"
                    :disabled="mediaBusy || !currentImage(openId)"
                    :title="
                      currentImage(openId)
                        ? `以当前选中的 v${currentImage(openId)!.version} 为参考图生图`
                        : '还没有设定图，先用文生图出一张'
                    "
                    @click="refineCurrent(openId)"
                  >
                    图生图
                  </button>
                </span>
              </div>

              <button
                v-if="currentImage(openId)"
                class="detail-hero"
                title="看大图与技术档案"
                @click="lightbox = currentImage(openId)"
              >
                <img
                  :src="mediaFileUrl(selectedNovel, currentImage(openId)!.path)"
                  :alt="`${detail.asset_name} 当前版`"
                />
                <span class="hero-tag">v{{ currentImage(openId)!.version }} · 当前版</span>
              </button>
              <p v-else class="muted small no-image">
                还没有设定图。先点「文生图」出一张，之后可在这里选版或图生图。
              </p>

              <div v-if="imagesOf(openId).length" class="versions">
                <p class="muted small">
                  点图设为当前版（只做选择）；选好后再点上方「图生图」以该版为参考重出
                </p>
                <div class="version-strip">
                  <div v-for="image in imagesOf(openId)" :key="image.id" class="version-cell">
                    <button
                      class="version-item"
                      :class="{ active: image.selected }"
                      :title="`v${image.version} · ${image.provider} · ${image.created_at}`"
                      @click="pickImage(image, selectedNovel)"
                    >
                      <img :src="mediaFileUrl(selectedNovel, image.path)" :alt="`v${image.version}`" />
                      <span class="version-tag">v{{ image.version }}</span>
                      <span v-if="image.selected" class="picked">✓</span>
                    </button>
                  </div>
                </div>
              </div>

            </section>
          </div>
      </div>


    <!--
      章节页：与条目详情同为主区面板（互斥显示）。章节没有两态状态机，但**正文可人工编辑**：
      分镜 / 角色站位走 `PUT /api/assets/novels/{novel}/document`（直接改主文件），
      视频提示词走 `PUT /api/assets/video-prompts/{id}`（结构校验 + 状态置 edited）。
      编辑入口只在左区——右栏「出片」的「编辑正文」已删除。

      **左区三页签 + 右区出片**：左区「分镜 / 角色站位 / 视频提示词」一次只显示一块、
      吃满左区宽度，各自内滚；右区「出片」（`VideoPromptPanel`）始终在、不被 tab 化。

      早先是左中右三块并排（分镜 / 站位 / 出片），实测宽度根本不够：1240px 时站位栏
      只剩 216px，Markdown 一行折成两三个字，读起来很难受。三块并排不是「同屏对照」，
      是「三块都看不清」。所以左区改成页签——同屏仍然同屏（右边出片一直在），
      但每次只有一块占满宽度，读 Markdown 才有意义。

      布局由 .chapter-grid（左 minmax(0, 1.35fr) : 右 minmax(320px, 1fr) 两列）负责，
      整页不滚、两区各自内滚（见 style 里 .chapter-* 的说明）。
    -->
    <div v-if="openChapter" class="detail-panel chapter-panel">
        <div class="drawer-head">
          <div class="chapter-title">
            <b>{{ openChapter.title }}</b>
            <span v-if="chapterDirty" class="badge dirty-badge">未保存</span>
            <span class="muted small">· {{ openChapter.docs.length }} 份文档</span>
          </div>
          <div class="chapter-head-actions">
            <button class="ghost" @click="requestCloseChapter">返回</button>
          </div>
        </div>
        <p class="muted small path">
          <span class="seg-dir">章节</span><span class="sep">/</span>
          <span class="seg-dir">{{ openChapter.title }}</span><span class="sep">/</span>
          <span class="seg-file">{{ openChapter.docs.map((d) => d.name).join(" · ") }}</span>
        </p>

        <div class="chapter-grid">
          <!-- 左区：三页签（分镜 / 角色站位 / 视频提示词），一次一块、占满左区宽度 -->
          <section class="chapter-col doc-col">
            <!--
              WAI-ARIA tabs：`role="tablist"` + 每个 `role="tab"` + `aria-selected`，
              面板 `role="tabpanel"` 用 `aria-labelledby` 指回页签。`tabindex` 做
              roving tabindex——只有选中项进 Tab 序列，左右箭头在组内换页签。
            -->
            <div class="chapter-tabs" role="tablist" aria-label="章节内容">
              <button
                v-for="tab in CHAPTER_TABS"
                :id="`ch-tab-${tab.key}`"
                :key="tab.key"
                class="tab"
                :class="{ active: chapterTab === tab.key }"
                role="tab"
                :aria-selected="chapterTab === tab.key"
                :aria-controls="`ch-pane-${tab.key}`"
                :tabindex="chapterTab === tab.key ? 0 : -1"
                @click="selectChapterTab(tab.key)"
                @keydown="onTabKeydown"
              >
                {{ tab.label }}
                <!--
                  未保存圆点：切页签不丢草稿，但用户需要知道「这一块有改动还没落盘」。
                  只给圆点不给数字——它是提醒，不是任务清单。
                -->
                <span
                  v-if="tabDirty(tab.key)"
                  class="dirty-dot"
                  :title="`${tab.label}有未保存的修改`"
                  aria-hidden="true"
                />
                <span v-if="tabDirty(tab.key)" class="sr-only">有未保存的修改</span>
              </button>
            </div>

            <div ref="paneScrollEl" class="pane-scroll" @scroll.passive="syncPaneScroll">
              <!--
                三个面板用 `v-show` 而不是 `v-if`：`v-if` 会销毁/重建 DOM，
                切回来滚动位置归零、`ChapterVideoPrompts` 还要重新拉一次接口。
                `v-show` 只切 `display`，每个面板各自保留自己的滚动位置与组件状态——
                这正是「tab 切换不丢滚动位置与状态」的落地方式。
              -->
              <!-- 分镜（可编辑） -->
              <div
                v-show="chapterTab === 'storyboard'"
                id="ch-pane-storyboard"
                class="pane pane-fill"
                role="tabpanel"
                aria-labelledby="ch-tab-storyboard"
              >
                <div class="editor-head">
                  <span>
                    分镜（Markdown）
                    <span v-if="isDocDirty('分镜.md')" class="dirty-hint">· 有未保存的修改</span>
                  </span>
                  <span class="actions-mini">
                    <button
                      class="ghost"
                      :disabled="!chapterDraft('分镜.md')"
                      @click="copy(chapterDraft('分镜.md'), '分镜')"
                    >
                      复制
                    </button>
                    <button
                      class="ghost"
                      :disabled="chapterSaving['分镜.md'] || !isDocDirty('分镜.md')"
                      @click="discardChapterDoc('分镜.md')"
                    >
                      撤销修改
                    </button>
                    <button
                      :disabled="chapterSaving['分镜.md'] || !isDocDirty('分镜.md') || chapterLoading"
                      @click="saveChapterDoc('分镜.md')"
                    >
                      {{ chapterSaving["分镜.md"] ? "保存中…" : "保存" }}
                    </button>
                  </span>
                </div>
                <!-- 保存失败：后端原因原样显示（路径越界 / 非 .md / 文件不存在），不吞 -->
                <p v-if="chapterSaveError['分镜.md']" class="block-line">
                  {{ chapterSaveError["分镜.md"] }}
                </p>
                <p v-if="chapterLoading" class="muted small">读取中…</p>
                <!--
                  没有这份文档时不给编辑框：后端不接受「新建章节文档」（凭空造一份分镜
                  会让归档层把它当成「已有内容」保护起来，之后重跑生成再也写不进去）。
                -->
                <div v-else-if="!chapterDraft('分镜.md')" class="empty-box">
                  <p><b>本章没有《分镜.md》</b></p>
                  <p class="muted small">回生成页重跑分镜，或等归档落盘后再来编辑。</p>
                </div>
                <textarea
                  v-else
                  class="editor pane-editor"
                  spellcheck="false"
                  aria-label="分镜（Markdown，可编辑）"
                  :value="chapterDraft('分镜.md')"
                  @input="setChapterDraft('分镜.md', ($event.target as HTMLTextAreaElement).value)"
                ></textarea>
              </div>

              <!-- 角色站位（可编辑） -->
              <div
                v-show="chapterTab === 'blocking'"
                id="ch-pane-blocking"
                class="pane pane-fill"
                role="tabpanel"
                aria-labelledby="ch-tab-blocking"
              >
                <div class="editor-head">
                  <span>
                    角色站位（Markdown）
                    <span v-if="isDocDirty('角色站位.md')" class="dirty-hint">· 有未保存的修改</span>
                  </span>
                  <span class="actions-mini">
                    <button
                      class="ghost"
                      :disabled="!chapterDraft('角色站位.md')"
                      @click="copy(chapterDraft('角色站位.md'), '角色站位')"
                    >
                      复制
                    </button>
                    <button
                      class="ghost"
                      :disabled="chapterSaving['角色站位.md'] || !isDocDirty('角色站位.md')"
                      @click="discardChapterDoc('角色站位.md')"
                    >
                      撤销修改
                    </button>
                    <button
                      :disabled="chapterSaving['角色站位.md'] || !isDocDirty('角色站位.md') || chapterLoading"
                      @click="saveChapterDoc('角色站位.md')"
                    >
                      {{ chapterSaving["角色站位.md"] ? "保存中…" : "保存" }}
                    </button>
                  </span>
                </div>
                <p v-if="chapterSaveError['角色站位.md']" class="block-line">
                  {{ chapterSaveError["角色站位.md"] }}
                </p>
                <p v-if="chapterLoading" class="muted small">读取中…</p>
                <div v-else-if="!chapterDraft('角色站位.md')" class="empty-box">
                  <p><b>本章没有《角色站位.md》</b></p>
                  <p class="muted small">回生成页重跑分镜，或等归档落盘后再来编辑。</p>
                </div>
                <textarea
                  v-else
                  class="editor pane-editor"
                  spellcheck="false"
                  aria-label="角色站位（Markdown，可编辑）"
                  :value="chapterDraft('角色站位.md')"
                  @input="
                    setChapterDraft('角色站位.md', ($event.target as HTMLTextAreaElement).value)
                  "
                ></textarea>
              </div>

              <!-- 视频提示词（S6）：条目表 + 可编辑全文 -->
              <div
                v-show="chapterTab === 'video'"
                id="ch-pane-video"
                class="pane pane-fill"
                role="tabpanel"
                aria-labelledby="ch-tab-video"
              >
                <ChapterVideoPrompts
                  ref="videoPromptsRef"
                  :novel="selectedNovel"
                  :chapter="openChapter.title"
                  :active="chapterTab === 'video'"
                  :refresh="videoPromptRefresh"
                  @notify="onProduceNotify"
                  @update:dirty="videoPromptDirty = $event"
                  @saved="onVideoPromptSaved"
                />
              </div>
            </div>
          </section>

          <!--
            右区：出片（S6 编译 → S7 逐条投产），始终在，不被 tab 化。
            `novel` + `chapter` 一起传：`MOTION-...` / `GROUP-...` 是章内编号，
            只传 entry_id 会串章（B-16）。编译/保存后递增 refresh，让左区视频
            提示词页签重新取数。
          -->
          <section class="chapter-col produce-col">
            <VideoPromptPanel
              :novel="selectedNovel"
              :chapter="openChapter.title"
              :has-storyboard="chapterHasStoryboard"
              :refresh="videoPromptRefresh"
              @notify="onProduceNotify"
              @saved="onVideoPromptSaved"
            />
          </section>
        </div>
    </div>
    </main>
  </section>


    <!-- 大图：看细节与 sidecar（层级须高于详情抽屉） -->
    <div v-if="lightbox" class="drawer-mask lightbox-mask" @click.self="lightbox = null">
      <aside class="drawer">
        <div class="drawer-head">
          <div>
            <b>{{ lightbox.asset_name }}</b>
            <span class="muted small"> · v{{ lightbox.version }}</span>
          </div>
          <button class="ghost" @click="lightbox = null">关闭</button>
        </div>
        <p class="muted small path">{{ lightbox.path }}</p>
        <img class="full" :src="mediaFileUrl(selectedNovel, lightbox.path)" :alt="lightbox.asset_name" />
        <dl class="facts">
          <dt>尺寸</dt>
          <dd>
            {{ lightbox.width ?? "?" }} × {{ lightbox.height ?? "?" }} · {{ lightbox.mime }} ·
            {{ Math.round(lightbox.bytes / 1024) }} KB
          </dd>
          <dt>厂商 / 模型</dt>
          <dd>{{ lightbox.provider }} · {{ lightbox.model }}</dd>
          <dt>画幅</dt>
          <dd>{{ lightbox.size }} · {{ lightbox.ratio }}</dd>
          <dt>seed</dt>
          <dd>{{ lightbox.seed ?? "未固定" }}</dd>
          <dt>sha256</dt>
          <dd class="mono small break">{{ lightbox.sha256 }}</dd>
        </dl>
        <div class="drawer-actions">
          <button class="ghost" @click="showSidecar(lightbox)">看技术档案</button>
          <button :disabled="lightbox.selected" @click="pickImage(lightbox, selectedNovel)">
            {{ lightbox.selected ? "当前版本" : "设为当前版本" }}
          </button>
        </div>
        <pre v-if="mediaSidecar" class="readonly">{{ JSON.stringify(mediaSidecar, null, 2) }}</pre>
      </aside>
    </div>


    <!--
      离开保护：切章 / 关页 / 切小说时若还有未保存修改，先问一句。
      切页签**不弹**——`v-show` 保住了草稿，切走再切回内容还在，弹框只会变成噪音。
      三个选项而不是两个：用户想离开但不想丢改动，最自然的诉求是「先帮我存了再走」。
    -->
    <div v-if="leavePrompt" class="drawer-mask confirm-mask" @click.self="leavePrompt = null">
      <aside class="confirm-card">
        <div class="confirm-head"><b>有未保存的修改</b></div>
        <p class="confirm-detail">
          {{ leavePrompt.docs.join(" · ") }}
        </p>
        <p class="confirm-note">离开前可以先保存，或丢弃这些修改。</p>
        <p v-for="(reason, name) in chapterSaveError" :key="name" class="err">
          《{{ name }}》保存失败：{{ reason }}
        </p>
        <!-- 视频提示词的失败原因在子组件里：弹框盖住了面板，不在这里带出来就看不见 -->
        <p v-if="videoPromptsRef?.saveError" class="err">
          《视频提示词.md》保存失败：{{ videoPromptsRef.saveError }}
        </p>
        <div class="confirm-actions">
          <button class="ghost" :disabled="chapterSaving['分镜.md'] || chapterSaving['角色站位.md']" @click="leavePrompt = null">
            留下继续编辑
          </button>
          <button
            class="ghost danger"
            :disabled="chapterSaving['分镜.md'] || chapterSaving['角色站位.md']"
            @click="leaveWithDiscard"
          >
            丢弃修改
          </button>
          <button
            :disabled="chapterSaving['分镜.md'] || chapterSaving['角色站位.md']"
            @click="leaveWithSave"
          >
            保存并离开
          </button>
        </div>
      </aside>
    </div>

    <!--
      删除确认：两级共用。删除不可逆，所以把「连带会删掉什么」摆出来，
      并明确说明是移入回收站而不是抹盘——用户才知道还有退路。
      整本小说另加一道：必须逐字输入小说名才能点确认。
    -->
    <div v-if="deleteTarget" class="drawer-mask confirm-mask" @click.self="cancelDelete">
      <aside class="confirm-card">
        <div class="confirm-head">
          <b>
            删除{{ deleteTarget.kind === "novel" ? "整本小说" : "资产条目" }} ·
            {{ deleteTarget.label }}
          </b>
        </div>
        <p class="confirm-detail">{{ deleteTarget.detail }}</p>
        <p class="confirm-note">
          删除后移入 <code>assets/_trash/</code>，不会立即从磁盘消失；需要时可手工挪回。
        </p>
        <!--
          整本小说删除要逐字输入小说名才能确认：它是全项目唯一「一次动作抹掉一整本书
          的全部资产、图片、视频」的入口，误触代价不可逆（虽进回收站，但找回来要手工
          挪目录 + 补清单索引）。条目级删除不加这道摩擦——单条删错了从回收站恢复很轻。
          比对的是**接口实际接受的那个串**（`deleteTarget.key` = 小说目录名），不是展示
          用的 `label`（那可能是 title）；提示里也用 `key`，否则用户永远输不对。
        -->
        <div v-if="deleteTarget.kind === 'novel'" class="confirm-gate">
          <label class="gate-label" for="delete-novel-confirm">
            请输入小说名 <code>{{ deleteTarget.key }}</code> 以确认删除：
          </label>
          <input
            id="delete-novel-confirm"
            v-model="deleteConfirmText"
            class="gate-input"
            type="text"
            autocomplete="off"
            spellcheck="false"
            :disabled="deleteBusy"
            :aria-invalid="deleteConfirmText.length > 0 && !deleteConfirmed"
            aria-describedby="delete-novel-hint"
            @keydown.enter.prevent
          />
          <!--
            标题用的是 `label`（可能是 title），输入要求的是 `key`（目录名）。
            两者不同时必须点明「按目录名输入」，否则用户照标题输永远对不上。
          -->
          <p v-if="deleteTarget.label !== deleteTarget.key" class="muted small gate-hint">
            上方显示的是书名「{{ deleteTarget.label }}」，要输入的是磁盘目录名，见上方
            <code>{{ deleteTarget.key }}</code>。
          </p>
          <p id="delete-novel-hint" class="muted small gate-hint">
            {{
              deleteConfirmed
                ? "名字一致，可以确认删除。"
                : "必须与小说目录名逐字一致（首尾空白会被忽略）。"
            }}
          </p>
        </div>
        <p v-if="error" class="err">{{ error }}</p>
        <div class="confirm-actions">
          <button class="ghost" :disabled="deleteBusy" @click="cancelDelete">取消</button>
          <button
            class="danger-solid"
            :disabled="deleteBusy || !deleteConfirmed"
            :title="
              deleteTarget.kind === 'novel' && !deleteConfirmed
                ? '请先输入完整的小说名'
                : ''
            "
            @click="confirmDelete"
          >
            {{ deleteBusy ? "删除中…" : "确认删除" }}
          </button>
        </div>
      </aside>
    </div>


    <!-- 图生图迭代：以已出图为参考，追加描述融合进正文后重出 -->
    <RefineDrawer
      :novel="selectedNovel"
      :source="refineSource"
      :addition="refineAddition"
      :draft="refineDraft"
      :loading="refineLoading"
      :applying="refineApplying"
      :error="mediaError"
      @close="closeRefine"
      @update:addition="refineAddition = $event"
      @build="buildRefineDraft"
      @apply="applyRefine"
    />

    <!--
      文生图 / 重新文生图 的确认弹窗（图生图走完 RefineDrawer 后也落到这里）。

      原先这块是详情右栏底部的内联区域：点完按钮屏幕上看不出变化，得往下滚才找得到
      「确认并生成」——花钱的动作不能藏在滚动条后面。现在与图生图一致走居中弹层，
      确认按钮钉在弹窗底部。
    -->
    <MediaConfirmDialog
      v-if="mediaPreview || mediaLoading"
      :novel="selectedNovel"
      :preview="mediaPreview"
      :loading="mediaLoading"
      :busy="mediaBusy"
      :error="mediaError"
      :step="mediaStep"
      :current="currentImage(openId)"
      :versions="imagesOf(openId)"
      @confirm="confirmMedia(selectedNovel)"
      @repreview="openMedia(openId, activeReferenceId)"
      @close="closeMedia"
    />
</template>

<style scoped>
/*
 * 资产库两栏：左树栏固定 300px，右详情吃掉剩余宽度。
 * 外层 .library 撑满主区高度，两栏各自滚动——整页不滚。
 */
/*
 * 必须显式 flex: 1 + width: 100%：它是 AppShell 主区（flex column）的子项，
 * 默认 flex: 0 1 auto 只会按内容宽（300px 的树栏）撑开，右栏被挤成 0 宽。
 */
/*
 * flex: 1 1 auto 撑满主区高度；height: 100% 在这里不生效
 * （父级是 flex column，百分比高度依赖父级有确定高度，实测塌成内容高 161px）。
 * 两栏各自 overflow-y: auto，整页不滚。
 */
.library {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  flex: 1 1 auto;
  width: 100%;
  min-height: 0;
  min-width: 0;
}

/* 左：树栏 */
.lib-tree {
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow-y: auto;
  padding: 12px;
  background: var(--bg-inset);
  border-right: 1px solid var(--border);
}
/*
 * 删除本小说钉底：`margin-top: auto` 把它推到树栏末尾，内容不够高时也贴底。
 * 上方一条分隔线，与可滚动的树内容隔开——危险动作自成一块，不与浏览动作混排。
 */
.tree-foot {
  margin-top: auto;
  padding-top: 12px;
  border-top: 1px solid var(--border);
}
.tree-foot button { width: 100%; }

/* 右：详情主区 */
.lib-detail {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
  overflow-y: auto;
}

.detail-empty {
  margin: auto;
  padding: 40px;
  text-align: center;
  color: var(--fg-muted);
  font-size: 13px;
}
.detail-empty p { margin: 0 0 6px; }

.detail-panel {
  display: flex;
  flex-direction: column;
  /*
   * 面板必须吃掉主区全部高度（与 `.chapter-panel` 同款），否则它按内容撑开、
   * 内部任何 `flex: 1` 都分配不到剩余高度——提示词 textarea 的「撑满」就无从谈起。
   * `min-height: 0` 让它在视口变矮时能被压缩，压缩后由面板自己滚动（兜底）。
   */
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 20px 24px;
}
/*
 * 头 / 面包屑 / 提示条保持自身高度：视口一矮，flex 会先压缩它们，
 * 把「返回」按钮和路径行挤成半高。剩余高度全部让给下面的内容。
 */
.detail-panel > .drawer-head,
.detail-panel > .path { flex: none; }
/* 提示条不参与内容高度的分配：它出现/消失时不该把下面的面板挤扁 */
.lib-detail > .notice { flex: none; margin: 0 0 10px; }

/*
 * 树栏顶栏三段：小说选择+刷新 / 搜索+展开折叠 / 仅看未完成。
 * 300px 宽放不下七个控件，所以每行的动作都并到该行右侧当图标——
 * 竖排一列按钮会吃掉半屏，横排七个又挤成一行认不出来。
 */
.bar {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 7px;
  margin-bottom: 10px;
}
.bar label { display: none; }
.bar-row {
  display: flex;
  align-items: center;
  gap: 6px;
}
/* 行内主控件吃掉剩余宽度，图标按钮固定尺寸不被压缩 */
.bar-row > select,
.bar-row > .search { flex: 1 1 auto; min-width: 0; width: auto; }

.icon-btn {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--fg-muted);
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s;
}
.icon-btn:hover:not(:disabled) { color: var(--fg); border-color: var(--accent); }
.icon-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.bar .check {
  align-self: flex-start;
  font-size: 12px;
}
select {
  padding: 7px 10px; font-size: 13px; border: 1px solid var(--border);
  border-radius: 8px; font-family: inherit; background: var(--bg);
}
.search {
  padding: 7px 11px; font-size: 13px; border: 1px solid var(--border); border-radius: 8px;
  font-family: inherit; background: var(--bg);
}
.search:focus { outline: none; border-color: var(--accent); }
.check { display: inline-flex; align-items: center; gap: 5px; font-weight: 400 !important; cursor: pointer; }
.small { font-size: 12px; }
.muted { color: var(--fg-muted); }
.empty { color: var(--fg-muted); font-size: 13px; line-height: 1.7; padding: 18px; background: var(--bg-subtle); border-radius: 10px; }
.err { color: var(--danger); font-size: 13px; }
.notice { color: var(--accent); background: var(--accent-soft); border-radius: 8px; padding: 8px 11px; font-size: 12px; }
.category { margin-top: 16px; }
.block-title { font-size: 15px; margin: 20px 0 8px; display: flex; align-items: baseline; gap: 8px; }
.fold {
  display: inline-flex; align-items: baseline; gap: 7px; background: none; color: inherit;
  border: none; padding: 0; font: inherit; font-size: 15px; font-weight: 700; cursor: pointer;
}
.fold:hover { color: var(--accent); }
.caret { display: inline-block; font-size: 11px; color: var(--fg-muted); transition: transform 0.12s ease; }
.caret.closed { transform: rotate(-90deg); }
.folder-icon { font-size: 14px; }
.count { font-size: 12px; color: var(--fg-muted); font-weight: 400; }
.entries { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.entry { margin: 0; }
.entry-btn {
  width: 100%; box-sizing: border-box; display: flex; align-items: center;
  justify-content: space-between; gap: 8px; padding: 7px 9px;
  background: var(--bg-subtle); color: inherit; border: 1px solid transparent;
  border-radius: 10px; text-align: left; font: inherit; cursor: pointer;
}
.entry-btn:hover { border-color: var(--accent); background: var(--bg-hover); }
/** 绿底 = 已完成（条目出过图 / 章节全出片），判据是事实，见文件顶部注释 */
.entry-btn.done { background: var(--success-soft); }
/* 树栏只有 300px，长条目名（「临江市南城·教学楼前（考场降临）」）必须截断，
   否则一个条目占三行、把整棵树撑得又长又乱 */
.entry-main {
  display: inline-flex;
  align-items: baseline;
  gap: 0;
  min-width: 0;
  overflow: hidden;
}
.entry-dir {
  font-size: 13px;
  font-weight: 600;
  color: var(--fg);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 0 1 auto;
}
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; color: var(--fg-muted); margin: 6px 0 0; }
.badge { font-size: 11px; border-radius: 999px; padding: 2px 8px; white-space: nowrap; }
.badge.draft { background: var(--tag-bg); color: var(--fg-secondary); }
.badge.edited { background: var(--warning-soft); color: var(--warning); }
.badge.done { background: var(--success-soft); color: var(--success); }
.entry-btn.doc { background: var(--bg-inset); }
/* 大图技术档案等只读块（章节正文已改为 textarea 编辑，不再用这条） */
.readonly {
  white-space: pre-wrap; font-size: 12.5px; line-height: 1.75; color: var(--fg-secondary);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  background: var(--bg-inset); border-radius: 10px; padding: 14px; margin: 0;
  max-height: 72vh; overflow: auto;
}
button {
  padding: 7px 15px; font-size: 13px; border: none; border-radius: 8px;
  background: var(--accent); color: var(--accent-contrast); cursor: pointer;
}
button:disabled { opacity: 0.45; cursor: default; }
button.ghost { background: var(--bg); color: var(--accent); border: 1px solid var(--accent-border); }
/*
 * 必须 `fixed` 而不是 `absolute`：资产库页高度随内容增长（`.wrap.library-mode`
 * 是 `height: auto`），而 `.library` / `.wrap` 都没有定位，`absolute` 的包含块
 * 就退化成初始包含块（文档顶部）。用户滚到下面的章节再点「分镜.md」时，
 * 抽屉渲染在文档顶部、标题栏已在视口之外，看起来像"详情被固定在上面"。
 * `fixed` 让它始终相对视口铺满，滚动位置不影响。
 */
.drawer-mask {
  position: fixed; inset: 0; background: var(--mask);
  display: flex; justify-content: flex-end; z-index: 20;
}
.drawer {
  width: min(680px, 92vw); height: 100%; overflow-y: auto; background: var(--bg);
  padding: 20px 22px; box-shadow: var(--drawer-shadow);
}
.drawer-head { display: flex; align-items: center; justify-content: space-between; }
.path { font-family: ui-monospace, monospace; margin: 4px 0 12px; }
.path .sep { color: var(--border-strong); margin: 0 1px; }
.path .seg-dir { color: var(--fg-secondary); }
.path .seg-file { color: var(--fg-muted); }
.editor-head {
  display: flex; align-items: center; justify-content: space-between;
  font-size: 13px; font-weight: 600; margin: 12px 0 6px;
}
.actions-mini { display: inline-flex; gap: 6px; font-weight: 400; }
.editor {
  width: 100%; box-sizing: border-box; padding: 12px; font-size: 12.5px;
  line-height: 1.7; border: 1px solid var(--border); border-radius: 10px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace; resize: vertical;
}
.compare { margin-top: 14px; background: var(--bg-inset); border-radius: 10px; padding: 12px; }
.compare pre {
  white-space: pre-wrap; font-size: 12px; line-height: 1.7; color: var(--fg-secondary);
  font-family: ui-monospace, monospace; margin: 6px 0 10px;
}
.drawer-actions { display: flex; gap: 10px; margin-top: 16px; }

/* ---- 条目详情：提示词 + 图片 + 迭代集中在一页 ---- */
.drawer-mask.detail-mask { z-index: 25; justify-content: center; align-items: center; }
.drawer-mask.lightbox-mask { z-index: 60; }
.drawer.detail-drawer {
  width: min(1180px, 95vw);
  height: min(92vh, 980px);
  box-sizing: border-box;
  border-radius: 14px;
}
.detail-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 24px;
  margin-top: 12px;
}
.detail-col { min-width: 0; overflow-y: auto; padding-right: 6px; }

/*
 * 详情在主区原地展示后，原来给「居中弹框」定的固定尺寸（min(1180px, 95vw) /
 * min(92vh, 980px)）全都不适用了——主区宽度由栅格决定，高度由视口决定。
 * 这两条覆盖必须放在 .drawer.detail-drawer 之后：同特异性下后者胜。
 */
.detail-panel .drawer-head {
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border);
}
/* 两栏详情在主区里可以更宽，左右各占一半 */
/*
 * 条目详情：提示词窄、设定图宽。
 * 设定图是这个页面的主体（用户是来看图、选版、迭代的），提示词是「需要时才读」的
 * 附属信息。1:1 平分会让图挤在半屏里，放大看图还得再点一次大图弹层——把宽度直接
 * 给图，省掉一次跳转。窄屏（< 900px）仍退回上下堆叠（见文件末尾的媒体查询）。
 */
.detail-panel .detail-grid {
  grid-template-columns: minmax(320px, 0.72fr) minmax(0, 1.28fr);
  gap: 20px;
  margin-top: 10px;
  /*
   * 条目详情不再整页滚：面板定高，栅格吃掉剩余高度，两栏各自内滚。
   *
   * 为什么改口径（原先是 `.lib-detail` 整页滚 + 左栏 `overflow-y: visible`）：
   * 提示词 textarea 要「撑满左栏边框内的空白」，就必须有确定高度可分——`flex: 1`
   * 在 `height: auto` 的父级里分配不到任何剩余高度，只会按 `rows` 塌回那个小方块。
   * 而一旦左栏定高、textarea 内部滚动，整页再滚就变成「整页滚 + textarea 内滚」
   * 两套滚动条打架：滚轮悬在 textarea 上滚的是正文、悬在外面滚的是页面，
   * 用户永远不知道自己滚到哪儿了。所以这里统一成「面板定高 + 栏内滚」，
   * 也顺带对上 AGENTS.md 的硬约束「整页不滚 + 滚动区 min-height: 0」。
   *
   * `flex: 1 1 auto` 让它撑满面板里标题/面包屑之下的全部高度。这里写
   * `min-height: 320px` 而不是 `0`：grid 项默认 `min-height: auto` 会被内容
   * （十几屏提示词）撑破、定高当场失效，必须给一个显式下限盖掉 auto；
   * 而 0 又会让视口极矮时两栏一起塌到看不见，320px 是「图还能看出三区域分栏、
   * 提示词还能读几行」的实测下限。视口再矮时由 `.detail-panel` 自己滚兜底。
   */
  flex: 1 1 auto;
  min-height: 320px;
  overflow: hidden;
  align-items: stretch;
  /*
   * 显式一行 `minmax(0, 1fr)`：只有一行时栅格也会把它拉到容器全高，但那是靠
   * `align-content: normal`（对 grid 等价于 stretch）的默认行为，写出来才不依赖
   * 浏览器对 auto 行拉伸的细节。`minmax(0, …)` 的 0 下限同时挡住内容撑破。
   */
  grid-template-rows: minmax(0, 1fr);
}
.detail-panel .detail-col { overflow-y: auto; }
/*
 * 提示词栏：标题行 / textarea / 操作按钮三段竖排，中间那段吃满剩余高度。
 * 左栏是用户「读提示词、改提示词」的地方，正文越长越该多给高度，固定 `rows=14`
 * 只会让长提示词在里面转圈、短提示词留一大块空白。
 */
.detail-panel .prompt-col {
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}
/*
 * 头与底部按钮 `flex: none`：它们必须保持自身高度，剩余高度全给 textarea。
 * 否则视口一矮，flex 会先压标题行和按钮，把「保存编辑」挤成半高。
 */
.detail-panel .prompt-col > .editor-head,
.detail-panel .prompt-col > .drawer-actions { flex: none; }
/*
 * 模板对照块要能滚：它插在 textarea 和按钮之间，展开时占掉一块高度。
 * 给它 `flex: 0 1 auto` + 内滚，展开时 textarea 让出高度但不塌到 0。
 */
.detail-panel .prompt-col > .compare {
  flex: 0 1 auto;
  min-height: 0;
  overflow-y: auto;
  max-height: 40%;
}
/*
 * textarea 撑满左栏：`flex: 1 1 auto` + `min-height` 吃掉标题行与按钮之间的
 * 全部剩余高度。
 *
 * `resize: none` 是刻意的：它现在是 flex 项，手动拖出来的 `height` 会被
 * flex-basis / `flex-grow` 重新分配覆盖，表现为「把手拖了没反应」——留一个拖不动
 * 的把手比没有更糟。高度已经由布局自动给到（视口越高给得越多），要读全文直接滚。
 * 窄屏堆叠时再退回 `resize: vertical`（那时没有剩余高度可分配，手动拖才有意义）。
 *
 * `max-height: none` 覆盖掉旧口径的 `max-height: 46vh`——那条是为「整页滚」定的
 * 上限，现在高度由栏高决定，再留 46vh 会在高视口下把 textarea 又截回小方块。
 */
.detail-panel .editor {
  flex: 1 1 auto;
  min-height: 120px;
  max-height: none;
  resize: none;
}
.small-btn { padding: 5px 10px; font-size: 12px; }
/*
 * 设定图大框：右栏整宽 + 尽量高，`object-fit: contain` 保证不裁切（设定图是要
 * 看版式与细节的，裁掉边缘等于看不到三区域分栏）。点击才进全屏大图。
 */
.detail-hero {
  display: block; width: 100%; padding: 0; margin: 8px 0 4px; position: relative;
  border: 1px solid var(--border); border-radius: 12px; overflow: hidden;
  background: var(--bg-inset); cursor: zoom-in;
}
.detail-hero img { display: block; width: 100%; height: clamp(320px, 56vh, 720px); object-fit: contain; }
.hero-tag {
  position: absolute; right: 8px; bottom: 8px; font-size: 11px; padding: 3px 7px;
  border-radius: 6px; background: var(--accent); color: var(--accent-contrast);
}
.no-image {
  padding: 26px 12px; text-align: center; border: 1px dashed var(--border);
  border-radius: 12px; margin: 8px 0;
}

/* ---- 出图：缩略图 / 版本条 / 确认抽屉 ---- */
.entry-row { display: flex; align-items: center; gap: 6px; }
.entry-row .entry-btn { flex: 1 1 auto; min-width: 0; }
/* ---- 行内高危动作：删除 ---- */
/*
 * 默认 opacity: 0（不可见但仍占位、仍可 Tab 聚焦），行 hover 或键盘聚焦时才浮现。
 * 高危操作不该常驻抢注意力：20 行 × 一个红块会让列表变成警告墙，用户找目标行
 * 的成本反而更高。灰色起步、hover 才转警示色——「不容易误触」比「一眼看见」更重要。
 */
.row-action {
  flex: none;
  display: inline-flex; align-items: center; justify-content: center;
  width: 24px; height: 24px; padding: 0;
  border: 1px solid transparent; border-radius: 6px;
  background: transparent; color: var(--fg-muted);
  opacity: 0; cursor: pointer;
  transition: opacity 0.12s, color 0.12s, background 0.12s, border-color 0.12s;
}
.entry-row:hover .row-action,
.row-action:focus-visible {
  opacity: 1;
}
/* 键盘用户 tab 到它时必须可见，否则等于隐形按钮 */
.row-action:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.row-action.del:hover {
  color: var(--danger);
  background: var(--danger-soft);
  border-color: var(--danger-border);
}
/* 触摸设备没有 hover：常驻显示，但仍保持灰色低对比，只在按下时才转警示色 */
@media (hover: none) {
  .row-action { opacity: 1; }
}
/* ---- 删除：两级确认框 ---- */
/* 视频提示词行没有缩略图，只放一个文字入口；尺寸对齐缩略图列，避免行高跳动 */
/*
 * 顶栏「删除本小说」：整本删除是单次动作，不能像行内图标那样藏起来（没有行可 hover），
 * 但也不该用红框常驻——那是页面上唯一的高危按钮，红框会一直吸走注意力。
 * 中性灰起步、hover 才转警示色：既找得到，又不喧宾夺主。
 */
button.ghost.danger { color: var(--fg-secondary); }
button.ghost.danger:hover:not(:disabled) {
  color: var(--danger); border-color: var(--danger-border); background: var(--danger-soft);
}
.trash-hint { opacity: 0.75; }

.confirm-mask { z-index: 95; justify-content: center; align-items: center; }
.confirm-card {
  width: min(460px, 92vw); box-sizing: border-box;
  background: var(--bg); border-radius: 14px; padding: 20px 22px;
  box-shadow: var(--drawer-shadow);
}
.confirm-head { font-size: 15px; margin-bottom: 10px; }
.confirm-detail {
  font-size: 12.5px; line-height: 1.7; color: var(--fg-secondary);
  background: var(--bg-inset); border-radius: 8px; padding: 10px 12px; margin: 0 0 10px;
}
.confirm-note { font-size: 12px; line-height: 1.65; color: var(--fg-muted); margin: 0 0 14px; }
.confirm-note code { font-size: 11.5px; }
.confirm-actions { display: flex; justify-content: flex-end; gap: 10px; }
/* ---- 整本小说删除：逐字输入小说名才能确认 ---- */
.confirm-gate { margin: 0 0 12px; }
.gate-label { display: block; font-size: 12.5px; line-height: 1.7; margin-bottom: 6px; }
.gate-label code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--bg-inset);
  color: var(--danger-soft-fg);
  word-break: break-all;
}
.gate-input {
  width: 100%;
  box-sizing: border-box;
  padding: 8px 11px;
  font-size: 13px;
  font-family: inherit;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg);
  color: var(--fg);
}
.gate-input:focus { outline: none; border-color: var(--accent); }
.gate-input[aria-invalid="true"] { border-color: var(--danger-border, var(--danger)); }
.gate-hint { margin: 6px 0 0; }
button.danger-solid {
  background: var(--danger, #d9534f); color: #fff;
}

/* ---- 章节页：左区三页签（分镜 / 角色站位 / 视频提示词）+ 右区出片 ----
 *
 * ## 为什么这一页必须显式撑满
 *
 * `.lib-detail` 是 flex column + `overflow-y: auto`，子面板默认 `flex: 0 1 auto`
 * 只按内容高撑开——章节页一旦按内容撑开，`<pre>` 里十几屏的分镜会把整页拉长，
 * 「整页不滚」这条硬约束当场破掉。所以面板 `flex: 1 1 auto` + `min-height: 0`
 * 吃掉剩余高度，两区各自内滚。
 *
 * ## 为什么左区是页签、不是三块并排
 *
 * 早先是左中右三块并排（分镜 / 站位 / 出片）。实测宽度根本不够：1240px 时站位栏
 * 只剩 216px，Markdown 一行折成两三个字；1101px 更是 137px。三块并排的结果不是
 * 「同屏对照」，是「三块都看不清」。所以左区改成页签——每次只有一块占满左区宽度，
 * 读 Markdown 才有意义；右区「出片」保持常驻，投产前仍能对着左边核镜号/时长。
 *
 * ## 列宽
 *
 * 左区 `minmax(0, 1.35fr)` 吃掉大部分剩余宽度（页签内容要读长行，越宽越好），
 * 右区 `minmax(320px, 1fr)` 给下限——播放器 + 确认区 + 时长输入都在右栏，
 * 再窄按钮就换行、时长输入被挤掉。
 */
.chapter-panel {
  flex: 1 1 auto;
  min-height: 0;
  overflow: hidden;
}
/*
 * 头 / 面包屑 / 提示条都 `flex: none`：它们必须保持自身高度，剩余高度全部让给
 * 下面的两列栅格。否则视口一矮，flex 会先压缩标题行，把「返回」按钮挤成半高。
 */
.chapter-panel > .drawer-head,
.chapter-panel > .path { flex: none; }
.chapter-title { display: flex; align-items: center; gap: 8px; }
.chapter-head-actions { display: flex; gap: 8px; }
.chapter-grid {
  flex: 1 1 auto;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(320px, 1fr);
  gap: 14px;
  margin-top: 10px;
  align-items: stretch;
  overflow: hidden;
}
/*
 * 两区各自滚动，不共用一条滚动条：左区正文往往十几屏，右区是条目列表，
 * 合成一条滚动条时右栏会跟着左栏一起滚走。
 * `min-width: 0` 不能省：等宽 `<pre>` 会把栅格列顶出去。
 */
.chapter-col {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}
/*
 * 左区：页签条（`flex: none`）+ 内容滚动区（吃满剩余高度）。
 * 滚动放在 `.pane-scroll` 这一层，三个面板共用同一个滚动容器——
 * 于是「切页签保留滚动位置」靠 `v-show` 保留各自的 DOM 即可，不必给每个面板
 * 各开一个滚动区（那样每块都要自己处理 min-height，容易漏）。
 */
.doc-col { min-height: 0; }
.chapter-tabs {
  flex: none;
  display: flex;
  gap: 4px;
  margin: 0 0 8px;
  border-bottom: 1px solid var(--border);
}
.chapter-tabs .tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: transparent;
  color: var(--fg-secondary);
  border-radius: 8px 8px 0 0;
  padding: 7px 14px;
  font-size: 13px;
  border: none;
  border-bottom: 2px solid transparent;
  cursor: pointer;
}
.chapter-tabs .tab:hover { color: var(--fg); background: var(--bg-hover); }
.chapter-tabs .tab.active {
  color: var(--accent);
  border-bottom-color: var(--accent);
  background: var(--accent-soft);
}
.chapter-tabs .tab:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: -2px;
}
/*
 * 左区唯一的滚动容器。`min-height: 0` 是硬约束：flex 子项默认 `min-height: auto`，
 * 会被十几屏正文撑破，「整页不滚 + 内滚」当场失效。
 */
.pane-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding-right: 4px;
}
/* 面板只当内容块：滚动归 `.pane-scroll`，这里不再开第二层滚动条 */
.pane { min-width: 0; }
/*
 * 可编辑页签（分镜 / 角色站位 / 视频提示词）：**面板定高、textarea 内滚**。
 *
 * 这是 `docs/frontend.md`「提示词编辑器撑满」的同一套口径，但落点不同：章节页的
 * 滚动容器是 `.pane-scroll`（三个页签共用，负责「切页签保留位置」），而编辑器还要
 * 在面板内部再分配高度。两者不能同时是滚动容器——所以编辑面板改成
 * `flex: 1` + `min-height: 0` + `overflow: hidden`，把高度让给 textarea，
 * 滚动交给 textarea 自己；`.pane-scroll` 对这类面板只剩「外框」作用。
 *
 * `height: 100%` 而不是靠内容撑：`.pane-scroll` 是 `overflow: auto` 的块，
 * 子项默认按内容高排，textarea 的 `flex: 1` 就分不到任何剩余高度、塌回默认行数。
 */
.pane-fill {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}
/*
 * 编辑器撑满：`flex: 1 1 auto` 吃掉标题行与提示条之外的剩余高度。
 * `resize: none` 是刻意的——它已是 flex 项，手动拖出来的 `height` 会被 flex
 * 重新分配覆盖，表现为「把手拖了没反应」，留一个拖不动的把手比没有更糟。
 */
.pane-editor {
  flex: 1 1 auto;
  min-height: 160px;
  max-height: none;
  resize: none;
  margin: 0;
}
.pane-fill > .editor-head,
.pane-fill > .block-line,
.pane-fill > .empty-box,
.pane-fill > .muted { flex: none; }
/* 页签上的未保存圆点：只给圆点不给数字——它是提醒，不是任务清单 */
.dirty-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--warning);
  display: inline-block;
}
.dirty-badge { background: var(--warning-soft); color: var(--warning); }
.dirty-hint { color: var(--warning); font-weight: 400; font-size: 12px; }
/*
 * 屏幕阅读器专用文本：视觉上不占位，但会被读屏念出来。
 * 页签上的未保存状态只有一个小圆点，纯视觉标记对读屏用户等于不存在。
 */
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}
/* 出片栏自己是一个 flex 列（列表内滚 + 确认区钉底），这里只给高度 */
.produce-col {
  border-left: 1px solid var(--border);
  padding-left: 12px;
  min-height: 0;
}
/*
 * 断点：左区页签在**任何宽度**都成立，不需要靠断点切换——这正是本次改动的目的。
 * 剩下的断点只处理「左右两栏还放不放得下」，也就是右区（播放器 + 确认区 + 时长
 * 输入）压到 320px 下限、左区正文仍读得动为止。
 *
 * **不能沿用 1100px**：那是外壳收二级栏的断点，而外壳收栏之后主区反而**变宽**
 * （300px 树栏让出来了）。实测（主区 = 视口 − 56 图标条 − [300 树栏] − 40 内边距
 * − 14 gap，左 1.35fr : 右 1fr）：1101px 时左 371 / 右 320，1100px 反而变成
 * 左 569 / 421——在 1100px 处堆叠，等于在「刚变宽」的那一刻把并排拆掉。
 *
 * 真正撑不住的是 820px 以下：左区掉到 390px 以下，等宽 Markdown 开始频繁折行。
 * 所以这里用 820px，与外壳的 1100px 是两个独立断点，约束对象不同。
 * 低于 820px 两栏改成上下堆叠、各自定高内滚，整页仍不滚。
 */
@media (max-width: 820px) {
  .chapter-grid {
    grid-template-columns: minmax(0, 1fr);
    /* 上下两块各占一半高度，两块都能内滚，整页不滚 */
    grid-template-rows: minmax(0, 1fr) minmax(0, 1fr);
  }
  .produce-col {
    border-left: none;
    border-top: 1px solid var(--border);
    padding-left: 0;
    padding-top: 10px;
  }
}

.block-box {
  background: var(--danger-soft); border-radius: 10px; padding: 11px 13px; margin: 10px 0;
  font-size: 12.5px; color: var(--danger-soft-fg);
}
.block-box ul { margin: 6px 0 0; padding-left: 18px; }
.warn-line { color: var(--warning); background: var(--warning-soft); border-radius: 8px; padding: 8px 11px; font-size: 12px; margin: 8px 0; }
.cache-box { background: var(--accent-soft); border-radius: 8px; padding: 9px 12px; font-size: 12.5px; margin: 8px 0; }
.facts { display: grid; grid-template-columns: 92px 1fr; gap: 6px 10px; font-size: 12.5px; margin: 14px 0; }
.facts dt { color: var(--fg-muted); }
.facts dd { margin: 0; word-break: break-word; }
.facts .on { color: var(--danger-soft-fg); font-weight: 600; }
.facts .off { color: var(--success); }
.versions { margin-top: 16px; }
.version-strip { display: flex; gap: 8px; overflow-x: auto; padding-bottom: 4px; }
.version-cell { flex: none; display: flex; flex-direction: column; gap: 4px; align-items: center; }
/*
 * 「图生图」与左边「文生图」并排，两者都是"花钱出图"，但一个从零出、一个拿现成的改。
 * 用 accent 描边把图生图标出来，不是让它更显眼，而是让两个按钮不像同一个动作的两次点击。
 */
.small-btn.refine-open { border-color: var(--accent-border); color: var(--accent); }
.version-item {
  flex: none; width: 112px; height: 112px; padding: 0; border-radius: 9px; overflow: hidden;
  border: 2px solid transparent; background: var(--bg-inset); position: relative; cursor: pointer;
}
.version-item img { width: 100%; height: 100%; object-fit: cover; display: block; }
.version-item.active {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}
.version-item:hover { border-color: var(--accent); }
.version-tag {
  position: absolute; left: 3px; bottom: 3px; font-size: 10px; padding: 1px 4px;
  border-radius: 4px; background: rgba(0, 0, 0, 0.55); color: #fff;
}
.picked {
  position: absolute; right: 3px; top: 3px; width: 17px; height: 17px; line-height: 17px;
  text-align: center; border-radius: 50%; font-size: 11px; font-weight: 700;
  background: var(--accent); color: var(--accent-contrast);
}
/*
 * 窄屏（< 900px）：两栏上下堆叠。
 *
 * 堆叠后「撑满」这件事就失去意义了——没有并排的栏高可分配，`flex: 1` 的
 * textarea 会塌成 0 高。所以这里把定高布局整体退回「按内容排、面板整页滚」：
 * 栅格 `flex: none` 不再抢高度，textarea 回到固定高度（`rows` + `min-height`
 * 兜底），两个块依次往下排，由 `.detail-panel` 自己滚。
 * 断点沿用 900px（不是任务书里写的 980px）——这条媒体查询本来就在这，改断点
 * 会连带影响设定图大框的堆叠时机，不在本次改动范围内。
 */
@media (max-width: 900px) {
  .detail-grid { grid-template-columns: 1fr; }
  .detail-panel .detail-grid {
    flex: none;
    min-height: 0;
    overflow: visible;
  }
  .detail-panel .prompt-col { overflow: visible; }
  .detail-panel .editor {
    flex: none;
    height: 46vh;
    min-height: 240px;
    resize: vertical;
  }
  .detail-panel .prompt-col > .compare { max-height: none; overflow: visible; }
}
img.full {
  width: 100%; border-radius: 10px; background: var(--bg-inset); display: block; margin: 8px 0 4px;
}
.mono.small.break { word-break: break-all; font-size: 11px; }
</style>
