"""Isolated full site, real root session, browser, activation and managed upgrades."""

import os
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path

from full_e2e import ROOT, Customer, owned
from mode_gateway import state


def test_site(q):
    q.create()
    q.install()
    old = state(q)
    proc = owned(q.service())
    with closing(q.admin()) as c:
        session = c.login(q.auth)

        def admin(action, target, snapshot="", status=200):
            data = {
                "plugin": {"action": action, "target": target, "snapshot": snapshot}
            }
            return q.request(
                "/meta-admin/users", session, "POST", data, main=True, status=status
            )

        initial = admin("check", "auto")
        assert initial["effective"] == "provider" and initial["selected"] == "auto", (
            initial
        )
        blocked = admin("check", "images")
        assert blocked["block"], blocked
        admin("apply", "images", blocked["snapshot"], 409)
        admin("apply", "provider", "invalid", 409)
        print("PASS enabled catalog protected, stale operation rejected")
        if os.getenv("QA_BROWSER") == "1":
            auth = q.auth
            subprocess.run(
                ["node", "tests/mode_admin.cjs"],
                cwd=ROOT,
                check=True,
                timeout=120,
                env=dict(
                    os.environ,
                    QA_LOGIN=auth["username"],
                    QA_PASSWORD=auth["password"],
                    QA_TLS_PORT=str(auth["port"]),
                ),
            )

        def select(target):
            result = admin("check", target)
            assert not result["block"], result
            done = admin("apply", target, result["snapshot"])
            assert done["selected"] == target, done

        select("provider")
        again = admin("check", "provider")
        assert again["effective"] == "provider"
        assert state(q) == old
        for _ in range(2):
            q.run("upgrade", auth=True)
            assert q.service()["version"] == "2.3.13-provider.1"
            assert c.plugin()["meta"]["version"] == "2.3.13-provider.1"
            assert state(q) == old and owned(q.service()) == proc
            assert (
                'const RUN_MODE = "provider";'
                in (q.home / "runtime/plugin.js").read_text()
            )
        print(
            "PASS repeated upgrades preserve manual choice, containers, channel, tokens, price"
        )
        select("auto")
        assert state(q) == old and c.plugin()["meta"]["version"] == "2.3.13"
        q.run("upgrade", auth=True)
        assert q.service()["version"] == "2.3.13" and owned(q.service()) == proc
        print("PASS rollback to auto retained")
    q.run("check")
    uid, a, b = q.issue()
    file = q.upload(a)
    video = q.generate(a)
    # Official scoped read, no channel:read and no browser headers on lookup.
    with closing(q.admin()) as c:
        c.login(q.auth)
        # rc.53 checks a full remaining hour again after password proof.
        ctx = dict(scopes=["log:read"], expires_at=int(time.time())+3900)
        proof = c.api("POST","verify",dict(method="password", scope="access_token.generate",
            context=ctx, password=q.auth["password"]))
        c.headers["X-Security-Proof"] = proof["proof_token"]
        result = c.api("POST","user/access_tokens",dict(name="task-qa", **ctx))
        assert result["item"]["scopes"] == ["log:read"]
    with closing(q.admin()) as c:
        c.headers["Authorization"] = "Bearer " + result["token"]
        task = video.split("/")[-1]
        answer = c.api("GET","task?platform=meta-muse-video&page_size=2&task_id="+task)
        assert answer["total"] == 1 and len(answer["items"]) == 1
        row = answer["items"][0]
        assert row["task_id"] == task and row["user_id"] == uid and row["channel_id"] > 0
        assert row["platform"] == "meta-muse-video" and row["status"] == "SUCCESS"
        assert row["action"] == "text_to_video", row["action"]
        print("PASS scoped task read and exact successful origin")

    q.access(a, b, file, video, share=True)
    q.mode(uid, "token")
    q.access(a, b, file, video)
    q.mode(uid, "account")
    q.access(a, b, file, video, share=True)
    q.billing_errors(a)
    print("PASS existing features and history")
    # Stock /api/task omits data. Verify selection with real consumption logs.
    ids=[]
    for k, prompt in [(a, "https-late"), (b, "https-missing")]:
        body=dict(model="muse-video-2.0",prompt=prompt,duration=4,
                  previous_video={"video_url":"https://media.example.org/video.mp4"})
        ids.append(q.request("/v1/videos",k,"POST",body)["id"])
    for key,tid in zip((a,b),ids):
        for _ in range(80):
            status=q.request("/v1/videos/"+tid,key)["status"]
            if status=="completed":
                break
            assert status!="failed"
            time.sleep(2)
        else:
            raise AssertionError("review fixture timed out")
    with closing(q.admin()) as client:
        session=client.login(q.auth)
        result=q.request("/meta-admin/users",session,"POST",
                         {"review":{"action":"video_extension","page":1}},True)
        assert result["scanned"]==2 and len(result["items"])==1, result
        item=result["items"][0]
        assert item["task_id"]==ids[1] and item["reason"]=="30 秒预扣未变", item
        assert item["quota"]==1360000 and not result["more"]
    print("PASS review separated incomplete from late usage on stock rc.53")


if __name__ == "__main__":
    assert __debug__ and os.getenv("QA_SIMULATOR") == "isolated"
    with tempfile.TemporaryDirectory(prefix="mode-full-") as tmp:
        q = Customer(Path(tmp) / "customer")
        try:
            test_site(q)
        finally:
            q.cleanup()
