// Only loopback webdemo or the isolated sessioncheck fixture. Never use a website profile.
const assert = require('node:assert/strict');
const { writeFileSync } = require('node:fs');
const { createInterface } = require('node:readline');
const { chromium } = require('playwright');

const [port, output] = process.argv.slice(2);
const business = port === '--business';
let origin, runs, fixture, stage = 'configuration';

async function configure() {
  if (business) {
    const input = createInterface({ input: process.stdin });
    for await (const line of input) {
      fixture = JSON.parse(line);
      break;
    }
    origin = fixture.origin;
    assert(typeof fixture.password === 'string' && fixture.password && fixture.days.length === 3);
  } else {
    assert(/^\d+$/.test(port) && output, 'Usage: node metrics.cjs <loopback webdemo port> <new output.json>');
    origin = 'http://127.0.0.1:' + Number(port);
  }
  assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin) && new URL(origin).origin === origin && Number(new URL(origin).port) > 0);
  runs = origin + '/api/agent/runs';
}

async function login(page) {
  stage = 'local fixture login';
  await page.goto(origin + '/health');
  assert.equal(page.url(), origin + '/health');
  const ok = await page.evaluate(async password => {
    const resp = await fetch('/api/user/loginPassword', {
      method: 'POST', redirect: 'error', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ account: 'user43@example.org', password }),
    });
    const { data } = await resp.json();
    if (!resp.ok || String(data?.userId) !== '43' || !data.token) return false;
    localStorage.setItem('TIANMU_USER', JSON.stringify(data));
    return true;
  }, fixture.password);
  assert(ok);
}
const scenarios = [
  ['A1', null, [
    ['查视频1001昨天的弹幕数', 1001, [1]],
    ['那前天呢', 1001, [2]],
    ['再往前一天', 1001, [3]],
  ]],
  ['A2', null, [
    ['对比视频1001昨天和前天的弹幕数', 1001, [1, 2]],
    ['换成视频1002', 1002, [1, 2]],
    ['换成视频2001', 'FORBIDDEN'],
  ]],
  ['A3-page', '1001', [['查视频1002昨天的弹幕数', 'NEEDS_INPUT']]],
  ['A3-days', null, [
    ['分别查视频1001昨天的弹幕数', 'NEEDS_INPUT'],
    ['昨天和前天', 1001, [1, 2]],
  ]],
];

function day(created, back = 0) {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' })
    .format(Date.parse(created) - back * 86400000);
}

async function readEvidence(page, snap) {
  const facts = [];
  for (const id of snap.answer?.evidenceIds || []) {
    const fact = await page.evaluate(async url => {
      const { token } = JSON.parse(localStorage.getItem('TIANMU_USER'));
      const resp = await fetch(url, { headers: { Authorization: 'Bearer ' + token }, redirect: 'error' });
      if (!resp.ok) throw Error('Evidence unavailable');
      return resp.json();
    }, runs + '/' + snap.runId + '/evidence/' + encodeURIComponent(id));
    assert(fact.id === id && fact.runId === snap.runId);
    const { videoId, date, value, metric, source, timezone, complete, demo } = fact.data;
    assert(demo === !business && complete);
    assert.equal(source, business ? 'mysql:bullet:retained-persisted-v1' : 'synthetic-fixture');
    assert(metric === 'bullet_count' && timezone === 'Asia/Shanghai');
    facts.push({ videoId, date, value });
  }
  return facts;
}

async function observe(page, previous, prompt, video) {
  stage = 'Vue submit';
  const posted = page.waitForResponse(r => r.url() === runs && r.request().method() === 'POST');
  const events = page.waitForResponse(r => /^\/api\/agent\/runs\/[\da-f-]+\/events$/.test(new URL(r.url()).pathname));
  const snapshot = page.waitForResponse(r => /^\/api\/agent\/runs\/[\da-f-]+$/.test(new URL(r.url()).pathname));
  await page.locator('textarea').fill(prompt);
  await page.locator('button.send-button').click();
  const [created, stream, final] = await Promise.all([posted, events, snapshot]);
  assert.equal(created.status(), 202);
  const body = created.request().postDataJSON();
  const admission = await created.json();
  const snap = await final.json();
  assert.equal(body.message, prompt);
  assert.equal(body.context?.videoId ?? null, video);
  assert.equal(body.sessionId, previous?.sessionId);
  assert.equal(body.replyToRunId, previous?.status === 'NEEDS_INPUT' ? previous.runId : undefined);
  assert.equal(snap.runId, admission.runId);
  assert.equal(snap.sessionId, admission.sessionId);
  assert.equal(snap.turnSeq, (previous?.turnSeq ?? 0) + 1);
  if (previous) {
    assert.equal(snap.sessionId, previous.sessionId);
    assert.equal(day(snap.createdAt), day(previous.createdAt), 'Rerun after Shanghai midnight');
  }
  assert.equal(final.url(), runs + '/' + snap.runId);
  assert.equal(stream.url(), final.url() + '/events');
  assert.equal(stream.status(), 200);
  stage = 'event stream';
  const raw = await page.evaluate(url => window.streamCopies.get(url), stream.url());
  const rows = raw.split('\n').filter(line => line.startsWith('data:'))
    .map(line => JSON.parse(line.slice(5)));
  assert(rows.every((row, i) => row.sequence === i + 1));
  assert.equal(rows.filter(row => row.type === 'DONE').length, 1);
  assert.equal(rows.at(-1).type, 'DONE');
  const selector = '[data-stream-run="' + snap.runId + '"]';
  const display = snap.answer?.text ?? snap.clarification;
  const visible = display || '你没有权限';
  stage = 'rendered answer';
  await page.locator(selector).filter({ hasText: visible }).waitFor();
  stage = 'metric receipt';
  const facts = await readEvidence(page, snap);
  const observed = {
    turn: snap.turnSeq, prompt, replyToPrevious: !!body.replyToRunId, status: snap.status,
    error: snap.errorCode, sse: rows.map(row => row.type), display: display || '你没有权限', facts,
  };
  return { snap, observed, selector, visible };
}

async function exercise(browser, [id, video, questions]) {
  const page = await browser.newPage({ locale: 'zh-CN', timezoneId: 'Asia/Shanghai' });
  page.setDefaultTimeout(10000);
  const blocked = [];
  await page.route('**/*', route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (req.method() !== 'GET' && !(req.method() === 'POST' &&
        ['/api/agent/runs', '/api/user/online', '/api/user/loginPassword'].includes(url.pathname))) {
      blocked.push(req.method());
      return route.abort();
    }
    return route.continue();
  });
  stage = 'health';
  const health = await page.request.get(origin + '/health', { maxRedirects: 0 });
  assert.deepEqual(await health.json(), { status: 'ok', mode: business ? 'business' : 'demo', model: false });
  if (business) await login(page);
  // Chromium can discard SSE bodies before Playwright reads them. Copy the actual Vue fetch response.
  await page.addInitScript(() => {
    const original = window.fetch;
    window.streamCopies = new Map();
    window.fetch = async (...args) => {
      const response = await original(...args);
      if (response.url.endsWith('/events')) window.streamCopies.set(response.url, response.clone().text());
      return response;
    };
  });
  stage = 'Vue load';
  await page.goto(origin + '/agent' + (video ? '?videoId=' + video : ''));
  await page.locator('textarea').waitFor();
  assert.equal(await page.title(), business ? 'EchoVideo' : '本地演示 · EchoVideo');
  const turns = [];
  let last;
  for (const [prompt, target, offsets] of questions) {
    last = await observe(page, last?.snap, prompt, video);
    const { snap, observed } = last;
    const expected = offsets ? offsets.map(n => day(snap.createdAt, n)).sort() : [];
    const { facts, display, sse } = observed;
    const outcome = offsets ? snap.status === 'SUCCEEDED' && display.includes('视频 ' + target + ' ') &&
      facts.length === expected.length && expected.every(date => {
        const value = business ? fixture.counts[target][fixture.days.indexOf(date)] : 128;
        return Number.isSafeInteger(value) && new RegExp(date + ' (?:留存弹幕|为|的弹幕数为) ' + value + ' 条').test(display) &&
          facts.some(f => f.date === date && f.videoId === target && f.value === value);
      }) :
      (target === 'FORBIDDEN' ? snap.status === 'FAILED' && snap.errorCode === target :
        snap.status === 'NEEDS_INPUT' && !!snap.clarification) &&
        !snap.answer && !facts.length && !sse.some(t => ['TEXT_DELTA', 'ANSWER', 'ARTIFACT_READY'].includes(t));
    if (business) delete observed.display;
    turns.push({ ...observed, expectedTarget: target, expectedDates: expected, passed: outcome });
  }
  stage = 'reload last turn';
  await page.reload();
  await page.locator(last.selector).filter({ hasText: last.visible }).waitFor();
  assert.equal(blocked.length, 0);
  await page.close();
  return { id, pageVideo: video, reloadLast: true, turns };
}

async function main() {
  await configure();
  stage = 'Chromium start';
  const browser = await chromium.launch({ headless: true, executablePath: process.env.PW_CHROMIUM });
  try {
    const report = { mode: business ? 'business' : 'webdemo', chromium: browser.version(), scenarios: [] };
    for (const scenario of scenarios) report.scenarios.push(await exercise(browser, scenario));
    const turns = report.scenarios.flatMap(s => s.turns);
    report.passed = turns.filter(t => t.passed).length;
    report.total = turns.length;
    if (business) {
      process.stdout.write(JSON.stringify(report) + '\n');
    } else {
      writeFileSync(output, JSON.stringify(report, null, 2) + '\n', { flag: 'wx' });
      console.log('Vue demo turns: %d/%d', report.passed, report.total);
    }
    if (report.passed !== report.total) process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

main().catch(err => {
  console.error(business ? 'Fixture check failed at ' + stage : err.message);
  process.exitCode = 2;
});
