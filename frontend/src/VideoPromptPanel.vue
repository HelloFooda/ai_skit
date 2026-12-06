<script setup lang="ts">
/**
 * 章节页内的「出片」面板（S6 → S7）：MOTION/GROUP 列表、逐条投产、播放器与版本切换。
 *
 * ## 为什么是内联栏，不再是弹框
 *
 * 出片时要对着《分镜》核对这一条拍的是什么（镜号、时长、生成方式），弹框会把分镜整个
 * 盖住，用户只能在「看正文」和「点投产」之间反复关开。所以这块做成章节页的右侧栏，
 * 与《分镜》《角色站位》同屏：章节页负责三块区域的栅格与滚动（整页不滚、各自
 * `min-height: 0` 内滚），本组件只管自己这一栏——高度由父级给定，列表在内部滚动。
 *
 * ## 与图片提示词的关系
 *
 * 图片是「一个资产条目 → 一张图」，视频是「一个 MOTION/GROUP → 一条片」。所以这里以
 * **章节**为单位组织（正文在 `章节/<章节>/视频提示词.md`），列表里的每条都能独立
 * 预览、确认、出片，互不影响——这正是「失败分片单独重跑」的界面表达。
 *
 * ## 定位必须带 novel + chapter
 *
 * `MOTION-EP001-001` / `GROUP-EP001-01` 是**章内编号**，跨章、跨书都会重号（B-16）。
 * 本组件的每个请求都把 `novel` + `chapter` 一起送出去，绝不只传 entry_id。
 *
 * ## 正文不在这一栏（连只读也不放）
 *
 * 「编辑正文 / 保存 / 取消」那套已经删掉：编辑统一由左区「视频提示词」页签做
 * （那里有全文编辑器与未保存保护）。随后「正文（只读）」折叠块也一并删掉——
 * 全文就在同一屏左边，右边再摆一份同样的字是重复，用户还得猜哪份是当前版本。
 * 右栏只留：编译 / 条目列表 / 逐条投产 / 播放器与版本切换 / 技术档案。
 *
 * 反过来，左区保存成功后父级递增 `refresh`，本组件重取索引——正文一改，该条的
 * 出片确认码就失效，右栏不能还挂着旧的条目与时长。
 *
 * 状态与请求由 useVideoProduction 持有，本组件只负责展示与转发。
 */
import { computed, onBeforeUnmount, ref, watch } from "vue";
import {
  compileVideoPrompts,
  listVideoPrompts,
  videoFileUrl,
  type MediaVideoRecord,
  type VideoPromptEntry,
  type VideoPromptItem,
} from "./api";
import {
  VIDEO_STATE_LABEL,
  isRetryable,
  useVideoProduction,
} from "./useVideoProduction";

const props = withDefaults(
  defineProps<{
    novel: string;
    chapter: string;
    episode?: string;
    /** 本章有没有《分镜.md》；没有就禁用编译（S6 的输入是分镜） */
    hasStoryboard?: boolean;
    /**
     * 父级递增即重取。
     *
     * 来源：左区「视频提示词」页签保存成功（编辑统一在左区）。正文一改，该条的
     * 出片确认码就失效、`items[]` 也会被后端重解析，右栏必须跟着刷新。
     */
    refresh?: number;
  }>(),
  { episode: "EP001", hasStoryboard: true },
);
const emit = defineEmits<{
  notify: [message: string];
  /**
   * 本章《视频提示词.md》的正文被改动（编译落盘 / 保存编辑）。
   *
   * 章节页左区「视频提示词」页签读的是同一份文档，必须跟着重取，否则左边停在旧全文上。
   * 这里给**语义事件**而不是让父级去猜 `notify` 的文案：文案是给人看的，改一个字
   * （「已编译…」→「编译完成…」）就会让刷新悄悄失效，且没有任何报错。
   */
  saved: [];
}>();

const notify = (message: string) => emit("notify", message);
const video = useVideoProduction(notify);

/** 本章的视频提示词索引（清单里的 video_prompts[] 一条） */
const entry = ref<VideoPromptEntry | null>(null);
const loading = ref(false);
const error = ref("");
const sidecarOpen = ref(false);
/** 当前展开的条目（MOTION/GROUP 的 id） */
const activeItem = ref("");

const items = computed<VideoPromptItem[]>(() => entry.value?.items ?? []);
/**
 * 可独立投产的条目 = 全部 GROUP + 未被任何 GROUP 吸收的 MOTION。
 *
 * **被组吸收的 MOTION 不能单独投产**（碎片镜 < 4s 时 `video_service.preview` 会
 * 直接拒绝并指出它属于哪个组）。它们仍要显示——正文里逐镜都有，读的时候要能对上；
 * 但**计数与时长只能算投产条目**，否则同一段戏会被算两遍：实测本章 19 条索引里
 * 有 7 条 MOTION 已被两个 GROUP 吸收，全部相加 115s，而真正要出的只有 85s。
 *
 * 这段口径原先在左区「视频提示词」页签里，2026-12-05 条目表整体搬到本栏时一起搬过来。
 */
const produceItems = computed(() =>
  items.value.filter((item) => item.kind === "GROUP" || !item.group_id),
);
const motionCount = computed(
  () => produceItems.value.filter((i) => i.kind === "MOTION").length,
);
const groupCount = computed(() => produceItems.value.filter((i) => i.kind === "GROUP").length);
/** 全章要出的总时长：只按投产条目算，不含被组吸收的成员 */
const totalSeconds = computed(() =>
  produceItems.value.reduce((sum, item) => sum + (Number(item.duration) || 0), 0),
);
const compiling = ref(false);
/** 编译时是否走 LLM：默认走（正文更像人写的），离线回归可关 */
const useLlm = ref(true);

/**
 * 已出片 / 待投产的条数，给标题一行概览（不必展开列表就知道进度）。
 *
 * 分母是**投产条目**，不是 `items`：被 GROUP 吸收的碎片镜永远不会有自己的成片，
 * 算进去会让「已出完片」永远不成立（与后端 `_chapter_video_progress` 同一口径）。
 */
const doneCount = computed(
  () => produceItems.value.filter((item) => video.videosOf(item.id).length > 0).length,
);
const pendingCount = computed(() => produceItems.value.length - doneCount.value);

/** 把 useVideoProduction 的 ref 收成 computed，模板里不用满屏 `.value` */
const preview = computed(() => video.videoPreview.value);
const previewLoading = computed(() => video.videoLoading.value);
const busy = computed(() => video.videoBusy.value);
const videoError = computed(() => video.videoError.value);
const step = computed(() => video.videoStep.value);
const progress = computed(() => video.videoProgress.value);
const sidecar = computed(() => video.videoSidecar.value);

const statusLabel: Record<string, string> = {
  draft: "草稿",
  edited: "已编辑",
};

/**
 * 本章出片完成度：**全部投产条目都有成片**才算完成。
 *
 * 这是取代「定稿」的判据——原先要点一下「定稿」按钮才算完，但那只是人工声明，
 * 与有没有真的出片无关。现在按事实算：`produceItems` 是本章该投产的条目，
 * 逐条看 `videosOf(id)` 有没有片（碎片镜随组投产，不计入分母）。
 */
const videosComplete = computed(
  () => produceItems.value.length > 0 && doneCount.value >= produceItems.value.length,
);

/**
 * S6 编译：从本章定稿分镜生成《视频提示词.md》。
 *
 * 这是投产的起点——投产的正文必须来自这份文档，不接受临时拼的提示词，
 * 否则「这条片按什么出的」无从回溯。draft 会被覆盖重跑，edited 不碰主文件。
 */
async function compile() {
  if (compiling.value) return;
  compiling.value = true;
  error.value = "";
  try {
    const result = await compileVideoPrompts({
      novel_title: props.novel,
      chapter_title: props.chapter,
      episode: props.episode,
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
    emit("saved");
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    compiling.value = false;
  }
}

async function load() {
  if (!props.novel || !props.chapter) return;
  loading.value = true;
  error.value = "";
  try {
    // 后端直接返回章节级索引数组（不是 {video_prompts: []} 包装）
    const listing = await listVideoPrompts(props.novel);
    const found = listing.find((item) => item.chapter === props.chapter) ?? null;
    entry.value = found;
    await video.loadVideos(props.novel);
    await video.loadJobs(props.novel);
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
}

/**
 * 切章必须把本组件的局部状态清干净。
 *
 * 最要命的是确认区：上一章算好的 `videoPreview` 若留在屏幕上，用户看着「第一章」的
 * 确认框却以为在投当前这章。`confirmVideo` 虽然用后端回告的 novel/chapter 定位
 * （不会串章），但"界面上挂着一个别的章的确认码"本身就是误导，必须关掉。
 * 正文预览同理：它属于上一份文档，留着会让用户对着别的章的正文核对投产。
 */
function resetLocalState() {
  activeItem.value = "";
  sidecarOpen.value = false;
  error.value = "";
  if (!video.videoBusy.value) video.closeVideo();
}

watch(
  () => [props.novel, props.chapter, props.refresh ?? 0] as const,
  ([novel, chapter], prev) => {
    const changedChapter = !prev || prev[0] !== novel || prev[1] !== chapter;
    // 换章才清局部状态（确认区、展开态）；同章刷新只重取数据，不能把用户
    // 正在看的确认区关掉——左区保存一次就打断投产核对，比不刷新更烦。
    if (changedChapter) resetLocalState();
    void load();
  },
  { immediate: true },
);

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

/** 打开确认区：先算账（不花钱）。必须带章节，否则会串到同号的他章条目（P-1/P-8）。 */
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

function changeDuration(value: string) {
  const next = Number(value);
  if (!preview.value || !Number.isFinite(next)) return;
  void video.changeDuration(preview.value.entry_id, next, {
    novel: props.novel,
    chapter: props.chapter,
  });
}
</script>

<template>
  <section class="produce" aria-label="出片">
    <header class="produce-head">
      <div class="produce-title">
        <b>出片</b>
        <span v-if="entry" class="tag" :class="{ done: videosComplete }">
          {{ videosComplete ? "已出完片" : statusLabel[entry.status] ?? entry.status }}
        </span>
        <span v-if="entry" class="muted small">
          · {{ produceItems.length }} 条投产<template v-if="produceItems.length">
            （已出 {{ doneCount }}<template v-if="pendingCount"> · 待投 {{ pendingCount }}</template
            >）</template
          ><template v-if="totalSeconds"> · 合计 {{ totalSeconds }}s</template>
        </span>
      </div>
      <div class="head-actions">
        <button
          v-if="entry"
          class="ghost tiny"
          :disabled="compiling || !hasStoryboard"
          :title="
            hasStoryboard
              ? '用当前《分镜.md》重编译本章视频提示词（草稿会被覆盖，已编辑不碰）'
              : '本章没有分镜，无法编译'
          "
          @click="compile"
        >
          {{ compiling ? "编译中…" : "重新编译" }}
        </button>
      </div>
    </header>

    <p class="hint">
      一条任务 = 一个 MOTION / GROUP；预览 → 确认 → 提交，确认码绑定指纹，未确认不提交。
    </p>

    <p v-if="error" class="block-line">{{ error }}</p>
    <p v-if="videoError" class="block-line">{{ videoError }}</p>

    <div v-if="loading" class="muted small pad">加载中…</div>

    <!-- 本章还没有视频提示词：S6 没跑过 -->
    <div v-else-if="!entry" class="empty-box">
      <p><b>本章还没有《视频提示词.md》</b></p>
      <p class="muted small">
        投产的正文必须来自它，不接受临时拼的提示词——否则「这条片按什么出的」无从回溯。
        从本章分镜编译一份（S6），编译完就能在下面逐条出片。
      </p>
      <p v-if="!hasStoryboard" class="block-line">本章没有《分镜.md》，先回生成页出分镜。</p>
      <label class="llm-toggle">
        <input v-model="useLlm" type="checkbox" :disabled="compiling" />
        走 LLM 补动态化展开（关掉则只做确定性编译，零调用、便于回归）
      </label>
      <button :disabled="compiling || !hasStoryboard" @click="compile">
        {{ compiling ? "编译中…" : "编译本章视频提示词" }}
      </button>
    </div>

    <template v-else>
      <!--
        投产条目表：本栏**开头**的整理视图。
        条目 / 类型 / 时长 / 分镜号 / 生成方式 / 分组一张表看全，下面再逐条卡片投产。
        这张表原先在左区「视频提示词」页签里（那里现在只放正文）——同一屏两张表
        没意义，而投产时恰恰要对着这张表核镜号与时长，所以归到投产这一栏。
        被 GROUP 吸收的碎片镜灰显：读得到、能对上正文，但不计入投产条目。
      -->
      <section class="overview" aria-label="投产条目一览">
        <div class="overview-head">
          <p class="section-title">投产条目</p>
          <span class="muted small">
            {{ produceItems.length }} 条
            <template v-if="motionCount"> · MOTION {{ motionCount }}</template>
            <template v-if="groupCount"> · GROUP {{ groupCount }}</template>
            <template v-if="totalSeconds"> · 合计 {{ totalSeconds }}s</template>
            <template v-if="items.length > produceItems.length">
              （另有 {{ items.length - produceItems.length }} 条碎片镜随组投产）
            </template>
          </span>
        </div>
        <table v-if="items.length" class="ov-table">
          <thead>
            <tr>
              <th scope="col">条目</th>
              <th scope="col">类型</th>
              <th scope="col" class="num">时长</th>
              <th scope="col">分镜</th>
              <th scope="col">生成方式</th>
              <th scope="col">分组</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="item in items"
              :key="item.id"
              :class="{ absorbed: item.kind === 'MOTION' && !!item.group_id }"
            >
              <td class="mono">{{ item.id }}</td>
              <td><span class="tag kind">{{ item.kind }}</span></td>
              <td class="num">{{ item.duration }}s</td>
              <td class="muted">{{ item.shot_ref || "—" }}</td>
              <td class="muted">{{ item.generate_mode || "—" }}</td>
              <td class="mono muted">{{ item.group_id || "—" }}</td>
            </tr>
          </tbody>
        </table>
        <p v-else class="muted small">索引里没有条目，正文可能未通过机检。</p>
      </section>

      <div class="produce-body">
        <p class="section-title">逐条投产</p>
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
              :disabled="busy"
              @click="retry(item)"
            >
              重跑
            </button>
            <button
              v-if="stateOf(item.id) === 'submitted' || stateOf(item.id) === 'polling'"
              class="ghost tiny"
              :disabled="busy"
              @click="video.collectOne(novel, video.jobOf(item.id)!.job_id)"
            >
              收尾取回
            </button>
          </div>
          <p v-if="alertOf(item.id)" class="warn-line">⚠ {{ alertOf(item.id) }}</p>

          <!-- 已出片：播放器 + 版本切换（旧版不删，随时可退） -->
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
                :disabled="busy"
                :title="`选用 v${ver.version}`"
                @click="video.pickVideo(ver, novel)"
              >
                v{{ ver.version }}
              </button>
              <button
                v-if="video.currentVideo(item.id)"
                class="chip ghost"
                @click="sidecarOpen = true; video.showSidecar(video.currentVideo(item.id)!)"
              >
                档案
              </button>
            </div>
          </div>

          <div class="item-actions">
            <button
              :disabled="previewLoading || busy"
              :title="`预览 ${item.id} 的出片参数与确认码（不扣费）`"
              @click="openProduction(item)"
            >
              {{ versionsOf(item.id).length ? "重新出片" : "投产" }}
            </button>
          </div>
        </div>

        <!--
          **这里不放正文预览（连只读也不放）**：全文就在左区「视频提示词」页签里，
          同一份文档在右边再摆一份纯属重复——用户要核对「这条片按什么出的」，
          左区就在同一屏，还带编辑与未保存保护。早先保留「正文（只读）」折叠块，
          结果是同一屏两份同样的字，哪份是当前版本要靠猜。右栏只留条目、确认区与技术档案。
        -->

        <!-- 技术档案：指纹 / seed / 远端任务号 -->
        <div v-if="sidecar" class="body-section">
          <button class="body-toggle" :aria-expanded="sidecarOpen" @click="sidecarOpen = !sidecarOpen">
            <span class="caret" :class="{ closed: !sidecarOpen }" aria-hidden="true">▾</span>
            技术档案
          </button>
          <pre v-if="sidecarOpen" class="body-view small">{{ JSON.stringify(sidecar, null, 2) }}</pre>
        </div>
      </div>
    </template>

    <!-- 确认区：算账不花钱，确认才提交。钉在栏底，滚动列表时不会跑丢 -->
    <div v-if="preview || previewLoading" class="confirm" role="region" aria-label="出片确认">
      <div class="confirm-head">
        <b>确认投产 · {{ preview?.entry_id }}</b>
        <!-- 章节必须显示：同号条目跨章重号，用户光看 id 分不清在投哪一章的片（B-16） -->
        <span class="tag chapter">{{ preview?.chapter || chapter }}</span>
      </div>
      <p v-if="previewLoading" class="muted small">正在算账…</p>
      <template v-if="preview">
        <p class="muted small">
          {{ preview.provider }} / {{ preview.model }} · {{ preview.ratio }} ·
          {{ preview.billing_unit === "second" ? "按秒计费" : "按条计费" }}
        </p>
        <div class="confirm-grid">
          <label class="dur-row">
            <span class="muted small">时长</span>
            <input
              class="dur-input"
              type="number"
              :min="preview.duration_bounds[0]"
              :max="preview.duration_bounds[1]"
              :value="preview.duration"
              :disabled="busy"
              aria-label="出片时长（秒）"
              @change="changeDuration(($event.target as HTMLInputElement).value)"
            />
            <span class="muted small">
              秒（{{ preview.duration_bounds[0] }}–{{ preview.duration_bounds[1] }}，整数）
            </span>
          </label>
          <div>
            <span class="muted small">预估成本</span>
            <div>{{ preview.cost_estimate ?? "未配置单价" }}</div>
          </div>
          <div>
            <span class="muted small">今日额度</span>
            <div>
              已用 {{ preview.quota.seconds }}s<template v-if="preview.quota.quota">
                / {{ preview.quota.quota }}s</template
              ><template v-else>（不限）</template>
            </div>
          </div>
        </div>
        <p v-if="preview.cached" class="cache-line">
          同参数已有成片 v{{ preview.cached.version }}，提交会直接命中缓存，不再扣费。
        </p>
        <p v-for="(reason, i) in preview.blocking" :key="i" class="block-line">{{ reason }}</p>
        <div class="confirm-actions">
          <button :disabled="busy || preview.blocking.length > 0" @click="confirmProduction">
            {{ busy ? "提交中…" : "确认并出片（扣费）" }}
          </button>
          <button class="ghost" :disabled="busy" @click="video.closeVideo()">取消</button>
        </div>
        <div v-if="busy && progress" class="bar">
          <div class="bar-fill" :style="{ width: `${progress}%` }" />
        </div>
        <p class="muted small hint">{{ step }}</p>
      </template>
    </div>
  </section>
</template>

<style scoped>
/*
 * 本组件是独立子树：父页面的 scoped 样式跨不过组件边界，必须自带完整定义。
 * 高度由父级（章节页右侧栏）给定：`flex: 1 1 auto` + `min-height: 0`，
 * 内部列表自己滚——整页不滚这条硬约束靠这里配合父级的栅格行高成立。
 */
.produce {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
  padding: 12px 14px 14px;
  color: var(--fg);
}
.produce-head {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.produce-title { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.produce-title b { font-size: 14px; }
.head-actions { display: flex; gap: 6px; flex-wrap: wrap; }

.produce button {
  padding: 7px 14px;
  font-size: 13px;
  font-family: inherit;
  border: 1px solid transparent;
  border-radius: 8px;
  background: var(--accent);
  color: var(--accent-contrast);
  cursor: pointer;
}
.produce button:disabled { opacity: 0.45; cursor: default; }
.produce button.ghost {
  background: var(--bg);
  color: var(--accent);
  border-color: var(--accent-border);
}
.produce button.tiny { padding: 4px 10px; font-size: 12px; }

.hint {
  flex: none;
  margin: 8px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--fg-muted);
}

/* 列表区：唯一的滚动容器 */
.produce-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  margin-top: 10px;
  padding-right: 4px;
}
.section-title { font-size: 13px; font-weight: 600; margin: 0 0 8px; }
/* 投产条目一览：本栏开头的整理视图，按内容高、最多占列表区一半，超出自己滚 */
.overview { flex: none; margin: 0 0 12px; }
.overview-head { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.overview-head .section-title { margin: 0 0 6px; }
.ov-table {
  width: 100%;
  max-height: 30vh;
  overflow-y: auto;
  display: block;
  border-collapse: collapse;
  font-size: 12px;
}
.ov-table thead,
.ov-table tbody { display: table; width: 100%; table-layout: fixed; }
.ov-table th,
.ov-table td {
  text-align: left;
  padding: 4px 6px;
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ov-table th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--bg);
  color: var(--fg-muted);
  font-weight: 600;
}
.ov-table td.num,
.ov-table th.num { text-align: right; }
/* 随组投产的碎片镜：读得到，但不计入「投产条目」——灰掉，不用隐藏 */
.ov-table tr.absorbed td { opacity: 0.55; }
.item-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 9px 11px;
  margin-bottom: 9px;
  background: var(--bg-subtle);
}
.item-card.active { border-color: var(--accent); }
.item-card.alert { border-color: var(--danger-border); background: var(--danger-soft); }
.item-head { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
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
.tag.done { background: var(--success-soft); color: var(--success); }
.tag.kind { background: var(--accent-soft); color: var(--accent); }
.tag.chapter { background: var(--warning-soft); color: var(--warning); }
.item-meta { margin: 5px 0; }
.state-row { display: flex; align-items: center; gap: 8px; margin: 5px 0; flex-wrap: wrap; }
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
.versions { margin: 7px 0; }
.player {
  display: block; width: 100%; max-height: 210px;
  background: #000; border-radius: 10px;
}
.version-chips { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 7px; }
.chip {
  padding: 2px 10px !important;
  font-size: 12px !important;
  border-radius: 999px !important;
  background: var(--tag-bg) !important;
  color: var(--fg-secondary) !important;
  border: 1px solid var(--border) !important;
}
.chip.on { background: var(--accent) !important; color: var(--accent-contrast) !important; }
.item-actions { margin-top: 7px; }

.body-section { margin-top: 14px; border-top: 1px solid var(--border); padding-top: 10px; }
.body-toggle {
  width: 100%;
  display: flex;
  align-items: baseline;
  gap: 6px;
  padding: 4px 0 !important;
  background: transparent !important;
  color: var(--fg) !important;
  border: none !important;
  font-size: 13px !important;
  font-weight: 600;
  text-align: left;
}
.caret {
  display: inline-block; font-size: 11px; color: var(--fg-muted);
  transition: transform 0.12s ease;
}
.caret.closed { transform: rotate(-90deg); }
.body-view {
  padding: 10px; margin: 8px 0 0;
  background: var(--bg-inset); border-radius: 8px;
  font-size: 12px; line-height: 1.7; white-space: pre-wrap; word-break: break-word;
  max-height: 40vh; overflow: auto;
}
.body-view.small { font-size: 11.5px; }

/* 确认区：钉在栏底，不随列表滚动 */
.confirm {
  flex: none;
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid var(--accent-border);
  border-radius: 12px;
  background: var(--accent-soft);
  max-height: 52%;
  overflow-y: auto;
}
.confirm-head { display: flex; align-items: baseline; gap: 8px; margin-bottom: 6px; flex-wrap: wrap; }
.confirm-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
  gap: 8px; font-size: 13px; margin-top: 6px;
}
.dur-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.dur-input {
  width: 62px; padding: 3px 6px; border-radius: 6px;
  border: 1px solid var(--border); background: var(--bg); color: var(--fg); font-size: 13px;
}
.cache-line { color: var(--success); font-size: 12px; margin: 7px 0 0; }
.confirm-actions { display: flex; align-items: center; gap: 8px; margin-top: 9px; flex-wrap: wrap; }
.bar { height: 4px; margin-top: 8px; border-radius: 999px; background: var(--bg-hover); overflow: hidden; }
.bar-fill { height: 100%; background: var(--accent); transition: width 0.3s ease; }
.empty-box { padding: 16px; border: 1px dashed var(--border); border-radius: 12px; margin-top: 10px; }
.empty-box p { margin: 0 0 8px; line-height: 1.7; }
.llm-toggle { display: flex; align-items: center; gap: 8px; font-size: 12px; margin: 10px 0; }
.block-line {
  color: var(--danger); font-size: 12px; line-height: 1.65;
  background: var(--danger-soft); border-radius: 8px;
  padding: 7px 10px; margin: 7px 0;
}
.warn-line { color: var(--warning); font-size: 12px; margin: 4px 0; }
.pad { padding: 16px 0; }
.muted { color: var(--fg-muted); }
.small { font-size: 12px; }

/* 窄屏：与章节页的页签断点同值（1240px），此时这一栏独占整宽 */
@media (max-width: 1240px) {
  .produce { padding: 10px 12px 12px; }
  .player { max-height: 240px; }
  .confirm { max-height: 46vh; }
}
</style>
