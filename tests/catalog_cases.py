"""Pinned rc.53 CLI fixtures, including negative origin, catalog, relay and conversion cases."""
from pathlib import Path
import json
cases=[]
root='https://api.meta.ai'
m='muse-video-2.0'
probe='muse-catalog-check'
chat='/v1/chat/completions'
modelpath='/v1/models'
def add(name,hook,ctx,x,answer):
 cases.append(dict(name=name,hook=hook,args=[ctx,x],**{('expectedError' if isinstance(answer,str) else 'expected'):answer}))
def sign(base,path,verb='GET',key='fixture-key'):
 return dict(method=verb,url=base+path,headers={'Authorization':'Bearer '+key})
ctx=dict(apiKey='fixture-key',baseUrl=root)
for base in ['http://api.meta.ai','https://api.meta.ai:444','https://api.meta.ai.evil.org','https://api.meta.ai@other.net','https://api.meta.ai/v1','https://api.apimart.ai','https://api.beatapi.io','https://media.example.com','http://localhost:8080','https://127.0.0.1','']:
 add('reject base '+base,'signRequest',dict(ctx,baseUrl=base),sign(base,modelpath),'origin')
 if base:
  add('mismatched target '+base,'signRequest',ctx,sign(base,modelpath),'Unexpected')
 add('reject task origin '+base,'buildSubmitRequest',dict(ctx,baseUrl=base,model=m),None,'origin')
for path in [chat,'/v1/messages','/v1/responses','/v1/images/generations','/v1/images/edits','/v1/videos','/v1/files']:
 add('official path '+path,'signRequest',ctx,sign(root,path,'POST'),{})
 add('credential mismatch '+path,'signRequest',ctx,sign(root,path,'POST','replacement'),'authorization')
for path in [modelpath,modelpath+'/'+m,'/v1/videos/vid','/v1/videos/vid/content']:
 add('safe read '+path,'signRequest',ctx,sign(root,path),{})
for path in ['/v1/models/../../v1/models','/v1/models?k=x','/v1/unknown','/v1/models/unknown','/v1/videos/../../files','/v1/asr/realtime','/v1/voice/realtime']:
 add('unsafe path '+path,'signRequest',ctx,sign(root,path),'Unexpected')
add('no transcription relay','signRequest',ctx,sign(root,'/v1/asr/transcribe','POST'),'Unexpected')
for voice in ['muse-voice-transcribe-1.0','muse-realtime-voice-1.0']:
 add('no voice through video '+voice,'buildSubmitRequest',dict(ctx,model=voice),None,'Unexpected')
for state in [dict(keyTag='wrong'),dict(protocol='other'),dict(root='https://media.example.com')]:
 add('task isolation '+str(state),'buildQueryRequest',dict(ctx,state=state,taskId='vid'),None,'')
def rows(ids):return [dict(object='model',id=k) for k in ids]
def response(ids):return dict(status=200,body=json.dumps(dict(object='list',data=rows(ids))))
def result(ids):return dict(body=dict(object='list',data=rows(ids)))
def again(num,ids,ms):return dict(next=dict(method='GET',path=modelpath,delayMs=ms),state=dict(reads=num,ids=ids))
def error(code,s):return dict(error=dict(status=code,message=s))
cat=dict(ctx,path=modelpath)
# All state is request-local. Use a fixed future deadline for deterministic hook fixtures.
deadline=4102444800000
def rec(n,ids=[],until=deadline):
 return dict(recovery=n,ids=ids,until=until)
def step(name,n,ids=[],until=deadline):
 return dict(next=dict(method='GET',path=modelpath+('/'+name if name else ''),delayMs=80 if name else 500),state=rec(n,ids,until))
def detail(name):return dict(status=200,body=json.dumps(dict(object='model',id=name)))
all12=[m,'muse-spark-1.3','muse-spark-1.2','muse-spark-1.1','muse-ember-1.0','muse-ember-1.1','muse-wonder-1.0','muse-image-1.0','muse-image-2.0','sam-3.1','muse-voice-transcribe-1.0','muse-realtime-voice-1.0']
full=all12+['future-name']
want=[m,'sam-3.1']
for n,(prev,seen,expected) in enumerate([
 ({},want,again(1,want,350)),({},[],again(1,[],450)),({'reads':1,'ids':[]},[],again(2,[],1000)),
 ({'reads':1,'ids':want,'until':deadline},list(reversed(want)),step(all12[1],2,list(reversed(want)))),
 ({'reads':1,'ids':want},['other'],again(2,['other']+want,1000)),
 ({'reads':2,'ids':want,'until':deadline},['other'],step(all12[1],2,['other']+want)),
 ({'reads':2,'ids':want,'until':deadline},[],step(all12[1],2,want)),
 ({'recovery':15,'ids':[]},[],error(502,'Meta 目录为空，单模型查询也未确认可见型号。请稍后重试，若持续为空请核对团队及权限。已保存渠道不受影响。')),
 ({'reads':2,'ids':[]},['not-video'],result(['not-video'])),
 ({'reads':2,'ids':[],'until':deadline},[m,' a ','a','b,c','re:foo','*','__proto__','constructor',probe,None],step(all12[1],2,[m,'a']))]):
 add('directory '+str(n),'convertResponse',dict(cat,state=prev),response(seen),expected)
for status,msg in [(401,'上游拒绝读取模型目录，请检查已保存的密钥和权限。'),(403,'上游拒绝读取模型目录，请检查已保存的密钥和权限。'),(429,'上游限制了模型目录的请求频率，请稍后重试。')]:
 add('do not retry or fall back '+str(status),'convertResponse',dict(cat,state=dict(reads=1,ids=want)),dict(status=status,body='{}'),error(status,msg))
for name,previous,reply,expected in [
 ('fast path',{},response(full),result(full)),
 ('missing last',dict(reads=1,ids=all12[:-1],until=deadline),response(all12[:-1]),step(all12[-1],14,all12[:-1])),
 ('close last gap',rec(14,all12[:-1]),detail(all12[-1]),result(all12)),
 ('late 404 keeps partial',rec(14,all12[:-1]),dict(status=404,body='{}'),step('',15,all12[:-1])),
 ('final list empty keeps partial',rec(15,all12[:-1]),response([]),result(all12[:-1])),
 ('mixed future',dict(reads=2,ids=['future-name'],until=deadline),response(all12[1:]),step(m,1,all12[1:]+['future-name'])),
 ('full via union',dict(reads=1,ids=[m]),response(all12[1:]),result(all12[1:]+[m])),
 ('two same unknown',dict(reads=1,ids=['future-name']),response(['future-name']),result(['future-name'])),
 ('oversized partial',{},response([m]+['new-'+str(n) for n in range(128)]),result([m]+['new-'+str(n) for n in range(128)])),
 ('exact id',rec(1),detail(m),step(all12[1],2,[m])),
 ('skip 404',rec(1),dict(status=404,body='{}'),step(all12[1],2)),
 ('never accept a different ID',rec(1),detail('another'),error(502,'上游单模型查询没有返回指定模型 '+m+'。')),
 ('detail to list',rec(2,[m]),detail(all12[1]),step('',3,all12[:2])),
 ('skip known',rec(3,[m]),response(['muse-image-2.0']),step('muse-ember-1.1',5,[m,'muse-image-2.0'])),
 ('merge new models',rec(15,[m]),response([m,'new']),result([m,'new'])),
 ('deadline',rec(1,[],1),dict(status=404,body='{}'),step('',15,[],1)),
 ('only verified models',rec(15,['sam-3.1']),response([]),result(['sam-3.1'])),
 ('recovered',rec(3),response(full),result(full)),
 ('auth rejection in recovery',rec(4,[m]),dict(status=403,body='{}'),error(403,'上游拒绝读取模型目录，请检查已保存的密钥和权限。')),
 ('rate limit in recovery',rec(1,[m]),dict(status=429,body='{}'),error(429,'上游限制了模型目录的请求频率，请稍后重试。')),
 ('malformed detail',rec(1),dict(status=200,body='{'),error(502,'上游模型目录不是有效的 JSON。'))]:
 add('recovery '+name,'convertResponse',dict(cat,state=previous),reply,expected)
for target in all12:
 add('read only model detail '+target,'signRequest',ctx,sign(root,modelpath+'/'+target),{})
diag=dict(path=chat,state=dict(testCatalog=True))
body=dict(model=probe,stream=False,body=dict(model=probe))
add('GET only','convertRequest',diag,body,dict(method='GET',path=modelpath,stream=False,state=diag['state']))
add('reject model confusion','convertRequest',diag,dict(body,model=m),'non-streaming')
add('reject streaming check','convertRequest',diag,dict(body,stream=True),'non-streaming')
for name in [m,'sam-3.1','muse-spark-1.3','muse-voice-transcribe-1.0','muse-realtime-voice-1.0']:
 check=dict(diag,config=dict(catalog_target=name))
 add('detail '+name,'convertResponse',check,response(['other']),dict(next=dict(method='GET',path=modelpath+'/'+name,delayMs=1200),state=dict(testCatalog=True,checkDetail=True)))
 detail=dict(check,state=dict(testCatalog=True,checkDetail=True))
 add('detail fallback '+name,'convertResponse',detail,dict(status=404,body='{}'),dict(next=dict(method='GET',path=modelpath,delayMs=3000),state=dict(testCatalog=True,lastCheck=True)))
 add('unrelated model '+name,'convertResponse',detail,dict(status=200,body='{"id":"other","object":"model"}'),error(502,'上游单模型查询没有返回指定模型 '+name+'。'))
for key in ['previous_response_id','conversation','store','background','file_id','vector_store_ids']:
 add('shared resources '+key,'prepareRequest',dict(path='/v1/responses'),dict(model='muse-spark-1.3',body={key:'other'}),'stateless')
# rc.53 provider billing regression. Synthetic frames cover the distinction
# between search requests, open page actions and final stream summaries.
rp='/v1/responses'
text='muse-spark-1.3'
state=dict(search=True,preview=False)
sc=dict(path=rp,state=state)
payload=dict(model=text,input='qa',tools=[dict(type='web_search')])
add('count responses searches','convertRequest',dict(path=rp),dict(body=payload,model=text),dict(body=payload,state=state))
basic=dict(model=text,input='qa')
add('ordinary responses','convertRequest',dict(path=rp),dict(body=basic,model=text),dict(body=basic,nativeResponse=True))
def web(kind,**fields):
 return dict(type='web_search_call',status='completed',action=dict(type=kind,**fields))
one=web('search',query='a')
other=[web('open_page'),web('find_in_page')]
for label,items,count in [('one', [one]+other,1), ('open only',other,0),
 ('multi',[web('search',queries=['a','b'],query='a')]+other,2),
 ('empty strings',[web('search',queries=[' ','b'])],1),
 ('failed',[dict(one,status='failed')],0),('unrelated',[dict(type='function_call',name='web_search')],0)]:
 raw=json.dumps(dict(status='completed',output=items))
 add('queries '+label,'convertResponse',sc,dict(status=200,body=raw),dict(body=raw,tools=dict(web_search=count,web_search_preview=0)))
event=dict(event='response.output_item.done',data=json.dumps(dict(type='response.output_item.done',item=one)))
pending=dict(state,partial=1)
add('pending query','convertStreamEvent',sc,event,dict(events=[event],state=pending))
frame=dict(data=json.dumps(dict(type='response.completed',response=dict(output=[one]+other))))
settled=dict(state,settled=True,partial=1)
add('no duplicate count','convertStreamEvent',dict(sc,state=pending),frame,dict(events=[frame],state=settled,tools=dict(web_search=1,web_search_preview=0)))
add('no duplicate on EOF','convertStreamEvent',dict(sc,state=settled),dict(done=True),{})
add('EOF fallback','convertStreamEvent',dict(sc,state=pending),dict(done=True),dict(tools=dict(web_search=1,web_search_preview=0)))
add('preview name','convertResponse',dict(sc,state=dict(state,preview=True)),dict(status=200,body=json.dumps(dict(output=[one]))),dict(body=json.dumps(dict(output=[one])),tools=dict(web_search=0,web_search_preview=1)))
add('sanitize vendor rejection','convertResponse',sc,dict(status=400,body='{}'),
    dict(error=dict(status=400,code='invalid_request',type='invalid_request_error',message='Invalid request. Check the parameters and inputs.')))
bill=dict(error=dict(status=402,code='billing_not_configured',type='billing_error',message='Meta 上游计费校验未通过，请联系站点管理员检查 Meta 团队账单。请勿重复提交。'))
raw='{"error":{"code":"billing_not_configured","message":"private-upstream-billing-message"}}'
for p in [chat,'/v1/messages','/v1/responses','/v1/images/generations','/v1/images/edits',modelpath]:
 add('billing rejection '+p,'convertResponse',dict(path=p),dict(status=402,body=raw),bill)
for p in [chat,'/v1/messages']:
 for stream in (True,False):
  text=dict(model='muse-spark-1.3',messages=[dict(role='user',content='ok')],stream=stream)
  add('native text '+p+str(stream),'convertRequest',dict(path=p),dict(model=text['model'],body=text,stream=stream),dict(body=text,nativeResponse=True))
add('billing interrupts discovery','convertResponse',dict(cat,state=rec(2,[m])),dict(status=402,body='truncated'),bill)
add('billing interrupts free check','convertResponse',diag,dict(status=402,body=''),bill)
add('embedded billing','convertResponse',dict(path='/v1/images/generations',state=dict(image=True)),dict(status=200,body=raw),bill)
add('billing type in 200','convertResponse',cat,dict(status=200,body=raw),bill)
add('invalid key','convertResponse',dict(path=chat),dict(status=401,body='{"error":{"code":"invalid_api_key"}}'),
    dict(error=dict(status=401,code="invalid_api_key",type="authentication_error",message="API key authentication failed")))
add('mismatched code','convertResponse',dict(path='/v1/messages'),dict(status=429,body=raw),
    dict(error=dict(status=429,code='rate_limit_exceeded',type='rate_limit_error',message='Too many requests')))
ip=dict(path='/v1/images/generations')
im='muse-image-2.0'
v=dict(model=im,prompt='qa',stream=True,partial_images=1)
add('image 2 bridge','convertRequest',ip,dict(model=im,stream=True,body=v),dict(body=dict(model=im,prompt='qa',stream=False),state=dict(image=True,bridge=True),stream=False))
v=dict(model='muse-image-1.0',prompt='qa',stream=True)
add('image 1 native','convertRequest',ip,dict(model=v['model'],stream=True,body=v),dict(body=v,state=dict(image=True,bridge=False),stream=True,nativeResponse=True))
add('empty images','convertResponse',dict(ip,state=dict(image=True)),dict(status=200,body='{"data":[]}'),dict(error=dict(status=422,code='empty_image_result',message='Meta returned no image')))
add('missing image bytes','convertResponse',dict(ip,state=dict(image=True)),dict(status=200,body='{"data":[{"b64_json":""}]}'),dict(error=dict(status=422,code='empty_image_result',message='Meta returned no image')))
for c in cases:
 if c['args'][-1] is None:c['args'].pop()
 if 'expectedError' in c and not c['expectedError']:c['expectedError']='task' if 'protocol' in c['name'] else 'Task'
Path(__file__).with_name('catalog-fixture.json').write_text(json.dumps(dict(cases=cases),indent=2,ensure_ascii=False)+'\n')
