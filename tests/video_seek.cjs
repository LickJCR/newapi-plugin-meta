// Existing completed video only. No public player, query tokens or real browser profile.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

async function play(browser, host, task, token) {
  const ctx = await browser.newContext({ serviceWorkers: 'block' });
  try {
    const page = await ctx.newPage();
    const start = 'https://' + host + '/_local_player_test';
    const video = 'https://' + host + '/v1/videos/' + task + '/content';
    const chunks = [];
    // Supply only this local HTML. The browser fetches real media over HTTPS.
    await page.route('**/*', async route => {
      const req = route.request();
      if (req.url() === start) {
        return route.fulfill({
          contentType: 'text/html',
          headers: { 'Content-Security-Policy': "default-src 'none'; media-src 'self'" },
          body: '<video muted playsinline controls preload="metadata"></video>'
        });
      }
      if (req.url() !== video || req.method() !== 'GET') return route.abort();
      return route.continue({ headers: { ...req.headers(), authorization: 'Bearer ' + token } });
    });
    page.on('response', res => {
      if (res.url() === video) {
        chunks.push([res.status(), res.headers()['content-range']]);
      }
    });
    await page.goto(start);
    const frames = await page.evaluate(async url => {
      const v = document.querySelector('video');
      const wait = (event, action) => new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('timeout ' + event)), 60000);
        v.addEventListener(event, () => {
          clearTimeout(timer);
          resolve();
        }, { once: true });
        v.onerror = () => reject(new Error('media failure ' + v.error?.code));
        action();
      });
      const begin = performance.now();
      await wait('loadedmetadata', () => { v.src = url; });
      const duration = v.duration;
      const firstMs = Math.round(performance.now() - begin);
      const positions = [], seekMs = [];
      for (const ratio of [0.8, 0.2, 0.7, 0.3, 0.9, 0.1, 0.6, 0.4, 0.8, 0.2]) {
        const t = performance.now();
        await wait('seeked', () => { v.currentTime = duration * ratio; });
        const frame = new Promise((resolve, reject) => {
          const timer = setTimeout(() => reject(new Error('no decoded video frame')), 30000);
          const capture = (_, info) => {
            if (Math.abs(info.mediaTime - duration * ratio) > 0.4) {
              v.requestVideoFrameCallback(capture);
              return;
            }
            clearTimeout(timer);
            resolve(info.mediaTime);
          };
          v.requestVideoFrameCallback(capture);
        });
        await v.play();
        positions.push(await frame);
        seekMs.push(Math.round(performance.now() - t));
        v.pause();
      }
      return { duration, positions, metadataMs: firstMs, seekMs, width: v.videoWidth, height: v.videoHeight, seekable: v.seekable.length };
    }, video);
    assert(frames.duration > 0 && frames.width && frames.height && frames.seekable);
    assert.equal(frames.positions.length, 10);
    assert(frames.positions[0] > frames.positions[1]);
    assert(chunks.length > 0 && chunks.every(([code, range]) =>
      code === 206 && /^bytes \d+-\d+\/\d+$/.test(range)));
    console.log('PASS', host, JSON.stringify(frames), '206 responses', chunks.length);
  } finally {
    await ctx.close();
  }
}

async function run() {
  const [primary, compat, task] = process.argv.slice(2);
  const token = process.env.NEW_API_TOKEN;
  delete process.env.NEW_API_TOKEN;
  assert(token && primary !== compat && [primary, compat].every(h => /^[a-z0-9.-]+\.[a-z]{2,63}$/.test(h)));
  assert(/^task_[a-zA-Z0-9_-]{1,180}$/.test(task));
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    for (const host of [primary, compat]) await play(browser, host, task, token);
  } finally {
    await browser.close();
  }
}
run().catch(err => {
  console.error('Playback check failed', err.name, String(err.message).split('\n')[0]
    .replace(/task_[A-Za-z0-9_-]+|sk-[A-Za-z0-9_-]+/g, '[redacted]'));
  process.exitCode = 1;
});
