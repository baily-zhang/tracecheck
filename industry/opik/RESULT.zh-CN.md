[English](RESULT.md) | 中文

# Opik（Comet 自托管）测试报告

测试日期：2026-12-01。所有结论均标注 **实测** 或 **推断**。
> **修订说明**：2026-12-01 已按 `industry/REVIEW-wave3.md` 第 2 节审核意见修订：新增“装 `opik` 会通过 `litellm<1.106` 把 `openai` 降级到 2.x”为正式发现、收紧 HTTP 大载荷“无 20 MiB 上限”措辞为“至少 22 MiB 能过”、明确 `track_openai` 自定义 `base_url` 触发条件，并补充与 OpenObserve 的横向对照。

## 1. 服务、版本与运行方式

- **服务**：Comet Opik（开源自托管版），版本 **2.3.9**（测试时最新正式版，2026-11-30 发布）。
- **部署方式**：基于上游 `comet-ml/opik` 2.3.9 官方 `deployment/docker-compose/docker-compose.yaml`，裁剪掉与追踪/计价无关的 `python-backend` / `demo-data-generator` / `guardrails-backend` / `jaeger` / `otel-collector`，保留完整后端摄取链路（`mysql`、`redis`、`zookeeper`、`clickhouse`、`minio`、`opik-backend`、`opik-frontend` nginx 反向代理）。
  - 宿主机端口仅绑定本机独占区间：`127.0.0.1:44200`（frontend nginx → `/api/*` 反向代理至 `backend:8080`）、`127.0.0.1:44201`（backend 直连）；mock 服务占用 `44211–44213`、`44221–44223`、`44231–44232`。
  - 禁用匿名使用统计（`OPIK_USAGE_REPORT_ENABLED=false`），其余后端参数全部保持官方默认（含 `ATTACHMENTS_STRIP_MIN_SIZE=256000`、`JACKSON_MAX_STRING_LENGTH=104857600`、nginx `client_max_body_size 2G`）。
- **精确镜像与 digest**：
  - `ghcr.io/comet-ml/opik/opik-backend:2.3.9` (`sha256:f55d23e54318026d5a8bb231480544d67fa4f091709d9de67f3c4f586a15c2fd`)
  - `ghcr.io/comet-ml/opik/opik-frontend:2.3.9` (`sha256:222e7ca24491f5c4c784e3b792617017a18bc0c3e12be1601692d99bea0bfedc`)
  - 基础设施：`clickhouse/clickhouse-server:26.3.62.3-alpine`、`mysql:8.4.2`、`redis:7.2.4-alpine3.19`、`zookeeper:3.9.7`、`docker.io/cloudpirates/image-minio:RELEASE.2025-10-15T17-29-55Z-hardened`、`alpine:latest`。
- **实测内存占用**（稳态 `docker stats`，不含 `python-backend`）：合计约 **4.08 GiB**（ClickHouse 1.75 GiB、opik-backend 1.41 GiB、MySQL 537 MiB、ZooKeeper 261 MiB、MinIO 96 MiB、frontend 29 MiB、Redis 8.6 MiB）。
- **客户端与插桩精确版本**：
  - OTLP 路径（`test_otel.py`）：`anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`、`opentelemetry-sdk==1.45.2`、`opentelemetry-instrumentation-anthropic==0.63.1`、`opentelemetry-instrumentation-openai==0.63.1`、`opentelemetry-instrumentation-google-generativeai==0.63.1`、`openinference-instrumentation-anthropic==3.3.9`、`openinference-instrumentation-openai==0.1.77`、`openinference-instrumentation-google-genai==1.6.7`。
  - Opik 原生 Python SDK 路径（`test_native_sdk.py`）：`opik==2.3.9`、`anthropic==2.15.0`、`openai==2.54.0`（与 `opik==2.3.9` 联装时 `uv` 解析版本；原因为 `opik` 依赖 `litellm<1.106`（Python ≥ 3.11），而 `litellm` 要求 `openai>=2.20.0,<3.0.0`，见发现 7）、`google-genai==3.6.1`。
- **OTLP 接入端点与查询接口**：
  - OTLP/HTTP：`POST http://127.0.0.1:44200/api/v1/private/otel/v1/traces`（支持 `application/x-protobuf` 与 `application/json`，header `projectName=<project>` 指定项目名；**无 OTLP/gRPC 接收端**，见发现 #6）。
  - 读回接口：`GET /api/v1/private/spans?project_name=...`、`GET /api/v1/private/traces?project_name=...`。
- **Opik 内置价格表（核对自 `model_prices_and_context_window.json`）**：
  - `claude-sonnet-4-5`（`anthropic`）：输入 `$3/M`，5 分钟缓存写 `$3.75/M`，1 小时缓存写 `$6/M`，缓存读 `$0.30/M`，输出 `$15/M`。
  - `gpt-5`（`openai`）：输入 `$1.25/M`，缓存读 `$0.125/M`，输出（含 reasoning）`$10/M`。
  - `gemini-2.5-pro`（`gemini` / `vertex_ai-language-models`，≤200k 档）：输入 `$1.25/M`，缓存读 `$0.125/M`，输出（含 thinking）`$10/M`。
- **复现命令**（在仓库根目录执行，全部配置与脚本位于 `industry/opik/`）：
  ```bash
  docker compose -f industry/opik/docker-compose.yml up -d
  python3 industry/opik/test_otel.py
  python3 industry/opik/test_native_sdk.py
  python3 industry/opik/test_payload_and_extras.py
  docker compose -f industry/opik/docker-compose.yml down -v
  ```

---

## 2. 测试结果总表

> 说明：Opik 通过 OTLP 接入时，每个单 span 调用的 `span.total_estimated_cost` 与 `trace.total_estimated_cost` 实测完全一致。下表“成本”为该用例所有入库 span 成本之和；`$0.0000000` 表示 Opik 返回的 `total_estimated_cost` 字段缺失（`null`）。原始 JSON 见 [raw_otel.json](raw_otel.json)、[raw_native_sdk.json](raw_native_sdk.json)、[raw_extras.json](raw_extras.json)。

### 2.1 OTLP/HTTP 接入 — Anthropic（`claude-sonnet-4-5`）

| 场景 | 插桩栈 | 发送/入库 span | Opik 存储 `provider` | Opik 存储关键 token 字段（合计/单 span） | Opik 成本 | 真值成本 | 比值 | 判定 |
|---|---|---|---|---|---|---|---|---|
| `create/cache_write` | `openllmetry`（默认） | 2 / 2（2 trace） | `anthropic` | SDK: `prompt=1937, cache_write.input=1900, out=111`；OLM: `prompt=1937, cache_creation.input=1900, out=111` | `$0.0163770` | `$0.0089010` | **1.840×** | ❌ 双 span + SDK 规范键漏算 |
| `create/cache_read` | `openllmetry`（默认） | 2 / 2（2 trace） | `anthropic` | SDK: `prompt=1954, cache_read=1900, cache_write=13, out=123`；OLM: `cache_creation=13, out=123` | `$0.0051637` | `$0.0025868` | **1.996×** | ❌ 双 span + SDK 规范键漏算 |
| `create_stream/cumulative` | `openllmetry`（默认） | 2 / 2（2 trace） | `anthropic` | 同上，OLM span `completion=124`（+1） | `$0.0051787` | `$0.0025868` | **2.002×** | ❌ 双 span + 流式 +1 |
| `create/thinking` | `openllmetry`（默认） | 2 / 2（2 trace） | `anthropic` | SDK: `prompt=29, out=800, reasoning.output=650`；OLM: 无 reasoning | `$0.0241740` | `$0.0120870` | **2.000×** | ❌ 双 span 翻倍 |
| `create_stream/thinking` | `openllmetry`（默认） | 2 / 2（2 trace） | `anthropic` | 同上，OLM span `completion=801`（+1） | `$0.0241890` | `$0.0120870` | **2.001×** | ❌ 双 span + 流式 +1 |
| `create/cache_write_1h` | `openllmetry`（默认） | 2 / 2（2 trace） | `anthropic` | 均无 1h 字段（SDK 1h 属性落入 `input`） | `$0.0163770` | `$0.0131760` | **1.243×** | ❌ 双 span + 1h 少算混叠 |
| `create/cache_write_mixed` | `openllmetry`（默认） | 2 / 2（2 trace） | `anthropic` | 均无 5m/1h 拆分 | `$0.0163770` | `$0.0122760` | **1.334×** | ❌ 双 span + 1h 少算混叠 |
| `create_stream/cache_write_1h` | `openllmetry`（默认） | 2 / 2（2 trace） | `anthropic` | 同上 + OLM 流式 +1 | `$0.0163920` | `$0.0131760` | **1.244×** | ❌ 双 span + 1h 少算 + 流式 +1 |
| `create/cache_write` | `openllmetry`（`ANTHROPIC_OPEN_TELEMETRY=false`） | 1 / 1 | `anthropic` | `prompt=1937, cache_creation.input=1900, out=111` | `$0.0089010` | `$0.0089010` | **1.000×** | ✅ |
| `create/cache_read` | `openllmetry`（关 SDK） | 1 / 1 | `anthropic` | `prompt=1954, cache_read=1900, cache_creation=13, out=123` | `$0.0025868` | `$0.0025868` | **1.000×** | ✅ |
| `create_stream/cumulative` | `openllmetry`（关 SDK） | 1 / 1 | `anthropic` | `completion=124`（插桩 #2 +1） | `$0.0026017` | `$0.0025868` | **1.006×** | ❌ 插桩多报 1 个输出 token |
| `create/thinking` | `openllmetry`（关 SDK） | 1 / 1 | `anthropic` | `prompt=29, completion=800`（无 reasoning） | `$0.0120870` | `$0.0120870` | **1.000×** | ⚠️ 成本对，无 reasoning 细分 |
| `create/cache_write_1h` | `openllmetry`（关 SDK） | 1 / 1 | `anthropic` | `cache_creation.input=1900`（无 TTL） | `$0.0089010` | `$0.0131760` | **0.676×** | ❌ 按 5 分钟计价（缺 TTL） |
| `create/cache_write_mixed` | `openllmetry`（关 SDK） | 1 / 1 | `anthropic` | `cache_creation.input=1900`（无 TTL） | `$0.0089010` | `$0.0122760` | **0.725×** | ❌ 按 5 分钟计价（缺 TTL） |
| `create/cache_write` | `sdk_only`（仅 Anthropic SDK 原生 span） | 1 / 1 | `anthropic` | `prompt=1937, cache_write.input=1900, out=111` | `$0.0074760` | `$0.0089010` | **0.840×** | ❌ 不认规范 `cache_write.input_tokens` |
| `create/cache_read` | `sdk_only` | 1 / 1 | `anthropic` | `prompt=1954, cache_read=1900, cache_write=13, out=123` | `$0.0025770` | `$0.0025868` | **0.996×** | ❌ 忽略 13 个 `cache_write` |
| `create_stream/cumulative` | `sdk_only` | 1 / 1 | `anthropic` | 同上 | `$0.0025770` | `$0.0025868` | **0.996×** | ❌ 忽略 13 个 `cache_write` |
| `create/thinking` | `sdk_only` | 1 / 1 | `anthropic` | `prompt=29, out=800, reasoning.output=650` | `$0.0120870` | `$0.0120870` | **1.000×** | ✅ |
| `create/cache_write_1h` | `sdk_only` | 1 / 1 | `anthropic` | `cache_write.input=1900`（`ephemeral_1h` 落入 `input`） | `$0.0074760` | `$0.0131760` | **0.567×** | ❌ 1h 写按基础输入 `$3/M` 计价 |
| `create/cache_write_mixed` | `sdk_only` | 1 / 1 | `anthropic` | 同上 | `$0.0074760` | `$0.0122760` | **0.609×** | ❌ 5m/1h 写全按基础输入计价 |
| **全部 8 个 Anthropic 场景** | `openinference` | 1 / 1 | `None` | `prompt`, `completion`, `prompt_details.cache_*`, `completion_details.reasoning` 均入库 | **`$0.0000000`** | `$0.0025868–$0.0131760` | **0.000×** | ❌ 全部未计价（见发现 #1） |

### 2.2 OTLP/HTTP 接入 — OpenAI（`gpt-5`）与 Gemini（`gemini-2.5-pro`）

| Provider | 场景 | 插桩栈 | 发送/入库 | `provider` | Opik 存储关键 token 字段 | Opik 成本 | 真值成本 | 比值 | 判定 |
|---|---|---|---|---|---|---|---|---|---|
| OpenAI | `chat/cached` | `openllmetry` | 1 / 1 | `openai` | `prompt=2006, cache_read.input=1920, out=300, total=2306` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ |
| OpenAI | `chat/reasoning` | `openllmetry` | 1 / 1 | `openai` | `prompt=120, out=900, reasoning_tokens=640, total=1020` | `$0.0091500` | `$0.0091500` | **1.000×** | ✅（无 Langfuse #14 重复收费） |
| OpenAI | `chat_stream_usage/cached` | `openllmetry` | 1 / 1 | `openai` | `prompt=2006, cache_read.input=1920, out=300` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ |
| OpenAI | `chat_stream_usage/reasoning` | `openllmetry` | 1 / 1 | `openai` | `prompt=120, out=900`（插桩未报 reasoning） | `$0.0091500` | `$0.0091500` | **1.000×** | ⚠️ 成本对，缺 reasoning 细分 |
| OpenAI | `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | `openai` | `null`（API 未返回 usage） | `$0.0000000` | `$0.0000000` | — | ⚪ 无 usage（同 README #13） |
| OpenAI | `responses/cached` & `responses_stream/cached` | `openllmetry` | 1 / 1 | `openai` | `prompt=2006, cache_read.input=1920, out=300` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ |
| OpenAI | `responses/reasoning` & `responses_stream/reasoning` | `openllmetry` | 1 / 1 | `openai` | `prompt=120, out=900, reasoning_tokens=640` | `$0.0091500` | `$0.0091500` | **1.000×** | ✅ |
| OpenAI | **全部 10 个带 usage 场景**（含 `chat/*`, `responses/*`, `async_*`） | `openinference` | 1 / 1 | `None` | `prompt`, `completion`, `prompt_details.cache_read`, `completion_details.reasoning` 均入库 | **`$0.0000000`** | `$0.0033475` / `$0.0091500` | **0.000×** | ❌ 全部未计价（见发现 #1） |
| OpenAI | `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | `None` | `null` | `$0.0000000` | `$0.0000000` | — | ⚪ 无 usage |
| Gemini | `generate/cached` & `stream/cached` | `openllmetry` | 1 / 1 | `google_ai` | `prompt=2006, cache_read.input=1920, out=300, total=2306` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ |
| Gemini | `generate/thinking`、`stream/thinking`、`async_*` | `openllmetry` | 1 / 1 | `google_ai` | `prompt=120, out=900, reasoning_tokens=640, total=1020` | `$0.0091500` | `$0.0091500` | **1.000×** | ✅ |
| Gemini | **全部 6 个 Gemini 场景**（含 `generate/thinking`） | `openinference` | 1 / 1 | `None` | `prompt`, `completion`, `prompt_details.cache_read`, `completion_details.reasoning` 均入库 | **`$0.0000000`** | `$0.0033475` / `$0.0091500` | **0.000×** | ❌ 全部未计价（见发现 #1） |

### 2.3 Opik 原生 Python SDK 集成（`opik==2.3.9`）

| 集成 | 场景 | 入库 span/trace | `provider` | 关键存储字段 | Opik 成本 | 真值成本 | 比值 | 判定 |
|---|---|---|---|---|---|---|---|---|
| `track_anthropic` | `create/cache_write` | 1 / 1 | `anthropic` | `prompt=1937, out=111, original_usage.input_tokens=37, cache_creation_input_tokens=1900` | `$0.0089010` | `$0.0089010` | **1.000×** | ✅ |
| `track_anthropic` | `create/cache_read`、`create_stream/cumulative`、`stream_helper/cumulative` | 1 / 1 | `anthropic` | `prompt=1954, out=123, original_usage.cache_read=1900, cache_creation=13, input=41` | `$0.0025868` | `$0.0025868` | **1.000×** | ✅（流式亦正确） |
| `track_anthropic` | `create/thinking`、`create_stream/thinking` | 1 / 1 | `anthropic` | `prompt=29, out=800, original_usage.output_tokens_details.thinking_tokens=650` | `$0.0120870` | `$0.0120870` | **1.000×** | ✅ |
| `track_anthropic` | `create/cache_write_1h`、`create_stream/cache_write_1h` | 1 / 1 | `anthropic` | `original_usage.cache_creation.ephemeral_1h_input_tokens=1900` | `$0.0131760` | `$0.0131760` | **1.000×** | ✅（1h 精确计价！） |
| `track_anthropic` | `create/cache_write_mixed` | 1 / 1 | `anthropic` | `ephemeral_5m=400, ephemeral_1h=1500` | `$0.0122760` | `$0.0122760` | **1.000×** | ✅（5m/1h 混合精确！） |
| `track_anthropic` + 全局 OTel 导回 Opik | `create/cache_write` | **2 / 2** | `anthropic` | `track_anthropic` 1 条（`$0.008901`）+ SDK 原生 OTel 1 条（`$0.007476`） | `$0.0163770` | `$0.0089010` | **1.840×** | ❌ 重复计数（#1 变体） |
| `track_openai`（默认自定义 `base_url`） | **全部 8 个带 usage 场景**（Chat/Responses × 流式/非流式） | 1 / 1 | **`127.0.0.1`** | `prompt_tokens`, `completion_tokens`, `original_usage.*` 均正确入库 | **`$0.0000000`** | `$0.0033475` / `$0.0091500` | **0.000×** | ❌ 自定义 `base_url` 未传 `provider` 导致归零（见发现 #4） |
| `track_openai`（显式 `provider="openai"`） | **全部 8 个带 usage 场景** | 1 / 1 | `openai` | 同上 | `$0.0033475` / `$0.0091500` | `$0.0033475` / `$0.0091500` | **1.000×** | ✅ |
| `track_openai`（有无 `provider`） | `chat_stream_no_usage/cached` | 1 / 1 | `openai` / `127.0.0.1` | `null` | `$0.0000000` | `$0.0000000` | — | ⚪ 无 usage |
| `track_genai` | `generate/cached`、`stream/cached` | 1 / 1 | `google_ai` | `prompt=2006, out=300, original_usage.cached_content_token_count=1920` | `$0.0033475` | `$0.0033475` | **1.000×** | ✅ |
| `track_genai` | `generate/thinking`、`stream/thinking` | 1 / 1 | `google_ai` | `prompt=120, out=900, candidates=260, thoughts=640` | `$0.0091500` | `$0.0091500` | **1.000×** | ✅ |

### 2.4 大载荷、父子重复与诊断对照（OTLP/HTTP 默认配置）

| 场景 | 配置 | 发送/入库 | 载荷大小（实测） | 结果与判定 |
|---|---|---|---|---|
| 单 span `payload/text_2m` | OpenInference / OpenLLMetry（关 SDK） | 3/3、3/3 | OI `4,018,295 B` → 入库 `4,018,316 B`；OLM `2,008,976 B` → `2,008,852 B` | ✅ 全入库，无截断 |
| 单 span `payload/text_8m` | OpenInference / OpenLLMetry（关 SDK） | 3/3、3/3 | OI `16,018,295 B` → 入库 `16,018,316 B`；OLM `8,008,976 B` → `8,008,852 B` | ✅ 全入库，无截断 |
| 单 span `payload/image_3m` | OpenInference / OpenLLMetry（关 SDK） | 3/3、3/3 | OI `3,018,488 B` → 入库 `3,018,748 B`；OLM `3,009,084 B` → `3,008,960 B` | ✅ 全入库，OTLP 路径未剥离 3 MB base64 图片 |
| 批量 `10 × 250 KiB` | OpenInference + `BatchSpanProcessor` | 10 / 10 | 入库总 `input` ≈ `5.14 MB`（单次 POST HTTP 200，flush `0.306 s`） | ✅ 全入库 |
| 批量 `45 × 250 KiB` | OpenInference + `BatchSpanProcessor` | **45 / 45** | 单 span `512,663 B`，入库总 `input` **`23,069,835 B`（22.00 MiB > 20 MiB）**（单次 POST HTTP 200，flush `0.650 s`） | ✅ 全入库，不受 Collector 20 MiB 限制 |
| 父子双 usage span | 同一 trace 内父子 span 均带 `gpt-5` cached 用量 | 2 span / 1 trace | `trace.usage`: `prompt=4012, out=600, total=4612` | ❌ `trace.total_estimated_cost = $0.006695`（**2.000×**，父子不去重） |
| 诊断对照 A（`oi_keys_with_provider`） | `llm.token_count.*` + 手动补 `gen_ai.system="openai"` | 1 / 1 | `provider="openai"`, `prompt=2006, prompt_details.cache_read=1920, completion=300` | ✅ **`$0.0033475`（1.000×）** |
| 诊断对照 B（`otel_keys_no_provider`） | `gen_ai.usage.*` + `llm.model_name="gpt-5"`（无 `gen_ai.system`） | 1 / 1 | `provider=null`, `prompt_tokens=2006, cache_read.input_tokens=1920` | ❌ **`null`（$0）** |

---

## 3. 发现（按重要性排序）

### 发现 1（实测 + 源码确认）：通过 OTLP 接入 OpenInference 时，全部三家 Provider（Anthropic / OpenAI / Gemini）共 24 个带 usage 场景计价全部归零（`$0`）

- **现象（实测）**：使用官方 OpenInference 插桩（`openinference-instrumentation-{anthropic,openai,google-genai}`）向 Opik OTLP/HTTP 端点发送 span，所有 25 个场景（24 个带 usage + 1 个无 usage）均 100% 正常入库，`type` 识别为 `llm`，`model` 识别正确（`claude-sonnet-4-5`、`gpt-5`、`gemini-2.5-pro`），`usage` 中的 `prompt`、`completion`、`prompt_details.cache_read`、`prompt_details.cache_write`、`completion_details.reasoning` 也全部完整保存；但 `provider` 字段全为 `null`，**`total_estimated_cost` 字段全部缺失（$0）**，后端日志和响应中无任何错误或警告。
- **精确根因（源码确认 + 对照实测）**：
  1. Opik 后端的 `AnthropicUsageFormat`、`OpenAiUsageFormat`、`GeminiUsageFormat` **实际上都已实现了 `fromOpenInference` 解析逻辑**（读取 `prompt`、`completion`、`prompt_details.cache_read` 等键）。
  2. 但 `OpenInferenceMappingRules.java` 中仅配置了 3 条映射规则（`llm.invocation_parameters.*`、`llm.model_name`、`llm.token_count.*`），**遗漏了 OpenInference 规范的 `llm.provider` 与 `llm.system`**。这两项属性落入了未映射默认桶 `input` JSON 中，导致 `span.provider` 恒为 `null`。
  3. 而 `ProviderRegistry.resolve(provider, model)` 明确规定**绝不从模型名或 usage 键推断 provider**（除非 `model` 带显式斜杠前缀如 `anthropic/claude-sonnet-4-5`），因此 `provider=null` 时直接返回 `Optional.empty()`，`SpanUsageFactory` 退化为 `withoutNativeUsage()`，`ModelPriceResolver` 无法匹配价格表，最终所有成本静默归零。
  4. **双盲对照验证（实测）**：人工构造带 OpenInference `llm.token_count.*` 字段的 span 并额外附带 `gen_ai.system="openai"`（`oi_keys_with_provider`），Opik 立即算出了精确成本 `$0.0033475`（`1.000×`）；反过来，带标准 OTel `gen_ai.usage.*` 但不带 `gen_ai.system`（`otel_keys_no_provider`），成本同样为 `null`（`$0`）。

### 发现 2（实测 + 源码确认）：Opik OTel 计价器认 OpenLLMetry 非规范键 `cache_creation.input_tokens`，却不认 OTel GenAI 规范键 `cache_write.input_tokens`（与 README #3 正好反转）

- **现象（实测）**：
  - 仅发送 Anthropic SDK 2.15.0 原生 OTel span（`sdk_only`，使用 OTel GenAI 规范字段 `gen_ai.usage.cache_write.input_tokens`）：
    - `create/cache_write`：Opik 算出 `$0.0074760`，真值 `$0.0089010`（**0.840×**，1900 个缓存写入 token 全部按基础输入 `$3/M` 而非 `$3.75/M` 计价）。
    - `create/cache_read` / `create_stream/cumulative`：Opik 算出 `$0.0025770`，真值 `$0.0025868`（**0.996×**，1900 个缓存读取计价正确，但 13 个 `cache_write` 按 `$3/M` 算，少算 `$0.00000975`）。
  - 关闭 SDK tracing 仅发 OpenLLMetry span（`openllmetry_nosdk`，使用非规范字段 `gen_ai.usage.cache_creation.input_tokens`）：`create/cache_write`（`$0.0089010`）与 `create/cache_read`（`$0.0025868`）均为 **1.000×**。
- **精确根因（源码确认）**：`AnthropicUsageFormat.java` 的 `otel_genai` 变体匹配条件为 `keys.hasAny("cache_read.input_tokens", "cache_creation.input_tokens")`，且 `fromOtelGenAi()` 中硬编码 `long cacheWrite = keys.get("cache_creation.input_tokens")`，**完全未读取规范键 `cache_write.input_tokens`**。虽然 `OpenTelemetryMapper` 把 `cache_write.input_tokens: 1900` 原样存进了 `span.usage`，但计价时它被直接忽略。
- **影响（推断）**：不仅影响 Anthropic SDK 1.14+ 原生 span，一旦 OpenLLMetry 合并修复 PR [#4771](https://github.com/traceloop/openllmetry/pull/4771) 切到规范键 `cache_write.input_tokens`，或用户采用任何严格遵循 OTel GenAI 规范的插桩/网关，在 Opik 2.3.9 上缓存写入计价都会退化为 `0.840×`。
- **横向对照（实测）**：同轮 wave 2 的 OpenObserve 1.2.0 同样不认规范名 `cache_write.input_tokens` 而只认非规范点号名 `cache_creation.input_tokens`（同样为 `0.840×`），ClickStack 2.47.0 `/llm` 甚至两个都不认。这说明 OpenLLMetry 非规范字段名先占位、规范名反被冷落是多家后端的共性问题。

### 发现 3（实测 + 源码确认）：1 小时缓存写入在 Opik 原生 `track_anthropic` 上 100% 精确，但走 OTel 路径全部失效

- **原生 SDK 路径（实测）**：`track_anthropic` 将 Anthropic 响应中的 `usage.cache_creation.ephemeral_5m_input_tokens` 与 `ephemeral_1h_input_tokens` 完整写入 `original_usage.cache_creation.ephemeral_{5m,1h}_input_tokens`，后端 `AnthropicUsageFormat.fromNative()` + `SpanCostCalculator` 准确按 `$3.75/M`（5m）和 `$6/M`（1h）分档计价：
  - `create/cache_write_1h`：`$0.0131760`（**1.000×**）；
  - `create/cache_write_mixed`（400 5m + 1500 1h）：`$0.0122760`（**1.000×**）；
  - `create_stream/cache_write_1h`：`$0.0131760`（**1.000×**，流式同样准确，明显优于 MLflow `autolog()` 丢弃流式 usage 的表现）。
- **OTel 路径（实测 + 源码确认）**：
  - `sdk_only`：Anthropic SDK 原生 span 发出的私有属性 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900` 未被 `GenAIMappingRules` 映射，实测落入 `span.input` 而非 `span.usage`；叠加发现 #2 不认 `cache_write.input_tokens`，1h 场景算成 `$0.0074760`（**0.567×**，少算 43.3%），mixed 算成 `$0.0074760`（**0.609×**）。
  - `openllmetry_nosdk`：OpenLLMetry 本身不带 TTL，Opik 按 5 分钟计价，1h 场景 `$0.0089010`（**0.676×**），mixed 场景 `$0.0089010`（**0.725×**）。

### 发现 4（实测 + 源码确认）：`track_openai` 使用非官方 `base_url`（自定义网关/代理/本地地址）且未显式传 `provider` 时，计价全部归零（`$0`）

- **触发条件与现象（实测）**：该问题**只在 `base_url` 不是 `api.openai.com` 这类官方域名时出现**（直连 OpenAI 官方域名的用户不受影响）。本测试使用 `track_openai(openai.OpenAI(base_url="http://127.0.0.1:44222"))`（不传 `provider` 参数），Opik SDK 自动把 `base_url` 的主机名 `127.0.0.1` 填入 `span.provider`，结果 8/8 带 usage 的 OpenAI 场景（Chat 与 Responses、流式与非流式）成本全部为 `null`（**$0**）。显式传入 `provider="openai"` 后，全部 8 个场景立即恢复为 **1.000×** 精确计价。
- **精确根因（源码确认）**：`ProviderRegistry.providerOfApiHost()` 有意仅对 ICANN 注册域名或其 `api.` 子域（如 `api.openai.com`、`api.cerebras.ai`）解析真实 provider，注释明确写明 *"so a proxy at `openai.internal` or an app at `deepseek.vercel.app` keeps its name"*；而后续 `ModelPriceResolver` 又不按模型名（`gpt-5`）跨 provider 回退查找内置价格表。
- **影响（推断）**：企业内网中常见“OpenAI SDK 指向自建代理/网关 `base_url`”的用法，若接入 `track_openai(client)` 时忘记显式传 `provider="openai"`，token 正常入库但所有成本看板静默为 `$0`。

### 发现 5（实测）：重复 span 不去重（覆盖 OTLP 双根 span、`track_anthropic` + OTel 共存、父子双 span 三种场景）

- **OpenLLMetry + Anthropic SDK 1.14+（README #1，实测）**：每次调用产生 2 个独立 trace 与 2 个带 usage 的 span，Opik 不去重，成本合计 **1.840×–2.002×**（`create/cache_write` 为 `1.000× + 0.840× = 1.840×`；`create/thinking` 为 `2.000×`；流式叠加 OpenLLMetry #2 的 +1 output token 为 `2.002×`）。设置 `ANTHROPIC_OPEN_TELEMETRY=false` 后变为单 span。
- **`track_anthropic` + 全局 OTel Exporter 共存（#1 变体，实测）**：若应用既调用了 `track_anthropic()`，又注册了指向 Opik 的全局 OTel `TracerProvider`，Anthropic SDK 自带的 OTel span 也会导出到 Opik，与 `track_anthropic` 形成 2 条独立 trace，实测 `create/cache_write` 成本合计 `$0.0163770`（**1.840×**）。
- **单条 trace 内父子 span 均带 usage（README #20，实测）**：向 Opik 发送父子嵌套且都带 `gpt-5` cached 用量的 2 个 span，Opik 在 trace 级直接求和：`prompt_tokens=4012`、`completion_tokens=600`、`total_tokens=4612`、`total_estimated_cost=$0.006695`（**2.000×**）。与 Phoenix / Langfuse 行为一致，不做父子去重（不同于 MLflow 的父子去重）。

### 发现 6（实测 + 源码确认）：Opik 仅提供 OTLP/HTTP（无 gRPC 接收端）；直连 HTTP 至少 22 MiB 的批次能过且不截断大 prompt

- **无 OTLP/gRPC（源码确认）**：`OpenTelemetryResource.java` 与 `config.yml` 显示 Opik 后端仅通过 Dropwizard HTTP（8080，经 nginx 5173 `/api/v1/private/otel/v1/traces`）接收 OTLP Protobuf/JSON，不监听 gRPC 端口。若经 OTel Collector / Grafana Alloy 转发，必须使用 `otlphttp` exporter，且大载荷会先受限于 Collector/Alloy 自身的 4 MiB（gRPC）/ 20 MiB（HTTP）上限（推断，基于 README #21/#22）。
- **直连 OTLP/HTTP 大载荷表现（实测）**：
  - 单 span 16.02 MB（OpenInference `payload/text_8m`）与 3.02 MB base64 图片（`payload/image_3m`）全部 `3/3` 入库，无报错、无截断。
  - 批量 `45 × 250 KiB`（OpenInference + `BatchSpanProcessor`）：单次 HTTP POST 携带约 `23.07 MB`（`23,069,835 B = 22.00 MiB > 20 MiB`）载荷，nginx 返回 `200 OK`，`45/45` 全部入库，耗时 `0.650 s`，后端日志无错误。
  - **上限限定**：上述实测仅说明**至少 22 MiB 的批次能过**；上限依然存在，只是更高（配置显示 nginx `client_max_body_size 2G`、单字符串 `JACKSON_MAX_STRING_LENGTH=104857600` 即 100 MB、ClickHouse `max_query_size=100000000`），本次均未测到边界。
  - 注意：`ATTACHMENTS_STRIP_MIN_SIZE=256000` 在 OTLP 路径下未自动剥离 3 MB base64 图片（后端日志亦见 `No auto-stripped attachments found`，`span.input` 原样存为 `3,018,748 B`）；且对于单 span trace，Opik 的 `traces` 表与 `spans` 表各保存一份完整 `input`（`45 × 250 KiB` 读回 `spans` 与 `traces` 响应体均约 `23.15 MB`）。

### 发现 7（实测 + 依赖核对）：安装 `opik==2.3.9` 会把 `openai` SDK 降级到 2.x（与 README #17 同类问题）

- **现象（实测，Python 3.13）**：`uv run --with opik==2.3.9`（以及与 `openai` 联装）解析出的是 `openai==2.54.0`，而非当前最新的 `3.x`（`3.61.0`）。
- **精确原因（依赖核对）**：瓶颈不是 `opik` 自身声明的 `openai<=3.58.0`，而是 `opik` 依赖 `litellm<1.106`（Python ≥ 3.11 时），而 `litellm` 要求 `openai>=2.20.0,<3.0.0`。
- **影响**：使用 Opik 原生集成的项目，其 `openai` SDK 会被传递依赖降级到 2.x 大版本（与 README #17 中 OpenLIT 降级 SDK 属同一类生态问题）；`track_openai` 在 `openai 3.x` 上能否正常工作未测。

### 发现 8（正面亮点，实测）：OpenLLMetry 下的 OpenAI / Gemini 计价及原生 `track_anthropic` / `track_genai` 均精确无误，且无 Langfuse #14 重复计费问题

- **不重复收取 OpenAI reasoning token（实测）**：OpenLLMetry 对 OpenAI Chat 非流式和 Responses API 上报非规范键 `gen_ai.usage.reasoning_tokens=640`。与 Langfuse 4.88 重复收费变成 `1.699×`（README #14）不同，Opik 的 `OpenAiUsageFormat` 正确将 `reasoning_tokens` 识别为 `completion_tokens` 的子集，全部 10 个 OpenAI 带 usage 场景和 6 个 Gemini 场景在 OpenLLMetry 下均为 **1.000×**。
- **原生 SDK 覆盖度高（实测）**：`track_anthropic`（9/9 含流式、thinking、1h/混合缓存写入）、`track_genai`（4/4 含流式与 thinking）、`track_openai(..., provider="openai")`（8/8 含 Responses API 与流式）均达到 **1.000×** 精确计价。

---

## 4. 测试局限

1. **未测 OpenLIT 与 OTel 官方 contrib 插桩**：`PROTOCOL.md` 指出 OpenLIT 需覆盖虚拟环境，本轮聚焦协议最低集合与 Opik 原生 SDK，未测 OpenLIT 和 `opentelemetry-instrumentation-openai-v2` / `google-genai`。
2. **未测 Opik Cloud（托管版）与自定义模型价格**：本次仅测自托管开源版 `2.3.9` 默认内置价格表；未测组织级自定义价格覆盖（`CustomModelPrice`）及前端 Web UI 展示效果。
3. **`track_openai` 运行时的 `openai` SDK 版本差异**：与 `opik==2.3.9` 同环境安装时，因传递依赖 `litellm<1.106` 要求 `openai>=2.20.0,<3.0.0`（而非 `opik` 自身的 `openai<=3.58.0`），`uv` 将 `openai` 降级解析为 `2.54.0`（见发现 7），低于 OTLP 测试所用的 `openai==3.61.0`；`track_openai` 在 `openai 3.x` 上的兼容性未用 `--override` 强制验证。
4. **未测 `opik-python-backend` 与高并发持续流量**：仅测单进程同步/批处理摄取，未测 ClickHouse 在持续大载荷写入下的内存/磁盘压力，也未测超过 100 MB（ClickHouse 默认 `max_query_size=100000000` / `JACKSON_MAX_STRING_LENGTH=104857600`）的极限单批载荷。
5. **未测 Opik 原生 SDK 的流中途断开/取消场景**：仅测了完整流结束，未对 `track_anthropic` / `track_openai` 跑 `check_context.py` 的早期 `break` 与中途断网场景。
6. **测试环境已彻底清理**：全部 `ind-opik-*` 容器、数据卷、网络以及本轮拉取的 8 个镜像均已在测试结束后移除。
