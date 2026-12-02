English | [中文](RESULT.zh-CN.md)

# Grafana Alloy Test Results (`industry/alloy`)

## 1. Service, Versions, and Setup (All measured)

- **Service**: Grafana Alloy (Grafana's official OpenTelemetry Collector distribution)
- **Docker image**: `grafana/alloy:latest`
  - **Version**: `v1.22.0` (revision `3e1d273`, build date `2026-11-13T03:31:34Z`, `go1.27.3`, `linux/arm64`)
  - **Digest**: `grafana/alloy@sha256:9acc2529bc1edb7f5b2bd801dd8334ebc80c158e3a9e5526ecd7c9a273d43189`
- **Client dependency versions** (measured in an isolated `uv` environment):
  - `anthropic`: `2.15.0`
  - `opentelemetry-sdk`: `1.45.2`
  - `opentelemetry-exporter-otlp-proto-grpc`: `1.45.2` (default `compression=0`, uncompressed)
  - `opentelemetry-exporter-otlp-proto-http`: `1.45.2` (default `Compression.NONE`, uncompressed)
  - `openinference-instrumentation-anthropic`: `3.3.9`
  - `opentelemetry-instrumentation-anthropic` (OpenLLMetry): `0.63.1`
  - `grpcio`: `1.86.0`
- **Runtime setup and config files** (all in `industry/alloy/`):
  - Container name prefix `ind-alloy-`, with all port mappings in `41400-41499`: OTLP/gRPC `127.0.0.1:41417 -> 4317`, OTLP/HTTP `127.0.0.1:41418 -> 4318`, Alloy HTTP/metrics `127.0.0.1:41434 -> 12345`. Mock servers use `41450` (Anthropic), `41451` (OpenAI), and `41452` (Gemini). A local OTLP/HTTP JSON sink listens on `0.0.0.0:41460`.
  - **`alloy-default.alloy`**: Default `otelcol.receiver.otlp` config with only `grpc { endpoint = "0.0.0.0:4317" }` and `http { endpoint = "0.0.0.0:4318" }`. **Does not set** `max_recv_msg_size` or `max_request_body_size`. Forwards to both `otelcol.exporter.otlphttp` (`encoding = "json"`, pointing to the local sink for exact `spanId` and attribute comparison) and `otelcol.exporter.debug` (`verbosity = "basic"`, `sampling_initial = 1000`, `sampling_thereafter = 1`). Because `otelcol.exporter.debug` is at `experimental` stability, Alloy is started with `--stability.level=experimental`.
  - **`alloy-default-ga.alloy`**: Pure-GA control config (removes `otelcol.exporter.debug`, omits `--stability.level=experimental`) to verify that the experimental flag does not affect default limits or silent logging.
  - **`alloy-64mib.alloy`**: Control config setting only `grpc.max_recv_msg_size` and `http.max_request_body_size` to `"64MiB"`.
- **Reproduce command**:
  ```bash
  cd <tracecheck-repo-root>
  python3 industry/alloy/run_experiment.py --part all
  ```
  Raw data is saved in `industry/alloy/raw_results.json`.

---

## 2. Scenario × Instrumentation Summary Tables (All measured)

Grafana Alloy is a telemetry collector and forwarder. It does not store data or compute cost (the Cost column is marked `N/A`). Tests therefore focus on **default size limits, whole-batch loss, silent logs and metrics, and passthrough behavior for attributes and duplicate spans on normal LLM spans**.

### 2.1 Experiment A: Single Large Span (Reproducing README Finding #21; 3 Calls per Scenario: Small / Large / Small)

| Scenario ID | Alloy Config | Protocol | Processor | Instrumentation | Expected Spans (In-Process) | Spans Forwarded by Alloy (Sink / Debug) | Survival Breakdown (Before / Large / After) | Alloy Error Log Lines | Client-Side Error Summary | Verdict |
|---|---|---|---|---|---:|---:|---|---:|---|---|
| `default-grpc-simple-2m` | Default | gRPC | Simple | `openinference` | 3 | 3 / 3 | Survived / Survived / Survived | 0 | None | ✅ Pass (single span ~4.02 MB < 4 MiB) |
| `default-grpc-simple-8m` | Default | gRPC | Simple | `openinference` | 3 | **2 / 2** | Survived / **Dropped** / Survived | 0 | `RESOURCE_EXHAUSTED (16019667 vs. 4194304)` | ❌ Large span rejected; Alloy log silent |
| `default-grpc-batch-2m` | Default | gRPC | Batch | `openinference` | 3 | 3 / 3 | Survived / Survived / Survived | 0 | None | ✅ Pass |
| `default-grpc-batch-8m` | Default | gRPC | **Batch** | `openinference` | 3 | **0 / 0** | **Dropped / Dropped / Dropped** | 0 | `RESOURCE_EXHAUSTED (16058365 vs. 4194304)` | ❌ **Whole batch dropped** (2 normal small calls in the same batch lost); Alloy log silent |
| `default-ga-grpc-batch-8m` | Default (pure GA) | gRPC | **Batch** | `openinference` | 3 | **0 / —** | **Dropped / Dropped / Dropped** | 0 | `RESOURCE_EXHAUSTED (16058368 vs. 4194304)` | ❌ Identical to the debug-exporter run |
| `default-grpc-batch-8m-ollm` | Default | gRPC | **Batch** | `openllmetry` | 6 (incl. 3 native SDK) | **0 / 0** | All 6 **dropped** | 0 | `RESOURCE_EXHAUSTED (8031372 vs. 4194304)` | ❌ 8 MB span takes down 5 small spans in the same batch; whole batch dropped |
| `64mib-grpc-simple-8m` | `64MiB` control | gRPC | Simple | `openinference` | 3 | 3 / 3 | Survived / Survived / Survived | 0 | None | ✅ All pass after raising `max_recv_msg_size` |
| `64mib-grpc-batch-8m` | `64MiB` control | gRPC | Batch | `openinference` | 3 | 3 / 3 | Survived / Survived / Survived | 0 | None | ✅ All pass after raising `max_recv_msg_size` |
| `default-http-simple-2m` | Default | HTTP | Simple | `openinference` | 3 | 3 / 3 | Survived / Survived / Survived | 0 | None | ✅ Pass (< 20 MiB) |
| `default-http-simple-8m` | Default | HTTP | Simple | `openinference` | 3 | 3 / 3 | Survived / Survived / Survived | 0 | None | ✅ Pass (~16.0 MB < 20 MiB) |
| `default-http-batch-2m` | Default | HTTP | Batch | `openinference` | 3 | 3 / 3 | Survived / Survived / Survived | 0 | None | ✅ Pass |
| `default-http-batch-8m` | Default | HTTP | Batch | `openinference` | 3 | 3 / 3 | Survived / Survived / Survived | 0 | None | ✅ Pass (~16.06 MB < 20 MiB) |
| `default-http-batch-8m-ollm` | Default | HTTP | Batch | `openllmetry` | 6 | 6 / 6 | All 6 survived | 0 | None | ✅ Pass (~8.03 MB < 20 MiB) |

#### 2.1.1 OTLP/HTTP Default Request Body Limit Boundary Probe (`alloy-default.alloy`, Uncompressed POST `/v1/traces`)

| Request Body Bytes | Equivalent Size | HTTP Status | Verbatim Alloy Response | Alloy Error Log Lines |
|---:|---|---:|---|---:|
| `4,194,304 B` | 4 MiB | `200` | `{"partialSuccess":{}}` | 0 |
| `16,777,216 B` | 16 MiB | `200` | `{"partialSuccess":{}}` | 0 |
| `20,971,520 B` | **20 MiB (exact)** | `200` | `{"partialSuccess":{}}` | 0 |
| `20,971,521 B` | **20 MiB + 1 B** | **`400`** | `{"code":3,"message":"http: request body too large"}` | 0 |
| `22,020,096 B` | 21 MiB | **`400`** | `{"code":3,"message":"http: request body too large"}` | 0 |

---

### 2.2 Experiment B: BatchSpanProcessor Batch Accumulation (Reproducing README Finding #22, Default Alloy Config)

Single-call ground truth (`cache_read`): 1,954 input tokens, 123 output tokens, 2,077 total tokens.

| Scenario ID | Instrumentation | Protocol | Call Scale | Mitigation | In-Process Spans (Avg Bytes/Span) | Spans Forwarded by Alloy (Sink / Debug) | Forwarded Tokens / Expected Tokens | Alloy Error Log Lines | Client-Side Error Summary | Verdict |
|---|---|---|---|---|---:|---:|---:|---:|---|---|
| `oi-10x250k-grpc-default` | `openinference` | gRPC | 10 × 250 KiB | None (default) | 10 (512,897 B) | **0 / 0** | **0** / 20,770 | 0 | `RESOURCE_EXHAUSTED (5138431 vs. 4194304)` | ❌ **Whole batch dropped** (each span is only 12% of limit; batch exceeds 4 MiB) |
| `oi-10x250k-http-default` | `openinference` | HTTP | 10 × 250 KiB | None (default) | 10 (512,897 B) | 10 / 10 | 20,770 / 20,770 | 0 | None | ✅ Pass (~5.13 MB < 20 MiB) |
| `ollm-10x250k-grpc-default` | `openllmetry` | gRPC | 10 × 250 KiB | None (default) | 20 (256,313 B) | 20 / 20 | 41,540 / 41,540 (incl. SDK 2×) | 0 | None | ✅ Pass (~2.56 MB < 4 MiB, but SDK duplicate spans remain) |
| `ollm-20x250k-grpc-default` | `openllmetry` | gRPC | 20 × 250 KiB | None (default) | 40 (256,313 B) | **0 / 0** | **0** / 83,080 | 0 | `RESOURCE_EXHAUSTED (5153259 vs. 4194304)` | ❌ **Whole batch dropped** (20 calls accumulate to ~5.15 MB > 4 MiB) |
| `ollm-10x250k-http-default` | `openllmetry` | HTTP | 10 × 250 KiB | None (default) | 20 (256,313 B) | 20 / 20 | 41,540 / 41,540 | 0 | None | ✅ Pass |
| `oi-45x250k-http-default` | `openinference` | **HTTP** | **45 × 250 KiB** | None (default) | 45 (512,898 B) | **0 / 0** | **0** / 93,465 | 0 | `Failed to export spans batch code: 400, reason: Bad Request` | ❌ **Whole batch dropped over HTTP too** (~23.08 MB > 20 MiB); log silent |
| `oi-10x250k-grpc-gzip` | `openinference` | gRPC | 10 × 250 KiB | `gzip` compression | 10 (512,898 B) | **0 / 0** | **0** / 20,770 | 0 | `RESOURCE_EXHAUSTED (after decompression larger than max 4194304)` | ❌ **gzip ineffective**: Alloy checks the 4 MiB limit after decompression |
| `oi-40x100k-grpc-attr100k` | `openinference` | gRPC | 40 × 100 KiB | `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000` | 40 (200,701 B) | **0 / 0** | **0** / 83,080 | 0 | `RESOURCE_EXHAUSTED (8065041 vs. 4194304)` | ❌ **Attribute truncation ineffective**: 40 spans × 200 KB = ~8.06 MB, still over limit |
| `oi-10x250k-grpc-bsp5` | `openinference` | gRPC | 10 × 250 KiB | `OTEL_BSP_MAX_EXPORT_BATCH_SIZE=5` | 10 (512,898 B) | 10 / 10 (split into 2 batches: `[5, 5]`) | 20,770 / 20,770 | 0 | None | ✅ Effective (~2.56 MB per batch < 4 MiB) |
| `oi-10x250k-grpc-nocontent` | `openinference` | gRPC | 10 × 250 KiB | Content capture disabled | 10 (**140 B**) | 10 / 10 | 20,770 / 20,770 | 0 | None | ✅ Effective (single span shrinks 3,663×) |

---

### 2.3 Experiment C: OTLP Passthrough Fidelity on Standard LLM Scenarios (PROTOCOL.md Items 1–3, Default Alloy Config + gRPC Batch)

| Provider | Scenario | Instrumentation | Emitted Spans | Spans Forwarded by Alloy | Forwarded Token Fields (vs. Truth) | Cost | Verdict |
|---|---|---|---:|---:|---|---|---|
| Anthropic | `create/cache_write` | `openllmetry` | 2 (SDK + OLLM) | 2 | SDK: `in=1937, cw=1900, cr=0, out=111`; OLLM: `in=1937, cache_creation=1900, cr=0, out=111` | N/A | ⚠️ 100% exact attribute passthrough; Alloy does not deduplicate (#1 duplicate spans passed through as-is) |
| Anthropic | `create/cache_read` | `openllmetry` | 2 | 2 | SDK: `in=1954, cw=13, cr=1900, out=123`; OLLM: `in=1954, cache_creation=13, cr=1900, out=123` | N/A | ⚠️ Exact passthrough, no deduplication |
| Anthropic | `create_stream/cumulative` | `openllmetry` | 2 | 2 | SDK: `in=1954, out=123`; OLLM: `in=1954, out=124` (preserves #2's +1) | N/A | ⚠️ Exact passthrough, no deduplication |
| Anthropic | `create/thinking` | `openllmetry` | 2 | 2 | SDK: `in=29, out=800, reasoning=650`; OLLM: `in=29, out=800` (no reasoning) | N/A | ⚠️ Exact passthrough, no deduplication |
| Anthropic | `create/cache_write_1h` | `openllmetry` | 2 | 2 | SDK private TTL fields `ephemeral_1h_input_tokens=1900` / `5m=0` preserved intact | N/A | ⚠️ Exact passthrough (private TTL attributes retained), no deduplication |
| Anthropic | `create/cache_write_mixed` | `openllmetry` | 2 | 2 | SDK private TTL fields `ephemeral_5m=400`, `1h=1500` preserved intact | N/A | ⚠️ Exact passthrough, no deduplication |
| Anthropic | `create/cache_write` | `openinference` | 1 | 1 | `prompt=1937, cw=1900, completion=111, total=2048` (matches truth) | N/A | ✅ 100% exact passthrough |
| Anthropic | `create/cache_read` | `openinference` | 1 | 1 | `prompt=1954, cr=1900, cw=13, completion=123, total=2077` (matches truth) | N/A | ✅ 100% exact passthrough |
| Anthropic | `create_stream/cumulative` | `openinference` | 1 | 1 | `prompt=1954, cr=1900, cw=13, completion=123, total=2077` (matches truth) | N/A | ✅ 100% exact passthrough |
| Anthropic | `create/thinking` | `openinference` | 1 | 1 | `prompt=29, completion=800, reasoning=650, total=829` (matches truth) | N/A | ✅ 100% exact passthrough |
| Anthropic | `create/cache_write_1h` | `openinference` | 1 | 1 | `prompt=1937, cw=1900, completion=111, total=2048` (no 1h split in instrumentor) | N/A | ✅ Exact passthrough (#8 originates in instrumentor) |
| Anthropic | `create/cache_write_mixed` | `openinference` | 1 | 1 | `prompt=1937, cw=1900, completion=111, total=2048` | N/A | ✅ Exact passthrough |
| OpenAI | `chat/cached` | `openllmetry` | 1 | 1 | `in=2006, cr=1920, out=300, total=2306, reasoning_tokens=0` | N/A | ✅ Exact passthrough |
| OpenAI | `chat/reasoning` | `openllmetry` | 1 | 1 | `in=120, out=900, total=1020, reasoning_tokens=640` (non-standard key passed through as-is) | N/A | ✅ Exact passthrough |
| OpenAI | `chat_stream_no_usage/cached` | `openllmetry` | 1 | 1 | `{}` (empty usage passed through as-is) | N/A | ✅ Exact passthrough |
| OpenAI | `async_chat/cached` | `openllmetry` | 1 | 1 | `in=2006, cr=1920, out=300, total=2306` | N/A | ✅ Exact passthrough |
| OpenAI | `chat/cached` | `openinference` | 1 | 1 | `prompt=2006, cr=1920, completion=300, total=2306` (matches truth) | N/A | ✅ 100% exact passthrough |
| OpenAI | `chat/reasoning` | `openinference` | 1 | 1 | `prompt=120, completion=900, reasoning=640, total=1020` (matches truth) | N/A | ✅ 100% exact passthrough |
| OpenAI | `chat_stream_no_usage/cached` | `openinference` | 1 | 1 | `{}` | N/A | ✅ Exact passthrough |
| OpenAI | `async_chat/cached` | `openinference` | 1 | 1 | `prompt=2006, cr=1920, completion=300, total=2306` | N/A | ✅ 100% exact passthrough |
| Gemini | `generate/thinking` | `openinference` | 1 | 1 | `prompt=120, completion=900, reasoning=640, total=1020` (matches truth) | N/A | ✅ 100% exact passthrough |
| Gemini | `async_generate/thinking` | `openinference` | 1 | 1 | `prompt=120, completion=900, reasoning=640, total=1020` (matches truth) | N/A | ✅ 100% exact passthrough |

---

## 3. Core Findings (Each Labeled `measured` or `inferred`)

### Finding 1 [measured]: Grafana Alloy inherits upstream OTel Collector's exact default receive limits — 4 MiB for OTLP/gRPC and 20 MiB for OTLP/HTTP
- With no limits configured on `otelcol.receiver.otlp`, the hard cap on gRPC (port 4317) is exactly **`4,194,304 B` (4 MiB)** and on HTTP (port 4318) is exactly **`20,971,520 B` (20 MiB)**.
- Raising only `max_recv_msg_size` to `"64MiB"` lets `payload/text_8m` (~16 MB) pass `3 / 3` with zero errors under both Simple and Batch processors. This confirms the default rejection comes entirely from `otelcol.receiver.otlp` defaults.
- **Verbatim error (gRPC single 8 MB span, Simple)**:
  ```text
  Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:41417, retrying in 1.02s. Error details: grpc: received message larger than max (16019667 vs. 4194304)
  Failed to export traces to 127.0.0.1:41417, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (16019667 vs. 4194304)
  ```
- **Verbatim error (HTTP 20 MiB + 1 B boundary probe)**:
  ```text
  HTTP 400
  {"code":3,"message":"http: request body too large"}
  ```

### Finding 2 [measured]: A single large span or a batch of medium prompts (10×250 KiB) under BatchSpanProcessor causes silent whole-batch loss over both gRPC and HTTP
- **Single large span takes down small spans in the same batch (reproducing #21)**:
  - `openinference` + `payload/text_8m` + Batch + gRPC: `0 / 3` (the 2 normal small calls before and after in the same batch are also lost).
  - `openllmetry` + `payload/text_8m` + Batch + gRPC: `0 / 6` (3 small native SDK spans and 2 normal call spans are all lost along with it).
  - Verbatim error (`default-grpc-batch-8m`):
    ```text
    Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:41417, retrying in 0.87s. Error details: grpc: received message larger than max (16058365 vs. 4194304)
    Failed to export traces to 127.0.0.1:41417, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (16058365 vs. 4194304)
    ```
- **Batch accumulation of medium prompts exceeds limit (reproducing #22)**:
  - `openinference` 10 × 250 KiB over default gRPC: each span is ~513 KB (only 12% of the 4 MiB cap), but 10 spans combined in one batch reach `5,138,431 B`. The whole batch is rejected: **`0 / 10`** received (all 20,770 tokens lost). Client backoff retries on `RESOURCE_EXHAUSTED` also stall shutdown (`shutdown_elapsed_s = 7.836s` vs. `0.019s` for normal HTTP).
    ```text
    Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:41417, retrying in 0.88s. Error details: grpc: received message larger than max (5138431 vs. 4194304)
    Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:41417, retrying in 4.59s. Error details: grpc: received message larger than max (5138431 vs. 4194304)
    Failed to export traces to 127.0.0.1:41417, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (5138431 vs. 4194304)
    ```
  - `openllmetry` 10 × 250 KiB (stores one copy of content, ~2.56 MB total) barely passes over gRPC (`20 / 20`). At 20 × 250 KiB (`5,153,259 B` total), the whole batch drops to zero (**`0 / 40`**).
- **OTLP/HTTP 20 MiB batch accumulation whole-batch loss (first measurement confirming the prior README #21/#22 inference)**:
  - `openinference` 45 × 250 KiB over default OTLP/HTTP: 45 spans total ~23.08 MB > 20 MiB. Result: **`0 / 45`** received (all 93,465 tokens lost).
  - Verbatim error (`oi-45x250k-http-default`):
    ```text
    Failed to export spans batch code: 400, reason: Bad Request
    ```
  - Unlike gRPC, the OTel Python HTTP exporter does not retry `400 Bad Request` (`shutdown_elapsed_s = 0.060s`). The batch is dropped immediately.

### Finding 3 [measured]: Alloy logs are completely silent, and `otelcol_receiver_refused_spans_total` also shows zero rejections
- **Silent logs**: Across all oversized-rejection scenarios (gRPC and HTTP, with `--stability.level=experimental` and in pure-GA mode), Alloy's default `info`-level logs contain only normal startup lines — **zero `level=error` or `level=warn` lines (0 across the board)**.
- **Silent pipeline metrics (major monitoring blind spot)**: Scraping Alloy's `/metrics` endpoint shows that oversized requests are blocked at the transport layer before reaching `receiverhelper`. As a result, **`otelcol_receiver_refused_spans_total` and `otelcol_receiver_failed_spans_total` stay at 0 (when no request succeeds, the metric series is not even exposed)**.
- **The only visible server-side signals are transport-layer metrics**:
  - gRPC: `rpc_server_call_duration_seconds_count{component_id="otelcol.receiver.otlp.default", rpc_method="opentelemetry.proto.collector.trace.v1.TraceService/Export", rpc_response_status_code="RESOURCE_EXHAUSTED", rpc_system_name="grpc"} 4` (each rejected batch triggered 4 RPC attempts).
  - HTTP: `http_server_request_duration_seconds_count{component_id="otelcol.receiver.otlp.default", http_request_method="POST", http_response_status_code="400", http_route="/v1/traces"} 1`.
- If an ops team only watches Alloy error logs or `otelcol_receiver_refused_spans_total` alerts, whole-batch LLM span loss from large payloads or batches is **completely invisible** on the server side.
- **Cross-product inference (not measured on `otelcol-contrib`)**: Alloy, Jaeger, and Tempo share the same upstream `otlpreceiver`. Upstream `otelcol-contrib` (README #22) likely also omits transport-layer rejections from `otelcol_receiver_refused_spans_total` (this metric blind spot was reproduced on `signoz-otel-collector` in the same wave 3 run).

### Finding 4 [measured]: gzip compression and single-attribute length truncation do not stop Alloy gRPC batch overflow; shrinking batch size or disabling content capture works
- **gzip compression fails**: Sending 10 × 250 KiB (OpenInference) with `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION=gzip` still yields **`0 / 10`**. Alloy's gRPC server enforces the 4 MiB limit on the **decompressed** size.
  - Verbatim error:
    ```text
    Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:41417, retrying in 1.03s. Error details: grpc: received message after decompression larger than max 4194304
    Failed to export traces to 127.0.0.1:41417, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message after decompression larger than max 4194304
    ```
- **Attribute length limit fails**: Sending 40 × 100 KiB (OpenInference) with `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000` still yields **`0 / 40`** (`8065041 vs. 4194304`). OpenInference stores two 100k-char attributes per span (~200 KB/span), so 40 spans batched together still far exceed 4 MiB.
- **Shrinking batch size works (with caveats)**: `OTEL_BSP_MAX_EXPORT_BATCH_SIZE=5` splits 10 × 250 KiB into two batches `[5, 5]` (~2.56 MB each), passing `10 / 10`. However [inferred], with larger prompts (e.g., > 800 KiB OpenInference spans at ~1.6 MB each), a batch of 5 still exceeds 4 MiB.
- **Disabling content capture is the most reliable fix**: Setting `OPENINFERENCE_HIDE_INPUTS=true` and `OPENINFERENCE_HIDE_OUTPUTS=true` shrinks each span from `512,897 B` to **`140 B`** (~3,663× smaller), passing `10 / 10` in one batch.

### Finding 5 [measured]: At normal sizes, Alloy passes through all LLM spans and token attributes with 100% fidelity — no deduplication and no field rewriting
- Across all 22 standard scenarios in PROTOCOL.md Items 1–3 (Anthropic / OpenAI / Gemini × OpenLLMetry / OpenInference, 28 spans total), `spanId`, scope, and every `*token*` attribute before and after Alloy match 100% exactly — including Anthropic SDK's private 1h TTL attribute `anthropic.usage.cache_creation.ephemeral_1h_input_tokens`.
- As a transparent forwarder, Alloy does not fix upstream bugs: OpenLLMetry + Anthropic SDK duplicate spans (#1), streaming +1 (#2), and non-standard key names (#3/#14) are all forwarded unchanged to downstream backends.

### Finding 6 [measured, operational note]: `otelcol.exporter.debug` in Alloy v1.22.0 still requires `--stability.level=experimental`
- Using `otelcol.exporter.debug` to inspect OTLP spans fails under default startup:
  ```text
  Error: /etc/alloy/config.alloy:16:1: component "otelcol.exporter.debug" is at stability level "experimental", which is below the minimum allowed stability level "generally-available". Use --stability.level command-line flag to enable "experimental" features
  ```
- Control runs confirm that enabling or omitting `--stability.level=experimental` has no effect on `otelcol.receiver.otlp` (a GA component) default limits or silent logging.

---

## 4. Limits of This Test

1. **Multi-hop downstream limits not tested**: This test covers a single hop (`App -> Alloy -> unlimited local JSON sink`). In production pipelines (`App -> Alloy -> remote Collector / Tempo / Grafana Cloud / Phoenix`), raising Alloy's `max_recv_msg_size` to 64 MiB still allows rejection at the next hop if the downstream gRPC/HTTP receiver or `otelcol.processor.batch` limit is smaller.
2. **OTLP/HTTP + gzip compression not tested on Alloy**: We measured gRPC + gzip enforcement on decompressed size, but did not separately test OTLP/HTTP + gzip on Alloy (note: Jaeger v2.23.0, ClickStack, and SigNoz in the same wave use the same `otlpreceiver` and all measured HTTP + gzip checking decompressed size, so gzip cannot bypass the 20 MiB limit).
3. **`otelcol.processor.batch` and `otelcol.processor.memory_limiter` combinations not tested**: This test focuses on default `otelcol.receiver.otlp` ingest behavior and does not chain `otelcol.processor.batch` inside Alloy to measure secondary overflow from re-batching on egress.
4. **Real high-concurrency steady-state traffic not tested**: Batch accumulation tests fire serial mock calls rapidly inside one process (completing within tens of milliseconds so all spans land in the same 5-second Batch window) to verify deterministic protocol boundaries. Whether production hits this depends on per-process throughput and total span bytes ending within a 5-second window.
5. **OpenLIT not tested**: Alloy is a protocol-agnostic OTLP collector whose transport behavior does not depend on the instrumentation brand. Per PROTOCOL.md, standard passthrough tests used `openllmetry` and `openinference`.

---

## 5. Appendix: Directory File Inventory (Self-Contained Reproduction)

- `industry/alloy/alloy-default.alloy`: Default `otelcol.receiver.otlp` config (no limits set; routes to debug + local JSON sink)
- `industry/alloy/alloy-default-ga.alloy`: Pure-GA default config (no `--stability.level=experimental` needed)
- `industry/alloy/alloy-64mib.alloy`: Control config (`64MiB` receive limit on both gRPC and HTTP)
- `industry/alloy/run_experiment.py`: Full automated test script (supports `--part all|payload|batch|passthrough|smoke`)
- `industry/alloy/raw_results.json`: Raw JSON results for all 28 experiment runs and HTTP boundary probes
- `industry/alloy/RESULT.md`: This report
