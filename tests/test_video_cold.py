import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import video_cold


class ColdPlayback(unittest.TestCase):
    def test_buffered_and_missing_ranges(self):
        row = dict(metadataMs=127, seekMs=[1000] + [23, 123, 23] * 3,
                   bufferedBefore=[False] + [True, False, True] * 3,
                   receivedBytes=13000, browserCanceled=2)
        out = video_cold.summarize([row])
        self.assertEqual(out["bufferedSeekMs"]["count"], 6)
        self.assertEqual(out["unbufferedSeekMs"]["count"], 3)
        self.assertEqual(out["unbufferedSeekMs"]["maximum"], 123)
        self.assertEqual(out["receivedBytes"]["median"], 13000)
        with self.assertRaises(ValueError):
            video_cold.summarize([dict(row, bufferedBefore=[True])])

    def test_keep_first_separate(self):
        records = [dict(metadataMs=100*i, seekMs=[i*1000] + [i]*9) for i in range(1, 21)]
        stats = video_cold.summarize(records)
        self.assertEqual(stats["firstSeekMs"], dict(count=20, median=10500, p95=19000, maximum=20000))
        self.assertEqual(stats["repeatSeekMs"]["count"], 180)
        self.assertEqual(stats["repeatSeekMs"]["p95"], 19)
        self.assertEqual(stats["metadataMs"]["p95"], 1900)

    def test_incomplete_playback_is_not_counted(self):
        for bad in ([], [dict(metadataMs=4, seekMs=[10]*9)], [dict(metadataMs=-1, seekMs=[4]*10)]):
            with self.assertRaises(ValueError):
                video_cold.summarize(bad)

    def test_browser_error_is_not_echoed(self):
        failure = SimpleNamespace(returncode=1, stdout="sensitive fixture")
        with patch("video_cold.subprocess.run", return_value=failure), self.assertRaises(SystemExit) as exc:
            video_cold.run("gateway.example.org", "task_fixture")
        self.assertNotIn("sensitive", str(exc.exception))

    def test_first_only_and_origin_mismatch(self):
        def result(hits, redirects):
            row = dict(metadataMs=50, seekMs=[30], timeline=[], bufferedBefore=[False],
                       previewReads=hits, redirects=redirects)
            return SimpleNamespace(returncode=0, stdout="PASS media.example.org " + json.dumps(row))

        for hits, redirects, expected, ok in (
            (2, 1, "preview", True), (0, 0, "original", True),
            (0, 1, "preview", False), (1, 0, "preview", False),
            (0, 0, "preview", False), (2, 1, "original", False),
        ):
            with self.subTest(hits=hits, redirects=redirects, expected=expected), patch(
                    "video_cold.subprocess.run", return_value=result(hits, redirects)):
                if ok:
                    row = video_cold.run("media.example.org", "task_fixture", expected, True)
                    summary = video_cold.summarize([row], first_only=True)
                    self.assertNotIn("repeatSeekMs", summary)
                    self.assertEqual(summary["openToTargetMs"]["median"], 80)
                else:
                    with self.assertRaises(SystemExit):
                        video_cold.run("media.example.org", "task_fixture", expected, True)
