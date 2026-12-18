"""QA-only HTTP + read-only PostgreSQL acceptance test. Refuse non-simulator targets."""
import sys,json,subprocess,base64,time,hashlib
from pathlib import Path
import requests
if not __debug__:raise RuntimeError('Tests require assertions')
http=requests.Session()
http.trust_env=False
base=Path(__file__).resolve().parents[1]
cred=json.loads((base/'qa.json').read_text())
HOST='qa.test'
M='muse-video-2.0'
addr=subprocess.check_output(['docker','inspect','-f','{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}','newapi-meta-qa-new-api-1'],text=True).strip()
assert addr.startswith('172.29.83.')
URL='http://'+addr+':3000'
network=json.loads(subprocess.check_output(['docker','network','inspect','newapi-meta-qa_default']))[0]
assert network['Internal']
def db(sql):
 assert sql.startswith('SELECT ')
 s=subprocess.check_output(['docker','compose','exec','-T','db','psql','-U','muse','-d','muse','-Atc',sql],cwd=base,stdin=subprocess.DEVNULL,text=True)
 return s.strip()
assert db("SELECT base_url FROM channels WHERE status=1")=='https://api.meta.ai'
assert db("SELECT version FROM task_plugins WHERE active AND enabled AND key='meta-muse-video'")=='2.0.5'
video_only=':v1.0.0-rc.47@' in subprocess.check_output(['docker','inspect','-f','{{.Config.Image}}','newapi-meta-qa-new-api-1'],text=True)
def balances():
 return tuple(int(i) for i in db('SELECT quota,used_quota FROM users WHERE id=1').split('|'))
def blob(ext):return (base/'tests'/'samples'/('sample.'+ext)).read_bytes()
def file(ext,field='file'):
 return (field,('sample.'+ext,blob(ext),{'png':'image/png','wav':'audio/wav','mp4':'video/mp4'}[ext]))
def data(ext,kind):return 'data:'+kind+';base64,'+base64.b64encode(blob(ext)).decode()
def call(method,path,payload=None,files=None,who='token',headers=None,ok=(200,)):
 h={'Host':HOST,**(headers or {})}
 if who: h['Authorization']='Bearer sk-'+cred[who]
 r=http.request(method,URL+path,headers=h,json=payload if not files else None,data=payload if files else None,files=files,timeout=40,allow_redirects=False)
 assert r.status_code in ok,(method,path.split('/')[1:3],r.status_code,r.text[:170])
 assert cred['token'].encode() not in r.content
 return r
def body(**kw):return dict({'model':M,'prompt':'A sailing ship','duration':4},**kw)
def video(payload,**kw):return call('POST','/v1/videos',payload,**kw)
def get(t,**kw):return call('GET','/v1/videos/'+t,**kw).json()
def download(t,method='GET',**kw):return call(method,'/v1/videos/'+t+'/content',**kw)
def wait(jobs):
 for i in range(150):
  waiting=False
  for name,(t,_,final) in jobs.items():
   j=get(t)
   assert j['id']==t and j['model']==M and 'private-upstream-message' not in str(j) and 'meta.test' not in str(j)
   if j['status'] in ('completed','failed'):
    assert j['status']==final,(name,j)
    if name=='policy':assert j['error']['code']=='content_policy_violation',j
   else:
    assert j['status'] in ('queued','in_progress')
    waiting=True
  if not waiting:return
  time.sleep(4)
 raise TimeoutError("jobs")
assert db("SELECT count(*) FROM tasks WHERE status NOT IN ('SUCCESS','FAILURE')")=='0'
start=int(db('SELECT coalesce(max(id),0) FROM tasks'))
b0=balances()
print('Isolated stack, model, channel and plugin verified')
assert any(x['id']==M for x in call('GET','/v1/models').json()['data'])
assert call('POST','/muse/v1/check',{'model':M}).json()==dict(model=M,listed=True,object='model_check')
files={}
for ext in ['png','wav','mp4']:
 r=call('POST','/muse/v1/files',files=[file(ext)]).json()
 assert r['id'].startswith('task_') and r['bytes']==len(blob(ext)) and r['expires_at']>time.time()
 files[ext]=r['id']
assert balances()==b0
print('Model listing, probe and three file uploads verified at zero charge')
for kwargs in [{'duration':3},{'seconds':'4'},{'ratio':'7:1'},{'bad':1},{'prompt':'@Audio1 missing'},
               {'reference_images':[dict(image_url="http://localhost/x")]},{'reference_videos':[dict(video_id='video_foreign')]},
               {'previous_video':{'video_url':'data:video/mp4;base64,AAAA'}}]:
 video(body(**kwargs),ok=(400,))
video(body(),who=None,ok=(401,403))
video(body(),who='t2',ok=(403,))
video(body(reference_images=[dict(file_id=files['png'])]),who='t2',ok=(400,403,404))
video(body(reference_audios=[dict(file_id=files['png'])]),ok=(400,))
for n in (400,401,429,500):video(body(prompt='qa-'+str(n)),ok=(n,))
assert balances()==b0
print('Malformed, unowned, unauthorized, no-balance and upstream HTTP errors left both balances unchanged')
jobs={}
def add(name,seconds,params=None,uploads=None):
 j=video(params or body(),files=uploads).json()
 assert j['id'].startswith('task_') and j['status']=='queued'
 jobs[name]=(j['id'],seconds,'failed' if name=='policy' else 'completed')
 return j['id']
t=add('plain',4)
download(t,ok=(400,409))
download(t,who='t2',ok=(403,404))
get(t,who='t2',ok=(403,404))
video(body(previous_video=dict(video_id=t)),who='t2',ok=(400,403,404))
add('policy',0,body(prompt='qa-policy'))
add('reconcile',4,body(prompt='qa-different',duration=10))
add('retry',4,body(prompt='qa-poll-retry'))
add('auto-default',10,{'model':M,'prompt':'A snowfall'})
add('multi',4,body(prompt='Mix @Image1 @Image2 and @Audio1'),[file('png','input_reference'),file('png','input_reference'),file('wav','reference_audio')])
add('json',4,body(prompt='Use @Image1 @Audio1',safety_identifier='test_account',reference_images=[dict(image_url=data('png','image/png'))],reference_audios=[dict(audio_url=data('wav','audio/wav'))]))
if video_only:video(body(reference_images=[dict(file_id=files['png'])],reference_audios=[dict(file_id=files['wav'])],reference_videos=[dict(file_id=files['mp4'])],input_video_seconds=4),ok=(400,))
else:add('files',8,body(reference_images=[dict(file_id=files['png'])],reference_audios=[dict(file_id=files['wav'])],reference_videos=[dict(file_id=files['mp4'])],input_video_seconds=4))
add('clip',8,body(previous_video=dict(video_url=data('mp4','video/mp4'))))
if video_only:video(body(reference_videos=[dict(video_url='https://media.example.com/clip.mp4')],input_video_seconds=4),ok=(400,))
else:add('external',8,body(reference_videos=[dict(video_url='https://media.example.com/clip.mp4')],input_video_seconds=4))
if video_only:video(body(input_video_seconds=4),files=[file('mp4','previous_video')],ok=(400,))
else:add('video-part',8,body(input_video_seconds=4),[file('mp4','previous_video')])
print('Submitted',len(jobs),'including retry, policy and billing adjustment')
wait(jobs)
print('First batch settled')
assert get(t)['size']=='1280x720'
assert download(t,'HEAD').headers['Content-Type'].startswith('video/mp4')
rr=download(t,headers={'Range':'bytes=7-262'},ok=(206,))
assert rr.content==blob('mp4')[7:263] and rr.headers['Content-Range']==f"bytes 7-262/{len(blob('mp4'))}"
mp=download(t).content
assert mp==blob('mp4')
print('GET, HEAD and 206 Range match source, SHA-256',hashlib.sha256(mp).hexdigest())
v={'video_id':t}
add('extend',8,body(previous_video=v))
add('edit',8,body(reference_videos=[v]))
add('edit-extend',12,body(reference_videos=[v],previous_video=v))
video(body(previous_video=v,ratio='9:16'),ok=(400,))
video(body(reference_videos=[v]*5,previous_video={'video_url':'https://media.example.com/x.mp4'},input_video_seconds=15),ok=(400,))
wait(jobs)
rows=db(f'SELECT task_id,quota FROM tasks WHERE id>{start}').splitlines()
charged={x.split('|')[0]:int(x.split('|')[1]) for x in rows}
for name,(tid,seconds,status) in jobs.items():
 assert charged[tid]==seconds*40000,(name,charged[tid],seconds)
total=sum(j[1]*40000 for j in jobs.values())
assert sum(charged.values())==total
for _ in range(20):
 b1=balances()
 if b0[0]-b1[0]==total and b1[1]-b0[1]==total:break
 time.sleep(1)
assert b0[0]-b1[0]==total and b1[1]-b0[1]==total,(b0,b1,total)
print('PASS',len(jobs),'video scenarios, including final seconds, refund, edit, continuation and combined billing')
print('Total simulated seconds',total//40000,'quota debit',total,'paid calls 0')
