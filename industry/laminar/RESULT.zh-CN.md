[English](RESULT.md) | 中文

# Laminar（`lmnr`）自托管测试报告

测试日期：2026-12-01。全部测试在本地运行，不调用真实 Provider API，不注册外部账号。
> **未解决项**：本仓库尚未用真实 Gemini API 验证流式每个 chunk 的 `candidatesTokenCount` 是累计值还是增量；在验证前，发现 3(b) 中“mock 累计语义下多算 1.299×”**不作为已确认 bug 对外发布**。
> **修订说明**：2026-12-01 已按 `industry/REVIEW-wave3.md` 第 3 节审核意见修订：将发现 3 拆分为 (a) 已确认的流式不读 `thoughts_token_count` 与 (b) 依赖 mock 语义的 `candidates` 累加、将 OpenLIT 探针 `0.988×` 降为合理防御而非缺陷、准确写明镜像为 `latest + digest`（源码对照 `v0.3.5`），并明确标注 gRPC 传输与按字节分批的推断范围。

---

## 1. 服务、版本与运行方式

- **服务**：Laminar（开源仓库 `lmnr-ai/lmnr`；实测拉取 `ghcr.io/lmnr-ai/app-server:latest`，digest `sha256:d2457055…`，未必严格等同于 release `v0.3.5`；源码核对基于最新 release `v0.3.5`，发布于 2026-11-27，行为一致）。
- **部署方式**：基于官方轻量版 `docker-compose.yml`（`ENVIRONMENT=LITE`，包含 `postgres`、`clickhouse`、`quickwit`、`frontend`、`app-server`，不含 RabbitMQ），按规范将容器名统一前缀为 `ind-laminar-*`，所有宿主机映射端口限定在 `127.0.0.1:44400–44599`（详见 [`docker-compose.yml`](docker-compose.yml) 与 [`.env`](.env)）：
  - `app-server`：HTTP / OTLP HTTP `44400 -> 8000`，OTLP gRPC `44401 -> 8001`，RT `44402 -> 8002`
  - `frontend`：`44467 -> 5667`（关闭遥测 `LAMINAR_TELEMETRY_DISABLED=true`）
  - `postgres`：`44432 -> 5432`
  - `clickhouse`：HTTP `44423 -> 8123`
  - `quickwit`：`44480 -> 7280`、`44481 -> 7281`
  - Mock Provider 端口：`44501–44512`
- **拉取镜像精确版本与 Digest**：
  - `ghcr.io/lmnr-ai/app-server:latest`（`sha256:d2457055555b49cca9663ae60749c8e671c0866019d97d00e8fe54e4bc2d0656`）
  - `ghcr.io/lmnr-ai/frontend:latest`（`sha256:a8b845c33f2c4fed7bdbe0a37237f75133e271a080fed473c2a74fe265be1e96`）
  - `postgres:16`（`sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a`）
  - `clickhouse/clickhouse-server:26.5`（`sha256:84d05b9c205e8de9d8e471fc8fbb3aaf0c07a8bec1bd57ac3a4a4ac2399abe38`）
  - `quickwit/quickwit:v0.9.1`（`sha256:3e0f079eb57dd5563f36a457e9a7a2963ff882316d6c77e3180ac3c59767a68f`）
- **鉴权初始化（无需注册账号）**：Laminar 的 OTLP/HTTP（`POST /v1/traces`）和 OTLP/gRPC（`TraceService/Export`）均要求 `Authorization: Bearer <project_api_key>`，后端对原始密钥做 **SHA3-256**（`app-server/src/project_api_keys/mod.rs`）后查 Postgres `project_api_keys.hash`。测试脚本直接在本地 Postgres 插入测试 `workspaces`、`projects` 和 `project_api_keys` 记录。
- **默认载荷限制（启动日志实测）**：
  - `INFO app_server: HTTP payload limit: 5242880`（5 MiB，环境变量 `HTTP_PAYLOAD_LIMIT`）
  - `INFO app_server: GRPC payload limit: 26214400`（25 MiB，环境变量 `GRPC_PAYLOAD_LIMIT`）
  - `Rate limiter is disabled` / `Ingestion rate limiter is disabled`
- **内置价格表（Postgres `model_costs`，共 7,386 条，实测读取）**：

| 模型 | input / 1M | output / 1M | cache_read / 1M | cache_write 5m / 1M | cache_write 1h / 1M |
|---|---:|---:|---:|---:|---:|
| `claude-sonnet-4-5` | $3.00 | $15.00 | $0.30 | $3.75 | $6.00 (`cache_creation_input_token_cost_above_1hr`) |
| `gpt-5` | $1.25 | $10.00 | $0.125 | — | — |
| `gemini-2.5-pro` | $1.25 | $10.00 | $0.125 | — | — |

> 以上三款模型的内置单价与 tracecheck 真值价格完全一致；后文真值成本按此单价计算（其中 `gpt-5` 与 `gemini-2.5-pro` 的 `cached` 场景真值为 `$0.0033475`，表中保留 6 位小数写作 `$0.003348` 或精确写作 `$0.0033475`）。

- **客户端 Python 包精确版本**：
  - `lmnr==0.9.4`
  - `anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`（`otel-contrib@genai2` 对照组使用 `google-genai==2.34.0` + `opentelemetry-instrumentation-google-genai==1.3b0`）
  - `opentelemetry-sdk==1.45.2`
  - OpenLLMetry：`opentelemetry-instrumentation-anthropic==0.63.1`、`opentelemetry-instrumentation-openai==0.63.1`、`opentelemetry-instrumentation-google-generativeai==0.63.1`
  - OpenInference：`openinference-instrumentation-anthropic==3.3.9`、`openinference-instrumentation-openai==0.1.77`、`openinference-instrumentation-google-genai==1.6.7`
- **读回验证方式**：每次运行后按 `trace_id` 直接查询 ClickHouse `spans` 表与 `traces_agg` 物化汇总表（以及大载荷时的 `spans_large_io` 和 `unique_content`）。在全部 51 组 OTLP 用例和 4 组探针中，`traces_agg` 的汇总值与 `spans` 逐行求和结果完全一致。

---

## 2. 测试结果总表

### 2.1 通用 OTLP 摄取（Anthropic / OpenAI / Gemini）

> 说明：Laminar ClickHouse `spans.input_tokens` 存的是**含缓存的总输入 token**（非缓存 + `cache_read` + `cache_creation`），计价时再把 `cache_read` 与 `cache_creation` 从中减去，分别按对应单价计费。所有用例默认走 OTLP/HTTP（`44400/v1/traces`）；另增一组 OpenInference 经 OTLP/gRPC（`44401`）确认传输协议不影响解析行为。

| Provider | 场景 | Stack | 发送→入库 span | 存储 tokens（in / cr / cw / out / reas / tot） | 真值 tokens（in / cr / cw / out / reas / tot） | Laminar 成本 | 真值成本 | 比值 | 结论 |
|---|---|---|---:|---|---|---:|---:|---:|---|
| Anthropic | `create/cache_write` | `openllmetry` | 2→2 | 3874 / 0 / 3800 / 222 / 0 / 4096 | 1937 / 0 / 1900 / 111 / 0 / 2048 | $0.017802 | $0.008901 | 2.000× | ❌ 重复计数（#1） |
| Anthropic | `create/cache_read` | `openllmetry` | 2→2 | 3908 / 3800 / 26 / 246 / 0 / 4154 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.005174 | $0.002587 | 2.000× | ❌ 重复计数（#1） |
| Anthropic | `create_stream/cumulative` | `openllmetry` | 2→2 | 3908 / 3800 / 26 / 247 / 0 / 4155 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.005189 | $0.002587 | 2.006× | ❌ 重复计数 + 流式 +1（#1, #2） |
| Anthropic | `create/thinking` | `openllmetry` | 2→2 | 58 / 0 / 0 / 1600 / 650 / 1658 | 29 / 0 / 0 / 800 / 650 / 829 | $0.024174 | $0.012087 | 2.000× | ❌ 重复计数（reasoning 仅来自 SDK span） |
| Anthropic | `create/cache_write_1h` | `openllmetry` | 2→2 | 3874 / 0 / 3800 / 222 / 0 / 4096 | 1937 / 0 / 1900(1h) / 111 / 0 / 2048 | $0.017802 | $0.013176 | 1.351× | ❌ 重复计数 × 1h 按 5m 计价 |
| Anthropic | `create/cache_write_mixed` | `openllmetry` | 2→2 | 3874 / 0 / 3800 / 222 / 0 / 4096 | 1937 / 0 / 1900(400+1500) / 111 / 0 / 2048 | $0.017802 | $0.012276 | 1.450× | ❌ 重复计数 × 1h 按 5m 计价 |
| Anthropic | `create/cache_write` | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900 / 111 / 0 / 2048 | $0.008901 | $0.008901 | 1.000× | ✅ 兼容 `cache_creation.input_tokens` |
| Anthropic | `create/cache_read` | `openllmetry` (`...=false`) | 1→1 | 1954 / 1900 / 13 / 123 / 0 / 2077 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002587 | $0.002587 | 1.000× | ✅ |
| Anthropic | `create_stream/cumulative` | `openllmetry` (`...=false`) | 1→1 | 1954 / 1900 / 13 / 124 / 0 / 2078 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002602 | $0.002587 | 1.006× | ❌ 插桩多算 1 个输出 token（#2） |
| Anthropic | `create/thinking` | `openllmetry` (`...=false`) | 1→1 | 29 / 0 / 0 / 800 / 0 / 829 | 29 / 0 / 0 / 800 / 650 / 829 | $0.012087 | $0.012087 | 1.000× | ⚠️ 成本对，reasoning 缺失（#4） |
| Anthropic | `create/cache_write_1h` | `openllmetry` (`...=false`) | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(1h) / 111 / 0 / 2048 | $0.008901 | $0.013176 | 0.676× | ❌ 1h 按 5m 计价（#8） |
| Anthropic | `create/cache_write_mixed` | `openllmetry` (`...=false`) | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(400+1500) / 111 / 0 / 2048 | $0.008901 | $0.012276 | 0.725× | ❌ 1h 按 5m 计价（#8） |
| Anthropic | `create/cache_write` | `sdk-native-only` | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900 / 111 / 0 / 2048 | $0.008901 | $0.008901 | 1.000× | ✅ |
| Anthropic | `create/cache_read` | `sdk-native-only` | 1→1 | 1954 / 1900 / 13 / 123 / 0 / 2077 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002587 | $0.002587 | 1.000× | ✅ |
| Anthropic | `create_stream/cumulative` | `sdk-native-only` | 1→1 | 1954 / 1900 / 13 / 123 / 0 / 2077 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002587 | $0.002587 | 1.000× | ✅ |
| Anthropic | `create/thinking` | `sdk-native-only` | 1→1 | 29 / 0 / 0 / 800 / 650 / 829 | 29 / 0 / 0 / 800 / 650 / 829 | $0.012087 | $0.012087 | 1.000× | ✅ |
| Anthropic | `create/cache_write_1h` | `sdk-native-only` | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(1h) / 111 / 0 / 2048 | $0.008901 | $0.013176 | 0.676× | ❌ 不认 SDK 私有 1h 字段 |
| Anthropic | `create/cache_write_mixed` | `sdk-native-only` | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(400+1500) / 111 / 0 / 2048 | $0.008901 | $0.012276 | 0.725× | ❌ 不认 SDK 私有 1h 字段 |
| Anthropic | 上述全部 6 个场景（HTTP）+ 2 个场景（gRPC） | `openinference` | 1→1 | **0 / 0 / 0 / 0 / 0 / 0** | 同上 | **$0.000000** | $0.002587–$0.013176 | **0.000×** | ❌ 不支持 OpenInference，静默归零 |
| OpenAI | `chat/cached` | `openllmetry` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ |
| OpenAI | `chat/reasoning` | `openllmetry` | 1→1 | 120 / 0 / 0 / 900 / 640 / 1020 | 120 / 0 / 0 / 900 / 640 / 1020 | $0.009150 | $0.009150 | 1.000× | ✅ 正确扣减 reasoning，无 #14 重复计费 |
| OpenAI | `chat_stream_usage/cached` | `openllmetry` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ |
| OpenAI | `chat_stream_no_usage/cached` | `openllmetry` | 1→1 | 0 / 0 / 0 / 0 / 0 / 0 | API 无 usage | $0.000000 | $0.000000 | n/a | ⚠️ 无 usage 记 $0，无缺失标记（#13） |
| OpenAI | `responses/cached` | `openllmetry` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ |
| OpenAI | `responses/reasoning` | `openllmetry` | 1→1 | 120 / 0 / 0 / 900 / 640 / 1020 | 120 / 0 / 0 / 900 / 640 / 1020 | $0.009150 | $0.009150 | 1.000× | ✅ |
| OpenAI | `async_chat/cached`、`async_chat_stream_usage/cached` | `openllmetry` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ |
| OpenAI | 上述全部 8 个场景 | `openinference` | 1→1 | **0 / 0 / 0 / 0 / 0 / 0** | 同上 | **$0.000000** | $0–$0.009150 | **0.000×** | ❌ 不支持 OpenInference，静默归零 |
| Gemini | `generate/thinking`、`async_generate/thinking` | `openinference` | 1→1 | **0 / 0 / 0 / 0 / 0 / 0** | 120 / 0 / 0 / 900 / 640 / 1020 | **$0.000000** | $0.009150 | **0.000×** | ❌ 不支持 OpenInference，静默归零 |
| Gemini | `generate/cached` | `openinference` | 1→1 | **0 / 0 / 0 / 0 / 0 / 0** | 2006 / 1920 / 0 / 300 / 0 / 2306 | **$0.000000** | $0.0033475 | **0.000×** | ❌ 不支持 OpenInference，静默归零 |
| Gemini | `generate/cached` | `openllmetry` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ |
| Gemini | `generate/thinking`、`async_generate/thinking` | `openllmetry` | 1→1 | 120 / 0 / 0 / 900 / 640 / 1020 | 120 / 0 / 0 / 900 / 640 / 1020 | $0.009150 | $0.009150 | 1.000× | ✅ |
| Gemini | `generate/cached` | `otel-contrib@genai2` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ 忽略模态子计数，无 #16 虚高 |
| Gemini | `generate/thinking`、`async_generate/thinking` | `otel-contrib@genai2` | 1→1 | 120 / 0 / 0 / 900 / 640 / 1020 | 120 / 0 / 0 / 900 / 640 / 1020 | $0.009150 | $0.009150 | 1.000× | ✅ 忽略模态子计数，无 #16 虚高 |

### 2.2 `lmnr` Python SDK（0.9.4）自带插桩（端到端经 gRPC 发往 Laminar）

| Provider / 模式 | 场景 | 进程内→入库 span | 存储 tokens（in / cr / cw / out / reas / tot） | 真值 tokens | Laminar 成本 | 真值成本 | 比值 | 结论 |
|---|---|---:|---|---|---:|---:|---:|---|
| Anthropic（默认） | `create/cache_write` | 2→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900 / 111 / 0 / 2048 | $0.008901 | $0.008901 | 1.000× | ✅ 主动丢弃 SDK 原生 span，无重复 |
| Anthropic（默认） | `create/cache_read` | 2→1 | 1954 / 1900 / 13 / 123 / 0 / 2077 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002587 | $0.002587 | 1.000× | ✅ |
| Anthropic（默认） | `create_stream/output_only` | 2→1 | 1954 / 1900 / 13 / 123 / 0 / 2077 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002587 | $0.002587 | 1.000× | ✅ 已修 OpenLLMetry #2（无 +1） |
| Anthropic（默认） | `create_stream/cumulative`、`stream_helper/cumulative` | 2→1 | 1954 / 1900 / 13 / 123 / 0 / 2077 | 1954 / 1900 / 13 / 123 / 0 / 2077 | $0.002587 | $0.002587 | 1.000× | ✅ |
| Anthropic（默认） | `create/thinking`、`create_stream/thinking` | 2→1 | 29 / 0 / 0 / 800 / **0** / 829 | 29 / 0 / 0 / 800 / **650** / 829 | $0.012087 | $0.012087 | 1.000× | ⚠️ 成本对，但不记 reasoning（#4） |
| Anthropic（默认） | `create/cache_write_1h`、`create_stream/cache_write_1h` | 2→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(1h) / 111 / 0 / 2048 | $0.008901 | $0.013176 | **0.676×** | ❌ 自家 SDK 未写 `ephemeral_1h` |
| Anthropic（默认） | `create/cache_write_mixed` | 2→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(400+1500) / 111 / 0 / 2048 | $0.008901 | $0.012276 | **0.725×** | ❌ 自家 SDK 未写 `ephemeral_1h` |
| Anthropic（默认） | `stream_break/create_stream`（提前 break） | 2→1 | 1954 / 1900 / 13 / 1 / 0 / 1955 | 输入已发 1954，输出未读完 | $0.000757 | 输入部分 $0.000742 | — | ✅ 不丢 span，保留输入（带占位 1 out） |
| Anthropic（默认） | `stream_fail/create_stream`（流中途断网） | 2→1 | **0 / 0 / 0 / 0 / 0 / 0** (`status=error`) | 输入已发 1954 | **$0.000000** | 输入部分 $0.000742 | **0.000×** | ❌ 保留 ERROR span 但丢掉已收到的输入 token |
| Anthropic（`...CONTENT_MODE=content`） | `create/thinking`、`create_stream/thinking` | 1→1 | 29 / 0 / 0 / 800 / **650** / 829 | 29 / 0 / 0 / 800 / 650 / 829 | $0.012087 | $0.012087 | 1.000× | ✅ 走原生 span，reasoning 正确 |
| Anthropic（`...CONTENT_MODE=content`） | `create/cache_write_1h` | 1→1 | 1937 / 0 / 1900 / 111 / 0 / 2048 | 1937 / 0 / 1900(1h) / 111 / 0 / 2048 | $0.008901 | $0.013176 | **0.676×** | ❌ 后端不认原生 `anthropic.usage.*` 1h 键 |
| Anthropic（`...CONTENT_MODE=content`） | `stream_fail/create_stream`（流中途断网） | 1→1 | 1954 / 1900 / 13 / 0 / 0 / 1954 (`status=""`) | 输入已发 1954 | $0.000742 | 输入部分 $0.000742 | — | ⚠️ 输入保留，但后端未标 error（见发现 4） |
| OpenAI（默认） | `chat/cached`、`chat_stream_usage/cached`、`responses/cached`、`responses_stream/cached` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ 全部 4 个缓存场景正确 |
| OpenAI（默认） | `chat/reasoning`、`chat_stream_usage/reasoning`、`responses/reasoning`、`responses_stream/reasoning` | 1→1 | 120 / 0 / 0 / 900 / 640 / 1020 | 120 / 0 / 0 / 900 / 640 / 1020 | $0.009150 | $0.009150 | 1.000× | ✅ 含流式 reasoning（修掉了 openllmetry#4660） |
| OpenAI（默认） | `chat_stream_no_usage/cached` | 1→1 | 0 / 0 / 0 / 0 / 0 / 0 | API 无 usage | $0.000000 | $0.000000 | n/a | ⚠️ 无 usage 记 $0 |
| Gemini（默认） | `generate/cached` | 1→1 | 2006 / 1920 / 0 / 300 / 0 / 2306 | 2006 / 1920 / 0 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | 1.000× | ✅ 非流式正确 |
| Gemini（默认） | `generate/thinking` | 1→1 | 120 / 0 / 0 / 900 / 640 / 1020 | 120 / 0 / 0 / 900 / 640 / 1020 | $0.009150 | $0.009150 | 1.000× | ✅ 非流式正确 |
| Gemini（默认） | `stream/cached` | 1→1 | 2006 / 1920 / 0 / **400** / 0 / **2406** | 2006 / 1920 / 0 / **300** / 0 / **2306** | **$0.0043475** | $0.0033475 | **1.299×** | ⚠️ 在 mock 累计语义下逐 chunk 相加（真实 API 语义待验，见发现 3(b)） |
| Gemini（默认） | `stream/thinking` | 1→1 | 120 / 0 / 0 / **360** / **0** / **480** | 120 / 0 / 0 / **900** / **640** / **1020** | **$0.003750** | $0.009150 | **0.410×** | ❌ 流式完全不读 `thoughts`（已确认，3(a)）；0.410× 同时叠加 mock 累计语义下的 `candidates` 相加（3(b)） |

### 2.3 后端机制对照探针（手工 OTLP/HTTP span）

| 探针 | 构造属性 | 入库 span | ClickHouse 存储（in / cw / out / tot） | 计算成本（`spans` / `traces_agg`） | 真值成本 | 结论 |
|---|---|---:|---|---|---:|---|
| `ephemeral_1h_laminar_key` | `gen_ai.usage.cache_creation.input_tokens.ephemeral_1h=1900` | 1 | 1937 / 1900 / 111 / 2048 | $0.013176 / $0.013176 | $0.013176 | ✅ **1.000×**，证明后端 1h 计价本身可用 |
| `ephemeral_mixed_laminar_key` | `...ephemeral_5m=400`, `...ephemeral_1h=1500` | 1 | 1937 / 1900 / 111 / 2048 | $0.012276 / $0.012276 | $0.012276 | ✅ **1.000×** |
| `openlit_exclusive_input` | `gen_ai.usage.input_tokens=37`, `cache_creation=1900`（OpenLIT #18 风格，违反规范） | 1 | **1900** / 1900 / 111 / 2011 | $0.008790 / $0.008790 | $0.008901 | ⚠️ **0.988×**（输入本身违反规范，钳位防负为合理防御，偏差小于 Phoenix/Langfuse） |
| `parent_child_duplicate` | 同一 trace 内父子两个 LLM span 均带 `cache_write` 用量 | 2 | 3874 / 3800 / 222 / 4096 | $0.017802 / **$0.017802** | $0.008901 | ❌ **2.000×**，`traces_agg` 不做父子去重 |

### 2.4 大载荷与批量累积（默认配置：HTTP 5 MiB / gRPC 25 MiB）

| 用例 | Stack | 传输 / 处理器 | 发送→入库 span | 属性总字节（单 span 最大） | 客户端表现与报错 | 服务端日志 |
|---|---|---|---:|---:|---|---|
| `text_8m`（小/8M/小） | OpenLLMetry (`nosdk`) | HTTP / Simple | 3→**2** | 8,000,937（8,000,311） | 大 span 被拒，前后小 span 存活；`413, reason: Payload Too Large`（无重试，0.0s） | `WARN app_server: Payload too large: /v1/traces` + 413 访问日志 |
| `text_8m`（小/8M/小） | OpenLLMetry (`nosdk`) | HTTP / Batch | 3→**0** | 8,000,937（8,000,311） | **整批丢失**（含 2 个正常小调用）；`413, reason: Payload Too Large` | 同上 |
| `text_8m`（小/8M/小） | OpenLLMetry (`nosdk`) | gRPC / Simple & Batch | 3→**3** | 8,000,937（8,000,311） | 全部成功；ClickHouse `size_bytes=8,001,118`，消息内容去重存入 `unique_content`（8,000,054 B），无截断 | 无报错 |
| `text_8m`（小/8M/小） | OpenInference | HTTP / Simple | 3→**2** | 16,002,696（16,000,896） | 大 span 被拒；`413, reason: Payload Too Large` | 同上 |
| `text_8m`（小/8M/小） | OpenInference | gRPC / Simple & Batch | 3→**3** | 16,002,696（16,000,896） | 全部成功；ClickHouse `size_bytes=16,001,668`（`attributes` 完整保留 16,001,828 B） | 无报错 |
| `10 × 250 KiB` | OpenInference | HTTP / Batch | 10→**10** | 5,128,970（512,897，约 4.89 MiB < 5 MiB） | 全部成功 | HTTP 200 |
| `10 × 250 KiB` | OpenInference | gRPC / Batch | 10→**10** | 5,128,970（512,897） | 全部成功 | 无报错 |
| `10 × 250 KiB` | OpenLLMetry | HTTP & gRPC / Batch | 20→**20** | 2,564,780（256,313） | 全部成功 | 无报错 |
| `12 × 250 KiB`（跨 5 MiB） | OpenInference | HTTP / Batch | 12→**0** | 6,154,764（512,897，约 5.87 MiB > 5 MiB） | **整批丢失**；`413, reason: Payload Too Large` | `WARN app_server: Payload too large: /v1/traces` |
| `22 × 250 KiB`（跨 5 MiB） | OpenLLMetry (`nosdk`) | HTTP / Batch | 22→**0** | 5,638,886（256,313，约 5.38 MiB > 5 MiB） | **整批丢失**；`413, reason: Payload Too Large` | `WARN app_server: Payload too large: /v1/traces` |
| `55 × 250 KiB`（跨 25 MiB） | OpenInference | gRPC / Batch | 55→**0** | 28,209,386（512,898，约 26.90 MiB > 25 MiB） | **整批丢失**；`StatusCode.OUT_OF_RANGE`，触发重试，shutdown 阻塞 6.71 s | **0 行相关日志** |

---

## 3. 核心发现

### 发现 1：Laminar 后端完全不支持 OpenInference 属性，全部场景静默归零【实测】
- **现象**：通过 OpenInference（Anthropic 6 场景、OpenAI 8 场景、Gemini 3 场景，及 Anthropic gRPC 2 场景）发送的所有 span 均被 Laminar 正常接收并存入 ClickHouse `spans` 表，原始属性 JSON 里完整保留了 `llm.token_count.prompt`、`llm.token_count.completion`、`llm.model_name`、`openinference.span.kind` 等键；但每条记录的 `span_type=0`（Default，而非 LLM）、`model=""`、`provider=""`、`input_tokens=0`、`output_tokens=0`、`total_tokens=0`、`total_cost=0`。没有任何报错或告警。
- **源码确认**：`app-server/src/traces/span_attributes.rs` 与 `app-server/src/traces/spans.rs`（`normalize_aisdk_attributes`、`input_tokens`、`output_tokens`、`span_type`）仅识别 OTel GenAI（`gen_ai.*`）、OpenLLMetry 旧键、Vercel AI SDK（`ai.*` / `aisdk.*`）、pydantic_ai（`gen_ai.usage.details.*`）和 OpenRouter 键，没有任何 OpenInference（`llm.token_count.*` / `llm.model_name` / `openinference.span.kind`）解析逻辑。
- **影响**：使用 OpenInference（例如 Arize 生态或按本仓库 README 推荐切换到 OpenInference 避开 OpenLLMetry 缺陷）的用户若直接把 OTLP 指向 Laminar，会看到所有 trace 都在，但 token 和成本看板全部是 $0。

### 发现 2：1 小时缓存写入——后端已实现 1h 计价引擎，但与 Anthropic SDK 原生键名及自家 `lmnr` SDK 均不匹配【实测】
- **现象**：
  - 后端内置价格表包含 `claude-sonnet-4-5` 的 `cache_creation_input_token_cost_above_1hr = 0.000006`（$6/M），且 `cost_calculator.rs`（第 187–208 行）实现了按 5m / 1h 拆分计价；手工探针写入 `gen_ai.usage.cache_creation.input_tokens.ephemeral_1h = 1900` 后，Laminar 精确算出 `$0.013176`（**1.000×**），混合场景（400 5m + 1500 1h）精确算出 `$0.012276`（**1.000×**）。
  - 但实际业务链路**全部失效**：
    1. `sdk-native-only` 及 `lmnr` 原生 opt-in 模式下，Anthropic SDK 发出的是 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens`，Laminar 后端（`span_attributes.rs` 第 96–99 行）只认 `gen_ai.usage.cache_creation.input_tokens.ephemeral_1h`，导致全按 5m 计价（$0.008901 vs $0.013176，**0.676×**；mixed $0.008901 vs $0.012276，**0.725×**）。
    2. Laminar **自家的 `lmnr==0.9.4` Python SDK** 在 Anthropic 非流式（`anthropic/__init__.py` 第 138–224 行）和流式（`anthropic/streaming.py` 第 116–139 行）中，均只读取 `cache_creation_input_tokens` 总数，**完全未写入 `ephemeral_5m` / `ephemeral_1h`**，因此即使用官方全套 `lmnr` SDK + Laminar 后端，1h 缓存写入同样被少算 32.4%（0.676×）。
    3. OpenLLMetry（含 SDK 原生 span）则因双 span 均按 5m 计价，呈现 1.351×（1h）与 1.450×（mixed）。
- **推断**：目前在 Python 生态中，除非业务代码手动往 span 写 `gen_ai.usage.cache_creation.input_tokens.ephemeral_1h`，否则 Laminar 后端的 1h 缓存计价逻辑处于实际上不可触发的状态【推断】。

### 发现 3：`lmnr==0.9.4` SDK 的 Gemini（`google-genai`）流式插桩完全不读 `thoughts_token_count`【已确认缺陷】；`candidates` 逐 chunk 相加依赖 mock 语义【待真实 API 验证】
- 非流式 `generate/cached` 与 `generate/thinking` 均完全正确（1.000×）；流式路径（`lmnr/opentelemetry_lib/opentelemetry/instrumentation/google_genai/utils.py` 第 115–125 行 `process_stream_chunk`）需拆成性质不同的两点：
  - **(a) 流式时完全不读 `thoughts_token_count`（源码确认 + 实测，已确认缺陷）**：
    - 同一模块的非流式路径（`__init__.py` 第 183–213 行）正确读取了 `thoughts_token_count` 并计入输出；但 `process_stream_chunk` **根本没有读取 `thoughts_token_count`**，该问题与 chunk 是累计还是增量完全无关。
    - 实测 `stream/thinking` 中 `reasoning_tokens = 0`（640 个 thinking token 全部丢失）；真实 API 下具体少算多少比例，取决于单次调用中 thinking token 与可见输出 token 的占比。
  - **(b) `candidates` 逐 chunk 相加（取决于 mock 语义，降级为待验证，不进对外结论）**：
    - 在本仓库 `mock_gemini.py` 的累计语义下（两个 chunk 分别返回 `candidatesTokenCount = 100` 和 `300`），`process_stream_chunk` 对 `candidates_token_count` 使用 `+=`，实测 `stream/cached` 报 `output_tokens = 400`（成本 `$0.0043475` vs `$0.0033475`，**1.299×**）；而 `stream/thinking` 的 **`0.410×`（`$0.003750` vs `$0.009150`，`output = 100 + 260 = 360`）是 (a) 丢 `thoughts` 与 (b) 相加 `candidates` 叠加在一起的结果**。
    - 但 `lmnr==0.9.4` 的 `process_stream_chunk` 源码注释写明作者是按自己观察到的真实 API 行为故意按增量累加的（*"prompt token count is sent in every chunk (and is less by 1 in the last chunk…)"*）。本仓库从未用真实 Gemini API 验证过流式 chunk 的 `candidatesTokenCount` 语义，因此 (b) 在用真实 API 核实前**不能写成已确认的 bug，不进对外结论**。

### 发现 4：Anthropic 重复 span（#1）与流中断（#9）在纯 OTLP 与 `lmnr` SDK 下的差异【实测】
- **纯 OTLP + OpenLLMetry**：Laminar 后端不做重复 span 过滤，也不对同一 trace 内的父子 span 去重（探针 `parent_child_duplicate` 实测 `traces_agg.total_cost = $0.017802 = 2.000×`）。因此 OpenLLMetry 0.63.1 默认接入 Laminar 时每次 Anthropic 调用严格 **2.000×**（流式 **2.006×**）。
- **`lmnr==0.9.4` SDK 默认模式**：
  - 通过 `lmnr/opentelemetry_lib/tracing/anthropic_native.py` 显式解决了 README #1：虽然进程内仍生成 `com.anthropic.sdk.python` 与 `lmnr.tracer` 两个 span，但 `LaminarSpanProcessor` 导出前丢弃了前者，ClickHouse 仅存 1 条，常规非流式 / 流式（含 `output_only`、`cumulative`、`messages.stream()`）均为精确 **1.000×**（同时修复了 OpenLLMetry #2 的 +1 和 #3 的非规范键名）。
  - **仍不记录 Anthropic reasoning token（#4）**：`create/thinking` 和 `create_stream/thinking` 的 `reasoning_tokens = 0`（真值 650），仅因 Anthropic `output_tokens` 已含 thinking 且同价，总成本仍为 $0.012087（1.000×）。
  - **提前中断流（`stream_break`）已修复不丢 span**：生成器 `finally: _finish_stream()` 正常导出 span，保留 1954 输入 token（附带 `message_start` 的占位 `output_tokens=1`，成本 `$0.00075675`）。
  - **流中途断网（`stream_fail`）丢失已计费输入 token**：`anthropic/streaming.py` 第 215–219 行在 `except Exception` 中调用 `record_span_error(span, e)` 直接执行了 `span.end()`，导致随后的 `finally: _finish_stream()` 看到 `not span.is_recording()` 立即返回，虽然存下了 `status="error"` 的 span，但 `message_start` 已收到的 1954 输入 token 全部归零（`input_tokens=0, total_cost=$0`）。
- **`lmnr==0.9.4` SDK 原生 opt-in 模式（`ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE=content`）**：
  - 跳过 `lmnr` 包装器、直接导出 Anthropic SDK 原生 span：补回了 `reasoning_tokens=650` 与断网时的 1954 输入 token（`$0.00074175`）；但实测断网 span 在 ClickHouse 的 `status` 为空字符串 `""`（非 `"error"`），印证了 `anthropic_native.py` 注释所述（SDK 原生 span 不写 `exception` event，导致 `app-server` 将失败调用显示为成功）。

### 发现 5：Laminar 后端的 OTel GenAI 计价规避了 Langfuse 的 #14 与 #16，且对不合规范的 OpenLIT 输入钳位防负（偏差最小）【实测】
- **避开 README #14（OpenAI reasoning 重复收费）**：无论是 OpenLLMetry 非规范键 `gen_ai.usage.reasoning_tokens` 还是规范键 `gen_ai.usage.reasoning.output_tokens`，Laminar 均归一化后在 `cost_calculator.rs` 第 230–231 行先做 `completion_tokens - reasoning_tokens` 再分别计价。OpenLLMetry OpenAI `chat/reasoning`、`responses/reasoning` 以及 `lmnr` SDK 全部 9 个 OpenAI 场景（含流式 reasoning）均为精确 **1.000×**。
- **避开 README #16（Gemini 模态子计数虚高 total）**：`otel-contrib@genai2` 携带 `gen_ai.usage.text.input_tokens` 等子计数发往 Laminar 时，后端忽略未知 `gen_ai.usage.*` 键，不将其累加进 `total_tokens`，`generate/cached`（2306）与 `generate/thinking`（1020）均精确 **1.000×**。
- **对不合规范 OpenLIT 输入的处理（非后端缺陷，对照 README #18）**：探针传入违反 OTel 规范的 exclusive 输入（`gen_ai.usage.input_tokens=37` + `cache_creation=1900`）后，`spans.rs` 第 405 行做 `(37 - 1900).max(0) = 0` 钳位防负，写回 `input_tokens = 1900`，成本 `$0.008790`（真值 `$0.008901`，**0.988×**）。对不合规范的 OpenLIT 输入，Laminar 和 Phoenix（0.79×）/ Langfuse（0.81×）一样无法完全纠正，但通过钳位使偏差最小（0.988×），属于合理的防御行为。

### 发现 6：默认接收上限与 OTel Collector 体系相反——HTTP 仅 5 MiB、gRPC 高达 25 MiB【实测】
- **精确上限**：`app-server/src/env/server.rs` 默认 `HTTP_PAYLOAD_LIMIT = 5_242_880`（5 MiB）、`GRPC_PAYLOAD_LIMIT = 26_214_400`（25 MiB）。这与 OTel Collector / Jaeger / Tempo / Phoenix 常见的“gRPC 4 MiB、HTTP 20 MiB 或无限制”正好相反。
- **HTTP 路径容易触发 413 整批丢弃**：
  - 单条 8 MB span（OpenLLMetry ~8.0 MB、OpenInference ~16.0 MB）走 HTTP 均失败；Simple 处理器下前后小 span 存活（2/3），Batch 处理器下**整批 0/3 丢失**。
  - 中等 prompt 批量：`10 × 250 KiB`（OpenInference 5,128,970 B ≈ 4.89 MiB）刚好在 5 MiB 之内全部入库；但只要增加到 `12 × 250 KiB`（OpenInference 6,154,764 B ≈ 5.87 MiB）或 `22 × 250 KiB`（OpenLLMetry 5,638,886 B ≈ 5.38 MiB），HTTP Batch **整批 0/12、0/22 丢失**。
  - 精确客户端报错原文：`Failed to export spans batch code: 413, reason: Payload Too Large`（不重试）。
  - 精确 HTTP 响应体（curl 实测）：`Payload too large: the request body exceeds the server's HTTP payload limit. Send smaller batches, or raise HTTP_PAYLOAD_LIMIT if you are self-hosting.`
  - 服务端日志有明确记录：`WARN app_server: Payload too large: /v1/traces` 及 413 访问日志。
- **gRPC 路径默认宽容（25 MiB），且对 LLM span 无属性截断；但超限后服务端 0 日志且客户端触发重试阻塞**：
  - 8 MB（OpenLLMetry）与 16 MB（OpenInference）单 span 以及 `10 × 250 KiB` 批量经 gRPC 全部完整入库。其中 LLM span（OpenLLMetry）的 8 MB 输入内容按消息哈希去重存入 `unique_content` 表（`length(content)=8,000,054`），`spans` 表中 `size_bytes=8,001,118`、`input_offloaded=false`（`large_io.rs` 设计仅对非 LLM span 启用 `spans_large_io` offload）。
  - 跨过 25 MiB 后（`55 × 250 KiB` OpenInference，28,209,386 B）：整批 **0/55 丢失**；服务端（tonic）返回 `OUT_OF_RANGE` 而非 `RESOURCE_EXHAUSTED`，**服务端新增 0 行日志**；客户端 OTel Python gRPC exporter 将 `OUT_OF_RANGE` 视为瞬时错误触发指数退避重试（`shutdown` 耗时 6.71 s），精确报错原文：
    ```text
    Transient error StatusCode.OUT_OF_RANGE encountered while exporting traces to 127.0.0.1:44401, retrying in 0.90s. Error details: Error, decoded message length too large: found 28260161 bytes, the limit is: 26214400 bytes
    Failed to export traces to 127.0.0.1:44401, error code: StatusCode.OUT_OF_RANGE, error details: Error, decoded message length too large: found 28260161 bytes, the limit is: 26214400 bytes
    ```
- **部署含义【推断，未实测】**：若生产链路经过默认配置的 OTel Collector（gRPC 4 MiB），瓶颈仍会卡在 Collector 侧；若应用直连 Laminar（`lmnr` SDK 默认走 gRPC，因此推测相对不易撞上 5 MiB HTTP 上限，但其按字节分批选项 `flush_by_size` 尚未端到端实测，见局限 3），而 `force_http=True` 或纯 OTLP/HTTP 用户更容易撞上 5 MiB 墙。

---

## 4. 测试局限

1. **仅测试轻量自托管模式（`ENVIRONMENT=LITE`）**：未测试包含 RabbitMQ 与独立 worker 的 `docker-compose-full.yml` 或 Laminar Cloud 托管环境（托管环境的限流、配额和 payload limit 可能不同）。
2. **数据核对基于 ClickHouse 数据库表（`spans`、`traces_agg`、`unique_content`）**：未通过浏览器打开前端 UI（端口 44467）逐页核对前端图表渲染；但 Laminar 前端看板与 SQL 均直接查询上述 ClickHouse 表。
3. **未实测 `lmnr` SDK 的 `flush_by_size=True` / `max_export_batch_size_bytes` 分批缓解效果**：代码审阅确认 `LaminarSpanProcessor` 提供了按字节切批选项（默认 `flush_by_size=False`），但是否能避免 5 MiB HTTP / 25 MiB gRPC 整批丢弃尚未端到端实测。
4. **未覆盖框架层（LangChain / LangGraph）与并发上下文传播（线程池）**：本次聚焦 `PROTOCOL.md` 要求的最低场景集、大载荷和 `lmnr` SDK 核心 Provider 插桩；`lmnr` SDK 同样自带 `LANGCHAIN` / `LANGGRAPH` 与 `opentelemetry-instrumentation-threading` 依赖，未单独验证。
5. **OpenLIT 未用 override venv 直接端到端跑**：Anthropic 侧 OpenLIT 的 exclusive `input_tokens` 行为通过手工 OTLP 探针（`openlit_exclusive_input`）模拟验证，未安装 `openlit` 包本身。
6. **模型覆盖范围**：仅测试 `claude-sonnet-4-5`、`gpt-5`、`gemini-2.5-pro` 三个在 `model_costs` 中有完整记录的模型，未测试长上下文阶梯定价（如 `>200k` 阈值）、`flex`/`priority` service tier、batch 半价或自定义 `custom_model_costs`。

---

## 5. 脚本与原始数据（可复跑）

所有测试脚本、配置与原始 JSON 均保存在本目录（`industry/laminar/`）：

- [`docker-compose.yml`](docker-compose.yml)、[`.env`](.env)、[`clickhouse-profiles-config.xml`](clickhouse-profiles-config.xml)、[`clickhouse-server-config.xml`](clickhouse-server-config.xml)：隔离端口与容器命名的 Laminar 自托管配置。（注：`.env` 中仅含本地随机测试密钥、非用户凭证；若未来将 `industry/` 纳入 git 跟踪，应先替换为 `.env.example` 或加入 `.gitignore`。）
- [`run_otlp_tests.py`](run_otlp_tests.py) → [`otlp_results.json`](otlp_results.json)：OTLP/HTTP 与 OTLP/gRPC 全量 Provider × Stack 场景脚本与原始数据。
- [`run_payload_tests.py`](run_payload_tests.py) → [`payload_results.json`](payload_results.json)：大载荷单 span 与批量累积测试脚本与原始数据。
- [`run_lmnr_sdk_tests.py`](run_lmnr_sdk_tests.py) → [`lmnr_sdk_results.json`](lmnr_sdk_results.json)：`lmnr` Python SDK 0.9.4 插桩与后端机制探针脚本与原始数据。

复跑命令示例（在仓库根目录执行）：

```bash
cd industry/laminar && docker compose up -d && cd ../..
python3 industry/laminar/run_otlp_tests.py
python3 industry/laminar/run_payload_tests.py
python3 industry/laminar/run_lmnr_sdk_tests.py
cd industry/laminar && docker compose down -v
```
