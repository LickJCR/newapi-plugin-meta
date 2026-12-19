"""No live calls. Confirm that the client sends official keys and uses site downloads."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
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
    def test_invalid_external_link(self):
        for value in ("http://media.example.org/x", "https://127.0.0.1/x",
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
