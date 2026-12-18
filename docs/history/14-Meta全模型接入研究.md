# 14　Meta 全模型接入研究

11:30 用户要求区分“插件提供某种能力”和“插件强制只获取一种模型”。1.3.0 的三模型控制实验说明原版支持某种协议，不等于一个纯任务渠道天然会处理该协议。1.4.0 在同一插件内增加普通转发，随后将 2.0.0 收敛为固定官方源。

## 逐条核对

真实目录出现的全部 ID 及各自验收见[配置矩阵](../configuration.md#12-个曾在真实目录中出现的型号)。[最终模拟回执](../../tests/evidence/isolated.txt)按 ID 列出结果。

- 文字六项为 `muse-spark-1.3`、`muse-spark-1.2`、`muse-spark-1.1`、`muse-ember-1.1`、`muse-ember-1.0` 和 `muse-wonder-1.0`。先测 Chat 和 Responses，再按 [Messages 协议](https://dev.meta.ai/docs/protocols/messages) 加入 Messages。每个都分别执行普通与流式两种模式，共 36 次。Messages 检查 max_tokens，Responses 验证安全标识透传。
- `muse-image-1.0` 和 `muse-image-2.0` 各测一次生成和一次 JSON 编辑，另测 Image 1 经 Responses，共 5 次。[Meta 图片说明](https://dev.meta.ai/docs/muse-image) 中的项目级文件句柄没有直接开放。模拟编辑使用内联图片，不能凭此推断所有客户端表单格式都能透传。
- `sam-3.1` 按 [SAM 规范](https://dev.meta.ai/docs/sam/overview)，传入图片和目标词 boat。测试观察 `response.output_text.delta` 中的模拟几何和掩码标记，确认 SSE 能读到结果。未做真实掩码解码或质量评分。
- `muse-video-2.0` 使用独立的任务驱动，创建、轮询、失败码和内容代理由宿主与插件协作，沿用原任务 ID 空间。
- `muse-voice-transcribe-1.0` 与 `muse-realtime-voice-1.0` 仅用于目录发现和免费可见性检查，恢复研究见第 15 章。

## 原版与插件各做什么

`STANDARD` 列出原生路径和可接受的精确标识。`meta.relay` 对这些型号使用 `converter=none` 并启用原请求体透传。`prepareRequest` 防止直接复用共享项目的历史响应、文件等私有句柄。`signRequest` 对最终地址、方法和身份做白名单校验。模型分组、令牌授权、常规协议解析、SSE 交付、可见性、额度和日志都在宿主执行。

用同一未限型站内令牌查询能看到管理员勾选并定价的十个模型。仅允许视频的另一令牌只能看到视频。通过错误端点调用视频和图片得到 503，客户访问未发布测试名得到 404。直接传共享上游文件和历史句柄时被拦截，模拟器没有收到请求。该宿主可把插件拒绝包装成 500，需按响应内容排查。

## 尚不能等价替换的接口

隔离测试中，带完整权限的测试令牌请求 `GET /v1/videos` 返回 404，`GET/POST /v1/files` 返回 400，没有外发。原版 Files 是保留入口。使用本站 `/muse/v1/files` 和单任务查询替代项目级共享列表，避免暴露同一上游项目的其他客户资源。任务引用、编辑、续写和下载通过网关任务 ID 关联。这个选择牺牲了部分 SDK 的零修改兼容。
