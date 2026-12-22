"""Real stock gateway with a disposable, internal fake Meta. Never uses a site key."""

from contextlib import closing
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

from full_e2e import Customer, ROOT
from native import KEY, MODEL, PRICES

IMAGES = ["muse-image-1.0", "muse-image-2.0"]
CHAT = "muse-spark-1.3"
STOCK = {
    "47": "v1.0.0-rc.47@sha256:938fa2713d4946723c9e9ce3076351c33f7770699fec92d23f3a26fd95791026",
    "51": "v1.0.0-rc.51@sha256:d6effcdbc58175494765c0cc5954bdacb2300516eec79ba1a9c61f9b9fae7b49",
    "53": Customer.stock,
}
# Issued inside this QA project. Pass the bearer through stdin only.
SEND = r"""
import http.client, json, sys
token, path, req, files = json.load(sys.stdin)
headers={"Host":"gateway.example.com", "Authorization":"Bearer "+token, "Content-Type":"application/json"}
if files:
    from pathlib import Path
    boundary='----qa-image-file'
    def field(n,v,file=False):
        disp='Content-Disposition: form-data; name="'+n+'"'
        if file: disp+='; filename="image.png"\r\nContent-Type: image/png'
        return ('--'+boundary+'\r\n'+disp+'\r\n\r\n').encode()+v+b'\r\n'
    body=b''.join(field(k,str(v).encode())for k,v in req.items())
    for name in files:body+=field(name,Path("/app/samples/sample.png").read_bytes(),True)
    body+=('--'+boundary+'--\r\n').encode()
    headers['Content-Type']='multipart/form-data; boundary='+boundary
else:
    body=json.dumps(req).encode()
c=http.client.HTTPConnection('new-api',3000,timeout=20)
c.request("POST" if req else "GET",path,body if req else None,headers)
r=c.getresponse()
data=r.read()
try: payload=json.loads(data)
except ValueError:payload={'events':data.decode()[:1024]}
print(json.dumps([r.status,payload]))
"""


def masked(src, missing=("attachments", "paramOverride")):
    # A test-only host surface for registration. The real hooks stay intact.
    signature = "function hostMode() {"
    assert src.count(signature) == 1 and all(name not in src for name in missing)
    return src.replace(signature, f"""const testHost=utils;
{signature}
  const utils=Object.create(null);
  for(const k of Object.keys(testHost)) {{
    if(!{json.dumps(missing)}.includes(k)) utils[k]=testHost[k];
  }}""")


def custom_host(source, mode):
    # Simulate a fork with backported task support, but no recognizable hints.
    # Never patch the gateway. Request hooks retain the real host's tools.
    return source.replace('const RUN_MODE = "auto";', f'const RUN_MODE = "{mode}";').replace(
        "function hostMode() {", """function hostMode() {
  const utils = Object.create(null);
  if (RUN_MODE!=="auto") throw new Error("probe in forced mode");""")


class ImageGateway(Customer):
    def provision_images(self, simulate_missing, previous=None, *, custom=False):
        self.split_prices = os.getenv("QA_SPLIT_IMAGE_PRICES") == "1"
        source = (previous or (ROOT / "plugin.js")).read_text()
        old_233 = previous and hashlib.sha256(source.encode()).hexdigest() == (
            "d2fac990ecb06738afdd93d7791aaa13d56c04f450899a4bd44958312c7f4d04"
        )
        if previous and not old_233:
            assert not simulate_missing
            assert hashlib.sha256(source.encode()).hexdigest() == (
                "68e474a49225d59b463b151ed1221b7bf39ac78e63624906e091cad39a6c844d"
                if self.stock == STOCK["51"]
                else "25adfbc229d7a872805ba15764c42967ce44958388ecfa045341e86b60d58008"
            )
        if custom:
            assert not previous and not simulate_missing and self.stock == STOCK["51"]
            source = custom_host(source, "images")
        if simulate_missing:
            source = masked(source)
        with closing(self.admin()) as client:
            client.login(self.auth)
            client.activate(source, ("2.3.3" if old_233 else "2.3.2") if previous else ("2.3.13-images.1" if custom else "2.3.13"))
            record = client.plugin()
            digest = hashlib.sha256(source.encode()).hexdigest()
            assert record["source_hash"] == digest
            meta = record["meta"]
            tasks = not meta.get("relay")
            assert tasks == (
                custom or self.stock == STOCK["47"]
                or (bool(previous) and not old_233 and self.stock == STOCK["51"])
            )
            self.tasks = tasks
            selected = [MODEL] + IMAGES + ([] if tasks else [CHAT])
            models = ",".join(selected)
            assert sorted(meta["models"]) == sorted([MODEL] + (IMAGES if tasks else []))
            assert len(meta.get("relay") or []) == (0 if tasks else 7)
            print(
                "PASS",
                "simulated missing" if simulate_missing else "original upload",
                digest,
                "tasks" if tasks else "provider",
            )
            changes = []
            for name in selected:
                row = client.api("GET", "option/model_pricing?model=" + name)[
                    "entries"
                ][0]
                if name == MODEL:
                    pricing = PRICES[MODEL]
                elif name == CHAT:
                    pricing = {"ModelPrice": 0.01}
                else:
                    task_price = 'tier("image", u("image_count") * 0.01)'
                    relay_price = 'tier("image", fixed(0.01)) * image_count'
                    pricing = {
                        "billing_setting.billing_mode": "tiered_expr",
                        "billing_setting.billing_expr": task_price
                        if tasks and not self.split_prices
                        else relay_price,
                    }
                    if tasks:
                        pricing["billing_setting.plugin_billing_expr"] = {
                            KEY: task_price
                        }
                changes.append(
                    dict(
                        model_name=name,
                        expected_version=row["version"],
                        pricing=pricing,
                    )
                )
            client.api("PATCH", "option/model_pricing", dict(changes=changes))
            channel = dict(
                type=61,
                name="Meta",
                key=self.auth["meta_key"],
                base_url="https://api.meta.ai",
                models=models,
                group="default",
                status=1,
                auto_ban=0,
                setting=json.dumps(
                    dict(task_plugin_key=KEY, pass_through_body_enabled=True)
                ),
            )
            client.api("POST", "channel/", dict(mode="single", channel=channel))
            if not tasks:
                (self.folder / "state-meta/full").touch()
                found = client.api("GET", "channel/fetch_models/1")
                assert len(found) == 12 and set(selected) <= set(found), found
                print("PASS dynamic catalog, 12 read, 4 selected")
            client.api(
                "POST",
                "token/",
                dict(
                    name="image-qa",
                    unlimited_quota=False,
                    remain_quota=15000000,
                    expired_time=-1,
                    model_limits_enabled=True,
                    model_limits=models,
                    group="default",
                ),
            )
            tid = client.api("GET", "token/?p=1&page_size=50")["items"][0]["id"]
            self.token = "sk-" + client.api("POST", "token/" + str(tid) + "/key", {})[
                "key"
            ].removeprefix("sk-")
        time.sleep(7)
        print("PASS image model scope, prices and channel")

    def upgrade(self):
        def snapshot():
            # Check identity and stored pricing without printing credentials.
            return self.compose(
                "exec",
                "-T",
                "db",
                "psql",
                "-Umuse",
                "-dmuse",
                "-AXqt",
                "-c",
                """SELECT id,md5(key),models,setting,status FROM channels ORDER BY id;
                SELECT id,md5(key),model_limits FROM tokens ORDER BY id;
                SELECT key,md5(value) FROM options WHERE key LIKE 'billing_setting.%' ORDER BY key;
                SELECT task_id,status,quota FROM tasks ORDER BY task_id;""",
            )

        old_tasks = self.tasks
        model = IMAGES[1]
        req = dict(
            model=model, prompt="qa-image-task-partial", n=2, response_format="b64_json"
        )

        def generate():
            before = self.balance()
            status, data = self.post("/v1/images/generations", req)
            self.assert_cost(before, 5000 if status == 200 else 0)
            if status == 200:
                assert len(data["data"]) == 1
            return status, (data.get("error") or {}).get("code")

        assert generate()[0] == 200
        saved = snapshot()
        source = (ROOT / "plugin.js").read_text()
        with closing(self.admin()) as c:
            c.login(self.auth)
            c.activate(source, "2.3.13")
            self.tasks = not c.plugin()["meta"].get("relay")
            assert self.tasks == (self.stock == STOCK["47"])
            assert saved == snapshot()
            print("PASS retained channel, keys, pricing, prior task rows")
            status, code = generate()
            print("after upgrade with previous formula", status, code)
            if self.split_prices:
                assert status == 200
                print("PASS split pricing without repricing")
            elif old_tasks and not self.tasks:
                assert status == 200 or code == "model_price_error"
                changes = []
                for name in IMAGES:
                    row = c.api("GET", "option/model_pricing?model=" + name)["entries"][
                        0
                    ]
                    changes.append(
                        dict(
                            model_name=name,
                            expected_version=row["version"],
                            pricing={
                                "billing_setting.billing_mode": "tiered_expr",
                                "billing_setting.billing_expr": 'tier("image", fixed(0.01)) * image_count',
                            },
                        )
                    )
                c.api("PATCH", "option/model_pricing", dict(changes=changes))
                time.sleep(7)
                assert generate()[0] == 200
                print("PASS switched to relay pricing on both images")
            else:
                assert status == 200

    def balance(self):
        result = self.compose(
            "exec",
            "-T",
            "db",
            "psql",
            "-Umuse",
            "-dmuse",
            "-AXqt",
            "-c",
            """SELECT -quota, used_quota, (SELECT -remain_quota FROM tokens WHERE name='image-qa'),
            (SELECT used_quota FROM tokens WHERE name='image-qa'), (SELECT used_quota FROM channels WHERE id=1),
            (SELECT COALESCE(sum(CASE type WHEN 2 THEN quota ELSE -quota END),0) FROM logs WHERE type in (2,6))
            FROM users WHERE id=1""",
        )
        return tuple(map(int, result.split("|")))

    def assert_cost(self, before, cost):
        for _ in range(16):
            delta = tuple(a - b for a, b in zip(self.balance(), before))
            if delta == (cost,) * 6:
                return
            time.sleep(1)
        raise AssertionError((cost, delta))

    def post(self, path, body, files=()):
        r = subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                self.project + "-ui-meta-1",
                "python",
                "-B",
                "-c",
                SEND,
            ],
            input=json.dumps([self.token, path, body, files]),
            text=True,
            timeout=40,
            check=True,
            stdout=subprocess.PIPE,
        )
        status, resp = json.loads(r.stdout)
        assert self.token not in r.stdout and self.auth["meta_key"] not in r.stdout
        return status, resp

    def error_routes(self):
        before = self.balance()
        req = dict(model=MODEL, duration=4, prompt="https-billing-rejected",
                   previous_video={"video_url": "http://media.example.org/test.mp4"})
        status, out = self.post("/muse/v1/videos", req)
        err = out.get("error") or {}
        assert status == 402 and err.get("code") == "billing_not_configured", (status, err)
        assert err["type"] == "billing_error" and err["retryable"] is False
        assert "账单" in err["message"] and "private-" not in str(out)
        self.assert_cost(before, 0)
        print("PASS 402 video native, billing_not_configured, retryable false, net zero")
        if self.tasks:
            return
        chat = dict(model=CHAT, messages=[dict(role="user", content="qa-team-billing")])
        image = dict(model=IMAGES[1], prompt="qa-team-billing", response_format="b64_json")
        for path, body in [
            ("chat/completions", chat),
            ("messages", dict(chat, max_tokens=30)),
            ("responses", dict(model=CHAT, input="qa-team-billing")),
            ("images/generations", image),
            ("images/edits", dict(image, model=IMAGES[0], images=[{"image_url":"data:image/png;base64,YQ=="}])),
        ]:
            for stream in [False, True]:
                status, result = self.post("/v1/" + path, dict(body, stream=stream))
                raw = json.dumps(result,ensure_ascii=False)
                assert status == 402 and "账单" in raw, (path, stream, status, raw[:256])
                assert not any(x in raw for x in ("private-", "team_id", "example.invalid"))
                self.assert_cost(before, 0)
            print("PASS 402", path, "stream and plain, no billing link, net zero")
        for path, expected in [("chat/completions","mock stream"), ("messages","mock messages")]:
            before = self.balance()
            status, result = self.post("/v1/"+path, dict(chat, stream=True, max_tokens=30,
                messages=[dict(role="user",content="Hello")]))
            assert status == 200 and expected in str(result), (path, status, str(result)[:220])
            self.assert_cost(before, 5000)
            print("PASS successful SSE",path, "charged once")

    def images(self):
        if not self.tasks:
            before = self.balance()
            status, data = self.post(
                "/v1/chat/completions",
                dict(model=CHAT, messages=[dict(role="user", content="Hello")]),
            )
            assert (
                status == 200
                and data["choices"][0]["message"]["content"] == "mock answer"
            ), status
            assert data["usage"]["total_tokens"] == 27
            self.assert_cost(before, 5000)
            print("PASS native chat relay and usage on same channel")
        for name in IMAGES:
            for op, variant, n, count, files in [
                ("generations", "two", 2, 2, []),
                ("generations", "partial", 2, 1, []),
                ("edits", "inline", 1, 1, []),
                ("edits", "pair", 1, 1, ["image", "image"]),
                ("generations", "empty", 1, 0, []),
                ("generations", "bad-input", 1, 0, []),
            ]:
                before = self.balance()
                b = dict(
                    model=name,
                    prompt="qa-image-task-" + variant,
                    n=n,
                )
                if not self.tasks:
                    b["response_format"] = "b64_json"
                if variant == "inline":
                    b["images"] = [dict(image_url="data:image/png;base64,YQ==")]
                status, data = self.post("/v1/images/" + op, b, files)
                error = data.get("error") or {}
                assert status == 200 if count else 400 <= status < 500, (
                    name,
                    variant,
                    status,
                    str(error)[:260],
                )
                if count:
                    assert len(data["data"]) == count and all(
                        x["b64_json"] == "YQ==" for x in data["data"]
                    )
                    assert data["usage"]["total_tokens"] == 8
                self.assert_cost(before, count * 5000)
                print("PASS", name, variant, status, count * 5000)
            if self.tasks:
                hits = self.folder / "state-meta/model_access"
                before = self.balance()
                prior = hits.read_text().count("POST /v1/images/")
                for extra in [
                    dict(stream=True),
                    dict(n=0),
                    dict(images=[dict(file_id="unowned")]),
                ]:
                    status, _ = self.post(
                        "/v1/images/generations",
                        dict(model=name, prompt="unsupported", **extra),
                    )
                    assert 400 <= status < 500, status
                self.assert_cost(before, 0)
                assert hits.read_text().count("POST /v1/images/") == prior
                print("PASS rejected locally", name)

    def videos(self):
        before = self.balance()
        for reason in ("rejected", "policy-rejected"):
            status, rejected = self.post(
                "/muse/v1/videos",
                dict(
                    model=MODEL,
                    prompt="https-" + reason,
                    duration=4,
                    previous_video={
                        "video_url": "http://media.example.org/previous.mp4"
                    },
                ),
            )
            err = rejected.get("error", {})
            assert status == 400 and err.get("retryable") is False, (
                status,
                str(err)[:160],
            )
            assert "private-upstream" not in json.dumps(rejected)
            assert err["code"] in ("invalid_request", "content_policy_violation")
            self.assert_cost(before, 0)
            print("PASS", reason, err["code"], "no leaked upstream message, zero net")
        hold = self.folder / "state-meta/hold-external"
        hold.touch(exist_ok=False)
        jobs = []
        try:
            for op, path, key in [
                ("edit", "/v1/videos", "reference_videos"),
                ("extend", "/muse/v1/videos", "previous_video"),
            ]:
                clip = dict(
                    video_url="http://media.example.org:80/test.mp4?a=1&sig=A%2B%2F%3D"
                )
                req = dict(
                    model=MODEL,
                    prompt="https-plain-" + op,
                    duration=4,
                    reference_images=[
                        dict(image_url="http://media.example.org/still.png")
                    ],
                    reference_audios=[
                        dict(audio_url="http://media.example.org/input.wav")
                    ],
                )
                req[key] = [clip] if op == "edit" else clip
                status, result = self.post(path, req)
                assert status == 200, (status, str(result.get("error"))[:190])
                jobs.append(path + "/" + result["id"])
            self.assert_cost(before, 2720000)
        finally:
            hold.unlink()
        for item in jobs:
            for _ in range(85):
                status, result = self.post(item, None)
                assert status == 200 and result["status"] != "failed", status
                if result["status"] == "completed":
                    assert result["usage"]["input_video_seconds"] == 4
                    break
                time.sleep(2)
            else:
                raise AssertionError("video not complete")
        self.assert_cost(before, 640000)
        print("PASS HTTP edit and extension, 2720000 reserved, 640000 settled")

    def refund(self):
        """Distinguish submit rejection from a refund on a previously accepted job."""
        before = self.balance()
        path = "/muse/v1/videos"
        payload = dict(
            model=MODEL,
            duration=4,
            previous_video={"video_url": "http://media.example.org/previous.mp4"},
        )
        status, body = self.post(path, dict(payload, prompt="https-billing-rejected"))
        assert status == 402 and body.get("error") and not body.get("id"), status
        assert "private-upstream-billing-message" not in json.dumps(body)
        self.assert_cost(before, 0)
        print("PASS HTTP submit billing rejection, 402, no task id, zero net")

        hold = self.folder / "state-meta/hold-external"
        hold.touch(exist_ok=False)
        try:
            status, job = self.post(path, dict(payload, prompt="https-policy"))
            assert status == 200 and job["id"]
            self.assert_cost(before, 1360000)
        finally:
            hold.unlink()
        poll = path + "/" + job["id"]
        for _ in range(85):
            status, final = self.post(poll, None)
            assert status == 200 and final["status"] != "completed"
            if final["status"] == "failed":
                break
            time.sleep(2)
        else:
            raise AssertionError("Expected an accepted video job to fail")
        self.assert_cost(before, 0)
        for _ in range(2):
            status, result = self.post(poll, None)
            assert status == 200 and result["status"] == "failed"
        self.assert_cost(before, 0)
        print("PASS HTTP async failure, 1360000 reserved, 1360000 refunded, stable after replay")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "mask":
        which = sys.argv[2]
        assert which in ("attachments", "paramOverride", "both")
        source = (ROOT / "plugin.js").read_text()
        sys.stdout.write(masked(source) if which == "both" else masked(source, [which]))
        raise SystemExit(0)
    if not __debug__ or os.getenv("QA_SIMULATOR") != "isolated":
        raise SystemExit("Only disposable simulator tests")
    version = sys.argv[1]
    previous = (
        Path(sys.argv[3])
        if len(sys.argv) == 4 and sys.argv[2] == "--upgrade-from"
        else None
    )
    assert previous or sys.argv[2:] in ([], ["--simulate-missing"])
    with tempfile.TemporaryDirectory(prefix="meta-task-qa-") as tmp:
        q = ImageGateway(Path(tmp) / "customer")
        q.stock = STOCK[version]
        try:
            q.create()
            q.provision_images(sys.argv[2:] == ["--simulate-missing"], previous)
            if previous:
                q.upgrade()
            q.error_routes()
            if not previous:
                q.images()
                q.videos()
                q.refund()
        finally:
            q.cleanup()
