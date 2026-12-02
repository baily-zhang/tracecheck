English | [中文](RESULT.zh-CN.md)

# Helicone (Self-Hosted) Test Results

Test date: 2026-12-01 (retested with realistic Anthropic response format and revised the same day per `REVIEW-wave2.md` Section 5 review feedback)  
Working directory: `industry/helicone/`

> **Status and unresolved items**: All revisions requested in `REVIEW-wave2.md` Section 5 and the full-stack retest with realistic Anthropic response format (including `usage.cache_creation` and dated response model IDs) were completed on 2026-12-01 and saved in `results_raw.json`. **Unresolved**: (1) Whether the real Anthropic API always returns a dated `model` ID when requested with an undated alias remains to be verified against the real API due to the protocol's no-real-API rule; (2) the 44-scenario full-stack retest results have not yet been re-audited by devin (the core negative finding "Finding 1: `total_tokens` drops cache tokens and Metrics drops reasoning" and its source logic were verified by devin in wave 2).

## 1. Tested Service, Versions, and Setup

- **Target scope**: This test covers a **self-built self-hosted proxy stack** compiled from Helicone upstream `main` source (`9254d10e5f11`), with `postgrest:v12.2.3` added to make the official compose work and the billing-unrelated `prompt_security` process omitted. **It is not an official prebuilt Docker Hub artifact.**
- **Service**: Helicone (gateway proxy Worker + Jawn backend + ClickHouse + PostgreSQL + MinIO)
- **Versions**:
  - Upstream repo: `https://github.com/Helicone/helicone` `main` latest commit `9254d10e5f11` (2026-11-17, `fix(bifrost): show unavailable model-comparison states (#5878)`).
  - Note: Prebuilt Docker Hub images `helicone/helicone-all-in-one:latest` and `helicone/jawn` are both stuck at `v2025.08.21`, far behind the repo's `docker/docker-compose.yml` (last updated 2026-10-19).
- **Components and image versions (all host ports in `45100-45299`)**:
  - PostgreSQL: `postgres:17.4` (host `127.0.0.1:45132`)
  - ClickHouse: `clickhouse/clickhouse-server:24.3.13.40` (host `127.0.0.1:45123` / `45190`)
  - MinIO: `pgsty/minio:RELEASE.2026-08-04T00-00-00Z` + `pgsty/mc:RELEASE.2026-09-16T00-00-00Z` (host `127.0.0.1:45100` / `45101`)
  - Database migrations: Built verbatim from `docker/dockerfiles/dockerfile_migrations` (Flyway 10.5.0 + ClickHouse `ch_hcone.py`, based on `python:3.12-slim-bookworm`)
  - Jawn backend: `Dockerfile.jawn` (based on `node:20-bookworm-slim`; builds and runs unmodified `valhalla/jawn`, omitting the billing-unrelated `prompt_security` process that requires 3 GB PyTorch; host `127.0.0.1:45185`)
  - Proxy gateway: `Dockerfile.worker` (based on `node:20-bookworm-slim`; runs unmodified `worker` source locally via `wrangler 4.27.0`: `OPENAI_PROXY` mapped to `127.0.0.1:45187`, `ANTHROPIC_PROXY` mapped to `127.0.0.1:45188`)
  - PostgREST: `postgrest/postgrest:v12.2.3` (added to supply the Supabase REST layer missing from official `docker-compose.yml`; see Finding #4)
  - Client SDKs: `anthropic==2.15.0`, `openai==3.61.0` (both run via `uv run --no-project` in `run_proxy_tests.py`)
- **Forwarding to mocks (no changes to Helicone source or repo-root `mock_anthropic.py`)**:
  - Helicone's `packages/cost/providers/mappings.ts` has a built-in local dev allowlist `localProxyPattern = /^http:\/\/127\.0\.0\.1:\d+\/v\d+\/?$/`, allowing `Helicone-Target-URL` / `Helicone-OpenAI-Api-Base` headers to target `http://127.0.0.1:<port>/v1`.
  - `industry/helicone/mock_anthropic_realistic.py` provides a mock variant closer to the real Anthropic Messages API response format. It reuses all ground-truth token counts from root `mock_anthropic.py` and fixes only two format differences: (1) always includes `usage.cache_creation: {ephemeral_5m_input_tokens, ephemeral_1h_input_tokens}` in non-streaming responses and SSE `message_start`; (2) resolves undated model aliases in the response `model` field (including SSE `message_start.message.model`) to dated snapshot IDs (e.g., `claude-sonnet-4-5` → `claude-sonnet-4-5-20250929`, `claude-haiku-4-5` → `claude-haiku-4-5-20251001`, `claude-opus-4-5` → `claude-opus-4-5-20251101`). Either behavior can be toggled off via request headers to compare legacy/compatible-upstream cases in the same run.
  - The `ind-helicone-mock` container runs `mock_anthropic_realistic.py` (`127.0.0.1:45180`) and unmodified `mock_openai.py` (`127.0.0.1:45181`). Both Worker containers share loopback via `network_mode: "service:mock"`, preserving the real `ANTHROPIC` / `OPENAI` provider paths.
  - Because Helicone Worker's outbound header allowlist (`worker/src/lib/security/outboundHeaders.ts`) strips unknown `x-*` headers while forwarding `anthropic-*` and `openai-*` prefixes, `mock_sidecar.py` only translates `anthropic-tracecheck-*` / `openai-tracecheck-*` back to `x-tracecheck-*` for the mock.
- **Local initialization**:
  - Fresh self-hosted database initialization creates no default account. A local test user (`tracecheck@local.test`), organization (`Tracecheck Test Org`), `organization_member`, and valid-format local test API key (`sk-helicone-aaaaaaa-bbbbbbb-ccccccc-ddddddd`, stored as `SHA-256("Bearer <key>")` in `helicone_api_keys`) were inserted directly into local Postgres (`helicone_test`). No external accounts were registered and no real APIs were called.
- **Helicone built-in price table (used for ground-truth checks)**:
  - `claude-sonnet-4-5-20250929` (`packages/cost/models/authors/anthropic/claude-sonnet-4-5-20250929/endpoints.ts`): input `$3/M`, output `$15/M`, cache read `$0.30/M` (0.1×), 5m cache write `$3.75/M` (1.25×), 1h cache write `$6.00/M` (2.0×).
  - `claude-haiku-4-5-20251001` (`packages/cost/models/authors/anthropic/claude-haiku-4-5-20251001/endpoints.ts`): input `$1/M`, output `$5/M`, cache read `$0.10/M` (0.1×), 5m cache write `$1.25/M` (1.25×), 1h cache write `$2.00/M` (2.0×).
  - `claude-opus-4-5` (`packages/cost/providers/anthropic/index.ts`): input `$5/M`, output `$25/M`, cache read `$0.50/M`, 5m cache write `$6.25/M`, 1h cache write `$10.00/M`.
  - `claude-sonnet-4-6`: input `$3/M`, output `$15/M`, cache read `$0.30/M`, 5m cache write `$3.75/M`, 1h cache write `$6.00/M`.
  - `gpt-5` (`packages/cost/models/authors/openai/gpt-5/endpoints.ts`): input `$1.25/M`, cache read `$0.125/M` (0.1×), output `$10/M` (including reasoning).
  - (Note: ClickHouse `default.request_response_rmt.cost` is `UInt64` in `10^-9` USD, i.e., `cost / 1_000_000_000 = USD`. Jawn API `/v1/request/query-clickhouse` returns this converted USD value directly; both matched across all 44 records.)

---

## 2. Scenario Comparison Tables (ClickHouse + Jawn API + Metrics API, Measured)

Notes:
- Helicone `prompt_tokens` stores **uncached** input tokens (excluding cache). For OpenAI, `completion_tokens` stores visible output tokens **excluding reasoning** (`reasoning_tokens` is stored in a separate column).
- All 44 requests stored exactly 1 record in both ClickHouse and Jawn API (**no duplicate counting**, 44 / 44).
- Raw results are in `industry/helicone/results_raw.json`.

### 2.1 Anthropic (via `worker-anthropic` proxy, `anthropic 2.15.0`)

#### A. Primary Test: Realistic Anthropic API Response Format (with `usage.cache_creation` sub-object, model `claude-sonnet-4-5-20250929`)

| Scenario | Truth (in / cr / cw / out / rsn / total) | ClickHouse Stored (in / cr / cw / out / rsn) | Jawn API `total_tokens` | Metrics API `avg_total` | Helicone Cost | Truth Cost (Helicone Rates) | Verdict |
|---|---|---|---|---|---|---|---|
| `create/cache_write` | 37 / 0 / 1900(5m) / 111 / 0 / 2048 | 37 / 0 / 1900 / 111 / 0 | ❌ **148** (0.072×, drops cw) | ❌ **148** | ✅ **$0.008901** (1.000×) | $0.008901 | ⚠️ Cost exact; `total_tokens` drops cache |
| `create/cache_read` | 41 / 1900 / 13(5m) / 123 / 0 / 2077 | 41 / 1900 / 13 / 123 / 0 | ❌ **164** (0.079×, drops cr+cw) | ❌ **164** | ✅ **$0.00258675** (1.000×) | $0.00258675 | ⚠️ Cost exact; `total_tokens` drops cache |
| `create_stream/cumulative` | 41 / 1900 / 13(5m) / 123 / 0 / 2077 | 41 / 1900 / 13 / 123 / 0 | ❌ **164** | — | ✅ **$0.00258675** (1.000×) | $0.00258675 | ⚠️ Stream output 123 (no +1) and cost exact; `total_tokens` drops cache |
| `create_stream/output_only` | 41 / 1900 / 13(5m) / 123 / 0 / 2077 | 41 / 1900 / 13 / 123 / 0 | ❌ **164** | — | ✅ **$0.00258675** (1.000×) | $0.00258675 | ⚠️ Correctly merges `message_start` + `message_delta`, cost exact; `total_tokens` drops cache |
| `stream_helper/cumulative` | 41 / 1900 / 13(5m) / 123 / 0 / 2077 | 41 / 1900 / 13 / 123 / 0 | ❌ **164** | — | ✅ **$0.00258675** (1.000×) | $0.00258675 | ⚠️ Same as above |
| `create/thinking` | 29 / 0 / 0 / 800 / 650 / 829 | 29 / 0 / 0 / 800 / **❌ 0** | ✅ 829 | — | ✅ **$0.012087** (1.000×) | $0.012087 | ⚠️ Cost exact, but does not record Anthropic `reasoning_tokens` |
| `create_stream/thinking` | 29 / 0 / 0 / 800 / 650 / 829 | 29 / 0 / 0 / 800 / **❌ 0** | ✅ 829 | — | ✅ **$0.012087** (1.000×) | $0.012087 | ⚠️ Same as above |
| `create/cache_write_1h` | 37 / 0 / 1900(1h) / 111 / 0 / 2048 | 37 / 0 / 1900 / 111 / 0 | ❌ **148** (drops cw) | ❌ **148** | ✅ **$0.013176** (1.000×) | $0.013176 | ⚠️ 1h cost 100% exact; `total_tokens` drops cache |
| `create/cache_write_mixed` | 37 / 0 / 400(5m)+1500(1h) / 111 / 0 / 2048 | 37 / 0 / 1900 / 111 / 0 | ❌ **148** (drops cw) | — | ✅ **$0.012276** (1.000×) | $0.012276 | ⚠️ Mixed 5m+1h cost 100% exact; `total_tokens` drops cache |
| `create_stream/cache_write_1h` | 37 / 0 / 1900(1h) / 111 / 0 / 2048 | 37 / 0 / 1900 / 111 / 0 | ❌ **148** (drops cw) | — | ✅ **$0.013176** (1.000×) | $0.013176 | ⚠️ Streaming 1h cost 100% exact; `total_tokens` drops cache |

#### B. Primary Test: Undated Model Alias in Request, Dated Snapshot ID in Response (simulating real Anthropic API behavior; all include `usage.cache_creation`)

| Request `model` | Response `model` | Scenarios | ClickHouse Stored `model` | ClickHouse Stored (in / cr / cw / out) | Helicone Cost | Truth Cost (Helicone Rates) | Verdict |
|---|---|---|---|---|---|---|---|
| `claude-sonnet-4-5` | `claude-sonnet-4-5-20250929` | All 10 (non-streaming + 5 streaming) | `claude-sonnet-4-5-20250929` | Identical to Group A | ✅ **$0.00258675 – $0.013176** (10/10 all 1.000×) | $0.00258675 – $0.013176 | ✅ Response dated ID takes priority; all exact |
| `claude-haiku-4-5` | `claude-haiku-4-5-20251001` | `create/cache_write_1h` | `claude-haiku-4-5-20251001` | 37 / 0 / 1900 / 111 | ✅ **$0.004392** (1.000×) | $0.004392 | ✅ Response dated ID takes priority; 1h pricing exact |
| `claude-haiku-4-5` | `claude-haiku-4-5-20251001` | `create_stream/cumulative` | `claude-haiku-4-5-20251001` | 41 / 1900 / 13 / 123 | ✅ **$0.00086225** (1.000×) | $0.00086225 | ✅ Streaming SSE `message_start` also resolves dated ID |
| `claude-opus-4-5` | `claude-opus-4-5-20251101` | `create/cache_write_1h` | `claude-opus-4-5-20251101` | 37 / 0 / 1900 / 111 | ✅ **$0.021960** (1.000×) | $0.021960 | ✅ Exact |
| `claude-sonnet-4-6` | `claude-sonnet-4-6` | `create/cache_write_1h` | `claude-sonnet-4-6` | 37 / 0 / 1900 / 111 | ✅ **$0.013176** (1.000×) | $0.013176 | ✅ Exact |

#### C. Extra Control: Compatible-Upstream / Legacy Response Format (missing `usage.cache_creation` sub-object, or response echoes undated alias)

| Control Type | Scenario / Model | ClickHouse Stored (in / cr / cw / out) | Helicone Cost | Truth Cost | Verdict |
|---|---|---|---|---|---|
| Missing `usage.cache_creation` sub-object | `create/cache_write` (`claude-sonnet-4-5-20250929`) | 37 / 0 / 1900 / 111 | ❌ **$0.001776** (0.200×) | $0.008901 | ❌ Cache writes billed at $0 (triggers only when sub-object is missing) |
| Missing `usage.cache_creation` sub-object | `create/cache_read` (`claude-sonnet-4-5-20250929`) | 41 / 1900 / **❌ 0** / 123 | ❌ **$0.002538** (0.981×) | $0.00258675 | ❌ 13 cw tokens zeroed out and unbilled |
| Missing `usage.cache_creation` sub-object | `create_stream/cumulative`, `output_only`, `stream_helper/cumulative` (3 total) | 41 / 1900 / **❌ 0** / 123 | ❌ **$0.002538** (0.981×) | $0.00258675 | ❌ Same as above (all 3 identical) |
| Response `model` echoes undated alias (with sub-object) | `claude-sonnet-4-5` (`cache_write` / `stream_cumulative` / `cache_write_1h`) | 37/0/1900/111, 41/1900/13/123 | ❌ **$0.000000** (all 3 are 0) | $0.00258675 – $0.013176 | ❌ Undated response alias unregistered; silently priced at $0 |
| Response `model` echoes undated alias (with sub-object) | `claude-haiku-4-5` (`cache_write_1h`) | 37 / 0 / 1900 / 111 | ❌ **$0.000000** | $0.004392 | ❌ Same as above; silently priced at $0 |
| Response `model` echoes undated alias (with sub-object) | `claude-opus-4-5` (`cache_write_1h`) | 37 / 0 / 1900 / 111 | ✅ **$0.021960** (1.000×) | $0.021960 | ✅ Alias explicitly registered in price table |
| Response `model` echoes undated alias (with sub-object) | `claude-sonnet-4-6` (`cache_write_1h`) | 37 / 0 / 1900 / 111 | ✅ **$0.013176** (1.000×) | $0.013176 | ✅ Alias explicitly registered in price table |

### 2.2 OpenAI (via `worker-openai` proxy, `openai 3.61.0`, model `gpt-5`)

| Scenario | Truth (in_uncached / cr / out_vis / rsn / total) | ClickHouse Stored (in / cr / cw / out / rsn) | Jawn API `total_tokens` | Metrics API `avg_total` | Helicone Cost | Truth Cost | Verdict |
|---|---|---|---|---|---|---|---|
| `chat/cached` | 86 / 1920 / 300 / 0 / 2306 | 86 / 1920 / 0 / 300 / 0 | ❌ **386** (0.167×) | ❌ **386** (0.167×) | ✅ **$0.0033475** (1.000×) | $0.0033475 | ⚠️ Cost exact; `total_tokens` drops 1920 cached |
| `chat/reasoning` | 120 / 0 / 260 / 640 / 1020 | 120 / 0 / 0 / 260 / 640 | ✅ 1020 | ❌ **380** (0.373×) | ✅ **$0.0091500** (1.000×) | $0.0091500 | ⚠️ Cost and list total exact; dashboard Metrics drops 640 reasoning |
| `chat_stream_usage/cached` | 86 / 1920 / 300 / 0 / 2306 | 86 / 1920 / 0 / 300 / 0 | ❌ **386** | — | ✅ **$0.0033475** (1.000×) | $0.0033475 | ⚠️ Cost exact; `total_tokens` drops cache |
| `chat_stream_usage/reasoning` | 120 / 0 / 260 / 640 / 1020 | 120 / 0 / 0 / 260 / 640 | ✅ 1020 | — | ✅ **$0.0091500** (1.000×) | $0.0091500 | ✅ (Same as `chat/reasoning`; dashboard metrics drop reasoning) |
| `chat_stream_no_usage/cached` | 86 / 1920 / 300 / 0 / 2306 (API returned no usage) | 0 / 0 / 0 / 0 / 0 | 0 | — | ❌ $0.000000 (0.000×) | $0.0033475 | ⚠️ Silently records 0 and $0 (no `include_usage` injection, no estimation, no missing flag) |
| `responses/cached` | 86 / 1920 / 300 / 0 / 2306 | 86 / 1920 / 0 / 300 / 0 | ❌ **386** | — | ✅ **$0.0033475** (1.000×) | $0.0033475 | ⚠️ Cost exact; `total_tokens` drops cache |
| `responses/reasoning` | 120 / 0 / 260 / 640 / 1020 | 120 / 0 / 0 / 260 / 640 | ✅ 1020 | — | ✅ **$0.0091500** (1.000×) | $0.0091500 | ✅ (Same as `chat/reasoning`) |
| `responses_stream/cached` | 86 / 1920 / 300 / 0 / 2306 | 86 / 1920 / 0 / 300 / 0 | ❌ **386** | — | ✅ **$0.0033475** (1.000×) | $0.0033475 | ⚠️ Cost exact; `total_tokens` drops cache |
| `responses_stream/reasoning` | 120 / 0 / 260 / 640 / 1020 | 120 / 0 / 0 / 260 / 640 | ✅ 1020 | — | ✅ **$0.0091500** (1.000×) | $0.0091500 | ✅ (Same as `chat/reasoning`) |

---

## 3. Findings

### Finding 1: Both Jawn API and dashboard Metrics drop all cached tokens from `total_tokens`, and dashboard Metrics also drops OpenAI `reasoning_tokens` (**measured**)

This is the most reliable product defect in this test and is completely independent of mock formatting:

- **Request list API (`POST /v1/request/query-clickhouse`)**:
  - The SQL defines `(prompt_tokens + completion_tokens + reasoning_tokens) AS total_tokens` (`valhalla/jawn/src/lib/stores/request/request.ts:198,281`), **omitting** `prompt_cache_read_tokens` and `prompt_cache_write_tokens`.
  - Because Helicone also subtracts `cached_tokens` from `prompt_tokens` for OpenAI (2006 − 1920 = 86), all 4 cached OpenAI scenarios (`oai-gpt5/chat/cached`, `responses/cached`, etc.) report `total_tokens` = **386** (truth **2306**, only **0.167×**, missing 83.3%). Realistic-format Anthropic `cache_write` reports **148** (truth **2048**, 0.072×); `cache_read` reports **164** (truth **2077**, 0.079×).
- **Dashboard metrics API (`POST /v1/metrics/averageTokensPerRequest`)**:
  - Measured: `oai-gpt5/chat/cached` returns `average_total_tokens_per_response = 386` (truth 2306); `ant-dated-real/create/cache_write` and `cache_write_1h` both return `148` (truth 2048); `ant-dated-real/create/cache_read` returns `164` (truth 2077).
  - Worse, `oai-gpt5/chat/reasoning` returns `average_prompt_tokens_per_response = 120`, `average_completion_tokens_per_response = 260`, and **`average_total_tokens_per_response = 380`** (truth **1020**, only **0.373×**). Because the OpenAI path moves 640 reasoning tokens out of `completion_tokens` into `reasoning_tokens`, and Metrics SQL (`MetricsManager.ts:438,770`) sums only `prompt_tokens + completion_tokens`, the same reasoning request shows 1020 tokens in the request list and 380 tokens in dashboard metrics (while cost `$0.00915` is correct).

### Finding 2: Under realistic Anthropic response format, Helicone natively prices 5m / 1h / mixed caches accurately (including streaming) and prioritizes the response model name (**measured**)

- When responses include `usage.cache_creation.ephemeral_{5m,1h}_input_tokens` (the real Anthropic API format), the Helicone gateway reads the raw response body directly (bypassing the lack of TTL fields in OTel semconv) and hits ground-truth cost **exactly (1.000×)** across all 10 Anthropic scenarios:
  - 5m cache: `create/cache_write` = `$0.008901`; `create/cache_read` and all 3 streaming variants (`cumulative` / `output_only` / `stream_helper`) have `cw=13` and `$0.00258675`.
  - 1h and mixed cache: `create/cache_write_1h` = `$0.013176` (at 2.0× = `$6/M`), `create/cache_write_mixed` (400 5m + 1500 1h) = `$0.012276`, `create_stream/cache_write_1h` = `$0.013176`.
- Stream merging (`packages/cost/usage/anthropicUsageProcessor.ts:78-93`) overlays `{ ...message_start.usage, ...message_delta.usage }`. This preserves the `cache_creation` TTL breakdown from `message_start` while replacing the placeholder `output_tokens=1` with the final count (no OpenLLMetry #2 +1 bug), working for both `cumulative` and `output_only` SSE styles.
- When requests use undated aliases (`claude-sonnet-4-5`, `claude-haiku-4-5`), as long as the response (non-streaming JSON or SSE `message_start.message.model`) returns a dated snapshot ID, Jawn's `calculateModel` prioritizes `responseModel` (`valhalla/jawn/src/utils/modelMapper.ts:65-78`, `ResponseBodyHandler.ts:84-94`). Measured: 14/14 cases (non-streaming and all streaming) hit 100% exact cost (13 stored under dated IDs, plus 1 registered alias `claude-sonnet-4-6`). (Note: That the real Anthropic API returns a dated ID when given an undated alias is **inferred**; this test did not call the real API.)
- The only gap is that ClickHouse `request_response_rmt` has only one combined `prompt_cache_write_tokens` column and does not persist separate 5m / 1h columns (the split is only factored into `cost` at ingest).

### Finding 3: OpenAI caching, reasoning, and Responses API costs are all exact, but streaming without `include_usage` silently logs 0 and Anthropic does not record `reasoning_tokens` (**measured**)

- **OpenAI positive results**: Across all 8 `gpt-5` scenarios with usage—Chat Completions (non-streaming, streaming with `include_usage`) and Responses API (non-streaming, streaming)—cache subtraction (`2006 - 1920 = 86`) and reasoning splitting (`900 - 640 = 260` + `reasoning 640`) are exact, with no double-charging and exact costs (`$0.0033475` / `$0.0091500`, 1.000×).
- **OpenAI streaming without `include_usage` (`oai-gpt5/chat_stream_no_usage/cached`)**: The Helicone proxy **does not** inject `stream_options: {"include_usage": true}` and does not run a local tokenizer estimate. ClickHouse silently records 0 tokens and `$0` cost (truth `$0.0033475`) with no "usage missing" indicator.
- **Anthropic extended thinking (`create/thinking`, `create_stream/thinking`)**: `AnthropicUsageProcessor` does not read `usage.output_tokens_details.thinking_tokens`. `reasoning_tokens` is always `0`, and all 800 output tokens remain in `completion_tokens`. Because thinking tokens share the standard output price, cost `$0.012087` is accurate (1.000×), but Anthropic thinking usage cannot be broken out by reasoning in Helicone.

### Finding 4: The official `docker/docker-compose.yml` in the self-hosted source stack (`main@9254d10e5f11`) has 3 out-of-the-box breakage bugs + 1 note (**measured**)

This section applies to the Docker Compose stack built from `main` source (not prebuilt images):

1. **Wrong Worker build context and Node version**: Running `docker compose --profile workers build worker-openai-proxy` directly against official `docker/docker-compose.yml` exits immediately with:
   ```
   resolve : lstat .../worker/docker: no such file or directory
   ```
   Compose sets `context: ../worker` and `dockerfile: docker/dockerfiles/dockerfile_worker`, whereas `dockerfile_worker` lives at repo root `../docker/dockerfiles/`, and the worker source depends on `@helicone-package/cost` and `@helicone-package/secrets` at the monorepo root. In addition, `dockerfile_worker` still specifies `FROM node:18.11.0`, while `worker/package.json` requires `node >= 20` (`wrangler ^4.27.0`).
2. **Missing Supabase / PostgREST prevents Worker authentication**: Official `docker-compose.yml` removed Supabase and runs bare Postgres (for Jawn's Better Auth). However, the Worker source (`worker/src/lib/db/DBWrapper.ts`) still queries `/rest/v1/helicone_api_keys` and `/rest/v1/organization` on `env.SUPABASE_URL` (`wrangler.toml` default `http://localhost:54321`) via `@supabase/supabase-js`. Without adding PostgREST, nothing can be persisted.
3. **Missing `REQUEST_CACHE_KEY` in Jawn silently drops all proxy logs**: The `jawn` service in official `docker-compose.yml` omits `REQUEST_CACHE_KEY`, while `worker/wrangler.toml` includes a default dev key. When Worker posts to Jawn `/v1/log/request`, Jawn returns `200`, logs an error in the background, and drops the entire request (0 rows in ClickHouse):
   ```
   Reproducing error for request 0b1ad945-8a51-48fb-a69c-8f9cf28329dd for batch : Error processing authentication: Error: REQUEST_CACHE_KEY is not set, Context: AuthenticationHandler
   ```
- **Note (not a source-stack defect)**: Docker Hub prebuilt images `helicone/helicone-all-in-one:latest` and `helicone/jawn` remain at `v2025.08.21`. Upstream docs [`docs/getting-started/self-host/docker.mdx`](https://github.com/Helicone/helicone/blob/9254d10e5f11/docs/getting-started/self-host/docker.mdx) (lines 33, 129) and [`docs/getting-started/self-host/manual.mdx`](https://github.com/Helicone/helicone/blob/9254d10e5f11/docs/getting-started/self-host/manual.mdx) (line 104) explicitly state that Jawn's `/v1/gateway/*` proxy routes were removed and must be paired with a standalone gateway.

### Finding 5: If an Anthropic-compatible upstream omits `usage.cache_creation`, Helicone bills cache writes at `$0` (**source + measured**)

- **Observed behavior (extra control, 2.1-C)**:
  - `ant-compat-no-subobj/create/cache_write` (in=37, `cache_creation_input_tokens=1900`, cr=0, out=111, no `usage.cache_creation`): ClickHouse stores `prompt_cache_write_tokens = 1900`, but `cost = $0.001776` (truth `$0.008901`, **only 0.200×**; all 1900 cache-write tokens billed at `$0`).
  - `ant-compat-no-subobj/create/cache_read` and 3 streaming variants (in=41, `cache_creation_input_tokens=13`, `cache_read_input_tokens=1900`, out=123, no `usage.cache_creation`): ClickHouse stores **`prompt_cache_write_tokens = 0`** (all 13 write tokens dropped), `cost = $0.002538` (truth `$0.00258675`, 0.981×).
- **Source root cause (verified)**:
  - `AnthropicUsageProcessor` (`packages/cost/usage/anthropicUsageProcessor.ts:107-134`) **completely ignores top-level `usage.cache_creation_input_tokens`** and reads only `usage.cache_creation.ephemeral_5m_input_tokens` and `ephemeral_1h_input_tokens`.
  - Without the `cache_creation` sub-object: when `cache_read == 0`, `modelUsage.cacheDetails` is `undefined`, so the ClickHouse column falls back to `legacyUsage.promptCacheWriteTokens = 1900`, but `calculateModelCostBreakdown(modelUsage)` sees an empty `cacheDetails` and bills cache writes at `$0`. When `cache_read > 0`, `modelUsage.cacheDetails = { cachedInput: 1900 }` is non-empty, so `HandlerContext.getPromptCacheWriteTokens` (`valhalla/jawn/src/lib/handlers/HandlerContext.ts:337-342`) returns `0 + 0 = 0` without falling back to `legacyUsage`, zeroing out both the 13 cache-write tokens and their cost.
- **Scope**: Real Anthropic native API responses always include the `usage.cache_creation` breakdown object (see repo-root `mock_anthropic.py` L57–59 and `verify_real_api.py` measured records), so **this does not apply to real native Anthropic traffic**. However, it is **inferred** that any Anthropic-compatible gateway, proxy, or legacy relay omitting that sub-object will trigger this silent underbilling and token loss.

### Finding 6: If the upstream response `model` is also an undated alias, Sonnet 4.5 and Haiku 4.5 are priced at `$0` with no warning (**source + measured**)

- **Measured comparison (2.1-B vs. 2.1-C)**:
  - When a request sends `claude-sonnet-4-5` or `claude-haiku-4-5` and the **response body `model` returns a dated ID** (such as `claude-sonnet-4-5-20250929` or `claude-haiku-4-5-20251001`, including SSE `message_start.message.model`), Helicone stores all 12 cases under the dated response ID and **prices them 100% accurately** (2.1-B).
  - When the upstream response **echoes the undated alias as-is** (2.1-C): `claude-sonnet-4-5` (`cache_write`, `stream_cumulative`, `cache_write_1h`) and `claude-haiku-4-5` (`cache_write_1h`) are all silently priced at **`$0.000000`** with no error or warning. Same-generation `claude-opus-4-5` (`$0.021960`) and `claude-sonnet-4-6` (`$0.013176`) price accurately because their undated aliases are explicitly registered in the price table.
- **Source root cause (verified)**:
  - `calculateModel` priority is `modelOverride ?? responseModel ?? requestModel ?? modelFromPath` (`valhalla/jawn/src/utils/modelMapper.ts:65-78`, `ResponseBodyHandler.ts:84-94`), giving the response model priority.
  - In `packages/cost/providers/anthropic/index.ts:165,194`, Sonnet 4.5 and Haiku 4.5 are registered only by dated ID (`claude-sonnet-4-5-20250929`, `claude-haiku-4-5-20251001`) with no undated alias. Opus 4.5 (L669–671 `matches: ["claude-opus-4-5-20251101", "claude-opus-4-5"]`) and Sonnet 4.6 (L208) do register aliases.
- **Scope**: For the real Anthropic API, requests using an alias normally return a dated ID (**inferred**; `verify_real_api.py` in this repo did not print the `model` field, so whether the real API always returns a dated ID **awaits real-API verification**). Traffic routed through compatible upstreams or test mocks that do not expand aliases will hit silent `$0` pricing.

### Finding 7: Jawn's OTLP ingestion reads only deprecated legacy field names and does not support current OTel GenAI or OpenInference cache/reasoning fields (**inferred / source review, untested, not a measured conclusion**)

- Source inspection of `valhalla/jawn/src/managers/traceManager.ts:239-245`: `/v1/trace/log` and `/v1/trace/log-python` map only `gen_ai.usage.prompt_tokens`, `gen_ai.usage.completion_tokens`, and `llm.usage.total_tokens`. They do not read current OTel GenAI keys (`gen_ai.usage.input_tokens` / `output_tokens` / `cache_read` / `cache_write` / `reasoning`) or OpenInference `llm.token_count.*`. This is a source-based inference only and was not tested with live OTLP traffic.

---

## 4. Test Limitations and Reproduction Steps

- **Limitations**:
  1. The tested target is a proxy stack built from upstream `main@9254d10e5f11` source (with `postgrest:v12.2.3` added, and `prompt_security` and `web` frontend containers omitted), not an official prebuilt image. All checks read ClickHouse raw tables, Jawn `/v1/request/query-clickhouse`, and `/v1/metrics/averageTokensPerRequest` directly.
  2. No real Anthropic / OpenAI API calls were made. The primary test used `industry/helicone/mock_anthropic_realistic.py` to emulate the real Anthropic response format (including `usage.cache_creation` and resolving undated aliases to dated IDs). The assumption that the real Anthropic API always returns a dated ID for undated alias requests is **inferred** and requires real-API confirmation.
  3. The standalone Rust gateway `helicone/ai-gateway` (Docker Hub image stuck at 2025-07-30) was not tested. This test evaluated the `worker` (`OPENAI_PROXY` / `ANTHROPIC_PROXY`) + `jawn` combination maintained in `Helicone/helicone`'s official `docker-compose.yml`.
  4. Runtime behavior of the Gemini proxy path, large payloads (8 MiB), and Jawn's OTLP endpoints was not tested (source inspection only for OTLP).
- **Reproduction steps** (all under `industry/helicone/`, host ports `45100-45299`):
  1. Shallow-clone upstream: `git clone --depth 1 https://github.com/Helicone/helicone.git industry/helicone/upstream`
  2. Start the stack: `cd industry/helicone && COMPOSE_BAKE=false docker compose up -d --build`
  3. Insert local test user, org, `organization_member`, and API key `sk-helicone-aaaaaaa-bbbbbbb-ccccccc-ddddddd` (`SHA-256("Bearer <key>")`, `key_permissions='rw'`) into Postgres.
  4. Run tests: `uv run --no-project --with anthropic --with openai python3 industry/helicone/run_proxy_tests.py`
  5. Retained repro files: `docker-compose.yml`, `Dockerfile.jawn`, `Dockerfile.worker`, `mock_anthropic_realistic.py`, `mock_sidecar.py`, `run_proxy_tests.py`, `results_raw.json`.

---

## 5. Revision Notes (2026-12-01, per `REVIEW-wave2.md` Section 5)

- **What changed**:
  1. **Added a realistic Anthropic API mock variant** (`industry/helicone/mock_anthropic_realistic.py`, leaving repo-root `mock_anthropic.py` untouched): added `usage.cache_creation: {ephemeral_5m_input_tokens, ephemeral_1h_input_tokens}` to all 5m cache scenarios and resolved undated model aliases in response `model` (including SSE `message_start.message.model`) to dated snapshot IDs, while keeping header toggles to reproduce legacy/compatible-upstream controls.
  2. **Rebuilt and reran the entire Helicone stack on a new port range (`45100-45299`) (44 end-to-end scenarios + 5 Metrics API queries)**:
     - Confirmed (measured): under realistic response format, all 10 dated Anthropic scenarios and 14 "undated alias request" scenarios (13 returning dated IDs in the response plus 1 registered alias `claude-sonnet-4-6`, covering non-streaming and streaming SSE for `claude-sonnet-4-5`, `claude-haiku-4-5`, `claude-opus-4-5`, and `claude-sonnet-4-6`) **hit 100% exact ground-truth cost (1.000×)**.
     - Confirmed (measured): the two ❌ groups in the original Table 2.1—cache write billed at `$0` (0.200× / 0.981×) and alias billed at `$0`—occur only when the response omits `usage.cache_creation` or echoes an undated alias in `model`.
  3. **Restructured Table 2.1 and reordered/reclassified Section 3 findings**:
     - Promoted realistic-format results to the primary tables in 2.1 (Groups A + B) and demoted missing-sub-object and echoed-alias groups to "Compatible-Upstream / Legacy Extra Control" (Group C).
     - Promoted the mock-independent defects (`total_tokens` dropping cache and Metrics dropping reasoning, formerly Finding 5) to **Finding 1**.
     - Demoted former Findings 2 and 4 to **Findings 5 and 6**, explicitly scoped to their trigger conditions (compatible upstream omitting the sub-object / response echoing an undated alias), and labeled "real API always returns dated IDs" and "which compatible gateways trigger this" strictly as **inferred**.
     - Changed former Finding 1 to **3 defects + 1 note** (now Finding 4), added exact upstream doc citations for `/v1/gateway/*` removal in `docs/getting-started/self-host/docker.mdx` (L33, L129) and `manual.mdx` (L104), and scoped Sections 1 and 4 explicitly to the self-built stack from `main@9254d10e5f11`.
     - Corrected the truth cost column for `chat_stream_no_usage/cached` in Table 2.2 to `$0.0033475` (per `PROTOCOL.md`).
- **Why**:
  - `REVIEW-wave2.md` Section 5 pointed out that the two most prominent Anthropic ❌ items in the original report (5m cache write billed at `$0` and undated alias billed at `$0`) were caused by repo-root `mock_anthropic.py` omitting `usage.cache_creation` and echoing undated aliases, which differs from the real Anthropic API format. Presenting them as primary Helicone failures on real Anthropic traffic would mislead readers. Retesting with realistic formatting and separating primary results from compatible-upstream controls gives an accurate picture of Helicone's actual behavior (cost calculation is accurate; the main reliable defects are `total_tokens` dropping cache, Metrics dropping reasoning, and official self-hosted compose breakages).
