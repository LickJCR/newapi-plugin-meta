"""Isolated rc.53 + Caddy + Redis only. See tests/README.md for fixtures.
Use a fresh one-per-minute model window and a TLS simulator for the control task.
"""
import os
import time

import requests


def run():
    if not __debug__ or os.environ.get("QA_SIMULATOR") != "isolated":
        raise RuntimeError("Requires isolated simulator")
    base = "http://127.0.0.1:" + str(int(os.environ["QA_CADDY_PORT"]))
    main, meta = "gateway.example.com", "meta.example.com"
    dashboard, old, unused = (os.environ[k] for k in ("QA_VIEWER", "QA_OWNER", "QA_UNUSED"))
    fresh, batch, empty, foreign = (int(os.environ[k]) for k in
                                    ("QA_FRESH_ID", "QA_BATCH_ID", "QA_UNUSED_ID", "QA_FOREIGN_ID"))
    client = requests.Session()
    client.trust_env = False

    def call(key, path, expected=200, host=meta, method="GET", **kw):
        headers = {"Host": host, "Origin": "https://" + host, "Authorization": "Bearer " + key}
        r = client.request(method, base+path, headers=headers, timeout=25, allow_redirects=False, **kw)
        assert r.status_code == expected, (path[:17], r.status_code, expected)
        return r

    def reveal(path, **kw):
        r = call(dashboard, "/api/token/"+path, host=main, method="POST", **kw)
        assert r.headers["X-Meta-Binding"] == "bound" and "no-store" in r.headers["Cache-Control"]
        assert r.json()["success"]
        return r.json()["data"]

    def bearer(key):
        return "sk-" + key.removeprefix("sk-")

    start = time.monotonic()
    for _ in range(2):
        assert call(unused, "/v1/files", 428).json()["error"]["code"] == "key_binding_required"
    assert bearer(reveal(f"{empty}/key")["key"]) == unused
    a = bearer(reveal(f"{fresh}/key")["key"])
    keys = reveal("batch/keys", json={"ids": [fresh, batch, foreign]})["keys"]
    assert set(keys) == {str(fresh), str(batch)} and bearer(keys[str(fresh)]) == a
    b = bearer(keys[str(batch)])
    assert len({a, b, old, unused}) == 4
    for key in (a, b, unused, old):
        for _ in range(15):
            assert "data" in call(key, "/v1/files").json()
    for _ in range(3):
        jobs = call(old, "/v1/videos?limit=2").json()["data"]
        assert len(jobs) == 2
    path = "/v1/videos/"+jobs[0]["id"]
    for host, endpoint in ((main, path), (meta, path), (main, "/muse"+path)):
        obj = call(old, endpoint, host=host).json()
        assert obj["data"]["url"] == "https://" + host + path + "/content"
    redirect = call(old, "/muse"+path+"/content", 307, main)
    assert redirect.headers["Location"] == path+"/content"
    print("PASS old and fresh keys, copy, batch, 60 file lists, three histories, three detail reads, redirect")
    payload = dict(model="muse-video-2.0", duration=4, prompt="qa", ratio="16:9")
    for status in (200, 429):
        r = call(old, "/v1/videos", status, method="POST", json=payload)
        if status == 200:
            assert r.json()["id"].startswith("task_")
    assert time.monotonic() - start < 60
    assert call(old, "/v1/videos?limit=1").json()["data"]
    assert "data" in call(old, "/v1/files").json()
    print("PASS first simulated model submission allowed, second limited, resource reads still available")


if __name__ == "__main__":
    run()
