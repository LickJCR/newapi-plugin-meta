"""Only against the private network and mock checked by qa.py. No external URLs are fetched."""

from qa import ROOT, M, V, URL, creds, gateway, json, requests, sql, time

assert sql("SELECT version FROM task_plugins WHERE active AND enabled") == V
assert sql("SELECT base_url FROM channels WHERE status=1") == "https://api.meta.ai"
assert (
    sql("SELECT count(*) FROM tasks WHERE status NOT IN ('SUCCESS','FAILURE')") == "0"
)
old = ":v1.0.0-rc.47@" in gateway["Config"]["Image"]
http = requests.Session()
http.trust_env = False
native = "/muse/v1/videos"
standard = "/v1/videos"
clip = {"video_url": "https://media.example.org/clip.mp4?a=1&sig=A%2B%2F%3D"}
asset = (ROOT / "tests/samples/sample.mp4").read_bytes()
hold = ROOT / "state-meta/hold-external"


def call(path, payload=None, who="token", ok=(200,)):
    r = http.request(
        "POST" if payload else "GET",
        URL + path,
        headers={"Host": "qa.test", "Authorization": "Bearer sk-" + creds[who]},
        timeout=30,
        json=payload,
        allow_redirects=False,
    )
    assert r.status_code in ok, (path, r.status_code, r.text[:180])
    for marker in (
        creds[who],
        "private-upstream-message",
        "fixture-ui-meta-13",
        "meta.test",
        "access=",
    ):
        assert marker.encode() not in r.content
    return r


def body(name, **extra):
    return dict(model=M, prompt="https-" + name, duration=4, **extra)


def balances():
    return tuple(
        map(
            int,
            sql(
                "SELECT -quota,used_quota,(SELECT -remain_quota FROM tokens WHERE name='primary'),"
                "(SELECT used_quota FROM tokens WHERE name='primary'),"
                "(SELECT used_quota FROM channels WHERE id=1) FROM users WHERE id=1"
            ).split("|"),
        )
    )


def assert_change(expected):
    for _ in range(25):
        changes = tuple(x - y for x, y in zip(balances(), start))
        if changes == (expected,) * 5:
            return
        time.sleep(1)
    raise AssertionError((changes, expected))


start = balances()
for path in (standard, native):
    call(path, body("edit", reference_videos=[clip]), "t2", (403,))
    call(
        path,
        body("edit", previous_video={"video_url": "http://media.example.org:443/no"}),
        ok=(400,),
    )
    call(
        path,
        body("edit", previous_video=clip, usage={"input_video_seconds": 1}),
        ok=(400,),
    )
    rejected = call(path, body("rejected", previous_video=clip), ok=(400,)).json()
    if path == native:
        assert isinstance(rejected["error"]["retryable"], bool), rejected
assert_change(0)
print("PASS invalid input, no credit and submit rejection without charge")
# precharge is (30+4)*40000 for each, independent of clip count or declared seconds
jobs = {}
hold.touch(exist_ok=False)
try:
    cases = [
        ("edit", standard, 8, dict(reference_videos=[clip])),
        ("signed", native, 8, dict(previous_video=clip)),
        (
            "multi",
            native,
            16,
            dict(
                reference_videos=[clip, clip],
                previous_video=clip,
                input_video_seconds=1,
            ),
        ),
        ("high", standard, 35, dict(previous_video=clip)),
        ("fraction", standard, 9.25, dict(previous_video=clip)),
        ("boundary", native, 34, dict(previous_video=clip)),
        ("late", standard, 8, dict(reference_videos=[clip])),
        ("invalid", native, 34, dict(previous_video=clip)),
        ("missing", standard, 34, dict(previous_video=clip)),
        ("policy", native, 0, dict(previous_video=clip)),
    ]
    for mode, path, total, kw in cases:
        created = call(path, body(mode, **kw)).json()
        assert (
            created["status"] == "queued"
            and created["model"] == M
            and created["object"] == "video"
        )
        if path == native:
            assert (
                created["type"] == "video"
                and created["seconds"] == "4"
                and created["size"] == "1280x720"
            ), created
        tid = created["id"]
        assert tid.startswith("task_") and tid not in jobs
        jobs[tid] = (mode, path, int(total * 40000))
    assert_change(1360000 * len(jobs))
    print("PASS HTTPS reservations and native creation response", len(jobs))
finally:
    hold.unlink(missing_ok=True)

for _ in range(120):
    if (
        sql("SELECT count(*) FROM tasks WHERE status NOT IN ('SUCCESS','FAILURE')")
        == "0"
    ):
        break
    time.sleep(2)
else:
    raise AssertionError("HTTPS task timeout")
net = sum(x[2] for x in jobs.values())
assert_change(net)
logs = call("/api/log/token").json()["data"]
for tid, (mode, path, expected) in jobs.items():
    record = sql(
        "SELECT quota,private_data::jsonb->'plugin_state' FROM tasks WHERE task_id='"
        + tid
        + "'"
    )
    amount, state = record.split("|")
    state = json.loads(state)
    assert (
        int(amount) == expected
        and state["httpsReserveSeconds"] == 30
        and "inputSeconds" not in state
    ), mode
    if mode in ("invalid", "missing"):
        assert state.get("usageReview") == "incomplete" and state["usageRechecks"] == 2
    else:
        assert "usageReview" not in state
    if mode == "late":
        assert state.get("usageRechecks") == 1
    charges = []
    for log in logs:
        extra = log["other"] or "{}"
        if isinstance(extra, str):
            extra = json.loads(extra)
        if extra.get("task_id") == tid and log["type"] in (2, 6):
            charges.append(log["quota"] if log["type"] == 2 else -log["quota"])
    assert sorted(charges) == sorted(
        [1360000] + ([expected - 1360000] if expected != 1360000 else [])
    ), (mode, charges)
    for endpoint in (standard, native):
        resource = endpoint + "/" + tid
        r = call(resource).json()
        assert (
            r["id"] == tid
            and r["type"] == r["object"] == "video"
            and r["seconds"] == "4"
        ), (mode, r)
        call(resource, who="t2", ok=(403, 404))
        if mode == "policy":
            assert (
                r["status"] == "failed"
                and r["error"]["retryable"] is False
                and "data" not in r
            )
            assert r["error"]["block_reasons"] == [
                {"rule": "known_entity", "content_type": "known_character"}
            ]
        else:
            assert r["status"] == "completed"
            assert (
                r["data"]["url"] == standard + "/" + tid + "/content"
                or r["data"]["url"]
                == "https://qa.test" + standard + "/" + tid + "/content"
            )
            assert r["prompt"] == "https-" + mode, r.keys()
    print("PASS HTTPS", mode, "precharge", 1360000, "net", amount, "charges", charges)
tid = next(t for t, job in jobs.items() if job[0] == "signed")
content = standard + "/" + tid + "/content"
assert call(content).content == asset
call(content, who="t2", ok=(403, 404))
if not old:
    location = call(native + "/" + tid + "/content", ok=(307,)).headers["Location"]
    assert location == content
    call(native + "/" + tid + "/content", who="t2", ok=(403, 404))
for _ in range(4):
    assert call(native + "/" + tid).json()["id"] == tid
assert_change(net)
print(
    "PASS repeated lookups, protected download, foreign-user denial, exact ledger", net
)
