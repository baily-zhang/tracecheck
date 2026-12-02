# Changes Applied from `REVIEW.md`

Reviewer verdict: `VERDICT: FIX` (no traffic re-run required; all §2 numerical values and ratios were independently confirmed with 0 mismatches).

## Required Fixes

1. **Fix 1 — gRPC evidence method (`RESULT.md` lines 18, 30, 60, 173):**
   - Corrected the description of `probe_grpc_support()` in `test_followup.py` to state explicitly that it only sent an HTTP/1.1 `urllib` POST to `/opentelemetry.proto.collector.trace.v1.TraceService/Export` (returning HTTP `404`), which alone only showed the HTTP/1.1 path does not exist.
   - Replaced the primary gRPC evidence with the real OTLP/gRPC (HTTP/2 + TLS) export measurement via `opentelemetry-exporter-otlp-proto-grpc==1.45.3` to `api.smith.langchain.com:443` recorded in `review/rev_one.py` / `review/rev_readback.json` (`SpanExportResult.FAILURE`, `StatusCode.UNIMPLEMENTED`, `Received http2 header with status: 404`, `0` runs ingested).

2. **Fix 2 — Ambiguous cross-reference numbers (`RESULT.md` lines 66, 72–76, 100–101, 105, 109, 158, 164):**
   - Added a note at the top of §2 clarifying that `README #N` refers to global finding numbers in the repository `README.md` (distinct from Finding 1–7 in §3 of `RESULT.md`).
   - Updated every `#1`, `#2`, `#4`, `#13`, and `#14` reference in §2.1, §2.2, Finding 4, and Finding 5 to `README #N`.

3. **Fix 3 — Overbroad first sentence in Finding 1 (`RESULT.md` line 131):**
   - Narrowed the sentence to state that across OpenInference OTLP scenarios with usage details, whichever scenario-relevant detail attributes the client emitted (`llm.token_count.prompt_details.cache_read`, `llm.token_count.prompt_details.cache_write`, and/or `llm.token_count.completion_details.reasoning`, depending on the scenario) were ignored, rather than implying every scenario emitted all three attributes.

4. **Fix 4 — Scrub local home-directory paths in raw JSON (`raw_sent.json`, `raw_results.json`):**
   - Replaced all 6 absolute local home-directory paths in `stderr_tail` (`raw_sent.json` lines 1093, 1105, 1117; `raw_results.json` lines 2303, 2407, 2499) with the repo-relative path `industry/langsmith/run_one_sdk.py:125`.

## Optional Nits Also Addressed

5. **Nit 1 — Attribute spelling wording (`RESULT.md` lines 77, 159):**
   - Clarified in Finding 4 (and §2.1 row 6) that `gen_ai.usage.cache_creation.input_tokens` is the dotted attribute emitted by OpenLLMetry 0.63.1, which LangSmith's OTel docs list as a deprecated spelling alongside the underscored `gen_ai.usage.cache_creation_input_tokens` ("OpenLLMetry spelling").

6. **Nit 2 — Reproducibility note on `analyze.py` (`RESULT.md` lines 58–59):**
   - Documented in §1.2 that in the saved `raw_results.json`, the 28 OTLP runs landed in `unmatched_runs` while `stored_runs` on OTLP records were empty, and that §2 tables are derived from `analyze.py` re-matching all 45 runs.

7. **Nit 3 — Table display details (`RESULT.md` lines 72, 90, 92):**
   - Updated the `Sum:` line of `create/cache_write | openllmetry` from `3874 / — / — / — / 222 / — / 4096` to `3874 / 0 / 3800 / — / 222 / — / 4096`.
   - Updated the `cw` (5m) column on both `wrap_anthropic` 1h cache write rows (`messages.stream()` follow-up and `create/cache_write_1h`) from `0` to `—`, matching stored `prompt_token_details` (`{"ephemeral_1h_input_tokens": 1900}` with no 5m key).

8. **Nit 4 — `gemini-2.5-pro` multiple `BUILTIN` price-map entries (`RESULT.md` line 41):**
   - Added a note in §1.1 that `/api/v1/model-price-map` contains 4 `BUILTIN` entries for `gemini-2.5-pro` (two at `$1.25/$10` and two at `$2.50/$15`, one with `prompt_tokens_above=200000` and one with `start_time=2026-10-27` and no threshold), while all `≤200k` test runs were billed at `$1.25/$10`.

## Verification

- Verified all files under `industry/langsmith/` against secret values loaded in memory from `~/.tracecheck-secrets/langsmith.env` (0 hits), LangSmith key prefixes (0 hits outside `REVIEW.md`), email addresses (0 hits), and local home-directory paths (0 hits outside `REVIEW.md`'s literal pattern notes), and confirmed valid JSON for `raw_sent.json`, `raw_results.json`, `raw_followup.json`, and `analyzed_summary.json`.
