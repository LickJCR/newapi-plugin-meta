"""Development only. Use the isolated Docker project in this directory."""
import json,os,subprocess,time,secrets,requests
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
M='muse-video-2.0'
K='meta-muse-video'
V='2.3.11'
if not __debug__:raise RuntimeError('Tests require assertions')
os.umask(0o077)
def docker(*args):
 return subprocess.check_output(['docker',*args],cwd=ROOT,stdin=subprocess.DEVNULL,text=True).strip()
def inspect(name):
 return json.loads(docker('inspect','newapi-meta-qa-'+name+'-1'))[0]
gateway=inspect('new-api')
net='newapi-meta-qa_default'
assert set(gateway['NetworkSettings']['Networks'])=={net} and not gateway['HostConfig']['PortBindings']
assert json.loads(docker('network','inspect',net))[0]['Internal']
addr=gateway['NetworkSettings']['Networks'][net]['IPAddress']
assert addr.startswith('172.29.83.')
URL='http://'+addr+':3000'
session=requests.Session()
session.trust_env=False
env=dict(line.split('=',1) for line in (ROOT/'.env').read_text().splitlines() if line and not line.startswith('#'))
UI=True
store=ROOT/'qa.json'
if not store.exists():
 store.write_text(json.dumps(dict(username='qa'+secrets.token_hex(4),password=secrets.token_urlsafe(24))))
creds=json.loads(store.read_text())
def sql(q):
 assert q.startswith('SELECT ') and ';' not in q
 return docker('compose','exec','-T','db','psql','-Umuse','-dmuse','-Atc',q)
def api(method,path,data=None):
 r=session.request(method,URL+'/api/'+path,headers={'Host':'qa.test','Origin':'https://qa.test','X-Forwarded-Proto':'https'},json=data,timeout=30)
 d=r.json()
 if not d.get('success'):
  msg=str(d.get('message',''))[:200]
  for k in list(env.values())+[creds['password']]:
   if k:msg=msg.replace(k,'***')
  raise ValueError((method,path,r.status_code,msg))
 return d.get('data')
def login():
 data=api('POST','user/login',{k:creds[k] for k in ('username','password')})
 session.headers.update({'Authorization':'Bearer '+data['access_token']})
def option(k,v):
 api('PUT','option/',{'key':k,'value':v if isinstance(v,str) else json.dumps(v,separators=(',',':'))})
def token(label):
 api('POST','token/',{'name':label,'unlimited_quota':False,'remain_quota':65000000,'expired_time':-1,'model_limits_enabled':True,'model_limits':M,'group':'default'})
 tid=next(t['id'] for t in api('GET','token/?p=1&page_size=80')['items'] if t['name']==label)
 return api('POST',f'token/{tid}/key')['key']
def setup():
 for i in range(45):
  try:
   init=api('GET','setup')
   break
  except requests.ConnectionError:time.sleep(1)
 else:raise RuntimeError('Gateway not ready')
 fresh=not init['status']
 if fresh:
  assert not init['root_init']
  api('POST','setup',dict(username=creds['username'],password=creds['password'],confirmPassword=creds['password'],SelfUseModeEnabled=False,DemoSiteEnabled=False))
 login()
 if fresh:
  option('ServerAddress','https://qa.test')
  option('RegisterEnabled',False)
  option('RetryTimes',0)
 assert fresh
 if not sql("SELECT version FROM task_plugins WHERE key='"+K+"' AND version='"+V+"'"):
  api('POST','plugin/task',dict(source=(ROOT/'plugin.js').read_text(),remark='Isolated protocol tests'))
 else:
  import hashlib
  assert sql("SELECT md5(source::text) FROM task_plugins WHERE key='"+K+"' AND version='"+V+"'")==hashlib.md5((ROOT/'plugin.js').read_bytes()).hexdigest()
 api('POST','plugin/task/'+K+'/activate',{'version':V})
 assert sql("SELECT version FROM task_plugins WHERE active AND enabled AND key='"+K+"'")==V
 # Internal simulator only. Restrict allowed destinations to this test subnet.
 option('fetch_setting.ip_list',['172.29.83.0/24'])
 option('fetch_setting.ip_filter_mode',True)
 option('fetch_setting.apply_ip_filter_for_domain',True)
 option('fetch_setting.allow_private_ip',True)
 if fresh or not sql('SELECT id FROM channels LIMIT 1'):
  expr='tier("720p", (u("seconds") + u("input_video_seconds")) * 0.08)'
  before=api('GET','option/model_pricing?model='+M)['entries'][0]
  assert before['model_name']==M and not before['configured']
  pricing={'billing_setting.billing_mode':'tiered_expr','billing_setting.billing_expr':expr,'billing_setting.plugin_billing_expr':{K:expr}}
  api('PATCH','option/model_pricing',dict(changes=[dict(model_name=M,expected_version=before['version'],pricing=pricing)]))
  creds['token']=token('primary')
  other={'username':'zero'+secrets.token_hex(3),'password':secrets.token_urlsafe(18)}
  api('POST','user/',dict(**other,role=1,display_name='No quota'))
  data=api('POST','user/login',other)
  session.headers.update({'Authorization':'Bearer '+data['access_token']})
  creds['t2']=token('nobalance')
  store.write_text(json.dumps(creds))
 assert sql("SELECT count(*) FROM channels")=='0'
 time.sleep(7)
 print('QA only. Active',K,V,'existing database' if not fresh else 'fresh install')
if __name__=='__main__':setup()
