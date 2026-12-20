// Existing completed video only. No public player, query tokens or real browser profile.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

async function play(browser, host, task, token, requireBuffer) {
  const ctx = await browser.newContext({ serviceWorkers: 'block' });
  try {
    const page = await ctx.newPage();
    const start = 'https://' + host + '/_local_player_test';
    const video = 'https://' + host + '/v1/videos/' + task + '/content';
    const chunks = [], timeline = [];
    const media = url => url === video || (url.startsWith(video + '?mvplay=') && /^[a-f0-9]{64}$/.test(url.slice(video.length+8)));
    const firstOnly = process.env.META_SEEK_FIRST_ONLY === '1';
    let redirects = 0, previewReads = 0;
    const begin = Date.now();
    const starts = new Map();
    page.on('request', r => {
      if (media(r.url())) starts.set(r, Date.now());
    });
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
      if (!media(req.url()) || req.method() !== 'GET') return route.abort();
      return route.continue({ headers: { ...req.headers(), authorization: 'Bearer ' + token } });
    });
    page.on('response', res => {
      if (media(res.url())) {
        if (res.status() === 307) { redirects++; return; }
        if (res.headers()['x-meta-playback']==='preview') previewReads++;
        chunks.push([res.status(), res.headers()['content-range']]);
        const request = res.request(), sent = starts.get(request);
        if (sent) timeline.push({ atMs: sent - begin, headersMs: Date.now() - sent,
          range: res.headers()['content-range'] });
      }
    });
    await page.goto(start);
    const frames = await page.evaluate(async ({ url, warm, firstOnly }) => {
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
      const covered = target => {
        for (let i = 0; i < v.buffered.length; i++) {
          if (v.buffered.start(i) <= target && target < v.buffered.end(i)) return true;
        }
        return false;
      };
      if (warm) {
        // This is a separate test. Never fold preload time into cold-seek samples.
        v.preload = 'auto';
        await v.play();
        const until = performance.now() + 90000;
        while (!covered(duration * 0.97)) {
          if (performance.now() > until || v.error) throw new Error('buffer incomplete');
          await new Promise(resolve => setTimeout(resolve, 50));
        }
        v.pause();
      }
      const positions = [], seekMs = [], bufferedBefore = [];
      for (const ratio of firstOnly ? [0.8] : [0.8, 0.2, 0.7, 0.3, 0.9, 0.1, 0.6, 0.4, 0.8, 0.2]) {
        bufferedBefore.push(covered(duration * ratio));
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
      return { duration, positions, metadataMs: firstMs, seekMs, bufferedBefore,
        width: v.videoWidth, height: v.videoHeight, seekable: v.seekable.length };
    }, { url: video, warm: requireBuffer, firstOnly });
    if (requireBuffer) assert(frames.bufferedBefore.every(Boolean), 'target outside buffered ranges');
    assert(frames.duration > 0 && frames.width && frames.height && frames.seekable);
    assert.equal(frames.positions.length, firstOnly ? 1 : 10);
    if (!firstOnly) assert(frames.positions[0] > frames.positions[1]);
    assert(chunks.length > 0 && chunks.every(([code, range]) =>
      code === 206 && /^bytes \d+-\d+\/\d+$/.test(range)));
    console.log('PASS', host, JSON.stringify({ ...frames, timeline, redirects, previewReads }), '206 responses', chunks.length);
  } finally {
    await ctx.close();
  }
}

async function run() {
  const [primary, compat, task, mode] = process.argv.slice(2);
  assert(!mode || mode === '--buffered');
  const token = process.env.NEW_API_TOKEN;
  delete process.env.NEW_API_TOKEN;
  const hosts = compat === '--single' ? [primary] : [primary, compat];
  assert(token && primary !== compat && hosts.every(h => /^[a-z0-9.-]+\.[a-z]{2,63}$/.test(h)));
  assert(/^task_[a-zA-Z0-9_-]{1,180}$/.test(task));
  // Optional test-process-only address mapping. TLS still validates each hostname.
  const args = [];
  const addr = process.env.META_SEEK_ADDRESS;
  if (addr) {
    assert(require('node:net').isIPv4(addr));
    args.push('--no-proxy-server', '--disable-quic', '--host-resolver-rules=' +
      hosts.map(h => 'MAP ' + h + ' ' + addr).join(', '));
  }
  const browser = await chromium.launch({ channel: 'chrome', headless: true, args });
  try {
    for (const host of hosts) await play(browser, host, task, token, mode === '--buffered');
  } finally {
    await browser.close();
  }
}
run().catch(err => {
  console.error('Playback check failed', err.name, String(err.message).split('\n')[0]
    .replace(/task_[A-Za-z0-9_-]+|sk-[A-Za-z0-9_-]+/g, '[redacted]'));
  process.exitCode = 1;
});
