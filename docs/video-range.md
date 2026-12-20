# 视频下载、断点续传和在线播放

适用于运行新版 Meta Resources 的[完整版](full-install.md)。主站和兼容站都用同一个路径 `/v1/videos/{task_id}/content`。已有的成功任务只要还可下载，就能使用。无需再提交生成任务，也无需更换 Key。

| 方案 | 站长要做什么 | 客户获得的能力 |
| --- | --- | --- |
| 基础版 | 原版 New API 加插件 | 下载能力取决于上游是否返回分段 |
| 兼容版 | 再加 Caddy 入口 | 新域名可以下载，仍取决于上游的分段响应 |
| 完整版 | 在已有完整版更新资源服务 | 两个入口都能对常规已知长度成片补齐单段读取。支持中断后续传和带鉴权的播放拖动 |

## 用现有任务继续下载

以下示例在仓库根目录用 Bash 运行。准备 Python 3 和可读取这条任务的站内令牌。把域名和任务号换成自己的值。域名使用主站或兼容站根地址。站内 Key 只发给自己的可信站点。

```bash
export NEW_API_BASE_URL='https://meta.example.com'
read -r -s -p '请输入站内 Key ' NEW_API_TOKEN
echo
export NEW_API_TOKEN
TASK='task_示例'
python3 scripts/muse.py get --id "$TASK" --out result.mp4
```

上面的下载中断后，保留已经下载的 `result.mp4`。同一个终端里，使用同一任务号和文件名执行下面这行。新开终端请先重新设置域名、任务号和 Key。

```bash
python3 scripts/muse.py get --id "$TASK" --out result.mp4 --resume
```

- 仅 `get` 可以带 `--resume`。它查询已有任务，绝不会重新创建视频。若第一次下载还没写出文件，用第一条 `get` 命令。
- 脚本核对 `206`、范围、总长度和本地末尾最多 64 KiB 的重叠内容，确认后才续写。同一文件已经完整时不会重复追加。重叠检查无法发现更早位置的损坏，请始终选用同一任务的文件。
- 遇到整片 `200`、错误范围或内容不匹配，保留已有文件，换新文件名重新下载并比对。结束后执行 `unset NEW_API_TOKEN`。

## 给播放器开发者

主站与兼容站的标准下载路径都接受 `GET` 和 `HEAD`。每段都需携带 `Authorization: Bearer <站内令牌>`。用能为媒体请求设置认证头的客户端，或者由自己的应用后端在校验用户和任务归属后代理。浏览器裸 `<video src>` 不能直接设置自定义 Authorization 头。**不要把 Key 放进链接、HTML 或公开脚本。**

后端中转也要流式转发 `Range`、`If-Range` 和响应状态码，保留 `Content-Range`、`Content-Length`、`Content-Type`、`Accept-Ranges` 及私有缓存策略。每次拖动都应按新的偏移读取。避免先把整片读成 Blob 再交给播放器。播放器实际定位速度还受 MP4 关键帧、网络和上游响应时间影响。

| 请求 | 预期行为 |
| --- | --- |
| `HEAD` | 常规视频返回 `200`、文件长度和 `Accept-Ranges: bytes`，无响应体 |
| `GET` 不带范围 | `200`，完整视频 |
| `Range: bytes=64-191` | 视频足够长时返回 `206` 和 128 字节，首尾均计入 |
| `Range: bytes=524288-` | 从偏移量 524288 到文件末尾 |
| `Range: bytes=-128` | 最后 128 字节。短文件返回可用的全部字节 |
| 起点已超过最后一个字节 | 本地补齐时返回 `416` 和 `Content-Range: bytes */总长度` |
| `If-Range` 提供的强 ETag 或日期与当前版本不匹配，或服务无法验证 | 返回完整响应，客户端应重新下载，不能追加 |
| 单个请求要求多个分段或使用其他范围单位 | 忽略范围，按普通请求返回完整内容。请每次请求一个范围 |

使用[HTTP Range 语义](https://www.rfc-editor.org/rfc/rfc9110.html#section-14.2)和 [If-Range 条件](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.5)。接收方只有在确认 `206` 且返回的字节范围与已有文件吻合后才能拼接。跨域网页还要处理自己的 CORS 和凭证策略。

## 站长升级和自检

沿用原版 rc.53、已有的同一份 `plugin.js` 2.3.1、官方 Caddy 和 Meta Resources。无需增加容器、数据库表或修改原版源码。只上传 JS 不会更新资源服务。在已有一键管理目录按[升级手册](full-install.md#升级)操作。先备份原版站点，另用 `./meta backup` 保存配套资源。

```bash
cd /opt/newapi-plugin-meta
sudo git pull --ff-only origin main
sudo ./meta upgrade
sudo ./meta check
```

更新后用仍在有效期内的旧任务试读。在第一节的终端环境中分别对主站和兼容站执行。不要使用 `curl -L` 追随任意外部地址。

```bash
printf 'Authorization: Bearer %s\n' "$NEW_API_TOKEN" |
  curl -fsS -H @- --range 64-191 -D - -o /dev/null \
  "$NEW_API_BASE_URL/v1/videos/$TASK/content"
```

检查状态为 `206`、`Content-Length: 128` 和 `Content-Range: bytes 64-191/总长度`。若任一入口仍返回 `200`，先看外层 Nginx、Caddy 或 CDN 是否保留 Range 和 206，再检查两个入口的该路径是否都经过新版 Resources。不要公开缓存私有下载。遇到 `401` 请检查 Key，`404` 请核对账号、隔离模式和任务归属，`410` 请检查上游内容是否过期。

## 实现范围

[下载代码](../resources/video_range.go)只在确认任务属于 Meta、核验站内权限及任务所有者后运行。它沿用原版任务下载接口。没有共享成片缓存，不把成片持久化到资源库，不延长上游保存期限。其他厂商的下载保留原有行为。

原生返回 `206` 时保留该段。返回 `200`、类型为 MP4 或二进制且无压缩时，按需丢弃前面的字节并限制传给客户端的长度。已知总长时无需完整缓冲。**客户端收到的分段流量和服务器到上游的流量可能不同**，向后跳转仍可能需要从头读取到目标位置。没有长度的整片响应只在需要分段时短暂缓冲，每条最多 32 MiB 外加 1 字节探测值，同时最多两条。超过上限或缓冲位已占用时保留整片 `200`。未知编码或非视频响应不做切片。

短区间发送完就会关闭后端未读完的整片连接。这时原版容器可能记录 `context canceled`。用响应中的请求编号对照公网状态和实际字节数。如果 206 的范围与内容都正确，下载已成功。若字节数不足或解码报错，请检查网络和上游状态，再从正确的偏移续传。

[双域检查与浏览器复测](../tests/README.md#已有视频的断点续传和浏览器拖动)
