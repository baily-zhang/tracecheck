English | [中文](RESULT.zh-CN.md)

# Third-Party Instrumentation Layer Test Report: Pydantic Logfire & Traceloop SDK (Full OpenLLMetry Install)

> Test date: 2026-12-01  
> Test protocol: [`industry/PROTOCOL.md`](../PROTOCOL.md) (Items 1, 2, 3 + stream lifecycle and OTLP wire-export verification)  
> Labeling convention: every claim is labeled **measured** or **inferred**. No real cloud APIs were called, no accounts were registered, and no Docker containers were pulled or started.  
> **Revision note**: On 2026-12-01, revised per Section 5 of `industry/REVIEW-wave1.md` to update the attribution of `gen_ai.headers`, mark the thread-pool fix as inferred, clarify strict vs. real-backend cost multipliers, and classify Logfire's Gemini breakage as downstream propagation of README #15.

---

## 1. Targets, Versions, and Setup

### 1.1 Measured Package Versions (`uv run --no-project` isolated environments, latest resolved on 2026-12-01)

| Component | Package and Exact Version | Key Dependencies / SDK Versions |
|---|---|---|
| **Pydantic Logfire** | `logfire==6.1.0` (core `logfire-sdk==6.1.0`) | `anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1`, `opentelemetry-api==1.45.2`, `opentelemetry-sdk==1.45.2` |
| **Logfire Gemini Extra** | `logfire[google-genai]==6.1.0` | Pulls in `opentelemetry-instrumentation-google-genai==1.3b0`, `opentelemetry-util-genai==1.3b0`; downgraded control environment: `google-genai==2.34.0` |
| **Logfire Client Pricing Extra** | `genai-prices==0.2.5` (optional, not installed with `logfire` by default) | When installed, Logfire writes `operation.cost` on the client side |
| **Traceloop SDK** | `traceloop-sdk==0.63.1` | Auto-installs 30+ instrumentors including `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`, `opentelemetry-instrumentation-google-generativeai==0.63.1`, `opentelemetry-instrumentation-vertexai==0.63.1`, `requests`, `urllib3`, `threading`, etc.; latest SDKs `anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1` (no SDK downgrade) |

### 1.2 Configuration and Runtime Setup

- **Mock servers** (reusing repo-root `mock_anthropic.py`, `mock_openai.py`, `mock_gemini.py`, unmodified): bound to dedicated host ports `41501` (Anthropic), `41502` (OpenAI), `41503` (Gemini), with follow-up checks on `41504`–`41506` and a local OTLP/HTTP receiver on `41518` (all within `41500–41599`).
- **Pydantic Logfire initialization**:
  ```python
  exporter = InMemorySpanExporter()
  logfire.configure(
      send_to_logfire=False,
      console=False,
      metrics=False,
      additional_span_processors=[SimpleSpanProcessor(exporter)],
  )
  # Called per provider:
  logfire.instrument_anthropic()  # default suppress_other_instrumentation=False, version=2
  logfire.instrument_openai()     # default version=2
  logfire.instrument_google_genai()
  ```
  Control groups: `suppress_other_instrumentation=True`, `ANTHROPIC_OPEN_TELEMETRY=false`, `version=1`, `+ genai-prices`.
- **Traceloop SDK initialization**:
  ```python
  exporter = InMemorySpanExporter()
  Traceloop.init(
      app_name="tracecheck-traceloop",
      exporter=exporter,
      disable_batch=True,
      telemetry_enabled=False,
  )
  ```
  Control groups: `ANTHROPIC_OPEN_TELEMETRY=false`, field-by-field comparison against standalone `opentelemetry-instrumentation-anthropic`, and wire-export verification without `api_key` to local OTLP/HTTP `api_endpoint="http://127.0.0.1:41518"`.
- **Cost evaluation baseline** (matching repo `strict_cost.py` / `backend_openai.py`):
  - **Strict OTel spec parser (`strict_otel_cost`)**: reads only standard OTel GenAI fields (`gen_ai.usage.input_tokens`, `output_tokens`, `cache_read.input_tokens`, `cache_write.input_tokens`), ignores all non-standard fields (`cache_creation.*`, `reasoning_tokens`, `gen_ai.usage.raw`, `anthropic.*`), and sums across all usage-bearing spans in a trace.
  - **Unit prices**: Claude Sonnet 4.5 (model used in `run_case.py`: input $3/M, 5m cache write $3.75/M, 1h cache write $6/M, cache read $0.30/M, output $15/M — note: cache ratios 1.25×/2×/0.1× and output ratio 5× match Sonnet 5.5 $2/$10 exactly, so all cost multiplier ratios are identical); `gpt-5` and `gemini-2.5-pro` (input $1.25/M, cache read $0.125/M, output $10/M).
  - Also records Logfire's client-computed `operation.cost` attribute when optional `genai-prices==0.2.5` is installed.

### 1.3 Reproducible Scripts (All under `industry/instrumentors/`)

- `run_tests.py` + `worker.py`: main test orchestrator and isolated-env runner (outputs `raw_results.json`).
- `analyze.py`: per-span field inspection, spec compliance, and strict cost comparison (outputs `analysis.txt`).
- `followup_checks.py`: Logfire streaming dual-span details, outer `app.request` parent-child topology, `Traceloop.init()` vs. standalone instrumentor attribute-by-attribute diff, and local OTLP/HTTP (`41518`) wire-export test (outputs `followup_results.json`).
- `test_logfire_prices.py`: Logfire + `genai-prices` client `operation.cost` measurement (outputs `logfire_genai_prices.json`).

---

## 2. Scenario × Instrumentation Summary Tables

### 2.1 PROTOCOL Item 1: Anthropic (`anthropic==2.15.0`, `claude-sonnet-4-5`)

> Note: Rows marked with `*` are the required minimum set for PROTOCOL Item 1; the rest are extended coverage. `spans` is written as `total spans / spans with usage (trace count)`.
> **Important note: `strict` multipliers do not equal real-backend multipliers.** The `strict` cost column assumes a hypothetical consumer that recognizes only standard OTel fields (ignoring `cache_creation.input_tokens`), so it scores the default dual-span `create/cache_write` at `1.840×`. On real backends (**inferred**, combining main README #1/#20 and wave 1 MLflow measurements): Phoenix and Langfuse accept `cache_creation` and do not deduplicate parent-child or sibling spans, so both default Logfire and default Traceloop land at **2.00×**. In MLflow, Logfire's default **parent-child** duplicate is deduplicated at the trace level to **1.00×**, whereas Traceloop's default **two-root/sibling** duplicate stays **2.00×**. Whether duplicate spans double-bill depends on the downstream backend.

| Scenario | Truth (in / c_read / c_write / out / reason; true cost) | Logfire Default (`suppress=False`) | Logfire (`suppress=True` or `ANTHROPIC_OPEN_TELEMETRY=false`) | Traceloop SDK Default (`Traceloop.init`) | Traceloop SDK (`ANTHROPIC_OPEN_TELEMETRY=false`) |
|---|---|---|---|---|---|
| **`create/cache_write`** * | 1937 / 0 / 1900 / 111 / —<br>`$0.008901` | ❌ **2/2 spans (1 trace)** (parent-child dup)<br>SDK: all correct; LF: `cache_creation=1900`, missing `cache_write`<br>strict: `$0.016377` (**1.840×**) | ⚠️ **1/1 span (1 trace)**<br>`in=1937, out=111, cache_creation=1900` (non-standard key, missing `cache_write`)<br>strict: `$0.007476` (**0.840×**); `operation.cost` (requires `genai-prices`): ✅ `$0.008901` | ❌ **2/2 spans (2 traces)** (two-root dup)<br>SDK: all correct; TL: `cache_creation=1900`, missing `cache_write`<br>strict: `$0.016377` (**1.840×**) | ⚠️ **1/1 span (1 trace)**<br>`in=1937, out=111, cache_creation=1900` (missing `cache_write`)<br>strict: `$0.007476` (**0.840×**) |
| **`create/cache_read`** * | 1954 / 1900 / 13 / 123 / —<br>`$0.002587` | ❌ **2/2 spans (1 trace)** (parent-child dup)<br>LF missing `cache_write` (writes `cache_creation=13`)<br>strict: `$0.005164` (**1.996×**) | ⚠️ **1/1 span (1 trace)**<br>`in=1954, c_read=1900, out=123, cache_creation=13` (missing `cache_write`)<br>strict: `$0.002577` (**0.996×**); `operation.cost`: ✅ `$0.002587` | ❌ **2/2 spans (2 traces)** (two-root dup)<br>TL missing `cache_write` (writes `cache_creation=13`)<br>strict: `$0.005164` (**1.996×**) | ⚠️ **1/1 span (1 trace)**<br>`in=1954, c_read=1900, out=123, cache_creation=13` (missing `cache_write`)<br>strict: `$0.002577` (**0.996×**) |
| **`create_stream/cumulative`** * | 1954 / 1900 / 13 / 123 / —<br>`$0.002587` | ❌ **3/2 spans (2 traces)** (2 LF spans + 1 SDK span)<br>LF output **123 ✅** (no +1), missing `cache_write`<br>strict: `$0.005164` (**1.996×**) | ⚠️ **2/1 spans (2 traces)** (request span without usage + stream span with usage; 2 copies of prompt)<br>output **123 ✅**, missing `cache_write`<br>strict: `$0.002577` (**0.996×**); `operation.cost`: ✅ `$0.002587` | ❌ **2/2 spans (2 traces)** (two-root dup)<br>TL output **124 ❌ (+1)**, missing `cache_write`<br>strict: `$0.005179` (**2.002×**) | ❌ **1/1 span (1 trace)**<br>output **124 ❌ (+1)**, missing `cache_write`<br>strict: `$0.002592` (**1.002×**) |
| **`create/thinking`** * | 29 / 0 / 0 / 800 / **650**<br>`$0.012087` | ❌ **2/2 spans (1 trace)** (parent-child dup)<br>SDK has `reasoning=650`; LF **missing `reasoning.output_tokens`** (only in `raw`)<br>strict: `$0.024174` (**2.000×**) | ⚠️ **1/1 span (1 trace)**<br>`in=29, out=800`, **missing `gen_ai.usage.reasoning.output_tokens`** (only in `gen_ai.usage.raw`)<br>strict: `$0.012087` (1.000×); `operation.cost`: ✅ `$0.012087` | ❌ **2/2 spans (2 traces)** (two-root dup)<br>SDK has `reasoning=650`; TL **has no reasoning field**<br>strict: `$0.024174` (**2.000×**) | ❌ **1/1 span (1 trace)**<br>`in=29, out=800`, **no reasoning recorded**<br>strict: `$0.012087` (1.000×) |
| **`create/cache_write_1h`** * | 1937 / 0 / 1900 (1h) / 111 / —<br>`$0.013176` | ❌ **2/2 spans (1 trace)** (parent-child dup)<br>SDK has `anthropic.*1h=1900`; LF missing `cache_write` (1h detail only in `raw`)<br>strict: `$0.016377` (**1.243×**) | ⚠️ **1/1 span (1 trace)**<br>missing `cache_write` (writes `cache_creation=1900`); 1h detail only in `raw`<br>strict: `$0.007476` (**0.567×**); `operation.cost` (requires `genai-prices`): ✅ **`$0.013176` (1.000×)** | ❌ **2/2 spans (2 traces)** (two-root dup)<br>SDK has `anthropic.*1h=1900`; TL loses 1h detail and misses `cache_write`<br>strict: `$0.016377` (**1.243×**) | ❌ **1/1 span (1 trace)**<br>writes `cache_creation=1900`, **loses 1h TTL info**<br>strict: `$0.007476` (**0.567×**) |
| `create_stream/output_only`, `stream_helper/*` | 1954 / 1900 / 13 / 123 / —<br>`$0.002587` | Same as `create_stream/cumulative` (3/2 spans, 1.996×) | Same as `create_stream/cumulative` (2/1 spans, output 123 ✅) | Same as `create_stream/cumulative` (2/2 spans, output 124 ❌, 2.002×) | Same as `create_stream/cumulative` (1/1 span, output 124 ❌) |
| `create_stream/thinking`, `stream_helper/thinking` | 29 / 0 / 0 / 800 / **650**<br>`$0.012087` | ❌ 3/2 spans (2 traces), LF output **800 ✅** but missing `reasoning` (2.000×) | ⚠️ 2/1 spans (2 traces), output **800 ✅**, missing `reasoning` (only in `raw`); `operation.cost` ✅ `$0.012087` | ❌ 2/2 spans (2 traces), TL output **801 ❌ (+1)** and no `reasoning` (2.001×) | ❌ 1/1 span, output **801 ❌ (+1)**, no `reasoning` |
| `create/cache_write_mixed` (400 5m + 1500 1h) | 1937 / 0 / 1900 / 111 / —<br>`$0.012276` | ❌ 2/2 spans (1 trace), strict `$0.016377` (**1.334×**) | ⚠️ 1/1 span, strict `$0.007476` (**0.609×**); `operation.cost` (requires `genai-prices`): ✅ **`$0.012276` (1.000×)** | ❌ 2/2 spans (2 traces), strict `$0.016377` (**1.334×**) | ❌ 1/1 span, loses TTL split, strict `$0.007476` (**0.609×**) |
| `create_stream/cache_write_1h` | 1937 / 0 / 1900 (1h) / 111 / —<br>`$0.013176` | ❌ 3/2 spans (2 traces), LF output 111 ✅, strict 1.243× | ⚠️ 2/1 spans (2 traces), strict 0.567×; `operation.cost`: ✅ **`$0.013176` (1.000×)** | ❌ 2/2 spans (2 traces), TL output **112 ❌ (+1)**, strict 1.244× | ❌ 1/1 span, output **112 ❌ (+1)**, loses TTL, strict 0.569× |

---

### 2.2 PROTOCOL Item 2: OpenAI (`openai==3.61.0`, `gpt-5`)

| Scenario | Truth (in / c_read / out / reason; true cost) | Logfire (`instrument_openai()`, `version=2`) | Traceloop SDK (`Traceloop.init()`) |
|---|---|---|---|
| **`chat/cached`** * | 2006 / 1920 / 300 / 0<br>`$0.003348` | ✅ **1/1 span (1 trace)**, fields and values fully match OTel spec<br>strict: `$0.003348` (1.000×); `operation.cost` (`genai-prices`): ✅ `$0.0033475` | ✅ **1/1 span (1 trace)**, fields and values match spec (also emits `total_tokens=2306`, `reasoning_tokens=0`)<br>strict: `$0.003348` (1.000×) |
| **`chat/reasoning`** * | 120 / 0 / 900 / **640**<br>`$0.009150` | ⚠️ **1/1 span (1 trace)**, `in=120, out=900` correct, **missing `gen_ai.usage.reasoning.output_tokens`** (640 only in `gen_ai.usage.raw`)<br>strict: `$0.009150` (1.000×); `operation.cost`: ✅ `$0.00915` | ❌ **1/1 span (1 trace)**, writes non-standard **`gen_ai.usage.reasoning_tokens=640`** (missing standard `reasoning.output_tokens`; triggers 1.7× double-billing in Langfuse, see main README #14)<br>strict: `$0.009150` (1.000×) |
| **`chat_stream_no_usage/cached`** * | API returns no usage (`$0`) | ⚠️ **2/0 spans (2 traces)**, no fabrication or estimation (no `gen_ai.usage.*`), but splits into 2 empty LLM spans | ✅ **1/0 span (1 trace)**, no fabrication or estimation (no `gen_ai.usage.*`) |
| `chat_stream_usage/cached`, `async_chat_stream_usage/cached` | 2006 / 1920 / 300 / 0<br>`$0.003348` | ⚠️ **2/1 spans (2 traces)** (splits into 2 traces without an outer span; stores 2 copies of prompt); stream span metrics all correct, strict 1.000×; `operation.cost` ✅ `$0.0033475` | ✅ **1/1 span (1 trace)**, all correct (with 5 chunk events), strict 1.000× |
| `chat_stream_usage/reasoning` | 120 / 0 / 900 / **640**<br>`$0.009150` | ⚠️ **2/1 spans (2 traces)**, `in=120, out=900` correct, **missing `reasoning.output_tokens`** (only in `raw`) | ❌ **1/1 span (1 trace)**, **no reasoning recorded at all** (not even non-standard `reasoning_tokens`; same as openllmetry#4660) |
| `responses/cached` | 2006 / 1920 / 300 / 0<br>`$0.003348` | ✅ **1/1 span (1 trace)**, all correct (note: docstring omits Responses API, but it is fully supported); `operation.cost` ✅ `$0.0033475` | ✅ **1/1 span (1 trace)**, all correct, strict 1.000× |
| `responses/reasoning` | 120 / 0 / 900 / **640**<br>`$0.009150` | ⚠️ **1/1 span (1 trace)**, **missing `reasoning.output_tokens`** (only in `raw`); `operation.cost` ✅ `$0.00915` | ❌ **1/1 span (1 trace)**, writes non-standard **`gen_ai.usage.reasoning_tokens=640`** |
| `responses_stream/cached` | 2006 / 1920 / 300 / 0<br>`$0.003348` | ⚠️ **2/1 spans (2 traces)**, stream span metrics all correct, strict 1.000×; `operation.cost` ✅ `$0.0033475` | ✅ **1/1 span (1 trace)**, all correct, strict 1.000× |
| `responses_stream/reasoning` | 120 / 0 / 900 / **640**<br>`$0.009150` | ⚠️ **2/1 spans (2 traces)**, **missing `reasoning.output_tokens`** (only in `raw`); `operation.cost` ✅ `$0.00915` | ❌ **1/1 span (1 trace)**, writes non-standard **`gen_ai.usage.reasoning_tokens=640`** |
| `async_chat/cached` | 2006 / 1920 / 300 / 0<br>`$0.003348` | ✅ **1/1 span (1 trace)**, all correct | ✅ **1/1 span (1 trace)**, all correct |

---

### 2.3 PROTOCOL Item 3: Gemini (`google-genai==3.6.1` and `2.34.0` control, `gemini-2.5-pro`)

| Scenario | Truth (in / c_read / out / reason; true cost) | Logfire (`logfire[google-genai]` + `google-genai 3.6.1`) | Logfire (`logfire[google-genai]` + `google-genai==2.34.0`) | Traceloop SDK (`Traceloop.init()` + `google-genai 3.6.1`) |
|---|---|---|---|---|
| **`generate/thinking`** * | 120 / 0 / **900** (260+640) / **640**<br>`$0.009150` | ❌ **0/0 spans** (completely broken; see Finding #5 for error)<br>strict: `$0` (**0.000×**) | ✅ **1/1 span (1 trace)**, all standard fields correct (incl. `output=900, reasoning.output_tokens=640`; also emits `text.input_tokens=120` modality sub-count)<br>strict: `$0.009150` (1.000×) | ⚠️ **1/1 span (1 trace)**, `in=120, out=900` merged properly; reasoning uses non-standard **`gen_ai.usage.reasoning_tokens=640`** (missing standard `reasoning.output_tokens`)<br>strict: `$0.009150` (1.000×) |
| `generate/cached` | 2006 / 1920 / 300 / 0<br>`$0.003348` | ❌ **0/0 spans** | ✅ **1/1 span**, all correct (also emits `text.input_tokens=2006, text.cache_read.input_tokens=1920`) | ✅ **1/1 span**, all correct (`in=2006, c_read=1920, out=300`) |
| `stream/cached` | 2006 / 1920 / 300 / 0<br>`$0.003348` | ❌ **0/0 spans** | ✅ **1/1 span**, all correct (no streaming double-counting) | ✅ **1/1 span**, all correct (no streaming double-counting) |
| `stream/thinking`, `async_generate/thinking`, `async_stream/thinking` | 120 / 0 / **900** / **640**<br>`$0.009150` | ❌ **0/0 spans** | ✅ **1/1 span**, all correct | ⚠️ **1/1 span**, `out=900` correct, reasoning uses non-standard **`gen_ai.usage.reasoning_tokens=640`** |

---

### 2.4 Extended Check: Anthropic Stream Mid-Exit / Network Drop (SDK Native Span Disabled to Isolate Instrumentor Behavior)

| Scenario (all wrapped in outer `app.request.0` span, `cache_read`) | Logfire (`ANTHROPIC_OPEN_TELEMETRY=false`) | Traceloop SDK (`ANTHROPIC_OPEN_TELEMETRY=false`) |
|---|---|---|
| `stream_break/create_stream` (sync `break`) | ✅ **Exported intact** (`streaming response` span `UNSET`, preserves `in=1954, c_read=1900, cache_creation=13, out=1`) | ❌ **Span vanishes completely** (only `app.request.0` remains) |
| `stream_break/stream_helper` (`messages.stream()` + `break`) | ✅ **Exported intact** (same, `UNSET`) | ❌ **Span vanishes completely** |
| `stream_break/async_stream` (async `break`) | ✅ **Exported intact** (same, `UNSET`, no false error) | ❌ **Span vanishes completely** |
| `stream_break/create_stream_with` (`with` + `break`) | ✅ **Exported intact** (same, `UNSET`) | ❌ **Span vanishes completely** |
| `stream_break/async_stream_with` (`async with` + `break`) | ✅ **Exported intact** (same, `UNSET`) | ❌ **Span vanishes completely** |
| `stream_fail/create_stream` (sync mid-stream disconnect) | ✅ **Exported intact** (`status=ERROR` + `exception` event, preserves received `in=1954, c_read=1900, cache_creation=13`) | ❌ **Span vanishes completely** |
| `stream_fail/async_stream` (async mid-stream disconnect) | ✅ **Exported intact** (`status=ERROR` + `exception` event, preserves `in=1954, c_read=1900, cache_creation=13`) | ⚠️ Produces an `ERROR` span, but **all `gen_ai.usage.*` are lost** (even the 1954 input tokens already received drop to zero) |

---

## 3. Detailed Findings

### Finding 1: Default Logfire duplicates Anthropic SDK native spans, but `suppress_other_instrumentation=True` eliminates it **[measured]**
- **Behavior**: `anthropic==2.15.0` enables built-in OTel tracing by default (scope `com.anthropic.sdk.python`). Under default `logfire.instrument_anthropic()` (default `suppress_other_instrumentation=False`):
  - **Non-streaming**: each call produces **2 parent-child usage-bearing spans in the same trace**: parent `Message with {request_data[model]!r}` (`logfire.anthropic`) and child `anthropic.messages.create` (`com.anthropic.sdk.python`). Strict OTel cost summed per trace reaches **1.840×–2.000×** (per main README #20, neither Phoenix nor Langfuse deduplicates parent-child usage, so cost doubles directly).
  - **Streaming**: each call produces **3 spans** (across **2 traces** when no outer span exists): Trace 1 has `Message with ...` (no usage) → child `anthropic.messages.create` (with usage); Trace 2 has an independent root span `streaming response from ...` (with usage). With an outer `app.request` span, all three sit in one trace — 2 with usage and 1 without.
- **Workaround verified**: passing `logfire.instrument_anthropic(suppress_other_instrumentation=True)` uses OTel's `suppress_instrumentation` context key to **completely suppress** the `com.anthropic.sdk.python` native span (dropping non-streaming to 1 span, and streaming to 2 spans with only 1 bearing usage). This matches setting `ANTHROPIC_OPEN_TELEMETRY=false`.
- **Trade-off**: suppressing the native SDK span also removes the only source emitting standard `gen_ai.usage.cache_write.input_tokens`, `gen_ai.usage.reasoning.output_tokens`, and `anthropic.usage.cache_creation.ephemeral_{5m,1h}_input_tokens` (though Logfire still stores the full raw usage JSON in `gen_ai.usage.raw`).

### Finding 2: Logfire has two gaps/deviations from OTel GenAI standard field names, but preserves `gen_ai.usage.raw` **[measured]**
- **Non-standard cache-write key (Anthropic)**: Logfire source (`logfire._internal.integrations.llm_providers.semconv.py:76`) hardcodes `CACHE_CREATION_INPUT_TOKENS = 'gen_ai.usage.cache_creation.input_tokens'` and does not emit standard `gen_ai.usage.cache_write.input_tokens` (same deviation as OpenLLMetry Finding #3). Strict OTel parser single-span cost: `create/cache_write` = **0.840×**, `create/cache_write_1h` = **0.567×**, `create/cache_write_mixed` = **0.609×**.
- **Neither Anthropic nor OpenAI emits `gen_ai.usage.reasoning.output_tokens`**: measured Anthropic `thinking` (650) and OpenAI `chat/reasoning`, `chat_stream_usage/reasoning`, `responses/reasoning`, `responses_stream/reasoning` (640) all lack the standard reasoning attribute. `semconv.py` and `usage.py` neither define nor extract a reasoning token field.
- **Non-standard fallback `gen_ai.usage.raw`**: on every usage-bearing span, Logfire serializes the raw provider `usage` object as JSON into `gen_ai.usage.raw`, so `thinking_tokens: 650`, `reasoning_tokens: 640`, and `ephemeral_1h_input_tokens: 1900` are not lost. **Inferred**: Logfire's own backend can parse `gen_ai.usage.raw` to display these details, but any third-party backend or strict parser reading standard OTel GenAI fields cannot.
- **`version=1` vs. `version=2` (default)**: measured `version=1` emits the exact same `gen_ai.usage.*` attributes (including both deviations above), only adding full `request_data` / `response_data` JSON attributes.

### Finding 3: With optional `genai-prices` installed, Logfire's client-side `operation.cost` is exact down to 1h cache tiers (1.000×) **[measured]**
- Source inspection (`logfire._internal.integrations.llm_providers.usage.py:107-135`) shows Logfire has built-in client pricing powered by optional `genai-prices`, passing `response.model_dump()` directly to `genai-prices` and writing non-standard attribute `operation.cost`. When `genai-prices` is absent, it skips silently with no error and no attribute.
- Measured after installing `genai-prices==0.2.5`:
  - All 12 Anthropic scenarios (including `create/cache_write_1h = $0.013176`, `create/cache_write_mixed = $0.012276`, `create_stream/cache_write_1h = $0.013176`, and all streaming/thinking cases) hit **1.000× exact truth** in `operation.cost` (built-in rates include `$3.75/M` for 5m cache write and `$6/M` for 1h cache write).
  - All 10 usage-bearing OpenAI scenarios (Chat + Responses, non-streaming + streaming + async, cached + reasoning) hit **1.000× exact truth** in `operation.cost` (`$0.0033475`, `$0.00915`).
  - Note: `operation.cost` is not an OTel GenAI standard attribute, and third-party backends normally compute cost from `gen_ai.usage.*` rather than trusting `operation.cost`.

### Finding 4: Logfire streaming design (trade-offs: no +1 bug and no dropped aborted streams, but splits into 2 spans and stores prompts twice) **[measured]**
- **Two clear advantages over OpenLLMetry**:
  1. **No streaming +1 bug**: all 6 Anthropic streaming scenarios (`create_stream` / `stream_helper` × `output_only` / `cumulative` / `thinking` / `cache_write_1h`) report exact output tokens (123 / 800 / 111).
  2. **7/7 mid-stream aborts and network drops close cleanly**: user `break` (including async `break`) records `UNSET`, network drops record `ERROR` + `exception` event, and all preserve the 1954 input and cache tokens received in `message_start` (`output_tokens` stays at placeholder `1` since `message_delta` never arrived).
- **Structural drawbacks (present on both Anthropic and OpenAI)**:
  1. Every streaming call emits **2** Logfire spans with `gen_ai.operation.name="chat"` and `gen_ai.request.model`: the first (`Message with ...` / `Chat Completion with ...` / `Responses API with ...`) ends immediately when the iterator is returned and carries no usage; the second (`streaming response from ...`) finishes when the stream is consumed and carries usage. Without an outer span, they land in **2 separate traces** (e.g., `01a23030afe78aa0...` and `01a23030afe957ae...`).
  2. **2× prompt storage amplification**: both spans **write the full** `gen_ai.input.messages` (and for Anthropic, both write `gen_ai.system_instructions`), doubling span attribute bytes for a single streaming call (e.g., `9275 + 9918 = 19193 B` vs. `9797 B` non-streaming). Under OTLP/gRPC's 4 MiB cap (see main README #10/#22), streaming calls hit the ceiling twice as fast as non-streaming calls.

### Finding 5: Logfire's Gemini instrumentation breaks completely on latest `google-genai 3.6.1` (0 spans) **[measured; README #15 propagated to Logfire, not a Logfire-specific bug]**
- `logfire[google-genai]` + `logfire.instrument_google_genai()` delegates directly to official OTel `opentelemetry-instrumentation-google-genai==1.3b0` (same root cause as main README #15: upstream OTel contrib's version ceiling propagates into Logfire).
- On `google-genai 3.6.1`, all 6 Gemini scenarios emit **0 spans**, printing this exact stderr warning:
  ```text
  GoogleGenAiSdkInstrumentor only instruments "google-genai>=1.32.0,<3", but currently installed version ("google-genai 3.6.1") falls outside of that range, so nothing can be instrumented.
  ```
- Downgrading to `google-genai==2.34.0` restores 6/6 scenarios cleanly, with 100% OTel GenAI spec-compliant fields (including `gen_ai.usage.output_tokens=900` and `gen_ai.usage.reasoning.output_tokens=640`). However, it also inherits main README #16's per-modality sub-counts (`gen_ai.usage.text.input_tokens`, `gen_ai.usage.text.cache_read.input_tokens`), which inflate totals in Langfuse.

### Finding 6: `Traceloop.init()` (full OpenLLMetry install) matches standalone instrumentors on all core token and double-counting bugs **[measured]**
- **Attribute-by-attribute measured diff** (`followup_checks.py`): under the same outer `app.request` span, the two LLM spans emitted by `Traceloop.init(exporter=..., disable_batch=True)` and standalone `opentelemetry-instrumentation-anthropic==0.63.1` (`com.anthropic.sdk.python` and `opentelemetry.instrumentation.anthropic`) are **100% identical in span names, parent-child topology (siblings in both), all 14 attribute keys, and every attribute value**.
- **`Traceloop.init()` reproduces every known standalone OpenLLMetry defect**:
  1. **Anthropic SDK duplicate spans (#1)**: 2 independent root spans per call by default (2 traces without an outer span). `Traceloop.init()` does no suppression or deduplication; strict cost is **1.840×–2.002×** (**2.000×–2.006×** on real backends that accept `cache_creation` without deduplicating, such as Phoenix/Langfuse/MLflow).
  2. **Anthropic streaming output +1 (#2)**: 6/6 streaming scenarios overcount output by 1 token (`124 vs 123`, `801 vs 800`, `112 vs 111`).
  3. **Anthropic non-standard cache-write key (#3)**: emits `gen_ai.usage.cache_creation.input_tokens`, omits `cache_write.input_tokens` (single-span strict cost `0.840×`).
  4. **Anthropic drops reasoning (#4)** and **loses 1h cache TTL tiers (#8)** (single-span strict cost `0.567×`).
  5. **Anthropic mid-stream break / disconnect drops spans (#9)**: spans vanish completely in 6/7 cases; async disconnect loses all input tokens.
  6. **OpenAI reasoning uses non-standard key and disappears in streaming (#14 / openllmetry#4660)**: non-streaming Chat and non-streaming/streaming Responses write `gen_ai.usage.reasoning_tokens=640` (missing standard `reasoning.output_tokens`); streaming Chat (`chat_stream_usage/reasoning`) **records no reasoning at all**.
- **Three practical differences between `Traceloop.init()` and standalone instrumentors (measured vs. inferred labeled separately)**:
  1. **Full auto-instrumentation (measured)**: automatically activates all 30+ supported installed libraries (`requests`, `urllib3`, `threading`, `langchain`, etc.). **Inferred (not measured)**: if both `langchain-anthropic` and `anthropic` are installed, `Traceloop.init()` enables both at once, triggering main README #6 framework+SDK duplication. Conversely, enabling `opentelemetry-instrumentation-threading` by default may fix thread-pool context loss (**inferred, not measured**).
  2. **Gemini 3.x works out of the box (measured, ahead of Logfire / OTel contrib)**: bundled `opentelemetry-instrumentation-google-generativeai==0.63.1` emits spans on 6/6 scenarios under latest `google-genai 3.6.1`, correctly sums `candidates + thoughts` into `output_tokens=900`, and does not double-count streams (only the reasoning key remains non-standard `gen_ai.usage.reasoning_tokens=640`).
  3. **Built-in metrics export and batch processor by default (measured)**: local OTLP/HTTP (`127.0.0.1:41518`) confirms `Traceloop.init(api_endpoint="http://127.0.0.1:41518", disable_batch=True)` sends OTLP Protobuf to `/v1/traces` (2 POSTs: 1016 B + 1037 B, confirming both duplicate spans go over the wire) and `/v1/metrics` (1889 B) **without an `api_key`**. With default `disable_batch=False`, it uses `BatchSpanProcessor`.

### Finding 7: OpenLLMetry's OpenAI instrumentor writes `extra_headers` verbatim into `gen_ai.headers` **[source confirmed + measured under `Traceloop.init()`]**
- **Behavior and attribution**: all OpenAI spans under `Traceloop.init()` contain `gen_ai.headers: "{'x-tracecheck-scenario': ...}"`. Source inspection of `opentelemetry-instrumentation-openai==0.63.1` (`opentelemetry/instrumentation/openai/shared/__init__.py`, lines 169–171) confirms that any call with `extra_headers` or `headers` unconditionally writes `gen_ai.headers` — so **standalone OpenLLMetry OpenAI instrumentation behaves identically; this is not unique to `Traceloop.init()`**.
- **Risk (inferred, not measured)**: if an app passes sensitive headers (such as custom auth tokens) via `extra_headers`, they can leak into span attributes. Whether `TRACELOOP_TRACE_CONTENT=false` suppresses this attribute was not measured.

### Finding 8: Local OTLP/HTTP wire-export verification **[measured]**
- Against a local OTLP/HTTP receiver at `127.0.0.1:41518`:
  - `logfire.configure(send_to_logfire=False, additional_span_processors=[SimpleSpanProcessor(OTLPSpanExporter(endpoint="http://127.0.0.1:41518/v1/traces"))])` sent 2 `/v1/traces` Protobuf POSTs (1531 B + 2335 B, corresponding to the SDK span and Logfire span) with zero errors and no external network calls.
  - `Traceloop.init(api_endpoint="http://127.0.0.1:41518", disable_batch=True, telemetry_enabled=False)` sent 2 `/v1/traces` POSTs (1016 B + 1037 B) and 1 `/v1/metrics` POST (1889 B) with zero errors and no account or `api_key`.

---

## 4. Limits of the Test

1. **No hosted Logfire Cloud / Traceloop Cloud backend tested**: per protocol, no accounts were created and no outbound traffic was sent. We did not verify whether Logfire Cloud parses `gen_ai.usage.raw` server-side to recover reasoning and 1h cache display, nor whether Traceloop Cloud deduplicates `com.anthropic.sdk.python` and `opentelemetry.instrumentation.anthropic` spans server-side. Related claims are labeled **inferred**.
2. **Instrumentation layer only, no backend ingestion**: `strict_otel_cost` models a strict consumer reading standard OTel GenAI fields only. For permissive backends (such as Phoenix and Langfuse accepting `cache_creation.input_tokens`), see repo-root `README.md`; Phoenix and Langfuse were not re-run here.
3. **No LangChain / LangGraph framework stacking tested with `Traceloop.init()` / Logfire**: per PROTOCOL Items 1–3, only direct SDK calls were tested. Framework-layer stacking when `langchain-anthropic` is co-installed with `Traceloop.init()` is inferred from `init_instrumentations` source only.
4. **No large-payload tests (PROTOCOL Item 4 applies to receivers/collectors only)**: we did measure `attr_bytes`, confirming Logfire's streaming dual-span design stores two copies of prompts (~2× single-span size) and both libraries capture full input/output message content by default.
5. **Not tested**: `Traceloop.init(use_attributes=False)` event mode, and Logfire's `scrubbing` rules on sensitive text.
