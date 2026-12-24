import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {isolatedReportReader, reportDocumentHtml, reportScriptHash, resizeIsolatedReport} from '../src/agent/report-document.mjs';

test('legacy preview and download remain readable with scripts disabled', () => {
  const html = "<!doctype html><html><head><title>报告</title></head><body data-report-layout='editorial-v2'><h1>标题</h1><figure><img src='data:image/png;base64,eA=='></figure></body></html>";
  const result = reportDocumentHtml(html, 'https://example.com');
  assert.ok(result.startsWith('<!doctype html><html><head>'));
  assert.equal((result.match(/<!doctype/gi) || []).length, 1);
  assert.ok(result.indexOf('Content-Security-Policy') > result.indexOf('<head>'));
  assert.match(result, /img-src data:; script-src 'none'/);
  assert.match(result, /<base href="https:\/\/example.com\/">/);
  assert.ok(result.includes("<body data-report-layout='editorial-v2'><h1>标题</h1>"));
  assert.ok(!result.includes('data-echovideo-report-theme'));
});

test('historical HTML keeps readable content and receives its compatible theme', () => {
  const result = reportDocumentHtml('<html><meta charset="utf-8"><body>历史原话</body></html>', 'https://example.com');
  assert.ok(result.startsWith('<!doctype html><html><head>'));
  assert.match(result, /data-echovideo-report-theme/);
  assert.match(result, /历史原话/);
});

test('the current page only allows the report service script hash and reader isolates its origin', () => {
  const html = '<!doctype html><html><head></head><body data-report-layout="editorial-v3">"&amp; &lt;原话&gt;</body></html>';
  const script = new URL('../../agent/src/main/resources/feedback-report/report.js', import.meta.url);
  const check = spawnSync(process.execPath, ['--check', fileURLToPath(script)], {encoding: 'utf8'});
  assert.equal(check.status, 0, check.stderr);
  const scriptText = readFileSync(script, 'utf8').replace(/\r\n?/g, '\n');
  const sizeType = /postMessage\(\{type:'([^']+)',height\}/.exec(scriptText)?.[1];
  const frame = {contentWindow: {}, style: {}};
  resizeIsolatedReport({origin: 'null', source: frame.contentWindow, data: {type: sizeType, height: 890}}, [frame]);
  assert.equal(frame.style.height, '890px');
  const hash = 'sha256-' + createHash('sha256').update(scriptText).digest('base64');
  assert.equal(reportScriptHash(html, "sandbox allow-scripts; default-src 'none'; script-src '" + hash + "'; frame-ancestors 'self'"), hash);
  for (const policy of ["script-src 'unsafe-inline'", "script-src '" + hash + "' 'unsafe-inline'", null]) {
    assert.equal(reportScriptHash(html, policy), '');
  }
  assert.equal(reportScriptHash('<p>历史报告</p>', "script-src '" + hash + "'"), '');
  const safe = reportDocumentHtml(html, 'https://example.com', hash);
  assert.ok(safe.includes("base-uri 'none'; form-action 'none'; script-src '" + hash + "'"));
  assert.ok(!safe.includes('<base'));
  assert.ok(!safe.includes('data-echovideo-report-theme'));
  assert.match(reportDocumentHtml(html, 'https://example.com'), /script-src 'none'/);
  const reader = isolatedReportReader(safe);
  assert.match(reader, /sandbox="allow-scripts" allow="clipboard-write \*"/);
  assert.match(reader, /&quot;&amp;amp; &amp;lt;原话&amp;gt;/);
  assert.equal((reader.match(/<html/g) || []).length, 1);
  assert.doesNotMatch(reader, /allow-same-origin/);
});

test('only a known opaque report preview can request an in-range height', () => {
  const frame = {contentWindow: {}, style: {}};
  const event = {origin: 'null', source: frame.contentWindow, data: {type: 'echovideo-report-size', height: 915}};
  for (const invalid of [
    {...event, origin: 'https://example.com'}, {...event, source: {}},
    {...event, data: {...event.data, height: Infinity}}, {...event, data: {...event.data, height: 30001}},
  ]) resizeIsolatedReport(invalid, [frame]);
  assert.equal(frame.style.height, undefined);
  resizeIsolatedReport(event, [frame]);
  assert.equal(frame.style.height, '915px');
});
