# Langfuse Cloud (US Region, Hobby Plan) — tracecheck Results

> **Test date**: 2026-12-01 | **Region / Host**: US (`https://us.cloud.langfuse.com`) | **Server version**: `4.91.0` (`GET /api/public/health`)
> **Method**: Local mock providers (`mock_anthropic.py`, `mock_openai.py`, `mock_gemini.py`, zero real LLM API calls); telemetry exported to Langfuse Cloud over OTLP/HTTP and the native `langfuse` Python SDK, then read back via `GET /api/public/v2/observations` and `GET /api/public/models`. Every conclusion below is marked **[measured]** or **[inferred]**.

## Free-Tier (Hobby) Limits & Quota Used

- **Plan**: Langfuse Cloud **Hobby** (free, no credit card required)
- **Documented limits** (source: [`https://langfuse.com/pricing`](https://langfuse.com/pricing) / [`https://langfuse.com/pricing.md`](https://langfuse.com/pricing.md), fetched 2026-12-01):
  - **Included monthly volume**: **50,000 units / month** (where 1 billable unit = 1 trace, 1 observation [span/generation/event], 1 score, or 1 facet summary; see [billable units docs](https://langfuse.com/docs/administration/billable-units.md))
  - **Historical data access**: **30 days**
  - **Users**: up to **2 users**
  - **Ingestion throughput**: **1,000 requests / min**
  - **Public API rate limits**: General API `30 req/min`, Observations API v2 `30 req/min`, Datasets API `100 req/min`, Metrics API v2 `100 req/day`, Legacy Metrics API `100 req/day`
- **Quota consumed by this test** **[measured]**:
  - **OTLP suite** (`27` scenarios): `33` traces + `33` observations (`GENERATION`) + `0` scores + `0` facet summaries = **`66` billable units**
  - **Native Python SDK suite** (`8` scenarios): `8` traces + `11` observations (`9` `GENERATION` + `2` `SPAN`) + `0` scores + `0` facet summaries = **`19` billable units**
  - **Total**: **`41` traces + `44` observations = `85` billable units** (**0.17%** of the 50,000 units/month Hobby allowance; zero real LLM API calls, zero account/billing modifications)

---

## 1. Service, Version, and How It Was Run

- **Service & version [measured]**:
  - Langfuse Cloud (managed SaaS), US region (`https://us.cloud.langfuse.com`)
  - `GET /api/public/health` → `HTTP 200 {"status":"OK","version":"4.91.0"}` (self-hosted Langfuse previously tested in repo README was `4.88.0`)
- **Ingestion paths tested [measured]**:
  - **OTLP/HTTP**: `https://us.cloud.langfuse.com/api/public/otel/v1/traces` with HTTP Basic Auth (`public_key:secret_key`), `SimpleSpanProcessor`, isolated `uv run --no-project` environment per scenario
  - **Native Python SDK**: `langfuse==5.2.0` (`from langfuse.openai import OpenAI` and `@observe` / `get_client()`), exporting over the SDK's built-in OTel exporter
- **Read-back API endpoints [measured]**:
  - `GET /api/public/v2/observations?fields=core,basic,model,usage,metadata,time&fromStartTime=...&toStartTime=...` → `HTTP 200` (matched deterministically by 32-hex OTel `traceId`)
  - `GET /api/public/models` → `HTTP 200` (**265** pre-seeded Langfuse-managed models; **113** include a `reasoning_tokens` price key; **31** include a `1h` cache write price key)
  - `GET /api/public/traces` and `GET /api/public/observations` (legacy v3 endpoints) → **`HTTP 410 Gone`** (`error: "LANGFUSE_V3_API_REMOVED"`, removed on Cloud Nov 16–19, 2026; see Finding 7 below)
- **Built-in Cloud model prices verified via `GET /api/public/models` (`Standard` tier) [measured]**:
  - `claude-sonnet-4-5-20250929` (matches `claude-sonnet-4-5`): `input` `$3.00/M`, `output` `$15.00/M`, `input_cache_read` / `input_cached_tokens` / `cache_read_input_tokens` `$0.30/M`, `input_cache_creation` / `input_cache_creation_5m` / `cache_creation_input_tokens` `$3.75/M`, `input_cache_creation_1h` `$6.00/M`, `output_reasoning_tokens` / `output_reasoning` / `reasoning_tokens` `$15.00/M`
  - `gpt-5` (matches `gpt-5`): `input` `$1.25/M`, `input_cache_read` / `input_cached_tokens` / `cache_read_input_tokens` `$0.125/M`, `output` `$10.00/M`, `output_reasoning_tokens` / `output_reasoning` / `reasoning_tokens` `$10.00/M`
  - `gemini-2.5-pro` (matches `gemini-2.5-pro`, Standard tier ≤200k): `input` / `input_text` `$1.25/M`, `input_cache_read` / `input_cached_tokens` `$0.125/M`, `output` / `output_text` / `thoughts_token_count` / `thoughtsTokenCount` / `output_reasoning_tokens` / `output_reasoning` `$10.00/M` (**no `reasoning_tokens` price key**)
- **Client package versions (exact versions resolved in `uv` environments) [measured]**:
  - OTel SDK: `opentelemetry-sdk==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3`
  - Provider SDKs: `anthropic==2.16.0`, `openai==3.62.0`, `google-genai==3.6.1` (`google-genai==2.34.0` for `otel-contrib@genai2`)
  - OpenLLMetry: `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`, `opentelemetry-instrumentation-google-generativeai==0.63.1`
  - OpenInference: `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7`
  - OTel contrib Gemini: `opentelemetry-instrumentation-google-genai==1.3b0` (with `google-genai==2.34.0`)
  - Native Langfuse SDK: `langfuse==5.2.0`
- **Local mocks & isolation**:
  - Local mocks bound strictly inside exclusive port range `46400–46449` (OTLP suite: Anthropic `46411`, OpenAI `46412`, Gemini `46413`; native SDK suite: Anthropic `46421`, OpenAI `46422`). No Docker containers used.
  - Credentials loaded in memory only from `~/.tracecheck-secrets/langfuse-cloud.env`.
- **Re-run scripts** (all in `industry/langfuse-cloud/`):
  - `lf_common.py`: in-memory secret loading, OTLP/API helpers, and record redaction
  - `run_otlp_one.py`: single-scenario isolated OTLP runner
  - `test_otlp_cloud.py` → `raw_otlp_results.json`: runs all 27 OTLP scenarios and reads back via `v2/observations` + `models`
  - `run_native_sdk.py` + `test_native_sdk.py` → `raw_native_results.json`: runs all 8 native `langfuse==5.2.0` SDK scenarios and reads back via `v2/observations`
  - `analyze.py`: compares saved raw results against ground truth

---

## 2. Scenario × Stack Results

> **Abbreviations**: `in` = non-cached/fresh `input`, `cr` = `input_cached_tokens`, `cw` = `input_cache_creation`, `cw5m` = `input_cache_creation_5m`, `cw1h` = `input_cache_creation_1h`, `out` = `output`, `oreas` = `output_reasoning_tokens`, `reas*` = non-standard `reasoning_tokens`, `tot` = `usageDetails.total`. All usage-bearing observations (`39` of `44`) had `usagePricingTierName="Standard"`; the remaining `5` observations with empty usage (`3` `chat_stream_no_usage` `GENERATION`s and `2` empty native-SDK `SPAN`s) had `usagePricingTierName=null`. Cross-references written as `README #N` refer to finding numbers in the repository root `README.md`, distinct from Findings 1–7 in §3 below.

### 2.1 Anthropic (`claude-sonnet-4-5`, matched `claude-sonnet-4-5-20250929`) — OTLP

| Scenario | Stack | Stored / Sent Spans (Traces) | Stored `usageDetails` (per observation) | Stored `totalCost` (sum) | Truth (tokens; cost) | Verdict |
|---|---|---:|---|---:|---:|---|
| `create/cache_write` | `openllmetry` | **2 / 2** (2 traces, README #1) | SDK: `in=37, cw=1900, cr=0, out=111, tot=2048`<br>OLLM: `in=37, cw=1900, cr=0, out=111, tot=2048` | `$0.017802` (**2.0000×**) | `2048`; `$0.008901` | ❌ **2.0000×** (README #1 duplicate SDK-native span; each span individually exact) |
| `create/cache_read` | `openllmetry` | **2 / 2** (2 traces, README #1) | SDK: `in=41, cw=13, cr=1900, out=123, tot=2077`<br>OLLM: `in=41, cw=13, cr=1900, out=123, tot=2077` | `$0.0051735` (**2.0000×**) | `2077`; `$0.00258675` | ❌ **2.0000×** (README #1 duplicate SDK-native span) |
| `create_stream/cumulative` | `openllmetry` | **2 / 2** (2 traces, README #1) | SDK: `in=41, cw=13, cr=1900, out=123, tot=2077`<br>OLLM: `in=41, cw=13, cr=1900, out=124 (README #2), tot=2078` | `$0.0051885` (**2.0058×**) | `2077`; `$0.00258675` | ❌ **2.0058×** (README #1 duplicate + README #2 OpenLLMetry +1 stream output token) |
| `create/thinking` | `openllmetry` | **2 / 2** (2 traces, README #1) | SDK: `in=29, out=150, oreas=650, tot=829`<br>OLLM: `in=29, out=800 (no reas, README #4), tot=829` | `$0.024174` (**2.0000×**) | `829`; `$0.012087` | ❌ **2.0000×** (README #1 duplicate; README #4 OLLM omits reasoning breakdown) |
| `create/cache_write_1h` | `openllmetry` | **2 / 2** (2 traces, README #1) | SDK: `in=37, cw5m=0, cw1h=1900, out=111, tot=2048` (`$0.013176`)<br>OLLM: `in=37, cw=1900(5m), out=111, tot=2048` (`$0.008901`) | `$0.022077` (**1.6755×**) | `2048`; `$0.013176` | ❌ **1.6755×** (1.0000× SDK 1h + 0.6755× OLLM 5m) |
| `create/cache_write_mixed` | `openllmetry` | **2 / 2** (2 traces, README #1) | SDK: `in=37, cw5m=400, cw1h=1500, out=111, tot=2048` (`$0.012276`)<br>OLLM: `in=37, cw=1900(5m), out=111, tot=2048` (`$0.008901`) | `$0.021177` (**1.7251×**) | `2048`; `$0.012276` | ❌ **1.7251×** (1.0000× SDK mixed + 0.7251× OLLM 5m) |
| `create/cache_write_1h` | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 (1 trace) | OLLM: `in=37, cw=1900, cr=0, out=111, tot=2048` | `$0.008901` (**0.6755×**) | `2048`; `$0.013176` | ❌ **0.6755×** (−32.45%): removes README #1 duplicate, loses 1h TTL (README #8) |
| `create/cache_write_1h` | `sdk_only` (Anthropic SDK native only) | 1 / 1 (1 trace) | SDK: `in=37, cw=0, cw5m=0, cw1h=1900, out=111, tot=2048` | `$0.013176` (**1.0000×**) | `2048`; `$0.013176` | ✅ Exact tokens & exact 1h cache write pricing (`$6.00/M`) |
| `create/cache_write` | `openinference` | 1 / 1 (1 trace) | `in=37, cw=1900, out=111, tot=2048` | `$0.008901` (**1.0000×**) | `2048`; `$0.008901` | ✅ Exact |
| `create/cache_read` | `openinference` | 1 / 1 (1 trace) | `in=41, cr=1900, cw=13, out=123, tot=2077` | `$0.00258675` (**1.0000×**) | `2077`; `$0.00258675` | ✅ Exact |
| `create_stream/cumulative` | `openinference` | 1 / 1 (1 trace) | `in=41, cr=1900, cw=13, out=123, tot=2077` | `$0.00258675` (**1.0000×**) | `2077`; `$0.00258675` | ✅ Exact |
| `create/thinking` | `openinference` | 1 / 1 (1 trace) | `in=29, out=150, oreas=650, tot=829` | `$0.012087` (**1.0000×**) | `829`; `$0.012087` | ✅ Exact |
| `create/cache_write_1h` | `openinference` | 1 / 1 (1 trace) | `in=37, cw=1900, out=111, tot=2048` | `$0.008901` (**0.6755×**) | `2048`; `$0.013176` | ❌ **0.6755×** (−32.45%): OpenInference omits TTL, billed at 5m rate (README #8) |
| `create/cache_write_mixed` | `openinference` | 1 / 1 (1 trace) | `in=37, cw=1900, out=111, tot=2048` | `$0.008901` (**0.7251×**) | `2048`; `$0.012276` | ❌ **0.7251×** (−27.49%): OpenInference omits TTL, billed at 5m rate (README #8) |

### 2.2 OpenAI (`gpt-5`, matched `gpt-5`) — OTLP + Synthetic A/B Controls

| Scenario | Stack | Stored / Sent Spans | Stored `usageDetails` & scalar `(in/out/tot)` | Stored `totalCost` (`costDetails`) | Truth (tokens; cost) | Verdict |
|---|---|---:|---|---:|---:|---|
| `chat/cached` | `openllmetry` | 1 / 1 | `in=86, cr=1920, out=300, reas*=0, tot=2306` `(2006/300/2306)` | `$0.0033475` (**1.0000×**) | `2306`; `$0.0033475` | ✅ Exact |
| `chat/reasoning` | `openllmetry` | 1 / 1 | `in=120, out=900, reas*=640, cr=0, tot=1020` `(120/900/1020)` | **`$0.01555`** (**1.6995×**) (`in=$0.00015, out=$0.009, reas*=$0.0064`) | `1020`; `$0.00915` | ❌ **README #14 reproduces**: reasoning double-billed (+`$0.0064`, +69.95%) |
| `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | `{}` `(0/0/0)` | `None` (`$0`) | API omits usage (README #13) | ⚠️ Empty usage stored cleanly (no fabrication; $0) |
| `responses/reasoning` | `openllmetry` | 1 / 1 | `in=120, out=900, reas*=640, cr=0, tot=1020` `(120/900/1020)` | **`$0.01555`** (**1.6995×**) (`in=$0.00015, out=$0.009, reas*=$0.0064`) | `1020`; `$0.00915` | ❌ **README #14 reproduces** on Responses API (+69.95%) |
| `chat/cached` | `openinference` | 1 / 1 | `in=86, cr=1920, out=300, oreas=0, prompt_details.audio=0, output_audio_tokens=0, tot=2306` `(2006/300/2306)` | `$0.0033475` (**1.0000×**) | `2306`; `$0.0033475` | ✅ Exact (0-valued non-standard `prompt_details.audio` also stored) |
| `chat/reasoning` | `openinference` | 1 / 1 | `in=120, out=260, oreas=640, cr=0, prompt_details.audio=0, output_audio_tokens=0, tot=1020` `(120/900/1020)` | `$0.00915` (**1.0000×**) | `1020`; `$0.00915` | ✅ Exact (reasoning subtracted from output; 0-valued `prompt_details.audio` also stored) |
| `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | `{}` `(0/0/0)` | `None` (`$0`) | API omits usage (README #13) | ⚠️ Empty usage stored cleanly ($0) |
| `openai_reasoning_spec` | `synthetic` (`gen_ai.usage.reasoning.output_tokens=640`, no `total_tokens`) | 1 / 1 | `in=120, out=260, oreas=640, tot=1020` `(120/900/1020)` | `$0.00915` (**1.0000×**) | `1020`; `$0.00915` | ✅ Control confirms spec key subtracts properly |
| `openai_reasoning_nonstandard` | `synthetic` (`gen_ai.usage.reasoning_tokens=640`, no `total_tokens`) | 1 / 1 | `in=120, out=900, reas*=640, tot=1660` `(120/900/1660)` | **`$0.01555`** (**1.6995×**) | `1020`; `$0.00915` | ❌ **README #14 A/B control**: cost **1.6995×** AND `total` **1.6275×** (`1660`) |

### 2.3 Gemini (`gemini-2.5-pro`, matched `gemini-2.5-pro`) — OTLP

| Scenario | Stack | Stored / Sent Spans | Stored `usageDetails` & scalar `(in/out/tot)` | Stored `totalCost` | Truth (tokens; cost) | Verdict |
|---|---|---:|---|---:|---:|---|
| `generate/thinking` | `openinference` | 1 / 1 | `in=120, out=260, oreas=640, tot=1020` `(120/900/1020)` | `$0.00915` (**1.0000×**) | `1020`; `$0.00915` | ✅ Exact |
| `generate/thinking` | `openllmetry` | 1 / 1 | `in=120, out=900, reas*=640, tot=1020` `(120/900/1020)` | `$0.00915` (**1.0000×**) | `1020`; `$0.00915` | ⚠️ Cost 1.00× (unsubtracted `out=900` + `reas*=640` still stored; **[inferred]** unbilled because `gemini-2.5-pro` lacks a `reasoning_tokens` price key) |
| `generate/cached` | `otel-contrib@genai2` | 1 / 1 | `in=86, cr=1920, out=300, text.input_tokens=2006, text.cache_read.input_tokens=1920, tot=6232` **`(5932/300/6232)`** | `$0.0033475` (**1.0000×**) | `2306`; `$0.0033475` | ❌ **README #16 reproduces**: `total` **2.7025×** (`6232`), `inputUsage` **2.9571×** (`5932`); cost 1.00× |
| `generate/thinking` | `otel-contrib@genai2` | 1 / 1 | `in=120, out=260, oreas=640, text.input_tokens=120, tot=1140` **`(240/900/1140)`** | `$0.00915` (**1.0000×**) | `1020`; `$0.00915` | ❌ **README #16 reproduces**: `total` **1.1176×** (`1140`), `inputUsage` **2.0000×** (`240`); cost 1.00× |

### 2.4 Native Langfuse Python SDK (`langfuse==5.2.0`)

| Scenario | Provider / Model | Stored / Sent Obs (Traces) | Stored Observations & `usageDetails` | Stored `totalCost` (sum) | Truth (tokens; cost) | Verdict |
|---|---|---:|---|---:|---:|---|
| `langfuse.openai` `chat/cached` | OpenAI `gpt-5` | 1 / 1 (1 trace) | `GENERATION`: `in=86, cr=1920, out=300, tot=2306` | `$0.0033475` (**1.0000×**) | `2306`; `$0.0033475` | ✅ Exact |
| `langfuse.openai` `chat/reasoning` | OpenAI `gpt-5` | 1 / 1 (1 trace) | `GENERATION`: `in=120, out=260, oreas=640, tot=1020` | `$0.00915` (**1.0000×**) | `1020`; `$0.00915` | ✅ Exact (no README #14 double-billing) |
| `langfuse.openai` `chat_stream_usage/cached` | OpenAI `gpt-5` | 1 / 1 (1 trace) | `GENERATION`: `in=86, cr=1920, out=300, tot=2306` | `$0.0033475` (**1.0000×**) | `2306`; `$0.0033475` | ✅ Exact |
| `langfuse.openai` `chat_stream_no_usage/cached` | OpenAI `gpt-5` | 1 / 1 (1 trace) | `GENERATION`: `usageDetails={}` | `None` (`$0`) | API omits usage (README #13) | ⚠️ Empty usage stored cleanly ($0; does not inject `include_usage` or fabricate counts) |
| `langfuse.openai` `responses/reasoning` | OpenAI `gpt-5` | 1 / 1 (1 trace) | `GENERATION`: `in=120, out=260, oreas=640, tot=1020` | `$0.00915` (**1.0000×**) | `1020`; `$0.00915` | ✅ Exact |
| `@observe()` + `langfuse.openai` `chat/reasoning` | OpenAI `gpt-5` | 2 / 2 (1 trace) | Parent `SPAN` (`{}`) + Child `GENERATION` (`in=120, out=260, oreas=640, tot=1020`) | `$0.00915` (**1.0000×**) | `1020`; `$0.00915` | ✅ Exact nesting, no duplication |
| `@observe()` + plain `anthropic.Anthropic` `create/cache_write_1h` | Anthropic `claude-sonnet-4-5` | 2 / 2 (1 trace) | Parent `SPAN` (`{}`) + Child `GENERATION` `anthropic.messages.create` (`in=37, cw5m=0, cw1h=1900, out=111, tot=2048`) | `$0.013176` (**1.0000×**) | `2048`; `$0.013176` | ✅ Exact: `langfuse` SDK auto-exports Anthropic's native OTel span with accurate 1h pricing |
| `@observe(as_type="generation")` + `update_current_generation` + plain `anthropic.Anthropic` `create/cache_write_1h` | Anthropic `claude-sonnet-4-5` | **2 / 2** (1 trace, parent+child `GENERATION`) | Parent `GENERATION` (`in=37, cw1h=1900, out=111, tot=2048`, `$0.013176`) + Child `GENERATION` `anthropic.messages.create` (`in=37, cw5m=0, cw1h=1900, out=111, tot=2048`, `$0.013176`) | **`$0.026352`** (**2.0000×**) | `2048`; `$0.013176` | ❌ **2.0000×** (README #1 + README #20): both manual generation and Anthropic SDK native span billed in the same trace |

---

## 3. Findings

1. **Langfuse Cloud `4.91.0` reproduces README #1, README #8, README #14, and README #16, prices 100% of usage-bearing generations immediately, and removes v3 read APIs [measured]; parity with self-hosted `4.88.0` and avoidance of README #5 are [inferred].**
   - **[measured]** Langfuse Cloud `4.91.0` exposes **265** pre-seeded managed models via `GET /api/public/models` and matched + priced 100% of usage-bearing generations immediately (`0` uncosted usage observations across all 35 scenarios). **[inferred]** Cloud users avoid README #5 (where a fresh self-hosted worker can start before migrations and price everything at `$0`) because managed Cloud environments do not expose that fresh-install race condition.
   - **[measured]** All four OTel usage/span behaviors — README #1, README #8, README #14, and README #16 — reproduced verbatim on `us.cloud.langfuse.com` (`4.91.0`). **[inferred]** Compared against the previously recorded self-hosted `4.88.0` results in the repo README (self-hosted was not re-run here), Cloud `4.91.0` matches self-hosted `4.88.0` on these token/cost ingestion behaviors.

2. **README #14 still reproduces on Langfuse Cloud `4.91.0`: OpenAI reasoning tokens are double-billed (`1.6995×`) when sent under OpenLLMetry's non-standard `gen_ai.usage.reasoning_tokens` [measured].**
   - On both `openai/openllmetry/chat_reasoning` and `openai/openllmetry/responses_reasoning`, Langfuse Cloud stored `usageDetails: {"reasoning_tokens": 640, "input": 120, "output": 900, "total": 1020, "input_cached_tokens": 0}` and billed `costDetails: {"reasoning_tokens": 0.0064, "input": 0.00015, "output": 0.009, "input_cached_tokens": 0, "total": 0.01555}` — **`$0.01555` vs. truth `$0.00915` (`1.6995×`, +`$0.0064` = `640 × $10/M`)**.
   - **Internal field mismatch [measured]**: On these observations, scalar `inputCost` (`$0.00015`) + `outputCost` (`$0.009`) equals `$0.00915`, which does **not** equal `totalCost` (`$0.01555`), because `reasoning_tokens` does not start with `input_` or `output_` and sits outside both buckets. Similarly, OpenLLMetry's own `gen_ai.usage.total_tokens=1020` kept `usageDetails.total` / `totalUsage` at `1020`, whereas our `synthetic/openai_reasoning_nonstandard` A/B control (identical attributes without `gen_ai.usage.total_tokens`) inflated `usageDetails.total` / `totalUsage` to **`1660` (`1.6275×`)** as well as `totalCost` to **`$0.01555` (`1.6995×`)**.
   - **A/B control & model-price asymmetry [measured]**: Sending the OTel spec attribute `gen_ai.usage.reasoning.output_tokens=640` (`synthetic/openai_reasoning_spec`) or OpenInference's `llm.token_count.completion_details.reasoning=640` (`openai/openinference/chat_reasoning`) caused Langfuse Cloud to subtract reasoning from output (`output: 260, output_reasoning_tokens: 640, total: 1020`) and bill **`$0.00915` (`1.0000×`)**. On `gemini/openllmetry/generate_thinking`, the same non-standard `gen_ai.usage.reasoning_tokens=640` was again left unsubtracted (`output: 900, reasoning_tokens: 640`), yet cost was **`$0.00915` (`1.0000×`)** **[measured]** — **[inferred]** solely because `gemini-2.5-pro` lacks a `reasoning_tokens` key in Cloud's price table (while **113 of 265** Cloud models — including `gpt-5` and `claude-sonnet-4-5-20250929` — do price `reasoning_tokens` **[measured]**).

3. **README #16 still reproduces on Langfuse Cloud `4.91.0`: OTel per-modality sub-counts inflate `usageDetails.total` (`2.7025×`) and `inputUsage` (`2.9571×`) [measured].**
   - On `gemini/otel_contrib_genai2/generate_cached` (`google-genai==2.34.0` + `opentelemetry-instrumentation-google-genai==1.3b0`), Langfuse Cloud passed through `text.input_tokens: 2006` and `text.cache_read.input_tokens: 1920` as additive usage keys alongside `input: 86`, `input_cached_tokens: 1920`, and `output: 300`, producing `totalUsage = usageDetails.total = 6232` (**2.7025×** truth `2306`) and `inputUsage = 5932` (**2.9571×** truth `2006`, because both keys contain `input`).
   - On `gemini/otel_contrib_genai2/generate_thinking`, `text.input_tokens: 120` inflated `totalUsage = 1140` (**1.1176×** truth `1020`) and `inputUsage = 240` (**2.0000×** truth `120`).
   - Dollar cost remained **`1.0000×`** (`$0.0033475` and `$0.00915`) because `gemini-2.5-pro`'s price table defines `input_text` rather than `text.input_tokens`. **[inferred]** Any token-based dashboard, quota, or alert reading `inputUsage` or `totalUsage` from OTel GenAI modality-aware instrumentors will over-report by 1.1×–3.0×.

4. **1-hour and mixed Anthropic cache write pricing works accurately on Langfuse Cloud `4.91.0` when Anthropic SDK private TTL attributes are present, preserving the README #1 vs. README #8 trade-off [measured].**
   - On `anthropic/sdk_only/create_cache_write_1h` (and the SDK-native spans in `openllmetry` and `@observe()`), Langfuse Cloud read `anthropic.usage.cache_creation.ephemeral_5m_input_tokens` and `anthropic.usage.cache_creation.ephemeral_1h_input_tokens`, mapped them to `input_cache_creation_5m` (`$3.75/M`) and `input_cache_creation_1h` (`$6.00/M`), zeroed `input_cache_creation`, and billed **`$0.013176` (`1.0000×`)** on `1h` and **`$0.012276` (`1.0000×`)** on `mixed` (`400` @ 5m + `1500` @ 1h).
   - Both `openinference` and `openllmetry` with `ANTHROPIC_OPEN_TELEMETRY=false` drop TTL granularity and fall back to the 5m rate (`$3.75/M`), underbilling `1h` at **`$0.008901` (`0.6755×`, −32.45%)** and `mixed` at **`$0.008901` (`0.7251×`, −27.49%)**.

5. **README #1 (duplicate Anthropic SDK-native span) still reproduces on Cloud `4.91.0` — and also triggers a native Langfuse SDK `@observe(as_type="generation")` double-billing trap [measured].**
   - **OTLP + OpenLLMetry**: With `anthropic==2.16.0` and `opentelemetry-instrumentation-anthropic==0.63.1`, every Anthropic call created **2 root `GENERATION` observations in 2 separate traces**, doubling tokens and cost (`2.0000×` on `cache_write`, `cache_read`, `thinking`; `2.0058×` on `create_stream/cumulative` due to OpenLLMetry's README #2 `+1` output token; `1.6755×` on `1h`; `1.7251×` on `mixed`) and doubling Langfuse Cloud billable units (`4` units/call instead of `2`).
   - **Native `langfuse==5.2.0` SDK + `@observe(as_type="generation")`**: Because `langfuse==5.2.0` configures an OTel `TracerProvider` whose default span filter (`is_default_export_span`) exports any span carrying `gen_ai.*` attributes, calling plain `anthropic.Anthropic` (`>= 1.14.0`, default `ANTHROPIC_OPEN_TELEMETRY` ON) inside `@observe(as_type="generation")` with `client.update_current_generation(...)` exported **both** the manual parent `GENERATION` (`tracecheck-observe-gen-anthropic-1h`) and the SDK-native child `GENERATION` (`anthropic.messages.create`, `parentObservationId` set to the parent) in the **same trace**. Langfuse Cloud billed both (`$0.013176 + $0.013176 = $0.026352`, **`2.0000×`**), matching README #20 (no parent-child deduplication).
   - **Safe native pattern [measured]**: Using `@observe()` (default `as_type="span"`, no manual `update_current_generation`) around plain `anthropic.Anthropic` produced 1 empty parent `SPAN` + 1 child `GENERATION` (`anthropic.messages.create`) billed at exact **`$0.013176` (`1.0000×`)** with full 1h cache accuracy.

6. **Native `langfuse.openai` wrapper (`langfuse==5.2.0`) bills OpenAI Chat, Streaming (`include_usage=True`), Responses, and `@observe()` nesting accurately (`1.0000×`), avoiding README #14 [measured].**
   - `langfuse.openai.OpenAI` attaches OpenAI's raw `usage` JSON to `langfuse.observation.usage_details`. Langfuse Cloud `4.91.0` properly normalized both Chat Completions (`prompt_tokens_details` / `completion_tokens_details`) and Responses API (`input_tokens_details` / `output_tokens_details`), subtracting cached tokens from `input` and reasoning tokens from `output` (`1.0000×` across all 5 usage-bearing scenarios).
   - On `chat_stream_no_usage/cached`, `langfuse.openai` did not auto-inject `stream_options={"include_usage": True}` and did not estimate tokens, storing `usageDetails: {}` and `totalCost: null` (same as OTLP stacks, README #13).

7. **Langfuse Cloud permanently removed the v3 public read endpoints `GET /api/public/traces` and `GET /api/public/observations` (`HTTP 410 Gone`) [measured].**
   - Both endpoints returned `HTTP 410` with error code `LANGFUSE_V3_API_REMOVED`:
     - `GET /api/public/traces`: `"GET /api/public/traces is a Langfuse v3 API. Langfuse v3 APIs were removed from Langfuse Cloud: they were switched off during scheduled brownouts from November 16 to 18, 2026, and have stayed off since November 19, 2026. Migrate this request to GET /api/public/v2/observations?fields=core,basic,usage&fromStartTime=<from>&toStartTime=<to>."`
     - `GET /api/public/observations`: `"GET /api/public/observations is a Langfuse v3 API. ... Migrate this request to GET /api/public/v2/observations?fromStartTime=<from>&toStartTime=<to>."`
   - Both responses also note: `"The only path to live data is OpenTelemetry ingestion combined with GET /api/public/v2/observations and GET /api/public/v2/metrics. All other public APIs may have data delays of several minutes."` **[inferred]** Scripts or integrations targeting self-hosted Langfuse v3 endpoints will break on Langfuse Cloud unless migrated to `/api/public/v2/observations`.

---

## 4. Limits of the Test

- **No large-payload / batch limit probes**: Per `CLOUD_PROTOCOL.md`, `PROTOCOL.md` section 4 (`payload/text_8m`, `10 × 250 KiB` batches) was omitted to stay minimal on the Hobby free tier. Cloud OTLP/HTTP payload caps were not measured.
- **Read-back via Observations API v2 only**: All token/cost figures were verified from `GET /api/public/v2/observations` and `GET /api/public/models`. `GET /api/public/v2/metrics` (rate-limited to 100 req/day on Hobby) and the Langfuse Cloud web UI charts were not queried directly; trace-level rollups in the UI are **[inferred]** to sum observation `totalCost` / `usageDetails` per `traceId` (consistent with the v3 deprecation guidance in Finding 7 above and self-hosted `4.88.0`).
- **Mock payloads only**: Local mocks used small prompts (`< 200k` tokens), so multi-tier pricing conditions (such as `gemini-2.5-pro`'s `Large Context >200k` or `Priority` tiers present in `/api/public/models`) were not exercised (`usagePricingTierName="Standard"` on all `39` usage-bearing observations; `null` on the `5` empty-usage observations).
- **Stacks not re-tested on Cloud**: OpenLIT (README #17–#19), LangChain/LangGraph (README #6–#7), streaming early-exit (README #9), and `langfuse` SDK integrations for Gemini/Bedrock were not run on Cloud to keep quota usage minimal.
