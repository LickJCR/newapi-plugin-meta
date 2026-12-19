# 让视频的 data.url 跟随查询域名

**2.1.0 加 Caddy** 已能让客户在标准的 `/v1/videos` 路径使用增强创建、查询和授权下载。**2.1.1 站点版**进一步为两个入口分别返回完整下载地址。只影响本插件已完成视频的 `data.url`，不改上传、生成、预扣、退款和用户归属。

## 看懂区别

假设原站是 `gateway.example.com`，专用域名是 `meta-api.example.com`。对同一条完成的任务，站点版应按**本次查询**返回不同网址。

| 客户发起 GET 查询的地址 | 成功响应中的 `data.url` |
|---|---|
| `https://gateway.example.com/v1/videos/task_ABC` | `https://gateway.example.com/v1/videos/task_ABC/content` |
| `https://gateway.example.com/muse/v1/videos/task_ABC` | `https://gateway.example.com/v1/videos/task_ABC/content` |
| `https://meta-api.example.com/v1/videos/task_ABC` | `https://meta-api.example.com/v1/videos/task_ABC/content` |

站内 ID 不变，视频不用重新生成。下载始终使用标准 `/v1/videos/{id}/content`，带站内 Bearer 令牌。仅凭链接不能下载。排队、生成中和失败状态不增加下载链接。图片和文本不走此逻辑。

## 应该上传哪个文件

- **通用版**是仓库根目录的 `plugin.js`。不预设任何客户域名。沿用 2.1.0 的行为，普通查询可以返回相对路径，增强查询可以从宿主公开站点取得绝对地址。SDK 自行用当前 Base URL 拼下载路径时，原配置仍然适用。
- **站点版**用下方脚本离线生成，上传生成的 `out/plugin.js`。适合程序直接使用 `data.url`，希望下载也固定在本次调用域名的客户。两个站点对应同一个实例，只装这一个文件。不能把甲站生成的文件装到乙站。
- 完整双入口方案按原版 rc.53 验证。rc.47 视频模式已做原版运行时检查，旧宿主可能不传查询请求头，缺少入口信息时回到通用站。不要在 rc.47 承诺完整的双域名识别。

## 站长操作

1. 先按 [Docker Caddy 教程](caddy-docker.md) 确认两个 HTTPS 域名都可用，兼容站的 `GET /v1/videos/task_…` 内部转到 `GET /muse/v1/videos/task_…`。已经使用本项目模板的直连站点通常无需再改 Caddy。不要更改 New API 全站的公开地址。
2. 下载并解压 [v2.1.1 项目](https://github.com/LickJCR/newapi-plugin-meta/tree/v2.1.1)。在含 `README.md` 的目录打开终端，用 Python 3 执行下面的命令。第一个参数换成通用站域名，第二个换成兼容域名。两个域名都要由你管理，使用 HTTPS 443 和域名根路径，不填协议、路径、端口、官方地址或 Key。

```sh
python3 -B scripts/configure_downloads.py gateway.example.com meta-api.example.com
```

3. 脚本会打印版本、SHA-256 和输出位置。默认输出 `out/plugin.js`，只写入两个固定的公开主机名与版本标识，不访问网络。已有同名文件时会停止。可用 `-o out/another-site.js` 指定未占用的文件名。不同的域名组合有不同的 `2.1.1+site.…` 后缀，便于保留原版和回退。
4. 进入原站「任务插件 → 已安装 → 上传插件」，选择刚生成的文件。检查显示名 Meta、内部键 `meta-muse-video`、版本和脚本输出一致。保留上一个版本，等在途任务结束后启用并激活新版本。无需重启、复制数据库或重建渠道。站内 Key、官方 Key、代理、分组和价格均维持原状。
5. 使用自己账户的**已完成且尚可下载**的视频任务进行下面的检查。客户无需添加自定义请求头。若以后更换站点域名或升级插件，请从目标版本重新生成站点版，核对后再激活。

## 为什么有两个固定地址

原版 rc.53 的[标准视频渲染器](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/relay/channel/task/jsplugin/adaptor.go#L1031-L1076)不提供请求域名，所以标准入口使用通用站的固定地址。增强查询有[请求上下文](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/middleware/task_plugin.go#L1518-L1532)，可以读取经代理规范化的 `X-Forwarded-Host`。这个头仅用于从两个固定站点中选一个。即便收到其他值，也不会把它拼入链接。未匹配时使用通用站。链接不带上游 ID、签名或 Key。

[直连 Caddy 的默认反代](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy#defaults)会设置该头并忽略非可信客户端传来的同名值。站点前还有 CDN、负载均衡器或配置了可信代理时，应在最后一层按各自虚拟主机覆盖该头，避免透传客户自己提交的值。确保 New API 仅接受可信入口的转发。若需要显式设置，下面一行放在**专用域名自己的** `reverse_proxy` 块内并替换为实际域名。

```caddyfile
header_up X-Forwarded-Host meta-api.example.com
```

不要在通用站套用专用域名的值。若代理没有保留域名，或者将专用站的查询也直接送到标准渲染器，两个入口都会返回通用站网址。无需编辑其他渠道的请求头配置。

## 用一个老任务验证

将受限站内令牌通过安全方式放在本机的 `MODEL_API_KEY` 环境变量中。替换域名和任务号。只发送 GET，不提交新任务。请勿把包含实际提示词或任务号的响应公开。

```sh
TASK_ID='task_ABC'
for api in https://gateway.example.com/v1 https://gateway.example.com/muse/v1 https://meta-api.example.com/v1; do
  printf 'Authorization: Bearer %s\n' "$MODEL_API_KEY" |
    curl -fsS -H @- "$api/videos/$TASK_ID" |
    python3 -c 'import json,sys; j=json.load(sys.stdin); print(j["status"], j.get("data",{}).get("url"))'
done
```

对照首表核对返回的主机名、任务号和路径。使用同一用户的有效授权分别下载两个地址，检查内容一致，无授权时应拒绝。旧任务已过上游保存期时选另一条仍可用的任务。

**回退**时切回原有 2.1.0 或不绑定域名的通用版。保留原 Caddy 规则，客户可继续通过原 Base URL 拼接标准下载路径。回退后 `data.url` 恢复原有规则。参阅[生产验收与测试边界](history/30-下载地址按入口返回.md)。
