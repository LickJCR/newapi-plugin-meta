"""Offline safeguards for the isolated Meta Resources installer."""

import hmac
import io
import json
import os
import sqlite3
import sys
import tarfile
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy/full"))
from archive import DB, KEY, sha, snapshot, unpack, validate
from edge import LABEL, check_cfg, check_name, network, owned, render, verify_host_bridge
from manage import locked, verify_release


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

    def test_release(self):
        version, digest = verify_release()
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertEqual(len(digest), 12)


if __name__ == "__main__":
    unittest.main()
