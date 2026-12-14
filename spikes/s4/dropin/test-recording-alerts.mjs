// Run from dropin: node test-recording-alerts.mjs. No camera, microphone, credentials or uploads.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { chromium } from 'playwright';

const browser = await chromium.launch({
  headless: true,
  ...(process.env.S4_CHROMIUM ? { executablePath: process.env.S4_CHROMIUM } : {}),
  args: ['--autoplay-policy=no-user-gesture-required', '--mute-audio'],
});
const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
context.setDefaultTimeout(15000);
const errors = [];
context.on('page', page => page.on('pageerror', e => errors.push(e.message)));

// Serve repository files from memory. All API and media requests are intercepted.
const files = new Map([
  ['/index.html', 'harness/index.html'],
  ['/regie.html', 'harness/regie.html'],
  ['/recording-alerts.css', 'harness/recording-alerts.css'],
  ['/recording-alerts.js', 'harness/recording-alerts.js'],
  ['/s4-recorder.js', 'public/recorder.js'],
]);
const cors = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*',
  'Access-Control-Allow-Methods': 'GET,PUT,POST,OPTIONS', 'Access-Control-Expose-Headers': 'ETag' };
const parts = new Map();
let release;
const transfer = new Promise(resolve => { release = resolve; });
await context.route('**/*', async route => {
  const request = route.request();
  const url = new URL(request.url());
  if (url.hostname !== '127.0.0.1') return route.abort();
  if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
  const path = url.pathname;
  if (files.has(path)) {
    const body = await readFile(new URL(files.get(path), import.meta.url));
    const contentType = path.endsWith('.html') ? 'text/html' : path.endsWith('.css') ? 'text/css' : 'text/javascript';
    return route.fulfill({ contentType: contentType + '; charset=utf-8', body });
  }
  const reply = json => route.fulfill({ headers: cors, json });
  if (path === '/api/multipart/create') {
    const { filename } = request.postDataJSON();
    return reply({ key: filename, uploadId: filename });
  }
  if (path === '/api/multipart/presign-part') {
    const { key } = request.postDataJSON();
    return reply({ url: 'http://127.0.0.1:3320/part?key=' + encodeURIComponent(key) });
  }
  if (path === '/part') {
    parts.set(url.searchParams.get('key'), request.postDataBuffer().length);
    return route.fulfill({ headers: { ...cors, ETag: '"fake"' }, body: '' });
  }
  if (path === '/api/multipart/list-parts') {
    return reply({ parts: [{ PartNumber: 1, ETag: '"fake"', Size: parts.get(url.searchParams.get('key')) }] });
  }
  if (path === '/api/multipart/complete') {
    await transfer;
    return reply({ ok: true, contentLength: parts.get(request.postDataJSON().key) });
  }
  if (path === '/api/results') return reply({ ok: true });
  return route.abort();
});

try {
  const page = await context.newPage();
  const base = 'http://127.0.0.1:8088/index.html';
  await page.goto(base + '?lang=fr');
  assert.equal(await page.title(), 'Aperçu de la prise');
  const result = await page.evaluate(async () => {
    const { guestNotice, controlTimeline } = await import('./recording-alerts.js');
    const root = document.getElementById('s4-guest');
    let t = 0;
    const notifications = [];
    window.Notification = class {
      static permission = 'granted';
      constructor(title, { body }) { notifications.push([title, body]); }
    };
    const notice = guestNotice(root, { locale: 'fr-FR', now: () => t });
    const set = state => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, value: state });
      document.dispatchEvent(new Event('visibilitychange'));
    };
    notice.start(); notice.start();
    set('hidden'); t = 5000; set('hidden'); t = 27200; set('visible'); set('visible');
    const msg = root.querySelector('[role=alert]').textContent;
    if (document.querySelector('#s4-timeline li')) throw new Error('Visibility alone produced a marker');
    const overflow = document.body.scrollWidth > window.innerWidth;
    window.Notification.permission = 'denied';
    set('hidden'); t = 29200; notice.stop();
    const stopped = root.querySelector('[role=alert]').textContent;
    t = 88000; set('visible');
    const after = root.querySelector('[role=alert]').textContent;
    const timeline = controlTimeline(document.getElementById('s4-timeline'), {
      locale: 'fr', takeId: 'live', durationMs: 30000,
    });
    const marker = { takeId: 'live', label: 'matted', startMs: 1200, durationMs: 27200 };
    const accepted = [marker, marker, { ...marker, takeId: 'old' }, { ...marker, label: 'invalid' },
      { ...marker, startMs: -1 }, { ...marker, durationMs: NaN }, { ...marker, startMs: 25, label: 'raw' }]
      .map(timeline.receive);
    const rows = [...document.querySelectorAll('#s4-timeline li')].map(n => n.innerText);
    return { notifications, msg, overflow, stopped, after, accepted, rows };
  });
  assert.match(result.msg, /interrompu pendant 27,2 s/);
  assert.equal(result.overflow, false);
  assert.deepEqual(result.notifications, [['Enregistrement en cours', result.msg]]);
  assert.match(result.stopped, /pendant 2 s/);
  assert.equal(result.after, result.stopped);
  assert.deepEqual(result.accepted, [true, false, false, false, false, false, true]);
  assert.match(result.rows[0], /00:00.025/);
  assert.match(result.rows[1], /27,2 s/);
  console.log('PASS: visibility, notification permission, deduplication, ordering and isolation.');

  // Use the real S4 recorder and callbacks. Only canvas and Web Audio supply the streams.
  // A second lane that fails to start cannot leave a permanent red light.
  const failed = await page.evaluate(async () => {
    let count = 0, stopped = false;
    window.S4Recorder = {
      async startSession() {
        if (++count === 2) throw new Error('test lane unavailable');
        return { stop() { stopped = true; } };
      },
    };
    try { await window.__harness.runDual(); }
    catch (error) {
      return [error.message, stopped, document.querySelector('#s4-guest [role=status]').hidden,
        document.querySelector('#s4-open').hidden];
    }
  });
  assert.deepEqual(failed, ['test lane unavailable', true, true, true]);
  await page.goto(base + '?lang=en');
  await page.evaluate(() => { window.take = window.__harness.runDual(7, 1500, 1.5); });
  await page.locator('#s4-guest [role=status]').waitFor();
  assert.match(await page.locator('#s4-guest').innerText(), /Keep this tab open/);
  const [producer] = await Promise.all([context.waitForEvent('page'), page.locator('#s4-open').click()]);
  await producer.getByText('Recording', { exact: true }).waitFor();
  const marker = producer.locator('li').filter({ hasText: 'Background removed' }).first();
  await marker.waitFor();
  assert.match(await marker.innerText(), /Duration/);
  assert.equal(await page.locator('#s4-guest [role=status]').isVisible(), true);
  await page.locator('#s4-guest [role=alert]').waitFor();
  assert.match(await page.locator('#s4-guest [role=alert]').innerText(), /may have been interrupted/);
  await page.getByRole('button', { name: 'Dismiss' }).press('Enter');
  assert.equal(await page.locator('#s4-guest [role=alert]').isVisible(), false);
  await producer.reload();
  await marker.waitFor();
  // Hold both transfers: the warning must already be gone before final upload.
  await producer.getByText('Take finished', { exact: true }).waitFor();
  assert.equal(await page.locator('#s4-guest [role=status]').isVisible(), false);
  assert.equal(await page.evaluate(() => Object.hasOwn(document, 'visibilityState')), false);
  release();
  const summary = await page.evaluate(async () => {
    const { raw, matted, gapEvents } = await window.take;
    window.__harness.stop();
    return { raw: raw.completeOk, matted: matted.completeOk, count: gapEvents.length };
  });

  assert.equal(summary.raw && summary.matted, true);
  assert.equal(await producer.locator('li').count(), summary.count);
  assert.equal(await page.locator('#s4-guest [role=status]').isVisible(), false);
  assert.equal(await producer.evaluate(() => document.body.scrollWidth > window.innerWidth), false);
  assert.deepEqual(errors, []);
  console.log('PASS: synthetic dual recording, live second tab, replay, keyboard dismissal and end of take.');
} finally {
  release();
  await browser.close();
}
