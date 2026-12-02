# Datadog LLM Observability (Agent Observability) — tracecheck Report

> **Date tested:** 2026-12-01  
> **Product:** Datadog LLM Observability (rebranded **Agent Observability** in the UI and pricing page), site `datadoghq.com` (US1), 14-day trial account.  
> **Evidence labels:** Every conclusion below is explicitly marked **(measured)** or **(inferred)**. All credentials were loaded in memory only from `~/.tracecheck-secrets/datadog.env`; no real LLM API calls, account changes, or billing actions were performed.

---

## Free-Tier / Trial Limits and Quota Used

### Official Pricing and Free-Tier / Trial Limits

Checked on `2026-12-01` from Datadog's official pricing page and documentation:
- Pricing page (Agent Observability / LLM Observability): <https://www.datadoghq.com/pricing/>
- OTel instrumentation docs: <https://docs.datadoghq.com/llm_observability/instrument/otel_instrumentation/>
- Cost estimation & metrics docs: <https://docs.datadoghq.com/llm_observability/investigate/cost/>

| Tier / Parameter | Official Limit / Price (source: `datadoghq.com/pricing/`) |
|---|---|
| **Platform trial** | **14-day free trial** of the Datadog platform (this test ran on a 14-day trial org on `datadoghq.com`). |
| **Agent Observability Free tier** | **$0/month**, up to **40,000 LLM spans / month**, **15-day trace retention**, unlimited context & evaluations, full feature access, no credit card required. |
| **Agent Observability Pro tier** | **$160/month** annual (**$200/month** month-to-month, **$240/month** on-demand) including **100,000 LLM spans / month**, 15-day trace retention, 15-month trace metrics retention. |
| **Additional LLM spans (overage)** | **$3.50 / 10K LLM spans** (annual), **$4.20 / 10K** (month-to-month), **$5.00 / 10K** (on-demand). |
| **Billable unit** | **LLM spans only** (*"not tool spans, workflow spans, or retrieval spans"*). |
| **Extended retention add-ons** | 30-day `$6.50 / 10K`, 60-day `$8.00 / 10K`, 90-day `$9.00 / 10K` LLM spans/month. |
| **Sensitive Data Scanner (SDS)** | Included at no extra cost: 1 GB SDS processing per 10K LLM spans. |

### Quota Used in This Test (measured)

- **Smoke test** ([smoke_test.py](smoke_test.py), [raw_smoke.json](raw_smoke.json)): 2 LLM calls (1 `ddtrace` + 1 OTLP) -> **2 LLM spans stored**.
- **Main scenario matrix** ([test_datadog_all.py](test_datadog_all.py), [raw_results.json](raw_results.json)): 50 scenarios (34 OTLP scenarios emitting 40 OTel spans + 16 native `ddtrace`/`ddtrace-run` scenarios emitting 16 spans) -> **55 LLM spans stored** (1 OTLP no-opt-in control span dropped as expected).
- **Diagnostic probes** ([run_probes.py](run_probes.py), [raw_probes.json](raw_probes.json)): 4 native `ddtrace` probes -> **4 LLM spans stored**.
- **Total consumed:** **56 mock LLM calls**, **62 spans exported**, **61 LLM spans stored** — **0.153%** of the 40,000 LLM spans/month free-tier allowance. No section-4 large-payload tests were run.

---

## 1. Service, Versions, and How It Was Run

### Ingestion and Readback Architecture

Two ingestion paths were tested against local stdlib mocks (`mock_anthropic.py`, `mock_openai.py`, `mock_gemini.py`) on exclusive local ports `46151` (Anthropic), `46152` (OpenAI), and `46153` (Gemini); no Docker containers were used:

1. **Path (a) — OTLP/HTTP direct intake** ([run_otlp.py](run_otlp.py)):
   - Endpoint: `https://otlp.datadoghq.com/v1/traces` (`http/protobuf`, `OTLPSpanExporter` with `SimpleSpanProcessor`).
   - Headers: `dd-api-key`, `dd-otlp-source: llmobs`, `DD-LLMObs-Enabled: true`, and `dd-ml-app: <unique_ml_app>`.
   - Resource attributes: `service.name=<unique_ml_app>`, `deployment.environment=tracecheck`, `dd_llmobs_enabled=true`.
   - Plus a negative control (`otlp-ctrl-no-conv-flag`) sending only `dd-api-key` and `dd-otlp-source: llmobs` without `DD-LLMObs-Enabled` / `dd_llmobs_enabled`.
   - **Measured ingestion delay:** **258.1 s** (smoke test) and **241.1 s** (main matrix) from export flush to searchable in the LLM Observability Spans Search API (~4.0–4.3 minutes, matching Datadog's documented 3–5 minute OTLP conversion delay).

2. **Path (b) — Native `ddtrace` LLM Observability SDK** ([run_ddtrace.py](run_ddtrace.py)):
   - `LLMObs.enable(ml_app=<unique_ml_app>, integrations_enabled=True, agentless_enabled=True, site="datadoghq.com", api_key=..., env="tracecheck", service=<unique_ml_app>)`, plus 1 CLI verification via `ddtrace-run` with `DD_LLMOBS_ENABLED=1`, `DD_LLMOBS_AGENTLESS_ENABLED=1`, `DD_LLMOBS_ML_APP=<unique_ml_app>`.
   - `DD_TRACE_GIT_METADATA_ENABLED=false` set for clean test runs.
   - **Measured ingestion delay:** **34.9 s** on the very first span to a brand-new org (including ~25 s initial index provisioning, during which the search API returned `HTTP 400 No valid indexes specified`), **27.9 s** on the main matrix, and **17.2 s** on the 4-probe follow-up.

3. **Readback API** ([dd_common.py](dd_common.py), [readback_all.py](readback_all.py)):
   - `POST https://api.datadoghq.com/api/v2/llm-obs/v1/spans/events/search` (`Content-Type: application/vnd.api+json`, headers `DD-API-KEY` and `DD-APPLICATION-KEY` with scope `llm_observability_read`), filtered by unique `tags.ml_app` per scenario for 100% isolation.
   - Datadog stores all `metrics.estimated_*_cost` values as integer **nanodollars** (`1e-9` USD; e.g., `3347500` = `$0.0033475`).

### Client Package Versions (Python 3.13.2, isolated `uv` venvs)

| Stack | Provider SDKs | Instrumentation / Tracing Packages |
|---|---|---|
| `openllmetry` | `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1` | `opentelemetry-sdk==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3`, `opentelemetry-instrumentation-{anthropic,openai,google-generativeai}==0.63.1` |
| `openinference` | `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1` | `opentelemetry-sdk==1.45.3`, `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7` |
| `none` (Anthropic SDK native) | `anthropic==2.16.0` | `opentelemetry-sdk==1.45.3` (no third-party instrumentor; exercises Anthropic SDK's built-in `com.anthropic.sdk.python` OTel spans) |
| `ddtrace` | `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1` | `ddtrace==4.17.2` (no provider SDK downgrades required) |

### Backend Model Pricing Table Observed (measured from nanodollar cost metrics)

| Model requested | Datadog `matched_model_provider` / `matched_model_name` | Input / 1M | Cache Read / 1M | Cache Write 5m / 1M | Cache Write 1h / 1M | Output / 1M | Notes |
|---|---|---:|---:|---:|---:|---:|---|
| `claude-sonnet-4-5` | `anthropic` / `claude-sonnet-4-5` (`exact`, `context_tier:short`) | `$3.00` | `$0.30` | `$3.75` (1.25x) | `$6.00` (2.0x) | `$15.00` | Matches Anthropic official `claude-sonnet-4-5` list prices exactly (note: `PROTOCOL.md` lists Sonnet 5.5 `$2/$10`; ground truth below uses `claude-sonnet-4-5` list prices to match the model requested by `run_otlp.py`/`run_ddtrace.py`). |
| `gpt-5` | `openai` / `gpt-5` (`exact`, `context_tier:untiered`) | `$1.25` | `$0.125` | — | — | `$10.00` | Matches `PROTOCOL.md` exactly. |
| `gemini-2.5-pro` | `google` / `gemini-2.5-pro` (`exact`, `context_tier:untiered`) | **`$0.75`** | **`$0.075`** | — | — | **`$3.75`** | Differs from `PROTOCOL.md`'s pre-retirement `$1.25/$10/$0.125`; matches Google's Dec 1, 2026 retirement reroute of `gemini-2.5-pro` to `gemini-3.8-flash` introductory pricing (`$0.75/$3.75`, `$0.075` cached) (**inferred** from web search; rates themselves **measured**). |

---

## 2. Scenario x Stack Results

> **Ground truth (per single model call):**
> - Anthropic (`claude-sonnet-4-5`, `$3/$15`, cr `$0.30`, cw5m `$3.75`, cw1h `$6.00`):
>   - `cache_write`: `in=1937 (37 fresh + 1900 cw5m), out=111` -> **`$0.008901`**
>   - `cache_read` / `stream`: `in=1954 (41 fresh + 1900 cr + 13 cw5m), out=123` -> **`$0.00258675`**
>   - `thinking`: `in=29, out=800 (650 reasoning)` -> **`$0.012087`**
>   - `cache_write_1h`: `in=1937 (37 fresh + 1900 cw1h), out=111` -> **`$0.013176`**
>   - `cache_write_mixed`: `in=1937 (37 fresh + 400 cw5m + 1500 cw1h), out=111` -> **`$0.012276`**
> - OpenAI (`gpt-5`, `$1.25/$10`, cr `$0.125`):
>   - `cached`: `in=2006 (86 fresh + 1920 cr), out=300` -> **`$0.0033475`**
>   - `reasoning`: `in=120, out=900 (640 reasoning)` -> **`$0.009150`**
>   - `chat_stream_no_usage/cached`: mock sends no usage unless `include_usage=true` is added; true model call cost is `$0.0033475`.
> - Gemini (`gemini-2.5-pro`):
>   - `cached`: `in=2006 (86 fresh + 1920 cr), out=300` -> **`$0.0013335`** at Datadog's catalog `$0.75/$3.75/$0.075` (`$0.0033475` at pre-retirement `$1.25/$10/$0.125`).
>   - `thinking`: `in=120, out=900 (260 cand + 640 thoughts)` -> **`$0.003465`** at Datadog's catalog `$0.75/$3.75` (`$0.009150` at pre-retirement `$1.25/$10`).

### 2.1 Anthropic (`claude-sonnet-4-5`)

| Scenario | Path / Stack | Sent / Stored Spans | Stored Tokens (`in / non_cached / cr / cw [5m,1h] / out / reas`) | Stored Total Cost (sum of spans) | Truth Cost | Ratio vs Truth | Verdict |
|---|---|---:|---|---:|---:|---:|---|
| `create/cache_write` | OTLP / `openllmetry` (default) | 2 / 2 | OLLM: `1937/37/0/1900/111/—`; SDK: `1937/1937/0/—/111/—` | `$0.008901 + $0.007476 = $0.016377` | `$0.008901` | **1.840x** | FAIL (duplicate span + SDK `cache_write` ignored) |
| `create/cache_read` | OTLP / `openllmetry` (default) | 2 / 2 | OLLM: `1954/41/1900/13/123/—`; SDK: `1954/54/1900/—/123/—` | `$0.00258675 + $0.002577 = $0.00516375` | `$0.00258675` | **1.996x** | FAIL (duplicate span + SDK `cache_write` ignored) |
| `create_stream/cumulative` | OTLP / `openllmetry` (default) | 2 / 2 | OLLM: `1954/41/1900/13/124/—`; SDK: `1954/54/1900/—/123/—` | `$0.00260175 + $0.002577 = $0.00517875` | `$0.00258675` | **2.002x** | FAIL (duplicate + OLLM +1 stream out + SDK cw ignored) |
| `create/thinking` | OTLP / `openllmetry` (default) | 2 / 2 | OLLM: `29/29/0/0/800/—`; SDK: `29/29/0/0/800/650` | `$0.012087 + $0.012087 = $0.024174` | `$0.012087` | **2.000x** | FAIL (duplicate span; OLLM drops reasoning) |
| `create/cache_write_1h` | OTLP / `openllmetry` (default) | 2 / 2 | OLLM: `1937/37/0/1900/111/—`; SDK: `1937/1937/0/—/111/—` | `$0.008901 + $0.007476 = $0.016377` | `$0.013176` | **1.243x** | FAIL (2x dup collides with 1h->5m and 1h->base underbill) |
| `create/cache_write_mixed` | OTLP / `openllmetry` (default) | 2 / 2 | OLLM: `1937/37/0/1900/111/—`; SDK: `1937/1937/0/—/111/—` | `$0.008901 + $0.007476 = $0.016377` | `$0.012276` | **1.334x** | FAIL (2x dup + mixed TTL ignored on both spans) |
| `create/cache_write` | OTLP / `openllmetry` (`SDK off`) | 1 / 1 | `1937/37/0/1900/111/—` | `$0.008901` | `$0.008901` | **1.000x** | PASS (maps non-standard `cache_creation`) |
| `create/cache_read` | OTLP / `openllmetry` (`SDK off`) | 1 / 1 | `1954/41/1900/13/123/—` | `$0.00258675` | `$0.00258675` | **1.000x** | PASS |
| `create_stream/cumulative` | OTLP / `openllmetry` (`SDK off`) | 1 / 1 | `1954/41/1900/13/124/—` | `$0.00260175` | `$0.00258675` | **1.006x** | FAIL (upstream OLLM +1 output token, finding #2) |
| `create/thinking` | OTLP / `openllmetry` (`SDK off`) | 1 / 1 | `29/29/0/0/800/—` | `$0.012087` | `$0.012087` | **1.000x** | WARN (cost exact; reasoning=absent, upstream OLLM #4) |
| `create/cache_write_1h` | OTLP / `openllmetry` (`SDK off`) | 1 / 1 | `1937/37/0/1900/111/—` | `$0.008901` | `$0.013176` | **0.676x** | FAIL (-32.45%; 1h priced at 5m `$3.75/M`) |
| `create/cache_write` | OTLP / `none` (Anthropic SDK 2.16) | 1 / 1 | `1937/1937/0/—/111/—` | `$0.007476` | `$0.008901` | **0.840x** | FAIL (-16.01%; spec `cache_write.input_tokens` ignored) |
| `create/cache_read` | OTLP / `none` (Anthropic SDK 2.16) | 1 / 1 | `1954/54/1900/—/123/—` | `$0.002577` | `$0.00258675` | **0.996x** | FAIL (13 cw tokens billed at base `$3/M`, not `$3.75/M`) |
| `create/thinking` | OTLP / `none` (Anthropic SDK 2.16) | 1 / 1 | `29/29/0/0/800/650` | `$0.012087` | `$0.012087` | **1.000x** | PASS (reasoning=650, `est_reasoning_cost=$0.00975`) |
| `create/cache_write_1h` | OTLP / `none` (Anthropic SDK 2.16) | 1 / 1 | `1937/1937/0/—/111/—` | `$0.007476` | `$0.013176` | **0.567x** | FAIL (-43.26%; ignores both spec `cache_write` & private `1h`) |
| `create/cache_write` | OTLP / `openinference` | 1 / 1 | `1937/37/0/1900/111/—` | `$0.008901` | `$0.008901` | **1.000x** | PASS |
| `create/cache_read` | OTLP / `openinference` | 1 / 1 | `1954/41/1900/13/123/—` | `$0.00258675` | `$0.00258675` | **1.000x** | PASS |
| `create_stream/cumulative` | OTLP / `openinference` | 1 / 1 | `1954/41/1900/13/123/—` | `$0.00258675` | `$0.00258675` | **1.000x** | PASS |
| `create/thinking` | OTLP / `openinference` | 1 / 1 | `29/29/0/0/800/650` | `$0.012087` | `$0.012087` | **1.000x** | PASS (reasoning=650, `est_reasoning_cost=$0.00975`) |
| `create/cache_write_1h` | OTLP / `openinference` | 1 / 1 | `1937/37/0/1900/111/—` | `$0.008901` | `$0.013176` | **0.676x** | FAIL (-32.45%; OpenInference omits TTL, priced at 5m) |
| `create/cache_write` | Native `ddtrace` | 1 / 1 | `1937/37/0/1900 [1900,0]/111/—` | `$0.008901` | `$0.008901` | **1.000x** | PASS |
| `create/cache_read` | Native `ddtrace` | 1 / 1 | `1954/41/1900/13 [13,0]/123/—` | `$0.00258675` | `$0.00258675` | **1.000x** | PASS |
| `create/cache_read` | Native `ddtrace-run` CLI | 1 / 1 | `1954/41/1900/13 [13,0]/123/—` | `$0.00258675` | `$0.00258675` | **1.000x** | PASS (identical to `LLMObs.enable`) |
| `create_stream/cumulative` | Native `ddtrace` | 1 / 1 | `1954/41/1900/13 [13,0]/123/—` | `$0.00258675` | `$0.00258675` | **1.000x** | PASS (no +1 bug, no double-sum) |
| `create_stream/output_only` | Native `ddtrace` | 1 / 1 | `1954/41/1900/13 [13,0]/123/—` | `$0.00258675` | `$0.00258675` | **1.000x** | PASS |
| `create/thinking` | Native `ddtrace` | 1 / 1 | `29/29/0/0/800/—` (`role_reasoning=560`) | `$0.012087` | `$0.012087` | **1.000x** | WARN (cost exact; `reasoning_output_tokens` dropped; role split guessed 560 vs 650) |
| `create/cache_write_1h` | Native `ddtrace` | 1 / 1 | `1937/37/0/1900 [0,1900]/111/—` | `$0.013176` | `$0.013176` | **1.000x** | PASS (exact 1h rate `$6/M`, `est_cw_1h=$0.0114`) |
| `create/cache_write_mixed` | Native `ddtrace` | 1 / 1 | `1937/37/0/1900 [400,1500]/111/—` | `$0.012276` | `$0.012276` | **1.000x** | PASS (exact 5m `$0.0015` + 1h `$0.0090`) |
| `create_stream/cache_write_1h` (probe) | Native `ddtrace` | 1 / 1 | `1937/37/0/1900 [1900,0]/111/—` | `$0.008901` | `$0.013176` | **0.676x** | FAIL (-32.45%; streaming drops `ephemeral_1h_input_tokens`) |
| `create_stream/cache_write_mixed` (probe) | Native `ddtrace` | 1 / 1 | `1937/37/0/1900 [1900,0]/111/—` | `$0.008901` | `$0.012276` | **0.725x** | FAIL (-27.49%; streaming drops `cache_creation` breakdown) |

### 2.2 OpenAI (`gpt-5`)

| Scenario | Path / Stack | Sent / Stored Spans | Stored Tokens (`in / non_cached / cr / out / reas`) | Stored Total Cost | Truth Cost | Ratio vs Truth | Verdict |
|---|---|---:|---|---:|---:|---:|---|
| `chat/cached` | OTLP / `openllmetry` | 1 / 1 | `2006/86/1920/300/—` | `$0.0033475` | `$0.0033475` | **1.000x** | PASS |
| `chat/reasoning` | OTLP / `openllmetry` | 1 / 1 | `120/120/0/900/—` (tag `usage.reasoning_tokens:640`) | `$0.009150` | `$0.009150` | **1.000x** | WARN (cost exact, no double-bill; `reasoning_output_tokens` missing) |
| `chat_stream_no_usage/cached` | OTLP / `openllmetry` | 1 / 1 | `—/—/—/—/—` (`cost_estimate_status:skipped_tokens_missing`) | `$0` (omitted) | `$0.0033475` | **0.000x** | EXPECTED (API sent no usage; honest skip, no fabricated bill) |
| `chat_stream_usage/cached` | OTLP / `openllmetry` | 1 / 1 | `2006/86/1920/300/—` | `$0.0033475` | `$0.0033475` | **1.000x** | PASS |
| `responses/reasoning` | OTLP / `openllmetry` | 1 / 1 | `120/120/0/900/—` (tag `usage.reasoning_tokens:640`) | `$0.009150` | `$0.009150` | **1.000x** | WARN (cost exact; `reasoning_output_tokens` missing) |
| `chat/cached` | OTLP / `openinference` | 1 / 1 | `2006/86/1920/300/—` | `$0.0033475` | `$0.0033475` | **1.000x** | PASS |
| `chat/reasoning` | OTLP / `openinference` | 1 / 1 | `120/120/0/900/640` | `$0.009150` | `$0.009150` | **1.000x** | PASS (`est_reasoning_cost=$0.0064`, subset handled) |
| `chat_stream_no_usage/cached` | OTLP / `openinference` | 1 / 1 | `—/—/—/—/—` (`cost_estimate_status:skipped_tokens_missing`) | `$0` (omitted) | `$0.0033475` | **0.000x** | EXPECTED (honest skip) |
| `responses/reasoning` | OTLP / `openinference` | 1 / 1 | `120/120/0/900/640` | `$0.009150` | `$0.009150` | **1.000x** | PASS |
| `chat/cached` | Native `ddtrace` | 1 / 1 | `2006/86/1920/300/0` | `$0.0033475` | `$0.0033475` | **1.000x** | PASS |
| `chat/reasoning` | Native `ddtrace` | 1 / 1 | `120/120/0/900/640` | `$0.009150` | `$0.009150` | **1.000x** | PASS (`est_reasoning_cost=$0.0064`) |
| `chat_stream_usage/cached` | Native `ddtrace` | 1 / 1 | `2006/86/1920/300/0` | `$0.0033475` | `$0.0033475` | **1.000x** | PASS |
| `chat_stream_no_usage/cached` | Native `ddtrace` | 1 / 1 | `2006/86/1920/300/0` | `$0.0033475` | `$0.0033475` | **1.000x** | PASS (`ddtrace` auto-injected `stream_options.include_usage=True`) |
| `chat_stream_no_usage` w/ `include_usage=False` (probe) | Native `ddtrace` | 1 / 1 | `1970/1970/—/2/—` (unflagged client estimate!) | `$0.0024825` | `$0.0033475` | **0.742x** (7.09x input) | FAIL (unflagged fallback estimation; ignores cache; `cost_estimate_status:success`) |
| `responses/cached` | Native `ddtrace` | 1 / 1 | `2006/86/1920/300/0` | `$0.0033475` | `$0.0033475` | **1.000x** | PASS |
| `responses/reasoning` | Native `ddtrace` | 1 / 1 | `120/120/0/900/640` | `$0.009150` | `$0.009150` | **1.000x** | PASS |

### 2.3 Gemini (`gemini-2.5-pro`) & OTLP Opt-In Control

| Scenario | Path / Stack | Sent / Stored Spans | Stored Tokens (`in / non_cached / cr / out / reas`) | Stored Total Cost | Truth (DD catalog `$0.75/$3.75/$0.075`) | Truth (`PROTOCOL.md` `$1.25/$10/$0.125`) | Verdict |
|---|---|---:|---|---:|---:|---:|---|
| `generate/thinking` | OTLP / `openinference` | 1 / 1 | `120/120/0/900/640` | `$0.003465` | `$0.003465` (**1.000x**) | `$0.009150` (0.379x) | PASS (tokens & catalog math exact; `est_reasoning=$0.0024`) |
| `generate/cached` | OTLP / `openinference` | 1 / 1 | `2006/86/1920/300/—` | `$0.0013335` | `$0.0013335` (**1.000x**) | `$0.0033475` (0.398x) | PASS (tokens & catalog math exact) |
| `generate/thinking` | OTLP / `openllmetry` | 1 / 1 | `120/120/0/900/—` (tag `usage.reasoning_tokens:640`) | `$0.003465` | `$0.003465` (**1.000x**) | `$0.009150` (0.379x) | WARN (cost exact; `reasoning_output_tokens` missing) |
| `generate/cached` | OTLP / `openllmetry` | 1 / 1 | `2006/86/1920/300/—` | `$0.0013335` | `$0.0013335` (**1.000x**) | `$0.0033475` (0.398x) | PASS |
| `generate/cached` | Native `ddtrace` | 1 / 1 | `2006/86/1920/300/—` | `$0.0013335` | `$0.0013335` (**1.000x**) | `$0.0033475` (0.398x) | PASS |
| `generate/thinking` | Native `ddtrace` | 1 / 1 | `120/120/0/900/640` | `$0.003465` | `$0.003465` (**1.000x**) | `$0.009150` (0.379x) | PASS (`est_reasoning=$0.0024`, no double-bill) |
| `generate_stream/thinking` (probe) | Native `ddtrace` | 1 / 1 | `120/120/0/900/640` | `$0.003465` | `$0.003465` (**1.000x**) | `$0.009150` (0.379x) | PASS (cumulative stream chunks handled accurately) |
| `chat/cached` (no `DD-LLMObs-Enabled` / `dd_llmobs_enabled`) | OTLP / `openllmetry` (control) | 1 / **0** | — | — | `$0.0033475` | — | **DROPPED from LLMObs** (`dd-otlp-source=llmobs` alone is insufficient) |

---

## 3. Findings

1. **Reverse OTel spec-compatibility split on Anthropic cache writes — Datadog's OTLP mapper ignores the official `gen_ai.usage.cache_write.input_tokens` attribute (measured).**
   - On `otlp-anth-sdkonly-cw`, Anthropic SDK `2.16.0` sent `gen_ai.usage.cache_write.input_tokens=1900` (the OTel 1.37+ spec key). Datadog did **not** map it to `metrics.cache_write_input_tokens`; instead it demoted it into a string tag (`usage.cache_write.input_tokens:1900`), set `meta._dd.cache_reported=false`, left `non_cached_input_tokens=1937`, and billed **`$0.007476`** vs truth **`$0.008901`** (**`0.840x`**, `-16.01%`).
   - On `otlp-anth-ollm-nootel-cw`, OpenLLMetry sent its non-standard `gen_ai.usage.cache_creation.input_tokens=1900` — which Datadog **did** map to `metrics.cache_write_input_tokens=1900`, `non_cached_input_tokens=37`, and exact cost **`$0.008901`** (`1.000x`). OpenInference (`llm.token_count.prompt_details.cache_write=1900`) also mapped accurately (`$0.008901`, `1.000x`).
   - This matches Datadog's own attribute mapping table (which lists `gen_ai.usage.cache_creation.input_tokens` and underscore `gen_ai.usage.cache_write_input_tokens`, omitting dotted `gen_ai.usage.cache_write.input_tokens`). It is the exact same reverse spec-compat split observed on OpenObserve and Opik (tracecheck finding #24).

2. **Anthropic SDK `2.16.0` native spans are NOT deduplicated against OpenLLMetry on OTLP, inflating cost by 1.84x–2.00x (measured); native `ddtrace` has no duplication (measured).**
   - Under default `openllmetry` + `anthropic 2.16.0` (`otlp-anth-ollm-*`), every call produces two separate root LLM spans in Datadog (`anthropic.chat` from `opentelemetry.instrumentation.anthropic` and `POST /v1/messages` from `com.anthropic.sdk.python`). Both are stored and priced, yielding **`1.840x`** (`cache_write`), **`1.996x`** (`cache_read`), **`2.002x`** (`create_stream/cumulative`, adding OpenLLMetry's `+1` streaming output token bug #2), **`2.000x`** (`thinking`), and **`1.243x`** (`cache_write_1h`).
   - Setting `ANTHROPIC_OPEN_TELEMETRY=false` eliminates the duplicate span on OpenLLMetry; `openinference` (`3.3.9`) and native `ddtrace` (`4.17.2`) both store exactly 1 span per call.

3. **Anthropic 1-hour and mixed cache-write TTLs work 100% accurately on non-streaming `ddtrace`, FAIL on ALL OTLP paths, and regress to 5-minute pricing on streamed `ddtrace` calls (measured).**
   - **Native `ddtrace` non-streaming:** `dd-anth-cw1h` stored `ephemeral_1h_input_tokens=1900`, `estimated_cache_write_input_cost_1h=$0.0114`, total **`$0.013176`** (**`1.0000x`**). `dd-anth-cwmix` stored `ephemeral_5m_input_tokens=400` (`$0.0015`) + `ephemeral_1h_input_tokens=1500` (`$0.0090`), total **`$0.012276`** (**`1.0000x`**).
   - **Native `ddtrace` streaming bug (`ddtrace==4.17.2`):** On `dd-anth-stream-cw1h` and `dd-anth-stream-cwmix`, `ddtrace` reported `ephemeral_1h_input_tokens=0` and `ephemeral_5m_input_tokens=1900`, billing **`$0.008901`** in both cases (**`0.6755x` / `-32.45%`** on 1h and **`0.7251x` / `-27.49%`** on mixed). Inspection of `ddtrace/contrib/internal/anthropic/_streaming.py` (lines 139–147 and 229–247) confirms `_on_message_start_chunk` and `_on_message_delta_chunk` copy only `input_tokens`, `cache_creation_input_tokens`, and `cache_read_input_tokens`, discarding `usage.cache_creation` so `_extract_usage` falls back to 5-minute TTL (**measured** end-to-end + **measured** in SDK source).
   - **OTLP paths:** OpenLLMetry and OpenInference emit no TTL split and are priced at 5-minute rates (`$0.008901`, **`0.6755x`**). Anthropic SDK `2.16.0` emits `anthropic.usage.cache_creation.ephemeral_{5m,1h}_input_tokens`, but Datadog stores them as unparsed string tags alongside `usage.cache_write.input_tokens:1900`, pricing all 1,900 tokens at base input `$3.00/M` (`$0.007476`, **`0.5674x` / `-43.26%`**).

4. **Reasoning / thinking token handling is accurate on OpenInference, Anthropic SDK native, and `ddtrace` (OpenAI + Gemini), but dropped by `ddtrace` on Anthropic and unmapped from OpenLLMetry's non-standard attribute (measured).**
   - **`ddtrace` on Anthropic `create/thinking`:** `ddtrace/llmobs/_integrations/anthropic.py` never reads `output_tokens_details.thinking_tokens`. Datadog stores `output_tokens=800` and bills `$0.012087` (`1.000x`, since Anthropic prices thinking at the output rate), but `metrics.reasoning_output_tokens` and `metrics.estimated_reasoning_output_cost` are absent. Notably, Datadog's backend synthesizes `output_tokens_for_role_reasoning=560` and `output_tokens_for_role_assistant=240` from the character lengths of the thinking vs text blocks (`26` vs `10` chars) rather than the provider's `650` / `150` split (**inferred** mechanism, **measured** stored values `560`/`240`).
   - **OpenLLMetry on OpenAI (`chat/reasoning`, `responses/reasoning`) and Gemini (`generate/thinking`):** OpenLLMetry emits non-standard `gen_ai.usage.reasoning_tokens=640`, which Datadog places in string `tags` (`usage.reasoning_tokens:640`) instead of `metrics.reasoning_output_tokens`. Unlike Langfuse (finding #14), Datadog does **not** double-bill it (total cost remains `1.000x`), but reasoning token/cost breakdowns are lost.
   - **Working paths:** OpenInference (all 3 providers), Anthropic SDK native (`gen_ai.usage.reasoning.output_tokens`), and `ddtrace` on OpenAI (Chat + Responses) and Gemini (non-streaming + streaming) all populate `metrics.reasoning_output_tokens` and `metrics.estimated_reasoning_output_cost` accurately as a non-additive subset of `output_tokens`.

5. **OpenAI streaming without `include_usage`: OTLP skips billing honestly; `ddtrace` auto-injects `include_usage=True`, but silently falls back to unflagged estimation when usage is still absent (measured).**
   - On OTLP (`openllmetry` and `openinference`), `chat_stream_no_usage/cached` sends no token attributes; Datadog sets `tags: ["cost_estimate_status:skipped_tokens_missing"]` and omits `input_tokens`, `output_tokens`, and all `estimated_*_cost` fields (no fabricated cost; role-level token estimates like `input_tokens_for_role_system=2175` still appear).
   - On native `ddtrace` (`dd-oai-nousg`), when the caller omits `stream_options`, `ddtrace 4.17.2` **automatically injects `stream_options={"include_usage": True}`** (visible in stored `metadata.stream_options`), so the mock returns real usage (`2006 / 1920 / 300`) and Datadog bills `$0.0033475` (`1.0000x`).
   - **Fallback pitfall (`dd-oai-nousg-explicit-false` probe):** When the caller explicitly sets `stream_options={"include_usage": False}` (or hits an OpenAI-compatible server that ignores `include_usage`), `ddtrace` silently estimates tokens client-side via `_compute_prompt_tokens` / `_compute_completion_tokens`, emitting `input_tokens=1970, output_tokens=2, total_tokens=1972` with **no estimation flag** (`cost_estimate_status:success`, `meta._dd.cache_reported:true`). Because cached tokens are unknown to the estimator, all 1,970 input tokens are billed at full non-cached price (`$0.0024625` vs true input `$0.0003475` = **7.09x** input cost; total `$0.0024825` = **0.742x** because output `"mock reply"` was estimated as `2` tokens instead of `300`).

6. **OTLP conversion requires explicit `DD-LLMObs-Enabled: true` / `dd_llmobs_enabled=true`, and has ~4-minute ingestion latency vs ~17–35 s for `ddtrace` (measured).**
   - `otlp-ctrl-no-conv-flag` sent `dd-api-key` and `dd-otlp-source: llmobs` without `DD-LLMObs-Enabled: true` or resource `dd_llmobs_enabled=true`. Export returned HTTP 200 (`flush_ok=True`, `error=None`), but **0 spans** appeared in LLM Observability.
   - Ingestion latency from flush to searchability in `POST /api/v2/llm-obs/v1/spans/events/search`:
     - Native `ddtrace` agentless: **34.9 s** (cold fresh org; search returned `HTTP 400 {"errors":[{"status":"400","title":"Invalid Request","detail":"No valid indexes specified"}]}` for the first ~20 s before the LLM Obs index initialized), **27.9 s** (main run), **17.2 s** (warm probes).
     - OTLP/HTTP intake: **258.1 s** (smoke) and **241.1 s** (main run).

7. **Custom `base_url` model matching & `gemini-2.5-pro` pricing update (measured / inferred).**
   - Against local mocks (`127.0.0.1:46151/46152`), `ddtrace` recorded `model_provider: "unknown"` for Anthropic and OpenAI, yet Datadog's backend resolved `matched_model_provider` (`anthropic`/`openai`) and `model_match:exact`, computing accurate costs on every span.
   - For `gemini-2.5-pro`, every stack (OpenInference, OpenLLMetry, `ddtrace` sync & streaming) stored exact token counts (`2006/86/1920/300` and `120/120/0/900/640`) and was priced by Datadog at **`$0.75/M` input, `$3.75/M` output, `$0.075/M` cache read** (`$0.0013335` cached, `$0.003465` thinking — `1.0000x` against those rates; `0.398x`/`0.379x` vs `PROTOCOL.md`'s pre-retirement `$1.25/$10/$0.125`). Web search indicates Google retired `gemini-2.5-pro` on 2026-12-01 and rerouted calls to `gemini-3.8-flash` at `$0.75/$3.75` introductory pricing through 2026-12-31 (**inferred** reason for Datadog's catalog rate).

8. **OpenInference support is first-class; `ddtrace-run` matches `LLMObs.enable()` (measured).**
   - Unlike several backends (Laminar, Opik, OpenLIT Platform, Grafana Agent Observability) that drop or fail to price OpenInference spans, Datadog's OTLP intake mapped **every** OpenInference scenario across Anthropic, OpenAI, and Gemini (`100%` span ingestion, accurate inclusive cache subtraction, accurate reasoning subset tracking, accurate cost — subject only to OpenInference's lack of a 1h TTL field).
   - `ddtrace-run` (`ddrun-anth-cr`) produced byte-for-byte equivalent token metrics and cost (`$0.00258675`, `1.0000x`) to programmatic `LLMObs.enable(agentless_enabled=True)`.

---

## 4. Limits of the Test

- **No large-payload tests (`PROTOCOL.md` section 4):** Skipped per `CLOUD_PROTOCOL.md` quota rules (single-span 8 MiB and 10x250 KiB batch size/truncation limits on `otlp.datadoghq.com` and `ddtrace` agentless intake were not measured).
- **Read-only scope:** `DD_APP_KEY` was scoped strictly to `llm_observability_read`. Datadog APM traces (`/api/v2/spans/events/search`) and Datadog Metrics (`ml_obs.span.llm.cost`, `ml_obs.span.llm.tokens`) were not queried; all token and cost numbers were read directly from the LLM Observability Spans Search API (`/api/v2/llm-obs/v1/spans/events/search`).
- **Single-turn direct SDK calls only:** Multi-step framework wrappers (LangChain / LangGraph) and concurrent / aborted streams were not exercised against Datadog.
- **Local mocks (`127.0.0.1`):** Tested against `mock_anthropic.py`, `mock_openai.py`, and `mock_gemini.py` (no real provider calls). For `ddtrace`, custom `base_url` caused `model_provider="unknown"` on Anthropic/OpenAI spans, though Datadog's backend still resolved `matched_model_provider` via exact model name match.
- **No UI inspection:** Results were verified via API JSON payloads rather than browser screenshots of the Agent Observability UI.

---

## Re-running the Test

All scripts live in `industry/datadog/` and load credentials from `~/.tracecheck-secrets/datadog.env` (`DD_API_KEY`, `DD_APP_KEY`, `DD_SITE=datadoghq.com`):

1. Create isolated venvs under `/tmp/ind-datadog-{openllmetry,openinference,ddtrace}-venv` with the package versions listed in Section 1.
2. Run the 2-span smoke test: `python3 industry/datadog/smoke_test.py`
3. Run the 50-scenario OTLP + `ddtrace` matrix: `python3 industry/datadog/test_datadog_all.py` (or re-read existing sent runs with `python3 industry/datadog/readback_all.py`)
4. Run the 4 diagnostic `ddtrace` probes: `python3 industry/datadog/run_probes.py`
5. Summarize stored results: `python3 industry/datadog/analyze_results.py`
