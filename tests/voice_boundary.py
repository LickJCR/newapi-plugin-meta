"""Deliberately enable the complete catalog ONLY in the disposable no-egress network."""
from catalog_helpers import *
assert UI and sql('SELECT version FROM task_plugins WHERE active')==V
login()
v=['muse-voice-transcribe-1.0','muse-realtime-voice-1.0']
original=sql("SELECT models FROM channels WHERE id=1")
assert len(original.split(','))==10
flag=ROOT/'state-meta'/'full'
flag.touch()
try: found=api('GET','channel/fetch_models/1')
finally: flag.unlink()
assert len(found)==12 and set(found)==set(original.split(',')+v)
assert sql('SELECT models FROM channels WHERE id=1')==original
# Give a non-zero price to both on this simulator to rule out a missing price
# as the reason for rejecting them.
for name in v: price(name,dict(ModelPrice=0.01))
api('PUT','channel/',{'id':1,'models':','.join(found)})
time.sleep(7)
assert set(sql("SELECT models FROM channels WHERE id=1").split(','))==set(found)
assert set(x['id'] for x in client('GET','/v1/models',user='multi').json()['data'])==set(found)
f=ROOT/'state-meta'/'model_access'
mark=f.read_bytes()
b=balance()
n=sql('SELECT count(*) FROM tasks')
denied=(400,401,403,404,405,415,500,501,502,503)
for name in v:
 for path,data in [('chat/completions',dict(chatreq(),model=name)),('responses',dict(model=name,input='hello')),('videos',dict(model=name,prompt='hello',duration=4))]:
  r=client('POST','/v1/'+path,data,user='multi',expected=denied)
  print('unavailable',name,path,r.status_code)
for path in ('/v1/asr/transcribe','/v1/audio/transcriptions'):
 cfg=dict(model=v[0],audioEncoding='WAV')
 media=(ROOT/'tests'/'samples'/'sample.wav').read_bytes()
 files={'request':(None,json.dumps(cfg),'application/json'),'audio':('a.wav',media,'audio/wav')} if path.startswith('/v1/asr/') else {'model':(None,v[0]),'file':('a.wav',media,'audio/wav')}
 r=session.post(URL+path,files=files,headers={'Host':'qa.test','Authorization':'Bearer sk-'+creds['multi']},timeout=10)
 print('unavailable',path,r.status_code)
 assert r.status_code in denied
for path in ('/v1/asr/realtime','/v1/voice/realtime','/v1/realtime?model='+v[1]):
 r=client('GET',path,expected=denied,user='multi')
 print('unavailable HTTP route',path,r.status_code)
time.sleep(1)
assert f.read_bytes()==mark and b==balance() and n==sql('SELECT count(*) FROM tasks')
assert sql("SELECT coalesce(sum(quota),0) FROM logs WHERE model_name in ('"+v[0]+"','"+v[1]+"')")=='0'
api('PUT','channel/',{'id':1,'models':original})
assert sql('SELECT models FROM channels WHERE id=1')==original
print('PASS 12 listed, selected and saved, both voice names priced for negative tests, 11 rejections, no simulator call, no task, no debit. Restored ten.')
