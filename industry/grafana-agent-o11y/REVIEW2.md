English | [中文](REVIEW2.zh-CN.md)

VERDICT: FIX

Second review date: 2026-12-01. Method: read-only audit of `REVIEW.md`, `CHANGES.md`, `RESULT.md`, `README_SECTION.md`, `raw_results.json`, `ao_common.py`, `run_one.py`, `test_matrix.py`, `VERIFY-fable.md`, `verify_fable/`, and the root `README.md` index table (#14/#18/#19/#25/#29/#35). No external services called, no existing files modified; only this file was created.

## Overall Verdict

- REVIEW items M1, M3, M4, M5, M6, M7, and M9 are fixed in RESULT.md as requested. M2 and M8 are mostly fixed, except one missed sentence on line 202 (see X1). M10 is only half done (see X3).
- All 47 scenarios and 10 probe costs in `raw_results.json`, Tempo stored counts (all equal sent counts), total spans 63 + 12 = 75 (76 with smoke), and 65 qualifying spans match RESULT tables. Every dollar amount and multiplier in README_SECTION (`$0.008901`, `$0.017802`, `$0.017691`, `$0.008790`, `$0.002464`, `$0.003348`, `$0.009150`, `$0.005499`, `$0.002750`, `$0.013176`, plus 0.6755×, −32.45%, 1.643×, 0.3005×, −69.95%, 1.9875×, 0.9875×) was checked against raw data and matches.
- Leak check: no tokens in any file (0 real values after `glc_`/`glsa_`/`eyJ`/`Bearer`/`Basic`), no local absolute paths like `/Users/…`, all 5 `stderr_tail` paths converted to repo-relative paths, `org_id`/`stack_id`/`id` replaced with placeholders, and `verify_fable/` uses `<x>` throughout. Retaining region `prod-ca-east-0` was approved in REVIEW. README_SECTION contains no paths or tokens.
- README_SECTION excludes every item blocked by REVIEW ("official SDK itself is hit", `60.78`, 403/`plugin.json`, `module.js`, message bodies stored in Agent Observability). Remaining issues: one unarchived runtime observation stated as fact; stale total usage count; an inference written as measured; 3 overstated scopes on numeric claims; 2 imprecise phrasings in the English index.

---

## 1. Required Fixes in README_SECTION.md

### R1. Unarchived runtime observation stated as fact (line 5)
`sigil:write`/401 was listed in REVIEW M7 as "unarchived, unverified", and RESULT lines 62 and 231 label it that way.
- Original: `Because the OTLP token lacks \`sigil:write\`, all server-side billing measurements went through the OTLP/HTTP + \`agento11y.record=true\` path`
- Replace with: `All server-side billing measurements went through the OTLP/HTTP + \`agento11y.record=true\` path (native SDK \`generations:export\` was not used: runtime observation showed the OTLP token returned 401 \`invalid scope requested\` from that endpoint; this response is unarchived and not re-verified in review)`

### R2. Stale total usage count; doc facts mixed into "measured"; inference written as measured (line 5)
Third-party verification in `VERIFY-fable.md` sent another 13 spans with `gen_ai.*` (at most 13 generations), which the README total omits. "30,000 hard limit, no paid add-ons" comes from docs, not `org_info`. RESULT line 27 labels "incurs no charges" as **inferred**.
- Original: `(measured \`grafanacloud_org_info\` labels \`org_grafana_cloud="free"\`, \`org_contract_type="none"\`, including a 30,000 generations/month hard limit with no paid add-ons, \`grafanacloud_org_total_overage = 0\`)`
- Replace with: `(review measured \`grafanacloud_org_info\` labels \`org_grafana_cloud="free"\`, \`org_contract_type="none"\`, \`grafanacloud_org_agent_o11y_generations_included_usage = 30000\`, \`grafanacloud_org_total_overage = 0\`; official docs: Free plan generation quota is a hard limit and additional generations cannot be purchased)`
- Original: `Original test ~65 qualifying generations plus review re-run ~5 total ~0.23% of monthly quota, incurring no charges.`
- Replace with: `Original test 65 qualifying spans, review re-run ~5, and third-party verification at most 13 total ~83 (~0.28% of monthly quota); measured overage is 0, and per the documented hard limit this incurs no charges (inferred).`

### R3. Ground-truth column on OpenInference row overstated (line 18)
Among the 9 scenarios, `oai-oinf-nousg` (`chat_stream_no_usage`) has no usage (RESULT line 152 truth is N/A) and cannot be counted as "has usage, 0×".
- Original: `| All 3 providers, 9 scenarios | OpenInference (\`agento11y.record=true\` set) | **0 series** | Has usage | **0×** |`
- Replace with: `| All 3 providers, 9 scenarios | OpenInference (\`agento11y.record=true\` set) | **0 series** | 8 with usage (1 \`chat_stream_no_usage\` has no usage) | **0×** (8 scenarios) |`

### R4. SDK row missing the path note required by M2 (line 19)
The "0 series" result on this row was also measured via the non-documented OTel span + resource-level `record=true` path.
- Original: `| \`agento11y==0.23.0\` SDK (\`events\` only) |`
- Replace with: `| \`agento11y==0.23.0\` SDK (OTel span + record=true, \`events\` only) |`

### R5. "Exact doubling" incorrectly includes OpenLIT (lines 23, 25)
OpenLIT parent-child measured 1.9526×–2.0000× (`cw` 1.9875×). Only OpenLLMetry dual-root and the two synthetic probes are exact 2.0000×. `VERIFY-fable.md` flagged this too.
- Line 23 original: `but does not deduplicate parent-child or dual-root duplicate spans (2× cost)`
- Replace with: `but does not deduplicate parent-child or dual-root duplicate spans (~2× cost; exact 2.0000× in synthetic probes)`
- Line 25 original: `the server does not deduplicate them and cost doubles exactly (**2.0000×**;`
- Replace with: `the server does not deduplicate them and cost roughly doubles (**2.0000×** for synthetic probes and OpenLLMetry dual-root; **1.9526×–2.0000×** for OpenLIT parent-child due to its #18 zero-clamping;`

### R6. "All 1h scenarios billed $0.008901" is inaccurate (line 26)
Dual-span 1h scenarios measured `$0.017802` (`anth-ollm-cw1h`, `anth-aosdk-cw1h`) and `$0.017691` (`anth-olit-cw1h`); OpenInference measured 0.
- Original: `All 1h scenarios were billed at \`$3.75/M\` for \`$0.008901\` (truth \`$0.013176\`, **0.6755×**).`
- Replace with: `Every span's 1h cache write is priced at the 5m rate \`$3.75/M\`: single-span paths (\`sdk_only\`, OpenLLMetry with SDK off, probe \`probe-anth-1h-ttl\`) bill \`$0.008901\` (truth \`$0.013176\`, **0.6755×**); dual-span paths compound with 2× duplication (e.g., default OpenLLMetry \`$0.017802\`, 1.3511×).`

### R7. Verdict icons inconsistent with RESULT (lines 16, 17)
RESULT lines 155 and 167 mark OpenLIT as ❌, while README wrote only ✅.
- Line 16 original: `| ✅ Server does not estimate; accepts OpenLIT fabricated values (#19) |`
- Replace with: `| ✅ / ❌ Server does not estimate; accepts OpenLIT fabricated values (#19) |`
- Line 17 original: `| ✅ OpenLLMetry exact; OpenLIT drops thoughts (#25, −69.95%) |`
- Replace with: `| ✅ / ❌ OpenLLMetry exact; OpenLIT drops thoughts (#25, −69.95%) |`

### R8. English index #36 (line 40): both "documented" and "2×" overstate
Docs warn only that duplicate opt-in "can create duplicate records", not that billing doubles. 2× is measured, and OpenLIT combinations are not exact 2×.
- Original: `but duplicate opt-in spans (parent-child or dual-root, e.g. Anthropic SDK + OpenLLMetry/OpenLIT) bill 2× (documented), 1h cache writes bill at the 5m rate (−32.45%, ignoring SDK private 1h attributes)`
- Replace with: `but duplicate opt-in spans (parent-child or dual-root, e.g. Anthropic SDK + OpenLLMetry/OpenLIT) are not deduplicated and bill ~2× (exactly 2.0000× in synthetic probes; docs warn duplicate opt-in creates duplicate records), 1h cache writes are priced at the 5m rate per span (−32.45% on single-span paths, ignoring SDK private 1h attributes)`

### R9. English index #37 (line 41): scope of "0 cost" is too broad
In the Anthropic case (`anth-aosdk-streamevt`), the server still billed `$0.002587` from the native Anthropic SDK span; only the SDK's own span and `Generation` were 0.
- Original: `drop all usage (0 tokens, 0 cost) when given only \`events\` without \`final_response\``
- Replace with: `drop all usage (0 tokens in the captured \`Generation\` and on the SDK's own span; 0 cost series in the OpenAI case) when given only \`events\` without \`final_response\``

---

## 2. Required Fixes in RESULT.md

### X1. Line 202: sentence missed in M2/M8 (and wrong number)
`anth-ollm-cw1h` and `anth-aosdk-cw1h` measured `$0.017802`, not `$0.008901`. Saying "`agento11y` native SDK" also conflicts with M2 because it used the OTel span path, not the native path.
- Original: `Across \`openllmetry\`, native \`anthropic\` SDK spans (with private attribute \`anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900\`), synthetic probe \`probe-anth-1h-ttl\`, and \`agento11y\` native SDK, 1-hour cache writes all billed **\`$0.008901\`** (truth \`$0.013176\`, **0.6755×**, **−32.45%**).`
- Replace with: `Across \`openllmetry\`, native \`anthropic\` SDK spans (with private attribute \`anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900\`), synthetic probe \`probe-anth-1h-ttl\`, and \`agento11y SDK (OTel span + record=true)\`, every span's 1-hour cache write is priced at the 5m rate; single-span paths bill **\`$0.008901\`** (truth \`$0.013176\`, **0.6755×**, **−32.45%**), while dual-span paths (default OpenLLMetry, agento11y SDK) bill \`$0.017802\` (1.3511×) due to duplicate spans.`

### X2. Line 26: wrong data provenance
`org_info` and the three overage metrics were measured **for the first time** in review; the original test did not query them, so calling it "re-verified" is wrong. Only `30000` was read during the original test (unarchived).
- Original: `- **User instance confirmation (measured; re-verified by independent review, not archived in original \`raw_results.json\`)**:`
- Replace with: `- **User instance confirmation (measured; \`included_usage = 30000\` was read at runtime in the original test, unarchived, and independently re-verified in review; \`org_info\` and the three overage metrics were first measured in review; none are archived in \`raw_results.json\`)**:`

### X3. Section 6 reproduction commands: M10 only half finished
1. Provider SDK versions are not pinned for the `agento11y` stack: neither RESULT lines 297–301 nor `STACK_UV_PKGS["agento11y"]` in `test_matrix.py` pin `anthropic`/`openai`/`google-genai`, so `uv` resolves the latest version under `<2`/`<3`, not necessarily the tested `1.17.0`/`2.54.0`/`1.75.0`. This contradicts "exact same package versions as the original test" on line 267.
   - RESULT lines 297–299 original: `uv run --no-project \` / `--with agento11y==0.23.0 --with agento11y-anthropic==0.23.0 \`
   - Replace with: insert `--with anthropic==1.17.0 --with openai==2.54.0 --with google-genai==1.75.0 \` before `--with agento11y==0.23.0 …`; in `test_matrix.py`, change `"agento11y": OTEL_BASE_PKGS + [` to `"agento11y": ["anthropic==1.17.0", "openai==2.54.0", "google-genai==1.75.0"] + OTEL_BASE_PKGS + [`.
2. The OpenLIT block is under "individual scenario", but runs the full matrix (writing ~65 more generations):
   - Original: `AGENTO11Y_OPENLIT_PYTHON=.venv-ao-openlit/bin/python \` / `python3 industry/grafana-agent-o11y/test_matrix.py`
   - Replace with: `.venv-ao-openlit/bin/python industry/grafana-agent-o11y/run_one.py anthropic openlit create/cache_write http://127.0.0.1:46011 ao-manual-olit` (if showing full-matrix reuse, place `AGENTO11Y_OPENLIT_PYTHON=… python3 …/test_matrix.py` on a separate line and note it writes ~65 generations).
3. Single-scenario commands omit starting the mock servers: `test_matrix.py` calls `mock_*.serve()` automatically, but `run_one.py` does not.
   - Line 267 original: `4. To reproduce individual scenarios per stack (exact same package versions as original test):`
   - Replace with: `4. To reproduce individual scenarios per stack (matching tested package versions; start \`mock_anthropic.py\` / \`mock_openai.py\` / \`mock_gemini.py\` from the repo root on local ports 46011/46012/46013 first — \`test_matrix.py\` starts them automatically, \`run_one.py\` does not):`

---

## 3. Required Fixes in CHANGES.md (Does Not Match Actual State)

- Line 18 M10: `(pinning exact original test package versions)` is inaccurate because the `agento11y` stack did not pin provider SDKs. After fixing X3, change to "pinned package versions for all stacks (including `anthropic==1.17.0`/`openai==2.54.0`/`google-genai==1.75.0` for `agento11y`)".
- Line 22: `(excluding all unarchived/unverified and inferred items)` is inaccurate because README line 5 still included unarchived `sigil:write`. After fixing R1, update this or state "unarchived items appear only with an explicit 'runtime observation, unarchived' label".
- Add a row recording this round's R1–R9 and X1–X3 changes.

---

## 4. Non-Blocking Suggestions

- README line 3 `15 locally self-hosted services (#24–#35)`: root README says "15 locally self-hosted or locally run services"; match that phrasing.
- README line 30 heading `(Responses extracts it)`: this is based on source code only, not measured. Suggest `(source shows Responses streams extract it)`.
- README line 31 `(must pass \`messages.stream(...).get_final_message()\` into \`final_response\` to avoid)`: RESULT says "can avoid"; suggest changing "must" to "can".
