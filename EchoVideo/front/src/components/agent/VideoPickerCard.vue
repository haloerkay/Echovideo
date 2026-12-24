<template>
  <div v-if="picker?.active" class="video-picker-card" data-testid="video-picker-card">
    <div v-if="picker.candidates?.length" class="picker-candidates">
      <button
        v-for="item in picker.candidates"
        :key="item.videoId"
        type="button"
        class="candidate-btn"
        :disabled="disabled"
        @click="$emit('select', { videoId: item.videoId, title: item.title, publishedAt: item.publishedDate })"
      >
        <span class="candidate-title">{{ item.title }}</span>
        <span class="candidate-meta">{{ item.publishedDate ? `${item.publishedDate} · ` : '' }}视频 {{ item.videoId }}</span>
      </button>
    </div>

    <div class="picker-browse-row">
      <button
        type="button"
        class="browse-btn"
        :disabled="disabled"
        :aria-expanded="expanded ? 'true' : 'false'"
        @click="toggleBrowse"
      >
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <circle cx="11" cy="11" r="8" />
          <path d="m21 21-4.3-4.3" />
        </svg>
        <span>{{ expanded ? '收起全部视频' : picker.candidates?.length ? '都不是，搜索或浏览全部视频' : '浏览我的全部视频' }}</span>
      </button>
    </div>

    <div v-if="expanded" class="browse-panel">
      <input
        v-model="searchQuery"
        type="search"
        class="picker-search"
        placeholder="输入片名关键词筛选…"
        aria-label="搜索我的视频"
        :disabled="disabled"
        @input="onSearchInput"
      >
      <p v-if="errorMessage" class="picker-status error" role="alert">{{ errorMessage }}</p>
      <p v-else-if="loading && !items.length" class="picker-status">正在加载我的视频…</p>
      <p v-else-if="!loading && !items.length" class="picker-status">未找到匹配的本人视频。</p>

      <div v-if="items.length" class="browse-list">
        <button
          v-for="item in items"
          :key="item.videoId"
          type="button"
          class="candidate-btn"
          :disabled="disabled"
          @click="$emit('select', { videoId: item.videoId, title: item.title, publishedAt: formatDate(item.publishedAt) })"
        >
          <span class="candidate-title">{{ item.title }}</span>
          <span class="candidate-meta">{{ formatDate(item.publishedAt) }}{{ formatDuration(item.durationMs) ? ` · ${formatDuration(item.durationMs)}` : '' }} · 视频 {{ item.videoId }}</span>
        </button>
      </div>

      <button
        v-if="hasMore"
        type="button"
        class="load-more-btn"
        :disabled="disabled || loading"
        @click="loadMore"
      >
        {{ loading ? '正在加载…' : '加载更多' }}
      </button>
    </div>
  </div>
</template>

<script setup>
/* global defineProps, defineEmits */
import { onBeforeUnmount, reactive, ref, toRefs } from 'vue';
import { getMyVideos } from '@/api/agent';
import { createVideoPickerSearch } from '@/agent/video-picker.mjs';

defineProps({
  picker: { type: Object, required: true },
  disabled: { type: Boolean, default: false },
});
defineEmits(['select']);

const expanded = ref(false);
const searchQuery = ref('');
const searchState = reactive({ items: [], nextOffset: 0, hasMore: false, loading: false, errorMessage: '' });
const { items, hasMore, loading, errorMessage } = toRefs(searchState);
const search = createVideoPickerSearch(searchState, getMyVideos);
let debounceTimer = null;

function formatDate(iso) {
  if (!iso || typeof iso !== 'string') return '';
  return iso.slice(0, 10);
}

function formatDuration(ms) {
  if (!Number.isFinite(ms) || ms <= 0) return '';
  const totalSec = Math.floor(ms / 1000);
  const min = Math.floor(totalSec / 60);
  const sec = String(totalSec % 60).padStart(2, '0');
  return `${min}:${sec}`;
}

function toggleBrowse() {
  expanded.value = !expanded.value;
  if (!expanded.value) {
    clearTimeout(debounceTimer);
    search.reset();
    search.cancel();
    searchQuery.value = '';
  } else {
    search.fetchPage(searchQuery.value);
  }
}

function onSearchInput() {
  clearTimeout(debounceTimer);
  search.reset();
  debounceTimer = setTimeout(() => {
    search.fetchPage(searchQuery.value);
  }, 250);
}

function loadMore() {
  search.fetchPage(searchQuery.value, true);
}

onBeforeUnmount(() => {
  clearTimeout(debounceTimer);
  search.cancel();
});
</script>

<style scoped>
.video-picker-card {
  margin: 12px 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-width: 100%;
  box-sizing: border-box;
}
.picker-candidates,
.browse-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.candidate-btn,
.browse-btn,
.load-more-btn {
  width: 100%;
  text-align: left;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--workbench-border);
  background: var(--workbench-raised);
  color: var(--workbench-ink);
  cursor: pointer;
  transition: border-color 150ms, background-color 150ms;
  box-sizing: border-box;
}
.candidate-btn:hover:not(:disabled),
.candidate-btn:focus-visible:not(:disabled),
.browse-btn:hover:not(:disabled),
.browse-btn:focus-visible:not(:disabled),
.load-more-btn:hover:not(:disabled),
.load-more-btn:focus-visible:not(:disabled) {
  border-color: var(--workbench-accent);
  background: var(--workbench-soft);
}
.candidate-btn:disabled,
.browse-btn:disabled,
.load-more-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.candidate-btn {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.candidate-title {
  font-size: 13px;
  font-weight: 500;
  overflow-wrap: anywhere;
}
.candidate-meta {
  font-size: 11px;
  color: var(--workbench-muted);
}
.picker-browse-row {
  display: flex;
}
.browse-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: auto;
  font-size: 12px;
  font-weight: 500;
}
.browse-panel {
  padding: 10px;
  border: 1px solid var(--workbench-border);
  border-radius: 8px;
  background: var(--workbench-paper);
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-width: 100%;
  box-sizing: border-box;
}
.picker-search {
  width: 100%;
  padding: 8px 10px;
  border: 1px solid var(--workbench-border);
  border-radius: 6px;
  background: var(--workbench-raised);
  color: var(--workbench-ink);
  font-size: 13px;
  box-sizing: border-box;
}
.browse-list {
  max-height: 260px;
  overflow-y: auto;
}
.load-more-btn {
  text-align: center;
  font-size: 12px;
}
.picker-status {
  margin: 2px 0;
  font-size: 12px;
  color: var(--workbench-muted);
}
.picker-status.error {
  color: var(--workbench-error);
}
</style>
