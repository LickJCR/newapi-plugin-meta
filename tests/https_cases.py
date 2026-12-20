"""HTTP(S) and compatible native error fixtures for the stock task plugin engines."""

import copy
import json
from pathlib import Path

fixture = json.loads(Path(__file__).with_name("fixture.json").read_text())
seed = next(row for row in fixture["cases"] if row["name"] == "minimal submit state")
new = []


def case(name, h, args, out=None, err=None):
    hook, *path = h.split("/")
    t = dict(name=name, hook=hook, args=args)
    if path:
        t["path"] = path
    if err:
        t["expectedError"] = err
    else:
        t["expected"] = out
    new.append(t)


def intent(req, action):
    return dict(
        kind="submit", model=model, action=action, requestBody=req, originTaskIds=[]
    )


model = "muse-video-2.0"
org = seed["args"][0]
media = dict(video_url="https://media.example.org/media.MOV?expires=123456&v=5")
req = dict(model=model, prompt="Follow @Video1", duration=4, reference_videos=[media])
body = dict(req, ratio="16:9", resolution="720p")
ctx = dict(org, requestBody=body, originTasks=[])
state = dict(seed["expected"]["state"])
del state["inputSeconds"]
state.update(outputSeconds=4, httpsReserveSeconds=30)
pc = dict(taskId="video_123", state=state)
facts = dict(seconds=4, input_video_seconds=30)
for field in ("reference_videos", "previous_video"):
    x = dict(
        model=model,
        duration=4,
        prompt="Follow @Video1",
        **{field: [media] if field == "reference_videos" else media},
    )
    want = intent(
        dict(x, ratio="16:9", resolution="720p"),
        "video_edit" if field == "reference_videos" else "video_extension",
    )
    for hook in ("protocols/openai_video/decodeRequest", "native/createVideo"):
        case(
            hook + " " + field,
            hook,
            [dict(model=model, body=dict(kind="json", value=x))],
            want,
        )
    case(
        field + " reserve",
        "extractUsage",
        [dict(ctx, requestBody=want["requestBody"])],
        facts,
    )
case(
    "external video with raw query preserved, no duration claim",
    "buildSubmitRequest",
    [dict(ctx, requestBody=dict(body, input_video_seconds=4))],
    dict(
        method="POST",
        url="https://api.meta.ai/v1/videos",
        headers={
            "Authorization": "Bearer " + ctx["apiKey"],
            "Content-Type": "application/json",
        },
        body=body,
    ),
)
case(
    "persist reserve only",
    "parseSubmitResponse",
    [ctx, dict(body=dict(id="video_123", type="video", object="video", model=model))],
    dict(taskId="video_123", taskData=dict(seconds="4", size="1280x720"), state=state),
)
case(
    "multiple and continuation only one reserve",
    "extractUsage",
    [
        dict(
            ctx,
            requestBody=dict(body, reference_videos=[media] * 5, previous_video=media),
        )
    ],
    facts,
)
for n in (0, 1, 5, 29, 30):
    case(
        "claim does not set price " + str(n),
        "extractUsage",
        [dict(ctx, requestBody=dict(body, input_video_seconds=n))],
        facts,
    )
for n in (8, 26, 27):
    t = copy.deepcopy(org)
    t["originTasks"][0]["data"]["seconds"] = str(n)
    t["requestBody"] = dict(body, previous_video={"video_id": "task_V"})
    case(
        "known plus url " + str(n),
        "extractUsage",
        [t],
        facts,
        err="exceed 30" if n > 26 else None,
    )
for n, url in enumerate(
    [
        "ftp://example.org/a",
        "http://media.example.org:443/a",
        "http://user@media.example.org/a",
        "http://10.0.0.1/a",
        "http://[::1]/a",
        "http://foo.internal/a",
        "http://foo.local/a",
        "http://foo.example.org:8080/a",
        "http://host.example/a#b",
        "http://host.example/a\nb",
        "https://127.0.0.1/a",
        "https://foo.internal/a",
        "https://user@media.example.org/a",
        "https://media.example.org:4443/a",
        "https://host.example/a#b",
        "https://host.example/a\nb",
    ]
):
    case(
        "decline unsafe input " + str(n),
        "extractUsage",
        [dict(ctx, requestBody=dict(body, reference_videos=[dict(video_url=url)]))],
        err="HTTPS" if n > 0 else "data URL",
    )


for field,media_type,action in [
    ("reference_images","image","image_to_video"),
    ("reference_audios","audio","audio_to_video"),
    ("reference_videos","video","video_edit"),
    ("previous_video","video","video_extension"),
]:
    link="http://media.example.org:80/path/"+media_type+"?v=a%2Fb&x=1"
    ref={media_type+"_url":link}
    x=dict(model=model, duration=4, prompt="fixture", **{field:ref if field=="previous_video" else [ref]})
    normalized=dict(x,ratio="16:9",resolution="720p")
    for hook in ("protocols/openai_video/decodeRequest","native/createVideo"):
        case("http "+field+" "+hook,hook,[dict(model=model,body=dict(kind="json",value=x))],intent(normalized,action))
    payload=dict(ctx,requestBody=normalized)
    case("http "+field+" forwarded","buildSubmitRequest",[payload],dict(
        method="POST",url="https://api.meta.ai/v1/videos",
        headers={"Content-Type":"application/json","Authorization":"Bearer "+ctx["apiKey"]},body=normalized))
    case("http "+field+" usage","extractUsage",[payload],dict(seconds=4,input_video_seconds=30 if media_type=="video" else 0))
mixed=dict(body,reference_videos=[media,dict(video_url="http://media.example.org/test.mp4")],input_video_seconds=1)
case("HTTP and HTTPS share a single 30s reserve","extractUsage",[dict(ctx,requestBody=mixed)],facts)
case("HTTP uses the original completion state","parseSubmitResponse",[dict(ctx,requestBody=mixed),
    dict(body=dict(id="video_123", type="video", object="video", model=model))],
    dict(taskId="video_123", taskData=dict(seconds="4", size="1280x720"), state=state))

def result(u):
    return dict(id="video_123", status="completed", usage=u, seconds="4")


for n in (0, 4, 6, 8.125, 30):
    u = dict(input_video_seconds=n, output_video_seconds=4)
    case(
        "valid " + str(n),
        "extractUsageOnComplete",
        [pc, {"status": "SUCCESS"}, result(u)],
        dict(seconds=4, input_video_seconds=n),
    )
for i, usage in enumerate(
    [
        None,
        {},
        dict(output_video_seconds=4),
        dict(input_video_seconds=5),
        dict(input_video_seconds=31, output_video_seconds=5),
        dict(input_video_seconds="-1", output_video_seconds=4),
        dict(input_video_seconds=True, output_video_seconds=4),
        dict(input_video_seconds=6, output_video_seconds=0),
    ]
):
    case(
        "unsettled " + str(i),
        "extractUsageOnComplete",
        [pc, {"status": "SUCCESS"}, result(usage)],
        {},
    )
for n in (0, 1, 2):
    st = dict(state, usageRechecks=n) if n > 0 else state
    case(
        "pending usage " + str(n),
        "parseTaskResult",
        [dict(pc, state=st), result({})],
        dict(status="IN_PROGRESS", state=dict(st, usageRechecks=n + 1))
        if n < 2
        else dict(status="SUCCESS", state=dict(st, usageReview="incomplete")),
    )
    case(
        "valid repeated poll " + str(n),
        "parseTaskResult",
        [
            dict(pc, state=st),
            result(dict(output_video_seconds=4, input_video_seconds=6)),
        ],
        dict(status="SUCCESS"),
    )
case(
    "failed refund remains with host",
    "extractUsageOnComplete",
    [
        pc,
        dict(status="FAILURE"),
        result(dict(output_video_seconds=4, input_video_seconds=6)),
    ],
    {},
)
common = dict(task_id="task_ABC", created_at=1700000000)
creation = dict(
    id="task_ABC",
    object="video",
    type="video",
    model=model,
    created_at=1700000000,
    seconds="4",
    size="1280x720",
)
for st in ("SUBMITTED", "QUEUED", "IN_PROGRESS"):
    case(
        "native " + st,
        "native/showVideo",
        [{}, dict(common, status=st, data=dict(seconds="4", size="1280x720"))],
        dict(creation, status="in_progress" if st == "IN_PROGRESS" else "queued"),
    )
usage = dict(input_video_seconds=6, output_video_seconds=4)
done = dict(
    common,
    status="SUCCESS",
    finished_at=1700000030,
    data=dict(
        seconds="4",
        size="1280x720",
        model=model,
        id="task_ABC",
        prompt="Wave",
        data={"url": "https://upstream.example.org/private"},
        usage=usage,
    ),
)
expected = dict(
    creation,
    status="completed",
    completed_at=1700000030,
    prompt="Wave",
    usage=usage,
    data=dict(url="/v1/videos/task_ABC/content"),
)
case("no artifact from host", "native/showVideo", [{}, done], expected)
case(
    "derive authenticated download",
    "native/showVideo",
    [
        dict(
            artifacts=dict(
                video=dict(
                    url="https://proxy.example.org/v1/tasks/task_ABC/artifacts/video/content?secret=sensitive"
                )
            )
        ),
        done,
    ],
    dict(
        expected, data=dict(url="https://proxy.example.org/v1/videos/task_ABC/content")
    ),
)
case(
    "foreign artifact omitted",
    "native/showVideo",
    [
        dict(
            artifacts=dict(
                video=dict(
                    url="https://proxy.example.org/v1/tasks/task_OTHER/artifacts/video/content?value=bad"
                )
            )
        ),
        done,
    ],
    expected,
)
for code, r in [("content_policy_violation", False), ("server_error", True)]:
    br = dict(rule="known_entity", content_type="known_character")
    e = dict(
        code=code,
        message="Video generation failed" if r else "Video blocked by content policy",
        retryable=r,
    )
    detail = dict(
        code=code,
        message="untrusted",
        retryable=r,
        block_reasons=[
            dict(br, debug="untrusted"),
            dict(rule="bogus", content_type="https://x.invalid"),
        ],
    )
    if not r:
        e["block_reasons"] = [br]
    case(
        "failed " + code,
        "protocols/openai_video/render",
        [
            {},
            dict(
                common,
                status="FAILURE",
                fail_reason=code,
                data=dict(error=detail, seconds="4"),
            ),
        ],
        dict(type="video", error=e, seconds="4"),
    )

case(
    "redirect content on a supporting host",
    "native/redirectVideo",
    [{}, done],
    dict(__status=307, __headers={"Location": "/v1/videos/task_ABC/content"}),
)
case(
    "protect file download",
    "native/redirectVideo",
    [{}, dict(done, data=dict(media="video"))],
    err="artifact_not_found",
)
case(
    "deny failed download",
    "native/redirectVideo",
    [{}, dict(done, status="FAILURE")],
    err="artifact_not_found",
)
case(
    "no HTTP credentials",
    "native/error",
    [
        dict(path="/muse/v1/videos"),
        dict(
            httpStatus=400,
            upstream=dict(code="invalid_request"),
            message="private",
            retryable=False,
        ),
    ],
    dict(
        error=dict(
            code="invalid_request",
            message="Invalid request. Check the parameters and inputs.",
            retryable=False,
        )
    ),
)
case(
    "reject control character",
    "extractUsage",
    [
        dict(
            ctx,
            requestBody=dict(
                body,
                reference_videos=[
                    dict(video_url="https://media.example.org/a" + chr(0) + "b")
                ],
            ),
        )
    ],
    err="HTTPS",
)
case(
    "no prompt or signed URL from foreign snapshot",
    "protocols/openai_video/render",
    [{}, dict(done, data=dict(done["data"], id="video_other"))],
    dict(
        type="video",
        seconds="4",
        size="1280x720",
        usage=usage,
        data=dict(url="/v1/videos/task_ABC/content"),
    ),
)
for label,status,message,code,public,retry in (
    ("nested",400,'{"error":{"code":"content_policy_violation","message":"private"}}',
     "content_policy_violation","Video blocked by content policy",False),
    ("top",422,'{"code":"invalid_parameter","trace":"private"}',
     "invalid_request","Request validation failed. Check the parameters and inputs.",False),
    ("unknown",400,'{"error":{"code":"private","message":"private"}}',
     "invalid_request","Invalid request. Check the parameters and inputs.",False),
    ("broken",400,'{"error":{"message":"private"',
     "invalid_request","Invalid request. Check the parameters and inputs.",False),
    ("limited",429,'{"code":"content_policy_violation","message":"private"}',
     "rate_limit_exceeded","Too many requests",True),
    ("server",503,"private","service_unavailable","Service temporarily unavailable",True),
):
    case("portable error "+label, "native/error", [
        dict(path="/muse/v1/videos"),
        dict(httpStatus=status,code=code if retry else "invalid_request",message=message,retryable=retry),
    ],dict(error=dict(code=code,message=public,retryable=retry)))

bill = "Meta 上游计费校验未通过，请联系站点管理员检查 Meta 团队账单。请勿重复提交。"
for status, code, message, retry in (
    (401, "authentication_error", "Authentication failed", False),
    (402, "billing_not_configured", bill, False),
    (403, "permission_denied", "Access denied", False),
    (404, "not_found", "Resource not found", False),
    (405, "method_not_allowed", "Method not allowed", False),
    (408, "request_timeout", "Request timed out. Check for an existing task before resubmitting.", True),
    (409, "request_conflict", "Request conflict", False),
    (410, "resource_expired", "Resource expired", False),
    (413, "payload_too_large", "Request exceeds the allowed size", False),
    (415, "unsupported_media_type", "Unsupported media type", False),
    (418, "request_rejected", "Request rejected", False),
    (429, "rate_limit_exceeded", "Too many requests", True),
    (500, "server_error", "Upstream service error", True),
    (502, "bad_gateway", "Invalid response from the upstream service", True),
    (503, "service_unavailable", "Service temporarily unavailable", True),
    (504, "gateway_timeout", "Gateway timed out. Check for an existing task before resubmitting.", True),
):
    err = dict(code=code, message=message, retryable=retry)
    if status == 402:
        err["type"] = "billing_error"
    cause = dict(httpStatus=status, code="invalid_request", retryable=not retry,
                 message='{"error":{"code":"invalid_request","message":"private"}}',
                 upstream=dict(code="invalid_value", status=400))
    case(f"status wins {status}", "native/error", [dict(path="/muse/v1/videos"), cause], dict(error=err))
for suffix in ("check", "files"):
    case("sanitized " + suffix, "native/error", [dict(path="/muse/v1/"+suffix),
         dict(httpStatus=402, message="private-upstream-billing-message")],
         dict(code="billing_not_configured", status_code=402, message=bill))
case("scoped 404", "native/error", [dict(path="/muse/v1/videos/task_ABC", method="GET"),
    dict(httpStatus=404, message="private")],
    dict(error=dict(code="task_not_found", message="Task not found",retryable=False)))
case("model unavailable", "native/error", [dict(path="/muse/v1/videos"),
    dict(httpStatus=404, message='{"error":{"code":"model_not_found","message":"private"}}')],
    dict(error=dict(code="model_not_found",message="Model not found or unavailable",retryable=False)))
case("async billing", "protocols/openai_video/render", [{},dict(common,status="FAILURE",
    data=dict(error=dict(type="billing_error",message="private",retryable=True)))],
    dict(type="video",error=dict(code="billing_not_configured",message=bill,retryable=False)))
print(json.dumps(dict(cases=new)))
