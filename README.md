# tracecheck

**Does your LLM observability report the right tokens and cost?** tracecheck runs real SDK calls against mock provider APIs that return token counts we choose, captures the spans each instrumentation library produces, and checks them against that ground truth, then follows the spans into real backends (Phoenix, Langfuse, an OTel Collector) to see what they bill.

No real API calls, no cost. Needs [uv](https://docs.astral.sh/uv/); backend tests also need Docker. The rest of this README (method, commands, every finding with numbers) is in Chinese; this section is an English index.

**Covered:** Anthropic, OpenAI (Chat Completions + Responses), Gemini (google-genai) × OpenLLMetry, OpenInference, OpenLIT, the OTel contrib instrumentations and the Anthropic SDK's built-in tracing; LangChain / LangGraph; streaming, prompt caching (incl. 1-hour TTL), reasoning tokens, concurrency, early stream exit, large payloads, old versions.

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
