English | [中文](REVIEW.zh-CN.md)

# Braintrust Cloud RESULT.md Cross-Verification (Independent Review)

Review date: 2026-12-01. Rules: `industry/PROTOCOL.md` + `industry/CLOUD_PROTOCOL.md`. `RESULT.md` was not modified.

Conclusion first: **all numbers are reproducible**. I wrote my own worker and orchestration scripts (without reusing the original author's `run_otlp_one.py` / `run_native_one.py` / `test_*.py` / `analyze.py`). Using a new run id `rv182129` and new service names `rv182129-<slug>`, I reran 11 scenarios covering Findings 1–4 and 6–8 of RESULT. I then read back the results using BTQL (`shape => 'spans'` and `'summary'`) and REST `/v1/project_logs/{id}/fetch`. Token fields, `estimated_cost()`, summary aggregations, row counts, and parent-child structures all match RESULT. I also hand-calculated the ground-truth values and ratios in the §2 tables from mock usage; all match.
Only text edits are needed: the multiplier range in the Finding 3 heading does not match its own table; one inference is labeled as measured; and some cross-reference numbers are ambiguous.

---

## 0. Review Method and Usage

- **Scripts (all newly written)**: `review_worker.py` (runs one call in each of the 4 `/tmp/ind-braintrust-*-venv` environments already built by the original author, setting up its own TracerProvider / OTLP exporter / `init_logger`), `review_rerun.py` (starts mocks, invokes the worker, runs BTQL/REST readback, computes independent ground truth).
- **Ports**: mocks used 46071 (Anthropic) and 46072 (OpenAI), within the allocated range 46050–46099. Docker was not used.
- **Versions** (`uv pip list` measured, matching RESULT §1): `anthropic 2.16.0`, `openai 3.61.0`, `google-genai 3.6.1`, `opentelemetry-sdk 1.45.3`, `opentelemetry-instrumentation-anthropic/openai 0.63.1`, `openinference-instrumentation-anthropic 3.3.9` / `-openai 0.1.77`, `openlit 1.45.0`, `braintrust 0.54.0`.
- **Readback completeness**: querying by `root_span_id IN (...)` returned 22 rows and 13 traces. Querying by time window `created >= 2026-12-01T23:21:24Z` also returned 22 rows and 13 traces, with no extra traces in the window that did not belong to me. REST fetch returned HTTP 200; 22 of the most recent 30 rows were mine.
- **My usage**: sent two rounds in total, 22 rows and 13 traces each. The first round was written, but BTQL timed out during readback (`TimeoutError`, results not saved). I added retries and resent a round with a new run id. Total: **44 rows, 26 traces**, ~0.1 MB, less than 0.01% of the free tier.
- **Evidence files**: `review_run.log` (readback details), `review_raw.json` (redacted raw BTQL rows), `review_sent.json` (sender-side spans and usage attributes).

---

## 1. Item-by-Item Conclusions

### Free Tier (top of RESULT) — CONFIRMED
Re-fetched <https://www.braintrust.dev/pricing> on 2026-12-01: Starter plan is $0/month, including 1 GB processed data ($4/GB overage), 10k scores ($2.50/1k overage), 10 Braintrust credits, 14-day retention, and unlimited users, projects, etc. Matches RESULT.

### Usage Counts (78 traces / 118 rows) — CONFIRMED (independently measured)
I ran a full BTQL count on the project: `count(1)=162`, `count_distinct(root_span_id)=104`. Subtracting my two rounds (44 rows, 26 traces) yields **118 rows, 78 traces**, matching RESULT exactly. `created < 23:00Z` has only 1 `llm` row, which is the smoke probe.
Numbers in the raw JSON also match: `total_queried_roots=72` (54+18), `total_retrieved_spans=108` (61+11+36). Follow-up is 9 rows, 5 traces. OTLP attribute byte count recalculated from `raw_sent.json` is 608,861, matching.

### Pricing Table (§1) — CONFIRMED
Unit prices back-calculated from my own readback of `estimated_cost_breakdown()`:
- claude-sonnet-4-5: input 0.005811/1937 = $3.00/M, cache read 0.00057/1900 = $0.30/M, 5m write 0.0015/400 = $3.75/M, 1h write 0.009/1500 = $6.00/M, output 0.001665/111 = $15.00/M;
- gpt-5: input 0.00015/120 = $1.25/M, output 0.009/900 = $10.00/M.

gemini-2.5-pro was not rerun this time; only raw JSON was checked. Also, RESULT notes that PROTOCOL lists Sonnet 5.5 ($2/$10), whereas the mock requests `claude-sonnet-4-5`. Under PROTOCOL's rule "use the backend's own pricing table", this handling is compliant.

### Ground Truth and Ratio Calculations (§2 Full Table) — CONFIRMED
Mock usage was verified against the source code of `mock_anthropic.py` / `mock_openai.py` / `mock_gemini.py`. Hand-calculated results (unit: microdollars, $10⁻⁶):
- Anthropic: cache_write 111+7125+1665 = **8901**; cache_read 123+570+48.75+1845 = **2586.75**; thinking 87+12000 = **12087**; cw_1h 111+11400+1665 = **13176**; mixed 111+1500+9000+1665 = **12276**.
- OpenAI/Gemini: cached 107.5+240+3000 = **3347.5**; reasoning/thinking 150+9000 = **9150**.
- Spot-checked error paths:
  - SDK span ignores cache_write: 1937×3+1665 = 7476 → 0.8399× / 0.5674× / 0.6090×;
  - SDK cache_read missing cw: 54×3+570+1845 = 2577 → 0.9962×;
  - OLLM streaming +1: 2601.75 → 1.0058×;
  - OpenLIT clamped to 0: cw case 7125+1665 = 8790, cr case 570+48.75+1845 = 2463.75 → 0.9524×;
  - Double-counted sums: 16377 → 1.8399× / 1.2429× / 1.3341×; 5163.75 → 1.9962×; 5178.75 → 2.0020×; 16266 → 1.8274× / 1.2345×; 5040.75 → 1.9487×;
  - OpenLIT fabricated usage: 4359×1.25+50 = 5498.75 → 1.6426×;
  - OpenLIT drops thoughts: 150+2600 = 2750 → 0.3005×.

All match the tables; no miscalculated rows were found. I also ran the original author's `analyze.py --compact`; its 66 lines of output match the §2 tables row by row.

### Finding 1 (OTLP ignores spec name `cache_write.input_tokens` and SDK private TTL attributes) — CONFIRMED
- Reran `sdk-cw`: 0.007476 / 0.008901 = **0.8399×**.
- Reran `sdk-cwmix`: 0.007476 / 0.012276 = **0.6090×**.
- Both spans preserved `gen_ai.usage.cache_write.input_tokens=1900` verbatim in metadata; cwmix also preserved `anthropic.usage.cache_creation.ephemeral_5m_input_tokens=400` and `ephemeral_1h_input_tokens=1500`. However, metrics only had `prompt_tokens=1937 / prompt_cached_tokens=0 / completion_tokens=111`, and breakdown billed all 1937 tokens as `promptUncachedTokens`.
- Spec check: the OTel GenAI registry (`semantic-conventions-genai` main branch) defines `gen_ai.usage.cache_write.input_tokens`, not `cache_creation`. Braintrust's own attribute mapping docs (`/integrations/sdk-integrations/opentelemetry/attributes`) only list `gen_ai.usage.cache_creation.input_tokens → metrics.prompt_cache_creation_tokens`. Therefore, RESULT's judgment on which name is the spec name is correct, and the "reverse compatibility" conclusion holds, consistent with README #24.
- `sdk-cw1h` (0.5674×) was not rerun here. It uses the same mapping path as cwmix and follows directly from the cwmix readback.

### Finding 2 (Native SDK is 1.0000× across all 20 scenarios with usage) — CONFIRMED (sampled rerun)
- `nat-cwmix`: the llm span had `prompt_cache_creation_5m_tokens=400` and `1h=1500`; breakdown billed 5m at $0.0015 and 1h at $0.009, totaling **$0.012276 = 1.0000×**.
- `nat-str-cw1h` (streaming): span name `anthropic.messages.stream`, `1h=1900`, **$0.013176 = 1.0000×**. This confirms the TTL split from `message_start` is preserved under streaming.
- Count check: 18 main matrix + 3 follow-up streaming = 21; minus 1 without usage gives exactly 20.
- Native OpenAI and Gemini scenarios were not rerun; only raw JSON was checked (`analyze.py` outputs 1.0000× for all).
- Additional observation (does not affect the conclusion, optional to add to RESULT): the native TTL split path does **not** write `metrics.prompt_cache_creation_tokens`; that field is 0 in summary, and cache writes only appear in the 5m/1h fields. The OTLP path only writes `prompt_cache_creation_tokens`. Like Finding 6, this is a field split: dashboards summing only `prompt_cache_creation_tokens` will miss native SDK cache writes. This is inferred from the measured fields.

### Finding 3 (No deduplication under any topology) — Behavior CONFIRMED; heading and opening range WRONG
- Dual roots, reran `ollm-cr`: 2 traces, each summary has `llm_calls=1`, summing to 0.00258675 + 0.002577 = **1.9962×**.
- Sibling nodes, reran `ollm-cr-outer`: 2 llm spans under 1 task root. Summary is `llm_calls=2, prompt_tokens=3908, completion_tokens=246, estimated_cost=0.00516375`, matching RESULT verbatim.
- Native + OTLP mixed, reran `nat-plus-otlp`: native child span 0.00258675 plus a separate SDK OTel root 0.002577, summing to **1.9962×**.
- Parent-child nesting (OpenLIT) was not rerun. Raw JSON shows `anthropic.messages.create` has `span_parents` set to `chat claude-sonnet-4-5`, matching the description.
- **WRONG**: the heading says "doubling cost to `1.83×–2.00×`", and the dual-root bullet says "summing to `1.8399×–2.0020×`". Yet in §2.1's own table, dual-root cw1h is **1.2429×**, cwmix is **1.3341×**, and OpenLIT nested cw1h is **1.2345×**—all doubled on top of OTLP 1h undercounting. Relative to ground truth, the correct range should be **1.23×–2.00×**; alternatively, reword as "always ~2× relative to a single span's cost".
- **Labeling issue**: the mixed-mode bullet ends with "unless `ANTHROPIC_OPEN_TELEMETRY=false` is set", but native + OTLP with SDK OTel disabled was not tested; only OpenLLMetry's nootel control group was tested. That clause should be labeled **(inferred)**, or backed by an additional probe.

### Finding 4 (OTLP 1h cache writes always undercounted) — CONFIRMED
- Reran `oinf-cw1h`: `prompt_cache_creation_tokens=1900`, billed at the 5m tier ($0.007125), totaling **$0.008901 = 0.6755×**.
- For the sdk path (the 0.5674× class), see the rerun under Finding 1.
- The engine itself supports two-tier TTL pricing, as confirmed by the breakdowns of `nat-cwmix` and `nat-str-cw1h`.

### Finding 5 (First-class OpenInference support) — CONFIRMED (partial)
- `oinf-cw1h` readback confirms `llm.token_count.prompt_details.cache_write` is mapped to `prompt_cache_creation_tokens`, and Braintrust docs also list this mapping.
- Comparisons with Laminar, Opik, etc. cite README #29/#36; numbering checked out.
- Wording issue: "Finding #8" / "Finding #13" in parentheses refer to **README** #8 (1h TTL) and #13, but RESULT itself has a Finding 8 (log rows), which is easy to misread.

### Finding 6 (OpenLLMetry reasoning stored in `metrics.reasoning_tokens`) — CONFIRMED
- Reran `ollm-oai-reas`: the span has `reasoning_tokens=640`, and does not have the `completion_reasoning_tokens` key. Summary has `completion_reasoning_tokens=0`, `reasoning_tokens=640`, cost **$0.00915 = 1.0000×**.
- Minor issue: the §2.2 `responses/reasoning` row and §2.3 `generate/thinking` (openllmetry) row state "`completion_reasoning_tokens=0`". In measured readback, the span level **does not have this key**; 0 only appears in summary. Finding 6's body text (unset, 0 in summary) is accurate; the tables should match that wording.

### Finding 7 (OpenLIT exclusive input clamped to 0) — CONFIRMED
Reran `olit-nootel-cr`:
- `prompt_tokens=41`, `cached=1900`, `cache_creation=13`, `tokens=164`;
- `metrics.cost=0.00258675`, from `gen_ai.usage.cost`;
- `estimated_cost=0.00246375`, i.e., **0.9524×**;
- breakdown has no `promptUncachedTokens` entry, confirming clamping to 0.

Matches RESULT. `max(0, 41-1900-13)` is a mechanism inferred from breakdown, and readback is consistent with it.

### Finding 8 (Streaming span events stored as separate `log` rows) — CONFIRMED
- Reran `ollm-oai-nousg`: 1 llm span plus 4 `log` rows for `gen_ai.content.completion.chunk`, 5 rows total. The log rows have `is_root=true`, empty metrics, and `ec=None`. Summary has `llm_calls=1` and `estimated_cost=None`, unaffected by these rows.
- Addition: Braintrust docs explicitly state "OpenTelemetry span events … are also stored as separate log rows". This is documented intended behavior, not a defect. RESULT should cite that doc line so readers do not mistake it for a bug.

### Other (§1 / §4)
- "Auto-creates project on first OTLP write": could not be re-verified because the project already existed; querying found only 1 project named `tracecheck`, and RESULT has no archived evidence. Suggest marking (inferred) or citing the source.
- End of Finding 2, "unlike OpenLIT / Grafana agento11y, installs without conflict": the Braintrust side is measured; the other two used for comparison cite conclusions from other directories, so the source should be noted.
- Leak check: scanned all files under `industry/braintrust/` (including the original author's RESULT.md, raw JSON, scripts, and my new files): 0 API keys, 0 org names, 0 email addresses, 0 local paths. UUIDs in raw JSON appear only in the row `id` field (native SDK row ids), with no project_id / org_id fields.

---

## 2. Changes Required

1. **Finding 3 heading and opening paragraph**: change "`1.83×–2.00×`" / "`1.8399×–2.0020×`" to **`1.23×–2.00×`** relative to ground truth (cw1h / cwmix / OpenLIT cw1h are 1.2429× / 1.3341× / 1.2345×); or rewrite as "~2× relative to a single span's cost".
2. **Finding 3 mixed-mode bullet**: mark "unless `ANTHROPIC_OPEN_TELEMETRY=false` is set" as **(inferred)**, or add a test for native + OTLP with SDK OTel disabled.
3. **Cross-reference numbering**: write all references to README (table entries #2/#4/#13/#18/#19/#25, and "Finding #8/#13" in Finding 5) uniformly as "README #N" to avoid confusion with RESULT's own Findings 1–8.
4. **Optional (Nits)**:
   - In the OLLM reasoning rows of §2.2 and §2.3, change "`completion_reasoning_tokens=0`" to "key absent at span level (0 in summary)";
   - In Finding 8, cite the official doc statement that span events are stored as log rows;
   - Add a note that the native TTL split path does not write `prompt_cache_creation_tokens`;
   - In §1, cite a source for "auto-creates project" or mark it inferred.

VERDICT: FIX — 1) Change Finding 3's multiplier range to 1.23×–2.00× (or reword as "~2× relative to a single span"); 2) Mark the `ANTHROPIC_OPEN_TELEMETRY=false` clause in Finding 3 as inferred; 3) Prefix all README references with "README".
