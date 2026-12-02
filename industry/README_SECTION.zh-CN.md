[English](README_SECTION.md) | 中文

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

### 英文索引表新增行（可直接追加至根 `README.md` 英文索引表末尾）

```markdown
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
```
