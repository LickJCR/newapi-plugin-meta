"""Authenticated IPv4 entry for Meta HTTPS, with an optional source restriction."""
import argparse
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

NAME = "newapi-meta-proxy"
ANY_CLIENT = "*"  # Only selected via --any-ip. Missing/empty sources never mean public.
HOME = Path("/opt") / NAME
HERE = Path(__file__).resolve().parent
SYSTEM = Path("/etc/systemd/system")
TAG = NAME + "-input"
STATE = HOME / "state.json"
IMAGE = "gogost/gost@sha256:f266f957c6e4f8d433ed23202a5745fa4969d08f3f0ef034fb9357345e16ad67"
PROGRAMS = ("proxy.py", "compose.yaml", "check.sh", "uninstall.sh", "check-client.py")
ENV = dict(PATH="/usr/sbin:/usr/bin:/sbin:/bin", HOME="/root", LC_ALL="C")
DOCKER = ["docker", "--host", "unix:///var/run/docker.sock"]
COMPOSE = DOCKER + ["compose", "-p", NAME, "-f", str(HOME / "compose.yaml")]


class Error(Exception):
    pass


def ensure(ok, why):
    if not ok:
        raise Error(why)


def run(*argv, optional=False, stdin=None, timeout=35):
    p = subprocess.run(argv, env=ENV, input=stdin, capture_output=True, timeout=timeout)
    if p.returncode != 0:
        if optional:
            return None
        raise Error(f"{argv[0]} failed ({p.returncode})")
    return p.stdout.decode().strip()


def newfile(p, text, mode=0o600):
    with p.open("x") as f:
        os.fchmod(f.fileno(), mode)
        f.write(text)


def address(value, ver, public=True):
    a = ipaddress.ip_address(value)
    ensure(a.version == ver and "%" not in value and not a.is_multicast
           and not a.is_loopback and not a.is_unspecified and not a.is_link_local
           and (not public or a.is_global), "invalid IP address")
    if ver == 6:
        ensure(a in ipaddress.ip_network("2000::/3") and not a.teredo
               and not a.sixtofour, "native global IPv6 required")
    return str(a)


def source_options(parser):
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--allow-ip", help="restrict clients to one IPv4 address")
    group.add_argument("--any-ip", action="store_true",
                       help="allow all IPv4 sources, still require credentials and api.meta.ai:443")


def client_source(a, bind):
    if getattr(a, "any_ip", False):
        ensure(a.allow_ip is None, "conflicting source options")
        return ANY_CLIENT
    client = address(a.allow_ip, 4, False)
    ip = ipaddress.ip_address(client)
    ensure(ip.is_global or any(ip in ipaddress.ip_network(s) for s in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")), "public or RFC1918 source required")
    ensure(client != bind, "test from a separate client")
    return client


def settings(a):
    bind = address(a.listen_ip, 4, False)
    client = client_source(a, bind)
    source = address(a.source6, 6)
    ensure(1024 <= a.port <= 65535, "invalid listener port")
    dns = [address(d, 4, False) for d in a.dns or ["8.8.8.8", "8.8.4.4"]]
    if a.nft_chain:
        ensure(re.fullmatch(r"[a-zA-Z_]\w{0,40}:[a-zA-Z_]\w{0,40}", a.nft_chain, re.ASCII)
               and re.fullmatch(r"[\w.-]{1,15}", a.device or "", re.ASCII),
               "explicit inet table:chain and device required")
    else:
        ensure(not a.device, "--device requires --nft-chain")
    return dict(bind=bind, port=a.port, client=client, source=source,
                dns=dns, chain=a.nft_chain, device=a.device)


def gost(bind, port, client, source, user, password, dns):
    ensure(client and user and password, "source policy and credentials required")
    config = {
        'log':{'level':'warn','format':'json'},
        'services':[{
            'name':'meta-only','addr':f'{bind}:{port}','interface':source,
            'bypass':'meta','resolver':'v6',
            'handler':{'type':'socks5','auth':{'username':user,'password':password},
                       'metadata':{'udp':False,'bind':False}},
            'listener':{'type':'tcp'},
        }],
        'bypasses':[{'name':'meta','whitelist':True,'matchers':['api.meta.ai:443']}],
        'resolvers':[{'name':'v6','nameservers':[{'addr':x+':53','only':'ipv6','timeout':'4s','ttl':'60s'} for x in dns]}],
    }
    if client != ANY_CLIENT:
        config['services'][0]['admission'] = 'trusted'
        config['admissions'] = [{'name':'trusted','whitelist':True,'matchers':[client]}]
    else:
        ensure(ipaddress.ip_address(bind).version == 4, "only the IPv4 entry can use --any-ip")
    return config


def fw_files():
    return [SYSTEM / (TAG + "." + ext) for ext in ("service", "timer")]


def fw_rule(conf):
    src = '' if conf["client"] == ANY_CLIENT else 'ip saddr {client} '
    return ('iifname "{device}" ' + src + 'ip daddr {bind} tcp dport {port} '
            'counter accept comment "' + TAG + '"').format(**conf)


def firewall(conf, action, replacement=None):
    # Only a narrow additional accept rule in an explicitly specified inet chain.
    if not conf["chain"]:
        return
    table, chain = conf["chain"].split(":")
    raw = run("nft", "-a", "list", "chain", "inet", table, chain)
    ensure("hook input" in raw, "not an input hook")
    matches = [s.strip() for s in raw.splitlines() if f'comment "{TAG}"' in s]
    ensure(len(matches) <= 1, "duplicate firewall ownership marker")
    if matches:
        line, handle = matches[0].rsplit(" # handle ", 1)
        line = re.sub(r"counter packets \d+ bytes \d+", "counter", line)
        ensure(line == fw_rule(conf) and handle.isdigit(), "firewall marker conflict")
        if action == "replace":
            ensure(replacement == dict(conf, client=replacement["client"]),
                   "only the source policy may change")
            rule = f"replace rule inet {table} {chain} handle {handle} {fw_rule(replacement)}\n"
            run("nft", "-c", "-f", "-", stdin=rule.encode())
            run("nft", "-f", "-", stdin=rule.encode())
        if action == "remove":
            run("nft", "delete", "rule", "inet", table, chain, "handle", handle)
        ensure(action != "preflight", "existing firewall rule")
    elif action in ("check", "replace"):
        raise Error("missing firewall rule")
    elif action in ("sync", "preflight"):
        rule = f"insert rule inet {table} {chain} {fw_rule(conf)}\n"
        run("nft", "-c", "-f", "-", stdin=rule.encode())
        if action == "sync":
            run("nft", "-f", "-", stdin=rule.encode())


def unit_data():
    return (f"""[Unit]
Description=Reconcile the scoped New API Meta IPv4 ingress rule
After=network-online.target docker.service nftables.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I {HOME}/proxy.py sync
""", f"""[Unit]
Description=Keep the dedicated Meta proxy ingress rule after firewall reloads

[Timer]
OnBootSec=15s
OnUnitInactiveSec=60s
Unit={TAG}.service

[Install]
WantedBy=timers.target
""")


def owned_container(conf):
    raw = run(*DOCKER, "inspect", "--type", "container", NAME, optional=True)
    if raw is None:
        names = run(*DOCKER, "ps", "-a", "--format", "{{.Names}}").splitlines()
        ensure(NAME not in names, "cannot inspect existing container")
        return None
    c = json.loads(raw)[0]
    labels = c["Config"].get("Labels") or {}
    ensure(conf and labels.get("com.docker.compose.project") == NAME
           and labels.get("com.docker.compose.project.working_dir") == str(HOME)
           and c["Config"]["Image"] == IMAGE
           and any(m["Source"] == str(HOME / "gost.json")
                   and m["Destination"] == "/etc/gost.json" and not m["RW"]
                   for m in c["Mounts"]), "container ownership mismatch")
    return c


def local_test(conf):
    src = conf["source"]
    rows = json.loads(run("ip", "-j", "address", "show"))
    ips = [a["local"] for row in rows for a in row.get("addr_info", [])
           if a.get("scope") == "global"]
    ensure(conf["bind"] in ips and src in ips, "listener or IPv6 not assigned")
    result = run("curl", "-q", "-6", "--interface", src, "--noproxy", "*",
                 "-sS", "--connect-timeout", "5", "--max-time", "12", "--proto", "=https",
                 "-w", "%{http_code} %{local_ip}", "-o", "/dev/null",
                 "https://api.meta.ai/v1/status")
    ensure(result == "200 " + src, "host IPv6 HTTPS check failed")


def listening(c):
    rows = run("ss", "-H", "-4", "-lnt", "sport", "=", str(c["port"]))
    return f'{c["bind"]}:{c["port"]}' in rows.split()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def saved():
    ensure(not HOME.is_symlink() and HOME.stat().st_uid == 0
           and HOME.stat().st_mode & 0o077 == 0 and not STATE.is_symlink(),
           "unexpected owner or permissions")
    rec = json.loads(STATE.read_bytes())
    ensure(set(rec["hashes"]) == set(PROGRAMS) | {"gost.json", "proxy.url"},
           "unexpected manifest")
    for name, sha in rec["hashes"].items():
        p = HOME / name
        ensure(not p.is_symlink() and digest(p) == sha, "installed file changed: " + name)
    if rec["config"]["chain"]:
        for p, text in zip(fw_files(), unit_data()):
            ensure(not p.is_symlink() and p.read_text() == text, "service definition changed")
    return rec["config"]


def check(c):
    container = owned_container(c)
    ensure(container and container["State"]["Running"] and listening(c),
           "container or IPv4 listener not ready")
    if c["chain"]:
        firewall(c, "check")
        run("systemctl", "is-active", "--quiet", TAG + ".timer")
    local_test(c)
    linked = (HOME / "tunnel").exists()
    ensure((container["Config"]["Cmd"] == ["-C", "/etc/meta-tunnel/gost.json"]) == linked,
           "tunnel state disagrees with running command")
    if linked:
        print("Tunnel configured. Also run tunnel.py check-link and check-exit on their respective hosts.")
    print("PASS local IPv4 listener, IPv6 HTTPS, ownership and configured firewall."
          " Run check-client.py from a client for end-to-end verification.")


def remove(c, rollback=False):
    ensure(not (HOME / "tunnel").exists(), "run tunnel.py unlink before removing the proxy")
    container = owned_container(c)
    if container:
        run(*DOCKER, "container", "rm", "-f", container["Id"])
    if c["chain"]:
        run("systemctl", "disable", "--now", TAG + ".timer", optional=rollback)
        run("systemctl", "stop", TAG + ".service", optional=True)
        firewall(c, "remove")
        for p, text in zip(fw_files(), unit_data()):
            if p.exists() and p.read_text() == text:
                p.unlink()
        run("systemctl", "daemon-reload")
    for f in (*PROGRAMS, "proxy.url", "gost.json", "state.json"):
        (HOME / f).unlink(missing_ok=True)
    if not any(HOME.iterdir()):
        HOME.rmdir()


def install(c):
    if HOME.exists():
        ensure(saved() == c, "existing install differs, refusing to replace")
        check(c)
        return
    ensure(not HOME.is_symlink() and not owned_container(None), "installation conflict")
    ensure(not run("ss", "-H", "-lnt", "sport", "=", str(c["port"])), "port busy")
    existing = run(*DOCKER, "ps", "-a", "--filter", "label=com.docker.compose.project=" + NAME,
                   "--format", "{{.ID}}")
    ensure(not existing, "Compose name already in use")
    if c["chain"]:
        ensure(not any(p.exists() or p.is_symlink() for p in fw_files()), "unit conflict")
        firewall(c, "preflight")
    local_test(c)
    if run(*DOCKER, "image", "inspect", IMAGE, optional=True) is None:
        run(*DOCKER, "pull", IMAGE, timeout=240)
    HOME.mkdir(mode=0o700)
    try:
        user = "m" + secrets.token_hex(8)
        password = secrets.token_urlsafe(32)
        spec = gost(c["bind"], c["port"], c["client"], c["source"], user, password, c["dns"])
        for file in PROGRAMS:
            newfile(HOME / file, (HERE / file).read_text(), 0o700 if file.endswith(".sh") else 0o600)
        newfile(HOME / "gost.json", json.dumps(spec) + "\n")
        os.chown(HOME / "gost.json", 0, 27181)
        os.chmod(HOME / "gost.json", 0o440)
        newfile(HOME / "proxy.url", f'socks5h://{user}:{password}@{c["bind"]}:{c["port"]}\n')
        record = {"config":c, "hashes":{p.name: digest(p) for p in HOME.iterdir()}}
        newfile(STATE, json.dumps(record) + "\n")
        run(*COMPOSE, "config", "--quiet")
        run(*COMPOSE, "up", "--no-build", "--pull", "never", "-d")
        for _ in range(24):
            if listening(c):
                break
            time.sleep(0.25)
        if c["chain"]:
            for p, data in zip(fw_files(), unit_data()):
                newfile(p, data, 0o644)
            run("systemctl", "daemon-reload")
            firewall(c, "sync")
            run("systemctl", "enable", "--now", TAG + ".timer")
        check(saved())
    except (Exception, KeyboardInterrupt):
        remove(c, rollback=True)
        raise
    print("Installed. Private URL is in", HOME / "proxy.url")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    add = sub.add_parser("install")
    add.add_argument("--listen-ip", required=True)
    source_options(add)
    add.add_argument("--source6", required=True)
    add.add_argument("--port", type=int, default=11081)
    add.add_argument("--dns", action="append")
    add.add_argument("--nft-chain", help="optional existing inet TABLE:CHAIN")
    add.add_argument("--device", help="incoming interface for the optional narrow allow rule")
    for action in ("check", "sync", "uninstall"):
        sub.add_parser(action)
    a = p.parse_args()
    ensure(sys.platform == "linux" and os.geteuid() == 0, "run as root on a Linux Docker host")
    os.umask(0o077)
    fd = os.open("/run/" + NAME + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if a.action == "install":
            install(settings(a))
        elif a.action == "uninstall":
            if HOME.exists():
                remove(saved())
            print("Dedicated proxy uninstalled")
        elif a.action == "sync":
            firewall(saved(), "sync")
        else:
            check(saved())
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        sys.exit(str(e) if isinstance(e, Error) else type(e).__name__)
