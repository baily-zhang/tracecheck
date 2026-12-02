English | [中文](REVIEW.zh-CN.md)

# Datadog LLM Observability — Independent Cross-Verification of RESULT.md

> Date: 2026-12-01. Review target: `industry/datadog/RESULT.md` (written by another agent, unmodified).
> Rules: `industry/PROTOCOL.md` + `industry/CLOUD_PROTOCOL.md`. Credentials were loaded in memory only; never printed or written to any file.

## 1. Method

- **Independent scripts**: `review/rev_one.py` (single scenario: local mock -> Datadog), `review/rev_driver.py` (starts mocks, runs scenarios, polls readback), `review/rev_recheck.py` (re-reads late-arriving OTLP spans). Did not import the original agent's `dd_common.py` / `run_otlp.py` / `run_ddtrace.py`; used them as reference only.
- **Independent environment**: self-built venv (`/tmp/rev-datadog/{ollm,dd}`) with versions matching RESULT: `anthropic 2.16.0`, `openai 3.61.0`, `opentelemetry-sdk 1.45.3`, `opentelemetry-instrumentation-anthropic 0.63.1`, `ddtrace 4.17.2` (measured).
- **Independent ports / names**: mocks ran on 46171-46173 (original agent used 46151-46153); each scenario used a new ml_app `rev12011829-R<n>-...`.
- **Readback**: called `POST /api/v2/llm-obs/v1/spans/events/search` directly, filtering by `tags.ml_app`; saved results to `review/rev_readback.json`.
- **Provenance note**: these 9 scenarios were sent in an earlier pass of this review task (18:29, using the same `review/` scripts); this pass sent no new traffic and only performed readback, re-check, case-sensitivity comparison, and analysis.
- **Traffic**: 9 mock calls, 10 spans exported (5 OTLP including 1 control; 5 ddtrace), 9 LLM spans ingested. Represents 0.02% of the 40,000 free-tier quota.

### Rerun Scenarios (9)

| # | Scenario | Path / stack | Corresponding RESULT finding |
|---|---|---|---|
| R1 | `create/cache_write` | OTLP / openllmetry default (SDK native OTel on) | #1, #2 |
| R2 | `create/cache_write_1h` | OTLP / Anthropic SDK native span only | #1, #3 |
| R3 | `create/cache_write_1h` | OTLP / openllmetry, `ANTHROPIC_OPEN_TELEMETRY=false` | #3 |
| R4 | `chat/cached`, without `DD-LLMObs-Enabled` / `dd_llmobs_enabled` | OTLP / openllmetry (control) | #6 |
| R5 | `create/cache_write_1h` | Native ddtrace | #3 |
| R6 | `create_stream/cache_write_1h` | Native ddtrace | #3 (streaming bug) |
| R7 | `chat` streaming, `stream_options={"include_usage": False}` | Native ddtrace | #5 |
| R8 | `generate/thinking` (gemini-2.5-pro) | Native ddtrace | #4, #7 |
| R9 | `create/thinking` | Native ddtrace | #4 |

## 2. Per-Finding Conclusions

### Finding 1 — OTLP mapping ignores spec key `gen_ai.usage.cache_write.input_tokens`: **CONFIRMED**

- R1's SDK native span (`POST /v1/messages`, scope `com.anthropic.sdk.python`) sent `gen_ai.usage.cache_write.input_tokens=1900`. Datadog stored it as string tag `usage.cache_write.input_tokens:1900`; `non_cached_input_tokens=1937`, no `cache_write_input_tokens` metric; `estimated_total_cost=7476000` nanodollars = **$0.007476** (0.840x) (measured).
- In the same call, openllmetry's span (`anthropic.chat`) sent the non-spec key `gen_ai.usage.cache_creation.input_tokens=1900`, which mapped to `cache_write_input_tokens=1900`, `non_cached_input_tokens=37`, cost **$0.008901** (1.000x) (measured).
- RESULT also states "this matches Datadog's documented attribute mapping table". Docs were not checked in this review; that claim is **unverified**.

### Finding 2 — openllmetry + SDK native OTel produces duplicate LLM spans, doubling cost: **CONFIRMED** (reran cache_write only)

- R1: emitted 2 root spans (different trace_ids). Datadog stored 2 spans with `span_kind=llm`, totaling 8901000 + 7476000 = 16377000 nanodollars = **$0.016377**, which is **1.840x** the $0.008901 ground truth, matching RESULT exactly (measured).
- R3 (SDK OTel off): only 1 span stored, confirming the duplication disappears when the toggle is off (measured).
- The cache_read / stream / thinking duplicate scenarios were not rerun, but their ratios follow the same mechanism as R1; see Section 3 for arithmetic.

### Finding 3 — 1h / mixed TTL: non-streaming ddtrace is exact; all OTLP paths and streaming ddtrace fail: **CONFIRMED**

- R5 (ddtrace non-streaming 1h): `ephemeral_1h_input_tokens=1900`, `estimated_cache_write_input_cost_1h=11400000` ($0.0114), `estimated_total_cost=13176000` = **$0.013176** (1.000x) (measured).
- R6 (ddtrace streaming 1h): `ephemeral_1h_input_tokens=0`, `ephemeral_5m_input_tokens=1900`, cost **$0.008901** (0.6755x, undercounted by 32.45%) (measured).
- Source code check: in `ddtrace/contrib/internal/anthropic/_streaming.py`, `_on_message_start_chunk` (around lines 139-147) and `_on_message_delta_chunk` (around lines 229-247) only copy `input_tokens`, `cache_creation_input_tokens`, and `cache_read_input_tokens`, dropping `usage.cache_creation`. Matches RESULT's description (measured, code inspection).
- R3 (OTLP openllmetry, SDK off): 1900 tokens billed at the 5-minute rate, cost **$0.008901** (0.6755x) (measured).
- R2 (OTLP, SDK native span only): `anthropic.usage.cache_creation.ephemeral_1h_input_tokens:1900` and `usage.cache_write.input_tokens:1900` are both string tags only; all 1937 tokens are billed at the base input rate, cost **$0.007476** (0.5674x, undercounted by 43.26%) (measured).
- Mixed TTL (streaming / non-streaming) was not rerun.

### Finding 4 — reasoning / thinking handling: **Numbers CONFIRMED; inferred mechanism plausible (unconfirmed)**

- R9 (ddtrace + Anthropic thinking): `output_tokens=800`, cost **$0.012087** (1.000x). No `reasoning_output_tokens` and no `estimated_reasoning_output_cost`. `output_tokens_for_role_reasoning=560`, `output_tokens_for_role_assistant=240`. All match RESULT (measured).
- R8 (ddtrace + Gemini thinking): `reasoning_output_tokens=640`, `estimated_reasoning_output_cost=2400000` ($0.0024), total cost **$0.003465**. Matches RESULT (measured).
- Mechanism: RESULT infers that 560/240 comes from the character lengths of the thinking block and text block (26 vs 10 chars), and labels it inferred. Direct character ratio gives 578/222, which does not match; however, estimating with "ceil(chars / 4)" gives ceil(26/4)=7 and ceil(10/4)=3, which is exactly 7:3, i.e., 560/240. System role's 2175 in RESULT is also exactly 8700 chars / 4. So the "estimated from character length" inference is plausible, though it should specify proportional allocation after ceil(chars/4).
- openllmetry's `gen_ai.usage.reasoning_tokens` landing in tags was not rerun.

### Finding 5 — ddtrace silently estimates when OpenAI streaming omits usage: **CONFIRMED** (reran explicit-false probe only)

- R7: stored `metadata.stream_options={"include_usage": False}`, `input_tokens=1970`, `non_cached_input_tokens=1970` (no cache read), `output_tokens=2`. Tag is `cost_estimate_status:success`, with no "estimated" marker. `estimated_input_cost=2462500`, `estimated_total_cost=2482500` = **$0.0024825** (0.742x). Matches RESULT to the last digit (measured).
- "ddtrace auto-injects `include_usage=True` when the caller omits `stream_options`" was not rerun.

### Finding 6 — OTLP requires the LLMObs flag; OTLP latency ~4 min, ddtrace ~17-35 s: **Flag CONFIRMED; latency order of magnitude CONFIRMED, exact OTLP latency NOT REPRODUCED**

- R4 control: export returned success (`flush_ok=True`, no error). Scanning all 70 spans in the last 3-hour window **899 seconds** after sending returned 0 spans containing the control name; the span count in the window also equals exactly the original agent's 61 plus this run's 9, with no extra spans (measured).
- ddtrace time-to-first-queryable was at most 21.0 / 22.0 / 25.9 / 34.8 / 40.2 seconds. These are upper bounds because polling started after all 9 scenarios finished sending. Same order of magnitude as RESULT's 17-35 seconds (measured).
- OTLP: the 600-second polling loop filtered using an uppercase-containing ml_app, whereas OTLP spans can only be queried with a lowercase filter (see "New Finding A", verified with back-to-back queries in both cases), so exact latency was not measured. The OTLP spans appeared in the re-check ~15 minutes later. RESULT's 241 / 258 seconds are not refuted, but exact values were not reproduced here.

### Finding 7 — Model matching under custom base_url and gemini-2.5-pro pricing: **Pricing CONFIRMED; "retirement/rerouting" cause unverified**

- When ddtrace points to a local mock, `model_provider="unknown"` (R5/R6/R7/R9), yet cost is still computed accurately using exact model pricing (measured).
- Gemini stored rates back-calculate to $0.75 input / $3.75 output (R8: 90000 = 120 × 0.75, 3375000 = 900 × 3.75) (measured).
- RESULT attributes this to "Google retiring gemini-2.5-pro on 2026-12-01 and rerouting to gemini-3.8-flash". It is labeled inferred; this external claim was not verified here.

### Finding 8 — First-class OpenInference support; `ddtrace-run` equivalent to `LLMObs.enable`: **NOT REPRODUCED (not rerun)**

- OpenInference and `ddtrace-run` scenarios were not rerun; only the arithmetic in their table rows was checked (all correct).

### New Finding A (measured, not mentioned in RESULT) — Inconsistent case-matching behavior for uppercase ml_app in the Search API

- When sent with uppercase letters in ml_app (e.g. `rev12011829-R1-...`), after ingestion both OTLP spans and ddtrace spans store `attributes.ml_app` and the `ml_app:` tag in **all lowercase**.
- Yet `filter.tags.ml_app` matches differently (back-to-back queries at the same timestamp):
  - OTLP (R1): original case returns 0 hits; lowercase returns 2 hits.
  - ddtrace (R5, R7): original case returns 1 hit each; lowercase returns 0 hits.
- Impact: when ml_app contains uppercase letters, searching by a single name cannot retrieve spans from both paths. The original agent's ml_app names were all lowercase, so its readback was unaffected. Recommend adding this to RESULT's "Limits" or findings.

## 3. Token / Cost Ground-Truth Arithmetic Check (All Recalculated)

Rates: claude-sonnet-4-5 $3 / $15, cache read $0.30, 5m write $3.75, 1h write $6; gpt-5 $1.25 / $10, cached $0.125; Datadog Gemini pricing $0.75 / $3.75, cached $0.075.

| Item | Calculation | Result | RESULT |
|---|---|---|---|
| Anth cache_write | 37×3 + 1900×3.75 + 111×15 = 111 + 7125 + 1665 (μ$) | $0.008901 | ✓ |
| Anth cache_read | 41×3 + 1900×0.3 + 13×3.75 + 123×15 | $0.00258675 | ✓ |
| Anth thinking | 29×3 + 800×15 | $0.012087 | ✓ |
| Anth cw_1h | 111 + 1900×6 + 1665 | $0.013176 | ✓ |
| Anth cw_mixed | 111 + 400×3.75 + 1500×6 + 1665 | $0.012276 | ✓ |
| SDK cw (base rate) | 1937×3 + 1665 | $0.007476, 0.840x | ✓ |
| SDK cache_read | 54×3 + 570 + 1845 | $0.002577, 0.996x | ✓ |
| OLLM stream +1 | 2586.75 + 15 | $0.00260175, 1.006x | ✓ |
| Duplicate span ratios | 16377/8901, 5163.75/2586.75, 5178.75/2586.75, 24174/12087, 16377/13176, 16377/12276 | 1.840 / 1.996 / 2.002 / 2.000 / 1.243 / 1.334 | ✓ |
| 1h undercounting | 8901/13176; 7476/13176; 8901/12276 | 0.6755 / 0.5674 / 0.7251 | ✓ |
| gpt-5 cached | 86×1.25 + 1920×0.125 + 300×10 | $0.0033475 | ✓ |
| gpt-5 reasoning | 120×1.25 + 900×10; reasoning 640×10 | $0.009150; $0.0064 | ✓ |
| ddtrace estimation fallback | 1970×1.25 + 2×10; input 2462.5 / 347.5 | $0.0024825, 0.742x; 7.09x | ✓ |
| Gemini cached / thinking | 86×0.75 + 1920×0.075 + 300×3.75; 120×0.75 + 900×3.75 | $0.0013335 / $0.003465 | ✓ |
| vs PROTOCOL rates | 1333.5/3347.5; 3465/9150 | 0.398 / 0.379 | ✓ |
| Quota | 2 + 55 + 4 = 61 stored; 62 exported; 56 calls; 61/40000 | 0.1525% | ✓ |

All arithmetic is correct. One methodology note: PROTOCOL lists Claude pricing for Sonnet 5.5 ($2 / $10), while RESULT actually requests `claude-sonnet-4-5` and uses Datadog's own pricing (i.e., Anthropic 4.5 official rates) as ground truth. RESULT states this explicitly, complying with PROTOCOL's rule "prefer the backend's own pricing table"; not an error.

## 4. Summary

| Finding | Conclusion |
|---|---|
| #1 Spec key `cache_write.input_tokens` ignored | CONFIRMED |
| #2 SDK native span duplication, 1.84x-2.00x | CONFIRMED (cw scenario rerun; rest verified by arithmetic) |
| #3 1h/mixed TTL: non-streaming ddtrace correct, OTLP and streaming ddtrace wrong | CONFIRMED (1h rerun + source check; mixed not rerun) |
| #4 reasoning handling | Numbers CONFIRMED; char-length inference plausible (ceil(chars/4) yields 560/240) |
| #5 ddtrace silent estimation fallback | CONFIRMED (auto-injection part not rerun) |
| #6 OTLP flag; latency | Flag CONFIRMED; ddtrace latency CONFIRMED; exact OTLP latency NOT REPRODUCED |
| #7 base_url matching, Gemini pricing | CONFIRMED; retirement cause unverified |
| #8 OpenInference / ddtrace-run | NOT REPRODUCED (not rerun; arithmetic correct) |

## 5. Credential Leak Check

Checked `RESULT.md`, `raw_*.json`, all `.py` files from the original agent, this REVIEW.md, and all files under `review/` for key values, email, and local home paths: 0 hits across all files (measured).

VERDICT: PASS
No measured conclusion was refuted, all ground-truth arithmetic is correct, and there are no credential leaks. Non-blocking suggested improvements:
1. Finding 4: state that the inferred role allocation uses ceil(chars/4) proportional splitting (7:3 → 560/240) instead of only saying "26 vs 10 chars", otherwise readers calculating 26:10 directly will not match.
2. Finding 7: "Google retired gemini-2.5-pro and rerouted to gemini-3.8-flash" came only from web search; attach the source URL or change to "cause unverified".
3. Finding 1: "matches Datadog's attribute mapping table" should attach the doc URL and specific entry.
4. Add New Finding A: when ml_app contains uppercase letters, OTLP spans are only searchable by lowercase name, while ddtrace spans are only searchable by original case (both store lowercase values).
