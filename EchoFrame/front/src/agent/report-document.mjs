import {themeReportHtml} from './report-theme.mjs';

const editorial = /data-report-layout=["']editorial-v3["']/i;

export function reportScriptHash(html, responsePolicy) {
  if (!editorial.test(html)) return '';
  return /(?:^|;)\s*script-src\s+'(sha256-[A-Za-z0-9+/]{43}=)'\s*(?:;|$)/.exec(responsePolicy ?? '')?.[1] ?? '';
}

export function reportDocumentHtml(html, siteOrigin, scriptHash = '') {
  const origin = new URL(siteOrigin).origin;
  if (!/^https?:\/\//.test(origin)) throw new TypeError('Report links require a website origin');
  const isCurrent = editorial.test(html);
  const hashed = isCurrent && /^sha256-[A-Za-z0-9+/]{43}=$/.test(scriptHash);
  const scripts = hashed ? "'" + scriptHash + "'" : "'none'";
  const restrictions = isCurrent ? "base-uri 'none'; form-action 'none'; " : '';
  const base = isCurrent ? '' : '<base href="' + origin + '/">';
  const inlineOnly = hashed ? '<meta http-equiv="Content-Security-Policy" content="script-src &#39;unsafe-inline&#39;">' : '';
  const security = '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:; '
    + restrictions + 'script-src ' + scripts + '">' + inlineOnly + base;
  let document = themeReportHtml(html).replace(/^\s*<!doctype\s+html[^>]*>/i, '');
  if (/<head(?:\s[^>]*)?>/i.test(document)) document = document.replace(/<head(?:\s[^>]*)?>/i, head => head + security);
  else if (/<html(?:\s[^>]*)?>/i.test(document)) document = document.replace(/<html(?:\s[^>]*)?>/i, root => root + '<head>' + security + '</head>');
  else document = '<html><head>' + security + '</head><body>' + document + '</body></html>';
  return '<!doctype html>' + document;
}

export function isolatedReportReader(document) {
  const source = document.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
    + '<title>观众反馈报告</title><style>html,body{margin:0;height:100%}iframe{display:block;width:100%;height:100%;border:0}</style>'
    + '</head><body><iframe title="观众反馈报告" sandbox="allow-scripts" allow="clipboard-write *" referrerpolicy="no-referrer" srcdoc="'
    + source + '"></iframe></body></html>';
}

export function resizeIsolatedReport(event, frames) {
  const {type, height} = event.data ?? {};
  if (event.origin !== 'null' || type !== 'echoframe-report-size' || !Number.isInteger(height) || height < 100 || height > 30000) return;
  for (const frame of frames) {
    if (frame.contentWindow === event.source) {
      frame.style.height = height + 'px';
      break;
    }
  }
}
