"""Private, non-generative Meta Model API simulator. Use in the isolated QA network only."""
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from email.parser import BytesParser
from email.policy import default
import os,time,ssl,json,re,secrets,threading,hashlib,signal,sys
from pathlib import Path
KEY=os.environ['MOCK_KEY']
assert KEY.startswith('mock-') or (os.getenv('QA_SIDE') and KEY.startswith('fixture-ui-'))
M='muse-video-2.0'
DIR=Path('/state')
MOVIE=Path('/app/samples/sample.mp4').read_bytes()
LOCK=threading.Lock()
SIZES=dict(zip(['16:9','9:16','1:1','4:3','3:4','21:9'],['1280x720','720x1280','720x720','960x720','720x960','1680x720']))
def now():return int(time.time())
def put(d):
 p=DIR/d['id']
 tmp=p.with_suffix('.part')
 tmp.write_text(json.dumps(d))
 tmp.replace(p)
def get(k):
 if not re.fullmatch(r'(video|file)_[a-f0-9]{20}',k):return {}
 p=DIR/k
 return json.loads(p.read_text()) if p.is_file() else {}
def verify(d):
 assert set(d)<=set('model prompt ratio resolution duration reference_images reference_audios reference_videos previous_video safety_identifier moderation'.split())
 assert d['model']==M and 1<=len(d['prompt'].strip())<=32000
 assert type(d['duration']) is int and 4<=d['duration']<=30
 assert d['ratio'] in SIZES and d['resolution']=='720p'
 assert d.get('moderation','auto') in ('low','auto')
 assert 1<=len(d.get('safety_identifier','-'))<=64
 kinds=[]
 for t,n in [('image',20),('video',5),('audio',5)]:
  refs=d.get('reference_'+t+'s',[])
  assert isinstance(refs,list) and len(refs)<=n
  if t=='video' and 'previous_video' in d:refs=refs+[d['previous_video']]
  for item in refs:
   ((k,v),)=item.items()
   if k=='file_id':assert get(v).get('object')=='file'
   elif k=='video_id':assert t=='video' and get(v).get('status')=='completed'
   else:assert k==t+'_url' and (v.startswith(('https://','http://')) or v.startswith('data:'+t+'/') and ';base64,' in v)
   kinds.append(k)
 print('Verified schema',d['duration'],d['ratio'],kinds,flush=True)
class API(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def reply(self,status,body,headers={}):
  vid=isinstance(body,bytes)
  raw=body if vid else json.dumps(body).encode()
  self.send_response(status)
  self.send_header('Content-Type','video/mp4' if vid else 'application/json')
  self.send_header('Content-Length',str(len(raw)))
  for k,v in headers.items():self.send_header(k,v)
  self.end_headers()
  if self.command!='HEAD':self.wfile.write(raw)
 def error(self,status,code):
  self.reply(status,dict(error=dict(type='invalid_request_error',code=code,message='Simulator '+code,retryable=status>=429)))
 def auth(self):
  h=self.headers.get('Authorization','')
  return secrets.compare_digest(h,'Bearer '+KEY) or ((DIR/'rotation').exists() and secrets.compare_digest(h,'Bearer '+KEY+'-next'))
 def do_POST(self):
  if not self.auth():return self.error(401,'invalid_api_key')
  try:
   size=int(self.headers['Content-Length'])
   assert 0<size<=140*1024**2
   raw=self.rfile.read(size)
   ct=self.headers.get('Content-Type','')
   if self.path=='/v1/files':
    assert ct.startswith('multipart/form-data')
    msg=BytesParser(policy=default).parsebytes(b'Content-Type: '+ct.encode()+b'\r\n\r\n'+raw)
    parts={p.get_param('name',header='content-disposition'):p for p in msg.iter_parts()}
    assert parts['purpose'].get_content().strip()=='user_data'
    assert parts['expires_after[anchor]'].get_content().strip()=='created_at'
    seconds=int(parts['expires_after[seconds]'].get_content().strip())
    assert seconds==86400
    f=parts['file']
    sz=len(f.get_payload(decode=True))
    assert sz>0 and f.get_filename()
    data=dict(id='file_'+secrets.token_hex(10),object='file',purpose='user_data',filename=f.get_filename(),bytes=sz,created_at=now(),expires_at=now()+seconds)
    put(data)
    return self.reply(200,data)
   if self.path!='/v1/videos':return self.error(404,'not_found')
   assert ct.startswith('application/json')
   d=json.loads(raw)
   verify(d)
   mode=d['prompt'] if d['prompt'] in ['qa-policy','qa-400','qa-429','qa-500','qa-slow','qa-different','qa-401','qa-poll-retry'] else 'normal'
   if mode[3:].isdigit():return self.error(int(mode[3:]),'simulated_error')
   if d['prompt'] in ('usage-lower','usage-higher','usage-zero','usage-invalid',
                      'usage-only','usage-text','usage-keep','usage-failure'):
    mode=d['prompt']
   if d['prompt'].startswith('https-'):
    mode=d['prompt']
    clips=d.get('reference_videos',[])+([d['previous_video']] if 'previous_video' in d else [])
    assert any(x.get("video_url","").startswith(("https://","http://")) for x in clips)
    if mode.startswith("https-plain-"):
     assert clips[0]["video_url"]=="http://media.example.org:80/test.mp4?a=1&sig=A%2B%2F%3D"
     assert d["reference_images"]==[{"image_url":"http://media.example.org/still.png"}]
     assert d["reference_audios"]==[{"audio_url":"http://media.example.org/input.wav"}]
    if mode=='https-signed':assert clips[0]['video_url'].endswith('?a=1&sig=A%2B%2F%3D')
    if mode=='https-rejected':return self.error(400,'invalid_request')
    if mode=='https-billing-rejected':
     return self.reply(402,dict(error=dict(type='billing_error',code='billing_not_configured',message='private-upstream-billing-message')))
    if mode=='https-policy-rejected':
     return self.reply(400,dict(error=dict(code='content_policy_violation',message='private-upstream-message')))
   data=dict(id='video_'+secrets.token_hex(10),object='video',type='video',model=M,seconds=str(d['duration']),size=SIZES[d['ratio']],created_at=now(),status='queued')
   if (DIR/'rotation').exists():
    (DIR/(data['id']+'.owner')).write_text('next' if self.headers['Authorization'].endswith('-next') else 'original')
   put(dict(data,mode=mode,polls=0))
   return self.reply(200,data)
  except Exception as e:
   print('Rejected',type(e).__name__,e.__traceback__.tb_lineno)
   return self.error(400,'invalid_request')
 def do_GET(self):
  if not self.auth():return self.error(401,'invalid_api_key')
  if self.path=='/v1/models':return self.reply(200,dict(object='list',data=[dict(id=M,object='model',owned_by='meta')]))
  mat=re.fullmatch(r'/v1/videos/(video_[a-f0-9]{20})(/content)?',self.path)
  if not mat:return self.error(404,'not_found')
  with LOCK:
   if (DIR/'rotation').exists():
    owner=(DIR/(mat[1]+'.owner')).read_text()
    if (owner=='next')!=self.headers['Authorization'].endswith('-next'):
     (DIR/'credential-mismatch').touch()
     return self.error(403,'wrong credential')
   d=get(mat[1])
   if not d:return self.error(404,'not_found')
   if not mat[2]:
    d['polls']+=1
    if d['mode']=='qa-poll-retry' and d['polls']==1:
     put(d)
     return self.error(503,'server_error')
    hold=(d['mode'].startswith('usage-') and (DIR/'hold-usage').exists()) or (
      d['mode'].startswith('https-') and (DIR/'hold-external').exists())
    if hold or d['polls']<(4 if d['mode']=='qa-slow' else 2):d['status']='in_progress'
    else:
     d.setdefault('completed_at',now())
     if d['mode'] in ('qa-policy','usage-failure','https-policy'):
      d.update(status='failed',error=dict(code='content_policy_violation',message='private-upstream-message',retryable=False,block_reasons=[dict(rule='known_entity',content_type='known_character',debug='private-upstream-message')]))
      if d['mode']=='usage-failure':d['usage']={'output_video_seconds':10,'input_video_seconds':4}
     else:
      d['status']='completed'
      if d['mode'].startswith('https-'):
       mode=d['mode']
       d['prompt']=mode
       d['data']=dict(url='https://meta.test/private-upstream-message')
       if mode!='https-missing' and (mode!='https-late' or d['polls']>=3):
        inp={'https-high':30,'https-boundary':30,'https-multi':12,'https-fraction':5.25,'https-invalid':31}.get(mode,4)
        d['usage']=dict(output_video_seconds=5 if mode=='https-high' else 4,input_video_seconds=inp)
      if d['mode']=='qa-different':d['seconds']='4'
      if d['mode'].startswith('usage-'):
       measures={
        'usage-lower':(4,2.5), 'usage-higher':(6,4.5), 'usage-zero':(4,0),
        'usage-invalid':(False,-1), 'usage-only':('5','0'), 'usage-text':(4,0),
        'usage-keep':(0,0)
       }
       out,inp=measures[d['mode']]
       if d['mode'] in ('usage-only','usage-keep'):d.pop('seconds',None)
       d['usage']=dict(output_video_seconds=out,input_video_seconds=inp,input_images=0,
                       cost=400,quota=777,other='private-upstream-message')
    put(d)
    return self.reply(200,{k:v for k,v in d.items() if k not in ('mode','polls')})
  if d['status']!='completed':return self.error(409,'video_not_ready')
  if (DIR/'ignore-video-range').exists():return self.reply(200,MOVIE)
  h={'Accept-Ranges':'bytes','ETag':'"'+hashlib.sha256(MOVIE).hexdigest()+'"'}
  if 'Range' in self.headers:
   m=re.fullmatch(r'bytes=(\d+)-(\d*)',self.headers['Range'])
   if not m:return self.reply(416,b'')
   i,j=int(m[1]),min(len(MOVIE)-1,int(m[2] or len(MOVIE)-1))
   if i>j:return self.reply(416,b'')
   h['Content-Range']=f'bytes {i}-{j}/{len(MOVIE)}'
   return self.reply(206,MOVIE[i:j+1],h)
  self.reply(200,MOVIE,h)
 do_HEAD=do_GET
if __name__=='__main__':
 signal.signal(signal.SIGTERM,lambda *args:sys.exit(0))
 ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
 ctx.load_cert_chain('/ca/cert.pem','/ca/key.pem')
 srv=ThreadingHTTPServer(('0.0.0.0',443),API)
 srv.socket=ctx.wrap_socket(srv.socket,server_side=True)
 srv.serve_forever()
