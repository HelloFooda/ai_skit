<script setup lang="ts">
/**
 * 章节页左区「视频提示词」页签（S6 产物，**可编辑**）。
 *
 * ## 为什么单独成组件
 *
 * 章节页左区是三个可切换页签：分镜 / 角色站位 / 视频提示词。前两个是「读一份归档
 * Markdown」，把 `chapterDocs` 里的正文贴进 `<textarea>` 就行；视频提示词要单独走
 * `GET /api/assets/video-prompts/{id}`（正文只在提示词索引里，不在章节文档的通用
 * 读接口里），保存也要走专用接口做结构校验。取数与落盘都不同，所以单独成组件。
 *
 * ## 这一页只放正文（2026-12-05）
 *
 * **条目表搬到右栏「出片」的开头**：那一栏本来就要逐条投产，条目、时长、分镜号、
 * 分组、任务状态都在那儿；左区再摆一份同样的表，等于同一屏两张表，还得左右对照。
 * 现在左区三个页签口径完全一致——只有一份可编辑的 Markdown 正文，表在右栏。
 *
 * ## 编辑统一在左区
 *
 * 右栏不提供编辑，也不显示正文。保存走 `PUT /api/assets/video-prompts/{id}`：
 * 后端 `validate_video_body` 做结构校验，失败回 400 + 原因，**必须原样显示**
 * （不能吞成「保存失败」四个字）；成功后状态置 `edited`、`items` 重解析，并让该条
 * 的出片确认码失效。
 *
 * ## 自己不滚，由父级滚
 *
 * 父级的 `.pane-scroll` 是唯一滚动容器（三个页签共用同一套滚动/位置记忆），本组件
 * 只当内容块。但**正文 textarea 例外**：它是 flex 项、内部滚动（`docs/frontend.md`
 * 的「提示词编辑器撑满」口径）。为此父级给本面板的是「定高 + flex 列」而不是
 * 「按内容撑开」，见父级 `.pane-fill`。
 *
 * ## 未保存保护
 *
 * 草稿只在本组件里（`draft`），切页签用 `v-show` 保 DOM，所以切走再切回不丢。
 * 「有未保存修改」通过 `update:dirty` 上报父级，父级在页签上显示圆点、在切章/关页
 * 时弹确认框，并可通过 `save()` / `discard()` 两个暴露方法代用户落定。
 *
 * ## 数据来源（不造新接口）
 *
 * `GET /api/assets/novels/{novel}/video-prompts` 拿章节级索引（含 `items[]`），
 * `GET /api/assets/video-prompts/{id}` 拿全文。
 *
 * ## 定位带 novel + chapter
 *
 * `MOTION-EP001-001` / `GROUP-EP001-01` 是章内编号，跨章跨书都会重号（B-16），
 * 所以按 `chapter` 精确匹配索引条目，绝不按 id 前缀猜。
 */
import { computed, ref, watch } from "vue";
import {
  getVideoPrompt,
  listVideoPrompts,
  saveVideoPrompt,
  type VideoPromptDetail,
  type VideoPromptEntry,
} from "./api";

const props = defineProps<{
  novel: string;
  chapter: string;
  /**
   * 本页签是否正被显示。为 `false` 时不发请求。
   *
   * 父级用 `v-show` 挂三个页签（保住各自的滚动位置与状态），所以本组件在进章节时
   * 就已经挂载。若挂载即取数，用户只读分镜也会白拉两次接口——而右侧「出片」栏
   * 本来就要拉同一份索引，重复请求没有意义。首次激活时才取。
   */
  active?: boolean;
  /**
   * 父级递增即重新取数。
   *
   * 来源有两处：右栏编译落盘后（`VideoPromptPanel` 的 `saved` 事件）、以及本页签
   * 自己保存成功后由父级统一递增——两边都要刷新，用同一个计数避免两套机制。
   */
  refresh?: number;
}>();
const emit = defineEmits<{
  notify: [message: string];
  /** 有未保存修改时 `true`；父级据此在页签上打圆点、切章/关页时拦一道 */
  "update:dirty": [value: boolean];
  /** 保存成功：父级要刷新右栏（正文改了会让该条出片确认码失效） */
  saved: [];
}>();

const entry = ref<VideoPromptEntry | null>(null);
const detail = ref<VideoPromptDetail | null>(null);
const loading = ref(false);
const error = ref("");
/** 保存失败的原因：与 `error` 分开，避免「读失败」与「存失败」互相覆盖 */
const saveError = ref("");
const saving = ref(false);
/** 正文草稿。**唯一事实源是磁盘上的文件**，这里只是未保存的编辑缓冲 */
const draft = ref("");
/** 上次成功保存/读到的正文：`draft !== baseline` 即「有未保存修改」 */
const baseline = ref("");

const dirty = computed(() => draft.value !== baseline.value);
watch(dirty, (value) => emit("update:dirty", value), { immediate: true });

/** 已经取过数据没有：`active` 首次为真时才取，之后切页签不再重复请求 */
const loaded = ref(false);
/**
 * 「这次 refresh 是我自己保存引起的」——父级计数即将变成的值。
 *
 * 保存成功后父级会 `+1` 让两边刷新，本组件也会收到。若照常 `load()`，会把刚保存的
 * 正文再读一遍覆盖草稿——而用户往往在点完保存后立刻继续打字，那一瞬的输入会被
 * 无声冲掉。自己保存过的那次刷新直接跳过：草稿与磁盘此刻已经一致。
 */
const selfRefreshAt = ref(-1);

async function load() {
  if (!props.novel || !props.chapter) return;
  loading.value = true;
  error.value = "";
  saveError.value = "";
  try {
    const listing = await listVideoPrompts(props.novel);
    const found = listing.find((row) => row.chapter === props.chapter) ?? null;
    entry.value = found;
    detail.value = found ? await getVideoPrompt(found.id) : null;
    // 取到的正文同时是草稿与基线：走到这里说明本地没有要保留的编辑
    // （有未保存修改时 watch 会提前 return，不调 load）。
    draft.value = detail.value?.body ?? "";
    baseline.value = draft.value;
    // 成功才记「取过了」：失败时留 false，切走再切回会重试一次（失败态下这正是用户想要的）
    loaded.value = true;
  } catch (e: unknown) {
    entry.value = null;
    detail.value = null;
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
}

/**
 * 取数时机：换章一律重新取（上一章的数据不能留着）；同一章内只在首次激活时取，
 * 之后切走再切回不重复请求（`v-show` 保住了组件状态，正文还在）。
 * `refresh` 由外部递增（右栏编译落盘 / 本页签保存成功），此时无论激活与否都要重取——
 * 那份文档刚被改过，留着旧的会让人对着过期正文核镜号。
 */
watch(
  () => [props.novel, props.chapter, props.refresh ?? 0, props.active ?? false] as const,
  ([, , refresh, active], prev) => {
    const changedChapter = !prev || prev[0] !== props.novel || prev[1] !== props.chapter;
    const refreshed = prev && prev[2] !== refresh;
    if (changedChapter) {
      loaded.value = false;
      entry.value = null;
      detail.value = null;
      draft.value = "";
      baseline.value = "";
    }
    // 自己保存触发的那一次刷新：草稿与磁盘已一致，不必再读一遍（见 selfRefreshAt）
    if (refreshed && refresh === selfRefreshAt.value) return;
    if (!refreshed && (loaded.value || !active)) return;
    /*
     * 外部刷新时本页签**还有未保存修改**：不能直接重取——`load()` 会用磁盘正文
     * 覆盖草稿，用户手上刚改的内容无声消失。保留草稿，只提示一句，让用户自己
     * 决定是保存（覆盖外部改动）还是撤销（接受外部改动）。
     */
    if (refreshed && dirty.value && !changedChapter) {
      emit("notify", "右栏刚改过《视频提示词.md》；本页签有未保存修改，未自动覆盖");
      return;
    }
    void load();
  },
  { immediate: true },
);

/**
 * 保存正文：走 `saveVideoPrompt`（结构校验在后端）。
 *
 * 失败必须显示后端原因——`validate_video_body` 会指出缺哪个 `## MOTION-...`、
 * 缺 `### 可复制提示词`，这直接告诉用户该补什么。吞成「保存失败」等于让用户
 * 自己猜，而这份文档的格式要求并不显然。
 */
async function save(): Promise<boolean> {
  // 先判「有没有要存的」：没有修改就算成功。放到 entry 判空之后的话，
  // 本章没有视频提示词文档时会被当成「保存失败」，把离开保护卡死。
  if (!dirty.value) return true;
  if (!entry.value || saving.value) return false;
  saving.value = true;
  saveError.value = "";
  try {
    const saved = await saveVideoPrompt(entry.value.id, draft.value);
    detail.value = saved;
    // 后端会重解析 `items[]` 并置 edited：本地索引跟着换，条目表不用等下一次拉取
    entry.value = {
      ...entry.value,
      status: saved.status,
      body_hash: saved.body_hash,
      items: saved.items,
      updated_at: saved.updated_at,
    };
    draft.value = saved.body;
    baseline.value = saved.body;
    // 父级收到 saved 后会把它 +1，本组件随即收到同一次刷新——记下来，别自己覆盖自己
    selfRefreshAt.value = (props.refresh ?? 0) + 1;
    emit("saved");
    emit("notify", "已保存《视频提示词.md》（状态 → 已编辑）；改正文会让该条的出片确认码失效");
    return true;
  } catch (e: unknown) {
    saveError.value = e instanceof Error ? e.message : String(e);
    return false;
  } finally {
    saving.value = false;
  }
}

/** 放弃未保存修改：退回上次成功保存/读到的正文 */
function discard() {
  draft.value = baseline.value;
  saveError.value = "";
}

/** 复制正文（用草稿而不是磁盘版本：用户想复制的是眼前这一份） */
async function copyBody() {
  const body = draft.value;
  if (!body) return;
  try {
    await navigator.clipboard.writeText(body);
    emit("notify", "已复制《视频提示词.md》");
  } catch {
    emit("notify", "复制失败，请手动选中文本");
  }
}

/**
 * 暴露给父级：离开保护弹框要能代用户保存/丢弃，也要能拿到失败原因。
 *
 * `saveError` 必须一起暴露：弹框盖住面板时，面板里的错误提示看不见，
 * 用户会以为「保存并离开」按了没反应。
 */
defineExpose({ save, discard, dirty, saveError });
</script>

<template>
  <section class="video-prompts" aria-label="视频提示词">
    <div class="vp-head">
      <span class="vp-title">视频提示词（Markdown · 可编辑）</span>
      <span class="actions-mini">
        <button class="ghost" :disabled="!draft" @click="copyBody">复制</button>
        <button class="ghost" :disabled="saving || !dirty" @click="discard">撤销修改</button>
        <button :disabled="saving || !dirty || !entry" @click="save">
          {{ saving ? "保存中…" : "保存" }}
        </button>
      </span>
    </div>

    <p v-if="loading" class="muted small pad">读取中…</p>
    <p v-else-if="error" class="block-line">{{ error }}</p>
    <!-- 保存失败：后端原因原样显示，不吞 -->
    <p v-if="saveError" class="block-line">{{ saveError }}</p>
    <p v-if="dirty && !saveError" class="dirty-line">有未保存的修改——点右上「保存」落盘，或「撤销修改」还原。</p>

    <!-- 本章还没跑过 S6：编译入口在右侧出片栏，这里只说清去哪做 -->
    <div v-if="!loading && !entry" class="empty-box">
      <p><b>本章还没有《视频提示词.md》</b></p>
      <p class="muted small">
        S6 的输入是定稿分镜。去右侧「出片」栏点「编译本章视频提示词」，编译完这里会显示
        可编辑全文；条目表与逐条投产在右栏「出片」里。
      </p>
    </div>

    <!--
      正文编辑器：撑满本面板剩余高度、内部滚动（与分镜/站位、图片提示词同一个
      textarea 口径）。`resize: none` 是刻意的——它是 flex 项，手动拖的高度会被
      flex 重新分配覆盖。
    -->
    <div v-else class="vp-editor-wrap">
      <textarea
        v-model="draft"
        class="vp-editor"
        spellcheck="false"
        aria-label="视频提示词正文（Markdown，可编辑）"
      ></textarea>
    </div>
  </section>
</template>

<style scoped>
/*
 * 本组件是左区页签的内容块，**自己吃满高度**：条目表在上（按内容高、可滚动由
 * 父级 `.pane-scroll` 负责的那部分不在这里），正文 textarea 在下、吃掉剩余高度
 * 并内部滚动——这是 `docs/frontend.md`「提示词编辑器撑满」的同一套口径。
 *
 * 但父级 `.pane-scroll` 已经是一个滚动容器，两者会打架。所以本面板在父级里被
 * 包在 `.pane-fill`（定高、`overflow: hidden`）里：父级滚的是别的页签，本页签
 * 自己内部排版。见 AssetLibrary.vue 里 `.pane-fill` 的说明。
 */
.video-prompts {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  height: 100%;
  box-sizing: border-box;
}
/*
 * 标题行钉在顶部：正文几十屏，滚到中段还能看见「保存」。
 * 必须给不透明底色，否则正文会从下面透上来。
 */
.vp-head {
  flex: none;
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
  margin: 0 0 6px;
  padding: 4px 0 6px;
  background: var(--bg);
}
.vp-title { min-width: 0; }
/*
 * 按钮基础样式也必须在本组件内定义。
 *
 * `button` / `button.ghost` 的底色、圆角、内边距都写在 `AssetLibrary.vue` 的
 * scoped 样式里，scoped 只对父模板的元素生效，子组件里的 `<button>` 拿不到——
 * 不补这一份，「保存」会变成一个浏览器默认外观的裸按钮。
 */
button {
  padding: 7px 15px;
  font-size: 13px;
  font-family: inherit;
  border: none;
  border-radius: 8px;
  background: var(--accent);
  color: var(--accent-contrast);
  cursor: pointer;
}
button:disabled { opacity: 0.45; cursor: default; }
button.ghost {
  background: var(--bg);
  color: var(--accent);
  border: 1px solid var(--accent-border);
}
.actions-mini { display: inline-flex; gap: 6px; font-weight: 400; }
/*
 * 正文编辑器容器：吃掉面板剩余高度。`min-height: 0` 是硬约束，
 * flex 子项默认 `min-height: auto` 会被几十屏正文撑破。
 */
.vp-editor-wrap {
  flex: 1 1 auto;
  min-height: 160px;
  display: flex;
  flex-direction: column;
}
/*
 * 正文排版与编辑器样式必须在本组件内完整定义。
 *
 * `.editor` 定义在 `AssetLibrary.vue` 的 scoped 样式里，而 scoped 的
 * `data-v-*` 只落在父模板的元素上（子组件只有**根节点**会同时带父级 scope id）。
 * 这里的 `<textarea>` 不是根节点，父级那条规则根本不会命中——只写
 * `class="editor"` 会得到一个没有等宽字体、没有内边距的裸输入框。
 */
.vp-editor {
  flex: 1 1 auto;
  min-height: 120px;
  width: 100%;
  box-sizing: border-box;
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-inset);
  color: var(--fg-secondary);
  font-size: 12.5px;
  line-height: 1.75;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  /* 定高模式下手动拖无效（见上），直接关掉把手 */
  resize: none;
}
.vp-editor:focus { outline: none; border-color: var(--accent); }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; }
.tag {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--tag-bg);
  color: var(--fg-secondary);
}
.tag.kind { background: var(--accent-soft); color: var(--accent); }
.tag.edited { background: var(--accent-soft); color: var(--accent); }
.muted { color: var(--fg-muted); }
.small { font-size: 12px; }
.pad { padding: 12px 0; }
.empty-box { padding: 16px; border: 1px dashed var(--border); border-radius: 12px; margin-top: 4px; }
.empty-box p { margin: 0 0 8px; line-height: 1.7; }
.block-line {
  flex: none;
  color: var(--danger);
  font-size: 12px;
  line-height: 1.65;
  background: var(--danger-soft);
  border-radius: 8px;
  padding: 7px 10px;
  margin: 7px 0;
}
.dirty-line {
  flex: none;
  color: var(--warning);
  background: var(--warning-soft);
  border-radius: 8px;
  padding: 7px 10px;
  margin: 7px 0;
  font-size: 12px;
  line-height: 1.65;
}
/*
 * 窄屏/矮屏：面板不再是「定高 + 内滚」而是按内容排（父级堆叠时高度由栅格给定，
 * 这里退回固定高度 + 可拖，手动拖才有意义）。
 */
@media (max-width: 820px) {
  .video-prompts { height: auto; }
  .vp-editor { height: 46vh; min-height: 240px; resize: vertical; }
}
</style>
