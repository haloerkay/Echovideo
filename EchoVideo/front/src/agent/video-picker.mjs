const PICKER_CLARIFICATION_HINT = /找到了多条视频|尚未找到可确定的目标视频|请先选择视频|请告诉我视频号或片名|请提供完整片名或视频号|要为哪个视频|请明确一个|指定要分析哪条视频|请回复[“"]视频ID[”"]/;
const CANDIDATE_LINE = /^\s*(\d+)\.\s*(.+?)\s*[（(]视频([1-9]\d{0,18})(?:\s*·\s*([^）)]+))?[）)]\s*$/;
export const MAX_VIDEOS_OFFSET = 1000;

export function isVideoPickerClarification(text) {
  return typeof text === 'string' && PICKER_CLARIFICATION_HINT.test(text);
}

export function parseVideoSelectionReply(text) {
  if (typeof text !== 'string') return null;
  const match = text.trim().match(/^视频\s*([1-9]\d{0,18})$/);
  return match ? match[1] : null;
}

export function extractVideoPicker(snapshot) {
  if (!snapshot || snapshot.status !== 'NEEDS_INPUT') {
    return { active: false, candidates: [], allowBrowseAll: false };
  }
  const clarification = typeof snapshot.clarification === 'string' ? snapshot.clarification : '';
  const spec = snapshot.preparation?.specification;
  const lookupNeedsVideo =
    spec?.type === 'resource.lookup' && spec?.conditions?.selection_required === true;
  if (!isVideoPickerClarification(clarification) && !lookupNeedsVideo) {
    return { active: false, candidates: [], allowBrowseAll: false };
  }
  const candidates = [];
  for (const line of clarification.split(/\r?\n/)) {
    const match = line.match(CANDIDATE_LINE);
    if (!match) continue;
    candidates.push({
      index: Number(match[1]),
      title: match[2].trim(),
      videoId: match[3],
      publishedDate: (match[4] || '').trim(),
    });
    if (candidates.length >= 5) break;
  }
  return { active: true, candidates, allowBrowseAll: true };
}

export function myVideosPath({ query = '', offset = 0, limit = 10, beforeVideoId } = {}) {
  if (beforeVideoId != null) {
    if (!/^[1-9]\d{0,18}$/.test(beforeVideoId) || query || offset) throw new RangeError('Invalid history cursor');
    return '/api/agent/videos/mine/history?beforeVideoId=' + beforeVideoId;
  }
  const safeQuery = String(query ?? '').slice(0, 120);
  if (offset > MAX_VIDEOS_OFFSET) throw new RangeError('Video search offset exceeds the limit');
  const safeOffset = Number.isSafeInteger(offset) && offset >= 0 ? offset : 0;
  const safeLimit = Number.isSafeInteger(limit) && limit >= 1 && limit <= 20 ? limit : 10;
  const params = new URLSearchParams({
    query: safeQuery,
    offset: String(safeOffset),
    limit: String(safeLimit),
  });
  return `/api/agent/videos/mine?${params.toString()}`;
}

export function createVideoPickerSearch(state, getMyVideos) {
  let requestSeq = 0;
  let requestController;

  function cancel() {
    requestSeq++;
    requestController?.abort();
    requestController = undefined;
    state.loading = false;
  }

  function reset() {
    cancel();
    state.items = [];
    state.nextOffset = 0;
    state.hasMore = false;
    state.errorMessage = '';
    state.loading = true;
  }

  async function fetchPage(query, append = false) {
    if (append) {
      if (state.loading || !state.hasMore || state.nextOffset <= 0 || state.nextOffset > MAX_VIDEOS_OFFSET) return;
      cancel();
    } else {
      reset();
    }
    const offset = state.nextOffset;
    const seq = requestSeq;
    requestController = new AbortController();
    state.loading = true;
    state.errorMessage = '';
    try {
      const cursor = append && !query.trim() ? state.items.at(-1)?.videoId : null;
      const params = cursor ? { beforeVideoId: cursor } : { query: query.trim(), offset, limit: 10 };
      const page = await getMyVideos(params, requestController.signal);
      if (seq !== requestSeq) return;
      const list = Array.isArray(page?.items) ? page.items : [];
      if (cursor && list.some(item => item.videoId === cursor)) throw new Error('作品列表已变化，请重新打开');
      const next = cursor ? list.length : Number.isSafeInteger(page?.nextOffset) ? page.nextOffset : offset + list.length;
      state.items = append ? [...state.items, ...list] : list;
      state.nextOffset = Math.min(next, MAX_VIDEOS_OFFSET);
      state.hasMore = Boolean(page?.hasMore) && next > (cursor ? 0 : offset) && next <= MAX_VIDEOS_OFFSET;
    } catch (error) {
      if (seq === requestSeq && error?.name !== 'AbortError') {
        state.errorMessage = error?.message || '视频列表加载失败';
      }
    } finally {
      if (seq === requestSeq) state.loading = false;
    }
  }

  return { fetchPage, reset, cancel };
}
