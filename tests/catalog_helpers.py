"""Isolated Docker test helpers, synthetic data only."""
from qa import *
chat='muse-spark-1.3'
image='muse-image-2.0'
def price(name,p):
 e=api('GET','option/model_pricing?model='+name)['entries'][0]
 assert e['model_name']==name
 api('PATCH','option/model_pricing',dict(changes=[dict(model_name=name,expected_version=e['version'],pricing=p)]))
def setup_channels():
 assert UI and not sql('SELECT id FROM channels')
 c=dict(type=61,base_url='https://api.meta.ai',key='fixture-ui-meta-13',name='Meta',models=M,group='default',status=1,auto_ban=0,setting=json.dumps({'task_plugin_key':K,'pass_through_body_enabled':True}),settings=json.dumps({'plugin_config':{'trusted_durations':True}}))
 api('POST','channel/',{'mode':'single','channel':c})
def token_all():
 api('POST','token/',{'name':'multimodel','unlimited_quota':False,'remain_quota':65000000,'expired_time':-1,'model_limits_enabled':False,'group':'default'})
 tid=next(t['id'] for t in api('GET','token/?p=1&page_size=80')['items'] if t['name']=='multimodel')
 creds['multi']=api('POST',f'token/{tid}/key')['key']
 store.write_text(json.dumps(creds))
def chatreq():return dict(model=chat,messages=[dict(role='user',content='Hi')],max_tokens=30)
def imreq():return dict(model=image,prompt='A sailboat',n=1,size='1024x1024')
def balance():
 return tuple(map(int,(sql('SELECT quota,used_quota FROM users WHERE id=1')+'|'+sql('SELECT sum(remain_quota),sum(used_quota) FROM tokens WHERE user_id=1')).split('|')))
def client(method,path,body=None,pin=None,expected=(200,),extra=None,user='token'):
 token='sk-'+creds[user]+('-'+str(pin) if pin else '')
 h={'Host':'qa.test','Authorization':'Bearer '+token,**(extra or {})}
 with requests.Session() as http:
  http.trust_env=False
  r=http.request(method,URL+path,json=body,headers=h,timeout=30,allow_redirects=False)
 hidden=[creds['token'],creds['multi'],'fixture-ui-meta-13','private-upstream-message']
 assert not any(v.encode() in r.content for v in hidden),'sensitive response'
 assert r.status_code in expected,(r.status_code,path[:16],r.text[:180] if len(r.content)<800 else 'unexpected reply')
 return r
def fetch(t,**kwargs):
 return client('GET','/v1/videos/'+t,**kwargs).json()
def download(t,method='GET',**kwargs):
 return client(method,'/v1/videos/'+t+'/content',**kwargs)
