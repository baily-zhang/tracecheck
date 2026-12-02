# Changes Applied from `REVIEW.md`

- **Review verdict addressed**: `VERDICT: FIX` in `REVIEW.md` (wording, citation, and `[measured]`/`[inferred]` labeling fixes only; all numeric results were independently reproduced by the reviewer, so no traffic was re-run).
- **Files modified**: `RESULT.md` (and this `CHANGES.md` added). Raw JSON files were not modified because `REVIEW.md` §5 confirmed 0 sensitive-data/path hits.

## Item-by-Item Summary

1. **Disambiguate README finding numbers from `RESULT.md` Findings 1–7 (`REVIEW.md` VERDICT #1, §4)**
   - **What changed**: Prefixed every reference to repository-root README findings in `RESULT.md` (§2 tables, §3 Findings 1–6, and §4 Limits) with `README #` (`README #1`, `README #2`, `README #4`, `README #5`, `README #6–#7`, `README #8`, `README #9`, `README #13`, `README #14`, `README #16`, `README #17–#19`, `README #20`). Updated Findings 2, 3, and 5 headings (`Finding #14` → `README #14`, `Finding #16` → `README #16`, `Finding #1` → `README #1`). Added a legend note in §2 explaining `README #N` vs. §3 Findings 1–7, and qualified internal references in §1 (`see Finding 7 below`) and §4 (`in Finding 7 above`).

2. **Split `[measured]` vs. `[inferred]` claims in Finding 1 (`REVIEW.md` VERDICT #2, §3 Finding 1)**
   - **What changed**: Kept the Cloud `4.91.0` measurements (`265` pre-seeded managed models, `0` uncosted usage-bearing observations across all 35 scenarios, verbatim reproduction of README #1/#8/#14/#16 on `us.cloud.langfuse.com`, and removal of v3 read endpoints) marked `[measured]`. Re-labeled parity with self-hosted `4.88.0` (not re-run in this session; compared against repo README records) and avoidance of README #5 (fresh self-hosted worker/migration race condition does not apply on managed Cloud) as `[inferred]`.

3. **Fix `usagePricingTierName="Standard"` overstatement (`REVIEW.md` VERDICT #3, §3 §2 WRONG)**
   - **What changed**: Updated §2 line 59 from `"All matched observations had usagePricingTierName=\"Standard\"."` to specify that all `39` usage-bearing observations (of `44` total) had `usagePricingTierName="Standard"`, while the `5` empty-usage observations (`3` `chat_stream_no_usage` `GENERATION`s and `2` empty native-SDK `SPAN`s) had `usagePricingTierName=null`. Updated the matching parenthetical in §4 ("Mock payloads only") for consistency.

4. **Mark causal explanation in Finding 2 as `[inferred]` (`REVIEW.md` VERDICT #4, §3 Finding 2)**
   - **What changed**: In Finding 2 (`gemini/openllmetry/generate_thinking`), marked `"solely because gemini-2.5-pro lacks a reasoning_tokens key in Cloud's price table"` as `[inferred]` while keeping the observed `$0.00915` (`1.0000×`) cost and the `113 of 265` model-table count marked `[measured]`. Aligned the corresponding §2.3 table verdict cell with `[inferred]`.

5. **Complete billable-unit definition with facet summaries (`REVIEW.md` VERDICT #4, §3 Header/§1)**
   - **What changed**: Added `1 facet summary` and a link to `https://langfuse.com/docs/administration/billable-units.md` to the Hobby plan's billable-unit definition, and added `+ 0 facet summaries` to the OTLP and Native Python SDK quota lines (totals unchanged: `66 + 19 = 85` billable units).

6. **Document stored `prompt_details.audio` / `output_audio_tokens` keys on OpenInference OpenAI rows (`REVIEW.md` VERDICT #4, §3 §2)**
   - **What changed**: Added `prompt_details.audio=0, output_audio_tokens=0` (verified in `raw_otlp_results.json`) to the `Stored usageDetails` cells of `openinference` `chat/cached` and `chat/reasoning` in §2.2, and noted the stored `0`-valued non-standard `prompt_details.audio` key in the verdict cells.

7. **Verification after edits**
   - Re-ran `review/rev_math.py`: `rows=35 mismatches=0`, `totals: obs 44 traces 41 uncosted usage obs 0`.
   - Ran sensitive-data scan across all files in `industry/langfuse-cloud/` for secret values (loaded in memory from `~/.tracecheck-secrets/langfuse-cloud.env`), Langfuse key prefixes, email addresses, and local home-directory paths: `0` matches in `RESULT.md`, `CHANGES.md`, scripts, and raw JSON files.
