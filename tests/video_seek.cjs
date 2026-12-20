// Existing completed video only. No public player, query tokens or real browser profile.
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

async function play(browser, host, task, token, requireBuffer, shared, quick = false) {
  const ctx = shared || await browser.newContext({ serviceWorkers: 'block' });
  try {
    const page = await ctx.newPage();
    const start = 'https://' + host + '/_local_player_test';
    const video = 'https://' + host + '/v1/videos/' + task + '/content';
    const chunks = [], timeline = [];
    // Supply only a verified representation from the same task's data.url.
    const version = process.env.META_SEEK_VERSION;
    if (version) assert(/^[a-f0-9]{64}$/.test(version));
    const targetURL = version ? video + '?mvplay=' + version + '&mvlink=1' : video;
    const media = url => url === targetURL || url === video || (url.startsWith(video + '?mvplay=') && /^[a-f0-9]{64}$/.test(url.slice(video.length+8)));
    const firstOnly = quick || process.env.META_SEEK_FIRST_ONLY === '1';
    const offset = process.env.META_SEEK_OFFSET === '1';
    const scrub = process.env.META_SEEK_SCRUB === '1';
    assert(!scrub || (!firstOnly && !requireBuffer && !offset));
    // A canceled response may have no loadingFinished event. Count chunks
    // observed by this page, including partial reads, without saving URLs.
    const cdp = await ctx.newCDPSession(page);
    const mediaIDs = new Set();
    let receivedBytes = 0, browserCanceled = 0;
    const startsCDP = new Map(), ranges = [];
    const canceled = [];
    let forced = 0;
    let clockDelta;
    const wallTime = timestamp => Math.round(timestamp*1000 + clockDelta);
    await cdp.send('Network.enable');
    cdp.on('Network.requestWillBeSentExtraInfo', e => {
      if (/no-cache/i.test(e.headers['cache-control'] || e.headers['Cache-Control'] || '')) forced++;
    });
    cdp.on('Network.requestWillBeSent', e => {
      if (!media(e.request.url)) return;
      mediaIDs.add(e.requestId);
      clockDelta ??= (e.wallTime-e.timestamp)*1000;
      startsCDP.set(e.requestId, wallTime(e.timestamp));
    });
    cdp.on('Network.responseReceived', e => {
      if (!startsCDP.has(e.requestId) || e.response.status !== 206) return;
      const range = e.response.headers['content-range'] || e.response.headers['Content-Range'];
      const match = /^bytes (\d+)-\d+\/(\d+)$/.exec(range || '');
      if (match) ranges.push({start:Number(match[1]), size:Number(match[2]),
        request:startsCDP.get(e.requestId), headers:wallTime(e.timestamp)});
    });
    cdp.on('Network.dataReceived', e => {
      if (mediaIDs.has(e.requestId)) receivedBytes += e.dataLength;
    });
    cdp.on('Network.loadingFailed', e => {
      if (mediaIDs.has(e.requestId) && e.canceled) {
        browserCanceled++;
        canceled.push(wallTime(e.timestamp));
      }
    });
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
      const headers = { ...req.headers(), authorization: 'Bearer ' + token };
      // Diagnostic control on the same running release. Leave the initial
      // read and all conditional or explicitly bounded requests unchanged.
      if (process.env.META_SEEK_CONTROL === '1' && /^bytes=[1-9]\d*-$/.test(headers.range || '') &&
          !Object.keys(headers).some(key => key.startsWith('if-'))) {
        headers['user-agent'] = 'Preview-Control';
      }
      return route.continue({ headers });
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
    if (process.env.META_SEEK_NORMAL === '1') {
      // Playwright routing forces no-cache, which bypasses short HEAD reuse.
      // Use just this scriptless, self-only media document in its own page.
      assert(process.env.META_SEEK_CONTROL !== '1');
      await page.unrouteAll({behavior:'wait'});
      await cdp.send('Network.setCacheDisabled',{cacheDisabled:false});
      await cdp.send('Network.setBlockedURLs',{urls:['http://*']});
      await cdp.send('Network.setExtraHTTPHeaders',{headers:{Authorization:'Bearer '+token}});
    }
    const frames = await page.evaluate(async ({ url, warm, firstOnly, offset, scrub }) => {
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
      let firstStart, firstSeeked;
      const tests = offset ? [0.855, 0.265, 0.78, 0.353, 0.92, 0.18, 0.649, 0.459, 0.855, 0.265]
        : [0.8, 0.2, 0.7, 0.3, 0.9, 0.1, 0.6, 0.4, 0.8, 0.2];
      // Separate stress run. Don't count intermediate, intentionally superseded
      // positions as displayed. Measure only the last release to a decoded frame.
      if (scrub) {
        for (const ratio of tests.slice(0, -1)) {
          v.currentTime = duration * ratio;
          await new Promise(resolve => setTimeout(resolve, 120));
        }
      }
      for (const ratio of scrub ? tests.slice(-1) : firstOnly ? tests.slice(0, 1) : tests) {
        bufferedBefore.push(covered(duration * ratio));
        const t = performance.now();
        await wait('seeked', () => { v.currentTime = duration * ratio; });
        if (!seekMs.length) {
          firstStart = Math.round(performance.timeOrigin + t);
          firstSeeked = Math.round(performance.now()-t);
        }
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
      return { duration, positions, metadataMs: firstMs, seekMs, bufferedBefore, firstStart, firstSeeked,
        width: v.videoWidth, height: v.videoHeight, seekable: v.seekable.length };
    }, { url: targetURL, warm: requireBuffer, firstOnly, offset, scrub });
    if (requireBuffer) assert(frames.bufferedBefore.every(Boolean), 'target outside buffered ranges');
    assert(frames.duration > 0 && frames.width && frames.height && frames.seekable);
    assert.equal(frames.positions.length, firstOnly || scrub ? 1 : 10);
    if (!firstOnly && !scrub) assert(frames.positions[0] > frames.positions[1]);
    assert(chunks.length > 0 && chunks.every(([code, range]) =>
      code === 206 && /^bytes \d+-\d+\/\d+$/.test(range)));
    // Only attribute a cold jump if CDP saw a matching request before seeked.
    const {firstStart, firstSeeked} = frames;
    frames.forcedRefreshes = forced;
    if (scrub && !frames.bufferedBefore[0]) {
      const last = ranges.find(r => r.start < r.size / 2 && r.request >= firstStart - 3 &&
        r.headers >= r.request && r.headers <= firstStart + firstSeeked);
      if (last) {
        const prior = canceled.filter(t => t <= last.request + 3).at(-1);
        frames.scrubStages = {rangeStart:last.start, dispatchMs:last.request-firstStart,
          headersMs:last.headers-last.request, headersToSeekedMs:firstStart+firstSeeked-last.headers,
          seekedToFrameMs:frames.seekMs[0]-firstSeeked,
          cancelToRequestMs:prior === undefined ? null : last.request-prior};
      }
    }
    delete frames.firstStart;
    delete frames.firstSeeked;
    const target = ranges.find(r => r.start > r.size / 2 && r.request >= firstStart
        && r.headers >= r.request && r.headers <= firstStart + firstSeeked);
    if (target && !scrub && !frames.bufferedBefore[0]) {
      frames.firstStages = { rangeStart:target.start, dispatchMs:target.request-firstStart,
        headersMs:target.headers-target.request, headersToSeekedMs:firstStart+firstSeeked-target.headers,
        seekedToFrameMs:frames.seekMs[0]-firstSeeked };
    }
    await page.close();
    console.log('PASS', host, JSON.stringify({ ...frames, timeline, redirects, previewReads,
      receivedBytes, browserCanceled, offset, scrub }), '206 responses', chunks.length);
  } finally {
    if (!shared) await ctx.close();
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
    for (const host of hosts) {
      if (process.env.META_SEEK_PAIR !== '1') {
        await play(browser, host, task, token, mode === '--buffered');
        continue;
      }
      // Both pages use the same identity and network stack. The first page
      // closes while the second must still read, seek and present ten frames.
      assert(!mode && !['META_SEEK_FIRST_ONLY', 'META_SEEK_SCRUB'].some(k => process.env[k] === '1'));
      const ctx = await browser.newContext({serviceWorkers:'block'});
      try {
        await Promise.all([play(browser, host, task, token, false, ctx, true),
                           play(browser, host, task, token, false, ctx)]);
      } finally {
        await ctx.close();
      }
    }
  } finally {
    await browser.close();
  }
}
run().catch(err => {
  console.error('Playback check failed', err.name, String(err.message).split('\n')[0]
    .replace(/task_[A-Za-z0-9_-]+|sk-[A-Za-z0-9_-]+/g, '[redacted]'));
  process.exitCode = 1;
});
