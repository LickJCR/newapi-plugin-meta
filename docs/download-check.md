# 视频下载与断点续传验收

适用于 2.3.13 完整版。客户仍按原方式对 `/v1/videos/{任务编号}/content` 发起 GET，包括单段 Range。只上传 JS 的站点继续使用宿主下载能力。下文的追踪、分段校验与封存渠道复用依赖已有 Resources 和受管 Caddy。开启播放优化时生效，关闭后 `playback-stats` 保留旧的关闭状态。升级不创建数据库表，不增加常驻容器。

[2.3.13 已授权渠道的双域名实测](history/58-短读授权与双域名下载验收.md) · [2.3.11 双线路实测与复算](history/55-双线路并发与续传验收.md)

[2.3.12 慢请求与退役渠道现场核对](history/56-慢续传与退役渠道短读.md)

## 判断短读是否生效

先[按原渠道编号授权](channel-management.md#从原版渠道页面接入已有渠道)，再用[两字节命令](usage.md#验证两字节短读)测试。在服务器上执行 `sudo ./meta playback-stats | python3 -m json.tool`。按客户端响应头 `X-Meta-Download-Id` 的值搜索 `downloads.recent` 里的 `id`，不要拿站内任务号搜索。两个域名各发一次，要分别看两个编号。

| 看到的结果 | 含义和下一步 |
|---|---|
| 在用渠道 `source_path=official`、`origin_bytes=2`、`status=206`、`written=2` | 独立读取成功。确认入口 `edge_status=206`、`edge_bytes=2` 和客户端实收 2 字节。即使 `source_status=200` 也能成功 |
| `source_path=host` 或 `forward` | 本次经过宿主。检查是否只发了无条件的 `GET` 和 `Range: bytes=0-1`，以及该视频的原渠道是否授权。`HEAD`、`bytes=0-`、整片下载不能代替此测试 |
| `source_path=history` 或 `result=verified_prefix` | 退役渠道历史读取或已核验前缀复用。查看[退役渠道规则](#封存渠道如何处理两字节探测) |
| `probe_reused` 增加，或 `opened_by` 指向另一笔下载 | 可能共用正在读取的原片。等播放结束后用无其他访问的成片再试。不要将同一 `origin_id` 的累计值相加 |
| `probe_enabled=false` 或 `enabled=false` | [在服务器开启探测及播放缓冲](channel-management.md#首次开启独立探测)，保留已有可用出口 |
| `probe_unknown_channel` 增加 | 核对原任务的真实渠道编号，点「同步渠道与历史」。新任务经常遇到时查[自动核对与只读令牌](channel-management.md#管理令牌与授权) |
| `probe_key_missing` 增加 | 对照**原编号**检查「待授权」或「已封存」。只同步历史、只点「核对模型」或只给当前优先渠道授权都不够 |
| `probe_no_origin` 或 `proxy_errors` 增加 | 检查[代理继承及授权](playback-routing.md#如何让-resources-读取渠道代理)。`inherit` 下空代理会交回原版，代理故障不会改走直连 |
| `probe_stock_fallbacks` 增加 | 回到普通读取。若 Key、归属和出口都正常，再看 `probe_head_unsupported`、`probe_unknown_media` 和 `probe_metadata_unavailable` |
| 没有下载编号或找不到记录 | 核对该域名是否经本站完整版入口、是否查询了同一个站点。等几秒再查。重启或超过最近 128 条后，旧记录可能已不可见 |

`probe_body_bytes` 和 `probe_transport_bytes` 是全站累计量，分别看请求前后的差值。在没有其他访问的窗口，一次独立短读应增加 2 字节视频正文，网络接收还包含元数据、协议开销和已经发出的数据。流量费用请以服务商账单为准。

## 站长先查哪里

1. 在已有安装目录运行 `sudo ./meta playback-diagnose`，查看上游短读、分段异常、客户端取消以及封存渠道前缀命中数。若当初指定了 `--home`，附加相同路径。
2. 找出本次下载响应头的 `X-Meta-Download-Id`，运行 `sudo ./meta playback-stats`。在 `downloads.recent` 核对同一随机编号的状态、预期长度、Resources 实写字节、入口状态与写出字节。握手在 HTTP 请求之前失败时没有响应编号，用测试客户端的阶段时间排查。
3. `edge_result=matched` 仅表示入口和 Resources 的状态与写出字节一致。客户端仍需独立校验实收字节和 SHA-256。入口不同会标为 `edge_mismatch`。没有关联记录就保留未知。使用私有 Unix 桥时另有 `bridge_status` 和 `bridge_bytes`，它们不代表公网计费流量。
4. 确认故障发生在 DNS、TCP、TLS、响应头或正文哪一段。TLS 使用目标域名做 SNI 和证书验证。Mac 上即使指定服务器 IP，也可能继续经虚拟网卡和代理，先核对连接级节点。

| 结果 | 建议 |
| --- | --- |
| `invalid_range` | 检查原生 206 的区间、总长及正文长度。错误区间不会直接拼到原片上 |
| `upstream_timeout`、`upstream_short`、`upstream_error` | 核对原站、渠道、上游状态和可读字节数 |
| `short_body`、`response_interrupted` | 保留第一次中断的记录，核对下一跳有没有收到完整响应 |
| `downstream_cancel`、`downstream_write` | 检查下游连接。外部代理关闭时，Resources 可能没有收到客户端断开通知 |
| `probe_range_satisfied` | 对上游整片响应仅需要两个字节，Resources 已写满请求区间。还要核对入口 |
| `edge_result=probe_sent` | 入口也确认 206 和两个字节。若同一次内部转发提前结束，可与对外传输故障分开分析 |
| `verified_prefix` | 已验证原片版本后复用两个字节 |
| `rejected` | 先检查归属、密钥、过期和权限。请勿改用另一把上游密钥尝试历史任务 |

Resources 保留最近 128 条匿名记录和进程内累计值，重启后归零。Caddy 在原有容器临时目录按文件轮换，单文件 1 MiB、每路保留一份轮换副本。仅从当期文件汇总。两域名沿用各自的 `preview_*.jsonl`，按字段区分普通下载和播放器副本。受管 Unix 桥另有 `meta_download_bridge.jsonl`。新增回执不保存请求头、完整路径、任务号、授权信息、用户或 IP。原生 Caddy 的错误日志继续保留，分享前需另行脱敏。不要全局屏蔽断管，不为避免警告而读完整片。

## 续传慢在哪里

站长在 `playback-diagnose` 看最近最多八条慢下载或入口异常。进一步查看 `playback-stats` 的 `downloads.recent`，先匹配本次 `id`，再看 `origin_id` 与 `opened_by`。续传和并发读可能复用同一原片，`opened_by` 指向最初打开原片的下载。入口与内部回执可能稍后才到，等读取完成后重查。

| 要回答的问题 | 核对字段及判断 |
|---|---|
| 服务器在等数据吗 | 本次 `wait_data_ms` 和 `buffer_at_start`、`buffer_at_end`。共享原片从打开到首字节、读完分别看 `origin_first_byte_ms` 和 `origin_complete_ms`。未读完时没有完成值 |
| 上游连续读慢，还是主动停下来 | `origin_read_ms`、`origin_max_gap_ms` 是读取耗时与最长一次读取。按需暂停单列 `origin_pause_ms`。它们及 `origin_bytes` 是同一读取在回执时的累计快照。多个消费者不能相加。`bridge_ms` 是可取得的内部 GET 时间，包含中间转发 |
| 服务写出有阻塞吗 | `client_write_ms`、`max_write_ms` 包含服务端写入与刷新。`edge_ms` 表示受管入口完成对外写出的时间，仍可能有代理缓冲。结合客户端的 TLS、等头和收正文时间。存在时间重叠，不能把各段直接相加 |
| 能确定哪一跳吗 | 服务耗时至少 1 秒时，本次等数据或写出达到 500 ms 分别标为 `origin_wait`、`downstream_wait`，都达到标为 `mixed`，证据不足标为 `unknown`。直读也参考打开者的首字节与读取时间。入口比服务多出至少 1 秒会提示排查入口侧。两字节正常提前结束为 `short_read`。入口写满与客户端收齐需要分别验证 |

`diagnosis` 是 Resources 自身的分类。站长命令还会结合入口回执判断。如果服务低于一秒，`diagnosis=normal` 与命令显示「入口到客户耗时偏高」可以同时成立。对于已存在的原片读取，即便新请求只取两字节，`origin_bytes` 也可能显示此前读取的整片长度。请按 `origin_id` 去重，比较窗口内增量。

`source_path` 中 `host`、`forward` 涉及宿主转发，等待时间可能包含 New API、网络和 Meta。仅凭本机耗时无法单独给 Meta 或某个代理节点定责。拿同一视频同一区间，从服务器回环与固定节点交叉验证。服务端均快、个别线路的正文慢时，先查该线路和终端接收。客户端时间与站内时间均正常时停止排查。

## 封存渠道如何处理两字节探测

先确认分组仍对这把站内 Key 开放视频模型。停用组内唯一渠道后，如果 `/v1/models` 已没有这个模型，历史下载也会返回 403。换钥时先在同一组启用接替渠道，保留原渠道及历史对应关系。接替渠道只恢复模型可见性，不能取代原任务下载所需的上游权限。

站长可按[独立退役授权步骤](channel-management.md#退役后只读历史视频)，只让原渠道的旧成片走官方短读。若无授权且没有合格前缀，首次探测仍按宿主原路径读取。已授权时，先由宿主核实原片 HEAD，再读取官方元数据和正文开头，收到两字节后关流，不向 CDN 或其他渠道转交凭据。实际网络流量包含握手、头部、元数据和已在途数据。`probe_body_bytes` 与 `probe_transport_bytes` 分别记录应用读取和专用连接接收，均不能代表运营商账单。普通下载已经成功送出的开头也可供短时复用，无需专门再下载或预热。

只有已封存的原渠道、可验证的视频和显式 `bytes=0-1` 才能进入短时复用。内存键包含用户、令牌、任务和原渠道。每次命中前重新核对已登录身份、任务归属、模型权限、任务状态、原片 HEAD 和版本。原片长度、类型和版本信息必须一致。优先使用强 ETag，或服务端可信的原始视频标识与有效 Last-Modified。原版 rc.53 的正式响应可能同时缺少两项。此时只允许原始下载接口标明的 MP4，须有可识别的官方视频编号、与已完成任务一致的创建和完成时间，以及相同的长度和媒体类型。缺一项、弱 ETag 或有冲突头部均不能通过该补充路径。它只标识这份已完成的短时探测对象，不提供整片内容哈希保证。条件不足时继续走原路径。客户端 no-store、条件请求和其他区间不会使用该短时记录。

每项仅保留两个原片字节和版本摘要，最多 128 项，20 秒后不可再命中。过期项按读写惰性清理。原有连续播放窗口独立计量。没有新开常驻下载，停用状态不变，不尝试其他渠道凭据。首次遇到上游忽略 Range、旧通道无版本标识或客户端中途断开，仍可能产生原始断管警告。

## 独立测试分组

仅使用一组专用普通账号和两把不同的站内测试 Key。账号设为密钥级，各自已有一份成功生成的视频。不要将真实令牌放入源代码、终端参数、截图或仓库。测试程序只读取已有视频，不会创建任务或调整渠道。

从已独立验收的两份完整原片获得长度、整片 SHA-256 和前两个字节的 SHA-256。把以下结构从受保护的密码管理器或权限为 0600 的临时文件送到标准输入，替换占位值。两个域名必须是自己管理的 HTTPS 站点，同一份站内 Key 会发给两个域名。

```json
{
  "hosts": ["gateway.example.com", "meta.example.com"],
  "samples": [
    {"id":"task_exampleA","key":"<站内测试令牌 A>","bytes":2000000,"sha256":"<64位十六进制>","first2":"<64位十六进制>"},
    {"id":"task_exampleB","key":"<站内测试令牌 B>","bytes":3000000,"sha256":"<64位十六进制>","first2":"<64位十六进制>"}
  ]
}
```

```bash
umask 077
python3 -B scripts/check_download.py --rounds 5 < "$QA_INPUT" > "$RUN_DIR/client.jsonl"
# 仅在站点服务器且 443 为本站 Caddy 时使用
python3 -B scripts/check_download.py --loopback --rounds 5 < "$QA_INPUT" > "$RUN_DIR/origin.jsonl"
```

脚本要求原片大于 128 KiB 且不超过 64 MiB。使用双域名同源部署时，另可用 `--dial-via main` 或 `--dial-via compat` 选择连接目标，HTTP Host 和 TLS 仍由每次测试的目标域名决定。这个选项只控制拨号地址。做线路对比还需由代理侧核对每个测试连接确实经过指定节点。本轮实测另用了本机代理控制器按测试端口校验，未将任何个人代理配置写进此项目。

### 避免把自动换线当成固定线路

1. 为每条测试线路选一个固定节点。用同一节点访问两个域名，分别保留各自的 TLS 域名和 HTTP Host。证书校验必须保持开启。
2. 用测试进程的本地端口核对真实连接经过哪个节点，确认系统代理没有再次转发节点本身的连接。握手能成功也可能经过两次转发。
3. 遇到切换、套用其他代理或无法确认节点时，保留该次异常，单独记录。当前脚本的 `exercise` 支持传入 `verify` 回调，在发送站内密钥前检查连接。命令行默认不会控制用户代理。
4. 本机端口转发会把代理建连时间计入 TLS 等待，不能把这段时间全部算给服务器端 TLS。应同时看正文传输和服务端写出情况。

### 看懂每轮结果

每组先做两把令牌交叉拒绝与串行基准，再做五轮双并发整片读取和两字节读取，分开连接读取前 128 KiB 与剩余部分，按顺序计算组合摘要。两份样本轮换做续传。每条测试线路预期 58 次下载接口请求，含 4 次预期拒绝。错误结束会返回非零状态，保留首错。检查 `declared`、`received`、`first`、`last` 和 `result`。未完整收齐时停止验收，避免把残片误判成等长内容变化。保留线索再重新执行，禁止把重试成功计为首轮成功。完成后停用测试令牌与专用渠道，清理私有输入。

只验收退役短读可在同一私有输入上运行 `python3 -B scripts/check_download.py --probe-only < private.json`。先停止这两份样本的播放至少 21 秒，主域名使用样本 A，兼容域名使用 B。每个域名连续两次 `0-1`，再用另一把站内令牌确认 404，合计六次。工具不先取整片。把响应编号与服务器回执对齐，确认第一次是否走 `history`，第二次是再次短读还是命中 `verified_prefix`。当原片响应指定 `Cache-Control: no-store`，重复请求也必须重新读取。正式站这轮就是这种情况。仅返回 206 无法证明命中。不要在生产中用客户的视频或令牌执行。

相关依据可查 [HTTP/1.1 不完整响应规则](https://www.rfc-editor.org/rfc/rfc9112.html#section-8) 和 [Caddy log_append](https://caddyserver.com/docs/caddyfile/directives/log_append)。
