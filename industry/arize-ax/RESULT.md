# Arize AX Cloud — tracecheck Evaluation Report

> **Test date:** 2026-12-01  
> **Service:** Arize AX Cloud SaaS (Free plan)  
> **Method:** Local mock LLM providers (`mock_anthropic.py`, `mock_openai.py`, `mock_gemini.py`) on exclusive ports `46311–46313`, exporting real SDK/instrumentor OTLP traces to Arize AX (`openinference.project.name = "tracecheck"`). No real LLM API calls, no Cost Config or account modifications, no credentials written to disk. Every conclusion below is labeled **measured** or **inferred**.

## Free-Tier Limits & Quota Used

- **Free-tier limits** (source: [https://arize.com/pricing](https://arize.com/pricing), fetched 2026-12-01, **measured**):
  - **Plan:** AX Free ($0, no credit card required)
  - **Trace spans:** 25,000 spans / month
  - **Storage / ingestion volume:** 1 GB / month
  - **Retention:** 15 days
  - **Signal:** 10 issues / month
  - **Users / Evaluations / Experiments:** Unlimited
  - **GraphQL `account.tierLimits` check** (**measured**): returns `queryableLimitValue: 25000` for prediction/span gates and `workspaces: 1/1`, `organizations: 1/1`.
- **Quota used by this test** (**measured**):
  - **Spans sent and stored:** **28 spans** across 23 scenarios (0.112% of the 25,000 spans/month free-tier limit).
  - **Approximate ingested volume:** **448.7 KiB** (`459,511` bytes serialized REST `/v2/spans` JSON across all 28 stored spans, ~0.044% of the 1 GB/month storage limit).
  - **Account/billing changes:** None (0 Cost Config mutations, 0 settings changes).

---

## 1. Service, Version, and How It Was Run

### Cloud Endpoints & Auth
- **OTLP ingest (gRPC, primary):** `https://otlp.arize.com/v1` (headers: `space_id`, `api_key`; resource attribute: `openinference.project.name = "tracecheck"`). Matches `arize-otel` default `Endpoint.ARIZE` and `Transport.GRPC`.
- **OTLP ingest (HTTP/protobuf, verified):** `https://otlp.arize.com/v1/traces` (same headers and resource attribute; verified with `oai-oinf-cached-http`).
- **Readback APIs (all three verified on AX Free plan, **measured**):**
  1. **REST API v2:** `GET https://api.arize.com/v2/projects` and `POST https://api.arize.com/v2/spans` (`Authorization: Bearer <ARIZE_API_KEY>`). Returns all 28 spans with computed `llm.cost.*` and `llm.token_count.*` within 5 seconds of ingest.
  2. **GraphQL API:** `POST https://app.arize.com/graphql` (`x-api-key: <ARIZE_API_KEY>`; note `Authorization: Bearer` returns `401 Unauthorized`). Verified `account.costConfigs`, `account.tierLimits`, `Model.costByModel`, and `Model.spanRecordsPublic`.
  3. **Arize Python SDK v8 Arrow Flight:** `ArizeClient(api_key=...).spans.export_to_df(space_id=..., project_name="tracecheck", ...)` via `arize==8.67.0`. Returns all 28 spans across 98 flat columns for this 28-span window (column count depends on the attributes present in the queried window).

### Client Package Versions (`uv` Isolated Venvs)
- **Provider SDKs:** `anthropic==2.16.0`, `openai==3.62.0`, `google-genai==3.6.1`
- **OTel SDK / Exporters:** `opentelemetry-sdk==1.45.3`, `opentelemetry-api==1.45.3`, `opentelemetry-exporter-otlp-proto-grpc==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3`
- **OpenInference stack:** `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7`, `openinference-semantic-conventions==0.1.47`, `arize-otel==0.14.1`
- **OpenLLMetry stack:** `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`, `opentelemetry-instrumentation-google-generativeai==0.63.1`, `opentelemetry-semantic-conventions-ai==0.5.1`
- **Export SDK venv:** `arize==8.67.0`, `pandas==2.3.3`, `pyarrow==26.0.1`

### Built-In Default Cost Configs (Read-Only Snapshot)
Queried directly via GraphQL `account.costConfigs(isDefault: true/false)` without modifying any account settings (**measured**, saved to [`cost_configs_summary.json`](cost_configs_summary.json)):
- **Custom Cost Configs on account:** `0`
- **Default Cost Configs shipped by Arize AX:** **`1,188`** entries across providers (`fireworks`: 320, `vertex_ai`: 132, `openai`: 129, `azure`: 116, `together`: 101, `together_ai`: 95, `xai`: 67, `mistralai`: 49, `bedrock`: 44, `gemini`: 44, `anthropic`: 31, etc.).
- **Supported `tokenName` keys across all 1,188 default Cost Configs:**
  - `prompt_details.input` (1,304 entries, incl. volume tiers)
  - `completion_details.output` (1,310 entries)
  - `prompt_details.cache_read` (708 entries)
  - `prompt_details.cache_write` (150 entries — **no 5m vs 1h TTL distinction anywhere**)
  - `completion_details.reasoning` (43 entries — primarily Gemini Flash variants and Perplexity `sonar-deep-research`)

**Default prices used by Arize AX for our tested models (per 1M tokens, tier starting at 0 tokens, **measured**):**

| Model | Provider in CostConfig | `prompt_details.input` | `prompt_details.cache_read` | `prompt_details.cache_write` | `completion_details.output` | `completion_details.reasoning` | Notes |
|---|---|---:|---:|---:|---:|---:|---|
| `claude-sonnet-4-5` | `anthropic` | $3.00 | $0.30 | $3.75 (5m rate) | $15.00 | *(none; falls back to output)* | Matches official 5m rates; no 1h ($6.00) key |
| `gpt-5` | `openai` | $1.25 | $0.125 | — | $10.00 | *(none; falls back to output)* | Matches PROTOCOL.md list price |
| `gemini-2.5-pro` | `gemini` | $1.25 | $0.125 | — | $10.00 | *(none; falls back to output)* | Tier ≥200k: $2.50 in / $0.25 cr / $15.00 out |
| `gemini-2.5-flash` | `gemini` | $0.30 | $0.03 | — | $2.50 | $2.50 | Explicit `completion_details.reasoning` entry |

*(Reference check in AX default catalog: `claude-opus-5-5` is $4/$20, cache_read $0.20, cache_write $5.00; `claude-sonnet-5-5` is $2/$10, cache_read $0.10, cache_write $2.50; `claude-haiku-4-5` is $1/$5, cache_read $0.10, cache_write $1.25.)*

### Re-Run Scripts (all in `industry/arize-ax/`)
- [`setup_venvs.sh`](setup_venvs.sh): Creates the three isolated `uv` virtual environments under `/tmp/ind-arize-ax-*-venv`.
- [`ax_common.py`](ax_common.py): In-memory credential loader (`~/.tracecheck-secrets/arize-ax.env`), OTLP headers, REST v2 & GraphQL helpers.
- [`run_one.py`](run_one.py): Isolated single-scenario runner (local mock + `InMemorySpanExporter` + OTLP gRPC/HTTP exporter).
- [`test_arize_ax.py`](test_arize_ax.py): Orchestrates all 23 scenarios against local mocks on ports `46311–46313` and reads back spans via REST v2 (`raw_sent.json`, `raw_results.json`).
- [`readback_verify.py`](readback_verify.py): Read-only verification across GraphQL (`costByModel`, `spanRecordsPublic`, `account.tierLimits`) and Arize SDK v8 Arrow Flight (`export_to_df`) (`readback_verify.json`).
- [`dump_cost_configs.py`](dump_cost_configs.py): Read-only default Cost Config dumper (`cost_configs_summary.json`) and programmatic truth-vs-stored verification table.

---

## 2. Scenario × Stack Results

> **Token notation:** `prompt (fresh / cr / cw) | completion (vis / reas) | total`.  
> **Ground truth:** Uses Arize AX's own default list prices above (identical to official provider prices), with Anthropic 1-hour cache writes priced at the official 2.0× input rate ($6.00/1M for `claude-sonnet-4-5`, truth `$0.013176`). Where OpenLLMetry + default Anthropic SDK tracing emits 2 spans, stored tokens and costs are shown **summed across both stored spans** (matching Arize AX's `costByModel` project rollup). All stored figures are **measured** from REST `/v2/spans`, GraphQL, and Arrow Flight.

### 2.1 Anthropic (`claude-sonnet-4-5`)

| Scenario | Stack | Stored / Sent Spans | Stored Tokens (`prompt [fresh/cr/cw] \| comp [vis/reas] \| tot`) | Stored Cost | Truth Cost | Ratio | Verdict |
|---|---|---:|---|---:|---:|---:|---|
| `create/cache_write` | `openinference` | 1 / 1 | `1937 [37 / 0 / 1900] \| 111 [111 / 0] \| 2048` | `$0.0089010` | `$0.0089010` | **1.000×** | ✅ Exact match |
| `create/cache_read` | `openinference` | 1 / 1 | `1954 [41 / 1900 / 13] \| 123 [123 / 0] \| 2077` | `$0.0025868` | `$0.0025868` | **1.000×** | ✅ Exact match |
| `create_stream/cumulative` | `openinference` | 1 / 1 | `1954 [41 / 1900 / 13] \| 123 [123 / 0] \| 2077` | `$0.0025868` | `$0.0025868` | **1.000×** | ✅ Exact match |
| `create/thinking` | `openinference` | 1 / 1 | `29 [29 / 0 / 0] \| 800 [150 / 650] \| 829` | `$0.0120870` | `$0.0120870` | **1.000×** | ✅ Exact match (reasoning split cleanly) |
| `create/cache_write_1h` | `openinference` | 1 / 1 | `1937 [37 / 0 / 1900] \| 111 [111 / 0] \| 2048` | `$0.0089010` | `$0.0131760` | **0.676×** | ❌ Underbilled −32.45% (1h priced at 5m rate) |
| `create/cache_write` | `openllmetry` (default) | **2 / 2** | `3874 [3874 / 0 / 0] \| 222 [222 / 0] \| 4096` | `$0.0149520` | `$0.0089010` | **1.680×** | ❌ 2× duplicate spans (Finding #3) + both drop `cache_write`/`cache_creation` (2 × 0.840×) |
| `create/cache_read` | `openllmetry` (default) | **2 / 2** | `3908 [3908 / 0 / 0] \| 246 [246 / 0] \| 4154` | `$0.0154140` | `$0.0025868` | **5.959×** | ❌ 2× duplicate spans (Finding #3) + both drop `cache_read` (2 × 2.979×) |
| `create_stream/cumulative` | `openllmetry` (default) | **2 / 2** | `3908 [3908 / 0 / 0] \| 247 [247 / 0] \| 4155` | `$0.0154290` | `$0.0025868` | **5.965×** | ❌ 2× duplicate (Finding #3) + dropped `cache_read` + OpenLLMetry stream `output_tokens` 124 vs 123 (+1) |
| `create/thinking` | `openllmetry` (default) | **2 / 2** | `58 [58 / 0 / 0] \| 1600 [1600 / 0] \| 1658` | `$0.0241740` | `$0.0120870` | **2.000×** | ❌ 2× duplicate spans (Finding #3) + SDK `reasoning.output_tokens` unmapped |
| `create/cache_write_1h` | `openllmetry` (default) | **2 / 2** | `3874 [3874 / 0 / 0] \| 222 [222 / 0] \| 4096` | `$0.0149520` | `$0.0131760` | **1.135×** | ❌ 2× duplicate (Finding #3) + dropped `cache_write` & SDK 1h attr (2 × 0.567× masks error) |
| `create/cache_write` *(control)* | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `1937 [1937 / 0 / 0] \| 111 [111 / 0] \| 2048` | `$0.0074760` | `$0.0089010` | **0.840×** | ❌ Single span: `cache_creation` unmapped, billed at base input ($3/M vs $3.75/M) |
| `create/cache_read` *(control)* | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `1954 [1954 / 0 / 0] \| 123 [123 / 0] \| 2077` | `$0.0077070` | `$0.0025868` | **2.979×** | ❌ Single span: `cache_read` unmapped, 1900 cached tokens billed at $3/M vs $0.30/M |

### 2.2 OpenAI (`gpt-5`)

| Scenario | Stack (Transport) | Stored / Sent Spans | Stored Tokens (`prompt [fresh/cr/cw] \| comp [vis/reas] \| tot`) | Stored Cost | Truth Cost | Ratio | Verdict |
|---|---|---:|---|---:|---:|---:|---|
| `chat/cached` | `openinference` (gRPC) | 1 / 1 | `2006 [86 / 1920 / 0] \| 300 [300 / 0] \| 2306` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ Exact match (cache subset subtracted) |
| `chat/cached` *(HTTP ctrl)* | `openinference` (HTTP) | 1 / 1 | `2006 [86 / 1920 / 0] \| 300 [300 / 0] \| 2306` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ Exact match over OTLP/HTTP `/v1/traces` |
| `chat/reasoning` | `openinference` (gRPC) | 1 / 1 | `120 [120 / 0 / 0] \| 900 [260 / 640] \| 1020` | `$0.0091500` | `$0.0091500` | **1.000×** | ✅ Exact match (reasoning subset subtracted) |
| `chat_stream_no_usage/cached` | `openinference` (gRPC) | 1 / 1 | **`2176 [2176 / 0 / 0] \| 2 [2 / 0] \| 2178`** | **`$0.0027400`** | API sent no usage (cached call `$0.0033475`) | **0.819×** vs cached / **∞** vs none | ❌ **Silent server-side token estimation & billing** with no estimation flag |
| `chat/cached` | `openllmetry` (gRPC) | 1 / 1 | `2006 [2006 / 0 / 0] \| 300 [300 / 0] \| 2306` | `$0.0055075` | `$0.0033475` | **1.645×** | ❌ Overbilled +64.5%: `gen_ai.usage.cache_read.input_tokens` (1920) unmapped |
| `chat/reasoning` | `openllmetry` (gRPC) | 1 / 1 | `120 [120 / 0 / 0] \| 900 [900 / 0] \| 1020` | `$0.0091500` | `$0.0091500` | **1.000×** | ⚠️ Total cost matches (same rate), but `gen_ai.usage.reasoning_tokens` (640) unmapped |
| `chat_stream_no_usage/cached` | `openllmetry` (gRPC) | 1 / 1 | **`2176 [2176 / 0 / 0] \| 2 [2 / 0] \| 2178`** | **`$0.0027400`** | API sent no usage (cached call `$0.0033475`) | **0.819×** vs cached / **∞** vs none | ❌ **Silent server-side token estimation & billing** with no estimation flag |

### 2.3 Gemini (`gemini-2.5-pro` & `gemini-2.5-flash`)

| Scenario | Model | Stack | Stored / Sent Spans | Stored Tokens (`prompt [fresh/cr/cw] \| comp [vis/reas] \| tot`) | Stored Cost | Truth Cost | Ratio | Verdict |
|---|---|---|---:|---|---:|---:|---:|---|
| `generate/thinking` | `gemini-2.5-pro` | `openinference` | 1 / 1 | `120 [120 / 0 / 0] \| 900 [260 / 640] \| 1020` | `$0.0091500` | `$0.0091500` | **1.000×** | ✅ Exact match (`llm.provider="google"` matched `gemini` config) |
| `generate/cached` *(extra)* | `gemini-2.5-pro` | `openinference` | 1 / 1 | `2006 [86 / 1920 / 0] \| 300 [300 / 0] \| 2306` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ Exact match |
| `generate/thinking` *(extra)* | `gemini-2.5-flash` | `openinference` | 1 / 1 | `120 [120 / 0 / 0] \| 900 [260 / 640] \| 1020` | `$0.0022860` | `$0.0022860` | **1.000×** | ✅ Exact match with explicit `completion_details.reasoning` rate (no double-billing) |
| `generate/thinking` *(extra)* | `gemini-2.5-pro` | `openllmetry` | 1 / 1 | `120 [120 / 0 / 0] \| 900 [900 / 0] \| 1020` | `$0.0091500` | `$0.0091500` | **1.000×** | ⚠️ Cost matches (same rate), but `gen_ai.usage.reasoning_tokens` (640) unmapped |

### 2.4 Project-Level GraphQL `costByModel` Rollup Verification (**measured**)

GraphQL `Model.costByModel` matches the exact sum of all 28 individual spans returned by REST `/v2/spans` and Arrow Flight `export_to_df()` (confirming duplicate spans, dropped-cache overbills, and silently estimated stream spans all flow directly into Arize AX's cost dashboards):

| `llmModelName` | `llmCallCount` | `promptTokens` | `completionTokens` | `cost` (`llmCost`) | Matches Sum of Individual Spans? |
|---|---:|---:|---:|---:|---|
| `claude-sonnet-4-5` | 17 | 27,324 | 4,039 | `$0.1351665` | ✅ Exact (incl. 5 duplicate SDK-native spans) |
| `gpt-5` | 7 | 10,610 | 2,704 | `$0.0359825` | ✅ Exact (incl. 4,352 fabricated prompt & 4 completion tokens) |
| `gemini-2.5-pro` | 3 | 2,246 | 2,100 | `$0.0216475` | ✅ Exact |
| `gemini-2.5-flash` | 1 | 120 | 900 | `$0.0022860` | ✅ Exact |

---

## 3. Findings

1. **OpenInference cost tracking works out of the box across Anthropic, OpenAI, and Gemini — with exact subset subtraction for cache and reasoning (`measured`).**  
   Without creating any custom Cost Configs, Arize AX matched all tested OpenInference spans against its 1,188 built-in default Cost Configs (including matching `llm.provider="google"` from `openinference-instrumentation-google-genai` to its `gemini` Cost Configs). It correctly subtracted `prompt_details.cache_read` and `prompt_details.cache_write` from `llm.token_count.prompt` to derive `prompt_details.input` (e.g., `2006 - 1920 = 86` on OpenAI/Gemini; `1954 - 1900 - 13 = 41` on Anthropic) and subtracted `completion_details.reasoning` from `llm.token_count.completion` to derive `completion_details.output` (`900 - 640 = 260`, `800 - 650 = 150`). When a model's Cost Config lacks a separate `completion_details.reasoning` price (`claude-sonnet-4-5`, `gpt-5`, `gemini-2.5-pro`), AX automatically prices reasoning tokens at the `completion_details.output` rate; when a model has an explicit `completion_details.reasoning` entry (`gemini-2.5-flash`), AX applies it without double-billing (`$0.00065` output + `$0.0016` reasoning = `$0.00225` completion, `$0.002286` total, **1.000×**). Both OTLP/gRPC (`https://otlp.arize.com/v1`) and OTLP/HTTP (`https://otlp.arize.com/v1/traces`) produced identical stored spans and costs.

2. **Arize AX's `gen_ai.*` → OpenInference mapper drops ALL cache and reasoning token sub-fields (`measured`).**  
   For every OTel GenAI span — both OpenLLMetry (`opentelemetry.instrumentation.{anthropic,openai,google_generativeai}`) and Anthropic SDK's native OTel spans (`com.anthropic.sdk.python`) — Arize AX maps `gen_ai.request.model`/`gen_ai.response.model` → `llm.model_name`, `gen_ai.provider.name` → `llm.provider` (even normalizing `gcp.gen_ai` → `google`), `gen_ai.usage.input_tokens` → `llm.token_count.prompt`, and `gen_ai.usage.output_tokens` → `llm.token_count.completion`. However, **none** of the four OTel/OpenLLMetry sub-count attributes are mapped to OpenInference `prompt_details.*` / `completion_details.*`, even though AX stores the raw `gen_ai.usage.*` attributes verbatim:
   - `gen_ai.usage.cache_read.input_tokens` (standard OTel spec, sent by both Anthropic SDK and OpenLLMetry): **unmapped**. Every cached prompt token is billed at the full uncached input rate, causing **2.979× (+197.9%)** overbilling on a single Anthropic `create/cache_read` span (`$0.007707` vs `$0.00258675`) and **1.645× (+64.5%)** overbilling on OpenAI `chat/cached` (`$0.0055075` vs `$0.0033475`).
   - `gen_ai.usage.cache_write.input_tokens` (standard OTel spec, sent by Anthropic SDK) **and** `gen_ai.usage.cache_creation.input_tokens` (OpenLLMetry): **both unmapped**. Cache-write tokens are billed at the 1.0× base input rate ($3.00/1M) instead of the 1.25× cache-write rate ($3.75/1M), causing **0.840× (−16.0%)** underbilling on a single Anthropic `create/cache_write` span (`$0.007476` vs `$0.008901`).
   - `gen_ai.usage.reasoning.output_tokens` (standard OTel spec, sent by Anthropic SDK) **and** `gen_ai.usage.reasoning_tokens` (OpenLLMetry OpenAI & Gemini): **both unmapped**. All completion tokens are placed in `completion_details.output` with no `completion_details.reasoning` breakdown. While total cost happens to match for models whose reasoning and output rates are equal, any model with distinct reasoning pricing (e.g., `sonar-deep-research` in AX's own default Cost Configs: `$8/1M` output vs `$3/1M` reasoning) would be mispriced (`inferred`).

3. **Duplicate Anthropic SDK-native + OpenLLMetry spans are not deduplicated, compounding up to 5.965× cost inflation (`measured`).**  
   With `anthropic==2.16.0` and `opentelemetry-instrumentation-anthropic==0.63.1` under default settings, each Anthropic call emits two separate root spans (`anthropic.messages.create` from `com.anthropic.sdk.python` and `anthropic.chat` from OpenLLMetry) in two distinct traces. Arize AX stores and bills both independently, and includes both in `costByModel`. Combined with Finding #2 (dropped `gen_ai.usage.cache_*`) and OpenLLMetry's streaming +1 output token bug, stored cost reaches **5.959×** on `create/cache_read` (`$0.015414` vs `$0.00258675`), **5.965×** on `create_stream/cumulative` (`$0.015429` vs `$0.00258675`), **2.000×** on `create/thinking` (`$0.024174` vs `$0.012087`), **1.680×** on `create/cache_write` (`$0.014952` vs `$0.008901`), and a misleadingly close **1.135×** on `create/cache_write_1h` (`$0.014952` vs `$0.013176`, where two 0.567× underbills sum to 1.135×). Setting `ANTHROPIC_OPEN_TELEMETRY=false` removes the duplicate span, leaving the single-span mapping errors from Finding #2 (**0.840×** / **2.979×**).

4. **1-hour Anthropic cache writes are priced at the 5-minute rate (−32.45% on OpenInference) (`measured`).**  
   On `create/cache_write_1h` (1,900 1-hour cache-write tokens, official rate 2.0× = $6.00/1M, truth `$0.013176`), OpenInference records `llm.token_count.prompt_details.cache_write = 1900` (no TTL field, `openinference#4462`), and Arize AX bills it at `$3.75/1M` → **`$0.008901` (0.676×, −32.45%)**. Inspecting all 1,188 default Cost Configs via GraphQL confirms Arize AX's `CostConfig` schema has only a single `prompt_details.cache_write` key and no 5-minute vs 1-hour TTL split. Even on the Anthropic SDK native span (`anth-ollm-cw1h`), where Arize AX stores `attributes.anthropic.usage.cache_creation.ephemeral_1h_input_tokens = 1900` verbatim, the attribute is ignored for cost calculation.

5. **Arize AX silently tokenizes and bills spans missing usage (OpenAI streaming without `include_usage`) with zero estimation flag (`measured`).**  
   On `chat_stream_no_usage/cached`, both OpenInference (`ChatCompletion`) and OpenLLMetry (`openai.chat`) sent **zero** token attributes (verified in `raw_sent.json`). Yet on ingest, Arize AX silently populated identical estimated token counts and costs on both spans: `llm.token_count.prompt = "2176"`, `llm.token_count.completion = "2"`, `llm.token_count.total = "2178"`, and **`llm.cost.total = $0.00274`** (`$0.00272` prompt at uncached `$1.25/1M` + `$0.00002` completion at `$10/1M`), which is included directly in GraphQL `costByModel` totals. Inspecting every attribute key in REST `/v2/spans` and all 98 columns returned by Arrow Flight `export_to_df()` for this 28-span window confirms there is **no attribute, metadata field, or column indicating that these counts and costs are server-estimated rather than provider-reported** (`measured`). An OpenAI BPE tokenizer (`tiktoken` `o200k_base`/`cl100k_base`) yields `1,801` tokens for the prompt rather than `2,176`, ruling out OpenAI BPE tokenization; instead, comparing the mock text lengths (`LONG_SYSTEM` 8,700 chars + `"hi"` 2 chars = 8,702 chars, `8702 / 4 = 2175.5 → 2176`; `"mock reply"` = 10 chars, `10 / 4 = 2.5 → 2`), a `chars / 4` heuristic fits both numbers only under round-half-to-even (`ceil` would give `3` completion tokens and `floor` would give `2,175` prompt tokens), with no cache awareness (`inferred`). Because streaming calls often hit prompt caches, billing fabricated uncached prompt tokens silently mixes inaccurate estimates into real provider billing dashboards.

6. **All three readback APIs work on the AX Free plan, with two operational quirks (`measured`).**  
   - **REST API v2 (`POST https://api.arize.com/v2/spans`):** Works cleanly with `Authorization: Bearer <ARIZE_API_KEY>`, returns full attributes including computed `llm.cost.*` within ~5 seconds of ingest.
   - **GraphQL API (`https://app.arize.com/graphql`):** Requires `x-api-key` header (`Authorization: Bearer` fails with `401 Unauthorized`). Enforces a strict query complexity ceiling of `1000` — querying `costByModel` + `spanRecordsPublic(first: 100)` together failed with exact error: `Query is too complex: 1709. Maximum allowed complexity: 1000` (`BAD_REQUEST`). Splitting the queries and lowering `first: 30` returned HTTP 200 with all 28 spans (`traceTokenCounts`, `totalCost`) and `costByModel`.
   - **Arize Python SDK v8 Arrow Flight (`ArizeClient.spans.export_to_df`):** Works on the free plan for our own `tracecheck` project (28 rows × 98 columns returned for this 28-span window—column count depends on the attributes present in the window—with full `attributes.llm.cost.*` and `attributes.llm.token_count.*`). Note that calling `export_to_df` on Arize's pre-populated demo project `arize-demo-llm-travel-agent` failed with `FlightUnauthorizedError: Flight returned unauthorized error, with message: model does not exist or denied access to the model. gRPC client debug context: PERMISSION_DENIED:model does not exist or denied access to the model.` (while REST `/v2/spans` succeeded on that demo project).

7. **Content preservation on standard prompts (`measured`).**  
   Unlike backends with small default attribute truncation limits, Arize AX stored the full OpenInference `input.value` JSON intact (valid JSON, all 300 system-prompt repeats preserved, no truncation) across all tested OpenInference spans, with per-provider serialized lengths of **8,849** chars (Gemini), **8,818** chars (OpenAI), and **8,955** chars (Anthropic).

---

## 4. Limits of the Test

- **No large-payload tests (`PROTOCOL.md` section 4 skipped):** Per `CLOUD_PROTOCOL.md`, payload/batch-drop stress tests (`payload/text_8m`, `10 × 250 KiB`) were omitted to keep free-tier storage consumption minimal (448.7 KiB used vs 1 GB limit). Server-side OTLP gRPC/HTTP payload size limits and truncation ceilings were therefore not measured.
- **OpenLIT, LangChain/LangGraph, and early stream termination not tested:** Focused on OpenInference (primary Arize AX stack) and OpenLLMetry (`gen_ai.*` mapping) per prompt scope.
- **Default Cost Configs only:** Account settings and Cost Configs were left untouched per protocol; custom Cost Config overrides, regex precedence, and the documented 10-minute Cost Config cache TTL were not exercised.
- **Monthly UI usage meter:** GraphQL `account.usage(startDate, endDate)` returned `[]` immediately after ingest; Arize AX's billing/usage aggregation likely rolls up asynchronously/daily (`inferred`), and the web UI's `Usage This Month: Spans / Storage` widget was not inspected via browser.
