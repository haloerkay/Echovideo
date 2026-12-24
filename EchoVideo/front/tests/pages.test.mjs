import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, existsSync } from 'node:fs'
import { choices, matchCase } from '../src/pages/replay.mjs'
import { parseTraceFile } from '../src/trace/trace-data.mjs'
import { buildTraceOverview, buildTracePresentation, defaultExpandedStages, layoutPresentation } from '../src/trace/trace-presentation.mjs'

const fixture = name => JSON.parse(readFileSync(new URL('../src/pages/' + name + '.json', import.meta.url)))
const cases = fixture('cases')
const spans = fixture('spans')

test('suggested prompts always have a playable recording, including follow-ups', () => {
  for (const previous of [undefined, ...Object.keys(cases)]) {
    for (const option of choices(previous, cases)) {
      const id = matchCase(option.text, previous, cases)
      assert.equal(cases[id]?.question, option.text)
    }
  }
  assert.equal(matchCase('那前天呢？', undefined, cases), undefined)
  assert.equal(matchCase('那前天呢？', 'M1', cases), 'D1')
  assert.equal(matchCase(cases.M2.question, undefined, cases), 'N1')
  assert.equal(matchCase(cases.M2.question, 'M1', cases), 'M2')
  assert.equal(matchCase('查一下视频1002昨天的弹幕数', 'M1', cases), undefined)
  assert.equal(matchCase('请不要查询弹幕数量', 'M1', cases), undefined)
  assert.equal(matchCase('今天的天气怎么样', undefined, cases), undefined)
})

test('recordings resolve to unique, renderable, public trace data', () => {
  const seen = new Set()
  for (const [key, { traceId, status }] of Object.entries(cases)) {
    assert.match(traceId, /^[0-9a-f]{32}$/)
    assert.ok(!seen.has(traceId))
    seen.add(traceId)
    const rows = spans[key].map(row => ({ ...row, traceId }))
    assert.doesNotMatch(JSON.stringify(rows), /actor\.id|tenant\.id|session\.id|reasoning_content|model\.revision|authorization|sk-[a-z0-9]{16,}|https?:/i)
    const [trace] = parseTraceFile(JSON.stringify(rows))
    assert.equal(trace.status, status)
    const overview = buildTraceOverview(buildTracePresentation(trace.nodes))
    const graph = layoutPresentation(overview, defaultExpandedStages(overview))
    assert.ok(graph.nodes.length > 0)
    assert.equal(trace.totalTokens, rows.find(r => r.name === 'agent.run').attributes['usage.total_tokens'])
    if (key === 'M1') assert.ok(graph.nodes.some(n => n.data.tool === 'query_video_metrics'))
    if (key === 'M2') assert.equal(trace.totalTokens, 0)
  }
})

test('static gallery includes only local media with matching covers', () => {
  for (const { file } of fixture('videos')) {
    assert.match(file, /^videos\/\d+\.mp4$/)
    assert.ok(existsSync(new URL('../../materials/' + file, import.meta.url)))
    assert.ok(existsSync(new URL('../src/pages/covers/' + file.split('/')[1].replace('mp4', 'jpg'), import.meta.url)))
  }
})
