# Changes Applied from `REVIEW.md`

- **Date:** 2026-12-01
- **Review verdict addressed:** `VERDICT: FIX` (5 items in [`REVIEW.md`](REVIEW.md))
- **Traffic re-run:** None (all fixes used existing raw artifacts and cross-validation artifacts `crossval_raw.json` / `crossval_abort_raw.json`).
- **Raw file scrubbing:** None required (verified via grep/scan: zero API key values, email addresses, or local home paths in `industry/openrouter/`).

---

## Item-by-Item Resolution

### 1. Finding 1 — WRONG reasoning call count (`14` → `16`) and overly broad subset-semantics generalization
- **Reviewer finding:** Raw data contains **16** calls with `reasoning_tokens > 0` (`15` Chat Completions + `1` Responses API), not `14`. Additionally, `reasoning_tokens <= completion_tokens` (OpenAI subset semantics) was stated too broadly; during cross-validation (`crossval_raw.json`, `cv_stream_abort`), a truncated `baidu/ernie-5.5-flash-preview:free` stream (`max_tokens=1200`, `finish_reason="length"`) returned `completion_tokens = 1200` and `reasoning_tokens = 1203` (matching `/api/v1/generation` `native_tokens_completion = 1200`, `native_tokens_reasoning = 1203`).
- **Changes made:**
  - Revised [`RESULT.md`](RESULT.md) Finding 1 heading and body to narrow subset semantics to our primary sample set, corrected the reasoning call count from `14` to **`16`** (`15` Chat Completions + `1` Responses API), and added the measured Baidu truncation counterexample (`reasoning_tokens = 1203 > completion_tokens = 1200`, citing `crossval_raw.json`, `cv_stream_abort`).
  - Updated [`analyze.py`](analyze.py) to load `raw_recheck.json` and print the exact `Reasoning calls (reasoning_tokens > 0): 16 (subset ok: 16/16)` summary line.

### 2. Finding 5 — NOT REPRODUCED Responses API `>25 s` 404 lag
- **Reviewer finding:** `ernie_responses_api` returning `404` for `25.41 s` before succeeding on recheck was a single-sample observation; independent cross-validation (`crossval_raw.json`, `cv_responses`) indexed a `POST /api/v1/responses` call in **11.85 s**, indistinguishable from Chat Completions. Also noted that reported poll lags include `or_common.poll_generation`'s initial wait and polling interval (upper-bound approximation).
- **Changes made:**
  - Revised [`RESULT.md`](RESULT.md) Table 2.1 (`ernie_responses_api` row), Finding 5 heading, and Finding 5 body to explicitly frame `>25.4 s` as a **single-sample outlier not reproduced in cross-validation** (`cv_responses`: `11.85 s`, vs `6.10–11.82 s` for Chat Completions in the same run), not an inherent property of the Responses API.
  - Added the upper-bound note for `or_common.poll_generation` (`2.0–2.5 s` initial wait + `1.5 s` polling interval) and corrected the delayed recheck timing to match `raw_recheck.json` (~2 min after polling ended).

### 3. Finding 2 — WRONG `pchars / tokens_prompt` range (`3.88–4.00` vs `27/7 = 3.857`) and `analyze.py` reproducibility gap
- **Reviewer finding:** `27 / 7 = 3.857` is below the stated `3.88` lower bound, and `analyze.py` only computed the single long-prompt data point so the range could not be reproduced from the script.
- **Changes made:**
  - Extended [`analyze.py`](analyze.py) to compute and print `pchars / tokens_prompt` across all 25 recorded HTTP 200 calls (`English n=24: 3.857–4.000`; `all incl. CJK n=25: 2.757–4.000`) and `cchars / tokens_completion` across all 18 calls with recorded character counts (`English >=31 chars n=16: 3.627–3.923`; `3/1 = 3.000` on 3-char `"512"`; `all incl. CJK n=18: 2.438–3.923`).
  - Updated [`RESULT.md`](RESULT.md) Finding 2 to report the exact verified ranges (`~3.86–4.00`, exact `3.857–4.000` across English prompts from 27 to 16,644 chars; `3.627–3.923` on English completions ≥31 chars; `3.000` on `"512"`; `2.757` / `2.438` on the mixed CJK+Python prompt/completion) and cite [`analyze.py`](analyze.py).

### 4. Finding 4 — WRONG supporting claim about fixed `+24–25` ERNIE prompt token offset
- **Reviewer finding:** Claiming "every completed Baidu ERNIE call had `native_tokens_prompt` exceeding `tokens_prompt` by 24–25 chat-template tokens" fails on long prompts (`ernie_cache_prime`: `3077 < 4180`) and fails the fixed offset even on short prompts in cross-validation (`43 vs 23`, diff `20`).
- **Changes made:**
  - Revised [`RESULT.md`](RESULT.md) Finding 4 to scope the comparison strictly to **short prompts**, removed the fixed `24–25` token difference claim, noted that long prompts invert (`ernie_cache_prime` `3077 vs 4180`), and cited the independent cross-validation short-prompt deltas (`41 vs 15`, `43 vs 23`, `35 vs 10`) plus the aborted-stream reproduction in `crossval_abort_raw.json` (`25/170`, unchanged on 30 s reread).

### 5. Finding 9 & Quota section — Evidence gap on `google/gemma-4-26b-a4b-it:free` HTTP 429
- **Reviewer finding:** The 3 HTTP `429` errors on `google/gemma-4-26b-a4b-it:free` came from an aborted initial run with no saved raw JSON, yet the quoted `26b` error JSON was marked `(measured)`.
- **Changes made:**
  - Replaced the unarchived `google/gemma-4-26b-a4b-it:free` JSON quote in [`RESULT.md`](RESULT.md) Finding 9 with the exact archived `google/gemma-4-31b-it:free` HTTP `429` error payload from `raw_liveness.json` (marked **(measured)**).
  - Re-labeled the 3 earlier `google/gemma-4-26b-a4b-it:free` `429` responses consistently as **unarchived observation (no raw JSON saved)** across the Quota section, Model Catalog table, Finding 7, Finding 9, and Section 4 (Limits of the Test).
