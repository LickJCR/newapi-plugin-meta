# 最小请求示例

先在客户端安全地提供 `NEW_API_BASE_URL`（站点 HTTPS 根地址，不含 `/v1`）和 `NEW_API_TOKEN`（站内令牌）。示例不需要 Meta 官方 Key。以下第一条仅查本站模型。

```sh
curl -fsS "$NEW_API_BASE_URL/v1/models" -H "Authorization: Bearer $NEW_API_TOKEN"
```

接入现成的官方视频程序时，先按[它的 URL 拼接方式](../docs/official-api-compatibility.md#客户端怎么填)选前缀。下面命令直接调用普通网关根地址。需要一份客户可选型号清单时，使用[九个正式站已验收型号](models-9.txt)，并按当前渠道实际权限删减。

下表均为**可能收费**的业务请求。文件中的素材链接与任务 ID 是占位符，提交前请替换为自己有权使用的内容。参考图片需要公开可读 HTTPS 或合规的内联图片。

| 示例文件 | POST 路径 |
|---|---|
| [chat.json](chat.json) | `/v1/chat/completions` |
| [messages.json](messages.json) | `/v1/messages` |
| [responses.json](responses.json) | `/v1/responses` |
| [image.json](image.json) | `/v1/images/generations` |
| [edit-image.json](edit-image.json) | `/v1/images/edits` |
| [sam.json](sam.json) | `/v1/responses`，用 SSE 读取 |
| [video.json](video.json) | `/v1/videos`，4 秒竖屏 |
| [reference.json](reference.json) | `/v1/videos`，参考图 |
| [extend.json](extend.json) | `/v1/videos`，用旧任务续写 |
| [video-https-edit.json](video-https-edit.json) | `/v1/videos`，用 HTTPS 视频编辑 |
| [video-https-extend.json](video-https-extend.json) | `/muse/v1/videos`，用 HTTPS 视频续写 |

外链两份 JSON 都能发往以上任一创建路径。一次请求只选一个路径，保留站内任务号。外链整单合计按 30 秒输入预扣，再加申请的输出时长，详见[请求与权限](../docs/usage.md#https-视频编辑和续写)。[video-reconcile.sql](video-reconcile.sql) 供站点运维在 PostgreSQL 只读查询被标记的异常任务，勿作为客户端请求或迁移脚本。

在仓库根目录执行视频示例。先取得 `id`，再查询，完成后下载。勿重复提交。

```sh
curl -fsS "$NEW_API_BASE_URL/v1/videos" -H "Authorization: Bearer $NEW_API_TOKEN" -H "Content-Type: application/json" --data-binary @examples/video.json
curl -fsS "$NEW_API_BASE_URL/v1/videos/$TASK_ID" -H "Authorization: Bearer $NEW_API_TOKEN"
curl -fsS "$NEW_API_BASE_URL/v1/videos/$TASK_ID/content" -H "Authorization: Bearer $NEW_API_TOKEN" -o result.mp4
```

可选的 [Python 视频客户端](../scripts/muse.py) 使用相同环境变量。`python3 scripts/muse.py --help` 显示参数。`check` 请求视频辅助接口，`create` 发起可能收费的任务，`get --id` 续查下载。

## 原价与手工配置

[pricing.html](pricing.html) 下载到本地后用浏览器打开，可复制渠道型号、模型价格表达式和工具 JSON，并试算文本价格。[prices-usd.json](prices-usd.json) 为字段参考。[models.txt](models.txt) 列出十个适配型号，不代表当前官方 Key 已授权。实际设置和限制见[计费说明](../docs/billing.md)。
