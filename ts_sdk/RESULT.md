# `@anthropic-ai/sdk`（TypeScript SDK）内置 OpenTelemetry Tracing 实验报告

## 一、核心结论一览

| 维度 | 结论 |
| --- | --- |
| **测试版本** | `@anthropic-ai/sdk@1.14.0`（与 `@opentelemetry/api@1.9.1`、`@opentelemetry/sdk-trace-base@2.12.1`、`@opentelemetry/sdk-trace-node@2.12.1`，Node.js `v26.9.0`） |
| **原生 OTel 引入版本** | `0.134.0`（2026-10-14，`CHANGELOG.md:485-495`） |
| **是否自带 OTel tracing** | **是**。`@opentelemetry/api`（`^1.4.1`）已直接列在 `package.json` 的 `dependencies` 中，无需额外安装插桩包。 |
| **Instrumentation Scope** | `com.anthropic.sdk.typescript`，版本 `1.14.0`（第三方平台子包会追加 `.{platform}` 后缀） |
| **默认开关** | **默认开启**：`traces.enabled = true`、`propagation = true`、`traces.contentMode = 'metadata_only'`、`traces.maxContentBytes = 750000`。 |
| **未注册 TracerProvider 时** | **无副作用**：调用正常返回、不抛错、不产生告警、请求头中**不注入** `traceparent` / `tracestate` / `baggage`。 |
| **关闭方式** | 1) 环境变量：`ANTHROPIC_OPEN_TELEMETRY=false`（不区分大小写）<br>2) 构造函数选项：`new Anthropic({ openTelemetry: false })`（等价于 `{ traces: false }` 或 `{ traces: { enabled: false } }`）<br>3) 仅关闭上下文头传播、保留 span：`ANTHROPIC_OPEN_TELEMETRY_PROPAGATION=false` 或 `openTelemetry: { propagation: false }` |
| **Token 统计准确性** | **完全符合 OTel 语义约定与真值**：`gen_ai.usage.input_tokens = input_tokens + cache_read_input_tokens + cache_creation_input_tokens`（实测 `41 + 1900 + 13 = 1954`）；流式 `cumulative` 场景下覆盖而非累加，**无重复计数**。 |

---

## 二、实测结果（本地 Mock API：`mock_anthropic.py`）

测试脚本：[test_tracing.mts](ts_sdk/test_tracing.mts)  
Mock 服务：`python3 -c "import mock_anthropic; mock_anthropic.serve(8799).serve_forever()"`（已于实验结束后停止）

### 2.1 实验 1：未注册 TracerProvider 时的默认行为与副作用

- `client.openTelemetry` 解析值：`{"propagation":true,"traces":{"enabled":true,"contentMode":"metadata_only","maxContentBytes":750000}}`
- 响应正常返回：`id = msg_mock_1`，`usage = {"input_tokens":41,"cache_creation_input_tokens":13,"cache_read_input_tokens":1900,"output_tokens":123}`
- 通过自定义 `fetch` 抓包检查发出请求头，注入的 trace 头为 `[]`（无 `traceparent` / `tracestate` / `baggage`），无任何控制台报错或警告。

### 2.2 实验 2：全局注册 TracerProvider 后，非流式 `messages.create`（`x-tracecheck-scenario: cache_read`）

- 导出 span 数量：`1`
- 发出请求头中包含 `traceparent`（例如 `00-9898b172502a6ec7409688eefea62be3-aa62bec6a425c1f8-01`）
- **Scope**：`name: "com.anthropic.sdk.typescript"`, `version: "1.14.0"`
- **Span 名**：`anthropic.messages.create`（`kind: CLIENT`，`status: OK`）
- **完整实测属性**：

```json
{
  "gen_ai.provider.name": "anthropic",
  "server.address": "127.0.0.1",
  "server.port": 8799,
  "http.route": "/v1/messages",
  "gen_ai.operation.name": "chat",
  "gen_ai.request.model": "claude-sonnet-4-20250514",
  "gen_ai.request.max_tokens": 128,
  "http.request.method": "POST",
  "url.scheme": "http",
  "url.path": "/v1/messages",
  "url.full": "http://127.0.0.1:8799/v1/messages",
  "gen_ai.usage.input_tokens": 1954,
  "http.response.status_code": 200,
  "gen_ai.response.id": "msg_mock_2",
  "gen_ai.response.model": "claude-sonnet-4-20250514",
  "gen_ai.usage.cache_write.input_tokens": 13,
  "gen_ai.usage.cache_read.input_tokens": 1900,
  "gen_ai.usage.output_tokens": 123,
  "anthropic.message.stop_reason": "end_turn"
}
```

### 2.3 实验 3：关闭开关验证

- **实验 3a（环境变量 `ANTHROPIC_OPEN_TELEMETRY=false`）**：
  - `client.openTelemetry.traces.enabled` 为 `false`
  - 导出 span 数量：**`0`**
  - 请求头 `traceparent`：**`null`**（span 关闭后不会启动 span，也不注入 trace 头）
- **实验 3b（构造函数选项 `openTelemetry: false`）**：
  - `client.openTelemetry.traces.enabled` 为 `false`
  - 导出 span 数量：**`0`**
  - 请求头 `traceparent`：**`null`**

### 2.4 实验 4：流式调用（`stream: true`，`x-tracecheck-scenario: cache_read`，`x-tracecheck-delta-style: cumulative`）

- 接收到的 SSE 事件顺序：`['message_start', 'content_block_start', 'content_block_delta', 'content_block_delta', 'content_block_stop', 'message_delta', 'message_stop']`
- 导出 span 数量：`1`
- **Scope**：`name: "com.anthropic.sdk.typescript"`, `version: "1.14.0"`
- **Span 名**：`anthropic.messages.create`（`kind: CLIENT`，`status: OK`）
- **完整实测属性**：

```json
{
  "gen_ai.provider.name": "anthropic",
  "server.address": "127.0.0.1",
  "server.port": 8799,
  "http.route": "/v1/messages",
  "gen_ai.operation.name": "chat",
  "gen_ai.request.model": "claude-sonnet-4-20250514",
  "gen_ai.request.max_tokens": 128,
  "gen_ai.request.stream": true,
  "http.request.method": "POST",
  "url.scheme": "http",
  "url.path": "/v1/messages",
  "url.full": "http://127.0.0.1:8799/v1/messages",
  "http.response.status_code": 200,
  "gen_ai.response.time_to_first_chunk": 0.003,
  "gen_ai.response.id": "msg_mock_5",
  "gen_ai.response.model": "claude-sonnet-4-20250514",
  "gen_ai.usage.cache_write.input_tokens": 13,
  "gen_ai.usage.cache_read.input_tokens": 1900,
  "gen_ai.usage.output_tokens": 123,
  "anthropic.message.stop_reason": "end_turn",
  "gen_ai.usage.input_tokens": 1954
}
```

> 相比非流式，流式 span 额外记录了 `gen_ai.request.stream: true` 和 `gen_ai.response.time_to_first_chunk`（秒）。

### 2.5 实验 5（附加）：`thinking` 与 `cache_write_mixed` 场景的额外 token 属性

- **`thinking` 场景**（真值：`input=29, cache_write=0, cache_read=0, output=800, thinking_tokens=650`）：
  - `gen_ai.usage.input_tokens`: `29`
  - `gen_ai.usage.cache_write.input_tokens`: `0`
  - `gen_ai.usage.cache_read.input_tokens`: `0`
  - `gen_ai.usage.output_tokens`: `800`
  - `gen_ai.usage.reasoning.output_tokens`: `650`
- **`cache_write_mixed` 场景**（真值：`input=37, cache_write=1900 (5m=400, 1h=1500), cache_read=0, output=111`）：
  - `gen_ai.usage.input_tokens`: `1937`（`37 + 1900`）
  - `gen_ai.usage.cache_write.input_tokens`: `1900`
  - `gen_ai.usage.cache_read.input_tokens`: `0`
  - `anthropic.usage.cache_creation.ephemeral_5m_input_tokens`: `400`
  - `anthropic.usage.cache_creation.ephemeral_1h_input_tokens`: `1500`
  - `gen_ai.usage.output_tokens`: `111`

### 2.6 Token 属性与 Mock 真值逐项对比（`cache_read` 场景）

Mock 原始返回（Anthropic exclusive 口径）：
- `input_tokens`: `41`
- `cache_creation_input_tokens`: `13`
- `cache_read_input_tokens`: `1900`
- `output_tokens`: `123`

| Span 属性 | OTel 期望真值 | 非流式实测值 | 流式（cumulative）实测值 | 是否一致 |
| --- | ---: | ---: | ---: | :---: |
| `gen_ai.usage.input_tokens` | `1954`（`41+13+1900`） | `1954` | `1954` | 一致 |
| `gen_ai.usage.cache_read.input_tokens` | `1900` | `1900` | `1900` | 一致 |
| `gen_ai.usage.cache_write.input_tokens` | `13` | `13` | `13` | 一致 |
| `gen_ai.usage.output_tokens` | `123` | `123` | `123` | 一致 |

---

## 三、源码依据（文件路径与行号）

以下路径均位于 `ts_sdk/node_modules/@anthropic-ai/sdk/` 下：

1. **依赖声明与版本历史**
   - `package.json:2-3, 19-23`：包版本 `1.14.0`，直接依赖 `"@opentelemetry/api": "^1.4.1"`。
   - `CHANGELOG.md:485-495`：`0.134.0`（2026-10-14）起新增原生 OpenTelemetry tracing，并写明关闭方式为 `openTelemetry: false` 或 `ANTHROPIC_OPEN_TELEMETRY=false`。

2. **Instrumentation Scope 与客户端初始化**
   - `src/internal/tracing.ts:44`：`const INSTRUMENTATION_SCOPE = 'com.anthropic.sdk.typescript';`
   - `src/internal/tracing.ts:221-231`：`getTracer()` 当 `option.traces.enabled` 为 `false` 时返回 `undefined`；否则调用 `(option.tracerProvider ?? trace.getTracerProvider()).getTracer(scope, version)`。
   - `src/client.ts:1027, 1035-1037`：`_genAIProviderName = 'anthropic'`，`_instrumentationScope()` 返回 `{ version: VERSION }`。
   - `src/client.ts:1120-1123`：构造 `BaseAnthropic` 时一次性解析 `options.openTelemetry` 并创建 `this._tracer`。

3. **默认配置与开关解析规则**
   - `src/internal/tracing.ts:162`：`DEFAULT_MAX_CONTENT_BYTES = 750_000`。
   - `src/internal/tracing.ts:174-194`：`resolveOpenTelemetryOptions()` 将 `option === false` 视为 `{ traces: false }`；`propagation` 默认 `true`、`traces.enabled` 默认 `true`、`traces.contentMode` 默认 `'metadata_only'`，并 `Object.freeze` 冻结结果。
   - `src/internal/tracing.ts:197-212`：`optionFromEnv()` 仅在未传入 `openTelemetry` 构造参数时读取 4 个环境变量：
     - `ANTHROPIC_OPEN_TELEMETRY`（`?.toLowerCase() !== 'false'`）
     - `ANTHROPIC_OPEN_TELEMETRY_PROPAGATION`（`?.toLowerCase() !== 'false'`）
     - `ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE`（`?.toLowerCase() === 'content' ? 'content' : 'metadata_only'`）
     - `ANTHROPIC_OPEN_TELEMETRY_TRACES_MAX_CONTENT_BYTES`（仅十进制整数）
   - `src/client.ts:906-926`：明确注释说明环境变量只在构造 client 时读一次，且只要传入了 `openTelemetry` 参数就不再读环境变量。

4. **未注册 TracerProvider 无副作用 & 异常隔离机制**
   - `src/internal/tracing.ts:239-251`：`guardTracing()` 捕获所有 OTel 回调异常并仅打 debug 日志，确保遥测失败不会导致 API 调用失败。
   - `src/internal/tracing.ts:366-373`：`startApiCallSpan()` 中若 `!span.isRecording()` 且无有效传播上下文（`propagation` 开启时 `injectContext(span)` 结果为空对象；关闭时 `!trace.isSpanContextValid(...)`），直接返回 `undefined`，后续视同关闭 tracing。
   - `src/client.ts:1624-1627, 1682-1684`：`_tracer` 为 `undefined` 时跳过 `makeTracedRequest`；仅在 `span && this.openTelemetry.propagation` 时调用 `injectTraceHeaders()`。

5. **Token 属性映射与计算逻辑**
   - `src/internal/tracing.ts:429-466`：`SPAN_ATTRIBUTES['anthropic.messages.create'].response` 直接映射：
     - `gen_ai.usage.cache_write.input_tokens` ← `usage.cache_creation_input_tokens`（第 445 行）
     - `gen_ai.usage.cache_read.input_tokens` ← `usage.cache_read_input_tokens`（第 446 行）
     - `anthropic.usage.cache_creation.ephemeral_5m_input_tokens` ← `usage.cache_creation.ephemeral_5m_input_tokens`（第 447-451 行）
     - `anthropic.usage.cache_creation.ephemeral_1h_input_tokens` ← `usage.cache_creation.ephemeral_1h_input_tokens`（第 452-456 行）
     - `gen_ai.usage.output_tokens` ← `usage.output_tokens`（第 458 行）
     - `gen_ai.usage.reasoning.output_tokens` ← `usage.output_tokens_details.thinking_tokens`（第 459-463 行）
   - `src/lib/internal/tracing/response.ts:14-56`：`setUsageSumAttributes()` 将 `gen_ai.usage.input_tokens` 计算为 `input_tokens + cache_read_input_tokens + cache_creation_input_tokens`（第 18-20, 42-50 行）；若有 `usage.iterations` 中的 `compaction` 项，额外计算 `anthropic.usage.compaction.input_tokens` 与 `anthropic.usage.compaction.output_tokens`（第 25-38 行）。
   - `src/resources/messages/messages.ts:369-388` 与 `src/core/api-promise.ts:44-48, 112-136`：非流式响应在 `parseResponseTraced` 内先通过 `_thenUnwrap` 调用 `recordMessagesCreateResponse` 写入 `gen_ai.usage.input_tokens`，再调用 `endApiCallSpan` 写入 `SPAN_ATTRIBUTES` 并结束 span。
   - `src/lib/internal/tracing/streaming.ts:90-127, 147-161, 204-210`：流式响应在 `message_start` 初始化 `usage`，在 `message_delta` 中用 `event.usage` **覆盖** `output_tokens` 及 `TOTALS_IN_MESSAGE_DELTA`（`input_tokens`、`cache_creation_input_tokens`、`cache_read_input_tokens`、`output_tokens_details`、`iterations`），流结束时统一调用 `setResponseAttributes` 与 `setUsageSumAttributes`，因此不会对 `cumulative` 字段重复累加。

---

## 四、“实测确认”与“读源码推断”区分

### 实测确认（运行 `test_tracing.mts` 对接本地 `mock_anthropic.py` 观察到的事实）
- `@anthropic-ai/sdk@1.14.0` 注册全局 `NodeTracerProvider` 后，默认自动产出 `com.anthropic.sdk.typescript`（`1.14.0`）的 `anthropic.messages.create` `CLIENT` span，并在请求头中注入 `traceparent`。
- 未注册任何 `TracerProvider` 时，调用正常返回、无报错/告警，且请求头中未注入 `traceparent` / `tracestate` / `baggage`。
- 设置 `ANTHROPIC_OPEN_TELEMETRY=false` 或传 `openTelemetry: false` 后，均产生 `0` 个 span 且不注入 `traceparent`。
- 非流式 `cache_read` 与流式 `cache_read`（`x-tracecheck-delta-style: cumulative`）的 token 属性均完全匹配真值：`gen_ai.usage.input_tokens = 1954`、`gen_ai.usage.cache_read.input_tokens = 1900`、`gen_ai.usage.cache_write.input_tokens = 13`、`gen_ai.usage.output_tokens = 123`，流式无双倍计数，且额外产出 `gen_ai.request.stream: true` 和 `gen_ai.response.time_to_first_chunk`。
- `thinking` 场景实测产出 `gen_ai.usage.reasoning.output_tokens = 650`；`cache_write_mixed` 场景实测产出 `anthropic.usage.cache_creation.ephemeral_5m_input_tokens = 400`、`anthropic.usage.cache_creation.ephemeral_1h_input_tokens = 1500` 及 `gen_ai.usage.input_tokens = 1937`。

### 读源码推断（本次脚本未单独跑用例，结论来自阅读 SDK 源码）
- **历史引入版本**：原生 OTel tracing 从 `0.134.0` 引入（来自 `CHANGELOG.md:485-495`）。
- **仅关闭头传播**：`ANTHROPIC_OPEN_TELEMETRY_PROPAGATION=false` 或 `openTelemetry: { propagation: false }` 会保留 span 但不注入 trace headers（`src/internal/tracing.ts:184, 199`，`src/client.ts:1682-1684`）。
- **内容采集模式与截断上限**：默认 `'metadata_only'`，设为 `contentMode: 'content'` 或 `ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE=content` 可记录 prompt/completion 内容，默认上限 `750000` UTF-8 字节（`src/internal/tracing.ts:162, 187-191, 202-209`）。
- **环境变量生效时机与优先级**：环境变量仅在 `new Anthropic()` 构造时读取一次；一旦显式传入非 `undefined` 的 `openTelemetry` 选项，环境变量会被完全忽略，未指定字段取默认值（`src/internal/tracing.ts:165-194`）。
- **单客户端自定义 Provider**：支持通过 `openTelemetry: { tracerProvider }` 覆盖全局 `TracerProvider`（`src/internal/tracing.ts:73, 230`）。
- **其他 token 属性**：`usage.iterations` 含 `compaction` 时产出 `anthropic.usage.compaction.input_tokens` / `anthropic.usage.compaction.output_tokens`（`src/lib/internal/tracing/response.ts:25-38`）；`messages.count_tokens` 产出 `anthropic.message.count_tokens.input_tokens`（`src/internal/tracing.ts:467-470`）。
- **流式异常/提前中止行为**：未收到 `message_delta` 前就结束的流不会记录 `stop_reason`、`output_tokens`、`output_tokens_details`（避免写入 `message_start` 的占位值）；收到流结束但未见到 `message_stop` 时 span 标为 `ERROR`（`error.type = 'api_error'`）（`src/lib/internal/tracing/streaming.ts:150-181, 194-198`）。
- **OTel 异常隔离**：通过 `guardTracing()` 吞掉 OTel 内部抛出的异常，避免影响业务 API 调用（`src/internal/tracing.ts:239-251`）。
