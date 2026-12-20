"""Verify one existing, owned video on both trusted HTTPS origins. Read only."""

import argparse
import hashlib
import os
import re

import requests


def check(host, task, token):
    url = f"https://{host}/v1/videos/{task}/content"
    with requests.Session() as session:
        session.trust_env = False

        def get(status, interval=None, *, method="GET", auth=True, validator=None):
            headers = {"Accept-Encoding": "identity"}
            if auth:
                headers["Authorization"] = "Bearer " + token
            if interval:
                headers["Range"] = "bytes=" + interval
            if validator:
                headers["If-Range"] = validator
            r = session.request(method, url, headers=headers, allow_redirects=False,
                                stream=True, timeout=(10, 90))
            if r.status_code != status:
                r.close()
                raise AssertionError((host, method, interval, status, r.status_code))
            return r

        with get(401, "0-1", auth=False) as denied:
            assert "Content-Range" not in denied.headers
        with get(200, method="HEAD") as head:
            size = int(head.headers["Content-Length"])
            assert head.headers["Accept-Ranges"] == "bytes" and size >= 512 and not head.content

        def span(response, first, last):
            assert response.headers["Content-Range"] == f"bytes {first}-{last}/{size}"
            assert int(response.headers["Content-Length"]) == last - first + 1
            assert response.headers["Accept-Ranges"] == "bytes"
            assert "no-store" in response.headers["Cache-Control"]

        # Close a real HTTP stream early. Keep only small reference slices and a digest.
        cut = min(size // 3, 512 * 1024)
        with get(200) as full:
            first = full.raw.read(cut)
            assert len(first) == cut
        resumed = hashlib.sha256(first)
        with get(206, f"{cut}-") as rest:
            span(rest, cut, size - 1)
            for block in rest.iter_content(65536):
                resumed.update(block)
        with get(206, "0-1") as probe:
            span(probe, 0, 1)
            assert probe.content == first[:2]
        with get(206, "64-191") as middle:
            span(middle, 64, 191)
            prefix = middle.content
        with get(206, "-128") as tail:
            span(tail, size - 128, size - 1)
            suffix = tail.content
        with get(416, f"{size}-") as outside:
            assert outside.headers["Content-Range"] == f"bytes */{size}"
        original = hashlib.sha256()
        with get(200, "64-191", validator='"expired-test-validator"') as changed:
            total, end = 0, b""
            for block in changed.iter_content(65536):
                if not total:
                    assert block[64:192] == prefix
                total += len(block)
                end = (end + block)[-128:]
                original.update(block)
            assert total == size and suffix == end and resumed.digest() == original.digest()
        print("PASS", host, "HEAD, 401, 206, 416, stale If-Range, interrupted + resumed",
              size, "bytes; SHA-256", resumed.hexdigest())
        return resumed.digest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("primary")
    parser.add_argument("compat")
    parser.add_argument("task")
    args = parser.parse_args()
    origins = (args.primary, args.compat)
    if (not __debug__ or args.primary == args.compat
            or not all(re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,63}", h) for h in origins)
            or not re.fullmatch(r"task_[A-Za-z0-9_-]{1,180}", args.task)):
        parser.error("Use two distinct trusted DNS names, a task ID and normal Python assertions")
    try:
        results = [check(h, args.task, os.environ["NEW_API_TOKEN"]) for h in origins]
    except requests.RequestException as exc:
        raise SystemExit("Transport error: " + type(exc).__name__) from None
    assert results[0] == results[1], "Different video bytes across domains"
