/**
 * 出片（S7 视频投产）的共享逻辑：资产库章节页与视频提示词面板共用同一套
 * 预览 → 确认 → 提交 → 轮询 → 选版流程，确保确认码 / 付费闸门 / 额度熔断 / 资损告警
 * 只有一份实现。只管状态与请求，不碰各页面自己的列表与抽屉开合。
 *
 * 与 `useAssetMedia` 的关系：闸门语义完全一样，但视频多了三个东西——
 * ① 轮询中间态（`polling`，要显示进度而不是干等）；② `collected` 终态（远端先算完，
 * 事后取回）；③ 资损告警（`alerts`，`/jobs` 标红）。所以单独一份，不硬塞进图片那套。
 */
import { ref } from "vue";
import {
  collectVideo,
  generateVideoStream,
  getVideoSidecar,
  listVideoJobs,
  listVideos,
  previewVideo,
  selectVideo,
  type MediaVideoJob,
  type MediaVideoPreview,
  type MediaVideoRecord,
  type ProgressEvent,
  type VideoAlert,
} from "./api";

/** 任务状态的展示口径：文案 + 图标语义，三处（列表/抽屉/详情）共用一份 */
export const VIDEO_STATE_LABEL: Record<string, string> = {
  planned: "待确认",
  confirmed: "已确认",
  submitted: "已提交",
  polling: "轮询中",
  done: "已完成",
  collected: "已收集",
  failed: "失败",
};

/** 能直接重跑的终态：失败可重跑；done/collected 想重出要换参数（新账） */
export function isRetryable(state: string): boolean {
  return state === "failed";
}

export function useVideoProduction(notify?: (message: string) => void) {
  /** entry_id → 该条目已出的全部版本；首屏一次性读回，避免逐条请求 */
  const videosByEntry = ref<Record<string, MediaVideoRecord[]>>({});
  /** 确认抽屉：预览回告（算账不花钱），用户点确认才提交 */
  const videoPreview = ref<MediaVideoPreview | null>(null);
  const videoLoading = ref(false);
  const videoBusy = ref(false);
  const videoError = ref("");
  const videoStep = ref("");
  const videoProgress = ref(0);
  const videoSidecar = ref<Record<string, unknown> | null>(null);
  const lightbox = ref<MediaVideoRecord | null>(null);

  /** 任务列表与资损告警：轮询中要能刷新，告警要能标红 */
  const videoJobs = ref<MediaVideoJob[]>([]);
  const videoAlerts = ref<VideoAlert[]>([]);
  const videoCounts = ref<Record<string, number>>({});
  const videoQuota = ref<MediaVideoPreview["quota"] | null>(null);

  /** 本次投产绑定的参考素材；preview / generate 都靠它算同一指纹 */
  const activeDuration = ref<number | null>(null);
  const activeFirstFrame = ref("");
  const activeLastFrame = ref("");
  const activeAudio = ref("");

  /** 清单里的条目 → 该条目已出的片；一条目可有多版，selected 是当前版 */
  function videosOf(entryId: string): MediaVideoRecord[] {
    return videosByEntry.value[entryId] ?? [];
  }

  function currentVideo(entryId: string): MediaVideoRecord | null {
    const list = videosOf(entryId);
    return list.find((item) => item.selected) ?? list[list.length - 1] ?? null;
  }

  function jobOf(entryId: string): MediaVideoJob | null {
    return videoJobs.value.find((job) => job.entry_id === entryId) ?? null;
  }

  async function loadVideos(novel: string) {
    if (!novel) return;
    try {
      const data = await listVideos(novel);
      const buckets: Record<string, MediaVideoRecord[]> = {};
      for (const video of data.videos) {
        (buckets[video.entry_id] ??= []).push(video);
      }
      for (const key of Object.keys(buckets)) {
        buckets[key].sort((a, b) => a.version - b.version);
      }
      videosByEntry.value = buckets;
    } catch {
      // 片库索引读失败不该拖垮资产主体：静默降级为「没有片」。
      videosByEntry.value = {};
    }
  }

  /** 读任务状态与告警。轮询期间前端按固定间隔调它，直到没有 polling 任务。 */
  async function loadJobs(novel: string): Promise<boolean> {
    if (!novel) return false;
    try {
      const data = await listVideoJobs(novel);
      videoJobs.value = data.jobs;
      videoAlerts.value = data.alerts;
      videoCounts.value = data.counts;
      videoQuota.value = data.quota;
      // 还有在跑的任务 → 调用方继续轮询
      return data.jobs.some((job) => job.state === "polling" || job.state === "submitted");
    } catch {
      return false;
    }
  }

  /** 打开确认抽屉：先算账（不花钱），把指纹、确认码、阻塞项、额度都摆出来 */
  /**
   * 打开确认抽屉：先算账（不花钱）。
   *
   * `novel` + `chapter` 必须带（P-1/P-8）：`MOTION-...` / `GROUP-...` 是**章内编号**，
   * 第1章和第2章都有 `MOTION-EP001-001`。只传 entry_id 时后端会按全局扫描取第一个命中，
   * 于是在第2章点投产会拿到第1章的正文与时长、产物还落进第1章目录。
   */
  async function openVideo(
    entryId: string,
    options: { novel: string; chapter: string; duration?: number },
  ) {
    videoPreview.value = null;
    videoError.value = "";
    videoStep.value = "";
    videoProgress.value = 0;
    videoSidecar.value = null;
    videoLoading.value = true;
    try {
      videoPreview.value = await previewVideo(entryId, {
        novel: options.novel,
        chapter: options.chapter,
        duration: options.duration ?? activeDuration.value,
        first_frame_id: activeFirstFrame.value,
        last_frame_id: activeLastFrame.value,
        reference_audio: activeAudio.value,
      });
      activeDuration.value = videoPreview.value.duration;
    } catch (e: unknown) {
      videoError.value = e instanceof Error ? e.message : String(e);
    } finally {
      videoLoading.value = false;
    }
  }

  /** 改时长 = 新指纹 = 新账：重新预览拿新确认码，旧码自然失效 */
  async function changeDuration(
    entryId: string,
    duration: number,
    scope: { novel: string; chapter: string },
  ) {
    activeDuration.value = duration;
    await openVideo(entryId, { ...scope, duration });
  }

  /**
   * 确认后提交：SSE 逐轮回推进度，落盘后显示成片。
   *
   * 定位信息一律取自 `videoPreview`（后端回告的 novel/chapter），不接受调用方另传——
   * 确认码与定位必须指向同一份文档，否则就回到 P-1 那个"拿错章正文"的坑。
   * 参数 `novel` 只用于出片后刷新列表。
   */
  async function confirmVideo(novel: string) {
    const preview = videoPreview.value;
    if (!preview || videoBusy.value) return;
    videoBusy.value = true;
    videoError.value = "";
    videoStep.value = "提交中…";
    videoProgress.value = 0;
    try {
      await generateVideoStream(preview.entry_id, preview.confirmation, {
        // 用 preview 回告的 novel/chapter，不用调用方另传：确认码与定位必须指向同一份文档
        novel: preview.novel,
        chapter: preview.chapter,
        onProgress: (event: ProgressEvent & { progress?: number }) => {
          videoStep.value = event.text;
          if (typeof event.progress === "number") videoProgress.value = event.progress;
        },
        onMedia: (video) => {
          const list = videosByEntry.value[video.entry_id] ?? [];
          videosByEntry.value = {
            ...videosByEntry.value,
            [video.entry_id]: [...list.filter((i) => i.id !== video.id), video].sort(
              (a, b) => a.version - b.version,
            ),
          };
        },
        onDone: (payload) => {
          videoProgress.value = 100;
          videoStep.value = payload.cached ? "命中已有成片，未重复提交" : "完成";
          notify?.(payload.cached ? "同参数已有成片，未重复扣费" : "出片完成，旧版本保留可回退");
          // 收尾再拉一次，确保 selected 标记与任务状态一致
          void loadVideos(novel);
          void loadJobs(novel);
          setTimeout(() => {
            videoPreview.value = null;
            videoStep.value = "";
            videoProgress.value = 0;
          }, 900);
        },
        onError: (message) => {
          videoError.value = message;
          videoStep.value = "";
          videoProgress.value = 0;
          // 失败也要刷新任务：failed 状态要能在列表里显示并可重跑
          void loadJobs(novel);
        },
      });
    } catch (e: unknown) {
      videoError.value = e instanceof Error ? e.message : String(e);
      videoStep.value = "";
      videoProgress.value = 0;
    } finally {
      videoBusy.value = false;
    }
  }

  /**
   * 收尾取回：远端已算完但本地没落盘（断线 / 刷新 / 进程重启）时用。
   * 只取不回提，绝不重复计费；落 `collected` 而非 `done`。
   */
  async function collectOne(novel: string, jobId: string) {
    videoError.value = "";
    try {
      const outcome = await collectVideo(novel, jobId);
      if (outcome.collected) {
        notify?.("已取回远端成片（未重复计费）");
      } else {
        notify?.(outcome.reason || "已有本地产物，未重复收集");
      }
      await loadVideos(novel);
      await loadJobs(novel);
    } catch (e: unknown) {
      videoError.value = e instanceof Error ? e.message : String(e);
    }
  }

  /**
   * 失败分片单独重跑：只重走该条的 preview → confirm，不影响其他条。
   * 刻意不复用旧确认码——重跑意味着再花一次钱，必须重新让人确认。
   */
  async function retryOne(
    entryId: string,
    scope: { novel: string; chapter: string },
  ) {
    activeDuration.value = null;
    await openVideo(entryId, scope);
  }

  /**
   * 切回某一版：同条目其它版本自动取消选用，旧片不删。
   * 三处 selected 标记必须一起改——预览抽屉 / 详情画廊 / 大图各自读不同的副本，
   * 只 reload 列表会让当前选中框看起来"点了没反应"。
   */
  async function pickVideo(video: MediaVideoRecord, novel: string) {
    try {
      await selectVideo(video.id);
      const mark = (item: MediaVideoRecord) => ({
        ...item,
        selected: item.id === video.id,
      });
      videosByEntry.value = {
        ...videosByEntry.value,
        [video.entry_id]: (videosByEntry.value[video.entry_id] ?? []).map(mark),
      };
      if (videoPreview.value?.entry_id === video.entry_id) {
        videoPreview.value = {
          ...videoPreview.value,
          videos: videoPreview.value.videos.map(mark),
        };
      }
      if (lightbox.value?.entry_id === video.entry_id) {
        lightbox.value = mark(lightbox.value);
      }
      await loadVideos(novel);
      notify?.(`已选用 v${video.version}`);
    } catch (e: unknown) {
      videoError.value = e instanceof Error ? e.message : String(e);
    }
  }

  async function showSidecar(video: MediaVideoRecord) {
    videoSidecar.value = null;
    try {
      videoSidecar.value = await getVideoSidecar(video.id);
    } catch (e: unknown) {
      videoError.value = e instanceof Error ? e.message : String(e);
    }
  }

  function closeVideo() {
    if (videoBusy.value) return;
    videoPreview.value = null;
    videoError.value = "";
    videoStep.value = "";
    videoProgress.value = 0;
    activeDuration.value = null;
    activeFirstFrame.value = "";
    activeLastFrame.value = "";
    activeAudio.value = "";
  }

  return {
    videosByEntry,
    videoPreview,
    videoLoading,
    videoBusy,
    videoError,
    videoStep,
    videoProgress,
    videoSidecar,
    lightbox,
    videoJobs,
    videoAlerts,
    videoCounts,
    videoQuota,
    activeDuration,
    activeFirstFrame,
    activeLastFrame,
    activeAudio,
    videosOf,
    currentVideo,
    jobOf,
    loadVideos,
    loadJobs,
    openVideo,
    changeDuration,
    confirmVideo,
    collectOne,
    retryOne,
    pickVideo,
    showSidecar,
    closeVideo,
  };
}
