import request from "@/lib/request";

export const WATCH_UPDATED_EVENT = "echoframe:watch-updated";

export function notifyCommentWatchUpdated() {
  if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
    window.dispatchEvent(new CustomEvent(WATCH_UPDATED_EVENT));
  }
}

export function isAbortError(error) {
  if (!error) return false;
  return (
    error.name === "CanceledError" ||
    error.name === "AbortError" ||
    error.code === "ERR_CANCELED"
  );
}

export function formatRemainingHours(endsAt, nowMs = Date.now()) {
  if (!endsAt) return "72h";
  const endMs = Date.parse(endsAt);
  if (Number.isNaN(endMs)) return "72h";
  const hours = Math.max(0, Math.ceil((endMs - nowMs) / 3600000));
  return `${hours}h`;
}

export function formatDurationLabel(seconds) {
  const num = Number(seconds);
  if (!Number.isFinite(num) || num <= 0) return "00:00";
  const total = Math.floor(num);
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function formatWatchTime(value) {
  if (!value) return "";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value);
  return parsed.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function reqOptions(options = {}) {
  const extra = {};
  if (options.signal) extra.signal = options.signal;
  if (options.authUserId !== undefined) extra.authUserId = options.authUserId;
  return extra;
}

function encodeId(id) {
  return encodeURIComponent(String(id));
}

export function fetchCreatorVideos({ page = 1, status } = {}, options = {}) {
  const params = { page };
  if (status !== undefined && status !== null && status !== "") {
    params.status = status;
  }
  return request({
    url: "/creator/videos",
    method: "GET",
    params,
    ...reqOptions(options),
  });
}

export function updateCreatorVideo(videoId, data, options = {}) {
  return request({
    url: `/creator/videos/${encodeId(videoId)}`,
    method: "PATCH",
    data,
    ...reqOptions(options),
  });
}

export function updateCreatorVideoStatus(videoId, data, options = {}) {
  return request({
    url: `/creator/videos/${encodeId(videoId)}/status`,
    method: "PUT",
    data,
    ...reqOptions(options),
  });
}

export function deleteCreatorVideo(videoId, options = {}) {
  return request({
    url: `/creator/videos/${encodeId(videoId)}`,
    method: "DELETE",
    ...reqOptions(options),
  });
}

export function fetchCreatorFeedback(
  { source = "COMMENT", page = 1, videoId = "", replyStatus = "all", keyword = "" } = {},
  options = {}
) {
  const params = { source, page };
  if (source === "COMMENT") {
    params.videoId = videoId && videoId !== "all" ? String(videoId) : "";
    params.replyStatus = replyStatus || "all";
    params.keyword = keyword || "";
  }
  return request({
    url: "/creator/feedback",
    method: "GET",
    params,
    ...reqOptions(options),
  });
}

export function deleteCreatorFeedback(source, itemId, options = {}) {
  return request({
    url: `/creator/feedback/${encodeId(source)}/${encodeId(itemId)}`,
    method: "DELETE",
    ...reqOptions(options),
  });
}

export function replyCreatorComment(commentId, { videoId, content }, options = {}) {
  return request({
    url: `/creator/comments/${encodeId(commentId)}/reply`,
    method: "POST",
    data: {
      videoId: String(videoId),
      content: String(content ?? ""),
    },
    ...reqOptions(options),
  });
}

export function fetchCommentWatchVideos(options = {}) {
  return request({
    url: "/creator/comment-watch/videos",
    method: "GET",
    ...reqOptions(options),
  });
}

export function fetchVideoCommentWatch(
  videoId,
  { before = null, tab = "auto", page = 1, hidePlayerReplied = false, historyFilter = "all" } = {},
  options = {}
) {
  const params = {
    tab,
    page,
    hidePlayerReplied: Boolean(hidePlayerReplied),
    historyFilter: historyFilter || "all",
  };
  if (before !== null && before !== undefined && before !== "") {
    params.before = String(before);
  }
  return request({
    url: `/creator/videos/${encodeId(videoId)}/comment-watch`,
    method: "GET",
    params,
    ...reqOptions(options),
  });
}

export function setVideoCommentWatchEnabled(videoId, enabled, options = {}) {
  return request({
    url: `/creator/videos/${encodeId(videoId)}/comment-watch`,
    method: "PUT",
    data: { enabled: Boolean(enabled) },
    ...reqOptions(options),
  });
}

export function approveCommentWatchItem(videoId, commentId, text, options = {}) {
  return request({
    url: `/creator/videos/${encodeId(videoId)}/comment-watch/${encodeId(commentId)}/approve`,
    method: "POST",
    data: { text: String(text ?? "") },
    ...reqOptions(options),
  });
}

export function dismissCommentWatchItem(videoId, commentId, options = {}) {
  return request({
    url: `/creator/videos/${encodeId(videoId)}/comment-watch/${encodeId(commentId)}/dismiss`,
    method: "POST",
    ...reqOptions(options),
  });
}

export function batchApproveCommentWatch(videoId, items, options = {}) {
  return request({
    url: `/creator/videos/${encodeId(videoId)}/comment-watch/batch-approve`,
    method: "POST",
    data: {
      items: (items || []).map((item) => ({
        commentId: String(item.commentId),
        text: String(item.text ?? ""),
      })),
    },
    ...reqOptions(options),
  });
}

export function batchDismissCommentWatch(videoId, commentIds, options = {}) {
  return request({
    url: `/creator/videos/${encodeId(videoId)}/comment-watch/batch-dismiss`,
    method: "POST",
    data: {
      commentIds: (commentIds || []).map((id) => String(id)),
    },
    ...reqOptions(options),
  });
}

export function batchUndoCommentWatch(videoId, { commentIds, opType, batchKey }, options = {}) {
  return request({
    url: `/creator/videos/${encodeId(videoId)}/comment-watch/batch-undo`,
    method: "POST",
    data: {
      commentIds: (commentIds || []).map((id) => String(id)),
      opType: String(opType),
      batchKey: batchKey == null ? "" : String(batchKey),
    },
    ...reqOptions(options),
  });
}

export function fetchCommentWatchPendingImpact(videoId, options = {}) {
  return request({
    url: `/creator/videos/${encodeId(videoId)}/comment-watch/pending-impact`,
    method: "GET",
    ...reqOptions(options),
  });
}

export function stopVideoCommentWatch(videoId, options = {}) {
  return request({
    url: `/creator/videos/${encodeId(videoId)}/comment-watch/stop`,
    method: "POST",
    ...reqOptions(options),
  });
}

export function retryCommentWatchItem(videoId, commentId, text, options = {}) {
  return request({
    url: `/creator/videos/${encodeId(videoId)}/comment-watch/items/${encodeId(commentId)}/retry`,
    method: "POST",
    data: { text: String(text ?? "") },
    ...reqOptions(options),
  });
}
