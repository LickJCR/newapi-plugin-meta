# 在另一台原版 New API 安装

**首次安装完整版**　如果你用的是 Docker 版 rc.53，可以直接跟随[一键安装向导](full-install.md)。自动模式会完成插件上传和渠道设置，下面的手工步骤无需重复。

如需原站和专用域名同时使用，先按本页安装插件并配好渠道，再看 [Docker Caddy 分步教程](caddy-docker.md)。同一台 New API 只安装一次。

## 环境

本版本已在原版 rc.47 验证视频模式，完整功能用 [v1.0.0-rc.53](https://github.com/QuantumNous/new-api/tree/v1.0.0-rc.53) 验证。较早的宿主可能没有 provider relay、任务插件配置或模型发现能力。更换宿主版本先在测试实例核验。无需复制示范站点的数据库、服务器或面板。

- 用有任务插件管理和渠道敏感配置权限的账号。首次安装建议使用超级管理员。默认普通管理员曾在隔离站得到 403，按角色授予操作、敏感配置写入和插件绑定权限后才可管理渠道。
- 在系统设置确认任务插件功能可用。该版本[初始化](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/common/init.go#L203-L204)里 `TASK_PLUGIN_ENABLED` 和 `UPDATE_TASK` 默认均为 true。也检查后台保存的 `TaskPluginEnabled` 和实际轮询进程。已有处理任务的节点即可，不要另起轮询服务。
- 允许网关访问官方 HTTPS 源。检查反向代理超时、流式缓冲、上传限制与宿主请求体限制。Base64 使体积增加约三分之一。测试环境用 96 MiB 上限，实际按需求配置，不能保证所有素材同时达到各自上限。
- 安装前备份当前插件版本、渠道配置和价格。用 `shasum -a 256 plugin.js` 或 `sha256sum plugin.js` 核对[发布摘要](../SHA256SUMS)。

**所有站点共用同一个文件。** 需要两个域名分别返回下载链接、文件管理和本地历史时，在 rc.53 上另按[部署手册](resources.md)接入 Caddy 和资源容器，随后在[原生渠道配置](download-origins.md)填域名，然后在 `/meta-admin/users` 同步渠道与历史。旧资源服务需要另外[迁移](resource-migration.md)。

## 上传和激活

**rc.47 只使用视频。** 参考[旧版专用步骤](compatibility.md)。以下渠道与检查步骤适用于 rc.53。

1. 在本版本目录打开 [plugin.js](../plugin.js) 下载原始文件。若拿到压缩包先解压。不要保存为网页文本。
2. 登录原版后台，进入「任务插件」页面 `/task-plugins`，上传这个 JS 文件。无须把脚本放到容器目录。宿主管理版本、启用状态和注册。
3. 核对名称 Meta、版本 2.3.1、标识 `meta-muse-video`，启用并激活。确认运行时已注册且没有跳过路由。若提示同版本已上传，核对摘要后激活已存在的同一份。
4. 进入「渠道」 `/channels`，按[配置说明](configuration.md)绑定。在这条 Meta 渠道的高级设置开启「透传请求体」，无需调整全站开关。先设测试模型与[价格](billing.md)，再对客户启用。上传本身不会把未配置的模型变成可用服务。
5. 客户端调用网关地址，使用**站内令牌**。Meta 官方 Key 只交给站内受信渠道。不要把它填进客户端、文档、工单或仓库。

## 最小验收

先用已保存渠道获取目录，再点行内「测试连接」。只有 `test_model=muse-catalog-check` 且诊断价格为 0 时，本文才将它称为免费检查。最后以受限站内令牌读取 `/v1/models`，核对分组和白名单。视频任务是付费功能，应另行安排受控试单。若报原生价格错误或模型列表为空，见[排障](configuration.md#排障)。

## 给客户提供 API 地址

把站内令牌和[对应的客户端 Base URL](official-api-compatibility.md#客户端怎么填)交给客户。通用地址适用于已有的 New API 客户。若应用在创建时必须取得 `type` 和 `seconds`，可选择视频前缀或在专用域名使用[可选的 Caddy 模板](../deploy/compatibility/caddy/Caddyfile.example)。模板由站点运维配置，不上传到任务插件页，不改变上游渠道地址。

## 可选的 Meta IPv6 出口

只有 IPv4 时可以只在 Meta 渠道的代理地址填入独立的 [SOCKS5H 入口](proxy.md)。如果出口对照确认 IPv4 下调用失败且 IPv6 正常，按 [Docker 部署说明](ipv6.md) 在宿主机执行。工具包需从当前主分支或配套部署包单独取得，后台仍只上传 `plugin.js`。无需把 Key 交给脚本。
