"""Only an isolated internal Docker project with synthetic data. No production API."""
from catalog_helpers import *
import base64
assert UI and sql('SELECT version FROM task_plugins WHERE active')==V
spec=json.loads((ROOT/'examples'/'prices-usd.json').read_text())
prices={**spec['model_expressions'],**spec['single_image_only']}
login()
if not sql('SELECT id FROM channels'):
 setup_channels()
 token_all()
assert sql("SELECT count(*) FROM channels")=='1'
assert sql("SELECT base_url FROM channels WHERE id=1")=='https://api.meta.ai'
assert 'multi' in creds and len(prices)==10
option('tool_price_setting.prices',spec['tool_price_setting.prices'])
for name,expr in prices.items():
 if name==M:
  current=api('GET','option/model_pricing?model='+name)['entries'][0]['configured']
  assert current['billing_setting.billing_expr']==current['billing_setting.plugin_billing_expr'][K]==expr==spec['plugin_expressions'][K+'::'+M]
  continue
 price(name,{'billing_setting.billing_mode':'tiered_expr','billing_setting.billing_expr':expr})
 assert api('GET','option/model_pricing?model='+name)['entries'][0]['effective']['billing_setting.billing_expr']==expr
print('PASS all ten price expressions accepted in original host. SAM one image only')
api('PUT','channel/',dict(id=1,models=','.join(prices)))
time.sleep(6)
assert {x['id'] for x in client('GET','/v1/models',user='multi').json()['data']}==set(prices)
failed=[]
def observe(path,d,note,expected):
 before=balance()
 r=client('POST','/v1/'+path,d,user='multi',expected=range(200,600))
 for _ in range(10):
  after=balance()
  if after!=before:break
  time.sleep(.1)
 used=tuple((x-y)*sign for x,y,sign in zip(before,after,[1,-1,1,-1]))
 passed=r.status_code==200 and used==(expected,)*4
 print('PASS' if passed else 'FAIL',d['model'],note,r.status_code,'expected',expected,'observed',used[0],flush=True)
 if not passed:
  failed.append((d['model'],note,used))
  if r.status_code!=200:print(r.text[:120])
for name,expected in [('muse-spark-'+v,78250) for v in ('1.3','1.2','1.1')]+[('muse-ember-1.1',4910),('muse-ember-1.0',7020),('muse-wonder-1.0',281000)]:
 observe('chat/completions',dict(model=name,messages=[dict(role='user',content='qa-100000')]),'cached 10000 / input 100000',expected)
for n,expected in ((200000,12020),(200001,36060)):
 observe('chat/completions',dict(model='muse-ember-1.0',messages=[dict(role='user',content='qa-'+str(n))]),'cached 10000 / input '+str(n),expected)
observe('responses',dict(model=chat,input='qa-search',tools=[dict(type='web_search')]),'one web_search_call',1713)
for name in (image,'muse-image-1.0'):
 for n,prompt,expected in [(1,'qa-one',5000),(2,'qa-two',10000),(2,'qa-one',5000)]:
  observe('images/generations',dict(model=name,prompt=prompt,n=n),'requested '+str(n)+' returned '+prompt,expected)
for n in (1,2,0):
 observe('responses',dict(model='muse-image-1.0',input='qa-images-'+str(n)),'completed image items '+str(n),5000*n)
observe('responses',dict(model='sam-3.1',input=[dict(type='message',role='user',content=[dict(type='input_text',text='boat'),dict(type='input_image',image_url='data:image/png;base64,'+base64.b64encode((ROOT/'tests/samples/sample.png').read_bytes()).decode())])],stream=True),'single image segmentation',1250)
# Query counts supersede item counts, including in the terminal SSE response.
for streaming in (False, True):
 for prompt,count in [('qa-pages',1),('qa-multi',2),('qa-open',0)]:
  observe('responses',dict(model=chat,input=prompt,stream=streaming,tools=[dict(type='web_search')]),
          prompt+' stream='+str(streaming),463+count*1250)
for endpoint,event in [('generations','image_generation'),('edits','image_edit')]:
 d=dict(model=image,prompt='qa-bridge',n=1,stream=True,partial_images=1)
 if endpoint=='edits': d['images']=[dict(image_url='data:image/png;base64,YQ==')]
 b=balance()
 r=client('POST','/v1/images/'+endpoint,d,user='multi')
 assert 'text/event-stream' in r.headers['Content-Type'] and event+'.completed' in r.text,r.text[:150]
 body=[json.loads(x[6:]) for x in r.text.splitlines() if x.startswith('data: {')]
 assert len(body)==1 and body[0]['usage']['total_tokens']==18 and body[0]['b64_json']=='YQ=='
 time.sleep(1)
 assert b[0]-balance()[0]==5000
 print('PASS Image 2 completed SSE and usage',endpoint)
for prompt,code in [('qa-http-400',400), ('qa-empty',422)]:
 b=balance()
 r=client('POST','/v1/images/generations',dict(model=image,prompt=prompt,n=1),user='multi',expected=[code])
 time.sleep(.7)
 assert balance()==b
 print('PASS Images',prompt,code,'zero charge')
assert not failed
