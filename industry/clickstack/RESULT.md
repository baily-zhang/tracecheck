English | [中文](RESULT.zh-CN.md)

# ClickStack / HyperDX (2.47.0) Test Report

> Test date: 2026-12-01  
> Scope: ClickHouse's official open-source observability stack (formerly HyperDX; All-in-One bundles ClickHouse + OTel Collector + MongoDB + Web UI, with a built-in `/llm` query-time LLM dashboard and model price table).  
> Focus: Reading `gen_ai.usage.*` / `llm.token_count.*` attributes back directly via SQL from ClickHouse `default.otel_traces` after OTLP ingestion (completeness, ClickHouse storage types, truncation), SQL parsing and cost estimation behavior of ClickStack's built-in `/llm` dashboard, and default receive limits of the built-in OTel Collector (single large span and batch accumulation).  
> Every conclusion is labeled **measured** or **inferred**.  
> **Revision note**: Revised on 2026-12-01 per `industry/REVIEW-wave2.md` Section 4 review feedback: updated `/llm` evidence labeling (SQL reproduction, not rendered in a browser), Finding 1 onboarding context and uncreated-Team authentication qualification, Finding 4 protocol-duplication note, and Finding 5 positive inference for OpenLIT exclusive input.

---

## 1. Service, Versions, and Setup

| Item | Details |
|---|---|
| Service | ClickStack (HyperDX All-in-One, With Auth variant) |
| Image and version | `clickhouse/clickstack-all-in-one:2.47.0` (latest stable, matching `latest` and `2`, released `2026-11-23`, `linux/arm64`) |
| Image digest | `sha256:fba5495c82028bb081131cace45472051e27afcdd5e7b1598da7262952f78e95` |
| Bundled component versions | ClickHouse Server `26.10.3.7` (`com.clickhouse.build.version: 26.10.3.7-alpine`); built-in OTel Collector: `otelcol-hyperdx version 0.165.0` (managed by `opampsupervisor`); HyperDX App `CODE_VERSION=2.47.0` (Next.js `16.4.5`) |
| Run mode and config | **First zero-flag launch**: Without `INGESTION_API_KEY`, ports 4317/4318 did not listen (see Finding 1).<br>**Formal test launch**: Passed only the official bootstrap env var `-e INGESTION_API_KEY=tracecheck-local-key` (no account registration). **No OTel receiver size limits, ClickHouse schema, batch, or log-level defaults were modified.** |
| Port mappings (exclusive range `42100-42199`) | UI/API `127.0.0.1:42180 -> 8080`, OTLP gRPC `127.0.0.1:42117 -> 4317`, OTLP HTTP `127.0.0.1:42118 -> 4318`, ClickHouse HTTP `127.0.0.1:42123 -> 8123`, Collector Health `127.0.0.1:42133 -> 13133`; Mock ports `42191-42194` |
| Effective OTel Collector key defaults | Read from `/etc/otel/supervisor-data/effective.yaml` inside the container:<br>• `receivers.otlp/hyperdx.protocols.grpc`: `endpoint: 0.0.0.0:4317`, `max_recv_msg_size_mib` unset (inherits default **4 MiB**)<br>• `receivers.otlp/hyperdx.protocols.http`: `endpoint: 0.0.0.0:4318`, `max_request_body_size` unset (inherits default **20 MiB**)<br>• `processors.batch`: `send_batch_size: 10000`, `send_batch_max_size: 0`, `timeout: 5s`<br>• `processors.memory_limiter`: `limit_mib: 1500`, `spike_limit_mib: 512`<br>• `exporters.clickhouse`: `endpoint: tcp://ch-server:9000?dial_timeout=10s`, `database: default`, `json: false`, `timeout: 5s`, `ttl: 720h`<br>• `service.telemetry.logs.level`: `${HYPERDX_LOG_LEVEL}` = `error` |
| ClickHouse table schema | Default `default.otel_traces` (`ENGINE = MergeTree`). Both `SpanAttributes` and `ResourceAttributes` have column type **`Map(LowCardinality(String), String)`**. `Events.Attributes` is `Array(Map(LowCardinality(String), String))` (`BETA_CH_OTEL_JSON_SCHEMA_ENABLED` is off by default). In `users.d/default-user.xml`, the `default` user allows passwordless access only from `127.0.0.1`/`::1` inside the container, so scripts read back via SQL using `docker exec ind-clickstack-main clickhouse-client`. |
| Client and instrumentation versions | `anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1`, `opentelemetry-sdk==1.45.2`, `opentelemetry-exporter-otlp-proto-{http,grpc}==1.45.2`; OpenLLMetry: `opentelemetry-instrumentation-{anthropic,openai,google-generativeai}==0.63.1`; OpenInference: `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7` |
| Repro scripts and raw outputs | `industry/clickstack/test_scenarios.py` → `raw_scenarios.json`; `industry/clickstack/test_limits.py` → `raw_limits.json`; `industry/clickstack/probe_types_and_cache_keys.py` → `raw_probes.json` |

---

## 2. Scenario × Instrumentation Test Results

### 2.1 Minimal Scenario Set: ClickHouse Raw Storage + ClickStack `/llm` Built-In SQL Pricing (Measured: Executed in ClickHouse Using Frontend Bundle SQL, Not Rendered in a Browser)

> Notes:
> 1. **ClickHouse raw storage (measured)**: Across all 27 test runs (including OTLP/HTTP, OTLP/gRPC cross-checks, `TRACECHECK_OUTER_SPAN=1` control, and Gemini `openllmetry` control), ClickHouse `default.otel_traces` persisted **100% of sent spans and token attributes verbatim** (0 missing spans, 0 attribute key/value differences). However, all numeric values are stored as **`String`** inside `Map(LowCardinality(String), String)`.
> 2. **ClickStack `/llm` built-in cost and token aggregation (measured: executed in ClickHouse using SQL from the `/llm` frontend bundle, not rendered in a browser)**: ClickStack 2.47.0 ships a built-in `/llm` page (`/app/packages/app/packages/app/.next/static/chunks/pages/llm-befd3ebcb575a29c.js`; review verified the key list, formula, and `eI` verbatim against the bundle). At query time, it sends ClickHouse SQL and estimates cost with its built-in model price table `Y`. The price table matches ground truth for the tested models: `claude-sonnet-4-5` base input `$3/M`, 5m cache write `$3.75/M`, cache read `$0.30/M`, output `$15/M` (**no 1h cache write rate**); both `gpt-5` and `gemini-2.5-pro` are input `$1.25/M`, cache read `$0.125/M`, output `$10/M`. The "ClickStack `/llm` SQL" columns below come from running that page's actual SQL expressions directly in ClickHouse, without rendering the frontend UI in a browser.

| Provider / Scenario | Stack | Sent / Stored Spans (Traces) | ClickHouse `SpanAttributes` Raw Readback (all `String`) | ClickStack `/llm` SQL Token Summary | ClickStack `/llm` Cost vs. Truth | Verdict |
|---|---|---|---|---|---|---|
| Anthropic `create/cache_write` | `openllmetry` | 2 / 2 (2t) | SDK native: `input='1937', cache_write='1900', cache_read='0', output='111'`<br>OpenLLMetry: `input='1937', cache_creation='1900', cache_read='0', output='111', total='2048'` | `eff_in=3874, cr=0, cw=0, out=222, tot=4096` | ❌ `$0.014952` vs `$0.008901` (**1.680×**; single span `$0.007476` = **0.840×**) | CH storage lossless; ❌ **two compounded bugs**: 2× duplicate spans (#1) + `/llm` recognizes neither canonical `cache_write` nor dotted `cache_creation` (`cw=0`) |
| Anthropic `create/cache_write` | `openinference` | 1 / 1 (1t) | `prompt='1937', cache_write='1900', completion='111', total='2048'` | `eff_in=1937, cr=0, cw=1900, out=111, tot=2048` | ✅ `$0.008901` vs `$0.008901` (1.000×) | ✅ Both storage and `/llm` pricing accurate |
| Anthropic `create/cache_read` | `openllmetry` | 2 / 2 (2t) | SDK native: `input='1954', cache_read='1900', cache_write='13', output='123'`<br>OpenLLMetry: `input='1954', cache_read='1900', cache_creation='13', output='123', total='2077'` | `eff_in=3908, cr=3800, cw=0, out=246, tot=4154` | ❌ `$0.005154` vs `$0.002587` (**1.992×**) | CH storage lossless; ❌ 2× duplicate spans and `cw=13` missed (`cw=0`) |
| Anthropic `create/cache_read` (`OUTER_SPAN=1` control) | `openllmetry` | 3 / 3 (1t) | Keeps `app.request` + 2 sibling LLM spans under the same `TraceId`; all attributes intact | `eff_in=3908, cr=3800, cw=0, out=246, tot=4154` | ❌ `$0.005154` vs `$0.002587` (**1.992×**) | CH storage lossless; ❌ sibling duplicate spans in the same trace are still not deduplicated |
| Anthropic `create/cache_read` | `openinference` | 1 / 1 (1t) | `prompt='1954', cache_read='1900', cache_write='13', completion='123', total='2077'` | `eff_in=1954, cr=1900, cw=13, out=123, tot=2077` | ✅ `$0.002587` vs `$0.002587` (1.000×) | ✅ Both storage and `/llm` pricing accurate |
| Anthropic `create_stream/cumulative` | `openllmetry` | 2 / 2 (2t) | SDK native: `output='123'`; OpenLLMetry: `output='124'` (#2); other fields same as above | `eff_in=3908, cr=3800, cw=0, out=247, tot=4155` | ❌ `$0.005169` vs `$0.002587` (**1.998×**) | CH storage lossless; ❌ inherits #1 (2×), #2 (+1 output), and `/llm` missing `cw` |
| Anthropic `create_stream/cumulative` | `openinference` | 1 / 1 (1t) | `prompt='1954', cache_read='1900', cache_write='13', completion='123', total='2077'` | `eff_in=1954, cr=1900, cw=13, out=123, tot=2077` | ✅ `$0.002587` vs `$0.002587` (1.000×) | ✅ Both storage and `/llm` pricing accurate |
| Anthropic `create/thinking` | `openllmetry` | 2 / 2 (2t) | SDK native: `input='29', output='800', reasoning.output_tokens='650'`<br>OpenLLMetry: `input='29', output='800', total='829'` (missing reasoning, #4) | `eff_in=58, cr=0, cw=0, out=1600, reas=650, tot=1658` | ❌ `$0.024174` vs `$0.012087` (**2.000×**) | CH storage lossless; ❌ 2× double counting (#1) and OpenLLMetry missing reasoning (#4) passed through as-is |
| Anthropic `create/thinking` | `openinference` | 1 / 1 (1t) | `prompt='29', completion='800', reasoning='650', total='829'` | `eff_in=29, cr=0, cw=0, out=800, reas=650, tot=829` | ✅ `$0.012087` vs `$0.012087` (1.000×) | ✅ Both storage and `/llm` pricing accurate |
| Anthropic `create/cache_write_1h` (HTTP & gRPC tested) | `openllmetry` | 2 / 2 (2t) | SDK native preserves private fields `anthropic.usage.cache_creation.ephemeral_1h_input_tokens='1900'`, `ephemeral_5m_input_tokens='0'`; OpenLLMetry preserves `cache_creation='1900'` | `eff_in=3874, cr=0, cw=0, out=222, tot=4096` | ❌ `$0.014952` vs `$0.013176` (**1.135×**; single span `$0.007476` = **0.567×**) | CH preserves 1h private fields intact (HTTP matches gRPC); ❌ `/llm` ignores 1h fields and misses `cw` (priced at $3/M), compounded with 2× duplication to 1.135× |
| Anthropic `create/cache_write_1h` (HTTP & gRPC tested) | `openinference` | 1 / 1 (1t) | `prompt='1937', cache_write='1900', completion='111', total='2048'` (no 1h breakdown, #8) | `eff_in=1937, cr=0, cw=1900, out=111, tot=2048` | ❌ `$0.008901` vs `$0.013176` (**0.676×**) | CH storage lossless; ❌ priced at 5m rate ($3.75/M) instead of 1h rate ($6/M) (#8) |
| Anthropic `create/cache_write_mixed` (extra) | `openinference` / `openllmetry` | 1/1, 2/2 | SDK native preserves `ephemeral_5m='400', ephemeral_1h='1500'` | OI `cw=1900`; OLLM `cw=0` | ❌ OI `$0.008901` (0.725×); OLLM `$0.014952` (1.218×) | Same as above; `/llm` does not support TTL tiers |
| OpenAI `chat/cached` | `openllmetry` | 1 / 1 (1t) | `input='2006', cache_read='1920', output='300', reasoning_tokens='0', total='2306'` | `eff_in=2006, cr=1920, cw=0, out=300, tot=2306` | ✅ `$0.003348` vs `$0.003348` (1.000×) | ✅ Storage lossless; `/llm` subtracts cached subset correctly |
| OpenAI `chat/cached` | `openinference` | 1 / 1 (1t) | `prompt='2006', cache_read='1920', completion='300', reasoning='0', audio='0', total='2306'` | `eff_in=2006, cr=1920, cw=0, out=300, tot=2306` | ✅ `$0.003348` vs `$0.003348` (1.000×) | ✅ Both storage and `/llm` pricing accurate |
| OpenAI `chat/reasoning` | `openllmetry` | 1 / 1 (1t) | `input='120', output='900', gen_ai.usage.reasoning_tokens='640', cache_read='0', total='1020'` | `eff_in=120, cr=0, cw=0, out=900, reas=640, tot=1020` | ✅ `$0.009150` vs `$0.009150` (1.000×) | ✅ Storage lossless; `/llm` recognizes non-canonical `reasoning_tokens` and **does not double-charge** (better than Langfuse #14) |
| OpenAI `chat/reasoning` | `openinference` | 1 / 1 (1t) | `prompt='120', completion='900', reasoning='640', cache_read='0', total='1020'` | `eff_in=120, cr=0, cw=0, out=900, reas=640, tot=1020` | ✅ `$0.009150` vs `$0.009150` (1.000×) | ✅ Both storage and `/llm` pricing accurate |
| OpenAI `chat_stream_no_usage/cached` | `openllmetry` & `openinference` | 1 / 1 (1t) | `{}` (no token attributes) | `eff_in=0, out=0, tot=0` | ⚠️ `$0.000000` (API returned no usage, #13) | ✅ Passes through missing usage as-is; cost shows `$0` |
| Gemini `generate/thinking` | `openinference` | 1 / 1 (1t) | `prompt='120', completion='900', reasoning='640', total='1020'` | `eff_in=120, cr=0, cw=0, out=900, reas=640, tot=1020` | ✅ `$0.009150` vs `$0.009150` (1.000×) | ✅ Both storage and `/llm` pricing accurate |
| Gemini `generate/thinking` (extra control) | `openllmetry` | 1 / 1 (1t) | `input='120', output='900', gen_ai.usage.reasoning_tokens='640', total='1020'` | `eff_in=120, cr=0, cw=0, out=900, reas=640, tot=1020` | ✅ `$0.009150` vs `$0.009150` (1.000×) | ✅ Both storage and `/llm` pricing accurate |

> Note: OpenLIT was skipped per `PROTOCOL.md` (its dependencies pin `anthropic<1.0` / `openai<3.0`, conflicting with the current environment's `anthropic 2.15.0` / `openai 3.61.0`).

---

### 2.2 OTLP gRPC / HTTP Default Receive Limits, Batch Accumulation, and Exact Boundaries (PROTOCOL Item 4)

#### A. Single Large-Payload Spans (3 consecutive calls per group: small / large / small)

| Scenario | Stack | Protocol | Processor | Sent / Stored Spans | Sent / ClickHouse Stored Max Attr Bytes | Client Duration | Collector Error Logs | Client Error Summary |
|---|---|---|---|---|---|---|---|---|
| `payload/text_8m` | `openinference` | gRPC | Simple | 3 / **2** | 8,008,928 / 8,953 (large span lost) | 8.404 s | **0 lines** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`16019673 vs. 4194304`) |
| `payload/text_8m` | `openinference` | gRPC | **Batch** | 3 / **0** | 8,008,928 / 0 | 7.919 s | **0 lines** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`16058369 vs. 4194304`), **entire batch lost** |
| `payload/text_8m` | `openinference` | HTTP | Simple | 3 / **3** | 8,008,928 / **8,008,928** (no truncation) | 1.472 s | 0 lines | ✅ No error; written to ClickHouse intact |
| `payload/text_8m` | `openinference` | HTTP | Batch | 3 / **3** | 8,008,928 / **8,008,928** (no truncation) | 1.063 s | 0 lines | ✅ No error; written to ClickHouse intact |
| `payload/text_8m` | `openllmetry` | gRPC | Simple | 6 / **5** | 8,000,054 / 8,733 (large span lost; its 165 B SDK-native span survived) | 8.738 s | **0 lines** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`8009902 vs. 4194304`) |
| `payload/text_8m` | `openllmetry` | gRPC | **Batch** | 6 / **0** | 8,000,054 / 0 | 8.009 s | **0 lines** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`8031372 vs. 4194304`), **all 6 spans in batch lost** |
| `payload/text_8m` | `openllmetry` | HTTP | Simple | 6 / **6** | 8,000,054 / **8,000,054** (no truncation) | 1.678 s | 0 lines | ✅ No error |
| `payload/text_8m` | `openllmetry` | HTTP | Batch | 6 / **6** | 8,000,054 / **8,000,054** (no truncation) | 1.169 s | 0 lines | ✅ No error |
| `payload/text_2m` | `openinference` | gRPC | Simple / Batch | 3 / **3** | 2,008,928 / **2,008,928** (no truncation) | 1.464 / 1.033 s | 0 lines | ✅ Full span ~4.02 MB < 4 MiB; all passed |
| `payload/image_3m` | `openinference` | gRPC / HTTP | Simple | 3 / **3** | 3,009,072 / **3,009,072** (no truncation) | 1.210 / 1.628 s | 0 lines | ✅ 3 MB base64 image stored intact |

#### B. Batch Accumulation of Medium-Sized Spans Exceeding Limits (Default `BatchSpanProcessor` Config)

| Scenario | Stack | Protocol | Compression | Sent / Stored Spans | Total Attr Bytes in Batch | Collector Error Logs | Client Error Summary |
|---|---|---|---|---|---|---|---|
| 10 × 250 KiB | `openinference` | gRPC | None | 10 / **0** | 5,128,970 B | **0 lines** | ❌ `RESOURCE_EXHAUSTED` (`5138427 vs. 4194304`), **entire batch dropped** |
| 10 × 250 KiB | `openinference` | gRPC | `gzip` | 10 / **0** | 5,128,970 B | **0 lines** | ❌ `RESOURCE_EXHAUSTED` (`received message after decompression larger than max 4194304`), **gzip ineffective** |
| 10 × 250 KiB | `openinference` | HTTP | None | 10 / **10** | 5,128,970 B | 0 lines | ✅ Under HTTP 20 MiB limit |
| 10 × 250 KiB | `openllmetry` | gRPC | None | 20 / **20** | 2,564,780 B | 0 lines | ✅ Single copy of content ~2.56 MB < 4 MiB |
| 20 × 250 KiB | `openllmetry` | gRPC | None | 40 / **0** | 5,129,560 B | **0 lines** | ❌ `RESOURCE_EXHAUSTED` (`5153259 vs. 4194304`), **all 40 spans in batch dropped** |
| 45 × 250 KiB | `openinference` | HTTP | None | 45 / **0** | 23,080,407 B | **0 lines** | ❌ `Failed to export spans batch code: 400, reason: Bad Request`, **exceeds HTTP 20 MiB; entire batch dropped** |
| 45 × 250 KiB | `openinference` | HTTP | `gzip` | 45 / **0** | 23,080,410 B | **0 lines** | ❌ `Failed to export spans batch code: 400, reason: Bad Request`, **HTTP gzip also ineffective** |

#### C. Exact Receive Boundaries, No-Truncation Limits, Protocol-Level Duplication, and Auth Probes

| Probe | Input Spec | Result | Exact Response / Verification |
|---|---|---|---|
| OTLP/gRPC exact limit | Exactly `4,194,304 B` (4 MiB) serialized | ✅ Accepted and stored (1 row) | No error |
| OTLP/gRPC limit + 1 B | `4,194,305 B`, uncompressed | ❌ Rejected (0 rows, 0 Collector error logs) | `StatusCode.RESOURCE_EXHAUSTED: grpc: received message larger than max (4194305 vs. 4194304)` |
| OTLP/gRPC limit + 1 B + gzip | `4,194,305 B` decompressed, gzip-compressed | ❌ Rejected (0 rows, 0 Collector error logs) | `StatusCode.RESOURCE_EXHAUSTED: grpc: received message after decompression larger than max 4194304` |
| OTLP/HTTP exact limit | Request body exactly `20,971,520 B` (20 MiB) | ✅ `HTTP 200`, 1 row stored | `{"partialSuccess":{}}`; `SpanAttributes['probe.payload']` read back `20,971,020 B` with no truncation |
| OTLP/HTTP limit + 1 B | Request body `20,971,521 B` (20 MiB + 1 B) | ❌ `HTTP 400` (0 rows, 0 Collector error logs) | `{"code":3,"message":"http: request body too large"}` |
| OTLP/HTTP limit + 1 B + gzip | `20,971,521 B` decompressed, only `20,721 B` compressed on the wire | ❌ `HTTP 400` (0 rows, 0 Collector error logs) | `{"code":3,"message":"http: request body too large"}` |
| Single-attribute limit and integrity | Single `gen_ai.input.messages` = `18,874,368 B` (18 MiB) over HTTP | ✅ `HTTP 200`, ClickHouse readback **100% intact** | `length()=18874368`, SHA-256 `7bd4b859...ea48b3df` byte-for-byte identical, `gen_ai.usage.input_tokens='9999'` |
| Multi-byte UTF-8 Chinese + Emoji | Chinese text + `😀`, `25,500 B` (`8,500` chars) | ✅ No truncation, no mojibake | `length()=25500, lengthUTF8()=8500`, SHA-256 100% match |
| Protocol-level duplicate (same `TraceId + SpanId`) | Two HTTP POSTs sending the exact same span | ⚠️ **ClickHouse stored 2 rows (no deduplication)** | `MergeTree` keeps 2 identical rows (unlike Jaeger in-memory storage, which deduplicates to 1) |
| Unauthenticated request with `INGESTION_API_KEY` set but no Team created | OTLP/HTTP request with no `Authorization` header | ⚠️ **`HTTP 200` and ingested normally (1 row)** | In `opampController.js`, `collectorAuthenticationEnforced` is `undefined` when no Team exists, so `bearertokenauth/hyperdx` is not attached |

---

## 3. Key Findings

### Finding 1: Zero-flag startup prints a banner advertising OTLP endpoints, but the OTLP receiver is not wired into the pipeline (requires creating a Team in the UI or setting `INGESTION_API_KEY`) [measured + inferred]
- **Normal onboarding context**: `clickhouse/clickstack-all-in-one:2.47.0` sets `IS_LOCAL_APP_MODE="REQUIRED_AUTH"` by default (`/etc/local/entry.sh`). The normal flow in this mode is to create a Team in the Web UI and obtain an ingestion key first, after which the collector wires up OTLP (wiring after Team creation is **inferred, untested**). Thus, unreachable ports on zero-flag startup reflect an incomplete onboarding step. The issue is that the startup banner **misleads** users into thinking the ports are ready:
  ```text
  Send OpenTelemetry data via:
    http/protobuf: OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
    gRPC: OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317
  ```
- **Observed behavior (measured)**: On zero-flag startup, `netstat -tlnp` shows **no process listening on 4317 or 4318**. Running `curl -X POST http://127.0.0.1:42118/v1/traces` from the host fails immediately:
  ```text
  curl: (52) Empty reply from server
  ```
- **Root cause (measured by inspecting `/app/packages/api/build/opamp/controllers/opampController.js` and `/etc/otel/supervisor-data/effective.yaml`)**: When no Team exists in MongoDB and `INGESTION_API_KEY` is unset, OpAMP pushes `service.pipelines.traces.receivers` as `['nop']` to `otelcontribcol`. `otlp/hyperdx` is not attached to any pipeline.
- **Auth detail in the intermediate no-Team state (measured, scoped)**: When launched with `-e INGESTION_API_KEY=...` **before any Team is created in the UI**, `otlp/hyperdx` joins the pipeline and listens on 4317/4318. Because `teams[0]?.collectorAuthenticationEnforced` is `undefined`, OpAMP **does not attach the `bearertokenauth/hyperdx` extension**. Measured: OTLP requests with no `Authorization` header return `HTTP 200` and write to ClickHouse. **Scope**: This applies only to the intermediate "key set, no Team created" bootstrap state. Auth behavior after creating a Team with `collectorAuthenticationEnforced` enabled was not tested (see Limit 3) and must not be extrapolated as "ClickStack skips OTLP authentication."

### Finding 2: ClickHouse `default.otel_traces` preserves 100% of token attributes without truncation, but stores everything as `String`, creating type traps for direct SQL aggregation and comparison [measured]
- The default schema script (`/etc/otel/schema/seed/00005_otel_traces.sql`) defines `SpanAttributes` as **`Map(LowCardinality(String), String)`** (`BETA_CH_OTEL_JSON_SCHEMA_ENABLED` is off by default).
- Across all 27 minimal scenarios and type probes, every `gen_ai.usage.*`, `llm.token_count.*`, and Anthropic SDK private TTL key (`anthropic.usage.cache_creation.ephemeral_1h_input_tokens`, `ephemeral_5m_input_tokens`) was preserved **100% verbatim** with zero dropped keys and zero truncation (even an 18 MiB single attribute, a 20 MiB request body, and 25.5 KB of Chinese/Emoji text were byte-for-byte lossless).
- **All-type stringification (measured)**: OTLP `intValue` (`1937`, `9007199254740993`) → `"1937"`, `"9007199254740993"`; `doubleValue` (`0.008901`) → `"0.008901"`; `boolValue` (`true`) → `"true"`; `arrayValue` → `'["end_turn","stop"]'`; `kvlistValue` → `'{"ephemeral_1h":1900,"ephemeral_5m":0}'`.
- **Direct SQL traps (measured)**:
  - Direct aggregation throws a type error:
    ```text
    Code: 43. DB::Exception: Received from localhost:9000. DB::Exception: Illegal type String of argument for aggregate function sum. (ILLEGAL_TYPE_OF_ARGUMENT)
    ```
  - Direct comparison is lexicographical: `SELECT '900' > '2006'` returns **`1`** (true). Any ClickHouse SQL aggregating LLM usage must wrap each `SpanAttributes['...']` in `toInt64OrZero(...)` or `toFloat64OrZero(...)`.

### Finding 3: ClickStack 2.47.0's built-in `/llm` dashboard recognizes neither the OTel canonical key `gen_ai.usage.cache_write.input_tokens` nor OpenLLMetry 0.55+'s `gen_ai.usage.cache_creation.input_tokens`, understating Anthropic cache-write cost to 0.840× [measured: executed in ClickHouse using SQL from the `/llm` frontend bundle, not rendered in a browser]
- From `/app/packages/app/packages/app/.next/static/chunks/pages/llm-befd3ebcb575a29c.js` inside the container, the complete key list ClickStack `/llm` uses for `cacheWriteInputTokens` is:
  ```js
  ["gen_ai.usage.cache_creation_input_tokens", "llm.token_count.prompt_details.cache_write",
   "ai.usage.inputTokenDetails.cacheWriteTokens", "cache_write_tokens", "cache_creation_tokens"]
  ```
- **Double omission**: The list only includes the legacy underscored key `gen_ai.usage.cache_creation_input_tokens` (OpenLLMetry ≤ 0.50.1) and OpenInference's `llm.token_count.prompt_details.cache_write`. It misses **both the OTel GenAI canonical name `gen_ai.usage.cache_write.input_tokens` (emitted by Anthropic SDK 2.x native spans) and OpenLLMetry 0.55.0–0.63.1's renamed dotted key `gen_ai.usage.cache_creation.input_tokens`**.
- **ClickHouse SQL A/B check (measured, executing frontend bundle SQL)** (same Anthropic cache-write call: base=37, cache_write=1900, output=111, truth `$0.008901`):
  - `gen_ai.usage.cache_write.input_tokens` (OTel canonical / Anthropic SDK native) → `cs_cache_write_input_tokens = 0`, estimated cost **`$0.007476`** (**0.840×**; cache writes billed at the $3/M base input rate instead of $3.75/M)
  - `gen_ai.usage.cache_creation.input_tokens` (OpenLLMetry 0.63.1) → `cs_cache_write_input_tokens = 0`, estimated cost **`$0.007476`** (**0.840×**)
  - `gen_ai.usage.cache_creation_input_tokens` (legacy underscore name) → `cs_cache_write_input_tokens = 1900`, estimated cost **`$0.008901`** (**1.000×**)
  - `llm.token_count.prompt_details.cache_write` (OpenInference) → `cs_cache_write_input_tokens = 1900`, estimated cost **`$0.008901`** (**1.000×**)
- **1-hour cache writes are also unsupported (measured: executing frontend bundle SQL)**: Built-in price table `Y` has no 1h TTL rate, and `/llm` does not read `anthropic.usage.cache_creation.ephemeral_1h_input_tokens`. In `create/cache_write_1h`, OpenInference is priced at the 5m rate as `$0.008901` (**0.676×** vs. truth `$0.013176`), while a single Anthropic SDK native span is priced at the base input rate as `$0.007476` (**0.567×**).

### Finding 4: Duplicate spans are not deduplicated in ClickHouse `MergeTree` or the `/llm` dashboard (2× double counting) [measured (executed in ClickHouse using `/llm` frontend bundle SQL, not rendered in a browser) + inferred]
- **Semantic duplicates (Anthropic SDK 2.15.0 + OpenLLMetry 0.63.1, #1)**: Whether emitted in separate traces (no outer span) or as sibling spans in the same trace (`TRACECHECK_OUTER_SPAN=1`), ClickHouse stores both rows verbatim. ClickStack `/llm`'s `eI` aggregation formula filters to cost-bearing spans only when the same `ServiceName` has spans carrying `gen_ai.usage.cost` / `llm.cost.total` / `cost_usd`. Neither Anthropic SDK nor OpenLLMetry emits cost attributes, so `/llm` **sums usage and cost across both spans**:
  - `create/thinking`: **`$0.024174` vs `$0.012087` (2.000×)**
  - `create/cache_read`: **`$0.005154` vs `$0.002587` (1.992×)** (2× compounded with missing 13 cache_write tokens)
  - `create_stream/cumulative`: **`$0.005169` vs `$0.002587` (1.998×)** (further compounded with OpenLLMetry #2's +1 output token)
  - `create/cache_write`: **`$0.014952` vs `$0.008901` (1.680×)** (2× compounded with 0.840× undercount)
- **Potential side effect of service-level `eI` logic (measured A/B SQL + inferred)**: A/B SQL testing confirmed that when the same `ServiceName` has 1 span with `gen_ai.usage.cost` and 1 span without cost, `eI` filters out the span without cost (`ei_calls=1`). [Inferred] If a single microservice mixes "cost-reporting LLM paths" and "non-cost-reporting LLM paths" (e.g., some calls go through a cost-reporting gateway and others call an SDK directly), the `/llm` dashboard will completely drop tokens and costs for all calls on the latter path.
- **Note (general ClickHouse `MergeTree` behavior, minor impact on LLM cost, measured)**: Sending a span with identical `TraceId`, `SpanId`, and fields in two HTTP POSTs produces 2 rows in ClickHouse `otel_traces` (`ENGINE = MergeTree`), with no protocol-level deduplication (unlike Jaeger's in-memory store).

### Finding 5: OpenAI and Gemini inclusive-cache semantics and reasoning tokens are priced accurately in ClickStack `/llm`, avoiding Langfuse #14 double-charging [measured (executed in ClickHouse using `/llm` frontend bundle SQL, not rendered in a browser) + inferred]
- [Measured (executing frontend bundle SQL)] For OpenAI `chat/cached`, `chat/reasoning`, and Gemini `generate/thinking` under both `openllmetry` and `openinference`, tokens and costs computed by ClickStack `/llm` SQL match ground truth at **1.000×** (`$0.003348`, `$0.009150`).
- Cause: The `costUsd` formula prices only `uncachedInputTokens`, `cachedInputTokens`, `cacheWriteInputTokens`, and `outputTokens`. It **does not add `reasoningTokens` as an extra charge**, while recognizing OpenLLMetry's non-canonical `gen_ai.usage.reasoning_tokens` for display. For inclusive cache semantics, it uses the heuristic `if(cached + cache_write > input, input + cached + cache_write, input)`, which handles OpenAI/Gemini/OpenInference inclusive counts correctly.
- [Inferred (untested, positive)] From the same formula `if(u + d > i, i + u + d, i)`, OpenLIT-style exclusive input (e.g., `input=41, cache_read=1900`, where `cached > input`) will be **correctly recognized as exclusive** and have the cached tokens added back. README #18 therefore will not trigger in ClickStack `/llm` on cache-hit calls (unlike OpenObserve's `0.952×`).
- [Inferred (untested, edge case)] Conversely, when exclusive semantics have `cached + cache_write <= input` (e.g., unmerged `input=2000, cached=100`), the heuristic misclassifies them as inclusive, undercounting `effectiveInputTokens` and erroneously subtracting from `uncachedInputTokens`.

### Finding 6: Built-in OTel Collector default receive limits are gRPC 4 MiB / HTTP 20 MiB; exceeding them silently drops the entire batch, gzip does not help, and server error logs are 0 lines [measured]
- `otelcol-hyperdx 0.165.0`'s `otlp/hyperdx` receiver does not override size limits and inherits OTel Collector defaults:
  - **OTLP/gRPC exact limit `4,194,304 B` (4 MiB)**: `4,194,304 B` is ingested; `4,194,305 B` is immediately rejected:
    - Uncompressed: `StatusCode.RESOURCE_EXHAUSTED: grpc: received message larger than max (4194305 vs. 4194304)`
    - With gzip: `StatusCode.RESOURCE_EXHAUSTED: grpc: received message after decompression larger than max 4194304`
  - **OTLP/HTTP exact limit `20,971,520 B` (20 MiB)**: `20,971,520 B` returns `HTTP 200 {"partialSuccess":{}}` and ingests intact; `20,971,521 B` (even when gzip-compressed to `20,721 B`) returns `HTTP 400`:
    - Server response body: `{"code":3,"message":"http: request body too large"}`
    - OTel Python HTTP exporter log: `Failed to export spans batch code: 400, reason: Bad Request`
- **Large payload and batch accumulation impact (measured)**:
  - Single large span `payload/text_8m` over gRPC: `SimpleSpanProcessor` drops the large span (OpenInference `2/3`, OpenLLMetry `5/6`) and client retries block for `8.4–8.7 s`; `BatchSpanProcessor` **drops the entire batch (`0/3`, `0/6`)**. Switching to HTTP ingests all spans intact with no truncation.
  - Accumulated medium prompts (default `BatchSpanProcessor`): OpenInference `10 × 250 KiB` over gRPC (~`5.14 MB`) drops **0/10** with or without gzip; OpenLLMetry `10 × 250 KiB` (~2.56 MB) passes (20/20), but `20 × 250 KiB` (~5.15 MB) drops **0/40**; OpenInference `45 × 250 KiB` (~23.08 MB) over HTTP drops **0/45** with or without gzip.
- **Complete server silence (measured)**: Under the default `HYPERDX_LOG_LEVEL=error` and `CLICKHOUSE_LOG_LEVEL=error`, all rejected gRPC and HTTP requests above produce **0 error lines** in `/var/log/otel-collector.log` (aside from the 30-second OpAMP heartbeat), `/var/log/clickhouse.log`, and `docker logs`.

---

## 4. Limits of the Test

1. **No browser login or UI rendering of `/llm`**: Following the test protocol (no account registration), no HyperDX Team was created and `/llm` was not rendered in a browser. Instead, the SQL generation expressions and built-in price table were extracted directly from the container's production bundle (`/app/packages/app/packages/app/.next/static/chunks/pages/llm-befd3ebcb575a29c.js`) and executed directly against the local ClickHouse instance for every scenario.
2. **`BETA_CH_OTEL_JSON_SCHEMA_ENABLED=true` not tested**: ClickStack disables JSON column mode by default and uses `Map(LowCardinality(String), String)`. Numeric type preservation and `/llm` query paths under the experimental ClickHouse JSON column type were not tested.
3. **Post-Team `collectorAuthenticationEnforced=true` OTLP auth not tested**: Only the two account-free states were tested: default zero-flag startup (OTLP ports not listening) and `INGESTION_API_KEY` only (auth header not enforced).
4. **High-concurrency ClickHouse writes and 5-second export timeout not tested**: `exporters.clickhouse.timeout` defaults to `5s` and `batch.send_batch_size` to `10000`. Single 18–20 MiB spans ingested within timeout under low local load, but whether high-throughput concurrent large batches hit the `5s` timeout or `memory_limiter` (1500 MiB) drops was not tested.
5. **OpenLIT skipped**: Skipped per `PROTOCOL.md` because it requires `--override`.
6. **Modified Collector limits not retested**: Raising `max_recv_msg_size_mib` / `max_request_body_size` via `CUSTOM_OTELCOL_CONFIG_FILE` was not tested (by OTel Collector architecture, inferred to lift the receiver cap, with the next hop bounded by ClickHouse `max_query_size` / network buffers; untested).
