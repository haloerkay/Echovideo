import assert from 'node:assert/strict'
import test from 'node:test'
import { JSDOM } from 'jsdom'
import { createAnswerRenderer } from '../src/agent/answer-renderer.mjs'
import { parseReportReceipt, resolveReportReference } from '../src/agent/report-reference.mjs'
import { mergeMessages, historicalTurns } from '../src/agent/session-history.mjs'

const current = '11111111-1111-4111-8111-111111111111'
const runId = '22222222-2222-4222-8222-222222222222'
const sessionId = '33333333-3333-4333-8333-333333333333'
const artifact = 'rp_44444444-4444-4444-8444-444444444444'
const path = `/api/agent/runs/${runId}/reports/${artifact}`

function fixture(video = false) {
  const label = video ? '视频内容报告' : '观众反馈报告'
  const id = 'ev_' + '1'.repeat(32)
  const snapshot = { status: 'SUCCEEDED', runId: current, sessionId, answer: { evidenceIds: [id] } }
  const source = { status: 'SUCCEEDED', runId, sessionId, answer: { evidenceIds: ['e1'] } }
  const owner = { tenantId: 'demo', userId: 'creator', videoIds: [1001], readableVideoIds: [1001] }
  const request = video ? { videoId: 1001, startMs: 2000, endMs: 6000 } :
    { videoId: 1001, sources: ['COMMENT'], start: '2026-12-24T00:00:00', end: '2026-12-25T00:00:00' }
  const data = {
    historical: true, freshness: 'SOURCE_SNAPSHOT_ONLY', request, source_run_id: runId,
    source_evidence_id: 'e1', artifact_id: artifact,
    ...(video ? { url: path, sourceVersion: 'version1' } : { section: 'summary' }),
  }
  const lookup = { kind: 'resource-lookup-v1', operation: 'read_report', videoIds: [1001], data }
  const receipt = { id, runId: current, lookup, owner }
  const list = [{ id: artifact, evidenceId: 'e1', mediaType: 'text/html', name: label }]
  const evidence = { id: 'e1', runId, owner: structuredClone(owner) }
  if (video) evidence.videoContent = { ...request, sourceVersion: data.sourceVersion }
  else evidence.feedback = { request: structuredClone(request), jobId: runId, artifactId: artifact, topics: [{ id: 'T1' }] }
  const replies = new Map([
    [current + '/evidence/' + id, receipt], [runId, source],
    [runId + '/artifacts', list], [runId + '/evidence/e1', evidence],
  ])
  const calls = []
  const resolve = () => resolveReportReference(snapshot, async (run, suffix) => {
    calls.push(run + suffix)
    assert(replies.has(run + suffix))
    return replies.get(run + suffix)
  })
  return { snapshot, source, receipt, lookup, list, evidence, data, calls, resolve, label }
}

test('only authenticated source evidence binds a historical video or comment report', async () => {
  for (const video of [true, false]) {
    const f = fixture(video)
    assert.deepEqual(await f.resolve(), { runId, path, label: f.label })
    assert.equal(f.calls.length, 4)
  }
})

test('a feedback brief opens with its original title when the verified report has no topics', async () => {
  const f = fixture()
  f.evidence.feedback.topics = []
  f.list[0].name = '观众反馈简报'
  assert.deepEqual(await f.resolve(), { runId, path, label: '观众反馈简报' })
})

test('newly delivered briefs also use the title from the matching feedback receipt', async () => {
  const id = 'fb_' + 'a'.repeat(32)
  const snapshot = { status: 'SUCCEEDED', runId, answer: { evidenceIds: [id] } }
  const feedback = { jobId: runId, artifactId: artifact, url: path, topics: [] }
  const read = async (run, suffix) => {
    assert.equal(run, runId)
    assert.equal(suffix, '/evidence/' + id)
    return { id, runId, feedback }
  }
  assert.equal((await resolveReportReference(snapshot, read, path)).label, '观众反馈简报')
  feedback.topics = [{ id: 'T1' }]
  assert.equal((await resolveReportReference(snapshot, read, path)).label, '观众反馈报告')
  feedback.jobId = current
  assert.equal(await resolveReportReference(snapshot, read, path), null)
})

test('lookup, request, grants and original evidence compare exact adjacent 19-digit IDs', async () => {
  const a = '7290568230400000000'
  const b = '7290568230400000001'
  assert.equal(Number(a), Number(b))
  const large = id => parseReportReceipt(`{"videoId":${id},"videoIds":[${id}],"readableVideoIds":[${id}]}`)
  const first = large(a)
  if (typeof first.videoId === 'number') {
    // Engines without JSON.parse context.source cannot recover rounded IDs.
    assert.equal(Number.isSafeInteger(first.videoId), false)
  } else {
    assert.equal(first.videoId, a)
    assert.equal(large(b).videoIds[0], b)
    assert.equal(large(b).readableVideoIds[0], b)
  }
  for (const video of [true, false]) {
    const f = fixture(video)
    const grant = video ? 'readableVideoIds' : 'videoIds'
    f.receipt.owner[grant] = [a]
    f.lookup.videoIds = [a]
    f.data.request.videoId = a
    f.evidence.owner[grant] = [a]
    const original = video ? f.evidence.videoContent : f.evidence.feedback.request
    original.videoId = a
    assert.equal((await f.resolve()).path, path)
    for (const [obj, key] of [
      [f.receipt.owner[grant], 0], [f.lookup.videoIds, 0], [f.data.request, 'videoId'],
      [f.evidence.owner[grant], 0], [original, 'videoId'],
    ]) {
      for (const mismatch of [b, large(b).videoId, Number(a), '9223372036854775808']) {
        obj[key] = mismatch
        assert.equal(await f.resolve(), null)
      }
      obj[key] = first.videoId
      if (typeof first.videoId === 'number') assert.equal(await f.resolve(), null)
      else assert.equal((await f.resolve()).path, path)
      obj[key] = a
    }
  }
})

test('a brief cannot impersonate a full report or video and needs an explicit empty topic list', async () => {
  for (const topics of [undefined, null, 'none', [{ id: 'T1' }]]) {
    const f = fixture()
    f.list[0].name = '观众反馈简报'
    f.evidence.feedback.topics = topics
    assert.equal(await f.resolve(), null)
  }
  const full = fixture()
  full.evidence.feedback.topics = []
  assert.equal(await full.resolve(), null)
  const clip = fixture(true)
  clip.list[0].name = '观众反馈简报'
  assert.equal(await clip.resolve(), null)
})

test('model links and unbound historical text cannot authorize report reads', async () => {
  const f = fixture()
  f.snapshot.answer = { text: '[查看 HTML 报告](' + path + ')' }
  assert.equal(await f.resolve(), null)
  assert.deepEqual(f.calls, [])
  const render = createAnswerRenderer(new JSDOM('').window)
  assert.doesNotMatch(render(f.snapshot.answer.text), /<a /)
})

test('invalid lookup provenance cannot trigger calls to an unrelated source run', async () => {
  for (const change of [
    f => { f.receipt.runId = runId }, f => { f.receipt.id = 'other' },
    f => { f.lookup.kind = 'other' }, f => { f.lookup.operation = 'read_history' },
    f => { f.data.historical = false }, f => { f.data.source_run_id = current },
    f => { f.data.url = 'https://example.org' + path }, f => { f.data.artifact_id += '/json' },
    f => { f.data.source_evidence_id = '../unrelated' }, f => { f.lookup.videoIds = [1002] },
    f => { f.data.section = 'original_text' },
  ]) {
    const f = fixture()
    change(f)
    assert.equal(await f.resolve(), null)
    assert.equal(f.calls.length, 1)
  }
})

test('cross-session, cross-owner, stale and wrong-kind receipts do not open a preview', async () => {
  for (const change of [
    f => { f.source.sessionId = current }, f => { f.source.answer.evidenceIds = ['another'] },
    f => { f.evidence.owner.userId = 'other' }, f => { f.evidence.owner.tenantId = 'other' },
    f => { f.evidence.owner.videoIds = [1002] }, f => { f.list[0].mediaType = 'application/json' },
    f => { f.list[0].name = '视频内容报告' }, f => { f.list[0].evidenceId = 'e2' },
    f => { f.evidence.feedback.request.sources = ['DANMAKU'] },
    f => { f.evidence.feedback.artifactId = 'different' },
  ]) {
    const f = fixture()
    change(f)
    assert.equal(await f.resolve(), null)
  }
  for (const field of ['startMs', 'endMs', 'sourceVersion']) {
    const f = fixture(true)
    f.evidence.videoContent[field] = 5000
    assert.equal(await f.resolve(), null)
  }
})

test('the browser accepts both API role formats and keeps each question with its answer', () => {
  const rows = ['USER', 'ASSISTANT', 'user', 'assistant'].map((role, i) => ({
    id: String(i), sequence: i + 1, runId: i < 2 ? runId : current, role, text: String(i),
  }))
  const turns = historicalTurns(mergeMessages([], rows), [])
  assert.deepEqual(turns.map(t => [t.message, t.snapshot.answer.text]), [['0', '1'], ['2', '3']])
  assert.throws(() => mergeMessages([], [{ ...rows[0], role: 'TOOL' }]))
})
