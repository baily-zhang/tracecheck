[English](SUMMARY.md) | 中文

# 全行业 LLM 可观测性测试汇总（2026-12-01）

> 本文件汇总 `industry/` 下全部三轮（Wave 1 / Wave 2 / Wave 3）共 15 个目录（涵盖 16 个服务/插桩产品）的测试结果与 devin 审核结论（[`REVIEW-wave1.md`](REVIEW-wave1.md)、[`REVIEW-wave2.md`](REVIEW-wave2.md)、[`REVIEW-wave3.md`](REVIEW-wave3.md)）。
>
> 根 `README.md` 已先行测试的基准后端（Arize Phoenix `22.1.0`、Langfuse `4.88.0`、`otelcol-contrib 0.166.0`）以及基础插桩层（OpenLLMetry、OpenInference、OpenLIT、OTel contrib、Anthropic Python/TS SDK）不重复列于本总表，但在交叉对比中引用其编号（#1–#23）。
>
> 审核状态说明：Wave 1–3 所有标记 `FIX` 的报告已按 devin 审核意见完成措辞、事实与证据修订；其中 **Helicone**、**SigNoz**、**Langfuse AI Gateway** 及 **Grafana Cloud** 在审核后由其他 agent 补测或重跑，并已于 2026-12-01 经终审（[`REVIEW-final.md`](REVIEW-final.md)）独立复跑关键场景、结果一致；终审未复跑的部分在下表“实测 / 推测”列与第 3 节单独注明。

---

## 1. 总表

| 服务 | 类别 | 版本 | devin 结论 | 最重要的 1–3 条发现 | 实测 / 推测 | 是否可以对外说 |
|---|---|---|---|---|---|---|
| **MLflow Tracing**（[`mlflow/RESULT.md`](mlflow/RESULT.md)） | LLM 可观测性后端 + 自带插桩 | `mlflow 3.18.0`（SQLite，未装 `litellm`） | **FIX**（已修订；装 `litellm` 路径未补测） | 1. 内置价格表开箱算准三家缓存/reasoning，且父子 span 在 trace 级自动去重（设计行为）；<br>2. OTLP 不读 1h 缓存私有字段（少算 32%），不对兄弟/双根重复 span 去重（2×；全局 OTel + `mlflow.anthropic.autolog()` 同为 2×）；<br>3. `mlflow.anthropic.autolog()` 不记流式用量（docstring 已声明但运行时无警告，`messages.stream()` 0 trace）；`mlflow.gemini.autolog()` 未声明却完全不记流式（0 trace） | 实测（装 `litellm` 后 1h 退化与下游按 span 求和 2× 为推测） | **是（带限定）**：autolog 1h 正确须限定“未安装 `litellm` 时” |
| **Jaeger v2**（[`jaeger/RESULT.md`](jaeger/RESULT.md)） | 纯追踪存储后端 | `jaegertracing/jaeger:2.23.0`（默认内存） | **PASS** | 1. 全部 token 属性（含私有 1h 字段）与大 prompt（实测 18 MiB）无损保存、无截断；<br>2. 沿用 OTel Collector 默认接收上限（gRPC 4 MiB / HTTP 20 MiB），批量累积超限整批丢弃、gzip 无效、服务端 0 行日志；<br>3. 旧端点 `/api/services` 与 `/api/traces?service=` 返回 404，需改用 `/api/v3/*` | 实测（`/metrics` 盲区与外部持久化后端行为为推测） | **是** |
| **Grafana Tempo**（[`tempo/RESULT.md`](tempo/RESULT.md)） | 纯追踪存储后端 | `grafana/tempo:3.1.1`（单体本地存储） | **FIX**（已修订） | 1. 文档化默认 `max_attribute_bytes=2048`（用于防 OOM）对发送方静默截断，mock 17/17 场景的 JSON prompt 全被截坏（服务端有限频 warn 和指标）；<br>2. 3.x 单体模式（`pushLocal`）同样命中 `tempo#8467` 非 UTF-8 安全截断，中文/emoji 末尾变 `U+FFFD` 乱码且污染落盘 Parquet；<br>3. 超 `max_bytes_per_trace`（5 MB）的 trace 返回 HTTP 200 后被丢弃（对发送方静默，服务端有 `TRACE_TOO_LARGE` warn 与 `tempo_discarded_spans_total` 指标）（`/api/v2/traces/{id}` 返回 200 空对象）；OTLP 上限同 gRPC 4 MiB / HTTP 20 MiB | 实测（“生产常规 LLM 调用几乎均超 2048 B”与分布式空 trace 原因为推测） | **是** |
| **Grafana Alloy**（[`alloy/RESULT.md`](alloy/RESULT.md)） | 遥测收集器（Collector 发行版） | `grafana/alloy:v1.22.0` | **PASS** | 1. 继承 OTel Collector 默认接收上限（gRPC 4 MiB / HTTP 20 MiB），单大 span 或批量累积超限整批丢弃，gzip 与单属性截断均无效；<br>2. 服务端日志 0 行，且 `otelcol_receiver_refused_spans_total` 为 **0**，仅传输层 `rpc_server_*` / `http_server_*` 状态码指标可见；<br>3. 常规大小下 100% 精确透传所有 token 属性，不做去重 | 实测（外推至 `otelcol-contrib` 指标盲区为推测） | **是** |
| **Pydantic Logfire**（[`instrumentors/RESULT.md`](instrumentors/RESULT.md)） | 第三方插桩 SDK | `logfire 6.1.0`（选装 `genai-prices 0.2.5`） | **FIX**（已修订） | 1. 默认与 Anthropic SDK 原生 span 产生父子重复（设 `suppress_other_instrumentation=True` 可消除；是否翻倍取决于后端）；<br>2. 规范字段缺 `cache_write`（写 `cache_creation`）与 `reasoning`（仅存于 `gen_ai.usage.raw`）；流式无 +1、不丢中断流，但拆成 2 个 span 且双倍存 prompt；<br>3. `logfire[google-genai]` 在 `google-genai 3.x` 上 0 span（README #15 传导） | 实测（Logfire Cloud 后端是否解析 `raw`、真实后端重复倍数为推测） | **是（带限定）**：须注明未测 Logfire Cloud，Gemini 为 #15 传导 |
| **Traceloop SDK**（[`instrumentors/RESULT.md`](instrumentors/RESULT.md)） | 第三方插桩 SDK（OpenLLMetry 全家桶） | `traceloop-sdk 0.63.1` | **FIX**（已修订） | 1. 核心 token 与重复计数行为与单装 OpenLLMetry 完全一致，完整复现 README #1/#2/#3/#4/#8/#9/#14 与 `openllmetry#4660`；<br>2. 差异：默认自动插桩 30+ 库、自带指标与 Batch 导出，且 Gemini 3.x 开箱可用；<br>3. OpenLLMetry 的 OpenAI 插桩会把 `extra_headers` 原样写入 `gen_ai.headers`（并非 `Traceloop.init()` 独有） | 实测（LangChain 叠加、threading 修复及 `gen_ai.headers` 敏感泄露风险为推测） | **是（带限定）**：泄露风险与自动插桩叠加须标推测 |
| **LiteLLM Proxy**（[`litellm/RESULT.md`](litellm/RESULT.md)） | AI 网关 / 代理 | `litellm 1.111.1`（`prisma 0.11.0` 钉死） | **FIX**（已修订；SpendLogs 未经 devin 独立复跑） | 1. 网关自身计费精确覆盖 Claude 1h/混合缓存、OpenAI 缓存/reasoning、Gemini thinking，且为无 `include_usage` 的 OpenAI 流式自动补全上游请求并向客户端剥离末包；<br>2. 导出 OTel span 默认只有 `input/output/total`（缺缓存与 reasoning），Gemini 原生流式 OTel span 成本恒为 `$0`；<br>3. `google-genai 3.x` 默认走 `/v1` 直接报 405（需 `api_version="v1beta"`）；另装 `prisma` 或 `litellm[extra-proxy]` 解析到 `0.15.0` 缺 `prisma.builder` | 实测 + 源码核对（SpendLogs 落库原报告实测、审核未独立复跑；双端共存对后端成本影响与官方镜像 prisma 为推测） | **是（剔除 #6 等后）**：见第 3 节不可对外项 |
| **Grafana Cloud**（[`grafana-cloud/RESULT.md`](grafana-cloud/RESULT.md)） | 托管云可观测性平台（AI Observability 底座） | 托管 Tempo `weekly-r279` + Mimir `r419` + OpenLIT `1.45.0`（经用户授权使用其 Free Tier 账号，未调用真实模型 API） | **FIX**（wave2 时为空目录；补测已经终审复跑：键名探针、UTF-8 探针、16 MB 批量/单 span 一致） | 1. OTLP 写入后，Tempo 读回中缺少 `gen_ai.{input,output}.messages`、`gen_ai.system_instructions`、`gen_ai.tool.definitions` 4 个键（16 B 也一样），旧版 `gen_ai.prompt` 与 OpenInference `input.value` 保留；Loki 同期 0 条，是否被分流到 Agent Observability 等其他存储未查；<br>2. 托管 Tempo 同样在 2048 B 处按字节截断且不保证 UTF-8 完整（中文/emoji 尾部为非法 UTF-8 与 U+FFFD）；<br>3. 多层上限：HTTP 解压后 20 MiB 返回 413（gzip 无效）；内部 15 MiB 上限返回可重试 429，重试后 16 MB 请求撞到 7.5 MB 单 trace 上限，单 span 返回 422，批量返回 200 加 `partial_success`（OTel Python SDK 1.45.2 不解析，客户端无任何提示）；6 MB 多属性 trace 返回 200 后读回为空（1 次样本）。另：OpenLIT SDK 的 #18 / #8 / #19 / Gemini thinking 漏计原样进入 Mimir 指标（SDK 行为的传导，不是 Grafana 后端计价） | 实测（是否转存其他存储、7.5 MB 与 5 MB 两道上限的内部路由为推测） | **是（带限定）**：须注明“Tempo 读回缺失，非确认删除”与“使用用户账号” |
| **OpenObserve**（[`openobserve/RESULT.md`](openobserve/RESULT.md)） | LLM 可观测性后端（带计价） | `openobserve/openobserve:v1.2.0` | **FIX**（已修订） | 1. 不认 OTel 规范 `cache_write.input_tokens`（只认非规范 `cache_creation.input_tokens` 和 OpenInference），Anthropic SDK 自带 tracing 少算 16%（0.840×）；1h 缓存按 5m 价算；不去重；<br>2. 对缺失 usage（甚至显式传 0）的 span 静默用 `o200k` 分词器估算并计费，无估算标记（显式 0 时写出 `in=0, out=0, total=1804` 矛盾字段）；<br>3. OpenAI/Gemini 计价精确且免受 #14/#16 影响；默认接收上限宽松（gRPC 32 MiB / HTTP 200 MiB），但 gRPC 超限仍整批丢失、服务端 0 日志 | 实测（真实流量下缓存命中估算高估与 B3 内部实现原因为推测） | **是** |
| **ClickStack / HyperDX**（[`clickstack/RESULT.md`](clickstack/RESULT.md)） | 全栈可观测性平台（含 `/llm` 看板） | `clickhouse/clickstack-all-in-one:2.47.0` | **FIX**（已修订） | 1. ClickHouse 原表 100% 完整保存所有属性且无截断，但全部存为 `String`（直接 `sum` 报错、比较走字典序）；<br>2. `/llm` 看板（按前端产物 SQL 在 ClickHouse 执行，未经浏览器渲染）能算对 OpenAI/Gemini 且不触发 #14，但不认规范 `cache_write` 也不认 OpenLLMetry 点号 `cache_creation`（0.840×），不支持 1h 缓存，不去重；<br>3. 零参数启动横幅误导（未建 Team 或设 `INGESTION_API_KEY` 前 4317/4318 未监听）；内置 Collector 沿用 gRPC 4 MiB / HTTP 20 MiB 上限，超限整批丢、0 日志 | 实测（`/llm` 为产物 SQL 执行、未经 UI 渲染；建 Team 后行为及 OpenLIT exclusive 处理为推测） | **是（带限定）**：须说明 `/llm` 为 SQL 复现，且不外推鉴权结论 |
| **Helicone（自托管）**（[`helicone/RESULT.md`](helicone/RESULT.md)） | AI 网关 / 代理 | `main@9254d10e5f11` 自建源码栈（非官方镜像） | **FIX**（已补测修订；终审从源码重建全栈复跑 44 场景，与 `results_raw.json` 逐条一致） | 1. **最可靠缺陷（已核实）**：请求列表与看板 Metrics 的 `total_tokens` 均不含缓存 token（OpenAI 缓存命中显示 386 vs 2306），看板 Metrics 还额外漏掉 OpenAI reasoning（380 vs 1020）；<br>2. 真实响应格式下 Claude 1h/混合缓存与 OpenAI 缓存/reasoning 成本全准（1.000×），不注入 `include_usage`，不记 Anthropic reasoning；<br>3. 官方 `docker/docker-compose.yml` 存在 3 处开箱缺陷（worker 路径/Node 18、缺 PostgREST、漏 `REQUEST_CACHE_KEY`） | 实测 + 源码核对（真实 Anthropic API 别名响应 `model` 行为、兼容上游范围与 Jawn OTLP 为推测） | **部分可说**：`total_tokens`/Metrics 漏数、OpenAI 计价、真实响应格式下（带 `usage.cache_creation`）Claude 1h/混合缓存计价准确、compose 缺陷可对外说（须限定源码栈）；mock 相关的 Anthropic `$0` 不对外说 |
| **OpenLIT 平台 + SDK**（[`openlit-platform/RESULT.md`](openlit-platform/RESULT.md)） | LLM 可观测性平台 + 插桩 SDK | 平台 `2.2.0` + SDK `openlit 1.45.0` | **FIX**（已修订） | 1. **高危新发现**：OpenLIT SDK 漏计 Gemini thinking token（`thoughtsTokenCount`），平台输出少算 71%、成本仅 0.301×（少算 70%）；<br>2. 默认安装下平台服务端不为第三方插桩补算成本（OpenLLMetry/OpenInference 成本恒 `$0`，OpenInference 连 token 看板也全空）；<br>3. #18 在平台上表现为 token 与成本面板分裂（叠加最新 SDK 出现 `total < prompt`）；#19 估算值混入真实总成本；接收上限双协议 32 MiB（HTTP 逐字节验证，gRPC 取自报错），超限服务端 0 日志 | 实测 + 源码核对（Grafana Cloud 继承影响、UI 自动价格同步为推测） | **是（带限定）**：平台不算成本须加“默认安装下” |
| **SigNoz（自托管）**（[`signoz/RESULT.md`](signoz/RESULT.md)） | 全栈 OTel 可观测性平台（含 AI 看板） | `v0.152.0` / `signoz-otel-collector v0.144.19` | **FIX**（已修复脚本并重跑修订；终审完整复跑 Phase 1+2 共 23 组，逐项一致） | 1. **核心新发现**：内置 AI 看板的“缓存命中率”公式 `B/(A+B)` 把缓存算了两次，实际 97% 显示为 49%、上限锁死 50%；<br>2. 录入价格后单 span 计价精确且不触发 #14，但自托管按文档默认 0 条价格规则、后补不回溯，不支持 1h 缓存，不去重；完成首次引导前健康检查全绿但 4317/4318 断连丢数据；<br>3. 内置 Collector 沿用 gRPC 4 MiB / HTTP 20 MiB 上限，超限整批丢，且日志 0 行、`otelcol_receiver_refused_spans` 为 0（亦无默认传输状态码指标） | 实测 + 源码/文档核对（网络重试重复累加、OpenRouter 同步与 OpenLIT 碰巧命中公式为推测） | **是**（2026-12-01 已检索上游 issue/PR，未见同类报告） |
| **Opik（自托管）**（[`opik/RESULT.md`](opik/RESULT.md)） | LLM 可观测性平台 + 原生 SDK | `2.3.9`（后端 + `opik 2.3.9` SDK） | **FIX**（已修订） | 1. OpenInference 走 OTLP 接入时，因 `OpenInferenceMappingRules` 漏映射 `llm.provider`，三家 provider 24 个带 usage 场景成本全为 `$0`；<br>2. OTel 计价器只认非规范 `cache_creation.input_tokens`，不认规范 `cache_write.input_tokens`（Anthropic SDK 原生 span 少算 16%）；不支持 OTLP 1h 缓存且不去重；<br>3. 原生 `track_anthropic` 能算准 1h/混合缓存（含流式）；但 `track_openai` 指向非官方 `base_url` 未传 `provider` 时成本 `$0`，且装 `opik` 会经 `litellm<1.106` 把 `openai` SDK 降级到 2.x | 实测 + 源码/依赖核对（HTTP 更高上限与 `track_openai` 跑在 `openai 3.x` 未测） | **是** |
| **Laminar（自托管）**（[`laminar/RESULT.md`](laminar/RESULT.md)） | LLM 可观测性平台 + 原生 SDK | `app-server:latest`（digest `d2457055…`，源码对照 `v0.3.5`）+ `lmnr 0.9.4` | **FIX**（已修订；Gemini 流式 chunk 语义待真实 API 验证） | 1. 后端完全不识别 OpenInference 属性（`span_type=0`，token 和成本静默归零）；<br>2. 自家 `lmnr` SDK 修了 #1/#2/#3/#9（提前 break）与 `openllmetry#4660`，但未写 1h 缓存字段（后端其实支持）、流断网丢输入 token，且 Gemini 流式完全不读 `thoughts_token_count`；<br>3. OTLP/HTTP 默认上限仅 **5 MiB**（约 12 × 250 KiB 即整批 413 拒收），gRPC 反而高达 25 MiB（超限 `OUT_OF_RANGE`、服务端 0 日志） | 实测 + 源码核对（Gemini 流式 `candidates` 累加依赖 mock 语义；`lmnr` 按字节分批未实测） | **是（剔除 Gemini `candidates` 累加后）**：只对外说流式不读 `thoughts` |
| **Langfuse AI Gateway**（[`langfuse-gateway/RESULT.md`](langfuse-gateway/RESULT.md)） | AI 网关 / 代理 | `4.88.0`（Rust 网关 + Langfuse v4） | **FIX**（终审已复跑预算/摄取模式补测与表 2.1 全部 26 个用例；`gateway_sdk_results.json` 中 `early_stop`/`mid_fail` 两条须用新版 `mock_bridge.py` 重新导出） | 1. 网关自身计费全准（含 Claude 1h/混合缓存及流式、OpenAI 缓存/reasoning），自动注入并透传 `include_usage`，流中断保留已收到输入 token；<br>2. 当应用自己的 OTel（哪怕仅 Anthropic SDK 自带 tracing）也导出到同一 Langfuse 项目时，同一调用落库 2–3 份用量（token 2.000×–3.000×，成本 1.676×–3.006×）；<br>3. 不支持 Gemini 原生端点（`GOOGLE_AI_STUDIO` 亦禁自定义 `baseURL`），丢弃 Anthropic `thinking_tokens` 细分；（#5：UI 禁止在 `NONE` 下新建预算，却允许已有预算 Key 的组织切到 `NONE`，且没有警告；切换后预算不再执行，实测） | 实测（终审复跑；表 2.2 客户端插桩栈倍数仅复跑 sdk_only 一项，其余为原始 JSON 重算；#5 的合规影响为推测） | **是（带限定）**：#1 须写明是部署配置问题；#5 须写明“官方文档未说明 `NONE` 与预算的交互” |

---

## 2. 每个服务的一句话结论（中 / 英）

1. **MLflow Tracing (`3.18.0`)**
   - **中文**：MLflow 内置价格表开箱就能算对 Claude、GPT-5、Gemini 的缓存与 reasoning 成本（未安装 `litellm` 时连 `autolog` 的 1 小时缓存也能算对），trace 级汇总会去掉父子重复；但走 OTLP 时它不读 1 小时缓存的时长（少算约 32%），也不去重 Anthropic SDK 自带 span 与 OpenLLMetry 的重复（成本 2×），而它自带的 `mlflow.anthropic.autolog()` 不记录流式调用的用量，`mlflow.gemini.autolog()` 根本不记录流式调用。
   - **English**: MLflow 3.18 prices Claude, GPT-5, and Gemini cache/reasoning accurately out of the box (and deduplicates parent-child spans at trace level), with `mlflow.anthropic.autolog()` even pricing 1h cache writes correctly when `litellm` is not installed; however, its OTLP ingestion ignores 1h cache TTL (underbilling by ~32%) and does not deduplicate sibling/duplicate root spans (2×), while `mlflow.anthropic.autolog()` drops streaming usage and `mlflow.gemini.autolog()` drops streaming calls entirely.

2. **Jaeger v2 (`2.23.0`)**
   - **中文**：Jaeger 默认配置会原样、不截断地保存所有 token 属性和大 prompt（实测至 18 MiB），但沿用 OTel Collector 的接收上限（gRPC 4 MiB、HTTP 20 MiB）：一批超限就整批丢弃，gzip 没用，Jaeger 自己的日志里一行都没有。
   - **English**: Jaeger v2.23 preserves every token attribute and large prompt verbatim without truncation (tested up to 18 MiB), but inherits OTel Collector's default ingest limits (4 MiB gRPC / 20 MiB HTTP), silently dropping whole batches even with gzip and logging zero server-side lines.

3. **Grafana Tempo (`3.1.1`)**
   - **中文**：Tempo 默认把每个属性截到 2048 字节（文档写明的防 OOM 默认值），LLM 的 prompt 和消息内容几乎都会被截断、JSON 解析失败，且 3.x 单体模式同样会把中文和 emoji 截在字符中间变成乱码并污染 Parquet；token 数不受影响，但超过 5 MB 的 trace 会在返回 HTTP 200 之后被丢掉。
   - **English**: Tempo 3.1.1 truncates every attribute at its documented 2,048-byte default, breaking JSON prompts and slicing multi-byte Chinese/emoji mid-character into invalid UTF-8 (`U+FFFD`) even in 3.x monolithic mode (corrupting Parquet files); token counts stay intact, but traces over 5 MB are dropped after returning HTTP 200 (silent to the sender; Tempo logs a warning and counts the discard).

4. **Grafana Alloy (`v1.22.0`)**
   - **中文**：Alloy 的默认接收上限和 OTel Collector 相同（gRPC 4 MiB、HTTP 20 MiB），一批超限会整批丢失，而且日志和 `otelcol_receiver_refused_spans_total` 指标都看不出来，只有 gRPC/HTTP 服务端请求时长指标里的状态码能看到。
   - **English**: Grafana Alloy v1.22 shares OTel Collector's default 4 MiB gRPC / 20 MiB HTTP limits and drops oversized batches whole—invisible in both logs and `otelcol_receiver_refused_spans_total`, surfacing only via transport-level RPC/HTTP status-code duration metrics.

5. **Pydantic Logfire (`6.1.0`)**
   - **中文**：Logfire 默认会和 Anthropic SDK 自带的 span 各记一份用量（父子两份），设 `suppress_other_instrumentation=True` 可以去掉；它的规范字段缺缓存写入和 reasoning（仅存于 `gen_ai.usage.raw`），流式无 +1 但拆成两个 span 且双倍存 prompt，Gemini 插桩在 `google-genai 3.x` 上因上游 OTel 限制（#15）一个 span 都不产生（注：未测 Logfire Cloud 后端）。
   - **English**: Logfire 6.1 double-counts Anthropic usage by default alongside the SDK's built-in span (avoidable via `suppress_other_instrumentation=True`), omits spec `cache_write` and `reasoning` attributes (keeping them only in `gen_ai.usage.raw`), duplicates prompts across two spans when streaming, and emits zero spans on `google-genai 3.x` due to upstream OTel #15 (Logfire Cloud backend untested).

6. **Traceloop SDK (`0.63.1`)**
   - **中文**：`Traceloop.init()` 的 token 和重复计数行为与单装 OpenLLMetry 完全一样，README 里已知的 OpenLLMetry 缺陷全部复现；区别在于默认全量自动插桩且 Gemini 3.x 开箱可用，另外 OpenLLMetry 的 OpenAI 插桩会把 `extra_headers` 原样写进 `gen_ai.headers`。
   - **English**: `Traceloop.init()` behaves identically to standalone OpenLLMetry on tokens and duplicates—reproducing every known OpenLLMetry issue (#1–#4, #8, #9, #14)—while enabling auto-instrumentation across 30+ libraries with working Gemini 3.x support; additionally, OpenLLMetry's OpenAI instrumentation writes `extra_headers` verbatim into `gen_ai.headers`.

7. **LiteLLM Proxy (`1.111.1`)**
   - **中文**：LiteLLM 用自己的价格表能把 Claude 1 小时/混合缓存、OpenAI 缓存/reasoning 和 Gemini thinking 的成本都算对，OpenAI 流式没设 `include_usage` 时还会替你向上游补上；但它导出的 OTel span 默认只有 input/output/total（缺缓存和 reasoning），Gemini 原生流式接口的 span 成本恒为 `$0`，`google-genai 3.x` 默认走 `/v1` 会直接 405（要设 `api_version="v1beta"`）。
   - **English**: LiteLLM Proxy 1.111.1 bills Claude 1h/mixed caching, OpenAI caching/reasoning, and Gemini thinking accurately and auto-injects `include_usage` upstream on OpenAI streams; however, its default OTel spans omit cache and reasoning attributes, native Gemini streaming spans report `$0` cost, and `google-genai 3.x` fails with HTTP 405 unless `api_version="v1beta"` is set.

8. **Grafana Cloud（AI Observability 底座，经用户授权使用其 Free Tier 账号测试）**
   - **中文**：**Grafana Cloud（AI Observability 底座，经用户授权使用其 Free Tier 账号测试）**：OTLP 写入后，托管 Tempo 读回中缺少 OTel GenAI 的 4 个内容属性（`gen_ai.input.messages` 等，哪怕只有 16 字节；是否转存到其他存储未查），其余属性在 2048 字节处按字节截断，中文和 emoji 会变成乱码；16 MB 的 span 先收到可重试的 429，重试后批量请求返回 200 并在 `partial_success` 里说明丢了这一条，而 OTel Python SDK 不读这个字段，客户端毫无提示；Mimir 里的 token 与成本指标完全照搬 OpenLIT SDK 的缺陷（输入不含缓存、1 小时缓存少算 32%、无 usage 时按字符估算、Gemini thinking 漏计 70%）。
   - **English**: **Grafana Cloud (AI Observability backend, tested with the user's Free Tier account)**: after OTLP ingest, hosted Tempo returns spans without the four OTel GenAI content attributes (`gen_ai.input.messages` etc., even at 16 bytes; whether they are routed to another store was not checked) and truncates other attributes at 2,048 bytes mid-character; a 16 MB span gets a retryable 429, then the retried batch returns HTTP 200 with a `partial_success` the OTel Python SDK never reads; Mimir metrics inherit OpenLIT SDK's errors (cache-less input, 1h cache −32%, char-based estimates, Gemini thinking −70%).

9. **OpenObserve (`v1.2.0`)**
   - **中文**：OpenObserve 内置价格表能算对 OpenAI 和 Gemini 的缓存与 reasoning，也不会像 Langfuse 那样重复收费；但它不认 OTel 规范的 `gen_ai.usage.cache_write.input_tokens`（Anthropic SDK 自带 tracing 用的正是这个名字），缓存写入少算 16%，1 小时缓存按 5 分钟价算，不去重，而且没有 usage 的 span 会被它悄悄按分词器估算并计费、没有任何标记。
   - **English**: OpenObserve 1.2 prices OpenAI and Gemini caching/reasoning accurately without double-billing, but ignores the OTel spec's `gen_ai.usage.cache_write.input_tokens` (underbilling Anthropic SDK native spans by 16%), prices 1h cache at the 5m rate, does not deduplicate, and silently estimates and bills spans missing usage with no flag.

10. **ClickStack / HyperDX (`2.47.0`)**
    - **中文**：ClickStack 把所有 token 属性原样存进 ClickHouse（全部是字符串），它的 `/llm` 看板（按前端产物 SQL 实测）能算对 OpenAI 和 Gemini，但不认规范名 `cache_write` 也不认 OpenLLMetry 的点号 `cache_creation`（缓存写入按普通输入价算），不支持 1 小时缓存，也不去重；内置 Collector 沿用 gRPC 4 MiB / HTTP 20 MiB 默认上限，超限整批丢失、日志 0 行。
    - **English**: ClickStack 2.47 stores all token attributes lossless in ClickHouse (as strings), and its `/llm` SQL accurately bills OpenAI and Gemini without double-charging reasoning, but misses both spec `cache_write` and OpenLLMetry's dotted `cache_creation` (0.84×), ignores 1h TTL, does not deduplicate, and silently drops oversized batches at its Collector's 4 MiB gRPC / 20 MiB HTTP defaults.

11. **Helicone（自托管 `main@9254d10e` 源码栈）**
    - **中文**：Helicone 自托管源码栈直接读原始响应，真实响应格式下 Claude 1 小时/混合缓存和 OpenAI 缓存、reasoning 成本都算得对；但请求列表与看板 Metrics 的 `total_tokens` 不含缓存 token（OpenAI 缓存命中显示 386，实际 2306），看板 Metrics 还额外漏掉 OpenAI reasoning（显示 380，实际 1020），官方 docker-compose 需多处补丁才能跑通。
    - **English**: Self-hosted Helicone (`main@9254d10e` built from source) accurately bills Claude 1h/mixed caching and OpenAI caching/reasoning under realistic responses, but excludes cached tokens from `total_tokens` across both request queries and Metrics (386 vs. 2,306) while Metrics also drops OpenAI reasoning tokens (380 vs. 1,020), and its official docker-compose requires patches to run.

12. **OpenLIT 平台 (`2.2.0`) + OpenLIT SDK (`1.45.0`)**
    - **中文**：默认安装下 OpenLIT 平台自己不为第三方插桩补算成本，OpenLLMetry 和 OpenInference 接进来成本恒为 `$0`（OpenInference 连 token 都不显示）；用 OpenLIT SDK 时，Gemini 的 thinking token 不计入输出也不计费（成本只有实际的 30%），Claude 的 token 面板不含缓存、和成本面板对不上；内置接收端上限 32 MiB，超限同样静默丢弃。
    - **English**: By default, OpenLIT Platform 2.2 computes no server-side costs, leaving OpenLLMetry and OpenInference at `$0` (with OpenInference showing no tokens at all); with OpenLIT SDK 1.45, Gemini thinking tokens are dropped from output and billing (0.30× cost) and Anthropic token panels exclude cache while cost includes it; its 32 MiB receiver still drops oversized requests silently.

13. **SigNoz (`v0.152.0` / Collector `v0.144.19`)**
    - **中文**：SigNoz 把所有 token 属性按数值完整存进 ClickHouse，录入价格后单 span 成本算得准（不重复收 OpenAI reasoning 钱）；但自托管版按文档默认没有价格表、后补不回溯，1 小时缓存按 5 分钟价算，重复 span 不去重；内置 AI 看板“缓存命中率”公式把缓存算了两次，实际 97% 显示成 49%、最高只能到 50%；内置 Collector 沿用 gRPC 4 MiB / HTTP 20 MiB 上限，超限整批丢且日志和指标全盲。
    - **English**: Self-hosted SigNoz 0.152 stores numeric token attributes cleanly and prices single spans accurately once rules are added (avoiding #14), though it ships with zero default pricing rules (as documented) and never backfills; its built-in AI dashboard double-counts cache in the cache-hit-ratio denominator (capping hit rate at 50%, showing 49% for 97%), and its Collector silently drops batches over 4 MiB gRPC / 20 MiB HTTP with zero logs or refused-span metrics.

14. **Opik (`2.3.9` 自托管)**
    - **中文**：Opik 原生的 `track_anthropic` 能把 Claude 的 1 小时和混合缓存（含流式）都算对，OpenLLMetry 接进来的 OpenAI/Gemini 成本也对；但用 OpenInference 走 OTLP 接入时因漏映射 `llm.provider` 全部成本都是 `$0`，它只认非规范 `cache_creation` 不认规范 `cache_write`（Anthropic SDK 原生 span 少算 16%），`track_openai` 指向非官方网关地址不传 `provider` 成本也为 `$0`，且装 `opik` 会把 `openai` SDK 降级到 2.x。
    - **English**: Opik 2.3.9's native `track_anthropic` prices 1h and mixed Claude caching accurately (including streaming), and OpenLLMetry OpenAI/Gemini billing is accurate; however, OpenInference over OTLP bills `$0` across all 24 usage scenarios because `llm.provider` is unmapped, OTel pricing ignores spec `cache_write` (0.84×), `track_openai` bills `$0` against custom `base_url`s without an explicit `provider`, and installing `opik` downgrades `openai` to 2.x via `litellm`.

15. **Laminar (`app-server:latest` + `lmnr 0.9.4`)**
    - **中文**：Laminar 后端完全不认 OpenInference 属性，用 OpenInference 接入时 token 和成本全是 0；自家 `lmnr` SDK 修掉了 Anthropic 重复 span、流式 +1、提前中断丢 span，但 1 小时缓存仍按 5 分钟价计（后端其实支持，只是 SDK 不写该字段），Gemini 流式会丢掉 thinking token；OTLP/HTTP 默认上限只有 5 MiB，一批约 12 个 250 KiB prompt 就会整批 413 拒收。
    - **English**: Laminar's backend ignores OpenInference attributes completely (recording 0 tokens and `$0`); its `lmnr` 0.9.4 SDK fixes Anthropic duplicate spans, streaming +1, and early stream exit, but omits 1h cache TTL (despite backend support) and drops `thoughts_token_count` on Gemini streams; default OTLP/HTTP payload limit is only 5 MiB, rejecting ~12 × 250 KiB batches with HTTP 413.

16. **Langfuse AI Gateway (`4.88.0`)**
    - **中文**：网关自身计费很准，覆盖 Claude 1 小时/混合缓存（含流式）、OpenAI 缓存和 reasoning，还会自动补上流式 `include_usage` 并在流中断时保留已收到的输入 token；但如果应用自己的 OTel（哪怕仅 Anthropic SDK 自带 tracing）也导出到同一 Langfuse 项目，同一调用会落 2–3 份用量（成本 1.7–3.0 倍）；不支持 Gemini 原生接口，也不单独记录 Anthropic thinking token；另外，把已有预算 Key 的组织切到 `NONE` 摄取模式后，预算不再执行，且没有任何提示。
    - **English**: Langfuse AI Gateway 4.88 bills accurately on its own—including 1h/mixed Claude caching (even streaming), OpenAI caching/reasoning, auto-injected `include_usage`, and input retention on aborted streams—but records 2–3 usage copies (1.7–3.0× cost) if app-side OTel (even Anthropic's built-in tracing) exports to the same Langfuse project, lacks native Gemini routing, drops Anthropic thinking-token breakdown, and stops enforcing existing key budgets once the org is switched to `NONE` ingestion, without warning.

---

## 3. 不能对外说的结论及原因

以下结论存在**尚未经 devin 复核**、**由 mock 格式差异引起**、**属于纯推断/未测边界**或**样本/限定不足**的情况，当前**不得**作为已确认的行业发现对外发布：

| 服务 | 不能对外说的结论 | 原因 |
|---|---|---|
| **Grafana Cloud** | “Grafana Cloud 主动删除 GenAI 内容属性”（确定性措辞）；“7.5 MB / 5 MB 上限分别来自哪一层”；Free Tier 速率限制参数对付费租户的适用性 | 只实测了 Tempo 读回缺失与 Loki 0 条，没有查 Agent Observability（需 `agento11y.record=true` 主动开启）等其他存储；云端内部路由是黑盒；只测了 Free Tier。 |
| **Helicone（自托管）** | “Helicone 把 Anthropic 5 分钟缓存写入按 `$0` 计费（0.200×）”“无日期模型别名（`claude-sonnet-4-5` / `claude-haiku-4-5`）对真实 Anthropic API 计价 `$0`” | 原报告两项 ❌ 均由根目录 `mock_anthropic.py` 省略 `usage.cache_creation` 子对象并回显无日期别名导致；补测证实带子对象且响应返回带日期 ID 时 100% 精确。真实 Anthropic API 请求无日期别名时是否总返回带日期 ID 仍待真实 API 验证。 |
| **Helicone（自托管）** | “Helicone Jawn OTLP 摄取端只读旧字段、不支持现行 OTel/OpenInference” | 仅源码审阅推断，未发送 OTLP 流量实测。 |
| **Laminar (`lmnr 0.9.4`)** | “`lmnr` SDK 在 Gemini 流式调用中把累计 `candidatesTokenCount` 当增量相加（1.299×）”以及 `stream/thinking` 的 `0.410×` 精确倍率 | 依赖 `mock_gemini.py` 假设每个 chunk 是累计值；`lmnr` 源码注释表明作者按真实 API 增量行为编写，而本仓库从未用真实 Gemini API 验证流式 chunk 语义。对外只可说“流式完全不读 `thoughts_token_count`”。 |
| **MLflow (`3.18.0`)** | “`mlflow.anthropic.autolog()` 总是能算对 1 小时缓存”（不带限定） | 未实测安装 `litellm`（如 `pip install mlflow[genai]`）后的计价路径；源码注释表明 `litellm` 不接受 `cache_creation_input_tokens_above_1hr`。对外必须限定“在未安装 `litellm` 时”。 |
| **MLflow (`3.18.0`)** | “`mlflow.gemini.autolog()` 的父子双 span 是重复 bug，导出到 Phoenix/Langfuse 会翻倍” | 源码确认双 span 及其 trace 级去重为设计行为（1.00×）；转发到其他后端为推断且用法少见、未实测。 |
| **LiteLLM Proxy (`1.111.1`)** | “SpendLogs 主键冲突静默丢记录（原发现 #6）” | 由 `mock_gemini.py` 固定返回 `"responseId": "mock-resp"` 引起；真实 Gemini/Anthropic 响应 ID 唯一。 |
| **LiteLLM Proxy (`1.111.1`)** | “LiteLLM 带 Postgres 启动必崩（不限装法）”“客户端与网关共存导致后端成本翻倍/变三倍” | 官方 Docker 镜像钉死的 `prisma` 版本未核对（仅实测另装 `prisma` / `extra-proxy` 解析到 `0.15.0`）；且 wave 2 审核未独立复跑带 Postgres 的 `SpendLogs`。双端共存仅实测了收集器 span 倍数，未接真实后端（MLflow 去重父子，Phoenix/Langfuse 不去重）。 |
| **ClickStack (`2.47.0`)** | “ClickStack 不校验 OTLP 鉴权” | 仅在“只设 `INGESTION_API_KEY`、未在 UI 建 Team”的引导中间状态实测，建 Team 后开启 `collectorAuthenticationEnforced` 的行为未测。 |
| **OpenLIT 平台 (`2.2.0`)** | “OpenLIT 平台绝对不能服务端算成本”“默认降级旧 SDK 下 `httpx POST` 让请求数翻倍” | 平台 UI 存在自动价格同步配置（未测），对外须加“默认安装下”；`httpx POST` 仅见于旧 SDK（0.125/2.54）且 devin 未单独复跑。 |
| **Pydantic Logfire / Traceloop** | Logfire Cloud / Traceloop Cloud 后端行为；`gen_ai.headers` 在 `TRACELOOP_TRACE_CONTENT=false` 时仍泄露敏感头；`Traceloop.init()` 自动修复线程池上下文或触发 LangChain 叠加 | 均未接入云端或未实测，属推断。 |
| **Grafana Alloy / OTel Collector** | “上游 `otelcol-contrib` 超限同样不计入 `otelcol_receiver_refused_spans_total`” | 仅在 Alloy 与 SigNoz 的 `otlpreceiver` 上实测为 0；外推到 `otelcol-contrib` 属于跨产品推断，尚未在 `otelcol-contrib` 上实测。 |
| **SigNoz (`v0.152.0`)** | “网络重试会导致 ClickHouse 重复累加成本” | 实测仅验证“同 span POST 两次存 2 行”；真实出口重试场景为推断。 |

---

## 4. 未测的服务及原因

除 Grafana Cloud 外（经用户授权使用其 Free Tier 账号，仍未调用真实模型 API，属 [`PROTOCOL.md`](PROTOCOL.md) “不使用用户凭证”的明示例外），均遵守 PROTOCOL 规则（不注册账号、不使用用户凭证、不调用真实云端模型 API）；以下服务未纳入实测：

### 4.1 需要注册账号的云服务（11 家）

| 服务 | 未测原因 | 备注 |
|---|---|---|
| **Datadog**（LLM Observability） | 托管云服务，须注册账号并获取 API Key | — |
| **LangSmith** | 托管云服务（自托管为企业商业授权），须注册账号 | — |
| **Braintrust** | 托管云服务，须注册账号 | — |
| **Honeycomb** | 托管云服务，须注册账号 | — |
| **New Relic** | 托管云服务，须注册账号 | — |
| **Dash0** | 托管云服务，须注册账号 | — |
| **Arize AX** | 商业托管云版，须注册账号 | 同厂开源本地版 **Arize Phoenix 22.1.0** 已在根 `README.md` 实测 |
| **W&B Weave** | 托管云服务，须注册账号（需 W&B API Key） | — |
| **Helicone 云** | 托管云服务，须注册账号 | 自托管源码栈（`main@9254d10e`）已在本轮实测 |
| **Langfuse 云** | 托管云服务，须注册账号 | 自托管 **Langfuse 4.88.0**（根 README）与 **Langfuse AI Gateway 4.88.0**（本轮）均已实测 |
| **Portkey 云** | 托管云服务，须注册账号 | — |

### 4.2 需要调用真实 API 才能验证的服务（4 家）

| 服务 | 未测原因 | 备注 |
|---|---|---|
| **Cloudflare AI Gateway** | 须配置账号并代理转发至真实上游模型 API（不允许指向本机回环 mock） | — |
| **OpenRouter** | 托管聚合网关，须账号及真实付费/上游 API 调用 | — |
| **Amazon Bedrock** | 云厂商托管推理与原生可观测性，须 AWS 账号与真实模型 API 调用 | — |
| **Google Vertex AI** | 云厂商托管推理与原生可观测性，须 GCP 账号与真实模型 API 调用 | — |
