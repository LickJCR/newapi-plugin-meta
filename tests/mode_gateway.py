"""Exercise native activation, pricing, rollback and actual stock forwarding offline."""

import hashlib
import os
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from image_gateway import IMAGES, KEY, ROOT, STOCK, ImageGateway, custom_host

VERSION = "2.3.10"
PATH = "plugin/task/" + KEY


def state(q):
    snap = q.compose(
        "exec",
        "-T",
        "db",
        "psql",
        "-Umuse",
        "-dmuse",
        "-AXqt",
        "-c",
        """
    SELECT id,md5(key),models,setting,settings,status FROM channels ORDER BY id;
    SELECT id,md5(key),model_limits FROM tokens ORDER BY id;
    SELECT key,md5(value) FROM options WHERE key LIKE 'billing_setting.%' OR key='ModelPrice' ORDER BY key;
    SELECT task_id,status,quota FROM tasks ORDER BY task_id;""",
    )
    return hashlib.sha256(snap.encode()).digest()


def switch(c, selected, custom, expected):
    source = (ROOT / "plugin.js").read_text()
    if custom:
        source = custom_host(source, selected)
    else:
        source = source.replace(
            'const RUN_MODE = "auto";', f'const RUN_MODE = "{selected}";'
        )
    version = VERSION if selected == "auto" else VERSION + "-" + selected + ".1"
    before = c.plugin()
    assert not before["in_flight_count"]
    digest = hashlib.sha256(source.encode()).hexdigest()
    versions = c.api("GET", PATH + "/versions")
    if not any(x["source_hash"] == digest for x in versions):
        result = c.api(
            "POST", "plugin/task", {"source": source, "sourceSha256": digest}
        )
        assert not result["plugin"]["active"] and result["meta"]["version"] == version
    assert c.plugin()["source_hash"] == before["source_hash"]
    result = c.api("POST", PATH + "/activate", {"version": version})
    p = c.plugin()
    assert (
        p["source_hash"] == digest
        and p["runtime_status"] == "registered"
        and not p.get("skipped_routes")
    )
    actual = (
        "provider"
        if p["meta"].get("relay")
        else "images"
        if len(p["meta"]["models"]) == 3
        else "video"
    )
    assert actual == expected
    issues = sorted(i["reason"] for i in (result or {}).get("pricing_issues") or [])
    print("PASS", selected, "=>", actual, "price warnings", issues)
    return issues


def trial(q, v):
    custom = v == "custom"
    initial = "provider" if v == "53" else "images"
    q.stock = STOCK["51" if custom else v]
    q.create()
    q.provision_images(False, custom=custom)
    q.error_routes()
    q.images()
    q.videos()
    q.refund()
    with closing(q.admin()) as c:
        c.login(q.auth)
        before = state(q)
        if v == "53":
            assert not switch(c, "provider", False, "provider")
        if custom:
            switch(c, "auto", True, "video")
        switch(c, "video", custom, "video")
        issues = switch(c, "images", custom, "images")
        assert before == state(q)
        assert issues == (["unconfigured"] * 2 if v == "53" else [])
        print("PASS retained channel, credentials, token, pricing and previous tasks")

        def entry(name):
            row = c.api("GET", "option/model_pricing?model=" + name)["entries"][0]
            assert row["model_name"] == name
            return row

        def restore(prices):
            import time

            patch = [
                {"model_name": n, "expected_version": entry(n)["version"], "pricing": p}
                for n, p in prices.items()
            ]
            c.api("PATCH", "option/model_pricing", {"changes": patch})
            time.sleep(7)

        if v == "53":
            old = {n: entry(n)["configured"] for n in IMAGES}
            for n in IMAGES:
                bal = q.balance()
                status, resp = q.post(
                    "/v1/images/generations",
                    {"model": n, "prompt": "qa-image-task-partial", "n": 2},
                )
                assert status == 400 and resp["error"]["code"] == "model_price_error"
                q.assert_cost(bal, 0)
            print("PASS incompatible prices failed closed, no debit")
            restore(
                {
                    n: {
                        **p,
                        "billing_setting.plugin_billing_expr": {
                            KEY: 'tier("image", u("image_count") * 0.01)'
                        },
                    }
                    for n, p in old.items()
                }
            )
        q.tasks = True
        q.images()
        before = state(q)
        issues = switch(c, "images" if custom else "auto", custom, initial)
        assert before == state(q)
        if v == "53":
            assert issues == ["stale"] * 2
            restore(old)
            assert all(entry(n)["configured"] == p for n, p in old.items())
            assert not switch(c, "auto", False, initial)
            q.tasks = False
        q.images()
        print("PASS", v, "rollback and billing match on all six counters")


if __name__ == "__main__":
    assert os.environ.get("QA_SIMULATOR") == "isolated" and __debug__
    assert sys.argv[1] in ("47", "53", "custom")
    with tempfile.TemporaryDirectory(prefix="mode-qa-") as tmp:
        q = ImageGateway(Path(tmp) / "customer")
        try:
            trial(q, sys.argv[1])
        finally:
            q.cleanup()
