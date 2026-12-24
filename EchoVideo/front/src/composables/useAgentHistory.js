import { computed } from 'vue';
import { validRunId } from '@/agent/protocol.mjs';

/** User-scoped local indexes contain neither authentication tokens nor report bodies. */
export function useAgentHistory({ ownerId, history, turns, displayTurns }) {
const historyKey = computed(() => `TIANMU_agent_runs_${ownerId.value}`);
function resolveTitle(turn) {
  const displayList = Array.isArray(displayTurns?.value) ? displayTurns.value : [];
  const rawList = Array.isArray(turns?.value) ? turns.value : [];
  const displayed = displayList.find(
    (item) => item && !item.command && typeof item.message === 'string' && item.message.trim()
  );
  const fallback = rawList.find(
    (item) => item && !item.command && typeof item.message === 'string' && item.message.trim()
  );
  const source = displayed || fallback || turn;
  let raw = String(source?.message || turn?.message || '').trim();
  const selectedVideoId = String(
    source?.selectedVideo?.videoId || (source === turn ? turn?.selectedVideo?.videoId : '') || ''
  ).trim();
  if (/^[1-9]\d{0,18}$/.test(selectedVideoId)) {
    const stripped = raw.replace(new RegExp(`^视频${selectedVideoId}\\s+`), '').trim();
    if (stripped) raw = stripped;
  }
  return raw.slice(0, 44);
}
function readHistory() {
  try {
    const data = JSON.parse(localStorage.getItem(historyKey.value));
    history.value = Array.isArray(data)
      ? data
          .filter((item) => item && validRunId(item.runId) && typeof item.title === 'string')
          .slice(0, 30)
      : [];
  } catch {
    history.value = [];
  }
}
function saveHistory(turn) {
  const item = {
    runId: turn.runId,
    title: resolveTitle(turn),
    sessionId: turn.snapshot.sessionId,
    createdAt: turn.snapshot.createdAt,
    status: turn.snapshot.status,
    videoId: turn.videoId,
  };
  history.value = [
    item,
    ...history.value.filter(
      (entry) =>
        entry.runId !== item.runId && (!item.sessionId || entry.sessionId !== item.sessionId)
    ),
  ].slice(0, 30);
  try {
    localStorage.setItem(historyKey.value, JSON.stringify(history.value));
  } catch {
    /* History storage must not interrupt an analysis. */
  }
}
return { readHistory, saveHistory };
}
