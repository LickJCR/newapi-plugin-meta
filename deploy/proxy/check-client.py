#!/usr/bin/python3 -I
"""Verify a dedicated SOCKS5H entry with no Meta token or billable request."""
import getpass
import http.client
import ipaddress
import socket
import ssl
import struct
import sys
from urllib.parse import urlsplit

HOST = "api.meta.ai"


def demand(ok, message):
    if not ok:
        raise ValueError(message)


def readn(conn, length):
    data = b""
    while len(data) < length:
        part = conn.recv(length - len(data))
        if not part:
            raise EOFError
        data += part
    return data


def field(s):
    b = s.encode("ascii")
    demand(0 < len(b) <= 255, "invalid field")
    return bytes([len(b)]) + b


def dial(u, name, port, negative=False, bad=False, anonymous=False):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as c:
        c.settimeout(12)
        c.connect((u.hostname, u.port))
        if anonymous:
            c.sendall(b"\x05\x01\x00")
            demand(readn(c, 2) == b"\x05\xff", "anonymous method not rejected")
            return
        c.sendall(b"\x05\x01\x02")
        demand(readn(c, 2) == b"\x05\x02", "missing password authentication")
        c.sendall(b"\x01" + field(u.username) + field(u.password if not bad else "wrong"))
        result = readn(c, 2)
        if bad:
            demand(result[0] == 1 and result[1] != 0, "unexpected authentication response")
            return
        demand(result == b"\x01\x00", "authentication failed")
        if isinstance(name, ipaddress.IPv4Address):
            target = b"\x01" + name.packed
        elif isinstance(name, ipaddress.IPv6Address):
            target = b"\x04" + name.packed
        else:
            target = b"\x03" + field(name)
        c.sendall(b"\x05\x01\x00" + target + struct.pack("!H", port))
        version, code, _, kind = readn(c, 4)
        if negative:
            demand(version == 5 and code == 2, "expected SOCKS ACL rejection")
            return
        demand(version == 5 and code == 0 and kind == 4, "expected IPv6 SOCKS reply")
        ip = ipaddress.IPv6Address(readn(c, 16))
        readn(c, 2)
        demand(ip.is_global and not ip.ipv4_mapped and not ip.is_multicast,
               "expected global IPv6 source")
        ctx = ssl.create_default_context()
        with ctx.wrap_socket(c, server_hostname=HOST) as tls:
            tls.sendall(b"GET /v1/status HTTP/1.1\r\nHost: api.meta.ai\r\nConnection: close\r\n\r\n")
            response = http.client.HTTPResponse(tls)
            response.begin()
            demand(response.status == 200, "Meta HTTPS status check failed")
            response.read(4096)
            return str(ip)


def parse(line):
    u = urlsplit(line.strip())
    demand(u.scheme == "socks5h" and u.port and u.username and u.password
           and not (u.query or u.fragment or u.path), "expected socks5h URL")
    ipaddress.IPv4Address(u.hostname)
    return u


def check(line):
    u = parse(line)
    addr = dial(u, HOST, 443)
    dial(u, HOST, 443, anonymous=True)
    dial(u, HOST, 443, bad=True)
    dial(u, "example.org", 443, negative=True)
    dial(u, HOST, 80, negative=True)
    dial(u, "sub.api.meta.ai", 443, negative=True)
    dial(u, "192.0.2.9", 443, negative=True)
    dial(u, ipaddress.IPv4Address("192.0.2.9"), 443, negative=True)
    dial(u, ipaddress.IPv6Address("2001:db8::9"), 443, negative=True)
    print("PASS IPv4 entry, IPv6 SOCKS BND", addr,
          "Meta TLS 200, anonymous, bad password and 6 destinations denied")
    print("BND describes the first hop. In tunnel mode verify the exit independently.")


if __name__ == "__main__":
    try:
        check(getpass.getpass("Private SOCKS5H URL: ") if sys.stdin.isatty() else sys.stdin.readline())
    except Exception as e:
        sys.exit("Probe failed: " + type(e).__name__)
