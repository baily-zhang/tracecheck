# tracecheck

**Does your LLM observability report the right tokens and cost?** tracecheck runs real SDK calls against mock provider APIs that return token counts we choose, captures the spans each instrumentation library produces, and checks them against that ground truth, then follows the spans into real backends (Phoenix, Langfuse, an OTel Collector) to see what they bill.

No real API calls, no cost. Needs [uv](https://docs.astral.sh/uv/); backend tests also need Docker.

English | [中文](README.zh-CN.md)

**Covered:** Anthropic, OpenAI (Chat Completions + Responses), Gemini (google-genai) × OpenLLMetry, OpenInference, OpenLIT, the OTel contrib instrumentations and the Anthropic SDK's built-in tracing; LangChain / LangGraph; streaming, prompt caching (incl. 1-hour TTL), reasoning tokens, concurrency, early stream exit, large payloads, old versions.

**48 findings documented so far:**

| # | Finding (tested on 2026-11-29/30 releases) | Upstream |
|---|---|---|
| 1 | The Anthropic SDK traces itself by default since 1.14.0; with OpenLLMetry on top every call has two usage spans, so per-trace cost doubles | [openllmetry#4700](https://github.com/traceloop/openllmetry/issues/4700) |
| 2 | OpenLLMetry adds the streaming placeholder output token (+1 per streamed call) | [openllmetry PR #4377](https://github.com/traceloop/openllmetry/pull/4377) |
| 3 | OpenLLMetry writes `gen_ai.usage.cache_creation.input_tokens` instead of the spec's `cache_write`; spec-only parsers miss cache writes (0.84×) | fix PR [openllmetry#4771](https://github.com/traceloop/openllmetry/pull/4771) |
| 4 | OpenLLMetry records no Anthropic reasoning tokens | [openllmetry#4458](https://github.com/traceloop/openllmetry/issues/4458) |
| 5 | Fresh self-hosted Langfuse can price everything at $0 forever (worker starts before migrations) | [langfuse#19493](https://github.com/langfuse/langfuse/issues/19493) |
| 6 | LangChain/LangGraph: every instrumentor setup double counts (provider span is a sibling, not a child) | — |
| 7 | OpenInference's Anthropic span has no usage when streaming through LangChain | — |
| 8 | 1-hour cache writes priced at the 5-minute rate (semconv has no TTL field); only Langfuse reads the SDK's private TTL attributes | [openinference#4462](https://github.com/Arize-ai/openinference/issues/4462) |
| 9 | OpenLLMetry never ends a stream's span if the consumer stops early or the stream fails, so the call disappears | [openllmetry#4536](https://github.com/traceloop/openllmetry/issues/4536) |
| 10 | Spans over 4 MiB are rejected over gRPC; with a batch processor small neighbouring calls are lost too | — |
| 11 | Correctness depends on instrumentor × SDK version: SDK upgrades silently double counts, crash startup, or disable tracing | — |
| 12 | OTel contrib `openai-v2` 2.4b0 (now deprecated, renamed `opentelemetry-instrumentation-genai-openai`) fails to import with openai ≥ 3.0 (httpx → httpx2) and util-genai ≥ 1.2b0, and records no cache/reasoning/Responses API | [genai#997](https://github.com/open-telemetry/opentelemetry-python-genai/issues/997), [contrib#4953](https://github.com/open-telemetry/opentelemetry-python-contrib/issues/4953) |
| 13 | OpenAI streams without `include_usage` carry no usage; instrumentors record nothing, cost shows $0 | — |
| 14 | Langfuse bills OpenAI reasoning tokens twice (1.7×) when they arrive as OpenLLMetry's `gen_ai.usage.reasoning_tokens`; correct with the spec name | [langfuse#21199](https://github.com/langfuse/langfuse/issues/21199); fix in open PR [langfuse#16664](https://github.com/langfuse/langfuse/pull/16664) |
| 15 | OTel google-genai instrumentation 1.3b0 declares `google-genai<3` and instruments nothing on 3.x | fixed on main ([genai#1068](https://github.com/open-telemetry/opentelemetry-python-genai/pull/1068)), not released yet ([genai#1148](https://github.com/open-telemetry/opentelemetry-python-genai/issues/1148)) |
| 16 | Langfuse adds the spec's per-modality sub-counts into total tokens (2.7×) | [langfuse#18588](https://github.com/langfuse/langfuse/issues/18588) (added an end-to-end repro) |
| 17 | OpenLIT pins `anthropic<1.0` / `openai<3.0` (downgrades SDKs); on current SDKs it duplicates the Anthropic SDK's own span. Grafana Cloud AI Observability is built on OpenLIT | [openlit#2050](https://github.com/openlit/openlit/issues/2050) |
| 18 | OpenLIT's Anthropic `input_tokens` excludes cached tokens (spec: SHOULD include): Phoenix 0.79×, Langfuse 0.81×, spec-only parser negative | [openlit#1752](https://github.com/openlit/openlit/issues/1752) |
| 19 | OpenLIT estimates missing OpenAI stream usage as characters ÷ 2 and reports it as real usage (2.4× the true count, no flag) | [openlit#2051](https://github.com/openlit/openlit/issues/2051) |
| 20 | Auto-instrumentation plus a hand-written GenAI span that also carries `gen_ai.usage.*`: Phoenix and Langfuse both bill 2.00× | — |
| 21 | otelcol-contrib default config: gRPC receiver rejects > 4 MiB, a batch is lost whole, and the Collector logs nothing; HTTP receiver default is 20 MiB | — |
| 22 | Mid-sized prompts (20–250 KiB) finishing within one default batch window add up past the Collector's 4 MiB limit and the whole batch is dropped silently; the 100k attribute limit and gzip don't help, a smaller batch size or turning off content capture does | related: [collector#13685](https://github.com/open-telemetry/opentelemetry-collector/issues/13685) |
| 23 | `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT` cuts JSON-encoded content attributes (OpenLLMetry/OpenLIT `gen_ai.input.messages`, OpenInference `input.value`) into unparseable JSON; token counts are unaffected | — |
| 24 | Reverse spec-compat split on Anthropic cache writes: OpenObserve 1.2 and Opik 2.3 recognize OpenLLMetry's non-standard `cache_creation` but ignore the OTel spec's `cache_write` (underbilling Anthropic SDK native spans by 16%, 0.84×); ClickStack 2.47 `/llm` misses both | — |
| 25 | OpenLIT SDK 1.45 drops Gemini `thoughtsTokenCount` from output and cost (0.30× cost, −70%); by default OpenLIT Platform 2.2 computes no server-side costs ($0 for OpenLLMetry/OpenInference, and OpenInference shows no tokens) | — |
| 26 | SigNoz 0.152's built-in AI dashboard double-counts cached tokens in its cache-hit-ratio denominator (`B/(A+B)`), capping hit rate at 50% (showing 49% for an actual 97% hit rate) | — |
| 27 | Grafana Tempo 3.1.1 truncates every attribute at its documented 2,048-byte default, breaking JSON prompts and slicing multi-byte Chinese/emoji mid-character into invalid UTF-8 (`U+FFFD`) and corrupt Parquet even in 3.x monolithic mode; traces > 5 MB are dropped after HTTP 200 | [tempo#8467](https://github.com/grafana/tempo/issues/8467), PR [tempo#8474](https://github.com/grafana/tempo/pull/8474) |
| 28 | Oversized OTLP rejections are invisible in both logs AND `otelcol_receiver_refused_spans_total` (0 on Grafana Alloy 1.22 & SigNoz Collector 0.144.19); OTLP/HTTP 20 MiB batches also drop whole silently (verified on Jaeger, Alloy, ClickStack, SigNoz; gzip verified ineffective on Jaeger, ClickStack, SigNoz) | related: [collector#13685](https://github.com/open-telemetry/opentelemetry-collector/issues/13685) |
| 29 | OpenInference is not universally supported across OTLP backends: Laminar ignores it completely (0 tokens, $0), Opik 2.3.9 leaves `llm.provider` unmapped ($0 across all 24 usage cases), and OpenLIT Platform 2.2 shows empty tokens and $0 | — |
| 30 | MLflow 3.18 `mlflow.anthropic.autolog()` records no streaming usage (documented in docstring, zero runtime warning; `messages.stream()` emits 0 traces) and `mlflow.gemini.autolog()` drops all streaming calls undocumented (0 traces); mixing global OTel with `anthropic.autolog()` doubles cost (2×) | — |
| 31 | OpenObserve 1.2 silently tokenizes and bills spans missing usage (even explicit 0s) with `o200k` and no estimation flag, ignoring cache discounts; explicit `input=0, output=0` produces contradictory `total=1804` with non-zero cost | — |
| 32 | Self-hosted Helicone (`main@9254d10e` built from source) excludes cached tokens from `total_tokens` in both request queries and Metrics (386 vs. 2,306), and Metrics also omits OpenAI reasoning tokens (380 vs. 1,020) | — |
| 33 | AI gateways (LiteLLM 1.111.1, Langfuse AI Gateway 4.88) bill 1h/mixed Claude caching accurately and auto-inject `include_usage` upstream, but LiteLLM's native Gemini streaming OTel spans report $0 cost and `google-genai 3.x` hits 405 on `/v1`; exporting app-side OTel alongside Langfuse Gateway to the same project records 2–3 usage copies (1.68×–3.01× cost) | — |
| 34 | Laminar's `lmnr` 0.9.4 SDK drops `thoughts_token_count` on Gemini streams and Laminar defaults to a 5 MiB OTLP/HTTP limit (rejecting ~12 × 250 KiB batches with 413); Opik's `track_openai` bills $0 against custom `base_url`s without explicit `provider`, and installing `opik 2.3.9` downgrades `openai` to 2.x via `litellm` | — |
| 35 | Pydantic Logfire 6.1 double-counts Anthropic by default (fixable via `suppress_other_instrumentation=True`), omits spec `cache_write`/`reasoning` attributes, and duplicates prompts across 2 streaming spans; OpenLLMetry's OpenAI instrumentation writes `extra_headers` verbatim into `gen_ai.headers` | — |
| 36 | Grafana Agent Observability (OTel ingest with `agento11y.record=true`): single-span billing is accurate across Anthropic 5m cache, OpenAI cache/reasoning, and Gemini thinking (recognizing all three `cache_write` key names), but duplicate opt-in spans (parent-child or dual-root, e.g. Anthropic SDK + OpenLLMetry/OpenLIT) are not deduplicated and bill ~2× (exactly 2.0000× in synthetic probes; docs warn duplicate opt-in creates duplicate records), 1h cache writes are priced at the 5m rate per span (−32.45% on single-span paths, ignoring SDK private 1h attributes), OpenInference spans record 0 cost series, and OpenLIT's exclusive Anthropic `input_tokens` (#18) clamps fresh input to 0 | — |
| 37 | Grafana `agento11y` Python SDK 0.23.0: Chat Completions and Messages streaming helpers drop all usage (0 tokens in the captured `Generation` and on the SDK's own span; 0 cost series in the OpenAI case) when given only `events` without `final_response` even with OpenAI `include_usage=True` (inconsistent with its Responses helper), `from_anthropic()` omits `thinking_tokens` and 1h TTL, and provider packages pin `anthropic<2` and `openai<3` | — |
| 38 | Partial OpenInference mapping on cloud OTLP endpoints (LangSmith 0.19.6, Dash0, W&B Weave) parses total tokens while ignoring `prompt_details.{cache_read,cache_write}` and `completion_details.reasoning`, overbilling cache reads by 2.979× (Anthropic, +197.9%) and 1.645× (OpenAI/Gemini, +64.5%) and underbilling Anthropic 5m/1h cache writes to 0.840× / 0.567× | — |
| 39 | Arize AX's `gen_ai.*` → OpenInference mapper drops all cache and reasoning subfields (2.979× Anthropic / 1.645× OpenAI cache reads per span, compounding with default Anthropic double-spans up to 5.965× streaming and 5.959× `cache_read`), and the server silently estimates and bills missing-usage OpenAI stream spans (`2176 in / 2 out`, `$0.00274` into `costByModel`) with no estimation flag | — |
| 40 | LangSmith 0.16.4 native wrappers: `wrap_anthropic` crashes with `TypeError` (missing `json_bufs`) on `messages.create(stream=True)` with `anthropic 2.16.0` leaving a `$0` `pending` run (`messages.stream()` works and bills 1h cache accurately), while `wrap_gemini` (BETA) omits `thoughtsTokenCount` from `output_tokens`, truncating visible output server-side and underbilling by 28.42% (0.716×) | — |
| 41 | W&B Weave 0.54.1 native SDK omits `thoughts_tokens` from Gemini thinking billing (0.301×, −69.95%), silently misses `google.genai` imported after `weave.init()` due to a `WeaveImportHook` key mismatch (0/3 captured), and drops all usage, cost, and output on `anthropic.Messages.stream()` (0.000×) | — |
| 42 | Datadog `ddtrace 4.17.2` bills non-streaming Anthropic 1h/mixed caching at 1.000× but drops `usage.cache_creation` on streams, falling back to 5m pricing (0.676× / 0.725×), and on OpenAI streams with explicit `include_usage=False` silently estimates tokens client-side marked `cost_estimate_status:success` without cache discounts (7.09× input, 0.742× total cost) | — |
| 43 | New Relic Python APM 14.3.0 reads only Anthropic's non-cached `input_tokens` (0.019×–0.021× input, −97.9% to −98.1%), drops Gemini `thoughts_token_count` and overwrites `totalTokenCount` (0.289× output, 0.373× total), and silently tokenizes missing-usage streams into Message `token_count` with no flag; its `aim-otel` bridge accepts non-standard `reasoning_tokens` while dropping spec `reasoning.output_tokens` and ignores all OpenInference spans | — |
| 44 | Reverse spec-compat split extends to three major cloud OTLP platforms (Braintrust, Datadog, Dash0), which accept legacy `cache_creation.input_tokens` but ignore spec `cache_write.input_tokens` (underbilling Anthropic SDK native spans to 0.840× for 5m and 0.567× for 1h writes); Dash0 also preserves client-set `dash0.gen_ai.usage.cost` verbatim into its PromQL total cost metric | — |
| 45 | Honeycomb OTLP/HTTP returns `HTTP 200` with an empty body for 1.25 MB multi-attribute spans that read back as 0 in the UI ~25 minutes later (in mixed batches surrounding small spans survive while the large span vanishes silently, contradicting docs claiming an error status), and truncates strings at 65,535 B, corrupting 70 KB JSON payloads | — |
| 46 | Langfuse Cloud 4.91.0 reproduces all local OTel defects (#1/#8/#14/#16), its native `langfuse 5.2.0` `@observe(as_type="generation")` wrapping plain `anthropic.Anthropic` double-bills 2.000× via the SDK's default `gen_ai.*` child span, and v3 `/api/public/traces` and `/observations` permanently return `HTTP 410` | — |
| 47 | OpenRouter's normalized `tokens_*` diverges both ways from `native_tokens_*` (0.219×–1.358× prompt, 0.250×–1.190× completion), aborted streams leave clients with no usage while `/api/v1/generation` populates `native_tokens_*` with identical normalized counts and no estimation flag, truncated responses can emit `reasoning_tokens` (1203) > `completion_tokens` (1200), and local OpenLLMetry/OpenInference drop `usage.cost` (with OpenLLMetry also stripping `author/` and dropping streaming reasoning) | — |
| 48 | Cloudflare AI Gateway cache hits record `$0` and zero all gateway REST/GraphQL tokens (including `cachedTokensIn`) while replaying the original `usage` body verbatim to clients (risking client-side double-billing), and GraphQL Analytics intermittently missed 2/24 successful requests at `sampleInterval=1` with no backfill after 29 minutes (not reproduced on a fresh 10/10 gateway) | — |

---

Checks whether LLM instrumentation SDKs report the right token and cost fields.

## Method

1. `mock_anthropic.py`: mock Anthropic API returning `usage` numbers we choose as ground truth.
2. `run_case.py`: runs SDK calls under a given instrumentation and collects spans with an in-memory exporter.
3. `check.py`: computes expected values according to the spec each instrumentation claims to follow (OTel GenAI or OpenInference) and compares field by field.

Each instrumentation runs in its own temporary `uv` environment. Auto-instrumentation globally monkey-patches SDKs, so running them in the same process causes interference.

## Running

```bash
python3 check.py          # print comparison table
python3 check.py --raw    # also print raw span attributes
python3 check_context.py  # concurrency, thread pools, early stream stop/disconnect
python3 check_payload.py  # large payloads: span sizes
python3 backend_payload.py phoenix|phoenix-grpc|langfuse  # whether large spans reach backends
python3 matrix.py [anthropic|openllmetry|openinference]  # old version matrix
python3 check_openai.py [--raw]  # OpenAI provider (Chat Completions + Responses)
python3 backend_openai.py        # OpenAI billing in Phoenix / Langfuse (both backends must be running)
python3 check_gemini.py [--raw]  # Gemini provider (google-genai)
python3 backend_openai.py gemini # Gemini billing in Phoenix / Langfuse
python3 strict_cost.py           # strict OTel GenAI spec-only cost calculator fed spans from each instrumentor
<venv>/bin/python check_manual_span.py  # auto-instrumentation + hand-written GenAI span overlap (needs env with openlit and both backends)
python3 collector/run_experiment.py      # OTel Collector default receive limits (requires docker)
cd ts_sdk && node test_tracing.mts       # Anthropic TypeScript SDK built-in tracing (start mock_anthropic on port 8799 in tracecheck dir first)
```

OpenLIT pins `anthropic<1.0.0` and `openai<3.0.0` in its package dependencies, so `uv run --with openlit` downgrades both SDKs. To test on current SDKs, create a venv with `uv pip install --override` (override file containing `anthropic==2.14.0` and `openai==3.60.0`), then pass `TRACECHECK_PYTHON=<venv>/bin/python` so `check.run()` runs in that environment. Set `TRACECHECK_STACKS=openlit` to run only a specific stack.

Requires `uv`. No real API calls, no cost.

## Findings (2026-11-29, anthropic 2.14.0)

| # | Symptom | Impact | Known? |
|---|---|---|---|
| 1 | Since 1.14.0, the Anthropic SDK has built-in OTel tracing (scope `com.anthropic.sdk.python`), enabled by default. OpenLLMetry (`opentelemetry-instrumentation-anthropic` 0.63.1) does not know this, so every call produces two root spans that both carry tokens | Backends that aggregate tokens or cost per trace **bill 2×** | [openllmetry#4700](https://github.com/traceloop/openllmetry/issues/4700); fix PR [#4703](https://github.com/traceloop/openllmetry/pull/4703) unmerged. Workaround: set `ANTHROPIC_OPEN_TELEMETRY=false` |
| 2 | On streaming calls, OpenLLMetry adds the placeholder `output_tokens` (1) in `message_start` to the cumulative value in `message_delta`, getting 124 instead of 123 | Every streamed call overcounts output tokens by a few tokens | Fix PR [openllmetry#4377](https://github.com/traceloop/openllmetry/pull/4377) opened 2026-07, unmerged |
| 3 | OpenLLMetry's own span uses `gen_ai.usage.cache_creation.input_tokens`; the spec attribute name is `gen_ai.usage.cache_write.input_tokens` | Spec-compliant parsers miss cache write tokens (priced at 1.25× regular input) | No issue found |
| 4 | With extended thinking enabled, OpenLLMetry's span records no reasoning tokens (spec field: `gen_ai.usage.reasoning.output_tokens`); streaming also hits #2 (801 vs 800) | Impossible to see how much output cost went to thinking | [openllmetry#4458](https://github.com/traceloop/openllmetry/issues/4458); fix PR [#4461](https://github.com/traceloop/openllmetry/pull/4461) unmerged |

OpenInference (`openinference-instrumentation-anthropic` 3.3.9) passed all 9 scenarios, including reasoning tokens. It takes over creation of the SDK's native span (patching `_start_api_call_span`), so it produces no duplicate span.

## Framework layer: LangChain (langchain-anthropic 1.7.13, langchain-core 1.8.5)

`python3 check.py --driver langchain` runs 5 scenarios with `ChatAnthropic` `invoke` and `stream`. Each instrumentation is tested in two setups: LangChain instrumentation only, and LangChain + Anthropic instrumentation together. Real applications usually wrap LLM calls in an outer span (an HTTP request or an agent run); `TRACECHECK_OUTER_SPAN=1` simulates this.

**Finding #6: Under LangChain, all four setups double-count, including OpenInference**
- Every call produces 2 spans carrying usage: one at the LangChain layer and one at the underlying SDK layer (either the SDK's native span or the Anthropic instrumentor's span).
- These two spans are **not parent and child**: the LangChain instrumentor does not set its own span as the current context, so the underlying span does not attach under it. Without an outer span, they split into two unrelated traces; with an outer span, they become siblings in the same trace. Either way, backends sum both sets of usage.
- Numbers seen by users (with an outer span; trace count is correct at 5 in all cases):

| Setup | Phoenix cost | Langfuse cost | Langfuse generations |
|---|---|---|---|
| Ground truth | $0.038249 | $0.038249 | 5 |
| OpenLLMetry: LangChain only | ❌ 2.000× | ❌ 2.000× | ❌ 10 |
| OpenLLMetry: LangChain + Anthropic | ❌ 2.000× | ❌ 2.000× | ❌ 10 |
| OpenInference: LangChain only | ❌ 2.000× | ❌ 2.000× | ❌ 10 |
| OpenInference: LangChain + Anthropic | ❌ 1.616× | ❌ 1.616× (2 unbilled) | ❌ 10 |

- Because the trace count is right, this duplication does not show up in the trace list. It only appears in token and cost totals.
- Setting `ANTHROPIC_OPEN_TELEMETRY=false` fixes the first three setups. "OpenInference: LangChain + Anthropic" still emits 2 copies, both from OpenInference's own two instrumentors.
- A quick search found no related issue. Duplication between the SDK native span and the OpenInference Anthropic instrumentor was fixed in [openinference#4119](https://github.com/Arize-ai/openinference/issues/4119), which is a different issue.

**Finding #7: When streaming through LangChain, OpenInference's Anthropic span has no usage**
- Direct SDK streaming works. Streaming through `ChatAnthropic.stream()` produces a span with zero token attributes, appearing in Langfuse as an unbilled generation. Root cause not yet investigated.

**Test harness correction (not a finding): LangChain only reads streaming usage from `message_delta`**
- `langchain-anthropic` intentionally ignores usage in `message_start`, noting in comments that complete usage is reported in `message_delta`. Newer Anthropic API versions repeat cumulative input and cache tokens in `message_delta`, so LangChain scenarios use the `cumulative` format. With the older `output_only` format, LangChain itself records input as 0. Anthropic-compatible proxies or gateways still sending the old format will hit this.
- **Confirmed against the real API** (2026-11-30, anthropic SDK 2.14.0, claude-haiku-4-5, `verify_real_api.py`): `message_delta.usage` contains `input_tokens`, `cache_creation_input_tokens`, and `cache_read_input_tokens` (cumulative values), matching the mock server's `cumulative` format. `message_start.usage.output_tokens` is a placeholder (2 in that run, not always 1), and the final value arrives in `message_delta` (8 in that run). In production, Finding #2 therefore overcounts by whatever the placeholder value is.
- Real `message_start` also includes fields the mock server did not initially have: `cache_creation.ephemeral_5m_input_tokens` and `ephemeral_1h_input_tokens` (two cache TTLs with different prices), `service_tier`, `speed`, and `inference_geo`.

## Framework layer: LangGraph (langgraph 1.2.24, langchain 1.5.2)

`python3 check.py --driver langgraph` runs 4 scenarios:
- A hand-written single-node `StateGraph`;
- A tool-using agent (`langchain.agents.create_agent`, running on LangGraph), called via `invoke`, `stream`, and `ainvoke`.

Each agent run makes two model calls: first to request a tool, second to return the answer. The mock server checks whether the request already contains `tool_result` to decide which step to return, with distinct usage numbers for each step. Multi-call scenarios are aggregated per run: the number of spans carrying usage must equal the number of model calls, and the sum of tokens across spans must equal ground truth.

**Result: Finding #6 also holds under LangGraph**
- Every model call produces 2 spans with usage. One agent run (2 calls) produces 4, doubling total tokens.
- The span tree makes the mechanism clear (OpenLLMetry): under graph node `execute_task model`, the SDK native span and LangChain's `ChatAnthropic.chat` are **siblings**. The graph node sets itself as the current context, so the SDK span attaches to it; LangChain's LLM span does not, so it never becomes the SDK span's parent.
- **No 3× counting**: upper-level spans (graph, node, tool, agent) carry no usage.
- Numbers seen by users (with an outer span):

| Setup | Phoenix cost | Langfuse cost | Langfuse generations |
|---|---|---|---|
| Ground truth | $0.033288 | $0.033288 | 7 |
| OpenLLMetry: LangChain only | ❌ 2.000× | ❌ 2.000× | ❌ 14 |
| OpenLLMetry: LangChain + Anthropic | ❌ 2.000× | ❌ 2.000× | ❌ 14 |
| OpenInference: LangChain only | ❌ 2.000× | ❌ 2.000× | ❌ 14 |
| OpenInference: LangChain + Anthropic | ❌ 1.693× | ❌ 1.693× (2 unbilled) | ❌ 14 |

- **False pass from two canceling bugs**: OpenInference LangChain + Anthropic shows ✅ at the span level on the agent streaming scenario. Its Anthropic span escapes outside the graph into a separate trace and has empty usage (Finding #7), canceling out the duplication. The total happens to match, but fixing either bug alone breaks the result.
- `ANTHROPIC_OPEN_TELEMETRY=false` has the same effect as in LangChain: the first three setups become accurate, while "OpenInference: LangChain + Anthropic" remains 2×.

**Minor issue: OpenInference's LangChain span omits `llm.token_count.total` on non-streaming calls** (present on streaming). Phoenix and Langfuse compute the total themselves, so dashboards are unaffected; this is only a spec deviation.

## 1-hour cache write billing

Anthropic tiers cache write pricing by TTL: 5-minute writes cost 1.25× base input; 1-hour writes cost 2×. For Claude Sonnet 4.5, that is $3.75/M vs $6/M. The API reports the total in `usage.cache_creation_input_tokens` and the breakdown in `usage.cache_creation.ephemeral_5m_input_tokens` / `ephemeral_1h_input_tokens` (appearing only in `message_start`).

`TRACECHECK_ONLY=1h,mixed python3 check.py` runs 3 scenarios: all 1-hour cache writes, mixed 5-minute + 1-hour writes (400 + 1500), and streaming 1-hour cache writes.

**Finding #8: 1-hour cache writes are billed at the 5-minute rate, undercounting cost**
- **Spec gap**: Both OTel GenAI and OpenInference only have a single generic `cache_write` attribute, with no TTL breakdown. Backends receiving only standard attributes cannot compute the right price in principle.
- **Instrumentation layer**: Only the Anthropic SDK's native span records the breakdown, using private attributes `anthropic.usage.cache_creation.ephemeral_{5m,1h}_input_tokens`. OpenLLMetry's own span and OpenInference only record the total, losing TTL information.
- **Backend layer**:

| Instrumentation | Ground truth | Phoenix | Langfuse |
|---|---|---|---|
| OpenInference | $0.038628 | ❌ $0.026703 (0.691×, all billed at 5m rate) | ❌ $0.026703 (0.691×) |
| OpenLLMetry (incl. SDK native span) | $0.038628 | ❌ $0.053421 (1.383×) | ❌ $0.065346 (1.692×) |

  - **Phoenix does not read** the SDK's private attributes: both spans are priced at the 5-minute rate, combined with double counting for 1.383× (overcounting and undercounting mixed together).
  - **Langfuse does read them**: it has `input_cache_creation_5m` and `input_cache_creation_1h` usage fields. The SDK native span is billed accurately (1900 1-hour cache tokens = $0.0114), while OpenLLMetry's own span is still billed at the 5-minute rate. 1.692× = one accurate bill + one 5-minute bill.
- **Two issues in tension**: The SDK native span causes double counting (Finding #1), yet it is the only source carrying TTL data. Disabling it with `ANTHROPIC_OPEN_TELEMETRY=false` fixes double counting, but forces 1-hour cache writes onto the 5-minute rate.
- **Impact**: For the 1-hour cache write portion, cost is undercounted by 37.5% ($3.75 vs $6). Long-running agents and batch workloads tend to use 1-hour caching and are hit hardest.
- Known: [openinference#4462](https://github.com/Arize-ai/openinference/issues/4462) (2026-11-24, unfixed). At the spec level, only a general billing-fields discussion exists ([semconv-genai#503](https://github.com/open-telemetry/semantic-conventions-genai/issues/503)), with no concrete proposal yet. No issue found for Phoenix ignoring the SDK's private attributes.

## Context propagation and stream lifecycle

`python3 check_context.py` runs three groups of scenarios, wrapping each call in an application span (`app.request.N`). Concurrent tasks use distinct scenarios (cache write / cache read / thinking), so misparented spans or cross-talk between concurrent streams show up immediately. Three setups are compared: SDK built-in tracing only, OpenLLMetry, and OpenInference.

The mock server's streaming responses use HTTP/1.1 chunked transfer encoding, matching the real API. Under the earlier HTTP/1.0 server, dropping the connection looked like a normal response end and the SDK raised no error, giving a false result. With chunked transfer, mid-stream disconnects raise `RemoteProtocolError`, matching the real-world error in [anthropic-sdk-python#1470](https://github.com/anthropics/anthropic-sdk-python/issues/1470).

| Scenario | SDK built-in | OpenLLMetry | OpenInference |
|---|---|---|---|
| asyncio 3 concurrent calls (non-streaming / streaming / `stream()` helper) | ✅ | ✅ parenting correct; streaming still has #2's +1 | ✅ |
| Thread pool, without context propagation | ❌ orphan spans | ❌ orphan spans | ❌ orphan spans |
| Thread pool, `contextvars.copy_context()` | ✅ | ✅ | ✅ |
| Early consumer exit (`break`, `with` block, `stream()` helper; 5 sync/async variants) | ✅ | ❌ **span disappears** | ✅ |
| Mid-stream disconnect (sync) | ✅ ERROR | ❌ **span disappears** | ✅ ERROR |
| Mid-stream disconnect (async) | ✅ ERROR | ⚠️ ERROR, but input tokens recorded as 0 | ✅ ERROR |

**asyncio concurrency works.** All three instrumentations attach spans under the right parent span, with no cross-talk between concurrent streams.

**Orphan spans in thread pools are not an instrumentor bug.** OTel stores context in `contextvars`, which `ThreadPoolExecutor` does not copy into worker threads by default. Calls inside worker threads therefore start new traces disconnected from the calling request. Fix this by submitting work with `contextvars.copy_context().run`, or by installing `opentelemetry-instrumentation-threading`. This is a common application pitfall: dashboards fill with unattributed LLM calls, and per-request or per-user cost rollups miss them.

**Finding #9: If a stream is not read to completion, OpenLLMetry drops the entire call**
- OpenLLMetry's stream wrapper only ends its span when the iterator raises `StopIteration` (normal stream completion). `close()`, exiting a `with` block, garbage collection, and mid-stream read errors never end it (see `opentelemetry/instrumentation/anthropic/streaming.py`). An unended span is never exported.
- This is common in real apps: users click "Stop generating", clients disconnect, code exits early after getting what it needs, or networks drop. Input tokens for those calls are already billed (1954 in this test), yet in OpenLLMetry's data the call **does not exist**.
- Another dilemma: here only the SDK native span records the call. Disabling it via `ANTHROPIC_OPEN_TELEMETRY=false` per #1 makes these calls disappear completely.
- On async mid-stream disconnects, OpenLLMetry ends the span and marks it ERROR, but records input tokens as 0, losing the 1954 already received in `message_start`.
- Known: early stop is [openllmetry#4536](https://github.com/traceloop/openllmetry/issues/4536) (2026-10-01); sync mid-stream failure is [openllmetry#4643](https://github.com/traceloop/openllmetry/issues/4643). Fix PRs #4539 and #4705 are unmerged. Similar issues are filed for OpenAI, Google GenAI, and Bedrock instrumentations (#4532, #4555, #4556).

**Minor issue: inconsistent span status on early exit.** Consumer-initiated early stop is not an error. Both the SDK native span and OpenInference sync streams leave status `UNSET`, but OpenInference async streams mark `ERROR` if the caller breaks out without `async with` (inferred: treating `GeneratorExit` during stream finalization as an exception), inflating error-rate dashboards.

## Large payloads

Each scenario sends 3 calls in sequence: small, **large**, small. Large payloads are 100 KB, 2 MB, and 8 MB of text, plus a 3 MB base64 image. First we measure span size at the instrumentation layer (`check_payload.py`), then check whether backends receive them (`backend_payload.py`). Controls compare both OTel span processors: `SimpleSpanProcessor` (synchronous export on span end) and `BatchSpanProcessor` (batches before export; default in `Traceloop.init`, Langfuse SDK, etc.).

**Instrumentation layer: full content written verbatim to spans with no truncation**

| Instrumentation | 8 MB text → span size | 3 MB image → span size | Where content is stored |
|---|---|---|---|
| SDK built-in | 0.2 KB | 0.2 KB | Does not record content |
| OpenLLMetry | 8.0 MB | 3.0 MB (raw base64) | `gen_ai.input.messages` |
| OpenInference | **16.0 MB** | 3.0 MB (raw base64) | Stored **twice**: `input.value` and `llm.input_messages.*` |

- OpenInference has `base64_image_max_length` (default 32000) to redact images. The image is stripped from `llm.input_messages`, but the 3 MB base64 remains intact inside `input.value` (the full JSON request payload). Similar bypasses were reported in google-genai ([openinference#3958](https://github.com/Arize-ai/openinference/issues/3958)) and litellm ([#4206](https://github.com/Arize-ai/openinference/issues/4206)); none found for anthropic.
- Even on small calls, each OpenInference span is 18 KB because the system prompt is also stored twice.

**Backend layer: HTTP receives everything; gRPC drops spans over 4 MiB**

| Transport | Result |
|---|---|
| OTLP/HTTP → Phoenix | ✅ All received; 16 MB span saved intact |
| OTLP/HTTP → Langfuse | ✅ All received; 8 MB input saved intact |
| OTLP/gRPC → Phoenix, Simple processor | ❌ Large span rejected (`larger than max (16019653 vs. 4194304)`); both small calls succeed |
| OTLP/gRPC → Phoenix, **Batch processor** | ❌ **All 3 calls lost**: large and small spans share one batch, whole batch rejected |

**Finding #10: One large request can wipe out tokens and cost for unrelated calls in the same batch**
- gRPC's default receive limit is 4 MiB. Phoenix uses this default, and so does the OTel Collector's OTLP gRPC receiver (`max_recv_msg_size_mib: 4`). Production deployments typically run "app → Collector → backend".
- 4 MiB is small: a 1M-token context is ~4 MB of text; Anthropic allows 5 MB per image and multiple images or PDFs per request. Because OpenInference stores content twice, a 2 MB prompt already sits at the limit (4.02 MB in this test, barely under).
- Loss is **silent**: only an export warning is logged on the app side. The app keeps running; dashboards simply miss calls and cost with no alert.
- With a Batch processor, **all unrelated calls in the same batch** are lost, not just the oversized request.
- With a Simple processor, the failed export retries once before giving up. Because export runs on the caller thread, the LLM call **stalls for ~7 extra seconds** (8.0s vs 1.2s). Retrying an oversize error cannot succeed; the OTLP spec only permits retrying `RESOURCE_EXHAUSTED` when the server signals it is retryable.
- Verified workaround: setting `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000` truncates each attribute to 100k characters in the OTel SDK. Both the 8 MB text and image cases are delivered with exact token counts. Disabling content capture (`TRACELOOP_TRACE_CONTENT=false` for OpenLLMetry, `OPENINFERENCE_HIDE_INPUTS=true` for OpenInference) also works, at the cost of not seeing prompts during debugging.
  - **2026-11-30 correction: this workaround only helps for a single oversized span.** It caps each attribute, not total span size or total batch size. When a batch of mid-sized prompts accumulates past the limit, it fails (measured 0/40); see #22.
- Known: no issue found at the instrumentation layer; OTel Python has an adjacent issue [opentelemetry-python#4533](https://github.com/open-telemetry/opentelemetry-python/issues/4533) (retry behavior on HTTP 413).

**Storage amplification (inferred, not measured)**: Both backends store the full context of every call. Agents resend the entire conversation history on every turn. Prompt caching cuts API cost by 90%, but trace storage does not deduplicate. A 50-turn session with 400 KB average context stores ~20 MB of input alone, doubled under OpenInference. Ingestion-billed observability products (Datadog, Langfuse Cloud, etc.) see bills grow accordingly.

## Old version matrix

`matrix.py` replays 12 SDK scenarios across older releases. Attribute names changed across semconv versions, and renames are not counting errors, so this compares **numbers**: whether input total is right, output is right, reasoning is recorded, and whether each call emits a duplicate SDK native span. Each instrumentor version is tested twice: with its **contemporaneous** `anthropic` SDK (latest release on or before the instrumentor's release date), and with the **latest** `anthropic` SDK (users who upgraded only the SDK).

**Key timeline**

| Date | Event | Consequence |
|---|---|---|
| 2026-05-31 | OpenLLMetry 0.61.0 begins recording streaming usage | Prior versions recorded **no tokens at all** on streaming calls; #2's +1 was present from this release, not a later regression |
| 2026-08-20 | anthropic 1.0.0 removes legacy `resources.completions` | OpenInference 1.x and earlier raise `ModuleNotFoundError` during `instrument()`, crashing app startup. OpenInference 1.1.2 declares `anthropic >= 0.84.0` with no upper bound, so pip does not block it |
| 2026-10-14 | anthropic 1.14.0 adds built-in OTel tracing, on by default | **All** older instrumentor versions begin double-counting (#1). Users who only upgraded the SDK see cost dashboards double |
| 2026-10-23 | OpenInference 3.1.0 adds reasoning tokens | |
| 2026-10-29 | OpenInference 3.2.0 takes over SDK native spans | Double-counting fixed, 15 days after SDK release |
| 2026-11-30 | OpenLLMetry 0.63.1 (latest) | Double-counting still unfixed, 47 days after SDK release |

**OpenLLMetry versions** (contemporaneous / latest anthropic)

| Version | Duplicate span | Input ok | Output ok | Reasoning |
|---|---|---|---|---|
| 0.50.1 | No / 5 non-streaming cases | 5/12 (no streaming usage) | 5/12 | No |
| 0.55.0, 0.60.0 | No / All | 5/12 (no streaming usage) | 5/12 | No |
| 0.61.0 – 0.62.4 | No / All | 12/12 | 5/12 (streaming +1) | No |
| 0.63.1 | All / All | 12/12 | 5/12 (streaming +1) | No |

Cache write attribute name: 0.50.1 used `gen_ai.usage.cache_creation_input_tokens`; 0.55.0 switched to `gen_ai.usage.cache_creation.input_tokens`. Neither is the spec name (#3).

**OpenInference versions** (contemporaneous / latest anthropic)

| Version | Duplicate span | Input & output ok | Reasoning |
|---|---|---|---|
| 1.0.6, 1.1.2 | No / **Startup crash** | 12/12 / — | No |
| 2.1.7, 3.0.3 | No / All | 12/12 | No |
| 3.1.0 | All / All | 12/12 | 3/3 |
| 3.2.0 – 3.3.9 | No / No | 12/12 | 3/3 |

**Finding #11: Upgrading a different package silently changes dashboard numbers**
- Observability correctness depends on the `(instrumentor version × SDK version)` pair, yet the two packages upgrade independently. All three failure modes were measured:
  1. **Silent 2× inflation**: `anthropic >= 1.14.0` with any OpenLLMetry version, or with OpenInference `< 3.2.0`.
  2. **Startup crash**: `anthropic >= 1.0.0` with OpenInference `< 2.0`.
  3. **Silent no-op**: OpenInference 3.3.9 requires `anthropic >= 1.8.0`. On older SDKs it logs one warning and skips instrumentation, emitting 0 spans while the app runs normally. This constraint lives in `instrumentation_dependencies()`, not package install metadata, so pip installs it without complaint.
- Correctness depends entirely on version combinations, and broken combinations fail silently. Teams cannot "install and forget"; they need a regression suite like tracecheck before upgrading either package.
- OpenInference tracked SDK changes much faster (3.2.0 in 15 days) than OpenLLMetry (still unfixed after 47 days).

**Limitation**: Contemporaneous runs only pinned `anthropic` and the instrumentor; `opentelemetry-sdk` and `wrapt` stayed at latest. As a result, OpenLLMetry 0.45.6 (`No module named 'opentelemetry._events'`) and OpenInference 0.1.20 (`wrap_function_wrapper()` argument mismatch) failed to start. That itself shows older instrumentors paired with newer OTel SDK or `wrapt` also crash on startup.

## OpenAI provider (openai 3.60.0)

`mock_openai.py` is a mock OpenAI API implementing both Chat Completions and Responses APIs, with two scenarios: a cached long system prompt (2006 prompt tokens, 1920 cached, 300 output), and a reasoning model (120 prompt tokens, 900 output including 640 reasoning). `check_openai.py` runs 11 scenarios: non-streaming, streaming with `include_usage`, streaming without `include_usage`, Responses non-streaming and streaming, and async.

**OpenAI's cache semantics are the opposite of Anthropic's**: `prompt_tokens` (`input_tokens` in Responses API) **already includes** cached tokens; `cached_tokens` is a subset. The span must report `input = prompt_tokens`, not add cached tokens on top as with Anthropic.

Four setups compared: no instrumentation, OpenLLMetry (`opentelemetry-instrumentation-openai` 0.63.1), OpenInference (`openinference-instrumentation-openai` 0.1.77), and OTel contrib `opentelemetry-instrumentation-openai-v2` 2.4b0.

| Scenario | OpenLLMetry | OpenInference | OTel contrib openai-v2 |
|---|---|---|---|
| Chat non-streaming / streaming / async: input, output, cache | ✅ | ✅ | ⚠️ Input/output ok, **no cache** |
| Chat non-streaming: reasoning | ⚠️ Non-standard name `gen_ai.usage.reasoning_tokens` | ✅ | ❌ Not recorded |
| Chat streaming: reasoning | ❌ Not recorded | ✅ | ❌ Not recorded |
| Responses API non-streaming / streaming | ✅ (reasoning also non-standard name) | ✅ | ❌ **0 spans** |
| Streaming without `include_usage` | No usage | No usage | No usage |

**Good news**:
- None of the three double-adds cached tokens into input; all handle OpenAI's inclusive semantics correctly.
- The OpenAI SDK has no built-in tracing (0 spans without an instrumentor), so there is no Anthropic-style double counting (#1).
- OpenInference passed all 11 scenarios.

**Finding #12: OTel's official OpenAI instrumentation crashes on import with the current SDK**
- `openai 3.0.0` (2026-08-12) switched its HTTP client from `httpx` to `httpx2`, while `openai-v2` still runs `from httpx import URL` in `utils.py`. If nothing else pulls in `httpx`, import raises `ModuleNotFoundError: No module named 'httpx'`.
- After installing `httpx`, a second crash occurs: it depends on `opentelemetry-util-genai>=0.4b0.dev` with no upper bound. `util-genai 1.2b0` removed `opentelemetry.util.genai.instruments` (1.1b0 still works), causing another `ModuleNotFoundError`. `util-genai` must be pinned to the contemporaneous 0.4b0 to run.
- Once running: it records no cache tokens, no reasoning tokens, and 0 spans for the Responses API. `main` already has `patch_responses.py`, but the latest PyPI release is still 2.4b0 from 2026-05-01 (7 months without a release).
- Same class of failure as #11: version pairing determines whether instrumentation works at all. Even the official reference implementation is affected—following OTel docs either crashes startup or drops large parts of the data.
- Known (updated 2026-11-30 after dedup check): this package is deprecated; development moved to [opentelemetry-python-genai](https://github.com/open-telemetry/opentelemetry-python-genai) under the new name `opentelemetry-instrumentation-genai-openai`. The `util-genai` import crash is [genai#997](https://github.com/open-telemetry/opentelemetry-python-genai/issues/997), with maintainer fix PR [contrib#5260](https://github.com/open-telemetry/opentelemetry-python-contrib/pull/5260); the `httpx` import crash was reported in comments on [contrib#4953](https://github.com/open-telemetry/opentelemetry-python-contrib/issues/4953). Missing cache and reasoning were not checked separately.

**Finding #13: OpenAI streams have no usage by default; all three instrumentors silently record nothing**
- Chat Completions streams only include usage when `stream_options={"include_usage": true}` is set; this is not the default. Without it, all three instrumentors emit a span with no token counts, and backends bill $0 with no warning.
- None of the three injects `include_usage` or estimates tokens. OpenLLMetry previously had tiktoken estimation ([openllmetry#2898](https://github.com/traceloop/openllmetry/issues/2898)), which is gone in 0.63.1.
- This is not an instrumentor bug—the API returns no usage. Still, to users it looks like "observability is installed and cost is $0". Tools should at least flag "usage missing" on the span to distinguish it from a true zero.

**OpenLLMetry's reasoning issues**: For non-streaming OpenAI calls, it records reasoning under the non-standard name `gen_ai.usage.reasoning_tokens` instead of the spec name `gen_ai.usage.reasoning.output_tokens`, so spec-compliant backends miss it. For streaming calls it records nothing at all: [openllmetry#4660](https://github.com/traceloop/openllmetry/issues/4660) (2026-10-25, unfixed). By comparison, on Anthropic it records no reasoning at all (#4).

### OpenAI billing in backends

`backend_openai.py` sends each call to both Phoenix and Langfuse simultaneously (two OTLP exporters in one process) and compares the billed cost on both sides. Ground truth uses official OpenAI `gpt-5` pricing, matching Langfuse's built-in table: input $1.25/M, cached input $0.125/M, output $10/M (including reasoning).

OpenAI's two subset semantics are billing traps: `prompt_tokens` includes cached tokens, and `completion_tokens` includes reasoning tokens. If a backend bills input and cache read separately—or output and reasoning separately—without subtracting the subset first, those tokens get billed twice.

| Instrumentation | Scenario | Phoenix | Langfuse |
|---|---|---|---|
| OpenLLMetry | Cache (Chat / Responses, sync / async / streaming) | ✅ | ✅ |
| OpenLLMetry | Reasoning: Chat non-streaming, Responses non-streaming & streaming | ✅ | ❌ **1.699×** |
| OpenLLMetry | Reasoning: Chat streaming | ✅ | ✅ (right by accident; see below) |
| OpenInference | All 8 cases | ✅ | ✅ |
| OTel contrib openai-v2 | Cache | ❌ 1.645× | ❌ 1.645× |
| OTel contrib openai-v2 | Reasoning | ✅ | ✅ |

**Both backends handle inclusive cache semantics correctly**: splitting into 86 full-price input tokens + 1920 cached input tokens. Langfuse subtracts the subset before billing for both OTel and OpenInference attribute names.

**Finding #14: Langfuse + OpenLLMetry double-bills OpenAI reasoning tokens**
- The extra $0.0064 is exactly 640 reasoning tokens × $10/M. Langfuse stores `output: 900` plus `reasoning_tokens: 640`, inflating `total` to 1660 (ground truth: 1020).
- Hand-crafted control spans confirm the cause is the attribute name:
  - Spec name `gen_ai.usage.reasoning.output_tokens`: Langfuse splits into `output 260` + `output_reasoning_tokens 640`; cost is accurate.
  - OpenLLMetry's `gen_ai.usage.reasoning_tokens`: Langfuse does not recognize this name, stores it verbatim as an extra usage type, and **does not subtract it from output**. Its built-in pricing table happens to contain a `reasoning_tokens` price key (81 of 199 models in the upstream default table; the local database shows 207 models, with 8 left over from earlier migrations), so it charges output rate a second time.
  - Phoenix ignores the unknown non-standard attribute and bills everything as output, so its cost happens to be right.
- Each side looks reasonable on its own, yet the combination overbills: OpenLLMetry emits a non-standard name (same class as #3); Langfuse passes through unrecognized `gen_ai.usage.*` fields verbatim; the pricing table assigns that pass-through key a price.
- Provider semantics also conflict: OpenAI reasoning is a **subset** of output, whereas Gemini thinking tokens are billed **in addition to** output. [langfuse#16508](https://github.com/langfuse/langfuse/issues/16508) (2026-08-24) specifically asked to "price reasoning", which is right for Gemini, but applying the same price key to OpenAI data causes double billing. From the attribute name alone, a backend cannot tell whether it is a subset.
- Chat streaming happens to bill accurately only because OpenLLMetry drops reasoning on streams ([openllmetry#4660](https://github.com/traceloop/openllmetry/issues/4660)). **Once #4660 is fixed, streaming calls will start getting double-billed too.** Another pair of canceling bugs.
- Reasoning often dominates output on reasoning models (640/900 here), so the overcharge is large: 1.699× in this test.
- Known (updated 2026-11-30 after dedup check): no issue has reported this double-billing yet, though open PR [langfuse#16664](https://github.com/langfuse/langfuse/pull/16664) treats `reasoning_tokens` as an output subset and fixes it. [#16508](https://github.com/langfuse/langfuse/issues/16508) reported the opposite direction (unpriced reasoning), was auto-closed, and was reopened; its companion PR #16509 adds price fallback without subtraction, which would widen this bug if merged alone.

**Bill impact of OTel contrib's missing cache tokens**: Because it omits cache tokens (#12), both backends bill all 2006 input tokens at full rate, overcharging cached calls by 64.5%. Higher cache hit rates mean larger overcharges.

## Gemini provider (google-genai 3.6.1)

`mock_gemini.py` is a mock Gemini API implementing `generateContent` and `streamGenerateContent`. Scenarios match the OpenAI section: caching (2006 prompt tokens, 1920 cached, 300 output) and thinking (120 prompt tokens, 260 visible output + 640 thinking = 900 billed output tokens). `gemini-2.5-pro` under 200k tokens has the same rates as `gpt-5`, so ground truth is directly comparable across both sections.

**Gemini has a third set of semantics**: `promptTokenCount` includes cached tokens (like OpenAI), but thinking tokens (`thoughtsTokenCount`) are **not** included in `candidatesTokenCount`—they are counted separately (opposite of OpenAI). In the OTel spec, `gen_ai.usage.output_tokens` covers the whole response with reasoning as a subset, so the span must report `output = candidates + thoughts = 900`. Every streaming chunk carries cumulative usage, so summing chunks overcounts.

**Instrumentation layer** (6 scenarios: non-streaming / streaming × cache / thinking, plus async)

| Instrumentation | Result |
|---|---|
| No instrumentation | `google-genai` has no built-in tracing; 0 spans |
| OpenLLMetry (`opentelemetry-instrumentation-google-generativeai` 0.63.1) | ✅ `output` summed accurately to 900; takes final chunk on streams; uses non-standard `gen_ai.usage.reasoning_tokens` again |
| OpenInference (`openinference-instrumentation-google-genai` 1.6.7) | ✅ All accurate |
| OTel contrib (`opentelemetry-instrumentation-google-genai` 1.3b0), google-genai 3.6.1 | ❌ **0 spans** |
| Same, google-genai 2.34.0 | ✅ All accurate; also emits per-modality sub-counts (`gen_ai.usage.text.input_tokens`, etc.) |

All three handle "thoughts outside candidates" accurately and do not sum streaming chunks.

**Finding #15: OTel's official Gemini instrumentation records nothing on the current SDK**
- It declares support only for `google-genai>=1.32.0,<3`, while `google-genai 3.0.0` shipped on 2026-11-06. On 3.x it logs one warning (`... falls outside of that range, so nothing can be instrumented`), skips instrumentation, emits 0 spans, and lets the app keep running.
- Same failure mode as OpenInference's lower bound in #11, hit from the upper bound: a major SDK upgrade silently disables official instrumentation. Combined with #12 for OpenAI, OTel's two main LLM instrumentations either crash on import or record nothing on current SDKs.
- Known (updated 2026-11-30 after dedup check): this package now lives in [opentelemetry-python-genai](https://github.com/open-telemetry/opentelemetry-python-genai); `main` already supports `google-genai` 3.x via [genai#1068](https://github.com/open-telemetry/opentelemetry-python-genai/pull/1068) (merged 2026-11-14), not yet released.

**Backend billing** (`backend_openai.py gemini`, 4 scenarios × 3 instrumentors × Phoenix / Langfuse): **all accurate**, including OpenLLMetry.

**Supplement to #14: double-billing depends on the specific model**
- OpenLLMetry also emits `gen_ai.usage.reasoning_tokens` on Gemini, and Langfuse likewise stores it as an extra `reasoning_tokens` usage entry—**yet this time it does not overcharge**. In Langfuse's built-in pricing table, `gemini-2.5-pro` has no `reasoning_tokens` price key, so that usage is unpriced.
- Models with that key: `gpt-5` family, `o`-series, and several Claude models (81 of 199 models in the upstream default table). Models without it: all Gemini models.
- The same instrumentor and same attribute switch from "accurate" to "+70% overbilled" simply by changing the model. A user seeing a sudden cost jump after switching models would rarely suspect a missing key in a pricing table.

**Finding #16: Langfuse treats spec per-modality sub-counts as extra tokens, inflating total tokens 2.7×**
- The OTel spec (development status) added per-modality sub-counts such as `gen_ai.usage.text.input_tokens` and `gen_ai.usage.text.cache_read.input_tokens`. The spec states they are a breakdown of `input_tokens`, not additional tokens.
- OTel's official Gemini instrumentation emits these fields. Langfuse does not recognize them, stores them as extra usage types, and **adds them into `total`**: cache scenario `total = 6232` vs ground truth `2306` (2.7×); thinking scenario `1140` vs `1020`.
- Cost is unaffected because those keys have no price. Token dashboards, quotas, and alerts are all inflated.
- Same root cause as #14: Langfuse passes through every unrecognized `gen_ai.usage.*` field as an independent, additive usage count. As the spec keeps adding fields (modalities, reasoning, cache writes, ...), every new field becomes a new failure point.
- Known (updated 2026-11-30 after dedup check): [langfuse#18588](https://github.com/langfuse/langfuse/issues/18588) reported the same issue (source-level repro); fix PR [#18679](https://github.com/langfuse/langfuse/pull/18679) is unmerged.

## OpenLIT (openlit 1.45.0)

Motivation: someone on LinkedIn described combining OpenLIT auto-instrumentation with a hand-written OTel GenAI span around every model call. This section tests whether OpenLIT's own usage is accurate and what happens when both span layers overlap. **Everything below is measured** unless noted otherwise.

OpenLIT has no Instrumentor class that accepts a `tracer_provider`. `openlit.init()` instruments every library it finds and reuses any existing global SDK `TracerProvider`, so `run_case.py` configures the provider first and then calls `openlit.init(disable_metrics=True, disable_events=True, disable_batch=True)`.

**Finding #17: Installing OpenLIT downgrades Anthropic and OpenAI SDKs to old major versions**
- The latest `openlit 1.45.0` (released 2026-08-03) pins `anthropic>=0.42.0,<1.0.0` and `openai>=1.92.0,<3.0.0`; `pyproject.toml` on `main` is unchanged. Yet `anthropic 1.0` shipped on 2026-08-20 and `openai 3.0` on 2026-08-12.
- Measured: `uv run --with openlit --with anthropic` resolves `anthropic` to **0.125.0**. Forcing `anthropic==2.14.0` makes `uv` backtrack to `openlit 1.26.0`, whose `tiktoken==0.7.0` dependency fails to build locally. Projects on current SDKs either cannot install OpenLIT or get downgraded to a year-old major SDK version.
- Forcing current SDKs (`anthropic 2.14.0`, `openai 3.60.0`) with `--override` lets OpenLIT run, but it **duplicates the Anthropic SDK's built-in span**, producing 2 token-bearing spans per call just like OpenLLMetry (#1). Under `anthropic 0.125.0` there is no duplication because that SDK version had no built-in tracing.
- Known: no issue found.

**Anthropic** (12 SDK scenarios; identical results on `anthropic 0.125.0` and overridden `2.14.0`, except `2.14.0` adds the duplicate span above)

| Item | Result |
|---|---|
| `gen_ai.usage.input_tokens` | ❌ **Excludes cache**: reports 41 on `cache_read`; spec value is 1954 |
| Cache read | ✅ `gen_ai.usage.cache_read.input_tokens` 1900 |
| Cache write | ❌ Attribute name is `gen_ai.usage.cache_creation.input_tokens`, not spec name (same as #3) |
| Streaming output | ✅ 123, without #2's +1 |
| Reasoning | ❌ Not recorded |
| Legacy streaming format (`message_delta` output-only) | ❌ Cache read becomes 0 (minor impact; real API is cumulative) |

**OpenAI** (11 scenarios; identical in both environments)

| Item | Result |
|---|---|
| Input, output, cache (Chat / Responses, sync / async / streaming) | ✅ |
| Reasoning | ❌ Does not write spec name; source inspection shows Responses writes non-standard `gen_ai.usage.reasoning_tokens` when reasoning > 0 (not measured) |
| Streaming without `include_usage` | ❌ **Estimates tokens itself and reports them as real usage**; see #19 |

**Finding #18: OpenLIT's Anthropic `input_tokens` excludes cached tokens, breaking backends and spec-compliant parsers**
- The OTel spec states `gen_ai.usage.input_tokens` "SHOULD include cached tokens". OpenLIT writes Anthropic's raw `input_tokens` (excluding cache). Its own source comments note this: its internal cost calculator adds cached tokens back, but the span attribute omits them.
- In backends (`anthropic 0.125.0`, no duplicate span, isolating the semantic effect; 5 cache scenarios): Phoenix bills **0.792×** and reports project input tokens as **193 instead of 9719**; Langfuse bills **0.806×**. Both underbill.
- The strict parser below fares worse: it computes uncached input as `41 − 1900 = −1859`, producing a negative cost.
- Known (updated 2026-11-30 after dedup check): [openlit#1752](https://github.com/openlit/openlit/issues/1752) reported the same issue; fix PR [#1754](https://github.com/openlit/openlit/pull/1754) is unmerged.

**Strict spec-only consumer** (`strict_cost.py`)

Motivation: another author built a Rust tool that computes cost purely from OTel GenAI spec fields. We wrote a minimal parser following the same approach (reading only `input_tokens`, `cache_read.input_tokens`, `cache_write.input_tokens`, and `output_tokens`, with no workarounds) and fed it each instrumentor's spans for Anthropic cache scenarios. Pricing uses Claude Sonnet 4.5 (input $3/M, 5-minute cache write $3.75/M, cache read $0.30/M, output $15/M).

| Span source | Cache write | Cache read | Streaming cache read |
|---|---|---|---|
| Anthropic SDK built-in | ✅ | ✅ | ✅ |
| OpenLLMetry's own span | ❌ 0.840× | ❌ 0.996× | ❌ 1.002× |
| OpenInference | ❌ $0 (only `llm.*` fields) | ❌ $0 | ❌ $0 |
| OpenLIT | ❌ 0.200× | ❌ **−1.222× (negative)** | ❌ −1.222× |

- **Impact of #3 on strict parsers measured**: OpenLLMetry's non-standard cache write field is ignored, so 1900 cache-write tokens are billed as regular input at $3 instead of $3.75, giving 0.840×. Phoenix and Langfuse accept the old field name, hiding this (#3).
- OpenInference uses its own `llm.token_count.*` schema, so OTel-only parsers compute $0. That is not an OpenInference bug, but users must know.
- Only the Anthropic SDK's built-in span is billed accurately by a strict spec-only parser.

**Finding #19: When OpenAI streams lack usage, OpenLIT estimates tokens as `chars ÷ 2` and reports them as real usage**
- The other three instrumentors in #13 leave usage empty. OpenLIT instead computes `general_tokens(text) = ceil(len(text) / 2)` and writes the result to `gen_ai.usage.input_tokens` / `output_tokens` with **no flag marking the numbers as estimates**.
- English averages ~4 characters per token, so this systematically overcounts. Here the 8702-character prompt is reported as 4359 input tokens vs 1802 actual via `tiktoken` (`o200k_base`)—a **2.42× overcount**. Output `"mock reply"` is reported as 5 vs 2 actual.
- Estimation also cannot see cache hits, billing cached calls at full rate.
- Upside: cost does not display as $0. Downside: users cannot distinguish real usage from fabricated estimates. A precise-looking wrong number is harder to catch than $0.
- Known: no issue found.

**Finding #20: Auto-instrumentation + hand-written GenAI span both carrying tokens bill 2× on both backends**
- `check_manual_span.py`: OpenLIT auto-instrumentation wrapped by an app-created `chat gpt-5` span that copies `response.usage` into `gen_ai.usage.*` (as described in the LinkedIn post), exported to Phoenix and Langfuse.

| Hand-written span | Phoenix cost | Langfuse cost |
|---|---|---|
| With `gen_ai.usage.*` | ❌ **2.00×** (root span rolls up 4012 input tokens vs 2006 actual) | ❌ **2.00×** (2 GENERATIONs, both billed) |
| Without tokens, operation name + model only (control) | ✅ 1.00× | ✅ 1.00× (hand-written span still typed GENERATION, unbilled) |

- Neither backend deduplicates parent-child spans. If both layers carry tokens, trace-level tokens and cost double.
- Recommendation: do not write `gen_ai.usage.*` on manual business spans (or omit attributes like `gen_ai.operation.name` that mark them as LLM calls); leave token reporting to the instrumentation layer.

## OTel Collector default receive limits (otelcol-contrib 0.166.0)

Motivation: #10 tested Phoenix's gRPC port directly; the Collector's 4 MiB default was only cited from docs. Here we run `otel/opentelemetry-collector-contrib:0.166.0` in Docker with **no `max_recv_msg_size_mib` set** (default config), forwarding to `debug` + `file` exporters to count received spans. We reuse the `payload/text_2m` and `payload/text_8m` "small, large, small" scenarios with OpenInference (which stores content twice, turning an 8 MB prompt into a ~16 MB span).

Run by agy (scripts and raw results in `collector/`: `run_experiment.py`, `RESULT.md`, `raw_results.json`); I spot-checked the two most critical cases and got identical results (marked "re-verified"). **All measured** unless noted otherwise.

| Collector config | Protocol | Processor | Large call | App-side error | Collector received / expected |
|---|---|---|---|---|---|
| Default | gRPC | Simple | 2 MB | None | 3 / 3 |
| Default | gRPC | Simple | 8 MB | `RESOURCE_EXHAUSTED (16019671 vs. 4194304)` | **2 / 3** (large span lost) |
| Default | gRPC | Batch | 2 MB | None | 3 / 3 |
| Default | gRPC | **Batch** | 8 MB | `RESOURCE_EXHAUSTED (16058369 vs. 4194304)` | **0 / 3** (re-verified) |
| `max_recv_msg_size_mib: 64` | gRPC | Simple / Batch | 8 MB | None | 3 / 3 |
| Default | HTTP | Simple / Batch | 2 MB, 8 MB | None | 3 / 3 |

**Finding #21: Under default Collector config, one large request drops the entire batch while the Collector logs zero lines**
- #10 reproduces identically on the Collector: the OTLP gRPC receiver defaults to 4 MiB (4,194,304 bytes). With `BatchSpanProcessor`, one oversized span rejects the small calls sharing its batch. Raising only `max_recv_msg_size_mib` to 64 lets the 8 MB case pass, confirming this default is the cause.
- **Completely silent on the Collector side**: at the default `info` log level, rejected requests produce no `error` or `warn` lines in Collector logs (re-verified: 0 lines). The error returns only to the app-side exporter, which logs a single warning. Operators watching Collector logs and metrics will not see it.
- **The OTLP/HTTP receiver also has a default limit: 20 MiB** (re-verified: 20,971,520 bytes pass the size check; 1 byte more returns `400 http: request body too large`). The 8 MB case passed over HTTP only because ~16 MB is still under 20 MiB.
- Inferred (not tested): over HTTP, a batch whose spans exceed 20 MiB combined (for instance two 8 MB prompts totaling ~32 MB under OpenInference) will also be dropped whole by the Batch processor.
- Production setups typically run "app → Collector → backend". Raising the Collector's limit is not enough—the next hop (gRPC exporter or backend receiver) may enforce its own limit and must be checked hop by hop.

## Anthropic TypeScript SDK built-in tracing (@anthropic-ai/sdk 1.14.0)

Motivation: someone mentioned using "the Anthropic library's built-in OpenTelemetry export" without naming the language. #1 tested Python; this section tests TypeScript. Run by agy (`ts_sdk/test_tracing.mts`, `ts_sdk/RESULT.md`); I checked npm release dates and CHANGELOG and re-ran the test script with identical results. **All measured** unless noted otherwise.

- **Built-in tracing, on by default**. CHANGELOG records "native support for OpenTelemetry tracing" added in **0.134.0 (2026-10-14)**—the exact same day as Python SDK 1.14.0. Versioning then jumped directly from 0.134.0 to 1.0.0 (2026-10-21). `@opentelemetry/api` is a direct dependency.
- Instrumentation scope is `com.anthropic.sdk.typescript`; span name is `anthropic.messages.create`.
- Opt-out: env var `ANTHROPIC_OPEN_TELEMETRY=false` or constructor option `new Anthropic({ openTelemetry: false })`. Measured: 0 spans and no `traceparent` injection once disabled.
- No side effects without a global `TracerProvider`: emits no spans, injects no trace headers, raises no errors.
- **All token attributes are accurate**: `gen_ai.usage.input_tokens` 1954 (inclusive of cache), `cache_read.input_tokens` 1900, `cache_write.input_tokens` 13, `output_tokens` 123. Streaming (cumulative format) uses the final value with no double-addition.
- Conclusion: both Anthropic SDKs trace themselves by default since 2026-10-14. The double-counting risk from #1 therefore also applies to TypeScript projects that register a global `TracerProvider` and add a third-party Anthropic instrumentor. Inferred, not tested: we did not pair it with a JS third-party instrumentor (such as OpenLLMetry-JS).

## Follow-up: cumulative batch overflow and truncated JSON (2026-11-30)

Motivation: discussing #10 and #21 on LinkedIn with a senior OTel community engineer raised two points:
- In production, a **batch** of ordinary-sized prompts adding up past the limit is far more common than a single huge prompt;
- Truncating with `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT` breaks JSON whenever messages are serialized as a single JSON string attribute.

This section tests both points.

Run by agy, reviewed by devin with added counterexamples, and key counterexamples independently re-run by me (marked "re-verified"). Scripts, raw data, and review notes are in `followup_nicolas/`. **Conclusions in this section and `followup_nicolas/REVIEW.md` are authoritative**; `RESULT_A.md` and `RESULT_B.md` contain a few inferred statements corrected during review.

Environment: Collector `otelcol-contrib 0.166.0` default config, OTel Python SDK `1.45.2`, default `BatchSpanProcessor`, OTLP/gRPC.

**Finding #22: A batch of mid-sized prompts accumulating past 4 MiB is dropped whole silently**

| Scenario | Collector received / expected |
|---|---|
| OpenInference, 250 KiB × 10 calls | **0 / 10** |
| OpenInference, 20 KiB (~5k tokens) × 120 calls | **0 / 120** |
| OpenLLMetry, 100 KiB × 40 calls | 80 / 80 (borderline, ~30 KB below limit) |
| OpenLLMetry, 100 KiB × 50 calls | **0 / 100** |
| OpenInference 100 KiB × 40 + `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000` | **0 / 40** (re-verified) |
| OpenInference 250 KiB × 10 + gzip compression | **0 / 10** (Collector checks decompressed size) |
| OpenInference 250 KiB × 10 + `OTEL_BSP_MAX_EXPORT_BATCH_SIZE=5` | 10 / 10 |
| OpenInference 100 KiB × 40 + content capture disabled | 40 / 40 (re-verified) |

- **Trigger**: spans finishing in one process within a single batch window (default 5s, or up to 512 spans) exceed ~4 MiB encoded. Every individual span is well below the limit—the largest is 12% of the limit.
- **Prompts do not need to be large**: ~5k-token prompts hit the limit at ~120 calls under OpenInference (which stores content twice). Inferred (not measured): under sustained traffic, any process generating more than ~0.8 MiB/s of spans will have every batch rejected.
- **The #10 workaround does not stop this**: attribute length limits cap individual attributes only; 40 spans each carrying two 100k-char attributes still total ~8 MB. gzip does not help either, because the Collector enforces the limit on the decompressed size.
- **What works**: lowering `OTEL_BSP_MAX_EXPORT_BATCH_SIZE` (though OTel Python batches by span count, not byte size, so slightly larger prompts overflow again), or **turning off content capture**. Turning off content capture shrinks spans from hundreds of KB to under 1 KB—2 to 3 orders of magnitude smaller.
- Difference from #10: with `SimpleSpanProcessor` (#10), the LLM call stalled for ~7s; here `BatchSpanProcessor` exports on a background thread, so **LLM calls do not slow down**—shutdown just stalls for a few seconds and all data vanishes.
- Collector logs still show zero errors (0 lines). Whether internal Collector metrics count the rejection was not tested here; upstream [collector#13685](https://github.com/open-telemetry/opentelemetry-collector/issues/13685) notes that requests rejected at the gRPC layer do not even record request-size metrics.
- Not tested: accumulation under OTLP/HTTP's 20 MiB limit; whether real traffic fills a batch that fast within 5s (here calls ran serially in 0.1s).

**Finding #23: Truncation slices JSON-encoded content attributes into unparseable JSON**

- `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT` is a plain prefix slice. Any attribute holding a serialized JSON string that exceeds the limit **guaranteed** fails `json.loads` because closing `}` or `]` brackets are cut off. Measured: OpenLLMetry's `gen_ai.input.messages`, OpenInference's `input.value`, and OpenLIT's `gen_ai.input.messages` and `gen_ai.system_instructions` all became invalid JSON at both 100000 and 4096 limits.
- Everything past the cutoff is lost; what gets dropped depends on field order. Here an 8.7 KB system prompt came first, so at limit 4096 the entire user message disappeared. Inferred (not tested): in multi-turn chats, the latest turn sits at the end and is cut first.
- OpenInference's structured attributes (`llm.input_messages.N.message.content`) are plain text truncated individually, so they avoid JSON corruption.
- Token counts are unaffected.
- The limit counts Unicode characters. This test used ASCII English; Chinese characters take up to 3 bytes each, so the same character limit produces more bytes.
- Not tested: how Phoenix and Langfuse render broken JSON in their UIs.

**Overall recommendation**: For most teams, the simplest and safest option is to **disable content capture** (OpenLLMetry `TRACELOOP_TRACE_CONTENT=false`, OpenInference `OPENINFERENCE_HIDE_INPUTS/OUTPUTS=true`, OpenLIT `capture_message_content=False`). It fixes size limits, broken JSON, and sensitive data exposure at once, at the cost of not seeing prompts when debugging. Note that content capture is opt-in in the OTel GenAI spec, yet all three instrumentors tested **enable it by default**.

## Industry sweep (2026-12-01)

Building on Phoenix, Langfuse, and `otelcol-contrib` (#1–#23), we ran a uniform cross-industry sweep ([`industry/PROTOCOL.md`](industry/PROTOCOL.md)) across **15** self-hostable or locally runnable LLM observability backends, trace stores, collectors, AI gateways, and instrumentation SDKs, with independent review and re-runs ([`industry/REVIEW-wave1.md`](industry/REVIEW-wave1.md)–[`REVIEW-wave3.md`](industry/REVIEW-wave3.md)). The table and new findings below (**#24–#35**) **include only review-approved, publishable results**; untested cloud services, Grafana Cloud tested on a user account, and excluded findings are listed in [`industry/SUMMARY.md`](industry/SUMMARY.md).

> Note: All tests used local mock providers with no real API calls and no external account signups. Account-gated cloud services (Datadog, LangSmith, Braintrust, Honeycomb, New Relic, Dash0, Arize AX, W&B Weave, Helicone Cloud, Langfuse Cloud, Portkey Cloud) and real-API services (Cloudflare AI Gateway, OpenRouter, Bedrock, Vertex) were not tested in this sweep. Grafana Cloud was the sole exception: tested on a user-authorized Free Tier account (no real model API calls), re-run in final review, and summarized in `SUMMARY.md` (not counted among the "15 locally run" services below).

### Summary table

| Service | Category | Version | Core findings (review-approved) |
|---|---|---|---|
| **MLflow Tracing** | LLM backend + instrumentation | `3.18.0` | Built-in pricing bills all 3 providers' cache and reasoning accurately out of the box and deduplicates parent-child spans at trace level; OTLP ignores 1h TTL (0.676×) and does not deduplicate sibling/dual-root spans (2×); `anthropic.autolog()` records no streaming usage, `gemini.autolog()` drops all streams (0 traces); accurate `autolog` 1h billing verified only without `litellm` installed |
| **Jaeger v2** | Trace store | `2.23.0` | Preserves all token attributes and large prompts verbatim without truncation (measured 18 MiB); inherits OTel Collector default limits (gRPC 4 MiB / HTTP 20 MiB), drops oversized batches whole, gzip ineffective, 0 server log lines |
| **Grafana Tempo** | Trace store | `3.1.1` | Truncates every attribute at 2048 B by default (documented OOM guard), corrupting all JSON prompts; 3.x monolithic mode also slices Chinese/emoji into invalid UTF-8 and corrupt Parquet; traces > 5 MB return HTTP 200 and are dropped (silent to sender) |
| **Grafana Alloy** | Telemetry collector | `v1.22.0` | Same default receive limits as Collector (gRPC 4 MiB / HTTP 20 MiB), drops oversized batches whole; both logs and `otelcol_receiver_refused_spans_total` stay at 0, visible only in transport status-code metrics |
| **Pydantic Logfire** | 3rd-party instrumentation SDK | `6.1.0` | Duplicates Anthropic SDK native span as parent-child by default (`suppress_other_instrumentation=True` deduplicates); omits spec `cache_write` and `reasoning` (stored only in `gen_ai.usage.raw`); no streaming +1, but splits into 2 spans storing prompts twice; 0 spans on Gemini 3.x (propagated from #15; Logfire Cloud not tested) |
| **Traceloop SDK** | 3rd-party instrumentation SDK | `0.63.1` | Identical token and double-counting behavior to standalone OpenLLMetry, reproducing #1–#4, #8, #9, #14; full auto-instrumentation by default and works on Gemini 3.x; OpenLLMetry OpenAI instrumentation writes `extra_headers` verbatim into `gen_ai.headers` |
| **LiteLLM Proxy** | AI gateway | `1.111.1` | Gateway billing is accurate across the board (Claude 1h/mixed cache, OpenAI cache/reasoning, Gemini thinking) and auto-injects `include_usage` for OpenAI streams (stripping the final chunk for clients); default OTel spans omit cache/reasoning, native Gemini streaming spans bill `$0`, and `google-genai 3.x` hits 405 on default `/v1` |
| **OpenObserve** | LLM backend | `v1.2.0` | Accurate OpenAI/Gemini billing and immune to #14/#16; ignores OTel spec `cache_write` (underbills Anthropic SDK built-in tracing by 16%); bills 1h as 5m, no dedup; silently tokenizes and bills spans with missing usage (even explicit 0s) with no flag |
| **ClickStack / HyperDX** | Full-stack platform + `/llm` | `2.47.0` | Raw ClickHouse table is lossless but stores all attributes as strings; `/llm` SQL (executed in ClickHouse from built frontend artifacts, not UI-rendered) bills OpenAI/Gemini accurately, but ignores both spec `cache_write` and dotted `cache_creation` (0.840×), no 1h, no dedup; built-in Collector keeps 4/20 MiB limits with 0 logs |
| **Helicone (self-hosted)** | AI gateway | `main@9254d10e` (built from source) | Under real response shapes, Claude 1h/mixed cache and OpenAI cache/reasoning costs are accurate; `total_tokens` in both request list and dashboard Metrics excludes cached tokens (386 vs 2306), and Metrics also omits OpenAI reasoning (380 vs 1020); official docker-compose requires patches to start |
| **OpenLIT Platform + SDK** | LLM platform + SDK | Platform `2.2.0` / SDK `1.45.0` | Default platform install computes no server-side cost for third-party instrumentors (OpenLLMetry/OpenInference always `$0`, OpenInference tokens all empty); OpenLIT SDK drops Gemini thinking (cost 0.301×); #18 splits Claude token vs cost panels; receiver limit 32 MiB with 0 logs on reject |
| **SigNoz (self-hosted)** | Full-stack OTel platform | `v0.152.0` / Collector `v0.144.19` | Numeric attributes stored intact in ClickHouse and single-span billing is accurate once prices are loaded (no #14); self-hosted defaults to 0 prices per docs and does not backfill; built-in AI dashboard cache-hit-ratio formula counts cache twice (97% shows as 49%, capped at 50%); Collector drops 4/20 MiB batches whole with blind logs and `refused` metric |
| **Opik (self-hosted)** | LLM platform + SDK | `2.3.9` | Native `track_anthropic` bills 1h/mixed cache accurately (incl. streaming); OpenInference over OTLP leaves `llm.provider` unmapped (`$0` across all 24 scenarios); OTel billing ignores spec `cache_write` (0.840×); `track_openai` bills `$0` on custom `base_url` without `provider`; installing `opik` downgrades `openai` to 2.x via `litellm` |
| **Laminar (self-hosted)** | LLM platform + SDK | `latest` (`d2457055…`) / `lmnr 0.9.4` | Backend ignores OpenInference completely (0 tokens, `$0`); `lmnr` SDK fixes #1/#2/#3/early break, but omits 1h fields (though backend supports them), drops input on mid-stream disconnect, and never reads `thoughts_token_count` on Gemini streams; OTLP/HTTP default limit is only 5 MiB (~12 × 250 KiB rejected whole with 413) |
| **Langfuse AI Gateway** | AI gateway | `4.88.0` | Gateway billing is accurate (Claude 1h/mixed streaming, auto-injects and forwards `include_usage`, preserves input on stream abort); exporting client OTel (even Anthropic SDK built-in tracing alone) to the same Langfuse project records 2–3 usage copies (1.676×–3.006× cost); no native Gemini API support, drops Anthropic thinking breakdown; switching org ingest mode to `NONE` silently stops enforcing existing key budgets |

---

### New findings (#24–#35, review-approved measured results only)

**Finding #24: Multiple backends have "reverse spec compatibility" on Anthropic cache writes—recognizing OpenLLMetry's non-standard name while ignoring the OTel spec name**
- The exact reverse of #3: **OpenObserve 1.2.0** and **Opik 2.3.9** bill OpenLLMetry's non-standard `gen_ai.usage.cache_creation.input_tokens` accurately, yet **do not recognize** the OTel GenAI spec name `gen_ai.usage.cache_write.input_tokens`. **ClickStack 2.47.0 `/llm`** (measured via frontend artifact SQL) recognizes neither, matching only the older underscore spelling and OpenInference.
- Consequence: Anthropic's official Python and TypeScript SDK built-in tracing emits the spec name `cache_write.input_tokens`. Users following #1's advice ("keep only SDK native tracing, drop third-party instrumentors") consistently get cache writes billed as regular input on OpenObserve, Opik, and ClickStack—undercounting cost by **16% (0.840×)**.
- Backend compatibility matrix for Anthropic cache write attribute names (all measured; ClickStack measured via artifact SQL):

| Backend | OTel spec `cache_write.input_tokens` (Anthropic SDK built-in) | OpenLLMetry 0.55+ `cache_creation.input_tokens` | OpenInference `llm.token_count.prompt_details.cache_write` | 1h cache TTL (OTLP path) |
|---|---|---|---|---|
| Phoenix `22.1` / Langfuse `4.88` / MLflow `3.18` / SigNoz `0.152` | ✅ | ✅ | ✅ | Only Langfuse reads SDK private 1h fields; others bill at 5m (0.676×) |
| Laminar (`latest`) | ✅ | ✅ | ❌ (all 0) | Reads only private `...ephemeral_1h` key, not SDK private key (0.676×) |
| OpenObserve `1.2.0` | ❌ (0.840×) | ✅ | ✅ | ❌ (billed at 5m) |
| Opik `2.3.9` | ❌ (0.840×) | ✅ | ❌ (missing `llm.provider`, `$0`) | ❌ (only native `track_anthropic` supports 1h) |
| ClickStack `2.47.0` `/llm` | ❌ (0.840×) | ❌ (0.840×) | ✅ | ❌ (billed at 5m) |

**Finding #25: OpenLIT SDK drops Gemini thinking tokens (−71% output, −70% cost); default OpenLIT Platform computes no server-side costs for third-party instrumentors**
- `openlit==1.45.0` (`google_ai_studio/utils.py`) sets `output_tokens` directly to `candidatesTokenCount` (260) and puts `thoughtsTokenCount` (640) only in the non-standard `gen_ai.usage.reasoning_tokens` attribute, excluding it from output, total tokens, and cost calculation. Identical across all 4 variants (sync/async × streaming/non-streaming): **output reports 260 (ground truth 900, 0.289×), cost reports `$0.00275` (ground truth `$0.00915`, 0.301×, −69.9%)**.
- **OpenLIT Platform 2.2.0** performs no server-side pricing in its default installation and only reads client-supplied `gen_ai.usage.cost`. Sending OpenLLMetry or OpenInference spans to a default OpenLIT Platform always yields **`$0`** (and OpenInference token panels are completely empty). With the OpenLIT SDK, #18 splits the Anthropic token panel (41) from the cost panel (computed on 1954), and #19's fabricated estimates go straight into real total cost.

**Finding #26: SigNoz's built-in AI dashboard double-counts cached tokens in its cache-hit-ratio formula, showing 97% as 49% with a hard 50% ceiling**
- In SigNoz 0.152.0's bundled `AI Observability Overview` dashboard (`system_ai_dashboard.json`), the `Prompt cache hit ratio` panel defines `A = sum(gen_ai.usage.input_tokens)`, `B = sum(gen_ai.usage.cache_read.input_tokens)`, and `F1 = (B / (A + B)) * 100`.
- Yet SigNoz's own span mapper, cost calculator, and the **`Total tokens` panel on the same dashboard** all follow OTel/OpenInference inclusive semantics (`input_tokens` **already includes** cached tokens). With that convention, the denominator `A + B` counts cached tokens twice, capping the ratio at 50%: measured Anthropic `create/cache_read` with **97.2%** actual hit rate returns **49.3%** from Query Builder v5 API, and OpenAI `chat/cached` with **95.7%** actual returns **48.9%**. (Note: for sources using Anthropic's exclusive semantics such as OpenLIT, the formula happens to be right.)
- Also: self-hosted SigNoz ships with no pricing table by default per docs (Cloud includes one), adding prices later does not backfill historical spans, and before initial local onboarding completes, health checks report green while OTLP ports 4317/4318 are closed and drop incoming connections.

**Finding #27: Grafana Tempo 3.1.1 truncates attributes at 2048 bytes by default without UTF-8 safety—breaking all JSON, corrupting Chinese/emoji into invalid UTF-8 and Parquet; traces > 5 MB return HTTP 200 and are dropped (silent to sender)**
- Mirroring #23 (SDK-side truncation), Tempo defaults to `distributor.max_attribute_bytes = 2048` (documented OOM guard; silent to senders, rate-limited warn and metric on server). Measured: 17/17 mock scenarios (with an ~8.7 KB system prompt) had JSON content attributes cut into invalid JSON (inferred: 2048 B is ~500 English tokens, so most production LLM calls trigger this).
- **Addition to upstream [grafana/tempo#8467](https://github.com/grafana/tempo/issues/8467)**: the issue assumed only the Kafka path was affected, but measured Tempo 3.1.1 **monolithic mode (`pushLocal`) also slices raw bytes**: Chinese characters and emoji are split mid-codepoint, the Protobuf API returns invalid UTF-8, the JSON API appends 1–3 `U+FFFD` replacement characters, and reading persisted `data.parquet` with `pyarrow` raises `UnicodeDecodeError` (Tempo's own monolithic query still returns the garbled trace).
- When bypassing single-attribute truncation (e.g., multiple attributes totaling 6.1 MB, exceeding default `max_bytes_per_trace = 5,000,000`), OTLP clients receive **HTTP 200** and the trace is dropped server-side (invisible to sender; server emits a `TRACE_TOO_LARGE` warn and `tempo_discarded_spans_total` metric; `/api/traces/{id}` returns 404, while `/api/v2/traces/{id}` returns **HTTP 200 with an empty trace `{"trace":{},"metrics":{}}`**, easy to confuse with #8467).

**Finding #28: Oversized OTLP transport rejections leave `otelcol_receiver_refused_spans_total` at 0 on Grafana Alloy and SigNoz Collector (upstream otelcol-contrib not tested); OTLP/HTTP 20 MiB batches also drop whole silently**
- Partially answers the untested "do internal Collector metrics count this?" question from #22 (measured on these two distributions; upstream `otelcol-contrib` not tested, inferred identical): **Grafana Alloy v1.22.0** and **SigNoz `signoz-otel-collector v0.144.19`** both show **0** server log lines AND **0** on `otelcol_receiver_refused_spans_total` and `failed` metrics on transport-layer oversize rejection (Alloy only surfaces it via `rpc_server_call_duration_seconds_count` / `http_server_request_duration_seconds_count` status codes; SigNoz's default config does not even expose those two metrics, consistent with [collector#13685](https://github.com/open-telemetry/opentelemetry-collector/issues/13685)).
- Confirms the **OTLP/HTTP 20 MiB** inference from #21/#22: **Jaeger 2.23.0**, **Grafana Alloy v1.22.0**, **ClickStack 2.47.0**, and **SigNoz v0.152.0** all dropped `45 × 250 KiB` (~23.1 MB under OpenInference) over HTTP Batch whole (**0/45**; client gets `400 Bad Request` without retry; 0 server error log lines). Jaeger, ClickStack, and SigNoz also confirmed HTTP + gzip checks decompressed size and does not help (HTTP + gzip not tested on Alloy; see its RESULT Limitation 2).

**Finding #29: OpenInference fails across multiple OTLP backends—all 0 in Laminar, all `$0` in Opik, all empty in OpenLIT Platform**
- Earlier sections noted OpenInference avoided several OpenLLMetry bugs, but the sweep shows it does not work out of the box on several OTLP backends:
  - **Laminar (`app-server:latest`)**: backend source has no OpenInference parsing logic; all scenarios across all three providers silently record `span_type=0`, 0 tokens, and `$0`.
  - **Opik `2.3.9`**: backend implements `fromOpenInference` usage parsing, but `OpenInferenceMappingRules.java` fails to map `llm.provider`, leaving `provider=null` and silently billing all 24 usage scenarios at **`$0`**.
  - **OpenLIT Platform `2.2.0`**: SQL queries only `gen_ai.*`; OpenInference token panels show `None` and cost is **`$0`**.

**Finding #30: MLflow 3.18.0 built-in `autolog()` drops Anthropic and Gemini streaming data; global OTel + `autolog()` triggers a new variant of #1**
- `mlflow.anthropic.autolog()` records `tokenUsage=None` and `cost=None` across all 5 `create(stream=True)` scenarios (its docstring says `"Streaming is not recorded."`, with zero runtime warning and no flag on the span), and emits **0 traces** for `messages.stream()`. `mlflow.gemini.autolog()` emits **0 traces** across all 3 streaming scenarios, with **no mention** in its docstring.
- MLflow's backend deduplicates nested parent-child spans at trace level (1.00×, better than Phoenix/Langfuse #20), but does not deduplicate sibling or separate traces: configuring a global OTel `TracerProvider` exporting to MLflow alongside `mlflow.anthropic.autolog()` emits 2 traces per call (`Messages.create` + Anthropic SDK native span), doubling cost (**2.000×**). (Also: MLflow only exposes OTLP/HTTP, not gRPC, so Collector forwarding requires `otlphttp`; the OTLP path ignores private 1h fields, billing 0.676×.)

**Finding #31: OpenObserve 1.2.0 silently tokenizes and bills missing usage on the backend with no estimation flag**
- Unlike #19 (OpenLIT's client-side `chars ÷ 2` heuristic), OpenObserve runs a real `o200k_base` tokenizer server-side over message text (much closer than `chars ÷ 2`), filling in tokens and billing on OpenAI streams without `include_usage` (#13) and usage-free Anthropic spans. None of its 41 stored fields carries an estimation flag, and it cannot detect cache hits (inferred: real cached traffic is overbilled at full input rate; here the mock reply is 2 tokens, giving 0.679× measured total cost).
- When a span explicitly sends `input_tokens=0, output_tokens=0` along with message bodies, OpenObserve keeps `input=0, output=0` yet still writes estimated `total=1804` and non-zero cost `$0.0022725`, leaving the span internally contradictory.

**Finding #32: Helicone (self-hosted `main@9254d10e`) excludes cached tokens from `total_tokens` in both request queries and Metrics, and Metrics also drops OpenAI reasoning**
- Source inspection (`request.ts:198,281`, `MetricsManager.ts:438,770`) and end-to-end tests confirm: Helicone strips cached tokens from `prompt_tokens` and reasoning from `completion_tokens`, yet request-list `total_tokens` sums only `prompt + completion + reasoning` (omitting cache), while dashboard Metrics sums only `prompt + completion`.
- Result: on the cached OpenAI scenario, both `total_tokens` and Metrics show **386** (actual **2306**, missing 83%); on OpenAI reasoning, request list shows 1020 while Metrics drops to **380** (actual **1020**, missing 63%). Dollar cost (`$0.0033475` / `$0.00915`) is accurate.

**Finding #33: AI gateways (LiteLLM / Langfuse AI Gateway) bill 1h caching accurately and inject `include_usage`, but carry OTel, compatibility, and double-billing traps**
- **Positives**: Both gateways read raw provider responses directly, avoiding the OTel spec gap (#8), and bill Claude 1h/mixed caching and OpenAI caching/reasoning accurately. For OpenAI streams missing `include_usage` (#13), both automatically inject `stream_options.include_usage=true` upstream to bill accurately (LiteLLM strips the final usage chunk before returning to the client; Langfuse AI Gateway passes it through).
- **LiteLLM Proxy `1.111.1`**: Default exported OTel spans carry only `input/output/total` (no cache or reasoning). Native Gemini streaming OTel spans always report **`$0`** cost (`SpendLogs` is accurate; only downstream OTel billing is affected). `google-genai 3.x` defaults to `/v1` and hits **405** (requires `api_version="v1beta"`). Installing `prisma` or `litellm[extra-proxy]` resolves `prisma==0.15.0`, which crashes on missing `prisma.builder` (verified in source + wheel; official Docker image version not checked).
- **Langfuse AI Gateway `4.88.0`** (re-run in final review; client-stack multipliers other than `sdk_only` recomputed from raw JSON): when app-side OTel (even with zero third-party instrumentors—just the Anthropic SDK's built-in tracing) exports to the same Langfuse project, each call writes **2–3 `GENERATION` records** (2.000×–3.000× tokens) and bills **1.676×–3.006×** (OpenAI + OpenLLMetry + #14 reaches **2.699×**; when OpenInference does not inject `traceparent`, the two copies land in separate traces). No native Gemini API support; drops Anthropic `thinking_tokens` breakdown.

**Finding #34: Hidden blind spots in Laminar (`lmnr 0.9.4`) and Opik (`2.3.9`) native integrations, plus Laminar's 5 MiB HTTP receive wall**
- **Laminar**: `lmnr==0.9.4` SDK's Gemini streaming path (`process_stream_chunk`) never reads `thoughts_token_count` (verified in source + measured, regardless of cumulative/incremental chunk semantics). On Anthropic mid-stream disconnects, it keeps the `ERROR` span but zeroes already-received input tokens. Furthermore, Laminar's backend defaults to only **5 MiB** for OTLP/HTTP payloads (4× lower than the Collector's 20 MiB; ~`12 × 250 KiB` OpenInference batches are rejected whole with 413), while gRPC defaults to 25 MiB.
- **Opik**: Native `track_openai` treats the hostname as the provider whenever `base_url` is a non-official domain (e.g., an internal proxy or self-hosted gateway) and `provider="openai"` is not explicitly passed, silently billing `$0`. Installing `opik==2.3.9` also downgrades the `openai` SDK to **2.x** (`2.54.0`, same class as #17) via transitive dependency `litellm<1.106`.

**Finding #35: Pydantic Logfire 6.1.0 streaming dual spans and attribute gaps; OpenLLMetry's OpenAI instrumentation writes `extra_headers` verbatim into `gen_ai.headers`**
- **Pydantic Logfire `6.1.0`** (Logfire Cloud not tested): emits parent-child duplicate usage spans with the Anthropic SDK native span by default (eliminated by `suppress_other_instrumentation=True`). Its spec attributes write non-standard `cache_creation` and omit `reasoning.output_tokens` (stored only inside `gen_ai.usage.raw`). Streaming calls avoid #2's +1 and do not drop aborted streams, but split into 2 spans and **store prompts twice** (inferred: hits OTLP gRPC's 4 MiB limit faster). `logfire[google-genai]` emits 0 spans on `google-genai 3.x` (propagated from #15).
- **OpenLLMetry / Traceloop SDK `0.63.1`**: `Traceloop.init()` matches standalone OpenLLMetry on tokens and double counting. Source inspection (`opentelemetry-instrumentation-openai==0.63.1`) and measurement also found that OpenLLMetry's OpenAI instrumentation unconditionally writes any `extra_headers` or `headers` verbatim into the **`gen_ai.headers`** span attribute (inferred: credential-leak risk if custom auth headers are passed; whether disabling content capture stops this was not tested).

---

Full per-service reports, scripts, and devin reviews live in `industry/` (overview in `industry/SUMMARY.md`, protocol in `industry/PROTOCOL.md`).

## Grafana Agent Observability (2026-12-01)

Building on the 15 locally run services (#24–#35) and earlier Grafana Cloud base-stack tests, we independently tested **Grafana Cloud Agent Observability** (managed app, formerly AI Observability, GA July 2026, supporting OTel native ingest via `agento11y.record=true` and its own `agento11y` Python SDK). Review independently re-ran 5 key scenarios and verified `agento11y==0.23.0` source code with matching results. Full data, repro scripts, and review reports are in [`industry/grafana-agent-o11y/RESULT.md`](industry/grafana-agent-o11y/RESULT.md) and [`industry/grafana-agent-o11y/REVIEW.md`](industry/grafana-agent-o11y/REVIEW.md).

> **Scope and billing note (measured + official docs)**: Tested on the user's authorized Grafana Cloud **Free plan** account (review measured `grafanacloud_org_info` labels `org_grafana_cloud="free"`, `org_contract_type="none"`, `grafanacloud_org_agent_o11y_generations_included_usage = 30000`, `grafanacloud_org_total_overage = 0`; official docs: Free plan generation quota is a hard cap with no overage billing). All LLM calls hit local mock providers with **zero real model API calls**. Original run sent 65 eligible spans, review re-ran ~5, and third-party verification sent at most 13 (~83 total, ~0.28% of the monthly quota); measured overage was 0, inferred $0 charge under the documented hard cap. All server-side billing measurements used the OTLP/HTTP + `agento11y.record=true` path (not the SDK's native `generations:export`: at runtime the OTLP token returned 401 `invalid scope requested` on that endpoint; response not archived or verified in review), reading server-computed `agento11y_generation_cost_usd_total` and catalog rates `agento11y_model_price_usd_per_1k_tokens` back from `grafanacloud-prom`. The `agento11y` SDK's native `generations:export` path was not tested (its `Generation` payload was captured in memory and checked against source). Only review-approved, publishable measured findings are included below.

### Measured results comparison

| Scenario / dimension | Instrumentation / setup | Server cost (measured) | Ground truth | Multiplier | Result |
|---|---|---:|---:|---:|---|
| Anthropic `create/cache_write` (5m) | `sdk_only` (`cache_write`) / OpenLLMetry w/o SDK (`cache_creation`) / probe (`cache_write_input_tokens`) | `$0.008901` | `$0.008901` | **1.0000×** | ✅ Exact; recognizes all three cache-write attribute names |
| Anthropic `create/cache_write` | OpenLLMetry (default w/ SDK native span, dual-root) | `$0.017802` | `$0.008901` | **2.0000×** | ❌ Parent-child / dual-root duplicates not deduplicated (1.0000× once SDK tracing disabled) |
| Anthropic `create/cache_write` | OpenLIT (default parent-child dual spans / single span w/o SDK) | `$0.017691` / `$0.008790` | `$0.008901` | **1.9875×** / **0.9875×** | ❌ Parent-child not deduplicated; single span clamps fresh input to 0 via #18 |
| Anthropic `create/cache_write_1h` | `sdk_only` / synthetic probe (both with private 1h attr) / OpenLLMetry w/o SDK | `$0.008901` | `$0.013176` | **0.6755×** | ❌ Billed at 5m rate, underbilled **32.45%** (see #36 attribution split) |
| OpenAI `chat/cached` & `chat/reasoning` | OpenLLMetry / OpenLIT | `$0.003348` / `$0.009150` | `$0.003348` / `$0.009150` | **1.0001×** / **1.0000×** | ✅ Exact (subtracts inclusive cache, does not double-bill reasoning) |
| OpenAI `chat_stream_no_usage/cached` | OpenLLMetry / OpenLIT | `0 series` / `$0.005499` | No usage (cached truth `$0.003348`) | — / **1.643×** | ✅ / ❌ Server does not fabricate estimates; accepts OpenLIT fabricated values verbatim (#19) |
| Gemini `generate/thinking` | OpenLLMetry / OpenLIT | `$0.009150` / `$0.002750` | `$0.009150` | **1.0000×** / **0.3005×** | ✅ / ❌ OpenLLMetry exact; OpenLIT drops thoughts (#25, −69.95%) |
| All 3 providers, 9 scenarios | OpenInference (with `agento11y.record=true`) | **0 series** | 8 have usage (`chat_stream_no_usage` has none) | **0×** (8 cases) | ❌ Stored 1/1 in Tempo, completely ignored by Agent Observability |
| OpenAI `chat_stream_usage/cached` (`include_usage=True`) | `agento11y==0.23.0` SDK (OTel span + `record=true`, `events` only) | **0 series** (`Generation.usage` all 0) | `$0.003348` | **0×** | ❌ Chat/Messages helpers drop usage when given only `events` (#37) |

### New findings (#36–#37, review-approved measured results only)

**Finding #36: Grafana Agent Observability (OTel ingest) bills single spans accurately across all three cache-write key names, but does not deduplicate parent-child or dual-root spans (~2× cost; synthetic probes exact 2.0000×), bills 1-hour cache writes at the 5-minute rate (−32.45%), and ignores OpenInference completely (0 cost series)**
- **Positives**: At the OTLP ingest boundary (`agento11y.record=true`), the server bills directly from its catalog (`agento11y_model_price_usd_per_1k_tokens`). For single spans, Anthropic 5-minute caching, OpenAI caching and reasoning (no #14), and Gemini thinking all match ground truth (**1.0000×–1.0001×**). It accepts all three cache-write attribute names: the new OTel GenAI spec `gen_ai.usage.cache_write.input_tokens`, legacy `gen_ai.usage.cache_creation.input_tokens` (still used by OpenLLMetry/OpenLIT), and its own SDK underscore `gen_ai.usage.cache_write_input_tokens`. On OpenAI streams without `include_usage`, the server does not fabricate estimated costs.
- **2× billing on parent-child and dual-root duplicates**: When one call emits two opted-in (`agento11y.record=true`) GenAI spans (e.g., Anthropic SDK native span plus OpenLLMetry dual-root or OpenLIT parent-child, as well as synthetic probes `probe-dup-parent-child` and `probe-dup-two-traces`), the server does not deduplicate and bills ~2× (synthetic probes and OpenLLMetry dual-root: **2.0000×**; OpenLIT parent-child: **1.9526×–2.0000×** due to #18 clamping; `create/cache_write` measured `$0.017802` vs `$0.008901`, returning to `$0.008901` with `ANTHROPIC_OPEN_TELEMETRY=false`). Note: official docs warn that duplicate opt-in produces duplicate records. Duplicate delivery of the exact same `trace_id+span_id` was not tested, nor was whether billed generation quota doubles proportionally.
- **1-hour cache writes billed at 5-minute rate (−32.45%) and attribution split**: Every span's 1h cache write is billed at the 5m rate (`$3.75/M`): single-span paths (`sdk_only`, OpenLLMetry without SDK, probe `probe-anth-1h-ttl`) bill `$0.008901` vs `$0.013176` (**0.6755×**); dual-span paths compound with 2× duplication (default OpenLLMetry: `$0.017802`, 1.3511×). OpenLLMetry, OpenInference, and OpenLIT emit no TTL field (OTel semconv has none), so their underbilling originates in the instrumentation layer; measured server-side evidence is that the server price catalog lacks a 1h tier and the server ignores `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900` on both Anthropic SDK native spans and synthetic probes.
- **OpenInference completely ignored (same class as #29)**: All 9 OpenInference scenarios had `agento11y.record=true` set and stored 1/1 in Tempo, yet emitted only `llm.token_count.*` without required `gen_ai.*` attributes, returning **0 cost series**.
- **OpenLIT defects propagate**: Because the server subtracts cached tokens using OTel inclusive semantics, OpenLIT's exclusive Anthropic `input_tokens` (#18) clamps fresh input to 0 (`$0.008790` vs `$0.008901`, `$0.002464` vs `$0.002587`). OpenLIT's fabricated stream estimates (#19) are billed at uncached rates as `$0.005499` (1.643× cached truth). OpenLIT's dropped Gemini thinking (#25) bills `$0.002750` (0.3005×).

**Finding #37: Grafana `agento11y` Python SDK (`0.23.0`) drops all usage on Chat/Messages streams when passed only `events` (unlike Responses), ignores Anthropic `thinking_tokens` and 1h TTL, and pins `anthropic<2` / `openai<3`**
- **Inconsistent streaming behavior (measured + re-run + source verified)**: `_chat_from_stream()` in `agento11y_openai/provider.py` and `_messages_from_stream()` in `agento11y_anthropic/provider.py` extract no usage from chunks/events when callers pass only `events` without `final_response` (whereas Responses streaming in the same file locates the final response via `_find_responses_final_from_events()`). Measured: even with explicit `stream_options={"include_usage": True}` on OpenAI `chat_stream_usage/cached`, passing only `events` leaves `Generation.usage` all 0, emits no usage attributes on the OTel span, and produces 0 cost series server-side. Anthropic streaming with only `events` also produces all-0 `Generation.usage` (workaround: pass `final_response` via `messages.stream(...).get_final_message()`).
- **Anthropic usage field gaps (measured + source verified)**: `agento11y/usage.py:from_anthropic()` does not read `output_tokens_details.thinking_tokens` (`Generation.usage.reasoning_tokens` measured as `0`) and does not read `ephemeral_1h_input_tokens`.
- **Pins older SDK majors (source verified)**: `agento11y-anthropic==0.23.0` requires `anthropic<2,>=0.79.0` and `agento11y-openai==0.23.0` requires `openai<3,>=1.66.0`, conflicting with current `anthropic 2.x` and `openai 3.x`.

---

Verification: measured by agy, two review rounds by devin (`REVIEW.md`, `REVIEW2.md`), and blind independent re-run of all three core findings by Claude Fable 5.2 confirming all three (`VERIFY-fable.md`). Full reports and scripts in `industry/grafana-agent-o11y/`.

## Cloud sweep (2026-12-01)

Building on the local sweep (#24–#35) and Grafana Agent Observability (#36–#37), we tested and independently cross-verified **11 managed cloud services** under [`industry/CLOUD_PROTOCOL.md`](industry/CLOUD_PROTOCOL.md). Full summary in [`industry/CLOUD_SUMMARY.md`](industry/CLOUD_SUMMARY.md). Everything stayed strictly within free tiers/trials; actual spend was **$0**.

- **Two test methods**: 9 cloud observability platforms (LangSmith, Braintrust, Honeycomb, Datadog, New Relic, Dash0, Arize AX, W&B Weave, Langfuse Cloud) used the **local mock ground-truth method**—LLM traffic hit local deterministic mocks with no real model API calls, sending only OTLP or native SDK telemetry to the cloud and reading it back. 2 managed AI gateways (OpenRouter `:free` models only; Cloudflare AI Gateway using Workers AI free daily Neurons) used the **real-provider method**, treating `usage` in the HTTP response body as ground truth and comparing gateway logs/ledgers/analytics against client OTel spans.
- **Independent cross-verification**: All 11 services were reviewed—devin verified 6 (LangSmith, Braintrust, New Relic, Dash0, Arize AX, Langfuse Cloud: all **FIX → fixed**); after devin hit its weekly quota, an independent Claude session verified 4 (Datadog **PASS**; W&B Weave, OpenRouter, Cloudflare AI Gateway **FIX → fixed**); Honeycomb Free has no query API, so the coordinator read back all 31 traces individually in the UI ([`industry/honeycomb/READBACK.md`](industry/honeycomb/READBACK.md)).
- **Untested services**: Helicone Cloud (US/EU signup pages closed) and Portkey Cloud (no self-serve free signup, redirects to enterprise demo) could not be registered; Amazon Bedrock and Google Vertex AI require billing cards for paid models and were skipped to keep this sweep free.

| Service | Version / plan | Core findings | Review |
|---|---|---|---|
| **LangSmith Cloud** ([`RESULT`](industry/langsmith/RESULT.md)) | Server `0.19.6` (US) / Developer Free (5k traces/mo) / `langsmith 0.16.4` | OTLP ignores OpenInference detail attributes (cache reads **2.979×** / **1.645×**, 5m/1h writes **0.840×** / **0.567×**), does not deduplicate dual spans (**2.000×**, streaming **2.006×**), and ignores 1h TTL (**0.676×**); `wrap_anthropic` crashes with `TypeError` on `create(stream=True)` under `anthropic 2.16.0` leaving a `$0` `pending` run (`messages.stream()` 1h **1.000×**); `wrap_gemini` (BETA) omits `thoughts`, underbilling 28.42% (**0.716×**); `wrap_openai` **1.000×**; gRPC 404 | devin: FIX → fixed |
| **Braintrust Cloud** ([`RESULT`](industry/braintrust/RESULT.md)) | Starter Free (1 GB/mo) / `braintrust 0.54.0` | Native SDK (20 cases incl. 1h/mixed streaming and Gemini thinking) and OTLP OpenInference (5m/reasoning) all **1.000×**; OTLP accepts `cache_creation` but ignores spec `cache_write` and 1h TTL (SDK native span **0.840×** / **0.567×** / mixed **0.609×**; OpenLLMetry/OpenInference 1h **0.676×**); dual-root/sibling/parent-child/native+OTLP all undeduplicated (**1.235×–2.002×** vs truth); OpenLIT triggers 0 clamping (**0.952×**) | devin: FIX → fixed |
| **Honeycomb Cloud** ([`RESULT`](industry/honeycomb/RESULT.md) / [`READBACK`](industry/honeycomb/READBACK.md)) | Free (US, 20M events/mo) / pricing lib `0.2.1` (data `0.2.5`) | OTLP `gen_ai.*` single-span billing is **1.000×** for Anthropic 5m, OpenAI cache/reasoning, and Gemini thinking via OpenLLMetry (accepts both `cache_write`/`cache_creation`); no dual-span dedup (**2.000×**), 1h billed as 5m (**0.676×**), 12/12 OpenInference unbilled; strings truncated at **65,535 B**, breaking 70 KB JSON; 1.25 MB multi-attribute span returns **HTTP 200** then vanishes silently | Coordinator UI readback (31 traces) |
| **Datadog LLM Obs** ([`RESULT`](industry/datadog/RESULT.md)) | US1 14-day trial (free tier 40k LLM spans/mo) / `ddtrace 4.17.2` | OTLP ignores spec `cache_write` (SDK native span **0.840×** / 1h **0.567×**), no dual-span dedup (**1.840×–2.002×**), missing `DD-LLMObs-Enabled: true` returns 200 with 0 stored; `ddtrace` non-streaming 1h **1.000×** but streaming falls back to 5m (**0.676×** / mixed **0.725×**); explicit `include_usage=False` silently estimates client-side marked `success` (**7.09×** input, **0.742×** total cost); OpenInference accurate; `gemini-2.5-pro` billed at catalog `$0.75/$3.75` (**1.000×** vs catalog, **0.379×–0.398×** vs older rate) | Independent Claude: PASS |
| **New Relic Cloud** ([`RESULT`](industry/newrelic/RESULT.md)) | US Free (100 GB/mo) / `newrelic 14.3.0` | No server-side LLM cost calculation; raw `Span` lossless; `aim-otel` bridge double-counts Anthropic (**2.000×**, streaming output **2.008×**), drops all cache and OpenInference (0/9), accepts non-standard `reasoning_tokens` while dropping spec name; Python APM undercounts Anthropic cached input by **97.9%–98.1%** (**0.019×–0.021×**) and Gemini thinking output by **71.1%** (**0.289×**), and silently tokenizes missing-usage streams server-side with no flag; attributes truncated at **4,095 UTF-16 code units** (UTF-8 safe, emits `NrIntegrationError`), HTTP `(950 KB, 1.02 MB]` wire payloads return 413 | devin: FIX → fixed |
| **Dash0 Cloud** ([`RESULT`](industry/dash0/RESULT.md)) | AWS `us-east-1` 14-day trial / OTLP `schema 1.36.0` | Computes `dash0.gen_ai.usage.cost` at ingest and exports PromQL metrics; single spans without cache writes **1.000×**; no dual-span dedup (**1.840×–2.002×**); accepts `cache_creation` only and ignores spec `cache_write` (SDK native span **0.840×**; 1h **0.676×** / **0.567×**); partial OpenInference mapping (cache reads **2.979×** / **1.645×**, 5m/1h writes **0.840×** / **0.567×**); client-set `dash0.gen_ai.usage.cost` is not overwritten and flows straight into PromQL total cost; 128 KiB truncation is UTF-8 safe but breaks JSON | devin: FIX → fixed |
| **Arize AX Cloud** ([`RESULT`](industry/arize-ax/RESULT.md)) | AX Free (25k spans / 1 GB/mo) / `arize 8.67.0` | OpenInference accurate out of the box (**1.000×**, 1h write billed as 5m **0.676×**); `gen_ai.*` mapper drops all cache and reasoning subfields (single-span cache reads **2.979×** / **1.645×**), compounding with dual spans up to **5.965×** (streaming; `cache_read` **5.959×**); server silently estimates and bills missing-usage OpenAI stream spans (`2176 in / 2 out`, `$0.00274` in `costByModel`) with no estimation flag | devin: FIX → fixed |
| **W&B Weave** ([`RESULT`](industry/wandb-weave/RESULT.md)) | Pro trial (downgraded to Free 1 GB/mo) / `weave 0.54.1` | Three native SDK drops: Gemini omits `thoughts_tokens` (**0.301×**, −69.95%), `google.genai` imported after init missed (**0/3**), `anthropic.Messages.stream()` zeroes out (**0.000×**); all paths bill 1h writes as 5m (**0.676×** / mixed **0.725×**); OTLP ignores OpenInference cache attributes (**2.979×** / **1.645×** / **0.840×** / **0.567×**) and does not deduplicate dual spans (**2.000×**, streaming **2.006×**); `/agents/otel/v1/traces` returns 200 but queries return 0 | Independent Claude: FIX → fixed |
| **Langfuse Cloud** ([`RESULT`](industry/langfuse-cloud/RESULT.md)) | US Hobby Free (50k units/mo) / Server `4.91.0` / `langfuse 5.2.0` | **Only** cloud platform that reads Anthropic SDK private 1h/mixed TTL over OTLP and bills accurately (**1.000×**); native `langfuse.openai` accurate (**1.000×**); reproduces all local OTel bugs (#1 dual spans **2.000×**, #14 OpenAI reasoning **1.700×**, #16 Gemini per-modality `totalUsage` **2.703×**); native `@observe(as_type="generation")` wrapping plain Anthropic double-bills **2.000×**; v3 `/traces` and `/observations` return **HTTP 410** | devin: FIX → fixed |
| **OpenRouter** ([`RESULT`](industry/openrouter/RESULT.md)) | `:free` tier (50 req/day, 20 req/min, `$0`) | 24/24 completed calls match 100% between response `usage` and `/api/v1/generation` `native_tokens_*`; streaming includes usage by default; normalized `tokens_*` diverges both ways **0.219×–1.358×** (prompt) / **0.250×–1.190×** (completion); aborted streams silently populate `native_tokens_*` with normalized estimates and no flag; truncated responses measured `reasoning_tokens` (1203) > `completion_tokens` (1200); local OpenLLMetry strips `author/` and drops streaming reasoning, and both OpenLLMetry and OpenInference drop `usage.cost` | Independent Claude: FIX → fixed |
| **Cloudflare AI Gateway** ([`RESULT`](industry/cloudflare-aig/RESULT.md)) | Workers AI Free (10,000 Neurons/day) + AI Gateway free core | REST `/logs` matches response `usage` and `neurons × $0.011/1000` exactly (24/24, 0 duplicates, relative error ≤ 2.14e-16); GraphQL Analytics intermittently missed **2/24** successful requests (`sampleInterval=1`, no backfill after 29 min; not reproduced on fresh 10/10 gateway); gateway cache hits record `$0` and zero all gateway tokens (incl. `cachedTokensIn`), while replaying the old `usage` verbatim to clients | Independent Claude: FIX → fixed |

**Cross-service patterns (compared with local #1–#37)**

- **1-hour caching (vs #8) and reverse spec-compat split (vs #3, #24)**: On OTLP, every billing platform except **Langfuse Cloud** (7 others) ignores 1h TTL (billed at 5m: **0.676×**, dropping to **0.567×** when `cache_write` is also ignored; New Relic preserves fields on raw `Span` without pricing). Among native SDKs, Braintrust, LangSmith (`messages.stream()`), and non-streaming Datadog reach **1.000×**, while W&B Weave and streaming Datadog fall back to 5m (**0.676×** / **0.725×**). **Braintrust, Datadog, and Dash0** repeat #24 (accepting `cache_creation` while ignoring spec `cache_write`, giving **0.840×** on SDK native 5m writes); **Arize AX** ignores both.
- **Duplicate spans (vs #1, #6, #20, #33, #36)**: **9/9** cloud OTLP platforms fail to deduplicate Anthropic dual spans (default OpenLLMetry ~**2×**; Arize AX compounds with dropped cache mapping up to **5.965×**). Braintrust fails to deduplicate parent-child, sibling, dual-root, and native+OTLP mixes; Langfuse Cloud native `@observe(as_type="generation")` wrapping plain `anthropic.Anthropic` also bills **2.000×**.
- **Three tiers of OpenInference support (vs #29, #36)**: First-class on Arize AX, Braintrust, Datadog, and Langfuse Cloud (**1.000×** except 1h TTL); unbilled/invisible on Honeycomb (12/12 unbilled) and New Relic `aim-otel` (0/9); most insidious is partial mapping on **LangSmith, Dash0, and W&B Weave** (parsing total tokens while ignoring `prompt_details.*`/`completion_details.*`), uniformly overbilling cache reads by **2.979×** (Anthropic) / **1.645×** (OpenAI/Gemini).
- **Silent drops, native SDK bugs, and truncation (vs #10, #21–#23, #27–#28, #30, #34)**: Silent drops after HTTP 200 occur on Honeycomb (1.25 MB multi-attribute span), Datadog (missing `DD-LLMObs-Enabled: true`), W&B Weave (`/agents/otel/v1/traces`), and Cloudflare AI Gateway (intermittent 2/24 GraphQL miss). Native SDKs on LangSmith, W&B Weave, and New Relic APM exhibit streaming crashes, import-order misses, or 28%–98% undercounting. Honeycomb (65,535 B), New Relic (4,095 UTF-16 code units, UTF-8 safe with `NrIntegrationError`), and Dash0 (128 KiB, UTF-8 safe) all break long JSON on truncation.
- **Unflagged silent estimation (vs #13, #19, #31)**: **4** services silently estimate missing or aborted usage with no estimation flag—Arize AX (server-side estimate billing `$0.00274` into `costByModel`), Datadog `ddtrace` (explicit `include_usage=False` marked `cost_estimate_status:success`, **7.09×** input, **0.742×** total cost), New Relic APM (server-side tokenization into Message `token_count`), and OpenRouter (aborted streams populating `native_tokens_*` with normalized estimates). Other platforms and Datadog/New Relic OTLP leave usage empty or `$0`.
- **Gateways vs observability platforms (vs #32, #33) and #14**: Managed gateways read upstream responses directly, avoiding dual spans and supplying streaming usage by default, with completed-call ledgers matching response `usage` 100%; their failure modes are cache-replay conflicts with client instrumentation, normalization drift (**0.219×–1.358×**), and async misses. OpenAI reasoning double-billing (#14) reproduced in the cloud **only on Langfuse Cloud** (**1.700×**); all other 8 cloud platforms avoided it.

### New findings (#38–#48, review-verified measured results only)

**Finding #38 (Partial OpenInference mapping on cloud OTLP endpoints)**: OTLP receivers on LangSmith (`0.19.6`, [`industry/langsmith/RESULT.md`](industry/langsmith/RESULT.md)), Dash0 ([`industry/dash0/RESULT.md`](industry/dash0/RESULT.md)), and W&B Weave ([`industry/wandb-weave/RESULT.md`](industry/wandb-weave/RESULT.md)) parse OpenInference total tokens while ignoring `prompt_details.{cache_read,cache_write}` and `completion_details.reasoning`. Cache reads are uniformly overbilled by **2.979×** (+197.9%) for Anthropic and **1.645×** (+64.5%) for OpenAI/Gemini; Anthropic 5m/1h cache writes are underbilled to **0.840×** / **0.567×** (all measured; confirmed by devin / independent Claude review).

**Finding #39 (Arize AX drops `gen_ai.*` subfields + silent estimation)**: Arize AX's ([`industry/arize-ax/RESULT.md`](industry/arize-ax/RESULT.md)) `gen_ai.*` → OpenInference mapper drops all cache and reasoning subfields (single-span cache reads **2.979×** Anthropic / **1.645×** OpenAI), compounding with default Anthropic dual spans up to **5.965×** (streaming; `cache_read` **5.959×**). Server-side, it also silently estimates and bills missing-usage OpenAI stream spans (`2176 in / 2 out`, `$0.00274` into `costByModel`) with no estimation flag in REST or Arrow Flight (all above measured; `chars/4` round-half-to-even formula and differential-rate model misbilling inferred; confirmed by devin review).

**Finding #40 (LangSmith `0.16.4` native wrapper bugs)**: LangSmith's ([`industry/langsmith/RESULT.md`](industry/langsmith/RESULT.md)) `wrap_anthropic` crashes with `TypeError` (missing `json_bufs`) on `messages.create(stream=True)` under `anthropic 2.16.0`, leaving a `$0` `pending` run (`messages.stream()` works and bills 1h/mixed caching at **1.000×**). `wrap_gemini` (BETA) omits `thoughtsTokenCount` from `output_tokens`, truncating visible output server-side and underbilling by **28.42%** (**0.716×**) (all above measured; general `wrap_gemini` underbilling formula when `candidates > thoughts` and payload ceiling inferred; confirmed by devin review).

**Finding #41 (W&B Weave `0.54.1` native SDK drops in three places)**: W&B Weave's ([`industry/wandb-weave/RESULT.md`](industry/wandb-weave/RESULT.md)) native SDK drops billing in three ways: Gemini thinking omits `thoughts_tokens` from billing (**0.301×**, −69.95%); `google.genai` imported after `weave.init()` is silently missed due to a `WeaveImportHook` key mismatch (**0/3**); `anthropic.Messages.stream()` drops all usage, cost, and output (**0.000×**) (all above measured; explicit `patch_google_genai()` workaround and Float32 ~2.5×10⁻⁸ drift inferred; confirmed by independent Claude review).

**Finding #42 (Datadog `ddtrace 4.17.2` streaming 1h regression + silent estimation fallback)**: Datadog's ([`industry/datadog/RESULT.md`](industry/datadog/RESULT.md)) `ddtrace` bills non-streaming Anthropic 1h/mixed caching at **1.000×**, but streaming drops `usage.cache_creation` and falls back to 5m pricing (1h **0.676×** / mixed **0.725×**). On OpenAI streams it auto-injects `include_usage=True` by default (**1.000×**), but when `include_usage=False` is explicitly set it silently estimates client-side marked `cost_estimate_status:success` without cache discounts (**7.09×** input, **0.742×** total cost) (all above measured; Anthropic thinking role allocation and reason for `gemini-2.5-pro` catalog price change inferred; confirmed by independent Claude review).

**Finding #43 (New Relic APM `14.3.0` severe undercounting + `aim-otel` reverse compat)**: New Relic's ([`industry/newrelic/RESULT.md`](industry/newrelic/RESULT.md)) Python APM Agent reads only Anthropic's uncached `input_tokens` (undercounting input by **97.9%–98.1%**, **0.019×–0.021×**; total **0.072×–0.079×**), drops Gemini `thoughts_token_count` and overwrites `totalTokenCount` (output **0.289×**, total **0.373×**), and silently tokenizes missing-usage streams server-side into Message `token_count` with no flag. Its `aim-otel` bridge accepts non-standard `reasoning_tokens` while dropping spec `reasoning.output_tokens`, and ignores all OpenInference spans (0/9) (all above measured; tokenizer family, pre-truncation tokenization, decompression ceiling, and OTel+APM doubling inferred; confirmed by devin review).

**Finding #44 (Reverse spec-compat split spreads to three major cloud platforms + Dash0 client-cost passthrough)**: OTLP endpoints on Braintrust ([`industry/braintrust/RESULT.md`](industry/braintrust/RESULT.md)), Datadog ([`industry/datadog/RESULT.md`](industry/datadog/RESULT.md)), and Dash0 ([`industry/dash0/RESULT.md`](industry/dash0/RESULT.md)) accept legacy `cache_creation.input_tokens` while ignoring OTel spec `cache_write.input_tokens` (Anthropic SDK native spans: **0.840×** on 5m writes, **0.567×** on 1h). Dash0 also leaves client-set `dash0.gen_ai.usage.cost` unoverwritten and feeds it directly into its PromQL total cost metric (all above measured; Dash0's lack of a 1h rate tier and source of `cache_tokens_output_total` inferred; confirmed by devin / independent Claude review).

**Finding #45 (Honeycomb OTLP silently drops > 1 MB events after HTTP 200)**: Honeycomb's ([`industry/honeycomb/RESULT.md`](industry/honeycomb/RESULT.md) / [`READBACK.md`](industry/honeycomb/READBACK.md)) OTLP/HTTP endpoint returns `HTTP 200` with an empty body for a 1.25 MB multi-attribute span, yet coordinator UI readback ~25 minutes later still finds **0** spans (in mixed batches surrounding small spans survive while the middle large span silently disappears), contradicting docs claiming an error status. Strings truncate at **65,535 B**, corrupting 70 KB JSON (ingest and 31-trace UI readback measured; 0-span permanence vs delayed arrival and mid-codepoint UTF-8 slicing inferred).

**Finding #46 (Langfuse Cloud `4.91.0` `@observe` double-billing and v3 endpoint 410)**: Langfuse Cloud ([`industry/langfuse-cloud/RESULT.md`](industry/langfuse-cloud/RESULT.md)) reproduces all local OTel bugs (#1 dual spans **2.000×**, #8, #14 OpenAI reasoning **1.700×**, #16 Gemini per-modality `totalUsage` **2.703×**). Under native `langfuse 5.2.0`, `@observe(as_type="generation")` wrapping plain `anthropic.Anthropic` double-bills **2.000×** in the same trace via the SDK's default `gen_ai.*` child span. v3 `/api/public/traces` and `/observations` permanently return `HTTP 410` (all cloud behaviors measured; parity with self-hosted 4.88, avoiding #5, and Gemini missing-key coincidence yielding 1.00× inferred; confirmed by devin review).

**Finding #47 (OpenRouter normalization drift + aborted streams silently overwriting `native_tokens_*`)**: OpenRouter's ([`industry/openrouter/RESULT.md`](industry/openrouter/RESULT.md)) `/api/v1/generation` normalized `tokens_*` diverges both ways from actual `native_tokens_*` (**0.219×–1.358×** prompt / **0.250×–1.190×** completion). When a client aborts a stream, the client receives no usage while the server populates `native_tokens_*` with identical normalized counts and no estimation flag. Truncated responses also measured `reasoning_tokens` (1203) > `completion_tokens` (1200). Locally, OpenLLMetry strips the `author/` prefix and drops streaming reasoning, and both OpenLLMetry and OpenInference drop `usage.cost` (all above measured; fallback heuristic on aborted streams, billing paid models on estimates, and downstream matching breakage from three model-name formats inferred; confirmed by independent Claude review).

**Finding #48 (Cloudflare AI Gateway cache-replay trap + intermittent GraphQL misses)**: Cloudflare AI Gateway ([`industry/cloudflare-aig/RESULT.md`](industry/cloudflare-aig/RESULT.md)) records `$0` on cache hits and zeroes all REST/GraphQL tokens (including `cachedTokensIn`), while replaying the original response body with its original `usage` verbatim to clients. GraphQL Analytics intermittently missed **2/24** successful requests at `sampleInterval=1` with no backfill after 29 minutes (not reproduced on a fresh 10/10 gateway; intermittent) (all above measured; client-side double-billing, cause of intermittent GraphQL misses, and cache MISS attribution inferred; confirmed by independent Claude review).

---

## Backend ingestion: Phoenix 22.1.0

`backend_phoenix.py` sends the same 9 calls via OTLP to a local Phoenix instance (one fresh project per instrumentor), reads project totals back via GraphQL, and compares them against ground truth (priced at `claude-sonnet-4-5` rates: input $3/M, cache write $3.75/M, cache read $0.30/M, output $15/M).

| Instrumentation | Traces | Input tokens | Output tokens | Cost |
|---|---|---|---|---|
| Ground truth | 9 | 11794 | 3126 | $0.058096 |
| OpenInference | ✅ 9 | ✅ 11794 | ✅ 3126 | ✅ $0.058096 |
| OpenLLMetry | ❌ 18 (2×) | ❌ 23588 (2×) | ❌ 6258 (2.002×) | ❌ $0.116282 (2.002×) |

Conclusions:
- **Phoenix's own pricing is accurate**: it tiers by token type including cache write and cache read, matching hand calculation to the cent.
- **Phoenix's parser is permissive**: OpenLLMetry's non-standard `gen_ai.usage.cache_creation.input_tokens` is recognized as cache write, so Finding #3 does not affect cost in Phoenix. A strict spec-only backend may differ (to be tested).
- **Phoenix neither deduplicates nor warns**: Finding #1's duplicate spans are two unrelated root spans (distinct trace IDs), so Phoenix counts them as two traces, doubling trace count, tokens, and cost. The extra 0.002× comes from Finding #2: +1 output token across 6 streaming scenarios.
- **What users see**: anyone running OpenLLMetry with Anthropic SDK 1.x+ into Phoenix sees 2× actual cost on dashboards.

Reproduce:

```bash
uv run --with arize-phoenix phoenix serve        # in a separate terminal
python3 backend_phoenix.py
```

## Backend ingestion: Langfuse 4.88.0 (self-hosted, official docker-compose)

`backend_langfuse.py` sends the same 9 calls via OTLP to a local Langfuse instance and reads them back with the v2 observations API. v4 defaults to `events_only` mode, where legacy `/api/public/observations` is no longer available.

**Once the pricing table is ready**:

| Instrumentation | Traces | Generations | Total tokens | Cost |
|---|---|---|---|---|
| Ground truth | 9 | 9 | 14920 | $0.058096 |
| OpenInference | ✅ 9 | ✅ 9 | ✅ 14920 | ✅ $0.058096 |
| OpenLLMetry | ❌ 18 | ❌ 18 | ❌ 29846 (2×) | ❌ $0.116281 (2.002×) |

**Finding #5: On a fresh install, cost can stay $0 forever**
- On first startup with the official `docker-compose`, `worker` and `web` start simultaneously. When `worker` attempts to sync default model prices, `web` has not finished database migrations yet, failing with `relation "pricing_tiers" does not exist` and **never retrying**.
- Result: the database holds only the 87 older models seeded by migrations (up to Claude 3.5); **all Claude 4.x and newer models bill $0**, with no UI warning.
- Restarting `worker` populates the table to 207 models, but previously ingested data is **never backfilled**: in this test, the 27 generations ingested before restarting stayed at $0 permanently.
- Known issue: [langfuse#19493](https://github.com/langfuse/langfuse/issues/19493) (2026-10-30); fix PR [#19498](https://github.com/langfuse/langfuse/pull/19498) unmerged.
- How to check: `docker compose logs langfuse-worker | grep "upserting default model prices"`
- **Fixed and verified in this repo**: `backends/langfuse/docker-compose.override.yml` adds a healthcheck to `langfuse-web` and delays `worker` until `web` is healthy, matching upstream PR #19498. Verified 2026-11-30 on a fresh install after wiping volumes: `worker` started 16 seconds after `web`, synced prices on the first try (207 models, zero log errors), and billed the very first batch accurately with no unbilled records and no worker restart needed.

**Other observations**
- Langfuse converts usage into its own schema: input split into uncached, cache read (`input_cached_tokens`), and cache write (`input_cache_creation`); reasoning split out of output (`output` 150 + `output_reasoning_tokens` 650). Totals are accurate.
- Like Phoenix, Langfuse recognizes OpenLLMetry's non-standard `cache_creation` field, and likewise neither deduplicates nor warns on duplicate spans.

Reproduce: see `backends/langfuse/` (official compose + localhost-only override + local test credentials `.env`, listed in `.gitignore`).

```bash
cd backends/langfuse && docker compose up -d && cd ../..   # override fixes Finding #5; no worker restart needed
python3 backend_langfuse.py
```

## Progress

- [x] Anthropic non-streaming + prompt caching (cache write / cache read) × OpenLLMetry, OpenInference
- [x] Streaming output: `create(stream=True)` and `messages.stream()` × `message_delta` output-only / cumulative formats
- [x] Per-span validation plus detection of multiple usage-bearing spans per call
- [x] Reasoning (extended thinking) tokens: non-streaming and both streaming APIs
- [x] Framework layer: LangChain (invoke, stream, thinking; two setups; with/without outer span; Phoenix and Langfuse)
- [x] Framework layer: LangGraph (single-node graph; agent invoke, stream, ainvoke; Phoenix and Langfuse)
- [x] Confirmed streaming event format against real API
- [x] 1-hour cache write billing (instrumentation layer + Phoenix + Langfuse)
- [x] Backend ingestion: Phoenix (tokens, trace count, cost)
- [x] Backend ingestion: Langfuse (tokens, trace count, cost, and fresh-install pricing table race)
- [x] Old version matrix (8 anthropic versions × 2 instrumentors; 8 OpenLLMetry versions, 10 OpenInference versions × contemporaneous / latest SDK)
- [x] Async concurrency, thread-pool context propagation, early stream stop / disconnect
- [x] Large payloads (instrumentation span sizes; Phoenix HTTP/gRPC, Langfuse; Simple/Batch processors)
- [x] OpenAI provider (Chat Completions + Responses, 11 scenarios × OpenLLMetry, OpenInference, OTel contrib openai-v2, no instrumentation)
- [x] OpenAI billing in backends (Phoenix, Langfuse × 3 instrumentors; synthetic spans contrasting spec vs non-standard reasoning attribute)
- [x] Gemini provider (`google-genai`; 6 instrumentation scenarios × 3 instrumentors + none; backend billing in Phoenix, Langfuse)
- [x] OpenLIT (12 Anthropic + 11 OpenAI scenarios; latest SDK vs pinned legacy SDK environments; auto-instrumentation + hand-written GenAI span overlap in Phoenix, Langfuse)
- [x] Strict OTel GenAI spec-only cost calculator (`strict_cost.py`)
- [x] OTel Collector default receive limits (gRPC / HTTP × Simple / Batch; run by agy, spot-checked and re-verified)
- [x] Anthropic TypeScript SDK built-in tracing (run by agy, re-run; JS third-party instrumentor double-counting not tested)
- [x] Cumulative batch overflow and post-truncation JSON validity (run by agy, reviewed with counterexamples by devin, key counterexamples re-verified)
- [x] Industry sweep: 14 self-hostable or account-available services (run by agy, cross-verified and re-run per service by devin); account-gated cloud and real-API services untested in that sweep, see `industry/SUMMARY.md`
- [x] Grafana Agent Observability (OTel ingest, within free tier quota; measured by agy, two review rounds by devin, independently re-run by Fable 5.2)
- [x] Cloud sweep: 11 managed cloud services (9 observability platforms via local mock ground-truth method + 2 AI gateways via free real-provider method, $0 total; 6 reviewed by devin + 4 by independent Claude + Honeycomb UI readback cross-verified by coordinator; Helicone Cloud and Portkey Cloud signups closed, Bedrock/Vertex skipped), see `industry/CLOUD_SUMMARY.md`
