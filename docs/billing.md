# 按 Meta 官方原价设置 New API

2026-12-18 核对 [Meta Model API 的 Standard 按量价格](https://dev.meta.ai/docs/pricing-rate-limits)。金额均为美元。此处按服务用量计价，不计订阅权益、税费、充值折扣和换汇。宿主为 [New API v1.0.0-rc.53](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/pkg/billingexpr/expr.md)。文本、搜索和图片的扣费试验使用隔离模拟数据。[视频真实对账记录](history/19-原价上线与真实视频验收.md)已核对官方任务用量、站内用户、令牌和消费日志。未核对 Meta 最终账单。

- [离线配置页](../examples/pricing.html) 可下载后用浏览器打开，可复制型号、表达式和工具项，并试算文本费用。无需输入密钥。
- [可机器读取的配置参考](../examples/prices-usd.json) 按字段摘取使用。不要把整个文件导入后台或替换其他模型的设置。
- [原版后台和模拟账本结果](../tests/evidence/prices.txt) 给出用户与令牌额度实测。视频用量另见[视频测试](../tests/evidence/isolated.txt)。

## 填写位置

1. 在「系统设置 → 计费与支付 → 模型定价」的「模型价格」页，搜索型号后点编辑，未建记录的点「添加模型」。进入「计费表达式」，将编辑器模式设为「表达式编辑器」，一个模型填一条公式。模式名是 `tiered_expr`。模型名保持原样。
2. 「分组定价」检查最终生效的分组和用户专属倍率。按官方原价时为 1，避免叠加其他折扣、请求规则和加价。测试基线是 1 美元折合 500000 额度。不要为这几个模型修改全站的换算单位。
3. 「模型定价 → 工具价格 → 切换到 JSON」合并下文相应的工具条目。按价格页分别保存，重新打开核对后再启用已确认有权限的型号。工具价格单位是美元／千次。
4. 「渠道 → 编辑」控制模型供应、路由和分组。拿到目录、配置价格、客户可用是三个不同的状态。无需把同一官方 Key 拆成十条渠道。

## 文本

普通输入、缓存命中、输出均按每百万 Token 计价。表达式中的 `p` 已排除单列的 `cr`，`c` 表示输出，`len` 表示含缓存的输入总量。不要再从 p 里扣一次 cr，也不要把官方单价除以二。详见 [New API 计费表达式](https://docs.newapi.pro/zh/docs/guide/feature-guide/admin/billing-expression)。

| 型号 | 普通输入 | 缓存命中 | 输出 |
|---|---:|---:|---:|
| `muse-spark-1.3` | 1.25 | 0.15 | 4.25 |
| `muse-spark-1.2` | 1.25 | 0.15 | 4.25 |
| `muse-spark-1.1` | 1.25 | 0.15 | 4.25 |
| `muse-ember-1.1` | 0.07 | 0.002 | 0.35 |
| `muse-ember-1.0` 输入 ≤ 200000 | 0.10 | 0.004 | 0.50 |
| 同一型号，输入 > 200000 | 0.30 | 0.012 | 1.50 |
| `muse-wonder-1.0` | 4.00 | 0.20 | 20.00 |

**Spark 三个版本**各自复制同一条。

```text
tier("standard", p * 1.25 + cr * 0.15 + c * 4.25)
```

**Ember 1.1** 所有上下文同价。

```text
tier("standard", p * 0.07 + cr * 0.002 + c * 0.35)
```

**Ember 1.0** 用输入总量判断，超出时整笔采用长上下文价。

```text
len <= 200000 ? tier("standard", p * 0.10 + cr * 0.004 + c * 0.50) : tier("long", p * 0.30 + cr * 0.012 + c * 1.50)
```

**Wonder 1.0** 使用独立单价。

```text
tier("standard", p * 4 + cr * 0.20 + c * 20)
```

例如总输入 200000，命中 10000，输出 10000。Ember 1.0 理论价 0.02404 美元，实扣 12020 额度。总输入增加至 200001，其他相同，理论价 0.0721203 美元，实扣 36060 额度。每笔都受原版额度取整影响。缓存优惠依赖上游和原版正确传递用量明细。

[官方定价页](https://dev.meta.ai/docs/pricing-rate-limits) 另说明代码执行工具在试行期内免收工具费，截止 2027-01-15 23:59 UTC，模型用量仍按 Token 计费。当前无需单独添加代码执行工具费。若启用这项能力，到期前需核对新标准。未对该工具做真实调用。

## 图片

[Meta 图片文档](https://dev.meta.ai/docs/image-generation) 和价目表以实际成功返回的图片为准。每张 0.01 美元，图片模型的参考 Token 不单独计费。两张 0.02 美元，拒绝生成的图片不计入官方费用。

**muse-image-2.0** 的 Images 生成和编辑用数量计价。

```text
tier("image", fixed(0.01)) * image_count
```

**muse-image-1.0** 同时提供 Images 和 Responses 时，下面的模型公式和工具价必须配套。先在工具价格合并 `"image_generation:muse-image-1.0*": 10`，再填写模型公式。

```text
param("input") != nil ? tier("responses", fixed(0)) : tier("image", fixed(0.01)) * image_count
```

原版对 Images 只保留 n 等计费参数，按 image_count 收费。标准 Responses 请求含 input，基础费用为零，按有结果的完成项 `image_generation_call` 收工具费，每千次 10 美元即每张 0.01 美元。这避免了基础费和工具费同时计算。未按上述规则覆盖时，[宿主内置工具价格](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/setting/operation_setting/tools.go) 对图片生成默认每千次 150 美元。若站点只使用 Images 且已关闭对应的 Responses 路由，两个型号可以采用相同的 image_count 公式。

**已知差异**　隔离实测两个 Images 型号均可把申请 2 张、仅返回 1 张的账单调为 5000 额度。明确 HTTP 400 失败为 0。若 HTTP 200 却是空数组，[原版图片用量逻辑](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/relay/channel/openai/relay_image.go#L52-L86) 保留申请数，模拟申请一张、返回零张仍扣 5000。表达式不能辨认该异常，需单独核对并退回多扣部分。Image 1 的 Responses 路径以完成项计数，在模拟 0、1、2 张时分别为 0、5000、10000 额度。未核对真实的图片安全过滤、工具结构或官方账单。

## SAM 3.1

`sam-3.1` 每千张图 2.50 美元，单张 0.0025 美元。**仅在能确保每次一张图片、不接受视频和多图的情况下**才可用下式。表达式本身不强制输入限制。

```text
tier("single_image", fixed(0.0025))
```

视频分割每千帧 0.20 美元，每次最少计 50 帧，即最低 0.01 美元。以 Meta 返回的 `usage.video_frames_processed` 为准，已含最低计费帧数。原版普通 Responses 计费没有暴露这个字段，无法直接写一个通用的全模式原价表达式。不要用视频生成秒数、用户申报帧数或固定单图价替代。若对外通用开放并要求严格原价，应先暂缓此型号。

## 工具价格

下面是**局部合并示例**，保留现有其他键。前六个键仅针对三个文本系列。官方 `web_search` 每千次查询 2.50 美元，另收模型 Token。按[原版工具计数](https://github.com/QuantumNous/new-api/blob/v1.0.0-rc.53/relay/common/tool_usage.go)覆盖两个可能的计数名。默认每千次 10 美元。1 个事件对应 1 个查询已模拟验证。如果一次事件代表多次查询或没有计数事件，需按实际返回再对账。图片模型内部检索按 Meta 规则不加收文本搜索费。

```json
{
  "web_search:muse-spark-*": 2.5,
  "web_search:muse-ember-*": 2.5,
  "web_search:muse-wonder-*": 2.5,
  "web_search_preview:muse-spark-*": 2.5,
  "web_search_preview:muse-ember-*": 2.5,
  "web_search_preview:muse-wonder-*": 2.5,
  "image_generation:muse-image-1.0*": 10
}
```

## 视频

`muse-video-2.0` 按输入和生成视频各 0.08 美元／秒。音轨和参考图片已包含，参考视频和续写的前一段视频都要计入输入时长。[官方视频说明](https://dev.meta.ai/docs/muse-video) 与 [New API 任务插件计费](https://docs.newapi.pro/zh/docs/plugins/billing) 可对照查看。

在模型价格中选择表达式计费 `tiered_expr`，填入下式。在该模型的插件专属计费表达式中为 `meta-muse-video` 设置同一条。对应配置项为 `billing_setting.billing_expr` 和 `billing_setting.plugin_billing_expr`。若有别的插件同时提供此型号，先核对各自覆盖项。

```text
tier("720p", (u("seconds") + u("input_video_seconds")) * 0.08)
```

- 4 秒纯生成的表达式结果为 0.32。若用 4 秒旧视频续写 4 秒，结果为 0.64。实验分组倍率为 1，每单位价格折合 500000 额度，对应 160000 和 320000 额度。
- 请求 10 秒，成功只返回 4 秒，输出部分从 400000 调整为 160000。失败任务由宿主冲回。缺少可信完成秒数时保留预扣，需对账，不可拿处理耗时补数。
- 测试和上传动作的秒数都是 0。若改用含基础费用的表达式，`/muse/v1/check` 或文件上传可能受其影响。生产默认检查用独立普通零价，完全绕开视频提交动作。
- 实际成本请核对 [Meta 官方定价](https://dev.meta.ai/docs/pricing-rate-limits) 和实际账单。

## 哪个按钮免费

设置独立的普通按次价 `muse-catalog-check` 为 `ModelPrice = 0`，只用作渠道测试模型，不加入客户模型列表。

设置完毕后，直接点渠道行「测试连接」。后台选中的必须是 `muse-catalog-check`。它只发目录或单模型详情 GET。测试成功只表示可见，仍可能在日志里看到宿主估算的文本用量，核对 `quota=0` 和无新增视频任务。

指定型号、筛选批测和菜单中的其他测试使用宿主各自的流程，可能真实生成图片或文字，或在请求前被价格检查拒绝。「测试全部渠道」与定时检查会按符合条件的渠道各选一个，不能保证其他渠道也采用免费测试。某个型号缺失不必然意味着全渠道离线。启用自动停用策略前请按需求选择检查目标。
