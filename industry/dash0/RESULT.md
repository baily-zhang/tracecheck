# Dash0 (Cloud, AWS `us-east-1`) — tracecheck Report

> **Trial & Free-Tier Limits** (verified 2026-12-01):
> - **Free trial** ([dash0.com/pricing](https://www.dash0.com/pricing)): **14-day unlimited free trial**, **no credit card required**, full access to all features (tracing, logs, metrics, profiling, dashboards, alerting, AI Observability, and AI Credits).
> - **Post-trial pay-as-you-go rates** ([dash0.com/pricing](https://www.dash0.com/pricing)): Spans & span events **$0.06/1M ingest + $0.54/1M storage** ($0.60/1M total, 30-day retention; extended retention +$0.06/1M per 30 days up to 390 days); Metric data points **$0.02/1M ingest + $0.18/1M storage** (13-month retention). Synthetic metrics (`dash0_gen_ai_*`) are computed on-the-fly from stored spans at no extra ingestion/storage charge ([dash0.com/docs/dash0/opentelemetry/semconvs/metrics/gen-ai](https://www.dash0.com/docs/dash0/opentelemetry/semconvs/metrics/gen-ai)).
> - **Documented telemetry & API limits**:
>   - Span limits ([dash0.com/docs/dash0/cost-control/quotas-and-limits](https://www.dash0.com/docs/dash0/cost-control/quotas-and-limits)): max span name 128 chars; max attribute key 128 chars; max string span attribute value **128 KiB** (truncated values end with `(dash0_truncated)`); documented max **32 attributes per span** (see Finding 7 — not enforced at 32 in practice); trace-detail queries cap at 2,000 spans.
>   - HTTP API rate limits ([dash0.com/docs/dash0/cost-control/http-rate-limits](https://www.dash0.com/docs/dash0/cost-control/http-rate-limits)): representative defaults are Read 4,000/user (8,000/org) per 10s, Write 1,000/user (2,000/org) per 5m, Test 10/user (20/org) per 1m; standard API bodies cap at 256 KB (`413`), with larger payloads allowed on bulk/OTLP ingest endpoints.
> - **Quota used in this test** (measured): **65 spans / 65 traces** total (≈1,077 KiB / ~1.10 MB of attribute bytes alone before remaining probe attributes and OTLP framing — 273,355 B across the 27 LLM scenario spans plus 829,518 B across the 6 truncation probe strings — covering 27 LLM scenario spans, 33 targeted HTTP/gRPC probe spans, 4 follow-up probe spans, and 1 initial smoke span not preserved in the raw JSON files; ~$0.000039 at post-trial list rates).

Every conclusion below is explicitly labeled **(measured)** or **(inferred)**. Credentials were loaded in memory only from `~/.tracecheck-secrets/dash0.env`; no token, token prefix (`dash0.auth.token`), org ID, or email is written to any file.

---

## 1. Service, Version, and Setup

- **Service**: Dash0 managed cloud observability platform, trial organization in AWS region `us-east-1`.
- **Server-side schema / version indicators** (measured via `POST /api/spans` response): OTLP `schemaUrl: https://opentelemetry.io/schemas/1.36.0`; Dash0 does not expose a backend software build version header on `/api/spans` or `/api/prometheus`.
- **Ingestion endpoints**:
  - **OTLP/HTTP**: `https://ingress.us-east-1.aws.dash0.com/v1/traces` with headers `Authorization: Bearer <DASH0_AUTH_TOKEN>` and `Dash0-Dataset: default`.
  - **OTLP/gRPC**: `ingress.us-east-1.aws.dash0.com:4317` (TLS, `insecure=False`) with gRPC metadata `authorization: Bearer <DASH0_AUTH_TOKEN>` and `dash0-dataset: default`.
- **Readback APIs**:
  - Raw stored spans + Dash0 ingestion-time enrichments: `POST https://api.us-east-1.aws.dash0.com/api/spans` (returns OTLP JSON with `dash0.gen_ai.usage.cost` and any translated `gen_ai.*` attributes).
  - Dash0 GenAI synthetic metrics (PromQL): `GET https://api.us-east-1.aws.dash0.com/api/prometheus/api/v1/query?dataset=default&query=...`, querying `dash0_spans_total`, `dash0_gen_ai_chats_total`, `dash0_gen_ai_tokens_input_total`, `dash0_gen_ai_tokens_output_total`, `dash0_gen_ai_cache_tokens_input_total`, `dash0_gen_ai_cache_tokens_output_total`, and `dash0_gen_ai_usage_cost_total` grouped by `service_name`.
- **Isolation & local mocks**: Each scenario ran in its own process with a unique `service.name` (`tc-d0-<run_id>-<slug>`). Local tracecheck mock servers (`mock_anthropic.py`, `mock_openai.py`, `mock_gemini.py`) ran on exclusive local ports `46251`, `46252`, `46253` (inside assigned range `46250-46299`). No real LLM API calls and no Docker containers were used.
- **Client Python environment** (`uv` isolated venvs, CPython 3.13.2):
  - Provider SDKs: `anthropic==2.16.0`, `openai==3.62.0`, `google-genai==3.6.1`
  - OTel SDK: `opentelemetry-sdk==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3`, `opentelemetry-exporter-otlp-proto-grpc==1.45.3`
  - OpenLLMetry: `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`, `opentelemetry-instrumentation-google-generativeai==0.63.1`
  - OpenInference: `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7`
- **Dash0 built-in price catalog (measured via 1M-token single-dimension probes)**:
  - `claude-sonnet-4-5`: input **$3.00/M**, output **$15.00/M**, cache read **$0.30/M**, cache creation (5m) **$3.75/M**; no tested attribute triggered a 1h cache-write rate (absence of a 1h tier is **inferred**).
  - `claude-opus-4-5`: input **$5.00/M**, output **$25.00/M**.
  - `claude-haiku-4-5`: input **$1.00/M**, output **$5.00/M**.
  - `claude-opus-5-5`: input **$4.00/M**, output **$20.00/M**, cache read **$0.20/M** (matches `PROTOCOL.md` list prices).
  - `claude-sonnet-5-5`: input **$2.00/M**, output **$10.00/M**, cache read **$0.10/M** (matches `PROTOCOL.md` list prices).
  - `gpt-5`: input **$1.25/M**, output **$10.00/M**, cache read **$0.125/M**.
  - `gemini-2.5-pro`: input **$1.25/M**, output **$10.00/M**, cache read **$0.125/M**.
- **Re-run scripts** (all in `industry/dash0/`):
  - `dash0_common.py` — in-memory secret loader, OTLP/HTTP post helper, `/api/spans` readback (redacts `dash0.auth.token`), PromQL query helper.
  - `run_one.py` — isolated single-scenario runner (local mock + in-memory capture + Dash0 OTLP/HTTP export).
  - `test_llm_dash0.py` → `raw_llm_results.json` — runs the 21 LLM scenarios and reads back spans + PromQL synthetic metrics (updated to base64-decode Dash0's `spanId` to hex when matching sent spans).
  - `test_probes_dash0.py` → `raw_probes_results.json` — price catalog, cache/reasoning/exclusive-input semantics, model/cost precedence, 32-attribute limit, 128 KiB UTF-8 truncation, and OTLP/gRPC `:4317`.
  - `test_probes_followup.py` → `raw_probes_followup.json` — client `gen_ai.usage.cost` alone, `gen_ai.response.model` fallback, Opus/Sonnet 5.5 cache read rates, and PromQL check on operation-less / preset-cost spans.
  - `analyze.py` — verifies all stored values and cost ratios against tracecheck ground truth, and re-derives base64→hex `spanId` attribute-preservation matching across all 27 spans in `raw_llm_results.json`.

---

## 2. Scenario × Stack Results

> **Abbreviations**: `in` = input tokens; `cr` = cache read; `cw` = cache write / cache creation; `1h` = 1-hour cache-write tokens; `out` = output tokens; `reas` = reasoning/thinking tokens.
> **PromQL column** reports Dash0's synthetic metrics grouped by `service_name`: `dash0_gen_ai_tokens_input_total` (`in`), `dash0_gen_ai_cache_tokens_input_total` (`cr`), `dash0_gen_ai_tokens_output_total` (`out`), `dash0_gen_ai_chats_total` (`chats`), and `dash0_gen_ai_usage_cost_total` (`cost`). Dash0 has no synthetic metric for cache writes or reasoning tokens.

### 2.1 Anthropic (`claude-sonnet-4-5`, 12 isolated runs)

| Scenario | Stack | Stored / Sent Spans | Stored Span Token Attrs (`in / cr / cw / 1h / out / reas`) | PromQL Synthetic Metrics (`in / cr / out / chats`; `cost`) | Per-Span `dash0.gen_ai.usage.cost` | Ground Truth (`in / cr / cw5m / cw1h / out / reas`; `cost`) | Verdict |
|---|---|---:|---|---|---|---|---|
| `create/cache_write` | `openllmetry` | **2 / 2** (2 traces, #1) | SDK: `1937/0/1900(cache_write)/—/111/—`<br>OLLM: `1937/0/1900(cache_creation)/—/111/—` | `3874 / 0 / 222 / 2`<br>**`$0.016377`** (**1.8399×**) | SDK: **`$0.007476`** (0.8399×)<br>OLLM: `$0.008901` (1.0000×) | `1937/0/1900/0/111/0`<br>`$0.008901` | ❌ **1.84×** total (no dedup #1) + SDK post-rename `cache_write` ignored (−16.01%) |
| `create/cache_read` | `openllmetry` | **2 / 2** (2 traces, #1) | SDK: `1954/1900/13(cache_write)/—/123/—`<br>OLLM: `1954/1900/13(cache_creation)/—/123/—` | `3908 / 3800 / 246 / 2`<br>**`$0.00516375`** (**1.9962×**) | SDK: `$0.002577` (0.9962×)<br>OLLM: `$0.00258675` (1.0000×) | `1954/1900/13/0/123/0`<br>`$0.00258675` | ❌ **2.00×** total (no dedup #1); SDK 13 `cache_write` tokens priced as base input |
| `create_stream/cumulative` | `openllmetry` | **2 / 2** (2 traces, #1) | SDK: `1954/1900/13(cache_write)/—/123/—`<br>OLLM: `1954/1900/13(cache_creation)/—/124(#2)/—` | `3908 / 3800 / 247 / 2`<br>**`$0.00517875`** (**2.0020×**) | SDK: `$0.002577` (0.9962×)<br>OLLM: `$0.00260175` (1.0058×) | `1954/1900/13/0/123/0`<br>`$0.00258675` | ❌ **2.00×** total (#1 + #2 +1 output token + SDK `cache_write` ignored) |
| `create/thinking` | `openllmetry` | **2 / 2** (2 traces, #1) | SDK: `29/0/0/—/800/650`<br>OLLM: `29/0/0/—/800/—(#4)` | `58 / 0 / 1600 / 2`<br>**`$0.024174`** (**2.0000×**) | SDK: `$0.012087` (1.0000×)<br>OLLM: `$0.012087` (1.0000×) | `29/0/0/0/800/650`<br>`$0.012087` | ❌ **2.00×** total (no dedup #1); per-span cost accurate (no reasoning double-bill) |
| `create/cache_write_1h` | `openllmetry` | **2 / 2** (2 traces, #1) | SDK: `1937/0/1900(write)/1900(priv)/111/—`<br>OLLM: `1937/0/1900(creation)/—/111/—` | `3874 / 0 / 222 / 2`<br>**`$0.016377`** (**1.2429×**) | SDK: **`$0.007476`** (0.5674×)<br>OLLM: **`$0.008901`** (0.6755×) | `1937/0/0/1900/111/0`<br>`$0.013176` | ❌ **1.24×** total (two bugs cancel partially): SDK −43.26%, OLLM −32.45% (1h TTL ignored) |
| `create/cache_write_mixed` | `openllmetry` | **2 / 2** (2 traces, #1) | SDK: `1937/0/1900(write)/1500+400(priv)/111/—`<br>OLLM: `1937/0/1900(creation)/—/111/—` | `3874 / 0 / 222 / 2`<br>**`$0.016377`** (**1.3341×**) | SDK: **`$0.007476`** (0.6090×)<br>OLLM: **`$0.008901`** (0.7251×) | `1937/0/400/1500/111/0`<br>`$0.012276` | ❌ **1.33×** total: SDK ignores `cache_write` + 1h TTL; OLLM prices mixed as 5m |
| `create/cache_write_1h` (`ANTHROPIC_OPEN_TELEMETRY=false`) | `openllmetry` | 1 / 1 | OLLM: `1937/0/1900(creation)/—/111/—` | `1937 / 0 / 111 / 1`<br>**`$0.008901`** (**0.6755×**) | OLLM: **`$0.008901`** (0.6755×) | `1937/0/0/1900/111/0`<br>`$0.013176` | ❌ **−32.45%** underbill (1h cache write priced at 5m rate) |
| `create/cache_write` | `openinference` | 1 / 1 | `llm.token_count`: `1937/—/1900/—/111/—`<br>Dash0 added `gen_ai`: `1937/—/—/—/111/—` | `1937 / 0 / 111 / 1`<br>**`$0.007476`** (**0.8399×**) | **`$0.007476`** (0.8399×) | `1937/0/1900/0/111/0`<br>`$0.008901` | ❌ **−16.01%** underbill (OpenInference `cache_write` not translated to `gen_ai.*`) |
| `create/cache_read` | `openinference` | 1 / 1 | `llm.token_count`: `1954/1900/13/—/123/—`<br>Dash0 added `gen_ai`: `1954/—/—/—/123/—` | `1954 / 0 / 123 / 1`<br>**`$0.007707`** (**2.9794×**) | **`$0.007707`** (2.9794×) | `1954/1900/13/0/123/0`<br>`$0.00258675` | ❌ **+197.9% overbill** (`cache_read` not translated; `cr=0`, billed at full input rate!) |
| `create_stream/cumulative` | `openinference` | 1 / 1 | `llm.token_count`: `1954/1900/13/—/123/—`<br>Dash0 added `gen_ai`: `1954/—/—/—/123/—` | `1954 / 0 / 123 / 1`<br>**`$0.007707`** (**2.9794×**) | **`$0.007707`** (2.9794×) | `1954/1900/13/0/123/0`<br>`$0.00258675` | ❌ **+197.9% overbill** (same OpenInference cache-translation omission) |
| `create/thinking` | `openinference` | 1 / 1 | `llm.token_count`: `29/—/—/—/800/650`<br>Dash0 added `gen_ai`: `29/—/—/—/800/—` | `29 / 0 / 800 / 1`<br>**`$0.012087`** (**1.0000×**) | `$0.012087` (1.0000×) | `29/0/0/0/800/650`<br>`$0.012087` | ✅ Cost & base tokens exact (note: `reasoning` kept in `llm.*`, not translated to `gen_ai.*`) |
| `create/cache_write_1h` | `openinference` | 1 / 1 | `llm.token_count`: `1937/—/1900/—/111/—`<br>Dash0 added `gen_ai`: `1937/—/—/—/111/—` | `1937 / 0 / 111 / 1`<br>**`$0.007476`** (**0.5674×**) | **`$0.007476`** (0.5674×) | `1937/0/0/1900/111/0`<br>`$0.013176` | ❌ **−43.26%** underbill (`cache_write` not translated + 1h TTL ignored #8) |

### 2.2 OpenAI (`gpt-5`, 6 isolated runs)

| Scenario | Stack | Stored / Sent Spans | Stored Span Token Attrs (`in / cr / out / reas`) | PromQL Synthetic Metrics (`in / cr / out / chats`; `cost`) | Per-Span `dash0.gen_ai.usage.cost` | Ground Truth (`in / cr / out / reas`; `cost`) | Verdict |
|---|---|---:|---|---|---|---|---|
| `chat/cached` | `openllmetry` | 1 / 1 | `2006 / 1920 / 300 / 0(reasoning_tokens)` | `2006 / 1920 / 300 / 1`<br>**`$0.0033475`** (**1.0000×**) | `$0.0033475` (1.0000×) | `2006 / 1920 / 300 / 0`<br>`$0.0033475` | ✅ Exact tokens, cache, and cost |
| `chat/reasoning` | `openllmetry` | 1 / 1 | `120 / 0 / 900 / 640(reasoning_tokens)` | `120 / 0 / 900 / 1`<br>**`$0.00915`** (**1.0000×**) | `$0.00915` (1.0000×) | `120 / 0 / 900 / 640`<br>`$0.00915` | ✅ Exact cost (no reasoning double-bill even on non-spec key) |
| `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | `{}` (API sent no usage, #13) | `0 / 0 / 0 / 1`<br>`$0.00` | `None` (absent) | API sends no usage | ⚠️ Pass-through: `$0` / no fabricated tokens, no missing-usage flag |
| `chat/cached` | `openinference` | 1 / 1 | `llm.token_count`: `2006/1920/300/0`<br>Dash0 added `gen_ai`: `2006/—/300/—` | `2006 / 0 / 300 / 1`<br>**`$0.0055075`** (**1.6453×**) | **`$0.0055075`** (1.6453×) | `2006 / 1920 / 300 / 0`<br>`$0.0033475` | ❌ **+64.5% overbill** (`cache_read` not translated; `cr=0`, billed as uncached input!) |
| `chat/reasoning` | `openinference` | 1 / 1 | `llm.token_count`: `120/0/900/640`<br>Dash0 added `gen_ai`: `120/—/900/—` | `120 / 0 / 900 / 1`<br>**`$0.00915`** (**1.0000×**) | `$0.00915` (1.0000×) | `120 / 0 / 900 / 640`<br>`$0.00915` | ✅ Exact cost (`reasoning` preserved in `llm.*`, not translated to `gen_ai.*`) |
| `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | `{}` (API sent no usage, #13) | `0 / 0 / 0 / 1`<br>`$0.00` | `None` (absent) | API sends no usage | ⚠️ Pass-through: `$0` / no fabricated tokens, no missing-usage flag |

### 2.3 Gemini (`gemini-2.5-pro`, 3 isolated runs)

| Scenario | Stack | Stored / Sent Spans | Stored Span Token Attrs (`in / cr / out / reas`) | PromQL Synthetic Metrics (`in / cr / out / chats`; `cost`) | Per-Span `dash0.gen_ai.usage.cost` | Ground Truth (`in / cr / out / reas`; `cost`) | Verdict |
|---|---|---:|---|---|---|---|---|
| `generate/thinking` | `openinference` | 1 / 1 | `llm.token_count`: `120/—/900/640`<br>Dash0 added `gen_ai`: `120/—/900/—` | `120 / 0 / 900 / 1`<br>**`$0.00915`** (**1.0000×**) | `$0.00915` (1.0000×) | `120 / 0 / 900 / 640`<br>`$0.00915` | ✅ Exact tokens & cost (Dash0 translated `openinference.span.kind=LLM` → `chat`, so `chats=1`) |
| `generate/thinking` | `openllmetry` | 1 / 1 | `120 / — / 900 / 640(reasoning_tokens)` | `120 / 0 / 900 / `**`0`**<br>**`$0.00915`** (**1.0000×**) | `$0.00915` (1.0000×) | `120 / 0 / 900 / 640`<br>`$0.00915` | ⚠️ Exact tokens & cost, but **`dash0_gen_ai_chats_total = 0`** (`gen_ai.operation.name=generate_content`) |
| `generate/cached` | `openllmetry` | 1 / 1 | `2006 / 1920 / 300 / —` | `2006 / 1920 / 300 / `**`0`**<br>**`$0.0033475`** (**1.0000×**) | `$0.0033475` (1.0000×) | `2006 / 1920 / 300 / 0`<br>`$0.0033475` | ⚠️ Exact tokens, cache, & cost, but **`dash0_gen_ai_chats_total = 0`** |

### 2.4 Targeted Probes (Semantics, Precedence, Limits, and OTLP/gRPC)

| Probe | Input Sent | Dash0 Stored Result | Verdict |
|---|---|---|---|
| `px-sonnet45-cw-spec` | `claude-sonnet-4-5`, `in=1M`, `gen_ai.usage.cache_write.input_tokens=1M` | `dash0.gen_ai.usage.cost = $3.00` (base input rate) | ❌ Post-rename OTel semconv `cache_write` ignored |
| `px-sonnet45-cw-ollm` | `claude-sonnet-4-5`, `in=1M`, `gen_ai.usage.cache_creation.input_tokens=1M` | `dash0.gen_ai.usage.cost = $3.75` (5m write rate) | ✅ Pre-rename OTel semconv `cache_creation` recognized |
| `px-sonnet45-cw-old` | `claude-sonnet-4-5`, `in=1M`, `gen_ai.usage.cache_creation_input_tokens=1M` | `dash0.gen_ai.usage.cost = $3.00` (base input rate) | ❌ Legacy OLLM key ignored |
| `px-sonnet45-cw-both` | `in=1M`, both `cache_write=1M` & `cache_creation=1M` | `dash0.gen_ai.usage.cost = $3.75` | ✅ Only `cache_creation` applied (no double subtract) |
| `openlit-excl-cr` | `claude-sonnet-4-5`, `in=41`, `cr=1900`, `cache_creation=13`, `out=123` | `$0.00246375` (`max(0, 41-1900-13)*3 + 1900*0.3 + 13*3.75 + 123*15`) | ⚠️ Clamps fresh input to 0 (no negative cost, −4.75% vs `$0.00258675`) |
| `openlit-excl-cw` | `claude-sonnet-4-5`, `in=37`, `cache_creation=1900`, `out=111` | `$0.00879` (`max(0, 37-1900)*3 + 1900*3.75 + 111*15`) | ⚠️ Clamps fresh input to 0 (−1.25% vs `$0.008901`) |
| `oai-reas-spec` / `oai-reas-nonspec` | `gpt-5`, `in=120`, `out=900`, `reasoning.output_tokens=640` vs `reasoning_tokens=640` | Both `$0.00915` (1.0000×) | ✅ No double-billing on either key |
| `gem-reas-excl` / `gem-reas-incl` | `gemini-2.5-pro`, `in=120`, `reasoning.output_tokens=640`, `out=260` vs `out=900` | `$0.00275` (0.3005×) vs `$0.00915` (1.0000×) | ✅ Prices strictly off `output_tokens` (OTel-inclusive); OpenLIT #25 passes through |
| `prec-req-vs-resp-model` | `request.model=claude-haiku-4-5`, `response.model=claude-sonnet-4-5`, `in=1M` | `$1.00` (Haiku rate) | ⚠️ `gen_ai.request.model` takes precedence over `response.model` |
| `resp-model-only` | `response.model=claude-sonnet-4-5` only (no `request.model`), `in=1M` | `$3.00` (Sonnet rate) | ✅ Falls back to `gen_ai.response.model` when `request.model` absent |
| `prec-no-op-name` | `gpt-5`, `in=1M`, no `gen_ai.operation.name` | `$1.25` (also in PromQL `dash0_gen_ai_usage_cost_total=1.25`) | ✅ Cost computed even without `gen_ai.operation.name` |
| `prec-legacy-system` | `gen_ai.system=openai`, `gpt-5`, `in=1M` (no `gen_ai.provider.name`) | `$1.25` | ✅ Works with legacy `gen_ai.system` |
| `prec-client-cost` vs `client-genai-cost-only` | `gen_ai.usage.cost=99.99` + `dash0.gen_ai.usage.cost=88.88` vs `gen_ai.usage.cost=99.99` alone | `$88.88` (preserved on span **and** in PromQL `dash0_gen_ai_usage_cost_total=88.88`) vs `$1.25` (server-computed) | ⚠️ Ignores client `gen_ai.usage.cost`, but honors pre-set `dash0.gen_ai.usage.cost` on both span and PromQL cost metrics |
| `attrcap-{30..140}pad-end` | 35, 40, 55, 105, **145** sent attributes (`gen_ai.*` placed last) | **40, 45, 60, 110, 150** stored attributes, `droppedAttributesCount=0`, cost `$0.00225` | ⚠️ Documented 32-attribute span limit **not enforced** up to 145 sent / 150 stored attrs |
| `trunc-128k-ascii` | `131,072 B`, `131,073 B`, `143,360 B` ASCII | `131,072 B` untouched; `131,073 B` & `143,360 B` → `131,072 B` ending `(dash0_truncated)` | ✅ Exact 128 KiB byte cap with marker |
| `trunc-128k-utf8` | `140,012 B` JSON, `144,000 B` Chinese (`中`), `140,001 B` emoji (`a`+`😀`) | JSON → `131,072 B` (`valid_json=False`); Chinese → `131,072 B` (`has_fffd=False`); Emoji → `131,070 B` (`has_fffd=False`) | ✅ UTF-8 boundary-safe truncation (breaks JSON > 128 KiB, never corrupts UTF-8) |
| `grpc-oai` | `ingress.us-east-1.aws.dash0.com:4317` (TLS OTLP/gRPC), `gpt-5` cached | Stored 1/1, `dash0.gen_ai.usage.cost = $0.0033475` | ✅ Full OTLP/gRPC parity with OTLP/HTTP |

---

## 3. Findings

### 1. Dash0 computes server-side LLM costs on every GenAI span that carries usage (`dash0.gen_ai.usage.cost`) with an up-to-date catalog, but does not deduplicate Anthropic SDK + OpenLLMetry duplicate spans (measured)
- At ingestion time, Dash0 enriches GenAI spans with a float64 attribute `dash0.gen_ai.usage.cost` (USD) and exposes on-the-fly PromQL synthetic metrics (`dash0_gen_ai_tokens_input_total`, `dash0_gen_ai_tokens_output_total`, `dash0_gen_ai_cache_tokens_input_total`, `dash0_gen_ai_cache_tokens_output_total`, `dash0_gen_ai_chats_total`, `dash0_gen_ai_usage_cost_total`).
- Its built-in pricing catalog is current as of 2026-12-01, matching official list prices for `claude-sonnet-4-5` ($3/$15, cr $0.30, cw5m $3.75), `claude-opus-4-5` ($5/$25), `claude-haiku-4-5` ($1/$5), `claude-opus-5-5` ($4/$20, cr $0.20), `claude-sonnet-5-5` ($2/$10, cr $0.10), `gpt-5` ($1.25/$10, cr $0.125), and `gemini-2.5-pro` ($1.25/$10, cr $0.125).
- For single-span OTel GenAI calls without cache writes (`oai-ollm-cached`, `oai-ollm-reas`, `gem-ollm-think`, `gem-ollm-cached`), Dash0 computes **1.0000× exact** tokens and cost.
- However, Dash0 does not deduplicate the Anthropic SDK's built-in OTel span (`com.anthropic.sdk.python`) when OpenLLMetry (`opentelemetry.instrumentation.anthropic`) is also active (tracecheck finding #1). Both spans are stored in separate traces and both are summed into PromQL metrics: `create/thinking` bills **2.0000×** (`$0.024174` vs `$0.012087`), `create/cache_read` bills **1.9962×** (`$0.00516375` vs `$0.00258675`), and `create_stream/cumulative` bills **2.0020×** (`$0.00517875`, also carrying OpenLLMetry's +1 streaming output token #2).

### 2. Dash0 lags the OTel semconv rename on Anthropic cache writes — recognizes pre-rename `cache_creation`, ignores post-rename `cache_write`, and no tested attribute triggers a 1-hour cache-write rate (measured; absence of 1h tier inferred)
- Dash0's cost calculator reads **`gen_ai.usage.cache_creation.input_tokens`** — the pre-rename OTel GenAI semantic convention name still emitted by OpenLLMetry (renamed to `gen_ai.usage.cache_write.input_tokens` in `semantic-conventions-genai` v0.1.0, PR #440; tracecheck #3) — and **ignores** the post-rename **`gen_ai.usage.cache_write.input_tokens`** (as well as legacy underscore `gen_ai.usage.cache_creation_input_tokens`). Dash0 thus lags the semconv rename, placing it in the same cache-write attribute group as OpenObserve 1.2 and Opik 2.3 (finding #24):
  - Synthetic 1M-token probes on `claude-sonnet-4-5`: `cache_creation.input_tokens=1M` → **`$3.75`**; `cache_write.input_tokens=1M` → **`$3.00`** (billed at base input price).
  - On real Anthropic SDK 2.16.0 native spans (`com.anthropic.sdk.python`), which emit the post-rename `gen_ai.usage.cache_write.input_tokens`: `create/cache_write` (5m) is underbilled by **−16.01%** (`$0.007476` vs `$0.008901`, `0.8399×`).
- Dash0 also preserves but ignores Anthropic SDK's private TTL breakdown attributes (`anthropic.usage.cache_creation.ephemeral_1h_input_tokens` / `ephemeral_5m_input_tokens`): none of the tested keys change the cache-write price **(measured; confirmed on live spans and on the reviewer's synthetic `p-cw-1h` probe combining `cache_creation.input_tokens=1M` with `ephemeral_1h_input_tokens=1M`, which billed `$3.75` rather than `$6.00`)**. That Dash0 has no 1-hour cache-write price tier is **inferred** (finding #8):
  - `create/cache_write_1h` (truth `$0.013176`): OpenLLMetry alone (`ANTHROPIC_OPEN_TELEMETRY=false`) bills **`$0.008901` (`0.6755×`, −32.45%)**; Anthropic SDK native span bills **`$0.007476` (`0.5674×`, −43.26%)**; OpenLLMetry with default SDK tracing active sums both to **`$0.016377` (`1.2429×`)**, where duplicate spans and missing 1h/spec-key pricing partially mask each other.
  - `create/cache_write_mixed` (truth `$0.012276`): OpenLLMetry span **`$0.008901` (`0.7251×`)**, SDK native span **`$0.007476` (`0.6090×`)**, combined **`$0.016377` (`1.3341×`)**.

### 3. Partial OpenInference-to-OTel translation at ingestion causes up to +197.9% overbilling on cached calls and −16% to −43% underbilling on cache writes (measured)
- Unlike backends that ignore OpenInference completely (finding #29), Dash0 actively translates OpenInference attributes into OTel `gen_ai.*` attributes at ingestion time and stores both sets on the span:
  - `openinference.span.kind="LLM"` → `gen_ai.operation.name="chat"`
  - `llm.model_name` → `gen_ai.request.model`
  - `llm.provider` → `gen_ai.provider.name` (note: `openinference-instrumentation-openai` emits `llm.system="openai"` without `llm.provider`, so Dash0 omits `gen_ai.provider.name` on OpenAI OpenInference spans, yet still prices them from `gen_ai.request.model`)
  - `llm.token_count.prompt` → `gen_ai.usage.input_tokens`
  - `llm.token_count.completion` → `gen_ai.usage.output_tokens`
- **However, Dash0 does NOT translate any `llm.token_count.prompt_details.*` or `llm.token_count.completion_details.*` attributes** (though the original `llm.token_count.*` attributes remain stored intact on the span). Because Dash0's cost calculator and synthetic metrics read only the translated `gen_ai.*` attributes **(inferred from the exact match between missing `gen_ai.usage.cache_*` keys and computed costs)**:
  - **Anthropic `create/cache_read` & `create_stream/cumulative` (`openinference`)**: `dash0_gen_ai_cache_tokens_input_total` = **`0`** (truth `1900`), and all 1,954 input tokens are billed at full uncached `$3/M` → **`$0.007707`** vs truth `$0.00258675` (**`2.9794×`, +197.9% overbilling**).
  - **OpenAI `chat/cached` (`openinference`)**: `dash0_gen_ai_cache_tokens_input_total` = **`0`** (truth `1920`), and all 2,006 input tokens are billed at full `$1.25/M` → **`$0.0055075`** vs truth `$0.0033475` (**`1.6453×`, +64.5% overbilling**).
  - **Anthropic `create/cache_write` & `create/cache_write_1h` (`openinference`)**: `llm.token_count.prompt_details.cache_write = 1900` is untranslated → **`$0.007476`** (**`0.8399×` / −16.01%** on 5m; **`0.5674×` / −43.26%** on 1h).

### 4. Inclusive cache subtraction with zero-clamp prevents negative costs on OpenLIT-style exclusive inputs, while dropping uncached input tokens (measured)
- Dash0 implements the OTel-inclusive formula `non_cached_input = max(0, input_tokens - cache_read - cache_creation)`.
- When probed with OpenLIT's exclusive Anthropic token counts (finding #18, where `gen_ai.usage.input_tokens` excludes cached tokens):
  - `openlit-excl-cr` (`in=41, cr=1900, cache_creation=13, out=123`): Dash0 computes **`$0.00246375`** = `0 + 1900*$0.30/M + 13*$3.75/M + 123*$15/M` (truth `$0.00258675`, `0.9525×`, −4.75%, dropping the 41 fresh input tokens).
  - `openlit-excl-cw` (`in=37, cache_creation=1900, out=111`): Dash0 computes **`$0.00879`** = `0 + 1900*$3.75/M + 111*$15/M` (truth `$0.008901`, `0.9875×`, −1.25%, dropping the 37 fresh input tokens).
- This matches Grafana Agent Observability's clamp behavior (#36) and avoids negative bills, while still under-reporting `dash0_gen_ai_tokens_input_total` by ~98% if fed OpenLIT Anthropic spans.

### 5. Reasoning tokens are never double-billed, and Dash0 exposes no synthetic metrics for reasoning or cache-write tokens (measured)
- Across OpenAI (`gpt-5`), Anthropic (`claude-sonnet-4-5`), and Gemini (`gemini-2.5-pro`), Dash0 prices output strictly from `gen_ai.usage.output_tokens` and does **not** double-bill reasoning tokens on either `gen_ai.usage.reasoning.output_tokens` (OTel spec) or `gen_ai.usage.reasoning_tokens` (OpenLLMetry) — avoiding Langfuse's 1.7× reasoning double-billing bug (#14).
- Conversely, if an instrumentor excludes thinking tokens from `gen_ai.usage.output_tokens` (like OpenLIT on Gemini, finding #25), Dash0 does not add `reasoning.output_tokens` back: `gem-reas-excl` (`out=260, reasoning=640`) bills **`$0.00275`** (`0.3005×`, −69.95% vs `$0.00915`).
- Dash0's synthetic metric catalog (`GET /api/prometheus/api/v1/label/__name__/values`) includes `dash0_gen_ai_cache_tokens_input_total` (measured from `gen_ai.usage.cache_read.input_tokens`) and `dash0_gen_ai_cache_tokens_output_total` (source mapping to `cache_read.output_tokens` is **inferred**, not directly probed), but has **no synthetic metric for cache-write tokens or reasoning tokens** (measured).

### 6. Model precedence favors `gen_ai.request.model`, `generate_content` is excluded from `dash0_gen_ai_chats_total`, and client-set `dash0.gen_ai.usage.cost` is not overwritten (measured)
- **Request vs. response model**: When `gen_ai.request.model="claude-haiku-4-5"` and `gen_ai.response.model="claude-sonnet-4-5"` are both present, Dash0 bills at the `request.model` rate (`$1.00/M`, Haiku). When `gen_ai.request.model` is omitted, Dash0 falls back to `gen_ai.response.model` (`$3.00/M`, Sonnet). Applications using alias or router model names in `request.model` that resolve to a differently priced `response.model` will be mispriced **(inferred)**.
- **Gemini `generate_content` omitted from chat count**: OpenLLMetry's Gemini instrumentor emits `gen_ai.operation.name="generate_content"`. Dash0 computes `dash0_gen_ai_tokens_*` and `dash0_gen_ai_usage_cost_total` accurately for these spans, but **`dash0_gen_ai_chats_total` reports `0`** because Dash0's chat counter filters strictly on `gen_ai.operation.name="chat"` (by contrast, OpenInference Gemini gets `chats=1` because Dash0 translates `openinference.span.kind="LLM"` into `chat`).
- **Missing `gen_ai.operation.name` & legacy `gen_ai.system`**: Dash0 still computes `dash0.gen_ai.usage.cost` (and includes it in `dash0_gen_ai_usage_cost_total`) when `gen_ai.operation.name` is omitted or when `gen_ai.system` is used instead of `gen_ai.provider.name`.
- **Client cost attributes**: Dash0 ignores client-supplied `gen_ai.usage.cost` (e.g., OpenLIT's attribute) and computes its own `dash0.gen_ai.usage.cost` (`$1.25` vs client `99.99`). However, if a span already carries `dash0.gen_ai.usage.cost` (e.g., `88.88`), Dash0 preserves the incoming value without overwriting it **and feeds that preset value directly into `dash0_gen_ai_usage_cost_total` (`88.88` measured in both `raw_probes_followup.json` and the reviewer's `p-preset-cost` probe)**, allowing a client to override cost dashboards to any value.
- **Missing usage (`chat_stream_no_usage/cached`)**: Dash0 stores the span without `dash0.gen_ai.usage.cost` (`$0` in PromQL) and does not fabricate token estimates.

### 7. All GenAI content attributes are preserved; documented 32-attribute span cap is not enforced up to 150 attributes; 128 KiB string truncation is UTF-8 safe but breaks JSON (measured)
- **Full content preservation**: Unlike Grafana Cloud (which silently drops `gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions`, and `gen_ai.tool.definitions`), Dash0 preserved 100% of sent attributes — including all `gen_ai.*.messages` / `system_instructions` (~8.7 KB) and OpenInference `input.value` / `output.value` (~8.9 KB) — across all 21 LLM runs (`27/27` spans matched, `0` missing sent keys, `droppedAttributesCount = 0`). *(Verification note: the initial `test_llm_dash0.py` run compared Dash0's base64-encoded `spanId` directly against sent hex `span_id`, leaving `sent_sp=None` and causing `added_dash0_keys` in `raw_llm_results.json` to record the full set of stored attribute keys. Base64-decoding `spanId` to hex in `analyze.py` re-derives exact 27/27 span matching across all 21 runs with 0 missing sent keys, corroborated by the reviewer's 15 matched spans with 0 missing keys; `test_llm_dash0.py` has been fixed to base64-decode `spanId`.)*
- **Docs vs. reality on attribute count cap**: Dash0's documentation states a limit of **32 attributes per span** (`quotas-and-limits`). In practice, synthetic probes sending 35, 40, 55, 105, and **145** client attributes (with `gen_ai.*` placed last) all stored **40, 45, 60, 110, and 150** attributes intact (after Dash0's 5 enrichment keys) with `droppedAttributesCount = 0` and exact `dash0.gen_ai.usage.cost = $0.00225`. *(OpenInference Anthropic spans reached 34–37 stored attributes, but those carried only 24–27 client-sent attributes plus 10 Dash0-added enrichment keys, so evidence against the 32-attribute cap rests strictly on the synthetic pad probes.)*
- **128 KiB string truncation**: Enforced at exactly **131,072 bytes**:
  - `131,072 B` ASCII: stored untouched (`131,072 B`, no marker).
  - `131,073 B` and `143,360 B` ASCII: truncated to `131,072 B` ending with the 17-byte suffix `(dash0_truncated)`.
  - `140,012 B` JSON: truncated to `131,072 B` ending with `(dash0_truncated)` → **`valid_json = False`** (JSON prompts/completions > 128 KiB become unparseable).
  - Multi-byte UTF-8 safety: `144,000 B` of 3-byte Chinese (`中`, where `131072 % 3 == 2`) truncated cleanly to `131,072 B` (`43,685 × 中` + `(dash0_truncated)`, zero `U+FFFD`); `140,001 B` of `"a"` + 4-byte emoji (`😀`) truncated cleanly to **`131,070 B`** (stopping 2 bytes early rather than slicing a 4-byte code point, zero `U+FFFD`). Unlike Grafana Tempo (`grafana/tempo#8467`), Dash0's truncation is UTF-8 boundary-safe.

### 8. OTLP/HTTP and OTLP/gRPC (`:4317`) have full ingestion and cost-enrichment parity (measured)
- Both `https://ingress.us-east-1.aws.dash0.com/v1/traces` (OTLP/HTTP) and `ingress.us-east-1.aws.dash0.com:4317` (OTLP/gRPC over TLS) accepted spans cleanly with `Authorization: Bearer <token>` and `Dash0-Dataset: default`, producing identical stored attributes and `dash0.gen_ai.usage.cost = $0.0033475` for the `gpt-5` cached probe.

---

## 4. Limits of the Test

1. **API-only readback (no web UI inspection)**: All measurements were read back via Dash0's official REST APIs (`POST /api/spans` and `GET /api/prometheus/api/v1/query`). Dash0's web UI views (*Agents*, *Conversations*, *Span Sidebar → Gen AI tab*, *AI SDLC Insights*) were not opened in a browser; however, Dash0's docs state those views are driven by the same `gen_ai.*` attributes, `dash0.gen_ai.usage.cost`, and `dash0_gen_ai_*` synthetic metrics verified here.
2. **No Section 4 multi-megabyte payload tests**: Per `CLOUD_PROTOCOL.md` quota discipline, we did not send 8 MiB single spans (`payload/text_8m`) or `10 × 250 KiB` batches over HTTP/gRPC. We did test the documented 128 KiB per-attribute string truncation threshold and multi-byte UTF-8 boundary behavior directly with two truncation probe spans (three ~131–144 KB string attributes each; 829,518 B total).
3. **OpenLIT tested via synthetic attribute probes, not a live OpenLIT override venv**: OpenLIT pins `anthropic<1.0` and `openai<3.0`. Rather than maintaining an override venv, we tested Dash0's exact server-side response to OpenLIT's defining attribute shapes (`input_tokens < cache_read + cache_creation`, `output_tokens` excluding Gemini thinking tokens, and client-supplied `gen_ai.usage.cost`) directly via synthetic OTLP probes.
4. **Single-call scope**: Consistent with `PROTOCOL.md` sections 1–3, this sweep did not test LangChain/LangGraph multi-span trees, thread/async context propagation, or mid-stream aborts.
5. **No attribute-cap upper bound beyond 145 sent attributes**: Since Dash0 did not enforce its documented 32-attribute cap up to 145 sent (150 stored) attributes, the true server-side attribute cap (if any) lies above 145 sent attributes and was not probed further to keep trial traffic small.
