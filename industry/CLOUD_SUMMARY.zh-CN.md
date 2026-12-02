[English](CLOUD_SUMMARY.md) | 中文

# 云端 LLM 可观测性与网关横评总报告（2026-12-01）

> 本报告汇总 2026-12-01 针对 **11 家托管云服务**的实测与独立交叉验证结果。
> 数据来源：各目录下经复核修订后的 `RESULT.md`、`REVIEW.md`、`CHANGES.md`（如有），以及 Honeycomb 的 `READBACK.md`（总控 UI 逐条读回）。
> 全程未修改任何付费设置，未购买额度，实际花费 **$0**。

---

## 1. 一句话结论与测试方法

**一句话结论**：云端托管平台几乎都继承了本地 OTel 生态的核心顽疾（**9/9** 家不去重 Anthropic 双 span，**8/9** 家 OTLP 无法按 1 小时缓存计价），且新增了云端独有的账单风险——OpenInference 半残映射让缓存读静默多算近 **3 倍**（LangSmith、Dash0、W&B Weave），Arize AX 把 `gen_ai.*` 缓存全丢导致最高 **5.965×** 膨胀，多家原生 SDK 存在崩溃、漏抓或少算 28%–98% 的缺陷，更有 4 家服务在无 usage 或中断流时静默估算且不打标记。

### 两种测试方法与区别

本次横评按服务形态分为两种方法：

1. **本地 mock 真值法（9 家云可观测性平台）**：LangSmith、Braintrust、Honeycomb、Datadog、New Relic、Dash0、Arize AX、W&B Weave、Langfuse Cloud。
   - **做法**：LLM 请求只发往本机 mock provider（返回我们选定的确定性 `usage` 作为真值，不调真实模型 API），仅把 OTLP span 或原生 SDK 遥测发到云端，再通过各家查询 API 读回（Honeycomb Free 版无查询 API，改由总控在 UI 逐条读回），逐项比对 token 与成本。
   - **特点**：可精确构造 1h/混合缓存写、thinking、无 usage 流式等边界场景，算出确切倍率。
2. **真实 provider 法（2 家托管 AI 网关）**：OpenRouter（仅 `:free` 免费模型）、Cloudflare AI Gateway（仅 Workers AI 每日免费 Neurons 额度）。
   - **做法**：云网关无法访问本机回环 mock，因此直接调用免费真实上游模型。没有预选真值，改以收到的 HTTP 响应中的 `usage` 对象为真值（`real provider, response usage as truth`），与网关自身的账本/日志/分析接口及本机 OTel 插桩器抓到的 span 比对。
   - **特点**：测的是“上游真实响应 vs 网关记账/客户端插桩”的一致性；受免费模型限制，无法测非零美元计费与 1h 缓存写费率。

### 独立交叉验证说明

- **devin 复核（6 家）**：LangSmith、Braintrust、New Relic、Dash0、Arize AX、Langfuse Cloud。每家独立复跑关键场景并全表重算真值，6 家均为 **FIX → 已修**（核心数字全部复现，仅修正文字、脚本可复现性、标注或脱敏问题）。
- **独立 Claude 子代理复核（4 家）**：devin 周额度耗尽后，按同样规则复核 Datadog（**PASS**）、W&B Weave（**FIX → 已修**）、OpenRouter（**FIX → 已修**）、Cloudflare AI Gateway（**FIX → 已修**）。
- **总控 UI 读回（1 家）**：Honeycomb Free 版不提供 Query Data API，由总控登录 UI 逐条打开全部 31 条 trace 核对字段与成本（[`honeycomb/READBACK.md`](honeycomb/READBACK.md)），作为交叉验证。

---

## 2. 总表

> 倍数均相对真值成本（除特别标明为 token 倍数）。每行标注来源文件、实测/推测边界与复核结论。

| 服务 | 类别 | 版本 / 方案 | 核心结论（1–3 条，带倍数） | 实测 / 推测 | 复核者与结论 |
|---|---|---|---|---|---|
| **LangSmith Cloud**<br>([`RESULT`](langsmith/RESULT.md)) | LLM 可观测性平台 + 原生 SDK | 服务端 `0.19.6`（US）<br>Developer 免费（5k traces/月）<br>`langsmith 0.16.4` | 1. OTLP 忽略全部 OpenInference 细分属性：缓存读多算 **2.979×**（Anthropic）/ **1.645×**（OpenAI、Gemini），缓存写少算 **0.840×**（5m）/ **0.567×**（1h）。<br>2. 原生 `wrap_anthropic` 调 `messages.create(stream=True)` 在 `anthropic 2.16.0` 上抛 `TypeError` 崩溃并遗留 `$0` `pending` run（`messages.stream()` 正常且 1h/混合缓存 **1.000×**）；`wrap_gemini`（BETA）漏计 `thoughts` 导致可见输出归零，少算 28.42%（**0.716×**）。<br>3. OTLP 不去重双 span（**2.000×**，流式 **2.006×**）且忽略 1h TTL（**0.676×**）；`wrap_openai` 全准（**1.000×**）；仅支持 OTLP/HTTP（gRPC 404）。 | 核心全实测；`wrap_gemini` 在 `candidates > thoughts` 下的通用少计公式与大载荷上限为推测 | devin：<br>**FIX → 已修**<br>（32 行算术 0 误差，7 场景 + gRPC 复现） |
| **Braintrust Cloud**<br>([`RESULT`](braintrust/RESULT.md)) | LLM 可观测性平台 + 原生 SDK | Starter 免费（1 GB/月）<br>`braintrust 0.54.0` | 1. 原生 SDK（`wrap_anthropic`/`wrap_openai`/`setup_genai`）在 20 个带 usage 场景全部 **1.000×**（含 1h/混合缓存流式与 Gemini thinking）；OpenInference 走 OTLP 也是一等支持（5m 与 reasoning 均 **1.000×**）。<br>2. OTLP 反向兼容分裂：认 `cache_creation`，忽略 OTel 规范 `cache_write` 与 SDK 私有 1h 字段，Anthropic SDK 原生 span 少算至 **0.840×**（5m）/ **0.567×**（1h）/ **0.609×**（混合）；OpenLLMetry/OpenInference 1h 少算至 **0.676×**。<br>3. 任何拓扑都不去重（双根、兄弟、父子嵌套、原生+OTLP 混用），相对单 span 约 **2×**（相对真值 **1.235×–2.002×**）；OpenLIT 不含缓存输入触发 0 截断（**0.952×**）；流式 span event 拆存为独立 `log` 行（不影响成本）。 | 核心全实测；原生+OTLP 下关 `ANTHROPIC_OPEN_TELEMETRY` 与自定义看板漏计为推测 | devin：<br>**FIX → 已修**<br>（11 场景复跑、66 行算术全一致） |
| **Honeycomb Cloud**<br>([`RESULT`](honeycomb/RESULT.md) / [`READBACK`](honeycomb/READBACK.md)) | 托管可观测性平台（摄取时成本富化） | Free 免费（US，20M events/月）<br>定价库 `0.2.1` / 数据 `0.2.5` | 1. OTLP `gen_ai.*` 单 span 计价对 Anthropic 5m、OpenAI 缓存/reasoning、Gemini thinking（OpenLLMetry）均 **1.000×**（同时认 `cache_write` 与 `cache_creation`，无 #14 重复计费）；缓存 > 输入时写明 `io.honeycomb.gen_ai.cost.error`，不出假账。<br>2. 不去重 Anthropic 双 span（两 span 均计价，合计 **2.000×**）；1h 缓存写按 5m 价算（**0.676×**，−32%）；12/12 OpenInference 场景全部无成本字段。<br>3. 字符串在 **65,535 B** 截断（70 KB JSON 截坏）；1.25 MB 多属性单 span 与混合批中 1.25 MB span 均返回 **HTTP 200** 后**静默丢弃**（混合批保留前后小 span；单属性 1.2 MB 先截断后存活）。 | 摄取与 31 条 trace UI 逐条读回为实测；UTF-8 中间截断、未查 AI Ecosystem 汇总页与 0-span 非延迟为推测 | 总控 UI 读回：<br>**已交叉验证**<br>（Free 版无查询 API；UI 实测修正原文档推断） |
| **Datadog LLM Obs**<br>([`RESULT`](datadog/RESULT.md)) | 全栈云可观测性平台 + 原生 SDK | US1 14 天试用（免费档 40k LLM spans/月）<br>`ddtrace 4.17.2` | 1. OTLP 忽略规范 `cache_write.input_tokens`（Anthropic SDK 原生 span **0.840×** / 1h **0.567×**），不去重双 span（**1.840×–2.002×**，1h **1.243×**）；不带 `DD-LLMObs-Enabled: true` 时 200 后 0 入库；OTLP 延迟 ~4 分钟。<br>2. 原生 `ddtrace` 非流式 1h/混合缓存 **1.000×**，但**流式**丢 `usage.cache_creation` 退化回 5m 价（1h **0.676×** / 混合 **0.725×**）；Anthropic thinking 丢 `reasoning_output_tokens` 并按字长猜角色分配（560/240 vs 650/150）。<br>3. `ddtrace` 自动注入 `include_usage=True`（**1.000×**），但显式 `False` 时静默客户端估算且标 `success`、忽略缓存（输入 **7.09×**，总成本 **0.742×**）；OpenInference 全准；`gemini-2.5-pro` 按目录价 `$0.75/$3.75` 计（对目录价 **1.000×**，对旧价 **0.379×–0.398×**）。 | 核心全实测；角色分摊机制与 Gemini 价目调整原因为推测 | 独立 Claude：<br>**PASS**<br>（9 场景复跑 + 全表算术一致；另发现大写 `ml_app` 检索不一致） |
| **New Relic Cloud**<br>([`RESULT`](newrelic/RESULT.md)) | 全栈云可观测性平台 + Python APM Agent | US Free 免费（100 GB/月）<br>`newrelic 14.3.0` | 1. 无服务端 LLM 成本计算；原始 OTLP `Span` 100% 无损存 token 属性（含 1h 私有字段与 OpenInference）。<br>2. 自动桥接 `aim-otel` 把 Anthropic 双 span 记为 2 条同 `request_id` 汇总（**2.000×**，流式输出 **2.008×**），丢全部缓存字段，忽略全部 OpenInference（0/9），且对 reasoning 反向兼容（认非规范 `reasoning_tokens`，丢规范 `reasoning.output_tokens`）。<br>3. 自家 Python APM Agent 少算 Anthropic 缓存输入 **97.9%–98.1%**（输入 **0.019×–0.021×**，总量 **0.072×–0.079×**），少算 Gemini thinking 输出 **71.1%**（输出 **0.289×**，总量 **0.373×**）；无 usage 流式被后端静默分词填进 Message `token_count` 且无标记；属性按 **4,095 UTF-16 码元**截断（UTF-8 安全、有 `NrIntegrationError`），HTTP 包在 `(950 KB, 1.02 MB]` 线包报 413（无 `NrIntegrationError`，gzip 可绕过）。 | 核心全实测；分词器具体家族、截断前分词、解压上限与 OTel+APM 同开翻倍为推测 | devin：<br>**FIX → 已修**<br>（10 场景/探针复跑、token 比率 0 误差） |
| **Dash0 Cloud**<br>([`RESULT`](dash0/RESULT.md)) | OTel 原生云可观测性平台（摄取时成本 + PromQL） | AWS `us-east-1` 14 天无限试用<br>OTLP `schema 1.36.0` | 1. 摄取时算 `dash0.gen_ai.usage.cost` 并出 PromQL 指标，单 span 无缓存写 **1.000×**（不重计 reasoning）；但不去重双 span（**1.840×–2.002×**，1h **1.243×**），落后 OTel 改名（只认旧名 `cache_creation`，忽略新名 `cache_write`，SDK 原生 span **0.840×**；1h 写 **0.676×** / **0.567×**）。<br>2. OpenInference 只做部分翻译（漏译 `prompt_details.*`/`completion_details.*`），缓存读多算 **2.979×**（Anthropic）/ **1.645×**（OpenAI），缓存写少算 **0.840×**（5m）/ **0.567×**（1h）。<br>3. 客户端预置 `dash0.gen_ai.usage.cost` 不被覆盖且直接进 PromQL 总成本；Gemini `generate_content` 在 `chats_total` 为 0；150 属性未触发文档 32 上限；128 KiB 截断 UTF-8 安全但截坏 JSON；HTTP/gRPC 等价。 | 核心全实测；“无 1h 费率档”与 `cache_tokens_output_total` 来源为推测 | devin：<br>**FIX → 已修**<br>（17 探针/场景复跑 + 全表算术一致） |
| **Arize AX Cloud**<br>([`RESULT`](arize-ax/RESULT.md)) | LLM 可观测性云平台（OpenInference 商业版） | AX Free 免费（25k spans / 1 GB/月）<br>1,188 默认 Cost Config<br>`arize 8.67.0` | 1. OpenInference 开箱全准（Anthropic 5m、OpenAI、Gemini 含 `2.5-flash` 显式 reasoning 均 **1.000×**）；但默认配置无 1h TTL 键，1h 缓存写按 5m 计（**0.676×**）。<br>2. `gen_ai.*` 映射器**丢弃全部缓存与 reasoning 子字段**，单 span 缓存读多算 **2.979×**（Anthropic）/ **1.645×**（OpenAI），叠加 Anthropic 双 span 最高放大至 **5.965×**（流式；`cache_read` **5.959×**）。<br>3. 无 usage 的 OpenAI 流式 span 在服务端被**静默估算并计费**（`2176 in / 2 out`，`$0.00274`，进 `costByModel`），REST 与 Arrow Flight 均无估算标记。 | 核心全实测；`chars/4` 四舍六入五成双公式（排除 tiktoken）与差价模型误计为推测 | devin：<br>**FIX → 已修**<br>（6 场景 8 span 复跑 + 全表算术 0 误差） |
| **W&B Weave**<br>([`RESULT`](wandb-weave/RESULT.md)) | LLM 可观测性平台 + 原生 SDK（CoreWeave Forge） | Pro 试用（余 29 天，后降 Free 1 GB/月）<br>`weave 0.54.1` | 1. 原生 SDK 三大坑：Gemini thinking 漏计 `thoughts_tokens`（**0.301×**，−69.95%）；`google.genai` 在 `weave.init()` 后导入被静默漏抓（**0/3**）；`anthropic.Messages.stream()` 丢全部 usage/成本/输出（**0.000×**）。<br>2. 全路径 Anthropic 1h 缓存写按 5m 价计（原生 1h **0.676×**、混合 **0.725×**；已存 TTL 拆分但无 1h 价目）。<br>3. OTLP（`/otel/v1/traces`）忽略全部 OpenInference 缓存属性（Anthropic 缓存读 **2.979×**，OpenAI/Gemini **1.645×**，5m/1h 写 **0.840×** / **0.567×**），不去重双 span（**2.000×**，流式 **2.006×**）；发 `/agents/otel/v1/traces` 返回 200 但 `/calls/stream_query` 为 0 条。 | 核心全实测；Float32 导致 ~2.5×10⁻⁸ 漂移与显式 `patch_google_genai()` 规避为推测 | 独立 Claude：<br>**FIX → 已修**<br>（7 call 复跑 + 全表算术全一致） |
| **Langfuse Cloud**<br>([`RESULT`](langfuse-cloud/RESULT.md)) | LLM 可观测性平台 + 原生 SDK | US Hobby 免费（50k units/月）<br>服务端 `4.91.0`<br>`langfuse 5.2.0` | 1. 预置 265 模型开箱即计价（0 漏计）；**唯一**在 OTLP 上读懂 Anthropic SDK 私有 1h/混合 TTL 并准确计费（**1.000×**）的云平台；原生 `langfuse.openai` 全准（**1.000×**）。<br>2. 复现全部本地 OTel 缺陷：OpenLLMetry `reasoning_tokens` 使 OpenAI reasoning 重复计费 **1.700×**（无 `total` 时总量 **1.628×**）；OTel 分模态子计数把 Gemini `totalUsage` 放大到 **2.703×**（`inputUsage` **2.957×**，成本 1.00×）；双 span 计 **2.000×**，且原生 `@observe(as_type="generation")` 套普通 Anthropic 同计 **2.000×**。<br>3. v3 读接口已永久移除（`/traces` 与 `/observations` 返回 **HTTP 410**），须改用 `/api/public/v2/observations`。 | 云端行为全实测；与自托管 4.88 一致、避开 #5 与 Gemini 缺键碰巧 1.00× 为推测 | devin：<br>**FIX → 已修**<br>（7 场景复跑 + 35 行算术 0 误差） |
| **OpenRouter**<br>([`RESULT`](openrouter/RESULT.md)) | 托管 AI 路由网关（真实 provider） | `:free` 免费档（50 req/天，20 req/分，`$0`）<br>（服务端发布版本见 RESULT 的 `x-openrouter-release` 头） | 1. 24/24 已完成调用响应 `usage` 与 `/api/v1/generation` 的 `native_tokens_*` 100% 一致；不传 `stream_options` 仍自动返回完整 usage（无 #13）；Nvidia `:free` 标不支持隐式缓存仍命中 **63.9%**（复核 **76.6%**）。<br>2. 归一化 `tokens_*` 按 ~3.86–4.00 字符/token 近似，与 `native_tokens_*` 双向大幅偏离（prompt **0.219×–1.358×**，completion **0.250×–1.190×**）；中断流时客户端无 usage，服务端在 `native_tokens_*` 静默填归一化估算且无标记；复核发现 Baidu 截断时 `reasoning_tokens`（1203）> `completion_tokens`（1200）。<br>3. `/generation` 索引延迟 4–22 s、非流式全标 `streamed: true`；本机接 OpenLLMetry 剥 `author/` 前缀且丢流式 reasoning，OpenInference 错标 `openai`，两者均丢 `usage.cost`。 | 核心全实测；付费模型按估算计费、归一化机制与三套模型名破坏下游匹配为推测 | 独立 Claude：<br>**FIX → 已修**<br>（7 请求重跑 + 全量 raw 重算） |
| **Cloudflare AI Gateway**<br>([`RESULT`](cloudflare-aig/RESULT.md)) | 托管 AI 网关（真实 provider，上游 Workers AI） | Workers AI 免费 10,000 Neurons/天 + AI Gateway 免费核心功能 | 1. REST `/logs` 与响应 `usage` 及 `neurons × $0.011/1000` 精确一致（24/24，0 重复，相对误差 ≤ 2.14e-16），正确去重原生 `/ai/run` 逐 token SSE；但 GraphQL Analytics 曾间歇性漏掉 **2/24** 条 200 请求（`sampleInterval=1`，29 分钟未回填；复核新网关 10/10 未复现）。<br>2. 网关缓存（`cf-aig-cache-ttl`）非流式/流式均能命中并记 `$0`，但把 REST/GraphQL 所有 token（含 `cachedTokensIn`）归零，同时向客户端原样回放旧 `usage`（客户端插桩易重复计费）；复核发现改 `cf-aig-metadata` 且间隔 <1 s 会 MISS 计费。<br>3. Workers AI 与网关均无 reasoning 拆分字段；新网关强制 `authentication: true`（传 `false` 报 400 code 7001），旧 `/workers-ai/@cf/...` 路径报 401。 | 核心全实测；GraphQL 间歇漏记原因、客户端重复计费、2–3 分钟延迟（上界 ≤2.5 分实测）与缓存 MISS 归因为推测 | 独立 Claude：<br>**FIX → 已修**<br>（新网关 10 请求复跑并已删 + 全表算术一致） |

---

## 3. 跨服务规律（对照本地测试 #1–#37）

### 3.1 1 小时缓存写入（对照 README #8）与反向规范兼容分裂（对照 README #3、#24）

- **本地规律**：OTel 与 OpenInference 规范均无缓存 TTL 字段，仅 Langfuse 读 Anthropic SDK 私有 1h 属性（#8）；OpenObserve 与 Opik 认改名前的 `cache_creation` 却忽略 OTel 新规范 `cache_write`（#24，少算 16%）。
- **云端命中（1h TTL）**：
  - **OTLP 路径**：除 **Langfuse Cloud** 外，**LangSmith、Braintrust、Honeycomb、Datadog、Dash0、Arize AX、W&B Weave** 共 7 家全部忽略 1h TTL（按 5m 计为 **0.676×**，若同时不认 `cache_write` 则跌至 **0.567×**）。**New Relic** 原始 `Span` 保留了私有字段，但 `aim-otel` 丢弃且平台不算成本。
  - **原生 SDK 路径**：**W&B Weave**（存了拆分但价目表无 1h 档，**0.676×** / **0.725×**）、**Datadog `ddtrace` 流式**（流式丢 `usage.cache_creation`，**0.676×** / **0.725×**）、**New Relic APM**（连缓存总数一起丢，输入 **0.019×**）。
- **云端命中（反向规范兼容分裂）**：**Braintrust、Datadog、Dash0** 三家与本地 #24 一模一样——认 `cache_creation.input_tokens`，忽略 OTel 规范 `cache_write.input_tokens`（Anthropic SDK 原生 span 5m 写 **0.840×**）；**Arize AX** 更彻底，OTLP 上两者都不认（**0.840×**）。
- **做对了的**：
  - 1h TTL 准确（**1.000×**）：**Langfuse Cloud**（OTLP + Anthropic SDK 私有字段）、**Braintrust 原生 `wrap_anthropic`**（非流式与流式均准）、**LangSmith 原生 `wrap_anthropic`**（非流式与 `messages.stream()` 准）、**Datadog 原生 `ddtrace` 非流式**。
  - 同时认 `cache_write` 与 `cache_creation`：**LangSmith、Honeycomb、W&B Weave、Langfuse Cloud**。

### 3.2 重复 span（对照 README #1、#6、#20、#33、#36）

- **本地规律**：Anthropic SDK ≥1.14.0 默认自带 OTel tracing，叠加 OpenLLMetry/OpenLIT 或手写 span 会产出 2 份用量；除 MLflow 去重父子 span 外，其余后端均不去重。
- **云端命中**：**9/9 家 OTLP 云平台全部不去重**——**LangSmith、Braintrust、Honeycomb、Datadog、New Relic (`aim-otel`)、Dash0、Arize AX、W&B Weave、Langfuse Cloud** 在默认 OpenLLMetry 下全部双倍计数/计费（~2×；叠加缓存漏映射时 Arize AX 高达 **5.965×**；叠加 1h 少算时呈 1.135×–1.725× 互相掩盖）。**Braintrust** 实测连父子嵌套（OpenLIT）、兄弟节点和 `wrap_anthropic` + OTLP 混用都不去重；**Langfuse Cloud** 实测原生 `@observe(as_type="generation")` 套普通 `anthropic.Anthropic` 同样父子双计 **2.000×**。
- **做对了的**：单独使用原生 SDK 且不叠加全局 OTel 导出时均无重复（Braintrust、LangSmith、Datadog `ddtrace`、W&B Weave、New Relic APM、Langfuse 默认 `@observe()` span）；OTLP 侧设 `ANTHROPIC_OPEN_TELEMETRY=false` 或改用 OpenInference 可去重，但在 Langfuse Cloud 上会同时失去 SDK 私有 1h TTL 字段。

### 3.3 OpenInference 支持断层（对照 README #29、#36）

- **本地规律**：Laminar、Opik、OpenLIT Platform、Grafana Agent O11y 对 OpenInference 要么全丢，要么 `$0`。
- **云端呈现三档分化**：
  - **完全不计价 / 不可见**：**Honeycomb**（12/12 无成本字段）、**New Relic `aim-otel`**（0/9 条 AI Monitoring 汇总）。
  - **半残映射（最隐蔽，导致高估近 3 倍）**：**LangSmith、Dash0、W&B Weave** 都认 `llm.token_count.{prompt,completion}`，却忽略 `prompt_details.*` 和 `completion_details.*`。结果 Anthropic 缓存读统一多算 **2.979×**，OpenAI/Gemini 缓存读多算 **1.645×**，Anthropic 缓存写少算 **0.840×**（5m）/ **0.567×**（1h）。
  - **做对了的（一等支持）**：**Arize AX、Braintrust、Datadog、Langfuse Cloud**（完整映射缓存与 reasoning，除 1h TTL 缺口外均 **1.000×**）。但 **Arize AX** 反过来把 OTel `gen_ai.*` 的缓存/reasoning 子字段全丢了。

### 3.4 静默丢弃与截断（对照 README #10、#21–#23、#27–#28、#30、#34）

- **本地规律**：Collector/Tempo/Alloy/SigNoz 超限整批丢且无日志；Tempo 2,048 B 截坏 UTF-8 且超 5 MB 返回 200 后丢弃；MLflow autolog 丢流式。
- **云端命中**：
  - **HTTP 200 后静默丢弃**：**Honeycomb**（1.25 MB 多属性 span 与混合批中 1.25 MB span 200 后消失）；**Datadog**（缺 `DD-LLMObs-Enabled: true` 时 200 后 0 入库）；**W&B Weave**（发 `/agents/otel/v1/traces` 返回 200 但 `/calls/stream_query` 为 0）；**Cloudflare AI Gateway**（GraphQL 间歇漏掉 2/24 条 200 请求且 29 分钟未回填）。
  - **原生 SDK 静默丢数/崩**：**W&B Weave**（`google.genai` 后导入 0/3 漏抓；`anthropic.Messages.stream()` 归零；Gemini 漏计 thinking −69.95%）；**LangSmith**（`wrap_anthropic` 流式崩溃留 `$0` `pending` run；`wrap_gemini` 少算 28.42%）；**New Relic APM**（丢 98% Anthropic 缓存输入、丢 71% Gemini thinking）。
  - **字符串截断**：**Honeycomb** 65,535 B 截坏 JSON（UTF-8 推测字符中间截断）；**New Relic** 4,095 UTF-16 码元截坏非 `gen_ai.*` JSON；**Dash0** 128 KiB 截坏 JSON。
- **做对了的**：**New Relic** 每次属性截断/超数都写明确 `NrIntegrationError` 告警，并对 `gen_ai.*` 内容做合法 JSON 缩略；**Dash0** 与 **New Relic** 截断均保持 UTF-8 安全（无 `U+FFFD` 乱码）；常规 ~9 KB prompt 在 LangSmith、Arize AX、Dash0、New Relic 均未出现 Grafana Cloud 式静默丢弃 `gen_ai.input.messages` 键的情况。

### 3.5 静默估算（对照 README #13、#19、#31）

- **本地规律**：OpenAI 流式漏 `include_usage` 时无 usage（#13）；OpenLIT（#19）与 OpenObserve（#31）在无标记情况下静默估算并计费。
- **云端命中（4 家出现无标记静默估算）**：
  - **Arize AX**：服务端对无 usage 的 OpenAI 流式 span 静默填 `2176 in / 2 out`、计 `$0.00274` 进 `costByModel`，零估算标记。
  - **Datadog `ddtrace`**：默认自动注入 `include_usage=True`（好），但显式 `False` 时客户端静默估算且标 `cost_estimate_status:success`、忽略缓存（输入 **7.09×**，总成本 **0.742×**）。
  - **New Relic APM**：无 usage 流式在后端静默分词填进 `LlmChatCompletionMessage.token_count`（`1801+1 in / 2 out`），无估算标记。
  - **OpenRouter**：客户端中断流时，`/api/v1/generation` 悄悄把归一化字符估算填进 `native_tokens_*` 列，无估算标记。
- **做对了的**：**LangSmith、Braintrust、Honeycomb、Dash0、W&B Weave、Langfuse Cloud**，以及 **Datadog OTLP**（标 `skipped_tokens_missing`）和 **New Relic OTLP**，均诚实留空或记 `$0`，不编造账单。

### 3.6 网关 vs 可观测性平台（对照 README #32、#33）

- **网关优势（OpenRouter、Cloudflare AI Gateway）**：处在代理链路上，直接读上游响应，天然没有客户端重复 span 问题（REST 日志 0 重复），流式默认带 usage（避开 #13），正常完成调用的真实账本字段（OpenRouter `native_tokens_*`、Cloudflare REST `/logs`）100% 吻合响应 `usage`。
- **网关特有陷阱**：
  1. **缓存命中与客户端插桩打架**：Cloudflare AI Gateway 命中缓存记 `$0` 且把网关侧所有 token（含 `cachedTokensIn`）清零，但向客户端原样回放带原始 `usage` 的响应——客户端插桩若不认 `cf-aig-cache-status: HIT` 会重复计费。
  2. **多套口径与异步漏记**：OpenRouter 同时给归一化 `tokens_*`（偏差 **0.219×–1.358×**）与 `native_tokens_*`，中断流时用前者冒充后者；Cloudflare GraphQL 存在间歇漏记（2/24）。
  3. **网关 + 客户端 OTel 仍掉坑**：OpenRouter 接本机 OpenLLMetry 会剥 `author/` 前缀且丢流式 reasoning，接 OpenInference 错标 `openai`，两者均丢 `usage.cost`。
- **可观测性平台特有陷阱**：OTLP 路径受制于规范改名分裂、OpenInference 半残映射与双 span 叠加；原生 SDK 虽能绕开规范缺口拿到 1h TTL，但与上游 SDK 版本强耦合，易出崩溃、流式退化或导入顺序漏抓。
- **附注（OpenAI reasoning 重复计费，对照 README #14）**：云端**仅 Langfuse Cloud** 复现 **1.700×**；其余 8 家云平台（LangSmith、Braintrust、Honeycomb、Datadog、New Relic、Dash0、Arize AX、W&B Weave）全部避开 #14。

---

## 4. 新发现候选（拟写入 README，仅收复核确认项）

以下均经独立交叉验证（devin / 独立 Claude 子代理 / Honeycomb UI 逐条读回）**CONFIRMED**，且超出本地 #1–#37 范围：

- **C1（OpenInference 云端半残映射）**：LangSmith（`0.19.6`）、Dash0 与 W&B Weave 的 OTLP 接收端均解析 OpenInference 总 token，但全部忽略 `prompt_details.{cache_read,cache_write}` 与 `completion_details.reasoning`，导致 Anthropic 缓存读统一多算 **2.979×**（+197.9%）、OpenAI/Gemini 缓存读多算 **1.645×**（+64.5%）、Anthropic 5m/1h 缓存写少算 **0.840×** / **0.567×**。（复核：devin / 独立 Claude 均 CONFIRMED）
- **C2（Arize AX 丢弃 `gen_ai.*` 子字段 + 静默估算）**：Arize AX 的 `gen_ai.*` → OpenInference 映射器丢弃全部缓存与 reasoning 子字段（单 span 缓存读 **2.979×** / **1.645×**），叠加默认 Anthropic 双 span 最高放大至 **5.965×**（流式；`cache_read` **5.959×**）；同时服务端对无 usage 的 OpenAI 流式 span 静默估算并计费（`2176 in / 2 out`，`$0.00274` 进 `costByModel`），无任何估算标记。（复核：devin CONFIRMED）
- **C3（LangSmith `0.16.4` 原生包装器缺陷）**：`wrap_anthropic` 在 `anthropic 2.16.0` 上调 `messages.create(stream=True)` 直接抛 `TypeError`（缺 `json_bufs`）崩溃并遗留 `$0` `pending` run（`messages.stream()` 正常且 1h 精确）；`wrap_gemini`（BETA）不把 `thoughtsTokenCount` 计入 `output_tokens`，导致服务端截断可见输出、少算 **28.42%**（**0.716×**）。（复核：devin CONFIRMED）
- **C4（W&B Weave `0.54.1` 原生 SDK 三项漏计）**：原生 Gemini thinking 不对 `thoughts_tokens` 计费（**0.301×**，−69.95%）；`google.genai` 在 `weave.init()` 后导入因 `WeaveImportHook` 键名不匹配被静默漏抓（**0/3**）；`anthropic.Messages.stream()` 丢全部 usage、成本与输出（**0.000×**）。（复核：独立 Claude CONFIRMED）
- **C5（Datadog `ddtrace 4.17.2` 流式 1h 退化 + 静默估算回退）**：`ddtrace` 非流式 Anthropic 1h/混合缓存 **1.000×**，但流式丢 `usage.cache_creation` 退化回 5m 价（**0.676×** / **0.725×**）；对 OpenAI 流式显式设 `include_usage=False` 时在客户端静默估算且标 `cost_estimate_status:success`、忽略缓存（输入 **7.09×**，总成本 **0.742×**）。（复核：独立 Claude CONFIRMED）
- **C6（New Relic APM `14.3.0` 严重漏计 + `aim-otel` 反向兼容）**：Python APM Agent 只读 Anthropic 不含缓存的 `input_tokens`（输入少算 **97.9%–98.1%**，**0.019×–0.021×**），丢弃 Gemini `thoughts_token_count` 并覆写 `totalTokenCount`（输出 **0.289×**，总量 **0.373×**），无 usage 流式被后端静默分词填进 Message `token_count` 且无标记；`aim-otel` 桥认非规范 `reasoning_tokens` 却丢规范 `reasoning.output_tokens`，且忽略全部 OpenInference。（复核：devin CONFIRMED）
- **C7（反向规范兼容分裂蔓延至三家主流云平台 + Dash0 预置成本覆写）**：Braintrust、Datadog、Dash0 的 OTLP 均认改名前 `cache_creation.input_tokens`、忽略 OTel 规范 `cache_write.input_tokens`（Anthropic SDK 原生 span 5m 写 **0.840×**，1h **0.567×**）；此外 Dash0 不覆盖客户端预置的 `dash0.gen_ai.usage.cost` 并直接汇入 PromQL 总成本指标。（复核：devin / 独立 Claude 均 CONFIRMED）
- **C8（Honeycomb OTLP 超 1 MB 事件 200 后静默丢弃）**：Honeycomb OTLP/HTTP 对 1.25 MB 多属性 span 返回 `HTTP 200` 空响应体，约 25 分钟后 UI 读回仍为 **0** 条（混合批保留前后小 span，中间大 span 静默消失；非延迟到达为推测），与文档所称“返回错误码拒收”不符；字符串在 **65,535 B** 截断并截坏 70 KB JSON。（复核：总控 UI 读回 CONFIRMED）
- **C9（Langfuse Cloud `4.91.0` `@observe` 双计与 v3 接口 410）**：云端复现本地全部 OTel 缺陷（#1/#8/#14/#16）；原生 `langfuse 5.2.0` 下 `@observe(as_type="generation")` 套普通 `anthropic.Anthropic` 因默认导出 `gen_ai.*` 子 span 导致同 trace 双计 **2.000×**；v3 `/api/public/traces` 与 `/observations` 已永久返回 `HTTP 410`。（复核：devin CONFIRMED）
- **C10（OpenRouter 归一化偏差 + 中断流静默覆盖 `native_tokens_*`）**：`/api/v1/generation` 归一化 `tokens_*` 与真实 `native_tokens_*` 双向偏离 **0.219×–1.358×**（prompt）/ **0.250×–1.190×**（completion）；客户端中断流时客户端无 usage，服务端在 `native_tokens_*` 写入与归一化完全相同的数字且无估算标记（回退归一化启发式为推测）；截断时还实测出现 `reasoning_tokens`（1203）> `completion_tokens`（1200）；本机接 OpenLLMetry 剥 `author/` 前缀且丢流式 reasoning，OpenLLMetry 与 OpenInference 均丢 `usage.cost`。（复核：独立 Claude CONFIRMED）
- **C11（Cloudflare AI Gateway 缓存回放陷阱 + GraphQL 间歇漏记）**：网关缓存命中记 `$0` 但将 REST/GraphQL 全部 token（含 `cachedTokensIn`）归零，同时向客户端原样回放含原始 `usage` 的响应体（客户端插桩重复计费为推测）；GraphQL Analytics 在 `sampleInterval=1` 下曾间歇性漏记 **2/24** 条成功请求且 29 分钟未回填（新网关 10/10 未复现，属间歇现象）。（复核：独立 Claude CONFIRMED）

---

## 5. 未测服务与原因

| 服务 | 未测原因 |
|---|---|
| **Helicone 云** | 官网 US 与 EU 注册页均显示 `'Sign ups are disabled'`，无法注册免费账号。（注：Helicone 自托管源码栈已在本地横评 [`SUMMARY.md`](SUMMARY.md) 实测。） |
| **Portkey 云** | 注册页直接跳转到 Palo Alto Networks 企业演示预约表单，无自助免费注册入口。 |
| **Amazon Bedrock / Google Vertex AI** | 用户选择本次仅测免费部分，需要绑卡才能调用的真实付费云模型 API 跳过。 |

---

## 6. 用量与花费

所有服务全程花费合计 **$0.00**，全部落在免费档 / 免费试用额度极小比例内：

| 服务 | 免费档 / 试用上限 | 主测试用量（实测） | 复核用量（实测） | 实际花费 |
|---|---|---|---|---:|
| **LangSmith** | 5,000 traces/月 | 48 runs / 48 traces（0.96%） | +8 runs（合计 56 runs） | **$0** |
| **Braintrust** | 1 GB/月 | 78 traces / 118 rows（OTLP 属性 608,861 B，总计估算 <2 MB） | 2 轮共 26 traces / 44 rows（约 0.1 MB，首轮查询超时重发） | **$0** |
| **Honeycomb** | 20,000,000 events/月 | 31 spans / 29 次成功 POST（4.12 MiB，0.000155%；另 8 次鉴权诊断 0 event） | 0 spans（UI 只读查 31 条 trace） | **$0** |
| **Datadog** | 40,000 LLM spans/月（14 天试用） | 56 次调用，导出 62 spans，入库 61 LLM spans（0.153%） | 9 次调用，导出 10 spans，入库 9 LLM spans（0.02%） | **$0** |
| **New Relic** | 100 GB/月 | 入库 36 `Span` + 26 Summary + 67 Message + 12 Transaction + 40 `NrIntegrationError`（NRDB 估算 0.34 MiB；线上总计 ~2.7 MiB 含 1 次 413） | 入库 9 `Span` + 8 Summary + 21 Message + 3 Transaction（限额探针线上 2,131,968 B ≈ 2.03 MiB 含 2 次 413） | **$0** |
| **Dash0** | 14 天无限试用 | 65 spans / 65 traces（仅属性字节 ≈ 1.10 MB） | 17 spans（约 0.3 MB） | **$0** |
| **Arize AX** | 25,000 spans / 1 GB/月 | 28 spans（REST JSON 448.7 KiB，0.112% spans） | 8 spans | **$0** |
| **W&B Weave** | Pro 试用 1.5 GB/月（后降 Free 1 GB/月） | 42 stored calls（739,056 B = 0.739 MB）+ 3 spans 发 `/agents/otel/v1/traces`（估算 ~85 KB） | 7 stored calls | **$0** |
| **Langfuse Cloud** | 50,000 units/月 | 41 traces + 44 obs = 85 units（0.17%） | 9 traces + 10 obs = 19 units | **$0** |
| **OpenRouter** | `:free` 50 请求/天、20 请求/分 | 25 次 HTTP 200（50% 日额度；1 次 400 与上游 429 不扣额） | 7 次 HTTP 200（另早先一轮复核推断占 8 次，日计数至 40/50） | **$0.00** |
| **Cloudflare AI Gateway** | 10,000 Neurons/天 | 24 次请求（14 MISS + 2 HIT + 3 个 401 + 5 个 403），**92.2972 Neurons**（0.92% 日额度，等值 `$0.001015` 免费覆盖） | 10 次请求（8 MISS + 1 HIT + 1 个 401），**2.6583 Neurons** | **$0.00** |

---

## 7. 测试局限

1. **未做大规模载荷压力测试**：为严守免费额度，9 家云平台除 Honeycomb（测至 1.25 MB）、New Relic（测至 1.05 MB raw / 5 MB gzip）和 Dash0（测至 128 KiB 字符串）外，均跳过 `PROTOCOL.md` 第 4 节的 8 MiB 单 span 与 10×250 KiB 批量丢弃测试。
2. **以本机 mock 与 API 读回为主**：9 家平台均打向本机确定性 mock（小 prompt <200k token，未覆盖 >200k 长上下文阶梯价、多模态 token、服务端工具调用）；除 Honeycomb 通过 UI 逐条读回外，其余 8 家以程序化查询 API 为准，未逐一核对网页图表渲染。
3. **真实 provider 仅限免费档**：OpenRouter 未调用任何付费模型（无法实测非零 `cost`、BYOK 费用与显式缓存写费率，且 Google AI Studio 免费档触发上游 429，`/api/v1/activity` 需管理 key 报 403）；Cloudflare AI Gateway 仅测 Workers AI 上游（未测 OpenAI/Anthropic/Gemini BYOK，且 Gemma 4 共享前缀未触发上游隐式缓存）。
4. **单次调用为主，未覆盖复杂框架**：重点测了单次调用下的 OpenLLMetry、OpenInference 与各家原生 SDK；未在云端重跑 LangChain/LangGraph 多步调用树、多线程上下文传播或大多数服务的早停流（仅 OpenRouter 实测中断流）与 OpenLIT 覆盖环境（仅 Braintrust 实测 OpenLIT，Dash0 与 Honeycomb 用合成探针模拟）。
5. **时间与版本快照**：云端后端实现与内置价目表随时可能变动（例如 Datadog 当天已将 `gemini-2.5-pro` 调为 `$0.75/$3.75`）；全部结论仅代表 **2026-12-01** 当天的线上版本与对应客户端包版本。
6. **复核分工与抽样边界**：devin 复核 6 家后周额度用尽，剩余 4 家由独立 Claude 子代理按同样规则复核，Honeycomb 因无查询 API 由总控 UI 读回；复核以抽样重跑关键场景 + 全量真值算术核对为主，未重跑全部矩阵行。
