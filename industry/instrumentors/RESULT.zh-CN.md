[English](RESULT.md) | 中文

# 第三方插桩层实测报告：Pydantic Logfire & Traceloop SDK（OpenLLMetry 完整装法）

> 测试日期：2026-12-01  
> 测试协议：[`industry/PROTOCOL.md`](../PROTOCOL.md)（第 1、2、3 条场景 + 流生命周期与 OTLP 线缆导出验证）  
> 结论标注约定：每条结论均标明 **实测（measured）** 或 **推断（inferred）**。未调用任何真实云端 API、未注册账号、未拉取或启动任何 Docker 容器。  
> **修订说明**：2026-12-01 已按 `industry/REVIEW-wave1.md` 第 5 节审核意见修订 `gen_ai.headers` 归因、线程池修复推断标注、strict 倍数与真实后端倍数的对照说明，以及 Logfire Gemini 失效为 README #15 传导的定性。

---

## 1. 测试对象、版本与运行方式

### 1.1 实测包版本（`uv run --no-project` 隔离环境，2026-12-01 解析最新版）

| 组件 | 包与精确版本 | 关键依赖 / SDK 版本 |
|---|---|---|
| **Pydantic Logfire** | `logfire==6.1.0`（核心 `logfire-sdk==6.1.0`） | `anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`、`opentelemetry-api==1.45.2`、`opentelemetry-sdk==1.45.2` |
| **Logfire Gemini 扩展** | `logfire[google-genai]==6.1.0` | 拉入 `opentelemetry-instrumentation-google-genai==1.3b0`、`opentelemetry-util-genai==1.3b0`；对照降级环境：`google-genai==2.34.0` |
| **Logfire 客户端计价扩展** | `genai-prices==0.2.5`（可选包，默认未随 `logfire` 安装） | 装上后由 Logfire 在客户端写出 `operation.cost` |
| **Traceloop SDK** | `traceloop-sdk==0.63.1` | 自动拉入 30+ 个插桩包，含 `opentelemetry-instrumentation-anthropic==0.63.1`、`opentelemetry-instrumentation-openai==0.63.1`、`opentelemetry-instrumentation-google-generativeai==0.63.1`、`opentelemetry-instrumentation-vertexai==0.63.1`、`requests`、`urllib3`、`threading` 等；SDK 为最新版 `anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`（不降级 SDK） |

### 1.2 配置与运行方式

- **Mock 服务器**（复用仓库根目录 `mock_anthropic.py`、`mock_openai.py`、`mock_gemini.py`，未改动原文件）：绑定宿主机独占端口 `41501`（Anthropic）、`41502`（OpenAI）、`41503`（Gemini），补充验证用 `41504`–`41506` 及本地 OTLP/HTTP 接收端口 `41518`（均在 `41500–41599` 内）。
- **Pydantic Logfire 初始化**：
  ```python
  exporter = InMemorySpanExporter()
  logfire.configure(
      send_to_logfire=False,
      console=False,
      metrics=False,
      additional_span_processors=[SimpleSpanProcessor(exporter)],
  )
  # 按 provider 分别调用：
  logfire.instrument_anthropic()  # 默认 suppress_other_instrumentation=False, version=2
  logfire.instrument_openai()     # 默认 version=2
  logfire.instrument_google_genai()
  ```
  同时设置对照组：`suppress_other_instrumentation=True`、`ANTHROPIC_OPEN_TELEMETRY=false`、`version=1`、`+ genai-prices`。
- **Traceloop SDK 初始化**：
  ```python
  exporter = InMemorySpanExporter()
  Traceloop.init(
      app_name="tracecheck-traceloop",
      exporter=exporter,
      disable_batch=True,
      telemetry_enabled=False,
  )
  ```
  同时设置对照组：`ANTHROPIC_OPEN_TELEMETRY=false`、单装 `opentelemetry-instrumentation-anthropic` 逐字段比对，以及不带 `api_key` 直连本地 OTLP/HTTP 端点 `api_endpoint="http://127.0.0.1:41518"` 验证线缆导出。
- **成本判定基准**（与仓库 `strict_cost.py` / `backend_openai.py` 一致）：
  - **严格 OTel 规范解析器（`strict_otel_cost`）**：只读取 OTel GenAI 标准字段（`gen_ai.usage.input_tokens`、`output_tokens`、`cache_read.input_tokens`、`cache_write.input_tokens`），忽略所有非规范字段（`cache_creation.*`、`reasoning_tokens`、`gen_ai.usage.raw`、`anthropic.*`）；按 trace 内全部带 usage span 求和。
  - **单价**：Claude Sonnet 4.5（`run_case.py` 使用的模型；输入 $3/M，5m 缓存写 $3.75/M，1h 缓存写 $6/M，缓存读 $0.30/M，输出 $15/M — 注：缓存倍率 1.25×/2×/0.1× 与输出倍率 5× 同 Sonnet 5.5 $2/$10 完全一致，所有成本倍数比值完全相同）；`gpt-5` 与 `gemini-2.5-pro`（输入 $1.25/M，缓存读 $0.125/M，输出 $10/M）。
  - 同时记录 Logfire 在安装可选包 `genai-prices==0.2.5` 后自行计算的 `operation.cost` 属性值。

### 1.3 可复现脚本（均在 `industry/instrumentors/` 下）

- `run_tests.py` + `worker.py`：主测试编排与隔离环境执行器（输出 `raw_results.json`）。
- `analyze.py`：逐 span 字段、规范符合度与严格成本比对（输出 `analysis.txt`）。
- `followup_checks.py`：Logfire 流式双 span 详情、外层 `app.request` 父子关系、`Traceloop.init()` vs 单装 instrumentor 逐属性 diff、本地 OTLP/HTTP（`41518`）线缆导出验证（输出 `followup_results.json`）。
- `test_logfire_prices.py`：Logfire + `genai-prices` 客户端 `operation.cost` 实测（输出 `logfire_genai_prices.json`）。

---

## 2. 场景 × 插桩总表

### 2.1 PROTOCOL 第 1 条：Anthropic（`anthropic==2.15.0`，`claude-sonnet-4-5`）

> 说明：带 `*` 标注的为 PROTOCOL 第 1 条必测最小集合，其余为扩展覆盖。`spans` 记为「总 span 数 / 带 usage 的 span 数（trace 数）」。
> **重要说明：`strict` 倍数不等于真实后端倍数。** 表中 `strict` 成本假设假想消费方只认 OTel 规范字段（不认 `cache_creation.input_tokens`），因此把默认双 span 的 `create/cache_write` 算成 `1.840×`。在真实后端中（**推断**，结合主 README #1/#20 与 wave 1 MLflow 实测）：Phoenix 与 Langfuse 兼容 `cache_creation` 且不对父子/兄弟去重，Logfire 默认和 Traceloop 默认均为 **2.00×**；而在 MLflow 里，Logfire 默认的**父子**重复会在 trace 级被去重为 **1.00×**，Traceloop 默认的**双根/兄弟**重复则仍为 **2.00×**。重复 span 是否被重复计费取决于下游后端。

| 场景 | 真值（in / c_read / c_write / out / reason；真值成本） | Logfire 默认（`suppress=False`） | Logfire（`suppress=True` 或 `ANTHROPIC_OPEN_TELEMETRY=false`） | Traceloop SDK 默认（`Traceloop.init`） | Traceloop SDK（`ANTHROPIC_OPEN_TELEMETRY=false`） |
|---|---|---|---|---|---|
| **`create/cache_write`** * | 1937 / 0 / 1900 / 111 / —<br>`$0.008901` | ❌ **2/2 spans (1 trace)**（父子重复）<br>SDK: 全对；LF: `cache_creation=1900` 缺 `cache_write`<br>strict: `$0.016377` (**1.840×**) | ⚠️ **1/1 span (1 trace)**<br>`in=1937, out=111, cache_creation=1900`（非规范键，缺 `cache_write`）<br>strict: `$0.007476` (**0.840×**)；`operation.cost`（需 `genai-prices`）: ✅ `$0.008901` | ❌ **2/2 spans (2 traces)**（双根重复）<br>SDK: 全对；TL: `cache_creation=1900` 缺 `cache_write`<br>strict: `$0.016377` (**1.840×**) | ⚠️ **1/1 span (1 trace)**<br>`in=1937, out=111, cache_creation=1900`（缺 `cache_write`）<br>strict: `$0.007476` (**0.840×**) |
| **`create/cache_read`** * | 1954 / 1900 / 13 / 123 / —<br>`$0.002587` | ❌ **2/2 spans (1 trace)**（父子重复）<br>LF 缺 `cache_write`（写 `cache_creation=13`）<br>strict: `$0.005164` (**1.996×**) | ⚠️ **1/1 span (1 trace)**<br>`in=1954, c_read=1900, out=123, cache_creation=13`（缺 `cache_write`）<br>strict: `$0.002577` (**0.996×**)；`operation.cost`: ✅ `$0.002587` | ❌ **2/2 spans (2 traces)**（双根重复）<br>TL 缺 `cache_write`（写 `cache_creation=13`）<br>strict: `$0.005164` (**1.996×**) | ⚠️ **1/1 span (1 trace)**<br>`in=1954, c_read=1900, out=123, cache_creation=13`（缺 `cache_write`）<br>strict: `$0.002577` (**0.996×**) |
| **`create_stream/cumulative`** * | 1954 / 1900 / 13 / 123 / —<br>`$0.002587` | ❌ **3/2 spans (2 traces)**（2 个 LF span + 1 个 SDK span）<br>LF 输出 **123 ✅**（无 +1），缺 `cache_write`<br>strict: `$0.005164` (**1.996×**) | ⚠️ **2/1 spans (2 traces)**（请求 span 无 usage + 流 span 有 usage；2 份 prompt）<br>输出 **123 ✅**，缺 `cache_write`<br>strict: `$0.002577` (**0.996×**)；`operation.cost`: ✅ `$0.002587` | ❌ **2/2 spans (2 traces)**（双根重复）<br>TL 输出 **124 ❌ (+1)**，缺 `cache_write`<br>strict: `$0.005179` (**2.002×**) | ❌ **1/1 span (1 trace)**<br>输出 **124 ❌ (+1)**，缺 `cache_write`<br>strict: `$0.002592` (**1.002×**) |
| **`create/thinking`** * | 29 / 0 / 0 / 800 / **650**<br>`$0.012087` | ❌ **2/2 spans (1 trace)**（父子重复）<br>SDK 有 `reasoning=650`；LF **缺 `reasoning.output_tokens`**（仅在 `raw` 中）<br>strict: `$0.024174` (**2.000×**) | ⚠️ **1/1 span (1 trace)**<br>`in=29, out=800`，**缺 `gen_ai.usage.reasoning.output_tokens`**（仅在 `gen_ai.usage.raw`）<br>strict: `$0.012087` (1.000×)；`operation.cost`: ✅ `$0.012087` | ❌ **2/2 spans (2 traces)**（双根重复）<br>SDK 有 `reasoning=650`；TL **无任何 reasoning 字段**<br>strict: `$0.024174` (**2.000×**) | ❌ **1/1 span (1 trace)**<br>`in=29, out=800`，**不记 reasoning**<br>strict: `$0.012087` (1.000×) |
| **`create/cache_write_1h`** * | 1937 / 0 / 1900 (1h) / 111 / —<br>`$0.013176` | ❌ **2/2 spans (1 trace)**（父子重复）<br>SDK 有 `anthropic.*1h=1900`；LF 缺 `cache_write`（1h 明细仅在 `raw`）<br>strict: `$0.016377` (**1.243×**) | ⚠️ **1/1 span (1 trace)**<br>缺 `cache_write`（写 `cache_creation=1900`）；1h 明细仅在 `raw`<br>strict: `$0.007476` (**0.567×**)；`operation.cost`（需 `genai-prices`）: ✅ **`$0.013176` (1.000×)** | ❌ **2/2 spans (2 traces)**（双根重复）<br>SDK 有 `anthropic.*1h=1900`；TL 丢失 1h 明细且缺 `cache_write`<br>strict: `$0.016377` (**1.243×**) | ❌ **1/1 span (1 trace)**<br>写 `cache_creation=1900`，**丢失 1h TTL 信息**<br>strict: `$0.007476` (**0.567×**) |
| `create_stream/output_only`、`stream_helper/*` | 1954 / 1900 / 13 / 123 / —<br>`$0.002587` | 同 `create_stream/cumulative`（3/2 spans, 1.996×） | 同 `create_stream/cumulative`（2/1 spans, 输出 123 ✅） | 同 `create_stream/cumulative`（2/2 spans, 输出 124 ❌, 2.002×） | 同 `create_stream/cumulative`（1/1 span, 输出 124 ❌） |
| `create_stream/thinking`、`stream_helper/thinking` | 29 / 0 / 0 / 800 / **650**<br>`$0.012087` | ❌ 3/2 spans (2 traces)，LF 输出 **800 ✅** 但缺 `reasoning`（2.000×） | ⚠️ 2/1 spans (2 traces)，输出 **800 ✅**，缺 `reasoning`（仅在 `raw`）；`operation.cost` ✅ `$0.012087` | ❌ 2/2 spans (2 traces)，TL 输出 **801 ❌ (+1)** 且不记 `reasoning`（2.001×） | ❌ 1/1 span，输出 **801 ❌ (+1)**，不记 `reasoning` |
| `create/cache_write_mixed` (400 5m + 1500 1h) | 1937 / 0 / 1900 / 111 / —<br>`$0.012276` | ❌ 2/2 spans (1 trace)，strict `$0.016377` (**1.334×**) | ⚠️ 1/1 span，strict `$0.007476` (**0.609×**)；`operation.cost`（需 `genai-prices`）: ✅ **`$0.012276` (1.000×)** | ❌ 2/2 spans (2 traces)，strict `$0.016377` (**1.334×**) | ❌ 1/1 span，丢失 TTL 分档，strict `$0.007476` (**0.609×**) |
| `create_stream/cache_write_1h` | 1937 / 0 / 1900 (1h) / 111 / —<br>`$0.013176` | ❌ 3/2 spans (2 traces)，LF 输出 111 ✅，strict 1.243× | ⚠️ 2/1 spans (2 traces)，strict 0.567×；`operation.cost`: ✅ **`$0.013176` (1.000×)** | ❌ 2/2 spans (2 traces)，TL 输出 **112 ❌ (+1)**，strict 1.244× | ❌ 1/1 span，输出 **112 ❌ (+1)**，丢失 TTL，strict 0.569× |

---

### 2.2 PROTOCOL 第 2 条：OpenAI（`openai==3.61.0`，`gpt-5`）

| 场景 | 真值（in / c_read / out / reason；真值成本） | Logfire（`instrument_openai()`, `version=2`） | Traceloop SDK（`Traceloop.init()`） |
|---|---|---|---|
| **`chat/cached`** * | 2006 / 1920 / 300 / 0<br>`$0.003348` | ✅ **1/1 span (1 trace)**，字段与数值完全符合 OTel 规范<br>strict: `$0.003348` (1.000×)；`operation.cost`（`genai-prices`）: ✅ `$0.0033475` | ✅ **1/1 span (1 trace)**，字段与数值符合规范（额外带 `total_tokens=2306`、`reasoning_tokens=0`）<br>strict: `$0.003348` (1.000×) |
| **`chat/reasoning`** * | 120 / 0 / 900 / **640**<br>`$0.009150` | ⚠️ **1/1 span (1 trace)**，`in=120, out=900` 对，**缺 `gen_ai.usage.reasoning.output_tokens`**（640 仅在 `gen_ai.usage.raw`）<br>strict: `$0.009150` (1.000×)；`operation.cost`: ✅ `$0.00915` | ❌ **1/1 span (1 trace)**，写非规范名 **`gen_ai.usage.reasoning_tokens=640`**（缺标准 `reasoning.output_tokens`，在 Langfuse 触发 1.7× 重复计费，见原 README #14）<br>strict: `$0.009150` (1.000×) |
| **`chat_stream_no_usage/cached`** * | API 不返回 usage（`$0`） | ⚠️ **2/0 spans (2 traces)**，不造假不估算（无 `gen_ai.usage.*`），但拆出 2 个空 LLM span | ✅ **1/0 span (1 trace)**，不造假不估算（无 `gen_ai.usage.*`） |
| `chat_stream_usage/cached`、`async_chat_stream_usage/cached` | 2006 / 1920 / 300 / 0<br>`$0.003348` | ⚠️ **2/1 spans (2 traces)**（无外层 span 时拆成 2 条 trace；prompt 存 2 份）；流 span 指标全对，strict 1.000×；`operation.cost` ✅ `$0.0033475` | ✅ **1/1 span (1 trace)**，全对（附 5 条 chunk event），strict 1.000× |
| `chat_stream_usage/reasoning` | 120 / 0 / 900 / **640**<br>`$0.009150` | ⚠️ **2/1 spans (2 traces)**，`in=120, out=900` 对，**缺 `reasoning.output_tokens`**（仅在 `raw`） | ❌ **1/1 span (1 trace)**，**完全不记 reasoning**（连非规范 `reasoning_tokens` 都没有；同 openllmetry#4660） |
| `responses/cached` | 2006 / 1920 / 300 / 0<br>`$0.003348` | ✅ **1/1 span (1 trace)**，全对（注：docstring 未写 Responses API，实测完整支持）；`operation.cost` ✅ `$0.0033475` | ✅ **1/1 span (1 trace)**，全对，strict 1.000× |
| `responses/reasoning` | 120 / 0 / 900 / **640**<br>`$0.009150` | ⚠️ **1/1 span (1 trace)**，**缺 `reasoning.output_tokens`**（仅在 `raw`）；`operation.cost` ✅ `$0.00915` | ❌ **1/1 span (1 trace)**，写非规范 **`gen_ai.usage.reasoning_tokens=640`** |
| `responses_stream/cached` | 2006 / 1920 / 300 / 0<br>`$0.003348` | ⚠️ **2/1 spans (2 traces)**，流 span 指标全对，strict 1.000×；`operation.cost` ✅ `$0.0033475` | ✅ **1/1 span (1 trace)**，全对，strict 1.000× |
| `responses_stream/reasoning` | 120 / 0 / 900 / **640**<br>`$0.009150` | ⚠️ **2/1 spans (2 traces)**，**缺 `reasoning.output_tokens`**（仅在 `raw`）；`operation.cost` ✅ `$0.00915` | ❌ **1/1 span (1 trace)**，写非规范 **`gen_ai.usage.reasoning_tokens=640`** |
| `async_chat/cached` | 2006 / 1920 / 300 / 0<br>`$0.003348` | ✅ **1/1 span (1 trace)**，全对 | ✅ **1/1 span (1 trace)**，全对 |

---

### 2.3 PROTOCOL 第 3 条：Gemini（`google-genai==3.6.1` 及 `2.34.0` 对照，`gemini-2.5-pro`）

| 场景 | 真值（in / c_read / out / reason；真值成本） | Logfire（`logfire[google-genai]` + `google-genai 3.6.1`） | Logfire（`logfire[google-genai]` + `google-genai==2.34.0`） | Traceloop SDK（`Traceloop.init()` + `google-genai 3.6.1`） |
|---|---|---|---|---|
| **`generate/thinking`** * | 120 / 0 / **900** (260+640) / **640**<br>`$0.009150` | ❌ **0/0 spans**（彻底失效，报错见发现 #5）<br>strict: `$0` (**0.000×**) | ✅ **1/1 span (1 trace)**，所有规范字段全对（含 `output=900, reasoning.output_tokens=640`；额外带 `text.input_tokens=120` 模态子计数）<br>strict: `$0.009150` (1.000×) | ⚠️ **1/1 span (1 trace)**，`in=120, out=900` 正确合并；但 reasoning 写非规范名 **`gen_ai.usage.reasoning_tokens=640`**（缺标准 `reasoning.output_tokens`）<br>strict: `$0.009150` (1.000×) |
| `generate/cached` | 2006 / 1920 / 300 / 0<br>`$0.003348` | ❌ **0/0 spans** | ✅ **1/1 span**，全对（额外带 `text.input_tokens=2006, text.cache_read.input_tokens=1920`） | ✅ **1/1 span**，全对（`in=2006, c_read=1920, out=300`） |
| `stream/cached` | 2006 / 1920 / 300 / 0<br>`$0.003348` | ❌ **0/0 spans** | ✅ **1/1 span**，全对（流式不叠加） | ✅ **1/1 span**，全对（流式不叠加） |
| `stream/thinking`、`async_generate/thinking`、`async_stream/thinking` | 120 / 0 / **900** / **640**<br>`$0.009150` | ❌ **0/0 spans** | ✅ **1/1 span**，全对 | ⚠️ **1/1 span**，`out=900` 对，reasoning 写非规范 **`gen_ai.usage.reasoning_tokens=640`** |

---

### 2.4 扩展验证：Anthropic 流中途退出 / 断网（关闭 SDK 原生 span 以便单看插桩自身行为）

| 场景（均包在 `app.request.0` 外层 span 下，`cache_read`） | Logfire（`ANTHROPIC_OPEN_TELEMETRY=false`） | Traceloop SDK（`ANTHROPIC_OPEN_TELEMETRY=false`） |
|---|---|---|
| `stream_break/create_stream`（同步直接 `break`） | ✅ **导出完整**（`streaming response` span `UNSET`，保留 `in=1954, c_read=1900, cache_creation=13, out=1`） | ❌ **span 彻底消失**（仅剩 `app.request.0`） |
| `stream_break/stream_helper`（`messages.stream()` + `break`） | ✅ **导出完整**（同上，`UNSET`） | ❌ **span 彻底消失** |
| `stream_break/async_stream`（异步直接 `break`） | ✅ **导出完整**（同上，`UNSET`，无错误误报） | ❌ **span 彻底消失** |
| `stream_break/create_stream_with`（`with` + `break`） | ✅ **导出完整**（同上，`UNSET`） | ❌ **span 彻底消失** |
| `stream_break/async_stream_with`（`async with` + `break`） | ✅ **导出完整**（同上，`UNSET`） | ❌ **span 彻底消失** |
| `stream_fail/create_stream`（同步中途断网） | ✅ **导出完整**（`status=ERROR` + `exception` event，保留已收到的 `in=1954, c_read=1900, cache_creation=13`） | ❌ **span 彻底消失** |
| `stream_fail/async_stream`（异步中途断网） | ✅ **导出完整**（`status=ERROR` + `exception` event，保留 `in=1954, c_read=1900, cache_creation=13`） | ⚠️ 产生 `ERROR` span，但 **所有 `gen_ai.usage.*` 丢失**（连已收到的 1954 输入 token 也归零） |

---

## 3. 详细发现（Findings）

### 发现 1：Logfire 默认配置下与 Anthropic SDK 原生 span 重复，但开启 `suppress_other_instrumentation=True` 可消除 **[实测]**
- **现象**：`anthropic==2.15.0` 默认开启内置 OTel tracing（scope `com.anthropic.sdk.python`）。调用默认 `logfire.instrument_anthropic()`（默认 `suppress_other_instrumentation=False`）时：
  - **非流式**：每次调用在**同一条 trace** 内产生 **2 个父子关系的带 usage span**：父 span `Message with {request_data[model]!r}`（`logfire.anthropic`），子 span `anthropic.messages.create`（`com.anthropic.sdk.python`）。按 trace 求和的严格 OTel 成本达 **1.840×–2.000×**（对比原 README #20，Phoenix 与 Langfuse 均不对父子 usage 去重，直接翻倍）。
  - **流式**：每次调用产生 **3 个 span**（无外层 span 时跨 **2 条 trace**）：Trace 1 含 `Message with ...`（无 usage）→ 子 span `anthropic.messages.create`（有 usage）；Trace 2 含独立根 span `streaming response from ...`（有 usage）。有外层 `app.request` span 时三者在同一条 trace 下，其中 2 个带 usage、1 个无 usage。
- **规避实测有效**：传入 `logfire.instrument_anthropic(suppress_other_instrumentation=True)` 后，Logfire 通过 OTel `suppress_instrumentation` 上下文键**完全抑制了** `com.anthropic.sdk.python` 原生 span（非流式降至 1 个 span，流式降至 2 个 span 且仅 1 个带 usage），效果等同于设置 `ANTHROPIC_OPEN_TELEMETRY=false`。
- **两难权衡**：抑制 SDK 原生 span 后，唯一携带标准 `gen_ai.usage.cache_write.input_tokens`、`gen_ai.usage.reasoning.output_tokens` 与 `anthropic.usage.cache_creation.ephemeral_{5m,1h}_input_tokens` 的数据源也随之消失（不过 Logfire 仍将完整原始 usage JSON 存在 `gen_ai.usage.raw` 中）。

### 发现 2：Logfire 的 OTel GenAI 规范字段名有两处缺失/偏差，但保留了 `gen_ai.usage.raw` **[实测]**
- **缓存写入字段名不规范（Anthropic）**：Logfire 源码（`logfire._internal.integrations.llm_providers.semconv.py:76`）硬编码 `CACHE_CREATION_INPUT_TOKENS = 'gen_ai.usage.cache_creation.input_tokens'`，未输出 OTel GenAI 规范的 `gen_ai.usage.cache_write.input_tokens`（与 OpenLLMetry 发现 #3 同款偏差）。严格 OTel 解析器单 span 成本：`create/cache_write` 为 **0.840×**，`create/cache_write_1h` 为 **0.567×**，`create/cache_write_mixed` 为 **0.609×**。
- **Anthropic 与 OpenAI 均不输出 `gen_ai.usage.reasoning.output_tokens`**：实测 Anthropic `thinking`（650）和 OpenAI `chat/reasoning`、`chat_stream_usage/reasoning`、`responses/reasoning`、`responses_stream/reasoning`（640）全部缺失标准 reasoning 属性；源码 `semconv.py` 与 `usage.py` 中根本没有定义或提取 reasoning token 字段。
- **非规范兜底字段 `gen_ai.usage.raw`**：Logfire 在每个带 usage 的 span 上把原始 provider `usage` 对象序列化为 JSON 写入 `gen_ai.usage.raw`，因此 `thinking_tokens: 650`、`reasoning_tokens: 640`、`ephemeral_1h_input_tokens: 1900` 并未丢失。**推断（inferred）**：Logfire 自家后端可通过解析 `gen_ai.usage.raw` 展示这些明细，但任何只读标准 OTel GenAI 字段的第三方后端或严格解析器均无法读取。
- **`version=1` vs `version=2`（默认）**：实测传入 `version=1` 仍输出完全相同的 `gen_ai.usage.*` 属性（包括上述两处偏差），仅额外附带完整的 `request_data` / `response_data` JSON 属性。

### 发现 3：Logfire 选装 `genai-prices` 后，客户端 `operation.cost` 精确到 1 小时缓存分档（1.000×）**[实测]**
- 源码检查（`logfire._internal.integrations.llm_providers.usage.py:107-135`）发现 Logfire 内置了基于可选包 `genai-prices` 的客户端计价逻辑，直接把 `response.model_dump()` 交给 `genai-prices` 算钱并写入非标准属性 `operation.cost`；未安装 `genai-prices` 时静默跳过（无任何报错或属性）。
- 补装 `genai-prices==0.2.5` 后实测：
  - Anthropic 全部 12 个场景（含 `create/cache_write_1h = $0.013176`、`create/cache_write_mixed = $0.012276`、`create_stream/cache_write_1h = $0.013176`、全部流式与 thinking 场景）`operation.cost` **全部 1.000× 精确命中真值**（内置费率含 `$3.75/M` 5m 写缓存与 `$6/M` 1h 写缓存）。
  - OpenAI 全部 10 个有 usage 场景（Chat + Responses、非流式 + 流式 + 异步、cached + reasoning）`operation.cost` **全部 1.000× 精确命中真值**（`$0.0033475`、`$0.00915`）。
  - 注意：`operation.cost` 并非 OTel GenAI 规范字段，且第三方后端通常按 `gen_ai.usage.*` 自行计价而非直接采信 `operation.cost`。

### 发现 4：Logfire 流式调用设计（优缺点并存：无 +1 错算、不丢中断流，但拆成 2 个 span 且双倍存储 prompt）**[实测]**
- **显著优于 OpenLLMetry 的两点**：
  1. **无流式 +1 错算**：Anthropic 6 个流式场景（`create_stream` / `stream_helper` × `output_only` / `cumulative` / `thinking` / `cache_write_1h`）输出 token 全部精准（123 / 800 / 111）。
  2. **流中途退出 / 断网 7/7 全部正常收口**：用户 `break`（含异步直接 `break`）全部记录为 `UNSET`，断网记录为 `ERROR` + `exception` event，且均保留了 `message_start` 已收到的 1954 输入与缓存 token（`output_tokens` 停留在占位值 `1`，因尚未收到 `message_delta`）。
- **结构性缺点（Anthropic 与 OpenAI 均存在）**：
  1. 每次流式调用都会产生 **2 个**带 `gen_ai.operation.name="chat"`、`gen_ai.request.model` 的 Logfire span（第一个 `Message with ...` / `Chat Completion with ...` / `Responses API with ...` 在返回流迭代器时立即结束且无 usage；第二个 `streaming response from ...` 在流消费完时产生并带 usage）。无外层 span 时两者分属 **2 条不同 trace**（如 `01a23030afe78aa0...` 与 `01a23030afe957ae...`）。
  2. **2× prompt 存储放大**：两个 span **都完整写入了** `gen_ai.input.messages`（Anthropic 还两份都写 `gen_ai.system_instructions`），单次流式调用仅 span 属性字节数就翻倍（如 `9275 + 9918 = 19193 B` vs 非流式 `9797 B`）。在 OTLP/gRPC 4 MiB 上限下（参考原 README #10/#22），流式调用会比非流式更快撞墙。

### 发现 5：Logfire 的 Gemini 插桩在最新 `google-genai 3.6.1` 上完全失效（0 span）**[实测；README #15 传导到 Logfire，非 Logfire 独立新缺陷]**
- `logfire[google-genai]` + `logfire.instrument_google_genai()` 底层直接委托给 OTel 官方 `opentelemetry-instrumentation-google-genai==1.3b0`（与主 README #15 同一根因，属于上游 OTel contrib 版本上限传导到 Logfire）。
- 在 `google-genai 3.6.1` 上运行全部 6 个 Gemini 场景均为 **0 个 span**，stderr 精确告警：
  ```text
  GoogleGenAiSdkInstrumentor only instruments "google-genai>=1.32.0,<3", but currently installed version ("google-genai 3.6.1") falls outside of that range, so nothing can be instrumented.
  ```
- 降级到 `google-genai==2.34.0` 后 6/6 场景完全正常，所有 OTel GenAI 规范字段（含 `gen_ai.usage.output_tokens=900`、`gen_ai.usage.reasoning.output_tokens=640`）全部 100% 符合规范；但同样继承了原 README #16 的按模态子计数（`gen_ai.usage.text.input_tokens`、`gen_ai.usage.text.cache_read.input_tokens`），发往 Langfuse 时会导致 total 虚高。

### 发现 6：`Traceloop.init()`（OpenLLMetry 完整装法）在核心 token 与重复计数问题上与单装 instrumentor 完全一致 **[实测]**
- **逐属性实测比对**（`followup_checks.py`）：在相同外层 `app.request` span 下，`Traceloop.init(exporter=..., disable_batch=True)` 与单装 `opentelemetry-instrumentation-anthropic==0.63.1` 产生的两个 LLM span（`com.anthropic.sdk.python` 与 `opentelemetry.instrumentation.anthropic`）在 **span 名称、父子拓扑（均成兄弟节点）、14 个属性键名及全部属性值上 100% 完全一致**。
- **`Traceloop.init()` 复现了单装 OpenLLMetry 的全部已知缺陷**：
  1. **Anthropic SDK 重复 span（#1）**：默认每次调用 2 个独立根 span（无外层 span 时 2 条 trace），`Traceloop.init()` 未做任何抑制或去重，严格成本 **1.840×–2.002×**（在兼容 `cache_creation` 且不去重的真实后端如 Phoenix/Langfuse/MLflow 中为 **2.000×–2.006×**）。
  2. **Anthropic 流式输出 +1（#2）**：6/6 流式场景全部多算 1 个输出 token（`124 vs 123`、`801 vs 800`、`112 vs 111`）。
  3. **Anthropic 缓存写字段名非规范（#3）**：写 `gen_ai.usage.cache_creation.input_tokens`，缺 `cache_write.input_tokens`（单 span 严格成本 `0.840×`）。
  4. **Anthropic 不记 reasoning（#4）**、**丢失 1h 缓存 TTL 分档（#8）**（单 span 严格成本 `0.567×`）。
  5. **Anthropic 流中途退出 / 断网丢 span（#9）**：6/7 场景 span 彻底消失，异步断网场景丢失全部输入 token。
  6. **OpenAI reasoning 字段名非规范且流式缺失（#14 / openllmetry#4660）**：Chat 非流式与 Responses 非流式/流式写 `gen_ai.usage.reasoning_tokens=640`（缺标准 `reasoning.output_tokens`）；Chat 流式（`chat_stream_usage/reasoning`）**完全不记 reasoning**。
- **但 `Traceloop.init()` 与单装 instrumentor 存在 3 处实际差异（实测项与推断项分标）**：
  1. **全量自动插桩（实测）**：默认自动启用环境中已安装的全部 30+ 个支持库（含 `requests`、`urllib3`、`threading`、`langchain` 等）。**推断（未测）**：若项目同时安装了 `langchain-anthropic` 与 `anthropic`，`Traceloop.init()` 会自动同时启用两者，直接触发原 README #6 的框架+底层重复；另一方面它默认启用 `opentelemetry-instrumentation-threading`，可能顺带修复线程池上下文丢失（**推断，未测**）。
  2. **Gemini 3.x 开箱可用（实测，反超 Logfire / OTel contrib）**：捆绑的 `opentelemetry-instrumentation-google-generativeai==0.63.1` 在最新 `google-genai 3.6.1` 上 6/6 场景全部正常产 span，`output_tokens=900` 正确累加 `candidates + thoughts`，流式不叠加（仅 reasoning 字段名仍是非规范 `gen_ai.usage.reasoning_tokens=640`）。
  3. **默认自带指标导出与批量处理器（实测）**：本地 OTLP/HTTP（`127.0.0.1:41518`）实测确认，`Traceloop.init(api_endpoint="http://127.0.0.1:41518", disable_batch=True)` **无需 `api_key`** 即可向 `/v1/traces`（2 次 POST：1016 B + 1037 B，确认两份重复 span 均走线缆发出）以及 `/v1/metrics`（1889 B）发送 OTLP Protobuf 数据；默认 `disable_batch=False` 时走 `BatchSpanProcessor`。

### 发现 7：OpenLLMetry 的 OpenAI 插桩会把 `extra_headers` 原样写进 `gen_ai.headers` **[源码确认 + `Traceloop.init()` 下实测]**
- **现象与归因**：实测 `Traceloop.init()` 下所有 OpenAI span 均含 `gen_ai.headers: "{'x-tracecheck-scenario': ...}"`。核对 `opentelemetry-instrumentation-openai==0.63.1` 源码（`opentelemetry/instrumentation/openai/shared/__init__.py` 第 169–171 行），只要调用带有 `extra_headers` 或 `headers` 参数，就会无条件写 `gen_ai.headers`——因此**单装 OpenLLMetry 的 OpenAI 插桩也会有相同行为，并非 `Traceloop.init()` 特有**。
- **风险（推断，未测）**：若业务通过 `extra_headers` 传递敏感头（如自定义鉴权 token），存在泄露进 span 属性的风险；设置 `TRACELOOP_TRACE_CONTENT=false` 后该属性是否仍会被写入尚未实测。

### 发现 8：本地 OTLP/HTTP 线缆导出验证 **[实测]**
- 在 `127.0.0.1:41518` 启动本地 OTLP/HTTP 接收端：
  - `logfire.configure(send_to_logfire=False, additional_span_processors=[SimpleSpanProcessor(OTLPSpanExporter(endpoint="http://127.0.0.1:41518/v1/traces"))])` 成功发出 2 次 `/v1/traces` Protobuf POST（1531 B + 2335 B，对应 SDK span 与 Logfire span），零报错、无外网请求。
  - `Traceloop.init(api_endpoint="http://127.0.0.1:41518", disable_batch=True, telemetry_enabled=False)` 成功发出 2 次 `/v1/traces`（1016 B + 1037 B）与 1 次 `/v1/metrics`（1889 B），零报错、无需账号或 `api_key`。

---

## 4. 测试局限（Limits of the test）

1. **未连接 Logfire Cloud / Traceloop Cloud 托管后端**：按协议不注册账号、不发外网请求，因此未验证 Logfire Cloud 服务端是否解析 `gen_ai.usage.raw` 来补齐 reasoning 与 1h 缓存展示，也未验证 Traceloop 托管后端是否对 `com.anthropic.sdk.python` 与 `opentelemetry.instrumentation.anthropic` 重复 span 做服务端去重。相关推断已标注为 **推断（inferred）**。
2. **仅测插桩层，未测后端入库**：成本列中的 `strict_otel_cost` 代表只认 OTel GenAI 标准字段的严格消费方；宽容后端（如 Phoenix、Langfuse 会兼容 `cache_creation.input_tokens`）的行为可参考仓库根 `README.md`，本轮未另起 Phoenix / Langfuse 复测。
3. **未测 LangChain / LangGraph 与 `Traceloop.init()` / Logfire 的框架层叠加**：仅按 PROTOCOL 第 1–3 条测直接 SDK 调用；关于 `Traceloop.init()` 同时安装 `langchain-anthropic` 时的叠加效应仅依据 `init_instrumentations` 源码做推断。
4. **未测大载荷（PROTOCOL 第 4 条仅适用于 receivers/collectors）**：但实测记录了 `attr_bytes`，证实 Logfire 流式双 span 会将 prompt 存两份（约 2× 单 span 体积），以及两家均默认捕获完整输入/输出消息内容。
5. **未测试 `Traceloop.init(use_attributes=False)` 事件模式**与 Logfire 的 `scrubbing` 脱敏规则对敏感文本的影响。
