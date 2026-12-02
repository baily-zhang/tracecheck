# LangSmith Cloud — tracecheck Evaluation Report

> **Test date:** 2026-12-01  
> **Scope:** LangSmith Cloud OTLP/HTTP trace ingestion (`/otel/v1/traces`) across OpenLLMetry, OpenInference, and Anthropic SDK built-in tracing, plus LangSmith native Python SDK wrappers (`wrap_anthropic`, `wrap_openai`, `wrap_gemini`), read back via the `langsmith` Client API (`project_name="tracecheck"`).  
> **Method:** Local mock providers (`mock_anthropic.py`, `mock_openai.py`, `mock_gemini.py`) on ports `46011–46013`; zero real LLM API calls; zero account/billing changes; credentials loaded in memory only from `~/.tracecheck-secrets/langsmith.env`. Every conclusion is labeled **(measured)** or **(inferred)**.

---

## Free-Tier Limits & Quota Used

- **Free-tier limits** (checked 2026-12-01 from LangSmith official pricing and billing docs):
  - **Source URLs:** <https://www.langchain.com/pricing> and <https://docs.langchain.com/langsmith/billing>
  - **Plan:** Developer (`$0 / seat / month`, 1 seat, community support).
  - **Included trace quota:** **5,000 base traces / month** included free; 14-day retention for base traces (180-day retention for upgraded extended traces).
  - **Cap behavior:** Per <https://docs.langchain.com/langsmith/billing>, *"Personal organizations are limited to 5,000 free traces per month until a credit card is added."* (Pay-as-you-go applies after adding a card.)
- **Quota used by this test (measured):**
  - Main suite ([test_langsmith.py](test_langsmith.py)): 40 scenarios → **45 runs / 45 distinct traces** stored (23 OTLP scenarios producing 28 root spans/traces due to 5 dual-span OpenLLMetry Anthropic calls + 17 native SDK wrapper calls).
  - Targeted follow-up probes ([test_followup.py](test_followup.py)): **3 runs / 3 distinct traces** stored (`wrap_anthropic` `messages.stream()` ×2, synthetic OTLP spec-reasoning span ×1; the script's HTTP/1.1 POST to the gRPC path returned HTTP 404 and ingested 0; a subsequent real OTLP/gRPC export over HTTP/2 + TLS in [review/rev_one.py](review/rev_one.py) also ingested 0 runs).
  - **Total stored in project `tracecheck` (measured via `client.list_runs(project_name="tracecheck")`):** **48 runs / 48 distinct traces** = **0.96%** of the 5,000 base traces/month free allowance. No large-payload cases (PROTOCOL.md section 4) were sent.

---

## 1. Service, Version, and Test Configuration

### 1.1 Cloud Service & Server-Side Pricing (measured)

- **Service:** LangSmith Cloud (GCP US endpoint `https://api.smith.langchain.com`), server version **`0.19.6`** (measured via `client.info.version`).
- **Batch ingest limits advertised by server (`client.info.batch_ingest_config`, measured):** `use_multipart_endpoint=True`, `size_limit=100`, `size_limit_bytes=20971520` (20 MiB).
- **OTLP ingestion configuration:**
  - Endpoint: `https://api.smith.langchain.com/otel/v1/traces` (OTLP/HTTP only; real OTLP/gRPC export via `opentelemetry-exporter-otlp-proto-grpc==1.45.3` over HTTP/2 + TLS to `api.smith.langchain.com:443` returned `SpanExportResult.FAILURE` with `StatusCode.UNIMPLEMENTED` / `Received http2 header with status: 404` and ingested 0 runs, **measured** in [review/rev_readback.json](review/rev_readback.json); the earlier `probe_grpc_support()` in [test_followup.py](test_followup.py) only sent an HTTP/1.1 `urllib` POST to `/opentelemetry.proto.collector.trace.v1.TraceService/Export` returning HTTP `404`).
  - Auth & routing headers: `x-api-key` + `Langsmith-Project: tracecheck` (per <https://docs.langchain.com/langsmith/trace-with-opentelemetry>).
  - OTLP run correlation: LangSmith preserves the 128-bit OTel trace ID in `metadata["OTEL_TRACE_ID"]`, the 64-bit span ID in `metadata["OTEL_SPAN_ID"]`, and resource `service.name` in `metadata["otel.resource.service.name"]`. Note that `run.trace_id` on single-span OTLP runs is formatted as a zero-padded 64-bit span ID UUID (`00000000-0000-0000-<span_id>`), **measured**.
- **Built-in server-side model price map** (read via `GET /api/v1/model-price-map`, 1,317 built-in entries, **measured**):

| Model (`scope: BUILTIN`) | Base Input | Cache Read | Cache Write (5m) | Cache Write (1h) | Output | Reasoning / Output Details |
|---|---:|---:|---:|---:|---:|---|
| `claude-sonnet-4-5` | `$3.00/M` | `$0.30/M` | `$3.75/M` (`ephemeral_5m_input_tokens`) | `$6.00/M` (`ephemeral_1h_input_tokens`, `ephemeral_1hr_input_tokens`) | `$15.00/M` | `null` (billed at output rate) |
| `gpt-5` | `$1.25/M` | `$0.125/M` | — | — | `$10.00/M` | `reasoning: $10.00/M` |
| `gemini-2.5-pro` (`≤200k`) | `$1.25/M` | `$0.125/M` | — | — | `$10.00/M` | `over_200k: $15.00/M` (no explicit `reasoning` rate; falls back to output rate `$10.00/M`, **measured**) |

*Note on ground truth prices:* Per `PROTOCOL.md`, we compare against LangSmith's own built-in price table above, which matches official list prices for `claude-sonnet-4-5` (`$3/$15`, 5m `$3.75`, 1h `$6.00`, cache read `$0.30`), `gpt-5` (`$1.25/$10`, cached `$0.125`), and `gemini-2.5-pro` (`$1.25/$10`, cached `$0.125`). Notice `claude-sonnet-4-5` in `/api/v1/model-price-map` does not list a literal `cache_creation` key, yet LangSmith's server-side cost engine automatically prices `prompt_token_details.cache_creation` at the 5m rate `$3.75/M` (**measured**). Note also that `/api/v1/model-price-map` contains 4 `BUILTIN` entries for `gemini-2.5-pro`—two at `$1.25/$10` and two at `$2.50/$15` (one with `prompt_tokens_above=200000` and one with `start_time=2026-10-27` and no threshold); in practice all `≤200k` test runs were billed at `$1.25/$10` (**measured**).

### 1.2 Client Environment & Re-run Scripts

Three isolated `uv` virtual environments (Python `3.13.2`, created via [setup_venvs.sh](setup_venvs.sh)):

| Environment | Key Packages (measured) |
|---|---|
| `openllmetry` | `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1`, `opentelemetry-sdk==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3`, `opentelemetry-instrumentation-{anthropic,openai,google-generativeai}==0.63.1` |
| `openinference` | Same provider + OTel SDK versions; `openinference-instrumentation-anthropic==3.3.9`, `openinference-instrumentation-openai==0.1.77`, `openinference-instrumentation-google-genai==1.6.7` |
| `sdk` (native wrappers & read-back) | `langsmith==0.16.4`, `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1`, `opentelemetry-sdk==1.45.3`, `opentelemetry-exporter-otlp-proto-http==1.45.3` |

Scripts and raw outputs in `industry/langsmith/`:
- [setup_venvs.sh](setup_venvs.sh): builds the three isolated `uv` venvs.
- [ls_common.py](ls_common.py): memory-only credential loader, OTLP header builder, `langsmith.Client` factory, and run sanitizer (strips org/tenant/session/project IDs).
- [run_one_otlp.py](run_one_otlp.py): runs one isolated OTLP scenario against local mocks (`46011–46013`) and captures in-memory spans alongside cloud export.
- [run_one_sdk.py](run_one_sdk.py): runs one isolated native LangSmith wrapper scenario (`wrap_anthropic`, `wrap_openai`, `wrap_gemini`).
- [test_langsmith.py](test_langsmith.py) → `raw_sent.json`, `raw_results.json`: runs the 40-scenario matrix and reads back stored runs (in the saved `raw_results.json`, the 28 OTLP runs landed under `unmatched_runs` while `stored_runs` on OTLP records remained empty; re-matching is performed by `analyze.py`).
- [analyze.py](analyze.py) → `analyzed_summary.json`: re-matches all 45 runs (including OTLP runs from `unmatched_runs`) and computes exact token/cost ratios against truth; §2 tables are derived from `analyze.py` output.
- [test_followup.py](test_followup.py) → `raw_followup.json`: targeted probes (`wrap_anthropic` `messages.stream()`, synthetic OpenAI spec reasoning OTLP span, and an HTTP/1.1 `urllib` POST path check to `/opentelemetry.proto.collector.trace.v1.TraceService/Export`—superseded for real HTTP/2 OTLP/gRPC verification by [review/rev_one.py](review/rev_one.py) → [review/rev_readback.json](review/rev_readback.json)).

---

## 2. Scenario × Stack Results (all measured)

Abbreviations: `in` = `prompt_tokens`; `cr` = `prompt_token_details.cache_read`; `cw` = `cache_creation` / `ephemeral_5m_input_tokens`; `1h` = `ephemeral_1h_input_tokens`; `out` = `completion_tokens`; `reas` = `completion_token_details.reasoning`; `tot` = `total_tokens`. Totals for multi-run OTLP cases sum all stored LLM runs for that single provider call (what project/trace cost rollups bill). Cross-references formatted as `README #N` refer to the global finding numbers in the repository `README.md` (distinct from Finding 1–7 in §3 below).

### 2.1 Anthropic (`claude-sonnet-4-5`)

| Scenario | Stack | Stored / Sent Runs | Stored Tokens (`in / cr / cw / 1h / out / reas / tot`) | Stored Cost | Truth (`in / cr / cw / 1h / out / reas`; Cost) | Ratio | Verdict |
|---|---|---:|---|---:|---|---:|---|
| `create/cache_write` | `openllmetry` (default) | **2 / 2** | SDK: `1937/0/1900/—/111/—/2048`<br>OLLM: `1937/0/1900/—/111/—/2048`<br>Sum: `3874 / 0 / 3800 / — / 222 / — / 4096` | `$0.017802` | `1937/0/1900/0/111/0`; `$0.008901` | **2.0000×** | ❌ Duplicate spans not deduplicated (README #1); each span priced accurately (`$0.008901`) |
| `create/cache_read` | `openllmetry` (default) | **2 / 2** | SDK: `1954/1900/13/—/123/—/2077`<br>OLLM: `1954/1900/13/—/123/—/2077` | `$0.0051735` | `1954/1900/13/0/123/0`; `$0.00258675` | **2.0000×** | ❌ 2× duplicate billing (README #1); per-span cost exact (`$0.00258675`) |
| `create_stream/cumulative` | `openllmetry` (default) | **2 / 2** | SDK: `1954/1900/13/—/123/—/2077`<br>OLLM: `1954/1900/13/—/124 (README #2)/—/2078` | `$0.0051885` | `1954/1900/13/0/123/0`; `$0.00258675` | **2.0058×** | ❌ 2× duplicate (README #1) + OpenLLMetry +1 stream output token (README #2) |
| `create/thinking` | `openllmetry` (default) | **2 / 2** | SDK: `29/0/0/—/800/650/829`<br>OLLM: `29/0/0/—/800/— (README #4)/829` | `$0.024174` | `29/0/0/0/800/650`; `$0.012087` | **2.0000×** | ❌ 2× duplicate (README #1); SDK reasoning (`650`) parsed & billed accurately (`$0.012087`/span) |
| `create/cache_write_1h` | `openllmetry` (default) | **2 / 2** | SDK: `1937/0/1900/—/111/—/2048`<br>OLLM: `1937/0/1900/—/111/—/2048` | `$0.017802` | `1937/0/0/1900/111/0`; `$0.013176` | **1.3511×** | ❌ 2× duplicate (README #1) partially offset by 1h billed as 5m (`0.6755×` per span) |
| `create/cache_write` | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `1937 / 0 / 1900 / — / 111 / — / 2048` | `$0.008901` | `1937/0/1900/0/111/0`; `$0.008901` | **1.0000×** | ✅ Recognizes OpenLLMetry 0.63.1's `gen_ai.usage.cache_creation.input_tokens` and bills 5m rate accurately |
| `create/cache_write_1h` | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1 / 1 | `1937 / 0 / 1900 / — / 111 / — / 2048` | `$0.008901` | `1937/0/0/1900/111/0`; `$0.013176` | **0.6755×** | ❌ 1h cache write billed at 5m rate (`−32.45%`) |
| `create/cache_write_1h` | `anthropic-native` (SDK OTel only) | 1 / 1 | `1937 / 0 / 1900 / — / 111 / — / 2048` | `$0.008901` | `1937/0/0/1900/111/0`; `$0.013176` | **0.6755×** | ❌ Ignores SDK private `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`; billed at 5m (`−32.45%`) |
| `create/cache_write` | `openinference` | 1 / 1 | `1937 / — / — / — / 111 / — / 2048` (`in_det={}`) | `$0.007476` | `1937/0/1900/0/111/0`; `$0.008901` | **0.8399×** | ❌ Drops `llm.token_count.prompt_details.cache_write`; bills cache write at base `$3/M` (`−16.01%`) |
| `create/cache_read` | `openinference` | 1 / 1 | `1954 / — / — / — / 123 / — / 2077` (`in_det={}`) | `$0.007707` | `1954/1900/13/0/123/0`; `$0.00258675` | **2.9794×** | ❌ Drops `prompt_details.cache_read` & `cache_write`; bills all 1954 tokens at `$3/M` (`+197.9%`) |
| `create_stream/cumulative` | `openinference` | 1 / 1 | `1954 / — / — / — / 123 / — / 2077` (`in_det={}`) | `$0.007707` | `1954/1900/13/0/123/0`; `$0.00258675` | **2.9794×** | ❌ Same as above (`+197.9%` overbilling) |
| `create/thinking` | `openinference` | 1 / 1 | `29 / — / — / — / 800 / — / 829` (`out_det={}`) | `$0.012087` | `29/0/0/0/800/650`; `$0.012087` | **1.0000×** | ⚠️ Cost exact, but drops `llm.token_count.completion_details.reasoning=650` |
| `create/cache_write_1h` | `openinference` | 1 / 1 | `1937 / — / — / — / 111 / — / 2048` (`in_det={}`) | `$0.007476` | `1937/0/0/1900/111/0`; `$0.013176` | **0.5674×** | ❌ Drops `cache_write`; bills 1h cache write at base `$3/M` (`−43.26%`) |
| `create/cache_write` | `wrap_anthropic` (SDK) | 1 / 1 | `1937 / — / 1900 / — / 111 / — / 2048` | `$0.008901` | `1937/0/1900/0/111/0`; `$0.008901` | **1.0000×** | ✅ Exact tokens & cost |
| `create/cache_read` | `wrap_anthropic` (SDK) | 1 / 1 | `1954 / 1900 / 13 / — / 123 / — / 2077` | `$0.00258675` | `1954/1900/13/0/123/0`; `$0.00258675` | **1.0000×** | ✅ Exact tokens & cost |
| `create_stream/cumulative` | `wrap_anthropic` (SDK) | 1 / 1 (`pending`) | `0 / — / — / — / 0 / — / 0` | `$0.000000` | `1954/1900/13/0/123/0`; `$0.00258675` | **0.0000×** | ❌ **CRASHES caller** with `TypeError: accumulate_event() missing 1 required keyword-only argument: 'json_bufs'`; leaves orphaned `status="pending"`, `error=None`, `$0` run |
| `create_stream/output_only` | `wrap_anthropic` (SDK) | 1 / 1 (`pending`) | `0 / — / — / — / 0 / — / 0` | `$0.000000` | `1954/1900/13/0/123/0`; `$0.00258675` | **0.0000×** | ❌ **CRASHES caller** with identical `TypeError`; orphaned `pending` run with `$0` |
| `messages.stream()` (`cache_read`, cumulative) | `wrap_anthropic` (SDK, follow-up) | 1 / 1 | `1954 / 1900 / 13 / — / 123 / — / 2077` | `$0.00258675` | `1954/1900/13/0/123/0`; `$0.00258675` | **1.0000×** | ✅ Context-manager helper bypasses `_reduce_chat_chunks`; exact tokens & cost |
| `messages.stream()` (`cache_write_1h`, cumulative) | `wrap_anthropic` (SDK, follow-up) | 1 / 1 | `1937 / — / — / 1900 / 111 / — / 2048` | `$0.013176` | `1937/0/0/1900/111/0`; `$0.013176` | **1.0000×** | ✅ Preserves `ephemeral_1h_input_tokens=1900` across stream; exact 1h cost |
| `create/thinking` | `wrap_anthropic` (SDK) | 1 / 1 | `29 / — / — / — / 800 / — / 829` (`out_det={}`) | `$0.012087` | `29/0/0/0/800/650`; `$0.012087` | **1.0000×** | ⚠️ Cost exact, but drops Anthropic `output_tokens_details.thinking_tokens=650` |
| `create/cache_write_1h` | `wrap_anthropic` (SDK) | 1 / 1 | `1937 / — / — / 1900 / 111 / — / 2048` | `$0.013176` | `1937/0/0/1900/111/0`; `$0.013176` | **1.0000×** | ✅ Exact 1h cache write billing (`ephemeral_1h_input_tokens: $0.0114`) |
| `create/cache_write_mixed` | `wrap_anthropic` (SDK) | 1 / 1 | `1937 / — / 400 (5m) / 1500 (1h) / 111 / — / 2048` | `$0.012276` | `1937/0/400/1500/111/0`; `$0.012276` | **1.0000×** | ✅ Exact mixed 5m (`$0.0015`) + 1h (`$0.0090`) cache write billing |

### 2.2 OpenAI (`gpt-5`)

| Scenario | Stack | Stored / Sent Runs | Stored Tokens (`in / cr / out / reas / tot`) | Stored Cost | Truth (`in / cr / out / reas`; Cost) | Ratio | Verdict |
|---|---|---:|---|---:|---|---:|---|
| `chat/cached` | `openllmetry` | 1 / 1 | `2006 / 1920 / 300 / — / 2306` | `$0.0033475` | `2006/1920/300/0`; `$0.0033475` | **1.0000×** | ✅ Exact (correctly subtracts `cache_read` subset from base input) |
| `chat/reasoning` | `openllmetry` | 1 / 1 | `120 / 0 / 900 / — / 1020` (`out_det={}`) | `$0.009150` | `120/0/900/640`; `$0.009150` | **1.0000×** | ⚠️ Cost exact (no double-billing unlike Langfuse, README #14), but ignores OpenLLMetry's non-spec `gen_ai.usage.reasoning_tokens=640` |
| `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | `0 / — / 0 / — / 0` | `$0.000000` | API omits usage | n/a | ⚠️ Honest 0 / `$0.00` with no missing-usage flag (README #13) |
| `chat_stream_usage/cached` | `openllmetry` | 1 / 1 | `2006 / 1920 / 300 / — / 2306` | `$0.0033475` | `2006/1920/300/0`; `$0.0033475` | **1.0000×** | ✅ Exact |
| `chat/cached` | `openinference` | 1 / 1 | `2006 / — / 300 / — / 2306` (`in_det={}`) | `$0.0055075` | `2006/1920/300/0`; `$0.0033475` | **1.6453×** | ❌ Drops `llm.token_count.prompt_details.cache_read=1920`; bills all 2006 at `$1.25/M` (`+64.53%`) |
| `chat/reasoning` | `openinference` | 1 / 1 | `120 / — / 900 / — / 1020` (`out_det={}`) | `$0.009150` | `120/0/900/640`; `$0.009150` | **1.0000×** | ⚠️ Cost exact, but drops `llm.token_count.completion_details.reasoning=640` |
| `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | `0 / — / 0 / — / 0` | `$0.000000` | API omits usage | n/a | ⚠️ Honest 0 / `$0.00` (README #13) |
| Synthetic `gen_ai.usage.reasoning.output_tokens=640` | OTLP/HTTP (follow-up) | 1 / 1 | `120 / — / 900 / 640 / 1020` | `$0.009150` | `120/0/900/640`; `$0.009150` | **1.0000×** | ✅ Spec reasoning attribute parsed (`out_cdet={'reasoning': 0.0064}`) and treated as subset (no double-billing) |
| `chat/cached` | `wrap_openai` (SDK) | 1 / 1 | `2006 / 1920 / 300 / 0 / 2306` | `$0.0033475` | `2006/1920/300/0`; `$0.0033475` | **1.0000×** | ✅ Exact |
| `chat/reasoning` | `wrap_openai` (SDK) | 1 / 1 | `120 / 0 / 900 / 640 / 1020` | `$0.009150` | `120/0/900/640`; `$0.009150` | **1.0000×** | ✅ Exact (including `reasoning: 640`, `$0.0064`) |
| `chat_stream_no_usage/cached` | `wrap_openai` (SDK) | 1 / 1 | `0 / — / 0 / — / 0` | `$0.000000` | API omits usage | n/a | ⚠️ Does not auto-inject `include_usage`; records 0 / `$0.00` (README #13) |
| `chat_stream_usage/cached` | `wrap_openai` (SDK) | 1 / 1 | `2006 / 1920 / 300 / 0 / 2306` | `$0.0033475` | `2006/1920/300/0`; `$0.0033475` | **1.0000×** | ✅ Exact |
| `responses/cached` | `wrap_openai` (SDK) | 1 / 1 | `2006 / 1920 / 300 / 0 / 2306` | `$0.0033475` | `2006/1920/300/0`; `$0.0033475` | **1.0000×** | ✅ Exact |
| `responses/reasoning` | `wrap_openai` (SDK) | 1 / 1 | `120 / 0 / 900 / 640 / 1020` | `$0.009150` | `120/0/900/640`; `$0.009150` | **1.0000×** | ✅ Exact |
| `responses_stream/reasoning` | `wrap_openai` (SDK) | 1 / 1 | `120 / 0 / 900 / 640 / 1020` | `$0.009150` | `120/0/900/640`; `$0.009150` | **1.0000×** | ✅ Exact |

### 2.3 Gemini (`gemini-2.5-pro`)

| Scenario | Stack | Stored / Sent Runs | Stored Tokens (`in / cr / out / reas / tot`) | Stored Cost | Truth (`in / cr / out / reas`; Cost) | Ratio | Verdict |
|---|---|---:|---|---:|---|---:|---|
| `generate/thinking` | `openinference` | 1 / 1 | `120 / — / 900 / — / 1020` (`out_det={}`, `ls_provider=None`) | `$0.009150` | `120/0/900/640`; `$0.009150` | **1.0000×** | ⚠️ Total output & cost exact, but drops `completion_details.reasoning=640` and leaves `ls_provider=None` |
| `generate/cached` | `openinference` | 1 / 1 | `2006 / — / 300 / — / 2306` (`in_det={}`, `ls_provider=None`) | `$0.0055075` | `2006/1920/300/0`; `$0.0033475` | **1.6453×** | ❌ Drops `llm.token_count.prompt_details.cache_read=1920`; bills all 2006 at `$1.25/M` (`+64.53%`) |
| `generate/thinking` | `openllmetry` | 1 / 1 | `120 / — / 900 / — / 1020` (`out_det={}`) | `$0.009150` | `120/0/900/640`; `$0.009150` | **1.0000×** | ⚠️ Cost exact, but ignores OpenLLMetry's `gen_ai.usage.reasoning_tokens=640` |
| `generate/cached` | `wrap_gemini` (SDK, BETA) | 1 / 1 | `2006 / 1920 / 300 / — / 2306` | `$0.0033475` | `2006/1920/300/0`; `$0.0033475` | **1.0000×** | ✅ Exact |
| `generate/thinking` | `wrap_gemini` (SDK, BETA) | 1 / 1 | `120 / — /` **`260`** `/ 640 /` **`1020`** | **`$0.006550`** | `120/0/900/640`; `$0.009150` | **0.7158×** | ❌ **Drops 260 visible output tokens from billing (`−28.42%`)** & contradictory `120 + 260 != 1020` |
| `stream/thinking` | `wrap_gemini` (SDK, BETA) | 1 / 1 | `120 / — /` **`260`** `/ 640 /` **`1020`** | **`$0.006550`** | `120/0/900/640`; `$0.009150` | **0.7158×** | ❌ Identical bug on `generate_content_stream` (`−28.42%`) |

---

## 3. Findings

### Finding 1: LangSmith OTLP ignores all OpenInference token detail attributes (`prompt_details.*` and `completion_details.*`), overbilling cache reads up to 2.98× and underbilling cache writes up to −43% **(measured)**
- Across every OpenInference OTLP scenario with usage details (`anthropic`, `openai`, `gemini`), whichever scenario-relevant detail attributes the client emitted (`llm.token_count.prompt_details.cache_read`, `llm.token_count.prompt_details.cache_write`, and/or `llm.token_count.completion_details.reasoning`, depending on the scenario) were ignored: LangSmith stored `prompt_token_details={}` and `completion_token_details={}` on every single OpenInference run (**measured**).
- Financial impact (**measured**):
  - Anthropic `create/cache_read` & `create_stream/cumulative`: `$0.007707` vs `$0.00258675` (**2.9794×**, `+197.94%`, all 1,954 tokens billed at base `$3/M`).
  - OpenAI `chat/cached` & Gemini `generate/cached`: `$0.0055075` vs `$0.0033475` (**1.6453×**, `+64.53%`, all 2,006 tokens billed at base `$1.25/M`).
  - Anthropic `create/cache_write` (5m): `$0.007476` vs `$0.008901` (**0.8399×**, `−16.01%`).
  - Anthropic `create/cache_write_1h`: `$0.007476` vs `$0.013176` (**0.5674×**, `−43.26%`).
- Additionally, OpenInference Gemini sets `llm.provider="google"` (without `llm.system`), which LangSmith leaves unmapped (`ls_provider=None`), though model matching still succeeded via `llm.model_name="gemini-2.5-pro"` (**measured**).
- This matches LangSmith's official OTel mapping table (<https://docs.langchain.com/langsmith/trace-with-opentelemetry>), which documents `llm.token_count.{prompt,completion,total}` and `llm.system` but omits `llm.token_count.prompt_details.*`, `llm.token_count.completion_details.*`, and `llm.provider` (**measured** from docs).

### Finding 2: `langsmith 0.16.4` `wrap_anthropic` crashes `messages.create(stream=True)` on `anthropic 2.16.0` and leaves an orphaned `status="pending"`, `error=None`, `$0` run **(measured)**
- Both `create_stream/cumulative` and `create_stream/output_only` raised an uncaught exception in caller code right as the stream finished iterating (**measured**):
  ```text
  TypeError: accumulate_event() missing 1 required keyword-only argument: 'json_bufs'
  ```
- Root cause verified in installed package source (**measured**): `langsmith/wrappers/_anthropic.py:216–222` imports Anthropic's private helper `anthropic.lib.streaming._messages.accumulate_event` and calls `accumulate(event=chunk, current_snapshot=full_message)` inside a `try ... except RuntimeError:` block. In `anthropic==2.16.0`, `accumulate_event()` requires keyword-only `json_bufs: dict[int, bytes]`. Because `TypeError` is not caught, it crashes the user's application AND prevents run completion, leaving an orphaned run on LangSmith with `status="pending"`, `error=None`, `outputs=None`, `prompt_tokens=0`, `completion_tokens=0`, `total_cost=$0.00` (**measured**).
- Contrast (**measured** in follow-up): `with client.messages.stream(...) as stream:` does **not** crash and records exact tokens and costs—including `ephemeral_1h_input_tokens=1900` (`$0.013176`, `1.0000×`)—because Anthropic's `MessageStream` accumulates the final message internally instead of going through `_reduce_chat_chunks`.

### Finding 3: `langsmith 0.16.4` `wrap_gemini` (BETA) underbills Gemini thinking calls by 28.42% (`0.7158×`) by omitting `thoughtsTokenCount` from `output_tokens`, causing LangSmith's cost engine to clamp visible output tokens to zero **(measured)**
- On both `generate/thinking` and `stream/thinking` (`gemini-2.5-pro`, truth: `prompt=120`, `candidates=260`, `thoughts=640`, billed output=`900`, cost=`$0.009150`), LangSmith stored (**measured**):
  - `prompt_tokens=120`, `completion_tokens=260`, `total_tokens=1020` (internally inconsistent: `120 + 260 = 380 ≠ 1020`), `completion_token_details={'over_200k': 0, 'reasoning': 640}`
  - `prompt_cost=$0.00015`, `completion_cost=$0.0064`, `completion_cost_details={'over_200k': 0.0, 'reasoning': 0.0064}`, `total_cost=$0.00655` (**0.7158×**, `−28.42%`).
- Root cause (**measured** in `langsmith/wrappers/_gemini.py:203–227` + **inferred** server formula verified by our synthetic OTLP reasoning probe):
  - `_create_usage_metadata()` sets `output_tokens=candidates_token_count` (`260`) while also setting `output_token_details["reasoning"] = thoughts_token_count` (`640`) and `total_tokens=total_token_count` (`1020`).
  - LangSmith's server-side cost engine treats `completion_token_details.reasoning` as a **subset** of `completion_tokens` (confirmed by our synthetic OpenAI probe: `completion_tokens=900, reasoning=640` → `completion_cost=$0.0090`, `reasoning_cost=$0.0064`, `base=$0.0026`). Therefore it computes `base_completion = max(0, 260 - 640) = 0`, billing `$0` for the 260 visible output tokens and `$0.0064` for the 640 reasoning tokens.
  - **Inferred** generality: whenever `candidates > thoughts`, `base + reasoning = (candidates - thoughts) + thoughts = candidates`, dropping `thoughts` from billing; whenever `thoughts >= candidates`, `base` clamps to `0`, dropping `candidates` from billing. In every non-zero thinking call, `wrap_gemini` underbills by `min(candidates, thoughts) × output_rate`.

### Finding 4: OTLP Anthropic dual spans double-count (`2.0000×`), and OTLP ignores Anthropic's 1-hour cache write TTL (`0.6755×`), whereas `wrap_anthropic` bills 1h and mixed TTL accurately (`1.0000×`) **(measured)**
- With default `openllmetry` + `anthropic==2.16.0`, every call produces two independent root traces/runs in LangSmith (`anthropic.messages.create` from `com.anthropic.sdk.python` + `anthropic.chat` from `opentelemetry.instrumentation.anthropic`), doubling token totals and cost (`2.0000×` on `cache_write`, `cache_read`, `thinking`; `2.0058×` on `create_stream/cumulative` due to OpenLLMetry's +1 streaming output bug, README #2). Setting `ANTHROPIC_OPEN_TELEMETRY=false` eliminates the duplicate run (**measured**).
- LangSmith OTLP properly accepts **both** the OTel spec name (`gen_ai.usage.cache_write.input_tokens`) and the dotted `gen_ai.usage.cache_creation.input_tokens` emitted by OpenLLMetry 0.63.1 (listed as a deprecated spelling in LangSmith's OTel docs, alongside the underscored `gen_ai.usage.cache_creation_input_tokens` labeled "OpenLLMetry spelling"), mapping both to `prompt_token_details.cache_creation` and billing at the 5m rate (`$3.75/M`, exact `1.0000×` on 5m writes) (**measured**).
- However, LangSmith OTLP ignores the Anthropic SDK's private TTL attributes (`anthropic.usage.cache_creation.ephemeral_5m_input_tokens`, `anthropic.usage.cache_creation.ephemeral_1h_input_tokens`). On `create/cache_write_1h`, both `anthropic-native` and `openllmetry (no-sdk-otel)` store `cache_creation=1900` and bill `$0.008901` vs `$0.013176` (**0.6755×**, `−32.45%`) (**measured**). With default duplicate spans, the two errors partially cancel to `1.3511×` (`$0.017802`).
- By contrast, `wrap_anthropic` extracts `cache_creation.{ephemeral_5m_input_tokens, ephemeral_1h_input_tokens}` directly from the API response and bills both `create/cache_write_1h` (`$0.013176`) and `create/cache_write_mixed` (`$0.012276`, 400×5m + 1500×1h) at **1.0000×** (**measured**).

### Finding 5: Reasoning sub-counts are dropped on OpenLLMetry OTLP (`gen_ai.usage.reasoning_tokens`) and `wrap_anthropic` (`output_tokens_details.thinking_tokens`), without causing double-billing **(measured)**
- OpenLLMetry emits non-spec `gen_ai.usage.reasoning_tokens=640` for OpenAI `chat/reasoning` and Gemini `generate/thinking`. LangSmith OTLP silently ignores this key (`completion_token_details={}`), avoiding Langfuse's 1.70× double-billing bug (README #14) and producing exact `$0.009150` (`1.0000×`), at the cost of losing the reasoning breakdown (**measured**).
- When the spec attribute `gen_ai.usage.reasoning.output_tokens` is sent (Anthropic SDK native span `thinking=650`, and our synthetic OpenAI `gpt-5` probe `reasoning=640`), LangSmith parses `completion_token_details.reasoning` and bills it as a subset at `1.0000×` (**measured**).
- `wrap_anthropic._create_usage_metadata()` never reads `output_tokens_details.thinking_tokens`, so `wrap_anthropic | create/thinking` stores `completion_token_details={}` (cost still exact `$0.012087`, `1.0000×`) (**measured**).

### Finding 6: `wrap_openai` is 100% accurate across Chat Completions and Responses APIs (sync & streaming with `include_usage`), while missing stream usage records `$0` across all stacks **(measured)**
- `wrap_openai` achieved **1.0000×** cost and exact token details (`cache_read`, `reasoning`) across `chat/cached`, `chat/reasoning`, `chat_stream_usage/cached`, `responses/cached`, `responses/reasoning`, and `responses_stream/reasoning` (**measured**).
- On `chat_stream_no_usage/cached` (Chat Completions streaming without `stream_options={"include_usage": True}`), all three stacks (`openllmetry`, `openinference`, and `wrap_openai`) record `0` tokens and `$0.00` with no estimation and no missing-usage warning; `wrap_openai` does not auto-inject `include_usage` (**measured**).

### Finding 7: OTLP transport, payload preservation, and SDK deprecation notes **(measured)**
- **OTLP/HTTP only:** Sending a real OTLP/gRPC export via `opentelemetry-exporter-otlp-proto-grpc==1.45.3` over HTTP/2 + TLS to `api.smith.langchain.com:443` returned `SpanExportResult.FAILURE` (`StatusCode.UNIMPLEMENTED`, error details: `Received http2 header with status: 404`) and ingested 0 runs (**measured**, see [review/rev_readback.json](review/rev_readback.json)). (The initial `probe_grpc_support()` in [test_followup.py](test_followup.py) only issued an HTTP/1.1 `urllib` POST to `/opentelemetry.proto.collector.trace.v1.TraceService/Export`, returning HTTP `404 Not Found` with `"The requested path does not exist..."`, which alone only showed that the HTTP/1.1 path does not exist.)
- **Content preservation (8.8–9.8 KB prompts):** Unlike Grafana Tempo's 2,048 B truncation, LangSmith preserved full 8,802–9,772-byte `inputs` without truncation across OpenInference OTLP, OpenLLMetry OpenAI OTLP, and all three `wrap_*` wrappers. On OpenLLMetry Anthropic OTLP (`anthropic.chat`), `inputs` contained only the 77-byte `messages` array (`gen_ai.system_instructions` was not mapped into `inputs`) (**measured**).
- **Read-back API deprecation:** `client.list_runs()` in `langsmith==0.16.4` emits `LangSmithDeprecationWarning: list_runs() is deprecated and will be removed after Jan 31, 2027. Use client.runs.query() instead.` (**measured**).

---

## 4. Limits of the Test

1. **No large-payload / batch-drop tests (PROTOCOL.md section 4):** Omitted per `CLOUD_PROTOCOL.md` to respect the 5,000 traces/month free Developer tier; only the server-advertised `size_limit_bytes=20971520` (20 MiB) from `client.info.batch_ingest_config` was inspected.
2. **OpenLIT not tested:** Per `PROTOCOL.md`, OpenLIT requires an override venv for current `anthropic 2.x` / `openai 3.x` and was outside the minimum scenario set for LangSmith; LangSmith's native `wrap_*` wrappers were tested instead as requested.
3. **Single-call root traces only:** Multi-step LangChain / LangGraph agent trees, `LANGSMITH_OTEL_ENABLED=true` mixed with `wrap_*`, async clients, early stream cancellation, and `OpenAIAgentsTracingProcessor` were not exercised in this pass.
4. **Mocks vs. live provider APIs:** All LLM responses came from tracecheck's local deterministic mocks (`mock_anthropic.py`, `mock_openai.py`, `mock_gemini.py`). Model pricing was verified against LangSmith Cloud's live `/api/v1/model-price-map` on `2026-12-01` and may change as LangSmith updates its built-in price map.
5. **Cloud version snapshot:** Results apply to LangSmith Cloud server `0.19.6`, `langsmith==0.16.4`, `anthropic==2.16.0`, `openai==3.61.0`, `google-genai==3.6.1`, OpenLLMetry `0.63.1`, and OpenInference `3.3.9 / 0.1.77 / 1.6.7`.
