# 给现有 Docker 版 Caddy 增加 Meta 专用域名

这份教程用于站长自管的反向代理。已使用本项目一键完整版的站点请按[升级步骤](full-install.md#升级)更新，避免手动改写受管文件。

## 目录挂载

先查实际 Compose 文件及启动参数，备份现有配置、引用的片段和证书目录。已有面板代管的入口请在其持久化设置中操作。

[官方 Caddy 镜像说明](https://github.com/docker-library/docs/blob/master/caddy/content.md)建议把配置目录挂到 `/etc/caddy`。保存文件时有些程序会替换文件，单文件挂载可能仍指向旧内容。保持目录本身稳定，只更新其中的文件。

```yaml
# 合并到原有 Caddy 服务的 volumes，保留原来的 /data 和 /config 映射
- type: bind
  source: ./caddy-conf
  target: /etc/caddy
  read_only: true
  bind:
    create_host_path: false
```

提前在 Compose 文件旁准备 `caddy-conf/Caddyfile` 和需要的导入片段，核对引用路径和权限。撤下原先单文件映射，验证配置后，仅重建原有 Caddy 服务使挂载生效。改挂载时仅热加载不会改变 Docker 映射。后续改规则还需让 Caddy 重新加载，再从客户端核对实际响应。

## 如何加兼容域名

客户继续发标准的 `/v1` 请求，视频创建和单任务查询在服务器内部切换到插件路径。**只增加一个站点块**。沿用原来的 Caddy 容器、New API 容器和数据库。原站仍服务全部原有渠道。

若你只拿到了站内令牌，请直接看[客户怎么填](#客户怎么填)。站长先看下表，再从[第一步](#第一步-确认原站和容器)开始。

**这里是基础路径改写教程。** 若还要按域名返回下载地址、管理文件或查看历史，使用[完整部署教程及替代站点模板](resources.md)。所有客户都上传同一份插件，后台保存[两个域名](download-origins.md)。

## 三种接法

以下均以客户代码会自行拼接 `/videos` 为例。域名都是示例。对照用的 Meta 官方上游是 `https://api.meta.ai/v1`，仅平台管理员在渠道里使用官方 Key。

| 客户端的 Base URL | 用途 | 视频创建 / 查询 / 下载 | 需要站长做什么 |
|---|---|---|---|
| `https://gateway.example.com/v1` | 沿用通用站点，调用原版标准路径 | 创建首包由 New API 生成，有任务号，缺少部分 Meta 字段。单任务查询和标准下载照旧 | 安装插件，绑定渠道、定价、发站内令牌 |
| `https://gateway.example.com/muse/v1` | 仅视频，SDK 能保留前缀 | 创建和查询由插件返回增强字段。rc.53 的前缀下载会同源 307，rc.47 要用普通站的标准下载 | 无需增加域名。文字、图片、目录仍使用普通站 `/v1` |
| `https://meta-api.example.com/v1` | 推荐给已有 Meta 代码、需要九模型共用一个地址的客户 | 标准路径进入，创建和查询增强，标准下载无跳转。文字、图片、目录仍由原版处理 | 一次性添加本页的 DNS 和 Caddy 站点 |

三个入口共用本站的账户、渠道、配额、授权、价格和任务。**客户不需要三把 Key**。rc.47 可用视频及同步图片任务，参见[兼容表](compatibility.md)。九模型按原版 rc.53 和插件 2.1.0 验收。Caddy 不能给旧宿主添加缺失的模型协议，也不负责向 Meta 选择 IPv4 或 IPv6 出口。

## 客户怎么填

1. 向站长领取属于自己账户的站内令牌。已有令牌具备权限即可继续用。把示例中的 `MODEL_API_KEY` 或应用的 API Key 设置为这枚令牌。按站内提供的完整值填写，不重复添加 `sk-` 或 `Bearer`。
2. 找到原程序中的 `https://api.meta.ai/v1`，替换为 `https://meta-api.example.com/v1`。如果原来只填 `https://api.meta.ai`，则换成 `https://meta-api.example.com`。最终网址只能含一个 `/v1`。专用域名不再加 `/muse`。
3. 原有的 `model`、JSON、轮询间隔和下载路径可以沿用[本次九个示例](history/29-Caddy九模型实测.md)。需要 SDK 时选用示例对应的客户端。官方视频示例使用 JSON，部分 SDK 的视频方法会自动改成 multipart，不能直接套用。
4. 保存本站任务号 `task_…`。下载建议沿用[官方视频示例](https://dev.meta.ai/docs/muse-video)，向同一 Base URL 拼接 `/videos/{id}/content` 并带原授权。完整资源模式的 `data.url` 指向本次查询入口，通用版可能给出原站的绝对地址。只向自己确认过的站点发令牌，不能无条件跟随任意跨域地址。

例如使用 OpenAI 兼容的 Python 客户端，只做目录检查时可运行下方示例。令牌通过环境变量提供。**使用已有官方程序时不用另外引入这个库**。

```python
import os
from openai import OpenAI

client = OpenAI(
    base_url="https://meta-api.example.com/v1",
    api_key=os.environ["MODEL_API_KEY"],
)
print([model.id for model in client.models.list().data])
```

## 第一步 确认原站和容器

**第一次安装**请先看[插件安装](installation.md)、[渠道设置](configuration.md)、[原价与计费](billing.md)。后台的 Meta 渠道 Base URL 保持 `https://api.meta.ai`，不要填自己的新域名。按需开放[九个模型](../examples/models-9.txt)，把它们限制在给客户的令牌和分组里。先在普通站验证目录，确保能正常调用。

**已在用的站点**无需再建渠道、重传插件、换 Key 或改价。下面的命令在服务器的 Linux 终端执行。1Panel 用户可以在「容器」里看名字，从「终端」连接主机。先查谁在监听公网 80 / 443。

```sh
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Ports}}'
ss -ltnp | grep -E ':(80|443) '
```

把 `C` 改成你已有的 Caddy 容器名。下面的变量要在同一个终端中使用。

```sh
C='your-caddy-container'
docker exec "$C" caddy version
docker inspect "$C" --format '{{.HostConfig.NetworkMode}} {{json .Config.Cmd}}'
docker inspect "$C" --format '{{range .Mounts}}{{println .Source "->" .Destination}}{{end}}'
docker exec "$C" cat /proc/1/comm
```

- 输出有 `host` 表示容器[共用宿主网络](https://docs.docker.com/engine/network/drivers/host/)。此时看不到 Docker 端口映射也正常。New API 若已在宿主回环地址发布 18080，目标写 `127.0.0.1:18080`。端口使用你原站的实际值。
- 两个容器在同一个自定义桥接网络时，通常填写 Compose 服务名及容器端口，例如 `newapi:3000`。此时 `127.0.0.1` 指 Caddy 容器自身。**最可靠的做法是看原站块中 `reverse_proxy` 后面的地址**。本模板适用于内部 HTTP 目标。不要将目标填为 Meta 官方站、兼容域名或公网反代地址。
- 挂载表左边是宿主路径，右边是容器路径。右边若为 `/etc/caddy/Caddyfile`，左边就是需要修改的文件。若右边为 `/etc/caddy` 整个目录，则在左边目录下找 `Caddyfile`。确认启动参数加载这个文件。面板自动生成配置时需在其持久化来源修改，否则一键重建后可能丢失。
- 若公网入口是 OpenResty、Nginx 或其他网关，请先确定原有入口和证书的管理方式。不要把 Caddyfile 粘贴进 Nginx，也不要启动第二个服务抢端口。只想保留插件时可用前缀方案。

## 第二步 配置 DNS 和证书

在自己的 DNS 控制台选主域名，例如 `example.com`。添加一条 A 记录，名称 `meta-api`，值为现有 Caddy 的公网 IPv4，TTL 自动。在 Cloudflare 上本示例选「仅 DNS」。保留原站记录。仅在公网 IPv6 的 80 和 443 确实也能到达该 Caddy 时才添加 AAAA。DNS 仅解析会公开入口 IP，原站只允许 CDN 回源时应沿用其访问控制方案。

```sh
dig +short A meta-api.example.com
dig +short AAAA meta-api.example.com
```

确认公网地址正确，防火墙和端口转发允许域名验证，Caddy 的 `/data` 证书目录可持久保存。[Caddy 自动 HTTPS](https://caddyserver.com/docs/automatic-https) 会申请并续签证书。已有 CDN、WAF、IP 白名单、速率限制、审计或额外认证时，在新站同步落实这些要求。不同站点**不会自动继承彼此的规则**。本模板按公网直连处理真实 IP，使用可信反代时应按现有可信代理策略配置，不能信任客户自填的来源头。

## 第三步 生成单独的站点块

使用本项目 **main 分支**，可从 GitHub 的 Code 菜单下载 ZIP 后解压。进入有 `README.md` 的项目根目录。以下两种方式选一种，生成结果不要重复加入。

**方式一，用脚本生成。** 在主机上准备 Python 3，不需要额外依赖。替换域名和内网目标后执行。脚本只输出文本，不访问网络、不写入正在运行的 Caddy，也不需要密钥。

```sh
umask 077
WORK=$(mktemp -d)
python3 scripts/render_caddy.py meta-api.example.com 127.0.0.1:18080 > "$WORK/site.caddy"
cat "$WORK/site.caddy"
```

**方式二，在 1Panel 的文件编辑器操作。** 打开[模板原文](../deploy/compatibility/caddy/Caddyfile.example)，将下表左栏的**整个占位符**包括花括号一起替换。检查 96MB 限制是否符合原站。在面板里先另存为 `site.caddy`，放在不被现有配置自动导入的目录里。不要直接保存到原站文件。在终端执行下方命令取得工作目录，用实际文件路径替换示例路径。第四步会把站点块追加到原文件最后一个 `}` 的下一行，保留全局块和原站。

```sh
umask 077
WORK=$(mktemp -d)
cp /absolute/path/to/site.caddy "$WORK/site.caddy"
cat "$WORK/site.caddy"
```

| 替换前 | 桥接网络示例 | host 网络示例 |
|---|---|---|
| `{$META_SITE:meta-api.example.com}` | `meta-api.example.com` | `meta-api.example.com` |
| `{$NEW_API_UPSTREAM:127.0.0.1:3000}` | `newapi:3000` | `127.0.0.1:18080` |

模板按路径放行模型目录、Chat Completions、Messages、Responses、图片生成和编辑、JSON 视频创建、单任务和标准下载。只把 `POST /v1/videos` 的 JSON 改到 `/muse/v1/videos`，把 `GET /v1/videos/task_…` 改到 `/muse/v1/videos/task_…`。保留请求体、授权和查询串。下载和其他允许路径不改写。`GET /v1/videos` 列表、文件、远端会话、后台和未知路径返回 404。分组和模型限制仍由 New API 执行，Caddy 不读取正文挑选模型。

## 第四步 备份并热加载

下面的手工步骤适用于**一份独立配置、无相对 import、无其他人同时编辑**的环境。先校验再原位写入。原配置若引用相对路径、外部文件或环境变量，请在原配置目录和相同容器环境里校验完整配置。若选择面板手动编辑，不要重复追加。受管完整版已关闭管理 API，使用自己的升级命令加载配置。

将 `F` 改成第一步查出的宿主文件路径。以下示例假设容器内路径为 `/etc/caddy/Caddyfile`。备份放在不会被 Caddy 导入的持久目录。先确认未加过同名站点，备份内容可能包括私密配置，请限制访问权限。

```sh
F='/absolute/path/to/Caddyfile'
BACKUP="$HOME/caddy-backups/$(date +%Y%m%d-%H%M%S)"
(
  set -eu
  umask 077
  test -s "$F"
  test -s "$WORK/site.caddy"
  mkdir -p "$HOME/caddy-backups"
  mkdir "$BACKUP"
  cp -p "$F" "$BACKUP/Caddyfile"
  docker exec "$C" cat /etc/caddy/Caddyfile > "$WORK/current"
  cmp "$WORK/current" "$BACKUP/Caddyfile"
  { cat "$BACKUP/Caddyfile"; echo; cat "$WORK/site.caddy"; } > "$WORK/candidate"
  docker exec -i "$C" caddy validate --config - --adapter caddyfile < "$WORK/candidate"
  printf 'Backup saved in %s\n' "$BACKUP"
)
```

若命令有任何报错，先停止操作。确认出现 `Valid configuration` 和备份路径再写入。配置若由单个文件 bind mount，某些编辑器保存时会替换文件，导致容器仍看到旧内容。下面在原文件上写入并比较容器内的实际内容。若比较失败，停止并按最后一节恢复。

```sh
(
  set -eu
  cmp "$BACKUP/Caddyfile" "$F"
  test -s "$WORK/candidate"
  docker exec -i "$C" caddy validate --config - --adapter caddyfile < "$WORK/candidate"
  cat "$WORK/candidate" > "$F"
  docker exec "$C" cat /etc/caddy/Caddyfile > "$WORK/loaded-file"
  cmp "$WORK/candidate" "$WORK/loaded-file"
)
```

**上一步成功后，只选适用的一种重载方法。**

- 默认管理接口开启时，使用 `docker exec "$C" caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile`。管理端口留在内部。
- 本次实测为 Docker 内的 Caddy 2.11.9，配置有 `admin off`，启动命令为 `caddy run --config /etc/caddy/Caddyfile --adapter caddyfile`，PID 1 确认为 `caddy`，没有 `--resume`，且没有通过管理 API 改过活动配置。在这些条件都满足且版本支持[配置重读信号](https://caddyserver.com/docs/command-line#signals)时，运行 `docker exec "$C" sh -c 'kill -USR1 1'`。这个信号让 Caddy 重读文件。**不要在未知进程或旧版容器上照抄信号命令。**
- 其他情况沿用已验证的面板或服务管理器发布方式。不要为了加载配置把管理端口开放到公网。

用 `docker logs --since 3m "$C"` 在本机确认加载成功并签发证书。不要公开原始日志。无需重启 New API、重建数据库或调整任务轮询进程。验收完成后请清理本次 `$WORK` 临时目录里的配置副本，保留 `$BACKUP` 用于回退。

## 第五步 验收与交付

先从服务器之外的电脑运行，无需付费生成。`OLD` 和 `EDGE` 都不带 `/v1`。

```sh
OLD='https://gateway.example.com'
EDGE='https://meta-api.example.com'
curl -sS -o /dev/null -w '%{http_code}\n' "$OLD/api/status"
for path in /api/status /v1/files /v1/videos /v1/models; do
  curl -sS -o /dev/null -w "$path %{http_code}\n" "$EDGE$path"
done
```

原站应返回 200。新站按顺序应返回 404、404、404、401。保持证书校验开启。再用同一枚受限站内令牌对比两个入口。令牌通过本机安全方式设置到 `MODEL_API_KEY`，不要把真实值复制到脚本或截图。

```sh
for site in "$OLD" "$EDGE"; do
  printf 'Authorization: Bearer %s\n' "$MODEL_API_KEY" |
    curl -fsS -H @- "$site/v1/models"
  echo
done
```

同一枚令牌应看到相同的授权目录。接着按[付费单笔视频示例](official-api-compatibility.md#用同一套请求验证)或[官方代码验收清单](history/29-Caddy九模型实测.md)验证。只提交一次，记录任务号，查询到完成再下载。创建超时先查站内任务和扣费，避免重复 POST。确认已有渠道、价格和原站都正常再交付。

### 可以直接发给客户的说明

> 请把程序中 Meta API 的 Base URL 换成 `https://meta-api.example.com/v1`，API Key 换成我们发给你的站内令牌。原程序已自动拼接 `/v1` 时只填域名。保留原模型名和 JSON。视频生成后请保存返回的任务号，按原地址查询并下载。此入口暂不提供共享项目历史、官方文件库、语音或后台管理。

## 回退及排障

- DNS 正常但证书报错，核对 A、AAAA、入站端口、CAA、CDN 模式和 Caddy 证书日志。502 通常要从 Caddy 所在网络检查到 New API 的地址和端口。413 要同时检查网关、宿主和客户端请求大小。
- 404 先检查域名、`/v1/v1`、多余 `/muse`、非 JSON 的视频请求和任务号。视频创建缺少 `type` 或 `seconds` 时，确认发到新域名、配置文件已加载，且客户端确实使用 JSON。401 先查站内令牌和分组。
- 若刚写入失败且没有其他编辑，可用 `cat "$BACKUP/Caddyfile" > "$F"` 在原文件恢复，然后重新校验、按原方法加载。若已出现其他变更，只移除新增的站点块，保留后续修改。再次确认原站状态、目录和历史任务。
- 正常下线先通知客户切回原站并保留任务号，等待需要兼容首包的客户端迁移。移除站点块、校验并热加载，最后仅撤销这条专用 DNS。不要删除原插件、密钥或渠道。
