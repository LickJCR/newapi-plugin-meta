"""Recompute the redacted seek comparison without contacting the gateway."""

import csv
import math
from collections import defaultdict
from pathlib import Path
from statistics import median


def main():
    table = Path(__file__).parent / "evidence/live-seek-comparison.csv"
    with table.open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    rounds = {"control": 1, "paired": 1}
    for stage in ("before", "after"):
        for prefix, count in (("", 4), ("first-", 4), ("burst-", 1), ("warm-", 1), ("offset-", 1)):
            rounds[prefix + stage] = count
    batches = defaultdict(list)
    for row in rows:
        name = row["batch"]
        assert name in rounds
        assert row["entry"] in ("main", "compat") and row["node"] == "A"
        assert int(row["origin_body"]) == 0 and int(row["media_responses"]) > 0
        assert int(row["browser_bytes"]) > 0
        if name.endswith("before"):
            assert row["edge_written"] == ""
        else:
            assert int(row["edge_written"]) > 0
        if name.startswith(("warm-", "burst-")):
            assert not row["open_to_frame_ms"]
        else:
            assert int(row["open_to_frame_ms"]) == int(row["metadata_ms"]) + int(row["first_ms"])
        if name in ("control", "paired"):
            assert int(row["intro_ranges"]) == 1
            jumps = int(row["jump_ranges"]) + int(row["rapid_ranges"])
            assert (jumps > 0) == (name == "paired")
        repeats = list(map(int, row["rest_ms"].split()))
        buffered = list(map(int, row["buffered"].split()))
        assert len(buffered) == len(repeats) == (0 if name.startswith(("first-", "burst-")) else 9)
        assert all(f in (0, 1) for f in buffered)
        if name.startswith("warm-"):
            assert all(buffered)
        batches[name, row["entry"]].append(row)
        batches[name, "both"].append(row)

    print("batch entry runs first_ms repeat_p50 repeat_p95 unbuffered_p50 resources_tx edge_written browser_bytes")
    for (name, entry), group in sorted(batches.items()):
        if entry != "both":
            seq = sorted(int(r["round"]) for r in group)
            assert seq == list(range(1, len(group) + 1))
            assert len(group) * 2 == len(batches[name, "both"])
        waits = [(int(t), b) for r in group for t, b in zip(r["rest_ms"].split(), r["buffered"].split())]
        times = sorted(t for t, b in waits)
        missing = [t for t, b in waits if b == "0"]

        def typical(field):
            return median(int(r[field]) for r in group) if group[0][field] else "-"

        print(name, entry, len(group), typical("first_ms"), median(times) if times else "-",
              times[math.ceil(0.95 * len(times)) - 1] if times else "-",
              median(missing) if missing else "-", typical("resources_tx"),
              typical("edge_written"), typical("browser_bytes"))
    assert all(len(batches[name, "both"]) == n * 2 for name, n in rounds.items())


if __name__ == "__main__":
    main()
