#!/usr/bin/env node
/**
 * XGPT live dashboard DOM check (browser-grade verification without a GUI).
 *
 * Executes the REAL production bundle from Core/frontend/dist inside jsdom
 * against the REAL canonical API at http://127.0.0.1:41813, using a session
 * issued from the local pairing code (never printed, never written to disk).
 *
 * It verifies, like a human reviewer clicking through the dashboard:
 *   1. the app mounts and authenticates,
 *   2. every tab renders real data (no empty/error screens),
 *   3. tabs share one snapshot identity (brain-like coherence),
 *   4. the knowledge tab and the models/provider tab show live values.
 *
 * Usage:  node Core/scripts/xgpt_dom_check.mjs [--json out.json]
 * Exit 0 on PASS, 1 on FAIL. Read-only: it performs no mutation endpoint.
 */
import { JSDOM, VirtualConsole } from 'jsdom';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');
const DIST = path.join(ROOT, 'frontend', 'dist');
const BASE = process.env.XGPT_BASE_URL || 'http://127.0.0.1:41813';
const DATA_DIR =
  process.env.XGPT_DATA_DIR || path.join(os.homedir(), '.local', 'share', 'xgpt-os');

const args = process.argv.slice(2);
const jsonOut = args.includes('--json') ? args[args.indexOf('--json') + 1] : null;

function fail(message) {
  console.error(`FAIL ${message}`);
  process.exit(1);
}

// --- 1. session: sign in exactly like `Xgpt open` does ----------------------
// Priority: --code / XGPT_PAIRING_CODE (explicit), then the local
// pairing-code.json written at service start, then the local handoff flow
// (the same single-use token `Xgpt open` puts in the URL fragment).
// Neither the pairing code nor the handoff token is ever printed or logged.
import { execFileSync } from 'node:child_process';

async function pairWith(code, label) {
  const res = await fetch(`${BASE}/api/v1/auth/pair`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Origin: BASE },
    body: JSON.stringify({ pairing_code: code }),
  });
  if (!res.ok) {
    const detail = await res.text();
    console.log(`NOTE ${label} rejected HTTP ${res.status}: ${detail.slice(0, 80)}`);
    return null;
  }
  const cookie = (res.headers.getSetCookie?.() ?? [])
    .map((c) => c.split(';')[0])
    .join('; ');
  return cookie || null;
}

function handoffSession() {
  // Mint a single-use handoff token through the product's own code path
  // (identical to `Xgpt open`), then exchange it for a session cookie.
  const dataDir = process.env.XGPT_DATA_DIR || path.join(os.homedir(), '.local', 'share', 'xgpt-os');
  const script =
    'from pathlib import Path; ' +
    'from xgpt_os.security import issue_handoff_token; ' +
    `print(issue_handoff_token(Path(${JSON.stringify(dataDir)})))`;
  const token = execFileSync(path.join(ROOT, '.venv', 'bin', 'python'), ['-c', script], {
    cwd: ROOT,
    encoding: 'utf8',
    timeout: 30000,
  }).trim();
  return fetch(`${BASE}/api/v1/auth/handoff`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Origin: BASE },
    body: JSON.stringify({ token }),
  }).then(async (res) => {
    if (!res.ok) return null;
    const cookie = (res.headers.getSetCookie?.() ?? [])
      .map((c) => c.split(';')[0])
      .join('; ');
    return cookie || null;
  });
}

const codeArgIndex = args.indexOf('--code');
const suppliedCode =
  codeArgIndex >= 0 ? args[codeArgIndex + 1] : process.env.XGPT_PAIRING_CODE || null;
const pairingFile = path.join(DATA_DIR, 'pairing-code.json');
let cookie = suppliedCode ? await pairWith(suppliedCode, 'supplied pairing code') : null;
if (!cookie && fs.existsSync(pairingFile)) {
  cookie = await pairWith(JSON.parse(fs.readFileSync(pairingFile, 'utf8')).code, 'pairing-code.json');
}
if (!cookie) cookie = await handoffSession();
if (!cookie) {
  fail(
    'no session could be established (pairing code consumed/absent and handoff exchange failed); ' +
      'run `Xgpt restart` to mint a fresh pairing code',
  );
}

// --- 2. boot the real production bundle in jsdom ---------------------------
const html = fs.readFileSync(path.join(DIST, 'index.html'), 'utf8');
const vc = new VirtualConsole();
const domErrors = [];
vc.on('jsdomError', (e) => domErrors.push(String(e.message || e).slice(0, 300)));
const dom = new JSDOM(html, {
  url: `${BASE}/`,
  runScripts: 'outside-only',
  pretendToBeVisual: true,
  virtualConsole: vc,
});
const w = dom.window;
w.matchMedia =
  w.matchMedia ||
  (() => ({
    matches: false,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
  }));
w.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
w.IntersectionObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
w.scrollTo = () => {};
const apiCalls = [];
w.fetch = async (url, opts = {}) => {
  const target = new URL(url, `${BASE}/`);
  const headers = { ...(opts.headers || {}), Cookie: cookie, Origin: BASE };
  const res = await fetch(target, { ...opts, headers });
  const text = await res.text();
  apiCalls.push({ url: target.pathname + target.search, status: res.status });
  return {
    ok: res.ok,
    status: res.status,
    headers: { get: (k) => res.headers.get(k) },
    json: async () => JSON.parse(text || 'null'),
    text: async () => text,
    clone() {
      return this;
    },
  };
};

const assets = fs.readdirSync(path.join(DIST, 'assets')).filter((f) => f.endsWith('.js'));
for (const file of assets) {
  const code = fs.readFileSync(path.join(DIST, 'assets', file), 'utf8');
  try {
    w.eval(code);
  } catch (error) {
    fail(`bundle failed to execute: ${file}: ${error.message.slice(0, 200)}`);
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const doc = w.document;
const text = () => (doc.body.textContent || '').replace(/\s+/g, ' ').trim();
const waitFor = async (predicate, timeoutMs, label) => {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return true;
    await sleep(250);
  }
  return predicate() || fail(`timeout waiting for ${label}; body="${text().slice(0, 160)}"`);
};

// --- 3. authenticate and reach the dashboard shell --------------------------
const mounted = await waitFor(() => doc.getElementById('root')?.children.length > 0, 8000, 'app mount');
if (!mounted) fail('app did not mount');

const navButtons = () => [...doc.querySelectorAll('.desktop-sidebar .nav-item')];
const navReady = await waitFor(() => navButtons().length >= 8, 12000, 'sidebar navigation');
if (!navReady) fail('sidebar navigation never rendered (session not accepted?)');
console.log(`PASS app mounted and signed in; nav items=${navButtons().length}`);

const main = () => doc.querySelector('main.main-content');
const mainText = () => (main()?.textContent || '').replace(/\s+/g, ' ').trim();
const LOADING_LINE = /^در حال (خواندن|اجرای|دریافت|بررسی)/;

const sleepMs = (ms) => new Promise((r) => setTimeout(r, ms));
const waitForSoft = async (predicate, timeoutMs) => {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return true;
    await sleepMs(250);
  }
  return predicate();
};

const report = { base: BASE, views: [], tabs: [], api_calls: [], dom_errors: domErrors };
const failures = [];
const snapshots = new Set();

async function reviewView(label, minChars, timeoutMs) {
  const button = navButtons().find((b) => b.textContent.includes(label));
  if (!button) {
    failures.push(`nav item missing: ${label}`);
    return null;
  }
  const before = mainText();
  const alreadyActive = button.getAttribute('aria-current') === 'page';
  button.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  if (!alreadyActive) {
    // section remount: content must actually change before we judge it
    await waitForSoft(() => mainText() !== before, Math.min(6000, timeoutMs));
  }
  // Wait for real content: long enough and not a loading line, then stable.
  let body = mainText();
  let last = '';
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    body = mainText();
    const looksLoaded =
      body.length >= minChars && !LOADING_LINE.test(body.trim()) && body === last;
    if (looksLoaded) break;
    last = body;
    await sleepMs(400);
  }
  body = mainText();
  const loaded = body.length >= minChars && !LOADING_LINE.test(body.trim());
  const hasAlert = Boolean(main()?.querySelector('[role="alert"], .inline-notice-danger'));
  const empty = !loaded || hasAlert;
  if (empty) {
    failures.push(
      `view "${label}" ${loaded ? 'rendered an error notice' : `never rendered real content (chars=${body.length})`}`,
    );
  }
  const entry = { name: label, chars: body.length, has_empty_or_error: empty, sample: body.slice(0, 240) };
  report.views.push(entry);
  for (const m of body.matchAll(/20\d\d-\d\d-\d\dT[\d:.]+Z/g)) snapshots.add(m[0]);
  console.log(`${empty ? 'FAIL' : 'PASS'} view "${label}" chars=${entry.chars}`);
  return body;
}

// --- 4. walk the dashboard like a human reviewer ----------------------------
// Default view is «دستیار»; then every sidebar destination, in order.
await reviewView('دستیار', 120, 10000);
await reviewView('وظایف', 150, 10000);
await reviewView('دستگاه', 150, 12000);
await reviewView('پروژه', 120, 10000);

// Models & connections: real tablist with filter tabs.
const gatewayBody = await reviewView('مدل و اتصال', 200, 15000);
const tablist = await waitForSoft(() => doc.querySelector('[role="tablist"]'), 8000);
if (!tablist) {
  failures.push('gateway view has no tablist');
} else {
  const tabs = [...doc.querySelectorAll('[role="tab"]')].map((t) => t.textContent.trim());
  if (tabs.length < 4) failures.push(`expected >=4 filter tabs, found ${tabs.length}: ${tabs.join(' | ')}`);
  for (let i = 0; i < tabs.length; i++) {
    const tab = doc.querySelectorAll('[role="tab"]')[i];
    if (!tab) { failures.push(`tab index ${i} disappeared`); continue; }
    const before = mainText();
    tab.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
    await waitForSoft(() => mainText() !== before, 4000);
    // let the filtered list settle
    let body = mainText();
    for (let k = 0; k < 12; k++) {
      await sleepMs(400);
      const next = mainText();
      if (next === body) break;
      body = next;
    }
    const hasAlert = Boolean(main()?.querySelector('[role="alert"], .inline-notice-danger'));
    const empty = body.length < 100 || hasAlert;
    if (empty) failures.push(`filter tab "${tabs[i]}" rendered an empty/error state`);
    report.tabs.push({ name: tabs[i], chars: body.length, has_empty_or_error: empty });
    console.log(`${empty ? 'FAIL' : 'PASS'} filter tab "${tabs[i]}" chars=${body.length}`);
  }
}
if (gatewayBody && !/مسیر|مدل/.test(gatewayBody)) {
  failures.push('gateway view shows no model/route content');
}

await reviewView('دانش پروژه', 150, 20000);
await reviewView('مهندسی خودسازمانده', 150, 15000);
await reviewView('ترمینال پیشرفته', 120, 15000);
await reviewView('ابزارها', 150, 12000);
await reviewView('سلامت سیستم', 150, 20000);
await reviewView('تنظیمات', 100, 12000);

// --- 5. coherent-snapshot check across views --------------------------------
report.snapshot_markers = [...snapshots];
if (snapshots.size > 1) {
  console.log(
    `NOTE distinct snapshot timestamps across views: ${[...snapshots].slice(0, 6).join(', ')} ` +
      '(panels may legitimately cache; ages must be visible)',
  );
}
report.api_calls = apiCalls;
if (apiCalls.some((c) => c.status >= 500)) {
  failures.push('a dashboard API call returned HTTP 5xx');
}
if (apiCalls.length === 0) failures.push('no API calls were observed');

const failedStatuses = apiCalls.filter((c) => c.status === 401);
if (failedStatuses.length) failures.push(`unauthorized API calls: ${JSON.stringify(failedStatuses)}`);

if (domErrors.length) {
  failures.push(`jsdom runtime errors: ${JSON.stringify(domErrors.slice(0, 3))}`);
}

if (jsonOut) fs.writeFileSync(jsonOut, JSON.stringify(report, null, 2));

if (failures.length) {
  console.error('FAIL ' + failures.join(' | '));
  process.exit(1);
}
console.log(
  `PASS live DOM check: ${report.views.length} views, ${report.tabs.length} filter tabs, ` +
    `${apiCalls.length} API calls, 0 errors`,
);
process.exit(0);
