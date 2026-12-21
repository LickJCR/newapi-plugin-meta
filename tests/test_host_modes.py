"""Offline release, hash and managed-mode invariants."""

import hashlib
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy/full"))
from native import Client, selected_upload, split_release

source = (ROOT / "plugin.js").read_text()
base = "2.3.11"


def record(version, content):
    return {
        "meta": {"version": version},
        "source_hash": hashlib.sha256(content.encode()).hexdigest(),
        "in_flight_count": 0,
    }


class RunModeTest(unittest.TestCase):
    def test_pin_and_upgrades(self):
        admin = (ROOT / "resources/host_modes.go").read_text()
        self.assertIn(
            'const pluginDigest = "'
            + hashlib.sha256(source.encode()).hexdigest()
            + '"',
            admin,
        )
        self.assertIn('const pluginRelease = "' + base + '"', admin)
        for mode in ("auto", "provider", "images", "video"):
            suffix = "" if mode == "auto" else "-" + mode + ".1"
            previous = record("2.3.7" + suffix, "old")
            js, v = selected_upload(source, base, previous)
            self.assertEqual(v, base + suffix)
            self.assertEqual(
                js,
                source.replace(
                    'const RUN_MODE = "auto";', f'const RUN_MODE = "{mode}";'
                ),
            )
            self.assertEqual((js, v), selected_upload(source, base, record(v, js)))
            with self.assertRaises(ValueError):
                selected_upload(source, base, record(v, js + "edited"))
        with self.assertRaises(ValueError):
            selected_upload(source, base, record("2.3.12-provider.1", source))
        for bad in (
            "2.3.11-forced",
            "2.3.11-images.2",
            "-1.2.3",
            "2.3.11-auto.1",
            "2.3.11-images.1\n",
        ):
            with self.assertRaises(ValueError):
                split_release(bad)

    def test_preserve_task_mode_settings(self):
        c = Mock(spec=Client)
        fake = {
            "id": 2,
            "status": 1,
            "models": "muse-video-2.0,muse-image-1.0",
            "test_model": "",
        }
        c.prepare.return_value = fake
        c.channels.return_value = [fake]
        cfg = {"channel": 2, "site": "example", "created_plugin": False}
        Client.provision(c, cfg, {}, source, "2.3.11-images.1", lambda: None)
        c.activate.assert_called_once()
        c.api.assert_not_called()
        fake["test_model"] = "muse-catalog-check"
        with self.assertRaises(ValueError):
            Client.provision(c, cfg, {}, source, "2.3.11-images.1", lambda: None)
        c.activate.assert_called_once()

    def test_conflict_before_writing(self):
        c = Mock(spec=Client)
        c.plugin.return_value = record("2.3.7", "before")
        c.api.return_value = [record(base, "wrong") | {"version": base}]
        with self.assertRaisesRegex(ValueError, "源码不同"):
            Client.activate(c, source, base)
        c.api.assert_called_once_with("GET", "plugin/task/meta-muse-video/versions")
