English | [中文](RESULT.zh-CN.md)

# Langfuse AI Gateway Test Report

> **Status and Review Note**: On 2026-12-01, all wording revisions per `industry/REVIEW-wave3.md` Section 4 were completed, `.env.example` and `setup_gateway.py` were filled in, and the follow-up script `run_budget_and_modes_test.py` reproduced Finding #5 (`ingestionMode="NONE"` disabling spend limits), `USAGE` mode, and the `ANTHROPIC_OPEN_TELEMETRY=false` control (full raw output in `gateway_budget_and_modes.json`). **Unresolved (review status)**: `REVIEW-wave3.md` only statically verified the initial raw JSON (containers were not independently rerun because local `.env` generation was not approved), and the Finding #5 follow-up results have not yet undergone secondary verification by devin; until devin verifies it, Finding #5 is excluded from the public release list.

## 1. Service Under Test, Versions, and Setup

- **Service**: Langfuse AI Gateway (open-source Rust proxy, paired with self-hosted Langfuse v4 control plane and ingestion pipeline)
- **Exact image and package versions**:
  - `docker.langfuse.com/langfuse/ai-gateway:4`: `4.88.0` (commit `9eea2e60a1222936d78a28a0f0b2cafe690fc2a5`, digest `sha256:44d58fc713e0ec0de2a7c584919983fd61a5da9dd2958c7578b6bb376fab4a82`, reused local image)
  - `docker.langfuse.com/langfuse/langfuse:4`: `4.88.0` (digest `sha256:272161cfd9e46934c693fbcd9ef160b1b7499a38bc4f836fac78cfa77eb46ccc`)
  - `docker.langfuse.com/langfuse/langfuse-worker:4`: `4.88.0` (digest `sha256:952869378c3fbb322be31d3aeec85034125ff02e3ab26fbb30b3c38d4b25a944`)
  - Dependencies: `postgres:17`, `clickhouse/clickhouse-server:26.3.62.3`, `redis:7`, `cgr.dev/chainguard/minio:latest` (all reused local images)
  - Client SDKs: `anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1`
  - Client instrumentation stacks: `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`, `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`
- **Isolated instance and runtime config** (compose file in [docker-compose.yml](docker-compose.yml), env template in [.env.example](.env.example), init script in [setup_gateway.py](setup_gateway.py), self-contained budget & ingestion mode follow-up script in [run_budget_and_modes_test.py](run_budget_and_modes_test.py)):
  - Container prefix `ind-langfuse-gateway-*`, all ports bound to `127.0.0.1` and configured via `docker-compose.yml` env vars: initial full run used `44600–44622`; subsequent follow-up for Finding #5 / `USAGE` & `NONE` modes / `ANTHROPIC_OPEN_TELEMETRY=false` control used `45300–45322` (`langfuse-web` `45300`, `langfuse-ai-gateway` `45301`, `langfuse-worker` `45302`, `minio` `45303/45304`, `clickhouse` `45305/45306`, `redis` `45307`, `postgres` `45308`, `mock_bridge` `45311/45312` -> `mock_*` `45321/45322`).
  - Reused the healthcheck dependency from `backends/langfuse/docker-compose.override.yml` (worker waits for web to be healthy); measured default pricing sync completed on first startup (`Finished upserting default model prices in 533ms`, did not trigger Finding #5).
  - Enabled gateway control plane: `LANGFUSE_AI_GATEWAY_SERVICE_KEY` (random shared secret) + `LANGFUSE_AI_GATEWAY_JWT_PRIVATE_KEY` (locally generated ES256 P-256 PEM key); also configured SSRF allowlist on `langfuse-web`, `langfuse-worker`, and `langfuse-ai-gateway` (`LANGFUSE_LLM_CONNECTION_WHITELISTED_HOST="host.docker.internal,localhost,127.0.0.1"` plus private CIDRs) to reach host mocks. The follow-up script `run_budget_and_modes_test.py --manage-stack` generates ephemeral keys in memory and passes them via process env vars to containers without printing or writing them to disk.
  - Upstream mocks reused the repo's unmodified `mock_anthropic.py` and `mock_openai.py`, fronted by [mock_bridge.py](mock_bridge.py) to serve `/v1/models` catalog sync, record actual upstream paths/headers/bodies, and inject scenario headers per case since the gateway strips custom `x-tracecheck-*` headers.
  - Via Langfuse Web tRPC APIs ([setup_gateway.py](setup_gateway.py) / [run_budget_and_modes_test.py](run_budget_and_modes_test.py)), set org gateway to `ingestionMode="FULL"` and `defaultIngestionProjectId="ind-lf-gw-proj"`, created `ANTHROPIC` (`mock-anthropic`) and `OPENAI` (`mock-openai`) connections pointing to local mocks and synced model catalogs, and called `aiGateway.createApiKey` with `spendLimit: {"interval": "DAILY", "limitUsd": 1000}` to create a Service Account Gateway Key with a `$1000/DAILY` spend limit (added as Step 8 of `setup_gateway.py`, writing `gateway_spend_key.json` for `run_gateway_tests.py` and `run_probes.py`) so we could read both **Langfuse v2 observations API dashboard cost** and **AI Gateway Rust-side Redis Spend Counter real-time spend**.
- **Langfuse built-in pricing table (measured from Postgres `models`/`pricing_tiers`/`prices`)**:
  - `claude-sonnet-4-5-20250929`: input `$3.00/M`, output `$15.00/M`, 5m cache write `$3.75/M` (1.25×, `cache_creation_input_tokens` / `input_cache_creation_5m`), 1h cache write `$6.00/M` (2.0×, `input_cache_creation_1h`), cache read `$0.30/M` (0.1×).
  - `gpt-5`: input `$1.25/M`, cached input `$0.125/M` (0.1×), output `$10.00/M` (including reasoning).
  - `gemini-2.5-pro` (default tier): input `$1.25/M`, cached input `$0.125/M`, output `$10.00/M` (including thinking/reasoning).
  - All ground-truth costs in the tables below use these official/built-in unit prices.

---

## 2. Test Results Summary

### 2.1 Pure Official SDKs via Langfuse AI Gateway (No Client OTel Export; 3-Way Check: Ground Truth vs Langfuse Dashboard vs Gateway Redis Spend)

> Scripts: [run_gateway_tests.py](run_gateway_tests.py), [run_probes.py](run_probes.py), [run_budget_and_modes_test.py](run_budget_and_modes_test.py); raw data: [gateway_sdk_results.json](gateway_sdk_results.json), [gateway_probes.json](gateway_probes.json), [gateway_budget_and_modes.json](gateway_budget_and_modes.json). Every scenario used a unique `traceparent` to query Langfuse `/api/public/v2/observations` by exact `traceId`.

| Scenario × Access Path | Ground Truth (in / out / cost) | Langfuse `GENERATION` Count | Langfuse Stored `usageDetails` | Langfuse Cost (vs Truth) | Gateway Redis Spend (vs Truth) | Verdict |
|---|---|---|---|---|---|---|
| **Anthropic native (`/anthropic/v1/messages`, `claude-sonnet-4-5-20250929`)** | | | | | | |
| `create/cache_write` | 1937 (37+1900 cw) / 111 / `$0.008901` | 1 | `input_tokens=37, cache_creation_input_tokens=1900, cache_read_input_tokens=0, output_tokens=111, total=2048` | `$0.008901` (1.000×) | `$0.008901` (1.000×) | ✅ Exact |
| `create/cache_read` | 1954 (41+13 cw+1900 cr) / 123 / `$0.00258675` | 1 | `input_tokens=41, cache_creation_input_tokens=13, cache_read_input_tokens=1900, output_tokens=123, total=2077` | `$0.00258675` (1.000×) | `$0.00258675` (1.000×) | ✅ Exact |
| `create_stream/output_only` | 1954 / 123 / `$0.00258675` | 1 | `input_tokens=41, cache_creation_input_tokens=13, cache_read_input_tokens=1900, output_tokens=123, total=2077` | `$0.00258675` (1.000×) | `$0.00258675` (1.000×) | ✅ Exact (no +1 placeholder bug) |
| `create_stream/cumulative` | 1954 / 123 / `$0.00258675` | 1 | Same as above (`total=2077`) | `$0.00258675` (1.000×) | `$0.00258675` (1.000×) | ✅ Exact (does not sum start+delta) |
| `create/thinking` | 29 / 800 (incl. 650 thinking) / `$0.012087` | 1 | `input_tokens=29, output_tokens=800, total=829` (**no thinking field**) | `$0.012087` (1.000×) | `$0.012087` (1.000×) | ⚠️ Cost exact, but drops `thinking_tokens` (Finding #2) |
| `create_stream/thinking_cumulative` & `output_only` | 29 / 800 (incl. 650 thinking) / `$0.012087` | 1 each | `input_tokens=29, output_tokens=800, total=829` (**no thinking field**) | `$0.012087` (1.000×) | `$0.012087` (1.000×) | ⚠️ Cost exact, but drops `thinking_tokens` (Finding #2) |
| `create/cache_write_1h` | 1937 (1900×1h) / 111 / `$0.013176` | 1 | `input_tokens=37, input_cache_creation_5m=0, input_cache_creation_1h=1900, output_tokens=111, total=2048` | `$0.013176` (1.000×) | `$0.013176` (1.000×) | ✅ 1h billed accurately at 2× tier |
| `create/cache_write_mixed` (400×5m + 1500×1h) | 1937 / 111 / `$0.012276` | 1 | `input_tokens=37, input_cache_creation_5m=400, input_cache_creation_1h=1500, output_tokens=111, total=2048` | `$0.012276` (1.000×) | `$0.012276` (1.000×) | ✅ Mixed 5m+1h tiered pricing exact |
| `create_stream/cache_write_1h` | 1937 (1900×1h) / 111 / `$0.013176` | 1 | `input_tokens=37, input_cache_creation_5m=0, input_cache_creation_1h=1900, output_tokens=111, total=2048` | `$0.013176` (1.000×) | `$0.013176` (1.000×) | ✅ Streaming preserves `message_start` 1h breakdown and bills accurately |
| `create_stream/cache_write_mixed` | 1937 / 111 / `$0.012276` | 1 | `input_tokens=37, input_cache_creation_5m=400, input_cache_creation_1h=1500, output_tokens=111, total=2048` | `$0.012276` (1.000×) | `$0.012276` (1.000×) | ✅ Streaming mixed tiered pricing exact |
| `create_stream/early_stop` (unbuffered SSE, client disconnects right after `message_start`) | By received `message_start` usage: input 1954 + placeholder output 1 / `$0.00075675` | 1 (`WARNING`) | `input_tokens=41, cache_creation_input_tokens=13, cache_read_input_tokens=1900, output_tokens=1, total=1955` | `$0.00075675` | `$0.00075675` | ✅ Preserves received input/cache usage and marks `Client cancelled the response` |
| `create_stream/mid_fail` (unbuffered SSE, upstream drops after 2 events) | By received `message_start` usage: input 1954 + placeholder output 1 / `$0.00075675` | 1 (`ERROR`) | `input_tokens=41, cache_creation_input_tokens=13, cache_read_input_tokens=1900, output_tokens=1, total=1955` | `$0.00075675` | `$0.00075675` | ✅ Preserves received input/cache usage and marks `Provider transport error (HTTP 200)` |
| **OpenAI (`/openai/v1/chat/completions` & `/openai/v1/responses`, `gpt-5`)** | | | | | | |
| `chat/cached` | 2006 (86+1920 cr) / 300 / `$0.0033475` | 1 | `input=86, input_cached_tokens=1920, output=300, output_reasoning_tokens=0, total=2306` | `$0.0033475` (1.000×) | `$0.0033475` (1.000×) | ✅ Exact (properly subtracts cached subset) |
| `chat/reasoning` | 120 / 900 (260+640 reas) / `$0.009150` | 1 | `input=120, output=260, output_reasoning_tokens=640, total=1020` | `$0.009150` (1.000×) | `$0.009150` (1.000×) | ✅ Exact (properly subtracts reasoning subset, no #14 double billing) |
| `chat_stream_usage/cached` & `reasoning` | Same as above | 1 each | Identical to non-streaming | 1.000× | 1.000× | ✅ Exact |
| `chat_stream_no_usage/cached` | 2006 / 300 / `$0.0033475` | 1 | `input=86, input_cached_tokens=1920, output=300, total=2306` | `$0.0033475` (1.000×) | `$0.0033475` (1.000×) | ✅ Gateway auto-injects `include_usage=True` and passes final chunk through to client verbatim (Finding #3) |
| `chat_stream_no_usage/reasoning` | 120 / 900 / `$0.009150` | 1 | `input=120, output=260, output_reasoning_tokens=640, total=1020` | `$0.009150` (1.000×) | `$0.009150` (1.000×) | ✅ Same as above (Finding #3) |
| `responses/cached` & `reasoning` | Same as above | 1 each | `input=86, input_cached_tokens=1920, output=300` / `input=120, output=260, output_reasoning_tokens=640` | 1.000× | 1.000× | ✅ Exact |
| `responses_stream/cached` & `reasoning` (`responses.create(stream=True)`) | Same as above | 1 each | Same as non-streaming | 1.000× | 1.000× | ✅ Exact |
| **Gemini (`google-genai` 3.6.1 and OpenAI-compat probes)** | | | | | | |
| `gemini/native_sdk/thinking` (`google-genai` directly to gateway) | 120 / 900 / `$0.009150` | 0 | — | — | — | ❌ `404 Not Found` (gateway has no native Google route, Finding #4) |
| `GOOGLE_AI_STUDIO` connection with custom `baseURL` | — | — | — | — | — | ❌ `400 BAD_REQUEST` rejects custom baseURL (Finding #4) |
| `gemini/oai_compat` bare model name `gemini-2.5-pro` (via `mock-openai` connection) | 120 / 900 / `$0.009150` | 0 | — | — | — | ❌ `400 Invalid gateway model` |
| `gemini/oai_compat` with connection prefix `mock-openai:gemini-2.5-pro` (`reasoning`) | 120 / 900 / `$0.009150` | 1 | `input=120, output=260, output_reasoning_tokens=640, total=1020` | `$0.009150` (1.000×) | `$0.009150` (1.000×) | ✅ Accurately recognized and billed in OpenAI-compat format |
| **Large Payloads and Ingestion Mode Boundaries** | | | | | | |
| `payload/8m_anthropic` (8 MiB request body) | 1954 / 123 / `$0.00258675` | 1 | `total=2077`; `input=null`, metadata explicitly sets `input_omitted="size_limit"` (5 MiB threshold) | `$0.00258675` (1.000×) | `$0.00258675` (1.000×) | ✅ Omits oversized input while preserving exact tokens and cost (Finding #6) |
| `payload/17m_anthropic` (17 MiB request body, over 16 MiB default limit) | — | 0 | — | — | — | ❌ Gateway rejects: `413 request_too_large` (Finding #6) |
| `ingestionMode="USAGE"` (`openai/chat/cached`, [gateway_budget_and_modes.json](gateway_budget_and_modes.json)) | 2006 / 300 / `$0.0033475` | 1 | `input=null, output=null`, `input=86, input_cached_tokens=1920, output=300, total=2306` | `$0.0033475` (1.000×) | `$0.0033475` (1.000×) | ✅ Content omitted; billing and budget both work (follow-up measured) |
| `ingestionMode="NONE"` (3 consecutive calls on Key with `$0.005/DAILY` limit, [gateway_budget_and_modes.json](gateway_budget_and_modes.json)) | 3×`$0.0033475` = `$0.0100425` | 0 | — | — | **`$0.0` (3/3 returned 200, budget not enforced!)** | ❌ Switching to `NONE` silently disables existing spend limits (Finding #5, follow-up measured) |

---

### 2.2 Client Instrumentation Stacks (`PROTOCOL.md` Minimal Scenarios) via Langfuse AI Gateway with Client OTLP Export to the Same Langfuse

> Script: [run_stack_tests.py](run_stack_tests.py); raw data: [gateway_stack_results.json](gateway_stack_results.json). Each call was wrapped in an outer app span (`app.<case>`), exporting client OTLP to the same Langfuse (`http://127.0.0.1:44600/api/public/otel/v1/traces`), while the gateway remained on `ingestionMode="FULL"` writing to the same project.

| Provider × Client Stack | Scenario | Calls Sent | Stored Langfuse `GENERATION` Count (Same `traceId`) | Stored Scope Composition | Total Tokens (vs Truth) | Total Cost (vs Truth) | Verdict |
|---|---|---|---|---|---|---|---|
| **Anthropic × `sdk_only`** (`anthropic==2.15.0` only, zero 3rd-party instrumentation) | `create/cache_write` | 1 | **2** (2/2 same trace) | `langfuse-ai-gateway` + `com.anthropic.sdk.python` | 4096 / 2048 (**2.000×**) | `$0.017802` / `$0.008901` (**2.000×**) | ❌ Doubles even with zero 3rd-party instrumentation (Finding #1) |
| | `create/cache_read` | 1 | **2** (2/2 same trace) | Same as above | 4154 / 2077 (**2.000×**) | `$0.005174` / `$0.002587` (**2.000×**) | ❌ Same as above |
| | `create_stream/cumulative` | 1 | **2** (2/2 same trace) | Same as above | 4154 / 2077 (**2.000×**) | `$0.005174` / `$0.002587` (**2.000×**) | ❌ Same as above |
| | `create/thinking` | 1 | **2** (2/2 same trace) | Same as above | 1658 / 829 (**2.000×**) | `$0.024174` / `$0.012087` (**2.000×**) | ❌ Same as above |
| | `create/cache_write_1h` | 1 | **2** (2/2 same trace) | Same as above | 4096 / 2048 (**2.000×**) | `$0.026352` / `$0.013176` (**2.000×**) | ❌ Same as above (both billed accurately at 1h then summed to 2×) |
| **Anthropic × `sdk_only` + `ANTHROPIC_OPEN_TELEMETRY=false`** (follow-up control, [gateway_budget_and_modes.json](gateway_budget_and_modes.json)) | `create/cache_read` | 1 | **1** (0/1 same trace, gateway starts separate trace) | `langfuse-ai-gateway` | 2077 / 2077 (**1.000×**) | `$0.002587` / `$0.002587` (**1.000×**) | ✅ Eliminates double billing, but client stops auto-injecting `traceparent`, splitting app parent span and gateway into 2 traces (Finding #1) |
| **Anthropic × `openllmetry`** (`0.63.1`) | `create/cache_write` | 1 | **3** (3/3 same trace) | Gateway + SDK native + OpenLLMetry | 6144 / 2048 (**3.000×**) | `$0.026703` / `$0.008901` (**3.000×**) | ❌ 3 copies of usage in same trace (Finding #1) |
| | `create/cache_read` | 1 | **3** (3/3 same trace) | Same as above | 6231 / 2077 (**3.000×**) | `$0.007760` / `$0.002587` (**3.000×**) | ❌ Same as above |
| | `create_stream/cumulative` | 1 | **3** (3/3 same trace) | Same as above | 6232 / 2077 (**3.000×**) | `$0.007775` / `$0.002587` (**3.006×**) | ❌ 3 copies plus OpenLLMetry streaming +1 bug |
| | `create/thinking` | 1 | **3** (3/3 same trace) | Same as above | 2487 / 829 (**3.000×**) | `$0.036261` / `$0.012087` (**3.000×**) | ❌ 3 copies of usage |
| | `create/cache_write_1h` | 1 | **3** (3/3 same trace) | Same as above | 6144 / 2048 (**3.000×**) | `$0.035253` / `$0.013176` (**2.676×**) | ❌ 2× exact 1h price + 1× OpenLLMetry 5m price |
| **Anthropic × `openinference`** (`3.3.9`) | `create/cache_write` | 1 | **2** (2/2 same trace) | `langfuse-ai-gateway` + `openinference.instrumentation.anthropic` | 4096 / 2048 (**2.000×**) | `$0.017802` / `$0.008901` (**2.000×**) | ❌ 2 copies of usage in same trace (Finding #1) |
| | `create/cache_read` | 1 | **2** (2/2 same trace) | Same as above | 4154 / 2077 (**2.000×**) | `$0.005174` / `$0.002587` (**2.000×**) | ❌ Same as above |
| | `create_stream/cumulative` | 1 | **2** (2/2 same trace) | Same as above | 4154 / 2077 (**2.000×**) | `$0.005174` / `$0.002587` (**2.000×**) | ❌ Same as above |
| | `create/thinking` | 1 | **2** (2/2 same trace) | Same as above | 1658 / 829 (**2.000×**) | `$0.024174` / `$0.012087` (**2.000×**) | ❌ Same as above |
| | `create/cache_write_1h` | 1 | **2** (2/2 same trace) | Same as above | 4096 / 2048 (**2.000×**) | `$0.022077` / `$0.013176` (**1.676×**) | ❌ 1× gateway 1h price + 1× OpenInference 5m price |
| **OpenAI × `openllmetry`** (`0.63.1`) | `chat/cached` | 1 | **2** (2/2 same trace) | `langfuse-ai-gateway` + `opentelemetry.instrumentation.openai.v1` | 4612 / 2306 (**2.000×**) | `$0.006695` / `$0.003348` (**2.000×**) | ❌ 2 copies of usage in same trace |
| | `chat/reasoning` | 1 | **2** (2/2 same trace) | Same as above | 2040 / 1020 (**2.000×**) | `$0.024700` / `$0.009150` (**2.699×**) | ❌ 1× exact gateway cost (`$0.00915`) + 1× OpenLLMetry triggering #14 reasoning double-billing (`$0.01555`) |
| | `chat_stream_no_usage/cached` | 1 | **2** (2/2 same trace) | Same as above | 4612 / 2306 (**2.000×**) | `$0.006695` / `$0.003348` (**2.000×**) | ❌ After gateway injects and forwards usage, client also records usage, doubling cost (Finding #3) |
| **OpenAI × `openinference`** (`0.1.77`) | `chat/cached` | 1 | **2** (1/2 same trace, gateway starts separate trace) | `langfuse-ai-gateway` + `openinference.instrumentation.openai` | 4612 / 2306 (**2.000×**) | `$0.006695` / `$0.003348` (**2.000×**) | ❌ Split across 2 traces, but project total cost still doubles |
| | `chat/reasoning` | 1 | **2** (1/2 same trace) | Same as above | 2040 / 1020 (**2.000×**) | `$0.018300` / `$0.009150` (**2.000×**) | ❌ Project total cost doubles |
| | `chat_stream_no_usage/cached` | 1 | **2** (1/2 same trace) | Same as above | 4612 / 2306 (**2.000×**) | `$0.006695` / `$0.003348` (**2.000×**) | ❌ Gateway forwards injected usage; project total cost jumps from 0× to 2.000× |

---

## 3. Findings (Ordered by Severity)

### Finding #1: Deployment config trap — when the app's own OTel also exports to the same Langfuse project, pairing it with AI Gateway causes 2×–3× double billing (measured)
- **Observation**: This is a deployment topology / configuration overlap issue, not a standalone gateway billing bug. Langfuse AI Gateway reads W3C `traceparent` from client HTTP headers and attaches its own `scope.name="langfuse-ai-gateway"` generation to the same `traceId`. When the app also exports OTel to the same Langfuse project, the Langfuse backend does not deduplicate per-trace or per-request, so one call is recorded multiple times:
  - **Most subtle combination (doubles with zero 3rd-party instrumentation)**: with only normal app OTel exporting to the same Langfuse project, calling through the gateway with official `anthropic==2.15.0` (which enables `com.anthropic.sdk.python` tracing and injects `traceparent` by default) stores **2 full `GENERATION` records** in the same trace across all 5 Anthropic scenarios, yielding **2.000×** tokens and cost.
  - With OpenLLMetry (Anthropic): **3 `GENERATION` records** in the same trace (gateway + SDK native + OpenLLMetry), reaching **2.676×–3.006×** cost.
  - With OpenInference (Anthropic): **2 `GENERATION` records** in the same trace, **1.676×–2.000×** cost.
  - With OpenLLMetry (OpenAI): **2 `GENERATION` records** in the same trace; `chat/reasoning` spikes to **2.699×** (`$0.024700` vs `$0.009150`) due to tracecheck Finding #14 (Langfuse double-bills OpenLLMetry's non-spec `reasoning_tokens`).
  - With OpenInference (OpenAI): OpenInference does not inject `traceparent`, so the gateway starts a separate trace, yet the same project still ends up with **2 `GENERATION` records and 2.000× cost**.
- **Mitigation control (measured)** (script [run_budget_and_modes_test.py](run_budget_and_modes_test.py), raw data [gateway_budget_and_modes.json](gateway_budget_and_modes.json) `test_c_finding1_mitigation_control`):
  - Setting `ANTHROPIC_OPEN_TELEMETRY=false` under `sdk_only` (app OTel exporting to the same Langfuse project) for `create/cache_read` drops stored `GENERATION` count from 2 to **1** (`langfuse-ai-gateway` only), restoring **1.000×** tokens and cost (`$0.00258675`).
  - **Measured trade-off**: once `ANTHROPIC_OPEN_TELEMETRY=false` is set, the Anthropic SDK also stops injecting `traceparent` into outbound HTTP requests to the gateway, splitting the app parent span (`app.create/cache_read`) and the gateway generation into two separate traces (`same_trace_generation_count=0`). To avoid double billing while keeping trace correlation, the app must disable LLM instrumentation and propagate `traceparent` separately (e.g., via HTTP client instrumentation or explicit headers; **inferred, not measured**).

### Finding #2: Gateway drops Anthropic's `output_tokens_details.thinking_tokens` and does not record thinking tokens separately (measured)
- **Observation**: In Anthropic `create/thinking` and both streaming thinking scenarios (`cumulative`, `output_only`), upstream returned `output_tokens: 800, output_tokens_details: {thinking_tokens: 650}`, and the client SDK received `thinking_tokens=650` intact. Yet `usageDetails` reported and stored by Langfuse AI Gateway was only:
  ```json
  {"cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "input_tokens": 29, "output_tokens": 800, "total": 829}
  ```
  There is no `output_reasoning_tokens` or `thinking_tokens` breakdown field.
- **Comparison**: Both OpenAI's `completion_tokens_details.reasoning_tokens` and Responses API `output_tokens_details.reasoning_tokens` are split accurately by the gateway into `output: 260` + `output_reasoning_tokens: 640`.
- **Impact**: Because Anthropic thinking tokens are priced at the normal output rate, total cost (`$0.012087`, 1.000×) is accurate, but Langfuse dashboards cannot analyze Claude reasoning token share.

### Finding #3: For OpenAI streaming requests without `include_usage`, the gateway auto-injects `stream_options.include_usage=true` upstream and passes the final usage chunk through verbatim to the client (measured + inferred)
- **Observation**: When the client calls `chat.completions.create(stream=True)` **without `stream_options`**:
  1. Upstream `mock_bridge` measured receiving the rewritten request body: `stream_options: {"include_usage": true}`.
  2. Both gateway Redis spend and the Langfuse dashboard record exact 1.000× tokens and cost (`cached` `$0.0033475`, `reasoning` `$0.009150`).
  3. **Unlike LiteLLM Proxy, which strips the final chunk**, Langfuse AI Gateway **forwards the upstream final usage chunk verbatim to the client** (measured: client `stream_usages` received full `prompt_tokens` / `completion_tokens` / `details`).
- **Two-sided impact**:
  - Positive: eliminates tracecheck Finding #13 (OpenAI streaming defaulting to $0); both gateway and client get real usage.
  - Side effect (measured + inferred): if the client also runs OpenLLMetry / OpenInference exporting to the same Langfuse, client instrumentation that previously recorded 0× now records full usage too, jumping immediately to **2.000×** when stacked with the gateway (measured in Table 2.2). In addition, legacy clients that strictly assume every SSE chunk has a non-empty `choices[0]` when `include_usage` is unset may fail to parse the forwarded `choices: []` final chunk (inferred, legacy clients not tested).

### Finding #4: No native Google Gemini endpoint, and `GOOGLE_AI_STUDIO` connections reject custom `baseURL` (measured + image source inspection)
- **Observation**:
  1. Pointing official `google-genai==3.6.1` (`base_url` = `http://127.0.0.1:44601`) at the gateway for `gemini-2.5-pro` returns directly (measured):
     ```text
     google.genai.errors.ClientError: 404 Not Found. {'message': '', 'status': 'Not Found'}
     ```
  2. Attempting to create a `GOOGLE_AI_STUDIO` connection pointing to a local mock via `aiGateway.createConnection` returns this exact error from Langfuse Web (measured):
     ```text
     400 BAD_REQUEST: Google AI Studio connections do not support a custom base URL or extra headers
     ```
  3. Inspecting server bundles inside the `docker.langfuse.com/langfuse/langfuse:4` (`4.88.0`) image confirmed (other providers were not individually probed with live requests):
     - In `/app/web/.next/server/chunks/web_src_features_ai-gateway_server_provider_1c2rz31_0euqi._.js`, `GOOGLE_AI_STUDIO` hardcodes `baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai"` with `apiFormats` limited to `["openai.chat-completions", "openai.embeddings"]`;
     - `/app/web/.next/server/chunks/[root-of-the-server]__055f7-7m75t9i._.js` (connection validator `N` and module `802849`) and `/app/web/.next/server/chunks/web_src_features_ai-gateway_1p_-fcyhnw5-m._.js` (module `512739`) show that only `OPENAI`, `ANTHROPIC`, and `OPENROUTER` allow custom `baseURL` / `extraHeaders` (plus `AZURE`, which requires a Microsoft Foundry resource name); all other providers (`GOOGLE_AI_STUDIO`, `BEDROCK`, `VERTEX`, `XAI`, `VERCEL`) throw the `InvalidRequestError` above when given a custom `baseURL` or `extraHeaders`.
  4. Mounting `gemini-2.5-pro` on an `OPENAI` connection (`mock-openai`): a bare model name fails with `400 BadRequestError: Error code: 400 - Invalid gateway model`, whereas prefixing the connection name `mock-openai:gemini-2.5-pro` forwards successfully and bills accurately as `gemini-2.5-pro` (`$0.009150`, 1.000×) (measured).

### Finding #5: Switching an organization's `ingestionMode` to `NONE` silently disables spend limits on existing API keys (measured)
- **Script and raw data**: [run_budget_and_modes_test.py](run_budget_and_modes_test.py) (`--manage-stack`, ports `45300–45322`), full raw output in [gateway_budget_and_modes.json](gateway_budget_and_modes.json) (`test_b_finding5_none_mode_budget`).
- **Observation (all measured)**:
  1. Calling `aiGateway.createApiKey` to create a **new** key with a `$0.005/DAILY` spend limit while in `ingestionMode="NONE"` is explicitly rejected by Langfuse Web (`step_b1_create_budget_key_in_none`):
     ```text
     400 BAD_REQUEST: Please switch to ingestion mode usage to enable this
     ```
  2. **In reverse, however**: creating a key with a `$0.005/DAILY` limit under `USAGE` mode (`step_b2`, HTTP 200), then calling `aiGateway.updateConfig` to switch the org to `ingestionMode="NONE"` (`step_b3`) returns **`200 OK`** with no warning or block.
  3. After switching to `NONE`, sending 3 consecutive `openai/chat/cached` calls with that `$0.005/DAILY` key (`gpt-5`, `$0.0033475` each, totaling `$0.0100425` — over 2× the limit, `step_b4`): **3/3 return HTTP 200**, 0 observations are stored in Langfuse, gateway debug logs all show `capture_complete=false` without ever invoking `ai_gateway::spend`, and Redis spend delta is `$0.0`.
  4. Switching the same org back to `USAGE` and calling with the same key (`step_b5`):
     - Call 1: HTTP 200, Redis cumulative spend `0.0 -> 0.0033475` (the 3 calls during `NONE` were neither blocked nor backfilled);
     - Call 2: HTTP 200, Redis cumulative spend `0.0033475 -> 0.006695`, and Redis writes the alert marker key `gateway-spend:...:alerted:0.005 = 1`;
     - Call 3: immediately blocked in gateway `resolution` (`reason="spend_limit_exceeded"`) with exact error:
       ```text
       RateLimitError: Error code: 429 - This API key has spent $0.01 of its $0.01 daily budget. The budget resets at 2026-12-02T00:00:00Z.
       ```
       (Note: a 429-blocked request under `USAGE` mode also logs 1 empty observation in Langfuse with `usageDetails: {}` and `totalCost: null`.)
  5. **Verification of why the 429 text displays `$0.01` (`step_b6_control_fresh_key_in_usage`)**: creating a fresh `$0.005/DAILY` key kept entirely in `USAGE` mode produced the exact same sequence as step 4—after call 2, Redis recorded `$0.006695` and wrote `:alerted:0.005 = 1`, and call 3 returned the same 429 message. This confirms the underlying check enforces the exact `$0.005` limit, while the error message simply rounds both spent (`$0.006695`) and limit (`$0.005`) to 2 decimal places as `$0.01`.
- **Impact (inferred)**: creates a budget enforcement gap whenever `ingestionMode="NONE"` is enabled for compliance or deduplication, and prevents working around Finding #1 by setting the gateway to `NONE` (to keep spend limits) while using client OTel for tracing.

### Finding #6: Strong billing accuracy, Anthropic 1h caching, large payload handling, and stream interruption handling overall (measured, positive conclusion)
- **End-to-end exact Anthropic 5m / 1h / mixed caching**: across both non-streaming and streaming (where `cache_creation` TTL breakdown appears only in `message_start`), the gateway accurately parses and splits `input_cache_creation_5m` (`$3.75/M`) and `input_cache_creation_1h` (`$6.00/M`). **Gateway Rust engine real-time Redis spend** and **Langfuse Worker dashboard `totalCost`** agree to 9 decimal places (1.000×) across all 20+ successful scenarios.
- **Graceful large-payload degradation (for the telemetry copy written by the gateway itself)**: default max request body is `16 MiB` (17 MiB measured returning `413 request_too_large: Request body exceeds gateway limit`). An `8 MiB` text request forwards upstream normally; for its own telemetry, the gateway omits inputs over `5 MiB` (`5242880` bytes), explicitly sets `langfuse.gateway.request.input_omitted="size_limit"` in metadata, and preserves exact tokens and cost (1.000×). For **the telemetry written by the gateway itself**, this avoids OTel Collector 4 MiB full-batch drops (Findings #10/#21) and JSON-breaking attribute truncation (Finding #23); however, if the client also exports OTel separately to a Collector / Langfuse, that client path remains subject to those limits.
- **Stream interruptions preserve received input tokens**: under unbuffered SSE, whether the client calls `stream.close()` / closes TCP right after `message_start` (`level="WARNING"`, `statusMessage="Client cancelled the response"`) or upstream drops mid-stream (`level="ERROR"`, `statusMessage="Provider transport error (HTTP 200)"`), the gateway preserves the 1954 input/cache tokens (and placeholder output 1) already received in `message_start`, stores the record, and bills `$0.00075675` based on received usage (note: real Anthropic server billing policy for aborted requests was not tested), avoiding OpenLLMetry's complete loss of the call (Finding #9).

### Finding #7: Gateway allowlists upstream request headers, stripping custom business headers and outbound `traceparent` (measured)
- **Observation**: Upstream `mock_bridge` measured receiving only allowlisted headers (Anthropic: `accept`, `accept-encoding`, `anthropic-version`, `content-length`, `content-type`, `host`, `x-api-key`; OpenAI: `accept`, `accept-encoding`, `authorization`, `content-length`, `content-type`, `host`). Custom `x-tracecheck-*` headers and `traceparent` sent by the client are not forwarded upstream (inbound `traceparent` is consumed by the gateway itself to correlate `traceId` in Langfuse).
- **Note**: Scenarios requiring custom headers forwarded to downstream self-hosted models or compatible proxies must configure static connection-level `extraHeaders`; per-request dynamic passthrough from clients is not supported.

---

## 4. Limits of the Test

1. **Mock upstreams instead of live APIs**: all tests hit local `mock_anthropic.py` and `mock_openai.py`, with no live Anthropic / OpenAI / Google API calls. Because `GOOGLE_AI_STUDIO`, `VERTEX`, and `BEDROCK` all disallow custom `baseURL`, we could not test end-to-end field mapping against Google AI Studio's live OpenAI-compatible endpoint for Gemini thinking tokens (we only verified gateway pricing for `gemini-2.5-pro` in OpenAI-compat format via `mock-openai:gemini-2.5-pro`).
2. **OpenLIT not tested**: `openlit==1.45.0` pins `anthropic<1.0` / `openai<3.0` (see main repo README Finding #17); no override venv was built to test OpenLIT × gateway.
3. **Non-billing features not exhaustively covered**: did not test Redis spend limit atomicity under high concurrency, upstream response truncation above `4 MiB` (binary strings show `response body exceeded maximum allowed 4 MiB limit`), Guardrails, Rate Limits, or multi-node deployments.
4. **Local reproduction relies on isolated config**: see [.env.example](.env.example) for [docker-compose.yml](docker-compose.yml) env vars and local random key generation; alternatively, run `uv run --with openai --with anthropic --with opentelemetry-sdk --with opentelemetry-exporter-otlp-proto-http python3 industry/langfuse-gateway/run_budget_and_modes_test.py --manage-stack` to generate ephemeral keys in memory and rerun the budget/ingestion modes and `ANTHROPIC_OPEN_TELEMETRY=false` control in one command. All `ind-langfuse-gateway-*` containers, networks, volumes, and temp files were cleaned up after testing, leaving no keys behind.
