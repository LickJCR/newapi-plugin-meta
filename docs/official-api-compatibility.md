# 从 Meta 视频 API 迁移到原版 New API

目标是沿用原程序的 JSON、轮询和下载逻辑，只改 Base URL 和 Key。先在 New API 安装并激活 [Meta 2.3.1](installation.md)，配好视频模型和[计费](billing.md#视频)。下例的域名均为占位符。**上游渠道仍填 `https://api.meta.ai`，客户只使用站内令牌。**

[三种接法和 Docker 逐步部署](caddy-docker.md) · [新域名九个官方示例的真实结果](history/29-Caddy九模型实测.md) · [分发商数据隔离评估](resource-isolation-plan.md)

- [客户端怎么填](#客户端怎么填)
- [创建首包有哪些字段](#创建首包有哪些字段)
- [配置独立的 Caddy 入口](#配置独立的-caddy-入口)
- [用同一套请求验证](#用同一套请求验证)
- [排障和回退](#排障和回退)

## 客户端怎么填

先确认应用最终发出的 URL。官方 [Python 示例](https://dev.meta.ai/docs/muse-video) 把 `/v1` 放在 Base URL 里，再拼接 `/videos`。其他客户端可能自行补上 `/v1`，甚至用绝对路径覆盖原前缀。

| 程序已有的拼接方式 | 通用站标准入口 | 插件视频增强入口 | 专用 Caddy 入口 |
|---|---|---|---|
| `BASE_URL + "/videos"` | `https://gateway.example.com/v1` | `https://gateway.example.com/muse/v1` | `https://meta-api.example.com/v1` |
| `BASE_URL + "/v1/videos"` | `https://gateway.example.com` | `https://gateway.example.com/muse` | `https://meta-api.example.com` |
| 固定请求根路径 `/v1/videos` | `https://gateway.example.com` | 程序会丢掉 `/muse`，改用专用域名 | `https://meta-api.example.com` |

### 通用站标准入口

创建时能拿到任务号和状态，支持后续查询与下载。创建首包缺少 `type`、`seconds` 等部分官方字段。若现有程序只读取任务号和状态，可以沿用该入口。原站的其他视频渠道也继续使用这里。

### 插件视频增强入口

适合仅调用视频、使用原版 rc.53 且可保留路径前缀的应用。客户按上表填写已有网关的地址，再把官方 Key 换成网关签发的站内令牌。后台无需增加代理配置。使用 `GET /muse/v1/videos/{id}/content` 时，rc.53 会 307 到同站的标准下载地址。程序要支持同源跳转并保留授权。

- 在 rc.47 上，增强创建和单任务查询可用，下载仍需走 `/v1/videos/{id}/content`。如果客户端只能使用一个前缀完成三步，选专用域名。
- `/muse/v1` 没有代理模型目录、文本、图片等所有接口。需要统一 Base URL 时选专用域名。
- 项目自带的 `scripts/muse.py` 有自己的路径选择。`NEW_API_BASE_URL` 始终填站点根地址。普通站加 `--meta` 使用增强入口并走标准下载。使用专用域名时填该域名的根地址，省略 `--meta`。`check` 需用普通站点根地址。

### 专用 Caddy 入口

管理员给现有 New API 增加一个独立的 Meta API 域名。Caddy 在转发前做[内部改写](https://caddyserver.com/docs/caddyfile/directives/rewrite)。创建请求仍然只发送一次，不用客户端重发 POST。原有通用域名不改。两个入口共用用户、权限、任务、渠道、价格与余额。

| 客户访问专用域名 | 转到同一个 New API | 注意事项 |
|---|---|---|
| `POST /v1/videos` | `POST /muse/v1/videos` | Content-Type 为 `application/json`，保留 JSON 和查询串 |
| `GET /v1/videos/task_…` | `GET /muse/v1/videos/task_…` | 只匹配站内格式的单任务 ID |
| `GET` 或 `HEAD /v1/videos/{id}/content` | 保留标准路径 | 下载带站内授权，可避开增强路径的 307 |
| `/v1/models`、`/v1/chat/completions`、`/v1/messages`、`/v1/responses`、`/v1/images/generations`、`/v1/images/edits` | 保持原路径 | 具体能力由宿主、插件和令牌决定 |
| `GET /v1/videos`、文件库 | 基础模板不开放。使用[资源模板](resources.md)可开通本站文件和历史 | 支持个人空间和显式授权，不代理共享官方项目 |
| `/api/*`、`/muse/*`、控制台等 | 示例站点返回 404 | 在原站管理渠道。专用域名不提供后台 |

> [!IMPORTANT]
> Caddy 示例只按请求方法、路径和内容类型匹配，**不解析正文中的模型名**。不要直接把规则套在兼有 Sora 等其他视频渠道的通用域名上。专用域名仍会转发上述允许路径的请求，模型访问范围要在 New API 令牌与分组中限制。

## 创建首包有哪些字段

原版 [rc.47](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.47/controller/relay.go#L756-L785) 和 [rc.53](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/controller/relay.go#L883-L918) 的标准创建响应由 `ToOpenAIVideo()` 生成。按[原版路由规则](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/pluginkit/v1.md#L33-L37)，重复声明同一个 POST 不能取得优先权。两种方案都让创建请求到达插件已有的 `native.showVideo`。

增强入口成功创建的 HTTP 200 示例使用虚构任务号。下面的 4 秒请求采用 `16:9`。

```json
{
  "type": "video",
  "object": "video",
  "id": "task_example",
  "model": "muse-video-2.0",
  "status": "queued",
  "created_at": 1797697800,
  "seconds": "4",
  "size": "1280x720",
  "prompt": "A wooden boat floats on a calm lake at dawn."
}
```

[官方 VideoResource](https://dev.meta.ai/docs/api-reference/videos/schemas) 的必填项是 `type`、`object`、`id`、`model`、`status`、`created_at` 和 `seconds`。发送 `duration: 4`，读取 `seconds: "4"`。`created_at` 为 Unix 秒数，`size` 与 `prompt` 是可选字段。用返回的站内任务号查询、下载或续写。

### 哪些代码可以直接沿用

常规 [JSON 创建](https://dev.meta.ai/docs/api-reference/videos/create-video)、轮询、用站内授权下载 MP4 可以沿用原调用方式。先核对现有应用是否符合以下条件。

- 支持 `muse-video-2.0` 和插件支持的请求参数。使用整数 4 到 30 秒、720p。`duration: "auto"`、默认发送 multipart 的 SDK、文件上传和 `file_id` 不在本迁移示例范围内。
- 不依赖 Meta 项目历史、官方原始 ID、固定 ID 前缀或无需认证的 CDN 链接。`GET /v1/videos` 不提供共享项目列表。
- 允许创建、查询响应存在可选字段差异。同步的鉴权、限额、余额和限流错误仍可能由 New API 先行返回。不要假定所有 HTTP 错误体都与 Meta 相同。
- 完成后优先自行拼接当前可信网关的标准下载路径。[2.3.1 资源模式](download-origins.md)按查询入口返回 `data.url` 绝对地址。通用版可能给出相对路径或宿主公开站点的地址。不要把令牌交给未知地址。

## 配置独立的 Caddy 入口

只在启用专用域名时需要这一节。使用 1Panel、Docker、host 网络或 `admin off` 的用户优先按[完整教程](caddy-docker.md)操作。下载 [Caddyfile.example](../deploy/compatibility/caddy/Caddyfile.example)。这是独立站点块，保留原站及其全局配置。配置文件不需要任何 Key。

### 1. 选择域名与上游

为新域名配置 DNS 和 HTTPS。确保已有 Caddy 能为该域名提供 TLS，且原有站点的访问限制、请求大小限制和超时策略也适用于新入口。按实际部署填写两项。

| 模板变量 | 示例值 | 含义 |
|---|---|---|
| `META_SITE` | `meta-api.example.com` | 新的专用站点域名，不带路径 |
| `NEW_API_UPSTREAM` | `newapi:3000` | 已有 New API 的反代目标。沿用原站的容器服务名与内部端口，不能指向 Meta 或新域名自身 |

在模板中直接用实际内容替换整个 `{$META_SITE:meta-api.example.com}` 和 `{$NEW_API_UPSTREAM:127.0.0.1:3000}` 占位符，或者把变量注入执行 Caddy 配置加载的环境。Docker 内的 `127.0.0.1` 通常指 Caddy 容器本身。若 Caddy 与 New API 都在 Docker 中，先确认两者能通过现有网络互通。

### 2. 合入并校验

备份在用的 Caddyfile。把修改后的**独立站点块**追加到顶层，或按 [Caddy import](https://caddyserver.com/docs/caddyfile/directives/import) 在顶层单独导入。不要复制到原站花括号内，也不要直接覆盖现有文件。示例采用一个新的主机名，不会自动继承其他站点里写的限制。

以下命令假定正在使用 Caddyfile 和默认管理接口。按站点实际路径与进程管理方式执行。运维面板托管配置时，先确认面板保存或重建后仍能保留修改。Nginx 或 OpenResty 不能读取此模板。

```sh
# 原生安装，以下两条在 Caddy 所在主机执行
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile &&
  caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
```

```sh
# Docker 安装，先把 CADDY_CONTAINER 设为当前容器名
docker exec "$CADDY_CONTAINER" caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile &&
  docker exec "$CADDY_CONTAINER" caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
```

只选择适用的一组命令。确认校验和重载都成功。管理接口关闭时请采用本机已有的配置发布方式。[Caddy 命令参考](https://caddyserver.com/docs/command-line)

### 3. 先做无付费检查

可以先在本地用 [回环测试](../tests/README.md#可选的-caddy-入口测试) 验证模板和插件的响应逻辑。上线后对比新旧两个域名下同一枚受限令牌的模型目录，确认 HTTPS 正常，且专用域名不暴露站点后台。`NEW_API_TOKEN` 通过自己的密钥管理方式设置。

```sh
export GATEWAY='https://gateway.example.com'
export META_GATEWAY='https://meta-api.example.com'
curl -fsS "$GATEWAY/v1/models" -H "Authorization: Bearer $NEW_API_TOKEN"
curl -fsS "$META_GATEWAY/v1/models" -H "Authorization: Bearer $NEW_API_TOKEN"
curl -sS -o /dev/null -w '%{http_code}\n' "$META_GATEWAY/api/status"
```

最后一条按本模板应返回 404。列出模型只证明站内授权，无法保证生成成功。

## 用同一套请求验证

**以下 POST 创建一笔付费任务。** 选择一个地址，发送一次。使用增强入口时把 `VIDEO_BASE` 设为 `https://gateway.example.com/muse/v1`，专用域名使用下方地址。`CONTENT_BASE` 始终使用同一可信站点的标准 `/v1` 前缀。站内令牌只送到自己的网关。

```sh
export VIDEO_BASE='https://meta-api.example.com/v1'
export CONTENT_BASE='https://meta-api.example.com/v1'
curl -fsS "$VIDEO_BASE/videos" \
  -H "Authorization: Bearer $NEW_API_TOKEN" \
  -H 'Content-Type: application/json' \
  --data '{"model":"muse-video-2.0","prompt":"A wooden boat floats on a calm lake at dawn.","duration":4,"ratio":"16:9"}'
```

保存返回的 `id`。若改为编辑或续写，沿用同一创建路径，将上面的 JSON 换成[外链编辑](../examples/video-https-edit.json)或[外链续写](../examples/video-https-extend.json)文件的内容。替换示例素材链接。外链整单预扣 30 秒输入，成功按官方有效用量结算。

```sh
# 替换为上一步取得的站内 ID。排队或生成中时只重复这条 GET
TASK_ID='task_example'
curl -fsS "$VIDEO_BASE/videos/$TASK_ID" \
  -H "Authorization: Bearer $NEW_API_TOKEN"
```

状态变为 `completed` 后下载。若为 `failed`，先核对错误和[退款日志](billing.md#对账时常见情况)。不要因创建超时自动重发 POST。

```sh
curl -fsS "$CONTENT_BASE/videos/$TASK_ID/content" \
  -H "Authorization: Bearer $NEW_API_TOKEN" -o result.mp4
```

## 排障和回退

| 现象 | 检查方法 |
|---|---|
| 仍收到 `progress` 且缺少 `type`、`seconds` | 核对请求实际域名、路径、POST 和 Content-Type。检查是否丢了 `/muse`、重复了 `/v1` 或未加载新站点块 |
| `/muse/v1/models` 或专用域名下 `/muse/v1/check` 返回 404 | 仅在普通站用 `/v1/models`、`/muse/v1/check`。专用入口的目录使用 `/v1/models` |
| 下载得到 307 或 401 | 增强入口可直接按上面命令下载。检查是否使用同一账户的站内令牌、任务已完成、目标为可信站点 |
| 502 或连接被拒绝 | 从 Caddy 的运行环境确认上游服务名、网络和端口。不要把地址指回专用域名 |
| 返回 400 或专用站视频创建返回 404 | 核对客户端的实际请求体。增强创建使用 JSON，检查 SDK 是否自动转为 multipart |
| 只想取消域名兼容 | 先把客户端切回普通站的可用地址，保留任务号。恢复原 Caddyfile 或移除新增站点块，校验后重载并复查原站 |

变更入口无需删除渠道、令牌、插件或任务。若还要切换插件版本，按[升级和回退说明](upgrade.md)处理。原站已验收的真实请求和这里的本地改写实验分别记录在[版本验收](verification.md)和[兼容入口验证](history/28-标准视频路径兼容验证.md)中。
