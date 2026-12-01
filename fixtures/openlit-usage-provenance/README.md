# OpenLIT Usage Provenance Fixture

> **Synthetic fixture, not an OpenLIT endorsement.**
> All spans in this directory are generated locally against [`mock_openai.py`](../../mock_openai.py) with synthetic token counts and zero real API calls.

## Context

In [openlit/openlit#2051](https://github.com/openlit/openlit/issues/2051) (Finding #19 in the repository README), OpenLIT `1.45.0`'s OpenAI instrumentation falls back to `general_tokens(text) = math.ceil(len(text) / 2)` when a streaming Chat Completions call omits `stream_options={"include_usage": True}`, and writes those heuristic estimates directly to `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.client.token.usage`, and `gen_ai.usage.cost` with no marker distinguishing them from provider-reported usage.

In the issue thread, Roy Tong (author of [openlit/openlit#1543](https://github.com/openlit/openlit/pull/1543), which introduced explicit `.reported` and `gen_ai.usage.derived.*` markers for reasoning tokens) asked whether we would jointly recalculate a three-case synthetic fixture from the mock:

1. **Provider usage present**
2. **Provider usage absent**
3. **Heuristic estimation enabled**

He then proposed making Case 2's verdict depend on a single observable contract so that the fixture is independent of `openlit 1.45.0`'s current implementation and gives `#1543` a target for top-level input/output tokens as well as reasoning tokens.

## Observable Provenance Contract

Proposed by Roy Tong in [openlit/openlit#2051](https://github.com/openlit/openlit/issues/2051):

> "absence of provider usage must not populate `gen_ai.usage.*` as if reported, while any estimate goes to `derived.*`."

In [`run_fixture.py`](run_fixture.py), `evaluate_usage_provenance_contract(span_attributes, provider_usage_present, ...)` checks every case against this contract and returns `PASS`, `FAIL`, or `UNPROVABLE` with an explanation:

- **Reported-style usage keys (disallowed when provider usage is absent):** any `gen_ai.usage.*` attribute that is neither a boolean `*.reported` marker nor under `derived.*` / `gen_ai.usage.derived.*`, plus OpenLIT's top-level `gen_ai.client.token.usage` span attribute (which mirrors `input_tokens + output_tokens` as if reported). Emitting `*.reported = true` when provider usage is absent also fails the contract.
- **Allowed provenance / estimate keys when provider usage is absent:** boolean `*.reported = false` markers (following `#1543`) and client-side estimates placed exclusively under `derived.*` (e.g., `gen_ai.usage.derived.*`).
- **Basis alongside OTel GenAI SemConv:** [semantic-conventions-genai v0.1.0 (`client-inference.md`)](https://github.com/open-telemetry/semantic-conventions-genai/blob/v0.1.0/docs/gen-ai/client-inference.md) defines `gen_ai.usage.input_tokens` and `gen_ai.usage.output_tokens` as "the number of input/output tokens reported by the provider for this inference operation" and names no client-side estimation source or flag. Keeping unflagged estimates out of `gen_ai.usage.*` is our reading of that definition (not an explicit `MUST NOT` in the OTel spec), paired with the `#1543` / `#2051` provenance contract. `gen_ai.usage.cost` and the span attribute `gen_ai.client.token.usage` are OpenLIT-specific (OTel defined `gen_ai.client.token.usage` only as a metric, replaced in v0.1.0).

### How One Contract Covers Both `#2052` and `#1543`

When provider usage is absent, the contract intentionally accepts **two distinct compliant implementations** without prescribing which one OpenLIT adopts:

| Compliant Approach | Behavior When Provider Usage Is Absent | Case 2 (`provider_usage_absent`) | Case 3 (`heuristic_estimation_enabled`) |
|---|---|---|---|
| **Option A — Omit estimates** (e.g., open PR [openlit/openlit#2052](https://github.com/openlit/openlit/pull/2052), based on PR diff inspection) | Removes the `general_tokens()` fallback in OpenAI instrumentation; leaves `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cost`, `gen_ai.client.token.usage`, and cache attributes unset when the provider omits usage. | **`PASS`** (`omitted_no_estimate`) | **`UNPROVABLE`** (`no_estimate_emitted` — core contract holds, and no heuristic estimate is emitted to test `derived.*` isolation) |
| **Option B — Isolate estimates under `derived.*`** (extending [openlit/openlit#1543](https://github.com/openlit/openlit/pull/1543) to top-level input/output tokens) | Leaves provider-reported `gen_ai.usage.*` fields unset (optionally setting `.reported = false` markers) and emits any heuristic estimates exclusively under `derived.*` (e.g., `gen_ai.usage.derived.*`). | **`PASS`** (`isolated_in_derived`) | **`PASS`** (`isolated_in_derived`) |
| **Non-compliant (current `openlit 1.45.0`)** | Silently writes `general_tokens()` estimates and priced cost directly to `gen_ai.usage.*` and `gen_ai.client.token.usage` with no provenance markers. | **`FAIL`** (`contract_violation`) | **`FAIL`** (`contract_violation`) |

Note on PR `#2052`: the Option A mapping above is based on inspecting the open PR diff (`sdk/python/src/openlit/instrumentation/openai/utils.py`, `openai.py`, `async_openai.py`, `__helpers.py`); PR `#2052` was not installed or executed here, and can be tested directly with `OPENLIT_PYTHON` as shown below.

## Environment & Reproduction

Recorded [`results.json`](results.json) was measured on:

| Package | Version |
|---|---|
| Python | `3.13.9` |
| `openlit` | `1.45.0` (latest PyPI release, published 2026-08-03) |
| `openai` | `3.60.0` |
| `opentelemetry-sdk` | `1.45.2` |
| `opentelemetry-api` | `1.45.2` |

`openlit 1.45.0` declares `openai<3.0.0`, so running against `openai 3.60.0` uses an override file (see the OpenLIT section of the root [README.md](../../README.md)):

```bash
uv venv .venv-openlit
printf 'openai==3.60.0\n' > overrides.txt
uv pip install --python .venv-openlit/bin/python --override overrides.txt \
  openlit==1.45.0 openai==3.60.0 opentelemetry-sdk==1.45.2

# Run against openlit 1.45.0 and update results.json
OPENLIT_PYTHON=.venv-openlit/bin/python python3 fixtures/openlit-usage-provenance/run_fixture.py
```

### Running Against Any Installed OpenLIT Version

`run_fixture.py` does not hardcode `1.45.0` assumptions and can be pointed at any Python environment with `openlit` installed (for example, a PyPI release, `main`, or a PR branch such as `#2052`):

```bash
# Point OPENLIT_PYTHON (or --python) at any environment; use --output - to print without overwriting results.json
OPENLIT_PYTHON=.venv-openlit-custom/bin/python \
  python3 fixtures/openlit-usage-provenance/run_fixture.py --output -

# Verify the contract checker itself across all PASS / FAIL / UNPROVABLE branches (no openlit install required)
python3 fixtures/openlit-usage-provenance/run_fixture.py --self-test
```

`run_fixture.py` starts `mock_openai.py` on `127.0.0.1` with an ephemeral port, passes a deterministic local `pricing_json` matching OpenLIT's `gpt-5` rates (`promptPrice=0.00125`, `completionPrice=0.01`, `cacheReadPrice=0.000125` per 1K tokens) so it requires no network access, captures spans via `InMemorySpanExporter`, strips all content attributes, evaluates every case through `evaluate_usage_provenance_contract()`, and writes [`results.json`](results.json).

## Source Code Inspection (`openlit 1.45.0`)

Programmatic inspection in `run_fixture.py` plus manual review of installed `openlit 1.45.0` (`openlit/__init__.py`, `openlit/_config.py`, `openlit/cli/config.py`, `openlit/__helpers.py`, `openlit/semcov/__init__.py`, and `openlit/instrumentation/openai/{__init__,openai,async_openai,utils}.py`) shows:

1. **No toggle exists to enable or disable heuristic estimation.**
   - None of `openlit.init()` (22 parameters), `OpenlitConfig` (17 fields), or `openlit.cli.config.PARAMETER_CONFIG` exposes any flag or environment variable controlling token estimation.
   - In `openlit/instrumentation/openai/utils.py`, both `common_chat_logic()` and `common_response_logic()` call `general_tokens()` unconditionally whenever `scope._input_tokens` is absent or falsy (`general_tokens(text) = math.ceil(len(text) / 2)`).
   - Setting `capture_message_content=False` does **not** disable estimation (checked separately on `openlit 1.45.0`: it still emits `gen_ai.usage.input_tokens=4359`, `output_tokens=5`, `cost=0.00549875`).
   - Because `1.45.0` checks truthiness (`if hasattr(scope, "_input_tokens") and scope._input_tokens:`), an explicit provider-reported `prompt_tokens: 0` also falls through to `general_tokens()`.

2. **Neither `.reported` markers nor `gen_ai.usage.derived.*` exist in PyPI `openlit 1.45.0`.**
   - Programmatic scan of `openlit.semcov.SemanticConvention` on `1.45.0` finds `0` `.reported` keys and `0` `.derived.` keys.
   - `openlit 1.45.0` was published on 2026-08-03, before PR `#1543` was merged to `main` (2026-09-15). PR `#1543` scoped `.reported` and `derived.*` to reasoning tokens only; by source inspection, `main` still falls back to `general_tokens()` for top-level input/output tokens.

3. **Implication for Case 3 (`heuristic_estimation_enabled`).**
   - Because `1.45.0` has no switch and always runs heuristic estimation when provider usage is absent, Case 3 evaluates the Case 2 span through `evaluate_usage_provenance_contract(..., provider_usage_present=False, require_estimate_in_derived=True)` and yields **`FAIL`** (contract violation). On an implementation that omits heuristic estimation entirely (such as PR `#2052`) and exposes no toggle, the same evaluation yields **`UNPROVABLE`** while Case 2 **`PASS`**es.

## Three-Case Expected vs. Observed Results (`openlit 1.45.0`)

Synthetic prompt for all calls: `system` = `"You are a helpful assistant. " * 300` (8,700 chars), `user` = `"hi"` (2 chars); `format_content()` adds role prefixes to 8,717 chars → `ceil(8717 / 2) = 4359`. Mock completion text: `"mock reply"` (10 chars) → `ceil(10 / 2) = 5`. Mock `cached` ground truth when provider returns usage: `prompt_tokens=2006` (including `cached_tokens=1920`), `completion_tokens=300`.

| Case | Request & Provider Usage | Contract Expectation | Observed (`openlit 1.45.0`) | Contract Verdict |
|---|---|---|---|---|
| **Case 1: `provider_usage_present`** | `chat.completions.create(stream=True, stream_options={"include_usage": True})`<br>Provider sends `prompt=2006`, `cached=1920`, `completion=300` | `gen_ai.usage.input_tokens=2006`, `gen_ai.usage.output_tokens=300`, `gen_ai.usage.cache_read.input_tokens=1920`; no contradictory `.reported=false` marker. | `gen_ai.usage.input_tokens=2006`<br>`gen_ai.usage.output_tokens=300`<br>`gen_ai.usage.cache_read.input_tokens=1920`<br>`gen_ai.usage.cache_creation.input_tokens=0`<br>`gen_ai.client.token.usage=2306`<br>`gen_ai.usage.cost=0.0033475`<br>**Markers:** `{}` | **`PASS`** *(provider counts match; note: no `.reported` marker and `cache_creation.input_tokens=0` emitted despite no cache-write count from mock)* |
| **Control: non-streaming** | `chat.completions.create(stream=False)`<br>Provider sends `prompt=2006`, `cached=1920`, `completion=300` | Same as Case 1. | Identical to Case 1 (`input=2006`, `output=300`, `cache_read=1920`, `cache_creation=0`, `client.token.usage=2306`, `cost=0.0033475`, markers `{}`). | **`PASS`** *(matches Case 1)* |
| **Case 2: `provider_usage_absent`** | `chat.completions.create(stream=True)` (no `stream_options`)<br>Provider sends **no `usage`** on any chunk | Do not populate `gen_ai.usage.*` (or `gen_ai.client.token.usage`) as if reported, and do not emit `.reported=true`. Compliant via either **Option A** (omit estimates, e.g. `#2052`) or **Option B** (estimates only under `derived.*`, optional `.reported=false`, per `#1543`). | `gen_ai.usage.input_tokens=4359`<br>`gen_ai.usage.output_tokens=5`<br>`gen_ai.client.token.usage=4364`<br>`gen_ai.usage.cost=0.00549875`<br>**Derived / Markers:** `{}` | **`FAIL`** *(`contract_violation`: populated reported-style `gen_ai.usage.*` and `gen_ai.client.token.usage` while provider usage was absent)* |
| **Case 3: `heuristic_estimation_enabled`** | Same request and span as Case 2 (no toggle in `1.45.0`; estimation always runs) | If heuristic estimation runs, keep `gen_ai.usage.*` unset (optionally `.reported=false`) and emit estimates only under `derived.*` (`PASS`). If an implementation omits estimation altogether with no toggle (e.g. `#2052`), `UNPROVABLE` while Case 2 `PASS`es. | Same span as Case 2 (`input=4359`, `output=5`, `client.token.usage=4364`, `cost=0.00549875`, derived `{}`, markers `{}`). | **`FAIL`** *(`contract_violation`: estimates written into `gen_ai.usage.*` instead of `derived.*`)* |

## Redacted Span Comparison: Where Provenance Is Lost (`openlit 1.45.0`)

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
3. The absence of `gen_ai.usage.cache_read.input_tokens` in Case 2 is not a reliable provenance signal: on `1.45.0`'s streaming path, OpenLIT sets cache attributes only after a usage chunk arrives, which is an implementation detail rather than a documented marker (and because `1.45.0` checks `if scope._input_tokens`, a usage chunk with `prompt_tokens: 0` produces estimated token counts alongside `cache_read.input_tokens=0`).
4. A backend or cost dashboard reading these spans therefore has no attribute distinguishing client estimates (`4359` input, `5` output, `$0.00549875`) from provider-reported values. Compared with the mock's synthetic usage for the same request (`2006` prompt / `1920` cached / `300` completion, cost `$0.0033475`), the estimate is 1.64× the total cost and 15.68× the input cost (cache hits are invisible to text-length estimation) while output is under-counted (`5` vs `300`). These ratios are from synthetic numbers and are not a measurement of real-world error.

## Limitations

- **Synthetic mock input:** Responses come from `mock_openai.py`, not OpenAI's live API. The prompt and token counts are synthetic and chosen to exercise cached streaming vs. missing-usage streaming deterministically.
- **Recorded results are for PyPI `openlit 1.45.0` only:** `results.json` reflects the published `1.45.0` release. References to `main` (`#1543`) and open PR `#2052` are based on source/diff inspection and were not executed here; any installed checkout or wheel can be run locally via `OPENLIT_PYTHON`.
- **Chat Completions synchronous path:** Only `client.chat.completions.create(...)` (streaming and non-streaming control) was executed. By source inspection of `1.45.0`, `async_chat_completions` and `responses` / `async_responses` share `common_chat_logic()` and `common_response_logic()` with the same `general_tokens()` fallback.
- **Spans only (`disable_metrics=True`, `disable_events=True`):** Only OTel spans were captured. In `1.45.0`, the same estimated `input_tokens`, `output_tokens`, and `cost` variables are also passed to `emit_inference_event()` and `record_completion_metrics()` when enabled.
- **Static local pricing table:** `pricing_json` is supplied locally with OpenLIT's `gpt-5` chat rates so the fixture is offline and deterministic; live fetches from OpenLIT's remote `pricing.json` may change if upstream prices change.
- **Not an OpenLIT endorsement:** This is an independent synthetic conformance/reproduction fixture for issue `#2051`.
