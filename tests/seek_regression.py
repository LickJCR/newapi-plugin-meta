"""Compare sanitized measurements for the same clip, sites and routes. Offline only."""

import argparse
import csv
import math
import statistics
from collections import defaultdict
from pathlib import Path

DEFAULT = Path(__file__).with_name("evidence") / "live-two-routes.csv"
SCENARIOS = {"ten": 3, "offset": 1, "scrub": 1, "warm": 1}
LIMITS = {"first": None, "miss": 700, "hit": 100, "resource_tx": 4_000_000}


def read(stream):
    rows = {}
    for line, item in enumerate(csv.DictReader(stream), 2):
        key = (item["release"], item["route"], item["site"], item["scenario"], int(item["run"]))
        phase, route, site, kind, run = key
        waits = [int(t) for t in item["seek_ms"].split()]
        mask = item["buffered"]
        values = {k: int(v) for k, v in item.items() if k not in
                  {"release", "route", "site", "scenario", "seek_ms", "buffered"}}
        if (key in rows or phase not in ("before", "after") or route not in ("A", "B")
                or site not in ("main", "compat") or kind not in SCENARIOS or run < 1
                or len(waits) != (1 if kind == "scrub" else 10)
                or len(mask) != len(waits) or set(mask) - set("01")
                or min(waits) <= 0 or min(values.values()) < 0
                or kind == "warm" and "0" in mask
                or kind in ("ten", "offset") and mask[0] != "0"):
            raise ValueError(f"line {line}: invalid or duplicate frame group")
        if values["origin_body"] or values["errors"] or not all(values[k] for k in
                ("meta_ms", "resource_tx", "browser_bytes", "edge_tx", "edge_206", "head_checks")):
            raise ValueError(f"line {line}: check origin traffic, playback and meter resets")
        if phase == "after" and kind == "ten" and (
                not values["indexed_ranges"] or not values["first_flushes"]):
            raise ValueError(f"line {line}: missing index or flush")
        rows[key] = dict(values, waits=waits, mask=mask)
    expected = {(phase, route, site, kind, i)
                for phase in ("before", "after") for route in ("A", "B")
                for site in ("main", "compat") for kind, count in SCENARIOS.items()
                if kind != "warm" or phase == "after" for i in range(1, count+1)}
    if set(rows) != expected:
        raise ValueError("expected paired 3 ten-seek runs, offset, scrub and a final warm run per route/site")
    return rows


def numbers(rows):
    samples = defaultdict(list)
    for v in rows:
        samples["first"].append(v["waits"][0])
        for delay, flag in zip(v["waits"][1:], v["mask"][1:]):
            samples["hit" if flag == "1" else "miss"].append(delay)
        for name in ("meta_ms", "resource_tx", "edge_tx", "browser_bytes"):
            samples[name].append(v[name])
    return {name: (statistics.median(seq), sorted(seq)[math.ceil(0.95*len(seq))-1], len(seq))
            for name, seq in samples.items()}


def report(rows):
    alerts = []
    print("mode route site release first miss hit meta_ms resource_tx edge_tx browser_bytes (p50/p95/count)")
    for kind in SCENARIOS:
        for route in ("A", "B", "*"):
            for site in (("main", "compat", "*") if route != "*" else ("*",)):
                previous = {}
                for phase in ("before", "after"):
                    group = [row for (p, r, s, k, _), row in rows.items()
                             if p == phase and k == kind and route in ("*", r) and site in ("*", s)]
                    if not group:
                        continue
                    result = numbers(group)
                    print(kind, route, site, phase, *("/".join(map(str, result[x])) if x in result else "-"
                          for x in ("first", "miss", "hit", "meta_ms", "resource_tx", "edge_tx", "browser_bytes")))
                    if kind == "ten" and previous:
                        for field, aim in LIMITS.items():
                            if field not in result or field not in previous:
                                alerts.append(f"{route}/{site} {field}: insufficient samples")
                                continue
                            value = result[field][0]
                            if value > previous[field][0]:
                                alerts.append(f"{route}/{site} {field}: median increased {previous[field][0]} -> {value}")
                            if aim is not None and value > aim:
                                alerts.append(f"{route}/{site} {field}: median {value} above goal {aim}")
                    previous = result
    print("Advisories", len(alerts))
    for alert in alerts:
        print(alert)
    return alerts


def stage_audit(path, final_rows):
    """Check archived per-request timestamps against both ten-seek batches."""
    with (path / "live-two-routes-trial.csv").open(encoding="utf-8") as stream:
        trial = read(stream)
    if any(v != trial[k] for k, v in final_rows.items() if k[0] == "before"):
        raise ValueError("recordings do not share a baseline")
    seen = set()
    groups = defaultdict(list)
    with (path / "live-two-routes-stages.csv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            release = row["release"]
            route = row["route"]
            key = release, route, row["site"], int(row["run"])
            if key in seen or release not in ("before", "trial", "after"):
                raise ValueError("invalid stage group")
            seen.add(key)
            records = trial if release == "trial" else final_rows
            reference = records[("before" if release == "before" else "after",
                                 route, row["site"], "ten", key[3])]["waits"][0]
            parts = tuple(int(row[k]) for k in ("dispatch_ms","headers_ms",
                          "headers_to_seeked_ms","seeked_to_frame_ms"))
            if (min(parts) < 0 or abs(sum(parts)-reference) > 1 or int(row["seek_ms"]) != reference
                    or int(row["range_start"]) <= 0):
                raise ValueError("inconsistent stage timestamps")
            groups[release, route].append(parts)
    if len(seen) != 36:
        raise ValueError("incomplete independent timing records")
    print("first-seek stage medians: dispatch, headers, headers to seeked, presentation")
    for key, group in sorted(groups.items()):
        print(*key, *(statistics.median(col) for col in zip(*group)))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("path", type=Path, nargs="?", default=DEFAULT)
    cli.add_argument("--strict", action="store_true", help="also fail on latency or byte budget advisories")
    args = cli.parse_args()
    with args.path.open(encoding="utf-8") as f:
        rows = read(f)
        issues = report(rows)
    if args.path.resolve() == DEFAULT.resolve():
        stage_audit(DEFAULT.parent, rows)
    if args.strict and issues:
        raise SystemExit(2)
