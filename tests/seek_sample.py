"""Measure already prepared playback copies. CLI and scope in tests/README.md."""
import argparse
import csv
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from seek_regression import SCENARIOS

COUNTERS = "served_bytes range_requests head_checks indexed_ranges first_flushes redirects errors".split()
COLUMNS = ("release route site scenario run meta_ms seek_ms buffered edge_tx edge_206 resource_tx "
           "origin_body browser_bytes browser_canceled").split() + COUNTERS


def server_meter(project, home):
    """Print only cumulative counters. Run on the Linux Docker host."""
    def cmd(*args):
        return subprocess.check_output(args, timeout=30, stdin=subprocess.DEVNULL)

    data = json.loads(cmd(project / "meta", "playback-stats", "--home", home))
    site = json.loads((home / "site.json").read_bytes())["site"]
    name = cmd("docker", "compose", "--env-file", "/dev/null", "-p", "npmeta-"+site, "-f",
               home / "compose.json", "ps", "-q", "resources").decode().strip()
    if not re.fullmatch(r"[0-9a-f]{12,64}", name):
        raise ValueError("expected one live resource container")
    pid = int(cmd("docker", "inspect", "-f", "{{.State.Pid}}", name))
    tx = sum(int(row.split(":")[1].split()[8]) for row in
             Path(f"/proc/{pid}/net/dev").read_text().splitlines()[2:]
             if row.split(":")[0].strip() != "lo")
    p = data["preview"]
    print(json.dumps(dict(tx=tx, epoch=pid, origin=data["origin_bytes"],
                          edge=data["edge_current_file"], p={k:p.get(k, 0) for k in COUNTERS})))


def measure(meter):
    # Never export the site token to ssh or to the external meter.
    env = dict(os.environ)
    env.pop("NEW_API_TOKEN", None)
    env.pop("TASK", None)
    return json.loads(subprocess.check_output([meter.resolve()], stdin=subprocess.DEVNULL, env=env, timeout=75))


def result(phase, route, site, mode, index, frame, a, b):
    if (a["epoch"] != b["epoch"] or not frame["previewReads"] or frame["redirects"] != 1
            or not len(frame["seekMs"]) == len(frame["bufferedBefore"]) == (1 if mode == "scrub" else 10)):
        raise ValueError("unexpected restart, version selection or sample count")
    def delta(counter):
        return b["edge"][site][counter] - a["edge"][site][counter]
    values = [delta("bytes_written"), delta("status_206"), b["tx"]-a["tx"],
              b["origin"]-a["origin"], frame["receivedBytes"], frame["browserCanceled"]]
    values.extend(b["p"][key]-a["p"][key] for key in COUNTERS)
    if min(values) < 0:
        raise ValueError("meter reset or log rotation")
    return [phase, route, site, mode, index, frame["metadataMs"],
            " ".join(map(str, frame["seekMs"])),
            "".join(str(int(x)) for x in frame["bufferedBefore"]), *values]


def collect(args):
    task = os.environ.get("TASK", "")
    if (not re.fullmatch(r"task_[a-zA-Z0-9_-]{1,180}", task) or not os.getenv("NEW_API_TOKEN")
            or args.primary == args.compat):
        raise ValueError("set TASK and NEW_API_TOKEN and specify two distinct gateways")
    env = {k:v for k,v in os.environ.items() if not k.startswith("META_SEEK_") or k=="META_SEEK_ADDRESS"}
    for scenario, rounds in SCENARIOS.items():
        if scenario == "warm" and args.phase == "before":
            continue
        for i in range(1, rounds+1):
            sites = [("main", args.primary), ("compat", args.compat)]
            for site, host in sites if i % 2 else sites[::-1]:
                cmd = ["node", Path(__file__).with_name("video_seek.cjs"), host, "--single", task]
                if scenario == "warm":
                    cmd.append("--buffered")
                a = measure(args.meter)
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=210,
                                      env=dict(env, META_SEEK_SCRUB=str(int(scenario == "scrub")),
                                               META_SEEK_OFFSET=str(int(scenario == "offset"))))
                b = measure(args.meter)
                prefix = "PASS " + host + " "
                if proc.returncode or not proc.stdout.startswith(prefix):
                    raise ValueError("browser could not play the authorized sample")
                frame, _ = json.JSONDecoder().raw_decode(proc.stdout[len(prefix):])
                yield result(args.phase, args.route, site, scenario, i, frame, a, b)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    m = commands.add_parser("meter")
    m.add_argument("--home", type=Path, default=Path("/opt/newapi-meta"))
    q = commands.add_parser("record")
    q.add_argument("phase", choices=["before", "after"])
    q.add_argument("route", choices=["A", "B"])
    q.add_argument("primary")
    q.add_argument("compat")
    q.add_argument("meter", type=Path)
    q.add_argument("output", type=Path)
    args = cli.parse_args()
    if args.action == "meter":
        server_meter(Path(__file__).resolve().parents[1], args.home.resolve())
    else:
        output = io.StringIO()
        writer = csv.writer(output, lineterminator="\n")
        if not args.output.exists() or args.output.stat().st_size == 0:
            writer.writerow(COLUMNS)
        for row in collect(args):
            writer.writerow(row)
            print("measured", *row[:5], flush=True)
        with args.output.open("a", encoding="ascii", newline="") as f:
            f.write(output.getvalue())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError):
        sys.exit("Measurement incomplete. Check the site, counter access, sample and route.")
