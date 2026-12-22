// Exercise the exact upload with different v1 globals. Never call a real upstream.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';

const source = await readFile(new URL('../plugin.js', import.meta.url));
const url = 'data:text/javascript;base64,' + source.toString('base64');
const forbid = () => assert.fail('No I/O or request-only helper at registration');
const old = {hasCapability: () => false};
const task = {...old, fetch: forbid};
const current = {...task, attachments: forbid, paramOverride: forbid, media: forbid, mediaText: forbid};
const guarded = helpers => Object.defineProperties({...helpers}, {
  attachments: {get: forbid}, paramOverride: {get: forbid},
});
const profiles = [
  ['no host metadata', undefined, 'video'],
  ['legacy', old, 'video'],
  ['legacy strict', {hasCapability: () => { throw Error('unknown capability'); }}, 'video'],
  ['json order', {hasCapability: key => key === 'json-order@1'}, 'images'],
  ['duration', {hasCapability: key => key === 'duration-auto@1'}, 'images'],
  ['task', task, 'images'],
  ['no attachments', {...current, attachments: undefined}, 'provider'],
  ['no override', {...current, paramOverride: undefined}, 'provider'],
  ['no helpers', {...current, attachments: undefined, paramOverride: undefined}, 'provider'],
  ['guarded provider', guarded(current), 'provider'],
  ['guarded tasks', guarded(task), 'images'],
  ['guarded video', guarded(old), 'video'],
  ['partial backport', {...old, media: forbid}, 'images'],
  ['provider', current, 'provider'],
];
const model = 'muse-video-2.0';
const images = ['muse-image-2.0','muse-image-1.0'];
const original = globalThis.utils;
try {
  for (const [name, utils, expected] of profiles) {
    globalThis.utils = utils;
    // A different URL fragment resets the module instance. Source bytes are identical.
    const p = await import(url + '#' + encodeURIComponent(name));
    const provider = expected === 'provider';
    const tasks = expected === 'images';
    assert.equal(p.meta.key, 'meta-muse-video', name);
    assert.equal(p.meta.version, '2.3.13', name);
    assert.deepEqual(p.meta.models, tasks ? [model, ...images] : [model], name);
    assert.equal(p.meta.relay?.length ?? 0, provider ? 7 : 0, name);
    assert.equal(!!p.meta.channelConfig, provider, name);
    assert.equal(!!p.protocols.openai_image, tasks, name);
    assert.equal(!!p.protocols.openai_video, true, name);
    assert.equal(!!p.meta.usageProfiles, tasks, name);
    assert.equal(p.meta.routes.some(r => 'upstreamError' in r), false, name);
    for (const hook of ['prepareRequest','convertRequest','convertResponse','convertStreamEvent']) {
      assert.equal(typeof p[hook], provider ? 'function' : 'undefined', name);
    }
    if (tasks) for (const id of images) {
      const result = p.protocols.openai_image.decodeRequest({
        model:id, operation:'generate', body:{kind:'json',value:{model:id,prompt:'A blue cup'}},
      });
      assert.deepEqual(p.extractUsage({...result}), {image_count:1}, name);
    }
    console.log('PASS',name,expected);
  }
} finally {
  if (original === undefined) delete globalThis.utils;
  else globalThis.utils = original;
}
console.log('SHA256',createHash('sha256').update(source).digest('hex'));

// Throw on every probe. Even reading a property is forbidden in manual mode.
const forced = async value=>{
  const body=source.toString().replace('const RUN_MODE = "auto";','const RUN_MODE = '+JSON.stringify(value)+';');
  return import('data:text/javascript;base64,'+Buffer.from(body).toString('base64'));
};
try {
  let reads=0;
  globalThis.utils=new Proxy({}, {get(){reads++; throw Error('unexpected host probe')}});
  for(const m of ['images','video','provider']) {
    const p=await forced(m);
    assert.equal(p.meta.version,'2.3.13-'+m+'.1');
    assert.match(p.meta.description.zh,/^手动指定为/);
    assert.equal(p.meta.key,'meta-muse-video');
    assert.equal(p.meta.relay?.length??0,m==='provider'?7:0);
    assert.equal(!!p.protocols.openai_image,m==='images');
    assert.ok(p.protocols.openai_video);
    if(m==='images') for(const model of ['muse-image-1.0','muse-image-2.0']) {
      for(const operation of ['generate','edit']) {
        const value={model,prompt:'test'};
        if(operation==='edit') value.image='data:image/png;base64,YQ==';
        const result=p.protocols.openai_image.decodeRequest({operation,model,body:{kind:'json',value}});
        assert.equal(result.requestBody.response_format,'b64_json');
        assert.deepEqual(p.extractUsage({...result}),{image_count:1});
      }
    }
    assert.equal(reads,0);
    console.log('PASS forced',m,'zero probes');
  }
  for(const bad of ['image','auto ','',null,0,{},['auto']]) await assert.rejects(forced(bad),/RUN_MODE/);
  assert.equal(reads,0);
} finally {
  if (original === undefined) delete globalThis.utils;
  else globalThis.utils=original;
}
