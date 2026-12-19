# 从 Meta Resources 2.2 迁移到独立 SQLite

本页的操作只适用于已有文件服务的站点。新装站点直接用[安装步骤](resources.md)。已有 2.3.0 SQLite 的站点参照[原地升级](upgrade.md#从-230-升级资源版)，不要重新执行导入。只升级插件无法把旧文件移动到新容器。

| 需要保留的对象 | 来源和处理 |
|---|---|
| 账号、站内令牌、渠道、上游 Key、价格、余额、账单和原始任务 | 继续由 New API 保管。无需复制到 SQLite |
| 个人文件、原 ID、顺序、原始字节、名称、类型、所有者、到期时间 | 从旧版私有表 `meta_resources.files` 一次性导出。导入时核对字节数和各文件 SHA-256 |
| 原项目成员、可复用标记和分享 | 一并导入 `meta_resources.members` 与 `meta_resources.shares`，保留关联 |
| 视频和插件上传任务归属 | 通过原版管理接口重建索引。无需复制旧视图、读取原版数据库或把官方 Key 放进新容器 |
| 新文件及新任务 | 在两个入口的已认证写请求中记录本站用户 ID、令牌 ID。存储媒体只涉及本站文件，视频仍由原版下载链路提供 |

**必须区分两件事。** 运行时完全不连接 New API 数据库。2.2 的旧文件只保存在自建表中，原版 API 无法列出其二进制内容。可以让数据库管理员在已恢复的离线备份上执行导出，整个过程不接触在线库。只有官方接口且拿不到这三张旧表或导出件时，能重建有证据的任务索引，无法恢复旧文件。

## 1. 准备

1. 给原资源服务设维护窗口，停止上传、分享变更和视频提交。等待任务结束。保留旧版容器配置、镜像、插件、请求处理实例、Caddyfile、完整备份和原始卷。核对原账号和令牌 ID 保持不变。禁止把测试环境的 SQLite 或令牌 ID 覆盖到生产。
2. 同步或恢复一份静止的旧数据。从包含旧私有表的 PostgreSQL 16 备份恢复时，只需导出下列三张表的行。旧视图、指纹函数和原版业务表不参与导出。[原版 2.2 表定义](https://github.com/LickJCR/newapi-plugin-meta/blob/v2.2.0/resources/schema.sql)仅供核对。
3. 在新版本独立目录准备 Compose，保留原目录。不同的 Compose 工程名可避免替换旧容器，注意端口、网络别名和套接字不能冲突。预留原始文件大小、约 1.34 倍的导出文件和 SQLite 事务日志所需空间。默认文件上限是 16 MiB，导入工具支持单行最大 72 MiB，足够迁移原服务最高 50 MiB 的文件。

## 2. 只读导出

在项目根目录用已配置的本地 PostgreSQL 客户端执行。示例中的连接服务指向离线恢复库，使用只可读取这三张表的角色。输出文件必须保存在权限受控、未纳入 Git 的目录。禁止把它粘贴到聊天或工单。

```sh
set -eu
umask 077
EXPORT_DIR=$(mktemp -d)
export PGSERVICE=restored_resource_snapshot
psql -XqAt -v ON_ERROR_STOP=1 -f scripts/export-legacy.sql > "$EXPORT_DIR/old.ndjson"
sha256sum "$EXPORT_DIR/old.ndjson" > "$EXPORT_DIR/old.sha256"
sha256sum -c "$EXPORT_DIR/old.sha256"
```

[导出脚本](../scripts/export-legacy.sql)在一个可重复读、只读的事务中执行。若离线库在 Docker 中，可将上面的 psql 行替换为以下命令，示例变量由管理员在本机设置。保持头记录、尾记录和换行，勿用表格软件中转。

```sh
docker exec -i "$PG_CONTAINER" psql -XqAt -U "$PG_USER" -d "$PG_DATABASE" -v ON_ERROR_STOP=1 \
  < scripts/export-legacy.sql > "$EXPORT_DIR/old.ndjson"
```

## 3. 原子导入

按[资源部署](resources.md)准备好网络和目录。从项目根目录以 root 执行，先不要开放流量。新建数据文件只运行一次。

```sh
sh scripts/init-resources.sh
cd deploy/resources
docker compose run --rm --no-deps -T meta-resources import < "$EXPORT_DIR/old.ndjson"
docker compose run --rm --no-deps -T meta-resources verify
```

核对 `files`、`bytes`、`members`、`shares` 与导出第一行清单相等。缺尾、字节数不符、哈希错误、主键冲突和外键错误都将回滚，不会保留半份导入结果。成功后拒绝重复导入或向已有文件、项目的库合并。若失败先排查原始导出，不要重置原目录。过期时间原样保留，服务启动后会按原期限清理过期文件。旧文件缺创建令牌证明，`files_without_key` 应等于导入文件数。

## 4. 核对历史并切换

1. 暂时只允许站长、测试账号访问新入口。激活 2.3.1 通用插件，按[完整模板](../deploy/resources/Caddyfile.example)覆盖所有入口的资源路径，移除旧的直连回退。执行 `docker compose up -d --no-build`。在主站登录站长账号，进入 `/meta-admin/users` 并点击「同步渠道与历史」。
2. 命令行替代方式为在服务器上将短期管理凭据经标准输入送入 `docker compose exec -T meta-resources /meta-resources sync`。使用受保护的管道，禁止把凭据写进参数、Compose、镜像、SQL、日志或项目文件。操作完成后资源服务无需保留管理凭据。
3. 同步分页读取 `/api/channel/`、`/api/task?platform=meta-muse-video` 和 `/api/log/`。仅在消费记录的请求号、站内任务号、用户、模型、渠道、消费类型及正数令牌 ID 一致时补齐创建 Key。没有日志、记录冲突或缺证据时只保留账号归属。已验证的所有者不会被后来的读取或同步覆盖。接口失败或翻页期间任务集变化时整次不写入，低峰时重试。大量旧任务会受原版接口限流和会话有效期影响。
4. 再运行 `docker compose exec -T meta-resources /meta-resources verify`。核对任务总数、未确认创建 Key 的数量和样本。仅计视频与插件上传，排除纯检查任务。站长先设置需要密钥级的账号，默认账号级。旧记录不会自动分给首个读取者。测试两个账号、同账号两把 Key、项目授权、旧文件下载及旧任务下载，核对原价格和余额后再开放。
5. 新旧服务不能同时对客写入。SQLite 和配对的 `meta.db.binding-key` 需要一起独立备份，不能仅依赖 New API 原数据库备份。原库及旧私有表保留作回退证据，本项目没有任何线上删表步骤。

## 回退

切换前演练可直接回到旧的插件、资源镜像、入口配置和原有实例列表。保留新库。切换后已有新写入时，2.2 无法读取新 SQLite，也没有逐令牌权限。先关闭对客资源入口并备份整个新目录，核对新增文件和账号策略。优先修复 2.3 并恢复同一 SQLite。没有安全迁回新增数据和等效权限前，不要将密钥级账号降为账号级对外服务。原版任务和账单无需整库回滚。
