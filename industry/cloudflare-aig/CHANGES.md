# Changes Applied from Independent Review (`REVIEW.md`)

**Review verdict:** `FIX`  
**Live inference traffic re-run:** None (0 LLM requests, 0 gateways created/modified). Only a single read-only GraphQL analytics query (`query_graphql_missing.py`) was executed to save redacted `sampleInterval`, `requestId_in`, and schema-introspection evidence into `graphql_missing_check.json`.

---

## Item-by-Item Fixes

### 1. Finding 5 — `cf_common.create_gateway()` default `authentication=False` caused HTTP 400 (code `7001`) (**WRONG — script reproducibility**)
- **Reviewer finding:** `cf_common.create_gateway()` defaulted to `authentication=False` and explicitly sent `"authentication": false`, causing `run_tests.py --create-gateway` to fail with `HTTP 400`, `code 7001`: `"New gateways must have authentication enabled. Set authentication to true."` Also `results_raw.json` had `"gateway_create": null`, so `RESULT.md` needed to explain how the original `tracecheck` gateway was created.
- **Changes made:**
  - Updated `cf_common.create_gateway()` in `cf_common.py` so `authentication` defaults to `True` (`authentication: bool | None = True`), and omits the `"authentication"` key only if `authentication is None`.
  - Updated `RESULT.md` §1 ("Gateway configuration" & "Re-run scripts") to state that the original `tracecheck` gateway was created via a one-off `POST /accounts/{account_id}/ai-gateway/gateways` call omitting `authentication` prior to `run_tests.py` (explaining `"gateway_create": null` in `results_raw.json`), and that `cf_common.create_gateway()` has been fixed so `run_tests.py --create-gateway` works on re-runs.
  - Updated `RESULT.md` Finding #5 to record the exact `HTTP 400`, `code 7001`, `"New gateways must have authentication enabled. Set authentication to true."` error when `"authentication": false` is explicitly sent.

### 2. Missing scripts and raw responses for the 7 `probe_*` requests (including the 2 GraphQL-missing requests and 3 `401`s)
- **Reviewer finding:** All 7 `probe_*` requests were absent from `run_tests.py` and had no saved HTTP response bodies in `results_raw.json`; consequently, the "Response usage truth" shown for the 2 GraphQL-missing requests (`probe_rest_v1_chat`, `probe_compat_chat`, and also the other 2 `probe_*` `200`s) came from REST logs rather than saved response bodies.
- **Changes made:**
  - Added an explicit data-provenance note and `†` markers in `RESULT.md` §2, §2.1, §2.2, §2.3, Finding #1, Finding #2, and §4 Limit #5 distinguishing the 10 uncached `200`s + 2 `HIT`s with saved raw response bodies (`results_raw.json`, `prefix_cache_raw.json`) from the 7 interactive `probe_*` calls whose 4 `200` rows source `usage` / `neurons` from REST log `usage_metadata` in `telemetry_snapshot.json`.
  - Added `run_probes.py` covering all 7 `probe_*` requests for future re-run reproducibility (explicitly documented in `RESULT.md` and `run_probes.py` as added post-review and **not** re-run against live traffic).

### 3. Finding 2 — GraphQL missing 2/24 requests (**CONFIRMED on original data / NOT REPRODUCED on new run**)
- **Reviewer finding:**
  1. "19 subsequent requests" between `23:27:29Z` and `23:32:27Z` was wrong — the actual REST log count in that interval is **21**.
  2. `sampleInterval = 1` and `requestId_in` queries/results were not saved in any script or JSON file.
  3. The inferred cause ("shortly after gateway creation") was weak because the first request after gateway creation (`23:25:39Z`, `probe_native_llama`) *did* appear in GraphQL, and immediate post-creation requests on a fresh gateway during review all appeared (10/10).
  4. Should add that the 2 rows were still not backfilled ~20 minutes later, and note the drop is intermittent (not reproduced on a fresh gateway in review).
- **Changes made:**
  - Corrected `19` → `21` subsequent requests in `RESULT.md` Finding #2 and §4 Limit #4 (and updated the `telemetry_snapshot.json` capture timestamp reference to `23:34:59Z`).
  - Added `query_graphql_missing.py` and executed a single read-only GraphQL query (zero inference traffic, zero gateway changes) saving the redacted query and response in `graphql_missing_check.json` (`captured_utc: 2026-12-01T23:56Z`, ~29 minutes after the original requests): confirmed 22 rows still present (not backfilled), `distinct_sample_intervals: [1]`, and `requestId_in` across a 24-hour window without a `gateway` filter returning `[]`.
  - Updated `run_tests.py` (`fetch_graphql_analytics`) to include `dimensions.sampleInterval` and `fetch_final_telemetry.py` to automatically run `requestId_in` checks for any missing REST log IDs on future runs.
  - Revised Finding #2 (and §4 Limit #4) to label the drop **intermittent** (not reproduced on a fresh gateway in review, where 10/10 rows appeared), note the ~20 min (`REVIEW.md`) and ~29 min (`graphql_missing_check.json`) non-backfill evidence, and weaken/remove the "shortly after gateway creation" explanation while citing the earlier `23:25:39Z` ingested request and review run.

### 4. Finding 3 — Gateway Cache hit conditions & review MISS observation (**non-streaming CONFIRMED; streaming NOT REPRODUCED**)
- **Reviewer finding:** `RESULT.md` did not state the exact conditions under which HITs occurred (identical `cf-aig-metadata` + ~3 s sleep). During review, sending identical prompts and `cf-aig-cache-ttl: 300` with a different `cf-aig-metadata` and `<1 s` interval returned `MISS` (and incurred billing) on both non-streaming and streaming calls (cause undetermined because both variables changed together), so streaming HIT was not independently re-triggered.
- **Changes made:**
  - Updated `RESULT.md` §2.1, Finding #3, and §4 Limit #6 to explicitly state the exact HIT conditions used in `run_tests.py` (identical payload, `cf-aig-cache-ttl: 300`, identical `cf-aig-metadata`, and `sleep 3`).
  - Documented the review observation (**measured** MISS & billing when `cf-aig-metadata` differed and delay was `<1 s`; non-streaming HIT confirmed ~24 s later with identical metadata; streaming HIT not re-triggered in review, supported by `results_raw.json`), explicitly marking the cause (cache-key inclusion of `cf-aig-metadata` vs brief cache write lag) as **undetermined / inferred**.
  - Also tightened the replayed `id` citation in Finding #3 to list both `id-1796167806631` (`cache_nonstream_hit`) and `id-1796167810089` (`cache_stream_hit`), matching `results_raw.json`.

### 5. Finding 4 — Reasoning field name (`message.reasoning` → `message.reasoning_content`)
- **Reviewer finding:** On `gpt-oss-20b` non-streaming, the actual message field was `reasoning_content` (no `reasoning` key), whereas `RESULT.md` wrote `message.reasoning`.
- **Changes made:**
  - Verified from `results_raw.json` `log_details["01a233f1-7c89-7057-9dee-06a584f21ec9"]` `response_head` that `compat_gptoss20b_reasoning_nonstream` indeed returned `message.reasoning_content` (with no `message.reasoning` key).
  - Updated `RESULT.md` Finding #4 to state `message.reasoning_content` for `gpt-oss-20b` non-streaming, and `delta.reasoning_content` / `delta.reasoning` and `message.reasoning_content` / `message.reasoning` for the two cases where `run_tests.py` only saved `reasoning_preview`.
  - Updated `run_tests.py` (`parse_sse` and `parse_json_response`) to record `reasoning_field` / `reasoning_fields` on future runs, and saved GraphQL `Sum` (19 fields) + `Dimensions` (41 fields) introspection proof in `graphql_missing_check.json`.

### 6. Finding 6 — GraphQL 2–3 minute ingestion lag lacked saved timestamp evidence
- **Reviewer finding:** The `orderBy: [datetime_ASC]` error was confirmed verbatim, but the "2–3 minute" GraphQL ingestion lag had no saved timestamp evidence (and was not independently pinned down in review).
- **Changes made:**
  - Revised `RESULT.md` Finding #6 to keep the `orderBy` syntax error as **measured**, cite the saved REST `/logs` timing (`6 s` / `12 s` sleeps in `run_prefix_cache_probe.py` and `run_tests.py`), distinguish the **measured upper bound** for GraphQL (`≤2.5 min` in `telemetry_snapshot.json` at `23:34:59Z` for requests sent at `23:32:27Z`; `≤4.5 min` in review), and mark the "~2–3 minute" lag figure as **approximate / inferred** since no pre-appearance empty GraphQL poll timestamps were saved.

### 7. Secret, Email, and Local Home Path Scrubbing Audit
- Checked all files in `industry/cloudflare-aig/` (including `graphql_missing_check.json` and all pre-existing raw JSON files) for Cloudflare API token / account ID values, email addresses, and local user home paths; verified zero leaks.
