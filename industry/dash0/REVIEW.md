# Dash0: independent cross-validation of RESULT.md

Reviewer: separate agent, 2026-12-01. RESULT.md was not edited.

## What I did

- **Own scripts, own readback (measured).** I did not reuse `run_one.py`, `dash0_common.py` or the other agent's readback code. Instead I wrote:
  - `review_run_one.py`: a child runner that uses the same venvs and package versions (I re-checked them with `uv pip list`; they match RESULT §1). It captures exported spans in memory and exports them to Dash0 over OTLP/HTTP.
  - `review_cross.py`: the orchestrator. It starts local mocks on ports 46260-46262, inside the assigned range, and sends the live scenarios, 9 synthetic OTLP/JSON probes and 1 OTLP/gRPC probe. It reads everything back from `POST /api/spans` and PromQL `/api/prometheus/api/v1/query`.
  - `review_gemini_rerun.py`: a re-run of one Gemini scenario. My first Gemini run hit a bug in my own runner (`RuntimeError: Cannot send a request, as the client has been closed`, caused by the `genai.Client` being garbage-collected). I fixed the runner and re-ran that scenario.
- **Fresh ids.** All my runs used service names `tc-d0rv-rv183050-*` and `tc-d0rv-g183225-gem-ollm-think`. I matched stored spans to sent spans by span id, after **base64-decoding** Dash0's `spanId`/`traceId` (see R1).
- **Truth math.** I recomputed every cost and ratio cell in RESULT §2.1-2.4 from `mock_*.py` usage and the price table. The script and its output are summarised in the "Truth math" section.
- **Docs.** I re-fetched the Dash0 quotas page, the Dash0 pricing page, the OTel semconv registry and the `semantic-conventions-genai` CHANGELOG.
- **Traffic used by this review:** 17 spans. These were 5 live LLM spans, 1 broken Gemini span, 9 HTTP probes, 1 gRPC probe and 1 Gemini re-run span. Together with the trunc probe, that is about 0.3 MB. I made no account or settings changes.
- **Evidence files:** `review_raw.json` (main run) and `review_raw_gemini.json` (Gemini re-run). Neither file contains a token or any resource attribute other than `service.name`.

## Re-run vs RESULT.md (live scenarios)

The price is `claude-sonnet-4-5`: in 3, cache read 0.30, 5m write 3.75, 1h write 6, out 15. For `gpt-5` and `gemini-2.5-pro` it is in 1.25, cached 0.125, out 10.

| Scenario (my service) | Stored / sent | Stored tokens (my readback) | `dash0.gen_ai.usage.cost` | PromQL (in / cr / out / chats; cost) | RESULT.md claim | Truth | Match |
|---|---:|---|---|---|---|---:|---|
| `anth-ollm-cw1h` (OpenLLMetry, SDK tracing on, create/cache_write_1h) | **2/2**, two different trace ids | SDK `com.anthropic.sdk.python`: in 1937, `cache_write` 1900, `anthropic.usage.cache_creation.ephemeral_1h_input_tokens` 1900, out 111. OLLM: in 1937, `cache_creation` 1900, out 111 | SDK **$0.007476**, OLLM **$0.008901** | 3874 / 0 / 222 / 2; **$0.016377** | SDK $0.007476 (0.5674×), OLLM $0.008901 (0.6755×), total $0.016377 (1.2429×) | $0.013176 | identical |
| `anth-oinf-cr` (OpenInference, create/cache_read) | 1/1 | sent `llm.token_count.prompt` 1954, `prompt_details.cache_read` 1900, `cache_write` 13, completion 123. Dash0 added `gen_ai.usage.input_tokens` 1954, `output_tokens` 123, and **no** `gen_ai.usage.cache_*` | **$0.007707** | 1954 / **0** / 123 / 1; $0.007707 | $0.007707, 2.9794× | $0.00258675 | identical |
| `oai-oinf-cached` (OpenInference, chat/cached) | 1/1 | sent `llm.token_count.prompt` 2006, `cache_read` 1920. Dash0 added `input_tokens` 2006, `output_tokens` 300, no `gen_ai.provider.name` (sent has `llm.system` only) | **$0.0055075** | 2006 / **0** / 300 / 1; $0.0055075 | $0.0055075, 1.6453× | $0.0033475 | identical |
| `oai-ollm-cached` (OpenLLMetry, chat/cached; control) | 1/1 | in 2006, `cache_read` 1920, out 300 | $0.0033475 | 2006 / 1920 / 300 / 1; $0.0033475 | $0.0033475, 1.0000× | $0.0033475 | identical |
| `gem-ollm-think` (OpenLLMetry, generate/thinking; re-run) | 1/1 | in 120, out 900, `reasoning_tokens` 640, `operation.name=generate_content` | $0.00915 | 120 / – / 900 / **0**; $0.00915 | $0.00915, chats = 0 | $0.00915 | identical |

## Re-run vs RESULT.md (synthetic probes, 1 span each)

| Probe | Sent | Stored `dash0.gen_ai.usage.cost` / other | RESULT.md claim | Match |
|---|---|---|---|---|
| `p-cw-spec` | sonnet-4-5, in 1M, `gen_ai.usage.cache_write.input_tokens` 1M | **$3.00** | $3.00 | identical |
| `p-cw-ollm` | in 1M, `gen_ai.usage.cache_creation.input_tokens` 1M | **$3.75** | $3.75 | identical |
| `p-cw-1h` (new) | as `p-cw-ollm` + `anthropic.usage.cache_creation.ephemeral_1h_input_tokens` 1M, `ephemeral_5m` 0 | **$3.75** (the 1h split is stored but ignored) | "ignores TTL breakdown / no 1h tier" | confirms the measurable half (see R4) |
| `p-model-prec` | request `claude-haiku-4-5`, response `claude-sonnet-4-5`, in 1M | **$1.00** | $1.00 | identical |
| `p-preset-cost` | gpt-5 in 1M, `gen_ai.usage.cost` 99.99, `dash0.gen_ai.usage.cost` 88.88 | **88.88** on the span **and** `dash0_gen_ai_usage_cost_total` = **88.88** | $88.88 preserved | identical; adds the PromQL effect (R5) |
| `p-openlit-excl-cr` | in 41, cr 1900, `cache_creation` 13, out 123 | **$0.00246375**; PromQL input 41, cr 1900 | $0.00246375 | identical |
| `p-gem-reas-excl` | gemini-2.5-pro in 120, out 260, reasoning 640 | **$0.00275**; chats 0 | $0.00275 | identical |
| `p-attrcap-145` | 140 pad + 5 gen_ai = 145 attrs | stored **150**, `droppedAttributesCount` 0, 0 sent keys missing, cost $0.00225 | 150 stored, $0.00225 | identical |
| `p-trunc` | `a`×131,073; `a`+😀×35,000 (140,001 B) | 131,072 B + `(dash0_truncated)`; emoji **131,070 B** + marker, no U+FFFD | same | identical |
| `grpc` | OTLP/gRPC TLS :4317, gpt-5 cached | stored 1/1, **$0.0033475** | $0.0033475 | identical |

I also made one read-only metric-catalog call, `GET /api/prometheus/api/v1/label/__name__/values`. Its `dash0_gen_ai_*` names include `cache_tokens_input_total`, `cache_tokens_output_total`, `tokens_input/output_total`, `chats_total` and `usage_cost_total`, plus duration, tool-call, sub-agent, conversation and evaluation series. There is **no** cache-write or reasoning-token metric, which matches Finding 5.

## Per-finding verdicts

| # | RESULT.md finding | Verdict | Evidence |
|---|---|---|---|
| 1 | Server-side `dash0.gen_ai.usage.cost`, catalog, no dedup of SDK + OpenLLMetry spans | **CONFIRMED** | `anth-ollm-cw1h`: 2 spans in 2 traces, both summed in PromQL (`chats=2`, cost $0.016377). Catalog prices re-measured: sonnet-4-5 in $3, cache_creation $3.75, haiku-4-5 $1. I did not re-probe the other models; the other agent's raw values (opus-4-5 5/25, opus-5-5 4/20/0.20, sonnet-5-5 2/10/0.10) are internally consistent. Minor wording: "on every GenAI span" is too broad, because spans without usage get no cost (RESULT itself says so in #6). |
| 2 | Recognises `cache_creation`, ignores `cache_write`; 1h priced as 5m | **CONFIRMED (measured behaviour)**, **WRONG (framing)** | $3.00 vs $3.75 reproduced, and the SDK span is under-billed at 0.5674× on 1h. The wording is wrong in two places (see R3 and R4). First, RESULT calls `gen_ai.usage.cache_creation.input_tokens` "OpenLLMetry's non-standard key". It was in fact the official name in the core OTel semconv registry: https://opentelemetry.io/docs/specs/semconv/registry/attributes/gen-ai/ still lists `gen_ai.usage.cache_creation.input_tokens`, now marked "Moved". `semantic-conventions-genai` v0.1.0 renamed it to `cache_write.input_tokens` (CHANGELOG, PR #440). So Dash0 follows the pre-rename spec name and lags the rename; it is not a vendor-specific key. Second, "has no 1-hour cache-write price tier" is an inference: I only found that no attribute path triggers one. |
| 3 | Partial OpenInference → `gen_ai.*` translation; cache details not translated → +197.9% / +64.5% / −16% / −43% | **CONFIRMED** | My readback shows exactly these added keys: `gen_ai.operation.name`, `provider.name` (Anthropic only), `request.model`, `usage.input_tokens` and `usage.output_tokens`, plus 5 `dash0.*` keys. There is no `gen_ai.usage.cache_*`, and PromQL cr = 0. Costs are $0.007707 (2.9794×) and $0.0055075 (1.6453×). The "inferred" label on the "calculator reads only `gen_ai.*`" mechanism is correct and is supported by the `oai-ollm-cached` control. |
| 4 | Inclusive subtraction with zero clamp on OpenLIT-style exclusive input | **CONFIRMED** | `p-openlit-excl-cr` = $0.00246375. PromQL input = 41 against a true 1954, so about 97.9% is under-reported. That matches the "~98%" in RESULT. |
| 5 | No reasoning double-billing; no cache-write / reasoning metrics | **CONFIRMED** | `gem-ollm-think` $0.00915 with 640 reasoning tokens. `p-gem-reas-excl` $0.00275. The metric catalog is listed above. Unverified detail: RESULT says `dash0_gen_ai_cache_tokens_output_total` is "from `cache_read.output_tokens`". That source mapping was not measured and should be labelled inferred. |
| 6 | `request.model` precedence; `generate_content` not counted as chat; preset `dash0.gen_ai.usage.cost` kept | **CONFIRMED** | `p-model-prec` $1.00; `gem-ollm-think` chats 0; `p-preset-cost` 88.88. New detail (R5): the preset value also flows into `dash0_gen_ai_usage_cost_total` (88.88). A client can therefore set the cost dashboards to any value it likes. RESULT does not mention this. |
| 7 | Content preserved; 32-attr cap not enforced; 128 KiB truncation UTF-8 safe | **CONFIRMED (behaviour)**, **evidence partly WRONG** | My probes reproduce 150 stored / 0 dropped, the 131,072 B cap with marker, and the 131,070 B emoji cut. Docs re-fetched: Dash0 documents 32 attrs/span and 128 KiB. Evidence problems, see R1 and R6. First, "preserved 100% of sent attributes across all 21 LLM runs" was **not actually measured** by the other agent's script, because of the span-id format mismatch. My correctly matched 6 live spans + 9 HTTP probes show 0 missing keys, so the claim holds on my sample. Second, "OpenInference Anthropic spans already reached 34–37 stored attributes" counts the 10 Dash0-added keys; the client sent only 24–27 (< 32), so this is not evidence that the cap is not enforced. Only the pad probes are. Third, the JSON probe was 140,012 B, not 140,014 B. |
| 8 | OTLP/HTTP and OTLP/gRPC parity | **CONFIRMED** | gRPC probe stored with $0.0033475. |
| Hdr | Trial / limits / quota | **CONFIRMED, with one numeric fix** | The pricing page shows "14-day unlimited free trial with no credit card required". The quotas page matches. 65 spans is consistent with the raw files: 27 LLM + 33 probes + 4 follow-up + 1 smoke, but I could not find the smoke span in any raw file, so treat it as unverified. "~900 KiB total uncompressed payload" is too low: the LLM span attributes alone are 273,355 B (sum of `total_attr_bytes`), and the six truncation strings are 829,518 B. That makes **about 1,077 KiB of attribute bytes** before any overhead. $0.000039 (65 × $0.60/1M) is correct. |

## Truth math (tables 2.1-2.4)

I recomputed the truth cost, Dash0's expected cost under its observed rules, and the ratio for every cell. **All of them match RESULT.md** to the 4 printed decimals:

- **Truth:**
  - Anthropic cache_write $0.008901; cache_read $0.00258675; thinking $0.012087; cache_write_1h $0.013176; cache_write_mixed $0.012276.
  - OpenAI cached $0.0033475; reasoning $0.00915.
  - Gemini thinking $0.00915; Gemini cached $0.0033475.
- **Ratios:**
  - 1.8399 / 0.8399 (cache_write); 1.9962 / 0.9962 (cache_read); 2.0020 / 1.0058 (stream, +1 token); 2.0000 (thinking).
  - 1.2429 / 0.5674 / 0.6755 (1h); 1.3341 / 0.6090 / 0.7251 (mixed).
  - 2.9794 and 1.6453 (OpenInference cache read); 0.9875 (OpenLIT cache_write); 0.3005 (Gemini exclusive output).
- **Only rounding nit:** `openlit-excl-cr` is exactly 2463.75 / 2586.75 = 0.95245, so "0.9525× / −4.75%" and "0.9524× / −4.76%" are both acceptable roundings.

The token columns are also correct. The OpenInference prompt counts (1954 and 2006) are totals that include the cache. The OpenLLMetry and SDK `input_tokens` of 1937 and 1954 are inclusive (37/41 + cache).

## Required fixes (RESULT.md)

- **R1 (evidence).** `test_llm_dash0.py` matches stored spans by `sent_by_sid.get(sp["span_id"])`. Dash0 returns `spanId` in **base64** (e.g. `aTf/u9B451o=`), while the in-memory spans use hex (`6937ffbbd078e75a`). So `sent_sp` is always `None`. As a result, `missing_sent_keys` is always `[]` and `added_dash0_keys` lists every stored key, as `raw_llm_results.json` shows. Two options:
  - Fix the matching with `base64.b64decode(id).hex()` and re-derive the "100% preserved across all 21 runs" claim.
  - Or reword the claim to rest on the reviewer's correctly matched sample (15 spans, 0 missing).
- **R2 (header).** Correct "~900 KiB total uncompressed payload" to about 1.08 MB (≈1,077 KiB of attribute bytes alone). Mark the smoke span as not preserved in the raw files.
- **R3 (Finding 2 / §2.4 / §1).** Stop calling `gen_ai.usage.cache_creation.input_tokens` "OpenLLMetry's non-standard key". Say it is the **pre-rename OTel semconv name**, which `semantic-conventions-genai` v0.1.0 (#440) renamed to `cache_write.input_tokens`. Then Dash0 "lags the rename", rather than "ignores the official spec attribute in favour of a non-standard one". The measured numbers stay.
- **R4 (Finding 2).** Label "has no 1-hour cache-write price tier" as **inferred**. Measured: neither `anthropic.usage.cache_creation.ephemeral_1h_input_tokens` nor any tested key changes the price, and `p-cw-1h` gives $3.75.
- **R5 (Finding 6).** Add that a client-supplied `dash0.gen_ai.usage.cost` also feeds `dash0_gen_ai_usage_cost_total` (88.88 measured), so cost dashboards can be overridden by the client.
- **R6 (Finding 7).** Drop "OpenInference Anthropic spans already reached 34–37 stored attributes" as evidence against the 32 cap, because 10 of those keys are Dash0's own enrichment and the client sent 24–27. Correct the JSON probe size to 140,012 B.
- **R7 (minor wording).** In Finding 1, "on every GenAI span" should be "on every GenAI span that carries usage". In Finding 5, label the `cache_tokens_output_total` source mapping as inferred.

None of these changes a measured token or cost number in the tables.

VERDICT: FIX (R1 evidence-script span-id mismatch; R2 payload size; R3 cache_creation is the pre-rename spec name, not non-standard; R4 "no 1h tier" → inferred; R5 preset cost leaks into PromQL; R6 attr-cap evidence and JSON size; R7 minor wording)
