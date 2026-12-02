English | [中文](VERIFY-fable.zh-CN.md)

# Independent Third-Party Verification: Grafana Cloud Agent Observability

- Verifier model: Claude Fable 5.2 (`claude-fable-5-2`), acting as an independent third-party verifier
- Date: 2026-12-01 (run id `1201102121`, service name prefix `vf-1201102121-`)
- Before writing the "Verdict Table" below, I had not read RESULT.md / REVIEW.md / REVIEW2.md / CHANGES.md / README_SECTION.md or raw_results.json. I read only PROTOCOL.md, README, `run_one.py`, `test_matrix.py`, `ao_common.py`, and `analyze.py`.

## What I Actually Ran

Script: `verify_fable/verify.py` (three steps: `send` / `read` / `report`). Raw data: `verify_fable/sent-1201102121.json`, `readback.json`, `readback_extra.json` (account identifiers replaced with placeholders; no tokens).

- Traffic generation: reused unmodified `run_one.py` against the repo mocks (`mock_anthropic.py` / `mock_openai.py` / `mock_gemini.py`, local ports 46031-46033). No real model APIs were called.
- Export: OTLP/HTTP to `https://otlp-gateway-prod-ca-east-0.grafana.net/otlp/v1/traces`, Basic auth, resource attribute `agento11y.record=true`, `SimpleSpanProcessor`.
- Package versions: anthropic 2.15.0, openai 3.61.0, google-genai 3.6.1, opentelemetry-sdk 1.45.3, OpenLLMetry 0.63.1, OpenInference (anthropic 3.3.9 / openai 0.1.77), OpenLIT 1.45.0 (temporary venv built with `overrides.txt`, deleted afterward), agento11y 0.23.0.
- Models: `claude-sonnet-4-5`, `gpt-5`, `gemini-2.5-pro`.
- Readback (Viewer service account):
  - Cost: Prometheus `agento11y_generation_cost_usd_total{gen_ai_agent_name=~"vf-1201102121-.*"}`
  - Price table: `agento11y_model_price_usd_per_1k_tokens`
  - Span persistence: Tempo queried by trace id
  - Usage: `grafanacloud_agent_observability_instance_generation_items_per_second`, `grafanacloud_org_agent_o11y_generations_included_usage`, and `grafanacloud_org_total_overage` from the `grafanacloud-usage` datasource
- Total traffic: 13 scenarios, 13 model calls, 15 spans, of which 13 carry `gen_ai.*` (at most 13 generations), under the limit of 30. All ran in a single pass with no retries.
- No containers were started.

Ground-truth cost formula (computed independently from official list prices, USD per 1M tokens):

| Model | Input | Output | Cache Read | 5-Min Cache Write | 1-Hour Cache Write |
|---|---|---|---|---|---|
| claude-sonnet-4-5 | 3.00 | 15.00 | 0.30 | 3.75 | 6.00 |
| gpt-5 | 1.25 | 10.00 | 0.125 | - | - |
| gemini-2.5-pro | 1.25 | 10.00 | 0.125 | - | - |

Values read back from Grafana's own price table match the table above (measured), except Anthropic has only one `cache_write` price (0.00375/1k, i.e., the 5-minute rate) and no 1-hour tier.

## Measured Numbers per Scenario

Grafana's cost metric is rounded to 6 decimal places, so 1.0001x is rounding, not error.

| Scenario (service suffix) | Stack | Sent Spans | Tempo Stored | Grafana Cost (USD) | Ground Truth Cost (USD) | Ratio |
|---|---|---|---|---|---|---|
| c1-anth-sdk-cw (5m cache write) | Anthropic SDK native span | 1 | 1 | 0.008901 | 0.008901 | 1.0000x |
| c1-anth-sdk-cr (cache read) | Anthropic SDK native span | 1 | 1 | 0.002587 | 0.00258675 | 1.0001x |
| c1-anth-ollm1-cr (cache read) | OpenLLMetry, native SDK span off | 1 | 1 | 0.002587 | 0.00258675 | 1.0001x |
| c1-oai-ollm-cached | OpenLLMetry | 1 | 1 | 0.003348 | 0.0033475 | 1.0001x |
| c1-oai-ollm-reas | OpenLLMetry | 1 | 1 | 0.009150 | 0.009150 | 1.0000x |
| c1-gem-ollm-think | OpenLLMetry | 1 | 1 | 0.009150 | 0.009150 | 1.0000x |
| c1-gem-aosdk-think | Grafana agento11y SDK | 1 | 1 | 0.009150 | 0.009150 | 1.0000x |
| c2a-anth-ollm2-cr | Native SDK + OpenLLMetry | 2 | 2 | 0.005174 | 0.00258675 | 2.0002x |
| c2a-anth-olit2-cr | Native SDK + OpenLIT | 2 | 2 | 0.005051 | 0.00258675 | 1.9526x |
| c2b-anth-sdk-cw1h | Anthropic SDK native span | 1 | 1 | 0.008901 | 0.013176 | 0.6755x |
| c2b-anth-ollm1-cw1h | OpenLLMetry, native SDK span off | 1 | 1 | 0.008901 | 0.013176 | 0.6755x |
| c2c-anth-oinf-cw | OpenInference, native SDK span off | 1 | 1 | No cost series | 0.008901 | 0 |
| c2c-oai-oinf-cached | OpenInference | 1 | 1 | No cost series | 0.0033475 | 0 |

## Verdict Table

| Claim | My Measured Numbers | Verdict |
|---|---|---|
| 1. Single-span pricing matches ground truth (1.00x): Anthropic 5m cache read/write | Write 0.008901 vs. 0.008901; read 0.002587 vs. 0.00258675 (identical across both stacks) | CONFIRMED (measured) |
| 1. OpenAI cached + reasoning | 0.003348 vs. 0.0033475; 0.009150 vs. 0.009150 | CONFIRMED (measured) |
| 1. Gemini thinking | 0.009150 vs. 0.009150 (once each on OpenLLMetry and agento11y SDK) | CONFIRMED (measured) |
| 2a. Two opt-in GenAI spans for one call bill 2x without deduplication | Native SDK + OpenLLMetry: 2.0002x. Native SDK + OpenLIT: 1.9526x | CONFIRMED (measured), though the OpenLIT combo is not exact 2x; see below |
| 2b. 1-hour cache writes bill at the 5m rate (~32% undercount) | 0.008901 vs. 0.013176 = 0.6755x, −32.4% (identical across both stacks) | CONFIRMED (measured) |
| 2c. OpenInference spans (without `gen_ai.*`) are not billed at all | Both scenarios stored spans in Tempo with `agento11y.record=true`, but produced 0 cost series | CONFIRMED (measured) |
| 3. Test ran within Free plan with no overage charges | Official docs: Free includes 30k generations/month, hard limit, no add-on purchases. Usage metrics: included = 30000; org-wide cumulative ~71 generations (~0.24%); `grafanacloud_org_total_overage` = 0 | CONFIRMED (quota and hard limit from official page; usage and overage measured) |

## Differences and Additional Notes

1. **The OpenLIT combination is 1.95x, not 2.00x (measured).** OpenLIT's span emits `gen_ai.usage.input_tokens=41` (excluding cache), alongside `cache_read=1900` and `cache_creation=13`. Grafana billed that span `0.005051 − 0.002587 = 0.002464`, which is `0.000123` below truth — exactly 41 fresh input tokens × $3/M. Grafana appears to treat `input_tokens` as cache-inclusive and subtracts cache down to 0 fresh input tokens (this step is inferred from the numbers). So non-deduplication holds, while OpenLIT's own share undercounts by ~4.8%. I did not run a standalone OpenLIT-only control span.
2. **1-hour cache writes (measured).** The native Anthropic SDK span actually carries `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`, yet Grafana still bills it at the 5-minute rate. The price table has only one `cache_write` rate for Anthropic. OpenLLMetry's span carries no TTL breakdown at all, so the backend cannot know on that path.
3. **Scope of 2c.** I tested OpenInference-only spans (native Anthropic SDK span disabled). With the native SDK span left on, Anthropic calls would still be billed once via the native span; I did not run that separately.
4. **Usage count is an estimate.** ~71 generations is a per-minute integral of the rate metric and includes prior test traffic on this account, not an exact count; my run contributed at most 13. No monthly cumulative generation counter was found in the API.
5. **No per-agent generation count metric.** "Billed twice" in 2a is deduced from the exact 2× cost (cost is measured; count is inferred).
6. **Claude pricing.** PROTOCOL.md lists Claude prices only for Opus 5.5 / Sonnet 5.5 / Haiku 4.5. The test calls `claude-sonnet-4-5`, so I used its official list prices: 3/15, cache read 0.30, 5m write 3.75, 1h write 6.00 (the same 1.25x / 2x rules as PROTOCOL).
7. **Streaming, no-usage streams, `cache_write_mixed`, and synthetic probes were not re-run**; they fall outside the minimal scope of these three claims.

## Agreement with agy/devin

After writing the verdict table above, I read RESULT.md and compared item by item:

| Item | RESULT.md | My Measurement | Match? |
|---|---|---|---|
| Anthropic 5m cache write, single span | 0.008901, 1.0000x | 0.008901, 1.0000x | Match |
| Anthropic cache read, single span | 0.002587, 1.0001x | 0.002587, 1.0001x | Match |
| OpenAI cached / reasoning | 0.003348 / 0.009150 | 0.003348 / 0.009150 | Match |
| Gemini thinking (OpenLLMetry, agento11y SDK) | 0.009150, 1.0000x | 0.009150, 1.0000x | Match |
| Native SDK + OpenLLMetry, cache read | 0.005174, 2.0002x | 0.005174, 2.0002x | Match |
| Native SDK + OpenLIT, cache read | 0.005051, 1.9526x | 0.005051, 1.9526x | Match |
| 1h cache write (native SDK, OpenLLMetry SDK off) | 0.008901, 0.6755x, −32.45% | 0.008901, 0.6755x, −32.4% | Match |
| OpenInference | 0 cost series, Tempo 1/1 stored | 0 cost series, Tempo 1/1 stored | Match |
| Free quota and overage | 30,000/month, hard limit, total_overage = 0 | Same | Match |

- All numbers across the three claims match digit for digit, with no contradictions against RESULT.md.
- My independent inference that OpenLIT's fresh input tokens get clamped to 0 was directly measured in RESULT.md Finding 2 via a single-span control (0.002464, 0.9525x), reaching the same conclusion.
- Wording caution: Claim 2a says "billed 2x". OpenLLMetry + native SDK is indeed 2.00x; OpenLIT + native SDK is 1.95x to 2.00x (1.9526x on cache read), which RESULT.md's body states accurately. When quoting, do not state that OpenLIT is an exact 2x.
- Usage integral: RESULT.md recorded ~63 and I read ~71 (+8, even though I sent 13). RESULT.md already notes this metric is delayed and sparse, matching what I saw. It is not an exact counter, but it is over two orders of magnitude below 30,000 and does not affect Claim 3.
- Unverified parts of RESULT.md: streaming scenarios, no-usage streams, OpenLIT Gemini undercounting, synthetic probes, `agento11y` SDK Anthropic dual-root scenarios, and 403/401 permission observations.
