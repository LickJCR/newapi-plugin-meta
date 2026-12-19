"""Emit a single site-bound Meta plugin. Only public hostnames go in the file."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from render_caddy import dns_name


SOURCE = Path(__file__).resolve().parents[1] / "plugin.js"
MARKER = "const DOWNLOAD_SITES = null;"


def build(primary, compat):
    for name in (primary, compat):
        if not dns_name(name, public=True):
            raise ValueError("请填完整 HTTPS 域名，不含协议、凭据、端口或路径。")
    primary, compat = primary.lower(), compat.lower()
    if primary == compat:
        raise ValueError("通用站和兼容站必须使用两个不同的域名。")
    if "api.meta.ai" in (primary, compat):
        raise ValueError("请填自己的两个站点，不能使用上游 API 地址。")
    source = SOURCE.read_text(encoding="utf-8")
    version = re.findall(r'key: "meta-muse-video", version: "(\d+\.\d+\.\d+)"', source)
    if source.count(MARKER) != 1 or len(version) != 1:
        raise ValueError("请使用同一版本的原始 plugin.js 和配置脚本。")
    settings = json.dumps({"primary": primary, "compat": compat}, separators=(",", ":"))
    suffix = hashlib.sha256(settings.encode("ascii")).hexdigest()[:12]
    # Hosts keep uploaded versions immutable. A domain change needs a distinct version.
    tag = version[0] + "+site." + suffix
    result = source.replace(MARKER, "const DOWNLOAD_SITES = " + settings + ";")
    result = result.replace('version: "' + version[0] + '"', 'version: "' + tag + '"', 1)
    return tag, result.encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description="生成按入口返回下载链接的单文件插件，不联网，不修改原文件。")
    parser.add_argument("primary", help="通用站域名，如 gateway.example.com")
    parser.add_argument("compat", help="Caddy 兼容站域名，如 meta-api.example.com")
    parser.add_argument("-o", "--output", type=Path, default=Path("out/plugin.js"))
    args = parser.parse_args()
    try:
        tag, data = build(args.primary, args.compat)
        if args.output.suffix != ".js":
            raise ValueError("输出文件请用 .js 扩展名。")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("xb") as f:
            f.write(data)
    except FileExistsError:
        parser.error("目标已存在，请核对已有文件或用 -o 指定一个新文件名。")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print("Meta", tag)
    print("SHA-256", hashlib.sha256(data).hexdigest(), args.output)


if __name__ == "__main__":
    main()
