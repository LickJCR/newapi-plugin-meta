"""Isolated stock rc.53, two fake upstream credentials and two distinct user keys."""
from contextlib import closing
import json, os, subprocess, tempfile, time, tarfile
from pathlib import Path

from full_e2e import Customer, ROOT, MODEL


def site(q):
    q.create()
    q.install()
    # Exercise the same history switch as a full installation. Only the
    # mock does I/O here. The two-byte probe itself has a Go fixture.
    q.run("upgrade","--probe-origin","direct",auth=True)
    uid, key, other = q.issue()
    folder = q.folder / "state-meta"
    (folder / "rotation").touch()
    with closing(q.admin()) as c:
        auth = c.login(q.auth)

        def admin(action, status=200, **opts):
            return q.request("/meta-admin/users",auth,"POST",
                {"channels":dict(action=action,**opts)},main=True,status=status)

        def grant(scopes):
            ctx=dict(scopes=scopes,expires_at=0)
            proof=c.api("POST","verify",dict(method="password", scope="access_token.generate",
                context=ctx,password=q.auth["password"]))
            c.headers["X-Security-Proof"]=proof["proof_token"]
            try:
                return c.api("POST","user/access_tokens",dict(name="test-only", **ctx))["token"]
            finally:
                del c.headers["X-Security-Proof"]

        admin("task",409,secret=grant(["channel:read","log:read"]))
        pat=grant(["log:read"])
        assert admin("task",secret=pat)["deadline"]==0
        assert admin("list")["grant"]["state"]=="可用"
        base=q.auth["meta_key"]
        assert pat not in json.dumps(admin("list"))
        print("PASS exact grant, reject overprivilege, expiry zero, grant health")
        if os.getenv("QA_BROWSER")=="1":
            subprocess.run(["node","tests/channel_admin.cjs"],cwd=ROOT,check=True,timeout=120,
                env=dict(os.environ,QA_LOGIN=q.auth["username"],QA_PASSWORD=q.auth["password"],
                    QA_TLS_PORT=str(q.auth["port"]),QA_FIXTURE=base))
        else:
            admin("create",name="test-channel",group="default",models=MODEL,priority=30,secret=base,enable=True)
        result=admin("list")
        row=next(x for x in result["channels"] if x["name"]=="test-channel")
        assert row["state"]=="已同步" and row["status"]==1 and base not in json.dumps(result)
        ident=dict(id=row["id"],revision=row["revision"])
        admin("authorize",409,proof="invalid",**ident)
        admin("rotate",409,name="repeated",secret=base,**ident)
        admin("create",409,name="test-channel",secret=base,group="default",models=MODEL)
        admin("disable",409,id=row["id"],revision="stale")
        print("PASS creation, key registration, stale, duplicate and proof guards")
        path=q.generate(key)
        sample=(ROOT/"tests/samples/sample.mp4").read_bytes()
        assert q.request(path+"/content",key)==sample
        def channel_for(path):
            return c.api("GET","task?platform=meta-muse-video&page_size=2&task_id="+path.split("/")[-1])["items"][0]["channel_id"]
        assert channel_for(path)==row["id"]
        admin("rotate",409,name="wrong-key",secret="fixture-rejected-credential",**ident)
        assert next(x for x in c.channels() if x["id"]==row["id"])["status"]==1
        print("PASS invalid catalog preserves prior serving channel")
        new=admin("rotate",name="successor",secret=base+"-next",**ident)["id"]
        assert new!=row["id"]
        channels={c["id"]:c for c in admin("list")["channels"]}
        assert channels[row["id"]]["status"]==2 and channels[new]["status"]==1
        assert channels[new]["previous"]==row["id"]
        oldrow = channels[row["id"]]
        oldopts = dict(id=row["id"],revision=oldrow["revision"])
        assert not oldrow["historical"]
        admin("history",409,id=new,revision=channels[new]["revision"])
        assert result["probe"]
        admin("history",**oldopts)
        historic=next(x for x in admin("list")["channels"] if x["id"]==row["id"])
        assert historic["historical"] and historic["status"]==2 and base not in json.dumps(historic)
        admin("seal",**oldopts)
        assert not next(x for x in admin("list")["channels"] if x["id"]==row["id"])["historical"]
        print("PASS explicit history grant, active channel rejection, reseal")
        time.sleep(7)
        q.mode(uid,"token")
        def original():
            for main in (False,True):
                assert q.request(path+"/content",key,main=main)==sample
                q.request(path+"/content",other,main=main,status=404)
        original()
        newpath=q.generate(key)
        assert channel_for(newpath)==new
        assert q.request(newpath+"/content",key)==sample
        assert not (folder/"credential-mismatch").exists()
        print("PASS two real stock channels, old and new tasks, both domains, owner isolation")
        sealed=q.home/"vault/credentials.v1"
        assert sealed.exists()
        for secret in [base,pat,auth,key,other]:
            assert secret.encode() not in sealed.read_bytes()
        q.run("backup")
        with tarfile.open(sorted((q.home/"backups").glob("*.tar"))[-1]) as tar:
            assert not any("vault" in s or "credentials" in s for s in tar.getnames())
        q.run("upgrade",auth=True)
        assert admin("list")["grant"]["state"]=="可用"
        original()
        print("PASS backup exclusion, re-upgrade and old downloads")


if __name__=="__main__":
    assert __debug__ and os.getenv("QA_SIMULATOR")=="isolated"
    with tempfile.TemporaryDirectory(prefix="meta-channels-") as tmp:
        q=Customer(Path(tmp)/"customer")
        try:
            site(q)
        finally:
            q.cleanup()
