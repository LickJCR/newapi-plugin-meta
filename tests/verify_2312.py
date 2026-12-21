"""Offline consistency checks on anonymized 2.3.12 delivery receipts.

The live client checked Content-Range and SHA-256 before emitting check=ok.
This file contains no media, credentials, task IDs, network addresses or hashes.
"""
import csv
from collections import Counter
from pathlib import Path


def verify():
    with (Path(__file__).parent / "evidence" / "download-2312.csv").open(encoding="utf8") as f:
        rows = list(csv.DictReader(f))
    sizes, cases = {}, {}
    for row in rows:
        phase, lane, site, run, sample, kind = (row[k] for k in "phase lane site run sample kind".split())
        ident = phase, lane, site, int(run), sample, kind
        assert ident not in cases and row["check"] == "ok", ident
        assert row["rt"] == ("local" if lane == "loop" else "fixed")
        assert row["edge"] == ("probe_sent" if row["service"] == "probe_range_satisfied" else "matched")
        assert float(row["edge_ms"]) >= 0 and float(row["total_ms"]) > 0
        if kind == "serial":
            assert sizes.setdefault(sample, int(row["received"])) == int(row["received"])
        if kind != "cross_key":
            assert int(row["received"]) == int(row["expected"])
        cases[ident] = row

    def take(phase, run, sample, kind, status, count, proof):
        r = cases.pop((phase, lane, site, run, sample, kind))
        assert (int(r["status"]), int(r["received"]), r["proof"]) == (status, count, proof)
        if status == 404:
            assert r["service"] == "rejected" and int(r["origin_bytes"]) == 0
        return r

    assert len(set(sizes.values())) == 2 and min(sizes.values()) > 131072
    for lane in ("loop", "A", "B"):
        for site, first in (("main", "A"), ("compat", "B")):
            if lane != "loop":
                for run in (1, 2):
                    row = take("first", run, first, "probe", 206, 2, "prefix")
                    assert row["source_path"] == "history" and row["diagnosis"] == "short_read"
                    assert int(row["origin_bytes"]) == 2
                    if run == 1:
                        assert int(row["history_probes"]) == 2 and int(row["probe_body_bytes"]) == 4
                        assert 4 <= int(row["probe_transport_bytes"]) < sizes[first]
                        assert int(row["archived_prefix_hits"]) == 0
                take("first", 3, first, "cross_key", 404, 0, "deny")
                hold = take("hold", 1, first, "serial", 200, sizes[first], "full")
                assert float(hold["body_ms"]) >= 2500
            resume = []
            for i, sample in enumerate("AB", 1):
                take("matrix", 1, sample, "cross_key", 404, 0, "deny")
                take("matrix", 1, sample, "serial", 200, sizes[sample], "full")
                for x in "AB":
                    take("matrix", i, x, "parallel", 200, sizes[x], "full")
                take("matrix", i, sample, "probe", 206, 2, "prefix")
                take("matrix", i, sample, "first", 206, 131072, "part")
                r = take("matrix", i, sample, "resume", 206, sizes[sample]-131072, "joined")
                resume.append(round(float(r["total_ms"])))
            print(lane, site, "resume ms", resume)
    assert not cases
    print("status", dict(Counter(r["status"] for r in rows)))
    print("checks", dict(Counter(r["proof"] for r in rows)))
    print("delivery", dict(Counter(r["service"] for r in rows)))
    print("diagnosis", dict(Counter(r["diagnosis"] for r in rows)))
    print("probe transport bytes", sum(int(r["probe_transport_bytes"] or 0) for r in rows))
    print("video bytes received", sum(int(r["received"]) for r in rows))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Do not use python -O for verification")
    verify()
