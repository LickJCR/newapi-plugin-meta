"""Generate offline image fixtures for task and provider hosts."""

import json
import sys

cases = []
relay = []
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


def convert(label, op, req, result, hook="convertRequest", **context):
    path = "/v1/images/" + op
    row = dict(name=model + " " + label, hook=hook, args=[dict(path=path, **context), req])
    row["expectedError" if isinstance(result, str) else "expected"] = result
    relay.append(row)


for model in ("muse-image-1.0", "muse-image-2.0"):
    v2 = model.endswith("2.0")
    body = dict(model=model, prompt="A paper flower")
    out = dict(body, n=1, response_format="b64_json")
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
    state = dict(image=True, bridge=False)
    for fmt, expected in [("JPG", "jpeg"), ("JpEg", "jpeg"), ("PnG", "png"), ("weBP", "webp")]:
        for op in ("generations", "edits"):
            editing = op == "edits"
            payload = dict(body, output_format=fmt)
            result = dict(out, output_format=expected)
            if editing:
                payload["images"] = result["images"] = [dict(image_url=image)]
            case(op + " " + fmt, decode, [request(payload, "edit" if editing else "generate")],
                 job(result, "image_edit" if editing else "image_generation"))
            convert(op + " " + fmt, op, dict(model=model, body=payload),
                    dict(body=dict(payload, output_format=expected), stream=False, state=state))
    for bad in ["gif", " jpg", "", None, 1, ["jpg"]]:
        case("invalid format " + str(bad), decode,
             [request(dict(body, output_format=bad))], "output_format")
    invalid = dict(state, invalidImageFormat=True)
    bad_body = dict(body, output_format="gif")
    convert("invalid format", "generations", dict(model=model, body=bad_body),
            dict(body=bad_body, stream=False, state=invalid))
    convert("invalid format 400", "generations", dict(status=400, body="private"),
            dict(error=dict(status=400, code="invalid_value", type="invalid_request_error",
                            message="Invalid output_format")), "convertResponse", state=invalid)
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
            [request(dict(body, tool_enablement=dict(enable_shell=True)))],
            "Unsupported Image 2",
        )
    else:
        case("explicit url", decode, [request(dict(body, response_format="url"))],
             job(dict(out, response_format="url")))
        case("edit explicit url", decode, [request(dict(body, response_format="url", image=image), "edit")],
             job(dict(out, response_format="url", images=[dict(image_url=image)]), "image_edit"))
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
    tools = dict(enable_web_search=False, enable_image_search=False, enable_shell=not v2)
    sdk = {f"tool_enablement[{k}]": json.dumps(v) for k, v in tools.items()}
    encoded = json.dumps(tools, sort_keys=True, separators=(",", ":"))
    incoming = dict(body, output_format="JpG", **sdk)
    normalized = dict(body, output_format="jpeg", tool_enablement=encoded)
    expected_edit = dict(edit, output_format="jpeg", tool_enablement=tools)

    def form_case(label, fields, error=None, relay_error=None):
        values = {k: v if isinstance(v, list) else [v] for k, v in fields.items()}
        case(label, decode, [dict(operation="edit", model=model, body=dict(form, fields=values))],
             error or job(expected_edit, "image_edit"))
        converted = dict(fields=normalized, files=[dict(field=field, **{"from": field})])
        convert(label, "edits", dict(model=model, form=dict(fields=fields, files=[file])),
                relay_error or error or dict(form=converted, state=state, stream=False))

    form_case("SDK edit", incoming)
    form_case("JSON form field", normalized)
    case("SDK edit submitted", "buildSubmitRequest",
         [dict(ctx, action="image_edit", files=[file], requestBody=expected_edit)],
         dict(method="POST", url=base + "/v1/images/edits", headers=headers, body=expected_edit))
    form_case("conflict", dict(incoming, tool_enablement=encoded), "Conflicting")
    for key in ["unknown", "__proto__", "enable_shell][x"]:
        form_case("unknown " + key, dict(incoming, **{f"tool_enablement[{key}]": "false"}), "Unsupported")
    form_case("non-boolean", dict(incoming, **{"tool_enablement[enable_shell]": "1"}), "boolean")
    duplicate = dict(incoming, **{"tool_enablement[enable_shell]": ["true", "false"]})
    form_case("duplicate", duplicate, "repeated", "boolean")
    if v2:
        enabled = dict(incoming, **{"tool_enablement[enable_shell]": "true"})
        values = {k: [v] for k, v in enabled.items()}
        case("SDK no shell on Image 2", decode,
             [dict(operation="edit", model=model, body=dict(form, fields=values))], "tool_enablement")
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

print(json.dumps(dict(cases=relay if "--relay" in sys.argv else cases)))
