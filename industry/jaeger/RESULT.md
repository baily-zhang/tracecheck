English | [中文](RESULT.zh-CN.md)

# Jaeger v2 (2.23.0) Test Report

> Test date: 2026-12-01  
> Scope: pure distributed tracing storage backend (does not compute LLM cost). Test focus: default OTLP gRPC/HTTP ingest limits (single large span and batch accumulation), full attribute preservation, large attribute truncation, and duplicate span storage behavior.

---

## 1. Service, Versions, and Setup

| Item | Details |
|---|---|
| Service | Jaeger v2 (All-in-One, default memory storage) |
| Image and version | `jaegertracing/jaeger:2.23.0` (same as `latest`, build date `2026-11-04T16:02:09Z`, git commit `d723f91447f29a345c288f37eb8d1ce7807bc0be`) |
| Image Digest | `sha256:3823829974ccfc2485d2e48b165579091f32295022ae80ca49704e2f4834116e` |
| Bundled OTel Collector version | `v0.163.0` (logs show `service@v0.163.0`, `otlpreceiver@v0.163.0`) |
| Runtime configuration | **Zero-flag default configuration** (no `--config` passed; startup log confirms: `No '--config' flags detected, using default All-in-One configuration with memory storage.`) |
| Port mappings (exclusive host range `41200-41299`) | OTLP gRPC `127.0.0.1:41217 -> 4317`, OTLP HTTP `127.0.0.1:41218 -> 4318`, Query HTTP `127.0.0.1:41286 -> 16686`, Query gRPC `127.0.0.1:41285 -> 16685` |
| Readback API | Native OTLP JSON query: `GET /api/v3/traces/{trace_id}`, `GET /api/v3/traces?query.service_name=...`, `GET /api/v3/services`; cross-checked against legacy UI API: `GET /api/traces/{trace_id}` |
| Client and instrumentation versions | `anthropic 2.15.0`, `openai 3.61.0`, `google-genai 3.6.1`, `opentelemetry-sdk 1.45.2`, `opentelemetry-exporter-otlp-proto-{http,grpc} 1.45.2`; OpenLLMetry: `opentelemetry-instrumentation-{anthropic,openai,google-generativeai} 0.63.1`; OpenInference: `openinference-instrumentation-anthropic 3.3.9`, `openinference-instrumentation-openai 0.1.77`, `openinference-instrumentation-google-genai 1.6.7` |
| Reproduction scripts and raw data | `industry/jaeger/test_scenarios.py` (results `scenarios_raw.json`), `industry/jaeger/test_limits.py` (results `limits_raw.json`), `industry/jaeger/probe_extra.py` |

---

## 2. Measured Results Summary

### 2.1 Minimal Scenario Set: Attribute Preservation and Semantic Duplicate Spans (OTLP/HTTP, plus OTLP/gRPC cross-check on `create/cache_write_1h` with identical results)

> Note: Jaeger is a pure storage backend and **does not compute cost** (the "Cost" column below is uniformly `N/A (storage only)`). "Readback vs sent" checks whether Jaeger matches client-emitted spans 100%; "vs ground truth" reflects the spans actually stored in Jaeger (including instrumentation-layer bugs, for downstream consumers).

| Provider / Scenario | Instrumentation stack | Sent / stored spans (traces) | Token attributes read back from Jaeger `/api/v3/traces` | Cost | Storage fidelity / vs ground truth |
|---|---|---|---|---|---|
| Anthropic `create/cache_write` | `openllmetry` | 2 / 2 (2t) | SDK native: `input=1937, cache_write=1900, cache_read=0, output=111`<br>OpenLLMetry: `input=1937, cache_creation=1900, cache_read=0, output=111, total=2048` | N/A (storage only) | ✅ Attributes 100% preserved; ❌ **duplicate spans stored verbatim as 2 copies** (Finding #1), downstream aggregation will 2×; OpenLLMetry preserves non-spec key `cache_creation` |
| Anthropic `create/cache_write` | `openinference` | 1 / 1 (1t) | `prompt=1937, cache_write=1900, completion=111, total=2048` | N/A (storage only) | ✅ Attributes fully preserved, matches ground truth |
| Anthropic `create/cache_read` | `openllmetry` | 2 / 2 (2t) | SDK native: `input=1954, cache_read=1900, cache_write=13, output=123`<br>OpenLLMetry: `input=1954, cache_read=1900, cache_creation=13, output=123, total=2077` | N/A (storage only) | ✅ Attributes 100% preserved; ❌ duplicate spans stored verbatim as 2 copies (2t) |
| Anthropic `create/cache_read` | `openinference` | 1 / 1 (1t) | `prompt=1954, cache_read=1900, cache_write=13, completion=123, total=2077` | N/A (storage only) | ✅ Attributes fully preserved, matches ground truth |
| Anthropic `create/cache_read` (`TRACECHECK_OUTER_SPAN=1` extra control) | `openllmetry` | 3 / 3 (1t) | Same `trace_id` stores `app.request` + SDK native span + OpenLLMetry span; both usage payloads coexist verbatim | N/A (storage only) | ✅ Fully preserved; ❌ sibling duplicate spans in same trace are also not deduplicated |
| Anthropic `create_stream/cumulative` | `openllmetry` | 2 / 2 (2t) | SDK native: `input=1954, cache_read=1900, cache_write=13, output=123`<br>OpenLLMetry: `input=1954, cache_read=1900, cache_creation=13, output=124, total=2078` | N/A (storage only) | ✅ Attributes 100% preserved; ❌ inherits Finding #1 (2 copies) and #2 (streaming output=124 vs ground truth 123) |
| Anthropic `create_stream/cumulative` | `openinference` | 1 / 1 (1t) | `prompt=1954, cache_read=1900, cache_write=13, completion=123, total=2077` | N/A (storage only) | ✅ Attributes fully preserved, matches ground truth |
| Anthropic `create/thinking` | `openllmetry` | 2 / 2 (2t) | SDK native: `input=29, output=800, reasoning.output_tokens=650, cache_read=0, cache_write=0`<br>OpenLLMetry: `input=29, output=800, cache_read=0, cache_creation=0, total=829` (no reasoning) | N/A (storage only) | ✅ Attributes 100% preserved; ❌ inherits Finding #1 (2 copies) and #4 (OpenLLMetry missing reasoning) |
| Anthropic `create/thinking` | `openinference` | 1 / 1 (1t) | `prompt=29, completion=800, completion_details.reasoning=650, total=829` | N/A (storage only) | ✅ Attributes fully preserved, matches ground truth |
| Anthropic `create/cache_write_1h` (HTTP & gRPC both tested) | `openllmetry` | 2 / 2 (2t) | SDK native: `input=1937, cache_write=1900, output=111`, plus private fields `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`, `ephemeral_5m_input_tokens=0` fully preserved<br>OpenLLMetry: `input=1937, cache_creation=1900, output=111, total=2048` | N/A (storage only) | ✅ Private 1h TTL fields and standard fields 100% preserved (HTTP and gRPC identical); ❌ duplicate spans stored verbatim as 2 copies |
| Anthropic `create/cache_write_1h` (HTTP & gRPC both tested) | `openinference` | 1 / 1 (1t) | `prompt=1937, cache_write=1900, completion=111, total=2048` (instrumentation omitted 1h breakdown) | N/A (storage only) | ✅ Attributes fully preserved; ⚠️ 1h TTL info already lost in instrumentation layer (Finding #8) |
| OpenAI `chat/cached` | `openllmetry` | 1 / 1 (1t) | `input=2006, cache_read=1920, output=300, reasoning_tokens=0, total=2306` | N/A (storage only) | ✅ Attributes fully preserved, matches ground truth |
| OpenAI `chat/cached` | `openinference` | 1 / 1 (1t) | `prompt=2006, cache_read=1920, completion=300, reasoning=0, audio=0, total=2306` | N/A (storage only) | ✅ Attributes fully preserved, matches ground truth |
| OpenAI `chat/reasoning` | `openllmetry` | 1 / 1 (1t) | `input=120, output=900, gen_ai.usage.reasoning_tokens=640, cache_read=0, total=1020` | N/A (storage only) | ✅ Attributes fully preserved; ⚠️ preserves OpenLLMetry non-spec key `gen_ai.usage.reasoning_tokens` (Finding #14) |
| OpenAI `chat/reasoning` | `openinference` | 1 / 1 (1t) | `prompt=120, completion=900, completion_details.reasoning=640, cache_read=0, total=1020` | N/A (storage only) | ✅ Attributes fully preserved, matches ground truth |
| OpenAI `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 (1t) | `{}` (no token attributes) | N/A (storage only) | ✅ Empty usage preserved verbatim (Finding #13: API returned no usage) |
| OpenAI `chat_stream_no_usage/cached` | `openinference` | 1 / 1 (1t) | `{}` (no token attributes) | N/A (storage only) | ✅ Empty usage preserved verbatim (Finding #13) |
| Gemini `generate/thinking` | `openinference` | 1 / 1 (1t) | `prompt=120, completion=900, completion_details.reasoning=640, total=1020` | N/A (storage only) | ✅ Attributes fully preserved, matches ground truth |
| Gemini `generate/thinking` (extra control) | `openllmetry` | 1 / 1 (1t) | `input=120, output=900, gen_ai.usage.reasoning_tokens=640, total=1020` | N/A (storage only) | ✅ Attributes fully preserved (non-spec reasoning key preserved verbatim) |

> Note: OpenLIT stack was skipped per PROTOCOL (its dependencies pin `anthropic<1.0` and `openai<3.0`, conflicting with `anthropic 2.15.0` / `openai 3.61.0`); as a pure OTLP storage layer, Jaeger passes attributes through without distinguishing instrumentation libraries.

---

### 2.2 Default OTLP gRPC / HTTP Ingest Limits: Single Large Span and Batched Medium Spans (PROTOCOL Item 4)

#### A. Single Large Span Payload (3 calls per group: small / large / small)

| Scenario | Instrumentation stack | Protocol | Processor | Sent / stored spans | Large span size / max single attribute length | Truncated on readback | New Jaeger container log lines | Client error summary |
|---|---|---|---|---|---|---|---|---|
| `payload/text_8m` | `openinference` | gRPC | Simple | 3 / **2** | 16.02 MB / `input.value` 8,008,928 B | 2 stored small spans untruncated | **0** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`16019673 vs. 4194304`), large span lost |
| `payload/text_8m` | `openinference` | gRPC | **Batch** | 3 / **0** | 16.02 MB / `input.value` 8,008,928 B | — | **0** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`16058369 vs. 4194304`), **entire batch of 3 dropped** |
| `payload/text_8m` | `openinference` | HTTP | Simple | 3 / **3** | 16.02 MB / `input.value` 8,008,928 B | **No** (8,008,928 B on both v3/v2) | 0 | ✅ No error; stored completely and read back losslessly |
| `payload/text_8m` | `openinference` | HTTP | Batch | 3 / **3** | 16.02 MB / `input.value` 8,008,928 B | **No** (8,008,928 B on both v3/v2) | 0 | ✅ No error; stored completely and read back losslessly |
| `payload/text_8m` | `openllmetry` | gRPC | Simple | 6 / **5** | 8.01 MB / `gen_ai.input.messages` 8,000,054 B | 5 stored spans untruncated | **0** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`8009902 vs. 4194304`), large span lost (its paired 165 B SDK native span survived) |
| `payload/text_8m` | `openllmetry` | gRPC | **Batch** | 6 / **0** | 8.01 MB / `gen_ai.input.messages` 8,000,054 B | — | **0** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`8031372 vs. 4194304`), **entire batch of 6 dropped** |
| `payload/text_8m` | `openllmetry` | HTTP | Simple | 6 / **6** | 8.01 MB / `gen_ai.input.messages` 8,000,054 B | **No** (8,000,054 B on both v3/v2) | 0 | ✅ No error |
| `payload/text_8m` | `openllmetry` | HTTP | Batch | 6 / **6** | 8.01 MB / `gen_ai.input.messages` 8,000,054 B | **No** (8,000,054 B on both v3/v2) | 0 | ✅ No error |
| `payload/text_2m` | `openinference` | gRPC | Simple | 3 / **3** | 4.02 MB / `input.value` 2,008,928 B | **No** (2,008,928 B) | 0 | ✅ Just under 4 MiB (4,194,304 B) |
| `payload/text_2m` | `openinference` | gRPC | Batch | 3 / **3** | 4.02 MB / `input.value` 2,008,928 B | **No** (2,008,928 B) | 0 | ✅ 3 spans total ~4.06 MB < 4.19 MB |
| `payload/image_3m` | `openinference` | gRPC | Simple | 3 / **3** | 3.02 MB / `input.value` 3,009,072 B | **No** (3,009,072 B) | 0 | ✅ No error |
| `payload/image_3m` | `openinference` | HTTP | Simple | 3 / **3** | 3.02 MB / `input.value` 3,009,072 B | **No** (3,009,072 B) | 0 | ✅ No error |

#### B. Batch of Medium Spans Exceeding Limit (Default `BatchSpanProcessor` Config)

| Scenario | Instrumentation stack | Protocol | Compression | Sent / stored spans | Total attribute bytes in batch | New Jaeger logs | Client error summary |
|---|---|---|---|---|---|---|---|
| 10 × 250 KiB | `openinference` | gRPC | None | 10 / **0** | 5,128,970 B | **0** | ❌ `RESOURCE_EXHAUSTED` (`5138427 vs. 4194304`), **entire batch dropped** |
| 10 × 250 KiB | `openinference` | gRPC | `gzip` | 10 / **0** | 5,128,970 B | **0** | ❌ `RESOURCE_EXHAUSTED` (`received message after decompression larger than max 4194304`), **gzip ineffective** |
| 10 × 250 KiB | `openinference` | HTTP | None | 10 / **10** | 5,128,970 B | 0 | ✅ Under HTTP 20 MiB |
| 10 × 250 KiB | `openllmetry` | gRPC | None | 20 / **20** | 2,564,780 B | 0 | ✅ Stores only 1 content copy, total ~2.56 MB < 4 MiB |
| 20 × 250 KiB | `openllmetry` | gRPC | None | 40 / **0** | 5,129,560 B | **0** | ❌ `RESOURCE_EXHAUSTED` (`5153259 vs. 4194304`), **entire batch of 40 dropped** |
| 10 × 250 KiB | `openllmetry` | HTTP | None | 20 / **20** | 2,564,794 B | 0 | ✅ No error |
| 45 × 250 KiB | `openinference` | HTTP | None | 45 / **0** | 23,080,410 B | **0** | ❌ `Failed to export spans batch code: 400, reason: Bad Request`, **exceeded HTTP 20 MiB, entire batch dropped** |
| 45 × 250 KiB | `openinference` | HTTP | `gzip` | 45 / **0** | 23,080,410 B | **0** | ❌ `Failed to export spans batch code: 400, reason: Bad Request`, **HTTP gzip also checked by decompressed size** |

#### C. Exact Ingest Limits, Large Attribute Non-Truncation, and Protocol-Level Duplicate Span Probes

| Probe | Input specification | Result | Exact response / error text |
|---|---|---|---|
| Exact OTLP/gRPC limit | Serialized to exactly `4,194,304 B` (4 MiB) | ✅ Accepted | No error |
| Exact OTLP/gRPC limit +1 B | Serialized to `4,194,305 B` (4 MiB + 1 B), uncompressed | ❌ Rejected (0 Jaeger log lines) | `StatusCode.RESOURCE_EXHAUSTED`: `grpc: received message larger than max (4194305 vs. 4194304)` |
| Exact OTLP/gRPC limit +1 B + gzip | `4,194,305 B` decompressed, gzip compressed | ❌ Rejected (0 Jaeger log lines) | `StatusCode.RESOURCE_EXHAUSTED`: `grpc: received message after decompression larger than max 4194304` |
| Exact OTLP/HTTP limit | Request body exactly `20,971,520 B` (20 MiB), uncompressed | ✅ `HTTP 200`, stored | `{"partialSuccess":{}}` |
| Exact OTLP/HTTP limit +1 B | Request body `20,971,521 B` (20 MiB + 1 B), uncompressed | ❌ `HTTP 400` (0 Jaeger log lines) | `{"code":3, "message":"http: request body too large"}` |
| Exact OTLP/HTTP limit +1 B + gzip | `20,971,521 B` decompressed, only `20,636 B` on wire after gzip | ❌ `HTTP 400` (0 Jaeger log lines) | `{"code":3, "message":"http: request body too large"}` |
| Single-attribute limit without truncation | Single `gen_ai.input.messages` = `18,874,368 B` (18 MiB) via HTTP | ✅ Written + read back 100% intact | Both `/api/v3/traces/{id}` and `/api/traces/{id}` return `18,874,368 B`, exact SHA-256 `3a1ca43f...0c23` |
| Full oversized trace readback | Same `trace_id` with 2 separate writes of 12 MiB spans (total > 24 MiB) | ✅ Read back 100% intact | `/api/v3/traces/{id}` returns `25,166,652 B`; both span attributes are `12,582,912 B` |
| Protocol-level duplicate: identical `(trace_id, span_id)` in same batch or two POSTs | Send 2 spans with all fields identical | ⚠️ **Deduplicated to 1** | Both v3 and v2 return only 1 span, no warning |
| Protocol-level duplicate: same `(trace_id, span_id)` with different attribute values (e.g. `input_tokens` 100 vs 200) or 1 ns end-time diff | Send 2 spans with same ID but differing content | ⚠️ **Both preserved verbatim** | Both v3 and v2 return 2 spans; 2nd span gets `@jaeger@warnings: ["duplicate span IDs; skipping clock skew adjustment"]` |

---

## 3. Core Findings

### Finding 1: Default OTLP/gRPC ingest limit is exactly 4 MiB; batch overflow drops the entire batch, gzip does not help, and server logs 0 lines [measured]
- Jaeger v2.23.0 embeds OTel Collector `otlpreceiver@v0.163.0`. Its default OTLP/gRPC per-message limit is exactly **4 MiB (`4,194,304` bytes)**: `4,194,304 B` passes, `4,194,305 B` is immediately rejected.
- **Exact error messages**:
  - Uncompressed: `StatusCode.RESOURCE_EXHAUSTED`, `grpc: received message larger than max (4194305 vs. 4194304)`
  - With `gzip`: `StatusCode.RESOURCE_EXHAUSTED`, `grpc: received message after decompression larger than max 4194304`
- **Consequences**:
  - Single large span (`payload/text_8m`): under `SimpleSpanProcessor`, the large span is lost (OpenInference `2/3`, OpenLLMetry `5/6`), and the OTel Python exporter retries once, adding ~7.5 s latency (`8.832s` vs HTTP `1.200s`); under `BatchSpanProcessor`, small spans in the same batch are also lost (`0/3`, `0/6`).
  - Batch accumulation of medium prompts (default `BatchSpanProcessor` config): each individual span is far below 4 MiB (OpenInference 250 KiB prompt → ~513 KB span), yet 10 calls merged into 1 batch (`5,138,427 B`) get the whole batch rejected (**0/10**); OpenLLMetry (~256 KB per span) passes at 10 calls (20/20), but 20 calls (`5,153,259 B`) get the whole batch rejected (**0/40**).
  - **gzip compression cannot bypass this**: the gRPC server enforces the limit on decompressed size.
  - **Jaeger server stays completely silent**: across all rejected cases, `docker logs` added **0 lines** (consistent with this repo's Finding #21 on `otelcol-contrib`).

### Finding 2: Default OTLP/HTTP ingest limit is exactly 20 MiB, also enforced on decompressed size, and batch overflow silently drops the entire batch [measured]
- Default OTLP/HTTP (port `4318`) request body limit is exactly **20 MiB (`20,971,520` bytes)**: `20,971,520 B` returns `HTTP 200` and is stored; `20,971,521 B` returns `HTTP 400`.
- **Exact error messages**:
  - Jaeger HTTP response body: `{"code":3, "message":"http: request body too large"}`
  - OTel Python HTTP exporter client `stderr`: `Failed to export spans batch code: 400, reason: Bad Request`
- **gzip is equally ineffective**: gzip-compressing a `20,971,521 B` (20 MiB + 1 B) OTLP JSON payload shrinks wire size to **20,636 B** (~1000:1 ratio), yet Jaeger still returns `HTTP 400 {"code":3, "message":"http: request body too large"}`. In real batching, OpenInference `45 × 250 KiB` (total attributes `23,080,410 B`) drops **0/45** regardless of `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION=gzip`, still with **0 lines** in Jaeger container logs.
- Compared with the inference in this repo's README Finding #21, this measurement **confirms that batch accumulation over OTLP/HTTP 20 MiB also causes silent full-batch loss**, and the HTTP exporter does not retry on `400` (`shutdown_elapsed_s` is only `0.066s`–`0.105s`), dropping spans immediately.

### Finding 3: All attributes such as `gen_ai.usage.*` are preserved losslessly on `/api/v3/traces`; legacy `/api/traces` flattens complex types and some old endpoints return 404 [measured]
- All 17 minimal scenarios (plus 4 controls) match **100% exactly** between sender and Jaeger `/api/v3/traces/{trace_id}` readback.
- The native OTLP query endpoint `/api/v3/traces/{trace_id}` preserves:
  - All standard and non-standard `gen_ai.usage.*` (`input_tokens`, `output_tokens`, `cache_read.input_tokens`, `cache_write.input_tokens`, `cache_creation.input_tokens`, `reasoning.output_tokens`, `reasoning_tokens`, `total_tokens`)
  - All OpenInference `llm.token_count.*` fields
  - Anthropic SDK private TTL fields (`anthropic.usage.cache_creation.ephemeral_1h_input_tokens`, `ephemeral_5m_input_tokens`)
  - Native OTLP types (`intValue`, `doubleValue`, `boolValue`, `stringValue`, `arrayValue`, `kvlistValue`) and `scope.name`
- Differences in the legacy compatibility API (important integration details):
  - `GET /api/services` and `GET /api/traces?service=...` both return **`404 page not found`** on Jaeger v2.23.0; callers must switch to `GET /api/v3/services` and `GET /api/v3/traces?query.service_name=...&query.start_time_min=...&query.start_time_max=...`.
  - `GET /api/traces/{trace_id}` still works and preserves all token numbers (`int64`), but serializes `arrayValue` (e.g. `gen_ai.response.finish_reasons`) and `kvlistValue` into JSON strings (`type: "string"`) and puts `scope.name` in the `otel.scope.name` tag.

### Finding 4: No truncation for large attributes or large traces [measured]
- Jaeger v2 memory storage and HTTP query endpoints **do not truncate attribute length**:
  - `payload/text_8m` (OpenInference single attribute `input.value` = `8,008,928 B`, total span `16.02 MB`; OpenLLMetry `gen_ai.input.messages` = `8,000,054 B`) written via HTTP reads back on both `/api/v3/traces/{id}` and `/api/traces/{id}` with **byte-for-byte identical** length.
  - `payload/image_3m` (`input.value` with `3,009,072 B` base64 image) is untruncated via both gRPC and HTTP.
  - Limit check: writing a single `18 MiB` (`18,874,368 B`) string attribute matches **100%** in byte length and SHA-256 (`3a1ca43f048d7f94526b2e660f6c70cb453796edc1140447b159ef808da60c23`) on both v3 and v2 readback.
  - Multi-span trace over 20 MiB: writing two `12 MiB` spans to the same trace in two separate requests reads back losslessly in one `/api/v3/traces/{id}` response of `25,166,652 B` (both `12,582,912 B` attributes intact); the HTTP query side did not hit a 20 MiB or 4 MiB limit.

### Finding 5: Duplicate span storage distinguishes "semantic duplicates" from "protocol-level identical duplicates" [measured]
- **Semantic duplicates from LLM instrumentation (different `span_id`) → all stored verbatim**:
  - Anthropic SDK 2.15.0 + OpenLLMetry 0.63.1 emit 2 spans with usage per call (`com.anthropic.sdk.python` and `opentelemetry.instrumentation.anthropic`). Without an outer span they form 2 separate traces; with an outer span (`TRACECHECK_OUTER_SPAN=1`) they are 2 sibling spans in the same trace. Jaeger stores all of them **100% verbatim** with no deduplication or warning. Any downstream tool reading spans from Jaeger for token/cost aggregation will suffer **2× double counting**.
- **Protocol-level duplicates (same `trace_id` + same `span_id`) → deduplicated only when content is identical; any difference keeps both**:
  - Sending **identical** `(trace_id, span_id)` spans in the same OTLP batch or across two separate OTLP POSTs → Jaeger v2 memory storage keeps only **1** span (deduplicated, no warning).
  - Sending the same `(trace_id, span_id)` in two separate OTLP POSTs where **only attribute values differ** (e.g. `gen_ai.usage.input_tokens` `100` vs `200`) or **only `endTimeUnixNano` differs by 1 ns** → Jaeger v2 **stores both verbatim** and adds `@jaeger@warnings: ["duplicate span IDs; skipping clock skew adjustment"]` to the 2nd span (shown as `warnings` in `/api/traces/{id}`).
- [inferred] This deduplication behavior stems from Jaeger memory storage or the query merge layer checking full span equality rather than keying solely on `span_id`; other storage backends (e.g., Elasticsearch / ClickHouse) may behave differently on duplicate `span_id` writes (not measured).

### Finding 6: Limitations of a pure storage layer and default self-monitoring noise [measured + inferred]
- [measured] Jaeger v2's default all-in-one instance writes its own internal traces into the same memory store; `/api/v3/services` includes the `"jaeger"` service by default. Full-service aggregations must filter by `service.name`.
- [measured] Because Jaeger neither parses nor corrects GenAI semantics, all instrumentation-layer bugs (OpenLLMetry streaming output +1, missing Anthropic reasoning, non-spec keys `cache_creation` / `reasoning_tokens`, missing usage when OpenAI omits `include_usage`, OpenInference missing 1h cache TTL) enter storage verbatim.
- [inferred] In production, raising ingest limits in the Jaeger v2 config (`receivers.otlp.protocols.grpc.max_recv_msg_size_mib` / `http.max_request_body_size`) should eliminate the drops in Findings 1 and 2 (since it shares the same `otlpreceiver` configuration as `otelcol-contrib`; see this repo's Finding #21). This test used default configuration only and did not measure Jaeger with raised limits.

---

## 4. Limits of the Test

1. **Default memory storage only (all-in-one memory)**: Jaeger v2 was not tested with persistent backends such as Elasticsearch, OpenSearch, ClickHouse, or Badger. External backends may impose their own limits (e.g., ES/OS max document size, keyword `ignore_above` truncation, or bulk write timeouts), so the "18 MiB single attribute untruncated" result cannot be extrapolated directly to external storage.
2. **Memory eviction threshold not tested**: did not test old trace eviction once default `max_traces` is reached, or memory footprint of long-lived large spans.
3. **Query gRPC (port `16685`) large response readback not tested**: all readbacks used HTTP port `16686` (`/api/v3/traces` and `/api/traces`). Downstream consumers pulling traces > 4 MiB over Jaeger Query gRPC (`16685`) may hit the default 4 MiB gRPC message size limit (inferred, not measured).
4. **Jaeger Web UI rendering not tested**: data integrity was verified only via Query HTTP API, not whether opening a 16–18 MiB span in a browser truncates or freezes the UI.
5. **OpenLIT skipped**: skipped per PROTOCOL (dependency conflict with current SDKs).
6. **High-concurrency production traffic window not simulated**: batch accumulation tests sent rapid sequential requests in one process so all spans landed in one default `BatchSpanProcessor` window (5 s / 512 spans); whether production triggers this depends on per-process span byte throughput per second.
7. **Jaeger's own `/metrics` self-monitoring not inspected**: did not scrape Jaeger's built-in Prometheus `/metrics`. Because Jaeger embeds the same upstream `otlpreceiver`, combined with measured results on Grafana Alloy and SigNoz in the same round, oversized rejected requests likely also fail to increment `otelcol_receiver_refused_spans_total` (**inferred**, not measured).
