# Meta Resources 手工安装与使用

站长可在主站 `/meta-admin/users` 设置[浏览器播放副本](playback-previews.md)。向导负责创建独立缓存目录。手工 Compose 使用新版镜像并取消 `./previews:/previews` 那一行的注释，须先准备权限 0700、属主 65532:65532 的独立空目录。旧版纯 Go 精简镜像不含编码器，不要为它挂载此目录。

**初次部署的站长**　推荐从[完整版安装和维护](full-install.md)开始。下文保留独立 Compose 和已有 Caddy 的手工做法。两套方式请选择一套管理同一站点。

**只取前两个字节**　一键管理的 2.3.13 完整版可以在主站[按原渠道补授权](channel-management.md#从原版渠道页面接入已有渠道)，选择出口后[验证短读](usage.md#验证两字节短读)。独立探测默认关闭。网页凭据加密保存，兼容旧版独立只读文件。原版渠道上的 SOCKS5H 可以[授权自动继承或手动同步](playback-routing.md)。下文的[手工 Compose 模板](../deploy/resources/compose.yaml)默认没有挂载网页凭据目录或启用独立探测。不要对同一站点同时运行两套安装方式。

**视频分段与短时播放缓冲**　[同一份镜像](video-range.md#播放缓冲)在两个域名间合并同一把站内 Key 的分段请求。独立 Compose 部署在资源服务的 `environment` 下设置 `META_PLAYBACK: "on"` 或 `"off"`，按原编排重新构建和创建资源容器。查看统计请在同一 Compose 目录执行 `docker compose exec -T meta-resources /meta-resources playback-stats`。一键管理的站点请用 `./meta`，勿直接改生成的 Compose。

**运行时只需一个独立的资源容器。** 内嵌 SQLite 放在挂载目录。New API 保留自己的用户、令牌、渠道、任务、价格和日志，资源容器不需要它的数据库地址、账号、表、视图或函数。资源服务按 [MIT](../resources/LICENSE) 提供。

| 可接受的安装步骤 | 能提供的功能 |
|---|---|
| 只上传 [plugin.js](../plugin.js) | 原版 rc.53 转发、异步视频、站内鉴权计费和已有任务。rc.47 支持视频与同步图片任务 |
| 再配官方 Caddy | 客户从专用域名用标准路径获取增强回包。用[基础模板](../deploy/compatibility/caddy/Caddyfile.example) |
| rc.53 使用资源容器和[完整模板](../deploy/resources/Caddyfile.example) | 本站文件、视频引用、历史、两个下载域名、逐用户隔离、显式项目授权 |

当前资源功能按原版 [rc.53](https://github.com/QuantumNous/new-api/tree/v1.0.0-rc.53) 验收。rc.47 未验证用于绑定的后台接口，不应开启这套隔离。2.2.0 用户请先看[迁移步骤](resource-migration.md)，勿直接把新容器指向空目录并开放流量。

## 1. 设置原版后台

1. 保留插件内部标识 `meta-muse-video`。按[安装说明](installation.md)上传并激活与本版配套的插件。保留原渠道和价格，确认测试令牌有权使用 `muse-video-2.0`。上游填 Meta 官方地址和官方 Key。下载域名在[渠道配置](download-origins.md)填写。
2. 新安装无需为身份校验添加「请求处理」实例。从 2.3.0 升级时按[原地升级步骤](upgrade.md#从-230-升级资源版)操作。原有实例与配置可以原样保留，兼容钩子只放行。
3. 确认站长可在主域名登录，反代 HTTPS 的站点应已将其完整源加入原版 `SESSION_COOKIE_TRUSTED_URL`。保留现有可信域名和 Cookie 安全策略。请使用原版控制台的 Bearer 会话，令牌管理页必须经主站 Caddy 访问。

### 绑定与排障

这里绑定的是 **New API 站内 Key**。渠道内的 Meta 官方 Key 与这张绑定表无关。每个站点使用自己的资源容器、SQLite 和本地随机密钥。客户遇到 `428 key_binding_required` 可先按[主站补绑和只读验证](usage.md#遇到-428-怎么办)操作。

| 场景 | 实际流程 |
|---|---|
| 新建 Key | 创建记录后，在主站查看完整 Key 时，原版控制台调用 `POST /api/token/{id}/key` 或 `POST /api/token/batch/keys`。资源服务用同一会话向 `GET /api/user/self` 核实用户。只处理原版成功返回的令牌，原版审计和鉴权照常运行。单纯创建、列出掩码或从剪贴板读取不触发绑定 |
| 有记录的旧 Key | 校验通过后首次读 `GET /api/log/token`。只有返回记录均指向同一有效用户 ID、令牌 ID 时才补绑。该接口只查询当前令牌，与站长同步任务索引相互独立 |
| 已绑定 Key | 每次访问文件、视频和历史先检查原版 `GET /v1/models` 的有效性与视频权限，再按本地记录和该用户策略授权。绑定没有永久授权效果 |
| 未绑定且原版令牌日志为空 | 返回 `428 key_binding_required`。空结果在本进程内最多缓存 10 分钟，同一把 Key 的并发查询合并。查看完整 Key 并绑定成功后立即生效。仅等缓存过期不会补出缺失的日志 |
| 状态异常 | 401 核对密钥或会话，403 核对用户及视频权限，404 核对资源归属。429 等待原版接口限流恢复。503 检查内部链路、SQLite、归属冲突及配对密钥。冲突记录不会被覆盖 |

**站长排查**　在浏览器网络面板只查看主站获取完整密钥请求的响应头。无需导出请求和响应。可运行 `docker compose exec -T meta-resources /meta-resources verify` 查看总绑定数和历史补绑数。

| 查看密钥的响应头 | 下一步 |
|---|---|
| `X-Meta-Binding: bound` | 已登记原版实际返回的 Key。用同一把有视频权限的 Key 做[只读验证](usage.md#遇到-428-怎么办) |
| `X-Meta-Binding: pending` | 原版可能已返回密钥，但绑定尚未确认。核对原版业务响应、账号会话、资源存储和身份冲突 |
| 未见这个响应头 | 刷新页面再查看，确认发出了获取完整 Key 的 POST。若有请求，检查主站 [Caddy 的查看规则](../deploy/resources/Caddyfile.example#L54-L63)、外层代理和资源服务，确认没有直达原版端口或丢掉响应头 |

**权限和日志**　启用这套功能意味着自管资源容器会短暂处理主站查看接口返回的完整 Key 和登录会话。只部署可信镜像。禁止记录请求头、响应体和完整密钥，勿将查看接口转发给第三方。资源库绑定表只写入 HMAC-SHA256 指纹、原版用户与令牌 ID、来源和创建时间。客户端传入的用户、令牌编号或名称不作为授权依据。主站的两条查看规则覆盖所有站内令牌，包含非视频 Key。原版常规登录、创建 Key、列表、编辑和删除接口沿用原入口。

**限流边界**　身份校验不再调用 `POST /muse/v1/check`。历史列表和增强详情完成本地归属检查后，使用原版 `GET /v1/videos/{id}` 读状态。资源访问不扣模型请求次数，原版 API、管理接口、网关或 IP 仍可能限流。模型提交继续执行原本的计费和限流。显式调用目录检查和纯插件模式的原生路径不在本保证内。不要关闭错误日志或提高全站限额。

### 发放程序如何自动绑定

**分发商可以在发 Key 时完成绑定，下游客户无需再操作。** 如果旧 Key 也归发放账号所有，已有发放程序可以在该账号授权下补办。完整版安装器不会代替全站用户批量读取密钥。

1. 让发放程序通过**已接入完整版的 HTTPS 主站**调用原版接口，沿用令牌所属账号有权查看密钥的登录会话。只创建令牌或读取掩码列表不会触发绑定。不要将后台会话交给下游客户端。
2. 在正常领取完整 Key 时调用下表的一种接口。Resources 会用同一会话核对账号，并为原版实际返回的令牌登记归属。已经通过这个入口领取成功时，无需为绑定再请求一次。

| 原版 rc.53 主站接口 | 如何确认成功 |
|---|---|
| [单把](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/controller/token.go#L176-L194) `POST /api/token/{id}/key` | 用所属账号的令牌编号替换 `{id}`，核对 HTTP 200、`success=true`、返回了 `data.key` 和响应头 `X-Meta-Binding: bound` |
| [批量](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/controller/token.go#L519-L550) `POST /api/token/batch/keys` | 请求体示例 `{"ids":[12,34]}`，每批最多 100 个编号。核对 HTTP 200、`success=true` 和 `bound`，再逐项比对 `data.keys` 的编号。未返回的编号不能算作已绑定 |

程序只记录处理结果，不记录密钥、会话或响应正文。遇到 `pending` 或缺少响应头按上表排查，遇到 429 等待限流恢复。不要为了补绑循环请求完整密钥。

**为什么有些旧 Key 需要账号授权？** 原版 rc.53 的[用量接口](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/controller/token.go#L245-L278)不返回账号和令牌这两个编号。如果[这把 Key 的日志](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/model/log.go#L136-L144)也为空，Resources 无法判断未绑定的 Key 有权访问谁的资源。此时需要所属账号授权获取一次完整 Key。不能根据同名令牌、同组用户或客户传入的编号推测归属。[绑定实现](../resources/identity.go#L172-L331) · [自动绑定验收记录](history/34-密钥自动绑定与限流验收.md)

## 2. 安装资源容器

使用 Linux Docker、Compose v2 和 [Caddy 官方镜像](https://hub.docker.com/_/caddy)。在服务器检出同一版本的全部文件，在项目根目录执行 `sha256sum -c SHA256SUMS`。先核实 [compose.yaml](../deploy/resources/compose.yaml) 的网络、上游地址和卷。一个站点独占一个数据目录，单实例运行，文件系统需支持 SQLite 锁和 WAL。不要让多个 New API 站点复用一个 SQLite，尤其不要把不同站点的相同数字 ID 视为同一个用户。

- **普通 Docker 网络**。建议单设一条只连接 Caddy、New API 与资源服务的私网，替换 Compose 底部的 `newapi-network`。设置 `NEW_API_URL=http://newapi:3000` 指向原版内网服务。Caddy 的默认目标是 `newapi:3000` 和 `meta-resources:8080`。按现有部署调整服务名和可信代理范围。容器不需要接入数据库网络。
- **宿主网络 Caddy**。保留原版回环监听。按下方的套接字方案接入。只有 Caddy 能把外部请求转给资源服务。主站、其他域名、其他反向代理和负载均衡节点都要遵守同样的路由。禁止直连 New API 公开端口绕过权限。

首次安装以 root 在项目根目录执行。初始化脚本创建 `deploy/resources/data`，属主 `65532:65532`，权限 0700。构建镜像并在 `/data/meta.db` 初始化私有 SQLite。已存在的数据库不会被重建。

```sh
sh scripts/init-resources.sh
cd deploy/resources
docker compose run --rm --no-deps -T meta-resources verify
docker compose up -d --no-build
docker compose exec -T meta-resources /meta-resources health
```

升级或重建容器时保留整个 `data` 目录，只执行 `docker compose up -d --build`。挂载错误、数据库丢失或版本不符会停止启动。health 只确认本地服务状态，实际验收仍要使用站内令牌。

### 宿主网络 Caddy 的附加步骤

在初始化前处理。示例假设官方 Caddy 以 root 运行，`/config` 已映射到宿主持久目录。先在该目录下创建套接字专用子目录。

```sh
export CADDY_LINK=/absolute/path/to/caddy/config/meta-link
install -d -o root -g 65532 -m 0750 "$CADDY_LINK"
```

在 `deploy/resources/.env` **合并** 以下设置，保留已有的项目名和其余配置，替换绝对路径。

```ini
COMPOSE_FILE=compose.yaml:host-network.yaml
CADDY_LINK=/absolute/path/to/caddy/config/meta-link
```

把 [host-bridge.Caddyfile](../deploy/resources/host-bridge.Caddyfile) 追加到 Caddyfile 顶层，替换其中的 `127.0.0.1:18080` 为原版实际地址。模板只将资源服务发布到 `127.0.0.1:18082`。Caddy 中设置 `META_RESOURCES=127.0.0.1:18082`、`NEW_API_UPSTREAM=127.0.0.1:18080` 或直接替换模板中的目标地址。管理接口按路径放行，仍要求 New API 原生鉴权。套接字的父目录只容许受信进程进入。使用 `curl -fsS http://127.0.0.1:18082/healthz` 检查。

## 3. 配置两个入口

将[资源模板](../deploy/resources/Caddyfile.example)的两个示例域名改成自己的主站与兼容站，合并现有 TLS、IP 处理、限流和无关路由。先校验配置，按现有方式重载。使用标准管理接口的官方 Caddy 可参考[操作步骤](caddy-docker.md)。管理接口关闭时沿用原站重载办法。

- 主站保留原版创建回包，兼容站将 `/v1/videos` 的创建和查询改写为 `/muse/v1/videos`。两个入口的读取、内容下载、编辑和续写都受权限控制。原版通用任务、插件前缀路径和制品下载也需经过检查。请保留模板中整组匹配器。主站还需合并 `@metaKeyReveal` 及相应的 `handle`，宿主网络另合并私有套接字的 `@reveal` 与 `@edge`。此模式下资源容器中断会影响这两个查看完整 Key 的操作。
- **禁止资源故障时回退到原版直读**。受保护路径在资源服务故障时会报错。主站通用视频任务入口也经过它，其他视频服务商的请求共用这段代理。非 Meta 任务由原版身份和任务接口确认后转发。该入口对通用任务的匿名下载授权更严格，依赖免登录制品链接的站点应先验证。文本、图片和普通后台页面仍直接走原版。
- 主站用户登录控制台，进入 `https://主站域名/meta-admin/users`。点击「同步渠道与历史」。这个页面由资源容器提供，在同域下复用原版站长会话，无需粘贴管理令牌。保存下载域名或调整渠道后再同步。站长同步会读取渠道、任务和消费日志。未绑定的 Key 可单独读取本令牌的日志。启用中的官方渠道域名不相同时，未确认渠道的任务沿用原链接，待同步后精确匹配。
- 同步不会改动原版任务或账单。新提交成功后资源服务立即记录站内任务号和创建人。任务详情与下载继续使用调用方的站内 Key 向原版核验。若提交成功但索引写入异常，保留任务号并检查 `X-Meta-Index: sync-required`，修好存储后执行同步。不要自动重发付费创建请求。

## 4. 每个用户单独设置

用站长账号进入主站的 `/meta-admin/users`，输入 New API **用户 ID**，点击「查询用户」，核对用户名，再选择模式并保存。重新查询确认。此页独立于原版用户列表。不会更改账号备注、数据库或原版前端。

| 模式 | 一个账号的 Key A 和 Key B |
|---|---|
| 账号级 `account`，默认 | 两把有效 Key 可用本人全部文件及视频历史，包括只确认账号的旧记录 |
| 密钥级 `token` | 只允许创建资源的原令牌 ID。其他 Key 无法通过列表、直接 ID、游标、内容、删除、引用、编辑或续写取得资源。无令牌证据的历史隐藏 |

权限按本站用户 ID 和原版令牌 ID 判断，均要求有效密钥和视频权限。切换只变更规则与审计记录。密钥级暂停该用户参与的项目共享，包括其他人读取其已分享文件。恢复账号级后原项目授权重新生效。删 Key 后新建同名 Key 具有不同 ID。已下载的文件无法收回，进行中的请求以当次鉴权为准。原版账号控制台与管理员管理 API 仍按原版权限工作。站内同一把 Key 后面的不同使用者无法区分。

也可在 `deploy/resources` 使用宿主机管理权限操作。命令行直接按数字 ID 操作，先对照原版用户列表，站长页面会额外核实用户名。

```sh
docker compose exec -T meta-resources /meta-resources policy 101
docker compose exec -T meta-resources /meta-resources policy 101 token
docker compose exec -T meta-resources /meta-resources policy 202 account
docker compose exec -T meta-resources /meta-resources verify
```

## 项目授权

仅账号级支持。两个账号都要先成为成员，再由管理员逐个授权。`read` 只读描述与摘要，`reuse` 额外允许下载及引用文件。使用以下示例前替换用户和资源 ID。移除资源所有者的成员资格会撤销其项目分享。

```sh
docker compose exec -T meta-resources /meta-resources member team_a 101 reuse
docker compose exec -T meta-resources /meta-resources member team_a 202 read
docker compose exec -T meta-resources /meta-resources share team_a 101 file-123456789012345678901234 add
docker compose exec -T meta-resources /meta-resources share team_a 101 task_example add
docker compose exec -T meta-resources /meta-resources share team_a 101 task_example remove
docker compose exec -T meta-resources /meta-resources member team_a 202 remove
```

## 容量与备份

默认每个文件 16 MiB、每账号 256 MiB、全站文件 4 GiB。容量按账号累计，多把 Key 共用。文件按原过期时间失效，后台每十分钟清理一次。SQLite 数据页、WAL、备份和请求内存另计。SQL 只在本机独立 SQLite 中执行。配置目录权限、主机加密和备份权限，避免公开文件和迁移导出。首次启动会在同一挂载目录创建 `meta.db.binding-key`，默认权限 0600，服务用户 65532。已绑定的库遇到缺失或错配会拒绝启动。停写、停止容器后备份整个挂载目录（含配对文件），恢复时对照同一 New API 实例和用户、令牌 ID，并运行 `verify`。不要只复制运行中的 `meta.db`。

[客户端协议](files-and-history.md) · [迁移与回退](resource-migration.md) · [测试记录与限制](history/32-独立SQLite与逐用户隔离.md)
