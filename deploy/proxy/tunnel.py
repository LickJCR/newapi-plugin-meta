#!/usr/bin/python3 -I
"""Optional authenticated IPv6 hop from the dedicated entry to a second exit."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import runpy
import secrets
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
base = runpy.run_path(str(HERE / "proxy.py"))
run, ensure, digest, newfile, address = (base[k] for k in ("run", "ensure", "digest", "newfile", "address"))
HOME = base["HOME"]
ENTRY = HOME / "tunnel"
NAME = "newapi-meta-exit"
EXIT = Path("/opt") / NAME
PEER = "meta-exit.internal"
MOUNT = "/etc/meta-tunnel"
DOCKER = base["DOCKER"]
EXIT_CMD = DOCKER + ["compose", "-p", NAME, "-f", str(EXIT / "compose.yaml")]
LINK_CMD = base["COMPOSE"] + ["-f", str(ENTRY / "override.yaml")]
FILES = ("ca.crt", "node.crt", "node.key", "gost.json")


def private(path, value):
    newfile(path, value)
    os.chown(path, 0, 27181)
    os.chmod(path, 0o440)


def make_dir(folder):
    folder.mkdir(mode=0o700)
    (folder / "tls").mkdir(mode=0o750)
    os.chown(folder / "tls", 0, 27181)
    os.chmod(folder / "tls", 0o750)


def certs():
    # A unique CA per pair. Destroy its signing key before publishing either side.
    with tempfile.TemporaryDirectory(dir="/run") as d:
        tmp = Path(d)

        def ssl(*args):
            run("openssl", *map(str, args))
        ca = tmp / "ca.crt"
        key = tmp / "ca.key"
        ssl("req", "-new", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
            "-nodes", "-days", 730, "-subj", "/CN=Meta hop private CA", "-addext",
            "basicConstraints=critical,CA:TRUE,pathlen:0", "-keyout", key, "-out", ca)
        pairs = []
        for role, purpose in [(PEER, "serverAuth"), ("meta-entry.internal", "clientAuth")]:
            ext = tmp / "ext"
            ext.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                           f"extendedKeyUsage={purpose}\nsubjectAltName=DNS:{role}\n")
            node = tmp / "node.key"
            csr = tmp / "node.csr"
            crt = tmp / "node.crt"
            ssl("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                "-nodes", "-subj", "/CN=" + role, "-keyout", node, "-out", csr)
            ssl("x509", "-req", "-in", csr, "-CA", ca, "-CAkey", key,
                "-set_serial", "0x" + secrets.token_hex(16), "-days", 720, "-extfile", ext, "-out", crt)
            pairs.append({"ca.crt": ca.read_text(), "node.crt": crt.read_text(), "node.key": node.read_text()})
    return pairs


def tls(client=False):
    t = dict(certFile=MOUNT + "/node.crt", keyFile=MOUNT + "/node.key",
             caFile=MOUNT + "/ca.crt", options={"minVersion": "VersionTLS12"})
    if client:
        t.update(secure=True, serverName=PEER)
    return t


def exit_spec(args, auth):
    src, peer, port = args["exit"], args["entry"], args["port"]
    cfg = base["gost"](src, port, peer, src, auth["username"], auth["password"], args["dns"])
    service = cfg["services"][0]
    service.update(addr=f"[{src}]:{port}", listener={"type": "tls", "tls": tls()})
    return cfg


def entry_spec(original, args, auth):
    spec = json.loads(json.dumps(original))
    spec.pop("resolvers")
    svc = spec["services"][0]
    svc.pop("resolver")
    svc["handler"]["chain"] = "secure-exit"
    node = {"name": "only-exit", "addr": "[{}]:{}".format(args["exit"], args["port"]),
            "connector": {"type": "socks5", "auth": auth},
            "dialer": {"type": "tls", "tls": tls(client=True)}}
    spec["chains"] = [{"name": "secure-exit", "hops": [{"name": "single", "nodes": [node]}]}]
    return spec


def overlay():
    return f"""services:
  proxy:
    command: ["-C", "{MOUNT}/gost.json"]
    volumes:
      - type: bind
        source: ./tunnel/tls
        target: {MOUNT}
        read_only: true
        bind:
          create_host_path: false
"""


def write_pair(folder, opts, files, cfg):
    for name in FILES[:-1]:
        private(folder / "tls" / name, files[name])
    private(folder / "tls" / "gost.json", json.dumps(cfg) + "\n")
    if folder == EXIT:
        compose = (HERE / "compose.yaml").read_text().replace(base["NAME"], NAME)
        compose = compose.replace("./gost.json", "./tls").replace("target: /etc/gost.json", "target: " + MOUNT)
        newfile(folder / "compose.yaml", compose.replace('"/etc/gost.json"', '"' + MOUNT + '/gost.json"'))
    else:
        newfile(folder / "override.yaml", overlay())
    data = {str(p.relative_to(folder)): digest(p) for p in folder.rglob("*") if p.is_file()}
    newfile(folder / "manifest.json", json.dumps(dict(config=opts, hashes=data)) + "\n")
    verify_cert(folder)


def verify_cert(folder):
    path = folder / "tls"
    run("openssl", "x509", "-in", str(path / "node.crt"), "-checkend", "2592000", "-noout")
    args = ["-purpose", "sslclient"] if folder == ENTRY else ["-purpose", "sslserver", "-verify_hostname", PEER]
    run("openssl", "verify", "-CAfile", str(path / "ca.crt"), *args, str(path / "node.crt"))


def read(folder):
    ensure(folder.is_dir() and not folder.is_symlink() and folder.stat().st_uid == 0
           and folder.stat().st_mode & 0o077 == 0, "invalid tunnel directory")
    state = json.loads((folder / "manifest.json").read_bytes())
    names = {"tls/" + f for f in FILES}
    names.update(["compose.yaml", "pair.json"] if folder == EXIT else ["override.yaml"])
    ensure(names == set(state["hashes"]), "unexpected tunnel manifest")
    for file, sha in state["hashes"].items():
        item = folder / file
        ensure(not item.is_symlink() and digest(item) == sha, "tunnel file changed")
    return state["config"]


def cleanup(folder):
    for name in FILES:
        (folder / "tls" / name).unlink(missing_ok=True)
    (folder / "tls").rmdir()
    for name in ("compose.yaml", "manifest.json", "pair.json", "override.yaml"):
        (folder / name).unlink(missing_ok=True)
    folder.rmdir()


def owned_exit():
    raw = run(*DOCKER, "inspect", "--type", "container", NAME, optional=True)
    if not raw:
        ensure(NAME not in run(*DOCKER, "ps", "-a", "--format", "{{.Names}}").splitlines(),
               "cannot identify exit container")
        return None
    c = json.loads(raw)[0]
    labels = c["Config"]["Labels"] or {}
    ensure(labels.get("com.docker.compose.project") == NAME and
           labels.get("com.docker.compose.project.working_dir") == str(EXIT)
           and c["Config"]["Image"] == base["IMAGE"] and any(
               m["Source"] == str(EXIT / "tls") and m["Destination"] == MOUNT
               and not m["RW"] for m in c["Mounts"]), "foreign exit container")
    return c


def up(cmd):
    run(*cmd, "config", "--quiet")
    run(*cmd, "up", "-d", "--no-build", "--no-deps", "--force-recreate", "--pull", "never", "proxy")
    time.sleep(1)


def check_exit():
    conf = read(EXIT)
    verify_cert(EXIT)
    c = owned_exit()
    ensure(c and c["State"]["Running"] and "[{}]:{}".format(conf["exit"], conf["port"]) in
           run("ss", "-H", "-6", "-lnt", "sport", "=", str(conf["port"])), "exit not running")
    base["local_test"]({"bind": conf["exit"], "source": conf["exit"]})
    print("PASS IPv6 exit listener and HTTPS, certificate valid for at least 30 days")


def uninstall_exit():
    if EXIT.exists():
        read(EXIT)
        c = owned_exit()
        if c:
            run(*DOCKER, "container", "rm", "-f", c["Id"])
        cleanup(EXIT)
    print("Exit removed")


def install_exit(a):
    conf = {"entry": address(a.entry_ip6, 6), "exit": address(a.listen_ip6, 6),
            "port": a.port, "dns": [address(x, 4, False) for x in (a.dns or ["1.1.1.1", "8.8.8.8"])]}
    ensure(1024 <= a.port <= 65535 and conf["entry"] != conf["exit"], "invalid exit")
    if EXIT.exists():
        ensure(read(EXIT) == conf, "other exit already installed")
        return check_exit()
    ensure(not EXIT.is_symlink() and not owned_exit()
           and not run(*DOCKER, "ps", "-a", "--filter", "label=com.docker.compose.project=" + NAME,
                       "--format", "{{.ID}}")
           and not run("ss", "-H", "-lnt", "sport", "=", str(a.port)), "exit conflict")
    base["local_test"]({"bind": conf["exit"], "source": conf["exit"]})
    if run(*DOCKER, "image", "inspect", base["IMAGE"], optional=True) is None:
        run(*DOCKER, "pull", base["IMAGE"], timeout=240)
    server, client = certs()
    auth = {"username": "t" + secrets.token_hex(8), "password": secrets.token_urlsafe(32)}
    make_dir(EXIT)
    try:
        newfile(EXIT / "pair.json", json.dumps(dict(config=conf, auth=auth, files=client)) + "\n")
        write_pair(EXIT, conf, server, exit_spec(conf, auth))
        up(EXIT_CMD)
        check_exit()
    except (Exception, KeyboardInterrupt):
        c = owned_exit()
        if c:
            run(*DOCKER, "container", "rm", "-f", c["Id"])
        cleanup(EXIT)
        raise
    print("Transfer the protected pair.json through a private SSH pipe only.")


def probe_exit(conf):
    import ssl
    import socket
    path = ENTRY / "tls"
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(str(path / "ca.crt"))
    ctx.load_cert_chain(str(path / "node.crt"), str(path / "node.key"))
    with socket.create_connection((conf["exit"], conf["port"]), timeout=8,
                                  source_address=(conf["entry"], 0)) as s:
        with ctx.wrap_socket(s, server_hostname=PEER) as sock:
            sock.sendall(b"\x05\x01\x02")
            ensure(sock.recv(1) + sock.recv(1) == b"\x05\x02", "exit authentication unavailable")


def check_link():
    conf = read(ENTRY)
    verify_cert(ENTRY)
    c = base["saved"]()
    ensure(c["source"] == conf["entry"], "source mismatch")
    base["check"](c)
    obj = base["owned_container"](c)
    ensure(obj["Config"]["Cmd"] == ["-C", MOUNT + "/gost.json"] and
           any(m["Source"] == str(ENTRY / "tls") and m["Destination"] == MOUNT and not m["RW"]
               for m in obj["Mounts"]), "tunnel not loaded")
    probe_exit(conf)
    print("PASS entry linked with verified TLS exit")


def entry_configs(conf, linked):
    """Refuse drift before changing the source on either saved mode."""
    original = json.loads((HOME / "gost.json").read_bytes())
    auth = original["services"][0]["handler"]["auth"]
    expected = base["gost"](conf["bind"], conf["port"], conf["client"], conf["source"],
                            auth["username"], auth["password"], conf["dns"])
    ensure(original == expected, "unexpected entry authentication or routing policy")
    url = "socks5h://{username}:{password}@{bind}:{port}".format(**auth, **conf)
    ensure((HOME / "proxy.url").read_text().strip() == url, "entry credentials differ")
    result = {HOME / "gost.json": original}
    if linked:
        pair = read(ENTRY)
        path = ENTRY / "tls/gost.json"
        spec = json.loads(path.read_bytes())
        peer = spec["chains"][0]["hops"][0]["nodes"][0]["connector"]["auth"]
        ensure(spec == entry_spec(original, pair, peer), "unexpected tunnel policy")
        result[path] = spec
    return result


def replace_file(path, data):
    st = path.stat()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.flush()
            os.fchown(tmp.fileno(), st.st_uid, st.st_gid)
            os.fchmod(tmp.fileno(), st.st_mode & 0o777)
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def set_source(args):
    """Keep credentials and both exit modes. Only touch the dedicated IPv4 entry."""
    old = base["saved"]()
    new = dict(old, client=base["client_source"](args, old["bind"]))
    linked = ENTRY.exists()
    cmd = LINK_CMD if linked else base["COMPOSE"]

    def verify(conf):
        ensure(base["saved"]() == conf, "wrong installed source policy")
        if linked:
            check_link()
        else:
            base["check"](conf)
        return entry_configs(conf, linked)

    configs = verify(old)
    if old == new:
        print("Source policy already active")
        return
    ensure(not run("ss", "-H", "-4tn", "state", "established", "sport", "=", str(old["port"])),
           "entry has active clients, retry when idle")
    files = {HOME / f: (HERE / f).read_bytes() for f in ("proxy.py", "check-client.py")}
    for path, spec in configs.items():
        svc = spec["services"][0]
        if new["client"] == base["ANY_CLIENT"]:
            svc.pop("admission")
            spec.pop("admissions")
        else:
            svc["admission"] = "trusted"
            spec["admissions"] = [dict(name="trusted", whitelist=True, matchers=[new["client"]])]
        files[path] = (json.dumps(spec) + "\n").encode()
    manifests = [base["STATE"]] + ([ENTRY / "manifest.json"] if linked else [])
    before = {p: p.read_bytes() for p in [*files, *manifests]}
    restarted = replaced = False
    try:
        for path, data in files.items():
            replace_file(path, data)
        for path in manifests:
            rec = json.loads(before[path])
            if path == base["STATE"]:
                rec["config"] = new
            for name in rec["hashes"]:
                if path.parent / name in files:
                    rec["hashes"][name] = digest(path.parent / name)
            replace_file(path, (json.dumps(rec) + "\n").encode())
        entry_configs(new, linked)
        restarted = True
        up(cmd)
        base["firewall"](old, "replace", new)
        replaced = True
        verify(new)
    except (Exception, KeyboardInterrupt):
        for path, data in before.items():
            replace_file(path, data)
        if restarted:
            up(cmd)
        if replaced:
            base["firewall"](new, "replace", old)
        verify(old)
        raise
    print("Entry source policy updated. Authentication and api.meta.ai:443 restriction retained.")


def unlink():
    c = base["saved"]()
    if ENTRY.exists():
        read(ENTRY)
        ensure(base["owned_container"](c), "entry missing")
        up(base["COMPOSE"])
        ensure(base["owned_container"](c)["Config"]["Cmd"] == ["-C", "/etc/gost.json"],
               "direct mode not active")
        cleanup(ENTRY)
        base["check"](c)
    print("Direct mode restored")


def link():
    c = base["saved"]()
    base["check"](c)
    if ENTRY.exists():
        return check_link()
    ensure(not sys.stdin.isatty(), "pass protected pair.json via SSH stdin")
    pair = json.loads(sys.stdin.buffer.read(32768))
    conf = pair["config"]
    ensure(conf["entry"] == c["source"] and address(conf["exit"], 6) != c["source"]
           and type(conf["port"]) == int and 1024 <= conf["port"] <= 65535, "wrong pair")
    spec = entry_spec(json.loads((HOME / "gost.json").read_bytes()), conf, pair["auth"])
    make_dir(ENTRY)
    try:
        write_pair(ENTRY, conf, pair["files"], spec)
        probe_exit(conf)
    except (Exception, KeyboardInterrupt):
        cleanup(ENTRY)
        raise
    try:
        up(LINK_CMD)
        check_link()
    except (Exception, KeyboardInterrupt):
        unlink()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("exit")
    add.add_argument("--entry-ip6", required=True)
    add.add_argument("--listen-ip6", required=True)
    add.add_argument("--port", type=int, default=11082)
    add.add_argument("--dns", action="append")
    base["source_options"](sub.add_parser("set-source", help="change only IPv4 client access"))
    for action in ("link", "check-link", "check-exit", "unlink", "uninstall-exit"):
        sub.add_parser(action)
    a = parser.parse_args()
    ensure(sys.platform == "linux" and os.geteuid() == 0, "Linux root required")
    os.umask(0o077)
    fd = os.open("/run/" + base["NAME"] + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if a.cmd == "exit":
            install_exit(a)
        elif a.cmd == "set-source":
            set_source(a)
        else:
            {"link": link, "check-link": check_link, "check-exit": check_exit,
             "unlink": unlink, "uninstall-exit": uninstall_exit}[a.cmd]()
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.exit(str(exc) if isinstance(exc, base["Error"]) else type(exc).__name__)
