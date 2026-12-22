"""One-site lifecycle for stock New API and the official Caddy image."""

import argparse
import fcntl
import getpass
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import sqlite3
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

from archive import DB, KEY, dump, read_json, require, sha, snapshot, unpack, write
from edge import (
    apply_gateway,
    artifacts,
    candidate,
    check,
    check_cfg,
    check_name,
    compose,
    compose_spec,
    docker,
    entry_alias,
    guard_gateway,
    network,
    owned,
    preflight,
    probe_folder,
    probe_mount,
    run,
    scan,
    verify_host_bridge,
    volume,
    wait_resource,
)
from native import Client, selected_upload

REPO = Path(__file__).resolve().parents[2]
SOURCE = REPO / "plugin.js"
# Plugin-only patches can keep this service release and its image unchanged.
RESOURCE_VERSION = "2.3.13"
UPSTREAM = "https://github.com/LickJCR/newapi-plugin-meta.git"
DEFAULT = "/opt/newapi-meta"
ACTIONS = ("detect", "install", "check", "upgrade", "backup", "verify", "restore", "uninstall", "playback-stats", "probe-key", "proxy-token", "task-token", "playback-diagnose", "billing-review")


def parser():
    p = argparse.ArgumentParser(prog="./meta", description="New API Meta 完整版管理工具")
    p.add_argument("action", choices=ACTIONS, nargs="?")
    p.add_argument("archive", nargs="?", help="restore 或 verify 使用的 .tar 文件")
    p.add_argument("--home", default=DEFAULT, help="独立站点目录，默认 " + DEFAULT)
    p.add_argument("--container", help="原版 New API 容器名")
    p.add_argument("--network", help="已有 Docker 用户网络名")
    p.add_argument("--main", help="主站域名")
    p.add_argument("--compat", help="Meta 专用域名")
    p.add_argument("--upstream-port", type=int, help="容器内端口，默认 3000")
    p.add_argument("--mode", choices=("direct", "proxy", "local"), help="自动 HTTPS、已有反代、本机 TLS")
    p.add_argument("--port", type=int, help="proxy/local 的宿主回环端口")
    p.add_argument(
        "--host-bridge",
        type=int,
        help="Linux direct 模式，使用原版已发布的宿主回环端口，--port 指定资源回环端口",
    )
    p.add_argument("--channel", type=int, help="已有官方 Meta 渠道的编号")
    p.add_argument("--playback", choices=("on", "off"), help="安装或升级时设置短时播放缓冲")
    p.add_argument("--adaptive", choices=("on", "off"), help="正式播放自适应提速，默认开启")
    p.add_argument("--task-lookup", choices=("on", "off"), help="自动核实任务渠道，需先用 task-token 保存 log:read 令牌")
    p.add_argument("--probe-origin", choices=("ipv6", "direct", "off", "inherit", "inherit-ipv6", "manual"),
                   help="探测出口。inherit 跟随 SOCKS5H，inherit-ipv6 无代理时允许 IPv6，manual 由站长同步")
    p.add_argument("--manual", action="store_true", help="只部署配套服务，原版后台由站长自行设置")
    p.add_argument("--evidence", help="billing-review 可选的人工核对凭证 CSV 路径")
    p.add_argument("--credentials-stdin", action="store_true", help="从标准输入读取临时认证 JSON")
    p.add_argument("--latest", action="store_true", help="从固定官方项目的 main 拉取新安装包并升级")
    p.add_argument("--disable", action="store_true", help="卸载时一并停用向导新建的渠道和独占插件")
    p.add_argument("--recover", action="store_true", help="恢复到空目录，已确认原站用户及令牌归属相同")
    p.add_argument("-y", "--yes", action="store_true", help="确认操作，仍需提供全部必填参数")
    return p


def ask(msg, default=None):
    require(sys.stdin.isatty(), "需要参数 " + msg)
    return input(msg + (" [" + default + "]" if default else "") + " ").strip() or default


def confirm(args, msg):
    print(msg, flush=True)
    if not args.yes:
        require((ask("确认继续？输入 yes", "no") or "").lower() == "yes", "已取消")


def credentials(args):
    if args.credentials_stdin:
        require(not sys.stdin.isatty(), "请通过安全管道提供凭据")
        return json.load(sys.stdin)
    require(sys.stdin.isatty(), "请在终端使用向导，或使用 --credentials-stdin / --manual")
    user = ask("原版 New API 站长用户名")
    require(user, "用户名不能为空")
    return dict(username=user, password=getpass.getpass("站长密码（不回显） "))


def probe_key(cfg, channel):
    require(os.geteuid() == 0, "请使用 sudo 配置渠道探测授权")
    if channel is None:
        require(sys.stdin.isatty(), "请用 --channel 指定 Meta 官方渠道编号")
        number = ask("Meta 官方渠道的数字编号")
        require(number and re.fullmatch(r"[1-9][0-9]*", number), "渠道编号应为正整数")
        channel = int(number)
    require(channel > 0, "渠道编号应为正整数")
    folder = probe_folder(cfg, create=True)
    save_credential(folder, f"channel-{channel}.key", f"输入渠道 {channel} 的 Meta 官方 Key（不回显） ")


def task_token(cfg):
    require(os.geteuid() == 0, "请使用 sudo 配置任务归属查询")
    folder = probe_folder(cfg, create=True, management="task")
    save_credential(folder, "access.token", "原版专用管理令牌（仅 log:read，不回显） ")


def proxy_token(cfg):
    require(os.geteuid() == 0, "请使用 sudo 配置代理同步")
    folder = probe_folder(cfg, create=True, management=True)
    save_credential(folder, "access.token", "原版管理令牌（channel:read，自动识别新任务另需 log:read，不回显） ")


def save_credential(folder, name, prompt):
    target = folder / name
    require(not target.is_symlink(), "密钥文件不能是软链接")
    if sys.stdin.isatty():
        secret = getpass.getpass(prompt)
    else:
        secret = sys.stdin.buffer.read(4097).rstrip(b"\r\n").decode("ascii", "replace")
    require(12 <= len(secret) <= 4095 and all(33 <= ord(c) <= 126 for c in secret), "密钥格式无效")
    if name == "access.token":
        require(re.fullmatch("nap_[a-zA-Z0-9_-]{43}", secret), "请使用原版受限管理令牌，勿输入上游 Key、管理员密码或登录会话")
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as fp:
        temp = Path(fp.name)
        try:
            fp.write((secret + "\n").encode())
            fp.flush()
            os.fsync(fp.fileno())
            os.fchown(fp.fileno(), 0, 65532)
            os.fchmod(fp.fileno(), 0o440)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
    print("已保存渠道只读凭据", target, "。该文件不随资源备份导出。")


def verify_release():
    lines = (REPO / "SHA256SUMS").read_text().splitlines()
    sums = {row[66:]: row[:64] for row in lines if len(row) > 66}
    targets = [SOURCE, REPO / "meta", REPO / "deploy/resources/Caddyfile.example"]
    targets.append(REPO / "deploy/resources/host-bridge.Caddyfile")
    for sub in ("deploy/full", "resources"):
        targets.extend(
            p
            for p in (REPO / sub).iterdir()
            if p.is_file()
            and (
                p.suffix in (".go", ".py")
                or p.name in ("Dockerfile", "go.mod", "go.sum", ".dockerignore")
            )
        )
    for p in targets:
        require(
            not p.is_symlink() and sums.get(str(p.relative_to(REPO))) == sha(p),
            "本地文件与 SHA256SUMS 不一致 " + p.name,
        )
    match = re.search(r'key: "meta-muse-video", version: "([0-9]+\.[0-9]+\.[0-9]+)"', SOURCE.read_text())
    require(match, "无法确认插件版本")
    version = match[1]
    require(
        'const version = "' + RESOURCE_VERSION + '"' in (REPO / "resources/main.go").read_text(),
        "资源服务版本与本安装包不一致",
    )
    inputs = {p.name: sha(p) for p in targets if p.parent == REPO / "resources"}
    return version, fingerprint(inputs)


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def newcfg(args, old=None):
    names = scan()
    container = args.container or (names[0] if len(names) == 1 else ask("New API 容器名"))
    cid, net = network(container, args.network)
    container = docker("inspect", "-f", "{{.Name}}", cid).lstrip("/")
    mode = args.mode or ask("入口模式 direct / proxy / local", "proxy")
    main = check_name(args.main or ask("主站域名"), True)
    compat = check_name(args.compat or ask("Meta 兼容域名"), True)
    if old:
        require((main, compat) == (old["main"], old["compat"]), "必须与备份中的域名一致")
    cfg = dict(
        site=old["site"] if old else secrets.token_hex(10),
        main=main,
        compat=compat,
        container=container,
        network=net,
        mode=mode,
        port=args.port if args.port is not None else (18443 if mode == "local" else 18088),
        upstream_port=args.upstream_port if args.upstream_port is not None else 3000,
        channel=args.channel,
        host_bridge=args.host_bridge,
        playback=(old or {}).get("playback", "on"),
        active=False,
    )
    check_cfg(cfg)
    require(not owned(cfg), "已有同站项目，不能并行恢复两个实例")
    return cfg


@contextmanager
def locked(root):
    require(
        root.is_absolute()
        and len(root.parts) >= 3
        and root != REPO
        and REPO not in root.parents
        and root not in REPO.parents
        and not root.is_symlink()
        and root.resolve() == root
        and not re.search(r"[:,$\x00-\x1f]", str(root)),
        "请选择代码仓库以外的专用绝对路径，禁止软链接",
    )
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(
        root.stat().st_uid == os.geteuid() and root.stat().st_mode & 0o077 == 0,
        "目录必须由当前用户独占，权限 0700",
    )
    for name in ("site.json", "compose.json", "data", "previews", "runtime", "edge-config", "tls", "config", "backups", ".lock"):
        require(not (root / name).is_symlink(), "站点路径不能是软链接")
    with (root / ".lock").open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise ValueError("同一目录已有管理命令在运行，稍后再试") from e
        if not (root / "site.json").exists():
            require(set(p.name for p in root.iterdir()) == {".lock"}, "请选择全新的空目录")
        yield


def preview_receipts(lines, site):
    """Aggregate only the active Caddy file, including interrupted writes."""
    count = size = partial = 0
    for line in lines.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue  # A concurrent writer may still be completing the last line.
        if not isinstance(row, dict) or row.get("logger") != "http.log.access.preview_" + site:
            continue
        if "transfer" in row and str(row.get("rendition")) != "1":
            continue
        if type(row.get("size")) is int and row["size"] >= 0:
            count += 1
            size += row["size"]
            partial += int(row.get("status") == 206)
    return {"responses": count, "bytes_written": size, "status_206": partial}


def download_receipts(lines, site, data):
    """Merge only bounded, correlated, numeric access data. No raw header export."""
    rows = {r["id"]: r for r in data.get("downloads", {}).get("recent", [])}
    readers = {}
    for rec in rows.values():
        if rec.get("opened_by"):
            readers.setdefault(rec["opened_by"], []).append(rec)
    logger = "http.log.access." + ("meta_download_bridge" if site == "bridge" else "preview_" + site)
    for line in lines.splitlines():
        try:
            v = json.loads(line)
        except ValueError:
            continue
        if not isinstance(v, dict) or v.get("logger") != logger or not isinstance(v.get("download_id"), str):
            continue
        duration = v.get("duration")
        ms = round(duration * 1000, 2) if type(duration) in (int, float) and 0 <= duration <= 86400 else None
        if site == "bridge" and v.get("method") == "GET" and ms is not None:
            for linked in readers.get(v["download_id"], []):
                linked["bridge_ms"] = ms
        r = rows.get(v["download_id"])
        if r is None or not all(type(v.get(k)) is int and v[k] >= 0 for k in ("status", "size")):
            continue
        if site == "bridge":
            if v.get("method") == "GET":
                r.update(bridge_status=v["status"], bridge_bytes=v["size"])
            continue
        if ms is not None:
            r["edge_ms"] = ms
        r.update(site=site, edge_status=v["status"], edge_bytes=v["size"])
        if v["status"] != r["status"] or v["size"] != r["written"]:
            r["edge_result"] = "edge_mismatch"
        elif (r["result"] == "probe_range_satisfied" and v["status"] == 206
              and v["size"] == 2 and r["expected"] == 2):
            r["edge_result"] = "probe_sent"
        else:
            r["edge_result"] = "matched"


def playback_stats(root, cfg):
    data = json.loads(compose(root, cfg, "exec", "-T", "resources", "/meta-resources", "playback-stats"))
    if not data.get("enabled"):
        return json.dumps(data)
    data["edge_current_file"] = {}
    for site in ("main", "compat"):
        try:
            lines = compose(root, cfg, "exec", "-T", "edge", "cat", "/tmp/preview_" + site + ".jsonl", quiet=True)
            data["edge_current_file"][site] = preview_receipts(lines, site)
            download_receipts(lines, site, data)
        except (ValueError, subprocess.TimeoutExpired):
            data["edge_current_file"][site] = None
    if cfg.get("host_bridge"):
        try:
            lines = compose(root, cfg, "exec", "-T", "edge", "cat", "/tmp/meta_download_bridge.jsonl", quiet=True)
            download_receipts(lines, "bridge", data)
        except (ValueError, subprocess.TimeoutExpired):
            pass
    return json.dumps(data, separators=(",", ":"))


def slow_downloads(recent):
    labels = {"origin_wait": "等待上游数据", "downstream_wait": "向下游写出阻塞",
              "mixed": "读写均有阻塞", "unknown": "证据不足", "short_read": "已完成短读取",
              "downstream_cancel": "下游取消", "downstream_write": "下游写入异常",
              "upstream_short": "上游未读完", "upstream_timeout": "上游超时",
              "edge_mismatch": "入口交付异常", "edge_wait": "入口到客户耗时偏高"}
    result = []
    for r in recent:
        elapsed = r.get("elapsed_ms", 0)
        edge = r.get("edge_ms", 0)
        outcome = r.get("diagnosis", "unknown")
        if r.get("edge_result") == "edge_mismatch":
            outcome = "edge_mismatch"
        elif max(elapsed, edge) < 1000:
            continue
        elif edge - elapsed >= 1000 and outcome in ("normal", "unknown"):
            outcome = "edge_wait"
        result.append(
            f"下载 {r.get('id','-')} · 原片 {r.get('origin_id','-')} · {labels.get(outcome, outcome)}"
            f" · 路径 {r.get('source_path','-')} · 入口 {r.get('edge_ms','-')} ms · 服务 {elapsed} ms"
            f" · 本次等数据 {r.get('wait_data_ms',0)} / 写出 {r.get('client_write_ms',0)} ms"
            f" · 共享读取 {r.get('origin_read_ms',0)} / 最长读取 {r.get('origin_max_gap_ms',0)} / 主动暂停 {r.get('origin_pause_ms',0)} ms"
            f" · 缓冲 {r.get('buffer_at_start',0)} → {r.get('buffer_at_end',0)} B")
        if len(result) == 8:
            break
    return "\n".join(result) or "最近样本无慢下载或入口异常"


def playback_diagnosis(data):
    """Read the running service only. Never initiate playback or expose credentials."""
    preview = data.get("preview", {})
    probes = (
        f"自动核对任务渠道 {'开' if data.get('task_lookup') else '关'} · 补全 {data.get('lookup_bound', 0)} · "
        f"查询错误 {data.get('lookup_errors', 0)} · 凭据缺失 {data.get('lookup_no_auth', 0)} · "
        f"归属冲突 {data.get('lookup_mismatch', 0)}\n"
        f"两字节请求 {data.get('probe_requests', 0)} · 新读取 {data.get('probe_new', 0)} · "
        f"复用 {data.get('probe_reused', 0)} · 忙时独立读取 {data.get('probe_brief', 0)} · "
        f"渠道未确认 {data.get('probe_unknown_channel', 0)} · 普通路径 {data.get('probe_stock_fallbacks', 0)} · "
        f"并发已满 {data.get('probe_capacity', 0)} · 取消 {data.get('probe_client_stops', 0)}"
    )
    if not data.get("enabled"):
        return "播放缓冲未启用，请检查资源服务版本。"
    counts = data.get("downloads", {}).get("counts", {})
    recent = data.get("downloads", {}).get("recent", [])
    probes += (
        f"\n封存渠道前缀复用 {data.get('archived_prefix_hits', 0)} · 版本变化 {data.get('archived_prefix_invalid', 0)}"
        f"\n累计上游短读 {counts.get('upstream_short', 0)} · 超时 {counts.get('upstream_timeout', 0)} · "
        f"分段异常 {counts.get('invalid_range', 0)} · 长度不符 {counts.get('short_body', 0)} · "
        f"下游写入失败 {counts.get('downstream_write', 0)} · 下游取消 {counts.get('downstream_cancel', 0)}"
        f"\n最近 {len(recent)} 条记录中，入口确认两字节 {sum(x.get('edge_result')=='probe_sent' for x in recent)} · "
        f"入口字节或状态不同 {sum(x.get('edge_result')=='edge_mismatch' for x in recent)}"
    )
    probes += f"\n退役只读探测 {data.get('history_probes', 0)} · 近期慢请求与入口异常（最多 8 条）\n" + slow_downloads(recent)
    if not preview.get("available"):
        return probes + "\n播放副本未启用。"

    config = preview.get("config", {})
    tuning = config.get("tuning", {})
    lines = [
        "站点播放诊断 · 服务端统计", probes,
        f"编码 {tuning.get('profile') or '自动'} · 首次刷新 {tuning.get('burst_kib') or '自动'} · "
        f"原片校验复用 {tuning.get('check_seconds', 0)} 秒 · 版本链接 {'开' if tuning.get('ready_links') else '关'}",
        f"跳转发送 {tuning.get('flow') or '自动'} · 分批 {preview.get('paced_tails', 0)} · "
        f"分批中止 {preview.get('paced_stops', 0)} · 余下未写出 {preview.get('unsent_bytes', 0)} 字节",
        f"索引成功 {preview.get('indexed', 0)} · 降级 {preview.get('index_fallbacks', 0)} · "
        f"分段 {preview.get('indexed_ranges', 0)} · 首批刷新 {preview.get('first_flushes', 0)}",
        f"核验复用 {preview.get('head_reused', 0)} · 版本直读 {preview.get('direct_reads', 0)} · "
        f"跳转 {preview.get('redirects', 0)}",
    ]
    for field, title in (("auth", "身份"), ("preview_task", "任务"), ("preview_head", "原片 HEAD"),
                         ("preview_check", "副本检查"), ("first_flush", "首批写出")):
        info = data.get("timing_ms", {}).get(field)
        lines.append(title + (f" P50 {info['p50']} ms · P95 {info['p95']} ms" if info else " 暂无样本"))
    for site in ("main", "compat"):
        row = data.get("edge_current_file", {}).get(site)
        lines.append(site + (f" 当前统计文件写出 {row['bytes_written']} 字节" if row else " 暂无入口样本"))
    for item in preview.get("receipts", [])[:10]:
        lines.append(f"{item['id']} {item['kind']} HTTP {item['status']} · {item['bytes']} 字节 · "
                     f"核验 {item['origin_us']/1000:.1f} / 首写 {item['first_us']/1000:.1f} / "
                     f"完成 {item['elapsed_us']/1000:.1f} ms" + (" · 已中止" if item["stopped"] else ""))
    lines.append("任务与原片检查并行。请在主站 /meta-admin/users 测当前浏览器的入站线路。")
    return "\n".join(lines)


def build(name):
    print("构建并测试资源镜像", name, flush=True)
    docker("build", "-q", "-t", name, REPO / "resources", timeout=1500)


def service_config(spec):
    service = spec["services"]["resources"]
    return fingerprint([service, {n: spec["networks"][n] for n in service["networks"]}])


def resource_record(root, cid, spec, digest):
    """Compare both the desired Compose service and its actual Docker runtime.

    Keep the tag target separate from the container image. A rebuild can move
    a tag, and multi-platform indexes and platform images can have distinct IDs.
    """
    item = json.loads(docker("inspect", "--type", "container", cid))[0]
    live = item["Config"]
    image = spec["services"]["resources"]["image"]
    require(live["Image"] == image, "Resources 镜像名称不符")
    host = item["HostConfig"]
    settings = {k: host.get(k) for k in (
        "CapAdd", "CapDrop", "Privileged", "ReadonlyRootfs", "SecurityOpt", "Memory",
        "MemorySwap", "NanoCpus", "PidsLimit", "RestartPolicy", "PortBindings", "NetworkMode",
    )}
    networks = {k: (v.get("NetworkID"), v.get("Aliases")) for k, v in
                item["NetworkSettings"]["Networks"].items()}
    volumes = {}
    for mount in item["Mounts"]:
        path = Path(mount["Source"])
        require(mount["Type"] == "bind" and path.is_dir() and not path.is_symlink(),
                "Resources 挂载来源异常")
        stat = path.stat()
        volumes[mount["Destination"]] = (str(path.resolve()), mount["RW"], stat.st_dev, stat.st_ino)
    require(volumes["/data"][:2] == (str(root / "data"), True)
            and volumes["/previews"][:2] == (str(root / "previews"), True),
            "Resources 数据卷不匹配")
    return dict(build=digest, service=service_config(spec), image=item["Image"],
                tag=docker("image", "inspect", "-f", "{{.Id}}", image),
                runtime=fingerprint([live, settings, networks, volumes]))


def reusable(root, cfg, cid, spec, digest):
    last = cfg.get("resource_record")
    if not last or last.get("build") != digest or last.get("service") != service_config(spec):
        return False
    require(service_config(read_json(root / "compose.json")) == last["service"],
            "Resources 部署配置被手动修改，已保留现场")
    if resource_record(root, cid, spec, digest) != last:
        raise ValueError("Resources 镜像、挂载或运行设置漂移，请先检查手动修改")
    health = docker("inspect", "-f", "{{.State.Health.Status}}", cid)
    require(health in ("healthy", "starting"), "Resources 未通过 Docker 健康检查")
    docker("exec", cid, "/meta-resources", "health", timeout=8)
    return True


def online_backup(root, cfg, cid, action):
    def copy(target):
        # Connect directly to stdout, never via a TTY, log or in-memory buffer.
        with target.open("xb") as fp:
            result = subprocess.run(["docker", "exec", cid, "/meta-resources", "snapshot"],
                                    stdin=subprocess.DEVNULL, stdout=fp, timeout=240)
            require(result.returncode == 0, "Resources 在线备份失败，已停止升级")
    return snapshot(root, cfg, action, online=copy)


def start(root, cfg):
    compose(root, cfg, "up", "-d", "--no-build", "--no-deps", "resources")
    wait_resource(root, cfg)


def stop(root, cfg):
    if "resources" in owned(cfg):
        compose(root, cfg, "stop", "-t", "35", "resources")
        require(
            docker("inspect", "-f", "{{.State.Running}}", owned(cfg)["resources"]) == "false",
            "资源容器未停止",
        )


def run_edge(root, cfg):
    apply_gateway(root, cfg)
    check(root, cfg)
    for attempt in range(12):
        try:
            probe(cfg, root)
            return
        except (OSError, ValueError, http.client.HTTPException) as exc:
            if attempt == 11:
                raise ValueError("双域名实测未通过，请核对端口、证书及路由") from exc
            time.sleep(2)


def probe_body(response):
    limit = 1 << 20
    size = response.length
    require(size is None or size <= limit, "入口检查响应过大")
    payload = response.read(limit + 1)
    require(len(payload) <= limit and (size is None or len(payload) == size),
            "入口检查响应过大或不完整")
    return payload


def probe(cfg, root):
    ssl_ctx = None
    if cfg["mode"] == "local":
        ssl_ctx = ssl.create_default_context(
            cafile=str(root / "tls/caddy/pki/authorities/local/root.crt")
        )
    elif cfg["mode"] == "direct":
        ssl_ctx = ssl.create_default_context()
    port = 443 if cfg["mode"] == "direct" else cfg["port"]
    for domain, path, code in [
        (cfg["main"], "/api/status", 200),
        (cfg["main"], "/meta-admin/users", 200),
        (cfg["compat"], "/v1/files", 401),
        (cfg["compat"], "/api/status", 404),
    ]:
        if ssl_ctx:
            conn = http.client.HTTPSConnection(domain, port, context=ssl_ctx, timeout=7)
            import socket

            conn._create_connection = lambda addr, timeout, source: socket.create_connection(
                ("127.0.0.1", port), timeout
            )
        else:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=7)
        with closing(conn):
            conn.request("GET", path, headers={"Host": domain, "X-Real-IP": "127.0.0.1"})
            with conn.getresponse() as r:
                payload = probe_body(r)
                require(r.status == code, f"{domain}{path} 预期 {code}，实际 {r.status}")
                if path == "/api/status" and code == 200:
                    require(json.loads(payload)["success"], "原版接口异常")
    print("本机双域入口、管理页、鉴权及兼容站后台阻断通过")


def instructions(root, cfg):
    print("站点目录", root)
    if cfg["mode"] == "proxy":
        print("请将主站和专用域名同时接入，按现有反代位置选一组配置。")
        print("宿主机或 host 网络使用 127.0.0.1:" + str(cfg["port"]))
        print(root / "runtime/front.caddy", "或", root / "runtime/front.nginx")
        print("已接入受信 Docker 网络", cfg["network"], "的桥接容器使用", entry_alias(cfg) + ":8080")
        print(root / "runtime/front.docker.caddy", "或", root / "runtime/front.docker.nginx")
        print("请先检查外层配置再重载，向导不会替你更改现有网站。")
    elif cfg["mode"] == "local":
        print("本机测试端口", cfg["port"], "内部 CA 仅供测试")
    print("主站", cfg["main"], "兼容域名", cfg["compat"])
    mode = cfg.get("probe_origin", "off")
    print("探测出口", mode, "自适应播放", cfg.get("adaptive", "on"))
    if cfg.get("task_lookup") == "on" and mode != "off" and cfg.get("playback", "on") == "on":
        print("任务查询已配置。请在主站 /meta-admin/users#channels 验证只读令牌及有效期，用 playback-diagnose 核对实际查询。")
    if mode == "manual":
        print("每次重启后请在主站资源管理页同步渠道与历史，代理仅在内存保留。")
    elif mode in ("inherit", "inherit-ipv6"):
        print("执行 sudo ./meta playback-stats 核对 route_ready 和 proxy_channels。授权失效请重新执行 proxy-token。")
    elif mode == "off":
        print("独立探测已关闭。可从站长页面配置凭据，再用菜单 4 选择出口。继承代理另需菜单 11 的专用授权。")
    print("站长页面 /meta-admin/users#channels 。请分别保管 vault 和 vault-master，普通备份不含凭据。另备份原版 New API。")


def archive_path(args):
    p = args.archive or ask("请输入备份 .tar 的绝对路径")
    return Path(p).absolute()


def running_resources(services):
    return (
        "resources" in services
        and docker("inspect", "-f", "{{.State.Running}}", services["resources"]) == "true"
    )


def backup(root, cfg, reason, resume=True):
    running = running_resources(owned(cfg))
    if running:
        stop(root, cfg)
    try:
        return snapshot(root, cfg, reason)
    finally:
        if running and resume:
            start(root, cfg)


def apply(root, cfg, args, restore=None):
    # Validate external mounts before stopping a working service.
    proposed = dict(cfg)
    for field in ("adaptive", "probe_origin", "playback", "task_lookup"):
        if getattr(args, field, None):
            proposed[field] = getattr(args, field)
    check_cfg(proposed)
    if args.task_lookup == "on":
        require(proposed.get("probe_origin", "off") != "off" and proposed.get("playback", "on") == "on",
                "请先启用播放和探测出口，可同时指定 --playback on --probe-origin ipv6 等选项")
    probe_mount(proposed, dict(volumes=[], environment={}, networks=[]), {}, web=True)
    version, digest = verify_release()
    body = candidate(root, proposed, REPO)
    cid, _ = network(cfg["container"], cfg["network"])
    verify_host_bridge(cfg)
    previous = owned(cfg)
    was_running = running_resources(previous)
    if "edge" not in previous:
        preflight(cfg)
    manual = args.manual or restore is not None
    auth = None if manual else credentials(args)
    data = root / "data"
    initial = not data.exists()
    if initial:
        require(
            not cfg.get("initialized") or restore is not None,
            "已有站点缺少资源目录，请改用 restore 恢复备份",
        )
    else:
        require(
            data.is_dir() and not any(p.is_symlink() for p in data.iterdir()),
            "原数据目录异常，拒绝初始化",
        )
        if not cfg.get("initialized") and not list(data.iterdir()) and not previous:
            data.rmdir()
            initial = True
        require(initial or restore or (data / DB).is_file(), "原数据文件缺失，请改用 restore")

    def persist():
        dump(root / "site.json", cfg)

    with closing(Client(cid, cfg["upstream_port"], cfg["main"])) as client:
        status = client.api("GET", "status")
        require(
            status["version"].lstrip("v") == "1.0.0-rc.53",
            "完整版仅验收原版 v1.0.0-rc.53，请在测试站核实其他版本",
        )
        require(client.api("GET", "setup")["status"], "请先完成原版 New API 安装引导")
        source = SOURCE.read_text()
        previous_plugin = None
        if not manual:
            credential = client.login(auth)
            client.prepare(cfg, auth)
            previous_plugin = client.plugin()
            source, version = selected_upload(source, version, previous_plugin)
            if previous_plugin:
                print("沿用已启用的插件模式，目标版本", version)
        image = "local/newapi-meta-" + cfg["site"] + ":" + RESOURCE_VERSION + "-" + digest[:16]
        spec = compose_spec(root, proposed, image)
        reuse = (args.action == "upgrade" and restore is None and not initial
                 and was_running and cfg.get("active") and cfg.get("initialized")
                 and reusable(root, cfg, previous["resources"], spec, digest))
        if not reuse:
            build(image)
        guard_gateway(root, proposed)
        with tempfile.TemporaryDirectory(dir=root) as work:
            rollback = Path(work)
            for name in ("compose.json", "runtime", "edge-config", "site.json"):
                src = root / name
                if src.is_dir():
                    shutil.copytree(src, rollback / name)
                elif src.is_file():
                    shutil.copyfile(src, rollback / name)
            # A failed rollback must never discard the only pre-restore copy.
            original = root / ("data.previous-" + secrets.token_hex(6))
            preserve_original = False
            stopped = False
            applying = False
            provisioning = False
            try:
                if reuse:
                    print("配置及镜像一致，复用现有 Resources，执行在线备份", flush=True)
                    online_backup(root, cfg, previous["resources"], args.action)
                    require(owned(cfg) == previous and
                            reusable(root, cfg, previous["resources"], spec, digest),
                            "备份期间运行状态发生变化，未切换")
                elif not initial:
                    stop(root, cfg)
                    stopped = True
                    try:
                        snapshot(root, cfg, args.action)
                    except (ValueError, sqlite3.DatabaseError):
                        if not restore:
                            if cfg.get("initialized") or (data / KEY).exists():
                                raise
                        else:
                            print("原资源数据损坏或缺失。另行保留原目录", original)
                            preserve_original = True
                applying = True
                # Record the old playback policy in the pre-upgrade backup.
                if args.playback:
                    cfg["playback"] = args.playback
                if args.adaptive:
                    cfg["adaptive"] = args.adaptive
                if args.task_lookup:
                    cfg["task_lookup"] = args.task_lookup
                if args.probe_origin:
                    cfg["probe_origin"] = args.probe_origin
                if not (root / "site.json").exists():
                    persist()
                if restore:
                    if not initial:
                        os.replace(data, original)
                    data.mkdir()
                    for f in (DB, KEY):
                        shutil.copyfile(restore / f, data / f)
                elif initial:
                    data.mkdir()
                for folder in ("tls", "config"):
                    (root / folder).mkdir(exist_ok=True)
                artifacts(root, cfg, REPO, spec, body, reuse=reuse)
                if not manual:
                    write(root / "runtime/plugin.js", source.encode())
                if not reuse:
                    volume(data, initial and not restore)
                    if initial and not restore:
                        compose(root, cfg, "run", "--rm", "--no-deps", "-T", "resources", "init")
                    start(root, cfg)
                cfg.update(version=version, initialized=True)
                persist()
                # Test the mounted file, live route revision and both hosts while
                # the previous Compose and config snapshots can still be restored.
                run_edge(root, cfg)
                if not manual:
                    live = client.plugin()
                    require((live or {}).get("source_hash") == (previous_plugin or {}).get("source_hash"),
                            "升级期间已切换插件，请核实后台状态后重试")
                    provisioning = True
                    client.provision(cfg, auth, source, version, persist)
                    report = compose(
                        root,
                        cfg,
                        "exec",
                        "-T",
                        "resources",
                        "/meta-resources",
                        "sync",
                        data=credential.encode(),
                        timeout=300,
                    )
                    print(report)
                active = owned(cfg)["resources"]
                record = resource_record(root, active, spec, digest)
                if reuse:
                    require(previous["resources"] == active and record == cfg["resource_record"],
                            "Resources 运行状态在升级中改变")
                cfg.update(active=True, resource_record=record)
                persist()
                if (rollback / "compose.json").exists() and (rollback / "runtime/Caddyfile").is_file():
                    (root / "runtime/Caddyfile").unlink(missing_ok=True)
            except BaseException:
                print("安装或升级未完成，请核对原版后台插件、渠道和计费状态。", file=sys.stderr)
                if (rollback / "compose.json").exists() and (stopped or applying):
                    print("部署未完成，正在恢复原服务配置", flush=True)
                    if not reuse:
                        stop(root, cfg)
                    if original.exists():
                        if data.exists():
                            os.replace(data, root / ("data.rejected-" + secrets.token_hex(6)))
                        os.replace(original, data)
                    for name in ("compose.json", "site.json"):
                        if (rollback / name).exists():
                            write(root / name, (rollback / name).read_bytes())
                    cfg = read_json(root / "site.json")
                    old_edge = rollback / "edge-config/Caddyfile"
                    live_edge = root / "edge-config/Caddyfile"
                    if old_edge.exists():
                        # Keep the directory inode that the running gateway uses.
                        write(live_edge, old_edge.read_bytes())
                    elif live_edge.parent.is_dir():
                        live_edge.unlink(missing_ok=True)
                        live_edge.parent.rmdir()
                    if (rollback / "runtime").is_dir():
                        for p in (rollback / "runtime").iterdir():
                            if p.is_file():
                                write(root / "runtime" / p.name, p.read_bytes())
                    if was_running:
                        if not reuse:
                            start(root, cfg)
                        run_edge(root, cfg)
                    elif not previous and owned(cfg):
                        compose(root, cfg, "down", "--timeout", "35")
                    if provisioning and previous_plugin:
                        client.restore_plugin(previous_plugin, hashlib.sha256(source.encode()).hexdigest())
                    print("已恢复升级前的配置并完成回退检查", flush=True)
                elif original.exists():
                    print("未能自动切回，请保留原始数据目录", original)
                raise
            if original.exists() and not preserve_original:
                shutil.rmtree(original)
    if manual:
        print("未写入 New API 后台。请核对插件、渠道、域名及价格，在站长页面同步渠道与历史。")
    instructions(root, cfg)


def uninstall(root, cfg, args):
    require(cfg.get("initialized"), "安装未结束，请先核实本目录状态")
    confirm(
        args,
        "仅卸载本项目的资源容器和入口。两域将停止通过此入口服务，请先安排原站接回。保留数据、备份及原版 New API。",
    )
    was_running = running_resources(owned(cfg))
    try:
        backup(root, cfg, "uninstall", resume=False)
        if args.disable:
            cid, _ = network(cfg["container"], cfg["network"])
            with closing(Client(cid, cfg["upstream_port"], cfg["main"])) as client:
                client.login(credentials(args))
                client.retire(cfg, lambda: dump(root / "site.json", cfg))
        compose(root, cfg, "down", "--timeout", "35")
    except BaseException:
        if was_running:
            start(root, cfg)
            run_edge(root, cfg)
        raise
    require(not owned(cfg), "仍有未退出的配套服务")
    cfg["active"] = False
    dump(root / "site.json", cfg)
    print("配套容器已卸载。数据、证书和站点配置保留在", root)


def main():
    os.umask(0o077)
    try:
        args = parser().parse_args()
        if not args.action:
            print("1 检测  2 安装  3 检查  4 升级  5 备份  6 验证备份  7 恢复  8 卸载  9 播放统计  10 渠道探测授权  11 自动代理授权  12 任务查询授权  13 播放诊断  14 用量核对（需输入 CSV）")
            num = int(ask("选择操作"))
            require(1 <= num <= len(ACTIONS), "无效选项")
            args.action = ACTIONS[num - 1]
            if args.action == "upgrade":
                print("1 自动继承 SOCKS5H  2 自动继承且空代理时走 IPv6  3 仅手动同步  4 固定 IPv6  5 直连  6 关闭")
                choice = ask("探测出口，回车保留原设置", "0")
                require(choice in tuple("0123456"), "无效选项")
                if choice != "0":
                    args.probe_origin = ("inherit", "inherit-ipv6", "manual", "ipv6", "direct", "off")[int(choice)-1]
                    args.playback = "on" if choice != "6" else args.playback
                lookup = ask("自动识别任务渠道 1 开启（须先完成菜单 12） 2 关闭，回车保留", "0")
                require(lookup in ("0", "1", "2"), "无效选项")
                if lookup != "0":
                    args.task_lookup = "on" if lookup == "1" else "off"
                adaptive = ask("自适应播放 1 开启 2 关闭，回车保留原设置", "0")
                require(adaptive in ("0", "1", "2"), "无效选项")
                if adaptive != "0":
                    args.adaptive = "on" if adaptive == "1" else "off"
                args.manual = ask("仅升级配套服务并保留原版后台？yes / no", "yes").lower() == "yes"
        action = args.action
        require(not args.evidence or action == "billing-review", "--evidence 仅用于用量核对")
        if action == "billing-review":
            require(not args.credentials_stdin and not args.archive and not args.latest, "只接受脱敏 CSV")
            if sys.stdin.isatty():
                print("请粘贴查询结果及 CSV 表头，另起一行按 Ctrl+D 结束。勿输入密钥。")
            import review
            review.run(args.evidence)
            return
        require(
            sys.version_info >= (3, 9) and sqlite3.sqlite_version_info >= (3, 31, 0),
            "请使用 Python 3.9 和 SQLite 3.31 或更高版本",
        )
        require(
            args.channel is None or action in ("install", "upgrade", "probe-key") or args.recover,
            "本命令不接受 --channel",
        )
        require(not args.archive or action in ("verify", "restore"), "仅恢复和验证命令需要备份路径")
        require(not args.disable or action == "uninstall", "--disable 仅用于卸载")
        require(not args.recover or action == "restore", "--recover 仅用于恢复至空目录")
        require(args.channel is None or args.channel > 0, "渠道编号应为正整数")
        require(not args.manual or action in ("install", "upgrade"), "手动模式仅用于安装和升级")
        require(not args.manual or not args.credentials_stdin, "手动模式不接受凭据")
        require(not args.playback or action in ("install", "upgrade"), "播放开关仅用于安装或升级")
        require(not args.adaptive or action == "upgrade", "请用 upgrade 调整播放提速")
        require(not args.task_lookup or action == "upgrade", "请在配置 task-token 后用 upgrade 启用任务查询")
        require(not args.probe_origin or action == "upgrade", "请在配置 probe-key 后用 upgrade 选择出口")
        if args.latest:
            require(action == "upgrade", "--latest 仅用于升级")
            confirm(args, "从 " + UPSTREAM + " 下载并执行 main 最新版")
            with tempfile.TemporaryDirectory() as temp:
                run("git", "clone", "-q", "--depth=1", "--branch", "main", UPSTREAM, temp)
                print("安装包提交", run("git", "-C", temp, "rev-parse", "HEAD"), flush=True)
                cmd = ["sh", str(Path(temp) / "meta"), "upgrade", "--home", args.home, "--yes"]
                if args.channel:
                    cmd.extend(["--channel", str(args.channel)])
                if args.playback:
                    cmd.extend(["--playback", args.playback])
                if args.adaptive:
                    cmd.extend(["--adaptive", args.adaptive])
                if args.task_lookup:
                    cmd.extend(["--task-lookup", args.task_lookup])
                if args.probe_origin:
                    cmd.extend(["--probe-origin", args.probe_origin])
                for flag in ("--manual", "--credentials-stdin"):
                    if flag in sys.argv:
                        cmd.append(flag)
                raise SystemExit(subprocess.call(cmd))
        if action == "detect":
            scan()
            return
        if action == "verify":
            with tempfile.TemporaryDirectory() as tmp:
                _, m = unpack(archive_path(args), Path(tmp))
                print("备份通过校验", m["counts"])
            return
        root = Path(args.home)
        with locked(root):
            cfg = read_json(root / "site.json") if (root / "site.json").exists() else None
            if cfg:
                check_cfg(cfg)
                owned(cfg)
                require(not args.recover, "已有站点请直接 restore")
                if action == "task-token":
                    require(cfg.get("initialized"), "请先完成安装")
                    task_token(cfg)
                    return
                if action == "proxy-token":
                    require(cfg.get("initialized"), "请先完成安装")
                    proxy_token(cfg)
                    return
                if action == "probe-key":
                    require(cfg.get("initialized"), "请先完成安装")
                    probe_key(cfg, args.channel)
                    return
                if args.channel and not cfg.get("channel") and action in ("install", "upgrade"):
                    cfg["channel"] = args.channel
                for key in (
                    "main",
                    "compat",
                    "container",
                    "network",
                    "mode",
                    "channel",
                    "port",
                    "upstream_port",
                    "host_bridge",
                ):
                    if getattr(args, key) is not None:
                        require(getattr(args, key) == cfg.get(key), "已有站点参数不一致 " + key)
            else:
                require(
                    action == "install" or args.recover, "没有站点，请先 install 或 restore --recover"
                )
            if action == "playback-diagnose":
                print(playback_diagnosis(json.loads(playback_stats(root, cfg))))
            elif action == "playback-stats":
                print(playback_stats(root, cfg))
            elif action == "check":
                check(root, cfg)
                probe(cfg, root)
                instructions(root, cfg)
            elif action == "backup":
                backup(root, cfg, "manual")
            elif action == "uninstall":
                uninstall(root, cfg, args)
            elif action == "restore":
                src = archive_path(args)
                with tempfile.TemporaryDirectory(dir=root) as folder:
                    old, m = unpack(src, Path(folder), cfg and cfg["site"])
                    if not cfg:
                        cfg = newcfg(args, old)
                    require((cfg["main"], cfg["compat"]) == (old["main"], old["compat"]), "域名不匹配")
                    print("备份记录", m["counts"])
                    confirm(
                        args,
                        "恢复会用备份时的文件、绑定、授权和隔离策略替换现有数据。必须确认原 New API 用户和令牌 ID 未重用。",
                    )
                    apply(root, cfg, args, Path(folder))
            else:
                if not cfg:
                    cfg = newcfg(args)
                if cfg.get("active") and action == "install":
                    require(not args.playback or args.playback == cfg.get("playback", "on"),
                            "请用 upgrade --manual --playback on 或 off 切换播放缓冲")
                    print("本目录已经安装，执行健康检查。使用 upgrade 更新。")
                    check(root, cfg)
                    probe(cfg, root)
                    return
                print("目标", cfg["container"], cfg["main"], cfg["compat"], cfg["mode"])
                if args.manual and cfg.get("initialized"):
                    print("手动模式保留原版后台。请确保插件和资源服务版本一致。")
                if args.manual:
                    message = "仅部署配套服务。"
                elif cfg.get("channel"):
                    message = (
                        f"复用原版渠道 {cfg['channel']}，沿用已有密钥、模型和价格。"
                        "将核对并激活插件，补齐空白域名，同步渠道与历史。"
                    )
                else:
                    message = (
                        "将通过原版站长接口安装插件并同步。首次创建渠道会开放 default 组的视频，"
                        "缺失的价格按每秒 0.08 美元补齐，目录测试零价。"
                    )
                confirm(args, message)
                apply(root, cfg, args)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        OSError,
        EOFError,
        subprocess.SubprocessError,
        sqlite3.Error,
        tarfile.TarError,
    ) as e:
        print(
            "操作未完成。",
            str(e) if isinstance(e, (ValueError, OSError)) else type(e).__name__,
            file=sys.stderr,
        )
        raise SystemExit(1)
