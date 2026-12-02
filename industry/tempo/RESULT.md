English | [中文](RESULT.zh-CN.md)

# Grafana Tempo Test Report

> Role: Pure distributed tracing storage backend (cost calculation is not tested per `industry/PROTOCOL.md`; focus is attribute fidelity, default OTLP receive limits, attribute truncation settings, and multi-byte Chinese UTF-8 truncation).
> Test date: 2026-12-01. Every conclusion is explicitly labeled **measured** or **inferred**.
> **Revision note**: Revised on 2026-12-01 per `industry/REVIEW-wave1.md` Section 3 review feedback: updated 2048 B default wording, inference labels, `/api/v2/traces/{id}` return behavior, log-noise qualification, and #8467 scoping.

---

## 1. Service, Versions, and Setup

- **Service and image**: `grafana/tempo:3.1.1` (latest stable, released 2026-10-21; `v3.1.1` / revision `9db7df79d` / Go `1.27.3` / `linux/arm64`)
  - Digest: `sha256:64e2fbd56d9c2b3412a4b430a58ea59e91a670b1e75f920a0c702213ad145044`
- **Deployment mode**: Tempo 3.x microservices (distributed) mode requires Kafka, but **monolithic mode (default `-target=all` + local storage) does not require Kafka**. The distributor writes directly to `live-store` via the in-process `pushLocal` callback and flushes to local `vParquet5` blocks. This test therefore ran the latest stable `grafana/tempo:3.1.1` in monolithic mode.
- **Run config**: [`tempo-default.yaml`](tempo-default.yaml)—configures only local storage (`/var/tempo/wal`, `/var/tempo/blocks`), OTLP gRPC (`0.0.0.0:4317` → host `127.0.0.1:41317`), OTLP HTTP (`0.0.0.0:4318` → host `127.0.0.1:41318`), and query HTTP API (`3200` → `127.0.0.1:41320`), with usage reporting disabled. **No rate-limit, size, or truncation defaults were changed.**
- **Key default settings read back from `/status/config` and `/metrics` on the running Tempo instance (measured)**:
  - `distributor.max_attribute_bytes`: **`2048`** (2 KiB, hardcoded default in `modules/distributor/config.go`)
  - `overrides.defaults.global.max_bytes_per_trace`: **`5000000`** (5 MB)
  - `overrides.defaults.ingestion.rate_limit_bytes`: **`30000000`** (30 MB/s); `burst_size_bytes`: **`30000000`** (30 MB)
  - `overrides.defaults.ingestion.max_traces_per_user`: **`10000`**
  - `storage.trace.block.version`: **`vParquet5`**
  - `live_store.max_trace_idle`: `5s`, `live_store.max_block_duration`: `30s`, `live_store.complete_block_timeout`: `20m0s`
  - Embedded OTLP receiver default limits (inherited from OTel Collector `otlpreceiver`, measured in Section 3): gRPC **`4 MiB` (4,194,304 B)**, HTTP **`20 MiB` (20,971,520 B)**
- **Client Python package versions** (measured resolved versions in isolated `uv` environments):
  - `anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1`
  - `opentelemetry-sdk==1.45.2`, `opentelemetry-exporter-otlp-proto-http==1.45.2`, `opentelemetry-exporter-otlp-proto-grpc==1.45.2`
  - `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`
  - `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7`
- **Repro scripts and raw outputs** (all under `industry/tempo/`):
  - `tempo-default.yaml`: Tempo default monolithic config
  - `test_llm_scenarios.py` → `raw_llm_results.json` (minimal LLM scenario set + query API and TraceQL readback)
  - `test_limits_and_payloads.py` → `raw_limits_results.json` (large payloads, 10×250 KiB batch accumulation, gRPC/HTTP/5 MB boundary probes)
  - `test_utf8_truncation.py` → `raw_utf8_results.json` (Chinese/emoji multi-byte truncation before and after flush)

---

## 2. Scenario × Instrumentation Test Results

### 2.1 Minimal LLM Scenario Set (OTLP/HTTP → `/api/traces/{id}`, `/api/v2/traces/{id}`, TraceQL `/api/search` Readback)

> Pure storage backends do not compute cost (cost column marked `N/A`). Across all 17 scenarios, Tempo stored and returned `gen_ai.usage.*` / `llm.token_count.*` attributes **100% intact**. However, because `max_attribute_bytes = 2048` by default, **prompt/input content attributes in all 17 scenarios were truncated to 2048 bytes and every JSON content attribute was corrupted**.

| Provider / Scenario | Stack | Stored / Sent Spans | Readback Token Fields (vs. Sent) | Cost | Content Attribute Truncation (2048 B) | Verdict |
|---|---|---|---|---|---|---|
| Anthropic `create/cache_write` | `openllmetry` | 2 / 2 (incl. SDK-native duplicate span, #1) | `in=1937, out=111, cache_write/creation=1900, cache_read=0` (exact match to sent and truth, but 2 copies) | N/A | `gen_ai.system_instructions` 8733→2048 B (invalid JSON) | ⚠️ Tokens lossless; duplicate span passed through; content corrupted |
| Anthropic `create/cache_read` | `openllmetry` | 2 / 2 | `in=1954, out=123, cache_read=1900, cache_write/creation=13` (exact match to sent, 2 copies) | N/A | `gen_ai.system_instructions` → 2048 B (invalid JSON) | ⚠️ Tokens lossless; duplicate span passed through; content corrupted |
| Anthropic `create_stream/cumulative` | `openllmetry` | 2 / 2 | SDK `out=123`; OpenLLMetry `out=124` (#2 passed through); all other fields match sent | N/A | `gen_ai.system_instructions` → 2048 B (invalid JSON) | ⚠️ Tokens lossless; #1/#2 passed through; content corrupted |
| Anthropic `create/thinking` | `openllmetry` | 2 / 2 | `in=29, out=800`; only SDK span carries `gen_ai.usage.reasoning.output_tokens=650` (#4 passed through); all lossless | N/A | `gen_ai.system_instructions` → 2048 B (invalid JSON) | ⚠️ Tokens lossless; #1/#4 passed through; content corrupted |
| Anthropic `create/cache_write_1h` | `openllmetry` | 2 / 2 | `in=1937, out=111, cache_write=1900`; SDK private `ephemeral_1h_input_tokens=1900` and `ephemeral_5m=0` preserved intact | N/A | `gen_ai.system_instructions` → 2048 B (invalid JSON) | ⚠️ Tokens (incl. 1h private fields) lossless; content corrupted |
| Anthropic `create/cache_write` | `openinference` | 1 / 1 | `prompt=1937, completion=111, cache_write=1900, total=2048` (exact match to truth) | N/A | `input.value` (invalid JSON) + `llm.input_messages.0...text` both truncated to 2048 B | ⚠️ Tokens lossless; 2 content attributes truncated |
| Anthropic `create/cache_read` | `openinference` | 1 / 1 | `prompt=1954, completion=123, cache_read=1900, cache_write=13, total=2077` (exact match to truth) | N/A | Same as above (2 attributes truncated to 2048 B, `input.value` invalid JSON) | ⚠️ Tokens lossless; content corrupted |
| Anthropic `create_stream/cumulative` | `openinference` | 1 / 1 | `prompt=1954, completion=123, cache_read=1900, cache_write=13, total=2077` (exact match to truth) | N/A | Same as above (2 attributes truncated to 2048 B) | ⚠️ Tokens lossless; content corrupted |
| Anthropic `create/thinking` | `openinference` | 1 / 1 | `prompt=29, completion=800, reasoning=650, total=829` (exact match to truth) | N/A | Same as above (2 attributes truncated to 2048 B) | ⚠️ Tokens lossless; content corrupted |
| Anthropic `create/cache_write_1h` | `openinference` | 1 / 1 | `prompt=1937, completion=111, cache_write=1900, total=2048` (no 1h breakdown, #8 passed through) | N/A | Same as above (2 attributes truncated to 2048 B) | ⚠️ Tokens lossless; content corrupted |
| OpenAI `chat/cached` | `openllmetry` | 1 / 1 | `in=2006, out=300, cache_read=1920, total=2306, reasoning_tokens=0` (exact match to truth) | N/A | `gen_ai.input.messages` 8828→2048 B (invalid JSON) | ⚠️ Tokens lossless; content corrupted |
| OpenAI `chat/reasoning` | `openllmetry` | 1 / 1 | `in=120, out=900, total=1020, gen_ai.usage.reasoning_tokens=640` (non-canonical key preserved verbatim) | N/A | `gen_ai.input.messages` → 2048 B (invalid JSON) | ⚠️ Tokens lossless; content corrupted |
| OpenAI `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | `{}` (no token fields, #13 passed through) | N/A | `gen_ai.input.messages` → 2048 B (invalid JSON) | ⚠️ Passed through as-is; content corrupted |
| OpenAI `chat/cached` | `openinference` | 1 / 1 | `prompt=2006, completion=300, cache_read=1920, total=2306` (exact match to truth) | N/A | `input.value` (invalid JSON) + `llm.input_messages.0.message.content` both truncated to 2048 B | ⚠️ Tokens lossless; content corrupted |
| OpenAI `chat/reasoning` | `openinference` | 1 / 1 | `prompt=120, completion=900, reasoning=640, total=1020` (exact match to truth) | N/A | Same as above (2 attributes truncated to 2048 B) | ⚠️ Tokens lossless; content corrupted |
| OpenAI `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | `{}` (no token fields, #13 passed through) | N/A | Same as above (2 attributes truncated to 2048 B) | ⚠️ Passed through as-is; content corrupted |
| Gemini `generate/thinking` | `openinference` | 1 / 1 | `prompt=120, completion=900, reasoning=640, total=1020` (exact match to truth) | N/A | `input.value` (invalid JSON) + `llm.input_messages.0.message.content` (8700→2048 B) | ⚠️ Tokens lossless; content corrupted |

### 2.2 Large Payloads, Batch Accumulation, and Receive Limits (Default Config)

| Test Scenario | Protocol | Processor | Stack | Stored / Sent Spans | Max Stored Attr Bytes | Client Duration | Error / Result |
|---|---|---|---|---|---|---|---|
| `payload/text_2m` (small/2M/small) | gRPC | Simple | `openllmetry` | ✅ 6 / 6 | 2048 B | 1.89 s | No error; 2 MB attribute truncated to 2048 B |
| `payload/text_8m` (small/8M/small) | gRPC | Simple | `openllmetry` | ❌ **5 / 6** | 2048 B | 8.77 s | Large span rejected: `RESOURCE_EXHAUSTED` (`8009902 vs. 4194304`), client retries block ~7 s |
| `payload/text_2m` | gRPC | Batch | `openllmetry` | ✅ 6 / 6 | 2048 B | 1.10 s | No error |
| `payload/text_8m` | gRPC | **Batch** | `openllmetry` | ❌ **0 / 6** | — | 9.24 s | **Entire batch lost**: `RESOURCE_EXHAUSTED` (`8031372 vs. 4194304`) |
| `payload/text_2m` | gRPC | Simple / Batch | `openinference` | ✅ 3 / 3 | 2048 B | 1.55 / 1.15 s | No error (~4.02 MB under 4 MiB limit) |
| `payload/text_8m` | gRPC | Simple | `openinference` | ❌ **2 / 3** | 2048 B | 9.07 s | Large span rejected: `RESOURCE_EXHAUSTED` (`16019675 vs. 4194304`) |
| `payload/text_8m` | gRPC | **Batch** | `openinference` | ❌ **0 / 3** | — | 8.67 s | **Entire batch lost**: `RESOURCE_EXHAUSTED` (`16058372 vs. 4194304`) |
| `payload/text_2m` & `text_8m` | HTTP | Simple / Batch | `openllmetry` & `openinference` | ✅ All stored (6/6, 3/3) | 2048 B | 1.04–1.47 s | All < 20 MiB pass HTTP check, then truncated to 2048 B by distributor |
| Batch `10 × 250 KiB` | gRPC | **Batch** | `openinference` | ❌ **0 / 10** | — | 8.45 s | **Entire batch lost**: two copies of content exceed 4 MiB (`5138426 vs. 4194304`) |
| Batch `10 × 250 KiB` | gRPC | Batch | `openllmetry` | ✅ 20 / 20 | 2048 B | 1.62 s | Single copy ~2.5 MB under 4 MiB; all arrived |
| Batch `10 × 250 KiB` | HTTP | Batch | `openinference` / `openllmetry` | ✅ 10 / 10, 20 / 20 | 2048 B | 1.44 / 1.35 s | All arrived; attributes truncated to 2048 B |
| Single-attr boundary `3.9 MiB` / `4.1 MiB` | gRPC | Simple | synthetic | ✅ 1/1 / ❌ 0/1 | 2048 B / — | — | `4.1 MiB` rejected: `4250327 vs. 4194304` |
| Single-attr boundary `19 MiB` / `21 MiB` | HTTP | Simple | synthetic | ✅ 1/1 / ❌ 0/1 | 2048 B / — | — | `19 MiB` truncated and stored; `21 MiB` rejected: `code: 400, reason: Bad Request` |
| Raw HTTP body `20 MiB` / `20 MiB + 1 B` | HTTP | raw POST | synthetic | Reaches protobuf parse / ❌ rejected | — | — | `20,971,521 B` exact error: `http: request body too large` |
| Multi-attr truncation bypass `3 MB` (1500×2000 B) / `6 MB` (3000×2000 B) | HTTP | Simple | synthetic | ✅ 1/1 / ❌ **0/1** | 2000 B / — | — | **Client gets HTTP 200 with no error**; server `live-store` silently drops via `max_bytes_per_trace=5000000` (`TRACE_TOO_LARGE`) |

### 2.3 Chinese / Multi-Byte UTF-8 Truncation Tests (#8467 Measured)

| Scenario | Raw UTF-8 Bytes | Cut Point (2048 B) | Raw Protobuf Valid UTF-8? | JSON API Tail & Mojibake | Valid JSON? | Flushed Parquet (`vParquet5`) |
|---|---|---|---|---|---|---|
| `zh_cut_2bytes` (`"中" * 1000`) | 3000 B | Leftover `0xE4 0xB8` (2/3 bytes) | ❌ Invalid (`bytes in position 2046-2047`) | `...中中中` (2 × `U+FFFD`, 2052 B) | N/A | Tempo query returns HTTP 200 with ``; direct `pyarrow` read raises `UnicodeDecodeError` |
| `zh_cut_1byte` (`"a" + "中" * 1000`) | 3001 B | Leftover `0xE4` (1/3 bytes) | ❌ Invalid (`byte 0xe4 in position 2047`) | `...中中中` (1 × `U+FFFD`, 2050 B) | N/A | Same as above |
| `zh_exact_boundary` (`"ab" + "中" * 1000`) | 3002 B | Exact char boundary | ✅ Valid | `...中中中` (0 × `U+FFFD`, 2048 B) | N/A | Normal |
| `emoji_cut_3bytes` (`"a" + "😀" * 600`) | 2401 B | Leftover `0xF0 0x9F 0x98` (3/4 bytes) | ❌ Invalid (`bytes in position 2045-2047`) | `...😀😀` (3 × `U+FFFD`, 2054 B) | N/A | Same as above (`pyarrow` raises `UnicodeDecodeError`) |
| `zh_json_prompt` (`ensure_ascii=False`) | 6675 B | Leftover `0xE7 0xB3` (2/3 bytes) | ❌ Invalid (`bytes in position 2046-2047`) | `...链路追踪` (2 × `U+FFFD`) | ❌ Invalid JSON | Same as above |
| Real Chinese LLM prompt × `openinference` | 4572 B (prompt) | `input.value` leftover `0xE5`; `llm.input_messages.1.message.content` leftover 2 bytes | ❌ Invalid (`byte 0xe5 in position 2047`) | `input.value` tail `...大模型`; `message.content` tail `...在处理` | ❌ `input.value` invalid JSON | Tokens (`prompt=1954, completion=123`) intact; flushed `data.parquet` cannot be decoded by `pyarrow` |
| Real Chinese LLM prompt × `openllmetry` | 4572 B (prompt) | Python `json.dumps` defaults to `ensure_ascii=True`, cut mid-escape `\u8ff` | ✅ Valid (pure ASCII escapes) | No ``, tail `'ef\\u89c2\\u6d4b\\u6027\\u8ff'` | ❌ Invalid JSON + broken escape | Tokens intact; JSON unparseable |

---

## 3. Findings

### Finding 1: Token attributes are preserved 100% intact and searchable via TraceQL; duplicate spans are not deduplicated (measured)
- Across all 17 minimal LLM scenarios, every `gen_ai.usage.*`, `llm.token_count.*`, and Anthropic SDK private TTL attribute (`anthropic.usage.cache_creation.ephemeral_5m_input_tokens`, `ephemeral_1h_input_tokens`) read back via `/api/traces/{id}` and `/api/v2/traces/{id}` matched the in-memory exporter **100%**.
- TraceQL `/api/search` supports filtering by token attributes (measured after flush: `{span.gen_ai.usage.input_tokens > 0}` matched 15, `{span.gen_ai.usage.cache_read.input_tokens > 0}` matched 6, `{span.gen_ai.usage.cache_write.input_tokens > 0}` matched 5, `{span.gen_ai.usage.reasoning.output_tokens > 0}` matched 1, `{span.llm.token_count.prompt > 0}` matched 11, `{span.llm.token_count.completion_details.reasoning > 0}` matched 3).
- As a pure storage backend, Tempo does not deduplicate Anthropic SDK-native spans against OpenLLMetry spans (all 5 Anthropic OpenLLMetry scenarios were stored as 2 separate traces).

### Finding 2: Tempo truncates every attribute to 2048 bytes by default (documented default for memory control), almost inevitably truncating LLM prompts/messages and breaking JSON (measured + inferred)
- Measured: Tempo 3.1.1 defaults `distributor.max_attribute_bytes` to **`2048` bytes** (`/status/config` matches `modules/distributor/config.go:84`), applied unconditionally at the distributor ingress in monolithic mode (`pushLocal`). Note that 2048 bytes is a documented Tempo default, recommended in its troubleshooting guide (*Troubleshoot out-of-memory errors*) to prevent querier OOM. It is a memory-control vs. content-completeness trade-off, but **too small for LLM prompt/message content**.
- **Silent to the sender; rate-limited server warning and metric (measured)**: All 17/17 minimal scenarios (mocks include an ~8.7 KB system prompt) triggered truncation (`tempo_distributor_attributes_truncated_total{scope="span",tenant="single-tenant"} 34`). OTLP ingestion returns success (the sender gets no signal), while the server increments metrics and logs a rate-limited warning:
  ```text
  level=warn caller=rate_limited_logger.go:38 msg="attributes truncated" tenant=single-tenant total_truncated=1 max_size_bytes=2048 example_scope=span example_name=gen_ai.system_instructions example_field=value example_orig_size=8733
  ```
- **Inferred**: 2048 bytes is roughly 500 English tokens (~680 Chinese characters). Production system prompts and chat histories will almost always exceed this limit.
- All JSON-encoded content attributes (OpenLLMetry `gen_ai.system_instructions` and `gen_ai.input.messages`; OpenInference `input.value`) become **100% invalid JSON that fails `json.loads()`** after truncation. Numeric token attributes (`intValue`) are unaffected (measured).

### Finding 3: Attribute truncation is not UTF-8 safe—3.x monolithic mode is also affected, producing mojibake and corrupted Parquet files on Chinese prompts (measured; supplement to upstream #8467)
- Upstream issue [grafana/tempo#8467](https://github.com/grafana/tempo/issues/8467) (opened 2026-11-19, still **`open`** as of 2026-12-01; fix PR [#8474](https://github.com/grafana/tempo/pull/8474) `fix(distributor): truncate attributes on UTF-8 character boundaries` still **`open`** and unmerged) assumed truncation affected only the distributed Kafka write path (since 2.x gRPC → ingester bypassed that code). In v3.1.1, `processAttributes` in `modules/distributor/distributor.go` still performs a raw byte slice:
  ```go
  if len(value.StringValue) > maxAttrSize {
      value.StringValue = value.StringValue[:maxAttrSize]
  }
  ```
- **Measured results (supplementing #8467: 3.x monolithic `pushLocal` also triggers this and writes invalid Parquet)**:
  1. **Raw Protobuf API contains invalid UTF-8**: `/api/v2/traces/{id}` (`Accept: application/protobuf`) returns 2048-byte strings ending with incomplete multi-byte sequences. Python UTF-8 decoding raises exact errors:
     - `zh_cut_2bytes`: `UnicodeDecodeError: 'utf-8' codec can't decode bytes in position 2046-2047: unexpected end of data` (trailing bytes `...e4b8`)
     - `zh_cut_1byte`: `UnicodeDecodeError: 'utf-8' codec can't decode byte 0xe4 in position 2047: unexpected end of data`
     - `emoji_cut_3bytes`: `UnicodeDecodeError: 'utf-8' codec can't decode bytes in position 2045-2047: unexpected end of data` (trailing bytes `...f09f98`)
     - Real OpenInference Chinese prompt: `UnicodeDecodeError: 'utf-8' codec can't decode byte 0xe5 in position 2047: unexpected end of data`
  2. **JSON API readback shows `` (`U+FFFD`) mojibake**: Go JSON marshaling replaces each invalid trailing byte with a 3-byte `U+FFFD` (`efbfbd`), adding 1–2 `` to Chinese prompts (3 `` for 4-byte emoji) and even expanding total UTF-8 length to 2050–2054 B. In a real OpenInference call, `input.value` becomes `...需要关注属性截断与多字节字符编码边界问题。大模型` (invalid JSON + mojibake) and `llm.input_messages.1.message.content` becomes `...大模型可观测性追踪平台在处理` (mojibake).
  3. **OpenLLMetry comparison**: OpenLLMetry uses Python's default `json.dumps(..., ensure_ascii=True)`, escaping Chinese characters to ASCII `\uXXXX`. This avoids invalid UTF-8 / ``, but still cuts mid-escape (`...\u8ff`) and corrupts JSON.
  4. **Flushed `vParquet5` file is corrupted**: After flushing (`completed block`), reading `/var/tempo/blocks/single-tenant/<blockID>/data.parquet` with `pyarrow.parquet.ParquetFile.read().to_pylist()` crashes immediately with the exact error from #8467:
     ```text
     UnicodeDecodeError: 'utf-8' codec can't decode bytes in position 2045-2047: unexpected end of data
     ```
  5. **Difference from distributed symptom in #8467**: Under monolithic local storage—whether querying `live-store` pre-flush, post-flush, or from a fresh read-only Tempo instance reading `data.parquet` directly without the `live-store` WAL (`inspected_bytes=178185`)—Tempo's own `/api/v2/traces/{id}` still returns HTTP 200 with `` in the trace rather than an empty `{"trace":{}}`. **Inferred**: The completely unreadable trace symptom in #8467 requires the distributed Kafka → `block-builder` path or a strict-UTF-8 cross-service read path; however, even in monolithic mode, mojibake and invalid-UTF-8 Parquet blocks are persisted to disk.

### Finding 4: Default OTLP receive limits are gRPC 4 MiB / HTTP 20 MiB; exceeding them drops entire batches with no relevant server logs (measured)
- Tempo embeds OTel Collector's `otlpreceiver`, matching `otelcol-contrib` (#21, #22) defaults:
  - **OTLP/gRPC 4 MiB (4,194,304 B)**: `payload/text_8m` under `BatchSpanProcessor` drops the entire batch (OpenLLMetry 0/6, OpenInference 0/3); `10 × 250 KiB` medium prompts under OpenInference accumulate to 5.14 MB and drop the entire batch (0/10). Exact client error:
    ```text
    Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:41317, retrying in 0.98s. Error details: grpc: received message larger than max (5138426 vs. 4194304)
    ```
    (With `SimpleSpanProcessor`, an oversized span also triggers client backoff retries, stretching call duration from ~1.5 s to ~8.8–9.1 s.)
  - **OTLP/HTTP 20 MiB (20,971,520 B)**: Measured `20,971,520 B` passes the size check; `20,971,521 B` fails with exact error:
    ```text
    HTTP 400: http: request body too large
    ```
    The OTel Python HTTP exporter logs only: `Failed to export spans batch code: 400, reason: Bad Request`.
- **No relevant server logs on rejection**: Under Tempo's default `log_level: info`, none of the rejected gRPC (`> 4 MiB`) or HTTP (`> 20 MiB`) requests produce any error or warning line in `docker logs` (note: Tempo 3.1.1 monolithic default config periodically logs unrelated background noise `level=error ... "error calling scheduler" ... no jobs found`).

### Finding 5: `max_attribute_bytes` runs before `max_bytes_per_trace` (5 MB); multi-attribute/large traces over 5 MB are silently dropped after HTTP 200 (measured)
- **Measured order**: Single-attribute 19 MiB spans and OpenInference 16 MB `payload/text_8m` spans sent over OTLP/HTTP were stored successfully (1/1, 3/3) without tripping the default `max_bytes_per_trace = 5,000,000`, because the distributor truncates large string attributes to 2048 B before `live-store` measures trace size.
- **Silent drop when bypassing single-attribute truncation**: Sending a single trace with 3000 attributes of 2000 B each (total 6,051,316 B > 5,000,000 B) over OTLP/HTTP:
  - **The OTLP client receives HTTP 200 (`{"partialSuccess":{}}`) with zero stderr errors**.
  - On readback, legacy `/api/traces/{id}` returns `404` (0/1), while `/api/v2/traces/{id}` returns **`HTTP 200` + `{"trace":{},"metrics":{}}`** (measured in review rerun—note that this empty v2 response looks identical to the #8467 symptom `{"trace":{}}`, which can mislead debugging). Server logs and metrics record the drop:
    ```text
    level=warn caller=rate_limited_logger.go:38 tenant=single-tenant msg=TRACE_TOO_LARGE max=5000000 traceSz=6051316 totalSize=6051316 trace=0f4de230ca348f3b16dcaf7b08b0fe4d insight=true
    tempo_discarded_spans_total{reason="trace_too_large",tenant="single-tenant"} 1
    ```
- **Inferred impact**: For multi-turn / tool-heavy agent traces (or when `max_attribute_bytes` is raised), any trace exceeding 5 MB will be silently dropped after ingestion with zero client visibility.

### Finding 6: TraceQL search exhibits a `live-store` flush delay (measured)
- Within 1–2 seconds of ingestion, `/api/traces/{id}` and `/api/v2/traces/{id}` return the trace immediately, while `/api/search` (TraceQL) returns 0 hits. Once `live-store` finishes flushing the block (default `max_block_duration: 30s`), the same TraceQL query matches all 28 traces.

---

## 4. Limitations of This Test

1. **No distributed Kafka cluster**: Per protocol, this test used monolithic mode with local storage rather than a distributed Kafka + `block-builder` + standalone `querier` topology. It therefore did not reproduce the distributed "query returns empty `{"trace":{}}`" failure from #8467 (it reproduced the underlying invalid-UTF-8 writes, `` mojibake, and `pyarrow` `data.parquet` decoding crash).
2. **OpenLIT not tested**: Skipped per `PROTOCOL.md` because it requires `--override`; tested only `openllmetry` and `openinference` for the minimal scenario set.
3. **Rate limits and multi-tenancy not tested**: Single-process serial sends did not approach default `ingestion_rate_limit_bytes` (30 MB/s) or `max_traces_per_user` (10,000).
4. **Grafana UI rendering not tested**: Verified only via Tempo HTTP API (JSON / Protobuf) and TraceQL, without observing truncated invalid JSON and `` rendering in Grafana UI.
5. **Modified `max_attribute_bytes` not tested** (e.g., raising to 64 KB or setting to 0): This test focused on default configuration behavior.
