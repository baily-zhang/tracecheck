[English](RESULT.md) | 中文

# OpenObserve 测试报告（tracecheck 行业横向评测）

> **修订说明**：2026-12-01 已按 `industry/REVIEW-wave2.md` 第 3 节审核意见修订表 2.1 中 `chat_stream_no_usage/cached` 的真值成本与倍率、发现 1 的 B3 根因表述与 Anthropic SDK 原生影响、发现 4 的估算准确度限定与 mock 区分，以及发现 8 的样本量表述。

## 1. 服务、版本与运行方式

- **服务**：OpenObserve（开源单容器版，内置 LLM 可观测性与自动成本计价）
- **镜像**：`openobserve/openobserve:v1.2.0`（最新稳定版，2026-11-24 发布，digest `sha256:896361d533cac56ef346d940b1ddd6664e04d5f9606bd80b4a2e28069a33020e`）
- **服务端版本信息**（`/api/default/config`）：`version=v1.2.0`，`commit_hash=511456cd4a3169fc131b18ff3d8f59206df0ec5a`，`build_date=2026-11-24T11:51:27Z`，`build_type=opensource`
- **运行配置**（全默认接收参数，未改动任何大小限制或解析开关）：
  ```bash
  docker volume create ind-openobserve-data
  docker run -d --name ind-openobserve-main \
    -p 127.0.0.1:42080:5080 \
    -p 127.0.0.1:42081:5081 \
    -v ind-openobserve-data:/data \
    -e ZO_ROOT_USER_EMAIL=root@example.com \
    -e ZO_ROOT_USER_PASSWORD='Complexpass#123' \
    openobserve/openobserve:v1.2.0
  ```
- **OTLP 接入方式**：
  - HTTP：`POST http://127.0.0.1:42080/api/default/v1/traces`，Basic Auth + `stream-name` 请求头按实验分流。
  - gRPC：`127.0.0.1:42081`（insecure），gRPC metadata 传小写 `authorization`、`organization=default`、`stream-name`。
- **客户端包版本**（`uv run --no-project`）：
  - SDK：`anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`
  - OTel：`opentelemetry-sdk==1.45.2`、`opentelemetry-exporter-otlp-proto-http==1.45.2`、`opentelemetry-exporter-otlp-proto-grpc==1.45.2`
  - OpenLLMetry：`opentelemetry-instrumentation-anthropic==0.63.1`、`opentelemetry-instrumentation-openai==0.63.1`、`opentelemetry-instrumentation-google-generativeai==0.63.1`
  - OpenInference：`openinference-instrumentation-anthropic==3.3.9`、`openinference-instrumentation-openai==0.1.77`、`openinference-instrumentation-google-genai==1.6.7`
- **内置价格表核对**（`/api/default/llm/models` 与 `/api/default/llm/models/test`）：
  - 启动时自动同步 181 个内置模型价格（日志 `[model_pricing_sync] sync complete: created=11, updated=171, disabled=0`），全部价格定义仅包含 4 个计价键：`input`、`output`、`cache_read_input_tokens`、`cache_creation_input_tokens`。
  - 三个测试模型均为精确匹配（`match_kind: "exact"`），默认档单价（每 1M tokens）：
    - `claude-sonnet-4-5`：输入 $3.00、缓存写入 $3.75（仅 5m 档，无 1h 档 $6.00）、缓存读取 $0.30、输出 $15.00
    - `gpt-5`：输入 $1.25、缓存读取 $0.125、输出 $10.00
    - `gemini-2.5-pro`（<200k）：输入 $1.25、缓存读取 $0.125、输出 $10.00
- **复现脚本与原始数据**（均在 `industry/openobserve/`）：
  - `run_scenarios.py` → `raw_scenarios.json`
  - `run_payload_limits.py` → `raw_payload_limits.json`
  - `run_controls.py` → `raw_controls.json`

---

## 2. 场景总表（场景 × 插桩 → 存储 span、token、成本 vs 真值）

> 说明：OpenObserve 入库时将 OTel 属性的 `.` 替换为 `_`，并自动归一化为数值列 `gen_ai_usage_input_tokens`、`gen_ai_usage_output_tokens`、`gen_ai_usage_cache_read_input_tokens`、`gen_ai_usage_cache_creation_input_tokens`、`gen_ai_usage_total_tokens` 及成本列 `gen_ai_usage_cost`（同时在 `/api/default/{stream}/traces/latest` 视图中直接汇总展示）。下表为同一调用下 OpenObserve 存下全部 span 的汇总值与真值对比（除另有标注，均为**实测**）。

### 2.1 LLM 场景（Anthropic / OpenAI / Gemini）

| Provider / 场景 | 插桩 Stack | 存储/发送 Span | 存储 Tokens（in / cr / cw / out / total） | Reasoning 字段（原样字符串） | OpenObserve 成本 | 真值成本 | 倍率与结论 |
|---|---|---:|---|---|---:|---:|---|
| Anthropic `create/cache_write` | `openllmetry` | 2 / 2（重复） | 3874 / 0 / **1900** / 222 / 4096（真值 1937/0/1900/111/2048） | 无 | $0.016377 | $0.008901 | ❌ **1.840×**（2 份 span 重复 + SDK span 漏计 `cache_write`：1.000× + 0.840×） |
| Anthropic `create/cache_write` | `openinference` | 1 / 1 | 1937 / 0 / 1900 / 111 / 2048 | 无 | $0.008901 | $0.008901 | ✅ **1.000×** |
| Anthropic `create/cache_write` | `none`（仅 SDK 原生） | 1 / 1 | 1937 / 0 / **0**（`cache_write` 字符串 `"1900"` 未计入） / 111 / 2048 | 无 | $0.007476 | $0.008901 | ❌ **0.840×**（不认 OTel 规范字段 `gen_ai.usage.cache_write.input_tokens`） |
| Anthropic `create/cache_read` | `openllmetry` | 2 / 2（重复） | 3908 / 3800 / **13** / 246 / 4154（真值 1954/1900/13/123/2077） | 无 | $0.005164 | $0.002587 | ❌ **1.996×**（2 份重复 + SDK span 漏计 13 个 `cache_write`） |
| Anthropic `create/cache_read` | `openinference` | 1 / 1 | 1954 / 1900 / 13 / 123 / 2077 | 无 | $0.002587 | $0.002587 | ✅ **1.000×** |
| Anthropic `create/cache_read` | `none`（仅 SDK 原生） | 1 / 1 | 1954 / 1900 / **0**（字符串 `"13"` 未计入） / 123 / 2077 | 无 | $0.002577 | $0.002587 | ❌ **0.996×**（13 个缓存写入按普通输入计价） |
| Anthropic `create_stream/cumulative` | `openllmetry` | 2 / 2（重复） | 3908 / 3800 / **13** / **247**（124+123）/ 4155 | 无 | $0.005179 | $0.002587 | ❌ **2.002×**（重复 + OpenLLMetry 流式输出 +1 + SDK 漏计 13 `cache_write`） |
| Anthropic `create_stream/cumulative` | `openinference` | 1 / 1 | 1954 / 1900 / 13 / 123 / 2077 | 无 | $0.002587 | $0.002587 | ✅ **1.000×** |
| Anthropic `create/thinking` | `openllmetry` | 2 / 2（重复） | 58 / 0 / 0 / 1600 / 1658（真值 29/0/0/800/829） | SDK: `gen_ai_usage_reasoning_output_tokens="650"`；OLLM: 无 | $0.024174 | $0.012087 | ❌ **2.000×**（重复计数） |
| Anthropic `create/thinking` | `openinference` | 1 / 1 | 29 / 0 / 0 / 800 / 829 | `llm_token_count_completion_details_reasoning="650"` | $0.012087 | $0.012087 | ✅ **1.000×**（reasoning 原样保留为字符串） |
| Anthropic `create/cache_write_1h` | `openllmetry` | 2 / 2（重复） | 3874 / 0 / **1900** / 222 / 4096 | SDK 私有 `ephemeral_1h="1900"` 被忽略 | $0.016377 | $0.013176 | ❌ **1.243×**（OLLM 0.676× 按 5m 计 + SDK 0.567× 按基础输入计） |
| Anthropic `create/cache_write_1h` | `openinference` | 1 / 1 | 1937 / 0 / 1900 / 111 / 2048 | 无 | $0.008901 | $0.013176 | ❌ **0.676×**（1h 缓存按 5m 价 $3.75/M 而非 $6/M） |
| Anthropic `create/cache_write_1h` | `none`（仅 SDK 原生） | 1 / 1 | 1937 / 0 / **0** / 111 / 2048 | `anthropic_usage_cache_creation_ephemeral_1h_input_tokens="1900"`（未计价） | $0.007476 | $0.013176 | ❌ **0.567×**（既不认 `cache_write` 也不认 1h 私有字段，全按基础输入计） |
| Anthropic `create/cache_write_mixed` | `openinference` | 1 / 1 | 1937 / 0 / 1900 / 111 / 2048 | 无 | $0.008901 | $0.012276 | ❌ **0.725×**（400×5m + 1500×1h 全部按 5m 计价） |
| OpenAI `chat/cached` | `openllmetry` | 1 / 1 | 2006 / 1920 / 0 / 300 / 2306 | 无 | $0.003348 | $0.003348 | ✅ **1.000×**（正确拆分 86 未缓存 + 1920 缓存读） |
| OpenAI `chat/cached` | `openinference` | 1 / 1 | 2006 / 1920 / 0 / 300 / 2306 | `"0"` | $0.003348 | $0.003348 | ✅ **1.000×** |
| OpenAI `chat/reasoning` | `openllmetry` | 1 / 1 | 120 / 0 / 0 / 900 / 1020 | `gen_ai_usage_reasoning_tokens="640"` | $0.009150 | $0.009150 | ✅ **1.000×**（未重复计费 reasoning） |
| OpenAI `chat/reasoning` | `openinference` | 1 / 1 | 120 / 0 / 0 / 900 / 1020 | `llm_token_count_completion_details_reasoning="640"` | $0.009150 | $0.009150 | ✅ **1.000×** |
| OpenAI `chat_stream_usage/reasoning` | `openllmetry` / `openinference` | 1 / 1 | 120 / 0 / 0 / 900 / 1020 | OLLM: 无；OI: `"640"` | $0.009150 | $0.009150 | ✅ **1.000×** |
| OpenAI `responses/reasoning` | `openllmetry` / `openinference` | 1 / 1 | 120 / 0 / 0 / 900 / 1020 | OLLM: `"640"`；OI: `"640"` | $0.009150 | $0.009150 | ✅ **1.000×** |
| OpenAI `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | **1802 / 0 / 0 / 2 / 1804**（API 未返回 usage） | 无 | **$0.002273** | **$0.0033475** | ⚠️ **0.679×**（后端静默按未缓存全价估算输入，但 mock 回复正文仅 2 token 导致输出偏低；无估算标记） |
| OpenAI `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | **1802 / 0 / 0 / 2 / 1804**（API 未返回 usage） | 无 | **$0.002273** | **$0.0033475** | ⚠️ **0.679×**（后端静默估算并计费，同上） |
| Gemini `generate/thinking` | `openinference` | 1 / 1 | 120 / 0 / 0 / 900 / 1020 | `llm_token_count_completion_details_reasoning="640"` | $0.009150 | $0.009150 | ✅ **1.000×** |
| Gemini `generate/thinking` | `openllmetry` | 1 / 1 | 120 / 0 / 0 / 900 / 1020 | `gen_ai_usage_reasoning_tokens="640"` | $0.009150 | $0.009150 | ✅ **1.000×** |
| Gemini `generate/cached` | `openinference` / `openllmetry` | 1 / 1 | 2006 / 1920 / 0 / 300 / 2306 | 无 | $0.003348 | $0.003348 | ✅ **1.000×** |

### 2.2 载荷与默认接收大小上限（默认配置）

| 测试项 | 协议 | 处理器 | 发送 Span / 大小 | 存储 Span | 应用侧错误 | 服务端拒收日志 | 结论 |
|---|---|---|---|---:|---|---|---|
| `payload/text_8m`（OpenInference，单 span ~16.0 MB） | HTTP | Simple / Batch | 3（单 span 16,018,295 B） | **3 / 3** | 无 | 无 | ✅ 全部入库，8 MB 文本完整无截断（且双份内容合并为单份 8,008,823 B） |
| `payload/text_8m`（OpenInference，单 span ~16.0 MB） | gRPC | Simple / Batch | 3（单 span 16,018,295 B） | **3 / 3** | 无 | 无 | ✅ 全部入库（默认上限 32 MiB > 16 MB） |
| `payload/text_8m`（OpenLLMetry，单 span ~8.0 MB） | HTTP / gRPC | Batch | 6（含 SDK 原生 span） | **6 / 6** | 无 | 无 | ✅ 全部入库，8,000,054 B 完整无截断 |
| 批量 `10 × 250 KiB`（OpenInference，~4.89 MiB） | gRPC / HTTP | Batch | 10（5,128,970 B） | **10 / 10** | 无 | 无 | ✅ 全部入库 |
| 批量 `10 × 250 KiB`（OpenLLMetry，~2.45 MiB） | gRPC | Batch | 20（2,564,780 B） | **20 / 20** | 无 | 无 | ✅ 全部入库 |
| 批量 `20 × 250 KiB`（OpenInference，~9.78 MiB） | gRPC | Batch | 20（10,257,940 B） | **20 / 20** | 无 | 无 | ✅ 全部入库 |
| 批量 `70 × 250 KiB`（OpenInference，~34.3 MiB） | gRPC | Batch | 70（wire 35,967,324 B） | **0 / 70** | `StatusCode.OUT_OF_RANGE: Error, decoded message length too large: found 35967324 bytes, the limit is: 33554432 bytes` | **0 行**（完全静默） | ❌ 超过 32 MiB 整批静默丢失 |
| 精确边界探针（gRPC `5081`） | gRPC | 单请求 | `33,554,432` B vs `33,554,433` B | 通过 / 拒收 | `StatusCode.OUT_OF_RANGE: Error, decoded message length too large: found 33554433 bytes, the limit is: 33554432 bytes` | **0 行** | **默认上限精确 32 MiB**（`33,554,432` B） |
| 精确边界探针（HTTP `5080`） | HTTP | 单请求 | `209,715,200` B vs `209,715,201` B | 通过 / 拒收 | `HTTP 413`: `Failed to buffer the request body: length limit exceeded` | 仅 `access_log` 413 行（无 error/warn） | **默认上限精确 200 MiB**（`209,715,200` B） |

---

## 3. 主要发现

### 发现 1（实测）：OpenObserve 不识别 OTel GenAI 规范的 `gen_ai.usage.cache_write.input_tokens`，也不按旧版下划线名计费，导致 Anthropic SDK 原生 span 缓存写入少算 16%
- **现象**：按 `raw_controls.json` 的手工对照矩阵（同为 `claude-sonnet-4-5`、`input=1937`、`output=111`、`cache_write=1900`，真值 **$0.008901**）：
  - `B1_spec_cache_write`（发 OTel GenAI 规范名 `gen_ai.usage.cache_write.input_tokens=1900`）与独立运行 Anthropic SDK 原生 tracing（`anthropic × none`）：OpenObserve 将该字段原样存为字符串 `gen_ai_usage_cache_write_input_tokens: "1900"`，未写入数值列 `gen_ai_usage_cache_creation_input_tokens`，把全部 1900 个缓存写入 token 当作普通输入（$3/M 而非 $3.75/M）计费，算得 **$0.007476（0.840×）**。`/api/default/{stream}/traces/latest` 视图同样直接显示 `$0.007476`。
  - `B3_legacy_cache_creation_underscore`（发旧版下划线名 `gen_ai.usage.cache_creation_input_tokens=1900`）：现象是该字段入库后被归一化存为数值列 `gen_ai_usage_cache_creation_input_tokens: 1900`，但成本仍被算为 **$0.007476（0.840×）**，没有生成 `gen_ai_usage_cost_cache_creation_input`（原因未查源码确认）。
  - `B2_ollm_cache_creation`（发 OpenLLMetry 非规范点号名 `gen_ai.usage.cache_creation.input_tokens=1900`）与 `B6_openinference_cache_write`（发 OpenInference `llm.token_count.prompt_details.cache_write=1900`）：均正确算得 **$0.008901（1.000×）**。
- **影响**：与主项目发现 #3（严格按规范解析器漏算 OpenLLMetry）正好相反——在 OpenObserve 上，遵循最新 OTel GenAI 语义规范反而会稳定漏计缓存写入加价。由于 Anthropic 官方 Python 和 TypeScript SDK 自带的 span 均使用规范名 `cache_write`，单用 SDK 自带 tracing（这正是 README #1 推荐用来去重的方案：保持 `ANTHROPIC_OPEN_TELEMETRY` 开启、不装第三方插桩）在 OpenObserve 上会稳定少算 16%。

### 发现 2（实测）：Anthropic SDK 原生 span + OpenLLMetry 重复计数不去重，且因发现 1 呈现 1.840× / 1.996× 混合误差
- **现象**：`anthropic × openllmetry` 下每次调用在 OpenObserve 中产生 2 条独立 trace / 2 条 span（`anthropic.chat` 和 `anthropic.messages.create`），OpenObserve 既不去重也不在 `gen_ai/data_health` 告警。
- **数字**：`create/cache_write` 合计成本 `$0.016377`（**1.840×** = OpenLLMetry 1.000× + SDK 原生 0.840×）；`create/cache_read` 为 `$0.005164`（**1.996×**）；`create_stream/cumulative` 为 `$0.005179`（**2.002×**，叠加 OpenLLMetry 流式输出 +1）；`create/thinking` 为 `$0.024174`（**2.000×**）。

### 发现 3（实测）：不支持 Anthropic 1 小时缓存写入（2×）定价，且忽略 SDK 私有 TTL 字段
- **现象**：OpenObserve 内置 181 个模型价格表中无 TTL 区分键（仅 `cache_creation_input_tokens` 单价，对 `claude-sonnet-4-5` 为 5m 的 $3.75/M）。
- **数字**：
  - OpenInference 下 `create/cache_write_1h` 算得 `$0.008901` vs 真值 `$0.013176`（**0.676×**）；`create/cache_write_mixed` 算得 `$0.008901` vs `$0.012276`（**0.725×**）。
  - 即使 span 携带 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`（Anthropic SDK 原生 span 及对照 `B4`/`B5`），OpenObserve 仅将该属性保留为字符串而不参与计价：`B5`（带 `cache_creation`）仍按 5m 算 `$0.008901`（0.676×），SDK 原生 span（`B4` 与 `none` stack）叠加发现 1 后跌至 `$0.007476`（**0.567×**）。

### 发现 4（实测）：后端对缺失 usage（乃至显式为 0）的 span 静默执行 token 估算并直接计费，且无估算标记；显式传 0 时写出自相矛盾字段
- **现象**：在 `openai` `chat_stream_no_usage/cached`（不设 `include_usage`，API 与插桩均未上报任何 token）下，无论 OpenLLMetry 还是 OpenInference，OpenObserve 都在入库时自动从 `gen_ai_input_messages` / `gen_ai_output_messages` 估算出 `gen_ai_usage_input_tokens: 1802`、`gen_ai_usage_output_tokens: 2`、`gen_ai_usage_total_tokens: 1804`（与 `tiktoken` `o200k_base` 实测值完全吻合），并直接按 `gpt-5` 未缓存单价计入 `gen_ai_usage_cost: 0.0022725`。
- **关键风险**：
  1. **估算准确度与 mock vs 真实流量的区分**：OpenObserve 用真实的 `o200k_base` 分词器数 prompt 正文（1802 与 tiktoken 完全一致，实测），比 OpenLIT 的“字符数 ÷ 2”（README #19，高估 2.42×）准得多；它的问题在于**没有估算标记、看不到缓存命中**，而不是数字离谱。本测试总成本呈现 `0.679×`（`$0.0022725` vs 真值 `$0.0033475`）是因为 mock 回复正文仅 `"mock reply"`（2 个 token），它声称的 300 个输出 token 并不存在于正文中；在**真实流量下（推断）**，估算的输出 token 会接近实际，而输入全部按未缓存全价计费，因此缓存命中的调用会被**多算**。
  2. **零标记**：检查存下 span 的全部 41 个字段，**不存在任何字段标识 token/cost 为后端估算值**（`flags=1` 仅为 W3C trace flags），看板无法区分真实 API 账单与后端估算值。
  3. **跨 provider 触发**：对照 `C3_anth_no_usage_with_content` 证实对 Anthropic 无 usage 的 span 同样触发估算（`1802 / 2 / 1804`，`$0.005436`）；对照 `C2_oai_no_usage_no_content` 证实关闭内容记录后无法估算，写入 `0 / 0 / 0` 与 `gen_ai_usage_cost: -0.0`（IEEE 754 负零）。
  4. **显式 0 值自相矛盾 bug（`C4_oai_zero_usage_with_content`）**：当 span 显式携带 `gen_ai.usage.input_tokens=0, gen_ai.usage.output_tokens=0` 且包含消息正文时，OpenObserve 保留了 `gen_ai_usage_input_tokens: 0` 和 `gen_ai_usage_output_tokens: 0`，却仍用估算值填入了 `gen_ai_usage_total_tokens: 1804`、`gen_ai_usage_cost_input: 0.0022525`、`gen_ai_usage_cost_output: 2e-05`、`gen_ai_usage_cost: 0.0022725`，造成单条 span 自身 `input + output (0) ≠ total (1804)` 且 0 token 对应非零费用。

### 发现 5（实测）：OpenAI / Gemini 计价与模态子计数处理正确（1.000×），但 reasoning token 未归一化为统一数值字段
- **正面表现**：
  - OpenAI（`chat/cached`、`chat/reasoning`、`chat_stream_usage/reasoning`、`responses/reasoning`）和 Gemini（`generate/cached`、`generate/thinking`）在 OpenLLMetry 和 OpenInference 下成本全部精确 **1.000×**。
  - OpenObserve 不像 Langfuse 那样对不认识的 `gen_ai.usage.*` 字段盲目计价或累加到 total：OpenLLMetry 的非规范 `gen_ai.usage.reasoning_tokens` 不会导致双重计费（免疫主项目发现 #14）；对照 `B7_modality_subcounts` 证实 OTel 模态子计数（`gen_ai.usage.text.input_tokens` 等）仅原样存为字符串，不会污染 `gen_ai_usage_total_tokens`（保持 2306）或成本（`$0.0033475`，免疫主项目发现 #16）。
- **不足**：OpenObserve 只把 5 个核心 token 列归一化为数值型，**未将 reasoning token 归一化**——不同来源存成不同列名且全部为字符串（Anthropic SDK：`gen_ai_usage_reasoning_output_tokens="650"`；OpenLLMetry：`gen_ai_usage_reasoning_tokens="640"`；OpenInference：`llm_token_count_completion_details_reasoning="650"`/`"640"`），跨插桩做推理 token 分析需手动多列 `COALESCE` 与类型转换。

### 发现 6（实测）：面对不含缓存的 exclusive `input_tokens`（OpenLIT 发现 #18 语义），钳位防负但少算且缓存收益反号
- **现象**：对照 `B8_openlit_exclusive_input`（`claude-sonnet-4-5`，`input_tokens=41`、`cache_read=1900`、`cache_creation=13`、`output=123`，真实成本 `$0.00258675`）：OpenObserve 按 OTel inclusive 语义做 `input - cache_read - cache_creation` 后将未缓存输入钳位到 `0`（不出现负数成本），但丢失了 41 个未缓存输入费（`$0.000123`），总成本算成 **$0.00246375（0.952×）**，`gen_ai_usage_total_tokens` 记为 `164`（实际 2077），且 `gen_ai_usage_cost_estimated_without_cache` 误按 41 算成 `$0.001968`，导致 `gen_ai_usage_cost_net_cache_impact` 变成负数 **`-0.00049575`**（把大额缓存省钱显示成了亏钱）。

### 发现 7（实测）：默认接收上限远高于 OTel Collector / Phoenix（gRPC 32 MiB / HTTP 200 MiB），无属性截断且自动去除 OpenInference 双份内容冗余，但 gRPC 超限仍整批静默丢失
- **精确默认上限**：
  - **OTLP/gRPC（`5081`）**：精确 **32 MiB（`33,554,432` bytes）**。多 1 字节（`33,554,433` B）即拒收，客户端收到精确错误：`StatusCode.OUT_OF_RANGE`, `Error, decoded message length too large: found 33554433 bytes, the limit is: 33554432 bytes`。
  - **OTLP/HTTP（`5080`）**：精确 **200 MiB（`209,715,200` bytes）**。多 1 字节（`209,715,201` B）即拒收，返回 `HTTP 413`，精确响应体：`Failed to buffer the request body: length limit exceeded`。
- **常规大载荷与批量均通过**：`payload/text_8m`（OpenInference 16.0 MB span、OpenLLMetry 8.0 MB span）以及 `10 × 250 KiB`、`20 × 250 KiB`（~9.78 MiB）在 HTTP 和 gRPC 下全部 **100% 入库**，8 MB 正文无任何截断；且 OpenObserve 将 OpenInference 冗余的 `input.value` 与 `llm.input_messages.*` 合并归一化为单一 `gen_ai_input_messages`（`8,008,823` B），存储端消除了 OpenInference 的 2× 内容放大。
- **超 32 MiB 批量静默丢失**：`70 × 250 KiB`（OpenInference + 默认 `BatchSpanProcessor` 走 gRPC，wire 大小 `35,967,324` B）触发 `StatusCode.OUT_OF_RANGE` 后重试一次放弃，**0 / 70 入库**；OpenObserve 服务端在默认日志级别下对 gRPC 拒收**不打印任何 error/warn 日志**（与 OTel Collector 发现 #21 同样对运维静默）。

### 发现 8（实测）：内置 LLM 健康度与未计价模型检查可用，本次启动未出现冷启动价格表竞态
- 本次单容器启动后 4 秒内即完成 181 个内置模型价格同步，未出现 Langfuse 发现 #5 的首次启动全 $0 问题（样本量 1）。
- `/api/default/llm/models/unpriced` 与 `/api/default/gen_ai/data_health` 在本次全部测试 stream 上准确识别 0 未计价模型与 0 零时长 span（因测试未注入 agent/session 属性，`missing_agent_identity` 和 `missing_session_id` 报 `warning`）。

---

## 4. 测试局限

1. **未测 OpenLIT 直接插桩**：按协议说明未构建降级/override 虚拟环境跑 OpenLIT，仅通过手工合成 span `B8_openlit_exclusive_input` 验证了 OpenObserve 对 exclusive `input_tokens` 语义的处理逻辑。
2. **未测 LangChain / LangGraph 框架层与异步流提前中断**：本次覆盖 `PROTOCOL.md` 规定的最小场景集与针对性对照，未实测框架层兄弟 span 叠加（预期与发现 2 一致不去重，**推断**）。
3. **未测 UI 渲染与集群模式**：结果全部通过 OpenObserve HTTP API（`_search`、`traces/latest`、`gen_ai/data_health`、`llm/models/*`）读取验证；未打开浏览器核对前端图表展示，也未测多节点分布式部署下的行为。
4. **单次运行与本地合成流量**：所有流量由本地 mock API 生成，未调用真实模型 API；gRPC 压缩（gzip）下 32 MiB 上限是检查解压后长度（错误信息明确写 `decoded message length too large`，**推断**开启 gzip 同样无法绕过，未另行实测 gzip 场景）。
5. **模型范围**：仅实际发送了 `claude-sonnet-4-5`、`gpt-5`、`gemini-2.5-pro` 三个模型（均精准命中内置价格表），未覆盖其他模型或自定义价格规则、200k+ 长上下文阶梯价和 `service_tier`（Fast/Flex/Priority）阶梯规则。
