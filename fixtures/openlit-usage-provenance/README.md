# OpenLIT Usage Provenance Fixture (`openlit 1.45.0`)

> **Synthetic fixture, not an OpenLIT endorsement.**
> All spans in this directory are generated locally against [`mock_openai.py`](../../mock_openai.py) with synthetic token counts and zero real API calls.

## Context

In [openlit/openlit#2051](https://github.com/openlit/openlit/issues/2051) (Finding #19 in the repository README), OpenLIT's OpenAI instrumentation falls back to `general_tokens(text) = math.ceil(len(text) / 2)` when a streaming Chat Completions call omits `stream_options={"include_usage": True}`, and writes those heuristic estimates directly to `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.client.token.usage`, and `gen_ai.usage.cost` with no marker distinguishing them from provider-reported usage.

In the issue thread, Roy Tong (author of [openlit/openlit#1543](https://github.com/openlit/openlit/pull/1543), which introduced explicit `.reported` and `gen_ai.usage.derived.*` markers for reasoning tokens) asked whether we would jointly recalculate a three-case synthetic fixture from the mock:

1. **Provider usage present**
2. **Provider usage absent**
3. **Heuristic estimation enabled**

He suggested that a useful result could be the expected attribute set, a `PASS` / `FAIL` / `UNPROVABLE` verdict for each case, or one redacted span showing where provenance is lost. This fixture provides all three.

## Environment & Reproduction

Measured on:

| Package | Version |
|---|---|
| Python | `3.13.9` |
| `openlit` | `1.45.0` (latest PyPI release, published 2026-08-03) |
| `openai` | `3.60.0` |
| `opentelemetry-sdk` | `1.45.2` |
| `opentelemetry-api` | `1.45.2` |

`openlit 1.45.0` declares `openai<3.0.0`, so running against `openai 3.60.0` requires an override file (see the OpenLIT section of the root [README.md](../../README.md)):

```bash
uv venv .venv-openlit
printf 'openai==3.60.0\n' > overrides.txt
uv pip install --python .venv-openlit/bin/python --override overrides.txt openlit==1.45.0 openai==3.60.0 opentelemetry-sdk
.venv-openlit/bin/python fixtures/openlit-usage-provenance/run_fixture.py
```

`run_fixture.py` starts `mock_openai.py` on `127.0.0.1` with an ephemeral port, passes a deterministic local `pricing_json` matching OpenLIT's `gpt-5` rates (`promptPrice=0.00125`, `completionPrice=0.01`, `cacheReadPrice=0.000125` per 1K tokens) so it requires no network access, captures spans via `InMemorySpanExporter`, strips all content attributes, and writes [`results.json`](results.json).

## Source Code Inspection (`openlit 1.45.0`)

Before running the fixture, we inspected the installed `openlit 1.45.0` package (`openlit/__init__.py`, `openlit/_config.py`, `openlit/cli/config.py`, `openlit/__helpers.py`, `openlit/semcov/__init__.py`, and `openlit/instrumentation/openai/{__init__,openai,async_openai,utils}.py`):

1. **No toggle exists to enable or disable heuristic estimation.**
   - None of `openlit.init()` (22 parameters), `OpenlitConfig` (17 fields), or `openlit.cli.config.PARAMETER_CONFIG` exposes any flag or environment variable controlling token estimation.
   - In `openlit/instrumentation/openai/utils.py`, both `common_chat_logic()` and `common_response_logic()` execute unconditionally:
     ```python
     if hasattr(scope, "_input_tokens") and scope._input_tokens:
         input_tokens = scope._input_tokens
         output_tokens = scope._output_tokens
     else:
         input_tokens = general_tokens(prompt)
         output_tokens = general_tokens(scope._llmresponse)
     ```
     where `openlit/__helpers.py:general_tokens(text)` returns `math.ceil(len(text) / 2)`.
   - Even setting `capture_message_content=False` does **not** disable estimation: `format_content()` and `general_tokens()` run before the `if capture_message_content:` block (verified separately on `openlit 1.45.0`: `capture_message_content=False` still emits `gen_ai.usage.input_tokens=4359`, `output_tokens=5`, `cost=0.00549875`).
   - Because the guard checks truthiness (`and scope._input_tokens`), an explicit provider-reported `prompt_tokens: 0` would also fall through to `general_tokens()`.

2. **Neither `.reported` markers nor `gen_ai.usage.derived.*` exist in PyPI `openlit 1.45.0`.**
   - Full-package grep over installed `openlit 1.45.0` finds **0** occurrences of `.reported` and **0** `gen_ai.usage.derived.*` keys in `openlit/semcov/__init__.py` or any instrumentor.
   - Reason: `openlit 1.45.0` was uploaded to PyPI on **2026-08-03**, whereas PR `openlit/openlit#1543` was merged to `main` on **2026-09-15** and has not yet been included in a PyPI release.
   - Furthermore, PR `#1543` scoped `.reported` and `derived.*` only to reasoning tokens (`gen_ai.usage.reasoning.output_tokens.reported` and `gen_ai.usage.derived.completed_output_tokens`). On `main`, `common_chat_logic()` and `common_response_logic()` still fall back unconditionally to `general_tokens()` without any provenance marker on input/output tokens or cost.

3. **Implication for Case 3 (`heuristic_estimation_enabled`).**
   - `openlit 1.45.0` has no switch for heuristic estimation: it is always enabled and runs whenever provider usage is absent. Case 3 therefore needs no separate configuration or run; it is evaluated on the same span as Case 2, against a different expectation (estimates must be labeled and kept out of provider-reported fields). The span contains the evidence needed to decide, and the expectation is not met, so the verdict is **`FAIL`**, not `UNPROVABLE`. What cannot be tested on 1.45.0 is an opt-in/opt-out switch, because none exists.

## Basis for Expected Attributes

Expected attributes below combine two explicitly separated sources:

- **OTel GenAI Semantic Conventions** ([semantic-conventions-genai v0.1.0, client inference spans](https://github.com/open-telemetry/semantic-conventions-genai/blob/v0.1.0/docs/gen-ai/client-inference.md)): `gen_ai.usage.input_tokens` and `gen_ai.usage.output_tokens` are defined as "the number of input/output tokens reported by the provider for this inference operation", and instrumentations SHOULD populate input tokens "using a total provided by the provider when available or … by summing different token types parsed from the provider output". `gen_ai.usage.cache_read.input_tokens` is Recommended "when available and non-zero". The spec names no client-side estimation source and defines no estimation flag. It also contains no explicit prohibition, so our expectation that unflagged estimates stay out of these fields is our reading of "reported by the provider", not a quoted MUST NOT. `gen_ai.usage.cost` and the span attribute `gen_ai.client.token.usage` are OpenLIT-specific (OTel defines `gen_ai.client.token.usage` only as a metric, replaced in v0.1.0), so expectations for them come from the #1543 analogy below.
- **PR `openlit/openlit#1543` provenance convention (applied by analogy):** `#1543` established two rules for reasoning tokens: (a) emit an explicit boolean `.reported` marker so measured values (including explicit `0`) stay distinguishable from unknown/absent values, and (b) place client-computed figures under `gen_ai.usage.derived.*` so they can never be mistaken for provider-reported counts. Applying the same contract to top-level token usage yields `.reported` markers on `input_tokens` / `output_tokens` and a `gen_ai.usage.derived.*` namespace for any opt-in heuristic estimates.

## Three-Case Results (+ Non-Streaming Control)

Synthetic prompt for all calls: `system` = `"You are a helpful assistant. " * 300` (8,700 chars), `user` = `"hi"` (2 chars); `format_content()` adds role prefixes to 8,717 chars → `ceil(8717 / 2) = 4359`. Mock completion text: `"mock reply"` (10 chars) → `ceil(10 / 2) = 5`. Mock `cached` ground truth when provider returns usage: `prompt_tokens=2006` (including `cached_tokens=1920`), `completion_tokens=300`.

| Case | Request & Provider Usage | Expected Attributes (Basis) | Observed Usage & Marker Attributes (`openlit 1.45.0`) | Verdict |
|---|---|---|---|---|
| **Case 1: `provider_usage_present`** | `chat.completions.create(stream=True, stream_options={"include_usage": True})`<br>Provider sends `prompt=2006`, `cached=1920`, `completion=300` | **OTel GenAI:** `gen_ai.usage.input_tokens=2006`, `gen_ai.usage.output_tokens=300`, `gen_ai.usage.cache_read.input_tokens=1920`.<br>**#1543 analogy:** explicit `.reported=true` provenance marker (not present in `1.45.0`). | `gen_ai.usage.input_tokens=2006`<br>`gen_ai.usage.output_tokens=300`<br>`gen_ai.usage.cache_read.input_tokens=1920`<br>`gen_ai.usage.cache_creation.input_tokens=0`<br>`gen_ai.client.token.usage=2306`<br>`gen_ai.usage.cost=0.0033475`<br>**Provenance markers:** *none* (`{}`) | **PASS** *(values match OTel GenAI semconv; provenance marker absent in 1.45.0)* |
| **Control: non-streaming** | `chat.completions.create(stream=False)`<br>Provider sends `prompt=2006`, `cached=1920`, `completion=300` | Same as Case 1. | Identical to Case 1 (`input=2006`, `output=300`, `cache_read=1920`, `cache_creation=0`, `client.token.usage=2306`, `cost=0.0033475`).<br>**Provenance markers:** *none* (`{}`) | **PASS** *(non-streaming control matches Case 1)* |
| **Case 2: `provider_usage_absent`** | `chat.completions.create(stream=True)` (no `stream_options`)<br>Provider sends **no `usage`** on any chunk | **OTel GenAI (reading of "reported by the provider"):** leave `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` unset.<br>**#1543 analogy:** surface the unknown state via `.reported=false`, and do not write a guessed `gen_ai.usage.cost` (an OpenLIT attribute, not OTel). | `gen_ai.usage.input_tokens=4359`<br>`gen_ai.usage.output_tokens=5`<br>`gen_ai.client.token.usage=4364`<br>`gen_ai.usage.cost=0.00549875`<br>**Provenance markers:** *none* (`{}`) | **FAIL** *(silently writes unflagged `ceil(len/2)` estimates and cost into `gen_ai.usage.*`)* |
| **Case 3: `heuristic_estimation_enabled`** | Same request and span as Case 2 (estimation is always on; no toggle exists in `openlit 1.45.0`) | **OTel GenAI + #1543 analogy:** keep `gen_ai.usage.input_tokens` / `output_tokens` unpopulated (or marked `.reported=false`), and emit heuristic figures under `gen_ai.usage.derived.*` (e.g. `gen_ai.usage.derived.estimated_input_tokens` (hypothetical name, not defined by OpenLIT or OTel)). | Same runtime output as Case 2 (`input=4359`, `output=5`, `client.token.usage=4364`, `cost=0.00549875`, markers `{}`). No toggle available to test opt-in vs. off. | **FAIL** *(estimation always on in `openlit 1.45.0`; estimates written to `gen_ai.usage.*` with no `derived.*` attribute or `.reported` marker)* |

## Redacted Span Comparison: Where Provenance Is Lost

All prompt/message content attributes (`gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.system_instructions`) and ephemeral host/timing fields are stripped. Compare the streaming span when OpenAI returns usage (Case 1) vs. when OpenAI omits usage (Case 2):

**Case 1 — Provider usage present (`include_usage=True`)**
```json
{
  "name": "chat gpt-5",
  "instrumentation_scope": "openlit.instrumentation.openai",
  "attributes": {
    "telemetry.sdk.name": "openlit",
    "gen_ai.sdk.version": "3.60.0",
    "gen_ai.operation.name": "chat",
    "gen_ai.provider.name": "openai",
    "openai.api.type": "chat_completions",
    "gen_ai.request.model": "gpt-5",
    "gen_ai.response.model": "gpt-5",
    "gen_ai.request.stream": true,
    "gen_ai.response.finish_reasons": ["stop"],
    "gen_ai.client.token.usage": 2306,
    "gen_ai.usage.cache_creation.input_tokens": 0,
    "gen_ai.usage.cache_read.input_tokens": 1920,
    "gen_ai.usage.cost": 0.0033475,
    "gen_ai.usage.input_tokens": 2006,
    "gen_ai.usage.output_tokens": 300
  }
}
```

**Case 2 — Provider usage absent (`stream=True`, no `stream_options`)**
```json
{
  "name": "chat gpt-5",
  "instrumentation_scope": "openlit.instrumentation.openai",
  "attributes": {
    "telemetry.sdk.name": "openlit",
    "gen_ai.sdk.version": "3.60.0",
    "gen_ai.operation.name": "chat",
    "gen_ai.provider.name": "openai",
    "openai.api.type": "chat_completions",
    "gen_ai.request.model": "gpt-5",
    "gen_ai.response.model": "gpt-5",
    "gen_ai.request.stream": true,
    "gen_ai.response.finish_reasons": ["stop"],
    "gen_ai.client.token.usage": 4364,
    "gen_ai.usage.cost": 0.00549875,
    "gen_ai.usage.input_tokens": 4359,
    "gen_ai.usage.output_tokens": 5
  }
}
```

**Where provenance is lost:**
1. Both spans write to the same four usage/cost attributes: `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.client.token.usage`, and `gen_ai.usage.cost`.
2. Neither span carries any `.reported` flag, estimation marker, or `gen_ai.usage.derived.*` attribute.
3. The absence of `gen_ai.usage.cache_read.input_tokens` in Case 2 is not a reliable provenance signal. It happens here only because, on the streaming path, OpenLIT sets cache attributes after a usage chunk arrives, which is an implementation detail rather than a documented marker. By the same source (`if scope._input_tokens` guard), a usage chunk with `prompt_tokens: 0` produces estimated token counts and a `cache_read.input_tokens=0` attribute at the same time.
4. A backend or cost dashboard reading these spans therefore has no attribute telling it that `4359` input tokens, `5` output tokens and `$0.00549875` are client estimates rather than provider-reported values. Compared with the mock's synthetic usage for the same request (2006 prompt / 1920 cached / 300 completion, cost `$0.0033475`), the estimate is 1.64× the total cost and 15.68× the input cost, partly because cache hits are invisible to text-length estimation, while output is under-counted (5 vs 300). These ratios come from synthetic numbers and are not a measurement of real-world error.

## Limitations

- **Synthetic mock input:** Responses come from `mock_openai.py`, not OpenAI's live API. The prompt and token counts are synthetic and chosen to exercise cached streaming vs. missing-usage streaming deterministically.
- **Installed PyPI version only (`openlit 1.45.0`):** This fixture was executed against the published PyPI release `1.45.0`, not an unreleased checkout of `openlit/openlit` `main`. Inspection of `main` confirms PR `#1543` added `.reported` / `derived.*` only for reasoning tokens and did not alter `general_tokens()` fallback behavior, but `main` was not executed here.
- **Chat Completions synchronous path:** Only `client.chat.completions.create(...)` (streaming and non-streaming control) was executed. By source inspection, `async_chat_completions` and `responses` / `async_responses` share `common_chat_logic()` and `common_response_logic()` with the same unconditional `general_tokens()` fallback.
- **Spans only (`disable_metrics=True`, `disable_events=True`):** Only OTel spans were captured. Per `openlit/instrumentation/openai/utils.py`, the same estimated `input_tokens`, `output_tokens`, and `cost` variables are also passed to `emit_inference_event()` and `record_completion_metrics()` when enabled.
- **Static local pricing table:** `pricing_json` is supplied locally with OpenLIT's `gpt-5` chat rates so the fixture is offline and deterministic; live fetches from OpenLIT's remote `pricing.json` may change if upstream prices change.
- **Not an OpenLIT endorsement:** This is an independent synthetic conformance/reproduction fixture for issue `#2051`.
