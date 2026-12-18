# 02　New API 原版架构研究

当时使用 [v1.0.0-rc.53](https://github.com/QuantumNous/new-api/releases/tag/v1.0.0-rc.53)，本地只读对照提交 `0143253591179419b6a1a374ee8e350018dd6c66`。隔离镜像固定在 [Compose 清单](../../tests/docker-compose.yml) 里的 digest。没有把原版源文件放进仓库。

## 分工与源码定位

| 入口 | 当时核对的实现与结论 |
|---|---|
| [插件 v1 约定](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/pluginkit/v1.md) | `meta.models` 供任务匹配，`meta.relay` 为普通转发声明路径和型号，二者不能混作动态授权目录 |
| [视频协议路由](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/router/task-plugin-protocol-router.go) | 创建、取任务和取内容由原版分发。插件用 `protocols.openai_video` 实现解码与渲染 |
| [任务中间件](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/middleware/task_plugin.go#L195-L220) | 声明了 `routes[].models` 的提交路由只收 JSON。multipart 原生路由由解码器自己核对模型 |
| [普通路由](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/router/relay-router.go#L85-L173) | 宿主已有 WebSocket 以及保留的 Files 路由。不能假定插件能覆盖已注册路径 |
| [渠道编辑](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/web/src/features/channels/components/drawers/channel-mutate-drawer.tsx#L1293-L1389) | 预览和已保存渠道的获取逻辑不同。插件提供目录响应，UI 负责添加与保存 |
| [测试控制器](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/controller/channel-test.go) | 单次选择一个模型，普通价格检查早于实际转发。第 12 章记录了报错路径 |

## 选型实验

最早参照 [Sora 插件](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/plugins/tasks/sora/plugin.js) 的异步处理方式，另核对 [Google](https://github.com/QuantumNous/new-api/tree/v1.0.0-rc.53/plugins/tasks/google) 与 [xAI](https://github.com/QuantumNous/new-api/tree/v1.0.0-rc.53/plugins/tasks/xai) 的计量方式。复用宿主的通用能力，独立描述 Meta 的引用数组、上一段视频和结算字段。

在 1.3.0 的隔离副本中强行添加 Spark 和 Image，用户能看到三个名称，聊天与图片均因找不到匹配路由返回 503，余额不变。因此后来给原生转发显式声明路径和型号。调高渠道优先级只能改变已匹配候选的选择顺序。
