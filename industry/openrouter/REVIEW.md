English | [中文](REVIEW.zh-CN.md)

# OpenRouter RESULT.md Independent Cross-Validation (REVIEW)

- Date: 2026-12-01
- Method: real provider, response usage as truth (per `industry/PROTOCOL.md` and `industry/CLOUD_PROTOCOL.md`)
- Reviewer's own clients: `crossval_rerun.py` (independent of `or_common.py`) → `crossval_raw.json`; `crossval_abort.py` → `crossval_abort_raw.json`
- Used only `:free` models with all-zero pricing in `/api/v1/models` (asserted in script): `nvidia/nemotron-3.5-lightning:free`, `baidu/ernie-5.5-flash-preview:free`
- Total inference calls in this review: **7** (cap 10): `free_model_daily_requests.used` moved from `33` → `39` (6 calls in first script) → `40` (1 rerun of aborted stream), matching call count 1:1. Starting count was 33 rather than 25 at the end of RESULT; the extra 8 calls are inferred to come from an earlier review pass (`review_rerun.py` in the directory runs 6 calls + 2 in `review_instr_*.json`, 25 + 6 + 2 = 33, inferred), not from this pass.
- Spend: `usage = 0`, `usage_daily = 0`, `limit_remaining = 0.01` (unchanged before/after). No account changes, no credits added.
- Independently recomputed all ratios and statistics from RESULT's own `raw_*.json`.

## Item-by-Item Verdicts

### Finding 1: response `usage` matches `/generation` `native_tokens_*` 100% — **CONFIRMED** (with one overbroad generalization to narrow)
- Rerun: All 6 completed calls (nemotron short non-streaming, ernie streaming without `stream_options`, ernie long streaming hitting max_tokens, nemotron cache pair, ernie Responses API) matched `/generation` across all 4 fields, with `cost = total_cost = upstream_inference_cost = 0`. Examples: `cv_short_nonstream` usage `23/64/0/64` = native `23/64/0/64`; `cv_cache_hit` `2756/16/2112/16` = native `2756/16/2112/16`; `cv_responses` `35/49/0/32` = native `35/49/0/32`.
- Raw recomputation: 23 Chat Completions + 1 Responses call (`52/120/89` from `raw_recheck.json`) all match; 24/24 hold.
- **WRONG (count)**: RESULT states "14 reasoning calls". In the raw data, calls with `reasoning_tokens > 0` number **16** (15 chat + 1 Responses).
- **Fix 2 (overbroad generalization)**: RESULT states "`reasoning_tokens <= completion_tokens` (OpenAI subset semantics)" as a general rule. In my rerun, `cv_stream_abort` (first attempt, truncated at `max_tokens=1200` with `finish_reason=length`) returned `completion_tokens = 1200` and `reasoning_tokens = 1203`, and `/generation` recorded `native_tokens_completion = 1200`, `native_tokens_reasoning = 1203` (measured). Baidu can therefore exceed `completion_tokens` with `reasoning_tokens` on truncation, so the subset relation does not always hold. RESULT's own 16 samples had no counterexample, so its statement about its own data holds, but it should be narrowed to "held in these samples; a counterexample with reasoning > completion was observed on truncation".

### Finding 2: `tokens_prompt/tokens_completion` (normalized) diverge sharply from native in both directions — **CONFIRMED**
- Rerun: The same 27-char prompt `"Reply with one word: Paris."` on nemotron again gave `tokens_prompt = 7` vs. `native_tokens_prompt = 23` (0.304×, identical to RESULT). A long prompt (16,654-char system prompt) gave `tokens_prompt = 4172` vs. native `2756` (1.514×, an even larger divergence than RESULT's 1.264×). Ernie streaming gave `15 vs 41` (0.366×).
- Raw recomputation confirmed every ratio: 7/32=0.219, 7/23=0.304, 7/17=0.412, 7/9=0.778, 4180/3077=1.358, 4180/3306=1.264, 324/429=0.755, 279/352=0.793, 83/128=0.648, 87/134=0.649, 432/363=1.190, 1/4=0.250.
- **WRONG (minor math error)**: RESULT claims `pchars / tokens_prompt = 3.88–4.00` "across every prompt from 27 to 16,644 characters", but 27/7 = **3.857**, below the stated lower bound. Furthermore, `analyze.py` only computes one long-prompt point, so this range cannot be reproduced by its script. Suggest changing to "~3.86–4.0" and citing the source.

### Finding 3: Full usage is returned automatically without `usage`/`stream_options`; terminal chunk has `choices` length 1 — **CONFIRMED**
- Rerun `cv_stream_noopt` (ernie, streaming, no `stream_options`): received terminal usage event `41/63/0/61`, matching `/generation`. Both final events had `choices_len = 1` and `finish_reason = "stop"`, with usage on the last event—matching RESULT.
- `usage: {include: true}` as a no-op was not rerun; supported by raw data (two runs of `29/8/0/0`).

### Finding 4: On client stream abort, client receives no usage and `/generation` fills `native_tokens_*` with normalized estimates — **CONFIRMED**
- First attempt did not abort (ernie enables reasoning by default, so content chunks never reached 5 before completion). Reran once with `crossval_abort.py` using RESULT's original payload (reasoning off, 40-city list, `max_tokens=800`).
- Result: closed after 5 events; `usage = null`, `done_seen = false`. `/generation`: `cancelled = true`, `finish_reason = null`, `tokens_prompt = native_tokens_prompt = 25`, `tokens_completion = native_tokens_completion = 170`; unchanged on re-read 30 s later, with no "estimated" flag field (measured). Prompt 25 matches RESULT exactly (same 97-char prompt, 97/3.88 ≈ 25). Both aborts (RESULT's 25/249 and this run's 25/170) have identical native and normalized columns, and 657 chars / 170 ≈ 3.86 matches the normalized char-heuristic ratio, whereas completed short-prompt ernie calls always have native > normalized (41 vs. 15, 43 vs. 23, 35 vs. 10 here). The inference that native columns are filled with normalized estimates therefore holds (inferred, matching RESULT's label).
- **WRONG (supporting claim wording)**: RESULT states "every completed Baidu ERNIE call has native_tokens_prompt 24–25 template tokens higher than tokens_prompt". This fails on its own long-prompt row (`ernie_cache_prime` native 3077 < normalized 4180), and a short prompt in this rerun differed by 20 (43 vs. 23). The conclusion stands, but this sentence should be scoped to "short prompts" without a fixed delta.
- Billing paid models on these estimates is inferred and could not be tested here (free models always have cost 0).

### Finding 5: `/generation` async indexing lag + `streamed:true`, `api_type:"completions"`, dated permaslug — **PARTIALLY CONFIRMED; Responses API ">25 s" NOT REPRODUCED**
- Indexing lag: 7 rerun records took 6.1–11.9 s from response end to first 200 (1 s polling interval), consistent with RESULT's 4.25–21.57 s range. Raw recomputation of 24 Chat records gives min 4.254, median 9.256, max 21.571, matching RESULT (note that this lag includes `or_common`'s 2.5 s initial sleep plus polling granularity, so it is an upper-bound approximation).
- `streamed: true`: All 4 non-streaming reruns (`cv_short_nonstream`, `cv_cache_prime`, `cv_cache_hit` + 1 Responses call) recorded `streamed: true`; 16/16 non-streaming rows in raw are also true — CONFIRMED.
- `api_type: "completions"`: Rerun `POST /api/v1/responses` also recorded `"completions"` — CONFIRMED.
- Model name: Response returned `nvidia/nemotron-3.5-lightning:free`, while `/generation` stored `nvidia/nemotron-3.5-lightning-20260807:free`; ernie stored `...-20261110:free` — CONFIRMED.
- **NOT REPRODUCED**: RESULT states Responses API records "stay 404 for >25 s and turn 200 around ~60 s". In my rerun, `cv_responses` was queryable in **11.85 s**, indistinguishable from Chat records. RESULT had only 1 sample and should not present this as an inherent property of the Responses API.

### Finding 6: Nvidia `:free` still hits implicit cache despite `supports_implicit_caching:false` — **CONFIRMED**
- Rerun: Fresh 16,654-char system prompt (with random prefix to avoid stale cache), 1 s apart: prime `cached = 0`, hit `cached_tokens = 2112` (/2756 = 76.6%), matching `/generation` `native_tokens_cached = 2112`. The hit count was again exactly 2112, identical to RESULT, suggesting fixed-block caching (inferred).
- RESULT's 2112/3305 = 63.9% math is exact. Baidu "no cache" was not rerun; supported by raw data.

### Finding 7: `/api/v1/activity` returns 403 for standard keys; `free_model_daily_requests` updates asynchronously — **CONFIRMED (based on raw data and count consistency)**
- Raw: `activity_check` returned HTTP 403 `"Only management keys can fetch activity for an account"`. Count sequence 4 → 14 (+10 after 11 HTTP 200 calls) → 20 → 24 → 25 matches RESULT.
- Rerun: 7 HTTP 200 requests raised `used` from 33 to 40 accurately; no lag was observed (the first script waited 20 s before exiting). Activity 403 was not re-requested.

### Finding 8: OpenLLMetry strips `author/` prefix and drops streaming reasoning; OpenInference tokens are right but `llm.system="openai"`; neither logs cost — **CONFIRMED (raw check, not rerun)**
- To conserve free quota, instrumentors were not rerun. Checked line by line in `raw_instrumentors.json`: OpenLLMetry non-streaming span has `gen_ai.usage.reasoning_tokens = 99`, both streaming spans have no reasoning attribute (truth 110, 311), `gen_ai.request.model = "ernie-5.5-flash-preview:free"`; OpenInference recorded reasoning 105/103/500 matching truth with `llm.system = "openai"`; neither emitted cost fields. Table numbers match raw exactly.
- Corroboration: `review_instr_*.json` left by the earlier review pass (streaming, ernie) shows the same pattern (OpenLLMetry missing reasoning and prefix; OpenInference reasoning 15/15, `llm.system="openai"`).

### Finding 9: Upstream 429 from Google AI Studio; HTTP 400 on Liquid forced reasoning — **CONFIRMED (partial evidence gap)**
- Raw: `google/gemma-4-31b-it:free` in `raw_liveness.json` returned HTTP 429; `liquid_cjk_nonstream` in `raw_probes.json` returned HTTP 400 with matching error text.
- **Evidence gap**: RESULT notes that the three 429s for `gemma-4-26b` came from an "aborted initial run", but no raw data from that run was saved (`gemma-4-26b` appears only in the model catalog), yet the quoted 26b error JSON is labeled (measured). Add raw evidence or relabel that part as an unarchived observation.

## Other Quota and Math Checks
- "0 → 25 / 50", breakdown of 25 HTTP 200 calls (4 + 11 + 6 + 4), and 1 HTTP 400 + 4 HTTP 429 uncounted: consistent with the raw count sequence (see gap above for 429 count).
- $0 spend: `key`/`credits` unchanged before and after in raw, matching this review.

## Not Covered in This Pass
- Instrumentors were not rerun (checked raw only); `usage:{include:true}`, Baidu cache miss, and activity 403 were not re-requested.
- Each conclusion rests on single or few samples and cannot rule out random upstream provider variance.

VERDICT: FIX
1. Finding 1 (WRONG sub-item): Narrow "reasoning ⊆ completion subset semantics" to "held in these samples", and add the counterexample where Baidu returned `reasoning_tokens 1203 > completion_tokens 1200` on truncation (`finish_reason=length`); change "14 reasoning calls" to 16.
2. Finding 5: Responses API ">25 s 404" was a single observation and returned 200 in 11.85 s on rerun; rewrite as a single-sample observation rather than an inherent Responses API delay.
3. Finding 2 (WRONG sub-item): `chars/token = 3.88–4.00` contradicts 27/7 = 3.857 and cannot be reproduced by `analyze.py`; fix the range or add the calculation script.
4. Finding 4 (WRONG sub-item): Remove "every completed ERNIE call has native 24–25 tokens above normalized" (refuted by long-prompt row 3077 < 4180); scope to short prompts without a fixed delta.
5. Finding 9 / quota section: The three `gemma-4-26b` 429s and quoted error are labeled (measured) without raw records; supply evidence or relabel.
