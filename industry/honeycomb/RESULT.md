# Honeycomb Cloud — tracecheck Test Report

> **Role:** Hosted observability cloud platform (OTLP/HTTP trace ingest + ingest-time LLM cost enrichment + AI Ecosystem UI).
> **Test date:** 2026-12-01 (`23:04:16Z` – `23:04:54Z` UTC).
> **Verification mode:** **Ingest-side measured + UI readback pending.** Honeycomb's Free plan does **not** include the Query Data API (Enterprise only), so programmatic readback is not possible on this account. Every span sent (all attributes, token counts, UTF-8 byte sizes, trace/span IDs, and content previews) and every ingest HTTP response is recorded verbatim in [`sent.json`](sent.json). Every conclusion below is explicitly labeled **measured** or **inferred** (or **documented** when citing Honeycomb's official docs).

---

## Free-Tier Limits & Quota Used

### Documented Free-Tier Limits
- **Event volume:** Up to **20,000,000 events / month** (free forever; each OTLP span counts as 1 event) — [Honeycomb Pricing](https://www.honeycomb.io/pricing)
- **Metrics data points:** Up to **100,000,000 time-series data points / month** — [Honeycomb Pricing](https://www.honeycomb.io/pricing)
- **Data retention:** **60 days** from time of ingest (all plans) — [Honeycomb Pricing](https://www.honeycomb.io/pricing)
- **Seats & UI querying:** Unlimited seats, unlimited UI querying — [Honeycomb Pricing](https://www.honeycomb.io/pricing)
- **Query Data API (`/1/query_results/{datasetSlug}`):** **Enterprise plan only** (unavailable on Free and Pro) — [Honeycomb Pricing](https://www.honeycomb.io/pricing), [Query Data API Docs](https://docs.honeycomb.io/api/query-data/create-a-query-result)
- **Documented event / field / OTLP limits:**
  - **Fields (columns) per event:** Max **2,000 distinct fields** — [Create an Event API](https://docs.honeycomb.io/api/events/create-an-event), [Pricing FAQ](https://www.honeycomb.io/pricing)
  - **Event size:** Entire event must be **< 1 MB** of uncompressed JSON (*"Events over this size are rejected by Honeycomb with an error code in the API response"*) — [Create an Event API](https://docs.honeycomb.io/api/events/create-an-event), [Pricing FAQ](https://www.honeycomb.io/pricing)
  - **String field length:** Max **64 KB** per string field — [Create an Event API](https://docs.honeycomb.io/api/events/create-an-event), [Create Events Batch API](https://docs.honeycomb.io/api/events/create-events)
  - **Number fields:** 64-bit integers and 64-bit floats — [Create an Event API](https://docs.honeycomb.io/api/events/create-an-event)
  - **OTLP request payload size:** Max **15 MB** per request — [Honeycomb OTel Collector Docs](https://docs.honeycomb.io/send-data/opentelemetry/collector)
  - **Trace viewer display limit:** Max **32,000 spans** per trace rendered in UI — [Common Issues with Data in Honeycomb](https://docs.honeycomb.io/troubleshoot/common-issues/data-in-honeycomb)
- **Documented LLM Cost Enrichment & AI Ecosystem:**
  - Honeycomb calculates estimated LLM cost at ingest using [Pydantic's pricing catalog](https://docs.honeycomb.io/investigate/observe/llm-cost) and writes 7 fields under `io.honeycomb.gen_ai.cost.*` (`estimated_input_cost`, `estimated_output_cost`, `estimated_total_cost`, `pricing_provider`, `pricing_library`, `pricing_data_source`, `pricing_version`), documented as ordinary queryable dataset fields *"regardless of whether any LLM cost-specific UI is enabled for your team"* — [How Honeycomb Calculates LLM Costs](https://docs.honeycomb.io/investigate/observe/llm-cost), [What is AI Ecosystem?](https://docs.honeycomb.io/investigate/ai-ecosystem)

### Quota Used in This Run (measured)
| Metric | Used | % of Free Monthly Quota |
|---|---:|---:|
| Accepted spans / events (`HTTP 200`) | **31 spans** (23 LLM + 8 probe spans across 24 datasets / `service.name`s) | 0.000155% of 20M/mo |
| Successful OTLP/HTTP POST requests | **29 requests** (all `HTTP 200 OK`) | — |
| Total OTLP/HTTP payload sent | **4,315,356 bytes** (~4.12 MiB uncompressed protobuf) | — |
| Metrics data points sent | **0** | 0% of 100M/mo |
| Failed auth diagnostic requests (0 events ingested) | **8 requests** (5 aborted `HTTP 401` + 3 empty-body auth format checks returning `401`/`400`) | 0% |

---

## 1. Service, Version, and How It Was Run

- **Service:** Honeycomb Cloud (US region), Free plan, environment `test`.
- **Ingest endpoint:** `https://api.honeycomb.io/v1/traces` (OTLP/HTTP protobuf, `Content-Type: application/x-protobuf`, uncompressed).
- **Authentication:** `x-honeycomb-team` header loaded in memory only from `~/.tracecheck-secrets/honeycomb.env`. Note on key format (**measured**, see Finding 3): in this secrets file, `HONEYCOMB_INGEST_KEY_SECRET` (64 chars) already includes the `HONEYCOMB_INGEST_KEY_ID` (32 chars, `hcaik_...`) prefix. `hc_common.py` uses `key_secret` directly when `key_secret.startswith(key_id)` and concatenates `key_id + key_secret` otherwise.
- **Isolation & local mocks:** Each scenario uses a distinct `service.name` (`tc-<case>-<stack>`), which maps to its own Honeycomb dataset, plus `deployment.environment="tracecheck"`. Local mock providers ran on exclusive ports `46111` (Anthropic), `46112` (OpenAI), and `46113` (Gemini) within assigned range `46100–46149`. Zero real LLM API calls; zero Docker containers.
- **Client-side Python package versions** (isolated `uv` venvs, Python `3.13.2`, **measured**):
  - Provider SDKs: `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1`
  - OTel SDK & exporter: `opentelemetry-sdk==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3`, `opentelemetry-proto==1.45.3`
  - OpenLLMetry stack: `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`, `opentelemetry-instrumentation-google-generativeai==0.63.1`
  - OpenInference stack: `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7`, `openinference-semantic-conventions==0.1.47`
  - OpenLIT skipped (requires override venv for current SDKs; not part of `PROTOCOL.md` minimum set).
- **Scripts & artifacts to re-run** (all under `industry/honeycomb/`):
  - [`hc_common.py`](hc_common.py): In-memory secret loader, `RecordingSession` (captures exact wire size, HTTP status, headers, and protobuf response body without ever logging auth headers), span attribute/size summarizer.
  - [`run_one.py`](run_one.py): Single-scenario runner against local mocks exporting via `SimpleSpanProcessor(OTLPSpanExporter)`.
  - [`run_probes.py`](run_probes.py): Field-limit (~70 KB ASCII, ~70 KB UTF-8 boundary, ~70 KB JSON prompt), event-size (~1.2 MB single-attr, ~1.25 MB multi-attr), mixed batch, and Anthropic exclusive-input cost-edge probes.
  - [`run_all.py`](run_all.py): Orchestrator that starts local mocks on `46111–46113`, runs all 18 LLM scenarios + 6 probes, and writes [`sent.json`](sent.json).
  - Re-run command: `python3 industry/honeycomb/run_all.py` (auto-creates `/tmp/ind-honeycomb-{openllmetry,openinference}-venv` via `uv`).

---

## 2. Scenario × Stack Results Table

> **Legend:** `in` = input tokens; `cr` = cache read; `cw` = cache write (`creation` = `gen_ai.usage.cache_creation.input_tokens`, `write` = OTel spec `gen_ai.usage.cache_write.input_tokens`); `1h` = SDK private 1h cache write; `out` = output tokens; `reas` = reasoning/thinking tokens; `tot` = total tokens.
> **Pricing basis for ground truth:** `claude-sonnet-4-5` uses Anthropic official list prices / Pydantic catalog (`$3.00/M` in, `$15.00/M` out, `$0.30/M` cache read, `$3.75/M` 5m cache write, `$6.00/M` 1h cache write); `gpt-5` and `gemini-2.5-pro` use `PROTOCOL.md` list prices (`$1.25/M` in, `$10.00/M` out, `$0.125/M` cached).
> **Ingest status is measured; stored counts, stored attributes, and Honeycomb server-side cost (`io.honeycomb.gen_ai.cost.estimated_total_cost`) are inferred from Honeycomb docs and pending UI readback.**

### 2.1 Anthropic (`claude-sonnet-4-5`) — 10 Scenarios (15 Spans Sent)

| Scenario | Stack | `service.name` | Sent Spans (Traces) | Sent Token Attributes (`in / cr / cw / 1h / out / reas / tot`) | Max Attr Size | Ingest HTTP (measured) | Ground Truth (`in/cr/cw/1h/out/reas`; cost) | Expected / Inferred Honeycomb Storage & Cost | Verdict |
|---|---|---|---:|---|---:|---|---|---|---|
| `create/cache_write` | `openllmetry` | `tc-create-cache_write-openllmetry` | 2 (2 traces, #1) | SDK: `1937/0/1900(write)/—/111/—/—`<br>OLLM: `1937/0/1900(creation)/—/111/—/2048` | 8,733 B | `200`, `200` (0 B body) | `1937/0/1900/0/111/0`; `$0.008901` | **Inferred:** 2 priced spans. OLLM=`$0.008901` (1.00×); SDK=`$0.007476` (0.84× if `cache_write` ignored) or `$0.008901`. Sum=`$0.016377` (1.84×) or `$0.017802` (2.00×). | Ingest ✅ measured; duplicate & cache-key split ⚠️ inferred (check UI) |
| `create/cache_read` | `openllmetry` | `tc-create-cache_read-openllmetry` | 2 (2 traces, #1) | SDK: `1954/1900/13(write)/—/123/—/—`<br>OLLM: `1954/1900/13(creation)/—/123/—/2077` | 8,733 B | `200`, `200` (0 B body) | `1954/1900/13/0/123/0`; `$0.00258675` | **Inferred:** 2 priced spans. OLLM=`$0.00258675`; SDK=`$0.002577` (if `cache_write` ignored) or `$0.00258675`. Sum≈2.00×. | Ingest ✅ measured; duplicate ⚠️ inferred (check UI) |
| `create_stream/cumulative` | `openllmetry` | `tc-create_stream-cumulative-openllmetry` | 2 (2 traces, #1) | SDK: `1954/1900/13(write)/—/123/—/—`<br>OLLM: `1954/1900/13(creation)/—/124(#2)/—/2078` | 8,733 B | `200`, `200` (0 B body) | `1954/1900/13/0/123/0`; `$0.00258675` | **Inferred:** 2 priced spans. OLLM=`$0.00260175` (+1 out token #2); SDK=`$0.002577` or `$0.00258675`. Sum≈2.00×. | Ingest ✅ measured; #1/#2 ⚠️ inferred (check UI) |
| `create/thinking` | `openllmetry` | `tc-create-thinking-openllmetry` | 2 (2 traces, #1) | SDK: `29/0/0/—/800/650/—`<br>OLLM: `29/0/0/—/800/—(#4)/829` | 8,733 B | `200`, `200` (0 B body) | `29/0/0/0/800/650`; `$0.012087` | **Inferred:** 2 priced spans, each `$0.012087` (sum `$0.024174`, 2.00×); OLLM span missing reasoning attr (#4). | Ingest ✅ measured; #1/#4 ⚠️ inferred (check UI) |
| `create/cache_write_1h` | `openllmetry` | `tc-create-cache_write_1h-openllmetry` | 2 (2 traces, #1) | SDK: `1937/0/1900(write)/1900(priv)/111/—/—`<br>OLLM: `1937/0/1900(creation)/—/111/—/2048` | 8,733 B | `200`, `200` (0 B body) | `1937/0/1900/1900/111/0`; `$0.013176` | **Inferred:** No TTL support (#8). OLLM=`$0.008901` (0.676×, 5m rate); SDK=`$0.007476` (0.567×) or `$0.008901`. | Ingest ✅ measured; #1/#8 ⚠️ inferred (check UI) |
| `create/cache_write` | `openinference` | `tc-create-cache_write-openinference` | 1 (1 trace) | `1937 / — / 1900 / — / 111 / — / 2048` (`llm.token_count.*`) | 8,939 B | `200` (0 B body) | `1937/0/1900/0/111/0`; `$0.008901` | **Inferred:** All `llm.*` attrs stored; **no `io.honeycomb.gen_ai.cost.*` fields** (OpenInference schema unsupported). | Ingest ✅ measured; no cost ⚠️ inferred (check UI) |
| `create/cache_read` | `openinference` | `tc-create-cache_read-openinference` | 1 (1 trace) | `1954 / 1900 / 13 / — / 123 / — / 2077` | 8,938 B | `200` (0 B body) | `1954/1900/13/0/123/0`; `$0.00258675` | **Inferred:** All `llm.*` attrs stored; **no cost fields**. | Ingest ✅ measured; no cost ⚠️ inferred (check UI) |
| `create_stream/cumulative` | `openinference` | `tc-create_stream-cumulative-openinference` | 1 (1 trace) | `1954 / 1900 / 13 / — / 123 / — / 2077` | 8,996 B | `200` (0 B body) | `1954/1900/13/0/123/0`; `$0.00258675` | **Inferred:** All `llm.*` attrs stored; **no cost fields**. | Ingest ✅ measured; no cost ⚠️ inferred (check UI) |
| `create/thinking` | `openinference` | `tc-create-thinking-openinference` | 1 (1 trace) | `29 / — / — / — / 800 / 650 / 829` | 8,993 B | `200` (0 B body) | `29/0/0/0/800/650`; `$0.012087` | **Inferred:** All `llm.*` attrs stored; **no cost fields**. | Ingest ✅ measured; no cost ⚠️ inferred (check UI) |
| `create/cache_write_1h` | `openinference` | `tc-create-cache_write_1h-openinference` | 1 (1 trace) | `1937 / — / 1900 / —(#8) / 111 / — / 2048` | 8,955 B | `200` (0 B body) | `1937/0/1900/1900/111/0`; `$0.013176` | **Inferred:** All `llm.*` attrs stored (no 1h TTL); **no cost fields**. | Ingest ✅ measured; no cost ⚠️ inferred (check UI) |

### 2.2 OpenAI (`gpt-5`) — 6 Scenarios (6 Spans Sent)

| Scenario | Stack | `service.name` | Sent Spans | Sent Token Attributes (`in / cr / out / reas / tot`) | Max Attr Size | Ingest HTTP (measured) | Ground Truth (`in/cr/out/reas`; cost) | Expected / Inferred Honeycomb Storage & Cost | Verdict |
|---|---|---|---:|---|---:|---|---|---|---|
| `chat/cached` | `openllmetry` | `tc-chat-cached-openllmetry` | 1 | `2006 / 1920 / 300 / 0(reasoning_tokens) / 2306` | 8,828 B | `200` (0 B body) | `2006/1920/300/0`; `$0.0033475` | **Inferred:** Exact cost `$0.0033475` (`in=$0.0003475`, `out=$0.0030000`) — Honeycomb subtracts `cache_read` from `input_tokens`. | Ingest ✅ measured; accurate cost expected (check UI) |
| `chat/reasoning` | `openllmetry` | `tc-chat-reasoning-openllmetry` | 1 | `120 / 0 / 900 / 640(non-spec reasoning_tokens) / 1020` | 8,828 B | `200` (0 B body) | `120/0/900/640`; `$0.00915` | **Inferred:** Exact cost `$0.00915` (`in=$0.00015`, `out=$0.00900`), no Langfuse-style #14 double-billing. | Ingest ✅ measured; verify no #14 double-bill in UI |
| `chat_stream_no_usage/cached` | `openllmetry` | `tc-chat_stream_no_usage-cached-openllmetry` | 1 | `{}` (no token attrs, #13) | 8,828 B | `200` (0 B body) | API sends no usage | **Inferred:** Stored with no token attrs and no `io.honeycomb.gen_ai.cost.*` fields (documented). | Ingest ✅ measured; no cost inferred (check UI) |
| `chat/cached` | `openinference` | `tc-chat-cached-openinference` | 1 | `2006 / 1920 / 300 / 0 / 2306` (`llm.token_count.*`) | 8,802 B | `200` (0 B body) | `2006/1920/300/0`; `$0.0033475` | **Inferred:** `llm.*` attrs stored; **no cost fields** (OpenInference unsupported). | Ingest ✅ measured; no cost ⚠️ inferred (check UI) |
| `chat/reasoning` | `openinference` | `tc-chat-reasoning-openinference` | 1 | `120 / 0 / 900 / 640 / 1020` | 8,802 B | `200` (0 B body) | `120/0/900/640`; `$0.00915` | **Inferred:** `llm.*` attrs stored; **no cost fields**. | Ingest ✅ measured; no cost ⚠️ inferred (check UI) |
| `chat_stream_no_usage/cached` | `openinference` | `tc-chat_stream_no_usage-cached-openinference` | 1 | `{}` (no token attrs, #13) | 8,818 B | `200` (0 B body) | API sends no usage | **Inferred:** Stored with no token attrs and no cost fields. | Ingest ✅ measured; no cost inferred (check UI) |

### 2.3 Gemini (`gemini-2.5-pro`) — 2 Scenarios (2 Spans Sent)

| Scenario | Stack | `service.name` | Sent Spans | Sent Token Attributes (`in / cr / out / reas / tot`) | Max Attr Size | Ingest HTTP (measured) | Ground Truth (`in/cr/out/reas`; cost) | Expected / Inferred Honeycomb Storage & Cost | Verdict |
|---|---|---|---:|---|---:|---|---|---|---|
| `generate/thinking` | `openinference` | `tc-generate-thinking-openinference` | 1 | `120 / — / 900 / 640 / 1020` (`llm.token_count.*`, `llm.provider="google"`) | 8,849 B | `200` (0 B body) | `120/0/900/640`; `$0.00915` | **Inferred:** `llm.*` attrs stored; **no cost fields** (both OpenInference schema & Google provider unsupported). | Ingest ✅ measured; no cost ⚠️ inferred (check UI) |
| `generate/thinking` *(control)* | `openllmetry` | `tc-generate-thinking-openllmetry` | 1 | `120 / — / 900 / 640(reasoning_tokens) / 1020` (`gen_ai.provider.name="gcp.gen_ai"`, `gen_ai.operation.name="generate_content"`) | 8,733 B | `200` (0 B body) | `120/0/900/640`; `$0.00915` | **Inferred:** `gen_ai.*` attrs stored; **no cost fields** (Honeycomb documents only `openai`, `anthropic`, `aws.bedrock` as priced providers). | Ingest ✅ measured; provider gap ⚠️ inferred (check UI) |

### 2.4 Field-Limit, JSON-Prompt, Event-Size & Cost-Edge Probes — 6 Probes (8 Spans Sent)

| Probe ID | `service.name` | Mode / Spans | Payload Sent (wire bytes) | Key Attributes Sent | Ingest HTTP Response (measured) | What It Tests & Inferred Behavior |
|---|---|---|---:|---|---|---|
| `probe/string_70kb` | `tc-probe-str70k-custom` | Simple / 1 span | 200,555 B | `probe.ascii_70kb` (70,000 B), `probe.ascii_60kb` (60,000 B control), `probe.utf8_70kb` (69,996 B, 3-byte `中` straddling byte 65,536), `gen_ai.usage.input_tokens=1234`, `output_tokens=567` | `HTTP 200 OK`, `content-length: 0`, no `partial_success` | **64 KB string limit:** Inferred `ascii_60kb` intact; `ascii_70kb` & `utf8_70kb` truncated to 64 KB (check exact byte/char length & UTF-8 `U+FFFD` safety in UI). |
| `probe/json_prompt_70kb` | `tc-probe-json70k-custom` | Simple / 1 span | 140,627 B | `gen_ai.input.messages` (70,000 B valid JSON), `input.value` (70,000 B valid JSON), `gen_ai.output.messages` (57 B control), `input_tokens=2000`, `output_tokens=100` | `HTTP 200 OK`, `content-length: 0`, no `partial_success` | **JSON prompt >64 KB + key preservation:** Verifies Honeycomb does not drop `gen_ai.input.messages` by key (unlike Grafana Cloud) and whether >64 KB JSON prompts truncate into invalid JSON. |
| `probe/single_attr_1200kb` | `tc-probe-1200kb-single-custom` | Simple / 1 span | **1,200,521 B** | `probe.str_1200kb` (**1,200,000 B** single string), `input_tokens=3000`, `output_tokens=300` | **`HTTP 200 OK`**, `content-length: 0`, no `partial_success` | **1 MB event limit vs 64 KB string truncation:** Accepted at OTLP HTTP with `200` (no error!). Check UI to see if span was stored with `probe.str_1200kb` truncated to 64 KB (shrinking event <1 MB) or silently dropped. |
| `probe/multi_attr_1250kb` | `tc-probe-1200kb-multi-custom` | Simple / 1 span | **1,251,188 B** | 25 × `probe.chunk_00..24` (50,000 B each = **1,250,000 B** total; every field <64 KB), `input_tokens=4000`, `output_tokens=400` | **`HTTP 200 OK`**, `content-length: 0`, no `partial_success` | **Pure >1 MB event limit (cannot be shrunk by 64 KB truncation):** Despite Pricing FAQ claiming >1 MB events are *"rejected ... with an error code in the API response"*, OTLP/HTTP returned `200` empty body! Check UI for silent drop vs stored. |
| `probe/batch_mixed_1250kb` | `tc-probe-batch-mixed-custom` | Batch / 3 spans | **1,251,599 B** | `[small_before (seq=1, in=111), oversized_middle (1.25 MB, seq=2, in=4000), small_after (seq=3, in=333)]` | **`HTTP 200 OK`**, `content-length: 0`, no `partial_success` | **Batch blast radius:** Check UI whether 3/3, 2/3 (small neighbours saved, middle silently dropped), or 0/3 spans arrived. |
| `probe/anthropic_exclusive_input` | `tc-probe-anthropic-excl-custom` | Simple / 1 span | 702 B | `gen_ai.provider.name="anthropic"`, `operation="chat"`, `model="claude-sonnet-4-5"`, `input_tokens=37`, `cache_creation.input_tokens=1900`, `output_tokens=111` | `HTTP 200 OK`, `content-length: 0`, no `partial_success` | **Documented negative-subtraction guard:** Honeycomb docs state that when `cache > input`, subtraction is negative and no cost fields are written (**inferred**, check UI). |

---

## 3. Findings

### Finding 1 — OTLP/HTTP accepts >64 KB attributes and >1 MB events with `HTTP 200 OK` and an empty 0-byte body (measured at ingest; downstream outcome pending UI readback)
- **Measured:** Every single one of the 29 OTLP/HTTP requests to `https://api.honeycomb.io/v1/traces` — including `tc-probe-str70k-custom` (200 KB), `tc-probe-json70k-custom` (140 KB), `tc-probe-1200kb-single-custom` (1,200,521 B wire), `tc-probe-1200kb-multi-custom` (1,251,188 B wire across 25 × 50 KB fields), and `tc-probe-batch-mixed-custom` (1,251,599 B wire, 3 spans) — returned **`HTTP 200 OK`** with `Content-Type: application/x-protobuf` and **`Content-Length: 0`** (no `ExportTraceServiceResponse.partial_success`, no `rejected_spans`, no `error_message`, no `X-Honeycomb-Error` header).
- **Mismatch with documented event-rejection claim (documented vs. measured):** Honeycomb's [Pricing FAQ](https://www.honeycomb.io/pricing) states: *"Events are limited to 1MB in size with a maximum of 2000 columns. Events over this size are rejected by Honeycomb with an error code in the API response."* And [Create an Event](https://docs.honeycomb.io/api/events/create-an-event) states: *"The entire event must be less than 1 MB of uncompressed JSON. String Fields: Each string field has a maximum length of 64KB."*
- **Inferred:** Over the OTLP/HTTP endpoint, Honeycomb's edge does **not** synchronously reject >1 MB individual spans with an HTTP 4xx error or OTLP `partial_success` (unlike the legacy Events JSON API, or unlike the 15 MB OTLP request cap). Either Honeycomb silently drops >1 MB spans asynchronously downstream after returning `HTTP 200` (giving the client zero error signal), or its OTLP ingest path truncates/accepts them. Checking `tc-probe-1200kb-single-custom`, `tc-probe-1200kb-multi-custom`, and `tc-probe-batch-mixed-custom` in the Honeycomb UI will decisively resolve which occurs.

### Finding 2 — Documented ingest-time LLM cost engine has a likely reverse spec-compat split on Anthropic cache writes (`cache_creation` vs `cache_write`), no 1h TTL support, and no duplicate-span deduplication (inferred from docs + measured sent spans)
- **Measured (sent spans):** On `anthropic==2.16.0` + `opentelemetry-instrumentation-anthropic==0.63.1` (`openllmetry`), every Anthropic call emits **2 root spans in 2 separate traces** (Finding #1):
  1. `anthropic.messages.create` (`com.anthropic.sdk.python`): emits OTel spec **`gen_ai.usage.cache_write.input_tokens`** (`1900`), plus `gen_ai.usage.reasoning.output_tokens` (`650`) and private 1h TTL fields `anthropic.usage.cache_creation.ephemeral_{5m,1h}_input_tokens`.
  2. `anthropic.chat` (`opentelemetry.instrumentation.anthropic`): emits OpenLLMetry's non-spec **`gen_ai.usage.cache_creation.input_tokens`** (`1900`), omits reasoning tokens (#4), omits 1h TTL (#8), and adds `+1` streaming output token (`124` vs `123`, #2).
- **Documented & Inferred:** Per [How Honeycomb Calculates LLM Costs](https://docs.honeycomb.io/investigate/observe/llm-cost):
  - Honeycomb reads `gen_ai.usage.cache_creation.input_tokens` (fallback `gen_ai.usage.cache_creation_input_tokens`) and does **not** list the OTel spec attribute `gen_ai.usage.cache_write.input_tokens`. If implemented strictly as documented, Honeycomb will price Anthropic SDK native spans' cache writes at base input rate (`$3.00/M` instead of `$3.75/M` → `$0.007476` vs `$0.008901`, **0.840×**, identical to tracecheck Finding #24), while pricing OpenLLMetry's span at `$0.008901` (1.000×).
  - Cost is computed independently per inference span with no deduplication, so summing a dataset containing both spans will double-count spend (**1.84× – 2.00×**).
  - No cache-TTL field is read, so 1-hour cache writes (`$6.00/M`) are **inferred** to be underbilled at the 5-minute rate (`$3.75/M`, **0.676×** on OpenLLMetry) or base rate (**0.567×** on SDK native span).
  - For OpenAI `chat/reasoning`, OpenLLMetry sends `gen_ai.usage.reasoning_tokens=640`, but Honeycomb's doc specifies only input/output/cache counts feed the formula (reasoning is not billed on top of output) → **inferred** accurate `$0.00915` (unlike Langfuse Finding #14).

### Finding 3 — Built-in LLM cost engine omits OpenInference attributes and Google/Gemini as a provider (inferred from docs; pending UI readback)
- **Documented & Inferred:** [How Honeycomb Calculates LLM Costs](https://docs.honeycomb.io/investigate/observe/llm-cost) lists **only** OTel GenAI (`gen_ai.*`) attributes (requiring `gen_ai.operation.name` with no fallback) and **only three providers**: `openai`, `anthropic`, and `aws.bedrock`.
- **Inferred impact:**
  - All 9 **OpenInference** scenarios (`llm.token_count.*`, `llm.model_name`, `llm.provider`) will fail check #3 (missing `gen_ai.operation.name`) and check #4 (missing `gen_ai.provider.name` / `gen_ai.system`) and receive **no `io.honeycomb.gen_ai.cost.*` fields** (stored as regular spans with `$0` / null cost unless normalized via an OTel Collector).
  - Even with standard OTel GenAI attributes (`tc-generate-thinking-openllmetry`: `gen_ai.provider.name="gcp.gen_ai"`, `gen_ai.operation.name="generate_content"`, `gen_ai.request.model="gemini-2.5-pro"`), **Gemini** is excluded by check #4 (provider not in `{openai, anthropic, aws.bedrock}`) and is **inferred** to receive no cost enrichment.

### Finding 4 — Honeycomb v2 ingest key format nuance in `honeycomb.env` (measured)
- **Measured:** Concatenating `HONEYCOMB_INGEST_KEY_ID` (32 chars, starts with `hcaik_`) + `HONEYCOMB_INGEST_KEY_SECRET` (64 chars, also starts with `hcaik_`) produced a 96-char string rejected by `https://api.honeycomb.io/v1/traces` with exact response:
  - `HTTP 401`, `Content-Type: application/x-protobuf`, body: `\x12=unknown API key - check your credentials, region, and API URL`
  - Same `HTTP 401` for `ID:SECRET`.
- Sending `HONEYCOMB_INGEST_KEY_SECRET` alone (which already contains `HONEYCOMB_INGEST_KEY_ID` as its prefix, forming the full 64-char Honeycomb v2 ingest key) authenticated immediately (empty-body probe returned `HTTP 400`, body: `\x12 request body should not be empty`; all real OTLP trace posts returned `HTTP 200`).

### Finding 5 — Free plan blocks automated verification via API (documented + measured constraint)
- Honeycomb's [Pricing](https://www.honeycomb.io/pricing) restricts the **Query Data API** to **Enterprise** plans. As a result, Free-tier users (and CI regression harnesses like `tracecheck`) cannot programmatically query back stored spans, verify attribute truncation, detect silent drops after `HTTP 200`, or assert ingest-time cost fields without either upgrading to Enterprise or manually inspecting the Honeycomb UI.

---

## 4. Readback TODO (For Orchestrator in Honeycomb UI)

All telemetry was sent to environment **`test`** between **`2026-12-01 23:04:16 UTC`** and **`2026-12-01 23:04:54 UTC`**. Set the Honeycomb UI time picker to cover that window (e.g., `2026-12-01 23:00 – 23:10 UTC`). Each `service.name` below appears as its own dataset.

### A. Check the Honeycomb "AI Ecosystem" Page
1. Open **AI Ecosystem** in the Honeycomb UI left navigation (environment `test`).
2. Record whether **AI Ecosystem** is accessible on the Free plan or gated behind Pro/Enterprise.
3. If accessible, check:
   - Which `tc-*` services/datasets appear in the fleet view (specifically: do any **OpenInference** datasets appear, or only **OpenLLMetry**? Does **`tc-generate-thinking-openllmetry`** (Gemini) appear?).
   - Under **Performance & Cost**, check total spend & call count for `tc-create-cache_write-openllmetry` (does it show **2 LLM calls** and **1.84× / 2.00× cost** due to the duplicate Anthropic SDK native span?).
   - Check whether `io.honeycomb.gen_ai.cost.*` fields are populated on datasets even if AI Ecosystem UI itself is unavailable/gated.

### B. LLM Scenarios Readback Checklist

For each dataset (`service.name`), run a raw trace/event query (`COUNT`, inspect span fields, and check `io.honeycomb.gen_ai.cost.estimated_input_cost`, `estimated_output_cost`, `estimated_total_cost`, `pricing_provider`, `pricing_library`, `pricing_version`):

| `service.name` (Dataset) | Trace ID(s) | Check Attributes / Counts | Expected Value(s) | What This Confirms |
|---|---|---|---|---|
| `tc-create-cache_write-openllmetry` | SDK: `370ad3dfb70e4d7c3cfdb1695d06ca3a`<br>OLLM: `d3db8810acf0c08d57d7a357f79153f5` | Span count; `gen_ai.usage.*`; `io.honeycomb.gen_ai.cost.estimated_total_cost`; `gen_ai.system_instructions` (8,733 B) & `gen_ai.input.messages` (64 B) | **2 spans (2 traces).** OLLM span: `estimated_total_cost = 0.008901` (`in=0.007236`, `out=0.001665`). SDK span: **`0.007476`** if `cache_write.input_tokens` ignored (#24), OR **`0.008901`** if recognized. Content attrs preserved. | Duplicate billing (#1) AND whether Honeycomb ignores OTel spec `cache_write.input_tokens` (#24)! |
| `tc-create-cache_read-openllmetry` | SDK: `80cd5d04ce04b22c91b4b739cafd7024`<br>OLLM: `dd6fac4718f3788504663a9c7f7afd1a` | Span count; `gen_ai.usage.cache_read.input_tokens=1900`; `estimated_total_cost` | **2 spans.** OLLM: `0.00258675` (`in=0.00074175`, `out=0.001845`). SDK: `0.002577` (if `cache_write=13` ignored) or `0.00258675`. | Cache read subtraction accuracy on Anthropic (`1954 - 1900 - 13 = 41` fresh). |
| `tc-create_stream-cumulative-openllmetry` | SDK: `219493ea649ac3eaa395b2b5bcaff79f`<br>OLLM: `ce715a147f852966b5f509d1722c663b` | `gen_ai.usage.output_tokens`; `estimated_total_cost` | SDK `output_tokens=123`; OLLM `output_tokens=124` (+1 bug #2) → OLLM `estimated_total_cost = 0.00260175`. | Streaming +1 token flows into Honeycomb cost. |
| `tc-create-thinking-openllmetry` | SDK: `8bd73bec70662f83eadf1a50017e170c`<br>OLLM: `def2fbcd24914d96bc124a828c41fff3` | `gen_ai.usage.reasoning.output_tokens` (SDK=650, OLLM absent); `estimated_total_cost` | Both spans `estimated_total_cost = 0.012087` (`in=0.000087`, `out=0.012000`). Confirm SDK span is NOT double-billed for `reasoning.output_tokens=650`. | No reasoning double-billing on Anthropic; #1 doubles dataset sum to `0.024174`. |
| `tc-create-cache_write_1h-openllmetry` | SDK: `a889c39a97600de09a125d2b9c536219`<br>OLLM: `0936382de8ed27da691deafd35dee3dc` | `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900` (on SDK span); `estimated_total_cost` | Truth is **`0.013176`**. Expected if no 1h TTL support (#8): OLLM=`0.008901` (5m rate, 0.676×), SDK=`0.007476` (base rate) or `0.008901`. | Confirms whether Honeycomb reads Anthropic SDK 1h TTL private fields (#8). |
| `tc-create-cache_write-openinference` *(and other 4 Anthropic OI datasets)* | `094177fd293d170d0c9c05755d54b593` (see `sent.json` for others) | `llm.token_count.prompt=1937`, `prompt_details.cache_write=1900`, `completion=111`; `input.value` (8,939 B valid JSON?); `io.honeycomb.gen_ai.cost.*` | **1 span.** All `llm.*` attrs and full 8,939 B `input.value` intact; **`io.honeycomb.gen_ai.cost.*` absent** (null/missing). | Confirms OpenInference attributes are preserved as columns but NOT priced by Honeycomb. |
| `tc-chat-cached-openllmetry` | `cb37f319968dc923fe7cc93e39a62e5e` | `gen_ai.usage.input_tokens=2006`, `cache_read=1920`, `output_tokens=300`; `estimated_total_cost`; `pricing_version` | **1 span.** `estimated_total_cost = 0.0033475` (`in=0.0003475`, `out=0.0030000`). Record `pricing_library`, `pricing_data_source`, `pricing_version`! | Verifies OpenAI inclusive cache subtraction & captures Honeycomb's exact price catalog version. |
| `tc-chat-reasoning-openllmetry` | `3d3bfa61a8511c47d6fb73322a15ddf2` | `gen_ai.usage.output_tokens=900`, `gen_ai.usage.reasoning_tokens=640`; `estimated_total_cost` | **1 span.** **`0.00915`** (`in=0.00015`, `out=0.00900`). Confirm it is NOT `0.01555` (Langfuse #14 double-bill). | Confirms OpenLLMetry's non-spec `reasoning_tokens` does NOT trigger double-billing in Honeycomb. |
| `tc-chat_stream_no_usage-cached-openllmetry` | `d20e3d26d71cdb62a97cf93bc0a10740` | Token attrs; `io.honeycomb.gen_ai.cost.*` | **1 span.** No token attrs, **no cost fields** (not estimated/fabricated like OpenLIT #19). | Confirms no silent token estimation on missing stream usage (#13). |
| `tc-chat-cached-openinference`, `tc-chat-reasoning-openinference`, `tc-chat_stream_no_usage-cached-openinference` | `c3f9466628e0d8b5f9e621def8ddcf71`, `97bbf7d0b7ffeedd0a75d41589bb0844`, `3289bdbf460e58e631a3e75a3117615e` | `llm.token_count.*`; `io.honeycomb.gen_ai.cost.*` | **1 span each.** `llm.token_count.*` intact (`2006/1920/300`, `120/900/640`, empty); **no cost fields**. | Confirms OpenAI OpenInference spans are unpriced. |
| `tc-generate-thinking-openinference` | `0d1641218f2938e2b7410c87f4fb2bae` | `llm.token_count.prompt=120`, `completion=900`, `reasoning=640`; `io.honeycomb.gen_ai.cost.*` | **1 span.** Tokens intact; **no cost fields**. | Baseline Gemini OpenInference check. |
| `tc-generate-thinking-openllmetry` | `678d2098fed98a178c5a552f1d58b604` | `gen_ai.provider.name="gcp.gen_ai"`, `input_tokens=120`, `output_tokens=900`, `reasoning_tokens=640`; `io.honeycomb.gen_ai.cost.*` | **1 span.** Tokens intact; **expected no cost fields** (unless Honeycomb added `gcp.gen_ai` / Gemini pricing since docs were written; if priced, truth is `$0.00915`). | Separates unsupported provider (Gemini) from unsupported schema (OpenInference). |

### C. Field-Limit, Event-Size & Cost-Edge Probes Readback Checklist

| `service.name` (Dataset) | Trace ID(s) | What to Inspect in Honeycomb UI | Expected / Possible Outcomes |
|---|---|---|---|
| `tc-probe-str70k-custom` | `f9ad02ab378a138313d8494e3523eab2` | Check lengths & endings of `probe.ascii_60kb` (sent 60,000 B), `probe.ascii_70kb` (sent 70,000 B), `probe.utf8_70kb` (sent 69,996 B / 23,342 chars), and `gen_ai.usage.input_tokens` (1234). | `probe.ascii_60kb` ends with `:END_ASCII60K_LEN60000` (intact). `probe.ascii_70kb` likely truncated at **65,536 B** (missing `:END_ASCII70K_LEN70000`). Check last char of `probe.utf8_70kb` for `` (`U+FFFD`) vs clean character boundary! Confirm `input_tokens=1234` survived. |
| `tc-probe-json70k-custom` | `dcd2219654cf9bba19a1c5eec4205edd` | Check presence & endings of `gen_ai.input.messages` (sent 70,000 B JSON), `input.value` (sent 70,000 B JSON), `gen_ai.output.messages` (sent 57 B JSON). | Confirm `gen_ai.input.messages` & `gen_ai.output.messages` are NOT dropped by key (unlike Grafana Cloud). If >64 KB strings truncate at 65,536 B, both 70 KB JSON prompts will be missing `_JSON70K_END"}]` / `_INPUTVAL70K_END"}]}` (invalid JSON). |
| `tc-probe-1200kb-single-custom` | `e89bd559a71c8873e6b32621fe4b90f4` | Check whether **1 span or 0 spans** exist in the dataset; if 1 span exists, check length of `probe.str_1200kb` (sent 1,200,000 B) and `gen_ai.usage.input_tokens=3000`. | **0 spans** = silent drop after `HTTP 200` (1 MB check runs before 64 KB truncation). **1 span with 64 KB `probe.str_1200kb`** = 64 KB string truncation runs before 1 MB event limit, saving the span! |
| `tc-probe-1200kb-multi-custom` | `a0b8b5d8c0d2c7bcc163df6c6de92750` | Check whether **1 span or 0 spans** exist in the dataset (25 × 50,000 B chunks = 1.25 MB, all <64 KB). | **0 spans** = **confirmed silent drop after `HTTP 200`!** **1 span** = check if all 25 `probe.chunk_00..24` survived (meaning OTLP bypasses the documented 1 MB JSON limit) or if attributes were dropped/truncated. |
| `tc-probe-batch-mixed-custom` | `fc31879d7b43da0550ce21157f37d5c0` (`seq=1`), `e840e9716d92940703d5f53a29374e44` (`seq=2`, 1.25 MB), `cd343b832bcc394f95d126ba8329af51` (`seq=3`) | Count spans (`COUNT`) and check which `probe.seq` values (`1`, `2`, `3`) arrived. | **2 spans (`seq=1, 3`)** = oversized middle span silently dropped, small neighbours saved. **0 spans** = whole batch silently dropped after `HTTP 200`! **3 spans** = all stored. |
| `tc-probe-anthropic-excl-custom` | `b22728cbdbb59b7a6ede45b783d9ccb7` | Check `io.honeycomb.gen_ai.cost.*` fields on span `chat claude-sonnet-4-5` (`input_tokens=37`, `cache_creation.input_tokens=1900`, `output_tokens=111`). | Expected: **no `io.honeycomb.gen_ai.cost.*` fields** (confirms Honeycomb's documented negative-subtraction guard when `cache > input`, e.g., OpenLIT #18). |

---

## 5. Limits of the Test

1. **No programmatic readback (Free plan restriction):** Because Honeycomb's Query Data API is Enterprise-only, all post-ingest assertions (stored span counts, exact truncation lengths, UTF-8 boundary behavior, silent drops on >1 MB events, `io.honeycomb.gen_ai.cost.*` enrichment values, and AI Ecosystem UI rendering) are **inferred** from Honeycomb documentation and must be confirmed manually via the Section 4 Readback TODO.
2. **Protocol scope:** Tested OTLP/HTTP protobuf (`https://api.honeycomb.io/v1/traces`) only, per service instructions. Did not test OTLP/gRPC (`api.honeycomb.io:443`), OTLP/HTTP JSON, Honeycomb's legacy Events API (`/1/events/{dataset}`), or OTLP metrics (`/v1/metrics`).
3. **Payload ceiling not stress-tested:** Per `CLOUD_PROTOCOL.md` quota discipline, we probed Honeycomb's documented 64 KB string limit and 1 MB event limit (~1.25 MB max), and did **not** send 8–15 MB payloads to test the documented 15 MB OTLP request cap.
4. **Instrumentation scope:** Covered the `PROTOCOL.md` minimum single-call scenarios (Anthropic, OpenAI, Gemini × `openllmetry` and `openinference`). Did not test OpenLIT, LangChain/LangGraph multi-span frameworks, concurrent context propagation, or mid-stream aborts.
