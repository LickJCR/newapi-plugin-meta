"""Print one standalone site block. This tool never edits a running Caddy."""

import argparse
import ipaddress
from pathlib import Path
import re
import sys


TEMPLATE = Path(__file__).resolve().parents[1] / "deploy/compatibility/caddy/Caddyfile.example"
SITE = "{$META_SITE:meta-api.example.com}"
TARGET = "{$NEW_API_UPSTREAM:127.0.0.1:3000}"


def dns_name(value, public=False):
    labels = value.split(".")
    return (
        len(value) <= 253
        and (not public or (len(labels) >= 2 and not labels[-1].isdigit()))
        and all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", x)
                for x in labels)
    )


def render(domain, upstream):
    if not dns_name(domain, public=True):
        raise ValueError("请输入完整的专用域名，如 meta-api.example.com，不带协议、端口或路径。")
    host, _, port = upstream.rpartition(":")
    if not (re.fullmatch(r"[0-9]{1,5}", port) and 1 <= int(port) <= 65535):
        raise ValueError("上游需要主机名和端口，如 newapi:3000。")
    try:
        if host.startswith("[") and host.endswith("]") and "%" not in host:
            ipaddress.IPv6Address(host[1:-1])
        else:
            ipaddress.IPv4Address(host)
    except ValueError:
        if not dns_name(host) or re.fullmatch(r"[0-9.]+", host):
            raise ValueError("请填内网 HTTP 服务地址，不带协议、路径、变量或凭据。") from None
    if host.lower() == domain.lower():
        raise ValueError("上游不能指回新的兼容域名。")
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(SITE) != 1 or template.count(TARGET) != 1:
        raise ValueError("模板与脚本不匹配，请使用同一版本。")
    return template.replace(SITE, domain).replace(TARGET, upstream)


def main():
    parser = argparse.ArgumentParser(description="为现有 Caddy 输出一个 Meta 站点块，不修改服务器。")
    parser.add_argument("domain", help="专用域名，如 meta-api.example.com")
    parser.add_argument("upstream", help="从 Caddy 可访问的 New API 内网 HTTP 地址，如 newapi:3000")
    args = parser.parse_args()
    try:
        sys.stdout.write(render(args.domain, args.upstream))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
