# Meta Resources 安装与运维

[客户端文件与历史接口](files-and-history.md) · [渠道域名](download-origins.md) · [项目授权](#项目授权) · [上线证据](history/31-通用插件与资源服务.md)

## 先选部署方式

| 目标 | 站长需要安装什么 |
|---|---|
| 原版标准接口和 `/muse/v1` 视频增强 | 上传通用插件即可 |
| 兼容域名保留 `/v1/videos`，拿到增强创建结果 | 通用插件 + [官方 Caddy 容器](https://hub.docker.com/_/caddy)，使用[基础模板](../deploy/compatibility/caddy/Caddyfile.example) |
| 双域名绝对下载地址、个人文件、文件引用、历史和授权共享 | 同一个插件 + 同一个 Caddy + 一个 [Meta Resources 容器](../resources)，使用[资源模板](../deploy/resources/Caddyfile.example) |

资源服务目录以 [MIT](../resources/LICENSE) 开源，提供 Dockerfile 和 Compose，站长从固定版本自行构建。没有要求登录第三方镜像仓库或安装 Python。一个站点只需一套资源服务，多条 Meta 官方渠道共用。原版 New API 继续管理登录、站内令牌、模型、路由、任务、官方凭据、计费与下载。整个方案不需要重编译 New API。

**适用环境**　以下按 Linux Docker、Compose v2 或更新版、原版 rc.53、已有 PostgreSQL 16 主库编写。日志库和 Redis 保持原状。资源表建在业务库的独立 `meta_resources` schema，文件内容以 `bytea` 存储。本版没有适配 MySQL 或 SQLite。没有主库管理员权限时可以先用前两档。不要将普通 HTTP 数据库连接跨公网传输。

## 第一步　记录现状

1. 在 1Panel「容器」找到 PostgreSQL 容器名、数据库服务名、New API 服务名、内网端口、共享的 Docker 网络名。查看 Caddy 编排的网络模式和 Caddyfile 映射位置。在服务器终端也可以运行以下只读命令。
2. 确认没有在途任务。记录站点、当前激活版本、原模型、分组、价格、渠道、主库备份与恢复路径。备份 Caddyfile。按[基础教程](caddy-docker.md)准备两个 HTTPS 站点和证书。不要在原站重复粘贴一个同名站点块。
3. 从项目根目录操作。示例名均要替换。检查 `resources/schema.sql` 后再执行。初始化需要数据库所有者有创建角色权限，容器内 PostgreSQL 本地连接应已有合规鉴权。脚本不读取管理员密码。

```sh
docker ps --format '{{.Names}} {{.Image}}'
docker network ls
git clone --branch v2.2.0 --depth 1 https://github.com/LickJCR/newapi-plugin-meta.git
cd newapi-plugin-meta
sha256sum -c SHA256SUMS
export PG_CONTAINER=my-postgres
export PG_ADMIN=my_db_owner
export PG_DATABASE=my_newapi_db
export PG_HOST=postgres
docker inspect "$PG_CONTAINER" --format '{{range $name, $net := .NetworkSettings.Networks}}{{$name}}{{println}}{{end}}'
```

`PG_CONTAINER` 是容器名，`PG_HOST` 是同一私有网络内资源容器能解析的数据库 DNS 名，`PG_ADMIN` 和 `PG_DATABASE` 取自现有主库。不要把整个数据库连接串贴到工单。

## 第二步　初始化与构建

在服务器以 root 执行。先确认数据库中没有无关的 `meta_resources` schema 和同名角色。脚本只给专用角色授予资源表所需权限、一个按令牌指纹查询用户的受限函数和一份视频只读视图。不会给它 `public.channels`、`users`、`tokens` 或 `tasks` 的读取权限。原表结构不变。

```sh
sh scripts/init-resources.sh
cd deploy/resources
```

脚本在 `deploy/resources/secrets/database` 生成专用登录信息，属主为容器 UID 65532。安全备份这个文件。不要提交 Git 或用 `cat` 展示。已有角色却丢了文件时脚本会停止，先找回原有文件。多套站点共用一个 PostgreSQL 集群时需独立规划角色、数据库和权限，本脚本面向一套独立主库。

在 1Panel 文件编辑器打开 `deploy/resources/compose.yaml`，替换最下方的 `newapi-network`。下面两种网络模式选其一。生产避免把整个源码目录挂进容器。

### A　Caddy、资源容器和 New API 在同一 Docker 私有网络

检查 `NEW_API_URL` 是否为原版 New API 内网地址，例如 `http://newapi:3000`。不得指向公网兼容入口，否则会循环。资源容器没有公网端口。使 Caddy 和资源容器的来源都在 New API 的可信代理范围内，避免信任任意客户端提供的转发头。若原站只信任宿主网关地址，请采用下一种方式或先规划精确的私有代理地址。

```sh
docker compose config -q
docker compose up -d --build
docker compose ps
docker compose exec -T meta-resources /meta-resources health
```

### B　Caddy 用 host 网络，New API 仅发布到 127.0.0.1

这种方式保留原版 New API 的可信代理配置。Caddy 容器的 `/config` 需要已经映射到持久目录。创建一个只给 Caddy 和资源容器使用的子目录。以下示例以 root 身份运行的官方 Caddy 和默认 Docker UID 映射为准。

```sh
export CADDY_LINK=/absolute/path/to/caddy/config/meta-link
install -d -o root -g 65532 -m 0750 "$CADDY_LINK"
printf 'COMPOSE_FILE=compose.yaml:host-network.yaml\nCADDY_LINK=%s\n' "$CADDY_LINK" > .env
docker compose config -q
docker compose up -d --build
curl -fsS http://127.0.0.1:18082/healthz
```

已有 `.env` 时手动合并两行。`host-network.yaml` 只把资源入口发布到 `127.0.0.1:18082`。把 [Unix 套接字配置](../deploy/resources/host-bridge.Caddyfile) 追加到 Caddyfile 顶层，替换其中的 `127.0.0.1:18080` 为本机 New API 实际地址。只挂这个专用子目录，保持父目录不可供非授权用户遍历。不要将它替换成公网监听。内部请求按原路径回到 New API，原版收到的客户端地址由 Caddy 写入。健康检查仅证明资源数据库可访问，还需要下方的带令牌验收。

## 第三步　调整 Caddy

[资源模板](../deploy/resources/Caddyfile.example) 是两个站点的示例，替代旧的兼容站点块。全局选项、证书、CDN、原站访问控制、其他渠道和原反代配置按原站保留。原站仅合并 `@metaSingle` 和相应的 `handle`，将原有反代放入兜底 `handle`。顶层 `(meta_resource_route)` 段只放一次。对已有的 CDN 先核实实际客户端地址，示例按 Caddy 直连终端编写。

| 模板中的整段文字 | 模式 A | 模式 B |
|---|---|---|
| `gateway.example.com` 与 `meta.example.com` | 分别替换为主站和兼容站 | 同左 |
| `{$META_RESOURCES:meta-resources:8080}` | 默认指向 Compose 服务 | 替换为 `127.0.0.1:18082` |
| `{$NEW_API_UPSTREAM:newapi:3000}` | 默认指向原版内网服务 | 全部替换为原版回环地址，例如 `127.0.0.1:18080` |

模式 B 另加上一步的套接字块。模板为原站单任务读取增加主备逻辑，使用 `lb_policy first`、`lb_try_duration 1s` 和 `fail_duration 5s`，首选资源服务，连接不可用时退回同机 New API。只限 GET。不要给视频创建开启自动重试。用官方 Caddy 镜像校验完整候选文件，再按[备份和热加载步骤](caddy-docker.md)加载。不要重建 New API 或重新导入主库。

```sh
docker exec -i my-caddy caddy validate --config - --adapter caddyfile < /absolute/path/to/Caddyfile.candidate
```

## 第四步　上传和验收

上传项目根目录的 `plugin.js`，激活 2.2.0，在原渠道填写[两个域名](download-origins.md)。只使用站内令牌验收。未授权读文件和历史应返回 401。主站其他非视频路径应保留原行为。核对两个站的模型目录、同一历史任务的下载地址、文件上传、内容、删除和删除后的 404。至少用两个独立用户检查不可互读，另外用受限 IP 的测试令牌验证代理链路。

有 Python 和 requests 的维护机可选跑 `python3 tests/resources_smoke.py gateway.example.com meta.example.com`。先通过安全渠道设置环境变量 `NEW_API_TOKEN`。该工具会读取本人历史、下载一条已有视频并上传后删除测试文件，不发起生成。插件安装和服务运行均不依赖它。

## 项目授权

默认个人空间。项目清单由数据库管理员维护。没有后台共享按钮。创建共享必须有资源所有者同意。示例中的 101、202 代表两个不同的 New API 用户。以下授权只在已审核的具体资源上生效，绝不会按整个上游项目自动开放。

```sql
BEGIN;
INSERT INTO meta_resources.members(project,user_id,can_reuse)
VALUES ('team_a',101,true), ('team_a',202,false);
INSERT INTO meta_resources.shares(project,owner_id,resource)
SELECT 'team_a',owner_id,id FROM meta_resources.files WHERE owner_id=101 AND id='file-REPLACE';
INSERT INTO meta_resources.shares(project,owner_id,resource)
SELECT 'team_a',owner_id,id FROM meta_resources.video WHERE owner_id=101 AND id='task_REPLACE';
COMMIT;
```

确认每个授权的 INSERT 影响一行。成员用 `X-Meta-Project: team_a` 查看。普通成员只读元数据。以下两条为不同管理操作，按需单独执行。授权内容访问意味着允许对方下载并自行保留副本。

```sql
UPDATE meta_resources.members SET can_reuse=true WHERE project='team_a' AND user_id=202;
```

```sql
DELETE FROM meta_resources.members WHERE project='team_a' AND user_id=202;
```

移除成员会撤销其本人的项目访问和由该成员作为所有者授予项目的分享。已下载的副本、已交付的输入和运行中的生成无法收回。视频共享只提供任务摘要，不授予下载、续写、删除或查看原提示词的权限。

## 备份、扩容和回退

- 用主库完整备份覆盖 `meta_resources`，同时单独保护角色凭证。备份现在可能包含客户原始媒体。设定访问权限、保留周期、加密和删除政策。恢复时保留原用户 ID 对应关系，避免把资源恢复到无关站点。站内删除不会立即擦除历史备份。
- 默认单文件 16 MiB、每个站内账户 256 MiB、全站 4 GiB。调整 Compose 中的字节数后仅重建资源容器。单文件上限 50 MiB，单次引用合计最多 48 MiB，最终还受 New API 请求体、Caddy、插件和模型限制。监控磁盘、WAL、备份体积、数据库连接和容器内存。清理到期文件的任务在启动时和每 10 分钟执行一次。过期即不可读。
- 401 或 403 先核实令牌余额、模型权限、用户状态和代理来源。404 先核实域名、权限、项目、文件到期和站点路由。503 核对 `docker compose ps`、数据库权限、内部套接字及网络。健康检查成功仍可能有 New API 链路错误。不要在代理日志中记录授权头、表单或请求体。
- 回退时先还原 Caddyfile，校验并热加载，再按[回退说明](upgrade.md)恢复旧插件。`docker compose stop meta-resources` 只停止额外组件，保留 schema、文件、授权和凭据。不要因回退插件覆盖整个生产数据库。
