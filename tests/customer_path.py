"""Stock rc.53, same site through plugin, URL rewrite, then isolated resources.

Only test doubles are the Meta origin, DNS and the certificate issuer. No live
credentials. SQL is read-only test evidence, never used by the product.
"""

import hashlib
import http.client
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from full_e2e import CADDY, MODEL, ROOT, Customer, docker, port
from native import CHECK, PRICES

SAMPLE = (ROOT / "tests/samples/sample.mp4").read_bytes()
BASE = "/v1/videos"
CLIP = {"video_url": "https://media.example.org/sample.mp4"}


class Journey(Customer):
    @property
    def front(self):
        return self.project + "-front"

    def request(
        self,
        path,
        key="",
        method="GET",
        data=None,
        main=False,
        status=200,
        ctype="application/json",
        byte_range=None,
        video=False,
    ):
        host = self.main if main else self.compat
        ctx = ssl.create_default_context(
            cafile=str(self.folder / "tls/caddy/pki/authorities/local/root.crt")
        )
        conn = http.client.HTTPSConnection(host, context=ctx, timeout=45)
        conn._create_connection = lambda addr, timeout, src: socket.create_connection(
            ("127.0.0.1", self.tls_port), timeout
        )
        headers = {"Content-Type": ctype, "Origin": "https://" + host}
        if key:
            headers["Authorization"] = "Bearer " + key
        if video:
            headers["Sec-Fetch-Dest"] = "video"
        if byte_range is not None:
            headers["Range"] = byte_range
        with closing(conn):
            if isinstance(data, dict):
                data = json.dumps(data).encode()
            conn.request(method, path, data, headers)
            r = conn.getresponse()
            body = r.read()
            if status != r.status:
                try:
                    reason = json.loads(body)["error"]["code"]
                except Exception:
                    reason = "no error code"
                raise AssertionError((host, method, path[:12], status, r.status, reason))
            if byte_range is not None:
                return r.headers, body
            if status != 200 or path.endswith("/content"):
                return body
            return json.loads(body)

    def sql(self, query):
        assert query.startswith("SELECT ") and ";" not in query and self.owns_stack
        return self.compose("exec", "-T", "db", "psql", "-Umuse", "-dmuse", "-AXqt", "-c", query)

    def original_keys(self):
        with closing(self.admin()) as admin:
            admin.login(self.auth)
            rows = admin.api("GET", "token/?p=1&page_size=50")["items"]
            keys = [
                "sk-" + admin.api("POST", f"token/{t['id']}/key", {})["key"].removeprefix("sk-")
                for t in sorted(rows, key=lambda r: r["id"])
            ]
            assert len(set(keys)) == len(keys) == 2
            return keys

    def submit(self, key, mode, main=False, prefix=False, **params):
        path = ("/muse" if prefix else "") + BASE
        resp = self.request(
            path,
            key,
            "POST",
            dict(model=MODEL, prompt=mode, duration=4, ratio="16:9", **params),
            main,
        )
        assert resp["id"].startswith("task_")
        if not main or prefix:
            assert resp["type"] == "video" and str(resp["seconds"]) == "4"
        else:
            assert "type" not in resp and "seconds" not in resp
        return BASE + "/" + resp["id"]

    def wait(self, key, path, main=False, failure=False):
        for _ in range(85):
            r = self.request(path, key, main=main)
            if r["status"] in ("failed", "completed"):
                assert r["status"] == ("failed" if failure else "completed")
                if not failure:
                    assert self.request(path + "/content", key, main=main) == SAMPLE
                return r
            time.sleep(2)
        raise AssertionError("video timeout")

    def extra(self):
        # Enable the optional text/image set using the published prices. Include
        # an unrelated original channel and price as a control for upgrades.
        spec = json.loads((ROOT / "examples/prices-usd.json").read_text())
        models = (ROOT / "examples/models-9.txt").read_text().strip()
        with closing(self.admin()) as admin:
            admin.login(self.auth)
            (chan,) = admin.channels()
            assert chan["models"] == MODEL and chan["test_model"] == CHECK
            assert len(admin.api("GET", "channel/fetch_models/" + str(chan["id"]))) == 12
            prices = []
            for name in models.split(",") + ["journey-other"]:
                if name == MODEL:
                    continue
                row = admin.api("GET", "option/model_pricing?model=" + name)["entries"][0]
                price = (
                    {"ModelPrice": 0.002}
                    if name == "journey-other"
                    else {
                        "billing_setting.billing_mode": "tiered_expr",
                        "billing_setting.billing_expr": spec["model_expressions"][name],
                    }
                )
                prices.append(dict(model_name=name, expected_version=row["version"], pricing=price))
            admin.api("PATCH", "option/model_pricing", dict(changes=prices))
            admin.api(
                "PUT",
                "option/",
                dict(
                    key="tool_price_setting.prices",
                    value=json.dumps(spec["tool_price_setting.prices"]),
                ),
            )
            admin.api("PUT", "channel/", dict(id=chan["id"], models=models))
            other = dict(
                type=1,
                name="Control",
                key=self.auth["meta_key"],
                status=1,
                auto_ban=0,
                base_url="https://api.meta.ai",
                models="journey-other",
                group="default",
                model_mapping=json.dumps({"journey-other": "muse-spark-1.3"}),
            )
            admin.api("POST", "channel/", dict(mode="single", channel=other))
            assert len(admin.channels()) == 1
        time.sleep(6)

    def models(self, key, main):
        expected = set((ROOT / "examples/models-9.txt").read_text().strip().split(","))
        catalog = {r["id"] for r in self.request("/v1/models", key, main=main)["data"]}
        assert catalog == expected | {"journey-other"}, catalog
        assert CHECK not in catalog
        return sorted(expected)

    def regression(self, key, main):
        for name in self.models(key, main) + (["journey-other"] if main else []):
            if name == MODEL:
                continue
            if name.startswith("muse-image"):
                result = self.request(
                    "/v1/images/generations",
                    key,
                    "POST",
                    dict(model=name, prompt="qa-one", n=1),
                    main,
                )
                assert result["data"][0]["b64_json"]
            else:
                result = self.request(
                    "/v1/chat/completions",
                    key,
                    "POST",
                    dict(model=name, messages=[dict(role="user", content="qa-100000")]),
                    main,
                )
                assert result["usage"]["prompt_tokens"] == 100000
        print(
            "PASS six text, two image and catalog", self.main if main else self.compat, flush=True
        )

    def evidence(self):
        # Read only within this test's newly created PostgreSQL service. No
        # secret, encrypted value or per-row digest is logged or committed.
        self.guard()
        queries = {
            "channels": """SELECT (to_jsonb(c)-'settings'-'used_quota'-'test_time'-'response_time') ||
                jsonb_build_object('settings', CASE WHEN s->'plugin_config'='{}'::jsonb
                THEN s-'plugin_config' ELSE s END)
                FROM channels c CROSS JOIN LATERAL (SELECT (coalesce(nullif(c.settings,'')::jsonb,'{}')
                #- '{plugin_config,primary_domain}') #- '{plugin_config,compat_domain}' AS s) q ORDER BY id""",
            "keys": "SELECT to_jsonb(t)-'remain_quota'-'used_quota'-'accessed_time' FROM tokens t ORDER BY id",
            "pricing": "SELECT key,value FROM options WHERE key LIKE '%rice%' OR key LIKE '%atio%' OR key LIKE 'billing_setting.%' ORDER BY key",
            "tasks": "SELECT to_jsonb(t) FROM tasks t ORDER BY id",
            "logs": "SELECT to_jsonb(l) FROM logs l WHERE type IN (2,6) ORDER BY id",
            "balances": """SELECT quota, used_quota,
                (SELECT array_agg((remain_quota,used_quota) ORDER BY id) FROM tokens),
                (SELECT array_agg(used_quota ORDER BY id) FROM channels)
                FROM users ORDER BY id""",
        }
        result = {}
        for key, query in queries.items():
            value = self.sql(query)
            assert value, key
            result[key] = hashlib.sha256(value.encode()).hexdigest()
        return result

    def reload(self, content):
        f = self.folder / "front"
        candidate = f / "candidate"
        candidate.write_text(content)
        docker(
            "exec",
            self.front,
            "caddy",
            "validate",
            "--config",
            "/etc/caddy/candidate",
            "--adapter",
            "caddyfile",
            quiet=True,
        )
        candidate.replace(f / "Caddyfile")
        docker(
            "exec", self.front, "caddy", "reload", "--config", "/etc/caddy/Caddyfile", quiet=True
        )
        time.sleep(1)

    def compatibility(self, folder=ROOT):
        src = subprocess.check_output(
            [sys.executable, "scripts/render_caddy.py", self.compat, self.host + ":3000"],
            cwd=folder,
            text=True,
        )
        old = self.folder / "front/Caddyfile"
        existing = old.read_text()
        assert self.compat not in existing
        (self.folder / "original.caddy").write_text(existing)
        self.reload(existing + "\n" + src)

    def nginx_check(self):
        # Exercise the alternate front without opening another host port.
        conf = self.folder / "front.conf"
        conf.write_text(
            "server { listen 80;\n"
            + (self.home / "runtime/front.docker.nginx").read_text()
            + "\n}\n"
        )
        nginx = docker(
            "run",
            "--rm",
            "-d",
            "--network",
            self.network,
            "-v",
            f"{conf}:/etc/nginx/conf.d/default.conf:ro",
            "nginx:alpine@sha256:1ed1b0e1d7652937d6cbdaf4018c7b6fc009a7dd6c3047351e2eddda745de43f",
        )
        try:
            docker("exec", nginx, "nginx", "-t", quiet=True)
            probe = """
import http.client, sys
for host, path in [(sys.argv[1], '/api/status'), (sys.argv[2], '/v1/files'), (sys.argv[2], '/api/status')]:
    conn = http.client.HTTPConnection('127.0.0.1', timeout=8)
    conn.request('GET', path, headers={'Host': host})
    print(conn.getresponse().status)
    conn.close()
"""
            result = docker(
                "run",
                "--rm",
                "--network",
                "container:" + nginx,
                "python:3.13-slim-trixie",
                "python",
                "-c",
                probe,
                self.main,
                self.compat,
            )
            assert result.split() == ["200", "401", "404"], result
        finally:
            docker("stop", "--time", "8", nginx)
        print("PASS Docker Nginx front 200 / 401 / 404", flush=True)

    def delta(self, before):
        after = self.evidence()
        diff = [k for k in before if before[k] != after[k]]
        assert not diff, diff
        print("PASS unchanged", ", ".join(before), flush=True)

    def balance(self):
        return tuple(
            map(
                int,
                self.sql("""SELECT -quota,used_quota,
            (SELECT -sum(remain_quota) FROM tokens),(SELECT sum(used_quota) FROM tokens),
            (SELECT sum(used_quota) FROM channels),
            (SELECT coalesce(sum(CASE type WHEN 2 THEN quota ELSE -quota END),0) FROM logs WHERE type in (2,6))
            FROM users WHERE id=1""").split("|"),
            )
        )

    def charged(self, before, cost):
        for _ in range(18):
            delta = tuple(x - y for x, y in zip(self.balance(), before))
            if delta == (cost,) * len(before):
                return
            time.sleep(1)
        raise AssertionError((cost, delta))

    def compat_jobs(self, a, b):
        before = self.balance()
        flag = self.folder / "state-meta/hold-external"
        flag.touch(exist_ok=False)
        try:
            edit = self.submit(a, "https-edit", reference_videos=[CLIP])
            extend = self.submit(b, "https-extend", previous_video=CLIP)
            failed = self.submit(a, "https-policy", previous_video=CLIP)
            self.charged(before, 3 * 1360000)
            print("PASS HTTPS edit, extend, failure reserved 3 x 1360000", flush=True)
        finally:
            flag.unlink()
        for k, path in ((a, edit), (b, extend)):
            r = self.wait(k, path)
            assert r["usage"]["input_video_seconds"] == r["usage"]["output_video_seconds"] == 4
        err = self.wait(a, failed, failure=True)
        assert err["error"]["retryable"] is False
        self.charged(before, 640000)
        assert self.sql(
            "SELECT quota FROM tasks WHERE status='SUCCESS' AND action IN ('video_edit','video_extension') ORDER BY id"
        ).splitlines() == ["320000", "320000"]
        print("PASS two partial refunds and one full refund, 640000 net", flush=True)

        return [edit, extend, failed]

    def old_videos(self, a, b, paths, strict):
        # Ordering here is creation order, not completion order.
        for k in (a, b):
            owned = {p for owner, p in zip([a, b, a, b, a], paths) if k == owner or not strict}
            seen = set()
            query = BASE + "?limit=2"
            for _ in range(len(paths)):
                items = self.request(query, k)
                seen.update(BASE + "/" + x["id"] for x in items["data"])
                if not items["has_more"]:
                    break
                query = BASE + "?limit=2&cursor=" + items["cursor"]
            assert seen == owned, (len(seen), len(owned))
            for path in paths:
                for main, domain in ((True, self.main), (False, self.compat)):
                    if path in owned:
                        row = self.request(path, k, main=main)
                        if path == paths[-1]:
                            assert row["status"] == "failed"
                            continue
                        assert row["data"]["url"] == "https://" + domain + path + "/content"
                        assert self.request(path + "/content", k, main=main) == SAMPLE
                    else:
                        self.request(path, k, main=main, status=404)
                        self.request(path + "/content", k, main=main, status=404)
        print(
            "PASS both domains, historical pages and permissions",
            "token" if strict else "account",
            flush=True,
        )

    def ui(self, phase):
        cfg = dict(self.auth, port=self.tls_port, uid=self.uid, phase=phase)
        cfg.pop("access_token", None)
        subprocess.run(
            ["node", ROOT / "tests/customer_ui.cjs"],
            input=json.dumps(cfg).encode(),
            check=True,
            timeout=90,
        )
        print("PASS rc.53 browser", phase, flush=True)

    def create_front(self):
        f = self.folder / "front"
        f.mkdir()
        self.tls_port = port()
        (f / "Caddyfile").write_text(
            GLOBAL + self.main + " {\n reverse_proxy " + self.host + ":3000\n}\n"
        )
        # The stock application has no host port. Only this TLS entry is on loopback.
        self.front_net = docker("network", "create", self.project + "-public")
        self.front_id = docker(
            "run",
            "--rm",
            "-d",
            "--name",
            self.front,
            "--network",
            self.front_net,
            "--network",
            self.network,
            "-v",
            f"{f}:/etc/caddy:ro",
            "-v",
            f"{self.folder}/tls:/data",
            "-p",
            f"127.0.0.1:{self.tls_port}:443",
            CADDY,
        )
        for _ in range(100):
            try:
                if self.request("/api/status", main=True)["data"]["version"].endswith("rc.53"):
                    return
            except OSError:
                time.sleep(0.15)
        raise AssertionError("test TLS gateway failed")

    def basic(self):
        self.create()
        self.original = self.guard()
        (self.folder / "state-meta/full").touch()
        with closing(self.admin()) as admin:
            admin.login(self.auth)
            self.uid = admin.api("GET", "user/self")["id"]
        self.create_front()
        self.ui("install")
        self.ui("pricing")
        with closing(self.admin()) as admin:
            admin.login(self.auth)
            plugin = admin.plugin()
            assert (
                plugin["enabled"] and plugin["active"] and plugin["runtime_status"] == "registered"
            )
            assert (
                plugin["source_hash"]
                == hashlib.sha256((ROOT / "plugin.js").read_bytes()).hexdigest()
            )
            (chan,) = admin.channels()
            self.channel = chan["id"]
            assert (chan["priority"], chan["weight"], chan["remark"]) == (
                9,
                3,
                "Keep existing note",
            )
            assert json.loads(chan["setting"])["pass_through_body_enabled"]
            # Keep both explicit defaults and non-default settings across the migration.
            opts = json.loads(chan["settings"])
            assert opts["allow_speed"] is False
            opts.update(
                allow_safety_identifier=True, upstream_model_update_ignored_models=["sam-3.1"]
            )
            admin.api("PUT", "channel/", dict(id=self.channel, settings=json.dumps(opts)))
            for name, expected in PRICES.items():
                row = admin.api("GET", "option/model_pricing?model=" + name)["entries"][0]
                assert row["model_name"] == name
                assert all(row["configured"].get(k) == v for k, v in expected.items())
        self.ui("keys")
        a, b = self.original_keys()
        assert self.sql("SELECT remain_quota FROM tokens ORDER BY id").splitlines() == [
            "12000000",
            "12000000",
        ]
        assert self.sql("SELECT count(*) FROM tasks") == "0"
        assert self.sql("SELECT used_quota FROM users WHERE id=1") == "0"
        assert [x["id"] for x in self.request("/v1/models", a, main=True)["data"]] == [MODEL]
        assert self.request("/muse/v1/check", a, "POST", {"model": MODEL}, True)["listed"]
        before = self.balance()
        p = self.submit(a, "usage-text", main=True)
        q = self.submit(b, "usage-text", main=True, prefix=True)
        self.extra()
        self.wait(a, p, main=True)
        self.wait(b, q, main=True)
        self.charged(before, 320000)
        self.regression(a, True)
        print("PASS original two keys, standard and enhanced paths, 320000 net", flush=True)
        return a, b, [p, q]

    def upgrade_path(self, a, b, paths):
        before = self.evidence()
        self.compatibility()
        self.request("/api/status", status=404)
        self.request(BASE, a, status=404)
        self.request("/v1/files", b, status=404)
        self.delta(before)
        for k, path in zip((a, b), paths):
            self.wait(k, path)
        self.regression(b, False)
        paths.extend(self.compat_jobs(a, b))
        assert self.sql("SELECT count(*) FROM tasks WHERE action != 'muse_check'") == "5"
        assert self.sql("SELECT count(*) FROM tasks WHERE action='muse_check' AND quota=0") == "1"
        self.run("detect")
        before = self.evidence()
        self.run(
            "install",
            "--channel",
            self.channel,
            "--container",
            self.host,
            "--main",
            self.main,
            "--compat",
            self.compat,
            "--mode",
            "proxy",
            "--port",
            self.auth["port"],
            auth=True,
        )
        self.run("check")
        self.delta(before)
        assert self.guard() == self.original and self.service()["channel"] == self.channel
        self.reload(GLOBAL + (self.home / "runtime/front.docker.caddy").read_text())
        assert self.request("/api/status", main=True)["success"]
        self.request("/api/status", status=404)
        self.request("/v1/files", status=401)
        self.nginx_check()
        self.old_videos(a, b, paths, False)
        self.ui("admin")
        self.mode(self.uid, "token")
        self.old_videos(a, b, paths, True)
        self.video_ranges(a, b, paths[0])
        assert self.original_keys() == [a, b]
        self.delta(before)
        print("PASS five older jobs including one failure, same balances after reads", flush=True)

    def resources(self, a, b):
        self.regression(a, True)
        self.regression(b, False)
        fp = self.upload(a)
        assert self.request(fp + "/content", a) == SAMPLE
        self.request(fp, b, "DELETE", status=404)
        clip = {"file_id": fp.rsplit("/", 1)[-1]}
        before = self.balance()
        edit = self.submit(a, "usage-lower", reference_videos=[clip])
        extend = self.submit(a, "usage-higher", previous_video=clip)
        own = self.submit(b, "usage-text")
        for key, job in ((a, edit), (a, extend), (b, own)):
            self.wait(key, job)
        self.charged(before, 840000)
        assert self.sql(
            "SELECT quota FROM tasks WHERE status='SUCCESS' AND action IN ('video_edit','video_extension','text_to_video') ORDER BY id DESC LIMIT 3"
        ).splitlines() == ["160000", "420000", "260000"]
        # Check individual reservations and corrections. Net quota alone
        # would not catch an overcharge that masks a missing supplement.
        entries = self.sql(
            "SELECT CASE type WHEN 2 THEN quota ELSE -quota END FROM logs "
            "WHERE model_name='muse-video-2.0' AND type IN (2,6) AND quota>0"
        )
        assert sorted(map(int, entries.splitlines())) == sorted(
            [160000] * 3
            + [1360000] * 3
            + [-1040000] * 2
            + [-1360000]
            + [320000] * 2
            + [-60000, 100000]
        )
        print("PASS 8 video reservations, 4 refunds, 1 supplement, 1800000 net", flush=True)
        self.access(a, b, fp, edit)
        self.request(own, a, main=True, status=404)
        self.mode(self.uid, "account")
        self.access(a, b, fp, extend, share=True)
        self.mode(self.uid, "token")
        before = self.evidence()
        self.run("backup")
        (p,) = (self.home / "backups").glob("*-manual-*.tar")
        self.run("verify", p)
        self.run("upgrade", auth=True)
        self.access(a, b, fp, edit)
        self.request(fp, a, "DELETE")
        self.request(fp, a, status=404)
        self.run("restore", p)
        self.access(a, b, fp, edit)
        self.delta(before)
        assert self.guard() == self.original
        print("PASS 8 jobs, files, edit/extend, billing, backup, upgrade and restore", flush=True)

    def cleanup(self):
        if getattr(self, "front_id", None):
            docker("stop", "--time", "8", self.front_id)
        if getattr(self, "front_net", None):
            docker("network", "rm", self.front_net)
        super().cleanup()


GLOBAL = "{\n local_certs\n auto_https disable_redirects\n}\n"


if __name__ == "__main__":
    if not __debug__ or os.getenv("QA_SIMULATOR") != "isolated":
        raise SystemExit("Use QA_SIMULATOR=isolated python3 -B tests/customer_path.py")
    with tempfile.TemporaryDirectory(prefix="meta-journey-") as folder:
        customer = Journey(Path(folder) / "site")
        try:
            a, b, paths = customer.basic()
            customer.upgrade_path(a, b, paths)
            customer.resources(a, b)
        finally:
            customer.cleanup()
