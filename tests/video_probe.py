"""Verify two real prefix bytes at both site domains. Never generates a video."""

import argparse
import os
import re
import time
from pathlib import Path

import requests


def probe(host, task, token, size, expected, private):
    headers = {"Authorization": "Bearer " + token, "Range": "bytes=0-1", "Accept-Encoding": "identity"}
    if private:
        headers["Cache-Control"] = "no-store"
    before = time.monotonic()
    with requests.Session() as client:
        client.trust_env = False
        with client.get(
            f"https://{host}/v1/videos/{task}/content", headers=headers,
            timeout=(10, 35), stream=True, allow_redirects=False,
        ) as r:
            if not (
                r.status_code == 206
                and r.headers.get("Content-Range") == f"bytes 0-1/{size}"
                and r.headers.get("Content-Length") == "2"
                and "no-store" in r.headers.get("Cache-Control", "").lower()
                and r.raw.read(3) == expected
            ):
                raise SystemExit(f"{host} failed range check, HTTP {r.status_code}")
    print(host, "206, two bytes matched,", round(1000 * (time.monotonic() - before)), "ms", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("primary")
    parser.add_argument("compat")
    parser.add_argument("task")
    parser.add_argument("reference", type=Path)
    parser.add_argument("--rounds", type=int, default=1, choices=range(1, 51), metavar="1..50")
    parser.add_argument("--no-store", action="store_true")
    args = parser.parse_args()
    hosts = [args.primary, args.compat]
    key = os.environ.get("NEW_API_TOKEN", "")
    if (
        not re.fullmatch(r"(sk-)?[a-zA-Z0-9]{32,96}", key)
        or not re.fullmatch(r"task_[a-zA-Z0-9_-]{1,180}", args.task)
        or not all(re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,63}", name) for name in hosts)
        or len(set(hosts)) != 2
    ):
        parser.error("Use two distinct trusted site hostnames, a task ID and NEW_API_TOKEN")
    length = args.reference.stat().st_size
    with args.reference.open("rb") as f:
        prefix = f.read(2)
    if len(prefix) != 2:
        parser.error("The reference must contain at least two bytes")
    try:
        for i in range(args.rounds * 2):
            if i:
                time.sleep(2.5)
            probe(hosts[i % 2], args.task, key, length, prefix, args.no_store)
    except requests.RequestException as e:
        raise SystemExit("Transport error: " + type(e).__name__) from None
