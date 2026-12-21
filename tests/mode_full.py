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
            assert q.service()["version"] == "2.3.11-provider.1"
            assert c.plugin()["meta"]["version"] == "2.3.11-provider.1"
            assert state(q) == old and owned(q.service()) == proc
            assert (
                'const RUN_MODE = "provider";'
                in (q.home / "runtime/plugin.js").read_text()
            )
        print(
            "PASS repeated upgrades preserve manual choice, containers, channel, tokens, price"
        )
        select("auto")
        assert state(q) == old and c.plugin()["meta"]["version"] == "2.3.11"
        q.run("upgrade", auth=True)
        assert q.service()["version"] == "2.3.11" and owned(q.service()) == proc
        print("PASS rollback to auto retained")
    q.run("check")
    uid, a, b = q.issue()
    file = q.upload(a)
    video = q.generate(a)
    # Official scoped read, no channel:read and no browser headers on lookup.
    with closing(q.admin()) as c:
        c.login(q.auth)
        ctx = dict(scopes=["log:read"], expires_at=int(time.time())+3600)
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


if __name__ == "__main__":
    assert __debug__ and os.getenv("QA_SIMULATOR") == "isolated"
    with tempfile.TemporaryDirectory(prefix="mode-full-") as tmp:
        q = Customer(Path(tmp) / "customer")
        try:
            test_site(q)
        finally:
            q.cleanup()
