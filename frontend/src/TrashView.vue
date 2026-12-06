<script setup lang="ts">
/**
 * 回收站：图标条上的一级视图（与「对话 · 生成」「资产库」平级）。
 *
 * 为什么必须是一级入口而不是资产库内部面板：`assets/_trash/` 落在**小说目录之外**，
 * 它是跨小说、跨条目的全局视图。删掉整本小说之后，资产库里已经没有那本书了，
 * 可回收站还得能看到它、能把它恢复回来。塞进资产库内部在语义上就是错的，
 * 用户也会问「回收站为什么在里面」。
 *
 * 三栏都按 mockup 铺开：二级栏列出各项，主区展示详情与「恢复 / 彻底删除」。
 */
import { computed, onMounted, ref, watch } from "vue";

import {
  listAssetTrash,
  purgeAllAssetTrash,
  purgeAssetTrash,
  restoreAssetTrash,
  type TrashItem,
} from "./api";

const emit = defineEmits<{
  /** 回收站列表变化，供图标条角标与二级栏使用 */
  (e: "items", list: TrashItem[]): void;
  /** 恢复了内容，资产库需要刷新（可能涉及任意一本小说） */
  (e: "restored", novel: string): void;
}>();

const props = defineProps<{
  /** 二级栏选中的项；由 App 传入，保证三栏联动 */
  selected?: string;
}>();

const items = ref<TrashItem[]>([]);
const loading = ref(false);
const busy = ref(false);
const error = ref("");
const notice = ref("");

/** 当前在二级栏选中的那一项（默认选第一条） */
const activeName = ref(props.selected ?? "");

const activeItem = computed(
  () => items.value.find((i) => i.name === activeName.value) ?? items.value[0] ?? null,
);

/** 总文件数：清空前要让用户看清代价 */
const totalFiles = computed(() => items.value.reduce((n, i) => n + i.files, 0));

/** 待确认的彻底删除目标；null 表示没有确认框 */
const purgeTarget = ref<{ kind: "one" | "all"; name: string; label: string; files: number } | null>(
  null,
);

/** `20261203-192800` → `2026-12-03 19:28`，看时间戳比看紧凑串直观 */
function formatTime(raw: string): string {
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})/.exec(raw);
  return m ? `${m[1]}-${m[2]}-${m[3]} ${m[4]}:${m[5]}` : raw;
}

function kindLabel(kind: TrashItem["kind"]): string {
  return kind === "novel" ? "整本小说" : kind === "prompt" ? "资产" : "未知";
}

async function refresh() {
  loading.value = true;
  try {
    items.value = await listAssetTrash();
    error.value = "";
    emit("items", items.value);
    if (!activeName.value && items.value.length) activeName.value = items.value[0]!.name;
    // 选中的项被删掉后，回落到第一条
    if (activeName.value && !items.value.some((i) => i.name === activeName.value)) {
      activeName.value = items.value[0]?.name ?? "";
    }
  } catch (e: unknown) {
    items.value = [];
    error.value = e instanceof Error ? e.message : String(e);
    emit("items", []);
  } finally {
    loading.value = false;
  }
}

async function restore(item: TrashItem) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    const result = await restoreAssetTrash(item.name);
    await refresh();
    notice.value = `已恢复「${item.label}」${
      result.entries ? `，补回 ${result.entries} 条索引` : ""
    }`;
    emit("restored", result.novel);
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    busy.value = false;
  }
}

function askPurgeOne(item: TrashItem) {
  purgeTarget.value = { kind: "one", name: item.name, label: item.label, files: item.files };
}

function askPurgeAll() {
  purgeTarget.value = {
    kind: "all",
    name: "",
    label: "回收站全部内容",
    files: totalFiles.value,
  };
}

/**
 * 执行彻底删除。这是**唯一真正抹盘**的操作，所以文案必须写明「不可恢复」，
 * 不能用和普通删除一样的措辞（普通删除只是移到回收站，能找回）。
 */
async function confirmPurge() {
  const target = purgeTarget.value;
  if (!target || busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    const result =
      target.kind === "one" ? await purgeAssetTrash(target.name) : await purgeAllAssetTrash();
    purgeTarget.value = null;
    await refresh();
    notice.value =
      target.kind === "one"
        ? `已彻底删除「${target.label}」，${result.files} 个文件永久消失`
        : `已清空回收站：${result.purged} 项 / ${result.files} 个文件永久消失`;
  } catch (e: unknown) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    busy.value = false;
  }
}

// App 的二级栏点选某项时同步过来
watch(
  () => props.selected,
  (v) => {
    if (v) activeName.value = v;
  },
);

onMounted(() => {
  void refresh();
});

defineExpose({ refresh });
</script>

<template>
  <div class="trash-view">
    <header class="view-head">
      <div class="crumbs">
        <b>回收站</b>
        <span class="sep">·</span>
        <span class="muted">assets/_trash/</span>
      </div>
      <span class="grow"></span>
      <span v-if="items.length" class="chip">{{ items.length }} 项 · {{ totalFiles }} 个文件</span>
      <!-- 清空：全项目唯一一个「一按下去很多东西永久消失」的入口，必须二次确认 -->
      <button
        v-if="items.length"
        class="ghost danger-ghost"
        :disabled="busy"
        @click="askPurgeAll"
      >
        清空回收站
      </button>
    </header>

    <div class="view-body">
      <div class="trash-tip">
        <span aria-hidden="true">ℹ</span>
        <span>
          删除的资产与小说都移到了这里，没有从磁盘消失。点「恢复」可原样放回——
          连同清单索引一起补回，恢复后立刻出现在资产库里。
        </span>
      </div>

      <p v-if="error" class="err">{{ error }}</p>
      <!--
        恢复 / 彻底删除的回告留在内联位置：它带「补回几条索引」「永久消失几个文件」
        这类要读的数字，一闪而过就等于没告。即时反馈（复制、选版）才走 toast。
      -->
      <p v-if="notice" class="notice">{{ notice }}</p>

      <p v-if="loading && !items.length" class="empty">读取中…</p>
      <p v-else-if="!items.length" class="empty">回收站是空的。</p>
      <ul v-else class="trash-list">
        <li
          v-for="item in items"
          :key="item.name"
          class="trash-item"
          :class="{ active: item.name === activeItem?.name }"
          @click="activeName = item.name"
        >
          <div class="trash-main">
            <span class="trash-label">
              <span class="trash-kind" :class="item.kind">{{ kindLabel(item.kind) }}</span>
              {{ item.label }}
            </span>
            <span class="trash-meta">
              删除于 {{ formatTime(item.deleted_at) }} · {{ item.files }} 个文件
            </span>
            <code class="trash-path">{{ item.path }}</code>
          </div>
          <div class="trash-actions">
            <button
              class="ghost"
              :disabled="busy"
              :title="
                item.restorable
                  ? `把「${item.label}」放回原位并补回清单索引`
                  : '这一项没有索引快照，只能手工从磁盘挪回'
              "
              @click.stop="restore(item)"
            >
              恢复
            </button>
            <button
              class="ghost danger-ghost"
              :disabled="busy"
              :title="`彻底删除「${item.label}」，${item.files} 个文件永久消失，不可恢复`"
              @click.stop="askPurgeOne(item)"
            >
              彻底删除
            </button>
          </div>
        </li>
      </ul>
    </div>

    <!-- 彻底删除确认：视觉上比普通删除更「重」，用户必须意识到这一步不可逆 -->
    <div v-if="purgeTarget" class="purge-mask" @click.self="purgeTarget = null">
      <div class="purge-card">
        <div class="purge-head">
          <span class="purge-icon" aria-hidden="true">⚠</span>
          <b>确认永久删除？</b>
        </div>
        <p class="purge-warn">
          将从磁盘<strong>永久删除</strong>「{{ purgeTarget.label }}」的
          <strong>{{ purgeTarget.files }} 个文件</strong>，<strong>无法恢复</strong>。
          回收站里也不会再留副本。
        </p>
        <div class="purge-actions">
          <button class="ghost" :disabled="busy" @click="purgeTarget = null">取消</button>
          <button class="ghost danger-ghost" :disabled="busy" @click="confirmPurge">
            确认永久删除
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.trash-view {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.view-head {
  flex: none;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 14px 20px;
  border-bottom: 1px solid var(--border);
}
.crumbs {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13.5px;
}
.crumbs .sep {
  color: var(--fg-muted);
}
.grow {
  flex: 1 1 auto;
}

.view-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 20px;
}

.trash-tip {
  display: flex;
  gap: 9px;
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--fg-secondary);
  background: var(--bg-inset);
  border-radius: 8px;
  padding: 10px 12px;
  margin: 0 0 14px;
}

.trash-list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.trash-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 11px 10px;
  border-bottom: 1px solid var(--border);
  border-radius: 6px;
  cursor: pointer;
}
.trash-item:last-child {
  border-bottom: none;
}
.trash-item:hover {
  background: var(--bg-hover);
}
.trash-item.active {
  background: var(--accent-soft);
}

.trash-main {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.trash-label {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}
.trash-kind {
  flex: none;
  font-size: 11px;
  border-radius: 999px;
  padding: 1px 7px;
  background: var(--tag-bg);
  color: var(--fg-secondary);
}
.trash-kind.novel {
  background: var(--accent-soft);
  color: var(--accent);
}
.trash-meta {
  font-size: 11.5px;
  color: var(--fg-muted);
}
/* 磁盘路径用等宽字：用户要照着它去 Finder 里找，字符必须可分辨 */
.trash-path {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  color: var(--fg-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.trash-actions {
  flex: none;
  display: flex;
  gap: 6px;
}

/*
 * 「彻底删除」用红字但不要实心红块：它比「恢复」危险，但不该在列表里
 * 一直喊。红色文字 + hover 才转红底，既能区分又不喧宾夺主。
 */
.ghost.danger-ghost {
  color: var(--danger);
}
.ghost.danger-ghost:hover:not(:disabled) {
  border-color: var(--danger-border);
  background: var(--danger-soft);
}

/* 彻底删除确认：视觉上要比普通删除更「重」——用户必须意识到这一步不可逆 */
.purge-mask {
  position: fixed;
  inset: 0;
  z-index: 100;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--mask);
}
.purge-card {
  width: min(440px, 92vw);
  background: var(--bg-elevated);
  border: 1px solid var(--danger-border);
  border-radius: 12px;
  padding: 18px 20px;
  box-shadow: var(--shadow-lg);
}
.purge-head {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--danger);
  margin-bottom: 12px;
}
.purge-icon {
  font-size: 16px;
}
.purge-warn {
  font-size: 12.5px;
  line-height: 1.7;
  margin: 0 0 14px;
  background: var(--danger-soft);
  color: var(--danger-soft-fg);
  border-radius: 8px;
  padding: 10px 12px;
}
.purge-warn strong {
  font-weight: 600;
}
.purge-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.empty {
  color: var(--fg-muted);
  font-size: 13px;
  padding: 28px 0;
  text-align: center;
}
</style>
