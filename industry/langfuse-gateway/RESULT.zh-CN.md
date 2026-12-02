[English](RESULT.md) | 中文

# Langfuse AI Gateway 测试报告

> **状态与审核说明**：2026-12-01 已按 `industry/REVIEW-wave3.md` 第 4 节完成全部措辞修订、`.env.example` 与 `setup_gateway.py` 补全，并由补测脚本 `run_budget_and_modes_test.py` 复现了发现 #5（`ingestionMode="NONE"` 预算上限失效）、`USAGE` 模式与 `ANTHROPIC_OPEN_TELEMETRY=false` 对照（完整原始输出见 `gateway_budget_and_modes.json`）。**未解决（审核状态）**：`REVIEW-wave3.md` 仅对初测原始 JSON 做了静态核对（因本地 `.env` 生成未获准而未独立复跑容器），且上述发现 #5 的补测结果尚未经 devin 二次复核；在 devin 复核通过之前，发现 #5 暂不纳入对外发布清单。

## 1. 被测服务、版本与运行方式

- **服务**：Langfuse AI Gateway（Rust 开源代理，配合自托管 Langfuse v4 控制面与摄取管线）
- **精确镜像与包版本**：
  - `docker.langfuse.com/langfuse/ai-gateway:4`：`4.88.0`（commit `9eea2e60a1222936d78a28a0f0b2cafe690fc2a5`，digest `sha256:44d58fc713e0ec0de2a7c584919983fd61a5da9dd2958c7578b6bb376fab4a82`，复用本机已有镜像）
  - `docker.langfuse.com/langfuse/langfuse:4`：`4.88.0`（digest `sha256:272161cfd9e46934c693fbcd9ef160b1b7499a38bc4f836fac78cfa77eb46ccc`）
  - `docker.langfuse.com/langfuse/langfuse-worker:4`：`4.88.0`（digest `sha256:952869378c3fbb322be31d3aeec85034125ff02e3ab26fbb30b3c38d4b25a944`）
  - 依赖组件：`postgres:17`、`clickhouse/clickhouse-server:26.3.62.3`、`redis:7`、`cgr.dev/chainguard/minio:latest`（均复用本机已有镜像）
  - 客户端 SDK：`anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`
  - 客户端插桩栈：`opentelemetry-instrumentation-anthropic==0.63.1`、`opentelemetry-instrumentation-openai==0.63.1`、`openinference-instrumentation-anthropic==3.3.9`、`openinference-instrumentation-openai==0.1.77`
- **独立实例与运行配置**（配置文件见 [docker-compose.yml](docker-compose.yml)、环境变量模板见 [.env.example](.env.example)、初始化脚本见 [setup_gateway.py](setup_gateway.py)、预算与摄取模式自包含补测脚本见 [run_budget_and_modes_test.py](run_budget_and_modes_test.py)）：
  - 容器名前缀 `ind-langfuse-gateway-*`，全部端口绑定 `127.0.0.1` 且通过 `docker-compose.yml` 环境变量配置：首轮全量测试使用 `44600–44622`，后续发现 #5 / `USAGE` 与 `NONE` 模式 / `ANTHROPIC_OPEN_TELEMETRY=false` 对照补测使用 `45300–45322`（`langfuse-web` `45300`、`langfuse-ai-gateway` `45301`、`langfuse-worker` `45302`、`minio` `45303/45304`、`clickhouse` `45305/45306`、`redis` `45307`、`postgres` `45308`、`mock_bridge` `45311/45312` -> `mock_*` `45321/45322`）。
  - 沿用仓库 `backends/langfuse/docker-compose.override.yml` 的健康检查依赖（worker 等待 web 健康后再启动），实测首次启动即完成默认价格表同步（`Finished upserting default model prices in 533ms`，未触发发现 #5）。
  - 启用网关控制面：`LANGFUSE_AI_GATEWAY_SERVICE_KEY`（随机共享密钥）+ `LANGFUSE_AI_GATEWAY_JWT_PRIVATE_KEY`（本地生成的 ES256 P-256 PEM 密钥）；同时为 `langfuse-web`、`langfuse-worker` 与 `langfuse-ai-gateway` 配置 SSRF 白名单（`LANGFUSE_LLM_CONNECTION_WHITELISTED_HOST="host.docker.internal,localhost,127.0.0.1"` 与私网 CIDR）以允许指向宿主机 mock。补测脚本 `run_budget_and_modes_test.py --manage-stack` 在内存中生成临时密钥并通过进程环境变量传入容器，不打印也不写入磁盘。
  - 上游 mock 复用本仓库未修改的 `mock_anthropic.py` 与 `mock_openai.py`，通过 [mock_bridge.py](mock_bridge.py) 提供 `/v1/models` 目录同步、记录上游实际收到的路径/请求头/请求体，并在网关剥离 `x-tracecheck-*` 自定义头时按用例注入对应场景头。
  - 通过 Langfuse Web tRPC 接口（[setup_gateway.py](setup_gateway.py) / [run_budget_and_modes_test.py](run_budget_and_modes_test.py)）将组织网关设为 `ingestionMode="FULL"`、`defaultIngestionProjectId="ind-lf-gw-proj"`，创建指向本地 mock 的 `ANTHROPIC`（`mock-anthropic`）和 `OPENAI`（`mock-openai`）连接并同步模型目录，同时通过 `aiGateway.createApiKey` 传入 `spendLimit: {"interval": "DAILY", "limitUsd": 1000}` 创建带 `$1000/DAILY` 预算上限的 Service Account Gateway Key（已补入 `setup_gateway.py` 第 8 步，写出 `gateway_spend_key.json` 供 `run_gateway_tests.py` 与 `run_probes.py` 读取），以便同步读取 **Langfuse v2 observations API 看板成本** 与 **AI Gateway Rust 侧 Redis Spend Counter 实时扣费**。
- **Langfuse 内置价格表（从 Postgres `models`/`pricing_tiers`/`prices` 实测读出）**：
  - `claude-sonnet-4-5-20250929`：输入 `$3.00/M`，输出 `$15.00/M`，5 分钟缓存写入 `$3.75/M`（1.25×，`cache_creation_input_tokens` / `input_cache_creation_5m`），1 小时缓存写入 `$6.00/M`（2.0×，`input_cache_creation_1h`），缓存读取 `$0.30/M`（0.1×）。
  - `gpt-5`：输入 `$1.25/M`，缓存输入 `$0.125/M`（0.1×），输出 `$10.00/M`（含 reasoning）。
  - `gemini-2.5-pro`（默认档）：输入 `$1.25/M`，缓存输入 `$0.125/M`，输出 `$10.00/M`（含 thinking/reasoning）。
  - 下表真值成本均按以上官方/内置单价计算。

---

## 2. 测试结果总表

### 2.1 纯官方 SDK 经 Langfuse AI Gateway（无客户端 OTel 导出，三方核对：真值 vs Langfuse 看板 vs 网关 Redis Spend）

> 脚本：[run_gateway_tests.py](run_gateway_tests.py)、[run_probes.py](run_probes.py)、[run_budget_and_modes_test.py](run_budget_and_modes_test.py)；原始数据：[gateway_sdk_results.json](gateway_sdk_results.json)、[gateway_probes.json](gateway_probes.json)、[gateway_budget_and_modes.json](gateway_budget_and_modes.json)。全部场景均使用唯一 `traceparent` 精确按 `traceId` 回查 Langfuse `/api/public/v2/observations`。

| 场景 × 接入路径 | 真值 (in / out / cost) | Langfuse `GENERATION` 数 | Langfuse 存储 `usageDetails` | Langfuse 成本 (vs 真值) | 网关 Redis 扣费 (vs 真值) | 结论 |
|---|---|---|---|---|---|---|
| **Anthropic 原生 (`/anthropic/v1/messages`，`claude-sonnet-4-5-20250929`)** | | | | | | |
| `create/cache_write` | 1937 (37+1900 cw) / 111 / `$0.008901` | 1 | `input_tokens=37, cache_creation_input_tokens=1900, cache_read_input_tokens=0, output_tokens=111, total=2048` | `$0.008901` (1.000×) | `$0.008901` (1.000×) | ✅ 精确 |
| `create/cache_read` | 1954 (41+13 cw+1900 cr) / 123 / `$0.00258675` | 1 | `input_tokens=41, cache_creation_input_tokens=13, cache_read_input_tokens=1900, output_tokens=123, total=2077` | `$0.00258675` (1.000×) | `$0.00258675` (1.000×) | ✅ 精确 |
| `create_stream/output_only` | 1954 / 123 / `$0.00258675` | 1 | `input_tokens=41, cache_creation_input_tokens=13, cache_read_input_tokens=1900, output_tokens=123, total=2077` | `$0.00258675` (1.000×) | `$0.00258675` (1.000×) | ✅ 精确（无 +1 占位 bug） |
| `create_stream/cumulative` | 1954 / 123 / `$0.00258675` | 1 | 同上（`total=2077`） | `$0.00258675` (1.000×) | `$0.00258675` (1.000×) | ✅ 精确（未把 start+delta 叠加） |
| `create/thinking` | 29 / 800 (含 650 thinking) / `$0.012087` | 1 | `input_tokens=29, output_tokens=800, total=829`（**无 thinking 字段**） | `$0.012087` (1.000×) | `$0.012087` (1.000×) | ⚠️ 成本对，但丢弃 `thinking_tokens`（发现 #2） |
| `create_stream/thinking_cumulative` & `output_only` | 29 / 800 (含 650 thinking) / `$0.012087` | 各 1 | `input_tokens=29, output_tokens=800, total=829`（**无 thinking 字段**） | `$0.012087` (1.000×) | `$0.012087` (1.000×) | ⚠️ 成本对，但丢弃 `thinking_tokens`（发现 #2） |
| `create/cache_write_1h` | 1937 (1900×1h) / 111 / `$0.013176` | 1 | `input_tokens=37, input_cache_creation_5m=0, input_cache_creation_1h=1900, output_tokens=111, total=2048` | `$0.013176` (1.000×) | `$0.013176` (1.000×) | ✅ 1h 按 2× 精确分档计价 |
| `create/cache_write_mixed` (400×5m + 1500×1h) | 1937 / 111 / `$0.012276` | 1 | `input_tokens=37, input_cache_creation_5m=400, input_cache_creation_1h=1500, output_tokens=111, total=2048` | `$0.012276` (1.000×) | `$0.012276` (1.000×) | ✅ 5m+1h 混合精确分档计价 |
| `create_stream/cache_write_1h` | 1937 (1900×1h) / 111 / `$0.013176` | 1 | `input_tokens=37, input_cache_creation_5m=0, input_cache_creation_1h=1900, output_tokens=111, total=2048` | `$0.013176` (1.000×) | `$0.013176` (1.000×) | ✅ 流式保留 `message_start` 1h 明细并精确计价 |
| `create_stream/cache_write_mixed` | 1937 / 111 / `$0.012276` | 1 | `input_tokens=37, input_cache_creation_5m=400, input_cache_creation_1h=1500, output_tokens=111, total=2048` | `$0.012276` (1.000×) | `$0.012276` (1.000×) | ✅ 流式混合精确分档计价 |
| `create_stream/early_stop`（非缓冲 SSE，客户端读完 `message_start` 立即断连） | 按已收到的 `message_start` usage 计：输入 1954 + 占位输出 1 / `$0.00075675` | 1（`WARNING`） | `input_tokens=41, cache_creation_input_tokens=13, cache_read_input_tokens=1900, output_tokens=1, total=1955` | `$0.00075675` | `$0.00075675` | ✅ 保留已收到的输入/缓存用量并标 `Client cancelled the response` |
| `create_stream/mid_fail`（非缓冲 SSE，上游发 2 个事件后断连） | 按已收到的 `message_start` usage 计：输入 1954 + 占位输出 1 / `$0.00075675` | 1（`ERROR`） | `input_tokens=41, cache_creation_input_tokens=13, cache_read_input_tokens=1900, output_tokens=1, total=1955` | `$0.00075675` | `$0.00075675` | ✅ 保留已收到的输入/缓存用量并标 `Provider transport error (HTTP 200)` |
| **OpenAI (`/openai/v1/chat/completions` & `/openai/v1/responses`，`gpt-5`)** | | | | | | |
| `chat/cached` | 2006 (86+1920 cr) / 300 / `$0.0033475` | 1 | `input=86, input_cached_tokens=1920, output=300, output_reasoning_tokens=0, total=2306` | `$0.0033475` (1.000×) | `$0.0033475` (1.000×) | ✅ 精确（正确扣除缓存子集） |
| `chat/reasoning` | 120 / 900 (260+640 reas) / `$0.009150` | 1 | `input=120, output=260, output_reasoning_tokens=640, total=1020` | `$0.009150` (1.000×) | `$0.009150` (1.000×) | ✅ 精确（正确扣除 reasoning 子集，无 #14 重复计费） |
| `chat_stream_usage/cached` & `reasoning` | 同上 | 各 1 | 与非流式完全一致 | 1.000× | 1.000× | ✅ 精确 |
| `chat_stream_no_usage/cached` | 2006 / 300 / `$0.0033475` | 1 | `input=86, input_cached_tokens=1920, output=300, total=2306` | `$0.0033475` (1.000×) | `$0.0033475` (1.000×) | ✅ 网关自动注入 `include_usage=True` 且原样透传末包给客户端（发现 #3） |
| `chat_stream_no_usage/reasoning` | 120 / 900 / `$0.009150` | 1 | `input=120, output=260, output_reasoning_tokens=640, total=1020` | `$0.009150` (1.000×) | `$0.009150` (1.000×) | ✅ 同上（发现 #3） |
| `responses/cached` & `reasoning` | 同上 | 各 1 | `input=86, input_cached_tokens=1920, output=300` / `input=120, output=260, output_reasoning_tokens=640` | 1.000× | 1.000× | ✅ 精确 |
| `responses_stream/cached` & `reasoning` (`responses.create(stream=True)`) | 同上 | 各 1 | 与非流式一致 | 1.000× | 1.000× | ✅ 精确 |
| **Gemini（`google-genai` 3.6.1 与 OpenAI 兼容探测）** | | | | | | |
| `gemini/native_sdk/thinking`（`google-genai` 直连网关） | 120 / 900 / `$0.009150` | 0 | — | — | — | ❌ `404 Not Found`（网关无 Google 原生路由，发现 #4） |
| `GOOGLE_AI_STUDIO` 连接配置自定义 `baseURL` | — | — | — | — | — | ❌ `400 BAD_REQUEST` 拒绝自定义 baseURL（发现 #4） |
| `gemini/oai_compat` 裸模型名 `gemini-2.5-pro`（走 `mock-openai` 连接） | 120 / 900 / `$0.009150` | 0 | — | — | — | ❌ `400 Invalid gateway model` |
| `gemini/oai_compat` 连接前缀 `mock-openai:gemini-2.5-pro`（`reasoning`） | 120 / 900 / `$0.009150` | 1 | `input=120, output=260, output_reasoning_tokens=640, total=1020` | `$0.009150` (1.000×) | `$0.009150` (1.000×) | ✅ 按 OpenAI 兼容格式精确识别并计价 |
| **大载荷与摄取模式边界** | | | | | | |
| `payload/8m_anthropic`（8 MiB 请求体） | 1954 / 123 / `$0.00258675` | 1 | `total=2077`；`input=null`，metadata 显式标 `input_omitted="size_limit"`（阈值 5 MiB） | `$0.00258675` (1.000×) | `$0.00258675` (1.000×) | ✅ 省略超限输入但保准 token 与成本（发现 #6） |
| `payload/17m_anthropic`（17 MiB 请求体，超默认 16 MiB 上限） | — | 0 | — | — | — | ❌ 网关拒收：`413 request_too_large`（发现 #6） |
| `ingestionMode="USAGE"`（`openai/chat/cached`，[gateway_budget_and_modes.json](gateway_budget_and_modes.json)） | 2006 / 300 / `$0.0033475` | 1 | `input=null, output=null`, `input=86, input_cached_tokens=1920, output=300, total=2306` | `$0.0033475` (1.000×) | `$0.0033475` (1.000×) | ✅ 不存内容、计费与预算均正常（补测实测） |
| `ingestionMode="NONE"`（已配 `$0.005/DAILY` 限额的 Key 连续 3 次调用，[gateway_budget_and_modes.json](gateway_budget_and_modes.json)） | 3×`$0.0033475` = `$0.0100425` | 0 | — | — | **`$0.0`（3/3 返回 200，预算未拦截！）** | ❌ 切到 `NONE` 后既有预算上限静默失效（发现 #5，补测实测） |

---

### 2.2 客户端插桩栈（`PROTOCOL.md` 最小场景集）经由 Langfuse AI Gateway，且客户端 OTLP 导出到同一台 Langfuse

> 脚本：[run_stack_tests.py](run_stack_tests.py)；原始数据：[gateway_stack_results.json](gateway_stack_results.json)。每次调用外层均包一个应用 span（`app.<case>`），将客户端 OTLP 发往同一 Langfuse（`http://127.0.0.1:44600/api/public/otel/v1/traces`），网关同时保持 `ingestionMode="FULL"` 写入同一项目。

| Provider × 客户端栈 | 场景 | 发送调用数 | Langfuse 落库 `GENERATION` 数（同 `traceId` 数） | 落库 Scope 组成 | 合计 Token (vs 真值) | 合计成本 (vs 真值) | 结论 |
|---|---|---|---|---|---|---|---|
| **Anthropic × `sdk_only`**（仅 `anthropic==2.15.0`，无任何第三方插桩） | `create/cache_write` | 1 | **2**（2/2 同 trace） | `langfuse-ai-gateway` + `com.anthropic.sdk.python` | 4096 / 2048 (**2.000×**) | `$0.017802` / `$0.008901` (**2.000×**) | ❌ 零第三方插桩也会翻倍（发现 #1） |
| | `create/cache_read` | 1 | **2**（2/2 同 trace） | 同上 | 4154 / 2077 (**2.000×**) | `$0.005174` / `$0.002587` (**2.000×**) | ❌ 同上 |
| | `create_stream/cumulative` | 1 | **2**（2/2 同 trace） | 同上 | 4154 / 2077 (**2.000×**) | `$0.005174` / `$0.002587` (**2.000×**) | ❌ 同上 |
| | `create/thinking` | 1 | **2**（2/2 同 trace） | 同上 | 1658 / 829 (**2.000×**) | `$0.024174` / `$0.012087` (**2.000×**) | ❌ 同上 |
| | `create/cache_write_1h` | 1 | **2**（2/2 同 trace） | 同上 | 4096 / 2048 (**2.000×**) | `$0.026352` / `$0.013176` (**2.000×**) | ❌ 同上（两条均正确按 1h 计价后叠加为 2×） |
| **Anthropic × `sdk_only` + `ANTHROPIC_OPEN_TELEMETRY=false`**（补测对照，[gateway_budget_and_modes.json](gateway_budget_and_modes.json)） | `create/cache_read` | 1 | **1**（0/1 同 trace，网关另起 trace） | `langfuse-ai-gateway` | 2077 / 2077 (**1.000×**) | `$0.002587` / `$0.002587` (**1.000×**) | ✅ 消除重复计费，但客户端不再自动注入 `traceparent`，应用父 span 与网关拆成两条 trace（发现 #1） |
| **Anthropic × `openllmetry`** (`0.63.1`) | `create/cache_write` | 1 | **3**（3/3 同 trace） | 网关 + SDK 原生 + OpenLLMetry | 6144 / 2048 (**3.000×**) | `$0.026703` / `$0.008901` (**3.000×**) | ❌ 同 trace 内 3 份用量（发现 #1） |
| | `create/cache_read` | 1 | **3**（3/3 同 trace） | 同上 | 6231 / 2077 (**3.000×**) | `$0.007760` / `$0.002587` (**3.000×**) | ❌ 同上 |
| | `create_stream/cumulative` | 1 | **3**（3/3 同 trace） | 同上 | 6232 / 2077 (**3.000×**) | `$0.007775` / `$0.002587` (**3.006×**) | ❌ 3 份用量再叠加 OpenLLMetry 流式 +1 bug |
| | `create/thinking` | 1 | **3**（3/3 同 trace） | 同上 | 2487 / 829 (**3.000×**) | `$0.036261` / `$0.012087` (**3.000×**) | ❌ 3 份用量 |
| | `create/cache_write_1h` | 1 | **3**（3/3 同 trace） | 同上 | 6144 / 2048 (**3.000×**) | `$0.035253` / `$0.013176` (**2.676×**) | ❌ 2× 正确 1h 价 + 1× OpenLLMetry 5m 价 |
| **Anthropic × `openinference`** (`3.3.9`) | `create/cache_write` | 1 | **2**（2/2 同 trace） | `langfuse-ai-gateway` + `openinference.instrumentation.anthropic` | 4096 / 2048 (**2.000×**) | `$0.017802` / `$0.008901` (**2.000×**) | ❌ 同 trace 内 2 份用量（发现 #1） |
| | `create/cache_read` | 1 | **2**（2/2 同 trace） | 同上 | 4154 / 2077 (**2.000×**) | `$0.005174` / `$0.002587` (**2.000×**) | ❌ 同上 |
| | `create_stream/cumulative` | 1 | **2**（2/2 同 trace） | 同上 | 4154 / 2077 (**2.000×**) | `$0.005174` / `$0.002587` (**2.000×**) | ❌ 同上 |
| | `create/thinking` | 1 | **2**（2/2 同 trace） | 同上 | 1658 / 829 (**2.000×**) | `$0.024174` / `$0.012087` (**2.000×**) | ❌ 同上 |
| | `create/cache_write_1h` | 1 | **2**（2/2 同 trace） | 同上 | 4096 / 2048 (**2.000×**) | `$0.022077` / `$0.013176` (**1.676×**) | ❌ 1× 网关 1h 价 + 1× OpenInference 5m 价 |
| **OpenAI × `openllmetry`** (`0.63.1`) | `chat/cached` | 1 | **2**（2/2 同 trace） | `langfuse-ai-gateway` + `opentelemetry.instrumentation.openai.v1` | 4612 / 2306 (**2.000×**) | `$0.006695` / `$0.003348` (**2.000×**) | ❌ 同 trace 内 2 份用量 |
| | `chat/reasoning` | 1 | **2**（2/2 同 trace） | 同上 | 2040 / 1020 (**2.000×**) | `$0.024700` / `$0.009150` (**2.699×**) | ❌ 1× 网关准价 (`$0.00915`) + 1× OpenLLMetry 触发 #14 双计 reasoning (`$0.01555`) |
| | `chat_stream_no_usage/cached` | 1 | **2**（2/2 同 trace） | 同上 | 4612 / 2306 (**2.000×**) | `$0.006695` / `$0.003348` (**2.000×**) | ❌ 网关注入并透传 usage 后，客户端也记出用量导致翻倍（发现 #3） |
| **OpenAI × `openinference`** (`0.1.77`) | `chat/cached` | 1 | **2**（1/2 同 trace，网关另起 trace） | `langfuse-ai-gateway` + `openinference.instrumentation.openai` | 4612 / 2306 (**2.000×**) | `$0.006695` / `$0.003348` (**2.000×**) | ❌ 分属两条 trace，项目总成本仍翻倍 |
| | `chat/reasoning` | 1 | **2**（1/2 同 trace） | 同上 | 2040 / 1020 (**2.000×**) | `$0.018300` / `$0.009150` (**2.000×**) | ❌ 项目总成本翻倍 |
| | `chat_stream_no_usage/cached` | 1 | **2**（1/2 同 trace） | 同上 | 4612 / 2306 (**2.000×**) | `$0.006695` / `$0.003348` (**2.000×**) | ❌ 网关透传注入后的 usage，项目总成本从 0× 变为 2.000× |

---

## 3. 发现清单（按重要程度编号）

### 发现 #1：部署配置陷阱——当应用自己的 OTel 也导出到同一个 Langfuse 项目时，与 AI Gateway 共用会产生 2×–3× 重复计费（实测）
- **现象**：这是部署拓扑/配置叠加问题，而非网关单独计费出错。Langfuse AI Gateway 会读取客户端 HTTP 请求头中的 W3C `traceparent`，将自己产生的 `scope.name="langfuse-ai-gateway"` generation 挂载到同一条 `traceId` 下；当应用侧也把 OTel 导出到同一个 Langfuse 项目时，Langfuse 后端不做同 trace / 同请求去重，同一调用会被记多份：
  - **最隐蔽组合（零第三方插桩也会翻倍）**：仅开启应用常规 OTel 导出至同一 Langfuse 项目，使用官方 `anthropic==2.15.0`（默认自带 `com.anthropic.sdk.python` tracing 并注入 `traceparent`）经网关调用，全部 5 个 Anthropic 场景均在同一条 trace 内落库 **2 条完整 `GENERATION`**，token 与成本均为 **2.000×**。
  - 叠加 OpenLLMetry（Anthropic）：同一条 trace 内出现 **3 条 `GENERATION`**（网关 + SDK 原生 + OpenLLMetry），成本达 **2.676×–3.006×**。
  - 叠加 OpenInference（Anthropic）：同 trace 内 **2 条 `GENERATION`**，成本 **1.676×–2.000×**。
  - 叠加 OpenLLMetry（OpenAI）：同 trace 内 **2 条 `GENERATION`**，其中 `chat/reasoning` 因叠加 tracecheck 发现 #14（OpenLLMetry 非规范字段 `reasoning_tokens` 被 Langfuse 重复收费）飙升至 **2.699×**（`$0.024700` vs `$0.009150`）。
  - 叠加 OpenInference（OpenAI）：OpenInference 未注入 `traceparent`，网关另起独立 trace，但同一项目下仍是 **2 条 `GENERATION`、2.000× 成本**。
- **规避实测对照**（脚本 [run_budget_and_modes_test.py](run_budget_and_modes_test.py)，原始数据 [gateway_budget_and_modes.json](gateway_budget_and_modes.json) `test_c_finding1_mitigation_control`）：
  - 在 `sdk_only`（应用 OTel 导出至同一 Langfuse 项目）下设 `ANTHROPIC_OPEN_TELEMETRY=false` 调用 `create/cache_read`，落库 `GENERATION` 确实从 2 条降为 **1 条**（仅 `langfuse-ai-gateway`），token 与成本恢复 **1.000×**（`$0.00258675`）；
  - **但需要注意一个实测权衡**：关闭 `ANTHROPIC_OPEN_TELEMETRY=false` 后，Anthropic SDK 也不再自动把 `traceparent` 注入发往网关的 HTTP 请求头，应用侧父 span（`app.create/cache_read`）与网关 generation 会落入两条独立 trace（`same_trace_generation_count=0`）。若希望同时避免重复计费并保持同 trace 关联，应用侧需要关闭 LLM 插桩并单独透传 `traceparent`（例如经由 HTTP 客户端插桩或显式请求头，**推断，未测**）。

### 发现 #2：网关丢弃 Anthropic 的 `output_tokens_details.thinking_tokens`，不单独记录思考 token（实测）
- **现象**：Anthropic `create/thinking` 及两种流式思考场景（`cumulative`、`output_only`）中，上游返回 `output_tokens: 800, output_tokens_details: {thinking_tokens: 650}`，客户端 SDK 也完整收到了 `thinking_tokens=650`。但 Langfuse AI Gateway 上报并落库的 `usageDetails` 仅为：
  ```json
  {"cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "input_tokens": 29, "output_tokens": 800, "total": 829}
  ```
  没有任何 `output_reasoning_tokens` 或 `thinking_tokens` 拆分字段。
- **对比**：OpenAI 的 `completion_tokens_details.reasoning_tokens` 与 Responses API `output_tokens_details.reasoning_tokens` 均被网关正确拆分为 `output: 260` + `output_reasoning_tokens: 640`。
- **影响**：因为 Anthropic thinking 按普通输出价计费，总成本（`$0.012087`，1.000×）无误，但 Langfuse 看板无法分析 Claude 推理 token 占比。

### 发现 #3：OpenAI 不带 `include_usage` 的流式请求，网关自动向上游注入 `stream_options.include_usage=true` 且向客户端原样透传末包 usage chunk（实测 + 推断）
- **现象**：客户端发 `chat.completions.create(stream=True)` 且**不传 `stream_options`** 时：
  1. 上游 `mock_bridge` 实测收到被网关改写后的请求体：`stream_options: {"include_usage": true}`。
  2. 网关 Redis 扣费与 Langfuse 看板均精确记录 1.000× token 与成本（`cached` `$0.0033475`、`reasoning` `$0.009150`）。
  3. **与 LiteLLM Proxy 剥离末包不同**，Langfuse AI Gateway **把上游返回的末包 usage chunk 原样透传给了客户端**（实测客户端 `stream_usages` 收到完整 `prompt_tokens` / `completion_tokens` / `details`）。
- **双面影响**：
  - 正面：彻底治好了 tracecheck 发现 #13（OpenAI 流式默认 $0），无论网关侧还是客户端侧都能拿到真实用量。
  - 副作用（实测 + 推断）：当客户端同时开启 OpenLLMetry / OpenInference 导出到同一 Langfuse 时，原本为 0× 的客户端插桩现在也会记录完整用量，与网关叠加立即变为 **2.000×**（表 2.2 已实测）；此外，若旧客户端严格假设未开 `include_usage` 时每个 SSE chunk 均含非空 `choices[0]`，透传的 `choices: []` 末包可能触发客户端解析异常（推断，未测旧客户端）。

### 发现 #4：不支持 Google Gemini 原生端点，且 `GOOGLE_AI_STUDIO` 连接禁止配置自定义 `baseURL`（实测 + 镜像源码核查）
- **现象**：
  1. 使用官方 `google-genai==3.6.1` 将 `base_url` 指向网关（`http://127.0.0.1:44601`）调用 `gemini-2.5-pro`，网关直接返回（实测）：
     ```text
     google.genai.errors.ClientError: 404 Not Found. {'message': '', 'status': 'Not Found'}
     ```
  2. 尝试通过 `aiGateway.createConnection` 创建指向本地 mock 的 `GOOGLE_AI_STUDIO` 连接时，Langfuse Web 返回精确错误（实测）：
     ```text
     400 BAD_REQUEST: Google AI Studio connections do not support a custom base URL or extra headers
     ```
  3. 核查 `docker.langfuse.com/langfuse/langfuse:4`（`4.88.0`）镜像内服务端打包产物确认（未对其他 provider 逐一发请求实测）：
     - `/app/web/.next/server/chunks/web_src_features_ai-gateway_server_provider_1c2rz31_0euqi._.js` 中，`GOOGLE_AI_STUDIO` 硬编码 `baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai"`，且 `apiFormats` 仅为 `["openai.chat-completions", "openai.embeddings"]`；
     - `/app/web/.next/server/chunks/[root-of-the-server]__055f7-7m75t9i._.js`（连接校验函数 `N` 与模块 `802849`）及 `/app/web/.next/server/chunks/web_src_features_ai-gateway_1p_-fcyhnw5-m._.js`（模块 `512739`）显示，允许自定义 `baseURL` / `extraHeaders` 的 provider 仅为 `OPENAI`、`ANTHROPIC`、`OPENROUTER`（另 `AZURE` 需填写 Microsoft Foundry 资源名），其余 provider（含 `GOOGLE_AI_STUDIO`、`BEDROCK`、`VERTEX`、`XAI`、`VERCEL`）传入自定义 `baseURL` 或 `extraHeaders` 均直接抛出上述 `InvalidRequestError`。
  4. 通过 `OPENAI` 连接（`mock-openai`）挂载 `gemini-2.5-pro` 时，裸模型名报 `400 BadRequestError: Error code: 400 - Invalid gateway model`，加上连接名前缀 `mock-openai:gemini-2.5-pro` 后可成功转发并按 `gemini-2.5-pro` 精确计价（`$0.009150`，1.000×）（实测）。

### 发现 #5：将组织 `ingestionMode` 切为 `NONE` 时，既有 API Key 的预算上限（Spend Limit）静默失效（实测）
- **脚本与原始数据**：[run_budget_and_modes_test.py](run_budget_and_modes_test.py)（`--manage-stack`，端口 `45300–45322`），完整原始输出见 [gateway_budget_and_modes.json](gateway_budget_and_modes.json)（`test_b_finding5_none_mode_budget`）。
- **现象（全部实测）**：
  1. 在 `ingestionMode="NONE"` 下调用 `aiGateway.createApiKey` 创建**新**的带 `$0.005/DAILY` 预算上限 Key，Langfuse Web 明确拒绝（`step_b1_create_budget_key_in_none`）：
     ```text
     400 BAD_REQUEST: Please switch to ingestion mode usage to enable this
     ```
  2. **但反过来**：先在 `USAGE` 模式下创建带 `$0.005/DAILY` 限额的 Key（`step_b2`，HTTP 200），再调用 `aiGateway.updateConfig` 将组织切换为 `ingestionMode="NONE"`（`step_b3`），接口返回 **`200 OK`**，没有任何警告或阻断。
  3. 切换为 `NONE` 后，用该 `$0.005/DAILY` 限额 Key 连续发起 3 次 `openai/chat/cached`（`gpt-5`，单次 `$0.0033475`，合计 `$0.0100425`，已超限额 2 倍，`step_b4`）：**3/3 全部返回 HTTP 200 成功**，Langfuse 落库 observation 为 `0`，网关 debug 日志全部显示 `capture_complete=false`、完全未触发 `ai_gateway::spend`，Redis 扣费增量为 `$0.0`。
  4. 将同一组织切回 `USAGE` 后重新用同一个 Key 调用（`step_b5`）：
     - 第 1 次 HTTP 200，Redis 累计扣费 `0.0 -> 0.0033475`（`NONE` 期间的 3 次调用既未拦截也未追计）；
     - 第 2 次 HTTP 200，Redis 累计扣费 `0.0033475 -> 0.006695`，同时 Redis 写入告警标记键 `gateway-spend:...:alerted:0.005 = 1`；
     - 第 3 次在网关 `resolution` 阶段立即被拦截（`reason="spend_limit_exceeded"`），返回精确报错：
       ```text
       RateLimitError: Error code: 429 - This API key has spent $0.01 of its $0.01 daily budget. The budget resets at 2026-12-02T00:00:00Z.
       ```
       （注：被 429 拦截的请求在 `USAGE` 模式下也会在 Langfuse 中记入 1 条 `usageDetails: {}`、`totalCost: null` 的空 observation。）
  5. **关于 429 文案显示 `$0.01` 的原因实证（`step_b6_control_fresh_key_in_usage`）**：另建一把全新 `$0.005/DAILY` Key 全程留在 `USAGE` 模式调用，结果与步骤 4 逐次完全一致——第 2 次后 Redis 实记 `$0.006695` 并写入 `:alerted:0.005 = 1`，第 3 次返回相同 429 文案。这证实底层预算判断确实按精确的 `$0.005` 执行，报错文案只是将已花费（`$0.006695`）和限额（`$0.005`）按两位小数四舍五入格式化显示为 `$0.01`。
- **影响（推断）**：既造成合规/去重关闭 `ingestionMode="NONE"` 时的预算安全缺口，也使发现 #1 无法通过“网关设 `NONE` 保留限额 + 客户端走 OTel 追踪”来规避。

### 发现 #6：计费精度、Anthropic 1h 缓存、大载荷与流式中断处理整体表现优秀（实测，正面结论）
- **Anthropic 5m / 1h / 混合缓存全链路精确**：无论非流式还是流式（`cache_creation` TTL 明细仅在 `message_start` 出现），网关均准确解析并拆分 `input_cache_creation_5m`（`$3.75/M`）与 `input_cache_creation_1h`（`$6.00/M`），且 **Gateway Rust 引擎的 Redis 实时扣费** 与 **Langfuse Worker 看板 `totalCost`** 在全部 20+ 成功场景中逐条一致到小数点后 9 位（1.000×）。
- **大载荷优雅降级（仅限网关自身写入 Langfuse 的那一份遥测）**：默认允许最大 `16 MiB` 请求体（17 MiB 实测返回 `413 request_too_large: Request body exceeds gateway limit`）。发送 `8 MiB` 文本请求时正常透传上游；网关自身遥测对超过 `5 MiB`（`5242880` 字节）的输入自动省略原文并在 metadata 中显式标注 `langfuse.gateway.request.input_omitted="size_limit"`，同时完整保留 token 与成本（1.000×）。就**网关自己写入 Langfuse 的那一份**而言，这避免了 OTel Collector 4 MiB 整批丢弃（发现 #10/#21）和属性截断破坏 JSON（发现 #23）的问题；但若客户端另走 OTel 导出到 Collector / Langfuse，客户端那一路照样受这些限制。
- **流式异常不丢已收到的输入 token**：在非缓冲 SSE 下，无论是客户端读完 `message_start` 后立即 `stream.close()` / TCP 断连（`level="WARNING"`, `statusMessage="Client cancelled the response"`），还是上游中途断流（`level="ERROR"`, `statusMessage="Provider transport error (HTTP 200)"`），网关均保留了 `message_start` 里已收到的 1954 个输入/缓存 token（及占位输出 1）并正常落库、按已收到的 usage 计费 `$0.00075675`（注：Anthropic 真实服务端对中断请求的计费策略未测），未出现 OpenLLMetry 整条调用消失的问题（发现 #9）。

### 发现 #7：网关对上游请求头实施白名单过滤，剥离自定义业务头与出站 `traceparent`（实测）
- **现象**：上游 `mock_bridge` 实测只收到白名单头（Anthropic：`accept`, `accept-encoding`, `anthropic-version`, `content-length`, `content-type`, `host`, `x-api-key`；OpenAI：`accept`, `accept-encoding`, `authorization`, `content-length`, `content-type`, `host`）。客户端发送的自定义 `x-tracecheck-*` 头和 `traceparent` 均不会透传给上游提供商（而入站 `traceparent` 会被网关自身消费，用于关联 Langfuse 里的 `traceId`）。
- **说明**：对于需要向下游自托管模型或兼容代理传递自定义请求头的场景，只能通过连接级 `extraHeaders` 静态配置，不能由客户端按请求动态透传。

---

## 4. 测试局限性

1. **Mock 上游替代真实 API**：全部测试均对接本地 `mock_anthropic.py` 与 `mock_openai.py`，未调用真实 Anthropic / OpenAI / Google API。由于 `GOOGLE_AI_STUDIO`、`VERTEX`、`BEDROCK` 均不允许配置自定义 `baseURL`，未能端到端实测真实 Google AI Studio OpenAI 兼容端点返回 Gemini thinking token 时的实际字段映射（仅通过 `mock-openai:gemini-2.5-pro` 验证了网关对 OpenAI 兼容格式下 `gemini-2.5-pro` 的计价）。
2. **OpenLIT 未测**：`openlit==1.45.0` 将依赖锁死在 `anthropic<1.0` / `openai<3.0`（见主仓库 README 发现 #17），本次未构造覆盖依赖的独立 venv 测试 OpenLIT × 网关组合。
3. **非计费功能未全覆盖**：未测试高并发下的 Redis spend limit 原子性、上游响应体超过 `4 MiB` 时的截断行为（二进制字符串可见 `response body exceeded maximum allowed 4 MiB limit`）、Guardrails、Rate Limit 或多节点部署。
4. **本地复现依赖隔离配置**：[docker-compose.yml](docker-compose.yml) 的环境变量清单与本地随机密钥生成方式见 [.env.example](.env.example)；也可用 `uv run --with openai --with anthropic --with opentelemetry-sdk --with opentelemetry-exporter-otlp-proto-http python3 industry/langfuse-gateway/run_budget_and_modes_test.py --manage-stack` 直接在内存中生成临时密钥一键复跑预算/摄取模式与 `ANTHROPIC_OPEN_TELEMETRY=false` 对照。测试结束时已按规范清理全部 `ind-langfuse-gateway-*` 容器、网络、数据卷及临时文件，未留存任何密钥。
