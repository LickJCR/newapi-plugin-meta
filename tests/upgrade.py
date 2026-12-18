"""Run on an empty isolated test stack with previous.js from v2.0.3 beside plugin.js."""
from catalog_helpers import *
import hashlib
assert UI
old=ROOT/'previous.js'
assert hashlib.sha256(old.read_bytes()).hexdigest()=='b52f7be1f72816b3faa320e0056bb97e15462154ba2fab556e9d83f1ac32f6e8'
login()
assert not sql('SELECT id FROM channels')
assert sql("SELECT count(*) FROM tasks")=='0'
api('POST','plugin/task',dict(source=old.read_text(),enabled=True))
def activate(v):
 api('POST','plugin/task/'+K+'/activate',dict(version=v))
 assert sql("SELECT version FROM task_plugins WHERE enabled AND active")==v
# Only 1.4.0 can create legacy channels through the supported API.
seed=ROOT/'legacy-seed.js'
channels=[('Meta','api.meta.ai','auto')]
if seed.exists():
 assert hashlib.sha256(seed.read_bytes()).hexdigest()=='5607466d061367e214652858dea64fdad1745c5059c50515d8aeae390ea12841'
 api('POST','plugin/task',dict(source=seed.read_text(),enabled=True))
 activate('1.4.0')
 channels.extend([('LegacyA','api.beatapi.io','beatapi_video'),('LegacyB','api.apimart.ai','mapped')])
else:activate('2.0.3')
for side,origin,protocol in channels:
 official=side=='Meta'
 channel=dict(type=61,base_url='https://'+origin,key='fixture-ui-meta-13' if official else 'PENDING_'+side+'_KEY',name=side,models=M,group='default',status=1 if official else 2,auto_ban=1,setting=json.dumps({'task_plugin_key':K}),settings=json.dumps({'plugin_config':{'trusted_durations':False,**({'protocol':protocol} if seed.exists() else {})}}))
 api('POST','channel/',{'mode':'single','channel':channel})
price('muse-catalog-check',dict(ModelPrice=0))
api('PUT','channel/',dict(id=1,test_model='muse-catalog-check'))
def snapshot():
 return [sql("SELECT encode(sha256(convert_to(string_agg(to_jsonb(t)::text, '' ORDER BY to_jsonb(t)::text),'UTF8')),'hex') FROM "+table+' t') for table in ('channels','abilities')]+[api('GET','option/model_pricing?model='+m)['entries'][0]['configured'] for m in (M,'muse-catalog-check')]
initial=snapshot()
for v in ('2.0.3',V,'2.0.3',V):
 activate(v)
 assert initial==snapshot()
 assert sql('SELECT count(*) FROM channels WHERE status=2')==str(len(channels)-1)
 assert sql('SELECT count(*) FROM abilities WHERE enabled')=='1'
 assert M in api('GET','channel/fetch_models/1')
 if v==V:
  o=next(r for r in api('GET','task_plugin_options') if r['key']==K)
  assert o['name']=='Meta' and o['task'] and o['provider'] and set(o['models'])=={M}
  assert 'beatapi' not in str(o).lower() and 'mapping' not in str(o).lower()
  for i in range(2,len(channels)+1):
   try:api('GET','channel/fetch_models/'+str(i))
   except ValueError as e:assert 'origin' in str(e) or 'channel API key' in str(e),str(e)[:200]
   else:raise AssertionError('legacy origin accepted')
 print('PASS activation',v,len(channels),'channels, keys, abilities, pricing and saved Meta fetch')
assert initial==snapshot()
t=next(x for x in api('GET','plugin/task') if x['meta']['key']==K)
assert t['active'] and t['runtime_status']=='registered' and not t.get('skipped_routes') and not t.get('runtime_error')
def diag():
 return session.get(URL+'/api/channel/test/1',headers={'Host':'qa.test','Origin':'https://qa.test','X-Forwarded-Proto':'https'},timeout=25).json()['success']
assert diag()
path=ROOT/'state-meta'/'no-muse'
path.touch()
for target,answer in [('any',True),('muse-spark-1.3',True),(M,False)]:
 api('PUT','channel/',dict(id=1,settings=json.dumps(dict(plugin_config=dict(catalog_target=target)))))
 assert diag()==answer
 print('PASS simulator check',target,'without video',answer)
path.unlink()
assert diag()
assert not sql("SELECT id FROM tasks") and sql('SELECT count(*) FROM channels WHERE status=1')=='1'
assert not sql("SELECT channel_id FROM abilities WHERE model='muse-catalog-check'")
print('PASS deployment rehearsal, zero tasks, zero paid calls')
