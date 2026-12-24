<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { useUserStore } from "@/store/user";
import { mediaUrl } from "@/lib/media";
import {
  deleteCreatorFeedback,
  fetchCommentWatchVideos,
  fetchCreatorFeedback,
  fetchCreatorVideos,
  formatDurationLabel,
  formatRemainingHours,
  formatWatchTime,
  isAbortError,
  notifyCommentWatchUpdated,
  replyCreatorComment,
  setVideoCommentWatchEnabled,
} from "@/api/commentWatch";

const route = useRoute();
const router = useRouter();
const users = useUserStore();

const activeTab = ref(route?.query?.tab === "watch" ? "watch" : "all");
const loading = ref(false);
const error = ref("");
const actionBusy = ref(false);

const summary = ref({
  activeVideoCount: 0,
  totalPendingCount: 0,
  totalFailedCount: 0,
  totalManualCount: 0,
  totalDraftCount: 0,
});
const watchVideos = ref([]);
const creatorVideos = ref([]);

const selectedVideoId = ref("all");
const pickerOpen = ref(false);
const pickerWrapRef = ref(null);
const replyStatus = ref("all");
const searchInput = ref("");
const appliedKeyword = ref("");
const page = ref(1);
const hasMore = ref(false);
const comments = ref([]);

const quickReplyId = ref("");
const quickReplyText = ref("");

const deleteTarget = ref(null);
const deleting = ref(false);

let loadController = null;
let loadSeq = 0;

const STATUS_FILTERS = [
  { id: "all", label: "全部" },
  { id: "unreplied", label: "未回复" },
  { id: "replied", label: "已回复" },
  { id: "draft", label: "AI 待确认" },
];

const pendingBadgeText = computed(() => {
  const cnt = Number(summary.value?.totalPendingCount) || 0;
  if (cnt <= 0) return "";
  return cnt > 99 ? "99+" : String(cnt);
});

const showActiveReminder = computed(() => {
  const s = summary.value || {};
  return (Number(s.activeVideoCount) || 0) > 0 || (Number(s.totalPendingCount) || 0) > 0;
});

const pickerOptions = computed(() => {
  const map = new Map();
  for (const v of creatorVideos.value) {
    if (!v || v.videoId == null) continue;
    map.set(String(v.videoId), {
      videoId: String(v.videoId),
      title: v.title || "未命名视频",
      coverUrl: v.coverUrl || "",
      watchState: v.watchState || "NONE",
    });
  }
  for (const w of watchVideos.value) {
    if (!w || w.videoId == null) continue;
    const key = String(w.videoId);
    const existing = map.get(key);
    map.set(key, {
      videoId: key,
      title: w.title || existing?.title || "未命名视频",
      coverUrl: w.coverUrl || existing?.coverUrl || "",
      watchState: w.watchState || existing?.watchState || "NONE",
    });
  }
  return Array.from(map.values());
});

const selectedVideoOption = computed(() => {
  if (selectedVideoId.value === "all") return null;
  return (
    pickerOptions.value.find((v) => v.videoId === String(selectedVideoId.value)) || {
      videoId: String(selectedVideoId.value),
      title: "已选视频",
      coverUrl: "",
      watchState: "NONE",
    }
  );
});

const sortedWatchVideos = computed(() => {
  const rankOf = (v) => {
    if ((v.failedCount || 0) > 0) return 0;
    if ((v.manualCount || 0) > 0) return 1;
    if ((v.draftCount || 0) > 0) return 2;
    return 3;
  };
  return [...watchVideos.value].sort((a, b) => rankOf(a) - rankOf(b));
});

function watchStateTag(state) {
  if (state === "ACTIVE") return { cls: "tag-brand", text: "值守中" };
  if (state === "PAUSED") return { cls: "tag-amber", text: "已暂停" };
  if (state === "ENDED") return { cls: "tag-gray", text: "72h 已结束" };
  if (state === "STOPPED") return { cls: "tag-gray", text: "已停止" };
  return { cls: "tag-gray", text: "未开启" };
}

function watchCardStatusTag(video) {
  if (video.watchState === "ACTIVE") {
    return {
      cls: "tag-brand",
      text: `值守中 · ${formatRemainingHours(video.watchEndsAt)}`,
    };
  }
  if (video.watchState === "PAUSED") return { cls: "tag-amber", text: "已暂停值守" };
  if (video.watchState === "ENDED") return { cls: "tag-gray", text: "72h 已结束" };
  if (video.watchState === "STOPPED") return { cls: "tag-gray", text: "已停止" };
  return { cls: "tag-gray", text: "未开启" };
}

function commentWatchBadge(row) {
  if (row.watchItemState === "FAILED") {
    return { cls: "tag-red", text: "发送失败" };
  }
  if (row.watchItemState === "REVIEW" && row.watchCategory === "MANUAL") {
    return { cls: "tag-amber", text: "需人工" };
  }
  if (
    row.watchItemState === "REVIEW" &&
    (row.watchCategory === "SUGGESTED" || row.watchCategory === "THANKS")
  ) {
    return { cls: "tag-green", text: "AI 待确认" };
  }
  if (row.authorReplyText || row.watchItemState === "SENT") {
    return { cls: "tag-gray", text: "已回复" };
  }
  if (row.watchState === "ACTIVE") {
    return { cls: "tag-brand", text: "值守中" };
  }
  if (row.watchState === "PAUSED") {
    return { cls: "tag-amber", text: "已暂停" };
  }
  if (row.watchState === "ENDED") {
    return { cls: "tag-gray", text: "72h 已结束" };
  }
  return { cls: "tag-gray", text: "未值守" };
}

function isWatchOff(row) {
  return !row.watchState || row.watchState === "NONE" || row.watchState === "STOPPED";
}

function isRowHandled(row) {
  return (
    Boolean(row.authorReplyText) ||
    row.watchItemState === "SENT" ||
    row.watchItemState === "DISMISSED" ||
    row.watchItemState === "INVALID"
  );
}

function formatReplyText(text) {
  if (!text) return "";
  const str = String(text);
  return str.startsWith("我回复：") ? str : `我回复：${str}`;
}

function excerptText(text) {
  const raw = String(text ?? "").trim();
  if (raw.length <= 120) return raw;
  return `${raw.slice(0, 120)}…`;
}

function avatarChar(name) {
  return Array.from(String(name || "用户"))[0] || "用";
}

async function loadData() {
  loadController?.abort();
  const controller = new AbortController();
  loadController = controller;
  const seq = ++loadSeq;
  error.value = "";

  if (!users.isLogin) {
    loading.value = false;
    comments.value = [];
    watchVideos.value = [];
    creatorVideos.value = [];
    return;
  }

  loading.value = true;
  const opts = { signal: controller.signal, authUserId: users.user?.userId };

  try {
    if (activeTab.value === "watch") {
      const overviewRes = await fetchCommentWatchVideos(opts);
      if (seq !== loadSeq) return;
      const d = overviewRes?.data || {};
      summary.value = d.summary || summary.value;
      watchVideos.value = Array.isArray(d.items) ? d.items : [];
    } else {
      const [overviewRes, videosRes, feedbackRes] = await Promise.all([
        fetchCommentWatchVideos(opts),
        fetchCreatorVideos({ page: 1 }, opts),
        fetchCreatorFeedback(
          {
            source: "COMMENT",
            page: page.value,
            videoId: selectedVideoId.value === "all" ? "" : selectedVideoId.value,
            replyStatus: replyStatus.value,
            keyword: appliedKeyword.value,
          },
          opts
        ),
      ]);
      if (seq !== loadSeq) return;
      const ov = overviewRes?.data || {};
      summary.value = ov.summary || summary.value;
      watchVideos.value = Array.isArray(ov.items) ? ov.items : [];
      creatorVideos.value = Array.isArray(videosRes?.data?.items) ? videosRes.data.items : [];
      comments.value = Array.isArray(feedbackRes?.data?.items) ? feedbackRes.data.items : [];
      hasMore.value = Boolean(feedbackRes?.data?.hasMore);
    }
  } catch (err) {
    if (isAbortError(err) || seq !== loadSeq) return;
    error.value = typeof err === "string" ? err : "加载失败，请重试";
  } finally {
    if (seq === loadSeq) {
      loading.value = false;
    }
  }
}

function switchPortalTab(tab) {
  const next = tab === "watch" ? "watch" : "all";
  pickerOpen.value = false;
  quickReplyId.value = "";
  if (activeTab.value !== next) {
    activeTab.value = next;
  }
  if (router) {
    const query = next === "watch" ? { tab: "watch" } : {};
    router.replace({ path: "/platform/comment", query }).catch(() => {});
  }
  loadData();
}

function togglePicker() {
  pickerOpen.value = !pickerOpen.value;
}

function selectVideoFilter(vid) {
  selectedVideoId.value = String(vid);
  pickerOpen.value = false;
  page.value = 1;
  quickReplyId.value = "";
  loadData();
}

function selectStatusFilter(status) {
  if (replyStatus.value === status) return;
  replyStatus.value = status;
  page.value = 1;
  quickReplyId.value = "";
  loadData();
}

function submitSearch() {
  appliedKeyword.value = searchInput.value.trim();
  page.value = 1;
  quickReplyId.value = "";
  loadData();
}

function resetFilters() {
  selectedVideoId.value = "all";
  replyStatus.value = "all";
  searchInput.value = "";
  appliedKeyword.value = "";
  pickerOpen.value = false;
  page.value = 1;
  quickReplyId.value = "";
  loadData();
}

function changePage(delta) {
  const next = page.value + delta;
  if (next < 1 || loading.value) return;
  page.value = next;
  quickReplyId.value = "";
  loadData();
}

function toggleQuickReply(row) {
  const id = String(row.itemId);
  if (quickReplyId.value === id) {
    cancelQuickReply();
  } else {
    quickReplyId.value = id;
    quickReplyText.value = "";
  }
}

function cancelQuickReply() {
  quickReplyId.value = "";
  quickReplyText.value = "";
}

async function sendQuickReply(row) {
  const content = quickReplyText.value.trim();
  if (!content || actionBusy.value) return;
  actionBusy.value = true;
  try {
    await replyCreatorComment(
      row.itemId,
      { videoId: row.videoId, content },
      { authUserId: users.user?.userId }
    );
    ElMessage.success("回复已发送");
    cancelQuickReply();
    notifyCommentWatchUpdated();
    await loadData();
  } catch (err) {
    if (!isAbortError(err)) {
      ElMessage.error(typeof err === "string" ? err : "回复发送失败，请重试");
    }
  } finally {
    actionBusy.value = false;
  }
}

async function enableWatch(videoId) {
  if (actionBusy.value) return;
  actionBusy.value = true;
  try {
    await setVideoCommentWatchEnabled(videoId, true, {
      authUserId: users.user?.userId,
    });
    ElMessage.success("已开启 72 小时评论值守");
    notifyCommentWatchUpdated();
    await loadData();
  } catch (err) {
    if (!isAbortError(err)) {
      ElMessage.error(typeof err === "string" ? err : "开启值守失败，请重试");
    }
  } finally {
    actionBusy.value = false;
  }
}

function goWatchWorkbench(videoId) {
  if (!router) return;
  router.push({
    name: "CommentWatch",
    params: { videoId: String(videoId) },
  });
}

function openDeleteConfirm(row) {
  deleteTarget.value = {
    itemId: String(row.itemId),
    nickname: row.nickname || "用户",
    content: row.content || "",
  };
}

function closeDeleteConfirm() {
  if (deleting.value) return;
  deleteTarget.value = null;
}

async function confirmDeleteComment() {
  if (!deleteTarget.value || deleting.value) return;
  deleting.value = true;
  try {
    await deleteCreatorFeedback("COMMENT", deleteTarget.value.itemId, {
      authUserId: users.user?.userId,
    });
    ElMessage.success("已删除该条评论");
    deleteTarget.value = null;
    notifyCommentWatchUpdated();
    await loadData();
  } catch (err) {
    if (!isAbortError(err)) {
      ElMessage.error(typeof err === "string" ? err : "删除评论失败，请重试");
    }
  } finally {
    deleting.value = false;
  }
}

function handleDocumentPointerDown(event) {
  if (pickerOpen.value && pickerWrapRef.value && !pickerWrapRef.value.contains(event.target)) {
    pickerOpen.value = false;
  }
}

function handleDocumentKeydown(event) {
  if (event.key === "Escape") {
    if (pickerOpen.value) {
      pickerOpen.value = false;
    } else if (deleteTarget.value && !deleting.value) {
      deleteTarget.value = null;
    }
  }
}

watch(
  () => route?.query?.tab,
  (tabQuery) => {
    const target = tabQuery === "watch" ? "watch" : "all";
    if (target !== activeTab.value) {
      activeTab.value = target;
      pickerOpen.value = false;
      quickReplyId.value = "";
      loadData();
    }
  }
);

watch(
  () => [users.isLogin, users.user?.userId],
  () => {
    page.value = 1;
    selectedVideoId.value = "all";
    pickerOpen.value = false;
    quickReplyId.value = "";
    deleteTarget.value = null;
    loadData();
  },
  { immediate: true }
);

onMounted(() => {
  if (typeof document !== "undefined") {
    document.addEventListener("mousedown", handleDocumentPointerDown);
    document.addEventListener("keydown", handleDocumentKeydown);
  }
});

onBeforeUnmount(() => {
  loadSeq += 1;
  loadController?.abort();
  if (typeof document !== "undefined") {
    document.removeEventListener("mousedown", handleDocumentPointerDown);
    document.removeEventListener("keydown", handleDocumentKeydown);
  }
});
</script>

<template>
  <section class="comment-portal">
    <div class="portal-tabs-bar" role="tablist" aria-label="评论管理视图">
      <div class="underline-tabs">
        <button
          type="button"
          role="tab"
          class="u-tab"
          :class="{ active: activeTab === 'all' }"
          :aria-selected="activeTab === 'all'"
          @click="switchPortalTab('all')"
        >
          <span>全部评论</span>
        </button>
        <button
          type="button"
          role="tab"
          class="u-tab"
          :class="{ active: activeTab === 'watch' }"
          :aria-selected="activeTab === 'watch'"
          @click="switchPortalTab('watch')"
        >
          <span>AI 值守中心</span>
          <span v-if="pendingBadgeText" class="u-tab-badge">{{ pendingBadgeText }}</span>
        </button>
      </div>
    </div>

    <div v-if="error" class="portal-error-box" role="alert">
      <span>{{ error }}</span>
      <button type="button" class="btn btn-sm" @click="loadData">重试</button>
    </div>

    <template v-if="activeTab === 'all'">
      <div v-if="showActiveReminder" class="watch-reminder-bar">
        <div class="watch-reminder-left">
          <strong class="reminder-lead">{{ summary.activeVideoCount }} 条视频值守中：</strong>
          <span class="tag tag-red">失败 {{ summary.totalFailedCount }}</span>
          <span class="tag tag-amber">需人工 {{ summary.totalManualCount }}</span>
          <span class="tag tag-green">待确认 {{ summary.totalDraftCount }}</span>
        </div>
        <button
          type="button"
          class="btn btn-primary btn-sm"
          @click="switchPortalTab('watch')"
        >
          <span>去处理</span>
          <svg aria-hidden="true" viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M5 12h14m-6-6 6 6-6 6" />
          </svg>
        </button>
      </div>
      <div v-else class="watch-reminder-bar watch-reminder-idle">
        <div class="watch-reminder-left">
          <span class="idle-reminder-text">当前暂无开启值守的视频，可在已发布稿件上开启 72 小时自动值守</span>
        </div>
        <router-link to="/platform/manuscripts" class="btn btn-sm link-btn">
          <span>前往稿件管理</span>
          <svg aria-hidden="true" viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M5 12h14m-6-6 6 6-6 6" />
          </svg>
        </router-link>
      </div>

      <div class="portal-card">
        <div class="filter-bar">
          <div ref="pickerWrapRef" class="video-picker-wrap">
            <button
              type="button"
              class="video-picker-trigger"
              :aria-expanded="pickerOpen"
              aria-haspopup="listbox"
              @click="togglePicker"
            >
              <span class="vp-trigger-left">
                <img
                  v-if="selectedVideoOption && selectedVideoOption.coverUrl"
                  class="vp-mini-thumb"
                  :src="mediaUrl(selectedVideoOption.coverUrl, 160)"
                  alt=""
                />
                <span v-else class="vp-mini-placeholder" aria-hidden="true">
                  <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2">
                    <rect x="2" y="5" width="14" height="14" rx="2" />
                    <path d="m16 10 6-3v10l-6-3Z" />
                  </svg>
                </span>
                <span class="vp-trigger-title">{{
                  selectedVideoOption ? selectedVideoOption.title : "全部视频"
                }}</span>
              </span>
              <svg
                aria-hidden="true"
                class="vp-chevron"
                :class="{ open: pickerOpen }"
                viewBox="0 0 24 24"
                width="14"
                height="14"
                fill="none"
                stroke="currentColor"
                stroke-width="2.2"
              >
                <path d="m6 9 6 6 6-6" />
              </svg>
            </button>

            <div
              v-if="pickerOpen"
              class="video-picker-dropdown"
              role="listbox"
              aria-label="选择视频筛选"
            >
              <button
                type="button"
                role="option"
                class="vp-option"
                :class="{ selected: selectedVideoId === 'all' }"
                :aria-selected="selectedVideoId === 'all'"
                @click="selectVideoFilter('all')"
              >
                <span class="vp-opt-placeholder" aria-hidden="true">全部</span>
                <span class="vp-opt-info">
                  <span class="vp-opt-title">全部视频</span>
                </span>
              </button>

              <button
                v-for="v in pickerOptions"
                :key="v.videoId"
                type="button"
                role="option"
                class="vp-option"
                :class="{ selected: selectedVideoId === v.videoId }"
                :aria-selected="selectedVideoId === v.videoId"
                @click="selectVideoFilter(v.videoId)"
              >
                <img
                  v-if="v.coverUrl"
                  class="vp-opt-thumb"
                  :src="mediaUrl(v.coverUrl, 240)"
                  alt=""
                />
                <span v-else class="vp-opt-placeholder" aria-hidden="true">视频</span>
                <span class="vp-opt-info">
                  <span class="vp-opt-title">{{ v.title }}</span>
                  <span class="vp-opt-meta">
                    <span class="tag" :class="watchStateTag(v.watchState).cls">{{
                      watchStateTag(v.watchState).text
                    }}</span>
                  </span>
                </span>
              </button>
            </div>
          </div>

          <div class="seg-group" role="group" aria-label="评论回复状态">
            <button
              v-for="st in STATUS_FILTERS"
              :key="st.id"
              type="button"
              class="seg-btn"
              :class="{ active: replyStatus === st.id }"
              :aria-pressed="replyStatus === st.id"
              @click="selectStatusFilter(st.id)"
            >
              {{ st.label }}
            </button>
          </div>

          <div class="search-group">
            <input
              v-model="searchInput"
              class="input-box search-input"
              type="search"
              placeholder="搜昵称或评论…"
              @keydown.enter.prevent="submitSearch"
            />
            <button
              type="button"
              class="btn btn-icon"
              aria-label="搜索评论"
              title="搜索评论"
              @click="submitSearch"
            >
              <svg aria-hidden="true" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2">
                <circle cx="11" cy="11" r="7" />
                <path d="m21 21-4.3-4.3" />
              </svg>
            </button>
          </div>
        </div>

        <div v-if="loading && !comments.length" class="empty-state-box" role="status">
          <div class="empty-state-title">正在加载评论…</div>
        </div>

        <div v-else-if="!comments.length" class="empty-state-box">
          <div class="empty-state-title">暂无符合条件的观众评论</div>
          <button type="button" class="btn btn-sm" @click="resetFilters">
            重置筛选
          </button>
        </div>

        <div v-else class="table-scroll-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th class="col-viewer">观众</th>
                <th>评论内容</th>
                <th class="col-video">所属视频</th>
                <th class="col-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in comments" :key="row.itemId">
                <td>
                  <div class="viewer-cell">
                    <span class="avatar-circle">{{ avatarChar(row.nickname) }}</span>
                    <div class="viewer-meta">
                      <strong>{{ row.nickname || "用户" }}</strong>
                      <time>{{ formatWatchTime(row.createdAt) }}</time>
                    </div>
                  </div>
                </td>
                <td>
                  <div class="comment-text-cell">{{ row.content }}</div>
                  <div v-if="row.authorReplyText" class="author-reply-box">
                    {{ formatReplyText(row.authorReplyText) }}
                  </div>
                  <div
                    v-if="quickReplyId === String(row.itemId)"
                    class="inline-quick-reply"
                  >
                    <input
                      v-model="quickReplyText"
                      class="input-box quick-reply-input"
                      maxlength="500"
                      :placeholder="`回复 ${row.nickname || '用户'}…`"
                      @keydown.enter.prevent="sendQuickReply(row)"
                      @keydown.esc.prevent="cancelQuickReply"
                    />
                    <button
                      type="button"
                      class="btn btn-primary btn-sm"
                      :disabled="actionBusy || !quickReplyText.trim()"
                      @click="sendQuickReply(row)"
                    >
                      发送
                    </button>
                    <button
                      type="button"
                      class="btn btn-icon"
                      aria-label="取消回复"
                      title="取消回复"
                      @click="cancelQuickReply"
                    >
                      <svg aria-hidden="true" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2">
                        <path d="M18 6 6 18M6 6l12 12" />
                      </svg>
                    </button>
                  </div>
                </td>
                <td>
                  <div class="video-title-cell">{{ row.title }}</div>
                  <div class="video-badge-row">
                    <span class="tag" :class="commentWatchBadge(row).cls">{{
                      commentWatchBadge(row).text
                    }}</span>
                  </div>
                </td>
                <td>
                  <div class="row-actions">
                    <button
                      type="button"
                      class="btn btn-sm"
                      :disabled="actionBusy"
                      @click="toggleQuickReply(row)"
                    >
                      回复
                    </button>
                    <button
                      v-if="isWatchOff(row)"
                      type="button"
                      class="btn btn-sm"
                      :disabled="actionBusy"
                      @click="enableWatch(row.videoId)"
                    >
                      开启值守
                    </button>
                    <button
                      v-else-if="isRowHandled(row)"
                      type="button"
                      class="btn btn-sm"
                      @click="goWatchWorkbench(row.videoId)"
                    >
                      <span>详情</span>
                    </button>
                    <button
                      v-else
                      type="button"
                      class="btn btn-soft-brand btn-sm"
                      @click="goWatchWorkbench(row.videoId)"
                    >
                      <span>去值守</span>
                    </button>
                    <button
                      type="button"
                      class="btn btn-danger-outline btn-icon"
                      aria-label="删除评论"
                      title="删除评论"
                      :disabled="actionBusy"
                      @click="openDeleteConfirm(row)"
                    >
                      <svg aria-hidden="true" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2">
                        <path d="M3 6h18M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2m3 0-1 14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2L4 6h16Z" />
                      </svg>
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <footer v-if="comments.length || page > 1" class="portal-pagination">
          <button
            type="button"
            class="btn btn-sm"
            :disabled="loading || page <= 1"
            @click="changePage(-1)"
          >
            上一页
          </button>
          <span class="page-indicator">第 {{ page }} 页</span>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="loading || !hasMore"
            @click="changePage(1)"
          >
            下一页
          </button>
        </footer>
      </div>
    </template>

    <template v-else>
      <div v-if="loading && !sortedWatchVideos.length" class="portal-card empty-state-box" role="status">
        <div class="empty-state-title">正在加载值守列表…</div>
      </div>

      <div v-else-if="!sortedWatchVideos.length" class="portal-card empty-state-box">
        <div class="empty-state-title">暂无开启值守或待处理评论的视频</div>
        <router-link to="/platform/manuscripts" class="btn btn-primary btn-sm link-btn">
          <span>前往稿件管理开启值守</span>
        </router-link>
      </div>

      <div v-else class="video-queue-list">
        <article
          v-for="v in sortedWatchVideos"
          :key="v.videoId"
          class="video-queue-card"
          @click="goWatchWorkbench(v.videoId)"
        >
          <div class="vq-cover-box">
            <img
              v-if="v.coverUrl"
              :src="mediaUrl(v.coverUrl, 320)"
              alt=""
              loading="lazy"
            />
            <div v-else class="vq-cover-placeholder" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8">
                <polygon points="8 5 19 12 8 19 8 5" />
              </svg>
            </div>
            <span v-if="v.durationSeconds > 0" class="vq-duration">{{
              formatDurationLabel(v.durationSeconds)
            }}</span>
          </div>

          <div class="vq-main">
            <h2 class="vq-title">{{ v.title }}</h2>
            <div class="vq-meta">
              <span class="tag" :class="watchCardStatusTag(v).cls">{{
                watchCardStatusTag(v).text
              }}</span>
            </div>
          </div>

          <div class="vq-badges">
            <span v-if="v.failedCount > 0" class="count-pill tag-red">
              失败 {{ v.failedCount }}
            </span>
            <span v-if="v.manualCount > 0" class="count-pill tag-amber">
              需人工 {{ v.manualCount }}
            </span>
            <span v-if="v.draftCount > 0" class="count-pill tag-green">
              待确认 {{ v.draftCount }}
            </span>
            <span
              v-if="(v.failedCount || 0) + (v.manualCount || 0) + (v.draftCount || 0) === 0"
              class="count-pill tag-gray"
            >
              已清空
            </span>
            <button
              type="button"
              class="btn btn-sm"
              :class="
                v.failedCount > 0 || v.manualCount > 0
                  ? 'btn-primary'
                  : v.draftCount > 0
                  ? 'btn-soft-brand'
                  : ''
              "
              @click.stop="goWatchWorkbench(v.videoId)"
            >
              <span>{{
                v.failedCount > 0 || v.manualCount > 0
                  ? "去处理"
                  : v.draftCount > 0
                  ? "去确认"
                  : "查看记录"
              }}</span>
              <svg aria-hidden="true" viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M5 12h14m-6-6 6 6-6 6" />
              </svg>
            </button>
          </div>
        </article>
      </div>
    </template>

    <div
      v-if="deleteTarget"
      class="modal-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="del-comment-modal-title"
      @click.self="closeDeleteConfirm"
    >
      <div class="dialog-card danger">
        <div class="dialog-head">
          <div>
            <h2 id="del-comment-modal-title" class="dialog-title">确认删除这条观众评论？</h2>
          </div>
          <button
            type="button"
            class="btn btn-icon"
            aria-label="关闭窗口"
            title="关闭"
            :disabled="deleting"
            @click="closeDeleteConfirm"
          >
            <svg aria-hidden="true" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2">
              <path d="M18 6 6 18M6 6l12 12" />
            </svg>
          </button>
        </div>
        <div class="dialog-body">
          <div class="dialog-notice-box danger">
            <strong>{{ deleteTarget.nickname }}：</strong>{{ excerptText(deleteTarget.content) }}
          </div>
        </div>
        <div class="dialog-footer">
          <button
            type="button"
            class="btn"
            :disabled="deleting"
            @click="closeDeleteConfirm"
          >
            取消
          </button>
          <button
            type="button"
            class="btn btn-danger-outline"
            :disabled="deleting"
            @click="confirmDeleteComment"
          >
            确认删除
          </button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.comment-portal {
  --brand: #b45538;
  --brand-hover: #9f462b;
  --brand-soft: #fdf2ee;
  --brand-border: #f0cfc3;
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
  padding: 22px 28px 28px;
  color: var(--text-main);
  box-sizing: border-box;
}

.portal-tabs-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid var(--border);
  margin-bottom: 14px;
}

.underline-tabs {
  display: flex;
  align-items: center;
  gap: 24px;
}

.u-tab {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 10px 6px 11px;
  border: 1px solid transparent;
  border-bottom: 2px solid transparent;
  border-radius: 6px 6px 0 0;
  margin-bottom: -1px;
  background: transparent;
  color: var(--text-sub);
  font: inherit;
  font-size: 15px;
  font-weight: 500;
  cursor: pointer;
}

.u-tab:hover {
  background: #f6f8fb;
  color: var(--text-main);
}

.u-tab.active {
  color: var(--brand);
  font-weight: 600;
  border-bottom-color: var(--brand);
}

.u-tab-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--red);
  color: #ffffff;
  line-height: 16px;
}

.portal-error-box {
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

.watch-reminder-bar {
  background: #fff9f6;
  border: 1px solid var(--brand-border);
  border-radius: 8px;
  padding: 9px 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.watch-reminder-idle {
  background: #f8fafc;
  border-color: var(--border);
}

.watch-reminder-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12.5px;
}

.reminder-lead {
  color: var(--brand);
  font-weight: 600;
}

.idle-reminder-text {
  color: var(--text-sub);
}

.portal-card {
  background: #ffffff;
  border: 1px solid var(--border);
  border-radius: 10px;
}

.filter-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
  flex-wrap: wrap;
}

.video-picker-wrap {
  position: relative;
}

.video-picker-trigger {
  display: inline-flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  height: 34px;
  min-width: 240px;
  max-width: 300px;
  padding: 0 10px;
  border: 1px solid var(--border-strong);
  border-radius: 6px;
  background: #ffffff;
  color: var(--text-main);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}

.video-picker-trigger:hover {
  background: #f8fafc;
  border-color: #b5bfce;
}

.vp-trigger-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  overflow: hidden;
}

.vp-mini-thumb {
  width: 34px;
  height: 20px;
  border-radius: 3px;
  object-fit: cover;
  flex-shrink: 0;
}

.vp-mini-placeholder {
  width: 34px;
  height: 20px;
  border-radius: 3px;
  background: #475569;
  color: #ffffff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.vp-trigger-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.vp-chevron {
  flex-shrink: 0;
  color: var(--text-sub);
  transition: transform 0.15s ease;
}

.vp-chevron.open {
  transform: rotate(180deg);
}

.video-picker-dropdown {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  width: min(440px, calc(100vw - 48px));
  max-height: 340px;
  overflow-y: auto;
  background: #ffffff;
  border: 1px solid var(--border-strong);
  border-radius: 9px;
  box-shadow: 0 12px 30px rgba(15, 23, 42, 0.16);
  padding: 6px;
  z-index: 70;
}

.vp-option {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 9px;
  border-radius: 6px;
  border: 1px solid transparent;
  background: transparent;
  width: 100%;
  text-align: left;
  font: inherit;
  cursor: pointer;
}

.vp-option:hover {
  background: #f6f7fa;
}

.vp-option.selected {
  background: var(--brand-soft);
  border-color: var(--brand-border);
}

.vp-opt-thumb,
.vp-opt-placeholder {
  width: 68px;
  height: 38px;
  border-radius: 5px;
  flex-shrink: 0;
  object-fit: cover;
  border: 1px solid #e3e7ed;
}

.vp-opt-placeholder {
  background: #475569;
  color: #ffffff;
  font-size: 11px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.vp-opt-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.vp-opt-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-main);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.vp-opt-meta {
  display: flex;
  align-items: center;
  gap: 6px;
}

.seg-group {
  display: inline-flex;
  background: #f1f3f6;
  padding: 2px;
  border-radius: 6px;
  border: 1px solid var(--border);
  gap: 2px;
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
  background: rgba(255, 255, 255, 0.7);
  color: var(--text-main);
}

.seg-btn.active {
  background: #ffffff;
  color: var(--brand);
  border-color: #dce1ea;
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.06);
}

.search-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
}

.input-box {
  border: 1px solid var(--border-strong);
  border-radius: 6px;
  padding: 6px 10px;
  font: inherit;
  font-size: 13px;
  color: var(--text-main);
  background: #ffffff;
  height: 34px;
  box-sizing: border-box;
}

.search-input {
  width: 200px;
}

.table-scroll-wrap {
  overflow-x: auto;
}

.data-table {
  width: 100%;
  border-collapse: collapse;
}

.data-table th {
  text-align: left;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-sub);
  background: #f8f9fb;
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
}

.data-table td {
  padding: 12px 14px;
  border-bottom: 1px solid #f0f2f6;
  vertical-align: middle;
  font-size: 13px;
}

.data-table tr:last-child td {
  border-bottom: 0;
}

.col-viewer {
  width: 164px;
}

.col-video {
  width: 220px;
}

.col-actions {
  width: 204px;
}

.viewer-cell {
  display: flex;
  align-items: center;
  gap: 8px;
}

.avatar-circle {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-weight: 600;
  font-size: 12px;
  background: var(--brand-soft);
  color: var(--brand);
  border: 1px solid var(--brand-border);
  flex-shrink: 0;
}

.viewer-meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.viewer-meta strong {
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.viewer-meta time {
  font-size: 11px;
  color: var(--text-muted);
}

.comment-text-cell {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.5;
}

.author-reply-box {
  margin-top: 6px;
  font-size: 12px;
  color: var(--text-sub);
  background: #f3f5f8;
  padding: 5px 9px;
  border-radius: 5px;
  overflow-wrap: anywhere;
}

.inline-quick-reply {
  margin-top: 8px;
  padding: 7px 9px;
  background: #f8f9fb;
  border: 1px solid var(--border);
  border-radius: 6px;
  display: flex;
  align-items: center;
  gap: 8px;
}

.quick-reply-input {
  flex: 1;
  height: 30px;
}

.video-title-cell {
  font-size: 13px;
  color: var(--text-main);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.video-badge-row {
  margin-top: 5px;
}

.row-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: nowrap;
}

.portal-pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 14px;
  padding: 14px 16px;
  border-top: 1px solid #f0f2f6;
}

.page-indicator {
  font-size: 12.5px;
  color: var(--text-sub);
  font-variant-numeric: tabular-nums;
}

.video-queue-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.video-queue-card {
  background: #ffffff;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 16px;
  display: grid;
  grid-template-columns: 140px minmax(0, 1fr) auto;
  align-items: center;
  gap: 16px;
  cursor: pointer;
}

.video-queue-card:hover {
  border-color: #c5cedc;
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.05);
}

.vq-cover-box {
  position: relative;
  width: 140px;
  height: 78px;
  border-radius: 6px;
  overflow: hidden;
  border: 1px solid #e3e7ed;
  background: #334155;
  flex-shrink: 0;
}

.vq-cover-box img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.vq-cover-placeholder {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: rgba(255, 255, 255, 0.85);
}

.vq-duration {
  position: absolute;
  left: 6px;
  bottom: 6px;
  background: rgba(15, 23, 42, 0.68);
  color: #ffffff;
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  font-variant-numeric: tabular-nums;
}

.vq-main {
  min-width: 0;
}

.vq-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-main);
  margin: 0 0 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.vq-meta {
  display: flex;
  align-items: center;
  gap: 8px;
}

.vq-badges {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.count-pill {
  display: inline-flex;
  align-items: center;
  padding: 5px 10px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid transparent;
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
  text-decoration: none;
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

.btn-primary {
  background: var(--brand);
  border-color: var(--brand);
  color: #ffffff;
}

.btn-primary:hover:not(:disabled) {
  background: var(--brand-hover);
  border-color: var(--brand-hover);
}

.btn-soft-brand {
  background: var(--brand-soft);
  border-color: var(--brand-border);
  color: var(--brand);
}

.btn-soft-brand:hover:not(:disabled) {
  background: #fae6de;
  border-color: #e6b8a6;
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
  padding: 40px 20px;
  text-align: center;
  color: var(--text-sub);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}

.empty-state-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-main);
}

.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.45);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1200;
  padding: 16px;
}

.dialog-card {
  width: 100%;
  max-width: 480px;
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
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 20px 12px;
  border-bottom: 1px solid #eef2f6;
}

.dialog-title {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: #991b1b;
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
  overflow-wrap: anywhere;
}

.dialog-notice-box.danger {
  background: var(--red-soft);
  border-color: var(--red-border);
  color: #7f1d1d;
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

@media (max-width: 799px) {
  .comment-portal {
    padding: 16px;
  }
  .search-group {
    margin-left: 0;
    width: 100%;
  }
  .search-input {
    flex: 1;
  }
  .video-queue-card {
    grid-template-columns: 1fr;
  }
  .vq-badges {
    justify-content: flex-start;
  }
}
</style>
