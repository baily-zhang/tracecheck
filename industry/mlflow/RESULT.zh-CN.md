[English](RESULT.md) | 中文

# MLflow Tracing 测试结果

> **未解决**：安装 `litellm` 时的 `mlflow.anthropic.autolog()` 1 小时缓存计价路径尚未补测（源码 `calculate_cost_by_model_and_token_usage` 只要能 `import litellm` 就会走 `litellm.cost_per_token`，且源码注释写明 `litellm` 接口不接受 `cache_creation_input_tokens_above_1hr`；`pip install mlflow[genai]` 等常见装法可能带上 `litellm`）。本文所有“autolog 1 小时缓存计价正确”的结论**仅适用于未安装 `litellm` 的环境**。
> **修订说明**：2026-12-01 已按 `industry/REVIEW-wave1.md` 第 1 节审核意见修订事实误差（20 MiB 批量阈值、存储放大归因、gRPC 源码证据）及措辞（Gemini 双 span 定性、Anthropic docstring 声明限制、`litellm` 限定）。

## 1. 服务、版本与运行方式

- **服务**：MLflow Tracing（PyPI `mlflow`，本机运行 `mlflow server` + SQLite 后端；未拉取 Docker 镜像）
- **测试日期**：2026-12-01
- **核心包版本（实测，由 `uv` 解析）**：
  - `mlflow==3.18.0`（含 `mlflow-tracing`、`mlflow-skinny`；**未安装 `litellm`**，成本计算走 MLflow 内置价格表 `mlflow.utils.providers.cost_per_token`）
  - Provider SDK：`anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`
  - OTel SDK / Exporter：`opentelemetry-sdk==1.45.2`、`opentelemetry-exporter-otlp-proto-http==1.45.2`
  - 第三方插桩栈：
    - OpenLLMetry：`opentelemetry-instrumentation-anthropic==0.63.1`、`opentelemetry-instrumentation-openai==0.63.1`、`opentelemetry-instrumentation-google-generativeai==0.63.1`
    - OpenInference：`openinference-instrumentation-anthropic==3.3.9`、`openinference-instrumentation-openai==0.1.77`、`openinference-instrumentation-google-genai==1.6.7`
- **本地服务启动命令与配置**（端口均在独占范围 `41100–41199`）：
  ```bash
  uv run --no-project --with mlflow mlflow server \
    --host 127.0.0.1 --port 41100 \
    --backend-store-uri sqlite:///<abs>/industry/mlflow/_tmp_mlflow.db \
    --default-artifact-root <abs>/industry/mlflow/_tmp_artifacts \
    --workers 1
  ```
  - 默认配置即可支持 OTLP/HTTP 接收端 `POST http://127.0.0.1:41100/v1/traces`（MLflow 3.18 默认 backend store 即为 SQLite；注意本地旧 `./mlruns` file store 不支持 REST OTLP 摄取，会返回 501）。
  - **OTLP 接入必需 Header**：`x-mlflow-experiment-id: <experiment_id>`。
  - **Mock Provider 端口**：Anthropic `41111`/`41114`/`41121`/`41125`、OpenAI `41112`/`41122`、Gemini `41113`/`41123`，全程无真实 API 调用。
- **MLflow 内置价格表（实测核对 `mlflow.utils.providers._lookup_model_info`）**：
  - `claude-sonnet-4-5` (`anthropic`)：input `$3.00/M`，cache_read `$0.30/M`，cache_write (5m) `$3.75/M`，cache_write (>1h) `$6.00/M`，output `$15.00/M`（与官方价完全一致）
  - `gpt-5` (`openai`)：input `$1.25/M`，cache_read `$0.125/M`，output `$10.00/M`（与官方价完全一致）
  - `gemini-2.5-pro` (`gemini`)：input `$1.25/M`，cache_read `$0.125/M`，output `$10.00/M`（与官方价完全一致；当 span 的 `mlflow.llm.provider` 为 `google` 时单 provider 查找返回 `None`，随后回落无 provider 全局扫描命中 `gemini-2.5-pro`）

---

## 2. 测试结果总表

### 2.1 第一部分：MLflow 后端（OTLP/HTTP `/v1/traces`）

> 所有结果均由 `MlflowClient.search_traces()` 读回。MLflow 将 OTLP span 属性翻译为规范化字段 `mlflow.chat.tokenUsage` / `trace.info.token_usage`，并计算 `mlflow.llm.cost` / `trace_metadata["mlflow.trace.cost"]`。表中 token 为同一次调用产生的全部 trace 汇总值（`in / cache_read / cache_write / 1h / out / reasoning / total`），`—` 表示 MLflow `tokenUsage` 结构中无该字段。

#### Anthropic（模型 `claude-sonnet-4-5`）

| 场景 | 插桩栈 | 发送 span | 存储 trace/span | 存储 token (`in/cr/cw/1h/out/reas/tot`) | 真值 token (`in/cr/cw/1h/out/reas/tot`) | MLflow 成本 | 真值成本 | 结论 |
|---|---|---:|---:|---|---|---:|---:|---|
| `create/cache_write` | `openllmetry` | 2 | 2 / 2 | 3874 / 0 / 3800 / — / 222 / — / 4096 | 1937 / 0 / 1900 / 0 / 111 / 0 / 2048 | $0.017802 | $0.008901 | ❌ 重复计数 **2.000×**（SDK 原生 span + OpenLLMetry） |
| `create/cache_read` | `openllmetry` | 2 | 2 / 2 | 3908 / 3800 / 26 / — / 246 / — / 4154 | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | $0.0051735 | $0.00258675 | ❌ 重复计数 **2.000×** |
| `create_stream/cumulative` | `openllmetry` | 2 | 2 / 2 | 3908 / 3800 / 26 / — / 247 / — / 4155 | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | $0.0051885 | $0.00258675 | ❌ 重复计数 + 流式占位 +1 (**2.006×**) |
| `create/thinking` | `openllmetry` | 2 | 2 / 2 | 58 / 0 / 0 / — / 1600 / — / 1658 | 29 / 0 / 0 / 0 / 800 / 650 / 829 | $0.024174 | $0.012087 | ❌ 重复计数 **2.000×**；`tokenUsage` 无 reasoning 字段 |
| `create/cache_write_1h` | `openllmetry` | 2 | 2 / 2 | 3874 / 0 / 3800 / — / 222 / — / 4096 | 1937 / 0 / 1900 / 1900 / 111 / 0 / 2048 | $0.017802 | $0.013176 | ❌ **1.351×**（2× 重复叠加 1h 按 5m 计价） |
| `create/cache_write_mixed` | `openllmetry` | 2 | 2 / 2 | 3874 / 0 / 3800 / — / 222 / — / 4096 | 1937 / 0 / 1900 / 1500 / 111 / 0 / 2048 | $0.017802 | $0.012276 | ❌ **1.450×**（2× 重复叠加 1h 按 5m 计价） |
| `create/cache_write` | `openinference` | 1 | 1 / 1 | 1937 / 0 / 1900 / — / 111 / — / 2048 | 1937 / 0 / 1900 / 0 / 111 / 0 / 2048 | $0.008901 | $0.008901 | ✅ |
| `create/cache_read` | `openinference` | 1 | 1 / 1 | 1954 / 1900 / 13 / — / 123 / — / 2077 | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | $0.00258675 | $0.00258675 | ✅ |
| `create_stream/cumulative` | `openinference` | 1 | 1 / 1 | 1954 / 1900 / 13 / — / 123 / — / 2077 | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | $0.00258675 | $0.00258675 | ✅ |
| `create/thinking` | `openinference` | 1 | 1 / 1 | 29 / 0 / 0 / — / 800 / — / 829 | 29 / 0 / 0 / 0 / 800 / 650 / 829 | $0.012087 | $0.012087 | ⚠️ 成本与总输出对；`tokenUsage` 丢弃 reasoning 细分（原始属性保留） |
| `create/cache_write_1h` | `openinference` | 1 | 1 / 1 | 1937 / 0 / 1900 / — / 111 / — / 2048 | 1937 / 0 / 1900 / 1900 / 111 / 0 / 2048 | $0.008901 | $0.013176 | ❌ **0.676×**（全部按 5m 计价，少算 32.4%） |
| `create/cache_write_mixed` | `openinference` | 1 | 1 / 1 | 1937 / 0 / 1900 / — / 111 / — / 2048 | 1937 / 0 / 1900 / 1500 / 111 / 0 / 2048 | $0.008901 | $0.012276 | ❌ **0.725×**（全部按 5m 计价，少算 27.5%） |
| `create/cache_write` | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1 | 1 / 1 | 1937 / 0 / 1900 / — / 111 / — / 2048 | 1937 / 0 / 1900 / 0 / 111 / 0 / 2048 | $0.008901 | $0.008901 | ✅（兼容旧键 `cache_creation.input_tokens`） |
| `create/cache_read` | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1 | 1 / 1 | 1954 / 1900 / 13 / — / 123 / — / 2077 | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | $0.00258675 | $0.00258675 | ✅ |
| `create_stream/cumulative` | `openllmetry` (`ANTHROPIC_OPEN_TELEMETRY=false`) | 1 | 1 / 1 | 1954 / 1900 / 13 / — / 124 / — / 2078 | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | $0.00260175 | $0.00258675 | ❌ **1.006×**（OpenLLMetry 流式占位 +1） |
| `create/cache_write_1h` | `sdk_native_only`（仅 SDK 原生 span） | 1 | 1 / 1 | 1937 / 0 / 1900 / — / 111 / — / 2048 | 1937 / 0 / 1900 / 1900 / 111 / 0 / 2048 | $0.008901 | $0.013176 | ❌ **0.676×**（SDK 已送 1h 私有字段，但 MLflow OTLP 翻译层未读取） |

#### OpenAI（模型 `gpt-5`）

| 场景 | 插桩栈 | 发送 span | 存储 trace/span | 存储 token (`in/cr/out/reas/tot`) | 真值 token (`in/cr/out/reas/tot`) | MLflow 成本 | 真值成本 | 结论 |
|---|---|---:|---:|---|---|---:|---:|---|
| `chat/cached` | `openllmetry` | 1 | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅（正确处理 OpenAI 包含语义） |
| `chat/reasoning` | `openllmetry` | 1 | 1 / 1 | 120 / 0 / 900 / — / 1020 | 120 / 0 / 900 / 640 / 1020 | $0.00915 | $0.00915 | ⚠️ 成本对（无 Langfuse #14 重复计费）；`tokenUsage` 无 reasoning |
| `chat_stream_no_usage/cached` | `openllmetry` | 1 | 1 / 1 | 无 (`None`) | API 无 usage | 无 ($0) | $0 | ⚠️ 静默空用量，无缺失标记 |
| `chat_stream_usage/cached` | `openllmetry` | 1 | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |
| `responses/cached` | `openllmetry` | 1 | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |
| `responses/reasoning` | `openllmetry` | 1 | 1 / 1 | 120 / 0 / 900 / — / 1020 | 120 / 0 / 900 / 640 / 1020 | $0.00915 | $0.00915 | ⚠️ 成本对；`tokenUsage` 无 reasoning |
| `chat/cached` | `openinference` | 1 | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |
| `chat/reasoning` | `openinference` | 1 | 1 / 1 | 120 / 0 / 900 / — / 1020 | 120 / 0 / 900 / 640 / 1020 | $0.00915 | $0.00915 | ⚠️ 成本对；`tokenUsage` 无 reasoning |
| `chat_stream_no_usage/cached` | `openinference` | 1 | 1 / 1 | 无 (`None`) | API 无 usage | 无 ($0) | $0 | ⚠️ 静默空用量，无缺失标记 |
| `chat_stream_usage/cached` | `openinference` | 1 | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |
| `responses/cached` | `openinference` | 1 | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |
| `responses/reasoning` | `openinference` | 1 | 1 / 1 | 120 / 0 / 900 / — / 1020 | 120 / 0 / 900 / 640 / 1020 | $0.00915 | $0.00915 | ⚠️ 成本对；`tokenUsage` 无 reasoning |

#### Gemini（模型 `gemini-2.5-pro`）

| 场景 | 插桩栈 | 发送 span | 存储 trace/span | 存储 token (`in/cr/out/reas/tot`) | 真值 token (`in/cr/out/reas/tot`) | MLflow 成本 | 真值成本 | 结论 |
|---|---|---:|---:|---|---|---:|---:|---|
| `generate/thinking` | `openinference` | 1 | 1 / 1 | 120 / 0 / 900 / — / 1020 | 120 / 0 / 900 / 640 / 1020 | $0.00915 | $0.00915 | ⚠️ 成本与总输出对；`tokenUsage` 无 reasoning |
| `generate/cached` | `openinference` | 1 | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |
| `stream/thinking` | `openinference` | 1 | 1 / 1 | 120 / 0 / 900 / — / 1020 | 120 / 0 / 900 / 640 / 1020 | $0.00915 | $0.00915 | ⚠️ 成本与总输出对；`tokenUsage` 无 reasoning |
| `generate/thinking` | `openllmetry` | 1 | 1 / 1 | 120 / 0 / 900 / — / 1020 | 120 / 0 / 900 / 640 / 1020 | $0.00915 | $0.00915 | ⚠️ 成本与总输出对；`tokenUsage` 无 reasoning |
| `generate/cached` | `openllmetry` | 1 | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |
| `stream/thinking` | `openllmetry` | 1 | 1 / 1 | 120 / 0 / 900 / — / 1020 | 120 / 0 / 900 / 640 / 1020 | $0.00915 | $0.00915 | ⚠️ 成本与总输出对；`tokenUsage` 无 reasoning |

#### OTLP 后端大载荷、批量、协议与拓扑边界测试

| 场景 | 协议 / 处理器 | 发送 span（载荷大小） | 存储 trace/span | 截断 / 错误 | 结论 |
|---|---|---:|---:|---|---|
| 缺少 `x-mlflow-experiment-id` Header | OTLP/HTTP | — | 0 | HTTP 422（见发现 #7） | ⚠️ 强制要求 MLflow 私有 Header |
| `payload/text_8m` (`openinference`) | OTLP/HTTP + Simple | 3（单 span 16.0 MB） | 3 / 3 | 无截断（`spanInputs` 8,008,928 B；SQLite `spans.content` 24,029,759 B） | ✅ 全量送达（MLflow 放大收到量 1.5×；叠加 OpenInference 共 3× 原始 prompt） |
| `payload/text_8m` (`openinference`) | OTLP/HTTP + Batch | 3（单 span 16.0 MB） | 3 / 3 | 无截断 | ✅ 全量送达 |
| `payload/text_8m` (`openllmetry`) | OTLP/HTTP + Simple / Batch | 6（单 span 8.0 MB） | 6 / 6 | 无截断（SQLite `spans.content` 16,010,571 B） | ✅ 全量送达（MLflow 放大收到量 2.0×） |
| `10 × 250 KiB` (`openinference`) | OTLP/HTTP + Batch | 10（5,128,970 B） | 10 / 10 | 无错误（`in=19,540` 全齐） | ✅ 全量送达 |
| `10 × 250 KiB` (`openllmetry`) | OTLP/HTTP + Batch | 20（2,564,780 B） | 20 / 20 | 无错误（`in=39,080` 含重复） | ✅ 全量送达 |
| `40 × 250 KiB` (`openinference`) | OTLP/HTTP + Batch | 40（20,515,880 B < 20 MiB） | 40 / 40 | 无错误（`in=78,160` 全齐；注：20,515,880 B 未达 20 MiB = 20,971,520 B） | ✅ 全量送达 |
| `45 × 250 KiB` (`openinference`) | OTLP/HTTP + Batch | 45（23,080,365 B，约 23.1 MB > 20 MiB） | 45 / 45 | 无错误（审核复跑实测；SQLite 单 span `content` 771,515 B，客户端 span 属性 512,897 B = 1.50×） | ✅ 无默认 20 MiB 截断/拒绝 |
| `payload/text_8m` & `10 × 250 KiB` | **OTLP/gRPC** | 3 / 10 | **0 / 0** | 源码确认 `mlflow/server` 仅有 FastAPI `/v1/traces`（`otel_api.py`），无 gRPC 服务；连 HTTP/1.1 端口报错 `Failed parsing HTTP/2 ... (Trying to connect an http1.x server (HTTP status 403))` | ❌ **不提供 OTLP/gRPC 接收端** |
| 单 trace 内父子双 usage span（`manual.chat` -> `auto.chat`） | OTLP/HTTP | 2（父子） | 1 / 2 | trace 级 `in=2006, out=300, cost=$0.0033475` (**1.00×**) | ✅ **父子嵌套在 trace 级自动去重** |
| 单 trace 内兄弟双 usage span（`app.request` 下 OpenLLMetry + SDK 原生） | OTLP/HTTP | 3（父 + 2 兄弟） | 1 / 3 | trace 级 `in=3908, out=246, cost=$0.0051735` (**2.00×**) | ❌ 兄弟节点不去重 |

---

### 2.2 第二部分：MLflow 自带插桩（`mlflow.*.autolog()`）

> 每个 provider 在独立 `uv` 进程中运行，直接上报到本地 MLflow server，再由 `MlflowClient.search_traces()` 读回。

#### `mlflow.anthropic.autolog()`（`anthropic==2.15.0`，模型 `claude-sonnet-4-5`）

| 场景 | 存储 trace/span | trace 级 token (`in/cr/cw/1h/out/reas/tot`) | 真值 token (`in/cr/cw/1h/out/reas/tot`) | MLflow 成本 | 真值成本 | 结论 |
|---|---:|---|---|---:|---:|---|
| `create/cache_write` | 1 / 1 | 1937 / 0 / 1900 / 0 / 111 / — / 2048 | 1937 / 0 / 1900 / 0 / 111 / 0 / 2048 | $0.008901 | $0.008901 | ✅ |
| `create/cache_read` | 1 / 1 | 1954 / 1900 / 13 / 0 / 123 / — / 2077 | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | $0.00258675 | $0.00258675 | ✅ |
| `create/thinking` | 1 / 1 | 29 / 0 / 0 / 0 / 800 / — / 829 | 29 / 0 / 0 / 0 / 800 / 650 / 829 | $0.012087 | $0.012087 | ⚠️ 成本与总输出对；不记录 reasoning 字段 |
| `create/cache_write_1h` | 1 / 1 | 1937 / 0 / 1900 / **1900** / 111 / — / 2048 | 1937 / 0 / 1900 / 1900 / 111 / 0 / 2048 | **$0.013176** | $0.013176 | ✅ **正确提取 1h TTL 并按 $6/M 计价（仅限未安装 `litellm` 时）** |
| `create/cache_write_mixed` | 1 / 1 | 1937 / 0 / 1900 / **1500** / 111 / — / 2048 | 1937 / 0 / 1900 / 1500 / 111 / 0 / 2048 | **$0.012276** | $0.012276 | ✅ **正确拆分 5m (400) + 1h (1500) 计价（仅限未安装 `litellm` 时）** |
| `async_create/cache_read` | 1 / 1 | 1954 / 1900 / 13 / 0 / 123 / — / 2077 | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | $0.00258675 | $0.00258675 | ✅ |
| `create_stream/output_only` | 1 / 1 | **无 (`None`)** | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | **无 ($0)** | $0.00258675 | ❌ **流式无 token、无成本，输出仅存 `<anthropic.Stream object ...>`** |
| `create_stream/cumulative` | 1 / 1 | **无 (`None`)** | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | **无 ($0)** | $0.00258675 | ❌ **流式无 token、无成本** |
| `create_stream/thinking` | 1 / 1 | **无 (`None`)** | 29 / 0 / 0 / 0 / 800 / 650 / 829 | **无 ($0)** | $0.012087 | ❌ **流式无 token、无成本** |
| `create_stream/cache_write_1h` | 1 / 1 | **无 (`None`)** | 1937 / 0 / 1900 / 1900 / 111 / 0 / 2048 | **无 ($0)** | $0.013176 | ❌ **流式无 token、无成本** |
| `async_create_stream/cumulative` | 1 / 1 | **无 (`None`)** | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | **无 ($0)** | $0.00258675 | ❌ **异步流式无 token、无成本** |
| `stream_helper/cumulative` (`messages.stream()`) | **0 / 0** | **整条调用丢失** | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | **无 ($0)** | $0.00258675 | ❌ **完全未插桩，0 trace / 0 span** |
| 混合配置：全局 OTel TracerProvider + `mlflow.anthropic.autolog()` (`create/cache_read`) | **2 / 2** | 3908 / 3800 / 26 / 0 / 246 / — / 4154 | 1954 / 1900 / 13 / 0 / 123 / 0 / 2077 | **$0.0051735** | $0.00258675 | ❌ **2.000×**（`Messages.create` + SDK 原生 `anthropic.messages.create`） |

#### `mlflow.openai.autolog()`（`openai==3.61.0`，模型 `gpt-5`）

| 场景 | 存储 trace/span | trace 级 token (`in/cr/out/reas/tot`) | 真值 token (`in/cr/out/reas/tot`) | MLflow 成本 | 真值成本 | 结论 |
|---|---:|---|---|---:|---:|---|
| `chat/cached` | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |
| `chat/reasoning` | 1 / 1 | 120 / 0 / 900 / — / 1020 | 120 / 0 / 900 / 640 / 1020 | $0.00915 | $0.00915 | ⚠️ 成本与总输出对；不记录 reasoning 字段 |
| `chat_stream_usage/cached` | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |
| `chat_stream_usage/reasoning` | 1 / 1 | 120 / 0 / 900 / — / 1020 | 120 / 0 / 900 / 640 / 1020 | $0.00915 | $0.00915 | ⚠️ 成本与总输出对；不记录 reasoning 字段 |
| `chat_stream_no_usage/cached` | 1 / 1 | 无 (`None`) | API 无 usage | 无 ($0) | $0 | ⚠️ 与 API 一致，无缺失标记 |
| `responses/cached` | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |
| `responses/reasoning` | 1 / 1 | 120 / 0 / 900 / — / 1020 | 120 / 0 / 900 / 640 / 1020 | $0.00915 | $0.00915 | ⚠️ 成本与总输出对；不记录 reasoning 字段 |
| `responses_stream/cached` | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |
| `responses_stream/reasoning` | 1 / 1 | 120 / 0 / 900 / — / 1020 | 120 / 0 / 900 / 640 / 1020 | $0.00915 | $0.00915 | ⚠️ 成本与总输出对；不记录 reasoning 字段 |
| `async_chat/cached` | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |
| `async_chat_stream_usage/cached` | 1 / 1 | 2006 / 1920 / 300 / — / 2306 | 2006 / 1920 / 300 / 0 / 2306 | $0.0033475 | $0.0033475 | ✅ |

#### `mlflow.gemini.autolog()`（`google-genai==3.6.1`，模型 `gemini-2.5-pro`）

| 场景 | 存储 trace/span | trace 级 token (`in/cr/out/reas/tot`) | span 级 cost 之和 vs trace 级 cost | 真值成本 | 结论 |
|---|---:|---|---|---:|---|
| `generate/cached` | 1 / **2** (`generate_content` + `_generate_content`) | 2006 / 1920 / 300 / — / 2306 | span 之和 **$0.006695 (2.00×)**；trace 级 `$0.0033475 (1.00×)` | $0.0033475 | ⚠️ 故意产生父子 2 个 LLM span（MLflow 内部按 trace 去重为 1.00× 属设计行为；仅按 span 自行求和的下游会 2×，推断） |
| `generate/thinking` | 1 / **2** (`generate_content` + `_generate_content`) | 120 / 0 / 900 / — / 1020 | span 之和 **$0.018300 (2.00×)**；trace 级 `$0.009150 (1.00×)` | $0.00915 | ⚠️ 同上（父子 2 个 span，trace 级去重后正确）；正确把 `thoughtsTokenCount` 加进 `output_tokens`；无 reasoning 字段 |
| `async_generate/thinking` | 1 / **2** (`AsyncModels.generate_content` + `AsyncModels._generate_content`) | 120 / 0 / 900 / — / 1020 | span 之和 **$0.018300 (2.00×)**；trace 级 `$0.009150 (1.00×)` | $0.00915 | ⚠️ 同上 |
| `stream/cached` | **0 / 0** | **整条调用丢失** | **无 ($0)** | $0.0033475 | ❌ **`generate_content_stream` 未插桩，0 trace / 0 span** |
| `stream/thinking` | **0 / 0** | **整条调用丢失** | **无 ($0)** | $0.00915 | ❌ **0 trace / 0 span** |
| `async_stream/thinking` | **0 / 0** | **整条调用丢失** | **无 ($0)** | $0.00915 | ❌ **0 trace / 0 span** |

---

## 3. 核心发现（Findings）

1. **`mlflow.anthropic.autolog()` 完全不记录任何流式调用的 token 与成本，`messages.stream()` 更是整条调用消失（实测）**
   - `client.messages.create(stream=True)`（同步和异步，包括 `output_only`、`cumulative`、`thinking`、`cache_write_1h` 共 5 个场景）都会生成 1 个 `Messages.create` span，但 `mlflow.chat.tokenUsage` 和 `mlflow.llm.cost` 均为 `None`（计费 $0），`mlflow.traceOutputs` 只存了对象 repr 字符串 `"<anthropic.Stream object at 0x...>"`。没有任何告警或缺失标记。
   - `client.messages.stream()` 助手方法（`stream_helper/cumulative`）没有被 `safe_patch`，直接产生 **0 trace / 0 span**，调用从监控中完全消失。
   - 机制确认：`mlflow/anthropic/__init__.py` 仅 patch `Messages.create` / `AsyncMessages.create`，未包装流迭代器。**补充说明**：这是 `mlflow.anthropic.autolog()` docstring 中已声明的限制（`"Streaming is not recorded."`），但运行时没有任何警告，span 上也看不出 usage 缺失；对生产环境中普遍使用流式的 Claude 应用来说，启用 `mlflow.anthropic.autolog()` 会导致流式成本与 token 归零或消失。（对比：下面 `mlflow.gemini.autolog()` 的流式缺失在 docstring 中**并未声明**。）

2. **`mlflow.gemini.autolog()` 不记录任何流式调用（0 trace）（实测）**
   - **流式全丢（未披露限制）**：`generate_content_stream`（同步与 `aio` 异步共 3 个场景）均产生 **0 trace / 0 span**，原因是 `mlflow/gemini/__init__.py` 只 patch 了 `generate_content` 和 `_generate_content`，没有 patch `generate_content_stream`；且与 Anthropic 不同，该限制在 `mlflow.gemini.autolog()` 的 docstring 中**未声明**。
   - **⚠️ 注意事项（非缺陷，设计行为）**：非流式每次 `generate_content` 会产生 2 个父子嵌套的 `LLM` span（`Models.generate_content` -> `Models._generate_content`），两个 span 都带有完整的 `mlflow.chat.tokenUsage` 和 `mlflow.llm.cost`。核对源码 `mlflow/gemini/__init__.py` 确认这是有意为之（SDK 在 `generate_content` 内部循环调用 `_generate_content` 以支持自动函数调用），且 `_aggregate_from_nodes` 的 docstring 明确写明会跳过已有祖先数据的节点，因此 MLflow 内部按 trace 去重后结果为 **1.00× 是设计行为，不是碰巧**。只有对 MLflow span 自行按 span 求和、或转发到不做父子去重的下游时才会出现 **2.00×**（**推断**，未实测）。

3. **OTLP 后端丢弃 1 小时缓存写入时长信息，成本少算 27.5%–32.4%；而 `mlflow.anthropic.autolog()` 非流式路径在未安装 `litellm` 时完全算对（实测）**
   - MLflow 3.18 内置价格表 `mlflow.utils.providers._cost_from_model_info` 已经支持 `cache_creation_input_tokens_above_1hr`（`claude-sonnet-4-5` 的 1h 单价 `$6/M` vs 5m `$3.75/M`）。
   - **在未安装 `litellm` 时**，走 `mlflow.anthropic.autolog()` 非流式，`create/cache_write_1h`（`$0.013176`）和 `create/cache_write_mixed`（`$0.012276`）均提取出 `cache_creation_input_tokens_above_1hr`（`1900` / `1500`）并精确计价。（注：若环境中安装了 `litellm`，按源码会优先走 `litellm.cost_per_token`，1h 计价路径尚未补测，见顶部未解决说明与局限 2。）
   - **但走 OTLP `/v1/traces` 时**，哪怕 Anthropic SDK 原生 span 已经把 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens: 1900` 完整传到了 MLflow（并原样保存在 span attributes 里），`mlflow/tracing/otel/translation/__init__.py` 的 `_get_token_usage()` **没有提取 1h 字段**。结果 `sdk_native_only` 与 `openinference` 在 `create/cache_write_1h` 上都被按 5 分钟价算成 `$0.008901`（真值 `$0.013176`，**0.676×**，少算 32.4%），`cache_write_mixed` 算成 `$0.008901`（真值 `$0.012276`，**0.725×**）。

4. **MLflow 规范化 `tokenUsage`（OTLP 后端与全部三家 autolog）完全不记录 reasoning / thinking token 细分（实测）**
   - MLflow 的 `TokenUsageKey` 只包含 `input_tokens`、`output_tokens`、`total_tokens`、`cache_read_input_tokens`、`cache_creation_input_tokens`、`cache_creation_input_tokens_above_1hr`，**没有 reasoning / thinking 键**。
   - OTLP 后端会原样保留第三方插桩发来的原始属性（`gen_ai.usage.reasoning.output_tokens`、`gen_ai.usage.reasoning_tokens`、`llm.token_count.completion_details.reasoning`），但不将其翻译进 `mlflow.chat.tokenUsage` 或 `trace.info.token_usage`。
   - 三家 `autolog()` 则连原始 reasoning 属性也不写入 span attributes（仅存在于 `mlflow.spanOutputs` 原始响应 JSON 中）。好消息是：总 `output_tokens` 均包含 reasoning/thinking（包括正确把 Gemini `thoughtsTokenCount` 加进 `output_tokens`），且对 OpenLLMetry 的非规范键 `gen_ai.usage.reasoning_tokens` **不会像 Langfuse #14 那样重复收费**，所以总成本依然正确。

5. **重复 span 去重机制呈「父子去重、兄弟/跨 trace 不去重」，且 `mlflow.anthropic.autolog()` 在混合 OTel 环境下也会翻倍（实测）**
   - **父子嵌套去重（优于 Phoenix/Langfuse）**：OTLP 收到父子两个均带 `gen_ai.usage.*` 的 span（`manual.chat` -> `auto.chat`）时，MLflow 在 trace 级别只取外层，`trace.info.token_usage` 与 `mlflow.trace.cost` 为 **1.00×**（`$0.0033475`）。
   - **兄弟节点与独立 trace 不去重**：Anthropic + OpenLLMetry 触发的 SDK 原生 span 重复（发现 #1），无论是两条独立 trace，还是包在同一个 `app.request` 外层 span 下的两个兄弟 span，MLflow 都不会去重，token 与成本均为 **2.000×**（流式 **2.006×**）。
   - **混合 OTel + `mlflow.anthropic.autolog()` 的陷阱**：单独使用 `mlflow.anthropic.autolog()` 时，MLflow 3.18 使用隔离的 TracerProvider（全局仍为 `ProxyTracerProvider`），所以**不会**触发 Anthropic SDK 2.x 原生 span；但如果应用同时配置了全局 OTel `TracerProvider` 并将 span 导出到 MLflow `/v1/traces`，一次调用会产生 `Messages.create` + `anthropic.messages.create` 两条独立 trace，成本立刻翻倍至 **2.000×**。

6. **OTLP 后端对 OpenLLMetry / OpenInference / Gemini 字段兼容度高，内置价格表零配置即算准主流模型成本（实测）**
   - MLflow `GenAiTranslator` 显式兼容 OpenLLMetry 旧字段名 `gen_ai.usage.cache_creation.input_tokens`（与 Phoenix/Langfuse 一致，不受发现 #3 影响）。
   - 无需安装 `litellm`，内置价格表开箱即算对 `claude-sonnet-4-5`、`gpt-5`、`gemini-2.5-pro`（含 cache_read 扣减与 5m cache_write），且无 Langfuse 发现 #5 的冷启动价格表竞态问题。
   - `mlflow.openai.autolog()` 是三家自带插桩中唯一全部 11 个场景（Chat Completions 非流式/流式/异步、Responses API 非流式/流式、cached、reasoning）token 汇总与成本全对的实现（仅缺 reasoning 细分键）。

7. **OTLP 接收端仅提供 HTTP（无 gRPC 服务）、强依赖 `x-mlflow-experiment-id`，但对大载荷与大批量无默认 20 MiB 上限，且将收到量放大 1.5×–2× 存储（实测 + 源码核对）**
   - **不提供 OTLP/gRPC 接收端（源码确认）**：`mlflow/server` 中只有 FastAPI 提供的 HTTP `/v1/traces`（`otel_api.py`），没有 gRPC 服务（向 HTTP/1.1 端口 `127.0.0.1:41100` 发 gRPC 会收到 `Failed parsing HTTP/2 (Expected SETTINGS frame as the first frame, got frame type 80) (Trying to connect an http1.x server (HTTP status 403))`）。**对用户的含义**：使用 OTel Collector / Grafana Alloy 转发到 MLflow 时，必须使用 `otlphttp` exporter。
   - **缺少 `x-mlflow-experiment-id` Header** 时直接拒绝，HTTP 422 精确报错：`{"detail":[{"type":"missing","loc":["header","x-mlflow-experiment-id"],"msg":"Field required","input":null}]}`。
   - **大载荷与大批量全部通过、零截断**：OTLP/HTTP 下 `payload/text_8m`（OpenInference 16 MB、OpenLLMetry 8 MB）无论 Simple 还是 Batch 处理器均 100% 完整存储；BatchSpanProcessor 下 `10 × 250 KiB`（~5.1 MB）、`40 × 250 KiB`（20,515,880 B，未超 20 MiB）以及审核补测的 **`45 × 250 KiB`（23,080,365 B，约 23.1 MB，大于 20 MiB）** 均 100% 入库（45/45）无报错。
   - **存储放大（实测 SQLite `spans.content`）**：MLflow 翻译 OTLP span 时会把输入另存一份到 `mlflow.spanInputs` 而不删原属性，因此 **MLflow 自身的存储放大是收到量的 1.5×（OpenInference，审核复跑实测 `771,515 / 512,897 = 1.50×`）到 2.0×（OpenLLMetry，`16,010,571 B`）**；由于 OpenInference 发出的 span 本身已把 prompt 存两份，OpenInference + MLflow 一共相对原始 8 MB prompt 是 **3.0×**（`24,029,759 B`）。

---

## 4. 测试局限（Limits of the test）

1. **后端形态**：仅测试了本地 `mlflow server` + SQLite（`--workers 1`），未测试 PostgreSQL、云托管 Databricks MLflow 或多 worker / 反向代理（Nginx/ALB 本身的请求体大小限制）。
2. **未安装 `litellm`**：测试环境未安装 `litellm`，成本全部走 MLflow 内置 `mlflow.utils.providers.cost_per_token`。若环境中安装了 `litellm`，按 `mlflow/tracing/utils/__init__.py` 代码路径会优先走 `litellm.cost_per_token`（且代码注释注明 `litellm` 不接受 `cache_creation_input_tokens_above_1hr` 参数，因此安装 `litellm` 后 `mlflow.anthropic.autolog()` 的 1h 缓存计价行为可能退化为 5m 价——此条为**推算（inferred）**，未实测）。
3. **未测 OpenLIT 与框架层**：按规范最小场景集，OTLP 后端测试了 OpenLLMetry 与 OpenInference，未对 MLflow 后端单独跑 OpenLIT 覆盖环境或 LangChain/LangGraph 栈，也未测 `mlflow.langchain.autolog()` / `mlflow.litellm.autolog()`。
4. **未测 UI 展示与并发/中断流**：结果均以 `MlflowClient.search_traces()` 与 SQLite 落库内容为准，未校验 MLflow Web UI 的前端汇总渲染，也未对 `mlflow.*.autolog()` 跑流中途中断（`stream_break` / `stream_fail`）场景。

---

## 5. 脚本与原始数据清单（可复现）

全部文件位于 `industry/mlflow/`：
- `test_otlp_backend.py`：启动本地 mock servers，通过 `run_case.py` 发送 OTLP/HTTP span 到本地 MLflow server 并读回比对。
- `test_otlp_payload.py`：测试缺失 Header、同 trace 兄弟重复、8 MB 单 span（HTTP/gRPC × Simple/Batch）与 `10×250 KiB` / `40×250 KiB` 批量累积。
- `test_autolog.py`：隔离进程运行 `mlflow.anthropic.autolog()`、`mlflow.openai.autolog()`、`mlflow.gemini.autolog()` 并读回比对。
- `test_edge_cases.py`：验证 OTLP 父子嵌套去重、全局 OTel TracerProvider 与 `mlflow.anthropic.autolog()` 混用、依赖版本收集及 SQLite 单 span 存储放大检查。
- `raw_otlp_backend.json`、`raw_otlp_payload.json`、`raw_autolog.json`、`raw_edge_cases.json`：完整原始实测输出。

复现步骤：
```bash
# 终端 1：启动本地 MLflow server（端口 41100）
uv run --no-project --with mlflow mlflow server \
  --host 127.0.0.1 --port 41100 \
  --backend-store-uri sqlite:///$PWD/industry/mlflow/_tmp_mlflow.db \
  --default-artifact-root $PWD/industry/mlflow/_tmp_artifacts \
  --workers 1

# 终端 2（在仓库根目录执行）：
uv run --no-project --with mlflow python industry/mlflow/test_otlp_backend.py
uv run --no-project --with mlflow python industry/mlflow/test_otlp_payload.py
uv run --no-project --with mlflow python industry/mlflow/test_autolog.py
uv run --no-project --with mlflow python industry/mlflow/test_edge_cases.py
```
