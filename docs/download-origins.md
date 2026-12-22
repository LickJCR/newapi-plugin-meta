# 一个 plugin.js，渠道中填写两个域名

所有站长都上传同一个 [plugin.js](../plugin.js)。域名、官方 Key 或站内令牌无需写进插件，也不用运行 Python 生成文件。双域名设置决定 `data.url` 指向哪里。要让 Resources 独立读取视频开头，还需[按原渠道补授权](channel-management.md#从原版渠道页面接入已有渠道)。

## 开通顺序

1. 打开原版 rc.53 的「任务插件」，确认 Meta 已激活。保留原来的 `meta-muse-video` 绑定。
2. 站长首次启用增强功能时，按[完整版教程](full-install.md)接好内嵌 SQLite 的资源容器和 Caddy。已有外层反代时保留原域名、证书、其他渠道和原站入口。
3. 打开「渠道 → 编辑 Meta 官方渠道 → 插件配置」。若页面还显示旧字段，刷新后重新进入。已有密钥框留空，保留其他选项。新建渠道的上游 Base URL 仍为 `https://api.meta.ai`。
4. 按表填写并保存。域名只写 DNS 名称。需要国际化域名时请先转为 ASCII。勿填 `https://`、端口、路径、通配符、子目录或尾部的斜线。
5. 多条 Meta 官方渠道可能被路由到同一站点时，每条都填。在主站 `/meta-admin/users` 点击「同步渠道与历史」。已知渠道的历史任务按原渠道 ID 查找对应配置，包括已停用的官方渠道。尚未确认渠道的新任务只在所有启用的官方渠道配置同一对域名时使用这对域名。没有启用的官方渠道或配置有分歧时保留原链接。历史第三方渠道不参与下载域名选择。变更渠道启停或域名后请重新同步。更换域名时也要更新 DNS、证书和 Caddy 站点，后台保存不会替站长申请证书或托管 DNS。

| 字段 | 示例值 | 用途 |
|---|---|---|
| 主站下载域名 `primary_domain` | `gateway.example.com` | 主站标准查询和增强查询 |
| Meta 兼容下载域名 `compat_domain` | `meta.example.com` | 兼容站单条查询与个人历史 |

输入框在原生插件配置区域。无需粘贴 JSON 或保存专属 JS。两个地址构成精确白名单，当前访问域名必须命中。下载路径只用有效的本站任务号重建。客户端伪造的转发头、上游 CDN URL 或图片链接都不能决定域名。下载仍携带本站令牌，不在链接里传 Key。未匹配时保留宿主或插件原有响应。

## 入口对照

已更新资源服务的完整版可在同一路径[恢复中断的下载、拖动播放](video-range.md)。每次读取都要携带站内令牌。

| 查询 | 配齐后返回的 `data.url` |
|---|---|
| `GET https://gateway.example.com/v1/videos/task_demo` | `https://gateway.example.com/v1/videos/task_demo/content` |
| `GET https://gateway.example.com/muse/v1/videos/task_demo` | `https://gateway.example.com/v1/videos/task_demo/content` |
| `GET https://meta.example.com/v1/videos/task_demo` | `https://meta.example.com/v1/videos/task_demo/content` |

将 `task_demo` 换成该用户已有的一条成功视频，比较三个响应和两个实际下载。匿名下载应失败。不要为核对链接重新提交付费生成。可运行 [HTTPS 验收脚本](../tests/resources_smoke.py)，它还会上传并删除一份自有的短测试片。

## 只有插件时能做什么

[原版渠道配置](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/pluginkit/v1.md)在指定渠道的驱动、普通转发等钩子上可读。免费测试会检查填写的域名格式。[标准视频查询](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/relay/channel/task/jsplugin/adaptor.go#L1031-L1078)的渲染器只收到协议、操作和窄任务视图。原版也没有把当前渠道配置交给增强查询渲染器。仅上传 JS 时，标准路径仍可能得到相对地址，增强路径可能得到宿主公开地址。客户端可以自己拼接受信任的同站下载路径。

要同时覆盖旧任务和两个域名，资源容器在原版完成单任务鉴权后，只处理匹配的 Meta 已完成视频的 `data.url`。rc.47 可上传相同 JS 运行视频与同步图片任务，宿主没有这两个后台字段。资源增强方案按 rc.53 与独立 SQLite 验证。
