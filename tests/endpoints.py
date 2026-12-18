from catalog_helpers import *
assert UI and sql('SELECT version FROM task_plugins WHERE active')==V
login()
if 'multi' not in creds:token_all()
test=ROOT/'state-meta'/'full'
test.touch()
try:
 body=dict(type=61,task_plugin_key=K,base_url='https://api.meta.ai',key='fixture-ui-meta-13')
 def preview(**patch):return api('POST','channel/fetch_models',{**body,**patch})
 assert len(preview())==12
 assert set(preview())==set(api('GET','channel/fetch_models/1'))
 for patch in (dict(base_url='https://api.meta.ai.invalid'),dict(base_url='https://api.apimart.ai'),dict(base_url='https://api.beatapi.io'),dict(key='wrong')):
  try:preview(**patch)
  except ValueError:continue
  raise AssertionError('Unexpected preview')
 print('PASS saved channel and original unsaved channel preview return 12 names, bad key and other origins rejected')
finally:test.unlink()
f=ROOT/'state-meta'/'model_access'
h=len(f.read_text().splitlines())
for met,p in (('GET','/v1/videos'),('GET','/v1/files'),('POST','/v1/files'),('GET','/v1/asr/realtime'),('GET','/v1/voice/realtime'),('GET','/v1/realtime?model=muse-realtime-voice-1.0')):
 r=session.request(met,URL+p,headers={'Host':'qa.test','Authorization':'Bearer sk-'+creds['multi']},timeout=8)
 print(met,p,r.status_code, 'forwarded',len(f.read_text().splitlines())-h,r.headers.get('Content-Type','-')[:42])
 assert r.status_code!=101
assert h==len(f.read_text().splitlines())
