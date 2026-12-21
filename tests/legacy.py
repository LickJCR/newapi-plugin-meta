"""Isolated only, after upgrade.py and endpoints.py. Preserve access to completed tasks."""
from catalog_helpers import *
assert UI and sql('SELECT version FROM task_plugins WHERE active')==V
assert sql("SELECT count(*) FROM tasks")=='0'
login()
def switch(v):
 api('POST','plugin/task/'+K+'/activate',{'version':v})
 assert sql('SELECT version FROM task_plugins WHERE active')==v
def task(request):
 j=client('POST','/v1/videos',dict(model=M,duration=4,prompt='qa archive',**request)).json()
 for _ in range(80):
  v=fetch(j['id'])
  if v['status']=='completed':return j['id']
  assert v['status'] in ('queued','in_progress')
  time.sleep(2)
 raise AssertionError('timeout')
switch('2.0.5')
old=task({})
src=(ROOT/'tests'/'samples'/'sample.mp4').read_bytes()
assert download(old).content==src
switch(V)
assert fetch(old)['status']=='completed' and download(old).content==src
assert fetch(old,user='t2',expected=(403,404))
print('PASS historical task reads and download, another user denied',flush=True)
new=task(dict(previous_video={'video_id':old}))
assert download(new).content==src
assert sql('SELECT sum(quota) FROM tasks')=='480000'
print('PASS continuation of historical task under 2.3.10, 4 + (4 + 4) seconds')
