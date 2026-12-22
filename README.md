# New API Plugin for Meta

**New API Meta 接入插件 · v2.3.13**　[唯一安装文件 plugin.js](plugin.js) · [查看识别结果](docs/compatibility.md) · [完整版安装教程](docs/full-install.md) · [升级与回退](docs/upgrade.md) · [验收记录](docs/verification.md)

原版 rc.53 的三种方案共用一个 `plugin.js`，都保留原版 New API 的账号、令牌、渠道、分组、计费和日志，无需改源码或定制镜像。部署由站长完成。**如果你只拿到了站内 Key，直接看[客户端怎么填](#选择客户端地址)**。

**所有版本都下载同一个 [plugin.js](plugin.js)。** 在「插件 → 已安装 → 上传插件」激活 Meta 后，看插件说明里的识别结果。无需先查 New API 版本，也无需运行脚本。下方三种部署方案以 rc.53 转发模式为例。

**2.3.13 值得升级吗？** 图片任务模式要求默认返回 Base64，或站点需要核对外链视频预扣时，建议升级。仅使用 rc.53 常规转发、没有上述需求的站点可等下次维护。升级不会替换已有售价。[升级和回退](docs/upgrade.md) · [用量核对](docs/billing.md#外链视频核账) · [下载排查](docs/download-check.md)

**定制版只显示视频怎么办？** 如果已确认宿主有同步图片任务协议，按[定制宿主说明](docs/host-modes.md#定制宿主交付)将同一文件第 2 行设为 `const RUN_MODE = "images";`，再上传激活 `2.3.13-images.1`。所有能力探测都会跳过。两款图片还要分别填[插件专属价格](docs/billing.md)，不要直接把提供文本服务的站点切成图片任务模式。

**已经在 New API 后台加过 Meta 渠道？** 不用删掉重建。完整版站长可直接[给原渠道补短读授权](#给已有渠道补短读授权)，再用一条已有视频[确认是否生效](docs/usage.md#验证两字节短读)。新渠道可在[站长页一次填好](docs/channel-management.md#新增渠道只填一次-key)。[查看本次双域名实测](#双域名下载实测)

**多渠道视频自动识别。** 同一站点有多条 Meta 渠道时，完整版可按原任务核对渠道。播放器只读两个字节时，其他下载占用普通名额也能单独取回这两个字节。[开启、检查和撤销](docs/playback-routing.md#自动核对任务渠道)。只上传 JS 的用户仍按原版方式下载。[双入口实测](docs/history/53-多渠道归属与两字节探测.md)列出了流量、延迟和错误日志的变化。

**自动模式与手动纠正。** 正常用户保留自动识别。定制宿主已具备图片任务能力却只显示视频时，在原版上传框将第二行的 `auto` 改成 `images`，即可跳过能力探测。完整版站长可以在主站 `/meta-admin/users#plugin` 下拉选择并检查兼容性。切换影响本站所有 Meta 渠道，图片任务和普通转发的价格配置不同。请先看[四种模式、价格检查和回退](docs/host-modes.md)。

| 插件说明显示的模式 | 站长下一步 |
|---|---|
| 转发模式 | 进入渠道填官方 Key，获取上游目录，选择需要的型号并[设置价格](docs/billing.md) |
| 图片与视频任务模式 | 按需添加 `muse-image-1.0`、`muse-image-2.0` 和 `muse-video-2.0`，按[任务定价](docs/compatibility.md)设置图片张数和视频秒数 |
| 仅视频模式 | 只添加 `muse-video-2.0`，按[视频教程](docs/compatibility.md#原版-rc47-的视频检查)设置秒数及检查权限 |

识别的是宿主插件接口。上游 Key 权限、客户能用哪些模型、分组和价格仍由站长设置。若升级后从图片任务模式变为转发模式，请核对[图片定价切换](docs/upgrade.md)。

## 三种方案怎么选

| 你希望做到哪一步 | 选这个方案 | 站长需要配合做什么 |
|---|---|---|
| 能发文字、画图、生成和下载视频 | [基础版](#基础版) | 有后台管理权限，上传插件，配置官方渠道和价格 |
| 现有代码走 `/v1/videos`，创建时就要读到 `type` 和 `seconds` | [兼容版](#兼容版) | 在基础版上增加一个 HTTPS 子域名，配置 Caddy 转发视频请求 |
| 还要上传文件、翻看视频历史，或限制每把 Key 能看到的内容 | [完整版](#完整版) | 有服务器和 Docker 管理权限，接入两个域名，部署 Caddy 和 Meta Resources，备份资源数据 |

**新站可以直接装完整版。** 已装基础版或兼容版，可[沿用原渠道升级](#从基础版升级到完整版)。站点能直连 Meta 时，三种方案都无需额外代理。只有上游线路有问题时才考虑 [IPv6 或 SOCKS5H](#网络出口)。

**老站升级，原来的站内 Key 还能用吗？** 可以。已绑定或有可核验日志的 Key 无需逐把操作。遇到 `428 key_binding_required` 时，[用原 Key 补绑即可](#老站遇到-428-怎么办)。只装插件或只加路径改写时，没有这项 Resources 检查。

[功能对比](#功能对比) · [准备工作](#站长快速开始) · [检查连接](#检查连接) · [模型清单](#模型范围) · [视频价格](#视频怎么收费) · [常见问题](#常见问题)

### 功能对比

以下按原版 New API `v1.0.0-rc.53` 和本项目提供的配置对比。表中“历史”指客户用 API 分页查自己的视频，三种方案都保留 New API 原有的后台任务记录。

| 功能 | 基础版 | 兼容版 | 完整版 |
|---|---|---|---|
| 需要几个域名 | 1 个主站 | 主站 + 兼容域名 | 主站 + 兼容域名 |
| 额外部署 | 无 | 可复用已有 Caddy | 一键方案运行官方 Caddy 和资源服务两个容器 |
| 资源数据库 | 无 | 无 | 独立 SQLite 持久化，不在原库加表 |
| [六个文本、两个图片、一个视频模型](#模型范围) | 按需开通 | 按需开通 | 按需开通 |
| 文生视频、HTTP(S) 外链编辑和续写 | 支持 | 支持 | 支持 |
| 视频预扣、按有效用量结算、失败退款 | 支持 | 支持 | 支持 |
| 创建即返回 `type`、`seconds` | 主站改用 `/muse/v1/videos` | 兼容域名用 `/v1/videos` | 兼容域名用 `/v1/videos` |
| 用站内 Key 按任务号查进度和下载 | 主站 | 两个域名均可 | 两个域名均可 |
| [成片断点续传与播放拖动](docs/video-range.md) | 取决于上游 | 取决于上游 | 两个域名都支持单段 Range，上游返回已知长度的整片时自动截取 |
| [播放器只探测前两个字节](#给已有渠道补短读授权) | 取决于上游 | 取决于上游 | 可选。站长给现有 Resources 单独配置渠道授权与出口。播放器无需改动 |
| [连续拖动减少重复下载](docs/video-range.md#播放缓冲) | 取决于上游 | 取决于上游 | 同一把站内 Key 在两个域名拖动同一条成片，可共用短时内存缓冲。每段重新验权，可关闭 |
| [浏览器播放副本](docs/playback-previews.md) | 无 | 无 | 在现有 Resources 内生成。站点或单个用户可关闭、按需生成或提前生成，普通下载保留原片 |
| [按播放进度预读和自适应提速](docs/playback-routing.md) | — | — | 在现有视频缓冲上运行，支持关闭和查看分段耗时 |
| [让 Resources 自动继承渠道 SOCKS5H](docs/playback-routing.md#如何让-resources-读取渠道代理) | 原版渠道自己使用代理 | 原版渠道自己使用代理 | 可选。按任务选原渠道，每 30 秒同步，代理故障不改走直连 |
| 查询结果 `data.url` 自动跟随所用域名 | 不提供 | 不提供 | 配好双域名并同步后支持 |
| 本站 `/v1/files` 上传、读取、删除和视频 `file_id` 引用 | 不提供 | 不提供 | 兼容域名支持 |
| 本站 `GET /v1/videos` 分页历史 | 不提供 | 不提供 | 兼容域名支持 |
| 按用户选择账号共享或逐 Key 隔离 | 沿用原版权限 | 沿用原版权限 | 站长可逐人设置 |
| 项目成员查看摘要、按授权复用文件 | 不提供 | 不提供 | 账号级可授权 |

## 站长快速开始

### 上传后看插件说明

按下方步骤安装同一份 JS。转发模式使用下面的配置。若显示任务模式或仅视频模式，请直接使用[对应的配置步骤](docs/compatibility.md)。原版 `/api/status` 中的版本号仅用于排障。

### 先认清两个域名和两把 Key

| 谁操作 | 地址示例 | 使用哪把 Key |
|---|---|---|
| 站长在 New API 后台配置上游 | `https://api.meta.ai` | Meta 官方 Key，仅站长保管 |
| 客户在主站调用模型 | `https://gateway.example.com/v1` | 在主站「API 密钥」中新建的站内 Key |
| 客户在兼容版或完整版调用模型 | `https://meta.example.com/v1` | 同一把站内 Key，无须再注册 |

下文请把 `gateway.example.com` 换成你的 New API 主站，把 `meta.example.com` 换成你新增的兼容域名。只用基础版时，准备好主站即可。Caddy 是把客户请求转发给正确服务的入口，兼容域名是同一套 New API 的第二个访问地址。

## 基础版

**需要的权限**　站长能管理任务插件、渠道和价格，原站已启用任务插件和任务轮询。只使用网页后台即可完成安装。

### 安装与配置

1. **保存插件。** 打开当前版本的 [plugin.js](plugin.js)。在 GitHub 可点右上角「Download raw file」。如果浏览器显示代码，选择「另存为」，文件名用 `plugin.js`。核对[文件摘要](SHA256SUMS)。无需把文件放进 Docker。
2. **上传并启用。** 用超级管理员登录，进入「插件」`/task-plugins`，确认「启用插件」已打开，点「已安装 → 上传插件」，选择文件并上传。若未自动激活，启用并激活 **Meta 2.3.13**，确认标识为 `meta-muse-video`，状态已注册。
3. **接入官方渠道。** 进入「渠道」`/channels` →「创建渠道」，搜索并选择 **Meta**，按下表填写并保存。第一次建议只开 `muse-video-2.0`。已有 Meta 官方渠道时，直接编辑原渠道。
4. **先定价，再分发。** 打开「系统设置 → 计费与支付 → 模型定价」，按[视频计费示例](#视频怎么收费)填模型表达式和插件覆盖项，另设零价检查。开放文字、图片或工具前，逐项核对[模型和工具价格](docs/billing.md)。
5. **检查后交给客户。** 启用渠道，按[检查连接](#检查连接)验证目录。客户在主站「API 密钥」`/keys` →「创建 API 密钥」，等待分组选项加载完，选好分组和额度，核对名称再点「保存更改」，再查看或复制站内 Key。把主站地址和模型名交给客户，官方 Key 留在后台。

| 后台字段 | 怎么填 |
|---|---|
| 渠道类型 / 插件 | 任务插件 / Meta |
| 上游 Base URL | `https://api.meta.ai`，不带 `/v1`、`/muse` 或其他路径 |
| 密钥 | Meta 官方原始 Key，不加 `Bearer` 前缀。编辑已有渠道时留空即可沿用 |
| 模型 | 在「连接与模型」点「从上游获取」。若已选中视频且只卖视频，直接保留。需要更多时勾选并确认。已有渠道换 Key 先保存再重开获取 |
| 分组 | 与客户令牌的可用分组匹配，检查令牌的模型限制 |
| 透传请求体 | 在「请求与响应」打开，点「确认开启透传」。保留 `safety_identifier` 等字段，使用原模型名，映射和覆盖留空 |
| 测试模型 | 在「路由与映射」填 `muse-catalog-check`，另设普通按次价格 0，不加入客户模型。「免费目录检查目标」保留 `muse-video-2.0` |
| 信任申报时长 | 公共渠道保持关闭。HTTP(S) 外链输入无需申报时长 |

**怎么用**　客户填 `https://gateway.example.com/v1`，可按任务号查询和下载。只做视频且程序能保留路径前缀时，填 `https://gateway.example.com/muse/v1` 就能拿到增强创建结果。需要在标准路径获得同样的创建字段，继续看兼容版。

[后台安装详解](docs/installation.md) · [逐字段配置与真实目录](docs/configuration.md) · [New API 官方安装说明](https://docs.newapi.ai/zh/docs/plugins/installation)

## 兼容版

适合使用 Meta 示例代码、程序固定请求 `/v1/videos` 的客户。**站长先完成[基础版](#基础版)，再给 Caddy 增加一个网站。** 原主站保留给后台和其他渠道，无需重传插件、另建渠道或更换 Key。

尚未安装 Caddy 的站长，先完成前两步，再展开下面的 Docker 安装示例。

1. **准备域名。** 在 DNS 控制台增加子域名，例如名称 `meta` 的 A 记录指向 Caddy 公网 IPv4。保留主站记录。确认新域名可使用 HTTPS，沿用原站需要的访问控制。
2. **找到内部地址。** 已有 Caddy 时查看主站 Caddyfile 中 `reverse_proxy` 后面的地址。示例 `newapi:3000` 表示同一个 Docker 网络内的服务名和端口。普通桥接容器内的 `127.0.0.1` 只指向它自己。
3. **生成配置。** 在 GitHub 点「Code → Download ZIP」，解压后在有 `plugin.js` 的目录打开终端。Mac 可在访达双击解压。如果命令行解压后中文文件名乱码或提示写入失败，确认磁盘空间充足后，换一个空目录用 `ditto -x -k ~/Downloads/newapi-plugin-meta-main.zip ~/Downloads/newapi-meta` 解压。把下面的域名和内部地址换成自己的，运行命令。也可以直接改[模板中的两个值](deploy/compatibility/caddy/Caddyfile.example)。

```bash
python3 scripts/render_caddy.py meta.example.com newapi:3000
```

4. **让新域名生效。** 脚本只打印站点配置。备份原 Caddyfile，把输出作为独立站点加在原站点大括号外面，校验通过再重载。看[如何找配置、备份和热加载](docs/caddy-docker.md)。已有 1Panel 或 Nginx 占用 80/443 时，不要再启动一个抢占端口的服务。只需增强视频可先用基础版前缀，需要一键部署可选[完整版](#完整版)的 `proxy` 模式。
5. **验证。** 用同一把站内 Key [分别检查](#检查连接)两个域名的 `/v1/models`，再打开兼容域名的 `/api/status`，预期为 `404`，后台仍从主站进入。生成前先核对价格。

<details>
<summary>还没有 Caddy，但可以用 Docker 单独部署兼容入口</summary>

只适用于 **80 和 443 空闲**、新域名直连这台机器、New API 已加入自定义 Docker 网络的情况。已有入口占用端口时不要照抄。先用 `sudo docker network ls` 查网络名，并向原站管理员确认其中的 New API 服务名和端口。

在解压的项目目录中运行。把域名、服务地址和 `newapi_default` 换成实际值。第一条会写入新配置，请先确认当前目录没有同名文件。逐条执行，看到 `Valid configuration` 后再启动容器。

```bash
(set -C && python3 scripts/render_caddy.py meta.example.com newapi:3000 > Meta.Caddyfile)
sudo docker run --rm -i --network none caddy:2.11.9-alpine \
  caddy validate --config - --adapter caddyfile < Meta.Caddyfile
```

```bash
sudo docker run -d --name meta-caddy --restart unless-stopped \
  --network newapi_default -p 80:80 -p 443:443 \
  -v "$PWD/Meta.Caddyfile:/etc/caddy/Caddyfile:ro" \
  -v meta_caddy_data:/data -v meta_caddy_config:/config caddy:2.11.9-alpine
```

保留这个文件及证书卷。确认域名证书有效后按第 5 步验收。后续转到完整版时，先安排入口切换，避免两套 Caddy 同时监听相同端口。

</details>

**怎么用**　客户把 Base URL 改成 `https://meta.example.com/v1`，换成站内 Key。已有的 JSON 视频请求仍发到 `POST /v1/videos`。Caddy 在内部转给插件，创建结果包含 `type` 和 `seconds`。用 `GET /v1/videos/{id}` 查进度，完成后带同一把 Key 请求 `GET /v1/videos/{id}/content`。此时程序可以自己拼下载地址。需要服务端自动返回对应域名的完整下载链接时，选完整版。

[官方示例迁移与限制](docs/official-api-compatibility.md) · [Docker 和 1Panel 分步操作](docs/caddy-docker.md) · [九模型实测](docs/history/29-Caddy九模型实测.md)

## 完整版

**站长需要能登录服务器。** 一键工具会部署两个容器。官方 Caddy 负责入口转发，[开源的 Meta Resources](resources/) 管理文件、历史索引、权限和 Key 绑定。资源数据放在独立的 SQLite 持久目录，通过 New API 接口核对身份和任务，运行时无需原版数据库账号。若希望复用已有 Caddy，只新增一个资源容器，可改用[手动部署教程](docs/resources.md)。同一站点请选一种方式管理。

### 准备服务器并下载工具

1. 准备一台 Linux 服务器，已有完成初始化的 Docker 版 New API rc.53，安装 Docker Compose v2 或以上、Git、Python 3.9 或以上，Python 自带的 SQLite 至少 3.31。还没有原版站时先看[服务器准备步骤](docs/full-install.md#2-准备服务器)。
2. 两个域名都解析到入口服务器。原版容器接入自定义 Docker 网络，原版端口只给内网或本机访问。不要留下可绕过隔离的公网端口。先备份原站，安排维护时间，暂停提交并等待进行中的任务完成。
3. 在服务器终端逐行执行。已有项目目录时跳过第一行。若之前克隆的是旧版，进入项目目录，确认没有自行修改后先运行 `sudo git pull --ff-only origin main`，再校验文件。任何一行报错先停下来排查。

```bash
sudo git clone https://github.com/LickJCR/newapi-plugin-meta.git /opt/newapi-plugin-meta
cd /opt/newapi-plugin-meta
sudo sha256sum -c SHA256SUMS --quiet
sudo ./meta detect
```

### 选择安装命令

**下表只选一行。** 已经用本工具安装过完整版的站点，请直接看[日常维护](#日常维护)。已有手动部署的资源库请先看[迁移说明](docs/resource-migration.md)，避免创建空库。

| 现场情况 | 在上面的目录执行 | 向导会做什么 |
|---|---|---|
| 新站，还没有 Meta 渠道 | `sudo ./meta install` | 输入官方 Key 后自动安装插件和配置渠道。默认只向 `default` 组开放视频，缺价时补[视频示例价](#视频怎么收费)和零价检查 |
| 原来已用基础版或兼容版 | `sudo ./meta install --channel 7` | [先查原渠道编号](#从基础版升级到完整版)，将 `7` 换成实际编号，沿用已保存的 Key |
| 后台有二次验证、验证码，或想手动设置渠道 | `sudo ./meta install --manual` | 仅部署配套服务。站长自己完成[插件、渠道和价格配置](#安装与配置)，填写两个域名并同步 |

按提示确认 New API 容器，选择下表的入口模式，再填写主站和兼容域名，只写域名，不加 `https://` 或路径。核对目标后输入 `yes`。自动模式按提示输入站长账号和密码。不要把密码或 Key 写入命令。

### 选择入口并检查

| 向导模式 | 什么时候用 | 站长下一步 |
|---|---|---|
| `direct` | 域名直连服务器，80 和 443 端口空闲 | 放通这两个端口，由官方 Caddy 申请 HTTPS 证书 |
| `proxy` | 已经有 1Panel、Nginx、OpenResty 或 Caddy | 保留原证书，把**两个网站**都接到向导生成的内部入口，按[接入步骤](docs/full-install.md#4-已有反向代理时怎样接入)检查并重载 |
| `local` | 只在本机演练 | 使用测试证书，不给公网客户使用 |

`proxy` 不会自动改面板。在 `/opt/newapi-meta/runtime/` 根据**前置反代在哪里运行**选一份配置。宿主机或 host 网络选 `front.caddy` 或 `front.nginx`。与 New API 共用可信 Docker 网络的桥接容器选 `front.docker.caddy` 或 `front.docker.nginx`，容器内的 `127.0.0.1` 会指向它自己。[判断网络和切换入口](docs/full-install.md#4-已有反向代理时怎样接入)

1. 运行 `sudo ./meta check` 做本机检查，再从站外打开主站 `/api/status`、兼容站 `/v1/files` 和兼容站 `/api/status`。**不带 Key** 时预期依次为 `200`、`401`、`404`。这里的 `401` 表示文件需要鉴权。
2. 登录主站「渠道 → 编辑 Meta 官方渠道 → 插件配置」，核对[两个下载域名](docs/download-origins.md)。`primary_domain` 填主站，`compat_domain` 填兼容域名。打开主站 `/meta-admin/users`，点「同步渠道与历史」，再按用户编号选择隔离方式。核对模型、价格和分组后再开放。
3. 在主站「API 密钥」领取新 Key 时，完整版会自动登记。老站先用原站内 Key 做[一次不生成视频的检查](docs/usage.md#遇到-428-怎么办)，再按[验收步骤](docs/full-install.md#5-怎么知道装好了)确认文件和历史权限。

### 给已有渠道补短读授权

有些播放器打开视频时只问「能给我前两个字节吗？」上游可能仍准备发送整片。**短读**让 Resources 核对权限后只取需要的开头，减少不必要的传输。此项仅适用于完整版，普通生成和下载可以不启用。客户继续用原来的站内 Key 和地址。

1. **找到原渠道。** 在主站「渠道」记下数字编号。确认它是「任务插件 → Meta」、一条渠道一把官方 Key，两个[下载域名](docs/download-origins.md)都与本站一致。保留已保存的 Key、分组和价格。
2. **按编号授权。** 用超级管理员登录主站，在同一浏览器打开 `https://gateway.example.com/meta-admin/users#channels`，把域名换成自己的**主站**。点「读取渠道与授权」。在目标编号的「待授权」行点「验证码同步」或「通行密钥同步」，按提示验证。每条需要短读的渠道做一次。无需点「新增渠道」或「更换密钥」。
3. **看状态。** 再点「读取渠道与授权」，在用渠道应显示「启用 · 已同步」，上方应有「独立探测已配置」。显示「未开启」时由服务器管理员[选一次出口](docs/channel-management.md#首次开启独立探测)。已有成片可点「同步渠道与历史」补归属。这个按钮不能代替逐条授权。
4. **用成片确认。** 拿这条渠道的一份有效成片，按[两字节检查](docs/usage.md#验证两字节短读)操作。客户端收到 `206` 和 2 字节后，在服务器运行 `sudo ./meta playback-stats`，按本次下载编号找到 `source_path=official` 和 `origin_bytes=2`，才确认这次确实从上游短读。只看 `206` 无法区分普通转发与短读。

[只有登录密码、看不到渠道或显示已封存怎么办](docs/channel-management.md#从原版渠道页面接入已有渠道) · [新视频如何自动确认渠道](docs/channel-management.md#管理令牌与授权) · [更换 Key 保留历史](docs/channel-management.md#更换密钥和历史视频)

### 完整版怎么用

客户填 `https://meta.example.com/v1`。在这个域名上，用 `POST /v1/files` 上传自己的 MP4，保存返回的 `file-…` 编号。编辑用 `"reference_videos":[{"file_id":"file-…"}]`，续写用 `"previous_video":{"file_id":"file-…"}`。用 `GET /v1/files` 查看文件，用 `GET /v1/videos` 翻看本站视频历史。[复制上传、引用、分页、下载和删除示例](docs/files-and-history.md)

| 站长给某个用户选的模式 | 同一账号下 Key A 上传文件或生成视频后，Key B 能看到什么 |
|---|---|
| 账号级（默认） | A 和 B 共享这个账号的个人资源。不同账号默认互不可见 |
| 密钥级 | B 看不到 A 的个人资源，知道编号也不能下载或引用。无法确定原 Key 的旧资源会隐藏，切换模式保留数据 |

账号级可另外做[项目授权](docs/resources.md#项目授权)，允许成员看摘要或复用指定文件。密钥级暂停项目共享。文件和历史限本站可确认归属的资源，不会列出共用 Meta 官方 Key 背后的整个项目。历史索引不延长上游视频有效期，重要成品请及时下载。

## 从基础版升级到完整版

**可以直接升级，跳过兼容版。** 已经用了兼容版也走同一流程。下面以原渠道编号 `7` 为例。[查看原版 rc.53 逐级升级实测和保留项](docs/history/36-从基础版逐级升级验收.md)

1. **记录和备份。** 在主站「渠道」记下 Meta 官方渠道的数字 ID、启停、模型、分组和价格。留一条仍可下载的旧任务号做比对。备份原版数据库、加密配置、旧插件和反向代理配置。保留原渠道、用户和令牌。rc.47 站点先在测试环境验证原版升级至 rc.53。
2. **复用原渠道。** 按[准备服务器并下载工具](#准备服务器并下载工具)完成检查，在项目目录执行 `sudo ./meta install --channel 7`，将 `7` 换成自己的渠道编号。向导激活同一标识 `meta-muse-video`，保留渠道 Key、已选模型和定价，只补空白域名。已有域名不一致会停止，请先核对。
3. **切换两个入口。** 按[选择入口并检查](#选择入口并检查)接入。原兼容版用同一子域名时，把旧的直接改写规则换成完整版入口，避免绕开文件和历史鉴权。其他渠道仍从主站调用。多条官方渠道请[逐条核对两个域名](docs/download-origins.md)，然后同步。
4. **先验旧数据。** 在后台比对原有价格、分组和其他渠道。用原站内 Key 比对两个域名的模型目录，查询并下载同一条旧视频。检查 `data.url` 是否跟随查询域名。用同一账号的两把 Key [测试一份自有小文件](docs/files-and-history.md)，确认账号级可共享、密钥级互相不可见。把测试账号切回预定模式，再恢复对客使用。无需重新生成视频。
5. **遇到问题。** 单把 Key 返回 `428 key_binding_required` 时，按下方步骤补绑即可。若需回退整个站点，先暂停新写入，保留新资源目录，按[回退说明](docs/upgrade.md)核对原插件与入口，恢复原来对应的访问控制。退回基础版将失去逐 Key 隔离，先限制受影响账号的访问。

**客户需要改什么**　原主站地址和站内 Key 可以继续用。原来已经用兼容域名且域名不变的客户，也可保留地址。开始使用文件或历史列表时，按[完整版用法](#完整版怎么用)访问兼容域名。

### 老站遇到 428 怎么办

完整版需要确认**这把站内 Key 属于哪个账号、对应哪一把令牌**，才能决定能看哪些文件和视频。已绑定的 Key 可直接用。旧 Key 有能确认归属的使用日志时，首次访问会自动补绑。以前保存但从没用过的 Key，或日志已清理的 Key，若尚未绑定，就可能收到 `428 key_binding_required`。

- **自己创建的 Key**　登录原 New API **主站**，打开「API 密钥」`/keys`，刷新页面后查看或复制**原来那把**完整 Key 一次。绑定成功后用原 Key 重试，无需换钥、改客户端或先付费生成。
- **由平台发给你的 Key**　请发放方核对绑定，不要把密钥发给客服。分发商可在[发放程序中自动完成绑定](docs/resources.md#发放程序如何自动绑定)，下游客户无需登录。

这项检查与 Meta 官方渠道的短读授权分开。[老站切换前后怎么检查](docs/full-install.md#老站升级时检查站内-key) · [如何确认已恢复](docs/usage.md#遇到-428-怎么办)

### 日常维护

**已经装了完整版，想减少视频拖动流量**　先备份站点，再按[更新与检查](docs/video-range.md#站长升级和自检)更新现有资源容器。单独更新播放能力无需新增容器或表。运行 `sudo ./meta playback-stats` 查看效果。短时缓冲默认开启，首次读取大偏移仍需等上游发来相应字节。

已用一键工具部署后，在 `/opt/newapi-plugin-meta` 运行 `sudo ./meta` 打开菜单。按需执行 `backup` 备份、`verify` 验证、`restore` 恢复、`upgrade --latest` 升级或 `uninstall` 卸载，例如 `sudo ./meta backup`。默认卸载保留数据。

**配套备份只覆盖本项目管理的数据和配置。** New API 的账号、密钥、余额、原任务及日志，外层代理和证书都要另行备份。备份包含敏感数据，请限制访问。[完整操作步骤与恢复演练](docs/full-install.md#6-常用操作速查) · [隔离实测记录](docs/history/35-完整版安装与恢复演练.md)

## 选择客户端地址

在软件中找到「接口地址 / Base URL」和「API Key」。Key 填站内令牌，模型名按站长实际开放的填写，例如 `muse-video-2.0`。**根据软件自动拼接的路径选一列**，避免地址中出现两次 `/v1`。

| 客户使用的入口 | 软件自动加 `/videos` | 软件自动加 `/v1/videos` |
|---|---|---|
| 主站通用，三种方案均可用 | `https://gateway.example.com/v1` | `https://gateway.example.com` |
| 主站增强，仅视频 | `https://gateway.example.com/muse/v1` | `https://gateway.example.com/muse` |
| 兼容版或完整版，文本、图片、视频共用 | `https://meta.example.com/v1` | `https://meta.example.com` |

- 主站通用的创建响应有任务号和状态，缺少 `type`、`seconds`。程序需要这两个字段时，选主站增强入口或兼容域名。
- 部分 SDK 会丢掉 `/muse` 前缀。增强下载在 rc.53 使用同站 `307` 跳转，也可以按任务号直接请求主站 `/v1/videos/{id}/content`。
- 已有 Meta 官方示例且使用支持的协议时，替换地址和 Key 即可。视频创建使用 JSON。自动改发 multipart 的 SDK 请先核对[请求格式及兼容范围](docs/official-api-compatibility.md)。只向受信任的本站入口发送站内 Key。

## 检查连接

**站长先查上游。** rc.53 在渠道中明确指定测试模型 `muse-catalog-check`，并把它的普通按次价设为 0（rc.53 选项叫「按次（已弃用）」），再使用渠道行「测试连接」检查视频可见性。指定真实模型测试或批测可能收费。rc.47 使用[独立检查命令](docs/compatibility.md)。

**客户再查自己的权限。** 在 Bash 终端执行下方命令。Mac 默认终端可先输入 `bash` 回车。把示例替换为自己的站点根地址，兼容版和完整版也可以用 `https://meta.example.com`。粘贴站内 Key 时屏幕不会显示内容，按回车继续。

```bash
export NEW_API_BASE_URL='https://gateway.example.com'
if read -r -s -p '请输入站内 Key ' NEW_API_TOKEN; then
  echo
  export NEW_API_TOKEN
  printf 'Authorization: Bearer %s\n' "$NEW_API_TOKEN" | curl -fsS -H @- "$NEW_API_BASE_URL/v1/models"
fi
```

在结果中找到站长已开放的模型名即可。这个步骤不生成内容，也不验证下载和实际扣费。找不到型号时先看[常见问题](#常见问题)。

### 完成第一笔视频任务

**下面的 `create` 会提交一笔可能收费的任务。** 已有任务号时跳过创建，直接续查。在同一个终端进入解压后的项目根目录，保留刚才的环境变量。脚本会自动查询进度并把成品下载为 `first.mp4`。

```bash
python3 scripts/muse.py create \
  --prompt 'A wooden boat floats on a calm lake at dawn.' \
  --duration 4 --ratio 16:9 --out first.mp4
```

使用主站增强入口时，在 `create` 后加 `--meta`。兼容域名直接运行上面的命令。脚本使用域名根地址，末尾不加 `/v1` 或 `/muse`。提交后断线先查站内记录，避免重复生成。需要续查时，把下面的 `task_示例` 换成完整任务 ID。

```bash
python3 scripts/muse.py get --id 'task_示例' --out result.mp4
```

**已有完整版想减少首次拖动等待**，在管理工具目录运行 `sudo ./meta upgrade --manual --adaptive on`，再用 `sudo ./meta playback-stats` 查看性能。保留既有出口，原来关闭播放缓冲的站点需加 `--playback on`。只有 IPv4 且渠道已填 SOCKS5H 的站点，可[按步骤授权继承代理](docs/playback-routing.md)，之后仍只在 New API 后台修改代理。客户调用方法不变。查看[冷启动与真实代理验收](docs/history/40-首次拖动与渠道代理继承.md)。

**想让客户第一次打开时就有小体积视频可看**，按[播放副本教程](docs/playback-previews.md)更新 Resources。到主站的 `/meta-admin/users`，在「视频播放优化」读出设置。默认「按需生成」适合多数人，第一次仍播放原片。观看率高的用户可以单独选「提前生成」，查询视频已完成时即开始准备，准备好再打开可直接播放副本。客户沿用原地址和 Key。要求原画可选「关闭」。[查看双域名同节点实测和资源开销](docs/history/41-播放副本与同节点验收.md)

**怎样启用拖动优化**　已用完整版的站长按[升级步骤](docs/playback-previews.md#站长操作)更新现有 Resources 和 Caddy。登录主站，打开 `/meta-admin/users`，点击「读取设置与统计」。想减少原片核验和跳转，选择「1 秒内复用成功核验」「直接使用带版本的 data.url」「首批优先」，保存后重新读取。新站默认如此。升级保留原有核验时长、链接设置和播放模式，无需重传 `plugin.js`。[双线路实测、流量和日志对照](docs/history/44-快速拖动与核验复用验收.md)

**实测效果**　同一条已就绪视频在两条代理线路上交替测试两个域名。首次拖动中位数从 1.32 秒降至 1.02 秒，连续快速拖动从 1.41 秒降至 1.12 秒。快速拖动的 Resources 发送总量增加 1.2%，逐次等画面显示的十次定位组增加 25.0%。原片正文回源保持为零。数值限于本次样本。

**选哪种核验方式**　短时复用仍逐次检查身份和任务归属，原片撤回的识别最多可能延后到 1 秒窗口结束。要求立即识别时选「严格」。使用已就绪任务返回的 `data.url` 可以少一次 307。自行拼接固定地址的播放器保留原跳转，普通下载保留原片。

**播放慢怎么查**　先看副本是否就绪，再在管理页运行网络诊断。遇到偶发卡顿时可临时开启「播放明细」，通过响应头 `X-Meta-Trace` 核对匿名编号。查看 `sudo ./meta playback-diagnose` 或管理页的最近请求，用完关闭。[操作、数据含义及回退](docs/playback-previews.md#站长如何看统计)

**视频还没缓冲完就来回拖动**，完整版已安装的站点按[升级步骤](docs/playback-previews.md#站长操作)更新现有 Resources 和 Caddy。浏览器播放副本会先发目标位置附近的一小段，客户继续看时再扩大范围。客户的播放器、域名、Key 和调用代码照旧。单独更新播放能力无需新增容器或修改原版 New API。站长可在播放优化页查看分段、请求中止和校验合并次数，用 `sudo ./meta playback-stats` 分别看两个入口写出了多少字节。[查看统计口径和使用限制](docs/playback-previews.md#站长如何看统计) · [查看双域名实测，含等待未缩短的情况](docs/history/42-连续拖动与分段流量实测.md)

**播放器只取开头两个字节时**，有些上游仍会发送整片。完整版站长可以[开启双字节探测](docs/video-range.md#只取前两个字节)。支持该能力的站点可升级现有 Resources，不增加常驻容器。这个选项默认关闭，需要按渠道单独授权。一次 9.18 MB 视频的[两域实测](docs/history/39-视频双字节探测与用量验证.md)中，40 次独立探测平均每次接收约 36 KB。不同网络和上游的实际结果会变化。

**下载中断时**，保留已有文件，使用同一任务号和文件名执行下面的命令。它检查已下载的内容，只续传剩余部分，不会再次提交生成。完整版站长请参考[资源服务更新说明](docs/video-range.md)。播放器也要在每段请求上携带站内令牌。

```bash
python3 scripts/muse.py get --id 'task_示例' --out result.mp4 --resume
```

测试结束后运行 `unset NEW_API_TOKEN` 清除本次终端中的令牌。

[直接用 curl 创建、查询、下载](docs/official-api-compatibility.md#用同一套请求验证) · [外链编辑 JSON](examples/video-https-edit.json) · [外链续写 JSON](examples/video-https-extend.json) · [文本、工具、图片与视频调用手册](docs/usage.md)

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

在 rc.53 打开「系统设置 → 计费与支付 → 模型定价 → 模型价格」。以下步骤适用于新站，升级时保留原有售价。

1. 点 `muse-video-2.0` 这行，等右侧出现「默认价格」「普通价格」「Meta」。在「默认价格」把「可视化编辑器」切到「表达式编辑器」，用下式替换原内容。
2. 点「Meta」页签，打开「为此服务方单独设置」，核对或粘贴同一条表达式。插件专属价优先，两项不会相加。额外的请求规则倍率留空。
3. 点击「保存模型价格」，在确认页核对型号和 `meta-muse-video` 两行，点击「确认保存」。若提示「自定义表达式无法预览」，保持表达式模式，保存后重开核对。切回可视化编辑可能丢弃公式。
4. 单独设置免费检查。点「添加模型」，名称填 `muse-catalog-check`，选「按次（已弃用）」，固定价格填 `0`，保存并确认。已有该条目就直接检查，不要重复添加。

```text
tier("720p", (u("seconds") + u("input_video_seconds")) * 0.08)
```

| 单笔示例，倍率均为 1 | 创建预扣 | 官方用量 | 净扣费 |
|---|---:|---|---:|
| 纯文生 4 秒 | $0.32 | 输入 0 秒，输出 4 秒 | $0.32 |
| HTTP(S) 编辑或续写，申请输出 4 秒 | $2.72 | 输入 4 秒，输出 4 秒 | $0.64，退 $2.08 |

参考图、音频、视频和续写视频均可使用公开的 HTTP(S) 素材直链。HTTP 为明文，私有素材或签名链接请用 HTTPS。[支持范围与示例](docs/usage.md#https-视频编辑和续写)

只要包含 HTTP(S) 视频，整单按 30 秒总输入加申请的输出秒数预扣。无需发送 `input_video_seconds`。成功按有效用量多退少补，失败由宿主退款。用量不全时最多追加两次只读查询，仍不全则保留预扣，进入[人工核账](docs/billing.md#外链核账)。

文本按输入、缓存和输出 Token 计费。搜索按实际查询条数收费。图片按张收费，Image 1 的 Responses 路径要配套设置图片工具价。折扣或溢价在分组设置一次。

[各型号表达式](docs/billing.md) · [七项工具价格](docs/billing.md#工具价格) · [下载离线试算页](https://raw.githubusercontent.com/LickJCR/newapi-plugin-meta/main/examples/pricing.html) · [价格配置参考](examples/prices-usd.json)

## 常见问题

| 现象 | 优先检查 |
|---|---|
| 上传提示未知字段 `channelConfig` | 确认下载的是 2.3.13 的根目录文件，核对[宿主兼容表](docs/compatibility.md) |
| 上传提示未知字段 `upstreamError` 或只能用视频 | 2.3.13 不声明该可选字段。若只显示视频，请核对[宿主能力](docs/compatibility.md) |
| 官方目录偶尔为空或少了视频 | 保存并重开渠道，确认团队、Key、模型权限和出口。不要用空结果覆盖已有勾选 |
| 目录能读取，生成却返回 HTTP 402 | 核对 [Meta 团队账单](docs/error-handling.md)。目录通过只验证了当前目录访问。主站标准视频接口的详细提示需同步更新已有 Resources |
| 后台可见，客户的 `/v1/models` 没有 | 检查模型是否已加入并保存、渠道启用、分组、令牌白名单及价格 |
| 点测试报 `model_price_error` | 视频使用任务表达式。用独立零价的目录检查，保留视频原定价 |
| 创建后没有 `type` 或 `seconds` | 检查实际 URL。原版首包固定，选择增强入口或专用域名 |
| 视频或文件返回 `428 key_binding_required` | [由发放程序或所属账号补绑原 Key](#老站遇到-428-怎么办)。若新 Key 也普遍失败，站长核对[主站转发和绑定响应头](docs/resources.md#绑定与排障) |
| 下载返回 307、401 或 404 | 只向可信本站发送站内令牌。优先用原站 `/v1/videos/{id}/content`，检查任务归属和状态 |
| 能生成视频，取两个字节却仍有整片流量 | [按原渠道补授权](#给已有渠道补短读授权)，再[查本次下载回执](docs/download-check.md#判断短读是否生效)。模型目录、历史同步、独立探测分别核对 |
| 成功后仍显示 30 秒预扣 | 按任务号合并扣费和退款行，检查两项官方用量及[异常记录](examples/video-reconcile.sql) |

## 网络出口

只有在对照测试确认需要时才调整出口。已有可用 IPv6 的 Docker 主机见[安装、检查、更新和卸载](docs/ipv6.md)。仅有 IPv4 时可在 Meta 渠道填[独立 SOCKS5H 地址](docs/proxy.md)。这些设置影响网关访问 Meta 的路径。上面的 Caddy 规则只处理客户访问网关时的路径。

## 验证与维护

### 双域名下载实测

2026-12-22，在 **2.3.13 + 原版 rc.53 完整版**上给独立测试渠道授权，Mac 经主站和兼容站各生成一条 4 秒真实视频。合计核对 16 次下载请求，未升级版本。

| 检查项 | 结果 |
|---|---|
| 整片与文件一致性 | 两条视频各从两个域名下载，4 次均为 `200`，均能完整解码。同一视频的两份 SHA-256 一致。最快 3.161 秒，最慢 20.143 秒 |
| 前两个字节 | 8 次获准请求全部返回 `206`，前缀和总长均与原片吻合。平均 1.823 秒，回退到普通下载 0 次 |
| 权限 | 密钥级交叉读取 4 次均为 `404`。切换账号级后，同账号跨 Key 的 4 次读取全部成功，已计入上面的 8 次 |
| 流量 | 8 次短读只取 16 字节视频正文，专用连接实际接收 275,515 字节。4 次整片下载合计 19,136,302 字节。连接流量与云厂商计费口径不同 |
| 日志与扣费 | 本轮 `broken pipe`、`context canceled` 均为 0。只扣两次生成费，共 320,000 站内额度，按本站换算为 0.64 美元。下载未再扣费 |

本轮使用新样本。上轮临时渠道未单独授权，曾有 6 次普通路径回退、4 条内部断管。[两轮差异、逐条耗时、流量、清理与验证范围](docs/history/58-短读授权与双域名下载验收.md) · [自己验证](docs/usage.md#验证两字节短读)

### 以往版本

**2.3.5 修复完整版升级后 Caddy 可能继续读取旧文件的问题。** 已用一键管理工具的站点，在维护窗口按[升级步骤](docs/full-install.md#升级)执行。旧站首次自动迁移会重建一次受管 Caddy，连接可能短暂中断。以后配置相同会复用，只有路由变化时优先热加载。只上传插件的客户不涉及挂载迁移。使用自有反代的客户可查[目录挂载说明](docs/caddy-docker.md#目录挂载)。[本版验收](docs/history/50-入口挂载升级与回退.md)

2.3.4 修正了视频将上游账单拒绝误报为参数错误的问题。转发模式也会过滤上游账单链接。完整版由现有 Resources 处理主站标准提交。参见[错误对照表](docs/error-handling.md)、[升级说明](docs/upgrade.md)和[实际验证](docs/verification.md)。[正式站两个域名实测](docs/history/49-双域名计费提示与新渠道实测.md)已区分 400 与 402，新渠道九个型号都取得真实输出，HTTP 外链视频编辑和续写均按实际秒数退回差额。

2.3.3 已在 rc.38 至 rc.53 的 16 个官方插件运行时检查注册、撤销与对应功能。rc.47、rc.51、rc.53 三个官方 Docker 的后台回读了同一份文件摘要。[隔离验证](docs/history/46-单文件自动识别.md)使用模拟 Meta。[线上验收](docs/history/47-升级与官方账单拒绝.md)确认双域名、旧任务及数据保留，九个型号的生成请求被上游团队账单状态阻止，未完成真实付费验收。

2.3.2 在四版原版插件运行时验证了路由注册和卸载。rc.47、rc.51、rc.53 使用原版 Docker 和模拟 Meta 验证图片生成、编辑、差额结算、失败与 HTTP 素材。[查看验收范围](docs/verification.md)

2.3.1 在原版 rc.47 和 rc.53 分别通过 222 和 373 项离线插件用例。rc.53 资源版通过新旧 Key 绑定、双入口、按用户切换隔离和每分钟 1 次的模型限流对照。生产验证无新增身份探针、HTTP 400 或消费记录。[本版验收范围与复测](docs/history/34-密钥自动绑定与限流验收.md)

2.3.0 资源服务使用 rc.53，已在[隔离环境](docs/history/32-独立SQLite与逐用户隔离.md)验证带文件迁移、浏览器管理页及模拟编辑和续写。[生产升级与 Mac 实测](docs/history/33-独立资源服务生产升级与实测.md)核对了 14 条历史任务、双入口下载、按账号切换规则、跨 Key 拒绝，以及真实文生视频和文件编辑两笔扣费。

v2.1.0 在 rc.47 通过 222 项运行时检查，在 rc.53 通过 373 项。rc.53 正式站有九模型 86 笔真实请求记录，含两笔外链视频退款。正向补扣、缺用量和审核失败使用模拟上游。后续另经 Docker Caddy 完成[九模型 9 笔公网实测](docs/history/29-Caddy九模型实测.md)，两张图片和 10 秒视频解码通过，站内净扣 447,604 额度。两轮账单分开记录。

[版本变更](CHANGELOG.md) · [复测方法](tests/README.md) · [逐笔脱敏账单](tests/evidence/live-210.csv) · [历史开发记录](docs/history/README.md) · [升级和回退](docs/upgrade.md)
