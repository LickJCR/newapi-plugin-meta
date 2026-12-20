"""Run exclusively on the disposable internal network. DNS aliases are private to Docker."""
import os,ssl,json,time
from http.server import ThreadingHTTPServer
from simulator import API,DIR,KEY
host,model,service='api.meta.ai','muse-video-2.0',API
assert KEY=='fixture-ui-meta-13'
def mark(line):
 with (DIR/'model_access').open('a') as f:f.write(line+'\n')
allids=('muse-spark-1.3','muse-image-2.0',model,'muse-ember-1.0','muse-ember-1.1','muse-image-1.0','muse-spark-1.2','muse-spark-1.1','muse-wonder-1.0','sam-3.1','muse-realtime-voice-1.0','muse-voice-transcribe-1.0')
class Catalog(service):
 def authenticated(self):return self.headers.get('Host')==host and self.auth()
 def do_GET(self):
  if self.path.startswith('/v1/models/'):
   wanted=self.path.split('/')[-1]
   assert wanted in allids
   assert self.authenticated() and self.headers.get('Content-Length','0')=='0'
   mark('GET DETAIL')
   with (DIR/'detail-names').open('a') as f:f.write(wanted+'\n')
   if (DIR/'gap-real').exists():return self.error(404,'not_found')
   if (DIR/'gap-403').exists():return self.error(403,'permission_denied')
   if (DIR/'gap-429').exists():return self.error(429,'rate_limit_exceeded')
   if (DIR/'detail-ok').exists():return self.reply(200,dict(object='model',id=wanted))
   if (DIR/'detail-one').exists() and wanted=='sam-3.1':return self.reply(200,dict(object='model',id=wanted))
   if (DIR/'detail-429').exists():return self.error(429,'rate_limit_exceeded')
   if (DIR/'detail-403').exists():return self.error(403,'permission_denied')
   if (DIR/'detail-wrong').exists():return self.reply(200,dict(object='model',id='unrelated-model'))
   if (DIR/'no-muse').exists() or (DIR/'empty').exists():return self.error(404,'not_found')
   return self.reply(200,dict(object='model',id=wanted))
  if self.path!='/v1/models':
   mark('GET OTHER '+self.path.split('?')[0])
   return super().do_GET()
  if self.headers.get('Content-Length','0')!='0':return self.error(400,'body_not_allowed')
  if self.headers.get('Host')!=host:return self.error(400,'wrong origin')
  if not self.auth():
   mark('DENY')
   return self.error(401,'invalid_api_key')
  mark('GET MODELS '+model)
  items=[dict(id=m,object='model') for m in ('muse-spark-1.3','muse-image-2.0')]
  if not (DIR/'no-muse').exists():items.append(dict(id=model,object='model'))
  if (DIR/'empty').exists():items=[]
  if (DIR/'once').exists():
   (DIR/'once').unlink()
   items=[]
  if (DIR/'busy').exists():return self.error(429,'rate_limit_exceeded')
  if (DIR/'full').exists():
   items.extend(dict(id=m,object='model') for m in ['muse-ember-1.0','muse-ember-1.1','muse-image-1.0','muse-spark-1.2','muse-spark-1.1','muse-wonder-1.0','sam-3.1','muse-realtime-voice-1.0','muse-voice-transcribe-1.0'])
  for flag in ['gap-real','gap-403','gap-429','gap-sam','gap-extra','gap-video']:
   if (DIR/flag).exists():
    skip=model if flag=='gap-video' else 'sam-3.1'
    items=[dict(id=m,object='model') for m in allids if m!=skip]
    if flag=='gap-extra':items.append(dict(id='new-official-id',object='model'))
  if (DIR/'late').exists():
   late=DIR/'late'
   reads=int(late.read_text() or '0')
   late.write_text(str(reads+1))
   if reads>=3:items=[dict(id=m,object='model') for m in allids+('future-model',)]
  catalog=dict(object='list',data=items)
  if (DIR/'partial').exists():
   k=int((DIR/'partial').read_text() or '0')
   catalog['data']=[items[k%len(items)]]
   (DIR/'partial').write_text(str(k+1))
  if (DIR/'denied').exists():return self.error(403,'forbidden')
  if (DIR/'bad').exists():return self.error(401,'invalid_api_key')
  return self.reply(200,catalog)
 def do_POST(self):
  if not self.authenticated():return self.error(401,'invalid_api_key')
  mark('POST '+self.path)
  if self.path in ('/v1/chat/completions','/v1/messages','/v1/responses','/v1/images/generations','/v1/images/edits'):
   n=int(self.headers.get('Content-Length',0))
   assert 0<n<500000
   data=self.rfile.read(n)
   now=int(time.time())
   if b'qa-team-billing' in data:
    return self.reply(402,dict(error=dict(type='billing_error',code='billing_not_configured',message='private-billing-link https://example.invalid/billing/?team_id=fixture')))
   if self.path.startswith('/v1/images/'):
    assert b'muse-image-' in data and b'muse-video-2' not in data
    if self.path.endswith('/edits'):assert b'data:image/png;base64,' in data or b'PNG' in data
    if b'qa-image-task' in data:
     if 'multipart/form-data' in self.headers.get('Content-Type',''):
      assert b'pair' in data and data.count(b'PNG')>=2
     else:
      req=json.loads(data)
      assert req['model'] in ('muse-image-1.0','muse-image-2.0')
      assert not req.get('stream') and req['n'] in (1,2)
      if req['model']=='muse-image-2.0':assert req['response_format']=='b64_json'
      if self.path.endswith('/edits'):
       assert all(i['image_url'].startswith('data:image/png;base64,') for i in req['images'])
       if b'pair' in data:assert len(req['images'])==2
     if b'bad-input' in data:return self.error(400,'invalid_request')
     rows=[] if b'empty' in data else [dict(b64_json='YQ==')]*(2 if b'two' in data else 1)
     return self.reply(200,dict(created=now,data=rows,usage=dict(input_tokens=6,output_tokens=2,total_tokens=8)))
    if b'qa-bridge' in data:
     assert not json.loads(data).get('stream') and 'partial_images' not in json.loads(data)
     return self.reply(200,dict(created=now,data=[dict(b64_json='YQ==')],usage=dict(input_tokens=8,output_tokens=10,total_tokens=18)))
    if b'qa-http-400' in data:return self.error(400,'invalid_request')
    count=2 if b'qa-two' in data else (0 if b'qa-empty' in data else 1)
    return self.reply(200,dict(created=now,data=[dict(b64_json='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')]*count))
   d=json.loads(data)
   if 'qa-identifier' in str(d):assert d.get('safety_identifier')=='qa-identifier'
   if 'qa-input' in str(d):assert d.get('safety_identifier')=='qa-identifier'
   if 'qa-reject' in str(d):return self.error(400,'bad_request')
   if self.path=='/v1/messages':
    assert d['messages'][0]['role']=='user' and d['max_tokens']==30
    message=dict(id='msg_mock',type='message',role='assistant',model=d['model'],content=[dict(type='text',text='mock messages')],stop_reason='end_turn',stop_sequence=None,usage=dict(input_tokens=20,output_tokens=7))
    if not d.get('stream'):return self.reply(200,message)
    self.send_response(200)
    self.send_header('Content-Type','text/event-stream')
    self.end_headers()
    for event in [dict(type='message_start',message=dict(message,content=[],usage=dict(input_tokens=20,output_tokens=0))),
      dict(type='content_block_start',index=0,content_block=dict(type='text',text='')),
      dict(type='content_block_delta',index=0,delta=dict(type='text_delta',text='mock messages')),
      dict(type='content_block_stop',index=0),
      dict(type='message_delta',delta=dict(stop_reason='end_turn',stop_sequence=None),usage=dict(output_tokens=7)),
      dict(type='message_stop')]:
     self.wfile.write(('event: '+event['type']+'\ndata: '+json.dumps(event)+'\n\n').encode())
    return
   if self.path=='/v1/responses' and d.get('input') in ('qa-pages','qa-multi','qa-open'):
    query=dict(type='search',query='q')
    if d['input']=='qa-multi':query['queries']=['q','another']
    actions=[dict(type='open_page'),dict(type='find_in_page')]
    if d['input']!='qa-open':actions.insert(0,query)
    items=[dict(id='web_'+str(i),type='web_search_call',status='completed',action=a) for i,a in enumerate(actions)]
    resp=dict(id='resp_iso',created_at=now,model=d['model'],object='response',status='completed',output=items,usage=dict(input_tokens=400,output_tokens=100,total_tokens=500))
    if not d.get('stream'):return self.reply(200,resp)
    self.send_response(200)
    self.send_header('Content-Type','text/event-stream')
    self.end_headers()
    events=[dict(type='response.output_item.done',item=x,output_index=i) for i,x in enumerate(items)]
    for event in events+[dict(type='response.completed',response=resp)]:
     self.wfile.write(('event: '+event['type']+'\ndata: '+json.dumps(event)+'\n\n').encode())
    return
   if self.path=='/v1/responses' and d.get('stream'):
    if d['model']=='sam-3.1':assert 'boat' in str(d) and 'input_image' in str(d)
    self.send_response(200)
    self.send_header('Content-Type','text/event-stream')
    self.end_headers()
    resp=dict(id='resp_sam',created_at=now,model=d['model'],object='response',status='completed',output=[],usage=dict(input_tokens=23,output_tokens=8,total_tokens=31))
    for event in [dict(type='response.created',response=dict(resp,status='in_progress')),dict(type='response.output_text.delta',delta='<0f>0<|box;x1=0;y1=0;x2=1;y2=1;w=1;h=1|><|mask;x=0;y=0;data=1,1,~fixture|>' if d['model']=='sam-3.1' else 'mock stream'),dict(type='response.completed',response=resp)]:
     self.wfile.write(('event: '+event['type']+'\ndata: '+json.dumps(event)+'\n\n').encode())
    self.wfile.write(b'data: [DONE]\n\n')
    return
   assert d['model'].startswith(('muse-spark-','muse-wonder-','muse-ember-','muse-image-'))
   if self.path=='/v1/responses':
    if d.get('input') in ('qa-images-1','qa-images-2','qa-images-0','qa-search'):
     if d.get('input')=='qa-search':
      items=[dict(id='web_1',type='web_search_call',status='completed',action=dict(type='search',query='qa'))]
     else:
      items=[dict(id='ig_'+str(n),type='image_generation_call',status='completed',result=['YQ==','Yg=='][n]) for n in range(int(d['input'][-1]))]
     return self.reply(200,dict(id='resp_iso',created_at=now,model=d['model'],object='response',status='completed',output=items,usage=dict(input_tokens=400,output_tokens=100,total_tokens=500)))
    return self.reply(200,dict(id='resp_iso',created_at=now,object='response',status='completed',model=d['model'],output=[dict(id='msg_iso',type='message',role='assistant',status='completed',content=[dict(type='output_text',text='mock response',annotations=[])])],usage=dict(input_tokens=23,output_tokens=8,total_tokens=31)))
   response=dict(id='chatcmpl-iso',object='chat.completion',created=now,model=d['model'],choices=[dict(index=0,message=dict(role='assistant',content='mock answer'),finish_reason='stop')],usage=dict(prompt_tokens=20,completion_tokens=7,total_tokens=27))
   if d['messages'][0].get('content') in ('qa-100000','qa-200000','qa-200001'):
    n=int(d['messages'][0]['content'][3:])
    response['usage']=dict(prompt_tokens=n,prompt_tokens_details=dict(cached_tokens=10000),completion_tokens=10000,total_tokens=n+10000)
   if d.get('stream'):
    self.send_response(200)
    self.send_header('Content-Type','text/event-stream')
    self.end_headers()
    for choices,usage in [([dict(index=0,delta=dict(role='assistant',content='mock stream'))],None),([dict(index=0,delta={},finish_reason='stop')],None),([],response['usage'])]:
     self.wfile.write(('data: '+json.dumps(dict(response,object='chat.completion.chunk',choices=choices,usage=usage))+'\n\n').encode())
    self.wfile.write(b'data: [DONE]\n\n')
    return
   return self.reply(200,response)
  return super().do_POST()
 do_HEAD=do_GET
ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain('/ca/cert.pem','/ca/key.pem')
srv=ThreadingHTTPServer(('0.0.0.0',443),Catalog)
srv.socket=ctx.wrap_socket(srv.socket,server_side=True)
srv.serve_forever()
