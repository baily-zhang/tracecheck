English | [中文](RESULT.zh-CN.md)

# Opik (Comet Self-Hosted) Test Report

Test date: 2026-12-01. Every conclusion is labeled **measured** or **inferred**.
> **Revision note**: On 2026-12-01, revised per Section 2 of `industry/REVIEW-wave3.md`: promoted "installing `opik` downgrades `openai` to 2.x via `litellm<1.106`" to a numbered finding, tightened the HTTP large-payload phrasing from "no 20 MiB limit" to "at least 22 MiB passes", clarified the custom `base_url` trigger condition for `track_openai`, and added a cross-comparison with OpenObserve.

## 1. Service, Versions, and Setup

- **Service**: Comet Opik (open-source self-hosted), version **2.3.9** (latest stable release at test time, released 2026-11-30).
- **Deployment**: Based on upstream `comet-ml/opik` 2.3.9 official `deployment/docker-compose/docker-compose.yaml`, stripping non-tracing/non-billing services (`python-backend`, `demo-data-generator`, `guardrails-backend`, `jaeger`, `otel-collector`) while keeping the full backend ingest chain (`mysql`, `redis`, `zookeeper`, `clickhouse`, `minio`, `opik-backend`, `opik-frontend` nginx reverse proxy).
  - Host ports bound strictly to dedicated range: `127.0.0.1:44200` (frontend nginx → proxies `/api/*` to `backend:8080`), `127.0.0.1:44201` (direct backend). Mock servers use `44211–44213`, `44221–44223`, `44231–44232`.
  - Anonymous usage reporting disabled (`OPIK_USAGE_REPORT_ENABLED=false`). All other backend settings kept at official defaults (including `ATTACHMENTS_STRIP_MIN_SIZE=256000`, `JACKSON_MAX_STRING_LENGTH=104857600`, nginx `client_max_body_size 2G`).
- **Exact images and digests**:
  - `ghcr.io/comet-ml/opik/opik-backend:2.3.9` (`sha256:f55d23e54318026d5a8bb231480544d67fa4f091709d9de67f3c4f586a15c2fd`)
  - `ghcr.io/comet-ml/opik/opik-frontend:2.3.9` (`sha256:222e7ca24491f5c4c784e3b792617017a18bc0c3e12be1601692d99bea0bfedc`)
  - Infrastructure: `clickhouse/clickhouse-server:26.3.62.3-alpine`, `mysql:8.4.2`, `redis:7.2.4-alpine3.19`, `zookeeper:3.9.7`, `docker.io/cloudpirates/image-minio:RELEASE.2025-10-15T17-29-55Z-hardened`, `alpine:latest`.
- **Measured memory usage** (steady-state `docker stats`, excluding `python-backend`): **~4.08 GiB** total (ClickHouse 1.75 GiB, opik-backend 1.41 GiB, MySQL 537 MiB, ZooKeeper 261 MiB, MinIO 96 MiB, frontend 29 MiB, Redis 8.6 MiB).
- **Exact client and instrumentation versions**:
  - OTLP path (`test_otel.py`): `anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1`, `opentelemetry-sdk==1.45.2`, `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`, `opentelemetry-instrumentation-google-generativeai==0.63.1`, `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7`.
  - Opik native Python SDK path (`test_native_sdk.py`): `opik==2.3.9`, `anthropic==2.15.0`, `openai==2.54.0` (version resolved by `uv` alongside `opik==2.3.9`, because `opik` depends on `litellm<1.106` on Python ≥ 3.11 and `litellm` requires `openai>=2.20.0,<3.0.0`; see Finding 7), `google-genai==3.6.1`.
- **OTLP ingest endpoint and query APIs**:
  - OTLP/HTTP: `POST http://127.0.0.1:44200/api/v1/private/otel/v1/traces` (supports `application/x-protobuf` and `application/json`; `projectName=<project>` header sets project; **no OTLP/gRPC receiver**, see Finding #6).
  - Readback APIs: `GET /api/v1/private/spans?project_name=...`, `GET /api/v1/private/traces?project_name=...`.
- **Opik built-in price table (verified from `model_prices_and_context_window.json`)**:
  - `claude-sonnet-4-5` (`anthropic`): input `$3/M`, 5m cache write `$3.75/M`, 1h cache write `$6/M`, cache read `$0.30/M`, output `$15/M`.
  - `gpt-5` (`openai`): input `$1.25/M`, cache read `$0.125/M`, output (incl. reasoning) `$10/M`.
  - `gemini-2.5-pro` (`gemini` / `vertex_ai-language-models`, ≤200k tier): input `$1.25/M`, cache read `$0.125/M`, output (incl. thinking) `$10/M`.
- **Reproduce commands** (run from repo root; all configs and scripts are in `industry/opik/`):
  ```bash
  docker compose -f industry/opik/docker-compose.yml up -d
  python3 industry/opik/test_otel.py
  python3 industry/opik/test_native_sdk.py
  python3 industry/opik/test_payload_and_extras.py
  docker compose -f industry/opik/docker-compose.yml down -v
  ```

---

## 2. Test Results Summary Tables

> Note: Over OTLP, `span.total_estimated_cost` and `trace.total_estimated_cost` match identically on every single-span call. "Opik Cost" below sums all stored spans for that case; `$0.0000000` indicates `total_estimated_cost` was absent (`null`). Raw JSON outputs are in [raw_otel.json](raw_otel.json), [raw_native_sdk.json](raw_native_sdk.json), and [raw_extras.json](raw_extras.json).

### 2.1 OTLP/HTTP Ingest — Anthropic (`claude-sonnet-4-5`)

| Scenario | Stack | Sent / Stored Spans | Stored `provider` | Key Token Fields Stored by Opik (Total / Per Span) | Opik Cost | Truth Cost | Ratio | Verdict |
|---|---|---|---|---|---|---|---|---|
| `create/cache_write` | `openllmetry` (default) | 2 / 2 (2 traces) | `anthropic` | SDK: `prompt=1937, cache_write.input=1900, out=111`; OLM: `prompt=1937, cache_creation.input=1900, out=111` | `$0.0163770` | `$0.0089010` | **1.840×** | ❌ Dual spans + SDK standard key ignored |
| `create/cache_read` | `openllmetry` (default) | 2 / 2 (2 traces) | `anthropic` | SDK: `prompt=1954, cache_read=1900, cache_write=13, out=123`; OLM: `cache_creation=13, out=123` | `$0.0051637` | `$0.0025868` | **1.996×** | ❌ Dual spans + SDK standard key ignored |
| `create_stream/cumulative` | `openllmetry` (default) | 2 / 2 (2 traces) | `anthropic` | Same as above; OLM span `completion=124` (+1) | `$0.0051787` | `$0.0025868` | **2.002×** | ❌ Dual spans + streaming +1 |
| `create/thinking` | `openllmetry` (default) | 2 / 2 (2 traces) | `anthropic` | SDK: `prompt=29, out=800, reasoning.output=650`; OLM: no reasoning | `$0.0241740` | `$0.0120870` | **2.000×** | ❌ Dual spans double cost |
| `create_stream/thinking` | `openllmetry` (default) | 2 / 2 (2 traces) | `anthropic` | Same as above; OLM span `completion=801` (+1) | `$0.0241890` | `$0.0120870` | **2.001×** | ❌ Dual spans + streaming +1 |
| `create/cache_write_1h` | `openllmetry` (default) | 2 / 2 (2 traces) | `anthropic` | Neither has 1h field (SDK 1h attribute lands in `input`) | `$0.0163770` | `$0.0131760` | **1.243×** | ❌ Dual spans + 1h underbilling combined |
| `create/cache_write_mixed` | `openllmetry` (default) | 2 / 2 (2 traces) | `anthropic` | Neither splits 5m/1h | `$0.0163770` | `$0.0122760` | **1.334×** | ❌ Dual spans + 1h underbilling combined |
| `create_stream/cache_write_1h` | `openllmetry` (default) | 2 / 2 (2 traces) | `anthropic` | Same as above + OLM streaming +1 | `$0.0163920` | `$0.0131760` | **1.244×** | ❌ Dual spans + 1h underbilling + streaming +1 |
| `create/cache_write` | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `anthropic` | `prompt=1937, cache_creation.input=1900, out=111` | `$0.0089010` | `$0.0089010` | **1.000×** | ✅ |
| `create/cache_read` | `openllmetry` (SDK off) | 1 / 1 | `anthropic` | `prompt=1954, cache_read=1900, cache_creation=13, out=123` | `$0.0025868` | `$0.0025868` | **1.000×** | ✅ |
| `create_stream/cumulative` | `openllmetry` (SDK off) | 1 / 1 | `anthropic` | `completion=124` (instrumentor #2 +1) | `$0.0026017` | `$0.0025868` | **1.006×** | ❌ Instrumentor overcounts 1 output token |
| `create/thinking` | `openllmetry` (SDK off) | 1 / 1 | `anthropic` | `prompt=29, completion=800` (no reasoning) | `$0.0120870` | `$0.0120870` | **1.000×** | ⚠️ Cost right, no reasoning split |
| `create/cache_write_1h` | `openllmetry` (SDK off) | 1 / 1 | `anthropic` | `cache_creation.input=1900` (no TTL) | `$0.0089010` | `$0.0131760` | **0.676×** | ❌ Billed at 5m rate (missing TTL) |
| `create/cache_write_mixed` | `openllmetry` (SDK off) | 1 / 1 | `anthropic` | `cache_creation.input=1900` (no TTL) | `$0.0089010` | `$0.0122760` | **0.725×** | ❌ Billed at 5m rate (missing TTL) |
| `create/cache_write` | `sdk_only` (Anthropic SDK native span only) | 1 / 1 | `anthropic` | `prompt=1937, cache_write.input=1900, out=111` | `$0.0074760` | `$0.0089010` | **0.840×** | ❌ Ignores standard `cache_write.input_tokens` |
| `create/cache_read` | `sdk_only` | 1 / 1 | `anthropic` | `prompt=1954, cache_read=1900, cache_write=13, out=123` | `$0.0025770` | `$0.0025868` | **0.996×** | ❌ Ignores 13 `cache_write` tokens |
| `create_stream/cumulative` | `sdk_only` | 1 / 1 | `anthropic` | Same as above | `$0.0025770` | `$0.0025868` | **0.996×** | ❌ Ignores 13 `cache_write` tokens |
| `create/thinking` | `sdk_only` | 1 / 1 | `anthropic` | `prompt=29, out=800, reasoning.output=650` | `$0.0120870` | `$0.0120870` | **1.000×** | ✅ |
| `create/cache_write_1h` | `sdk_only` | 1 / 1 | `anthropic` | `cache_write.input=1900` (`ephemeral_1h` lands in `input`) | `$0.0074760` | `$0.0131760` | **0.567×** | ❌ 1h write billed at base input `$3/M` |
| `create/cache_write_mixed` | `sdk_only` | 1 / 1 | `anthropic` | Same as above | `$0.0074760` | `$0.0122760` | **0.609×** | ❌ Both 5m and 1h writes billed at base input |
| **All 8 Anthropic scenarios** | `openinference` | 1 / 1 | `None` | `prompt`, `completion`, `prompt_details.cache_*`, `completion_details.reasoning` all stored | **`$0.0000000`** | `$0.0025868–$0.0131760` | **0.000×** | ❌ All unpriced (see Finding #1) |

### 2.2 OTLP/HTTP Ingest — OpenAI (`gpt-5`) and Gemini (`gemini-2.5-pro`)

| Provider | Scenario | Stack | Sent / Stored | `provider` | Key Token Fields Stored by Opik | Opik Cost | Truth Cost | Ratio | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| OpenAI | `chat/cached` | `openllmetry` | 1 / 1 | `openai` | `prompt=2006, cache_read.input=1920, out=300, total=2306` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ |
| OpenAI | `chat/reasoning` | `openllmetry` | 1 / 1 | `openai` | `prompt=120, out=900, reasoning_tokens=640, total=1020` | `$0.0091500` | `$0.0091500` | **1.000×** | ✅ (no Langfuse #14 double billing) |
| OpenAI | `chat_stream_usage/cached` | `openllmetry` | 1 / 1 | `openai` | `prompt=2006, cache_read.input=1920, out=300` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ |
| OpenAI | `chat_stream_usage/reasoning` | `openllmetry` | 1 / 1 | `openai` | `prompt=120, out=900` (instrumentor omits reasoning) | `$0.0091500` | `$0.0091500` | **1.000×** | ⚠️ Cost right, missing reasoning split |
| OpenAI | `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | `openai` | `null` (API returned no usage) | `$0.0000000` | `$0.0000000` | — | ⚪ No usage (same as README #13) |
| OpenAI | `responses/cached` & `responses_stream/cached` | `openllmetry` | 1 / 1 | `openai` | `prompt=2006, cache_read.input=1920, out=300` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ |
| OpenAI | `responses/reasoning` & `responses_stream/reasoning` | `openllmetry` | 1 / 1 | `openai` | `prompt=120, out=900, reasoning_tokens=640` | `$0.0091500` | `$0.0091500` | **1.000×** | ✅ |
| OpenAI | **All 10 usage-bearing scenarios** (incl. `chat/*`, `responses/*`, `async_*`) | `openinference` | 1 / 1 | `None` | `prompt`, `completion`, `prompt_details.cache_read`, `completion_details.reasoning` all stored | **`$0.0000000`** | `$0.0033475` / `$0.0091500` | **0.000×** | ❌ All unpriced (see Finding #1) |
| OpenAI | `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | `None` | `null` | `$0.0000000` | `$0.0000000` | — | ⚪ No usage |
| Gemini | `generate/cached` & `stream/cached` | `openllmetry` | 1 / 1 | `google_ai` | `prompt=2006, cache_read.input=1920, out=300, total=2306` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ |
| Gemini | `generate/thinking`, `stream/thinking`, `async_*` | `openllmetry` | 1 / 1 | `google_ai` | `prompt=120, out=900, reasoning_tokens=640, total=1020` | `$0.0091500` | `$0.0091500` | **1.000×** | ✅ |
| Gemini | **All 6 Gemini scenarios** (incl. `generate/thinking`) | `openinference` | 1 / 1 | `None` | `prompt`, `completion`, `prompt_details.cache_read`, `completion_details.reasoning` all stored | **`$0.0000000`** | `$0.0033475` / `$0.0091500` | **0.000×** | ❌ All unpriced (see Finding #1) |

### 2.3 Opik Native Python SDK Integrations (`opik==2.3.9`)

| Integration | Scenario | Stored Spans / Traces | `provider` | Key Stored Fields | Opik Cost | Truth Cost | Ratio | Verdict |
|---|---|---|---|---|---|---|---|---|
| `track_anthropic` | `create/cache_write` | 1 / 1 | `anthropic` | `prompt=1937, out=111, original_usage.input_tokens=37, cache_creation_input_tokens=1900` | `$0.0089010` | `$0.0089010` | **1.000×** | ✅ |
| `track_anthropic` | `create/cache_read`, `create_stream/cumulative`, `stream_helper/cumulative` | 1 / 1 | `anthropic` | `prompt=1954, out=123, original_usage.cache_read=1900, cache_creation=13, input=41` | `$0.0025868` | `$0.0025868` | **1.000×** | ✅ (streaming exact too) |
| `track_anthropic` | `create/thinking`, `create_stream/thinking` | 1 / 1 | `anthropic` | `prompt=29, out=800, original_usage.output_tokens_details.thinking_tokens=650` | `$0.0120870` | `$0.0120870` | **1.000×** | ✅ |
| `track_anthropic` | `create/cache_write_1h`, `create_stream/cache_write_1h` | 1 / 1 | `anthropic` | `original_usage.cache_creation.ephemeral_1h_input_tokens=1900` | `$0.0131760` | `$0.0131760` | **1.000×** | ✅ (1h exact!) |
| `track_anthropic` | `create/cache_write_mixed` | 1 / 1 | `anthropic` | `ephemeral_5m=400, ephemeral_1h=1500` | `$0.0122760` | `$0.0122760` | **1.000×** | ✅ (mixed 5m/1h exact!) |
| `track_anthropic` + global OTel exported to Opik | `create/cache_write` | **2 / 2** | `anthropic` | 1 `track_anthropic` (`$0.008901`) + 1 native SDK OTel (`$0.007476`) | `$0.0163770` | `$0.0089010` | **1.840×** | ❌ Double counting (#1 variant) |
| `track_openai` (default custom `base_url`) | **All 8 usage-bearing scenarios** (Chat/Responses × streaming/non-streaming) | 1 / 1 | **`127.0.0.1`** | `prompt_tokens`, `completion_tokens`, `original_usage.*` all stored properly | **`$0.0000000`** | `$0.0033475` / `$0.0091500` | **0.000×** | ❌ Custom `base_url` without `provider` zeroes cost (see Finding #4) |
| `track_openai` (explicit `provider="openai"`) | **All 8 usage-bearing scenarios** | 1 / 1 | `openai` | Same as above | `$0.0033475` / `$0.0091500` | `$0.0033475` / `$0.0091500` | **1.000×** | ✅ |
| `track_openai` (with or without `provider`) | `chat_stream_no_usage/cached` | 1 / 1 | `openai` / `127.0.0.1` | `null` | `$0.0000000` | `$0.0000000` | — | ⚪ No usage |
| `track_genai` | `generate/cached`, `stream/cached` | 1 / 1 | `google_ai` | `prompt=2006, out=300, original_usage.cached_content_token_count=1920` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ |
| `track_genai` | `generate/thinking`, `stream/thinking` | 1 / 1 | `google_ai` | `prompt=120, out=900, candidates=260, thoughts=640` | `$0.0091500` | `$0.0091500` | **1.000×** | ✅ |

### 2.4 Large Payloads, Parent-Child Duplication, and Diagnostic Controls (Default OTLP/HTTP Config)

| Scenario | Config | Sent / Stored | Payload Size (measured) | Result and Verdict |
|---|---|---|---|---|
| Single span `payload/text_2m` | OpenInference / OpenLLMetry (SDK off) | 3/3, 3/3 | OI `4,018,295 B` → stored `4,018,316 B`; OLM `2,008,976 B` → `2,008,852 B` | ✅ All stored, no truncation |
| Single span `payload/text_8m` | OpenInference / OpenLLMetry (SDK off) | 3/3, 3/3 | OI `16,018,295 B` → stored `16,018,316 B`; OLM `8,008,976 B` → `8,008,852 B` | ✅ All stored, no truncation |
| Single span `payload/image_3m` | OpenInference / OpenLLMetry (SDK off) | 3/3, 3/3 | OI `3,018,488 B` → stored `3,018,748 B`; OLM `3,009,084 B` → `3,008,960 B` | ✅ All stored; 3 MB base64 image not stripped over OTLP |
| Batch `10 × 250 KiB` | OpenInference + `BatchSpanProcessor` | 10 / 10 | Stored total `input` ≈ `5.14 MB` (single POST HTTP 200, flush `0.306 s`) | ✅ All stored |
| Batch `45 × 250 KiB` | OpenInference + `BatchSpanProcessor` | **45 / 45** | Single span `512,663 B`, stored total `input` **`23,069,835 B` (22.00 MiB > 20 MiB)** (single POST HTTP 200, flush `0.650 s`) | ✅ All stored, not capped at Collector's 20 MiB limit |
| Parent-child dual usage spans | Parent and child in one trace both carry `gpt-5` cached usage | 2 spans / 1 trace | `trace.usage`: `prompt=4012, out=600, total=4612` | ❌ `trace.total_estimated_cost = $0.006695` (**2.000×**, no parent-child deduplication) |
| Diagnostic control A (`oi_keys_with_provider`) | `llm.token_count.*` + manual `gen_ai.system="openai"` | 1 / 1 | `provider="openai"`, `prompt=2006, prompt_details.cache_read=1920, completion=300` | ✅ **`$0.0033475` (1.000×)** |
| Diagnostic control B (`otel_keys_no_provider`) | `gen_ai.usage.*` + `llm.model_name="gpt-5"` (no `gen_ai.system`) | 1 / 1 | `provider=null`, `prompt_tokens=2006, cache_read.input_tokens=1920` | ❌ **`null` ($0)** |

---

## 3. Findings (Ordered by Importance)

### Finding 1 (measured + source confirmed): Over OTLP with OpenInference, all 24 usage-bearing scenarios across all three providers (Anthropic / OpenAI / Gemini) are priced at `$0`

- **Behavior (measured)**: Sending spans from official OpenInference instrumentors (`openinference-instrumentation-{anthropic,openai,google-genai}`) to Opik's OTLP/HTTP endpoint stores 100% of all 25 scenarios (24 with usage + 1 without). `type` is recognized as `llm`, `model` is recognized (`claude-sonnet-4-5`, `gpt-5`, `gemini-2.5-pro`), and `usage` preserves `prompt`, `completion`, `prompt_details.cache_read`, `prompt_details.cache_write`, and `completion_details.reasoning`. Yet `provider` is `null` on every span, **`total_estimated_cost` is absent (`$0`) on all 24**, and neither backend logs nor responses emit any error or warning.
- **Exact root cause (source confirmed + control measured)**:
  1. Opik's `AnthropicUsageFormat`, `OpenAiUsageFormat`, and `GeminiUsageFormat` **already implement `fromOpenInference` parsing** (reading `prompt`, `completion`, `prompt_details.cache_read`, etc.).
  2. However, `OpenInferenceMappingRules.java` defines only 3 rules (`llm.invocation_parameters.*`, `llm.model_name`, `llm.token_count.*`) and **omits OpenInference's standard `llm.provider` and `llm.system`**. Those attributes fall into the unmapped `input` JSON bucket, leaving `span.provider` always `null`.
  3. `ProviderRegistry.resolve(provider, model)` explicitly **never infers provider from model name or usage keys** (unless `model` carries an explicit slash prefix like `anthropic/claude-sonnet-4-5`). With `provider=null`, it returns `Optional.empty()`, `SpanUsageFactory` falls back to `withoutNativeUsage()`, `ModelPriceResolver` fails to match the price table, and every cost silently zeroes out.
  4. **Controlled verification (measured)**: A hand-crafted span with OpenInference `llm.token_count.*` plus `gen_ai.system="openai"` (`oi_keys_with_provider`) immediately billed exact `$0.0033475` (`1.000×`). Conversely, a span with standard OTel `gen_ai.usage.*` but no `gen_ai.system` (`otel_keys_no_provider`) returned `null` (`$0`).

### Finding 2 (measured + source confirmed): Opik's OTel pricer accepts OpenLLMetry's non-standard `cache_creation.input_tokens` but ignores OTel GenAI standard `cache_write.input_tokens` (exact inverse of README #3)

- **Behavior (measured)**:
  - Sending only Anthropic SDK 2.15.0 native OTel spans (`sdk_only`, using standard `gen_ai.usage.cache_write.input_tokens`):
    - `create/cache_write`: Opik bills `$0.0074760` vs. truth `$0.0089010` (**0.840×** — all 1900 cache-write tokens billed at base input `$3/M` instead of `$3.75/M`).
    - `create/cache_read` / `create_stream/cumulative`: Opik bills `$0.0025770` vs. truth `$0.0025868` (**0.996×** — 1900 cache-read tokens billed properly, 13 `cache_write` tokens billed at `$3/M`, short by `$0.00000975`).
  - Sending only OpenLLMetry spans with SDK tracing off (`openllmetry_nosdk`, using non-standard `gen_ai.usage.cache_creation.input_tokens`): both `create/cache_write` (`$0.0089010`) and `create/cache_read` (`$0.0025868`) hit **1.000×**.
- **Exact root cause (source confirmed)**: `AnthropicUsageFormat.java` matches the `otel_genai` variant on `keys.hasAny("cache_read.input_tokens", "cache_creation.input_tokens")`, and `fromOtelGenAi()` hardcodes `long cacheWrite = keys.get("cache_creation.input_tokens")`, **never reading standard `cache_write.input_tokens`**. Although `OpenTelemetryMapper` stores `cache_write.input_tokens: 1900` verbatim in `span.usage`, pricing ignores it completely.
- **Impact (inferred)**: Beyond Anthropic SDK 1.14+ native spans, once OpenLLMetry merges fix PR [#4771](https://github.com/traceloop/openllmetry/pull/4771) to switch to standard `cache_write.input_tokens` — or whenever a user adopts any spec-compliant OTel GenAI instrumentor or gateway — cache-write billing on Opik 2.3.9 will regress to `0.840×`.
- **Cross-product comparison (measured)**: In wave 2, OpenObserve 1.2.0 also ignores standard `cache_write.input_tokens` and only reads non-standard `cache_creation.input_tokens` (also `0.840×`), while ClickStack 2.47.0 `/llm` recognizes neither. OpenLLMetry's non-standard key winning first-mover support while the standard key is ignored is a multi-backend pattern.

### Finding 3 (measured + source confirmed): 1-hour cache writes are 100% accurate on Opik native `track_anthropic`, but fail across all OTel paths

- **Native SDK path (measured)**: `track_anthropic` writes Anthropic's `usage.cache_creation.ephemeral_5m_input_tokens` and `ephemeral_1h_input_tokens` intact into `original_usage.cache_creation.ephemeral_{5m,1h}_input_tokens`. Backend `AnthropicUsageFormat.fromNative()` + `SpanCostCalculator` price them accurately at `$3.75/M` (5m) and `$6/M` (1h):
  - `create/cache_write_1h`: `$0.0131760` (**1.000×**);
  - `create/cache_write_mixed` (400 5m + 1500 1h): `$0.0122760` (**1.000×**);
  - `create_stream/cache_write_1h`: `$0.0131760` (**1.000×** — streaming is accurate too, clearly ahead of MLflow `autolog()`, which drops streaming usage).
- **OTel paths (measured + source confirmed)**:
  - `sdk_only`: Anthropic SDK's private attribute `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900` is unmapped by `GenAIMappingRules` and lands in `span.input` instead of `span.usage`. Combined with Finding #2 ignoring `cache_write.input_tokens`, 1h bills at `$0.0074760` (**0.567×**, −43.3%) and mixed bills at `$0.0074760` (**0.609×**).
  - `openllmetry_nosdk`: OpenLLMetry carries no TTL, so Opik bills at 5m: 1h bills `$0.0089010` (**0.676×**), mixed bills `$0.0089010` (**0.725×**).

### Finding 4 (measured + source confirmed): `track_openai` with a non-official `base_url` (custom gateway/proxy/localhost) and no explicit `provider` bills `$0` across the board

- **Trigger and behavior (measured)**: This issue **occurs only when `base_url` is not an official domain like `api.openai.com`** (users connecting directly to OpenAI's official domain are unaffected). Calling `track_openai(openai.OpenAI(base_url="http://127.0.0.1:44222"))` without `provider` causes Opik SDK to put the `base_url` host `127.0.0.1` into `span.provider`. All 8/8 usage-bearing OpenAI scenarios (Chat and Responses, streaming and non-streaming) have `null` cost (**$0**). Passing `provider="openai"` immediately restores **1.000×** exact pricing across all 8 scenarios.
- **Exact root cause (source confirmed)**: `ProviderRegistry.providerOfApiHost()` intentionally resolves a real provider only for ICANN-registered domains or their `api.` subdomains (e.g., `api.openai.com`, `api.cerebras.ai`), with a comment noting *"so a proxy at `openai.internal` or an app at `deepseek.vercel.app` keeps its name"*. Downstream `ModelPriceResolver` then does not fall back to looking up built-in prices by model name (`gpt-5`) across providers.
- **Impact (inferred)**: Enterprise setups commonly point OpenAI SDK at an internal proxy/gateway `base_url`. Forgetting to pass `provider="openai"` to `track_openai(client)` ingests tokens cleanly while silently zeroing every cost dashboard.

### Finding 5 (measured): Duplicate spans are never deduplicated (OTLP dual root spans, `track_anthropic` + OTel coexistence, and parent-child spans)

- **OpenLLMetry + Anthropic SDK 1.14+ (README #1, measured)**: Each call produces 2 separate traces and 2 usage-bearing spans. Opik does not deduplicate; total cost is **1.840×–2.002×** (`create/cache_write` = `1.000× + 0.840× = 1.840×`; `create/thinking` = `2.000×`; streaming plus OpenLLMetry #2's +1 output token = `2.002×`). Setting `ANTHROPIC_OPEN_TELEMETRY=false` reduces it to 1 span.
- **`track_anthropic` + global OTel Exporter coexistence (#1 variant, measured)**: If an app calls `track_anthropic()` while also registering a global OTel `TracerProvider` exporting to Opik, Anthropic SDK's native OTel span is also sent to Opik as a second separate trace. Measured `create/cache_write` total cost: `$0.0163770` (**1.840×**).
- **Parent-child spans both carrying usage in one trace (README #20, measured)**: Sending nested parent and child spans both carrying `gpt-5` cached usage causes Opik to sum them at trace level: `prompt_tokens=4012`, `completion_tokens=600`, `total_tokens=4612`, `total_estimated_cost=$0.006695` (**2.000×**). Matches Phoenix and Langfuse (no parent-child deduplication, unlike MLflow).

### Finding 6 (measured + source confirmed): Opik supports OTLP/HTTP only (no gRPC receiver); direct HTTP passes batches of at least 22 MiB without truncating large prompts

- **No OTLP/gRPC (source confirmed)**: `OpenTelemetryResource.java` and `config.yml` show Opik backend receives OTLP Protobuf/JSON over Dropwizard HTTP only (port 8080, via nginx 5173 `/api/v1/private/otel/v1/traces`), with no gRPC listener. Forwarding through OTel Collector or Grafana Alloy requires the `otlphttp` exporter, where large payloads first hit Collector/Alloy's own 4 MiB (gRPC) / 20 MiB (HTTP) limits (inferred from README #21/#22).
- **Direct OTLP/HTTP large-payload behavior (measured)**:
  - Single spans of 16.02 MB (OpenInference `payload/text_8m`) and 3.02 MB base64 image (`payload/image_3m`) all stored `3/3` with zero errors and zero truncation.
  - Batch `45 × 250 KiB` (OpenInference + `BatchSpanProcessor`): one HTTP POST of ~`23.07 MB` (`23,069,835 B = 22.00 MiB > 20 MiB`) got `200 OK` from nginx, stored `45/45` in `0.650 s`, with no backend errors.
  - **Limit caveat**: This measurement proves only that **batches of at least 22 MiB pass**. Upper limits still exist at higher thresholds (config shows nginx `client_max_body_size 2G`, single-string `JACKSON_MAX_STRING_LENGTH=104857600` i.e. 100 MB, ClickHouse `max_query_size=100000000`), none of which were probed to failure here.
  - Note: `ATTACHMENTS_STRIP_MIN_SIZE=256000` did not auto-strip the 3 MB base64 image on the OTLP path (backend logs show `No auto-stripped attachments found`, and `span.input` stored `3,018,748 B` verbatim). Also, for single-span traces, Opik stores a full copy of `input` in both `traces` and `spans` tables (`45 × 250 KiB` readback returned ~`23.15 MB` from both `spans` and `traces`).

### Finding 7 (measured + dependency check): Installing `opik==2.3.9` downgrades the `openai` SDK to 2.x (same class of issue as README #17)

- **Behavior (measured, Python 3.13)**: `uv run --with opik==2.3.9` (and installing alongside `openai`) resolves `openai==2.54.0` instead of current `3.x` (`3.61.0`).
- **Exact cause (dependency check)**: The bottleneck is not `opik`'s own `openai<=3.58.0` constraint, but `opik` depending on `litellm<1.106` (on Python ≥ 3.11), where `litellm` requires `openai>=2.20.0,<3.0.0`.
- **Impact**: Projects using Opik's native integration have their `openai` SDK downgraded a major version to 2.x by a transitive dependency (same ecosystem pattern as OpenLIT in README #17). Whether `track_openai` works on `openai 3.x` was not tested.

### Finding 8 (bright spot, measured): OpenAI / Gemini pricing under OpenLLMetry and native `track_anthropic` / `track_genai` are exact, with no Langfuse #14 double billing

- **No double billing on OpenAI reasoning tokens (measured)**: OpenLLMetry reports non-standard `gen_ai.usage.reasoning_tokens=640` on non-streaming OpenAI Chat and Responses API. Unlike Langfuse 4.88, which double-bills at `1.699×` (README #14), Opik's `OpenAiUsageFormat` recognizes `reasoning_tokens` as a subset of `completion_tokens`. All 10 usage-bearing OpenAI scenarios and all 6 Gemini scenarios hit **1.000×** under OpenLLMetry.
- **Strong native SDK coverage (measured)**: `track_anthropic` (9/9 including streaming, thinking, and 1h/mixed cache writes), `track_genai` (4/4 including streaming and thinking), and `track_openai(..., provider="openai")` (8/8 including Responses API and streaming) all achieve exact **1.000×** pricing.

---

## 4. Limits of the Test

1. **OpenLIT and official OTel contrib instrumentors not tested**: `PROTOCOL.md` notes OpenLIT requires an override venv. This run focused on the protocol minimum set plus Opik's native SDK, excluding OpenLIT and `opentelemetry-instrumentation-openai-v2` / `google-genai`.
2. **Opik Cloud (hosted) and custom model prices not tested**: Only self-hosted open-source `2.3.9` with default built-in prices was tested; org-level `CustomModelPrice` overrides and web UI rendering were not checked.
3. **`openai` SDK version difference under `track_openai`**: When co-installed with `opik==2.3.9`, transitive dependency `litellm<1.106` requires `openai>=2.20.0,<3.0.0` (rather than `opik`'s own `openai<=3.58.0`), so `uv` resolved `openai==2.54.0` (see Finding 7), older than `openai==3.61.0` used in OTLP tests. Compatibility of `track_openai` with `openai 3.x` via `--override` was not tested.
4. **`opik-python-backend` and sustained high-concurrency traffic not tested**: Only single-process sync/batch ingestion was tested, without measuring ClickHouse memory/disk pressure under sustained large payloads or probing past 100 MB (ClickHouse default `max_query_size=100000000` / `JACKSON_MAX_STRING_LENGTH=104857600`).
5. **Mid-stream aborts/disconnects not tested on Opik native SDK**: Only completed streams were tested; `check_context.py`'s early `break` and mid-stream disconnect cases were not run on `track_anthropic` / `track_openai`.
6. **Test environment fully cleaned up**: All `ind-opik-*` containers, volumes, networks, and all 8 images pulled in this run were removed after testing.
