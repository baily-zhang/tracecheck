# W&B Weave (CoreWeave Forge) — tracecheck cloud evaluation

> **Test date:** 2026-12-01  
> **Method:** Local mock provider APIs (`mock_anthropic.py`, `mock_openai.py`, `mock_gemini.py`) on exclusive ports `46351–46353`; telemetry exported to W&B Weave cloud (`https://trace.wandb.ai`) via both (a) native `weave` Python SDK auto-patching and (b) Weave's OTLP/HTTP trace endpoint. No real LLM API calls were made.

## Plan limits & quota used

- **Pricing source:** `https://www.coreweave.com/forge-pricing` (canonical target of `https://wandb.ai/site/pricing/`, fetched 2026-12-01; W&B Weave is now part of CoreWeave Forge).
- **Free plan (`$0/mo`, personal development / small projects):**
  - **Weave data ingestion:** `1 GB/mo` (includes trace metadata, prompts, outputs, spans, and evaluation fields).
  - **General storage:** `5 GB/mo`.
  - **Model seats:** up to `5`.
- **Pro plan (account currently on 30-day free trial — 29 days remaining — then Free plan):**
  - Starts at `$60/mo` (teams with `< 50` employees; up to `10` model seats).
  - **Weave data ingestion:** `1.5 GB/mo`; overage billed at `$0.10/MB`.
  - **General storage:** `100 GB/mo`; overage billed at `$0.03/GB`.
- **Quota used by this test (measured via Weave `storage_size_bytes` on stored calls):**
  - **Weave Trace Server (`/calls/stream_query`):** **42 stored calls** totaling **739,056 bytes (0.739 MB)** (~0.074% of the 1 GB/mo Free tier ingestion limit):
    - Path (a) native `weave` SDK main run: 13 stored calls (3 Gemini calls silently unpatched), 142,458 bytes.
    - Path (a) native `weave` SDK Gemini pre-import follow-up: 3 stored calls, 64,954 bytes.
    - Path (b) OTLP/HTTP (`/otel/v1/traces`): 26 stored calls across 21 scenario runs, 531,644 bytes.
  - **Additional `/agents/otel/v1/traces` probe:** 3 OTLP spans sent (returned HTTP 200; 0 stored in `/calls/stream_query`, estimated ~85 KB ingested by the separate Agent Lens endpoint).

---

## 1. Service, versions, and configuration

- **Cloud service:** Weights & Biases Weave (CoreWeave Forge), multi-tenant SaaS at `https://trace.wandb.ai`.
- **Target project:** `<ENTITY>/tracecheck` (credentials loaded in memory from `~/.tracecheck-secrets/wandb-weave.env`).
- **Exact Python package versions (installed via `uv 0.12.18` on Python 3.13.2):**
  - **Path (a) native SDK venv:** `weave==0.54.1`, `anthropic==2.16.0`, `openai==3.62.0`, `google-genai==3.6.1`, `opentelemetry-sdk==1.45.3`. (Installing `weave==0.54.1` did **not** downgrade any provider SDK.)
  - **Path (b) OpenLLMetry venv:** `anthropic==2.16.0`, `openai==3.62.0`, `google-genai==3.6.1`, `opentelemetry-sdk==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3`, `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`, `opentelemetry-instrumentation-google-generativeai==0.63.1`.
  - **Path (b) OpenInference venv:** `anthropic==2.16.0`, `openai==3.62.0`, `google-genai==3.6.1`, `opentelemetry-sdk==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3`, `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7`.
- **Ingestion paths tested:**
  - **Path (a) Native SDK:** `weave.init("<ENTITY>/tracecheck")` with default implicit auto-patching, calls tagged via `weave.attributes(...)`. Tested both with provider SDKs imported after `weave.init()` (`test_native_weave.py`) and with `from google import genai` imported before `weave.init()` (`test_native_gemini.py`).
  - **Path (b) OTLP/HTTP:** `OTLPSpanExporter` (`SimpleSpanProcessor`) to `https://trace.wandb.ai/otel/v1/traces` with `Authorization: Basic base64("api:<WANDB_API_KEY>")` and `project_id: <ENTITY>/tracecheck` header (plus a control using `wandb-api-key: <WANDB_API_KEY>` + `wandb.entity`/`wandb.project` resource attributes as shown in current CoreWeave docs, and a 3-span probe to `https://trace.wandb.ai/agents/otel/v1/traces`).
- **Readback API:** Both Weave Trace Server `POST https://trace.wandb.ai/calls/stream_query` (`include_costs=True`, `include_storage_size=True`) and `WeaveClient.get_calls(include_costs=True, include_storage_size=True)`. Both returned identical `summary.usage` and `summary.weave.costs` records.

### Weave server-side built-in price table (measured from `summary.weave.costs`)

`POST /cost/query` returned `{"results": []}` because it queries project-level custom prices only; active system prices are returned inline on each call under `summary.weave.costs.<model>`:

| Model | `provider_id` | `effective_date` | Input ($/1M) | Cache read ($/1M) | Cache write ($/1M) | Output ($/1M) | vs official list price |
|---|---|---|---:|---:|---:|---:|---|
| `claude-sonnet-4-5` | `anthropic` | `2026-04-01` | $3.00 | $0.30 | $3.75 (5m only; no 1h rate) | $15.00 | Matches official Sonnet 4.5 list prices except 1h cache writes ($6.00/M missing) |
| `gpt-5` | `openai` | `2026-11-02` | $1.25 | $0.125 | $1.25 | $10.00 | Matches official list prices |
| `gemini-2.5-pro` | `vertex_ai-language-models` | `2026-11-02` | $1.25 | $0.125 | $1.25 | $10.00 | Matches official list prices |

*(Note: Ground-truth `claude-sonnet-4-5` rates use `strict_cost.py` for base and 5-minute cache rates ($3/M input, $3.75/M 5m cache write, $0.30/M cache read, $15/M output) and `industry/PROTOCOL.md` ("1-hour cache writes cost 2x input") for the $6/M 1h cache write rate.)*

---

## 2. Scenario × stack results

Total cost per scenario is the sum across all stored calls for that scenario of `prompt_tokens_total_cost + completion_tokens_total_cost + cache_read_input_tokens_total_cost + cache_creation_input_tokens_total_cost`.

### Path (a): Native `weave==0.54.1` SDK auto-patching

| Provider | Scenario | Stored / Sent | Stored tokens (`summary.usage` / `costs`) | Truth tokens | Weave cost | Truth cost | Ratio | Verdict |
|---|---|---:|---|---|---:|---:|---:|---|
| Anthropic | `create/cache_write` | 1 / 1 | in=1937, cw=1900, cr=0, out=111, `costs.total_tokens=0` | in=1937 (37+1900 cw), out=111, tot=2048 | $0.008901 | $0.008901 | 1.0000× | ✅ cost exact (⚠️ `costs.total_tokens=0`) |
| Anthropic | `create/cache_read` | 1 / 1 | in=1954, cw=13, cr=1900, out=123, `costs.total_tokens=0` | in=1954 (41+13 cw+1900 cr), out=123, tot=2077 | $0.002587 | $0.002587 | 1.0000× | ✅ cost exact (⚠️ `costs.total_tokens=0`) |
| Anthropic | `create_stream/cumulative` | 1 / 1 | in=1954, cw=13, cr=1900, out=123, `costs.total_tokens=0` | in=1954, cw=13, cr=1900, out=123 | $0.002587 | $0.002587 | 1.0000× | ✅ cost exact (no +1 stream bug) |
| Anthropic | `stream_helper/cumulative` (`messages.stream`) | 1 / 1 | `usage=null`, `costs=null` | in=1954, cw=13, cr=1900, out=123 | $0.000000 | $0.002587 | 0.0000× | ❌ **all usage, cost & output dropped** (#3) |
| Anthropic | `create/thinking` | 1 / 1 | in=29, out=800, `thinking_tokens=650`, `costs.total_tokens=0` | in=29, out=800 (650 thinking) | $0.012087 | $0.012087 | 1.0000× | ✅ cost & thinking tokens exact |
| Anthropic | `create/cache_write_1h` | 1 / 1 | in=1937, cw=1900 (`ephemeral_1h=1900`), out=111 | in=1937, cw_1h=1900, out=111 | $0.008901 | $0.013176 | **0.6755×** | ❌ **1h cache billed at 5m rate** (−32.45%) (#4) |
| Anthropic | `create/cache_write_mixed` | 1 / 1 | in=1937, cw=1900 (`5m=400, 1h=1500`), out=111 | in=1937, cw_5m=400, cw_1h=1500, out=111 | $0.008901 | $0.012276 | **0.7251×** | ❌ **1h portion billed at 5m rate** (−27.49%) (#4) |
| OpenAI | `chat/cached` | 1 / 1 | prompt=2006, cr=1920, comp=300, tot=2306 | in=2006 (1920 cached), out=300, tot=2306 | $0.003347 | $0.003348 | 1.0000× | ✅ exact |
| OpenAI | `chat/reasoning` | 1 / 1 | prompt=120, comp=900, `reasoning_tokens=640`, tot=1020 | in=120, out=900 (640 reasoning), tot=1020 | $0.009150 | $0.009150 | 1.0000× | ✅ exact |
| OpenAI | `chat_stream_no_usage/cached` | 1 / 1 | `usage=null`, `costs=null` | API sent no usage | $0.000000 | $0.000000 | n/a | ✅ honest empty usage (no hallucination) |
| OpenAI | `chat_stream_usage/cached` | 1 / 1 | prompt=2006, cr=1920, comp=300, tot=2306 | in=2006 (1920 cached), out=300, tot=2306 | $0.003347 | $0.003348 | 1.0000× | ✅ exact |
| OpenAI | `responses/cached` | 1 / 1 | in=2006, cr=1920, out=300, tot=2306 | in=2006 (1920 cached), out=300, tot=2306 | $0.003347 | $0.003348 | 1.0000× | ✅ exact |
| OpenAI | `responses/reasoning` | 1 / 1 | in=120, out=900, `reasoning_tokens=640`, tot=1020 | in=120, out=900 (640 reasoning), tot=1020 | $0.009150 | $0.009150 | 1.0000× | ✅ exact |
| Gemini | `generate/thinking` (imported *after* `weave.init`) | **0 / 1** | *(no call recorded)* | in=120, out=900 (260+640 thoughts) | $0.000000 | $0.009150 | **0.0000×** | ❌ **silently unpatched** (#2) |
| Gemini | `generate/cached` (imported *after* `weave.init`) | **0 / 1** | *(no call recorded)* | in=2006 (1920 cached), out=300 | $0.000000 | $0.003348 | **0.0000×** | ❌ **silently unpatched** (#2) |
| Gemini | `stream/thinking` (imported *after* `weave.init`) | **0 / 1** | *(no call recorded)* | in=120, out=900 (260+640 thoughts) | $0.000000 | $0.009150 | **0.0000×** | ❌ **silently unpatched** (#2) |
| Gemini | `generate/thinking` (imported *before* `weave.init`) | 1 / 1 | prompt=120, comp=260, `thoughts_tokens=640`, tot=1020 | in=120, out=900 (260+640 thoughts) | $0.002750 | $0.009150 | **0.3005×** | ❌ **`thoughts_tokens` unbilled** (−69.95%) (#1) |
| Gemini | `generate/cached` (imported *before* `weave.init`) | 1 / 1 | prompt=2006, cr=1920, comp=300, tot=2306 | in=2006 (1920 cached), out=300 | $0.003347 | $0.003348 | 1.0000× | ✅ exact |
| Gemini | `stream/thinking` (imported *before* `weave.init`) | 1 / 1 | prompt=120, comp=260, `thoughts_tokens=640`, tot=1020 | in=120, out=900 (260+640 thoughts) | $0.002750 | $0.009150 | **0.3005×** | ❌ **`thoughts_tokens` unbilled** (−69.95%) (#1) |

### Path (b): Weave OTLP/HTTP (`https://trace.wandb.ai/otel/v1/traces`)

All rows use Basic auth (`api:<key>`) + `project_id` header except the last row (control using `wandb-api-key` header + `wandb.entity`/`wandb.project` resource attrs).

| Provider | Stack | Scenario | Stored / Sent | Stored tokens per call (`summary.usage`) | Weave cost (sum) | Truth cost | Ratio | Verdict |
|---|---|---|---:|---|---:|---:|---:|---|
| Anthropic | `openllmetry` | `create/cache_write` | **2 / 2** | 2× (in=1937, cw=1900, cr=0, out=111, tot=2048) | $0.017802 | $0.008901 | **2.0000×** | ❌ **duplicate SDK + OpenLLMetry spans** (#6) |
| Anthropic | `openllmetry` | `create/cache_read` | **2 / 2** | 2× (in=1954, cw=13, cr=1900, out=123, tot=2077) | $0.005173 | $0.002587 | **2.0000×** | ❌ **duplicate spans** (#6) |
| Anthropic | `openllmetry` | `create_stream/cumulative` | **2 / 2** | SDK out=123 + OpenLLMetry out=124 (in=1954, cr=1900, cw=13) | $0.005188 | $0.002587 | **2.0058×** | ❌ **duplicate spans + OpenLLMetry +1 stream token** (#6) |
| Anthropic | `openllmetry` | `create/thinking` | **2 / 2** | 2× (in=29, out=800, tot=829; reasoning omitted from `usage`) | $0.024174 | $0.012087 | **2.0000×** | ❌ **duplicate spans**; reasoning not in `usage` (#6, #7) |
| Anthropic | `openllmetry` | `create/cache_write_1h` | **2 / 2** | 2× (in=1937, cw=1900, out=111; 1h TTL ignored) | $0.017802 | $0.013176 | **1.3511×** | ❌ **2× dup minus 32.45% 1h underbill** (#4, #6) |
| Anthropic | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | `create/cache_read` | 1 / 1 | in=1954, cw=13, cr=1900, out=123, tot=2077 | $0.002587 | $0.002587 | 1.0000× | ✅ exact once SDK span disabled |
| Anthropic | `openinference` | `create/cache_write` | 1 / 1 | prompt=1937, comp=111, tot=2048, **`cw=null, cr=null`** | $0.007476 | $0.008901 | **0.8399×** | ❌ **OpenInference cache attrs ignored** (−16.0%) (#5) |
| Anthropic | `openinference` | `create/cache_read` | 1 / 1 | prompt=1954, comp=123, tot=2077, **`cw=null, cr=null`** | $0.007707 | $0.002587 | **2.9794×** | ❌ **OpenInference cache attrs ignored** (+197.9%) (#5) |
| Anthropic | `openinference` | `create_stream/cumulative` | 1 / 1 | prompt=1954, comp=123, tot=2077, **`cw=null, cr=null`** | $0.007707 | $0.002587 | **2.9794×** | ❌ **OpenInference cache attrs ignored** (+197.9%) (#5) |
| Anthropic | `openinference` | `create/thinking` | 1 / 1 | prompt=29, comp=800, tot=829 (reasoning omitted from `usage`) | $0.012087 | $0.012087 | 1.0000× | ✅ cost exact (⚠️ reasoning omitted from `usage`) (#7) |
| Anthropic | `openinference` | `create/cache_write_1h` | 1 / 1 | prompt=1937, comp=111, tot=2048, **`cw=null, cr=null`** | $0.007476 | $0.013176 | **0.5674×** | ❌ **cache_write & 1h ignored** (−43.3%) (#4, #5) |
| OpenAI | `openllmetry` | `chat/cached` | 1 / 1 | in=2006, cr=1920, out=300, tot=2306 | $0.003347 | $0.003348 | 1.0000× | ✅ exact |
| OpenAI | `openllmetry` | `chat/reasoning` | 1 / 1 | in=120, out=900, tot=1020 (reasoning omitted from `usage`) | $0.009150 | $0.009150 | 1.0000× | ✅ cost exact (no double-bill; ⚠️ reasoning not in `usage`) (#7) |
| OpenAI | `openllmetry` | `chat_stream_no_usage/cached` | 1 / 1 | all token fields `null` | $0.000000 | $0.000000 | n/a | ✅ honest empty usage |
| OpenAI | `openinference` | `chat/cached` | 1 / 1 | prompt=2006, comp=300, tot=2306, **`cr=null`** | $0.005507 | $0.003348 | **1.6453×** | ❌ **OpenInference cache_read ignored** (+64.5%) (#5) |
| OpenAI | `openinference` | `chat/reasoning` | 1 / 1 | prompt=120, comp=900, tot=1020 (reasoning omitted from `usage`) | $0.009150 | $0.009150 | 1.0000× | ✅ cost exact (⚠️ reasoning omitted from `usage`) (#7) |
| OpenAI | `openinference` | `chat_stream_no_usage/cached` | 1 / 1 | all token fields `null` | $0.000000 | $0.000000 | n/a | ✅ honest empty usage |
| Gemini | `openinference` | `generate/thinking` | 1 / 1 | prompt=120, comp=900, tot=1020 (reasoning omitted from `usage`) | $0.009150 | $0.009150 | 1.0000× | ✅ cost exact (instrumentor folded thoughts into completion) |
| Gemini | `openinference` | `generate/cached` | 1 / 1 | prompt=2006, comp=300, tot=2306, **`cr=null`** | $0.005507 | $0.003348 | **1.6453×** | ❌ **OpenInference cache_read ignored** (+64.5%) (#5) |
| Gemini | `openllmetry` | `generate/thinking` | 1 / 1 | in=120, out=900, tot=1020 (reasoning omitted from `usage`) | $0.009150 | $0.009150 | 1.0000× | ✅ cost exact |
| OpenAI | `openinference` (`wandb-api-key` + resource attrs) | `chat/cached` | 1 / 1 | prompt=2006, comp=300, tot=2306, **`cr=null`** | $0.005507 | $0.003348 | **1.6453×** | ❌ identical to Basic auth (#5, #8) |

---

## 3. Findings

### 1. Native `weave==0.54.1` drops Gemini `thoughts_tokens` from billing (−69.95%, 0.3005×) — **measured**
- On `gemini-2.5-pro` (`generate/thinking` and `stream/thinking`), Weave's native `google_genai` integration records `summary.usage["gemini-2.5-pro"] = {"prompt_tokens": 120, "completion_tokens": 260, "requests": 1, "total_tokens": 1020, "thoughts_tokens": 640}`.
- However, `summary.weave.costs["gemini-2.5-pro"]` bills only `completion_tokens` (`260 × $10/M = $0.002600`) plus `prompt_tokens` (`120 × $1.25/M = $0.000150`) = **`$0.002750`**, ignoring the 640 `thoughts_tokens` (`$0.006400` missing) vs truth `$0.009150` (**0.3005×**).
- By contrast, on OTLP (`openinference` and `openllmetry`), Gemini thinking bills at **$0.009150 (1.0000×)** because both OTel instrumentors fold `thoughtsTokenCount` into `completion`/`output_tokens` (`900`) prior to export.
- Streaming Gemini (`stream/thinking`) does not overcount cumulative chunks (`prompt=120, completion=260, thoughts=640, total=1020`), and `generate/cached` bills accurately (`$0.003347`, 1.0000×).

### 2. Native `weave==0.54.1` silently drops all `google-genai` calls if `google.genai` is imported after `weave.init()` — **measured**
- In `test_native_weave.py`, importing `from google import genai` inside the call helper after `weave.init()` resulted in **0 / 3** Gemini calls stored in Weave (`generate/thinking`, `generate/cached`, `stream/thinking`), with no exception or warning.
- Root cause (**measured** in `weave/integrations/patch.py` lines 511, 539, 549–556): `WeaveImportHook.find_spec()` checks `root_module = fullname.split(".")[0]` (`"google"`) against `INTEGRATION_MODULE_MAPPING`, which keys the patcher under `"google.genai"` (dotted), never `"google"`.
- Importing `from google import genai` **before** `weave.init()` (`test_native_gemini.py`) triggers `implicit_patch()` via `sys.modules` and captures all 3 calls. (Explicit `weave.integrations.patch_google_genai()` is the alternative workaround; **inferred** from `patch.py`.)

### 3. Native `weave==0.54.1` `anthropic.Messages.stream()` drops all usage, cost, and output on `anthropic==2.16.0` — **measured**
- Low-level streaming (`client.messages.create(stream=True)`) works accurately (`input_tokens: 1954, output_tokens: 123, cache_read_input_tokens: 1900, cache_creation_input_tokens: 13`, cost `$0.002587`, 1.0000×).
- High-level streaming (`with client.messages.stream(...) as stream: for _ in stream.text_stream: pass; stream.get_final_message()`) stores a call (`anthropic.Messages.stream`) with `summary.usage = None`, `summary.weave.costs = None` (`$0.000000`, **0.0000×**), and `output` stored as an empty string (`str`).
- Root cause (**measured** locally against `anthropic==2.16.0` + `weave/integrations/anthropic/anthropic_sdk.py`): `MessageStream.__iter__()` yields `anthropic.lib.streaming._types.ParsedMessageStopEvent`, for which `isinstance(ev, MessageStopEvent)` is **`False`**. `anthropic_stream_accumulator` checks `isinstance(value, (MessageStopEvent, BetaRawMessageStopEvent))`, leaving `acc = ""` when `text_stream` hits `StopIteration` and calls `_call_on_close_once()`, finalizing the call before `get_final_message()` runs.

### 4. Anthropic 1-hour cache writes are priced at the 5-minute rate on every path — **measured**
- Native `weave` SDK captures the full TTL breakdown in `summary.usage["claude-sonnet-4-5"]["cache_creation"]` (`{"ephemeral_1h_input_tokens": 1900, "ephemeral_5m_input_tokens": 0}` and `{"ephemeral_1h_input_tokens": 1500, "ephemeral_5m_input_tokens": 400}`), and Anthropic SDK's native OTel span preserves `anthropic.usage.cache_creation.ephemeral_1h_input_tokens: 1900` inside `attributes.otel_span.attributes.anthropic`.
- Nevertheless, Weave's server-side price table has only a single `cache_creation_input_token_cost` (`3.75e-06`, the 5-minute rate) and ignores the TTL split:
  - Native `create/cache_write_1h`: `$0.008901` vs `$0.013176` (**0.6755×**, −32.45%; −37.5% on cache writes).
  - Native `create/cache_write_mixed`: `$0.008901` vs `$0.012276` (**0.7251×**, −27.49%).
  - OTLP `openllmetry` `create/cache_write_1h`: 2 spans × `$0.008901` = `$0.017802` vs `$0.013176` (**1.3511×**, masking the 1h underbill behind 2× span duplication).
  - OTLP `openinference` `create/cache_write_1h`: `$0.007476` vs `$0.013176` (**0.5674×**, −43.26%, because OpenInference cache writes are also ignored — Finding #5).

### 5. Weave OTLP (`/otel/v1/traces`) ignores all OpenInference cache attributes, overbilling cache reads up to 2.98× — **measured**
- Weave preserves OpenInference raw attributes under `attributes.otel_span.attributes.llm`, and correctly maps `llm.token_count.prompt`, `llm.token_count.completion`, and `llm.token_count.total` into `summary.usage`.
- However, Weave's OTLP mapper **never extracts** `llm.token_count.prompt_details.cache_read` or `llm.token_count.prompt_details.cache_write`: both `cache_read_input_tokens` and `cache_creation_input_tokens` remain `null` in `summary.usage` and `0` in `summary.weave.costs` across Anthropic, OpenAI, and Gemini (verified under both Basic auth and `wandb-api-key` auth).
- As a result, all cached tokens are billed at full uncached input rates:
  - Anthropic `create/cache_read` & `create_stream/cumulative`: `$0.007707` vs `$0.002587` (**2.9794×**, +197.9%).
  - OpenAI `chat/cached` & Gemini `generate/cached`: `$0.005507` vs `$0.003348` (**1.6453×**, +64.5%).
  - Anthropic `create/cache_write`: `$0.007476` vs `$0.008901` (**0.8399×**, −16.0%, since 5m cache writes cost 1.25× base input).
- By contrast, on OTel GenAI (`gen_ai.usage.*`) spans (Anthropic SDK native spans and OpenLLMetry), Weave maps **all three** standard/non-standard cache keys (`gen_ai.usage.cache_read.input_tokens`, `gen_ai.usage.cache_write.input_tokens`, and OpenLLMetry's `gen_ai.usage.cache_creation.input_tokens`) accurately and subtracts them from inclusive `input_tokens` (`1.0000×` per single span on Anthropic 5m cache and OpenAI cache).

### 6. Weave OTLP does not deduplicate Anthropic SDK + OpenLLMetry dual spans (2.00× cost) — **measured**
- On `anthropic==2.16.0` + `opentelemetry-instrumentation-anthropic==0.63.1`, every Anthropic call produces two separate root spans (`com.anthropic.sdk.python` `anthropic.messages.create` and `opentelemetry.instrumentation.anthropic` `anthropic.chat`). Weave stores both as independent calls and bills both: **2.0000×** on `cache_write`, `cache_read`, and `thinking`, and **2.0058×** on `create_stream/cumulative` (where OpenLLMetry also adds its +1 streaming placeholder output token, 124 vs 123).
- Setting `ANTHROPIC_OPEN_TELEMETRY=false` (`create/cache_read` control) drops the duplicate span and yields 1 stored call with exact cost `$0.002587` (**1.0000×**).
- Native `weave` SDK is **not** affected by this duplication (1 call per Anthropic invocation) because `weave.init()` does not install an OTel exporter on the global `TracerProvider`.

### 7. OTLP reasoning tokens are omitted from `summary.usage`, but billing is accurate (no double-billing) — **measured**
- On OTLP (`/otel/v1/traces`), Weave does not extract `gen_ai.usage.reasoning.output_tokens`, `gen_ai.usage.reasoning_tokens`, or `llm.token_count.completion_details.reasoning` into `summary.usage` (the values survive only inside raw `attributes.otel_span.attributes`).
- Because Weave computes output cost solely from `completion_tokens`/`output_tokens` (which already include reasoning/thinking tokens on Anthropic, OpenAI, and OTel-instrumented Gemini), all OTLP reasoning/thinking scenarios bill at **1.0000×** — Weave avoids Langfuse's 1.7× double-billing of OpenLLMetry's `gen_ai.usage.reasoning_tokens` (#14).
- On native `weave` SDK, `thinking_tokens` (Anthropic) and `reasoning_tokens` (OpenAI Chat + Responses) are preserved in `summary.usage` (`output_tokens_details` / `completion_tokens_details`) and billed at **1.0000×** (only Gemini `thoughts_tokens` is dropped from billing — Finding #1).

### 8. Schema quirks, Float32 rate precision, and `/agents/otel/v1/traces` routing split — **measured** (cause of Float32 drift **inferred**)
- **Native Anthropic `costs.total_tokens = 0` (measured):** Every native Anthropic call omits `total_tokens` from `summary.usage` and reports `"total_tokens": 0` in `summary.weave.costs`, whereas OTLP Anthropic calls report accurate `total_tokens` (`2048`, `2077`, `829`). Conversely, OTLP calls report `"requests": null` in `summary.usage` and `"requests": 0` in `summary.weave.costs` (vs `1` on native calls).
- **Float32 cost precision (measured values, inferred storage type):** Every server-computed `*_total_cost` shows ~2.5×10⁻⁸ relative drift (e.g., `0.00014999999621068127` for `120 × 1.25e-6 = 0.000150`, and `0.0033474999...` rounding to `$0.003347` instead of `$0.003348`), consistent with 32-bit float storage of unit rates in the backend cost table (**inferred**).
- **OTLP auth equivalence & `/agents/otel/v1/traces` split (measured):** On `https://trace.wandb.ai/otel/v1/traces`, `Authorization: Basic base64("api:<key>")` + `project_id: <ENTITY>/tracecheck` header behaves identically to CoreWeave's newly documented `wandb-api-key: <key>` + `wandb.entity`/`wandb.project` resource attributes (both HTTP 200, identical stored `summary.usage` and `costs`). Sending the same OpenInference spans to `https://trace.wandb.ai/agents/otel/v1/traces` (promoted as the new recommended OTel endpoint in CoreWeave docs) returns HTTP 200 with no error, **but 0 calls appear in Weave's `/calls/stream_query`** (that endpoint routes to the separate Agent Lens / Agents backend rather than Weave Ops/Calls).

---

## 4. Limits of the test

- **Scope:** Followed `CLOUD_PROTOCOL.md` quota rules — ran `PROTOCOL.md` sections 1–3 (plus targeted native SDK controls for `messages.stream`, `cache_write_mixed`, OpenAI Responses/streaming, and Gemini pre-import/streaming). Did **not** run large-payload / batch-drop tests (section 4) or LangChain/LangGraph/concurrency/early-stream-exit tests.
- **OpenLIT:** Not tested against Weave OTLP (would require an override venv per `PROTOCOL.md`, and native SDK + OpenLLMetry + OpenInference already cover Weave's native and OTel/OpenInference ingestion paths).
- **Agent Lens UI / API:** The 3 spans sent to `/agents/otel/v1/traces` returned HTTP 200, but were not read back from the separate Agent Lens API/UI; only their absence from Weave's `/calls/stream_query` was verified.
- **Weave UI vs API:** Token and cost figures were read programmatically from Weave's Trace Server `/calls/stream_query` and `WeaveClient.get_calls(include_costs=True)` APIs, not scraped from the CoreWeave Forge web UI.

---

## Re-running the scripts

All scripts live in `industry/wandb-weave/` and load credentials in memory from `~/.tracecheck-secrets/wandb-weave.env`:

```bash
# 1. Create isolated uv environments
uv venv /tmp/ind-wandb-weave-native-venv
uv pip install --python /tmp/ind-wandb-weave-native-venv/bin/python weave anthropic openai google-genai

uv venv /tmp/ind-wandb-weave-openllmetry-venv
uv pip install --python /tmp/ind-wandb-weave-openllmetry-venv/bin/python \
  anthropic openai google-genai opentelemetry-sdk opentelemetry-exporter-otlp-proto-http \
  opentelemetry-instrumentation-anthropic opentelemetry-instrumentation-openai \
  opentelemetry-instrumentation-google-generativeai

uv venv /tmp/ind-wandb-weave-openinference-venv
uv pip install --python /tmp/ind-wandb-weave-openinference-venv/bin/python \
  anthropic openai google-genai opentelemetry-sdk opentelemetry-exporter-otlp-proto-http \
  openinference-instrumentation-anthropic openinference-instrumentation-openai \
  openinference-instrumentation-google-genai

# 2. Run Path (a) native weave SDK tests
/tmp/ind-wandb-weave-native-venv/bin/python industry/wandb-weave/test_native_weave.py
/tmp/ind-wandb-weave-native-venv/bin/python industry/wandb-weave/test_native_gemini.py

# 3. Run Path (b) Weave OTLP tests (and optional /agents/otel/v1/traces probe)
/tmp/ind-wandb-weave-native-venv/bin/python industry/wandb-weave/test_otlp_weave.py
/tmp/ind-wandb-weave-native-venv/bin/python industry/wandb-weave/test_otlp_agents_probe.py

# 4. Recompute verification table from saved sanitized JSONs
/tmp/ind-wandb-weave-native-venv/bin/python industry/wandb-weave/analyze.py
```
