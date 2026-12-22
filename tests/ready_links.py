"""Disposable rc.53 only. Verify cold and versioned URLs with the same two keys."""

import os
import tempfile
import time
from pathlib import Path

from full_e2e import Customer, ROOT, original_or_ready_link


def check_url_contract():
    host = "main.example.com"
    path = "/v1/videos/task_sample"
    base = "https://" + host + path + "/content"
    hint = "?mvplay=" + "f" * 64 + "&mvlink=1"
    for suffix in ("", hint):
        assert original_or_ready_link(base + suffix, host, path) == path + "/content" + suffix
    for bad in (
        base.replace(host, "other.example.com"), base.replace("sample", "other"),
        base.replace("https:", "http:"), base + hint[:-1] + "0", base + hint + "&extra=1",
        base + "?mvplay=short&mvlink=1", base + hint + "#extra",
    ):
        try:
            original_or_ready_link(bad, host, path)
        except AssertionError:
            continue
        raise AssertionError("unexpected link accepted")


def run(q):
    q.create()
    q.install()
    uid, first, second = q.issue()
    q.mode(uid, "token")
    sample = (ROOT / "tests/samples/sample.mp4").read_bytes()
    for key, other in ((first, second), (second, first)):
        path = q.generate(key)
        for main, host in ((True, q.main), (False, q.compat)):
            url = q.request(path, key, main=main)["data"]["url"]
            endpoint = original_or_ready_link(url, host, path)
            assert q.request(endpoint, key, main=main) == sample
        # Encoding may finish between the two ordinary reads above. Wait for
        # the actual link, never submit another job to obtain a different URL.
        for _ in range(45):
            url = q.request(path, key)["data"]["url"]
            if "?" in original_or_ready_link(url, q.compat, path):
                break
            time.sleep(1)
        else:
            raise AssertionError("versioned playback link did not appear")
        for main, host in ((True, q.main), (False, q.compat)):
            url = q.request(path, key, main=main)["data"]["url"]
            endpoint = original_or_ready_link(url, host, path)
            assert "?" in endpoint
            assert q.request(endpoint, key, main=main) == sample
            headers, body = q.request(endpoint, key, main=main, status=206, byte_range="bytes=0-1")
            assert body == sample[:2] and headers.get("Content-Range") == f"bytes 0-1/{len(sample)}"
            q.request(endpoint, other, main=main, status=404)
        print("PASS both hosts, hinted original, byte range and cross-key denial", flush=True)


if __name__ == "__main__":
    if not __debug__ or os.getenv("QA_SIMULATOR") != "isolated":
        raise SystemExit("Use QA_SIMULATOR=isolated python3 -B tests/ready_links.py")
    check_url_contract()
    with tempfile.TemporaryDirectory(prefix="meta-hints-") as folder:
        site = Customer(Path(folder) / "customer")
        try:
            run(site)
        finally:
            site.cleanup()
