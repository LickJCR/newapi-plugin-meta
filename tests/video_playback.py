"""Exercise one existing MP4 via two trusted hosts. Downloads only, never submits a task."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import os
import re
from statistics import median
from time import monotonic

import requests


def exercise(hosts, task, token, video, concurrent=False):
    size = len(video)
    assert size >= 1 << 20, "Use a completed video of at least 1 MiB"
    offsets = [80, 20, 70, 30, 90, 10, 60, 40, 80, 20]
    intervals = [(0, 1)] + [(n * size // 100, n * size // 100 + 65535) for n in offsets]
    if concurrent:
        intervals = intervals[1:6]

    def part(item):
        index, (start, end) = item
        host = hosts[index % 2]
        url = f"https://{host}/v1/videos/{task}/content"
        headers = {"Authorization": "Bearer " + token, "Accept-Encoding": "identity",
                   "Range": f"bytes={start}-{end}"}
        with requests.Session() as session:
            session.trust_env = False
            before = monotonic()
            with session.get(url, headers=headers, timeout=(10, 90), allow_redirects=False) as r:
                assert r.status_code == 206, (host, index, r.status_code)
                assert r.headers["Content-Range"] == f"bytes {start}-{end}/{size}"
                assert "no-store" in r.headers["Cache-Control"]
                assert video[start:end + 1] == r.content
                return round((monotonic() - before) * 1000)

    with ThreadPoolExecutor(max_workers=5 if concurrent else 1) as pool:
        times = list(pool.map(part, enumerate(intervals)))
    print("PASS", "concurrent" if concurrent else "sequential", len(times),
          "bytes", sum(last - first + 1 for first, last in intervals),
          "ms", times, "median_ms", median(times), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("primary")
    p.add_argument("compat")
    p.add_argument("task")
    p.add_argument("reference", type=Path)
    p.add_argument("--concurrent", action="store_true")
    args = p.parse_args()
    origins = (args.primary, args.compat)
    if (not __debug__ or args.primary == args.compat
            or not all(re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,63}", s) for s in origins)
            or not re.fullmatch(r"task_[a-zA-Z0-9_-]{1,180}", args.task)):
        p.error("Use two distinct trusted DNS names, a task ID and normal Python assertions")
    with args.reference.open("rb") as f:
        ref = f.read(32 * 1024 * 1024 + 1)
    assert len(ref) <= 32 * 1024 * 1024
    print("Reference SHA-256", hashlib.sha256(ref).hexdigest())
    try:
        exercise(origins, args.task, os.environ["NEW_API_TOKEN"], ref, args.concurrent)
    except requests.RequestException as exc:
        raise SystemExit("Transport error: " + type(exc).__name__) from None
