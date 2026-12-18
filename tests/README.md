# 复测说明

所有测试只用合成输入。`samples` 是通过测试画面和合成声音生成的 4 秒 H.264/AAC 视频、PNG 和 WAV，不能用于证明生成质量。测试脚本不读取生产凭据。不要把真实 Key 放进此目录。

## 1. 离线插件检查

准备独立、未修改的 [New API rc.53 源码](https://github.com/QuantumNous/new-api/tree/v1.0.0-rc.53) 及其要求的 Go 环境、Python 3。将 `NEW_API_SOURCE` 指向该检出目录。执行 `sh scripts/check.sh`。第一次构建可能拉取 Go 依赖。测试工具在临时目录构建，结束后清除，脚本前后确认原版工作树无修改。

- [verify.go](verify.go) 是本项目的测试入口，引用原版运行时，仓库不包含宿主源码。
- `fixture.json` 覆盖 125 个视频和任务钩子用例。`catalog_cases.py` 生成 100 个目录、目标校验、错误与凭据隔离用例，生成物为 `catalog-fixture.json`。
- [离线结果](evidence/offline.txt) 对应发布脚本的 SHA-256。

## 2. 原版 Docker 端到端

需要 Linux、Docker Compose、OpenSSL、Python 3 和 requests。用全新临时副本，准备空闲的 `172.29.83.0/24` 及在此环境可用的镜像。不要在已有生产编排目录运行。Compose 私有网络隔绝公网，模拟器在其内部使用官方域名别名和一次性自签证书。宿主测试客户端直连该测试网段。没有发布端口，不使用正式域名解析或正式数据库。

在临时副本根目录执行 `sh tests/run-isolated.sh`。`qa.py` 先确认网关只加入内部网络，没有对外端口，再初始化模拟站点、临时管理员、令牌和价格。`catalog_e2e.py` 从后台建立模拟渠道，验证目录、测试、个人令牌限制和逐模型余额。`voice_boundary.py` 在隔离库刻意添加并定价两个不支持型号，断言无调用和无扣费，恢复十个型号。`integration.py` 验证视频、文件、失败退款、续写及下载。见[筛选后的结果](evidence/isolated.txt)。

测试会在临时副本根目录创建环境文件、一次性凭据、证书和测试数据。成功或中途退出后先确认 `docker compose ls` 所示项目及目录为本次的 `newapi-meta-qa`，再在该副本执行 `docker compose -p newapi-meta-qa down -v`。只删除该模拟项目的临时副本。它与线上安装无关。

## 3. 升级演练

另取一份空白副本，放入留存的 1.4.0 正版交付脚本并命名 `previous.js`，摘要必须与[第 16 章](../docs/history/16-各版本测试及验收记录.md)一致。当前仓库不携带旧执行分支。前一个测试项目清理完毕后执行 `sh tests/run-isolated.sh upgrade`。

`upgrade.py` 在隔离宿主准备旧版三条渠道，测试来回激活。`endpoints.py` 测新建预览与已保存目录。`legacy.py` 在旧版生成合成任务，切换正式版后验证同用户下载、跨用户拒绝与续写。见[回执](evidence/upgrade.txt)。本次两个实验并行时，第二份副本使用独立的测试项目名和子网，正式脚本完全相同。离线和主场景无需旧插件。
