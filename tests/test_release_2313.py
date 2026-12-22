"""Offline, deterministic tests. No site credentials or network access."""

from contextlib import closing, redirect_stderr
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy/full"))
from native import Client, RateLimited, retry_hint
from review import FIELDS, FACTS, review


class Management(unittest.TestCase):
    def fake(self, *responses):
        with patch("native.subprocess.Popen") as create:
            c = Client("test", 3000, "local.test")
        c.proc = create.return_value
        c.proc.stdout.readline.side_effect = [json.dumps(r) for r in responses]
        return c

    def test_dates_seconds_and_invalid(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for raw in ("34", " Thu, 01 Jan 2026 00:00:34 GMT "):
            self.assertIn("34 秒", retry_hint(raw, now))
        for raw in (None, 1, "0", "-2", "3.5", "1" * 65, "bad", "Thu, 01 Jan 2026 00:00:00 GMT"):
            self.assertEqual(retry_hint(raw, now), retry_hint(None))

    def test_429_once_no_secret(self):
        c = self.fake([429, {"message": "private"}, "31"])
        with self.assertRaises(RateLimited) as caught, closing(c):
            c.api("GET", "option/model_pricing?token=private")
        self.assertIn("GET /api/option/model_pricing", str(caught.exception))
        self.assertIn("31 秒", str(caught.exception))
        self.assertNotIn("private", str(caught.exception))
        c.proc.stdin.write.assert_called_once()

    def test_session_owner_only(self):
        for own in (True, False):

            def ok(data):
                return [200, {"success": True, "data": data}, None]

            c = self.fake(
                *(
                    ([ok({"access_token": "private"})] if own else [])
                    + [ok({"role": 100, "status": 1}), ok(None)]
                )
            )
            err = StringIO()
            with redirect_stderr(err), closing(c):
                c.login(
                    dict(username="user", password="private") if own else dict(access_token="private")
                )
            c.close()
            calls = [json.loads(k.args[0])[1] for k in c.proc.stdin.write.call_args_list]
            self.assertEqual(
                calls, ["user/login", "user/self", "user/auth/logout"] if own else ["user/self"]
            )
            self.assertEqual("已确认" in err.getvalue(), own)
            self.assertNotIn("Authorization", c.headers)
            c.proc.stdout.close.assert_called_once()
            c.proc.stdin.close.assert_called_once()

    def test_logout_failure_does_not_mask_result(self):
        for error in ([429, {}, "12"], [0, {}, None], BrokenPipeError("private")):
            for primary in (False, True):
                c = self.fake()
                c.api = Mock(side_effect=error) if isinstance(error, Exception) else c.api
                if isinstance(error, list):
                    c.proc.stdout.readline.side_effect = [json.dumps(error)]
                c.login_session = True
                c.proc.wait.side_effect = [subprocess.TimeoutExpired("test", 30), 0]
                err = StringIO()

                def operation():
                    with redirect_stderr(err), closing(c):
                        if primary:
                            raise ValueError("original")
                        return True

                if primary:
                    with self.assertRaisesRegex(ValueError, "original"):
                        operation()
                else:
                    self.assertTrue(operation())
                c.close()
                self.assertIn("未确认注销", err.getvalue())
                self.assertNotIn("private", err.getvalue())
                if isinstance(error, list):
                    c.proc.stdin.write.assert_called_once()
                    if error[0] == 429:
                        self.assertIn("12 秒", err.getvalue())
                c.proc.kill.assert_called_once()
                c.proc.stdout.close.assert_called_once()
                c.proc.stdin.close.assert_called_once()


class Review(unittest.TestCase):
    header = ",".join(FIELDS) + "\n"
    row = "task_A,4,123,SUCCESS,1360000,30,4,2,incomplete\n"

    def load(self, facts):
        return review(StringIO(self.header + self.row), StringIO(",".join(FACTS) + "\n" + facts))[0]

    def test_valid(self):
        self.assertIn("等待", review(StringIO(self.header + self.row))[0])
        self.assertIn("退回 1040000", self.load("task_A,4,4,4,40000,1360000"))
        self.assertIn("补收 40000", self.load("task_A,4,30,5,40000,1360000"))
        self.assertIn("已平账", self.load("task_A,4,4.25,5,32000,296000"))
        self.assertIn("舍入", self.load("task_A,4,0.001,4,1,4"))
        self.assertEqual(review(StringIO(self.header)), [])

    def test_fail_closed(self):
        for facts in (
            "task_A,4,0,4,1,2\ntask_A,4,0,4,1,2",
            "task_B,4,0,4,1,2",
            "task_A,5,0,4,1,2",
            "task_A,4,,4,1,2",
            "task_A,4,30.1,4,1,2",
            "task_A,4,0,4.5,1,2",
            "task_A,4,0,4,NaN,2",
            "task_A,4,0,4,1,-1",
        ):
            with self.assertRaises(ValueError):
                self.load(facts)
        for text in ("", self.header + self.row * 2, "key,prompt\nprivate,private"):
            with self.assertRaises(ValueError):
                review(StringIO(text))
