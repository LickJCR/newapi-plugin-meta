"""Mac/HTTPS acceptance. No generation. Upload and remove only an owned test file."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import re
import requests

def check(primary, compat, bearer):
    if not __debug__ or not bearer or not all(re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,63}", x) for x in (primary, compat)):
        raise ValueError("Use two trusted DNS names, a test key and normal Python assertions")
    session = requests.Session()
    session.trust_env = False

    def call(path, site=compat, method="GET", codes=(200,), auth=True, **kw):
        headers = {"X-Forwarded-Host": "spoof.invalid", "X-Edge-IP": "192.0.2.200"}
        if auth:
            headers["Authorization"] = "Bearer " + bearer
        response = session.request(method, "https://" + site + path, headers=headers,
                                   allow_redirects=False, timeout=90, **kw)
        assert response.status_code in codes, (method, site, path.split("?")[0][:16], response.status_code)
        return response

    first = {m["id"] for m in call("/v1/models", primary).json()["data"]}
    assert first == {m["id"] for m in call("/v1/models").json()["data"]}
    print("PASS catalogs", len(first))
    for endpoint in ("/v1/files", "/v1/videos"):
        call(endpoint, codes=(401,403), auth=False)
    jobs = []
    path = "/v1/videos?limit=5"
    for page in range(20):
        v = call(path).json()
        assert v["object"] == "list"
        jobs.extend(v["data"])
        if not v["has_more"]:
            break
        assert re.fullmatch(r"[\w-]+", v["cursor"])
        path = "/v1/videos?limit=5&cursor=" + v["cursor"]
    assert len(set(j["id"] for j in jobs)) == len(jobs)
    print("PASS private history", len(jobs), "jobs", page+1, "pages")
    done = next((x for x in jobs if x["status"] == "completed"),None)
    if done:
        assert re.fullmatch(r"task_[A-Za-z0-9_-]+",done["id"])
        path = "/v1/videos/" + done["id"]
        assert done["data"]["url"] == "https://" + compat + path + "/content"
        digests = set()
        for site in (primary, compat):
            url = call(path,site).json()["data"]["url"]
            assert url == "https://" + site + path + "/content"
            call(path+"/content",site,codes=(401,403,404),auth=False)
            media = call(path+"/content",site).content
            assert b"ftyp" in media[:48]
            digests.add(sha256(media).hexdigest())
        assert len(digests) == 1
        assert call("/muse"+path,primary).json()["data"]["url"] == "https://" + primary + path + "/content"
        print("PASS links, authenticated downloads",len(media),"bytes",next(iter(digests))[:12])
    sample = (Path(__file__).parent / "samples/sample.mp4").read_bytes()
    files = "/v1/files"
    uploaded = call(files,method="POST",files={"file":("verification.mp4",sample,"video/mp4")},
                    data={"purpose":"user_data","expires_after[anchor]":"created_at","expires_after[seconds]":"3600"}).json()
    assert re.fullmatch(r"file-[0-9]{20,42}",uploaded["id"])
    path = files+"/"+uploaded["id"]
    try:
        assert uploaded["expires_at"]-uploaded["created_at"] == 3600
        assert uploaded["id"] in {x["id"] for x in call(files+"?purpose=user_data&limit=25").json()["data"]}
        assert call(path).json() == uploaded
        assert call(path+"/content").content == sample
        call(path+"/content",auth=False,codes=(401,403))
        print("PASS file upload, list, metadata, expiry, authenticated content",len(sample),"bytes")
    finally:
        assert call(path,method="DELETE").json()["deleted"]
    call(path,codes=(404,))
    call(path+"/content",codes=(404,))
    print("PASS deletion and access revocation")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("primary")
    parser.add_argument("compat")
    args=parser.parse_args()
    check(args.primary,args.compat,os.environ["NEW_API_TOKEN"])
