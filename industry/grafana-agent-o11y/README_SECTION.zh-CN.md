[English](README_SECTION.md) | 中文

## Grafana Agent Observability（2026-12-01）

在本地自托管 15 款服务（#24–#35）与前序 Grafana Cloud 底座测试的基础上，本节针对 **Grafana Cloud Agent Observability**（托管应用，原 AI Observability，2026 年 7 月 GA，支持 OTel 原生 `agento11y.record=true` 接入与自有 `agento11y` Python SDK）做了独立实测，并由审核独立复跑 5 组关键场景及核查 `agento11y==0.23.0` 源码确认一致。完整数据、复现脚本与审核报告见 [`industry/grafana-agent-o11y/RESULT.md`](industry/grafana-agent-o11y/RESULT.md) 与 [`industry/grafana-agent-o11y/REVIEW.md`](industry/grafana-agent-o11y/REVIEW.md)。

> **测试范围与费用说明（实测 + 官方文档）**：经用户授权使用其 Grafana Cloud **Free 计划**账号测试（审核实测 `grafanacloud_org_info` 标签 `org_grafana_cloud="free"`、`org_contract_type="none"`，`grafanacloud_org_agent_o11y_generations_included_usage = 30000`，`grafanacloud_org_total_overage = 0`；官方文档：Free 计划 generation 额度为硬上限、不能加购），全程指向本机 mock provider、**未调用任何真实模型 API**；原测试 65 条合格 span、审核复跑约 5 条、第三方复核最多 13 条，合计约 83 条，约占月额度的 0.28%；overage 实测为 0，按文档硬上限推论不会产生费用。本次服务端计价实测全部经由 OTLP/HTTP + `agento11y.record=true` 入口（未走 SDK 原生 `generations:export`：运行时观察到 OTLP 令牌调用该端点返回 401 `invalid scope requested`，该响应未存档、未经审核复核），通过 `grafanacloud-prom` 读回服务端计算的 `agento11y_generation_cost_usd_total` 与目录单价 `agento11y_model_price_usd_per_1k_tokens`；`agento11y` SDK 的原生 `generations:export` 路径未测（仅在内存中捕获其 `Generation` 载荷并核查源码）。以下仅收录经审核认可、可对外发布的实测结论。

### 核心实测结果对照

| 场景 / 维度 | 插桩 / 构造 | 服务端成本（实测） | 真值成本 | 倍率 | 结论 |
|---|---|---:|---:|---:|---|
| Anthropic `create/cache_write`（5m） | `sdk_only`（`cache_write`）/ OpenLLMetry 关 SDK（`cache_creation`）/ 探针（`cache_write_input_tokens`） | `$0.008901` | `$0.008901` | **1.0000×** | ✅ 精确；同时识别三种缓存写入属性名 |
| Anthropic `create/cache_write` | OpenLLMetry（默认开 SDK 原生 span，双根） | `$0.017802` | `$0.008901` | **2.0000×** | ❌ 父子/双根重复 span 不去重（关 SDK 后恢复 1.0000×） |
| Anthropic `create/cache_write` | OpenLIT（默认父子双 span / 关 SDK 单 span） | `$0.017691` / `$0.008790` | `$0.008901` | **1.9875×** / **0.9875×** | ❌ 父子不去重；单 span 因 #18 把 fresh input 截断为 0 |
| Anthropic `create/cache_write_1h` | `sdk_only` / 合成探针（均带私有 1h 属性）/ OpenLLMetry 关 SDK | `$0.008901` | `$0.013176` | **0.6755×** | ❌ 按 5m 价计费，少算 **32.45%**（详见 #36 归因拆分） |
| OpenAI `chat/cached` & `chat/reasoning` | OpenLLMetry / OpenLIT | `$0.003348` / `$0.009150` | `$0.003348` / `$0.009150` | **1.0001×** / **1.0000×** | ✅ 精确（正确按 inclusive 扣除缓存，不重复收 reasoning） |
| OpenAI `chat_stream_no_usage/cached` | OpenLLMetry / OpenLIT | `0 series` / `$0.005499` | 无 usage（cached 真值 `$0.003348`） | — / **1.643×** | ✅ / ❌ 服务端不自行估算；但照单全收 OpenLIT 伪造值（#19） |
| Gemini `generate/thinking` | OpenLLMetry / OpenLIT | `$0.009150` / `$0.002750` | `$0.009150` | **1.0000×** / **0.3005×** | ✅ / ❌ OpenLLMetry 精确；OpenLIT 漏计 thoughts（#25，少算 69.95%） |
| 全三家 9 组场景 | OpenInference（已设 `agento11y.record=true`） | **0 条序列** | 其中 8 组有 usage（另 1 组 `chat_stream_no_usage` 本身无 usage） | **0×**（8 组） | ❌ Tempo 1/1 存入，但 Agent Observability 完全不识别 |
| OpenAI `chat_stream_usage/cached`（`include_usage=True`） | `agento11y==0.23.0` SDK（OTel span + record=true，仅传 `events`） | **0 条序列**（`Generation.usage` 全 0） | `$0.003348` | **0×** | ❌ Chat/Messages 流只传 `events` 时不提取 usage（#37） |

### 新发现（#36–#37，仅收录经审核认可的实测结论）

**发现 #36：Grafana Agent Observability（OTel 接入）单 span 计价精确且兼容三种缓存写入键名，但对父子与双根重复 span 不去重（约 2× 成本；合成探针精确 2.0000×）、1 小时缓存按 5 分钟价计（少算 32.45%）、完全不识别 OpenInference（0 计费）**
- **正面表现**：服务端在 OTLP 入口（`agento11y.record=true`）直接按目录价格表（`agento11y_model_price_usd_per_1k_tokens`）计价。单 span 场景下，Anthropic 5 分钟缓存、OpenAI 缓存与 reasoning（不触发 #14）、Gemini thinking 的服务端成本均与真值一致（**1.0000×–1.0001×**）；同时兼容新版 OTel GenAI 规范名 `gen_ai.usage.cache_write.input_tokens`、旧版语义约定名 `gen_ai.usage.cache_creation.input_tokens`（OpenLLMetry/OpenLIT 仍在使用）以及自家 SDK 下划线 `gen_ai.usage.cache_write_input_tokens`；面对 OpenAI 无 `include_usage` 流式时服务端不自行捏造估算成本。
- **父子与双根重复 span 计费 2×**：同一次调用若发出两条 opt-in（`agento11y.record=true`）的 GenAI span（例如 Anthropic SDK 原生 span 叠加 OpenLLMetry 双根或 OpenLIT 父子，以及合成父子/双根探针 `probe-dup-parent-child`、`probe-dup-two-traces`），服务端不去重，成本约翻倍（合成探针与 OpenLLMetry 双根为 **2.0000×**，OpenLIT 父子因自身 #18 扣零为 **1.9526×–2.0000×**；`create/cache_write` 实测 `$0.017802` vs 真值 `$0.008901`，设置 `ANTHROPIC_OPEN_TELEMETRY=false` 后恢复 `$0.008901`）。注：官方文档本身已提示重复 opt-in 会产生重复记录；本次未测同一 `trace_id+span_id` 重复投递，账单 generation 配额是否同步翻倍未纳入定量实测。
- **1 小时缓存写入按 5 分钟价计（−32.45%）及归因拆分**：每条 span 的 1h 缓存写入都按 5m 单价 `$3.75/M` 计价：单 span 路径（`sdk_only`、OpenLLMetry 关 SDK、探针 `probe-anth-1h-ttl`）计为 `$0.008901`（真值 `$0.013176`，**0.6755×**）；双 span 路径再叠加 2× 重复（如 OpenLLMetry 默认 `$0.017802`，1.3511×）。其中 OpenLLMetry、OpenInference 与 OpenLIT 的 span 不携带 TTL 信息（OTel 规范本身无 1h 标准字段），少算根源在插桩层；可归因于服务端的实测证据是服务端价格目录缺少 1h 单价，且服务端忽略了 Anthropic SDK 原生 span 与合成探针携带的私有字段 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`。
- **完全不识别 OpenInference（与 #29 同类）**：全部 9 组 OpenInference 场景虽设 `agento11y.record=true` 且 1/1 存入 Tempo，但因仅写 `llm.token_count.*`、缺少 `gen_ai.*` 必填属性，服务端均返回 **0 条成本序列**。
- **OpenLIT 缺陷传导**：服务端默认按 OTel inclusive 语义扣减缓存，OpenLIT 的 exclusive Anthropic `input_tokens`（#18）导致非缓存 fresh input 被截断为 0（`$0.008790` vs `$0.008901`、`$0.002464` vs `$0.002587`）；OpenLIT 的伪造流式估算（#19）被按无缓存原价计为 `$0.005499`（cached 真值 1.643×）；Gemini thinking 漏计（#25）计为 `$0.002750`（0.3005×）。

**发现 #37：Grafana `agento11y` Python SDK（`0.23.0`）在 Chat/Messages 流只传 `events` 时丢弃全部 usage（Responses 会提取），不读 Anthropic `thinking_tokens`/1h 缓存，且锁定旧版 `anthropic<2` / `openai<3`**
- **流式行为不一致（实测 + 复跑 + 源码核实）**：`agento11y_openai/provider.py` 的 `_chat_from_stream()` 与 `agento11y_anthropic/provider.py` 的 `_messages_from_stream()`，在调用方仅传 `events`、未传 `final_response` 时均不从 chunk/events 中提取 usage（而同一文件内的 Responses 流会通过 `_find_responses_final_from_events()` 回找最终响应）。实测 OpenAI `chat_stream_usage/cached` 即使显式开启 `stream_options={"include_usage": True}`，仅传 `events` 时 `Generation.usage` 全为 0、OTel span 无任何 usage 属性、服务端 0 条成本序列；Anthropic 流式仅传 `events` 时 `Generation.usage` 同样全 0（须通过 `messages.stream(...).get_final_message()` 填入 `final_response` 规避）。
- **Anthropic 用量字段缺口（实测 + 源码核实）**：`agento11y/usage.py:from_anthropic()` 不读取 `output_tokens_details.thinking_tokens`（`Generation.usage.reasoning_tokens` 实测为 `0`），也不读取 `ephemeral_1h_input_tokens`。
- **依赖锁定旧版 SDK（源码核实）**：`agento11y-anthropic==0.23.0` 要求 `anthropic<2,>=0.79.0`，`agento11y-openai==0.23.0` 要求 `openai<3,>=1.66.0`，与当前 `anthropic 2.x` / `openai 3.x` 冲突。

---

### 英文索引表新增行（可直接追加至根 `README.md` 顶部索引表）

```markdown
| 36 | Grafana Agent Observability (OTel ingest with `agento11y.record=true`): single-span billing is accurate across Anthropic 5m cache, OpenAI cache/reasoning, and Gemini thinking (recognizing all three `cache_write` key names), but duplicate opt-in spans (parent-child or dual-root, e.g. Anthropic SDK + OpenLLMetry/OpenLIT) are not deduplicated and bill ~2× (exactly 2.0000× in synthetic probes; docs warn duplicate opt-in creates duplicate records), 1h cache writes are priced at the 5m rate per span (−32.45% on single-span paths, ignoring SDK private 1h attributes), OpenInference spans record 0 cost series, and OpenLIT's exclusive Anthropic `input_tokens` (#18) clamps fresh input to 0 | — |
| 37 | Grafana `agento11y` Python SDK 0.23.0: Chat Completions and Messages streaming helpers drop all usage (0 tokens in the captured `Generation` and on the SDK's own span; 0 cost series in the OpenAI case) when given only `events` without `final_response` even with OpenAI `include_usage=True` (inconsistent with its Responses helper), `from_anthropic()` omits `thinking_tokens` and 1h TTL, and provider packages pin `anthropic<2` and `openai<3` | — |
```
