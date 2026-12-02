English | [中文](RESULT.zh-CN.md)

# Laminar (`lmnr`) Self-Hosted Test Report

Test date: 2026-12-01. All tests ran locally, with no real provider API calls and no external account registration.
> **Unresolved item**: This repo has not yet verified against the real Gemini API whether `candidatesTokenCount` in each streaming chunk is cumulative or incremental. Until verified, Finding 3(b) ("overcounting by 1.299× under mock cumulative semantics") **must not be published as a confirmed bug**.
> **Revision note**: Revised on 2026-12-01 per `industry/REVIEW-wave3.md` Section 3 review feedback: split Finding 3 into (a) confirmed omission of `thoughts_token_count` in streaming and (b) mock-dependent `candidates` summation; downgraded the OpenLIT probe's `0.988×` to reasonable defensive clamping rather than a defect; accurately noted the image as `latest + digest` (source checked against `v0.3.5`); and explicitly scoped the inferences on gRPC transport and byte-based batching.

---

## 1. Service, Versions, and Setup

- **Service**: Laminar (open-source repo `lmnr-ai/lmnr`; pulled `ghcr.io/lmnr-ai/app-server:latest`, digest `sha256:d2457055…`, which may not be strictly identical to release `v0.3.5`; source inspection was based on latest release `v0.3.5`, released 2026-11-27, with matching behavior).
- **Deployment**: Based on the official lightweight `docker-compose.yml` (`ENVIRONMENT=LITE`, including `postgres`, `clickhouse`, `quickwit`, `frontend`, `app-server`, without RabbitMQ). Container names are prefixed with `ind-laminar-*` per protocol, and all host-mapped ports are confined to `127.0.0.1:44400–44599` (see [`docker-compose.yml`](docker-compose.yml) and [`.env`](.env)):
  - `app-server`: HTTP / OTLP HTTP `44400 -> 8000`, OTLP gRPC `44401 -> 8001`, RT `44402 -> 8002`
  - `frontend`: `44467 -> 5667` (telemetry disabled via `LAMINAR_TELEMETRY_DISABLED=true`)
  - `postgres`: `44432 -> 5432`
  - `clickhouse`: HTTP `44423 -> 8123`
  - `quickwit`: `44480 -> 7280`, `44481 -> 7281`
  - Mock provider ports: `44501–44512`
- **Exact pulled image versions and digests**:
  - `ghcr.io/lmnr-ai/app-server:latest` (`sha256:d2457055555b49cca9663ae60749c8e671c0866019d97d00e8fe54e4bc2d0656`)
  - `ghcr.io/lmnr-ai/frontend:latest` (`sha256:a8b845c33f2c4fed7bdbe0a37237f75133e271a080fed473c2a74fe265be1e96`)
  - `postgres:16` (`sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a`)
  - `clickhouse/clickhouse-server:26.5` (`sha256:84d05b9c205e8de9d8e471fc8fbb3aaf0c07a8bec1bd57ac3a4a4ac2399abe38`)
  - `quickwit/quickwit:v0.9.1` (`sha256:3e0f079eb57dd5563f36a457e9a7a2963ff882316d6c77e3180ac3c59767a68f`)
- **Auth initialization (no account registration)**: Both Laminar OTLP/HTTP (`POST /v1/traces`) and OTLP/gRPC (`TraceService/Export`) require `Authorization: Bearer <project_api_key>`. The backend hashes the raw key with **SHA3-256** (`app-server/src/project_api_keys/mod.rs`) and looks it up in Postgres `project_api_keys.hash`. Test scripts insert local test `workspaces`, `projects`, and `project_api_keys` rows directly into Postgres.
- **Default payload limits (measured from startup logs)**:
  - `INFO app_server: HTTP payload limit: 5242880` (5 MiB, env var `HTTP_PAYLOAD_LIMIT`)
  - `INFO app_server: GRPC payload limit: 26214400` (25 MiB, env var `GRPC_PAYLOAD_LIMIT`)
  - `Rate limiter is disabled` / `Ingestion rate limiter is disabled`
- **Built-in price table (Postgres `model_costs`, 7,386 rows total, measured readback)**:

| Model | input / 1M | output / 1M | cache_read / 1M | cache_write 5m / 1M | cache_write 1h / 1M |
|---|---:|---:|---:|---:|---:|
| `claude-sonnet-4-5` | $3.00 | $15.00 | $0.30 | $3.75 | $6.00 (`cache_creation_input_token_cost_above_1hr`) |
| `gpt-5` | $1.25 | $10.00 | $0.125 | — | — |
| `gemini-2.5-pro` | $1.25 | $10.00 | $0.125 | — | — |

> Built-in rates for all three models match tracecheck ground-truth pricing exactly. Ground-truth costs below use these rates (`gpt-5` and `gemini-2.5-pro` `cached` truth is `$0.0033475`, shown in tables rounded to 6 decimals as `$0.003348` or exact as `$0.0033475`).

- **Exact client Python package versions**:
  - `lmnr==0.9.4`
  - `anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1` (`otel-contrib@genai2` control group used `google-genai==2.34.0` + `opentelemetry-instrumentation-google-genai==1.3b0`)
  - `opentelemetry-sdk==1.45.2`
  - OpenLLMetry: `opentelemetry-instrumentation-anthropic==0.63.1`, `opentelemetry-instrumentation-openai==0.63.1`, `opentelemetry-instrumentation-google-generativeai==0.63.1`
  - OpenInference: `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7`
- **Readback verification**: After each run, scripts queried ClickHouse `spans` and the materialized rollup `traces_agg` by `trace_id` (plus `spans_large_io` and `unique_content` for large payloads). Across all 51 OTLP test cases and 4 probes, `traces_agg` totals matched row-by-row sums from `spans` exactly.

---

## 2. Test Results

### 2.1 Generic OTLP Ingestion (Anthropic / OpenAI / Gemini)

> Note: Laminar ClickHouse `spans.input_tokens` stores **inclusive total input tokens** (uncached + `cache_read` + `cache_creation`). At pricing time, `cache_read` and `cache_creation` are subtracted and billed at their respective rates. All cases use OTLP/HTTP (`44400/v1/traces`) by default; an additional OpenInference group over OTLP/gRPC (`44401`) confirmed transport does not change parsing behavior.

| Provider | Scenario | Stack | Sent→Stored Spans | Stored Tokens (in / cr / cw / out / reas / tot) | Truth Tokens (in / cr / cw / out / reas / tot) | Laminar Cost | Truth Cost | Ratio | Verdict |
|---|---|---|---:|---|---|---:|---:|---:|---|
| Anthropic | `create/cache_write` | `openllmetry` | 2→2 | 3874 / 0 / 3800 / 222 / 0 / 4096 | 1937 / 0 / 1900 / 111 / 0 / 2048 | $0.017802 | $0.008901 | 2.000× | ❌ Double counted (#1) |
| Anthropic | `create/cache_read` | `openllmetry` | 2→2 | 3908 / 3800 / 26 / 246 / 0 / 4154 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.005174 | $0.002587 | 2.000× | ❌ Double counted (#1) |
| Anthropic | `create_stream/cumulative` | `openllmetry` | 2→2 | 3908 / 3800 / 26 / 247 / 0 / 4155 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.005189 | $0.002587 | 2.006× | ❌ Double counted + stream +1 (#1, #2) |
| Anthropic | `create/thinking` | `openllmetry` | 2→2 | 58 / 0 / 0 / 1600 / 650 / 1658 | 29 / 0 / 0 / 800 / 650 / 829 | $0.024174 | $0.012087 | 2.000× | ❌ Double counted (reasoning only from SDK span) |
| Anthropic | `create/cache_write_1h` | `openllmetry` | 2→2 | 3874 / 0 / 3800 / 222 / 0 / 4096 | 1937 / 0 / 1900(1h) / 111 / 0 / 2048 | $0.017802 | $0.013176 | 1.351× | ❌ Double counted × 1h priced at 5m |
| Anthropic | `create/cache_write_mixed` | `openllmetry` | 2→2 | 3874 / 0 / 3800 / 222 / 0 / 4096 | 1937 / 0 / 1900(400+1500) / 111 / 0 / 2048 | $0.017802 | $0.012276 | 1.450× | ❌ Double counted × 1h priced at 5m |
| Anthropic | `create/cache_write` | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900 / 111 / 0 / 2048 | $0.008901 | $0.008901 | 1.000× | ✅ Compatible with `cache_creation.input_tokens` |
| Anthropic | `create/cache_read` | `openllmetry` (`...=false`) | 1→1 | 1954 / 1900 / 13 / 123 / 0 / 2077 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002587 | $0.002587 | 1.000× | ✅ |
| Anthropic | `create_stream/cumulative` | `openllmetry` (`...=false`) | 1→1 | 1954 / 1900 / 13 / 124 / 0 / 2078 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002602 | $0.002587 | 1.006× | ❌ Instrumentation overcounts 1 output token (#2) |
| Anthropic | `create/thinking` | `openllmetry` (`...=false`) | 1→1 | 29 / 0 / 0 / 800 / 0 / 829 | 29 / 0 / 0 / 800 / 650 / 829 | $0.012087 | $0.012087 | 1.000× | ⚠️ Cost right; reasoning missing (#4) |
| Anthropic | `create/cache_write_1h` | `openllmetry` (`...=false`) | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(1h) / 111 / 0 / 2048 | $0.008901 | $0.013176 | 0.676× | ❌ 1h priced at 5m (#8) |
| Anthropic | `create/cache_write_mixed` | `openllmetry` (`...=false`) | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(400+1500) / 111 / 0 / 2048 | $0.008901 | $0.012276 | 0.725× | ❌ 1h priced at 5m (#8) |
| Anthropic | `create/cache_write` | `sdk-native-only` | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900 / 111 / 0 / 2048 | $0.008901 | $0.008901 | 1.000× | ✅ |
| Anthropic | `create/cache_read` | `sdk-native-only` | 1→1 | 1954 / 1900 / 13 / 123 / 0 / 2077 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002587 | $0.002587 | 1.000× | ✅ |
| Anthropic | `create_stream/cumulative` | `sdk-native-only` | 1→1 | 1954 / 1900 / 13 / 123 / 0 / 2077 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002587 | $0.002587 | 1.000× | ✅ |
| Anthropic | `create/thinking` | `sdk-native-only` | 1→1 | 29 / 0 / 0 / 800 / 650 / 829 | 29 / 0 / 0 / 800 / 650 / 829 | $0.012087 | $0.012087 | 1.000× | ✅ |
| Anthropic | `create/cache_write_1h` | `sdk-native-only` | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(1h) / 111 / 0 / 2048 | $0.008901 | $0.013176 | 0.676× | ❌ Does not recognize SDK private 1h key |
| Anthropic | `create/cache_write_mixed` | `sdk-native-only` | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(400+1500) / 111 / 0 / 2048 | $0.008901 | $0.012276 | 0.725× | ❌ Does not recognize SDK private 1h key |
| Anthropic | All 6 scenarios above (HTTP) + 2 (gRPC) | `openinference` | 1→1 | **0 / 0 / 0 / 0 / 0 / 0** | Same as above | **$0.000000** | $0.002587–$0.013176 | **0.000×** | ❌ OpenInference unsupported; silently zeroed |
| OpenAI | `chat/cached` | `openllmetry` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ |
| OpenAI | `chat/reasoning` | `openllmetry` | 1→1 | 120 / 0 / 0 / 900 / 640 / 1020 | 120 / 0 / 0 / 900 / 640 / 1020 | $0.009150 | $0.009150 | 1.000× | ✅ Subtracts reasoning properly; no #14 double-charging |
| OpenAI | `chat_stream_usage/cached` | `openllmetry` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ |
| OpenAI | `chat_stream_no_usage/cached` | `openllmetry` | 1→1 | 0 / 0 / 0 / 0 / 0 / 0 | No API usage | $0.000000 | $0.000000 | n/a | ⚠️ Logs $0 with no missing-usage flag (#13) |
| OpenAI | `responses/cached` | `openllmetry` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ |
| OpenAI | `responses/reasoning` | `openllmetry` | 1→1 | 120 / 0 / 0 / 900 / 640 / 1020 | 120 / 0 / 0 / 900 / 640 / 1020 | $0.009150 | $0.009150 | 1.000× | ✅ |
| OpenAI | `async_chat/cached`, `async_chat_stream_usage/cached` | `openllmetry` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ |
| OpenAI | All 8 scenarios above | `openinference` | 1→1 | **0 / 0 / 0 / 0 / 0 / 0** | Same as above | **$0.000000** | $0–$0.009150 | **0.000×** | ❌ OpenInference unsupported; silently zeroed |
| Gemini | `generate/thinking`, `async_generate/thinking` | `openinference` | 1→1 | **0 / 0 / 0 / 0 / 0 / 0** | 120 / 0 / 0 / 900 / 640 / 1020 | **$0.000000** | $0.009150 | **0.000×** | ❌ OpenInference unsupported; silently zeroed |
| Gemini | `generate/cached` | `openinference` | 1→1 | **0 / 0 / 0 / 0 / 0 / 0** | 2006 / 1920 / 0 / 300 / 0 / 2306 | **$0.000000** | $0.0033475 | **0.000×** | ❌ OpenInference unsupported; silently zeroed |
| Gemini | `generate/cached` | `openllmetry` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ |
| Gemini | `generate/thinking`, `async_generate/thinking` | `openllmetry` | 1→1 | 120 / 0 / 0 / 900 / 640 / 1020 | 120 / 0 / 0 / 900 / 640 / 1020 | $0.009150 | $0.009150 | 1.000× | ✅ |
| Gemini | `generate/cached` | `otel-contrib@genai2` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ Ignores modality sub-counts; no #16 inflation |
| Gemini | `generate/thinking`, `async_generate/thinking` | `otel-contrib@genai2` | 1→1 | 120 / 0 / 0 / 900 / 640 / 1020 | 120 / 0 / 0 / 900 / 640 / 1020 | $0.009150 | $0.009150 | 1.000× | ✅ Ignores modality sub-counts; no #16 inflation |

### 2.2 `lmnr` Python SDK (0.9.4) Built-In Instrumentation (End-to-End via gRPC to Laminar)

| Provider / Mode | Scenario | In-Process→Stored Spans | Stored Tokens (in / cr / cw / out / reas / tot) | Truth Tokens | Laminar Cost | Truth Cost | Ratio | Verdict |
|---|---|---:|---|---|---:|---:|---:|---|
| Anthropic (default) | `create/cache_write` | 2→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900 / 111 / 0 / 2048 | $0.008901 | $0.008901 | 1.000× | ✅ Actively drops SDK-native span; no duplication |
| Anthropic (default) | `create/cache_read` | 2→1 | 1954 / 1900 / 13 / 123 / 0 / 2077 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002587 | $0.002587 | 1.000× | ✅ |
| Anthropic (default) | `create_stream/output_only` | 2→1 | 1954 / 1900 / 13 / 123 / 0 / 2077 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002587 | $0.002587 | 1.000× | ✅ Fixes OpenLLMetry #2 (no +1) |
| Anthropic (default) | `create_stream/cumulative`, `stream_helper/cumulative` | 2→1 | 1954 / 1900 / 13 / 123 / 0 / 2077 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002587 | $0.002587 | 1.000× | ✅ |
| Anthropic (default) | `create/thinking`, `create_stream/thinking` | 2→1 | 29 / 0 / 0 / 800 / **0** / 829 | 29 / 0 / 0 / 800 / **650** / 829 | $0.012087 | $0.012087 | 1.000× | ⚠️ Cost right, but does not record reasoning (#4) |
| Anthropic (default) | `create/cache_write_1h`, `create_stream/cache_write_1h` | 2→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(1h) / 111 / 0 / 2048 | $0.008901 | $0.013176 | **0.676×** | ❌ Own SDK does not emit `ephemeral_1h` |
| Anthropic (default) | `create/cache_write_mixed` | 2→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(400+1500) / 111 / 0 / 2048 | $0.008901 | $0.012276 | **0.725×** | ❌ Own SDK does not emit `ephemeral_1h` |
| Anthropic (default) | `stream_break/create_stream` (early break) | 2→1 | 1954 / 1900 / 13 / 1 / 0 / 1955 | Input sent 1954; output unread | $0.000757 | Input portion $0.000742 | — | ✅ Keeps span and input (with placeholder 1 out) |
| Anthropic (default) | `stream_fail/create_stream` (mid-stream disconnect) | 2→1 | **0 / 0 / 0 / 0 / 0 / 0** (`status=error`) | Input sent 1954 | **$0.000000** | Input portion $0.000742 | **0.000×** | ❌ Keeps ERROR span but drops already-received input tokens |
| Anthropic (`...CONTENT_MODE=content`) | `create/thinking`, `create_stream/thinking` | 1→1 | 29 / 0 / 0 / 800 / **650** / 829 | 29 / 0 / 0 / 800 / 650 / 829 | $0.012087 | $0.012087 | 1.000× | ✅ Uses native span; reasoning accurate |
| Anthropic (`...CONTENT_MODE=content`) | `create/cache_write_1h` | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(1h) / 111 / 0 / 2048 | $0.008901 | $0.013176 | **0.676×** | ❌ Backend does not recognize native `anthropic.usage.*` 1h key |
| Anthropic (`...CONTENT_MODE=content`) | `stream_fail/create_stream` (mid-stream disconnect) | 1→1 | 1954 / 1900 / 13 / 0 / 0 / 1954 (`status=""`) | Input sent 1954 | $0.000742 | Input portion $0.000742 | — | ⚠️ Keeps input, but backend does not mark error (see Finding 4) |
| OpenAI (default) | `chat/cached`, `chat_stream_usage/cached`, `responses/cached`, `responses_stream/cached` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ All 4 cache scenarios accurate |
| OpenAI (default) | `chat/reasoning`, `chat_stream_usage/reasoning`, `responses/reasoning`, `responses_stream/reasoning` | 1→1 | 120 / 0 / 0 / 900 / 640 / 1020 | 120 / 0 / 0 / 900 / 640 / 1020 | $0.009150 | $0.009150 | 1.000× | ✅ Includes streaming reasoning (fixes openllmetry#4660) |
| OpenAI (default) | `chat_stream_no_usage/cached` | 1→1 | 0 / 0 / 0 / 0 / 0 / 0 | No API usage | $0.000000 | $0.000000 | n/a | ⚠️ Logs $0 with no usage |
| Gemini (default) | `generate/cached` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ Non-streaming accurate |
| Gemini (default) | `generate/thinking` | 1→1 | 120 / 0 / 0 / 900 / 640 / 1020 | 120 / 0 / 0 / 900 / 640 / 1020 | $0.009150 | $0.009150 | 1.000× | ✅ Non-streaming accurate |
| Gemini (default) | `stream/cached` | 1→1 | 2006 / 1920 / 0 / **400** / 0 / **2406** | 2006 / 1920 / 0 / **300** / 0 / **2306** | **$0.0043475** | $0.0033475 | **1.299×** | ⚠️ Sums per chunk under mock cumulative semantics (real API semantics unverified; see Finding 3(b)) |
| Gemini (default) | `stream/thinking` | 1→1 | 120 / 0 / 0 / **360** / **0** / **480** | 120 / 0 / 0 / **900** / **640** / **1020** | **$0.003750** | $0.009150 | **0.410×** | ❌ Streaming never reads `thoughts` (confirmed, 3(a)); 0.410× also compounds mock cumulative `candidates` summation (3(b)) |

### 2.3 Backend Mechanism Control Probes (Manual OTLP/HTTP Spans)

| Probe | Constructed Attributes | Stored Spans | ClickHouse Stored (in / cw / out / tot) | Computed Cost (`spans` / `traces_agg`) | Truth Cost | Verdict |
|---|---|---:|---|---|---:|---|
| `ephemeral_1h_laminar_key` | `gen_ai.usage.cache_creation.input_tokens.ephemeral_1h=1900` | 1 | 1937 / 1900 / 111 / 2048 | $0.013176 / $0.013176 | $0.013176 | ✅ **1.000×**, proves backend 1h pricing works |
| `ephemeral_mixed_laminar_key` | `...ephemeral_5m=400`, `...ephemeral_1h=1500` | 1 | 1937 / 1900 / 111 / 2048 | $0.012276 / $0.012276 | $0.012276 | ✅ **1.000×** |
| `openlit_exclusive_input` | `gen_ai.usage.input_tokens=37`, `cache_creation=1900` (OpenLIT #18 style, violates spec) | 1 | **1900** / 1900 / 111 / 2011 | $0.008790 / $0.008790 | $0.008901 | ⚠️ **0.988×** (input violates spec; non-negative clamping is reasonable defense, smaller error than Phoenix/Langfuse) |
| `parent_child_duplicate` | Parent and child LLM spans in the same trace both carrying `cache_write` usage | 2 | 3874 / 3800 / 222 / 4096 | $0.017802 / **$0.017802** | $0.008901 | ❌ **2.000×**, `traces_agg` does not deduplicate parent-child spans |

### 2.4 Large Payloads and Batch Accumulation (Default Config: HTTP 5 MiB / gRPC 25 MiB)

| Case | Stack | Transport / Processor | Sent→Stored Spans | Total Attr Bytes (Max Single Span) | Client Behavior and Error | Server Logs |
|---|---|---|---:|---:|---|---|
| `text_8m` (small/8M/small) | OpenLLMetry (`nosdk`) | HTTP / Simple | 3→**2** | 8,000,937 (8,000,311) | Large span rejected; surrounding small spans survive; `413, reason: Payload Too Large` (no retry, 0.0s) | `WARN app_server: Payload too large: /v1/traces` + 413 access log |
| `text_8m` (small/8M/small) | OpenLLMetry (`nosdk`) | HTTP / Batch | 3→**0** | 8,000,937 (8,000,311) | **Entire batch lost** (including 2 normal small calls); `413, reason: Payload Too Large` | Same as above |
| `text_8m` (small/8M/small) | OpenLLMetry (`nosdk`) | gRPC / Simple & Batch | 3→**3** | 8,000,937 (8,000,311) | All succeeded; ClickHouse `size_bytes=8,001,118`; message content deduplicated into `unique_content` (8,000,054 B), no truncation | No error |
| `text_8m` (small/8M/small) | OpenInference | HTTP / Simple | 3→**2** | 16,002,696 (16,000,896) | Large span rejected; `413, reason: Payload Too Large` | Same as above |
| `text_8m` (small/8M/small) | OpenInference | gRPC / Simple & Batch | 3→**3** | 16,002,696 (16,000,896) | All succeeded; ClickHouse `size_bytes=16,001,668` (`attributes` intact at 16,001,828 B) | No error |
| `10 × 250 KiB` | OpenInference | HTTP / Batch | 10→**10** | 5,128,970 (512,897, ~4.89 MiB < 5 MiB) | All succeeded | HTTP 200 |
| `10 × 250 KiB` | OpenInference | gRPC / Batch | 10→**10** | 5,128,970 (512,897) | All succeeded | No error |
| `10 × 250 KiB` | OpenLLMetry | HTTP & gRPC / Batch | 20→**20** | 2,564,780 (256,313) | All succeeded | No error |
| `12 × 250 KiB` (over 5 MiB) | OpenInference | HTTP / Batch | 12→**0** | 6,154,764 (512,897, ~5.87 MiB > 5 MiB) | **Entire batch lost**; `413, reason: Payload Too Large` | `WARN app_server: Payload too large: /v1/traces` |
| `22 × 250 KiB` (over 5 MiB) | OpenLLMetry (`nosdk`) | HTTP / Batch | 22→**0** | 5,638,886 (256,313, ~5.38 MiB > 5 MiB) | **Entire batch lost**; `413, reason: Payload Too Large` | `WARN app_server: Payload too large: /v1/traces` |
| `55 × 250 KiB` (over 25 MiB) | OpenInference | gRPC / Batch | 55→**0** | 28,209,386 (512,898, ~26.90 MiB > 25 MiB) | **Entire batch lost**; `StatusCode.OUT_OF_RANGE`, triggers retries, shutdown blocks 6.71 s | **0 relevant log lines** |

---

## 3. Key Findings

### Finding 1: Laminar backend does not support OpenInference attributes at all; all scenarios silently zero out [measured]
- **Observed**: All spans sent via OpenInference (6 Anthropic, 8 OpenAI, 3 Gemini, plus 2 Anthropic gRPC scenarios) are accepted and stored in ClickHouse `spans`. The raw attributes JSON preserves `llm.token_count.prompt`, `llm.token_count.completion`, `llm.model_name`, and `openinference.span.kind` intact, yet every row has `span_type=0` (Default, not LLM), `model=""`, `provider=""`, `input_tokens=0`, `output_tokens=0`, `total_tokens=0`, `total_cost=0`. There is no error or warning.
- **Source confirmation**: `app-server/src/traces/span_attributes.rs` and `app-server/src/traces/spans.rs` (`normalize_aisdk_attributes`, `input_tokens`, `output_tokens`, `span_type`) recognize only OTel GenAI (`gen_ai.*`), legacy OpenLLMetry keys, Vercel AI SDK (`ai.*` / `aisdk.*`), pydantic_ai (`gen_ai.usage.details.*`), and OpenRouter keys. There is no parsing logic for OpenInference (`llm.token_count.*` / `llm.model_name` / `openinference.span.kind`).
- **Impact**: Users running OpenInference (e.g., from the Arize ecosystem or following this repo's README recommendation to avoid OpenLLMetry bugs) who point OTLP at Laminar will see all traces arrive, while token and cost dashboards show $0 across the board.

### Finding 2: 1-hour cache writes—the backend implements a 1h pricing engine, but its key name matches neither the Anthropic SDK native key nor Laminar's own `lmnr` SDK [measured]
- **Observed**:
  - The backend's built-in price table includes `cache_creation_input_token_cost_above_1hr = 0.000006` ($6/M) for `claude-sonnet-4-5`, and `cost_calculator.rs` (lines 187–208) implements split 5m / 1h pricing. A manual probe emitting `gen_ai.usage.cache_creation.input_tokens.ephemeral_1h = 1900` computed `$0.013176` (**1.000×**), and the mixed probe (400 5m + 1500 1h) computed `$0.012276` (**1.000×**).
  - Yet every real instrumentation path **fails**:
    1. In `sdk-native-only` and `lmnr` native opt-in modes, the Anthropic SDK emits `anthropic.usage.cache_creation.ephemeral_1h_input_tokens`. The Laminar backend (`span_attributes.rs` lines 96–99) recognizes only `gen_ai.usage.cache_creation.input_tokens.ephemeral_1h`, so all writes are billed at 5m ($0.008901 vs. $0.013176, **0.676×**; mixed $0.008901 vs. $0.012276, **0.725×**).
    2. Laminar's **own `lmnr==0.9.4` Python SDK** reads only total `cache_creation_input_tokens` in both non-streaming (`anthropic/__init__.py` lines 138–224) and streaming (`anthropic/streaming.py` lines 116–139) paths and **never writes `ephemeral_5m` / `ephemeral_1h`**. Even with the full official `lmnr` SDK + Laminar backend stack, 1h cache writes are undercounted by 32.4% (0.676×).
    3. OpenLLMetry (with SDK native span) bills both duplicate spans at 5m, yielding 1.351× (1h) and 1.450× (mixed).
- **Inferred**: In the Python ecosystem today, unless application code manually writes `gen_ai.usage.cache_creation.input_tokens.ephemeral_1h` onto spans, Laminar's backend 1h cache pricing logic is effectively unreachable [inferred].

### Finding 3: `lmnr==0.9.4` SDK's Gemini (`google-genai`) streaming instrumentation never reads `thoughts_token_count` [confirmed defect]; per-chunk `candidates` summation depends on mock semantics [awaits real-API verification]
- Non-streaming `generate/cached` and `generate/thinking` are both exact (1.000×). The streaming path (`lmnr/opentelemetry_lib/opentelemetry/instrumentation/google_genai/utils.py` lines 115–125, `process_stream_chunk`) breaks into two distinct issues:
  - **(a) Streaming never reads `thoughts_token_count` (source confirmed + measured; confirmed defect)**:
    - The non-streaming path in the same module (`__init__.py` lines 183–213) reads `thoughts_token_count` and includes it in output. `process_stream_chunk` **never reads `thoughts_token_count` at all**, regardless of whether chunks are cumulative or incremental.
    - Measured: in `stream/thinking`, `reasoning_tokens = 0` (all 640 thinking tokens lost). The exact undercount ratio on the real API depends on the share of thinking vs. visible output tokens per call.
  - **(b) Per-chunk summation of `candidates` (depends on mock semantics; downgraded to unverified, excluded from external claims)**:
    - Under this repo's `mock_gemini.py` cumulative semantics (two chunks returning `candidatesTokenCount = 100` and `300`), `process_stream_chunk` uses `+=` on `candidates_token_count`. Measured: `stream/cached` reports `output_tokens = 400` (cost `$0.0043475` vs. `$0.0033475`, **1.299×**). In `stream/thinking`, the **`0.410×` ratio (`$0.003750` vs. `$0.009150`, `output = 100 + 260 = 360`) compounds (a) dropping `thoughts` with (b) summing `candidates`**.
    - However, comments in `lmnr==0.9.4`'s `process_stream_chunk` indicate the author intentionally summed chunks based on observed real-API behavior (*"prompt token count is sent in every chunk (and is less by 1 in the last chunk…)"*). Because this repo has not verified streaming chunk `candidatesTokenCount` semantics against the real Gemini API, (b) **must not be reported as a confirmed bug or included in external conclusions** until verified against the real API.

### Finding 4: Differences in Anthropic duplicate spans (#1) and stream interruption (#9) between raw OTLP and the `lmnr` SDK [measured]
- **Raw OTLP + OpenLLMetry**: The Laminar backend neither filters duplicate spans nor deduplicates parent-child spans within a trace (probe `parent_child_duplicate` measured `traces_agg.total_cost = $0.017802 = 2.000×`). Default OpenLLMetry 0.63.1 into Laminar therefore doubles every Anthropic call at **2.000×** (**2.006×** streaming).
- **`lmnr==0.9.4` SDK default mode**:
  - Explicitly fixes README #1 via `lmnr/opentelemetry_lib/tracing/anthropic_native.py`: both `com.anthropic.sdk.python` and `lmnr.tracer` spans are still created in-process, but `LaminarSpanProcessor` drops the former before export. ClickHouse stores 1 row, and standard non-streaming / streaming (`output_only`, `cumulative`, `messages.stream()`) all hit **1.000×** (also fixing OpenLLMetry #2's +1 and #3's non-canonical key name).
  - **Still omits Anthropic reasoning tokens (#4)**: `create/thinking` and `create_stream/thinking` store `reasoning_tokens = 0` (truth 650). Total cost stays $0.012087 (1.000×) only because Anthropic `output_tokens` already includes thinking tokens at the same price.
  - **Early stream break (`stream_break`) fixed so spans are not dropped**: The generator's `finally: _finish_stream()` exports the span, preserving 1954 input tokens (plus `message_start`'s placeholder `output_tokens=1`, cost `$0.00075675`).
  - **Mid-stream network failure (`stream_fail`) drops billed input tokens**: `anthropic/streaming.py` lines 215–219 call `record_span_error(span, e)` inside `except Exception`, which immediately calls `span.end()`. When `finally: _finish_stream()` runs next, it sees `not span.is_recording()` and returns early. The `status="error"` span is stored, but all 1954 input tokens already received in `message_start` are zeroed out (`input_tokens=0, total_cost=$0`).
- **`lmnr==0.9.4` SDK native opt-in mode (`ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE=content`)**:
  - Skips the `lmnr` wrapper and exports Anthropic's SDK-native span directly. This recovers `reasoning_tokens=650` and the 1954 input tokens on disconnect (`$0.00074175`), but measured ClickHouse `status` on disconnect is empty string `""` (not `"error"`), confirming the comment in `anthropic_native.py` (the SDK-native span emits no `exception` event, so `app-server` shows the failed call as successful).

### Finding 5: Laminar's OTel GenAI pricing avoids Langfuse #14 and #16 and clamps non-compliant OpenLIT inputs against negative counts (smallest error) [measured]
- **Avoids README #14 (OpenAI reasoning double-charging)**: Whether given OpenLLMetry's non-canonical `gen_ai.usage.reasoning_tokens` or canonical `gen_ai.usage.reasoning.output_tokens`, Laminar normalizes the key and computes `completion_tokens - reasoning_tokens` before pricing separately (`cost_calculator.rs` lines 230–231). OpenLLMetry OpenAI `chat/reasoning`, `responses/reasoning`, and all 9 `lmnr` SDK OpenAI scenarios (including streaming reasoning) hit **1.000×**.
- **Avoids README #16 (Gemini modality sub-count total inflation)**: When `otel-contrib@genai2` sends sub-counts like `gen_ai.usage.text.input_tokens`, Laminar ignores unknown `gen_ai.usage.*` keys instead of adding them into `total_tokens`. Both `generate/cached` (2306) and `generate/thinking` (1020) hit **1.000×**.
- **Handling of non-compliant OpenLIT input (not a backend defect; cf. README #18)**: When the probe sends spec-violating exclusive input (`gen_ai.usage.input_tokens=37` + `cache_creation=1900`), `spans.rs` line 405 clamps `(37 - 1900).max(0) = 0`, writes `input_tokens = 1900`, and computes `$0.008790` (truth `$0.008901`, **0.988×**). Like Phoenix (0.79×) and Langfuse (0.81×), Laminar cannot fully correct non-compliant OpenLIT input, but clamping keeps the deviation minimal (0.988×) and is reasonable defensive behavior.

### Finding 6: Default receive limits are inverted relative to OTel Collector—HTTP is only 5 MiB while gRPC is 25 MiB [measured]
- **Exact limits**: `app-server/src/env/server.rs` defaults to `HTTP_PAYLOAD_LIMIT = 5_242_880` (5 MiB) and `GRPC_PAYLOAD_LIMIT = 26_214_400` (25 MiB). This is the reverse of the typical OTel Collector / Jaeger / Tempo / Phoenix pattern ("gRPC 4 MiB, HTTP 20 MiB or unlimited").
- **HTTP easily hits 413 whole-batch drops**:
  - Single 8 MB spans (OpenLLMetry ~8.0 MB, OpenInference ~16.0 MB) fail over HTTP: under Simple processor, surrounding small spans survive (2/3); under Batch processor, **the entire batch is lost (0/3)**.
  - Medium prompt batches: `10 × 250 KiB` (OpenInference 5,128,970 B ≈ 4.89 MiB) fits just under 5 MiB and ingests intact. Increasing to `12 × 250 KiB` (OpenInference 6,154,764 B ≈ 5.87 MiB) or `22 × 250 KiB` (OpenLLMetry 5,638,886 B ≈ 5.38 MiB) causes HTTP Batch to **drop the entire batch (0/12, 0/22)**.
  - Exact client error: `Failed to export spans batch code: 413, reason: Payload Too Large` (no retry).
  - Exact HTTP response body (measured via curl): `Payload too large: the request body exceeds the server's HTTP payload limit. Send smaller batches, or raise HTTP_PAYLOAD_LIMIT if you are self-hosting.`
  - Server logs record it clearly: `WARN app_server: Payload too large: /v1/traces` plus a 413 access log.
- **gRPC is permissive by default (25 MiB) with no LLM span attribute truncation, but exceeding it leaves 0 server logs and triggers client retry blocking**:
  - 8 MB (OpenLLMetry) and 16 MB (OpenInference) single spans plus `10 × 250 KiB` batches all ingest intact over gRPC. For LLM spans (OpenLLMetry), the 8 MB input is hash-deduplicated into `unique_content` (`length(content)=8,000,054`), with `spans` recording `size_bytes=8,001,118` and `input_offloaded=false` (`large_io.rs` offloads to `spans_large_io` only for non-LLM spans).
  - Above 25 MiB (`55 × 250 KiB` OpenInference, 28,209,386 B): the entire batch is **dropped (0/55)**. The server (tonic) returns `OUT_OF_RANGE` rather than `RESOURCE_EXHAUSTED` and writes **0 new server log lines**. The OTel Python gRPC exporter treats `OUT_OF_RANGE` as transient and runs exponential backoff retries (`shutdown` blocked 6.71 s). Exact error:
    ```text
    Transient error StatusCode.OUT_OF_RANGE encountered while exporting traces to 127.0.0.1:44401, retrying in 0.90s. Error details: Error, decoded message length too large: found 28260161 bytes, the limit is: 26214400 bytes
    Failed to export traces to 127.0.0.1:44401, error code: StatusCode.OUT_OF_RANGE, error details: Error, decoded message length too large: found 28260161 bytes, the limit is: 26214400 bytes
    ```
- **Deployment implication [inferred, untested]**: If production traffic passes through a default OTel Collector (gRPC 4 MiB), the bottleneck remains at the Collector. If apps send directly to Laminar, `lmnr` SDK defaults to gRPC and is inferred to be less likely to hit the 5 MiB HTTP wall (though its byte-based batching option `flush_by_size` has not been tested end-to-end; see Limit 3), whereas `force_http=True` or raw OTLP/HTTP users will hit the 5 MiB wall much sooner.

---

## 4. Test Limitations

1. **Tested only in lightweight self-hosted mode (`ENVIRONMENT=LITE`)**: `docker-compose-full.yml` (with RabbitMQ and standalone workers) and managed Laminar Cloud (which may have different rate limits, quotas, and payload limits) were not tested.
2. **Verification used ClickHouse tables (`spans`, `traces_agg`, `unique_content`)**: Frontend UI charts (port 44467) were not inspected in a browser, though Laminar's frontend dashboards and SQL query these ClickHouse tables directly.
3. **Byte-based batching (`flush_by_size=True` / `max_export_batch_size_bytes`) in `lmnr` SDK not tested**: Source inspection confirms `LaminarSpanProcessor` offers byte-sized batching (default `flush_by_size=False`), but whether it prevents 5 MiB HTTP / 25 MiB gRPC whole-batch drops was not tested end-to-end.
4. **Framework layer (LangChain / LangGraph) and thread-pool context propagation not covered**: This test focused on `PROTOCOL.md`'s minimal scenario set, large payloads, and core provider instrumentation in `lmnr` SDK. `lmnr` SDK also bundles `LANGCHAIN` / `LANGGRAPH` and `opentelemetry-instrumentation-threading` dependencies, which were not separately tested.
5. **OpenLIT was not run end-to-end in an override venv**: OpenLIT's Anthropic exclusive `input_tokens` behavior was simulated with a manual OTLP probe (`openlit_exclusive_input`) without installing the `openlit` package.
6. **Model coverage**: Only `claude-sonnet-4-5`, `gpt-5`, and `gemini-2.5-pro` (all present in `model_costs`) were tested. Long-context tiered pricing (e.g., `>200k`), `flex`/`priority` service tiers, half-price batch APIs, and `custom_model_costs` were not tested.

---

## 5. Scripts and Raw Data (Reproducible)

All test scripts, configs, and raw JSON outputs are stored in this directory (`industry/laminar/`):

- [`docker-compose.yml`](docker-compose.yml), [`.env`](.env), [`clickhouse-profiles-config.xml`](clickhouse-profiles-config.xml), [`clickhouse-server-config.xml`](clickhouse-server-config.xml): Laminar self-hosted config with isolated ports and container names. (Note: `.env` contains only local random test keys, not user credentials; if `industry/` is ever tracked in git, replace with `.env.example` or add to `.gitignore` first.)
- [`run_otlp_tests.py`](run_otlp_tests.py) → [`otlp_results.json`](otlp_results.json): Full Provider × Stack OTLP/HTTP and OTLP/gRPC scenario script and raw data.
- [`run_payload_tests.py`](run_payload_tests.py) → [`payload_results.json`](payload_results.json): Large single-span and batch accumulation test script and raw data.
- [`run_lmnr_sdk_tests.py`](run_lmnr_sdk_tests.py) → [`lmnr_sdk_results.json`](lmnr_sdk_results.json): `lmnr` Python SDK 0.9.4 instrumentation and backend mechanism probe script and raw data.

Example rerun commands (from repo root):

```bash
cd industry/laminar && docker compose up -d && cd ../..
python3 industry/laminar/run_otlp_tests.py
python3 industry/laminar/run_payload_tests.py
python3 industry/laminar/run_lmnr_sdk_tests.py
cd industry/laminar && docker compose down -v
```
