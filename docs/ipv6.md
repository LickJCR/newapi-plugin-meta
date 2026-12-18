# 给 Docker 里的 Meta 官方 API 单独使用 IPv6

网关本身没有 IPv6 或只能改渠道时，可使用[独立 SOCKS5H 代理](proxy.md)。不要在同一渠道叠加两种解析策略。

**适用场景**　同一台机器上，Meta 经 IPv4 时曾返回空目录、部分模型或建任务失败，但经 IPv6 实测正常。工具只管理所选 New API 容器中 `api.meta.ai` 的解析和必要的 IPv6 路由。原版 New API 和 `plugin.js` 无须改动。网络正常的站点可以跳过。

## 最短操作

从私库当前主分支或配套工具包取得**整个** `deploy/` 目录。插件 v2.0.2 早期标签不包含这套脚本。把目录放在受信的 Linux 宿主机上，确认文件归管理员所有、普通用户不可写。用 SSH 或 1Panel 宿主机终端，在包含 `deploy/` 的目录执行。不要在 New API 容器内执行。

```sh
docker ps --format '{{.Names}}  {{.Image}}'
target=jsrl-newapi
sudo ./deploy/check-ipv6.sh --container "$target"
sudo ./deploy/install-ipv6.sh --container "$target"
sudo ./deploy/check-ipv6.sh --container "$target"
```

把 `jsrl-newapi` 换成实际容器全名。已用 root 登录可去掉 `sudo`。只有一个可识别的 New API 容器时可以省略参数，多个实例请始终指定。第一次检查显示 `installed=false, ready=true` 表示满足预检，实际容器出站要到安装时验证。

**一键安装**只需第二条脚本命令。它会立即验证解析、连通性，安装每分钟执行的更新任务。重复安装可以原位刷新工具版本。首次安装后等一到两分钟再检查，确认 `last_auto_s` 已出现数字。工具不下载新代码。

## 对运行环境的要求

- Linux，系统级 Docker Engine，使用本地 `/var/run/docker.sock`。已验证 Debian、Docker 29.10.2、Compose v5.8.1、New API v1.0.0-rc.53。脚本在宿主机使用 `/usr/bin/python3` 3.9+、`curl`、`ip`、`nsenter`、`docker` 和支持 `/etc/cron.d` 的 cron/crond。运行中容器需要 `/new-api`、`sh`、`cat`、`getent` 及 Docker 分配的可写 `/etc/hosts`。不支持 host 网络、共享容器网络命名空间、只读根文件系统或手动挂载的 hosts。
- 必须能解析官方 AAAA 并直连公网 IPv6 443。容器已有 IPv6 默认路由时走 `existing` 模式，保留这些路由。只有 IPv4 时走 `dedicated` 模式。在此模式下需要宿主机已有可用 IPv6、`net.ipv6.conf.all.forwarding=1`、Docker 支持 [IPv6-only bridge](https://docs.docker.com/engine/network/drivers/bridge/) 和 [connect --gw-priority](https://docs.docker.com/reference/cli/docker/network/connect/)。开启转发可能影响防火墙与路由通告，工具不会替管理员改系统参数。参阅 [Docker 转发与防火墙说明](https://docs.docker.com/engine/network/packet-filtering-firewalls/)。
- 先用无 Key 的 `curl -6 --noproxy '*' -fsS -o /dev/null -w '%{http_code}\n' https://api.meta.ai/v1/status` 验证宿主机出口。若没有公网 IPv6、云厂商未下发路由或阻断出站，先解决网络问题。不要全局禁用 IPv4。
- 渠道的 Base URL 保持 `https://api.meta.ai`。代理代为解析、独立 DNS 客户端、显式 IP 或自定义网关可能绕开容器 hosts。不要在脚本里填写官方 Key、站内令牌或数据库密码。

## 检查、立即更新与卸载

```sh
target=jsrl-newapi
sudo ./deploy/check-ipv6.sh --container "$target"

# 可选，立即执行一次与定时任务相同的探测和更新
sudo ./deploy/update-meta-dns.sh --container "$target"
```

检查会打印 JSON 并返回退出码。`container_https=200` 表示在目标网络命名空间中，用 curl 校验了目标 IPv6、域名、证书和 `/v1/status`。同时用容器的 `getent hosts` 校验实际解析。`last_ok_s` 和 `last_auto_s` 是距离最近成功更新与最近自动成功的秒数。`last_auto_s=null` 表示正在等首次自动运行。超过 200 秒没有自动成功记录会报错。`in_current_dns=false` 表示这一轮解析返回了另一批地址，轮询 DNS 时可能正常出现。只在通过验证后切换。

网络检查不验证 Key、目录完整性、生成权限或账单。装好后在原版后台打开 Meta 渠道，使用已保存连接「从上游获取」，再用单独设为零价的 `muse-catalog-check` 测试视频可见性。**不要用批量测试代替免费检查**。付费视频需要另行确认任务编号、下载和用量。

**卸载**安排在没有在途任务时执行以下命令。

```sh
sudo ./deploy/uninstall-ipv6.sh --container jsrl-newapi
```

卸载会移除这套工具生成的定时任务、执行文件、状态、带专用标记的 hosts 记录及归属核对通过的独占网络。已有双栈网络保留，之后恢复 Docker 原生解析，可能再次使用 IPv4。可重复卸载。已删除的容器可以按原名称清理。已停止的容器需先启动，确保能安全检查它的记录。若有人修改了记录或把其他容器接到专网，先核对占用，工具不会强制删除。不要先删状态目录。丢失源码目录时，可在宿主机用已安装的执行文件运行 `sudo /usr/bin/python3 -I /var/lib/newapi-meta-ipv6/jsrl-newapi/meta_ipv6.py uninstall --container jsrl-newapi`。

## 隔离和恢复机制

1. 仅向指定容器的 `/etc/hosts` 写入一行 `api.meta.ai # newapi-meta-ipv6`。域名固定，证书、Host 和 SNI 保持原样。不会替换站点 DNS、宿主机 hosts、其他域名、其他容器的解析或 New API 配置。同一容器访问这一域名的**所有渠道**都会使用该绑定，不能按渠道 ID 区分。媒体和素材域名仍走原有解析。
2. 需要专网时，Docker 连接一个不分配 IPv4 的专用桥。工具在目标网络命名空间移除这条专网产生的 IPv6 默认路由，只保留通过验证的 Meta 地址的 `/128` 路由和必要的直连网段。不会改宿主机的默认路由。Docker 自行管理新桥和过滤规则。路由按地址生效，其他域名若恰好共用同一个目标 IP 也可使用该路由。
3. 每分钟从宿主机系统解析器重新查询，过滤非公网、隧道和本地地址，最多尝试 4 个候选，逐个在容器网络中直连验证。失败不切换到未经验证的地址，也不自动降级到 IPv4。更新时保留尚未到期的旧路由，通常约 5 分钟，减少连接中断。已有长连接可能继续使用上一次的 IPv6。旧地址若已无法访问且没有可验证的新地址，Meta 会暂时不可用。
4. Compose 同名重建时核对项目、服务和工作目录。下一轮计划任务会重新连接并恢复映射。重建后到首次恢复之间有短暂窗口，普通解析和 Docker 自动路由可能生效。要立即恢复，可在新容器启动后执行一次手动更新和检查。非 Compose 容器绑定原容器 ID，换实例前先卸载，再安装。不会自动重启容器或执行 `docker compose up`。
5. 工作文件在 `/var/lib/newapi-meta-ipv6/<容器名>/`。任务为 `/etc/cron.d/newapi-meta6-<容器名哈希>`。并发操作通过 `/run/newapi-meta6-<哈希>.lock` 互斥。零字节锁可留到系统重启。定时失败记入系统日志，可用 `sudo journalctl --since '15 minutes ago' | grep newapi-meta6` 查看。为避免日志泄漏，错误不输出容器环境、完整 inspect 数据或原始请求。

## 常见问题

| 现象 | 检查方法 |
|---|---|
| 已有手工绑定或 `extra_hosts` | 先核对旧来源。新安装拒绝覆盖同名记录。旧站若有额外 cron 和 Compose 固定映射，应先备份并协调停用，避免两套工具同时改写。`--adopt-legacy` 仅用于有专用标签及旧版标记的受控迁移，普通安装不用它 |
| `last_auto_s` 一直为空 | 确认 cron/crond 运行，检查任务权限、系统日志和目录。安装后直接删除工具源码不影响已经复制到状态目录的执行文件 |
| 容器有 IPv6 地址但探测失败 | 检查默认路由、宿主机转发、云防火墙、Docker NAT、证书和系统时钟。工具不会改全局 IPv6 优先级或强制其他渠道换出口 |
| 模型目录仍少或为空 | 检查同一把 Key 的组织、权限和真实目录。网络切换不能保证上游必定返回全部模型。创建任务超时先查已有任务和费用，避免重复收费 |
| 日志偶尔出现「另一个操作正在运行」 | 检查和更新共用同一把锁。定时任务遇到占用会跳过当次，原映射保留。自动监控请错开整分钟，例如每分钟第 20 秒检查。如果需要观察下一轮是否执行，可以只读状态文件的 `last_scheduled_ok`，避免反复运行检查命令抢锁 |
| 原有渠道也用 `api.meta.ai` | 该域名绑定在一个容器内共享。需要独立策略时，应隔离运行实例或使用独立出口。当前插件无法为每个渠道单独设置底层拨号地址族 |

[实测及回退记录](history/20-IPv6工具与正式站验收.md) · [插件安装](installation.md) · [计费](billing.md)
