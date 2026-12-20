"""Generate offline fixtures for the task-image path using the official Go plugin host."""

import json

cases = []
decode = "protocols/openai_image/decodeRequest"
render = "protocols/openai_image/render"
base = "https://api.meta.ai"
image = "http://images.example.org/a.png?k=1&sig=a%2Fb%3D"
usage = dict(input_tokens=8, output_tokens=10, total_tokens=18)


def case(label, method, args, result):
    hook, *path = method.split("/")
    row = dict(name=model + " " + label, hook=hook, args=args)
    if path:
        row["path"] = path
    row["expectedError" if isinstance(result, str) else "expected"] = result
    cases.append(row)


def request(body, op="generate"):
    return dict(operation=op, model=model, body=dict(kind="json", value=body))


def job(fields, action="image_generation"):
    return dict(kind="submit", action=action, model=model, requestBody=fields)


for model in ("muse-image-1.0", "muse-image-2.0"):
    v2 = model.endswith("2.0")
    body = dict(model=model, prompt="A paper flower")
    out = dict(body, n=1, response_format="b64_json" if v2 else "url")
    ctx = dict(
        model=model,
        upstreamModel=model,
        baseUrl=base,
        apiKey="fixture",
        action="image_generation",
        publicTaskId="task_image",
        requestBody=dict(out, n=2),
    )
    headers = {"Content-Type": "application/json", "Authorization": "Bearer fixture"}
    case("defaults", decode, [request(body)], job(out))
    case("ten", decode, [request(dict(body, n=10))], job(dict(out, n=10)))
    case(
        "submit",
        "buildSubmitRequest",
        [ctx],
        dict(
            method="POST",
            url=base + "/v1/images/generations",
            headers=headers,
            body=ctx["requestBody"],
        ),
    )
    case("reservation", "extractUsage", [ctx], {"image_count": 2})
    case("no ratio", "extractUsage", [dict(ctx, usagePurpose="billing_ratios")], {})
    case(
        "model mismatch",
        "buildSubmitRequest",
        [dict(ctx, upstreamModel="muse-video-2.0")],
        "mismatch",
    )
    case(
        "origin mismatch",
        "buildSubmitRequest",
        [dict(ctx, baseUrl="http://api.meta.ai")],
        "Invalid origin",
    )
    case("reject async", "buildQueryRequest", [ctx], "cannot be polled")
    case("bad operation", decode, [request(body, "list")], "operation")
    case("no edit source", decode, [request(body, "edit")], "1 to 10")
    case(
        "reference in generation",
        decode,
        [request(dict(body, image=image))],
        "edits only",
    )
    case(
        "opaque file",
        decode,
        [request(dict(body, images=[dict(file_id="untrusted")]), "edit")],
        "Unsupported field",
    )
    case(
        "fake marker",
        decode,
        [request(dict(body, image=dict(image_url={"__fileRef": "a"})), "edit")],
        "public image",
    )
    case(
        "private url",
        decode,
        [request(dict(body, image="http://127.0.0.1/x"), "edit")],
        "public HTTPS",
    )
    case("stream", decode, [request(dict(body, stream=True))], "non-streaming")
    case("extra field", decode, [request(dict(body, unsupported=True))], "Unsupported")
    if v2:
        case("no url", decode, [request(dict(body, response_format="url"))], "b64_json")
        case(
            "no tools",
            decode,
            [request(dict(body, tool_enablement={}))],
            "Unsupported Image 2",
        )
    else:
        tool = dict(tool_enablement=dict(enable_image_search=False))
        case(
            "tool options",
            decode,
            [request(dict(body, **tool))],
            job(dict(out, **tool)),
        )
    for n in [0, -1, 11, True, 1.5, "2x"]:
        case("reject n=" + str(n), decode, [request(dict(body, n=n))], "Use n")
    edit = dict(out, images=[dict(image_url=image)])
    case(
        "edit by HTTP URL",
        decode,
        [request(dict(body, image=image), "edit")],
        job(edit, "image_edit"),
    )
    for field in ["image", "image[]", "image[0]"]:
        file = dict(ref="img0", field=field, size=64, mimeType="image/png")
        form = dict(
            kind="multipart", fields={k: [v] for k, v in body.items()}, files=[file]
        )
        edit = dict(
            out,
            images=[
                dict(
                    image_url=dict(
                        __fileRef="img0",
                        mimeType="image/png",
                        encoding="dataUrl",
                        maxBytes=20 * 1024 * 1024,
                    )
                )
            ],
        )
        case(
            field + " upload",
            decode,
            [dict(operation="edit", model=model, body=form)],
            job(edit, "image_edit"),
        )
        case(
            field + " submit",
            "buildSubmitRequest",
            [dict(ctx, action="image_edit", files=[file], requestBody=edit)],
            dict(
                method="POST", url=base + "/v1/images/edits", headers=headers, body=edit
            ),
        )
    case(
        "unbound file",
        "buildSubmitRequest",
        [dict(ctx, action="image_edit", requestBody=edit)],
        "file reference",
    )
    row = (
        dict(b64_json="YQ==") if v2 else dict(url="https://content.example.org/a.webp")
    )
    clean = dict(created=123, data=[row], usage=usage)
    data = dict(clean, media="image")
    complete = dict(status="SUCCESS", progress="100%")
    parsed = dict(taskId="task_image", taskData=data, immediate=complete)
    response = dict(
        clean,
        data=[{}, dict(row, private_marker="hidden"), dict(url="http://localhost/a")],
    )
    case("filter response", "parseSubmitResponse", [ctx, dict(body=response)], parsed)
    case(
        "empty response",
        "parseSubmitResponse",
        [ctx, dict(body=dict(data=[]))],
        dict(
            taskId="task_image",
            taskData=dict(media="image", data=[]),
            immediate=dict(status="FAILURE", reason="No usable image"),
        ),
    )
    case("render", render, [ctx, dict(status="SUCCESS", data=data)], clean)
    case(
        "settle returned",
        "extractUsageOnComplete",
        [ctx, complete, data],
        dict(image_count=1),
    )
    case("failure", "extractUsageOnComplete", [ctx, dict(status="FAILURE"), data], {})
    case("no video artifacts", "listArtifacts", [dict(status="SUCCESS", data=data)], [])
    case(
        "no video content",
        "buildContentRequest",
        [dict(ctx, data=data, artifactKey="video")],
        "artifact_not_found",
    )
    case(
        "no video route",
        "native/showVideo",
        [ctx, dict(status="SUCCESS", data=data)],
        "artifact_not_found",
    )

print(json.dumps(dict(cases=cases)))
