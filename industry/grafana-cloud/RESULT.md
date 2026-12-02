English | [中文](RESULT.zh-CN.md)

# Grafana Cloud (Managed Tempo + Prometheus/Mimir + OpenLIT Metrics Stack) Test Report

> **Unresolved (review status)**: This directory was empty during `industry/REVIEW-wave2.md` (`VERDICT: REDO`). This report contains Grafana Cloud measurements produced afterward by another agent and **has not yet been reviewed by devin**. Until devin review passes, the newly measured Grafana Cloud findings here (dropping 4 GenAI content keys, 15 MiB mapped to 429, 200 PartialSuccess, etc.) are **held from external publication**.

> Role: Managed cloud observability platform (data layer for Grafana Cloud AI Observability: OTLP HTTP gateway → managed Tempo + managed Prometheus/Mimir, paired with OpenLIT SDK exporting traces and metrics).
> Test date: 2026-12-01. All conclusions are explicitly labeled **measured** or **inferred**. All credentials were read in memory only from a local credentials file and were never printed, logged, or written to any file.

---

## 1. Service, Versions, and Test Setup

- **Cloud instance and measured versions** (read via Grafana HTTP API `/api/health` and datasource proxy `/api/status/buildinfo`):
  - **Grafana Cloud instance**: `https://<stack>.grafana.net` (region `prod-ca-east-0`, OTLP instance ID `<instance-id>`)
  - **Grafana**: `13.4.0-44540513276` (commit `eddf4687059dd90e9537491a3c013d64c44e68c9`)
  - **Managed Tempo**: `weekly-r279-a88a0b47` (Go `1.27.3`, datasource UID `grafanacloud-traces`)
  - **Managed Prometheus / Mimir**: `Grafana Mimir r419-3ad3ca3a` (Go `1.27.3`, datasource UID `grafanacloud-prom`)
  - **Managed Loki** (used to check whether dropped content attributes were routed to logs): datasource UID `grafanacloud-logs`
- **Ingest and readback configuration**:
  - **OTLP ingest endpoint**: `https://otlp-gateway-prod-ca-east-0.grafana.net/otlp` (HTTP only: `/v1/traces` and `/v1/metrics`; Basic Auth with instance ID `<instance-id>` as username and `GRAFANA_OTLP_TOKEN` as password)
  - **Readback APIs**: Grafana HTTP API (`Bearer GRAFANA_READ_TOKEN`, Viewer-role service account):
    - Datasource discovery: `GET /api/datasources` (HTTP 200)
    - Tempo readback: `GET /api/datasources/proxy/uid/grafanacloud-traces/api/v2/traces/{trace_id}` (JSON and `Accept: application/protobuf`), TraceQL search `GET /api/datasources/proxy/uid/grafanacloud-traces/api/search`
    - Prometheus/Mimir readback: `GET /api/datasources/proxy/uid/grafanacloud-prom/api/v1/query`, `POST /api/ds/query` (unified query API, HTTP 200)
  - **Isolation strategy**: Each run uses a unique `service.name` (`gc-<run_id>-<slug>`). Local mock providers bind exclusive ports `45000–45099` (Anthropic `45011`, OpenAI `45012`, Gemini `45013`, large payload `45014`). No real LLM APIs were called and no Docker containers were started.
- **Client Python package versions** (measured in isolated `uv` virtual environments):
  - Provider SDKs: `anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1`
  - OTel SDK: `opentelemetry-sdk==1.45.2`, `opentelemetry-exporter-otlp-proto-http==1.45.2`, `opentelemetry-exporter-otlp-proto-grpc==1.45.2`
  - OpenLLMetry: `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`, `opentelemetry-instrumentation-google-generativeai==0.63.1`
  - OpenInference: `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7`
  - OpenLIT: `openlit==1.45.0` (because `openlit 1.45.0` declares `anthropic<1.0` and `openai<3.0`, latest SDKs were forced via `uv pip install --override` with [`overrides.txt`](overrides.txt), and `openlit.init()` was configured with `disable_metrics=False` to export metrics to Mimir)
- **OpenLIT price table source and measured unit prices** (the OpenLIT client SDK fetches official `pricing.json`, computes cost client-side, and writes span `gen_ai.usage.cost` and metric `gen_ai.usage.cost` → Mimir `gen_ai_usage_cost_USD_*`; Grafana Cloud itself does not re-price):
  - `claude-sonnet-4-5`: input `$3.00/M`, output `$15.00/M`, cacheRead `$0.30/M`, cacheCreation `$3.75/M` (**no 1-hour cache write rate**)
  - `gpt-5`: input `$1.25/M`, output `$10.00/M`, cacheRead `$0.125/M`
  - `gemini-2.5-pro`: input `$1.25/M`, output `$10.00/M`, cacheRead `$0.125/M`, cacheCreation `$1.25/M`
- **Reproduction scripts and raw outputs** (all in `industry/grafana-cloud/`):
  - [`overrides.txt`](overrides.txt): Latest SDK override list for OpenLIT
  - [`gc_common.py`](gc_common.py): Safe credential loading and OTLP/Grafana API + Tempo/PromQL helpers
  - [`run_one.py`](run_one.py): Isolated single-scenario runner (captures and exports traces + OpenLIT metrics)
  - [`test_llm_cloud.py`](test_llm_cloud.py) → `raw_llm_sent.json`, `raw_llm_results.json` (full sent/readback data for 33 LLM scenarios)
  - [`test_limits_cloud.py`](test_limits_cloud.py) → `raw_limits_results.json` (key-name dropping, UTF-8 truncation, gRPC probe, HTTP payload limits, real large-payload and batch tests)
  - [`test_limits_followup.py`](test_limits_followup.py) → `raw_limits_followup.json` (6 MB multi-attribute trace, `payload/text_8m` re-tests, and TraceQL checks)
  - [`analyze.py`](analyze.py): Ground-truth comparison and summary script

---

## 2. Scenario × Instrumentation Results

> Abbreviations: `in` = input tokens; `cr` = cache_read; `cw` = cache_write / cache_creation; `1h` = 1h cache write breakdown; `out` = output tokens; `reas` = reasoning/thinking; `tot` = total tokens (`gen_ai.client.token.usage` in OpenLIT). `openllmetry` and `openinference` send traces only; Grafana Cloud does not perform server-side pricing, so cost and metric columns are `N/A`. With OpenLIT metrics enabled, the Mimir PromQL metrics are `gen_ai_client_token_usage_sum{gen_ai_token_type="input|output"}` and `gen_ai_usage_cost_USD_sum`.

### 2.1 Anthropic (Model `claude-sonnet-4-5`, 18 Isolated Scenarios)

| Scenario | Instrumentation Stack | Stored / Sent Spans (Tempo Traces) | Tempo Readback Token Fields (`in / cr / cw / 1h / out / reas / tot`) | Mimir PromQL Metrics (`in / out` tokens; `cost`) | Ground Truth (`in / cr / cw / 1h / out / reas`; `cost`) | Content Attribute Changes (Tempo measured) | Verdict |
|---|---|---:|---|---|---|---|---|
| `create/cache_write` | `openllmetry` | 2 / 2 (2 traces, #1) | OLLM: `1937/0/1900(creation)/—/111/—/2048`<br>SDK: `1937/0/1900(write)/—/111/—/—` | N/A | `1937/0/1900/0/111/0`; `$0.008901` | `gen_ai.system_instructions`(8733B), `gen_ai.input.messages`(64B), `gen_ai.output.messages`(102B) **all dropped** | ⚠️ Tokens preserved 100%; 2× duplicate spans passed through; all GenAI content attributes dropped |
| `create/cache_read` | `openllmetry` | 2 / 2 (2 traces, #1) | OLLM: `1954/1900/13(creation)/—/123/—/2077`<br>SDK: `1954/1900/13(write)/—/123/—/—` | N/A | `1954/1900/13/0/123/0`; `$0.00258675` | Same (all 3 GenAI content attributes dropped) | ⚠️ Lossless tokens; 2× duplicates passed through; all content dropped |
| `create_stream/cumulative` | `openllmetry` | 2 / 2 (2 traces, #1) | OLLM: `1954/1900/13/—/124(#2)/—/2078`<br>SDK: `1954/1900/13/—/123/—/—` | N/A | `1954/1900/13/0/123/0`; `$0.00258675` | Same (all 3 GenAI content attributes dropped) | ⚠️ Lossless tokens; #1/#2 passed through; all content dropped |
| `create/thinking` | `openllmetry` | 2 / 2 (2 traces, #1) | OLLM: `29/0/0/—/800/—(#4)/829`<br>SDK: `29/0/0/—/800/650/—` | N/A | `29/0/0/0/800/650`; `$0.012087` | Same (all 3 GenAI content attributes dropped) | ⚠️ Lossless tokens; #1/#4 passed through; all content dropped |
| `create/cache_write_1h` | `openllmetry` | 2 / 2 (2 traces, #1) | OLLM: `1937/0/1900/—/111/—/2048`<br>SDK: `1937/0/1900/1900(private)/111/—/—` | N/A | `1937/0/1900/1900/111/0`; `$0.013176` | Same (all 3 GenAI content attributes dropped) | ⚠️ Lossless tokens (incl. private SDK 1h field); all content dropped |
| `create/cache_write` | `openinference` | 1 / 1 (1 trace) | `1937 / — / 1900 / — / 111 / — / 2048` (`llm.token_count.*`) | N/A | `1937/0/1900/0/111/0`; `$0.008901` | `input.value`(8939→2048B, **invalid JSON**) + `llm.input_messages.0...text`(8700→2048B) | ⚠️ Tokens 100% accurate and lossless; content truncated to 2048B and JSON corrupted |
| `create/cache_read` | `openinference` | 1 / 1 (1 trace) | `1954 / 1900 / 13 / — / 123 / — / 2077` | N/A | `1954/1900/13/0/123/0`; `$0.00258675` | Same (truncated to 2048B; `input.value` invalid JSON) | ⚠️ Accurate lossless tokens; content truncated and corrupted |
| `create_stream/cumulative` | `openinference` | 1 / 1 (1 trace) | `1954 / 1900 / 13 / — / 123 / — / 2077` | N/A | `1954/1900/13/0/123/0`; `$0.00258675` | Same | ⚠️ Accurate lossless tokens; content truncated and corrupted |
| `create/thinking` | `openinference` | 1 / 1 (1 trace) | `29 / — / — / — / 800 / 650 / 829` | N/A | `29/0/0/0/800/650`; `$0.012087` | Same | ⚠️ Accurate lossless tokens; content truncated and corrupted |
| `create/cache_write_1h` | `openinference` | 1 / 1 (1 trace) | `1937 / — / 1900 / —(#8) / 111 / — / 2048` | N/A | `1937/0/1900/1900/111/0`; `$0.013176` | Same | ⚠️ Lossless tokens (no 1h tier, #8); content truncated and corrupted |
| `create/cache_write` | `openlit` (default SDK 2.15) | **2 / 2** (1 trace parent-child) | OpenLIT: `37/0/1900(creation)/—/111/—/148`<br>SDK: `1937/0/1900(write)/—/111/—/—` | **`in=37` (0.019×), `out=111`**<br>cost: **`$0.008901`** (1.000×), cnt=1 | `1937/0/1900/0/111/0`; `$0.008901` | `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions` all dropped | ❌ **#18 pollutes Mimir metrics**: input tokens miss 98.1% (37 vs. 1937) while cost is 1.00× (self-contradictory); conflicting parent/child spans in Tempo |
| `create/cache_read` | `openlit` (default SDK 2.15) | **2 / 2** (1 trace parent-child) | OpenLIT: `41/1900/13(creation)/—/123/—/164`<br>SDK: `1954/1900/13(write)/—/123/—/—` | **`in=41` (0.021×), `out=123`**<br>cost: **`$0.00258675`** (1.000×), cnt=1 | `1954/1900/13/0/123/0`; `$0.00258675` | Same (all 3 GenAI content attributes dropped) | ❌ **#18 pollutes Mimir metrics**: input tokens miss 97.9% (41 vs. 1954) while cost is 1.00×; conflicting spans in Tempo |
| `create_stream/cumulative` | `openlit` (default SDK 2.15) | **2 / 2** (1 trace parent-child) | OpenLIT: `41/1900/13/—/123/—/164`<br>SDK: `1954/1900/13/—/123/—/—` | **`in=41` (0.021×), `out=123`**<br>cost: **`$0.00258675`** (1.000×), cnt=1 | `1954/1900/13/0/123/0`; `$0.00258675` | Same | ❌ Same (stream output is 123 with no +1, but Mimir input tokens miss 97.9%) |
| `create/thinking` | `openlit` (default SDK 2.15) | **2 / 2** (1 trace parent-child) | OpenLIT: `29/0/0/—/800/—/829`<br>SDK: `29/0/0/—/800/650/—` | `in=29, out=800`<br>cost: `$0.012087` (1.000×), cnt=1 | `29/0/0/0/800/650`; `$0.012087` | Same | ⚠️ Mimir tokens/cost accurate; OpenLIT drops reasoning and Tempo stores duplicate spans |
| `create/cache_write_1h` | `openlit` (default SDK 2.15) | **2 / 2** (1 trace parent-child) | OpenLIT: `37/0/1900/—/111/—/148`<br>SDK: `1937/0/1900/1900(private)/111/—/—` | **`in=37` (0.019×), `out=111`**<br>cost: **`$0.008901` (0.6755×)**, cnt=1 | `1937/0/1900/1900/111/0`; `$0.013176` | Same | ❌ **Double distortion**: Mimir input tokens only 1.9%, and 1h cache priced at 5m rate (**cost undercounted by 32.45%**) |
| `create/cache_write_mixed` | `openlit` (default SDK 2.15) | **2 / 2** (1 trace parent-child) | OpenLIT: `37/0/1900/—/111/—/148`<br>SDK: `1937/0/1900/1500+400(private)/111/—/—` | **`in=37` (0.019×), `out=111`**<br>cost: **`$0.008901` (0.7251×)**, cnt=1 | `1937/0/1900/1500/111/0`; `$0.012276` | Same | ❌ Mimir input tokens only 1.9%; mixed TTL priced entirely at 5m rate (**cost undercounted by 27.49%**) |
| `create/cache_read` | `openlit` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 (1 trace) | OpenLIT: `41/1900/13/—/123/—/164` | **`in=41` (0.021×), `out=123`**<br>cost: `$0.00258675` (1.000×), cnt=1 | `1954/1900/13/0/123/0`; `$0.00258675` | Same | ❌ Disabling SDK tracing removes the duplicate Tempo span, but Mimir input tokens still miss 97.9% (confirms native SDK emits no metrics) |
| `create/cache_write_1h` | `openlit` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 (1 trace) | OpenLIT: `37/0/1900/—/111/—/148` | **`in=37` (0.019×), `out=111`**<br>cost: **`$0.008901` (0.6755×)**, cnt=1 | `1937/0/1900/1900/111/0`; `$0.013176` | Same | ❌ Same, and disabling SDK tracing also removes the only private 1h TTL attribute in Tempo |

### 2.2 OpenAI (Model `gpt-5`, 11 Isolated Scenarios)

| Scenario | Instrumentation Stack | Stored / Sent Spans | Tempo Readback Token Fields (`in / cr / out / reas / tot`) | Mimir PromQL Metrics (`in / out` tokens; `cost`) | Ground Truth (`in / cr / out / reas`; `cost`) | Content Attribute Changes (Tempo measured) | Verdict |
|---|---|---:|---|---|---|---|---|
| `chat/cached` | `openllmetry` | 1 / 1 | `2006 / 1920 / 300 / 0(reasoning_tokens) / 2306` | N/A | `2006 / 1920 / 300 / 0`; `$0.0033475` | `gen_ai.input.messages`(8828B), `gen_ai.output.messages`(102B) **all dropped** | ⚠️ Accurate lossless tokens; all GenAI content attributes dropped |
| `chat/reasoning` | `openllmetry` | 1 / 1 | `120 / 0 / 900 / 640(non-spec reasoning_tokens) / 1020` | N/A | `120 / 0 / 900 / 640`; `$0.00915` | Same (all dropped) | ⚠️ Lossless tokens (non-spec reasoning key preserved verbatim); all content dropped |
| `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | `{}` (no token fields, #13 passed through) | N/A | API returned no usage | Same (all dropped) | ⚠️ Passed through with no usage; all content dropped |
| `chat/cached` | `openinference` | 1 / 1 | `2006 / 1920 / 300 / 0 / 2306` (`llm.token_count.*`) | N/A | `2006 / 1920 / 300 / 0`; `$0.0033475` | `input.value`(8802→2048B, invalid JSON) + `llm.input_messages.0`(8700→2048B) | ⚠️ Accurate lossless tokens; content truncated to 2048B |
| `chat/reasoning` | `openinference` | 1 / 1 | `120 / 0 / 900 / 640 / 1020` | N/A | `120 / 0 / 900 / 640`; `$0.00915` | Same | ⚠️ Accurate lossless tokens; content truncated to 2048B |
| `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | `{}` (no token fields, #13 passed through) | N/A | API returned no usage | Same | ⚠️ Passed through with no usage; content truncated to 2048B |
| `chat/cached` | `openlit` | 1 / 1 | `2006 / 1920 / 300 / — / 2306`; `cost=0.0033475` | **`in=2006, out=300`**<br>cost: **`$0.0033475`** (1.000×) | `2006 / 1920 / 300 / 0`; `$0.0033475` | `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions` all dropped | ✅ Metrics, tokens, and cost all exact (correctly subtracts cached subset); content attributes dropped by cloud |
| `chat/reasoning` | `openlit` | 1 / 1 | `120 / 0 / 900 / — / 1020`; `cost=0.00915` | **`in=120, out=900`**<br>cost: **`$0.00915`** (1.000×) | `120 / 0 / 900 / 640`; `$0.00915` | Same | ⚠️ Mimir tokens/cost exact; Chat path omits reasoning field; all content dropped |
| `chat_stream_no_usage/cached` | `openlit` | 1 / 1 | **`4359 / — / 5 / — / 4364`**; `cost=0.00549875` | **`in=4359, out=5`**<br>cost: **`$0.00549875`** | API no usage (tiktoken 1802/2; cached truth `$0.0033475`) | Same | ❌ **#19 pollutes Mimir metrics**: fabricates tokens via `ceil(len/2)` when usage is absent and writes uncached cost to Prometheus (**1.643×** cached truth), with no estimate label |
| `chat_stream_usage/cached` | `openlit` | 1 / 1 | `2006 / 1920 / 300 / — / 2306`; `cost=0.0033475` | **`in=2006, out=300`**<br>cost: **`$0.0033475`** (1.000×) | `2006 / 1920 / 300 / 0`; `$0.0033475` | Same | ✅ Metrics and cost exact with `include_usage`; all content dropped |
| `responses/reasoning` | `openlit` | 1 / 1 | `120 / 0 / 900 / 640(non-spec reasoning_tokens) / 1020`; `cost=0.00915` | **`in=120, out=900`**<br>cost: **`$0.00915`** (1.000×) | `120 / 0 / 900 / 640`; `$0.00915` | `gen_ai.input.messages`(64B), `gen_ai.output.messages`(107B) all dropped | ⚠️ Mimir tokens/cost exact; span uses non-spec reasoning key; all content dropped |

### 2.3 Gemini (Model `gemini-2.5-pro`, 4 Isolated Scenarios)

| Scenario | Instrumentation Stack | Stored / Sent Spans | Tempo Readback Token Fields (`in / cr / out / reas / tot`) | Mimir PromQL Metrics (`in / out` tokens; `cost`) | Ground Truth (`in / cr / out / reas`; `cost`) | Content Attribute Changes (Tempo measured) | Verdict |
|---|---|---:|---|---|---|---|---|
| `generate/thinking` | `openinference` | 1 / 1 | `120 / — / 900 / 640 / 1020` (`llm.token_count.*`) | N/A | `120 / 0 / 900 / 640`; `$0.00915` | `input.value`(8849→2048B, invalid JSON) + `llm.input_messages.0`(8700→2048B) | ⚠️ Tokens 100% accurate and lossless; content truncated to 2048B |
| `generate/thinking` | `openllmetry` | 1 / 1 | `120 / — / 900 / 640(reasoning_tokens) / 1020` | N/A | `120 / 0 / 900 / 640`; `$0.00915` | `gen_ai.input.messages`(64B), `gen_ai.output.messages`(102B), `gen_ai.system_instructions`(8733B) all dropped | ⚠️ Accurate tokens (non-spec reasoning key preserved verbatim); all content dropped |
| `generate/cached` | `openlit` | 1 / 1 | `2006 / 1920 / 300 / — / 2306`; `cost=0.0033475` | **`in=2006, out=300`**<br>cost: **`$0.0033475`** (1.000×) | `2006 / 1920 / 300 / 0`; `$0.0033475` | Same (all dropped) | ✅ Metrics and cost exact for cached scenario; all content dropped |
| `generate/thinking` | `openlit` | 1 / 1 | `120 / 0 /` **`260`** `/ 640(reasoning_tokens) /` **`380`**; `cost=0.00275` | **`in=120, out=260` (0.289×)**<br>cost: **`$0.00275` (0.3005×)** | `120 / 0 / 900 / 640`; `$0.00915` | Same (all dropped) | ❌ **Severe token and cost undercounting**: Mimir drops all 640 thinking tokens; output undercounted by 71.1%, **cost undercounted by 69.95%** |

### 2.4 OTLP Gateway and Managed Tempo Payload Limits, Key Filtering, and UTF-8 Truncation (measured)

| Test Case | Protocol / Processor | Sent Payload Size | HTTP Status and Exact Error Response | Tempo Stored / Sent | Readback Attribute Behavior | Verdict |
|---|---|---:|---|---:|---|---|
| OTLP/gRPC probe (`:443`) | gRPC / Simple | 1 tiny span | `StatusCode.UNAVAILABLE: ipv4:15.156.241.132:443: Cannot check peer: missing selected ALPN property.` | 0 / 1 | — | ❌ Confirmed HTTP-only; OTLP/gRPC unsupported |
| Key-drop probe (15 keys, each 16 B pure ASCII) | HTTP / raw POST | 823 B | `HTTP 200` | 1 / 1 | **4 keys silently dropped**: `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions`, `gen_ai.tool.definitions`; remaining 11 keys (incl. `gen_ai.prompt`, `input.value`, `llm.input_messages.0.message.content`) all kept | ❌ **Explicitly drops OTel GenAI content attributes by key name**, regardless of size |
| Length truncation & UTF-8 boundary probe | HTTP / raw POST | 20,842 B | `HTTP 200` | 1 / 1 | `s_2048`/`s_2049`/`s_5000` all truncated to **2048 B**; `zh_cut_2bytes`, `zh_cut_1byte`, `emoji_cut_3bytes` raw Protobuf are all **invalid UTF-8** (trailing bytes `e4b8`/`e4`/`f09f98`); JSON API ends with ``/``/`` | ❌ Production managed Tempo has a `2048 B` non-UTF-8-safe byte truncation bug (`grafana/tempo#8467`) |
| Synthetic single attr `1 / 4 / 5 / 10 MiB` (uncompressed) | HTTP / raw POST | 1.0–10.0 MiB | All `HTTP 200` (`\n\x00`) | All 1 / 1 | `big_attr` truncated to 2048 B and stored | ✅ Single-attribute requests up to 10 MiB pass gateway and store truncated |
| Synthetic single attr `15.0 MiB` (uncompressed) | HTTP / raw POST | 15,728,857 B | **`HTTP 429`**: `rpc error: code = ResourceExhausted desc = grpc: received message larger than max (15728863 vs. 15728640)` | 0 / 1 | — | ❌ Hits internal gateway-to-Tempo gRPC **`15 MiB` (15,728,640 B)** limit, mapped to retryable 429 |
| Synthetic single attr `20.0 MiB` (uncompressed & gzip) | HTTP / raw POST | raw 20.0 MiB (gzip only **20,655 B**) | **`HTTP 413`**: `Failed to read request body: http: request body too large` | 0 / 1 | — | ❌ Hits post-decompression gateway HTTP **`20 MiB` (20,971,520 B)** hard limit; gzip does not bypass it |
| Multi-attr bypass `multi_3m` (1500×2000 B) | HTTP / raw POST (gzip) | raw 3,025,691 B / wire 9,257 B | `HTTP 200` (`\n\x00`) | **1 / 1** | All 1500 attributes of 2000 B stored intact | ✅ 3 MB multi-attribute trace stored cleanly |
| Multi-attr bypass `multi_6m` (3000×2000 B, burst exhausted) | HTTP / raw POST (gzip) | raw 6,051,191 B / wire 18,095 B | **`HTTP 429`**: `RATE_LIMITED: ingestion rate limit (local: 250000 bytes/s, global: 500000 bytes/s, burst: 20000000 bytes) exceeded while adding 6051197 bytes` | 0 / 1 | — | ⚠️ Exposes Free Tier tenant rate limits: 250 KB/s local, 500 KB/s global, 20 MB burst |
| Multi-attr bypass `multi_6m_clean` (after burst recovery) | HTTP / raw POST (gzip) | raw 6,051,202 B / wire 18,114 B | **`HTTP 200`** (`\n\x00`) | **0 / 1** | **Tempo readback empty (silently dropped)** | ❌ Gateway returns 200; managed Tempo storage silently drops the 6 MB trace |
| `payload/text_8m` (OpenInference, small/16M/small) | HTTP / **Simple** | 18 KB / **16.02 MB** / 18 KB | Large span first attempt `HTTP 429` (`grpc > 15728640`), retry second attempt **`HTTP 422 Unprocessable Entity`** (`TRACE_TOO_LARGE: max trace size (7500000) exceeded while adding 16000189 bytes`) | **2 / 3** | 2 small spans stored (attributes truncated to 2048 B); 16 MB span rejected | ❌ Large span fails (1 retry after 429, then dropped on 422); both neighbors survive |
| `payload/text_8m` (OpenInference, small/16M/small) | HTTP / **Batch** | Single batch **16,058,272 B** (3 spans) | First attempt `HTTP 429` (`grpc > 15728640`), retry second attempt **`HTTP 200 OK`** with `ExportTraceServiceResponse.partial_success` (`rejected_spans: 1`, `TRACE_TOO_LARGE: max trace size (7500000) exceeded, dropped 1 (of 3) spans accounting for 16000122 (of 16036446) bytes`) | **2 / 3** | 2 small spans survive; 16 MB span dropped; **OTel Python SDK 1.45.2 ignores `partial_success`, leaving zero client error logs** | ⚠️ Better than Collector/Phoenix gRPC full-batch drop (preserves neighbors), but large span is silently lost via 200 PartialSuccess |
| `payload/batch_10x250k` (OpenInference, 10×250 KiB) | HTTP / **Batch** | ~5.18 MB (10 spans) | `HTTP 200` (no error, 1.78 s) | **10 / 10** | All 10 spans stored; each content attribute truncated to 2048 B | ✅ 5 MB batch succeeds over HTTP, but prompts truncate to 2048 B |

---

## 3. Findings

### Finding 1: Managed Tempo Preserves 100% of Token Attributes and Supports TraceQL Filtering, Without Deduplicating Spans (measured)
- Across all 33 LLM scenarios, `gen_ai.usage.*`, `llm.token_count.*`, OpenLIT `gen_ai.usage.cost` / `gen_ai.client.token.usage`, and private Anthropic SDK 1-hour cache attributes (`anthropic.usage.cache_creation.ephemeral_5m_input_tokens`, `ephemeral_1h_input_tokens`) read back from Tempo `/api/v2/traces/{id}` matched the client in-memory exporter **100%**.
- TraceQL `/api/search` supports filtering on token attributes (run `gc-1201043246-*` matched: `span.gen_ai.usage.input_tokens > 0` = 27, `cache_read.input_tokens > 0` = 11, `cache_write.input_tokens > 0` = 9, `reasoning.output_tokens > 0` = 2, `llm.token_count.prompt > 0` = 8, `llm.token_count.completion_details.reasoning > 0` = 3; unified endpoint `POST /api/ds/query` returned HTTP 200).
- Tempo does not deduplicate native Anthropic SDK 2.15.0 spans: with `openllmetry`, each call is stored as **2 separate traces** (2 usage records); with `openlit`, each call is stored as **parent-child spans in one trace**, where parent (OpenLIT `input_tokens=41`) and child (Anthropic SDK `input_tokens=1954`) carry directly contradictory values for the same attribute name.

### Finding 2: Grafana Cloud AI Observability's Metrics Stack (OpenLIT → Mimir/Prometheus) Has Four Severe Token and Cost Distortions (measured)
Grafana Cloud itself does not compute LLM cost from OTLP traces. Its AI Observability metrics rely directly on histograms exported by the OpenLIT SDK to `/v1/metrics` (stored in Mimir as `gen_ai_client_token_usage_{sum,count,bucket}` and `gen_ai_usage_cost_USD_{sum,count,bucket}`). End-to-end measurement exposed four issues:
1. **Up to 98% of Anthropic cached input tokens missing (reproduces #18)**: `gen_ai_client_token_usage_sum{gen_ai_token_type="input"}` records only Anthropic's raw uncached `input_tokens` — **`37`** for `cache_write` (truth `1937`, **0.019×**) and **`41`** for `cache_read` / `create_stream/cumulative` (truth `1954`, **0.021×**). OpenLIT adds cache tokens back when computing cost, so `gen_ai_usage_cost_USD_sum` reports the exact `$0.008901` / `$0.00258675` (`1.000×`). The same dashboard shows 41 input tokens billed as 1954 input tokens.
2. **Anthropic 1-hour cache write cost undercounted by 27.5%–32.5% (reproduces #8)**: OpenLIT's `pricing.json` has no 1-hour cache write rate and prices everything at the 5-minute rate (`$3.75/M`). In Mimir, `gen_ai_usage_cost_USD_sum` reports **`$0.008901`** for `cache_write_1h` (truth `$0.013176`, **0.6755×**) and **`$0.008901`** for `cache_write_mixed` (truth `$0.012276`, **0.7251×**).
3. **OpenAI streams without `include_usage` write fabricated tokens and inflated cost to Prometheus (reproduces #19)**: Under `chat_stream_no_usage/cached`, the API returns no usage. OpenLIT estimates tokens via `ceil(len/2)` and exports them directly to Mimir: `gen_ai_client_token_usage_sum` records `input=4359, output=5` (actual tiktoken `1802 / 2`), and `gen_ai_usage_cost_USD_sum` records **`$0.00549875`** at uncached prices (**1.643×** the `$0.0033475` cached truth), with no Prometheus label marking the values as estimates.
4. **Gemini thinking metrics drop 71% of output tokens and undercount cost by 70%**: For `generate/thinking` (truth output `900 = 260 candidates + 640 thinking`, cost `$0.00915`), Mimir's `gen_ai_client_token_usage_sum{gen_ai_token_type="output"}` records only **`260`** (**0.289×**) and `gen_ai_usage_cost_USD_sum` records **`$0.00275`** (**0.3005×**, **−69.95%**).
- **Positive measured controls**: OpenAI `chat/cached`, `chat_stream_usage/cached`, `chat/reasoning`, `responses/reasoning`, and Gemini `generate/cached` all match ground truth at **1.0000×** for both tokens and cost in Mimir. Native Anthropic SDK 2.15.0 emits only duplicate spans and no OTel metrics, so Mimir `_count` stays `1` and does not double.

### Finding 3: Grafana Cloud Silently Drops All 4 New OTel GenAI Content Attributes, Even at 16 Bytes (measured)
- Across all `openllmetry` (9 scenarios) and `openlit` (15 scenarios) spans sent to Grafana Cloud, `gen_ai.input.messages` (as small as 64 B), `gen_ai.output.messages` (as small as 102 B), and `gen_ai.system_instructions` (~8.8 KB) confirmed sent by the client were **100% absent** on Tempo readback.
- To rule out size-limit drops or routing to Loki logs, we ran a 16-byte pure-ASCII synthetic probe (`gc-1201043737-keyprobe`) and queried `grafanacloud-logs`:
  - **4 exact key names silently dropped**: `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions`, `gen_ai.tool.definitions`;
  - **11 control key names preserved intact**: `gen_ai.prompt`, `gen_ai.completion`, `gen_ai.prompt.0.content`, `gen_ai.completion.0.content`, `gen_ai.content.prompt`, `gen_ai.content.completion`, `gen_ai.custom.keep`, `gen_ai.usage.input_tokens`, `input.value`, `output.value`, `llm.input_messages.0.message.content`;
  - `droppedAttributesCount` was empty (no drop counter recorded), Loki returned 0 logs for the same window, and the OTLP gateway returned `HTTP 200` with no warning.
- **Inferred**: Grafana Cloud's OTLP gateway or managed Tempo distributor enforces a key-based filter/drop rule on these 4 OTel GenAI spec content attributes (likely to keep large content/PII out of Tempo), without covering legacy `gen_ai.prompt` / `gen_ai.completion` or OpenInference `input.value` / `llm.input_messages.*`.

### Finding 4: Managed Tempo (`weekly-r279-a88a0b47`) Truncates Attributes at `2048 B` with a Production Non-UTF-8-Safe Byte-Slicing Bug (measured)
- Attributes not dropped by Finding 3 (including `input.value` and `llm.input_messages.*` across all OpenInference scenarios, plus synthetic `s_2049` / `s_5000`) are truncated by managed Tempo to **2048 bytes**. In all 9 OpenInference LLM scenarios, `input.value` was truncated into **invalid JSON that fails `json.loads()`**.
- Production managed Tempo is still affected by upstream [grafana/tempo#8467](https://github.com/grafana/tempo/issues/8467) (raw byte slicing without UTF-8 character boundary alignment). Reading raw Protobuf bytes for `gc-1201043737-utf8probe` with `Accept: application/protobuf` triggered exact Python decode errors:
  - `zh_cut_2bytes` (3000 B → 2048 B, trailing bytes `e4b8`): `UnicodeDecodeError: 'utf-8' codec can't decode bytes in position 2046-2047: unexpected end of data`; JSON API ends with 2 `U+FFFD` (``);
  - `zh_cut_1byte` (3001 B → 2048 B, trailing byte `e4`): `UnicodeDecodeError: 'utf-8' codec can't decode byte 0xe4 in position 2047: unexpected end of data`; JSON API ends with 1 `U+FFFD` (``);
  - `emoji_cut_3bytes` (2401 B → 2048 B, trailing bytes `f09f98`): `UnicodeDecodeError: 'utf-8' codec can't decode bytes in position 2045-2047: unexpected end of data`; JSON API ends with 3 `U+FFFD` (``).

### Finding 5: Layered Payload Limits in Grafana Cloud OTLP Gateway and Managed Tempo — Including `429` Mis-mapping, Silent `PartialSuccess` Drops, and Silent Drop After `HTTP 200` at 6 MB (measured)
End-to-end measurement exposed five stacked limits and behaviors:
1. **OTLP/HTTP only; OTLP/gRPC unsupported**: Sending gRPC directly to `otlp-gateway-prod-ca-east-0.grafana.net:443` fails with `StatusCode.UNAVAILABLE ... ipv4:15.156.241.132:443: Cannot check peer: missing selected ALPN property.`.
2. **Post-decompression OTLP/HTTP gateway limit of `20 MiB` (20,971,520 B)**: Both a raw `20.0 MiB` payload and the same payload gzip-compressed to `20,655 B` are rejected with `HTTP 413: Failed to read request body: http: request body too large`. The limit is enforced after decompression; gzip cannot bypass it.
3. **Internal gRPC forwarding limit of `15 MiB` (15,728,640 B) mapped to retryable `HTTP 429`**: Sending `15.0 MiB` (`15,728,857 B`) or `16 MB` returns `HTTP 429 Too Many Requests` on the first attempt:
   ```text
   rpc error: code = ResourceExhausted desc = grpc: received message larger than max (15728863 vs. 15728640)
   ```
   Because the OTel SDK treats 429 as transient and retryable, clients automatically retry.
4. **Retries of `16 MB` hit `TRACE_TOO_LARGE (7,500,000 B)`; in Batch mode `HTTP 200 PartialSuccess` saves small neighbors while silently dropping the large span on the client**:
   - Across all 6 independent `16 MB` measurements (`pay-oinf-8m-simple`, `pay-oinf-8m-batch`, `hooked_8m_simple`, `hooked_8m_batch`, and direct `single16m`/`batch16m`), the first attempt returned `429 (grpc > 15728640)`, and a retry 1 second later hit the `7,500,000 B` per-trace limit (inferred to stem from different backend paths/replicas or fallback handling behind the gateway; cloud internals are a black box):
     - **Single span (Simple)**: Returns `HTTP 422 Unprocessable Entity`:
       ```text
       rpc error: code = ResourceExhausted desc = TRACE_TOO_LARGE: max trace size (7500000) exceeded while adding 16000189 bytes for user <tenant-id>
       ```
     - **3-span batch (Batch `[small, 16MB, small]`)**: Returns **`HTTP 200 OK`** with an OTLP `ExportTraceServiceResponse` body:
       ```text
       partial_success {
         rejected_spans: 1
         error_message: "TRACE_TOO_LARGE: max trace size (7500000) exceeded, dropped 1 (of 3) spans accounting for 16000122 (of 16036446) bytes for user <tenant-id>"
       }
       ```
     - **Evidence note**: Raw HTTP responses and scripts for `single16m`/`batch16m` were not saved in this directory's original outputs. The exact 422 and `partial_success` response texts above were independently reproduced and archived during final review on 2026-12-01; see [`../REVIEW-final.md`](../REVIEW-final.md) Section 1.1.
   - **Two-sided impact**: Unlike OTel Collector / Phoenix gRPC full-batch rejection (0/3, #10/#21), Grafana Cloud in Batch mode **preserves the 2 small neighboring calls (2/3 stored)**. However, **OTel Python SDK 1.45.2 (`opentelemetry/exporter/otlp/common/http.py`) returns `SUCCESS` for every `200 <= status_code < 400` without parsing `partial_success`**, so the rejected 16 MB call is **silently lost on the client with zero errors or warnings**.
5. **6 MB multi-attribute trace (bypassing 2048 B truncation) silently dropped after `HTTP 200` + Free Tier rate limits**:
   - `multi_3m` (1500×2000 B = 3.03 MB) returned HTTP 200 and stored cleanly (1/1).
   - `multi_6m_clean` (3000×2000 B = 6.05 MB, below the distributor's 7.5 MB rejection threshold) returned **`HTTP 200`** (empty response `\n\x00`, no `partial_success`), yet Tempo readback returned **0 spans (silently dropped)** — inferred to be dropped by backend ingester / live-store `max_bytes_per_trace` (OSS Tempo default 5 MB).
   - Rapid bursts exceeding the 20 MB burst bucket triggered Free Tier tenant rate limiting with exact parameters:
     ```text
     rpc error: code = ResourceExhausted desc = RATE_LIMITED: ingestion rate limit (local: 250000 bytes/s, global: 500000 bytes/s, burst: 20000000 bytes) exceeded while adding 6051197 bytes for user <tenant-id>. consider increasing the limit or reducing ingestion rate.
     ```
   - Standard `10 × 250 KiB` batch (OpenInference, ~5.18 MB) over OTLP/HTTP stored **10/10** (with each span's content truncated to 2048 B).

---

## 4. Limits of the Test

1. **Focused on the data layer rather than the AI Observability frontend UI**: We verified Grafana Cloud managed Tempo + Prometheus/Mimir storage and OpenLIT metric streams via Grafana HTTP APIs (`/api/datasources`, `/api/ds/query`, datasource proxies for TraceQL/PromQL). We did not install or inspect the Grafana Cloud AI Observability frontend app dashboards in a browser.
2. **OpenLIT SDK version override**: `openlit 1.45.0` installation metadata still pins `anthropic<1.0` and `openai<3.0`. This test used `uv pip install --override overrides.txt` to run against latest SDKs (`anthropic 2.15.0`, `openai 3.61.0`), with `ANTHROPIC_OPEN_TELEMETRY=false` controls on Anthropic to isolate duplicate spans.
3. **Free Tier quota and cloud black-box constraints**: To stay within free quotas, large-payload and boundary probes used small sample counts rather than sustained load tests. The internal gateway routing/replica behavior behind first-attempt `429 (grpc > 15 MiB)` and second-attempt `422 / 200 PartialSuccess (TRACE_TOO_LARGE 7.5 MB)` is a managed-service black box; we could not inspect server configs and report only the exact observed behavior.
4. **Scenario scope**: Following `industry/PROTOCOL.md`, tests covered minimal core single-call scenarios (Anthropic / OpenAI / Gemini caching, 1h caching, thinking/reasoning, no-usage streaming) plus large-payload/batch scenarios, excluding LangChain / LangGraph, concurrent context propagation, and mid-stream aborts.
