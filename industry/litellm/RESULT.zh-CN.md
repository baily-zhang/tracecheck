[English](RESULT.md) | 中文

# LiteLLM Proxy 测试报告

> **修订说明**：2026-12-01 已按 `industry/REVIEW-wave2.md` 第 1 节审核意见修订：将 mock 固定 `responseId` 引发的主键冲突降为附注、修正 `prisma` 所属 extra（`extra-proxy`）及官方镜像未核对限定、将双端同时导出归类为部署配置问题并标注推断、补充发现 #1 的影响范围。（注：wave 2 审核因未执行 `prisma generate`，未独立复跑带 Postgres 的 `SpendLogs` 落库，但已复跑全部 OTel span、路由与 prisma 源码/wheel。）

## 1. 被测服务、版本与运行方式

- **服务**：LiteLLM Proxy（`litellm[proxy]`）
- **精确包版本**：
  - `litellm==1.111.1`、`litellm-proxy==1.111.1`、`litellm-proxy-extras==0.4.118.post1`、`litellm-enterprise==0.1.86.post1`
  - `prisma==0.11.0`（说明：另装 `prisma` 或装 `litellm[extra-proxy]` 默认解析为 `prisma==0.15.0`，在本地启用 Postgres 数据库时触发启动崩溃，见发现 #6，故手工降级钉死至 `0.11.0`）
  - 客户端 SDK：`anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`
  - OTel：`opentelemetry-api==1.45.2`、`opentelemetry-sdk==1.45.2`、`opentelemetry-exporter-otlp-proto-http==1.45.2`
  - 数据库容器：`postgres:17`（容器名 `ind-litellm-pg`，复用宿主机已有镜像，端口 `127.0.0.1:41054:5432`）
- **运行方式与配置**（配置文件见 [config.yaml](config.yaml)）：
  - 上游 mock 均复用本仓库未修改的 `mock_anthropic.py`（`127.0.0.1:41001`）、`mock_openai.py`（`127.0.0.1:41002`）、`mock_gemini.py`（`127.0.0.1:41003`），通过 [start_backends.py](start_backends.py) 统一拉起并记录上游实际收到的路径、请求头与 `stream_options`。
  - 本地 OTLP/HTTP protobuf/JSON 接收器（[otlp_receiver.py](otlp_receiver.py)）监听 `127.0.0.1:41018`，捕获 LiteLLM Proxy 的 `callbacks: ["otel"]`（`OTEL_EXPORTER=otlp_http`、`OTEL_ENDPOINT=http://127.0.0.1:41018/v1/traces`、`OTEL_BSP_SCHEDULE_DELAY=500`）发出的所有 span，并在客户端插桩实验中同时接收客户端 OTLP 导出。
  - LiteLLM Proxy 监听 `127.0.0.1:41000`（`--num_workers 1`），`general_settings` 开启 `database_url`、`master_key: test-key`、`forward_client_headers_to_llm_api: true`、`disable_spend_logs: false`。
  - 通过 Postgres 表 `"LiteLLM_SpendLogs"` 与 REST 接口 `GET /spend/logs` 读出每次调用的 token 与成本记录，并在默认 OTel 模式与 `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental` 模式下分别检查 LiteLLM 发出的 OTel span。
- **LiteLLM 内置价格表（`litellm.model_cost`，实测读出）**：
  - `claude-sonnet-4-5`：输入 `$3.00/M`，输出 `$15.00/M`，5 分钟缓存写入 `$3.75/M`（1.25×），1 小时缓存写入 `$6.00/M`（2.0×，`cache_creation_input_token_cost_above_1hr`），缓存读取 `$0.30/M`（0.1×）。
  - `gpt-5`：输入 `$1.25/M`，缓存输入 `$0.125/M`（0.1×），输出 `$10.00/M`（含 reasoning）。
  - `gemini/gemini-2.5-pro`（≤200k 档）：输入 `$1.25/M`，缓存输入 `$0.125/M`，输出 `$10.00/M`（含 thinking）。
  - 以上单价与官方公开价一致，下表真值成本均按此单价计算。

---

## 2. 测试结果总表

### 2.1 网关自身记录（Postgres `LiteLLM_SpendLogs` / `/spend/logs` 与 LiteLLM 默认 OTel Span）

> 注：所有成功落库的场景中，`GET /spend/logs` 接口返回值与 Postgres `"LiteLLM_SpendLogs"` 完全一致；`LiteLLM_SpendLogs.metadata.additional_usage_values` 中均完整保留了缓存写入（含 5m/1h 分档）、缓存读取与 `reasoning_tokens` 明细。下表「OTel Token 字段」单列检查标准 `gen_ai.usage.*` 属性（不含 `metadata.usage_object` 字符串）。

| 场景 × 接入路径 | 真值 (in / out / cost) | SpendLogs (in / out / cost) | 成本比 (DB) | OTel `litellm_request` 成本 | OTel `gen_ai.usage.*` 字段 | 结论 |
|---|---|---|---|---|---|---|
| **Anthropic 原生 (`/v1/messages`)** | | | | | | |
| `create/cache_write` | 1937 / 111 / `$0.008901` | 1937 / 111 / `$0.008901` | 1.000× | `$0.008901` (1.000×) | 仅 `input/output/total`（缺 cache_write） | ⚠️ DB 精确；OTel 缺 cache_write 且 `gen_ai.system=""` |
| `create/cache_read` | 1954 / 123 / `$0.00258675` | 1954 / 123 / `$0.00258675` | 1.000× | `$0.00258675` (1.000×) | 仅 `input/output/total`（缺 cache_read/write） | ⚠️ DB 精确；OTel 缺缓存字段 |
| `create_stream/output_only` | 1954 / 123 / `$0.00258675` | 1954 / 123 / `$0.00258675` | 1.000× | `$0.00258675` (1.000×) | 仅 `input/output/total` | ⚠️ DB 精确（无 +1 占位 bug）；OTel 缺缓存字段 |
| `create_stream/cumulative` | 1954 / 123 / `$0.00258675` | 1954 / 123 / `$0.00258675` | 1.000× | `$0.00258675` (1.000×) | 仅 `input/output/total` | ⚠️ DB 精确；OTel 缺缓存字段 |
| `create/thinking` | 29 / 800 (650 reas) / `$0.012087` | 29 / 800 / `$0.012087` | 1.000× | `$0.012087` (1.000×) | 仅 `input/output/total`（缺 reasoning） | ⚠️ DB 精确；OTel 缺 reasoning 字段 |
| `create_stream/thinking` | 29 / 800 (650 reas) / `$0.012087` | 29 / 800 / `$0.012087` | 1.000× | `$0.012087` (1.000×) | 仅 `input/output/total`（缺 reasoning） | ⚠️ DB 精确；OTel 缺 reasoning 字段 |
| `create/cache_write_1h` | 1937 / 111 / `$0.013176` | 1937 / 111 / `$0.013176` | 1.000× | `$0.013176` (1.000×) | 仅 `input/output/total`（缺 cache_write/TTL） | ✅ 1h 按 2× 精确计价；⚠️ OTel 缺缓存字段 |
| `create/cache_write_mixed` (400×5m + 1500×1h) | 1937 / 111 / `$0.012276` | 1937 / 111 / `$0.012276` | 1.000× | `$0.012276` (1.000×) | 仅 `input/output/total` | ✅ 5m+1h 混合精确分档计价；⚠️ OTel 缺缓存字段 |
| `create_stream/cache_write_1h` | 1937 / 111 / `$0.013176` | 1937 / 111 / `$0.013176` | 1.000× | `$0.013176` (1.000×) | 仅 `input/output/total` | ✅ 流式 1h 精确计价；⚠️ OTel 缺缓存字段 |
| **Anthropic 经 OpenAI 兼容 (`/v1/chat/completions`)** | | | | | | |
| 8 个场景全集（`cache_write` / `cache_read` / 流式 `cumulative` & `output_only` / `thinking` / `cache_write_1h` / `mixed` / `stream_1h`） | 同上 | 全部与真值一致 | 1.000× | 全部 1.000× | 仅 `input/output/total`（`gen_ai.system="anthropic"`） | ✅ DB 与 OTel 成本全精确；⚠️ OTel 缺缓存/推理字段 |
| **OpenAI (`/v1/chat/completions` & `/v1/responses`)** | | | | | | |
| `chat/cached` | 2006 (1920 cr) / 300 / `$0.0033475` | 2006 / 300 / `$0.0033475` | 1.000× | `$0.0033475` (1.000×) | 仅 `input/output/total`（缺 cache_read） | ⚠️ DB 精确；OTel 缺 cache_read |
| `chat/reasoning` | 120 / 900 (640 reas) / `$0.009150` | 120 / 900 / `$0.009150` | 1.000× | `$0.009150` (1.000×) | 仅 `input/output/total`（缺 reasoning） | ⚠️ DB 精确；OTel 缺 reasoning |
| `chat_stream_usage/cached` & `reasoning` | 同上 | 全部与真值一致 | 1.000× | 1.000× | 仅 `input/output/total` | ⚠️ DB 精确；OTel 缺缓存/推理字段 |
| `chat_stream_no_usage/cached` | 2006 / 300 / `$0.0033475` | 2006 / 300 / `$0.0033475` | 1.000× | `$0.0033475` (1.000×) | 仅 `input/output/total` | ✅ 代理自动向上游注入 `include_usage=True` 算准成本，并向客户端剥离末包（客户端仍无 usage） |
| `chat_stream_no_usage/reasoning` | 120 / 900 / `$0.009150` | 120 / 900 / `$0.009150` | 1.000× | `$0.009150` (1.000×) | 仅 `input/output/total` | ✅ 同上 |
| `responses/cached` & `reasoning`（非流式 & 流式） | 同上 | 全部与真值一致 | 1.000× | 1.000× | 仅 `input/output/total`（`gen_ai.system=""`） | ⚠️ DB 精确；OTel 缺缓存/推理字段且 `gen_ai.system=""` |
| **Gemini 原生 (`google-genai` 3.6.1) 与 OpenAI 兼容** | | | | | | |
| `native_default_v1/thinking`（SDK 默认不设 `api_version`） | 120 / 900 / `$0.009150` | 无记录（请求失败） | — | 无 span | — | ❌ **405 Method Not Allowed**（见发现 #2） |
| `native_v1beta/cached`（显式 `api_version="v1beta"`） | 2006 / 300 / `$0.0033475` | 2006 / 300 / `$0.0033475` | 1.000× | `$0.0033475` (1.000×) | 仅 `input/output/total`（`gen_ai.system=""`） | ⚠️ DB 精确；自定义 header 未转发（发现 #7） |
| `native_v1beta/thinking` | 120 / 900 (260+640) / `$0.009150` | 120 / 900 / `$0.009150` | 1.000× | `$0.009150` (1.000×) | 仅 `input/output/total`（缺 reasoning） | ✅ DB 正确将 `candidates+thoughts=900` 计费；⚠️ OTel 缺 reasoning |
| `native_v1beta/stream_cached` | 2006 / 300 / `$0.0033475` | 2006 / 300 / `$0.0033475` | 1.000× | **`$0.000000` (0.000×)** | 仅 `input/output/total`（`llm.is_streaming="False"`） | ❌ **OTel 成本归零**，且 `metadata.cost_breakdown` 全 0（见发现 #1） |
| `native_v1beta/stream_thinking` | 120 / 900 / `$0.009150` | 120 / 900 / `$0.009150` | 1.000× | **`$0.000000` (0.000×)** | 仅 `input/output/total`（`llm.is_streaming="False"`） | ❌ **OTel 成本归零**，且 `metadata.cost_breakdown` 全 0（见发现 #1） |
| `oai_compat/cached` & `thinking`（非流式 & 流式） | 同上 | 全部与真值一致 | 1.000× | 1.000× | 仅 `input/output/total`（`gen_ai.system="gemini"`） | ✅ DB 与 OTel 成本全精确（含流式）；⚠️ OTel 缺缓存/推理字段 |

### 2.2 客户端插桩栈（`PROTOCOL.md` 最小场景集）经由 LiteLLM Proxy，并与 LiteLLM OTel 共用同一 OTLP 收集器

| Provider × Stack | 场景数 | 客户端发出 usage span 数 | LiteLLM 发出 usage span 数 | 共享 `trace_id` 数 | 单次调用在同一收集器中的 usage span 倍数 | 客户端结果与备注 |
|---|---|---|---|---|---|---|
| Anthropic × `openllmetry` | 6（`cache_write`, `cache_read`, `stream/cumulative`, `thinking`, `cache_write_1h`, `mixed`） | 12（SDK 原生 6 + OpenLLMetry 6） | 6 | **6 / 6** | **3.0×**（全部在同一条 trace 内） | ❌ 保留原有 OpenLLMetry 全部缺陷（重复 span、流式 +1=124、`cache_creation` 非规范名、无 thinking），再叠加 LiteLLM span 变成 3 份；代理未破坏响应中的 `cache_creation` 1h 明细与 `thinking_tokens` |
| Anthropic × `openinference` | 6（同上） | 6 | 6 | **6 / 6** | **2.0×**（全部在同一条 trace 内） | ⚠️ 客户端单侧 token 全部正确，但因 SDK 透传 `traceparent` 给代理，叠加 LiteLLM OTel 后同一条 trace 内变为 2 份用量 |
| OpenAI × `openllmetry` | 4（`chat/cached`, `chat/reasoning`, `chat_stream_no_usage/cached`, `async_chat/cached`） | 3（`no_usage` 为 0） | 4 | **3 / 3** | 非空场景 **2.0×**（同 trace）；`no_usage` 为 **1.0×**（仅代理有） | ⚠️ `no_usage` 场景下代理替上游注入 `include_usage` 但剥离客户端末包，故代理记准、客户端记空 |
| OpenAI × `openinference` | 4（同上） | 3（`no_usage` 为 0） | 4 | 0 / 3 | 全局汇总 **2.0×**（分属两条独立 trace）；`no_usage` 为 **1.0×** | ⚠️ 客户端单侧非空场景全对，但未向代理注入 `traceparent`；同一后端下全局成本仍翻倍 |
| Gemini × `openinference`（默认 `run_case.py`） | 2（`generate/thinking`, `async_generate/thinking`） | 0 | 0 | 0 | — | ❌ 全部报 `ClientError: 405 None. {'detail': 'Method Not Allowed'}`（见发现 #2） |

---

## 3. 发现清单（按重要程度编号）

### 发现 #1：Gemini 原生流式端点（`agenerate_content_stream`）在 LiteLLM OTel Span 中成本为 `$0.0`（实测）
- **现象**：通过 `/v1beta/models/gemini-2.5-pro:streamGenerateContent` 调用时，Postgres `"LiteLLM_SpendLogs".spend` 记账正确（`cached` `$0.0033475`、`thinking` `$0.00915`；注：SpendLogs 落库为本测试实测，wave 2 审核未独立复跑带 DB 模式），但同一请求的 `metadata.cost_breakdown` 与 LiteLLM 发出的 OTel span 中 `gen_ai.cost.input_cost`、`gen_ai.cost.output_cost`、`gen_ai.cost.total_cost`、`gen_ai.cost.original_cost` 全部为 **`0.0`**（0.000×），且 `llm.is_streaming` 被误标为 `"False"`。开启 `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental` 后问题依旧。
- **对照**：同一模型经非流式 `/v1beta/models/...:generateContent` 或 OpenAI 兼容端点 `/v1/chat/completions`（流式与非流式）均正常输出 `gen_ai.cost.total_cost`。
- **代码根因（实测对照源码）**：`litellm/proxy/pass_through_endpoints/llm_provider_handlers/gemini_passthrough_logging_handler.py:338-344` 直接调用 `litellm.completion_cost(...)` 并将结果写入 `kwargs["response_cost"]`，绕过了 `logging_obj.response_cost_calculator(...)`，因此从未调用 `logging_obj.set_cost_breakdown(...)`。而 OTel 回调（`litellm/integrations/opentelemetry.py:2535-2543`）仅读取 `standard_logging_payload["cost_breakdown"]`，导致整组 `gen_ai.cost.*` 全为 `0.0`。
- **影响范围**：仅影响 Gemini **原生流式**接口且依赖 LiteLLM 导出的 OTel span 计算成本的下游；使用 LiteLLM 自带看板或 `LiteLLM_SpendLogs` 的用户不受此项影响。

### 发现 #2：`google-genai` 3.x 默认客户端直接连 LiteLLM Proxy 报 `405 Method Not Allowed`（实测）
- **现象**：使用当前最新 `google-genai==3.6.1` 按标准方式配置 `HttpOptions(base_url="http://127.0.0.1:41000")` 发起 `generate_content` 时，SDK 默认请求 `POST /v1/models/gemini-2.5-pro:generateContent`，LiteLLM Proxy 返回：
  ```text
  google.genai.errors.ClientError: 405 None. {'detail': 'Method Not Allowed'}
  ```
- **原因（实测对照源码）**：`litellm/proxy/google_endpoints/endpoints.py:195-263` 仅注册了 `/v1beta/models/{model_name:path}:generateContent`、`/models/{model_name:path}:generateContent`（及对应 `:streamGenerateContent`），未注册 `/v1/models/...`。只有显式设置 `api_version="v1beta"` 才能打通。

### 发现 #3：LiteLLM OTel Span 缺失缓存与推理 token 标准字段；即使开启 `gen_ai_latest_experimental` 仍有三处缺陷（实测）
- **默认模式（`callbacks: ["otel"]`）**：
  1. `litellm_request` span 的 `gen_ai.usage.*` **只输出** `input_tokens`、`output_tokens`、`total_tokens`，**完全不输出** `gen_ai.usage.cache_read.input_tokens`、`gen_ai.usage.cache_write.input_tokens`、`gen_ai.usage.reasoning.output_tokens`。缓存与推理 token 仅存在于 Python `repr` 字符串 `metadata.usage_object`（单引号 + `None`，不是合法 JSON）。
  2. 在所有非 `/v1/chat/completions` 的原生端点（Anthropic `/v1/messages`、OpenAI `/v1/responses`、Gemini `/v1beta/models/...`）上，`gen_ai.system` 为空字符串 `""`，且子 span `raw_gen_ai_request` 出现 `llm.None.id` / `llm.None.usage` / `llm.None.model` 等无效前缀键。
  3. 自定义成本属性存在父子重叠：`gen_ai.cost.input_cost` 已包含 `gen_ai.cost.cache_creation_cost` 与 `gen_ai.cost.cache_read_cost`，`gen_ai.cost.output_cost` 已包含 `gen_ai.cost.reasoning_cost`。若下游将 `gen_ai.cost.*` 求和会重复计费（推断，基于实测数值关系，如 `cache_write` 下 `input_cost=0.007236`、`cache_creation_cost=0.007125`、`output_cost=0.001665`、`total_cost=0.008901`）。
- **开启 `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental` 后（实测）**：
  - Span 名切换为 `chat <model>`（`SPAN_KIND_CLIENT`）并移除 `raw_gen_ai_request`，但存在三处明确缺陷：
    1. **OpenAI 缓存读取丢失**：`openai/chat/cached` 与 `openai/responses/cached` 虽然算出了 `gen_ai.cost.cache_read_cost: 0.00024`，却**未输出 `gen_ai.usage.cache_read.input_tokens`**（源码 `litellm/integrations/opentelemetry_utils/gen_ai_semconv.py:203-206` 只读顶层 `usage.get("cache_read_input_tokens")`，未读取 OpenAI 的 `prompt_tokens_details.cached_tokens`）。相比之下 Anthropic 与 Gemini 有顶层键，因此能输出 `gen_ai.usage.cache_read.input_tokens`。
    2. **Anthropic 缓存写入使用非规范字段名**：输出 `gen_ai.usage.cache_creation.input_tokens: 1900`，而非 OTel GenAI 规范的 `gen_ai.usage.cache_write.input_tokens`（与 tracecheck 发现 #3 同类问题），且不携带 5m/1h TTL 拆分字段。
    3. **全部三家均无 reasoning token 字段**：Anthropic thinking、OpenAI reasoning、Gemini thinking 均**完全不输出 `gen_ai.usage.reasoning.output_tokens`**（仅输出 `gen_ai.cost.reasoning_cost`）。
    4. 原生端点（`/v1/messages`、`/v1/responses`、`/v1beta/models/...`）的 `gen_ai.provider.name` 仍为空字符串 `""`。

### 发现 #4：部署配置注意——当客户端插桩和网关 OTel 回调同时开启并发往同一后端时，同一收集器出现 2×–3× 重复用量 span（span 数实测，后端成本影响为推断）
- **说明**：这是部署配置叠加问题，而非 LiteLLM 自身缺陷。
- **现象（实测）**：当客户端与 LiteLLM Proxy 同时向同一 OTLP 收集器发送 trace 时：
  - Anthropic + OpenLLMetry：客户端已有 Anthropic SDK 原生 span + OpenLLMetry span 两份用量，且 SDK 注入的 `traceparent` 被 LiteLLM 继承，导致**同一条 trace 内出现 3 个带完整用量的 span（3.0×）**（6/6 场景实测共享 `trace_id`）。
  - Anthropic + OpenInference：客户端 1 份 + LiteLLM 1 份，同样 6/6 共享 `trace_id`，**同一条 trace 内 2.0×**。
  - OpenAI + OpenLLMetry：3/3 非空场景共享 `trace_id`，**同一条 trace 内 2.0×**；OpenAI + OpenInference 不共享 `trace_id`（0/3），但全局按项目汇总仍为 **2.0×**。
- **对后端成本的影响（推断，未接后端实测）**：最终是否重复计费取决于下游后端是否对同 trace 父子 span 去重——例如 wave 1 实测表明 **MLflow** 会对父子嵌套 span 做 trace 级去重，而 **Phoenix / Langfuse** 不会去重（见 README #20），在后两者中单 trace 与全局成本将翻倍或变三倍。

### 发现 #5：OpenAI 不带 `include_usage` 的流式请求，LiteLLM 代理侧精准计费但向客户端剥离 usage（实测，正面设计+双面影响）
- **现象**：客户端向 `/v1/chat/completions` 发送 `stream=True` 且**不带** `stream_options={"include_usage": true}` 时：
  - 上游 `mock_openai` 实测收到 `stream_options: {"include_usage": true}`（LiteLLM 自动注入）。
  - LiteLLM 自己的 Postgres `LiteLLM_SpendLogs` 与 OTel span 均准确记下完整 token 与成本（`cached`: 2006/300/`$0.0033475`；`reasoning`: 120/900/`$0.009150`，1.000×）。
  - 发回客户端的 SSE 流中不包含 usage chunk（`stream_usages: []`），因此客户端的 OpenLLMetry / OpenInference 插桩依然记为 0 个 usage span（`$0`）。这避免了破坏不期待末包 usage 的旧客户端，但也导致「网关账单有数、客户端链路看板为 `$0`」的口径分裂。

### 发现 #6：按文档另装 `prisma`（或装 `litellm[extra-proxy]`）解析到 `prisma==0.15.0` 时，源码仍 `import prisma.builder`（源码 + wheel 核对；启动崩溃为本测试实测）
- **现象**：`litellm[proxy]` 本身**不依赖** `prisma`；`prisma>=0.11.0,<1.0` 声明在 `extra-proxy` 中（包元数据 `METADATA` 第 37 行）。按文档另装 `prisma` 或安装 `litellm[extra-proxy]` 时，会解析到 `prisma==0.15.0`（其 wheel 里已改为 `prisma/_builder.py`，移除了 `prisma.builder`），而 `litellm/proxy/db/prisma_engine.py:71` 仍写 `from prisma.builder import dumps`。在本地配置 `DATABASE_URL` 启动 proxy 时在连接数据库阶段直接崩溃退出：
  ```text
  File ".../litellm/proxy/db/prisma_engine.py", line 71, in initialize_query_engine
      from prisma.builder import dumps
  ModuleNotFoundError: No module named 'prisma.builder'
  ERROR:    Application startup failed. Exiting.
  ```
- **规避与限定**：钉死 `prisma==0.11.0` 后重新执行 `prisma generate` 可正常启动。注：官方 Docker 镜像中固定的是哪个 `prisma` 版本本次未核对，不应外推为官方 Docker 镜像带数据库必崩。

### 发现 #7：`forward_client_headers_to_llm_api: true` 在 Gemini 原生 `/v1beta` 端点未生效（实测）
- **现象**：在开启 `general_settings.forward_client_headers_to_llm_api: true` 后，Anthropic `/v1/messages`、OpenAI `/v1/chat/completions`、OpenAI `/v1/responses` 以及 Gemini 经 `/v1/chat/completions` 均将自定义请求头 `x-tracecheck-scenario` 原样透传至上游 mock；但 Gemini 原生 `/v1beta/models/...:generateContent` 与 `:streamGenerateContent`（`agenerate_content` / `agenerate_content_stream`）上游均收到 `header_scenario: null`。

### 附注（边缘情况，不进对外结论）：仅在上游复用响应 ID 时，`SpendLogs` 主键冲突会静默丢弃记录（本测试的 mock 就是这样）（实测）
- **背景与现象**：本仓库 `mock_gemini.py` 固定返回 `"responseId": "mock-resp"`，而真实 Gemini 与 Anthropic API 响应 ID 均为全局唯一。连续两次对 mock 发起 `gemini-2.5-pro` 调用后，LiteLLM OTel 发出 **2 条** `litellm_request` span，但 Postgres `"LiteLLM_SpendLogs"`（`schema.prisma` 定义 `request_id String @id`）仅写入 **1 条**记录，第 2 次因主键冲突被静默丢弃且无显著告警。
- **限定（推断）**：此现象由 mock 固定 ID 触发，不适用于真实主流官方 API，仅在对接未生成唯一响应 ID 的自托管推理引擎或自定义兼容网关时属于边缘风险。

### 正面亮点（实测）
- **SpendLogs 计费引擎整体准确度极高**：在全部 35 个成功请求中（覆盖 Anthropic 5m 缓存写入、1h 缓存写入 2× 定价、5m+1h 混合写入分档、流式 `output_only` 与 `cumulative`、流式 1h 缓存写入、extended thinking；OpenAI 缓存包含语义、reasoning 包含语义、无 `include_usage` 流式、Responses API；Gemini 缓存与 thinking 外加语义 `candidates + thoughts = 900`），Postgres `"LiteLLM_SpendLogs"` 与 `/spend/logs` 的 token 数和美元成本 **35 / 35 全部 1.000× 精确匹配真值**。
- **透传保留上游完整 usage**：经 `/v1/messages` 返回客户端的响应完整保留 `cache_creation.ephemeral_1h_input_tokens` / `ephemeral_5m_input_tokens` 与 `output_tokens_details.thinking_tokens`，未发生代理截断。

---

## 4. 测试局限

1. **Mock 上游与单 worker 环境**：全部流量打向本仓库本地 mock（无真实 API 调用），LiteLLM Proxy 以 `--num_workers 1` 单进程运行；未测试多 worker 并发或 Redis 分布式队列下的 spend 汇总。
2. **未测流中途断连与超大载荷**：网关测试聚焦于协议要求的 token/cost 计费准确性与 OTel span 字段；未覆盖客户端中途取消流、上游断网截断（对应 tracecheck 发现 #9）以及 >4 MiB 大载荷 OTLP 导出（对应发现 #10）。
3. **OTel 下游后端二次计价未接入实测**：本报告直接解析 LiteLLM 发出的原始 OTLP span 属性（[otlp_receiver.py](otlp_receiver.py)），未将 LiteLLM OTel span 再次导入 Phoenix / Langfuse 观察其二次解析计价行为（相关风险均在发现 #3、#4 中标注为「推断」）。
4. **Gemini 原生 `/v1beta` 场景切换借助测试侧回退**：因发现 #7（`/v1beta` 未转发 `x-tracecheck-scenario`），测试脚本在确认该头未透传后，在 mock 包装层按场景控制文件切换 `cached`/`thinking` 响应，未修改仓库原有 `mock_gemini.py`。

---

## 5. 可复现脚本与配置

本目录保留全部复现所需文件：
- [config.yaml](config.yaml)：LiteLLM Proxy 模型路由、OTel 回调与 Postgres 配置
- [otlp_receiver.py](otlp_receiver.py)：本地 OTLP/HTTP protobuf/JSON span 捕获器
- [start_backends.py](start_backends.py)：启动三家 mock（41001–41003）与 OTLP 接收器（41018）
- [run_tests.py](run_tests.py) & [run_db_exact.py](run_db_exact.py)：36 个网关场景 + 重复 `request_id` 验证（含 10s SpendUpdateQueue 精确落库对齐）
- [run_instrumentors.py](run_instrumentors.py)：`openllmetry` / `openinference` 客户端插桩经由 LiteLLM Proxy 的对比测试
- [test_semconv_optin.py](test_semconv_optin.py)：`OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental` 模式下 OTel 属性验证
