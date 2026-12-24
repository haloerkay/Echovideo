<script setup>
/* global defineProps */
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { useUserStore } from "@/store/user";
import {
  approveCommentWatchItem,
  batchApproveCommentWatch,
  batchDismissCommentWatch,
  batchUndoCommentWatch,
  fetchVideoCommentWatch,
  formatRemainingHours,
  formatWatchTime,
  isAbortError,
  notifyCommentWatchUpdated,
  retryCommentWatchItem,
  setVideoCommentWatchEnabled,
  stopVideoCommentWatch,
} from "@/api/commentWatch";

const props = defineProps({ videoId: { type: String, required: true } });
const router = useRouter();
const user = useUserStore();

const QUEUE_TABS = [
  { id: "failed", label: "发送失败", dotClass: "red", countKey: "failed" },
  { id: "manual", label: "需人工", dotClass: "amber", countKey: "manual" },
  { id: "draft", label: "AI 待确认", dotClass: "green", countKey: "draft" },
  { id: "history", label: "已处理", dotClass: "gray", countKey: "history" },
];

const HISTORY_FILTERS = [
  { id: "all", label: "全部" },
  { id: "pending_send", label: "待发送" },
  { id: "sent", label: "已发送" },
  { id: "dismissed", label: "已忽略" },
  { id: "invalid", label: "已失效" },
];

const data = ref(null);
const loading = ref(false);
const saving = ref(false);
const error = ref("");

const requestedTab = ref("auto");
const activeQueue = ref("manual");
const page = ref(1);
const hidePlayerReplied = ref(false);
const historyFilter = ref("all");

const edits = reactive({});
const selectedManualIds = reactive(new Set());
const selectedDraftIds = reactive(new Set());
const uncheckOverrideIds = reactive(new Set());
const expandedReplyIds = reactive(new Set());

const batchConfirmOpen = ref(false);
const batchConfirmWrapRef = ref(null);
const stopModalOpen = ref(false);
const queueBtnRefs = ref([]);

const nowMs = ref(Date.now());
const closedBatchKeys = reactive(new Set());
const undoingKeys = reactive(new Set());
const dismissUndoToasts = ref([]);
const receiptToasts = ref([]);

let session = null;
let loadSeq = 0;
let pollTimer = null;
let tickTimer = null;
let hadActiveServerBatches = false;

const counts = computed(() => ({
  failed: Number(data.value?.counts?.failed) || 0,
  manual: Number(data.value?.counts?.manual) || 0,
  draft: Number(data.value?.counts?.draft) || 0,
  history: Number(data.value?.counts?.history) || 0,
  pending: Number(data.value?.counts?.pending) || 0,
}));

const totalPendingCount = computed(
  () => counts.value.failed + counts.value.manual + counts.value.draft
);

const canSendReply = computed(
  () => Boolean(data.value?.published) && data.value?.state !== "STOPPED"
);

const items = computed(() => (Array.isArray(data.value?.items) ? data.value.items : []));

const selectableManualItems = computed(() =>
  activeQueue.value === "manual" ? items.value.filter((it) => !it.playerReplied) : []
);

const selectableDraftItems = computed(() =>
  activeQueue.value === "draft" ? items.value.filter((it) => !it.playerReplied) : []
);

const selectedManualCount = computed(() => {
  let cnt = 0;
  for (const it of selectableManualItems.value) {
    if (selectedManualIds.has(String(it.commentId))) cnt += 1;
  }
  return cnt;
});

const isAllManualSelected = computed(
  () =>
    selectableManualItems.value.length > 0 &&
    selectedManualCount.value === selectableManualItems.value.length
);

const isManualIndeterminate = computed(
  () =>
    selectedManualCount.value > 0 &&
    selectedManualCount.value < selectableManualItems.value.length
);

const selectedDraftRows = computed(() =>
  selectableDraftItems.value.filter((it) => selectedDraftIds.has(String(it.commentId)))
);

const selectedDraftCount = computed(() => selectedDraftRows.value.length);

const isAllDraftsSelected = computed(
  () =>
    selectableDraftItems.value.length > 0 &&
    selectedDraftCount.value === selectableDraftItems.value.length
);

const isDraftIndeterminate = computed(
  () =>
    selectedDraftCount.value > 0 &&
    selectedDraftCount.value < selectableDraftItems.value.length
);

const selectedEditedDraftCount = computed(
  () => selectedDraftRows.value.filter((it) => isDraftEdited(it)).length
);

const hasInvalidSelectedDraft = computed(() =>
  selectedDraftRows.value.some((it) => {
    const text = replyFor(it).trim();
    return text.length === 0 || text.length > 500;
  })
);

const liveBatches = computed(() => {
  const raw = Array.isArray(data.value?.activeBatches) ? data.value.activeBatches : [];
  return raw
    .map((b, index) => {
      const endMs = Date.parse(b.graceEndsAt);
      const remainingSeconds = Number.isNaN(endMs)
        ? 0
        : Math.max(0, Math.ceil((endMs - nowMs.value) / 1000));
      return {
        batchKey: String(b.batchKey || `batch-${index}`),
        graceEndsAt: b.graceEndsAt,
        commentIds: Array.isArray(b.commentIds) ? b.commentIds.map(String) : [],
        count: Number(b.count) || (Array.isArray(b.commentIds) ? b.commentIds.length : 0),
        remainingSeconds,
        orderLabel: raw.length > 1 ? `第 ${index + 1} 批（${Number(b.count) || 0} 条）` : `本批 ${Number(b.count) || 0} 条回复`,
      };
    })
    .filter((b) => b.remainingSeconds > 0);
});

const visibleBatchToasts = computed(() =>
  liveBatches.value.filter((b) => !closedBatchKeys.has(b.batchKey))
);

const liveDismissUndoToasts = computed(() =>
  dismissUndoToasts.value
    .map((t) => ({
      ...t,
      remainingSeconds: Math.max(0, Math.ceil((t.expiresAt - nowMs.value) / 1000)),
    }))
    .filter((t) => t.remainingSeconds > 0)
);

const statusPill = computed(() => {
  const st = data.value?.state;
  if (st === "ACTIVE") {
    return {
      cls: "tag-brand",
      text: `值守中 · ${formatRemainingHours(data.value?.endsAt, nowMs.value)}`,
    };
  }
  if (st === "PAUSED" || st === "STOPPED") {
    return { cls: "tag-gray", text: "已停止值守" };
  }
  if (st === "ENDED") {
    return { cls: "tag-gray", text: "72h 已结束" };
  }
  return { cls: "tag-gray", text: "未开启" };
});

function resolveSmartTab(c) {
  if ((c?.failed || 0) > 0) return "failed";
  if ((c?.manual || 0) > 0) return "manual";
  if ((c?.draft || 0) > 0) return "draft";
  return "manual";
}

function avatarChar(name) {
  return Array.from(String(name || "用户"))[0] || "用";
}

function replyFor(item) {
  const id = String(item.commentId);
  if (Object.prototype.hasOwnProperty.call(edits, id)) {
    return edits[id];
  }
  return item.approvedText ?? item.draft ?? "";
}

function manualReplyFor(item) {
  const id = String(item.commentId);
  if (Object.prototype.hasOwnProperty.call(edits, id)) {
    return edits[id];
  }
  return item.approvedText ?? item.draft ?? "";
}

function isDraftEdited(item) {
  const current = replyFor(item);
  const original = item.draft ?? "";
  return current !== original;
}

function draftSourceLabel(item) {
  if (item.category === "THANKS") return { cls: "tag-green", text: "内置规则" };
  return { cls: "tag-gray", text: "AI 拟稿" };
}

function historySourceLabel(item) {
  if (item.category === "SUGGESTED") return "AI 拟稿";
  if (item.category === "THANKS") return "内置规则";
  if (item.category === "MANUAL") return "人工处理";
  return "";
}

function historyStateBadge(item) {
  if (item.state === "APPROVED") return { cls: "tag-amber", text: "待发送" };
  if (item.state === "SENT") {
    return {
      cls: "tag-green",
      text: item.playerReplied ? "播放页已回" : "已发送",
    };
  }
  if (item.state === "DISMISSED") return { cls: "tag-gray", text: "已忽略" };
  if (item.state === "INVALID") return { cls: "tag-amber", text: "已失效" };
  return { cls: "tag-gray", text: item.state || "已处理" };
}

function isLongPlayerReply(item) {
  return String(item.playerReplyText || "").length > 80;
}

function isReplyExpanded(commentId) {
  return expandedReplyIds.has(String(commentId));
}

function toggleReplyExpand(commentId) {
  const id = String(commentId);
  if (expandedReplyIds.has(id)) expandedReplyIds.delete(id);
  else expandedReplyIds.add(id);
}

function formattedPlayerReplyText(item) {
  const full = String(item.playerReplyText || "");
  if (full.length <= 80 || isReplyExpanded(item.commentId)) {
    return full;
  }
  return `${full.slice(0, 80)}…`;
}

function clearPageSelections() {
  selectedManualIds.clear();
  selectedDraftIds.clear();
  uncheckOverrideIds.clear();
  batchConfirmOpen.value = false;
}

function pushReceiptToast(text, kind = "receipt") {
  const id = `rcpt_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
  receiptToasts.value.unshift({ id, text, kind });
  if (receiptToasts.value.length > 3) {
    receiptToasts.value.length = 3;
  }
}

function closeReceiptToast(id) {
  receiptToasts.value = receiptToasts.value.filter((t) => t.id !== id);
}

function pushDismissUndoToast({ dismissedIds, batchKey, graceEndsAt } = {}) {
  if (!dismissedIds?.length) {
    pushReceiptToast("忽略未生效，评论状态已变化");
    return;
  }
  const parsedEnd = Date.parse(graceEndsAt);
  if (!batchKey || !(parsedEnd > Date.now())) {
    pushReceiptToast(`已忽略 ${dismissedIds.length} 条，当前无法撤销`);
    return;
  }
  const id = `dundo_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
  dismissUndoToasts.value.unshift({
    id,
    batchKey,
    commentIds: dismissedIds.map(String),
    count: dismissedIds.length,
    expiresAt: parsedEnd,
  });
}

function closeDismissUndoToast(id) {
  dismissUndoToasts.value = dismissUndoToasts.value.filter((t) => t.id !== id);
}

function closeBatchToast(batchKey) {
  closedBatchKeys.add(String(batchKey));
}

async function load(targetSession = session, quiet = false) {
  if (!targetSession) return;
  targetSession.loadController?.abort();
  const loadController = new AbortController();
  targetSession.loadController = loadController;
  const seq = ++loadSeq;

  if (!quiet) {
    loading.value = true;
    error.value = "";
  }

  try {
    const res = await fetchVideoCommentWatch(
      targetSession.videoId,
      {
        tab: requestedTab.value,
        page: page.value,
        hidePlayerReplied: hidePlayerReplied.value,
        historyFilter: historyFilter.value,
      },
      {
        signal: loadController.signal,
        authUserId: targetSession.actor,
      }
    );
    if (session !== targetSession || seq !== loadSeq) return;
    const payload = res?.data || null;
    data.value = payload;
    nowMs.value = Date.now();
    if (payload) {
      const resolved = payload.activeTab || resolveSmartTab(payload.counts);
      activeQueue.value = resolved;
      if (requestedTab.value === "auto") {
        requestedTab.value = resolved;
      }
      // Remove any selected IDs that became playerReplied or left current page
      const activePageIds = new Set(
        (payload.items || [])
          .filter((it) => !it.playerReplied)
          .map((it) => String(it.commentId))
      );
      for (const id of Array.from(selectedManualIds)) {
        if (!activePageIds.has(id)) selectedManualIds.delete(id);
      }
      for (const id of Array.from(selectedDraftIds)) {
        if (!activePageIds.has(id)) selectedDraftIds.delete(id);
      }
      hadActiveServerBatches = Array.isArray(payload.activeBatches) && payload.activeBatches.length > 0;
    }
    if (!quiet) error.value = "";
  } catch (failure) {
    if (isAbortError(failure) || session !== targetSession || seq !== loadSeq) return;
    if (!quiet) {
      error.value = typeof failure === "string" ? failure : "加载失败，请重试";
    }
  } finally {
    if (session === targetSession && seq === loadSeq && !quiet) {
      loading.value = false;
    }
  }
}

function switchQueueTab(tabId) {
  if (!QUEUE_TABS.some((q) => q.id === tabId)) return;
  requestedTab.value = tabId;
  activeQueue.value = tabId;
  page.value = 1;
  clearPageSelections();
  load(session);
}

function onQueueKeydown(event, index) {
  let nextIdx = null;
  if (event.key === "ArrowRight") {
    nextIdx = (index + 1) % QUEUE_TABS.length;
  } else if (event.key === "ArrowLeft") {
    nextIdx = (index - 1 + QUEUE_TABS.length) % QUEUE_TABS.length;
  } else if (event.key === "Home") {
    nextIdx = 0;
  } else if (event.key === "End") {
    nextIdx = QUEUE_TABS.length - 1;
  }
  if (nextIdx === null) return;
  event.preventDefault();
  const nextTab = QUEUE_TABS[nextIdx];
  const btnEl = queueBtnRefs.value[nextIdx];
  if (btnEl && typeof btnEl.focus === "function") {
    btnEl.focus();
  }
  switchQueueTab(nextTab.id);
}

function toggleHidePlayerReplied() {
  hidePlayerReplied.value = !hidePlayerReplied.value;
  page.value = 1;
  clearPageSelections();
  load(session);
}

function selectHistoryFilter(filterId) {
  if (historyFilter.value === filterId) return;
  historyFilter.value = filterId;
  page.value = 1;
  load(session);
}

function changePage(delta) {
  const next = page.value + delta;
  if (next < 1 || loading.value || saving.value) return;
  page.value = next;
  clearPageSelections();
  load(session);
}

function onTextEdit(commentId, value) {
  edits[String(commentId)] = value;
}

function onDraftInput(item, value) {
  const id = String(item.commentId);
  edits[id] = value;
  if (!item.playerReplied && !uncheckOverrideIds.has(id)) {
    selectedDraftIds.add(id);
  }
}

function onDraftCheckboxChange(item, checked) {
  const id = String(item.commentId);
  if (item.playerReplied) return;
  if (checked) {
    selectedDraftIds.add(id);
    uncheckOverrideIds.delete(id);
  } else {
    selectedDraftIds.delete(id);
    if (isDraftEdited(item)) {
      uncheckOverrideIds.add(id);
    }
  }
  if (selectedDraftIds.size === 0) {
    batchConfirmOpen.value = false;
  }
}

function toggleSelectAllDrafts(checked) {
  uncheckOverrideIds.clear();
  selectedDraftIds.clear();
  if (checked) {
    for (const it of selectableDraftItems.value) {
      selectedDraftIds.add(String(it.commentId));
    }
  } else {
    batchConfirmOpen.value = false;
  }
}

function onManualCheckboxChange(item, checked) {
  const id = String(item.commentId);
  if (item.playerReplied) return;
  if (checked) selectedManualIds.add(id);
  else selectedManualIds.delete(id);
}

function toggleSelectAllManual(checked) {
  selectedManualIds.clear();
  if (checked) {
    for (const it of selectableManualItems.value) {
      selectedManualIds.add(String(it.commentId));
    }
  }
}

function goBackToWatchCenter() {
  router?.push({ path: "/platform/comment", query: { tab: "watch" } });
}

async function enableOrResumeWatch() {
  if (!session || saving.value) return;
  const current = session;
  saving.value = true;
  error.value = "";
  try {
    await setVideoCommentWatchEnabled(current.videoId, true, {
      signal: current.controller.signal,
      authUserId: current.actor,
    });
    if (session !== current) return;
    pushReceiptToast("已开启 72 小时评论值守");
    notifyCommentWatchUpdated();
    await load(current);
  } catch (failure) {
    if (!isAbortError(failure) && session === current) {
      error.value = typeof failure === "string" ? failure : "开启值守失败，请重试";
    }
  } finally {
    if (session === current) saving.value = false;
  }
}

function openStopWatchModal() {
  if (saving.value) return;
  stopModalOpen.value = true;
}

function closeStopWatchModal() {
  if (saving.value) return;
  stopModalOpen.value = false;
}

async function confirmStopWatch() {
  if (!session || saving.value) return;
  const current = session;
  saving.value = true;
  error.value = "";
  try {
    const res = await stopVideoCommentWatch(current.videoId, {
      signal: current.controller.signal,
      authUserId: current.actor,
    });
    if (session !== current) return;
    stopModalOpen.value = false;
    if (data.value) {
      data.value = {
        ...data.value,
        state: res?.data?.state || "PAUSED",
      };
    }
    pushReceiptToast("已停止后续新评论巡检，当前已抓取待办仍可继续处理");
    notifyCommentWatchUpdated();
    await load(current);
  } catch (failure) {
    if (!isAbortError(failure) && session === current) {
      error.value = typeof failure === "string" ? failure : "停止值守失败，请重试";
    }
  } finally {
    if (session === current) saving.value = false;
  }
}

async function sendSingleItem(item) {
  if (!session || saving.value || item.playerReplied) return;
  const text = replyFor(item).trim();
  if (!text || text.length > 500) return;
  const current = session;
  const cid = String(item.commentId);
  saving.value = true;
  error.value = "";
  try {
    await approveCommentWatchItem(current.videoId, cid, text, {
      signal: current.controller.signal,
      authUserId: current.actor,
    });
    if (session !== current) return;
    delete edits[cid];
    selectedManualIds.delete(cid);
    selectedDraftIds.delete(cid);
    uncheckOverrideIds.delete(cid);
    pushReceiptToast(`已提交对「${item.authorNickname || "观众"}」的回复`);
    notifyCommentWatchUpdated();
    await load(current);
  } catch (failure) {
    if (!isAbortError(failure) && session === current) {
      error.value = typeof failure === "string" ? failure : "发送失败，请重试";
    }
  } finally {
    if (session === current) saving.value = false;
  }
}

async function retryFailedItem(item) {
  if (!session || saving.value) return;
  const text = replyFor(item).trim();
  if (!text || text.length > 500) return;
  const current = session;
  const cid = String(item.commentId);
  saving.value = true;
  error.value = "";
  try {
    await retryCommentWatchItem(current.videoId, cid, text, {
      signal: current.controller.signal,
      authUserId: current.actor,
    });
    if (session !== current) return;
    delete edits[cid];
    pushReceiptToast(`已重新提交「${item.authorNickname || "观众"}」的回复`);
    notifyCommentWatchUpdated();
    await load(current);
  } catch (failure) {
    if (!isAbortError(failure) && session === current) {
      error.value = typeof failure === "string" ? failure : "重新发送失败，请重试";
    }
  } finally {
    if (session === current) saving.value = false;
  }
}

async function dismissSingleItem(item) {
  if (!session || saving.value || item.playerReplied) return;
  const current = session;
  const cid = String(item.commentId);
  saving.value = true;
  error.value = "";
  try {
    const res = await batchDismissCommentWatch(current.videoId, [cid], {
      signal: current.controller.signal,
      authUserId: current.actor,
    });
    if (session !== current) return;
    selectedManualIds.delete(cid);
    selectedDraftIds.delete(cid);
    pushDismissUndoToast(res?.data ?? {});
    notifyCommentWatchUpdated();
    await load(current);
  } catch (failure) {
    if (!isAbortError(failure) && session === current) {
      error.value = typeof failure === "string" ? failure : "忽略失败，请重试";
    }
  } finally {
    if (session === current) saving.value = false;
  }
}

async function batchDismissSelected(mode) {
  if (!session || saving.value) return;
  const ids =
    mode === "manual"
      ? selectableManualItems.value
          .filter((it) => selectedManualIds.has(String(it.commentId)))
          .map((it) => String(it.commentId))
      : selectedDraftRows.value.map((it) => String(it.commentId));
  if (!ids.length) return;

  const current = session;
  saving.value = true;
  error.value = "";
  batchConfirmOpen.value = false;
  try {
    const res = await batchDismissCommentWatch(current.videoId, ids, {
      signal: current.controller.signal,
      authUserId: current.actor,
    });
    if (session !== current) return;
    if (mode === "manual") selectedManualIds.clear();
    else {
      selectedDraftIds.clear();
      uncheckOverrideIds.clear();
    }
    pushDismissUndoToast(res?.data ?? {});
    notifyCommentWatchUpdated();
    await load(current);
  } catch (failure) {
    if (!isAbortError(failure) && session === current) {
      error.value = typeof failure === "string" ? failure : "批量忽略失败，请重试";
    }
  } finally {
    if (session === current) saving.value = false;
  }
}

function toggleBatchConfirmPopover() {
  if (selectedDraftCount.value === 0 || saving.value || !canSendReply.value || hasInvalidSelectedDraft.value) {
    return;
  }
  batchConfirmOpen.value = !batchConfirmOpen.value;
}

async function confirmBatchApprove() {
  if (!session || saving.value || selectedDraftCount.value === 0) return;
  const payloadItems = selectedDraftRows.value.map((it) => ({
    commentId: String(it.commentId),
    text: replyFor(it).trim(),
  }));
  if (payloadItems.some((p) => !p.text || p.text.length > 500)) return;

  const current = session;
  batchConfirmOpen.value = false;
  saving.value = true;
  error.value = "";
  try {
    const res = await batchApproveCommentWatch(current.videoId, payloadItems, {
      signal: current.controller.signal,
      authUserId: current.actor,
    });
    if (session !== current) return;
    const result = res?.data || {};
    for (const p of payloadItems) {
      delete edits[p.commentId];
      selectedDraftIds.delete(p.commentId);
      uncheckOverrideIds.delete(p.commentId);
    }
    const skipped = Array.isArray(result.skippedItems) ? result.skippedItems : [];
    if (skipped.length > 0) {
      const deletedCount = skipped.filter((s) => s.reason === "DELETED").length;
      const repliedCount = skipped.filter((s) => s.reason === "PLAYER_REPLIED").length;
      pushReceiptToast(
        `已排队 ${Number(result.queuedCount) || 0} 条，跳过 ${skipped.length} 条（已删 ${deletedCount} · 播放页已回 ${repliedCount}）`
      );
    }
    notifyCommentWatchUpdated();
    await load(current);
  } catch (failure) {
    if (!isAbortError(failure) && session === current) {
      error.value = typeof failure === "string" ? failure : "批量发送失败，请重试";
    }
  } finally {
    if (session === current) saving.value = false;
  }
}

function showUndoReceipt(result, dismiss = false) {
  const { revertedCount = 0, alreadySentCount = 0, skippedCount = 0 } = result ?? {};
  const action = dismiss ? "撤销忽略" : "撤回";
  const parts = [revertedCount ? `已${action} ${revertedCount} 条` : `${action}未生效`];
  if (alreadySentCount) parts.push(`${alreadySentCount} 条已发出`);
  if (skippedCount) parts.push(`${skippedCount} 条已过期或状态已变化`);
  pushReceiptToast(parts.join("，"));
}

async function undoApproveBatch(batch) {
  if (!session || !batch || undoingKeys.has(batch.batchKey)) return;
  const current = session;
  undoingKeys.add(batch.batchKey);
  try {
    const res = await batchUndoCommentWatch(
      current.videoId,
      {
        commentIds: batch.commentIds,
        opType: "approve",
        batchKey: batch.batchKey,
      },
      {
        signal: current.controller.signal,
        authUserId: current.actor,
      }
    );
    if (session !== current) return;
    closedBatchKeys.delete(batch.batchKey);
    showUndoReceipt(res?.data);
    notifyCommentWatchUpdated();
    await load(current);
  } catch (failure) {
    if (!isAbortError(failure) && session === current) {
      error.value = typeof failure === "string" ? failure : "撤回批次失败，请重试";
    }
  } finally {
    undoingKeys.delete(batch.batchKey);
  }
}

async function undoDismissToast(toast) {
  if (!session || !toast || undoingKeys.has(toast.id)) return;
  const current = session;
  undoingKeys.add(toast.id);
  try {
    const res = await batchUndoCommentWatch(
      current.videoId,
      {
        commentIds: toast.commentIds,
        opType: "dismiss",
        batchKey: toast.batchKey,
      },
      {
        signal: current.controller.signal,
        authUserId: current.actor,
      }
    );
    if (session !== current) return;
    closeDismissUndoToast(toast.id);
    showUndoReceipt(res?.data, true);
    notifyCommentWatchUpdated();
    await load(current);
  } catch (failure) {
    if (!isAbortError(failure) && session === current) {
      error.value = typeof failure === "string" ? failure : "撤销忽略失败，请重试";
    }
  } finally {
    undoingKeys.delete(toast.id);
  }
}

function handleDocumentPointerDown(event) {
  if (
    batchConfirmOpen.value &&
    batchConfirmWrapRef.value &&
    !batchConfirmWrapRef.value.contains(event.target)
  ) {
    batchConfirmOpen.value = false;
  }
}

function handleDocumentKeydown(event) {
  if (event.key === "Escape") {
    if (batchConfirmOpen.value) {
      batchConfirmOpen.value = false;
    } else if (stopModalOpen.value && !saving.value) {
      stopModalOpen.value = false;
    }
  }
}

watch(
  () => [props.videoId, user.isLogin, user.user?.userId],
  ([videoId, loggedIn, actor]) => {
    session?.controller.abort();
    session?.loadController?.abort();
    data.value = null;
    loading.value = false;
    saving.value = false;
    error.value = "";
    requestedTab.value = "auto";
    activeQueue.value = "manual";
    page.value = 1;
    hidePlayerReplied.value = false;
    historyFilter.value = "all";
    stopModalOpen.value = false;
    clearPageSelections();
    expandedReplyIds.clear();
    closedBatchKeys.clear();
    undoingKeys.clear();
    dismissUndoToasts.value = [];
    receiptToasts.value = [];
    for (const k of Object.keys(edits)) delete edits[k];

    session = loggedIn
      ? {
          videoId: String(videoId),
          actor,
          controller: new AbortController(),
          loadController: null,
        }
      : null;
    load(session);
  },
  { immediate: true }
);

onMounted(() => {
  if (typeof document !== "undefined") {
    document.addEventListener("mousedown", handleDocumentPointerDown);
    document.addEventListener("keydown", handleDocumentKeydown);
  }
  tickTimer = setInterval(() => {
    nowMs.value = Date.now();
    if (hadActiveServerBatches && liveBatches.value.length === 0 && session && !saving.value && !loading.value) {
      hadActiveServerBatches = false;
      notifyCommentWatchUpdated();
      load(session, true);
    }
  }, 1000);
  pollTimer = setInterval(() => {
    if (
      session &&
      !saving.value &&
      !loading.value &&
      (typeof document === "undefined" || !document.hidden) &&
      (data.value?.state === "ACTIVE" ||
        liveBatches.value.length > 0 ||
        items.value.some((it) => it.state === "APPROVED"))
    ) {
      load(session, true);
    }
  }, 10000);
});

onBeforeUnmount(() => {
  loadSeq += 1;
  session?.controller.abort();
  session?.loadController?.abort();
  session = null;
  clearInterval(pollTimer);
  clearInterval(tickTimer);
  if (typeof document !== "undefined") {
    document.removeEventListener("mousedown", handleDocumentPointerDown);
    document.removeEventListener("keydown", handleDocumentKeydown);
  }
});
</script>

<template>
  <section class="watch-workbench">
    <div class="wb-breadcrumb-bar">
      <div class="wb-title-wrap">
        <button
          type="button"
          class="btn btn-icon"
          aria-label="返回 AI 值守中心"
          title="返回 AI 值守中心"
          @click="goBackToWatchCenter"
        >
          <svg aria-hidden="true" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M19 12H5m7-7-7 7 7 7" />
          </svg>
        </button>
        <h1 class="wb-video-title">{{ data?.videoTitle || "评论值守" }}</h1>
        <span v-if="data?.available" class="tag" :class="statusPill.cls">{{
          statusPill.text
        }}</span>
      </div>

      <div v-if="data?.available && data.published" class="wb-top-actions">
        <button
          v-if="data.state === 'ACTIVE'"
          type="button"
          class="btn btn-sm"
          :disabled="saving || loading"
          @click="openStopWatchModal"
        >
          停止值守
        </button>
        <button
          v-else-if="data.state === 'PAUSED' || data.state === 'ENDED' || data.state === 'STOPPED'"
          type="button"
          class="btn btn-primary btn-sm"
          :disabled="saving || loading"
          @click="enableOrResumeWatch"
        >
          重新开启
        </button>
        <button
          v-else
          type="button"
          class="btn btn-primary btn-sm"
          :disabled="saving || loading"
          @click="enableOrResumeWatch"
        >
          开启值守
        </button>
      </div>
    </div>

    <div v-if="error" class="wb-error-banner" role="alert">
      <span>{{ error }}</span>
      <button type="button" class="btn btn-sm" @click="load(session)">重试</button>
    </div>

    <div v-if="loading && !data" class="wb-loading-box" role="status">
      正在加载值守工作台…
    </div>

    <div v-else-if="data && !data.available" class="wb-unavailable-box">
      此站点尚未启用评论值守。
    </div>

    <div v-else-if="data?.available" class="wb-shell">
      <div class="wb-command-bar" role="toolbar" aria-label="评论值守队列与操作">
        <div class="queue-segmented" role="group" aria-label="评论处理队列">
          <button
            v-for="(q, idx) in QUEUE_TABS"
            :key="q.id"
            :ref="(el) => { if (el) queueBtnRefs[idx] = el; }"
            type="button"
            class="queue-btn"
            :aria-pressed="activeQueue === q.id"
            :tabindex="activeQueue === q.id ? 0 : -1"
            @click="switchQueueTab(q.id)"
            @keydown="onQueueKeydown($event, idx)"
          >
            <span class="q-dot" :class="q.dotClass" aria-hidden="true" />
            <span>{{ q.label }}</span>
            <span class="q-count" :class="q.dotClass">{{ counts[q.countKey] }}</span>
          </button>
        </div>

        <div v-if="activeQueue === 'failed'" class="wb-cmd-group">
          <span class="wb-failed-note">仅支持单条修改重发或忽略（不含批量发送）</span>
        </div>

        <div v-else-if="activeQueue === 'manual'" class="wb-cmd-group">
          <label class="cb-label">
            <input
              type="checkbox"
              class="cb-modern"
              :checked="isAllManualSelected"
              :indeterminate.prop="isManualIndeterminate"
              :disabled="selectableManualItems.length === 0 || saving"
              @change="toggleSelectAllManual($event.target.checked)"
            />
            <span>全选</span>
          </label>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="selectedManualCount === 0 || saving"
            @click="batchDismissSelected('manual')"
          >
            忽略 ({{ selectedManualCount }})
          </button>
          <span role="separator" aria-orientation="vertical" class="wb-toolbar-sep" />
          <button
            type="button"
            class="btn btn-sm"
            :disabled="loading || saving"
            @click="toggleHidePlayerReplied"
          >
            {{ hidePlayerReplied ? "显示已回" : "隐藏已回" }}
          </button>
        </div>

        <div v-else-if="activeQueue === 'draft'" class="wb-cmd-group">
          <label class="cb-label">
            <input
              type="checkbox"
              class="cb-modern"
              :checked="isAllDraftsSelected"
              :indeterminate.prop="isDraftIndeterminate"
              :disabled="selectableDraftItems.length === 0 || saving"
              @change="toggleSelectAllDrafts($event.target.checked)"
            />
            <span>全选本页</span>
          </label>
          <span class="tag tag-brand">{{ selectedDraftCount }} / 20</span>
          <span role="separator" aria-orientation="vertical" class="wb-toolbar-sep" />
          <button
            type="button"
            class="btn btn-sm"
            :disabled="selectedDraftCount === 0 || saving"
            @click="batchDismissSelected('draft')"
          >
            忽略 ({{ selectedDraftCount }})
          </button>

          <div ref="batchConfirmWrapRef" class="confirm-popover-anchor">
            <button
              type="button"
              class="btn btn-primary btn-sm"
              :disabled="
                selectedDraftCount === 0 ||
                saving ||
                !canSendReply ||
                hasInvalidSelectedDraft
              "
              :aria-expanded="batchConfirmOpen"
              @click="toggleBatchConfirmPopover"
            >
              批量发送 ({{ selectedDraftCount }})
            </button>

            <div
              v-if="batchConfirmOpen"
              class="confirm-popover"
              role="dialog"
              aria-label="批量发送确认"
            >
              <div class="confirm-pop-title">
                确认发出 {{ selectedDraftCount }} 条回复？
              </div>
              <div class="confirm-pop-desc">
                含已改字 <strong>{{ selectedEditedDraftCount }}</strong> 条，10 秒内可撤回
              </div>
              <div class="confirm-pop-actions">
                <button
                  type="button"
                  class="btn btn-sm"
                  @click="batchConfirmOpen = false"
                >
                  取消
                </button>
                <button
                  type="button"
                  class="btn btn-primary btn-sm"
                  :disabled="saving"
                  @click="confirmBatchApprove"
                >
                  确认发送
                </button>
              </div>
            </div>
          </div>
        </div>

        <div v-else-if="activeQueue === 'history'" class="wb-cmd-group">
          <div class="history-subfilter-bar" role="group" aria-label="已处理子状态筛选">
            <button
              v-for="f in HISTORY_FILTERS"
              :key="f.id"
              type="button"
              class="seg-btn"
              :class="{ active: historyFilter === f.id }"
              :aria-pressed="historyFilter === f.id"
              @click="selectHistoryFilter(f.id)"
            >
              {{
                f.id === "pending_send" && liveBatches.length > 0
                  ? `待发送 (${liveBatches.length})`
                  : f.label
              }}
            </button>
          </div>
        </div>
      </div>

      <div v-if="data.state === 'PAUSED'" class="stopped-banner-strip">
        <span>已手动停止后续新评论巡检；当前未处理待办仍可在各队列中继续处理完毕。</span>
        <button
          v-if="data.published"
          type="button"
          class="btn btn-sm"
          :disabled="saving"
          @click="enableOrResumeWatch"
        >
          重新开启值守
        </button>
      </div>
      <div v-else-if="data.state === 'NONE' || data.state === 'STOPPED'" class="stopped-banner-strip">
        <span>当前未开启新评论自动巡检，开启后将自动收集接下来 72 小时的新评论。</span>
        <button
          v-if="data.published"
          type="button"
          class="btn btn-sm"
          :disabled="saving"
          @click="enableOrResumeWatch"
        >
          开启评论值守
        </button>
      </div>

      <div class="wb-feed-stage">
        <div
          v-if="
            activeQueue === 'history' &&
            liveBatches.length > 0 &&
            (historyFilter === 'all' || historyFilter === 'pending_send')
          "
          class="history-grace-banner"
        >
          <div class="history-grace-heading">10 秒倒计时发帖队列</div>
          <div
            v-for="batch in liveBatches"
            :key="batch.batchKey"
            class="history-grace-row"
          >
            <span>
              <strong>{{ batch.orderLabel }}</strong> · 将在
              <strong>{{ batch.remainingSeconds }} 秒</strong> 后发出
            </span>
            <button
              type="button"
              class="btn btn-sm"
              :disabled="undoingKeys.has(batch.batchKey)"
              @click="undoApproveBatch(batch)"
            >
              撤销该批
            </button>
          </div>
        </div>

        <div v-if="loading && !items.length" class="empty-state-box" role="status">
          <div class="empty-state-title">正在加载队列记录…</div>
        </div>

        <div
          v-else-if="
            !items.length &&
            !(activeQueue === 'history' && historyFilter === 'pending_send' && liveBatches.length > 0)
          "
          class="empty-state-box"
        >
          <div class="empty-state-title">
            {{
              activeQueue === "failed"
                ? "当前没有发送失败的记录"
                : activeQueue === "manual"
                ? "需人工队列已全部处理完毕"
                : activeQueue === "draft"
                ? "当前没有待确认的草稿"
                : "该分类下暂无已处理记录"
            }}
          </div>
        </div>

        <template v-else-if="activeQueue === 'failed'">
          <article
            v-for="item in items"
            :key="item.commentId"
            class="comment-row"
          >
            <div class="comment-head">
              <div class="comment-author">
                <span class="avatar-circle failed-avatar">{{
                  avatarChar(item.authorNickname)
                }}</span>
                <span class="comment-name">{{ item.authorNickname || "用户" }}</span>
                <time class="comment-time">{{ formatWatchTime(item.createdAt) }}</time>
              </div>
              <div class="comment-tags">
                <span class="tag tag-red">发送失败</span>
              </div>
            </div>
            <p class="comment-body">{{ item.content ?? "原评论已删除" }}</p>
            <div class="fail-reason-strip">
              <span><strong>失败原因：</strong>{{ item.failReason || "发送请求失败，请修改或重试" }}</span>
            </div>
            <div class="reply-inline-bar">
              <div class="reply-input-wrap">
                <input
                  class="reply-input"
                  maxlength="500"
                  :disabled="saving"
                  :value="replyFor(item)"
                  placeholder="修改回复内容后重新发送"
                  @input="onTextEdit(item.commentId, $event.target.value)"
                />
                <span class="char-counter-inline">{{ replyFor(item).length }}/500</span>
              </div>
              <button
                type="button"
                class="btn btn-sm"
                :disabled="saving"
                @click="dismissSingleItem(item)"
              >
                忽略
              </button>
              <button
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="
                  saving ||
                  !canSendReply ||
                  !replyFor(item).trim() ||
                  replyFor(item).length > 500
                "
                @click="retryFailedItem(item)"
              >
                重新发送
              </button>
            </div>
          </article>
        </template>

        <template v-else-if="activeQueue === 'manual'">
          <article
            v-for="item in items"
            :key="item.commentId"
            class="comment-row"
            :class="{ 'grayed-out': item.playerReplied }"
          >
            <div class="comment-head">
              <div class="comment-author">
                <label class="cb-hit" :aria-label="`选择 ${item.authorNickname || '用户'} 的评论`">
                  <input
                    type="checkbox"
                    class="cb-modern"
                    :disabled="item.playerReplied || saving"
                    :checked="!item.playerReplied && selectedManualIds.has(String(item.commentId))"
                    @change="onManualCheckboxChange(item, $event.target.checked)"
                  />
                </label>
                <span class="avatar-circle" :class="{ 'gray-avatar': item.playerReplied }">{{
                  avatarChar(item.authorNickname)
                }}</span>
                <span class="comment-name">{{ item.authorNickname || "用户" }}</span>
                <time class="comment-time">{{ formatWatchTime(item.createdAt) }}</time>
              </div>
              <div class="comment-tags">
                <span
                  v-if="(item.content || '').length > 600"
                  class="tag tag-gray"
                >超长评 (&gt;600字)</span>
                <span v-if="item.playerReplied" class="tag tag-green">播放页已回</span>
                <span v-else class="tag tag-amber">需人工处理</span>
              </div>
            </div>

            <p class="comment-body">{{ item.content ?? "原评论已删除" }}</p>

            <div v-if="item.playerReplied" class="player-reply-box">
              <span>
                <strong>播放页已回{{ item.playerReplyAt ? `（${formatWatchTime(item.playerReplyAt)}）` : "" }}：</strong>{{ formattedPlayerReplyText(item) }}
              </span>
              <button
                v-if="isLongPlayerReply(item)"
                type="button"
                class="btn btn-icon-xs expand-reply-btn"
                :class="{ expanded: isReplyExpanded(item.commentId) }"
                :aria-expanded="isReplyExpanded(item.commentId)"
                :aria-label="isReplyExpanded(item.commentId) ? '收起完整回复' : '展开完整回复'"
                :title="isReplyExpanded(item.commentId) ? '收起完整回复' : '展开完整回复'"
                @click="toggleReplyExpand(item.commentId)"
              >
                <svg aria-hidden="true" viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.2">
                  <path d="m6 9 6 6 6-6" />
                </svg>
              </button>
            </div>

            <div class="reply-inline-bar">
              <div class="reply-input-wrap">
                <input
                  v-if="item.playerReplied"
                  class="reply-input"
                  disabled
                  value="播放页已回"
                />
                <template v-else>
                  <input
                    class="reply-input"
                    maxlength="500"
                    :disabled="saving"
                    placeholder="输入回复内容"
                    :value="manualReplyFor(item)"
                    @input="onTextEdit(item.commentId, $event.target.value)"
                  />
                  <span class="char-counter-inline">{{ manualReplyFor(item).length }}/500</span>
                </template>
              </div>
              <button
                type="button"
                class="btn btn-sm"
                :disabled="item.playerReplied || saving"
                @click="dismissSingleItem(item)"
              >
                忽略
              </button>
              <button
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="
                  item.playerReplied ||
                  saving ||
                  !canSendReply ||
                  !manualReplyFor(item).trim() ||
                  manualReplyFor(item).length > 500
                "
                @click="sendSingleItem(item)"
              >
                发送
              </button>
            </div>
          </article>
        </template>

        <template v-else-if="activeQueue === 'draft'">
          <article
            v-for="item in items"
            :key="item.commentId"
            class="comment-row"
            :class="{
              'grayed-out': item.playerReplied,
              'edited-row': !item.playerReplied && isDraftEdited(item),
              'selected-row': !item.playerReplied && selectedDraftIds.has(String(item.commentId)),
            }"
          >
            <div class="comment-head">
              <div class="comment-author">
                <label class="cb-hit" :aria-label="`选择 ${item.authorNickname || '用户'} 的草稿`">
                  <input
                    type="checkbox"
                    class="cb-modern"
                    :disabled="item.playerReplied || saving"
                    :checked="!item.playerReplied && selectedDraftIds.has(String(item.commentId))"
                    @change="onDraftCheckboxChange(item, $event.target.checked)"
                  />
                </label>
                <span class="avatar-circle" :class="{ 'gray-avatar': item.playerReplied }">{{
                  avatarChar(item.authorNickname)
                }}</span>
                <span class="comment-name">{{ item.authorNickname || "用户" }}</span>
                <time class="comment-time">{{ formatWatchTime(item.createdAt) }}</time>
              </div>
              <div class="comment-tags">
                <span v-if="item.playerReplied" class="tag tag-green">播放页已回</span>
                <span v-if="!item.playerReplied && isDraftEdited(item)" class="tag tag-brand">
                  已改字
                </span>
                <span class="tag" :class="draftSourceLabel(item).cls">
                  {{ draftSourceLabel(item).text }}
                </span>
              </div>
            </div>

            <p class="comment-body">{{ item.content ?? "原评论已删除" }}</p>

            <div v-if="item.playerReplied" class="player-reply-box">
              <span>
                <strong>播放页已回{{ item.playerReplyAt ? `（${formatWatchTime(item.playerReplyAt)}）` : "" }}：</strong>{{ formattedPlayerReplyText(item) }}
              </span>
              <button
                v-if="isLongPlayerReply(item)"
                type="button"
                class="btn btn-icon-xs expand-reply-btn"
                :class="{ expanded: isReplyExpanded(item.commentId) }"
                :aria-expanded="isReplyExpanded(item.commentId)"
                :aria-label="isReplyExpanded(item.commentId) ? '收起完整回复' : '展开完整回复'"
                :title="isReplyExpanded(item.commentId) ? '收起完整回复' : '展开完整回复'"
                @click="toggleReplyExpand(item.commentId)"
              >
                <svg aria-hidden="true" viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2.2">
                  <path d="m6 9 6 6 6-6" />
                </svg>
              </button>
            </div>

            <div class="reply-inline-bar">
              <div class="reply-input-wrap">
                <input
                  v-if="item.playerReplied"
                  class="reply-input"
                  disabled
                  value="播放页已回"
                />
                <template v-else>
                  <input
                    class="reply-input"
                    maxlength="500"
                    :disabled="saving"
                    :value="replyFor(item)"
                    @input="onDraftInput(item, $event.target.value)"
                  />
                  <span class="char-counter-inline">{{ replyFor(item).length }}/500</span>
                </template>
              </div>
              <button
                type="button"
                class="btn btn-sm"
                :disabled="item.playerReplied || saving"
                @click="dismissSingleItem(item)"
              >
                忽略
              </button>
              <button
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="
                  item.playerReplied ||
                  saving ||
                  !canSendReply ||
                  !replyFor(item).trim() ||
                  replyFor(item).length > 500
                "
                @click="sendSingleItem(item)"
              >
                发送
              </button>
            </div>
          </article>
        </template>

        <template v-else-if="activeQueue === 'history'">
          <article
            v-for="item in items"
            :key="item.commentId"
            class="comment-row"
          >
            <div class="comment-head">
              <div class="comment-author">
                <span class="avatar-circle gray-avatar">{{
                  avatarChar(item.authorNickname)
                }}</span>
                <span class="comment-name">{{ item.authorNickname || "用户" }}</span>
                <time class="comment-time">{{ formatWatchTime(item.createdAt) }}</time>
              </div>
              <div class="comment-tags">
                <span v-if="historySourceLabel(item)" class="tag tag-gray">
                  {{ historySourceLabel(item) }}
                </span>
                <span class="tag" :class="historyStateBadge(item).cls">
                  {{ historyStateBadge(item).text }}
                </span>
              </div>
            </div>
            <p class="comment-body">{{ item.content ?? "原评论已删除" }}</p>
            <div
              v-if="item.playerReplyText || item.approvedText"
              class="history-reply-quote"
            >
              <span>{{
                item.playerReplied && item.playerReplyText
                  ? `播放页回复：${item.playerReplyText}`
                  : `回复内容：${item.approvedText}`
              }}</span>
            </div>
          </article>
        </template>
      </div>

      <footer v-if="page > 1 || data.hasMore" class="wb-pagination">
        <button
          type="button"
          class="btn btn-sm"
          :disabled="loading || saving || page <= 1"
          @click="changePage(-1)"
        >
          上一页
        </button>
        <span class="wb-page-num">第 {{ page }} 页</span>
        <button
          type="button"
          class="btn btn-sm"
          :disabled="loading || saving || !data.hasMore"
          @click="changePage(1)"
        >
          下一页
        </button>
      </footer>
    </div>

    <div
      v-if="stopModalOpen"
      class="modal-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="stop-watch-modal-title"
      @click.self="closeStopWatchModal"
    >
      <div class="dialog-card" :class="{ danger: totalPendingCount > 0 }">
        <div class="dialog-head">
          <div>
            <h2 id="stop-watch-modal-title" class="dialog-title">
              {{
                totalPendingCount > 0
                  ? `停止值守？当前仍有 ${totalPendingCount} 条未处理待办`
                  : "确认停止评论值守？"
              }}
            </h2>
            <div v-if="data?.videoTitle" class="dialog-sub">{{ data.videoTitle }}</div>
          </div>
          <button
            type="button"
            class="btn btn-icon"
            aria-label="关闭窗口"
            title="关闭"
            :disabled="saving"
            @click="closeStopWatchModal"
          >
            <svg aria-hidden="true" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>
        <div class="dialog-body">
          <div class="dialog-notice-box" :class="{ amber: totalPendingCount > 0 }">
            <strong>停止后将按以下方式处理：</strong><br />
            1. 立即停止后续 72 小时新评论自动巡检；<br />
            2. 当前已抓取的 <strong>{{ totalPendingCount }} 条待处理记录</strong>（含发送失败、需人工与 AI 待确认）完整保留，可继续处理，不会清零；<br />
            3. 正在 10 秒倒计时的已批准批次仍可随时撤回，或按倒计时照常发出。
          </div>
        </div>
        <div class="dialog-footer">
          <button
            type="button"
            class="btn"
            :disabled="saving"
            @click="closeStopWatchModal"
          >
            继续值守
          </button>
          <button
            type="button"
            class="btn btn-danger-outline"
            :disabled="saving"
            @click="confirmStopWatch"
          >
            确认停止值守
          </button>
        </div>
      </div>
    </div>

    <div
      v-if="visibleBatchToasts.length || liveDismissUndoToasts.length || receiptToasts.length"
      class="wb-toast-stack"
      role="region"
      aria-label="操作反馈与撤回通知"
    >
      <div
        v-for="batch in visibleBatchToasts"
        :key="batch.batchKey"
        class="toast-card toast-undo"
      >
        <div class="toast-row-inner">
          <span class="toast-msg">
            <strong>{{ batch.orderLabel }}</strong>将在
            <strong>{{ batch.remainingSeconds }} 秒</strong>后发出
          </span>
          <div class="toast-actions">
            <button
              type="button"
              class="btn btn-sm"
              :disabled="undoingKeys.has(batch.batchKey)"
              @click="undoApproveBatch(batch)"
            >
              撤销
            </button>
            <button
              type="button"
              class="btn btn-icon-xs"
              aria-label="关闭通知"
              title="关闭"
              @click="closeBatchToast(batch.batchKey)"
            >
              ×
            </button>
          </div>
        </div>
      </div>

      <div
        v-for="dToast in liveDismissUndoToasts"
        :key="dToast.id"
        class="toast-card toast-undo"
      >
        <div class="toast-row-inner">
          <span class="toast-msg">
            已忽略 <strong>{{ dToast.count }}</strong> 条记录，<strong>{{ dToast.remainingSeconds }} 秒</strong>内可撤销
          </span>
          <div class="toast-actions">
            <button
              type="button"
              class="btn btn-sm"
              :disabled="undoingKeys.has(dToast.id)"
              @click="undoDismissToast(dToast)"
            >
              撤销
            </button>
            <button
              type="button"
              class="btn btn-icon-xs"
              aria-label="关闭通知"
              title="关闭"
              @click="closeDismissUndoToast(dToast.id)"
            >
              ×
            </button>
          </div>
        </div>
      </div>

      <div
        v-for="rToast in receiptToasts"
        :key="rToast.id"
        class="toast-card toast-receipt"
      >
        <div class="toast-row-inner">
          <span class="toast-msg">{{ rToast.text }}</span>
          <button
            type="button"
            class="btn btn-icon-xs"
            aria-label="关闭通知"
            title="关闭"
            @click="closeReceiptToast(rToast.id)"
          >
            ×
          </button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.watch-workbench {
  --brand: #b45538;
  --brand-hover: #9f462b;
  --brand-soft: #fdf2ee;
  --brand-border: #f0cfc3;
  --bg-command: #eef2f7;
  --bg-slot: #e2e7f0;
  --red: #d93025;
  --red-soft: #fef2f2;
  --red-border: #fecaca;
  --amber: #b45309;
  --amber-soft: #fffbeb;
  --amber-border: #fde68a;
  --green: #15803d;
  --green-soft: #f0fdf4;
  --green-border: #bbf7d0;
  --border: #dfe4ec;
  --border-strong: #cdd4e0;
  --text-main: #181b20;
  --text-sub: #525965;
  --text-muted: #7f8794;
  --icon-cb-check: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='white' stroke-width='3.2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M20 6 9 17 4 12'/%3E%3C/svg%3E");
  --icon-cb-dash: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='white' stroke-width='3.6' stroke-linecap='round'%3E%3Cpath d='M5 12h14'/%3E%3C/svg%3E");
  padding: 20px 26px 32px;
  color: var(--text-main);
  box-sizing: border-box;
}

.wb-breadcrumb-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 2px 2px 12px;
}

.wb-title-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.wb-video-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--text-main);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.wb-top-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.wb-error-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  margin-bottom: 12px;
  border-radius: 8px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: #991b1b;
  font-size: 13px;
}

.wb-loading-box,
.wb-unavailable-box {
  padding: 36px 20px;
  text-align: center;
  color: var(--text-sub);
  background: #ffffff;
  border: 1px solid var(--border);
  border-radius: 10px;
}

.wb-shell {
  background: #ffffff;
  border: 1px solid #d5dce7;
  border-radius: 11px;
  box-shadow: 0 3px 12px rgba(15, 23, 42, 0.05);
  overflow: visible;
}

.wb-command-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 11px 16px;
  background: var(--bg-command);
  border-bottom: 1px solid #d5dce7;
  border-radius: 10px 10px 0 0;
  flex-wrap: wrap;
}

.wb-cmd-group {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.wb-failed-note {
  font-size: 12px;
  color: var(--text-sub);
}

.wb-toolbar-sep {
  display: inline-block;
  width: 1px;
  height: 20px;
  border-left: 1px solid #c6cfdd;
  margin: 0 2px;
}

.queue-segmented {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 3px;
  background: var(--bg-slot);
  border: 1px solid #cfd6e3;
  border-radius: 8px;
  flex-wrap: wrap;
}

.queue-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 30px;
  padding: 4px 10px;
  border-radius: 6px;
  border: 1px solid transparent;
  background: transparent;
  color: #464e5b;
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
}

.queue-btn[aria-pressed="false"]:hover {
  background: rgba(255, 255, 255, 0.65);
  color: var(--text-main);
}

.queue-btn[aria-pressed="true"] {
  background: #ffffff;
  color: var(--text-main);
  font-weight: 700;
  border-color: #c2cad8;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.1);
}

.q-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.q-dot.red {
  background: var(--red);
}
.q-dot.amber {
  background: #d97706;
}
.q-dot.green {
  background: #16a34a;
}
.q-dot.gray {
  background: #7f8794;
}

.q-count {
  font-size: 11px;
  font-weight: 700;
  padding: 0 6px;
  border-radius: 999px;
  line-height: 17px;
  background: rgba(15, 23, 42, 0.08);
  color: #4b5563;
}

.queue-btn[aria-pressed="true"] .q-count.red {
  background: var(--red-soft);
  color: var(--red);
}
.queue-btn[aria-pressed="true"] .q-count.amber {
  background: var(--amber-soft);
  color: var(--amber);
}
.queue-btn[aria-pressed="true"] .q-count.green {
  background: var(--green-soft);
  color: var(--green);
}

.cb-modern {
  appearance: none;
  width: 16px;
  height: 16px;
  margin: 0;
  border-radius: 5px;
  background-color: #ffffff;
  border: 1.5px solid #8592a6;
  cursor: pointer;
  flex-shrink: 0;
  background-repeat: no-repeat;
  background-position: center;
  background-size: 11px 11px;
}

.cb-modern:hover:not(:disabled):not(:checked):not(:indeterminate) {
  border-color: var(--brand);
  background-color: var(--brand-soft);
}

.cb-modern:checked {
  background-color: var(--brand);
  border-color: var(--brand);
  background-image: var(--icon-cb-check);
}

.cb-modern:indeterminate {
  background-color: var(--brand);
  border-color: var(--brand);
  background-image: var(--icon-cb-dash);
}

.cb-modern:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.cb-label {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-height: 30px;
  padding: 0 8px 0 6px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-main);
  cursor: pointer;
  user-select: none;
}

.cb-label:hover {
  background: rgba(255, 255, 255, 0.72);
}

.cb-hit {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border-radius: 5px;
  cursor: pointer;
  flex-shrink: 0;
}

.confirm-popover-anchor {
  position: relative;
}

.confirm-popover {
  position: absolute;
  top: calc(100% + 8px);
  right: 0;
  width: 320px;
  background: #ffffff;
  border: 1px solid #f59e0b;
  border-radius: 9px;
  box-shadow: 0 12px 30px rgba(15, 23, 42, 0.18);
  padding: 13px 14px;
  z-index: 90;
}

.confirm-pop-title {
  font-size: 13.5px;
  font-weight: 600;
  color: #9a3412;
  margin-bottom: 5px;
}

.confirm-pop-desc {
  font-size: 12.5px;
  color: #4b5563;
  margin-bottom: 11px;
  line-height: 1.5;
}

.confirm-pop-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.history-subfilter-bar {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: #e2e7f0;
  padding: 2px;
  border-radius: 6px;
  border: 1px solid #cfd6e3;
  flex-wrap: wrap;
}

.seg-btn {
  border: 1px solid transparent;
  background: transparent;
  padding: 4px 10px;
  border-radius: 4px;
  font: inherit;
  font-size: 12px;
  color: var(--text-sub);
  cursor: pointer;
}

.seg-btn:hover {
  background: rgba(255, 255, 255, 0.65);
  color: var(--text-main);
}

.seg-btn.active {
  background: #ffffff;
  color: var(--brand);
  border-color: #cfd6e3;
  font-weight: 600;
}

.stopped-banner-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 16px;
  background: #fffbeb;
  border-bottom: 1px solid #fde68a;
  font-size: 12.5px;
  color: #78350f;
}

.wb-feed-stage {
  background: #ffffff;
  border-radius: 0 0 10px 10px;
}

.history-grace-banner {
  margin: 12px 16px 4px;
  padding: 10px 13px;
  border-radius: 8px;
  background: #fff7ed;
  border: 1px solid #fed7aa;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.history-grace-heading {
  font-size: 12px;
  font-weight: 700;
  color: #9a3412;
}

.history-grace-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 12.5px;
  color: #7c2d12;
}

.comment-row {
  padding: 14px 18px;
  border-bottom: 1px solid #eef0f4;
}

.comment-row:last-child {
  border-bottom: 0;
}

.comment-row.edited-row {
  background: #fffdfb;
}

.comment-row.selected-row {
  background: #fdf7f4;
}

.comment-row.grayed-out {
  background: #f5f6f8;
  color: #6b7280;
}

.comment-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 6px;
  flex-wrap: wrap;
}

.comment-author {
  display: flex;
  align-items: center;
  gap: 8px;
}

.avatar-circle {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-weight: 600;
  font-size: 11px;
  background: var(--brand-soft);
  color: var(--brand);
  border: 1px solid var(--brand-border);
  flex-shrink: 0;
}

.avatar-circle.failed-avatar {
  background: var(--red-soft);
  color: #b91c1c;
  border-color: var(--red-border);
}

.avatar-circle.gray-avatar {
  background: #e5e7eb;
  color: #4b5563;
  border-color: #d1d5db;
}

.comment-name {
  font-weight: 600;
  color: var(--text-main);
  font-size: 13px;
}

.comment-row.grayed-out .comment-name {
  color: #4b5563;
}

.comment-time {
  font-size: 11px;
  color: var(--text-muted);
}

.comment-tags {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.comment-body {
  font-size: 14px;
  color: #111318;
  margin: 0 0 9px;
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.comment-row.grayed-out .comment-body {
  color: #6b7280;
}

.fail-reason-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 10px;
  margin-bottom: 8px;
  border-radius: 6px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  font-size: 12px;
  color: #991b1b;
}

.player-reply-box {
  background: #e5e7eb;
  border-radius: 6px;
  padding: 7px 10px;
  font-size: 12px;
  color: #374151;
  margin-bottom: 8px;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  overflow-wrap: anywhere;
}

.expand-reply-btn svg {
  transition: transform 0.15s ease;
}

.expand-reply-btn.expanded svg {
  transform: rotate(180deg);
}

.reply-inline-bar {
  display: flex;
  align-items: center;
  gap: 8px;
}

.reply-input-wrap {
  position: relative;
  flex: 1;
  min-width: 0;
}

.reply-input {
  width: 100%;
  border: 1px solid var(--border-strong);
  border-radius: 6px;
  padding: 6px 56px 6px 10px;
  font: inherit;
  font-size: 13px;
  color: var(--text-main);
  background: #ffffff;
  box-sizing: border-box;
}

.reply-input:focus {
  outline: 2px solid var(--brand);
  outline-offset: 1px;
  border-color: var(--brand);
}

.reply-input:disabled {
  background: #e9ebef;
  color: #9ca3af;
  cursor: not-allowed;
}

.char-counter-inline {
  position: absolute;
  right: 9px;
  top: 50%;
  transform: translateY(-50%);
  font-size: 11px;
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
}

.history-reply-quote {
  margin-top: 6px;
  padding: 6px 10px;
  border-radius: 6px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  font-size: 12.5px;
  color: var(--text-sub);
  overflow-wrap: anywhere;
}

.wb-pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 14px;
  padding: 12px 16px;
  border-top: 1px solid #eef0f4;
}

.wb-page-num {
  font-size: 12.5px;
  color: var(--text-sub);
  font-variant-numeric: tabular-nums;
}

.tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  font-weight: 500;
  padding: 2px 7px;
  border-radius: 4px;
  white-space: nowrap;
  border: 1px solid transparent;
}

.tag-red {
  background: var(--red-soft);
  color: var(--red);
  border-color: var(--red-border);
}
.tag-amber {
  background: var(--amber-soft);
  color: var(--amber);
  border-color: var(--amber-border);
}
.tag-green {
  background: var(--green-soft);
  color: var(--green);
  border-color: var(--green-border);
}
.tag-gray {
  background: #eef1f5;
  color: var(--text-sub);
  border-color: #dce1ea;
}
.tag-brand {
  background: var(--brand-soft);
  color: var(--brand);
  border-color: var(--brand-border);
}

.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-width: 28px;
  min-height: 30px;
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  padding: 5px 12px;
  border-radius: 6px;
  border: 1px solid var(--border-strong);
  background: #ffffff;
  color: var(--text-main);
  cursor: pointer;
  white-space: nowrap;
  box-sizing: border-box;
}

.btn:hover:not(:disabled) {
  background: #f5f7fa;
  border-color: #b7c0cf;
}

.btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.btn-sm {
  min-height: 28px;
  padding: 4px 10px;
  font-size: 12px;
}

.btn-icon {
  width: 30px;
  height: 30px;
  min-width: 30px;
  min-height: 30px;
  padding: 0;
}

.btn-icon-xs {
  width: 22px;
  height: 22px;
  min-width: 22px;
  min-height: 22px;
  padding: 0;
  font-size: 13px;
  line-height: 1;
  flex-shrink: 0;
}

.btn-primary {
  background: var(--brand);
  border-color: var(--brand);
  color: #ffffff;
}

.btn-primary:hover:not(:disabled) {
  background: var(--brand-hover);
  border-color: var(--brand-hover);
}

.btn-danger-outline {
  background: #ffffff;
  border-color: #f5a8a1;
  color: var(--red);
}

.btn-danger-outline:hover:not(:disabled) {
  background: var(--red-soft);
  border-color: #ef867c;
}

.empty-state-box {
  padding: 38px 20px;
  text-align: center;
  color: var(--text-sub);
}

.empty-state-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-main);
}

.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.46);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1200;
  padding: 16px;
}

.dialog-card {
  width: 100%;
  max-width: 500px;
  background: #ffffff;
  border: 1px solid var(--border-strong);
  border-radius: 10px;
  box-shadow: 0 20px 50px rgba(15, 23, 42, 0.22);
  overflow: hidden;
}

.dialog-card.danger {
  border: 2px solid #fca5a5;
}

.dialog-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 20px 12px;
  border-bottom: 1px solid #eef2f6;
}

.dialog-title {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: var(--text-main);
}

.dialog-sub {
  margin-top: 2px;
  font-size: 12px;
  color: var(--text-muted);
}

.dialog-body {
  padding: 14px 20px;
  font-size: 13px;
  line-height: 1.55;
}

.dialog-notice-box {
  border-radius: 8px;
  padding: 10px 12px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  line-height: 1.6;
}

.dialog-notice-box.amber {
  background: var(--amber-soft);
  border-color: var(--amber-border);
  color: #78350f;
}

.dialog-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 20px 16px;
  border-top: 1px solid #eef2f6;
  background: #fafbfd;
}

.wb-toast-stack {
  position: fixed;
  right: 24px;
  bottom: 24px;
  z-index: 1100;
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 440px;
  max-width: calc(100vw - 32px);
  pointer-events: none;
}

.toast-card {
  pointer-events: auto;
  border-radius: 9px;
  padding: 10px 13px;
  box-shadow: 0 10px 26px rgba(15, 23, 42, 0.16);
  font-size: 12.5px;
}

.toast-card.toast-undo {
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #78350f;
}

.toast-card.toast-receipt {
  background: #f0fdf4;
  border: 1px solid #86efac;
  color: #14532d;
}

.toast-row-inner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.toast-msg {
  line-height: 1.45;
}

.toast-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

@media (max-width: 699px) {
  .watch-workbench {
    padding: 14px;
  }
  .wb-toast-stack {
    right: 16px;
    bottom: 16px;
  }
}
</style>
