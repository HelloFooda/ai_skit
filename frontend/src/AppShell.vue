<script setup lang="ts">
/**
 * 应用外壳：图标导航条 + 二级面板 + 主内容区，三栏铺满。
 *
 * ## 为什么单独抽一个组件
 *
 * 布局是纯结构，和业务状态无关。抽出来之后 `App.vue` 只管「当前是哪个视图」，
 * 各视图组件只管自己的内容，不用每个都实现一遍侧栏/主区的栅格。
 *
 * ## 零留白的实现
 *
 * `grid-template-columns: 56px 300px minmax(0, 1fr)`，全程没有 `max-width`。
 * 第三列用 `minmax(0, 1fr)` 而不是 `1fr`：grid 子项默认 `min-width: auto`，
 * 内容一宽（长路径、等宽代码块）就会把列撑出视口，出现横向滚动条。
 *
 * ## 为什么遮罩不能是栅格子元素
 *
 * `.side-mask` 若参与布局会占掉 `1fr` 那一列，把主区挤到未定义的第四列、
 * 宽度塌成 0（实测踩到：主区只剩 56px）。所以它必须 `position: fixed`
 * 且默认 `display: none`。
 */
import { computed, ref, watch } from "vue";
import ToastHost from "./ToastHost.vue";

interface RailItem {
  key: string;
  label: string;
  /** 角标数字，0 不显示 */
  badge?: number;
}

const props = withDefaults(
  defineProps<{
    /** 当前视图 key，决定图标高亮 */
    active: string;
    /** 二级面板标题 */
    sideTitle: string;
    /** 二级面板是否显示（某些视图不需要，比如回收站直接用主区） */
    sideVisible?: boolean;
    /** 导航项 */
    items?: RailItem[];
  }>(),
  { sideVisible: true, items: () => [] },
);

const emit = defineEmits<{ navigate: [view: string] }>();

const railItems = computed<RailItem[]>(() => props.items);

/** 窄屏（<1100px）下侧栏收成浮层 */
const sideOpen = ref(false);

/** 视图切换时自动收起浮层，避免遮罩挡住新视图 */
watch(
  () => props.active,
  () => {
    sideOpen.value = false;
  },
);
</script>

<template>
  <div class="shell" :class="{ 'no-side': !sideVisible }">
    <!-- 第一栏：图标导航 -->
    <nav class="rail" aria-label="主导航">
      <div class="rail-brand" aria-hidden="true">A</div>

      <button
        v-for="item in railItems"
        :key="item.key"
        class="rail-btn"
        :class="{ active: active === item.key }"
        :data-tip="item.label"
        :aria-label="item.label"
        :aria-current="active === item.key ? 'page' : undefined"
        @click="emit('navigate', item.key)"
      >
        <slot :name="`icon-${item.key}`" />
        <span v-if="item.badge" class="rail-badge">{{ item.badge }}</span>
      </button>

      <div class="rail-spacer"></div>
      <slot name="rail-foot" />
    </nav>

    <!-- 第二栏：二级面板 -->
    <aside v-if="sideVisible" class="side" :class="{ open: sideOpen }">
      <div class="side-head">
        <span class="side-title">{{ sideTitle }}</span>
        <span class="grow"></span>
        <slot name="side-head-actions" />
      </div>
      <div class="side-body">
        <slot name="side" />
      </div>
    </aside>

    <!-- 窄屏浮层遮罩：不参与 grid，见组件顶部注释 -->
    <div class="side-mask" :class="{ show: sideOpen }" @click="sideOpen = false"></div>

    <!-- 第三栏：主内容 -->
    <main class="main">
      <slot name="main" />
    </main>

    <!--
      全局 toast 泡泡：全应用只此一处。挂在外壳根上而不是各视图里，
      免得每个页面各写一份 fixed 泡泡、位置与层级还各不相同。
      它 `position: fixed`，不参与上面的三列栅格。
    -->
    <ToastHost />

    <!-- 窄屏展开侧栏的把手 -->
    <button
      v-if="sideVisible"
      class="side-toggle"
      :class="{ hidden: sideOpen }"
      title="展开侧栏"
      @click="sideOpen = true"
    >
      ☰
    </button>
  </div>
</template>

<style scoped>
.shell {
  display: grid;
  /* 图标条固定 · 二级栏固定 · 主区吃掉全部剩余宽度 */
  grid-template-columns: var(--rail-w) var(--side-w) minmax(0, 1fr);
  height: 100vh;
  height: 100dvh;
  background: var(--bg);
}

/*
 * 侧栏不显示时栅格必须变成两列。
 * 否则 .main 会落进「300px 的二级栏列」、宽度塌成 300px，
 * 右栏详情被挤成 0 宽（实测：lib-detail 宽度 0）。
 */
.shell.no-side {
  grid-template-columns: var(--rail-w) minmax(0, 1fr);
}

/* ---------- 图标导航条 ---------- */
.rail {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 10px 0;
  background: var(--bg-subtle);
  border-right: 1px solid var(--border);
}

.rail-brand {
  width: 30px;
  height: 30px;
  margin-bottom: 10px;
  border-radius: 8px;
  background: var(--accent);
  color: var(--bg);
  display: grid;
  place-items: center;
  font-weight: 700;
  font-size: 14px;
  flex: none;
}

.rail-btn {
  position: relative;
  width: 38px;
  height: 38px;
  border: 0;
  border-radius: var(--radius);
  background: transparent;
  color: var(--fg-muted);
  display: grid;
  place-items: center;
  cursor: pointer;
  transition: background 0.12s, color 0.12s;
}
.rail-btn:hover { background: var(--bg-hover); color: var(--fg); }
.rail-btn.active { background: var(--accent-soft); color: var(--accent); }
.rail-btn :deep(svg) { width: 19px; height: 19px; }

.rail-spacer { flex: 1 1 auto; }

.rail-badge {
  position: absolute;
  top: 3px;
  right: 3px;
  min-width: 15px;
  height: 15px;
  padding: 0 4px;
  border-radius: 999px;
  background: var(--danger);
  color: #fff;
  font-size: 10px;
  line-height: 15px;
  text-align: center;
  font-weight: 600;
}

/*
 * tooltip：出现在图标右侧、正压在二级栏上，所以必须 pointer-events: none。
 * 不关掉指针事件会把侧栏里的点击全吃掉（实测点导航图标没反应）。
 */
.rail-btn::after {
  content: attr(data-tip);
  position: absolute;
  left: calc(100% + 8px);
  top: 50%;
  transform: translateY(-50%);
  padding: 4px 8px;
  border-radius: 6px;
  background: var(--bg-hover);
  border: 1px solid var(--border);
  color: var(--fg);
  font-size: 12px;
  white-space: nowrap;
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.12s;
  z-index: 50;
}
.rail-btn:hover::after { opacity: 1; }

/* ---------- 二级面板 ---------- */
.side {
  display: flex;
  flex-direction: column;
  /* 让内部滚动生效：flex 子项默认 min-height:auto 会被内容撑破 */
  min-height: 0;
  background: var(--bg-inset);
  border-right: 1px solid var(--border);
}

.side-head {
  flex: none;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 12px 10px;
  border-bottom: 1px solid var(--border);
}
.side-title { font-size: 13px; font-weight: 600; }
.side-head .grow { flex: 1 1 auto; }

.side-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 8px;
}

/* 遮罩：fixed + 默认 none，绝不参与 grid 布局 */
.side-mask {
  display: none;
  position: fixed;
  inset: 0;
  background: var(--mask);
  z-index: 39;
}
.side-mask.show { display: block; }

/* ---------- 主内容 ---------- */
.main {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
  background: var(--bg);
  position: relative;
}

/* 窄屏把手 */
.side-toggle {
  display: none;
  position: fixed;
  left: calc(var(--rail-w) + 10px);
  top: 10px;
  z-index: 38;
  padding: 5px 9px;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg-subtle);
  color: var(--fg-secondary);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}
.side-toggle:hover { background: var(--bg-hover); color: var(--fg); }
.side-toggle.hidden { display: none !important; }

/* ---------- 响应式：<1100px 侧栏收成浮层 ---------- */
@media (max-width: 1100px) {
  .shell,
  .shell.no-side { grid-template-columns: var(--rail-w) minmax(0, 1fr); }

  .side {
    position: fixed;
    left: var(--rail-w);
    top: 0;
    bottom: 0;
    width: var(--side-w);
    z-index: 40;
    box-shadow: var(--shadow);
    transform: translateX(-100%);
    transition: transform 0.18s ease;
  }
  .side.open { transform: translateX(0); }

  .side-toggle { display: block; }
}
</style>
