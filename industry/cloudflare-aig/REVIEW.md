English | [中文](REVIEW.zh-CN.md)

# Cloudflare AI Gateway (`cloudflare-aig`) — Independent Review (REVIEW)

**Review date:** 2026-12-01 (UTC 23:45–23:52)
**Method:** real provider, response usage as truth (per `PROTOCOL.md` + `CLOUD_PROTOCOL.md`). Upstream is Workers AI only.
**Reviewed file:** `RESULT.md` (unmodified).
**Review gateway:** `tracecheck-review` (only this one; no other account resources touched; no credits purchased).

## 0. Review Process and Resource Cleanup

- At review start, `GET /ai-gateway/gateways` returned an empty list: **the original agent's `tracecheck` gateway no longer exists** (consistent with RESULT's "deleted, 0 remaining").
- Created `tracecheck-review` and sent **10 inference requests** (cap 10): 8 uncached 200s, 1 cache HIT, 1 401 probe. All were small `granite-4.0-h-micro` / `gpt-oss-20b` requests totaling **2.6583 neurons** (~$2.92e-5 equivalent, all within the 10,000 free daily neurons).
- At the end, `DELETE /ai-gateway/gateways/tracecheck-review` → `HTTP 200`; listing then returned `[]`. **`tracecheck-review` is deleted, and the account currently has no AI Gateway gateways.**
- Also ran read-only GraphQL queries: analytics for the original `tracecheck` gateway remain queryable after gateway deletion (see Finding 2).

### Review Request Breakdown (response usage = truth)

| Request | Path | Mode | Response usage (in/out/neurons) | REST log (in/out/cached/cost) | GraphQL (in/out/cached/cost) | Verdict |
|---|---|---|---|---|---|---|
| r1 | `/ai/v1/chat/completions` + `cf-aig-gateway-id` | Non-streaming | 35/2/0.074275 | 35/2/false/8.1702e-7 | 35/2/0/8.1702e-7 | Match |
| r2 | `/compat/chat/completions` | Non-streaming | 37/2/0.077358 | 37/2/false/8.5094e-7 | 37/2/0/8.5094e-7 | Match |
| r3 | `/compat` + `cf-aig-cache-ttl: 300` | Non-streaming MISS | 39/2/0.080441 | 39/2/false/8.8486e-7 | 39/2/0/8.8486e-7 | Match |
| r4 | Same prompt as r3, different `cf-aig-metadata`, <1 s gap | Non-streaming **MISS** | 39/2/0.080441 | 39/2/false/8.8486e-7 | Same as left | Cache miss (billed) |
| r5 | `/compat` streaming `include_usage` + ttl 300 | MISS | 38/2/0.078900 | 38/2/false/8.6790e-7 | Same as left | Match |
| r6 | Same prompt as r5, different metadata, <1 s gap | Streaming **MISS** | 38/2/0.078900 | 38/2/false/8.6790e-7 | Same as left | Cache miss (billed) |
| r7 | `/compat` `gpt-oss-20b`, `reasoning_effort: low` | Non-streaming | 82/19/2.009089 | 82/19/false/2.2100e-5 | 82/19/0/2.2100e-5 | Match; no reasoning split |
| r8 | `/workers-ai/@cf/ibm-granite/granite-4.0-h-micro` (legacy native path) | — | 401 | 0/0/$0, logged | erroredRequests 1 | Matches RESULT |
| r9 | `/workers-ai/v1/chat/completions` streaming, no `stream_options` | — | 37/12/0.178941 | 37/12/false/1.9684e-6 | 37/12/0/1.9684e-6 | Match (still emits usage) |
| r10 | Identical to r3 (same metadata), ~24 s later | Non-streaming **HIT** | Replays 39/2/0.080441, body `id` matches r3 | 0/0/**true**/$0, `usage_metadata: null` | 0/0/cached=1/$0, `cachedTokensIn=0` | Matches RESULT |

Review totals (8 uncached 200s): REST = GraphQL = response truth = **345 in / 43 out / $2.92418e-5**, with max relative error **0** for `cost == neurons × 0.011/1000`. All 10/10 GraphQL rows appeared (on the 2nd query, ~4.5 min after requests), all with `sampleInterval = 1`.

## 1. Claim-by-Claim Verdicts

### Header / Quota / Summary Table (§2.3) Math — **CONFIRMED**

Independently recomputed from `telemetry_snapshot.json`:
- REST logs: 24 rows (200×16, 401×3, 403×5, cached 2), tokens 9,279 / 371, total cost `0.0010152689`, equal to **92.2972 neurons** (0.92% of daily quota). Matches RESULT completely.
- GraphQL `byModelCached`: count 22, 9,207 / 367, cost `0.0010136010`, cachedRequests 2, erroredRequests 8. The difference −72 / −4 / −1.668e-6 equals the exact sum of the two missing requests (each 36/2/8.3398e-7). Correct.
- Price cross-check: gpt-oss `(84×0.20+30×0.30)/1e6 = 2.58e-5`; gemma `(33×0.10+200×0.30)/1e6 = 6.33e-5`; review r7 `82×18182/1e6 + 19×27273/1e6 = 2.00909 neurons`, matching the response exactly. Correct.

### Finding 1 (REST logs match response usage/neurons exactly) — **CONFIRMED**

- Original data: aligning response usage in `results_raw.json` with the snapshot by log id shows all 11 alignable uncached 200s match 1:1 on tokens and neurons. Max error of `cost` vs. `neurons×1.1e-5` is **2.14e-16** (the "~16 significant digits" claim holds).
- Review run: 8/8 uncached 200s match 1:1 in REST with no duplicates (10 requests → 10 log rows). r9 confirms Workers AI still returns usage without `include_usage`, and the gateway records it accurately.
- Not re-tested: per-token usage deduplication on native `/ai/run` SSE (budget limit).

### Finding 2 (GraphQL dropped 2/24 rows with `sampleInterval = 1`) — **CONFIRMED (original data) / NOT REPRODUCED (new run)**

- **Original data still missing:** A read-only query after 23:47 (~20 min after the original requests, with the original gateway already deleted) for `gateway:"tracecheck"` in the 23:00 hour still returns **22 rows**, 9,207 / 367 / $0.0010136010, with `sampleInterval` values `{1}` only. Querying the two missing IDs via `requestId_in` (no gateway filter, 24h window) returns `[]`. The original agent's factual statement holds, now with added evidence that rows still were not backfilled after ~20 min.
- **Not reproduced in new run:** Both paths sent immediately after creating the new gateway (r1 `/ai/v1`, r2 `/compat`) appeared in GraphQL, 10/10 complete. This loss is intermittent, not deterministic.
- **Details needing correction:**
  - "after 19 subsequent requests sent between 23:27:29Z and 23:32:27Z" is wrong: there are actually **21** REST log rows in that window.
  - "Cause (inferred): ... shortly after gateway creation" has weak evidence: the very first request after gateway creation (the 23:25:39 401 probe `probe_native_llama`) **did appear** in GraphQL, and every request sent immediately after creating the review gateway appeared too.
  - Neither the `sampleInterval = 1` query nor the `requestId_in` query is **saved in any script or JSON** (grep returns nothing), yet RESULT labels them measured. This review confirmed both independently, but RESULT should save the queries and outputs.
  - The two missing requests are `probe_*` cases that are **not in `run_tests.py` and whose response bodies are not in `results_raw.json`**. Their "Response usage truth" (36/2/0.075816) actually came only from the REST log, not from the response itself.

### Finding 3 (Gateway cache: $0, tokens zeroed, replays original usage) — **Non-streaming CONFIRMED; streaming NOT REPRODUCED**

- Non-streaming: r10 returned `cf-aig-cache-status: HIT` in 114.5 ms (vs. 544 ms on MISS), with the same body `id` as r3 (`id-1796168763495`), and replayed `usage` 39/2/0.0804 verbatim. REST logged `cached: true, tokens 0/0, cost 0, usage_metadata: null`; GraphQL logged `cached=1, cachedRequests=1, tokensIn/Out=0, cachedTokensIn/Out=0, cost=0`. Matches RESULT completely.
- Streaming: r6 missed cache (see below), so streaming HIT was not re-tested. In the original `results_raw.json`, `cache_stream_hit` indeed had response header `HIT` and log values 0/0/$0, so the original claim has raw evidence.
- **New finding (measured symptom, inferred cause):** r4/r6 used the same prompt and ttl as r3/r5, but different `cf-aig-metadata` and were sent immediately after (<1 s). Both were **MISS and billed**. The original agent's HIT cases used identical metadata and slept 3 s between requests. Because two variables changed together, we cannot tell whether metadata is part of the cache key or whether cache writes have propagation delay. RESULT should state the hit conditions; otherwise readers may assume any two identical prompts hit the cache.

### Finding 4 (Reasoning counted in `completion_tokens`, no split field) — **CONFIRMED (minor fix)**

- r7: response usage contains only `prompt_tokens / completion_tokens / total_tokens / prompt_tokens_details.cached_tokens / neurons`, with no `completion_tokens_details` / `reasoning_tokens`. REST `tokens_out=19` equals `completion_tokens`. Across all 60 fields on GraphQL's Sum and Dimensions types, none contains `reason` or `think`.
- Correction: the gpt-oss-20b non-streaming response message used key `reasoning_content` (**no** `reasoning` key). RESULT wrote `message.reasoning`. The original `results_raw.json` saved only `reasoning_preview`, so the original key name cannot be checked. RESULT should state the actual field name, or write `reasoning` / `reasoning_content`.
- Not re-tested: gemma-4 100% reasoning case.

### Finding 5 (Auth / routing pitfalls) — **Partially CONFIRMED, partially WRONG (reproducibility)**

- Legacy path `/workers-ai/@cf/...` returned 401 with the exact body quoted in RESULT: `{"result":null,"success":false,"errors":[{"code":10000,"message":"Authentication error"}],"messages":[]}`. The same token returned 200 on `/compat`, `/workers-ai/v1`, and `/ai/v1`. **CONFIRMED.**
- "Forced to `true` when `authentication` is omitted": creating a gateway without that field returned `authentication: true, workers_ai_billing_mode: postpaid, log_management: 100000, DELETE_OLDEST`. **CONFIRMED.**
- **WRONG (script not reproducible):** `cf_common.create_gateway()` defaults to `authentication=False` and **explicitly sends** that field; `run_tests.py --create-gateway` does not override it. Running it returns **HTTP 400**: `code 7001, "New gateways must have authentication enabled. Set authentication to true."`. `gateway_create` in `results_raw.json` is `null`, showing the original gateway was not created by the attached script. RESULT's "Re-run scripts" cannot be re-run as written.
- Not re-tested (budget): edge 403 on default Python UA, Llama 3.2 license 403 (5016).

### Finding 6 (GraphQL `orderBy` error + ~2–3 min delay) — **Error CONFIRMED; delay not precisely re-measured**

- Exact error text confirmed: `cannot order by datetime: it is neither aggregated, nor a dimension` (`code: "syntax"`).
- Delay: my first query (~0.8 min after requests) returned no rows due to a field error in my own query; my second query (~4.5 min) returned all 10/10 rows. Consistent with "minute-scale delay", but the 2–3 min figure was not independently measured here. The original RESULT also saved no timestamp evidence for the delay.

### Other Claims
- Latency figures (808.1/175.0 ms, 635.4/51.6 ms, etc.) match `elapsed_ms` in `results_raw.json`.
- Limitations (§4) are reasonable.

## 2. Conclusion

The core metering findings (REST logs match response usage/neurons/cost exactly; cache hits bill $0 while zeroing tokens and replaying original usage; no reasoning split; GraphQL dropped 2 rows) all hold up, and all math is right. What needs fixing is reproducibility plus a few evidence and wording issues.

**VERDICT: FIX**

Fix list:
1. `cf_common.create_gateway()` defaults to `authentication=False`, which fails with 400 (code 7001). Change the default to `True` or omit the field, and document this exact error in Finding 5. Also explain how the original gateway was actually created (`gateway_create` is `null` in `results_raw.json`).
2. The 7 `probe_*` requests (including the two missing from GraphQL and the three 401s) are not in any script, and their response bodies are not saved. Add the script and raw responses, or state in RESULT that the "truth" for those two rows came from REST logs.
3. Finding 2: change "19 subsequent requests" to **21**; save the `sampleInterval` and `requestId_in` queries and outputs (otherwise do not label them measured); soften the "shortly after gateway creation" inference (the first request after creation was ingested, and the review gateway did not reproduce it); add "still not backfilled after ~20 min", and note the drop is intermittent (10/10 complete on review).
4. Finding 3: state the cache-hit conditions used (same `cf-aig-metadata` + ~3 s gap). In review, identical prompts with different metadata sent back-to-back were MISS and billed; cause undetermined.
5. Finding 4: replace `message.reasoning` with the actual field name (gpt-oss-20b returned `reasoning_content` in review).
6. Finding 6: the 2–3 min delay lacks saved timestamp evidence; add evidence or mark it inferred / approximate.
