# 复测说明

所有测试只用合成输入。`samples` 是通过测试画面和合成声音生成的 4 秒 H.264/AAC 视频、PNG 和 WAV，不能用于证明生成质量。测试脚本不读取生产凭据。不要把真实 Key 放进此目录。

## 1. 离线插件检查

准备独立、未修改的 [New API rc.47 源码](https://github.com/QuantumNous/new-api/tree/v1.0.0-rc.47) 或 [New API rc.53 源码](https://github.com/QuantumNous/new-api/tree/v1.0.0-rc.53) 及其要求的 Go 环境、Python 3。将 `NEW_API_SOURCE` 指向该检出目录。执行 `sh scripts/check.sh`。第一次构建可能拉取 Go 依赖。测试工具在临时目录构建，结束后清除，脚本前后确认原版工作树无修改。

- [verify.go](verify.go) 是本项目的测试入口，引用原版运行时，仓库不包含宿主源码。
- `fixture.json` 覆盖 125 个视频和任务钩子用例。`catalog_cases.py` 生成 151 个目录、目标校验、错误、凭据隔离、搜索与图片用例，生成物为 `catalog-fixture.json`。
- [usage_cases.py](usage_cases.py) 另生成 39 个用量优先级、独立回退、非法输入、状态及响应白名单用例。本版[离线和隔离摘要](evidence/usage-210.txt)按宿主分段。
- [离线结果](evidence/offline.txt) 记录 2.0.2。2.0.3 的双版本结果见[兼容性验证](../docs/history/22-原版rc47兼容修复.md)。

脚本按原版提交核对实际加载到的字段。rc.47 必须只有视频任务，运行 125＋39＋58 共 222 项。rc.53 需要另有三项元数据和 7 条转发规则，额外再测 151 项，共 373 项。用户端无需安装 Go。

## 2. 原版 Docker 端到端

rc.47 在干净测试副本运行 `sh tests/run-isolated.sh rc47`。使用独立镜像摘要和受限网络，复现旧宿主的固定目录、原生测试按钮限制以及实际检查接口。视频回归还验证了需信任申报的上传请求在该版本被拦截。rc.53 使用不带参数的常规流程。两次运行之间清理独立测试栈，不能复用旧数据库。

需要 Linux、Docker Compose、OpenSSL、Python 3 和 requests。用全新临时副本，准备空闲的 `172.29.83.0/24` 及在此环境可用的镜像。不要在已有生产编排目录运行。Compose 私有网络隔绝公网，模拟器在其内部使用官方域名别名和一次性自签证书。宿主测试客户端直连该测试网段。没有发布端口，不使用正式域名解析或正式数据库。

在临时副本根目录执行 `sh tests/run-isolated.sh`。`qa.py` 先确认网关只加入内部网络，没有对外端口，再初始化模拟站点、临时管理员、令牌和价格。`catalog_e2e.py` 从后台建立模拟渠道，验证目录、测试、个人令牌限制和逐模型余额。`voice_boundary.py` 在隔离库刻意添加并定价两个不支持型号，断言无调用和无扣费，恢复十个型号。`integration.py` 验证视频、文件、失败退款、续写及下载。见[筛选后的结果](evidence/isolated.txt)。

两个主场景均在 `integration.py` 后运行 [usage_e2e.py](usage_e2e.py)。模拟器短暂保持任务处理中，在 0.8、1、1.2 倍下各提交八笔。复查预扣后将倍率调回 1，再释放任务，验证结算快照。按任务 ID 核对 `/api/log/token` 的逐项消费、补扣和退款，核对任务、用户、令牌和渠道总数。每版净额度 5760000。[各场景输入和预期](../docs/history/25-官方用量与倍率结算.md)。此脚本会改变模拟站的分组，限本节的临时测试环境使用。

测试会在临时副本根目录创建环境文件、一次性凭据、证书和测试数据。成功或中途退出后先确认 `docker compose ls` 所示项目及目录为本次的 `newapi-meta-qa`，再在该副本执行 `docker compose -p newapi-meta-qa down -v`。只删除该模拟项目的临时副本。它与线上安装无关。

`https_cases.py` 增加 58 个钩子用例。`https_e2e.py` 在普通和 rc47 模式验证 10 笔外链任务。包括旧申报不影响预扣、单次合计预扣、签名保真、混合输入、额度不足、两种创建和查询、迟到及非法用量、重查次数、退款和补扣、鉴权下载、跨用户拒绝及重复查询。隔离中用上游输出 5 秒而申请 4 秒构造补扣，缺项与非法用量各产生一条核账记录。

## 3. 升级演练

另取一份空白副本，用 `git show v2.0.5:plugin.js > previous.js` 准备旧版本兼容样本。若另有原 1.4.0 交付物，可放置 `legacy-seed.js`，用于从旧版本建立历史停用渠道。两者都校验摘要。当前仓库不携带旧执行分支。前一个测试项目清理完毕后执行 `sh tests/run-isolated.sh upgrade`。

`upgrade.py` 在隔离宿主准备旧版渠道，测试来回激活。`endpoints.py` 测新建预览与已保存目录。`legacy.py` 在旧版生成合成任务，切换正式版后验证同用户下载、跨用户拒绝与续写。此前在 rc.53 验证了 2.0.5 与 2.1.0 间的来回激活，详见[历史记录](evidence/usage-210.txt)。主场景、兼容、升级、计费使用独立空白副本，各自释放容器、网络和卷。离线和主场景无需旧插件。

## 4. 按官方价验证模拟账本

按第 2 节准备另一份隔离副本，包含 `examples/prices-usd.json`。执行 `sh tests/run-isolated.sh pricing`。在测试站通过原生价格接口分别保存十个型号和工具价，检查实际生效值，模拟触发缓存、长上下文、搜索事件、图像数量、Responses 图片工具和单图分割。本版输出见 [usage-210.txt](evidence/usage-210.txt) 的 rc.53 价格段。视频由第 2 节实测。回归检查空图片 422、零扣费及 Image 2 的完成事件，搜索覆盖多条查询、打开网页和流式终态去重。测试结束后同样清理该临时项目。

## 按脱敏实测样本复算

在根目录执行 `python3 -B tests/verify_receipts.py`。从 [live-210.csv](evidence/live-210.csv) 和 [live-205.csv](evidence/live-205.csv) 逐笔复算实际验收请求，倍率 1，标准价，每美元 500000 额度，每笔单独取整。脚本只读公开样本，不接触密钥、线上服务器或日志系统。文件中的 `search_actions` 是全部已完成搜索工具动作数，`search_queries` 为实际查询数。`stream=1` 表示客户端以 SSE 调用，Image 2 使用完成事件兼容方式。视频是异步任务。外链两笔的实扣已减退款。实际验收过程和边界见[第 27 章](../docs/history/27-HTTPS外链视频与结算验收.md)和[第 26 章](../docs/history/26-九模型实测与搜索计费修复.md)。

## 离线配置页

在根目录运行 `node tests/pricing-page.cjs`。测试使用 Node 内置模块执行页面脚本，核对内嵌单价和 `examples/prices-usd.json`、型号选择、文本试算、视频倍率按钮、带小数的输入时长与异常输入。该测试无需浏览器，也不检查页面渲染。

## Docker IPv6 工具

在仓库根目录运行以下离线检查。测试使用标准库和伪造地址，不发请求、不需要 root，也不会启动 Docker。

```sh
python3 -B -m unittest discover -s tests -p 'test_ipv6*.py'
shellcheck deploy/*.sh
```

[部署说明](../docs/ipv6.md)和[集成验证记录](../docs/history/20-IPv6工具与正式站验收.md)列出真实 Linux 环境的复现步骤。容器重建、卸载和失败注入只在临时实例中执行。

## 代理策略和链路

`python3 -B -m unittest discover -s tests -p 'test_*.py'` 运行 16 个本机 IPv6 工具用例和 16 个代理策略用例和 3 个客户端用例。另运行 `shellcheck deploy/*.sh deploy/proxy/*.sh`。测试本身不会连接服务器。真实 Linux 检查、原五个出口和断线测试见[第 21 章](../docs/history/21-专用代理与实际出口验收.md)。任意来源和单一来源互转、重复执行和防火墙失败恢复在本地模拟，线上多来源与身份校验见[第 24 章](../docs/history/24-代理来源策略与验证.md)。

## 可选的 Caddy 入口测试

在仓库根目录使用 Node.js 22 和 Caddy 2 运行。验证版本为 Caddy 2.11.9。如果 Caddy 不在 PATH 中，可通过 `CADDY_BIN` 传入可执行文件的绝对路径。无需 npm 依赖、管理员权限、Docker 或线上令牌。

```sh
node tests/caddy-compatibility.mjs
```

脚本读取[站点模板](../deploy/compatibility/caddy/Caddyfile.example)、实际 `plugin.js`、三份示例 JSON 和合成样片。使用临时目录和回环端口，关闭该测试进程的管理接口与自动 HTTPS。无需更改正在运行的 Caddy。测试检查直接前缀下载有一次同源 307，Caddy 下的文生、编辑和续写没有跳转。还会检查创建字段、请求正文、查询字符串、鉴权转发、非视频路径和提交次数。正常结束或断言失败都会关闭测试进程并清理临时目录。

后端用合成状态代替数据库、鉴权服务和 Meta。这个测试不覆盖 TLS、实际 SDK、生产路由和真实扣费。参见[结果与限制](../docs/history/28-标准视频路径兼容验证.md)。

现行模板还会检查受限路径、非 JSON 视频创建、伪造来源头处理、授权下载和宿主生成的绝对 `data.url`。配置生成器可运行 `python3 -B tests/test_render_caddy.py` 离线测试。脚本只渲染站点文本，不连接服务器。

[公网验收](../docs/history/29-Caddy九模型实测.md)另使用 Mac 官方示例完成。`python3 -B tests/verify_receipts.py` 会一并复算[专用域名的九条明细](evidence/live-caddy-210.csv)，不会向上游提交请求。

## 按域名返回下载地址

2.2.0 复用通用插件。运行 `cd resources && go test ./... && go vet ./...`，再用 [HTTPS 脚本](resources_smoke.py)核验已有站点。额外的隔离测试和部署记录见[第 31 章](../docs/history/31-通用插件与资源服务.md)。

## 资源容器与隔离验证

- 在项目根目录执行 `docker build -t local/newapi-meta-resources:2.2.0 resources`。Go 目录还可执行 `go test -race ./...`。部署前用 `docker compose -f deploy/resources/compose.yaml config -q` 和 `caddy adapt --config deploy/resources/Caddyfile.example --adapter caddyfile --validate` 检查模板。
- [resources_smoke.py](resources_smoke.py) 仅限自己运营的可信 HTTPS 站点，脚本会向指定的两个域名发送测试令牌。通过环境注入 `NEW_API_TOKEN`，执行 `python3 tests/resources_smoke.py gateway.example.com meta.example.com`。上传本项目自带样片、下载和删除自有临时文件，读取旧任务，不建生成任务。
- [resource_isolation.py](resource_isolation.py) 只对一次性本机隔离站使用。它会在测试库中临时创建项目授权并修改刚上传文件的过期时间。准备原版 rc.53、已定价的 Meta 测试渠道、PostgreSQL 16 和本项目的模拟端点。按[部署文档](../docs/resources.md)应用 schema，Caddy 以同一个回环 HTTP 端口服务示例中的两个域名。设 `QA_CADDY_PORT`、`QA_POSTGRES`，数据库容器名须以 `meta-resources-qa-` 开头，数据库与用户均为 `muse`。把 1 号用户两枚测试令牌放入 `QA_OWNER`、`QA_ROTATED`，2 号用户令牌放入 `QA_OTHER`，均可读视频模型。1 号用户至少有两条已完成任务。在测试期间不要有其他任务。执行 `python3 tests/resource_isolation.py`。
- 仅当测试网关容器 `meta-resources-qa-api` 将 `api.meta.ai` 显式绑定到 `meta-resources-qa-upstream` 的 `tests/simulator.py`、使用专用测试证书和假密钥时，再设置 `QA_VIDEO=simulator`。确认测试两域名指向同一个隔离网关。沿用每秒 0.08 美元、倍率 1、每美元 500000 额度。脚本会验证 `previous_video` 和 `reference_videos` 的 320000 预扣，及 260000 和 420000 终态。不要让这个模式连接可计费站点。
