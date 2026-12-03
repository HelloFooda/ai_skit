<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import {
  approveAssetPrompt,
  deleteAssetNovel,
  deleteAssetPrompt,
  getAssetDocument,
  getAssetPrompt,
  listAssetChapters,
  listAssetNovels,
  listAssetPrompts,
  listAssetTrash,
  mediaFileUrl,
  purgeAllAssetTrash,
  purgeAssetTrash,
  restoreAssetTrash,
  regenerateAssetPrompt,
  saveAssetPrompt,
  type AssetDeleteResult,
  type ChapterEntry,
  type TrashItem,
  type MediaImageRecord,
  type NovelAssetSummary,
  type PromptDetail,
  type PromptEntry,
} from "./api";
import { useAssetMedia } from "./useAssetMedia";
import RefineDrawer from "./RefineDrawer.vue";
import VideoPromptPanel from "./VideoPromptPanel.vue";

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
const onlyUnapproved = ref(false);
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
/** 最近一次删除的回告：留在页面上供用户照路径去磁盘找回 */
const lastDeleted = ref<AssetDeleteResult | null>(null);
const trashCount = ref(0);
/** 回收站面板：列表 + 打开状态。之前只在顶栏写了个「N 项」小字，用户根本找不到 */
const showTrash = ref(false);
const trashItems = ref<TrashItem[]>([]);
const trashBusy = ref(false);
/** 彻底删除的二次确认：这是全项目唯一「按下去就永久消失」的操作 */
const purgeTarget = ref<{ kind: "one" | "all"; name: string; label: string; files: number } | null>(
  null,
);
const trashEntryTitle = computed(() =>
  trashCount.value
    ? `打开回收站（assets/_trash/），里面有 ${trashCount.value} 项`
    : "打开回收站（assets/_trash/），当前为空",
);

// 章节弹框：分镜 + 站位并排只读，出片入口也在这里（不再挂在列表行上）
const openChapter = ref<ChapterEntry | null>(null);
/** 章节目录名 → 文档名 → 正文。按需加载，只读 */
const chapterDocs = ref<Record<string, Record<string, string>>>({});
const chapterLoading = ref(false);
const chapterTab = ref<"storyboard" | "blocking">("storyboard");

// 视频提示词 + 投产面板：按章打开（S6 正文 → S7 出片）
const videoChapter = ref("");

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
  startRefine,
  buildRefineDraft,
  applyRefine,
  closeRefine,
  pickImage,
  showSidecar,
  closeMedia,
} = useAssetMedia((message) => {
  notice.value = message;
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
 * 状态不再用徽章文字展示（右侧小字已按用户要求去掉），改由行底色暗示：
 * `.entry-btn.approved` 是绿底，draft/edited 是默认底。这样列表干净，
 * 「哪条定稿了」仍一眼可辨，而「仅看未定稿」筛选照旧按 entry.status 工作。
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
   * 章节行：一个章节目录 = 一行，点开是一个弹框同时看分镜与站位。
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

  const list = onlyUnapproved.value
    ? entries.value.filter((e) => e.status !== "approved")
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

  // 章节：**一个章节目录一行**（分镜 + 站位合并进同一个弹框），按标题与文档名搜索
  if (!onlyUnapproved.value) {
    for (const chapter of chapters.value) {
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

const totalShown = computed(() =>
  tree.value.reduce((sum, node) => sum + node.rows.length, 0),
);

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

watch(selectedNovel, loadPrompts);

// 组件是 v-else 懒挂载：点 tab 那一次父组件的 ref 调用发生在挂载前会落空，
// 所以组件自己挂载时必须拉一次列表，否则首次进入资产库永远是空的。
onMounted(async () => {
  await loadNovels(props.preferNovel);
  await refreshTrash();
});

async function open(id: string) {
  openId.value = id;
  detail.value = null;
  draft.value = "";
  showCompare.value = false;
  notice.value = "";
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
 * 打开章节弹框：一次把该章所有文档拉齐，默认停在分镜页。
 *
 * 分镜是 S6 的输入、站位是分镜的走位标尺，两者必须对照着看才有意义
 * （站位写了「画面左侧｜朝右」，分镜的运镜/轴线才读得通）。分成两个弹框
 * 就逼着用户来回切、还会丢滚动位置，所以合到一个框里左右并排。
 */
async function openChapterDrawer(chapter: ChapterEntry) {
  if (!selectedNovel.value) return;
  openId.value = "";
  detail.value = null;
  openChapter.value = chapter;
  chapterTab.value = chapter.docs.some((d) => d.name === "分镜.md")
    ? "storyboard"
    : "blocking";
  chapterLoading.value = true;
  error.value = "";
  const title = chapter.title;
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
    chapterDocs.value = { ...chapterDocs.value, [title]: Object.fromEntries(bodies) };
  } finally {
    chapterLoading.value = false;
  }
}

/** 当前章节某份文档的正文；没加载到返回空串 */
function chapterBody(name: string): string {
  const title = openChapter.value?.title ?? "";
  return chapterDocs.value[title]?.[name] ?? "";
}

/** 章节弹框里是否有可出片的分镜（出片按钮按这个禁用） */
const chapterHasStoryboard = computed(() =>
  Boolean(openChapter.value?.docs.some((d) => d.name === "分镜.md")),
);

function close() {
  openId.value = "";
  detail.value = null;
  openChapter.value = null;
  lightbox.value = null;
  closeMedia();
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
  notice.value = "";
  try {
    detail.value = await saveAssetPrompt(openId.value, draft.value);
    await refreshList();
    notice.value = "已保存为「已编辑」，重跑生成不会再覆盖这条";
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    saving.value = false;
  }
}

async function approve() {
  if (!openId.value) return;
  saving.value = true;
  try {
    await approveAssetPrompt(openId.value);
    await refreshList();
    notice.value = "已定稿，后续生成不会改动这条";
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
    notice.value = "已采用模板版本，状态回到「模板生成」";
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    saving.value = false;
  }
}

// ---------------------------------------------------------------- 删除

/** 打开条目删除确认：一个条目 = 一份资产事实 + 提示词 + 已出图 */
function askDeletePrompt(entry: PromptEntry) {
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

async function confirmDelete() {
  const target = deleteTarget.value;
  if (!target || deleteBusy.value) return;
  deleteBusy.value = true;
  error.value = "";
  try {
    const result =
      target.kind === "prompt"
        ? await deleteAssetPrompt(target.key)
        : await deleteAssetNovel(target.key);
    lastDeleted.value = result;
    deleteTarget.value = null;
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
    await refreshTrash();
    notice.value =
      target.kind === "prompt"
        ? `已删除「${target.label}」，可从 ${result.trash_path} 找回`
        : `已删除小说「${target.label}」，可从 ${result.trash_path} 找回`;
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    deleteBusy.value = false;
  }
}

/**
 * 刷新回收站。
 *
 * 之前只在顶栏写「回收站 N 项」小字，用户反馈「根本没看到回收站」——一个数字
 * 不是入口。现在同时存列表，顶栏那个数字是**按钮**，点开是能看内容、能恢复的面板。
 */
async function refreshTrash() {
  try {
    trashItems.value = await listAssetTrash();
    trashCount.value = trashItems.value.length;
  } catch {
    trashItems.value = [];
    trashCount.value = 0; // 回收站读不到不该阻断主流程
  }
}

/** `20261203-192800` → `2026-12-03 19:28`，回收站里看时间戳比看紧凑串直观 */
function formatTrashTime(raw: string): string {
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})/.exec(raw);
  return m ? `${m[1]}-${m[2]}-${m[3]} ${m[4]}:${m[5]}` : raw;
}

async function openTrash() {
  showTrash.value = true;
  await refreshTrash();
}

/** 从回收站恢复一项：挪回目录 + 补回清单索引，然后刷新两侧 */
/** 打开「彻底删除」确认：单项 */
function askPurgeOne(item: TrashItem) {
  purgeTarget.value = {
    kind: "one",
    name: item.name,
    label: item.label,
    files: item.files,
  };
}

/** 打开「清空回收站」确认：列出总项数与总文件数，让人看清代价 */
function askPurgeAll() {
  purgeTarget.value = {
    kind: "all",
    name: "",
    label: "回收站全部内容",
    files: trashItems.value.reduce((n, i) => n + i.files, 0),
  };
}

/**
 * 执行彻底删除。
 *
 * 这是**唯一真正抹盘**的操作，删了就没了——所以走独立确认框，且文案必须写明
 * 「不可恢复」，不能用和普通删除一样的措辞（普通删除只是移到回收站，能找回）。
 */
async function confirmPurge() {
  const target = purgeTarget.value;
  if (!target || trashBusy.value) return;
  trashBusy.value = true;
  error.value = "";
  try {
    const result =
      target.kind === "one"
        ? await purgeAssetTrash(target.name)
        : await purgeAllAssetTrash();
    purgeTarget.value = null;
    await refreshTrash();
    notice.value =
      target.kind === "one"
        ? `已彻底删除「${target.label}」，${result.files} 个文件永久消失`
        : `已清空回收站：${result.purged} 项 / ${result.files} 个文件永久消失`;
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    trashBusy.value = false;
  }
}

async function restoreOne(item: TrashItem) {
  if (trashBusy.value) return;
  trashBusy.value = true;
  error.value = "";
  try {
    const result = await restoreAssetTrash(item.name);
    await refreshTrash();
    // 恢复的是当前小说：直接把条目列表也刷出来，不用用户再点一次
    if (result.novel === selectedNovel.value) {
      await refreshList();
    } else {
      await loadNovels(selectedNovel.value);
    }
    emit("novels-changed");
    notice.value = `已恢复「${item.label}」${
      result.entries ? `，补回 ${result.entries} 条索引` : ""
    }`;
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    trashBusy.value = false;
  }
}

async function copy(text: string, key: string) {
  try {
    await navigator.clipboard.writeText(text);
    notice.value = `已复制 ${key}`;
    setTimeout(() => {
      if (notice.value.startsWith("已复制")) notice.value = "";
    }, 1200);
  } catch {
    notice.value = "复制失败，请手动选中文本";
  }
}

defineExpose({ loadNovels });
</script>

<template>
  <section class="library">
    <div class="bar">
      <label for="novel-select">小说</label>
      <select id="novel-select" v-model="selectedNovel" :disabled="loading">
        <option v-for="n in novels" :key="n.name" :value="n.name">{{ n.title }}</option>
      </select>
      <input
        v-model="keyword"
        class="search"
        type="search"
        placeholder="搜索角色 / 场景 / 道具 / 章节…"
        aria-label="搜索资产"
      />
      <button class="ghost" :disabled="loading || !novels.length" @click="loadNovels(selectedNovel)">
        刷新
      </button>
      <button class="ghost" :disabled="!tree.length" @click="expandAll">全部展开</button>
      <button class="ghost" :disabled="!tree.length" @click="collapseAll">全部折叠</button>
      <label class="check">
        <input type="checkbox" v-model="onlyUnapproved" />
        仅看未定稿
      </label>
      <span v-if="selectedSummary" class="muted small">
        {{ selectedSummary.draft }} 模板 / {{ selectedSummary.edited }} 已编辑 /
        {{ selectedSummary.approved }} 已定稿<template v-if="selectedSummary.chapters">
          / {{ selectedSummary.chapters }} 章</template>
      </span>
      <!-- 整本小说删除：连带媒体与任务记录，代价写在确认框里 -->
      <button
        v-if="selectedSummary"
        class="ghost danger"
        :disabled="loading"
        :title="`删除小说「${selectedSummary.title}」及其全部资产、图片、视频`"
        @click="askDeleteNovel"
      >
        删除本小说
      </button>
      <!--
        回收站入口：必须**常驻可点**。之前只在有内容时显示一行灰字「回收站 N 项」，
        用户既不知道能点、空的时候又完全看不到这个功能——等于没有回收站。
      -->
      <button
        class="ghost trash-entry"
        :class="{ active: showTrash }"
        :title="trashEntryTitle"
        @click="openTrash"
      >
        回收站<template v-if="trashCount"> {{ trashCount }}</template>
      </button>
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
              :class="item.entry.status"
              :title="`打开 ${item.entry.path}`"
              @click="open(item.entry.id)"
            >
              <span class="entry-main">
                <span class="entry-dir">{{ item.dir }}/</span>
                <span class="entry-file">{{ item.file }}</span>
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
            <!-- 缩略图：点进条目详情，提示词 / 全部版本 / 迭代入口都在同一页 -->
            <button
              v-if="currentImage(item.entry.id)"
              class="thumb"
              :title="`打开 ${item.dir} 详情（含提示词与已出图）`"
              @click="open(item.entry.id)"
            >
              <img
                :src="mediaFileUrl(selectedNovel, currentImage(item.entry.id)!.path)"
                :alt="`${item.dir} 设定图`"
                loading="lazy"
              />
              <span class="thumb-badge">v{{ currentImage(item.entry.id)!.version }}</span>
            </button>
          </div>
          <!--
            章节行：一个章节目录一行。点开是居中弹框，分镜与站位并排对照，
            「出片」也放进框头——章节的入口只留一个，不再在列表行上散落按钮。
          -->
          <div v-else class="entry-row">
            <button
              class="entry-btn doc"
              :title="`打开 ${item.dir}：分镜 + 角色站位`"
              @click="item.chapter && openChapterDrawer(item.chapter)"
            >
              <span class="entry-main">
                <span class="entry-dir">{{ item.dir }}/</span>
                <span class="entry-file">{{ item.file }}</span>
              </span>
            </button>
          </div>
        </li>
      </ul>
    </section>

    <p v-if="tree.length" class="muted small tree-total">
      共 {{ totalShown }} 份文档 · 路径：<code>assets/{{ selectedNovel }}/&lt;分类&gt;/&lt;条目名&gt;/</code>
    </p>

    <!-- 条目详情：提示词 + 已出图 + 选版 + 迭代 + 算账确认，集中在一页 -->
    <div v-if="openId && detail" class="drawer-mask detail-mask" @click.self="close">
      <aside class="drawer detail-drawer">
        <div class="drawer-head">
          <div>
            <b>{{ detail.asset_name }}</b>
            <span class="muted small"> · {{ detail.img_id }}</span>
          </div>
          <button class="ghost" @click="close">关闭</button>
        </div>
        <p class="muted small path">
          <template v-for="(seg, i) in detailSegments" :key="i">
            <span :class="i < detailSegments.length - 1 ? 'seg-dir' : 'seg-file'">{{ seg }}</span
            ><span v-if="i < detailSegments.length - 1" class="sep">/</span>
          </template>
        </p>
        <p v-if="notice" class="notice">{{ notice }}</p>

        <div class="detail-grid">
          <!-- 左：提示词编辑 / 定稿 -->
          <section class="detail-col">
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
            <textarea v-model="draft" class="editor" rows="14" spellcheck="false"></textarea>

            <div v-if="showCompare && detail.generated_body" class="compare">
              <p class="muted small">模板最新版本（重跑生成时因你已编辑而未覆盖主文件）：</p>
              <pre>{{ detail.generated_body }}</pre>
              <button class="ghost" :disabled="saving" @click="regenerate">采用模板版本</button>
            </div>

            <div class="drawer-actions">
              <button :disabled="saving || draft === detail.body" @click="save">保存编辑</button>
              <button :disabled="saving || detail.status !== 'edited'" @click="approve">
                定稿
              </button>
            </div>
          </section>

          <!-- 右：设定图 Gallery + 算账确认，不跳第二个抽屉 -->
          <section class="detail-col">
            <div class="editor-head">
              <span>设定图 · 已出 {{ imagesOf(openId).length }} 版</span>
              <button class="ghost small-btn" :disabled="mediaBusy" @click="openMedia(openId)">
                {{ imagesOf(openId).length ? "再出图" : "出图" }}
              </button>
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
            <p v-else class="muted small no-image">还没有设定图。出图后可在这里选版或迭代。</p>

            <div v-if="imagesOf(openId).length" class="versions">
              <p class="muted small">点图设为当前版；点「迭代」以该版为参考图生图</p>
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
                  <button class="refine-btn" @click="startRefine(image)">迭代</button>
                </div>
              </div>
            </div>

            <!-- 算账结果内联：确认码绑定当前指纹；改正文或换参考图都会失效 -->
            <div
              v-if="mediaPreview ? mediaPreview.prompt_id === openId : mediaLoading"
              class="inline-preview"
            >
              <p class="editor-head">本次出图（确认才扣费）</p>
              <p v-if="mediaLoading" class="muted small">正在算账…</p>
              <p v-if="mediaError" class="err">{{ mediaError }}</p>
              <p v-if="mediaStep" class="notice">{{ mediaStep }}</p>
              <div v-if="mediaPreview?.blocking.length" class="block-box">
                <b>现在不能提交：</b>
                <ul>
                  <li v-for="(reason, i) in mediaPreview.blocking" :key="i">{{ reason }}</li>
                </ul>
              </div>
              <p v-for="(warn, i) in mediaPreview?.warnings" :key="`w${i}`" class="warn-line">
                ⚠ {{ warn }}
              </p>
              <div v-if="mediaPreview?.cached" class="cache-box">
                同参数已有成品（v{{ mediaPreview.cached.version }}），确认后不会重复扣费。
              </div>
              <p v-if="mediaPreview?.reference_image" class="cache-box">
                参考图：v{{ mediaPreview.reference_image.label?.split(':v')[1] || "已选" }} ·
                以图生图方式重出
              </p>
              <p v-if="mediaPreview?.prompt_stale" class="warn-line">
                ⚠ 提示词在上次出图后改过，当前图不代表最新提示词。
              </p>
              <dl v-if="mediaPreview" class="facts">
                <dt>厂商 / 模型</dt>
                <dd>{{ mediaPreview.provider }} · {{ mediaPreview.model || "（默认）" }}</dd>
                <dt>画幅</dt>
                <dd>{{ mediaPreview.size }} · {{ mediaPreview.ratio }} · 1 张</dd>
                <dt>提示词</dt>
                <dd>{{ mediaPreview.prompt_chars }} 字</dd>
                <dt>预估成本</dt>
                <dd>
                  <template v-if="mediaPreview.cost_estimate !== null">
                    {{ mediaPreview.cost_estimate }}
                  </template>
                  <template v-else>未配置（MEDIA_COST_PER_IMAGE）</template>
                </dd>
                <dt>今日额度</dt>
                <dd>
                  <template v-if="mediaPreview.quota.quota">
                    已提交 {{ mediaPreview.quota.submitted }} / {{ mediaPreview.quota.quota }}
                  </template>
                  <template v-else>不限（已提交 {{ mediaPreview.quota.submitted }} 次）</template>
                </dd>
              </dl>
              <div v-if="mediaPreview" class="confirm-box">
                <p class="muted small">确认码绑定当前指纹；改了提示词或参数就失效。</p>
                <code class="confirm-code">{{ mediaPreview.confirmation }}</code>
              </div>
              <div v-if="mediaPreview" class="drawer-actions">
                <button
                  :disabled="mediaBusy || !!mediaPreview.blocking.length"
                  @click="confirmMedia(selectedNovel)"
                >
                  {{ mediaBusy ? "生成中…" : mediaPreview.cached ? "确认（复用已有）" : "确认并生成" }}
                </button>
                <button class="ghost" :disabled="mediaBusy" @click="openMedia(openId)">
                  重新预览
                </button>
              </div>
            </div>
          </section>
        </div>
      </aside>
    </div>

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
      回收站面板：把 assets/_trash/ 里的东西摊开给人看。
      删除走回收站而不是抹盘，但如果用户看不到这个目录，「能恢复」就是空话。
    -->
    <div v-if="showTrash" class="drawer-mask detail-mask trash-mask" @click.self="showTrash = false">
      <aside class="drawer detail-drawer trash-drawer">
        <div class="drawer-head">
          <b>回收站</b>
          <span class="muted small">· {{ trashItems.length }} 项 · assets/_trash/</span>
          <span class="head-spacer"></span>
          <!-- 清空：全项目唯一一个「一按下去很多东西永久消失」的入口，必须二次确认 -->
          <button
            v-if="trashItems.length"
            class="ghost danger-ghost"
            :disabled="trashBusy"
            @click="askPurgeAll"
          >
            清空回收站
          </button>
          <button class="ghost" @click="showTrash = false">关闭</button>
        </div>
        <p class="muted small trash-tip">
          删除的资产与小说都移到了这里，没有从磁盘消失。点「恢复」可原样放回——
          连同清单索引一起补回，恢复后立刻出现在资产库里。
        </p>
        <p v-if="error" class="err">{{ error }}</p>
        <p v-if="notice" class="notice">{{ notice }}</p>

        <p v-if="!trashItems.length" class="empty">回收站是空的。</p>
        <ul v-else class="trash-list">
          <li v-for="item in trashItems" :key="item.name" class="trash-item">
            <div class="trash-main">
              <span class="trash-label">
                <span class="trash-kind" :class="item.kind">
                  {{ item.kind === "novel" ? "整本小说" : item.kind === "prompt" ? "资产" : "未知" }}
                </span>
                {{ item.label }}
              </span>
              <span class="trash-meta">
                删除于 {{ formatTrashTime(item.deleted_at) }} · {{ item.files }} 个文件
              </span>
              <code class="trash-path">{{ item.path }}</code>
            </div>
            <div class="trash-actions">
              <button
                class="ghost"
                :disabled="trashBusy"
                :title="
                  item.restorable
                    ? `把「${item.label}」放回原位并补回清单索引`
                    : '这一项没有索引快照，只能手工从磁盘挪回'
                "
                @click="restoreOne(item)"
              >
                恢复
              </button>
              <button
                class="ghost danger-ghost"
                :disabled="trashBusy"
                :title="`彻底删除「${item.label}」，${item.files} 个文件永久消失，不可恢复`"
                @click="askPurgeOne(item)"
              >
                彻底删除
              </button>
            </div>
          </li>
        </ul>
      </aside>
    </div>

    <!--
      彻底删除确认：与普通删除分开。普通删除只是移到回收站（能找回），
      这个是**真删盘**——措辞必须不同，否则用户会以为还能恢复。
    -->
    <div v-if="purgeTarget" class="drawer-mask confirm-mask purge-mask" @click.self="purgeTarget = null">
      <aside class="confirm-card purge-card">
        <div class="confirm-head purge-head">
          <span class="purge-icon" aria-hidden="true">⚠</span>
          {{ purgeTarget.kind === "all" ? "清空回收站" : "彻底删除" }}
        </div>
        <p class="confirm-detail">
          {{ purgeTarget.label }} · {{ purgeTarget.files }} 个文件
        </p>
        <p class="purge-warn">
          这些文件会<strong>从磁盘永久删除，无法恢复</strong>，也不会再出现在资产库里。
          只是不想要了、但可能后悔的话，请改用「恢复」或直接关闭。
        </p>
        <p v-if="error" class="err">{{ error }}</p>
        <div class="confirm-actions">
          <button class="ghost" :disabled="trashBusy" @click="purgeTarget = null">取消</button>
          <button class="danger-solid" :disabled="trashBusy" @click="confirmPurge">
            {{ trashBusy ? "删除中…" : "确认永久删除" }}
          </button>
        </div>
      </aside>
    </div>

    <!--
      删除确认：两级共用。删除不可逆，所以把「连带会删掉什么」摆出来，
      并明确说明是移入回收站而不是抹盘——用户才知道还有退路。
    -->
    <div v-if="deleteTarget" class="drawer-mask confirm-mask" @click.self="deleteTarget = null">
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
        <p v-if="error" class="err">{{ error }}</p>
        <div class="confirm-actions">
          <button class="ghost" :disabled="deleteBusy" @click="deleteTarget = null">取消</button>
          <button class="danger-solid" :disabled="deleteBusy" @click="confirmDelete">
            {{ deleteBusy ? "删除中…" : "确认删除" }}
          </button>
        </div>
      </aside>
    </div>

    <!--
      章节详情：与角色详情同款居中大框（.detail-drawer），但章节没有三态、不可编辑，
      所以左栏放分镜、右栏放角色站位，对照着读。出片入口在框头，不散在列表行上。
    -->
    <div v-if="openChapter" class="drawer-mask detail-mask" @click.self="close">
      <aside class="drawer detail-drawer chapter-drawer">
        <div class="drawer-head">
          <div class="chapter-title">
            <b>{{ openChapter.title }}</b>
            <span class="badge doc-badge">只读</span>
            <span class="muted small">· {{ openChapter.docs.length }} 份文档</span>
          </div>
          <div class="chapter-head-actions">
            <!-- 出片入口：从本章分镜编译视频提示词并投产（S6 → S7） -->
            <button
              class="ghost"
              :disabled="!chapterHasStoryboard"
              :title="
                chapterHasStoryboard
                  ? `从 ${openChapter.title} 分镜编译视频提示词并投产`
                  : '本章没有分镜，无法出片'
              "
              @click="videoChapter = openChapter!.title"
            >
              出片
            </button>
            <button class="ghost" @click="close">关闭</button>
          </div>
        </div>
        <p class="muted small path">
          <span class="seg-dir">章节</span><span class="sep">/</span>
          <span class="seg-dir">{{ openChapter.title }}</span><span class="sep">/</span>
          <span class="seg-file">{{ openChapter.docs.map((d) => d.name).join(" · ") }}</span>
        </p>
        <p v-if="notice" class="notice">{{ notice }}</p>

        <!-- 窄屏（< 980px）下两栏并排会挤成竖条，改用页签；宽屏始终并排对照 -->
        <div class="chapter-tabs">
          <button
            class="tab"
            :class="{ active: chapterTab === 'storyboard' }"
            @click="chapterTab = 'storyboard'"
          >
            分镜
          </button>
          <button
            class="tab"
            :class="{ active: chapterTab === 'blocking' }"
            @click="chapterTab = 'blocking'"
          >
            角色站位
          </button>
        </div>

        <div class="detail-grid chapter-grid" :data-tab="chapterTab">
          <section class="detail-col chapter-col">
            <div class="editor-head">
              <span>分镜（Markdown）</span>
              <span class="actions-mini">
                <button
                  class="ghost"
                  :disabled="!chapterBody('分镜.md')"
                  @click="copy(chapterBody('分镜.md'), '分镜')"
                >
                  复制
                </button>
              </span>
            </div>
            <pre v-if="!chapterLoading" class="readonly chapter-doc">{{
              chapterBody("分镜.md") || "本章没有《分镜.md》。"
            }}</pre>
            <p v-else class="muted small">读取中…</p>
          </section>

          <section class="detail-col chapter-col">
            <div class="editor-head">
              <span>角色站位（Markdown）</span>
              <span class="actions-mini">
                <button
                  class="ghost"
                  :disabled="!chapterBody('角色站位.md')"
                  @click="copy(chapterBody('角色站位.md'), '角色站位')"
                >
                  复制
                </button>
              </span>
            </div>
            <pre v-if="!chapterLoading" class="readonly chapter-doc">{{
              chapterBody("角色站位.md") || "本章没有《角色站位.md》。"
            }}</pre>
            <p v-else class="muted small">读取中…</p>
          </section>
        </div>
      </aside>
    </div>

    <!-- 视频提示词 + 投产：按章打开，逐条 MOTION/GROUP 预览→确认→出片 -->
    <VideoPromptPanel
      v-if="videoChapter"
      :novel="selectedNovel"
      :chapter="videoChapter"
      @close="videoChapter = ''"
      @notify="notice = $event"
    />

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
  </section>
</template>

<style scoped>
.library { margin-top: 18px; }
.bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 14px; }
.bar label { font-size: 13px; font-weight: 600; }
select {
  padding: 7px 10px; font-size: 13px; border: 1px solid var(--border);
  border-radius: 8px; font-family: inherit; background: var(--bg);
}
.search {
  padding: 7px 11px; font-size: 13px; border: 1px solid var(--border); border-radius: 8px;
  font-family: inherit; background: var(--bg); min-width: 220px; flex: 1 1 220px; max-width: 340px;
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
  justify-content: space-between; gap: 12px; padding: 9px 12px;
  background: var(--bg-subtle); color: inherit; border: 1px solid transparent;
  border-radius: 10px; text-align: left; font: inherit; cursor: pointer;
}
.entry-btn:hover { border-color: var(--accent); background: var(--bg-hover); }
.entry-btn.approved { background: var(--success-soft); }
.entry-main { display: inline-flex; align-items: baseline; gap: 0; min-width: 0; }
.entry-dir { font-size: 13.5px; font-weight: 600; color: var(--fg); }
.entry-file {
  font-size: 12px; color: var(--fg-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.tree-total { margin: 16px 0 0; }
.tree-total code { background: var(--bg-inset); border-radius: 4px; padding: 1px 5px; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; color: var(--fg-muted); margin: 6px 0 0; }
.badge { font-size: 11px; border-radius: 999px; padding: 2px 8px; white-space: nowrap; }
.badge.draft { background: var(--tag-bg); color: var(--fg-secondary); }
.badge.edited { background: var(--warning-soft); color: var(--warning); }
.badge.approved { background: var(--success-soft); color: var(--success); }
.badge.doc-badge { background: var(--bg-inset); color: var(--fg-secondary); }
.entry-btn.doc { background: var(--bg-inset); }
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
.small-btn { padding: 5px 10px; font-size: 12px; }
.detail-hero {
  display: block; width: 100%; padding: 0; margin: 8px 0 4px; position: relative;
  border: 1px solid var(--border); border-radius: 12px; overflow: hidden;
  background: var(--bg-inset); cursor: zoom-in;
}
.detail-hero img { display: block; width: 100%; max-height: 34vh; object-fit: contain; }
.hero-tag {
  position: absolute; right: 8px; bottom: 8px; font-size: 11px; padding: 3px 7px;
  border-radius: 6px; background: var(--accent); color: var(--accent-contrast);
}
.no-image {
  padding: 26px 12px; text-align: center; border: 1px dashed var(--border);
  border-radius: 12px; margin: 8px 0;
}
.inline-preview {
  margin-top: 16px; padding: 12px 14px; border: 1px solid var(--border);
  border-radius: 12px; background: var(--bg-subtle);
}
.inline-preview .editor-head:first-child { margin-top: 0; }
.inline-preview .drawer-actions { margin-top: 12px; }

/* ---- 出图：缩略图 / 版本条 / 确认抽屉 ---- */
.entry-row { display: flex; align-items: center; gap: 6px; }
.entry-row .entry-btn { flex: 1 1 auto; min-width: 0; }
.thumb {
  flex: none; width: 46px; height: 46px; padding: 0; border-radius: 8px;
  border: 1px solid var(--border); background: var(--bg); overflow: hidden; position: relative;
  cursor: pointer;
}
.thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.thumb:hover { border-color: var(--accent); }
.thumb-badge {
  position: absolute; right: 1px; bottom: 1px; font-size: 9px; line-height: 1;
  padding: 2px 3px; border-radius: 4px; background: var(--accent); color: var(--accent-contrast);
}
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
/* ---- 回收站 ---- */
/*
 * 入口常驻：即使回收站为空也显示。只在有内容时出现的入口，用户永远学不会
 * 这个功能存在——他就是这么反馈「根本没看到回收站」的。
 */
button.ghost.trash-entry.active { border-color: var(--accent); color: var(--accent); }

.trash-mask { z-index: 30; }
.trash-drawer { width: min(880px, 94vw); height: min(80vh, 760px); display: flex; flex-direction: column; }
.trash-drawer .drawer-head { flex: none; }
.trash-tip {
  flex: none; margin: 0 0 10px; line-height: 1.6;
  background: var(--bg-inset); border-radius: 8px; padding: 9px 11px;
}
.trash-list { flex: 1 1 auto; overflow-y: auto; list-style: none; margin: 0; padding: 0; }
.trash-item {
  display: flex; align-items: center; gap: 12px;
  padding: 11px 2px; border-bottom: 1px solid var(--border);
}
.trash-item:last-child { border-bottom: none; }
.trash-main { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.trash-label { display: flex; align-items: center; gap: 8px; font-size: 13px; }
.trash-kind {
  flex: none; font-size: 11px; border-radius: 999px; padding: 1px 7px;
  background: var(--tag-bg); color: var(--fg-secondary);
}
.trash-kind.novel { background: var(--accent-soft); color: var(--accent); }
.trash-meta { font-size: 11.5px; color: var(--fg-muted); }
/* 面板头把按钮推到右侧 */
.trash-drawer .head-spacer { flex: 1 1 auto; }
.trash-actions { flex: none; display: flex; gap: 6px; }
/*
 * 「彻底删除」用红字但不要实心红块：它比「恢复」危险，但不该在列表里
 * 一直喊。红色文字 + hover 才转红底，既能区分又不喧宾夺主。
 */
button.ghost.danger-ghost { color: var(--danger); }
button.ghost.danger-ghost:hover:not(:disabled) {
  border-color: var(--danger-border); background: var(--danger-soft);
}

/* 彻底删除确认：视觉上要比普通删除更「重」——用户必须意识到这一步不可逆 */
.purge-mask { z-index: 100; }
.purge-card { width: min(440px, 92vw); border: 1px solid var(--danger-border); }
.purge-head { display: flex; align-items: center; gap: 8px; color: var(--danger); }
.purge-icon { font-size: 16px; }
.purge-warn {
  font-size: 12.5px; line-height: 1.7; margin: 0 0 14px;
  background: var(--danger-soft); color: var(--danger-soft-fg);
  border-radius: 8px; padding: 10px 12px;
}
.purge-warn strong { font-weight: 600; }

/* 磁盘路径用等宽字：用户要照着它去 Finder 里找，字符必须可分辨 */
.trash-path {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px; color: var(--fg-muted);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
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
button.danger-solid {
  background: var(--danger, #d9534f); color: #fff;
}

/* ---- 章节详情弹框：与角色详情同款居中大框，分镜 / 站位左右对照 ---- */
.chapter-drawer { width: min(1240px, 96vw); }
.chapter-title { display: flex; align-items: center; gap: 8px; }
.chapter-head-actions { display: flex; gap: 8px; }
/*
 * 两栏各自滚动，不共用一条滚动条：分镜往往十几屏，站位只有几屏，
 * 合成一条滚动条时右栏会跟着左栏一起滚走，对照就没意义了。
 */
.chapter-grid { margin-top: 10px; align-items: start; }
.chapter-col { display: flex; flex-direction: column; min-height: 0; }
.chapter-col .chapter-doc {
  flex: 1 1 auto;
  min-height: 0;
  max-height: none;
  overflow: auto;
  margin: 0;
}
/* 弹框高度固定，两栏各自撑满，超出部分各自滚 */
.chapter-drawer { display: flex; flex-direction: column; }
.chapter-drawer .chapter-grid { flex: 1 1 auto; min-height: 0; }
.chapter-drawer .chapter-col { max-height: 100%; }
/* 窄屏：两栏并排会挤成竖条，退化成页签；宽屏页签不出现 */
.chapter-tabs { display: none; }
@media (max-width: 980px) {
  .chapter-tabs {
    display: flex; gap: 6px; margin: 12px 0 0;
    border-bottom: 1px solid var(--border);
  }
  .chapter-tabs .tab {
    background: transparent; color: var(--fg-secondary);
    border-radius: 8px 8px 0 0; padding: 7px 14px; font-size: 13px;
    border-bottom: 2px solid transparent;
  }
  .chapter-tabs .tab.active {
    color: var(--accent); border-bottom-color: var(--accent);
    background: var(--accent-soft);
  }
  .chapter-grid { grid-template-columns: minmax(0, 1fr); }
  .chapter-grid[data-tab="storyboard"] .chapter-col:nth-child(2),
  .chapter-grid[data-tab="blocking"] .chapter-col:nth-child(1) {
    display: none;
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
.confirm-box { background: var(--bg-subtle); border-radius: 10px; padding: 11px 13px; }
.confirm-box p { margin: 0 0 7px; }
.confirm-code {
  display: block; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12.5px; background: var(--bg); border: 1px solid var(--border); border-radius: 7px;
  padding: 7px 9px; word-break: break-all; user-select: all;
}
.versions { margin-top: 16px; }
.version-strip { display: flex; gap: 8px; overflow-x: auto; padding-bottom: 4px; }
.version-cell { flex: none; display: flex; flex-direction: column; gap: 4px; align-items: center; }
.refine-btn { padding: 2px 8px; font-size: 11px; line-height: 1.4; }
.version-item {
  flex: none; width: 82px; height: 82px; padding: 0; border-radius: 9px; overflow: hidden;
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
@media (max-width: 900px) {
  .detail-grid { grid-template-columns: 1fr; }
}
img.full {
  width: 100%; border-radius: 10px; background: var(--bg-inset); display: block; margin: 8px 0 4px;
}
.mono.small.break { word-break: break-all; font-size: 11px; }
</style>
