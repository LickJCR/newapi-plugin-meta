"""Check the public 2.3.11 receipts offline, without identifiers or credentials."""
import csv
from collections import Counter
from pathlib import Path
from statistics import median


def verify(name, archived):
    path = Path(__file__).parent / "evidence" / name
    print(name)
    with path.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 174
    cases = {}
    sizes = {}
    for r in rows:
        run = int(r["run"])
        sample, kind = r["sample"], r["kind"]
        site, lane = r["site"], r["lane"]
        key = lane, site, run, sample, kind
        assert key not in cases and 1 <= run <= 5 and sample in ("A", "B")
        assert site in ("main", "compat") and lane in ("loop", "A", "B")
        assert r["result"] == "ok"
        if archived and kind == "probe" and r["service"] == "probe_range_satisfied":
            assert r["edge"] == "probe_sent"
        else:
            assert r["edge"] == "matched"
        assert r["route"] == ("loop" if lane == "loop" else "pinned")
        cases[key] = r
        if kind == "serial":
            assert sizes.setdefault(sample, int(r["expected"])) == int(r["expected"])
    assert len(set(sizes.values())) == 2 and min(sizes.values()) > 131072

    def take(sample, kind, code, count, check):
        row = cases.pop((lane, site, run, sample, kind))
        assert int(row["http"]) == code and int(row["received"]) == count
        assert int(row["expected"] or "0") == count and row["check"] == check
        if archived and kind == "probe":
            assert row["service"] in ("complete", "probe_range_satisfied", "verified_prefix")
        else:
            assert row["service"] == ("rejected" if code == 404 else "complete")
        ms = float(row["total_ms"])
        assert ms > 0
        assert 0 <= float(row['edge_ms']) <= ms + 1  # independent clocks, rounded durations
        return ms

    for lane in ("loop", "A", "B"):
        for site in ("main", "compat"):
            parallel, resume, probe = [], [], []
            for run in range(1, 6):
                for sample in ("A", "B"):
                    if run == 1:
                        take(sample, "cross_key", 404, 0, "-")
                        take(sample, "serial", 200, sizes[sample], "full")
                    parallel.append(take(sample, "parallel", 200, sizes[sample], "full"))
                sample = "A" if run % 2 else "B"
                probe.append(take(sample, "probe", 206, 2, "prefix"))
                take(sample, "first", 206, 131072, "-")
                resume.append(take(sample, "resume", 206, sizes[sample]-131072, "joined"))
            print(lane, site, "ms parallel median/max, resume median, probe median",
                  *(f"{t:.1f}" for t in (median(parallel), max(parallel), median(resume), median(probe))))
    assert not cases
    print("HTTP", dict(Counter(x["http"] for x in rows)))
    print("client checks", dict(Counter(x["check"] for x in rows)))
    print("video bytes", sum(int(r["received"]) for r in rows))
    print("service", dict(Counter(x["service"] for x in rows)))
    return sizes


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    active = verify("download-2311.csv", False)
    historical = verify("download-2311-archived.csv", True)
    assert active == historical
