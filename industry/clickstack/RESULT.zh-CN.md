[English](RESULT.md) | 中文

# ClickStack / HyperDX（2.47.0）测试报告

> 测试日期：2026-12-01  
> 定位：ClickHouse 官方开源可观测性栈（原 HyperDX，All-in-One 内置 ClickHouse + OTel Collector + MongoDB + Web UI，内置 `/llm` 查询时 LLM 看板与模型价格表）。  
> 测试重点：OTLP 接收后直接从 ClickHouse `default.otel_traces` 表 SQL 读回 `gen_ai.usage.*` / `llm.token_count.*` 属性（完整性、ClickHouse 存储类型、是否截断）、ClickStack 内置 `/llm` 看板的 SQL 解析与成本估算行为、以及内置 OTel Collector 默认接收上限（单大 span 与批量累积）。  
> 所有结论均已标注 **实测** 或 **推算**。  
> **修订说明**：2026-12-01 已按 `industry/REVIEW-wave2.md` 第 4 节审核意见修订 `/llm` 证据性质标注（SQL 复现、未经浏览器渲染）、发现 1 引导背景与未建 Team 鉴权限定、发现 4 协议重复附注，以及发现 5 对 OpenLIT exclusive 输入的正面推断。

---

## 1. 服务、版本与运行方式

| 项目 | 详情 |
|---|---|
| 服务 | ClickStack（HyperDX All-in-One，With Auth 变体） |
| 镜像与版本 | `clickhouse/clickstack-all-in-one:2.47.0`（最新稳定版，与 `latest`、`2` 一致，发布于 `2026-11-23`，`linux/arm64`） |
| 镜像 Digest | `sha256:fba5495c82028bb081131cace45472051e27afcdd5e7b1598da7262952f78e95` |
| 内部组件版本 | ClickHouse Server `26.10.3.7`（`com.clickhouse.build.version: 26.10.3.7-alpine`）；内置 OTel Collector：`otelcol-hyperdx version 0.165.0`（由 `opampsupervisor` 管理）；HyperDX App `CODE_VERSION=2.47.0`（Next.js `16.4.5`） |
| 运行方式与配置 | **首次零参数启动**：未挂 `INGESTION_API_KEY` 时 4317/4318 未监听（见发现 1）。<br>**正式测试启动**：仅传官方引导环境变量 `-e INGESTION_API_KEY=tracecheck-local-key`（无需注册账号），**未修改任何 OTel receiver 大小上限、ClickHouse schema、batch 或日志级别默认值**。 |
| 端口映射（独占段 `42100-42199`） | UI/API `127.0.0.1:42180 -> 8080`、OTLP gRPC `127.0.0.1:42117 -> 4317`、OTLP HTTP `127.0.0.1:42118 -> 4318`、ClickHouse HTTP `127.0.0.1:42123 -> 8123`、Collector Health `127.0.0.1:42133 -> 13133`；Mock 端口 `42191-42194` |
| 生效的 OTel Collector 关键默认配置 | 从容器内 `/etc/otel/supervisor-data/effective.yaml` 读出：<br>• `receivers.otlp/hyperdx.protocols.grpc`：`endpoint: 0.0.0.0:4317`，未设 `max_recv_msg_size_mib`（沿用默认 **4 MiB**）<br>• `receivers.otlp/hyperdx.protocols.http`：`endpoint: 0.0.0.0:4318`，未设 `max_request_body_size`（沿用默认 **20 MiB**）<br>• `processors.batch`：`send_batch_size: 10000`、`send_batch_max_size: 0`、`timeout: 5s`<br>• `processors.memory_limiter`：`limit_mib: 1500`、`spike_limit_mib: 512`<br>• `exporters.clickhouse`：`endpoint: tcp://ch-server:9000?dial_timeout=10s`、`database: default`、`json: false`、`timeout: 5s`、`ttl: 720h`<br>• `service.telemetry.logs.level`：`${HYPERDX_LOG_LEVEL}` = `error` |
| ClickHouse 表结构 | 默认 `default.otel_traces`（`ENGINE = MergeTree`），`SpanAttributes` 与 `ResourceAttributes` 列类型均为 **`Map(LowCardinality(String), String)`**，`Events.Attributes` 为 `Array(Map(LowCardinality(String), String))`（`BETA_CH_OTEL_JSON_SCHEMA_ENABLED` 默认关闭）。`default` 用户在 `users.d/default-user.xml` 仅允许容器内 `127.0.0.1`/`::1` 免密访问，因此脚本通过 `docker exec ind-clickstack-main clickhouse-client` 直连 SQL 读回。 |
| 客户端与插桩版本 | `anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`、`opentelemetry-sdk==1.45.2`、`opentelemetry-exporter-otlp-proto-{http,grpc}==1.45.2`；OpenLLMetry：`opentelemetry-instrumentation-{anthropic,openai,google-generativeai}==0.63.1`；OpenInference：`openinference-instrumentation-anthropic==3.3.9`、`openinference-instrumentation-openai==0.1.77`、`openinference-instrumentation-google-genai==1.6.7` |
| 复现脚本与原始输出 | `industry/clickstack/test_scenarios.py` → `raw_scenarios.json`；`industry/clickstack/test_limits.py` → `raw_limits.json`；`industry/clickstack/probe_types_and_cache_keys.py` → `raw_probes.json` |

---

## 2. 场景 × 插桩测试结果总表

### 2.1 最小场景集：ClickHouse 原表存储 + ClickStack `/llm` 内置 SQL 计价实测（按前端产物 SQL 在 ClickHouse 执行，未经浏览器渲染）

> 说明：
> 1. **ClickHouse 原始存储（实测）**：全部 27 组测试（含 OTLP/HTTP、OTLP/gRPC 交叉验证、`TRACECHECK_OUTER_SPAN=1` 对照、Gemini `openllmetry` 对照）中，ClickHouse `default.otel_traces` 对发送出的所有 span 与 token 属性 **100% 原样落盘**（缺 span 0、属性键/值差异 0），但所有数值均以 **`String`** 存放在 `Map(LowCardinality(String), String)` 中。
> 2. **ClickStack `/llm` 内置成本与 token 汇总（实测：按 `/llm` 前端产物中的 SQL 在 ClickHouse 上执行，未经浏览器渲染）**：ClickStack 2.47.0 自带 `/llm` 页面（`/app/packages/app/packages/app/.next/static/chunks/pages/llm-befd3ebcb575a29c.js`，审核已逐字核对键列表、公式与 `eI` 与产物一致），查询时直接下发 ClickHouse SQL 并用内置模型价格表 `Y` 估算成本。价格表对本次模型的标价与真值一致：`claude-sonnet-4-5` 基础输入 `$3/M`、5m 缓存写 `$3.75/M`、缓存读 `$0.30/M`、输出 `$15/M`（**无 1h 缓存写单价**）；`gpt-5` 与 `gemini-2.5-pro` 均为输入 `$1.25/M`、缓存读 `$0.125/M`、输出 `$10/M`。下表「ClickStack `/llm` 解析结果」是在 ClickHouse 中直接执行该页面的真实 SQL 表达式所得，未通过浏览器打开前端 UI 渲染。

| Provider / 场景 | 插桩栈 | 发送 / 存入 Span（Trace） | ClickHouse `SpanAttributes` 原表读回（全 `String`） | ClickStack `/llm` SQL 汇总 token | ClickStack `/llm` 成本 vs 真值 | 结论 |
|---|---|---|---|---|---|---|
| Anthropic `create/cache_write` | `openllmetry` | 2 / 2（2t） | SDK 原生：`input='1937', cache_write='1900', cache_read='0', output='111'`<br>OpenLLMetry：`input='1937', cache_creation='1900', cache_read='0', output='111', total='2048'` | `eff_in=3874, cr=0, cw=0, out=222, tot=4096` | ❌ `$0.014952` vs `$0.008901`（**1.680×**；单 span `$0.007476` = **0.840×**） | CH 存储无损；❌ **双重错误叠加**：重复 span 2×（#1）+ `/llm` 不认规范 `cache_write` 也不认点号 `cache_creation`（`cw=0`） |
| Anthropic `create/cache_write` | `openinference` | 1 / 1（1t） | `prompt='1937', cache_write='1900', completion='111', total='2048'` | `eff_in=1937, cr=0, cw=1900, out=111, tot=2048` | ✅ `$0.008901` vs `$0.008901`（1.000×） | ✅ 存储与 `/llm` 计价均准确 |
| Anthropic `create/cache_read` | `openllmetry` | 2 / 2（2t） | SDK 原生：`input='1954', cache_read='1900', cache_write='13', output='123'`<br>OpenLLMetry：`input='1954', cache_read='1900', cache_creation='13', output='123', total='2077'` | `eff_in=3908, cr=3800, cw=0, out=246, tot=4154` | ❌ `$0.005154` vs `$0.002587`（**1.992×**） | CH 存储无损；❌ 2× 重复 span 且 `cw=13` 漏认（`cw=0`） |
| Anthropic `create/cache_read`（`OUTER_SPAN=1` 对照） | `openllmetry` | 3 / 3（1t） | 同 `TraceId` 下保留 `app.request` + 2 个兄弟 LLM span，属性全完整 | `eff_in=3908, cr=3800, cw=0, out=246, tot=4154` | ❌ `$0.005154` vs `$0.002587`（**1.992×**） | CH 存储无损；❌ 同 trace 内兄弟重复 span 照样不去重 |
| Anthropic `create/cache_read` | `openinference` | 1 / 1（1t） | `prompt='1954', cache_read='1900', cache_write='13', completion='123', total='2077'` | `eff_in=1954, cr=1900, cw=13, out=123, tot=2077` | ✅ `$0.002587` vs `$0.002587`（1.000×） | ✅ 存储与 `/llm` 计价均准确 |
| Anthropic `create_stream/cumulative` | `openllmetry` | 2 / 2（2t） | SDK 原生：`output='123'`；OpenLLMetry：`output='124'`（#2），其余与上同 | `eff_in=3908, cr=3800, cw=0, out=247, tot=4155` | ❌ `$0.005169` vs `$0.002587`（**1.998×**） | CH 存储无损；❌ 继承 #1（2×）、#2（+1 output）及 `/llm` 漏认 `cw` |
| Anthropic `create_stream/cumulative` | `openinference` | 1 / 1（1t） | `prompt='1954', cache_read='1900', cache_write='13', completion='123', total='2077'` | `eff_in=1954, cr=1900, cw=13, out=123, tot=2077` | ✅ `$0.002587` vs `$0.002587`（1.000×） | ✅ 存储与 `/llm` 计价均准确 |
| Anthropic `create/thinking` | `openllmetry` | 2 / 2（2t） | SDK 原生：`input='29', output='800', reasoning.output_tokens='650'`<br>OpenLLMetry：`input='29', output='800', total='829'`（缺 reasoning，#4） | `eff_in=58, cr=0, cw=0, out=1600, reas=650, tot=1658` | ❌ `$0.024174` vs `$0.012087`（**2.000×**） | CH 存储无损；❌ 2× 重复计数（#1）与 OpenLLMetry 缺 reasoning（#4）原样透传 |
| Anthropic `create/thinking` | `openinference` | 1 / 1（1t） | `prompt='29', completion='800', reasoning='650', total='829'` | `eff_in=29, cr=0, cw=0, out=800, reas=650, tot=829` | ✅ `$0.012087` vs `$0.012087`（1.000×） | ✅ 存储与 `/llm` 计价均准确 |
| Anthropic `create/cache_write_1h`（HTTP & gRPC 均测） | `openllmetry` | 2 / 2（2t） | SDK 原生完整保留私有字段 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens='1900'`、`ephemeral_5m_input_tokens='0'`；OpenLLMetry 保留 `cache_creation='1900'` | `eff_in=3874, cr=0, cw=0, out=222, tot=4096` | ❌ `$0.014952` vs `$0.013176`（**1.135×**；单 span `$0.007476` = **0.567×**） | CH 完整保留 1h 私有字段（HTTP 与 gRPC 一致）；❌ `/llm` 不读 1h 字段且漏认 `cw`（按 $3/M 算），叠加 2× 重复成 1.135× |
| Anthropic `create/cache_write_1h`（HTTP & gRPC 均测） | `openinference` | 1 / 1（1t） | `prompt='1937', cache_write='1900', completion='111', total='2048'`（无 1h 明细，#8） | `eff_in=1937, cr=0, cw=1900, out=111, tot=2048` | ❌ `$0.008901` vs `$0.013176`（**0.676×**） | CH 存储无损；❌ 按 5m 价（$3.75/M）而非 1h 价（$6/M）计费（#8） |
| Anthropic `create/cache_write_mixed`（附加） | `openinference` / `openllmetry` | 1/1、2/2 | SDK 原生保留 `ephemeral_5m='400', ephemeral_1h='1500'` | OI `cw=1900`；OLLM `cw=0` | ❌ OI `$0.008901`（0.725×）；OLLM `$0.014952`（1.218×） | 同上，`/llm` 不支持 TTL 分档 |
| OpenAI `chat/cached` | `openllmetry` | 1 / 1（1t） | `input='2006', cache_read='1920', output='300', reasoning_tokens='0', total='2306'` | `eff_in=2006, cr=1920, cw=0, out=300, tot=2306` | ✅ `$0.003348` vs `$0.003348`（1.000×） | ✅ 存储无损，`/llm` 正确扣减 cached 子集 |
| OpenAI `chat/cached` | `openinference` | 1 / 1（1t） | `prompt='2006', cache_read='1920', completion='300', reasoning='0', audio='0', total='2306'` | `eff_in=2006, cr=1920, cw=0, out=300, tot=2306` | ✅ `$0.003348` vs `$0.003348`（1.000×） | ✅ 存储与 `/llm` 计价均准确 |
| OpenAI `chat/reasoning` | `openllmetry` | 1 / 1（1t） | `input='120', output='900', gen_ai.usage.reasoning_tokens='640', cache_read='0', total='1020'` | `eff_in=120, cr=0, cw=0, out=900, reas=640, tot=1020` | ✅ `$0.009150` vs `$0.009150`（1.000×） | ✅ 存储无损；`/llm` 识别非规范 `reasoning_tokens` 且**不重复计价**（优于 Langfuse #14） |
| OpenAI `chat/reasoning` | `openinference` | 1 / 1（1t） | `prompt='120', completion='900', reasoning='640', cache_read='0', total='1020'` | `eff_in=120, cr=0, cw=0, out=900, reas=640, tot=1020` | ✅ `$0.009150` vs `$0.009150`（1.000×） | ✅ 存储与 `/llm` 计价均准确 |
| OpenAI `chat_stream_no_usage/cached` | `openllmetry` & `openinference` | 1 / 1（1t） | `{}`（无 token 属性） | `eff_in=0, out=0, tot=0` | ⚠️ `$0.000000`（API 未返回 usage，#13） | ✅ 原样透传无 usage，成本显示 `$0` |
| Gemini `generate/thinking` | `openinference` | 1 / 1（1t） | `prompt='120', completion='900', reasoning='640', total='1020'` | `eff_in=120, cr=0, cw=0, out=900, reas=640, tot=1020` | ✅ `$0.009150` vs `$0.009150`（1.000×） | ✅ 存储与 `/llm` 计价均准确 |
| Gemini `generate/thinking`（附加对照） | `openllmetry` | 1 / 1（1t） | `input='120', output='900', gen_ai.usage.reasoning_tokens='640', total='1020'` | `eff_in=120, cr=0, cw=0, out=900, reas=640, tot=1020` | ✅ `$0.009150` vs `$0.009150`（1.000×） | ✅ 存储与 `/llm` 计价均准确 |

> 注：OpenLIT 依 `PROTOCOL.md` 跳过（依赖锁死 `anthropic<1.0` / `openai<3.0`，与当前环境 `anthropic 2.15.0` / `openai 3.61.0` 冲突）。

---

### 2.2 OTLP gRPC / HTTP 默认接收上限、批量累积与精确边界（PROTOCOL 第 4 条）

#### A. 单 span 大载荷（每组连续发 3 次调用：小 / 大 / 小）

| 场景 | 插桩栈 | 协议 | 处理器 | 发送 / 存入 Span | 发送 / ClickHouse 存回最大属性字节 | 客户端耗时 | Collector 报错日志 | 客户端报错摘要 |
|---|---|---|---|---|---|---|---|---|
| `payload/text_8m` | `openinference` | gRPC | Simple | 3 / **2** | 8,008,928 / 8,953（大 span 丢失） | 8.404 s | **0 行** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`16019673 vs. 4194304`) |
| `payload/text_8m` | `openinference` | gRPC | **Batch** | 3 / **0** | 8,008,928 / 0 | 7.919 s | **0 行** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`16058369 vs. 4194304`)，**整批全丢** |
| `payload/text_8m` | `openinference` | HTTP | Simple | 3 / **3** | 8,008,928 / **8,008,928**（无截断） | 1.472 s | 0 行 | ✅ 无报错，完整写入 ClickHouse |
| `payload/text_8m` | `openinference` | HTTP | Batch | 3 / **3** | 8,008,928 / **8,008,928**（无截断） | 1.063 s | 0 行 | ✅ 无报错，完整写入 ClickHouse |
| `payload/text_8m` | `openllmetry` | gRPC | Simple | 6 / **5** | 8,000,054 / 8,733（大 span 丢失，其 165 B SDK 原生 span 存活） | 8.738 s | **0 行** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`8009902 vs. 4194304`) |
| `payload/text_8m` | `openllmetry` | gRPC | **Batch** | 6 / **0** | 8,000,054 / 0 | 8.009 s | **0 行** | ❌ `StatusCode.RESOURCE_EXHAUSTED` (`8031372 vs. 4194304`)，**整批 6 个全丢** |
| `payload/text_8m` | `openllmetry` | HTTP | Simple | 6 / **6** | 8,000,054 / **8,000,054**（无截断） | 1.678 s | 0 行 | ✅ 无报错 |
| `payload/text_8m` | `openllmetry` | HTTP | Batch | 6 / **6** | 8,000,054 / **8,000,054**（无截断） | 1.169 s | 0 行 | ✅ 无报错 |
| `payload/text_2m` | `openinference` | gRPC | Simple / Batch | 3 / **3** | 2,008,928 / **2,008,928**（无截断） | 1.464 / 1.033 s | 0 行 | ✅ 整 span ~4.02 MB < 4 MiB，全部通过 |
| `payload/image_3m` | `openinference` | gRPC / HTTP | Simple | 3 / **3** | 3,009,072 / **3,009,072**（无截断） | 1.210 / 1.628 s | 0 行 | ✅ 3 MB base64 图片完整入库 |

#### B. 一批中等大小 span 累积超限（`BatchSpanProcessor` 默认配置）

| 场景 | 插桩栈 | 协议 | 压缩 | 发送 / 存入 Span | 批内属性总字节 | Collector 报错日志 | 客户端报错摘要 |
|---|---|---|---|---|---|---|---|
| 10 × 250 KiB | `openinference` | gRPC | 无 | 10 / **0** | 5,128,970 B | **0 行** | ❌ `RESOURCE_EXHAUSTED` (`5138427 vs. 4194304`)，**整批丢弃** |
| 10 × 250 KiB | `openinference` | gRPC | `gzip` | 10 / **0** | 5,128,970 B | **0 行** | ❌ `RESOURCE_EXHAUSTED` (`received message after decompression larger than max 4194304`)，**gzip 无效** |
| 10 × 250 KiB | `openinference` | HTTP | 无 | 10 / **10** | 5,128,970 B | 0 行 | ✅ 未超 HTTP 20 MiB |
| 10 × 250 KiB | `openllmetry` | gRPC | 无 | 20 / **20** | 2,564,780 B | 0 行 | ✅ 单份内容 ~2.56 MB < 4 MiB |
| 20 × 250 KiB | `openllmetry` | gRPC | 无 | 40 / **0** | 5,129,560 B | **0 行** | ❌ `RESOURCE_EXHAUSTED` (`5153259 vs. 4194304`)，**整批 40 个全丢** |
| 45 × 250 KiB | `openinference` | HTTP | 无 | 45 / **0** | 23,080,407 B | **0 行** | ❌ `Failed to export spans batch code: 400, reason: Bad Request`，**超过 HTTP 20 MiB 整批丢弃** |
| 45 × 250 KiB | `openinference` | HTTP | `gzip` | 45 / **0** | 23,080,410 B | **0 行** | ❌ `Failed to export spans batch code: 400, reason: Bad Request`，**HTTP gzip 同样无效** |

#### C. 精确接收边界、无截断极限、协议级重复与认证专项探测

| 探测项 | 输入规格 | 结果 | 精确响应 / 校验结果 |
|---|---|---|---|
| OTLP/gRPC 精确上限 | 序列化后恰好 `4,194,304 B`（4 MiB） | ✅ 接收并入库（1 行） | 无错误 |
| OTLP/gRPC 上限 +1 B | `4,194,305 B`，无压缩 | ❌ 拒绝（0 行，Collector 0 报错日志） | `StatusCode.RESOURCE_EXHAUSTED: grpc: received message larger than max (4194305 vs. 4194304)` |
| OTLP/gRPC 上限 +1 B + gzip | 解压后 `4,194,305 B`，gzip 压缩 | ❌ 拒绝（0 行，Collector 0 报错日志） | `StatusCode.RESOURCE_EXHAUSTED: grpc: received message after decompression larger than max 4194304` |
| OTLP/HTTP 精确上限 | 请求体恰好 `20,971,520 B`（20 MiB） | ✅ `HTTP 200`，存入 1 行 | `{"partialSuccess":{}}`；`SpanAttributes['probe.payload']` 存回 `20,971,020 B` 无截断 |
| OTLP/HTTP 上限 +1 B | 请求体 `20,971,521 B`（20 MiB + 1 B） | ❌ `HTTP 400`（0 行，Collector 0 报错日志） | `{"code":3,"message":"http: request body too large"}` |
| OTLP/HTTP 上限 +1 B + gzip | 解压后 `20,971,521 B`，线上压缩后仅 `20,721 B` | ❌ `HTTP 400`（0 行，Collector 0 报错日志） | `{"code":3,"message":"http: request body too large"}` |
| 单属性极限与完整性 | 单个 `gen_ai.input.messages` = `18,874,368 B`（18 MiB）经 HTTP 写入 | ✅ `HTTP 200`，ClickHouse 读回 **100% 完整** | `length()=18874368`，SHA-256 `7bd4b859...ea48b3df` 逐字节一致，`gen_ai.usage.input_tokens='9999'` |
| 多字节 UTF-8 中文 + Emoji | 含中文与 `😀` 共 `25,500 B`（`8,500` 字符） | ✅ 无截断、无乱码 | `length()=25500, lengthUTF8()=8500`，SHA-256 100% 匹配 |
| 协议级重复（相同 `TraceId + SpanId`） | 两次 HTTP POST 发送完全相同的 span | ⚠️ **ClickHouse 存入 2 行（不去重）** | `MergeTree` 表保留 2 行完全重复记录（与 Jaeger 内存存储去重为 1 条不同） |
| 仅设 `INGESTION_API_KEY` 但未建 Team 时发无 Auth 请求 | 不带 `Authorization` header 发 OTLP/HTTP | ⚠️ **`HTTP 200` 且正常入库（1 行）** | `opampController.js` 在无 Team 时 `collectorAuthenticationEnforced` 为 `undefined`，未挂载 `bearertokenauth/hyperdx` |

---

## 3. 核心发现（Findings）

### 发现 1：零参数启动时横幅提示可以发 OTLP，实际 OTLP 接收端没有接入 pipeline（要先在 UI 建 Team 或设置 `INGESTION_API_KEY`）【实测 + 推断】
- **正常引导背景**：`clickhouse/clickstack-all-in-one:2.47.0` 默认设置 `IS_LOCAL_APP_MODE="REQUIRED_AUTH"`（`/etc/local/entry.sh`）。该模式下的正常流程是先在 Web UI 里建 Team、拿到 ingestion key，之后收集器才会接入 OTLP（建 Team 后接入为**推断，未测**）。因此“零参数启动端口不通”本质上是引导步骤尚未完成，问题在于启动横幅**误导**用户以为端口已就绪：
  ```text
  Send OpenTelemetry data via:
    http/protobuf: OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
    gRPC: OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317
  ```
- **实测现象**：零参数启动时，`netstat -tlnp` 显示 **4317 和 4318 均无进程监听**；宿主机 `curl -X POST http://127.0.0.1:42118/v1/traces` 立刻失败：
  ```text
  curl: (52) Empty reply from server
  ```
- **根因（实测核对 `/app/packages/api/build/opamp/controllers/opampController.js` 与 `/etc/otel/supervisor-data/effective.yaml`）**：在 MongoDB 中尚未创建 Team 且未设置 `INGESTION_API_KEY` 环境变量时，OpAMP 下发给 `otelcontribcol` 的 `service.pipelines.traces.receivers` 仅为 `['nop']`，`otlp/hyperdx` 未接入任何 pipeline。
- **未建 Team 中间状态的鉴权细节（实测，限定场景）**：仅传 `-e INGESTION_API_KEY=...` 引导启动、**但尚未在 UI 建 Team** 的中间引导状态下，`otlp/hyperdx` 会接入 pipeline 并监听 4317/4318，但由于 `teams[0]?.collectorAuthenticationEnforced` 为 `undefined`，OpAMP **不会挂载 `bearertokenauth/hyperdx` 扩展**——实测此时不带任何 `Authorization` header 的 OTLP 请求同样返回 `HTTP 200` 并成功写入 ClickHouse。**限定**：这仅发生在“只设 key 不建 Team”的引导中间状态；完成建 Team 后开启 `collectorAuthenticationEnforced` 的鉴权行为未测（见局限 3），不可外推为“ClickStack 不校验 OTLP 鉴权”。

### 发现 2：ClickHouse `default.otel_traces` 100% 完整保留所有 token 属性且无截断，但全以 `String` 存储，直接 SQL 聚合/比较存在类型陷阱【实测】
- 默认建表脚本（`/etc/otel/schema/seed/00005_otel_traces.sql`）将 `SpanAttributes` 定义为 **`Map(LowCardinality(String), String)`**（`BETA_CH_OTEL_JSON_SCHEMA_ENABLED` 默认关闭）。
- 全部 27 组最小场景与类型探测中，所有 `gen_ai.usage.*`、`llm.token_count.*` 及 Anthropic SDK 私有 TTL 字段（`anthropic.usage.cache_creation.ephemeral_1h_input_tokens`、`ephemeral_5m_input_tokens`）键值 **100% 原样保留**，无丢字段、无截断（甚至 18 MiB 单属性与 20 MiB 请求体、25.5 KB 中文/Emoji 均逐字节无损）。
- **全类型字符串化实测**：OTLP `intValue` (`1937`, `9007199254740993`) → `"1937"`, `"9007199254740993"`；`doubleValue` (`0.008901`) → `"0.008901"`；`boolValue` (`true`) → `"true"`；`arrayValue` → `'["end_turn","stop"]'`；`kvlistValue` → `'{"ephemeral_1h":1900,"ephemeral_5m":0}'`。
- **直接 SQL 陷阱（实测）**：
  - 直接汇总会报类型错误：
    ```text
    Code: 43. DB::Exception: Received from localhost:9000. DB::Exception: Illegal type String of argument for aggregate function sum. (ILLEGAL_TYPE_OF_ARGUMENT)
    ```
  - 直接比较会走字典序：`SELECT '900' > '2006'` 返回 **`1`**（真）。编写 ClickHouse SQL 统计 LLM 用量时，必须对每个 `SpanAttributes['...']` 显式套 `toInt64OrZero(...)` 或 `toFloat64OrZero(...)`。

### 发现 3：ClickStack 2.47.0 内置 `/llm` 看板不识别 OTel 规范名 `gen_ai.usage.cache_write.input_tokens`，也不识别 OpenLLMetry 0.55+ 的 `gen_ai.usage.cache_creation.input_tokens`，Anthropic 缓存写入成本被低估至 0.840×【实测：按 `/llm` 前端产物中的 SQL 在 ClickHouse 上执行，未经浏览器渲染】
- 从容器内 `/app/packages/app/packages/app/.next/static/chunks/pages/llm-befd3ebcb575a29c.js` 读出 ClickStack `/llm` 解析 `cacheWriteInputTokens` 的完整键列表为：
  ```js
  ["gen_ai.usage.cache_creation_input_tokens", "llm.token_count.prompt_details.cache_write",
   "ai.usage.inputTokenDetails.cacheWriteTokens", "cache_write_tokens", "cache_creation_tokens"]
  ```
- **双重遗漏**：列表中只有旧版下划线写法 `gen_ai.usage.cache_creation_input_tokens`（OpenLLMetry ≤ 0.50.1）与 OpenInference 的 `llm.token_count.prompt_details.cache_write`，**既漏掉了 OTel GenAI 规范名 `gen_ai.usage.cache_write.input_tokens`（Anthropic SDK 2.x 原生 span 发出），也漏掉了 OpenLLMetry 0.55.0–0.63.1 改名后的点号写法 `gen_ai.usage.cache_creation.input_tokens`**。
- **ClickHouse SQL A/B 对照实测（执行前端产物 SQL）**（同一组 Anthropic 缓存写入：base=37, cache_write=1900, output=111，真值 `$0.008901`）：
  - `gen_ai.usage.cache_write.input_tokens`（OTel 规范 / Anthropic SDK 原生）→ `cs_cache_write_input_tokens = 0`，估算成本 **`$0.007476`**（**0.840×**，缓存写被按 $3/M 基础输入价算，而非 $3.75/M）
  - `gen_ai.usage.cache_creation.input_tokens`（OpenLLMetry 0.63.1）→ `cs_cache_write_input_tokens = 0`，估算成本 **`$0.007476`**（**0.840×**）
  - `gen_ai.usage.cache_creation_input_tokens`（旧下划线名）→ `cs_cache_write_input_tokens = 1900`，估算成本 **`$0.008901`**（**1.000×**）
  - `llm.token_count.prompt_details.cache_write`（OpenInference）→ `cs_cache_write_input_tokens = 1900`，估算成本 **`$0.008901`**（**1.000×**）
- **1 小时缓存写入同样不支持（实测：执行前端产物 SQL）**：内置价格表 `Y` 无 1h TTL 单价，`/llm` 不读取 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens`。`create/cache_write_1h` 下，OpenInference 被按 5m 价算成 `$0.008901`（**0.676×** vs 真值 `$0.013176`），Anthropic SDK 原生单条 span 更是被按基础输入价算成 `$0.007476`（**0.567×**）。

### 发现 4：重复 span 在 ClickHouse `MergeTree` 与 `/llm` 看板均不去重（2× 重复计数）【实测（按 `/llm` 前端产物 SQL 在 ClickHouse 执行，未经浏览器渲染）+ 推算】
- **语义重复（Anthropic SDK 2.15.0 + OpenLLMetry 0.63.1，#1）**：无论是不同 trace（无外层 span）还是同一 trace 下的兄弟 span（`TRACECHECK_OUTER_SPAN=1`），ClickHouse 均原样存入 2 行。ClickStack `/llm` 的 `eI` 聚合公式仅在「同 `ServiceName` 存在自带 `gen_ai.usage.cost` / `llm.cost.total` / `cost_usd` 的 span」时才只统计带 cost 的 span；而 Anthropic SDK 与 OpenLLMetry 都不报 cost 属性，因此 `/llm` **将两份用量与成本全部累加**：
  - `create/thinking`：**`$0.024174` vs `$0.012087`（2.000×）**
  - `create/cache_read`：**`$0.005154` vs `$0.002587`（1.992×）**（2× 叠加漏认 13 个 cache_write）
  - `create_stream/cumulative`：**`$0.005169` vs `$0.002587`（1.998×）**（再叠加 OpenLLMetry #2 的 +1 output token）
  - `create/cache_write`：**`$0.014952` vs `$0.008901`（1.680×）**（2× 叠加 0.840× 低估）
- **服务级 `eI` 逻辑的潜在副作用（实测 A/B SQL + 推算）**：A/B 实测证实，同一 `ServiceName` 下若有 1 条带 `gen_ai.usage.cost` 和 1 条不带 cost 的 span，`eI` 会将不带 cost 的 span 过滤掉（`ei_calls=1`）。【推算】若同一微服务内混用「报 cost 的 LLM 路径」与「不报 cost 的 LLM 路径」（例如部分调用走带成本头的网关、部分直连 SDK），`/llm` 看板会把后者所有调用的 token 与成本完全忽略。
- **附注（ClickHouse `MergeTree` 通用行为，与 LLM 成本关系较小，实测）**：用两次 HTTP POST 发送 `TraceId`、`SpanId` 与全部字段完全一致的 span，ClickHouse `otel_traces`（`ENGINE = MergeTree`）直接存成 2 行，不做协议级去重（与 Jaeger 内存存储不同）。

### 发现 5：OpenAI 与 Gemini 的缓存包含语义与 reasoning token 在 ClickStack `/llm` 中均计价准确，不触发 Langfuse #14 重复收费【实测（按 `/llm` 前端产物 SQL 在 ClickHouse 执行，未经浏览器渲染）+ 推算】
- 【实测（执行前端产物 SQL）】OpenAI `chat/cached`、`chat/reasoning` 与 Gemini `generate/thinking` 在 `openllmetry` 和 `openinference` 两个插桩栈下，ClickStack `/llm` SQL 算出的 token 与成本均与真值 **1.000× 精确一致**（`$0.003348`、`$0.009150`）。
- 原因：`costUsd` 公式仅对 `uncachedInputTokens`、`cachedInputTokens`、`cacheWriteInputTokens`、`outputTokens` 计价，**不把 `reasoningTokens` 额外叠加计费**，同时能识别 OpenLLMetry 的非规范键 `gen_ai.usage.reasoning_tokens` 用于展示；对缓存包含语义用 `if(cached + cache_write > input, input + cached + cache_write, input)` 启发式判定，正确识别 OpenAI/Gemini/OpenInference 的包含语义。
- 【推算（未实测，正面结论）】从同一公式 `if(u + d > i, i + u + d, i)` 推导，对于 OpenLIT 风格不含缓存的 exclusive 输入（如 `input=41, cache_read=1900`，满足 `cached > input`），ClickStack `/llm` 会将其**正确识别为“不含缓存”**并加回缓存部分，因此 README #18 的问题在缓存命中场景下不会在 ClickStack `/llm` 出现（不同于 OpenObserve 的 `0.952×`）。
- 【推算（未实测，边界）】相反，在 exclusive 语义且恰好 `cached + cache_write <= input` 时（例如 `input=2000, cached=100` 的未合并格式），启发式会误判为包含语义，导致少算 `effectiveInputTokens` 并错误扣减 `uncachedInputTokens`。

### 发现 6：内置 OTel Collector 默认接收上限为 gRPC 4 MiB / HTTP 20 MiB，批量累积超限整批静默丢失、gzip 无效、服务端 0 报错日志【实测】
- `otelcol-hyperdx 0.165.0` 的 `otlp/hyperdx` receiver 未覆写大小上限，完全继承 OTel Collector 默认值：
  - **OTLP/gRPC 精确上限 `4,194,304 B`（4 MiB）**：`4,194,304 B` 成功入库；`4,194,305 B` 立即拒绝：
    - 无压缩：`StatusCode.RESOURCE_EXHAUSTED: grpc: received message larger than max (4194305 vs. 4194304)`
    - 开启 gzip：`StatusCode.RESOURCE_EXHAUSTED: grpc: received message after decompression larger than max 4194304`
  - **OTLP/HTTP 精确上限 `20,971,520 B`（20 MiB）**：`20,971,520 B` 返回 `HTTP 200 {"partialSuccess":{}}` 且完整入库；`20,971,521 B`（即使 gzip 压缩到 `20,721 B`）返回 `HTTP 400`：
    - 服务端响应体：`{"code":3,"message":"http: request body too large"}`
    - OTel Python HTTP exporter 日志：`Failed to export spans batch code: 400, reason: Bad Request`
- **大载荷与批量累积后果（实测）**：
  - 单大 span `payload/text_8m` 走 gRPC：`SimpleSpanProcessor` 丢失大 span（OpenInference `2/3`、OpenLLMetry `5/6`）且客户端重试阻塞至 `8.4–8.7 s`；`BatchSpanProcessor` **整批全丢（`0/3`、`0/6`）**；改走 HTTP 则全部完整入库且无截断。
  - 批量中等 prompt 累积（默认 `BatchSpanProcessor`）：OpenInference `10 × 250 KiB` 走 gRPC（约 `5.14 MB`）无论是否开 gzip 均 **0/10 整批丢弃**；OpenLLMetry `10 × 250 KiB`（~2.56 MB）通过（20/20），但 `20 × 250 KiB`（~5.15 MB）**0/40 整批丢弃**；OpenInference `45 × 250 KiB`（~23.08 MB）走 HTTP 无论是否开 gzip 均 **0/45 整批丢弃**。
- **服务端完全静默（实测）**：默认 `HYPERDX_LOG_LEVEL=error`、`CLICKHOUSE_LOG_LEVEL=error` 下，上述所有被拒的 gRPC 与 HTTP 请求在 `/var/log/otel-collector.log`（除每 30 秒一次的 OpAMP 心跳外）、`/var/log/clickhouse.log`、`docker logs` 中均产生 **0 行报错日志**。

---

## 4. 测试局限（Limits of the test）

1. **未通过浏览器注册登录操作 `/llm` Web UI**：遵守测试规范（不注册账号），未创建 HyperDX Team 并在浏览器打开 `/llm` 渲染页面；但直接从容器内运行的生产构建 `/app/packages/app/packages/app/.next/static/chunks/pages/llm-befd3ebcb575a29c.js` 完整提取了 SQL 生成表达式与内置价格表，并在本机 ClickHouse 实例上直接执行验证了每一个场景。
2. **未测试 `BETA_CH_OTEL_JSON_SCHEMA_ENABLED=true` 模式**：ClickStack 默认关闭 JSON 列模式，使用 `Map(LowCardinality(String), String)`；开启实验性 ClickHouse JSON 列类型后的数值类型保留与 `/llm` 查询路径未实测。
3. **未测试创建 Team 后开启 `collectorAuthenticationEnforced=true` 的 OTLP 鉴权**：仅实测了默认零参数启动（OTLP 端口未监听）与仅传 `INGESTION_API_KEY`（未强制校验 header）两种无需注册账号的形态。
4. **未测试 ClickHouse 写入高并发与 5 秒导出超时边界**：`exporters.clickhouse.timeout` 默认为 `5s`，`batch.send_batch_size` 为 `10000`；单条 18–20 MiB span 在本地单机低负载下可于超时内成功入库，但高吞吐并发下大 batch 写入 ClickHouse 是否触发 `5s` timeout 或 `memory_limiter`（1500 MiB）丢弃未实测。
5. **跳过 OpenLIT**：按 `PROTOCOL.md` 跳过需 `--override` 的 OpenLIT 环境。
6. **未修改默认 Collector 配置复测**：未测通过 `CUSTOM_OTELCOL_CONFIG_FILE` 调大 `max_recv_msg_size_mib` / `max_request_body_size` 后的上限表现（由 OTel Collector 架构可推算调大即可突破接收端限制，下一跳受限于 ClickHouse `max_query_size` / 网络缓冲，未实测）。
