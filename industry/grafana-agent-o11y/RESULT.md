English | [中文](RESULT.zh-CN.md)

# Grafana Cloud Agent Observability Test Report

> Role: Grafana Cloud managed AI Agent observability app (formerly AI Observability, GA July 2026; plugin ID `grafana-agento11y-app`). Supports the native `agento11y` SDK (`generations:export`) and OpenTelemetry ingestion (`agento11y.record=true`). Parses usage on ingest and prices calls on the server using catalog/tenant price tables.
> Test date: 2026-12-01. All conclusions are explicitly labeled **measured**, **runtime observation (unarchived)**, or **inferred**. All credentials were read in memory only from `~/.tracecheck-secrets/grafana.env` and were never printed, logged, or written to any file. No real model APIs were called.

---

## 1. Pricing and Free-Tier Quota Verification (Hard Prerequisite)

### 1.1 Official Pricing and Quota Conclusions

Per Grafana's official pricing page and Agent Observability billing documentation (checked `2026-12-01`):

- **Official documentation links**:
  - Agent Observability billing guide: <https://grafana.com/docs/grafana-cloud/platform/pricing-and-usage/agent-observability/>
  - Grafana Cloud official pricing page: <https://grafana.com/pricing/>
  - Grafana Cloud Free Tier overview: <https://grafana.com/products/cloud/free-tier/>
- **Billing dimensions (three independent meters)**:
  1. **Generations**: Each AI model call exported by a monitored app/agent counts as 1 generation. A single agent task that triggers multiple model calls counts as multiple generations.
  2. **Evaluation and Guard Tokens**: System-initiated tokens consumed by LLM judges and synchronous guards are deducted from the organization's `system initiated token pool` (shared with features such as Grafana Assistant).
  3. **Standard Telemetry**: Traces, metrics, and logs emitted by SDKs/OTel are metered and billed separately under standard Grafana Cloud telemetry quotas.
- **Billing effective date**: Documentation explicitly states that metering and billing for Generations and Evaluation/Guard Tokens start on **October 1, 2026**.
- **Free Plan vs. Pro Plan quotas**:
  - **Free Plan ($0/month)**: Includes **30,000 generations/month** + **25M system-initiated tokens/month (Evals & Guards)** + standard Grafana Cloud free telemetry quotas (10k active metric series, 50 GB logs/traces, 14-day retention). Documentation text: Free plan is a hard limit and additional generations cannot be purchased (*"On the Free plan this is a hard limit, and you can't purchase additional generations."*).
  - **Pro Plan (from $19/month platform fee)**: Includes the same 30,000 generations/month and 25M tokens/month free allowance, with usage-based overage billing: **`$1.50 / 1,000 generations`** and **`$2.00 / 1M evaluation & guard tokens`**.
- **User instance confirmation (measured; `included_usage = 30000` was read at runtime in the original test, unarchived, and independently re-verified in review; `org_info` and the three overage metrics were first measured in review; none are archived in `raw_results.json`)**:
  - Measured `grafanacloud_org_info` labels `org_grafana_cloud="free"`, `org_contract_type="none"`, confirming this account is on the Free plan; `grafanacloud_org_agent_o11y_generations_included_usage = 30000`; `grafanacloud_org_total_overage = 0`, `grafanacloud_org_ai_tokens_overage = 0`, `grafanacloud_org_traces_overage = 0`. Per documentation, the Free plan generation quota is a hard limit and cannot be extended with paid usage; therefore this test incurs no charges (**inferred**).

### 1.2 Actual Consumption in This Test (measured)

- **5% hard threshold**: `30,000 × 5% = 1,500 generations`.
- **Actual volume sent**:
  - 1 OTel smoke probe span (`ao-smoke-1796136216`)
  - 47 real mock scenarios (63 spans sent total; 9 OpenInference spans were not ingested by Agent Observability because they lacked required `gen_ai.*` attributes)
  - 10 synthetic mechanism probes (12 spans sent total; 2 opt-out control spans were not ingested)
  - **Total: 76 OTel spans sent, 65 qualifying spans matching Agent Observability ingestion criteria** (**`0.22%`** of the `30,000` monthly free quota, well below the `5%` threshold).
  - The billing rate metric `grafanacloud_agent_observability_instance_generation_items_per_second` has high latency and sparse sampling (only 21 samples over a 2-day window). Independent review computed a 2-day window integral of ~63 (including smoke and debug traffic), consistent in direction with non-deduplication, but too coarse to serve as quantitative metering evidence for this run (**inferred**; a single instantaneous snapshot is archived in `raw_results.json`). Evaluations/guards were not enabled; independent review verified `grafanacloud_org_ai_tokens_overage = 0` (not archived in the original `raw_results.json`).

---

## 2. Service Version, Ingestion Paths, and Test Configuration

### 2.1 Cloud Service Version (runtime observation, unarchived)

Read from `GET /api/plugins/grafana-agento11y-app/settings` (**runtime observation, not archived in `raw_results.json`, not re-verified in review**; PromQL readbacks from `grafanacloud-prom` and `grafanacloud-usage` are archived):
- **Grafana Cloud instance**: `https://<stack>.grafana.net` (region `prod-ca-east-0`, instance ID `<instance-id>`)
- **Agent Observability plugin**: `grafana-agento11y-app` version **`1.35.0`** (`updated: 2026-11-23`, `enabled: true`, backend binary `gpx_agento11y_app`)
- **Backend endpoints** (from plugin `jsonData`):
  - `agento11yApiURL`: `https://agento11y-prod-ca-east-0.grafana.net`
  - `otlpGatewayUrl`: `https://otlp-gateway-prod-ca-east-0.grafana.net`
  - Linked datasources: `prometheusDatasourceUID="grafanacloud-prom"`, `tempoDatasourceUID="grafanacloud-traces"`

### 2.2 Ingestion Paths (Documentation Check + measured)

1. **Native OpenTelemetry ingestion** (docs: <https://grafana.com/docs/grafana-cloud/observe-and-act/agent-observability/get-started/opentelemetry/>):
   - **Endpoint and auth**: Send directly to the standard OTLP/HTTP gateway `https://otlp-gateway-prod-ca-east-0.grafana.net/otlp/v1/traces` (HTTP only, Basic Auth, username `<instance-id>`, password `GRAFANA_OTLP_TOKEN`, requires only `traces:write`).
   - **Opt-in / Opt-out**: Set resource attribute `OTEL_RESOURCE_ATTRIBUTES="agento11y.record=true"`, or set `agento11y.record=True` on an individual span. Set span attribute `agento11y.record=False` to exclude individual spans (all measured and confirmed working).
   - **Required semantic attributes**: `gen_ai.operation.name` (docs list `chat` / `generate_content` / `text_completion` / `invoke_agent`; measured to also accept `generateText` / `streamText` emitted by the `agento11y` SDK), `gen_ai.provider.name`, `gen_ai.request.model`.
   - **Optional attributes**: `gen_ai.agent.name` (falls back to resource attribute `service.name` when unset; measured), `gen_ai.conversation.id`, content attributes `gen_ai.input.messages` / `gen_ai.output.messages`.
2. **Agent Observability Python SDK** (docs: <https://grafana.com/docs/grafana-cloud/observe-and-act/agent-observability/reference/sdks/python/>):
   - **Packages**: `agento11y==0.23.0` and provider helpers `agento11y-anthropic==0.23.0`, `agento11y-openai==0.23.0`, `agento11y-gemini==0.23.0`.
   - **Direct export auth limit (runtime observation, unarchived, not re-verified in review)**: Native SDK `POST https://agento11y-prod-ca-east-0.grafana.net/api/v1/generations:export` requires a token with `sigil:write` scope. Sending an empty batch with `GRAFANA_OTLP_TOKEN` (OTLP scope only) produced this runtime error:
     ```text
     HTTP 401 {"status":"error","error":"authentication error: invalid scope requested"}
     ```
   - **Local mock test method**: `agento11y`'s `ClientConfig` accepts a custom `generation_exporter` and `tracer_provider`. Its provider helpers (`agento11y_anthropic.messages.*`, `agento11y_openai.chat.completions.*`, `agento11y_gemini.models.*`) wrap the user's own client instance via callbacks and can target local mocks directly. We captured full native SDK `Generation` payloads using an in-memory `CapturingExporter`, while tagging the SDK's emitted OTel spans with resource-level `agento11y.record=true` and sending them through the OTLP gateway to measure server-side pricing in Grafana Cloud Agent Observability. **Note**: Official documentation explicitly advises against opting in calls already exported by the SDK via OTel `agento11y.record=true` (see Finding 1 and Section 5 Limit 2). Server costs in all `agento11y SDK` rows below therefore measure only how the server prices OTel spans emitted by the SDK, not the native `generations:export` path.
3. **Readback channels and RBAC permissions (permission probes are runtime observations, unarchived; Prometheus / Tempo readbacks are measured)**:
   - Runtime observation (not archived in `raw_results.json`, not re-verified in review): Checking `GET /api/access-control/user/permissions` and `plugin.json` showed that `GRAFANA_READ_TOKEN` (Viewer-role service account) can query `grafanacloud-prom`, `grafanacloud-traces`, and `grafanacloud-usage`. Because `plugin.json` grants `grafana-agento11y-app.data:read` and `conversations:read` by default only to `Editor`/`Admin`, calling plugin-specific HTTP APIs (`/api/plugins/grafana-agento11y-app/resources/query/{conversations,model-cards,settings}`) as Viewer returned:
     - `403 permission denied: grafana-agento11y-app.data:read required`
     - `403 permission denied: grafana-agento11y-app.conversations:read required`
   - **Key finding (measured)**: After ingesting OTLP spans, the Agent Observability server automatically writes **server-computed cost** and the **active catalog price table** to `grafanacloud-prom` (fully readable by Viewer):
     - `agento11y_generation_cost_usd_total{context_tier, gen_ai_agent_name, gen_ai_provider_name, gen_ai_request_model}` (server-computed USD cost to `$0.000001` precision)
     - `agento11y_model_price_usd_per_1k_tokens{context_tier, gen_ai_provider_name, gen_ai_request_model, gen_ai_token_type}` (server public catalog unit prices)
   - Each scenario was assigned a unique `service.name` (`ao-1201095120-<slug>`, mapped to `gen_ai_agent_name`). This enabled exact readback of per-scenario server cost from `grafanacloud-prom`, alongside span persistence checks in `grafanacloud-traces` (Tempo) and billing-rate snapshots in `grafanacloud-usage`.

### 2.3 Client Package Versions and Local Mock Setup

All local mocks ran on exclusive local ports `46000–46099` (Anthropic `46011`, OpenAI `46012`, Gemini `46013`). No Docker containers were started.

| Instrumentation Stack | Provider SDK Versions | OTel / Instrumentation Versions | Notes |
|---|---|---|---|
| `openllmetry` | `anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1` | `opentelemetry-sdk==1.45.3`, `opentelemetry-instrumentation-{anthropic,openai,google-generativeai}==0.63.1` | `anthropic 2.15` native tracing enabled by default; also tested with `ANTHROPIC_OPEN_TELEMETRY=false` control |
| `openinference` | Same as above | `openinference-instrumentation-anthropic==3.3.9`, `openai==0.1.77`, `google-genai==1.6.7` | — |
| `openlit` | Same as above (forced via [`overrides.txt`](overrides.txt)) | `openlit==1.45.0` (`disable_metrics=True`, OTel traces only) | `openlit 1.45` metadata pins `anthropic<1`/`openai<3`; installed with `--override` as in prior report |
| `agento11y` | **`anthropic==1.17.0`**, **`openai==2.54.0`**, **`google-genai==1.75.0`** | `agento11y==0.23.0`, `agento11y-{anthropic,openai,gemini}==0.23.0` | **Package dependencies force old major versions** (`anthropic<2`, `openai<3`, `google-genai<2`) |

### 2.4 Measured Server Catalog Prices vs. `PROTOCOL.md` Reference Prices

Measured from `agento11y_model_price_usd_per_1k_tokens` in `grafanacloud-prom` (converted to per 1M tokens):

| Provider / Model | `context_tier` | Input | Cache Read | Cache Write | Output | Comparison vs. Official / PROTOCOL Prices |
|---|---|---:|---:|---:|---:|---|
| `anthropic` / `claude-sonnet-4-5` | `base` | `$3.00/M` | `$0.30/M` | `$3.75/M` | `$15.00/M` | Matches official Anthropic `claude-sonnet-4-5` pricing and 5m cache 1.25× rate; **no 1-hour cache write (2× = `$6.00/M`) rate**. (Note: `PROTOCOL.md` lists Claude Sonnet 5.5 at `$2/$10`, whereas `run_one.py` requests `claude-sonnet-4-5`. Ground-truth costs below use official `claude-sonnet-4-5` rates `$3/$15`, 5m `$3.75`, 1h `$6.00` to align with the backend catalog.) |
| `openai` / `gpt-5` | `base` | `$1.25/M` | `$0.125/M` | — | `$10.00/M` | Matches `PROTOCOL.md` exactly |
| `gemini` / `gemini-2.5-pro` | `base` | `$1.25/M` | `$0.125/M` | `$0.375/M` | `$10.00/M` | Input / Output / Cache Read match `PROTOCOL.md` exactly |

---

## 3. Scenario × Instrumentation Results

> Notes: All "Server Cost" values in these tables were measured from `agento11y_generation_cost_usd_total{gen_ai_agent_name="ao-1201095120-<slug>"}` in `grafanacloud-prom`. `NONE (0 series)` means Agent Observability produced no billing series. **Important**: In Tables 3.1 / 3.2 / 3.3, all `agento11y SDK (OTel span + record=true)` rows measure how the server prices OTel spans emitted by the SDK under resource-level `agento11y.record=true` (a non-recommended path); they do not represent native `generations:export`. Ground-truth tokens and ground-truth costs (computed from the server catalog rates, plus Anthropic 1h cache write 2× = `$6.00/M`):
> - Anthropic `cache_write`: `37 fresh + 1900 cw_5m, 111 out` → **`$0.008901`**
> - Anthropic `cache_read` / `stream`: `41 fresh + 1900 cr + 13 cw_5m, 123 out` → **`$0.00258675`** (6 decimal places `$0.002587`)
> - Anthropic `thinking`: `29 in, 800 out (incl. 650 thinking)` → **`$0.012087`**
> - Anthropic `cache_write_1h`: `37 fresh + 1900 cw_1h, 111 out` → **`$0.013176`**
> - OpenAI `cached` / Gemini `cached`: `86 fresh + 1920 cr (=2006 in), 300 out` → **`$0.0033475`** (6 decimal places `$0.003348`)
> - OpenAI `reasoning` / Gemini `thinking`: `120 in, 900 out (incl. 640 reasoning/thoughts)` → **`$0.009150`**

### 3.1 Anthropic (Model `claude-sonnet-4-5`, 29 Scenarios)

| Scenario | Instrumentation Stack | Sent / Tempo Stored Spans | Sent Token Fields (`in / cr / cw / out`; `SDK_GEN`) | Server Cost (`agento11y_generation_cost_usd_total`) | Ground Truth Cost | Multiplier (Measured/Truth) | Verdict |
|---|---|---:|---|---:|---:|---:|---|
| `create/cache_write` | `openllmetry` (default) | 2 / 2 (dual-root) | SDK: `1937/0/1900/111`; OLLM: `1937/0/1900/111` | **`$0.017802`** | `$0.008901` | **2.0000×** | ❌ Duplicate spans billed twice (no dedup) |
| `create/cache_read` | `openllmetry` (default) | 2 / 2 (dual-root) | SDK: `1954/1900/13/123`; OLLM: `1954/1900/13/123` | **`$0.005174`** | `$0.002587` | **2.0002×** | ❌ Duplicate spans billed twice |
| `create_stream/cumulative` | `openllmetry` (default) | 2 / 2 (dual-root) | SDK: `1954/1900/13/123`; OLLM: `1954/1900/13/124(#2)` | **`$0.005189`** | `$0.002587` | **2.0060×** | ❌ 2× duplicate + OLLM streaming +1 output (`+$0.000015`) |
| `create/thinking` | `openllmetry` (default) | 2 / 2 (dual-root) | SDK: `29/0/0/800(reas=650)`; OLLM: `29/0/0/800` | **`$0.024174`** | `$0.012087` | **2.0000×** | ❌ Duplicate spans billed twice (no double charge on reasoning per span) |
| `create/cache_write_1h` | `openllmetry` (default) | 2 / 2 (dual-root) | SDK: `1937/0/1900(incl. private 1h)/111`; OLLM: `1937/0/1900/111` | **`$0.017802`** | `$0.013176` | **1.3511×** | ❌ 2× duplicate × 0.6755× (1h priced at 5m rate) |
| `create/cache_write` | `openllmetry` (SDK off) | 1 / 1 | OLLM: `1937/0/1900(cache_creation)/111` | **`$0.008901`** | `$0.008901` | **1.0000×** | ✅ Exact (server recognizes legacy `cache_creation` and subtracts as inclusive) |
| `create/cache_read` | `openllmetry` (SDK off) | 1 / 1 | OLLM: `1954/1900/13(cache_creation)/123` | **`$0.002587`** | `$0.002587` | **1.0001×** | ✅ Exact (6-decimal micro-dollar rounding) |
| `create/cache_write_1h` | `openllmetry` (SDK off) | 1 / 1 | OLLM: `1937/0/1900/111` | **`$0.008901`** | `$0.013176` | **0.6755×** | ❌ 1h cache write priced at 5m rate, **−32.45%** (OLLM span carries no TTL info; root cause is instrumentation) |
| `create/cache_write` | `sdk_only` (Anthropic 2.15) | 1 / 1 | SDK: `1937/0/1900(cache_write)/111` | **`$0.008901`** | `$0.008901` | **1.0000×** | ✅ Exact (recognizes new OTel spec `cache_write.input_tokens`) |
| `create/cache_read` | `sdk_only` (Anthropic 2.15) | 1 / 1 | SDK: `1954/1900/13(cache_write)/123` | **`$0.002587`** | `$0.002587` | **1.0001×** | ✅ Exact |
| `create/cache_write_1h` | `sdk_only` (Anthropic 2.15) | 1 / 1 | SDK: `1937/0/1900(incl. private 1h=1900)/111` | **`$0.008901`** | `$0.013176` | **0.6755×** | ❌ Server still prices at 5m rate even with SDK private 1h field (**-32.45%**) |
| `create/cache_write` | `openinference` | 1 / 1 | `llm.token_count.*`: `1937/—/1900/111` (no `gen_ai.*`) | **NONE (0)** | `$0.008901` | **0×** | ❌ OpenInference spans completely unrecognized |
| `create/cache_read` | `openinference` | 1 / 1 | `llm.token_count.*`: `1954/1900/13/123` | **NONE (0)** | `$0.002587` | **0×** | ❌ OpenInference spans completely unrecognized |
| `create_stream/cumulative` | `openinference` | 1 / 1 | `llm.token_count.*`: `1954/1900/13/123` | **NONE (0)** | `$0.002587` | **0×** | ❌ OpenInference spans completely unrecognized |
| `create/thinking` | `openinference` | 1 / 1 | `llm.token_count.*`: `29/—/—/800(reas=650)` | **NONE (0)** | `$0.012087` | **0×** | ❌ OpenInference spans completely unrecognized |
| `create/cache_write_1h` | `openinference` | 1 / 1 | `llm.token_count.*`: `1937/—/1900/111` | **NONE (0)** | `$0.013176` | **0×** | ❌ OpenInference spans completely unrecognized |
| `create/cache_write` | `openlit` (default) | 2 / 2 (parent-child) | SDK: `1937/0/1900/111`; OLIT: **`37`**`/0/1900/111` | **`$0.017691`** | `$0.008901` | **1.9875×** | ❌ Parent-child spans billed twice (`$0.008901 + $0.008790`) |
| `create/cache_read` | `openlit` (default) | 2 / 2 (parent-child) | SDK: `1954/1900/13/123`; OLIT: **`41`**`/1900/13/123` | **`$0.005051`** | `$0.002587` | **1.9526×** | ❌ Parent-child spans billed twice (`$0.002587 + $0.002464`) |
| `create_stream/cumulative` | `openlit` (default) | 2 / 2 (parent-child) | SDK: `1954/1900/13/123`; OLIT: **`41`**`/1900/13/123` | **`$0.005051`** | `$0.002587` | **1.9526×** | ❌ Same as above (parent-child not deduped + OLIT exclusive clamped to 0) |
| `create/thinking` | `openlit` (default) | 2 / 2 (parent-child) | SDK: `29/0/0/800`; OLIT: `29/0/0/800` | **`$0.024174`** | `$0.012087` | **2.0000×** | ❌ Parent-child spans billed twice |
| `create/cache_write_1h` | `openlit` (default) | 2 / 2 (parent-child) | SDK: `1937/0/1900/111`; OLIT: **`37`**`/0/1900/111` | **`$0.017691`** | `$0.013176` | **1.3427×** | ❌ Parent-child 2× + OLIT clamped to 0 + 1h priced at 5m rate |
| `create/cache_write` | `openlit` (SDK off) | 1 / 1 | OLIT: **`37`**`/0/1900/111` (exclusive, #18) | **`$0.008790`** | `$0.008901` | **0.9875×** | ❌ **Fresh input clamped to 0** (`max(0, 37-1900)=0`, drops `$0.000111`) |
| `create/cache_read` | `openlit` (SDK off) | 1 / 1 | OLIT: **`41`**`/1900/13/123` (exclusive, #18) | **`$0.002464`** | `$0.002587` | **0.9525×** | ❌ **Fresh input clamped to 0** (`max(0, 41-1913)=0`, drops `$0.000123`) |
| `create/cache_write` | `agento11y SDK (OTel span + record=true)` | **2 / 2** (dual-root) | SDK(1.17): `1937/0/1900/111`; AO: `1937/0/1900/111(incl)`; GEN: `1937/0/1900/111` | **`$0.017802`** | `$0.008901` | **2.0000×** | ❌ Under non-documented path (resource-level `record=true`), collides with `anthropic 1.17` native span as dual-root 2× (native `generations:export` not tested) |
| `create/cache_read` | `agento11y SDK (OTel span + record=true)` | **2 / 2** (dual-root) | SDK(1.17): `1954/1900/13/123`; AO: `1954/1900/13/123(incl)`; GEN: `1954/1900/13/123` | **`$0.005174`** | `$0.002587` | **2.0002×** | ❌ Same as above (dual-root 2× under non-documented path; native path not tested) |
| `create_stream/cumulative` | `agento11y SDK (OTel span + record=true, final_response)` | **2 / 2** (dual-root) | SDK(1.17): `1954/1900/13/123`; AO: `1954/1900/13/123(incl)`; GEN: `1954/1900/13/123` | **`$0.005174`** | `$0.002587` | **2.0002×** | ❌ Usage accurate when `get_final_message()` is passed; collides with `anthropic 1.17` as dual-root 2× under non-documented path |
| `create_stream/cumulative` | `agento11y SDK (OTel span + record=true, events only)` | **2 / 2** (dual-root) | SDK(1.17): `1954/1900/13/123`; AO: **no usage**; GEN: **all 0** | **`$0.002587`** | `$0.002587` | **1.0001×** | ❌ **Inconsistent SDK behavior**: Messages stream omits usage when given only `events` (without `final_response`); `agento11y` span and `Generation` are all 0 (1× comes only from the native SDK span under the non-documented path) |
| `create/thinking` | `agento11y SDK (OTel span + record=true)` | **2 / 2** (dual-root) | SDK(1.17): `29/0/0/800(reas=650)`; AO: `29/0/0/800`; GEN: `29/0/0/800, reas=0` | **`$0.024174`** | `$0.012087` | **2.0000×** | ❌ Dual-root 2× under non-documented path; `agento11y` native `Generation` does not read Anthropic `thinking_tokens` (`reas=0`) |
| `create/cache_write_1h` | `agento11y SDK (OTel span + record=true)` | **2 / 2** (dual-root) | SDK(1.17): `1937/0/1900/111`; AO: `1937/0/1900/111`; GEN: `1937/0/1900/111` (no 1h) | **`$0.017802`** | `$0.013176` | **1.3511×** | ❌ Dual-root 2× under non-documented path + 1h priced at 5m rate; SDK does not extract 1h TTL either |

### 3.2 OpenAI (Model `gpt-5`, 13 Scenarios)

| Scenario | Instrumentation Stack | Sent / Tempo Stored Spans | Sent Token Fields (`in / cr / out / reas`; `SDK_GEN`) | Server Cost | Ground Truth Cost | Multiplier | Verdict |
|---|---|---:|---|---:|---:|---:|---|
| `chat/cached` | `openllmetry` | 1 / 1 | `2006 / 1920 / 300 / 0` | **`$0.003348`** | `$0.003348` | **1.0001×** | ✅ Exact (subtracts 1920 cached tokens as inclusive) |
| `chat/reasoning` | `openllmetry` | 1 / 1 | `120 / 0 / 900 / 640(reasoning_tokens)` | **`$0.009150`** | `$0.009150` | **1.0000×** | ✅ Exact (no double billing of reasoning tokens) |
| `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | `{}` (API returned no usage) | **NONE (0)** | N/A (no usage) | — | ✅ Server does not fabricate estimated cost |
| `chat/cached` | `openinference` | 1 / 1 | `llm.token_count.*`: `2006 / 1920 / 300 / 0` | **NONE (0)** | `$0.003348` | **0×** | ❌ OpenInference spans completely unrecognized |
| `chat/reasoning` | `openinference` | 1 / 1 | `llm.token_count.*`: `120 / 0 / 900 / 640` | **NONE (0)** | `$0.009150` | **0×** | ❌ OpenInference spans completely unrecognized |
| `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | `{}` | **NONE (0)** | N/A | — | ❌ OpenInference unrecognized |
| `chat/cached` | `openlit` | 1 / 1 | `2006 / 1920 / 300 / —` | **`$0.003348`** | `$0.003348` | **1.0001×** | ✅ Exact |
| `chat/reasoning` | `openlit` | 1 / 1 | `120 / 0 / 900 / —` | **`$0.009150`** | `$0.009150` | **1.0000×** | ✅ Exact |
| `chat_stream_no_usage/cached` | `openlit` | 1 / 1 | **`4359 / — / 5 / —`** (OpenLIT estimate, #19) | **`$0.005499`** | N/A (cached truth `$0.003348`) | **1.643×** | ❌ Server accepts OpenLIT's fabricated tokens and bills full uncached price (no estimate flag) |
| `chat/cached` | `agento11y SDK (OTel span + record=true)` | 1 / 1 | AO span: `2006/1920/300/—(incl)`; GEN: `2006/1920/300/0` | **`$0.003348`** | `$0.003348` | **1.0001×** | ✅ Exact |
| `chat/reasoning` | `agento11y SDK (OTel span + record=true)` | 1 / 1 | AO span: `120/0/900/640(incl)`; GEN: `120/0/900/640` | **`$0.009150`** | `$0.009150` | **1.0000×** | ✅ Exact (both span and `Generation` keep `reasoning_tokens=640`) |
| `chat_stream_no_usage/cached` | `agento11y SDK (OTel span + record=true)` | 1 / 1 | AO span: no usage; GEN: all 0 | **NONE (0)** | N/A (no usage) | — | ✅ No fabricated estimate |
| `chat_stream_usage/cached` | `agento11y SDK (OTel span + record=true, include_usage=True, events only)` | 1 / 1 | AO span: **no usage**; GEN: **all 0** | **NONE (0)** | `$0.003348` | **0×** | ❌ **Inconsistent SDK behavior**: Chat Completions stream does not extract usage from chunks when given only `events` (without `final_response`), unlike Responses streaming; all tokens and cost are lost even with `include_usage=True` |

### 3.3 Gemini (Model `gemini-2.5-pro`, 5 Scenarios)

| Scenario | Instrumentation Stack | Sent / Tempo Stored Spans | Sent Token Fields (`in / cr / out / reas`; `SDK_GEN`) | Server Cost | Ground Truth Cost | Multiplier | Verdict |
|---|---|---:|---|---:|---:|---:|---|
| `generate/thinking` | `openinference` | 1 / 1 | `llm.token_count.*`: `120 / — / 900 / 640` | **NONE (0)** | `$0.009150` | **0×** | ❌ OpenInference spans completely unrecognized |
| `generate/thinking` | `openllmetry` | 1 / 1 | `prov=gcp.gen_ai, op=generate_content`: `120 / — / 900 / 640` | **`$0.009150`** | `$0.009150` | **1.0000×** | ✅ Exact (recognizes `gcp.gen_ai` and does not double-bill reasoning) |
| `generate/thinking` | `openlit` | 1 / 1 | `prov=gemini, op=chat`: `120 / 0 /` **`260`** `/ 640` | **`$0.002750`** | `$0.009150` | **0.3005×** | ❌ OpenLIT omits 640 thoughts from `output_tokens`; server bills `260`, **underbilling by 69.95%** (does not add `reasoning_tokens` back) |
| `generate/thinking` | `agento11y SDK (OTel span + record=true)` | 1 / 1 | AO span: `120/0/900/640(incl)`; GEN: `120/0/900/640` | **`$0.009150`** | `$0.009150` | **1.0000×** | ✅ Exact (`from_gemini` merges `candidates+thoughts` into `output_tokens`) |
| `generate/cached` | `agento11y SDK (OTel span + record=true)` | 1 / 1 | AO span: `2006/1920/300/0(incl)`; GEN: `2006/1920/300/0` | **`$0.003348`** | `$0.003348` | **1.0001×** | ✅ Exact |

### 3.4 Synthetic OTel Mechanism Probes (10 Single-Variable Controls)

| Probe Slug | Construction | Spans Sent | Server Cost | Verification Result |
|---|---|---:|---:|---|
| `probe-no-record` | Standard `gpt-5` OTel span, **no** `agento11y.record` | 1 | **NONE (0)** | ✅ Not ingested into Agent Observability without opt-in |
| `probe-span-record-only` | No resource flag; only span sets `agento11y.record=True` | 1 | **`$0.003348`** | ✅ Per-span opt-in works |
| `probe-span-record-false` | Resource sets `"true"`; span sets `agento11y.record=False` | 1 | **NONE (0)** | ✅ Per-span opt-out excludes the span cleanly |
| `probe-anth-dot-cw-nosem` | `claude-sonnet-4-5`, `input=1937`, **`cache_write.input_tokens=1900`**, no `semantics` | 1 | **`$0.008901`** | ✅ Recognizes new OTel GenAI spec name `cache_write.input_tokens`; defaults to inclusive subtraction |
| `probe-anth-dot-cw-incl` | Same + `gen_ai.token.semantics="inclusive"` | 1 | **`$0.008901`** | ✅ Identical result |
| `probe-anth-creation-nosem` | `claude-sonnet-4-5`, `input=1937`, **`cache_creation.input_tokens=1900`**, no `semantics` | 1 | **`$0.008901`** | ✅ Accepts legacy semantic convention name `cache_creation.input_tokens` (still used by OpenLLMetry/OpenLIT) |
| `probe-anth-under-cw-incl` | `claude-sonnet-4-5`, `input=1937`, **`cache_write_input_tokens=1900`** + `inclusive` | 1 | **`$0.008901`** | ✅ Accepts `agento11y` SDK's underscored `cache_write_input_tokens` |
| `probe-anth-1h-ttl` | Same + `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900` | 1 | **`$0.008901`** | ❌ Ignores private 1h TTL field; bills at 5m rate `$3.75/M` (0.6755×) |
| `probe-dup-parent-child` | 2 identical `gpt-5` spans (parent + child) in one trace | 2 | **`$0.006696`** | ❌ **Parent-child duplicates not deduplicated** (`$0.003348 × 2 = 2.0000×`) |
| `probe-dup-two-traces` | 2 identical `gpt-5` spans in 2 separate traces | 2 | **`$0.006696`** | ❌ **Dual-root duplicates not deduplicated** (`$0.003348 × 2 = 2.0000×`) |

---

## 4. Findings

### Finding 1: Agent Observability Does Not Deduplicate Parent-Child or Dual-Root Duplicate Spans — Server Cost Doubles (measured; Billing Quota Impact inferred)
- **Both parent-child and dual-root duplicates bill 2×**: Synthetic probes `probe-dup-parent-child` (parent + child in one trace) and `probe-dup-two-traces` (two separate traces) both recorded **`$0.006696`** in `agento11y_generation_cost_usd_total` (exactly **2.0000×** the single-span cost `$0.003348`). (Note: this test only covered parent-child and dual-root duplicates with distinct `span_id`s; re-sending the exact same `trace_id+span_id` was **not tested**. Official docs already warn that duplicate opt-in creates duplicate records: *"Don't opt in calls that the Agent Observability SDK already exports as generations, because you can create duplicate records."* This is documented behavior, not a hidden defect.)
- **OpenLLMetry and OpenLIT double across the board by default**: With `anthropic==2.15.0` native SDK spans enabled by default, all 5 OpenLLMetry Anthropic scenarios billed 2× (`2.0000×`–`2.0060×`, or `1.3511×` on 1h cache write when combined with 5m pricing). OpenLIT parent-child spans also billed twice (`1.9526×`–`2.0000×`).
- **Measured under a non-documented path**: Because our token lacked `sigil:write`, we did not use the SDK's `generations:export` endpoint. Instead, we added resource-level `agento11y.record=true` to the OTel spans emitted by the SDK (official docs explicitly warn this can create duplicate records). Under this setup, the built-in OTel span (`com.anthropic.sdk.python`) from `anthropic==1.17.0` (pinned by `agento11y-anthropic==0.23.0`) was also ingested, producing 2 separate root spans per call and **2.0000×** server cost (`anth-aosdk-cw`: `$0.017802` vs. `$0.008901` truth). Whether the native SDK `generations:export` path duplicates calls was **not tested**.
- **Billing quota impact (inferred)**: The cost metric is measured at 2×. Per the documented generation definition (each exported call counts as 1 generation), duplicate spans likely consume 2× generation quota as well. The billing rate metric `grafanacloud_agent_observability_instance_generation_items_per_second` integrates to ~63 over a 2-day window (including smoke and debug traffic; high latency, sparse sampling), consistent with non-deduplication, but too coarse to serve as quantitative evidence.

### Finding 2: Server OTel Pricer Recognizes All Three `cache_write` Key Names and Subtracts Cache as OTel-Inclusive by Default, but OpenLIT's Exclusive Reporting Clamps All Fresh Input Cost to Zero (measured)
- **Positive result**: Unlike ClickStack, OpenObserve, and Opik, Grafana Agent Observability's OTel ingest recognizes the new OTel GenAI spec name `gen_ai.usage.cache_write.input_tokens`, the legacy semantic convention name `gen_ai.usage.cache_creation.input_tokens` (still used by OpenLLMetry/OpenLIT), and its own SDK's underscored `gen_ai.usage.cache_write_input_tokens`. It also prices `gcp.gen_ai` / `gemini` and `generateText` / `streamText` properly. Single-span scenarios for Anthropic 5m cache, OpenAI cache/reasoning, and Gemini thinking all hit **1.0000×–1.0001×** (6-decimal micro-dollar rounding).
- **Compounding effect with OpenLIT (#18)**: The server defaults to `fresh_input = max(0, input_tokens - cache_read - cache_write)` on OTel spans even without `gen_ai.token.semantics`. When OpenLIT reports Anthropic's raw exclusive counts (`input_tokens=37, cache_creation=1900` in `anth-olit-nootel-cw`, or `input_tokens=41, cache_read=1900, cache_creation=13` in `anth-olit-nootel-cr`), the server clamps `fresh_input` to `0`, dropping 100% of uncached input cost (`$0.008790` vs. `$0.008901`, an exact `37 × $3/M = $0.000111` loss; `$0.002464` vs. `$0.002587`, an exact `41 × $3/M = $0.000123` loss). **Inferred**: In production workloads with long user prompts over a cached system prompt (high fresh-input share), pairing OpenLIT with OTel ingestion will materially undercount input cost.

### Finding 3: No Anthropic 1-Hour Cache Write Rate; All Paths Bill at the 5-Minute Rate (−32.45%) (measured)
- In the server catalog price metric `agento11y_model_price_usd_per_1k_tokens`, `claude-sonnet-4-5` has only one `cache_write = $3.75/M` (5m, 1.25×) entry and no 1-hour cache write entry (2× = `$6.00/M`).
- Across `openllmetry`, native `anthropic` SDK spans (with private attribute `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`), synthetic probe `probe-anth-1h-ttl`, and `agento11y SDK (OTel span + record=true)`, every span's 1-hour cache write is priced at the 5m rate. Single-span paths bill **`$0.008901`** (truth `$0.013176`, **0.6755×**, **−32.45%**). Dual-span paths (default OpenLLMetry, `agento11y` SDK) compound with 2× duplication to `$0.017802` (`1.3511×`). **Attribution split**: OpenLLMetry, OpenInference, and OpenLIT spans carry no TTL information (and OTel semconv has no standard attribute for 1h writes), so the server cannot distinguish them; underbilling on those paths stems from the instrumentation layer. Evidence attributable to the server is the missing 1h catalog rate and the server ignoring the private 1h attribute `anthropic.usage.cache_creation.ephemeral_1h_input_tokens` on `sdk_only` and `probe-anth-1h-ttl`.
- Source check: `agento11y==0.23.0`'s `agento11y/usage.py:from_anthropic()` does not read `cache_creation.ephemeral_1h_input_tokens` or `output_tokens_details.thinking_tokens` (`Generation.usage.reasoning_tokens` measured `0` in `anth-aosdk-think`).

### Finding 4: OpenInference Semantic Conventions Are Completely Unrecognized (0 Cost, 0 Ingest Across All 9 Scenarios) (measured)
- Across all 9 OpenInference scenarios (5 Anthropic + 3 OpenAI + 1 Gemini), even with resource attribute `agento11y.record="true"` set and 1/1 spans stored in Tempo, Agent Observability returned **0 cost series** (completely ignored).
- Clear cause (measured): OpenInference writes only `llm.provider`, `llm.model_name`, and `llm.token_count.*`, omitting the required `gen_ai.operation.name`, `gen_ai.provider.name`, and `gen_ai.request.model` attributes.

### Finding 5: Three Inconsistencies and Limitations in Grafana's `agento11y` Python SDK (`0.23.0`) (measured + Source Check)
1. **Inconsistent SDK behavior: Chat Completions / Messages streams do not extract usage from chunks when given only `events` (unlike Responses streams), losing all tokens and cost**:
   - Source check: `_chat_from_stream()` in `agento11y_openai/provider.py` and `_messages_from_stream()` in `agento11y_anthropic/provider.py` do not extract usage from `events` when the caller passes only `events` without `final_response` (`StreamSummary` provides a `final_response` field). By contrast, Responses streaming in the same file calls `_find_responses_final_from_events()` to recover the final response from `events`.
   - Measured: In `oai-aosdk-strusg`, even with `stream_options={"include_usage": True}` and the mock returning full `usage` on the final chunk, passing only `events` yields all **`0`** in `Generation.usage`, no token attributes on the OTel span, and **`NONE (0)`** server cost. `anth-aosdk-streamevt` (`messages.create(stream=True)` with `events` only) is likewise all `0` (passing `messages.stream(...).get_final_message()` as `final_response` avoids this).
2. **Dependencies hard-pin old major LLM SDK versions**:
   - `agento11y-anthropic==0.23.0` pins `anthropic<2,>=0.79.0` (installs `1.17.0`), `agento11y-openai==0.23.0` pins `openai<3,>=1.66.0` (installs `2.54.0`), and `agento11y-gemini==0.23.0` pins `google-genai<2` (installs `1.75.0`; the gemini upper bound was observed in the original environment and not re-verified in review). These conflict with current 2.x/3.x SDKs.
3. **Anthropic `thinking_tokens` dropped**:
   - `from_anthropic()` does not read `output_tokens_details.thinking_tokens`. In `anth-aosdk-think`, `Generation.usage.reasoning_tokens` is `0` (total `output_tokens=800` and cost are unaffected, but the thinking breakdown is lost).

### Finding 6: Upstream Propagation for OpenAI Streams Without `include_usage` and Gemini Thinking (measured)
- **OpenAI streams without `include_usage`**: Agent Observability **does not estimate** missing usage (`oai-ollm-nousg` and `oai-aosdk-nousg` both produce 0 cost), avoiding fabricated bills. With **OpenLIT** upstream, however, OpenLIT's fabricated `input=4359, output=5` is billed directly at full uncached rates for **`$0.005499`** (**1.643×** the `$0.003348` cached truth), with no estimate marker.
- **Gemini thinking**: The server does not add `gen_ai.usage.reasoning_tokens` on top of `output_tokens`. Thus `openllmetry` and the `agento11y` SDK (where `output_tokens=900` already includes thoughts) bill accurately (`$0.009150`, `1.0000×`). **OpenLIT** reports only `output_tokens=260` (dropping 640 thoughts), so the server bills **`$0.002750`** (**0.3005×**, **−69.95%**).

### Finding 7: Revisiting the Dropped Content Attributes from `grafana-cloud/RESULT.md` (runtime observation + Independent Re-verification + inferred)
- The cost metric (`$0.003348`) for smoke span `ao-smoke-1796136216` (carrying `agento11y.record=true` and `gen_ai.input.messages` / `gen_ai.output.messages`) is archived in `raw_results.json`. Its Tempo readback missing `gen_ai.input.messages` / `gen_ai.output.messages` is a **runtime observation, unarchived** (however, independent review re-ran an OpenLLMetry scenario and independently measured that `gen_ai.input.messages` was sent by the client and absent on Tempo readback).
- The plugin frontend `module.js` text (*"Agent Observability stores message text with each generation: system prompt, input and output messages, and tool definitions... Tempo spans can carry only metadata"*) is a **runtime observation, unarchived, not re-verified in review**. Taken together, it is **inferred** that the Grafana Cloud OTLP gateway strips all 4 OTel GenAI content attributes before storing spans in Tempo (to keep large text/PII out of Tempo) and routes them to Agent Observability storage when `agento11y.record=true` is set. Because Viewer permissions prevented querying the `conversations` API, "message bodies are stored in Agent Observability" remains **inferred**.

---

## 5. Limits of the Test

1. **Viewer token lacks plugin Conversation API read permissions**: `GRAFANA_READ_TOKEN` belongs to a `Viewer`-role service account. Runtime observations (unarchived, not re-verified in review) showed it lacks `grafana-agento11y-app.data:read` and `conversations:read` (requests to `/api/plugins/grafana-agento11y-app/resources/query/{conversations,model-cards,settings}` returned HTTP 403). We therefore could not read back per-generation conversation JSON or message bodies stored inside Agent Observability, and relied on `grafanacloud-prom` (`agento11y_generation_cost_usd_total`, `agento11y_model_price_usd_per_1k_tokens`), `grafanacloud-traces` (Tempo), and `grafanacloud-usage` for server pricing, catalog rates, span attributes, and billing-rate snapshots.
2. **OTLP token lacks `sigil:write` scope and SDK rows use a non-documented path**: Runtime observations (unarchived, not re-verified in review) showed `GRAFANA_OTLP_TOKEN` receives HTTP 401 (`invalid scope requested`) from native `POST https://agento11y-prod-ca-east-0.grafana.net/api/v1/generations:export`. Accordingly, all cloud cost measurements for `agento11y SDK` rows in Tables 3.1 / 3.2 / 3.3 used resource-level `agento11y.record=true` — **a path explicitly discouraged by official documentation** (docs warn not to OTel opt-in calls already exported by the SDK) — and reflect only how the server prices OTel spans emitted by the SDK. Native `Generation` payloads were verified only via an in-memory exporter; **pricing and deduplication on the native `generations:export` path were not tested**.
3. **Identical `trace_id+span_id` re-delivery not tested**: Duplicate-span tests covered parent-child and dual-root spans with distinct `span_id`s, not re-delivery of the exact same `trace_id+span_id`.
4. **Frontend UI and Evaluations/Guards not tested**: We did not inspect the Agent Observability UI in a browser or enable LLM-based evaluations or guards (to avoid consuming the system-initiated token pool).
5. **Large payloads and OTLP gateway limits not re-tested**: OTLP gateway payload limits, UTF-8 truncation, and rate limits were already measured in [`../grafana-cloud/RESULT.md`](../grafana-cloud/RESULT.md). This test focused on Agent Observability billing quotas, ingestion mechanics, token/cost accuracy, and duplicate-span behavior.

---

## 6. Reproduction Scripts and Raw Outputs

All files are in `industry/grafana-agent-o11y/`:
- [`overrides.txt`](overrides.txt): Package overrides forcing latest provider SDKs for OpenLIT (`anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1`)
- [`ao_common.py`](ao_common.py): In-memory credential and instance configuration loader (reads `GRAFANA_OTLP_TOKEN`, `GRAFANA_READ_TOKEN`, `GRAFANA_INSTANCE_ID`, `GRAFANA_URL` from `~/.tracecheck-secrets/grafana.env` or environment variables; no hardcoded account identifiers), plus OTLP/Grafana API and PromQL/Tempo query helpers (local mock ports `46011–46013`)
- [`run_one.py`](run_one.py): Isolated single-scenario runner (supports `openllmetry` / `openinference` / `openlit` / `sdk_only` / `agento11y`)
- [`test_matrix.py`](test_matrix.py): Batch runner and cloud readback script for 47 scenarios + 10 probes (updated to invoke `uv run --no-project --with …` directly and auto-create a temporary `--override` venv for OpenLIT as needed; no hardcoded `/tmp` paths)
- [`analyze.py`](analyze.py): Offline analysis script computing catalog prices, measured costs, and ground-truth comparisons from `raw_results.json`
- [`raw_results.json`](raw_results.json): Redacted raw sent/readback dataset for the full run (`run_id=1201095120`; no credentials, account IDs, or local absolute paths)

### Reproduction Steps

1. Write account configuration to `~/.tracecheck-secrets/grafana.env` (read locally only; never commit):
   ```sh
   GRAFANA_INSTANCE_ID="<instance-id>"
   GRAFANA_URL="https://<stack>.grafana.net"
   GRAFANA_OTLP_TOKEN="<otlp-traces-write-token>"
   GRAFANA_READ_TOKEN="<viewer-service-account-token>"
   # If your stack is not in prod-ca-east-0, also set:
   # GRAFANA_OTLP_BASE="https://otlp-gateway-<region>.grafana.net/otlp"
   ```
2. Recompute all numbers in this report offline (no external calls):
   ```sh
   python3 industry/grafana-agent-o11y/analyze.py
   ```
3. Re-run the full matrix from the repository root (automatically launches isolated environments with `uv run --no-project --with …` and creates a temporary `--override` venv for OpenLIT; **writes ~65 qualifying generations to the configured Grafana Cloud stack**):
   ```sh
   python3 industry/grafana-agent-o11y/test_matrix.py
   ```
4. To reproduce individual scenarios per stack (matching the tested package versions; start `mock_anthropic.py`, `mock_openai.py`, and `mock_gemini.py` from the repository root on local ports 46011/46012/46013 first — `test_matrix.py` starts them automatically, `run_one.py` does not):
   ```sh
   # OpenLLMetry / sdk_only
   uv run --no-project \
     --with anthropic==2.15.0 --with openai==3.61.0 --with google-genai==3.6.1 \
     --with opentelemetry-sdk==1.45.3 --with opentelemetry-exporter-otlp-proto-http==1.45.3 \
     --with opentelemetry-instrumentation-anthropic==0.63.1 \
     --with opentelemetry-instrumentation-openai==0.63.1 \
     --with opentelemetry-instrumentation-google-generativeai==0.63.1 \
     python industry/grafana-agent-o11y/run_one.py anthropic openllmetry create/cache_write http://127.0.0.1:46011 ao-manual-cw

   # OpenInference
   uv run --no-project \
     --with anthropic==2.15.0 --with openai==3.61.0 --with google-genai==3.6.1 \
     --with opentelemetry-sdk==1.45.3 --with opentelemetry-exporter-otlp-proto-http==1.45.3 \
     --with openinference-instrumentation-anthropic==3.3.9 \
     --with openinference-instrumentation-openai==0.1.77 \
     --with openinference-instrumentation-google-genai==1.6.7 \
     python industry/grafana-agent-o11y/run_one.py anthropic openinference create/cache_read http://127.0.0.1:46011 ao-manual-oinf

   # OpenLIT (requires --override to bypass old SDK upper bounds)
   uv venv .venv-ao-openlit
   uv pip install --python .venv-ao-openlit/bin/python \
     --override industry/grafana-agent-o11y/overrides.txt \
     openlit==1.45.0 anthropic==2.15.0 openai==3.61.0 google-genai==3.6.1 \
     opentelemetry-sdk==1.45.3 opentelemetry-exporter-otlp-proto-http==1.45.3
   .venv-ao-openlit/bin/python industry/grafana-agent-o11y/run_one.py anthropic openlit create/cache_write http://127.0.0.1:46011 ao-manual-olit
   # To reuse this venv for the full matrix (writes ~65 generations to the configured Grafana Cloud stack):
   # AGENTO11Y_OPENLIT_PYTHON=.venv-ao-openlit/bin/python python3 industry/grafana-agent-o11y/test_matrix.py

   # agento11y Python SDK
   uv run --no-project \
     --with anthropic==1.17.0 --with openai==2.54.0 --with google-genai==1.75.0 \
     --with agento11y==0.23.0 --with agento11y-anthropic==0.23.0 \
     --with agento11y-openai==0.23.0 --with agento11y-gemini==0.23.0 \
     --with opentelemetry-sdk==1.45.3 --with opentelemetry-exporter-otlp-proto-http==1.45.3 \
     python industry/grafana-agent-o11y/run_one.py openai agento11y chat_stream_usage/cached http://127.0.0.1:46012 ao-manual-aosdk
   ```
