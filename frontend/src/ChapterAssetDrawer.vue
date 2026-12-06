<script setup lang="ts">
/**
 * 对话页右侧「本章资产」抽屉：展示本次生成结果里当前章节涉及的归档资产，
 * 出图 / 选版 / 编辑都在对话页闭环；资产库仍负责小说级整体把控。
 * 资产是小说级合并的（角色/道具/场景无章节维度），所以按本次结果的资产名匹配清单。
 */
import { computed, ref, watch } from "vue";
import {
  getAssetDocument,
  getAssetPrompt,
  listAssetChapters,
  listAssetPrompts,
  mediaFileUrl,
  regenerateAssetPrompt,
  saveAssetPrompt,
  type ChapterEntry,
  type MediaImageRecord,
  type NovelGenerateResponse,
  type PromptDetail,
  type PromptEntry,
  type PromptStatus,
} from "./api";
import { useAssetMedia } from "./useAssetMedia";
import MediaConfirmDialog from "./MediaConfirmDialog.vue";
import RefineDrawer from "./RefineDrawer.vue";
import { showToast } from "./useToast";

const props = defineProps<{
  open: boolean;
  novel: string;
  result: NovelGenerateResponse;
  chapterIndex: number;
}>();

const emit = defineEmits<{
  (e: "close"): void;
  (e: "update:chapterIndex", value: number): void;
  (e: "open-library"): void;
}>();

const entries = ref<PromptEntry[]>([]);
const chapters = ref<ChapterEntry[]>([]);
const loading = ref(false);
const error = ref("");

const current = computed(() => props.result.chapters[props.chapterIndex] ?? null);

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
  // 出图/选版/写回正文这类即时反馈走全局 toast：内联条一出现就把下面内容顶下去
  showToast(message);
});

// 编辑 / 只读抽屉
const openId = ref("");
const detail = ref<PromptDetail | null>(null);
const draft = ref("");
const saving = ref(false);
const showCompare = ref(false);
const openDoc = ref<{ path: string; name: string; body: string } | null>(null);
const docLoading = ref(false);

const STATUS_LABELS: Record<PromptStatus, string> = {
  draft: "模板生成",
  edited: "已编辑",
};
const CATEGORY_LABELS: Record<string, string> = {
  character: "角色",
  scene: "场景",
  prop: "道具",
};
const CATEGORY_ORDER = ["character", "scene", "prop"];

/** 与后端 archive._clean / _safe_name 同口径：去尾部标点与非法字符，便于按名字对齐 */
function normalizeName(value: string): string {
  return value
    .replace(/[<>:"\/\\|?*\x00-\x1f]/g, "_")
    .replace(/[.,;:!?，。；：！？、]+$/g, "")
    .trim();
}

/** 与后端 archive._chapter_dir_name 同口径：章节标题 → 目录主名 */
const HEADING_MAIN =
  /第[零〇一二三四五六七八九十百千万两0-9]+[章节回部篇集]|序章|序幕|楔子|引子|终章|尾声|后记|番外/;
function chapterDirName(title: string): string {
  const match = HEADING_MAIN.exec(title || "");
  const raw = match ? match[0] : (title || "").trim();
  return normalizeName(raw).slice(0, 80) || "未命名章节";
}

/** 本章结果里的资产名（按类别分组），同名跨章合并后清单里只有一条 */
const namesByCategory = computed<Record<string, Set<string>>>(() => {
  const ch = current.value;
  const groups: Record<string, Set<string>> = {
    character: new Set(),
    scene: new Set(),
    prop: new Set(),
  };
  if (!ch) return groups;
  for (const c of ch.characters) groups.character.add(normalizeName(c.name));
  for (const s of ch.scenes) groups.scene.add(normalizeName(s.name));
  for (const p of ch.props) groups.prop.add(normalizeName(p.name));
  return groups;
});

/** 清单里属于本章的资产条目，按类别分组（保持固定顺序） */
const assetGroups = computed(() => {
  const buckets = new Map<string, PromptEntry[]>();
  for (const entry of entries.value) {
    const names = namesByCategory.value[entry.category];
    if (!names?.has(normalizeName(entry.asset_name))) continue;
    const list = buckets.get(entry.category) ?? [];
    list.push(entry);
    buckets.set(entry.category, list);
  }
  return CATEGORY_ORDER.map((key) => ({
    key,
    label: CATEGORY_LABELS[key],
    rows: (buckets.get(key) ?? []).sort((a, b) =>
      a.asset_name.localeCompare(b.asset_name, "zh"),
    ),
  })).filter((group) => group.rows.length);
});

const assetCount = computed(() =>
  assetGroups.value.reduce((sum, group) => sum + group.rows.length, 0),
);

/** 本章章节文档（只读）：目录名与结果标题的主名对齐，兼容撞名加序号 */
const docRows = computed(() => {
  const ch = current.value;
  if (!ch) return [];
  const dir = chapterDirName(ch.title);
  const found = chapters.value.find(
    (entry) => entry.title === dir || entry.title.startsWith(`${dir}-`),
  );
  return found?.docs ?? [];
});

watch(
  () => [props.open, props.novel] as const,
  ([open, novel]) => {
    if (open && novel) void loadAll();
  },
  { immediate: true },
);

async function loadAll() {
  loading.value = true;
  error.value = "";
  try {
    const [promptList, chapterList] = await Promise.all([
      listAssetPrompts(props.novel),
      listAssetChapters(props.novel).catch(() => [] as ChapterEntry[]),
    ]);
    entries.value = promptList;
    chapters.value = chapterList;
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
  await loadImages(props.novel);
}

function close() {
  if (mediaBusy.value) return;
  openId.value = "";
  openDoc.value = null;
  emit("close");
}

function switchChapter(index: number) {
  emit("update:chapterIndex", index);
}

function closeEditor() {
  openId.value = "";
  detail.value = null;
}

async function openEditor(id: string) {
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

async function refreshAfterEdit() {
  await loadAll();
  if (openId.value) {
    detail.value = await getAssetPrompt(openId.value);
    draft.value = detail.value.body;
  }
}

async function save() {
  if (!detail.value || !openId.value) return;
  saving.value = true;
  try {
    detail.value = await saveAssetPrompt(openId.value, draft.value);
    await refreshAfterEdit();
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
    await refreshAfterEdit();
    showToast("已采用模板版本，状态回到「模板生成」");
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    saving.value = false;
  }
}

async function openDocFile(path: string, name: string) {
  openId.value = "";
  openDoc.value = { path, name, body: "" };
  docLoading.value = true;
  try {
    const doc = await getAssetDocument(props.novel, path);
    openDoc.value = { path: doc.path, name: doc.name, body: doc.body };
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    docLoading.value = false;
  }
}
</script>

<template>
  <div v-if="open" class="drawer-mask main-mask" @click.self="close">
    <aside class="drawer main-drawer">
      <div class="drawer-head">
        <div>
          <b>本章资产</b>
          <span class="muted small"> · {{ novel }}</span>
        </div>
        <button class="ghost" @click="close">关闭</button>
      </div>

      <div v-if="result.chapters.length > 1" class="chapter-tabs">
        <button
          v-for="(ch, i) in result.chapters"
          :key="ch.index"
          class="chapter-tab"
          :class="{ active: i === chapterIndex }"
          @click="switchChapter(i)"
        >
          {{ ch.index }}. {{ ch.title }}
        </button>
      </div>
      <p v-else-if="current" class="muted small chapter-label">{{ current.title }}</p>

      <p class="tip">
        资产按小说级归档、同名跨章合并；这里只列本章涉及的条目。全局把控请到资产库。
        <button class="link" @click="emit('open-library')">去资产库</button>
      </p>
      <p v-if="loading" class="muted small">正在读取归档清单…</p>
      <p v-if="error" class="err">{{ error }}</p>

      <template v-if="current">
        <h3 class="section-title">可出图资产 <span class="count">{{ assetCount }}</span></h3>
        <p v-if="!loading && !assetCount" class="empty">
          本章没有匹配的归档资产。确认生成时归档阶段是否成功，或到资产库查看整体。
        </p>
        <div v-for="group in assetGroups" :key="group.key" class="group">
          <h4 class="group-title">{{ group.label }} <span class="count">{{ group.rows.length }}</span></h4>
          <div v-for="entry in group.rows" :key="entry.id" class="asset-row">
            <button
              v-if="currentImage(entry.id)"
              class="thumb"
              :title="`查看 ${entry.asset_name} 第 ${currentImage(entry.id)!.version} 版`"
              @click="lightbox = currentImage(entry.id)"
            >
              <img
                :src="mediaFileUrl(novel, currentImage(entry.id)!.path)"
                :alt="`${entry.asset_name} 设定图`"
                loading="lazy"
              />
              <span class="thumb-badge">v{{ currentImage(entry.id)!.version }}</span>
            </button>
            <div v-else class="thumb placeholder" aria-hidden="true">图</div>
            <div class="asset-main">
              <div class="asset-name">
                <b>{{ entry.asset_name }}</b>
                <span class="mono small">{{ entry.img_id }}</span>
                <span class="badge" :class="entry.status">{{ STATUS_LABELS[entry.status] }}</span>
              </div>
              <p class="muted small mono path-line">{{ entry.path }}</p>
            </div>
            <div class="asset-actions">
              <button class="ghost small-btn" @click="openEditor(entry.id)">编辑</button>
              <!--
                两个出图入口相邻：左「文生图」（只吃正文、不绑参考图），右「图生图」
                （以缩略图选中的那一版为参考）。左到右是「从零出一张 → 拿这张改」。
                缩略图只负责选择，不挂按钮——版本条里每格都挂按钮时极易点错一格。
              -->
              <button
                class="ghost small-btn"
                :disabled="mediaBusy"
                :title="
                  imagesOf(entry.id).length
                    ? '只用提示词正文重出一版（旧版保留）'
                    : '只用提示词正文生成设定图'
                "
                @click="openMedia(entry.id)"
              >
                {{ imagesOf(entry.id).length ? "重新文生图" : "文生图" }}
              </button>
              <button
                class="ghost small-btn refine-open"
                :disabled="mediaBusy || !currentImage(entry.id)"
                :title="
                  currentImage(entry.id)
                    ? `以当前选中的 v${currentImage(entry.id)!.version} 为参考图生图`
                    : '还没有设定图，先用文生图出一张'
                "
                @click="refineCurrent(entry.id)"
              >
                图生图
              </button>
            </div>
          </div>
        </div>

        <h3 class="section-title">章节文档 <span class="count">{{ docRows.length }}</span></h3>
        <p v-if="!docRows.length" class="muted small">本章暂无归档文档。</p>
        <div v-for="doc in docRows" :key="doc.path" class="doc-row">
          <button class="entry-btn" :title="doc.path" @click="openDocFile(doc.path, doc.name)">
            <span>{{ doc.name }}</span>
            <span class="muted small">只读 · {{ Math.round(doc.size / 1024) }} KB</span>
          </button>
        </div>
      </template>
    </aside>
  </div>


  <!-- 大图与 sidecar -->
  <div v-if="lightbox" class="drawer-mask lightbox-mask" @click.self="lightbox = null">
    <aside class="drawer">
      <div class="drawer-head">
        <div><b>{{ lightbox.asset_name }}</b><span class="muted small"> · v{{ lightbox.version }}</span></div>
        <button class="ghost" @click="lightbox = null">关闭</button>
      </div>
      <p class="muted small path">{{ lightbox.path }}</p>
      <img class="full" :src="mediaFileUrl(novel, lightbox.path)" :alt="lightbox.asset_name" />
      <dl class="facts">
        <dt>尺寸</dt>
        <dd>{{ lightbox.width ?? "?" }} × {{ lightbox.height ?? "?" }} · {{ lightbox.mime }}</dd>
        <dt>厂商 / 模型</dt>
        <dd>{{ lightbox.provider }} · {{ lightbox.model }}</dd>
        <dt>seed</dt>
        <dd>{{ lightbox.seed ?? "未固定" }}</dd>
        <dt>sha256</dt>
        <dd class="mono small break">{{ lightbox.sha256 }}</dd>
      </dl>
      <div class="drawer-actions">
        <button class="ghost" @click="showSidecar(lightbox)">看技术档案</button>
        <button :disabled="lightbox.selected" @click="pickImage(lightbox, novel)">
          {{ lightbox.selected ? "当前版本" : "设为当前版本" }}
        </button>
      </div>
      <pre v-if="mediaSidecar" class="readonly">{{ JSON.stringify(mediaSidecar, null, 2) }}</pre>
    </aside>
  </div>

  <!-- 提示词编辑 -->
  <div v-if="openId && detail" class="drawer-mask editor-mask" @click.self="closeEditor">
    <!--
      `editor-drawer` 是「定高 + textarea 内滚」的挂载点：抽屉满高，textarea 吃掉
      标题行与操作按钮之外的剩余高度，和资产库条目详情页左栏同一套口径
      （见文件末尾 .editor-drawer 的说明）。`rows="16"` 保留，只作极矮视口的兜底。
    -->
    <aside class="drawer editor-drawer">
      <div class="drawer-head">
        <div><b>{{ detail.asset_name }}</b><span class="muted small"> · {{ detail.img_id }}</span></div>
        <button class="ghost" @click="closeEditor">关闭</button>
      </div>
      <div class="editor-head">
        <span>可复制提示词（Markdown）</span>
        <button
          v-if="detail.generated_body"
          class="link"
          @click="showCompare = !showCompare"
        >
          {{ showCompare ? "收起对照" : "看模板对照" }}
        </button>
      </div>
      <textarea
        v-model="draft"
        class="editor"
        rows="16"
        spellcheck="false"
        aria-label="可复制提示词（Markdown）"
      ></textarea>
      <div v-if="showCompare && detail.generated_body" class="compare">
        <p class="muted small">模板最新版本（因你已编辑而未覆盖主文件）：</p>
        <pre>{{ detail.generated_body }}</pre>
        <button class="ghost" :disabled="saving" @click="regenerate">采用模板版本</button>
      </div>
      <div class="drawer-actions">
        <button :disabled="saving || draft === detail.body" @click="save">保存编辑</button>
      </div>
    </aside>
  </div>

  <!--
    章节文档只读查看。

    **编辑入口不在这里**：章节文档的编辑统一在资产库 → 章节页左区三个页签
    （分镜 / 角色站位 / 视频提示词），那里有草稿状态与未保存保护。对话页这个抽屉
    是「生成完顺手看一眼」的位置，再放一个编辑器会变成第二个入口——同一份文档
    两处可改，用户分不清哪边是当前版本。
  -->
  <div v-if="openDoc" class="drawer-mask doc-mask" @click.self="openDoc = null">
    <aside class="drawer">
      <div class="drawer-head">
        <div>
          <b>{{ openDoc.name }}</b>
          <span class="muted small"> · 只读 · 编辑请到资产库章节页</span>
        </div>
        <button class="ghost" @click="openDoc = null">关闭</button>
      </div>
      <p class="muted small path">{{ openDoc.path }}</p>
      <pre v-if="!docLoading" class="readonly">{{ openDoc.body }}</pre>
      <p v-else class="muted small">读取中…</p>
    </aside>
  </div>

  <!-- 图生图迭代：以已出图为参考，追加描述融合进正文后重出 -->
  <RefineDrawer
    :novel="novel"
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

  <!-- 出图确认弹窗：与资产库同一个组件，算账不花钱、确认才提交 -->
  <MediaConfirmDialog
    v-if="mediaPreview || mediaLoading"
    :novel="novel"
    :preview="mediaPreview"
    :loading="mediaLoading"
    :busy="mediaBusy"
    :error="mediaError"
    :step="mediaStep"
    :current="mediaPreview ? currentImage(mediaPreview.prompt_id) : null"
    :versions="mediaPreview ? imagesOf(mediaPreview.prompt_id) : []"
    @confirm="confirmMedia(novel)"
    @repreview="openMedia(mediaPreview?.prompt_id || '', activeReferenceId)"
    @close="closeMedia"
  />
</template>

<style scoped>
.drawer-mask {
  position: fixed;
  inset: 0;
  background: var(--mask);
  display: flex;
  justify-content: flex-end;
}
.main-mask { z-index: 40; }
.confirm-mask { z-index: 50; }
.lightbox-mask { z-index: 60; }
.editor-mask { z-index: 50; }
.doc-mask { z-index: 50; }
.drawer {
  width: min(620px, 94vw);
  height: 100%;
  overflow-y: auto;
  background: var(--bg);
  color: var(--fg);
  padding: 20px 22px 32px;
  box-shadow: var(--drawer-shadow);
  box-sizing: border-box;
}
.main-drawer { width: min(680px, 94vw); }
.drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
button {
  padding: 7px 15px;
  font-size: 13px;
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
button.link {
  background: transparent;
  color: var(--accent);
  padding: 0 2px;
  text-decoration: underline;
  font-size: 12px;
}
.chapter-tabs {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin: 14px 0 2px;
}
.chapter-tab {
  padding: 5px 11px;
  font-size: 12px;
  background: var(--bg);
  color: var(--accent);
  border: 1px solid var(--accent-border);
  border-radius: 999px;
}
.chapter-tab.active {
  background: var(--accent);
  color: var(--accent-contrast);
}
.chapter-label { margin: 14px 0 0; }
.tip {
  font-size: 12px;
  color: var(--fg-muted);
  background: var(--bg-subtle);
  border-radius: 8px;
  padding: 8px 11px;
  line-height: 1.6;
  margin: 12px 0;
}
.err { color: var(--danger); font-size: 13px; }
.section-title { font-size: 14px; margin: 20px 0 8px; }
.group-title { font-size: 13px; margin: 14px 0 6px; font-weight: 600; }
.count { font-size: 11px; color: var(--fg-muted); font-weight: 400; }
.group { margin-bottom: 6px; }
.asset-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px;
  background: var(--bg-subtle);
  border: 1px solid transparent;
  border-radius: 10px;
  margin-bottom: 6px;
}
.asset-row:hover { border-color: var(--accent-border); }
.thumb {
  flex: none;
  width: 46px;
  height: 46px;
  padding: 0;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--bg);
  overflow: hidden;
  position: relative;
}
.thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.thumb.placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--fg-muted);
  font-size: 15px;
  background: var(--bg-inset);
  cursor: default;
}
.thumb-badge {
  position: absolute;
  right: 1px;
  bottom: 1px;
  font-size: 9px;
  line-height: 1;
  padding: 2px 3px;
  border-radius: 4px;
  background: var(--accent);
  color: var(--accent-contrast);
}
.asset-main { flex: 1; min-width: 0; }
.asset-name { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.asset-name b { font-size: 13px; }
.badge { font-size: 11px; border-radius: 999px; padding: 2px 8px; white-space: nowrap; }
.badge.draft { background: var(--tag-bg); color: var(--fg-secondary); }
.badge.edited { background: var(--warning-soft); color: var(--warning); }
.badge.done { background: var(--success-soft); color: var(--success); }
.path-line { margin: 3px 0 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.asset-actions { display: flex; gap: 6px; flex: none; }
.small-btn { padding: 5px 9px; font-size: 12px; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.small { font-size: 12px; }
.muted { color: var(--fg-muted); }
.empty, .block-box, .cache-box, .warn-line, .compare {
  border-radius: 8px;
  padding: 9px 12px;
  font-size: 12.5px;
  line-height: 1.6;
}
.empty { color: var(--fg-muted); background: var(--bg-subtle); }
.block-box { background: var(--danger-soft); color: var(--danger-soft-fg); margin: 10px 0; }
.block-box ul { margin: 6px 0 0; padding-left: 18px; }
.warn-line { background: var(--warning-soft); color: var(--warning); margin: 8px 0; }
.cache-box { background: var(--accent-soft); margin: 8px 0; }
.facts { display: grid; grid-template-columns: 92px 1fr; gap: 6px 10px; font-size: 12.5px; margin: 14px 0; }
.facts dt { color: var(--fg-muted); }
.facts dd { margin: 0; word-break: break-word; }
.facts .on { color: var(--danger-soft-fg); font-weight: 600; }
.facts .off { color: var(--success); }
.version-strip { display: flex; gap: 8px; overflow-x: auto; padding-bottom: 4px; }
.version-cell { flex: none; display: flex; flex-direction: column; gap: 4px; align-items: center; }
/*
 * 「图生图」与左边「文生图」并排，两者都是"花钱出图"，但一个从零出、一个拿现成的改。
 * 用 accent 描边把图生图标出来，不是让它更显眼，而是让两个按钮不像同一个动作的两次点击。
 */
.small-btn.refine-open { border-color: var(--accent-border); color: var(--accent); }
.version-item {
  flex: none;
  width: 82px;
  height: 82px;
  padding: 0;
  border-radius: 9px;
  overflow: hidden;
  border: 2px solid transparent;
  background: var(--bg-inset);
  position: relative;
}
.version-item img { width: 100%; height: 100%; object-fit: cover; display: block; }
.version-item.active { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
.version-item:hover { border-color: var(--accent); }
.picked {
  position: absolute; right: 3px; top: 3px; width: 17px; height: 17px; line-height: 17px;
  text-align: center; border-radius: 50%; font-size: 11px; font-weight: 700;
  background: var(--accent); color: var(--accent-contrast);
}
.version-tag {
  position: absolute;
  left: 3px;
  bottom: 3px;
  font-size: 10px;
  padding: 1px 4px;
  border-radius: 4px;
  background: rgba(0, 0, 0, 0.55);
  color: #fff;
}
.drawer-actions { display: flex; gap: 10px; margin-top: 16px; }
.path { font-family: ui-monospace, monospace; margin: 4px 0 12px; word-break: break-all; }
img.full { width: 100%; border-radius: 10px; background: var(--bg-inset); display: block; margin: 8px 0 4px; }
.readonly {
  white-space: pre-wrap;
  font-size: 12.5px;
  line-height: 1.75;
  color: var(--fg-secondary);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  background: var(--bg-inset);
  border-radius: 10px;
  padding: 14px;
  margin: 0;
  max-height: 72vh;
  overflow: auto;
}
.editor-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  font-weight: 600;
  margin: 12px 0 6px;
}
.editor {
  width: 100%;
  box-sizing: border-box;
  padding: 12px;
  font-size: 12.5px;
  line-height: 1.7;
  border: 1px solid var(--border);
  border-radius: 10px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  resize: vertical;
  background: var(--bg);
  color: var(--fg);
}
/*
 * 提示词编辑抽屉：textarea 撑满抽屉剩余高度，与资产库条目详情页左栏同一套口径
 * （两处必须一起改，否则同一个控件在对话页和资产库页是两种行为）。
 *
 * ## 为什么抽屉要定高
 *
 * `.drawer` 基础样式是 `height: 100%` + `overflow-y: auto`，本身已经是确定高度，
 * 但里面是「按内容排」的块流：`rows="16"` 的 textarea 就是那个小方块，抽屉下方
 * 留一大片空白（或内容一多整抽屉滚）。改成 flex column 后，头 / 提示条 / 标题行 /
 * 按钮都 `flex: none` 保持自身高度，textarea `flex: 1 1 auto` 吃掉剩下的全部——
 * 抽屉多高、正文区就多高，没有第二种滚动条（抽屉自身 `overflow-y: auto` 只在
 * 视口比最小高度还矮时才生效）。
 *
 * `min-height: 0` 在 `.editor` 上是必须的：textarea 作为 flex 项默认
 * `min-height: auto`，会按 `rows` 撑住 16 行、把抽屉顶出一条滚动条。
 *
 * 不覆盖 `.drawer` 的 `overflow-y: auto`：它是极矮视口的天然兜底——头/按钮的
 * 固定高度 + textarea 的 `min-height: 120px` 一旦超过抽屉高度，抽屉自己滚，
 * 而不是把内容裁掉。
 */
.editor-drawer {
  display: flex;
  flex-direction: column;
}
.editor-drawer > .drawer-head,
.editor-drawer > .editor-head,
.editor-drawer > .drawer-actions { flex: none; }
/*
 * 模板对照块插在 textarea 和按钮之间，展开时占一块高度：`flex: 0 1 auto` + 内滚，
 * 让它自己滚而不是把 textarea 挤成 0。
 */
.editor-drawer > .compare {
  flex: 0 1 auto;
  min-height: 0;
  overflow-y: auto;
  max-height: 40%;
}
/*
 * `resize: none`：它现在是 flex 项，手动拖出来的高度会被 flex 重新分配覆盖，
 * 表现为「把手拖了没反应」——留个拖不动的把手比没有更糟。高度由抽屉高度自动给。
 * `min-height: 120px` 是极矮视口（比如手机横屏 + 软键盘）的下限，低于这个值
 * 一行都读不全，那时改由抽屉自身滚动。
 */
.editor-drawer > .editor {
  flex: 1 1 auto;
  min-height: 120px;
  resize: none;
}
/*
 * 矮屏回退：视口高度 < 560px（手机横屏、软键盘弹出）时，抽屉本身已不足以
 * 让「撑满」有意义——固定头 + 按钮约 210px，textarea 只剩一百多像素，撑满反而不如
 * 固定高度好用。此时退回「按内容排 + 抽屉整体滚」，textarea 可手动拖高。
 * 断点按**高度**而不是宽度：抽屉宽度本来就随视口缩放，撑满失效的真正原因是高度不够。
 * 560 这个值 = 抽屉固定部分约 210px + 一个还能读的正文区（约 350px）再往下留的余量。
 */
@media (max-height: 560px) {
  .editor-drawer { display: block; overflow-y: auto; }
  .editor-drawer > .editor {
    flex: none;
    height: 46vh;
    min-height: 200px;
    resize: vertical;
  }
  .editor-drawer > .compare { max-height: none; overflow: visible; }
}
.compare { margin-top: 14px; background: var(--bg-inset); }
.compare pre {
  white-space: pre-wrap;
  font-size: 12px;
  line-height: 1.7;
  color: var(--fg-secondary);
  font-family: ui-monospace, monospace;
  margin: 6px 0 10px;
}
.doc-row { margin-bottom: 6px; }
.entry-btn {
  width: 100%;
  box-sizing: border-box;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 12px;
  background: var(--bg-subtle);
  color: var(--fg);
  border: 1px solid transparent;
  border-radius: 10px;
  text-align: left;
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}
.entry-btn:hover { border-color: var(--accent-border); }
.mono.small.break { word-break: break-all; font-size: 11px; }
</style>
