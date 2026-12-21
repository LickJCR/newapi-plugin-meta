"""Offline safeguards for the isolated Meta Resources installer."""

import errno
import hmac
import http.client
import io
import json
import os
import sqlite3
import sys
import tarfile
import tempfile
import time
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy/full"))
import edge
import manage
from archive import DB, KEY, sha, snapshot, unpack, validate, write
from edge import LABEL, check_cfg, check_name, network, owned, render, snippets, verify_host_bridge
from manage import locked, preview_receipts, verify_release, playback_diagnosis
from native import Client


class Offline(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name).resolve()
        self.cfg = dict(
            site="1" * 20,
            main="gateway.example.org",
            compat="meta.example.org",
            container="gateway-1",
            network="gateway_private",
            mode="proxy",
            port=18088,
            upstream_port=3000,
        )
        self.data = self.root / "data"

    def seed(self):
        self.data.mkdir()
        secret = os.urandom(32)
        (self.data / KEY).write_bytes(secret)
        (self.data / KEY).chmod(0o600)
        runtime = self.root / "runtime"
        runtime.mkdir()
        for name in ["Caddyfile", "plugin.js"]:
            (runtime / name).write_bytes(b"offline")
        with closing(sqlite3.connect(self.data / DB)) as con:
            con.execute("pragma user_version=1")
            con.execute("create table binding_site(singleton integer primary key,marker blob)")
            con.execute(
                "insert into binding_site values(1,?)", (hmac.digest(secret, b"meta/site/v1", "sha256"),)
            )
            for table in ("files", "video", "policies", "members", "shares", "key_bindings"):
                con.execute("create table " + table + "(id integer primary key)")
            con.commit()
        self.target = self.root / "target"
        self.target.mkdir()

    def test_wal(self):
        self.seed()
        with closing(sqlite3.connect(self.data / DB)) as con:
            con.execute("pragma journal_mode=wal")
            con.execute("insert into files values(1)")
            con.commit()
            self.assertTrue((self.data / (DB + "-wal")).is_file())
            path = snapshot(self.root, self.cfg, "test")
        cfg, m = unpack(path, self.target, self.cfg["site"])
        self.assertEqual(self.cfg, cfg)
        self.assertEqual(m["counts"]["files"], 1)
        self.assertEqual((self.target / KEY).stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_online_backup_is_verified_before_publish(self):
        self.seed()
        (self.root / "site.json").write_text(json.dumps(self.cfg))
        db = self.data / DB
        with closing(sqlite3.connect(db)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("INSERT INTO files VALUES (1)")
            writer.commit()
            def copy(dst):
                with closing(sqlite3.connect(dst)) as out:
                    writer.backup(out)
                writer.execute("INSERT INTO files VALUES (2)")
                writer.commit()
            path = snapshot(self.root, self.cfg, "upgrade", online=copy)
            self.assertEqual(writer.execute("SELECT count(*) FROM files").fetchone(), (2,))
        _, manifest = unpack(path, self.target, self.cfg["site"])
        self.assertEqual(manifest["counts"]["files"], 1)
        self.assertEqual(manifest["format"], 1)

    def test_online_failure_does_not_publish(self):
        self.seed()
        (self.root / "site.json").write_text(json.dumps(self.cfg))
        def full(dst):
            dst.write_bytes(b"partial")
            raise OSError(errno.ENOSPC, "simulated full disk")
        with self.assertRaises(OSError) as failure:
            snapshot(self.root, self.cfg, "upgrade", online=full)
        self.assertEqual(failure.exception.errno, errno.ENOSPC)
        self.assertEqual(list((self.root / "backups").iterdir()), [])
        def truncated(dst):
            dst.write_bytes(b"SQLite")
        def changed(dst):
            dst.write_bytes((self.data / DB).read_bytes())
            (self.data / KEY).write_bytes(os.urandom(32))
        for write_copy in (truncated, changed):
            with self.assertRaises((ValueError, sqlite3.DatabaseError)):
                snapshot(self.root, self.cfg, "upgrade", online=write_copy)
            self.assertEqual(list((self.root / "backups").iterdir()), [])

    def test_probe_drains_all_four_responses_including_denials(self):
        replies = []
        for status, data in ((200, b'{"success":true}'), (200, b'x' * 16027),
                             (401, b'unauthorized'), (404, b'not found')):
            sock = Mock()
            sock.makefile.return_value = io.BytesIO(
                f"HTTP/1.1 {status} test\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data)
            response = http.client.HTTPResponse(sock)
            response.begin()
            replies.append(response)
        with patch("manage.http.client.HTTPConnection") as client:
            client.return_value.getresponse.side_effect = replies
            manage.probe(self.cfg, self.root)
        self.assertEqual([r.length for r in replies], [0] * 4)

    def test_probe_limits_and_truncation(self):
        for size, payload in [(20, b"truncated"), (None, b"x" * ((1 << 20) + 1)), (1 << 22, b"")]:
            r = Mock(length=size)
            r.read.return_value = payload
            with self.assertRaises(ValueError):
                manage.probe_body(r)

    def test_slow_chunked_probe(self):
        # Delay the last part until after the probe has received the status.
        # Each request must stay open through the terminating zero chunk.
        completed = []
        checks = [
            (self.cfg["main"], "/api/status", 200),
            (self.cfg["main"], "/meta-admin/users", 200),
            (self.cfg["compat"], "/v1/files", 401),
            (self.cfg["compat"], "/api/status", 404),
        ]

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                host, path, code = checks[len(completed)]
                if (self.headers["Host"], self.path) != (host, path):
                    self.send_error(500)
                    return
                self.send_response(code)
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Connection", "close")
                self.end_headers()
                for body in (b'{"success":true}', b" " * 8192, b" " * 8192):
                    time.sleep(0.01)
                    self.wfile.write(b"%x\r\n" % len(body) + body + b"\r\n")
                self.wfile.write(b"0\r\n\r\n")
                completed.append((host, path, code))

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            worker.start()
            try:
                manage.probe(dict(self.cfg, port=server.server_port), self.root)
            finally:
                server.shutdown()
                worker.join(timeout=2)
        self.assertEqual(completed, checks)

    def test_reuse_excludes_gateway_but_checks_data_and_actual_runtime(self):
        spec = edge.compose_spec(self.root, self.cfg, "test")
        (self.root / "compose.json").write_text(json.dumps(spec))
        stamp = dict(service=manage.service_config(spec), build="a", image="original")
        self.cfg["resource_record"] = stamp
        spec["services"]["edge"]["image"] = "changed"
        with patch("manage.docker", return_value="healthy"), patch("manage.resource_record") as inspect:
            inspect.return_value = stamp
            self.assertTrue(manage.reusable(self.root, self.cfg, "test", spec, "a"))
            self.assertFalse(manage.reusable(self.root, self.cfg, "test", spec, "b"))
            inspect.return_value = dict(stamp, image="changed")
            with self.assertRaisesRegex(ValueError,"漂移"):
                manage.reusable(self.root, self.cfg, "test", spec, "a")
            spec["services"]["resources"]["environment"]["META_PLAYBACK"] = "off"
            self.assertFalse(manage.reusable(self.root, self.cfg, "test", spec, "a"))

    def test_wrong_site(self):
        self.seed()
        path = snapshot(self.root, self.cfg, "test")
        with self.assertRaisesRegex(ValueError, "不属于本站"):
            unpack(path, self.target, "2" * 20)

    def test_mismatched_pair(self):
        self.seed()
        (self.data / KEY).write_bytes(os.urandom(32))
        with self.assertRaisesRegex(ValueError, "不匹配"):
            validate(self.data)

    def test_changed_payload_even_with_new_sidecar(self):
        self.seed()
        path = snapshot(self.root, self.cfg, "test")
        path.write_bytes(path.read_bytes().replace(b"offline", b"invalid"))
        Path(str(path) + ".sha256").write_text(sha(path) + "  " + path.name)
        with self.assertRaisesRegex(ValueError, "内文件"):
            unpack(path, self.target)

    def test_unsafe_archive(self):
        self.seed()
        for i, entries in enumerate([["../leak"], [KEY, KEY], ["link"]]):
            path = self.root / (str(i) + ".tar")
            with tarfile.open(path, "w") as t:
                for name in entries:
                    info = tarfile.TarInfo(name)
                    info.size = 1
                    if name == "link":
                        info.name = DB
                        info.type = tarfile.SYMTYPE
                        info.linkname = "/tmp/invalid"
                    t.addfile(info, io.BytesIO(b"x"))
            Path(str(path) + ".sha256").write_text(sha(path) + "  " + path.name)
            with self.assertRaises(ValueError):
                unpack(path, self.target)
            self.assertFalse((self.root / "leak").exists())

    def test_collision_and_lock(self):
        with locked(self.root):
            with self.assertRaisesRegex(ValueError, "已有管理命令"):
                with locked(self.root):
                    self.fail()
        (self.root / "data").symlink_to(self.root)
        with self.assertRaises(ValueError), locked(self.root):
            self.fail()
        (self.root / "data").unlink()
        (self.root / "unknown").touch()
        with self.assertRaises(ValueError), locked(self.root):
            self.fail()

    def test_endpoint_validation(self):
        for domain in [
            "127.0.0.1",
            "*.invalid",
            "a\nb.com",
            "a.io:8000",
            "user@a.com",
            "a.com/path",
            "https://a.com",
            "a.example {",
            "a..com",
        ]:
            with self.assertRaises(ValueError):
                check_name(domain, True)
        with self.assertRaises(ValueError):
            check_cfg(dict(self.cfg, main=self.cfg["compat"]))
        with self.assertRaises(ValueError):
            check_cfg(dict(self.cfg, container="-v"))
        template = (ROOT / "deploy/resources/Caddyfile.example").read_text()
        for mode in ("direct", "proxy", "local"):
            text = render(template, dict(self.cfg, mode=mode))
            self.assertNotIn("example.com", text)
            self.assertIn(self.cfg["main"], text)
            self.assertIn(self.cfg["compat"], text)
            self.assertIn("gateway-1:3000", text)
            self.assertNotIn("{$", text)
            self.assertEqual(mode == "local", "tls internal" in text)

            self.assertIn("log_skip @skipPreviewLog", text)
            self.assertIn("request delete", text)
            self.assertIn("resp_headers delete", text)
            self.assertEqual(text.count("import meta_preview_route preview_"), 2)
            preview = text.split("handle @metaPreview {", 1)[1].split("\n}", 1)[0]
            self.assertIn("flush_interval 1ms", preview)
            self.assertIn("log_append preview_trace {http.response.header.X-Meta-Trace}", preview)
            self.assertNotIn("flush_interval -", preview)
            self.assertIn("header_up X-Edge-IP", preview)

    def test_playback_diagnosis(self):
        self.assertIn("未启用", playback_diagnosis({}))
        d = {"enabled": True, "preview": {"available": True, "indexed": 2},
             "timing_ms": {"preview_head": {"p50": 71, "p95": 115}}, "extra": "must-never-leak"}
        report = playback_diagnosis(d)
        self.assertIn("原片 HEAD P50 71 ms", report)
        self.assertIn("索引成功 2", report)
        self.assertNotIn("must-never-leak", report)

    def test_joined_download_receipts(self):
        leader = dict(id="first", status=206, written=2, result="complete")
        joined = dict(id="resume", opened_by="first", status=206, written=100, result="complete",
                      elapsed_ms=1100, wait_data_ms=1020, diagnosis="origin_wait")
        data = {"downloads": {"recent": [leader, joined]}}
        record = dict(download_id="first", logger="http.log.access.meta_download_bridge",
                      duration=1.009, status=200, size=8888, method="GET")
        manage.download_receipts(json.dumps(record), "bridge", data)
        self.assertEqual(joined["bridge_ms"], 1009)
        self.assertNotIn("bridge_bytes", joined)
        record.update(download_id="resume", logger="http.log.access.preview_compat",
                      status=206, size=100, duration=1.117)
        manage.download_receipts(json.dumps(record), "compat", data)
        self.assertEqual((joined["edge_ms"], joined["edge_result"]), (1117, "matched"))
        self.assertIn("等待上游数据", manage.slow_downloads([joined]))
        joined.update(diagnosis="normal", elapsed_ms=75)
        self.assertIn("入口到客户", manage.slow_downloads([joined]))
        joined.update(edge_result="edge_mismatch", edge_ms=45)
        self.assertIn("入口交付异常", manage.slow_downloads([joined]))

    def test_edge_receipts(self):
        row = {"logger": "http.log.access.preview_main", "size": 42, "status": 206}
        lines = "\n".join(json.dumps(r) for r in (row, dict(row, size=-1), dict(row, size=1, status=499),
                                               dict(row, size=True), dict(row, logger="other"), None))
        self.assertEqual(preview_receipts(lines + '\n{"', "main"),
                         {"responses": 2, "bytes_written": 43, "status_206": 1})
        self.assertEqual(preview_receipts(lines, "compat")["responses"], 0)

    def test_front_locations(self):
        snippets(self.cfg, self.root)
        snippets(self.cfg, self.root, bridge=True)
        for kind in ("caddy", "nginx"):
            host = (self.root / ("front." + kind)).read_text()
            bridge = (self.root / ("front.docker." + kind)).read_text()
            alias = "npmeta-" + self.cfg["site"] + "-entry:8080"
            self.assertIn("127.0.0.1:18088", host)
            self.assertNotIn(alias, host)
            self.assertNotIn("127.0.0.1:", bridge)
            self.assertIn(alias, bridge)
        self.assertIn("resolver 127.0.0.11", bridge)

    def test_existing_channel(self):
        client = Mock(spec=Client)
        client.plugin.return_value = {"in_flight_count": 0}
        cfg = dict(self.cfg, channel=7)
        row = dict(
            id=7,
            name="original",
            status=2,
            base_url="https://api.meta.ai",
            settings='{"allow_speed":false,"plugin_config":{"catalog_target":"any"}}',
        )
        client.channels.side_effect = lambda: [dict(row)]
        client.prepare.side_effect = lambda c, a: Client.prepare(client, c, a)

        # Exercise a setting changed while waiting for activation.
        def update(*_):
            row["settings"] = (
                '{"limit":0,"allow_speed":false,"plugin_config":{"catalog_target":"any"}}'
            )

        client.activate.side_effect = update

        def write(method, path, data):
            self.assertEqual((method, path), ("PUT", "channel/"))
            self.assertEqual(set(data), {"id", "settings"})
            self.assertEqual(data["id"], 7)
            row.update(data)

        client.api.side_effect = write

        def apply():
            Client.provision(client, cfg, {}, "source", "2.3.1", lambda: None)

        apply()
        self.assertEqual(
            row["settings"],
            '{"allow_speed":false,"limit":0,"plugin_config":'
            '{"catalog_target":"any","compat_domain":"meta.example.org",'
            '"primary_domain":"gateway.example.org"}}',
        )
        client.activate.side_effect = None
        apply()
        client.api.assert_called_once()
        client.prices.assert_not_called()
        self.assertEqual(row["status"], 2)
        cfg["compat"] = "new.example.org"
        with self.assertRaisesRegex(ValueError, "已有其他域名"):
            apply()
        client.api.assert_called_once()
        row["settings"] = '{"allow_speed":false}'
        client.api.side_effect = lambda m, p, data: row.update(
            settings=data["settings"].replace('"allow_speed":false,', "")
        )
        with self.assertRaisesRegex(ValueError, "其他设置回读不符"):
            apply()

    def test_network_and_project_ownership(self):
        raw = '01234 true {"site": {}}'
        with patch("edge.docker", side_effect=[raw, '{"3000/tcp":[{"HostIp":"0.0.0.0"}]}']):
            with self.assertRaisesRegex(ValueError, "对外发布"):
                network("gateway-1", None)
        with patch("edge.docker", side_effect=["other", json.dumps({LABEL: "2" * 20})]):
            with self.assertRaisesRegex(ValueError, "来源不明"):
                owned(self.cfg)

    def test_host_bridge(self):
        cfg = dict(
            self.cfg,
            mode="direct",
            host_bridge=19200,
            port=19201,
            main="api.example.org",
            compat="example.org",
        )
        base = ROOT / "deploy/resources"
        raw = render(
            (base / "Caddyfile.example").read_text(), cfg, (base / "host-bridge.Caddyfile").read_text()
        )
        self.assertEqual(raw.count("header_up CF-Connecting-IP {remote_host}"), 2)
        self.assertEqual(raw.count("max_size 96MB"), 2)
        self.assertIn("bind unix//config/meta-link/newapi.sock", raw)
        self.assertIn("127.0.0.1:19200", raw)
        self.assertIn("127.0.0.1:19201", raw)
        self.assertNotIn("18080", raw)
        self.assertNotIn("gateway-1:", raw)
        with patch(
            "edge.docker", return_value='{"3000/tcp":[{"HostIp":"127.0.0.1","HostPort":"19200"}]}'
        ):
            verify_host_bridge(cfg)
            with self.assertRaises(ValueError):
                verify_host_bridge(dict(cfg, host_bridge=19202))
        for alt in (dict(mode="local"), dict(port=19200), dict(host_bridge=9080), dict(port=443)):
            with self.assertRaises(ValueError):
                check_cfg(dict(cfg, **alt))

    def test_probe_channel_prompt(self):
        from manage import probe_key

        directory = self.root / "probe"
        directory.mkdir()
        with patch("manage.probe_folder", return_value=directory), patch("os.geteuid", return_value=0), \
             patch("os.fchown"), patch("sys.stdin.isatty", return_value=True), \
             patch("getpass.getpass", return_value="fixture-test-key-only") as read_key, \
             patch("builtins.input", side_effect=["", "-2", "invalid", "8"]), patch("builtins.print"):
            for _ in range(3):
                with self.assertRaises(ValueError):
                    probe_key(self.cfg, None)
            read_key.assert_not_called()
            probe_key(self.cfg, None)
            self.assertTrue((directory / "channel-8.key").is_file())
            read_key.assert_called_once()
        with patch("os.geteuid", return_value=0), patch("sys.stdin.isatty", return_value=False):
            with self.assertRaisesRegex(ValueError, "--channel"):
                probe_key(self.cfg, None)

    def test_probe_config_and_backup(self):
        from edge import probe_mount
        from manage import probe_key
        self.seed()
        cfg = dict(self.cfg, probe_origin="ipv6")
        check_cfg(cfg)
        with self.assertRaises(ValueError):
            check_cfg(dict(cfg, probe_origin="https://example.org"))
        directory = self.root / "outside"
        directory.mkdir()
        fixture = "fixture-probe-credential-only"
        with patch("manage.probe_folder", return_value=directory), patch("os.geteuid", return_value=0), \
             patch("os.fchown"), patch("sys.stdin.isatty", return_value=True), \
             patch("getpass.getpass", return_value=fixture), patch("builtins.print") as output:
            probe_key(cfg, 7)
            self.assertNotIn(fixture, str(output.call_args))
        file = directory / "channel-7.key"
        self.assertEqual(file.stat().st_mode & 0o777, 0o440)
        self.assertEqual(file.read_text().strip(), fixture)
        self.assertNotIn(fixture.encode(), snapshot(self.root, cfg, "test").read_bytes())
        with patch("edge.probe_folder", return_value=directory):
            for networks in (["resources"], {"gateway": {}}):
                res = dict(volumes=[], environment={}, networks=networks)
                net = {}
                with patch("pathlib.Path.stat", return_value=Mock(st_mode=0o100440, st_uid=0, st_gid=65532)):
                    probe_mount(cfg, res, net)
                self.assertIn("probe6", res["networks"])
                self.assertFalse(net["probe6"]["enable_ipv4"])
                self.assertTrue(res["volumes"][0]["read_only"])
                self.assertNotIn(fixture, json.dumps(res))
            file.chmod(0o644)
            with self.assertRaises(ValueError):
                probe_mount(cfg, {}, {})
        probe_mount(dict(cfg, playback="off"), {}, {})
        probe_mount(dict(cfg, probe_origin="off"), {}, {})

    def test_automatic_route_mounts(self):
        from edge import probe_mount
        from manage import parser, proxy_token
        self.seed()
        cfg = dict(self.cfg, probe_origin="inherit", adaptive="on")
        keys, auth = self.root / "credential", self.root / "management"
        keys.mkdir()
        auth.mkdir()
        (keys / "channel-9.key").write_text("fixture-channel-9")
        token = "nap_" + "x" * 43
        with patch("manage.probe_folder", return_value=auth), patch("os.geteuid", return_value=0), \
             patch("os.fchown"), patch("sys.stdin.isatty", return_value=True), \
             patch("getpass.getpass", side_effect=["invalid-input", token]), patch("builtins.print") as out:
            with self.assertRaises(ValueError):
                proxy_token(cfg)
            proxy_token(cfg)
            self.assertNotIn(token, str(out.call_args))
        self.assertEqual((auth / "access.token").stat().st_mode & 0o777, 0o440)
        self.assertNotIn(token.encode(), snapshot(self.root, cfg, "test").read_bytes())
        def folder(c, management=False):
            return auth if management else keys
        with patch("edge.probe_folder", side_effect=folder), \
             patch("pathlib.Path.stat", return_value=Mock(st_mode=0o100440, st_uid=0, st_gid=65532)):
            for mode, count in (("inherit", 2), ("inherit-ipv6", 2), ("manual", 1)):
                opt = parser().parse_args(["upgrade", "--probe-origin", mode, "--adaptive", "off"])
                self.assertEqual(opt.adaptive, "off")
                res, networks = dict(volumes=[], environment={}, networks=[]), {}
                probe_mount(dict(cfg, probe_origin=opt.probe_origin), res, networks)
                self.assertEqual(len(res["volumes"]), count)
                self.assertTrue(all(v["read_only"] for v in res["volumes"]))
                self.assertEqual("probe6" in networks, mode == "inherit-ipv6")
                self.assertNotIn(token, json.dumps(res))
            for lookup in ("on", "off"):
                res = dict(volumes=[], environment={}, networks=[])
                probe_mount(dict(cfg, probe_origin="ipv6", task_lookup=lookup), res, {})
                self.assertEqual(res["environment"]["META_TASK_LOOKUP"], lookup)
                paths = [v["target"] for v in res["volumes"] if v["read_only"]]
                self.assertEqual(paths, ["/run/meta-probes"] + (["/run/meta-task"] if lookup=="on" else []))
                self.assertNotIn(token, json.dumps(res))
        with self.assertRaises(ValueError):
            check_cfg(dict(cfg, task_lookup="unsupported"))
        with self.assertRaises(ValueError):
            check_cfg(dict(cfg, adaptive="unsupported"))

    def test_noop_does_not_replace_file(self):
        p = self.root / "a"
        self.assertTrue(write(p, "same"))
        before = p.stat()
        self.assertFalse(write(p, b"same"))
        self.assertEqual((before.st_ino, before.st_mtime_ns), (p.stat().st_ino, p.stat().st_mtime_ns))
        self.assertTrue(write(p, "changed"))
        self.assertNotEqual(before.st_ino, p.stat().st_ino)
        link = self.root / "symlink"
        link.symlink_to(p)
        with self.assertRaises(ValueError):
            write(link, "changed")

    def test_directory_backup_uses_live_file(self):
        self.seed()
        conf = self.root / "edge-config"
        conf.mkdir()
        write(conf / "Caddyfile", "active")
        tar = snapshot(self.root, self.cfg, "test")
        unpack(tar, self.target)
        self.assertEqual((self.target / "Caddyfile").read_text(), "active")

    def test_drift_and_unrelated_files_fail_before_activation(self):
        self.seed()
        write(self.root / "compose.json", json.dumps(
            {"services": {"edge": {"labels": {"io.newapi-meta.config": "0" * 64}}}}
        ))
        with self.assertRaisesRegex(ValueError, "人工修改"):
            edge.candidate(self.root, self.cfg, ROOT)
        folder = self.root / "edge-config"
        folder.mkdir()
        write(folder / "unrelated", "private")
        with self.assertRaisesRegex(ValueError, "只能存放"):
            edge.candidate(self.root, self.cfg, ROOT)

    def test_signal_requires_known_pid_one(self):
        cmd = "caddy\0run\0--config\0/etc/caddy/Caddyfile\0--adapter\0caddyfile\0"
        for image, argv, ok in [(edge.CADDY, cmd, True), (edge.CADDY, cmd + "--resume", False),
                                ("other", cmd, False), (edge.CADDY, "supervisor", False)]:
            with patch("edge.docker", side_effect=[image, argv]):
                self.assertEqual(edge.supports_reload("edge"), ok)

    def test_unsupported_reload_recreates_only_gateway(self):
        with patch("edge.owned", side_effect=[{"edge": "old"}, {"edge": "old"}, {"edge": "new"}]), \
             patch("edge.verify_mount", return_value="revision"), \
             patch("edge.loaded", side_effect=[False, True]), \
             patch("edge.supports_reload", return_value=False), patch("edge.compose") as up:
            edge.apply_gateway(self.root, self.cfg)
            self.assertEqual(up.call_args.args[-2:], ("--force-recreate", "edge"))
            self.assertIn("--no-deps", up.call_args.args)

    def test_failed_signal_requires_rollback(self):
        with patch("edge.owned", return_value={"edge": "only"}), \
             patch("edge.verify_mount", return_value="new"), patch("edge.loaded", return_value=False), \
             patch("edge.supports_reload", return_value=True), patch("edge.compose"), \
             patch("edge.docker") as command:
            with self.assertRaisesRegex(ValueError, "未加载"):
                edge.apply_gateway(self.root, self.cfg)
            command.assert_called_once_with("kill", "--signal=USR1", "only")

    def test_release(self):
        version, digest = verify_release()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertEqual(len(digest), 64)


if __name__ == "__main__":
    unittest.main()
