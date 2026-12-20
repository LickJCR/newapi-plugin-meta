# 完整版安装与日常维护

适合已经有一套 **Docker 版 New API v1.0.0-rc.53**、想同时提供文件、视频历史和用户隔离的站长。这里的“一键”指一个管理入口，按提示确认后自动构建和部署。先准备好原版站、域名及 Meta 官方 Key。向导不创建云主机、不代购 Key、不修改 New API 源码，也不连接它的数据库。

- 已有原版站，首次加完整版，按下方第 1 至 5 步操作。
- 只要模型转发和视频，不需要文件库，直接[后台上传插件](installation.md)即可。rc.47 沿用[视频模式](compatibility.md)。
- 已有手工部署的资源库，先看[原部署升级](upgrade.md)和[迁移说明](resource-migration.md)。**不要在同一入口新建空库替代原库。** 向导管理它自己创建的站点，无法根据容器名自动接管其他部署。
- 使用新向导安装或升级时，镜像构建包含 FFmpeg 和 x264，首次构建需要额外时间和联网下载。保持播放缓冲开启时会在站点下建立单独的 `previews/` 目录，按需生成浏览器播放副本。默认上限 5 GiB，实际生成才占空间，缓存不在业务备份中。要关闭或按用户配置，参阅[播放优化](playback-previews.md)。

## 1. 先分清三个地址和两把 Key

| 用途 | 示例 | 谁填写 |
|---|---|---|
| 现有 New API 主站 | `gateway.example.com` | 站长用来登录、管理用户和复制站内令牌 |
| 新增的 Meta 兼容入口 | `meta.example.com` | 客户端按[调用方式](official-api-compatibility.md)填写，发请求给你的站点 |
| 官方上游 | `https://api.meta.ai` | 自动模式写入原版渠道 |
| Meta 官方 Key | 由站长自己申请 | 只交给站长向导或原版渠道，不分发给客户 |
| 站内 Key | 在主站「API 密钥」`/keys` 新建 | 客户请求使用，受原版分组、价格和额度约束 |

这两个示例域名都要换成你的，向导只填域名部分，不写 `https://`、端口或路径。

**装好后常驻两个配套容器。** 官方 Caddy 负责入口分流，另一个是[源码可查的 Meta Resources](../resources/)，内嵌 SQLite 保存文件、历史索引、授权、隔离策略和令牌绑定。原版负责账号、渠道、任务和账单。安装时会启动临时检查容器，结束自动移除。服务器能直连 Meta 时不需要代理。如果上游线路有问题，按[代理配置说明](proxy.md)在对应渠道设置可信代理。安装器不会把第三方代理写进你的渠道。

## 2. 准备服务器

1. 使用同一台 Linux 服务器上的 Docker Engine、Docker Compose v2 或以上、Git、Python 3.9 或以上（含 SQLite 3.31 或以上）。在服务器终端执行下方命令。请使用管理员权限和本机 Docker，保持同一个 Docker 上下文。确保站点目录有持久磁盘。
2. 还没有原版站时，先参考[原版 Compose 示例](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/docker-compose.yml)，固定镜像 `calciumion/new-api:v1.0.0-rc.53`。给原版数据库、Redis、会话和加密配置独立的随机凭据，挂载持久目录。用 `docker compose up -d` 启动，完成原版网页的首次初始化，记住站长账号。已有站保留全部原有密钥、存储和配置。安装前做好原版备份，暂停新任务并等待在途任务结束。
3. 你需要能从站长后台打开「任务插件」，确保任务插件与轮询已开启，站点地址和登录受信来源是主站 HTTPS 地址。原版配置可参考下方片段。已有同名配置直接核对，**不要把整个 Compose 文件覆盖成这个片段**。
4. 在域名服务商添加两条记录指向这台机器。已有主站的保留原记录，增加兼容子域名。只填写能连通的 IP。先检查是否已经用 1Panel、Nginx 或其他程序接管 80 和 443。

```bash
sudo docker version
sudo docker compose version
sudo docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Ports}}'
python3 -c 'import sys,sqlite3; print(sys.version,sqlite3.sqlite_version)'
git --version
```

以下是原版 New API 对应服务的**局部示例**。3000 是容器里的端口，宿主的端口按实际选择。原站已经只在 Docker 私网内使用时可以继续不发布端口。

```yaml
ports:
  - "127.0.0.1:3000:3000"
environment:
  TASK_PLUGIN_ENABLED: "true"
  UPDATE_TASK: "true"
  SESSION_COOKIE_SECURE: "true"
  SESSION_COOKIE_TRUSTED_URL: "https://gateway.example.com"
```

若尚无公开入口，可在个人电脑用 SSH 隧道做原版初始化，例如 `ssh -L 13000:127.0.0.1:3000 用户名@服务器地址`，在浏览器打开 `http://127.0.0.1:13000` 做初始设置。正式登录使用 HTTPS 主站。改环境变量或端口前确认原来的反向代理仍能连接，按原站流程重建对应容器并核对数据。

**不要保留能绕开权限的入口。** 向导要求原版 Docker 端口没有公开映射，或者仅绑定回环地址。原版需加入一个[Docker 用户定义网络](https://docs.docker.com/compose/how-tos/networking/)，普通 Compose 默认建立的项目网络通常就可以。优先用只容纳可信网关服务的网络。原版同时连接多张网时，按提示加 `--network 网络名`。将来自管理入口和资源服务的代理信任范围限于受信地址，保留原来的访问控制及真实 IP 规则。

## 3. 下载并安装

在服务器终端逐行执行。代码与运行数据分开存放。以下命令默认代码在 `/opt/newapi-plugin-meta`，运行数据在 `/opt/newapi-meta`。已有代码目录时直接进入，不重复克隆。若旧目录来自本仓库，先用 `sudo git status --short` 确认没有本地改动，再用 `sudo git pull --ff-only origin main` 更新到最新主分支。

```bash
sudo git clone https://github.com/LickJCR/newapi-plugin-meta.git /opt/newapi-plugin-meta
cd /opt/newapi-plugin-meta
sudo sha256sum -c SHA256SUMS --quiet
sudo ./meta detect
```

先在主站「渠道」查清楚有没有自己的 Meta 官方渠道。下面三条**只选一条**，已有站长用的渠道时请先记下数字 ID 并等在途任务完成。

| 站点现状 | 下一条命令 |
|---|---|
| 已用基础版或兼容版，原渠道编号为 7 | `sudo ./meta install --channel 7`，换成原编号，保留原来的 Key 和价格 |
| 新站，尚未创建 Meta 渠道 | `sudo ./meta install` |
| 自行在后台配置插件和渠道 | `sudo ./meta install --manual` |

若已通过向导装过完整版，用[升级步骤](#升级)。

以后在这个代码目录运行 `sudo ./meta` 就能看到数字菜单。不方便保存密码的用户可以选后面的手动模式。**不要把密码、官方 Key 或站内 Key 写进命令行、截图或配置示例。**

按顺序看提示。只有一个匹配的原版容器时会自动选中。多台时输入上一步看到的容器名。然后填写入口模式和两个域名。

| 模式 | 怎么选 | 还要做什么 |
|---|---|---|
| `direct` | 新站，80/443 空闲，域名直接指向服务器 | 开放 TCP 80/443，等 [Caddy 自动申请 HTTPS 证书](https://caddyserver.com/docs/automatic-https)。需要正常 DNS、可用公网端口以及能访问证书机构的网络 |
| `proxy`（默认） | 已经使用 1Panel、Nginx、OpenResty 或 Caddy | 保留外层证书，按第 4 步让两个站点指向同一个本机入口 |
| `local` | 只在本机做演练 | 默认仅监听 `127.0.0.1:18443`，使用独立测试 CA，不供客户使用 |

核对目标后输入 `yes`，填写原版站长用户名和密码。首次没有渠道时再输入 Meta 官方 Key。密码和 Key 不回显。等构建完成，确认看到插件已注册、渠道回读成功、内网和双域入口检查通过。

- 新渠道默认只向 `default` 组开放 `muse-video-2.0`，启用透传请求体，测试模型为 `muse-catalog-check`。只在缺价时设置视频输入加输出每秒 0.08 美元的示例表达式，检测模型为零价。这个值是本版默认配置，请自行核对[价格和倍率](billing.md)。更多模型需要站长自行勾选和定价。
- 已有官方渠道时，在「渠道」记下编号，例如 7。用 `sudo ./meta install --channel 7`，已有 Key 不必重填。向导只补空白域名，遇到不同域名会停止。写入后还会回读原渠道的其他设置，核对失败时先检查原渠道和备份，不要切换入口。请核对原渠道定价、分组、测试模型和透传设置。自动模式会激活同一内部标识的插件，升级影响使用该插件的渠道。
- 已开多因素认证、验证码或希望自己管理原版配置，用 `sudo ./meta install --manual`。先按[插件安装](installation.md)、[渠道配置](configuration.md)、[双域名](download-origins.md)和[计费](billing.md)完成原版后台设置。入口接好后到主站 `/meta-admin/users` 点击「同步渠道与历史」。手动模式只部署配套服务，看到健康检查通过仍要核对原版插件和价格。
- 容器内端口不同可加 `--upstream-port 端口号`，本机入口冲突可在首次安装时加 `--port 端口号`。每个站点必须使用独立的原版实例和绝对数据路径。自定义路径用 `--home /opt/meta-site-b`，以后每个命令都带同一参数。请勿使用软链接、代码目录或放有别的文件的目录。

## 4. 已有反向代理时怎样接入

仅 `proxy` 需要这一步。向导在 `/opt/newapi-meta/runtime/` 生成四份示例。根据**原有反代的运行位置**和软件选一份。向导不会替你改面板、证书或其他网站。

| 原有反代的位置 | Caddy | Nginx / OpenResty | 转发目标 |
|---|---|---|---|
| 宿主机进程或 host 网络容器 | `front.caddy` | `front.nginx` | 默认 `127.0.0.1:18088`，改过端口以文件为准 |
| 桥接容器，与 New API 共用向导选择的可信 Docker 网络 | `front.docker.caddy` | `front.docker.nginx` | 文件中该站独有的 Docker 名称和内部端口 8080 |

**怎么判断**　先用 `sudo docker ps` 查看容器名。下例假设外层代理叫 `caddy`，原版叫 `newapi`，请替换成实际名称。前两条只读网络信息。最后一条示范查看桥接 Caddy 的配置，其他情形换成表中相应文件名。

```bash
sudo docker inspect -f '{{.HostConfig.NetworkMode}} {{range $n, $_ := .NetworkSettings.Networks}}{{$n}} {{end}}' caddy
sudo docker inspect -f '{{range $n, $_ := .NetworkSettings.Networks}}{{$n}} {{end}}' newapi
sudo cat /opt/newapi-meta/runtime/front.docker.caddy
```

第一行出现 `host` 时用表格第一行。若两条输出中有同一个自定义网络名，且向导使用这个网络，就可以选表格第二行。例如两者共有 `newapi_default`，原版还接了别的网络，安装时写 `sudo ./meta install --channel 7 --network newapi_default`。仅在可信的私网使用。若没有共用网络，先让管理员确认受限的内网接法。不要直接对公网开放 8080、18088 或原版 3000，也不要写死容器 IP。

更换入口前备份外层配置。两个域名都要经过完整版网关。兼容版旧的直连、路径改写和单独的下载规则也要一起换掉，避免经过两次改写或跳过鉴权。

### 1Panel、OpenResty、Nginx

1. 在「网站」保存原主站的配置副本，记录原来的代理目标、证书、安全控制和自定义路径。为兼容域名新建反向代理网站，分别启用有效 HTTPS。
2. 用上表选择文件。桥接网络里 `127.0.0.1` 只指向外层代理自身。请完整保留 `front.docker.nginx` 中的 Docker DNS 配置，让网关重建换 IP 后能重新解析。
3. 对两个域名，把原来指向 New API 的代理位置改到所选文件里的地址。将生成的片段用于已有 HTTPS 的 `server` 块。用它替换原 `location /` 的代理部分，合并原有的认证和访问控制，避免重复的 `location /`。保留原始 Host，覆盖客户传来的真实 IP 头，保留上传和长连接参数。
4. 检查更具体的 `/api/`、`/v1/`、文件和视频规则，不能有直接绕回原版的路由。通过面板「检查配置」，成功后重载。如果检查失败，先用配置副本恢复原来的转发，再排查。
5. 有负载均衡、CDN 或额外域名时，所有节点都要走同一权限入口。不要缓存令牌、文件、历史、生成和下载响应。外层必须按受信来源恢复真实客户端 IP。

### 已有 Caddy

按上表查看 `front.caddy` 或 `front.docker.caddy`。若站点已存在，把生成的 `reverse_proxy` 片段合进各自现有域名块，保留证书和安全规则。不要再写一份同名站点。宿主机标准安装可按实际路径先执行 `sudo caddy validate --config /etc/caddy/Caddyfile`，通过后再执行 `sudo systemctl reload caddy`。Docker 版按现有容器的配置路径检查和重载，详见[容器与网络判断](caddy-docker.md)。

## 5. 怎么知道装好了

```bash
cd /opt/newapi-plugin-meta
sudo ./meta check
```

这个检查从安装机访问服务，核对容器、SQLite、主站状态、管理页、文件鉴权以及兼容域名对后台路径的阻断。还要从站外验证公网 DNS、外层代理和证书。把下面两个域名替换成实际域名。以下命令不创建视频。

```bash
curl -sS -o /dev/null -w '%{http_code}\n' https://gateway.example.com/api/status
curl -sS -o /dev/null -w '%{http_code}\n' https://meta.example.com/v1/files
curl -sS -o /dev/null -w '%{http_code}\n' https://meta.example.com/api/status
```

依次应为 **200、401、404**。401 说明文件入口拒绝了无凭据请求，404 说明客户域名没有暴露站长后台。

1. 登录主站，进入「插件 → 已安装」确认 Meta 已启用并注册。打开「渠道」，确认两个下载域名以及模型、价格、分组。用「从上游获取」查看真实权限。向导新建渠道时只开视频，复用原渠道时沿用已有选择，请勿直接将目录所有型号开放给用户。
2. 站长访问 `https://gateway.example.com/meta-admin/users`。配置变更后点「同步渠道与历史」。输入用户编号，核对用户名。默认账号级，同一个用户的 Key 共享个人资源。切换密钥级后各自只能访问自己创建的个人资源。显式项目授权单独管理，详见[权限说明](resources.md)。
3. 已有任务和日志可以确认身份的原 Key 直接试用，其他情况在主站「API 密钥」`/keys` 查看或复制站内 Key 一次，系统自动完成绑定。客户端用兼容域名和站内 Key。遇到 `428 key_binding_required`，先回主站重新查看一次，核对复制请求是否走了完整入口。
4. 按[文件和历史示例](files-and-history.md)检查上传、列表、下载，再用同一账户下第二把 Key 确认隔离效果。确认价格后，按[视频调用](usage.md)发实际生成请求会产生费用。安装、升级和 `check` 都不会主动发付费生成。

## 6. 常用操作速查

以下命令分别在需要时执行。默认都在代码目录 `/opt/newapi-plugin-meta` 下运行。

| 目的 | 命令 | 预期行为 |
|---|---|---|
| 打开菜单 | `sudo ./meta` | 按数字选择操作 |
| 查看环境 | `sudo ./meta detect` | 列出匹配的原版容器和反向代理线索 |
| 安装或卸载后装回 | `sudo ./meta install` | 同站已运行时执行检查，不重复建库和渠道 |
| 本机检查 | `sudo ./meta check` | 检查数据、服务和双域路由 |
| 拉最新主分支升级 | `sudo ./meta upgrade --latest` | 确认后临时克隆指定仓库 main，打印提交并升级 |
| 按本地代码升级 | `sudo ./meta upgrade` | 校验本地包后升级，适合固定版本 |
| [启用渠道代理继承](playback-routing.md) | `sudo ./meta proxy-token` | 保存专用管理令牌后，用 `upgrade --manual --probe-origin inherit` 选择出口。需先为对应渠道配置官方 Key |
| [授权双字节探测](video-range.md#只取前两个字节) | `sudo ./meta probe-key --channel 7` | 可选。把 7 换成站长自己的 Meta 官方渠道编号，按提示输入同一官方 Key。存放在资源目录外，普通备份不包含它 |
| 开启独立 IPv6 探测 | `sudo ./meta upgrade --manual --playback on --probe-origin ipv6` | 先授权并确认资源容器能走 IPv6。允许容器自行直连时可用 direct，关闭用 off。不会继承原版渠道代理 |
| 看播放缓冲 | `sudo ./meta playback-stats` | 只读进程统计。重启后归零，详见[字段说明](video-range.md#查看效果) |
| 关闭播放缓冲 | `sudo ./meta upgrade --manual --playback off` | 沿用当前代码重建配套服务，保留后台和单段下载。重新开启把 `off` 换成 `on` |
| 备份 | `sudo ./meta backup` | 打印新建的 .tar 绝对路径 |
| 核验或恢复 | `sudo ./meta verify` 或 `sudo ./meta restore` | 按提示粘贴 .tar 的完整路径 |
| 卸载 | `sudo ./meta uninstall` | 先备份，删除本项目管理的两个配套容器和自建入口网络 |

### 升级

要让已有成片在两个域名支持[断点续传和在线播放拖动](video-range.md)，按下方流程更新 Meta Resources。插件版本仍显示 2.3.1 属于正常情况，升级后用一条旧任务检查 `206`。

提前通知客户进入维护窗口，暂停写入，等在途任务清零。确认已有原版备份及充足磁盘空间。升级需要构建镜像，短暂停止资源服务。旧版若有定制，先核对差异。

- 想直接更新服务，执行 `sudo ./meta upgrade --latest`。确认的是从指定 GitHub 仓库获取并执行最新代码，此操作不改你原来的 Git 工作树。后续本地操作前也应更新代码目录。
- 想保留一份最新工具和文档，执行下面三行。已自行维护原版后台的客户，最后一行用 `sudo ./meta upgrade --manual` 并按[原版后台升级](upgrade.md)操作。手动模式不会上传插件。

```bash
cd /opt/newapi-plugin-meta
sudo git pull --ff-only origin main
sudo ./meta upgrade
```

自动升级前会核对站点、渠道、凭据和在途任务，构建资源镜像并生成升级前备份。保留 SQLite 和配对文件，通过原版接口激活插件并同步。已有更高插件版本、同版摘要冲突、域名冲突时停止。升级结束后执行 `sudo ./meta check`，检查渠道、价格和一条已有视频。

**失败处理**　运行中的原服务在切换失败时会尝试恢复原部署文件和资源容器。原版后台操作独立生效，无法与 Docker 做同一笔事务。若已发生写入，核对插件版本、渠道启停和定价，按[回退说明](upgrade.md)在原版后台切换。原数据正常时不要用旧库覆盖新写入。证书未签发、外层反代未接好时，先处理 DNS、端口和反代再 `check`。

### 播放时的内存和隐私

自适应播放在开启播放缓冲时默认生效。升级可用 `--adaptive off` 关闭，小窗口探测另由 `--probe-origin` 控制。用 `sudo ./meta playback-stats` 查看分阶段耗时。只切换配套服务时用 `upgrade --manual`，已有出口设置保留。

完整版默认在现有 Resources 进程中短暂保留同一把站内令牌、同一任务的播放字节。单片最多 32 MiB，进程预留总额最多 128 MiB，空闲 30 秒回收，最迟 2 分钟停止复用。另需给文件上传、未知长度分段和进程本身留空间。原片的内存缓冲与[播放副本](playback-previews.md)分开管理。编码时临时在独立挂载的 previews 目录写入输入和输出，成功后仅在限额内缓存副本。二者均不进入资源备份或 SQLite。每段仍核验身份。若本站不允许短时复用，在首次 `install` 或升级时加 `--playback off`。日后不带参数的升级沿用上次选择，恢复到已有站点保留该站选择，空目录恢复读取备份中的开关。早期未记录开关的备份默认开启。参阅[播放缓冲的适用范围和复测](video-range.md#播放缓冲)。

### 备份

```bash
sudo ./meta backup
sudo ls -lt /opt/newapi-meta/backups
sudo ./meta verify
```

备份期间只短暂停止资源服务，保证文件和绑定一致，结束恢复原运行状态。备份会合并 SQLite 的 WAL 写入并检查完整性。请预留至少数倍资源库大小的可用磁盘。人工选择可信的异地加密存储，定期拷走同名的 **.tar 与 .tar.sha256 两个文件**，定期测试恢复。文件名按 UTC 生成。工具不会自动清理历史备份或传到第三方。

| 资料 | 放在哪里 | 怎么保护 |
|---|---|---|
| SQLite、客户文件、归属、授权、策略、历史索引、配对文件 | 站点目录 `data/` | 一键备份覆盖。数据库和 `meta.db.binding-key` 必须成套 |
| 站点配置、Caddyfile、配套插件副本、校验清单 | 同一个备份包 | 核对摘要和记录数。恢复按本地可信安装包重新生成运行配置，不直接执行包内代码 |
| 账户、站内令牌、渠道与官方 Key、余额、任务、日志 | 原版 New API 及其数据库 | 另用原站方案备份，保留加密密钥和 Compose 配置 |
| Caddy 证书、外层反代、DNS 和原主机配置 | `tls/`、`config/` 及原有管理平台 | 独立做受保护备份，恢复时还需接回外层代理 |
| 仍在上游保存的视频成品 | 官方上游 | 备份只含归属索引，无法延长上游有效期。需要长期使用的成品要另行保存 |

**备份包是未加密的敏感文件。** 只允许管理员读取，不可放到 Git、网站目录或公开网盘。摘要用于发现损坏，不能证明包来自可信站点。站点目录及备份持有人应保持受限权限。

### 恢复到原目录

先停客户写入，确认选择的是同一站点同一用户体系的备份。恢复会把文件、绑定和隔离模式回到备份时间。先 `verify` 查看数量，再 `restore`。两个命令粘贴同一个 .tar 路径，校验文件保留在旁边。

```bash
sudo ./meta verify
sudo ./meta restore
sudo ./meta check
```

有效现库先备份。若现库或配对文件损坏，保留原目录为 `data.previous-*` 供排查。恢复只替换配套数据，核对原版插件及渠道状态后，再到站长页同步并复查两把 Key。更换域名、账户体系或令牌编号时不要直接恢复。若站点属于旧手动部署，请用原来的恢复流程。

### 原目录已丢失，或者迁回同一站点

先从原站备份恢复 New API，确认用户 ID、令牌 ID、任务归属和两个域名与原站一致。取回原备份和校验文件，确保旧实例已停止。下面用已有外层反代的情况举例。空目录恢复会再次询问原版容器和域名，必须与这套身份数据配套。不要把一个客户的备份交给另一家同名站点。

```bash
sudo ./meta restore --recover --mode proxy
sudo ./meta check
```

这个命令保留原版后台，使用本机代码构建新资源服务。重新接入反代，核对证书、站内令牌和原版插件。后续第一次自动管理原有渠道时带上 `sudo ./meta upgrade --channel 7`，编号换成自己的，也可继续手动维护。

### 专用探测授权

只有 IPv4 时，先在 New API 官方渠道配置 SOCKS5H，再按[继承代理教程](playback-routing.md)给当前 Resources 授权。菜单 10 写入渠道官方 Key，11 写入管理令牌，4 选择出口 1。自动模式的 `proxy-token` 保存在单独的 `/etc/newapi-meta-route-auth/<站点标识>/`，通过只读目录挂载。凭据不随资源备份导出，停用后需核实已卸载挂载并在原版撤销专用令牌。

`probe-key` 的文件保存在宿主机 `/etc/newapi-meta-probes/<站点标识>/`。仅当开启专用探测时才挂给 Resources。凭据不会随资源备份导出。原站升级沿用开关，空目录恢复需重新授权、指定出口和验证。要保留站点但移除授权，先执行 `sudo ./meta upgrade --manual --probe-origin off`，再检查该容器不再挂载 `/run/meta-probes`。卸载也会保留外部密钥文件。请从密钥管理器保管原件，按需单独清理这个站点的密钥。参见[启用、验证与停用步骤](video-range.md#只取前两个字节)。

### 卸载与装回

1. 暂停请求并等待原任务结束。备份原站。先安排原主站怎样接回。直接由本项目 Caddy 提供公网入口的站点，必须有替代入口。使用外层反向代理时，先关闭专用域名和需要资源隔离的路径，再安排主站切换。**不再经过资源服务后，逐 Key 文件和历史隔离不再生效。**
2. 只移除配套服务用 `sudo ./meta uninstall`。原版插件和渠道仍保持原有状态，需自行确认是否继续提供视频。
3. 如还要停用向导新建的渠道，用 `sudo ./meta uninstall --disable`。只处理确认属于向导的渠道，并在插件也由向导创建且仅这一个渠道绑定时停用插件。客户已有渠道请在原版后台自行处理。
4. 核对原版站能登录、其他业务正常。保留站点数据、备份、证书、镜像和原版业务数据。需要装回时用原代码目录运行 `sudo ./meta install`，同一站点仍用原来的 `--home`。不会清库或轮换 Key。

## 已有主站只信任宿主回环转发

一般新站无需这个选项。Linux 上已有 New API 仅把容器内 HTTP 端口映射到宿主 `127.0.0.1`，并且必须保留原来可信代理来源时，可以让官方 Caddy 容器使用 host 网络。下面假设 `newapi` 容器的 3000 映射到 `127.0.0.1:18080`，另选空闲的 18082 供资源服务使用。替换成自己的容器名、网络和主站域名。先确认 80、443 和回环 9080 空闲。

```bash
sudo ./meta install --mode direct --container newapi --network gateway \
  --host-bridge 18080 --port 18082 \
  --main gateway.example.com --compat meta.example.com
```

- `--host-bridge` 是现有原版回环端口。向导会核实它属于指定容器。`--port` 在这种接法下表示资源服务的宿主回环端口。两者不得相同。仅适用于可信的独立主机，由系统管理员执行。
- Caddy 使用官方镜像、独立证书目录和受限 Unix 套接字。关闭 Caddy 管理接口。资源容器只使用独立 Docker 网络，经套接字访问允许的原版路径，不加入数据库网络。两个容器分别使用原版容器名加 `-caddy` 和 `-meta-resources`。名称冲突时先核对旧部署。
- 原来用手工编排的站点要先备份并安排维护窗口。不要直接用上述新装命令覆盖旧站、占用同一端口或复用活动数据库。已有向导备份时，使用 `restore --recover` 加同一组入口参数恢复到同一身份体系。平常执行 `check`、`backup`、`upgrade` 时，入口设置来自独立站点目录，无需重填。

## 常见问题

| 现象 | 怎么处理 |
|---|---|
| 未找到容器或网络 | 用 `sudo docker ps` 查看容器名，安装时加 `--container 容器名 --network 网络名`。使用容器内 HTTP 端口 |
| 发现公开端口或端口占用 | 调整原版映射，检查其他直连地址。已有反代选 `proxy` |
| 站长登录被拒、出现 429 | 核对主站来源与权限。等原版限流窗口过去再试，避免重复登录。开启多因素或验证码时采用 `--manual` |
| 内网通过，公网报错 | 分别检查域名、外层证书、源站网络和路径。两个域名都要接回同一个受保护入口 |
| 检查报 502、访问文件报 428 | 先查资源服务是否运行、SQLite 和配对文件是否齐全，再登录主站重新查看 Key。不要关闭权限路由来排障 |
| 备份校验失败 | 核实同名校验文件，重新从可信存储取回。不要重写损坏包的校验值 |
| 已有资源库但目录为空 | 停止操作，按原部署恢复。切勿初始化第二个库提供服务 |

开发者可按[隔离回归](../tests/README.md)自行复测。完整证据和限制见[本轮记录](history/35-完整版安装与恢复演练.md)。
