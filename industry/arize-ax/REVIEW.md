# Arize AX: independent cross-validation of RESULT.md

Reviewer: separate agent, 2026-12-01. RESULT.md was not edited.

## What I did

- **Fresh re-run (measured).** I ran `review_rerun.py`, which calls the unchanged `run_one.py` against local mocks on ports 46321-46323. It used my own run id `tcrev-20261201232913`, set through `OTEL_SERVICE_NAME=tcrev-20261201232913-svc` and `OTEL_RESOURCE_ATTRIBUTES=tracecheck.run_id=...`. I sent 6 scenarios (8 spans) over OTLP/gRPC to the `tracecheck` project. Every span was read back from `POST /v2/spans`, filtered by the span ids captured locally in my own time window. That window held 8 spans and 0 foreign spans, and all 8 had `llm.cost.*` on the first poll, about 5 s after export. GraphQL `costByModel` was read for the same window.
- **Read-only probes (measured).** `review_extra.py` sent 0 spans. It checked:
  - `input.value` integrity
  - GraphQL Bearer vs `x-api-key` auth
  - the GraphQL complexity ceiling
  - `account.tierLimits`
  - an independent full dump of the default Cost Configs
  - an Arrow Flight `export_to_df` of my window
- **Free tier.** I re-fetched https://arize.com/pricing. AX Free is 25k spans/month, 1 GB/month, 15-day retention and 10 Signal issues/month, which matches RESULT.md.
- **Truth math.** I recomputed every cost cell in tables 2.1-2.4 by hand from the mock usage (`mock_*.py`) and the AX default prices I dumped myself.
- **Traffic used by this review:** 8 spans. No account, settings or Cost Config changes.
- **Evidence files:**
  - `review_sent.json`: what was sent, with attributes from the in-memory exporter
  - `review_readback.json`: REST readback and costByModel
  - `review_extra.json`: the probes

## Re-run vs RESULT.md

AX prices used below are per 1M tokens, from my own dump: claude-sonnet-4-5 (anthropic) in 3 / cache read 0.30 / cache write 3.75 / out 15; gpt-5 1.25 / 0.125 / 10; gemini-2.5-flash in 0.30, out 2.50, reasoning 2.50.

| Scenario (my label) | Spans stored / sent | Stored tokens (REST, Flight agrees) | Stored cost | RESULT.md claim | Truth | Match |
|---|---:|---|---:|---|---:|---|
| `rv-anth-oinf-cw1h` (OI, create/cache_write_1h) | 1/1 | prompt 1937 = input 37 + cache_write 1900; out 111 | $0.008901 (cache_write $0.007125 = 1900 x 3.75) | $0.0089010, 0.676x | $0.013176 (1h = 2x input = $6) | identical |
| `rv-anth-ollm-cr` (OpenLLMetry default, create/cache_read) | **2/2** (`com.anthropic.sdk.python` + `opentelemetry.instrumentation.anthropic`, two root spans in two traces) | each span: prompt 1954 = `input` 1954, out 123; `gen_ai.usage.cache_read.input_tokens=1900`, `cache_write`/`cache_creation`=13 stored verbatim but unused | 2 x $0.007707 = $0.015414 | $0.0154140, 5.959x | $0.00258675 | identical |
| `rv-anth-ollm-cw1h` (OpenLLMetry default, create/cache_write_1h) | **2/2** | each span: prompt 1937 all `input`, out 111; SDK span stores `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900` verbatim | 2 x $0.007476 = $0.014952 | $0.0149520, 1.135x | $0.013176 | identical |
| `rv-oai-ollm-cached` (OpenLLMetry, chat/cached) | 1/1 | prompt 2006 all `input` (cache_read 1920 sent and stored verbatim, unused); out 300 | $0.0055075 | $0.0055075, 1.645x | $0.0033475 | identical |
| `rv-oai-oinf-nousg` (OI, chat_stream_no_usage/cached) | 1/1 | **sent: no token attributes at all** (only `llm.model_name`, `llm.system`); **stored: prompt 2176, completion 2, total 2178** | $0.00274 | $0.0027400, 2176/2 | provider sent no usage | identical |
| `rv-gem-oinf-flash-think` (OI, gemini-2.5-flash generate/thinking) | 1/1 | prompt 120; completion 900 = output 260 + reasoning 640 | $0.002286 (output $0.00065 + reasoning $0.0016 + input $0.000036) | $0.0022860, 1.000x | $0.002286 | identical |

GraphQL `costByModel` for my window, measured:

| Model | Calls | Prompt tokens | Completion tokens | Cost |
|---|---:|---:|---:|---:|
| claude-sonnet-4-5 | 5 | 9719 | 579 | $0.039267 |
| gpt-5 | 2 | 4182 | 302 | $0.0082475 |
| gemini-2.5-flash | 1 | 120 | 900 | $0.002286 |

Each row equals the exact sum of the individual spans:
- claude: 8901 + 2 x 7707 + 2 x 7476 = 39267 micro-dollars
- gpt-5: 5507.5 + 2740 = 8247.5

This means duplicate and estimated spans flow into the rollup.

## Truth / cost math check of RESULT.md tables

All cells were recomputed by hand, in micro-dollars. **No arithmetic errors.**

**Anthropic, claude-sonnet-4-5 at AX's prices**

| Scenario | Truth |
|---|---|
| cache_write | 37x3 + 1900x3.75 + 111x15 = 8901 |
| cache_read and stream | 41x3 + 1900x0.30 + 13x3.75 + 123x15 = 2586.75 |
| thinking | 29x3 + 800x15 = 12087 |
| cache_write_1h | 37x3 + 1900x6 + 111x15 = 13176 |

Ratios:
- OI 1h: 8901/13176 = 0.6755, which is -32.45%
- control cache_write: 7476/8901 = 0.840; control cache_read: 7707/2586.75 = 2.979
- OpenLLMetry default rows:
  - cache_write: 14952/8901 = 1.680
  - cache_read: 15414/2586.75 = 5.959
  - stream: 1954x3x2 + (123+124)x15 = 15429, so 15429/2586.75 = 5.965
  - thinking: 24174/12087 = 2.000
  - cache_write_1h: 14952/13176 = 1.135, made of two spans at 0.567 each

**OpenAI gpt-5**

| Scenario | Value |
|---|---|
| cached truth | 86x1.25 + 1920x0.125 + 300x10 = 3347.5 |
| reasoning | 120x1.25 + 900x10 = 9150 |
| OpenLLMetry cached | 2006x1.25 + 3000 = 5507.5, which is 1.645x |
| no-usage estimate | 2176x1.25 + 2x10 = 2740, which is 0.819x the cached cost |

**Gemini**

| Scenario | Value |
|---|---|
| gemini-2.5-pro thinking | 9150 |
| gemini-2.5-pro cached | 3347.5 |
| gemini-2.5-flash thinking | 120x0.30 + 260x2.5 + 640x2.5 = 2286 |

**Table 2.4 rollup.** It is consistent with summing the table rows.

| Model | Calls | Prompt tokens | Completion tokens | Cost |
|---|---:|---:|---:|---:|
| claude | 17 = 5 OI + 10 + 2 | 7811 + 15622 + 3891 = 27324 | 1268 + 2537 + 234 = 4039 | 35062.5 + 84921 + 15183 = 135166.5 |
| gpt-5 | 7 | 10610 | 2704 | 35982.5 |
| gemini-2.5-pro | 3 | 2246 | 2100 | 21647.5 |

**Span count.** 28 = 23 scenarios + 5 duplicate SDK-native spans. Their `raw_results.json` has `rest_span_count=28` and `total_sent_spans=28`.

**Prices.** RESULT uses AX's own prices for claude-sonnet-4-5 (3/15, cache read 0.30, 5m cache write 3.75, and 6.00 for 1h truth). These match Anthropic's list prices for that model, and the PROTOCOL rule allows using the backend's own table.

**Stream +1.** The `+1 output` in the stream row is real. In their raw data, the OpenLLMetry span has `gen_ai.usage.output_tokens=124` and the SDK span has 123.

## Per-finding verdicts

| # | RESULT.md claim | Verdict | Evidence |
|---|---|---|---|
| Free tier / quota | 25k spans, 1 GB, 15 days, 10 issues; tierLimits `queryableLimitValue: 25000`, workspaces/organizations 1/1 | **CONFIRMED** | Pricing page re-fetched. `account.tierLimits` returned prod/preProd `queryableLimitValue: 25000` and workspaces/organizations `1/1` (`review_extra.json`). |
| Cost config snapshot | 0 custom, 1,188 default; token keys input 1304 / output 1310 / cache_read 708 / cache_write 150 / reasoning 43; no TTL key; prices for the tested models | **CONFIRMED** | My independent dump reproduced every count, the provider ranking (fireworks 320, vertex_ai 132, openai 129, ...) and every listed price, with `ttl_like_token_names: []`. sonar-deep-research has output $8 vs reasoning $3, as quoted. |
| 1 | OpenInference cost is exact for cache and reasoning subsets, and an explicit reasoning rate is applied without double-billing | **CONFIRMED** (re-run: Anthropic cache_write 1h split, gemini-2.5-flash reasoning) | OI span: `prompt_details {cache_write 1900, input 37}`, cost matches 5m rates exactly. Flash: `completion_details {output 260, reasoning 640}`, $0.002286. **Not re-run by me:** OpenAI/Gemini cached subtraction and the HTTP-vs-gRPC equivalence. Their raw data is consistent, and the arithmetic checks. |
| 2 | AX's `gen_ai.*` mapping ignores `cache_read`, `cache_write`, `cache_creation` and reasoning sub-counts but stores them verbatim | **CONFIRMED** (cache parts re-run on Anthropic SDK-native, OpenLLMetry Anthropic and OpenLLMetry OpenAI) | All three cache attribute names were sent, stored verbatim and ignored: `prompt_details = {input: <full prompt>}`, cost at base input rate (7707 / 7476 / 5507.5 micro-dollars). **Reasoning part not re-run with a nonzero value.** Their raw data shows SDK `gen_ai.usage.reasoning.output_tokens=650` and OpenLLMetry `gen_ai.usage.reasoning_tokens=640` stored with `completion_details {output: 800/900}`, so it is consistent. The `sonar-deep-research` mispricing is correctly labelled inferred. |
| 3 | Default `anthropic` + OpenLLMetry emits 2 root spans in 2 traces; AX stores and bills both and counts both in costByModel | **CONFIRMED** (re-run cache_read and cache_write_1h) | 2/2 spans stored per call, different trace ids, both `parent_id=null`. costByModel `llmCallCount=5` for 3 Anthropic calls. 5.959x and 1.135x reproduced to the micro-dollar. I did not re-run the `ANTHROPIC_OPEN_TELEMETRY=false` controls. |
| 4 | 1h cache write is billed at the 5m rate: 0.676x on OI; schema has no TTL split; SDK `ephemeral_1h_input_tokens` stored verbatim but ignored | **CONFIRMED** | OI: cache_write cost $0.007125 = 1900 x $3.75/M, total $0.008901 vs truth $0.013176. SDK span: `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900` stored, cost $0.007476 (cache_write itself unmapped, see #2). No TTL key exists among the 1,188 configs. |
| 5 | Span with no usage gets server-side estimated tokens (2176/2) and billed ($0.00274), with no estimation flag | **CONFIRMED** (re-run OI; OpenLLMetry variant not re-run) | Sent span had zero token attributes. Stored values were prompt 2176, completion 2, cost $0.00274, and this was included in costByModel. No stored-only attribute key in REST and no column in Flight (87 columns in my window) marks it as estimated. The only REST keys AX added were `llm.cost.*`, `llm.token_count.*`, `llm.input_messages`, `llm.output_messages`, `start_time`, `end_time`, `latency_ms`. **On the inferred mechanism:** tiktoken `o200k_base`/`cl100k_base` gives 1801 tokens for the prompt, so an OpenAI BPE tokenizer is ruled out. chars/4 fits both numbers only with round-half-to-even (2175.5 -> 2176, 2.5 -> 2), because ceil gives 3 and floor gives 2175. RESULT's "or message-text tokenizer" alternative is therefore weaker than written; see fix 2. |
| 6 | REST works within about 5 s; GraphQL needs `x-api-key` (Bearer gives 401); complexity ceiling 1000; Flight works for own project | **CONFIRMED** | Bearer gave `401 Unauthorized`; `x-api-key` gave 200. The combined query gave `Query is too complex: 1708. Maximum allowed complexity: 1000`. My query omitted `name`, which explains 1708 vs RESULT's 1709. Flight returned 8 rows for my window. **Not re-checked:** the `FlightUnauthorizedError` on the demo project. RESULT's "98 columns" depends on the window; I got 87 columns for my 8 spans. |
| 7 | "full **8,849-byte** OpenInference `input.value` JSON intact ... across all tested OpenInference spans" | **WRONG (detail); core claim CONFIRMED** | Stored `input.value` is valid JSON and contains all 300 system-prompt repeats on every OI span. But the length differs by provider: Gemini 8,849, OpenAI 8,818, Anthropic 8,955 characters. 8,849 is only the Gemini value. |
| Limits section | Section 4 skipped, OpenLIT not tested, defaults only, usage meter empty | **CONFIRMED / reasonable** | Consistent with CLOUD_PROTOCOL. The "448.7 KiB" figure is the size of the REST readback JSON, not the bytes ingested over OTLP. RESULT already calls it approximate, so this is a nit, not a fix. |

## Secret / PII hygiene

I loaded every value from `~/.tracecheck-secrets/arize-ax.env` in memory, plus the project id fetched from `/v2/projects`. I scanned `REVIEW.md`, `review_rerun.py`, `review_extra.py`, `review_sent.json`, `review_readback.json` and `review_extra.json` for those values and for email addresses, and did the same for the other agent's files in this directory. Result: 0 hits (see the final scan in this session).

## Fixes needed in RESULT.md

1. **Finding 7:** replace "full 8,849-byte ... across all tested OpenInference spans" with per-provider lengths (Gemini 8,849 / OpenAI 8,818 / Anthropic 8,955 chars), all intact and valid JSON. Or drop the number.
2. **Finding 5 (inferred part):** state that an OpenAI BPE tokenizer gives 1801 tokens, not 2176, and is ruled out. chars/4 fits both numbers only with round-half-to-even (ceil would give 3 completion tokens).
3. **Table 2.1 stream row:** "(#2)" for the OpenLLMetry stream +1 bug points at this file's Finding 2, which is about the `gen_ai.*` mapping. Name the source explicitly, e.g. "OpenLLMetry `output_tokens` 124 vs 123".
4. Optional nit: say the "98 columns" Flight figure is for their 28-span window, since the column count depends on the window.

VERDICT: FIX
1. Correct Finding 7's `input.value` length claim to per-provider values.
2. Tighten Finding 5's inferred estimator mechanism: tiktoken ruled out, round-half-even.
3. Fix the ambiguous "(#2)" reference in table 2.1's `create_stream/cumulative` OpenLLMetry row.
