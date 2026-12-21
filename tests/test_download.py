"""Offline wire fixtures. No credentials or network required."""
import hashlib
import http.client
import io
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"deploy/full"), str(ROOT/"scripts")]
from check_download import Fault, consume, interval
from manage import download_receipts, preview_receipts


class Wire:
    def __init__(self, data):
        self.data = data

    def makefile(self, *args):
        return io.BytesIO(self.data)


def reply(headers, body, status=200):
    wire = f"HTTP/1.1 {status} response\r\n{headers}\r\n\r\n".encode()+body
    response = http.client.HTTPResponse(Wire(wire))
    response.begin()
    return response


class Downloads(unittest.TestCase):
    def test_probe_only(self):
        from unittest.mock import patch
        from check_download import probe_pair
        with patch("check_download.fetch", return_value=True) as f:
            self.assertTrue(probe_pair("main.test", None, {}, {"key":"other"}, "test"))
            self.assertEqual([v.args[5] for v in f.call_args_list], ["probe","probe","cross_key"])
            self.assertEqual([v.kwargs["wrong"] for v in f.call_args_list], [None, None, "other"])
            self.assertTrue(all(v.kwargs["span"] == (0,1) for v in f.call_args_list))
            f.reset_mock()
            f.return_value=False
            self.assertFalse(probe_pair("main.test",None,{},{"key":"other"},"test"))
            self.assertEqual(f.call_count, 1)

    def test_partial_read(self):
        r = reply("Content-Length: 5968103", b"0"*131072)
        digest = hashlib.sha256()
        row = {}
        with self.assertRaisesRegex(Fault, "short_body"):
            consume(r, interval(200, r.headers, None, 5968103), row, digest)
        self.assertEqual(row["received"], 131072)

    def test_resume(self):
        digest = hashlib.sha256()
        for i in (0, 2):
            r = reply(f"Content-Range: bytes {i}-{i+1}/4\r\nContent-Length: 2",
                      b"abcd"[i:i+2], 206)
            consume(r, interval(206, r.headers, (i,i+1), 4), {}, digest)
        self.assertEqual(digest.digest(), hashlib.sha256(b"abcd").digest())

    def test_bad_size_range_and_chunk(self):
        for header, reason in [("Content-Length: 3", "declared_length"),
                               ("Content-Length: 2\r\nContent-Length: 2", "declared_length"),
                               ("Content-Length: 2\r\nTransfer-Encoding: chunked","framing"),
                               ("Content-Range: bytes 2-3/8","range")]:
            r = reply("Content-Range: bytes 0-1/8\r\n"+header, b"ab", 206)
            with self.assertRaisesRegex(Fault, reason):
                interval(206, r.headers, (0,1), 8)
        for data,reason in [(b"2\r\nab\r\n", "short_body"), (b"3\r\nabc\r\n0\r\n\r\n","oversize")]:
            r=reply("Transfer-Encoding: chunked", data)
            with self.assertRaisesRegex(Fault, reason):
                consume(r, 2, {}, hashlib.sha256())

    def test_join_requires_public_completion(self):
        ident = "0"*32
        entry = dict(id=ident,status=206,written=2,expected=2,result="probe_range_satisfied")
        stats={"downloads":{"recent":[entry]}}
        row = dict(logger="http.log.access.preview_main",download_id=ident,transfer="1",status=206,size=1,ignored="hidden")
        lines=json.dumps(row)
        download_receipts(lines, "main", stats)
        self.assertEqual(entry["edge_result"],"edge_mismatch")
        self.assertEqual(preview_receipts(lines, "main")["responses"],0)
        row["size"]=2
        download_receipts(json.dumps(row), "main", stats)
        self.assertEqual(entry["edge_result"],"probe_sent")
        row.update(logger="http.log.access.meta_download_bridge",method="GET",status=200,size=10240)
        download_receipts(json.dumps(row), "bridge", stats)
        self.assertEqual(entry["bridge_bytes"],10240)
        self.assertNotIn("hidden",json.dumps(stats))
