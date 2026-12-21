"""Use a newly enrolled synthetic admin in an isolated simulator only."""
import base64
import hashlib
import hmac
import os
import struct
import tempfile
import time
from contextlib import closing
from pathlib import Path

from full_e2e import Customer


def code(secret):
    k = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.digest(k, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1)
    off = digest[-1] & 15
    return f"{(int.from_bytes(digest[off:off+4], 'big') & 0x7fffffff) % 1000000:06d}"


def test(q):
    q.create()
    q.install()
    q.guard()
    with closing(q.admin()) as c:
        c.login(q.auth)
        challenge = c.api("POST", "verify", dict(method="password", scope="2fa.setup", password=q.auth["password"]))
        c.headers["X-Security-Proof"] = challenge["proof_token"]
        enroll = c.api("POST", "user/2fa/setup", {})
        del c.headers["X-Security-Proof"]
        session = c.api("POST", "user/2fa/enable", dict(flow_token=enroll["flow_token"], code=code(enroll["secret"])))["access_token"]
        c.headers["Authorization"] = "Bearer " + session

        def panel(action, status=200, **kwargs):
            return q.request("/meta-admin/users", session, "POST",
                             {"channels": dict(action=action, **kwargs)}, main=True, status=status)
        row, = panel("list")["channels"]
        assert row["state"] == "待授权"
        target = dict(id=row["id"], revision=row["revision"])
        time.sleep(31 - (time.time() % 30))
        proof = c.api("POST", "verify", dict(method="2fa", scope="channel.key.read",
                     context={"channel_id": row["id"]}, code=code(enroll["secret"])))["proof_token"]
        panel("authorize", proof=proof, **target)
        assert panel("list")["channels"][0]["state"] == "已同步"
        panel("authorize", 409, proof=proof, **target)
        print("PASS stock two-factor enrollment, scoped one-time channel proof and replay denial")
        c.api("POST", "channel/" + str(row["id"]) + "/status", dict(status=2))
        assert panel("list")["channels"][0]["state"] == "已封存"
        c.api("DELETE", "channel/" + str(row["id"]))
        report = panel("list")
        assert report["channels"] == [] and report["blocked"] == 1
        print("PASS native disable and delete reflected on refresh")


if __name__ == "__main__":
    assert __debug__ and os.getenv("QA_SIMULATOR") == "isolated"
    with tempfile.TemporaryDirectory(prefix="authorization-qa-") as tmp:
        customer = Customer(Path(tmp) / "fresh")
        try:
            test(customer)
        finally:
            customer.cleanup()
