"""Use a pinned legacy installer, stock rc.53, real Caddy and synthetic data only."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

import full_e2e
from edge import docker, owned
from full_e2e import ROOT, Customer

LEGACY = "6e658541d88e0706136d3d57406ec924ec789a1c"
TEMPLATE = "deploy/resources/Caddyfile.example"


def checkout(folder):
    # Export only the trusted, pinned tree. No customer configuration or Git credentials.
    folder.mkdir()
    prefix = str(folder) + "/"
    git = ["git", "-C", str(ROOT)]
    for name in ("deploy", "resources", "meta", "plugin.js", "SHA256SUMS", "tests/samples"):
        data = subprocess.check_output([*git, "archive", LEGACY, name])
        subprocess.run(["tar", "-xf", "-", "-C", prefix], input=data, check=True)
    assert hashlib.sha256((folder / "plugin.js").read_bytes()).hexdigest() == (
        "066deadffbf83f6cebd4890ccee58fd19253b8cee80ac4089e72a93cfbd43872"
    )
    # git archive and a private checkout can use different file modes.
    # Normalize just the fixture's public, identical Go manifests to reuse
    # the verified dependency layer offline. Never replace their contents.
    for name in ("go.mod", "go.sum"):
        old, current = (p / "resources" / name for p in (folder, ROOT))
        if old.read_bytes() == current.read_bytes():
            old.chmod(current.stat().st_mode & 0o777)


def variant(folder, body):
    # Alter only a disposable, trusted package. Amend its checksum for validator tests.
    folder.mkdir()
    for name in ("deploy", "resources"):
        shutil.copytree(ROOT / name, folder / name)
    for name in ("meta", "plugin.js"):
        shutil.copy2(ROOT / name, folder / name)
    (folder / TEMPLATE).write_text(body)
    lines = (ROOT / "SHA256SUMS").read_text().splitlines()
    h = hashlib.sha256(body.encode()).hexdigest()
    (folder / "SHA256SUMS").write_text(
        "".join((h + "  " + TEMPLATE if s[66:] == TEMPLATE else s) + "\n" for s in lines)
    )


def fail_sync(folder):
    # In this temporary test copy only, ask the real service for an unsupported
    # command. This fails after the native activation rather than before it.
    variant(folder, (ROOT / TEMPLATE).read_text())
    script = folder / "deploy/full/manage.py"
    text = script.read_text()
    assert text.count('"sync",') == 1
    before = hashlib.sha256(script.read_bytes()).hexdigest()
    script.write_text(text.replace('"sync",', '"invalid-qa-command",'))
    after = hashlib.sha256(script.read_bytes()).hexdigest()
    sums = folder / "SHA256SUMS"
    sums.write_text(sums.read_text().replace(before, after))


class Migration(Customer):
    def upgrade_with_traffic(self, args, key, fp, vp):
        sample = (ROOT / "tests/samples/sample.mp4").read_bytes()
        done = Event()

        def traffic():
            reads = 0
            while not done.wait(0.25):
                path = vp if reads % 2 else fp
                assert self.request(path + "/content", key) == sample
                if reads == 0:
                    temp = self.upload(key)
                    assert self.request(temp + "/content", key) == sample
                    self.request(temp, key, "DELETE")
                reads += 1
            return reads

        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(traffic)
            try:
                output = self.run("upgrade", *args, auth=not args)
            finally:
                done.set()
            reads = worker.result()
            assert reads >= 2
            print("PASS concurrent upload, read, delete and", reads, "file/video downloads")
            return output

    def processes(self):
        return {
            name: docker("inspect", "-f",
                         "{{.Id}} {{.State.StartedAt}} {{.State.Pid}} {{.RestartCount}}", cid)
            for name, cid in owned(self.service()).items()
        }

    def edge(self):
        return owned(self.service())["edge"]

    def state(self):
        return {
            name: (self.home / name).read_bytes()
            for name in ("site.json", "compose.json", "runtime/plugin.js",
                         "runtime/Caddyfile", "edge-config/Caddyfile")
            if (self.home / name).is_file()
        }

    def exercise(self):
        old = self.folder / "legacy"
        self.create()
        stock = self.guard()
        checkout(old)
        with patch.object(full_e2e, "ROOT", old):
            self.install()
            old_edge = self.edge()
            uid, a, b = self.issue("2.3.4")
            f, v = self.upload(a), self.generate(a)
            self.mode(uid, "token")
            self.access(a, b, f, v)
            ledger = self.ledger()
            self.run("backup")
            (tar,) = (self.home / "backups").glob("*-manual-*.tar")
            source = self.home / "runtime/Caddyfile"
            # Replace the single file exactly as an atomic editor would. A
            # traditional Linux bind still sees the old inode. Some shared
            # filesystems mirror the edit, so also test the on-disk guard.
            copy = source.with_suffix(".copy")
            prior = source.read_bytes()
            digest = hashlib.sha256(prior).hexdigest()
            assert docker("exec", old_edge, "sha256sum", "/etc/caddy/Caddyfile").split()[0] == digest
            copy.write_bytes(prior + b"\n# isolated manual edit\n")
            copy.replace(source)
            assert old_edge == self.edge()
        # Docker Desktop can leave a single bind unreadable after replacement.
        mounted = docker("exec", old_edge, "sh", "-ec",
                         "sha256sum /etc/caddy/Caddyfile 2>/dev/null || echo unreadable").split()[0]
        seen = {digest: "previous", hashlib.sha256(source.read_bytes()).hexdigest(): "edited",
                "unreadable": "unreadable"}
        assert mounted in seen
        before_edit_check = self.state()
        out = self.run("upgrade", "--manual", fail=True)
        assert "人工修改" in out and self.state() == before_edit_check and self.edge() == old_edge
        copy.write_bytes(prior)
        copy.replace(source)
        print("PASS legacy 2.3.4 manual edit preserved, container file =", seen[mounted])
        self.run("verify", tar)
        original = self.state()
        template = (ROOT / TEMPLATE).read_text()
        invalid, bad, changed = (self.folder / n for n in ("invalid", "bad", "changed"))
        variant(invalid, template + "\nnot_a_directive {\n")
        variant(bad, template.replace("respond 404", "respond 418"))
        variant(changed, template.replace("respond 404", "respond /qa-live 204\n\t\trespond 404"))
        with patch.object(full_e2e, "ROOT", invalid):
            previous = owned(self.service())
            self.run("upgrade", "--manual", fail=True)
            assert owned(self.service()) == previous and self.state() == original
        print("PASS invalid candidate rejected before service changes")
        with patch.object(full_e2e, "ROOT", bad):
            out = self.run("upgrade", auth=True, fail=True)
            assert "已恢复升级前" in out and self.state() == original, out[-300:]
        with patch.object(full_e2e, "ROOT", old):
            assert self.ledger() == ledger
        self.access(a, b, f, v)
        print("PASS failed migration restored legacy file, mount and customer state")
        broken_sync = self.folder / "sync-failure"
        fail_sync(broken_sync)
        with patch.object(full_e2e, "ROOT", broken_sync):
            out = self.run("upgrade", auth=True, fail=True)
            assert "插件已注册 2.3.13" in out and "已恢复升级前" in out and self.state() == original
        with patch.object(full_e2e, "ROOT", old):
            assert self.ledger() == ledger
        self.access(a, b, f, v)
        print("PASS post-activation sync failure restored active 2.3.4 and previous entry")
        assert "迁移 Caddy" in self.run("upgrade", auth=True)
        cfg = self.service()
        cid = self.edge()
        path = self.home / "edge-config/Caddyfile"
        assert cid != old_edge and not source.exists() and path.is_file()
        assert list(path.parent.iterdir()) == [path]
        mounts = json.loads(docker("inspect", "-f", "{{json .Mounts}}", cid))
        assert any(m["Destination"] == "/etc/caddy" and not m["RW"] for m in mounts)
        assert cfg["version"] == "2.3.13" and self.ledger() == ledger
        self.access(a, b, f, v)
        print("PASS old to new, directory bind and previous video, file, token, channel and pricing")
        inode = path.stat().st_ino
        directory = path.parent.stat().st_ino
        live = self.processes()
        mark = str(int(time.time()))
        for args in [(), ("--manual",)]:
            backups = set((self.home / "backups").glob("*-upgrade-*.tar"))
            output = self.upgrade_with_traffic(args, a, f, v)
            assert "复用现有 Caddy" in output and "复用现有 Resources" in output
            (online,) = set((self.home / "backups").glob("*-upgrade-*.tar")) - backups
            self.run("verify", online)
            assert path.stat().st_ino == inode and self.edge() == cid
            assert self.processes() == live
        for item in live.values():
            history = subprocess.check_output(["docker","logs","--since",mark,item.split()[0]],
                                              stderr=subprocess.STDOUT)
            assert b"broken pipe" not in history.lower()
        print("PASS two upgrades, verified online backups, both PIDs and start times unchanged, no broken pipe")
        # An error after provisioning must not stop the live service or replace its DB.
        original = self.state()
        # Simulate a plugin-only update. The service code, image and settings
        # stay at their actual versions. Never upload this fixture to a real site.
        fixture = broken_sync / "plugin.js"
        before = hashlib.sha256(fixture.read_bytes()).hexdigest()
        fixture.write_text(fixture.read_text().replace('version: "2.3.13"', 'version: "2.3.14"'))
        sums = broken_sync / "SHA256SUMS"
        sums.write_text(sums.read_text().replace(before, hashlib.sha256(fixture.read_bytes()).hexdigest()))
        with patch.object(full_e2e, "ROOT", broken_sync):
            out = self.run("upgrade", auth=True, fail=True)
            assert "已恢复升级前" in out and "复用现有 Resources" in out
            assert "插件已注册 2.3.14" in out and "复用现有 Caddy" in out
        assert self.state() == original and self.processes() == live
        assert self.ledger() == ledger
        print("PASS failed online sync rolled back configuration without stopping services")
        with patch.object(full_e2e, "ROOT", changed):
            assert "热加载" in self.run("upgrade", "--manual")
        assert path.parent.stat().st_ino == directory and self.processes() == live
        self.request("/qa-live", a, status=204)
        before = self.state()
        print("PASS hot reload observed via HTTPS, same directory and container")
        with patch.object(full_e2e, "ROOT", bad):
            out = self.run("upgrade", "--manual", fail=True)
            assert "已恢复升级前" in out and self.state() == before, out[-300:]
        assert self.processes() == live
        self.request("/qa-live", a, status=204)
        print("PASS failed live route restored previous in-memory response")
        self.request(f, a, "DELETE")
        self.request(f, a, status=404)
        self.run("restore", online)
        self.access(a, b, f, v)
        assert self.ledger() == ledger
        print("PASS online archive recovered deleted file, video and token isolation")
        self.run("restore", tar)
        assert self.edge() == cid
        self.request("/qa-live", a, status=404)
        self.run("check")
        self.access(a, b, f, v)
        assert self.ledger() == ledger and self.guard() == stock
        print("PASS original backup restored through directory layout, native host untouched")


if __name__ == "__main__":
    if not __debug__ or os.getenv("QA_SIMULATOR") != "isolated":
        raise SystemExit("Use QA_SIMULATOR=isolated python3 -Bu tests/edge_upgrade.py")
    with tempfile.TemporaryDirectory(prefix="edge-upgrade-qa-") as tmp:
        customer = Migration(Path(tmp) / "customer")
        try:
            customer.exercise()
        finally:
            customer.cleanup()
