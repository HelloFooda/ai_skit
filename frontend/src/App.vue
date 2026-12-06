<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import AppShell from "./AppShell.vue";
import AssetLibrary from "./AssetLibrary.vue";
import ChapterAssetDrawer from "./ChapterAssetDrawer.vue";
import ResultView from "./ResultView.vue";
import TrashView from "./TrashView.vue";
import {
  appendSessionMessage,
  chatStream,
  createSession,
  deleteSession,
  generateNovelStream,
  getSession,
  listAssetNovels,
  listAssetTrash,
  listSessions,
  listSkills,
  purgeSession,
  restoreSession,
  type ChatHandlers,
  type NovelAssetSummary,
  type NovelExtractMode,
  type NovelGenerateResponse,
  type SessionDetail,
  type SessionMessage,
  type SessionSummary,
  type SkillInfo,
  type TrashItem,
} from "./api";
import { theme, toggleTheme } from "./theme";

const tab = ref<"generate" | "library" | "trash">("generate");
const novelTitle = ref("");
const content = ref("");

/**
 * 小说名选择：**幽灵行**（无边框题注）+ 浮层。
 *
 * 为什么不用原生 `<select>`：它的箭头由操作系统绘制，圆角/描边/字体度量跟旁边的
 * 输入框对不上，两个控件并排像「两个不认识的人站在一起」；更要紧的是
 * `select + input` 让两个控件在抢「这本书叫什么」的解释权——用户得先读懂
 * 「这两个框什么关系」才能操作。
 *
 * 现在把「用已有 / 新建」表达成**换形态**而不是换状态：
 * - 已归档 = 一个**值**：静态文字 + 箭头，点了弹浮层
 * - 新建   = 一个**动作**：原地变成要你打字的小框
 * 形式自己说话，不需要额外文案解释。
 */
const novelPickOpen = ref(false);
/** 浮层里搜索已归档小说 */
const novelQuery = ref("");
/** 新建态：这一行换成输入框。默认新建（与原来的「未归档小说」默认一致）。 */
const novelCreating = ref(true);
/** 用户是否动过书名输入框：用于「没填」的红框提示，避免页面加载即报错 */
const novelTouched = ref(false);
/** 浮层里高亮的行号（键盘 ↑↓ 用）；-1 = 没高亮 */
const novelActive = ref(-1);

const novelPickerEl = ref<HTMLElement | null>(null);
const novelSearchEl = ref<HTMLInputElement | null>(null);
const novelCreatingEl = ref<HTMLInputElement | null>(null);

/** 已归档小说：候选列表，name 是磁盘目录名（归档用的就是它） */
const novelOptions = ref<NovelAssetSummary[]>([]);
const novelListNotice = ref("");

/** 浮层里过滤后的候选；搜索为空时全量（按 updated_at 倒序已在加载时排好） */
const filteredNovels = computed(() => {
  const q = novelQuery.value.trim().toLowerCase();
  if (!q) return novelOptions.value;
  return novelOptions.value.filter((n) => n.name.toLowerCase().includes(q));
});

async function loadNovelOptions() {
  try {
    const list = await listAssetNovels();
    // 最近更新的排前面，省得每次翻找
    novelOptions.value = [...list].sort((a, b) => b.updated_at.localeCompare(a.updated_at));
    // 选中的那本可能刚在资产库里被删掉：候选里已经没有它，但 novelTitle 还指着它，
    // 于是界面显示一个不存在的名字、发出去却建出同名目录。回落到新建态，
    // 让用户明确知道自己要重新选或重新输。
    if (
      !novelCreating.value &&
      !novelOptions.value.some((n) => n.name === novelTitle.value)
    ) {
      novelCreating.value = true;
      novelTitle.value = "";
    }
    novelListNotice.value = "";
  } catch (e: unknown) {
    novelListNotice.value = e instanceof Error ? e.message : String(e);
  }
}

/** 点书名（已归档态）或「选已有」：开浮层，聚焦搜索框 */
async function openNovelPicker() {
  novelPickOpen.value = true;
  novelQuery.value = "";
  novelActive.value = -1;
  await nextTick();
  novelSearchEl.value?.focus();
}

function closeNovelPicker() {
  novelPickOpen.value = false;
  novelQuery.value = "";
  novelActive.value = -1;
}

/** 选中一本已归档小说：这一行回到「值」形态 */
function pickNovel(name: string) {
  novelTitle.value = name;
  novelCreating.value = false;
  closeNovelPicker();
}

/** 切到新建态：原地变成输入框，光标落进去 */
async function startNewNovel() {
  novelTitle.value = "";
  novelCreating.value = true;
  closeNovelPicker();
  await nextTick();
  novelCreatingEl.value?.focus();
}

/** 新建态点「选已有」退回：清掉打的字，回到选书 */
async function backToPicking() {
  novelTitle.value = "";
  novelCreating.value = false;
  await openNovelPicker();
}

/** 浮层键盘：↑↓ 移动高亮，Enter 选中，Esc 关闭 */
function onNovelKeydown(e: KeyboardEvent) {
  if (!novelPickOpen.value) return;
  const rows = filteredNovels.value;
  if (e.key === "ArrowDown") {
    e.preventDefault();
    novelActive.value = rows.length ? (novelActive.value + 1) % rows.length : -1;
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    novelActive.value = rows.length
      ? (novelActive.value - 1 + rows.length) % rows.length
      : -1;
  } else if (e.key === "Enter") {
    // 有高亮就选高亮那本；没有就把搜索框里的字当新书名
    e.preventDefault();
    if (novelActive.value >= 0 && rows[novelActive.value]) {
      pickNovel(rows[novelActive.value].name);
    } else if (novelQuery.value.trim()) {
      novelTitle.value = novelQuery.value.trim();
      novelCreating.value = true;
      closeNovelPicker();
      // 必须把焦点送进新建输入框：否则光标留在已经关掉的搜索框上，
      // 用户按了回车却打不了字，得再点一次输入框
      void nextTick().then(() => novelCreatingEl.value?.focus());
    }
  } else if (e.key === "Escape") {
    e.preventDefault();
    closeNovelPicker();
  }
}

/** 点浮层外面关掉它 */
function onDocClick(e: MouseEvent) {
  if (!novelPickOpen.value) return;
  const host = novelPickerEl.value;
  if (host && !host.contains(e.target as Node)) closeNovelPicker();
}

onMounted(() => document.addEventListener("click", onDocClick));
onBeforeUnmount(() => document.removeEventListener("click", onDocClick));

// 高级设置：默认全部走默认口径，用户不用管
const showAdvanced = ref(false);
const characterHint = ref("");
const propHint = ref("");
const sceneHint = ref("");
const mode = ref<NovelExtractMode>("auto");
const targetDuration = ref(15);
const maxGroups = ref(6);

const skillOptions = ref<SkillInfo[]>([]);
const selectedSkills = ref<string[]>([]);
const skillNotice = ref("");

type StepState = "run" | "done";
interface Step {
  text: string;
  state: StepState;
}
/** 对话消息：text 普通消息；steps 进度步骤；result 一次生成结果 */
interface Msg {
  id: number;
  role: "user" | "assistant";
  kind: "text" | "steps" | "result";
  text?: string;
  meta?: string;
  tone?: "error";
  steps?: Step[];
  result?: NovelGenerateResponse;
  /** 生成当时的参数快照，避免改设置后回看旧结果时文案漂移 */
  dur?: number;
  maxG?: number;
}

let seq = 0;
const messages = ref<Msg[]>([
  {
    id: ++seq,
    role: "assistant",
    kind: "text",
    text:
      "把小说名和章节原文发给我，我按「第X章」切分后逐章出五类描述（角色 / 道具 / 场景 / 站位 / 分镜）。\n" +
      "原文直接贴进下面的输入框即可，标题要独占一行。",
  },
]);

const loading = ref(false);
const abortController = ref<AbortController | null>(null);
const threadEl = ref<HTMLElement | null>(null);

// ---- 提问节点条 ----
/** 每次用户提问就是一个节点；序号与消息绑定，不随消息增删漂移 */
const questions = computed(() => messages.value.filter((m) => m.role === "user" && m.kind === "text"));
const activeNodeId = ref<number | null>(null);
const railCollapsed = ref(false);

const msgDomId = (id: number) => `msg-${id}`;

/** 节点标题取原文第一个非空行（通常是「第X章」标题），过长截断 */
function nodeLabel(m: Msg): string {
  const first = (m.text ?? "").split("\n").map((s) => s.trim()).find(Boolean) ?? "未命名提问";
  return first.length > 15 ? `${first.slice(0, 15)}…` : first;
}

function nodeNovel(m: Msg): string {
  return m.meta?.split(" · ")[0] ?? "";
}

/** 滚动时找出最后一个已经越过容器顶部的提问节点，作为当前所在节点 */
function onThreadScroll() {
  const el = threadEl.value;
  if (!el || !questions.value.length) return;
  const top = el.getBoundingClientRect().top;
  let current = questions.value[0].id;
  for (const q of questions.value) {
    const node = document.getElementById(msgDomId(q.id));
    if (node && node.getBoundingClientRect().top - top <= 90) current = q.id;
  }
  activeNodeId.value = current;
}

/**
 * 滚到某条提问。
 *
 * 不用 `scrollIntoView`：它连带滚外层容器，偏移量不受控（消息会贴在顶部）；
 * 而且 `behavior: "smooth"` 在低性能/无头环境里可能根本不推进——实测点了没反应。
 * 改成手算偏移直接设 scrollTop，留 12px 空隙。
 */
function scrollToNode(id: number) {
  activeNodeId.value = id;
  const container = threadEl.value;
  const node = document.getElementById(msgDomId(id));
  if (!container || !node) return;
  const top =
    node.getBoundingClientRect().top -
    container.getBoundingClientRect().top +
    container.scrollTop -
    12;
  container.scrollTop = Math.max(0, top);
}

/** 对话页资产抽屉：记录是哪条生成结果打开的，以及停在哪一章 */
const assetDrawerMsgId = ref<number | null>(null);
const assetDrawerChapter = ref(0);
const assetDrawerMsg = computed(() => messages.value.find((m) => m.id === assetDrawerMsgId.value) ?? null);
const assetDrawerResult = computed(() => assetDrawerMsg.value?.result ?? null);

function openAssetDrawer(msg: Msg, chapterIndex: number) {
  assetDrawerMsgId.value = msg.id;
  assetDrawerChapter.value = chapterIndex;
}

function closeAssetDrawer() {
  assetDrawerMsgId.value = null;
}

function assetDrawerToLibrary() {
  closeAssetDrawer();
  switchToLibrary();
}

const CATEGORY_LABELS: Record<string, string> = {
  characters: "角色",
  props: "道具",
  scenes: "场景",
  storyboard: "分镜",
  blocking: "站位",
  script: "剧本",
  review: "审查",
  media: "出片",
  global: "通用",
  manual: "手动",
};

function categoryText(categories: string[]): string {
  const real = categories.filter((c) => c !== "manual");
  return real.length ? real.map((c) => CATEGORY_LABELS[c] || c).join("/") : "未声明类别";
}

const autoLoadable = computed(
  () => skillOptions.value.filter((s) => s.categories.some((c) => c !== "manual")).length,
);

onMounted(async () => {
  // 窄屏默认收起节点条，展开时作为浮层覆盖，不挤压对话正文
  railCollapsed.value = window.innerWidth < 1320;
  void loadNovelOptions();
  void loadSessions();
  try {
    const res = await listSkills();
    skillOptions.value = [...res.skills].sort((a, b) => {
      const aAuto = a.categories.some((c) => c !== "manual") ? 0 : 1;
      const bAuto = b.categories.some((c) => c !== "manual") ? 0 : 1;
      return aAuto - bAuto || a.name.localeCompare(b.name);
    });
    if (res.errors.length) {
      skillNotice.value = `有 ${res.errors.length} 个技能文件格式有误、已跳过：${res.errors.join("；")}`;
    }
  } catch (e: unknown) {
    skillNotice.value = e instanceof Error ? e.message : String(e);
  }
  scrollToBottom();
  onThreadScroll();
});

async function scrollToBottom() {
  await nextTick();
  const el = threadEl.value;
  if (el) el.scrollTop = el.scrollHeight;
}

function push(msg: Omit<Msg, "id">): Msg {
  messages.value.push({ ...msg, id: ++seq });
  scrollToBottom();
  // 必须从 ref 里取回代理对象再改内部数组，直接改原始对象不会触发视图更新
  return messages.value[messages.value.length - 1];
}

/** 进度事件 → 步骤列表：上一步收尾打勾，新一步接着转 */
function advance(steps: Step[], text: string) {
  if (!text) return;
  const last = steps[steps.length - 1];
  if (last && last.text === text) return;
  if (last) last.state = "done";
  steps.push({ text, state: "run" });
  // 长篇小说步骤会很多，只留最近若干条，避免把结果挤出视口
  while (steps.length > 14) steps.shift();
  scrollToBottom();
}

// ---------------------------------------------------------------- 双模式输入
/**
 * 输入框两种模式：
 *
 * - `chat`：自由对话。问的是「资产库里有什么 / 这段剧情怎么样」，答的是自然语言，
 *   由 `POST /api/sessions/{id}/chat` 走只读工具链。
 * - `aigc`：AIGC 制作。产出五类结构化产物，走 `generate-novel` 链路。
 *
 * 模式是**每条消息的属性**（存进 `mode` 字段），不是会话属性——一个会话里可以
 * 既有问答又有生成，历史回看时才分得清哪条是什么。
 */
type ComposerMode = "chat" | "aigc";
const composerMode = ref<ComposerMode>(
  (localStorage.getItem("composer-mode") as ComposerMode) || "aigc",
);
watch(composerMode, (value) => localStorage.setItem("composer-mode", value));

/** 章节卡片：标题与正文分开。标题由用户输入，顺序就是卡片顺序 */
interface ChapterCard {
  key: number;
  title: string;
  content: string;
}
let chapterSeq = 0;
const chapterCards = ref<ChapterCard[]>([{ key: ++chapterSeq, title: "", content: "" }]);
/** 自由对话的草稿，与章节卡片各自独立，切模式互不清空 */
const chatDraft = ref("");

function addChapter() {
  chapterCards.value.push({ key: ++chapterSeq, title: "", content: "" });
}

function removeChapter(key: number) {
  // 至少留一张：删到空会让输入区变成一片空白，用户不知道下一步该点什么
  if (chapterCards.value.length <= 1) return;
  chapterCards.value = chapterCards.value.filter((card) => card.key !== key);
}

/** 提交用的章节列表：丢掉全空的卡片（用户点了几次「+」又没填） */
function chaptersPayload(): { title: string; content: string }[] {
  return chapterCards.value
    .filter((card) => card.content.trim())
    .map((card) => ({ title: card.title.trim(), content: card.content }));
}

/**
 * 有正文但没标题的卡片。标题现在**不再自动补序号**，留空会落成「未命名章节」，
 * 所以必须挡住——用户看着自己填的正文却得到一个叫「未命名章节」的目录，
 * 之后在资产库里根本认不出是哪一章。
 */
const untitledCards = computed(() =>
  chapterCards.value.filter((card) => card.content.trim() && !card.title.trim()),
);

// 搜索词一变，过滤结果就变了，旧的高亮索引会越界（表现为「没有一行高亮」，
// 按 Enter 落到新建分支）。重置到第一行，键盘操作才连贯。
watch(novelQuery, () => {
  novelActive.value = filteredNovels.value.length ? 0 : -1;
});

/**
 * 新建态却没输书名：挡在发送前，别落成「未命名小说」目录。
 *
 * **必须带上 `novelTouched`**：新建态是默认状态、书名默认也是空的，只看
 * 「空了没」会让页面一加载就红着——用户还没动手就被报错，这是误伤。
 * 只有他打过字又删空、或者真点了发送，才算「缺失」。
 */
const novelNameMissing = computed(
  () => novelCreating.value && novelTouched.value && !novelTitle.value.trim(),
);

const canSendAigc = computed(
  () =>
    chaptersPayload().length > 0 &&
    untitledCards.value.length === 0 &&
    !novelNameMissing.value,
);
const canSendChat = computed(() => chatDraft.value.trim().length > 0);
const canSend = computed(() =>
  composerMode.value === "chat" ? canSendChat.value : canSendAigc.value,
);

/** 发送后清空输入：章节卡片回到一张空卡，对话草稿清空 */
function resetComposer() {
  if (composerMode.value === "chat") {
    chatDraft.value = "";
  } else {
    chapterCards.value = [{ key: ++chapterSeq, title: "", content: "" }];
  }
}

function onKeydown(e: KeyboardEvent) {
  // 正文是多行原文，回车用于换行；发送走 Cmd/Ctrl + Enter
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
    e.preventDefault();
    send();
  }
}

/** 发送入口：按当前模式分派。 */
async function send() {
  if (loading.value) return;
  if (composerMode.value === "chat") await sendChat();
  else await sendAigc();
}

/**
 * 懒创建会话：点「+ 新建会话」只清空视图、不发请求；第一条消息发出时才建文件。
 *
 * 否则用户每点一次「+」就在磁盘上多一个空会话，列表很快被占满。
 */
async function ensureSession(): Promise<string> {
  if (activeSessionId.value) return activeSessionId.value;
  const created = await createSession();
  activeSessionId.value = created.id;
  await loadSessions();
  return created.id;
}

/** 自由对话：SSE 逐字追加，结束后由后端落库。 */
async function sendChat() {
  const text = chatDraft.value.trim();
  if (!text) return;

  push({ role: "user", kind: "text", text, meta: "自由对话" });
  const reply = push({ role: "assistant", kind: "text", text: "" });
  chatDraft.value = "";

  loading.value = true;
  const controller = new AbortController();
  abortController.value = controller;

  const handlers: ChatHandlers = {
    signal: controller.signal,
    onDelta: (chunk) => {
      reply.text = (reply.text ?? "") + chunk;
      scrollToBottom();
    },
    onTool: (_name, summary) => {
      // 工具调用只作为一行提示，不混进回复正文
      reply.meta = summary;
    },
    onDone: (full) => {
      if (full) reply.text = full;
      scrollToBottom();
    },
    onError: (message) => {
      reply.tone = "error";
      reply.text = `对话失败：${message}`;
    },
  };

  try {
    const sid = await ensureSession();
    await chatStream(sid, text, handlers);
    await loadSessions();
  } catch (e: unknown) {
    if (e instanceof DOMException && e.name === "AbortError") {
      reply.text = `${reply.text ?? ""}\n（已停止）`;
    } else {
      reply.tone = "error";
      reply.text = `请求失败：${e instanceof Error ? e.message : String(e)}`;
    }
  } finally {
    loading.value = false;
    abortController.value = null;
    scrollToBottom();
  }
}

/** AIGC 制作：结构化章节 → 生成链路 → 五类产物。 */
async function sendAigc() {
  const chapters = chaptersPayload();
  if (!chapters.length) {
    push({
      role: "assistant",
      kind: "text",
      tone: "error",
      text: "还没收到正文，至少给一章填上内容再发。",
    });
    return;
  }
  const title = novelTitle.value.trim() || "未命名小说";
  const totalChars = chapters.reduce((sum, chapter) => sum + chapter.content.length, 0);

  push({
    role: "user",
    kind: "text",
    text: chapters.map((chapter, i) => `${i + 1}. ${chapter.title || "（未命名）"}`).join("\n"),
    meta: `《${title}》 · ${chapters.length} 章 · ${totalChars} 字`,
  });
  resetComposer();

  const stepMsg = push({ role: "assistant", kind: "steps", steps: [] });
  const steps = stepMsg.steps!;
  loading.value = true;
  const controller = new AbortController();
  abortController.value = controller;
  let finished = false;

  try {
    const sid = await ensureSession();
    // 先把用户提问落库（只存标题与字数摘要，正文不进会话文件）
    void appendSessionMessage(sid, {
      role: "user",
      kind: "text",
      mode: "aigc",
      content: `《${title}》 ${chapters.length} 章`,
      meta: {
        novel_title: title,
        chapters: chapters.map((chapter) => ({
          title: chapter.title,
          chars: chapter.content.length,
        })),
      },
    }).catch((e: unknown) => {
      // 会话落库是副作用：失败不该打断生成，但完全静默会让"历史里缺一条"无从排查
      console.warn("[session] 用户消息落库失败", e);
    });

    await generateNovelStream(
      {
        novel_title: title,
        chapters,
        character_hint: characterHint.value,
        prop_hint: propHint.value,
        scene_hint: sceneHint.value,
        mode: mode.value,
        target_duration: targetDuration.value,
        max_groups: maxGroups.value,
        skills: selectedSkills.value,
      },
      {
        signal: controller.signal,
        onProgress: (event) => advance(steps, event.text),
        onDone: (result) => {
          finished = true;
          steps.forEach((s) => (s.state = "done"));
          // 新小说归档后刷新候选，下次直接从下拉里选，不用再手打
          void loadNovelOptions();
          // 请求层面的取舍提示（如「已忽略 content」）必须让用户看到：
          // 后端特意说明不能静默丢弃，前端吞掉就等于静默丢弃。
          for (const warning of result.warnings ?? []) {
            push({ role: "assistant", kind: "text", text: `提示：${warning}` });
          }
          push({
            role: "assistant",
            kind: "result",
            result,
            dur: targetDuration.value,
            maxG: maxGroups.value,
          });
          // 结果只落指针：小说名 + 章数 + 计数，不存五类产物正文
          void appendSessionMessage(sid, {
            role: "assistant",
            kind: "result",
            mode: "aigc",
            content: "",
            meta: {
              novel_title: result.novel_title,
              run_id: result.run_id,
              chapters: result.chapters.map((chapter) => ({
                title: chapter.title,
                chars: chapter.text_chars,
              })),
              counts: {
                characters: result.total_characters,
                props: result.total_props,
                scenes: result.total_scenes,
                storyboards: result.total_storyboards,
              },
            },
          })
            .then(() => loadSessions())
            .catch((e: unknown) => {
              console.warn("[session] 生成结果落库失败", e);
            });
        },
        onError: (message) => {
          finished = true;
          steps.forEach((s) => (s.state = "done"));
          push({ role: "assistant", kind: "text", tone: "error", text: `生成失败：${message}` });
        },
      },
    );
  } catch (e: unknown) {
    steps.forEach((s) => (s.state = "done"));
    if (e instanceof DOMException && e.name === "AbortError") {
      push({ role: "assistant", kind: "text", text: "已停止生成。" });
    } else {
      const message = e instanceof Error ? e.message : String(e);
      push({ role: "assistant", kind: "text", tone: "error", text: `请求失败：${message}` });
    }
  } finally {
    if (!finished) steps.forEach((s) => (s.state = "done"));
    loading.value = false;
    abortController.value = null;
    scrollToBottom();
  }
}

function cancelRun() {
  abortController.value?.abort();
}

function switchToLibrary() {
  tab.value = "library";
}

/**
 * 回收站数量：图标条角标要用，而角标在 App 里，所以由 App 自己拉一次。
 * 回收站读不到不该阻断主流程，失败就当 0。
 */
const trashCount = ref(0);
/** 回收站列表：图标条角标、二级栏树、主区详情三处共用，所以提到 App 持有 */
const trashItems = ref<TrashItem[]>([]);

async function refreshTrashCount() {
  try {
    trashItems.value = await listAssetTrash();
    trashCount.value = trashItems.value.length;
    // 选中的项被彻底删掉后，回落到第一条
    if (trashSelected.value && !trashItems.value.some((i) => i.name === trashSelected.value)) {
      trashSelected.value = trashItems.value[0]?.name ?? "";
    }
  } catch {
    trashItems.value = [];
    trashCount.value = 0;
  }
}

function switchToTrash() {
  tab.value = "trash";
  void refreshTrashCount();
}

/** 二级栏里选中的回收站项（目前回收站用主区列表呈现，二级栏只做分组标题） */
const trashSelected = ref("");

/** 子组件拉到列表后回传，避免 App 与 TrashView 各拉一次造成闪烁 */
function onTrashItems(list: TrashItem[]) {
  trashItems.value = list;
  trashCount.value = list.length;
  if (trashSelected.value && !list.some((i) => i.name === trashSelected.value)) {
    trashSelected.value = list[0]?.name ?? "";
  }
}

/** 回收站恢复了东西：可能涉及任意一本小说，资产库与下拉候选都要刷新 */
function onTrashRestored(_novel: string) {
  void refreshTrashCount();
  void loadNovelOptions();
}

function goGenerate() {
  tab.value = "generate";
  /*
   * 切回对话页必须重新拉候选：小说可能在资产库里被删了，而那个操作发生在
   * 另一个组件里，App 收不到通知。只在 onMounted 拉一次的话，删掉的小说
   * 会一直留在下拉里——「删了对话中还有」就是这么来的。
   */
  void loadNovelOptions();
  scrollToBottom();
}

/** 资产库删完小说后主动通知 App 刷新候选（见 AssetLibrary 的 deleted 事件） */
function onNovelRemoved() {
  void loadNovelOptions();
}

// ---------------------------------------------------------------- 三栏外壳
/**
 * 图标导航项。回收站是一级入口，与对话/资产库平级——它是跨小说、跨条目的
 * 全局视图（`assets/_trash/` 在小说目录之外），塞进资产库内部在语义上就是错的：
 * 删掉整本小说后，资产库里已经没有那本书，可回收站还要能看到它。
 */
const railItems = computed(() => [
  { key: "chat", label: "对话 · 生成" },
  { key: "library", label: "资产库" },
  { key: "trash", label: "回收站", badge: trashCount.value || undefined },
]);

function onNavigate(view: string) {
  if (view === "chat") goGenerate();
  else if (view === "library") switchToLibrary();
  else if (view === "trash") switchToTrash();
}

// ---------------------------------------------------------------- 会话列表
/**
 * 会话列表：数据来自 `GET /api/sessions`，分组逻辑按「今天 / 昨天 / 更早」。
 *
 * 后端只返回索引行（标题、章数、更新时间），**不读会话正文**——列表要快，
 * 正文在点开时才按 id 拉。章数由后端从 `result` 消息的 `meta.chapters` 累加，
 * 不是生成次数（旧实现取 `kind === "result"` 的条数，一次三章会显示「1 章」）。
 */
const activeSessionId = ref<string | null>(null);
const sessions = ref<SessionSummary[]>([]);
const deletedSessions = ref<SessionSummary[]>([]);
const sessionNotice = ref("");

async function loadSessions() {
  try {
    const [alive, gone] = await Promise.all([listSessions(), listSessions(true)]);
    sessions.value = alive;
    deletedSessions.value = gone;
    sessionNotice.value = "";
  } catch (e: unknown) {
    sessionNotice.value = e instanceof Error ? e.message : String(e);
  }
}

/** 更新时间 → 毫秒。后端给的是 UTC ISO，`Date.parse` 直接认。 */
function sessionTime(item: SessionSummary): number {
  return Date.parse(item.updated_at || item.created_at) || 0;
}

/** 按「今天 / 昨天 / 更早」分组，组内按更新时间倒序 */
const sessionGroups = computed(() => {
  const today: SessionSummary[] = [];
  const yesterday: SessionSummary[] = [];
  const earlier: SessionSummary[] = [];
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const startOfYesterday = startOfToday - 86400000;

  for (const item of [...sessions.value].sort((a, b) => sessionTime(b) - sessionTime(a))) {
    const at = sessionTime(item);
    if (at >= startOfToday) today.push(item);
    else if (at >= startOfYesterday) yesterday.push(item);
    else earlier.push(item);
  }

  return [
    { label: "今天", items: today },
    { label: "昨天", items: yesterday },
    { label: "更早", items: earlier },
  ].filter((group) => group.items.length);
});

/** 会话消息 → 对话气泡。历史回看时 `result` 只有指针，渲染成摘要卡。 */
function messageToMsg(message: SessionMessage): Omit<Msg, "id"> {
  if (message.kind === "result") {
    const meta = message.meta as {
      novel_title?: string;
      chapters?: unknown[];
      counts?: Record<string, number>;
    };
    const chapterCount = Array.isArray(meta.chapters) ? meta.chapters.length : 0;
    const counts = meta.counts ?? {};
    const summary = [
      `角色 ${counts.characters ?? 0}`,
      `道具 ${counts.props ?? 0}`,
      `场景 ${counts.scenes ?? 0}`,
      `分镜 ${counts.storyboards ?? 0}`,
    ].join(" · ");
    return {
      role: "assistant",
      kind: "text",
      text: `已生成《${meta.novel_title ?? "未命名"}》${chapterCount} 章（${summary}）。\n结果已归档，去资产库查看与编辑。`,
      meta: "历史记录 · 只存指针",
    };
  }
  if (message.kind === "error") {
    return { role: "assistant", kind: "text", tone: "error", text: message.content };
  }
  if (message.kind === "steps") {
    // 后端从不写 steps（进度条只活在内存里），但历史数据可能有；别渲染成空气泡
    return { role: "assistant", kind: "text", text: message.content || "（生成过程记录）" };
  }
  return {
    role: message.role,
    kind: "text",
    text: message.content || "（空消息）",
    meta: message.mode === "aigc" ? "AIGC 制作" : undefined,
  };
}

/** 切到某个会话：拉详情、把消息铺进对话区。有未发送草稿时先确认。 */
async function switchSession(id: string) {
  if (id === activeSessionId.value) return;
  if (!confirmLeaveComposer()) return;
  try {
    const detail = await getSession(id);
    activeSessionId.value = id;
    // 确认框说「切换会话会清空它」，就必须真的清——否则草稿会跟到新会话，
    // 用户一按发送就把 A 会话的话发进了 B 会话。
    resetComposer();
    messages.value = [
      {
        id: ++seq,
        role: "assistant",
        kind: "text",
        text: "这是历史会话。生成结果只存了索引，正文请到资产库查看。",
      },
      ...detail.messages.map((message) => ({ ...messageToMsg(message), id: ++seq })),
    ];
    await nextTick();
    scrollToBottom();
  } catch (e: unknown) {
    sessionNotice.value = e instanceof Error ? e.message : String(e);
  }
}

/**
 * 发送按钮的唯一入口。按钮本身只在 loading 时禁用——内容不合法时**允许点**，
 * 点了把原因说出来（书名没填 / 这章没填标题 / 没正文）。
 * 给一个灰着点不动的按钮，用户只能猜为什么发不出去。
 */
function onSendClick() {
  if (loading.value) return;
  if (!canSend.value) {
    if (composerMode.value === "chat") {
      push({ role: "assistant", kind: "text", tone: "error", text: "先写点什么再发。" });
    } else if (novelNameMissing.value) {
      novelTouched.value = true;
      push({ role: "assistant", kind: "text", tone: "error", text: "还没填小说名。" });
    } else if (untitledCards.value.length) {
      push({
        role: "assistant",
        kind: "text",
        tone: "error",
        text: "有章节填了原文但没填标题，补上再发。",
      });
    } else {
      push({
        role: "assistant",
        kind: "text",
        tone: "error",
        text: "还没收到正文，至少给一章填上内容再发。",
      });
    }
    return;
  }
  void send();
}

/** 切会话/新建前的确认：草稿没发出去就问一句，别默默清掉 */
function confirmLeaveComposer(): boolean {
  const hasDraft = canSend.value;
  if (!hasDraft) return true;
  return window.confirm("当前输入框里有未发送的内容，切换会话会清空它。继续？");
}

/** 新建会话：只清空视图，**不发请求**——第一条消息发出时才真正建文件 */
function newSession() {
  if (!confirmLeaveComposer()) return;
  messages.value = [
    {
      id: ++seq,
      role: "assistant",
      kind: "text",
      text:
        "把小说名和章节原文发给我，我按章节逐章出五类描述（角色 / 道具 / 场景 / 站位 / 分镜）。\n" +
        "也可以切到「自由对话」问关于已生成内容的问题。",
    },
  ];
  activeSessionId.value = null;
  resetComposer();
  scrollToBottom();
}

/** 删除会话：移入回收站，可恢复 */
async function removeSession(id: string) {
  if (!window.confirm("移入回收站，可恢复。继续？")) return;
  try {
    await deleteSession(id);
    if (activeSessionId.value === id) newSession();
    await loadSessions();
  } catch (e: unknown) {
    sessionNotice.value = e instanceof Error ? e.message : String(e);
  }
}

async function undoRemoveSession(id: string) {
  try {
    await restoreSession(id);
    await loadSessions();
  } catch (e: unknown) {
    sessionNotice.value = e instanceof Error ? e.message : String(e);
  }
}

async function purgeRemovedSession(id: string) {
  if (!window.confirm("从磁盘永久删除、无法恢复。继续？")) return;
  try {
    await purgeSession(id);
    await loadSessions();
  } catch (e: unknown) {
    sessionNotice.value = e instanceof Error ? e.message : String(e);
  }
}
</script>

<template>
  <!--
    三栏外壳：图标导航条 / 二级面板 / 主内容区。
    原来是一个居中容器 + 顶部 tab，宽屏下两侧大片留白；现在铺满全屏。
  -->
  <AppShell
    :active="tab === 'generate' ? 'chat' : tab === 'library' ? 'library' : 'trash'"
    :side-title="tab === 'generate' ? '会话' : tab === 'library' ? '资产库' : '回收站'"
    :side-visible="tab === 'generate' || tab === 'trash'"
    :items="railItems"
    @navigate="onNavigate"
  >
    <template #icon-chat>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
        <path
          d="M21 11.5a8.4 8.4 0 0 1-9 8.4 8.9 8.9 0 0 1-3.8-.9L3 21l1.9-5a8.4 8.4 0 0 1-.9-3.8 8.4 8.4 0 0 1 8.4-8.4h.5a8.4 8.4 0 0 1 8.1 7.7z"
        />
      </svg>
    </template>
    <template #icon-library>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
        <path
          d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2.5h7A1.5 1.5 0 0 1 19 10v7a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 3 17z"
        />
      </svg>
    </template>
    <!-- 回收站图标：桶盖 + 桶身，与 mockup 的 data-view="trash" 一致 -->
    <template #icon-trash>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
        <path d="M4 7h16M9 7V5.5A1.5 1.5 0 0 1 10.5 4h3A1.5 1.5 0 0 1 15 5.5V7" />
        <path d="M6 7l1 12a1.5 1.5 0 0 0 1.5 1.4h7A1.5 1.5 0 0 0 17 19l1-12" />
      </svg>
    </template>

    <template #rail-foot>
      <button
        class="rail-btn"
        :data-tip="theme === 'dark' ? '切换到浅色' : '切换到深色'"
        :aria-label="theme === 'dark' ? '切换到浅色' : '切换到深色'"
        @click="toggleTheme"
      >
        <svg v-if="theme === 'dark'" viewBox="0 0 24 24" width="19" height="19" aria-hidden="true">
          <path
            fill="currentColor"
            d="M12 3a9 9 0 1 0 9 9c0-.46-.04-.92-.1-1.36a5.4 5.4 0 0 1-4.4 2.26 5.4 5.4 0 0 1-5.4-5.4c0-1.9.98-3.57 2.46-4.54A9 9 0 0 0 12 3Z"
          />
        </svg>
        <svg v-else viewBox="0 0 24 24" width="19" height="19" aria-hidden="true">
          <circle cx="12" cy="12" r="4.2" fill="currentColor" />
          <path
            stroke="currentColor"
            stroke-width="1.8"
            stroke-linecap="round"
            d="M12 2v2.6M12 19.4V22M4.9 4.9l1.9 1.9M17.2 17.2l1.9 1.9M2 12h2.6M19.4 12H22M4.9 19.1l1.9-1.9M17.2 6.8l1.9-1.9"
          />
        </svg>
      </button>
    </template>

    <template #side>
      <!-- 对话页二级栏：会话列表（持久化在 assets/_sessions/，见 PRD FR-20b） -->
      <div v-if="tab === 'generate'" class="session-list">
        <button class="ghost new-session" @click="newSession">+ 新建会话</button>

        <p v-if="!sessions.length && !sessionNotice" class="muted small session-hint">
          还没有会话。发第一条消息就会自动建一个。
        </p>
        <p v-if="sessionNotice" class="muted small session-hint" :title="sessionNotice">
          会话加载失败
        </p>

        <div v-for="group in sessionGroups" :key="group.label" class="session-group">
          <div class="session-group-label">{{ group.label }}</div>
          <div v-for="s in group.items" :key="s.id" class="session-row">
            <button
              class="session-item"
              :class="{ active: s.id === activeSessionId }"
              :title="s.title"
              @click="switchSession(s.id)"
            >
              <span class="session-name">{{ s.title }}</span>
              <span v-if="s.chapters" class="chip">{{ s.chapters }} 章</span>
            </button>
            <button
              class="session-del"
              title="删除会话（移入回收站，可恢复）"
              aria-label="删除会话"
              @click.stop="removeSession(s.id)"
            >
              <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
                <path
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.7"
                  stroke-linecap="round"
                  d="M5 7h14M10 7V5.5A1.5 1.5 0 0 1 11.5 4h1A1.5 1.5 0 0 1 14 5.5V7M6.5 7l.8 11.2A1.8 1.8 0 0 0 9.1 20h5.8a1.8 1.8 0 0 0 1.8-1.8L17.5 7"
                />
              </svg>
            </button>
          </div>
        </div>

        <!-- 已删除的会话：软删除，可恢复；彻底删除不可恢复 -->
        <details v-if="deletedSessions.length" class="session-trash">
          <summary class="session-group-label">已删除（{{ deletedSessions.length }}）</summary>
          <div v-for="s in deletedSessions" :key="s.id" class="session-row">
            <span class="session-name deleted" :title="s.title">{{ s.title }}</span>
            <button
              class="session-act"
              title="恢复到会话列表"
              aria-label="恢复会话"
              @click="undoRemoveSession(s.id)"
            >
              <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
                <path
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.7"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  d="M4 10a8 8 0 1 1 2.3 5.7M4 10V5m0 5h5"
                />
              </svg>
            </button>
            <button
              class="session-act danger"
              title="从磁盘永久删除，无法恢复"
              aria-label="彻底删除会话"
              @click="purgeRemovedSession(s.id)"
            >
              <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
                <path
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.7"
                  stroke-linecap="round"
                  d="M5 7h14M10 7V5.5A1.5 1.5 0 0 1 11.5 4h1A1.5 1.5 0 0 1 14 5.5V7M6.5 7l.8 11.2A1.8 1.8 0 0 0 9.1 20h5.8a1.8 1.8 0 0 0 1.8-1.8L17.5 7M10 11v5M14 11v5"
                />
              </svg>
            </button>
          </div>
        </details>
      </div>

      <!--
        回收站二级栏：按 mockup 列出各项，点一条主区就切到那一条。
        回收站跨小说，所以这里不分组、直接平铺。
      -->
      <div v-else-if="tab === 'trash'" class="trash-side">
        <div class="session-group-label">删除的记录</div>
        <p v-if="!trashItems.length" class="muted small session-hint">回收站是空的。</p>
        <button
          v-for="item in trashItems"
          :key="item.name"
          class="session-item"
          :class="{ active: item.name === trashSelected }"
          :title="item.label"
          @click="trashSelected = item.name"
        >
          <span class="session-name">{{ item.label }}</span>
          <span class="chip">{{ item.files }} 文件</span>
        </button>
      </div>
    </template>

    <template #main>
      <template v-if="tab === 'generate'">
      <div
        ref="threadEl"
        class="thread"
        :class="{ 'rail-open': !assetDrawerResult && !railCollapsed }"
        @scroll.passive="onThreadScroll"
      >
        <div v-for="m in messages" :id="msgDomId(m.id)" :key="m.id" class="msg" :class="m.role">
          <div v-if="m.role === 'assistant'" class="avatar" aria-hidden="true">AI</div>
          <div class="bubble">
            <template v-if="m.kind === 'text'">
              <p class="msg-text" :class="{ err: m.tone === 'error' }">{{ m.text }}</p>
              <p v-if="m.meta" class="msg-meta">{{ m.meta }}</p>
            </template>

            <ul v-else-if="m.kind === 'steps'" class="steps">
              <li v-for="(s, i) in m.steps" :key="i" :class="s.state">
                <span class="step-icon" aria-hidden="true"></span>
                <span>{{ s.text }}</span>
              </li>
            </ul>

            <ResultView
              v-else-if="m.kind === 'result' && m.result"
              :result="m.result"
              :target-duration="m.dur ?? targetDuration"
              :max-groups="m.maxG ?? maxGroups"
              @open-library="switchToLibrary"
              @open-assets="openAssetDrawer(m, $event)"
            />
          </div>
        </div>
      </div>

      <!-- 提问节点条：抽屉打开时让位，避免与抽屉重叠 -->
      <aside v-if="!assetDrawerResult" class="node-rail" :class="{ collapsed: railCollapsed }">
        <button
          v-if="railCollapsed"
          class="rail-peek"
          title="展开提问节点"
          @click="railCollapsed = false"
        >
          节点 <span v-if="questions.length">{{ questions.length }}</span>
        </button>
        <template v-else>
          <div class="rail-head">
            <span>提问节点 <small>{{ questions.length }}</small></span>
            <button class="rail-close" title="收起节点条" @click="railCollapsed = true">×</button>
          </div>
          <div class="rail-list">
            <p v-if="!questions.length" class="rail-empty">发送章节原文后，这里会出现提问节点</p>
            <button
              v-for="(q, i) in questions"
              :key="q.id"
              class="rail-node"
              :class="{ active: activeNodeId === q.id }"
              :title="q.text"
              @click="scrollToNode(q.id)"
            >
              <span class="rail-dot" aria-hidden="true"></span>
              <span class="rail-body">
                <b>{{ i + 1 }}. {{ nodeLabel(q) }}</b>
                <small v-if="nodeNovel(q)">{{ nodeNovel(q) }}</small>
              </span>
            </button>
          </div>
          <div class="rail-foot">
            <button @click="scrollToBottom">回到最新 ↓</button>
          </div>
        </template>
      </aside>

      <div class="composer">
        <div v-if="showAdvanced" class="composer-panel">
          <p class="sub-title">
            分类补充提示词
            <span class="muted">（各自只作用于本类别，不会串到别的类别上）</span>
          </p>
          <div class="hint-grid">
            <div>
              <label class="field-label" for="character-hint">角色</label>
              <textarea
                id="character-hint"
                v-model="characterHint"
                rows="2"
                placeholder="例：重点写可跨分镜复用的稳定视觉特征"
              ></textarea>
            </div>
            <div>
              <label class="field-label" for="prop-hint">角色道具</label>
              <textarea
                id="prop-hint"
                v-model="propHint"
                rows="2"
                placeholder="例：只登记后文还会再次出现的道具"
              ></textarea>
            </div>
            <div>
              <label class="field-label" for="scene-hint">场景</label>
              <textarea
                id="scene-hint"
                v-model="sceneHint"
                rows="2"
                placeholder="例：光线写具体光源与方向"
              ></textarea>
            </div>
          </div>

          <div class="mode-row">
            <span class="field-label">调用方式</span>
            <label>
              <input type="radio" value="auto" v-model="mode" />
              出全五类 <span class="muted">（两段生成 + 编排）</span>
            </label>
            <label>
              <input type="radio" value="assets_only" v-model="mode" />
              仅资产 <span class="muted">（返修资产时用）</span>
            </label>
            <label>
              <input type="radio" value="per_type" v-model="mode" />
              三类分开 <span class="muted">（对照用）</span>
            </label>
          </div>

          <div class="mode-row">
            <span class="field-label">分镜</span>
            <label>
              单组目标
              <input class="num" type="number" min="4" max="16" v-model.number="targetDuration" />
              秒
            </label>
            <label>
              本次最多
              <input class="num" type="number" min="1" max="20" v-model.number="maxGroups" />
              组
            </label>
            <span class="muted small">一章常常不止一组，超出上限只出前 N 组并标注</span>
          </div>

          <p class="sub-title">
            技能规范
            <span class="muted">
              （不勾选 = 只自动装「声明过类别」的 {{ autoLoadable }} 个）
            </span>
          </p>
          <div class="skill-list">
            <label
              v-for="s in skillOptions"
              :key="s.name"
              class="skill-item"
              :class="{ 'skill-manual': !s.categories.some((c) => c !== 'manual') }"
              :title="s.description"
            >
              <input type="checkbox" :value="s.name" v-model="selectedSkills" />
              <span class="skill-name">{{ s.name }}</span>
              <span class="skill-tag">{{ categoryText(s.categories) }}</span>
              <span v-if="s.refs.length" class="skill-refs">{{ s.refs.length }} 篇细则</span>
            </label>
            <span v-if="!skillOptions.length" class="muted small">技能库为空或加载中…</span>
          </div>
          <p v-if="skillNotice" class="warn">{{ skillNotice }}</p>
        </div>

        <div class="composer-box">
          <!-- 自由对话：一个问题，一个输入框 -->
          <template v-if="composerMode === 'chat'">
            <textarea
              v-model="chatDraft"
              class="composer-input chat-input"
              rows="2"
              placeholder="问点什么……"
              @keydown="onKeydown"
            ></textarea>
          </template>

          <!-- AIGC 制作：小说名 + 逐章卡片（标题与正文分开，标题由用户输入） -->
          <template v-else>
            <!--
              小说名：幽灵行（无边框题注）+ 浮层。
              「用已有 / 新建」表达成换形态——已归档是一个**值**（文字+箭头），
              新建是一个**动作**（要你打字的框）。不额外加边框，避免与
              输入区外框、章节卡片三层横线打架。
            -->
            <div ref="novelPickerEl" class="novel-line">
              <span class="novel-caption">小说</span>

              <!-- 已归档态：静态文字 + 自绘箭头，点了开浮层 -->
              <button
                v-if="!novelCreating"
                class="novel-value"
                :class="{ open: novelPickOpen }"
                title="换一本已归档小说"
                @click="openNovelPicker"
              >
                <span class="novel-name">{{ novelTitle || "选择已归档" }}</span>
                <svg class="novel-chev" viewBox="0 0 24 24" width="11" height="11" aria-hidden="true">
                  <path
                    fill="none"
                    stroke="currentColor"
                    stroke-width="2.2"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    d="M6 9l6 6 6-6"
                  />
                </svg>
              </button>

              <!-- 新建态：原地变成要打字的小框，右侧留一个退回入口 -->
              <template v-else>
                <input
                  ref="novelCreatingEl"
                  v-model="novelTitle"
                  class="novel-new"
                  :class="{ missing: novelNameMissing }"
                  placeholder="输入小说名"
                  @input="novelTouched = true"
                />
                <button class="novel-back" @click="backToPicking">选已有</button>
              </template>

              <!-- 候选加载失败：一个小图标，不用文字撑高整行 -->
              <span
                v-if="novelListNotice"
                class="novel-warn"
                :title="`候选加载失败：${novelListNotice}`"
                >⚠</span
              >

              <!-- 浮层：搜索框 + 列表 + 底部「新建小说」出口 -->
              <div v-if="novelPickOpen" class="novel-pop" @click.stop>
                <div class="novel-pop-search">
                  <input
                    ref="novelSearchEl"
                    v-model="novelQuery"
                    placeholder="搜索已归档小说…"
                    @keydown="onNovelKeydown"
                  />
                </div>
                <div class="novel-pop-list">
                  <p v-if="!filteredNovels.length" class="novel-pop-empty">
                    {{ novelOptions.length ? "没有匹配的小说" : "还没有归档过小说" }}
                  </p>
                  <button
                    v-for="(n, i) in filteredNovels"
                    :key="n.name"
                    class="novel-pop-item"
                    :class="{ active: i === novelActive }"
                    @click="pickNovel(n.name)"
                  >
                    <span class="novel-pop-name">{{ n.name }}</span>
                    <span v-if="n.chapters" class="novel-pop-meta">{{ n.chapters }} 章</span>
                  </button>
                </div>
                <button class="novel-pop-new" @click="startNewNovel">＋ 新建小说</button>
              </div>
            </div>

            <div class="chapter-cards">
              <div v-for="(card, i) in chapterCards" :key="card.key" class="chapter-card">
                <div class="chapter-head">
                  <input
                    v-model="card.title"
                    class="chapter-title"
                    :class="{ missing: card.content.trim() && !card.title.trim() }"
                    placeholder="章节标题"
                  />
                  <button
                    class="chapter-remove"
                    :disabled="chapterCards.length <= 1"
                    title="删除这一章"
                    aria-label="删除这一章"
                    @click="removeChapter(card.key)"
                  >
                    <svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true">
                      <path
                        fill="none"
                        stroke="currentColor"
                        stroke-width="1.9"
                        stroke-linecap="round"
                        d="M6 6l12 12M18 6L6 18"
                      />
                    </svg>
                  </button>
                </div>
                <textarea
                  v-model="card.content"
                  class="composer-input chapter-body"
                  rows="3"
                  placeholder="原文"
                  @keydown="onKeydown"
                ></textarea>
              </div>
              <button class="add-chapter" @click="addChapter">+ 添加章节</button>
            </div>
          </template>

          <div class="composer-actions">
            <button class="gear" @click="showAdvanced = !showAdvanced">
              {{ showAdvanced ? "收起设置" : "高级设置" }}
            </button>
            <!--
              模式切换：两种任务的产出形态不同，塞进一个输入框语义会乱。
              放在高级设置右边、用图标而不是大字按钮——它是「当前用哪种输入」的状态，
              不是每次都要读一遍的按钮；文案留在 title/aria-label 里给读屏与悬浮提示。
            -->
            <div class="mode-icons" role="group" aria-label="输入模式">
              <button
                :class="{ active: composerMode === 'chat' }"
                title="自由对话：就资产库内容问答"
                aria-label="自由对话"
                :aria-pressed="composerMode === 'chat'"
                @click="composerMode = 'chat'"
              >
                <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
                  <path
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.7"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    d="M20 12a7.5 7.5 0 0 1-7.5 7.5H7L3.5 22v-5.2A7.5 7.5 0 0 1 12.5 4.5 7.5 7.5 0 0 1 20 12Z"
                  />
                </svg>
              </button>
              <button
                :class="{ active: composerMode === 'aigc' }"
                title="AIGC 制作：生成分镜、提示词与出图出片"
                aria-label="AIGC 制作"
                :aria-pressed="composerMode === 'aigc'"
                @click="composerMode = 'aigc'"
              >
                <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
                  <path
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.7"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    d="M12 3.5 13.9 9l5.6 1.9-5.6 1.9L12 18.4l-1.9-5.6L4.5 10.9 10.1 9 12 3.5ZM18.5 16l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8.8-2.2Z"
                  />
                </svg>
              </button>
            </div>
            <span class="muted small">
              <template v-if="composerMode === 'chat'">⌘/Ctrl + Enter 发送</template>
              <template v-else>
                ⌘/Ctrl + Enter 发送 · 章节顺序按你添加的顺序
              </template>
            </span>
            <span class="spacer"></span>
            <button v-if="loading" class="cancel" @click="cancelRun">停止</button>
            <button class="send" :disabled="loading" @click="onSendClick">
              {{ loading ? (composerMode === "chat" ? "对话中…" : "生成中…") : "发送" }}
            </button>
          </div>
        </div>
      </div>
      </template>

      <!--
        资产库自己渲染「树栏 + 详情」两栏（见 AssetLibrary.vue 的 .library 栅格）：
        树的选中态、详情正文、出图记录都在同一个组件里，拆开会让状态传递变复杂。
        外壳在资产库视图隐藏自己的侧栏，避免出现两套树。
      -->
      <AssetLibrary
        v-else-if="tab === 'library'"
        :prefer-novel="novelTitle"
        @novels-changed="onNovelRemoved"
      />

      <!--
        回收站是一级视图：`assets/_trash/` 在小说目录之外，删掉整本小说后资产库里
        已经没有那本书，但回收站还要能看到并恢复它——所以它不能塞进资产库内部。
      -->
      <TrashView
        v-else
        :selected="trashSelected"
        @items="onTrashItems"
        @restored="onTrashRestored"
      />
    </template>
  </AppShell>

  <ChapterAssetDrawer
    v-if="assetDrawerResult"
    :open="true"
    :novel="assetDrawerResult.novel_title || novelTitle"
    :result="assetDrawerResult"
    :chapter-index="assetDrawerChapter"
    @update:chapter-index="assetDrawerChapter = $event"
    @close="closeAssetDrawer"
    @open-library="assetDrawerToLibrary"
  />
</template>

<style scoped>
/*
 * 外壳（图标条 / 二级栏 / 栅格 / 遮罩）的样式在 AppShell.vue，
 * 这里只管对话页内部：消息流、气泡、节点条、输入框。
 *
 * 原来的 .wrap 有 max-width: 980px + margin: 0 auto，宽屏下两侧各留一大片空白
 * ——这就是用户说的「两边空白」。布局搬到 AppShell 后彻底没有宽度上限了。
 */
.thread {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  /* 默认不留右侧空间；节点条展开时才让出它的宽度（见 .thread.rail-open）。
     恒定留白会让收起态白掉 200px，窄屏尤其难受。 */
  padding: 22px 2px 26px;
  display: flex;
  flex-direction: column;
  gap: 18px;
  /*
   * 不设 scroll-behavior: smooth。它会把「直接设 scrollTop」也变成平滑动画，
   * 而平滑动画在低性能/无头环境里可能根本不推进——实测点提问节点没反应。
   * 需要平滑时由调用方显式传 behavior，不全局开。
   */
}
/* 节点条展开：右侧让出 172px 浮层 + 两侧 16px 间距。
   收起态只剩一个小胶囊，不需要让位。 */
.thread.rail-open {
  padding-right: 204px;
}

.msg {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  scroll-margin-top: 10px;
}
.msg.user {
  justify-content: flex-end;
}
.avatar {
  flex: none;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 10.5px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
  margin-top: 1px;
}
.bubble {
  min-width: 0;
  max-width: 100%;
  flex: 1;
}
.msg.user .bubble {
  flex: none;
  max-width: 74%;
  background: var(--user-bubble);
  border-radius: 14px 14px 4px 14px;
  padding: 10px 14px;
}
.msg-text {
  margin: 0;
  font-size: 14px;
  line-height: 1.78;
  white-space: pre-wrap;
  word-break: break-word;
  color: var(--fg);
}
.msg.user .msg-text {
  max-height: 168px;
  overflow-y: auto;
  font-size: 13.5px;
  color: var(--fg-secondary);
}
.msg-text.err {
  color: var(--danger);
}
.msg-meta {
  margin: 6px 0 0;
  font-size: 11px;
  color: var(--fg-muted);
}

/* 进度：像助手在一步步报工，不做进度条 */
.steps {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 9px;
}
.steps li {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--fg-muted);
}
.steps li.run {
  color: var(--accent);
}
.step-icon {
  flex: none;
  width: 13px;
  height: 13px;
  margin-top: 3px;
  border-radius: 50%;
  border: 1.5px solid var(--border-strong);
  position: relative;
}
.steps li.run .step-icon {
  border-color: var(--accent-border);
  border-top-color: var(--accent);
  animation: spin 0.8s linear infinite;
}
.steps li.done .step-icon {
  background: var(--accent);
  border-color: var(--accent);
}
.steps li.done .step-icon::after {
  content: "";
  position: absolute;
  left: 3px;
  top: 0.5px;
  width: 4px;
  height: 7px;
  border: solid var(--accent-contrast);
  border-width: 0 1.6px 1.6px 0;
  transform: rotate(42deg);
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

/* ---- 提问节点条 ---- */
/* 提问节点条：抬到**右上角**。原先垂直居中，正好压在对话正文的视线落点上；
   挪到右上后贴住主区边缘，不遮挡正在读的内容，也让「回到最新」始终够得着。 */
.node-rail {
  position: fixed;
  right: 16px;
  top: 16px;
  z-index: 5;
  width: 172px;
  /* 顶部已占 16px，底部再留 16px，中间才是可用高度 */
  max-height: calc(100vh - 32px);
  display: flex;
  flex-direction: column;
  border: 1px solid var(--border-strong, var(--border));
  border-radius: 14px;
  background: var(--bg-subtle);
  box-shadow: var(--shadow);
  overflow: hidden;
}
.node-rail.collapsed {
  width: auto;
  background: transparent;
  border: none;
  box-shadow: none;
}
.rail-peek {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--accent);
  font-size: 12px;
  box-shadow: var(--shadow);
  cursor: pointer;
}
.rail-peek span {
  margin-left: 3px;
  color: var(--fg-muted);
}
.rail-head {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 9px 10px 7px 12px;
  border-bottom: 1px solid var(--border);
  font-size: 12px;
  font-weight: 600;
  color: var(--fg-secondary);
}
.rail-head small {
  color: var(--fg-muted);
  font-weight: 400;
}
.rail-close {
  width: 20px;
  height: 20px;
  line-height: 1;
  padding: 0;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--fg-muted);
  font-size: 16px;
  cursor: pointer;
}
.rail-close:hover {
  background: var(--bg-hover);
  color: var(--fg);
}
.rail-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 7px 6px;
}
.rail-empty {
  margin: 6px 4px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--fg-muted);
}
.rail-node {
  position: relative;
  display: flex;
  align-items: flex-start;
  gap: 8px;
  width: 100%;
  padding: 7px 7px 7px 9px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--fg-secondary);
  text-align: left;
  font-size: 12px;
  line-height: 1.5;
  cursor: pointer;
}
.rail-node:hover {
  background: var(--bg-hover);
}
.rail-node.active {
  background: var(--accent-soft);
  color: var(--accent);
}
.rail-dot {
  flex: none;
  width: 7px;
  height: 7px;
  margin-top: 5px;
  border-radius: 50%;
  border: 1.5px solid var(--border-strong);
  background: var(--bg-subtle);
}
.rail-node.active .rail-dot {
  background: var(--accent);
  border-color: var(--accent);
}
.rail-body {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.rail-body b {
  font-weight: 500;
  word-break: break-all;
}
.rail-body small {
  font-size: 10.5px;
  color: var(--fg-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rail-foot {
  flex: none;
  padding: 6px 8px 8px;
  border-top: 1px solid var(--border);
}
.rail-foot button {
  width: 100%;
  padding: 5px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--bg);
  color: var(--fg-muted);
  font-size: 11.5px;
  cursor: pointer;
}
.rail-foot button:hover {
  border-color: var(--accent-border);
  color: var(--accent);
}

/* ---- 输入区 ---- */
.composer {
  flex: none;
  padding: 0 0 18px;
  background: var(--bg);
}
/* 输入区外框：普通细边框 + 投影撑起层次。
   之前加了内阴影想让边界「更清晰」，实际效果是像刻出来的——阴影读起来是
   「凹陷」，而这里语义上应该是一个浮起来的输入面。去掉内阴影，靠投影即可。 */
.composer-box {
  border: 1px solid var(--border);
  border-radius: 18px;
  padding: 10px;
  background: var(--bg);
  box-shadow: var(--shadow);
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.composer-box:focus-within {
  border-color: var(--accent-border);
  box-shadow:
    var(--shadow),
    0 0 0 3px var(--accent-ring);
}
/* ---- 小说名：幽灵行 ----
   这一行是「这本书叫什么」的题注，不是控件，所以**不描边**：
   页面上已有输入区外框(18px)+章节卡片(14px)两层边框，再加一条会互相打架。
   已归档 = 一个值（文字+箭头），新建 = 一个动作（小框），形式自己表达二选一。 */
.novel-line {
  position: relative; /* 浮层定位基准 */
  /*
   * 必须自建层叠上下文并压过兄弟节点：`.chapter-cards` 有 `overflow-y: auto`，
   * 会形成自己的层叠上下文，而它在 DOM 里排在后面。只给浮层设 z-index 是没用的
   * ——那个 z-index 只在 `.novel-line` 内部生效，跨不到兄弟元素之上，
   * 浮层会被章节卡片整片盖住。这里把整行抬起来才压得住。
   */
  z-index: 30;
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 28px;
  padding: 0 2px 8px;
}
.novel-caption {
  flex: none;
  font-size: 11.5px;
  color: var(--fg-muted);
  letter-spacing: 0.02em;
}
/* 已归档态：静态文字，hover 才浮出底色 —— 安静到几乎忘了它是可点的 */
.novel-value {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  max-width: 320px;
  border: none;
  background: none;
  border-radius: 7px;
  padding: 3px 6px;
  margin-left: -2px;
  color: var(--fg-secondary);
  font-size: 13px;
  font-family: inherit;
  cursor: pointer;
  transition: background 0.12s ease, color 0.12s ease;
}
.novel-value:hover,
.novel-value.open {
  background: var(--bg-hover);
  color: var(--fg);
}
.novel-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.novel-chev {
  flex: none;
  color: var(--fg-muted);
  transition: transform 0.15s ease;
}
.novel-value.open .novel-chev {
  transform: rotate(180deg);
}
/* 新建态：原地变成要打字的小框，这是本行唯一的边框 */
.novel-new {
  flex: 1;
  min-width: 0;
  max-width: 320px;
  box-sizing: border-box;
  border: 1px solid var(--border-strong, var(--border));
  border-radius: 8px;
  outline: none;
  background: var(--bg);
  color: var(--fg);
  font-size: 13px;
  font-family: inherit;
  padding: 3px 8px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.novel-new:focus {
  border-color: var(--accent-border);
  box-shadow: 0 0 0 3px var(--accent-ring);
}
.novel-new.missing {
  border-color: var(--danger, #e5484d);
}
.novel-new.missing::placeholder {
  color: var(--danger, #e5484d);
}
.novel-back {
  flex: none;
  border: none;
  background: none;
  border-radius: 6px;
  padding: 3px 6px;
  color: var(--fg-muted);
  font-size: 12px;
  font-family: inherit;
  cursor: pointer;
}
.novel-back:hover {
  color: var(--accent);
  background: var(--bg-hover);
}
.novel-warn {
  flex: none;
  font-size: 12px;
  color: var(--warning, #b8860b);
  cursor: help;
}

/* ---- 小说名浮层：搜索 + 列表 + 新建出口 ---- */
.novel-pop {
  position: absolute;
  left: 0;
  top: calc(100% - 2px);
  z-index: 1;
  width: 280px;
  max-width: 90vw;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--bg);
  box-shadow: var(--shadow-pop);
  overflow: hidden;
}
.novel-pop-search {
  flex: none;
  padding: 8px;
  border-bottom: 1px solid var(--border);
}
.novel-pop-search input {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid var(--border-strong, var(--border));
  border-radius: 8px;
  outline: none;
  background: var(--bg-subtle);
  color: var(--fg);
  font-size: 12.5px;
  font-family: inherit;
  padding: 6px 9px;
}
.novel-pop-search input:focus {
  border-color: var(--accent-border);
  box-shadow: 0 0 0 3px var(--accent-ring);
}
.novel-pop-list {
  flex: 1;
  min-height: 0;
  max-height: 236px;
  overflow-y: auto;
  padding: 4px;
}
.novel-pop-empty {
  margin: 0;
  padding: 14px 10px;
  color: var(--fg-muted);
  font-size: 12.5px;
  text-align: center;
}
.novel-pop-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  border: none;
  background: none;
  border-radius: 7px;
  padding: 7px 9px;
  color: var(--fg);
  font-size: 13px;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}
.novel-pop-item:hover,
.novel-pop-item.active {
  background: var(--bg-hover);
}
.novel-pop-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.novel-pop-meta {
  flex: none;
  font-size: 11px;
  color: var(--fg-muted);
}
.novel-pop-new {
  flex: none;
  border: none;
  border-top: 1px solid var(--border);
  background: none;
  padding: 9px 12px;
  color: var(--accent);
  font-size: 12.5px;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}
.novel-pop-new:hover {
  background: var(--accent-soft);
}

.composer-input {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid transparent;
  border-radius: 12px;
  outline: none;
  resize: none;
  max-height: 30vh;
  overflow-y: auto;
  padding: 10px 12px;
  font-size: 14px;
  line-height: 1.75;
  font-family: inherit;
  color: var(--fg);
  /* 外框是 --bg（白），这里必须比它**暗**一档才能看出是输入区。
     章节卡片方向相反（卡片浅灰、输入框白），因为容器底色不同——
     同一套「靠色差不用线」的思路，深浅方向由容器决定。 */
  background: var(--bg-subtle);
  transition: border-color 0.15s ease, box-shadow 0.15s ease, background 0.15s ease;
}
.composer-input:focus {
  border-color: var(--accent-border);
  background: var(--bg);
  box-shadow: 0 0 0 3px var(--accent-ring);
}
.composer-input::placeholder {
  color: var(--placeholder);
}
.composer-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding-top: 2px;
}
.spacer {
  flex: 1;
}
.composer-actions .muted.small {
  font-size: 11.5px;
}
button.send {
  padding: 7px 18px;
  font-size: 13.5px;
  border: none;
  border-radius: 9px;
  background: var(--accent);
  color: var(--accent-contrast);
  cursor: pointer;
}
button.send:disabled {
  opacity: 0.45;
  cursor: default;
}
button.cancel {
  padding: 7px 14px;
  font-size: 13px;
  background: var(--bg);
  color: var(--danger);
  border: 1px solid var(--danger-border);
  border-radius: 9px;
  cursor: pointer;
}
button.gear {
  padding: 6px 10px;
  font-size: 12px;
  background: var(--bg-subtle);
  color: var(--fg-secondary);
  border: none;
  border-radius: 8px;
  cursor: pointer;
}
button.gear:hover {
  background: var(--bg-hover);
}

/* ---- 高级设置面板 ---- */
.composer-panel {
  max-height: 44vh;
  overflow-y: auto;
  margin-bottom: 10px;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 0 14px 14px;
  background: var(--bg-subtle);
}
.field-label {
  display: block;
  font-size: 12.5px;
  font-weight: 600;
  margin: 0 0 6px;
}
.sub-title {
  font-size: 12.5px;
  font-weight: 600;
  margin: 14px 0 8px;
}
.hint-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
}
.hint-grid textarea {
  width: 100%;
  box-sizing: border-box;
  padding: 8px 9px;
  font-size: 12.5px;
  line-height: 1.6;
  border: 1px solid var(--border);
  border-radius: 8px;
  font-family: inherit;
  resize: vertical;
  background: var(--bg);
}
.mode-row {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  margin-top: 12px;
  font-size: 12.5px;
}
.mode-row .field-label {
  display: inline;
  margin: 0;
}
.mode-row label {
  cursor: pointer;
}
.num {
  width: 54px;
  padding: 3px 6px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 12.5px;
  margin: 0 4px;
}
.skill-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.skill-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border: 1px solid var(--border);
  border-radius: 999px;
  font-size: 12.5px;
  cursor: pointer;
  background: var(--bg);
}
.skill-item:hover {
  border-color: var(--border-strong);
}
.skill-manual {
  background: var(--bg-inset);
  border-style: dashed;
}
.skill-refs {
  color: var(--fg-muted);
  font-size: 11px;
}
.skill-name {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11.5px;
}
.skill-tag {
  color: var(--fg-muted);
  font-size: 11.5px;
}
.small {
  font-size: 12px;
}
.muted {
  color: var(--fg-muted);
  font-weight: 400;
}
.warn {
  color: var(--warning);
  background: var(--warning-soft);
  border-radius: 8px;
  padding: 9px 12px;
  font-size: 12.5px;
  line-height: 1.6;
}
@media (max-width: 1100px) {
  /* 主区不够宽时节点条改为浮在正文之上，不再挤占正文宽度：
     172px 的浮层在窄屏上会把正文压成一列字，比重叠更难读。 */
  .thread.rail-open {
    padding-right: 2px;
  }
}
@media (max-width: 720px) {
  .hint-grid {
    grid-template-columns: 1fr;
  }
  .msg.user .bubble {
    max-width: 86%;
  }
}
/* ---- 二级栏：会话列表 / 回收站列表 ---- */
.session-list,
.trash-side {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px;
  height: 100%;
  min-height: 0;
  overflow-y: auto;
}
.new-session {
  width: 100%;
  margin-bottom: 6px;
}
.session-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.session-group-label {
  font-size: 11px;
  color: var(--fg-muted);
  padding: 8px 6px 4px;
  letter-spacing: 0.02em;
}
.session-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 7px 9px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: none;
  color: var(--fg);
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}
.session-item:hover {
  background: var(--bg-hover);
}
.session-item.active {
  background: var(--accent-soft);
  border-color: var(--accent-border);
}
.session-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.session-hint {
  margin: 10px 6px 0;
  line-height: 1.6;
}

/* 会话行：删除按钮平时隐身，hover 才浮现（与资产库同一套口径）。
   触屏没有 hover，用 @media (hover: none) 常显，否则删不掉。 */
.session-row {
  position: relative;
  display: flex;
  align-items: center;
}
.session-del,
.session-act {
  flex: none;
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border: none;
  background: none;
  color: var(--fg-muted);
  font-size: 11.5px;
  font-family: inherit;
  cursor: pointer;
  padding: 0;
  border-radius: 4px;
  opacity: 0;
  transition: opacity 0.12s ease;
}
.session-row:hover .session-del,
.session-row:hover .session-act,
.session-del:focus-visible,
.session-act:focus-visible {
  opacity: 1;
}
.session-del:hover,
.session-act.danger:hover {
  color: var(--danger, #e5484d);
  background: var(--bg-hover);
}
.session-act {
  opacity: 1;
}
.session-act:hover {
  background: var(--bg-hover);
}
.session-act.danger {
  color: var(--danger, #e5484d);
}
.session-name.deleted {
  color: var(--fg-muted);
  text-decoration: line-through;
  padding: 7px 9px;
}
.session-trash {
  margin-top: 12px;
  border-top: 1px solid var(--border);
  padding-top: 4px;
}
.session-trash summary {
  cursor: pointer;
  list-style: none;
}
.session-trash summary::-webkit-details-marker {
  display: none;
}

@media (hover: none) {
  .session-del {
    opacity: 1;
  }
}

/* 模式切换：分段控件，两个选项等宽 */
/* 模式图标组：与「高级设置」同高同底色，靠右排在一起。
   选中态用主色描边+填充，未选是静音灰——一眼看出当前在哪个模式。 */
.mode-icons {
  display: flex;
  gap: 2px;
  padding: 2px;
  border-radius: 8px;
  background: var(--bg-subtle);
}
.mode-icons button {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  padding: 0;
  border: none;
  border-radius: 6px;
  background: none;
  color: var(--fg-muted);
  cursor: pointer;
  transition: color 0.12s ease, background 0.12s ease;
}
.mode-icons button:hover {
  color: var(--fg-primary);
  background: var(--bg-hover);
}
.chapter-title.missing {
  border-color: var(--danger, #e5484d);
}
.chapter-title.missing::placeholder {
  color: var(--danger, #e5484d);
}

.mode-icons button.active {
  color: var(--accent, #4f7cff);
  background: var(--bg-elevated, #fff);
  box-shadow: 0 1px 2px rgb(0 0 0 / 8%);
}

/* 章节卡片：标题与正文分开；标题由用户输入，顺序按卡片顺序。
   输入区靠**底色差**而不是描边来区分：卡片是 --bg-subtle（浅灰），
   标题与正文用 --bg（白）自然浮出来。早先两者都是透明块，整张卡糊成一片；
   后来改成满屏实线，又太生硬。底色差是这两者之间那个合适的点。 */
.chapter-cards {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 4px 0 2px;
  max-height: 40vh;
  overflow-y: auto;
}
.chapter-card {
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 9px;
  background: var(--bg-subtle);
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.chapter-head {
  display: flex;
  align-items: center;
  gap: 7px;
}
/* 标题框：**不描边**，靠比卡片更浅的底色区分。
   卡片底是 --bg-subtle（浅灰），输入框用 --bg（白）自然浮出来——
   这比再加一圈线柔和，也不会和卡片边框重复。聚焦时才补边框。 */
.chapter-title {
  flex: 1;
  min-width: 0;
  box-sizing: border-box;
  border: 1px solid transparent;
  border-radius: 10px;
  outline: none;
  background: var(--bg);
  color: var(--fg);
  font-size: 13px;
  font-family: inherit;
  padding: 7px 10px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.chapter-title:focus {
  border-color: var(--accent-border);
  box-shadow: 0 0 0 3px var(--accent-ring);
}
.chapter-title::placeholder {
  color: var(--placeholder);
}
.chapter-remove {
  flex: none;
  border: none;
  background: none;
  color: var(--fg-muted);
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
  padding: 0 4px;
  border-radius: 4px;
}
.chapter-remove:hover:not(:disabled) {
  color: var(--danger, #e5484d);
  background: var(--bg-hover);
}
.chapter-remove:disabled {
  opacity: 0.3;
  cursor: default;
}
.chapter-body {
  box-sizing: border-box;
  border: 1px solid transparent;
  border-radius: 10px;
  background: var(--bg);
  max-height: 22vh;
  font-size: 13px;
  padding: 8px 10px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.chapter-body:focus {
  border-color: var(--accent-border);
  box-shadow: 0 0 0 3px var(--accent-ring);
}
.add-chapter {
  align-self: flex-start;
  border: 1px dashed var(--border);
  background: none;
  color: var(--fg-secondary);
  font-size: 12.5px;
  font-family: inherit;
  padding: 5px 12px;
  border-radius: 7px;
  cursor: pointer;
}
.add-chapter:hover {
  border-color: var(--accent-border);
  color: var(--fg);
  background: var(--bg-hover);
}
.chat-input {
  min-height: 52px;
}
</style>
