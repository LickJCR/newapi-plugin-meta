// Use real Caddy and the checked-in plugin. Both endpoints are loopback-only.
// The task service is synthetic. No New API installation, credentials or paid calls.
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { createHmac } from 'node:crypto';
import { once } from 'node:events';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import http from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as sleep } from 'node:timers/promises';

const read = path => readFile(new URL('../' + path, import.meta.url));
const template = await read('deploy/compatibility/caddy/Caddyfile.example');
const sample = await read('tests/samples/sample.mp4');
const code = await read('plugin.js');
const auth = 'Bearer local-test-only';
const headers = {Authorization: auth};
const jobs = new Map();
const seen = [];
const input = name => read('examples/' + name + '.json').then(JSON.parse);

// Match the capabilities selected by the rc.53 manifest. No HTTP calls to Meta.
globalThis.utils = {
  attachments() {},
  paramOverride() {},
  hmacSHA256: (data, key) => createHmac('sha256', key).update(data).digest('hex')
};
const plugin = await import('data:text/javascript;base64,' + code.toString('base64'));
let sitePlugin;
const prefix = '/muse/v1/videos';
for (const path of [prefix, prefix + '/:task_id', prefix + '/:task_id/content']) {
  assert.ok(plugin.meta.routes.some(route => route.path === path), path);
}

const app = http.createServer(async (req, res) => {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const raw = Buffer.concat(chunks).toString();
  seen.push({method: req.method, url: req.url, raw});
  if (req.headers['x-spoof-test'] === '1') {
    assert.equal(req.headers['x-real-ip'], '127.0.0.1');
    assert.equal(req.headers['cf-connecting-ip'], '127.0.0.1');
    assert.equal(req.headers['true-client-ip'], undefined);
  }
  const send = (status, body) => {
    res.writeHead(status, {'Content-Type': 'application/json'});
    res.end(JSON.stringify(body));
  };
  if (req.headers.authorization !== auth) return send(401, {});
  const path = new URL(req.url, 'http://127.0.0.1').pathname;
  const ctx = {method: req.method, path};
  try {
    if (path === prefix && req.method === 'POST') {
      ctx.body = {kind: 'json', value: JSON.parse(raw)};
      const intent = plugin.native.createVideo(ctx);
      const id = 'task_demo_' + (jobs.size + 1);
      const task = plugin.parseSubmitResponse({
        ...intent, baseUrl: plugin.meta.baseUrl, apiKey: 'mock', publicTaskId: id, originTasks: []
      }, {body: {id: 'upstream_' + id, model: intent.model, object: 'video'}});
      const view = {task_id: id, status: 'SUBMITTED', created_at: 1700000000, data: task.taskData};
      jobs.set(id, view);
      return send(200, plugin.native.showVideo(ctx, view));
    }
    const found = path.match(/^\/(muse\/)?v1\/videos\/(task_[\w-]+)(\/content)?$/);
    if (found) {
      const [, enhanced, id, content] = found;
      const task = jobs.get(id);
      if (!task) return send(404, {});
      task.status = 'SUCCESS';
      task.finished_at = 1700000012;
      if (content && enhanced) {
        const reply = plugin.native.redirectVideo(ctx, task);
        res.writeHead(reply.__status, reply.__headers);
        return res.end();
      }
      if (content) {
        res.writeHead(200, {'Content-Type': 'video/mp4'});
        return res.end(sample);
      }
      if (enhanced) {
        if (req.url.includes('?artifact=1')) {
          ctx.artifacts = {video: {
            url: 'https://gateway.example.com/v1/tasks/' + id + '/artifacts/video/content?grant=dummy'
          }};
        }
        ctx.requestHeaders = {'X-Forwarded-Host': req.headers['x-forwarded-host']};
        return send(200, (sitePlugin || plugin).native.showVideo(ctx, task));
      }
    }
    send(200, {passthrough: true});
  } catch (error) {
    send(400, {message: error.message});
  }
});

async function listen(server) {
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  return '127.0.0.1:' + server.address().port;
}
function request(url, opts = {}) {
  return fetch(url, {headers, ...opts, redirect: 'manual', signal: AbortSignal.timeout(4000)});
}

async function workflow(base, name, viaProxy) {
  const form = await input(name);
  const body = JSON.stringify(form);
  const count = jobs.size;
  const url = base + '/videos';
  const suffix = '?trace=test&escaped=a%2Bb';
  const result = await request(url + suffix, {
    method: 'POST', headers: {...headers, 'Content-Type': 'application/json; charset=utf-8'}, body
  });
  assert.equal(result.status, 200);
  assert.deepEqual(seen.at(-1), {method: 'POST', url: prefix + suffix, raw: body});
  assert.equal(jobs.size, count + 1);
  const job = await result.json();
  assert.deepEqual(job, {
    type: 'video', object: 'video', status: 'queued', created_at: 1700000000,
    id: 'task_demo_' + jobs.size, model: form.model, seconds: String(form.duration),
    size: form.ratio === '9:16' ? '720x1280' : '1280x720', prompt: form.prompt
  });
  const resource = url + '/' + job.id;
  const query = await request(resource + suffix);
  assert.equal(seen.at(-1).url, prefix + '/' + job.id + suffix);
  const data = await query.json();
  assert.equal(data.id, job.id);
  assert.equal(data.status, 'completed');
  const download = '/v1/videos/' + job.id + '/content';
  assert.equal(data.data.url, download);
  const withArtifact = await (await request(resource + '?artifact=1')).json();
  assert.equal(withArtifact.data.url, 'https://gateway.example.com' + download);
  assert.equal((await request(resource + '/content', {headers: {}})).status, 401);
  let video = await request(resource + '/content');
  if (!viaProxy) {
    assert.equal(video.status, 307);
    assert.equal(video.headers.get('location'), download);
    video = await request(new URL(download, resource));
  }
  assert.equal(video.status, 200);
  assert.equal(seen.at(-1).url, download);
  assert.deepEqual(Buffer.from(await video.arrayBuffer()), sample);
  assert.equal(jobs.size, count + 1);
  console.log('PASS', viaProxy ? 'Caddy /v1' : 'direct /muse/v1', name,
    'create, query, authorized download, redirects', viaProxy ? 0 : 1);
}

const temp = await mkdtemp(join(tmpdir(), 'meta-caddy-'));
function readViaCaddy(site, host, spoof) {
  return new Promise((resolve, reject) => {
    const url = site + '/v1/videos/task_demo_2?artifact=1';
    http.get(url, {headers: {...headers, Host: host, 'X-Forwarded-Host': spoof}}, res => {
      let data = '';
      res.on('data', chunk => { data += chunk; });
      res.on('end', () => resolve([res.statusCode, data]));
    }).on('error', reject);
  });
}
let caddy;
try {
  const upstream = await listen(app);
  const socket = http.createServer();
  const site = 'http://' + await listen(socket);
  await new Promise(resolve => socket.close(resolve));
  await writeFile(join(temp, 'Caddyfile'), '{\n\tadmin off\n\tdefault_bind 127.0.0.1\n\tauto_https off\n}\n' + template);
  caddy = spawn(process.env.CADDY_BIN || 'caddy', ['run', '--config', 'Caddyfile'], {
    cwd: temp, stdio: ['ignore', 'ignore', 'pipe'],
    env: {PATH: process.env.PATH, HOME: temp, META_SITE: 'http://:' + new URL(site).port, NEW_API_UPSTREAM: upstream}
  });
  let logs = '';
  caddy.stderr.on('data', data => { logs += data; });
  await once(caddy, 'spawn');
  let ready = false;
  for (let i = 0; i < 100 && caddy.exitCode === null; i++) {
    try {
      if ((await request(site + '/v1/models')).ok) { ready = true; break; }
    } catch (error) {
      if (error.cause?.code !== 'ECONNREFUSED') throw error;
    }
    await sleep(50);
  }
  assert.ok(ready, logs);
  await workflow('http://' + upstream + '/muse/v1', 'video', false);
  for (const example of ['video', 'video-https-edit', 'video-https-extend']) {
    await workflow(site + '/v1', example, true);
  }
  for (const [method, path] of [
    ['GET', '/v1/models'], ['POST', '/v1/messages'], ['POST', '/v1/responses'],
    ['POST', '/v1/images/edits'], ['POST', '/v1/chat/completions'],
    ['POST', '/v1/images/generations'], ['HEAD', '/v1/videos/task_demo_1/content']
  ]) {
    const forwarded = await request(site + path, {method, headers: {
      ...headers, 'X-Spoof-Test': '1', 'X-Real-IP': '192.0.2.1',
      'CF-Connecting-IP': '192.0.2.2', 'True-Client-IP': '192.0.2.3'
    }});
    assert.equal(forwarded.status, 200);
    assert.equal(forwarded.headers.get('referrer-policy'), 'no-referrer');
    assert.deepEqual(seen.at(-1), {url: path, method, raw: ''});
  }
  const invalid = await request(site + '/v1/videos', {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'
  });
  assert.equal(invalid.status, 401);
  assert.equal(seen.at(-1).url, prefix);
  const before = seen.length;
  for (const path of ['/api/status', '/muse/v1/videos', '/', '/v1/videos',
    '/v1/videos?limit=1', '/v1/videos/upstream_id', '/v1/videos/task_a/unknown',
    '/v1/files', '/v1/files/file_a/content', '/v1/responses/resp_1', '/v1/realtime']) {
    assert.equal((await request(site + path)).status, 404);
  }
  for (const type of ['multipart/form-data', 'application/jsonp', 'text/plain']) {
    const r = await request(site + '/v1/videos', {
      method: 'POST', headers: {...headers, 'Content-Type': type}, body: '{}'
    });
    assert.equal(r.status, 404);
  }
  assert.equal(seen.length, before);
  assert.equal(jobs.size, 4);
  console.log('PASS body, query string, unchanged paths, no duplicate jobs, auth and site scope');
  const output = join(temp, 'plugin.js');
  const primary = 'gateway.example.com', compat = 'meta-api.example.com';
  execFileSync('python3', ['-B', fileURLToPath(new URL('../scripts/configure_downloads.py', import.meta.url)),
    primary, compat, '-o', output]);
  const bound = await readFile(output);
  sitePlugin = await import('data:text/javascript;base64,' + bound.toString('base64'));
  for (const [host, spoof, expected] of [
    [compat, primary, compat], [primary, compat, primary], [compat, 'outside.invalid', compat],
    [compat + ':443', 'outside.invalid', compat], [primary, 'outside.invalid', primary]
  ]) {
    const [status, data] = await readViaCaddy(site, host, spoof);
    assert.equal(status, 200);
    assert.equal(JSON.parse(data).data.url, 'https://' + expected + '/v1/videos/task_demo_2/content');
  }
  assert.equal(jobs.size, 4);
  console.log('PASS Caddy host selection for the same task, client forwarded host ignored');
} finally {
  if (caddy?.pid && caddy.exitCode === null && caddy.signalCode === null) {
    const exited = once(caddy, 'exit');
    caddy.kill('SIGTERM');
    await exited;
  }
  app.closeAllConnections();
  app.close();
  await rm(temp, {recursive: true, force: true});
}
