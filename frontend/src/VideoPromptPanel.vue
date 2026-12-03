<script setup lang="ts">
/**
 * 视频提示词 + 投产面板（S6 → S7）：一章的 MOTION/GROUP 列表、三态编辑、逐条投产与版本切换。
 *
 * 与图片提示词的关系：图片是「一个资产条目 → 一张图」，视频是「一个 MOTION/GROUP → 一条片」。
 * 所以这里以**章节**为单位组织（正文在 `章节/<章节>/视频提示词.md`），列表里的每条
 * 都能独立预览、确认、出片，互不影响——这正是「失败分片单独重跑」的界面表达。
 *
 * 状态与请求由 useVideoProduction 持有，本组件只负责展示与转发。
 */
import { computed, onBeforeUnmount, ref, watch } from "vue";
import {
  compileVideoPrompts,
  getVideoPrompt,
  listVideoPrompts,
  saveVideoPrompt,
  approveVideoPrompt,
  videoFileUrl,
  type MediaVideoRecord,
  type VideoPromptDetail,
  type VideoPromptEntry,
  type VideoPromptItem,
} from "./api";
import {
  VIDEO_STATE_LABEL,
  isRetryable,
  useVideoProduction,
} from "./useVideoProduction";

const props = defineProps<{ novel: string; chapter: string; episode?: string }>();
const emit = defineEmits<{ close: []; notify: [message: string] }>();

const notify = (message: string) => emit("notify", message);
const video = useVideoProduction(notify);

/** 本章的视频提示词索引（清单里的 video_prompts[] 一条） */
const entry = ref<VideoPromptEntry | null>(null);
const detail = ref<VideoPromptDetail | null>(null);
const loading = ref(false);
const error = ref("");
const saving = ref(false);
const editing = ref(false);
const draftText = ref("");
/** 当前展开的条目（MOTION/GROUP 的 id）；空表示看整份正文 */
const activeItem = ref("");

const items = computed<VideoPromptItem[]>(() => entry.value?.items ?? []);
const compiling = ref(false);
/** 编译时是否走 LLM：默认走（正文更像人写的），离线回归可关 */
const useLlm = ref(true);

/** S6 还没跑过：从定稿分镜编译一份。这是投产的起点，不能拿临时拼的正文投产。 */
async function compile() {
  if (compiling.value) return;
  compiling.value = true;
  error.value = "";
  try {
    const result = await compileVideoPrompts({
      novel_title: props.novel,
      chapter_title: props.chapter,
      episode: props.episode || "EP001",
      use_llm: useLlm.value,
      write: true,
    });
    if (!result.written) {
      // 机检阻断即整份不落盘（VID-15 要求不重不漏，写一份缺镜的比不写更糟）。
      // 阻断项就在 `gate_issues` 里，**没有单独的 blocking 字段**——这里曾经读错
      // 字段名，导致最常见的"机检未通过"场景直接抛 TypeError 盖住真实原因（P-3）。
      const issues = result.gate_issues ?? [];
      const codes = [...new Set(issues.map((i) => i.code))].filter(Boolean);
      error.value = codes.length
        ? `机检未通过，未落盘：${codes.join("、")}`
        : result.skipped_reason || "编译未落盘";
      return;
    }
    await load();
    notify(`已编译 ${result.motions.length} 条 MOTION / ${result.groups.length} 个 GROUP`);
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    compiling.value = false;
  }
}
const statusLabel: Record<string, string> = {
  draft: "草稿",
  edited: "已编辑",
  approved: "已定稿",
};

async function load() {
  loading.value = true;
  error.value = "";
  try {
    // 后端直接返回章节级索引数组（不是 {video_prompts: []} 包装）
    const listing = await listVideoPrompts(props.novel);
    const found = listing.find((item) => item.chapter === props.chapter) ?? null;
    entry.value = found;
    if (found) {
      detail.value = await getVideoPrompt(found.id);
      draftText.value = detail.value.body;
    } else {
      detail.value = null;
    }
    await video.loadVideos(props.novel);
    await video.loadJobs(props.novel);
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
}

watch(() => [props.novel, props.chapter], load, { immediate: true });

/** 任务列表里还有 polling 的条目 → 定时刷新，直到全部落定 */
let pollTimer: number | undefined;
function stopPolling() {
  if (pollTimer !== undefined) {
    window.clearInterval(pollTimer);
    pollTimer = undefined;
  }
}
async function startPolling() {
  stopPolling();
  const pending = await video.loadJobs(props.novel);
  if (!pending) return;
  pollTimer = window.setInterval(async () => {
    const still = await video.loadJobs(props.novel);
    if (!still) {
      stopPolling();
      await video.loadVideos(props.novel);
    }
  }, 3000);
}
onBeforeUnmount(stopPolling);

async function saveBody() {
  if (!entry.value || saving.value) return;
  saving.value = true;
  error.value = "";
  try {
    detail.value = await saveVideoPrompt(entry.value.id, draftText.value);
    entry.value = { ...entry.value, status: detail.value.status, body_hash: detail.value.body_hash };
    editing.value = false;
    notify("正文已保存（状态 → 已编辑）；改正文会让该条的出片确认码失效");
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    saving.value = false;
  }
}

async function approve() {
  if (!entry.value || saving.value) return;
  saving.value = true;
  error.value = "";
  try {
    detail.value = await approveVideoPrompt(entry.value.id);
    entry.value = { ...entry.value, status: detail.value.status };
    notify("已定稿");
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    saving.value = false;
  }
}

/** 打开确认抽屉：先算账（不花钱）。必须带章节，否则会串到同号的他章条目（P-1/P-8）。 */
async function openProduction(item: VideoPromptItem) {
  activeItem.value = item.id;
  await video.openVideo(item.id, {
    novel: props.novel,
    chapter: props.chapter,
    duration: item.duration || undefined,
  });
}

async function confirmProduction() {
  await video.confirmVideo(props.novel);
  await startPolling();
}

async function retry(item: VideoPromptItem) {
  await video.retryOne(item.id, { novel: props.novel, chapter: props.chapter });
  activeItem.value = item.id;
}

/** 任务状态的展示：转圈 / 打勾 / 可重跑 */
function stateOf(itemId: string): string {
  return video.jobOf(itemId)?.state ?? "";
}
function stateText(itemId: string): string {
  const state = stateOf(itemId);
  return state ? (VIDEO_STATE_LABEL[state] ?? state) : "";
}
function progressOf(itemId: string): number {
  return video.jobOf(itemId)?.progress ?? 0;
}
function canRetry(itemId: string): boolean {
  return isRetryable(stateOf(itemId));
}

/** 一条 MOTION/GROUP 已出的全部版本；selected 是当前版 */
function versionsOf(itemId: string): MediaVideoRecord[] {
  return video.videosOf(itemId);
}

/** 该条最近一次资损告警（有就标红，M9-FR8） */
function alertOf(itemId: string): string {
  const hit = video.videoAlerts.value.find((row) => row.job_id === video.jobOf(itemId)?.job_id);
  return hit ? String(hit.detail || hit.alert) : "";
}

const playing = ref<MediaVideoRecord | null>(null);
function play(video_: MediaVideoRecord) {
  playing.value = video_;
}
</script>

<template>
  <div class="drawer-mask video-mask" @click.self="emit('close')">
    <section class="drawer video-drawer">
      <div class="drawer-head">
        <div>
          <b>视频提示词 · {{ chapter }}</b>
          <span v-if="entry" class="tag" :class="entry.status">
            {{ statusLabel[entry.status] ?? entry.status }}
          </span>
          <span class="muted small"> · {{ items.length }} 条（MOTION / GROUP）</span>
        </div>
        <div class="head-actions">
          <button v-if="entry && !editing" class="ghost" @click="editing = true">编辑正文</button>
          <button
            v-if="entry && entry.status === 'edited'"
            :disabled="saving"
            @click="approve"
          >
            定稿
          </button>
          <button class="ghost" :disabled="video.videoBusy.value" @click="emit('close')">
            关闭
          </button>
        </div>
      </div>

      <p v-if="error" class="block-box">{{ error }}</p>
      <p v-if="video.videoError.value" class="block-box">{{ video.videoError.value }}</p>

      <div v-if="loading" class="muted small pad">加载中…</div>

      <!-- 本章还没有视频提示词：S6 没跑过 -->
      <div v-else-if="!entry" class="empty-box">
        <p><b>本章还没有《视频提示词.md》</b></p>
        <p class="muted small">
          投产的正文必须来自它，不接受临时拼的提示词——否则「这张片按什么出的」无从回溯。
          点下面的按钮从本章定稿分镜编译一份（S6）。
        </p>
        <label class="llm-toggle">
          <input v-model="useLlm" type="checkbox" :disabled="compiling" />
          走 LLM 补动态化展开（关掉则只做确定性编译，零调用、便于回归）
        </label>
        <button :disabled="compiling" @click="compile">
          {{ compiling ? "编译中…" : "编译本章视频提示词" }}
        </button>
      </div>

      <div v-else class="video-body">
        <!-- 左：逐条列表 + 投产 -->
        <div class="video-list">
          <p class="section-title">条目（一条任务 = 一个 MOTION 或 GROUP）</p>
          <div
            v-for="item in items"
            :key="item.id"
            class="item-card"
            :class="{ active: activeItem === item.id, alert: !!alertOf(item.id) }"
          >
            <div class="item-head">
              <b class="mono">{{ item.id }}</b>
              <span class="tag kind">{{ item.kind }}</span>
              <span class="tag dur">{{ item.duration }}s</span>
              <span v-if="item.group_id" class="tag group">{{ item.group_id }}</span>
            </div>
            <div class="item-meta muted small">
              <span v-if="item.shot_ref">分镜 {{ item.shot_ref }}</span>
              <span v-if="item.generate_mode"> · {{ item.generate_mode }}</span>
              <span v-if="item.first_frame"> · 首帧已挂</span>
              <span v-if="item.last_frame"> · 尾帧已挂</span>
            </div>

            <!-- 任务状态：轮询中转圈，完成打勾，失败可重跑 -->
            <div v-if="stateOf(item.id)" class="state-row">
              <span class="state" :class="stateOf(item.id)">
                <span v-if="stateOf(item.id) === 'polling'" class="spinner" />
                <span v-else-if="stateOf(item.id) === 'done' || stateOf(item.id) === 'collected'">✓</span>
                {{ stateText(item.id) }}
                <template v-if="stateOf(item.id) === 'polling' && progressOf(item.id)">
                  · {{ progressOf(item.id) }}%
                </template>
              </span>
              <button
                v-if="canRetry(item.id)"
                class="ghost tiny"
                :disabled="video.videoBusy.value"
                @click="retry(item)"
              >
                重跑
              </button>
              <button
                v-if="stateOf(item.id) === 'submitted' || stateOf(item.id) === 'polling'"
                class="ghost tiny"
                :disabled="video.videoBusy.value"
                @click="video.collectOne(novel, video.jobOf(item.id)!.job_id)"
              >
                收尾取回
              </button>
            </div>
            <p v-if="alertOf(item.id)" class="warn-line">⚠ {{ alertOf(item.id) }}</p>

            <!-- 已出片：播放器 + 版本切换 -->
            <div v-if="versionsOf(item.id).length" class="versions">
              <video
                v-if="video.currentVideo(item.id)"
                class="player"
                controls
                preload="metadata"
                :src="videoFileUrl(novel, video.currentVideo(item.id)!.path)"
              />
              <div class="version-chips">
                <button
                  v-for="ver in versionsOf(item.id)"
                  :key="ver.id"
                  class="chip"
                  :class="{ on: ver.selected }"
                  :disabled="video.videoBusy.value"
                  @click="video.pickVideo(ver, novel)"
                >
                  v{{ ver.version }}
                </button>
                <button
                  v-if="video.currentVideo(item.id)"
                  class="chip ghost"
                  @click="video.showSidecar(video.currentVideo(item.id)!)"
                >
                  档案
                </button>
              </div>
            </div>

            <div class="item-actions">
              <button :disabled="video.videoLoading.value" @click="openProduction(item)">
                {{ versionsOf(item.id).length ? "重新出片" : "投产" }}
              </button>
            </div>
          </div>
        </div>

        <!-- 右：正文 / 档案 -->
        <div class="video-side">
          <template v-if="editing">
            <p class="section-title">编辑正文（状态会置为「已编辑」）</p>
            <textarea v-model="draftText" class="body-input" rows="24" :disabled="saving" />
            <div class="side-actions">
              <button :disabled="saving" @click="saveBody">{{ saving ? "保存中…" : "保存" }}</button>
              <button class="ghost" :disabled="saving" @click="editing = false; draftText = detail?.body ?? ''">
                取消
              </button>
            </div>
          </template>
          <template v-else>
            <p class="section-title">正文（唯一事实源）</p>
            <pre class="body-view">{{ detail?.body }}</pre>
          </template>

          <template v-if="video.videoSidecar.value">
            <p class="section-title">技术档案</p>
            <pre class="body-view small">{{ JSON.stringify(video.videoSidecar.value, null, 2) }}</pre>
          </template>
        </div>
      </div>

      <!-- 确认抽屉：算账不花钱，确认才提交 -->
      <div v-if="video.videoPreview.value" class="confirm-box">
        <div class="confirm-head">
          <b>确认投产 · {{ video.videoPreview.value.entry_id }}</b>
          <!-- 章节必须显示：同号条目跨章重号，用户光看 id 分不清在投哪一章的片（B-16） -->
          <span class="tag chapter">{{ video.videoPreview.value.chapter }}</span>
          <span class="muted small">
            {{ video.videoPreview.value.provider }} / {{ video.videoPreview.value.model }}
          </span>
        </div>
        <div class="confirm-grid">
          <div>
            <span class="muted small">时长</span>
            <div class="dur-row">
              <input
                class="dur-input"
                type="number"
                :min="video.videoPreview.value.duration_bounds[0]"
                :max="video.videoPreview.value.duration_bounds[1]"
                :value="video.videoPreview.value.duration"
                :disabled="video.videoBusy.value"
                @change="
                  video.changeDuration(
                    video.videoPreview.value!.entry_id,
                    Number(($event.target as HTMLInputElement).value),
                    { novel: props.novel, chapter: props.chapter },
                  )
                "
              />
              <span class="muted small">
                秒（{{ video.videoPreview.value.duration_bounds[0] }}–{{
                  video.videoPreview.value.duration_bounds[1]
                }}，整数）
              </span>
            </div>
          </div>
          <div>
            <span class="muted small">计费</span>
            <div>{{ video.videoPreview.value.billing_unit === "second" ? "按秒" : "按条" }}</div>
          </div>
          <div>
            <span class="muted small">预估成本</span>
            <div>{{ video.videoPreview.value.cost_estimate ?? "未配置单价" }}</div>
          </div>
          <div>
            <span class="muted small">今日额度</span>
            <div>
              已用 {{ video.videoPreview.value.quota.seconds }}s
              <template v-if="video.videoPreview.value.quota.quota">
                / {{ video.videoPreview.value.quota.quota }}s
              </template>
              <template v-else>（不限）</template>
            </div>
          </div>
        </div>

        <p v-if="video.videoPreview.value.cached" class="cache-line">
          同参数已有成片 v{{ video.videoPreview.value.cached.version }}，提交会直接命中缓存，不再扣费。
        </p>
        <p
          v-for="(item, i) in video.videoPreview.value.blocking"
          :key="i"
          class="block-box"
        >
          {{ item }}
        </p>

        <div class="confirm-actions">
          <button
            :disabled="
              video.videoBusy.value || video.videoPreview.value.blocking.length > 0
            "
            @click="confirmProduction"
          >
            {{ video.videoBusy.value ? "提交中…" : "确认并出片（扣费）" }}
          </button>
          <button class="ghost" :disabled="video.videoBusy.value" @click="video.closeVideo()">
            取消
          </button>
          <span class="muted small">{{ video.videoStep.value }}</span>
        </div>
        <div v-if="video.videoBusy.value && video.videoProgress.value" class="bar">
          <div class="bar-fill" :style="{ width: `${video.videoProgress.value}%` }" />
        </div>
        <p class="muted small hint">
          确认码绑定当前指纹（正文 + 时长 + 画幅 + 参考素材）；改任何一项都要重新预览。
          未确认绝不提交，确认后才扣费。
        </p>
      </div>
    </section>
  </div>
</template>

<style scoped>
/* 本组件是独立子树：父页面的 scoped 样式跨不过组件边界，必须自带完整定义。 */
.drawer-mask.video-mask {
  position: fixed;
  inset: 0;
  z-index: 92;
  display: flex;
  justify-content: center;
  align-items: center;
  background: rgba(0, 0, 0, 0.66);
  backdrop-filter: blur(2px);
}
.drawer.video-drawer {
  width: min(1240px, 95vw);
  height: min(90vh, 940px);
  min-height: 580px;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  padding: 20px 24px 22px;
  border-radius: 16px;
  overflow: hidden;
  background: var(--bg);
  color: var(--fg);
  box-shadow: 0 16px 56px rgba(0, 0, 0, 0.5);
}
.drawer.video-drawer button {
  padding: 7px 15px;
  font-size: 13px;
  font-family: inherit;
  border: 1px solid transparent;
  border-radius: 8px;
  background: var(--accent);
  color: var(--accent-contrast);
  cursor: pointer;
}
.drawer.video-drawer button:disabled { opacity: 0.45; cursor: default; }
.drawer.video-drawer button.ghost {
  background: var(--bg);
  color: var(--accent);
  border-color: var(--accent-border);
}
.drawer.video-drawer button.tiny { padding: 3px 9px; font-size: 12px; }
.drawer-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.head-actions { display: flex; gap: 8px; }
.video-body {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.85fr);
  gap: 20px;
  margin-top: 12px;
}
.video-list,
.video-side { min-height: 0; overflow-y: auto; padding-right: 4px; }
.section-title { font-size: 13px; font-weight: 600; margin: 0 0 10px; }
.item-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px 12px;
  margin-bottom: 10px;
  background: var(--bg-subtle);
}
.item-card.active { border-color: var(--accent); }
.item-card.alert { border-color: var(--danger-border); background: var(--danger-soft); }
.item-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
.tag {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--tag-bg);
  color: var(--fg-secondary);
}
.tag.draft { background: var(--tag-bg); }
.tag.edited { background: var(--accent-soft); color: var(--accent); }
.tag.approved { background: var(--success-soft); color: var(--success); }
.tag.kind { background: var(--accent-soft); color: var(--accent); }
.tag.chapter { background: var(--warning-soft); color: var(--warning); }
.item-meta { margin: 6px 0; }
.state-row { display: flex; align-items: center; gap: 8px; margin: 6px 0; flex-wrap: wrap; }
.state { font-size: 12px; display: inline-flex; align-items: center; gap: 5px; }
.state.done, .state.collected { color: var(--success); }
.state.failed { color: var(--danger); }
.state.polling, .state.submitted { color: var(--accent); }
.spinner {
  width: 10px; height: 10px; border-radius: 50%;
  border: 2px solid var(--accent-border); border-top-color: var(--accent);
  animation: spin 0.8s linear infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }
.versions { margin: 8px 0; }
.player {
  display: block; width: 100%; max-height: 260px;
  background: #000; border-radius: 10px;
}
.version-chips { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; }
.chip {
  padding: 2px 10px !important;
  font-size: 12px !important;
  border-radius: 999px !important;
  background: var(--tag-bg) !important;
  color: var(--fg-secondary) !important;
  border: 1px solid var(--border) !important;
}
.chip.on { background: var(--accent) !important; color: var(--accent-contrast) !important; }
.item-actions { margin-top: 8px; }
.body-input {
  width: 100%; box-sizing: border-box; resize: vertical;
  padding: 10px; border-radius: 8px; border: 1px solid var(--border);
  background: var(--bg-inset); color: var(--fg);
  font-size: 12px; font-family: ui-monospace, Menlo, monospace; line-height: 1.65;
}
.body-input:focus { outline: none; border-color: var(--accent); }
.body-view {
  padding: 10px; margin: 0 0 12px;
  background: var(--bg-inset); border-radius: 8px;
  font-size: 12px; line-height: 1.7; white-space: pre-wrap; word-break: break-word;
  max-height: 46vh; overflow: auto;
}
.side-actions { display: flex; gap: 8px; margin-top: 8px; }
.confirm-box {
  margin-top: 12px; padding: 12px 14px;
  border: 1px solid var(--accent-border); border-radius: 12px;
  background: var(--accent-soft);
}
.confirm-head { display: flex; align-items: baseline; gap: 10px; margin-bottom: 8px; }
.confirm-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
  gap: 10px; font-size: 13px;
}
.dur-row { display: flex; align-items: center; gap: 6px; }
.dur-input {
  width: 64px; padding: 3px 6px; border-radius: 6px;
  border: 1px solid var(--border); background: var(--bg); color: var(--fg); font-size: 13px;
}
.cache-line { color: var(--success); font-size: 12px; margin: 8px 0 0; }
.confirm-actions { display: flex; align-items: center; gap: 10px; margin-top: 10px; flex-wrap: wrap; }
.bar { height: 4px; margin-top: 8px; border-radius: 999px; background: var(--bg-hover); overflow: hidden; }
.bar-fill { height: 100%; background: var(--accent); transition: width 0.3s ease; }
.empty-box { padding: 24px; border: 1px dashed var(--border); border-radius: 12px; }
.llm-toggle { display: flex; align-items: center; gap: 8px; font-size: 12px; margin: 12px 0; }
.block-box { color: var(--danger); font-size: 12px; margin: 6px 0 0; }
.warn-line { color: var(--warning); font-size: 12px; margin: 4px 0; }
.hint { margin: 8px 0 0; }
.pad { padding: 16px 0; }
.muted { color: var(--fg-muted); }
.small { font-size: 12px; }

@media (max-width: 980px) {
  .drawer.video-drawer { width: 96vw; height: 94vh; min-height: 0; }
  .video-body { grid-template-columns: 1fr; }
  .body-view { max-height: 24vh; }
}
</style>
