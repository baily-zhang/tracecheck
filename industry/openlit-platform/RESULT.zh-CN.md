[English](RESULT.md) | 中文

# OpenLIT 平台（OpenLIT Platform + OpenLIT SDK）测试结果

> **修订说明**：2026-12-01 已按 `industry/REVIEW-wave2.md` 第 6 节审核意见修订：更正 `40 × 250 KiB` 未超 20 MiB 的事实错误并补入审核复跑的 `45 × 250 KiB` 实测、修正 gRPC 上限“精确探针”措辞、为“服务端不计算成本”补充“默认安装/配置下”限定。

> OpenLIT SDK 同时也是 Grafana Cloud AI Observability 底层采用的一套插桩与语义。本文实测自托管 OpenLIT 平台（官方 Docker Compose：`openlit + clickhouse + nats`）接收 OpenLIT SDK、OpenLLMetry、OpenInference 三个插桩栈发来的 OTLP 流量后，在 ClickHouse 底层存储与 OpenLIT 平台 HTTP API（即 UI 看板）中最终呈现的 span 数、token 数、成本及大载荷接收上限。

---

## 1. 服务、版本与运行方式

- **服务**：OpenLIT Platform 自托管版（官方 Docker Compose 架构：`openlit` + `clickhouse` + `nats`）
- **测试日期**：2026-12-01
- **容器镜像与精确版本（实测）**：
  - OpenLIT 平台：`ghcr.io/openlit/openlit:latest`（应用版本 **`2.2.0`**，对应上游最新 release `openlit-2.2.0`，digest `sha256:ccbd488310746cd6174659435917212856f16aacc0e520e4d78235baec3b7d4e`；容器内集成 Next.js Web/API `client`、Go `otlp-receiver` 与 `openlit-engine`）
  - ClickHouse：`clickhouse/clickhouse-server:24.4.1`（digest `sha256:2e6587b81a267c6152cf2112c3532516424d3eaa36f1b150d5b8847c0e3d5b01`）
  - NATS：`nats:2.10-alpine`（digest `sha256:b83efabe3e7def1e0a4a31ec6e078999bb17c80363f881df35edc70fcb6bb927`）
- **配置与端口映射**（全部限定在独占端口范围 `42400–42599`，容器名前缀 `ind-openlit-platform-`，见 `industry/openlit-platform/docker-compose.yml` 及官方 `assets/`）：
  - OpenLIT UI / HTTP API：`127.0.0.1:42400 -> 3000`
  - OpenLIT OTLP/gRPC：`127.0.0.1:42417 -> 4317`（默认配置，未改任何大小/接收限制）
  - OpenLIT OTLP/HTTP：`127.0.0.1:42418 -> 4318`（默认配置）
  - ClickHouse HTTP / Native：`127.0.0.1:42423 -> 8123`、`127.0.0.1:42490 -> 9000`
  - Mock Provider 端口：Anthropic `42501`（大载荷测试 `42505`）、OpenAI `42502`、Gemini `42503`，全程无真实 API 调用，无账号注册（平台 API 验证复用容器内置种子演示账号 `user@openlit.io` / `openlituser`）。
  - 仅将 `TELEMETRY_ENABLED` 设为 `"false"` 以避免向外部上报匿名统计，其余全部为官方 `docker-compose.yml` 默认值。
- **Python SDK 与插桩包版本（实测）**：
  - OpenLIT SDK：**`openlit==1.45.0`**（依赖声明 `anthropic>=0.42.0,<1.0.0`、`openai>=1.92.0,<3.0.0`）
    - **覆盖最新 SDK 环境**（`uv pip install --override overrides.txt`）：`openlit==1.45.0` + `anthropic==2.15.0` + `openai==3.61.0` + `google-genai==3.6.1` + `opentelemetry-sdk==1.45.2`
    - **默认依赖环境**（无 override，对照被降级后的行为）：`openlit==1.45.0` + `anthropic==0.125.0` + `openai==2.54.0` + `google-genai==3.6.1`
  - OpenLLMetry：`opentelemetry-instrumentation-anthropic==0.63.1`、`opentelemetry-instrumentation-openai==0.63.1`、`opentelemetry-instrumentation-google-generativeai==0.63.1`（配最新 SDK）
  - OpenInference：`openinference-instrumentation-anthropic==3.3.9`、`openinference-instrumentation-openai==0.1.77`、`openinference-instrumentation-google-genai==1.6.7`（配最新 SDK）
- **OpenLIT 价格表来源与实测单价**：
  - **架构特征（默认安装下）**：默认安装下，OpenLIT 平台服务端（`otlp-receiver` / ClickHouse / Next.js API）**不会为不带 `gen_ai.usage.cost` 的 span 补算成本**，完全依赖客户端 SDK 在发 span 前自行拉取 `https://raw.githubusercontent.com/openlit/openlit/main/assets/pricing.json` 并计算写入 `SpanAttributes['gen_ai.usage.cost']`。（平台 UI 支持配置外部价格同步任务，默认未启用，见局限 4。）
  - 实测 `openlit.__helpers.fetch_pricing_info()` 拉取的测试模型单价（换算为 $/1M token）：
    - `claude-sonnet-4-5`：input `$3.00/M`，output `$15.00/M`，cacheRead `$0.30/M`，cacheCreation `$3.75/M`（**无 1 小时缓存写入单价**）
    - `gpt-5`：input `$1.25/M`，output `$10.00/M`，cacheRead `$0.125/M`
    - `gemini-2.5-pro`：input `$1.25/M`，output `$10.00/M`，cacheRead `$0.125/M`，cacheCreation `$1.25/M`

---

## 2. 测试结果总表

> 下表结合 **ClickHouse `openlit.otel_traces` 原始落库属性** 与 **OpenLIT 2.2.0 平台 HTTP API（`/api/metrics/llm/token/time`、`/api/metrics/llm/cost/total`、`/api/metrics/request/total`）隔离实测值**。
>
> 字段缩写：`in` = `gen_ai.usage.input_tokens`；`cr` = `cache_read`；`cw` = `cache_write` 或 `cache_creation`；`1h` = 1 小时缓存写入明细；`out` = `gen_ai.usage.output_tokens`；`reas` = reasoning/thinking；`tot` = OpenLIT 平台聚合的 `totaltokens`（读 `gen_ai.usage.total_tokens` / `gen_ai.client.token.usage`，无则记 0）。`—` 表示未记录该字段。

### 2.1 Anthropic（模型 `claude-sonnet-4-5`）

| 场景 | 插桩栈 | 发送/存储 span | ClickHouse 落库 token (`in/cr/cw/1h/out/reas/tot`) | 平台 API 展示 (`prompt/comp/total`) | 真值 token (`in/cr/cw/1h/out/reas/tot`) | 平台成本 (`gen_ai.usage.cost`) | 真值成本 | 结论 |
|---|---|---:|---|---|---|---|---:|---|
| `create/cache_write` | `openlit`（最新 SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`） | 1 / 1 | `37 / 0 / 1900(creation) / — / 111 / — / 148(client)` | `37 / 111 / 148` | `1937 / 0 / 1900 / 0 / 111 / 0 / 2048` | `$0.008901` | `$0.008901` | ❌ **发现 #18 实证**：成本对，但平台输入/总 token 仅显示 **37 / 148**（真值 1937 / 2048，缺 98.1% 输入） |
| `create/cache_read` | `openlit`（最新 SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`） | 1 / 1 | `41 / 1900 / 13(creation) / — / 123 / — / 164(client)` | `41 / 123 / 164` | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | `$0.00258675` | `$0.00258675` | ❌ **发现 #18 实证**：成本对，但平台输入/总 token 仅显示 **41 / 164**（0.021× / 0.079×），看板自相矛盾 |
| `create_stream/cumulative` | `openlit`（最新 SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`） | 1 / 1 | `41 / 1900 / 13(creation) / — / 123 / — / 164(client)` | `41 / 123 / 164` | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | `$0.00258675` | `$0.00258675` | ❌ 同上（流式输出无 +1，但 input/total 不含缓存） |
| `create_stream/output_only` | `openlit`（最新 SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`） | 1 / 1 | `41 / 0 / 0 / — / 123 / — / 164(client)` | `41 / 123 / 164` | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | `$0.001968` | `$0.00258675` | ❌ 旧流式格式丢全部缓存，成本 **0.761×**，input 仅 41 |
| `create/thinking` | `openlit`（最新 SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`） | 1 / 1 | `29 / 0 / 0 / — / 800 / — / 829(client)` | `29 / 800 / 829` | `29 / 0 / 0 / 0 / 800 / 650 / 829` | `$0.012087` | `$0.012087` | ⚠️ 成本与总输出对；不记录 reasoning 字段 |
| `create/cache_write_1h` | `openlit`（最新 SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`） | 1 / 1 | `37 / 0 / 1900(creation) / — / 111 / — / 148(client)` | `37 / 111 / 148` | `1937 / 0 / 1900 / 1900 / 111 / 0 / 2048` | `$0.008901` | `$0.013176` | ❌ 1h 按 5m 计价（**0.676×**）+ input/total 缺缓存 |
| `create/cache_write_mixed` | `openlit`（最新 SDK 2.15 + `ANTHROPIC_OPEN_TELEMETRY=false`） | 1 / 1 | `37 / 0 / 1900(creation) / — / 111 / — / 148(client)` | `37 / 111 / 148` | `1937 / 0 / 1900 / 1500 / 111 / 0 / 2048` | `$0.008901` | `$0.012276` | ❌ 全部按 5m 计价（**0.725×**）+ input/total 缺缓存 |
| `create/cache_read` | `openlit`（最新 SDK 2.15，**默认开启 SDK tracing**） | **2 / 2**（父子） | OpenLIT:`41/1900/13/—/123/—/164` + SDK:`1954/1900/13/—/123/—/—` | `1995 / 246 / 164`（req=2） | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | `$0.00258675` | `$0.00258675` | ❌ **#17+#18 畸变**：req 2×、comp 2×(246)、prompt 1.021×(1995)、**total 仅 164（小于 prompt 与 comp！）**；cost 碰巧 1.00× |
| `create/cache_read` | `openlit`（**默认降级 SDK 0.125.0**） | **2 / 2**（含 `httpx POST`） | OpenLIT:`41/1900/13/—/123/—/164` + `httpx POST`:空 | `41 / 123 / 164`（**req_llm=2**） | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | `$0.00258675` | `$0.00258675` | ❌ 无 SDK 重复，但 `httpx POST` 子 span 让 LLM 请求数翻倍（2×），且仍有 #18 |
| `create/cache_write` | `openllmetry`（最新 SDK 2.15） | **2 / 2** | OpenLLMetry:`1937/0/1900/—/111/—/2048` + SDK:`1937/0/1900/—/111/—/—` | `3874 / 222 / 2048`（合计规律） | `1937 / 0 / 1900 / 0 / 111 / 0 / 2048` | **`$0`** | `$0.008901` | ❌ **平台不计成本（$0）** + 2× 重复 span（`prompt+comp > total`） |
| `create/cache_read` | `openllmetry`（最新 SDK 2.15） | **2 / 2** | OpenLLMetry:`1954/1900/13/—/123/—/2077` + SDK:`1954/1900/13/—/123/—/—` | `3908 / 246 / 2077`（合计规律） | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | **`$0`** | `$0.00258675` | ❌ **成本 $0** + 2× 重复 span |
| `create_stream/cumulative` | `openllmetry`（最新 SDK 2.15） | **2 / 2** | OpenLLMetry:`1954/1900/13/—/124/—/2078` + SDK:`1954/1900/13/—/123/—/—` | `3908 / 247 / 2078` | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | **`$0`** | `$0.00258675` | ❌ **成本 $0** + 2× 重复 + 流式 +1 |
| `create/thinking` | `openllmetry`（最新 SDK 2.15） | **2 / 2** | OpenLLMetry:`29/0/0/—/800/—/829` + SDK:`29/0/0/—/800/650/—` | `58 / 1600 / 829` | `29 / 0 / 0 / 0 / 800 / 650 / 829` | **`$0`** | `$0.012087` | ❌ **成本 $0** + 2× 重复 |
| `create/cache_write_1h` | `openllmetry`（最新 SDK 2.15） | **2 / 2** | OpenLLMetry:`1937/0/1900/—/111/—/2048` + SDK:`1937/0/1900/1900/111/—/—` | `3874 / 222 / 2048` | `1937 / 0 / 1900 / 1900 / 111 / 0 / 2048` | **`$0`** | `$0.013176` | ❌ **成本 $0** + 2× 重复 |
| `create/cache_read` | `openllmetry`（`ANTHROPIC_OPEN_TELEMETRY=false`） | 1 / 1 | `1954 / 1900 / 13(creation) / — / 123 / — / 2077` | `1954 / 123 / 2077` | `1954 / 1900 / 13 / 0 / 123 / 0 / 2077` | **`$0`** | `$0.00258675` | ❌ token 全部正确，但 **成本恒为 $0** |
| 全部 5 最小场景 + mixed | `openinference`（最新 SDK 2.15） | 1 / 1（每场景） | 仅存原始 `llm.token_count.*` 属性（未转 `gen_ai.*`） | **`None / None / None`** | 同各场景真值 | **`$0`** | `$0.002587–$0.013176` | ❌ **平台完全不识别 OpenInference 语义**：看板 token 全空、成本全 `$0` |

> 隔离验证补充：`anth_openllmetry_5cases`（含 `cache_write_mixed` 共 6 次调用、12 span）在 OpenLIT API 返回 `req_llm=12, prompt=19496 (2.000×), comp=2759 (2.001×), total=11128 (0.9999× 单份，约为 prompt+comp 的一半), cost=$0`。

---

### 2.2 OpenAI（模型 `gpt-5`）

| 场景 | 插桩栈 | 发送/存储 span | ClickHouse 落库 token (`in/cr/out/reas/tot`) | 平台 API 展示 (`prompt/comp/total`) | 真值 token (`in/cr/out/reas/tot`) | 平台成本 (`gen_ai.usage.cost`) | 真值成本 | 结论 |
|---|---|---:|---|---|---|---|---:|---|
| `chat/cached` | `openlit`（最新 SDK 3.61） | 1 / 1 | `2006 / 1920 / 300 / — / 2306(client)` | `2006 / 300 / 2306` | `2006 / 1920 / 300 / 0 / 2306` | `$0.0033475` | `$0.0033475` | ✅ token 与成本全部精确（正确扣除缓存子集） |
| `chat/reasoning` | `openlit`（最新 SDK 3.61） | 1 / 1 | `120 / 0 / 900 / — / 1020(client)` | `120 / 900 / 1020` | `120 / 0 / 900 / 640 / 1020` | `$0.00915` | `$0.00915` | ⚠️ 成本与总输出对；Chat 路径不记录 reasoning 字段 |
| `chat_stream_usage/cached` | `openlit`（最新 SDK 3.61） | 1 / 1 | `2006 / 1920 / 300 / — / 2306(client)` | `2006 / 300 / 2306` | `2006 / 1920 / 300 / 0 / 2306` | `$0.0033475` | `$0.0033475` | ✅ |
| `chat_stream_no_usage/cached` | `openlit`（最新 SDK 3.61） | 1 / 1 | **`4359 / — / 5 / — / 4364(client)`** | **`4359 / 5 / 4364`** | API 无 usage（tiktoken 1802/2；cached 2006/300） | **`$0.00549875`** | 无 / `$0.0033475` | ❌ **发现 #19 实证**：按 `ceil(len/2)` 捏造 token 并按全价算成 **`$0.00549875`（cached 真值的 1.643×）**，无估算标记 |
| `responses/cached` | `openlit`（最新 SDK 3.61） | 1 / 1 | `2006 / 1920 / 300 / — / 2306(client)` | `2006 / 300 / 2306` | `2006 / 1920 / 300 / 0 / 2306` | `$0.0033475` | `$0.0033475` | ✅ |
| `responses/reasoning` & `responses_stream/reasoning` | `openlit`（最新 SDK 3.61） | 1 / 1 | `120 / 0 / 900 / 640(非规范名) / 1020(client)` | `120 / 900 / 1020` | `120 / 0 / 900 / 640 / 1020` | `$0.00915` | `$0.00915` | ⚠️ 成本与总量对；reasoning 写为非规范键 `gen_ai.usage.reasoning_tokens`（实测补证 README） |
| 全部 9 场景 | `openlit`（默认降级 SDK 2.54.0） | **2 / 2**（含 `httpx POST`） | 同上 + 空 `httpx POST` 子 span | token 同上，但 LLM 请求数翻倍 | 同上 | 同上 | 同上 | ⚠️ 降级 SDK 引入 `httpx` 子 span，导致平台请求数 2× |
| `chat/cached`, `chat/reasoning`, `chat_stream_no_usage/cached` | `openllmetry`（最新 SDK 3.61） | 1 / 1（每场景） | `cached: 2006/1920/300/0/2306`；`reasoning: 120/0/900/640/1020`；`no_usage: 空` | 3 场景合计（含 `async_chat/cached` 共 4 span）`prompt=4132, comp=1500, total=5632` | 同左 | **`$0`** | `$0.0033475` / `$0.00915` | ❌ token 正常展示，但 **平台成本全为 `$0`** |
| `chat/cached`, `chat/reasoning`, `chat_stream_no_usage/cached` | `openinference`（最新 SDK 3.61） | 1 / 1（每场景） | 仅存原始 `llm.token_count.*` | **`None / None / None`** | 同左 | **`$0`** | `$0.0033475` / `$0.00915` | ❌ **平台完全不识别 OpenInference**：token 全空、成本全 `$0` |

---

### 2.3 Gemini（模型 `gemini-2.5-pro`）

| 场景 | 插桩栈 | 发送/存储 span | ClickHouse 落库 token (`in/cr/out/reas/tot`) | 平台 API 展示 (`prompt/comp/total`) | 真值 token (`in/cr/out/reas/tot`) | 平台成本 (`gen_ai.usage.cost`) | 真值成本 | 结论 |
|---|---|---:|---|---|---|---|---:|---|
| `generate/cached` | `openlit`（最新 SDK 3.6.1） | 1 / 1 | `2006 / 1920 / 300 / — / 2306(client)` | `2006 / 300 / 2306` | `2006 / 1920 / 300 / 0 / 2306` | `$0.0033475` | `$0.0033475` | ✅ 缓存场景正确 |
| `generate/thinking`（含 `stream` / `async_generate` / `async_stream` 4 场景均一致） | `openlit`（最新 SDK 3.6.1） | 1 / 1 | `120 / 0 /` **`260`** `/ 640(reasoning_tokens) /` **`380(client)`** | **`120 / 260 / 380`**（2 次隔离合计 `240/520/760`） | `120 / 0 / 900 / 640 / 1020` | **`$0.00275`**（2 次 `$0.0055`） | `$0.00915` | ❌ **新发现严重漏计费**：640 thinking token 未计入输出与总 token，也完全未计费，成本仅 **0.301×（少算 69.9%）** |
| `generate/thinking`（及 `cached`、`stream`、`async`） | `openinference`（最新 SDK 3.6.1） | 1 / 1 | 仅存原始 `llm.token_count.*`（`prompt=120, completion=900, reasoning=640, total=1020`） | **`None / None / None`** | `120 / 0 / 900 / 640 / 1020` | **`$0`** | `$0.00915` | ❌ **平台不识别 OpenInference**：token 全空、成本全 `$0` |
| `generate/thinking`（及 `cached`、`stream`、`async`） | `openllmetry`（最新 SDK 3.6.1） | 1 / 1 | `120 / 0 / 900 / 640(reasoning_tokens) / 1020` | `120 / 900 / 1020` | `120 / 0 / 900 / 640 / 1020` | **`$0`** | `$0.00915` | ❌ token 正确，但 **平台成本为 `$0`** |

---

### 2.4 OTLP 接收端大载荷、批量与边界测试（OpenLIT 平台默认配置）

| 测试项 | 协议 / 处理器 | 发送 span（载荷规模） | ClickHouse 存储 span | 最大单属性落库字节 | 报错信息 / 容器日志 | 结论 |
|---|---|---:|---:|---:|---|---|
| `payload/text_8m` (`openinference`) | gRPC (`42417`) × Simple / Batch | 3（单 span 16,018,295 B） | **3 / 3** | 8,008,928 B（零截断） | 无 / 无 | ✅ 远高于 OTel Collector 默认 4 MiB gRPC 上限 |
| `payload/text_8m` (`openinference`) | HTTP (`42418`) × Simple / Batch | 3（单 span 16,018,296 B） | **3 / 3** | 8,008,928 B（零截断） | 无 / 无 | ✅ |
| `payload/text_8m` (`openlit`) | gRPC / HTTP × Simple / Batch | 3（单 span 8,017,996 B） | **3 / 3** | 8,008,886 B（零截断） | 无 / 无 | ✅ |
| `10 × 250 KiB` (`openinference`) | gRPC / HTTP × Batch | 10（总 5,128,960 B） | **10 / 10** | 无截断 | 无 / 无 | ✅ 不触发 Collector #22 4 MiB 整批丢弃 |
| `10 × 250 KiB` / `20 × 250 KiB` (`openlit`) | gRPC / HTTP × Batch | 10（2.57 MB）/ 20（5.13 MB） | **10 / 20** | 无截断 | 无 / 无 | ✅ |
| `40 × 250 KiB` (`openinference`) | HTTP (`42418`) × Batch | 40（总 20,515,880 B < 20 MiB） | **40 / 40** | 无截断 | 无 / 无 | ✅ 全部入库（注：20,515,880 B 未达 20 MiB = 20,971,520 B） |
| `45 × 250 KiB` (`openinference`) | HTTP (`42418`) × Batch | 45（23,080,311 B，约 23.1 MB > 20 MiB） | **45 / 45** | 无截断 | 无 / 无（审核补测实测） | ✅ **大于 OTel Collector 默认 20 MiB HTTP 上限，全部入库** |
| 逐字节精确边界探针（HTTP） | HTTP (`42418`) | 33,554,432 B vs 33,554,433 B | 32 MiB 通过 / +1 B 被拒 | — | 客户端 `HTTP 413: 'payload too large'`；**容器日志 0 行** | ⚠️ 默认硬上限精确为 **32 MiB**，服务端静默拒绝 |
| 上限探测（gRPC） | gRPC (`42417`) | 31 MiB vs 33 MiB 单 span | 31 MiB 通过 / 33 MiB 被拒 | — | 客户端 `StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (34603338 vs. 33554432)`；**容器日志 0 行** | ⚠️ 默认上限 **32 MiB**（取自服务端错误信息 `vs. 33554432`，仅 HTTP 做了逐字节边界探针），服务端静默拒绝 |
| 父子嵌套双 `gen_ai.usage.*` + `cost`（#20 对照） | HTTP (`42418`) | 2（父子同 trace） | 2 / 2 | — | API `prompt=4012, comp=600, total=4612, cost=$0.006695`（**2.000×**） | ❌ 平台不做父子去重 |
| 客户端离网 / 无法读取 `pricing.json` | HTTP (`42418`) | 1（`gpt-5` cached） | 1 / 1 | — | ClickHouse `gen_ai.usage.cost = 0`，API 成本 **`$0`** | ❌ 成本计算完全依赖客户端联网拉 GitHub |

---

## 3. 核心发现（Findings）

1. **发现 #18 在 OpenLIT 平台中的最终形态：成本与 Token 看板彻底分裂，且叠加最新 Anthropic SDK（#17）后出现「Total < Prompt」的荒谬汇总（实测）**
   - **纯 OpenLIT SDK（关闭 SDK 原生 tracing 或旧 SDK 0.125）**：以 `create/cache_read`（真值输入 1954、输出 123、总计 2077、成本 `$0.00258675`）为例，OpenLIT SDK 本地算成本时把 `cache_read`（1900）和 `cache_creation`（13）都加进去了，因此写入 `gen_ai.usage.cost = 0.00258675`（精确 1.000×）；但它写入 span 的 `gen_ai.usage.input_tokens` 只有 **41**、`gen_ai.client.token.usage` 只有 **164**。OpenLIT 2.2.0 平台看板直接读取这两个属性，于是向用户展示 **`prompttokens = 41`（0.021×，漏 97.9%）、`completiontokens = 123`、`totaltokens = 164`（0.079×）、`cost = $0.00258675`**——164 个 token 对应 `$0.00258675`（折合单价 $15.77/M），token 面板与账单面板彼此矛盾。`create/cache_write` 同理（输入显示 37/1937，总计 148/2048，成本 `$0.008901`）。
   - **叠加最新 `anthropic==2.15.0` 的 SDK 原生 span 重复（#17 + #18）**：一次 `create/cache_read` 调用产生 2 个父子 span（OpenLIT 根 span：`in=41, out=123, client_tot=164, cost=0.00258675`；Anthropic SDK 子 span：`in=1954, out=123`，无 `total_tokens` 亦无 `cost`）。OpenLIT 平台不做父子去重且对 `totaltokens` 不做 `in+out` 兜底，最终在平台 API 中呈现：**`total_requests = 2`（2.00×）、`prompttokens = 1995`（41+1954，1.021×）、`completiontokens = 246`（2.000×）、`totaltokens = 164`（0.079×，竟比 prompt 和 completion 各自都小！）**，而 `total_usage_cost` 因 SDK 原生 span 没带 `cost` 属性碰巧维持 `$0.00258675`（1.000×）。

2. **发现 #19 在 OpenLIT 平台中的最终形态：无 usage 流式调用不仅捏造 2.42× 输入 token，还会据此算出 1.64× 的伪造账单并混入真实总成本（实测）**
   - 在 `openai / chat_stream_no_usage/cached`（不设 `stream_options.include_usage`，API 返回零 usage）下，OpenLIT SDK 用 `ceil(len(text)/2)` 估算 `gen_ai.usage.input_tokens = 4359`（实际 tiktoken `o200k_base` 为 1802，**2.42×**）、`output_tokens = 5`（实际 2，**2.50×**）、`gen_ai.client.token.usage = 4364`，并进一步按 `gpt-5` 未缓存全价算出 **`gen_ai.usage.cost = 0.00549875`**（`4359 × $1.25/M + 5 × $10/M`，为实际缓存命中真值 `$0.0033475` 的 **1.643×**）。
   - OpenLIT 平台原样入库并在 `/api/metrics/llm/cost/total`、`/api/metrics/llm/token/time` 直接计入真实总成本与总 token，ClickHouse 与 API 中**没有任何字段标明这是估算值**。

3. **新发现（高危）：OpenLIT SDK 漏计 Gemini thinking token（`thoughtsTokenCount`），导致 `gemini-2.5-pro` 思考调用在 OpenLIT 平台少算 69.9% 成本与 62.7% 总 token（实测）**
   - Gemini 的 `usageMetadata.candidatesTokenCount` **不包含** `thoughtsTokenCount`（见 README Gemini 一节），但两者同按输出单价 `$10/M` 计费。
   - 实测 `openlit==1.45.0` 的 `google_ai_studio/utils.py`（L549–550, L621–629, L717–720）直接将 `candidates_token_count`（260）赋给 `output_tokens`，而把 `thoughts_token_count`（640）仅写入非规范属性 `gen_ai.usage.reasoning_tokens`，既没有加进 `gen_ai.usage.output_tokens` / `gen_ai.client.token.usage`，也没有传入 `get_chat_model_cost()`。
   - 最终在 OpenLIT 平台（`generate/thinking`、`stream/thinking`、`async_generate/thinking`、`async_stream/thinking` 四个场景全部一致）：输出 token 显示 **260**（真值 900，**0.289×**），总 token 显示 **380**（真值 1020，**0.373×**），成本仅 **`$0.00275`**（真值 `$0.00915`，**0.301×，漏计 69.9%**）。
   - **推算（inferred）**：由于 Grafana Cloud AI Observability 复用同一套 OpenLIT SDK 语义与插桩代码，使用 OpenLIT 插桩的 Gemini 推理模型在 Grafana 侧也将遭遇同样的输出 token 与成本严重低估。

4. **默认安装下，OpenLIT 平台服务端不会为不带 `gen_ai.usage.cost` 的 span 补算成本，且不兼容 OpenInference：非 OpenLIT SDK 接入时成本恒为 `$0`，OpenInference 连 token 看板也全部归零（实测）**
   - 实测 ClickHouse `otel_traces` 与 `/api/metrics/llm/cost/total`：默认安装下，`otlp-receiver` 只原样持久化 OTLP span，**不会为不带 `gen_ai.usage.cost` 的 span 补算成本**（平台 UI 中可配置外部价格同步任务，默认未启用且未测，见局限 4）。凡是不自带 `gen_ai.usage.cost` 的插桩（实测 `openllmetry`、Anthropic SDK 原生 span、`openinference` 全部 3 家 provider）在默认安装的 OpenLIT 平台中成本**一律为 `$0`**。
   - 对 `openinference`（使用 `llm.token_count.*`、`llm.model_name`）：span 虽落库到 `otel_traces` 并被计入 `/api/metrics/request/total`，但 OpenLIT 平台 SQL 仅认 `gen_ai.usage.*` / `gen_ai.client.token.usage`，导致 OpenInference 在 `/api/metrics/llm/token/time` 与 `/api/metrics/llm/token/request/average` 全返回 **`None`**，在 `/api/metrics/request/config` 中甚至不被列为 LLM `applicationNames`。
   - 即便使用 OpenLIT SDK，如果应用运行在离线/受限网络环境无法访问 `https://raw.githubusercontent.com/openlit/openlit/main/assets/pricing.json` 且未提供有效本地 `pricing_json`（实测 `openlit_unreachable_pricing_json`），SDK 会静默写入 `gen_ai.usage.cost = 0`，平台总成本归零且无任何界面告警。

5. **Anthropic 1 小时缓存写入按 5 分钟价计费（#8），旧流式格式丢失全部缓存（实测）**
   - OpenLIT `pricing.json` 中 `claude-sonnet-4-5` 只有 `cacheCreationPrice: 0.00375`（5m 价），无 1h 价；SDK 亦不解析 `cache_creation.ephemeral_1h_input_tokens`。实测 `create/cache_write_1h` 报 `$0.008901`（真值 `$0.013176`，**0.676×**），`create/cache_write_mixed` 报 `$0.008901`（真值 `$0.012276`，**0.725×**）。
   - 在旧版 `create_stream/output_only` 流式格式下，OpenLIT SDK 将 `cache_read` 与 `cache_creation` 全部覆盖为 `0`，导致成本从 `$0.00258675` 跌至 `$0.001968`（**0.761×**）。

6. **平台聚合不做父子去重，且 `openlit.init()` 在默认降级旧 SDK（`anthropic 0.125.0` / `openai 2.54.0`）下自动插桩 `httpx` 会使 LLM 请求数翻倍（实测）**
   - **父子双 span 不去重（#20）**：同一 trace 内父子两个 span 均带 `gen_ai.usage.*` 与 `gen_ai.usage.cost` 时，OpenLIT 平台直接求和，返回 `prompt=4012, comp=600, total=4612, cost=$0.006695`（**2.000×**）。
   - **降级旧 SDK（`0.125.0` / `2.54.0`）的隐藏副作用（注：仅出现在旧 SDK 环境，wave 2 审核未单独复跑此条）**：在不加 `--override` 的默认安装环境（`anthropic==0.125.0`、`openai==2.54.0`，底层仍用 `httpx` 而非 `httpx2`）下，`openlit.init()` 会自动启用 `opentelemetry-instrumentation-httpx`，为每次 LLM 调用额外产生 1 个子 span `POST`。实测 `/api/metrics/request/total`（`operationType="llm"`）将这个 `httpx POST` span 也算作了 LLM 请求，导致 `total_requests` 变成 **2×**（虽不影响 token 与 cost，但会拉低「平均单次请求成本/token」等均值指标）。
   - **OpenAI reasoning 行为补证**：OpenLIT SDK 在 `chat/reasoning` 下不写任何 reasoning 字段；在 `responses/reasoning` 和 `responses_stream/reasoning` 下写入非规范字段 `gen_ai.usage.reasoning_tokens = 640`（实测补证 README 未测注记），但总输出（900）与成本（`$0.00915`）正确。

7. **内置 Go `otlp-receiver` 默认接收上限为双协议 32 MiB（优于 OTel Collector 默认 4 MiB / 20 MiB），无属性截断，但超限时服务端日志同样完全静默（实测）**
   - 协议必测的 `payload/text_8m`（OpenInference 16.0 MB、OpenLIT 8.0 MB，gRPC & HTTP，Simple & Batch）和 `10 × 250 KiB` / `20 × 250 KiB` / `40 × 250 KiB`（20.5 MB，未超 20 MiB）以及审核补测的 **`45 × 250 KiB`（23,080,311 B，约 23.1 MB > 20 MiB，45/45 入库）** 批量全部 100% 完整写入 ClickHouse，无任何截断（8,008,928 B 属性原样存储）。
   - 上限探测确认：HTTP `4318` 经逐字节边界探针确认默认硬上限精确为 **`33,554,432` 字节（32 MiB）**（超出返回 `HTTP 413: 'payload too large'`）；gRPC `4317` 默认上限同样为 **32 MiB**（取自服务端错误信息 `StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (34603338 vs. 33554432)`，测试探测 31 MiB 通过 / 33 MiB 被拒，未做逐字节边界探针）。
   - **服务端静默**：上述 413 与 `RESOURCE_EXHAUSTED` 拒绝在 `ind-openlit-platform-openlit` 容器日志中均产生 **0 行** error/warn 记录，运维侧仅看服务端日志无法察觉丢包。

---

## 4. 测试局限（Limits of the test）

1. **未测 OpenLIT UI 浏览器前端渲染**：所有平台展示值均通过直接调用 OpenLIT 2.2.0 Next.js 后端 REST API（`/api/metrics/llm/cost/total`、`/api/metrics/llm/token/time`、`/api/metrics/llm/token/request/average`、`/api/metrics/request/total`、`/api/metrics/request`、`/api/metrics/request/trace/<id>`）及直查 ClickHouse 取得，未用真实浏览器打开前端页面验证图表视觉渲染。
2. **未测 OTLP Metrics 管道与定时 Rollup**：主测试遵循 `run_case.py`（`disable_metrics=True`）走 Traces 管道；虽通过 `native_openlit_init_openai_cached` 验证了默认开启 metrics 的 `openlit.init(otlp_endpoint=...)` 在 Traces 看板上的表现一致，但未单独核对 ClickHouse `otel_metrics_*` 表与后台定时 `openlit_llm_rollups` 聚合任务。
3. **未测 LangChain / LangGraph 与并发中断流**：按 `PROTOCOL.md` 最小场景集覆盖了三家原生 SDK（含同步、异步、流式），未测试 OpenLIT SDK 在 LangChain/LangGraph 框架层或 `stream_break` / `stream_fail` 中断流场景下的表现。
4. **未测 OpenLIT 自定义价格表 UI 配置**：OpenLIT 平台支持在 UI 中配置外部 pricing 同步任务（启动日志显示默认 `No auto-pricing configs to restore`），本次仅测试官方 `docker-compose.yml` 开箱默认行为。

---

## 5. 可复现脚本与配置清单

全部文件位于 `industry/openlit-platform/`：
- `docker-compose.yml`：基于官方 `docker-compose.yml` 适配本机独占端口（`42400/42417/42418/42423/42490`）与容器名前缀 `ind-openlit-platform-`。
- `assets/clickhouse-config.xml`、`assets/clickhouse-init.sh`、`assets/nats.conf`：从 `openlit/openlit` `main` 分支拉取的官方初始化配置。
- `overrides.txt`：`uv pip install --override` 覆盖文件（`anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`）。
- `test_backend.py`：启动本地 mock servers（端口 `42501–42503`），运行 Anthropic / OpenAI / Gemini × OpenLIT（覆盖最新 SDK、关闭 SDK tracing、默认降级 SDK）/ OpenLLMetry / OpenInference 全部场景并从 ClickHouse 读回全量属性（输出 `raw_backend.json`）。
- `test_platform_api.py`：使用容器内置种子用户登录 OpenLIT 2.2.0 API 验证全局指标与单 trace 查询（输出 `raw_platform_api.json`）。
- `test_api_isolated.py`：逐组合清空 ClickHouse 后隔离执行，验证 OpenLIT 2.2.0 平台看板 API 返回的精确数字，以及原生 `openlit.init()`、离网 `pricing_json`、父子双 span 去重对照（输出 `raw_api_isolated.json`）。
- `test_payload.py`：测试 OpenLIT `otlp-receiver` 在 gRPC / HTTP × Simple / Batch 下的 `payload/text_8m` 与 `10×/20×/40×250 KiB` 批量表现（输出 `raw_payload.json`）。
- `analyze.py`：格式化汇总 `raw_backend.json` 落库属性的辅助脚本。

复现步骤：
```bash
# 1. 启动 OpenLIT 平台栈
docker compose -p ind-openlit-platform -f industry/openlit-platform/docker-compose.yml up -d --wait

# 2. 构建 OpenLIT 覆盖虚拟环境与默认对比环境
uv venv industry/openlit-platform/_venv_openlit_latest
uv pip install --python industry/openlit-platform/_venv_openlit_latest/bin/python \
  --override industry/openlit-platform/overrides.txt \
  openlit anthropic openai google-genai opentelemetry-sdk \
  opentelemetry-exporter-otlp-proto-http opentelemetry-exporter-otlp-proto-grpc

uv venv industry/openlit-platform/_venv_openlit_default
uv pip install --python industry/openlit-platform/_venv_openlit_default/bin/python \
  openlit anthropic openai google-genai opentelemetry-sdk \
  opentelemetry-exporter-otlp-proto-http opentelemetry-exporter-otlp-proto-grpc

# 3. 运行全量测试与 API / 大载荷验证
python3 industry/openlit-platform/test_backend.py
python3 industry/openlit-platform/test_platform_api.py
python3 industry/openlit-platform/test_api_isolated.py
python3 industry/openlit-platform/test_payload.py

# 4. 清理容器、卷与拉取的镜像
docker compose -p ind-openlit-platform -f industry/openlit-platform/docker-compose.yml down -v
docker rmi ghcr.io/openlit/openlit:latest clickhouse/clickhouse-server:24.4.1 nats:2.10-alpine
```
