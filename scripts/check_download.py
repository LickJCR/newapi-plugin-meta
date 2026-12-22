#!/usr/bin/env python3
"""Read-only video delivery check. Supply two test-only grants on stdin. Never follows redirects."""
import argparse
import hashlib
import http.client
import json
import re
import socket
import ssl
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

LIMIT = 64 << 20
LOCK = threading.Lock()
TLS = ssl.create_default_context()
TLS.set_alpn_protocols(["http/1.1"])


class Fault(Exception):
    """Only fixed labels are exported."""


def check(ok, reason):
    if not ok:
        raise Fault(reason)


def interval(status, headers, span, length):
    expected = length if span is None else span[1] - span[0] + 1
    check(status == (200 if span is None else 206), "status")
    cr = headers.get_all("Content-Range", [])
    check(cr == ([] if span is None else [f"bytes {span[0]}-{span[1]}/{length}"]), "range")
    check(headers.get("Content-Encoding", "identity").lower() == "identity", "encoding")
    size = headers.get_all("Content-Length", [])
    transfer = headers.get_all("Transfer-Encoding", [])
    check(not transfer or (not size and len(transfer) == 1 and transfer[0].lower() == "chunked"), "framing")
    check(not size or size == [str(expected)], "declared_length")
    return expected


def consume(r, expected, row, digest):
    # Bounded read(n) can silently return fewer bytes. Count every chunk.
    count = 0
    try:
        while count <= expected:
            data = r.read1(min(65536, expected + 1 - count))
            if not data:
                break
            digest.update(data)
            count += len(data)
            row["received"] = count
    except http.client.IncompleteRead as e:
        row["received"] = count + len(e.partial)
        raise Fault("short_body") from None
    check(count == expected, "short_body" if count < expected else "oversize")


def emit(row):
    with LOCK:
        print(json.dumps(row, sort_keys=True, separators=(",", ":")), flush=True)


def fetch(host, dial, item, lane, run, kind, span=None, digest=None, verify=None, wrong=None, report=emit):
    """verify, if given, checks the live route before any test credential is sent."""
    size = item["bytes"]
    row = dict(site=host, lane=lane, run=run, sample=item["label"], kind=kind, unix_ms=int(time.time()*1000),
               received=0, result="internal")
    conn = sock = None
    start = tick = time.monotonic()
    stage = "dns"
    def mark():
        nonlocal tick
        now = time.monotonic()
        row[stage + "_ms"] = round(1000*(now-tick), 1)
        tick = now
    try:
        info = socket.getaddrinfo(dial, 443, type=socket.SOCK_STREAM)[0]
        mark()
        stage = "tcp"
        sock = socket.socket(*info[:3])
        sock.settimeout(30)
        sock.connect(info[4])
        mark()
        stage = "tls"
        conn = http.client.HTTPSConnection(host, timeout=30, context=TLS)
        conn.sock = TLS.wrap_socket(sock, server_hostname=host)
        mark()
        if verify:
            stage = "route"
            check(verify(conn), "route")
            row["route_checked"] = True
            mark()
        stage = "headers"
        headers = {"User-Agent":"Meta-Delivery-Check/2.3.13", "Accept-Encoding":"identity",
                   "Authorization":"Bearer " + (wrong or item["key"])}
        if span:
            lo, hi = span
            row.update(first=lo, last=hi)
            headers["Range"] = f"bytes={lo}-" + ("" if hi == size - 1 else str(hi))
        conn.request("GET", "/v1/videos/"+item["id"]+"/content", headers=headers)
        r = conn.getresponse()
        mark()
        row["status"] = r.status
        trace = r.getheader("X-Meta-Download-Id", "")
        if re.fullmatch("[0-9a-f]{32}", trace):
            row["trace"] = trace
        if wrong:
            check(r.status == 404 and not r.getheader("Content-Range"), "isolation")
            row["result"] = "ok"
            return True
        raw = r.getheader("Content-Length", "")
        if re.fullmatch("[0-9]{1,15}", raw):
            row["declared"] = int(raw)
        expected = interval(r.status, r.headers, span, size)
        row["expected"] = expected
        stage = "body"
        digest = digest if digest is not None else hashlib.sha256()
        consume(r, expected, row, digest)
        mark()
        if kind in {"serial", "parallel", "resume"}:
            row["sha256"] = digest.hexdigest()
            check(row["sha256"] == item["sha256"], "digest")
        elif kind == "probe":
            check(digest.hexdigest() == item["first2"], "prefix")
        row["result"] = "ok"
        return True
    except Fault as err:
        row["result"] = str(err)
    except (TimeoutError, OSError, http.client.HTTPException) as err:
        row["result"] = stage + ("_timeout" if isinstance(err, TimeoutError) else "_"+type(err).__name__)
    finally:
        if conn:
            conn.close()
        if sock:
            sock.close()
        row["total_ms"] = round(1000*(time.monotonic()-start), 1)
        report(row)
    return False


def validate(cfg):
    items = cfg["samples"]
    check(len(items) == 2 and items[0]["key"] != items[1]["key"] and items[0]["id"] != items[1]["id"], "samples")
    for label, item in zip("AB", items):
        item["label"] = label
        check(re.fullmatch("task_[A-Za-z0-9_-]{1,180}", item["id"]), "task")
        check(128*1024 < item["bytes"] <= LIMIT, "size")
        for tag in ("sha256", "first2"):
            check(re.fullmatch("[0-9a-f]{64}", item[tag]), "hash")
    hosts = cfg["hosts"]
    check(len(hosts)==2 and len(set(hosts))==2 and all(re.fullmatch("[a-z0-9.-]{1,253}", h) for h in hosts), "hosts")
    return items


def probe_pair(host, dial, item, other, lane, verify=None, report=emit):
    """One cold candidate, a repeat and a denial. Confirm cold status on the server."""
    for index, wrong in enumerate((None, None, other["key"]), 1):
        if not fetch(host, dial or host, item, lane, index, "cross_key" if wrong else "probe",
                     span=(0, 1), wrong=wrong, verify=verify, report=report):
            return False
    return True


def exercise(cfg, rounds, lane, dial=None, verify=None, report=emit):
    samples = validate(cfg)
    check(1 <= rounds <= 20, "rounds")
    ok = True
    with ThreadPoolExecutor(2) as pool:
        for run in range(1, rounds+1):
            for host in cfg["hosts"][::1 if run%2 else -1]:
                def get(x, kind, **kw):
                    return fetch(host, dial or host, x, lane, run, kind, verify=verify, report=report, **kw)
                if run == 1:
                    for x,y in (samples, samples[::-1]):
                        if not get(x, "cross_key", wrong=y["key"]):
                            return False
                        ok &= get(x, "serial")
                ok &= all(list(pool.map(lambda x: get(x,"parallel"), samples)))
                x = samples[(run-1)%2]
                ok &= get(x,"probe",span=(0,1))
                digest = hashlib.sha256()
                if get(x,"first",span=(0,131071),digest=digest):
                    ok &= get(x,"resume",span=(131072,x["bytes"]-1),digest=digest)
                else:
                    ok = False
                if not ok:
                    return False  # keep first failure, never mask it with a retry
    return ok


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rounds", type=int, default=5)
    mode.add_argument("--probe-only", action="store_true",
                      help="Two 0-1 reads and a cross-key check per host. No full download.")
    route=parser.add_mutually_exclusive_group()
    route.add_argument("--loopback", action="store_true")
    route.add_argument("--dial-via", choices=("main","compat"), help="Use only for two names of the same origin. Keeps TLS SNI and HTTP Host.")
    args=parser.parse_args()
    try:
        cfg=json.load(sys.stdin)
        validate(cfg)
        dial="127.0.0.1" if args.loopback else None
        if args.dial_via:
            dial=cfg["hosts"][int(args.dial_via=="compat")]
        lane="loop" if args.loopback else (args.dial_via or "normal")
        if args.probe_only:
            items=cfg["samples"]
            passed=all(probe_pair(host,dial,items[i],items[1-i],lane)
                       for i,host in enumerate(cfg["hosts"]))
        else:
            passed=exercise(cfg,args.rounds,lane,dial)
    except (Fault, ValueError, TypeError, KeyError):
        sys.exit("Invalid private test configuration")
    sys.exit(0 if passed else 1)
