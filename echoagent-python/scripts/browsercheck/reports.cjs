// Vue webdemo only. The sole UI action is submitting the fixed prompts.
const assert = require('node:assert/strict');
const { writeFileSync } = require('node:fs');
const { chromium } = require('playwright');

const [port, output] = process.argv.slice(2);
assert(/^\d+$/.test(port) && +port > 0 && +port <= 65535 && output,
  'Usage: node reports.cjs <webdemo port> <new output.json>');
const origin = 'http://127.0.0.1:' + Number(port);
const runs = origin + '/api/agent/runs';
const feedback = '观众反馈报告';
const video = '视频内容报告';
const cases = [
  ['给视频1001生成昨天的观众反馈报告，只看评论', feedback],
  ['给视频1001生成第2秒到第6秒的视频内容报告', video],
  ['查看上次视频内容报告', video],
  ['查看上次仅评论反馈报告', feedback],
  ['给视频1001第2秒到第6秒写一条弹幕草稿'],
];

async function get(page, path) {
  const result = await page.request.get(runs + '/' + path, {
    headers: { Authorization: 'Bearer demo' }, maxRedirects: 0,
  });
  assert.equal(result.status(), 200);
  return result.json();
}

async function submit(page, prompt, session) {
  const posted = page.waitForResponse(r => r.url() === runs && r.request().method() === 'POST');
  const snapshot = page.waitForResponse(r => /^\/api\/agent\/runs\/[\da-f-]+$/.test(new URL(r.url()).pathname));
  await page.locator('.chat-composer textarea').fill(prompt);
  await page.locator('.chat-composer .send-button').click();
  const [created, final] = await Promise.all([posted, snapshot]);
  assert.equal(created.status(), 202);
  const body = created.request().postDataJSON();
  assert.equal(body.message, prompt);
  assert.equal(body.sessionId, session);
  const snap = await final.json();
  assert.equal(snap.runId, (await created.json()).runId);
  assert.equal(snap.status, 'SUCCEEDED');
  if (session) assert.equal(snap.sessionId, session);
  return snap;
}

async function receipt(page, snap, kind, source) {
  const rid = snap.runId;
  assert.equal(snap.answer.evidenceIds.length, 1);
  const eid = snap.answer.evidenceIds[0];
  const fact = await get(page, rid + '/evidence/' + eid);
  const artifacts = await get(page, rid + '/artifacts');
  assert.equal(fact.id, eid);
  assert.equal(fact.runId, rid);
  if (source) {
    assert.deepEqual(artifacts, []);
    assert.equal(fact.lookup.operation, 'read_report');
    const data = fact.lookup.data;
    assert(data.historical && data.freshness === 'SOURCE_SNAPSHOT_ONLY');
    assert.equal(data.source_run_id, source.rid);
    assert.equal(data.source_evidence_id, source.eid);
    assert.equal(data.artifact_id, source.aid);
    assert.deepEqual(data.request, source.request);
    if (kind === video) assert.equal(data.sourceVersion, source.version);
    return source;
  }
  const request = kind === feedback ? fact.feedback.request : { videoId: 1001, startMs: 2000, endMs: 6000 };
  if (kind === feedback) {
    assert.equal(request.videoId, 1001);
    assert.deepEqual(request.sources, ['COMMENT']);
  } else {
    for (const key of Object.keys(request)) assert.equal(fact.videoContent[key], request[key]);
  }
  if (!kind) {
    const draft = await get(page, rid + '/creator-draft');
    assert.equal(draft.runId, rid);
    assert.equal(draft.basis.videoEvidenceId, eid);
    assert.equal(String(draft.videoId), '1001');
    assert(draft.state === 'DRAFT' && draft.kind === 'DANMAKU' && draft.items.length === 1);
    const [item] = draft.items;
    assert(item.playbackMs >= 2000 && item.playbackMs < 6000);
    return item;
  }
  assert.equal(artifacts.length, 1);
  const [artifact] = artifacts;
  assert(artifact.evidenceId === eid && artifact.mediaType === 'text/html' && artifact.name === kind);
  return { rid, eid, aid: artifact.id, request, version: fact.videoContent?.sourceVersion };
}

async function view(page, prompt, rid, kind, result, requests) {
  const turn = page.locator('[data-stream-run="' + rid + '"]');
  await turn.locator('.answer-content').first().waitFor();
  const paired = (await turn.locator('.user-question p').innerText()).includes(prompt);
  if (!kind) {
    const draft = turn.locator('.creator-draft');
    await draft.getByText('尚未发送', { exact: true }).waitFor();
    const time = Number(await draft.locator('.draft-time input').inputValue());
    const text = await draft.locator('.draft-item textarea').inputValue();
    return { paired, preview: await draft.locator('.draft-item').count() === 1 &&
      text === result.text && Math.round(time * 1000) === result.playbackMs };
  }
  const frame = turn.locator('iframe.report-preview');
  const label = turn.locator('.report-toolbar strong');
  const visible = await frame.waitFor({ timeout: 2400 }).then(() => true, () => false);
  const preview = visible && await turn.frameLocator('iframe.report-preview').locator('body')
    .filter({ hasText: kind }).waitFor().then(() => true, () => false);
  const path = runs + '/' + result.rid + '/reports/' + result.aid;
  return {
    paired, preview, requestedOriginal: requests.includes(path),
    toolbar: await label.count() === 1 && await label.innerText() === kind,
    frameTitle: visible && await frame.getAttribute('title') === kind + '预览',
    controls: await turn.locator('.report-actions button:visible').count() === 2,
  };
}

async function exercise(browser) {
  const report = { mode: 'webdemo', chromium: browser.version(), turns: [] };
  let blocked = 0;
  const page = await browser.newPage({ locale: 'zh-CN', timezoneId: 'Asia/Shanghai' });
  page.setDefaultTimeout(10000);
  await page.route('**/*', route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    if (request.method() !== 'GET' && !(request.method() === 'POST' &&
        ['/api/agent/runs', '/api/user/online'].includes(url.pathname))) {
      blocked++;
      return route.abort();
    }
    return route.continue();
  });
  const health = await page.request.get(origin + '/health', { maxRedirects: 0 });
  assert.deepEqual(await health.json(), { status: 'ok', mode: 'demo', model: false });
  const requests = [];
  page.on('response', r => {
    if (r.url().includes('/reports/') && r.status() === 200) requests.push(r.url());
  });
  await page.goto(origin + '/agent');
  const sources = new Map();
  let session;
  for (const [prompt, kind] of cases) {
    if (!kind) {
      await page.locator('button.new-analysis').click();
      session = undefined;
    }
    requests.length = 0;
    const snap = await submit(page, prompt, session);
    session = snap.sessionId;
    const source = sources.get(kind);
    const result = await receipt(page, snap, kind, source);
    if (kind && !source) sources.set(kind, result);
    const live = await view(page, prompt, snap.runId, kind, result, requests);
    requests.length = 0;
    await page.reload();
    const refreshed = await view(page, prompt, snap.runId, kind, result, requests);
    const passed = [...Object.values(live), ...Object.values(refreshed)].every(Boolean);
    report.turns.push({
      prompt, action: !kind ? 'draft' : source ? 'read' : 'create', kind: kind || 'DANMAKU',
      sourceVerified: true, playbackMs: result.playbackMs, live, refreshed, passed,
    });
  }
  assert.equal(blocked, 0);
  report.blockedWrites = blocked;
  report.passed = report.turns.filter(t => t.passed).length;
  report.total = report.turns.length;
  return report;
}

async function main() {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.PW_CHROMIUM });
  try {
    const report = await exercise(browser);
    writeFileSync(output, JSON.stringify(report, null, 2) + '\n', { flag: 'wx' });
    console.log('Vue reports and drafts: %d/%d', report.passed, report.total);
    if (report.passed !== report.total) process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

main().catch(err => { console.error(err.message); process.exitCode = 2; });
