# 视频下载与断点续传验收

适用于 2.3.11 完整版。客户仍按原方式对 `/v1/videos/{任务编号}/content` 发起 GET，包括单段 Range。只上传 JS 的站点继续使用宿主下载能力。下文的追踪、分段校验与封存渠道复用依赖已有 Resources 和受管 Caddy。开启播放优化时生效，关闭后 `playback-stats` 保留旧的关闭状态。升级不创建数据库表，不增加常驻容器。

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

## 封存渠道如何处理两字节探测

首次请求仍按站内原任务授权读取。只有已封存的原渠道、可验证的视频和显式 `bytes=0-1` 才能进入短时复用。内存键包含用户、令牌、任务和原渠道。每次命中前重新核对已登录身份、任务归属、模型权限、任务状态、原片 HEAD 和版本。原片长度、类型和版本信息必须一致。需要强 ETag，或服务端可信的原始视频标识与有效 Last-Modified。条件不足时继续走原路径。客户端 no-store、条件请求和其他区间不会使用该短时记录。

每项仅保留两个原片字节和版本摘要，最多 128 项，20 秒后不可再命中。过期项按读写惰性清理。原有连续播放窗口独立计量。没有新开常驻下载，没有启用停用的 Key，没有尝试其他渠道凭据。首次遇到上游忽略 Range、旧通道无版本标识或客户端中途断开，仍可能产生原始断管警告。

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

每组先做两把令牌交叉拒绝与串行基准，再做五轮双并发整片读取和两字节读取，分开连接读取前 128 KiB 与剩余部分，按顺序计算组合摘要。两份样本轮换做续传。每条测试线路预期 58 次下载接口请求，含 4 次预期拒绝。错误结束会返回非零状态，保留首错。检查 `declared`、`received`、`first`、`last` 和 `result`。未完整收齐时停止验收，避免把残片误判成等长内容变化。保留线索再重新执行，禁止把重试成功计为首轮成功。完成后停用测试令牌与专用渠道，清理私有输入。

相关依据可查 [HTTP/1.1 不完整响应规则](https://www.rfc-editor.org/rfc/rfc9112.html#section-8) 和 [Caddy log_append](https://caddyserver.com/docs/caddyfile/directives/log_append)。
