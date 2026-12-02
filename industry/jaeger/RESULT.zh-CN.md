[English](RESULT.md) | 中文

# Jaeger v2（2.23.0）测试报告

> 测试日期：2026-12-01  
> 定位：纯分布式追踪存储后端（不计算 LLM 成本）。测试重点：OTLP gRPC/HTTP 默认接收上限（单大 span 与批量累积）、属性完整保留、大属性是否截断、重复 span 存储行为。

---

## 1. 服务、版本与运行方式

| 项目 | 详情 |
|---|---|
| 服务 | Jaeger v2（All-in-One，默认内存存储） |
| 镜像与版本 | `jaegertracing/jaeger:2.23.0`（与 `latest` 相同，构建日期 `2026-11-04T16:02:09Z`，git commit `d723f91447f29a345c288f37eb8d1ce7807bc0be`） |
| 镜像 Digest | `sha256:3823829974ccfc2485d2e48b165579091f32295022ae80ca49704e2f4834116e` |
| 内置 OTel Collector 版本 | `v0.163.0`（日志显示 `service@v0.163.0`、`otlpreceiver@v0.163.0`） |
| 运行配置 | **零参数默认配置**（不传 `--config`；启动日志确认：`No '--config' flags detected, using default All-in-One configuration with memory storage.`） |
| 端口映射（宿主机独占段 `41200-41299`） | OTLP gRPC `127.0.0.1:41217 -> 4317`、OTLP HTTP `127.0.0.1:41218 -> 4318`、Query HTTP `127.0.0.1:41286 -> 16686`、Query gRPC `127.0.0.1:41285 -> 16685` |
| 读回 API | 原生 OTLP JSON 查询：`GET /api/v3/traces/{trace_id}`、`GET /api/v3/traces?query.service_name=...`、`GET /api/v3/services`；同步交叉对比传统 UI API：`GET /api/traces/{trace_id}` |
| 客户端与插桩版本 | `anthropic 2.15.0`、`openai 3.61.0`、`google-genai 3.6.1`、`opentelemetry-sdk 1.45.2`、`opentelemetry-exporter-otlp-proto-{http,grpc} 1.45.2`；OpenLLMetry：`opentelemetry-instrumentation-{anthropic,openai,google-generativeai} 0.63.1`；OpenInference：`openinference-instrumentation-anthropic 3.3.9`、`openinference-instrumentation-openai 0.1.77`、`openinference-instrumentation-google-genai 1.6.7` |
| 复现脚本与原始数据 | `industry/jaeger/test_scenarios.py`（结果 `scenarios_raw.json`）、`industry/jaeger/test_limits.py`（结果 `limits_raw.json`）、`industry/jaeger/probe_extra.py` |

---

## 2. 实测结果总表

### 2.1 最小场景集：属性保留与语义重复 span（OTLP/HTTP，另对 `create/cache_write_1h` 做了 OTLP/gRPC 交叉验证，结果完全一致）

> 说明：Jaeger 为纯存储后端，**不算成本**（下表「成本」列统一记为 `N/A（纯存储）`）。「读回 vs 发送」检查 Jaeger 是否与客户端发出的 span 100% 一致；「vs 真值」反映最终存在 Jaeger 里的 span（含插桩层本身的问题，供下游消费方参考）。

| Provider / 场景 | 插桩栈 | 发送 / 存储 span 数（trace 数） | Jaeger `/api/v3/traces` 读回的 token 属性 | 成本 | 存储忠实度 / vs 真值结论 |
|---|---|---|---|---|---|
| Anthropic `create/cache_write` | `openllmetry` | 2 / 2（2t） | SDK 原生：`input=1937, cache_write=1900, cache_read=0, output=111`<br>OpenLLMetry：`input=1937, cache_creation=1900, cache_read=0, output=111, total=2048` | N/A（纯存储） | ✅ 属性 100% 完整保留；❌ **重复 span 原样存 2 份**（Finding #1），下游汇总将 2×；OpenLLMetry 保留非规范键 `cache_creation` |
| Anthropic `create/cache_write` | `openinference` | 1 / 1（1t） | `prompt=1937, cache_write=1900, completion=111, total=2048` | N/A（纯存储） | ✅ 属性完整保留，与真值一致 |
| Anthropic `create/cache_read` | `openllmetry` | 2 / 2（2t） | SDK 原生：`input=1954, cache_read=1900, cache_write=13, output=123`<br>OpenLLMetry：`input=1954, cache_read=1900, cache_creation=13, output=123, total=2077` | N/A（纯存储） | ✅ 属性 100% 完整保留；❌ 重复 span 原样存 2 份（2t） |
| Anthropic `create/cache_read` | `openinference` | 1 / 1（1t） | `prompt=1954, cache_read=1900, cache_write=13, completion=123, total=2077` | N/A（纯存储） | ✅ 属性完整保留，与真值一致 |
| Anthropic `create/cache_read`（`TRACECHECK_OUTER_SPAN=1` 附加对照） | `openllmetry` | 3 / 3（1t） | 同一 `trace_id` 下保留 `app.request` + SDK 原生 span + OpenLLMetry span，两份 usage 原样并存 | N/A（纯存储） | ✅ 完整保留；❌ 同 trace 内兄弟重复 span 同样不去重 |
| Anthropic `create_stream/cumulative` | `openllmetry` | 2 / 2（2t） | SDK 原生：`input=1954, cache_read=1900, cache_write=13, output=123`<br>OpenLLMetry：`input=1954, cache_read=1900, cache_creation=13, output=124, total=2078` | N/A（纯存储） | ✅ 属性 100% 完整保留；❌ 继承 Finding #1（2 份）与 #2（流式 output=124 vs 真值 123） |
| Anthropic `create_stream/cumulative` | `openinference` | 1 / 1（1t） | `prompt=1954, cache_read=1900, cache_write=13, completion=123, total=2077` | N/A（纯存储） | ✅ 属性完整保留，与真值一致 |
| Anthropic `create/thinking` | `openllmetry` | 2 / 2（2t） | SDK 原生：`input=29, output=800, reasoning.output_tokens=650, cache_read=0, cache_write=0`<br>OpenLLMetry：`input=29, output=800, cache_read=0, cache_creation=0, total=829`（无 reasoning） | N/A（纯存储） | ✅ 属性 100% 完整保留；❌ 继承 Finding #1（2 份）与 #4（OpenLLMetry 缺 reasoning） |
| Anthropic `create/thinking` | `openinference` | 1 / 1（1t） | `prompt=29, completion=800, completion_details.reasoning=650, total=829` | N/A（纯存储） | ✅ 属性完整保留，与真值一致 |
| Anthropic `create/cache_write_1h`（HTTP & gRPC 均测） | `openllmetry` | 2 / 2（2t） | SDK 原生：`input=1937, cache_write=1900, output=111`，且完整保留私有字段 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`、`ephemeral_5m_input_tokens=0`<br>OpenLLMetry：`input=1937, cache_creation=1900, output=111, total=2048` | N/A（纯存储） | ✅ 私有 1h TTL 字段与标准字段均 100% 完整保留（HTTP 与 gRPC 一致）；❌ 重复 span 原样存 2 份 |
| Anthropic `create/cache_write_1h`（HTTP & gRPC 均测） | `openinference` | 1 / 1（1t） | `prompt=1937, cache_write=1900, completion=111, total=2048`（插桩未发 1h 明细） | N/A（纯存储） | ✅ 属性完整保留；⚠️ 1h TTL 信息已在插桩层丢失（Finding #8） |
| OpenAI `chat/cached` | `openllmetry` | 1 / 1（1t） | `input=2006, cache_read=1920, output=300, reasoning_tokens=0, total=2306` | N/A（纯存储） | ✅ 属性完整保留，与真值一致 |
| OpenAI `chat/cached` | `openinference` | 1 / 1（1t） | `prompt=2006, cache_read=1920, completion=300, reasoning=0, audio=0, total=2306` | N/A（纯存储） | ✅ 属性完整保留，与真值一致 |
| OpenAI `chat/reasoning` | `openllmetry` | 1 / 1（1t） | `input=120, output=900, gen_ai.usage.reasoning_tokens=640, cache_read=0, total=1020` | N/A（纯存储） | ✅ 属性完整保留；⚠️ 保留了 OpenLLMetry 非规范字段名 `gen_ai.usage.reasoning_tokens`（Finding #14） |
| OpenAI `chat/reasoning` | `openinference` | 1 / 1（1t） | `prompt=120, completion=900, completion_details.reasoning=640, cache_read=0, total=1020` | N/A（纯存储） | ✅ 属性完整保留，与真值一致 |
| OpenAI `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1（1t） | `{}`（无 token 属性） | N/A（纯存储） | ✅ 原样保留空 usage（Finding #13：API 未返回 usage） |
| OpenAI `chat_stream_no_usage/cached` | `openinference` | 1 / 1（1t） | `{}`（无 token 属性） | N/A（纯存储） | ✅ 原样保留空 usage（Finding #13） |
| Gemini `generate/thinking` | `openinference` | 1 / 1（1t） | `prompt=120, completion=900, completion_details.reasoning=640, total=1020` | N/A（纯存储） | ✅ 属性完整保留，与真值一致 |
| Gemini `generate/thinking`（附加对照） | `openllmetry` | 1 / 1（1t） | `input=120, output=900, gen_ai.usage.reasoning_tokens=640, total=1020` | N/A（纯存储） | ✅ 属性完整保留（非规范 reasoning 键原样保留） |

> 补充：OpenLIT 栈依 PROTOCOL 跳过（其安装依赖锁死 `anthropic<1.0`、`openai<3.0`，与当前环境 `anthropic 2.15.0` / `openai 3.61.0` 冲突）；Jaeger 作为纯 OTLP 存储层，对属性透传不区分具体插桩库。

---

### 2.2 OTLP gRPC / HTTP 默认接收上限：单大 span 与批量中等 span（PROTOCOL 第 4 条）

#### A. 单 span 大载荷（每组发 3 次调用：小 / 大 / 小）

| 场景 | 插桩栈 | 协议 | 处理器 | 发送 / 存储 span 数 | 大 span 大小 / 最大单属性长度 | 读回是否截断 | Jaeger 容器新日志行数 | 客户端报错摘要 |
|---|---|---|---|---|---|---|---|---|
| `payload/text_8m` | `openinference` | gRPC | Simple | 3 / **2** | 16.02 MB / `input.value` 8,008,928 B | 已存 2 个小 span 无截断 | **0** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`16019673 vs. 4194304`)，大 span 丢失 |
| `payload/text_8m` | `openinference` | gRPC | **Batch** | 3 / **0** | 16.02 MB / `input.value` 8,008,928 B | — | **0** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`16058369 vs. 4194304`)，**整批 3 个全丢** |
| `payload/text_8m` | `openinference` | HTTP | Simple | 3 / **3** | 16.02 MB / `input.value` 8,008,928 B | **否**（v3/v2 均 8,008,928 B） | 0 | ✅ 无报错，完整存入并无损读回 |
| `payload/text_8m` | `openinference` | HTTP | Batch | 3 / **3** | 16.02 MB / `input.value` 8,008,928 B | **否**（v3/v2 均 8,008,928 B） | 0 | ✅ 无报错，完整存入并无损读回 |
| `payload/text_8m` | `openllmetry` | gRPC | Simple | 6 / **5** | 8.01 MB / `gen_ai.input.messages` 8,000,054 B | 已存 5 个 span 无截断 | **0** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`8009902 vs. 4194304`)，大 span 丢失（其配对的 165 B SDK 原生 span 存活） |
| `payload/text_8m` | `openllmetry` | gRPC | **Batch** | 6 / **0** | 8.01 MB / `gen_ai.input.messages` 8,000,054 B | — | **0** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`8031372 vs. 4194304`)，**整批 6 个全丢** |
| `payload/text_8m` | `openllmetry` | HTTP | Simple | 6 / **6** | 8.01 MB / `gen_ai.input.messages` 8,000,054 B | **否**（v3/v2 均 8,000,054 B） | 0 | ✅ 无报错 |
| `payload/text_8m` | `openllmetry` | HTTP | Batch | 6 / **6** | 8.01 MB / `gen_ai.input.messages` 8,000,054 B | **否**（v3/v2 均 8,000,054 B） | 0 | ✅ 无报错 |
| `payload/text_2m` | `openinference` | gRPC | Simple | 3 / **3** | 4.02 MB / `input.value` 2,008,928 B | **否**（2,008,928 B） | 0 | ✅ 刚好未超 4 MiB（4,194,304 B） |
| `payload/text_2m` | `openinference` | gRPC | Batch | 3 / **3** | 4.02 MB / `input.value` 2,008,928 B | **否**（2,008,928 B） | 0 | ✅ 3 个合计 ~4.06 MB < 4.19 MB |
| `payload/image_3m` | `openinference` | gRPC | Simple | 3 / **3** | 3.02 MB / `input.value` 3,009,072 B | **否**（3,009,072 B） | 0 | ✅ 无报错 |
| `payload/image_3m` | `openinference` | HTTP | Simple | 3 / **3** | 3.02 MB / `input.value` 3,009,072 B | **否**（3,009,072 B） | 0 | ✅ 无报错 |

#### B. 一批中等大小 span 累积超限（`BatchSpanProcessor` 默认配置）

| 场景 | 插桩栈 | 协议 | 压缩 | 发送 / 存储 span 数 | 批内属性总字节 | Jaeger 新日志 | 客户端报错摘要 |
|---|---|---|---|---|---|---|---|
| 10 × 250 KiB | `openinference` | gRPC | 无 | 10 / **0** | 5,128,970 B | **0** | ❌ `RESOURCE_EXHAUSTED` (`5138427 vs. 4194304`)，**整批丢弃** |
| 10 × 250 KiB | `openinference` | gRPC | `gzip` | 10 / **0** | 5,128,970 B | **0** | ❌ `RESOURCE_EXHAUSTED` (`received message after decompression larger than max 4194304`)，**gzip 无效** |
| 10 × 250 KiB | `openinference` | HTTP | 无 | 10 / **10** | 5,128,970 B | 0 | ✅ 未超 HTTP 20 MiB |
| 10 × 250 KiB | `openllmetry` | gRPC | 无 | 20 / **20** | 2,564,780 B | 0 | ✅ 仅存一份内容，合计 ~2.56 MB < 4 MiB |
| 20 × 250 KiB | `openllmetry` | gRPC | 无 | 40 / **0** | 5,129,560 B | **0** | ❌ `RESOURCE_EXHAUSTED` (`5153259 vs. 4194304`)，**整批 40 个全丢** |
| 10 × 250 KiB | `openllmetry` | HTTP | 无 | 20 / **20** | 2,564,794 B | 0 | ✅ 无报错 |
| 45 × 250 KiB | `openinference` | HTTP | 无 | 45 / **0** | 23,080,410 B | **0** | ❌ `Failed to export spans batch code: 400, reason: Bad Request`，**超过 HTTP 20 MiB 整批丢弃** |
| 45 × 250 KiB | `openinference` | HTTP | `gzip` | 45 / **0** | 23,080,410 B | **0** | ❌ `Failed to export spans batch code: 400, reason: Bad Request`，**HTTP gzip 同样按解压后大小拦截** |

#### C. 精确接收上限、大属性无截断与协议级重复 span 专项探测

| 探测项 | 输入规格 | 结果 | 精确响应 / 错误原文 |
|---|---|---|---|
| OTLP/gRPC 精确上限 | 序列化后恰好 `4,194,304 B`（4 MiB） | ✅ 接收 | 无错误 |
| OTLP/gRPC 精确上限 +1 B | 序列化后 `4,194,305 B`（4 MiB + 1 B），无压缩 | ❌ 拒绝（Jaeger 日志 0 行） | `StatusCode.RESOURCE_EXHAUSTED`: `grpc: received message larger than max (4194305 vs. 4194304)` |
| OTLP/gRPC 精确上限 +1 B + gzip | 解压后 `4,194,305 B`，gzip 压缩 | ❌ 拒绝（Jaeger 日志 0 行） | `StatusCode.RESOURCE_EXHAUSTED`: `grpc: received message after decompression larger than max 4194304` |
| OTLP/HTTP 精确上限 | 请求体恰好 `20,971,520 B`（20 MiB），无压缩 | ✅ `HTTP 200`，存入成功 | `{"partialSuccess":{}}` |
| OTLP/HTTP 精确上限 +1 B | 请求体 `20,971,521 B`（20 MiB + 1 B），无压缩 | ❌ `HTTP 400`（Jaeger 日志 0 行） | `{"code":3, "message":"http: request body too large"}` |
| OTLP/HTTP 精确上限 +1 B + gzip | 解压后 `20,971,521 B`，gzip 后线上仅 `20,636 B` | ❌ `HTTP 400`（Jaeger 日志 0 行） | `{"code":3, "message":"http: request body too large"}` |
| 单属性极限无截断 | 单个 `gen_ai.input.messages` = `18,874,368 B`（18 MiB）经 HTTP 写入 | ✅ 写入 + 读回 100% 完整 | `/api/v3/traces/{id}` 与 `/api/traces/{id}` 均返回 `18,874,368 B`，SHA-256 `3a1ca43f...0c23` 完全一致 |
| 整条超大 trace 读回 | 同一 `trace_id` 下分 2 次写入 2 个 12 MiB span（合计 > 24 MiB） | ✅ 读回 100% 完整 | `/api/v3/traces/{id}` 返回 `25,166,652 B`，2 个 span 属性长度均为 `12,582,912 B` |
| 协议级重复：同 batch / 两次 POST 完全一致的 `(trace_id, span_id)` | 发送 2 个所有字段完全相同的 span | ⚠️ **去重为 1 条** | v3 与 v2 均只返回 1 个 span，无 warning |
| 协议级重复：同 `(trace_id, span_id)` 但属性值不同（如 `input_tokens` 100 vs 200）或结束时间差 1 ns | 发送 2 个同 ID 但内容有差异的 span | ⚠️ **两条均原样保留** | v3 与 v2 均返回 2 个 span；第 2 条附加 `@jaeger@warnings: ["duplicate span IDs; skipping clock skew adjustment"]` |

---

## 3. 核心发现（Findings）

### 发现 1：OTLP/gRPC 默认接收上限精确为 4 MiB，批量累积超限整批丢失、gzip 无效、服务端 0 日志【实测】
- Jaeger v2.23.0 内置 OTel Collector `otlpreceiver@v0.163.0`，默认 OTLP/gRPC 单次消息上限精确为 **4 MiB（`4,194,304` 字节）**：`4,194,304 B` 通过，`4,194,305 B` 立即被拒。
- **精确报错原文**：
  - 无压缩：`StatusCode.RESOURCE_EXHAUSTED`, `grpc: received message larger than max (4194305 vs. 4194304)`
  - 启用 `gzip`：`StatusCode.RESOURCE_EXHAUSTED`, `grpc: received message after decompression larger than max 4194304`
- **后果**：
  - 单大 span（`payload/text_8m`）：`SimpleSpanProcessor` 下大 span 丢失（OpenInference `2/3`，OpenLLMetry `5/6`），且 OTel Python exporter 会先重试一次导致调用耗时长约 7.5 秒（`8.832s` vs HTTP `1.200s`）；`BatchSpanProcessor` 下同批内小 span 连坐全丢（`0/3`、`0/6`）。
  - 一批中等 prompt 累积（`BatchSpanProcessor` 默认配置）：单个 span 远小于 4 MiB（OpenInference 250 KiB prompt → span 约 513 KB），10 次调用合并成 1 批（`5,138,427 B`）即整批被拒（**0/10**）；OpenLLMetry 单 span 约 256 KB，10 次调用通过（20/20），20 次调用（`5,153,259 B`）即整批被拒（**0/40**）。
  - **gzip 压缩无法绕过**：因为 gRPC 服务端按解压后的大小校验上限。
  - **Jaeger 服务端完全静默**：所有被拒场景下，`docker logs` 均新增 **0 行**（与本仓库 Finding #21 在 `otelcol-contrib` 上的结论一致）。

### 发现 2：OTLP/HTTP 默认接收上限精确为 20 MiB，同样按解压后大小校验且批量累积会整批静默丢失【实测】
- 默认 OTLP/HTTP（端口 `4318`）单次请求体上限精确为 **20 MiB（`20,971,520` 字节）**：`20,971,520 B` 返回 `HTTP 200` 并成功存储；`20,971,521 B` 返回 `HTTP 400`。
- **精确报错原文**：
  - Jaeger HTTP 响应体：`{"code":3, "message":"http: request body too large"}`
  - OTel Python HTTP exporter 客户端 `stderr`：`Failed to export spans batch code: 400, reason: Bad Request`
- **gzip 同样无效**：将 `20,971,521 B`（20 MiB + 1 B）的 OTLP JSON 用 gzip 压缩后，网络传输仅 **20,636 B**（压缩比约 1000:1），Jaeger 仍返回 `HTTP 400 {"code":3, "message":"http: request body too large"}`。在真实批量场景下，OpenInference `45 × 250 KiB`（属性合计 `23,080,410 B`）无论是否开启 `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION=gzip`，均 **0/45 整批丢失**，且 Jaeger 容器日志依然为 **0 行**。
- 与本仓库 README Finding #21 中的推测相比，本实测**证实了 OTLP/HTTP 20 MiB 下的批量累积同样会整批静默丢失**，且 HTTP exporter 收到 `400` 不会重试（`shutdown_elapsed_s` 仅 `0.066s`–`0.105s`），直接丢弃。

### 发现 3：`gen_ai.usage.*` 等全部属性在 `/api/v3/traces` 无损保留；传统 `/api/traces` 会扁平化复杂类型且部分旧端点已 404【实测】
- 最小场景集全部 17 组（外加 4 组对照）发送侧与 Jaeger `/api/v3/traces/{trace_id}` 读回侧 **100% 精确一致**。
- 原生 OTLP 查询端点 `/api/v3/traces/{trace_id}` 完整保留：
  - 所有标准与非标准 `gen_ai.usage.*`（`input_tokens`、`output_tokens`、`cache_read.input_tokens`、`cache_write.input_tokens`、`cache_creation.input_tokens`、`reasoning.output_tokens`、`reasoning_tokens`、`total_tokens`）
  - 所有 OpenInference `llm.token_count.*` 字段
  - Anthropic SDK 私有 TTL 字段（`anthropic.usage.cache_creation.ephemeral_1h_input_tokens`、`ephemeral_5m_input_tokens`）
  - 原生 OTLP 类型（`intValue`、`doubleValue`、`boolValue`、`stringValue`、`arrayValue`、`kvlistValue`）及 `scope.name`
- 传统兼容查询 API 的差异（重要集成细节）：
  - `GET /api/services` 与 `GET /api/traces?service=...` 在 Jaeger v2.23.0 上均返回 **`404 page not found`**，必须改用 `GET /api/v3/services` 与 `GET /api/v3/traces?query.service_name=...&query.start_time_min=...&query.start_time_max=...`。
  - `GET /api/traces/{trace_id}` 仍可用，所有 token 数值（`int64`）完整保留，但会把 `arrayValue`（如 `gen_ai.response.finish_reasons`）和 `kvlistValue` 序列化成 JSON 字符串（`type: "string"`），并把 `scope.name` 放进 `otel.scope.name` tag。

### 发现 4：大属性与大 trace 均无截断【实测】
- Jaeger v2 内存存储与 HTTP 查询接口**未设置属性长度截断**：
  - `payload/text_8m`（OpenInference 单属性 `input.value` = `8,008,928 B`、整 span `16.02 MB`；OpenLLMetry `gen_ai.input.messages` = `8,000,054 B`）经 HTTP 写入后，`/api/v3/traces/{id}` 与 `/api/traces/{id}` 读回长度与发送侧**逐字节一致**。
  - `payload/image_3m`（`input.value` 含 `3,009,072 B` base64 图片）经 gRPC 和 HTTP 写入后均无截断。
  - 极限校验：写入单个 `18 MiB`（`18,874,368 B`）字符串属性，v3/v2 读回的字节数与 SHA-256（`3a1ca43f048d7f94526b2e660f6c70cb453796edc1140447b159ef808da60c23`）**100% 匹配**。
  - 多 span 汇总超 20 MiB：同一 trace 分两次写入 2 个 `12 MiB` span，`/api/v3/traces/{id}` 一次性无损返回 `25,166,652 B`（两个 `12,582,912 B` 属性均完整），HTTP 查询侧未撞到 20 MiB 或 4 MiB 限制。

### 发现 5：重复 span 的存储行为区分「语义重复」与「协议级完全一致重复」【实测】
- **LLM 插桩产生的语义重复（不同 `span_id`）→ 原样全部保存**：
  - Anthropic SDK 2.15.0 + OpenLLMetry 0.63.1 每次调用产生 2 个带 usage 的 span（`com.anthropic.sdk.python` 与 `opentelemetry.instrumentation.anthropic`）。无外层 span 时分属 2 条 trace，有外层 span（`TRACECHECK_OUTER_SPAN=1`）时为同一条 trace 下的 2 个兄弟 span。Jaeger 均 **100% 原样保存**，无任何去重或告警。任何下游从 Jaeger 读出 span 做 token/成本统计的工具都会产生 **2× 重复计数**。
- **协议级重复（相同 `trace_id` + 相同 `span_id`）→ 仅当内容完全一致时去重，存在任何差异即两条并存**：
  - 同一个 OTLP batch 内或两次独立 OTLP POST 发送 **完全相同** 的 `(trace_id, span_id)` span → Jaeger v2 内存存储只保留 **1 条**（去重，无 warning）。
  - 两次独立 OTLP POST 发送相同 `(trace_id, span_id)`，但**仅属性值不同**（如 `gen_ai.usage.input_tokens` 为 `100` vs `200`）或**仅 `endTimeUnixNano` 差 1 ns** → Jaeger v2 **两条全部原样保存**，并在第 2 条 span 上注入属性 `@jaeger@warnings: ["duplicate span IDs; skipping clock skew adjustment"]`（`/api/traces/{id}` 中体现为 `warnings` 字段）。
- 【推测】上述去重机制源于 Jaeger 内存存储或查询归并层按完整 span 等价性（而非仅按 `span_id` 主键）判定重复；不同存储后端（如 Elasticsearch / ClickHouse）在相同 `span_id` 上的去重/覆写行为可能与此不同（未实测）。

### 发现 6：纯存储层的局限与默认自监控噪音【实测 + 推测】
- 【实测】Jaeger v2 默认 all-in-one 实例会将自身内部追踪写入同一内存存储，`/api/v3/services` 默认即包含 `"jaeger"` 服务；全量拉取服务做统计时需按 `service.name` 过滤。
- 【实测】因为 Jaeger 不解析也不修正 GenAI 语义，所有插桩层问题（OpenLLMetry 流式 output +1、缺失 Anthropic reasoning、非规范字段名 `cache_creation` / `reasoning_tokens`、OpenAI 无 `include_usage` 时无 usage、OpenInference 缺失 1h 缓存 TTL）均原样进入存储。
- 【推测】在生产环境中，若通过修改 Jaeger v2 配置文件（`receivers.otlp.protocols.grpc.max_recv_msg_size_mib` / `http.max_request_body_size`）调大接收上限，可消除发现 1、2 的丢包（因底层与 `otelcol-contrib` 共享同一 `otlpreceiver` 配置项，参见本仓库 Finding #21），但本次测试仅使用默认配置，未实测改大配置后的 Jaeger 表现。

---

## 4. 测试局限（Limits of the test）

1. **仅测默认内存存储（all-in-one memory）**：未测 Jaeger v2 接 Elasticsearch、OpenSearch、ClickHouse 或 Badger 等持久化后端。外部存储后端可能引入自身限制（例如 ES/OS 单文档大小上限、keyword 字段 `ignore_above` 截断或批量写入超时），不可将本次「18 MiB 单属性无截断」结论直接外推到外部存储。
2. **未测内存存储淘汰阈值**：未测试达到内存存储默认 `max_traces` 上限后的旧 trace 淘汰行为及大 span 长期驻留的内存占用。
3. **未测 Query gRPC（端口 `16685`）的大响应读回**：本次读回全部通过 HTTP 端口 `16686`（`/api/v3/traces` 与 `/api/traces`）。若下游消费方通过 Jaeger Query gRPC（`16685`）拉取 > 4 MiB 的大 trace，可能受 gRPC 默认 4 MiB 接收/发送消息大小限制（推测，未实测）。
4. **未测 Jaeger Web UI 前端渲染**：仅通过 Query HTTP API 校验数据完整性，未验证浏览器打开 16–18 MiB span 页面时是否存在前端截断或卡顿。
5. **跳过 OpenLIT**：按 PROTOCOL 说明跳过（依赖版本与当前 SDK 冲突）。
6. **高并发真实流量窗口未模拟**：批量累积测试在进程内快速串行发起请求，确保所有 span 落入同一 `BatchSpanProcessor` 默认批次窗口（5 秒 / 512 span）；真实线上是否触发取决于单进程每秒生成的 span 字节吞吐量。
7. **未检查 Jaeger 自身 `/metrics` 自监控指标**：本次未抓取 Jaeger 内置 Prometheus `/metrics`。由于 Jaeger 内置上游同一 `otlpreceiver`，结合同轮 Grafana Alloy 与 SigNoz 的实测结果，超限拒收请求大概率同样不会递增 `otelcol_receiver_refused_spans_total`（**推断**，未实测）。
