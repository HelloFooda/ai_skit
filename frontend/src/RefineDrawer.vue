<script setup lang="ts">
/** 图生图弹窗：左看参考图、右写追加描述与 diff。
 *  状态与动作由 useAssetMedia 持有，本组件只负责展示与转发。
 *
 *  「图生图」的入口只有一个——条目行 / 详情页的「图生图」按钮，参考图取当前选中那版。
 *  版本条里的缩略图只负责选择，不再各挂一个按钮：一格一个按钮时，选版和动手是同一个
 *  位置，点错一格就是拿错参考图出一版废片（照样扣费）。 */
import { mediaFileUrl, type MediaImageRecord, type MediaRefineDraft } from "./api";

const props = defineProps<{
  novel: string;
  source: MediaImageRecord | null;
  addition: string;
  draft: MediaRefineDraft | null;
  loading: boolean;
  applying: boolean;
  error: string;
}>();

const emit = defineEmits<{
  close: [];
  "update:addition": [value: string];
  build: [];
  apply: [];
}>();
</script>

<template>
  <div v-if="source" class="drawer-mask refine-mask" @click.self="emit('close')">
    <section class="drawer refine-drawer">
      <div class="drawer-head">
        <div>
          <b>图生图 · 参考 v{{ source.version }} · {{ source.asset_name }}</b>
          <span class="muted small"> · 以这张图为参考重出</span>
        </div>
        <button class="ghost" :disabled="applying" @click="emit('close')">关闭</button>
      </div>

      <div class="refine-grid">
        <!-- 左：参考图占满，方便对照改哪里 -->
        <div class="refine-left">
          <p class="section-title">参考图 · v{{ source.version }}</p>
          <!-- 外框吃掉左栏剩余高度，图片按原始比例居中；外框不画底色，见 .source-frame 注释 -->
          <div class="source-frame">
            <img
              class="source-image"
              :src="mediaFileUrl(novel, source.path)"
              :alt="`参考图 v${source.version}`"
            />
          </div>
          <p class="muted small tips">
            参考图保留人物长相 / 风格 / 构图；分栏版式、连戏锁、画幅词由正文守。
            追加描述只写"想改什么"，不用重复原描述。
          </p>
        </div>

        <!-- 右：追加描述 → diff → 确认 -->
        <div class="refine-right" :class="{ 'has-draft': Boolean(draft) }">
          <label class="field-label" for="refine-addition">追加描述</label>
          <textarea
            id="refine-addition"
            class="refine-input"
            :value="addition"
            :disabled="loading || applying"
            placeholder="例：让他手里多拿一把半合的折扇，背景加一株竹"
            @input="emit('update:addition', ($event.target as HTMLTextAreaElement).value)"
          />

          <p v-if="error" class="block-box">{{ error }}</p>

          <template v-if="draft">
            <div class="diff-head">
              <b>正文改动预览</b>
              <span class="muted small"> · + 新增 / - 删除；版式与连戏锁不会动</span>
            </div>
            <pre class="diff-view"><code
              v-for="(line, i) in draft.diff"
              :key="i"
              :class="{
                add: line.startsWith('+') && !line.startsWith('+++'),
                del: line.startsWith('-') && !line.startsWith('---'),
                meta: line.startsWith('@@') || line.startsWith('---') || line.startsWith('+++'),
              }"
            >{{ line }}</code></pre>

            <div v-for="(warn, i) in draft.warnings" :key="i" class="warn-line">
              {{ warn }}
            </div>

            <div class="refine-meta muted small">
              补丁 {{ draft.patches.length }} 条 · LLM {{ draft.usage.total_tokens || 0 }} token ·
              {{ draft.prompt_version }}
            </div>
          </template>
        </div>
      </div>

      <!--
        底部动作条：**一颗按钮，钉在右下角**，与文生图确认窗同一位置。
        两个窗是同一件事的前后两步，主按钮若一个在左、一个在右，切换时手要跟着换位置。

        按钮动作按阶段切换，而不是并排两颗：
        - 没有草案时 = 「生成」（融合追加描述，只出草案，不落盘不扣费）
        - 有草案后   = 「写回正文，去确认出图」
        并排两颗会让「生成草案」和「写回」同时可见，用户很容易在没看 diff 时就点写回——
        写回会真的改提示词正文，是不可轻易撤销的动作。一颗按钮按阶段推进，下一步永远只有
        一个选择。文案统一叫「生成」，不再把「确认」这类内部流程词摆到主按钮上。
      -->
      <footer class="drawer-actions">
        <span v-if="error" class="muted small action-note">生成失败，见上方原因。</span>
        <span v-else-if="draft" class="muted small action-note">
          写回只改提示词正文，不出图、不扣费。
        </span>
        <button v-if="draft" class="ghost" :disabled="applying" @click="emit('close')">放弃</button>
        <button
          v-if="draft"
          :disabled="applying"
          @click="emit('apply')"
        >
          {{ applying ? "写回中…" : "写回正文，去确认出图" }}
        </button>
        <button
          v-else
          :disabled="loading || applying || !addition.trim()"
          @click="emit('build')"
        >
          {{ loading ? "生成中…" : "生成" }}
        </button>
      </footer>
    </section>
  </div>
</template>

<style scoped>
/* 本组件是独立子树：父页面的 .drawer-mask / .drawer / button 都是 scoped 样式，
   跨组件边界不会命中这里，必须自带完整定义，否则遮罩与面板都会透明、文字透出。 */
.drawer-mask.refine-mask {
  position: fixed;
  inset: 0;
  z-index: 90;
  display: flex;
  justify-content: center;
  align-items: center;
  background: rgba(0, 0, 0, 0.66);
  backdrop-filter: blur(2px);
}
/*
 * 与 MediaConfirmDialog 同一套**固定尺寸**：宽度 / 高度 / 圆角 / 内边距逐字相同。
 * ⚠️ 两个窗固定同尺寸，改一处必须改另一处（`MediaConfirmDialog.vue` 的 `.media-confirm`）。
 * 两个窗是同一件事的前后两步（图生图写完正文 → 出图确认），用户要求看起来完全一样大。
 * 高度固定后多出来的空间由左栏参考图吃掉（见 `.source-frame`），不留给空白。
 */
.drawer.refine-drawer {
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
.drawer.refine-drawer button {
  padding: 7px 15px;
  font-size: 13px;
  font-family: inherit;
  border: 1px solid transparent;
  border-radius: 8px;
  background: var(--accent);
  color: var(--accent-contrast);
  cursor: pointer;
}
.drawer.refine-drawer button:disabled { opacity: 0.45; cursor: default; }
.drawer.refine-drawer button.ghost {
  background: var(--bg);
  color: var(--accent);
  border-color: var(--accent-border);
}
.drawer-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.refine-grid {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 0.95fr) minmax(0, 1.05fr);
  /* 行高钉死在可用高度内：auto 行会被右栏 diff 撑高并顶穿弹窗（`.refine-drawer`
     是 `overflow: hidden`，顶穿即裁切，「写回正文」按钮会看不见），
     钉死之后两栏各自的 `overflow-y: auto` 才真正生效 */
  grid-template-rows: minmax(0, 1fr);
  gap: 24px;
  margin-top: 14px;
}
.refine-left,
.refine-right { min-height: 0; overflow-y: auto; padding-right: 4px; }
/* 左栏改成纵向 flex：标题与 tips 固定，中间那块参考图吃满剩余高度 */
.refine-left { display: flex; flex-direction: column; }
/*
 * 右栏同样改成纵向 flex：描述框吃掉剩余高度，而不是固定 `rows="5"` 的小方块。
 * 弹窗高度是固定的 880px，右栏少说也有 700px 可用——描述框却只给 110px，
 * 剩下的空间全空着，用户写长一点的改动描述就得在框里转圈。
 */
.refine-right { display: flex; flex-direction: column; }
.section-title { font-size: 13px; font-weight: 600; margin: 0 0 10px; }
/*
 * 参考图外框吃满左栏剩余高度（弹窗固定高度后，不接住就是一块空白）。
 *
 * 外框**不画底色**（`transparent`）：图是 16:9 的，塞进比它高的容器时 `object-fit: contain`
 * 会上下留出两条边——外框若带底色，就成了「框里还有个框」的色带（出图确认窗踩过同样的坑）。
 * 现在留白直接是弹窗背景。
 *
 * 必须 `contain` 不能 `cover`：设定图要看三区域分栏（上部 2/3、左主区 2/3、右子区、下部细节区），
 * 裁掉边缘等于看不出这次改的是哪一区。
 */
.source-frame {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  border-radius: 12px;
  overflow: hidden;
  background: transparent;
}
.source-image {
  display: block;
  max-width: 100%;
  max-height: 100%;
  width: auto;
  height: auto;
  object-fit: contain;
  border-radius: 12px;
}
.tips { flex: none; margin: 12px 0 0; line-height: 1.7; }
.field-label { flex: none; display: block; font-size: 13px; font-weight: 600; margin-bottom: 6px; }
/*
 * 描述框吃满右栏剩余高度：`flex: 1 1 auto` + `min-height` 下限。
 *
 * `resize: none` 与文生图确认窗同一个理由：它现在是 flex 项，手动拖出来的高度会被
 * flex 重新分配覆盖，把手拖了没反应比没有把手更糟。高度由布局自动给到，
 * 弹窗越高给得越多；内容超出就在框内滚。
 */
.refine-input {
  flex: 1 1 auto;
  min-height: 160px;
  width: 100%; box-sizing: border-box; resize: none; padding: 12px;
  border-radius: 8px; border: 1px solid var(--border);
  background: var(--bg-inset); color: var(--fg); font-size: 13px; font-family: inherit;
  line-height: 1.7;
}
.refine-input:focus { outline: none; border-color: var(--accent); }
/* 草案出现后描述框让出高度给 diff：仍保底 120px，不至于被挤成一条 */
.refine-right.has-draft .refine-input { flex: 0 0 auto; height: 120px; }
.diff-head { flex: none; margin-top: 14px; font-size: 13px; }
.diff-view {
  flex: 1 1 auto; min-height: 0; overflow: auto; padding: 10px; margin: 8px 0;
  background: var(--bg-inset); border-radius: 8px;
  font-size: 12px; line-height: 1.6; white-space: pre-wrap; word-break: break-word;
}
.diff-view code.add { color: var(--success); }
.diff-view code.del { color: var(--danger); }
.diff-view code.meta { color: var(--fg-muted); }
.refine-meta { flex: none; margin: 8px 0 0; }
/*
 * 底部动作条：主按钮钉在**右下角**，与文生图确认窗（`.confirm-foot`）同位置。
 * `justify-content: flex-end` 是必须的：只有一颗按钮时，光靠「左侧元素 margin-right: auto」
 * 把按钮顶到右边是不成立的——左侧没元素时它就在最左边（这里踩过，实测按钮在左下角）。
 * 提示文字用 `margin-right: auto` 推到左端，其余元素（含主按钮）一起靠右。
 */
.drawer-actions {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
}
.action-note { margin-right: auto; }
.block-box { color: var(--danger); }
.warn-line { color: var(--warning); font-size: 12px; margin: 4px 0; }
.muted { color: var(--fg-muted); }
.small { font-size: 12px; }

@media (max-width: 860px) {
  /* 窄屏同样固定 94vh：单列堆叠后内容变长，靠窗高 ≤ 视口高保证按钮不被挤出屏幕 */
  .drawer.refine-drawer { width: 96vw; height: 94vh; max-height: 94vh; }
  /* 单列堆叠后两栏变上下两行：行高交回内容，改由栅格整体内滚。
     不这么做的话行高被钉死、超出的右栏会被 `.refine-drawer` 的 `overflow: hidden`
     裁掉，「写回正文」按钮就点不到了 */
  .refine-grid { grid-template-columns: 1fr; grid-template-rows: none; gap: 14px; overflow-y: auto; }
  .refine-left,
  .refine-right { overflow: visible; }
  /* 单列时左栏没有「剩余高度」可分配，退回固定上限，避免图片把右栏文字挤下去 */
  .source-frame { flex: none; height: 30vh; }
}
</style>
