// Driven by sessioncheck's disposable website only. Never log the fixture,
// browser requests, raw errors, answers, run IDs or authentication state.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { chromium } = require('playwright');

const feedback = '观众反馈报告';
const empty = '观众反馈简报';
const video = '视频内容报告';
const runs = '/api/agent/runs';
const loginPath = '/api/user/loginPassword';
const writes = new Set([runs, loginPath, '/api/user/online']);
const cases = [];
const privatePaths = new Set();
const dailyQuestions = [
  ['A1-first', '查视频1001昨天的弹幕数', 1001, [0]],
  ['A1-follow', '那前天呢', 1001, [1]],
  ['A1-back', '再往前一天', 1001, [2]],
];
let fixture, origin, parseReceipt, stage = 'configuration', blockedWrites = 0;
let selectedModelId;

async function login(browser, account) {
  stage = 'homepage';
  const context = await browser.newContext({
    locale: 'zh-CN', timezoneId: 'Asia/Shanghai', serviceWorkers: 'block',
  });
  context.setDefaultTimeout(15000);
  await context.route('**/*', route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    if (request.method() === 'GET' || (request.method() === 'POST' && writes.has(url.pathname))) {
      return route.continue();
    }
    blockedWrites++;
    return route.abort();
  });
  // Chromium can evict the response body of a completed SSE request.
  await context.addInitScript(retainSegments => {
    const original = window.fetch;
    window.streamCopies = new Map();
    window.fetch = async (...args) => {
      const response = await original(...args);
      if (response.url.endsWith('/events')) {
        const body = response.clone().text();
        // The API can rotate long-running streams at 60s. Vue resumes with
        // Last-Event-ID, so check the original sequence across all segments.
        const previous = retainSegments && window.streamCopies.get(response.url);
        window.streamCopies.set(response.url, previous
          ? Promise.all([previous, body]).then(parts => parts.join('\n')) : body);
      }
      return response;
    };
  }, !!fixture.modelName);
  const page = await context.newPage();
  const [category, videos] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/category'),
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/video/list'),
    page.goto(origin + '/'),
  ]);
  assert(category.ok() && videos.ok());
  assert.equal(await page.title(), 'EchoVideo');
  await page.locator('button.default-login').click();
  stage = 'password form';
  const form = page.locator('.login-box');
  await form.getByPlaceholder('邮箱或已有手机号').fill(account);
  await form.locator('input[type=password]').fill(fixture.password);
  const [response, online] = await Promise.all([
    page.waitForResponse(r => r.url() === origin + loginPath && r.request().method() === 'POST'),
    page.waitForResponse(r => r.url() === origin + '/api/user/online' && r.request().method() === 'POST'),
    form.locator('.submit').click(),
  ]);
  assert(response.ok() && online.ok());
  await form.waitFor({ state: 'hidden' });
  assert(await page.evaluate(() => !!JSON.parse(localStorage.getItem('TIANMU_USER'))?.token));
  stage = 'open assistant';
  await page.locator('button.assistant-launcher').click();
  await page.getByRole('button', { name: '展开个人助手' }).click();
  await page.waitForURL(origin + '/agent');
  await page.locator('.chat-composer textarea').waitFor();
  return page;
}

async function read(page, path, expected = 200) {
  const [status, raw] = await page.evaluate(async path => {
    const { token } = JSON.parse(localStorage.getItem('TIANMU_USER'));
    const res = await fetch(path, { headers: { Authorization: 'Bearer ' + token }, redirect: 'error' });
    return [res.status, res.ok ? await res.text() : null];
  }, path);
  assert.equal(status, expected);
  if (status === 200) return parseReceipt(raw);
}

async function submit(page, prompt, previous, pageVideo) {
  stage = 'submit';
  await page.locator('.chat-composer textarea').fill(prompt);
  // Reload may finish monitoring the previous run during the next submission.
  // Match both observers to this exact admission instead of taking the first GET.
  const post = page.waitForResponse(r => r.url() === origin + runs && r.request().method() === 'POST');
  const runUrl = post.then(async response => origin + runs + '/' + (await response.json()).runId);
  const [posted, , events, snapshot] = await Promise.all([
    post, runUrl,
    page.waitForResponse(async r => r.url().endsWith('/events') && r.url() === (await runUrl) + '/events'),
    page.waitForResponse(async r => /^\/api\/agent\/runs\/[\da-f-]+$/.test(new URL(r.url()).pathname) &&
      r.url() === await runUrl &&
      ['SUCCEEDED', 'FAILED', 'NEEDS_INPUT', 'CANCELLED'].includes((await r.json()).status),
    { timeout: fixture.modelName ? 300000 : 90000 }),
    page.locator('.chat-composer .send-button').click(),
  ]);
  stage = 'admission';
  assert.equal(posted.status(), 202);
  const body = posted.request().postDataJSON();
  const admission = await posted.json();
  const snap = parseReceipt(await snapshot.text());
  stage = 'prompt and context';
  assert.equal(body.message, prompt);
  assert.equal(body.context?.videoId, pageVideo);
  stage = body.sessionId ? 'requested session differs' : 'requested session absent';
  assert.equal(body.sessionId, previous?.sessionId);
  stage = 'clarification';
  assert.equal(body.replyToRunId, previous?.status === 'NEEDS_INPUT' ? previous.runId : undefined);
  stage = 'admitted session';
  assert.equal(snap.sessionId, admission.sessionId);
  stage = 'admitted run';
  assert.equal(snap.runId, admission.runId);
  stage = 'previous session';
  if (previous) assert.equal(snap.sessionId, previous.sessionId);
  stage = 'turn number';
  assert.equal(snap.turnSeq, (previous?.turnSeq ?? 0) + 1);
  stage = 'stream';
  assert.equal(snapshot.url(), origin + runs + '/' + snap.runId);
  assert.equal(events.url(), snapshot.url() + '/events');
  assert.equal(events.status(), 200);
  const stream = await page.evaluate(url => window.streamCopies.get(url), events.url());
  const rows = stream.split('\n').filter(s => s.startsWith('data:')).map(s => JSON.parse(s.slice(5)));
  assert(rows.every((row, i) => row.sequence === i + 1));
  assert.equal(rows.filter(row => row.type === 'DONE').length, 1);
  assert.equal(rows.at(-1).type, 'DONE');
  if (fixture.modelName) {
    stage = 'model stream';
    const selected = rows.filter(row => row.type === 'MODEL_SELECTED');
    assert.equal(selected.length, 1);
    assert(body.modelId && selected[0].data.id === body.modelId);
    selectedModelId ??= body.modelId;
    assert.equal(body.modelId, selectedModelId);
    assert.equal(selected[0].data.model, fixture.modelName);
    assert.equal(rows.at(-1).data.run_id, snap.runId);
    assert.equal(rows.at(-1).data.status, snap.status);
    const terminal = { SUCCEEDED: 'ANSWER', NEEDS_INPUT: 'CLARIFICATION', FAILED: 'ERROR', CANCELLED: 'ABORT' };
    assert.equal(rows.at(-2).type, terminal[snap.status]);
    if (snap.status === 'FAILED') assert.equal(rows.at(-2).data.code, snap.errorCode);
    if (snap.status === 'SUCCEEDED') assert.deepEqual(rows.at(-2).data, snap.answer);
  }
  if (snap.status !== 'SUCCEEDED') {
    assert(!snap.answer && !rows.some(r => ['TEXT_DELTA', 'ANSWER', 'ARTIFACT_READY'].includes(r.type)));
  }
  return snap;
}

async function evidence(page, snap) {
  stage = 'evidence';
  const facts = [];
  for (const id of snap.answer?.evidenceIds ?? []) {
    const fact = await read(page, runs + '/' + snap.runId + '/evidence/' + encodeURIComponent(id));
    assert.equal(fact.id, id);
    assert.equal(fact.runId, snap.runId);
    facts.push(fact);
  }
  return facts;
}

function metric(snap, facts, target, offsets) {
  stage = 'metric';
  if (!offsets) {
    if (target === 'FORBIDDEN') {
      assert(snap.status === 'FAILED' && snap.errorCode === target);
      return { display: '你没有权限' };
    }
    assert(snap.status === 'NEEDS_INPUT' && snap.clarification);
    return { display: snap.clarification };
  }
  assert.equal(snap.status, 'SUCCEEDED');
  assert.equal(facts.length, offsets.length);
  const display = snap.answer.text;
  assert(display.includes('视频 ' + target + ' '));
  const values = offsets.map(i => {
    const date = fixture.days[i];
    const value = fixture.counts[target][i];
    assert(Number.isSafeInteger(value));
    assert(new RegExp(date + ' (?:留存弹幕|为|的弹幕数为) ' + value + ' 条').test(display));
    const { data } = facts.find(f => f.data.date === date);
    assert(data.videoId === target && data.value === value && data.metric === 'bullet_count');
    assert(data.demo === false && data.complete && data.timezone === 'Asia/Shanghai');
    assert.equal(data.source, 'mysql:bullet:retained-persisted-v1');
    return { date, value };
  });
  return { display, values };
}

async function report(page, snap, fact, title, original) {
  const base = runs + '/' + snap.runId;
  const artifacts = await read(page, base + '/artifacts');
  const videoId = title === empty ? fixture.emptyVideoId : fixture.videoId;
  if (original) {
    stage = 'source receipt';
    assert.deepEqual(artifacts, []);
    assert.equal(fact.lookup.operation, 'read_report');
    assert.deepEqual(fact.lookup.videoIds, [videoId]);
    const data = fact.lookup.data;
    assert(data.historical && data.freshness === 'SOURCE_SNAPSHOT_ONLY');
    assert.equal(data.source_run_id, original.runId);
    assert.equal(data.source_evidence_id, original.evidenceId);
    assert.equal(data.artifact_id, original.artifactId);
    assert.deepEqual(data.request, original.request);
    if (title === video) assert.equal(data.sourceVersion, original.version);
    return original;
  }
  stage = 'report receipt';
  assert.equal(artifacts.length, 1);
  const [artifact] = artifacts;
  assert(artifact.evidenceId === fact.id && artifact.mediaType === 'text/html' && artifact.name === title);
  const request = title === video ? { videoId, startMs: 2000, endMs: 6000 } : fact.feedback.request;
  if (title === video) {
    for (const key of Object.keys(request)) assert.equal(fact.videoContent[key], request[key]);
  } else {
    assert.equal(request.videoId, videoId);
    assert.deepEqual(request.sources, ['COMMENT']);
    // The feedback bridge exchanges Shanghai wall-clock strings without offsets.
    assert.equal(request.start, fixture.days[0] + 'T00:00:00');
    assert.equal(Date.parse(request.end + '+08:00') - Date.parse(request.start + '+08:00'), 86400000);
    assert.equal(fact.feedback.demo, false);
    assert.equal(fact.feedback.counts.comments, title === empty ? 0 : 3);
    assert.equal(fact.feedback.counts.danmaku, 0);
    assert.equal(fact.feedback.topics.length === 0, title === empty);
  }
  const path = base + '/reports/' + artifact.id;
  for (const resource of [base, base + '/artifacts', base + '/evidence/' + fact.id, path]) privatePaths.add(resource);
  return { title, path, runId: snap.runId, evidenceId: fact.id, artifactId: artifact.id,
    request, version: fact.videoContent?.sourceVersion };
}

async function draft(page, snap, fact) {
  stage = 'draft receipt';
  assert.equal(fact.videoContent.videoId, fixture.videoId);
  assert.equal(fact.videoContent.startMs, 2000);
  assert.equal(fact.videoContent.endMs, 6000);
  const path = runs + '/' + snap.runId + '/creator-draft';
  const doc = await read(page, path);
  privatePaths.add(path);
  assert.equal(doc.videoId, fixture.videoId);
  assert.equal(doc.runId, snap.runId);
  assert.equal(doc.basis.videoEvidenceId, fact.id);
  assert(doc.state === 'DRAFT' && doc.kind === 'DANMAKU' && doc.items.length === 1);
  const [item] = doc.items;
  assert(item.text && Number.isSafeInteger(item.playbackMs) && item.playbackMs >= 2000 && item.playbackMs < 6000);
  return { item };
}

async function checkView(page, snap, prompt, result, requests) {
  const turn = page.locator('[data-stream-run="' + snap.runId + '"]');
  await turn.locator('.user-question p').filter({ hasText: prompt }).waitFor();
  if (result.display) return turn.filter({ hasText: result.display }).waitFor();
  if (result.item) {
    const ui = turn.locator('.creator-draft');
    await ui.getByText('尚未发送', { exact: true }).waitFor();
    assert.equal(await ui.locator('.draft-item').count(), 1);
    assert.equal(await ui.locator('.draft-item textarea').inputValue(), result.item.text);
    assert.equal(Math.round(Number(await ui.locator('.draft-time input').inputValue()) * 1000), result.item.playbackMs);
    return;
  }
  await turn.frameLocator('iframe.report-preview').locator('body').filter({ hasText: result.title }).waitFor();
  assert.equal(await turn.locator('iframe.report-preview').getAttribute('title'), result.title + '预览');
  assert.equal(await turn.locator('.report-toolbar strong').innerText(), result.title);
  assert.equal(await turn.locator('.report-actions button:visible').count(), 2);
  assert(requests.includes(origin + result.path));
}

async function session(page, questions, pageVideo) {
  if (pageVideo !== undefined) await page.goto(origin + '/agent?videoId=' + pageVideo);
  const requests = [];
  const track = r => { if (r.status() === 200 && r.url().includes('/reports/')) requests.push(r.url()); };
  page.on('response', track);
  const originals = new Map();
  let previous;
  for (const [id, prompt, target, offsets] of questions) {
    const row = { id, passed: false };
    cases.push(row);
    requests.length = 0;
    const snap = await submit(page, prompt, previous, pageVideo);
    row.replyToPrevious = previous?.status === 'NEEDS_INPUT';
    previous = snap;
    row.turn = snap.turnSeq;
    row.status = snap.status;
    const facts = await evidence(page, snap);
    let result;
    if (id.startsWith('A4') || id === 'A5') {
      stage = 'report or draft outcome';
      assert.equal(snap.status, 'SUCCEEDED');
      assert.equal(facts.length, 1);
      if (id === 'A5') {
        result = await draft(page, snap, facts[0]);
        row.state = 'DRAFT';
        row.playbackMs = result.item.playbackMs;
      } else {
        row.title = target;
        row.historical = originals.has(target);
        result = await report(page, snap, facts[0], target, originals.get(target));
        originals.set(target, result);
        if (target !== video) row.comments = target === empty ? 0 : 3;
      }
      row.exactVideoId = true;
      if (!target || target === video) row.intervalMs = [2000, 6000];
    } else {
      result = metric(snap, facts, target, offsets);
      if (target === 'FORBIDDEN') row.error = target;
      row.values = result.values;
    }
    stage = 'live view';
    await checkView(page, snap, prompt, result, requests);
    stage = 'refresh';
    requests.length = 0;
    await page.reload();
    await checkView(page, snap, prompt, result, requests);
    row.refreshed = true;
    row.passed = true;
  }
  page.off('response', track);
}

// One POST per turn. A terminal model failure is a measured miss; a broken
// request, receipt, stream or browser assertion remains a harness error.
async function modelTurn(page, [id, prompt, target, offsets], previous) {
  const row = { id, passed: false };
  cases.push(row);
  // Reload restores the conversation, but the UI resets the model picker.
  stage = 'model picker';
  await page.locator('.chat-composer .model-select').click();
  const options = page.locator('.model-options [role=option]');
  await options.first().waitFor();
  const names = await options.locator('small').allTextContents();
  const index = names.indexOf(fixture.modelName);
  assert(index > 0 && index === names.lastIndexOf(fixture.modelName));
  await options.nth(index).click();

  const snap = await submit(page, prompt, previous);
  stage = 'model outcome';
  const { status, errorCode, totalModelCalls } = snap;
  assert(Number.isSafeInteger(totalModelCalls) && totalModelCalls >= 0);
  assert(errorCode == null || (typeof errorCode === 'string' && /^[A-Z][A-Z0-9_]{0,95}$/.test(errorCode)));
  const artifacts = await read(page, runs + '/' + snap.runId + '/artifacts');
  assert.deepEqual(artifacts, []);
  const facts = await evidence(page, snap);
  Object.assign(row, { turn: snap.turnSeq, status, error: errorCode ?? null, totalModelCalls,
    evidenceCount: facts.length, artifactCount: artifacts.length });
  let result;
  if (status === 'SUCCEEDED') {
    assert(!errorCode && (previous || totalModelCalls > 0));
    result = metric(snap, facts, target, offsets);
    row.values = result.values;
  } else {
    assert(!facts.length && !snap.answer);
    if (status === 'NEEDS_INPUT') assert(snap.clarification);
  }
  for (const refresh of [false, true]) {
    stage = refresh ? 'model refresh' : 'model live view';
    if (refresh) await page.reload();
    if (result) {
      await checkView(page, snap, prompt, result);
    } else {
      const turn = page.locator('[data-stream-run="' + snap.runId + '"]');
      await turn.locator('.user-question p').filter({ hasText: prompt }).waitFor();
      await turn.locator('.status-badge.' + status.toLowerCase()).waitFor();
      const selector = { FAILED: '.failure-message', NEEDS_INPUT: '.clarification', CANCELLED: '.assistant-result p.muted' };
      await turn.locator(selector[status]).filter({ hasText: snap.clarification || /\S/ }).waitFor();
      assert.equal(await turn.locator('.report-preview,.creator-draft').count(), 0);
    }
  }
  row.refreshed = true;
  row.passed = status === 'SUCCEEDED' && (!previous || totalModelCalls === 0);
  return snap;
}

async function modelCase(page) {
  let submissions = 0;
  page.on('request', request => {
    if (request.method() === 'POST' && request.url() === origin + runs) submissions++;
  });
  const questions = fixture.modelFollowups === true ? dailyQuestions : dailyQuestions.slice(0, 1);
  let previous;
  for (const question of questions) {
    if (previous && previous.status !== 'SUCCEEDED') {
      // Keep the denominator fixed. A clarification would change the next
      // prompt's meaning, so do not retry or issue a substitute question.
      cases.push({ id: question[0], turn: cases.length + 1, status: 'SKIPPED', error: 'PREVIOUS_TURN_FAILED',
        totalModelCalls: 0, artifactCount: 0, evidenceCount: 0, refreshed: false, passed: false });
      continue;
    }
    previous = await modelTurn(page, question, previous);
    assert.equal(submissions, previous.turnSeq);
  }
  assert.equal(blockedWrites, 0);
}

async function exercise(browser) {
  stage = 'business health';
  const health = await browser.newContext();
  const response = await health.request.get(origin + '/health', { maxRedirects: 0 });
  assert.deepEqual(await response.json(), { status: 'ok', mode: 'business', model: !!fixture.modelName });
  await health.close();
  const { videoId, emptyVideoId } = fixture;
  const page = await login(browser, fixture.account);
  if (fixture.modelName) return modelCase(page);
  const comments = id => '给视频' + id + '生成昨天的观众反馈报告，只看评论';
  await session(page, [
    ...dailyQuestions,
    ['A4-comments', comments(videoId), feedback],
    ['A4-video', '给视频' + videoId + '生成第2秒到第6秒的视频内容报告', video],
    ['A4-read-video', '查看上次视频内容报告', video],
    ['A4-read-comments', '查看上次仅评论反馈报告', feedback],
    ['A5', '给视频' + videoId + '第2秒到第6秒写一条弹幕草稿'],
  ]);
  await page.locator('button.new-analysis').click();
  await session(page, [
    ['A4-empty', comments(emptyVideoId), empty],
    ['A4-read-empty', '查看上次仅评论反馈报告', empty],
  ]);
  await page.locator('button.new-analysis').click();
  await session(page, [
    ['A2-first', '对比视频1001昨天和前天的弹幕数', 1001, [0, 1]],
    ['A2-change', '换成视频1002', 1002, [0, 1]],
    ['A2-denied', '换成视频2001', 'FORBIDDEN'],
  ]);
  await page.locator('button.new-analysis').click();
  await session(page, [
    ['A3-days', '分别查视频1001昨天的弹幕数', 'NEEDS_INPUT'],
    ['A3-reply', '昨天和前天', 1001, [0, 1]],
  ]);
  await page.locator('button.new-analysis').click();
  await session(page, [['A3-page', '查视频1002昨天的弹幕数', 'NEEDS_INPUT']], '1001');
  await page.context().close();
  const other = await login(browser, fixture.otherAccount);
  stage = 'account isolation';
  assert.equal(privatePaths.size, 13);
  for (const path of privatePaths) await read(other, path, 404);
  assert.equal(blockedWrites, 0);
  cases.push({ id: 'account-isolation', denied: privatePaths.size, passed: true });
}

async function main() {
  fixture = JSON.parse(readFileSync(0, 'utf8'));
  origin = fixture.origin;
  assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin) && new URL(origin).origin === origin && Number(new URL(origin).port) > 0);
  assert(fixture.password && fixture.account === 'user43@example.org');
  assert(fixture.days.length === 3 && fixture.days.every(s => /^\d{4}-\d\d-\d\d$/.test(s)));
  if (fixture.modelFollowups !== undefined) assert.equal(typeof fixture.modelFollowups, 'boolean');
  if (fixture.modelFollowups) {
    assert(fixture.modelName);
    assert.deepEqual(fixture.counts['1001'], [4, 2, 0]);
  }
  if (fixture.modelName !== undefined) {
    assert(typeof fixture.modelName === 'string' && fixture.modelName.trim());
    assert.equal(fixture.counts['1001'][0], 4);
  } else {
    assert.equal(fixture.otherAccount, 'user88@example.org');
    assert([fixture.videoId, fixture.emptyVideoId].every(id => typeof id === 'string' && /^[1-9]\d{18}$/.test(id)));
    assert.notEqual(fixture.videoId, fixture.emptyVideoId);
  }
  ({ parseReportReceipt: parseReceipt } = await import('../../../EchoVideo/front/src/agent/report-reference.mjs'));
  stage = 'Chromium';
  const browser = await chromium.launch({ headless: true, executablePath: process.env.PW_CHROMIUM });
  try {
    await exercise(browser);
    process.stdout.write(JSON.stringify({ mode: fixture.modelName ? 'site-model' : 'site',
      chromium: browser.version(), passed: cases.filter(row => row.passed).length, total: cases.length,
      blockedWrites, cases }) + '\n');
  } finally {
    await browser.close();
  }
}

main().catch(() => {
  const last = cases.at(-1);
  console.error('Site check failed at ' + (last?.id || 'start') + ' / ' + stage +
    (last?.status && !last.passed ? ' / ' + last.status : ''));
  process.exitCode = 2;
});
