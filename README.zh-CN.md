[English](README.md) | 中文

# tracecheck

**Does your LLM observability report the right tokens and cost?** tracecheck runs real SDK calls against mock provider APIs that return token counts we choose, captures the spans each instrumentation library produces, and checks them against that ground truth, then follows the spans into real backends (Phoenix, Langfuse, an OTel Collector) to see what they bill.

No real API calls, no cost. Needs [uv](https://docs.astral.sh/uv/); backend tests also need Docker. The rest of this README (method, commands, every finding with numbers) is in Chinese; this section is an English index.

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

## 中文说明

检查 LLM 插桩 SDK 上报的 token 和成本字段对不对。

## 原理

1. `mock_anthropic.py`：假的 Anthropic API，返回我们自己定的 `usage` 数字，作为真值。
2. `run_case.py`：在某一家插桩下发起调用，用内存 exporter 收集 span。
3. `check.py`：按该插桩声称遵循的规范（OTel GenAI 或 OpenInference）算出期望值，逐项比对。

每家插桩各跑在自己的 uv 临时环境里，因为自动插桩会全局 monkey-patch SDK，放在一起会互相干扰。

## 运行

```bash
python3 check.py          # 输出比对表
python3 check.py --raw    # 同时打印原始 span 属性
python3 check_context.py  # 并发、线程池、流中途停止/断开
python3 check_payload.py  # 大载荷：span 有多大
python3 backend_payload.py phoenix|phoenix-grpc|langfuse  # 大 span 能不能送达后端
python3 matrix.py [anthropic|openllmetry|openinference]  # 旧版本矩阵
python3 check_openai.py [--raw]  # OpenAI provider（Chat Completions + Responses）
python3 backend_openai.py        # OpenAI 调用在 Phoenix / Langfuse 的计价（需两个后端都在运行）
python3 check_gemini.py [--raw]  # Gemini provider（google-genai）
python3 backend_openai.py gemini # Gemini 调用在 Phoenix / Langfuse 的计价
python3 strict_cost.py           # 只认 OTel GenAI 规范字段的成本计算器，喂各家插桩的 span
<venv>/bin/python check_manual_span.py  # 自动插桩 + 手写 GenAI span 叠加（需要装了 openlit 的环境和两个后端）
python3 collector/run_experiment.py      # OTel Collector 默认接收上限（需要 docker）
cd ts_sdk && node test_tracing.mts       # Anthropic TypeScript SDK 自带 tracing（先在 tracecheck 目录用 8799 端口起 mock_anthropic）
```

OpenLIT 把 `anthropic<1.0.0`、`openai<3.0.0` 写进了安装依赖，`uv run --with openlit` 会把 SDK 降级。要在最新 SDK 上测，先用 `uv pip install --override`（覆盖文件写 `anthropic==2.14.0`、`openai==3.60.0`）建一个虚拟环境，再用 `TRACECHECK_PYTHON=<venv>/bin/python` 让 `check.run()` 在这个环境里跑。`TRACECHECK_STACKS=openlit` 可以只跑指定的 stack。

需要先装好 `uv`。不调用真实 API，不花钱。

## 发现（2026-11-29，anthropic 2.14.0）

| # | 现象 | 影响 | 已知？ |
|---|---|---|---|
| 1 | Anthropic SDK 从 1.14.0 起自带 OTel tracing（scope `com.anthropic.sdk.python`），默认开启。OpenLLMetry（`opentelemetry-instrumentation-anthropic` 0.63.1）不知道这件事，每次调用会产生两个都带 token 的根 span | 后端如果按 trace 汇总 token 或成本，会**算成 2 倍** | [openllmetry#4700](https://github.com/traceloop/openllmetry/issues/4700)，修复 PR [#4703](https://github.com/traceloop/openllmetry/pull/4703) 未合并。临时规避：设置 `ANTHROPIC_OPEN_TELEMETRY=false` |
| 2 | 流式调用时，OpenLLMetry 把 `message_start` 里的占位值 `output_tokens`（1）和 `message_delta` 里的累计值直接相加，得到 124，正确值是 123 | 每次流式调用多算几个输出 token | 修复 PR [openllmetry#4377](https://github.com/traceloop/openllmetry/pull/4377) 2026-07 提交，未合并 |
| 3 | OpenLLMetry 自己的 span 用的是 `gen_ai.usage.cache_creation.input_tokens`，规范字段名是 `gen_ai.usage.cache_write.input_tokens` | 按规范解析的后端会漏掉缓存写入 token（单价是普通输入的 1.25 倍） | 没搜到相关 issue |

| 4 | 开启 extended thinking 时，OpenLLMetry 的 span 不记 reasoning token（规范字段为 `gen_ai.usage.reasoning.output_tokens`）；流式调用下第 2 条问题同样出现（801 vs 800） | 无法看出输出成本里有多少花在了思考上 | [openllmetry#4458](https://github.com/traceloop/openllmetry/issues/4458)，修复 PR [#4461](https://github.com/traceloop/openllmetry/pull/4461) 未合并 |

OpenInference（`openinference-instrumentation-anthropic` 3.3.9）9 个场景全部正确，包括 reasoning token。它接管了 SDK 原生 span 的创建（patch `_start_api_call_span`），所以不会产生重复 span。

## 框架层：LangChain（langchain-anthropic 1.7.13，langchain-core 1.8.5）

`python3 check.py --driver langchain` 用 `ChatAnthropic` 的 `invoke` 和 `stream` 跑 5 个场景，每家插桩测两种装法：只装 LangChain 插桩；LangChain 插桩加 Anthropic 插桩一起装。真实应用里 LLM 调用外面通常还包着一层 span（一次 HTTP 请求、一次 agent 运行），`TRACECHECK_OUTER_SPAN=1` 用来模拟这种情况。

**发现 #6：LangChain 场景下，四种装法全部重复计数，包括 OpenInference**
- 每次调用都有 2 个带用量的 span：LangChain 层一个，底层 SDK 层一个（SDK 自带的原生 span，或者 Anthropic 插桩的 span）。
- 这两个 span **不是父子关系**：LangChain 插桩没有把自己的 span 设为当前上下文，所以底层 span 不会挂在它下面。没有外部 span 时，它们分成两条互不相关的 trace；有外部 span 时，它们成了同一条 trace 里的兄弟节点。无论哪种情况，后端都会把两份用量加在一起。
- 用户看到的数字（有外部 span，trace 数都正确，为 5）：

| 装法 | Phoenix 成本 | Langfuse 成本 | Langfuse generation |
|---|---|---|---|
| 真值 | $0.038249 | $0.038249 | 5 |
| OpenLLMetry：只装 LangChain | ❌ 2.000× | ❌ 2.000× | ❌ 10 |
| OpenLLMetry：LangChain + Anthropic | ❌ 2.000× | ❌ 2.000× | ❌ 10 |
| OpenInference：只装 LangChain | ❌ 2.000× | ❌ 2.000× | ❌ 10 |
| OpenInference：LangChain + Anthropic | ❌ 1.616× | ❌ 1.616×（2 条无成本） | ❌ 10 |

- 因为 trace 数是对的，这种重复在 trace 列表里看不出来，只会体现在 token 和成本的汇总上。
- 设置 `ANTHROPIC_OPEN_TELEMETRY=false` 能修好前三种装法；"OpenInference：LangChain + Anthropic"仍然是 2 份，两份都来自 OpenInference 自己的两个插桩。
- 简单搜索没找到相关 issue。SDK 原生 span 与 OpenInference Anthropic 插桩的重复已在 [openinference#4119](https://github.com/Arize-ai/openinference/issues/4119) 修复，那是另一个问题。

**发现 #7：通过 LangChain 流式调用时，OpenInference 的 Anthropic span 没有用量**
- 直接用 SDK 流式调用时，它是对的；经过 `ChatAnthropic.stream()` 调用时，span 上一个 token 属性都没有，Langfuse 里表现为一条无成本的 generation。原因还没查。

**测试本身的修正（不算发现）：LangChain 只从 `message_delta` 读流式用量**
- langchain-anthropic 故意忽略 `message_start` 里的 usage，注释写的是"完整信息会在 message_delta 中报告"。新版 API 在 `message_delta` 里会重复给出累计的输入和缓存 token，所以 LangChain 场景用 `cumulative` 格式。用老格式 `output_only` 时，LangChain 自己就会把输入记成 0。如果有 Anthropic 兼容的代理或网关还在发老格式，就会遇到这个问题。
- **已用真实 API 确认**（2026-11-30，anthropic SDK 2.14.0，claude-haiku-4-5，`verify_real_api.py`）：`message_delta.usage` 包含 `input_tokens`、`cache_creation_input_tokens`、`cache_read_input_tokens`（累计值），和假服务器的 `cumulative` 格式一致。`message_start.usage.output_tokens` 是占位值（这次是 2，不一定是 1），最终值在 `message_delta`（这次是 8）。所以发现 #2 在真实环境下会多算"占位值"那么多。
- 真实 `message_start` 还带有假服务器目前没有的字段：`cache_creation.ephemeral_5m_input_tokens` 和 `ephemeral_1h_input_tokens`（两种缓存时长，单价不同）、`service_tier`、`speed`、`inference_geo`。

## 框架层：LangGraph（langgraph 1.2.24，langchain 1.5.2）

`python3 check.py --driver langgraph` 跑 4 个场景：
- 一个手写的单节点 `StateGraph`；
- 一个带工具的 agent（`langchain.agents.create_agent`，运行在 LangGraph 上），分别用 `invoke`、`stream`、`ainvoke` 调用。

agent 每次运行调用两次模型：第一次请求工具，第二次给出回答。假服务器根据请求里是否已经有 `tool_result` 来决定返回哪一步，两步的用量数字各不相同。多次调用的场景按整次运行汇总：带用量的 span 数应等于模型调用次数，所有 span 的 token 之和应等于真值。

**结果：发现 #6 在 LangGraph 下同样成立**
- 每次模型调用都产生 2 个带用量的 span，agent 一次运行（2 次调用）有 4 个，token 之和是 2 倍。
- span 树把机制看得很清楚（OpenLLMetry）：图节点 `execute_task model` 下面，SDK 原生 span 和 LangChain 的 `ChatAnthropic.chat` 是**兄弟节点**。图节点会把自己设为当前上下文，所以 SDK span 能挂上去；但 LangChain 的 LLM span 不会，所以它没能成为 SDK span 的父节点。
- **没有出现 3 倍**：图、节点、工具、agent 这些上层 span 都不带用量。
- 用户看到的数字（有外部 span）：

| 装法 | Phoenix 成本 | Langfuse 成本 | Langfuse generation |
|---|---|---|---|
| 真值 | $0.033288 | $0.033288 | 7 |
| OpenLLMetry：只装 LangChain | ❌ 2.000× | ❌ 2.000× | ❌ 14 |
| OpenLLMetry：LangChain + Anthropic | ❌ 2.000× | ❌ 2.000× | ❌ 14 |
| OpenInference：只装 LangChain | ❌ 2.000× | ❌ 2.000× | ❌ 14 |
| OpenInference：LangChain + Anthropic | ❌ 1.693× | ❌ 1.693×（2 条无成本） | ❌ 14 |

- **"负负得正"的假通过**：OpenInference LangChain + Anthropic 的 agent 流式场景在 span 层显示 ✅。原因是它的 Anthropic span 跑到了图外面，自成一条 trace，而且用量为空（发现 #7），恰好抵消了重复。数字对了，但这是两个 bug 叠在一起，任何一个被修掉，结果就会变错。
- `ANTHROPIC_OPEN_TELEMETRY=false` 的效果和 LangChain 场景相同：前三种装法恢复正确，"OpenInference：LangChain + Anthropic"仍然是 2 倍。

**小问题：OpenInference 的 LangChain span 在非流式调用时缺少 `llm.token_count.total`**（流式时有）。Phoenix 和 Langfuse 会自己计算合计，所以不影响看板，只算一个规范偏差。

## 1 小时缓存写入的计价

Anthropic 对缓存写入按时长分档计价：5 分钟是基础输入价的 1.25 倍，1 小时是 2 倍。以 Claude Sonnet 4.5 为例，分别是 $3.75/M 和 $6/M。API 在 `usage.cache_creation_input_tokens` 里给总数，在 `usage.cache_creation.ephemeral_5m_input_tokens` / `ephemeral_1h_input_tokens` 里给分档明细（只在 `message_start` 中出现）。

`TRACECHECK_ONLY=1h,mixed python3 check.py` 跑 3 个场景：全部为 1 小时缓存写入、5 分钟与 1 小时混合写入（400 + 1500）、1 小时缓存写入的流式调用。

**发现 #8：1 小时缓存写入被按 5 分钟的价格计算，成本少算**
- **规范本身有缺口**：OTel GenAI 和 OpenInference 都只有一个笼统的 `cache_write`，没有区分时长的字段。只收到标准字段的后端，从原理上就无法算对价格。
- **插桩层**：只有 Anthropic SDK 自带的 span 记录了分档明细，用的是私有字段 `anthropic.usage.cache_creation.ephemeral_{5m,1h}_input_tokens`。OpenLLMetry 自己的 span 和 OpenInference 只记录总数，时长信息丢失。
- **后端层**：

| 插桩 | 真值 | Phoenix | Langfuse |
|---|---|---|---|
| OpenInference | $0.038628 | ❌ $0.026703（0.691×，全部按 5 分钟计价） | ❌ $0.026703（0.691×） |
| OpenLLMetry（含 SDK 原生 span） | $0.038628 | ❌ $0.053421（1.383×） | ❌ $0.065346（1.692×） |

  - **Phoenix 不读** SDK 的私有字段：两个 span 都按 5 分钟计价，再叠加重复计数，结果是 1.383×，一个多算一个少算混在一起。
  - **Langfuse 读**：它有 `input_cache_creation_5m` / `input_cache_creation_1h` 两个用量字段，SDK 原生 span 被正确计价（1900 个 1 小时缓存 token 算成 $0.0114），OpenLLMetry 自己的 span 仍按 5 分钟计价。1.692× = 一份正确价格 + 一份 5 分钟价格。
- **两个问题互相牵制**：SDK 原生 span 是重复计数（发现 #1）的来源，同时又是唯一带着时长信息的数据源。用 `ANTHROPIC_OPEN_TELEMETRY=false` 解决重复计数之后，1 小时缓存就只能按 5 分钟计价了。
- **影响多大**：对 1 小时缓存写入这部分，成本少算 37.5%（$3.75 vs $6）。长时间运行的 agent、批处理任务倾向于使用 1 小时缓存，受影响最大。
- 已知：[openinference#4462](https://github.com/Arize-ai/openinference/issues/4462)（2026-11-24，未修复）；规范层面只有泛泛讨论计费字段的 [semconv-genai#503](https://github.com/open-telemetry/semantic-conventions-genai/issues/503)，还没有具体提案。Phoenix 不读 SDK 私有字段这一点没搜到相关 issue。

## 上下文传播与流的生命周期

`python3 check_context.py` 跑三组场景，每次调用都包在一个应用自己的 span（`app.request.N`）里。并发任务各用不同的场景（缓存写入 / 缓存读取 / thinking），所以一旦 usage 挂错了父 span，或者在并发流之间串了，都能看出来。对比三种配置：只有 SDK 自带 tracing、OpenLLMetry、OpenInference。

假服务器的流式响应改成了 HTTP/1.1 分块传输，和真实 API 一致。之前用的 HTTP/1.0 下，断开连接就等于响应正常结束，SDK 不会报错，测出来的是假象；改了之后中途断开会抛 `RemoteProtocolError`，与 [anthropic-sdk-python#1470](https://github.com/anthropics/anthropic-sdk-python/issues/1470) 里真实环境的报错相同。

| 场景 | SDK 自带 | OpenLLMetry | OpenInference |
|---|---|---|---|
| asyncio 并发 3 个调用（非流式 / 流式 / `stream()` 助手） | ✅ | ✅ 父子关系正确；流式仍有 #2 的 +1 | ✅ |
| 线程池，不传上下文 | ❌ 孤儿 span | ❌ 孤儿 span | ❌ 孤儿 span |
| 线程池，`contextvars.copy_context()` | ✅ | ✅ | ✅ |
| 读到一半主动停止（`break`、`with` 块、`stream()` 助手；同步和异步共 5 种） | ✅ | ❌ **span 消失** | ✅ |
| 流中途断网（同步） | ✅ ERROR | ❌ **span 消失** | ✅ ERROR |
| 流中途断网（异步） | ✅ ERROR | ⚠️ ERROR，但输入 token 记为 0 | ✅ ERROR |

**asyncio 并发没有问题。** 三家插桩都把 span 挂在正确的父 span 下，并发流之间也没有串数。

**线程池里的孤儿 span 不是插桩的 bug。** OTel 的上下文存在 `contextvars` 里，`ThreadPoolExecutor` 默认不会把它带进工作线程，所以线程里的调用各自成了一个新 trace，和发起它的请求断开。修法是用 `contextvars.copy_context().run` 提交任务，或者装 `opentelemetry-instrumentation-threading`。这是应用侧常踩的坑：看板上会多出一堆找不到来源的 LLM 调用，按请求或用户汇总成本时这些钱会算不进去。

**发现 #9：流没读完，OpenLLMetry 就把整次调用丢了**
- OpenLLMetry 的流包装器只在迭代器抛出 `StopIteration`（流正常读完）时才结束 span。`close()`、`with` 块退出、垃圾回收、读取中途出错都不会结束它（见 `opentelemetry/instrumentation/anthropic/streaming.py`）。没结束的 span 永远不会被导出。
- 真实应用里这很常见：用户点了"停止生成"、客户端断开、拿到需要的内容后提前退出、网络中断。这些调用的输入 token 已经被计费（本例 1954 个），但在 OpenLLMetry 的数据里**完全不存在**。
- 又一次两难：此时只有 SDK 自带的 span 记录了这次调用。如果按 #1 的建议设置 `ANTHROPIC_OPEN_TELEMETRY=false` 去掉重复，这些调用就彻底看不见了。
- 异步流中途断网时，OpenLLMetry 的 span 会结束并标记 ERROR，但输入 token 记成 0，`message_start` 里已经拿到的 1954 也丢了。
- 已知：主动停止是 [openllmetry#4536](https://github.com/traceloop/openllmetry/issues/4536)（2026-10-01），同步流中途失败是 [openllmetry#4643](https://github.com/traceloop/openllmetry/issues/4643)，修复 PR #4539、#4705 都没合并。同一类问题在 OpenAI、Google GenAI、Bedrock 的插桩里也有人报过（#4532、#4555、#4556）。

**小问题：主动停止时 span 的状态不一致。** 用户主动停止不算错误，SDK 自带 span 和 OpenInference 的同步流都是 UNSET，但 OpenInference 的异步流如果不用 `async with`、直接 `break`，会标记 ERROR（推测是把流对象回收时的 `GeneratorExit` 当成了异常），会抬高错误率看板。

## 大载荷

每个场景连续发 3 次调用：小、**大**、小。大的分别是 100 KB、2 MB、8 MB 文本，以及一张 3 MB 的 base64 图片。先看插桩层 span 有多大（`check_payload.py`），再看后端收没收到（`backend_payload.py`）。对照组是 OTel 两种 span 处理器：SimpleSpanProcessor（每个 span 结束时立即同步导出）和 BatchSpanProcessor（攒一批再导出，Traceloop.init、Langfuse SDK 等默认用这个）。

**插桩层：完整内容原样写进 span，没有任何截断**

| 插桩 | 8 MB 文本 → span 大小 | 3 MB 图片 → span 大小 | 内容写在哪 |
|---|---|---|---|
| SDK 自带 | 0.2 KB | 0.2 KB | 不记录内容 |
| OpenLLMetry | 8.0 MB | 3.0 MB（base64 原样） | `gen_ai.input.messages` |
| OpenInference | **16.0 MB** | 3.0 MB（base64 原样） | `input.value` 和 `llm.input_messages.*` **各存一份** |

- OpenInference 有 `base64_image_max_length`（默认 32000）用来隐藏图片，`llm.input_messages` 里的图片确实被去掉了，但 `input.value`（整个请求参数的 JSON）里 3 MB base64 原封不动。同类的绕过在 google-genai（[openinference#3958](https://github.com/Arize-ai/openinference/issues/3958)）和 litellm（[#4206](https://github.com/Arize-ai/openinference/issues/4206)）的插桩里报过，anthropic 的没搜到。
- 即使是小调用，OpenInference 每个 span 也有 18 KB，因为系统提示词同样存了两份。

**后端层：走 HTTP 都收到了，走 gRPC 超过 4 MiB 就丢**

| 传输方式 | 结果 |
|---|---|
| OTLP/HTTP → Phoenix | ✅ 全部收到，16 MB 的 span 也完整保存 |
| OTLP/HTTP → Langfuse | ✅ 全部收到，8 MB 的 input 完整保存 |
| OTLP/gRPC → Phoenix，Simple 处理器 | ❌ 大 span 被拒（`larger than max (16019653 vs. 4194304)`），前后两个小调用正常 |
| OTLP/gRPC → Phoenix，**Batch 处理器** | ❌ **3 次调用全部丢失**：大 span 和小 span 在同一批，整批被拒 |

**发现 #10：一个大请求能把同一批里其他调用的 token 和成本一起带走**
- gRPC 的默认接收上限是 4 MiB。Phoenix 是这个值，OTel Collector 的 OTLP gRPC 接收端默认也是（`max_recv_msg_size_mib: 4`），而生产环境大多是"应用 → Collector → 后端"这样部署的。
- 4 MiB 并不大：100 万 token 上下文约 4 MB 文本；Anthropic 单张图片上限 5 MB、单个请求可带多张图片或 PDF。OpenInference 把内容存两份，2 MB 的 prompt 就已经贴着上限了（本例 4.02 MB，刚好没超）。
- 丢失是**静默**的：只在应用日志里打一条导出失败的警告，应用照常运行，后端看板上就是少了几次调用、少了一截成本，没有任何提示。
- 用 Batch 处理器时，被连累的是**同一批里所有无关的调用**，不只是那个大请求。
- 用 Simple 处理器时，导出失败还会先重试一次再放弃。导出发生在调用方线程里，这次 LLM 调用因此**多等了约 7 秒**（8.0 秒 vs 1.2 秒）。大小超限重试也没用，OTLP 规范只允许服务端明确表示可恢复时才重试 `RESOURCE_EXHAUSTED`。
- 修法已验证：设置 `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000`，OTel SDK 会把每个属性截到 10 万字符，8 MB 和图片场景全部送达，token 数一个不少。也可以关掉内容记录（OpenLLMetry `TRACELOOP_TRACE_CONTENT=false`，OpenInference `OPENINFERENCE_HIDE_INPUTS=true`），代价是调试时看不到 prompt。
  - **2026-11-30 更正：这个修法只对"单个超大 span"有效。** 它只限制每个属性的长度，不限制 span 的总大小，更不限制一批的总大小。一批中等大小的 prompt 累积超限时，它挡不住（实测 0/40），见 #22。
- 已知：插桩层没搜到 issue；OTel Python 有一个相邻的 [opentelemetry-python#4533](https://github.com/open-telemetry/opentelemetry-python/issues/4533)（HTTP 413 时的重试行为）。

**存储放大（推算，未实测）**：两家后端都把每次调用的完整上下文存一份。agent 每轮都会把整段历史重新发一遍，prompt caching 让 API 这边便宜了 90%，但 trace 存储不去重。一个 50 轮、平均上下文 400 KB 的会话，光输入内容就要存约 20 MB，用 OpenInference 时翻倍。按摄入量计费的可观测性产品（Datadog、Langfuse Cloud 等）账单会随之上涨。

## 旧版本矩阵

`matrix.py` 在旧版本上重跑 12 个 SDK 场景。字段名在各版本语义规范间改过名，改名不算计数错误，所以这里比的是**数字**：输入总数对不对、输出对不对、有没有 reasoning、每次调用有没有 SDK 自带的重复 span。每个插桩版本跑两种组合：配**同期**的 anthropic SDK（该插桩发布当天之前的最新版），和配**最新**的 anthropic SDK（只升级了 SDK、插桩没动的用户）。

**关键时间线**

| 日期 | 事件 | 后果 |
|---|---|---|
| 2026-05-31 | OpenLLMetry 0.61.0 开始记录流式调用的 usage | 之前所有流式调用**完全没有 token 数**；从这一版开始就带着 #2 的 +1，不是后来退化的 |
| 2026-08-20 | anthropic 1.0.0 删掉旧的 `resources.completions` | OpenInference 1.x 及更早版本在 `instrument()` 时直接抛 `ModuleNotFoundError`，应用启动失败。OpenInference 1.1.2 声明的依赖是 `anthropic >= 0.84.0`，没有上限，pip 拦不住 |
| 2026-10-14 | anthropic 1.14.0 自带 OTel tracing，默认开启 | **所有**插桩的旧版本都开始重复计数（#1）。用户只升级了 SDK，什么都没改，成本看板就翻倍 |
| 2026-10-23 | OpenInference 3.1.0 加上 reasoning token | |
| 2026-10-29 | OpenInference 3.2.0 接管 SDK 自带 span | 重复计数修复，SDK 发布后 15 天 |
| 2026-11-30 | OpenLLMetry 0.63.1（最新） | 重复计数仍未修复，SDK 发布后已经 47 天 |

**OpenLLMetry 各版本**（anthropic 同期 / 最新）

| 版本 | 重复 span | 输入对 | 输出对 | reasoning |
|---|---|---|---|---|
| 0.50.1 | 无 / 5 个非流式场景有 | 5/12（流式无 usage） | 5/12 | 无 |
| 0.55.0、0.60.0 | 无 / 全部 | 5/12（流式无 usage） | 5/12 | 无 |
| 0.61.0 – 0.62.4 | 无 / 全部 | 12/12 | 5/12（流式 +1） | 无 |
| 0.63.1 | 全部 / 全部 | 12/12 | 5/12（流式 +1） | 无 |

缓存写入的字段名：0.50.1 用 `gen_ai.usage.cache_creation_input_tokens`，0.55.0 起改成 `gen_ai.usage.cache_creation.input_tokens`，两个都不是规范名（#3）。

**OpenInference 各版本**（anthropic 同期 / 最新）

| 版本 | 重复 span | 输入、输出对 | reasoning |
|---|---|---|---|
| 1.0.6、1.1.2 | 无 / **启动崩溃** | 12/12 / — | 无 |
| 2.1.7、3.0.3 | 无 / 全部 | 12/12 | 无 |
| 3.1.0 | 全部 / 全部 | 12/12 | 3/3 |
| 3.2.0 – 3.3.9 | 无 / 无 | 12/12 | 3/3 |

**发现 #11：升级的明明是另一个包，看板上的数字却变了**
- 观测数据的正确性取决于"插桩版本 × SDK 版本"这个组合，而这两个包是各自独立升级的。三种情况全部实测复现：
  1. **数字悄悄翻倍**：anthropic ≥ 1.14.0 配 OpenLLMetry 任意版本，或配 OpenInference < 3.2.0。
  2. **应用启动崩溃**：anthropic ≥ 1.0.0 配 OpenInference < 2.0。
  3. **什么都不记录**：OpenInference 3.3.9 要求 `anthropic >= 1.8.0`，装在更老的 SDK 上只打一行警告就放弃插桩，0 个 span，应用照常运行。这个限制写在插桩的 `instrumentation_dependencies()` 里，不在包的安装依赖里，pip 会照装不误。
- 正确与否完全看版本组合，而每个组合又可能悄悄出错。可观测性团队没办法靠"装上就行"，需要像本项目这样的回归测试，在升级任何一个包之前先跑一遍。
- OpenInference 跟进 SDK 变化的速度（3.2.0，15 天）明显快于 OpenLLMetry（47 天还没跟上）。

**局限**：同期组合只钉住了 anthropic 和插桩本身，`opentelemetry-sdk`、`wrapt` 用的是最新版。所以 OpenLLMetry 0.45.6（`No module named 'opentelemetry._events'`）和 OpenInference 0.1.20（`wrap_function_wrapper()` 参数不兼容）都没跑起来。这本身也说明：老插桩配新的 OTel SDK 或 wrapt，同样会在启动时崩溃。

## OpenAI provider（openai 3.60.0）

`mock_openai.py` 是一个假的 OpenAI API，实现了 Chat Completions 和 Responses 两套接口，有两个场景：长系统提示词命中缓存（prompt 2006，其中缓存 1920，输出 300），以及推理模型（prompt 120，输出 900，其中 reasoning 640）。`check_openai.py` 跑 11 个场景：非流式、带 `include_usage` 的流式、不带 `include_usage` 的流式、Responses 非流式和流式、异步。

**OpenAI 的缓存语义和 Anthropic 正好相反**：`prompt_tokens`（Responses API 里叫 `input_tokens`）**已经包含**缓存 token，`cached_tokens` 是它的子集。所以正确的 span 应该是 input = `prompt_tokens`，不能像 Anthropic 那样再把缓存加回去。

对比 4 种配置：不装插桩、OpenLLMetry（`opentelemetry-instrumentation-openai` 0.63.1）、OpenInference（`openinference-instrumentation-openai` 0.1.77），以及 OTel 官方 contrib 的 `opentelemetry-instrumentation-openai-v2` 2.4b0。

| 场景 | OpenLLMetry | OpenInference | OTel 官方 openai-v2 |
|---|---|---|---|
| Chat 非流式 / 流式 / 异步：输入、输出、缓存 | ✅ | ✅ | ⚠️ 输入输出对，**不记缓存** |
| Chat 非流式：reasoning | ⚠️ 记成非规范名 `gen_ai.usage.reasoning_tokens` | ✅ | ❌ 不记 |
| Chat 流式：reasoning | ❌ 不记 | ✅ | ❌ 不记 |
| Responses API 非流式 / 流式 | ✅（reasoning 同样是非规范名） | ✅ | ❌ **完全没有 span** |
| 不带 `include_usage` 的流式 | 无 usage | 无 usage | 无 usage |

**好消息**：
- 三家都没有把缓存重复加进 input，OpenAI 的"已包含"语义都处理对了。
- OpenAI SDK 不自带 tracing（不装插桩时 0 个 span），所以没有 Anthropic 那样的重复计数（#1）。
- OpenInference 11 个场景全部正确。

**发现 #12：OTel 官方的 OpenAI 插桩，装上最新的 SDK 就直接崩溃**
- openai 3.0.0（2026-08-12）把 HTTP 库从 `httpx` 换成了 `httpx2`，而 openai-v2 还在 `utils.py` 里 `from httpx import URL`。环境里如果没有别的包顺带装上 httpx，`import` 时就抛 `ModuleNotFoundError: No module named 'httpx'`。
- 补装 httpx 之后还有第二个崩溃：它依赖 `opentelemetry-util-genai>=0.4b0.dev`，没有版本上限。util-genai 1.2b0 起删掉了 `opentelemetry.util.genai.instruments` 模块（1.1b0 还能用），导入时又报 `ModuleNotFoundError`。要把 util-genai 钉在同期的 0.4b0 才能跑起来。
- 跑起来之后：不记缓存 token，不记 reasoning token，Responses API 一个 span 都没有。main 分支已经有 `patch_responses.py`，但 PyPI 上最新版还是 2026-05-01 发布的 2.4b0，已经 7 个月没有发版。
- 这和 #11 是同一类问题：版本组合决定了插桩能不能用。这次连"官方参考实现"都没躲过，用户按 OTel 文档装上之后，要么应用起不来，要么数据缺一大块。
- 已知（2026-11-30 补充查重后更正）：这个包已经弃用，开发迁到了 [opentelemetry-python-genai](https://github.com/open-telemetry/opentelemetry-python-genai)，新包名是 `opentelemetry-instrumentation-genai-openai`。util-genai 的导入崩溃是 [genai#997](https://github.com/open-telemetry/opentelemetry-python-genai/issues/997)，维护者已有修复 PR [contrib#5260](https://github.com/open-telemetry/opentelemetry-python-contrib/pull/5260)；httpx 的导入崩溃在 [contrib#4953](https://github.com/open-telemetry/opentelemetry-python-contrib/issues/4953) 的评论里已经有人报过。不记缓存和 reasoning 这两项没有再单独查。

**发现 #13：OpenAI 的流式调用默认没有 usage，三家插桩都只是悄悄记成空**
- Chat Completions 的流式响应只有在请求里设置 `stream_options={"include_usage": true}` 时才带 usage，这不是默认行为。不设置的话，三家插桩都产生一个没有任何 token 数的 span，后端会按 $0 计费，没有任何警告。
- 三家都没有替用户补上 `include_usage`，也都不再估算 token 数。OpenLLMetry 以前可以用 tiktoken 估算（[openllmetry#2898](https://github.com/traceloop/openllmetry/issues/2898)），0.63.1 里已经没有这段代码了。
- 这不算插桩 bug，API 本身就没有返回 usage。但用户的直观感受是"装了可观测性工具，成本却是 0"。工具至少应该在 span 上标记"usage 缺失"，把它和"真的是 0"区分开。

**OpenLLMetry 的 reasoning 问题**：OpenAI 非流式时记了，但字段名是 `gen_ai.usage.reasoning_tokens`，规范名是 `gen_ai.usage.reasoning.output_tokens`，按规范解析的后端读不到。流式时则完全不记，即 [openllmetry#4660](https://github.com/traceloop/openllmetry/issues/4660)（2026-10-25，未修复）。对比一下：Anthropic 侧它根本不记 reasoning（#4）。

### OpenAI 在后端的计价

`backend_openai.py` 把同一次调用同时发给 Phoenix 和 Langfuse（一个进程里挂两个 OTLP exporter），然后比较两边算出的成本。真值用 OpenAI 的 gpt-5 官方价格，和 Langfuse 内置价格表一致：输入 $1.25/M，缓存输入 $0.125/M，输出 $10/M（含 reasoning）。

OpenAI 的两个"子集"语义是计价陷阱：`prompt_tokens` 包含缓存 token，`completion_tokens` 包含 reasoning token。后端如果把"输入"和"缓存读取"各算一遍，或者把"输出"和"reasoning"各算一遍，又没有先减掉子集，这部分 token 就会被重复收费。

| 插桩 | 场景 | Phoenix | Langfuse |
|---|---|---|---|
| OpenLLMetry | 缓存（Chat / Responses，同步 / 异步 / 流式） | ✅ | ✅ |
| OpenLLMetry | reasoning：Chat 非流式、Responses 非流式和流式 | ✅ | ❌ **1.699×** |
| OpenLLMetry | reasoning：Chat 流式 | ✅ | ✅（碰巧对，见下） |
| OpenInference | 全部 8 组 | ✅ | ✅ |
| OTel 官方 openai-v2 | 缓存 | ❌ 1.645× | ❌ 1.645× |
| OTel 官方 openai-v2 | reasoning | ✅ | ✅ |

**两个后端都正确处理了缓存的"包含"语义**：拆成 86 个原价输入 + 1920 个缓存输入。Langfuse 对 OTel 字段名和 OpenInference 字段名都是先减掉子集再计价。

**发现 #14：Langfuse + OpenLLMetry 把 OpenAI 的 reasoning token 收了两次钱**
- 多收的 $0.0064 正好是 640 个 reasoning token × $10/M。Langfuse 存下来的用量是 `output: 900` 加上 `reasoning_tokens: 640`，`total` 也被抬高成 1660（实际 1020）。
- 手工构造 span 做对照，结果确认问题出在字段名上：
  - 规范名 `gen_ai.usage.reasoning.output_tokens`：Langfuse 拆成 `output 260` + `output_reasoning_tokens 640`，成本正确。
  - OpenLLMetry 用的 `gen_ai.usage.reasoning_tokens`：Langfuse 不认识这个字段，当作额外的用量类型原样存下，**不从 output 里扣**。而它内置价格表里正好有 `reasoning_tokens` 这个价格键（上游默认价格表 199 个模型里有 81 个；本地数据库显示 207 个，多出来的 8 个是早期迁移遗留），于是又按输出价格收了一遍。
  - Phoenix 不认识这个非规范字段，直接忽略，全部按输出计价，所以结果反而是对的。
- 三方各自都说得通，组合起来就多收钱：OpenLLMetry 用了非规范字段名（和 #3 的缓存字段名是同一类问题）；Langfuse 对不认识的 `gen_ai.usage.*` 字段一律透传；价格表又给了这个透传字段一个价格。
- 不同 provider 的语义还相互冲突：OpenAI 的 reasoning 是 output 的**子集**，Gemini 的 thinking token 是 output **之外**另算的。[langfuse#16508](https://github.com/langfuse/langfuse/issues/16508)（2026-08-24）要求的正是"给 reasoning 计价"，这对 Gemini 是对的；但同一个价格键用在 OpenAI 的数据上就变成了重复收费。只看字段名，后端无法知道它是不是子集。
- Chat 流式碰巧算对，是因为 OpenLLMetry 在流式时根本不记 reasoning（[openllmetry#4660](https://github.com/traceloop/openllmetry/issues/4660)）。**等 #4660 修好，流式调用也会开始被多收钱。**又是一次"两个错误互相抵消"。
- 推理模型的输出里 reasoning 往往占大头（本例 640/900），所以多收的比例很高：本例 1.699×。
- 已知（2026-11-30 补充查重后更正）：还没有 issue 报告这个重复收费现象，但开放中的 PR [langfuse#16664](https://github.com/langfuse/langfuse/pull/16664) 会把 `reasoning_tokens` 当作 output 的子集处理，能修好它。[#16508](https://github.com/langfuse/langfuse/issues/16508) 讲的是相反方向（reasoning 没被计价），曾被自动关闭，现已重新打开；配套的 PR #16509 只做计价回退、不做扣减，单独合并的话会扩大这个问题。

**OTel 官方插桩的缓存问题落到账单上**：它不记缓存 token（#12），两个后端只能把 2006 个输入 token 全部按原价算，命中缓存的调用被多收 64.5%。缓存命中率越高，多收得越多。

## Gemini provider（google-genai 3.6.1）

`mock_gemini.py` 是一个假的 Gemini API，实现了 `generateContent` 和 `streamGenerateContent`。场景和 OpenAI 那一节对齐：缓存（prompt 2006，其中缓存 1920，输出 300），以及 thinking（prompt 120，可见输出 260 + thinking 640，共计费 900 个输出 token）。gemini-2.5-pro 在 20 万 token 以内那一档的价格和 gpt-5 相同，所以两节的真值可以直接对比。

**Gemini 的语义又是另一种**：`promptTokenCount` 包含缓存（和 OpenAI 一样）；但 thinking token（`thoughtsTokenCount`）**不包含**在 `candidatesTokenCount` 里，是另算的（和 OpenAI 相反）。OTel 规范的 `gen_ai.usage.output_tokens` 指的是整个响应，reasoning 是它的子集，所以正确的 span 应该是 output = candidates + thoughts = 900。流式响应的每个 chunk 都带 usage，而且是累计值，把各 chunk 相加就会多算。

**插桩层**（6 个场景：非流式 / 流式 × 缓存 / thinking，以及异步）

| 插桩 | 结果 |
|---|---|
| 不装插桩 | google-genai 不自带 tracing，0 个 span |
| OpenLLMetry（`opentelemetry-instrumentation-google-generativeai` 0.63.1） | ✅ output 正确加成 900，流式取最后一个 chunk；reasoning 又用了非规范名 `gen_ai.usage.reasoning_tokens` |
| OpenInference（`openinference-instrumentation-google-genai` 1.6.7） | ✅ 全部正确 |
| OTel 官方 contrib（`opentelemetry-instrumentation-google-genai` 1.3b0），google-genai 3.6.1 | ❌ **0 个 span** |
| 同上，google-genai 2.34.0 | ✅ 全部正确，另外多报了按模态拆分的子计数（`gen_ai.usage.text.input_tokens` 等） |

三家都正确处理了"thinking 在 candidates 之外"的语义，流式也都没有把 chunk 相加。

**发现 #15：OTel 官方的 Gemini 插桩，在最新 SDK 上什么都不记录**
- 它声明只支持 `google-genai>=1.32.0,<3`，而 google-genai 3.0.0 在 2026-11-06 发布。装在 3.x 上只打一行警告（`... falls outside of that range, so nothing can be instrumented`），然后放弃插桩，0 个 span，应用照常运行。
- 和 #11 里 OpenInference 的版本下限是同一种失效方式，只是这次卡在上限：SDK 一升级大版本，官方插桩就整个失效。加上 #12 的 OpenAI 插桩，OTel 官方的两个主流 LLM 插桩在最新 SDK 上一个导入就崩，一个什么都不记录。
- 已知（2026-11-30 补充查重后更正）：这个包现在在 [opentelemetry-python-genai](https://github.com/open-telemetry/opentelemetry-python-genai) 仓库，main 上已经由 [genai#1068](https://github.com/open-telemetry/opentelemetry-python-genai/pull/1068)（2026-11-14 合并）支持 google-genai 3.x，只是还没发新版本。

**后端计价**（`backend_openai.py gemini`，4 组场景 × 3 家插桩 × Phoenix / Langfuse）：**全部正确**，包括 OpenLLMetry。

**#14 的补充：重复收费取决于具体是哪个模型**
- OpenLLMetry 在 Gemini 上用的也是 `gen_ai.usage.reasoning_tokens`，Langfuse 同样把它存成额外的 `reasoning_tokens` 用量，**但这次没有多收钱**。原因是 Langfuse 内置价格表里，gemini-2.5-pro 没有 `reasoning_tokens` 这个价格键，这部分用量没被计价。
- 有这个价格键的模型：gpt-5 系列、o 系列，以及多个 Claude 模型（上游默认价格表 199 个模型里共 81 个）。没有的：所有 Gemini 模型。
- 所以同一个插桩、同一个字段，换一个模型就从"正确"变成"多收 70%"。用户切换模型之后看到成本突变，很难想到原因是一张价格表里有没有某个键。

**发现 #16：Langfuse 把规范里的模态子计数当成额外 token，token 总数虚高 2.7 倍**
- OTel 规范（development 阶段）新增了按模态拆分的子计数，例如 `gen_ai.usage.text.input_tokens`、`gen_ai.usage.text.cache_read.input_tokens`。规范写明它们是 `input_tokens` 的拆分，不是额外的 token。
- OTel 官方 Gemini 插桩会报这些字段。Langfuse 不认识，于是当作额外的用量类型存下，**还加进了 total**：缓存场景 total = 6232，实际是 2306（2.7×）；thinking 场景是 1140，实际是 1020。
- 成本没受影响，因为这些键没有价格。但按 token 数做的看板、配额和告警都会虚高。
- 这和 #14 是同一个根因：Langfuse 对不认识的 `gen_ai.usage.*` 字段一律原样透传，当成独立的、可相加的用量。规范在持续加字段（模态、reasoning、缓存写入……），这种透传策略每多一个字段就多一个出错点。
- 已知（2026-11-30 补充查重后更正）：[langfuse#18588](https://github.com/langfuse/langfuse/issues/18588) 已报告同一问题（源码级复现），修复 PR [#18679](https://github.com/langfuse/langfuse/pull/18679) 未合并。

## OpenLIT（openlit 1.45.0）

起因：有人在 LinkedIn 上介绍自己的做法，用 OpenLIT 自动插桩，同时为每次模型调用手写一个符合 OTel GenAI 规范的 span。这一节测 OpenLIT 本身的 usage 对不对，以及两层 span 叠加的后果。**下面全部是实测**，除非特别注明。

OpenLIT 没有可以传 `tracer_provider` 的 Instrumentor 类。`openlit.init()` 会插桩它能找到的所有库，如果已经存在全局的 SDK TracerProvider 就直接复用，所以 `run_case.py` 在设置好 provider 之后调用 `openlit.init(disable_metrics=True, disable_events=True, disable_batch=True)`。

**发现 #17：装 OpenLIT 会把 Anthropic / OpenAI 的 SDK 降级到旧的大版本**
- 最新版 openlit 1.45.0（2026-08-03 发布）的安装依赖写着 `anthropic>=0.42.0,<1.0.0` 和 `openai>=1.92.0,<3.0.0`；main 分支的 `pyproject.toml` 至今没变。而 anthropic 1.0 在 2026-08-20、openai 3.0 在 2026-08-12 就已经发布。
- 实测：`uv run --with openlit --with anthropic` 解析出来的是 anthropic **0.125.0**。如果强行指定 `anthropic==2.14.0`，uv 会退回到 openlit 1.26.0，而那个版本依赖的 `tiktoken==0.7.0` 在本机编译失败。也就是说，用最新 SDK 的项目要么装不上 OpenLIT，要么装上之后 SDK 被换成了一年前的大版本。
- 用 `--override` 强行配最新 SDK（anthropic 2.14.0、openai 3.60.0）后，OpenLIT 能正常运行，但会**和 Anthropic SDK 自带的 span 重复**，每次调用 2 个带 token 的 span，和 OpenLLMetry 的 #1 一样。用 anthropic 0.125.0 时没有重复，因为那个版本的 SDK 还没有自带 tracing。
- 已知：没搜到 issue。

**Anthropic**（12 个 SDK 场景；anthropic 0.125.0 和强制 2.14.0 两种环境结果相同，2.14.0 时多出上面说的重复 span）

| 项目 | 结果 |
|---|---|
| `gen_ai.usage.input_tokens` | ❌ **不含缓存**：cache_read 场景报 41，规范值是 1954 |
| 缓存读取 | ✅ `gen_ai.usage.cache_read.input_tokens` 1900 |
| 缓存写入 | ❌ 字段名是 `gen_ai.usage.cache_creation.input_tokens`，不是规范名（同 #3） |
| 流式输出 | ✅ 123，没有 #2 的 +1 |
| reasoning | ❌ 不记 |
| 旧版流式格式（`message_delta` 只带输出） | ❌ 缓存读取变成 0（真实 API 已是累计格式，影响小） |

**OpenAI**（11 个场景，两种环境结果相同）

| 项目 | 结果 |
|---|---|
| 输入、输出、缓存（Chat / Responses，同步 / 异步 / 流式） | ✅ |
| reasoning | ❌ 不写规范字段名；读源码看，Responses 路径在 reasoning > 0 时会写非规范的 `gen_ai.usage.reasoning_tokens`（未实测） |
| 流式不设 `include_usage` | ❌ **自己估算 token 并当作真实值上报**，见 #19 |

**发现 #18：OpenLIT 的 Anthropic `input_tokens` 不含缓存，后端和按规范解析的工具都会算错**
- OTel 规范说 `gen_ai.usage.input_tokens` "SHOULD include cached tokens"。OpenLIT 直接用了 Anthropic 原始的 `input_tokens`（不含缓存），源码注释也写明了这一点：它内部算自己的成本时知道要把缓存加上，但写进 span 的是不含缓存的值。
- 进了后端（anthropic 0.125.0 环境，没有重复 span，单看语义的影响；5 个缓存场景）：Phoenix 成本 **0.792×**，项目的输入 token 只显示 **193，实际是 9719**；Langfuse 成本 **0.806×**。两边都少算。
- 下面的严格解析器更糟：它按规范算出的"未缓存输入"是 41 − 1900 = **−1859**，成本是负数。

- 已知（2026-11-30 补充查重）：[openlit#1752](https://github.com/openlit/openlit/issues/1752) 已报告同一问题，修复 PR [#1754](https://github.com/openlit/openlit/pull/1754) 未合并。

**严格按规范解析的消费方**（`strict_cost.py`）

起因：另一位作者用 Rust 写了一个工具，只读 OTel GenAI 规范字段来算成本。这里写一个同样思路的最小解析器（只读 `input_tokens`、`cache_read.input_tokens`、`cache_write.input_tokens`、`output_tokens`，不做任何纠正），把各家插桩为 Anthropic 缓存场景产生的 span 喂进去。价格用 Claude Sonnet 4.5（输入 $3/M，5 分钟缓存写入 $3.75/M，缓存读取 $0.30/M，输出 $15/M）。

| span 来源 | 缓存写入 | 缓存读取 | 流式缓存读取 |
|---|---|---|---|
| Anthropic SDK 自带 | ✅ | ✅ | ✅ |
| OpenLLMetry 自己的 span | ❌ 0.840× | ❌ 0.996× | ❌ 1.002× |
| OpenInference | ❌ $0（只有 `llm.*` 字段） | ❌ $0 | ❌ $0 |
| OpenLIT | ❌ 0.200× | ❌ **−1.222×（负数）** | ❌ −1.222× |

- **#3 对严格解析器的影响实测确认**：OpenLLMetry 的缓存写入字段名不规范，解析器读不到，于是 1900 个缓存写入 token 被当成普通输入，按 $3 而不是 $3.75 计价，成本 0.840×。Phoenix 和 Langfuse 会兼容这个旧字段名，所以在它们那里看不出来（#3 当时的结论）。
- OpenInference 用的是自己的 `llm.token_count.*` 规范，只认 OTel GenAI 字段的工具会把它算成 0，这不算 OpenInference 的错，但用户需要知道。
- 只有 Anthropic SDK 自带的 span 能被严格解析器完全算对。

**发现 #19：OpenAI 流式没有 usage 时，OpenLIT 用"字符数 ÷ 2"估算 token，并当作真实值上报**
- #13 里另外三家插桩都只记空值。OpenLIT 不一样，它用 `general_tokens(text) = ceil(len(text) / 2)` 估算，再写进 `gen_ai.usage.input_tokens` / `output_tokens`，span 上**没有任何"这是估算值"的标记**。
- 英文平均大约 4 个字符 1 个 token，所以这个估算会系统性高估。本例 prompt 有 8702 个字符，OpenLIT 报 4359 个输入 token，用 tiktoken（o200k_base）算出来实际是 1802，**高估 2.42 倍**；输出 "mock reply" 报 5 个，实际是 2 个。
- 估算也看不到缓存命中：命中缓存的调用会被全部按原价计算。
- 好处是成本不再显示为 0；坏处是用户无法区分这个数是真的还是估的。比起"显示 0"，"显示一个看起来很精确的错误数字"更难被发现。
- 已知：没搜到 issue。

**发现 #20：自动插桩 + 手写 GenAI span，两层都带 token 时，两个后端都按 2 倍计费**
- `check_manual_span.py`：OpenLIT 自动插桩，外面再包一个应用自己写的 `chat gpt-5` span，按 GenAI 规范把 `response.usage` 抄进 `gen_ai.usage.*`（帖子作者描述的做法）。发到 Phoenix 和 Langfuse。

| 手写 span | Phoenix 成本 | Langfuse 成本 |
|---|---|---|
| 带 `gen_ai.usage.*` | ❌ **2.00×**（根 span 累计输入 token 4012，实际 2006） | ❌ **2.00×**（2 个 GENERATION，各算一次钱） |
| 不带 token，只有操作名和模型（对照组） | ✅ 1.00× | ✅ 1.00×（手写 span 仍被识别为 GENERATION，但没有计价） |

- 两个后端都不会对父子 span 做去重。只要两层都带 token，按 trace 汇总的成本和 token 就翻倍。
- 建议：手写的业务 span 不要再写 `gen_ai.usage.*`，或者不用 `gen_ai.operation.name` 这类会让后端把它识别成 LLM 调用的属性，把 token 留给插桩层去报。

## OTel Collector 的默认接收上限（otelcol-contrib 0.166.0）

起因：#10 是直接发到 Phoenix 的 gRPC 端口测的，Collector 的 4 MiB 默认值当时只是文档上的说法。这一节用 docker 跑 `otel/opentelemetry-collector-contrib:0.166.0`，OTLP 接收端**不设 `max_recv_msg_size_mib`**（默认配置），转发到 debug + file exporter 来数收到的 span。复用 `payload/text_2m` 和 `payload/text_8m` 两个"小、大、小"场景，插桩用 OpenInference（它把内容存两份，8 MB 的 prompt 变成约 16 MB 的 span）。

这一节由 agy 执行（脚本和原始结果在 `collector/`：`run_experiment.py`、`RESULT.md`、`raw_results.json`），我重新抽查了其中最关键的两条，结果一致（标注"已复核"）。**全部为实测**，除非特别注明。

| Collector 配置 | 协议 | 处理器 | 大调用 | 应用侧错误 | Collector 收到 / 期望 |
|---|---|---|---|---|---|
| 默认 | gRPC | Simple | 2 MB | 无 | 3 / 3 |
| 默认 | gRPC | Simple | 8 MB | `RESOURCE_EXHAUSTED (16019671 vs. 4194304)` | **2 / 3**（大 span 丢失） |
| 默认 | gRPC | Batch | 2 MB | 无 | 3 / 3 |
| 默认 | gRPC | **Batch** | 8 MB | `RESOURCE_EXHAUSTED (16058369 vs. 4194304)` | **0 / 3**（已复核） |
| `max_recv_msg_size_mib: 64` | gRPC | Simple / Batch | 8 MB | 无 | 3 / 3 |
| 默认 | HTTP | Simple / Batch | 2 MB、8 MB | 无 | 3 / 3 |

**发现 #21：Collector 默认配置下，一个大请求会让同批调用全部丢失，而 Collector 自己一行日志都不打**
- #10 的结论在 Collector 上完全复现：OTLP gRPC 接收端默认上限 4 MiB（4,194,304 字节）；应用侧用 BatchSpanProcessor 时，一个超限的大 span 会让同一批里的小调用一起被拒。只把 `max_recv_msg_size_mib` 调成 64，8 MB 场景就能全部通过，可见原因就是这个默认值。
- **Collector 侧完全静默**：默认 info 日志级别下，被拒的请求在 Collector 日志里没有任何 error 或 warn（已复核：0 行）。错误只返回给应用侧的 exporter，而那边只打一条警告。运维如果只看 Collector 的日志和指标，是发现不了的。
- **OTLP/HTTP 接收端也有默认上限，是 20 MiB**（已复核：20,971,520 字节能通过大小检查，多 1 个字节就返回 `400 http: request body too large`）。所以 8 MB 场景走 HTTP 能过，只是因为约 16 MB 还没到 20 MiB。
- 推测（未测）：走 HTTP 时，一批 span 合计超过 20 MiB（例如同一批里有两个 8 MB 的 prompt，用 OpenInference 时合计约 32 MB），Batch 处理器同样会整批丢失。
- 生产环境的常见部署是"应用 → Collector → 后端"。改大 Collector 的上限之后，下一跳（gRPC exporter 或后端的接收端）也可能有自己的上限，需要逐跳检查。

## Anthropic TypeScript SDK 自带的 tracing（@anthropic-ai/sdk 1.14.0）

起因：有人提到"用 Anthropic 库自带的 OpenTelemetry 导出"，但没说是哪种语言的 SDK。#1 测的是 Python SDK，这一节补测 TypeScript SDK。由 agy 执行（`ts_sdk/test_tracing.mts`、`ts_sdk/RESULT.md`），我核对了 npm 发布时间和 CHANGELOG，并重跑了测试脚本，结果一致。**全部为实测**，除非特别注明。

- **自带 tracing，默认开启**。CHANGELOG 记录在 **0.134.0（2026-10-14）** 加入"native support for OpenTelemetry tracing"，和 Python SDK 1.14.0 是同一天。之后版本号从 0.134.0 直接跳到 1.0.0（2026-10-21）。`@opentelemetry/api` 是它的直接依赖。
- instrumentation scope 是 `com.anthropic.sdk.typescript`，span 名 `anthropic.messages.create`。
- 关闭方式：环境变量 `ANTHROPIC_OPEN_TELEMETRY=false`，或构造参数 `new Anthropic({ openTelemetry: false })`。实测关闭后 0 个 span，也不再注入 `traceparent`。
- 没有注册全局 TracerProvider 时没有副作用：不产生 span，不注入 trace 头，也不报错。
- **token 字段全部正确**：`gen_ai.usage.input_tokens` 1954（包含缓存）、`cache_read.input_tokens` 1900、`cache_write.input_tokens` 13、`output_tokens` 123；流式（累计格式）取最终值，没有重复累加。
- 结论：两种语言的 Anthropic SDK 从 2026-10-14 起都默认自带 tracing。所以 #1 的重复计数风险对 TypeScript 项目同样存在：只要应用注册了全局 TracerProvider，又另外装了第三方的 Anthropic 插桩，就可能一次调用两个带 token 的 span。推测，未测：没有在 JS 侧实际搭配第三方插桩（例如 OpenLLMetry-JS）验证。

## 补充：批量累积超限与截断后的 JSON（2026-11-30）

起因：在 LinkedIn 上和一位 OTel 社区的资深工程师讨论 #10、#21 时，他指出两点：
- 实际中更常见的是**一批**普通大小的 prompt 累加超限，而不是单个大 prompt；
- 用 `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT` 截断时，如果消息被序列化成一整个 JSON 字符串，截断会把 JSON 截坏。

这一节就是对这两点的验证。

实验由 agy 执行，devin 审核并补测了反例，我又独立复跑了关键反例（标"已复核"）。脚本、原始数据和审核意见都在 `followup_nicolas/`，**结论以本节和 `followup_nicolas/REVIEW.md` 为准**，`RESULT_A.md` / `RESULT_B.md` 里有几处被审核更正的推测。

环境：Collector 用 otelcol-contrib 0.166.0 默认配置，应用侧用 OTel Python SDK 1.45.2，默认 BatchSpanProcessor，通过 OTLP/gRPC 发送。

**发现 #22：一批中等大小的 prompt 累加超过 4 MiB，整批被静默丢弃**

| 场景 | Collector 收到 / 期望 |
|---|---|
| OpenInference，250 KiB × 10 次 | **0 / 10** |
| OpenInference，20 KiB（约 5k token）× 120 次 | **0 / 120** |
| OpenLLMetry，100 KiB × 40 次 | 80 / 80（边界，只差约 30 KB 就超限） |
| OpenLLMetry，100 KiB × 50 次 | **0 / 100** |
| OpenInference 100 KiB × 40 + `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000` | **0 / 40**（已复核） |
| OpenInference 250 KiB × 10 + gzip 压缩 | **0 / 10**（Collector 按解压后的大小检查） |
| OpenInference 250 KiB × 10 + `OTEL_BSP_MAX_EXPORT_BATCH_SIZE=5` | 10 / 10 |
| OpenInference 100 KiB × 40 + 关闭内容记录 | 40 / 40（已复核） |

- **触发条件**：同一个进程里，在一个批处理窗口内（默认 5 秒，或攒满 512 个 span 之前）结束的 span，编码后合计超过约 4 MiB。每个 span 本身都远小于上限，最大的只有上限的 12%。
- **单个 prompt 不需要很大**：每个约 5k token 的 prompt，在 OpenInference 下攒够约 120 个就会触发（OpenInference 把内容存两份）。按推算（未实测），持续流量下单进程每秒产生的 span 超过约 0.8 MiB 时，每一批都会被拒。
- **#10 的修法挡不住这种情况**：属性长度限制只管单个属性，40 个各带两份 10 万字符属性的 span 加起来仍有约 8 MB。gzip 也没用，因为 Collector 检查的是解压后的大小。
- **有效的办法**：调小 `OTEL_BSP_MAX_EXPORT_BATCH_SIZE`（但 OTel Python 的批处理只能按 span 个数分批、不能按字节分批，prompt 再大一点还会超限），或者**关闭内容记录**。后者让每个 span 从几百 KB 降到不到 1 KB，缩小 2 到 3 个数量级。
- 和 #10 的区别：#10 里 Simple 处理器会让 LLM 调用多等约 7 秒；这里用 Batch 处理器，导出发生在后台线程，**LLM 调用本身不变慢**，只是关闭时多等几秒、数据全丢。
- Collector 日志里依然没有任何报错（0 行）。Collector 的内部指标是否会计数没有测；上游 [collector#13685](https://github.com/open-telemetry/opentelemetry-collector/issues/13685) 说在 gRPC 层被拒的请求连请求大小指标都不会记录。
- 未测：OTLP/HTTP 的 20 MiB 上限下的累积情况；真实流量会不会在 5 秒内攒出这么大的一批（这里的调用是在 0.1 秒内串行做完的）。

**发现 #23：截断会把 JSON 形式的内容属性截成无法解析的 JSON**

- `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT` 是简单的前缀截断。把整段消息序列化成一个 JSON 字符串的属性，一旦超过上限，截断后**必然**无法 `json.loads`，因为一定缺少结尾的 `}` 或 `]`。实测：OpenLLMetry 的 `gen_ai.input.messages`、OpenInference 的 `input.value`、OpenLIT 的 `gen_ai.input.messages` 和 `gen_ai.system_instructions`，在上限 100000 和 4096 下全部截坏。
- 截断点之后的内容全部丢失，丢哪部分取决于字段顺序。本例中 8.7 KB 的系统提示词排在前面，上限 4096 时用户消息整条没了。推测（未测）：多轮对话里最新的一轮排在最后，会最先被截掉。
- OpenInference 的结构化属性（`llm.input_messages.N.message.content`）是纯文本，各自截断，不会出现 JSON 问题。
- token 数不受影响。
- 上限按 Unicode 字符计，本例是纯英文；中文每个字符最多占 3 个字节，同样的上限对应的字节数更多。
- 未测：Phoenix、Langfuse 收到截坏的 JSON 后在界面上怎么显示。

**综合建议**：对大多数团队，最简单也最稳妥的做法是**关闭内容记录**（OpenLLMetry `TRACELOOP_TRACE_CONTENT=false`，OpenInference `OPENINFERENCE_HIDE_INPUTS/OUTPUTS=true`，OpenLIT `capture_message_content=False`）。它同时解决大小上限、截坏 JSON 和敏感数据三个问题。代价是调试时看不到 prompt。注意，OTel GenAI 规范里内容记录本来是"可选开启"的，而我们测过的三家插桩**全都默认开启**。

## 全行业测试（2026-12-01）

在 Phoenix、Langfuse 与 `otelcol-contrib`（#1–#23）的基础上，本轮按统一协议（[`industry/PROTOCOL.md`](industry/PROTOCOL.md)）对可本地自托管或本地运行的 **15 款**主流 LLM 可观测性后端、追踪存储、收集器、AI 网关与插桩 SDK 进行了横向实测，并由独立审核（[`industry/REVIEW-wave1.md`](industry/REVIEW-wave1.md)–[`REVIEW-wave3.md`](industry/REVIEW-wave3.md)）复跑核验。下表与下方新发现（**#24–#35**）**仅收录经审核认可、可对外发布的结论**；未测云服务、使用用户账号测试的 Grafana Cloud，以及各项未对外结论的完整清单见 [`industry/SUMMARY.md`](industry/SUMMARY.md)。

> 注：全程使用本地 mock provider，不调用真实 API、不注册外部账号。需要账号的云服务（Datadog、LangSmith、Braintrust、Honeycomb、New Relic、Dash0、Arize AX、W&B Weave、Helicone 云、Langfuse 云、Portkey 云）和需要真实 API 的服务（Cloudflare AI Gateway、OpenRouter、Bedrock、Vertex）未测；Grafana Cloud 是唯一的例外：经用户授权使用其 Free Tier 账号测试（未调用真实模型 API），已通过终审复跑，结论见 SUMMARY（未计入下表的“本地运行 15 款”）。

### 总表

| 服务 | 类别 | 版本 | 核心结论（经独立审核认可） |
|---|---|---|---|
| **MLflow Tracing** | LLM 后端 + 插桩 | `3.18.0` | 内置价格表开箱算准三家缓存与 reasoning，且父子 span 在 trace 级自动去重；OTLP 不读 1h 缓存时长（0.676×）、不去重兄弟/双根 span（2×）；`anthropic.autolog()` 不记流式用量，`gemini.autolog()` 完全不记流式（0 trace）；`autolog` 1h 计价准确仅在未装 `litellm` 时验证 |
| **Jaeger v2** | 纯追踪存储 | `2.23.0` | 原样无截断保存全部 token 属性与大 prompt（实测 18 MiB）；沿用 OTel Collector 默认接收上限（gRPC 4 MiB / HTTP 20 MiB），批量超限整批丢弃、gzip 无效、服务端 0 行日志 |
| **Grafana Tempo** | 纯追踪存储 | `3.1.1` | 默认把每个属性截到 2048 B（文档化防 OOM 默认值），JSON prompt 全被截坏，3.x 单体模式同样把中文/emoji 截成乱码并污染 Parquet；超 5 MB trace 返回 HTTP 200 后被丢弃（对发送方静默） |
| **Grafana Alloy** | 遥测收集器 | `v1.22.0` | 默认接收上限同 Collector（gRPC 4 MiB / HTTP 20 MiB），批量超限整批丢弃；日志与 `otelcol_receiver_refused_spans_total` 均为 0，仅传输层状态码指标可见 |
| **Pydantic Logfire** | 第三方插桩 SDK | `6.1.0` | 默认与 Anthropic SDK 原生 span 父子重复（`suppress_other_instrumentation=True` 可去重）；规范字段缺 `cache_write` 和 `reasoning`（仅存于 `gen_ai.usage.raw`）；流式无 +1 但拆 2 个 span 且双倍存 prompt；Gemini 3.x 上 0 span（#15 传导；未测 Logfire Cloud） |
| **Traceloop SDK** | 第三方插桩 SDK | `0.63.1` | token 与重复计数行为与单装 OpenLLMetry 完全一致，完整复现 #1–#4、#8、#9、#14；默认全量自动插桩且 Gemini 3.x 可用；OpenLLMetry OpenAI 插桩把 `extra_headers` 原样写入 `gen_ai.headers` |
| **LiteLLM Proxy** | AI 网关 | `1.111.1` | 网关自身计费全准（含 Claude 1h/混合缓存、OpenAI 缓存/reasoning、Gemini thinking），并自动为 OpenAI 流式补 `include_usage`（向客户端剥离末包）；默认 OTel span 缺缓存/reasoning，Gemini 原生流式 span 成本为 `$0`，`google-genai 3.x` 默认 `/v1` 报 405 |
| **OpenObserve** | LLM 后端 | `v1.2.0` | OpenAI/Gemini 计价准确且免受 #14/#16 影响；不认 OTel 规范 `cache_write`（Anthropic SDK 自带 tracing 少算 16%）；1h 按 5m 计、不去重；缺失 usage（乃至显式为 0）的 span 会被静默用分词器估算并计费，无标记 |
| **ClickStack / HyperDX** | 全栈平台 + `/llm` | `2.47.0` | ClickHouse 原表无损但全以字符串存储；`/llm` SQL（按前端产物在 ClickHouse 执行，未经 UI 渲染）算准 OpenAI/Gemini，但既不认规范 `cache_write` 也不认点号 `cache_creation`（0.840×），无 1h、不去重；内置 Collector 沿用 4/20 MiB 上限且 0 日志 |
| **Helicone（自托管）** | AI 网关 | `main@9254d10e`（源码自建） | 真实响应格式下 Claude 1h/混合缓存与 OpenAI 缓存/reasoning 成本全准；但请求列表与看板 Metrics 的 `total_tokens` 均不含缓存（386 vs 2306），Metrics 还漏 OpenAI reasoning（380 vs 1020）；官方 docker-compose 需补丁才能跑通 |
| **OpenLIT 平台 + SDK** | LLM 平台 + SDK | 平台 `2.2.0` / SDK `1.45.0` | 默认安装下平台服务端不为第三方插桩补算成本（OpenLLMetry/OpenInference 成本恒 `$0`，OpenInference 连 token 也全空）；OpenLIT SDK 漏计 Gemini thinking（成本 0.301×）；#18 使 Claude token 与成本面板分裂；接收端上限 32 MiB，超限 0 日志 |
| **SigNoz（自托管）** | 全栈 OTel 平台 | `v0.152.0` / Collector `v0.144.19` | 数值属性完整存 ClickHouse，录入价格后单 span 计价准（无 #14）；自托管按文档默认 0 条价格且不回溯；内置 AI 看板“缓存命中率”公式把缓存算了两次（97% 显示 49%，上限 50%）；Collector 4/20 MiB 超限整批丢且日志与 `refused` 指标全盲 |
| **Opik（自托管）** | LLM 平台 + SDK | `2.3.9` | 原生 `track_anthropic` 算准 1h/混合缓存（含流式）；OpenInference 走 OTLP 因漏映射 `llm.provider` 全部 24 场景计价 `$0`；OTel 计价不认规范 `cache_write`（0.840×）；`track_openai` 用非官方 `base_url` 不传 `provider` 成本 `$0`；装 `opik` 会经 `litellm` 把 `openai` 降到 2.x |
| **Laminar（自托管）** | LLM 平台 + SDK | `latest` (`d2457055…`) / `lmnr 0.9.4` | 后端完全不认 OpenInference（token 与成本全 0）；`lmnr` SDK 修了 #1/#2/#3/提前 break，但不写 1h 字段（后端实际支持）、流断网丢输入、Gemini 流式完全不读 `thoughts_token_count`；OTLP/HTTP 默认上限仅 5 MiB（约 12 × 250 KiB 即整批 413 拒收） |
| **Langfuse AI Gateway** | AI 网关 | `4.88.0` | 网关自身计费全准（含 Claude 1h/混合流式、自动补并透传 `include_usage`、流中断保留输入）；但客户端 OTel（哪怕仅 Anthropic SDK 自带 tracing）同发 Langfuse 会落 2–3 份用量（成本 1.676×–3.006×）；不支持 Gemini 原生接口，不单独记录 Anthropic thinking；组织切到 `NONE` 摄取模式后已有 Key 的预算不再执行（无警告） |

---

### 新发现（#24–#35，仅收录经审核认可的实测结论）

**发现 #24：多家后端对 Anthropic 缓存写入字段名“反向兼容”——认 OpenLLMetry 的非规范名，却不认 OTel 规范名**
- 与 #3 方向正好相反：**OpenObserve 1.2.0** 和 **Opik 2.3.9** 都能把 OpenLLMetry 非规范字段 `gen_ai.usage.cache_creation.input_tokens` 算对，却**不识别** OTel GenAI 规范名 `gen_ai.usage.cache_write.input_tokens`；**ClickStack 2.47.0 `/llm`**（按前端产物 SQL 实测）甚至两者都不认，只认更老的下划线写法和 OpenInference。
- 后果：Anthropic 官方 Python 与 TypeScript SDK 自带 tracing 发的正是规范名 `cache_write.input_tokens`。按 #1 建议“只留 SDK 原生 tracing、不装第三方插桩”的用户，在 OpenObserve、Opik、ClickStack 上会稳定把缓存写入按普通输入计价，成本少算 **16%（0.840×）**。
- 各后端对 Anthropic 缓存写入字段名的兼容对照（均为实测，ClickStack 为产物 SQL 实测）：

| 后端 | OTel 规范 `cache_write.input_tokens`（Anthropic SDK 自带） | OpenLLMetry 0.55+ `cache_creation.input_tokens` | OpenInference `llm.token_count.prompt_details.cache_write` | 1h 缓存 TTL（OTLP 路径） |
|---|---|---|---|---|
| Phoenix `22.1` / Langfuse `4.88` / MLflow `3.18` / SigNoz `0.152` | ✅ | ✅ | ✅ | 仅 Langfuse 读 SDK 私有 1h 字段，其余均按 5m 计（0.676×） |
| Laminar (`latest`) | ✅ | ✅ | ❌（全 0） | 仅认私有 `...ephemeral_1h` 键，不认 SDK 私有键（0.676×） |
| OpenObserve `1.2.0` | ❌（0.840×） | ✅ | ✅ | ❌（按 5m 计） |
| Opik `2.3.9` | ❌（0.840×） | ✅ | ❌（缺 `llm.provider`，`$0`） | ❌（仅原生 `track_anthropic` 支持 1h） |
| ClickStack `2.47.0` `/llm` | ❌（0.840×） | ❌（0.840×） | ✅ | ❌（按 5m 计） |

**发现 #25：OpenLIT SDK 漏计 Gemini thinking token，输出少算 71%、成本少算 70%；默认安装下 OpenLIT 平台不为第三方插桩补算成本**
- `openlit==1.45.0`（`google_ai_studio/utils.py`）直接把 `candidatesTokenCount`（260）当成 `output_tokens`，把 `thoughtsTokenCount`（640）只写进非规范字段 `gen_ai.usage.reasoning_tokens`，既不计入输出与总 token，也不传入计价函数。同步/异步、流式/非流式 4 个变体一致：**输出显示 260（真值 900，0.289×），成本 `$0.00275`（真值 `$0.00915`，0.301×，少算 69.9%）**。
- **OpenLIT 平台 2.2.0** 默认安装下不执行服务端计价，只读取客户端写好的 `gen_ai.usage.cost`。因此 OpenLLMetry 与 OpenInference 接入默认安装的 OpenLIT 平台时成本恒为 **`$0`**（OpenInference 连 token 看板也全部为空）；用 OpenLIT SDK 时，#18 在平台上表现为 Anthropic token 面板（41）与成本面板（按 1954 算）自相矛盾，#19 的估算值被直接计入真实总成本。

**发现 #26：SigNoz 内置 AI 看板的“缓存命中率”公式把缓存算了两次，实际 97% 显示为 49%、上限锁死 50%**
- SigNoz 0.152.0 预置系统看板 `AI Observability Overview`（`system_ai_dashboard.json`）中，`Prompt cache hit ratio` 面板定义为 `A = sum(gen_ai.usage.input_tokens)`、`B = sum(gen_ai.usage.cache_read.input_tokens)`、`F1 = (B / (A + B)) * 100`。
- 但 SigNoz 自己的 span mapper、计价器以及**同一个看板的 `Total tokens` 面板**都按 OTel/OpenInference 规范把 `input_tokens` 当作**已包含缓存**处理。在此前提下，分母 `A + B` 重复计入了缓存，命中率上限被锁死在 50%：实测 Anthropic `create/cache_read` 真实命中率 **97.2%** 在 Query Builder v5 API 返回 **49.3%**，OpenAI `chat/cached` 真实 **95.7%** 返回 **48.9%**。（注：对按 Anthropic 原始不含缓存语义上报的来源如 OpenLIT，该公式碰巧是对的。）
- 另：自托管 SigNoz 按文档默认无价格表（Cloud 有）、后补价格不回溯历史数据；完成首次本地引导前健康检查全绿但 OTLP 4317/4318 端口未开且直接断连丢数据。

**发现 #27：Grafana Tempo 3.1.1 默认在 2048 字节截断属性且非 UTF-8 安全——JSON 全截坏、中文/emoji 变乱码并污染 Parquet；超 5 MB trace 返回 HTTP 200 后被丢弃（对发送方静默）**
- 与 #23（SDK 侧截断）相对，Tempo 后端默认 `distributor.max_attribute_bytes = 2048`（文档化默认值，用于防止 querier OOM，对发送方静默、服务端有限频 warn 和指标）。实测 17/17 mock 场景（含约 8.7 KB system prompt）的 JSON 内容属性全部被截断为非法 JSON（推断：2048 B 约合 500 英文 token，生产中常规 LLM 调用大多会触发）。
- **对上游 [grafana/tempo#8467](https://github.com/grafana/tempo/issues/8467) 的补充**：该 issue 原文认为只影响 Kafka 路径，但实测 Tempo 3.1.1 **单体模式（`pushLocal`）同样直接按字节切片**：中文与 emoji 被截在字符中间，Protobuf API 返回非法 UTF-8，JSON API 尾端出现 1–3 个 `U+FFFD` 乱码，落盘 `data.parquet` 用 `pyarrow` 读取直接抛 `UnicodeDecodeError`（单体模式下 Tempo 自身查询仍能返回带乱码的 trace）。
- 绕过单属性截断后（如多属性合计 6.1 MB 超过默认 `max_bytes_per_trace = 5,000,000`），OTLP 客户端收到 **HTTP 200**，随后被服务端丢弃（发送方无感知；服务端有 `TRACE_TOO_LARGE` warn 与 `tempo_discarded_spans_total` 指标；`/api/traces/{id}` 返回 404，`/api/v2/traces/{id}` 返回 **HTTP 200 空 trace `{"trace":{},"metrics":{}}`**，容易与 #8467 混淆）。

**发现 #28：Grafana Alloy 与 SigNoz Collector 传输层超限拒收连 `otelcol_receiver_refused_spans_total` 指标也为 0（上游 otelcol-contrib 未测）；OTLP/HTTP 20 MiB 批量累积同样整批静默丢失**
- 部分回答了 #22 中“Collector 内部指标是否计数”的未测项（仅在以下两个发行版上实测；上游 otelcol-contrib 未测，推断相同）：**Grafana Alloy v1.22.0** 与 **SigNoz `signoz-otel-collector v0.144.19`** 实测证实，传输层超限被拒时不仅服务端日志为 **0 行**，`otelcol_receiver_refused_spans_total` 与 `failed` 指标也全为 **0**（Alloy 只能从 `rpc_server_call_duration_seconds_count` / `http_server_request_duration_seconds_count` 状态码发现；SigNoz 默认配置连这两项指标也未暴露，与 [collector#13685](https://github.com/open-telemetry/opentelemetry-collector/issues/13685) 一致）。
- 证实了 #21/#22 对 **OTLP/HTTP 20 MiB** 的推测：**Jaeger 2.23.0**、**Grafana Alloy v1.22.0**、**ClickStack 2.47.0** 与 **SigNoz v0.152.0** 四家均实测 `45 × 250 KiB`（OpenInference 约 23.1 MB）经 HTTP Batch 整批丢失（**0/45**，客户端收 `400 Bad Request` 不重试，服务端 0 行报错日志）；Jaeger、ClickStack、SigNoz 另实测 HTTP + gzip 同样按解压后大小校验、无效（Alloy 未测 HTTP + gzip，见其 RESULT 局限 2）。

**发现 #29：OpenInference 在多家 OTLP 后端失效——Laminar 全 0、Opik 全 `$0`、OpenLIT 平台全空**
- 主 README 曾推荐用 OpenInference 避开 OpenLLMetry 的多项缺陷，但横向实测发现它在多家 OTLP 后端上并不开箱可用：
  - **Laminar（`app-server:latest`）**：后端源码无任何 OpenInference 解析逻辑，三家 provider 全部场景 `span_type=0`、token 和成本静默归零。
  - **Opik `2.3.9`**：后端虽实现了 `fromOpenInference` 用量解析，但 `OpenInferenceMappingRules.java` 漏映射 `llm.provider`，导致 `provider=null`，全部 24 个带 usage 场景成本静默归零（`$0`）。
  - **OpenLIT 平台 `2.2.0`**：SQL 仅认 `gen_ai.*`，OpenInference 的 token 看板全部为 `None`、成本全为 `$0`。

**发现 #30：MLflow 3.18.0 自带 `autolog()` 丢弃 Anthropic 与 Gemini 流式数据；全局 OTel + `autolog()` 触发 #1 新变体**
- `mlflow.anthropic.autolog()` 对 5 个 `create(stream=True)` 场景均记录 `tokenUsage=None`、`cost=None`（docstring 声明了 `"Streaming is not recorded."`，但运行时无任何警告，span 上也看不出缺失），对 `messages.stream()` 更是 **0 trace**；`mlflow.gemini.autolog()` 对 3 个流式场景全部 **0 trace**，且 docstring 中**未声明**此限制。
- MLflow 后端在父子嵌套 span 上做 trace 级去重（1.00×，优于 Phoenix/Langfuse #20），但对兄弟/独立 trace 不去重：若应用同时配置了全局 OTel `TracerProvider` 导出到 MLflow 并启用 `mlflow.anthropic.autolog()`，一次调用会生成 `Messages.create` + Anthropic SDK 原生 span 共 2 条 trace，成本翻倍（**2.000×**）。（另：MLflow 仅提供 OTLP/HTTP，不提供 gRPC，Collector 转发须用 `otlphttp`；OTLP 路径不读 1h 私有字段，0.676×。）

**发现 #31：OpenObserve 1.2.0 在后端静默用分词器估算缺失 usage 并直接计费，且无估算标记**
- 与 #19（OpenLIT 客户端用字符数 ÷ 2 粗估）不同，OpenObserve 在后端用真实 `o200k_base` 分词器统计消息正文（比字符 ÷ 2 准得多），在 OpenAI 无 `include_usage` 流式（#13）及 Anthropic 无 usage 场景下自动算出 token 并直接计入账单，但存下的全部 41 个字段中**没有任何估算标记**，且无法感知缓存命中（推断：真实流量下命中缓存的调用会被按全价高估；本测试中 mock 回复正文仅 2 token，实测总成本为 0.679×）。
- 若 span 显式携带 `input_tokens=0, output_tokens=0` 且含正文，OpenObserve 保留 `input=0, output=0`，却仍写入估算的 `total=1804` 与非零成本 `$0.0022725`，造成单条 span 内部自相矛盾。

**发现 #32：Helicone（自托管 `main@9254d10e`）请求列表与看板 Metrics 的 `total_tokens` 均漏掉缓存 token，Metrics 还漏掉 OpenAI reasoning**
- 源码（`request.ts:198,281`、`MetricsManager.ts:438,770`）与端到端实测确认：Helicone 把 `prompt_tokens` 扣除了缓存、`completion_tokens` 扣除了 OpenAI reasoning，但请求列表的 `total_tokens` 只算 `prompt + completion + reasoning`（不含缓存），看板 Metrics 更只算 `prompt + completion`。
- 结果：OpenAI 缓存命中场景 `total_tokens` 与 Metrics 均显示 **386**（实际 **2306**，漏 83%）；OpenAI reasoning 场景在请求列表显示 1020，而在看板 Metrics 跌成 **380**（实际 **1020**，漏 63%），但美元成本（`$0.0033475` / `$0.00915`）本身准确。

**发现 #33：AI 网关（LiteLLM / Langfuse AI Gateway）能算准 1h 缓存并补齐 `include_usage`，但各有 OTel、兼容与重复计费陷阱**
- **正面**：两家网关直接读原始响应，不受 OTel 规范缺口（#8）影响，Claude 1h/混合缓存与 OpenAI 缓存/reasoning 计费均准确；面对不带 `include_usage` 的 OpenAI 流式（#13），两家都会自动向上游注入 `stream_options.include_usage=true` 算准成本（LiteLLM 向客户端剥离末包，Langfuse AI Gateway 原样透传末包）。
- **LiteLLM Proxy `1.111.1`**：默认导出的 OTel span 只有 `input/output/total`（缺缓存和 reasoning）；Gemini 原生流式接口的 OTel span 成本恒为 **`$0`**（SpendLogs 正常，仅影响拿 OTel span 计费的下游）；`google-genai 3.x` 默认走 `/v1` 直接报 **405**（须设 `api_version="v1beta"`）；另装 `prisma` 或 `litellm[extra-proxy]` 解析到 `prisma==0.15.0` 会因缺 `prisma.builder` 崩溃（源码+wheel 核对；官方 Docker 镜像版本未核对）。
- **Langfuse AI Gateway `4.88.0`**（终审复跑；客户端插桩栈倍数除 sdk_only 外为原始 JSON 重算）：当应用自己的 OTel（哪怕零第三方插桩、仅 Anthropic SDK 自带 tracing）也导出到同一 Langfuse 项目时，同一调用落库 **2–3 条 `GENERATION`**（token 2.000×–3.000×），成本 **1.676×–3.006×**（OpenAI + OpenLLMetry 叠加 #14 为 **2.699×**；OpenInference 未注入 `traceparent` 时两条分属不同 trace）；不支持 Gemini 原生接口；丢弃 Anthropic `thinking_tokens` 细分。

**发现 #34：Laminar（`lmnr 0.9.4`）与 Opik（`2.3.9`）原生集成的隐蔽盲区，以及 Laminar 仅 5 MiB 的 HTTP 接收墙**
- **Laminar**：`lmnr==0.9.4` SDK 的 Gemini 流式路径（`process_stream_chunk`）完全不读 `thoughts_token_count`（源码确认 + 实测，与 chunk 累计/增量语义无关）；Anthropic 流中途断网虽保留 `ERROR` span 但已收到的输入 token 归零；且 Laminar 后端默认 OTLP/HTTP 载荷上限仅 **5 MiB**（比 Collector 的 20 MiB 低 4 倍，约 `12 × 250 KiB` OpenInference 批量即整批被 413 拒收），反而 gRPC 默认高达 25 MiB。
- **Opik**：原生 `track_openai` 在 `base_url` 非官方域名（如内网代理/自建网关）且未显式传 `provider="openai"` 时，会把主机名当成 provider，导致全部成本静默归零（`$0`）；且安装 `opik==2.3.9` 会通过传递依赖 `litellm<1.106` 把 `openai` SDK 降级到 **2.x**（`2.54.0`，与 #17 同类问题）。

**发现 #35：Pydantic Logfire 6.1.0 的流式双 span 与字段缺口；OpenLLMetry 的 OpenAI 插桩把 `extra_headers` 原样写入 `gen_ai.headers`**
- **Pydantic Logfire `6.1.0`**（未接 Logfire Cloud）：默认与 Anthropic SDK 原生 span 产生父子双 usage span，设 `suppress_other_instrumentation=True` 可消除；其规范字段写非规范 `cache_creation` 且不输出 `reasoning.output_tokens`（仅存在 `gen_ai.usage.raw`）；流式调用虽无 +1 错算、也不丢中断流，但拆成 2 个 span 且**双倍存储 prompt**（推断：会更快触碰 OTLP gRPC 4 MiB 上限）；`logfire[google-genai]` 在 `google-genai 3.x` 上 0 span（系 #15 传导）。
- **OpenLLMetry / Traceloop SDK `0.63.1`**：`Traceloop.init()` 在 token 与重复计数上与单装 OpenLLMetry 完全一致，但通过源码核对（`opentelemetry-instrumentation-openai==0.63.1`）与实测发现，OpenLLMetry 的 OpenAI 插桩只要请求带 `extra_headers` 或 `headers`，就会无条件原样写入 span 属性 **`gen_ai.headers`**（若传递自定义鉴权头存在泄露风险，推断；关闭内容记录后是否仍写入未测）。

---

各服务的完整报告、脚本和 devin 审核意见在 `industry/`（总览见 `industry/SUMMARY.md`，测试规范见 `industry/PROTOCOL.md`）。

## Grafana Agent Observability（2026-12-01）

在本地自托管 15 款服务（#24–#35）与前序 Grafana Cloud 底座测试的基础上，本节针对 **Grafana Cloud Agent Observability**（托管应用，原 AI Observability，2026 年 7 月 GA，支持 OTel 原生 `agento11y.record=true` 接入与自有 `agento11y` Python SDK）做了独立实测，并由审核独立复跑 5 组关键场景及核查 `agento11y==0.23.0` 源码确认一致。完整数据、复现脚本与审核报告见 [`industry/grafana-agent-o11y/RESULT.md`](industry/grafana-agent-o11y/RESULT.md) 与 [`industry/grafana-agent-o11y/REVIEW.md`](industry/grafana-agent-o11y/REVIEW.md)。

> **测试范围与费用说明（实测 + 官方文档）**：经用户授权使用其 Grafana Cloud **Free 计划**账号测试（审核实测 `grafanacloud_org_info` 标签 `org_grafana_cloud="free"`、`org_contract_type="none"`，`grafanacloud_org_agent_o11y_generations_included_usage = 30000`，`grafanacloud_org_total_overage = 0`；官方文档：Free 计划 generation 额度为硬上限、不能加购），全程指向本机 mock provider、**未调用任何真实模型 API**；原测试 65 条合格 span、审核复跑约 5 条、第三方复核最多 13 条，合计约 83 条，约占月额度的 0.28%；overage 实测为 0，按文档硬上限推论不会产生费用。本次服务端计价实测全部经由 OTLP/HTTP + `agento11y.record=true` 入口（未走 SDK 原生 `generations:export`：运行时观察到 OTLP 令牌调用该端点返回 401 `invalid scope requested`，该响应未存档、未经审核复核），通过 `grafanacloud-prom` 读回服务端计算的 `agento11y_generation_cost_usd_total` 与目录单价 `agento11y_model_price_usd_per_1k_tokens`；`agento11y` SDK 的原生 `generations:export` 路径未测（仅在内存中捕获其 `Generation` 载荷并核查源码）。以下仅收录经审核认可、可对外发布的实测结论。

### 核心实测结果对照

| 场景 / 维度 | 插桩 / 构造 | 服务端成本（实测） | 真值成本 | 倍率 | 结论 |
|---|---|---:|---:|---:|---|
| Anthropic `create/cache_write`（5m） | `sdk_only`（`cache_write`）/ OpenLLMetry 关 SDK（`cache_creation`）/ 探针（`cache_write_input_tokens`） | `$0.008901` | `$0.008901` | **1.0000×** | ✅ 精确；同时识别三种缓存写入属性名 |
| Anthropic `create/cache_write` | OpenLLMetry（默认开 SDK 原生 span，双根） | `$0.017802` | `$0.008901` | **2.0000×** | ❌ 父子/双根重复 span 不去重（关 SDK 后恢复 1.0000×） |
| Anthropic `create/cache_write` | OpenLIT（默认父子双 span / 关 SDK 单 span） | `$0.017691` / `$0.008790` | `$0.008901` | **1.9875×** / **0.9875×** | ❌ 父子不去重；单 span 因 #18 把 fresh input 截断为 0 |
| Anthropic `create/cache_write_1h` | `sdk_only` / 合成探针（均带私有 1h 属性）/ OpenLLMetry 关 SDK | `$0.008901` | `$0.013176` | **0.6755×** | ❌ 按 5m 价计费，少算 **32.45%**（详见 #36 归因拆分） |
| OpenAI `chat/cached` & `chat/reasoning` | OpenLLMetry / OpenLIT | `$0.003348` / `$0.009150` | `$0.003348` / `$0.009150` | **1.0001×** / **1.0000×** | ✅ 精确（正确按 inclusive 扣除缓存，不重复收 reasoning） |
| OpenAI `chat_stream_no_usage/cached` | OpenLLMetry / OpenLIT | `0 series` / `$0.005499` | 无 usage（cached 真值 `$0.003348`） | — / **1.643×** | ✅ / ❌ 服务端不自行估算；但照单全收 OpenLIT 伪造值（#19） |
| Gemini `generate/thinking` | OpenLLMetry / OpenLIT | `$0.009150` / `$0.002750` | `$0.009150` | **1.0000×** / **0.3005×** | ✅ / ❌ OpenLLMetry 精确；OpenLIT 漏计 thoughts（#25，少算 69.95%） |
| 全三家 9 组场景 | OpenInference（已设 `agento11y.record=true`） | **0 条序列** | 其中 8 组有 usage（另 1 组 `chat_stream_no_usage` 本身无 usage） | **0×**（8 组） | ❌ Tempo 1/1 存入，但 Agent Observability 完全不识别 |
| OpenAI `chat_stream_usage/cached`（`include_usage=True`） | `agento11y==0.23.0` SDK（OTel span + record=true，仅传 `events`） | **0 条序列**（`Generation.usage` 全 0） | `$0.003348` | **0×** | ❌ Chat/Messages 流只传 `events` 时不提取 usage（#37） |

### 新发现（#36–#37，仅收录经审核认可的实测结论）

**发现 #36：Grafana Agent Observability（OTel 接入）单 span 计价精确且兼容三种缓存写入键名，但对父子与双根重复 span 不去重（约 2× 成本；合成探针精确 2.0000×）、1 小时缓存按 5 分钟价计（少算 32.45%）、完全不识别 OpenInference（0 计费）**
- **正面表现**：服务端在 OTLP 入口（`agento11y.record=true`）直接按目录价格表（`agento11y_model_price_usd_per_1k_tokens`）计价。单 span 场景下，Anthropic 5 分钟缓存、OpenAI 缓存与 reasoning（不触发 #14）、Gemini thinking 的服务端成本均与真值一致（**1.0000×–1.0001×**）；同时兼容新版 OTel GenAI 规范名 `gen_ai.usage.cache_write.input_tokens`、旧版语义约定名 `gen_ai.usage.cache_creation.input_tokens`（OpenLLMetry/OpenLIT 仍在使用）以及自家 SDK 下划线 `gen_ai.usage.cache_write_input_tokens`；面对 OpenAI 无 `include_usage` 流式时服务端不自行捏造估算成本。
- **父子与双根重复 span 计费 2×**：同一次调用若发出两条 opt-in（`agento11y.record=true`）的 GenAI span（例如 Anthropic SDK 原生 span 叠加 OpenLLMetry 双根或 OpenLIT 父子，以及合成父子/双根探针 `probe-dup-parent-child`、`probe-dup-two-traces`），服务端不去重，成本约翻倍（合成探针与 OpenLLMetry 双根为 **2.0000×**，OpenLIT 父子因自身 #18 扣零为 **1.9526×–2.0000×**；`create/cache_write` 实测 `$0.017802` vs 真值 `$0.008901`，设置 `ANTHROPIC_OPEN_TELEMETRY=false` 后恢复 `$0.008901`）。注：官方文档本身已提示重复 opt-in 会产生重复记录；本次未测同一 `trace_id+span_id` 重复投递，账单 generation 配额是否同步翻倍未纳入定量实测。
- **1 小时缓存写入按 5 分钟价计（−32.45%）及归因拆分**：每条 span 的 1h 缓存写入都按 5m 单价 `$3.75/M` 计价：单 span 路径（`sdk_only`、OpenLLMetry 关 SDK、探针 `probe-anth-1h-ttl`）计为 `$0.008901`（真值 `$0.013176`，**0.6755×**）；双 span 路径再叠加 2× 重复（如 OpenLLMetry 默认 `$0.017802`，1.3511×）。其中 OpenLLMetry、OpenInference 与 OpenLIT 的 span 不携带 TTL 信息（OTel 规范本身无 1h 标准字段），少算根源在插桩层；可归因于服务端的实测证据是服务端价格目录缺少 1h 单价，且服务端忽略了 Anthropic SDK 原生 span 与合成探针携带的私有字段 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`。
- **完全不识别 OpenInference（与 #29 同类）**：全部 9 组 OpenInference 场景虽设 `agento11y.record=true` 且 1/1 存入 Tempo，但因仅写 `llm.token_count.*`、缺少 `gen_ai.*` 必填属性，服务端均返回 **0 条成本序列**。
- **OpenLIT 缺陷传导**：服务端默认按 OTel inclusive 语义扣减缓存，OpenLIT 的 exclusive Anthropic `input_tokens`（#18）导致非缓存 fresh input 被截断为 0（`$0.008790` vs `$0.008901`、`$0.002464` vs `$0.002587`）；OpenLIT 的伪造流式估算（#19）被按无缓存原价计为 `$0.005499`（cached 真值 1.643×）；Gemini thinking 漏计（#25）计为 `$0.002750`（0.3005×）。

**发现 #37：Grafana `agento11y` Python SDK（`0.23.0`）在 Chat/Messages 流只传 `events` 时丢弃全部 usage（Responses 会提取），不读 Anthropic `thinking_tokens`/1h 缓存，且锁定旧版 `anthropic<2` / `openai<3`**
- **流式行为不一致（实测 + 复跑 + 源码核实）**：`agento11y_openai/provider.py` 的 `_chat_from_stream()` 与 `agento11y_anthropic/provider.py` 的 `_messages_from_stream()`，在调用方仅传 `events`、未传 `final_response` 时均不从 chunk/events 中提取 usage（而同一文件内的 Responses 流会通过 `_find_responses_final_from_events()` 回找最终响应）。实测 OpenAI `chat_stream_usage/cached` 即使显式开启 `stream_options={"include_usage": True}`，仅传 `events` 时 `Generation.usage` 全为 0、OTel span 无任何 usage 属性、服务端 0 条成本序列；Anthropic 流式仅传 `events` 时 `Generation.usage` 同样全 0（须通过 `messages.stream(...).get_final_message()` 填入 `final_response` 规避）。
- **Anthropic 用量字段缺口（实测 + 源码核实）**：`agento11y/usage.py:from_anthropic()` 不读取 `output_tokens_details.thinking_tokens`（`Generation.usage.reasoning_tokens` 实测为 `0`），也不读取 `ephemeral_1h_input_tokens`。
- **依赖锁定旧版 SDK（源码核实）**：`agento11y-anthropic==0.23.0` 要求 `anthropic<2,>=0.79.0`，`agento11y-openai==0.23.0` 要求 `openai<3,>=1.66.0`，与当前 `anthropic 2.x` / `openai 3.x` 冲突。

---

验证方式：agy 实测，devin 两轮审核（`REVIEW.md`、`REVIEW2.md`），Claude Fable 5.2 不看前两者结论、独立复跑全部三条核心结论并全部确认（`VERIFY-fable.md`）。完整报告和脚本在 `industry/grafana-agent-o11y/`。

## 云端测试（2026-12-01）

在本地自托管横评（#24–#35）与 Grafana Agent Observability（#36–#37）的基础上，本轮按云端测试增补规范（[`industry/CLOUD_PROTOCOL.md`](industry/CLOUD_PROTOCOL.md)）对 **11 家托管云服务**进行了实测与独立交叉验证，完整汇总见 [`industry/CLOUD_SUMMARY.md`](industry/CLOUD_SUMMARY.md)。全程严格落在免费档/免费试用额度内，实际花费 **$0**。

- **两种测试方法**：9 家云可观测性平台（LangSmith、Braintrust、Honeycomb、Datadog、New Relic、Dash0、Arize AX、W&B Weave、Langfuse Cloud）采用**本地 mock 真值法**——LLM 流量仅打向本机确定性 mock，不调用真实模型 API，仅把 OTLP 或原生 SDK 遥测发往云端并读回比对；2 家托管 AI 网关（OpenRouter 仅 `:free` 免费模型、Cloudflare AI Gateway 仅 Workers AI 每日免费 Neurons 额度）采用**真实 provider 法**，以 HTTP 响应体中的 `usage` 为真值，比对网关账本/日志/分析接口与客户端 OTel span。
- **独立交叉验证**：全部 11 家结果均经复核——devin 复核 6 家（LangSmith、Braintrust、New Relic、Dash0、Arize AX、Langfuse Cloud，均为 **FIX → 已修**）；devin 周额度耗尽后由独立 Claude 复核 4 家（Datadog **PASS**；W&B Weave、OpenRouter、Cloudflare AI Gateway **FIX → 已修**）；Honeycomb Free 版无查询 API，由总控在 UI 逐条读回全部 31 条 trace（[`industry/honeycomb/READBACK.md`](industry/honeycomb/READBACK.md)）完成交叉验证。
- **未测服务**：Helicone 云（US/EU 官网注册页均关闭）与 Portkey 云（无自助免费注册，跳转企业演示）无法注册；Amazon Bedrock 与 Google Vertex AI 需绑卡调用付费模型，本轮仅测免费部分故跳过。

| 服务 | 版本 / 方案 | 核心结论 | 复核 |
|---|---|---|---|
| **LangSmith Cloud**（[`RESULT`](industry/langsmith/RESULT.md)） | 服务端 `0.19.6`（US） / Developer 免费（5k traces/月） / `langsmith 0.16.4` | OTLP 忽略 OpenInference 细分属性（缓存读 **2.979×** / **1.645×**，5m/1h 写 **0.840×** / **0.567×**），不去重双 span（**2.000×**，流式 **2.006×**）且忽略 1h TTL（**0.676×**）；`wrap_anthropic` 调 `create(stream=True)` 在 `anthropic 2.16.0` 上抛 `TypeError` 留 `$0` `pending` run（`messages.stream()` 1h **1.000×**）；`wrap_gemini`（BETA）漏计 `thoughts` 少算 28.42%（**0.716×**）；`wrap_openai` **1.000×**；gRPC 404 | devin：FIX → 已修 |
| **Braintrust Cloud**（[`RESULT`](industry/braintrust/RESULT.md)） | Starter 免费（1 GB/月） / `braintrust 0.54.0` | 原生 SDK（20 场景含 1h/混合流式与 Gemini thinking）及 OTLP OpenInference（5m/reasoning）均 **1.000×**；OTLP 认 `cache_creation`、忽略规范 `cache_write` 与 1h TTL（SDK 原生 span **0.840×** / **0.567×** / 混合 **0.609×**；OpenLLMetry/OpenInference 1h **0.676×**）；双根/兄弟/父子/原生+OTLP 均不去重（相对真值 **1.235×–2.002×**）；OpenLIT 触发 0 截断（**0.952×**） | devin：FIX → 已修 |
| **Honeycomb Cloud**（[`RESULT`](industry/honeycomb/RESULT.md) / [`READBACK`](industry/honeycomb/READBACK.md)） | Free 免费（US，20M events/月） / 定价库 `0.2.1`（数据 `0.2.5`） | OTLP `gen_ai.*` 单 span 计价对 Anthropic 5m、OpenAI 缓存/reasoning、Gemini thinking（OpenLLMetry）均 **1.000×**（同时认 `cache_write`/`cache_creation`）；不去重双 span（**2.000×**），1h 按 5m 计（**0.676×**），12/12 OpenInference 无成本；字符串 **65,535 B** 截断截坏 70 KB JSON；1.25 MB 多属性 span 返回 **HTTP 200** 后静默丢弃 | 总控 UI 读回（31 条） |
| **Datadog LLM Obs**（[`RESULT`](industry/datadog/RESULT.md)） | US1 14 天试用（免费档 40k LLM spans/月） / `ddtrace 4.17.2` | OTLP 忽略规范 `cache_write`（SDK 原生 span **0.840×** / 1h **0.567×**），不去重双 span（**1.840×–2.002×**），缺 `DD-LLMObs-Enabled: true` 时 200 后 0 入库；`ddtrace` 非流式 1h **1.000×** 但流式退回 5m（**0.676×** / 混合 **0.725×**）；显式 `include_usage=False` 客户端静默估算标 `success`（输入 **7.09×**，总成本 **0.742×**）；OpenInference 全准；`gemini-2.5-pro` 按目录价 `$0.75/$3.75` 计（对目录价 **1.000×**，对旧价 **0.379×–0.398×**） | 独立 Claude：PASS |
| **New Relic Cloud**（[`RESULT`](industry/newrelic/RESULT.md)） | US Free 免费（100 GB/月） / `newrelic 14.3.0` | 无服务端 LLM 成本计算；原始 `Span` 无损；`aim-otel` 桥双计 Anthropic（**2.000×**，流式输出 **2.008×**）、丢全部缓存与 OpenInference（0/9）、认非规范 `reasoning_tokens` 却丢规范名；Python APM 少算 Anthropic 缓存输入 **97.9%–98.1%**（**0.019×–0.021×**）与 Gemini thinking 输出 **71.1%**（**0.289×**），无 usage 流式后端静默分词无标记；属性按 **4,095 UTF-16 码元**截断（UTF-8 安全、有 `NrIntegrationError`），HTTP `(950 KB, 1.02 MB]` 线包报 413 | devin：FIX → 已修 |
| **Dash0 Cloud**（[`RESULT`](industry/dash0/RESULT.md)） | AWS `us-east-1` 14 天试用 / OTLP `schema 1.36.0` | 摄取时算 `dash0.gen_ai.usage.cost` 并出 PromQL 指标，单 span 无缓存写 **1.000×**；不去重双 span（**1.840×–2.002×**），只认 `cache_creation` 忽略规范 `cache_write`（SDK 原生 span **0.840×**；1h **0.676×** / **0.567×**）；OpenInference 半残翻译（缓存读 **2.979×** / **1.645×**，5m/1h 写 **0.840×** / **0.567×**）；客户端预置 `dash0.gen_ai.usage.cost` 不被覆盖且直接入 PromQL 总成本；128 KiB 截断 UTF-8 安全但截坏 JSON | devin：FIX → 已修 |
| **Arize AX Cloud**（[`RESULT`](industry/arize-ax/RESULT.md)） | AX Free 免费（25k spans / 1 GB/月） / `arize 8.67.0` | OpenInference 开箱全准（**1.000×**，1h 写按 5m 计 **0.676×**）；`gen_ai.*` 映射器丢全部缓存与 reasoning 子字段（单 span 缓存读 **2.979×** / **1.645×**），叠加双 span 最高 **5.965×**（流式；`cache_read` **5.959×**）；服务端对无 usage OpenAI 流式 span 静默估算并计费（`2176 in / 2 out`，`$0.00274` 进 `costByModel`）且无估算标记 | devin：FIX → 已修 |
| **W&B Weave**（[`RESULT`](industry/wandb-weave/RESULT.md)） | Pro 试用（后降 Free 1 GB/月） / `weave 0.54.1` | 原生 SDK 三项漏计：Gemini 漏 `thoughts_tokens`（**0.301×**，−69.95%）、`google.genai` 后导入漏抓（**0/3**）、`anthropic.Messages.stream()` 归零（**0.000×**）；全路径 1h 写按 5m 计（**0.676×** / 混合 **0.725×**）；OTLP 忽略 OpenInference 缓存属性（**2.979×** / **1.645×** / **0.840×** / **0.567×**）、不去重双 span（**2.000×**，流式 **2.006×**）；`/agents/otel/v1/traces` 返回 200 但查询为 0 | 独立 Claude：FIX → 已修 |
| **Langfuse Cloud**（[`RESULT`](industry/langfuse-cloud/RESULT.md)） | US Hobby 免费（50k units/月） / 服务端 `4.91.0` / `langfuse 5.2.0` | **唯一**在 OTLP 上读懂 Anthropic SDK 私有 1h/混合 TTL 并准确计费（**1.000×**）的云平台；原生 `langfuse.openai` 全准（**1.000×**）；复现本地全部 OTel 缺陷（#1 双 span **2.000×**、#14 OpenAI reasoning **1.700×**、#16 Gemini 分模态 `totalUsage` **2.703×**）；原生 `@observe(as_type="generation")` 套普通 Anthropic 双计 **2.000×**；v3 `/traces` 与 `/observations` 返回 **HTTP 410** | devin：FIX → 已修 |
| **OpenRouter**（[`RESULT`](industry/openrouter/RESULT.md)） | `:free` 免费档（50 req/天，20 req/分，`$0`） | 24/24 已完成调用响应 `usage` 与 `/api/v1/generation` `native_tokens_*` 100% 一致，流式默认带 usage；归一化 `tokens_*` 双向偏离 **0.219×–1.358×**（prompt）/ **0.250×–1.190×**（completion）；中断流时 `native_tokens_*` 静默填归一化估算无标记；截断时实测 `reasoning_tokens`（1203）> `completion_tokens`（1200）；本机接 OpenLLMetry 剥 `author/` 且丢流式 reasoning，OpenLLMetry/OpenInference 均丢 `usage.cost` | 独立 Claude：FIX → 已修 |
| **Cloudflare AI Gateway**（[`RESULT`](industry/cloudflare-aig/RESULT.md)） | Workers AI 免费（10,000 Neurons/天）+ AI Gateway 免费核心功能 | REST `/logs` 与响应 `usage` 及 `neurons × $0.011/1000` 精确一致（24/24，0 重复，相对误差 ≤ 2.14e-16）；GraphQL Analytics 曾间歇漏记 **2/24** 条成功请求（`sampleInterval=1`，29 分钟未回填；新网关 10/10 未复现）；网关缓存命中记 `$0` 并把网关侧全部 token（含 `cachedTokensIn`）归零，却向客户端原样回放旧 `usage` | 独立 Claude：FIX → 已修 |

**跨服务规律（对照本地 #1–#37）**

- **1 小时缓存（对照 #8）与反向规范兼容分裂（对照 #3、#24）**：OTLP 路径除 **Langfuse Cloud** 外其余 7 家计价平台全部忽略 1h TTL（按 5m 计为 **0.676×**，不认 `cache_write` 则跌至 **0.567×**；New Relic 原始 `Span` 保留字段但不算成本）；原生 SDK 侧 Braintrust、LangSmith（`messages.stream()`）与 Datadog 非流式可达 **1.000×**，但 W&B Weave 与 Datadog 流式退回 5m 价（**0.676×** / **0.725×**）。**Braintrust、Datadog、Dash0** 三家重演 #24（认 `cache_creation` 忽略规范 `cache_write`，SDK 原生 span 5m 写 **0.840×**），**Arize AX** 则两者都不认。
- **重复 span（对照 #1、#6、#20、#33、#36）**：**9/9 家** OTLP 云平台全部不去重 Anthropic 双 span（默认 OpenLLMetry 约 **2×**，Arize AX 叠加缓存漏映射高达 **5.965×**）；Braintrust 实测父子、兄弟、双根及原生+OTLP 混用均不去重，Langfuse Cloud 原生 `@observe(as_type="generation")` 套普通 `anthropic.Anthropic` 同计 **2.000×**。
- **OpenInference 支持三档分化（对照 #29、#36）**：Arize AX、Braintrust、Datadog、Langfuse Cloud 一等支持（除 1h TTL 外均 **1.000×**）；Honeycomb（12/12 无成本）与 New Relic `aim-otel`（0/9）完全不计价/不可见；**LangSmith、Dash0、W&B Weave** 为最隐蔽的半残映射（只读总 token、忽略 `prompt_details.*`/`completion_details.*`），缓存读统一多算 **2.979×**（Anthropic）/ **1.645×**（OpenAI/Gemini）。
- **静默丢弃、原生 SDK 缺陷与截断（对照 #10、#21–#23、#27–#28、#30、#34）**：HTTP 200 后静默丢弃见于 Honeycomb（1.25 MB 多属性 span）、Datadog（缺 `DD-LLMObs-Enabled: true`）、W&B Weave（`/agents/otel/v1/traces`）及 Cloudflare AI Gateway（GraphQL 间歇漏 2/24）；原生 SDK 在 LangSmith、W&B Weave、New Relic APM 上出现流式崩溃、导入顺序漏抓或 28%–98% 少计；Honeycomb（65,535 B）、New Relic（4,095 UTF-16 码元，UTF-8 安全且有 `NrIntegrationError`）与 Dash0（128 KiB，UTF-8 安全）均会截坏长 JSON。
- **无标记静默估算（对照 #13、#19、#31）**：**4 家**服务在无 usage 或中断流下静默估算且无估算标记——Arize AX（服务端估并计 `$0.00274` 进 `costByModel`）、Datadog `ddtrace`（显式 `include_usage=False` 标 `cost_estimate_status:success`，输入 **7.09×**、总成本 **0.742×**）、New Relic APM（后端分词填进 Message `token_count`）、OpenRouter（中断流在 `native_tokens_*` 填归一化估算）；其余平台与 Datadog/New Relic OTLP 诚实留空或记 `$0`。
- **网关 vs 可观测性平台（对照 #32、#33）与 #14**：托管网关直读上游响应，天然无双 span、流式默认带 usage，正常完成的真实账本 100% 吻合响应 `usage`，但存在缓存回放与客户端插桩打架、归一化偏差（**0.219×–1.358×**）及异步漏记；另，OpenAI reasoning 重复计费（#14）在云端**仅 Langfuse Cloud** 复现（**1.700×**），其余 8 家云平台全部避开。

### 新发现（#38–#48，仅收录经复核认可的实测结论）

**发现 #38（OpenInference 云端半残映射）**：LangSmith（`0.19.6`，[`industry/langsmith/RESULT.md`](industry/langsmith/RESULT.md)）、Dash0（[`industry/dash0/RESULT.md`](industry/dash0/RESULT.md)）与 W&B Weave（[`industry/wandb-weave/RESULT.md`](industry/wandb-weave/RESULT.md)）的 OTLP 接收端均解析 OpenInference 总 token，但全部忽略 `prompt_details.{cache_read,cache_write}` 与 `completion_details.reasoning`，导致 Anthropic 缓存读统一多算 **2.979×**（+197.9%）、OpenAI/Gemini 缓存读多算 **1.645×**（+64.5%）、Anthropic 5m/1h 缓存写少算 **0.840×** / **0.567×**（全项实测；devin / 独立 Claude 复核确认）。

**发现 #39（Arize AX 丢弃 `gen_ai.*` 子字段 + 静默估算）**：Arize AX（[`industry/arize-ax/RESULT.md`](industry/arize-ax/RESULT.md)）的 `gen_ai.*` → OpenInference 映射器丢弃全部缓存与 reasoning 子字段（单 span 缓存读 **2.979×** Anthropic / **1.645×** OpenAI），叠加默认 Anthropic 双 span 最高放大至 **5.965×**（流式；`cache_read` **5.959×**）；同时服务端对无 usage 的 OpenAI 流式 span 静默估算并计费（`2176 in / 2 out`，`$0.00274` 进 `costByModel`），REST 与 Arrow Flight 均无估算标记（以上均实测；`chars/4` 四舍六入五成双公式与差价模型误计为推测；devin 复核确认）。

**发现 #40（LangSmith `0.16.4` 原生包装器缺陷）**：LangSmith（[`industry/langsmith/RESULT.md`](industry/langsmith/RESULT.md)）的 `wrap_anthropic` 在 `anthropic 2.16.0` 上调 `messages.create(stream=True)` 直接抛 `TypeError`（缺 `json_bufs`）崩溃并遗留 `$0` `pending` run（`messages.stream()` 正常且 1h/混合缓存 **1.000×**）；`wrap_gemini`（BETA）不把 `thoughtsTokenCount` 计入 `output_tokens`，导致服务端截断可见输出、少算 **28.42%**（**0.716×**）（以上均实测；`wrap_gemini` 在 `candidates > thoughts` 下的通用少计公式与大载荷上限为推测；devin 复核确认）。

**发现 #41（W&B Weave `0.54.1` 原生 SDK 三项漏计）**：W&B Weave（[`industry/wandb-weave/RESULT.md`](industry/wandb-weave/RESULT.md)）原生 SDK 存在三项漏计：Gemini thinking 不对 `thoughts_tokens` 计费（**0.301×**，−69.95%）；`google.genai` 在 `weave.init()` 后导入因 `WeaveImportHook` 键名不匹配被静默漏抓（**0/3**）；`anthropic.Messages.stream()` 丢全部 usage、成本与输出（**0.000×**）（以上均实测；显式 `patch_google_genai()` 规避与 Float32 导致 ~2.5×10⁻⁸ 漂移为推测；独立 Claude 复核确认）。

**发现 #42（Datadog `ddtrace 4.17.2` 流式 1h 退化 + 静默估算回退）**：Datadog（[`industry/datadog/RESULT.md`](industry/datadog/RESULT.md)）`ddtrace` 非流式 Anthropic 1h/混合缓存 **1.000×**，但流式丢 `usage.cache_creation` 退化回 5m 价（1h **0.676×** / 混合 **0.725×**）；对 OpenAI 流式默认自动注入 `include_usage=True`（**1.000×**），但显式设 `include_usage=False` 时在客户端静默估算且标 `cost_estimate_status:success`、忽略缓存（输入 **7.09×**，总成本 **0.742×**）（以上均实测；Anthropic thinking 角色分摊机制与 `gemini-2.5-pro` 价目调整原因为推测；独立 Claude 复核确认）。

**发现 #43（New Relic APM `14.3.0` 严重漏计 + `aim-otel` 反向兼容）**：New Relic（[`industry/newrelic/RESULT.md`](industry/newrelic/RESULT.md)）Python APM Agent 只读 Anthropic 不含缓存的 `input_tokens`（输入少算 **97.9%–98.1%**，**0.019×–0.021×**；总量 **0.072×–0.079×**），丢弃 Gemini `thoughts_token_count` 并覆写 `totalTokenCount`（输出 **0.289×**，总量 **0.373×**），无 usage 流式被后端静默分词填进 Message `token_count` 且无标记；`aim-otel` 桥认非规范 `reasoning_tokens` 却丢规范 `reasoning.output_tokens`，且忽略全部 OpenInference（0/9）（以上均实测；分词器具体家族、截断前分词、解压上限与 OTel+APM 同开翻倍为推测；devin 复核确认）。

**发现 #44（反向规范兼容分裂蔓延至三家主流云平台 + Dash0 预置成本覆写）**：Braintrust（[`industry/braintrust/RESULT.md`](industry/braintrust/RESULT.md)）、Datadog（[`industry/datadog/RESULT.md`](industry/datadog/RESULT.md)）与 Dash0（[`industry/dash0/RESULT.md`](industry/dash0/RESULT.md)）的 OTLP 均认改名前 `cache_creation.input_tokens`、忽略 OTel 规范 `cache_write.input_tokens`（Anthropic SDK 原生 span 5m 写 **0.840×**，1h **0.567×**）；此外 Dash0 不覆盖客户端预置的 `dash0.gen_ai.usage.cost` 并直接汇入 PromQL 总成本指标（以上均实测；Dash0“无 1h 费率档”与 `cache_tokens_output_total` 来源为推测；devin / 独立 Claude 复核确认）。

**发现 #45（Honeycomb OTLP 超 1 MB 事件 200 后静默丢弃）**：Honeycomb（[`industry/honeycomb/RESULT.md`](industry/honeycomb/RESULT.md) / [`READBACK.md`](industry/honeycomb/READBACK.md)）OTLP/HTTP 对 1.25 MB 多属性 span 返回 `HTTP 200` 空响应体，约 25 分钟后总控 UI 读回仍为 **0** 条（混合批保留前后小 span，中间大 span 静默消失），与文档所称“返回错误码拒收”不符；字符串在 **65,535 B** 截断并截坏 70 KB JSON（摄取与 31 条 trace UI 读回为实测；0-span 非延迟到达与 UTF-8 中间截断为推测）。

**发现 #46（Langfuse Cloud `4.91.0` `@observe` 双计与 v3 接口 410）**：Langfuse Cloud（[`industry/langfuse-cloud/RESULT.md`](industry/langfuse-cloud/RESULT.md)）复现本地全部 OTel 缺陷（#1 双 span **2.000×**、#8、#14 OpenAI reasoning **1.700×**、#16 Gemini 分模态 `totalUsage` **2.703×**）；原生 `langfuse 5.2.0` 下 `@observe(as_type="generation")` 套普通 `anthropic.Anthropic` 因默认导出 `gen_ai.*` 子 span 导致同 trace 双计 **2.000×**；v3 `/api/public/traces` 与 `/observations` 已永久返回 `HTTP 410`（云端行为全实测；与自托管 4.88 一致、避开 #5 与 Gemini 缺键碰巧 1.00× 为推测；devin 复核确认）。

**发现 #47（OpenRouter 归一化偏差 + 中断流静默覆盖 `native_tokens_*`）**：OpenRouter（[`industry/openrouter/RESULT.md`](industry/openrouter/RESULT.md)）`/api/v1/generation` 归一化 `tokens_*` 与真实 `native_tokens_*` 双向偏离 **0.219×–1.358×**（prompt）/ **0.250×–1.190×**（completion）；客户端中断流时客户端无 usage，服务端在 `native_tokens_*` 写入与归一化完全相同的数字且无估算标记；截断时还实测出现 `reasoning_tokens`（1203）> `completion_tokens`（1200）；本机接 OpenLLMetry 剥 `author/` 前缀且丢流式 reasoning，OpenLLMetry 与 OpenInference 均丢 `usage.cost`（以上均实测；中断流回退归一化启发式、付费模型按估算计费与三套模型名破坏下游匹配为推测；独立 Claude 复核确认）。

**发现 #48（Cloudflare AI Gateway 缓存回放陷阱 + GraphQL 间歇漏记）**：Cloudflare AI Gateway（[`industry/cloudflare-aig/RESULT.md`](industry/cloudflare-aig/RESULT.md)）网关缓存命中记 `$0` 但将 REST/GraphQL 全部 token（含 `cachedTokensIn`）归零，同时向客户端原样回放含原始 `usage` 的响应体；GraphQL Analytics 在 `sampleInterval=1` 下曾间歇性漏记 **2/24** 条成功请求且 29 分钟未回填（新网关 10/10 未复现，属间歇现象）（以上均实测；客户端插桩重复计费、GraphQL 间歇漏记原因与缓存 MISS 归因为推测；独立 Claude 复核确认）。

---

## 后端摄取层：Phoenix 22.1.0

`backend_phoenix.py` 把同样 9 次调用通过 OTLP 发给本地 Phoenix，每家插桩一个新项目，然后用 GraphQL 读出 Phoenix 算出的项目总量，和真值比对（成本按 claude-sonnet-4-5 标价：输入 $3/M，缓存写 $3.75/M，缓存读 $0.30/M，输出 $15/M）。

| 插桩 | trace 数 | 输入 token | 输出 token | 成本 |
|---|---|---|---|---|
| 真值 | 9 | 11794 | 3126 | $0.058096 |
| OpenInference | ✅ 9 | ✅ 11794 | ✅ 3126 | ✅ $0.058096 |
| OpenLLMetry | ❌ 18（2×） | ❌ 23588（2×） | ❌ 6258（2.002×） | ❌ $0.116282（2.002×） |

结论：
- **Phoenix 自身的计价是对的**：按 token 类型分档计价，包括缓存写和缓存读，和手算一分不差。
- **Phoenix 的解析是宽容的**：OpenLLMetry 的非标准字段 `gen_ai.usage.cache_creation.input_tokens` 也被识别为缓存写入，所以发现 #3 在 Phoenix 里不影响成本。换一个严格按规范解析的后端，结果可能不同（待测）。
- **Phoenix 不会去重，也不会提示**：发现 #1 的重复 span 是两条互不相关的根 span（各自的 trace ID），Phoenix 把它们当作两条 trace，trace 数、token、成本都翻倍。多出的 0.002× 来自发现 #2：6 个流式场景每次多算 1 个输出 token。
- **用户实际看到的后果**：用 OpenLLMetry 配 Anthropic SDK 1.x 以上，再接 Phoenix 的人，看板上的成本是真实值的 2 倍。

复现：

```bash
uv run --with arize-phoenix phoenix serve        # 另开一个终端
python3 backend_phoenix.py
```

## 后端摄取层：Langfuse 4.88.0（自托管，官方 docker-compose）

`backend_langfuse.py` 把同样 9 次调用通过 OTLP 发给本地 Langfuse，再用 v2 observations API 读回。v4 默认是 `events_only` 模式，旧版 `/api/public/observations` 已不可用。

**价格表就绪之后**：

| 插桩 | trace | generation | 总 token | 成本 |
|---|---|---|---|---|
| 真值 | 9 | 9 | 14920 | $0.058096 |
| OpenInference | ✅ 9 | ✅ 9 | ✅ 14920 | ✅ $0.058096 |
| OpenLLMetry | ❌ 18 | ❌ 18 | ❌ 29846（2×） | ❌ $0.116281（2.002×） |

**发现 #5：全新安装时，成本可能永远是 $0**
- 用官方 docker-compose 首次启动时，worker 和 web 同时启动。worker 去同步默认模型价格表时，web 还没跑完数据库迁移，于是报错 `relation "pricing_tiers" does not exist`，并且**不会重试**。
- 结果：数据库里只有迁移脚本自带的 87 个旧模型（最新到 Claude 3.5），**所有 Claude 4.x 以及更新的模型都不计成本**。界面上没有任何提示。
- 重启 worker 之后，价格表补到 207 个。但在这之前进来的数据**不会回头补算**：本次测试中，修好之前的 27 条 generation 成本永久为 $0。
- 已知问题：[langfuse#19493](https://github.com/langfuse/langfuse/issues/19493)（2026-10-30），修复 PR [#19498](https://github.com/langfuse/langfuse/pull/19498) 未合并。
- 检查方法：`docker compose logs langfuse-worker | grep "upserting default model prices"`
- **本仓库已修复并验证**：`backends/langfuse/docker-compose.override.yml` 给 langfuse-web 加了健康检查，worker 改为等 web 健康后再启动，做法同上游 PR #19498。2026-11-30 清空数据卷后全新安装验证：worker 比 web 晚 16 秒启动，价格表第一次就同步成功（207 个模型，日志无报错），首批数据即有正确成本，没有未计价的记录，无需重启 worker。

**其他观察**
- Langfuse 会把 usage 转成自己的格式：输入拆成非缓存、缓存读（`input_cached_tokens`）、缓存写（`input_cache_creation`）；reasoning 从输出中拆出（`output` 150 + `output_reasoning_tokens` 650）。合计值正确。
- 和 Phoenix 一样，Langfuse 能识别 OpenLLMetry 的非标准字段 `cache_creation`，也同样不去重、不提示重复 span。

复现：见 `backends/langfuse/`（官方 compose + 只绑定本机端口的 override + 本地测试密钥 `.env`，已加入 `.gitignore`）。

```bash
cd backends/langfuse && docker compose up -d && cd ../..   # override 已修复发现 #5，无需重启 worker
python3 backend_langfuse.py
```

## 进度

- [x] Anthropic 非流式 + prompt caching（写缓存 / 读缓存）× OpenLLMetry、OpenInference
- [x] 流式输出：`create(stream=True)` 和 `messages.stream()` 两种写法 × `message_delta` 只带输出 / 带累计值两种格式
- [x] 每个 span 单独判断，并检测同一次调用是否产生了多个带 usage 的 span
- [x] reasoning（extended thinking）token：非流式和两种流式写法
- [x] 框架层：LangChain（invoke、stream、thinking；两种装法；有无外部 span；Phoenix 和 Langfuse）
- [x] 框架层：LangGraph（单节点图；agent 的 invoke、stream、ainvoke；Phoenix 和 Langfuse）
- [x] 用真实 API 确认流式事件格式
- [x] 1 小时缓存写入的计价（插桩层 + Phoenix + Langfuse）
- [x] 后端摄取层：Phoenix（token、trace 数、成本）
- [x] 后端摄取层：Langfuse（token、trace 数、成本，以及首次启动的价格表问题）
- [x] 旧版本矩阵（anthropic 8 个版本 × 2 家插桩；OpenLLMetry 8 个版本、OpenInference 10 个版本 × 同期 / 最新 SDK）
- [x] 异步并发、线程池上下文传播、流中途停止 / 断网
- [x] 大载荷（插桩层 span 大小；Phoenix HTTP/gRPC、Langfuse；Simple/Batch 处理器）
- [x] OpenAI provider（Chat Completions + Responses，11 个场景 × OpenLLMetry、OpenInference、OTel 官方 openai-v2、不装插桩）
- [x] OpenAI 在后端的计价（Phoenix、Langfuse × 3 家插桩；手工 span 对照规范 / 非规范 reasoning 字段名）
- [x] Gemini provider（google-genai；插桩层 6 个场景 × 3 家插桩 + 不装插桩；后端计价 Phoenix、Langfuse）
- [x] OpenLIT（Anthropic 12 个 + OpenAI 11 个场景；最新 SDK 与依赖声明的旧 SDK 两种环境；自动插桩 + 手写 GenAI span 叠加，Phoenix、Langfuse）
- [x] 严格按 OTel GenAI 规范解析的成本计算器（`strict_cost.py`）
- [x] OTel Collector 默认接收上限（gRPC / HTTP × Simple / Batch；agy 执行，已抽查复核）
- [x] Anthropic TypeScript SDK 自带 tracing（agy 执行，已复跑；JS 侧搭配第三方插桩的重复计数未测）
- [x] 批量累积超限、截断后 JSON 是否有效（agy 执行、devin 审核补测、关键反例已复核）
- [x] 全行业测试：14 个可自托管或已有账号的服务（agy 执行、devin 逐个交叉验证并复跑）；需要账号的云服务和需要真实 API 的服务未测，见 `industry/SUMMARY.md`
- [x] Grafana Agent Observability（OTel 接入，免费版额度内；agy 实测、devin 两轮审核、Fable 5.2 独立复跑）
- [x] 云端测试：11 家托管云服务（9 家可观测性平台本地 mock 真值法 + 2 家 AI 网关免费真实 provider 法，全程 $0；devin 6 家 + 独立 Claude 4 家 + 总控 UI 读回 Honeycomb 交叉验证；Helicone 云、Portkey 云注册关闭，Bedrock/Vertex 跳过），见 `industry/CLOUD_SUMMARY.md`
