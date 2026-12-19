# 29　独立兼容域名与 Mac 九模型实测

2026-12-20 UTC+8 · 原版 v1.0.0-rc.53 · Meta 2.1.0 · Docker Caddy 2.11.9

[部署步骤](../caddy-docker.md) · [九笔脱敏明细](../../tests/evidence/live-caddy-210.csv) · [离线复算](../../tests/verify_receipts.py) · [此前的隔离验证](28-标准视频路径兼容验证.md)

## 为什么需要另一个站点

原版接管通用 `POST /v1/videos`，首包只有基础字段。部分官方客户端会固定根路径或在任务创建时读取 `type`、`seconds`。原站保留原来的处理方式，另一个站点让同样的 URL 到达插件的 `native.showVideo`。这次继续用已有镜像、插件和渠道。`plugin.js` 的 SHA-256 与已激活版本一致，值为 `abfa87ad57f045c09aeea5d8831ef0cd9c2710022fcf86cc4d4ccdd91471912c`。

1. 最初公共 DNS 返回 NXDOMAIN。站长添加仅 DNS 的 A 记录后，两个公共解析器一致。记录原有渠道、密钥、授权、价格、旧插件、历史任务和已有令牌的摘要。公开仓库不保留任何实际地址、认证信息或原始记录。
2. 对[专用站点模板](../../deploy/compatibility/caddy/Caddyfile.example)进行本地验证。将公开范围从早期的全部 `/v1/*` 缩小到所需路径，限制 JSON 创建，保留下载路径，覆盖不可信的来源地址请求头。复用原站的 96MB 限制、响应头和流式转发策略。
3. 在运行中的 Docker 容器校验候选配置，保留原文件备份，原站块逐字节不变。生产采用 host 网络、单个文件挂载、`admin off`，经确认主进程和启动方式后使用 `SIGUSR1` 热加载。Caddy 自动取得公开受信证书。原站 35 次连续状态采样均成功，五个原容器 ID 一致。采样范围有限，未模拟所有客户长连接。
4. Mac 经公网 HTTPS 访问。两域名用同一枚临时站内令牌均列出同样的 9 个模型。新入口无授权请求目录返回 401。站内令牌访问新入口的管理路径、文件库、视频列表和内部前缀均返回 404。

## 官方示例与实测

使用 Meta 开发者文档中的请求示例，替换主机部分和 `MODEL_API_KEY`。没改模型名、提示词、参数、接口路径或视频轮询逻辑。使用临时文件夹保存响应和生成物，通过外部观察代码校验格式、媒体及账单。未把整套第三方示例、请求内容或用户数据提交到仓库。

| 型号 | 样例出处与协议 | 输入 / 输出 token 或计费量 | 站内净扣额度 |
|---|---|---:|---:|
| `muse-spark-1.3` | [Chat Completions](https://dev.meta.ai/docs/protocols/chat-completions)，Python requests，普通问答 | 19 / 680 | 1,457 |
| `muse-spark-1.2` | [音频理解](https://dev.meta.ai/docs/media-understanding)，按样例准备本地 WAV，再发 Chat Completions，返回转写文字 | 57 / 653 | 1,423 |
| `muse-spark-1.1` | [Meta 发布文章](https://dev.meta.ai/resources/blog/build-with-muse-spark)，Python OpenAI SDK 的 Responses，读 `output_text` | 19 / 760 | 1,627 |
| `muse-ember-1.1` | [Muse Ember](https://dev.meta.ai/docs/muse-ember)，curl Responses，工单分类 | 41 / 363 | 65 |
| `muse-ember-1.0` | 同一[官方指南](https://dev.meta.ai/docs/muse-ember)的历史版本，curl Responses，旧示例明确使用 1.0 | 41 / 481 | 122 |
| `muse-wonder-1.0` | [Reasoning](https://dev.meta.ai/docs/reasoning)，Python requests，Responses，`effort=max` | 35 / 3,284 | 32,910 |
| `muse-image-1.0` | [创建图片](https://dev.meta.ai/docs/api-reference/images/create-image)，Python requests，Images | 1 张 | 5,000 |
| `muse-image-2.0` | [Muse Image](https://dev.meta.ai/docs/muse-image)，Python requests，Images | 1 张 | 5,000 |
| `muse-video-2.0` | [Muse Video 2](https://dev.meta.ai/docs/muse-video)，Python requests，JSON 创建、轮询和下载 | 输入视频 0 秒，成片 10 秒 | 400,000 |

六个文字型号返回非空答案。Spark 1.2 的音频输入使用 Mac 本地合成的一句英文，转写与原句一致，忽略大小写和标点。没有启用单独的语音模型。两个 Ember 示例在不同时间的文档版本中给出，现行指南可能只展示较新的型号。Spark 1.1 的 SDK 示例成功输出文字，本次外部采集器没有截到该 SDK 的原始 JSON，表中该行 token 来自本站用量日志。其余八行可对照响应中的 `usage`。图片的 token 也记录在明细中，本次 Images 路由按张计费。

- Image 1 输出 WebP 1920×1280，758,762 字节。Image 2 输出 WebP 1024×1536，694,732 字节。两张均经 Base64 解码、识别格式和完整解码。
- 视频首包 HTTP 200，含 `type`、`object`、`id`、`model`、`status`、`created_at`、字符串 `seconds`、`size`、`prompt`。观察到一次排队、三次进行中、一次完成，随后标准 `/content` 直接返回 200，零重定向。创建到下载约 71.4 秒。MP4 共 9,182,265 字节，H.264 1280×720 和 AAC 音轨均为 10 秒，FFmpeg 完整解码通过。
- 终态 `data.url` 是宿主按公开站点配置生成的**原站绝对地址**。官方示例通过当前 Base URL 和任务号下载。两种方法取到逐字节相同的 MP4，两个下载地址不带令牌均返回 401。普通站标准路径、普通站增强路径和新域名标准路径读取同一任务的状态及用量一致。未更改全站公开地址。
- 初次本地 curl 观察程序丢失命令参数，客户端报缺少 URL，修正后再发送。最初的校验也误将 `data.url` 限死为相对路径，后续用已完成任务复核绝对地址并补充离线用例。均未重复创建付费任务。

## 对账及收尾

本次独立的 9 笔成功消耗合计 **447,604 额度**。本站每美元 500,000 额度，折合 **0.895208 美元**。用户余额减少、用户累计用量、渠道用量、测试令牌用量和 ClickHouse 消耗日志合计相同。可执行 `python3 -B tests/verify_receipts.py` 按本次模型定价逐笔复算。这是站内账单核验，未读取供应商最终发票。

13 条既有任务摘要一致，新增一条本轮视频，最终共 14 条。渠道设置及密钥、停用渠道、模型授权、价格、既有令牌及旧插件摘要一致。关闭临时管理会话、停用本轮临时令牌，两个域名已实测返回 401。未重跑此前 86 笔矩阵。此次公网测试没有覆盖 rc.47、全部流式及工具组合、真实失败退款、多项目密钥轮换或文件共享。文件与历史记录见[后续方案](../resource-isolation-plan.md)。
