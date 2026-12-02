English | [中文](REVIEW.zh-CN.md)

# New Relic Cloud RESULT.md Cross-Validation (Independent Review)

Review date: 2026-12-01. Rules: `industry/PROTOCOL.md` + `industry/CLOUD_PROTOCOL.md`.

**Bottom line**: Core numbers across all 7 Findings reproduce. Using fresh service names / appNames, I reran **3 groups totaling 10 scenarios/probes**. The token fields, event counts, truncation boundaries, and HTTP status codes read back via NerdGraph NRQL match RESULT.md; no core conclusion was refuted.
The required fixes are evidence and accounting issues: wire-byte traffic totals were miscalculated, two raw JSON files have no script that generates them, §1's claim about cost columns contradicts the tables, "exact 1 MB" overreaches, and the tiktoken claim lacks evidence. See VERDICT at the end.

I did not touch RESULT.md, the original agent's scripts, or the raw JSON files. The only new files are this file, `review_otlp.py`, `review_aim.py`, `review_limits.py`, and their outputs `review_raw_otlp.json`, `review_raw_aim.json`, `review_raw_limits.json`.

---

## 1. How I Verified

- **New run IDs**: `rv1201182932` (OTLP and APM agent), `rv1201182933` (limit probes). Service names / appNames use the `nrrv-` prefix (original agent used `nr-` / `nr-aim-` / `nr-lim-`), filtered strictly on readback to avoid reading the original agent's data.
- **Ports**: Mocks ran on 46231–46232 (OTLP) and 46241–46243 (APM agent), all within the assigned 46200–46249 range and separate from the original agent's 46211–46223.
- **Environments**: Reused the original agent's `/tmp/ind-newrelic-{openllmetry,openinference,agent}-venv`. Verified every package version matches RESULT §1: `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1`, `opentelemetry-sdk==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3`, `opentelemetry-instrumentation-{anthropic,openai}==0.63.1`, `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `newrelic==14.3.0`.
- **What was reused**: OTLP scenarios were sent via the original agent's `run_one.py` subprocess (it only emits traffic and prints emitted client attributes verbatim for comparison against readback). Limit probes reused `test_limits.send_raw_otlp()`. Readback, filtering, and comparison were written from scratch (`review_*.py`) without relying on the original raw JSON for conclusions. Original raw JSON was only used to cross-check RESULT table figures for non-rerun rows.
- **Credentials**: Loaded in memory only via `nr_common.load_secrets()`, never printed or written to disk. The APM agent received the license key via process env var, which was deleted (`del`) after reading.
- **Review traffic (measured)**:
  - OTLP `Span` stored: 9 (6 LLM spans: 6 sent, 6 stored; 3 limit probes: 5 sent, 2 rejected with 413).
  - Auto-synthesized events: 5 `LlmChatCompletionSummary`, 14 `LlmChatCompletionMessage`.
  - APM agent: 3 `LlmChatCompletionSummary`, 7 `LlmChatCompletionMessage`, 3 `Transaction`.
  - Limit probes on the wire: 2,131,968 B, of which 2,070,394 B were two 413-rejected raw POSTs sent specifically to distinguish 10^6 from 1 MiB (see R10).
  - Total is far below the 100 GB/month free tier.

## 2. Rerun Scenarios: RESULT Claims vs. My Readback (All Measured)

| # | Scenario / Path | RESULT Claim | My Readback (`nrrv-rv12011829xx-*`) | Verdict |
|---|---|---|---|---|
| R1 | Anthropic `create/cache_write`, `openllmetry`, OTLP | `Span` 2/2, both lossless; `aim-otel` synthesizes **2** Summaries with the same `request_id`, each `1937/111/2048`, no `cw` | 2 sent, 2 stored: `anthropic.messages.create` (scope `com.anthropic.sdk.python`, `cache_write.input_tokens=1900`) and `anthropic.chat` (OpenLLMetry, `cache_creation.input_tokens=1900`, `total=2048`), attributes verbatim. Summary **count=2**, `uniqueCount(request_id)=1` (`msg_mock_1`), `sum(prompt)=3874`, `sum(completion)=222`, `sum(total)=4096`—exactly **2.00×** truth. Neither Summary has any cache field | CONFIRMED |
| R2 | Anthropic `create/thinking`, `openllmetry`, OTLP | 2 Summaries (2.00×); SDK span carried canonical `gen_ai.usage.reasoning.output_tokens=650`, which `aim-otel` **dropped** | SDK span emitted and stored `gen_ai.usage.reasoning.output_tokens=650`. OpenLLMetry span had no reasoning attribute. Summary count=2, same `request_id`, each `29/800/829`; **neither** has `response.usage.reasoning_tokens`. Sum `58/1600/1658` = 2.00× | CONFIRMED |
| R3 | Anthropic `create/cache_write`, `openinference`, OTLP | `Span` 1/1, `llm.token_count.*` exact; 0 AI Monitoring events; `input.value` truncated to 4095, becoming invalid JSON | 1 sent, 1 stored: `prompt 1937 / completion 111 / prompt_details.cache_write 1900 / total 2048`, matching sent. **0** Summaries, **0** Messages. `input.value` stored 4095 chars, `json.loads` fails; `output.value` 489 chars, valid JSON. `NrIntegrationError` logged truncation warnings for `input.value` and `llm.input_messages.0.message.contents.0.message_content.text` | CONFIRMED |
| R4 | OpenAI `chat/reasoning`, `openllmetry`, OTLP | 1 Summary: `120/900/640/1020` (non-canonical `gen_ai.usage.reasoning_tokens` mapped) | Span carried `gen_ai.usage.reasoning_tokens=640`. 1 Summary: `prompt 120 / completion 900 / reasoning_tokens 640 / total 1020` | CONFIRMED |
| R5 | Anthropic `create/cache_write`, APM agent | `prompt 37 / completion 111 / total 148` (0.019× input); system missing from Messages | Summary: `prompt 37 / completion 111 / total 148`, `response.number_of_messages=2`. Messages contain only `user` and `assistant`, both `token_count=0` | CONFIRMED |
| R6 | Gemini `generate/thinking`, APM agent | `120 / 260 / 380` (0.289× output, 0.373× total; overwrote 1020 with 380) | Summary: `prompt 120 / completion 260 / total 380`, no thoughts field | CONFIRMED |
| R7 | OpenAI `chat_stream_no_usage/cached`, APM agent | Summary lacks `response.usage.*`; Message `token_count` filled with `system 1801 / user 1 / assistant 2` with no "estimated" flag | Summary has only `time_to_first_token`, no usage fields. Messages: `system 1801`, `user 1`, `assistant 2`. Only token-related key on Message is `token_count`, with no estimate flag. Agent source `newrelic/hooks/mlmodel_openai.py:203-204, 245-246, 618, 784-785` confirms: when full usage is present, the agent sets `token_count=0` with the comment "so the pipeline tokenizer does not run" | CONFIRMED (see §3 F4 for tiktoken) |
| R8 | Attribute value length (ASCII / CJK / emoji / JSON) | Truncated at 4,095 UTF-16 code units; UTF-8 safe; emoji truncated to 2,047; `json_5000` becomes invalid JSON | `ascii_4095` intact, `ascii_4096` → 4095. `zh_4095` intact (12,285 B), `zh_4096` → 4095 chars / 12,285 B, no U+FFFD. I **added** `emoji_2047` (4,094 UTF-16 code units): intact; `emoji_2048` (4,096 code units) → 2,047 emoji / 8,188 B, no U+FFFD. This proves the limit counts UTF-16 code units (not codepoints, which would keep 2,048 emoji) and steps back by one if a surrogate pair would be split. `json_5000` truncated to 4095, `valid_json=false`. Every truncated attribute produced an `NrIntegrationError` (`warn` / `IngestException` / `Bad Request`) matching RESULT verbatim | CONFIRMED |
| R9 | Attribute count (140 `a_*` + `gen_ai.usage.input_tokens=777` inserted last) | Kept 128: `a_000..a_126` plus `gen_ai.usage.input_tokens` | Kept 127 `a_*` (`a_000`…`a_126`) plus `gen_ai.usage.input_tokens=777`. `NrIntegrationError`: "…because the record had too many attributes." | CONFIRMED |
| R10 | OTLP/HTTP payload size | Raw 1,050,203 B returns 413, empty body, no `NrIntegrationError`; gzip 5 MB (5 KB on the wire) returns 200 and ingests | Raw **1,020,197 B** (new point between 10^6 and 2^20=1,048,576) returned **413**; raw 1,050,197 B returned 413. Both had empty bodies, stored nothing, and emitted no corresponding `big_blob` `NrIntegrationError` in the window (the sole `big_blob` warning came from the ingested gzip span). Gzip 5,000,205 B (5,123 B on wire) returned 200, truncated `big_blob` to 4095, and kept `input_tokens=42` | CONFIRMED (see §3 F6 for wording) |

## 3. Item-by-Item Verdicts

### Header / §1

- **Free tier** (100 GB/month, 4,095 / 255 / 128, 1 MB/POST): I did not re-fetch the pricing page. I measured 4,095 / 255 / 128 in R8/R9, and all match. 1 MB is consistent with measurements (see F6). **CONFIRMED (measured parts)**
- **"Stored NRDB events: 36 Span / 26 Summary / 67 Message"**: I did not recount on the account. Against the original raw JSON, totals are internally consistent: OTLP Summary 14 + APM 12 = 26, Message 38 + 29 = 67, Span 3 + 23 + 10 = 36. **Not rerun; internally consistent with raw**
- **"Total raw bytes … ~1.8 MiB on the wire"** (line 15) and §4 **"using < 2 MiB on the wire"** (line 153): **WRONG**. Summing `sent.*.wire_bytes` in the original agent's own `raw_limits_results.json`, limit probes alone total **2,603,867 B (≈2.48 MiB)** (500,201 + 950,201 + 1,050,203 + 92,368 + 1,712 + 5,126 + smaller probes). Adding ~246 KB of attributes from 23 LLM spans brings the total to ~2.7 MiB. Still small, but the reported number is wrong.
- **"Ground-truth list-price costs are shown in tables only for reference where relevant"** (line 33): **WRONG**. Every row's Cost column in §2 shows only `N/A`, with no ground-truth cost. PROTOCOL asks for "cost the service computed, compared with truth". Because New Relic computes no cost, `N/A` is fine, but this sentence contradicts the tables. See §4 for reference ground truth.
- Package versions, endpoints, "no server-side cost fields": Versions match. None of my readback Summaries, Messages, or Spans contained any cost attribute. **CONFIRMED**

### Finding 1: OTLP `Span` preserves token attributes losslessly — **CONFIRMED** (6 spans across R1–R4)

All 6 spans preserved `gen_ai.usage.*` (both `cache_write` and `cache_creation` spellings), `gen_ai.usage.reasoning.output_tokens`, and `llm.token_count.*` verbatim. I did not rerun the 1h TTL private attribute or the 15-key keyprobe. Minor nit: "15/15 GenAI content keys" is actually 14 content keys plus 1 `gen_ai.usage.input_tokens` (see `test_limits.py:170-186`), so the wording is imprecise.

### Finding 2: `aim-otel` bridge — **CONFIRMED** (R1–R4)

- 2.00× double counting under Anthropic + OpenLLMetry with identical `request_id`: measured (R1, R2).
- All cache fields dropped: measured (R1).
- Canonical `reasoning.output_tokens` dropped while non-canonical `reasoning_tokens` mapped: measured (R2 vs. R4).
- OpenInference completely invisible: reran 1/9 (R3), matching the claim.

### Finding 3: APM agent undercounting — **CONFIRMED** (R5, R6)

Anthropic `37/111/148` and Gemini `120/260/380` match RESULT identically. Recomputed ratios: 37/1937 = 0.0191, 148/2048 = 0.0723, 41/1954 = 0.0210, 164/2077 = 0.0790, 260/900 = 0.2889, 380/1020 = 0.3725. Every percentage in §2.2 and F3 (−98.1% / −97.9% / −92.1%~−92.8% / −71.1% / −62.7%) is exact.

Addition: Gemini's `system_instruction` is **also** absent from APM Messages (R6 has only `user` and `model`, `number_of_messages=2`), not just Anthropic's `system=`. Worth adding to F3.

### Finding 4: Backend tokenizer populates `token_count` when usage is absent — **CONFIRMED, but one phrase lacks evidence**

Numbers and behavior reproduced (R7). In original raw, OTLP `oai-ollm-nousg` Messages have no `token_count`, while OTLP Messages with usage have `token_count=0` (same in my R1–R4).

However, "matching `o200k` tiktoken" **has no evidence**: none of the three venvs has `tiktoken` installed, and no script computes it. Either supply evidence or label it inferred.

One detail worth adding: in R7, the stored system message `content` is only **4,096 characters** (truncated from 8,700), yet `token_count` is 1801—roughly the full prompt's token count. This implies tokenization runs on the full content before truncation (inferred).

### Finding 5: 4,095 UTF-16 limit and `NrIntegrationError` — **CONFIRMED** (R8, R9, plus R1 / R4)

On OpenLLMetry spans, `gen_ai.system_instructions` stored 230 chars and `gen_ai.input.messages` stored 315 chars (R4), both valid JSON, matching RESULT's `8733→230` and `8828→315`. Both keys emitted `NrIntegrationError` truncation warnings. I did not separately verify inner-content 200-char truncation or `has_blob`.

### Finding 6: 1 MB enforced on compressed wire bytes — **CONFIRMED, wording needs narrowing**

413, absence of `NrIntegrationError`, and gzip bypass all reproduced (R10).

However, RESULT only sent 950,201 B (200) and 1,050,203 B (413), yet §4 claims "verified the exact 1 MB wire limit", which overreaches. My added 1,020,197 B point was also rejected, placing the ceiling in **(950,201, 1,020,197] B**. This rules out 1 MiB and is consistent with "1 MB = 10^6 B", but the exact boundary was not measured.

### Finding 7: No cost computation — **CONFIRMED**

None of my readback Summaries, Messages, or Spans had cost fields. The AI Costs / Cloud Cost Intelligence note was already labeled inferred; not checked.

### §4 Limits / Reproducibility — **WRONG (reproducibility)**

- RESULT §1 lists `test_otlp_llm.py → raw_otlp_llm_results.json, raw_otlp_llm_summaries.json`. However, `test_otlp_llm.py` writes only `raw_otlp_llm_results.json`, storing only Summary **counts** (`llm_summary_from_otlp_count`). **No script in the directory** produces `raw_otlp_llm_summaries.json`, yet the entire "Auto-Synthesized Summary" column in §2.1 depends on it.
- Field names in `raw_limits_results.json` do not match the current `test_limits.py`: raw has `presence.grpc4317`, `attrcnt_report.a_first5`, `total_keys`, `gen_ai_input_tokens`, while the script writes `grpc_4317`, `a_keys_first_5`, `total_span_keys`, `token_val`. Raw was clearly generated by another version of the script. The underlying numbers verified fine on rerun, but rerunning the committed scripts cannot reproduce these raw files.
- The "3 smoke" spans mentioned in text also have no corresponding script.

## 4. Token / Cost Ground-Truth Audit (Truth from mock files; rates from PROTOCOL list prices; New Relic does not compute cost, so this table is for reference—calculated by me, not measured)

Rates: Anthropic uses PROTOCOL's Sonnet 5.5 list prices (2/10 per 1M, cache read 0.10, 5m write 2.5, 1h write 4). Note that mock requests send model id `claude-sonnet-4-5`, which is not in PROTOCOL's price table; RESULT should state which rates apply. Both gpt-5 and gemini-2.5-pro are 1.25/10, cached 0.125.

| Scenario | Truth Tokens (in / cr / cw / out) | Truth Cost | Cost from APM Agent Stored Tokens | Cost from `aim-otel` 2 Summaries (all prompt at input rate) |
|---|---|---:|---:|---:|
| Anthropic `cache_write` (5m) | 37 / 0 / 1900 / 111 | $0.0059340 | $0.0011840 (0.200×) | $0.0099680 (1.680×) |
| Anthropic `cache_read` / `create_stream` | 41 / 1900 / 13 / 123 | $0.0015345 | $0.0013120 (0.855×) | $0.0102760 (6.697×) |
| Anthropic `thinking` | 29 / 0 / 0 / 800 | $0.0080580 | $0.0080580 (1.000×) | $0.0161160 (2.000×) |
| Anthropic `cache_write_1h` | 37 / 0 / 1900(1h) / 111 | $0.0087840 | $0.0011840 (0.135×) | $0.0099680 (1.135×) |
| OpenAI `chat/cached` | 2006 (incl. 1920 cached) / 300 | $0.0033475 | $0.0055075 (1.645×, no cached split) | 1 Summary only: $0.0055075 (1.645×) |
| OpenAI `chat/reasoning` | 120 / 900 (incl. 640 reasoning) | $0.0091500 | $0.0091500 (1.000×) | 1 Summary only: $0.0091500 (1.000×) |
| Gemini `generate/thinking` | 120 / 260 + 640 thoughts | $0.0091500 | $0.0027500 (0.301×) | (OpenLLMetry) 1 Summary only: $0.0091500 (1.000×) |

Every truth token column and ratio column in RESULT (0.019× / 0.021× / 0.072× / 0.079× / 0.289× / 0.373× / 2.00× / 2.008×) was recomputed against mock ground truth with **0 mismatches**. 2.008× = (124+123)/123.

## 5. Leak Check

Loaded all three credential values in memory only and searched every file under `industry/newrelic/` (including this file, my three scripts, three `review_raw_*.json`, and all original agent files) for license key, user key, account ID, `NRAK-` prefix, email regex, `/Users/` paths, and `entity.guid` / `entityGuid`. **0 hits.**

---

Required fixes (token figures in §2 tables need no changes):
1. **Traffic accounting**: Change "~1.8 MiB on the wire" (line 15) and "< 2 MiB" (line 153) to actual figures: 2,603,867 B (≈2.48 MiB, incl. 1,050,203 B 413-rejected payload) for limit probes plus ~0.25 MB for LLM spans, totaling ~2.7 MiB.
2. **Reproducibility**: Add the script that generates `raw_otlp_llm_summaries.json` (or merge Summary/Message readback into `test_otlp_llm.py`); align field names between `test_limits.py` and `raw_limits_results.json` (regenerate with current script or commit the actual script version used); document in §1 how the "3 smoke" spans were sent.
3. **Cost note**: Line 33 claims tables include reference truth costs, but they only show `N/A`. Either add a truth-cost column (see §4) or delete that sentence, and state which price table applies to `claude-sonnet-4-5`.
4. **F6 / §4 wording**: Replace "exact 1 MB wire limit" with "limit falls between 950,201 B (200) and 1,050,203 B (413)". Optionally include the review data point: 1,020,197 B also returns 413, placing the limit < 1 MiB and consistent with 10^6.
5. **F4**: Add evidence for "matching o200k tiktoken" or relabel it inferred.
6. Optional: Change F1 "15/15 content keys" to "14 content keys + 1 token attribute"; add to F3 that Gemini `system_instruction` is also omitted from APM Messages; add to F4 that system content is stored at 4,096 chars while `token_count` reflects the full content.

VERDICT: FIX — 1) Correct wire byte total (≈2.6–2.7 MiB, not ~1.8 / <2 MiB); 2) Add or align scripts generating `raw_otlp_llm_summaries.json` and `raw_limits_results.json`; 3) Fix line 33 cost statement (add truth-cost column or remove sentence) and specify Sonnet pricing; 4) Change "exact 1 MB" to a bounded range; 5) Back up or relabel the tiktoken claim as inferred.
