# Braintrust Cloud — tracecheck Evaluation Report

> **Date:** 2026-12-01  
> **Scope:** Cloud observability test of Braintrust (`https://api.braintrust.dev`) over both OTLP/HTTP trace ingestion (`/otel/v1/traces`) and native Braintrust Python SDK wrappers (`wrap_anthropic`, `wrap_openai`, `setup_genai`), reading back spans, token metrics, and server-side cost calculations via BTQL (`/btql`) and REST (`/v1/project_logs/{project_id}/fetch`).  
> **Ground truth:** Local mock provider APIs (`mock_anthropic.py`, `mock_openai.py`, `mock_gemini.py`); zero real LLM API calls. Credentials loaded in memory only from `~/.tracecheck-secrets/braintrust.env`; no keys, org names/IDs, project IDs, or email addresses were written to disk or stdout.  
> **Epistemic labels:** Every conclusion below is explicitly marked **(measured)** or **(inferred)**.

---

## Free-Tier Limits & Quota Used

### Free-Tier Limits (Starter Plan)
Retrieved directly from <https://www.braintrust.dev/pricing> on `2026-12-01`:

- **Plan:** Starter — **$0 / month** (no credit card required)
- **Processed data:** **1 GB / month** included (on-demand overage: `$4 / GB` beyond 1 GB)
- **Scores:** **10,000 / month** included (overage: `$2.50 / 1,000`)
- **Braintrust credits:** **10 credits / month** included (for built-in AI features/Topics; unused here)
- **Data retention:** **14 days**
- **Limits on entities:** Unlimited users, projects, datasets, playgrounds, and experiments

### Quota Consumed by This Test **(measured)**
Verified directly via `SELECT count(1) AS n_rows, count_distinct(root_span_id) AS n_traces FROM project_logs('<project_id>', shape => 'spans')` on project `tracecheck`:

- **Total traces stored:** **78** (`1` OTLP smoke probe + `54` main OTLP traces across 48 scenarios + `18` main native SDK traces + `5` follow-up traces across 4 probes)
- **Total rows stored in `project_logs`:** **118** (`1` smoke span + `61` main OTLP spans + `11` extra `type="log"` rows expanded from OTel streaming span events + `36` main native SDK spans + `9` follow-up spans)
- **Scores / Braintrust credits used:** **0**
- **Processed data volume:** Total OTLP span attributes sent = `608,861` bytes (~0.58 MiB, **measured** from `InMemorySpanExporter`); including native SDK payloads, follow-up probes, and JSON framing, total processed data is well under **2 MB** (**inferred**), i.e. **< 0.2%** of the 1 GB/month free-tier allowance.

---

## 1. Service, Versions, and Test Configuration

### Cloud Endpoints & Auth **(measured)**
- **OTLP/HTTP trace ingest:** `https://api.braintrust.dev/otel/v1/traces`
  - Headers: `Authorization: Bearer <BRAINTRUST_API_KEY>` and `x-bt-parent: project_name:tracecheck`
  - Verified docs: <https://docs.braintrust.dev/integrations/sdk-integrations/opentelemetry/send-traces-and-logs> and <https://docs.braintrust.dev/integrations/sdk-integrations/opentelemetry/attributes>
  - Sending the first OTLP span with `x-bt-parent: project_name:tracecheck` returned HTTP 200 and auto-created the `tracecheck` project (documented Braintrust OTLP behavior per the send-traces docs above; observed on the initial smoke probe prior to archiving `raw_results.json`, not independently re-verifiable once the project existed — **(inferred / unarchived initial smoke observation)**).
- **Native Python SDK:** `braintrust.init_logger(project="tracecheck", api_key=..., org_name=..., async_flush=False)`
- **Readback APIs tested:**
  - **BTQL:** `POST https://api.braintrust.dev/btql` (`fmt="json"`), querying both `project_logs('<project_id>', shape => 'spans')` (per-span `metrics`, `metadata`, `span_attributes`, `estimated_cost()`, `estimated_cost_breakdown()`) and `project_logs('<project_id>', shape => 'summary')` (per-trace rollup).
  - **REST fetch:** `POST https://api.braintrust.dev/v1/project_logs/{project_id}/fetch` (`limit=5`) returned HTTP 200 with 5 raw event objects **(measured)**.

### Client Environment & Package Versions **(measured)**
All mocks ran locally on the assigned exclusive port range `46050–46099` (`mock_anthropic.py` on `46051`, `mock_openai.py` on `46052`, `mock_gemini.py` on `46053`). No Docker containers were used. Each stack ran in an isolated `uv` virtual environment (Python 3.13.2):

| Stack | Provider SDKs | Instrumentation / SDK Packages | Notes |
|---|---|---|---|
| `openllmetry` | `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1` | `opentelemetry-sdk==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3`, `opentelemetry-instrumentation-{anthropic,openai,google-generativeai}==0.63.1` | Tested with default Anthropic SDK built-in OTel ON, `--anthropic-otel-off` control, and `--outer-span` sibling control |
| `sdk_only` | `anthropic==2.16.0` | `opentelemetry-sdk==1.45.3` (no 3rd-party instrumentor) | Isolates Anthropic SDK built-in OTel span (`com.anthropic.sdk.python`) |
| `openinference` | `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1` | `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7` | — |
| `openlit` | `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1` (forced via `overrides.txt`) | `openlit==1.45.0` (`disable_metrics=True`, `disable_events=True`, `disable_batch=True`) | `openlit 1.45.0` pins `anthropic<1`/`openai<3`; installed with `uv pip install --override overrides.txt` |
| `braintrust` (native SDK) | `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1` | `braintrust==0.54.0` (`wrap_anthropic`, `wrap_openai`, `braintrust.wrappers.google_genai.setup_genai`) | Does not downgrade any provider SDK; each call wrapped in a `type="task"` parent span to inspect both span-level metrics and `summary` rollup |

### Braintrust Model-Registry Prices Used **(measured)**
Derived directly from Braintrust's `estimated_cost_breakdown()` per-component cost ÷ token counts (per 1M tokens):

| Model | Input | Cache Read | Cache Write (5m / default) | Cache Write (1h) | Output | Match vs. Official / `PROTOCOL.md` |
|---|---:|---:|---:|---:|---:|---|
| `claude-sonnet-4-5` | `$3.00` | `$0.30` | `$3.75` (1.25×) | `$6.00` (2.00×) | `$15.00` | Exact match to Anthropic's official `claude-sonnet-4-5` list prices, including two-tier 5m/1h cache write pricing. *(Note: `PROTOCOL.md` lists Sonnet 5.5 at `$2/$10`, while the tracecheck mock runner requests `claude-sonnet-4-5`; truth costs below use `claude-sonnet-4-5` official rates to match Braintrust's registry.)* |
| `gpt-5` | `$1.25` | `$0.125` | — | — | `$10.00` | Exact match to `PROTOCOL.md` |
| `gemini-2.5-pro` | `$1.25` | `$0.125` | — | — | `$10.00` | Exact match to `PROTOCOL.md` |

---

## 2. Scenario × Stack Results

> **Ground truth per call (using Braintrust's verified registry rates above):**
> - **Anthropic (`claude-sonnet-4-5`):**
>   - `cache_write`: `37 fresh + 1900 cw_5m = 1937 in`, `111 out` → **`$0.008901`**
>   - `cache_read` / streaming: `41 fresh + 1900 cr + 13 cw_5m = 1954 in`, `123 out` → **`$0.002587`** (`$0.00258675`)
>   - `thinking`: `29 in`, `800 out` (`650` thinking) → **`$0.012087`**
>   - `cache_write_1h`: `37 fresh + 1900 cw_1h = 1937 in`, `111 out` → **`$0.013176`**
>   - `cache_write_mixed`: `37 fresh + 400 cw_5m + 1500 cw_1h = 1937 in`, `111 out` → **`$0.012276`**
> - **OpenAI (`gpt-5`):**
>   - `cached`: `86 fresh + 1920 cr = 2006 in`, `300 out` → **`$0.003348`** (`$0.0033475`)
>   - `reasoning`: `120 in`, `900 out` (`640` reasoning) → **`$0.009150`**
> - **Gemini (`gemini-2.5-pro`):**
>   - `cached`: `86 fresh + 1920 cr = 2006 in`, `300 out` → **`$0.003348`** (`$0.0033475`)
>   - `thinking`: `120 in`, `900 out` (`640` thoughts + `260` candidates) → **`$0.009150`**
>
> **Column key:** `BT rows (LLM)` = total rows returned by `shape => 'spans'` (count of `type="llm"` spans). Token fields show Braintrust `metrics`: `in` (`prompt_tokens`), `cr` (`prompt_cached_tokens`), `cw` (`prompt_cache_creation_tokens`), `5m/1h` (`prompt_cache_creation_{5m,1h}_tokens`), `out` (`completion_tokens`), `reas` (`completion_reasoning_tokens` unless marked `raw_reas` for `metrics.reasoning_tokens`). On all 66 main runs and 4 follow-up runs, `metrics.estimated_cost`, `estimated_cost()`, and `shape => 'summary'` `estimated_cost()` agreed to floating-point precision **(measured)**.

### 2.1 Anthropic (`claude-sonnet-4-5`)

| Scenario | Stack | Sent / BT rows (LLM) | Stored Token Metrics (`in / cr / cw / 5m+1h / out / reas`) | BT Cost | Truth Cost | Ratio | Verdict |
|---|---|---:|---|---:|---:|---:|---|
| `create/cache_write` | `openllmetry` (default) | 2 / 2 (2) | SDK: `1937/0/—/—/111/—`; OLLM: `1937/0/1900/—/111/—` | `$0.016377` | `$0.008901` | **1.8399×** | FAIL — 2× duplicate spans (SDK `0.8399×` + OLLM `1.0000×`) |
| `create/cache_read` | `openllmetry` (default) | 2 / 2 (2) | SDK: `1954/1900/—/—/123/—`; OLLM: `1954/1900/13/—/123/—` | `$0.005164` | `$0.002587` | **1.9962×** | FAIL — 2× duplicate spans (SDK misses `cw=13`) |
| `create/cache_read` (`--outer-span`) | `openllmetry` (default) | 3 / 3 (2) | Same 2 LLM spans as sibling children under 1 task root; `summary` `llm_calls=2` | `$0.005164` | `$0.002587` | **1.9962×** | FAIL — sibling LLM spans not deduplicated in `summary` |
| `create_stream/cumulative` | `openllmetry` (default) | 2 / 2 (2) | SDK: `1954/1900/—/—/123/—`; OLLM: `1954/1900/13/—/124/—` | `$0.005179` | `$0.002587` | **2.0020×** | FAIL — 2× duplicate + OLLM streaming `+1` out (README #2) |
| `create/thinking` | `openllmetry` (default) | 2 / 2 (2) | SDK: `29/0/—/—/800/650`; OLLM: `29/0/0/—/800/—` | `$0.024174` | `$0.012087` | **2.0000×** | FAIL — 2× duplicate (neither double-bills reasoning) |
| `create/cache_write_1h` | `openllmetry` (default) | 2 / 2 (2) | SDK: `1937/0/—/—/111/—`; OLLM: `1937/0/1900/—/111/—` | `$0.016377` | `$0.013176` | **1.2429×** | FAIL — 2× duplicate mixed with uncached (`0.5674×`) + 5m (`0.6755×`) |
| `create/cache_write_mixed` | `openllmetry` (default) | 2 / 2 (2) | SDK: `1937/0/—/—/111/—`; OLLM: `1937/0/1900/—/111/—` | `$0.016377` | `$0.012276` | **1.3341×** | FAIL — 2× duplicate mixed with uncached + 5m |
| `create/cache_write` | `openllmetry` (SDK OTel off) | 1 / 1 (1) | `1937 / 0 / 1900 / — / 111 / —` | `$0.008901` | `$0.008901` | **1.0000×** | PASS — exact (maps non-spec `cache_creation`) |
| `create/cache_read` | `openllmetry` (SDK OTel off) | 1 / 1 (1) | `1954 / 1900 / 13 / — / 123 / —` | `$0.002587` | `$0.002587` | **1.0000×** | PASS — exact |
| `create_stream/cumulative` | `openllmetry` (SDK OTel off) | 1 / 1 (1) | `1954 / 1900 / 13 / — / 124 / —` | `$0.002602` | `$0.002587` | **1.0058×** | WARN — OLLM `+1` output token bug (README #2) |
| `create/thinking` | `openllmetry` (SDK OTel off) | 1 / 1 (1) | `29 / 0 / 0 / — / 800 / —` | `$0.012087` | `$0.012087` | **1.0000×** | WARN — cost exact, no reasoning count (OLLM, README #4) |
| `create/cache_write_1h` | `openllmetry` (SDK OTel off) | 1 / 1 (1) | `1937 / 0 / 1900 / — / 111 / —` | `$0.008901` | `$0.013176` | **0.6755×** | FAIL — 1h write billed at 5m rate (−32.45%; OLLM drops TTL) |
| `create/cache_write` | `sdk_only` (Anthropic OTel) | 1 / 1 (1) | `1937 / 0 / — / — / 111 / —` | `$0.007476` | `$0.008901` | **0.8399×** | FAIL — Braintrust OTLP ignores spec `cache_write.input_tokens` (−16.01%) |
| `create/cache_read` | `sdk_only` (Anthropic OTel) | 1 / 1 (1) | `1954 / 1900 / — / — / 123 / —` | `$0.002577` | `$0.002587` | **0.9962×** | FAIL — ignores spec `cache_write.input_tokens=13` |
| `create/thinking` | `sdk_only` (Anthropic OTel) | 1 / 1 (1) | `29 / 0 / — / — / 800 / 650` | `$0.012087` | `$0.012087` | **1.0000×** | PASS — maps `gen_ai.usage.reasoning.output_tokens` to `completion_reasoning_tokens` |
| `create/cache_write_1h` | `sdk_only` (Anthropic OTel) | 1 / 1 (1) | `1937 / 0 / — / — / 111 / —` | `$0.007476` | `$0.013176` | **0.5674×** | FAIL — ignores both `cache_write` & SDK private 1h attrs (−43.26%) |
| `create/cache_write_mixed` | `sdk_only` (Anthropic OTel) | 1 / 1 (1) | `1937 / 0 / — / — / 111 / —` | `$0.007476` | `$0.012276` | **0.6090×** | FAIL — ignores both `cache_write` & SDK private TTL attrs (−39.10%) |
| `create/cache_write` | `openinference` | 1 / 1 (1) | `1937 / — / 1900 / — / 111 / —` | `$0.008901` | `$0.008901` | **1.0000×** | PASS — exact |
| `create/cache_read` | `openinference` | 1 / 1 (1) | `1954 / 1900 / 13 / — / 123 / —` | `$0.002587` | `$0.002587` | **1.0000×** | PASS — exact |
| `create_stream/cumulative` | `openinference` | 1 / 1 (1) | `1954 / 1900 / 13 / — / 123 / —` | `$0.002587` | `$0.002587` | **1.0000×** | PASS — exact |
| `create/thinking` | `openinference` | 1 / 1 (1) | `29 / — / — / — / 800 / 650` | `$0.012087` | `$0.012087` | **1.0000×** | PASS — exact (incl. `completion_reasoning_tokens=650`) |
| `create/cache_write_1h` | `openinference` | 1 / 1 (1) | `1937 / — / 1900 / — / 111 / —` | `$0.008901` | `$0.013176` | **0.6755×** | FAIL — 1h billed at 5m rate (−32.45%; OpenInference has no TTL field) |
| `create/cache_write_mixed` | `openinference` | 1 / 1 (1) | `1937 / — / 1900 / — / 111 / —` | `$0.008901` | `$0.012276` | **0.7251×** | FAIL — mixed 5m+1h billed at 5m rate (−27.49%) |
| `create/cache_write` | `openlit` (default) | 2 / 2 (2) | OLIT (parent): `37/0/1900/—/111/—` (`$0.008790`); SDK (child): `1937/0/—/—/111/—` (`$0.007476`) | `$0.016266` | `$0.008901` | **1.8274×** | FAIL — nested LLM-under-LLM not deduped + OLIT exclusive input clamped |
| `create/cache_read` | `openlit` (default) | 2 / 2 (2) | OLIT: `41/1900/13/—/123/—` (`$0.002464`); SDK: `1954/1900/—/—/123/—` (`$0.002577`) | `$0.005041` | `$0.002587` | **1.9487×** | FAIL — nested duplicate + OLIT fresh input clamped to 0 |
| `create_stream/cumulative` | `openlit` (default) | 2 / 2 (2) | Same as `cache_read` | `$0.005041` | `$0.002587` | **1.9487×** | FAIL — same as above |
| `create/thinking` | `openlit` (default) | 2 / 2 (2) | OLIT: `29/0/0/—/800/—`; SDK: `29/0/—/—/800/650` | `$0.024174` | `$0.012087` | **2.0000×** | FAIL — nested LLM-under-LLM duplicate billed 2× |
| `create/cache_write_1h` | `openlit` (default) | 2 / 2 (2) | OLIT: `37/0/1900/—/111/—`; SDK: `1937/0/—/—/111/—` | `$0.016266` | `$0.013176` | **1.2345×** | FAIL — nested duplicate + OLIT clamp + SDK ignores `cache_write`/1h |
| `create/cache_read` | `openlit` (SDK OTel off) | 1 / 1 (1) | `41 / 1900 / 13 / — / 123 / —` (`tokens=164`, `cost=$0.002587`, `estimated_cost=$0.002464`) | `$0.002464` | `$0.002587` | **0.9524×** | FAIL — OLIT exclusive `input_tokens` (README #18) clamps fresh input to 0 (−4.76%) |
| `create/cache_write` | **Native `wrap_anthropic`** | 2 / 2 (1) | `1937 / 0 / 1900 / — / 111 / —` | `$0.008901` | `$0.008901` | **1.0000×** | PASS — exact |
| `create/cache_read` | **Native `wrap_anthropic`** | 2 / 2 (1) | `1954 / 1900 / 13 / — / 123 / —` | `$0.002587` | `$0.002587` | **1.0000×** | PASS — exact |
| `create_stream/cumulative` | **Native `wrap_anthropic`** | 2 / 2 (1) | `1954 / 1900 / 13 / — / 123 / —` | `$0.002587` | `$0.002587` | **1.0000×** | PASS — exact (no `+1` placeholder bug) |
| `create_stream/output_only` | **Native `wrap_anthropic`** | 2 / 2 (1) | `1954 / 1900 / 13 / — / 123 / —` | `$0.002587` | `$0.002587` | **1.0000×** | PASS — exact |
| `stream_ctx/cache_read` | **Native `wrap_anthropic`** | 2 / 2 (1) | `1954 / 1900 / 13 / — / 123 / —` | `$0.002587` | `$0.002587` | **1.0000×** | PASS — exact (`messages.stream()` context manager) |
| `create/thinking` | **Native `wrap_anthropic`** | 2 / 2 (1) | `29 / 0 / 0 / — / 800 / 650` | `$0.012087` | `$0.012087` | **1.0000×** | PASS — exact (`completion_reasoning_tokens=650`) |
| `create/cache_write_1h` | **Native `wrap_anthropic`** | 2 / 2 (1) | `1937 / 0 / — / 0+1900 / 111 / —` | `$0.013176` | `$0.013176` | **1.0000×** | **PASS — exact 1h TTL billing (`$6.00/M`)** |
| `create/cache_write_mixed` | **Native `wrap_anthropic`** | 2 / 2 (1) | `1937 / 0 / — / 400+1500 / 111 / —` | `$0.012276` | `$0.012276` | **1.0000×** | **PASS — exact mixed 5m+1h TTL billing** |
| `create_stream/cache_write_1h` *(follow-up)* | **Native `wrap_anthropic`** | 2 / 2 (1) | `1937 / 0 / — / 0+1900 / 111 / —` | `$0.013176` | `$0.013176` | **1.0000×** | **PASS — preserves `message_start` 1h TTL across `message_delta`** |
| `create_stream/cache_write_mixed` *(follow-up)* | **Native `wrap_anthropic`** | 2 / 2 (1) | `1937 / 0 / — / 400+1500 / 111 / —` | `$0.012276` | `$0.012276` | **1.0000×** | **PASS — preserves mixed 5m+1h TTL on streaming** |
| `create_stream/thinking` *(follow-up)* | **Native `wrap_anthropic`** | 2 / 2 (1) | `29 / 0 / 0 / — / 800 / 650` | `$0.012087` | `$0.012087` | **1.0000×** | **PASS — captures `completion_reasoning_tokens=650` on streaming** |
| `create/cache_read` + active OTLP *(follow-up)* | **Native `wrap_anthropic` + OTLP** | 3 / 3 (2) | Native child: `$0.002587`; SDK OTel root: `$0.002577` | `$0.005164` | `$0.002587` | **1.9962×** | FAIL — `wrap_anthropic` does not suppress Anthropic SDK built-in OTel |

### 2.2 OpenAI (`gpt-5`)

| Scenario | Stack | Sent / BT rows (LLM) | Stored Token Metrics (`in / cr / out / reas`) | BT Cost | Truth Cost | Ratio | Verdict |
|---|---|---:|---|---:|---:|---:|---|
| `chat/cached` | `openllmetry` | 1 / 1 (1) | `2006 / 1920 / 300 / —` | `$0.003348` | `$0.003348` | **1.0000×** | PASS — exact inclusive-cache subtraction (`86` uncached + `1920` cached) |
| `chat/reasoning` | `openllmetry` | 1 / 1 (1) | `120 / 0 / 900 / raw_reas=640` | `$0.009150` | `$0.009150` | **1.0000×** | PASS (cost) / WARN (schema) — cost exact (no Langfuse README #14 double-bill), but stored as `metrics.reasoning_tokens` rather than `metrics.completion_reasoning_tokens` |
| `chat_stream_no_usage/cached` | `openllmetry` | 1 / **5** (1) | `None / None / None / None` (+4 chunk log rows) | `$0.000000` | `$0.003348` | **0.0000×** | WARN — API omits usage (README #13); 4 `gen_ai.content.completion.chunk` events stored as separate `type="log"` rows |
| `chat_stream_usage/cached` | `openllmetry` | 1 / **6** (1) | `2006 / 1920 / 300 / —` (+5 chunk log rows) | `$0.003348` | `$0.003348` | **1.0000×** | PASS (cost) / WARN (row bloat) — 5 chunk events stored as extra `log` rows |
| `responses/reasoning` | `openllmetry` | 1 / 1 (1) | `120 / 0 / 900 / raw_reas=640` | `$0.009150` | `$0.009150` | **1.0000×** | PASS (cost) / WARN (schema) — `metrics.reasoning_tokens=640`; `completion_reasoning_tokens` unset on span (`0` in `summary`) |
| `chat/cached` | `openinference` | 1 / 1 (1) | `2006 / 1920 / 300 / 0` | `$0.003348` | `$0.003348` | **1.0000×** | PASS — exact |
| `chat/reasoning` | `openinference` | 1 / 1 (1) | `120 / 0 / 900 / 640` | `$0.009150` | `$0.009150` | **1.0000×** | PASS — exact (`completion_reasoning_tokens=640`) |
| `chat_stream_no_usage/cached` | `openinference` | 1 / **2** (1) | `None / None / None / None` (+1 `First Token Stream Event` log row) | `$0.000000` | `$0.003348` | **0.0000×** | WARN — no usage (README #13); 1 extra `log` row |
| `chat_stream_usage/cached` | `openinference` | 1 / **2** (1) | `2006 / 1920 / 300 / 0` (+1 `First Token Stream Event` log row) | `$0.003348` | `$0.003348` | **1.0000×** | PASS — exact |
| `responses/reasoning` | `openinference` | 1 / 1 (1) | `120 / 0 / 900 / 640` | `$0.009150` | `$0.009150` | **1.0000×** | PASS — exact |
| `chat/cached` | `openlit` | 1 / 1 (1) | `2006 / 1920 / 300 / —` | `$0.003348` | `$0.003348` | **1.0000×** | PASS — exact |
| `chat/reasoning` | `openlit` | 1 / 1 (1) | `120 / 0 / 900 / —` | `$0.009150` | `$0.009150` | **1.0000×** | WARN — cost exact, OpenLIT omits reasoning count |
| `chat_stream_no_usage/cached` | `openlit` | 1 / 1 (1) | `4359 / — / 5 / —` | `$0.005499` | `$0.003348` | **1.6426×** | FAIL — OpenLIT fabricates chars÷2 usage (README #19); Braintrust bills it as real |
| `chat/cached` | **Native `wrap_openai`** | 2 / 2 (1) | `2006 / 1920 / 300 / 0` | `$0.003348` | `$0.003348` | **1.0000×** | PASS — exact |
| `chat/reasoning` | **Native `wrap_openai`** | 2 / 2 (1) | `120 / 0 / 900 / 640` | `$0.009150` | `$0.009150` | **1.0000×** | PASS — exact |
| `chat_stream_usage/cached` | **Native `wrap_openai`** | 2 / 2 (1) | `2006 / 1920 / 300 / 0` | `$0.003348` | `$0.003348` | **1.0000×** | PASS — exact |
| `chat_stream_no_usage/cached` | **Native `wrap_openai`** | 2 / 2 (1) | `None / None / None / None` | `$0.000000` | `$0.003348` | **0.0000×** | WARN — cleanly records `null` usage/cost when API omits usage (no fake estimation, does not inject `include_usage`) |
| `responses/cached` | **Native `wrap_openai`** | 2 / 2 (1) | `2006 / 1920 / 300 / 0` | `$0.003348` | `$0.003348` | **1.0000×** | PASS — exact |
| `responses/reasoning` | **Native `wrap_openai`** | 2 / 2 (1) | `120 / 0 / 900 / 640` | `$0.009150` | `$0.009150` | **1.0000×** | PASS — exact |
| `responses_stream/reasoning` | **Native `wrap_openai`** | 2 / 2 (1) | `120 / 0 / 900 / 640` | `$0.009150` | `$0.009150` | **1.0000×** | PASS — exact |

### 2.3 Gemini (`gemini-2.5-pro`)

| Scenario | Stack | Sent / BT rows (LLM) | Stored Token Metrics (`in / cr / out / reas`) | BT Cost | Truth Cost | Ratio | Verdict |
|---|---|---:|---|---:|---:|---:|---|
| `generate/thinking` | `openinference` | 1 / 1 (1) | `120 / — / 900 / 640` | `$0.009150` | `$0.009150` | **1.0000×** | PASS — exact (`completion_tokens=900`, `completion_reasoning_tokens=640`) |
| `generate/cached` | `openinference` | 1 / 1 (1) | `2006 / 1920 / 300 / —` | `$0.003348` | `$0.003348` | **1.0000×** | PASS — exact |
| `generate/thinking` | `openllmetry` | 1 / 1 (1) | `120 / — / 900 / raw_reas=640` | `$0.009150` | `$0.009150` | **1.0000×** | PASS (cost) / WARN (schema) — `metrics.reasoning_tokens=640`; `completion_reasoning_tokens` unset on span (`0` in `summary`) |
| `generate/cached` | `openllmetry` | 1 / 1 (1) | `2006 / 1920 / 300 / —` | `$0.003348` | `$0.003348` | **1.0000×** | PASS — exact |
| `generate/thinking` | `openlit` | 1 / 1 (1) | `120 / 0 / 260 / —` | `$0.002750` | `$0.009150` | **0.3005×** | FAIL — OpenLIT drops `thoughtsTokenCount=640` (README #25), underbilling −69.95% |
| `generate/cached` | `openlit` | 1 / 1 (1) | `2006 / 1920 / 300 / —` | `$0.003348` | `$0.003348` | **1.0000×** | PASS — exact |
| `generate/cached` | **Native `setup_genai`** | 2 / 2 (1) | `2006 / 1920 / 300 / —` | `$0.003348` | `$0.003348` | **1.0000×** | PASS — exact |
| `generate/thinking` | **Native `setup_genai`** | 2 / 2 (1) | `120 / — / 900 / 640` | `$0.009150` | `$0.009150` | **1.0000×** | PASS — exact (`completion_tokens=900`, `completion_reasoning_tokens=640`) |
| `generate_stream/thinking` | **Native `setup_genai`** | 2 / 2 (1) | `120 / — / 900 / 640` | `$0.009150` | `$0.009150` | **1.0000×** | PASS — exact on streaming (cumulative chunks handled properly) |

---

## 3. Findings

1. **Reverse spec-compatibility split on OTLP Anthropic cache writes: Braintrust recognizes OpenLLMetry's non-standard `gen_ai.usage.cache_creation.input_tokens` but ignores the OTel GenAI spec's `gen_ai.usage.cache_write.input_tokens` and the Anthropic SDK's private TTL attributes (measured).**
   - On pure Anthropic SDK 2.16.0 built-in OTel spans (`sdk_only`), the span carries `gen_ai.usage.cache_write.input_tokens=1900` (and for 1h/mixed, `anthropic.usage.cache_creation.ephemeral_{5m,1h}_input_tokens`). Braintrust's OTLP receiver preserves those attributes verbatim in `metadata`, but maps **none** of them into `metrics.prompt_cache_creation_tokens`, `prompt_cache_creation_5m_tokens`, or `prompt_cache_creation_1h_tokens`.
   - As a result, all 1,937 input tokens are billed at the uncached base rate (`$3.00/M`) instead of 5m (`$3.75/M`) or 1h (`$6.00/M`):
     - `create/cache_write`: **`$0.007476`** vs. `$0.008901` (**`0.8399×`**, −16.01%)
     - `create/cache_write_1h`: **`$0.007476`** vs. `$0.013176` (**`0.5674×`**, −43.26%)
     - `create/cache_write_mixed`: **`$0.007476`** vs. `$0.012276` (**`0.6090×`**, −39.10%)
   - In contrast, Braintrust's OTLP mapper explicitly documents and maps `gen_ai.usage.cache_creation.input_tokens` (OpenLLMetry / OpenLIT) and `llm.token_count.prompt_details.cache_write` (OpenInference) into `metrics.prompt_cache_creation_tokens`, pricing 5m cache writes at exactly `1.0000×` (`$0.008901`). This places Braintrust alongside OpenObserve 1.2 and Opik 2.3 (README #24) on the reverse-compat split.

2. **Native Braintrust Python SDK (`braintrust==0.54.0`) achieves `1.0000×` accuracy across all 20 usage-bearing scenarios across Anthropic (`wrap_anthropic`), OpenAI (`wrap_openai`), and Gemini (`setup_genai`) — including 1-hour and mixed Anthropic cache writes on both non-streaming and streaming calls (measured).**
   - `wrap_anthropic` populates `metrics.prompt_cache_creation_5m_tokens` and `metrics.prompt_cache_creation_1h_tokens` directly from Anthropic's `usage.cache_creation` object, and preserves those `message_start` TTL counters across `message_delta` during SSE streaming (`$0.013176` = `1.0000×` for 1h, `$0.012276` = `1.0000×` for mixed 400+1500, both non-streaming and streaming). On this TTL-split path, `wrap_anthropic` leaves `metrics.prompt_cache_creation_tokens` unset (`0` in `summary`) **(measured)**, whereas OTLP writes only `metrics.prompt_cache_creation_tokens`; dashboards or BTQL queries summing only `metrics.prompt_cache_creation_tokens` will miss native SDK TTL-split cache writes **(inferred from measured metric keys)**.
   - `wrap_anthropic` also avoids OpenLLMetry's streaming `+1` placeholder output bug (README #2), handles both `cumulative` and `output_only` SSE styles and `messages.stream()`, and records `completion_reasoning_tokens=650` on both non-streaming and streaming thinking calls.
   - `wrap_openai` handles Chat Completions (sync, streaming with `include_usage`) and Responses API (sync and streaming) with exact inclusive cache/reasoning semantics (`1.0000×`), and cleanly leaves usage `null` / `$0` on streams without `include_usage` (no hallucinated token estimates).
   - `setup_genai` correctly adds Gemini `thoughtsTokenCount` into `completion_tokens=900` while recording `completion_reasoning_tokens=640`, on both `generate_content` and `generate_content_stream` (`1.0000×`).
   - Unlike OpenLIT (`anthropic<1`, `openai<3`, README #17 — also observed during §1 venv setup) or Grafana `agento11y` (README #37, pinning `anthropic<2`, `openai<3`), `braintrust==0.54.0` installs cleanly alongside current major SDK versions (`anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1`) **(measured for Braintrust and OpenLIT here; Grafana `agento11y` cited from README #37)**.

3. **Duplicate LLM spans are never deduplicated in Braintrust — across dual-root, sibling, nested parent-child, and mixed native-SDK + OTLP topologies — billing both spans (~2× single-span cost, or `1.23×–2.00×` of ground truth across tested scenarios) (measured).**
   - **Dual-root** (`openllmetry` default without outer span): Anthropic SDK 2.16.0's built-in OTel span and OpenLLMetry's span land as 2 separate traces, summing to **`1.2429×–2.0020×`** of ground truth (`1.8399×–2.0020×` on 5m-cache/thinking scenarios such as `$0.016377` on `cache_write` and `$0.024174` on `thinking`, and `1.2429×` / `1.3341×` on `cache_write_1h` / `cache_write_mixed` where OTLP 1h underbilling partially offsets the 2× span duplication).
   - **Sibling children in one trace** (`anth-ollm-cr-outer`): Both LLM spans sit under one `task` root; `shape => 'summary'` sums them both (`llm_calls=2`, `prompt_tokens=3908`, `completion_tokens=246`, `estimated_cost=$0.00516375` = **`1.9962×`**).
   - **Nested parent–child LLM spans in one trace** (`openlit` default): `chat claude-sonnet-4-5` is the parent of `anthropic.messages.create` in a single trace; `shape => 'summary'` still sums both (`llm_calls=2`, **`1.2345×–2.0000×`** of ground truth: `1.8274×–2.0000×` on 5m-cache/thinking scenarios and `1.2345×` on `cache_write_1h` where OTLP 1h underbilling and OpenLIT's fresh-input clamp partially offset the 2× duplication).
   - **Mixed `wrap_anthropic` + active OTLP exporter** (`mixed_otel_wrap` follow-up): `wrap_anthropic` does **not** disable Anthropic SDK's built-in OTel tracing. If an application exports OTel spans to Braintrust while also using `wrap_anthropic`, every Anthropic call produces both a native child span (`$0.002587`) and a separate OTel root span (`$0.002577`), billing **`1.9962×`** **(measured)**. Setting `ANTHROPIC_OPEN_TELEMETRY=false` should suppress the duplicate SDK OTel span in this mixed setup as well **(inferred from the `openllmetry`/`openlit` SDK-OTel-off controls; not separately probed with `wrap_anthropic` + OTLP)**.

4. **OTLP 1-hour Anthropic cache writes are always underbilled on OTLP ingestion (`0.5674×` on Anthropic SDK OTel, `0.6755×` on OpenLLMetry/OpenInference) even though Braintrust's pricing engine supports two-tier 5m/1h pricing (measured).**
   - Braintrust's pricing engine (`estimated_cost_breakdown()`) natively models `promptCacheCreation5mTokensCost` (`$3.75/M`) and `promptCacheCreation1hTokensCost` (`$6.00/M`), as verified via `wrap_anthropic`.
   - Over OTLP, however, OpenInference and OpenLLMetry emit only an untyped cache-write total (so Braintrust falls back to the 5m tier, billing `$0.008901` vs. `$0.013176` = **`0.6755×`**, −32.45%), while Anthropic SDK's own OTel span carries `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900` which Braintrust's OTLP mapper ignores completely (**`0.5674×`**, −43.26%).

5. **OpenInference over OTLP is first-class and accurate on Braintrust (measured).**
   - Unlike Laminar, Opik, OpenLIT Platform, and Grafana Agent Observability (README #29 / README #36), Braintrust's OTLP receiver natively maps `openinference.span.kind`, `llm.model_name`, `llm.token_count.*`, `llm.token_count.prompt_details.{cache_read,cache_write}`, and `llm.token_count.completion_details.reasoning`.
   - Every OpenInference scenario across Anthropic, OpenAI, and Gemini scored **`1.0000×`** except the universal OTel/OpenInference 1h-TTL gap (`0.6755×` / `0.7251×`, README #8) and OpenAI streaming without `include_usage` (`0.0000×`, README #13).

6. **OpenLLMetry's non-standard `gen_ai.usage.reasoning_tokens` is NOT double-billed (unlike Langfuse, README #14), but splits reasoning metrics across two incompatible metric names (measured).**
   - On `oai-ollm-reas`, `oai-ollm-respreas`, and `gem-ollm-think`, OpenLLMetry sends `gen_ai.usage.reasoning_tokens=640`. Braintrust stores it as `metrics.reasoning_tokens=640` and leaves `metrics.completion_reasoning_tokens` unset (`0` in `summary`), while billing `completion_tokens=900` accurately at `$0.009150` (`1.0000×`).
   - By contrast, Anthropic SDK OTel (`gen_ai.usage.reasoning.output_tokens`), OpenInference (`llm.token_count.completion_details.reasoning`), and all native Braintrust wrappers write `metrics.completion_reasoning_tokens`. Dashboards or BTQL queries summing only `metrics.completion_reasoning_tokens` will silently miss OpenLLMetry OpenAI/Gemini reasoning tokens **(inferred from measured metric keys)**.

7. **OpenLIT's exclusive Anthropic `input_tokens` bug (README #18) causes Braintrust to clamp uncached input to 0, creating a divergence between `metrics.estimated_cost` and `metrics.cost` (measured).**
   - On `anth-olit-nootel-cr`, OpenLIT sends `gen_ai.usage.input_tokens=41` (excluding cache), `cache_read=1900`, `cache_creation=13`, `output=123`, and `gen_ai.usage.cost=0.00258675`.
   - Braintrust maps `gen_ai.usage.cost` to `metrics.cost=0.00258675` (exact), but its own `estimated_cost()` treats `prompt_tokens=41` as inclusive and computes `promptUncachedTokens = max(0, 41 - 1900 - 13) = 0`, producing `metrics.estimated_cost=$0.00246375` (**`0.9524×`**, −4.76%) and `metrics.tokens=164` instead of `2077`. Similarly, `anth-olit-cw` clamps `37` fresh tokens to `0` (`$0.008790` vs. `$0.008901`, `0.9875×`).
   - OpenLIT's fabricated OpenAI stream usage (README #19, `4359` in / `5` out → `$0.005499`, `1.6426×`) and dropped Gemini `thoughtsTokenCount` (README #25, `260` out → `$0.002750`, `0.3005×`) also pass straight into Braintrust's billing with no warning.

8. **OTel streaming span events are materialized as separate `type="log"` rows in `project_logs` (measured).**
   - Per Braintrust's OpenTelemetry documentation (<https://docs.braintrust.dev/integrations/sdk-integrations/opentelemetry/send-traces-and-logs>), storing OpenTelemetry span events as separate log rows is documented intentional behavior ("OpenTelemetry span events ... are also stored as separate log rows"), not an ingestion bug.
   - OpenLLMetry's OpenAI streaming emits a `gen_ai.content.completion.chunk` OTel span event on every SSE chunk (`4` chunks on `oai-ollm-nousg` → **5 rows** stored for 1 span; `5` chunks on `oai-ollm-strusg` → **6 rows** stored for 1 span). OpenInference emits a `First Token Stream Event` → **2 rows** stored for 1 span.
   - These extra rows carry `span_attributes.type="log"`, `is_root=true`, empty `metrics`, and `est_cost=null`, so they do **not** distort `llm_calls`, token sums, or cost in `summary` **(measured)**. However, on real multi-hundred-token OpenAI streams under OpenLLMetry, they would amplify stored row counts and processed-data volume linearly with chunk count **(inferred)**.

---

## 4. Limits of the Test

1. **No large-payload or OTLP/gRPC stress tests:** Per `CLOUD_PROTOCOL.md`, section 4 (`payload/text_8m`, `10 × 250 KiB` batches) was omitted to stay well within cloud free-tier quota; Braintrust's OTLP payload size limits, attribute truncation limits, and rate limits were not tested.
2. **Mock APIs, not live providers:** All calls hit local mock servers returning deterministic ground-truth usage; live provider edge cases (e.g., Anthropic server-side tool use, multi-modal audio/image tokens, or `>200k` context tier pricing on Gemini/Claude) were not exercised.
3. **Model selection:** Following tracecheck's mock scripts, Anthropic runs used `claude-sonnet-4-5` (official `$3/$15`, 5m `$3.75`, 1h `$6.00`) rather than `PROTOCOL.md`'s Sonnet 5.5 (`$2/$10`). Braintrust's registry matched `claude-sonnet-4-5`, `gpt-5`, and `gemini-2.5-pro` exactly.
4. **API/BTQL readback only:** Spans, metrics, and costs were read back via `/btql` (`shape => 'spans'` and `shape => 'summary'`) and spot-checked via `/v1/project_logs/{project_id}/fetch`; the Braintrust web UI charts were not visually inspected (though Braintrust docs state UI cost displays use `estimated_cost()` / `summary`).
5. **No LangChain/LangGraph or `braintrust.auto_instrument()` matrix:** Framework-level duplication and `auto_instrument()` vs. manual `wrap_*` were not separately benchmarked.

---

## 5. Re-Running This Test

All scripts live in `industry/braintrust/` and read `~/.tracecheck-secrets/braintrust.env` (`BRAINTRUST_API_KEY`, `BRAINTRUST_ORG`) in memory only:

- `bt_common.py` — credential loader, OTLP/REST/BTQL helpers, and JSON sanitizer
- `overrides.txt` — SDK version overrides for the OpenLIT venv
- `run_otlp_one.py` — single-scenario OTLP/HTTP runner (`openllmetry`, `openinference`, `openlit`, `sdk_only`)
- `run_native_one.py` — single-scenario native Braintrust SDK runner (`wrap_anthropic`, `wrap_openai`, `setup_genai`)
- `test_braintrust.py` — orchestrator for the 48 OTLP + 18 native SDK scenarios and BTQL/REST readback (`raw_sent.json`, `raw_results.json`)
- `test_followup.py` — 4 follow-up probes for `wrap_anthropic` streaming (1h/mixed cache write, thinking) and mixed `wrap_anthropic` + OTLP (`raw_followup.json`)
- `analyze.py` — ground-truth comparator (`python3 industry/braintrust/analyze.py --compact`)

```bash
# 1. Create isolated uv venvs under /tmp/ind-braintrust-*-venv (see Section 1 package list)
# 2. Run main matrix + readback:
python3 industry/braintrust/test_braintrust.py
# 3. Run follow-up probes:
python3 industry/braintrust/test_followup.py
# 4. Print ground-truth comparison table:
python3 industry/braintrust/analyze.py --compact
```
