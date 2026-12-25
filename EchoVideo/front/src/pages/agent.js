import cases from './cases.json'
import { matchCase } from './replay.mjs'
import { validRunId } from '../agent/protocol.mjs'

const storageKey = 'Tianmu.pages.replays.v1'
function load() {
  try {
    const list = JSON.parse(localStorage.getItem(storageKey) || '[]')
    return list.filter(r => validRunId(r.runId) && validRunId(r.sessionId) && Object.hasOwn(cases, r.key)
      && ['SUCCEEDED', 'CANCELLED', 'NEEDS_INPUT'].includes(r.status))
  } catch { return [] }
}
const runs = load()
function save() {
  try {
    // Only retain identifiers and case references. Never persist a user's free text.
    const recent = new Set([...new Set(runs.map(r => r.sessionId).reverse())].slice(0, 30))
    const records = runs.filter(r => recent.has(r.sessionId)).slice(-500)
    // A refresh during playback must not leave a permanently running task.
    localStorage.setItem(storageKey, JSON.stringify(records.map(r => r.status === 'RUNNING' ? { ...r, status: 'CANCELLED' } : r)))
  } catch { /* Storage may be disabled. */ }
}
function find(id) {
  const record = runs.find(r => r.runId === id)
  if (!record) throw new Error('回放记录已失效，请新建对话选择一个示例。')
  return record
}
function snapshot({ runId, sessionId, key, createdAt, status }) {
  const item = cases[key]
  return {
    runId, sessionId, createdAt, status, demoCase: key, traceId: item.traceId,
    task: { originalQuery: item.question },
    answer: status === 'SUCCEEDED' ? { text: item.answer } : null,
    clarification: status === 'NEEDS_INPUT' ? item.answer : '',
  }
}
export async function createAgentRun(body, _, signal) {
  signal?.throwIfAborted()
  const previous = runs.filter(r => r.sessionId === body.sessionId && r.status !== 'CANCELLED').at(-1)
  const key = matchCase(body.message, previous?.key, cases)
  if (!key) throw new Error('这里回放的是已录制的对话。请选择上方示例，或输入「长镜头」「弹幕数量」试试。')
  const record = { runId: crypto.randomUUID(), sessionId: body.sessionId || crypto.randomUUID(), key,
    createdAt: new Date().toISOString(), status: 'RUNNING' }
  runs.push(record)
  save()
  return snapshot(record)
}
export async function getAgentRun(id) { return snapshot(find(id)) }
export async function cancelAgentRun(id) {
  const r = find(id)
  if (r.status === 'RUNNING') r.status = 'CANCELLED'
  save()
  return snapshot(r)
}
export async function getSessionMessages(sessionId) {
  return runs.filter(r => r.sessionId === sessionId && r.status !== 'CANCELLED').flatMap((r, index) =>
    [cases[r.key].question, cases[r.key].answer].map((text, i) => ({
      runId: r.runId, id: r.runId + '-' + i, sequence: index * 2 + i + 1, at: r.createdAt,
      role: i ? 'assistant' : 'user', text, traceId: cases[r.key].traceId,
    })))
}
export async function readAgentEvents(id, after, signal, consume, onOpen) {
  const record = find(id)
  const item = cases[record.key]
  const instant = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  onOpen?.()
  if (!instant) await new Promise(resolve => setTimeout(resolve, 350))
  const chars = Array.from(item.answer)
  const step = Math.max(3, Math.ceil(chars.length / 110))
  if (item.status === 'SUCCEEDED' && !instant) {
    for (let i = after * step; i < chars.length; i += step) {
      if (signal.aborted || record.status !== 'RUNNING') return
      consume({ type: 'TEXT_DELTA', payload: { sequence: 1 + i / step, data: { text: chars.slice(i, i + step).join('') } } })
      await new Promise(resolve => setTimeout(resolve, 44))
    }
  }
  if (signal.aborted || record.status !== 'RUNNING') return
  record.status = item.status
  save()
}

export async function getAssistantModels() { return [] }
export async function getAgentReportReference() { return null }
export async function getAssistantCapabilities() { return { videoContext: false, creatorTools: false } }
const unavailable = async () => { throw new Error('体验版仅支持本地回放') }
export {
  unavailable as getMyVideos, unavailable as getAgentReport, unavailable as resumeAgentAnalysis, unavailable as getAgentTrace,
  unavailable as getTracePayload, unavailable as getTraceRecords, unavailable as getAgentModelMetadata,
  unavailable as memoryRequest, unavailable as getCreatorDraft, unavailable as confirmCreatorDraft,
  unavailable as videoNotes, unavailable as videoContentIndex,
}
