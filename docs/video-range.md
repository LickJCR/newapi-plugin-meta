# 视频下载、断点续传和在线播放

**浏览器播放与原始下载**　下文说明原片的字节和缓存行为。新版完整版在副本就绪时可以对浏览器的播放请求返回同源 307，随后用独立的 ETag 和长度提供 206。命令行或 SDK 的常规下载仍取得原片。两种表示的偏移量不能混用，参阅[判定条件、限制和关闭方法](playback-previews.md)。

适用于运行新版 Meta Resources 的[完整版](full-install.md)。主站和兼容站都用同一个路径 `/v1/videos/{task_id}/content`。已有的成功任务只要还可下载，就能使用。无需再提交生成任务，也无需更换 Key。

| 方案 | 站长要做什么 | 客户获得的能力 |
| --- | --- | --- |
| 基础版 | 原版 New API 加插件 | 下载能力取决于上游是否返回分段 |
| 兼容版 | 再加 Caddy 入口 | 新域名可以下载，仍取决于上游的分段响应 |
| 完整版 | 在已有完整版更新资源服务 | 两个入口都能对常规已知长度成片补齐单段读取。支持中断后续传和带鉴权的播放拖动 |

## 用现有任务继续下载

以下示例在仓库根目录用 Bash 运行。准备 Python 3 和可读取这条任务的站内令牌。把域名和任务号换成自己的值。域名使用主站或兼容站根地址。站内 Key 只发给自己的可信站点。

```bash
export NEW_API_BASE_URL='https://meta.example.com'
read -r -s -p '请输入站内 Key ' NEW_API_TOKEN
echo
export NEW_API_TOKEN
TASK='task_示例'
python3 scripts/muse.py get --id "$TASK" --out result.mp4
```

上面的下载中断后，保留已经下载的 `result.mp4`。同一个终端里，使用同一任务号和文件名执行下面这行。新开终端请先重新设置域名、任务号和 Key。

```bash
python3 scripts/muse.py get --id "$TASK" --out result.mp4 --resume
```

- 仅 `get` 可以带 `--resume`。它查询已有任务，绝不会重新创建视频。若第一次下载还没写出文件，用第一条 `get` 命令。
- 脚本核对 `206`、范围、总长度和本地末尾最多 64 KiB 的重叠内容，确认后才续写。同一文件已经完整时不会重复追加。重叠检查无法发现更早位置的损坏，请始终选用同一任务的文件。
- 遇到整片 `200`、错误范围或内容不匹配，保留已有文件，换新文件名重新下载并比对。结束后执行 `unset NEW_API_TOKEN`。

## 给播放器开发者

主站与兼容站的标准下载路径都接受 `GET` 和 `HEAD`。每段都需携带 `Authorization: Bearer <站内令牌>`。用能为媒体请求设置认证头的客户端，或者由自己的应用后端在校验用户和任务归属后代理。浏览器裸 `<video src>` 不能直接设置自定义 Authorization 头。**不要把 Key 放进链接、HTML 或公开脚本。**

后端中转也要流式转发 `Range`、`If-Range` 和响应状态码，保留 `Content-Range`、`Content-Length`、`Content-Type`、`Accept-Ranges` 及私有缓存策略。每次拖动都应按新的偏移读取。避免先把整片读成 Blob 再交给播放器。播放器实际定位速度还受 MP4 关键帧、网络和上游响应时间影响。

| 请求 | 预期行为 |
| --- | --- |
| `HEAD` | 常规视频返回 `200`、文件长度和 `Accept-Ranges: bytes`，无响应体 |
| `GET` 不带范围 | `200`，完整视频 |
| `Range: bytes=64-191` | 视频足够长时返回 `206` 和 128 字节，首尾均计入 |
| `Range: bytes=524288-` | 从偏移量 524288 到文件末尾 |
| `Range: bytes=-128` | 最后 128 字节。短文件返回可用的全部字节 |
| 起点已超过最后一个字节 | 本地补齐时返回 `416` 和 `Content-Range: bytes */总长度` |
| `If-Range` 提供的强 ETag 或日期与当前版本不匹配，或服务无法验证 | 返回完整响应，客户端应重新下载，不能追加 |
| 单个请求要求多个分段或使用其他范围单位 | 忽略范围，按普通请求返回完整内容。请每次请求一个范围 |

使用[HTTP Range 语义](https://www.rfc-editor.org/rfc/rfc9110.html#section-14.2)和 [If-Range 条件](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.5)。接收方只有在确认 `206` 且返回的字节范围与已有文件吻合后才能拼接。跨域网页还要处理自己的 CORS 和凭证策略。

## 站长升级和自检

沿用原版 rc.53、已有的同一份 `plugin.js` 2.3.1、官方 Caddy 和 Meta Resources。无需增加容器、数据库表或修改原版源码。只上传 JS 不会更新资源服务。在已有一键管理目录按[升级手册](full-install.md#升级)操作。先备份原版站点，另用 `./meta backup` 保存配套资源。

```bash
cd /opt/newapi-plugin-meta
sudo git pull --ff-only origin main
sudo ./meta upgrade --manual
sudo ./meta check
sudo ./meta playback-stats
```

上述操作适用于后台已经配置好 2.3.1 的完整版。手动升级只更换配套服务，更新会短暂停止资源请求，请等在途任务结束。插件版本号保持不变。更新后用仍在有效期内的旧任务试读。在第一节的终端环境中分别对主站和兼容站执行。不要使用 `curl -L` 追随任意外部地址。

```bash
printf 'Authorization: Bearer %s\n' "$NEW_API_TOKEN" |
  curl -fsS -H @- --range 64-191 -D - -o /dev/null \
  "$NEW_API_BASE_URL/v1/videos/$TASK/content"
```

检查状态为 `206`、`Content-Length: 128` 和 `Content-Range: bytes 64-191/总长度`。若任一入口仍返回 `200`，先看外层 Nginx、Caddy 或 CDN 是否保留 Range 和 206，再检查两个入口的该路径是否都经过新版 Resources。不要公开缓存私有下载。遇到 `401` 请检查 Key，`404` 请核对账号、隔离模式和任务归属，`410` 请检查上游内容是否过期。

## 只取前两个字节

浏览器有时先发 `Range: bytes=0-1`，确认视频能否分段播放。在 Meta 返回整片时，普通转发可能在应用暂停前就把几 MB 全接收了。完整版有一个**默认关闭**的选项，允许现有 Resources 直接控制这一次读取。客户仍用原来的地址、站内 Key 和代码。只检查文件长度或权限时仍可用 HEAD。

### 站长先判断是否适合

- 需已安装本项目完整版，两个域名均经同一套 Resources，原版 rc.53 已开启对应渠道。仅上传 JS 无法启用。不会新增常驻容器，不会改动原版源码、插件版本、原有渠道和价格。
- 站长须允许 Resources 使用指定渠道的官方密钥。它可以读取这个 Key 的完整内容。只读挂载防止改写文件，**不能限制这把 Key 本身的官方权限**。只给自己维护并信任的镜像授权。若不同意，保持关闭即可。
- 渠道依赖 SOCKS5H 时，使用[自动继承或站长同步](playback-routing.md)。不需要代理时可选固定 IPv6 或默认网络。New API 容器的 DNS 和 hosts 设置仍独立于 Resources。
- `ipv6` 适合已有可用 IPv6 转发的 Linux Docker 主机。需要支持 [Compose 仅 IPv6 网络](https://docs.docker.com/reference/compose-file/networks/#enable_ipv4)。向导只为现有 Resources 加一个独立 IPv6 出口网络，不把它接入原版数据库网络，不自动修改宿主转发策略。原业务网络和 Caddy 保持原有配置。
- 请先备份原版站点和配套资源，等待在途请求结束。升级会短暂停止资源服务。若站点使用自定义 `--home`，每条管理命令都要加同一个参数。

### 启用步骤

**2.3.13 完整版优先使用网页。** 在主站 `/meta-admin/users#channels` 给[原版已有渠道补授权](channel-management.md#从原版渠道页面接入已有渠道)，无须重建。已显示「独立探测已配置」时直接[验证两字节短读](usage.md#验证两字节短读)。显示「未开启」时只需[选一次出口](channel-management.md#首次开启独立探测)。网页已同步的渠道跳过下面的文件操作。

#### 旧站使用独立文件时

先在 New API 后台的渠道列表找到 **Meta 官方渠道的数字编号**。以下用 `7` 举例，请替换为自己的编号。准备这条渠道对应的官方 Key，不能用客户的站内 Key。不要在命令行参数、聊天窗口或 Git 文件中写入密钥。

```bash
cd /opt/newapi-plugin-meta
sudo git pull --ff-only origin main
sudo ./meta backup
sudo ./meta probe-key --channel 7
```

最后一条会提示输入该渠道的官方 Key。也可以运行 `sudo ./meta`，选 10，再按顺序输入渠道编号和对应的官方 Key。输入时终端不回显。仅为要启用的官方渠道逐条执行，留意编号。凭据放在宿主机 `/etc/newapi-meta-probes/<站点标识>/channel-7.key`，文件归 root 和容器进程组 65532，权限 0440，站点子目录 0750。管理工具只打印文件位置。不要把别的文件放入这个目录。

按出口选择一种模式。以下用强制 IPv6 举例。允许直接使用资源容器默认网络时，将 `ipv6` 换成 `direct`。

```bash
sudo ./meta upgrade --manual --playback on --probe-origin ipv6
sudo ./meta check
sudo ./meta playback-stats
```

看到 `probe_enabled` 为 true 说明入口已开启。还要用一条已有成片验证授权和网络。按本文第一节设置站内 Key、地址及任务号。对照用的 MP4 要来自同一任务。测试地址使用自己的域名。下面的 `curl` 在客户终端执行，`playback-stats` 在站点服务器执行。

```bash
printf 'Authorization: Bearer %s\n' "$NEW_API_TOKEN" |
  curl -fsS -H @- --range 0-1 -D - -o /dev/null \
  "$NEW_API_BASE_URL/v1/videos/$TASK/content"
```

检查 `206`、`Content-Length: 2`、`Content-Range: bytes 0-1/文件长度`。等约 3 秒在服务器上运行 `sudo ./meta playback-stats`，按[下载编号核对来源](download-check.md#判断短读是否生效)。在没有其他播放且无缓冲的测试中，`probe_body_bytes` 增加 2，`probe_native` 或 `probe_stops` 增加 1，未出错且没有回退。实际网络还包括 TLS、元数据、原版 HEAD 和预读。详见[统计说明](#查看效果)及[双域测试](../tests/README.md#复测两个字节)。

### 运行规则

2.3.9 在普通下载已占满时，允许同一账号额外使用一个只取前缀的名额，全站最多四个。它只保留真实两个字节，不占整片额度。同账号、同 Key、同任务和渠道的重叠读取可复用，后到的请求仍需独立核对授权 HEAD 和视频版本。若轻量名额也用满，返回 503 和 `Retry-After: 1`，避免为两个字节发起整片下载。普通连续播放沿用原缓冲。

1. 同一把站内 Key 已经在播放这条视频时，重新核验权限后复用已有字节。冷探测只处理单个无条件 `bytes=0-1`。其他分段继续使用正常播放流程。显式 `Cache-Control: no-store` 的双字节请求单独读取，读到即关，不等后续播放。
2. 原版确认站内 Key、任务状态和下载权限。Resources 复查归属及隔离方式。只解析原版授权 HEAD 返回的规范 `video_….mp4` 文件名，不接受客户指定的上游 ID 或地址。2.3.9 起，固定出口和继承模式均可[自动核对任务渠道](playback-routing.md#自动核对任务渠道)。无法确认归属时交给原版，站长也可手动同步。不轮询其他渠道的 Key。
3. 用对应渠道凭据在固定的 `https://api.meta.ai` 上核实任务 ID、模型和完成状态。若官方 [视频对象](https://dev.meta.ai/docs/api-reference/videos/schemas)提供符合限制的 CDN 地址，优先请求该地址。仅接受允许的 HTTPS CDN 子域、公共地址、默认端口和带查询串的链接。CDN 请求不携带官方 Key、客户凭据或 Cookie，不追随跳转。经渠道代理的独立读取只访问官方 API。没有可用链接时走[官方内容接口](https://dev.meta.ai/docs/api-reference/videos/download-video-content)。对客链接始终指向本站。
4. 真实 `206` 必须匹配请求范围、长度和元数据。整片 `200` 只取真实前两个字节，HTTP/2 使用 32 KiB 单流接收窗口，等候续读约 2 秒。符合预算的播放器继续请求时可复用同一条流，前两个字节仍保留给播放器。HTTP/1.1、明确禁止复用或不适合保留的成片读够即关。实际收包受网络及服务器影响。进入正式播放且确认小窗口过慢时，可[切换一次高速流](playback-routing.md#播放为什么有时还需要等)，切换前核验已读字节。
5. 无法确认所属渠道、原版缺少规范文件名等情况可回到原版下载。继承模式下已知渠道的代理连接失败、授权失效或快照过期时，专用探测拒绝继续，不会转为直连。已明确拒绝授权、任务不匹配、短读、错位分段等应停止交付，不从旧缓冲取数据。原版任务过期或被删除后无法继续使用旧成片。这里不提交生成任务、不调整客户价格，也不把日志错误全局隐藏。

### 轮换与停用

- 更换官方 Key 时请用[接替渠道](channel-management.md#更换密钥和历史视频)，保留原编号及密钥供历史任务使用。网页记录优先，不要通过覆盖原文件换钥。仍用旧文件方式的站点应按**新编号**单独配置。
- 配置在原站重启后保留。配套 `./meta backup` 不含探测密钥，原版本身的业务数据库备份仍可能含原渠道凭据，两者均须安全保管。空目录恢复默认关闭专用探测，重新授权后再开启。卸载会保留独立密钥文件，永久停用后由站长核对站点编号单独移除。不要把这个密钥目录复制进源码、资源目录或公开备份。
- 要停用专用探测并撤销资源容器的密钥挂载，运行下面的命令。普通短时播放缓冲保留。此操作不撤销 Meta 官方 Key，也不删除服务器保管的密钥文件。

```bash
sudo ./meta upgrade --manual --probe-origin off
sudo ./meta check
sudo ./meta playback-stats
```

## 播放缓冲

**浏览器首次取片。** Chrome 视频元素会先请求 `bytes=0-`，有时随即读文件尾部，再从靠近开头的位置继续。为避免前一条整片排在后续数据前面，当上游返回已知长度的整片、资源大于 1 MiB 且适合缓冲时，首个带 `Sec-Fetch-Dest: video` 和 Chrome 标识的开放范围只返回前 128 KiB，附真实总长、分段起止位置和长度。浏览器负责续读。参阅 [RFC 9110 第 15.3.7 节](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.3.7)。API 客户端、明确指定结束位置的分段、普通下载、续传及原生 206 保持原行为。用 `browser_intros` 检查触发次数，关闭 `--adaptive` 即可恢复原行为。

下表描述普通播放路径。启用[双字节专用探测](#只取前两个字节)时，单独的首两字节请求优先按上节处理。

**客户调用方法不变。** 播放器照常发送带站内令牌的单段 `Range`。当上游只能返回整片时，第一个请求启动一次读取，先到的字节先交给播放器。后续定位到已读部分可以直接取，定位到后面时等同一条流读到目标位置。第一次跳到片尾仍可能需要完整读取。普通整片下载和 `HEAD` 不会启动缓冲。

| 什么时候 | 服务的处理方式 |
| --- | --- |
| 上游原生返回 `206` | 直接转发该响应。不会重复请求一次，也不会强制把整片下载回来 |
| 上游返回有长度、无压缩的 MP4 或二进制 `200` | 符合下列限制时在当前 Resources 进程中短暂保存。并发读取同一份数据，各自返回自己的范围 |
| 只读开头几个字节就停止 | 需求没有超出前 128 KiB 时，应用读到这里暂停。最后一位读取者离开后等 2 秒，没有续读就放弃。这是应用暂停点，系统和中间代理可能已收到整片 |
| 继续播放或跳到后面 | 仍在有效期的播放可继续。按需读取超过探测区后允许顺序读完。未读完且无人继续时同样有 2 秒宽限 |
| 输入包含条件头、客户端要求 `Cache-Control: no-store`、无法确认站点或资源超限 | 走原有授权分段路径。上游返回整片时仍可能需要跳过前缀并提前关闭连接 |
| 没有文件长度 | 沿用单请求临时处理，最多两条各 32 MiB 加 1 字节探测。再大或已满时可能保留 `200`。此额度独立于播放缓冲 |

### 只想先检查成片是否可用

**只检查长度、类型和下载权限时，请直接用 HEAD。** 在有多层代理的服务器上，短短两秒就可能让系统收到整片。以下命令只请求响应头，沿用本文开头的站内 Key 和已有任务。

```bash
printf 'Authorization: Bearer %s\n' "$NEW_API_TOKEN" |
  curl -fsSI -H @- "$NEW_API_BASE_URL/v1/videos/$TASK/content"
```

未开启专用探测时，如果必须查看开头字节并且确定不会继续播放，可只给该次 GET 加 `Cache-Control: no-store`，这样会跳过短时缓冲。此时原版仍可能记录提前关流，不能保证网络只接收所请求的几个字节。普通连续播放保持原请求即可。[两种方式的实测](history/38-双域播放缓冲与回源对照.md#单独的边界测试)

### 访问权限

- 只复用本站已经登记的两个域名。必须同时匹配账号、站内令牌编号、渠道编号、任务号和成片类型。同一个账号的两把 Key 有各自的播放缓冲。即使账号允许共享文件，也不能共用播放内存。其他厂商不参与。
- 每次先核验令牌、模型权限、任务归属和当前隔离设置。候选播放还会读取原版任务，确认任务已完成。普通路径首次由实际媒体 GET 验证，专用探测先通过认证 HEAD 核对，复用前再带当前凭据请求原版下载 HEAD，交付前复查归属。拒绝、删除、失效或无法确认可用性时不交付旧字节。变化后的长度、类型、ETag 或修改时间会触发丢弃和重新读取。
- 成片以任务号标识。同一个任务若被上游原地替换成同长度、同类型文件，且上游不提供可区分的版本标记，HEAD 无法识别这种替换。需要逐次读取源文件的站点请关闭缓冲。现有流一旦发出，无法收回已交付的字节。
- 对外仍带 `private, no-store`。不要开启按 URL 共用的代理缓存。内存里只短暂保存播放数据、标识和必要响应字段，不保存明文 Key 或带签名的播放链接，原片缓冲本身不写入 SQLite 或资源备份。启用[播放副本](playback-previews.md)会在独立缓存目录短暂存放转码输入和输出，并限时保留播放副本。重启清理，不延长官方视频寿命。

### 限制与关闭

单片不超过 32 MiB，所有播放合计预留上限 128 MiB，最多 64 个会话。最多同时建立 2 条可复用的读取，同一账号最多 1 条。超过预算退回普通下载，普通下载不受这两个并发数限制。预留字节只统计播放器数据区，不能当作整个容器的内存上限。

完整读取后空闲 30 秒释放，从建立起最多 120 秒停止接受复用，已在发送的字节由最后一个读取者结束后释放。上游缓冲读取最多等 90 秒。断流和长度不足会中断当前响应，不发布残缺成片。播放跨进程、重启、过期或再次打开时可能重新下载。

需要关闭时在代码目录执行以下命令。请用已验证过的同一份代码，变更会短暂停止资源请求，保留已有的渠道和后台设置。

```bash
sudo ./meta upgrade --manual --playback off
sudo ./meta playback-stats
```

看到 `{"enabled":false}` 即关闭。把 `off` 换成 `on` 可重新开启。仍支持单段读取与断点续传。使用自定义 `--home` 的站点每条命令都要带原路径。

## 查看效果

新版的 `timing_ms`、代理更新、快慢流切换和错误诊断详见[阶段耗时和统计](playback-routing.md#播放为什么有时还需要等)。

执行 `sudo ./meta playback-stats`，拖动视频几次后再执行一次，比较两次计数的差值。数据仅在资源进程内累计，重启即归零。无需给公网增加统计入口。

| 字段 | 看什么 |
| --- | --- |
| `media_gets`、`native_206` | 播放路径向原版媒体接口或专用出口发出的媒体 GET 尝试次数和上游原生部分响应数，包含直通下载。无法据此确定 Meta 内部重定向和重试次数 |
| `probe_enabled`、`probe_requests`、`probe_heads` | 开关状态、双字节探测识别次数、专用路径的认证 HEAD 次数。已在播放时可直接复用 |
| `probe_metadata`、`probe_cdn`、`probe_content`、`probe_native` | 官方元数据、CDN 和官方内容请求次数，以及成功使用原生 206 次数 |
| `probe_http2`、`probe_http1`、`probe_resumes`、`probe_stops` | 媒体协议、继续原流读取、主动结束探测的次数。主动结束和上游异常分开计数 |
| `probe_body_bytes`、`probe_transport_bytes`、`probe_unread_bytes` | 专用连接读取的视频正文（含后续播放）、资源传输层读取量（含 TLS 和元数据，不含原版 HEAD）、只取两字节后放弃的整片剩余正文估算。都不能直接视为公网节省量 |
| `task_lookup`、`lookup_requests`、`lookup_bound` | 任务核对开关、实际管理查询次数和补全次数 |
| `lookup_no_auth`、`lookup_errors`、`lookup_not_unique`、`lookup_mismatch`、`lookup_pending` | 文件缺失或格式无效、查询错误、结果数异常、归属冲突、上游尚未成功 |
| `probe_new`、`probe_reused`、`probe_brief`、`probe_capacity` | 新建、复用、忙时轻量读取、两类并发名额均用满。轻量读取计入新建 |
| `probe_cached_channel`、`probe_resolved_channel`、`probe_stock_fallbacks`、`probe_client_stops` | 渠道已知、当次补全、走普通路径、探测中观察到客户端离开。不能用业务计数代替容器错误日志 |
| `probe_fallbacks`、`probe_key_missing`、`probe_unknown_channel`、`probe_unknown_media` | 退回普通路径、授权文件缺失或权限不对、渠道未确定、HEAD 元信息不满足 |
| `probe_cdn_skipped`、`probe_denied`、`probe_errors` | CDN 不适用、授权或可用性拒绝、其他专用读取失败。检查原渠道和文件是否对应，不要公开打印官方响应 |
| `starts`、`joins`、`hits` | 开始缓冲、加入正在读取的流、复用已完成内容的次数。区间越界也可能利用同一长度信息返回 416 |
| `task_checks`、`head_checks` | 播放路径中的原版任务查询和认证 HEAD 次数，另有逐次身份校验。它们仍会产生请求和少量网络开销 |
| `origin_bytes`、`served_bytes`、`direct_bytes` | 播放缓冲和专用探测读入的正文、两者写给客户端的字节和其余直通路径读取的正文。最后一项在关闭响应时统计。均不含协议头 |
| `estimated_saved_bytes` | 旧算法对已成功分段需要读到的末尾位置累加值，减去实际缓冲读入量。提前退出或预读时可能为负，不含直通、网络层开销和旧链路预读，不能当作网卡读数、计费或退款依据 |
| `entries`、`loading`、`reserved_bytes`、`peak_bytes` | 当前会话、正在打开或读取的流、当前预留字节和历史峰值 |
| `probe_pauses`、`abandoned`、`expired` | 只探测时暂停、宽限期无人继续和到期回收次数 |
| `denied`、`invalidated`、`errors`、`timeouts` | 复用被拒、内容变化、缓冲读取或复核失败、超时。统计按播放会话，未通过入口鉴权的请求不计入 |
| `client_stops`、`direct_early_closes`、`bypass` | 缓冲写出时发现客户端离开、直通响应提前关闭、部分不合条件或繁忙时回退的次数 |

**关于 `context canceled`**　拖动时前一个客户端离开，其他位置仍能用同一条读取。没有修改原版日志开关，也没有过滤错误。专用探测成功时，原版只验证下载 HEAD，无需中断原版的整片传输。普通路径回退、网络中断或实际下载提前退出时，仍可能产生取消。有无播放故障要结合范围、响应体长度、解码结果、原版同时间段的请求编号判断。

[播放处理代码](../resources/playback_http.go) · [内存限额和回收](../resources/playback.go) · [原分段路径](../resources/video_range.go) · [复测方法](../tests/README.md#已有视频的断点续传和浏览器拖动) · [实测对照](history/38-双域播放缓冲与回源对照.md)
