"""Run after setting up a fresh isolated discovery stack, before creating any channels."""
from catalog_helpers import *
assert UI and not sql('SELECT id FROM channels')
login()
setup_channels()
token_all()
diag='muse-catalog-check'
e=api('GET','option/model_pricing?model='+diag)['entries'][0]
if e['configured'].get('ModelPrice')!=0:price(diag,dict(ModelPrice=0.0))
print('configured',api('GET','option/model_pricing?model='+diag)['entries'][0]['configured'])
saved=sql("SELECT (to_jsonb(c)-'test_model')::text FROM channels c WHERE id=1")
if sql("SELECT test_model FROM channels WHERE id=1")!=diag:api('PUT','channel/',dict(id=1,test_model=diag))
assert saved==sql("SELECT (to_jsonb(c)-'test_model')::text FROM channels c WHERE id=1")
print(sql('SELECT id,test_model,models,status FROM channels ORDER BY id'))
names=['muse-spark-1.3','muse-image-2.0']
def checktest():
 r=session.get(URL+'/api/channel/test/1',headers={'Host':'qa.test','Origin':'https://qa.test','X-Forwarded-Proto':'https'},timeout=25)
 d=r.json()
 if not d['success']:print('expected rejection',str(d.get('message',''))[:125])
 return d['success']
def catalog():
 try:return api('GET','channel/fetch_models/1')
 except ValueError as e:
  print('expected failure',str(e)[:140])
  return None
b=balance()
n=sql('SELECT count(*) FROM tasks')
start=ROOT/'state-meta'
def hits():return (start/'model_access').read_text().splitlines() if (start/'model_access').exists() else []
for flag,fn,expected,calls in [
 ('full',catalog,12,1),('partial',catalog,12,13),('once',catalog,12,13),('once',checktest,True,2),('no-muse',catalog,2,15),('no-muse',checktest,False,3),('empty',checktest,False,3),('busy',catalog,None,1),('denied',catalog,None,1),('bad',catalog,None,1),('busy',checktest,False,1),('',checktest,True,1)]:
 p=start/flag
 h=len(hits())
 if flag:p.touch()
 try:
  r=fn()
  if type(r)==list:
   assert diag not in r and (M in r)==(flag!='no-muse') and set(names)<=set(r)
   r=len(r)
  print(flag or 'normal',fn.__name__,r,'GET',len(hits())-h,flush=True)
  observed=hits()[h:]
  assert r==expected and len(observed)==calls,(expected,calls)
  if fn==catalog and flag in ('partial','once','no-muse'):
   det=10 if flag=='no-muse' else 9
   assert observed.count('GET DETAIL')==det and observed.count('GET MODELS '+M)==calls-det
  else:assert observed==['GET DETAIL' if fn==checktest and i==1 else 'GET MODELS '+M for i in range(calls)]
 finally:
  if flag:p.unlink(missing_ok=True)
# Twice-identical nonempty partial list. Never trust counts or insert static names.
for flag,total,miss in [('gap-sam',12,'sam-3.1'),('gap-video',12,M),('gap-extra',13,'sam-3.1'),('gap-real',11,'sam-3.1'),('gap-403',0,'sam-3.1'),('gap-429',0,'sam-3.1')]:
 p=start/flag
 p.touch()
 f=start/'detail-names'
 before=len(f.read_text().splitlines())
 h=len(hits())
 try:
  found=catalog()
  observed=hits()[h:]
  assert len(found or [])==total and (total>0 or found is None)
  assert observed[:3]==['GET MODELS '+M,'GET MODELS '+M,'GET DETAIL']
  assert f.read_text().splitlines()[before:]==[miss]
  if total==11:assert miss not in found
  elif total>0:assert miss in found and ('new-official-id' in found)==(total==13)
  if flag=='gap-sam':
   assert set(api('POST','channel/fetch_models',dict(type=61,task_plugin_key=K,base_url='https://api.meta.ai',key='fixture-ui-meta-13')))==set(found)
  print('GAP',flag,total,'IDs, GETs',len(observed),'detail',miss,flush=True)
 finally:p.unlink()
# Empty pages must never manufacture models. Verify both rc.53 management routes,
# in particular 404 followed by a list and a success followed by all 404s.
empty=start/'empty'
empty.touch()
try:
 for mode,count,requests_count in [('detail-ok',12,17), ('late',13,6), ('detail-one',1,18),
                                  ('detail-wrong',0,4),('detail-403',0,4),('detail-429',0,4),('',0,18)]:
  p=start/mode
  if mode:p.touch()
  h=len(hits())
  try:
   found=catalog()
   assert len(found or [])==count and (count>0 or found is None),found
   if mode=='late':assert 'future-model' in found
   if mode=='detail-one':assert found==['sam-3.1']
   observed=hits()[h:]
   print('RECOVERY',mode or 'none',count,'IDs, GETs',len(observed),flush=True)
   assert len(observed)==requests_count and observed[:3]==['GET MODELS '+M]*3 and 'GET DETAIL' in observed
   assert all(row in ('GET DETAIL','GET MODELS '+M) for row in observed)
   if mode=='detail-ok':
    payload=dict(type=61,task_plugin_key=K,base_url='https://api.meta.ai',key='fixture-ui-meta-13')
    assert set(api('POST','channel/fetch_models',payload))==set(found)
  finally:
   if mode:p.unlink(missing_ok=True)
finally:empty.unlink()
assert sql("SELECT models FROM channels WHERE id=1")==M
assert n==sql('SELECT count(*) FROM tasks') and b==balance()
assert sql("SELECT coalesce(sum(quota),0) FROM logs WHERE model_name='muse-catalog-check'")=='0'
assert not sql("SELECT channel_id FROM abilities WHERE model='muse-catalog-check'")
print('PASS native channel test and admin fetch: no POST, no task, no exposure, no charges')

assert UI and sql('SELECT version FROM task_plugins WHERE active')==V
textmodels=[chat,'muse-spark-1.2','muse-spark-1.1','muse-ember-1.1','muse-ember-1.0','muse-wonder-1.0']
images=[image,'muse-image-1.0']
sam='sam-3.1'
visible=textmodels+images+[sam,M]
for name in textmodels+[sam]:
 price(name,dict(ModelRatio=1.0,CompletionRatio=2.0))
for name in images:price(name,dict(ModelPrice=0.02))
api('PUT','channel/',{'id':1,'models':','.join(visible)})
time.sleep(6)
assert set(x['id'] for x in client('GET','/v1/models',user='multi').json()['data'])==set(visible)
assert [x['id'] for x in client('GET','/v1/models').json()['data']]==[M]
def call(path,d,expect,cost):
 b=balance()
 r=client('POST','/v1/'+path,d,user='multi',expected=range(200,600))
 assert r.status_code==200 and expect in r.text,(path,r.status_code,r.text[:175])
 for _ in range(12):
  a=balance()
  if a==(b[0]-cost,b[1]+cost,b[2]-cost,b[3]+cost):break
  time.sleep(.2)
 print('QA',d['model'],path,'HTTP',r.status_code,'quota',b[0]-a[0],flush=True)
 assert a==(b[0]-cost,b[1]+cost,b[2]-cost,b[3]+cost),(path,a,b,cost)
for name in textmodels:
 call('messages',dict(chatreq(),model=name),'mock messages',34)
 call('messages',dict(chatreq(),model=name,stream=True),'mock messages',34)
 call('chat/completions',dict(chatreq(),model=name),'mock answer',34)
 call('chat/completions',dict(chatreq(),model=name,stream=True,stream_options={'include_usage':True}),'mock stream',34)
 call('responses',dict(model=name,input='qa-input',safety_identifier='qa-identifier'),'mock response',39)
 call('responses',dict(model=name,input='Hi',stream=True),'mock stream',39)
call('responses',dict(model=images[1],input='make art'),'mock response',10000)
for name in images:
 call('images/generations',dict(imreq(),model=name),'b64_json',10000)
 call('images/edits',dict(model=name,prompt='Edit',images=[dict(image_url='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')]),'b64_json',10000)
call('responses',dict(model=sam,input=[dict(type='message',role='user',content=[dict(type='input_text',text='boat'),dict(type='input_image',image_url='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')])],stream=True),'<|mask;',39)
b=balance()
for name in (M,image,'muse-catalog-check'):
 r=client('POST','/v1/chat/completions',dict(chatreq(),model=name),user='multi',expected=(400,403,404,503))
 print('wrong endpoint or hidden model rejected',name,r.status_code)
assert b==balance()
for path,payload in [('responses',dict(model=chat,input='hi',previous_response_id='other')),('images/edits',dict(model=image,prompt='Edit',images=[dict(file_id='private_id')]))]:
 h=len(hits())
 client('POST','/v1/'+path,payload,user='multi',expected=(400,403,500))
 assert h==len(hits()) and balance()==b
client('POST','/v1/responses',dict(model=chat,input='qa-reject'),user='multi',expected=(400,))
assert balance()==b
print('PASS private project handles blocked, upstream rejection at zero charge')
print('PASS separate user model limits and same-channel billing')
b=balance()
j=client('POST','/v1/videos',dict(model=M,duration=4,ratio='9:16',prompt='a boat at sunrise'),user='multi').json()
assert j['model']==M
print('video submitted',j['status'])
for i in range(60):
 v=fetch(j['id'],user='multi')
 if v['status']=='completed':break
 assert v['status'] in ('in_progress','queued'),v['status']
 time.sleep(2)
assert v['status']=='completed'
assert download(j['id'],user='multi').content==(ROOT/'tests'/'samples'/'sample.mp4').read_bytes()
for _ in range(12):
 final=balance()
 if final==(b[0]-160000,b[1]+160000,b[2]-160000,b[3]+160000):break
 time.sleep(1)
assert final==(b[0]-160000,b[1]+160000,b[2]-160000,b[3]+160000),(b,final)
print("PASS same channel same site token video",v['status'],'4 seconds charged 160000, download exact')
print(sql("SELECT model_name,channel_id,quota,prompt_tokens,completion_tokens FROM logs WHERE type=2 ORDER BY id DESC LIMIT 7"))
