English | [中文](REVIEW.zh-CN.md)

VERDICT: FIX

The numbers are reproducible: across 5 re-run scenarios, the readback server costs, token fields, and Tempo span counts match the original report item by item. All 47 scenarios and 10 probes in the raw JSON also match the RESULT tables.
Several items must be fixed before publication:
- account identifiers were leaked;
- the claim that "the official SDK itself is also hit" conflicts with the official documentation warning;
- the billing-level evidence for "no deduplication" is too weak;
- which cache-write attribute counts as "standard" is reversed;
- several "measured" claims have no archived evidence in this directory;
- the reproduction scripts cannot be re-run as-is.

Review date: 2026-12-01. Method: read-only review of RESULT.md, all scripts, and raw_results.json; verified official pricing and documentation text directly; inspected source code of `agento11y==0.23.0` and its provider helpers; re-ran 5 scenarios. No existing repo files were modified; only this file was created.

---

## 1. Required Text Changes

### M1. Leaked Account Identifiers (must redact, matching `../grafana-cloud/RESULT.md` style `<stack>` / `<instance-id>`)

| File | Location | Current | Change To |
|---|---|---|---|
| RESULT.md | Line 27 | Real `org_id` in parentheses | Delete parenthetical |
| RESULT.md | Line 46 | Real stack subdomain URL and real instance ID | `https://<stack>.grafana.net` (... instance ID `<instance-id>`) |
| RESULT.md | Line 56 | `username <real instance ID>` | `username <instance-id>` |
| RESULT.md | Line 68 | Real service account name in parentheses | `(Viewer-role service account)` |
| raw_results.json | `prom_snapshot.usage_gen_rate.result[0].metric` | Three real IDs in `"id"`, `"org_id"`, `"stack_id"` | Replace with `"<instance-id>"` / `"<org-id>"` / `"<instance-id>"` |
| raw_results.json | 5 `stderr_tail` entries | Start with local absolute path `/Users/<username>/Downloads/Code/tracecheck/...` | Change to repo-relative path `industry/grafana-agent-o11y/run_one.py:…`, or delete entirely (just a DeprecationWarning) |
| ao_common.py | Lines 16, 21 | Hardcoded instance ID and stack URL | Read from `grafana.env` (e.g., `GRAFANA_INSTANCE_ID`, `GRAFANA_URL`), leaving only placeholders in code. Note: `../grafana-cloud/gc_common.py` already committed those two values, so this avoids spreading them further; `org_id` appeared only in this directory and is a new leak |

No tokens were leaked: searching all files for `glc_` / `glsa_` / `eyJ` / `Basic xxx` / `Bearer xxx` / `TOKEN=` returned 0 hits. `Authorization` appears only in header-building code in `ao_common.py`, with no secret values on disk.

### M2. Finding 1 Item 3 ("the official agento11y SDK itself is also hit"): premise conflicts with official docs; must rewrite (RESULT line 193; update heading at line 190 as well)

- Official OTel ingestion docs state: "Don't opt in calls that the Agent Observability SDK already exports as generations, because you can create duplicate records."
- The SDK's normal path is `generations:export`. Because our token lacked `sigil:write`, this test instead added `agento11y.record=true` to the SDK's OTel spans, which the docs explicitly advise against.
- The 2× cost therefore came from resource-level `record=true` opting in both the native Anthropic SDK span and the `agento11y` SDK span. Do not write that the official SDK double-bills by default. Saying "must set `ANTHROPIC_OPEN_TELEMETRY=false` to eliminate" is also wrong: following the docs by not tagging SDK calls with `record=true` avoids it too.

Recommended replacement:
> **Measured under a non-documented path**: Because our token lacked `sigil:write`, we did not use the SDK's `generations:export` endpoint. Instead, we added resource-level `agento11y.record=true` to the OTel spans emitted by the SDK (official docs explicitly warn this can create duplicate records). Under this setup, the built-in OTel span (`com.anthropic.sdk.python`) from `anthropic==1.17.0` (pinned by `agento11y-anthropic==0.23.0`) was also ingested, producing 2 separate root spans per call and 2.0000× server cost (`anth-aosdk-cw`: `$0.017802` vs. `$0.008901` truth). Whether the native SDK `generations:export` path duplicates calls was **not tested**.

Similarly, "Server Cost" in all `agento11y SDK` rows of Tables 3.1 / 3.2 / 3.3 measures how the server prices OTel spans emitted by the SDK, not native SDK export pricing. Change the stack column on those rows to `agento11y SDK (OTel span + record=true)`. Also add to Section 5 Limit 2 that all such SDK rows used this non-recommended path.

### M3. "Does not deduplicate any form of duplicate span": wording exceeds test scope (line 190 heading)

We only tested two forms of duplication: two spans with different `span_id`s and identical attributes, and two instrumentors each emitting a span. Re-sending the same `trace_id+span_id` was not tested.
→ Change "any form of" to "parent-child or dual-root". Also cite the docs: official documentation already warns that duplicate opt-in creates duplicate records, so this is documented behavior rather than a hidden defect.

### M4. Billing-level "no deduplication" evidence is insufficient; downgrade to inferred or add verifiable evidence (lines 37, 194)

- `60.78 generations` does not appear anywhere in this directory, and the calculation ("60s integral") is unexplained.
- During review I ran `sum_over_time(...[2d:1m])*60` on `grafanacloud_agent_observability_instance_generation_items_per_second`. It read `63.03` before the re-run and `63.78` minutes after: adding ~5 qualifying generations raised the reading by only 0.75. This rate metric has high latency and sparse sampling (only 21 samples in 2 days), so its integral lacks the precision to distinguish 47 from 65.
- The integral also includes the smoke span and possibly other traffic sent during agy debugging.

Change line 194 to:
> **Inferred**: The cost metric is measured at 2×. Per the documented generation definition (each exported call counts as 1 generation), duplicate spans likely consume 2× generation quota as well. The billing rate metric integrates to ~63 (2-day window, including smoke and debug traffic; metric has latency), consistent with non-deduplication, but too coarse to serve as quantitative evidence.

Rewrite "measured at 60.78 generations (converging to ~65)" on line 37 in the same way.

### M5. Section 1.1 lacks evidence that this account is on the Free plan; "incurs no charges" argument is incomplete (lines 24–27)

- Line 27 cites `grafanacloud_org_agent_o11y_generations_included_usage = 30000` to "confirm free quota", but Pro also includes 30,000, so that value does not prove the account is Free.
- Review measured: `grafanacloud_org_info{org_grafana_cloud="free", org_contract_type="none"}`; `grafanacloud_org_total_overage = 0`, `grafanacloud_org_ai_tokens_overage = 0`, `grafanacloud_org_traces_overage = 0`.
- "Will not produce unexpected bills" on line 24 is an inference, not documentation text. The docs state only: "On the Free plan this is a hard limit, and you can't purchase additional generations."

Change line 27 to:
> Measured `grafanacloud_org_info` labels `org_grafana_cloud="free"`, `org_contract_type="none"`, confirming this account is on the Free plan; `grafanacloud_org_agent_o11y_generations_included_usage = 30000`; `grafanacloud_org_total_overage = 0`. Per documentation, the Free plan generation quota is a hard limit and cannot be extended with paid usage; therefore this test incurs no charges (inferred).

Change line 24 from "Documentation explicitly states ... will not produce unexpected bills" to "Documentation text: Free plan is a hard limit and additional generations cannot be purchased".

Also, line 37's "Evals & Guards consumption is `0 tokens`" has no archived evidence. Either attach the query and result, or change to "evaluations/guards not enabled; `grafanacloud_org_ai_tokens_overage = 0`".

### M6. Reversed which cache-write attribute is the "standard" name (line 197, plus probe notes at lines 178, 180)

- The new OTel GenAI semantic conventions repo `open-telemetry/semantic-conventions-genai` main branch (`model/gen-ai/registry.yaml`) uses `gen_ai.usage.cache_write.input_tokens`.
- The migrated old registry on opentelemetry.io used `gen_ai.usage.cache_creation.input_tokens`, now marked Deprecated/Moved.

→ Change "OpenLLMetry/OpenLIT non-spec `gen_ai.usage.cache_creation.input_tokens`" to "legacy semantic convention name `gen_ai.usage.cache_creation.input_tokens` (still used by OpenLLMetry/OpenLIT)".

### M7. Multiple claims labeled "measured" have no archived evidence in this directory; archive raw output or relabel

None of the following appear in `raw_results.json` (keyword searches all return 0):
- Plugin version `1.35.0` / `updated: 2026-11-23` / `jsonData` endpoints (lines 47–51);
- `HTTP 401 … invalid scope requested` (line 64);
- Both `403 permission denied …` responses (lines 69–70) and "`plugin.json` grants only to Editor/Admin" (line 68);
- `included_usage = 30000` (line 27; independently re-verified in review as 30000);
- `60.78` (see M4);
- Smoke span Tempo readback and `module.js` quote (lines 223–224).

Choose one: save redacted raw responses in `raw_probes.json`, or relabel those sentences as "runtime observation, unarchived". Review independently verified `30000`, Free plan status, and the line 223 behavior (see last row of the re-run table in Section 2). Plugin version and 401/403 were not re-verified.

### M8. Finding 3 (1h cache): split attribution between instrumentation and server (line 202)

- OpenLLMetry and OpenInference spans carry no TTL information at all (re-run readback confirmed: OpenLLMetry span has only `cache_creation.input_tokens=1900` and no 1h field), so the server cannot know it is a 1h write. Underbilling on those two paths is caused by instrumentation, not the server.
- Only two facts prove the server does not support 1h pricing: the price catalog lacks a 1h rate, and `sdk_only` plus `probe-anth-1h-ttl` carry the private attribute `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`, yet the server still bills at the 5m rate.
- Also, OTel semconv itself has no standard attribute for 1h writes.

→ After "Across `openllmetry`, ..., 1-hour cache write bills `$0.008901`" on line 202, add:
> OpenLLMetry/OpenInference/OpenLIT spans carry no TTL information so the server cannot distinguish them; evidence attributable to the server is the missing 1h catalog rate and the server ignoring the private 1h attribute.

### M9. Finding 5 Item 1: tone down "severe SDK defect" wording (lines 159, 210–212)

The source-code finding holds: `_chat_from_stream()` in `agento11y_openai/provider.py` and `_messages_from_stream()` in `agento11y_anthropic/provider.py` do not extract usage from `events` when `final_response is None`, whereas Responses streaming in the same file uses `_find_responses_final_from_events()` to recover the final response from `events`. My re-run also confirmed `Generation.usage` is all 0 and the server produces 0 cost series.

However, this happens only when the caller passes `events` without `final_response`, and `StreamSummary` provides a `final_response` field.
→ Change "severe SDK defect" to "inconsistent SDK behavior: Chat Completions / Messages streams do not extract usage from chunks when given only `events` (Responses streams do), losing all tokens and cost". Update the line 159 table verdict to match.

### M10. Reproduction scripts cannot be re-run as-is (PROTOCOL requires "so it can be re-run")

- Lines 30–34 of `test_matrix.py` hardcode 5 `/tmp/ind-agento11y-*-venv` paths that have been deleted, and the report provides no venv creation commands (including the OpenLIT `--override` command).
- → Add exact installation commands for every venv in RESULT Section 6, or switch to the repo's `uv run --no-project --with …` pattern (as used in the review re-run below).

---

## 2. Verification Evidence

### Pricing and Free-Tier Quota (Checked Against Official Pages)

| Claim | Official Source Text | Check |
|---|---|---|
| Three independent meters: Generations, Evaluation/Guard tokens, Telemetry | Billing docs: "Three meters run independently" | ✅ |
| Free: 30k generations/month + 25M system-initiated tokens/month | Pricing page: "Limited to 30k generations per month & 25M tokens per month for system-initiated usage (Evals & Guards)" | ✅ |
| Free is a hard limit | Billing docs: "On the Free plan this is a hard limit, and you can't purchase additional generations." | ✅ ("will not produce unexpected bills" is an inference; see M5) |
| Pro: $19/month platform fee, includes 30k/25M, overage $1.50/1k generations, $2/1M tokens | Matches pricing page text | ✅ |
| Metering and billing start 2026-10-01 | Billing docs: "Pricing and metering … start on October 1, 2026" | ✅ |
| Free telemetry quota 10k series / 50 GB / 14 days | Pricing page Metrics/Logs/Traces columns | ✅ |
| Formerly AI Observability, GA July 2026 | whats-new 2026-07-22 rename announcement; 2026-07-30 "now generally available" | ✅ |
| This account is on the Free plan with 0 current overage | Measured in review; see M5 | ✅ (missing in original report) |

**Cost conclusion (measured + docs)**: Account is on the Free plan, generation quota is a hard limit, and `total_overage = 0`. Original test (~65 qualifying generations) plus review re-run (~5) total ~0.23% of the monthly quota. This test incurred no cost and cannot incur cost. Side note (inferred): giving each scenario a unique `service.name` creates new `agento11y_*` Prometheus series per agent name, counting against the 10k active series free quota, but only a few dozen series are created and the impact is negligible.

### Re-run (measured)

Method: copied `run_one.py` and `ao_common.py` to a temp directory, changing only mock ports (46011–46013 → 46111/46112). Built environments from local cache with `uv run --offline --no-project --with …` using the same package versions as the original report: `anthropic==2.15.0`, `opentelemetry-sdk==1.45.3`, `opentelemetry-instrumentation-anthropic==0.63.1`, `openinference-instrumentation-anthropic==3.3.9`, and `agento11y==0.23.0` (which pulled in `anthropic==1.17.0`, `openai==2.54.0`). `service.name` prefix was `rev-agento11y-1201100844-*`. Sent 6 spans total (~5 qualifying generations). Credentials were read in memory only and never printed.

| Scenario | Original Report | Re-run: Sent / Tempo | Re-run: Readback Tokens | Re-run: Server Cost | Match? |
|---|---|---|---|---|---|
| Anthropic `create/cache_write` × OpenLLMetry (native SDK tracing on) | 2/2, `$0.017802` (2.0000×) | 2/2 (`com.anthropic.sdk.python` + `opentelemetry.instrumentation.anthropic`, 2 separate roots) | Both `in=1937, out=111`; one `cache_write.input_tokens=1900`, one `cache_creation.input_tokens=1900` | `$0.017802` | ✅ |
| Same, `ANTHROPIC_OPEN_TELEMETRY=false` | 1/1, `$0.008901` (1.0000×) | 1/1 | `1937/0/1900(cache_creation)/111` | `$0.008901` | ✅ |
| `create/cache_write_1h` × sdk_only | `$0.008901` (truth `$0.013176`, 0.6755×) | 1/1 | `1937/0/1900/111`, with `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900` | `$0.008901` | ✅ |
| `create/cache_read` × OpenInference | NONE (0 series) | 1/1 | Only `llm.token_count.*` (prompt 1954 / cache_read 1900 / cache_write 13 / completion 123) | 0 series | ✅ |
| OpenAI `chat_stream_usage/cached` × agento11y SDK (events only) | NONE; `Generation.usage` all 0 | 1/1 | No usage attributes on span; `Generation.usage` all 0 | 0 series | ✅ |
| Side check: content attributes | Line 223: no `gen_ai.input.messages` in Tempo | OpenLLMetry span sent with `gen_ai.input.messages`; absent on Tempo readback | — | — | ✅ (proves only "absent in Tempo"; "bodies stored in Agent Observability" remains inferred) |

### Raw JSON Audit

- Server costs for all 47 scenarios and 10 probes match the RESULT tables item by item.
- Ground-truth costs recomputed with `analyze.py` unit prices all match.
- Span counts match: 63 + 12 + 1 = 76; qualifying = 65.
- All 11 price catalog entries match Section 2.4.
- `agento11y-anthropic` requires `anthropic<2,>=0.79.0` and `agento11y-openai` requires `openai<3,>=1.66.0`, matching Finding 5 Item 2 (gemini pin not re-verified).
- `from_anthropic()` in `agento11y/usage.py` does not read `thinking_tokens` or `ephemeral_1h`, matching Finding 3 and Finding 5 Item 3.

### Cleanup

- No containers were started.
- No listeners remain on ports 46100–46199.
- Temporary directory (script copies, re-run output, pricing page snapshots) deleted.
- `uv run --with` used the local uv cache; user cache left intact.
- No git commit and no external posts made.

---

## 3. Publishable Summary (3 Lines)

1. Grafana Agent Observability's OTel ingest prices calls from a server-side catalog. Single-span costs for Anthropic 5-minute cache, OpenAI cache/reasoning, and Gemini thinking all match ground truth (1.0000×), and all three cache-write attribute names are recognized.
2. When one call emits two opt-in GenAI spans (e.g., native Anthropic SDK span plus OpenLLMetry/OpenLIT), the server does not deduplicate them and bills 2× (verified by re-run). 1-hour cache writes are always priced at the 5-minute rate (−32.45%). OpenInference spans lack `gen_ai.*` attributes and record 0 cost.
3. The test account is on the Free plan (hard generation limit); total usage was ~0.2% of the monthly quota with 0 overage and no charges incurred.
