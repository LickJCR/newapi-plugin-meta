# New API Plugin for Meta

**New API Meta 接入插件 · v2.3.1**　[查看并下载 plugin.js](plugin.js) · [安装](docs/installation.md) · [升级与回退](docs/upgrade.md) · [验收记录](docs/verification.md)

在原版 New API 后台上传一个 JS 文件，用一条 Meta 官方渠道接入文本、图像和 Muse Video 2。保留站内令牌、分组、额度、计费与日志。所有站点使用同一份插件，无须改 New API 源码、定制镜像或用 Python 生成 JS。

## 站长快速开始

使用 Docker 版原版 New API rc.53，想同时提供**文件、视频历史、双域名和逐用户隔离**，请先阅读[完整版一键安装教程](docs/full-install.md)。准备两个域名、一个已初始化的原版站和官方 Key，在服务器终端运行以下命令。

```bash
sudo git clone https://github.com/LickJCR/newapi-plugin-meta.git /opt/newapi-plugin-meta
cd /opt/newapi-plugin-meta
sudo ./meta install
```

没有反代时选 `direct`。已有 1Panel、Nginx 或 Caddy 时选 `proxy`，再按教程将两个网站接入生成的配置。日常运行 `sudo ./meta` 打开安装、检查、升级、备份、验证、恢复和卸载菜单。默认卸载保留数据。原版业务库另行备份。[隔离实测](docs/history/35-完整版安装与恢复演练.md)

## 插件与部署方式

**需要文件、历史或按 Key 隔离时**，rc.53 配置官方 Caddy 和[一个内嵌 SQLite 的资源容器](docs/resources.md)。运行时无须访问 New API 数据库。站长在主站 `/meta-admin/users` 可逐用户设置账号级或密钥级。已有 2.2.0 资源服务先读[迁移与回退](docs/resource-migration.md)。普通调用方继续使用站内 Key。[文件与历史示例](docs/files-and-history.md)

**从 2.3.0 升级资源版需要同时更新插件、资源镜像和 Caddy 规则。** 保留现有挂载和请求处理实例，按[升级步骤](docs/upgrade.md#从-230-升级资源版)操作。新 Key 在主站查看或复制时绑定。有明确历史记录的旧 Key 首次访问时自动补绑。收到 `428 key_binding_required` 时，在主站重新打开令牌页并查看该 Key 一次，无须换 Key。

| 你要做什么 | 从这里开始 |
|---|---|
| 在新站安装，只开视频 | [安装与配置](#安装与配置) → [视频价格](#视频怎么收费) → [检查连接](#检查连接) |
| 同一条渠道提供文本、图片和视频 | [九个已实测模型](#模型范围) · [模型公式与工具价格](docs/billing.md) |
| 从 Meta 官方接口迁移，尽量只换地址和 Key | [选择客户端地址](#选择客户端地址) · [按程序拼接方式填写](docs/official-api-compatibility.md) |
| 保留 `/v1/videos` 路径，并在创建时拿到 `type` 和 `seconds` | [Docker 与 1Panel 分步教程](docs/caddy-docker.md) · [站点模板](deploy/compatibility/caddy/Caddyfile.example) · [配置生成器](scripts/render_caddy.py) |
| 让旧视频和新视频的 `data.url` 随访问域名返回 | [后台两个输入框与示例](docs/download-origins.md) · [双域名验收](docs/history/31-通用插件与资源服务.md) |
| 已有 Meta 代码，想看哪些可以直接使用 | [Mac 实测的官方示例和结果](docs/history/29-Caddy九模型实测.md) · [九笔脱敏账单](tests/evidence/live-caddy-210.csv) |
| 给个人和分发商提供私有文件、视频历史、授权共享 | [安装与授权](docs/resources.md) · [接口示例](docs/files-and-history.md) · [隔离设计](docs/resource-isolation-plan.md) |
| 升级旧插件或处理连接、模型、计费问题 | [升级清单](docs/upgrade.md) · [常见问题](#常见问题) · [网络出口](#网络出口) |

## 先确认宿主版本

打开自己站点的 `/api/status` 查看 `data.version`。两个版本都上传同一份 [plugin.js](plugin.js)，插件按宿主能力选择模式。

| 原版 New API | 可以提供 | 获取模型与检查 |
|---|---|---|
| [v1.0.0-rc.53](docs/installation.md) | 同一渠道的文本、图片、视频，另有受限的 SAM | 后台读取官方 Key 的目录，支持独立零价检查 |
| [v1.0.0-rc.47](docs/compatibility.md) | 视频任务，手动选 `muse-video-2.0` | 后台显示插件声明的型号。用 `POST /muse/v1/check` 查官方可见性 |

其他版本请在测试站核验。rc.47 后台的原生「测试连接」不适用于该任务插件。[旧版安装、价格与检查命令](docs/compatibility.md)

## 安装与配置

以下步骤适用于 rc.53。已有渠道从 2.0.5 或 2.1.0 升级时，先等在途任务结束，保留原插件键、渠道和旧版本，上传并激活 2.3.1 后核对原配置。[回退方法](docs/upgrade.md)

全站只上传下面的同一个文件。只使用原有视频和文字图片转发时，无需增加容器。按渠道返回绝对下载地址和文件、历史功能需要[资源增强部署](docs/resources.md)。

1. **下载单文件。** 保存 [本版本的 JS 文件](plugin.js)。若浏览器显示源码，使用「另存为」。后台只上传 `plugin.js`，无需复制文件到容器。
2. **安装并激活。** 用超级管理员进入「任务插件」`/task-plugins`，开启插件总开关，在「已安装 → 上传插件」选择文件。确认显示 **Meta**、版本 **2.3.1**、标识 `meta-muse-video`，已启用且当前版本已激活。
3. **单独创建渠道。** 进入「渠道」`/channels` →「新增」，按下表填写。只开视频时可以只选视频型号。按需添加其他模型，保存后重新打开核对。
4. **配置计费。** 在「系统设置 → 计费与支付 → 模型定价」配置对应模型、插件覆盖项、工具价格和测试模型。先核对价格再给客户分配访问权限。
5. **验证与发令牌。** 检查模型目录、渠道和分组，给客户创建受限站内令牌。客户只拿站点地址和站内令牌，Meta 官方 Key 留在渠道里。

| 后台字段 | 怎么填 |
|---|---|
| 渠道类型 / 插件 | 任务插件 / Meta |
| 上游 Base URL | `https://api.meta.ai`，不带 `/v1`、`/muse` 或其他路径 |
| 密钥 | Meta 官方原始 Key，不加 `Bearer` 前缀。编辑已有渠道时留空即可沿用 |
| 模型 | 「从上游获取」→ 勾选 → 添加 → 保存。已有渠道更换 Key 后，先保存并重新打开再获取 |
| 分组 | 与客户令牌的可用分组匹配，检查令牌的模型限制 |
| 透传请求体 | 在这条官方渠道开启，保留 `safety_identifier` 等字段。使用原模型名，映射和覆盖留空 |
| 测试模型 | 填 `muse-catalog-check`，独立设置普通按次价格 0，不加入客户模型 |
| 信任申报时长 | 公共渠道保持关闭。HTTPS 外链输入无需申报时长 |

[逐字段配置与真实目录说明](docs/configuration.md) · [文件 SHA-256](SHA256SUMS) · [New API 官方安装说明](https://docs.newapi.ai/zh/docs/plugins/installation)

## 模型范围

上游目录由当前 Meta Key 决定。**能获取、渠道已选择、客户有权限且价格已配置，是三个不同的检查点。** 不建议把返回的目录直接全选上线。

| 功能 | 模型 ID | 支持范围 |
|---|---|---|
| 文本 | `muse-spark-1.3`、`muse-spark-1.2`、`muse-spark-1.1`、`muse-ember-1.1`、`muse-ember-1.0`、`muse-wonder-1.0` | Chat Completions、Responses、Messages，普通及 SSE、函数调用、搜索 |
| 图片 | `muse-image-2.0`、`muse-image-1.0` | 生成与编辑。Image 2 流式兼容提供完成事件。Image 1 另支持 Responses 图片工具 |
| 视频 | `muse-video-2.0` | 文生、参考素材、编辑、续写、异步查询、下载、用量结算与失败退款 |
| 分割 | `sam-3.1` | 仅模拟验证单图分割。通用视频帧计费仍有限制，默认建议关闭 |
| 语音 | `muse-voice-transcribe-1.0`、`muse-realtime-voice-1.0` | 可见、可添加，本版不提供调用，请勿对客开放 |

[复制已实测的九个型号](examples/models-9.txt) · [含 SAM 的十个适配型号](examples/models.txt) · [全部请求示例](examples/README.md)

## 视频怎么收费

Meta 返回实际用量，New API 保存单价和分组倍率。按项目记录的标准价示例，输入、输出视频各 0.08 美元/秒。上线前核对[官方价格](https://dev.meta.ai/docs/pricing-rate-limits)和自己的对客售价。

在 `muse-video-2.0` 的「表达式编辑器」填写下式，再为 `meta-muse-video` 的插件专属表达式填写同一条。插件覆盖项优先，两项不会相加。按该方案将额外的请求规则倍率留空。

```text
tier("720p", (u("seconds") + u("input_video_seconds")) * 0.08)
```

| 单笔示例，倍率均为 1 | 创建预扣 | 官方用量 | 净扣费 |
|---|---:|---|---:|
| 纯文生 4 秒 | $0.32 | 输入 0 秒，输出 4 秒 | $0.32 |
| HTTPS 编辑或续写，申请输出 4 秒 | $2.72 | 输入 4 秒，输出 4 秒 | $0.64，退 $2.08 |

只要包含 HTTPS 视频，整单按 30 秒总输入加申请的输出秒数预扣。无需发送 `input_video_seconds`。成功按有效用量多退少补，失败由宿主退款。用量不全时最多追加两次只读查询，仍不全则保留预扣，进入[人工核账](docs/billing.md#外链核账)。

文本按输入、缓存和输出 Token 计费。搜索按实际查询条数收费。图片按张收费，Image 1 的 Responses 路径要配套设置图片工具价。折扣或溢价在分组设置一次。

[各型号表达式](docs/billing.md) · [七项工具价格](docs/billing.md#工具价格) · [下载离线试算页](https://raw.githubusercontent.com/LickJCR/newapi-plugin-meta/main/examples/pricing.html) · [价格配置参考](examples/prices-usd.json)

## 检查连接

**先做不生成内容的检查。** rc.53 仅在指定 `muse-catalog-check` 且普通按次价为 0 时，才用渠道行「测试连接」检查视频可见性。指定真实模型测试或批测可能收费。rc.47 使用[独立检查命令](docs/compatibility.md)。

给终端安全注入 `NEW_API_TOKEN`（站内令牌）后，在自己的网关根地址检查客户能看到哪些型号。示例域名均须替换。

```sh
export NEW_API_BASE_URL='https://gateway.example.com'
curl -fsS "$NEW_API_BASE_URL/v1/models" \
  -H "Authorization: Bearer $NEW_API_TOKEN"
```

目录检查不验证生成、下载或实扣。需要验证整条业务链路时再用下方的单笔付费示例。

## 选择客户端地址

先看程序会在 Base URL 后拼接什么。表中假设程序追加 `/videos`。网关根地址、客户端 API 前缀和后台 Meta 官方地址不可混用。

| 客户端 Base URL | 适合谁 | 创建及下载 |
|---|---|---|
| `https://gateway.example.com/v1` | 使用原版 New API 的客户 | 标准创建首包有任务 ID，缺 `type`、`seconds`。标准下载 |
| `https://gateway.example.com/muse/v1` | 只调用视频、保留 URL 前缀的客户端 | 增强创建首包，rc.53 下载需支持同站 307。rc.47 请走标准下载 |
| `https://meta-api.example.com/v1` | 希望同时使用文本、图片和标准视频路径的客户 | 管理员先配[独立 Caddy 入口](docs/caddy-docker.md)，视频创建和查询走插件，下载直接走原版 |

如果客户端自行追加 `/v1/videos`，去掉表中地址末尾的 `/v1`。某些 SDK 使用绝对路径会丢弃 `/muse` 前缀。官方视频接口使用 JSON，默认上传 multipart 的 SDK 需要单独核对。[地址选择、返回字段与限制](docs/official-api-compatibility.md)

**对接一次，九个型号共用。** 客户端若已有 Meta 官方示例，把 `https://api.meta.ai/v1` 换成专用域名的 `https://meta-api.example.com/v1`，把 `MODEL_API_KEY` 换成站内令牌。服务端的官方 Key 留在 New API。标准视频下载仍需授权。官方示例自行拼接 `/videos/{id}/content`，可一直用专用域名。直接读取 `data.url` 的程序可启用[资源增强模式](docs/resources.md)，按本次查询入口返回 HTTPS 绝对地址。

**下载域名跟随入口**　在[资源服务模式](docs/download-origins.md)下，原版渠道配置中填 `primary_domain` 和 `compat_domain`。只填域名，保存后在站长页同步渠道与历史。客户从哪个入口查询，就拿到哪个已配置入口的 HTTPS 下载地址。仅安装 JS 时，标准查询仍可能返回相对地址。

**仅需基础路径改写的站长**　已有 Docker 版 Caddy 时无需再开一个容器。可以在仓库根目录运行 `python3 scripts/render_caddy.py meta-api.example.com newapi:3000` 生成独立站点块。示例使用同一 Docker 网络内的服务名。替换成真实专用域名和内部目标，按[DNS、备份、校验、热加载和回退步骤](docs/caddy-docker.md)操作。不要把新规则直接套在通用域名上。

**多用户边界**　各客户分配独立站内用户。一个账户的多枚令牌共享个人空间。兼容站的[文件与历史](docs/files-and-history.md)默认私有，管理员可单独授予项目成员查看摘要和复用文件的权限。

### 完成第一笔视频任务

从仓库根目录运行。`scripts/muse.py` 使用上一步的**站点根地址**和站内令牌。下面的 `create` 会提交一次可能收费的任务，随后自动轮询并下载。用普通网关的增强入口时加 `--meta`，用专用 Caddy 地址时省略它。

```sh
python3 scripts/muse.py create --meta \
  --prompt 'A wooden boat floats on a calm lake at dawn.' \
  --duration 4 --ratio 16:9 --out first.mp4
```

如果已经取得任务 ID，使用 `python3 scripts/muse.py get --id "$TASK_ID" --out result.mp4` 续查。创建请求断线时先查站内记录，避免重复生成。使用官方格式的 HTTP 客户端可直接参考[创建、查询和下载命令](docs/official-api-compatibility.md#用同一套请求验证)。

[外链编辑 JSON](examples/video-https-edit.json) · [外链续写 JSON](examples/video-https-extend.json) · [文本、工具、图片与视频调用手册](docs/usage.md)

## 常见问题

| 现象 | 优先检查 |
|---|---|
| 上传提示未知字段 `channelConfig` | 确认下载的 JS 是 2.3.1，检查宿主版本，按 [rc.47 视频模式](docs/compatibility.md)安装 |
| 官方目录偶尔为空或少了视频 | 保存并重开渠道，确认团队、Key、模型权限和出口。不要用空结果覆盖已有勾选 |
| 后台可见，客户的 `/v1/models` 没有 | 检查模型是否已加入并保存、渠道启用、分组、令牌白名单及价格 |
| 点测试报 `model_price_error` | 视频使用任务表达式。用独立零价的目录检查，保留视频原定价 |
| 创建后没有 `type` 或 `seconds` | 检查实际 URL。原版首包固定，选择增强入口或专用域名 |
| 资源访问返回 428 | 在主站管理页查看或复制一次该 Key。仍失败请核对[绑定和 Caddy 规则](docs/resources.md#绑定与排障) |
| 下载返回 307、401 或 404 | 只向可信本站发送站内令牌。优先用原站 `/v1/videos/{id}/content`，检查任务归属和状态 |
| 成功后仍显示 30 秒预扣 | 按任务号合并扣费和退款行，检查两项官方用量及[异常记录](examples/video-reconcile.sql) |

## 网络出口

只有在对照测试确认需要时才调整出口。已有可用 IPv6 的 Docker 主机见[安装、检查、更新和卸载](docs/ipv6.md)。仅有 IPv4 时可在 Meta 渠道填[独立 SOCKS5H 地址](docs/proxy.md)。这些设置影响网关访问 Meta 的路径。上面的 Caddy 规则只处理客户访问网关时的路径。

## 验证与维护

2.3.1 在原版 rc.47 和 rc.53 分别通过 222 和 373 项离线插件用例。rc.53 资源版通过新旧 Key 绑定、双入口、按用户切换隔离和每分钟 1 次的模型限流对照。生产验证无新增身份探针、HTTP 400 或消费记录。[本版验收范围与复测](docs/history/34-密钥自动绑定与限流验收.md)

2.3.0 资源服务使用 rc.53，已在[隔离环境](docs/history/32-独立SQLite与逐用户隔离.md)验证带文件迁移、浏览器管理页及模拟编辑和续写。[生产升级与 Mac 实测](docs/history/33-独立资源服务生产升级与实测.md)核对了 14 条历史任务、双入口下载、按账号切换规则、跨 Key 拒绝，以及真实文生视频和文件编辑两笔扣费。

v2.1.0 在 rc.47 通过 222 项运行时检查，在 rc.53 通过 373 项。rc.53 正式站有九模型 86 笔真实请求记录，含两笔外链视频退款。正向补扣、缺用量和审核失败使用模拟上游。后续另经 Docker Caddy 完成[九模型 9 笔公网实测](docs/history/29-Caddy九模型实测.md)，两张图片和 10 秒视频解码通过，站内净扣 447,604 额度。两轮账单分开记录。

[版本变更](CHANGELOG.md) · [复测方法](tests/README.md) · [逐笔脱敏账单](tests/evidence/live-210.csv) · [历史开发记录](docs/history/README.md) · [升级和回退](docs/upgrade.md)
