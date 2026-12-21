"""Online or stopped SQLite snapshots with the same format-1 reader."""

import contextlib
import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
import uuid
from pathlib import Path

DB = "meta.db"
KEY = DB + ".binding-key"
FILES = (DB, KEY, "site.json", "Caddyfile", "plugin.js")
MANIFEST = "manifest.json"
CHUNK = 1 << 20


def require(test, reason):
    if not test:
        raise ValueError(reason)


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as fp:
        for block in iter(lambda: fp.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(p):
    require(p.is_file() and not p.is_symlink() and p.stat().st_size <= CHUNK, "配置文件无效")
    return json.loads(p.read_text(encoding="utf-8"))


def write(path, data):
    data = data if isinstance(data, bytes) else data.encode()
    require(not path.is_symlink(), "拒绝覆盖软链接 " + path.name)
    if path.is_file() and path.stat().st_size == len(data) and path.read_bytes() == data:
        return False
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)
    return True


def gateway_file(root):
    """Archive both layouts under the same format-1 Caddyfile member."""
    folder = root / "edge-config"
    require(not folder.is_symlink(), "入口目录不能是软链接")
    path = (folder if folder.exists() else root / "runtime") / "Caddyfile"
    require(not path.is_symlink() and path.is_file(), "缺少入口配置或路径异常")
    return path


def dump(path, value):
    write(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def sqlite(path):
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    conn.execute("PRAGMA trusted_schema=off")
    return conn


def validate(folder):
    db, secret = folder / DB, folder / KEY
    require(
        db.is_file()
        and not db.is_symlink()
        and secret.is_file()
        and not secret.is_symlink()
        and secret.stat().st_size == 32,
        "缺少资源库或配对文件",
    )
    require(not (secret.stat().st_mode & 0o077), "配对文件权限必须为 0600")
    with contextlib.closing(sqlite(db)) as c:
        require(c.execute("PRAGMA user_version").fetchone() == (1,), "资源库版本不兼容")
        require(c.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite 完整性错误")
        require(not c.execute("PRAGMA foreign_key_check").fetchone(), "SQLite 外键检查失败")
        marker = c.execute("select marker from binding_site where singleton=1").fetchone()
        expected = hmac.digest(secret.read_bytes(), b"meta/site/v1", "sha256")
        require(marker and hmac.compare_digest(marker[0], expected), "SQLite 与配对文件不匹配")
        return {
            t: c.execute("select count(*) from " + t).fetchone()[0]
            for t in ("files", "video", "policies", "members", "shares", "key_bindings")
        }


def storage(root):
    folder = root / "backups"
    require(not folder.is_symlink(), "备份目录不能是软链接")
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder


def offline_copy(data, folder):
    """Stopped service only. Resolve WAL on a private copy."""
    raw = folder / "unmerged"
    raw.mkdir()
    for name in (DB, DB + "-wal"):
        src = data / name
        if name.endswith("-wal") and not src.exists():
            continue
        require(src.is_file() and not src.is_symlink(), "资源目录中缺少 " + name)
        shutil.copyfile(src, raw / name)
        (raw / name).chmod(0o600)
    with (
        contextlib.closing(sqlite3.connect(raw / DB)) as src,
        contextlib.closing(sqlite3.connect(folder / DB)) as dst,
    ):
        src.execute("PRAGMA trusted_schema=off")
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")


def snapshot(root, cfg, action, *, online=None):
    """Only an explicit online writer may be used against a running service."""
    data = root / "data"
    backups = storage(root)
    ident = time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + action + "-" + uuid.uuid4().hex[:8]
    final = backups / (ident + ".tar")
    with tempfile.TemporaryDirectory(dir=root) as work:
        folder = Path(work)
        key = data / KEY
        require(key.is_file() and not key.is_symlink(), "资源目录中缺少 " + KEY)
        shutil.copyfile(key, folder / KEY)
        (folder / KEY).chmod(0o600)
        if online is None:
            offline_copy(data, folder)
        else:
            inputs = [key, root / "site.json", gateway_file(root), root / "runtime/plugin.js"]
            before = [sha(p) for p in inputs]
            online(folder / DB)
            require(before == [sha(p) for p in inputs] and before[0] == sha(folder / KEY),
                    "在线备份期间配对文件或配置发生变化，请重新检查")
        (folder / DB).chmod(0o600)
        counts = validate(folder)
        dump(folder / "site.json", cfg)
        shutil.copyfile(gateway_file(root), folder / "Caddyfile")
        shutil.copyfile(root / "runtime" / "plugin.js", folder / "plugin.js")
        manifest = dict(
            format=1,
            site=cfg["site"],
            created=int(time.time()),
            counts=counts,
            files={p: sha(folder / p) for p in FILES},
        )
        dump(folder / MANIFEST, manifest)
        temp = folder / "snapshot.tar"
        with tarfile.open(temp, "w", format=tarfile.USTAR_FORMAT) as archive:
            for n in (MANIFEST, *FILES):
                archive.add(folder / n, arcname=n, recursive=False)
        temp.chmod(0o600)
        with temp.open("rb") as f:
            os.fsync(f.fileno())
        digest = sha(temp)
        if online is not None:
            write(Path(str(temp) + ".sha256"), digest + "  " + temp.name + "\n")
            check_folder = folder / "verified"
            check_folder.mkdir()
            unpack(temp, check_folder, cfg["site"])
        os.replace(temp, final)
        write(Path(str(final) + ".sha256"), digest + "  " + final.name + "\n")
    print("已备份", final, flush=True)
    return final


def unpack(src, folder, site=None):
    """Only fixed regular file names are accepted. Never unpack arbitrary paths."""
    require(src.is_file() and not src.is_symlink() and src.suffix == ".tar", "请选择有效的 .tar 备份")
    side = Path(str(src) + ".sha256")
    require(
        side.is_file()
        and not side.is_symlink()
        and side.stat().st_size < 1024
        and side.read_text().strip() == sha(src) + "  " + src.name,
        "备份校验失败，检查同名 .sha256",
    )
    bounds = {
        DB: src.stat().st_size,
        KEY: 32,
        "site.json": CHUNK,
        MANIFEST: CHUNK,
        "Caddyfile": CHUNK,
        "plugin.js": 8 * CHUNK,
    }
    with tarfile.open(src, "r:") as arc:
        for member in arc:
            require(
                member.name in bounds
                and member.type in (tarfile.REGTYPE, tarfile.AREGTYPE)
                and not member.sparse
                and 0 < member.size <= bounds.pop(member.name),
                "备份中存在多余、重复或不受支持的文件",
            )
            path = folder / member.name
            with arc.extractfile(member) as fp, path.open("xb") as out:
                shutil.copyfileobj(fp, out, CHUNK)
            path.chmod(0o600)
    require(not bounds, "备份不完整")
    m = read_json(folder / MANIFEST)
    cfg = read_json(folder / "site.json")
    require(
        m["format"] == 1 and m["site"] == cfg["site"] and (not site or m["site"] == site),
        "备份不属于本站",
    )
    require(m["files"] == {p: sha(folder / p) for p in FILES}, "备份内文件不一致")
    require(m["counts"] == validate(folder), "备份记录数不符")
    return cfg, m
