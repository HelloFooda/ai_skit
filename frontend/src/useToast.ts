/**
 * 全局轻量反馈（toast 泡泡）：一闪而过，不参与布局。
 *
 * ## 为什么需要它
 *
 * 早先「已复制…」这类反馈走的是**页面内联的 notice 条**，插在文档流里：一出现就把
 * 下面的正文顶下去、消失又弹回来。读长文时每复制一次就抖一下，比没有反馈更烦。
 * 复制成功、保存成功、删除成功这类消息的共同点是「看到了就够」——不需要停留、
 * 不需要操作，所以它们应该浮在页面上方，而不是挤进内容里。
 *
 * ## 边界：不是所有提示都该变成泡泡
 *
 * - **错误信息不进来**：接口报错要能停下来读完、要能复制原因去查，内联的 `.err`
 *   / `.block-line` 保持原样。
 * - **需要照着做事的回告不进来**：删除回告里的 `trash_path`（用户要照着去磁盘找回）、
 *   「已保存为『已编辑』，重跑生成不会再覆盖这条」（说明状态语义），这类留在原位。
 *
 * ## 去重策略：单例 + 重置计时
 *
 * 全局只有一个泡泡。连续触发时不排队、不叠加——直接用新文案覆盖旧的并重置计时器，
 * 否则连点三次复制会在屏幕上叠三层同样的字。视觉上「同一个位置换了一句话」比
 * 「三条一模一样的话往下堆」清楚得多。同一句文案再触发时只延长停留时间，不重播动画
 * （连续点复制时反复闪一下反而更吵）。
 */
import { readonly, ref } from "vue";

/** 泡泡停留时长：够看清一句短句，又不会赖在屏幕上挡内容 */
const DEFAULT_DURATION = 1800;

const message = ref("");

let timer: number | undefined;

function clearTimer() {
  if (timer !== undefined) {
    window.clearTimeout(timer);
    timer = undefined;
  }
}

/**
 * 弹一条泡泡。传空串等于立刻收起（给「复制失败 → 稍后清空」这类调用留口子）。
 */
export function showToast(text: string, duration = DEFAULT_DURATION) {
  clearTimer();
  const trimmed = String(text || "").trim();
  if (!trimmed) {
    message.value = "";
    return;
  }
  message.value = trimmed;
  timer = window.setTimeout(() => {
    message.value = "";
    timer = undefined;
  }, duration);
}

/** 收起当前泡泡（切视图、关面板时用，避免上一页的消息飘到下一页） */
export function hideToast() {
  clearTimer();
  message.value = "";
}

export function useToast() {
  return { message: readonly(message), showToast, hideToast };
}
