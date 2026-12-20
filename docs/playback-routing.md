# 视频播放提速与自动继承渠道代理

适用于原版 New API `v1.0.0-rc.53` 和本站[完整版](full-install.md)。同一份 2.3.1 插件，升级现有 Meta Resources。客户端继续在原域名带站内 Key 访问原下载地址。不接触 New API 数据库，不增加常驻服务。新版[播放副本](playback-previews.md)仅在 Resources 自己的 SQLite 保存播放设置，已有渠道和代理继续按原任务使用。

## 先判断自己需要做什么

| 站长情况 | 选择 | 部署后的表现 |
| --- | --- | --- |
| 只需要改善播放，不希望给资源服务额外的访问权限 | 保持已有出口，开启自适应 | 原版下载继续用原渠道的网络。Resources 合并并发检查、边读边发、记录等待时间 |
| 服务器只有 IPv4，New API 渠道已经有可用的公网 SOCKS5H | `inherit` | 自动继承每条已授权的官方渠道代理。渠道明确为空时，独立探测交回原版 |
| 有可靠的原生 IPv6，同时希望优先用渠道代理 | `inherit-ipv6` | 只在官方渠道明确返回空代理时，允许独立探测经 IPv6 直连。故障、缺字段或拒绝访问不触发 IPv6 直连 |
| 不想长期保留管理令牌 | `manual` | 站长在资源管理页同步，代理只在进程内存中。变更或重启后再次同步 |
| 已有专用 IPv6 出口或明确允许直接连接 Meta | `ipv6` 或 `direct` | 使用资源容器的 IPv6 或默认网络。独立探测不读取原版代理设置，必须走代理的站点请选继承 |
| 停用独立探测 | `off` | 不再挂载两个外部授权目录，保留普通播放缓冲。只读两个字节也可能收到整片上游流量 |

**客户无需提交自己的代理。** 管理员只在 New API 渠道里维护代理。Resources 只为通过原版任务和站内权限验证的已完成视频代取数据。原版普通下载、提交、查询、扣费仍由原版本身处理。已有站点不会被升级程序自动换出口。

## 已有完整版怎么升级

先确认主站和兼容域名都能访问。等本轮播放结束，备份原版站点及配套服务。以下命令适用于默认目录。自定义站点请给每条 `./meta` 命令加同一份 `--home` 参数。升级期间资源请求会有短暂停顿。

```bash
cd /opt/newapi-plugin-meta
sudo git pull --ff-only origin main
sudo ./meta check
sudo ./meta backup
```

只想提速且保留原出口，可以直接运行下面两行。已有的 `--playback off` 站点只在明确接受内存缓冲后开启。

```bash
sudo ./meta upgrade --manual --playback on --adaptive on
sudo ./meta playback-stats
```

只有基础版或兼容版的站点，先按[安装教程](full-install.md)装好两域和资源服务。之后按需授权。单独更新 `plugin.js` 不会改变播放服务。

## 如何让 Resources 读取渠道代理

1. 在 New API 主站的渠道管理里编辑对应的 **Meta 官方渠道**。检查上游为 `https://api.meta.ai`，渠道已启用并绑定 `meta-muse-video`。在高级设置的渠道代理框中保存[有效的 SOCKS5H 地址](proxy.md)。资源服务支持公网代理及可解析到公网地址的域名。保存后用同一渠道检查模型可见性，记下数字渠道编号。
2. 站长在原版主站的[个人安全页面](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/web/src/routes/_authenticated/security/index.tsx)（主站地址后加 `/security/`）找到访问令牌管理，创建专用令牌。选择合理的过期时间，只勾选下表所需的读权限。不要选择写入、删除或全部权限。完成安全验证后妥善保存令牌。
3. 在服务器按提示输入两种不同的授权。例子中的 `7` 换成你的渠道编号。已有正确的 `probe-key` 文件时跳过第一行。多条官方渠道逐个写入对应的官方 Key。管理令牌只保存一次。不要把任何凭据写入命令行参数、聊天、Compose 或 Git。
4. 升级并检查。只用 IPv4 的服务器也可以使用 `inherit`，前提是 Resources 能连到渠道代理的 IPv4 入口，代理端能访问 Meta。

| 管理令牌权限 | 用途 | 授权边界 |
| --- | --- | --- |
| `channel:read` | 读取已授权编号的渠道设置 | [原版渠道接口](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/router/channel-router.go)可返回代理账号和密码。只读同样敏感 |
| `log:read` | 自动核对本站新任务的原始渠道 | 新任务在历史同步前可能尚无渠道号，单渠道也可能出现。此权限可见[原版其他日志接口](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/middleware/access_token_routes.go)，不愿授予时可主动同步历史，未确定归属时交回原版 |

```bash
sudo ./meta probe-key --channel 7
sudo ./meta proxy-token
sudo ./meta upgrade --manual --playback on --adaptive on --probe-origin inherit
sudo ./meta check
sudo ./meta playback-stats
```

也可以直接运行 `sudo ./meta`。菜单 10 输入 Meta 官方 Key，菜单 11 输入专用的原版管理令牌，菜单 4 选择出口 1、开启提速并保留后台。两个命令的输入都不回显。管理工具核对令牌格式，实际权限由原版判断。

**成功标志**为 `proxy_mode` 是 `inherit`，首次同步后 `route_ready=1`，`proxy_channels` 等于已授权且确实有代理的渠道数。等约 30 秒再看，`route_syncs` 应增加。找一条已有成片，按[双字节检查](video-range.md#启用步骤)请求。冷探测应看到 `proxy_requests` 增加，`proxy_errors` 和 `probe_fallbacks` 未增加。浏览器直接请求 `bytes=0-` 时走原版，不能拿它验证独立代理。

### 不保留管理令牌的做法

只运行 `probe-key`，再执行下面的命令。登录主站，打开 `/meta-admin/users`，点击同步渠道与历史。代理更新、资源服务升级或重启后再次同步。原版登录会话只用于这次站长操作。同步前已知渠道的专用探测可能返回 503。

```bash
sudo ./meta upgrade --manual --playback on --probe-origin manual
sudo ./meta playback-stats
```

这里的 `upgrade --manual` 表示保留原版后台配置，`--probe-origin manual` 控制代理由谁同步，两项彼此独立。

## 它如何保护出口和文件

- 仅对存在 `channel-编号.key` 的官方插件渠道读取设置。自动模式启动时读取一次，之后每 30 秒刷新。单轮有 20 秒时限，自动快照有效期最多 60 秒。撤销权限、换代理、删除或停用渠道后，下一轮撤下受影响的出口和播放会话。已经发出的字节无法收回。不要假设修改会实时生效。
- 先查资源库中的原任务渠道号。尚未确定时，自动模式可使用原版任务接口精确核实任务编号、用户、平台、完成状态和渠道。只在唯一匹配且该渠道已同步本站域名时补齐原记录。绝不按分组顺序、客户传入的编号或试用多把 Key 选择渠道。
- 指定代理后只拨该代理，目标域名由代理解析。专用探测只请求 `api.meta.ai:443`，跳过独立 CDN 地址。代理认证失败、连接拒绝或渠道配置异常均不切换直连。超时最多额外重试一次同一代理。已知渠道不可用时返回通用服务错误，不把代理错误详情发给客户。未确定渠道归属时交给原版选择出口。
- 官方 Key 来自 `/etc/newapi-meta-probes/<站点标识>/channel-7.key`。管理令牌来自 `/etc/newapi-meta-route-auth/<站点标识>/access.token`。文件由 root 持有，组 65532，权限 0440，站点子目录 0750。管理令牌目录只挂给自动继承模式。文件只读并不缩减凭据本身的权限。站点备份、SQLite、统计和镜像都不保存它们。原版自身数据库及备份仍须保护。
- 代理配置只在内存保留。SOCKS5H 负责远端解析，账号密码认证本身不加密第一跳。请使用受信网络或受保护的传输路径，参见 [RFC 1929 第 3 节](https://www.rfc-editor.org/rfc/rfc1929#section-3)。不必为这一功能开放其他目标或改变现有来源限制。

## 播放为什么有时还需要等

普通播放的第一次开放区间若来自 Chrome 视频元素，满足[首段条件](video-range.md#播放缓冲)时先返回 128 KiB，避免播放器只想读取头部却在反向代理里排队发送整片。`browser_intros` 统计此类响应。未命中播放副本时，客户端收到的是原视频的字节。命中[播放副本](playback-previews.md)后，浏览器会收到独立编码的 MP4，原片下载仍按原路径处理。只有首帧是关键帧的长视频，即便服务端已完成缓冲，客户端仍可能要接收并解码前面大量画面。

HEAD 和前两字节探测不会触发高速预读。开启提前生成后，查询一条已完成的任务会触发独立的原片预取。上游有正确的 206 时沿用原生分段。整片 200 且已知长度时，原版媒体流可以边读边发。两字节专用流先用 32 KiB 的 [HTTP/2 流接收窗口](https://pkg.go.dev/net/http#HTTP2Config)。明确连续读取或拖到后面后，才按需预读。合并同一身份并发的任务检查，已验证的缓冲会并行检查任务和 HEAD。两个检查及最终归属验证均通过才交付。

小窗口续读有明显等待、仍需超过 1 MiB、且预计剩余超过 1 秒时，允许在前 256 KiB 内切换一次。先关小窗口，再从同一渠道开启 2 MiB 窗口。先核对凭据、文件长度、可用版本字段及已读前缀，匹配才继续。切换失败会中断当前流，禁止拼接不同的文件。快流、小文件、仅探测和独立 CDN 不会因此启动第二个 GET。没有原生分段时，首次定位到 80% 仍可能需要从头读取前面的大部分视频。

运行 `sudo ./meta playback-stats` 观察累计增量。每次资源服务重启清零。耗时以毫秒显示，`timing_ms` 每项保留最近 128 个样本的中位数、P95、最大值、最后一次和累计样本数。不同阶段可能重叠，不能相加当作客户首帧时间。

| 现象或字段 | 怎么看 |
| --- | --- |
| `auth`、`task_check`、`head`、`resolve_route` | 站内身份、原版任务、下载复核与新任务归属核查 |
| `proxy_connect`、`tls`、`origin_ttfb`、`metadata` | 独立连接使用的连接至 TLS 开始（含代理握手）、TLS、请求开始至首字节和元数据耗时。复用连接不会重复握手 |
| `stock_media_headers`、`seek_wait`、`client_write`、`switch` | 原版到响应头、等目标字节、单次写入、切换并复核前缀。原版内部至 Meta 的握手不可从外部直接拆分 |
| `hits`、`joins`、`task_joins`、`origin_reuse` | 已完成缓冲命中、在途合并、并发任务合并和复用上游连接 |
| `prefetch`、`boosts`、`boost_replayed_bytes`、`boost_errors` | 播放预读、提速切换、重复校验的前缀字节、切换失败 |
| `origin_bytes`、`served_bytes`、`probe_transport_bytes` | 播放读取正文、写给客户的正文、独立连接读取量。公网流量另看网卡，浏览器解码另看[实际播放](../tests/README.md) |
| `route_ready=0` 或同步失败增加 | 检查令牌期限、权限、文件权限、渠道启停、域名及代理格式。轮换管理令牌后再执行 `proxy-token`，等一轮同步。手动模式请站长重新同步 |
| `proxy_errors` 增加 | 确认代理在线、认证正确，能解析目标并连接官方 443 端口。不要为排障改成默认直连 |

## 回退与恢复

只关闭提速、保留当前出口，用 `sudo ./meta upgrade --manual --adaptive off`。停用独立探测用 `sudo ./meta upgrade --manual --probe-origin off`。如需回到之前的固定 IPv6，请先确认原有 IPv6 可用并且站长允许该出口，再选 `--probe-origin ipv6`。运行 `check` 和 `playback-stats` 核对。回退不改动任务或客户价格。

正常升级保留已选出口和现有授权。空目录恢复需重新授权并启用。轮换官方 Key 时按原编号重新运行 `probe-key`。停用后确认容器不再挂载这两个目录，在原版安全页面撤销专用令牌。卸载保留宿主机凭据文件，由站长核对站点标识再决定是否移除。请另行安全保管必要凭据。
