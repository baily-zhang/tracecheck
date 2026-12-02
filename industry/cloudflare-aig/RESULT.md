# Cloudflare AI Gateway (`cloudflare-aig`) — Tracecheck Result

**Test date:** 2026-12-01 (UTC 23:23–23:36; read-only GraphQL follow-up `23:56Z`)  
**Method:** Real provider, response `usage` as truth (`CLOUD_PROTOCOL.md`)  
**Upstream:** Cloudflare Workers AI only (free daily allocation)  
**Cleanup:** Gateway `tracecheck` was created exclusively for this test (0 pre-existing gateways on the account) and deleted via `DELETE /accounts/{account_id}/ai-gateway/gateways/tracecheck` at the end of the run (`HTTP 200`, `success: true`; verified `0` remaining gateways).

## Free-Tier Limits & Quota Used

### Official Free-Tier Limits (verified 2026-12-01)

- **Workers AI** ([https://developers.cloudflare.com/workers-ai/platform/pricing/](https://developers.cloudflare.com/workers-ai/platform/pricing/)):
  - **10,000 Neurons / day** free allocation on both Workers Free and Workers Paid plans (resets daily at `00:00 UTC`; unused neurons do not roll over).
  - Paid overage (Workers Paid plan only): **$0.011 per 1,000 Neurons**. Workers Free fails requests with an error once the daily 10,000-Neuron cap is reached.
  - Frontier paid-only models (`kimi-k2.6`, `glm-5.2`/`5.3`, `deepseek-v4*`, `inkling-2-small`) require Workers Paid or prepaid AI Gateway credits; all models tested here are available within the free daily allocation.
- **AI Gateway** ([https://developers.cloudflare.com/ai-gateway/reference/pricing/](https://developers.cloudflare.com/ai-gateway/reference/pricing/) and [https://developers.cloudflare.com/ai-gateway/reference/limits/](https://developers.cloudflare.com/ai-gateway/reference/limits/)):
  - Core features (dashboard analytics, response caching, rate limiting): **free** on all plans.
  - **Gateways per account:** 10 (Free) / 20 (Paid); max gateway name length 64 chars.
  - **Log storage:** Legacy Logs (accounts with gateways before 2026-09-24): **100,000 logs total** across all gateways (Free) / 10M per gateway (Paid), max 10 MB per log, 500 logs/sec. Accounts creating their first gateway on or after 2026-09-24 follow Workers Logs limits/pricing (note: our newly created `tracecheck` gateway still returned `"log_management": 100000`, `"log_management_strategy": "DELETE_OLDEST"`, and served logs via the REST `/logs` endpoint).
  - **Cache:** Up to **25 MB** cacheable request size; max TTL **1 month**.
  - **Custom metadata:** Up to **10 entries** and **12,288 bytes** per request.
  - **Unified Billing rate limit:** 200 req / 60 s per gateway (not used in this test; we used `workers_ai_billing_mode: "postpaid"` with free Workers AI neurons only).

### Quota Consumed in This Test

- **Total requests routed through gateway `tracecheck`:** **24** (strictly under the 25-request cap; plus 1 pre-gateway edge WAF `403` using Python's default `urllib` User-Agent that never reached the gateway).
  - 14 uncached `HTTP 200` inference requests (`MISS`)
  - 2 cached `HTTP 200` gateway cache hits (`HIT`, 0 neurons consumed upstream)
  - 3 `HTTP 401` probe errors on the legacy `workers-ai/@cf/...` path (0 neurons)
  - 5 `HTTP 403` Meta Llama 3.2 license-agreement errors (0 neurons)
- **Total Workers AI neurons consumed:** **92.2972 Neurons** out of **10,000 Neurons/day** (**0.92%** of daily free allocation).
- **Implied USD value at $0.011 / 1,000 Neurons (as recorded by AI Gateway):** `$0.001015269` (covered 100% by the free daily 10,000-Neuron allocation; `$0.00` billed; no credits purchased).
- **Log entries created:** 24 (all removed when the `tracecheck` gateway was deleted).

---

## 1. Service, Version, and How It Was Run

- **Service:** Cloudflare AI Gateway (production SaaS) with Cloudflare Workers AI upstream.
- **Gateway configuration:** Originally created before running `run_tests.py` via a one-off `POST https://api.cloudflare.com/client/v4/accounts/{account_id}/ai-gateway/gateways` call with `id: "tracecheck"`, `collect_logs: true`, `cache_invalidate_on_update: true`, `cache_ttl: 0` (per-request caching controlled via `cf-aig-cache-ttl`), `rate_limiting_interval: 0`, `rate_limiting_limit: 0`, and **`authentication` omitted** (which is why `results_raw.json` records `"gateway_create": null`).
  - Cloudflare automatically enforced `"authentication": true` when `authentication` was omitted, and set `"workers_ai_billing_mode": "postpaid"`, `"log_management": 100000`, `"log_management_strategy": "DELETE_OLDEST"`. Explicitly passing `"authentication": false` is rejected with `HTTP 400`, `code 7001` (see Finding #5); `cf_common.create_gateway()` originally defaulted to `authentication=False` and has been fixed to default to `authentication=True` (or omit the field when `None`) so `run_tests.py --create-gateway` works on re-runs.
- **Client runtime:** Python 3.13 (`urllib.request`) with explicit `User-Agent: curl/8.7.1` (default `Python-urllib/3.13` was blocked with edge `HTTP 403` before reaching AI Gateway).
- **Endpoints tested:**
  1. `POST https://gateway.ai.cloudflare.com/v1/{account_id}/tracecheck/compat/chat/completions` (OpenAI-compatible unified endpoint, `model: "workers-ai/@cf/..."`, with `Authorization` + `cf-aig-authorization`).
  2. `POST https://gateway.ai.cloudflare.com/v1/{account_id}/tracecheck/workers-ai/v1/chat/completions` (Workers AI OpenAI-compat sub-path through gateway, `model: "@cf/..."`).
  3. `POST https://gateway.ai.cloudflare.com/v1/{account_id}/tracecheck/workers-ai/@cf/...` (legacy provider-native path — returned `HTTP 401`, see Finding #5).
  4. `POST https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions` with `cf-aig-gateway-id: tracecheck` (Cloudflare's newer REST API).
  5. `POST https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/...` with `cf-aig-gateway-id: tracecheck` (native Workers AI REST API routed through gateway, both JSON and SSE streaming).
- **Models tested (all from `/accounts/{account_id}/ai/models/search` and official pricing docs):**
  - `@cf/ibm-granite/granite-4.0-h-micro` (non-reasoning): `$0.017/M` input (`1,542` neurons/M), `$0.112/M` output (`10,158` neurons/M).
  - `@cf/openai/gpt-oss-20b` (mandatory reasoning, tested with `reasoning_effort: "low"`): `$0.200/M` input (`18,182` neurons/M), `$0.300/M` output (`27,273` neurons/M).
  - `@cf/google/gemma-4-26b-a4b-it` (reasoning-capable + prefix-cache pricing): `$0.100/M` input, `$0.050/M` cached input, `$0.300/M` output.
  - `@cf/meta/llama-3.2-11b-vision-instruct` (`$0.0485/M` in, `$0.676/M` out) — rejected with `HTTP 403` (`code: 5016`, Meta Llama license agreement required; we did not submit `"agree"` on the user's account).
- **Verification queries (gateway's own records):**
  - REST Logs list: `GET /accounts/{account_id}/ai-gateway/gateways/tracecheck/logs?per_page=50&page=1`
  - REST Log detail: `GET /accounts/{account_id}/ai-gateway/gateways/tracecheck/logs/{log_id}`
  - GraphQL Analytics: `POST /client/v4/graphql` querying `viewer.accounts.aiGatewayRequestsAdaptiveGroups` (aggregated `byModelCached` and per-request `requestId` rows in `telemetry_snapshot.json`, plus `dimensions.sampleInterval`, `requestId_in`, and schema introspection saved in `graphql_missing_check.json`).
- **Re-run scripts & saved artifacts in `industry/cloudflare-aig/`:**
  - `cf_common.py` — credential loader (in-memory only from `~/.tracecheck-secrets/cloudflare-aig.env`), redactor, and Cloudflare REST / Gateway HTTP helpers (`create_gateway()` fixed post-review to default to `authentication=True`).
  - `run_probes.py` — reproducible script covering the 7 endpoint/auth `probe_*` requests (added post-review for reproducibility; **not** re-run against live traffic; in the original run those 7 probes were sent interactively prior to `run_tests.py` and their raw HTTP response bodies were not saved on disk).
  - `run_tests.py` — 15-case main suite (endpoints, streaming with/without `include_usage`, reasoning models, non-stream & stream gateway cache MISS/HIT), plus log & GraphQL capture (`--create-gateway`, `--delete-gateway`). Updated post-review to record `sampleInterval` in GraphQL queries and `reasoning_field`/`reasoning_fields` in parsed outputs.
  - `run_prefix_cache_probe.py` — 2-request upstream prefix-caching probe on `@cf/google/gemma-4-26b-a4b-it` (`cf-aig-skip-cache: true`, `x-session-affinity`).
  - `fetch_final_telemetry.py` — snapshots complete REST logs and GraphQL analytics (updated post-review to also run `requestId_in` checks for any missing IDs).
  - `query_graphql_missing.py` — read-only GraphQL diagnostic script saving `dimensions.sampleInterval`, `requestId_in` lookup, and schema introspection (`Sum` + `Dimensions` fields) with zero inference traffic.
  - `analyze_results.py` — reconciles response `usage` truth vs REST logs vs GraphQL analytics vs published Workers AI pricing.
  - Redacted data captures: `results_raw.json`, `prefix_cache_raw.json`, `telemetry_snapshot.json`, `graphql_missing_check.json`.

---

## 2. Scenario Comparison Table

All 24 gateway requests were matched deterministically to their REST log and GraphQL analytics rows via `cf-aig-log-id` (`requestId`).
**Truth** = the `usage` object in the HTTP response returned by Workers AI (`prompt_tokens` / `completion_tokens` / `neurons`), and `truth_cost = neurons * $0.011 / 1000`.

> **Data provenance note (`†`):** For the 10 uncached `200`s and 2 cached `HIT`s from `run_tests.py` (`results_raw.json`) and `run_prefix_cache_probe.py` (`prefix_cache_raw.json`), `Response usage Truth` comes directly from the saved HTTP response bodies. For the 7 earlier interactive `probe_*` requests (4 uncached `200`s marked `†` below, plus 3 `401`s in §2.2), raw HTTP response bodies were not saved on disk; the `usage` / `neurons` figures shown for those 4 `†` rows come from the REST log `usage_metadata` captured in `telemetry_snapshot.json` (independent review in `REVIEW.md` separately verified 1:1 response-vs-REST alignment on `/ai/v1/chat/completions` and `/compat/chat/completions`).

### 2.1 Successful Requests (`HTTP 200` — 16 requests: 14 `MISS` + 2 `HIT`)

| Scenario (case id) | Endpoint Path | Model | Mode / Cache | Response `usage` Truth (in / out / neurons) | REST Log (`tokens_in` / `tokens_out` / `cached` / `cost`) | GraphQL Analytics (`tokensIn` / `tokensOut` / `cachedTokensIn` / `cost`) | Truth Cost (`neurons × 0.011/1000`) | Verdict |
|---|---|---|---|---|---|---|---|---|
| `probe_rest_v1_chat` `†` | `/ai/v1/chat/completions` (`cf-aig-gateway-id`) | `granite-4.0-h-micro` | non-stream / `MISS` | 36 / 2 / `0.075816` *(from REST log `†`)* | 36 / 2 / `false` / `$8.3398e-7` | **MISSING** (absent ~8 min and ~29 min later) | `$8.3398e-7` | ⚠️ REST cost formula exact; **missing from GraphQL** |
| `probe_compat_chat` `†` | `/compat/chat/completions` | `granite-4.0-h-micro` | non-stream / `MISS` | 36 / 2 / `0.075816` *(from REST log `†`)* | 36 / 2 / `false` / `$8.3398e-7` | **MISSING** (absent ~8 min and ~29 min later) | `$8.3398e-7` | ⚠️ REST cost formula exact; **missing from GraphQL** |
| `probe_workersai_v1_chat` `†` | `/workers-ai/v1/chat/completions` | `granite-4.0-h-micro` | non-stream / `MISS` | 32 / 10 / `0.150916` *(from REST log `†`)* | 32 / 10 / `false` / `$1.6601e-6` | 32 / 10 / 0 / `$1.6601e-6` | `$1.6601e-6` | ✅ REST & GraphQL exact match (`†` no saved response body) |
| `probe_rest_ai_run` `†` | `/ai/run/@cf/...` (`cf-aig-gateway-id`) | `granite-4.0-h-micro` | non-stream / `MISS` | 32 / 10 / `0.150916` *(from REST log `†`)* | 32 / 10 / `false` / `$1.6601e-6` | 32 / 10 / 0 / `$1.6601e-6` | `$1.6601e-6` | ✅ REST & GraphQL exact match (`†` no saved response body) |
| `workersai_v1_granite_stream_usage` | `/workers-ai/v1/chat/completions` | `granite-4.0-h-micro` | stream (`include_usage=true`) / `MISS` | 39 / 13 / `0.192183` | 39 / 13 / `false` / `$2.1140e-6` | 39 / 13 / 0 / `$2.1140e-6` | `$2.1140e-6` | ✅ Exact match |
| `workersai_v1_granite_stream_no_usage` | `/workers-ai/v1/chat/completions` | `granite-4.0-h-micro` | stream (no `stream_options`) / `MISS` | 38 / 9 / `0.150008` | 38 / 9 / `false` / `$1.6501e-6` | 38 / 9 / 0 / `$1.6501e-6` | `$1.6501e-6` | ✅ Exact match (Workers AI still emits usage) |
| `rest_airun_granite_stream` | `/ai/run/@cf/...` (`cf-aig-gateway-id`) | `granite-4.0-h-micro` | native SSE stream / `MISS` | 38 / 8 / `0.139850` | 38 / 8 / `false` / `$1.5383e-6` | 38 / 8 / 0 / `$1.5383e-6` | `$1.5383e-6` | ✅ Exact match (no double-count of per-token SSE chunks) |
| `compat_gptoss20b_reasoning_nonstream` | `/compat/chat/completions` | `gpt-oss-20b` | non-stream, reasoning / `MISS` | 84 / 30 (incl. reasoning) / `2.345452` | 84 / 30 / `false` / `$2.5800e-5` | 84 / 30 / 0 / `$2.5800e-5` | `$2.5800e-5` | ⚠️ Cost & total out exact; **no reasoning breakdown** |
| `compat_gptoss20b_reasoning_stream` | `/compat/chat/completions` | `gpt-oss-20b` | stream (`include_usage=true`), reasoning / `MISS` | 84 / 19 (incl. reasoning) / `2.045452` | 84 / 19 / `false` / `$2.2500e-5` | 84 / 19 / 0 / `$2.2500e-5` | `$2.2500e-5` | ⚠️ Cost & total out exact; **no reasoning breakdown** |
| `compat_gemma4_reasoning_nonstream` | `/compat/chat/completions` | `gemma-4-26b-a4b-it` | non-stream, 100% reasoning (`content=""`) / `MISS` | 33 / 200 (all reasoning) / `5.754546` | 33 / 200 / `false` / `$6.3300e-5` | 33 / 200 / 0 / `$6.3300e-5` | `$6.3300e-5` | ⚠️ Cost & total out exact; **no reasoning breakdown** |
| `cache_nonstream_miss` | `/compat/chat/completions` | `granite-4.0-h-micro` | non-stream, `cf-aig-cache-ttl: 300` / `MISS` | 55 / 2 / `0.105108` | 55 / 2 / `false` / `$1.1562e-6` | 55 / 2 / 0 / `$1.1562e-6` | `$1.1562e-6` | ✅ Exact match |
| `cache_nonstream_hit` | `/compat/chat/completions` | `granite-4.0-h-micro` | non-stream, `cf-aig-cache-ttl: 300` (same metadata, +3 s) / **`HIT`** | 55 / 2 / `0.105108` *(replayed body)* | **0 / 0 / `true` / `$0`** (`usage_metadata: null`) | **0 / 0 / 0 / `$0`** (`cached: 1`, `cachedRequests: 1`) | `$0` (cache hit) | ⚠️ Cost `$0` & `cached=true` exact; **tokens zeroed (even `cachedTokensIn=0`) & body replays stale `usage`** |
| `cache_stream_miss` | `/compat/chat/completions` | `granite-4.0-h-micro` | stream (`include_usage=true`), `ttl: 300` / `MISS` | 53 / 2 / `0.102025` | 53 / 2 / `false` / `$1.1223e-6` | 53 / 2 / 0 / `$1.1223e-6` | `$1.1223e-6` | ✅ Exact match |
| `cache_stream_hit` | `/compat/chat/completions` | `granite-4.0-h-micro` | stream (`include_usage=true`), `ttl: 300` (same metadata, +3 s) / **`HIT`** | 53 / 2 / `0.102025` *(replayed SSE)* | **0 / 0 / `true` / `$0`** (`usage_metadata: null`) | **0 / 0 / 0 / `$0`** (`cached: 1`, `cachedRequests: 1`) | `$0` (cache hit) | ⚠️ Streaming cached! Cost `$0` & `cached=true`; **tokens zeroed (`cachedTokensIn=0`) & SSE replays stale `usage`** |
| `prefix_cache_cold` | `/compat/chat/completions` | `gemma-4-26b-a4b-it` | non-stream, `skip-cache=true`, 4.3k prompt / `MISS` | 4359 / 32 (`cached_tokens: 0`) / `40.5000` | 4359 / 32 / `false` / `$4.4550e-4` | 4359 / 32 / 0 / `$4.4550e-4` | `$4.4550e-4` | ✅ Exact match |
| `prefix_cache_warm` | `/compat/chat/completions` | `gemma-4-26b-a4b-it` | non-stream, same prefix + `x-session-affinity` / `MISS` | 4360 / 32 (`cached_tokens: 0`) / `40.5091` | 4360 / 32 / `false` / `$4.4560e-4` | 4360 / 32 / 0 / `$4.4560e-4` | `$4.4560e-4` | ✅ Exact match (upstream prefix cache did not activate) |

### 2.2 Error Requests (`HTTP 401` / `403` — 8 requests)

| Group | Count | Endpoint Path(s) | Model | HTTP Status | REST Log (`tokens_in` / `tokens_out` / `cost`) | GraphQL Analytics (`count` / `erroredRequests` / `cost`) | Notes |
|---|---|---|---|---|---|---|---|
| Legacy native gateway path probes `†` | 3 | `/workers-ai/@cf/meta/llama-3.1-8b-instruct-fp8-fast`, `/workers-ai/@cf/ibm-granite/granite-4.0-h-micro` | `llama-3.1-8b-instruct-fp8-fast` (1), `granite-4.0-h-micro` (2) | `401` | 0 / 0 / `$0` (3/3 logged) | 3 / 3 / `$0` | Interactive probes (`†` raw bodies not saved in `results_raw.json`; exact body confirmed in `REVIEW.md`: `{"result":null,"success":false,"errors":[{"code":10000,"message":"Authentication error"}],"messages":[]}`) |
| Meta Llama 3.2 license-gated cases | 5 | `/compat/chat/completions` (3), `/workers-ai/v1/chat/completions` (1), `/ai/run/@cf/...` (1) | `llama-3.2-11b-vision-instruct` | `403` | 0 / 0 / `$0` (5/5 logged) | 5 / 5 / `$0` | Exact body on `/ai/run`: `code: 5016`, `AiError: Model Agreement: Prior to using this model, you must submit the prompt 'agree'...` |

### 2.3 Totals Reconciliation (All 24 Requests)

| Source | Stored Requests | Cached Requests | Errored Requests | Total Input Tokens | Total Output Tokens | Total Cost (USD) |
|---|---|---|---|---|---|---|
| **Response Truth (14 uncached `200`s; 10 saved responses + 4 `†` REST-log-sourced probes)** | 14 uncached (+2 HIT +8 err = 24) | 2 | 8 | 9,279 | 371 | `$0.001015269` |
| **AI Gateway REST Logs (`/logs`)** | **24 / 24** (0 duplicates) | 2 | 8 | **9,279** (1.000×) | **371** (1.000×) | **`$0.001015269`** (1.000×) |
| **AI Gateway GraphQL Analytics (`aiGatewayRequestsAdaptiveGroups`)** | **22 / 24** (**2 dropped**) | 2 | 8 | **9,207** (0.992×, −72) | **367** (0.989×, −4) | **`$0.001013601`** (0.998×, −`$1.668e-6`) |

---

## 3. Findings

### Finding 1 — REST Logs match Workers AI response `usage` and Neuron-derived cost to 16 significant digits across all uncached non-streaming and streaming paths (**measured**)

- Across all 10 uncached `HTTP 200` requests with saved response bodies (`results_raw.json` + `prefix_cache_raw.json`, covering `/compat/chat/completions`, `/workers-ai/v1/chat/completions`, and `/ai/run/@cf/...` + `cf-aig-gateway-id`, both streaming and non-streaming), `GET /accounts/{account_id}/ai-gateway/gateways/tracecheck/logs` recorded **zero duplicates (24/24 total logs)** and exact 1:1 token counts (`tokens_in == prompt_tokens`, `tokens_out == completion_tokens`). The 4 additional interactive `probe_*` `200`s (including `/ai/v1/chat/completions` + `cf-aig-gateway-id`, whose raw response bodies were not saved on disk) likewise recorded exact `cost == neurons * $0.011 / 1000` in REST logs, and independent review (`REVIEW.md`) confirmed 1:1 response-vs-REST alignment on `/ai/v1/chat/completions` and `/compat/chat/completions` across 8/8 uncached `200`s.
- Cost calculation is strictly `neurons * $0.011 / 1000` (exact to IEEE-754 floating-point precision on every single request; max relative error `2.14e-16` across aligned requests). Examples:
  - `compat_gptoss20b_reasoning_nonstream`: `2.3454522 * 0.011 / 1000 = $2.57999742e-05`, matching published token pricing `(84 * $0.20 + 30 * $0.30) / 1e6 = $2.58e-05`.
  - `compat_gemma4_reasoning_nonstream`: `5.75454568862915 * 0.011 / 1000 = $6.330000257492066e-05`, matching `(33 * $0.10 + 200 * $0.30) / 1e6 = $6.33e-05`.
  - `granite-4.0-h-micro`: `cost` matches `neurons * 0.011 / 1000` exactly (within ~0.2% of the rounded `$0.017 / $0.112` per-M-token webpage summary because Workers AI computes exact fractional neuron weights: `0.00154166...` neurons/in-token and `0.01015833...` neurons/out-token, observable directly in the per-token SSE chunks of `rest_airun_granite_stream`).
- For native `/ai/run/@cf/...` SSE streaming (`rest_airun_granite_stream`), Workers AI emits per-token incremental `usage` objects on every chunk (`{38, 0}`, eight `{0, 1}` chunks, `{0, 0}`, then the final cumulative `{38, 8}` summary). AI Gateway correctly records only the final cumulative summary (`tokens_in: 38, tokens_out: 8`), avoiding double-counting.
- On Workers AI `/workers-ai/v1/chat/completions` streaming **without** `stream_options: {"include_usage": true}` (`workersai_v1_granite_stream_no_usage`), Workers AI still emitted the final `usage` chunk (`38/9`), and AI Gateway captured it accurately (note: this is a Workers AI upstream behavior; third-party providers that omit usage without `include_usage` were not tested).

### Finding 2 — GraphQL Analytics intermittently omitted 2 of 24 requests (2 of 14 uncached `200`s) despite `sampleInterval = 1`, with no backfill ~29 minutes later (**measured on original run; intermittent — not reproduced on fresh gateway in review**)

- In `telemetry_snapshot.json` (captured at `23:34:59Z`, nearly 8 minutes after the requests completed, and after **21** subsequent requests sent between `23:27:29Z` and `23:32:27Z` had already appeared in GraphQL), `aiGatewayRequestsAdaptiveGroups` contained **22** rows instead of **24**.
- Both missing rows were successful `HTTP 200` interactive probe requests sent back-to-back at `23:27:07Z–08Z` (their raw HTTP response bodies were not saved in `results_raw.json`, so the token/neuron figures below come from their REST log `usage_metadata` in `telemetry_snapshot.json`):
  - `01a233ee-f4b0-7347-b932-131b6ab73fa5` (`probe_rest_v1_chat`, `/ai/v1/chat/completions`, `36 in / 2 out / 0.075816 neurons / $8.3398e-7`)
  - `01a233ee-f882-72e6-9f30-d3b7bdbd42d5` (`probe_compat_chat`, `/compat/chat/completions`, `36 in / 2 out / 0.075816 neurons / $8.3398e-7`)
- **Saved follow-up verification (`graphql_missing_check.json`, via read-only `query_graphql_missing.py`, **measured**):** Although `sampleInterval` and `requestId_in` were not saved in the original `telemetry_snapshot.json`, querying historical GraphQL analytics for `gateway: "tracecheck"` at `23:56Z` (**~29 minutes** after the requests, and after the gateway was deleted; also independently confirmed ~20 minutes after the requests in `REVIEW.md`) proved:
  - `tracecheck` still returned **22** rows (the 2 dropped rows were **not backfilled**).
  - All 22 present rows reported `dimensions.sampleInterval = 1` (`distinct_sample_intervals: [1]`).
  - Querying `aiGatewayRequestsAdaptiveGroups` directly by `requestId_in: ["01a233ee-f4b0-7347-b932-131b6ab73fa5", "01a233ee-f882-72e6-9f30-d3b7bdbd42d5"]` across a 24-hour window (`2026-12-01T00:00:00Z`–`2026-12-02T00:00:00Z`) without any `gateway` filter still returned `[]`.
- Both requests existed in REST `/logs` with normal metadata and identical shape to requests that did appear in GraphQL.
- **Intermittent behavior (**measured** in independent review):** Creating a fresh gateway (`tracecheck-review`) and immediately sending the same two endpoint paths (`/ai/v1/chat/completions` and `/compat/chat/completions`) during independent review produced **10/10** rows in GraphQL (`sampleInterval = 1`). Thus the drop is **intermittent**, not deterministic.
- **Cause (**inferred**):** Intermittent/transient drop in the asynchronous analytics ingestion pipeline rather than adaptive sampling (`sampleInterval = 1`) or temporary lag (21 later requests appeared and the 2 rows were still absent ~29 minutes later). An initial hypothesis linking the drop to newly created gateways is weak and not supported by the data: the very first request sent after `tracecheck` creation (`23:25:39Z`, `probe_native_llama`, 401) **did** appear in GraphQL, and immediate post-creation requests on a fresh gateway during review all appeared. Nonetheless, users reconciling spend solely via GraphQL Analytics rather than REST Logs can observe silent intermittent undercounts.

### Finding 3 — Gateway Cache (`cf-aig-cache-ttl`) works for both non-streaming and streaming under identical metadata + pause and logs `$0` cost, but zeroes out all token fields (including GraphQL `cachedTokensIn`/`cachedTokensOut`) and replays raw upstream `usage` to clients (**measured**)

- **Conditions for HIT (**measured**):** In `run_tests.py`, both `cache_nonstream_hit` (latency `175.0 ms` vs `808.1 ms` MISS) and `cache_stream_hit` (`51.6 ms` vs `635.4 ms` MISS) returned `cf-aig-cache-status: HIT` when repeating the exact same request payload with `cf-aig-cache-ttl: 300`, **identical `cf-aig-metadata`**, and a **~3-second pause (`sleep 3`)** between the MISS and HIT requests.
- **Cache-miss caveat with changed `cf-aig-metadata` / immediate retry (**measured** in independent review; cause **inferred/undetermined**):** During independent review (`REVIEW.md`), repeating the same prompt and `cf-aig-cache-ttl: 300` with a **different `cf-aig-metadata`** and **<1 s interval** returned `MISS` (and incurred full upstream billing) on both non-streaming and streaming calls; repeating the non-streaming call ~24 s later with the **same `cf-aig-metadata`** returned `HIT`. Because both `cf-aig-metadata` and elapsed time changed simultaneously, it is undetermined whether `cf-aig-metadata` participates in the cache key or cache writes have a brief propagation delay. (Streaming `HIT` was not independently re-triggered in review, though evidenced by `cf-aig-cache-status: HIT`, `51.6 ms` latency, and `$0` log in `results_raw.json`.)
- **Gateway side (accurate cost, zeroed token accounting):**
  - REST Logs recorded `cached: true`, `cost: 0`, `tokens_in: 0`, `tokens_out: 0`, `usage_metadata: null` on both HITs.
  - GraphQL Analytics recorded `cached: 1`, `cachedRequests: 2`, `cost: 0`, `tokensIn: 0`, `tokensOut: 0`, `totalTokens: 0`, **`cachedTokensIn: 0`**, **`cachedTokensOut: 0`**, `usageMetadataRaw: ""`.
  - Consequently, even though GraphQL exposes `cachedTokensIn` and `cachedTokensOut` sum fields, AI Gateway did **not** populate them for gateway cache hits (both stayed `0` across 108 cached input tokens and 4 cached output tokens).
- **Client / SDK instrumentor trap (**measured** response replay, **inferred** SDK impact):**
  - The HTTP body returned on both `cache_nonstream_hit` and `cache_stream_hit` was a byte-for-byte replay of the MISS response, including the original `id` (`id-1796167806631` on `cache_nonstream_hit`, `id-1796167810089` on `cache_stream_hit`) and the original `usage` object (`prompt_tokens: 55, completion_tokens: 2, neurons: 0.1051...` and `53 / 2 / 0.1020...`).
  - **Inferred:** Any client-side OpenAI SDK telemetry / OTel instrumentor (`openllmetry`, `openinference`, etc.) that reads `response.usage` without inspecting the `cf-aig-cache-status: HIT` response header will double-count tokens and spend for every AI Gateway cache hit.

### Finding 4 — Reasoning tokens are included in `completion_tokens` / `tokens_out` and billed accurately, but neither Workers AI nor AI Gateway exposes any reasoning-token breakdown (**measured**)

- On `@cf/openai/gpt-oss-20b` non-streaming (`compat_gptoss20b_reasoning_nonstream`, `reasoning_effort: "low"`), the model returned its reasoning chain in **`message.reasoning_content`** (with **no** `message.reasoning` key — verified directly in `results_raw.json` `log_details["01a233f1-7c89-7057-9dee-06a584f21ec9"]` `response_head` and confirmed in independent review) alongside `content: "437"` (`completion_tokens: 30`).
- On `@cf/openai/gpt-oss-20b` streaming (`compat_gptoss20b_reasoning_stream`, `content: "408"`, `completion_tokens: 19`) and `@cf/google/gemma-4-26b-a4b-it` non-streaming (`compat_gemma4_reasoning_nonstream`, `max_tokens: 200`, `content: ""` — all 200 tokens spent in reasoning, `completion_tokens: 200`), reasoning text was captured via `delta.reasoning_content` / `delta.reasoning` and `message.reasoning_content` / `message.reasoning` (`run_tests.py` checked both keys into `reasoning_preview` without recording the winning key name for those two cases; updated post-review to save `reasoning_field`/`reasoning_fields`).
- In all three reasoning cases:
  - Response `usage` contained only `prompt_tokens`, `completion_tokens`, `total_tokens`, `prompt_tokens_details: {"cached_tokens": 0}`, and `neurons` — **no `completion_tokens_details` or `reasoning_tokens` field**.
  - AI Gateway REST Logs recorded `tokens_out` equal to total `completion_tokens` (including reasoning) and exact cost (`1.000×` truth).
  - GraphQL schema introspection of `AccountAiGatewayRequestsAdaptiveGroupsSum` (19 fields) and `AccountAiGatewayRequestsAdaptiveGroupsDimensions` (41 fields) — saved in `graphql_missing_check.json` — confirmed **0 of 60 fields** contain `reason` or `think` (no `reasoningTokens` field exists in AI Gateway GraphQL analytics).

### Finding 5 — Authentication and routing pitfalls on new gateways (`HTTP 403` WAF block, enforced `authentication: true` with `HTTP 400` code `7001`, `HTTP 401` on legacy `/workers-ai/@cf/...`, and Meta Llama `403` license gate) (**measured**)

- **Default Python `urllib` User-Agent blocked (`HTTP 403`):** Sending requests to `gateway.ai.cloudflare.com` with Python's default `User-Agent` returned a non-JSON Cloudflare edge `403` before reaching AI Gateway (no `cf-aig-*` headers, not logged). Setting `User-Agent: curl/8.7.1` bypassed this immediately.
- **New gateways enforce `authentication: true` (`HTTP 400` code `7001` if set to `false`):**
  - Omitting `authentication` in `POST /accounts/{account_id}/ai-gateway/gateways` (as done when creating `tracecheck` prior to `run_tests.py`) causes Cloudflare to set `"authentication": true` automatically.
  - Explicitly sending `"authentication": false` (which the original `cf_common.create_gateway()` default did) is rejected with **`HTTP 400`**, `code 7001`: `"New gateways must have authentication enabled. Set authentication to true."` (measured during independent review; `cf_common.create_gateway()` has been fixed to default to `authentication=True`).
- **Legacy `/workers-ai/@cf/...` path returned `HTTP 401`:** Three probes to `https://gateway.ai.cloudflare.com/v1/{account_id}/tracecheck/workers-ai/@cf/...` (both with `Authorization` + `cf-aig-authorization`, and with `cf-aig-authorization` alone) returned `HTTP 401` with exact body:
  `{"result":null,"success":false,"errors":[{"code":10000,"message":"Authentication error"}],"messages":[]}` (confirmed in independent review).
  Yet the exact same token immediately succeeded (`HTTP 200`) on `/workers-ai/v1/chat/completions`, `/compat/chat/completions`, `/ai/v1/chat/completions` + `cf-aig-gateway-id`, and `/ai/run/@cf/...` + `cf-aig-gateway-id`. (**Inferred:** the token had `AI Gateway Edit` + `Workers AI Read+Edit` rather than a dedicated `AI Gateway Run` token, or the legacy `/workers-ai/@cf/...` proxy route strips/misroutes `Authorization` under authenticated gateways.)
- **Meta Llama 3.2 license gate (`HTTP 403`):** All 5 requests to `@cf/meta/llama-3.2-11b-vision-instruct` returned `HTTP 403`, logged as `tokens_in: 0, tokens_out: 0, cost: 0`. On `/ai/run/@cf/...`, the exact measured error was `{"code": 5016, "message": "AiError: Model Agreement: Prior to using this model, you must submit the prompt 'agree'..."}`; on `/compat/chat/completions`, the saved log `response_head` directly confirmed the identical error (`{"name":"AiError","internalCode":5016,"httpCode":403,"message":"AiError: Model Agreement: ..."}`, 1,165 bytes).

### Finding 6 — GraphQL Analytics requires `datetime` in `dimensions` when ordering by `datetime_ASC` (**measured**), and exhibits minute-scale ingestion lag (**upper bound measured; ~2–3 min estimate inferred**)

- **Exact GraphQL `orderBy` error (**measured**, saved in `results_raw.json` and confirmed in review):** Requesting `orderBy: [datetime_ASC]` without including `datetime` in `dimensions` fails with:
  `"cannot order by datetime: it is neither aggregated, nor a dimension"` (`code: "syntax"`).
- **Ingestion latency:**
  - **REST `/logs` (**measured**):** Requests appeared within seconds (`prefix_cache_raw.json` captured both prefix-cache logs after a 6 s sleep; `results_raw.json` captured all 22 logs after a 12 s sleep).
  - **GraphQL `aiGatewayRequestsAdaptiveGroups` (**upper bound measured; exact lag inferred/approximate**):** In `telemetry_snapshot.json` (`captured_utc: 23:34:59Z`), the final requests sent at `23:32:24Z–27Z` were already present, establishing a measured upper bound of **≤2.5 minutes** (independent review observed 10/10 rows present by ~4.5 minutes). The ~2–3 minute lag figure is **approximate / inferred**, because no pre-appearance empty GraphQL poll timestamps were saved on disk (the earlier GraphQL call in `results_raw.json` at `23:30:33Z` failed with the `orderBy` syntax error above).

---

## 4. Limits of the Test

1. **Workers AI upstream only:** Per scope, third-party upstream providers (OpenAI, Anthropic, Google Gemini via BYOK or Unified Billing) were not tested. As a result, Anthropic 5m/1h prompt cache writes, OpenAI `cached_tokens > 0` / `reasoning_tokens > 0` parsing from OpenAI's own API, and Gemini `thoughtsTokenCount` handling in AI Gateway were **not measured**.
2. **Upstream prefix caching did not activate:** Although `@cf/google/gemma-4-26b-a4b-it` lists cached input pricing (`$0.05/M`), our 2-request ~4,359-token shared-prefix probe with `x-session-affinity` returned `prompt_tokens_details.cached_tokens: 0` on both cold and warm calls. Therefore, AI Gateway's handling of non-zero upstream `input_cached_tokens` / GraphQL `cacheReadTokens` on Workers AI could not be measured.
3. **Streaming without upstream `usage`:** Workers AI emitted `usage` on the final SSE chunk even when `stream_options.include_usage` was omitted, so AI Gateway's fallback behavior when an upstream provider genuinely omits streaming `usage` was not exercised.
4. **GraphQL observation window & intermittency:** Historical GraphQL analytics for `tracecheck` remained queryable after gateway deletion; read-only checks ~20 min (`REVIEW.md`) and ~29 min (`graphql_missing_check.json`) after the two missing requests (`23:27:07Z–08Z`) confirmed they were still not backfilled, while 21 later requests had appeared within ≤2.5 minutes. However, the drop was not reproduced on a fresh gateway during review (10/10 rows appeared), and we did not check whether backfill occurs many hours later.
5. **Unsaved raw bodies for initial interactive probes:** The first 7 `probe_*` requests (4 uncached `200`s and 3 `401`s) were sent interactively before `run_tests.py`, so their raw HTTP response bodies were not saved on disk (`run_probes.py` was added post-review for future re-runs without re-sending live traffic).
6. **Cache key vs write-delay ambiguity:** We did not isolate whether differing `cf-aig-metadata` headers or a <1 s retry interval caused the cache MISSes observed during review; both changed simultaneously relative to `run_tests.py`'s identical-metadata + 3 s sleep HIT pair.
7. **Log payload endpoints & small budget:** `GET /logs` and `GET /logs/{id}` returned `request: ""` and `response: ""` alongside `request_size` / `response_size` / `response_head`; we did not separately query `/logs/{id}/request` or `/logs/{id}/response`. With <25 small requests, large-payload limits (25 MB cache limit, 10 MB log limit) and rate limiting (`429` / error `2018`) were not tested.
