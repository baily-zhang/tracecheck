English | [中文](RESULT.zh-CN.md)

# OpenLIT Platform (OpenLIT Platform + OpenLIT SDK) Test Results

> **Revision note**: On 2026-12-01, revised per Section 6 of `industry/REVIEW-wave2.md`: corrected the factual claim that `40 × 250 KiB` exceeded 20 MiB and added the review's `45 × 250 KiB` measurement, refined the gRPC limit "exact probe" wording, and scoped "server does not compute cost" to "under default install/config".

> OpenLIT SDK is also the underlying instrumentation and semantic layer used by Grafana Cloud AI Observability. This report measures self-hosted OpenLIT Platform (official Docker Compose: `openlit + clickhouse + nats`) receiving OTLP traffic from OpenLIT SDK, OpenLLMetry, and OpenInference, comparing raw ClickHouse storage against OpenLIT Platform HTTP APIs (i.e., the UI dashboards) for span counts, token counts, costs, and large-payload receive limits.

---

## 1. Service, Versions, and Setup

- **Service**: OpenLIT Platform self-hosted (official Docker Compose stack: `openlit` + `clickhouse` + `nats`)
- **Test date**: 2026-12-01
- **Container images and exact versions (measured)**:
  - OpenLIT Platform: `ghcr.io/openlit/openlit:latest` (app version **`2.2.0`**, matching latest upstream release `openlit-2.2.0`, digest `sha256:ccbd488310746cd6174659435917212856f16aacc0e520e4d78235baec3b7d4e`; container bundles Next.js Web/API `client`, Go `otlp-receiver`, and `openlit-engine`)
  - ClickHouse: `clickhouse/clickhouse-server:24.4.1` (digest `sha256:2e6587b81a267c6152cf2112c3532516424d3eaa36f1b150d5b8847c0e3d5b01`)
  - NATS: `nats:2.10-alpine` (digest `sha256:b83efabe3e7def1e0a4a31ec6e078999bb17c80363f881df35edc70fcb6bb927`)
- **Config and port mappings** (all within dedicated range `42400–42599`, container prefix `ind-openlit-platform-`, see `industry/openlit-platform/docker-compose.yml` and official `assets/`):
  - OpenLIT UI / HTTP API: `127.0.0.1:42400 -> 3000`
  - OpenLIT OTLP/gRPC: `127.0.0.1:42417 -> 4317` (default config, no size/receive limits modified)
  - OpenLIT OTLP/HTTP: `127.0.0.1:42418 -> 4318` (default config)
  - ClickHouse HTTP / Native: `127.0.0.1:42423 -> 8123`, `127.0.0.1:42490 -> 9000`
  - Mock provider ports: Anthropic `42501` (`42505` for large-payload tests), OpenAI `42502`, Gemini `42503`. No real API calls, no account registration (platform API checks use the built-in seeded demo account `user@openlit.io` / `openlituser`).
  - Only `TELEMETRY_ENABLED` was set to `"false"` to disable outbound anonymous telemetry; all other settings remain official `docker-compose.yml` defaults.
- **Python SDK and instrumentation versions (measured)**:
  - OpenLIT SDK: **`openlit==1.45.0`** (declares `anthropic>=0.42.0,<1.0.0`, `openai>=1.92.0,<3.0.0`)
    - **Latest-SDK override environment** (`uv pip install --override overrides.txt`): `openlit==1.45.0` + `anthropic==2.15.0` + `openai==3.61.0` + `google-genai==3.6.1` + `opentelemetry-sdk==1.45.2`
    - **Default dependency environment** (no override, control for downgraded SDK behavior): `openlit==1.45.0` + `anthropic==0.125.0` + `openai==2.54.0` + `google-genai==3.6.1`
  - OpenLLMetry: `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`, `opentelemetry-instrumentation-google-generativeai==0.63.1` (with latest SDKs)
  - OpenInference: `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7` (with latest SDKs)
- **OpenLIT price table source and measured unit prices**:
  - **Architectural behavior (under default install)**: Under default install, OpenLIT Platform server components (`otlp-receiver` / ClickHouse / Next.js API) **do not backfill cost for spans missing `gen_ai.usage.cost`**. Costing relies entirely on the client SDK fetching `https://raw.githubusercontent.com/openlit/openlit/main/assets/pricing.json` before emitting spans and writing `SpanAttributes['gen_ai.usage.cost']`. (The UI supports configuring an external pricing sync job, which is off by default; see Limit 4.)
  - Unit prices fetched by `openlit.__helpers.fetch_pricing_info()` (converted to $/1M tokens):
    - `claude-sonnet-4-5`: input `$3.00/M`, output `$15.00/M`, cacheRead `$0.30/M`, cacheCreation `$3.75/M` (**no 1-hour cache-write rate**)
    - `gpt-5`: input `$1.25/M`, output `$10.00/M`, cacheRead `$0.125/M`
    - `gemini-2.5-pro`: input `$1.25/M`, output `$10.00/M`, cacheRead `$0.125/M`, cacheCreation `$1.25/M`

---

## 2. Test Results Summary Tables

> Tables below combine **raw stored attributes in ClickHouse `openlit.otel_traces`** with **isolated measured values from OpenLIT 2.2.0 Platform HTTP APIs (`/api/metrics/llm/token/time`, `/api/metrics/llm/cost/total`, `/api/metrics/request/total`)**.
>
> Column abbreviations: `in` = `gen_ai.usage.input_tokens`; `cr` = `cache_read`; `cw` = `cache_write` or `cache_creation`; `1h` = 1-hour cache-write breakdown; `out` = `gen_ai.usage.output_tokens`; `reas` = reasoning/thinking; `tot` = OpenLIT platform aggregated `totaltokens` (reads `gen_ai.usage.total_tokens` / `gen_ai.client.token.usage`, 0 if absent). `—` means field not recorded.

### 2.1 Anthropic (`claude-sonnet-4-5`)

| Scenario | Stack | Sent / Stored Spans | ClickHouse Stored Tokens (`in/cr/cw/1h/out/reas/tot`) | Platform API Display (`prompt/comp/total`) | Truth Tokens (`in/cr/cw/1h/out/reas/tot`) | Platform Cost (`gen_ai.usage.cost`) | Truth Cost | Verdict |
|---|---|---:|---|---|---|---|---:|---|
| `create/cache_write` | `openlit` (latest SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `37 / 0 / 1900(creation) / — / 111 / — / 148(client)` | `37 / 111 / 148` | `1937 / 0 / 1900 / 0 / 111 / 0 / 2048` | `$0.008901` | `$0.008901` | ❌ **Finding #18 confirmed**: cost is right, but platform shows input/total as only **37 / 148** (truth 1937 / 2048, missing 98.1% of input) |
| `create/cache_read` | `openlit` (latest SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `41 / 1900 / 13(creation) / — / 123 / — / 164(client)` | `41 / 123 / 164` | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | `$0.00258675` | `$0.00258675` | ❌ **Finding #18 confirmed**: cost is right, but platform shows input/total as only **41 / 164** (0.021× / 0.079×); dashboard contradicts itself |
| `create_stream/cumulative` | `openlit` (latest SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `41 / 1900 / 13(creation) / — / 123 / — / 164(client)` | `41 / 123 / 164` | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | `$0.00258675` | `$0.00258675` | ❌ Same as above (no streaming +1, but input/total exclude cache) |
| `create_stream/output_only` | `openlit` (latest SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `41 / 0 / 0 / — / 123 / — / 164(client)` | `41 / 123 / 164` | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | `$0.001968` | `$0.00258675` | ❌ Legacy stream format drops all cache; cost **0.761×**, input only 41 |
| `create/thinking` | `openlit` (latest SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `29 / 0 / 0 / — / 800 / — / 829(client)` | `29 / 800 / 829` | `29 / 0 / 0 / 0 / 800 / 650 / 829` | `$0.012087` | `$0.012087` | ⚠️ Cost and total output right; no reasoning field recorded |
| `create/cache_write_1h` | `openlit` (latest SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `37 / 0 / 1900(creation) / — / 111 / — / 148(client)` | `37 / 111 / 148` | `1937 / 0 / 1900 / 1900 / 111 / 0 / 2048` | `$0.008901` | `$0.013176` | ❌ 1h billed at 5m rate (**0.676×**) + input/total missing cache |
| `create/cache_write_mixed` | `openlit` (latest SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `37 / 0 / 1900(creation) / — / 111 / — / 148(client)` | `37 / 111 / 148` | `1937 / 0 / 1900 / 1500 / 111 / 0 / 2048` | `$0.008901` | `$0.012276` | ❌ All billed at 5m rate (**0.725×**) + input/total missing cache |
| `create/cache_read` | `openlit` (latest SDK 2.15, **SDK tracing on by default**) | **2 / 2** (parent-child) | OpenLIT:`41/1900/13/—/123/—/164` + SDK:`1954/1900/13/—/123/—/—` | `1995 / 246 / 164` (req=2) | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | `$0.00258675` | `$0.00258675` | ❌ **#17+#18 distortion**: req 2×, comp 2× (246), prompt 1.021× (1995), **total only 164 (smaller than both prompt and comp!)**; cost coincidentally 1.00× |
| `create/cache_read` | `openlit` (**default downgraded SDK 0.125.0**) | **2 / 2** (incl. `httpx POST`) | OpenLIT:`41/1900/13/—/123/—/164` + `httpx POST`: empty | `41 / 123 / 164` (**req_llm=2**) | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | `$0.00258675` | `$0.00258675` | ❌ No SDK dup, but `httpx POST` child span doubles LLM request count (2×), and #18 remains |
| `create/cache_write` | `openllmetry` (latest SDK 2.15) | **2 / 2** | OpenLLMetry:`1937/0/1900/—/111/—/2048` + SDK:`1937/0/1900/—/111/—/—` | `3874 / 222 / 2048` (sum rule) | `1937 / 0 / 1900 / 0 / 111 / 0 / 2048` | **`$0`** | `$0.008901` | ❌ **Platform computes no cost ($0)** + 2× duplicate spans (`prompt+comp > total`) |
| `create/cache_read` | `openllmetry` (latest SDK 2.15) | **2 / 2** | OpenLLMetry:`1954/1900/13/—/123/—/2077` + SDK:`1954/1900/13/—/123/—/—` | `3908 / 246 / 2077` (sum rule) | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | **`$0`** | `$0.00258675` | ❌ **Cost $0** + 2× duplicate spans |
| `create_stream/cumulative` | `openllmetry` (latest SDK 2.15) | **2 / 2** | OpenLLMetry:`1954/1900/13/—/124/—/2078` + SDK:`1954/1900/13/—/123/—/—` | `3908 / 247 / 2078` | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | **`$0`** | `$0.00258675` | ❌ **Cost $0** + 2× dup + streaming +1 |
| `create/thinking` | `openllmetry` (latest SDK 2.15) | **2 / 2** | OpenLLMetry:`29/0/0/—/800/—/829` + SDK:`29/0/0/—/800/650/—` | `58 / 1600 / 829` | `29 / 0 / 0 / 0 / 800 / 650 / 829` | **`$0`** | `$0.012087` | ❌ **Cost $0** + 2× dup |
| `create/cache_write_1h` | `openllmetry` (latest SDK 2.15) | **2 / 2** | OpenLLMetry:`1937/0/1900/—/111/—/2048` + SDK:`1937/0/1900/1900/111/—/—` | `3874 / 222 / 2048` | `1937 / 0 / 1900 / 1900 / 111 / 0 / 2048` | **`$0`** | `$0.013176` | ❌ **Cost $0** + 2× dup |
| `create/cache_read` | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `1954 / 1900 / 13(creation) / — / 123 / — / 2077` | `1954 / 123 / 2077` | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | **`$0`** | `$0.00258675` | ❌ All tokens right, but **cost stays $0** |
| All 5 minimum scenarios + mixed | `openinference` (latest SDK 2.15) | 1 / 1 (each) | Raw `llm.token_count.*` stored only (not mapped to `gen_ai.*`) | **`None / None / None`** | Same as each scenario truth | **`$0`** | `$0.002587–$0.013176` | ❌ **Platform ignores OpenInference semantics completely**: dashboard tokens all empty, cost all `$0` |

> Isolated-check note: `anth_openllmetry_5cases` (6 calls including `cache_write_mixed`, 12 spans) returned `req_llm=12, prompt=19496 (2.000×), comp=2759 (2.001×), total=11128 (0.9999× single copy, about half of prompt+comp), cost=$0` from OpenLIT API.

---

### 2.2 OpenAI (`gpt-5`)

| Scenario | Stack | Sent / Stored Spans | ClickHouse Stored Tokens (`in/cr/out/reas/tot`) | Platform API Display (`prompt/comp/total`) | Truth Tokens (`in/cr/out/reas/tot`) | Platform Cost (`gen_ai.usage.cost`) | Truth Cost | Verdict |
|---|---|---:|---|---|---|---|---:|---|
| `chat/cached` | `openlit` (latest SDK 3.61) | 1 / 1 | `2006 / 1920 / 300 / — / 2306(client)` | `2006 / 300 / 2306` | `2006 / 1920 / 300 / 0 / 2306` | `$0.0033475` | `$0.0033475` | ✅ Tokens and cost exact (cached subset subtracted properly) |
| `chat/reasoning` | `openlit` (latest SDK 3.61) | 1 / 1 | `120 / 0 / 900 / — / 1020(client)` | `120 / 900 / 1020` | `120 / 0 / 900 / 640 / 1020` | `$0.00915` | `$0.00915` | ⚠️ Cost and total output right; Chat path omits reasoning field |
| `chat_stream_usage/cached` | `openlit` (latest SDK 3.61) | 1 / 1 | `2006 / 1920 / 300 / — / 2306(client)` | `2006 / 300 / 2306` | `2006 / 1920 / 300 / 0 / 2306` | `$0.0033475` | `$0.0033475` | ✅ |
| `chat_stream_no_usage/cached` | `openlit` (latest SDK 3.61) | 1 / 1 | **`4359 / — / 5 / — / 4364(client)`** | **`4359 / 5 / 4364`** | API has no usage (tiktoken 1802/2; cached 2006/300) | **`$0.00549875`** | None / `$0.0033475` | ❌ **Finding #19 confirmed**: fabricates tokens via `ceil(len/2)` and bills full rate at **`$0.00549875` (1.643× cached truth)** with no estimated flag |
| `responses/cached` | `openlit` (latest SDK 3.61) | 1 / 1 | `2006 / 1920 / 300 / — / 2306(client)` | `2006 / 300 / 2306` | `2006 / 1920 / 300 / 0 / 2306` | `$0.0033475` | `$0.0033475` | ✅ |
| `responses/reasoning` & `responses_stream/reasoning` | `openlit` (latest SDK 3.61) | 1 / 1 | `120 / 0 / 900 / 640(non-standard) / 1020(client)` | `120 / 900 / 1020` | `120 / 0 / 900 / 640 / 1020` | `$0.00915` | `$0.00915` | ⚠️ Cost and totals right; reasoning written to non-standard `gen_ai.usage.reasoning_tokens` (fills README gap) |
| All 9 scenarios | `openlit` (default downgraded SDK 2.54.0) | **2 / 2** (incl. `httpx POST`) | Same + empty `httpx POST` child span | Same tokens, but LLM request count doubles | Same | Same | Same | ⚠️ Downgraded SDK adds `httpx` child span, doubling platform request count (2×) |
| `chat/cached`, `chat/reasoning`, `chat_stream_no_usage/cached` | `openllmetry` (latest SDK 3.61) | 1 / 1 (each) | `cached: 2006/1920/300/0/2306`; `reasoning: 120/0/900/640/1020`; `no_usage: empty` | 3-scenario sum (4 spans incl. `async_chat/cached`): `prompt=4132, comp=1500, total=5632` | Same as left | **`$0`** | `$0.0033475` / `$0.00915` | ❌ Tokens display normally, but **platform cost is `$0` everywhere** |
| `chat/cached`, `chat/reasoning`, `chat_stream_no_usage/cached` | `openinference` (latest SDK 3.61) | 1 / 1 (each) | Raw `llm.token_count.*` only | **`None / None / None`** | Same as left | **`$0`** | `$0.0033475` / `$0.00915` | ❌ **Platform ignores OpenInference completely**: tokens empty, cost `$0` |

---

### 2.3 Gemini (`gemini-2.5-pro`)

| Scenario | Stack | Sent / Stored Spans | ClickHouse Stored Tokens (`in/cr/out/reas/tot`) | Platform API Display (`prompt/comp/total`) | Truth Tokens (`in/cr/out/reas/tot`) | Platform Cost (`gen_ai.usage.cost`) | Truth Cost | Verdict |
|---|---|---:|---|---|---|---|---:|---|
| `generate/cached` | `openlit` (latest SDK 3.6.1) | 1 / 1 | `2006 / 1920 / 300 / — / 2306(client)` | `2006 / 300 / 2306` | `2006 / 1920 / 300 / 0 / 2306` | `$0.0033475` | `$0.0033475` | ✅ Cached scenario accurate |
| `generate/thinking` (all 4 cases incl. `stream` / `async_generate` / `async_stream` identical) | `openlit` (latest SDK 3.6.1) | 1 / 1 | `120 / 0 /` **`260`** `/ 640(reasoning_tokens) /` **`380(client)`** | **`120 / 260 / 380`** (2 isolated runs sum to `240/520/760`) | `120 / 0 / 900 / 640 / 1020` | **`$0.00275`** (2 runs `$0.0055`) | `$0.00915` | ❌ **New severe underbilling finding**: 640 thinking tokens excluded from output, total, and cost; cost is only **0.301× (−69.9%)** |
| `generate/thinking` (plus `cached`, `stream`, `async`) | `openinference` (latest SDK 3.6.1) | 1 / 1 | Raw `llm.token_count.*` only (`prompt=120, completion=900, reasoning=640, total=1020`) | **`None / None / None`** | `120 / 0 / 900 / 640 / 1020` | **`$0`** | `$0.00915` | ❌ **Platform ignores OpenInference**: tokens empty, cost `$0` |
| `generate/thinking` (plus `cached`, `stream`, `async`) | `openllmetry` (latest SDK 3.6.1) | 1 / 1 | `120 / 0 / 900 / 640(reasoning_tokens) / 1020` | `120 / 900 / 1020` | `120 / 0 / 900 / 640 / 1020` | **`$0`** | `$0.00915` | ❌ Tokens right, but **platform cost is `$0`** |

---

### 2.4 OTLP Receiver Large-Payload, Batch, and Boundary Tests (Default OpenLIT Platform Config)

| Test | Protocol / Processor | Sent Spans (Payload Size) | ClickHouse Stored Spans | Max Single Stored Attribute Bytes | Error Message / Container Logs | Verdict |
|---|---|---:|---:|---:|---|---|
| `payload/text_8m` (`openinference`) | gRPC (`42417`) × Simple / Batch | 3 (16,018,295 B/span) | **3 / 3** | 8,008,928 B (zero truncation) | None / None | ✅ Well above OTel Collector's default 4 MiB gRPC cap |
| `payload/text_8m` (`openinference`) | HTTP (`42418`) × Simple / Batch | 3 (16,018,296 B/span) | **3 / 3** | 8,008,928 B (zero truncation) | None / None | ✅ |
| `payload/text_8m` (`openlit`) | gRPC / HTTP × Simple / Batch | 3 (8,017,996 B/span) | **3 / 3** | 8,008,886 B (zero truncation) | None / None | ✅ |
| `10 × 250 KiB` (`openinference`) | gRPC / HTTP × Batch | 10 (5,128,960 B total) | **10 / 10** | No truncation | None / None | ✅ Does not hit Collector #22 4 MiB batch drop |
| `10 × 250 KiB` / `20 × 250 KiB` (`openlit`) | gRPC / HTTP × Batch | 10 (2.57 MB) / 20 (5.13 MB) | **10 / 20** | No truncation | None / None | ✅ |
| `40 × 250 KiB` (`openinference`) | HTTP (`42418`) × Batch | 40 (20,515,880 B total < 20 MiB) | **40 / 40** | No truncation | None / None | ✅ All stored (note: 20,515,880 B is below 20 MiB = 20,971,520 B) |
| `45 × 250 KiB` (`openinference`) | HTTP (`42418`) × Batch | 45 (23,080,311 B, ~23.1 MB > 20 MiB) | **45 / 45** | No truncation | None / None (measured in review follow-up) | ✅ **Above OTel Collector's default 20 MiB HTTP cap; all stored** |
| Byte-exact boundary probe (HTTP) | HTTP (`42418`) | 33,554,432 B vs. 33,554,433 B | 32 MiB pass / +1 B rejected | — | Client `HTTP 413: 'payload too large'`; **0 container log lines** | ⚠️ Default hard cap is exactly **32 MiB**; silent server-side drop |
| Limit probe (gRPC) | gRPC (`42417`) | 31 MiB vs. 33 MiB single span | 31 MiB pass / 33 MiB rejected | — | Client `StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (34603338 vs. 33554432)`; **0 container log lines** | ⚠️ Default cap **32 MiB** (from server error `vs. 33554432`; byte-exact probe ran on HTTP only); silent server-side drop |
| Parent-child dual `gen_ai.usage.*` + `cost` (#20 control) | HTTP (`42418`) | 2 (parent-child, same trace) | 2 / 2 | — | API `prompt=4012, comp=600, total=4612, cost=$0.006695` (**2.000×**) | ❌ Platform does not deduplicate parent-child |
| Offline client / unreachable `pricing.json` | HTTP (`42418`) | 1 (`gpt-5` cached) | 1 / 1 | — | ClickHouse `gen_ai.usage.cost = 0`, API cost **`$0`** | ❌ Costing depends entirely on client fetching GitHub |

---

## 3. Core Findings

1. **Final form of Finding #18 in OpenLIT Platform: cost and token dashboards diverge completely, and stacking latest Anthropic SDK (#17) produces an absurd `Total < Prompt` summary (measured)**
   - **Pure OpenLIT SDK (native SDK tracing off or old SDK 0.125)**: For `create/cache_read` (truth: input 1954, output 123, total 2077, cost `$0.00258675`), OpenLIT SDK includes both `cache_read` (1900) and `cache_creation` (13) when computing cost locally, writing `gen_ai.usage.cost = 0.00258675` (exact 1.000×). Yet it writes only **41** to `gen_ai.usage.input_tokens` and **164** to `gen_ai.client.token.usage`. OpenLIT 2.2.0 dashboards read those two attributes directly and display **`prompttokens = 41` (0.021×, missing 97.9%), `completiontokens = 123`, `totaltokens = 164` (0.079×), `cost = $0.00258675`** — 164 tokens costing `$0.00258675` ($15.77/M effective rate). The token and billing panels contradict each other. `create/cache_write` behaves the same way (input 37/1937, total 148/2048, cost `$0.008901`).
   - **Stacked with latest `anthropic==2.15.0` native SDK duplicate spans (#17 + #18)**: One `create/cache_read` call emits 2 parent-child spans (OpenLIT root: `in=41, out=123, client_tot=164, cost=0.00258675`; Anthropic SDK child: `in=1954, out=123`, no `total_tokens`, no `cost`). OpenLIT Platform neither deduplicates parent-child spans nor falls back to `in+out` for `totaltokens`. The platform API returns: **`total_requests = 2` (2.00×), `prompttokens = 1995` (41+1954, 1.021×), `completiontokens = 246` (2.000×), `totaltokens = 164` (0.079× — smaller than both prompt and completion individually!)**, while `total_usage_cost` stays `$0.00258675` (1.000×) only because the native SDK span carries no `cost` attribute.

2. **Final form of Finding #19 in OpenLIT Platform: streaming calls without usage not only fabricate 2.42× input tokens, they also generate a 1.64× fake bill mixed into real spend (measured)**
   - On `openai / chat_stream_no_usage/cached` (no `stream_options.include_usage`; API returns zero usage), OpenLIT SDK estimates `gen_ai.usage.input_tokens = 4359` via `ceil(len(text)/2)` (actual tiktoken `o200k_base` is 1802, **2.42×**), `output_tokens = 5` (actual 2, **2.50×**), and `gen_ai.client.token.usage = 4364`. It then computes **`gen_ai.usage.cost = 0.00549875`** at full uncached `gpt-5` rates (`4359 × $1.25/M + 5 × $10/M` — **1.643×** the actual cached truth `$0.0033475`).
   - OpenLIT Platform ingests these values verbatim and adds them straight into `/api/metrics/llm/cost/total` and `/api/metrics/llm/token/time`. **No field in ClickHouse or the API marks them as estimates.**

3. **New finding (high severity): OpenLIT SDK drops Gemini thinking tokens (`thoughtsTokenCount`), underbilling `gemini-2.5-pro` thinking calls by 69.9% in cost and 62.7% in total tokens (measured)**
   - Gemini's `usageMetadata.candidatesTokenCount` **excludes** `thoughtsTokenCount` (see README Gemini section), yet both are billed at the output rate (`$10/M`).
   - In `openlit==1.45.0`, `google_ai_studio/utils.py` (L549–550, L621–629, L717–720) assigns `candidates_token_count` (260) directly to `output_tokens` and puts `thoughts_token_count` (640) only in non-standard `gen_ai.usage.reasoning_tokens`. It neither adds it to `gen_ai.usage.output_tokens` / `gen_ai.client.token.usage` nor passes it to `get_chat_model_cost()`.
   - Across all four thinking cases (`generate/thinking`, `stream/thinking`, `async_generate/thinking`, `async_stream/thinking`), OpenLIT Platform displays output tokens **260** (truth 900, **0.289×**), total tokens **380** (truth 1020, **0.373×**), and cost **`$0.00275`** (truth `$0.00915`, **0.301× — 69.9% underbilled**).
   - **Inferred**: Because Grafana Cloud AI Observability reuses the same OpenLIT SDK semantics and instrumentation code, Gemini reasoning models instrumented with OpenLIT will suffer the same severe output-token and cost undercount on Grafana as well.

4. **Under default install, OpenLIT Platform never computes cost server-side for spans lacking `gen_ai.usage.cost`, and does not support OpenInference: non-OpenLIT SDKs always show `$0` cost, and OpenInference shows empty tokens too (measured)**
   - Measured in ClickHouse `otel_traces` and `/api/metrics/llm/cost/total`: under default install, `otlp-receiver` persists OTLP spans verbatim and **does not backfill cost for spans missing `gen_ai.usage.cost`** (an external pricing sync job can be configured in the UI, off by default and untested; see Limit 4). Any instrumentation that does not emit `gen_ai.usage.cost` (`openllmetry`, native Anthropic SDK spans, and `openinference` across all 3 providers) shows **`$0`** cost on a default OpenLIT Platform install.
   - For `openinference` (`llm.token_count.*`, `llm.model_name`): spans land in `otel_traces` and count toward `/api/metrics/request/total`, but OpenLIT SQL queries read only `gen_ai.usage.*` / `gen_ai.client.token.usage`. As a result, `/api/metrics/llm/token/time` and `/api/metrics/llm/token/request/average` return **`None`**, and `/api/metrics/request/config` does not even list it under LLM `applicationNames`.
   - Even with OpenLIT SDK, if an app runs offline or in a restricted network that cannot reach `https://raw.githubusercontent.com/openlit/openlit/main/assets/pricing.json` without a valid local `pricing_json` (measured in `openlit_unreachable_pricing_json`), the SDK silently writes `gen_ai.usage.cost = 0`, zeroing total platform cost with no UI warning.

5. **Anthropic 1-hour cache writes billed at 5-minute rates (#8), and legacy streaming format drops all cache tokens (measured)**
   - OpenLIT `pricing.json` lists only `cacheCreationPrice: 0.00375` (5m rate) for `claude-sonnet-4-5`, with no 1h rate; the SDK also ignores `cache_creation.ephemeral_1h_input_tokens`. Measured: `create/cache_write_1h` reports `$0.008901` (truth `$0.013176`, **0.676×**); `create/cache_write_mixed` reports `$0.008901` (truth `$0.012276`, **0.725×**).
   - Under legacy `create_stream/output_only` streaming, OpenLIT SDK overwrites both `cache_read` and `cache_creation` with `0`, dropping cost from `$0.00258675` to `$0.001968` (**0.761×**).

6. **Platform aggregation does not deduplicate parent-child spans, and `openlit.init()` auto-instrumenting `httpx` on default downgraded SDKs (`anthropic 0.125.0` / `openai 2.54.0`) doubles LLM request counts (measured)**
   - **No parent-child deduplication (#20)**: When parent and child spans in one trace both carry `gen_ai.usage.*` and `gen_ai.usage.cost`, OpenLIT Platform sums both: `prompt=4012, comp=600, total=4612, cost=$0.006695` (**2.000×**).
   - **Hidden side effect of downgraded SDKs (`0.125.0` / `2.54.0`) (note: occurs only in the downgraded SDK env; wave 2 review did not re-run this item separately)**: In the default install without `--override` (`anthropic==0.125.0`, `openai==2.54.0`, which still use `httpx` rather than `httpx2`), `openlit.init()` automatically enables `opentelemetry-instrumentation-httpx`, emitting an extra `POST` child span per LLM call. Measured `/api/metrics/request/total` (`operationType="llm"`) counts that `httpx POST` span as an LLM request, doubling `total_requests` (**2×**). Tokens and total cost are unaffected, but averages like cost/tokens per request are halved.
   - **OpenAI reasoning clarification**: OpenLIT SDK emits no reasoning field on `chat/reasoning`. On `responses/reasoning` and `responses_stream/reasoning`, it writes non-standard `gen_ai.usage.reasoning_tokens = 640` (filling the README's untested gap), while total output (900) and cost (`$0.00915`) remain accurate.

7. **Built-in Go `otlp-receiver` defaults to 32 MiB on both protocols (higher than OTel Collector's 4 MiB / 20 MiB) with zero attribute truncation, but server logs are completely silent on rejection (measured)**
   - Required `payload/text_8m` (OpenInference 16.0 MB, OpenLIT 8.0 MB; gRPC & HTTP; Simple & Batch), `10 × 250 KiB` / `20 × 250 KiB` / `40 × 250 KiB` (20.5 MB, below 20 MiB), and the review follow-up **`45 × 250 KiB` (23,080,311 B, ~23.1 MB > 20 MiB, 45/45 stored)** all landed 100% intact in ClickHouse with no truncation (8,008,928 B attributes stored verbatim).
   - Limit probes confirm: HTTP `4318` has an exact hard cap of **`33,554,432` bytes (32 MiB)** via byte-exact probing (over-limit returns `HTTP 413: 'payload too large'`). gRPC `4317` also defaults to **32 MiB** (from server error `StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (34603338 vs. 33554432)`; probed at 31 MiB pass / 33 MiB reject, without byte-exact probing).
   - **Server-side silence**: Neither `413` nor `RESOURCE_EXHAUSTED` produces a single error or warn line (**0 lines**) in `ind-openlit-platform-openlit` container logs, leaving drops invisible to server-log monitoring.

---

## 4. Limits of the Test

1. **Browser UI rendering not tested**: All platform values come from direct calls to OpenLIT 2.2.0 Next.js backend REST APIs (`/api/metrics/llm/cost/total`, `/api/metrics/llm/token/time`, `/api/metrics/llm/token/request/average`, `/api/metrics/request/total`, `/api/metrics/request`, `/api/metrics/request/trace/<id>`) and direct ClickHouse queries, not browser rendering.
2. **OTLP Metrics pipeline and scheduled rollups not tested**: Main tests followed `run_case.py` (`disable_metrics=True`) over the Traces pipeline. Although `native_openlit_init_openai_cached` verified that `openlit.init(otlp_endpoint=...)` with metrics enabled matches on the Traces dashboard, ClickHouse `otel_metrics_*` tables and background `openlit_llm_rollups` jobs were not inspected separately.
3. **LangChain / LangGraph and concurrent aborted streams not tested**: Tests covered all three native SDKs per `PROTOCOL.md`'s minimum set (sync, async, streaming), excluding LangChain/LangGraph wrappers and `stream_break` / `stream_fail` aborts.
4. **OpenLIT custom pricing UI config not tested**: OpenLIT Platform supports configuring external pricing sync jobs in the UI (startup logs show `No auto-pricing configs to restore` by default); only the out-of-the-box official `docker-compose.yml` defaults were tested.

---

## 5. Reproducible Scripts and Config Inventory

All files are in `industry/openlit-platform/`:
- `docker-compose.yml`: adapted from official `docker-compose.yml` with dedicated local ports (`42400/42417/42418/42423/42490`) and container prefix `ind-openlit-platform-`.
- `assets/clickhouse-config.xml`, `assets/clickhouse-init.sh`, `assets/nats.conf`: official init configs pulled from `openlit/openlit` `main`.
- `overrides.txt`: `uv pip install --override` pins (`anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1`).
- `test_backend.py`: launches local mock servers (`42501–42503`), runs all Anthropic / OpenAI / Gemini × OpenLIT (latest SDK override, SDK tracing off, default downgraded SDK) / OpenLLMetry / OpenInference scenarios, and reads full attributes back from ClickHouse (outputs `raw_backend.json`).
- `test_platform_api.py`: logs into OpenLIT 2.2.0 API with the built-in seeded user to check global metrics and per-trace queries (outputs `raw_platform_api.json`).
- `test_api_isolated.py`: truncates ClickHouse between combinations for isolated runs, verifying exact OpenLIT 2.2.0 API figures plus native `openlit.init()`, unreachable `pricing_json`, and parent-child deduplication controls (outputs `raw_api_isolated.json`).
- `test_payload.py`: tests OpenLIT `otlp-receiver` under gRPC / HTTP × Simple / Batch for `payload/text_8m` and `10×/20×/40×250 KiB` batches (outputs `raw_payload.json`).
- `analyze.py`: helper script formatting stored attributes from `raw_backend.json`.

Reproduction steps:
```bash
# 1. Start OpenLIT Platform stack
docker compose -p ind-openlit-platform -f industry/openlit-platform/docker-compose.yml up -d --wait

# 2. Build OpenLIT override venv and default control venv
uv venv industry/openlit-platform/_venv_openlit_latest
uv pip install --python industry/openlit-platform/_venv_openlit_latest/bin/python \
  --override industry/openlit-platform/overrides.txt \
  openlit anthropic openai google-genai opentelemetry-sdk \
  opentelemetry-exporter-otlp-proto-http opentelemetry-exporter-otlp-proto-grpc

uv venv industry/openlit-platform/_venv_openlit_default
uv pip install --python industry/openlit-platform/_venv_openlit_default/bin/python \
  openlit anthropic openai google-genai opentelemetry-sdk \
  opentelemetry-exporter-otlp-proto-http opentelemetry-exporter-otlp-proto-grpc

# 3. Run full test suite and API / payload checks
python3 industry/openlit-platform/test_backend.py
python3 industry/openlit-platform/test_platform_api.py
python3 industry/openlit-platform/test_api_isolated.py
python3 industry/openlit-platform/test_payload.py

# 4. Clean up containers, volumes, and pulled images
docker compose -p ind-openlit-platform -f industry/openlit-platform/docker-compose.yml down -v
docker rmi ghcr.io/openlit/openlit:latest clickhouse/clickhouse-server:24.4.1 nats:2.10-alpine
```
