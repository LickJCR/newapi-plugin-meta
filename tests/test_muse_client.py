"""No live calls. Confirm that the client sends official keys and uses site downloads."""
import contextlib
import importlib.util
import io
import os
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "muse", Path(__file__).resolve().parents[1] / "scripts/muse.py"
)
muse = importlib.util.module_from_spec(spec)
spec.loader.exec_module(muse)
link = "https://media.example.org:443/clip.mp4?sig=A%2B%2F%3D&quality=1"
env = {"NEW_API_BASE_URL": "https://gateway.example.org", "NEW_API_TOKEN": "mock"}


class Client(unittest.TestCase):
    @staticmethod
    def video(body, status=206, span=None, length=None):
        r = io.BytesIO(body)
        r.status = status
        r.headers = Message()
        r.headers["Content-Type"] = "video/mp4"
        r.headers["Content-Length"] = str(len(body) if length is None else length)
        if span:
            r.headers["Content-Range"] = span
        return r

    @patch.dict(os.environ, env)
    @patch.object(muse, "build_opener")
    def test_resume_verified_overlap_get_only(self, opener):
        raw = b"abcdefghi" * 20000
        offset = 112000
        first = offset - 65536
        with TemporaryDirectory() as folder:
            dest = Path(folder) / "partial.mp4"
            dest.write_bytes(raw[:offset])
            opener.return_value.open.side_effect = [
                io.BytesIO(b'{"status":"completed"}'),
                self.video(raw[first:], span=f"bytes {first}-{len(raw)-1}/{len(raw)}"),
            ]
            args = ["muse.py", "get", "--id", "task_example", "--out", str(dest), "--resume"]
            with patch("sys.argv", args), contextlib.redirect_stdout(io.StringIO()):
                muse.run()
            calls = [entry.args[0] for entry in opener.return_value.open.call_args_list]
            self.assertEqual([req.get_method() for req in calls], ["GET", "GET"])
            self.assertEqual(calls[-1].get_header("Range"), f"bytes={first}-")
            self.assertEqual(dest.read_bytes(), raw)

    def test_resume_refuses_unsafe_append(self):
        with TemporaryDirectory() as folder:
            dest = Path(folder) / "partial.mp4"
            dest.write_bytes(b"abc")
            for r in (self.video(b"abcdef", 200), self.video(b"abcdef"),
                      self.video(b"ABCdef", span="bytes 0-5/6"),
                      self.video(b"bcdef", span="bytes 1-5/6"),
                      self.video(b"abcde", span="bytes 0-4/6"),
                      self.video(b"abcdef", span="bytes 0-5/6", length=7)):
                with self.assertRaises(SystemExit):
                    muse.save_video(r, dest, 3)
                self.assertEqual(dest.read_bytes(), b"abc")

    def test_drop_then_resume_and_already_complete(self):
        with TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            dest = Path(folder) / "partial.mp4"
            with self.assertRaises(SystemExit):
                muse.save_video(self.video(b"abc", 200, length=6), dest)
            self.assertEqual(dest.read_bytes(), b"abc")
            for offset in (3, 6):
                muse.save_video(self.video(b"abcdef", span="bytes 0-5/6"), dest, offset)
                self.assertEqual(dest.read_bytes(), b"abcdef")

    @patch.object(muse, "api")
    def test_resume_cannot_create(self, api):
        with patch("sys.argv", ["muse.py", "create", "--resume"]), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            muse.run()
        api.assert_not_called()

    def test_http_media_preserves_url(self):
        for value in ["http://media.example.org/clip?a=1&b=%2F", "HTTP://media.example.org:80/x", "https://media.example.org:443/x"]:
            self.assertEqual(muse.public_media(value),value)
            self.assertEqual(muse.clip(value),{"video_url":value})

    def test_invalid_external_link(self):
        for value in ("http://media.example.org:443/x","http://host.local/x","http://127.0.0.1/x","http://user@a.test/x","ftp://media.example.org/x", "https://127.0.0.1/x",
                      "https://test.local/x", "https://media.example.org:9000/x",
                      "https://media.example.org:bad/x", "https://user@media.example.org/x",
                      link + "#page", link + "\n", link + "\\", "https://media.example.org/"):
            with self.subTest(value=value), self.assertRaises(SystemExit):
                muse.clip(value)

    def test_internal_reference(self):
        self.assertEqual(muse.clip("task_example"), {"video_id": "task_example"})

    @patch.dict(os.environ, env)
    def test_creation_and_download(self):
        for option, endpoint, args in [
            ("--edit", "/v1/videos", []), ("--previous", "/muse/v1/videos", ["--meta"])
        ]:
            with self.subTest(option=option), patch.object(muse, "api") as api:
                api.side_effect = [{"id": "task_example"}, {
                    "status": "completed",
                    "usage": {"input_video_seconds": 4, "output_video_seconds": 4},
                    "data": {"url": "https://outside.example.org/do-not-use"}
                }, None]
                argv = ["muse.py", "create", *args, option, link]
                with patch("sys.argv", argv), contextlib.redirect_stdout(io.StringIO()):
                    muse.run()
                self.assertEqual(api.call_count, 3)
                submit, check, download = api.call_args_list
                path, request = submit.args
                self.assertEqual(path, endpoint)
                self.assertNotIn("input_video_seconds", request)
                if option == "--edit":
                    self.assertEqual(request["reference_videos"], [{"video_url": link}])
                else:
                    self.assertEqual(request["previous_video"], {"video_url": link})
                self.assertEqual(check.args, (endpoint + "/task_example",))
                self.assertEqual(download.args, ("/v1/videos/task_example/content",))
