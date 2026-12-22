"""Offline stock rc.53 plus PostgreSQL and fake Meta. No live requests."""

import os, subprocess
from contextlib import closing
from pathlib import Path
import sys, time, tempfile

assert os.environ.get("QA_SIMULATOR") == "isolated" and __debug__
from image_gateway import ImageGateway, MODEL, ROOT

with tempfile.TemporaryDirectory(prefix="meta-billing-audit-") as tmp:
    q = ImageGateway(Path(tmp) / "customer")
    try:
        q.create()
        q.provision_images(False)
        q.guard()

        def sql(s):
            assert s.startswith("SELECT ")
            return q.compose("exec", "-T", "db", "psql", "-Umuse", "-dmuse", "-AXqt", "-c", s)

        modes = ["late", "high", "fraction", "missing", "invalid", "policy"]
        expected = [320000, 1400000, 370000, 1360000, 1360000, 0]
        hold = q.folder / "state-meta/hold-external"
        hold.touch(exist_ok=False)
        before = q.balance()
        ids = []
        try:
            for m in modes:
                s, b = q.post(
                    "/v1/videos",
                    dict(
                        model=MODEL,
                        prompt="https-" + m,
                        duration=4,
                        previous_video={"video_url": "https://media.example.org/video.mp4"},
                    ),
                )
                assert s == 200 and b["id"] and b["status"] == "queued", (m, s)
                ids.append(b["id"])
            q.assert_cost(before, 1360000 * len(modes))
            print("PASS reserved", len(modes), 1360000)
        finally:
            hold.unlink(missing_ok=True)
        for _ in range(115):
            if sql("SELECT count(*) FROM tasks WHERE status NOT IN ('SUCCESS','FAILURE')") == "0":
                break
            time.sleep(2)
        else:
            raise RuntimeError("isolation test did not complete")
        rows = sql(
            "SELECT status,quota,coalesce(private_data::jsonb->'plugin_state'->>'usageRechecks','0'),coalesce(private_data::jsonb->'plugin_state'->>'usageReview','-') FROM tasks ORDER BY id"
        ).splitlines()
        assert len(rows) == len(modes)
        for m, row, cost in zip(modes, rows, expected):
            print("RESULT", m, row)
            assert int(row.split("|")[1]) == cost
        report = (
            (ROOT / "examples/video-reconcile.sql")
            .read_text()
            .split("SELECT task_id,")[1]
            .strip()
            .rstrip(";")
        )
        assert sql("SELECT count(*) FROM (SELECT task_id," + report + ") AS review") == "2"
        csv = q.compose(
            "exec",
            "-T",
            "db",
            "psql",
            "-Umuse",
            "-dmuse",
            "-X",
            "--csv",
            "-c",
            "SELECT task_id," + report,
        )
        result = subprocess.run(
            [str(ROOT / "meta"), "billing-review"], input=csv, text=True, capture_output=True
        )
        assert result.returncode == 2 and all(t in result.stdout for t in ids[3:5])
        assert not any(t in result.stdout for t in ids[:3] + ids[5:])
        with closing(q.admin()) as c:
            c.login(q.auth)
            page = c.api(
                "GET",
                "task?platform=meta-muse-video&status=SUCCESS&action=video_extension&page_size=20&p=1",
            )
            assert page["total"] == 5 and all(t["action"] == "video_extension" for t in page["items"])
            assert all(t.get("data") is None for t in page["items"])
            print("PASS task list omits provider data; use matched log and exact CSV")
        print("PASS exact CSV from Postgres, two pending reviews, alert status 2")
        q.assert_cost(before, sum(expected))
        for tid in ids:
            for route in ["/v1/videos/", "/muse/v1/videos/"]:
                code, reply = q.post(route + tid, None)
                assert code == 200
        q.assert_cost(before, sum(expected))
        print("PASS two reviews, six counters net", sum(expected), "after duplicate lookups")
    finally:
        q.cleanup()
