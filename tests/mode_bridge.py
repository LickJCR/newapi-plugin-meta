"""Exercise actual stock Caddy's Unix socket and native permissions. Isolated fixtures only."""
import json
import os
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

from full_e2e import CADDY, ROOT, Customer
from native import KEY

# A networkless probe can contact only the Unix socket shared by test Caddy.
CLIENT = """
import http.client, json, socket, sys
auth, source = json.load(sys.stdin)
def request(method,path,body=None,authenticated=True):
    conn = http.client.HTTPConnection('gateway.example.com',timeout=20)
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.connect('/config/meta-link/newapi.sock')
    headers={'Content-Type':'application/json','Origin':'https://gateway.example.com'}
    if authenticated:
        headers['Authorization']='Bearer '+auth
    conn.request(method,'/api/'+path,None if body is None else json.dumps(body),headers)
    r=conn.getresponse()
    result=r.read()
    conn.close()
    return r.status, result
def success(method,path,body=None):
    status,raw=request(method,path,body)
    assert status==200 and json.loads(raw)['success'],(method,path,status)
    return json.loads(raw)['data']
name='plugin/task/meta-muse-video'
for method,path in [('GET','channel/1'),('GET','channel/fetch_models/1'),('POST','channel/'),('POST','channel/1/status'),('POST','channel/1/key')]:
    code,body=request(method,path,{},authenticated=False)
    assert code in (401,403) or (code==200 and not json.loads(body)['success']),(method,path,code)
for path in ['user/access_tokens','task?platform=meta-muse-video&task_id=task_example&page_size=2','option/model_pricing?model=muse-video-2.0','option/model_pricing/issues','plugin/task',name,name+'/versions',name+'?version=2.3.13']:
    success('GET',path)
for method,path in [('DELETE','channel/1'),('PUT','channel/'),('POST','user/access_tokens'),('POST','channel/1/balance'),('DELETE','task'),('GET','option/'),('POST','option/model_pricing'),('PATCH','option/model_pricing'),('DELETE',name+'/versions/missing'),('POST',name+'/status'),('POST','plugin/task/other/activate'),('GET','plugin/task/other')]:
    assert request(method,path)[0]==404,(method,path)
for method,path in [('POST','plugin/task'),('GET',name),('POST',name+'/activate')]:
    status,body=request(method,path,{},False)
    assert status in (401,403) or (status==200 and not json.loads(body)['success'])
forced=source.replace('const RUN_MODE = "auto";','const RUN_MODE = "provider";')
data=success('POST','plugin/task',{'source':forced})
assert not data['plugin']['active']
for v in ('2.3.13-provider.1','2.3.13'):
    success('POST',name+'/activate',{'version':v})
    assert success('GET',name)['meta']['version']==v
print('PASS private Unix socket, authenticated price and version reads, upload, activate, rollback, blocked writes, unrelated plugin, anonymous access')
"""

if __name__=="__main__":
    assert __debug__ and os.getenv("QA_SIMULATOR")=="isolated"
    with tempfile.TemporaryDirectory(prefix="bridge-qa-") as tmp:
        q=Customer(Path(tmp)/"fresh")
        cid=None
        try:
            q.create()
            source=(ROOT/"plugin.js").read_text()
            with closing(q.admin()) as c:
                auth=c.login(q.auth)
                c.activate(source,"2.3.13")
                path=q.folder/"Caddyfile"
                template=(ROOT/"deploy/resources/host-bridge.Caddyfile").read_text()
                path.write_text("{\n admin off\n}\n"+template.replace("127.0.0.1:18080","127.0.0.1:3000"))
                cid=subprocess.check_output(["docker","run","-d","--rm","--network","container:"+q.host,
                    "-v","/config","-v",str(path)+":/etc/caddy/Caddyfile:ro", CADDY,"sh","-ec",
                    "mkdir -p /config/meta-link;exec caddy run --config /etc/caddy/Caddyfile"],text=True).strip()
                subprocess.run(["docker","run","--rm","-i","--network","none","--volumes-from",cid+":ro",
                    "python:3.13-slim-trixie","python","-B","-c",CLIENT],input=json.dumps([auth,source]),text=True,timeout=100,check=True)
                assert c.plugin()["meta"]["key"]==KEY and c.plugin()["meta"]["version"]=="2.3.13"
        finally:
            if cid:
                subprocess.run(["docker","stop",cid],stdout=subprocess.DEVNULL,timeout=25)
            q.cleanup()
