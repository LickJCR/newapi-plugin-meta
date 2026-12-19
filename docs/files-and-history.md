# 客户端文件和视频历史

使用管理员提供的 **Meta 兼容域名** 和站内令牌。需要站长已启用[资源服务](resources.md)，并为令牌开放 `muse-video-2.0`。主站 `/v1/files` 和原有 `/muse/v1/files` 没有改成新的文件库。一次操作内请保持入口和账户一致。

## 首次访问

2.3.1 的新 Key 在主站后台首次查看、复制或批量复制时自动登记。旧 Key 有可确认的原版令牌记录时，直接访问即可。若返回 HTTP 428 和 `key_binding_required`，请在主站重新载入令牌列表，查看或复制这把 Key 一次，让浏览器向主站请求完整密钥。无需创建新 Key，也不必先生成视频。已缓存的显示内容不会产生新的网络请求。切勿把 Key 发给客服。

绑定只确认归属。每次访问仍由原版核验 Key 和模型权限。文件或视频不属于当前账号或当前 Key 时会返回 404。收到 429 先等待再试。创建请求出现超时，先查询视频历史，避免重复生成。

## 上传与复用

下面使用 Bash、curl 和 jq。请先通过可信方式设置 `NEW_API_TOKEN`，不要在客户端分发 Meta Key。示例将认证头从标准输入传给 curl，只对可信的兼容域名发送令牌。

```bash
BASE=https://meta.example.com/v1
meta_request() {
  printf 'Authorization: Bearer %s\n' "$NEW_API_TOKEN" |
    curl --fail-with-body --silent --show-error -H @- "$@"
}
upload=$(meta_request "$BASE/files" -F purpose=user_data -F file=@clip.mp4 \
  -F 'expires_after[anchor]=created_at' -F 'expires_after[seconds]=3600')
file_id=$(printf '%s' "$upload" | jq -er '.id')
meta_request "$BASE/files?purpose=user_data&limit=10&order=desc"
meta_request "$BASE/files/$file_id"
meta_request "$BASE/files/$file_id/content" -o copy.mp4
```

文件 ID 形如 `file-` 加数字，仅在本站有效。上传使用 multipart。省略过期策略时默认不过期，显式设置为 3600 到 2592000 秒。支持按 `after` 传上一页的 `last_id`，每页 1 到 10000 条。`GET /files/{id}/content` 支持 Range。删除命令见下文。

**接下来的两个示例会生成视频并计费。** 使用符合模型规则的 MP4，续写比例与原片一致。使用图像和音频时分别在 `reference_images` 和 `reference_audios` 中放置同样结构的对象。

```bash
body=$(jq -nc --arg f "$file_id" '{model:"muse-video-2.0",prompt:"@Video1 Make the scene warmer",duration:4,reference_videos:[{file_id:$f}]}')
meta_request "$BASE/videos" -H 'Content-Type: application/json' --data "$body"
body=$(jq -nc --arg f "$file_id" '{model:"muse-video-2.0",prompt:"Continue the slow camera movement",duration:4,ratio:"16:9",previous_video:{file_id:$f}}')
meta_request "$BASE/videos" -H 'Content-Type: application/json' --data "$body"
```

资源服务逐个核验权限、类型、大小和到期时间，转换成同一请求内的媒体输入，由插件验证、测量视频并提交给 New API。不会把本站文件 ID 交给共享上游。有效的内联 MP4 按插件能核实的输入时长预扣，HTTPS 外部视频仍按最大 30 秒输入预扣。成功后按插件的实际用量逻辑结算。详见[视频计费](billing.md#视频)。只上传、读历史、下载和删除不会创建生成任务，站长仍承担存储及带宽成本。

```bash
meta_request "$BASE/videos?limit=20&order=desc"
meta_request "$BASE/files/$file_id" --request DELETE
```

## 默认个人空间与授权的项目

- `GET /v1/videos` 默认每页 20 条，可选 1 到 100。`order` 可以是 `desc` 或 `asc`。下一页保留相同排序并带 `cursor`。`has_more=false` 时停止。翻页使用本站任务入库次序。个人列表包含归属明确的本站 Meta 视频任务，每个视频由 New API 和插件验证、渲染。若单条读取失败，分页可能失败，不会以别人的任务补位。
- 默认同账号的多枚有效令牌共享个人空间。站长可在主站 `/meta-admin/users` 按用户选择密钥级。此时只能读取、下载、删除和引用当前令牌创建的文件，只能读取和复用当前令牌创建的视频。旧资源缺少令牌证据时隐藏。更换模式保留数据，恢复账号级会重新共享。仅更换分组、令牌名称、`safety_identifier` 或传入用户头不能实现隔离。
- 密钥级下暂停项目共享。账号级下项目管理员按[项目授权](resources.md#项目授权)明确配置成员和资源后，对列表、文件读取和复用添加 `X-Meta-Project: team_a`。用户头只选择范围。非成员或未授权资源返回 404。只读成员能看文件描述和视频摘要，获得 `can_reuse` 后还可下载、引用共享文件。文件创建和删除只能在个人空间进行。视频摘要不含提示词、下载链接和上游编号。项目不授予跨账号的视频详情、下载、编辑或续写权。
- `DELETE /v1/files/{id}` 仅删除自己在该服务上传的文件。再次获取内容、引用或删除返回 404。上游已经收到的生成输入、历史视频、已下载的副本和备份不随之删除。

## 与 Meta 官方的区别

参考 [Files API](https://dev.meta.ai/docs/api-reference/files)、[文件字段](https://dev.meta.ai/docs/api-reference/files/schemas)、[视频输入字段](https://dev.meta.ai/docs/api-reference/videos/schemas)和[视频列表](https://dev.meta.ai/docs/api-reference/videos/list-videos)。本版实现视频素材所需的子集。

| 范围 | 本版行为 |
|---|---|
| 文件存储 | 资源容器的独立 SQLite 卷内持久化，未同步到官方项目。不会导入、列举或删除 Meta 项目原有文件 |
| 上传 | 只收 `purpose=user_data`，支持识别 PNG、JPEG、WebP、GIF、MP4、部分 MOV、MP3、WAV、Ogg 和 FLAC。识别文件头不代表模型一定接受编解码或时长，优先使用标准 MP4。上限见[服务配置](resources.md) |
| 引用 | 兼容域名的 JSON 视频输入。未提供 Batch、任意文档、Responses 或图片编辑的远程文件工作区。旧的插件任务文件 ID 与新 ID 不互换 |
| 历史 | 本站个人任务或显式授权的项目摘要。不会代理整个 Meta 项目，也不接受上游原始视频编号。渠道删除或取消绑定、原任务被清除会影响可见性 |
| 多 Key | 文件由本站账户持有，不需要逐个试探上游 Key。新任务仍走原渠道调度，已有任务仍受原来源和原密钥的约束。轮换前保留在途任务所需凭据 |
