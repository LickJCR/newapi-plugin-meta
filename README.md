# New API Plugin for Meta

**New API Meta 接入插件 · v2.0.4**　｜　[下载单文件](plugin.js)　｜　[安装](docs/installation.md)　｜　[配置](docs/configuration.md)　｜　[调用](docs/usage.md)　｜　[计费](docs/billing.md)　｜　[升级和回退](docs/upgrade.md)

在原版 New API 上，用一条官方渠道和一把 Meta Key 提供文本、图像和视频。后台插件显示为 **Meta**。内部标识 `meta-muse-video` 延续原有绑定。唯一需要上传的文件是根目录的 `plugin.js`。运行不需要额外进程、容器、源码补丁或 npm 依赖。完整功能基线是 [New API v1.0.0-rc.53](https://github.com/QuantumNous/new-api/releases/tag/v1.0.0-rc.53)。

**2.0.4 视频计费**　任务完成后优先采用 Meta 返回的 `usage` 输入和输出秒数。单价和客户倍率由 New API 管理。按标准单价，4 秒纯生成在 0.8、1、1.2 倍时分别收 0.256、0.32、0.384 美元。旧版的两项秒数表达式可继续使用。[核对预扣、实扣与退款](docs/billing.md#视频)

[离线原价配置与试算页](examples/pricing.html) · [官方价目与表达式](docs/billing.md) · [可粘贴的适配型号](examples/models.txt)

[可选的 Docker IPv6 工具](docs/ipv6.md) · [四个操作脚本](deploy/) · [部署与真实视频验证](docs/history/20-IPv6工具与正式站验收.md)

[只有 IPv4 的网关与独立代理](docs/proxy.md) · [原版 rc.47 安装与免费检查](docs/compatibility.md)

**旧版上传提示未知字段 `channelConfig`、`keyHint` 或 `relay`**　下载同一个 2.0.4 原始文件，在原版 rc.47 上会自动切换到视频任务模式。该版本只选 `muse-video-2.0`，通过 `POST /muse/v1/check` 检查可见性。以下完整目录、渠道额外字段和原生测试说明适用于 rc.53。

## 先使用

1. 在「任务插件」上传、启用并激活 [plugin.js](plugin.js)。保留旧版本。
2. 新建任务插件渠道，选 **Meta**，确认 `https://api.meta.ai`，填官方 Key，点「从上游获取」。不要加 `/v1`。编辑已有渠道时用已保存的连接，换 Key 后先保存、重新打开。
3. 对照[型号表](docs/configuration.md)勾选需要提供的型号。**两项语音可见、可添加，当前不能调用，请勿勾选。** 原版的全选会包括它们及将来新增的型号。获取列表不会自动保存、定价或上线。
4. 图片工具费须与模型公式一起配置。SAM 视频帧计费尚不具备，按单图价使用前须确认请求范围。指定分组并单独[定价](docs/billing.md)。把独立的 `muse-catalog-check` 配为固定零价，填到渠道的「测试模型」，不要放进客户模型。保存后用渠道行的「测试连接」验证视频可见性。原生指定型号和批量测试可能产生费用。
5. 客户只拿本站令牌，通过站点的 `GET /v1/models` 确认可用模型。不同路径和付费请求见[客户端示例](examples/README.md)。

## 覆盖范围

| 能力 | 数量 | 实现与边界 |
|---|---:|---|
| 文本 | 6 | 原生 Chat Completions、Responses 和 Messages 转发，支持同步与 SSE |
| 图像和分割 | 3 | 两个 Muse Image 型号使用生成和编辑接口。Image 1 还可走 Responses，SAM 3.1 走流式 Responses |
| 视频 | 1 | Muse Video 2 异步任务、参考素材、编辑、续写、下载和结算 |
| 语音 | 2 | 仅显示上游实际返回的型号。没有转写或实时语音路由 |

九个常规型号由插件声明允许的路径和型号，并检查目标地址及共享资源。New API 处理请求鉴权、渠道分组、原生转发、日志和模型价格。视频由插件解析和构造任务，使用宿主账本。仅允许官方 API 源。没有第三方协议入口。

**验证范围**　原版宿主和模拟 Meta 已验证 9＋1 的代表性调用。真实 Meta 已验证目录和视频文生任务。2.0.4 在正式站及独立 IPv4 测试站各完成一次 4 秒生成，Mac 完整解码并核对用量与站内扣费。[本版验收](docs/history/25-官方用量与倍率结算.md)和[早期上游直连对照](docs/history/19-原价上线与真实视频验收.md)分别记录。其余模型、编辑和续写仍缺少真实付费验收。共享项目的上游文件 ID、会话历史和完整视频列表有兼容限制，见[调用边界](docs/usage.md)。

[变更记录](CHANGELOG.md) · [可复现实验](tests/README.md) · [验收记录](docs/verification.md) · [历史开发记录，25 个主题](docs/history/README.md)
