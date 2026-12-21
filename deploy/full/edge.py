"""Generate an independent Compose project. No edits to the customer's proxy."""

import hashlib
import json
import os
import re
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from archive import dump, gateway_file, require, sha, write

CADDY = "caddy:2.11.9-alpine"
LABEL = "io.newapi-meta.site"
LAYOUT = "io.newapi-meta.gateway"
MOUNT = "/etc/caddy"
REVISION = "/_meta_config_revision"


def run(*args, data=None, quiet=False, timeout=180):
    r = subprocess.run(
        list(map(str, args)),
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE if quiet else None,
        timeout=timeout,
    )
    require(not r.returncode, "命令执行失败 " + " ".join(str(x) for x in args[:3]))
    return r.stdout.decode().strip()


def docker(*args, **kw):
    return run("docker", *args, **kw)


def check_name(value, public=False):
    require(
        isinstance(value, str)
        and 0 < len(value) <= 253
        and all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
            for part in value.lower().split(".")
        )
        and (not public or "." in value and value.split(".")[-1].isalpha()),
        "域名只填完整主机名，如 meta.example.com",
    )
    return value.lower()


def identifier(value):
    require(
        isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,126}", value),
        "Docker 容器或网络名称无效",
    )
    return value


def scan():
    docker("compose", "version", "--short")
    require(docker("info", "--format", "{{.OSType}}") == "linux", "需要 Linux 容器")
    names = []
    for line in docker("ps", "--format", "{{.Names}} {{.Image}}").splitlines():
        name, image = line.split(" ", 1)
        if re.search(r"(?:^|/)new-?api(?:$|[:@])", image, re.I):
            names.append(name)
            print("发现 New API", name, image.split("@")[0])
        elif re.search("nginx|openresty|caddy", image, re.I):
            print("发现反向代理", name)
    for service in ("nginx", "caddy", "openresty"):
        if Path("/proc").exists() and any(
            p.exists() for p in (Path("/etc") / service, Path("/usr/local") / service)
        ):
            print("发现宿主安装目录", service)
    return names


def info(container):
    raw = docker(
        "inspect",
        "--type",
        "container",
        "--format",
        "{{.Id}} {{.State.Running}} {{json .NetworkSettings.Networks}}",
        identifier(container),
    )
    cid, live, nets = raw.split(" ", 2)
    require(live == "true", "New API 容器未启动")
    return cid, json.loads(nets)


def network(container, requested):
    cid, nets = info(container)
    choices = [n for n in nets if n not in ("bridge", "host", "none")]
    if not requested and len(choices) == 1:
        requested = choices[0]
    require(requested in choices, "请用 --network 指定已有用户网络。可用网络 " + ", ".join(choices))
    identifier(requested)
    published = json.loads(docker("inspect", "-f", "{{json .NetworkSettings.Ports}}", cid)) or {}
    for mapping in published.values():
        for p in mapping or []:
            require(
                p["HostIp"] in ("127.0.0.1", "::1"),
                "发现对外发布的 New API 端口。请先限制为 127.0.0.1 或仅供 Docker 网络使用，防止绕过隔离",
            )
    return cid, requested


PROBE_ROOT = Path("/etc/newapi-meta-probes")


def probe_folder(cfg, create=False, *, management=False):
    require(re.fullmatch("[0-9a-f]{20}", cfg["site"]), "站点标识错误")
    root = Path("/etc/newapi-meta-route-auth") if management else PROBE_ROOT
    if management == "task":
        root = Path("/etc/newapi-meta-task-auth")
    folder = root / cfg["site"]
    for parent in (root, folder):
        if create and not parent.exists():
            parent.mkdir(mode=0o700)
            if parent == folder:
                os.chown(parent, 0, 65532)
                parent.chmod(0o750)
        require(
            parent.is_dir() and not parent.is_symlink() and parent.stat().st_uid == 0
            and not (parent.stat().st_mode & 0o027),
            "请先用 sudo ./meta task-token 保存只读任务令牌" if management == "task" else
            "请先用 sudo ./meta proxy-token 保存受限管理令牌" if management else
            "请先在本机用 sudo ./meta probe-key --channel 渠道编号 保存独立凭据",
        )
    return folder


def probe_mount(cfg, res, networks, *, web=False):
    mode = cfg.get("probe_origin", "off")
    if mode == "off" or cfg.get("playback", "on") == "off":
        return
    # Empty installs can bind their first key in the browser. Never skip
    # permission checks when an existing external directory is present.
    folder = PROBE_ROOT / cfg["site"]
    legacy = not web or folder.exists() or folder.is_symlink()
    directory = probe_folder(cfg) if legacy else None
    credential = False
    for f in directory.iterdir() if legacy else ():
        require(re.fullmatch(r"channel-[1-9][0-9]*[.]key", f.name)
                and not f.is_symlink() and f.is_file() and f.stat().st_uid == 0
                and f.stat().st_gid == 65532 and f.stat().st_mode & 0o777 == 0o440,
                "探测目录只能包含受限的渠道密钥文件")
        credential = True
    if legacy:
        require(credential, "请先用 probe-key 配置渠道授权")
        res["volumes"].append(dict(type="bind", source=str(directory), target="/run/meta-probes",
                               read_only=True, bind={"create_host_path": False}))
    res["environment"]["META_PROBE_ORIGIN"] = mode
    lookup = cfg.get("task_lookup")
    if lookup:
        res["environment"]["META_TASK_LOOKUP"] = lookup
    # Keep explicit task lookup separate from the optional proxy grant.
    grants = []
    if mode in ("inherit", "inherit-ipv6"):
        grants.append((True, "meta-route", "proxy-token"))
    if lookup == "on":
        old = Path("/etc/newapi-meta-task-auth") / cfg["site"]
        if not web or old.exists() or old.is_symlink():
            grants.append(("task", "meta-task", "task-token"))
    for management, target, command in grants:
        auth = probe_folder(cfg, management=management)
        token = auth / "access.token"
        require(list(auth.iterdir()) == [token] and not token.is_symlink() and token.is_file()
                and token.stat().st_uid == 0 and token.stat().st_gid == 65532
                and token.stat().st_mode & 0o777 == 0o440,
                f"请先用 sudo ./meta {command} 保存受限管理令牌")
        res["volumes"].append(dict(type="bind", source=str(auth), target="/run/" + target,
                                   read_only=True, bind={"create_host_path": False}))
    if mode in ("ipv6", "inherit-ipv6"):
        # Dedicated IPv6-only egress. Keep the existing IPv4 route and do not
        # attach Resources to the stock host's private database network.
        networks["probe6"] = dict(enable_ipv6=True, enable_ipv4=False)
        if isinstance(res["networks"], list):
            res["networks"].append("probe6")
        else:
            res["networks"]["probe6"] = {}


def check_cfg(cfg):
    require(cfg.get("task_lookup", "off") in ("on", "off"), "任务归属查询开关无效")
    require(cfg.get("probe_origin", "off") in ("direct", "ipv6", "inherit", "inherit-ipv6", "manual", "off"), "探测出口无效")
    require(cfg.get("adaptive", "on") in ("on", "off"), "自适应播放开关无效")
    require(cfg.get("playback", "on") in ("on", "off"), "播放缓冲开关无效")
    require(re.fullmatch("[0-9a-f]{20}", cfg["site"]), "站点标识错误")
    for k in ("main", "compat"):
        require(check_name(cfg[k], True) == cfg[k], "站点域名有误")
    require(cfg["main"] != cfg["compat"], "主域名和兼容域名不能相同")
    for k in ("container", "network"):
        identifier(cfg[k])
    require(
        cfg.get("channel") is None or (type(cfg["channel"]) is int and cfg["channel"] > 0),
        "渠道编号错误",
    )
    require(cfg["mode"] in ("local", "proxy", "direct"), "入口模式无效")
    if cfg.get("host_bridge") is not None:
        require(
            cfg["mode"] == "direct"
            and type(cfg["host_bridge"]) is int
            and 1024 <= cfg["host_bridge"] <= 65535
            and type(cfg["port"]) is int
            and 1024 <= cfg["port"] <= 65535
            and len({cfg["host_bridge"], cfg["port"], 9080}) == 3,
            "宿主回环接法仅限 direct，回环端口需互异且不与健康端口冲突",
        )
        require(len(cfg["container"]) <= 100, "原版容器名过长")
    for k in ("upstream_port", "port"):
        require(isinstance(cfg[k], int) and 1 <= cfg[k] <= 65535, "端口需在 1 至 65535 之间")


def verify_host_bridge(cfg):
    if not cfg.get("host_bridge"):
        return
    published = (
        json.loads(
            docker(
                "inspect",
                "--type",
                "container",
                "-f",
                "{{json .NetworkSettings.Ports}}",
                cfg["container"],
            )
        )
        or {}
    )
    required = {"HostIp": "127.0.0.1", "HostPort": str(cfg["host_bridge"])}
    require(
        required in (published.get(str(cfg["upstream_port"]) + "/tcp") or []),
        "回环地址与指定原版容器端口不符，拒绝转发",
    )


def preflight(cfg):
    ports = [80, 443] if cfg["mode"] == "direct" else [cfg["port"]]
    if cfg.get("host_bridge"):
        ports.extend([cfg["port"], 9080])
    for p in ports:
        with socket.socket() as s:
            try:
                s.bind(("0.0.0.0" if cfg["mode"] == "direct" and p in (80, 443) else "127.0.0.1", p))
            except OSError as e:
                raise ValueError(
                    f"端口 {p} 无法使用。已有反向代理请选择 proxy 模式并指定空闲端口"
                ) from e
    if cfg["mode"] == "direct":
        for domain in (cfg["main"], cfg["compat"]):
            try:
                socket.getaddrinfo(domain, 443)
            except socket.gaierror as exc:
                raise ValueError(f"{domain} 尚未解析，请先设置 DNS") from exc


def render(template, cfg, bridge=None):
    check_cfg(cfg)
    addr = cfg["container"] + ":" + str(cfg["upstream_port"])
    site = "mr-" + cfg["site"]
    raw = template.replace("{$META_RESOURCES:meta-resources:8080}", site + ":8080")
    raw = raw.replace("{$NEW_API_UPSTREAM:newapi:3000}", addr)

    def label(m):
        name = cfg["main" if m[1] == "gateway" else "compat"]
        if cfg["mode"] == "local":
            return name + " {\n\ttls internal"
        if cfg["mode"] == "proxy":
            return "http://" + name + ":8080 {"
        return name + " {"

    raw = re.sub(r"^(gateway|meta)\.example\.com \{$", label, raw, flags=re.M)
    if cfg["mode"] == "proxy":
        raw = re.sub(
            r"^\s+header_up (?:X-Real-IP |CF-Connecting-IP |-True-Client-IP).*?\n", "", raw, flags=re.M
        )
        raw = raw.replace("{remote_host}", "{http.request.header.X-Real-IP}")
        raw = raw.replace("reverse_proxy " + addr + "\n", "reverse_proxy " + addr + " {\n\t\t}\n")
        raw = raw.replace(
            "reverse_proxy " + addr + " {",
            "reverse_proxy " + addr + " {\n\t\t\theader_up X-Forwarded-Proto https\n"
            "\t\t\theader_up X-Forwarded-For {http.request.header.X-Real-IP}\n"
            "\t\t\theader_up X-Real-IP {http.request.header.X-Real-IP}\n"
            "\t\t\theader_up CF-Connecting-IP {http.request.header.X-Real-IP}\n"
            "\t\t\theader_up -True-Client-IP",
        )
    if cfg.get("host_bridge"):
        require(bridge and "newapi.sock" in bridge, "缺少受限的回环网关模板")
        target = "127.0.0.1:" + str(cfg["host_bridge"])
        raw = raw.replace(addr, target).replace(site + ":8080", "127.0.0.1:" + str(cfg["port"]))
        # Keep the same source headers on both HTTPS domains in host mode.
        start = raw.index("\n", raw.index("\n" + cfg["compat"] + " {") + 1)
        settings = raw[start : raw.index("\n\t@files ", start)]
        head = "\n" + cfg["main"] + " {"
        raw = raw.replace(head, head + settings, 1)
        raw = raw.replace(
            "reverse_proxy " + target + "\n",
            "reverse_proxy "
            + target
            + """ {
            header_up X-Real-IP {remote_host}
            header_up CF-Connecting-IP {remote_host}
            header_up -True-Client-IP
            flush_interval -1
        }
""",
            1,
        )
        raw = (
            """{
    admin off
    servers {
        protocols h1 h2
    }
}
"""
            + raw
            + "\n"
            + bridge.replace("127.0.0.1:18080", target)
        )
        addr = target
    resource_addr = "127.0.0.1:" + str(cfg["port"]) if cfg.get("host_bridge") else site + ":8080"
    raw += f"""
http://:9080 {{
    bind 127.0.0.1
    reverse_proxy /healthz {resource_addr}
    reverse_proxy /api/status {addr}
}}
"""
    return raw


def entry_alias(cfg):
    # A front proxy sharing a user network with several sites cannot rely on
    # Compose's common "edge" alias or on addresses that change on recreation.
    return "npmeta-" + cfg["site"] + "-entry"


def snippets(cfg, directory, bridge=False):
    addr = entry_alias(cfg) + ":8080" if bridge else "127.0.0.1:" + str(cfg["port"])
    prefix = "front.docker" if bridge else "front"
    name = cfg["main"] + ", " + cfg["compat"]
    write(
        directory / (prefix + ".caddy"),
        name + " {\n\treverse_proxy " + addr + " {\n\t\theader_up X-Real-IP {remote_host}\n\t}\n}\n",
    )
    # Re-resolve the Compose alias for each new gateway address after upgrades.
    target = "proxy_pass http://" + addr + ";"
    if bridge:
        target = (
            "resolver 127.0.0.11 valid=5s ipv6=off;\n"
            f"    set $npmeta_entry {addr};\n"
            "    proxy_pass http://$npmeta_entry;"
        )
    write(
        directory / (prefix + ".nginx"),
        """# Insert into BOTH HTTPS server blocks. Replace the existing location /.
location / {
    client_max_body_size 96m;
    """
        + target
        + """
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_http_version 1.1;
    proxy_read_timeout 600s;
    proxy_buffering off;
}
""",
    )


def compose(root, cfg, *args, **kw):
    project = "npmeta-" + cfg["site"]
    return docker(
        "compose", "--env-file", "/dev/null", "-p", project, "-f", root / "compose.json", *args, **kw
    )


def owned(cfg):
    """Scope Docker operations to two managed services only."""
    site = cfg["site"]
    found = {}
    for cid in docker(
        "ps", "-aq", "--filter", "label=com.docker.compose.project=npmeta-" + site
    ).splitlines():
        row = json.loads(docker("inspect", "-f", "{{json .Config.Labels}}", cid))
        svc = row.get("com.docker.compose.service")
        require(
            row.get(LABEL) == site and svc in ("edge", "resources") and svc not in found,
            "Docker 项目包含来源不明的容器，已停止操作",
        )
        found[svc] = cid
    return found


def guard_gateway(root, cfg):
    """Do not expose extra files or overwrite untracked edits during a long build."""
    folder = root / "edge-config"
    require(not folder.is_symlink(), "入口目录不能是软链接")
    if folder.exists():
        require(folder.is_dir() and all(
            p.name == "Caddyfile" and not p.is_symlink() and p.is_file() for p in folder.iterdir()
        ), "入口目录只能存放受管 Caddyfile")
    require(not (root / "runtime").is_symlink(), "运行目录不能是软链接")
    if (root / "compose.json").is_file():
        labels = json.loads((root / "compose.json").read_text())["services"]["edge"]["labels"]
        expected = cfg.get("edge_sha256") or labels.get("io.newapi-meta.config")
        if expected:
            require(sha(gateway_file(root)) == expected,
                    "入口文件与上次部署不一致，请备份人工修改，核对后再升级")
    else:
        require(not (folder / "Caddyfile").exists(), "新站目录已有未受管的入口配置")


def candidate(root, cfg, repo):
    """Validate staged files before touching a live bind mount or stopping services."""
    check_cfg(cfg)
    guard_gateway(root, cfg)
    template = (repo / "deploy/resources/Caddyfile.example").read_text()
    verify_host_bridge(cfg)
    bridge = (
        (repo / "deploy/resources/host-bridge.Caddyfile").read_text() if cfg.get("host_bridge") else None
    )
    raw = render(template, cfg, bridge)
    if not cfg.get("host_bridge"):
        raw = "{\n    admin off\n}\n" + raw
    # The revision is served only on the existing loopback health listener.
    marker = hashlib.sha256(raw.encode()).hexdigest()
    anchor = "http://:9080 {\n    bind 127.0.0.1\n"
    require(raw.count(anchor) == 1, "缺少唯一的内部健康检查入口")
    body = raw.replace(anchor, anchor + f"    respond {REVISION} {marker}\n")
    with tempfile.TemporaryDirectory(dir=root) as stage:
        write(Path(stage) / "Caddyfile", body)
        docker("run", "--rm", "--network", "none", "-v", stage + ":" + MOUNT + ":ro",
               CADDY, "caddy", "validate", "--config", MOUNT + "/Caddyfile", quiet=True)
    return body


def compose_spec(root, cfg, image):
    """Render the desired topology without touching the running site's files."""
    gateway = root / "edge-config"
    site = cfg["site"]
    shared = dict(
        restart="unless-stopped", labels={LABEL: site}, security_opt=["no-new-privileges:true"]
    )
    db = {
        "type": "bind",
        "source": str(root / "data"),
        "target": "/data",
        "bind": {"create_host_path": False},
    }
    res = dict(
        shared,
        image=image,
        read_only=True,
        cap_drop=["ALL"],
        pids_limit=96,
        mem_limit="1g",
        networks={"gateway": {"aliases": ["mr-" + site]}},
        volumes=[db, dict(db, source=str(root / "previews"), target="/previews")],
        environment={
            "NEW_API_URL": "http://" + cfg["container"] + ":" + str(cfg["upstream_port"]),
            "META_DB_PATH": "/data/meta.db",
            "META_PLAYBACK": cfg.get("playback", "on"),
            "META_ADAPTIVE": cfg.get("adaptive", "on"),
        },
    )
    ports = (
        ["80:80", "443:443"]
        if cfg["mode"] == "direct"
        else ["127.0.0.1:" + str(cfg["port"]) + (":443" if cfg["mode"] == "local" else ":8080")]
    )
    edge = dict(
        shared,
        image=CADDY,
        networks=["gateway", "front"],
        ports=ports,
        volumes=[
            dict(type="bind", source=str(gateway), target=MOUNT, read_only=True,
                 bind={"create_host_path": False}),
            str(root / "tls") + ":/data",
            str(root / "config") + ":/config",
        ],
        # Never put the content digest in Compose: it would force a restart on every reload.
        labels={LABEL: site, LAYOUT: "directory-v1"},
    )
    networks = {"front": {}, "gateway": {"external": True, "name": cfg["network"]}}
    if cfg["mode"] == "proxy":
        edge["networks"] = {"gateway": {"aliases": [entry_alias(cfg)]}, "front": {}}
    if cfg.get("host_bridge"):
        link = root / "config" / "meta-link"
        require(not link.is_symlink(), "私有套接字目录不能是软链接")
        # Only the official gateway uses the host network. Resources never joins the database network.
        edge.pop("ports")
        edge.pop("networks")
        edge.update(network_mode="host", container_name=cfg["container"] + "-caddy")
        networks = {"resources": {}}
        res.update(
            networks=["resources"],
            ports=["127.0.0.1:" + str(cfg["port"]) + ":8080"],
            container_name=cfg["container"] + "-meta-resources",
        )
        res["environment"].update(NEW_API_URL="http://newapi", NEW_API_SOCKET="/run/link/newapi.sock")
        res["volumes"].append(str(link) + ":/run/link:ro")
    res["volumes"].extend([
        dict(db, source=str(root / "vault"), target="/run/meta-vault"),
        dict(db, source=str(root / "vault-master"), target="/run/meta-master", read_only=True),
    ])
    res["environment"].update(META_VAULT_SITE=site, META_PRIMARY=cfg["main"], META_COMPAT=cfg["compat"])
    probe_mount(cfg, res, networks, web=True)
    return dict(services=dict(resources=res, edge=edge), networks=networks)


def artifacts(root, cfg, repo, spec, body, *, reuse=False):
    folder = root / "runtime"
    folder.mkdir(exist_ok=True)
    gateway = root / "edge-config"
    gateway.mkdir(mode=0o700, exist_ok=True)
    changed = write(gateway / "Caddyfile", body)
    cfg["edge_sha256"] = hashlib.sha256(body.encode()).hexdigest()
    print("入口配置已更新" if changed else "入口配置未变，保留原文件")
    write(folder / "plugin.js", (repo / "plugin.js").read_bytes())
    if cfg["mode"] == "proxy":
        snippets(cfg, folder)
        snippets(cfg, folder, bridge=True)
    if cfg.get("host_bridge") and not reuse:
        link = root / "config" / "meta-link"
        require(not link.is_symlink(), "私有套接字目录不能是软链接")
        link.mkdir(exist_ok=True)
        os.chown(link, 0, 65532)
        link.chmod(0o750)
    dump(root / "compose.json", spec)
    compose(root, cfg, "config", "-q")


def vault_paths(root):
    # These two paths are never part of an application snapshot or restore.
    folder, wrapping = root / "vault", root / "vault-master"
    require(not wrapping.is_symlink(), "主密钥目录不能是符号链接")
    wrapping.mkdir(mode=0o700, exist_ok=True)
    master = wrapping / "site.key"
    require(not folder.is_symlink() and not master.is_symlink(), "凭据存储路径不能是符号链接")
    folder.mkdir(mode=0o700, exist_ok=True)
    require(folder.is_dir(), "请核对独立凭据目录")
    if not master.exists():
        require(not any(folder.iterdir()), "凭据主密钥缺失，请单独恢复原密钥")
        with master.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(os.urandom(32))
            f.flush()
            os.fsync(f.fileno())
    stat = master.stat()
    require(master.is_file() and stat.st_size == 32 and stat.st_nlink == 1
            and not (stat.st_mode & 0o037) and stat.st_uid == os.geteuid(),
            "凭据主密钥或权限异常，停止升级")
    require(list(wrapping.iterdir()) == [master], "主密钥目录存在未知文件")
    return folder, wrapping


def volume(folder, init=False):
    require(not folder.is_symlink() and folder.is_dir(), "数据目录丢失或为软链接")
    if init:
        require(not list(folder.iterdir()), "将初始化的目录必须为空")
    else:
        require(
            {p.name for p in folder.iterdir()}
            <= {"meta.db", "meta.db-shm", "meta.db-wal", "meta.db.binding-key"}
            and all(p.is_file() and not p.is_symlink() for p in folder.iterdir()),
            "资源目录中存在未知文件",
        )
    vault, master = vault_paths(folder.parent)
    # Separate from the database allow-list. No preview media in snapshots.
    cache = folder.parent / "previews"
    require(not cache.is_symlink(), "播放缓存目录不能是软链接")
    cache.mkdir(mode=0o700, exist_ok=True)
    require(cache.is_dir() and all(
        not p.is_symlink() and (
            (p.name.startswith("part-work-") and p.is_file()) or
            (p.name.startswith("work-") and p.is_dir())
        ) for p in cache.iterdir()), "播放缓存目录中存在未知文件")
    docker(
        "run",
        "--rm",
        "--network",
        "none",
        "-v",
        str(cache) + ":/previews",
        "-v", str(vault) + ":/vault",
        "-v", str(master) + ":/master",
        "-v",
        str(folder) + ":/data",
        "--entrypoint",
        "sh",
        CADDY,
        "-ec",
        "chown 0:65532 /master; chmod 750 /master; "
        'if [ "$(stat -c %u:%g:%a /master/site.key)" != 0:65532:440 ]; then '
        "chown 0:65532 /master/site.key; chmod 440 /master/site.key; fi; "
        "chown 65532:65532 /vault; chmod 700 /vault; "
        "chown 65532:65532 /data /previews; chmod 700 /data /previews; for f in /data/meta.db*; do "
        '[ ! -f "$f" ] || { chown 65532:65532 "$f"; chmod 600 "$f"; }; done',
    )


def wait_resource(root, cfg):
    for _ in range(25):
        try:
            compose(
                root, cfg, "exec", "-T", "resources", "/meta-resources", "health", quiet=True, timeout=8
            )
            return
        except ValueError:
            time.sleep(1)
    raise ValueError("资源服务没有就绪，请检查数据挂载和配对文件")


def verify_mount(root, cfg, cid):
    path = gateway_file(root)
    legacy = path.parent == root / "runtime"
    target = MOUNT + "/Caddyfile" if legacy else MOUNT
    source = path if legacy else path.parent
    mounts = json.loads(docker("inspect", "-f", "{{json .Mounts}}", cid))
    bound = [m for m in mounts if m["Destination"] == MOUNT or m["Destination"].startswith(MOUNT + "/")]
    require(len(bound) == 1 and bound[0]["Destination"] == target and bound[0]["Type"] == "bind"
            and not bound[0]["RW"] and Path(bound[0]["Source"]).resolve() == source.resolve(),
            "Caddy 配置挂载来源、目标或只读属性不符")
    digest = sha(path)
    require(digest == docker("exec", cid, "sha256sum", MOUNT + "/Caddyfile", quiet=True).split()[0],
            "容器与宿主配置不一致")
    if legacy:
        require(not cfg.get("edge_sha256"), "缺少新版入口配置目录")
        return None
    require(cfg.get("edge_sha256") == digest, "宿主配置与已部署摘要不符")
    body = path.read_bytes()
    prefix = f"    respond {REVISION} ".encode()
    matches = re.findall(rb"^" + prefix + rb"([0-9a-f]{64})\n", body, re.MULTILINE)
    require(len(matches) == 1, "配置版本标记缺失")
    raw = body.replace(prefix + matches[0] + b"\n", b"")
    revision = hashlib.sha256(raw).hexdigest()
    require(revision == matches[0].decode(), "配置版本标记不符")
    return revision


def loaded(cid, revision, attempts=1):
    for i in range(attempts):
        if i:
            time.sleep(0.35)
        try:
            if docker("exec", cid, "wget", "-T", "2", "-qO-",
                      "http://127.0.0.1:9080" + REVISION, quiet=True, timeout=5) == revision:
                return True
        except (ValueError, subprocess.TimeoutExpired):
            pass
    return False


def supports_reload(cid):
    # Only signal the pinned official image running our exact file-based command.
    image = docker("inspect", "-f", "{{.Config.Image}}", cid)
    argv = docker("exec", cid, "cat", "/proc/1/cmdline", quiet=True).rstrip("\0").split("\0")
    return image == CADDY and argv == [
        "caddy", "run", "--config", MOUNT + "/Caddyfile", "--adapter", "caddyfile"
    ]


def apply_gateway(root, cfg):
    previous = owned(cfg).get("edge")
    compose(root, cfg, "up", "-d", "--no-build", "--no-deps", "edge")
    cid = owned(cfg)["edge"]
    revision = verify_mount(root, cfg, cid)
    if revision is None:  # Returning to a legacy deployment during rollback.
        return
    if previous != cid:
        print("已创建或迁移 Caddy 入口")
    elif loaded(cid, revision, 2):
        print("运行配置一致，复用现有 Caddy")
        return
    elif supports_reload(cid):
        docker("kill", "--signal=USR1", cid)
        print("已请求 Caddy 热加载")
    else:
        print("当前启动方式不支持热加载，仅重建受管 Caddy")
        compose(root, cfg, "up", "-d", "--no-build", "--no-deps", "--force-recreate", "edge")
        cid = owned(cfg)["edge"]
        require(verify_mount(root, cfg, cid) == revision, "重建后入口配置不一致")
    require(loaded(cid, revision, 15), "Caddy 未加载目标版本")


def check(root, cfg):
    check_cfg(cfg)
    found = owned(cfg)
    require(len(found) == 2, "配套容器未全部运行")
    revision = verify_mount(root, cfg, found["edge"])
    if revision is None:
        print("旧版单文件挂载，请使用 upgrade 迁移，无法确认内存配置版本")
    else:
        require(loaded(found["edge"], revision), "Caddy 运行版本与磁盘配置不一致")
        print("Caddy 目录挂载、文件摘要及运行版本通过", revision[:12])
    network(cfg["container"], cfg["network"])
    verify_host_bridge(cfg)
    wait_resource(root, cfg)
    print(compose(root, cfg, "exec", "-T", "resources", "/meta-resources", "verify"))
    for path in ("api/status", "healthz"):
        for n in range(12):
            try:
                reply = docker(
                    "exec",
                    found["edge"],
                    "wget",
                    "-T",
                    "5",
                    "-qO-",
                    "http://127.0.0.1:9080/" + path,
                    quiet=True,
                )
                obj = json.loads(reply)
                require(obj.get("ok") or obj.get("success"), "入口返回异常")
                print("入口内网检查", path, obj.get("version") or obj["data"]["version"])
                break
            except (ValueError, KeyError):
                if n == 11:
                    raise ValueError("反代无法访问目标服务 " + path)
                time.sleep(1)
