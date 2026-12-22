# 客户端调用

以下按转发模式说明。若插件说明显示[图片与视频任务模式](compatibility.md)，两款图片使用相同的 Images 路径，仅支持同步生成和编辑。仅视频模式下请直接看视频调用。

将客户端指向自己的 New API 站点。请求头使用 `Authorization: Bearer <本站令牌>`。OpenAI 风格 SDK 通常将 Base URL 设到 `https://你的站点/v1`，直接发 HTTP 时使用下表的完整路径，避免拼出两个 `/v1`。上游渠道单独填官方根地址。示例请求放在 [examples](../examples/README.md)。

如果客户的程序只接受一个 Base URL，希望在标准路径拿到增强创建响应，先看[官方 JSON 客户端迁移指南](official-api-compatibility.md)。下表列出原版宿主和已激活插件直接提供的路径。仅加 Caddy 的兼容版只对外开放[列明的标准路径](caddy-docker.md)。完整版在兼容域名提供文件和历史，管理入口只放在主站。

**视频下载快速入口**　[给已有渠道补授权](#已有渠道如何启用短读) · [用自己的成片检查两个字节](#验证两字节短读) · [对比双域名整片](#核对两个域名的原片) · [2.3.13 现场结果](#双域名验收结果)

## 遇到 428 怎么办

**仅适用于装了 Meta Resources 的完整版。** 如果视频提交、查询、下载或文件访问返回 HTTP `428`，并且 `error.code` 是 `key_binding_required`，说明服务还不能确认这把站内 Key 对应的账号和令牌编号。此时获取模型列表仍可能成功。无需更换 Meta 官方 Key 或调整渠道价格。

- **自己在主站创建的 Key**　登录平常管理 API 密钥的 New API 主站，打开「API 密钥」`/keys`。刷新页面，找到出错的那把 Key，点一次查看或复制完整密钥。从本地文件或剪贴板再次复制不会触发绑定。
- **别人发给你的 Key**　请发放方用所属账号[核对并补绑](resources.md#发放程序如何自动绑定)，提供错误码和发生时间即可。不要发送完整 Key、后台会话或含密钥的截图。

**用原 Key 复查**　请求兼容域名的 `GET /v1/files?limit=1`。返回 `200` 即表示这次身份检查通过，空列表也算成功。无需先生成视频。创建请求若已收到任务号，先查原任务，避免重复生成。

<details>
<summary>用终端复查，只显示 HTTP 状态码</summary>

在 Bash 中把 `meta.example.com` 换成自己信任的**兼容域名**，运行后按提示输入原站内 Key。输入时屏幕不会显示字符。此检查不上传文件、不创建任务。

```bash
(
  set +x
  read -r -s -p '站内 Key（输入后按回车） ' site_key || exit 1
  printf '\n'
  printf 'Authorization: Bearer %s\n' "$site_key" |
    curl -sS -H @- -o /dev/null -w 'HTTP %{http_code}\n' \
      'https://meta.example.com/v1/files?limit=1'
)
```

</details>

若仍为 `428`，请站长[核对绑定响应头和主站转发](resources.md#绑定与排障)。`401` 先查令牌有效性，`403` 先查视频权限，`429` 等限流恢复。若检查已通过但某条旧视频返回 `404`，另查任务归属和隔离模式。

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

## 已有渠道如何启用短读

**拿到站内 Key 的客户无需配置短读。** 继续用同一把站内 Key 请求 `GET /v1/videos/{id}/content` 即可。播放器有时先请求前两个字节。开启短读后，Resources 可以在上游准备发送整片时提前结束读取，节省服务器接收流量。下载整片仍会传输完整视频。

**已用原版后台添加渠道的站长**按下面的顺序操作。需要原版 rc.53 完整版，只有插件或只配了路径改写时没有下面的站长页。

1. 在主站「渠道」记下原编号，确认使用 Meta 任务插件、单把官方 Key、正确的[两个下载域名](download-origins.md)。保留原 Key 和渠道编号。
2. 超级管理员在同一浏览器打开主站 `/meta-admin/users#channels`，点「读取渠道与授权」。找到原编号的「待授权」行，选「验证码同步」或「通行密钥同步」，完成站长二次验证。站内用户 Key 不能用来授权。**不需要重建渠道。**
3. 重新读取，确认「启用 · 已同步」和「独立探测已配置」。若只有密码、找不到渠道或显示「已封存」，见[授权状态排查表](channel-management.md#看不到按钮或授权后仍有问题)。若显示「独立探测未开启」，请服务器管理员[先选出口](channel-management.md#首次开启独立探测)。
4. 在同一页下方点「同步渠道与历史」补齐旧任务的归属。希望新任务也能自动核对时，确认「任务核对已配置」和「管理令牌 可用」。[只读管理令牌](channel-management.md#管理令牌与授权)只用来确认任务归哪个渠道，不能替代第 2 步的授权。

## 验证两字节短读

选一条**由目标渠道生成、已完成、仍可下载**的视频。站长可在 New API 任务记录中核对渠道编号。准备创建它的站内 Key 和 `task_` 开头的本站任务 ID。先做短读，再下载整片，避免把已缓存的内容当成首次读取。

**第一步，在服务器上记下当前计数。** 进入完整版项目目录（默认 `/opt/newapi-plugin-meta`），运行 `sudo ./meta playback-stats`。自定义站点附加原来的 `--home`。没有服务器权限时，可把下一步的下载编号和时间交给站长核对，不要发送 Key。

**第二步，在 Mac 终端执行下面整段。** 把 `site` 和 `task` 换成你信任的本站根地址和任务 ID。域名末尾不加 `/v1` 或斜杠。提示后输入站内 Key，屏幕不会显示。命令不创建新视频，不跟随跳转。检查兼容站时只改 `site`，保留同一任务和 Key。

```bash
(
  site='https://gateway.example.com'
  task='task_示例'
  set -o pipefail
  case "$site" in https://*.example.com) echo '请先换成你自己的域名'; exit 1 ;; esac
  if [ "$task" = 'task_示例' ]; then echo '请先换成自己的任务 ID'; exit 1; fi
  printf '请输入创建视频的站内 Key '
  read -r -s video_key
  printf '\n'
  printf 'Authorization: Bearer %s\n' "$video_key" |
    curl -q -fsS --proto '=https' --max-time 45 --max-filesize 2 \
      -H @- --range 0-1 -D - -o /dev/null -w 'received=%{size_download}\n' \
      "$site/v1/videos/$task/content" |
    awk 'tolower($0) ~ /^(http\/|content-length:|content-range:|x-meta-download-id:|received=)/'
)
```

成功时会看到类似下面的结果。文件总长度因视频而异，每次请求都有自己的下载编号。只看到 `206` 还不能确认上游读了多少。

```text
HTTP/2 206
Content-Length: 2
Content-Range: bytes 0-1/6422081
X-Meta-Download-Id: <本次下载编号>
received=2
```

**第三步，在服务器上核实。** 等约 3 秒再运行 `sudo ./meta playback-stats | python3 -m json.tool`，搜索刚才的 `X-Meta-Download-Id` 值，在 `downloads.recent` 找到 `id` 相同的记录。对在用渠道的一次独立短读，看下面三项。

| 看哪里 | 预期结果 |
|---|---|
| Resources 从哪里读 | `source_path` 为 `official`，本次新读取的 `origin_bytes` 为 `2`。上游 `source_status` 可以是 `200`，表示上游原本准备发送整片 |
| 对客户发了多少 | `status=206`、`written=2`。受管 Caddy 的 `edge_status=206`、`edge_bytes=2`，客户端也收到 2 字节 |
| 有无回退 | 无其他播放干扰时，`probe_body_bytes` 增加 2，`probe_stock_fallbacks` 不增加。`probe_transport_bytes` 通常大于 2，包含协议、元数据和在途数据 |

如果没有对应回执，或者看到 `host`、`forward`、`history`，按[下载排查表](download-check.md#判断短读是否生效)核对。不要先重新生成视频或换 Key。

## 核对两个域名的原片

使用同一个任务和同一把站内 Key，按[下载已有视频](video-range.md#用现有任务继续下载)分别从主站、兼容站下载，输出文件名改为 `main.mp4` 和 `compat.mp4`。不要拿浏览器转码后的播放副本做对照。若客户端采用查询返回的 `data.url`，先核对 HTTPS、本站域名和任务路径。完整版可能带 `?mvplay=…&mvlink=1` 播放提示，普通 API 下载仍可获取原片。

在 Mac 上进入这两个文件所在的目录，执行以下命令。两份文件的字节数应相同，并与 `Content-Range` 斜杠后的总数一致。第二条命令输出每行开头的 64 位摘要，两个摘要相同才通过。

```bash
wc -c main.mp4 compat.mp4
shasum -a 256 main.mp4 compat.mp4
```

## 双域名验收结果

2026-12-22，正式站 2.3.13 完整版，Mac 实际访问两个公网域名。独立测试渠道已授权。两条新视频各 4 秒，4 份整片都能完整解码，同一视频在两站的 SHA-256 一致。

| 样本 | 每份原片字节数 | 主站整片 | 兼容站整片 | 创建 Key 读前两字节，主站 / 兼容站 |
|---|---:|---:|---:|---:|
| A | 6,422,081 | 4.181 秒 | 20.143 秒 | 1,936 / 2,438 毫秒 |
| B | 3,146,070 | 3.161 秒 | 4.505 秒 | 1,318 / 1,764 毫秒 |

密钥级跨 Key 的 4 次请求均为 `404`。账号级同账号跨 Key 的 4 次请求和上表 4 次本人请求均为 `206`。8 次合计读取视频正文 16 字节，专用连接接收 275,515 字节，宿主回退 0 次。4 次整片合计 19,136,302 字节。验收窗口内 `broken pipe` 和 `context canceled` 均为 0。两笔生成合计扣 320,000 站内额度，下载未增加扣费。详见[逐项测量、网卡流量和验收边界](history/58-短读授权与双域名下载验收.md)。

## 不可直接替换的部分

[兼容域名的资源模式](files-and-history.md)提供本站文件上传、列表、详情、下载、删除、视频输入和账户任务历史。共享授权仅作用于指定资源。基础模式保留原来的插件文件任务。两类 ID 不互通。普通转发仍拒绝共享上游的私有句柄和远程会话。

不要把可见的语音型号接到文本接口或 OpenAI Realtime。两个语音型号在这一版没有可调用路由。本版不保证任意 Meta SDK 调用只改地址和密钥就能工作。

## 失败处理

完整版返回 `428 key_binding_required` 时，先按[站内 Key 补绑步骤](#遇到-428-怎么办)检查，避免循环重试。

若创建请求断线，先查本站任务记录和额度，避免重复生成。遇到失败只记录站内请求编号、脱敏模型、状态和时间。上游同步错误可能由宿主原样返回，分享前检查内容。无权访问时不要尝试替换其他用户的任务 ID。
