#!/usr/bin/python3 -I
"""Per-container Meta IPv6 selection for Linux Docker. No API credentials."""
import argparse
import contextlib
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import syslog
import tempfile
import time

DOMAIN = "api.meta.ai"
TAG = "# newapi-meta-ipv6"
LEGACY = "# jsrl-meta-v6"
LABEL = "io.newapi-meta.ipv6.owner"
ROOT = Path("/var/lib/newapi-meta-ipv6")
DOCKER = ["docker", "--host", "unix:///var/run/docker.sock"]
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "HOME": "/root"}
SOURCE = Path(__file__).resolve()
VERSION = "1.0.0"
MAX_HOSTS = 131072
MAX_TARGETS = 4
# Keep the previous address for live poll/download connections, then expire it.
GRACE = 300


class Failure(Exception):
    pass


def require(ok, message):
    if not ok:
        raise Failure(message)


def cmd(argv, data=b"", timeout=18, optional=False):
    # Never log command arguments, inspect payloads or the container environment.
    p = subprocess.run(argv, input=data, env=ENV, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=timeout, check=False)
    if p.returncode:
        if optional:
            return None
        operation = " ".join(argv[3:5]) if argv[:3] == DOCKER and argv[3] in (
            "network", "container") else ("exec" if argv[0] == "docker" else "")
        raise Failure(f"{argv[0]} {operation} 操作失败，退出码 {p.returncode}")
    return p.stdout


def docker(*args, **kwargs):
    return cmd(DOCKER + list(args), **kwargs)


def atomic(path, data, mode=0o600):
    require(not path.is_symlink(), "拒绝覆盖符号链接")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".meta6-", delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            os.fchmod(tmp.fileno(), mode)
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


@contextlib.contextmanager
def locked(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        require(os.fstat(fd).st_uid == 0, "锁文件所有者异常")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Failure("另一个操作正在运行，请稍后重试") from None
        yield
    finally:
        os.close(fd)


def ident(name):
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,126}", name), "容器名格式无效")
    return hashlib.sha256(name.encode()).hexdigest()[:16]


def valid_ip(s):
    try:
        ip = ipaddress.IPv6Address(s)
        return (ip.is_global and ip in ipaddress.IPv6Network("2000::/3")
                and not ip.sixtofour and not ip.teredo and "%" not in s)
    except ValueError:
        return False


def resolve():
    # Bound even a stalled system resolver. Resolve the one constant origin only.
    out = cmd([sys.executable, "-I", "-c",
               "import socket;print(*[r[4][0] for r in socket.getaddrinfo("
               "'api.meta.ai',443,socket.AF_INET6,socket.SOCK_STREAM)])"],
              optional=True, timeout=10)
    values = (out or b"").decode().split()
    ans = list(dict.fromkeys(str(ipaddress.IPv6Address(v)) for v in values if valid_ip(v)))
    require(ans, "未取得有效的 Meta 公网 AAAA 记录，保留已有映射")
    return ans[:MAX_TARGETS]


def tls(ip, pid=None):
    require(valid_ip(ip), "拒绝非公网 IPv6")
    prefix = [] if pid is None else ["nsenter", "-t", str(pid), "-n", "--"]
    # No API key, credentials, proxy environment, curlrc, redirect or insecure TLS.
    raw = cmd(prefix + ["curl", "-q", "--noproxy", "*", "-6", "--proto", "=https",
                        "--connect-timeout", "3", "--max-time", "6", "-sS",
                        "--resolve", f"{DOMAIN}:443:[{ip}]", "-o", "/dev/null",
                        "-w", "%{http_code} %{remote_ip}", f"https://{DOMAIN}/v1/status"],
              optional=True, timeout=9)
    if not raw:
        return False
    result = raw.decode().strip().split()
    return (len(result) == 2 and result[0] == "200" and valid_ip(result[1])
            and ipaddress.ip_address(ip) == ipaddress.ip_address(result[1]))


def find_records(data, legacy=False):
    require(0 < len(data) <= MAX_HOSTS and b"\0" not in data and data.endswith(b"\n"),
            "容器 hosts 文件格式异常，请先核实")
    record = None
    for line in data.splitlines(keepends=True):
        fields = line.decode().partition("#")[0].split()
        if DOMAIN not in [u.lower().rstrip(".") for u in fields[1:]]:
            continue
        allowed = (TAG, LEGACY) if legacy else (TAG,)
        require(record is None and len(fields) == 2 and valid_ip(fields[0])
                and fields[1] == DOMAIN and line.decode().strip().endswith(allowed)
                and line.decode().partition("#")[2].strip() in [t[2:] for t in allowed],
                "发现未受管或冲突的 api.meta.ai 记录，已保留原值")
        record = (fields[0], line)
    return record


def render(data, ip, legacy=False):
    r = find_records(data, legacy)
    if ip is not None:
        require(valid_ip(ip), "映射仅允许公网 IPv6")
    line = f"{ip}\t{DOMAIN} {TAG}\n".encode() if ip else b""
    if not r:
        return data + line
    return b"".join(line if row == r[1] else row for row in data.splitlines(keepends=True))


def inspect_container(name):
    raw = docker("container", "inspect", name, optional=True)
    if not raw:
        # Distinguish an absent container from an inaccessible daemon.
        docker("info", "--format", "{{.ServerVersion}}")
        names = docker("ps", "-a", "--format", "{{.Names}}").decode().split()
        require(name not in names, "读取目标容器失败")
        return None
    c = json.loads(raw)[0]
    require(c["Name"] == "/" + name, "必须使用精确容器名")
    return c


def net_info(name):
    r = docker("network", "inspect", name, optional=True)
    if not r:
        names = docker("network", "ls", "--format", "{{.Name}}").decode().split()
        require(name not in names, "读取专用网络失败")
        return None
    return json.loads(r)[0]


def identity(c):
    labels = c["Config"].get("Labels") or {}
    keys = ["project", "service", "project.working_dir"]
    fields = [labels.get("com.docker.compose."+k) for k in keys]
    if all(fields):
        return {"compose": fields}
    return {"id": c["Id"]}


def validate(c, expected=None):
    require(c and c["State"]["Running"] and c["State"]["Pid"] > 1, "容器未运行")
    require(not expected or expected == identity(c), "容器身份变化，已停止更新")
    mode = c["HostConfig"]["NetworkMode"]
    require(mode not in ("none", "host") and not mode.startswith("container:"),
            "仅支持独立网络命名空间的 Docker 容器")
    require(not c["HostConfig"].get("ReadonlyRootfs"), "容器根文件系统只读，无法管理 /etc/hosts")
    require(not any(m["Destination"] == "/etc/hosts" for m in c["Mounts"]),
            "不修改用户挂载的 /etc/hosts")
    require(not any(DOMAIN == re.split(r"[=:]", x, maxsplit=1)[0].lower().rstrip(".")
                    for x in c["HostConfig"].get("ExtraHosts") or []),
            "请先从 Compose extra_hosts 移除 api.meta.ai 手动映射")
    require(c["NetworkSettings"]["Networks"], "目标没有可用 Docker 网络")
    require(os.stat(f"/proc/{c['State']['Pid']}/ns/net").st_ino != os.stat("/proc/1/ns/net").st_ino,
            "拒绝修改宿主机网络命名空间")


def auto_name(action):
    if action != "install" and ROOT.is_dir():
        names = [p.parent.name for p in ROOT.glob("*/state.json")]
        if len(names) == 1:
            return names[0]
    rows = docker("ps", "--format", "{{.Names}}\t{{.Image}}").decode().splitlines()
    found = [n for n, image in (r.split("\t", 1) for r in rows)
             if re.search(r"(^|/)calciumion/new-api[:@]", image)
             or re.fullmatch(r"(?:[a-zA-Z0-9_.-]+-)?new-?api", n)]
    require(len(found) == 1, "无法唯一确定 New API，请指定 --container 容器名")
    return found[0]


def cron_active():
    if shutil.which("systemctl", path=ENV["PATH"]):
        for svc in ("cron", "crond"):
            if cmd(["systemctl", "is-active", "--quiet", svc], optional=True) is not None:
                return True
    for p in Path("/proc").glob("[0-9]*/comm"):
        with contextlib.suppress(FileNotFoundError, ProcessLookupError):
            if p.read_text().strip() in ("cron", "crond"):
                return True
    return False


def current(now, used, selected):
    kept = {ip: expiry for ip, expiry in used.items()
            if ip != selected and now < expiry and valid_ip(ip)}
    return {**kept, selected: now + GRACE}


def forwarding_ready():
    require(Path("/proc/sys/net/ipv6/conf/all/forwarding").read_text().strip() == "1",
            "本机 IPv6 forwarding 未开启，拒绝让 Docker 自动更改全局转发，请先核对防火墙和 RA")


def defaults(p):
    return sorted((r.get("gateway"), r.get("dev"), r.get("metric", 0))
                  for r in p if r["dst"] == "default")


class Manager:
    def __init__(self, name):
        self.name = name
        self.key = ident(name)
        self.home = ROOT / name
        self.path = self.home / "state.json"
        self.runner = self.home / "meta_ipv6.py"
        self.job = Path("/etc/cron.d/newapi-meta6-" + self.key)
        self.data = None
        if self.home.exists() or self.home.is_symlink():
            require(self.home.is_dir() and not self.home.is_symlink()
                    and self.home.stat().st_uid == 0 and not self.home.stat().st_mode & 0o077,
                    "安装目录权限异常")
            require(self.path.is_file() and not self.path.is_symlink(), "状态文件缺失，拒绝覆盖")
            self.data = json.loads(self.path.read_bytes())
            require(self.data["name"] == name and self.data["schema"] == 1, "容器安装记录不匹配")

    def persist(self):
        atomic(self.path, (json.dumps(self.data, sort_keys=True) + "\n").encode())

    def bind(self, allow_absent=False):
        self.c = inspect_container(self.name)
        if allow_absent and not self.c:
            return False
        validate(self.c, self.data and self.data["identity"])
        self.cid = self.c["Id"]
        self.pid = self.c["State"]["Pid"]
        self.net_inode = os.stat(f"/proc/{self.pid}/ns/net").st_ino
        docker("exec", self.cid, "/bin/sh", "-c", "test -x /new-api")
        require(docker("exec", "-u", "0", self.cid, "sh", "-ec", "test -w /etc/hosts",
                       optional=True) is not None, "容器 /etc/hosts 不可写")
        return True

    def confirm(self):
        c = inspect_container(self.name)
        require(c and c["Id"] == self.cid and c["State"]["Pid"] == self.pid,
                "操作期间容器已变化，请重试")
        validate(c, self.data and self.data["identity"])
        self.c = c

    def ns(self, *args):
        # Enter just this network namespace. ip and curl come from the host.
        require(os.stat(f"/proc/{self.pid}/ns/net").st_ino == self.net_inode,
                "容器网络命名空间已变化")
        return cmd(["nsenter", "-t", str(self.pid), "-n", "--", "ip", *args])

    def routes(self, family="-6"):
        return json.loads(self.ns("-j", family, "route", "show"))

    def read(self):
        return docker("exec", self.cid, "cat", "/etc/hosts")

    def write(self, old, new):
        if old == new:
            return
        self.confirm()
        require(self.read() == old, "容器 hosts 在检查期间改变，未覆盖")
        try:
            docker("exec", "-i", "-u", "0", self.cid, "sh", "-ec",
                   'payload=$(cat; printf .); printf "%s" "${payload%.}" > /etc/hosts', data=new)
            require(self.read() == new, "写入 hosts 后核验失败")
        except Exception:
            if self.read() in (b"", new):
                docker("exec", "-i", "-u", "0", self.cid, "sh", "-ec",
                       "cat > /etc/hosts", data=old)
            raise

    def check_owner(self, net):
        d = self.data
        labels = net.get("Labels") or {}
        if d.get("legacy"):
            own = (net["Name"] == self.name + "-ipv6" and labels.get("site.service") == self.name
                   and labels.get("site.purpose") == "ipv6-egress")
        else:
            own = labels.get(LABEL) == d["owner"]
        require(own and net["Name"] == d["network"] and net["Driver"] == "bridge"
                and net["EnableIPv6"] and net.get("EnableIPv4") is False
                and not net["Internal"] and (not d.get("nid") or d["nid"] == net["Id"]),
                "专网标识或类型不一致，拒绝接管")
        others = set(net.get("Containers") or {}) - {self.cid}
        require(not others, "专网还有其他容器，拒绝操作")

    def ensure_network(self, readonly=False):
        d = self.data
        self.gw = self.dev = None
        if not d.get("network"):
            require(defaults(self.routes()), "容器原有 IPv6 路由缺失")
            return
        name = d["network"]
        net = net_info(name)
        if not net:
            require(not readonly and not defaults(self.routes()),
                    "找不到专网或容器另有 IPv6 默认路由，请核实")
            forwarding_ready()
            docker("network", "create", "--driver", "bridge", "--ipv4=false", "--ipv6",
                   "--label", LABEL + "=" + d["owner"], name)
            net = net_info(name)
            d.update(nid=None, legacy=False)
        self.check_owner(net)
        if not d.get("nid"):
            d["nid"] = net["Id"]
            self.persist()
        if name not in self.c["NetworkSettings"]["Networks"]:
            require(not readonly and not defaults(self.routes()), "专网未连接或另有 IPv6 默认路由")
            docker("network", "connect", "--gw-priority=-1", net["Id"], self.cid)
            self.confirm()
        target = self.c["NetworkSettings"]["Networks"][name]
        require(target["NetworkID"] == net["Id"] and target.get("IPv6Gateway")
                and target.get("GlobalIPv6Address"), "找不到专用 IPv6 网关")
        self.gw = str(ipaddress.IPv6Address(target["IPv6Gateway"]))
        devices = json.loads(self.ns("-j", "-6", "addr", "show"))
        candidates = [link["ifname"] for link in devices
                      if any(a.get("local") == target["GlobalIPv6Address"]
                             for a in link.get("addr_info", []))]
        require(len(candidates) == 1, "无法确认专用 IPv6 网卡")
        self.dev = candidates[0]

    def scoped(self, route):
        return self.gw and route.get("gateway") == self.gw and route.get("dev") == self.dev

    def rt(self, action, dest):
        self.ns("-6", "route", action, dest, "via", self.gw, "dev", self.dev)

    def pin(self, ip):
        require(valid_ip(ip), "IPv6 记录非法")
        if self.gw:
            hits = [r for r in self.routes() if r["dst"].split("/")[0] == ip]
            if hits:
                require(all(self.scoped(r) for r in hits), "已有同地址的管理员路由，未覆盖")
            else:
                self.rt("add", ip + "/128")
                return True
        return False

    def drop_default(self):
        for r in self.routes():
            if r["dst"] == "default" and self.scoped(r):
                self.rt("del", "default")
                return True
        return False

    def release(self):
        d = self.data
        if not d.get("network"):
            return
        net = net_info(d["network"])
        if net:
            self.check_owner(net)
            if self.cid in (net.get("Containers") or {}):
                docker("network", "disconnect", net["Id"], self.cid)
            docker("network", "rm", net["Id"])

    def verify_resolution(self, addr):
        lines = docker("exec", self.cid, "getent", "hosts", DOMAIN).decode().splitlines()
        require({row.split()[0] for row in lines if row.strip()} == {addr},
                "容器解析结果与预期不符，已停止")

    def update(self, scheduled=False, migrating=False):
        d = self.data
        routes4 = defaults(self.routes("-4"))
        before = self.read()
        rec = find_records(before, migrating)
        if rec and d.get("selected"):
            require(rec[0] == d["selected"], "托管记录被手动修改，请先核实")
        # Recover after a Docker restart even when DNS is temporarily down.
        self.ensure_network()
        if rec:
            self.pin(rec[0])
        self.drop_default()
        require(routes4 == defaults(self.routes("-4")), "IPv4 路由已变化，停止操作")
        prev = self.read()
        existing = find_records(prev, migrating)
        now = int(time.time())
        last = d.get("selected") or (rec and rec[0])
        if last and not existing and now - d.get("last_ok", 0) <= GRACE:
            # On a recently recreated container re-check the previous address before
            # restoring the binding. A failed DNS lookup must still return failure.
            fresh = self.pin(last)
            if tls(last, self.pid):
                recovered = render(prev, last)
                self.write(prev, recovered)
                prev = recovered
            elif fresh:
                self.rt("del", last + "/128")
        added = []
        after = prev
        original = dict(d)
        try:
            answers = resolve()
            if last in answers:
                answers.insert(0, answers.pop(answers.index(last)))
            selected = None
            for addr in answers:
                if self.pin(addr):
                    added.append(addr)
                if tls(addr, self.pid):
                    selected = addr
                    break
            require(selected, "容器访问 Meta IPv6 HTTPS 失败，未切换到不可用地址")
            keep = dict(d.get("leases", {}))
            if last and last not in keep:
                keep[last] = now + GRACE
            leases = current(now, keep, selected)
            after = render(prev, selected, migrating)
            self.write(prev, after)
            self.confirm()
            self.verify_resolution(selected)
            require(routes4 == defaults(self.routes("-4")), "IPv4 默认路由发生变化")
            if self.gw:
                require(not any(self.scoped(r) and r["dst"] == "default" for r in self.routes()),
                        "专用默认路由未成功移除")
                for r in self.routes():
                    ip = r["dst"].split("/")[0]
                    if self.scoped(r) and ip in (set(keep) | set(added)) - set(leases):
                        self.rt("del", ip + "/128")
            d.update(leases=leases, selected=selected, last_ok=now)
            if scheduled:
                d["last_scheduled_ok"] = now
            self.persist()
            return selected
        except Exception:
            d.clear()
            d.update(original)
            if prev != after and self.read() == after:
                self.write(after, prev)
            for ip in added:
                if ip != d.get("selected") and any(self.scoped(r) and
                        r["dst"].split("/")[0] == ip for r in self.routes()):
                    self.rt("del", ip + "/128")
            raise

    def schedule(self):
        return ("# Managed by newapi-meta-ipv6\nSHELL=/bin/sh\nPATH=" + ENV["PATH"] + "\n"
                f"* * * * * root /usr/bin/python3 -I {self.runner} update "
                f"--container {self.name} --scheduled </dev/null >/dev/null 2>&1\n").encode()

    def job_guard(self):
        require(not self.job.is_symlink() and (not self.job.exists() or
                (self.data and self.job.read_bytes() == self.schedule())),
                "定时任务有冲突，未覆盖")

    def check(self):
        self.job_guard()
        require(cron_active(), "请先启用 cron 或 crond")
        rec = find_records(self.read())
        answers = resolve()
        d = self.data
        if not d:
            require(not rec, "已有托管记录但缺少安装数据，请先核实")
            dual = bool(defaults(self.routes()))
            if not dual:
                forwarding_ready()
            require(any(tls(ip, self.pid if dual else None) for ip in answers),
                    "未检测到可用的 Meta IPv6 HTTPS 出口")
            return {"installed": False, "ready": True, "mode": "existing" if dual else "dedicated",
                    "probe": "container" if dual else "host"}
        require(self.job.exists() and self.runner.is_file() and
                hashlib.sha256(self.runner.read_bytes()).hexdigest() == d["runner_hash"],
                "定时任务或执行文件异常，请核实后重新安装")
        require(rec and rec[0] == d["selected"], "缺少有效的托管记录，请运行更新")
        self.ensure_network(readonly=True)
        addr = rec[0]
        if self.gw:
            routes = self.routes()
            require(any(self.scoped(r) and r["dst"].split("/")[0] == addr for r in routes)
                    and not any(self.scoped(r) and r["dst"] == "default" for r in routes),
                    "专用路由异常，请运行更新")
        self.verify_resolution(addr)
        require(tls(addr, self.pid), "当前容器无法通过已绑定的地址访问 Meta，请更新")
        now = int(time.time())
        age = now - d.get("last_scheduled_ok", d["installed_at"])
        require(0 <= age < 200, "超过三分钟没有自动更新成功记录，请检查 cron 和日志")
        return {"installed": True, "mode": "dedicated" if self.gw else "existing",
                "ipv6": addr, "container_https": 200, "in_current_dns": addr in answers,
                "last_auto_s": age if "last_scheduled_ok" in d else None,
                "last_ok_s": now - d["last_ok"], "ipv4": defaults(self.routes("-4"))}

    def remove_files(self):
        self.job.unlink(missing_ok=True)
        self.runner.unlink(missing_ok=True)
        self.path.unlink(missing_ok=True)
        self.home.rmdir()

    def install(self, adopt=False):
        self.job_guard()
        require(cron_active(), "请先启动 cron 或 crond")
        script = SOURCE.read_bytes()
        if self.data:
            self.update()
        else:
            old = self.read()
            rec = find_records(old, adopt)
            if adopt:
                require(rec and rec[1].decode().strip().endswith(LEGACY),
                        "缺少旧版受管标记，不能接管")
                net = self.name + "-ipv6"
                require(net in self.c["NetworkSettings"]["Networks"], "旧版专网未连接")
            else:
                require(not rec, "发现无归属托管记录，请先核实")
                net = None if defaults(self.routes()) else "newapi-meta6-" + self.key
                if net:
                    require(not net_info(net), "同名 Docker 网络已存在")
                    forwarding_ready()
                    require(any(tls(addr) for addr in resolve()), "宿主机没有可用的 Meta IPv6 HTTPS 出口")
            self.data = dict(schema=1, name=self.name, identity=identity(self.c), legacy=adopt,
                             network=net, owner=os.urandom(16).hex(), installed_at=int(time.time()))
            if adopt:
                n = net_info(net)
                self.check_owner(n)
                self.data["nid"] = n["Id"]
            self.home.mkdir(mode=0o700)
            try:
                self.persist()
                self.update(migrating=adopt)
                self.install_files(script)
            except Exception:
                if adopt:
                    if getattr(self, "gw", None):
                        if not any(self.scoped(r) and r["dst"] == "default" for r in self.routes()):
                            self.rt("add", "default")
                        self.write(self.read(), old)
                        for r in self.routes():
                            ip = r["dst"].split("/")[0]
                            if self.scoped(r) and ip in self.data.get("leases", {rec[0]: 0}):
                                self.rt("del", ip + "/128")
                else:
                    hosts = self.read()
                    self.write(hosts, render(hosts, None))
                    self.release()
                self.remove_files()
                raise
            return
        self.install_files(script)

    def install_files(self, script):
        atomic(self.runner, script, 0o700)
        self.data.update(version=VERSION, runner_hash=hashlib.sha256(script).hexdigest())
        self.persist()
        atomic(self.job, self.schedule(), 0o644)

    def uninstall(self):
        self.job_guard()
        if not self.data:
            return {"installed": False, "changed": False}
        self.cid = None
        running = self.bind(allow_absent=True)
        net = self.data.get("network")
        n = net_info(net) if net else None
        if n:
            self.check_owner(n)
        if running:
            old = self.read()
            rec = find_records(old)
            require(not rec or rec[0] == self.data.get("selected"), "托管记录已变化，拒绝删除")
            routes4 = defaults(self.routes("-4"))
            self.write(old, render(old, None))
        self.release()
        if running:
            require(not find_records(self.read()) and routes4 == defaults(self.routes("-4")),
                    "请人工核对容器的 hosts 和 IPv4 路由")
        self.remove_files()
        return {"installed": False, "changed": True}


def run(a):
    require(os.geteuid() == 0 and sys.platform == "linux", "请在 Linux Docker 宿主机以 root 运行")
    for tool in ("docker", "nsenter", "ip", "curl"):
        require(shutil.which(tool, path=ENV["PATH"]), f"缺少命令 {tool}")
    require(sys.version_info >= (3, 9) and Path("/etc/cron.d").is_dir(),
            "需要 Python 3.9+ 和 /etc/cron.d")
    name = a.container or auto_name(a.action)
    key = ident(name)
    require(not a.scheduled or a.action == "update", "--scheduled 仅可用于自动更新")
    require(not a.adopt_legacy or a.action == "install", "--adopt-legacy 仅可用于安装")
    with locked(Path("/run/newapi-meta6-" + key + ".lock")):
        if a.action == "install":
            ROOT.mkdir(mode=0o700, exist_ok=True)
        if ROOT.exists() or ROOT.is_symlink():
            require(ROOT.is_dir() and not ROOT.is_symlink() and ROOT.stat().st_uid == 0
                    and not ROOT.stat().st_mode & 0o077, "安装根目录权限异常")
        m = Manager(name)
        if a.action == "uninstall":
            result = m.uninstall()
        else:
            if a.action == "update":
                require(m.data, "尚未安装，请先运行 install-ipv6.sh")
            m.bind()
            if a.action == "check":
                result = m.check()
            else:
                if a.action == "install":
                    m.install(a.adopt_legacy)
                else:
                    m.update(a.scheduled)
                result = dict(installed=True, ipv6=m.data["selected"],
                              mode="dedicated" if m.data.get("network") else "existing",
                              container_https=200)
        return dict(action=a.action, container=name, domain=DOMAIN, version=VERSION, **result)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("install", "update", "check", "uninstall"))
    p.add_argument("--container", help="目标 New API 容器名，多实例时必填")
    p.add_argument("--adopt-legacy", action="store_true", help="仅用于旧版专网的显式迁移")
    p.add_argument("--scheduled", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args()
    os.umask(0o077)
    try:
        print(json.dumps(run(a), ensure_ascii=False))
        return 0
    except Exception as exc:
        reason = str(exc) if isinstance(exc, Failure) else type(exc).__name__
        msg = f"newapi-meta6 {a.container or 'auto'} {a.action} 失败，{reason}"
        if a.scheduled:
            syslog.syslog(syslog.LOG_WARNING, msg)
        print(msg, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
