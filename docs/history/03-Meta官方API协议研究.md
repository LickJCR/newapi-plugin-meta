# 03　Meta 官方 API 协议研究

研发基准为 [模型目录](https://dev.meta.ai/docs/models)、[接口索引](https://dev.meta.ai/docs/api-reference)、[视频说明](https://dev.meta.ai/docs/muse-video) 和 [视频字段](https://dev.meta.ai/docs/api-reference/videos/schemas)。其中的型号、价格和地区条款可能更新，应按实际接入日期再次核对。

## 业务准备与地域

用户选择自行从官方建立项目、[创建密钥](https://dev.meta.ai/help/api-keys/create-api-key) 和[设置计费](https://dev.meta.ai/help/billing/set-up-billing)。01:44 至 01:48 曾专门研究使用地区。查阅的[地域政策](https://dev.meta.ai/legal/geographic-use-policy)对 Muse Video 2 列出美国伊利诺伊州与得克萨斯州，此外还有通用受限地区。早期选址讨论包括加利福尼亚、日本东京与新加坡。站点部署地本身不能证明客户、账号和实际使用地满足条款。无实际地区购买或付费验收记录。

## 视频流程及差异

| 阶段 | 上游契约 | 网关处理 |
|---|---|---|
| 发现 | Bearer 认证，GET `/v1/models` 与 `/v1/models/{model}` | 后台按渠道验证。不给站内用户发官方 Key |
| 提交 | JSON POST `/v1/videos`，`model` 和 `prompt`，时长和比例可选 | 统一表单、JSON 与部分 SDK 字段。在本地校验输入，返回本站任务 ID |
| 引用 | 图片、视频、音频分别用数组，续写单独传 `previous_video` | 外部 HTTPS、内联和本站文件 ID 的信任级别不同。引用按上传类型、归属和任务成功状态检查 |
| 查询和下载 | GET 单任务，完成后取 `/content` | 核对型号和上游任务 ID，宿主代理内容，不把项目范围的任务历史开放给客户 |
| 计费 | 生成和输入视频分别按秒 | 见第 13 章。时长不使用排队与计算耗时 |

上游存在比插件更宽的参数，例如 `duration=auto`。因提交时需明确预扣，当前只收 4–30 整数秒，默认 10。官方支持的比例与分辨率需和输入视频匹配。代理形式下应向上游提供稳定且不含个人信息的最终用户标识。没有假定一个共享官方 Key 就能自动辨认终端客户。
