English | [中文](RESULT.zh-CN.md)

# LiteLLM Proxy Test Report

> **Revision note**: On 2026-12-01, revised per Section 1 of `industry/REVIEW-wave2.md`: demoted the primary-key collision from the mock's fixed `responseId` to an appendix note, fixed the extra declaring `prisma` (`extra-proxy`) and added a caveat that the official Docker image was not checked, reclassified dual client+gateway export as a deployment configuration issue with inferred backend impact, and clarified the scope of Finding #1. (Note: the wave 2 review did not run `prisma generate` and therefore did not independently re-run Postgres `SpendLogs` writes, but did re-run all OTel spans, routing, and `prisma` source/wheel checks.)

## 1. Service Under Test, Versions, and Setup

- **Service**: LiteLLM Proxy (`litellm[proxy]`)
- **Exact package versions**:
  - `litellm==1.111.1`, `litellm-proxy==1.111.1`, `litellm-proxy-extras==0.4.118.post1`, `litellm-enterprise==0.1.86.post1`
  - `prisma==0.11.0` (note: installing `prisma` separately or installing `litellm[extra-proxy]` resolves `prisma==0.15.0` by default, which crashes at startup with local Postgres enabled — see Finding #6 — so it was pinned to `0.11.0`)
  - Client SDKs: `anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1`
  - OTel: `opentelemetry-api==1.45.2`, `opentelemetry-sdk==1.45.2`, `opentelemetry-exporter-otlp-proto-http==1.45.2`
  - Database container: `postgres:17` (container name `ind-litellm-pg`, reusing an existing host image, port `127.0.0.1:41054:5432`)
- **Runtime setup and config** (see [config.yaml](config.yaml)):
  - Upstream mocks reuse unmodified repo files `mock_anthropic.py` (`127.0.0.1:41001`), `mock_openai.py` (`127.0.0.1:41002`), and `mock_gemini.py` (`127.0.0.1:41003`), launched together by [start_backends.py](start_backends.py), which also logs actual upstream paths, headers, and `stream_options`.
  - A local OTLP/HTTP protobuf/JSON receiver ([otlp_receiver.py](otlp_receiver.py)) listens on `127.0.0.1:41018`, capturing all spans from LiteLLM Proxy's `callbacks: ["otel"]` (`OTEL_EXPORTER=otlp_http`, `OTEL_ENDPOINT=http://127.0.0.1:41018/v1/traces`, `OTEL_BSP_SCHEDULE_DELAY=500`) as well as client OTLP exports in instrumentation tests.
  - LiteLLM Proxy listens on `127.0.0.1:41000` (`--num_workers 1`), with `general_settings` enabling `database_url`, `master_key: test-key`, `forward_client_headers_to_llm_api: true`, and `disable_spend_logs: false`.
  - Per-call tokens and costs are read from Postgres table `"LiteLLM_SpendLogs"` and REST `GET /spend/logs`. LiteLLM OTel spans are inspected in both default OTel mode and `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental` mode.
- **LiteLLM built-in price table (`litellm.model_cost`, measured)**:
  - `claude-sonnet-4-5`: input `$3.00/M`, output `$15.00/M`, 5-minute cache write `$3.75/M` (1.25×), 1-hour cache write `$6.00/M` (2.0×, `cache_creation_input_token_cost_above_1hr`), cache read `$0.30/M` (0.1×).
  - `gpt-5`: input `$1.25/M`, cached input `$0.125/M` (0.1×), output `$10.00/M` (including reasoning).
  - `gemini/gemini-2.5-pro` (≤200k tier): input `$1.25/M`, cached input `$0.125/M`, output `$10.00/M` (including thinking).
  - These rates match official published prices; all truth costs below use these rates.

---

## 2. Test Results Summary Tables

### 2.1 Gateway Records (Postgres `LiteLLM_SpendLogs` / `/spend/logs` and Default LiteLLM OTel Spans)

> Note: Across all successfully persisted scenarios, `GET /spend/logs` matches Postgres `"LiteLLM_SpendLogs"` identically. `LiteLLM_SpendLogs.metadata.additional_usage_values` retains full breakdowns for cache writes (including 5m/1h tiers), cache reads, and `reasoning_tokens`. The "OTel `gen_ai.usage.*` Fields" column below checks standard `gen_ai.usage.*` attributes only (excluding the `metadata.usage_object` string).

| Scenario × Route | Truth (in / out / cost) | SpendLogs (in / out / cost) | Cost Ratio (DB) | OTel `litellm_request` Cost | OTel `gen_ai.usage.*` Fields | Verdict |
|---|---|---|---|---|---|---|
| **Anthropic Native (`/v1/messages`)** | | | | | | |
| `create/cache_write` | 1937 / 111 / `$0.008901` | 1937 / 111 / `$0.008901` | 1.000× | `$0.008901` (1.000×) | `input/output/total` only (no cache_write) | ⚠️ DB exact; OTel missing cache_write and `gen_ai.system=""` |
| `create/cache_read` | 1954 / 123 / `$0.00258675` | 1954 / 123 / `$0.00258675` | 1.000× | `$0.00258675` (1.000×) | `input/output/total` only (no cache_read/write) | ⚠️ DB exact; OTel missing cache fields |
| `create_stream/output_only` | 1954 / 123 / `$0.00258675` | 1954 / 123 / `$0.00258675` | 1.000× | `$0.00258675` (1.000×) | `input/output/total` only | ⚠️ DB exact (no +1 placeholder bug); OTel missing cache fields |
| `create_stream/cumulative` | 1954 / 123 / `$0.00258675` | 1954 / 123 / `$0.00258675` | 1.000× | `$0.00258675` (1.000×) | `input/output/total` only | ⚠️ DB exact; OTel missing cache fields |
| `create/thinking` | 29 / 800 (650 reas) / `$0.012087` | 29 / 800 / `$0.012087` | 1.000× | `$0.012087` (1.000×) | `input/output/total` only (no reasoning) | ⚠️ DB exact; OTel missing reasoning field |
| `create_stream/thinking` | 29 / 800 (650 reas) / `$0.012087` | 29 / 800 / `$0.012087` | 1.000× | `$0.012087` (1.000×) | `input/output/total` only (no reasoning) | ⚠️ DB exact; OTel missing reasoning field |
| `create/cache_write_1h` | 1937 / 111 / `$0.013176` | 1937 / 111 / `$0.013176` | 1.000× | `$0.013176` (1.000×) | `input/output/total` only (no cache_write/TTL) | ✅ 1h billed accurately at 2×; ⚠️ OTel missing cache fields |
| `create/cache_write_mixed` (400×5m + 1500×1h) | 1937 / 111 / `$0.012276` | 1937 / 111 / `$0.012276` | 1.000× | `$0.012276` (1.000×) | `input/output/total` only | ✅ Mixed 5m+1h tiered pricing exact; ⚠️ OTel missing cache fields |
| `create_stream/cache_write_1h` | 1937 / 111 / `$0.013176` | 1937 / 111 / `$0.013176` | 1.000× | `$0.013176` (1.000×) | `input/output/total` only | ✅ Streaming 1h exact; ⚠️ OTel missing cache fields |
| **Anthropic via OpenAI-Compatible (`/v1/chat/completions`)** | | | | | | |
| Full set of 8 scenarios (`cache_write` / `cache_read` / streaming `cumulative` & `output_only` / `thinking` / `cache_write_1h` / `mixed` / `stream_1h`) | Same as above | All match truth | 1.000× | All 1.000× | `input/output/total` only (`gen_ai.system="anthropic"`) | ✅ DB and OTel costs all exact; ⚠️ OTel missing cache/reasoning fields |
| **OpenAI (`/v1/chat/completions` & `/v1/responses`)** | | | | | | |
| `chat/cached` | 2006 (1920 cr) / 300 / `$0.0033475` | 2006 / 300 / `$0.0033475` | 1.000× | `$0.0033475` (1.000×) | `input/output/total` only (no cache_read) | ⚠️ DB exact; OTel missing cache_read |
| `chat/reasoning` | 120 / 900 (640 reas) / `$0.009150` | 120 / 900 / `$0.009150` | 1.000× | `$0.009150` (1.000×) | `input/output/total` only (no reasoning) | ⚠️ DB exact; OTel missing reasoning |
| `chat_stream_usage/cached` & `reasoning` | Same as above | All match truth | 1.000× | 1.000× | `input/output/total` only | ⚠️ DB exact; OTel missing cache/reasoning fields |
| `chat_stream_no_usage/cached` | 2006 / 300 / `$0.0033475` | 2006 / 300 / `$0.0033475` | 1.000× | `$0.0033475` (1.000×) | `input/output/total` only | ✅ Proxy injects `include_usage=True` upstream for exact billing and strips final chunk to client (client still sees no usage) |
| `chat_stream_no_usage/reasoning` | 120 / 900 / `$0.009150` | 120 / 900 / `$0.009150` | 1.000× | `$0.009150` (1.000×) | `input/output/total` only | ✅ Same as above |
| `responses/cached` & `reasoning` (non-streaming & streaming) | Same as above | All match truth | 1.000× | 1.000× | `input/output/total` only (`gen_ai.system=""`) | ⚠️ DB exact; OTel missing cache/reasoning fields and `gen_ai.system=""` |
| **Gemini Native (`google-genai` 3.6.1) and OpenAI-Compatible** | | | | | | |
| `native_default_v1/thinking` (SDK default without `api_version`) | 120 / 900 / `$0.009150` | No record (request failed) | — | No span | — | ❌ **405 Method Not Allowed** (see Finding #2) |
| `native_v1beta/cached` (explicit `api_version="v1beta"`) | 2006 / 300 / `$0.0033475` | 2006 / 300 / `$0.0033475` | 1.000× | `$0.0033475` (1.000×) | `input/output/total` only (`gen_ai.system=""`) | ⚠️ DB exact; custom header not forwarded (Finding #7) |
| `native_v1beta/thinking` | 120 / 900 (260+640) / `$0.009150` | 120 / 900 / `$0.009150` | 1.000× | `$0.009150` (1.000×) | `input/output/total` only (no reasoning) | ✅ DB bills `candidates+thoughts=900` accurately; ⚠️ OTel missing reasoning |
| `native_v1beta/stream_cached` | 2006 / 300 / `$0.0033475` | 2006 / 300 / `$0.0033475` | 1.000× | **`$0.000000` (0.000×)** | `input/output/total` only (`llm.is_streaming="False"`) | ❌ **OTel cost zeroed**, and `metadata.cost_breakdown` all 0 (see Finding #1) |
| `native_v1beta/stream_thinking` | 120 / 900 / `$0.009150` | 120 / 900 / `$0.009150` | 1.000× | **`$0.000000` (0.000×)** | `input/output/total` only (`llm.is_streaming="False"`) | ❌ **OTel cost zeroed**, and `metadata.cost_breakdown` all 0 (see Finding #1) |
| `oai_compat/cached` & `thinking` (non-streaming & streaming) | Same as above | All match truth | 1.000× | 1.000× | `input/output/total` only (`gen_ai.system="gemini"`) | ✅ DB and OTel costs exact (incl. streaming); ⚠️ OTel missing cache/reasoning fields |

### 2.2 Client Instrumentation Stacks (`PROTOCOL.md` Minimum Set) Through LiteLLM Proxy Sharing One OTLP Collector with LiteLLM OTel

| Provider × Stack | Scenarios | Client Usage Spans | LiteLLM Usage Spans | Shared `trace_id` Count | Usage-Span Multiplier per Call in Shared Collector | Client Results and Notes |
|---|---|---|---|---|---|---|
| Anthropic × `openllmetry` | 6 (`cache_write`, `cache_read`, `stream/cumulative`, `thinking`, `cache_write_1h`, `mixed`) | 12 (6 native SDK + 6 OpenLLMetry) | 6 | **6 / 6** | **3.0×** (all in the same trace) | ❌ Retains all OpenLLMetry bugs (duplicate spans, streaming +1=124, non-standard `cache_creation`, no thinking), plus LiteLLM span makes 3 copies; proxy preserves 1h `cache_creation` breakdown and `thinking_tokens` in response |
| Anthropic × `openinference` | 6 (same as above) | 6 | 6 | **6 / 6** | **2.0×** (all in the same trace) | ⚠️ Client tokens are all right, but SDK forwards `traceparent` to proxy, producing 2 usage copies in one trace with LiteLLM OTel |
| OpenAI × `openllmetry` | 4 (`chat/cached`, `chat/reasoning`, `chat_stream_no_usage/cached`, `async_chat/cached`) | 3 (0 for `no_usage`) | 4 | **3 / 3** | **2.0×** (same trace) on non-empty cases; **1.0×** on `no_usage` (proxy only) | ⚠️ On `no_usage`, proxy injects `include_usage` upstream but strips final chunk from client, so proxy is exact and client records empty |
| OpenAI × `openinference` | 4 (same as above) | 3 (0 for `no_usage`) | 4 | 0 / 3 | **2.0×** globally (two separate traces); **1.0×** on `no_usage` | ⚠️ Client is right on non-empty cases, does not inject `traceparent` to proxy; global cost in shared backend still doubles |
| Gemini × `openinference` (default `run_case.py`) | 2 (`generate/thinking`, `async_generate/thinking`) | 0 | 0 | 0 | — | ❌ All fail with `ClientError: 405 None. {'detail': 'Method Not Allowed'}` (see Finding #2) |

---

## 3. Findings (Ordered by Severity)

### Finding #1: Gemini native streaming endpoint (`agenerate_content_stream`) emits `$0.0` cost in LiteLLM OTel spans (measured)
- **Behavior**: Calling `/v1beta/models/gemini-2.5-pro:streamGenerateContent` writes accurate spend to Postgres `"LiteLLM_SpendLogs".spend` (`cached` `$0.0033475`, `thinking` `$0.00915`; note: `SpendLogs` persistence was measured here, while the wave 2 review did not independently re-run DB mode). However, for the exact same request, `metadata.cost_breakdown` and LiteLLM's OTel span attributes `gen_ai.cost.input_cost`, `gen_ai.cost.output_cost`, `gen_ai.cost.total_cost`, and `gen_ai.cost.original_cost` are all **`0.0`** (0.000×), and `llm.is_streaming` is mislabeled `"False"`. Enabling `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental` does not fix it.
- **Control**: The same model called via non-streaming `/v1beta/models/...:generateContent` or OpenAI-compatible `/v1/chat/completions` (streaming and non-streaming) outputs `gen_ai.cost.total_cost` normally.
- **Root cause (measured + source verified)**: `litellm/proxy/pass_through_endpoints/llm_provider_handlers/gemini_passthrough_logging_handler.py:338-344` calls `litellm.completion_cost(...)` directly and puts the result in `kwargs["response_cost"]`, bypassing `logging_obj.response_cost_calculator(...)`. Consequently, `logging_obj.set_cost_breakdown(...)` is never called. The OTel callback (`litellm/integrations/opentelemetry.py:2535-2543`) reads only `standard_logging_payload["cost_breakdown"]`, zeroing out every `gen_ai.cost.*` attribute.
- **Scope**: Affects only Gemini **native streaming** calls whose downstream cost reporting relies on LiteLLM's exported OTel spans. Users relying on LiteLLM's built-in dashboard or `LiteLLM_SpendLogs` are unaffected.

### Finding #2: Default `google-genai` 3.x client gets `405 Method Not Allowed` against LiteLLM Proxy (measured)
- **Behavior**: Using latest `google-genai==3.6.1` with standard `HttpOptions(base_url="http://127.0.0.1:41000")`, `generate_content` sends `POST /v1/models/gemini-2.5-pro:generateContent` by default. LiteLLM Proxy returns:
  ```text
  google.genai.errors.ClientError: 405 None. {'detail': 'Method Not Allowed'}
  ```
- **Cause (measured + source verified)**: `litellm/proxy/google_endpoints/endpoints.py:195-263` registers only `/v1beta/models/{model_name:path}:generateContent` and `/models/{model_name:path}:generateContent` (plus `:streamGenerateContent`), omitting `/v1/models/...`. Calls succeed only when `api_version="v1beta"` is explicitly set.

### Finding #3: LiteLLM OTel spans omit standard cache and reasoning token fields; even with `gen_ai_latest_experimental`, three defects remain (measured)
- **Default mode (`callbacks: ["otel"]`)**:
  1. `litellm_request` spans emit **only** `input_tokens`, `output_tokens`, and `total_tokens` under `gen_ai.usage.*`, emitting **none** of `gen_ai.usage.cache_read.input_tokens`, `gen_ai.usage.cache_write.input_tokens`, or `gen_ai.usage.reasoning.output_tokens`. Cache and reasoning counts appear only inside the Python `repr` string `metadata.usage_object` (single quotes + `None`, not valid JSON).
  2. On all native endpoints outside `/v1/chat/completions` (Anthropic `/v1/messages`, OpenAI `/v1/responses`, Gemini `/v1beta/models/...`), `gen_ai.system` is empty `""`, and child span `raw_gen_ai_request` emits bogus prefix keys like `llm.None.id`, `llm.None.usage`, and `llm.None.model`.
  3. Custom cost attributes overlap: `gen_ai.cost.input_cost` already includes `gen_ai.cost.cache_creation_cost` and `gen_ai.cost.cache_read_cost`, and `gen_ai.cost.output_cost` already includes `gen_ai.cost.reasoning_cost`. Any downstream that sums `gen_ai.cost.*` will double-bill (inferred from measured values, e.g., under `cache_write`: `input_cost=0.007236`, `cache_creation_cost=0.007125`, `output_cost=0.001665`, `total_cost=0.008901`).
- **With `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental` (measured)**:
  - Span names switch to `chat <model>` (`SPAN_KIND_CLIENT`) and `raw_gen_ai_request` disappears, but clear defects remain:
    1. **OpenAI cache read dropped**: `openai/chat/cached` and `openai/responses/cached` compute `gen_ai.cost.cache_read_cost: 0.00024` yet **omit `gen_ai.usage.cache_read.input_tokens`** (`litellm/integrations/opentelemetry_utils/gen_ai_semconv.py:203-206` reads only top-level `usage.get("cache_read_input_tokens")`, ignoring OpenAI's `prompt_tokens_details.cached_tokens`). Anthropic and Gemini have top-level keys, so they do emit `gen_ai.usage.cache_read.input_tokens`.
    2. **Non-standard Anthropic cache-write key**: emits `gen_ai.usage.cache_creation.input_tokens: 1900` instead of OTel GenAI standard `gen_ai.usage.cache_write.input_tokens` (same issue as tracecheck Finding #3), with no 5m/1h TTL split.
    3. **No reasoning token field on any provider**: Anthropic thinking, OpenAI reasoning, and Gemini thinking all **omit `gen_ai.usage.reasoning.output_tokens`** (emitting `gen_ai.cost.reasoning_cost` only).
    4. Native endpoints (`/v1/messages`, `/v1/responses`, `/v1beta/models/...`) still emit an empty string `""` for `gen_ai.provider.name`.

### Finding #4: Deployment configuration caveat — enabling both client instrumentation and gateway OTel callbacks to the same backend produces 2×–3× duplicate usage spans in one collector (span counts measured; backend cost impact inferred)
- **Note**: This is a deployment configuration overlap, not a LiteLLM bug.
- **Behavior (measured)**: When both the client and LiteLLM Proxy export traces to the same OTLP collector:
  - Anthropic + OpenLLMetry: the client already emits native Anthropic SDK + OpenLLMetry spans, and LiteLLM inherits the SDK's `traceparent`, putting **3 full-usage spans in the same trace (3.0×)** (6/6 scenarios shared `trace_id`).
  - Anthropic + OpenInference: 1 client + 1 LiteLLM span, 6/6 sharing `trace_id`, **2.0× in the same trace**.
  - OpenAI + OpenLLMetry: 3/3 non-empty cases share `trace_id`, **2.0× in the same trace**. OpenAI + OpenInference do not share `trace_id` (0/3), yet project-level totals are still **2.0×**.
- **Backend cost impact (inferred, no backend connected here)**: Whether double-billing occurs depends on whether the downstream backend deduplicates parent-child spans in a trace. Wave 1 measured **MLflow** deduplicating nested parent-child spans at the trace level, whereas **Phoenix and Langfuse** do not (see README #20), which would double or triple both per-trace and project totals there.

### Finding #5: On OpenAI streams without `include_usage`, LiteLLM bills accurately on the proxy but strips usage from the client (measured; sound design with split visibility)
- **Behavior**: When a client sends `stream=True` to `/v1/chat/completions` **without** `stream_options={"include_usage": true}`:
  - Upstream `mock_openai` receives `stream_options: {"include_usage": true}` (auto-injected by LiteLLM).
  - LiteLLM's Postgres `LiteLLM_SpendLogs` and OTel spans record exact tokens and cost (`cached`: 2006/300/`$0.0033475`; `reasoning`: 120/900/`$0.009150`, 1.000×).
  - The SSE stream returned to the client contains no usage chunk (`stream_usages: []`), so client OpenLLMetry / OpenInference instrumentation still records 0 usage spans (`$0`). This avoids breaking older clients that do not expect a trailing usage chunk, but creates a reporting split: gateway bills show real numbers while client trace dashboards show `$0`.

### Finding #6: Installing `prisma` per docs (or `litellm[extra-proxy]`) resolves `prisma==0.15.0`, while source still does `import prisma.builder` (source + wheel verified; startup crash measured here)
- **Behavior**: `litellm[proxy]` itself **does not depend on** `prisma`; `prisma>=0.11.0,<1.0` is declared in `extra-proxy` (package `METADATA`, line 37). Installing `prisma` per docs or installing `litellm[extra-proxy]` resolves `prisma==0.15.0` (whose wheel renamed the module to `prisma/_builder.py` and removed `prisma.builder`), while `litellm/proxy/db/prisma_engine.py:71` still executes `from prisma.builder import dumps`. Starting the proxy locally with `DATABASE_URL` crashes immediately at DB initialization:
  ```text
  File ".../litellm/proxy/db/prisma_engine.py", line 71, in initialize_query_engine
      from prisma.builder import dumps
  ModuleNotFoundError: No module named 'prisma.builder'
  ERROR:    Application startup failed. Exiting.
  ```
- **Workaround and caveat**: Pinning `prisma==0.11.0` and re-running `prisma generate` starts cleanly. Note: we did not inspect which `prisma` version is pinned inside the official Docker image, so this should not be extrapolated to say the official Docker image crashes with a database.

### Finding #7: `forward_client_headers_to_llm_api: true` does not work on Gemini native `/v1beta` endpoints (measured)
- **Behavior**: With `general_settings.forward_client_headers_to_llm_api: true`, Anthropic `/v1/messages`, OpenAI `/v1/chat/completions`, OpenAI `/v1/responses`, and Gemini via `/v1/chat/completions` all forward custom header `x-tracecheck-scenario` verbatim to the upstream mock. On Gemini native `/v1beta/models/...:generateContent` and `:streamGenerateContent` (`agenerate_content` / `agenerate_content_stream`), the upstream receives `header_scenario: null`.

### Appendix Note (Edge Case, Excluded from Headline Findings): `SpendLogs` primary-key collision silently drops records only when upstream reuses response IDs (which our mock does) (measured)
- **Context and behavior**: This repo's `mock_gemini.py` returns a fixed `"responseId": "mock-resp"`, whereas real Gemini and Anthropic APIs return globally unique response IDs. Sending two consecutive `gemini-2.5-pro` calls to the mock produces **2** LiteLLM OTel `litellm_request` spans, but Postgres `"LiteLLM_SpendLogs"` (`schema.prisma` defines `request_id String @id`) inserts only **1** row; the second is silently dropped on primary-key conflict without prominent warnings.
- **Scope (inferred)**: Triggered by the mock's fixed ID. Does not apply to mainstream official APIs; it is only an edge-case risk when fronting self-hosted inference servers or custom compatible gateways that fail to emit unique response IDs.

### Bright Spots (measured)
- **Very high accuracy in the `SpendLogs` billing engine**: Across all 35 successful requests (covering Anthropic 5m cache write, 1h cache write at 2×, mixed 5m+1h tiered writes, streaming `output_only` and `cumulative`, streaming 1h cache write, extended thinking; OpenAI inclusive cache, inclusive reasoning, streaming without `include_usage`, Responses API; Gemini cache and additive thinking `candidates + thoughts = 900`), Postgres `"LiteLLM_SpendLogs"` and `/spend/logs` match truth tokens and USD cost **35 / 35 at exactly 1.000×**.
- **Full upstream usage preserved on passthrough**: Responses returned to clients via `/v1/messages` retain `cache_creation.ephemeral_1h_input_tokens` / `ephemeral_5m_input_tokens` and `output_tokens_details.thinking_tokens` without proxy truncation.

---

## 4. Limits of the Test

1. **Mock upstreams and single worker**: All traffic hit local repo mocks (no real API calls), and LiteLLM Proxy ran single-process (`--num_workers 1`). Multi-worker concurrency and Redis distributed spend aggregation were not tested.
2. **Mid-stream disconnects and oversized payloads not tested**: Gateway tests focused on protocol-required token/cost billing accuracy and OTel span fields, not client stream cancellation, upstream disconnects (tracecheck Finding #9), or >4 MiB OTLP exports (Finding #10).
3. **Downstream OTel backend re-billing not tested live**: This report inspects raw OTLP span attributes emitted by LiteLLM ([otlp_receiver.py](otlp_receiver.py)) without forwarding them into Phoenix or Langfuse to observe secondary re-parsing and billing (related risks in Findings #3 and #4 are labeled inferred).
4. **Test-side fallback for Gemini native `/v1beta` scenario switching**: Because of Finding #7 (`/v1beta` drops `x-tracecheck-scenario`), once non-forwarding was confirmed, the test wrapper switched `cached`/`thinking` responses via a control file without modifying repo `mock_gemini.py`.

---

## 5. Reproducible Scripts and Configs

All files needed to reproduce are in this directory:
- [config.yaml](config.yaml): LiteLLM Proxy model routing, OTel callback, and Postgres config
- [otlp_receiver.py](otlp_receiver.py): local OTLP/HTTP protobuf/JSON span capture server
- [start_backends.py](start_backends.py): launches all three mocks (41001–41003) and the OTLP receiver (41018)
- [run_tests.py](run_tests.py) & [run_db_exact.py](run_db_exact.py): 36 gateway scenarios + duplicate `request_id` check (including 10s SpendUpdateQueue exact DB flush alignment)
- [run_instrumentors.py](run_instrumentors.py): `openllmetry` / `openinference` client instrumentation comparison through LiteLLM Proxy
- [test_semconv_optin.py](test_semconv_optin.py): OTel attribute verification under `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental`
