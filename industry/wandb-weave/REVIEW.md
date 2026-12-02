English | [中文](REVIEW.zh-CN.md)

# W&B Weave RESULT.md Independent Cross-Verification

> Review date: 2026-12-01
> Method: Reused repo mocks (`mock_anthropic` / `mock_openai` / `mock_gemini`, here on ports 46381, 46383, 46384, 46385) and the three `uv` venvs built by the original agent (`weave==0.54.1`, `anthropic==2.16.0`, `google-genai==3.6.1`, versions verified locally). Re-ran key scenarios with fresh run IDs, then used my own script calling `POST https://trace.wandb.ai/calls/stream_query` (`include_costs=true`) to read back `summary.usage` and `summary.weave.costs`. Did not rely on the original agent's raw JSON as evidence. Credentials were loaded in memory only and never printed or written to any file.
> Traffic: 4 native calls (3 stored), 3 OTLP runs (4 spans emitted, 4 stored), 7 stored calls total.

Run IDs used: `rv-pre-1201184457` (native, `google.genai` imported before `weave.init`), `rv-post-1201184523` (native, `google.genai` imported after), `rv-otlp-1201...` (OTLP, via `run_one_otlp.py`, Basic auth + `/otel/v1/traces`).

---

## Claim-by-Claim Verdicts

### Finding 1: Native Gemini `thoughts_tokens` are not billed (0.3005×): **CONFIRMED**
- Re-ran `generate/thinking` (pre-imported): `usage = {prompt_tokens:120, completion_tokens:260, total_tokens:1020, thoughts_tokens:640}`.
- `costs`: `prompt_tokens_total_cost = 0.00015`, `completion_tokens_total_cost = 0.0026`, total **$0.002750**. Truth is 120×1.25/M + 900×10/M = **$0.009150**, ratio 0.3005×, matching RESULT completely.

### Finding 2: `google.genai` imported after `weave.init()` is silently missed: **CONFIRMED**
- `rv-post-*`: sent 1 `generate/thinking` call; mock returned normally, no exception raised, read back **0 calls**.
- Root cause verified: `weave/integrations/patch.py` line 511 registers the patcher under key `"google.genai"`, while line 549 looks up `root_module = fullname.split(".")[0]` (i.e., `"google"`), so it never matches. **However, RESULT's class name `IntegrationImportHook` is wrong**; the actual class is `WeaveImportHook` (line 539). Conclusion is unaffected.

### Finding 3: Native `anthropic.Messages.stream()` drops all usage, cost, and output: **CONFIRMED**
- Re-ran `stream_helper/cumulative`: stored 1 `anthropic.Messages.stream` call with `summary.usage = null`, `summary.weave.costs = null`, and empty string `""` for `output`.
- Root cause analysis (`ParsedMessageStopEvent` is not `MessageStopEvent`) was not reproduced locally; only the symptom was verified.

### Finding 4: Anthropic 1-hour cache writes billed at the 5-minute rate: **CONFIRMED** (native path)
- Re-ran `create/cache_write_1h`: `usage.cache_creation = {ephemeral_1h_input_tokens:1900, ephemeral_5m_input_tokens:0}`, showing the TTL split was recorded. Yet `cache_creation_input_token_cost = 3.75e-06` and `cache_creation_input_tokens_total_cost = 0.007125`. Total: 0.000111 + 0.007125 + 0.001665 = **$0.008901**. Truth is 37×3 + 1900×6 + 111×15 = **$0.013176**, ratio 0.6755×, matching RESULT.
- OTLP 1h and mixed rows were not re-run here, but their arithmetic checks out (below).

### Finding 5: OTLP ignores OpenInference cache attributes: **CONFIRMED**
- Anthropic openinference `create/cache_read`: `prompt_tokens=1954, completion_tokens=123, cache_read/cache_creation = null`, cost **$0.007707** (truth $0.002587, 2.9794×).
- OpenAI openinference `chat/cached`: `prompt_tokens=2006, completion_tokens=300, cache_read = null`, cost **$0.0055075** (truth $0.0033475, 1.6453×).
- Both match RESULT.

### Finding 6: Native Anthropic SDK span and OpenLLMetry span are not deduplicated, costing 2×: **CONFIRMED**
- openllmetry `create/cache_read`: emitted 2 spans with scopes `com.anthropic.sdk.python` and `opentelemetry.instrumentation.anthropic`, under two different `trace_id`s (each a root span). Read back **2 separate calls** (`anthropic.messages.create` and `anthropic.chat`), each with `input=1954, cr=1900, cw=13, out=123` and cost $0.0025867. Total $0.005173, ratio 2.0×.
- Each individual span is billed accurately, confirming OTel GenAI cache field mapping works and corroborating the control in Finding 5.

### Finding 7: OTLP reasoning omitted from `summary.usage` while cost stays accurate: **Not re-run**
- Reasoning scenarios were not re-run here. Table cost math (120×1.25 + 900×10 = $0.009150) is right.

### Finding 8: Schema quirks, Float32 precision, `/agents/otel` split: **Partially CONFIRMED**
- Readback reproduced both `costs.total_tokens = 0` on native Anthropic and `requests = null` on OTLP.
- Float32 drift also reproduced, e.g., `0.00014999999621068127` and `0.0016649999579385621`.
- Auth-method equivalence and `/agents/otel/v1/traces` were not re-run here.

---

## Table Arithmetic Check (claude-sonnet-4-5: 3 / 3.75 / 6 / 0.30 / 15; gpt-5 & gemini-2.5-pro: 1.25 / 0.125 / 10)

| Scenario | Calculation ($/1M tokens × tokens) | Result | RESULT |
|---|---|---:|---|
| A cache_write | 37×3 + 1900×3.75 + 111×15 | 0.008901 | ✓ |
| A cache_read | 41×3 + 13×3.75 + 1900×0.3 + 123×15 | 0.0025868 | ✓ |
| A thinking | 29×3 + 800×15 | 0.012087 | ✓ |
| A cache_write_1h | 37×3 + 1900×6 + 111×15 | 0.013176; 0.008901/0.013176 = 0.6755 | ✓ |
| A cache_write_mixed | 37×3 + 400×3.75 + 1500×6 + 111×15 | 0.012276; ratio 0.7251 | ✓ |
| OpenAI/Gemini cached | 86×1.25 + 1920×0.125 + 300×10 | 0.0033475 | ✓ (written as 0.003348 in table, rounding) |
| reasoning/thinking | 120×1.25 + 900×10 | 0.009150 | ✓ |
| Gemini native thinking | 120×1.25 + 260×10 | 0.002750; ratio 0.3005 | ✓ |
| OI A cache_write | 1937×3 + 111×15 | 0.007476; ratio 0.8399 | ✓ |
| OI A cache_read | 1954×3 + 123×15 | 0.007707; ratio 2.9794 | ✓ |
| OI A 1h | 0.007476 / 0.013176 | 0.5674 | ✓ |
| OI cached | 2006×1.25 + 300×10 | 0.0055075; ratio 1.6453 | ✓ |
| OLL stream dup | 0.0025868 + (0.0025868 + 1×15e-6) | 0.0051885; ratio 2.0058 | ✓ |
| OLL 1h dup | 2×0.008901 / 0.013176 | 1.3511 | ✓ |

Quota figures are self-consistent: 142,458 + 64,954 + 531,644 = 739,056 bytes; 21 OTLP runs plus 5 duplicate spans equals 26 calls; 16 native calls minus 3 missed equals 13 calls.

## Minor Issues (Do Not Affect Conclusions)
1. In Finding 2's root cause, the class name should be `WeaveImportHook`, not `IntegrationImportHook` (line numbers 511 and 549 are right).
2. The note under §1's price table says official prices (including 1h at $6/M) "match `strict_cost.py`". In reality, `strict_cost.py` has only 5-minute rates (3 / 3.75 / 0.30 / 15). The $6/M rate comes from PROTOCOL's "1h = 2× input" rule; fix the attribution.
3. Account details such as plan / remaining Pro trial days were not verified (per rules, account settings were not accessed); noted for the record.

VERDICT: FIX
1. Finding 2: change `IntegrationImportHook` to `WeaveImportHook`.
2. §1 note: attribute 1h cache write $6/M to PROTOCOL.md's "1h = 2× input" rule, not `strict_cost.py`.
(All numeric conclusions are reproduced or verified; these two items are wording fixes only.)
