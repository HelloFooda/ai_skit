<script setup lang="ts">
/**
 * 出图确认弹窗（文生图 / 重新文生图）：算账结果 + 确认码 + 确认按钮，居中弹层。
 *
 * ## 为什么是弹窗，不是内联块
 *
 * 早先确认区是详情右栏底部的一块内联区域：点了「文生图」以后，算账结果出现在版本条
 * 下面——而版本条本身已经把右栏撑得很长，用户点完按钮屏幕上什么都没变，得往下滚才
 * 找得到「确认并生成」。**花钱的动作不能藏在滚动条后面**。
 *
 * 现在和图生图（`RefineDrawer`）一样走居中弹窗：左看这一版会出什么（当前版 + 版本条），
 * 右看账（厂商/画幅/成本/额度/阻塞项）与确认码，确认按钮钉在弹窗底部——无论内容多长
 * 都在视口里，不会跑丢。
 *
 * ## 与图生图的分工
 *
 * - 图生图：以旧图为参考 + 追加描述，先融合正文（`RefineDrawer`），再落到本弹窗确认。
 * - 文生图：只吃当前正文，不绑参考图——所以这里没有参考图预览，左栏展示的是
 *   「已有的版本」与「这次会新增一版」的关系。
 *
 * 状态与请求都在 `useAssetMedia`，本组件只负责展示与转发。
 */
import { computed } from "vue";
import { mediaFileUrl, type MediaImageRecord, type MediaPreview } from "./api";

const props = withDefaults(
  defineProps<{
    novel: string;
    preview: MediaPreview | null;
    loading: boolean;
    busy: boolean;
    error: string;
    step: string;
    /** 该条目当前选用版（左栏大图） */
    current: MediaImageRecord | null;
    /** 该条目已出全部版本，只读展示 */
    versions?: MediaImageRecord[];
  }>(),
  { versions: () => [] },
);

const emit = defineEmits<{ confirm: []; repreview: []; close: [] }>();

/** 本次是「图生图」还是「文生图」：看预览里有没有绑参考图 */
const isRefine = computed(() => Boolean(props.preview?.reference_image_id));

const title = computed(() => {
  if (!props.preview) return "出图";
  return isRefine.value ? "图生图确认" : "文生图确认";
});

const canConfirm = computed(
  () => Boolean(props.preview) && !props.busy && !props.preview!.blocking.length,
);

/**
 * 提交失败过吗？只有失败后「重新算一次账」才有意义：
 * 确认码可能已被核销（`submitted=true` 后端会记账并作废），额度也可能刚被别处用掉，
 * 这时必须重新 preview 才拿得到新码。正常打开时账刚算过，那个按钮纯属冗余。
 */
const failed = computed(() => Boolean(props.error) && !props.busy);

/**
 * 底部提示按状态切换：只在「现在该干什么」时说话。
 *
 * 正常状态**返回空串**，`<span class="foot-note">` 用 `v-if` 收起。
 * 原来这里写的是「确认才扣费；关掉弹窗不会提交任何请求。」——这类产品自证式文案
 * （连同左栏那句「只用提示词正文出图，不绑定参考图；旧版保留，新图会作为 vN 加入版本条。」）
 * 属于同一个界面里已经反复出现过的说明，每开一次弹窗就再念一遍，只会稀释真正需要注意的
 * 信息：阻塞项、水印警告、失败原因。**别为了「说明完整」把它们加回来**——用户要的是
 * 确认前一眼看到「能不能提交、花多少」，不是再读一遍产品说明书。
 *
 * 保留下来的两个分支都是在讲**此刻该做什么**，不是复述产品行为，所以留着：
 * 提交中别关窗、失败后去拿新码。
 */
const footNote = computed(() => {
  if (props.busy) return "正在提交，别关窗口。";
  if (failed.value) {
    return "提交失败：确认码可能已失效，点「重新算一次账」拿新码再确认。";
  }
  return "";
});
</script>

<template>
  <div class="drawer-mask media-confirm-mask" @click.self="!busy && emit('close')">
    <section class="media-confirm" role="dialog" aria-modal="true" :aria-label="title">
      <header class="confirm-head">
        <div class="head-main">
          <b>{{ title }}</b>
          <span class="muted small"> · {{ preview?.title || "设定图" }}</span>
          <span v-if="preview" class="mono small muted"> {{ preview.img_id }}</span>
        </div>
        <div class="head-side">
          <span class="kind" :class="isRefine ? 'refine' : 'text'">
            {{ isRefine ? "图生图" : "文生图" }}
          </span>
          <button class="ghost" :disabled="busy" @click="emit('close')">关闭</button>
        </div>
      </header>

      <p v-if="loading" class="muted small">正在算账…</p>

      <div class="confirm-body">
        <!-- 左：这一版会出什么（当前版 + 版本关系），文生图不绑参考图 -->
        <div class="confirm-col">
          <p class="section-title">已有版本 · {{ versions.length }} 版</p>
          <button
            v-if="current"
            class="hero"
            :title="`v${current.version} · ${current.provider} · ${current.created_at}`"
            @click="$emit('close')"
          >
            <!-- 角标要贴在**图**上，不是贴在容器上：容器为吃满高度会比图高，
                 绝对定位挂在容器上会让角标浮在空白里、跟图脱开。 -->
            <span class="hero-frame">
              <img :src="mediaFileUrl(novel, current.path)" :alt="`当前版 v${current.version}`" />
              <span class="hero-tag">v{{ current.version }} · 当前版</span>
            </span>
          </button>
          <p v-else class="empty">还没有设定图。确认后会生成第一版。</p>

          <div v-if="versions.length" class="version-strip">
            <div
              v-for="image in versions"
              :key="image.id"
              class="version-cell"
              :class="{ active: image.selected }"
              :title="`v${image.version} · ${image.provider} · ${image.created_at}`"
            >
              <img :src="mediaFileUrl(novel, image.path)" :alt="`v${image.version}`" />
              <span class="version-tag">v{{ image.version }}</span>
            </div>
          </div>

          <!--
            只在图生图时说明「参考图是哪一版」——那是**这一次请求**的绑定关系，
            用户需要核对。文生图分支原本还有一句「只用提示词正文出图，不绑定参考图；
            旧版保留，新图会作为 vN 加入版本条。」：它描述的是产品行为，不是这次要做的
            决定，左栏「已有版本 · N 版」和版本条已经把「旧版保留、新图往后排」画出来了。
            这类自证式文案删掉，别再补回来。
          -->
          <p v-if="isRefine && preview?.reference_image" class="muted small hint">
            参考图：v{{ preview.reference_image.label?.split(":v")[1] || "已选" }} ·
            以图生图方式重出，旧版保留。
          </p>
        </div>

        <!-- 右：账与确认码 -->
        <div class="confirm-col">
          <template v-if="preview">
            <div v-if="preview.blocking.length" class="block-box">
              <b>现在不能提交：</b>
              <ul>
                <li v-for="(reason, i) in preview.blocking" :key="i">{{ reason }}</li>
              </ul>
            </div>
            <p v-for="(warn, i) in preview.warnings" :key="`w${i}`" class="warn-line">
              ⚠ {{ warn }}
            </p>
            <div v-if="preview.cached" class="cache-box">
              同参数已有成品（v{{ preview.cached.version }}），确认后不会重复扣费。
            </div>
            <p v-if="preview.prompt_stale" class="warn-line">
              ⚠ 提示词在上次出图后改过，当前图不代表最新提示词。
            </p>

            <dl class="facts">
              <dt>厂商 / 模型</dt>
              <dd>{{ preview.provider }} · {{ preview.model || "（默认）" }}</dd>
              <dt>画幅</dt>
              <dd>{{ preview.size }} · {{ preview.ratio }} · 1 张</dd>
              <dt>提示词</dt>
              <dd>{{ preview.prompt_chars }} 字</dd>
              <dt>预估成本</dt>
              <dd>
                <template v-if="preview.cost_estimate !== null">{{ preview.cost_estimate }}</template>
                <template v-else>未配置（MEDIA_COST_PER_IMAGE）</template>
              </dd>
              <dt>今日额度</dt>
              <dd>
                <template v-if="preview.quota.quota">
                  已提交 {{ preview.quota.submitted }} / {{ preview.quota.quota }}
                </template>
                <template v-else>不限（已提交 {{ preview.quota.submitted }} 次）</template>
              </dd>
              <dt>付费开关</dt>
              <dd>
                <span :class="preview.allow_paid ? 'on' : 'off'">
                  {{ preview.allow_paid ? "已开启（会真实计费）" : "已关闭（只允许离线 fixture）" }}
                </span>
              </dd>
            </dl>

            <div class="confirm-box">
              <p class="muted small">确认码绑定当前指纹；改了提示词或任何参数就会失效。</p>
              <code class="confirm-code">{{ preview.confirmation }}</code>
            </div>
          </template>
          <p v-else-if="!loading" class="muted small">还没有算账结果。</p>

          <p v-if="error" class="err">{{ error }}</p>
          <p v-if="step" class="notice">{{ step }}</p>
        </div>
      </div>

      <!--
        底部动作条：主按钮**固定在右下角**，与图生图窗同一位置。
        两个窗是同一件事的前后两步，主按钮若一个在左、一个在右，切换时手要跟着换位置；
        统一到右下角之后，「下一步」永远在同一个点上。
        按钮文案统一叫「生成」——「确认并生成」「确认（复用已有）」把「确认」这个内部
        流程词摆在了主按钮上，用户要做的是「出这张图」，不是「确认一个确认码」。
      -->
      <footer class="confirm-foot">
        <!-- 空串时不渲染：正常状态下不摆一句「确认才扣费」占着位置（见 footNote 注释） -->
        <span v-if="footNote" class="muted small foot-note">{{ footNote }}</span>
        <!--
          「重新算一次账」只在**提交失败后**才出现。
          弹窗打开时账已经算过了，正常情况下再点一次是纯冗余——用户不知道它跟
          「关闭后再点一次按钮」有什么区别，只能猜。而失败之后它才有不可替代的
          作用：确认码可能已被核销（`submitted=true` 时后端记账并作废），额度可能
          刚被别处用掉，必须重新 preview 才拿得到新码。
        -->
        <button
          v-if="failed"
          class="ghost"
          :disabled="busy || loading"
          @click="emit('repreview')"
        >
          重新算一次账
        </button>
        <button
          class="primary"
          :disabled="!canConfirm"
          @click="emit('confirm')"
        >
          {{
            busy
              ? "生成中…"
              : preview?.cached
                ? "生成（复用已有）"
                : "生成"
          }}
        </button>
      </footer>
    </section>
  </div>
</template>

<style scoped>
/* 独立子树：父页面的 .drawer-mask / button 都是 scoped 样式，跨边界不会命中，
   必须自带完整定义，否则遮罩透明、按钮没样式。 */
.drawer-mask.media-confirm-mask {
  position: fixed;
  inset: 0;
  z-index: 92;
  display: flex;
  justify-content: center;
  align-items: center;
  background: rgba(0, 0, 0, 0.66);
  backdrop-filter: blur(2px);
}
/*
 * 与 RefineDrawer 同一套**固定尺寸**：宽度 / 高度 / 圆角 / 内边距逐字相同。
 * ⚠️ 两个窗固定同尺寸，改一处必须改另一处（`RefineDrawer.vue` 的 `.drawer.refine-drawer`）。
 *
 * 这里走过一个来回：先是固定 880px 高（两个窗一大一小），改成高度随内容自适应（内容少的
 * 一边底下空出小半屏），最后用户拍板要**两个窗完全一样大**。既然一样大，就只能是固定
 * 高度——自适应永远让短的那一边空着，而「尺寸一致」本身就是用户的诉求。
 * 空出来的高度由左栏大图吃掉（见 `.hero`），不是留白。
 */
.media-confirm {
  width: min(1120px, 94vw);
  height: min(88vh, 900px);
  max-height: min(88vh, 900px);
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  padding: 22px 26px 22px;
  border-radius: 16px;
  overflow: hidden;
  background: var(--bg);
  color: var(--fg);
  box-shadow: 0 16px 56px rgba(0, 0, 0, 0.5);
}
.confirm-head {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.head-main { display: flex; align-items: baseline; gap: 4px; min-width: 0; }
.head-main b { font-size: 15px; }
.head-side { display: flex; align-items: center; gap: 10px; }
.kind {
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 999px;
  white-space: nowrap;
}
.kind.text { background: var(--accent-soft); color: var(--accent); }
.kind.refine { background: var(--warning-soft); color: var(--warning); }

.confirm-body {
  flex: 1 1 auto;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 0.92fr) minmax(0, 1.08fr);
  /* 行高钉死在可用高度内：auto 行会被内容撑高并顶穿 footer，`minmax(0, 1fr)` 保证
     超出部分走本块的 `overflow: auto`，底部按钮永远在视口里 */
  grid-template-rows: minmax(0, 1fr);
  gap: 22px;
  margin-top: 14px;
  overflow: auto;
}
/* min-height: 0 是收缩链的一环：不给它，左栏大图的 `flex: 1 1 auto` 撑不住，
   内容一多整列就会被顶出弹窗而不是让图缩小 */
.confirm-col { min-width: 0; min-height: 0; display: flex; flex-direction: column; }
.section-title { font-size: 13px; font-weight: 600; margin: 0 0 10px; }

/*
 * 大图吃掉左栏剩余高度。
 *
 * 弹窗是固定高度（与图生图窗同尺寸），文生图的右栏账比图生图短，剩下的高度必须由
 * 左栏大图接住，否则底部空出一块。`flex: 1 1 auto` + `min-height: 0` 让它可伸缩，
 * 配合 `.hero-frame` / `img { max-height: 100% }`，图片按 16:9 居中、上下留白。
 *
 * 但容器**不画底色**（`transparent`）：16:9 的图塞进高容器，`contain` 上下会留出两条
 * 色带，比留白更难看——那是上一轮踩过的坑，加底色就会出现「框里还有个框」。留白就是
 * 弹窗本身的留白。
 */
.hero {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  padding: 0;
  border: none;
  border-radius: 12px;
  overflow: hidden;
  background: transparent;
  cursor: pointer;
}
/* 内层只包住图片本身，角标相对它定位；容器负责吃满高度并居中它 */
.hero-frame {
  position: relative;
  display: block;
  max-width: 100%;
  max-height: 100%;
  line-height: 0;
}
.hero img {
  display: block;
  max-width: 100%;
  max-height: 100%;
  width: auto;
  height: auto;
  object-fit: contain;
  background: transparent;
}
.hero-tag {
  position: absolute;
  right: 8px;
  bottom: 8px;
  font-size: 11px;
  padding: 3px 7px;
  border-radius: 6px;
  background: var(--accent);
  color: var(--accent-contrast);
}
.empty {
  flex: 1 1 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 26px 12px;
  text-align: center;
  border: 1px dashed var(--border);
  border-radius: 12px;
  color: var(--fg-muted);
  font-size: 12.5px;
}

/* 版本条与说明不参与伸缩：弹性收缩会把 78px 缩略图压扁、把两行说明压成一行
   （`flex: none` 后由 `.hero` 独自承担「吃掉剩余高度」这件事） */
.version-strip {
  flex: none;
  display: flex;
  gap: 8px;
  overflow-x: auto;
  padding: 10px 0 4px;
}
.version-cell {
  position: relative;
  flex: none;
  width: 78px;
  height: 78px;
  border-radius: 9px;
  overflow: hidden;
  border: 2px solid transparent;
  background: var(--bg-inset);
}
.version-cell img { width: 100%; height: 100%; object-fit: cover; display: block; }
.version-cell.active { border-color: var(--accent); }
.version-tag {
  position: absolute;
  left: 3px;
  bottom: 3px;
  font-size: 10px;
  padding: 1px 4px;
  border-radius: 4px;
  background: rgba(0, 0, 0, 0.6);
  color: #fff;
}
.hint { flex: none; margin: 10px 0 0; line-height: 1.65; }

.facts {
  display: grid;
  grid-template-columns: 92px 1fr;
  gap: 6px 10px;
  font-size: 12.5px;
  margin: 0 0 14px;
}
.facts dt { color: var(--fg-muted); }
.facts dd { margin: 0; word-break: break-word; }
.facts .on { color: var(--danger-soft-fg); font-weight: 600; }
.facts .off { color: var(--success); }

.block-box {
  background: var(--danger-soft);
  color: var(--danger-soft-fg);
  border-radius: 8px;
  padding: 9px 12px;
  font-size: 12.5px;
  line-height: 1.6;
  margin: 0 0 10px;
}
.block-box ul { margin: 6px 0 0; padding-left: 18px; }
.warn-line {
  background: var(--warning-soft);
  color: var(--warning);
  border-radius: 8px;
  padding: 8px 11px;
  font-size: 12.5px;
  line-height: 1.6;
  margin: 0 0 8px;
}
.cache-box {
  background: var(--accent-soft);
  border-radius: 8px;
  padding: 8px 11px;
  font-size: 12.5px;
  line-height: 1.6;
  margin: 0 0 8px;
}
.confirm-box { background: var(--bg-subtle); border-radius: 10px; padding: 11px 13px; }
.confirm-box p { margin: 0 0 7px; }
.confirm-code {
  display: block;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12.5px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 7px 9px;
  word-break: break-all;
  user-select: all;
}
.err { color: var(--danger); font-size: 12.5px; margin: 8px 0 0; }
.notice {
  background: var(--accent-soft);
  color: var(--accent);
  border-radius: 8px;
  padding: 8px 11px;
  font-size: 12.5px;
  margin: 8px 0 0;
}

/*
 * 底部动作条：主按钮钉在**右下角**，与图生图窗（RefineDrawer 的 `.drawer-actions`）同位置。
 * 两个窗是同一件事的前后两步，主按钮若一个在左、一个在右，切换时手要跟着换位置。
 * `justify-content: flex-end` 是必须的：只有一行按钮时，光靠「左侧元素 margin-right: auto」
 * 把按钮顶到右边是不成立的——左侧没元素时它就在最左边（这里踩过，实测按钮在左下角）。
 * 提示文字用 `margin-right: auto` 推到左端，其余元素（含主按钮）一起靠右。
 */
.confirm-foot {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
}
.foot-note { margin-right: auto; }
button {
  padding: 8px 16px;
  font-size: 13px;
  font-family: inherit;
  border: 1px solid transparent;
  border-radius: 8px;
  background: var(--bg-subtle);
  color: var(--fg);
  cursor: pointer;
}
button:disabled { opacity: 0.45; cursor: default; }
button.primary { background: var(--accent); color: var(--accent-contrast); }
button.ghost { background: var(--bg); color: var(--accent); border-color: var(--accent-border); }

.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.small { font-size: 12px; }
.muted { color: var(--fg-muted); }

/*
 * 窄屏回退：单列堆叠后左右栏并排关系没了，固定高度必须一起放开到 94vh，
 * 否则 88vh 里塞一列图 + 一列账会把 footer 挤出视口（`footer` 是 `flex: none`
 * 钉在底部的，内容区 `.confirm-body` 自己内滚，所以只要窗高 ≤ 视口高就一定能看到按钮）。
 */
@media (max-width: 880px) {
  .media-confirm { width: 96vw; height: 94vh; max-height: 94vh; padding: 16px 16px 14px; }
  /* 单列堆叠后左右两栏变成上下两行，行高交回内容（`auto`），
     由 `.confirm-body` 自己内滚——footer 仍钉在弹窗底部 */
  .confirm-body { grid-template-columns: minmax(0, 1fr); grid-template-rows: none; }
  .hero { flex: none; }
  .hero img { height: auto; max-height: 30vh; }
  .foot-note { display: none; }
}
</style>
