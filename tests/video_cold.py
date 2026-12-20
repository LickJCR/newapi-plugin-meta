"""Repeat independent Chrome playbacks and summarize first and subsequent seeks."""

import argparse
import json
import math
import os
import re
import statistics
import subprocess
import time
from pathlib import Path


def summarize(rows, first_only=False):
    if not rows:
        raise ValueError("no playback records")
    first, repeat, metadata = [], [], []
    for row in rows:
        waits = row["seekMs"]
        if len(waits) != (1 if first_only else 10) or any(
                type(n) is not int or n < 0 for n in [row["metadataMs"], *waits]):
            raise ValueError("incomplete frame measurements")
        first.append(waits[0])
        repeat.extend(waits[1:])
        metadata.append(row["metadataMs"])

    def stats(samples):
        ordered = sorted(samples)
        return dict(count=len(samples), median=statistics.median(samples),
                    p95=ordered[math.ceil(len(ordered) * 0.95) - 1], maximum=ordered[-1])

    result = dict(metadataMs=stats(metadata), firstSeekMs=stats(first),
                  openToTargetMs=stats([m + s for m, s in zip(metadata, first)]))
    if repeat:
        result["repeatSeekMs"] = stats(repeat)
        if all("bufferedBefore" in r for r in rows):
            for r in rows:
                flags = r["bufferedBefore"]
                if len(flags) != len(r["seekMs"]) or any(type(v) is not bool for v in flags):
                    raise ValueError("invalid buffer flags")
            for covered, name in ((False, "unbufferedSeekMs"), (True, "bufferedSeekMs")):
                subset = [ms for r in rows for ms, inside in
                          zip(r["seekMs"][1:], r["bufferedBefore"][1:]) if inside == covered]
                if subset:
                    result[name] = stats(subset)
    for key in ("receivedBytes", "browserCanceled"):
        if all(key in r for r in rows):
            if any(type(r[key]) is not int or r[key] < 0 for r in rows):
                raise ValueError("invalid browser counters")
            result[key] = stats([r[key] for r in rows])
    return result


def run(host, task, expected="any", first_only=False):
    # The child supplies Authorization only for this verified origin and path.
    # Never echo browser errors that might include a URL or token.
    try:
        job = subprocess.run(
            ["node", Path(__file__).with_name("video_seek.cjs"), host, "--single", task],
            timeout=210, capture_output=True, text=True, check=False,
            env=dict(os.environ, META_SEEK_PAIR="0", META_SEEK_FIRST_ONLY="1" if first_only else "0"),
        )
        prefix = f"PASS {host} "
        if job.returncode or not job.stdout.startswith(prefix):
            raise ValueError("incomplete playback")
        frame, _ = json.JSONDecoder().raw_decode(job.stdout[len(prefix):])
        if expected == "preview" and not (frame["previewReads"] > 0 and frame["redirects"] > 0):
            raise ValueError("preview not ready")
        if expected == "original" and (frame["previewReads"] or frame["redirects"]):
            raise ValueError("unexpected preview")
        row = {k: frame[k] for k in ("metadataMs", "seekMs", "bufferedBefore", "timeline",
                                     "previewReads", "redirects")}
        row.update({k: frame[k] for k in ("receivedBytes", "browserCanceled", "offset", "firstStages") if k in frame})
        summarize([row], first_only)
        return row
    except (ValueError, KeyError, OSError, subprocess.TimeoutExpired):
        raise SystemExit(f"Playback failed for {host}. Check Chrome, network and task access.") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("primary")
    parser.add_argument("compat")
    parser.add_argument("task")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--first-only", action="store_true", help="Stop after presenting the 80%% frame")
    parser.add_argument("--expect", choices=("original", "preview", "any"), default="any",
                        help="Validate the actual representation. A ready preview needs no origin idle wait.")
    args = parser.parse_args()
    hosts = (args.primary, args.compat)
    if (not os.getenv("NEW_API_TOKEN") or len(set(hosts)) != 2
            or not all(re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,63}", h) for h in hosts)
            or not re.fullmatch(r"task_[a-zA-Z0-9_-]{1,180}", args.task)
            or not 1 <= args.rounds <= 50):
        parser.error("Use a test token, two trusted HTTPS origins, a task ID and 1 to 50 rounds.")
    results = {host: [] for host in hosts}
    for i in range(2 * args.rounds):
        host = hosts[(i % 2) ^ ((i // 2) % 2)]
        # Exceed the default 30 s idle time, including before the first test.
        # This is valid only on a quiet test account with no concurrent readers.
        if args.expect != "preview":
            time.sleep(35)
        row = run(host, args.task, args.expect, args.first_only)
        results[host].append(row)
        print(json.dumps(dict(host=host, round=i // 2 + 1, **row)), flush=True)
    print(json.dumps({host: summarize(rows, args.first_only) for host, rows in results.items()}))


if __name__ == "__main__":
    main()
