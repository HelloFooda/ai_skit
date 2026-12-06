<script setup lang="ts">
/**
 * toast 泡泡的唯一渲染点：整个应用挂一次（`AppShell.vue`）。
 *
 * ## 为什么不参与布局
 *
 * `position: fixed` + `pointer-events: none`：既不占文档流、也不吃点击。早先的
 * 内联 notice 插在内容里，出现/消失会把下面整块内容顶下去再弹回来，读长文时
 * 每复制一次抖一下。泡泡浮在底部居中，出现与消失对布局零影响。
 *
 * ## 为什么放底部居中
 *
 * 顶部是标题与操作按钮区、右侧是详情栏，都不该被盖。底部居中在视觉上离正文远、
 * 离「刚刚的操作」近，且不会挡住章节页底部的确认区（那里有扣费按钮，最不能挡）。
 *
 * ## 无障碍
 *
 * `role="status"` + `aria-live="polite"`：读屏会念出来但不打断当前朗读。
 * 泡泡本身不接收焦点（`pointer-events: none`），键盘用户不会被它抢走焦点。
 */
import { computed } from "vue";
import { useToast } from "./useToast";

const { message } = useToast();
const visible = computed(() => Boolean(message.value));
</script>

<template>
  <!--
    `<Transition>` 只做淡入淡出 + 轻微上浮，`prefers-reduced-motion` 下由 CSS 关掉位移。
    没有 Teleport：本组件挂在 AppShell 根上，而 AppShell 根是 `height: 100dvh` 的
    栅格容器，fixed 定位的泡泡以视口为包含块，不受栅格影响。
  -->
  <Transition name="toast">
    <div v-if="visible" class="toast" role="status" aria-live="polite">{{ message }}</div>
  </Transition>
</template>

<style scoped>
.toast {
  position: fixed;
  left: 50%;
  bottom: 32px;
  transform: translateX(-50%);
  z-index: 120;
  max-width: min(520px, 86vw);
  box-sizing: border-box;
  padding: 9px 16px;
  border-radius: 999px;
  background: var(--fg);
  color: var(--bg);
  font-size: 13px;
  line-height: 1.5;
  text-align: center;
  box-shadow: var(--drawer-shadow);
  /* 不吃点击：泡泡纯展示，浮在页面上也不能挡住下面的按钮 */
  pointer-events: none;
  white-space: pre-wrap;
  word-break: break-word;
}
/* 淡入淡出 + 轻微上浮。位移只有 6px：够让人注意到，又不会像弹窗那样抢注意力 */
.toast-enter-active,
.toast-leave-active {
  transition: opacity 0.18s ease, transform 0.18s ease;
}
.toast-enter-from,
.toast-leave-to {
  opacity: 0;
  transform: translateX(-50%) translateY(6px);
}
/* 尊重「减少动态效果」：只留透明度变化，去掉位移 */
@media (prefers-reduced-motion: reduce) {
  .toast-enter-active,
  .toast-leave-active {
    transition: opacity 0.18s ease;
  }
  .toast-enter-from,
  .toast-leave-to {
    transform: translateX(-50%);
  }
}
</style>
