[English](RESULT.md) | 中文

# Grafana Cloud（托管 Tempo + Prometheus/Mimir + OpenLIT 指标底座）测试报告

> **未解决（审核状态）**：`industry/REVIEW-wave2.md` 审核时本目录为空（`VERDICT: REDO`）。本报告为随后由其他 agent 完成的 Grafana Cloud 实测产出，**尚未经 devin 审核复核**；在 devin 复核通过之前，本文新增的 Grafana Cloud 云端实测结论（如丢弃 4 个 GenAI 内容键、15 MiB 429 映射、200 PartialSuccess 等）**暂不对外发布**。

> 角色：托管可观测性云平台（Grafana Cloud AI Observability 的数据底座：OTLP HTTP 网关 → 托管 Tempo + 托管 Prometheus/Mimir，搭配 OpenLIT SDK 导出 traces 与 metrics）。
> 测试日期：2026-12-01。所有结论均已明确标注 **实测** 或 **推算**。所有凭证均仅在内存中从本地凭证文件读取，未打印、记录或写入任何文件。

---

## 1. 服务、版本与运行方式

- **云端实例与实测版本**（经 Grafana HTTP API `/api/health` 与数据源代理 `/api/status/buildinfo` 读回）：
  - **Grafana Cloud 实例**：`https://<stack>.grafana.net`（区域 `prod-ca-east-0`，OTLP 实例 ID `<instance-id>`）
  - **Grafana**：`13.4.0-44540513276`（commit `eddf4687059dd90e9537491a3c013d64c44e68c9`）
  - **托管 Tempo**：`weekly-r279-a88a0b47`（Go `1.27.3`，数据源 UID `grafanacloud-traces`）
  - **托管 Prometheus / Mimir**：`Grafana Mimir r419-3ad3ca3a`（Go `1.27.3`，数据源 UID `grafanacloud-prom`）
  - **托管 Loki**（用于核查被丢弃内容属性是否转存日志）：数据源 UID `grafanacloud-logs`
- **写入与读回配置**：
  - **OTLP 写入端点**：`https://otlp-gateway-prod-ca-east-0.grafana.net/otlp`（仅支持 HTTP：`/v1/traces` 与 `/v1/metrics`；Basic Auth，用户名为实例 ID `<instance-id>`，密码来自 `GRAFANA_OTLP_TOKEN`）
  - **读回接口**：Grafana HTTP API（`Bearer GRAFANA_READ_TOKEN`，Viewer 角色服务账号）：
    - 数据源发现：`GET /api/datasources`（HTTP 200）
    - Tempo 读回：`GET /api/datasources/proxy/uid/grafanacloud-traces/api/v2/traces/{trace_id}`（JSON 与 `Accept: application/protobuf`）、TraceQL 搜索 `GET /api/datasources/proxy/uid/grafanacloud-traces/api/search`
    - Prometheus/Mimir 读回：`GET /api/datasources/proxy/uid/grafanacloud-prom/api/v1/query`、`POST /api/ds/query`（统一查询接口，HTTP 200）
  - **隔离策略**：每次运行分配唯一 `service.name`（格式 `gc-<run_id>-<slug>`），所有本地 mock provider 绑定独占端口范围 `45000–45099`（Anthropic `45011`、OpenAI `45012`、Gemini `45013`、大载荷 `45014`），全程无真实 LLM API 调用，未启动任何 Docker 容器。
- **测试侧 Python 包版本**（`uv` 独立虚拟环境实测版本）：
  - Provider SDK：`anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`
  - OTel SDK：`opentelemetry-sdk==1.45.2`、`opentelemetry-exporter-otlp-proto-http==1.45.2`、`opentelemetry-exporter-otlp-proto-grpc==1.45.2`
  - OpenLLMetry：`opentelemetry-instrumentation-anthropic==0.63.1`、`opentelemetry-instrumentation-openai==0.63.1`、`opentelemetry-instrumentation-google-generativeai==0.63.1`
  - OpenInference：`openinference-instrumentation-anthropic==3.3.9`、`openinference-instrumentation-openai==0.1.77`、`openinference-instrumentation-google-genai==1.6.7`
  - OpenLIT：`openlit==1.45.0`（因 `openlit 1.45.0` 声明 `anthropic<1.0`、`openai<3.0`，使用 [`overrides.txt`](overrides.txt) 通过 `uv pip install --override` 强制配最新 SDK，并在 `openlit.init()` 中开启 `disable_metrics=False` 导出指标至 Mimir）
- **OpenLIT 价格表来源与实测单价**（OpenLIT 客户端 SDK 拉取官方 `pricing.json` 计算成本后写入 span `gen_ai.usage.cost` 与 metric `gen_ai.usage.cost` → Mimir `gen_ai_usage_cost_USD_*`；Grafana Cloud 服务端本身不重新计价）：
  - `claude-sonnet-4-5`：input `$3.00/M`，output `$15.00/M`，cacheRead `$0.30/M`，cacheCreation `$3.75/M`（**无 1 小时缓存写入单价**）
  - `gpt-5`：input `$1.25/M`，output `$10.00/M`，cacheRead `$0.125/M`
  - `gemini-2.5-pro`：input `$1.25/M`，output `$10.00/M`，cacheRead `$0.125/M`，cacheCreation `$1.25/M`
- **复现脚本与原始输出**（全部位于 `industry/grafana-cloud/`）：
  - [`overrides.txt`](overrides.txt)：OpenLIT 最新 SDK 覆盖版本清单
  - [`gc_common.py`](gc_common.py)：凭证安全加载、OTLP/Grafana API 与 Tempo/PromQL 辅助函数
  - [`run_one.py`](run_one.py)：单场景隔离运行器（支持 trace + OpenLIT metrics 同步捕获与上报）
  - [`test_llm_cloud.py`](test_llm_cloud.py) → `raw_llm_sent.json`、`raw_llm_results.json`（33 个 LLM 场景完整收发与读回）
  - [`test_limits_cloud.py`](test_limits_cloud.py) → `raw_limits_results.json`（键名丢弃、UTF-8 截断、gRPC 探测、HTTP 载荷上限、真实大载荷与批量测试）
  - [`test_limits_followup.py`](test_limits_followup.py) → `raw_limits_followup.json`（6 MB 多属性 trace 与 `payload/text_8m` 复测及 TraceQL 复核）
  - [`analyze.py`](analyze.py)：真值比对与汇总脚本

---

## 2. 场景 × 插桩测试结果表

> 缩写说明：`in` = input tokens；`cr` = cache_read；`cw` = cache_write / cache_creation；`1h` = 1h 缓存写入明细；`out` = output tokens；`reas` = reasoning/thinking；`tot` = total tokens（OpenLIT 为 `gen_ai.client.token.usage`）。`openllmetry` 与 `openinference` 仅发送 traces，Grafana Cloud 不提供服务端计价，成本与指标列记 `N/A`。`openlit` 开启 metrics 后，Mimir 中对应的 PromQL 指标名为 `gen_ai_client_token_usage_sum{gen_ai_token_type="input|output"}` 与 `gen_ai_usage_cost_USD_sum`。

### 2.1 Anthropic（模型 `claude-sonnet-4-5`，共 18 个隔离场景）

| 场景 | 插桩栈 | 存入/发送 Span（Tempo Trace 数） | Tempo 读回 Token 字段（`in / cr / cw / 1h / out / reas / tot`） | Mimir PromQL 指标（`in / out` tokens；`cost`） | 真值（`in / cr / cw / 1h / out / reas`；`cost`） | 内容属性变化（Tempo 实测） | 结论 |
|---|---|---:|---|---|---|---|---|
| `create/cache_write` | `openllmetry` | 2 / 2（2 trace，#1） | OLLM：`1937/0/1900(creation)/—/111/—/2048`<br>SDK：`1937/0/1900(write)/—/111/—/—` | N/A | `1937/0/1900/0/111/0`；`$0.008901` | `gen_ai.system_instructions`(8733B)、`gen_ai.input.messages`(64B)、`gen_ai.output.messages`(102B) **全部被丢弃** | ⚠️ token 100% 原样保留；2× 重复 span 透传；GenAI 内容属性全丢 |
| `create/cache_read` | `openllmetry` | 2 / 2（2 trace，#1） | OLLM：`1954/1900/13(creation)/—/123/—/2077`<br>SDK：`1954/1900/13(write)/—/123/—/—` | N/A | `1954/1900/13/0/123/0`；`$0.00258675` | 同上（3 个 GenAI 内容属性全部被丢弃） | ⚠️ token 无损；2× 重复透传；内容全丢 |
| `create_stream/cumulative` | `openllmetry` | 2 / 2（2 trace，#1） | OLLM：`1954/1900/13/—/124(#2)/—/2078`<br>SDK：`1954/1900/13/—/123/—/—` | N/A | `1954/1900/13/0/123/0`；`$0.00258675` | 同上（3 个 GenAI 内容属性全丢） | ⚠️ token 无损；#1/#2 透传；内容全丢 |
| `create/thinking` | `openllmetry` | 2 / 2（2 trace，#1） | OLLM：`29/0/0/—/800/—(#4)/829`<br>SDK：`29/0/0/—/800/650/—` | N/A | `29/0/0/0/800/650`；`$0.012087` | 同上（3 个 GenAI 内容属性全丢） | ⚠️ token 无损；#1/#4 透传；内容全丢 |
| `create/cache_write_1h` | `openllmetry` | 2 / 2（2 trace，#1） | OLLM：`1937/0/1900/—/111/—/2048`<br>SDK：`1937/0/1900/1900(私有)/111/—/—` | N/A | `1937/0/1900/1900/111/0`；`$0.013176` | 同上（3 个 GenAI 内容属性全丢） | ⚠️ token（含 SDK 私有 1h 字段）无损；内容全丢 |
| `create/cache_write` | `openinference` | 1 / 1（1 trace） | `1937 / — / 1900 / — / 111 / — / 2048`（`llm.token_count.*`） | N/A | `1937/0/1900/0/111/0`；`$0.008901` | `input.value`(8939→2048B，**非法 JSON**) + `llm.input_messages.0...text`(8700→2048B) | ⚠️ token 100% 准确无损；内容截断至 2048B 且 JSON 截坏 |
| `create/cache_read` | `openinference` | 1 / 1（1 trace） | `1954 / 1900 / 13 / — / 123 / — / 2077` | N/A | `1954/1900/13/0/123/0`；`$0.00258675` | 同上（截断至 2048B，`input.value` 非法 JSON） | ⚠️ token 准确无损；内容截断截坏 |
| `create_stream/cumulative` | `openinference` | 1 / 1（1 trace） | `1954 / 1900 / 13 / — / 123 / — / 2077` | N/A | `1954/1900/13/0/123/0`；`$0.00258675` | 同上 | ⚠️ token 准确无损；内容截断截坏 |
| `create/thinking` | `openinference` | 1 / 1（1 trace） | `29 / — / — / — / 800 / 650 / 829` | N/A | `29/0/0/0/800/650`；`$0.012087` | 同上 | ⚠️ token 准确无损；内容截断截坏 |
| `create/cache_write_1h` | `openinference` | 1 / 1（1 trace） | `1937 / — / 1900 / —(#8) / 111 / — / 2048` | N/A | `1937/0/1900/1900/111/0`；`$0.013176` | 同上 | ⚠️ token 无损（无 1h 分档，#8）；内容截断截坏 |
| `create/cache_write` | `openlit`（默认 SDK 2.15） | **2 / 2**（1 trace 父子） | OpenLIT：`37/0/1900(creation)/—/111/—/148`<br>SDK：`1937/0/1900(write)/—/111/—/—` | **`in=37` (0.019×), `out=111`**<br>cost: **`$0.008901`** (1.000×), cnt=1 | `1937/0/1900/0/111/0`；`$0.008901` | `gen_ai.input.messages`、`gen_ai.output.messages`、`gen_ai.system_instructions` 全丢 | ❌ **#18 污染 Mimir 指标**：输入 token 漏 98.1%（37 vs 1937），成本 1.00× 自相矛盾；Tempo 同 trace 双 span 数值冲突 |
| `create/cache_read` | `openlit`（默认 SDK 2.15） | **2 / 2**（1 trace 父子） | OpenLIT：`41/1900/13(creation)/—/123/—/164`<br>SDK：`1954/1900/13(write)/—/123/—/—` | **`in=41` (0.021×), `out=123`**<br>cost: **`$0.00258675`** (1.000×), cnt=1 | `1954/1900/13/0/123/0`；`$0.00258675` | 同上（3 个 GenAI 内容属性全丢） | ❌ **#18 污染 Mimir 指标**：输入 token 漏 97.9%（41 vs 1954），成本 1.00×；Tempo 双 span 冲突 |
| `create_stream/cumulative` | `openlit`（默认 SDK 2.15） | **2 / 2**（1 trace 父子） | OpenLIT：`41/1900/13/—/123/—/164`<br>SDK：`1954/1900/13/—/123/—/—` | **`in=41` (0.021×), `out=123`**<br>cost: **`$0.00258675`** (1.000×), cnt=1 | `1954/1900/13/0/123/0`；`$0.00258675` | 同上 | ❌ 同上（流式输出 123 无 +1，但 Mimir 输入 token 缺 97.9%） |
| `create/thinking` | `openlit`（默认 SDK 2.15） | **2 / 2**（1 trace 父子） | OpenLIT：`29/0/0/—/800/—/829`<br>SDK：`29/0/0/—/800/650/—` | `in=29, out=800`<br>cost: `$0.012087` (1.000×), cnt=1 | `29/0/0/0/800/650`；`$0.012087` | 同上 | ⚠️ Mimir token/cost 准确；OpenLIT 不记 reasoning 且 Tempo 双 span 重复 |
| `create/cache_write_1h` | `openlit`（默认 SDK 2.15） | **2 / 2**（1 trace 父子） | OpenLIT：`37/0/1900/—/111/—/148`<br>SDK：`1937/0/1900/1900(私有)/111/—/—` | **`in=37` (0.019×), `out=111`**<br>cost: **`$0.008901` (0.6755×)**, cnt=1 | `1937/0/1900/1900/111/0`；`$0.013176` | 同上 | ❌ **双重失真**：Mimir 输入 token 仅 1.9%，且 1h 缓存按 5m 计价，**成本少算 32.45%** |
| `create/cache_write_mixed` | `openlit`（默认 SDK 2.15） | **2 / 2**（1 trace 父子） | OpenLIT：`37/0/1900/—/111/—/148`<br>SDK：`1937/0/1900/1500+400(私有)/111/—/—` | **`in=37` (0.019×), `out=111`**<br>cost: **`$0.008901` (0.7251×)**, cnt=1 | `1937/0/1900/1500/111/0`；`$0.012276` | 同上 | ❌ Mimir 输入 token 仅 1.9%，混合 TTL 全按 5m 计价，**成本少算 27.49%** |
| `create/cache_read` | `openlit`（`ANTHROPIC_OPEN_TELEMETRY=false`） | 1 / 1（1 trace） | OpenLIT：`41/1900/13/—/123/—/164` | **`in=41` (0.021×), `out=123`**<br>cost: `$0.00258675` (1.000×), cnt=1 | `1954/1900/13/0/123/0`；`$0.00258675` | 同上 | ❌ 关 SDK tracing 去除了 Tempo 重复 span，但 Mimir 输入 token 依然缺 97.9%（确认 SDK 原生不发指标） |
| `create/cache_write_1h` | `openlit`（`ANTHROPIC_OPEN_TELEMETRY=false`） | 1 / 1（1 trace） | OpenLIT：`37/0/1900/—/111/—/148` | **`in=37` (0.019×), `out=111`**<br>cost: **`$0.008901` (0.6755×)**, cnt=1 | `1937/0/1900/1900/111/0`；`$0.013176` | 同上 | ❌ 同上，且关掉 SDK tracing 后 Tempo 中唯一的 1h 私有 TTL 字段也一并消失 |

### 2.2 OpenAI（模型 `gpt-5`，共 11 个隔离场景）

| 场景 | 插桩栈 | 存入/发送 Span | Tempo 读回 Token 字段（`in / cr / out / reas / tot`） | Mimir PromQL 指标（`in / out` tokens；`cost`） | 真值（`in / cr / out / reas`；`cost`） | 内容属性变化（Tempo 实测） | 结论 |
|---|---|---:|---|---|---|---|---|
| `chat/cached` | `openllmetry` | 1 / 1 | `2006 / 1920 / 300 / 0(reasoning_tokens) / 2306` | N/A | `2006 / 1920 / 300 / 0`；`$0.0033475` | `gen_ai.input.messages`(8828B)、`gen_ai.output.messages`(102B) **全丢** | ⚠️ token 准确无损；GenAI 内容属性全丢 |
| `chat/reasoning` | `openllmetry` | 1 / 1 | `120 / 0 / 900 / 640(非规范 reasoning_tokens) / 1020` | N/A | `120 / 0 / 900 / 640`；`$0.00915` | 同上（全丢） | ⚠️ token 无损（非规范 reasoning 键原样保留）；内容全丢 |
| `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | `{}`（无 token 字段，#13 透传） | N/A | API 无 usage | 同上（全丢） | ⚠️ 原样透传无 usage；内容全丢 |
| `chat/cached` | `openinference` | 1 / 1 | `2006 / 1920 / 300 / 0 / 2306`（`llm.token_count.*`） | N/A | `2006 / 1920 / 300 / 0`；`$0.0033475` | `input.value`(8802→2048B，非法 JSON) + `llm.input_messages.0`(8700→2048B) | ⚠️ token 准确无损；内容截断至 2048B |
| `chat/reasoning` | `openinference` | 1 / 1 | `120 / 0 / 900 / 640 / 1020` | N/A | `120 / 0 / 900 / 640`；`$0.00915` | 同上 | ⚠️ token 准确无损；内容截断至 2048B |
| `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | `{}`（无 token 字段，#13 透传） | N/A | API 无 usage | 同上 | ⚠️ 原样透传无 usage；内容截断至 2048B |
| `chat/cached` | `openlit` | 1 / 1 | `2006 / 1920 / 300 / — / 2306`；`cost=0.0033475` | **`in=2006, out=300`**<br>cost: **`$0.0033475`** (1.000×) | `2006 / 1920 / 300 / 0`；`$0.0033475` | `gen_ai.input.messages`、`gen_ai.output.messages`、`gen_ai.system_instructions` 全丢 | ✅ 指标与 token/成本全部精确（正确扣除缓存子集）；内容属性被云端丢弃 |
| `chat/reasoning` | `openlit` | 1 / 1 | `120 / 0 / 900 / — / 1020`；`cost=0.00915` | **`in=120, out=900`**<br>cost: **`$0.00915`** (1.000×) | `120 / 0 / 900 / 640`；`$0.00915` | 同上 | ⚠️ Mimir token/成本精确；Chat 路径不记录 reasoning 字段；内容全丢 |
| `chat_stream_no_usage/cached` | `openlit` | 1 / 1 | **`4359 / — / 5 / — / 4364`**；`cost=0.00549875` | **`in=4359, out=5`**<br>cost: **`$0.00549875`** | API 无 usage（tiktoken 1802/2；cached 真值 `$0.0033475`） | 同上 | ❌ **#19 污染 Mimir 指标**：无 usage 时按 `ceil(len/2)` 捏造 token 并按无缓存原价记入 Prometheus 成本（cached 真值的 **1.643×**），无估算标签 |
| `chat_stream_usage/cached` | `openlit` | 1 / 1 | `2006 / 1920 / 300 / — / 2306`；`cost=0.0033475` | **`in=2006, out=300`**<br>cost: **`$0.0033475`** (1.000×) | `2006 / 1920 / 300 / 0`；`$0.0033475` | 同上 | ✅ 开启 `include_usage` 后指标与成本均精确；内容全丢 |
| `responses/reasoning` | `openlit` | 1 / 1 | `120 / 0 / 900 / 640(非规范 reasoning_tokens) / 1020`；`cost=0.00915` | **`in=120, out=900`**<br>cost: **`$0.00915`** (1.000×) | `120 / 0 / 900 / 640`；`$0.00915` | `gen_ai.input.messages`(64B)、`gen_ai.output.messages`(107B) 全丢 | ⚠️ Mimir token/成本精确；span 记非规范 reasoning 键；内容全丢 |

### 2.3 Gemini（模型 `gemini-2.5-pro`，共 4 个隔离场景）

| 场景 | 插桩栈 | 存入/发送 Span | Tempo 读回 Token 字段（`in / cr / out / reas / tot`） | Mimir PromQL 指标（`in / out` tokens；`cost`） | 真值（`in / cr / out / reas`；`cost`） | 内容属性变化（Tempo 实测） | 结论 |
|---|---|---:|---|---|---|---|---|
| `generate/thinking` | `openinference` | 1 / 1 | `120 / — / 900 / 640 / 1020`（`llm.token_count.*`） | N/A | `120 / 0 / 900 / 640`；`$0.00915` | `input.value`(8849→2048B，非法 JSON) + `llm.input_messages.0`(8700→2048B) | ⚠️ token 100% 准确无损；内容截断至 2048B |
| `generate/thinking` | `openllmetry` | 1 / 1 | `120 / — / 900 / 640(reasoning_tokens) / 1020` | N/A | `120 / 0 / 900 / 640`；`$0.00915` | `gen_ai.input.messages`(64B)、`gen_ai.output.messages`(102B)、`gen_ai.system_instructions`(8733B) 全丢 | ⚠️ token 准确（非规范 reasoning 键原样保留）；内容全丢 |
| `generate/cached` | `openlit` | 1 / 1 | `2006 / 1920 / 300 / — / 2306`；`cost=0.0033475` | **`in=2006, out=300`**<br>cost: **`$0.0033475`** (1.000×) | `2006 / 1920 / 300 / 0`；`$0.0033475` | 同上（全丢） | ✅ 缓存场景指标与成本均精确；内容全丢 |
| `generate/thinking` | `openlit` | 1 / 1 | `120 / 0 /` **`260`** `/ 640(reasoning_tokens) /` **`380`**；`cost=0.00275` | **`in=120, out=260` (0.289×)**<br>cost: **`$0.00275` (0.3005×)** | `120 / 0 / 900 / 640`；`$0.00915` | 同上（全丢） | ❌ **严重漏计费与漏计 token**：Mimir 漏掉全部 640 thinking token，输出少算 71.1%、**成本少算 69.95%** |

### 2.4 OTLP 网关与托管 Tempo 载荷上限、键名过滤与 UTF-8 截断实测表

| 测试项 | 协议 / 处理器 | 发送载荷规模 | HTTP 状态与精确错误响应 | Tempo 存入 / 发送 | 读回属性表现 | 结论 |
|---|---|---:|---|---:|---|---|
| OTLP/gRPC 探测（`:443`） | gRPC / Simple | 1 条极小 span | `StatusCode.UNAVAILABLE: ipv4:15.156.241.132:443: Cannot check peer: missing selected ALPN property.` | 0 / 1 | — | ❌ 确认仅支持 OTLP/HTTP，不支持 gRPC |
| 键名丢弃探针（15 键，均 16 B 纯 ASCII） | HTTP / raw POST | 823 B | `HTTP 200` | 1 / 1 | **4 键被静默丢弃**：`gen_ai.input.messages`、`gen_ai.output.messages`、`gen_ai.system_instructions`、`gen_ai.tool.definitions`；其余 11 键（含 `gen_ai.prompt`、`input.value`、`llm.input_messages.0.message.content`）全部保留 | ❌ **明确按键名丢弃 OTel GenAI 内容属性**，与大小无关 |
| 长度截断与 UTF-8 边界探针 | HTTP / raw POST | 20,842 B | `HTTP 200` | 1 / 1 | `s_2048`/`s_2049`/`s_5000` 均截为 **2048 B**；`zh_cut_2bytes`、`zh_cut_1byte`、`emoji_cut_3bytes` 原生 Protobuf 均为 **非法 UTF-8**（尾字节 `e4b8`/`e4`/`f09f98`），JSON API 尾端出现 ``/``/`` | ❌ 托管 Tempo 生产环境存在 `2048 B` 非 UTF-8 安全字节截断（`grafana/tempo#8467`） |
| 合成单属性 `1 / 4 / 5 / 10 MiB`（无压缩） | HTTP / raw POST | 1.0–10.0 MiB | 全部 `HTTP 200`（`\n\x00`） | 均 1 / 1 | `big_attr` 均被截断至 2048 B 后正常入库 | ✅ 10 MiB 以内单属性请求通过网关并被截断保存 |
| 合成单属性 `15.0 MiB`（无压缩） | HTTP / raw POST | 15,728,857 B | **`HTTP 429`**: `rpc error: code = ResourceExhausted desc = grpc: received message larger than max (15728863 vs. 15728640)` | 0 / 1 | — | ❌ 命中网关到 Tempo 内部 gRPC **`15 MiB`（15,728,640 B）**上限，映射为可重试 429 |
| 合成单属性 `20.0 MiB`（无压缩 & gzip） | HTTP / raw POST | raw 20.0 MiB（gzip 仅 **20,655 B**） | **`HTTP 413`**: `Failed to read request body: http: request body too large` | 0 / 1 | — | ❌ 命中网关解压后 HTTP **`20 MiB`（20,971,520 B）**硬上限，gzip 无效 |
| 多属性绕过截断 `multi_3m`（1500×2000 B） | HTTP / raw POST (gzip) | raw 3,025,691 B / wire 9,257 B | `HTTP 200`（`\n\x00`） | **1 / 1** | 全部 1500 个 2000 B 属性完整保存 | ✅ 3 MB 多属性 trace 正常入库 |
| 多属性绕过截断 `multi_6m`（3000×2000 B，突发桶耗尽时） | HTTP / raw POST (gzip) | raw 6,051,191 B / wire 18,095 B | **`HTTP 429`**: `RATE_LIMITED: ingestion rate limit (local: 250000 bytes/s, global: 500000 bytes/s, burst: 20000000 bytes) exceeded while adding 6051197 bytes` | 0 / 1 | — | ⚠️ 暴露 Free Tier 租户限流：250 KB/s 本地、500 KB/s 全局、20 MB 突发 |
| 多属性绕过截断 `multi_6m_clean`（突发桶恢复后） | HTTP / raw POST (gzip) | raw 6,051,202 B / wire 18,114 B | **`HTTP 200`**（`\n\x00`） | **0 / 1** | **Tempo 读回空（静默丢弃）** | ❌ 网关返回 200，托管 Tempo 存储层静默丢弃 6 MB trace |
| `payload/text_8m`（OpenInference，小/16M/小） | HTTP / **Simple** | 18 KB / **16.02 MB** / 18 KB | 大 span 首跳 `HTTP 429`（`grpc > 15728640`），重试第二跳 **`HTTP 422 Unprocessable Entity`**（`TRACE_TOO_LARGE: max trace size (7500000) exceeded while adding 16000189 bytes`） | **2 / 3** | 2 个小 span 入库（属性截断至 2048 B）；16 MB 大 span 被拒 | ❌ 大 span 失败（触发 1 次 429 重试后 422 放弃）；两邻居幸存 |
| `payload/text_8m`（OpenInference，小/16M/小） | HTTP / **Batch** | 单批 **16,058,272 B**（3 spans） | 首跳 `HTTP 429`（`grpc > 15728640`），重试第二跳 **`HTTP 200 OK`** 带 `ExportTraceServiceResponse.partial_success`（`rejected_spans: 1`, `TRACE_TOO_LARGE: max trace size (7500000) exceeded, dropped 1 (of 3) spans accounting for 16000122 (of 16036446) bytes`） | **2 / 3** | 2 个小 span 幸存；16 MB 大 span 被丢弃，**OTel Python SDK 1.45.2 未解析 `partial_success`，客户端无任何失败日志** | ⚠️ 优于 Collector/Phoenix gRPC 整批全丢（保住邻居），但大 span 经 200 PartialSuccess 静默丢失 |
| `payload/batch_10x250k`（OpenInference，10×250 KiB） | HTTP / **Batch** | ~5.18 MB（10 spans） | `HTTP 200`（无错，耗时 1.78 s） | **10 / 10** | 全部 10 条入库，每条内容属性截断至 2048 B | ✅ 5 MB 批量走 HTTP 顺利入库，但 prompt 截断至 2048 B |

---

## 3. 发现（Findings）

### 发现 1：托管 Tempo 100% 完整保留全部 token 属性并支持 TraceQL 检索，但不做重复 span 去重（实测）
- 全部 33 个 LLM 场景中，Tempo `/api/v2/traces/{id}` 读回的 `gen_ai.usage.*`、`llm.token_count.*`、OpenLIT `gen_ai.usage.cost` / `gen_ai.client.token.usage` 以及 Anthropic SDK 私有 1 小时缓存属性（`anthropic.usage.cache_creation.ephemeral_5m_input_tokens`、`ephemeral_1h_input_tokens`）与客户端内存 exporter 捕获值 **100% 一致**。
- TraceQL `/api/search` 实测支持按 token 属性过滤（本次 `gc-1201043246-*` 命中：`span.gen_ai.usage.input_tokens > 0` 共 27 条、`cache_read.input_tokens > 0` 共 11 条、`cache_write.input_tokens > 0` 共 9 条、`reasoning.output_tokens > 0` 共 2 条、`llm.token_count.prompt > 0` 共 8 条、`llm.token_count.completion_details.reasoning > 0` 共 3 条；统一接口 `POST /api/ds/query` 返回 HTTP 200）。
- Tempo 不对 Anthropic SDK 2.15.0 原生 span 做去重：配 `openllmetry` 时每次调用存为 **2 条独立 trace**（2 份用量）；配 `openlit` 时存为 **同 trace 下的父子双 span**，且父（OpenLIT `input_tokens=41`）与子（Anthropic SDK `input_tokens=1954`）的同名字段值直接矛盾。

### 发现 2：Grafana Cloud AI Observability 的指标底座（OpenLIT → Mimir/Prometheus）存在四项严重的 token 与成本失真（实测）
Grafana Cloud 自身不对 OTLP traces 计算 LLM 成本；其 AI Observability 指标直接依赖 OpenLIT SDK 发往 `/v1/metrics` 的直方图指标（在 Mimir 中落地为 `gen_ai_client_token_usage_{sum,count,bucket}` 与 `gen_ai_usage_cost_USD_{sum,count,bucket}`）。端到端实测暴露出四类问题：
1. **Anthropic 缓存输入 token 缺失高达 98%（复现 #18）**：`gen_ai_client_token_usage_sum{gen_ai_token_type="input"}` 仅记录 Anthropic 不含缓存的原始 `input_tokens`——`cache_write` 报 **`37`**（真值 `1937`，**0.019×**），`cache_read` / `create_stream/cumulative` 报 **`41`**（真值 `1954`，**0.021×**）。但 OpenLIT 内部算成本时把缓存加了回来，导致 `gen_ai_usage_cost_USD_sum` 为精确值 `$0.008901` / `$0.00258675`（1.000×），同一看板上“只用了 41 个输入 token 却按 1954 个输入计费”，自相矛盾。
2. **Anthropic 1 小时缓存写入成本少算 27.5%–32.5%（复现 #8）**：OpenLIT `pricing.json` 没有 1 小时缓存写入单价，全部按 5 分钟单价 `$3.75/M` 计算，导致 Mimir 中 `gen_ai_usage_cost_USD_sum` 对 `cache_write_1h` 报 **`$0.008901`**（真值 `$0.013176`，**0.6755×**），对 `cache_write_mixed` 报 **`$0.008901`**（真值 `$0.012276`，**0.7251×**）。
3. **OpenAI 流式不带 `include_usage` 捏造 token 与虚高成本写入 Prometheus（复现 #19）**：`chat_stream_no_usage/cached` 下 API 未返回任何 usage，OpenLIT 按 `ceil(len/2)` 估算并原样上报至 Mimir：`gen_ai_client_token_usage_sum` 为 `input=4359, output=5`（tiktoken 实际 `1802 / 2`），`gen_ai_usage_cost_USD_sum` 按无缓存原价报 **`$0.00549875`**（为 `cached` 真值 `$0.0033475` 的 **1.643×**），且 Prometheus 标签中无任何“估算”标识，无法与真实计量区分。
4. **Gemini thinking 指标漏掉 71% 输出 token、成本少算 70%**：`generate/thinking`（真值 output `900 = 260 candidates + 640 thinking`，成本 `$0.00915`）在 Mimir 中 `gen_ai_client_token_usage_sum{gen_ai_token_type="output"}` 仅报 **`260`**（**0.289×**），`gen_ai_usage_cost_USD_sum` 仅报 **`$0.00275`**（**0.3005×**，少算 **69.95%**）。
- **正面实测对照**：OpenAI `chat/cached`、`chat_stream_usage/cached`、`chat/reasoning`、`responses/reasoning` 及 Gemini `generate/cached` 在 Mimir 中的 token 与成本均与真值 **1.0000× 精确一致**；此外 Anthropic SDK 2.15.0 原生只产生重复 span、不写 OTel metrics，因此 Mimir 指标的 `_count` 始终为 `1`，未因重复 span 翻倍。

### 发现 3：Grafana Cloud 静默丢弃全部 4 个新版 OTel GenAI 内容属性，哪怕只有 16 字节（实测）
- 在全部 `openllmetry`（9 个场景）与 `openlit`（15 个场景）发往 Grafana Cloud 的 span 中，客户端确认发出的 `gen_ai.input.messages`（低至 64 B）、`gen_ai.output.messages`（低至 102 B）和 `gen_ai.system_instructions`（~8.8 KB）在 Tempo 读回结果中 **100% 消失**。
- 为排除“因长度超限被丢弃”或“被分流到 Loki 日志”的可能，执行了 16 字节纯 ASCII 合成探针（`gc-1201043737-keyprobe`）并查询 `grafanacloud-logs`：
  - **被静默丢弃的 4 个精确键名**：`gen_ai.input.messages`、`gen_ai.output.messages`、`gen_ai.system_instructions`、`gen_ai.tool.definitions`；
  - **完整保留的 11 个对照键名**：`gen_ai.prompt`、`gen_ai.completion`、`gen_ai.prompt.0.content`、`gen_ai.completion.0.content`、`gen_ai.content.prompt`、`gen_ai.content.completion`、`gen_ai.custom.keep`、`gen_ai.usage.input_tokens`、`input.value`、`output.value`、`llm.input_messages.0.message.content`；
  - `droppedAttributesCount` 为空（未记录丢弃计数），Loki 同期返回 0 条日志，OTLP 网关返回 `HTTP 200` 无任何警告。
- **推算**：Grafana Cloud 的 OTLP 网关或托管 Tempo distributor 对 OTel GenAI 规范中的这 4 个内容属性配置了按 key 过滤/丢弃规则（可能是出于防止大内容/PII 写入 Tempo 存储的考量），但并未覆盖旧版 `gen_ai.prompt` / `gen_ai.completion` 或 OpenInference 的 `input.value` / `llm.input_messages.*`。

### 发现 4：托管 Tempo（`weekly-r279-a88a0b47`）执行 `2048 B` 属性截断，且生产环境仍存在非 UTF-8 安全字节截断 bug（实测）
- 对未被发现 3 丢弃的属性（包括全部 OpenInference 场景的 `input.value` 与 `llm.input_messages.*` 以及合成属性 `s_2049` / `s_5000`），托管 Tempo 统一截断至 **2048 字节**。OpenInference 全部 9 个 LLM 场景的 `input.value` 均被截断为**无法 `json.loads()` 的非法 JSON**。
- 生产环境托管 Tempo 依然受上游 [grafana/tempo#8467](https://github.com/grafana/tempo/issues/8467) 影响（按字节直接切片，不对齐 UTF-8 字符边界）：对 `gc-1201043737-utf8probe` 用 `Accept: application/protobuf` 读回原生 Protobuf 字节，Python 解码精确报错：
  - `zh_cut_2bytes`（3000 B → 2048 B，尾字节 `e4b8`）：`UnicodeDecodeError: 'utf-8' codec can't decode bytes in position 2046-2047: unexpected end of data`；JSON API 尾端出现 2 个 `U+FFFD`（``）；
  - `zh_cut_1byte`（3001 B → 2048 B，尾字节 `e4`）：`UnicodeDecodeError: 'utf-8' codec can't decode byte 0xe4 in position 2047: unexpected end of data`；JSON API 尾端出现 1 个 `U+FFFD`（``）；
  - `emoji_cut_3bytes`（2401 B → 2048 B，尾字节 `f09f98`）：`UnicodeDecodeError: 'utf-8' codec can't decode bytes in position 2045-2047: unexpected end of data`；JSON API 尾端出现 3 个 `U+FFFD`（``）。

### 发现 5：Grafana Cloud OTLP 网关与托管 Tempo 的多层载荷限制——含 `429` 误映射、`PartialSuccess` 静默丢弃与 6 MB 200 后静默消失（实测）
端到端实测暴露出五道相互叠加的限制与行为特征：
1. **仅支持 OTLP/HTTP，不支持 OTLP/gRPC**：直连 `otlp-gateway-prod-ca-east-0.grafana.net:443` 发送 gRPC 精确失败：`StatusCode.UNAVAILABLE ... ipv4:15.156.241.132:443: Cannot check peer: missing selected ALPN property.`。
2. **OTLP/HTTP 网关解压后上限 `20 MiB`（20,971,520 B）**：`20.0 MiB` 裸载荷与 gzip 压缩至 `20,655 B` 的同载荷均精确被拒 `HTTP 413: Failed to read request body: http: request body too large`，证明上限在解压后检查，gzip 无法绕过。
3. **内部 gRPC 转发上限 `15 MiB`（15,728,640 B）被映射为可重试 `HTTP 429`**：发送 `15.0 MiB`（`15,728,857 B`）或 `16 MB` 载荷时，首跳返回 `HTTP 429 Too Many Requests`：
   ```text
   rpc error: code = ResourceExhausted desc = grpc: received message larger than max (15728863 vs. 15728640)
   ```
   因 429 被 OTel SDK 视为瞬时可重试错误，会触发客户端自动重试。
4. **`16 MB` 重试触发 `TRACE_TOO_LARGE (7,500,000 B)`，批量下通过 `HTTP 200 PartialSuccess` 保住小邻居但客户端静默丢弃大 span**：
   - 在全部 6 次独立 `16 MB` 实测中（`pay-oinf-8m-simple`、`pay-oinf-8m-batch`、`hooked_8m_simple`、`hooked_8m_batch` 及直连 `single16m`/`batch16m`），首跳均返回上述 `429 (grpc > 15728640)`，1 秒后第二次请求均命中单 trace 上限 `7,500,000 B`（推算可能为网关后不同路径/副本或降级策略，内部机理为云端黑盒）：
     - **单 span（Simple）**：返回 `HTTP 422 Unprocessable Entity`：
       ```text
       rpc error: code = ResourceExhausted desc = TRACE_TOO_LARGE: max trace size (7500000) exceeded while adding 16000189 bytes for user <tenant-id>
       ```
     - **3-span 批量（Batch `[small, 16MB, small]`）**：返回 **`HTTP 200 OK`**，响应体为 OTLP `ExportTraceServiceResponse`：
       ```text
       partial_success {
         rejected_spans: 1
         error_message: "TRACE_TOO_LARGE: max trace size (7500000) exceeded, dropped 1 (of 3) spans accounting for 16000122 (of 16036446) bytes for user <tenant-id>"
       }
       ```
     - **证据链注记**：本目录原始输出未留存 `single16m`/`batch16m` 的 HTTP 原始响应及脚本；上述 422 与 `partial_success` 响应原文已于 2026-12-01 经终审独立复跑复现并补全留证，详见 [`../REVIEW-final.md`](../REVIEW-final.md) 第 1.1 节。
   - **正反两面影响**：与 OTel Collector / Phoenix gRPC 整批全丢（0/3，#10/#21）不同，Grafana Cloud 在批量模式下**保住了 2 个小邻居调用（2/3 入库）**；但 **OTel Python SDK 1.45.2（`opentelemetry/exporter/otlp/common/http.py`）对所有 `200 <= status_code < 400` 直接返回 `SUCCESS`，完全不解析 `partial_success`**，导致被拒的 16 MB 大调用在客户端**零错误、零警告静默丢失**。
5. **多属性绕过 2048 B 截断的 6 MB trace 在 `HTTP 200` 后静默丢弃 + Free Tier 速率限制**：
   - `multi_3m`（1500×2000 B = 3.03 MB）返回 HTTP 200 并成功入库（1/1）；
   - `multi_6m_clean`（3000×2000 B = 6.05 MB，低于 distributor 的 7.5 MB 拒绝线）返回 **`HTTP 200`**（空响应 `\n\x00`，无 `partial_success`），但 Tempo 读回为 **0 spans（静默丢弃）**——推算系后端 ingester / live-store 的 `max_bytes_per_trace`（OSS Tempo 默认 5 MB）拦截所致；
   - 连续快速发送超过 20 MB 突发额度时，实测触发 Free Tier 租户限流并返回精确参数：
     ```text
     rpc error: code = ResourceExhausted desc = RATE_LIMITED: ingestion rate limit (local: 250000 bytes/s, global: 500000 bytes/s, burst: 20000000 bytes) exceeded while adding 6051197 bytes for user <tenant-id>. consider increasing the limit or reducing ingestion rate.
     ```
   - 常规 `10 × 250 KiB` 批量（OpenInference，~5.18 MB）经 OTLP/HTTP **10/10 全部入库**（但每条 span 内容均被截断至 2048 B）。

---

## 4. 测试局限性（Limits of the test）

1. **聚焦数据底座而非 AI Observability 前端 UI**：本次验证对象为 Grafana Cloud 托管 Tempo + Prometheus/Mimir 数据层及 OpenLIT 指标流（通过 Grafana HTTP API `/api/datasources`、`/api/ds/query` 与数据源代理做 TraceQL/PromQL 读回），未在浏览器中安装或截图验证 Grafana Cloud AI Observability 专属前端应用面板的展示公式。
2. **OpenLIT SDK 版本覆盖限制**：`openlit 1.45.0` 的安装元数据仍锁死 `anthropic<1.0` 与 `openai<3.0`，本测试采用 `uv pip install --override overrides.txt` 强制运行在最新 SDK（`anthropic 2.15.0`、`openai 3.61.0`）上，并在 Anthropic 侧补充了 `ANTHROPIC_OPEN_TELEMETRY=false` 对照以隔离重复 span 的影响。
3. **Free Tier 配额与云端黑盒限制**：为控制免费额度用量，大载荷与边界探测仅跑了少量关键样本（未做持续高吞吐压测）；同时 `16 MB` 请求首跳 `429 (grpc > 15 MiB)`、第二跳 `422 / 200 PartialSuccess (TRACE_TOO_LARGE 7.5 MB)` 背后的网关内部路由/副本机制属托管服务黑盒，无法直接查看服务端配置文件，仅据实记录精确复现现象。
4. **场景范围**：按 `industry/PROTOCOL.md` 覆盖单次调用的最小核心场景（Anthropic / OpenAI / Gemini 缓存、1h 缓存、thinking/reasoning、无 usage 流式）及大载荷/批量场景，未覆盖 LangChain / LangGraph、并发上下文传播与流中途断开。
