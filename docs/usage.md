# 客户端调用

以下按转发模式说明。若插件说明显示[图片与视频任务模式](compatibility.md)，两款图片使用相同的 Images 路径，仅支持同步生成和编辑。仅视频模式下请直接看视频调用。

将客户端指向自己的 New API 站点。请求头使用 `Authorization: Bearer <本站令牌>`。OpenAI 风格 SDK 通常将 Base URL 设到 `https://你的站点/v1`，直接发 HTTP 时使用下表的完整路径，避免拼出两个 `/v1`。上游渠道单独填官方根地址。示例请求放在 [examples](../examples/README.md)。

如果客户的程序只接受一个 Base URL，希望在标准路径拿到增强创建响应，先看[官方 JSON 客户端迁移指南](official-api-compatibility.md)。下表列出原版宿主和已激活插件直接提供的路径。专用 Caddy 站点只对外开放[列明的标准路径](caddy-docker.md)，不开放文件、共享历史和管理接口。

## 接口对照

| 客户路径 | 输入、结果和限制 |
|---|---|
| `GET /v1/models` | 当前站内令牌可见模型。与后台上游目录分开 |
| `POST /v1/chat/completions` | 六个文本型号，JSON 消息数组，普通或流式 |
| `POST /v1/messages` | 六个文本型号，Messages JSON，传 `max_tokens`。不承诺 `count_tokens` |
| `POST /v1/responses` | 六个文本型号、Image 1 和 SAM。SAM 用带图像和分割提示的 `stream:true`。通过 `response.output_text.delta` 读分割文本 |
| `POST /v1/images/generations`、`POST /v1/images/edits` | Image 1 与 Image 2。验证过 JSON、内联编辑图和 multipart 文件编辑。工具开关的限制见[编辑示例](#图片格式与-python-sdk-编辑) |
| `POST /v1/videos` | 创建视频，JSON 或插件兼容表单，返回本站任务 ID |
| `GET /v1/videos/{id}` | 用本站任务 ID 查询，状态为 `queued`、`in_progress`、`completed` 或 `failed` |
| `GET /v1/videos/{id}/content` | 成功后下载 MP4，可用 HEAD。[完整版双域分段和续传](video-range.md)能处理上游返回整片的情况。基础版和兼容版依赖上游。只在 206 且 Content-Range 匹配时拼接。查询、下载和续写均检查任务归属 |
| `POST /muse/v1/videos` | 可选 JSON 创建入口，返回 `type`、`object`、字符串 `seconds` 和 `size`。适合校验创建回包的客户端 |
| `GET /muse/v1/videos/{id}` | 同一站内任务的另一种呈现。rc.53 的同前缀 GET 内容路径会以 307 跳转到站内标准下载路径，rc.47 请直接使用标准下载路径 |
| `POST /muse/v1/files` | 保留旧版受限素材入口，不承诺官方文件 API 兼容。本轮未在正式站复测上传。multipart 单文件字段 `file`，可带 `purpose=user_data`。返回本站文件任务 ID。只传给视频请求的 `file_id` |
| `POST /muse/v1/check` | 视频专用辅助检查，JSON 中仅传视频模型名。走任务路径，可能建检查记录。后台默认检查使用另一条免费路径 |

## 图片格式与 Python SDK 编辑

`muse-image-1.0` 与 `muse-image-2.0` 的生成和编辑都接受 `png`、`jpg`、`jpeg`、`webp` 的任意大小写。插件将 `JpG` 等写法转为 `jpeg`。省略时沿用 [Meta 的 WebP 默认值](https://dev.meta.ai/docs/api-reference/images/schemas)。`output_format` 选择图像编码，`response_format` 控制返回 URL 或 Base64。

在已配置站点地址和站内 Key 的 OpenAI Python 客户端上调用[图片编辑](https://dev.meta.ai/docs/api-reference/images/edit-image)。真实执行会产生费用。

```python
with open("input.png", "rb") as image:
    result = client.images.edit(
        model="muse-image-1.0", image=image, prompt="将背景换成浅蓝色",
        output_format="jpg",
        extra_body={"tool_enablement": {
            "enable_web_search": False,
            "enable_image_search": False,
            "enable_shell": True,
        }},
    )
```

SDK 自动生成的方括号字段由插件合并。每个开关只能传一次，勿同时提交整段 JSON 与拆开的字段。**使用 Image 2 时请删掉示例中的整个 `extra_body`，或将三个值全部设成 `False`。** 这次[双域名实测](history/52-单文件模式选择与回退.md)中，Image 2 开启 `enable_shell` 收到 400，关闭后编辑成功。示例中的开关组合适用于 Image 1。

## 文本、搜索和图片流

- Chat Completions 需要 `"stream":true,"stream_options":{"include_usage":true}` 才能可靠取得最后一个用量块。读到流结束，留意最后一个块的 `choices` 可能为空。Responses 取 `response.completed` 中的 `response.usage`。Messages 结合 `message_start` 和 `message_delta`，以最后报告的各计数字段为准。不要叠加同一请求的累计快照。
- [客户端函数](https://dev.meta.ai/docs/tool-calling)使用 `tool_choice:"auto"`。根据索引合并流式工具参数，校验函数名与参数，执行自己的受信函数，用原调用 ID 提交工具结果。两轮模型请求各有用量。托管[联网搜索](https://dev.meta.ai/docs/search-grounding)使用 Responses 和 `tools:[{"type":"web_search"}]`，由上游执行。用 `output` 中的动作核对查询条数。
- Images 的生成与编辑支持非流式，以及客户端 `stream:true`。Image 1 使用官方原生事件。Image 2 的官方 HTTP 接口会拒绝原生流式。插件对该模型只申请一次非流式生成，收到成图后发出 `image_generation.completed` 或 `image_edit.completed`，最后一个完成事件携带上游提供的用量。客户端会收到 SSE 完成事件，不提供逐步预览，等待时间可能等于完整生成时间。设置能覆盖整次出图的超时。
- Image 1 在 Responses 返回 `image_generation_call` 项，读取完成项的 `result`。SSE 客户端要处理只发创建和完成两个事件的情况。图像 Token 可用于诊断，收费按成功张数。Images 普通 JSON 结果缺少可交付图片时，插件返回 `422 empty_image_result`，客户端不要盲目重试。

## 视频输入

- `model=muse-video-2.0`，`prompt` 为非空提示词。`duration` 用 4 到 30 的整数秒，默认 10。兼容 `seconds`，不要同时传两个。插件未实现官方的 `auto` 时长。
- 输出仅 `720p`。`ratio` 允许 `16:9`、`9:16`、`4:3`、`3:4`、`1:1`、`21:9`。若传 `size`，要与比例匹配。素材应符合 [Meta 视频约束](https://dev.meta.ai/docs/muse-video)。
- 数组 `reference_images` 最多 20、`reference_audios` 最多 5、`reference_videos` 最多 5。每项只用一种来源，例如 `image_url`、`audio_url`、`video_url`、`file_id` 或视频的 `video_id`。提示词的 `@Image1`、`@Audio1`、`@Video1` 从 1 编号。
- 编辑用 `reference_videos`。续写用 `previous_video` 单对象，建议用同账户已完成的本站视频 ID。续写的画幅需一致。历史任务不对其他用户开放。
- 输入视频合计最多 30 秒。内联非分片单视频轨 MP4 按帧测时，站内已完成的 `video_id` 按任务记录测时。旧的视频表单和文件 ID 自报时长能力仍限 rc.53 的受控渠道。不能和 HTTP(S) 外链视频混用。图片和音频的外链不会附带官方认证头。
- 为代理服务的最终用户提供稳定、不可反推身份的 `safety_identifier`。视频接受 1 到 64 位字母、数字、下划线、短横线。插件不生成客户身份。原生 Responses 实验验证了客户端传入的该字段到达模拟端，其他客户端仍需按接口核对。

## HTTPS 视频编辑和续写

从 2.3.2 起也接受 HTTP。参考图 `reference_images[].image_url`、音频 `reference_audios[].audio_url`、视频 `reference_videos[].video_url` 和续写 `previous_video.video_url` 均适用。按 [Meta 视频输入规范](https://dev.meta.ai/docs/api-reference/videos/schemas)，由 Meta 拉取文件。请填不需要登录的公网域名文件直链，不要填分享页。插件按原样转交 URL，保留查询参数，不替客户请求素材，不向素材站发送渠道 Key。

允许 HTTP 默认端口 80 和 HTTPS 默认端口 443，可省略端口。拒绝地址中的用户名或密码、IP 字面量、本地域名后缀、非默认端口、控制字符与片段。这里做格式检查，实际可达性由上游判断。HTTP 下载内容和查询参数可能被读取或改写，优先使用 HTTPS。站内 API 地址、Meta 官方地址和下载认证要求没有改变。

把示例中的网址替换成可由 Meta 直接下载的素材文件。使用站内令牌作 Bearer 认证。每个示例都会创建一个付费任务，请按需执行一次。客户不传 `input_video_seconds`。两种入口接受相同的官方 JSON，返回的站内任务号可以交叉查询。

```sh
# 外链编辑，原版标准入口
curl -fsS "$NEW_API_BASE_URL/v1/videos" -H "Authorization: Bearer $NEW_API_TOKEN" \
  -H 'Content-Type: application/json' --data-binary @examples/video-https-edit.json

# 外链续写，插件兼容入口
curl -fsS "$NEW_API_BASE_URL/muse/v1/videos" -H "Authorization: Bearer $NEW_API_TOKEN" \
  -H 'Content-Type: application/json' --data-binary @examples/video-https-extend.json
```

[编辑请求](../examples/video-https-edit.json)包含 `reference_videos` 数组。[续写请求](../examples/video-https-extend.json)使用单个 `previous_video`，上一段的尺寸须匹配输出画幅。每段至少 4 秒，合计不超过 30 秒。使用 24 fps、无旋转、符合模型尺寸的 MP4 或 MOV，外链单段最大 50 MiB。请检查链接有效期、下载权限、媒体类型和网站抓取规则。插件检查地址格式，把链接交给 Meta，不在客户服务器下载或探测素材。帧率、大小、超时等限制也可能在上游异步失败。

通过项目自带的 Python 客户端可直接提交、轮询和下载。`--meta` 切换视频创建和查询路径。

```sh
python3 scripts/muse.py create --edit "$CLIP_URL" --prompt 'Restyle @Video1 in watercolor.' --out edit.mp4
python3 scripts/muse.py create --meta --previous "$CLIP_URL" --prompt 'Continue the movement.' --out next.mp4
python3 scripts/muse.py get --id "$TASK_ID" --out result.mp4
```

**回包和权限**　[Meta 官方字段](https://dev.meta.ai/docs/api-reference/videos/schemas)中 `seconds` 是字符串，`duration` 是请求的整数秒数。标准 `POST /v1/videos` 的首包由宿主生成，缺少 `type`、`seconds` 及 `size`，可改用自定义创建路径。两种查询均保留本站身份和状态。仅在当前任务有对应数据时返回提示词、尺寸及用量。`data.url` 指向需站内授权的内容路径。[资源模式](download-origins.md)按查询入口返回绝对地址。通用版可能给出根相对地址或宿主公开站点地址。只允许把令牌发到自己的可信网关，最稳妥的下载方式始终是自行拼接 `/v1/videos/{id}/content`。插件不会返回官方 CDN 密钥或宿主的免认证下载签名。

审核失败时保留 `error.retryable` 和上游可用的 `error.block_reasons`，筛选每条的 `rule`、`content_type`。缺少重试标志时保守返回 false。`true` 只表示另建任务可能成功，不会自动重发创建请求。创建断线先核查站内记录。插件只在用量不完整时额外查询原任务，不控制宿主的全站重试配置。同步鉴权、额度不足、限流等错误可能由宿主先行返回。

## 视频任务完成后的用量

用本站令牌查询 `GET /v1/videos/{id}`。下面节选一条实际 4 秒任务的完成字段，省略任务 ID 等信息。

```json
{
  "status": "completed",
  "seconds": "4",
  "usage": {
    "input_video_seconds": 0,
    "output_video_seconds": 4,
    "input_images": 0
  }
}
```

- `seconds` 表示成片时长。若上游缺少有效的顶层秒数，插件尝试用有效的 `usage.output_video_seconds` 补充。计费优先级和[单价说明](billing.md#视频)一致。
- 成功响应只展示上述三种经过校验的用量。上游缺少某一项时，对应字段可能不存在。历史记录如果没有保存上游用量，客户端需兼容没有 `usage` 的响应。失败任务不返回用量。
- 不要在建任务时传入 `usage`。用量里不含客户折扣和实扣金额。查本站消费日志时按任务合并预扣、补扣和退款，不要把预扣或第一次查询结果当成最终实扣。

## 不可直接替换的部分

[兼容域名的资源模式](files-and-history.md)提供本站文件上传、列表、详情、下载、删除、视频输入和账户任务历史。共享授权仅作用于指定资源。基础模式保留原来的插件文件任务。两类 ID 不互通。普通转发仍拒绝共享上游的私有句柄和远程会话。

不要把可见的语音型号接到文本接口或 OpenAI Realtime。两个语音型号在这一版没有可调用路由。本版不保证任意 Meta SDK 调用只改地址和密钥就能工作。

## 失败处理

若创建请求断线，先查本站任务记录和额度，避免重复生成。遇到失败只记录站内请求编号、脱敏模型、状态和时间。上游同步错误可能由宿主原样返回，分享前检查内容。无权访问时不要尝试替换其他用户的任务 ID。
