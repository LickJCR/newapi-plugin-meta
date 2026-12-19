# Meta Resources 2.3.0 安装与使用

**运行时只需一个独立的资源容器。** 内嵌 SQLite 放在挂载目录。New API 保留自己的用户、令牌、渠道、任务、价格和日志，资源容器不需要它的数据库地址、账号、表、视图或函数。资源服务按 [MIT](../resources/LICENSE) 提供。

| 可接受的安装步骤 | 能提供的功能 |
|---|---|
| 只上传 [plugin.js](../plugin.js) | 原版 rc.53 转发、异步视频、站内鉴权计费和已有任务。rc.47 仅用视频模式 |
| 再配官方 Caddy | 客户从专用域名用标准路径获取增强回包。用[基础模板](../deploy/compatibility/caddy/Caddyfile.example) |
| rc.53 再启用请求处理实例，使用资源容器和[完整模板](../deploy/resources/Caddyfile.example) | 本站文件、视频引用、历史、两个下载域名、逐用户隔离、显式项目授权 |

当前资源功能按原版 [rc.53](https://github.com/QuantumNous/new-api/tree/v1.0.0-rc.53) 验收。rc.47 未验证身份钩子，不应开启这套隔离。2.2.0 用户请先看[迁移步骤](resource-migration.md)，勿直接把新容器指向空目录并开放流量。

## 1. 设置原版后台

1. 保留插件内部标识 `meta-muse-video`。按[安装说明](installation.md)上传、激活 2.3.0。保留原渠道和价格，确认测试令牌有权使用 `muse-video-2.0`。上游填 Meta 官方地址和官方 Key。下载域名在[渠道配置](download-origins.md)填写。
2. 在管理后台打开「请求处理」`/request-processing`。新增一个实例，选择 **Meta**，例如命名为「Meta 资源身份」。启用实例。范围选择全部渠道，模型选择指定模型，只勾选 `muse-video-2.0`。保留其他实例，保存后重新打开核对。请勿用示例覆盖整份实例列表。
3. 这一步使原版在任务提交前调用插件的 `ingress`。身份由原版 TokenAuth 验证。资源服务先检查 `GET /v1/models`，再以随机校验值向内部 `POST /muse/v1/check` 请求身份。此专用请求以带校验值、用户 ID、令牌 ID 的 `400 request_rejected` 结束，不生成任务，不请求 Meta。没有校验值的普通目录检查行为不变。服务只接受同一次请求的精确回执。禁用实例、回执异常或无法鉴权时拒绝访问。内部请求会占用原版限流配额，访问日志可能出现 400。
4. 确认站长可在主域名登录，反代 HTTPS 的站点应已将其完整源加入原版 `SESSION_COOKIE_TRUSTED_URL`。原版会验证会话刷新请求的来源。保留现有可信域名和 Cookie 安全策略。

**运维提示**　rc.53 会为上述身份校验写入类型 5 的错误日志，额度为 0。统计失败率时可把内部 `POST /muse/v1/check` 且回执含 `request_rejected` 和 `meta_identity` 的记录单列，结合资源请求的最终状态判断。不要忽略所有 400。若用户收到 503，检查实例启用、令牌权限、原版限流和内部连接。参见[生产实测](history/33-独立资源服务生产升级与实测.md)。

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

- 主站保留原版创建回包，兼容站将 `/v1/videos` 的创建和查询改写为 `/muse/v1/videos`。两个入口的读取、内容下载、编辑和续写都受权限控制。原版通用任务、插件前缀路径和制品下载也需经过检查。请保留模板中整组匹配器。
- **禁止资源故障时回退到原版直读**。受保护路径在资源服务故障时会报错。主站通用视频任务入口也经过它，其他视频服务商的请求共用这段代理。非 Meta 任务由原版身份和任务接口确认后转发。该入口对通用任务的匿名下载授权更严格，依赖免登录制品链接的站点应先验证。文本、图片和普通后台页面仍直接走原版。
- 主站用户登录控制台，进入 `https://主站域名/meta-admin/users`。点击「同步渠道与历史」。这个页面由资源容器提供，在同域下复用原版站长会话，无需粘贴管理令牌。保存下载域名或调整渠道后再同步。只在站长操作时读取渠道、任务和消费日志。启用中的官方渠道域名不相同时，未确认渠道的任务沿用原链接，待同步后精确匹配。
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

默认每个文件 16 MiB、每账号 256 MiB、全站文件 4 GiB。容量按账号累计，多把 Key 共用。文件按原过期时间失效，后台每十分钟清理一次。SQLite 数据页、WAL、备份和请求内存另计。SQL 只在本机独立 SQLite 中执行。配置目录权限、主机加密和备份权限，避免公开文件和迁移导出。停写、停止容器后备份整个挂载目录，恢复时对照同一 New API 实例和用户、令牌 ID，并运行 `verify`。不要只复制运行中的 `meta.db`。

[客户端协议](files-and-history.md) · [迁移与回退](resource-migration.md) · [测试记录与限制](history/32-独立SQLite与逐用户隔离.md)
