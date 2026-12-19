"""Run only against disposable loopback Caddy + New API + the TLS simulator.
No production domains, public SQL endpoint, generated fixtures or credentials in this file.
"""
import os
import re
import secrets
import subprocess
import time
from pathlib import Path

import requests


def run():
    a,b,c = (os.environ[k] for k in ("QA_OWNER","QA_OTHER","QA_ROTATED"))
    port=int(os.environ["QA_CADDY_PORT"])
    pg=os.environ["QA_POSTGRES"]
    if not __debug__ or not re.fullmatch(r"meta-resources-qa-[a-z0-9_-]+",pg):
        raise ValueError("Expected disposable QA PostgreSQL")
    session=requests.Session()
    session.trust_env=False

    def sql(query):
        return subprocess.check_output(
            ["docker","exec","-i",pg,"psql","-XAt","-Umuse","-dmuse","-v","ON_ERROR_STOP=1"],
            input=query,text=True).strip()

    def req(path,key=a,status=200,method="GET",site="meta.example.com",project=None,**kw):
        h={"Host":site,"Authorization":"Bearer "+key,"X-Forwarded-Host":"outside.invalid",
           "X-User-ID":"1","X-Edge-IP":"192.0.2.123"}
        if project:
            h["X-Meta-Project"]=project
        h.update(kw.pop("headers",{}))
        r=session.request(method,"http://127.0.0.1:"+str(port)+path,
                          headers=h,timeout=15,allow_redirects=False,**kw)
        assert r.status_code in ([status] if isinstance(status,int) else status), (method,path[:15],r.status_code)
        return r

    before=sql("SELECT count(*),sum(quota) FROM tasks;")
    first=req("/v1/videos?limit=1").json()
    assert first["has_more"] and first["cursor"]
    job=first["data"][0]
    assert job["status"]=="completed" and re.fullmatch(r"task_[a-zA-Z0-9_-]+",job["id"])
    path="/v1/videos/"+job["id"]
    for site in ["gateway.example.com","meta.example.com"]:
        assert req(path,key=c,site=site).json()["data"]["url"]=="https://"+site+path+"/content"
    assert req("/v1/videos?cursor="+first["cursor"]).json()["first_id"]!=job["id"]
    req("/v1/videos?cursor="+first["cursor"],b,400)
    req(path,b,[400,403,404])
    req("/v1/files","wrong",[401,403])
    print("PASS two domains, key rotation, history and scoped cursor")
    sample=(Path(__file__).parent/"samples/sample.mp4").read_bytes()
    def upload():
        x=req("/v1/files",method="POST",files={"file":("clip.mp4",sample,"video/mp4")},
              data={"purpose":"user_data","expires_after[seconds]":"3600","expires_after[anchor]":"created_at"}).json()
        assert re.fullmatch(r"file-[0-9]{20,42}",x["id"])
        return x["id"]
    i,j=upload(),upload()
    path="/v1/files/"+i
    group="test_"+secrets.token_hex(8)
    assert sql(f"SELECT owner_id FROM meta_resources.files WHERE id='{i}'")=="1"
    try:
        assert req(path,key=c).json()["bytes"]==len(sample)
        assert req(path+"/content",key=c).content==sample
        assert req(path+"/content",headers={"Range":"bytes=0-15"},status=206).content==sample[:16]
        assert req("/v1/files?limit=1").json()["first_id"]==j
        assert req("/v1/files?after="+j).json()["first_id"]==i
        req("/v1/files?after="+j,b,400)
        req(path,b,404)
        req(path+"/content",b,404)
        req(path,b,404,method="DELETE")
        body=dict(model="muse-video-2.0",duration=4,prompt="qa",previous_video={"file_id":i})
        req("/v1/videos",b,404,method="POST",json=body)
        req("/v1/videos",status=400,method="POST",json=dict(body,previous_video=None,reference_images=[{"file_id":i}]))
        print("PASS expiry policy, range, file pagination and rejected foreign requests")
        sql(f"""INSERT INTO meta_resources.members VALUES('{group}',1,true),('{group}',2,false);
                INSERT INTO meta_resources.shares VALUES('{group}',1,'{i}'),('{group}',1,'{job["id"]}');""")
        assert req("/v1/files",b,project=group).json()["first_id"]==i
        shared=req("/v1/videos",b,project=group).json()["data"][0]
        assert not set(shared).intersection({"data","prompt","usage","user_id"})
        req(path+"/content",b,404,project=group)
        sql(f"UPDATE meta_resources.members SET can_reuse=true WHERE project='{group}' AND user_id=2;")
        assert req(path+"/content",b,project=group).content==sample
        req(path,b,404,method="DELETE",project=group)
        sql(f"DELETE FROM meta_resources.members WHERE project='{group}' AND user_id=2;")
        req(path+"/content",b,404,project=group)
        sql(f"UPDATE meta_resources.files SET expires_at=1 WHERE id='{j}' AND owner_id=1;")
        req("/v1/files/"+j,status=404)
        assert req(path,method="DELETE").json()["deleted"]
        req(path,method="DELETE",status=404)
        req("/v1/videos",method="POST",json=body,status=404)
        assert sql("SELECT count(*),sum(quota) FROM tasks;")==before
        print("PASS explicit sharing, revocation, expiry, idempotent effect and unchanged quota")
    finally:
        sql(f"""DELETE FROM meta_resources.members WHERE project='{group}';
                DELETE FROM meta_resources.files WHERE id IN ('{i}','{j}') AND owner_id=1;""")

    if os.environ.get("QA_VIDEO")=="simulator":
        # Check the disposable Docker target before issuing any mock jobs.
        gateway="meta-resources-qa-api"
        fake="meta-resources-qa-upstream"
        addr=subprocess.check_output(["docker","inspect","--format",
            "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",fake],text=True).strip()
        assert addr and "api.meta.ai:"+addr in subprocess.check_output([
            "docker","inspect","--format","{{.HostConfig.ExtraHosts}}",gateway],text=True)
        fid=upload()
        try:
            for k,mode,cost in (("previous_video","usage-lower",260000),
                                ("reference_videos","usage-higher",420000)):
                body=dict(model="muse-video-2.0",duration=4,prompt=mode)
                value={"file_id":fid}
                body[k]=value if k=="previous_video" else [value]
                task=req("/v1/videos",method="POST",json=body).json()
                assert task["type"]=="video" and re.fullmatch(r"task_[a-zA-Z0-9_-]+",task["id"])
                q=f"SELECT quota FROM tasks WHERE task_id='{task['id']}'"
                assert sql(q)=="320000"
                path="/v1/videos/"+task["id"]
                for _ in range(50):
                    time.sleep(2)
                    view=req(path).json()
                    if view["status"]=="completed":
                        break
                    assert view["status"] in ("queued","in_progress")
                assert view["status"]=="completed" and "usage" in view
                assert int(sql(q))==cost
                assert req(path+"/content").content==sample
                print("PASS simulator",k,"320000 ->",cost)
        finally:
            req("/v1/files/"+fid,method="DELETE")


if __name__=="__main__":
    run()
