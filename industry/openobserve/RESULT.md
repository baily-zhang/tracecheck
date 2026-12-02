English | [中文](RESULT.zh-CN.md)

# OpenObserve Test Report (tracecheck Industry Benchmark)

> **Revision note**: On 2026-12-01, per `industry/REVIEW-wave2.md` Section 3, revised the ground-truth cost and multiplier for `chat_stream_no_usage/cached` in Table 2.1, the B3 root-cause wording and Anthropic SDK native impact in Finding 1, the estimation accuracy caveat and mock distinction in Finding 4, and the sample size note in Finding 8.

## 1. Service, Versions, and Setup

- **Service**: OpenObserve (open-source single-container edition, with built-in LLM observability and automatic cost calculation)
- **Image**: `openobserve/openobserve:v1.2.0` (latest stable release, published 2026-11-24, digest `sha256:896361d533cac56ef346d940b1ddd6664e04d5f9606bd80b4a2e28069a33020e`)
- **Server version info** (`/api/default/config`): `version=v1.2.0`, `commit_hash=511456cd4a3169fc131b18ff3d8f59206df0ec5a`, `build_date=2026-11-24T11:51:27Z`, `build_type=opensource`
- **Runtime config** (all default ingest parameters; no size limits or parser flags modified):
  ```bash
  docker volume create ind-openobserve-data
  docker run -d --name ind-openobserve-main \
    -p 127.0.0.1:42080:5080 \
    -p 127.0.0.1:42081:5081 \
    -v ind-openobserve-data:/data \
    -e ZO_ROOT_USER_EMAIL=root@example.com \
    -e ZO_ROOT_USER_PASSWORD='Complexpass#123' \
    openobserve/openobserve:v1.2.0
  ```
- **OTLP ingestion**:
  - HTTP: `POST http://127.0.0.1:42080/api/default/v1/traces`, Basic Auth + `stream-name` header to separate experiments.
  - gRPC: `127.0.0.1:42081` (insecure), lowercase gRPC metadata `authorization`, `organization=default`, `stream-name`.
- **Client package versions** (`uv run --no-project`):
  - SDKs: `anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1`
  - OTel: `opentelemetry-sdk==1.45.2`, `opentelemetry-exporter-otlp-proto-http==1.45.2`, `opentelemetry-exporter-otlp-proto-grpc==1.45.2`
  - OpenLLMetry: `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`, `opentelemetry-instrumentation-google-generativeai==0.63.1`
  - OpenInference: `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7`
- **Built-in pricing table check** (`/api/default/llm/models` and `/api/default/llm/models/test`):
  - Auto-synced 181 built-in model prices at startup (log `[model_pricing_sync] sync complete: created=11, updated=171, disabled=0`); all pricing entries contain only 4 pricing keys: `input`, `output`, `cache_read_input_tokens`, `cache_creation_input_tokens`.
  - All three test models matched exactly (`match_kind: "exact"`), default tier unit prices (per 1M tokens):
    - `claude-sonnet-4-5`: input $3.00, cache write $3.75 (5m tier only, no 1h tier $6.00), cache read $0.30, output $15.00
    - `gpt-5`: input $1.25, cache read $0.125, output $10.00
    - `gemini-2.5-pro` (<200k): input $1.25, cache read $0.125, output $10.00
- **Reproduction scripts and raw data** (all under `industry/openobserve/`):
  - `run_scenarios.py` → `raw_scenarios.json`
  - `run_payload_limits.py` → `raw_payload_limits.json`
  - `run_controls.py` → `raw_controls.json`

---

## 2. Scenario Summary (Scenario × Instrumentation → Stored Spans, Tokens, Cost vs Ground Truth)

> Note: On ingest, OpenObserve replaces `.` with `_` in OTel attributes and auto-normalizes numeric columns `gen_ai_usage_input_tokens`, `gen_ai_usage_output_tokens`, `gen_ai_usage_cache_read_input_tokens`, `gen_ai_usage_cache_creation_input_tokens`, `gen_ai_usage_total_tokens`, and cost column `gen_ai_usage_cost` (also aggregated directly in `/api/default/{stream}/traces/latest`). The table below compares sums across all spans OpenObserve stored for a single call against ground truth (all **measured** unless noted otherwise).

### 2.1 LLM Scenarios (Anthropic / OpenAI / Gemini)

| Provider / Scenario | Instrumentation Stack | Stored / Sent Spans | Stored Tokens (in / cr / cw / out / total) | Reasoning Field (Raw String) | OpenObserve Cost | Ground-Truth Cost | Multiplier & Verdict |
|---|---|---:|---|---|---:|---:|---|
| Anthropic `create/cache_write` | `openllmetry` | 2 / 2 (duplicate) | 3874 / 0 / **1900** / 222 / 4096 (truth 1937/0/1900/111/2048) | None | $0.016377 | $0.008901 | ❌ **1.840×** (2 duplicate spans + SDK span misses `cache_write`: 1.000× + 0.840×) |
| Anthropic `create/cache_write` | `openinference` | 1 / 1 | 1937 / 0 / 1900 / 111 / 2048 | None | $0.008901 | $0.008901 | ✅ **1.000×** |
| Anthropic `create/cache_write` | `none` (SDK native only) | 1 / 1 | 1937 / 0 / **0** (`cache_write` string `"1900"` not counted) / 111 / 2048 | None | $0.007476 | $0.008901 | ❌ **0.840×** (ignores OTel spec field `gen_ai.usage.cache_write.input_tokens`) |
| Anthropic `create/cache_read` | `openllmetry` | 2 / 2 (duplicate) | 3908 / 3800 / **13** / 246 / 4154 (truth 1954/1900/13/123/2077) | None | $0.005164 | $0.002587 | ❌ **1.996×** (2 duplicates + SDK span misses 13 `cache_write`) |
| Anthropic `create/cache_read` | `openinference` | 1 / 1 | 1954 / 1900 / 13 / 123 / 2077 | None | $0.002587 | $0.002587 | ✅ **1.000×** |
| Anthropic `create/cache_read` | `none` (SDK native only) | 1 / 1 | 1954 / 1900 / **0** (string `"13"` not counted) / 123 / 2077 | None | $0.002577 | $0.002587 | ❌ **0.996×** (13 cache write tokens billed as base input) |
| Anthropic `create_stream/cumulative` | `openllmetry` | 2 / 2 (duplicate) | 3908 / 3800 / **13** / **247** (124+123) / 4155 | None | $0.005179 | $0.002587 | ❌ **2.002×** (duplicate + OpenLLMetry streaming output +1 + SDK misses 13 `cache_write`) |
| Anthropic `create_stream/cumulative` | `openinference` | 1 / 1 | 1954 / 1900 / 13 / 123 / 2077 | None | $0.002587 | $0.002587 | ✅ **1.000×** |
| Anthropic `create/thinking` | `openllmetry` | 2 / 2 (duplicate) | 58 / 0 / 0 / 1600 / 1658 (truth 29/0/0/800/829) | SDK: `gen_ai_usage_reasoning_output_tokens="650"`; OLLM: None | $0.024174 | $0.012087 | ❌ **2.000×** (double counting) |
| Anthropic `create/thinking` | `openinference` | 1 / 1 | 29 / 0 / 0 / 800 / 829 | `llm_token_count_completion_details_reasoning="650"` | $0.012087 | $0.012087 | ✅ **1.000×** (reasoning preserved verbatim as string) |
| Anthropic `create/cache_write_1h` | `openllmetry` | 2 / 2 (duplicate) | 3874 / 0 / **1900** / 222 / 4096 | SDK private `ephemeral_1h="1900"` ignored | $0.016377 | $0.013176 | ❌ **1.243×** (OLLM 0.676× at 5m + SDK 0.567× at base input) |
| Anthropic `create/cache_write_1h` | `openinference` | 1 / 1 | 1937 / 0 / 1900 / 111 / 2048 | None | $0.008901 | $0.013176 | ❌ **0.676×** (1h cache billed at 5m rate $3.75/M instead of $6/M) |
| Anthropic `create/cache_write_1h` | `none` (SDK native only) | 1 / 1 | 1937 / 0 / **0** / 111 / 2048 | `anthropic_usage_cache_creation_ephemeral_1h_input_tokens="1900"` (not priced) | $0.007476 | $0.013176 | ❌ **0.567×** (ignores both `cache_write` and private 1h field; all billed as base input) |
| Anthropic `create/cache_write_mixed` | `openinference` | 1 / 1 | 1937 / 0 / 1900 / 111 / 2048 | None | $0.008901 | $0.012276 | ❌ **0.725×** (400×5m + 1500×1h all billed at 5m rate) |
| OpenAI `chat/cached` | `openllmetry` | 1 / 1 | 2006 / 1920 / 0 / 300 / 2306 | None | $0.003348 | $0.003348 | ✅ **1.000×** (splits 86 uncached + 1920 cache read accurately) |
| OpenAI `chat/cached` | `openinference` | 1 / 1 | 2006 / 1920 / 0 / 300 / 2306 | `"0"` | $0.003348 | $0.003348 | ✅ **1.000×** |
| OpenAI `chat/reasoning` | `openllmetry` | 1 / 1 | 120 / 0 / 0 / 900 / 1020 | `gen_ai_usage_reasoning_tokens="640"` | $0.009150 | $0.009150 | ✅ **1.000×** (no double billing on reasoning) |
| OpenAI `chat/reasoning` | `openinference` | 1 / 1 | 120 / 0 / 0 / 900 / 1020 | `llm_token_count_completion_details_reasoning="640"` | $0.009150 | $0.009150 | ✅ **1.000×** |
| OpenAI `chat_stream_usage/reasoning` | `openllmetry` / `openinference` | 1 / 1 | 120 / 0 / 0 / 900 / 1020 | OLLM: None; OI: `"640"` | $0.009150 | $0.009150 | ✅ **1.000×** |
| OpenAI `responses/reasoning` | `openllmetry` / `openinference` | 1 / 1 | 120 / 0 / 0 / 900 / 1020 | OLLM: `"640"`; OI: `"640"` | $0.009150 | $0.009150 | ✅ **1.000×** |
| OpenAI `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | **1802 / 0 / 0 / 2 / 1804** (no API usage) | None | **$0.002273** | **$0.0033475** | ⚠️ **0.679×** (backend silently estimates input at full uncached rate, while mock reply body is only 2 tokens so output is low; no estimation flag) |
| OpenAI `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | **1802 / 0 / 0 / 2 / 1804** (no API usage) | None | **$0.002273** | **$0.0033475** | ⚠️ **0.679×** (backend silently estimates and bills, same as above) |
| Gemini `generate/thinking` | `openinference` | 1 / 1 | 120 / 0 / 0 / 900 / 1020 | `llm_token_count_completion_details_reasoning="640"` | $0.009150 | $0.009150 | ✅ **1.000×** |
| Gemini `generate/thinking` | `openllmetry` | 1 / 1 | 120 / 0 / 0 / 900 / 1020 | `gen_ai_usage_reasoning_tokens="640"` | $0.009150 | $0.009150 | ✅ **1.000×** |
| Gemini `generate/cached` | `openinference` / `openllmetry` | 1 / 1 | 2006 / 1920 / 0 / 300 / 2306 | None | $0.003348 | $0.003348 | ✅ **1.000×** |

### 2.2 Payloads and Default Ingest Size Limits (Default Config)

| Test Case | Protocol | Processor | Sent Spans / Size | Stored Spans | App-Side Error | Server Rejection Logs | Verdict |
|---|---|---|---|---:|---|---|---|
| `payload/text_8m` (OpenInference, single span ~16.0 MB) | HTTP | Simple / Batch | 3 (single span 16,018,295 B) | **3 / 3** | None | None | ✅ All stored; 8 MB text intact without truncation (and dual content merged into single 8,008,823 B) |
| `payload/text_8m` (OpenInference, single span ~16.0 MB) | gRPC | Simple / Batch | 3 (single span 16,018,295 B) | **3 / 3** | None | None | ✅ All stored (default limit 32 MiB > 16 MB) |
| `payload/text_8m` (OpenLLMetry, single span ~8.0 MB) | HTTP / gRPC | Batch | 6 (incl. SDK native spans) | **6 / 6** | None | None | ✅ All stored; 8,000,054 B intact without truncation |
| Batch `10 × 250 KiB` (OpenInference, ~4.89 MiB) | gRPC / HTTP | Batch | 10 (5,128,970 B) | **10 / 10** | None | None | ✅ All stored |
| Batch `10 × 250 KiB` (OpenLLMetry, ~2.45 MiB) | gRPC | Batch | 20 (2,564,780 B) | **20 / 20** | None | None | ✅ All stored |
| Batch `20 × 250 KiB` (OpenInference, ~9.78 MiB) | gRPC | Batch | 20 (10,257,940 B) | **20 / 20** | None | None | ✅ All stored |
| Batch `70 × 250 KiB` (OpenInference, ~34.3 MiB) | gRPC | Batch | 70 (wire 35,967,324 B) | **0 / 70** | `StatusCode.OUT_OF_RANGE: Error, decoded message length too large: found 35967324 bytes, the limit is: 33554432 bytes` | **0 lines** (completely silent) | ❌ Over 32 MiB: entire batch silently dropped |
| Exact boundary probe (gRPC `5081`) | gRPC | Single request | `33,554,432` B vs `33,554,433` B | Pass / Reject | `StatusCode.OUT_OF_RANGE: Error, decoded message length too large: found 33554433 bytes, the limit is: 33554432 bytes` | **0 lines** | **Exact default limit 32 MiB** (`33,554,432` B) |
| Exact boundary probe (HTTP `5080`) | HTTP | Single request | `209,715,200` B vs `209,715,201` B | Pass / Reject | `HTTP 413`: `Failed to buffer the request body: length limit exceeded` | Only `access_log` 413 line (no error/warn) | **Exact default limit 200 MiB** (`209,715,200` B) |

---

## 3. Main Findings

### Finding 1 (measured): OpenObserve ignores OTel GenAI spec `gen_ai.usage.cache_write.input_tokens` and does not bill legacy underscore names, causing Anthropic SDK native spans to undercount cache writes by 16%
- **Observation**: From the manual control matrix in `raw_controls.json` (all `claude-sonnet-4-5`, `input=1937`, `output=111`, `cache_write=1900`, ground truth **$0.008901**):
  - `B1_spec_cache_write` (sends OTel GenAI spec name `gen_ai.usage.cache_write.input_tokens=1900`) and standalone Anthropic SDK native tracing (`anthropic × none`): OpenObserve stores the field verbatim as string `gen_ai_usage_cache_write_input_tokens: "1900"`, does not populate numeric column `gen_ai_usage_cache_creation_input_tokens`, bills all 1900 cache write tokens as regular input ($3/M instead of $3.75/M), and computes **$0.007476 (0.840×)**. `/api/default/{stream}/traces/latest` shows `$0.007476` directly as well.
  - `B3_legacy_cache_creation_underscore` (sends legacy underscore name `gen_ai.usage.cache_creation_input_tokens=1900`): on ingest, the field is normalized into numeric column `gen_ai_usage_cache_creation_input_tokens: 1900`, yet cost is still computed as **$0.007476 (0.840×)** with no `gen_ai_usage_cost_cache_creation_input` emitted (root cause not checked in source).
  - `B2_ollm_cache_creation` (sends OpenLLMetry non-spec dotted name `gen_ai.usage.cache_creation.input_tokens=1900`) and `B6_openinference_cache_write` (sends OpenInference `llm.token_count.prompt_details.cache_write=1900`): both compute **$0.008901 (1.000×)** accurately.
- **Impact**: The exact opposite of main project Finding #3 (where spec-strict parsers miss OpenLLMetry)—on OpenObserve, following the latest OTel GenAI semantic conventions consistently misses the cache-write surcharge. Because Anthropic's official Python and TypeScript SDKs emit the spec name `cache_write`, using SDK native tracing alone (which is the deduplication approach recommended in README #1: keep `ANTHROPIC_OPEN_TELEMETRY` on, install no third-party instrumentor) consistently undercounts by 16% on OpenObserve.

### Finding 2 (measured): Anthropic SDK native span + OpenLLMetry double-counts without deduplication, producing 1.840× / 1.996× mixed errors due to Finding 1
- **Observation**: Under `anthropic × openllmetry`, each call creates 2 separate traces / 2 spans (`anthropic.chat` and `anthropic.messages.create`) in OpenObserve; OpenObserve neither deduplicates nor warns in `gen_ai/data_health`.
- **Numbers**: `create/cache_write` totals `$0.016377` (**1.840×** = OpenLLMetry 1.000× + SDK native 0.840×); `create/cache_read` is `$0.005164` (**1.996×**); `create_stream/cumulative` is `$0.005179` (**2.002×**, plus OpenLLMetry streaming output +1); `create/thinking` is `$0.024174` (**2.000×**).

### Finding 3 (measured): No Anthropic 1-hour cache write (2×) pricing, and private SDK TTL fields are ignored
- **Observation**: OpenObserve's 181 built-in model price entries have no TTL-specific keys (only a single `cache_creation_input_tokens` rate: $3.75/M for 5m on `claude-sonnet-4-5`).
- **Numbers**:
  - Under OpenInference, `create/cache_write_1h` calculates `$0.008901` vs ground truth `$0.013176` (**0.676×**); `create/cache_write_mixed` calculates `$0.008901` vs `$0.012276` (**0.725×**).
  - Even when spans carry `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900` (Anthropic SDK native spans and controls `B4`/`B5`), OpenObserve keeps the attribute as a string and ignores it for billing: `B5` (with `cache_creation`) still bills 5m at `$0.008901` (0.676×), and SDK native spans (`B4` and `none` stack) combine with Finding 1 to drop to `$0.007476` (**0.567×**).

### Finding 4 (measured): Backend silently estimates tokens and bills spans with missing (or even explicit zero) usage with no estimation flag; explicit zeros produce self-contradictory fields
- **Observation**: In `openai` `chat_stream_no_usage/cached` (without `include_usage`, so neither API nor instrumentation reports tokens), under both OpenLLMetry and OpenInference, OpenObserve automatically estimates from `gen_ai_input_messages` / `gen_ai_output_messages` on ingest, writing `gen_ai_usage_input_tokens: 1802`, `gen_ai_usage_output_tokens: 2`, `gen_ai_usage_total_tokens: 1804` (exact match with measured `tiktoken` `o200k_base`) and billing directly at the `gpt-5` uncached rate as `gen_ai_usage_cost: 0.0022725`.
- **Key risks**:
  1. **Estimation accuracy and mock vs real traffic distinction**: OpenObserve uses a real `o200k_base` tokenizer on the prompt text (1802 matches tiktoken exactly, measured), far more accurate than OpenLIT's "chars ÷ 2" (README #19, overestimates 2.42×); the issue is **having no estimation flag and being blind to cache hits**, not wild numbers. Total cost shows `0.679×` here (`$0.0022725` vs ground truth `$0.0033475`) because the mock reply text is only `"mock reply"` (2 tokens), while the 300 claimed output tokens do not exist in the body; under **real traffic (inferred)**, estimated output tokens will be close to actual, whereas all input is billed at the full uncached rate, so cache-hit calls will be **overcounted**.
  2. **Zero flags**: inspecting all 41 stored span fields shows **no field marking tokens/cost as backend-estimated** (`flags=1` is just W3C trace flags); dashboards cannot separate real API billing from backend estimates.
  3. **Cross-provider trigger**: control `C3_anth_no_usage_with_content` confirms Anthropic spans without usage also trigger estimation (`1802 / 2 / 1804`, `$0.005436`); control `C2_oai_no_usage_no_content` confirms disabling content capture prevents estimation, writing `0 / 0 / 0` and `gen_ai_usage_cost: -0.0` (IEEE 754 negative zero).
  4. **Explicit-zero self-contradiction bug (`C4_oai_zero_usage_with_content`)**: when a span explicitly carries `gen_ai.usage.input_tokens=0, gen_ai.usage.output_tokens=0` along with message bodies, OpenObserve keeps `gen_ai_usage_input_tokens: 0` and `gen_ai_usage_output_tokens: 0`, yet still fills `gen_ai_usage_total_tokens: 1804`, `gen_ai_usage_cost_input: 0.0022525`, `gen_ai_usage_cost_output: 2e-05`, and `gen_ai_usage_cost: 0.0022725` from estimates, making a single span contradict itself with `input + output (0) ≠ total (1804)` and non-zero cost for 0 tokens.

### Finding 5 (measured): OpenAI / Gemini pricing and modality sub-counts are handled accurately (1.000×), but reasoning tokens are not normalized into a unified numeric field
- **Positives**:
  - OpenAI (`chat/cached`, `chat/reasoning`, `chat_stream_usage/reasoning`, `responses/reasoning`) and Gemini (`generate/cached`, `generate/thinking`) all achieve exact **1.000×** cost under both OpenLLMetry and OpenInference.
  - Unlike Langfuse, OpenObserve does not blindly bill or sum unrecognized `gen_ai.usage.*` fields into total: OpenLLMetry's non-spec `gen_ai.usage.reasoning_tokens` does not cause double billing (immune to main Finding #14); control `B7_modality_subcounts` confirms OTel modality sub-counts (`gen_ai.usage.text.input_tokens`, etc.) are stored verbatim as strings without polluting `gen_ai_usage_total_tokens` (stays 2306) or cost (`$0.0033475`, immune to main Finding #16).
- **Gap**: OpenObserve normalizes only the 5 core token columns as numeric and **does not normalize reasoning tokens**—different sources land in different string columns (Anthropic SDK: `gen_ai_usage_reasoning_output_tokens="650"`; OpenLLMetry: `gen_ai_usage_reasoning_tokens="640"`; OpenInference: `llm_token_count_completion_details_reasoning="650"`/`"640"`), requiring manual multi-column `COALESCE` and type casting for cross-stack reasoning analysis.

### Finding 6 (measured): On exclusive `input_tokens` (OpenLIT Finding #18 semantics), clamping prevents negative cost but undercounts and flips cache savings negative
- **Observation**: Control `B8_openlit_exclusive_input` (`claude-sonnet-4-5`, `input_tokens=41`, `cache_read=1900`, `cache_creation=13`, `output=123`, true cost `$0.00258675`): OpenObserve applies OTel inclusive subtraction `input - cache_read - cache_creation` and clamps uncached input to `0` (avoiding negative cost), but drops the cost of the 41 uncached input tokens (`$0.000123`), computing total cost as **$0.00246375 (0.952×)**, logging `gen_ai_usage_total_tokens` as `164` (actual 2077), and miscalculating `gen_ai_usage_cost_estimated_without_cache` from 41 as `$0.001968`, which turns `gen_ai_usage_cost_net_cache_impact` negative at **`-0.00049575`** (reporting large cache savings as a loss).

### Finding 7 (measured): Default ingest limits are far higher than OTel Collector / Phoenix (gRPC 32 MiB / HTTP 200 MiB) with no attribute truncation and automatic dedup of OpenInference's dual content, but exceeding gRPC still silently drops the batch
- **Exact default limits**:
  - **OTLP/gRPC (`5081`)**: exactly **32 MiB (`33,554,432` bytes)**. One byte over (`33,554,433` B) is rejected with exact client error: `StatusCode.OUT_OF_RANGE`, `Error, decoded message length too large: found 33554433 bytes, the limit is: 33554432 bytes`.
  - **OTLP/HTTP (`5080`)**: exactly **200 MiB (`209,715,200` bytes)**. One byte over (`209,715,201` B) is rejected with `HTTP 413` and exact response body: `Failed to buffer the request body: length limit exceeded`.
- **Standard large payloads and batches pass**: `payload/text_8m` (OpenInference 16.0 MB span, OpenLLMetry 8.0 MB span), `10 × 250 KiB`, and `20 × 250 KiB` (~9.78 MiB) ingest **100%** over both HTTP and gRPC with zero truncation of the 8 MB text; moreover, OpenObserve merges OpenInference's redundant `input.value` and `llm.input_messages.*` into a single `gen_ai_input_messages` (`8,008,823` B), eliminating OpenInference's 2× content amplification in storage.
- **Silent batch loss above 32 MiB**: `70 × 250 KiB` (OpenInference + default `BatchSpanProcessor` over gRPC, wire size `35,967,324` B) hits `StatusCode.OUT_OF_RANGE`, retries once, and gives up with **0 / 70 stored**; OpenObserve logs **no error/warn lines** at default log level for gRPC rejections (silent to operators, like OTel Collector Finding #21).

### Finding 8 (measured): Built-in LLM health and unpriced-model checks work; no cold-start pricing race observed in this startup
- In this single-container startup, 181 built-in model prices synced within 4 seconds, with none of Langfuse Finding #5's first-boot all-$0 issue (sample size 1).
- `/api/default/llm/models/unpriced` and `/api/default/gen_ai/data_health` accurately reported 0 unpriced models and 0 zero-duration spans across all test streams (`missing_agent_identity` and `missing_session_id` reported `warning` because tests did not inject agent/session attributes).

---

## 4. Limits of the Test

1. **No direct OpenLIT instrumentation**: per protocol, no downgraded/override venv was built for OpenLIT; only synthetic span `B8_openlit_exclusive_input` was used to test OpenObserve's handling of exclusive `input_tokens`.
2. **LangChain / LangGraph frameworks and aborted async streams not tested**: covered the minimal scenarios in `PROTOCOL.md` plus targeted controls; did not measure framework-layer sibling span stacking (expected not to deduplicate, matching Finding 2; **inferred**).
3. **UI rendering and cluster mode not tested**: all verification used OpenObserve HTTP APIs (`_search`, `traces/latest`, `gen_ai/data_health`, `llm/models/*`); did not inspect browser charts or multi-node distributed deployments.
4. **Single run and local synthetic traffic**: all traffic came from local mock APIs with no live model calls; under gRPC compression (gzip), the 32 MiB limit checks decompressed length (the error explicitly says `decoded message length too large`, so gzip is **inferred** not to bypass it; not separately tested with gzip).
5. **Model scope**: only `claude-sonnet-4-5`, `gpt-5`, and `gemini-2.5-pro` were sent (all exact hits in the built-in pricing table); did not cover other models, custom pricing rules, 200k+ long-context tiered pricing, or `service_tier` (Fast/Flex/Priority) tiers.
