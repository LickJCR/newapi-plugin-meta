"""Loopback only. Isolated Caddy, stock rc.53 and a TLS simulator.
Requires two users, two keys on the first user, and a migrated QA fixture.
This client never connects to a database. Never supply production credentials.
"""
import os
import time
from pathlib import Path
import requests


def run():
    if not __debug__ or os.environ.get("QA_SIMULATOR") != "isolated":
        raise RuntimeError("Run only against the isolated simulator")
    a, b, c = (os.environ[k] for k in ("QA_OWNER", "QA_OTHER", "QA_ROTATED"))
    site = "gateway.example.com"
    base = "http://127.0.0.1:" + str(int(os.environ["QA_CADDY_PORT"]))
    session = requests.Session()
    session.trust_env = False
    admin = os.environ["QA_DASHBOARD"]
    uid, other = int(os.environ["QA_UID"]), int(os.environ["QA_OTHER_UID"])
    legacy = "file-123456789012345678901234"
    origin = "https://" + site
    headers = {"Authorization": "Bearer " + admin, "Origin": origin}

    def req(path, key=a, status=200, method="GET", host="meta.example.com", **kw):
        h = {"Host": host, "Authorization": "Bearer " + key, "X-User-ID": str(uid),
             "X-Token-ID": "1", "X-Edge-IP": "192.0.2.1", "X-Forwarded-Host": "outside.invalid"}
        h.update(kw.pop("headers", {}))
        r = session.request(method, base+path, headers=h, timeout=30, allow_redirects=False, **kw)
        assert r.status_code in ([status] if isinstance(status, int) else status), (method, path[:19], r.status_code, status)
        return r

    def policy(mode="", user=uid):
        data = req("/meta-admin/users", method="POST", host=site, headers=headers,
                   json=dict(user=user, mode=mode)).json()
        assert data["user"] == user and (not mode or data["mode"] == mode)
        return data["mode"]

    def ids(path, key=a, **kw):
        return {x["id"] for x in req(path, key, **kw).json()["data"]}

    sample = (Path(__file__).parent / "samples/sample.mp4").read_bytes()

    def upload(key):
        return req("/v1/files", key, method="POST", files={"file": ("clip.mp4", sample, "video/mp4")},
                   data={"purpose": "user_data", "expires_after[seconds]": "3600",
                         "expires_after[anchor]": "created_at"}).json()["id"]

    assert policy() == policy(user=other) == "account"
    req("/meta-admin/users", method="POST", host=site, status=403,
        headers={"Origin": origin}, json=dict(user=uid, mode="token"))
    req("/meta-admin/users", method="POST", host=site, status=403,
        headers=dict(headers, Origin="https://other.invalid"), json=dict(user=uid, mode="token"))
    req("/meta-admin/users", method="POST", host=site, status=400,
        headers=headers, json=dict(user=uid, mode="bad"))
    req("/v1/files", "wrong", 401)
    project = {"headers": {"X-Meta-Project": "demo"}}
    assert legacy in ids("/v1/files", c) and legacy not in ids("/v1/files", b)
    assert legacy in ids("/v1/files", b, **project)
    old_jobs = ids("/v1/videos?limit=100")
    assert len(old_jobs) >= 2 and ids("/v1/videos?limit=100", c) == old_jobs
    assert not old_jobs.intersection(ids("/v1/videos", b))
    i, j, k = upload(a), upload(c), upload(b)
    p = "/v1/files/" + i
    try:
        assert req(p+"/content", c).content == sample
        assert req(p+"/content", c, 206, headers={"Range": "bytes=0-15"}).content == sample[:16]
        assert req("/v1/files?limit=1").json()["first_id"] == j
        assert req("/v1/files?after="+j).json()["first_id"] == i
        for method in ("GET", "DELETE"):
            req(p, b, 404, method=method)
        policy("token")
        assert policy(user=other) == "account"
        assert i in ids("/v1/files") and j not in ids("/v1/files")
        assert j in ids("/v1/files", c) and i not in ids("/v1/files", c)
        assert k in ids("/v1/files", b) and legacy not in ids("/v1/files", b, **project)
        assert legacy not in ids("/v1/files") and legacy not in ids("/v1/files", c)
        req("/v1/files", a, 404, **project)
        for method, suffix in [("GET", ""), ("GET", "/content"), ("HEAD", "/content"), ("DELETE", "")]:
            req(p+suffix, c, 404, method=method)
        req("/v1/files?after="+i, c, 400)
        print("PASS admin, invalid credentials, file content, range, cursors, projects, per-user isolation")
        left, right = ids("/v1/videos?limit=100"), ids("/v1/videos?limit=100", c)
        assert left and right and left.isdisjoint(right) and (left | right) <= old_jobs
        job = next(iter(left))
        path = "/v1/videos/"+job
        for host in (site, "meta.example.com"):
            resp = req(path, host=host).json()
            assert resp["data"]["url"] == "https://" + host + path + "/content"
            assert req(path+"/content", host=host).content == sample
            for key in (b, c):
                req(path, key, 404, host=host)
                req(path+"/content", key, 404, host=host)
        for route in ("/muse"+path, "/meta-muse-video/muse"+path, "/v1/tasks/"+job,
                      "/v1/tasks/"+job+"/artifacts", "/v1/tasks/"+job+"/artifacts/video/content",
                      "/v1/video/generations/"+job, "/v1/responses/"+job):
            req(route, c, 404, host=site)
        req("/v1/tasks/"+job+"/artifacts/video/content?grant=example", c, 404, host=site, method="HEAD")
        req(path+"/remix", c, 404, method="POST", host=site, json={})
        req("/v1/tasks/"+job, a, host=site)
        assert req("/v1/tasks/"+job+"/artifacts/video/content", a, host=site).content == sample
        print("PASS old task ownership, host aliases, authenticated artifact and both download origins")
        data = dict(model="muse-video-2.0", duration=4, prompt="qa", ratio="16:9")
        for ref in ({"previous_video": {"file_id": i}}, {"previous_video": {"video_id": job}},
                    {"metadata": {"reference_videos": [{"video_id": job}]}},
                    {"reference_videos": [{"file_id": i}]}):
            for url, host in [("/v1/videos", "meta.example.com"), ("/muse/v1/videos", site),
                              ("/v1/videos", site), ("/v1/tasks/meta-muse-video", site)]:
                req(url, c, 404, method="POST", host=host, json=dict(data, **ref))
        req("/v1/videos", c, 404, method="POST", host=site,
            files={"model": (None, data["model"]), "previous_video[video_id]": (None, job)})
        print("PASS edit, extension, nested and multipart references denied before forwarding")
        jobs = []
        for owner, reader, host, ref in [(a, c, "meta.example.com", dict(previous_video={"file_id": i})),
                                         (c, a, site, dict(reference_videos=[{"file_id": j}]))]:
            r = req("/v1/videos", owner, method="POST", host=host, json=dict(data, **ref))
            assert "X-Meta-Index" not in r.headers
            task = "/v1/videos/"+r.json()["id"]
            req(task, reader, 404)
            jobs.append((task, owner, reader))
        for task, owner, reader in jobs:
            for _ in range(70):
                s = req(task, owner).json()["status"]
                if s == "completed":
                    break
                assert s in ("queued", "in_progress")
                time.sleep(2)
            assert s == "completed"
            assert req(task+"/content", owner).content == sample
            req(task+"/content", reader, 404)
        policy("account")
        for task, _, reader in jobs:
            assert req(task, reader).json()["status"] == "completed"
        assert legacy in ids("/v1/files", c) and legacy in ids("/v1/files", b, **project)
        assert req(p+"/content", c).content == sample
        print("PASS new tasks on both origins, file edit and continuation, restore account without data loss")
    finally:
        policy("account")
        for f, owner in [(i, a), (j, c), (k, b)]:
            req("/v1/files/"+f, owner, method="DELETE")


if __name__ == "__main__":
    run()
