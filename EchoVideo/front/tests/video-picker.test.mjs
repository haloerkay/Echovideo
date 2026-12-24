import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { computed, ref } from 'vue'
import { validRunId } from '../src/agent/protocol.mjs'
import {
  createVideoPickerSearch,
  extractVideoPicker,
  isVideoPickerClarification,
  parseVideoSelectionReply,
  myVideosPath,
} from '../src/agent/video-picker.mjs'
import { historicalTurns, foldConversationTurns } from '../src/agent/session-history.mjs'

function loadUseAgentHistory(storageMap) {
  const source = fs
    .readFileSync(new URL('../src/composables/useAgentHistory.js', import.meta.url), 'utf8')
    .replace(/^import[^\n]*\r?\n/gm, '')
    .replace(/^export /gm, '')
  const mockLocalStorage = {
    getItem(key) {
      return storageMap.has(key) ? storageMap.get(key) : null
    },
    setItem(key, value) {
      storageMap.set(key, String(value))
    },
  }
  return new Function('computed', 'validRunId', 'localStorage', `${source}\nreturn { useAgentHistory };`)(
    computed,
    validRunId,
    mockLocalStorage
  ).useAgentHistory
}

test('extractVideoPicker parses multi-candidate and missing-video clarifications and deactivates when resolved', () => {
  const candidateSnapshot = {
    status: 'NEEDS_INPUT',
    clarification:
      '找到了多条视频，请选一条：\n'
      + '1. 【鲍里斯：红色利刃】红色警戒电影级AI短片 第一集 坐标（视频10007 · 2026-09-22）\n'
      + '2. 【鲍里斯：红色利刃】红色警戒电影级AI短片第二集（视频10008 · 2026-10-04）\n'
      + '可以回复“第一个”、“第二个”、片名关键词或视频ID。',
  }
  const picker = extractVideoPicker(candidateSnapshot)
  assert.equal(picker.active, true)
  assert.equal(picker.allowBrowseAll, true)
  assert.deepEqual(picker.candidates, [
    {
      index: 1,
      title: '【鲍里斯：红色利刃】红色警戒电影级AI短片 第一集 坐标',
      videoId: '10007',
      publishedDate: '2026-09-22',
    },
    {
      index: 2,
      title: '【鲍里斯：红色利刃】红色警戒电影级AI短片第二集',
      videoId: '10008',
      publishedDate: '2026-10-04',
    },
  ])

  const missingPicker = extractVideoPicker({
    status: 'NEEDS_INPUT',
    clarification: '要为哪个视频生成报告？请先选择视频或提供视频ID。',
  })
  assert.equal(missingPicker.active, true)
  assert.equal(missingPicker.allowBrowseAll, true)
  assert.deepEqual(missingPicker.candidates, [])

  const inactive = extractVideoPicker({
    status: 'SUCCEEDED',
    clarification: candidateSnapshot.clarification,
  })
  assert.equal(inactive.active, false)

  const nonVideoClarification = extractVideoPicker({
    status: 'NEEDS_INPUT',
    clarification: '你想看哪段时间的反馈？可以说最近 7 天、最近 30 天、全部。',
  })
  assert.equal(nonVideoClarification.active, false)
})

test('myVideosPath builds validated endpoint URL with query, offset, and limit', () => {
  assert.equal(
    myVideosPath({ query: '豆腐', offset: 10, limit: 5 }),
    '/api/agent/videos/mine?query=%E8%B1%86%E8%85%90&offset=10&limit=5'
  )
  assert.equal(
    myVideosPath({ offset: -5, limit: 99 }),
    '/api/agent/videos/mine?query=&offset=0&limit=10'
  )
  assert.equal(parseVideoSelectionReply('视频10008'), '10008')
  assert.equal(parseVideoSelectionReply('视频10008 顺便看看前3天'), null)
  assert.equal(isVideoPickerClarification('请明确一个本人视频及有效时间区间'), true)
})

test('video picker can fetch the last allowed page without wrapping to the first one', async () => {
  assert.match(myVideosPath({ offset: 1000 }), /offset=1000/)
  assert.throws(() => myVideosPath({ offset: 1010 }), RangeError)
  const state = { items: ['previous page'], nextOffset: 1000, hasMore: true, loading: false, errorMessage: '' }
  const offsets = []
  const search = createVideoPickerSearch(state, async ({ offset }) => {
    offsets.push(offset)
    return { items: ['last page'], nextOffset: 1010, hasMore: true }
  })
  await search.fetchPage('豆腐', true)
  await search.fetchPage('豆腐', true)
  assert.deepEqual(offsets, [1000])
  assert.deepEqual(state.items, ['previous page', 'last page'])
  assert.equal(state.nextOffset, 1000)
  assert.equal(state.hasMore, false)
})

test('switching a video search invalidates old requests before debounce and protects new loading state', async () => {
  const state = { items: [], nextOffset: 0, hasMore: false, loading: false, errorMessage: '' }
  const pending = []
  const search = createVideoPickerSearch(state, (params, signal) => new Promise((resolve, reject) => {
    pending.push({ ...params, signal, resolve, reject })
  }))
  const first = search.fetchPage('A')
  pending[0].resolve({ items: ['A1'], nextOffset: 10, hasMore: true })
  await first
  const oldAppend = search.fetchPage('A', true)
  assert.equal(pending[1].offset, 10)
  search.reset()
  assert.equal(pending[1].signal.aborted, true)
  assert.equal(state.nextOffset, 0)
  assert.equal(state.hasMore, false)
  assert.deepEqual(state.items, [])
  await search.fetchPage('B', true)
  assert.equal(pending.length, 2)
  const newFirst = search.fetchPage('B')
  pending[1].reject(new DOMException('Aborted', 'AbortError'))
  await oldAppend
  assert.equal(state.loading, true)
  assert.equal(pending[2].offset, 0)
  pending[2].resolve({ items: ['B1'], nextOffset: 10, hasMore: true })
  await newFirst
  assert.deepEqual(state.items, ['B1'])
  assert.equal(state.loading, false)

  const stale = search.fetchPage('C')
  const newest = search.fetchPage('D')
  pending[4].resolve({ items: ['D1'], nextOffset: 1, hasMore: false })
  await newest
  pending[3].resolve({ items: ['C1'], nextOffset: 10, hasMore: true })
  await stale
  assert.deepEqual(state.items, ['D1'])
  assert.equal(state.nextOffset, 1)
  assert.equal(state.hasMore, false)
  assert.equal(state.errorMessage, '')
})

test('foldConversationTurns collapses video-picker clarification + 视频ID into single assistant turn on history and reload', () => {
  const run1 = '11111111-1111-4111-8111-111111111111'
  const run2 = '22222222-2222-4222-8222-222222222222'
  const clarificationText =
    '找到了多条视频，请选一条：\n'
    + '1. 【鲍里斯：红色利刃】第一集（视频10007 · 2026-09-22）\n'
    + '2. 【鲍里斯：红色利刃】第二集（视频10008 · 2026-10-04）\n'
    + '可以回复“第一个”、“第二个”、片名关键词或视频ID。'

  const history = [
    { id: '1', runId: run1, sequence: 1, role: 'user', text: '红警那期最近30天大家都在吐槽啥？', at: '2026-11-10T02:00:00Z' },
    { id: '2', runId: run1, sequence: 2, role: 'assistant', text: clarificationText, at: '2026-11-10T02:00:01Z' },
    { id: '3', runId: run2, sequence: 3, role: 'user', text: '视频10008', at: '2026-11-10T02:00:05Z' },
    { id: '4', runId: run2, sequence: 4, role: 'assistant', text: '第二集观众反馈报告已生成。', at: '2026-11-10T02:00:10Z' },
  ]

  // Case A: pure history replay
  const pureHistory = historicalTurns(history, [])
  const foldedHistory = foldConversationTurns(pureHistory, history, {})
  assert.equal(foldedHistory.length, 1)
  assert.equal(foldedHistory[0].runId, run2)
  assert.equal(foldedHistory[0].message, '红警那期最近30天大家都在吐槽啥？')
  assert.deepEqual(foldedHistory[0].selectedVideo, { videoId: '10008', title: '【鲍里斯：红色利刃】第二集' })
  assert.equal(foldedHistory[0].snapshot.answer.text, '第二集观众反馈报告已生成。')

  // Case B: page reload restoring live run2 while run1 comes from historicalTurns
  const restoredRun2 = {
    runId: run2,
    message: '视频10008 红警那期最近30天大家都在吐槽啥？',
    events: [],
    snapshot: { runId: run2, status: 'SUCCEEDED', answer: { text: '第二集观众反馈报告已生成。' } },
  }
  const combinedReload = [...historicalTurns(history, [restoredRun2]), restoredRun2]
  const foldedReload = foldConversationTurns(combinedReload, history, {})
  assert.equal(foldedReload.length, 1)
  assert.equal(foldedReload[0].runId, run2)
  assert.equal(foldedReload[0].message, '红警那期最近30天大家都在吐槽啥？')
  assert.deepEqual(foldedReload[0].selectedVideo, { videoId: '10008', title: '【鲍里斯：红色利刃】第二集' })
})

test('foldConversationTurns keeps two consecutive video-picker turns in the same session separate (live and reload)', () => {
  const runA1 = '11111111-1111-4111-8111-111111111111'
  const runA2 = '22222222-2222-4222-8222-222222222222'
  const runB1 = '33333333-3333-4333-8333-333333333333'
  const runB2 = '44444444-4444-4444-8444-444444444444'
  const clarificationA =
    '找到了多条视频，请选一条：\n'
    + '1. 【鲍里斯：红色利刃】第一集（视频10007 · 2026-09-22）\n'
    + '2. 【鲍里斯：红色利刃】第二集（视频10008 · 2026-10-04）\n'
    + '可以回复“第一个”、“第二个”、片名关键词或视频ID。'
  const clarificationB = '要为哪个视频生成报告？请先选择视频或提供视频ID。'
  const savedSelections = {
    [runA2]: { videoId: '10008', title: '【鲍里斯：红色利刃】第二集' },
    [runB2]: { videoId: '10013', title: '葱烧豆腐 | 唯一的缺点是特别费白米饭' },
  }

  // Case 1: Live same-session with two already-folded turns
  const liveTurn1 = Object.freeze({
    runId: runA2,
    message: '红警那期最近30天看的人都在弹幕里夸啥吐槽啥',
    foldedClarification: clarificationA,
    selectedVideo: Object.freeze({ videoId: '10008', title: '【鲍里斯：红色利刃】第二集' }),
    mergedRunIds: Object.freeze([runA1]),
    snapshot: Object.freeze({ runId: runA2, status: 'SUCCEEDED', answer: Object.freeze({ text: '已整理第二集观众反馈重点。' }) }),
  })
  const liveTurn2 = Object.freeze({
    runId: runB2,
    message: '出个近7天观众反馈报告',
    foldedClarification: clarificationB,
    selectedVideo: Object.freeze({ videoId: '10013', title: '葱烧豆腐 | 唯一的缺点是特别费白米饭' }),
    mergedRunIds: Object.freeze([runB1]),
    snapshot: Object.freeze({ runId: runB2, status: 'SUCCEEDED', answer: Object.freeze({ text: '葱烧豆腐近7天核心关注调味与火候。' }) }),
  })
  const liveFolded = foldConversationTurns([liveTurn1, liveTurn2], [], savedSelections)
  assert.equal(liveFolded.length, 2)
  assert.equal(liveFolded[0].runId, runA2)
  assert.equal(liveFolded[0].message, '红警那期最近30天看的人都在弹幕里夸啥吐槽啥')
  assert.equal(liveFolded[0].selectedVideo.videoId, '10008')
  assert.equal(liveFolded[1].runId, runB2)
  assert.equal(liveFolded[1].message, '出个近7天观众反馈报告')
  assert.equal(liveFolded[1].selectedVideo.videoId, '10013')

  // Case 2: Reload same-session with 8 messages and restored liveTurn2
  const history = [
    { id: '1', runId: runA1, sequence: 1, role: 'user', text: '红警那期最近30天看的人都在弹幕里夸啥吐槽啥', at: '2026-11-10T02:00:00Z' },
    { id: '2', runId: runA1, sequence: 2, role: 'assistant', text: clarificationA, at: '2026-11-10T02:00:01Z' },
    { id: '3', runId: runA2, sequence: 3, role: 'user', text: '视频10008', at: '2026-11-10T02:00:04Z' },
    { id: '4', runId: runA2, sequence: 4, role: 'assistant', text: '已整理第二集观众反馈重点。', at: '2026-11-10T02:00:06Z' },
    { id: '5', runId: runB1, sequence: 5, role: 'user', text: '出个近7天观众反馈报告', at: '2026-11-10T02:01:00Z' },
    { id: '6', runId: runB1, sequence: 6, role: 'assistant', text: clarificationB, at: '2026-11-10T02:01:01Z' },
    { id: '7', runId: runB2, sequence: 7, role: 'user', text: '视频10013', at: '2026-11-10T02:01:04Z' },
    { id: '8', runId: runB2, sequence: 8, role: 'assistant', text: '葱烧豆腐近7天核心关注调味与火候。', at: '2026-11-10T02:01:06Z' },
  ]
  const restoredB2 = {
    runId: runB2,
    message: '视频10013 出个近7天观众反馈报告',
    mergedRunIds: [],
    selectedVideo: savedSelections[runB2],
    events: [],
    snapshot: { runId: runB2, status: 'SUCCEEDED', answer: { text: '葱烧豆腐近7天核心关注调味与火候。' } },
  }
  const reloadCombined = [...historicalTurns(history, [restoredB2]), restoredB2]
  const reloadFolded = foldConversationTurns(reloadCombined, history, savedSelections)
  assert.equal(reloadFolded.length, 2)
  assert.equal(reloadFolded[0].runId, runA2)
  assert.equal(reloadFolded[0].message, '红警那期最近30天看的人都在弹幕里夸啥吐槽啥')
  assert.equal(reloadFolded[0].selectedVideo.videoId, '10008')
  assert.equal(reloadFolded[1].runId, runB2)
  assert.equal(reloadFolded[1].message, '出个近7天观众反馈报告')
  assert.equal(reloadFolded[1].selectedVideo.videoId, '10013')
})

test('useAgentHistory prefers folded displayTurns title without 视频<id> prefix on reload and two-turn sessions', () => {
  const storage = new Map()
  const useAgentHistory = loadUseAgentHistory(storage)
  const ownerId = ref('1001')
  const history = ref([])
  const turns = ref([])
  const displayTurns = ref([])
  const { readHistory, saveHistory } = useAgentHistory({ ownerId, history, turns, displayTurns })

  const runA1 = '11111111-1111-4111-8111-111111111111'
  const runA2 = '22222222-2222-4222-8222-222222222222'
  const runB1 = '33333333-3333-4333-8333-333333333333'
  const runB2 = '44444444-4444-4444-8444-444444444444'
  const clarificationA =
    '找到了多条视频，请选一条：\n'
    + '1. 【鲍里斯：红色利刃】第一集（视频10007 · 2026-09-22）\n'
    + '2. 【鲍里斯：红色利刃】第二集（视频10008 · 2026-10-04）\n'
    + '可以回复“第一个”、“第二个”、片名关键词或视频ID。'
  const clarificationB = '要为哪个视频生成报告？请先选择视频或提供视频ID。'
  const savedSelections = {
    [runA2]: { videoId: '10008', title: '【鲍里斯：红色利刃】第二集' },
    [runB2]: { videoId: '10013', title: '葱烧豆腐 | 唯一的缺点是特别费白米饭' },
  }

  // Case 1: Reload after single selection with leading /log command entry in displayTurns
  const messages1 = [
    { id: '1', runId: runA1, sequence: 1, role: 'user', text: '红警那期最近30天看的人都在弹幕里夸啥吐槽啥', at: '2026-11-10T02:00:00Z' },
    { id: '2', runId: runA1, sequence: 2, role: 'assistant', text: clarificationA, at: '2026-11-10T02:00:01Z' },
    { id: '3', runId: runA2, sequence: 3, role: 'user', text: '视频10008', at: '2026-11-10T02:00:04Z' },
    { id: '4', runId: runA2, sequence: 4, role: 'assistant', text: '已整理第二集观众反馈重点。', at: '2026-11-10T02:00:06Z' },
  ]
  const restoredA2 = {
    runId: runA2,
    selectedVideo: savedSelections[runA2],
    message: '视频10008 红警那期最近30天看的人都在弹幕里夸啥吐槽啥',
    snapshot: { runId: runA2, sessionId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', createdAt: '2026-11-10T02:00:04Z', status: 'SUCCEEDED', answer: { text: '已整理第二集观众反馈重点。' } },
  }
  turns.value = [restoredA2]
  displayTurns.value = [
    { localId: 'cmd-1', command: 'log', message: '/log', text: 'trace' },
    ...foldConversationTurns([...historicalTurns(messages1, [restoredA2]), restoredA2], messages1, savedSelections),
  ]
  saveHistory(restoredA2)
  assert.equal(history.value.length, 1)
  assert.equal(history.value[0].title, '红警那期最近30天看的人都在弹幕里夸啥吐槽啥')
  assert.equal(history.value[0].title.includes('视频10008'), false)

  // Case 2: Reload after two consecutive selections in the same session keeps first clean user utterance
  const messages2 = [
    ...messages1,
    { id: '5', runId: runB1, sequence: 5, role: 'user', text: '出个近7天观众反馈报告', at: '2026-11-10T02:01:00Z' },
    { id: '6', runId: runB1, sequence: 6, role: 'assistant', text: clarificationB, at: '2026-11-10T02:01:01Z' },
    { id: '7', runId: runB2, sequence: 7, role: 'user', text: '视频10013', at: '2026-11-10T02:01:04Z' },
    { id: '8', runId: runB2, sequence: 8, role: 'assistant', text: '葱烧豆腐近7天核心关注调味与火候。', at: '2026-11-10T02:01:06Z' },
  ]
  const restoredB2 = {
    runId: runB2,
    selectedVideo: savedSelections[runB2],
    message: '视频10013 出个近7天观众反馈报告',
    snapshot: { runId: runB2, sessionId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', createdAt: '2026-11-10T02:01:04Z', status: 'SUCCEEDED', answer: { text: '葱烧豆腐近7天核心关注调味与火候。' } },
  }
  turns.value = [restoredB2]
  displayTurns.value = foldConversationTurns([...historicalTurns(messages2, [restoredB2]), restoredB2], messages2, savedSelections)
  saveHistory(restoredB2)
  assert.equal(history.value.length, 1)
  assert.equal(history.value[0].title, '红警那期最近30天看的人都在弹幕里夸啥吐槽啥')
  assert.equal(history.value[0].title.includes('视频10008'), false)
  assert.equal(history.value[0].title.includes('视频10013'), false)

  // Reload from localStorage keeps clean title
  history.value = []
  readHistory()
  assert.equal(history.value[0].title, '红警那期最近30天看的人都在弹幕里夸啥吐槽啥')
})

test('useAgentHistory backward-compatible fallback strips only matching selectedVideo prefix', () => {
  const storage = new Map()
  const useAgentHistory = loadUseAgentHistory(storage)
  const ownerId = ref('1001')
  const history = ref([])
  const turns = ref([])
  // Legacy call signature without displayTurns
  const { saveHistory } = useAgentHistory({ ownerId, history, turns })

  const runSelected = {
    runId: '22222222-2222-4222-8222-222222222222',
    selectedVideo: { videoId: '10008', title: '【鲍里斯：红色利刃】第二集' },
    message: '视频10008 红警那期最近30天看的人都在弹幕里夸啥吐槽啥',
    snapshot: { runId: '22222222-2222-4222-8222-222222222222', sessionId: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', createdAt: '2026-11-10T02:00:04Z', status: 'SUCCEEDED' },
  }
  turns.value = [runSelected]
  saveHistory(runSelected)
  assert.equal(history.value[0].title, '红警那期最近30天看的人都在弹幕里夸啥吐槽啥')
  assert.equal(history.value[0].title.includes('视频10008'), false)

  // Mismatched videoId in selectedVideo must NOT strip 视频10008
  const runMismatch = {
    runId: '66666666-6666-4666-8666-666666666666',
    selectedVideo: { videoId: '10013', title: '葱烧豆腐' },
    message: '视频10008 和 视频10013 哪个更好看',
    snapshot: { runId: '66666666-6666-4666-8666-666666666666', sessionId: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd', createdAt: '2026-11-10T02:02:00Z', status: 'SUCCEEDED' },
  }
  turns.value = [runMismatch]
  saveHistory(runMismatch)
  assert.equal(history.value[0].title, '视频10008 和 视频10013 哪个更好看')

  // Plain typed query without selectedVideo must preserve 视频10008
  const runTyped = {
    runId: '55555555-5555-4555-8555-555555555555',
    message: '视频10008 昨天有多少条弹幕',
    snapshot: { runId: '55555555-5555-4555-8555-555555555555', sessionId: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc', createdAt: '2026-11-10T02:03:00Z', status: 'SUCCEEDED' },
  }
  turns.value = [runTyped]
  saveHistory(runTyped)
  assert.equal(history.value[0].title, '视频10008 昨天有多少条弹幕')

  const workspaceSource = fs.readFileSync(new URL('../src/views/agent/AgentWorkspace.vue', import.meta.url), 'utf8')
  assert.match(workspaceSource, /useAgentHistory\(\{\s*ownerId,\s*history,\s*turns,\s*displayTurns:\s*conversationTurns\s*\}\)/)
})

test('history uses a string cursor and late results from a closed account are discarded', async () => {
  const state = {}
  const calls = []
  const search = createVideoPickerSearch(state, params => new Promise(resolve => calls.push({ params, resolve })))
  const id = '9111111111111111111'
  const first = search.fetchPage('')
  calls[0].resolve({ items: [{videoId:id}], nextOffset:1, hasMore:true })
  await first
  const older = search.fetchPage('', true)
  assert.equal(myVideosPath(calls[1].params), '/api/agent/videos/mine/history?beforeVideoId=' + id)
  search.cancel()
  const fresh = search.fetchPage('新账号')
  calls[1].resolve({ items:[{videoId:'20'}], hasMore:true })
  await older
  assert.deepEqual(state.items, [])
  assert.equal(state.loading, true)
  calls[2].resolve({ items:[{videoId:'21'}], hasMore:false })
  await fresh
  assert.deepEqual(state.items, [{videoId:'21'}])
  assert.equal(state.loading, false)
})
