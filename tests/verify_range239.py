"""Recalculate the sanitized 2.3.9 range windows offline. Does not contact any server."""
import csv
from pathlib import Path
from statistics import median


def main():
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    path = Path(__file__).parent / "evidence/video-range-239.csv"
    windows = {}
    with path.open(encoding="utf-8") as f:
        for raw in csv.DictReader(f):
            k = raw.pop("case"), raw.pop("version")
            ms = [int(x) for x in raw.pop("latency_ms").split()]
            r = {key: int(value) for key, value in raw.items() if value}
            assert k not in windows and all(n >= 0 for n in r.values())
            n = 4 if k[0] == "concurrent" else 8
            assert len(ms) == n == r["responses_206"] and min(ms) > 0
            assert r["client_bytes"] == 2 * n
            if k[1] == "2.3.9":
                assert r["new_reads"] + r["shared"] == n
                assert 0 < r["brief"] <= r["new_reads"]
                assert r["probe_body_bytes"] == 2 * r["new_reads"]
                assert r["probe_transport_bytes"] >= r["probe_body_bytes"]
                assert r["unknown"] == r["fallbacks"] == r["early_closes"] == 0
                assert not any(v for name, v in r.items() if name.endswith(("_pipe", "_cancel")))
            windows[k] = r
            r["rx"] = r["newapi_rx6"] + r["resources_rx6"]
            r["tx"] = r["newapi_tx6"] + r["resources_tx6"]
            print(*k, "rx6", r["rx"], "tx6", r["tx"], "median ms", median(ms))
    assert len(windows) == 5 and ("concurrent", "2.3.9") in windows
    for group in ("dual", "unbound_history"):
        old, new = (windows[group, v] for v in ("2.3.8", "2.3.9"))
        assert old["fallbacks"] > 0 and old["rx"] > new["rx"]
        print(group, "IPv6 RX decrease %.2f%%" % (100 * (1 - new["rx"] / old["rx"])))
    print("PASS 16 matched requests per version and four new concurrent requests")


if __name__ == "__main__":
    main()
