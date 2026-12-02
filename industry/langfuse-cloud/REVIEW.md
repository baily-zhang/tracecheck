English | [中文](REVIEW.zh-CN.md)

# Langfuse Cloud RESULT.md Cross-Verification (Independent Review)

Review date: 2026-12-01. Rules: `industry/PROTOCOL.md` + `industry/CLOUD_PROTOCOL.md`.

**Conclusion: every number reproduces.** Using my own scripts, new run IDs and service names, and different local ports, I re-ran 7 scenarios covering the 5 most important findings in RESULT: #14 reasoning double-billing and its A/B control, #1 duplicate spans, #8 1h TTL loss, #16 modality sub-counts, and native SDK `as_type="generation"` billing 2×. I then read back directly from `GET /api/public/v2/observations`. Token fields, costs, row counts, and trace counts match RESULT item for item. I also independently recomputed all 35 table rows in RESULT §2 from mock-source ground truth and Langfuse's own Standard prices: 0 mismatches across truth tokens, truth costs, stored cost totals, and multipliers.
Only text edits are needed: ambiguous cross-reference numbers, inaccurate measured/inferred labels in Finding 1, and one overstated summary sentence in §2. See VERDICT at the end.

I did not modify RESULT.md, the original agent's scripts, or its raw JSON. The only newly created files are this file and the `review/` directory.

---

## 1. How I Verified

- **Independent scripts** (no imports from the original agent's `lf_common.py`, `run_otlp_one.py`, or `run_native_sdk.py`):
  - `review/rev_one.py`: single-scenario runner. Credentials loaded in memory only from `~/.tracecheck-secrets/langfuse-cloud.env`. OTLP/HTTP uses `SimpleSpanProcessor` alongside an InMemory exporter to record the exact emitted span attributes.
  - `review/rev_driver.py`: starts local mocks on ports **46431–46433** (original agent used 46411–46413 / 46421–46422), running each scenario in an isolated `uv run --no-project` environment. Then paginates v2 observations over the time window and matches strictly by my own emitted OTel `traceId`. Also paginates `/api/public/models` (3 pages, 265 total) and checks health plus both legacy v3 endpoints.
  - `review/rev_math.py`: parses every claimed number from the RESULT.md tables and checks two things: (1) ground truth recomputed from `SCENARIOS` in `mock_*.py` plus Standard prices I fetched, and (2) stored cost totals in the original agent's raw JSON.
  - Evidence: `review/rev_readback.json` (main run) and `review/rev_readback_gemini.json` (Gemini re-run). Both files have `projectId`, `orgId`, `*public_key`, and similar fields stripped (see §5).
- **New run IDs**: main run `rev1201182953`, Gemini re-run `rev1201183045`. Both service names and `@observe` names use `<run id>-<scenario>`.
- **Pinned versions matching RESULT**: `opentelemetry-sdk==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3`, `openai==3.62.0`, `opentelemetry-instrumentation-openai==0.63.1`, `anthropic==2.16.0`, `opentelemetry-instrumentation-anthropic==0.63.1`, `openinference-instrumentation-anthropic==3.3.9`, `google-genai==2.34.0`, `opentelemetry-instrumentation-google-genai==1.3b0`, `langfuse==5.2.0`. The original raw JSON `packages` field matches this exact set.
- **Traffic I generated (measured)**: main run produced 8 traces and 9 observations; Gemini re-run produced 1 trace and 1 observation. Total: **19 billable units**, per <https://langfuse.com/docs/administration/billable-units.md>: traces + observations + scores + facet summaries. About 17 read API calls total, staying under the 30 req/min limit.
  - The Gemini failure in the main run was my own script bug: `genai.Client(...)` was not bound to a variable, so `google-genai 2.34` raised `RuntimeError: Cannot send a request, as the client has been closed.` That left 1 GENERATION with empty usage (`usageDetails={}`, `totalCost=None`; the server did not fabricate usage). Fixed the script and re-ran Gemini separately.

## 2. Re-Run Scenarios: RESULT Claims vs. My Readback (All measured)

| # | Scenario / Stack | RESULT Claim | My Readback | Verdict |
|---|---|---|---|---|
| R1 | OpenAI `chat/reasoning`, `openllmetry` | Emits `gen_ai.usage.reasoning_tokens=640`; stored `usageDetails={reasoning_tokens:640,input:120,output:900,total:1020,input_cached_tokens:0}`, `costDetails.reasoning_tokens=0.0064`, `totalCost=$0.01555`, **1.6995×**; `inputCost+outputCost=$0.00915≠totalCost` | Identical emitted attributes (plus `total_tokens=1020`, `cache_read.input_tokens=0`). Readback `usageDetails`, `costDetails`, `totalCost=0.01555`, `inputCost=0.00015`, `outputCost=0.009`, `totalUsage=1020` match RESULT character for character. 0.01555/0.00915 = **1.6995×** | CONFIRMED |
| R2 | Hand-crafted span, `gen_ai.usage.reasoning_tokens=640`, no `total_tokens` | `total=1660` (**1.6275×**), `$0.01555` (**1.6995×**) | `usageDetails={reasoning_tokens:640,input:120,output:900,total:1660}`, `totalUsage=1660`, `totalCost=0.01555` | CONFIRMED |
| R3 | Hand-crafted span, standard `gen_ai.usage.reasoning.output_tokens=640` | Subtracts reasoning from output: `output:260, output_reasoning_tokens:640, total:1020`, `$0.00915`, **1.0000×** | `usageDetails={input:120,output:260,output_reasoning_tokens:640,total:1020}`, `costDetails={input:0.00015,output:0.0026,output_reasoning_tokens:0.0064,total:0.00915}`. On this row `inputCost+outputCost = totalCost` | CONFIRMED |
| R4 | Anthropic `create/cache_write_1h`, `openllmetry`, default (SDK built-in OTel on) | 2 root GENERATIONs in 2 traces. SDK span: `cw5m=0, cw1h=1900`, `$0.013176`; OLLM span: `cw=1900` (billed at 5m), `$0.008901`. Total `$0.022077`, **1.6755×** | Emitted 2 root spans: `anthropic.messages.create` (scope `com.anthropic.sdk.python`, with `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`) and `anthropic.chat` (OLLM, only `cache_creation.input_tokens=1900`), different trace IDs. Readback: SDK span `input_cache_creation=0, _5m=0, _1h=1900`, `costDetails.input_cache_creation_1h=0.0114` (=1900×$6/M), `totalCost=0.013176`; OLLM span `input_cache_creation=1900`, `cost=0.007125` (=1900×$3.75/M), `totalCost=0.008901`. Total 0.022077, **1.6755×** | CONFIRMED |
| R5 | Anthropic `create/cache_write_mixed`, `openinference` | `cw=1900` all billed at 5m, `$0.008901`, **0.7251×** | Emitted only `llm.token_count.prompt_details.cache_write=1900`, no TTL split. Readback `usageDetails={input:37,output:111,total:2048,input_cache_creation:1900}`, `totalCost=0.008901`. Truth $0.012276, **0.7251×** | CONFIRMED |
| R6 | Gemini `generate/cached`, `otel-contrib@genai2` | `text.input_tokens:2006` and `text.cache_read.input_tokens:1920` stored verbatim as usage keys, `total=6232` (**2.7025×**), `inputUsage=5932` (**2.9571×**), cost 1.00× | Emitted `gen_ai.usage.text.input_tokens=2006`, `gen_ai.usage.text.cache_read.input_tokens=1920`. Readback `usageDetails={text.input_tokens:2006,text.cache_read.input_tokens:1920,input:86,output:300,input_cached_tokens:1920,total:6232}`, `inputUsage=5932`, `totalUsage=6232`, `totalCost=0.0033475`; neither `text.*` key appears in `costDetails` | CONFIRMED |
| R7 | Native `langfuse==5.2.0`: `@observe(as_type="generation")` + `update_current_generation` + plain `anthropic.Anthropic`, `cache_write_1h` | 2 GENERATIONs in the same trace (parent: manual; child: `anthropic.messages.create` with `parentObservationId` pointing to parent), `$0.013176` each, total `$0.026352`, **2.0000×** | Emitted 2 spans in one trace: root span from scope `langfuse-sdk` (`langfuse.observation.usage_details={"input":37,"output":111,"input_cache_creation_1h":1900}`) and child span from scope `com.anthropic.sdk.python`. Readback: 2 GENERATIONs, child has `parentObservationId` set, each `totalCost=0.013176`, total 0.026352, **2.0000×** | CONFIRMED |

## 3. Claim-by-Claim Verdicts

### Header and §1 Claims

| Claim | Verdict | Evidence |
|---|---|---|
| Hobby: 50k units/mo, 30-day data access, 2 users, ingestion 1,000 req/min, General API & Observations v2 30 req/min each, Datasets 100 req/min, Metrics v2 & Legacy Metrics 100 req/day each | CONFIRMED (docs) | Re-fetched `https://langfuse.com/pricing.md`; lines 19–22, 116, 152–156 match every item |
| 1 unit = 1 trace / observation / score | CONFIRMED (docs), incomplete | The billable-units doc formula also includes `Count of Facet Summaries`. It is 0 in this test, so numbers are unaffected |
| Usage: OTLP 33 traces + 33 obs, native SDK 8 traces + 11 obs (9 GENERATION + 2 SPAN), total 85 units | CONFIRMED (from raw) | `rev_math.py` summary: 44 observations, 41 traces. Native SDK obs types counted individually: 9 GEN + 2 SPAN |
| `GET /api/public/health` → `{"status":"OK","version":"4.91.0"}` | CONFIRMED (measured) | Both re-runs returned the same result |
| `/api/public/models` has 265 models total, 113 with `reasoning_tokens` key, 31 with `1h` key | CONFIRMED (measured) | Paginated full list: 265 / 113 / 31. Both Standard tier and top-level `prices` give the same counts |
| `claude-sonnet-4-5-20250929` `matchPattern` matches `claude-sonnet-4-5`; prices 3 / 15, cache read 0.30, cache write 5m 3.75, 1h 6.00, reasoning 15 | CONFIRMED (measured) | `matchPattern` is `(?i)^(anthropic/)?(claude-sonnet-4-5(-20250929)?|…)$`. Standard tier prices match key by key |
| `gpt-5`: 1.25 / 10, cached 0.125, reasoning (incl. non-standard `reasoning_tokens`) 10 | CONFIRMED (measured) | Matches. RESULT omits `gpt-5`'s `input_cache_creation=1.25`, which does not affect any row |
| `gemini-2.5-pro`: 1.25 / 10, cached 0.125, **no `reasoning_tokens` key** | CONFIRMED (measured) | Standard tier has `thoughts_token_count`, `output_reasoning_tokens`, etc., and indeed no `reasoning_tokens` or `text.input_tokens` |
| Legacy v3 endpoints `GET /api/public/traces`, `/api/public/observations` return 410 `LANGFUSE_V3_API_REMOVED`, exact quote | CONFIRMED (measured) | Response bodies (`message` and `_deprecation.message`) from both my requests match the original raw JSON verbatim |
| Exact matching by 32-char hex OTel `traceId` | CONFIRMED (measured) | v2 observation `traceId` is the hex OTel trace ID; my matching relied on it too |

### §2 Tables (35 Rows) — CONFIRMED (Independently Recomputed), One Summary Sentence WRONG (Wording)

- `rev_math.py` printed `rows=35 mismatches=0`, verifying four items per row: claimed stored cost total vs. raw total; claimed truth tokens / truth cost vs. my recomputation from mock; claimed multiplier vs. my multiplier (to 4 decimal places). Hand checks on key values:
  - Anthropic `cache_write`: 37×3 + 1900×3.75 + 111×15 = **$0.008901**. `cache_read`: 41×3 + 13×3.75 + 1900×0.30 + 123×15 = **$0.00258675**. `thinking`: 29×3 + 800×15 = **$0.012087**. `1h`: 37×3 + 1900×6 + 111×15 = **$0.013176**. `mixed`: 37×3 + 400×3.75 + 1500×6 + 111×15 = **$0.012276** (all in $/M).
  - OpenAI / Gemini `cached`: 86×1.25 + 1920×0.125 + 300×10 = **$0.0033475**. `reasoning` / `thinking`: 120×1.25 + 900×10 = **$0.00915**.
  - Multipliers: 0.022077/0.013176 = 1.6755; 0.021177/0.012276 = 1.7251; 0.008901/0.013176 = 0.6755 (−32.45%); 0.008901/0.012276 = 0.7251 (−27.49%); 0.0051885/0.00258675 = 2.0058; 0.01555/0.00915 = 1.6995; 1660/1020 = 1.6275; 6232/2306 = 2.7025; 5932/2006 = 2.9571; 1140/1020 = 1.1176. All exact.
- I printed every observation's `usageDetails` from raw and checked every cell: all match. One minor omission (not an error): on §2.2 `openinference` `chat/cached`, stored data also includes non-standard keys `prompt_details.audio: 0` and `output_audio_tokens: 0`, which the table omits.
- **WRONG (wording)**: Line 59 states "All matched observations had `usagePricingTierName="Standard"`". In fact, 5 of the 44 observations have `null`: 3 `chat_stream_no_usage` GENERATIONs (no usage) plus 2 empty native-SDK `SPAN`s. Change to "all usage-bearing observations".

### Finding 1 (Cloud 4.91.0 matches self-hosted 4.88.0; avoids #5; v3 read APIs removed) — Numbers CONFIRMED, Labels Need Fix

- "0 observations with usage but no cost": CONFIRMED (`rev_math.py`: `uncosted usage obs 0`; all 10 of my re-run rows also have costs).
- "README #1/#8/#14/#16 reproduce identically on Cloud": Cloud side CONFIRMED (R1–R6). However, "matches self-hosted 4.88.0" compares against README records without re-running self-hosted here. "Avoids #5" is also inferred: #5 is a worker-vs-migration race on a fresh self-hosted install, a condition Cloud users cannot hit. Those two claims should be labeled **[inferred]**, rather than labeling the whole finding [measured].

### Finding 2 (README #14: OpenAI reasoning double-billed at 1.6995×) — CONFIRMED (Re-Run in R1, R2, R3)

- Double billing, `inputCost+outputCost ≠ totalCost`, total staying 1020 when `total_tokens` is sent vs. jumping to 1660 when omitted, and proper subtraction with the standard field: all reproduced.
- Gemini `openllmetry` row: not re-run; raw shows `output:900, reasoning_tokens:640`, `$0.00915`. The price table I fetched confirms `gemini-2.5-pro` has no `reasoning_tokens` key, which matches the explanation that it hits 1.00× only because that key is absent. Still, "solely because" infers mechanism, so that clause should be labeled [inferred].

### Finding 3 (README #16: Modality sub-counts inflate total to 2.7025×) — CONFIRMED (Re-Run in R6)

- `generate/cached` reproduced. `inputUsage=5932` sums all four keys `input`, `input_cached_tokens`, `text.input_tokens`, and `text.cache_read.input_tokens` (86+1920+2006+1920), matching RESULT's explanation.
- `generate/thinking` (1140 / 240) not re-run; confirmed in raw that `text.input_tokens:120` was added into total.
- Why cost stays 1.00×: readback `costDetails` indeed has no `text.*` keys, and the price table has neither key. CONFIRMED.

### Finding 4 (1h and mixed cache writes priced accurately when SDK private TTL attributes are present) — CONFIRMED (Re-Run in R4, R5, R7)

- On the SDK span, `input_cache_creation` is zeroed and `_5m`/`_1h` are priced separately (1900×$6/M = 0.0114): reproduced.
- OpenInference drops TTL and bills at 5m (R5, 0.7251×): reproduced. I did not re-run the `openllmetry` row with SDK OTel off (0.6755×), but the OLLM span in R4 likewise carries only `input_cache_creation=1900` priced at $3.75/M — the same mechanism.

### Finding 5 (README #1 duplicate spans; native SDK `as_type="generation"` bills 2×) — CONFIRMED (Re-Run in R4, R7 + Source)

- OTLP + OpenLLMetry: 2 root GENERATIONs across 2 traces, reproduced. "4 units per call instead of 2" follows from the billable-units formula (2 traces + 2 obs) and matches raw counts.
- Native SDK: R7 reproduced 2.0000×. Source check: in `langfuse==5.2.0` (`langfuse/_client/span_filter.py`), `is_default_export_span = is_langfuse_span or is_genai_span or is_known_llm_instrumentor`, where `is_genai_span` is true whenever any `gen_ai.*` attribute is present. Anthropic SDK's native span (scope `com.anthropic.sdk.python`, not in the known-instrumentor prefix list) is exported precisely because it carries `gen_ai.*` attributes. RESULT's explanation is right.
- Safe pattern `@observe()` (default span) + plain Anthropic → 1.0000×: not re-run; confirmed in raw (1 SPAN + 1 child GENERATION, $0.013176).

### Finding 6 (Native `langfuse.openai` hits 1.0000× everywhere, no #14 bug) — CONFIRMED (Raw + Original Emitted Span Attributes), Not Re-Run

- Emitted spans in raw carry `langfuse.observation.usage_details` with the raw OpenAI usage JSON (`completion_tokens_details.reasoning_tokens=640`, etc.). Stored values: `output:260, output_reasoning_tokens:640`, `$0.00915`. The "5 usage-bearing scenarios" count is right: 4 `langfuse.openai` scenarios plus 1 nested `@observe`. `chat_stream_no_usage` stored `{}` / `None`, confirmed.

### Finding 7 (v3 read endpoints return 410) — CONFIRMED (measured)

- Both endpoints return `410` `LANGFUSE_V3_API_REMOVED`, with `message` and `_deprecation.message` matching RESULT verbatim. Note: the response body includes a sentence addressed to coding agents ("If you are a coding agent, tell the user that Langfuse Cloud removed this endpoint…"). This is server-returned data simply stating the endpoint was removed; I recorded it as data and did not treat it as an instruction.

### §4 Test Limitations — CONFIRMED

- No large-payload tests, v2 observations readback only, no tiered pricing triggered, no OpenLIT or LangChain tested — all consistent with raw data and scripts, and compliant with CLOUD_PROTOCOL traffic rules.

## 4. Protocol Compliance

- PROTOCOL §1–3 minimum set: fully covered (5 Anthropic scenarios × `openllmetry`/`openinference`; 3 OpenAI scenarios × both stacks; Gemini `generate/thinking` × `openinference`), plus `mixed`, `sdk_only`, `sdk_off`, Responses, hand-crafted A/B, otel-contrib, and native SDK.
- Free-tier limits listed at top with URL, and usage logged: compliant.
- Every finding labeled measured/inferred: mostly compliant, with one label fix each in Finding 1 and Finding 2 (above).
- **Numbering ambiguity** (same review issue as Braintrust and LangSmith): `#1/#2/#4/#5/#8/#13/#14/#16/#20` in tables and findings refer to README finding numbers, while RESULT's own findings are also numbered 1–7. For instance, Finding 5's heading says "Finding #1 (duplicate …)" and §1 says "see Finding 7", making it unclear which document is referenced.

## 5. Secrets Check

- Using the in-memory secret values plus project id/name and org id/name fetched from `/api/public/projects`, I scanned every file under `industry/langfuse-cloud/` (both original and newly created). I also ran regex scans for email addresses, `pk-lf-`/`sk-lf-` strings, and `/Users/` local paths. Result: **0 hits**.
- Process note: my first dump of `review/rev_readback.json` contained 1 public key inside the native-SDK observation's `metadata["scope.attributes.public_key"]` (`langfuse` SDK puts the public key into instrumentation scope attributes, and the v2 API returns it verbatim). I added key-suffix and `pk-lf-`/`sk-lf-` regex redaction to `rev_driver.py`, re-redacted both JSON files, and re-scanned with 0 hits. The original agent's `redact_record` already strips keys ending in `public_key`, so its raw JSON was clean.

---

VERDICT: FIX — text edits only, no numbers need changing: 1) Prefix all references to README findings with "README" (e.g., "README #1", "README #14") to distinguish them from Finding 1–7 in this report; change "Finding #1" in Finding 5's title to "README #1". 2) In Finding 1, re-label "matches self-hosted 4.88.0 identically" and "avoids #5" as [inferred] (self-hosted was not re-run, and #5's trigger does not exist on Cloud); keep "0 uncosted" as [measured]. 3) Line 59: change "All matched observations had `usagePricingTierName="Standard"`" to "all usage-bearing observations" (5 of 44 are `null`). 4) Recommended: label the clause "solely because `gemini-2.5-pro` lacks a `reasoning_tokens` key" in Finding 2 as [inferred]; add facet summaries to the billable-unit definition in the free-tier section; note the stored non-standard key `prompt_details.audio` in §2.2 `openinference` `chat/cached`.
