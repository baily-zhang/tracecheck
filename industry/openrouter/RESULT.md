# OpenRouter — tracecheck Evaluation Report

> **Date:** 2026-12-01  
> **Method:** **real provider, response usage as truth** (per `industry/CLOUD_PROTOCOL.md`).  
> **Scope:** Real-provider evaluation of OpenRouter (`https://openrouter.ai/api/v1`) using **free models only** (strict `:free` IDs with all-zero pricing verified via `GET /api/v1/models`). Compares each response's `usage` object against OpenRouter's own server-side ledger (`GET /api/v1/generation?id=<id>`), account endpoints (`GET /api/v1/key`, `GET /api/v1/credits`, `GET /api/v1/activity`), and local OpenLLMetry / OpenInference OTel instrumentors (`InMemorySpanExporter`, no cloud backend).  
> **Credentials & Hygiene:** `OPENROUTER_API_KEY` was loaded in memory only from `~/.tracecheck-secrets/openrouter.env` (guarded by a `$0.01` per-key budget cap). No credits were added, no account settings were changed, and no API key, account label, user ID, workspace ID, or email address was written anywhere under `industry/openrouter/`.  
> **Epistemic labels:** Every conclusion below is explicitly marked **(measured)** or **(inferred)**.

---

## Free-Tier Limits & Quota Used

### Free-Tier Limits
Retrieved directly from OpenRouter's official documentation on `2026-12-01`:
- **Limits & Rate Limits:** <https://openrouter.ai/docs/api_reference/limits> (fetched via `https://openrouter.ai/docs/api_reference/limits.md`)
- **Usage Accounting:** <https://openrouter.ai/docs/cookbook/administration/usage-accounting>
- **Activity Export:** <https://openrouter.ai/docs/cookbook/administration/activity-export>

Documented limits for `:free` models:
- **Token pricing:** **$0 / token** (`pricing.prompt = "0"`, `pricing.completion = "0"`).
- **Per-minute rate limit:** **20 requests / minute** globally across `:free` model variants (returns HTTP `429`; `X-RateLimit-*` headers are omitted on successful responses and included only on OpenRouter-originated `429` responses).
- **Per-day request limit:**
  - **50 requests / day** if all-time purchased credits `< 10` (docs note the higher tier unlocks starting at `9` credits to absorb top-up fees).
  - **1,000 requests / day** if all-time purchased credits `>= 10`.
- **Live quota inspection:** `GET /api/v1/key` reports `free_model_daily_requests.{used, limit, remaining}` and `limit_remaining` (per-key USD cap).

### Quota Consumed by This Test **(measured)**
Verified via `GET /api/v1/key` and `GET /api/v1/credits` before and after all runs:
- **`free_model_daily_requests`:** `0 → 25` of `50` (**50.0%** of daily free quota; strictly under the `< 30` test budget).
- **Exact inference request breakdown:**
  - **25 HTTP 200 inference requests:**
    - `4` liveness baseline calls (`probe_liveness.py`: Nvidia, Liquid, Baidu, Recursive)
    - `11` Phase 1B direct Chat Completions probes (`run_probes.py`: `10` completed + `1` early client-aborted stream `ernie_stream_abort`)
    - `6` Phase 2 local instrumentor calls (`run_instrumentors.py`: `3` OpenLLMetry + `3` OpenInference)
    - `4` Phase 3 follow-up probes (`run_followup.py`: `1` Liquid CJK/code + `2` Nvidia caching pair + `1` Baidu `/api/v1/responses`)
  - **1 HTTP 400 client error:** `liquid/lfm-3-1.7b:free` rejected `reasoning: {"enabled": false}` (mandatory reasoning endpoint). Did **not** count against `free_model_daily_requests`.
  - **HTTP 429 upstream provider errors:** `1` archived in `raw_liveness.json` on `google/gemma-4-31b-it:free` (`Google AI Studio`, **(measured)**) plus `3` earlier HTTP `429` responses on `google/gemma-4-26b-a4b-it:free` during an aborted initial run (**unarchived observation** — no raw JSON saved). None counted against `free_model_daily_requests` (`used` remained `0` before the `4` liveness HTTP `200` calls brought it to `4`).
- **Credit / USD spend:** **`$0.00`** (`usage: 0`, `usage_daily: 0`, `limit: 0.01`, `limit_remaining: 0.01`; `/api/v1/credits` unchanged at `total_credits: 0`, `total_usage: 0.035` before and after).

---

## 1. Service, Versions, and How It Was Run

### Service & API Surface **(measured)**
- **Base URL:** `https://openrouter.ai/api/v1`
- **Observed server release header** (present on every response): `x-openrouter-release: api;b0134e95-db5a-4bda-bfd2-bd24cdd9e73f`
- **Inference endpoints tested:**
  - `POST /api/v1/chat/completions` (non-streaming default, non-streaming with deprecated `usage: {"include": true}`, streaming without `stream_options`, streaming with `stream_options: {"include_usage": true}`, reasoning enabled/disabled, prompt caching pairs, early client stream abort)
  - `POST /api/v1/responses` (non-streaming)
- **Ledger / metadata / account endpoints tested:**
  - `GET /api/v1/models` and `GET /api/v1/models/{author}/{slug}/endpoints`
  - `GET /api/v1/generation?id=<id>` (polled asynchronously after every HTTP 200 call)
  - `GET /api/v1/key`, `GET /api/v1/credits`, `GET /api/v1/activity`

### Live `:free` Model Catalog Snapshot (`2026-12-01`) **(measured)**
`GET /api/v1/models` returned **469** total models, of which **10** had IDs ending in `:free` with all-zero pricing (`pricing.prompt = "0"`, `pricing.completion = "0"`, plus router `openrouter/free`). All 10 reported `supports_implicit_caching = False` and no `input_cache_read` / `input_cache_write` pricing fields in `/endpoints`:

| Model ID (`:free`) | Upstream Provider | Tokenizer (`architecture`) | Reasoning Params | Used in Test? |
|---|---|---|---|---|
| `nvidia/nemotron-3.5-lightning:free` | Nvidia | `Other` | Yes | **Yes** (primary non-stream/stream/reasoning/cache/instrumentor) |
| `baidu/ernie-5.5-flash-preview:free` | Baidu | `Other` | Yes | **Yes** (primary reasoning/cache/abort/Responses API/instrumentor) |
| `liquid/lfm-3-1.7b:free` | Liquid | `Other` | Yes (mandatory) | **Yes** (liveness, mandatory-reasoning 400, CJK+code) |
| `recursive/flint-v1.0:free` | Recursive | `Other` | Yes | **Yes** (liveness cross-provider tokenizer baseline) |
| `google/gemma-4-26b-a4b-it:free` | Google AI Studio | `Gemma` | Yes | Attempted in aborted initial run — upstream HTTP 429 (unarchived) |
| `google/gemma-4-31b-it:free` | Google AI Studio | `Gemma` | Yes | Attempted — upstream HTTP 429 |
| `nvidia/nemotron-3.5-super-vl:free` | Nvidia | `Other` | Yes | No |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | Nvidia | `Other` | Yes | No |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | Nvidia | `Other` | Yes | No |
| `scaledown/toolcall:free` | ScaleDown | `Other` | No | No |

### Client Environment & Package Versions **(measured)**
No Docker containers were started; no local ports were bound (assigned port range `46450–46499` was not needed because calls hit OpenRouter directly and OTel spans were captured via `InMemorySpanExporter`). Phase 2 instrumentor checks ran in isolated `uv run --no-project` virtualenvs (`Python 3.13.2`):
- **OpenAI Python SDK:** `openai==3.62.0` (pointed at `base_url="https://openrouter.ai/api/v1"`)
- **OpenTelemetry SDK:** `opentelemetry-sdk==1.45.3` (`SimpleSpanProcessor` + `InMemorySpanExporter`)
- **OpenLLMetry:** `opentelemetry-instrumentation-openai==0.63.1`
- **OpenInference:** `openinference-instrumentation-openai==0.1.77`

### Reproducible Scripts & Artifacts (all under `industry/openrouter/`)
- [`or_common.py`](or_common.py): In-memory credential loader, redaction helper, strict `:free` all-zero-pricing guard (`assert_free_model`), raw Chat Completions / Responses HTTP clients, and `/api/v1/generation` poller.
- [`probe_liveness.py`](probe_liveness.py) → [`raw_liveness.json`](raw_liveness.json): 5-provider baseline probe.
- [`run_probes.py`](run_probes.py) → [`raw_probes.json`](raw_probes.json): 12 Phase 1B direct API probes.
- [`instrumentor_worker.py`](instrumentor_worker.py) & [`run_instrumentors.py`](run_instrumentors.py) → [`raw_instrumentors.json`](raw_instrumentors.json): Phase 2 OpenLLMetry & OpenInference checks.
- [`run_followup.py`](run_followup.py) → [`raw_followup.json`](raw_followup.json) + [`raw_recheck.json`](raw_recheck.json): Phase 3 CJK, Nvidia caching, Responses API, and delayed `/generation` re-check.
- [`analyze.py`](analyze.py): Reconciliation and summary script reproducing all ratios and tables below.

---

## 2. Scenario × Stack Results

> **Abbreviations:** `in` = `prompt_tokens` (`input_tokens` on Responses); `out` = `completion_tokens` (`output_tokens`); `cr` = `cached_tokens` / `native_tokens_cached`; `reas` = `reasoning_tokens` / `native_tokens_reasoning`; `norm` = `/api/v1/generation` `tokens_prompt / tokens_completion`; `nat` = `/api/v1/generation` `native_tokens_prompt / native_tokens_completion / native_tokens_cached / native_tokens_reasoning`. Every completed call returned `cost = 0`, `total_cost = 0`, `upstream_inference_cost = 0`, and `cache_write_tokens = 0`.

### 2.1 Direct OpenRouter API Probes (Raw HTTP vs `GET /api/v1/generation`)

| Scenario | Model (Provider) | API / Mode | Response `usage` (`in / out / cr / reas`) | `/generation` Native (`in / out / cr / reas`) | `/generation` Norm (`in / out`, ratio vs native) | `/generation` Meta (`streamed`, `cancelled`, poll lag) | Verdict |
|---|---|---|---|---|---|---|---|
| `live_nvidia` | `nvidia/nemotron-3.5-lightning:free` (Nvidia) | Chat / non-stream | `23 / 64 / 0 / 64` | `23 / 64 / 0 / 64` | `7 / 59` (`0.304×` / `0.922×`) | `streamed=True`, `cancelled=False`, `8.79s` (5 polls) | ⚠️ Exact native match; norm prompt **−69.6%**; `streamed=True` on non-stream |
| `live_liquid` | `liquid/lfm-3-1.7b:free` (Liquid) | Chat / non-stream | `17 / 61 / 0 / 59` | `17 / 61 / 0 / 59` | `7 / 64` (`0.412×` / `1.049×`) | `streamed=True`, `cancelled=False`, `9.12s` (5 polls) | ⚠️ Exact native match; norm prompt **−58.8%**; `streamed=True` on non-stream |
| `live_baidu` | `baidu/ernie-5.5-flash-preview:free` (Baidu) | Chat / non-stream | `32 / 29 / 0 / 27` | `32 / 29 / 0 / 27` | `7 / 29` (`0.219×` / `1.000×`) | `streamed=True`, `cancelled=False`, `8.77s` (5 polls) | ⚠️ Exact native match; norm prompt **−78.1%**; `streamed=True` on non-stream |
| `live_recursive` | `recursive/flint-v1.0:free` (Recursive) | Chat / non-stream | `9 / 44 / 0 / 39` | `9 / 44 / 0 / 39` | `7 / 41` (`0.778×` / `0.932×`) | `streamed=True`, `cancelled=False`, `15.49s` (9 polls) | ⚠️ Exact native match; norm prompt **−22.2%**; `streamed=True` on non-stream |
| `live_google` | `google/gemma-4-31b-it:free` (Google AI Studio) | Chat / non-stream | HTTP `429` (upstream) | N/A | N/A | N/A (0 daily quota used) | ⚠️ Upstream provider rate-limited |
| `nemotron_nonstream_default` | `nvidia/nemotron-3.5-lightning:free` (Nvidia) | Chat / non-stream, no `usage` param | `29 / 8 / 0 / 0` | `29 / 8 / 0 / 0` | `15 / 8` (`0.517×` / `1.000×`) | `streamed=True`, `cancelled=False`, `9.19s` (5 polls) | ✅ Full `usage` + `cost=0` returned automatically; exact native match |
| `nemotron_nonstream_usage_include` | `nvidia/nemotron-3.5-lightning:free` (Nvidia) | Chat / non-stream, `usage:{include:true}` | `29 / 8 / 0 / 0` | `29 / 8 / 0 / 0` | `15 / 8` (`0.517×` / `1.000×`) | `streamed=True`, `cancelled=False`, `9.24s` (5 polls) | ✅ Byte-identical `usage` object vs default (confirms param is no-op) |
| `nemotron_stream_default` | `nvidia/nemotron-3.5-lightning:free` (Nvidia) | Chat / stream, **no `stream_options`** | `29 / 8 / 0 / 0` (1 terminal SSE chunk) | `29 / 8 / 0 / 0` | `15 / 8` (`0.517×` / `1.000×`) | `streamed=True`, `cancelled=False`, `8.13s` (4 polls) | ✅ Auto-emits terminal usage chunk; 100% consistent with non-stream |
| `nemotron_stream_include_usage` | `nvidia/nemotron-3.5-lightning:free` (Nvidia) | Chat / stream + `include_usage:true` | `29 / 8 / 0 / 0` (1 terminal SSE chunk) | `29 / 8 / 0 / 0` | `15 / 8` (`0.517×` / `1.000×`) | `streamed=True`, `cancelled=False`, `9.34s` (5 polls) | ✅ Byte-identical usage & SSE structure vs `nemotron_stream_default` |
| `nemotron_reasoning_nonstream` | `nvidia/nemotron-3.5-lightning:free` (Nvidia) | Chat / non-stream, `reasoning:medium` | `44 / 429 / 0 / 397` | `44 / 429 / 0 / 397` | `28 / 324` (`0.636×` / `0.755×`) | `streamed=True`, `cancelled=False`, `9.46s` (5 polls) | ⚠️ Exact native match (subset reasoning); norm out **−24.5%** |
| `nemotron_reasoning_stream` | `nvidia/nemotron-3.5-lightning:free` (Nvidia) | Chat / stream + `include_usage`, `reasoning:medium` | `44 / 352 / 0 / 318` | `44 / 352 / 0 / 318` | `28 / 279` (`0.636×` / `0.793×`) | `streamed=True`, `cancelled=False`, `9.36s` (5 polls) | ⚠️ Exact native match; norm out **−20.7%** |
| `ernie_reasoning_nonstream` | `baidu/ernie-5.5-flash-preview:free` (Baidu) | Chat / non-stream, `reasoning:medium` | `52 / 128 / 0 / 100` | `52 / 128 / 0 / 100` | `28 / 83` (`0.538×` / `0.648×`) | `streamed=True`, `cancelled=False`, `9.29s` (5 polls) | ⚠️ Exact native match; norm out **−35.2%** |
| `ernie_reasoning_stream_no_opt` | `baidu/ernie-5.5-flash-preview:free` (Baidu) | Chat / stream, **no `stream_options`**, `reasoning:medium` | `52 / 134 / 0 / 103` | `52 / 134 / 0 / 103` | `28 / 87` (`0.538×` / `0.649×`) | `streamed=True`, `cancelled=False`, `11.39s` (6 polls) | ⚠️ Auto-emits terminal usage incl. reasoning; norm out **−35.1%** |
| `liquid_cjk_nonstream` | `liquid/lfm-3-1.7b:free` (Liquid) | Chat / non-stream, `reasoning:{enabled:false}` | HTTP `400` (`Reasoning is mandatory...`) | N/A | N/A | N/A (0 daily quota used) | ⚠️ Endpoint rejects disabling reasoning |
| `liquid_cjk_reasoning_nonstream` | `liquid/lfm-3-1.7b:free` (Liquid) | Chat / non-stream, CJK + Python code | `99 / 363 / 0 / 269` | `99 / 363 / 0 / 269` | `103 / 432` (`1.040×` / `1.190×`) | `streamed=True`, `cancelled=False`, `9.23s` (5 polls) | ⚠️ Exact native match; norm out **+19.0%** |
| `ernie_cache_prime` | `baidu/ernie-5.5-flash-preview:free` (Baidu) | Chat / non-stream, ~16.6k-char system prompt | `3077 / 15 / 0 / 0` | `3077 / 15 / 0 / 0` | `4180 / 17` (`1.358×` / `1.133×`) | `streamed=True`, `cancelled=False`, `7.22s` (2 polls) | ⚠️ Exact native match; norm prompt **+35.8%** (+1,103 tokens) |
| `ernie_cache_hit` | `baidu/ernie-5.5-flash-preview:free` (Baidu) | Chat / non-stream, repeat system prompt (+1s) | `3076 / 14 / 0 / 0` | `3076 / 14 / 0 / 0` | `4176 / 13` (`1.358×` / `0.929×`) | `streamed=True`, `cancelled=False`, `4.25s` (1 poll) | ⚠️ Exact native match; no implicit caching on Baidu `:free` (`cr=0`) |
| `nemotron_cache_prime` | `nvidia/nemotron-3.5-lightning:free` (Nvidia) | Chat / non-stream, ~16.6k-char system prompt | `3306 / 13 / 0 / 0` | `3306 / 13 / 0 / 0` | `4180 / 14` (`1.264×` / `1.077×`) | `streamed=True`, `cancelled=False`, `16.07s` (9 polls) | ⚠️ Exact native match; norm prompt **+26.4%** |
| `nemotron_cache_hit` | `nvidia/nemotron-3.5-lightning:free` (Nvidia) | Chat / non-stream, repeat system prompt (+1s) | **`3305 / 4 / 2112 / 0`** | **`3305 / 4 / 2112 / 0`** | `4176 / 1` (`1.264×` / `0.250×`) | `streamed=True`, `cancelled=False`, `14.85s` (8 polls) | ✅ **Implicit cache hit (63.9%)** despite catalog `supports_implicit_caching=False`; exact native match; norm out **0.250×** |
| `ernie_stream_abort` | `baidu/ernie-5.5-flash-preview:free` (Baidu) | Chat / stream, client aborted after 5 chunks (966 chars) | **`null`** (no usage event received) | **`25 / 249 / 0 / 0`** | `25 / 249` (`1.000×` / `1.000×`) | `streamed=True`, **`cancelled=True`**, `9.71s` (5 polls) | ❌ **Client blind (no usage); server writes normalized estimate into `native_tokens_*` without flag** |
| `ernie_responses_api` | `baidu/ernie-5.5-flash-preview:free` (Baidu) | **Responses API** (`/api/v1/responses`), non-stream | `52 / 120 / 0 / 89` | `52 / 120 / 0 / 89` *(after recheck)* | `28 / 71` (`0.538×` / `0.592×`) | `streamed=True`, `api_type="completions"`, **404 for 25.4s** (200 on delayed recheck) | ⚠️ Exact native match once indexed; single-sample >25s lag outlier (not reproduced in cross-val: 11.85s); mislabeled `api_type="completions"` & `streamed=True` |

### 2.2 Local OTel Instrumentors Against Real OpenRouter Responses (`InMemorySpanExporter`)

Each stack ran 3 real OpenRouter calls via `openai.OpenAI(base_url="https://openrouter.ai/api/v1")`. In all 6 calls, `response.usage` and `/api/v1/generation` `native_tokens_*` matched 100%.

| Stack | Scenario | Model Sent | Stream / `include_usage` | Truth (`response.usage` == `/gen` native) (`in / out / cr / reas / cost`) | Spans | Span Token Attributes Recorded | Span Model & Provider/System & Cost | Verdict |
|---|---|---|---|---|---:|---|---|---|
| `openllmetry` (`0.63.1`) | `ernie_nonstream_reasoning` | `baidu/ernie-5.5-flash-preview:free` | `False` / `False` | `52 / 130 / 0 / 99 / $0` | 1 | `input=52`, `output=130`, `cache_read=0`, `total=182`, **`gen_ai.usage.reasoning_tokens=99`** (non-spec name) | `provider="openrouter"`, **`model="ernie-5.5-flash-preview:free"`** (stripped `baidu/`), no cost | ⚠️ Non-spec reasoning key (#14); author prefix stripped; no `cost` |
| `openllmetry` (`0.63.1`) | `ernie_stream_no_include_usage` | `baidu/ernie-5.5-flash-preview:free` | `True` / **`False`** | `52 / 112 / 0 / 110 / $0` | 1 | `input=52`, `output=112`, `cache_read=0`, `total=164`, **reasoning MISSING** (`110` dropped) | `provider="openrouter"`, **`model="ernie-5.5-flash-preview:free"`** (stripped `baidu/`), no cost | ❌ Auto-sent stream usage captured, but **all 110 reasoning tokens dropped** (`openllmetry#4660`) |
| `openllmetry` (`0.63.1`) | `nemotron_stream_include_usage` | `nvidia/nemotron-3.5-lightning:free` | `True` / `True` | `44 / 333 / 0 / 311 / $0` | 1 | `input=44`, `output=333`, `cache_read=0`, `total=377`, **reasoning MISSING** (`311` dropped) | `provider="openrouter"`, **`model="nemotron-3.5-lightning:free"`** (stripped `nvidia/`), no cost | ❌ **All 311 reasoning tokens dropped** (`openllmetry#4660`); author prefix stripped |
| `openinference` (`0.1.77`) | `ernie_nonstream_reasoning` | `baidu/ernie-5.5-flash-preview:free` | `False` / `False` | `52 / 107 / 0 / 105 / $0` | 1 | `prompt=52`, `completion=107`, `cache_read=0`, `cache_write=0`, **`reasoning=105`**, `total=159` | **`llm.system="openai"`** (ignores OpenRouter URL), `llm.model_name="baidu/ernie-5.5-flash-preview:free"`, no cost | ⚠️ All tokens 100% accurate; provider misattributed as `openai`; no `cost` |
| `openinference` (`0.1.77`) | `ernie_stream_no_include_usage` | `baidu/ernie-5.5-flash-preview:free` | `True` / **`False`** | `52 / 105 / 0 / 103 / $0` | 1 | `prompt=52`, `completion=105`, `cache_read=0`, `cache_write=0`, **`reasoning=103`**, `total=157` | **`llm.system="openai"`**, `llm.model_name="baidu/ernie-5.5-flash-preview:free"`, no cost | ⚠️ All tokens 100% accurate even without `include_usage`; `llm.system="openai"`; no `cost` |
| `openinference` (`0.1.77`) | `nemotron_stream_include_usage` | `nvidia/nemotron-3.5-lightning:free` | `True` / `True` | `44 / 500 / 0 / 500 / $0` | 1 | `prompt=44`, `completion=500`, `cache_read=0`, `cache_write=0`, **`reasoning=500`**, `total=544` | **`llm.system="openai"`**, `llm.model_name="nvidia/nemotron-3.5-lightning:free"`, no cost | ⚠️ All tokens 100% accurate; `llm.system="openai"`; no `cost` |

### 2.3 Account & Activity Endpoints Reconciliation

| Endpoint | HTTP Status | Observed Response Summary | Consistency vs Inference Runs |
|---|---:|---|---|
| `GET /api/v1/key` | `200` | `is_free_tier: true`, `limit: 0.01`, `limit_remaining: 0.01`, `usage: 0`, `usage_daily: 0`, `free_model_daily_requests: {used: 0 → 25, limit: 50, remaining: 50 → 25}` | ✅ Spend `$0.00` matches; daily counter matches all 25 HTTP 200 calls (updated asynchronously — see Finding 7) |
| `GET /api/v1/credits` | `200` | `total_credits: 0`, `total_usage: 0.035` (identical before and after all 25 calls) | ✅ Zero delta (`$0.00` spent) |
| `GET /api/v1/activity` | `403` | `{"error": {"message": "Only management keys can fetch activity for an account", "code": 403}}` | ⚠️ Blocked for standard inference API keys |

---

## 3. Findings

### Finding 1: `response.usage` matches `/api/v1/generation` `native_tokens_*` 100% across all completed calls; subset semantics held in our samples but broke on truncation in cross-validation **(measured)**
- Across all **24/24** completed HTTP 200 requests (23 Chat Completions across Nvidia, Baidu, Liquid, and Recursive + 1 Responses API call on Baidu after indexing completed), `response.usage` matched `GET /api/v1/generation?id=<id>` exactly on every native field:
  - `prompt_tokens` / `input_tokens` == `native_tokens_prompt`
  - `completion_tokens` / `output_tokens` == `native_tokens_completion`
  - `prompt_tokens_details.cached_tokens` / `input_tokens_details.cached_tokens` == `native_tokens_cached`
  - `completion_tokens_details.reasoning_tokens` / `output_tokens_details.reasoning_tokens` == `native_tokens_reasoning`
  - `usage.cost` == `total_cost` == `0` and `cost_details.upstream_inference_cost` == `upstream_inference_cost` == `0`
- Within our primary sample set, reasoning and cached tokens satisfied **OpenAI subset semantics** **(measured)**: `reasoning_tokens <= completion_tokens` held on all **16** reasoning calls with `reasoning_tokens > 0` (`15` Chat Completions + `1` Responses API, including `64 <= 64` and `500 <= 500` when hitting `max_tokens`), and `cached_tokens <= prompt_tokens` (`2112 <= 3305`) on `nemotron_cache_hit`. However, `reasoning_tokens <= completion_tokens` is **not** universally guaranteed: during independent cross-validation (`crossval_raw.json`, `cv_stream_abort`), a truncated `baidu/ernie-5.5-flash-preview:free` stream (`max_tokens=1200`, `finish_reason="length"`) returned `completion_tokens = 1200` with **`reasoning_tokens = 1203`** (and `/api/v1/generation` recorded the same `native_tokens_completion = 1200`, `native_tokens_reasoning = 1203`), demonstrating a counterexample where reasoning exceeds completion on truncation **(measured)**.

### Finding 2: Normalized `tokens_prompt` / `tokens_completion` in `/api/v1/generation` diverge dramatically from `native_tokens_*` in both directions (`0.219×`–`1.358×` prompt; `0.250×`–`1.190×` completion) **(measured)**
- Every `GET /api/v1/generation` payload returns both normalized (`tokens_prompt`, `tokens_completion`) and native (`native_tokens_prompt`, `native_tokens_completion`) token fields.
- Across our English/ASCII probes (`n=24`, prompts from 27 to 16,644 chars), normalized counts tracked raw message character length at **~3.86–4.00 characters per token** (`pchars / tokens_prompt = 3.857–4.000`, from `27/7 = 3.857` on `"Reply with one word: Paris."` and `97/25 = 3.880` on `ernie_stream_abort` up to `16,644/4180 = 3.982` on cache primes and `112/28 = 4.000` on the reasoning prompt; `cchars / tokens_completion = 3.627–3.923` on English completions ≥31 chars, and `3/1 = 3.000` on the 3-char `"512"` reply; on the mixed CJK+Python probe `liquid_cjk_reasoning_nonstream`, the ratio was lower at `284/103 = 2.757` prompt and `1053/432 = 2.438` completion; all ratios reproduced by [`analyze.py`](analyze.py)) **(measured)**, indicating a fixed normalized counter / ~4-chars-per-token English approximation that excludes chat-template tokens **(inferred)**.
- Because of that, normalized counts disagree sharply with actual billed native tokens in **both directions** **(measured)**:
  - **Short prompts (undercounts by up to 78.1%):** For the identical 27-character prompt `"Reply with one word: Paris."`, `tokens_prompt` was `7` on all 4 models, whereas `native_tokens_prompt` was `32` on Baidu ERNIE (**0.219×**), `23` on Nvidia Nemotron (**0.304×**), `17` on Liquid LFM-3 (**0.412×**), and `9` on Recursive Flint (**0.778×**).
  - **Long English prompts (overcounts by up to 35.8%):** On our 16,644-char prompt, `tokens_prompt` was `4180` vs `native_tokens_prompt = 3077` on Baidu ERNIE (**1.358×**, +1,103 tokens) and `3306` on Nvidia Nemotron (**1.264×**, +874 tokens).
  - **Reasoning & short completions:** `tokens_completion` undercounted reasoning outputs by **−20.7% to −35.2%** (`ernie_reasoning_nonstream`: `83 vs 128`, `0.648×`; `nemotron_reasoning_nonstream`: `324 vs 429`, `0.755×`), overcounted Liquid CJK+code output by **+19.0%** (`432 vs 363`, `1.190×`), and dropped to `1 vs 4` (**0.250×**) on `nemotron_cache_hit`.
- Any audit or cost pipeline reading `tokens_prompt` / `tokens_completion` from `/api/v1/generation` instead of `native_tokens_*` will misstate usage severely **(inferred)**.

### Finding 3: OpenRouter auto-emits full `usage` (and `cost`) on every non-streaming and streaming response without `usage: {include: true}` or `stream_options: {include_usage: true}`, avoiding tracecheck Finding #13 **(measured)**
- On Chat Completions, `nemotron_nonstream_default` (no `usage` param) and `nemotron_nonstream_usage_include` (`usage: {"include": true}`) returned **identical** `usage` payloads containing `cost`, `is_byok`, `cost_details`, `prompt_tokens_details`, and `completion_tokens_details`, confirming OpenRouter's docs that `usage: {include: true}` is now a no-op **(measured)**.
- On streaming Chat Completions **without** `stream_options` (`nemotron_stream_default`, `ernie_reasoning_stream_no_opt`, and both instrumentor `ernie_stream_no_include_usage` runs), OpenRouter still emitted a terminal SSE chunk carrying the complete `usage` object (identical to `stream_options: {"include_usage": true}` and non-streaming) **(measured)**. Unlike native OpenAI Chat Completions (tracecheck Finding #13), omitting `include_usage` does **not** cause `$0` / missing-usage spans on OpenRouter **(measured)**.
- **Wire-format nuance:** OpenRouter's terminal usage SSE event has `choices_len: 1` and repeats `finish_reason: "stop"` (seen on both event 4 and event 5 in `nemotron_stream_default` and `ernie_reasoning_stream_no_opt`) rather than OpenAI's `choices: []` **(measured)**. `openai==3.62.0`, OpenLLMetry `0.63.1`, and OpenInference `0.1.77` all handled this without error **(measured)**.

### Finding 4: On a client-aborted stream (`cancelled: true`), the client gets no usage while `/api/v1/generation` silently populates `native_tokens_*` with normalized estimates **(measured / inferred)**
- In `ernie_stream_abort`, the client closed the SSE stream after 5 content chunks (`966` chars); `usage_events_count` was `0`, `done_seen` was `false`, and client-side `usage` was `null` **(measured)**.
- `GET /api/v1/generation` still recorded the call (`cancelled: true`, `finish_reason: null`, `native_finish_reason: null`) with `tokens_prompt: 25`, `tokens_completion: 249`, and **identical** `native_tokens_prompt: 25`, `native_tokens_completion: 249` **(measured)**.
- On **short prompts**, completed Baidu ERNIE calls consistently had `native_tokens_prompt` substantially higher than normalized `tokens_prompt` (e.g., `32 vs 7` and `52 vs 28` in our runs, and `41 vs 15`, `43 vs 23`, `35 vs 10` in cross-validation; long prompts invert because native BPE is denser, e.g., `ernie_cache_prime` `3077 vs 4180`) **(measured)**. By contrast, on the aborted short-prompt stream `native_tokens_prompt == tokens_prompt == 25` (`97 chars / 3.88`) and `native_tokens_completion == tokens_completion == 249` (`966 chars / 3.88`) — independently reproduced in `crossval_abort_raw.json` (`tokens_prompt = native_tokens_prompt = 25`, `tokens_completion = native_tokens_completion = 170` for 657 partial chars ≈ `3.86` chars/tok, unchanged on a 30 s reread) **(measured)**. This indicates OpenRouter falls back to its normalized character heuristic inside the `native_tokens_*` columns when the upstream provider never delivers a final usage object, without any `estimated` flag **(inferred)**.
- On paid models, client-side tracing would see `0` usage for aborted streams while OpenRouter's server-side ledger records and bills estimated tokens, creating silent client-vs-provider billing drift **(inferred)**.

### Finding 5: `/api/v1/generation` exhibits multi-second async indexing lag (4–22 s on Chat, one >25 s outlier) and three metadata mismatches (`streamed: true`, `api_type: "completions"`, dated model permaslugs) **(measured)**
- **Indexing lag:** Polling `GET /api/v1/generation?id=<id>` shortly after completion returned HTTP `404` before succeeding. Across 24 Chat Completions records, measured lag to first HTTP `200` was **min 4.25 s, median 9.26 s, max 21.57 s** (`1–12` attempts; note this includes `or_common.poll_generation`'s 2.0–2.5 s initial wait and 1.5 s polling interval, so it is an upper-bound approximation) **(measured)**. On our single Responses API sample (`ernie_responses_api`, `POST /api/v1/responses`), all 15 polls over **25.41 s** returned `HTTP 404`, and a delayed recheck (`raw_recheck.json`, ~2 min after polling ended) returned `HTTP 200` with exact matching token counts **(measured)**. However, that >25 s lag was a **single-sample observation and was not reproduced** as an inherent Responses API delay: independent cross-validation (`crossval_raw.json`, `cv_responses`, 1 s polling) retrieved a `POST /api/v1/responses` record in **11.85 s**, indistinguishable from Chat Completions (6.10–11.82 s in the same run) **(measured)**. Even without that outlier, integrations using a common 0.5–1.5 s delay will see high `404` rates **(inferred)**.
- **`streamed: true` on non-streaming requests:** **16/16** non-streaming requests (`15` Chat Completions + `1` Responses API, all sent with `stream: false` or omitted) were recorded in `/api/v1/generation` with **`streamed: true`** **(measured)**, likely reflecting OpenRouter's internal upstream streaming rather than the client's request mode **(inferred)**.
- **`api_type: "completions"` on `/api/v1/responses`:** `ernie_responses_api` was sent to `POST /api/v1/responses`, yet `/api/v1/generation` recorded `api_type: "completions"` **(measured)**.
- **Model slug mismatch:** Inference responses return the requested alias (e.g., `nvidia/nemotron-3.5-lightning:free`, `baidu/ernie-5.5-flash-preview:free`), whereas `/api/v1/generation` stores the canonical dated permaslug (`nvidia/nemotron-3.5-lightning-20260807:free`, `baidu/ernie-5.5-flash-preview-20261110:free`) **(measured)**.

### Finding 6: Implicit prompt caching triggered on Nvidia `:free` (`63.9%` hit) despite `/endpoints` reporting `supports_implicit_caching: false` **(measured)**
- All 10 `:free` endpoints advertised `supports_implicit_caching: false` and omitted `input_cache_read` pricing in `GET /api/v1/models/{author}/{slug}/endpoints` **(measured)**.
- Nevertheless, repeating the same ~16.5k-char system prompt 1 s apart on `nvidia/nemotron-3.5-lightning:free` produced **`prompt_tokens_details.cached_tokens = 2112`** out of `3305` prompt tokens (**63.9% cache hit**), reconciled identically as `native_tokens_cached = 2112` in `/api/v1/generation` (`cache_discount: null` since pricing is `$0`) **(measured)**.
- The identical prompt pair on `baidu/ernie-5.5-flash-preview:free` returned `cached_tokens = 0` / `native_tokens_cached = 0` on both calls **(measured)**.

### Finding 7: `GET /api/v1/activity` rejects standard API keys (`HTTP 403`), and `free_model_daily_requests` updates asynchronously **(measured)**
- Calling `GET /api/v1/activity` with the inference API key returned:
  ```json
  {"error": {"message": "Only management keys can fetch activity for an account", "code": 403}}
  ```
  Programmatic account-level activity reconciliation therefore requires a separate Management/Provisioning key **(measured)**.
- `GET /api/v1/key` remained accessible (`HTTP 200`) and tracked `free_model_daily_requests.used` from `0` to `25`. Immediately after Phase 1B (`10` completed + `1` aborted HTTP `200` + `1` HTTP `400`), `used` rose by only `10` (`4 → 14`); immediately after Phase 3 it was `24`; ~2 minutes later (`raw_recheck.json`) it settled at **`25`**, matching the exact count of all `25` HTTP `200` inference calls while excluding the `1` archived HTTP `400` and the upstream HTTP `429` error(s) (`1` archived in `raw_liveness.json`, plus `3` unarchived from the aborted initial run) **(measured for archived calls; delayed attribution specifically to the aborted stream or Responses call is inferred)**.

### Finding 8: Local OTel instrumentors against real OpenRouter calls — OpenLLMetry strips the `author/` model prefix and drops streaming `reasoning_tokens`; OpenInference gets all tokens right but hardcodes `llm.system = "openai"`; neither captures OpenRouter's `usage.cost` **(measured)**
- **OpenLLMetry (`opentelemetry-instrumentation-openai==0.63.1`):**
  - Captured `input_tokens`, `output_tokens`, `total_tokens`, and `cache_read` accurately on all 3 calls, **including `ernie_stream_no_include_usage`** (because OpenRouter auto-emits usage on streams) **(measured)**.
  - Detected `gen_ai.provider.name = "openrouter"`, **but stripped the `author/` prefix** from `gen_ai.request.model` and `gen_ai.response.model` (`"baidu/ernie-5.5-flash-preview:free"` → `"ernie-5.5-flash-preview:free"`, `"nvidia/nemotron-3.5-lightning:free"` → `"nemotron-3.5-lightning:free"`) **(measured)**. Combined with Finding 5, the same call now has **three different model strings** across OpenLLMetry (`ernie-5.5-flash-preview:free`), OpenRouter's response (`baidu/ernie-5.5-flash-preview:free`), and `/api/v1/generation` (`baidu/ernie-5.5-flash-preview-20261110:free`), breaking exact-match price lookups and log joins **(inferred)**.
  - Recorded non-standard `gen_ai.usage.reasoning_tokens = 99` on non-streaming (instead of OTel spec `gen_ai.usage.reasoning.output_tokens`, which triggers Langfuse 1.7× double-billing — tracecheck Finding #14) and **completely dropped `reasoning_tokens` on both streaming calls** (`110` dropped on ERNIE stream; `311` dropped on Nemotron stream — live real-provider confirmation of `openllmetry#4660`) **(measured)**.
- **OpenInference (`openinference-instrumentation-openai==0.1.77`):**
  - Recorded **100% accurate token counts across all 3 calls**, including `llm.token_count.completion_details.reasoning` on non-streaming (`105/105`), streaming without `include_usage` (`103/103`), and streaming with `include_usage` (`500/500`), plus `llm.token_count.prompt_details.cache_write = 0` **(measured)**.
  - Preserved the full `author/model:free` string in `llm.model_name`, **but hardcoded `llm.system = "openai"`** despite `base_url="https://openrouter.ai/api/v1"` **(measured)**.
- **Both instrumentors dropped OpenRouter's provider-reported billing fields:** Neither OpenLLMetry nor OpenInference captured `usage.cost`, `usage.cost_details.upstream_inference_*`, or OpenRouter's upstream `provider` field (`Baidu` / `Nvidia`) on the span **(measured)**, forcing downstream backends to re-price OpenRouter traffic from stale local price tables rather than using OpenRouter's authoritative response `cost` **(inferred)**.

### Finding 9: Free-tier operational errors encountered (upstream 429 & mandatory reasoning HTTP 400) **(measured)**
- **Upstream rate limits on Google AI Studio `:free`:** In `raw_liveness.json`, `google/gemma-4-31b-it:free` returned HTTP `429` (`x-openrouter-error-origin: provider`) **(measured)**:
  ```json
  {"error": {"message": "Provider returned error", "code": 429, "metadata": {"raw": "google/gemma-4-31b-it:free is temporarily rate-limited upstream. Please retry shortly, or add your own provider key to use your own limits: https://openrouter.ai/workspaces/default/byok", "provider_name": "Google AI Studio", "is_byok": false, "provider_error_code": "429", "limit_source": "upstream_provider_shared_pool", "remedy_hint": "Retry shortly, add your own provider key to use your own limits (https://openrouter.ai/workspaces/default/byok), or route to another provider with provider routing: https://openrouter.ai/docs/features/provider-routing."}}}
  ```
  This archived upstream `429` error did not consume OpenRouter's daily free-model quota **(measured)**. (`google/gemma-4-26b-a4b-it:free` also returned upstream `Google AI Studio` HTTP `429` three times during an aborted initial run — **unarchived observation**, no raw JSON retained; daily quota remained `0` afterward.)
- **Mandatory reasoning enforcement:** Passing `reasoning: {"enabled": false}` to `liquid/lfm-3-1.7b:free` (`raw_probes.json`, `liquid_cjk_nonstream`) returned HTTP `400` (`x-openrouter-error-origin: client`) **(measured)**:
  ```json
  {"error": {"message": "Reasoning is mandatory for this endpoint and cannot be disabled.", "code": 400, "metadata": {"provider_name": null}}}
  ```

---

## 4. Limits of the Test

1. **Zero-cost (`:free`) models only:** Per protocol, no paid models were invoked and no credits were added. Consequently, non-zero `usage.cost`, `total_cost`, `upstream_inference_cost`, `cache_discount`, and BYOK fee calculations were not exercised — only `$0` consistency and token accounting were verified **(measured)**.
2. **No explicit cache-write pricing or 1h/5m TTL split:** None of the 10 `:free` models available on `2026-12-01` advertised cache-write pricing (`cache_write_tokens` was `0` across all calls); explicit Anthropic/OpenAI cache-write billing could not be tested on `:free`.
3. **Account activity API blocked by key scope:** `GET /api/v1/activity` requires a Management key (`HTTP 403`), so aggregated daily activity rollups could not be reconciled programmatically against per-generation records.
4. **Provider coverage constrained by live `:free` availability:** Google AI Studio `:free` (`google/gemma-4-31b-it:free` archived in `raw_liveness.json`; `google/gemma-4-26b-a4b-it:free` unarchived) returned upstream HTTP `429` during the test window; all completed measurements come from Nvidia, Baidu, Liquid, and Recursive endpoints.
5. **Limited instrumentor matrix:** To stay well under the 30-request / 50-per-day free-tier cap, Phase 2 tested OpenLLMetry (`0.63.1`) and OpenInference (`0.1.77`) on 3 real calls each (6 total) and did not run OpenLIT or OTel contrib `openai-v2` against OpenRouter.
