"""Full customer deployment. Only disposable stock containers on an internal bridge."""

import hashlib
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy/full"))
from edge import CADDY, compose, docker, owned, render
from native import MODEL, Client


def original_or_ready_link(url, host, path):
    """Accept only this site's original URL or its exact, versioned playback hint."""
    assert re.fullmatch(r"/v1/videos/task_[A-Za-z0-9_-]{1,180}", path)
    expected = "https://" + host + path + "/content"
    assert isinstance(url, str) and (
        url == expected
        or re.fullmatch(re.escape(expected) + r"\?mvplay=[a-f0-9]{64}&mvlink=1", url)
    ), "unexpected video origin, task, path or version parameters"
    return url[len("https://" + host):]


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def isolated_prefix(project):
    # Separate rehearsals on the same engine can hash to the same /24. Read
    # address ranges only and leave every existing network untouched.
    ids = docker("network", "ls", "-q").split()
    ranges = docker("network", "inspect", "-f", "{{range .IPAM.Config}}{{.Subnet}} {{end}}", *ids)
    busy = [ipaddress.ip_network(s, strict=False) for s in ranges.split() if "/" in s and ":" not in s]
    for offset in range(80):
        prefix = "172.29." + str(112 + (int(project[-2:], 16) + offset) % 80) + "."
        candidate = ipaddress.ip_network(prefix + "0/24")
        if not any(candidate.overlaps(other) for other in busy):
            return prefix
    raise RuntimeError("No free subnet for the isolated test")


class Customer:
    stock = "v1.0.0-rc.53@sha256:23e75ce025da34f2cbb9e5f232fb5ee8db511e01d9ccc600771cf9e2e53cec3f"

    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.home = self.folder / "site"
        self.main = "gateway.example.com"
        self.compat = "meta.example.com"
        self.project = "kitqa" + hashlib.sha256(str(self.folder).encode()).hexdigest()[:10]
        self.host = self.project + "-new-api-1"
        self.network = self.project + "_default"
        self.authfile = self.folder / "fixture.json"
        self.ticket = None
        self.owns_stack = False

    def create(self):
        assert not self.folder.exists()
        self.folder.mkdir(mode=0o700)
        assert not docker("ps", "-aq", "--filter", "label=com.docker.compose.project=" + self.project)
        q = dict(
            username="qa" + secrets.token_hex(4),
            password=secrets.token_urlsafe(20),
            meta_key="fixture-ui-meta-13",
            port=port(),
        )
        self.authfile.write_text(json.dumps(q))
        self.authfile.chmod(0o600)
        src = (ROOT / "tests/docker-compose.yml").read_text().replace("newapi-meta-qa", self.project)
        src = src.replace("calciumion/new-api:" + Customer.stock, "calciumion/new-api:" + self.stock)
        src = src.replace("https://qa.test", "https://" + self.main)
        src = src.replace("172.29.83.1/32", "172.29.83.0/24")
        src = src.replace(
            "      - ./tests:/app:ro", "      - " + json.dumps(str(ROOT / "tests") + ":/app:ro")
        )
        src = src.replace(
            "python:3.12-alpine@sha256:cacea6413405af7efdaae645a67f890109dc8a3b5f138162491a2e56e87306a8",
            "python:3.13-slim-trixie",
        )
        src = src.replace("172.29.83.", isolated_prefix(self.project))
        (self.folder / "compose.yaml").write_text(src)
        (self.folder / "state-meta").mkdir()
        (self.folder / ".env").write_text(
            "".join(
                k + "=" + secrets.token_hex(24) + "\n"
                for k in ["DB_PASSWORD", "REDIS_PASSWORD", "CRYPTO_SECRET", "SESSION_SECRET"]
            )
        )
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-nodes",
                "-newkey",
                "rsa:2048",
                "-days",
                "2",
                "-keyout",
                "key.pem",
                "-out",
                "cert.pem",
                "-subj",
                "/CN=api.meta.ai",
                "-addext",
                "subjectAltName=DNS:api.meta.ai",
            ],
            cwd=self.folder,
            check=True,
            stderr=subprocess.DEVNULL,
        )
        (self.folder / "cert.pem").chmod(0o644)
        self.owns_stack = True
        self.compose("up", "-d", "--wait", "--wait-timeout", "140")
        assert json.loads(docker("network", "inspect", self.network))[0]["Internal"]
        self.guard()
        with closing(Client(self.host, 3000, self.main)) as c:
            assert not c.api("GET", "setup")["status"]
            c.api(
                "POST",
                "setup",
                dict(
                    username=q["username"],
                    password=q["password"],
                    confirmPassword=q["password"],
                    SelfUseModeEnabled=False,
                    DemoSiteEnabled=False,
                ),
            )
            self.ticket = c.login(q)
            c.login_session = False
            assert c.plugin() is None and not c.channels()
            net = json.loads(docker("network", "inspect", self.network))[0]["IPAM"]["Config"][0][
                "Subnet"
            ]
            for k, v in (
                ("ServerAddress", "https://" + self.main),
                ("RetryTimes", "0"),
                ("fetch_setting.ip_list", json.dumps([net])),
                ("fetch_setting.ip_filter_mode", "true"),
                ("fetch_setting.apply_ip_filter_for_domain", "true"),
                ("fetch_setting.allow_private_ip", "true"),
            ):
                c.api("PUT", "option/", dict(key=k, value=v))
        print("PASS fresh, stock", self.stock.split("@")[0], "isolated simulator", flush=True)

    def guard(self):
        assert json.loads(docker("network", "inspect", self.network))[0]["Internal"]
        c = json.loads(docker("inspect", self.host))[0]
        assert (
            set(c["NetworkSettings"]["Networks"]) == {self.network}
            and not c["HostConfig"]["PortBindings"]
        )
        assert c["Config"]["Image"] == "calciumion/new-api:" + self.stock
        return c["Id"]

    def compose(self, *args):
        return docker(
            "compose", "-p", self.project, "-f", self.folder / "compose.yaml", *args, timeout=250
        )

    @property
    def auth(self):
        data = json.loads(self.authfile.read_text())
        if self.ticket:
            data["access_token"] = self.ticket
        return data

    def run(self, cmd, *args, auth=False, fail=False, home=None):
        self.guard()
        params = [str(ROOT / "meta"), cmd, "--home", str(home or self.home), "--yes", *map(str, args)]
        if auth:
            params.append("--credentials-stdin")
        creds = self.auth
        if "--channel" in params or cmd == "upgrade":
            creds.pop("meta_key", None)
        if cmd == "install" and not (self.home / "site.json").exists():
            creds.pop("access_token", None)
        r = subprocess.run(
            params,
            cwd=ROOT,
            input=json.dumps(creds) if auth else "",
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=1500,
        )
        assert self.auth["password"] not in r.stdout and self.auth["meta_key"] not in r.stdout
        assert not self.ticket or self.ticket not in r.stdout
        if fail != bool(r.returncode):
            print(r.stdout[-1250:], flush=True)
            raise RuntimeError("unexpected result " + cmd)
        print("PASS", cmd, "refused" if fail else "OK", flush=True)
        return r.stdout

    def install(self):
        return self.run(
            "install",
            "--container",
            self.host,
            "--main",
            self.main,
            "--compat",
            self.compat,
            "--mode",
            "local",
            "--port",
            self.auth["port"],
            auth=True,
        )

    def request(
        self, path, key, method="GET", data=None, main=False, status=200, ctype="application/json",
        byte_range=None, video=False,
    ):
        conf = json.loads((self.home / "site.json").read_text())
        host = self.main if main else self.compat
        headers = {
            "Host": host,
            "Authorization": "Bearer " + key,
            "Origin": "https://" + host,
            "Content-Type": ctype,
            "X-Real-IP": "127.0.0.1",
        }
        if video:
            headers["Sec-Fetch-Dest"] = "video"
        if byte_range is not None:
            headers["Range"] = byte_range
        if conf["mode"] == "local":
            context = ssl.create_default_context(
                cafile=str(self.home / "tls/caddy/pki/authorities/local/root.crt")
            )
            conn = http.client.HTTPSConnection(host, conf["port"], context=context, timeout=40)
            conn._create_connection = lambda addr, timeout, src: socket.create_connection(
                ("127.0.0.1", conf["port"]), timeout
            )
        else:
            assert conf["mode"] == "proxy"
            conn = http.client.HTTPConnection("127.0.0.1", conf["port"], timeout=40)
        with closing(conn):
            if isinstance(data, dict):
                data = json.dumps(data).encode()
            conn.request(method, path, data, headers)
            r = conn.getresponse()
            body = r.read()
            if r.status != status:
                try:
                    reason = json.loads(body)["error"]["code"]
                except Exception:
                    reason = "unavailable"
                raise AssertionError((method, path[:15], status, r.status, reason))
            if "/key" in path:
                assert r.headers.get("X-Meta-Binding") == "bound"
            if byte_range is not None:
                return r.headers, body
            if status != 200 or path.partition("?")[0].endswith("/content"):
                return body
            return json.loads(body)

    def admin(self):
        a = Client(self.host, 3000, self.main)
        return a

    def issue(self, expected="2.3.13"):
        (self.folder / "state-meta/full").touch()
        with closing(self.admin()) as a:
            session = a.login(self.auth)
            assert a.plugin()["meta"]["version"] == expected
            (chan,) = a.channels()
            assert chan["models"] == MODEL and chan["test_model"] == "muse-catalog-check"
            models = a.api("GET", "channel/fetch_models/" + str(chan["id"]))
            assert MODEL in models and len(models) == 12
            uid = a.api("GET", "user/self")["id"]
            keys = []
            for _ in range(2):
                name = "qa" + secrets.token_hex(4)
                a.api(
                    "POST",
                    "token/",
                    dict(
                        name=name,
                        unlimited_quota=False,
                        remain_quota=2000000,
                        expired_time=-1,
                        model_limits_enabled=True,
                        model_limits=MODEL,
                        group="default",
                    ),
                )
                rows = a.api("GET", "token/?p=1&page_size=100")["items"]
                (row,) = [x for x in rows if x["name"] == name]
                k = self.request("/api/token/" + str(row["id"]) + "/key", session, "POST", {}, True)[
                    "data"
                ]["key"]
                keys.append("sk-" + k.removeprefix("sk-"))
            assert keys[0] != keys[1]
        print("PASS 12 model discovery, 1 model published, two distinct automatic bindings")
        return uid, *keys

    def mode(self, uid, mode):
        with closing(self.admin()) as a:
            session = a.login(self.auth)
            obj = self.request("/meta-admin/users", session, "POST", dict(user=uid, mode=mode), True)
            assert obj["user"] == uid and obj["mode"] == mode

    def upload(self, key):
        sample = (ROOT / "tests/samples/sample.mp4").read_bytes()
        b = secrets.token_hex(16)
        body = (
            (
                "--"
                + b
                + '\r\nContent-Disposition: form-data; name="purpose"\r\n\r\nuser_data\r\n--'
                + b
                + '\r\nContent-Disposition: form-data; name="file"; filename="clip.mp4"\r\n'
                + "Content-Type: video/mp4\r\n\r\n"
            ).encode()
            + sample
            + ("\r\n--" + b + "--\r\n").encode()
        )
        result = self.request("/v1/files", key, "POST", body, ctype="multipart/form-data; boundary=" + b)
        return "/v1/files/" + result["id"]

    def billing_errors(self, key):
        # Same request through both public Caddy routes. Do not replay it.
        payload = dict(model=MODEL, duration=4, prompt="https-billing-rejected",
                       previous_video={"video_url": "http://media.example.org/test.mp4"})
        for main in (True, False):
            raw = self.request("/v1/videos", key, "POST", payload, main=main, status=402)
            body = json.loads(raw)
            err = body if main else body["error"]
            assert "private-" not in str(body) and "http" not in str(body)
            assert err["code"] == "billing_not_configured", (main, sorted(body), err.get("code"))
            assert err["type"] == "billing_error" and err["retryable"] is False
            assert "账单" in err["message"]
            if main:
                assert "data" in body and body["data"] is None
        print("PASS both Caddy routes return billing errors without upstream private messages")

    def generate(self, a):
        # The catalog can see the DB update ahead of the relay's in-memory
        # route cache. Allow one configured 5 s cycle before the sole POST.
        time.sleep(5.5)
        # A new channel can take a cache sync to appear on the relay.
        # Wait on a read, never retry the actual submission.
        for _ in range(20):
            if MODEL in {m["id"] for m in self.request("/v1/models", a)["data"]}:
                break
            time.sleep(0.5)
        else:
            raise AssertionError("video model not routed after provisioning")
        resp = self.request(
            "/v1/videos", a, "POST", dict(model=MODEL, prompt="usage-text", duration=4, ratio="16:9")
        )
        path = "/v1/videos/" + resp["id"]
        for _ in range(75):
            result = self.request(path, a)
            if result["status"] == "completed":
                original_or_ready_link(result["data"]["url"], self.compat, path)
                assert result["usage"]["output_video_seconds"] == 4
                return path
            assert result["status"] != "failed"
            time.sleep(2)
        raise AssertionError("video timeout")

    def access(self, a, b, fp, vp, share=False):
        sample = (ROOT / "tests/samples/sample.mp4").read_bytes()
        for k, ok in [(a, True), (b, share)]:
            for path in (fp, vp):
                rows = self.request(path.rsplit("/", 1)[0], k)["data"]
                assert (path.split("/")[-1] in {r["id"] for r in rows}) == ok
                self.request(path, k, status=200 if ok else 404)
                raw = self.request(path + "/content", k, status=200 if ok else 404)
                if ok:
                    assert raw == sample
                if path == vp:
                    self.request(path + "/content", k, main=True, status=200 if ok else 404)
        print(
            "PASS account sharing" if share else "PASS key isolation",
            "file, history, both download domains",
        )

    def video_ranges(self, a, b, vp):
        sample = (ROOT / "tests/samples/sample.mp4").read_bytes()
        size = len(sample)
        marker = self.folder / "state-meta/ignore-video-range"
        path = vp + "/content"
        for main in (True, False):
            h, part = self.request(path, a, main=main, status=206, byte_range="bytes=7-26")
            assert h.get("Content-Range") == f"bytes 7-26/{size}" and part == sample[7:27]
        before = json.loads(self.run("playback-stats"))
        # The test origin is synthetic. A nonexistent rendition must be denied,
        # but its byte count should be visible without recording any request.
        for side, main in (("main", True), ("compat", False)):
            body = self.request(path + "?mvplay=" + "0" * 64, a, main=main, status=410, video=True)
            receipt = json.loads(self.run("playback-stats"))["edge_current_file"][side]
            assert receipt == {"responses": 1, "bytes_written": len(body), "status_206": 0}, receipt
            name = "/tmp/preview_" + side + ".jsonl"
            records = [json.loads(v) for v in compose(self.home, self.service(), "exec", "-T", "edge", "cat", name).splitlines()]
            record = records[-1]
            assert str(record.pop("rendition")) == "1"
            assert str(record.pop("transfer")) == "1" and len(record.pop("download_id")) == 32
            assert any(r.get("status") == 206 and r.get("download_id") for r in records)
            # Only Resources may issue an anonymous correlation id. No valid
            # representation was selected in this test, so there is no id.
            assert record.pop("preview_trace", None) in (None, "")
            assert record["status"] == 410 and set(record) <= {
                "ts", "level", "logger", "msg", "bytes_read", "duration", "size", "status"
            }, sorted(record)
        print("PASS both Caddy edge receipts exclude headers, paths, addresses and keep preview counters separate")
        assert before["enabled"] and before["native_206"] >= 2, before
        marker.touch()
        try:
            for main in (True, False):
                def read(spec, status=206, key=a, method="GET"):
                    return self.request(path, key, method, main=main, status=status, byte_range=spec)

                h, body = read("bytes=0-1", 200, method="HEAD")
                assert not body and h["Accept-Ranges"] == "bytes" and int(h["Content-Length"]) == size
                h, first = read("bytes=0-8191")
                assert h["Content-Range"] == f"bytes 0-8191/{size}" and len(first) == 8192
                h, last = read("bytes=8192-")
                assert h["Content-Range"] == f"bytes 8192-{size-1}/{size}" and first + last == sample
                h, tail = read("bytes=-73")
                assert tail == sample[-73:] and h["Content-Length"] == "73"
                h, body = read(f"bytes={size}-", 416)
                assert not body and h["Content-Range"] == f"bytes */{size}"
                for method in ("GET", "HEAD"):
                    h, _ = read("bytes=0-1", 404, b, method)
                    assert not h.get("Content-Range")
        finally:
            marker.unlink()
        after = json.loads(self.run("playback-stats"))
        assert after["media_gets"] == before["media_gets"] + 1, after
        assert after["starts"] == before["starts"] + 1, after
        assert after["estimated_saved_bytes"] - before["estimated_saved_bytes"] == 16384 + 3 * size
        assert after["origin_bytes"] - before["origin_bytes"] == size, after
        assert after["head_checks"] - before["head_checks"] == 7, after
        assert after["hits"] + after["joins"] - before["hits"] - before["joins"] == 7, after
        print("PASS one shared origin, seven authenticated reuses, both hosts")
        print("PASS both hosts, native 206 and ignored Range, HEAD, resume, suffix, 416, key isolation")

    def ledger(self):
        with closing(self.admin()) as a:
            a.login(self.auth)
            assert (
                a.plugin()["source_hash"]
                == hashlib.sha256((ROOT / "plugin.js").read_bytes()).hexdigest()
            )
            assert a.plugin()["enabled"] and a.plugin()["runtime_status"] == "registered"
            assert a.api("GET", "user/self")["used_quota"] == 160000
            keys = a.api("GET", "token/?p=1&page_size=100")["items"]
            assert sorted(t["used_quota"] for t in keys) == [0, 160000]
            (chan,) = a.channels()
            assert chan["status"] == 1 and chan["used_quota"] == 160000
            logs = a.api("GET", "log/?p=1&page_size=100")["items"]
            assert [(x["type"], x["quota"]) for x in logs if x["type"] in (2, 6)] == [(2, 160000)]
            prices = [
                a.api("GET", "option/model_pricing?model=" + m)["entries"][0]["configured"]
                for m in (MODEL, "muse-catalog-check")
            ]
            assert prices[1]["ModelPrice"] == 0
            assert MODEL in a.api("GET", "channel/fetch_models/" + str(chan["id"]))
        print("PASS simulator, 4s, user / keys / channel / logs 160000 quota, no duplicate charges")
        return chan["id"], chan["models"], chan["settings"], prices

    def previous(self):
        rev = "7e14452dff2a02f467f1926cbb18cd597088bd62"
        p = subprocess.run(["git", "show", rev + ":plugin.js"], cwd=ROOT, capture_output=True)
        if p.returncode:
            print("SKIP older plugin (shallow clone), checking same-version upgrade")
            return
        assert (
            hashlib.sha256(p.stdout).hexdigest()
            == "06bbec04246868cfbc66c9c51cba91eff4c4ec15c950dd1271a228178fc17e3b"
        )
        with closing(self.admin()) as a:
            a.login(self.auth)
            a.api("POST", "plugin/task", dict(source=p.stdout.decode(), remark="QA previous"))
            a.api("POST", "plugin/task/meta-muse-video/activate", dict(version="2.3.0"))
            assert a.plugin()["meta"]["version"] == "2.3.0"
        print("PASS previous plugin activated, ready for upgrade")

    def service(self):
        return json.loads((self.home / "site.json").read_text())

    def stopped(self, original, disabled):
        assert original == self.guard()
        assert not owned(self.service()) and (self.home / "data/meta.db").is_file()
        assert (self.home / "data/meta.db.binding-key").stat().st_size == 32
        assert list((self.home / "backups").glob("*-uninstall-*.tar"))
        with closing(self.admin()) as a:
            a.login(self.auth)
            assert a.channels()[0]["status"] == (2 if disabled else 1)
            assert a.plugin()["enabled"] != disabled
        print("PASS uninstall, native host unchanged, data kept, disable =", disabled)

    def lifecycle(self):
        self.create()
        original = self.guard()
        self.run("detect")
        self.install()
        self.install()
        self.run("check")
        cfg = self.service()
        assert set(owned(cfg)) == {"edge", "resources"}
        assert self.guard() == original
        direct = render(
            (ROOT / "deploy/resources/Caddyfile.example").read_text(), dict(cfg, mode="direct")
        )
        conf = self.folder / "Caddyfile.direct"
        conf.write_text(direct)
        docker(
            "run",
            "--rm",
            "--network",
            "none",
            "-v",
            str(conf) + ":/etc/caddy/Caddyfile:ro",
            CADDY,
            "caddy",
            "validate",
            "--config",
            "/etc/caddy/Caddyfile",
            quiet=True,
        )
        print("PASS direct TLS config validation only")
        uid, a, b = self.issue()
        f = self.upload(a)
        v = self.generate(a)
        self.access(a, b, f, v, share=True)
        self.mode(uid, "token")
        self.access(a, b, f, v)
        self.video_ranges(a, b, v)
        self.request(f, b, "DELETE", status=404)
        self.billing_errors(a)
        ledger = self.ledger()
        self.run("backup")
        (p,) = (self.home / "backups").glob("*-manual-*.tar")
        self.run("verify", p)
        for secret in (self.auth["password"], self.auth["meta_key"], a, b, self.ticket):
            assert secret.encode() not in p.read_bytes()
        bad = self.folder / "bad.tar"
        bad.write_bytes(p.read_bytes()[:-7])
        Path(str(bad) + ".sha256").write_text(hashlib.sha256(p.read_bytes()).hexdigest() + "  bad.tar\n")
        assert "备份校验失败" in self.run("restore", bad, fail=True)
        self.previous()
        self.run("upgrade", "--playback", "off", auth=True)
        assert json.loads(self.run("playback-stats")) == {"enabled": False}
        self.request(v + "/content", a, byte_range="bytes=7-26", status=206)
        self.run("upgrade", "--manual", "--playback", "on")
        assert json.loads(self.run("playback-stats"))["enabled"]
        assert self.ledger() == ledger
        self.access(a, b, f, v)
        self.request(f, a, "DELETE")
        self.request(f, a, status=404)
        self.run("restore", p)
        self.access(a, b, f, v)
        # Recovery must also work if the site's original pairing material was lost.
        compose(self.home, self.service(), "stop", "resources")
        (self.home / "data/meta.db.binding-key").unlink()
        self.run("upgrade", auth=True, fail=True)
        self.run("restore", p)
        assert list(self.home.glob("data.previous-*"))
        self.access(a, b, f, v)
        self.run("uninstall", "--disable", auth=True)
        self.stopped(original, True)
        self.install()
        assert self.ledger() == ledger
        self.access(a, b, f, v)
        self.run("uninstall")
        self.stopped(original, False)
        self.home = self.folder / "fresh"
        self.run(
            "restore",
            p,
            "--recover",
            "--main",
            self.main,
            "--compat",
            self.compat,
            "--container",
            self.host,
            "--mode",
            "proxy",
            "--port",
            port(),
        )
        self.run("check")
        self.access(a, b, f, v)
        assert self.ledger() == ledger
        with closing(self.admin()) as client:
            client.login(self.auth)
            client.api("PUT", "channel/", dict(id=ledger[0], settings='{"plugin_config":{}}'))
        self.run("upgrade", "--channel", str(ledger[0]), auth=True)
        assert self.ledger() == ledger
        self.run("uninstall", "--disable", auth=True, fail=True)
        self.access(a, b, f, v)
        assert self.ledger() == ledger
        print("PASS existing channel kept, domains filled, automatic retirement refused")
        self.run("uninstall")
        self.stopped(original, False)
        print("PASS restore to blank directory on the same identity store, proxy mode")

    def cleanup(self):
        if not self.owns_stack:
            return
        for home in [self.folder / "fresh", self.folder / "site"]:
            if not (home / "site.json").exists():
                continue
            cfg = json.loads((home / "site.json").read_text())
            assert cfg["container"] == self.host and self.project.startswith("kitqa")
            if owned(cfg):
                compose(home, cfg, "down", "--timeout", "15")
            prefix = "local/newapi-meta-" + cfg["site"] + ":"
            for tag in docker("image", "ls", "--format", "{{.Repository}}:{{.Tag}}").splitlines():
                if tag.startswith(prefix):
                    docker("image", "rm", tag)
        self.compose("down", "--volumes", "--timeout", "15")
        print("PASS only disposable containers, volumes and per-site images removed")


if __name__ == "__main__":
    if not __debug__ or os.getenv("QA_SIMULATOR") != "isolated":
        raise SystemExit("Use QA_SIMULATOR=isolated python3 tests/full_e2e.py")
    with tempfile.TemporaryDirectory(prefix="newapi-meta-qa-") as tmp:
        customer = Customer(Path(tmp) / "customer")
        try:
            customer.lifecycle()
        finally:
            customer.cleanup()
