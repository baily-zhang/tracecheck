English | [中文](REVIEW.zh-CN.md)

# LangSmith Cloud RESULT.md Cross-Validation (Independent Review)

Review date: 2026-12-01. Rules: `industry/PROTOCOL.md` + `industry/CLOUD_PROTOCOL.md`.

Bottom line: the numbers reproduce. Using my own scripts and a new run id, I reran 7 scenarios plus 1 real gRPC probe. The token fields, costs, and run counts read back from the LangSmith API match RESULT.md item for item. I also independently recomputed all 32 rows of cost/truth/ratio in RESULT §2 from mock ground truth and LangSmith's own price table, with 0 mismatches.
The required fixes are all wording and evidence issues: wrong description of the gRPC probe method, table cross-reference numbers colliding with this document's Finding numbers, an overstated sentence in Finding 1, and local username paths left in raw JSON. See VERDICT at the end.

I did not modify RESULT.md, the original agent's scripts, or the raw JSON files. The only new files are this file and the `review/` directory.

---

## 1. How I Verified

- **Independent scripts** (no imports from the original agent's `ls_common.py` / `run_one_*.py`):
  - `review/rev_one.py`: single-scenario runner (OTLP / `wrap_*` / real gRPC); credentials loaded in memory only from `~/.tracecheck-secrets/langsmith.env`.
  - `review/rev_driver.py`: starts local mocks on ports **46031–46033** (separate from the original agent's 46011–46013), runs each scenario in a subprocess, waits 30 seconds, reads back via `langsmith.Client.list_runs(project_name="tracecheck", start_time=…)`, and matches on my own `service.name` / tag / `OTEL_TRACE_ID`. Also paginates `GET /api/v1/model-price-map`.
  - `review/rev_math.py`: recomputes every row of RESULT §2 from mock ground truth and LangSmith BUILTIN prices.
  - Evidence: `review/rev_readback.json` (emitted span attributes + readback runs, without org/tenant/project/session IDs), `review/rev_pricemap.json`.
- **New run id**: `rev01181008`; service names and tags are `rev01181008-<scenario>`.
- **Fresh venvs** (`/tmp/rev-langsmith-{ollm,oinf,sdk}`, pinned to the versions reported in RESULT): `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1`, `opentelemetry-sdk==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3` (sdk venv also installed `-proto-grpc==1.45.3`), `opentelemetry-instrumentation-anthropic==0.63.1`, `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `langsmith==0.16.4`.
- **Traffic (measured)**: Project `tracecheck` had **48** runs before the rerun and **56** runs after, adding 8 runs in the window (2+1+1+1+1+1+1; 0 for the gRPC probe). No large payloads were sent.
- Other checks: server `client.info`; official docs <https://docs.langchain.com/langsmith/trace-with-opentelemetry> and <https://docs.langchain.com/langsmith/billing>; installed package source code.

## 2. Rerun Scenarios: RESULT Claims vs. My Readback (All Measured)

| # | Scenario / Stack | RESULT Claim | My Readback (`rev01181008-*`) | Verdict |
|---|---|---|---|---|
| R1 | `create/cache_write_1h`, `openllmetry`, default (SDK built-in OTel on) | 2 runs, each `1937/cw 1900/111/2048`, each `$0.008901`, total `$0.017802`, **1.3511×** vs. truth `$0.013176` | 2 **root** runs: `anthropic.messages.create` (scope `com.anthropic.sdk.python`) and `anthropic.chat` (OpenLLMetry), with different OTel trace IDs. Each has `prompt 1937 / completion 111 / total 2048`, `prompt_token_details={cache_creation:1900, cache_read:0}`, `prompt_cost_details={cache_creation:0.007125}`, `total_cost=0.008901`. Sum `0.017802`, **1.3511×** | CONFIRMED |
| R2 | `create/cache_write_1h`, `openllmetry`, `ANTHROPIC_OPEN_TELEMETRY=false` | 1 run, `$0.008901`, **0.6755×** (1h write billed at 5m rate) | 1 run (`anthropic.chat`), `cache_creation=1900`, `total_cost=0.008901`. `0.007125/1900 = $3.75/M`, which is the 5m rate. **0.6755×** | CONFIRMED |
| R3 | `create/cache_read`, `openinference` (Anthropic) | `prompt_token_details={}`, `$0.007707`, **2.9794×** | Client span emitted `llm.token_count.prompt_details.cache_read=1900` and `cache_write=13`, but readback is `prompt 1954 / completion 123`, `prompt_token_details={}`, `prompt_cost=0.005862` (=1954×$3/M), `total_cost=0.007707`. **2.9794×** | CONFIRMED |
| R4 | `chat/cached`, `openinference` (OpenAI) | `in_det={}`, `$0.0055075`, **1.6453×** | Span emitted `llm.token_count.prompt_details.cache_read=1920`, readback is `prompt 2006 / completion 300 / total 2306`, `prompt_token_details={}`, `prompt_cost=0.0025075` (=2006×$1.25/M), `total_cost=0.0055075`. **1.6453×** | CONFIRMED |
| R5 | `create_stream/cumulative`, `wrap_anthropic` | Caller raises `TypeError: accumulate_event() missing 1 required keyword-only argument: 'json_bufs'`; leaves a `pending`, `error=None`, `$0` run | Exception text matches RESULT verbatim. Readback shows 1 `ChatAnthropic` run: `status=pending`, `error=None`, `outputs=None`, `end_time=None`, all tokens 0, `total_cost=0.0` | CONFIRMED |
| R6 | `create/cache_write_1h`, `wrap_anthropic` | `ephemeral_1h_input_tokens=1900`, `$0.013176`, **1.0000×** | `prompt_token_details={ephemeral_1h_input_tokens:1900}`, `prompt_cost_details={ephemeral_1h_input_tokens:0.0114}` (=1900×$6/M), `total_cost=0.013176`. **1.0000×** | CONFIRMED |
| R7 | `generate/thinking`, `wrap_gemini` | `120 / 260 / 1020`, `reasoning=640`, `$0.00655`, **0.7158×** | `prompt 120 / completion 260 / total 1020`, `completion_token_details={over_200k:0, reasoning:640}`, `prompt_cost=0.00015`, `completion_cost=0.0064`, `completion_cost_details={reasoning:0.0064}`, `total_cost=0.00655`. **0.7158×** | CONFIRMED |
| R8 | Real OTLP/gRPC export to `api.smith.langchain.com:443` (TLS, HTTP/2, `opentelemetry-exporter-otlp-proto-grpc`) | RESULT only did an HTTP/1.1 urllib POST (see §4 Fix 1) | Export returned `FAILURE`; exporter log: `Failed to export traces to api.smith.langchain.com:443, error code: StatusCode.UNIMPLEMENTED, error details: Received http2 header with status: 404`. No new run in project | Claim CONFIRMED; evidence method needs fixing |

## 3. Item-by-Item Verdicts

### Header / §1 Claims

| Claim | Verdict | Evidence |
|---|---|---|
| Free tier: Developer plan, personal orgs capped at 5,000 traces/month until card is added (quoting billing page) | CONFIRMED (docs) | Billing page quote: *"Personal organizations are limited to 5,000 free traces per month until a credit card is added."* |
| Usage: 48 total runs in project `tracecheck` | CONFIRMED (measured) | `list_runs(project_name="tracecheck")` counted 48 before my rerun |
| Server version `0.19.6`; `batch_ingest_config` has `use_multipart_endpoint=True, size_limit=100, size_limit_bytes=20971520` | CONFIRMED (measured) | `client.info` matches |
| `/api/v1/model-price-map` has 1,317 BUILTIN entries; `claude-sonnet-4-5` 3/15, cache read 0.30, 5m 3.75, 1h 6.00 (`ephemeral_1h_input_tokens` / `ephemeral_1hr_input_tokens`); `gpt-5` 1.25/10, cached 0.125, reasoning 10; `gemini-2.5-pro` ≤200k 1.25/10, cached 0.125 | CONFIRMED (measured) | Header `x-pagination-total: 1317`; paginated 100/page across all 1,317 entries, all scope `BUILTIN`, rates match. Note: `gemini-2.5-pro` has 4 BUILTIN entries, two at $2.5/$15 (one with `prompt_tokens_above=200000`, another with no threshold and `start_time=2026-10-27`). Actual billing used $1.25/$10 (R7 `prompt_cost=0.00015`), so no result is affected, though RESULT's table simplified this |
| Price map lacks a `cache_creation` key, yet `cache_creation` is billed at the 5m rate $3.75/M | CONFIRMED (measured) | R1/R2: `prompt_cost_details.cache_creation=0.007125` = 1900 × $3.75/M |
| Single-span OTLP run's `run.trace_id` is a zero-padded 64-bit span id | Not verified | My `slim()` did not save `run.trace_id`; `00000000-0000-0000-…` is visible in the original raw file, but I did not independently verify it |

### Finding 1 (OpenInference `prompt_details.*` / `completion_details.*` ignored) — CONFIRMED (R3, R4 reruns + docs)

- In both rerun scenarios, client spans emitted `llm.token_count.prompt_details.cache_read` / `cache_write`, but readback `prompt_token_details` was `{}` and all input tokens were billed at the base rate: Anthropic 2.9794×, OpenAI 1.6453×.
- Docs check: The OpenInference section of the OTel mapping table lists only `llm.system` and `llm.token_count.{prompt,completion,total}`, with no `prompt_details.*`, `completion_details.*`, or `llm.provider`. Matches RESULT.
- Wording issue (Fix 3): Line 131 states "Across every OpenInference OTLP scenario … the client emitted `…prompt_details.cache_read`, `…cache_write`, and `…completion_details.reasoning`". The original agent's own `raw_sent.json` shows each scenario emitted only its relevant attributes—e.g., `anth-oinf-cw` had only `cache_write`, `anth-oinf-think` had only `completion_details.reasoning`, and `gem-oinf-*` had no `cache_write`. The conclusion stands, but this sentence overreaches.
- Gemini `ls_provider=None` (`llm.provider="google"`, no `llm.system`): not rerun; verified in raw (`gem-oinf-*` spans carry only `llm.provider`), and docs do not map `llm.provider`. CONFIRMED (raw + docs).

### Finding 2 (`wrap_anthropic` + `messages.create(stream=True)` crashes, leaving a pending run) — CONFIRMED (R5 rerun + source)

- Exception text, run status, 0 tokens, and $0 all reproduced.
- Source: In `langsmith==0.16.4` `langsmith/wrappers/_anthropic.py`, `_reduce_chat_chunks` is on lines 209–225, `accumulate(event=chunk, current_snapshot=full_message)` on lines 216–219, and `except RuntimeError` on line 220. In `anthropic==2.16.0` `anthropic/lib/streaming/_messages.py:480–486`, `accumulate_event(*, event, current_snapshot, json_bufs, …)` requires keyword-only `json_bufs`. `TypeError` is not caught by `except RuntimeError`. RESULT's "216–222" is essentially accurate.
- Not verified: whether the exception raises specifically "at stream iteration end"; `messages.stream()` control not crashing and billing accurately (the two follow-up rows) was not rerun, only checked in `raw_followup.json` (`$0.00258675` / `$0.013176`, both matching truth).

### Finding 3 (`wrap_gemini` thinking calls underbilled by 28.42%) — CONFIRMED (R7 rerun + source); generalization properly labeled inferred

- R7 numbers match RESULT exactly. `completion_cost=0.0064` is exactly 640 reasoning tokens × $10/M, with the 260 visible output tokens billed at $0.
- Source: `langsmith/wrappers/_gemini.py:206–227` sets `output_tokens=candidates_token_count`, `output_token_details["reasoning"]=thoughts_token_count`, and `total_tokens=total_token_count`. Matches RESULT.
- The generalization "underbills by `min(candidates, thoughts) × output rate`" relies on the server formula `base = max(0, completion − reasoning)`. Under that formula the derivation holds (billed = max(c, t) vs. truth c + t), and RESULT properly labels it inferred. The `candidates > thoughts` branch was not measured.
- `stream/thinking` was not rerun (checked in raw only).

### Finding 4 (OTLP duplicate spans billed 2×; OTLP bills 1h TTL as 5m; `wrap_anthropic` bills 1h/mixed TTL accurately) — CONFIRMED (R1, R2, R6 reruns)

- R1: confirmed 2 separate root runs across 2 OTel traces. The SDK-native span carried `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`, yet LangSmith stored `cache_creation=1900` and billed at the 5m rate.
- R2: disabling SDK built-in OTel leaves 1 run at 0.6755×.
- R6: `wrap_anthropic` hits 1.0000× on 1h. Mixed TTL (`cache_write_mixed`) was not rerun; verified in raw: `{ephemeral_5m:400, ephemeral_1h:1500}`, `$0.0015 + $0.0090`, `$0.012276`.
- Both attribute names are accepted: R1's SDK span used `gen_ai.usage.cache_write.input_tokens` and R2's OpenLLMetry span used `gen_ai.usage.cache_creation.input_tokens`; both read back as `cache_creation=1900`. CONFIRMED. Minor wording nit (Nit 1): RESULT calls `gen_ai.usage.cache_creation.input_tokens` "OpenLLMetry's spelling". OpenLLMetry 0.63.1 does emit that name (confirmed in my span), but LangSmith docs list that dotted form as "deprecated" and label the underscored `gen_ai.usage.cache_creation_input_tokens` as "OpenLLMetry spelling".

### Finding 5 (OpenLLMetry's `gen_ai.usage.reasoning_tokens` and `wrap_anthropic`'s `thinking_tokens` dropped, but no double-charging) — CONFIRMED (raw + docs, not rerun)

- `raw_sent.json`: `oai-ollm-reas` / `gem-ollm-think` emitted `gen_ai.usage.reasoning_tokens=640`, read back `completion_token_details={}`, `$0.009150`.
- Docs mapping table recognizes only `gen_ai.usage.reasoning.output_tokens` and `gen_ai.usage.details.reasoning_tokens`, not `gen_ai.usage.reasoning_tokens`, matching observations.
- Synthetic canonical probe (`raw_followup.json`): `completion_tokens=900, reasoning=640`, `completion_cost=0.009`, showing reasoning is billed as a subset. This is consistent with R7 (where `completion=260 < reasoning=640` yields base=0) under the same formula.

### Finding 6 (`wrap_openai` all accurate; all three stacks log $0 without stream usage) — CONFIRMED (raw check, not rerun)

- Every `wrap-oai-*` row's tokens and cost in raw recomputed to truth in `rev_math.py`; all three `*-nousg` rows are 0 tokens / $0. I did not rerun the OpenAI wrapper or no-usage scenarios.

### Finding 7 (OTLP supports HTTP only; long prompts not truncated; `list_runs` deprecation warning)

- OTLP/gRPC unsupported: **Conclusion CONFIRMED (R8, real gRPC measured); however, RESULT misdescribes its evidence method.** `probe_grpc_support()` in `test_followup.py:102–127` sent an HTTP/1.1 POST via `urllib` (`Content-Type: application/grpc`, 5 zero-byte body). That is not a gRPC call and only shows the HTTP path does not exist. Yet RESULT lines 18, 30, and 173 call it an "OTLP/gRPC probe". My retest with a real gRPC exporter (HTTP/2 + TLS) returned `StatusCode.UNIMPLEMENTED` / `http2 … status: 404`, confirming the conclusion (Fix 1).
- `list_runs()` deprecation warning: CONFIRMED (measured; my driver also emitted `LangSmithDeprecationWarning` when calling `list_runs`).
- 8.8–9.8 KB `inputs` not truncated and OpenLLMetry Anthropic `inputs` only 77 bytes: not verified (my `slim()` did not save inputs).

### §2 Table Token / Cost Ground-Truth Audit — CONFIRMED (`review/rev_math.py`)

- Truth taken from `SCENARIOS` in `mock_anthropic.py` / `mock_openai.py` / `mock_gemini.py`. Rates from LangSmith BUILTIN table: Sonnet 4.5 at 3 / 0.30 / 3.75 / 6 / 15; gpt-5 and gemini-2.5-pro both at 1.25 / 0.125 / 10. Anthropic base input = stored input − cache read − cache write; Gemini truth output = candidates + thoughts.
- All 32 rows match: stored cost (recomputed from stored tokens), truth cost, 4-decimal ratios, and percentages (−16.01%, +197.94%, +64.53%, −43.26%, −32.45%, −28.42%, +35.11%, +100.58%) all agree with RESULT. `mismatching rows: 0`.
- Model choice was `claude-sonnet-4-5` instead of PROTOCOL's Sonnet 5.5. The price map does contain `claude-sonnet-5-5`, but the repo's `run_case.py` uses `claude-sonnet-4-5` uniformly, and PROTOCOL permits using the backend's own price table when stated. Not an issue.

## 4. Other Issues

- **Ambiguous cross-reference numbers in tables (Fix 2).** `#1`, `#2`, `#4`, `#13`, and `Langfuse #14` in the tables refer to global finding numbers in repo `README.md` (README #1 = Anthropic duplicate spans, #2 = streaming +1, #4 = OpenLLMetry omits Anthropic reasoning, #13 = missing `include_usage`, #14 = Langfuse double-charging), but RESULT never states this and they collide with RESULT's own Findings 1–7. For instance, `—(#4)` on `create/thinking | openllmetry` means README #4, while RESULT Finding 4 is about duplicate spans; `(#1)` means duplicate spans, which is Finding 4 in RESULT.
- **Local username paths (Fix 4).** `stderr_tail` in `raw_sent.json` (lines 1093, 1105, 1117) and `raw_results.json` (lines 2303, 2407, 2499) starts with `/Users/<username>/Downloads/Code/tracecheck/...` (just `LangSmithBetaWarning`). Not a secret, but per the grafana-agent-o11y review standard, these should be changed to repo-relative paths or removed.
- **Reproducibility (Nit 2).** In the original agent's `raw_results.json`, `stored_runs` is empty for all 23 OTLP scenarios and all 28 OTLP runs sit in `unmatched_runs`. The §2 table was built by rematching in `analyze.py`. Running `test_langsmith.py` alone prints a misleading `MATCH … runs=0`. Recommend noting in §1.2 that tables come from `analyze.py` or fixing `test_langsmith.py`'s matching logic. Cause not investigated further (inferred: script was updated after raw was generated).
- **Display details (Nit 3).** On `create/cache_write | openllmetry`, "Sum: `3874 / — / — / — / 222 / — / 4096`" shows "—" for cr/cw instead of `0 / 3800`. On `wrap_anthropic`'s 1h row, the `cw` column shows `0`, whereas stored details contain no 5m key (`{ephemeral_1h_input_tokens:1900}`), so "—" is more accurate.
- **Documented routing headers (informational only, no fix needed).** Current official docs recommend `Langsmith-Agent-Id` + `Langsmith-Agent-Environment` headers and note that combining them with `Langsmith-Project` returns 400. Both RESULT and my rerun sent only `Langsmith-Project`, and ingestion worked.

## 5. Leak Check

Loaded the secret value into memory only and searched every file under `industry/langsmith/` (including this file and `review/`) for the secret value, `lsv2_`, email regex, and `tenant_id` / `organization_id`. Results: 0 secret hits, 0 emails, 0 `lsv2_`, 0 tenant/org IDs. The `session_id` match in `ls_common.py` is only a string in a filter list. `/Users/` paths appear only in the original agent's two raw JSON files (see Fix 4); stderr paths in my `rev_readback.json` were converted to repo-relative paths.

---

Required fixes (text/evidence only; §2 table numbers need no changes):
1. **gRPC evidence**: Update RESULT lines 18, 30, and 173 from "OTLP/gRPC probe … returned HTTP 404" to accurately state the original probe was an HTTP/1.1 POST, not gRPC; replace with real gRPC evidence (`StatusCode.UNIMPLEMENTED, Received http2 header with status: 404`, 0 runs stored), or relabel the conclusion as inferred.
2. **Cross-reference numbers**: Change `#1` / `#2` / `#4` / `#13` / `#14` in tables to `README #N` or add a table header note so they do not collide with RESULT's own Findings 1–7.
3. **Finding 1 first sentence**: Narrow to "Each scenario's relevant detail attributes (cache_read / cache_write / reasoning, depending on scenario) were dropped" instead of claiming every scenario emitted all three.
4. **Sanitization**: Replace or remove the 6 `/Users/<username>/…` paths in `stderr_tail` across `raw_sent.json` / `raw_results.json`.
5. Optional (Nits): attribute naming wording in Finding 4; note in §1.2 that tables come from `analyze.py`; "Sum" row and `cw` column display details; note in the price table that `gemini-2.5-pro` has multiple BUILTIN entries.

VERDICT: FIX — 1) Replace gRPC evidence method with real gRPC or relabel inferred; 2) Change table cross-references to README #N; 3) Narrow Finding 1 opening sentence; 4) Sanitize 6 local paths in raw JSON.
