"""Stock rc.53 administration over loopback in its network namespace. No SQL."""

import contextlib
import getpass
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil

from archive import require

MODEL = "muse-video-2.0"
KEY = "meta-muse-video"
CHECK = "muse-catalog-check"
EXPR = 'tier("720p", (u("seconds") + u("input_video_seconds")) * 0.08)'
PRICES = {
    MODEL: {
        "billing_setting.billing_mode": "tiered_expr",
        "billing_setting.billing_expr": EXPR,
        "billing_setting.plugin_billing_expr": {KEY: EXPR},
    },
    CHECK: {"ModelPrice": 0},
}


def split_release(value):
    match = re.fullmatch(r"(\d+\.\d+\.\d+)(?:-(images|video|provider)\.1)?", value)
    require(match, "无法确认现有插件版本，请先核对已激活版本")
    return tuple(map(int, match[1].split("."))), match[2] or "auto"


def selected_upload(source, release, previous):
    """Preserve the active registration, never execute an edited remote source."""
    if not previous:
        return source, release
    current = previous["meta"]["version"]
    old, mode = split_release(current)
    target, _ = split_release(release)
    require(old <= target, "线上插件更新，请使用匹配版本，禁止自动降级")
    if mode != "auto":
        marker = 'const RUN_MODE = "auto";'
        require(source.count(marker) == 1, "安装文件缺少唯一的运行模式设置")
        source = source.replace(marker, f'const RUN_MODE = "{mode}";', 1)
        release += "-" + mode + ".1"
    if current == release:
        require(previous["source_hash"] == hashlib.sha256(source.encode()).hexdigest(),
                "线上同版本摘要不同，已暂停")
    return source, release


def channel_settings(settings):
    # rc.53 normalizePluginConfig compares the raw plugin_config with Go's
    # compact, sorted encoding. Re-encoding the entire DTO drops explicit
    # false/zero/empty fields (omitempty), including unrelated UI options.
    return json.dumps(settings, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# No shell, environment variables, temporary credential files or Docker socket.
# The isolated process only accepts an HTTP method, a local path and JSON on stdin.
WIRE = """
import http.client,json,sys
for line in sys.stdin:
 try:
  m,path,h,body=json.loads(line)
  conn=http.client.HTTPConnection('127.0.0.1', int(sys.argv[1]),timeout=40)
  conn.request(m,'/api/'+path,None if body is None else json.dumps(body).encode(),h)
  r=conn.getresponse()
  try:
   payload=json.loads(r.read(16777216))
  except ValueError:
   payload={}
  delay=r.getheader("Retry-After") if r.status==429 else None
  print(json.dumps([r.status,payload,delay if delay and len(delay)<=64 else None]),flush=True)
  conn.close()
 except Exception:
  print('[0,{},null]',flush=True)
"""


class RateLimited(ValueError):
    """Only include a known route and a validated delay in CLI diagnostics."""


def retry_hint(value, now=None):
    fallback = "请等限流窗口结束后再试"
    if not isinstance(value, str) or len(value) > 64:
        return fallback
    value = value.strip()
    if re.fullmatch(r"[0-9]+", value):
        seconds = int(value)
    else:
        try:
            if not value.endswith(" GMT"):
                return fallback
            when = parsedate_to_datetime(value)
            seconds = ceil((when - (now or datetime.now(timezone.utc))).total_seconds())
        except (OverflowError, TypeError, ValueError):
            return fallback
    if seconds <= 0:
        return fallback
    return f"建议等待 {seconds} 秒后再试"


class Client:
    def __init__(self, container, port, main):
        self.headers = {
            "Host": main,
            "Origin": "https://" + main,
            "Content-Type": "application/json",
            "X-Forwarded-Proto": "https",
        }
        self.proc = subprocess.Popen(
            [
                "docker",
                "run",
                "--rm",
                "-i",
                "--read-only",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--user",
                "65532:65532",
                "--network",
                "container:" + container,
                "python:3.13-slim-trixie",
                "python3",
                "-I",
                "-B",
                "-u",
                "-c",
                WIRE,
                str(port),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.login_session = False

    def api(self, method, path, body=None):
        self.proc.stdin.write(json.dumps([method, path, self.headers, body]) + "\n")
        self.proc.stdin.flush()
        result = self.proc.stdout.readline()
        require(result, "临时检测容器无法运行，请检查 Docker 网络和 Python 镜像")
        status, value, delay = json.loads(result)
        if status == 429:
            raise RateLimited(
                f"原版接口 {method} /api/{path.split('?')[0]} 请求过于频繁，HTTP 429。"
                f"{retry_hint(delay)}。未自动重试。"
            )
        require(
            status == 200 and isinstance(value, dict) and value.get("success") is True,
            f"原版接口 {method} /api/{path.split('?')[0]} 未通过，HTTP {status}。请检查账号、权限、站点来源和宿主版本。",
        )
        return value.get("data")

    def login(self, auth):
        token = auth.get("access_token")
        if not token:
            u = self.api(
                "POST", "user/login", {"username": auth["username"], "password": auth["password"]}
            )
            require(u and u.get("access_token"), "需要多因素验证，请用手动模式或短期站长会话")
            token = u["access_token"]
            self.login_session = True
        self.headers["Authorization"] = "Bearer " + token
        profile = self.api("GET", "user/self")
        require(profile["role"] == 100 and profile["status"] == 1, "需要有效的 New API 站长账号")
        return token

    def plugin(self):
        return next((x for x in (self.api("GET", "plugin/task") or []) if x["meta"]["key"] == KEY), None)

    def channels(self):
        out = []
        for page in range(1, 101):
            rows = self.api("GET", f"channel/?type=61&p={page}&page_size=100")
            out.extend(rows["items"] or [])
            if len(out) >= rows["total"]:
                return [
                    x
                    for x in out
                    if x["type"] == 61
                    and json.loads(x.get("setting") or "{}").get("task_plugin_key") == KEY
                ]
        raise ValueError("渠道列表过长，请使用手动模式")

    def activate(self, source, version):
        current = self.plugin()
        digest = hashlib.sha256(source.encode()).hexdigest()
        base = "plugin/task/" + KEY
        if current:
            require(not current["in_flight_count"], "仍有在途任务，请等待完成")
            v = current["meta"]["version"]
            require(
                split_release(v)[0] <= split_release(version)[0],
                "线上插件更新，请使用匹配版本，禁止自动降级",
            )
            if v == version:
                require(current["source_hash"] == digest, "线上同版本摘要不同，已暂停")
        if not current or current["source_hash"] != digest:
            known = self.api("GET", base + "/versions") if current else []
            if isinstance(known, dict):
                known = known.get("versions", known.get("items", []))
            require(all(x.get("version") != version or x.get("source_hash") == digest for x in known),
                    "已保存的同版本源码不同，未覆盖")
            if not any(x.get("source_hash") == digest for x in known):
                self.api(
                    "POST", "plugin/task", {"source": source, "sourceSha256": digest, "remark": "Meta Resources " + version}
                )
            live = self.plugin()
            # First upload on a fresh site may itself be active. Never replace
            # a version selected in the console while the image was building.
            if current:
                require(live and not live["in_flight_count"] and live["source_hash"] == current["source_hash"],
                        "已有新任务或后台插件已变化，停止激活")
            else:
                require(live and live["source_hash"] == digest, "请核对首次激活状态")
            result = self.api("POST", base + "/activate", {"version": version}) or {}
            if current and current.get("meta", {}).get("version") != version:
                require(not any(i.get("reason") != "stale" for i in result.get("pricing_issues") or []),
                        "新版本报告任务定价异常，停止升级，请核对原有价格")
        current = self.plugin()
        if current and not current["enabled"]:
            self.api("POST", base + "/status", {"enabled": True})
            current = self.plugin()
        require(
            current
            and current["enabled"]
            and current["active"]
            and current["source_hash"] == digest
            and current["runtime_status"] == "registered"
            and not current.get("skipped_routes"),
            "插件未成功注册，请检查任务插件总开关及路由",
        )
        print("插件已注册", version)

    def restore_plugin(self, previous, attempted_hash):
        current = self.plugin()
        require(current and current["source_hash"] in (attempted_hash, previous["source_hash"]),
                "后台插件已被其他操作变更，请核实后手工回退")
        base = "plugin/task/" + KEY
        if current["source_hash"] != previous["source_hash"]:
            require(not current["in_flight_count"], "已有在途任务，请待完成后切回旧插件")
            self.api("POST", base + "/activate", {"version": previous["meta"]["version"]})
        if self.plugin()["enabled"] != previous["enabled"]:
            self.api("POST", base + "/status", {"enabled": previous["enabled"]})
        restored = self.plugin()
        require(restored["source_hash"] == previous["source_hash"]
                and restored["enabled"] == previous["enabled"], "旧插件回退核对失败")

    def prices(self):
        changes = []
        for model, price in PRICES.items():
            row = self.api("GET", "option/model_pricing?model=" + model)["entries"][0]
            require(row["model_name"] == model, "价格查询返回的模型不符")
            if not row["configured"]:
                changes.append(dict(model_name=model, expected_version=row["version"], pricing=price))
            elif model == CHECK:
                require(row["configured"].get("ModelPrice") == 0, "检测型号已有非零价，请人工核对")
        if changes:
            self.api("PATCH", "option/model_pricing", dict(changes=changes))

    def prepare(self, cfg, auth):
        # Reject invalid ownership, conflicting domains or missing credentials
        # before stopping a running site. Check again before the API write.
        plugin = self.plugin()
        require(not plugin or not plugin["in_flight_count"], "仍有在途任务，请等待完成")
        existing = self.channels()
        cid = cfg.get("channel")
        row = next((c for c in existing if c["id"] == cid), None)
        if cid:
            require(
                row and (row.get("base_url") or "").rstrip("/") == "https://api.meta.ai",
                "指定渠道不是本站 Meta 官方渠道",
            )
            current = json.loads(row.get("settings") or "{}").get("plugin_config") or {}
            require(
                all(
                    not current.get(k) or current[k] == cfg[n]
                    for k, n in [("primary_domain", "main"), ("compat_domain", "compat")]
                ),
                "渠道中已有其他域名，请先到原版后台核实",
            )
        else:
            require(
                not existing,
                "找到已绑定的渠道。请指定 --channel 编号，或选择 --manual 在后台设置，避免重复创建",
            )
            if "meta_key" not in auth and sys.stdin.isatty():
                auth["meta_key"] = getpass.getpass("Meta 官方 Key（不回显） ")
            key = auth.get("meta_key", "").strip()
            require(key and not any(c.isspace() for c in key), "创建新渠道需要原始 Meta Key")
        return row

    def provision(self, cfg, auth, source, version, persist):
        name = "Meta-" + cfg["site"][:10]
        cid = cfg.get("channel")
        row = self.prepare(cfg, auth)
        if "created_plugin" not in cfg:
            cfg["created_plugin"] = self.plugin() is None
            persist()
        task_mode = split_release(version)[1] in ("images", "video")
        if task_mode:
            require(row is not None, "任务模式需要已有渠道，避免自动写入转发专用配置")
            for channel in self.channels():
                if channel["status"] != 1:
                    continue
                allowed = {MODEL}
                if split_release(version)[1] == "images":
                    allowed.update(("muse-image-1.0", "muse-image-2.0"))
                require(set(channel["models"].split(",")) <= allowed
                        and (channel.get("test_model") or MODEL) in allowed,
                        "任务模式无法处理某个已启用渠道的模型或测试项，未修改渠道")
        self.activate(source, version)
        if task_mode:
            # Saving an rc.53 channel with a task-only schema drops plugin_config.
            print("保留手动任务模式及渠道原配置，跳过转发域名写入")
            return
        pair = dict(primary_domain=cfg["main"], compat_domain=cfg["compat"])
        if row is None:
            self.prices()
            payload = dict(
                type=61,
                name=name,
                key=auth["meta_key"].strip(),
                base_url="https://api.meta.ai",
                models=MODEL,
                group="default",
                status=1,
                auto_ban=0,
                test_model=CHECK,
                setting=json.dumps(dict(task_plugin_key=KEY, pass_through_body_enabled=True)),
                settings=channel_settings(dict(plugin_config=pair)),
            )
            self.api("POST", "channel/", dict(mode="single", channel=payload))
            rows = [x for x in self.channels() if x["name"] == name]
            require(len(rows) == 1, "请核对已创建的渠道后用 --channel 接管")
            cfg.update(channel=rows[0]["id"], created_channel=True)
            persist()
        else:
            # Activation can take time. Do not use a stale channel snapshot.
            row = self.prepare(cfg, auth)
            expected_status = row["status"]
            settings = json.loads(row.get("settings") or "{}")
            current = settings.setdefault("plugin_config", {})
            require(
                all(not current.get(k) or current[k] == v for k, v in pair.items()),
                "渠道中已有其他域名，请先到原版后台核实",
            )
            if not all(current.get(k) == v for k, v in pair.items()):
                current.update(pair)
                self.api("PUT", "channel/", dict(id=cid, settings=channel_settings(settings)))
            if cfg.get("retired") and cfg.get("created_channel") and row["name"] == name:
                self.api("POST", f"channel/{cid}/status", dict(status=1))
                expected_status = 1
                cfg.pop("retired", None)
                persist()
        r = next((x for x in self.channels() if x["id"] == cfg["channel"]), None)
        require(r, "无法回读原版渠道，请核对编号和插件绑定后再切换入口")
        saved = json.loads(r.get("settings") or "{}")
        current = saved.get("plugin_config", {})
        require(all(current.get(k) == v for k, v in pair.items()), "渠道域名回读不符")
        if row is not None:
            require(r["status"] == expected_status, "渠道启停状态变化，请核对后再切换入口")
            require(saved == settings, "原渠道的其他设置回读不符，请对照备份核查，不要切换入口")
            require(
                all(
                    r.get(k) == row.get(k)
                    for k in (
                        "name",
                        "models",
                        "group",
                        "setting",
                        "test_model",
                        "priority",
                        "weight",
                        "auto_ban",
                        "remark",
                        "model_mapping",
                        "param_override",
                        "header_override",
                    )
                ),
                "原渠道配置发生变化，请核对模型、分组和转发设置后再切换入口",
            )
        print("原版渠道", cfg["channel"], "域名已核对，状态", r["status"])

    def retire(self, cfg, persist):
        require(cfg.get("created_channel"), "不允许自动停用客户原有渠道")
        rows = self.channels()
        row = next((r for r in rows if r["id"] == cfg["channel"]), None)
        require(row and row["name"] == "Meta-" + cfg["site"][:10], "渠道已变更，请手动处理")
        plugin = self.plugin()
        require(plugin and not plugin["in_flight_count"], "请检查插件和在途任务")
        if cfg.get("retired") and row["status"] == 2:
            print("渠道已停用")
        else:
            require(row["status"] == 1, "该渠道已由站长或系统停用，不自动改变其状态")
            self.api("POST", "channel/" + str(row["id"]) + "/status", dict(status=2))
        require(
            any(c["id"] == row["id"] and c["status"] == 2 for c in self.channels()), "渠道停用未生效"
        )
        cfg["retired"] = True
        persist()
        if cfg.get("created_plugin") and len(rows) == 1 and plugin["channel_count"] == 1:
            self.api("POST", "plugin/task/" + KEY + "/status", {"enabled": False})
            require(not self.plugin()["enabled"], "请在原版后台核对停用状态")

    def close(self):
        if getattr(self, "_closed", False):
            return
        self._closed = True
        try:
            if self.login_session:
                self.login_session = False
                try:
                    self.api("POST", "user/auth/logout", {})
                except Exception as exc:
                    # A transport error can contain credentials. Never echo it.
                    hint = str(exc) if isinstance(exc, RateLimited) else "退出请求失败或未收到有效响应。"
                    print("警告，管理员会话未确认注销。"+hint+"请在原版后台核对会话。", file=sys.stderr)
                else:
                    print("已确认本次管理员会话注销。", file=sys.stderr)
        finally:
            self.headers.pop("Authorization", None)
            with contextlib.suppress(OSError, ValueError):
                self.proc.stdin.close()
            try:
                self.proc.wait(timeout=30)
            except (OSError, subprocess.SubprocessError):
                with contextlib.suppress(OSError, subprocess.SubprocessError):
                    self.proc.kill()
                    self.proc.wait(timeout=5)
                print("警告，临时检测进程未正常退出，请核对 Docker 状态。", file=sys.stderr)
            finally:
                with contextlib.suppress(OSError, ValueError):
                    self.proc.stdout.close()
