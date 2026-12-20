# IPv4 主机只通过渠道代理使用 Meta

**完整版播放服务**　原版负责常规下载。启用独立双字节探测后，给现有 Resources [授权读取同一个渠道代理](playback-routing.md)，可自动跟踪变更或由站长同步。无需重复维护代理地址。

先分清角色。**客户只需改 New API 的一个渠道。** 管理入口和可选出口的运维人员负责下面的 Linux 脚本。网关可以没有 IPv6，管理后台、其他渠道和数据库都不用设置全局代理。原生 IPv6 已可用的机器也可以直接采用[容器域名方案](ipv6.md)。

## 给 New API 管理员

1. 取得管理员私下提供的代理地址。采用任意来源模式时，无需提交客户 IP，更换网络也不需要重新登记。只有启用单一来源限制时才需要提供 New API 实际使用的公网 IPv4。保留原渠道配置，等在途任务结束。
2. 上传并激活 [plugin.js](../plugin.js)，渠道绑定 Meta，Base URL 用 `https://api.meta.ai`，Key 填 Meta 官方 Key。已保存的 Key 无需重填。在「渠道管理 → 编辑 → 其他设置 → 渠道额外设置 → 代理地址」粘贴单行 `socks5h://用户名:密码@入口IPv4:端口`。如果敏感字段灰色，使用有写入权限的管理员。不要把代理 URL 填入 Base URL、请求头、插件字段或系统环境变量。
3. 保存，重开已有渠道。代理地址存入原生 `setting.proxy`。原版 [表单](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/web/src/features/channels/components/drawers/channel-mutate-drawer.tsx#L5060-L5083)和 [HTTP 客户端](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/service/http_client.go#L298-L312)处理这项配置。只使用受信的自管节点。
4. rc.53 可以读取实际目录，再做已配置的零价检查。rc.47 的任务渠道按[旧版说明](compatibility.md)使用站内令牌调用 `POST /muse/v1/check`。网络、目录和实际生成分别验收。目录可见时，上游也可能在建任务时返回 404。
5. 需要真实验收时，用限制为视频、额度受限的短期站内令牌执行[视频调用](usage.md)。指定 4 秒时按站内标准价约 0.32 美元。没有生成许可时到上一步为止。不要自动重试 POST。回执不确定时先查任务和账本。已完成但文件不完整时沿用原任务 ID 重新下载，核对长度和逐帧解码，最后停用临时令牌。
6. 回退前等待任务完成，再清空本渠道的代理地址并保存。检查原出口是否仍可用。渠道选择应用于整条 Meta 渠道，其他渠道没有一起改动。未验证插件以外的独立下载器或第三方素材站会使用该代理。

### 传输边界

- 客户到入口采用原生 SOCKS5 用户名与密码认证，域名在代理侧解析。[RFC 1929 第 3 节](https://www.rfc-editor.org/rfc/rfc1929.html#section-3)说明代理密码以明文传输。优先使用已有的加密专网或 VPN。任意来源模式下，持有完整地址的人可从任意可达的 IPv4 网络使用该入口。当前入口共用一组凭据，不能单独撤销某个客户。限制后台读取权限，私下交付，只用于受信环境。不要把代理 URL 发到群聊或命令历史里。
- New API 与 Meta 之间始终校验 HTTPS 和官方主机名。代理不需要 Meta Key，不解密 Meta HTTPS。可选的双向 TLS 只保护入口至出口这一段。站内令牌只交给 New API。使用符合上游服务条款和地区要求的出口。
- 两种来源模式都只接受 SOCKS CONNECT 的目标域名 `api.meta.ai` 和 TCP 端口 `443`。访问其他域名、子域、其他端口和直接 IP 均受阻。代理不检查 HTTPS 内部的 URL 路径、模型或费用。客户仍需有效的 Meta Key。脚本不会安装系统级默认代理或变更默认路由。

## 给入口运维人员

适用 Linux、Docker Engine、Compose v2 命令、Python 3.10+、iproute2、curl 和可信系统 CA。可选自动补规则需要 nftables 和 systemd。隧道另需 OpenSSL 3。使用仓库主分支的完整 [deploy/proxy](../deploy/proxy/) 目录，放在管理员所有且普通用户不可写的路径。部署包进入该目录后也可直接执行。独立实例每台主机各一个。

```sh
cd deploy/proxy
ip -4 -o addr show scope global
ip -6 -o addr show scope global
ip -6 route show default
# 下列变量由运维设置。ENTRY4、ENTRY6 必须已经分配在入口机。
# 任意 IPv4 来源均须通过账号密码验证。只允许单个来源时将 --any-ip 换成 --allow-ip "$NEW_API_SOURCE4"。
sudo ./install.sh --listen-ip "$ENTRY4" --any-ip \
  --source6 "$ENTRY6" --port 11081
sudo ./check.sh
```

安装时必须在 `--any-ip` 与 `--allow-ip` 之间明确选一项。入口和出口使用固定摘要的 GOST 容器，主机网络、非 root 进程、只读文件系统、去掉全部 capabilities。入口仅监听指定 IPv4 和 TCP 端口，禁用 UDP 和 BIND。使用[源地址绑定](https://latest.gost.run/en/tutorials/multi-homed/)、[仅 AAAA 的解析器](https://gost.run/en/concepts/resolver/)、[来源控制](https://gost.run/en/concepts/admission/)及[目标白名单](https://gost.run/en/concepts/bypass/)。DNS 缓存 TTL 配置为 60 秒。可以重复传 `--dns` 指定可信 IPv4 解析器。不会写系统 DNS。

- 默认不改防火墙。云端安全组和宿主机需按所选来源策略放行该入口 IPv4 的指定 TCP 端口。已有入口只允许旧端口时，可在首次安装命令末尾增加 `--nft-chain 表名:链名 --device 入站网卡名`。只适用于已存在的 inet input 基链。工具在链首新增一条带专属注释的 accept 规则，通过独立 systemd timer 每分钟检查和补回。它不会改动其他规则，也不会自动创建拒绝规则。其他层的拒绝仍然有效。
- 入口安装状态在 `/opt/newapi-meta-proxy`。仅授权管理员读取 `proxy.url`（0600），通过密码管理工具交付。该文件包含完整代理口令。严禁打包运行目录。相同参数重装会核验原配置，不会换密码。参数不同、归属冲突、端口占用、文件被改动时停止。不要手动修改受控文件。
- 在获准使用的机器上运行 `python3 check-client.py`，按提示在终端粘贴代理地址。任意来源模式建议再从第二个网络验证。脚本不需要 Meta Key，不会生成视频。也可通过受信的 SSH 管道传入 `proxy.url`。它检查账号、IPv4 入口、SOCKS IPv6 应答、官方 TLS 状态，核对匿名、错误密码和六种越权目标均被拒绝。
- `./check.sh` 验证本机监听、配置、IPv6 HTTPS 和可选规则。SOCKS 应答的 BND 地址只代表第一跳。核对实际出口时在任务进行中用 `ss -6tnp` 对照 `docker inspect -f '{{.State.Pid}}' newapi-meta-exit` 或直出实例的 PID，确认连接实际指向 Meta 的 IPv6 443。公网状态 200 只证明网络可达。

## 已有入口切换来源策略

在入口机使用新版完整的 `deploy/proxy` 工具目录。切换会短暂重建专用入口，先等在途任务和下载结束。命令会检查现有文件、容器归属和连接状态，保留原 URL、口令和隧道证书。重复执行相同策略只做检查。

```sh
cd deploy/proxy
sudo python3 -I tunnel.py set-source --any-ip
sudo ./check.sh
# 如需恢复单一来源，使用原先登记的公网 IPv4
# sudo python3 -I tunnel.py set-source --allow-ip "$NEW_API_SOURCE4"
```

命令支持直出与双节点模式，更新入口两套配置和校验记录，按原策略保留出口的来源、客户端证书和内部认证。使用受管 nftables 规则时仅替换入口自己的规则，定时器沿用新策略。其他安全组或自管防火墙须另行核对。切换失败时工具会尝试恢复原文件、容器和规则。完成后从客户端运行 `check-client.py`，并通过后台复查保存的渠道。参见[多来源验收记录](history/24-代理来源策略与验证.md)。

## 入口 IPv6 无法使用视频时

先查账号权限、Base URL、Key、实际网络连接和官方响应。若同一账号在另一台已授权 IPv6 主机可用，可保留入口及其密码，改用双向 TLS 转送。最终路径为客户 IPv4 → 入口 SOCKS5H → IPv6 上的双向 TLS → 出口 IPv6 → 官方 HTTPS。两端都用同一个脚本包。无需给客户安装隧道软件。

**出口机**需要允许入口 IPv6 连接自己的专用 TCP 端口。建议防火墙只放行该来源。使用已分配的单个 IPv6 地址，不加方括号。出口安装独立的 `newapi-meta-exit`，不接入原站点的 Docker 网络。

```sh
cd deploy/proxy
sudo python3 -I tunnel.py exit --entry-ip6 "$ENTRY6" --listen-ip6 "$EXIT6" --port 11082
sudo python3 -I tunnel.py check-exit
```

**可信管理终端**用已核验主机指纹的 SSH 别名连接两端。下面假设两端的脚本都放在 `/root/meta-tools`，账号能直接执行管理员命令。把别名、路径替换为实际值。只把配对包传给此入口，禁止输出其内容。

```sh
set -o pipefail
ssh -T -o StrictHostKeyChecking=yes exit-admin 'cat /opt/newapi-meta-exit/pair.json' | \
  ssh -T -o StrictHostKeyChecking=yes entry-admin 'cd /root/meta-tools && python3 -I tunnel.py link'
ssh -T entry-admin 'cd /root/meta-tools && python3 -I tunnel.py check-link'
```

- 出口生成这对节点专用的证书、独立内部凭据和根证书，签发后销毁 CA 签名密钥。出口的 `pair.json` 含客户端私钥，保留在 0700 目录内，文件权限 0600。配对后入口校验服务器名称和 CA，出口要求客户端证书并核验来源和独立口令。参考 [GOST 双向 TLS](https://gost.run/en/tutorials/tls/)。TLS 名称仅用于校验证书，实际连接固定到指定出口 IPv6。
- 配对会重建专用入口容器。目标和原入口密码保持不变。未设置第二条链或自动回退，出口掉线会返回错误。不要在隧道模式下手动用单独的基础 Compose 执行 up。宿主重启依赖 Docker 的 unless-stopped 策略。用 `check-link` 和 `check-exit` 分别检查两端，再复测业务。
- 节点证书有效期 720 天。上述检查在不足 30 天时失败，须自行安排监控和维护窗口。尚无自动续签。轮换前先停止新请求、等待结算和下载，执行以下解除和删除出口步骤，然后重新创建出口和配对，入口原 URL 不变。若入口密码也泄露，需卸载并重新安装入口，修改后台代理地址。

## 解除配对及卸载

```sh
# 入口机。仅在配对时需要，解除后将恢复入口自身 IPv6。
sudo python3 -I tunnel.py unlink

# 出口机。确认没有活动配对后执行。
sudo python3 -I tunnel.py uninstall-exit

# 入口机。确认客户已清空代理设置后再删除专用入口。
sudo ./uninstall.sh
```

卸载限定在本工具拥有的实例、配置和带标记的规则。共享镜像、其他容器及已有防火墙配置均保留。若入口本身不能生成视频，解除配对前先停用受影响渠道，避免业务失败。受控文件摘要不一致时先检查变更，切勿盲删容器或网络。

[真实验收、失败记录和适用范围](history/21-专用代理与实际出口验收.md)
