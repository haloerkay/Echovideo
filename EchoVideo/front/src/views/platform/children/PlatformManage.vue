<script setup>
/* global defineProps */
import { ref, watch, onBeforeUnmount } from "vue";
import { useRouter } from "vue-router";
import {
  VideoCamera,
  ChatDotRound,
  EditPen,
  Delete,
  ArrowLeft,
  ArrowRight,
  Plus,
  VideoPlay,
  Clock,
} from "@element-plus/icons-vue";
import { ElMessage, ElMessageBox } from "element-plus";
import request from "@/lib/request";
import { useUserStore } from "@/store/user";
import { mediaUrl } from "@/lib/media";
import {
  fetchCommentWatchPendingImpact,
  formatRemainingHours,
  isAbortError,
  notifyCommentWatchUpdated,
  setVideoCommentWatchEnabled,
} from "@/api/commentWatch";

const props = defineProps({ kind: { type: String, default: "videos" } });
const router = useRouter();
const users = useUserStore();

const items = ref([]);
const page = ref(1);
const hasMore = ref(false);
const busy = ref(false);
const error = ref("");
const editing = ref(null);
const statusFilter = ref("all");
const impactWarning = ref(null);
const impactSubmitting = ref(false);

const VIDEO_STATUS_TABS = [
  { id: "all", label: "全部", param: undefined },
  { id: "published", label: "已发布", param: 2 },
  { id: "reviewing", label: "审核中", param: 1 },
  { id: "offline", label: "已下架", param: 0 },
];

let controller;
let generation = 0;

const statusText = (value) =>
  ({ 0: "已下架", 1: "审核中", 2: "已发布" }[value] || "状态未知");

function activeStatusParam() {
  const found = VIDEO_STATUS_TABS.find((tab) => tab.id === statusFilter.value);
  return found ? found.param : undefined;
}

async function load() {
  controller?.abort();
  controller = new AbortController();
  const version = ++generation;
  items.value = [];
  editing.value = null;
  error.value = "";
  busy.value = true;
  if (!users.isLogin) {
    busy.value = false;
    return;
  }
  try {
    const params =
      props.kind === "videos"
        ? {
            page: page.value,
            ...(activeStatusParam() !== undefined ? { status: activeStatusParam() } : {}),
          }
        : { page: page.value, source: props.kind };
    const result = await request({
      url: props.kind === "videos" ? "/creator/videos" : "/creator/feedback",
      params,
      signal: controller.signal,
      authUserId: users.user?.userId,
    });
    if (version === generation) {
      items.value = result.data.items;
      hasMore.value = result.data.hasMore;
    }
  } catch (failure) {
    if (!isAbortError(failure) && version === generation) {
      error.value = typeof failure === "string" ? failure : "加载失败，请重试";
    }
  } finally {
    if (version === generation) busy.value = false;
  }
}

function selectStatusTab(tabId) {
  if (statusFilter.value === tabId) return;
  statusFilter.value = tabId;
  page.value = 1;
  load();
}

async function executeMutation(action, successText = "已保存") {
  const version = generation;
  if (!users.isLogin) return;
  busy.value = true;
  try {
    await action(controller.signal);
    if (version === generation) {
      ElMessage.success(successText);
      notifyCommentWatchUpdated();
      await load();
    }
  } catch (failure) {
    if (!isAbortError(failure) && version === generation) {
      ElMessage.error(
        typeof failure === "string" ? failure : "操作失败，请刷新后重试"
      );
    }
  } finally {
    if (version === generation) busy.value = false;
  }
}

async function mutateWithNormalConfirm(action, confirmation, successText = "已保存") {
  const version = generation;
  if (busy.value) return;
  if (confirmation) {
    try {
      await ElMessageBox.confirm(confirmation, "确认操作", {
        type: "warning",
        confirmButtonText: "确认",
        cancelButtonText: "取消",
      });
    } catch {
      return;
    }
  }
  if (version !== generation || !users.isLogin) return;
  await executeMutation(action, successText);
}

async function guardVideoMutation({ videoId, title, mode, normalConfirmation, action }) {
  if (busy.value || impactSubmitting.value) return;
  const version = generation;
  busy.value = true;
  let activePendingCount = 0;
  try {
    const res = await fetchCommentWatchPendingImpact(videoId, {
      signal: controller?.signal,
      authUserId: users.user?.userId,
    });
    activePendingCount = Number(res?.data?.activePendingCount) || 0;
  } catch (failure) {
    if (isAbortError(failure) || version !== generation) return;
    ElMessage.error(
      typeof failure === "string" ? failure : "校验评论值守待办失败，请重试"
    );
    busy.value = false;
    return;
  }
  busy.value = false;
  if (version !== generation) return;

  if (activePendingCount > 0) {
    impactWarning.value = {
      videoId: String(videoId),
      title: title || "",
      mode,
      count: activePendingCount,
      action,
    };
    return;
  }

  await mutateWithNormalConfirm(action, normalConfirmation);
}

function impactModalTitle(modal) {
  if (!modal) return "";
  if (modal.mode === "unpublish") {
    return `下架将作废 ${modal.count} 条未发值守待办`;
  }
  if (modal.mode === "delete") {
    return `删除将作废 ${modal.count} 条未发值守待办`;
  }
  return `修改将作废 ${modal.count} 条未发值守待办`;
}

function impactForceLabel(modal) {
  if (!modal) return "仍要执行";
  if (modal.mode === "unpublish") return "仍要下架";
  if (modal.mode === "delete") return "仍要删除";
  return "仍要保存";
}

function impactBodyDesc(modal) {
  if (!modal) return "";
  if (modal.mode === "unpublish") {
    return "下架已发布稿件后观众将无法观看";
  }
  if (modal.mode === "delete") {
    return "删除这份稿件后视频与评论关联记录将被移除";
  }
  return "修改已发布稿件后将重新进入审核";
}

function closeImpactModal() {
  if (impactSubmitting.value) return;
  impactWarning.value = null;
}

function handlePendingFirst() {
  if (!impactWarning.value || impactSubmitting.value) return;
  const targetVideoId = impactWarning.value.videoId;
  impactWarning.value = null;
  editing.value = null;
  router?.push({
    name: "CommentWatch",
    params: { videoId: String(targetVideoId) },
  });
}

async function confirmForceMutation() {
  if (!impactWarning.value || impactSubmitting.value) return;
  const current = impactWarning.value;
  impactSubmitting.value = true;
  try {
    await executeMutation(current.action);
    impactWarning.value = null;
    editing.value = null;
  } finally {
    impactSubmitting.value = false;
  }
}

function save() {
  if (!editing.value) return;
  const input = { ...editing.value };
  const patchAction = (signal) =>
    request({
      url: `/creator/videos/${encodeURIComponent(String(input.videoId))}`,
      method: "PATCH",
      data: input,
      signal,
      authUserId: users.user?.userId,
    });
  if (input.status === 2) {
    return guardVideoMutation({
      videoId: input.videoId,
      title: input.expectedTitle || input.title,
      mode: "edit",
      normalConfirmation: "修改已发布稿件后将重新进入审核，确认保存？",
      action: patchAction,
    });
  }
  return mutateWithNormalConfirm(patchAction, "");
}

function changeStatus(item) {
  const statusAction = (signal) =>
    request({
      url: `/creator/videos/${encodeURIComponent(String(item.videoId))}/status`,
      method: "PUT",
      data: {
        expectedStatus: item.status,
        status: item.status === 2 ? 0 : 1,
      },
      signal,
      authUserId: users.user?.userId,
    });
  if (item.status === 2) {
    return guardVideoMutation({
      videoId: item.videoId,
      title: item.title,
      mode: "unpublish",
      normalConfirmation: "下架后观众将无法观看，确认下架？",
      action: statusAction,
    });
  }
  return mutateWithNormalConfirm(statusAction, "确认重新提交审核？");
}

function remove(item) {
  if (props.kind === "videos") {
    const deleteAction = (signal) =>
      request({
        url: `/creator/videos/${encodeURIComponent(String(item.videoId))}`,
        method: "DELETE",
        signal,
        authUserId: users.user?.userId,
      });
    return guardVideoMutation({
      videoId: item.videoId,
      title: item.title,
      mode: "delete",
      normalConfirmation: "确认删除这份稿件？",
      action: deleteAction,
    });
  }

  const url = `/creator/feedback/${encodeURIComponent(String(props.kind))}/${encodeURIComponent(String(item.itemId))}`;
  return mutateWithNormalConfirm(
    (signal) =>
      request({
        url,
        method: "DELETE",
        signal,
        authUserId: users.user?.userId,
      }),
    props.kind === "COMMENT"
      ? "确认删除这条评论及其所有回复？"
      : "确认删除这条弹幕？"
  );
}

async function enableWatch(item) {
  if (busy.value) return;
  await executeMutation(
    (signal) =>
      setVideoCommentWatchEnabled(item.videoId, true, {
        signal,
        authUserId: users.user?.userId,
      }),
    "已开启 72 小时评论值守"
  );
}

function goWatchPage(videoId) {
  router?.push({
    name: "CommentWatch",
    params: { videoId: String(videoId) },
  });
}

function edit(item) {
  editing.value = {
    ...item,
    description: item.description || "",
    expectedTitle: item.title,
    expectedDescription: item.description || "",
  };
}

function navigate(delta) {
  page.value += delta;
  load();
}

watch(
  () => [props.kind, users.user.userId, users.isLogin],
  () => {
    page.value = 1;
    statusFilter.value = "all";
    impactWarning.value = null;
    load();
  },
  { immediate: true }
);

onBeforeUnmount(() => {
  generation++;
  controller?.abort();
});
</script>

<template>
  <section class="creator-manage">
    <header class="manage-heading">
      <div>
        <h1>
          {{
            kind === "videos"
              ? "稿件管理"
              : kind === "COMMENT"
              ? "评论管理"
              : "弹幕管理"
          }}
        </h1>
      </div>
      <router-link class="publish-action" to="/platform/upload/video"
        ><Plus />发布新视频</router-link
      >
    </header>
    <div class="manage-tabbar">
      <div v-if="kind === 'videos'" class="status-seg-group" role="group" aria-label="稿件状态筛选">
        <button
          v-for="tab in VIDEO_STATUS_TABS"
          :key="tab.id"
          type="button"
          class="status-seg-btn"
          :class="{ active: statusFilter === tab.id }"
          :aria-pressed="statusFilter === tab.id"
          @click="selectStatusTab(tab.id)"
        >
          {{ tab.label }}
        </button>
      </div>
      <span v-else class="manage-current">{{
        kind === "COMMENT" ? "全部评论" : "全部弹幕"
      }}</span>
      <span v-if="!busy && items.length" class="page-count"
        >本页 {{ items.length }} {{ kind === "videos" ? "份稿件" : "条" }}</span
      >
    </div>
    <div v-if="busy && !items.length" class="manage-loading" role="status">
      <div v-for="index in 3" :key="index"><i /><span /></div>
      <span class="loading-label">正在加载</span>
    </div>
    <div v-else-if="error" class="manage-empty" role="alert">
      <VideoCamera />
      <h2>暂时无法加载内容</h2>
      <p>{{ error }}</p>
      <button class="action-btn" type="button" @click="load">重试</button>
    </div>
    <div v-else-if="!items.length" class="manage-empty">
      <VideoCamera v-if="kind === 'videos'" /><ChatDotRound v-else />
      <h2>
        {{
          kind === "videos"
            ? "还没有符合条件的稿件"
            : kind === "COMMENT"
            ? "还没有收到评论"
            : "还没有收到弹幕"
        }}
      </h2>
      <router-link
        v-if="kind === 'videos' && statusFilter === 'all'"
        class="publish-action"
        to="/platform/upload/video"
        ><Plus />发布视频</router-link
      >
    </div>
    <template v-else>
      <div v-if="kind === 'videos'" class="manuscript-columns">
        <span>视频信息</span><span>状态</span><span>评论值守</span><span>操作</span>
      </div>
      <ul class="manage-items">
        <li
          v-for="item in items"
          :key="item.videoId + ':' + (item.itemId || '')"
          :class="kind === 'videos' ? 'manuscript-row' : 'feedback-row'"
        >
          <template v-if="kind === 'videos'">
            <div class="manuscript-content">
              <div class="manuscript-cover">
                <img
                  v-if="item.coverUrl"
                  :src="mediaUrl(item.coverUrl, 480)"
                  alt=""
                  loading="lazy"
                /><VideoPlay v-else />
              </div>
              <div class="manuscript-info">
                <h2>
                  <router-link
                    v-if="item.status === 2"
                    :to="`/video/${item.videoId}`"
                    >{{ item.title }}</router-link
                  ><template v-else>{{ item.title }}</template>
                </h2>
                <p v-if="item.description" class="manuscript-description">
                  {{ item.description }}
                </p>
                <span v-if="item.updatedAt" class="manuscript-date"
                  >最近编辑 {{ item.updatedAt.slice(0, 16) }}</span
                >
              </div>
            </div>
            <div class="manuscript-state">
              <span class="status-label" :class="`status-${item.status}`"
                ><i />{{ statusText(item.status) }}</span
              >
            </div>
            <div class="manuscript-watch">
              <template v-if="item.status === 2">
                <button
                  v-if="!item.watchState || item.watchState === 'NONE' || item.watchState === 'STOPPED'"
                  type="button"
                  class="action-btn"
                  :disabled="busy"
                  @click="enableWatch(item)"
                >
                  开启值守
                </button>
                <button
                  v-else-if="item.watchState === 'ACTIVE'"
                  type="button"
                  class="badge-combo"
                  @click="goWatchPage(item.videoId)"
                >
                  <span>值守中 · {{ formatRemainingHours(item.watchEndsAt) }}</span>
                  <span
                    v-if="item.watchPendingCount > 0"
                    class="badge-combo-dot"
                    :class="item.watchUrgentCount > 0 ? 'red' : 'green'"
                  >{{ item.watchPendingCount }}</span>
                </button>
                <button
                  v-else-if="item.watchState === 'PAUSED'"
                  type="button"
                  class="badge-combo badge-paused"
                  @click="goWatchPage(item.videoId)"
                >
                  <span>已暂停</span>
                  <span
                    v-if="item.watchPendingCount > 0"
                    class="badge-combo-dot"
                    :class="item.watchUrgentCount > 0 ? 'red' : 'green'"
                  >{{ item.watchPendingCount }}</span>
                </button>
                <button
                  v-else-if="item.watchState === 'ENDED' && item.watchPendingCount > 0"
                  type="button"
                  class="badge-combo badge-amber"
                  @click="goWatchPage(item.videoId)"
                >
                  <span>待处理</span>
                  <span
                    class="badge-combo-dot"
                    :class="item.watchUrgentCount > 0 ? 'red' : 'green'"
                  >{{ item.watchPendingCount }}</span>
                </button>
                <button
                  v-else
                  type="button"
                  class="badge-combo badge-ended"
                  @click="goWatchPage(item.videoId)"
                >
                  <span>72h 已结束</span>
                </button>
              </template>
              <span v-else class="watch-not-applicable">—</span>
            </div>
            <div class="manuscript-actions">
              <button type="button" class="action-btn edit-action" :disabled="busy" @click="edit(item)">
                <EditPen />编辑</button
              ><button
                v-if="item.status === 0 || item.status === 2"
                type="button"
                class="action-btn"
                :disabled="busy"
                @click="changeStatus(item)"
              >
                {{ item.status === 2 ? "下架" : "提交审核" }}</button
              ><button
                type="button"
                class="action-btn delete-action"
                :disabled="busy"
                @click="remove(item)"
              >
                删除
              </button>
            </div>
          </template>
          <template v-else
            ><span class="feedback-avatar" aria-hidden="true">{{
              Array.from(item.nickname || "用户")[0]
            }}</span>
            <div class="feedback-info">
              <div class="feedback-author">
                <strong>{{ item.nickname || "用户" }}</strong
                ><time>{{ item.createdAt }}</time>
              </div>
              <p class="feedback-content">{{ item.content }}</p>
              <div class="feedback-context">
                <VideoCamera /><span>{{ item.title }}</span
                ><span
                  v-if="item.positionSeconds != null"
                  class="feedback-position"
                  ><Clock />{{ Math.floor(item.positionSeconds / 60) }}:{{
                    String(Math.floor(item.positionSeconds % 60)).padStart(
                      2,
                      "0"
                    )
                  }}</span
                >
              </div>
            </div>
            <button
              type="button"
              class="action-btn feedback-delete"
              :disabled="busy"
              @click="remove(item)"
            >
              <Delete /><span
                >删除{{ kind === "COMMENT" ? "评论" : "弹幕" }}</span
              >
            </button></template
          >
        </li>
      </ul>
    </template>
    <footer v-if="items.length || page > 1" class="manage-pagination">
      <button type="button" class="action-btn" :disabled="busy || page <= 1" @click="navigate(-1)">
        <ArrowLeft />上一页</button
      ><span>{{ page }}</span
      ><button type="button" class="action-btn" :disabled="busy || !hasMore" @click="navigate(1)">
        下一页<ArrowRight />
      </button>
    </footer>

    <el-dialog
      :model-value="!!editing"
      title="编辑稿件"
      width="min(560px, calc(100vw - 32px))"
      class="creator-edit-dialog"
      :close-on-click-modal="false"
      align-center
      @close="editing = null"
    >
      <form v-if="editing" class="creator-edit-form" @submit.prevent="save">
        <label
          >标题<input
            v-model="editing.title"
            maxlength="255"
            required
            placeholder="给视频起个标题" /></label
        ><label
          >简介<textarea
            v-model="editing.description"
            maxlength="4096"
            rows="5"
            placeholder="介绍一下这份创作"
          ></textarea>
        </label>
        <p v-if="editing.status === 2">已发布稿件修改后会重新进入审核。</p>
        <div class="edit-form-actions">
          <button :disabled="busy || impactSubmitting" type="button" @click="editing = null">
            取消</button
          ><button class="save-edit" :disabled="busy || impactSubmitting" type="submit">
            保存
          </button>
        </div>
      </form>
    </el-dialog>

    <div
      v-if="impactWarning"
      class="impact-modal-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="impact-modal-title"
      @click.self="closeImpactModal"
    >
      <div class="impact-modal-box">
        <div class="impact-warn-head">
          <div class="impact-warn-icon" aria-hidden="true">!</div>
          <div>
            <h3 id="impact-modal-title" class="impact-warn-title">
              {{ impactModalTitle(impactWarning) }}
            </h3>
            <div v-if="impactWarning.title" class="impact-warn-sub">
              {{ impactWarning.title }}
            </div>
          </div>
        </div>
        <div class="impact-warn-body">
          {{ impactBodyDesc(impactWarning) }}，同时会<strong>停止当前评论值守，尚未发送的 {{ impactWarning.count }} 条待处理记录将全部失效无法发出</strong>。
        </div>
        <div class="impact-modal-actions">
          <button
            type="button"
            class="impact-btn impact-btn-primary"
            :disabled="impactSubmitting"
            @click="handlePendingFirst"
          >
            先处理这 {{ impactWarning.count }} 条
          </button>
          <button
            type="button"
            class="impact-btn"
            :disabled="impactSubmitting"
            @click="closeImpactModal"
          >
            取消
          </button>
          <button
            type="button"
            class="impact-btn impact-btn-danger"
            :disabled="busy || impactSubmitting"
            @click="confirmForceMutation"
          >
            {{ impactForceLabel(impactWarning) }}
          </button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.creator-manage {
  font-family: "Harmony Font", "Microsoft YaHei", sans-serif;
  padding: 28px 32px;
  color: #25272b;
  --manage-accent: #b45538;
  box-sizing: border-box;
}
.manage-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 24px;
  margin-bottom: 20px;
}
.manage-heading h1 {
  font-size: 24px;
  font-weight: 500;
  line-height: 32px;
  margin: 0;
}
.publish-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  background: var(--manage-accent);
  color: #fff;
  text-decoration: none;
  font-size: 13px;
  line-height: 20px;
  padding: 10px 16px;
  border-radius: 6px;
  white-space: nowrap;
}
.publish-action svg {
  width: 16px;
  height: 16px;
}
.publish-action:hover {
  background: #9f472f;
}
.manage-tabbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  min-height: 48px;
  padding-bottom: 10px;
  border-bottom: 1px solid #e9ecf0;
  gap: 12px;
  flex-wrap: wrap;
}
.status-seg-group {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 3px;
  background: #f1f3f6;
  border: 1px solid #dfe4ec;
  border-radius: 7px;
}
.status-seg-btn {
  font: inherit;
  font-size: 13px;
  color: #525965;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 5px;
  padding: 5px 12px;
  cursor: pointer;
}
.status-seg-btn:hover {
  background: rgba(255, 255, 255, 0.72);
  color: #181b20;
}
.status-seg-btn.active {
  background: #ffffff;
  color: var(--manage-accent);
  border-color: #dce1ea;
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06);
}
.manage-current {
  align-self: stretch;
  display: flex;
  align-items: center;
  border-bottom: 2px solid var(--manage-accent);
  color: var(--manage-accent);
  font-weight: 500;
  font-size: 14px;
  padding: 0 4px;
}
.page-count {
  font-size: 12px;
  color: #727985;
}
.manuscript-columns {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 92px 158px 200px;
  gap: 20px;
  background: #fafbfc;
  padding: 12px 16px;
  margin-top: 16px;
  font-size: 12px;
  color: #727985;
  border-radius: 4px;
}
.manuscript-columns span:last-child {
  text-align: right;
}
.manage-items {
  list-style: none;
  margin: 0;
  padding: 0;
}
.manuscript-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 92px 158px 200px;
  gap: 20px;
  align-items: center;
  padding: 22px 16px;
  border-bottom: 1px solid #f0f2f5;
}
.manuscript-content {
  display: flex;
  gap: 16px;
  min-width: 0;
}
.manuscript-cover {
  width: 168px;
  aspect-ratio: 16/9;
  display: grid;
  place-items: center;
  flex: none;
  align-self: flex-start;
  border-radius: 6px;
  overflow: hidden;
  background: #edf0f4;
}
.manuscript-cover img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.manuscript-cover > svg {
  width: 32px;
  height: 32px;
  color: #b0bac7;
}
.manuscript-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: center;
  padding: 4px 0;
}
.manuscript-info h2 {
  font-size: 14px;
  font-weight: 500;
  line-height: 22px;
  margin: 0 0 8px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
}
.manuscript-info h2 a {
  color: inherit;
  text-decoration: none;
}
.manuscript-info h2 a:hover {
  color: var(--manage-accent);
}
.manuscript-description {
  font-size: 12px;
  line-height: 18px;
  margin: 0 0 8px;
  color: #727985;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.manuscript-date {
  font-size: 11px;
  line-height: 18px;
  color: #727985;
}
.status-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  white-space: nowrap;
  color: #747b85;
}
.status-label i {
  height: 5px;
  width: 5px;
  border-radius: 50%;
  background: currentColor;
}
.status-2 {
  color: #348469;
}
.status-1 {
  color: #9a7637;
}
.manuscript-watch {
  display: flex;
  align-items: center;
}
.watch-not-applicable {
  color: #9ca3af;
  font-size: 12px;
}
.badge-combo {
  font: inherit;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid #f0cfc3;
  background: #fdf2ee;
  color: #b45538;
  cursor: pointer;
  white-space: nowrap;
}
.badge-combo:hover {
  background: #fae6de;
  border-color: #e5b7a5;
}
.badge-combo.badge-paused {
  background: #f3f4f6;
  border-color: #d1d5db;
  color: #4b5563;
}
.badge-combo.badge-paused:hover {
  background: #e5e7eb;
}
.badge-combo.badge-amber {
  background: #fffbeb;
  border-color: #fde68a;
  color: #b45309;
}
.badge-combo.badge-amber:hover {
  background: #fef3c7;
}
.badge-combo.badge-ended {
  background: #eef1f5;
  border-color: #dce1ea;
  color: #525965;
}
.badge-combo.badge-ended:hover {
  background: #e2e7ef;
}
.badge-combo-dot {
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  color: #ffffff;
  line-height: 15px;
}
.badge-combo-dot.red {
  background: #d93025;
}
.badge-combo-dot.green {
  background: #15803d;
}
.manuscript-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}
.action-btn {
  font: inherit;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  cursor: pointer;
  background: #ffffff;
  border: 1px solid #cdd4e0;
  color: #25272b;
  border-radius: 6px;
  padding: 5px 10px;
  font-size: 12px;
  white-space: nowrap;
}
.action-btn svg {
  width: 14px;
  height: 14px;
}
.action-btn:hover:not(:disabled) {
  background: #f5f7fa;
  border-color: #b4becf;
}
.action-btn:disabled {
  opacity: 0.44;
  cursor: not-allowed;
}
.edit-action {
  color: var(--manage-accent);
  border-color: #f0cfc3;
  background: #fdf2ee;
}
.edit-action:hover:not(:disabled) {
  background: #fae6de;
  border-color: #e5b7a5;
}
.delete-action,
.feedback-delete {
  color: #d93025;
  border-color: #f5a8a1;
}
.delete-action:hover:not(:disabled),
.feedback-delete:hover:not(:disabled) {
  background: #fef2f2;
  border-color: #ef867c;
}
.manage-pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 16px;
  margin-top: 28px;
}
.manage-pagination > span {
  font-size: 13px;
  color: #727985;
  min-width: 24px;
  text-align: center;
  font-variant-numeric: tabular-nums;
}
.feedback-row {
  display: flex;
  gap: 12px;
  padding: 24px 4px;
  border-bottom: 1px solid #eef0f3;
}
.feedback-avatar {
  width: 36px;
  height: 36px;
  flex: none;
  display: grid;
  place-items: center;
  border-radius: 50%;
  background: #eceff3;
  color: #727985;
  font-size: 14px;
}
.feedback-info {
  flex: 1;
  min-width: 0;
}
.feedback-author {
  display: flex;
  align-items: center;
  gap: 16px;
  font-size: 12px;
  line-height: 20px;
}
.feedback-author strong {
  font-weight: 500;
  color: #49515c;
}
.feedback-author time {
  color: #727985;
  font-size: 11px;
}
.feedback-content {
  font-size: 14px;
  line-height: 23px;
  margin: 8px 0 12px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.feedback-context {
  display: flex;
  align-items: center;
  gap: 6px;
  color: #727985;
  font-size: 12px;
  line-height: 20px;
}
.feedback-context > svg {
  width: 14px;
  height: 14px;
  flex: none;
}
.feedback-context > span:first-of-type {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.feedback-position {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: none;
  margin-left: 8px;
  font-variant-numeric: tabular-nums;
}
.feedback-position svg {
  height: 13px;
  width: 13px;
}
.feedback-delete {
  align-self: center;
}
.manage-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  min-height: 320px;
  gap: 12px;
}
.manage-empty > svg {
  width: 44px;
  height: 44px;
  color: #b8c1cc;
}
.manage-empty h2 {
  font-size: 17px;
  line-height: 24px;
  font-weight: 400;
  margin: 0;
}
.manage-empty p {
  font-size: 13px;
  color: #727985;
  margin: 0;
  line-height: 20px;
}
.manage-empty .publish-action {
  margin-top: 8px;
}
.manage-loading {
  padding-top: 24px;
}
.manage-loading > div {
  display: flex;
  gap: 16px;
  margin-bottom: 24px;
}
.manage-loading i {
  display: block;
  width: 168px;
  height: 94px;
  border-radius: 6px;
  background: #f0f2f6;
}
.manage-loading span:not(.loading-label) {
  height: 56px;
  flex: 1;
  background: #f7f8fa;
  border-radius: 4px;
}
.loading-label {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
}
.creator-edit-form label {
  display: block;
  margin: 8px 0 20px;
  color: #434b56;
  font-size: 13px;
}
.creator-edit-form input,
.creator-edit-form textarea {
  display: block;
  box-sizing: border-box;
  width: 100%;
  margin-top: 8px;
  padding: 10px 12px;
  border: 1px solid #dfe3e9;
  border-radius: 6px;
  background: #fff;
  outline: none;
  font: inherit;
  color: #25272b;
  line-height: 22px;
  resize: vertical;
}
.creator-edit-form input:focus,
.creator-edit-form textarea:focus {
  border-color: var(--manage-accent);
}
.creator-edit-form > p {
  font-size: 12px;
  line-height: 20px;
  color: #8a713c;
}
.edit-form-actions {
  display: flex;
  justify-content: flex-end;
  gap: 12px;
  margin-top: 24px;
}
.edit-form-actions button {
  font-family: inherit;
  border-radius: 6px;
  cursor: pointer;
  padding: 8px 20px;
  border: 1px solid #cdd4e0;
  background: #ffffff;
  color: #25272b;
  font-size: 13px;
}
.edit-form-actions button:hover:not(:disabled) {
  background: #f5f7fa;
}
.edit-form-actions .save-edit {
  color: #fff;
  background: var(--manage-accent);
  border-color: var(--manage-accent);
}
.edit-form-actions .save-edit:hover:not(:disabled) {
  background: #9f462b;
}
.impact-modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(15, 23, 42, 0.48);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 3000;
  padding: 16px;
}
.impact-modal-box {
  width: 100%;
  max-width: 500px;
  background: #ffffff;
  border-radius: 10px;
  border: 2px solid #fca5a5;
  box-shadow: 0 20px 50px rgba(15, 23, 42, 0.24);
  padding: 20px 22px;
  box-sizing: border-box;
}
.impact-warn-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 12px;
}
.impact-warn-icon {
  width: 34px;
  height: 34px;
  border-radius: 8px;
  background: #fef2f2;
  color: #d93025;
  border: 1px solid #fecaca;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 800;
  font-size: 17px;
  flex-shrink: 0;
}
.impact-warn-title {
  margin: 0;
  font-size: 15px;
  font-weight: 700;
  color: #991b1b;
}
.impact-warn-sub {
  font-size: 12px;
  color: #7f1d1d;
  margin-top: 2px;
}
.impact-warn-body {
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 7px;
  padding: 10px 12px;
  font-size: 13px;
  color: #7f1d1d;
  line-height: 1.55;
  margin-bottom: 16px;
}
.impact-modal-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}
.impact-btn {
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  padding: 6px 14px;
  border-radius: 6px;
  border: 1px solid #cdd4e0;
  background: #ffffff;
  color: #181b20;
  cursor: pointer;
}
.impact-btn:hover:not(:disabled) {
  background: #f5f7fa;
}
.impact-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.impact-btn-primary {
  background: #b45538;
  border-color: #b45538;
  color: #ffffff;
}
.impact-btn-primary:hover:not(:disabled) {
  background: #9f462b;
  border-color: #9f462b;
}
.impact-btn-danger {
  background: #ffffff;
  border-color: #f5a8a1;
  color: #d93025;
}
.impact-btn-danger:hover:not(:disabled) {
  background: #fef2f2;
  border-color: #ef867c;
}
:global(.creator-edit-dialog) {
  background: #fff !important;
  --manage-accent: #b45538;
  border-radius: 10px !important;
}
.creator-manage :focus-visible {
  outline: 2px solid var(--manage-accent);
  outline-offset: 3px;
}
@media (max-width: 1100px) {
  .manuscript-cover {
    width: 140px;
  }
  .manuscript-row,
  .manuscript-columns {
    grid-template-columns: minmax(0, 1fr) 80px 142px 176px;
    gap: 14px;
  }
}
@media (max-width: 699px) {
  .creator-manage {
    padding: 24px 16px;
  }
  .manuscript-columns {
    display: none;
  }
  .manuscript-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    padding: 20px 0;
    gap: 12px;
  }
  .manuscript-content {
    grid-column: 1 / -1;
    gap: 12px;
  }
  .manuscript-cover {
    width: 124px;
  }
  .manuscript-actions {
    grid-column: 1 / -1;
    justify-content: flex-end;
  }
}
</style>
