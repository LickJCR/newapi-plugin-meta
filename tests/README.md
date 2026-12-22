# 复测说明

## 生产验收

同一轮验收共用一个短期站长会话。只做文档同步、健康检查或下载诊断时，管理员登录次数为零。

| 阶段 | 操作 | 管理员登录 |
|---|---|---|
| 升级前 | 集中读取插件版本、在途任务、渠道、分组、定价和历史基线。只保留核对所需的脱敏数据 | 复用有效会话。确需新建时只登录一次 |
| 备份及校验 | 按[升级说明](../docs/upgrade.md)备份，校验文件清单、摘要和可用性 | 无 |
| 升级 | 自动化验收时，将同一会话的 `access_token` 通过 `./meta upgrade --credentials-stdin` 的内存管道交给现有管理工具。临时会话由创建方持有，传入前确认仍有效 | 不另外启动登录脚本 |
| 升级后 | 运行 `./meta check`，按需查看 `./meta playback-diagnose`。在同一会话内集中比对升级前后的数据、渠道和授权 | 无新增登录 |
| 业务实测 | 用独立分组与限额站内 Key 调用模型。集中核对归属和账单，收回本轮临时权限，保留原有任务 | 无新增登录 |
| 收尾 | 创建会话的一方负责退出一次并检查结果。核对 Git 提交、文件摘要和容器状态 | 不重新登录验证退出或文档同步 |

- 单独使用交互式密码向导时，由向导负责登录和退出，无需再运行额外的后台登录脚本。复用本轮已授权的短期凭据，限同一站点和同一身份。不要把凭据写进命令行、日志、仓库或临时文件。保留原版二次验证和限流。
- 遇到会话失效或 HTTP 429 时，保留已完成的检查和失败阶段，继续无需认证的部分。收到限流响应后按提示等待。会话失效时仅在仍需授权的环节重新认证。不要循环登录或重复提交付费任务。
- 回报时区分部署结果、业务验收和退出状态。退出未确认时单列说明。2.3.13 起向导会单独确认自行创建的会话是否已注销。

### 业务实测前检查

1. 在隔离站先演练新建普通测试用户、分组、限额和回收。原版 rc.53 的 `PUT /api/user/` 能保存分组，但本次实测同时传入的 `quota` 没有生效。对本次新建、已确认归属且没有用量的测试账号，使用原版用户管理的额度操作单独分配测试额度。不要覆盖现有账号的余额。
2. 在本轮同一会话内读回用户 ID、分组、可用余额和已用额度。为测试分组单独配置渠道和限额令牌，核对两端目录及令牌归属。检查未通过时停止付费测试，先在隔离站定位原因。
3. 用任务的 `channel_id` 和消费日志的 `channel` 核对渠道，分别核对用户余额变化、用户用量、令牌余额变化、令牌用量、渠道用量和消费日志净额。收回临时令牌并停用专用渠道及测试账号，保留原任务。最后由创建者退出会话。

如果短读优化也是验收目标，在同一会话内按[站长渠道管理](../docs/channel-management.md)为测试渠道完成站点绑定及独立授权，检查 `playback-stats` 的渠道计数。只通过原版后台新建的临时渠道可以正常生成，但两字节请求可能走宿主回退。不要为消除回退而共用其他渠道的授权。

核对视频地址时只接受本站当前任务的 HTTPS 原路径或[合法的播放版本提示](../docs/playback-previews.md)。核对下载结果与费用时分别保留用量、分段、整片及两站哈希结果。任意一项失败都应保留其他脱敏结果，避免重建付费任务。

## 2.3.13 管理工具回归

使用 `python3 -B -m unittest discover -s tests`，限流只用隔离响应。另运行 `QA_SIMULATOR=isolated QA_SPLIT_IMAGE_PRICES=1 python3 -Bu tests/billing_review.py`，验证六种任务及预扣、实际用量、补退和两条待核记录。

运行 `python3 -B tests/verify_receipts.py` 复算[本轮脱敏账目](evidence/live-2313.csv)。`entry` 指发起生成的入口，`full_main`、`full_compat` 分别记录原片是否通过该站完整传输，未测项为 0。`range_both_entries` 表示两个入口均有两字节成功记录。离线复算不能证明文件哈希。双站播放链接另在隔离环境运行 `QA_SIMULATOR=isolated python3 -Bu tests/ready_links.py`。

- [x] [#1 显示 429 建议等待时间](https://github.com/LickJCR/newapi-plugin-meta/issues/1)　根据 `Retry-After` 显示等待时长。响应头缺失或无效时保留通用提示，不自动重复请求。
- [x] [#2 单独提示退出失败](https://github.com/LickJCR/newapi-plugin-meta/issues/2)　退出遇到限流或网络异常时提示会话未确认注销，保留原操作结果和清理流程。

## 2.3.12 退役渠道与慢下载

运行 `python3 -B tests/verify_2312.py` 复算[双域名下载记录](evidence/download-2312.csv)。程序检查配对、两字节、长度、跨 Key 拒绝、两段拼接和专用接收计数。原片不随仓库分发，客户端现场核对摘要，离线只能核验脱敏结果的一致性。[现场记录和限制](../docs/history/56-慢续传与退役渠道短读.md)列出停顿对照和传输口径。

- `cd resources` 后执行 `go test -race -count=1 ./...`。`TestReadWriteDiagnosis` 分别注入上游和写出停顿，验证同一原片的不同消费者能分开判断。`TestHistoryFirstProbe`、`TestPreseedPrefix` 覆盖授权时限、重新封存、交叉凭据和带版本的前缀。`python3 -B -m unittest discover -s tests` 从仓库根目录运行。
- `QA_SIMULATOR=isolated QA_BROWSER=1 python3 -Bu tests/channels_e2e.py` 在一次性 rc.53 站点检查独立授权、启用渠道禁止开通、再次封存和回退。生产站点不要运行模拟安装套件。
- 独立实测先运行 [`--probe-only`](../docs/download-check.md)，再以同样的输入运行 `--rounds 2`。先跑整片会影响首次两字节的判断。不得在日志、工单或仓库里粘贴私有输入。

## 2.3.11 视频下载

运行 `python3 -B tests/verify_download.py` 可离线复算[启用时](evidence/download-2311.csv)和[封存后](evidence/download-2311-archived.csv)的脱敏样本，检查每轮两个并发请求、两段长度、校验结果和跨 Key 拒绝。见[现场条件和限制](../docs/history/55-双线路并发与续传验收.md)。

见[独立测试分组和两份原片的输入格式](../docs/download-check.md)。运行 `python3 -B -m unittest discover -s tests` 以及在 resources 下执行 `go test -race ./...`。隔离完整站用 `QA_SIMULATOR=isolated python3 -Bu tests/full_e2e.py`，验收旧版升级另执行同环境下的 `tests/edge_upgrade.py`。

## 2.3.10 管理界面与凭据

在下方隔离环境中额外运行 `QA_SIMULATOR=isolated QA_BROWSER=1 python3 -Bu tests/channels_e2e.py` 和 `QA_SIMULATOR=isolated python3 -Bu tests/channel_authorization.py`。前者用 Chromium 和两套模拟凭据完成创建、错误拒绝、接替、两个站内 Key 隔离、双域下载和升级复核。后者仅在一次性 rc.53 模拟账号开启 2FA，校验逐渠道授权、重放拒绝、原生停用与删除。不能向上述脚本传入真实凭据。

## 2.3.9 原任务渠道和视频前缀

`resources/task_routes_test.go` 模拟两条授权渠道，覆盖新旧任务、账号和 Key 隔离、缺失与冲突、重复读、同时播放、拥塞和版本变化。可在 resources 下运行 `go test -race -count=10 -run 'TestBusyPrefixFollowers|TestTaskChannelBusyAndIsolation|TestTaskChannelSharesFactOnly'`。下方完整站测试使用原版临时授权验证 GET 任务查询，并在独立 Caddy 验证内部路由。管理令牌仅存在于测试环境。

用 `python3 -B tests/verify_range239.py` 离线复算[双入口实验](../docs/history/53-多渠道归属与两字节探测.md)的配对窗口。源数据为[脱敏计数](evidence/video-range-239.csv)，不需要任何令牌。旧版空字段代表无此计数。这个脚本只核对记录，不发起请求。

## 运行模式和完整版回归

使用可丢弃的本地 Docker 环境，准备 Python 3、Node、Playwright 与 Chromium。浏览器只解析本机隔离域名。验证全套管理、热加载、历史版本迁移时需要完整 Git 历史。不要指定生产地址或真实凭据。

```sh
node tests/host_modes.mjs
python3 -B tests/verify_receipts.py
python3 -B -m unittest discover -s tests
(cd resources && go test -race ./... && go vet ./...)
export QA_SIMULATOR=isolated QA_SPLIT_IMAGE_PRICES=1
for v in 47 custom 53; do python3 -Bu tests/mode_gateway.py "$v" || exit 1; done
QA_BROWSER=1 python3 -Bu tests/mode_full.py
python3 -Bu tests/mode_bridge.py
python3 -Bu tests/edge_upgrade.py
```

`custom` 在 rc.51 隔离环境中屏蔽识别信号，真实请求和计费仍由官方宿主处理。只测管理 API 时可省略 `QA_BROWSER=1`。发布时必须同步核对根目录文件与 Resources 的 `pluginDigest`，重新生成 SHA256SUMS。

[2.3.8 双域名记录](evidence/live-238.csv)是 12 笔成功调用的脱敏用量。`main` 表示主站，`compat` 表示兼容站。`bytes` 统计图片解码后或视频下载后的文件大小，文本不统计。`range_both_entries=1` 表示同一视频在两个入口均通过了前两个字节的分段读取。离线脚本按本站测试时单价重算，核对每笔费用和临时令牌的余额变化。未绑定及参数拒绝的请求另见[验证记录](../docs/history/52-单文件模式选择与回退.md)。

隔离测试只用合成输入。`samples` 是通过测试画面和合成声音生成的 4 秒 H.264/AAC 视频、PNG 和 WAV，不能用于证明生成质量。不要把真实 Key 放进此目录。

## 2.3.7 免重启与在线备份

在独立工作目录按下方入口迁移步骤运行两套完整版演练。先执行以下检查。

```bash
node tests/host_modes.mjs
python3 -B -m unittest discover -s tests
(cd resources && go test -count=1 -race ./... && go vet ./...)
```

`edge_upgrade.py` 比较两次重复升级前后 Caddy、Resources 的容器 ID、PID、启动时间和重启计数。检查每一份在线包和本轮日志，注入同步失败后再核对进程和路由。删除模拟文件并从在线包恢复，复测历史、文件、密钥隔离和旧版备份。真实站点只在独立临时目录复核归档，切勿覆盖线上数据库做演练。

`resources/snapshot_test.go` 在持续写入的 WAL 数据库上反复生成快照，并从独立文件验证内容与完整性。模拟空间不足、配对变化、入口探测的异常响应、超长和截断用例见 `test_installer.py`。运行 `python3 -B tests/verify_receipts.py` 可核算[两款图片的八笔脱敏记录](evidence/live-237.csv)。该脚本不向上游发请求，记录中的 `bytes` 指解码后的文件大小。

## 2.3.5 入口迁移回归

在完整 Git 检出中使用下方完整版演练的隔离环境。不要在生产数据目录运行。需要能从本地 Git 读取 `6e65854`，浅克隆先补齐该提交。以下测试不会连接 Meta 官方。

```bash
python3 -B tests/test_installer.py
python3 -B tests/verify_receipts.py
QA_SIMULATOR=isolated python3 -Bu tests/full_e2e.py
QA_SIMULATOR=isolated python3 -Bu tests/edge_upgrade.py
```

最后一项用固定的旧版发布树建站、生成合成任务、导出旧备份，再原子替换被挂载文件。旧容器可能读到之前的内容、报文件不可读，或在支持同步的共享文件系统上读到修改。测试记录实际响应并检查人工修改不会被升级覆盖。只在临时包内注入语法错误、错误 HTTP 路由和无效同步命令。验证首次回退、激活后的回退、正常迁移、两次连续升级、热加载、回退后实际路由和旧备份恢复。另用下方三阶段演练核对原生后台及兼容入口。见[记录](../docs/history/50-入口挂载升级与回退.md)。离线对账脚本用[四笔真实调用的脱敏记录](evidence/live-235.csv)重新计算扣费，不会提交新任务。

## 2.3.4 实际用量与错误复核

在仓库根目录运行 `python3 -B tests/verify_receipts.py`。离线读取[逐笔计费](evidence/live-234.csv)和[错误记录](evidence/errors-live-234.csv)，核算文本 token、有效图片、视频输入输出秒数和差额。视频预扣和退款单列，其他请求未采样预扣，留空。第一笔短答没有达到正文要求，实际费用仍计入。两个入口使用 main、compat 代号。[完整范围](../docs/history/49-双域名计费提示与新渠道实测.md)

同一命令也会单独校验[真实视频补测](evidence/video-http-refund-234.csv)。四行均已创建任务。每笔失败后的串行和并发次数按实际 GET 请求数计，排除任务结束前的轮询。同步拒绝没有任务号，另见[复现过程](../docs/history/49-双域名计费提示与新渠道实测.md#补测纯-http-素材和异步退款)。离线核算不会重新发起生成。

## 双线路回归

对照表只记录时间、计数、线路代号和匿名入口。查看[最终版本](evidence/live-two-routes.csv)、[第一次参数实验](evidence/live-two-routes-trial.csv)和[结果解释](../docs/history/43-播放诊断与双线路实测.md)。在仓库根目录运行以下命令，无需联网。

```bash
python3 -B tests/seek_regression.py
python3 -B tests/seek_regression.py tests/evidence/live-two-routes-trial.csv
python3 -B -m unittest discover -s tests
```

默认文件还会对照[36 条首次拖动分段记录](evidence/live-two-routes-stages.csv)，逐条核对各段之和与目标帧总时间，允许 1 毫秒取整差。浏览器工具在能确认目标请求时返回 `firstStages`。普通模式检查记录完整性、分段、回源和错误计数，并列出退化提醒。`--strict` 会在中位数退化或超出目标时返回 2，适合固定环境的性能门槛。它不掩盖公网线路差异。缺行、重复、计数回退、错误或重新拉取正文都会导致数据校验失败。用 `first` 看首次拖动，用 `miss` 看后九次中目标尚未缓冲的定位，`hit` 表示已缓冲。每个数字组依次给出中位数、最近秩 P95、样本量。`scrub` 的第一列仅为最终松手到目标帧。`warm` 为单独的预缓冲组。

### 自己采集一次

1. 需要两条自己能确认出口的线路、可信的两个 HTTPS 域名、一条可下载的自有历史任务、同一把临时站内令牌。客户端使用 Python 3.10+、Node、Chrome 和 Playwright。录制阶段会下载真实视频，不新建生成任务。按下方说明在当前终端临时设置 `NEW_API_TOKEN` 和 `TASK`，不要在命令行写出令牌。
2. 在安装完整版的 Linux 服务器上先执行 `sudo python3 -B tests/seek_sample.py meter`，非默认路径追加 `--home 安装目录`。它只读累计计数，需要可读 Docker 和 `/proc`。旧站也必须已有播放副本和 Caddy 分段统计。可把新版 `tests/seek_sample.py` 与 `tests/seek_regression.py` 临时放在旧项目的 `tests/` 目录里随旧版管理工具读取。若不能部署脚本，可以按下方的单次播放方式手工对账。
3. 在 Mac 本地创建只允许本人执行的脚本 `./read-counters`，通过已有的受信 SSH 别名读这些数字。站长需已允许该命令，使用原有 SSH 主机密钥校验，标准输出只能有 JSON。示例如下。

```sh
#!/bin/sh
exec ssh -T my-gateway 'cd /opt/newapi-plugin-meta && sudo -n python3 -B tests/seek_sample.py meter'
```

4. 先选线路 A，在代理控制面确认两个域名实际出口相同。可给该终端配置 `META_SEEK_ADDRESS` 固定这次 Chrome 和 PING 的目标 IPv4，保留域名和 TLS 证书校验。切换到 B 时重新核实。该选项不能代替代理软件的节点确认。
5. 每次升级重启后都先让同一任务的播放副本生成完毕。等待服务空闲，排除其他用户流量、容器重启和统计日志轮换。选好线路后一次只运行下面对应的一条录制命令，保持数据文件名一致。每组新建 Chrome，两个域名交替。严禁在多人共享站点同时做压力测试和对账。

```bash
chmod 700 ./read-counters
node scripts/playback-ping.cjs gateway.example.com meta.example.com
python3 -B tests/seek_sample.py record before A gateway.example.com meta.example.com ./read-counters local.csv
python3 -B tests/seek_sample.py record before B gateway.example.com meta.example.com ./read-counters local.csv
# 升级并等副本重新就绪后，再分别核对 A、B 出口并记录
python3 -B tests/seek_sample.py record after A gateway.example.com meta.example.com ./read-counters local.csv
python3 -B tests/seek_sample.py record after B gateway.example.com meta.example.com ./read-counters local.csv
python3 -B tests/seek_regression.py local.csv
unset NEW_API_TOKEN TASK META_SEEK_ADDRESS
```

录制程序用于默认保留 307 的就绪副本。每次成功才将该组记录附加到表内。一个对照文件有 20 轮旧版、24 轮新版。另查测试时间段三个容器的运行日志，分别数 `context canceled`、5xx、panic 和 fatal，未采集不能写成 0。`browser_canceled` 是 Chrome 主动放弃请求，`origin_body` 是原片正文增量，均不等于服务器报错数。实际取样还需记录代理节点核验结果、是否走了 CDN、视频时长与编码档位。服务端脚本和 SSH 在独立进程中运行，不接收视频 Key。

另测并发播放时，执行 `META_SEEK_PAIR=1 node tests/video_seek.cjs gateway.example.com meta.example.com "$TASK"`。每个域名用同一浏览器上下文开两页，一页显示首次目标画面就关闭，另一页必须能完成十次拖动。与单页性能测量分开进行。

## 播放副本连续拖动

只核对已发布的数字时，在项目根目录运行 `python3 -B tests/verify_seek.py` 即可。它使用[脱敏的 48 轮实测数据](evidence/live-seek-comparison.csv)，不需要密钥或网络。[完整取样方法与局限](../docs/history/42-连续拖动与分段流量实测.md)

准备好本机 Chrome、Node、Playwright 与一条自有的已完成视频。按下方说明在临时环境设置 `NEW_API_TOKEN` 与 `TASK`。同一个节点下比较两个入口。请先确认副本就绪并记录站点的 `sudo ./meta playback-stats`。下面的命令仅读取已有任务。每次测试应使用授权的站点和临时令牌，结束后停用测试令牌。

```bash
python3 -B tests/video_cold.py gateway.example.com meta.example.com "$TASK" --rounds 4 --expect preview
META_SEEK_OFFSET=1 python3 -B tests/video_cold.py gateway.example.com meta.example.com "$TASK" --rounds 1 --expect preview
META_SEEK_SCRUB=1 node tests/video_seek.cjs gateway.example.com meta.example.com "$TASK"
node tests/video_seek.cjs gateway.example.com meta.example.com "$TASK" --buffered
```

- 第一组每次新开浏览器，加载元数据后立刻跳到 80%，再依次定位 20%、70%、30%、90%、10%、60%、40%、80%、20%。按时间位置到达且目标画面解码后才计成功。首次、后九次、后九次中落在已缓冲和未缓冲区间的子集分开。按 `bufferedBefore` 取样，处在浏览器覆盖区间内也可能补读。
- 第二组改用非整秒位置，检查跨关键帧解码。第三组以 120 ms 间隔连续定位，只有最后一次等待画面，直接运行 Node，独立报告，不能与十张目标帧混算。最后一组单独等待 97% 预载。
- `receivedBytes` 对媒体请求累加 Chrome DevTools Protocol 的 `Network.dataReceived.dataLength`。包含浏览器观测到的未完成响应正文，排除 TLS、响应头、播放器测试页。读数截至关页。`browserCanceled` 取标为取消的加载事件。播放器放弃请求很常见，统计服务错误时应另查三个容器的 `context canceled`、5xx 和异常重启。
- 对照同一窗口内播放池的 `origin_bytes`、副本的 `served_bytes`、Caddy 的 `edge_current_file` 和浏览器计数。确认无其他播放流量、无进程重建和统计文件轮换。用单独的同一代理节点连接计数补充观测时，采样可能遗漏连接关闭前的字节。
- 自动化脚本不保存 Authorization、视频链接或浏览器配置文件。若要提交结果，保留匿名入口、版本、时间和字节即可。
- 同一部署的对照实验可给第一条命令加 `META_SEEK_CONTROL=1`，再取消这个变量重测。测试进程仅将非零起点的开放式、无条件 Range 请求的客户端标识改为 `Preview-Control`，用相同的首段、文件和授权比较不同分段策略。核对前一组 `jump_ranges` 和 `rapid_ranges` 增量均为零，后一组确实有跳转分段。两个入口交替调整先后顺序。这是定位影响因素的补充测试，不能替代升级前后的完整对比。

## 三种播放模式复测

运行环境和凭据按下方「独立冷启动与渠道代理」准备。安装站点上的操作见[播放副本管理](../docs/playback-previews.md)。选择一条账号本人有权访问、未过期、H.264/AAC、大小在 128 KiB 到 32 MiB 之间的已完成素材。先在测试用户设置对应模式，切勿在有其他用户的站点全站清缓存。

1. 关闭副本，确认管理页读回生效。第一条命令依次等原片内存过期，要求每次实际取得原片。
2. 设为按需，用第一条命令只跑一轮中的一个入口，或用下方 `--single` 命令。首次应为原片，等管理页新生成一份后运行第二条命令。独立验证另一个入口的首次生成时，需另用未准备过的任务，或在独立测试站清理后等原片内存过期。
3. 设为提前，选原先没有副本和内存的任务。用同一把站内 Key 查询单条已完成视频，记录从查询到副本就绪的耗时和流量。就绪后再运行第二条命令。另记录提前查询后立即播放以及取不到原片时的行为。
4. 对同一条素材运行完整拖动、已缓冲定位和[原片校验](#已有视频的断点续传和浏览器拖动)。保存结果，撤销用户覆盖并停用测试 Key。播放副本不应改变普通下载。

```bash
python3 -B tests/video_cold.py gateway.example.com meta.example.com "$TASK" --rounds 2 --expect original --first-only
python3 -B tests/video_cold.py gateway.example.com meta.example.com "$TASK" --rounds 15 --expect preview --first-only
META_SEEK_FIRST_ONLY=1 node tests/video_seek.cjs gateway.example.com --single "$TASK"
node tests/video_seek.cjs gateway.example.com meta.example.com "$TASK" --buffered
```

`--expect preview` 要求同源 307 和实际副本读取，省略两次之间的原片过期等待。每次仍启动独立浏览器。两域名交替先后顺序，失败退出，不把原片当副本统计。`--first-only` 只测第一次拖到 80%。`openToTargetMs` 对每个样本先将元数据和首次定位相加再汇总。不要把预加载完再定位的成绩算入冷启动。

需要同节点对照时，可仅在运行测试的终端为 `META_SEEK_ADDRESS` 指定已经核实由两域共用的 IPv4 地址。仅对测试 Chrome 关闭显式代理、QUIC 并固定该目标，保留 SNI 和证书验证。适用于本机已有透明代理的环境。在代理控制面逐次确认实际出口节点，指定相同目标地址本身不能证明同节点。用完执行 `unset META_SEEK_ADDRESS`。不要覆盖客户端全局 DNS 或给不受信任的主机发站内 Key。

离线回归包含缓存容量、按用户清理、活动读取、撤权、版本失效、原始下载、502 恢复、429 和拒绝不重试。编码用例默认跳过。可在安装了 ffmpeg 和 ffprobe 的测试机运行以下命令，另用生产镜像验证构建时选择的编解码器与限制。样本需要是本机绝对路径。

```bash
(cd resources && PREVIEW_SLOW=1 PREVIEW_FIXTURE="$LOCAL_MP4" go test -run TestPreview -count=1 -v)
```

[双域名实测口径及数据](../docs/history/41-播放副本与同节点验收.md)

## 独立冷启动与渠道代理

在已授权的安静站点选择一条本人可读取的已完成视频。先按[下载说明](../docs/video-range.md)设置任务编号与站内令牌。只用两个受信任的 HTTPS 域名。以下测试需要 requests、Node.js、Playwright 和安装在本机的 Google Chrome。按下文准备 `NODE_PATH`。复测会产生真实的下载流量，不创建视频任务。

```bash
python3 -B tests/video_cold.py gateway.example.com meta.example.com "$TASK" --rounds 4
unset NEW_API_TOKEN
```

每轮每个域名各用一个全新的 Chrome 进程，交替访问。开始前等 35 秒，避开默认的 30 秒空闲复用。另用 `sudo ./meta playback-stats` 确认开始前的 `entries`、`loading` 均为 0。独立测一个域名可运行 `node tests/video_seek.cjs gateway.example.com --single "$TASK"`。保留失败轮次并排查原因，不能把超时当作 0 ms。

输出区分元数据耗时、拖到 80% 直到目标帧实际呈现的时间、另外 9 次定位。最近秩 P95 使用排序后的第 ceil(0.95 × 样本数) 项，小样本时常等于最大值。`timeline` 记录浏览器请求顺序、到响应头的毫秒数与真实分段，包含 Chrome 的首段限制。结合[服务端阶段统计](../docs/playback-routing.md)检查首次慢在何处。拖动时间不能用服务端取到字节的时间代替。不要在同一次播放中把第二个入口当作冷样本。

如要确认目标在定位前已经缓冲，用同一条授权视频单独执行 `node tests/video_seek.cjs gateway.example.com meta.example.com "$TASK" --buffered`。脚本等待 97% 位置可读，每次定位前检查目标处于浏览器的 `TimeRanges`，任何一处未就绪都判失败。这组成绩排除预载时间，不能合并进首次拖动统计。

测代理时，使用隔离的 IPv4 主机和已授权的真实历史任务。仅允许测试进程连接本机原版和已有的公网代理。依照[授权步骤](../docs/playback-routing.md)选择 `inherit`，确认原版渠道设置未变。先取两个字节，再读 80% 位置。在同一会话里读完整文件，与原版下载逐字节对照。核对 `proxy_requests`、`probe_fallbacks`、`proxy_errors` 和 `boost_replayed_bytes` 的差值。在隔离进程暂时撤销授权、仅允许回环，分别检查已知渠道返回 503，禁止在共享环境修改防火墙或破坏正常的代理。恢复后等一轮刷新。完成后停用测试令牌、撤销管理授权并清理临时服务。

离线的 `resources/routes_test.go` 模拟多渠道、权限撤回、代理密码变更、远端 DNS、代理拒绝、前缀变化、慢连接切换及关闭。浏览器首段、续读和普通 API 请求的差别见 `resources/playback_test.go`，两个域名的实测记录见[验收报告](../docs/history/40-首次拖动与渠道代理继承.md)。

## 已有视频的断点续传和浏览器拖动

下列两个脚本仅在明确指定的两个 HTTPS 站点读取已有任务。它们会下载真实文件并产生网络流量，不会提交生成。按[客户端说明](../docs/video-range.md)在 Bash 设置临时的 `NEW_API_TOKEN` 和 `TASK`，只使用可信域名和本人的可下载任务。Python 需要 requests。浏览器检查需要下节的 Node.js 和 Playwright，以及安装了 H.264 解码器的 Google Chrome。

```bash
python3 -B tests/video_range.py gateway.example.com meta.example.com "$TASK"
node tests/video_seek.cjs gateway.example.com meta.example.com "$TASK"
unset NEW_API_TOKEN
```

第一个脚本中断正常下载，随后从原偏移恢复，按 SHA-256 与整片及另一域名比对，另查 HEAD、首段、中段、尾段、越界、未认证与失效的 If-Range。第二个脚本使用临时浏览器上下文和本地测试页，媒体直接通过 HTTPS 加载。每域定位十次，按 80%、20%、70%、30%、90%、10%、60%、40%、80%、20% 跳转，记录元数据就绪和每次实际解码等待时间。只给指定成片请求加站内 Key。浏览器可能复用已缓冲的内容，不要求每次拖动都有新请求。

离线可执行 `(cd resources && go test -race ./...)` 和 `python3 -B -m unittest discover -s tests -p 'test_*.py'`。下文两套端到端回归都会将模拟源从原生 206 切换为整片 200，验证双域名分段、越界和跨 Key 拦截。

### 复测两个字节

`video_probe.py` 只读，不会下生成任务。使用自己的两个站点、合法站内 Key 和一条仍可下载的旧任务。先用 [get 命令](../docs/video-range.md#用现有任务继续下载) 下载一份同任务的基准 MP4，等 30 秒并检查 `sudo ./meta playback-stats` 的 entries 与 loading 均为 0。站长先确认 `probe_enabled` 为 true。以下例子需要 Python 3 与 requests，环境变量只在本机临时使用。

```bash
read -rsp "站内 Key " NEW_API_TOKEN
export NEW_API_TOKEN
read -rp "任务号 " TASK
python3 -B tests/video_probe.py api.example.com meta.example.com "$TASK" ./reference.mp4 --rounds 20
unset NEW_API_TOKEN
```

程序交替访问两域，验证 HTTP 206、范围、长度、私有策略和真实前两字节，间隔 2.5 秒。加 `--no-store` 可另测立即停止。前后读取聚合统计，排除并发背景访问。在测试窗口同时累计原版与 Resources 各自通往 Meta 的接口接收字节，区分应用正文和 TLS 读取量。避免将 CDN、代理和网关重复计数。检查 `probe_stops`、`probe_native`、`probe_fallbacks`、`probe_errors` 及原版认证 HEAD 对应的请求号。不能只看原版容器的流量。

离线执行 `(cd resources && go test -race -count=3 ./...)`。新用例用受控 TLS 回环服务复现 CDN 206、忽略 Range、错位范围、鉴权失效、HTTP/1.1、HTTP/2、模糊渠道与密钥权限、跨 Key 隔离、八路探测和接续播放。不需要官方 Key 或关闭证书校验。

### 怎样比较播放前后的流量

1. 选择一条还可下载的自有视频，大小在 1 至 32 MiB 之间。先用 [get](../docs/video-range.md#用现有任务继续下载) 将完整文件保存到受保护的临时目录。基准文件只下载一次，不计入测试窗口。指定两个真正受你控制的域名，使用同一把有读取权限的短期站内 Key，不要把 Key 放进命令行或仓库。
2. 在站点执行 `sudo ./meta playback-stats`，确认 `entries` 和 `loading` 归零。测试机按前文方式设置 `NEW_API_TOKEN` 与 `TASK`，将下面的文件路径换成基准 MP4 路径后运行第一组。
3. 在站点再次查看统计，保留差值。等该视频空闲超过 30 秒，确认上一组的缓冲已释放再运行第二组。两组之间不要切换 Key 或任务。浏览器也应单独从冷状态测试。

```bash
python3 -B tests/video_playback.py gateway.example.com meta.example.com "$TASK" /path/to/reference.mp4
# 等上一组会话过期再执行
python3 -B tests/video_playback.py gateway.example.com meta.example.com "$TASK" /path/to/reference.mp4 --concurrent
unset NEW_API_TOKEN
```

顺序组先取前两个字节，再从两个域名交替请求 10 段各 64 KiB。并发组同时读 5 段。脚本检查状态、范围、no-store 和逐字节内容，输出各段耗时。对于忽略范围的完整 200 源且在同一次有效播放内，期望 `starts` 增加 1。常规 `media_gets` 增加 1，慢速独立流允许切换一次，此时增加 2 并记录重读字节。后续每段都应有 `head_checks`。若探测后延迟超过 2 秒，第一次流可能已释放。真正支持 206 时以响应正确为准，允许多次 GET。

要比较链路实际收发量，选用只承载该上游的接口、空闲窗口或独立测试站。在每组前后读取同一接口 IPv6 接收计数。另按相同时间窗口将原版下载 GET 的请求编号与 `context canceled` 错误编号匹配。不要把整个站点的取消都算到视频上。无专用接口时请仅报告应用统计。`estimated_saved_bytes` 是按旧算法推算的正文差值，不代表网卡实测。[一次双域验收](../docs/history/38-双域播放缓冲与回源对照.md)

### 在 Linux Docker 主机复核 IPv6 接收量

仅适用于两个容器各有独立网络命名空间、对 Meta 使用 IPv6 的站点。下面是只读命令，用 `sudo docker ps` 查到的原版容器名和 Resources 容器名替换两个示例名。只使用自己负责的主机。运行前先确认两个容器没有共享同一个网络命名空间，否则会重复计数。

```bash
sudo sh -s -- example-newapi example-newapi-meta-resources <<'MEASURE'
set -eu
stock="$1"
resources="$2"
for name in "$stock" "$resources"; do
    pid=$(docker inspect -f '{{.State.Pid}}' "$name")
    test "$pid" -gt 0
    printf '%s pid=%s ' "$name" "$pid"
    awk '$1=="Ip6InOctets" && FILENAME !~ /\/lo$/ {sum+=$2; seen++}
         END {if (!seen) exit 1; printf "rx=%.0f B\n", sum}' /proc/"$pid"/net/dev_snmp6/*
done
MEASURE
```

在会话为空时抄下两个 rx。执行上面的客户端探测，等待 3 秒，确认会话再次为空后重复运行。两次的 PID 要一一对应，计数要递增或不变。将各自的差值相加，再除以独立探测的总次数。这个读数包括同一时间窗内所有非回环接口的 IPv6 接收开销。若还有其他业务、使用 IPv4 或流量从别处进入，不能用它单独算出 Meta 流量。出现异常时再按请求编号检查原版下载 HEAD 和 GET 的日志。不要公开令牌、签名地址或原始日志。[样本和完整口径](../docs/history/39-视频双字节探测与用量验证.md)

## 跟着首页从基础版升级到完整版

[三阶段回归](customer_path.py)会操作一台新建的原版 rc.53。使用独立测试机，先准备下节的 Docker、Python、OpenSSL 和 Git，再准备 Node.js 和 Playwright Chromium。测试不会读取客户现有的渠道或密钥。只使用回环地址、临时凭据和生成的合成素材。容器镜像和浏览器首次下载需要网络和磁盘空间。

已能用 Node.js 加载 Playwright 并装好 Chromium 时，只执行最后一行。也可以在临时目录装依赖，以下命令从仓库根目录逐行执行。

```bash
QA_DEPS="$(mktemp -d)"
npm install --prefix "$QA_DEPS" --no-save playwright@1.64.1
"$QA_DEPS/node_modules/.bin/playwright" install chromium
export NODE_PATH="$QA_DEPS/node_modules"
QA_SIMULATOR=isolated python3 -Bu tests/customer_path.py
```

[浏览器步骤](customer_ui.cjs)覆盖登录、上传、创建渠道、取模型、视频两项表达式、免费测试定价、创建两把 Key 和切换用户隔离。追加的文字、图片、工具定价和对照渠道使用原版后台 API。程序通过原站 HTTPS 入口请求并下载，运行仓库自带的 Caddy 配置生成器和安装向导。通过测试库只读查询核对两次切换前后的渠道、密钥、价格、任务、账单和余额。结果只显示检查项，不打印数据摘要或密钥。还会验证 Nginx 桥接转发、备份、删除一份测试文件及恢复。结束时自动清理临时站。详见[逐级验收记录](../docs/history/36-从基础版逐级升级验收.md)。

## 完整版一键安装回归

在仓库根目录执行。需要 Docker Compose、Python 3、带 `-addext` 的 OpenSSL、Git 和可使用的本机 Docker。使用完整 Git 历史可验证 2.3.0 插件升级。浅克隆会明确跳过历史版本注入，仍验证当前版本重装。Linux 建议以有权读取容器挂载文件的管理员执行，使用独立测试机。

```bash
python3 -B tests/test_installer.py
QA_SIMULATOR=isolated python3 -Bu tests/full_e2e.py
```

[全流程](full_e2e.py)动态创建一套空白原版 rc.53、独立数据库和 Redis、隔离 TLS 模拟上游。使用程序生成的临时密码及合成数据，禁止填写真实凭据。站点对外只在回环端口发布，原版没有出网通道。镜像下载和构建需要联网。检查重复安装、双 Key 隔离、4 秒模拟用量、备份校验、跨版激活、配对丢失、卸载和空目录恢复。结束时仅移除测试项目及其私有卷和站点镜像标签。遇到中断，请先核对 Docker 项目的随机名称与标签，切勿全局清理。[验收记录](../docs/history/35-完整版安装与恢复演练.md)

## 1. 离线插件检查

准备未修改的 [New API 源码](https://github.com/QuantumNous/new-api)，版本选 v1.0.0-rc.38 至 rc.53 之间的任一已发布标签，及其要求的 Go 环境、Python 3。将 `NEW_API_SOURCE` 指向该检出目录。执行 `sh scripts/check.sh`。第一次构建可能拉取 Go 依赖。测试工具在临时目录构建，结束后清除，脚本前后确认原版工作树无修改。

- [verify.go](verify.go) 是本项目的测试入口，引用原版运行时，仓库不包含宿主源码。
- `fixture.json` 覆盖 125 个视频和任务钩子用例。`catalog_cases.py` 生成 167 个目录、目标校验、错误、凭据隔离、搜索与图片用例，生成物为 `catalog-fixture.json`。
- [usage_cases.py](usage_cases.py) 另生成 39 个用量优先级、独立回退、非法输入、状态及响应白名单用例。本版[离线和隔离摘要](evidence/usage-210.txt)按宿主分段。
- [离线结果](evidence/offline.txt) 记录 2.0.2。2.0.3 的双版本结果见[兼容性验证](../docs/history/22-原版rc47兼容修复.md)。

同一个安装文件在 16 个版本检查字段、路由注册和撤销。共用 125 项基础、39 项用量、112 项 HTTP(S) 与错误用例。rc.38 至 rc.41 保守启用视频。rc.42 至 rc.49 另测 126 项图片任务。rc.50 至 rc.53 另测 167 项转发与目录用例和 36 项图片转发用例，并分别模拟缺少任一个或两个辅助函数，每种重新检查转发和图片。运行 `node tests/host_modes.mjs` 用同一份 JS 字节检查 14 组全局工具环境，含禁止读取两个属性的环境。

### 复测两个图片模型和 HTTP 素材

在项目根目录运行。需要 Docker Compose、Python 3 和 OpenSSL。每个命令独立创建临时项目，在内部网络运行官方镜像、数据库、Redis 和模拟 Meta，不使用生产配置或密钥。脚本为每一组创建新的带限额令牌并核对六个账务计数，结束时清理该组。不要在不可用的 Docker 环境反复启动。

```sh
QA_SIMULATOR=isolated python3 -Bu tests/image_gateway.py 47
QA_SIMULATOR=isolated python3 -Bu tests/image_gateway.py 51
QA_SIMULATOR=isolated python3 -Bu tests/image_gateway.py 53
QA_SIMULATOR=isolated python3 -Bu tests/image_gateway.py 51 --simulate-missing
QA_SIMULATOR=isolated python3 -Bu tests/image_gateway.py 53 --simulate-missing
```

`--simulate-missing` 只在临时上传的识别函数内提供缺少两个辅助函数的工具集合，仍用官方二进制。2.3.7 的 rc.51、rc.53 模拟组应继续注册转发模式。前三组都读取根目录的原始文件，并验证后台回读摘要。另可在以上命令的版本号后追加 `--upgrade-from /path/to/old/plugin.js` 测试升级。仅接受已记录摘要的历史 2.3.2 文件，rc.51 用当时的任务版，rc.47 和 rc.53 用当时的通用版。可加环境变量 `QA_SPLIT_IMAGE_PRICES=1` 测试升级前分开设置普通及任务表达式。日常安装与测试不需要旧文件。[测试明细](evidence/host-modes-233.txt) · [限制](../docs/history/46-单文件自动识别.md)

2.3.4 加入模拟上游 402 的检查。转发模式分别请求 Chat、Messages、Responses、图片生成和编辑的普通与流式 HTTP 错误。核对无内部链接、无净扣额，再核对成功 Chat 和 Messages 的流式扣费。旧任务模式只验证增强视频的 402。可从本地 Git 取出旧文件后复测升级。

```sh
old_dir="$(mktemp -d)"
git show 7f0245676172e4b16ecc1ea03c1a78c8776d7165:plugin.js > "$old_dir/plugin.js"
QA_SIMULATOR=isolated python3 -Bu tests/image_gateway.py 53 --upgrade-from "$old_dir/plugin.js"
QA_SIMULATOR=isolated python3 -Bu tests/full_e2e.py
(cd resources && go test -count=1 ./...)
```

完整版脚本在隔离环境对两个 Caddy 主机名提交相同的模拟请求。检查主站返回顶层错误，兼容站返回嵌套错误，再核对一笔成功视频以外没有额外消费。Go 测试覆盖标准提交的错误分类、单次转发、站内额度和其他渠道不改写。见[本版记录](evidence/errors-234.txt)。

上述图片网关脚本额外测试两种视频错误。模拟 HTTP 402 拒绝提交时不返回任务号，净扣零。另一个用例先取得任务号，保持轮询中的状态直到读到 1,360,000 额度预扣，再模拟终态失败，检查全额退回并重复读取两次。每步比较用户余额和累计、令牌余额和累计、渠道用量及消费减退款日志。真实站点的 [12 笔拒绝记录](evidence/site-233-billing-errors.csv)只覆盖未建单的情况。运行 `python3 -B tests/verify_receipts.py` 可离线核对这份记录的范围和净额。

## 2. 原版 Docker 端到端

rc.47 在干净测试副本运行 `sh tests/run-isolated.sh rc47`。使用独立镜像摘要和受限网络，复现旧宿主的固定目录、原生测试按钮限制以及实际检查接口。视频回归还验证了需信任申报的上传请求在该版本被拦截。rc.53 使用不带参数的常规流程。两次运行之间清理独立测试栈，不能复用旧数据库。

需要 Linux、Docker Compose、OpenSSL、Python 3 和 requests。用全新临时副本，准备空闲的 `172.29.83.0/24` 及在此环境可用的镜像。不要在已有生产编排目录运行。Compose 私有网络隔绝公网，模拟器在其内部使用官方域名别名和一次性自签证书。宿主测试客户端直连该测试网段。没有发布端口，不使用正式域名解析或正式数据库。

在临时副本根目录执行 `sh tests/run-isolated.sh`。`qa.py` 先确认网关只加入内部网络，没有对外端口，再初始化模拟站点、临时管理员、令牌和价格。`catalog_e2e.py` 从后台建立模拟渠道，验证目录、测试、个人令牌限制和逐模型余额。`voice_boundary.py` 在隔离库刻意添加并定价两个不支持型号，断言无调用和无扣费，恢复十个型号。`integration.py` 验证视频、文件、失败退款、续写及下载。见[筛选后的结果](evidence/isolated.txt)。

两个主场景均在 `integration.py` 后运行 [usage_e2e.py](usage_e2e.py)。模拟器短暂保持任务处理中，在 0.8、1、1.2 倍下各提交八笔。复查预扣后将倍率调回 1，再释放任务，验证结算快照。按任务 ID 核对 `/api/log/token` 的逐项消费、补扣和退款，核对任务、用户、令牌和渠道总数。每版净额度 5760000。[各场景输入和预期](../docs/history/25-官方用量与倍率结算.md)。此脚本会改变模拟站的分组，限本节的临时测试环境使用。

测试会在临时副本根目录创建环境文件、一次性凭据、证书和测试数据。成功或中途退出后先确认 `docker compose ls` 所示项目及目录为本次的 `newapi-meta-qa`，再在该副本执行 `docker compose -p newapi-meta-qa down -v`。只删除该模拟项目的临时副本。它与线上安装无关。

`https_cases.py` 增加 58 个钩子用例。`https_e2e.py` 在普通和 rc47 模式验证 10 笔外链任务。包括旧申报不影响预扣、单次合计预扣、签名保真、混合输入、额度不足、两种创建和查询、迟到及非法用量、重查次数、退款和补扣、鉴权下载、跨用户拒绝及重复查询。隔离中用上游输出 5 秒而申请 4 秒构造补扣，缺项与非法用量各产生一条核账记录。

## 3. 升级演练

另取一份空白副本，用 `git show v2.0.5:plugin.js > previous.js` 准备旧版本兼容样本。若另有原 1.4.0 交付物，可放置 `legacy-seed.js`，用于从旧版本建立历史停用渠道。两者都校验摘要。当前仓库不携带旧执行分支。前一个测试项目清理完毕后执行 `sh tests/run-isolated.sh upgrade`。

`upgrade.py` 在隔离宿主准备旧版渠道，测试来回激活。`endpoints.py` 测新建预览与已保存目录。`legacy.py` 在旧版生成合成任务，切换正式版后验证同用户下载、跨用户拒绝与续写。此前在 rc.53 验证了 2.0.5 与 2.1.0 间的来回激活，详见[历史记录](evidence/usage-210.txt)。主场景、兼容、升级、计费使用独立空白副本，各自释放容器、网络和卷。离线和主场景无需旧插件。

## 4. 按官方价验证模拟账本

按第 2 节准备另一份隔离副本，包含 `examples/prices-usd.json`。执行 `sh tests/run-isolated.sh pricing`。在测试站通过原生价格接口分别保存十个型号和工具价，检查实际生效值，模拟触发缓存、长上下文、搜索事件、图像数量、Responses 图片工具和单图分割。本版输出见 [usage-210.txt](evidence/usage-210.txt) 的 rc.53 价格段。视频由第 2 节实测。回归检查空图片 422、零扣费及 Image 2 的完成事件，搜索覆盖多条查询、打开网页和流式终态去重。测试结束后同样清理该临时项目。

## 按脱敏实测样本复算

在根目录执行 `python3 -B tests/verify_receipts.py`。从 [live-210.csv](evidence/live-210.csv) 和 [live-205.csv](evidence/live-205.csv) 逐笔复算实际验收请求，倍率 1，标准价，每美元 500000 额度，每笔单独取整。脚本只读公开样本，不接触密钥、线上服务器或日志系统。文件中的 `search_actions` 是全部已完成搜索工具动作数，`search_queries` 为实际查询数。`stream=1` 表示客户端以 SSE 调用，Image 2 使用完成事件兼容方式。视频是异步任务。外链两笔的实扣已减退款。实际验收过程和边界见[第 27 章](../docs/history/27-HTTPS外链视频与结算验收.md)和[第 26 章](../docs/history/26-九模型实测与搜索计费修复.md)。

## 离线配置页

在根目录运行 `node tests/pricing-page.cjs`。测试使用 Node 内置模块执行页面脚本，核对内嵌单价和 `examples/prices-usd.json`、型号选择、文本试算、视频倍率按钮、带小数的输入时长与异常输入。该测试无需浏览器，也不检查页面渲染。

## Docker IPv6 工具

在仓库根目录运行以下离线检查。测试使用标准库和伪造地址，不发请求、不需要 root，也不会启动 Docker。

```sh
python3 -B -m unittest discover -s tests -p 'test_ipv6*.py'
shellcheck deploy/*.sh
```

[部署说明](../docs/ipv6.md)和[集成验证记录](../docs/history/20-IPv6工具与正式站验收.md)列出真实 Linux 环境的复现步骤。容器重建、卸载和失败注入只在临时实例中执行。

## 代理策略和链路

`python3 -B -m unittest discover -s tests -p 'test_*.py'` 运行 16 个本机 IPv6 工具用例和 16 个代理策略用例和 3 个客户端用例。另运行 `shellcheck deploy/*.sh deploy/proxy/*.sh`。测试本身不会连接服务器。真实 Linux 检查、原五个出口和断线测试见[第 21 章](../docs/history/21-专用代理与实际出口验收.md)。任意来源和单一来源互转、重复执行和防火墙失败恢复在本地模拟，线上多来源与身份校验见[第 24 章](../docs/history/24-代理来源策略与验证.md)。

## 可选的 Caddy 入口测试

在仓库根目录使用 Node.js 22 和 Caddy 2 运行。验证版本为 Caddy 2.11.9。如果 Caddy 不在 PATH 中，可通过 `CADDY_BIN` 传入可执行文件的绝对路径。无需 npm 依赖、管理员权限、Docker 或线上令牌。

```sh
node tests/caddy-compatibility.mjs
```

脚本读取[站点模板](../deploy/compatibility/caddy/Caddyfile.example)、实际 `plugin.js`、三份示例 JSON 和合成样片。使用临时目录和回环端口，关闭该测试进程的管理接口与自动 HTTPS。无需更改正在运行的 Caddy。测试检查直接前缀下载有一次同源 307，Caddy 下的文生、编辑和续写没有跳转。还会检查创建字段、请求正文、查询字符串、鉴权转发、非视频路径和提交次数。正常结束或断言失败都会关闭测试进程并清理临时目录。

后端用合成状态代替数据库、鉴权服务和 Meta。这个测试不覆盖 TLS、实际 SDK、生产路由和真实扣费。参见[结果与限制](../docs/history/28-标准视频路径兼容验证.md)。

现行模板还会检查受限路径、非 JSON 视频创建、伪造来源头处理、授权下载和宿主生成的绝对 `data.url`。配置生成器可运行 `python3 -B tests/test_render_caddy.py` 离线测试。脚本只渲染站点文本，不连接服务器。

[公网验收](../docs/history/29-Caddy九模型实测.md)另使用 Mac 官方示例完成。`python3 -B tests/verify_receipts.py` 会一并复算[专用域名的九条明细](evidence/live-caddy-210.csv)，不会向上游提交请求。

## 资源容器和按用户隔离

仅限一次性隔离栈。请先阅读[第 32 章](../docs/history/32-独立SQLite与逐用户隔离.md)和[安装与迁移](../docs/resources.md)。这里的账号、主机、站点和令牌全部为测试夹具。

1. 在 `resources` 执行 `go mod verify`、`go test -race ./...` 和 `go vet ./...`。Go 用例覆盖单把和批量绑定、旧令牌补绑、并发去重、密钥配对、只读路由、丢失数据库、跨 Key 读取和引用、历史日志缺失与冲突、重跑同步、成员权限、无关模型透传及导入回滚。
2. 在根目录执行 `docker build -t local/newapi-meta-resources:2.3.7 resources` 和 `docker compose -f deploy/resources/compose.yaml config -q`。用 `caddy adapt --config deploy/resources/Caddyfile.example --adapter caddyfile --validate` 校验入口。宿主网络模式另校验 `host-bridge.Caddyfile` 与覆盖文件。独立的测试 Docker 私网只连接资源服务、New API、测试入口，禁止解析生产上游。另让原版 rc.53 通过测试专用网络连接 PostgreSQL 和项目的 TLS 模拟上游。不要让资源服务获得 PostgreSQL 凭据。
3. 建立两位测试用户，第一位创建两把可调用视频的令牌，第二位创建一把。为原版配置已定价的模拟 Meta 视频渠道、两个测试域名。可保留旧请求处理实例。第二位用户的令牌先经主站查看一次完成绑定。先用第一位用户两把令牌分别在原版提交一条合成的四秒文生视频，待成功后通过站长同步历史。
4. 旧版测试表用[2.2 版本](https://github.com/LickJCR/newapi-plugin-meta/blob/v2.2.0/resources/schema.sql)的临时私有表结构。导入演练数据为第一位用户的文件 `file-123456789012345678901234`、两位成员都可复用文件的项目 `demo`、一条对该文件的分享。按[迁移手册](../docs/resource-migration.md)导出并导入。站内资源模式初始为账号级。
5. 在隔离测试 Caddy 将主站 `gateway.example.com` 和兼容站 `meta.example.com` 绑定到同一回环 HTTP 端口，仅走本机测试。给 [resource_isolation.py](resource_isolation.py) 注入 `QA_SIMULATOR=isolated`、`QA_CADDY_PORT`、两把同账号令牌 `QA_OWNER` 和 `QA_ROTATED`、另一账号的 `QA_OTHER`、数字 ID `QA_UID` 和 `QA_OTHER_UID`、临时站长会话 `QA_DASHBOARD`。令牌含站内 Key 前缀，站长会话不含 Bearer。执行 `python3 -B tests/resource_isolation.py`。脚本会进行模拟编辑及续写、切换策略并清理本轮上传文件，不接触 SQL。
6. [resource_admin.cjs](resource_admin.cjs) 使用独立 Chromium 测试同域管理页。准备 Playwright，令 TLS 测试站在回环端口接收 `qa.test`，将 `https://qa.test` 加入临时原版的可信来源。仅在测试进程提供 `QA_SIMULATOR=isolated`、`QA_TLS_PORT`、`QA_UID`、`QA_LOGIN` 和 `QA_PASSWORD`。执行 `node tests/resource_admin.cjs`，检查登录、查询、切换、刷新、保存、恢复与同步。勿与上一步并发操作同一账号。
7. [resources_smoke.py](resources_smoke.py) 用于另行授权的 HTTPS 站点验收，会向两个指定域名发送同一站内令牌并临时上传及删除自有素材。2.3.0 的[生产验收](../docs/history/33-独立资源服务生产升级与实测.md)另用专门的多令牌 HTTPS 流程，包含两次真实收费生成。此处的隔离用例不会自行触发该流程。


### 2.3.1 新旧令牌与模型限流对照

[resource_bindings.py](resource_bindings.py) 仅走回环端口。使用独立的 rc.53、Redis、Caddy、资源容器和断开外网的 TLS 模拟上游。脚本会发起合成任务。禁止使用真实凭据或生产环境。

1. 沿用上述隔离站点及两个已完成的自有视频。用户一的旧 Key 需在原版有消费记录。用它首次读文件前不要经过 Caddy 查看密钥。用 `verify` 检查 `history_bindings` 增长，重复读取后数量不变。用户二准备三把全新令牌，仅在内部原版入口取出其中一把作为无历史旧 Key。其余两把只记录令牌 ID。
2. 注入 `QA_SIMULATOR=isolated`、`QA_CADDY_PORT`、用户一的完整令牌 `QA_OWNER` 和其任一令牌编号 `QA_FOREIGN_ID`。用户二提供临时控制台 Bearer 值 `QA_VIEWER`、含前缀的无历史旧令牌 `QA_UNUSED` 和三把令牌编号 `QA_UNUSED_ID`、`QA_FRESH_ID`、`QA_BATCH_ID`。使用临时进程环境，勿打印或提交令牌。
3. 仅在一次性测试实例为该用户分组设置每分钟总数和成功次数均为 1，开启模型请求限流与错误日志，确认没有分组覆盖，等待旧窗口结束。执行 `python3 tests/resource_bindings.py`。预期无历史旧令牌两次收到 428，查看后立即成功。批量返回排除其他账号的令牌。60 次文件列表、三次历史、三次详情和一次重定向后，首个模拟生成成功，第二次 429，仍可读资源。逐项核对原版日志，确保未产生身份 400，请求未触达真实上游。
4. 还原测试站设置。重建仅资源容器，保留同一数据卷，再运行 `verify` 并读取原文件。检查错误日志增量、用户计数和密钥状态。跨 Key 下载、删除、引用、别名、任务和项目回归使用 [resource_isolation.py](resource_isolation.py)。该程序包含主动构造的错误游标等负例，区分资源服务自身的客户端错误与原版身份日志。

## 版本链接与连续拖动的对照

只在测试账号已经拥有且正常可读的完成任务上操作。一条测试视频对应一个就绪副本。使用测试专用站内令牌，经环境传入，测试结束后停用。不要给脚本传 Meta 官方 Key。运行前用同一把令牌查询任务。确认 `data.url` 的域名、任务号和路径都指向本站同一任务。浏览器以外的普通读取仍然返回原片。

- `META_SEEK_NORMAL=1` 在加载本地无脚本测试页面后停用 Playwright 路由。该页面的 CSP 只允许同源媒体，独立浏览器页面通过 CDP 添加站内鉴权。使用可信的本站，严禁使用有外部跳转的地址。旧测试保留受控的拦截模式，拦截会导致 Chrome 强制刷新，不能用它判断短时复用是否命中。
- 如果就绪链接含版本，设置 `META_SEEK_VERSION` 为该任务本次返回的 64 位小写十六进制 mvplay 值。脚本仅拼接固定的本站地址，不接收任意 URL。普通路径对照前取消该变量。打开完成任务和获取版本的时间不计入媒体请求。
- 给每条线路指定测试进程使用的 `META_SEEK_ADDRESS`，仍以正确域名验证 TLS。用本机代理连接记录单独核实实际出口。禁止在切换节点或有其他流量干扰时混合比较。

```sh
export META_SEEK_NORMAL=1
META_SEEK_FIRST_ONLY=1 node tests/video_seek.cjs gateway.example.com --single "$TASK"
META_SEEK_SCRUB=1 node tests/video_seek.cjs gateway.example.com --single "$TASK"
node tests/video_seek.cjs gateway.example.com --single "$TASK"
unset META_SEEK_VERSION META_SEEK_NORMAL META_SEEK_ADDRESS NEW_API_TOKEN TASK
```

第一组读完元数据跳到 80%。第二组每 120 ms 拖动一次，9 次后最终停在 20%。第三组等待每次显示再继续，共十次。首组须确认目标未缓冲。第二组记录松手时的 buffered 状态，分别统计全体与仍未缓冲的子集。两组检查媒体数据响应均为 206、`forcedRefreshes` 为 0。分段时间以浏览器目标请求发送、接收响应头、完成定位和帧回调为界。快速拖动可能取消多个请求，保留最终目标附近的请求时间与最近一次取消的间隔。不要记录带令牌、任务号和完整链接的原始网络日志。

升级前后每条线路的两个入口交替，每个组合各 6 轮首次、6 轮快速、1 轮十次定位。每轮独立读取站点计数器差值，服务端 TX、入口写出、浏览器收到和原片回源分别统计。出现计数器重置、出口变化或另有业务流量时重新测量。检查相同时间窗内 New API、Caddy 和 Resources 三个容器的日志。运行 `python3 -B tests/verify_delivery.py` 可在不联网的情况下复核已保存的对照数据。

### 复核 12 月 21 日双线路记录

运行 `python3 -B tests/verify_delivery.py`。程序不访问服务器，校验 [104 轮前后对照](evidence/delivery-routes.csv)、[52 轮中间版本](evidence/delivery-interim.csv)、[两组各 40 个逐次定位](evidence/delivery-ten.csv)、[HTTP/2 往返](evidence/delivery-pings.csv) 和 [容器日志计数](evidence/delivery-logs.csv)。中间版本单独保留，不混入收益计算。打开[验收说明](../docs/history/44-快速拖动与核验复用验收.md)核对场景、失败的尝试和未达到的流量目标。

`ranges` 是到达播放服务的范围请求数，`served_ranges` 是进入分段写出流程的次数，可能包含随后中止的请求。`fast_starts` 表示采用首批优先写出，`paced` 仅统计人工定时等待。`protected_reads` 和 `protected_stops` 分别为首次相邻预取保护数和在发头之前撤回的次数。`browser_canceled` 是浏览器侧取消事件数。服务端告警请看日志计数表。证据只保存统计量和入口代号。
