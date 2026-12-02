[English](VERIFY-fable.md) | 中文

# 独立第三方复核：Grafana Cloud Agent Observability

- 复核模型：Claude Fable 5.2（`claude-fable-5-2`），作为独立第三方复核者
- 日期：2026-12-01（run id `1201102121`，服务名前缀 `vf-1201102121-`）
- 在写完下面"结论表"之前，我没有读过 RESULT.md / REVIEW.md / REVIEW2.md / CHANGES.md / README_SECTION.md，也没有读 raw_results.json。只读了 PROTOCOL.md、README、`run_one.py`、`test_matrix.py`、`ao_common.py`、`analyze.py`。

## 我实际跑了什么

脚本：`verify_fable/verify.py`（`send` / `read` / `report` 三步），原始数据：`verify_fable/sent-1201102121.json`、`readback.json`、`readback_extra.json`（账号标识已替换成占位符，不含任何 token）。

- 流量生成：复用未改动的 `run_one.py`，对着仓库里的 mock（`mock_anthropic.py` / `mock_openai.py` / `mock_gemini.py`，本机端口 46031-46033）发请求。没有调用任何真实模型 API。
- 导出：OTLP/HTTP 到 `https://otlp-gateway-prod-ca-east-0.grafana.net/otlp/v1/traces`，Basic auth，resource 属性 `agento11y.record=true`，`SimpleSpanProcessor`。
- 包版本：anthropic 2.15.0、openai 3.61.0、google-genai 3.6.1、opentelemetry-sdk 1.45.3、OpenLLMetry 0.63.1、OpenInference（anthropic 3.3.9 / openai 0.1.77）、OpenLIT 1.45.0（用 `overrides.txt` 建的临时 venv，已删除）、agento11y 0.23.0。
- 模型：`claude-sonnet-4-5`、`gpt-5`、`gemini-2.5-pro`。
- 回读（Viewer service account）：
  - 成本：Prometheus `agento11y_generation_cost_usd_total{gen_ai_agent_name=~"vf-1201102121-.*"}`
  - 价格表：`agento11y_model_price_usd_per_1k_tokens`
  - span 是否落库：Tempo 按 trace id 查询
  - 用量：`grafanacloud-usage` 数据源里的 `grafanacloud_agent_observability_instance_generation_items_per_second`、`grafanacloud_org_agent_o11y_generations_included_usage`、`grafanacloud_org_total_overage`
- 总流量：13 个场景，13 次模型调用，15 个 span，其中 13 个带 `gen_ai.*`（也就是最多 13 条 generation），低于 30 的上限。全部一次跑完，没有重跑。
- 没有启动任何容器。

真实成本的算法（我自己独立算的，官方目录价，美元/百万 token）：

| 模型 | 输入 | 输出 | 缓存读 | 5 分钟缓存写 | 1 小时缓存写 |
|---|---|---|---|---|---|
| claude-sonnet-4-5 | 3.00 | 15.00 | 0.30 | 3.75 | 6.00 |
| gpt-5 | 1.25 | 10.00 | 0.125 | - | - |
| gemini-2.5-pro | 1.25 | 10.00 | 0.125 | - | - |

Grafana 自己价格表里读回的值与上表一致（已实测），但 Anthropic 只有一个 `cache_write` 价（0.00375/1k，即 5 分钟价），没有 1 小时档。

## 每个场景的实测数字

Grafana 的成本指标精确到 6 位小数，所以 1.0001x 是四舍五入，不是偏差。

| 场景（服务名后缀） | 栈 | 发出 span | Tempo 落库 | Grafana 成本 (USD) | 真实成本 (USD) | 比值 |
|---|---|---|---|---|---|---|
| c1-anth-sdk-cw（5 分钟缓存写） | Anthropic SDK 原生 span | 1 | 1 | 0.008901 | 0.008901 | 1.0000x |
| c1-anth-sdk-cr（缓存读） | Anthropic SDK 原生 span | 1 | 1 | 0.002587 | 0.00258675 | 1.0001x |
| c1-anth-ollm1-cr（缓存读） | OpenLLMetry，SDK 原生 span 关闭 | 1 | 1 | 0.002587 | 0.00258675 | 1.0001x |
| c1-oai-ollm-cached | OpenLLMetry | 1 | 1 | 0.003348 | 0.0033475 | 1.0001x |
| c1-oai-ollm-reas | OpenLLMetry | 1 | 1 | 0.009150 | 0.009150 | 1.0000x |
| c1-gem-ollm-think | OpenLLMetry | 1 | 1 | 0.009150 | 0.009150 | 1.0000x |
| c1-gem-aosdk-think | Grafana agento11y SDK | 1 | 1 | 0.009150 | 0.009150 | 1.0000x |
| c2a-anth-ollm2-cr | SDK 原生 + OpenLLMetry | 2 | 2 | 0.005174 | 0.00258675 | 2.0002x |
| c2a-anth-olit2-cr | SDK 原生 + OpenLIT | 2 | 2 | 0.005051 | 0.00258675 | 1.9526x |
| c2b-anth-sdk-cw1h | Anthropic SDK 原生 span | 1 | 1 | 0.008901 | 0.013176 | 0.6755x |
| c2b-anth-ollm1-cw1h | OpenLLMetry，SDK 原生 span 关闭 | 1 | 1 | 0.008901 | 0.013176 | 0.6755x |
| c2c-anth-oinf-cw | OpenInference，SDK 原生 span 关闭 | 1 | 1 | 无成本序列 | 0.008901 | 0 |
| c2c-oai-oinf-cached | OpenInference | 1 | 1 | 无成本序列 | 0.0033475 | 0 |

## 结论表

| 结论 | 我的实测数字 | 判定 |
|---|---|---|
| 1. 单 span 定价等于真实成本（1.00x）：Anthropic 5 分钟缓存读/写 | 写 0.008901 对 0.008901；读 0.002587 对 0.00258675（两种栈都一样） | CONFIRMED（实测） |
| 1. OpenAI cached + reasoning | 0.003348 对 0.0033475；0.009150 对 0.009150 | CONFIRMED（实测） |
| 1. Gemini thinking | 0.009150 对 0.009150（OpenLLMetry 和 agento11y SDK 各一次） | CONFIRMED（实测） |
| 2a. 同一次调用两个 opt-in GenAI span 被计 2 倍，不去重 | SDK 原生 + OpenLLMetry：2.0002x。SDK 原生 + OpenLIT：1.9526x | CONFIRMED（实测），但 OpenLIT 组合不是整 2 倍，见下 |
| 2b. 1 小时缓存写按 5 分钟价计费，约少 32% | 0.008901 对 0.013176 = 0.6755x，少 32.4%（两种栈都一样） | CONFIRMED（实测） |
| 2c. OpenInference span（没有 `gen_ai.*`）完全不计 | 两个场景 span 都在 Tempo 落库，且带 `agento11y.record=true`，但成本序列为 0 条 | CONFIRMED（实测） |
| 3. 测试在 Free 计划内，无超额费用 | 官方：Free 含 30k generations/月，硬上限，不能加购。用量指标：included = 30000；全组织累计约 71 条 generation（约 0.24%）；`grafanacloud_org_total_overage` = 0 | CONFIRMED（额度与硬上限来自官方页面；用量与超额为实测） |

## 差异和补充说明

1. **OpenLIT 组合是 1.95x 而不是 2.00x（实测）。** OpenLIT 的 span 发的是 `gen_ai.usage.input_tokens=41`（不含缓存），同时带 `cache_read=1900`、`cache_creation=13`。Grafana 给这个 span 算的是 0.005051 − 0.002587 = 0.002464，比真实少 0.000123，正好是 41 个新输入 token × $3/M。也就是说 Grafana 把 `input_tokens` 当成含缓存的总数，减去缓存后得到 0 个新输入 token（这一步是根据数字推断的）。所以"不去重"成立，但 OpenLIT 那一份自身还少算约 4.8%。这个组合里我没有单独跑"只有 OpenLIT 一个 span"的对照。
2. **1 小时缓存写（实测）。** Anthropic SDK 原生 span 其实带了 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`，Grafana 仍按 5 分钟价算。价格表里 Anthropic 也只有一个 `cache_write` 价。OpenLLMetry 的 span 根本不带 TTL 拆分，所以那条路径上后端无从得知。
3. **2c 的范围。** 我测的是"只有 OpenInference span"的情况（Anthropic 把 SDK 原生 span 关掉了）。如果不关 SDK 原生 span，Anthropic 调用仍会被原生 span 计一次，这一点我没有单独跑。
4. **用量数字是估算。** 约 71 条是对速率指标按分钟积分得到的，包含本账号之前的测试流量，不是精确计数；我自己这次最多贡献 13 条。API 里没找到按月累计 generation 数的指标。
5. **没有每个 agent 的 generation 条数指标。** 2a 的"计了两次"是从成本正好翻倍推出来的（成本为实测，条数为推断）。
6. **Claude 价格。** PROTOCOL.md 的 Claude 价目只列了 Opus 5.5 / Sonnet 5.5 / Haiku 4.5，测试用的是 `claude-sonnet-4-5`，我用的是它的官方目录价 3/15，缓存读 0.30，5 分钟写 3.75，1 小时写 6.00（即 PROTOCOL 里的 1.25x / 2x 规则）。
7. **流式、无 usage 的流、`cache_write_mixed`、探针类场景我都没有重跑**，不在这三条结论的最小范围内。

## Agreement with agy/devin

写完上面的结论表之后，我才读了 RESULT.md，逐条对比如下。

| 项目 | RESULT.md | 我的实测 | 是否一致 |
|---|---|---|---|
| Anthropic 5 分钟缓存写，单 span | 0.008901，1.0000x | 0.008901，1.0000x | 一致 |
| Anthropic 缓存读，单 span | 0.002587，1.0001x | 0.002587，1.0001x | 一致 |
| OpenAI cached / reasoning | 0.003348 / 0.009150 | 0.003348 / 0.009150 | 一致 |
| Gemini thinking（OpenLLMetry、agento11y SDK） | 0.009150，1.0000x | 0.009150，1.0000x | 一致 |
| SDK 原生 + OpenLLMetry，缓存读 | 0.005174，2.0002x | 0.005174，2.0002x | 一致 |
| SDK 原生 + OpenLIT，缓存读 | 0.005051，1.9526x | 0.005051，1.9526x | 一致 |
| 1 小时缓存写（SDK 原生、OpenLLMetry 关 SDK） | 0.008901，0.6755x，少 32.45% | 0.008901，0.6755x，少 32.4% | 一致 |
| OpenInference | 0 条成本序列，Tempo 1/1 落库 | 0 条成本序列，Tempo 1/1 落库 | 一致 |
| Free 额度与超额 | 30,000/月，硬上限，total_overage = 0 | 同 | 一致 |

- 三条结论的数字全部逐位吻合，没有发现与 RESULT.md 矛盾的地方。
- 我独立推出的"OpenLIT 那份 span 的新输入 token 被扣成 0"，RESULT.md 的发现 2 用单 span 对照（0.002464，0.9525x）直接实测过，结论相同。
- 需要注意的措辞：被复核的结论 2a 写的是"计 2 倍"。OpenLLMetry 组合确实是 2.00x；OpenLIT 组合是 1.95x 到 2.00x（缓存读场景 1.9526x），RESULT.md 正文里也是这么写的，引用时不要把 OpenLIT 也说成整 2 倍。
- 用量积分：RESULT.md 记录约 63，我读到约 71，只多了约 8，而我发了 13 条。RESULT.md 已说明该指标有延迟且采样稀疏，这与我看到的一致；它不能当作精确计数，但离 30,000 差了两个数量级以上，不影响结论 3。
- 我没有复核 RESULT.md 里的其他内容：流式场景、无 usage 的流、OpenLIT 的 Gemini 少算、合成探针、agento11y SDK 的 Anthropic 双根场景、403/401 权限观察。
