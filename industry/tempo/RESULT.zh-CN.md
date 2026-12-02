[English](RESULT.md) | 中文

# Grafana Tempo 测试报告

> 角色：纯分布式追踪存储后端（按 `industry/PROTOCOL.md` 不测试成本计价，重点测试属性保真、默认 OTLP 接收上限、属性截断配置及中文多字节字符截断问题）。
> 测试日期：2026-12-01。所有结论均已明确标注 **实测** 或 **推算**。
> **修订说明**：2026-12-01 已按 `industry/REVIEW-wave1.md` 第 3 节审核意见修订 2048 B 默认值措辞、推断标注、`/api/v2/traces/{id}` 返回值、日志噪音限定与 #8467 定位说明。

---

## 1. 服务、版本与运行方式

- **服务与镜像**：`grafana/tempo:3.1.1`（最新稳定版，2026-10-21 发布；`v3.1.1` / revision `9db7df79d` / Go `1.27.3` / `linux/arm64`）
  - Digest：`sha256:64e2fbd56d9c2b3412a4b430a58ea59e91a670b1e75f920a0c702213ad145044`
- **部署模式说明**：Tempo 3.x 微服务（分布式）模式要求使用 Kafka，但**单体模式（默认 `-target=all` + 本地存储）不依赖 Kafka**，distributor 通过进程内回调 `pushLocal` 直接写入 `live-store` 并刷盘为本地 `vParquet5` block。因此本次直接使用最新稳定版 `grafana/tempo:3.1.1` 单体模式。
- **运行配置**：[`tempo-default.yaml`](tempo-default.yaml)——仅配置本地存储（`/var/tempo/wal`、`/var/tempo/blocks`）、OTLP gRPC（`0.0.0.0:4317` → 宿主机 `127.0.0.1:41317`）、OTLP HTTP（`0.0.0.0:4318` → 宿主机 `127.0.0.1:41318`）与查询 HTTP API（`3200` → `127.0.0.1:41320`），关闭用量上报，**未修改任何限流、大小或截断默认值**。
- **从运行中 Tempo 实例 `/status/config` 与 `/metrics` 实测读出的关键默认配置**：
  - `distributor.max_attribute_bytes`: **`2048`**（2 KiB，源码 `modules/distributor/config.go` 硬编码默认值）
  - `overrides.defaults.global.max_bytes_per_trace`: **`5000000`**（5 MB）
  - `overrides.defaults.ingestion.rate_limit_bytes`: **`30000000`**（30 MB/s）；`burst_size_bytes`: **`30000000`**（30 MB）
  - `overrides.defaults.ingestion.max_traces_per_user`: **`10000`**
  - `storage.trace.block.version`: **`vParquet5`**
  - `live_store.max_trace_idle`: `5s`，`live_store.max_block_duration`: `30s`，`live_store.complete_block_timeout`: `20m0s`
  - 嵌入式 OTLP receiver 默认上限（继承 OTel Collector `otlpreceiver`，见第 3 节实测）：gRPC **`4 MiB`（4,194,304 B）**、HTTP **`20 MiB`（20,971,520 B）**
- **测试侧 Python 包版本**（`uv` 隔离环境实测解析版本）：
  - `anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`
  - `opentelemetry-sdk==1.45.2`、`opentelemetry-exporter-otlp-proto-http==1.45.2`、`opentelemetry-exporter-otlp-proto-grpc==1.45.2`
  - `opentelemetry-instrumentation-anthropic==0.63.1`、`opentelemetry-instrumentation-openai==0.63.1`
  - `openinference-instrumentation-anthropic==3.3.9`、`openinference-instrumentation-openai==0.1.77`、`openinference-instrumentation-google-genai==1.6.7`
- **复现脚本与原始输出**（全部位于 `industry/tempo/`）：
  - `tempo-default.yaml`：Tempo 默认单体配置
  - `test_llm_scenarios.py` → `raw_llm_results.json`（最小 LLM 场景集 + 查询 API 与 TraceQL 读回）
  - `test_limits_and_payloads.py` → `raw_limits_results.json`（大载荷、10×250 KiB 批量累积、gRPC/HTTP/5 MB 边界探测）
  - `test_utf8_truncation.py` → `raw_utf8_results.json`（中文/emoji 多字节截断刷盘前后对比）

---

## 2. 场景 × 插桩测试结果表

### 2.1 最小 LLM 场景集（OTLP/HTTP → `/api/traces/{id}`、`/api/v2/traces/{id}`、TraceQL `/api/search` 读回）

> 纯存储后端不计算成本（表内成本列记 `N/A`）。所有 17 个场景中，Tempo 对 `gen_ai.usage.*` / `llm.token_count.*` 属性 **100% 原样保存并读回**；但因默认 `max_attribute_bytes = 2048`，**所有 17 个场景的 prompt/input 内容属性均被截断到 2048 字节且 JSON 属性全部截坏**。

| Provider / 场景 | Stack | 存入 / 发送 Span | 读回 Token 字段（与发送对比） | 成本 | 内容属性截断（2048 B） | 结论 |
|---|---|---|---|---|---|---|
| Anthropic `create/cache_write` | `openllmetry` | 2 / 2（含 SDK 原生重复 span，#1） | `in=1937, out=111, cache_write/creation=1900, cache_read=0`（与发送完全一致，真值一致，但 2 份） | N/A | `gen_ai.system_instructions` 8733→2048 B（JSON 截坏） | ⚠️ token 无损；重复 span 原样透传；内容被截坏 |
| Anthropic `create/cache_read` | `openllmetry` | 2 / 2 | `in=1954, out=123, cache_read=1900, cache_write/creation=13`（与发送完全一致，2 份） | N/A | `gen_ai.system_instructions` → 2048 B（JSON 截坏） | ⚠️ token 无损；重复 span 透传；内容截坏 |
| Anthropic `create_stream/cumulative` | `openllmetry` | 2 / 2 | SDK `out=123`；OpenLLMetry `out=124`（#2 透传），其余字段与发送完全一致 | N/A | `gen_ai.system_instructions` → 2048 B（JSON 截坏） | ⚠️ token 无损；#1/#2 透传；内容截坏 |
| Anthropic `create/thinking` | `openllmetry` | 2 / 2 | `in=29, out=800`；仅 SDK span 带 `gen_ai.usage.reasoning.output_tokens=650`（#4 透传），均无损 | N/A | `gen_ai.system_instructions` → 2048 B（JSON 截坏） | ⚠️ token 无损；#1/#4 透传；内容截坏 |
| Anthropic `create/cache_write_1h` | `openllmetry` | 2 / 2 | `in=1937, out=111, cache_write=1900`；SDK 私有 `ephemeral_1h_input_tokens=1900` 与 `ephemeral_5m=0` 均完整保留 | N/A | `gen_ai.system_instructions` → 2048 B（JSON 截坏） | ⚠️ token（含 1h 私有字段）无损；内容截坏 |
| Anthropic `create/cache_write` | `openinference` | 1 / 1 | `prompt=1937, completion=111, cache_write=1900, total=2048`（与真值完全一致） | N/A | `input.value`（JSON 截坏）+ `llm.input_messages.0...text` 均截到 2048 B | ⚠️ token 无损；2 个内容属性被截断 |
| Anthropic `create/cache_read` | `openinference` | 1 / 1 | `prompt=1954, completion=123, cache_read=1900, cache_write=13, total=2077`（与真值完全一致） | N/A | 同上（2 个属性截到 2048 B，`input.value` 非法 JSON） | ⚠️ token 无损；内容截坏 |
| Anthropic `create_stream/cumulative` | `openinference` | 1 / 1 | `prompt=1954, completion=123, cache_read=1900, cache_write=13, total=2077`（与真值完全一致） | N/A | 同上（2 个属性截到 2048 B） | ⚠️ token 无损；内容截坏 |
| Anthropic `create/thinking` | `openinference` | 1 / 1 | `prompt=29, completion=800, reasoning=650, total=829`（与真值完全一致） | N/A | 同上（2 个属性截到 2048 B） | ⚠️ token 无损；内容截坏 |
| Anthropic `create/cache_write_1h` | `openinference` | 1 / 1 | `prompt=1937, completion=111, cache_write=1900, total=2048`（无 1h 分档，#8 透传） | N/A | 同上（2 个属性截到 2048 B） | ⚠️ token 无损；内容截坏 |
| OpenAI `chat/cached` | `openllmetry` | 1 / 1 | `in=2006, out=300, cache_read=1920, total=2306, reasoning_tokens=0`（与真值完全一致） | N/A | `gen_ai.input.messages` 8828→2048 B（JSON 截坏） | ⚠️ token 无损；内容截坏 |
| OpenAI `chat/reasoning` | `openllmetry` | 1 / 1 | `in=120, out=900, total=1020, gen_ai.usage.reasoning_tokens=640`（非规范名原样保留） | N/A | `gen_ai.input.messages` → 2048 B（JSON 截坏） | ⚠️ token 无损；内容截坏 |
| OpenAI `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | `{}`（无 token 字段，#13 透传） | N/A | `gen_ai.input.messages` → 2048 B（JSON 截坏） | ⚠️ 原样透传；内容截坏 |
| OpenAI `chat/cached` | `openinference` | 1 / 1 | `prompt=2006, completion=300, cache_read=1920, total=2306`（与真值完全一致） | N/A | `input.value`（JSON 截坏）+ `llm.input_messages.0.message.content` 均截到 2048 B | ⚠️ token 无损；内容截坏 |
| OpenAI `chat/reasoning` | `openinference` | 1 / 1 | `prompt=120, completion=900, reasoning=640, total=1020`（与真值完全一致） | N/A | 同上（2 个属性截到 2048 B） | ⚠️ token 无损；内容截坏 |
| OpenAI `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | `{}`（无 token 字段，#13 透传） | N/A | 同上（2 个属性截到 2048 B） | ⚠️ 原样透传；内容截坏 |
| Gemini `generate/thinking` | `openinference` | 1 / 1 | `prompt=120, completion=900, reasoning=640, total=1020`（与真值完全一致） | N/A | `input.value`（JSON 截坏）+ `llm.input_messages.0.message.content`（8700→2048 B） | ⚠️ token 无损；内容截坏 |

### 2.2 大载荷、批量累积与接收上限（默认配置）

| 测试场景 | 协议 | 处理器 | Stack | 存入 / 发送 Span | 存回最大属性字节 | 客户端耗时 | 错误 / 结果 |
|---|---|---|---|---|---|---|---|
| `payload/text_2m`（小/2M/小） | gRPC | Simple | `openllmetry` | ✅ 6 / 6 | 2048 B | 1.89 s | 无错，2 MB 属性被截到 2048 B |
| `payload/text_8m`（小/8M/小） | gRPC | Simple | `openllmetry` | ❌ **5 / 6** | 2048 B | 8.77 s | 大 span 被拒：`RESOURCE_EXHAUSTED`（`8009902 vs. 4194304`），客户端重试阻塞 ~7 s |
| `payload/text_2m` | gRPC | Batch | `openllmetry` | ✅ 6 / 6 | 2048 B | 1.10 s | 无错 |
| `payload/text_8m` | gRPC | **Batch** | `openllmetry` | ❌ **0 / 6** | — | 9.24 s | **整批全丢**：`RESOURCE_EXHAUSTED`（`8031372 vs. 4194304`） |
| `payload/text_2m` | gRPC | Simple / Batch | `openinference` | ✅ 3 / 3 | 2048 B | 1.55 / 1.15 s | 无错（约 4.02 MB 未超 4 MiB 上限） |
| `payload/text_8m` | gRPC | Simple | `openinference` | ❌ **2 / 3** | 2048 B | 9.07 s | 大 span 被拒：`RESOURCE_EXHAUSTED`（`16019675 vs. 4194304`） |
| `payload/text_8m` | gRPC | **Batch** | `openinference` | ❌ **0 / 3** | — | 8.67 s | **整批全丢**：`RESOURCE_EXHAUSTED`（`16058372 vs. 4194304`） |
| `payload/text_2m` & `text_8m` | HTTP | Simple / Batch | `openllmetry` & `openinference` | ✅ 全部收齐（6/6、3/3） | 2048 B | 1.04–1.47 s | 全部 < 20 MiB 通过 HTTP 校验，随后被 distributor 截断至 2048 B |
| 批量 `10 × 250 KiB` | gRPC | **Batch** | `openinference` | ❌ **0 / 10** | — | 8.45 s | **整批全丢**：两份内容累加超 4 MiB（`5138426 vs. 4194304`） |
| 批量 `10 × 250 KiB` | gRPC | Batch | `openllmetry` | ✅ 20 / 20 | 2048 B | 1.62 s | 单份约 2.5 MB 未超 4 MiB，全部到达 |
| 批量 `10 × 250 KiB` | HTTP | Batch | `openinference` / `openllmetry` | ✅ 10 / 10、20 / 20 | 2048 B | 1.44 / 1.35 s | 全部到达，属性均被截断至 2048 B |
| 单属性边界 `3.9 MiB` / `4.1 MiB` | gRPC | Simple | synthetic | ✅ 1/1 / ❌ 0/1 | 2048 B / — | — | `4.1 MiB` 被拒：`4250327 vs. 4194304` |
| 单属性边界 `19 MiB` / `21 MiB` | HTTP | Simple | synthetic | ✅ 1/1 / ❌ 0/1 | 2048 B / — | — | `19 MiB` 截断后入库；`21 MiB` 被拒：`code: 400, reason: Bad Request` |
| 裸 HTTP body `20 MiB` / `20 MiB + 1 B` | HTTP | raw POST | synthetic | 到达 protobuf 解析 / ❌ 拒收 | — | — | `20,971,521 B` 精确报错：`http: request body too large` |
| 多属性绕过截断 `3 MB`（1500×2000 B） / `6 MB`（3000×2000 B） | HTTP | Simple | synthetic | ✅ 1/1 / ❌ **0/1** | 2000 B / — | — | **客户端 HTTP 200 无任何报错**，服务端 `live-store` 因 `max_bytes_per_trace=5000000` 静默丢弃（`TRACE_TOO_LARGE`） |

### 2.3 中文 / 多字节 UTF-8 截断测试（#8467 实测）

| 场景 | 原始 UTF-8 字节 | 截断切点（2048 B） | Protobuf 原样 UTF-8 合法？ | JSON API 读回末尾与乱码 | JSON 合法性 | 刷盘后 Parquet（`vParquet5`） |
|---|---|---|---|---|---|---|
| `zh_cut_2bytes`（`"中" * 1000`） | 3000 B | 残余 `0xE4 0xB8`（2/3 字节） | ❌ 非法（`bytes in position 2046-2047`） | `...中中中`（2 个 `U+FFFD`，2052 B） | N/A | Tempo 查询 HTTP 200 带 ``；`pyarrow` 直接读取报 `UnicodeDecodeError` |
| `zh_cut_1byte`（`"a" + "中" * 1000`） | 3001 B | 残余 `0xE4`（1/3 字节） | ❌ 非法（`byte 0xe4 in position 2047`） | `...中中中`（1 个 `U+FFFD`，2050 B） | N/A | 同上 |
| `zh_exact_boundary`（`"ab" + "中" * 1000`） | 3002 B | 恰好落在字符边界 | ✅ 合法 | `...中中中`（0 个 `U+FFFD`，2048 B） | N/A | 正常 |
| `emoji_cut_3bytes`（`"a" + "😀" * 600`） | 2401 B | 残余 `0xF0 0x9F 0x98`（3/4 字节） | ❌ 非法（`bytes in position 2045-2047`） | `...😀😀`（3 个 `U+FFFD`，2054 B） | N/A | 同上（`pyarrow` 报 `UnicodeDecodeError`） |
| `zh_json_prompt`（`ensure_ascii=False`） | 6675 B | 残余 `0xE7 0xB3`（2/3 字节） | ❌ 非法（`bytes in position 2046-2047`） | `...链路追踪`（2 个 `U+FFFD`） | ❌ 非法 JSON | 同上 |
| 真实中文 LLM prompt × `openinference` | 4572 B（prompt） | `input.value` 残余 `0xE5`；`llm.input_messages.1.message.content` 残余 2 字节 | ❌ 非法（`byte 0xe5 in position 2047`） | `input.value` 末尾 `...大模型`；`message.content` 末尾 `...在处理` | ❌ `input.value` 非法 JSON | token（`prompt=1954, completion=123`）完整；落盘 `data.parquet` 无法被 `pyarrow` 解码 |
| 真实中文 LLM prompt × `openllmetry` | 4572 B（prompt） | Python `json.dumps` 默认 `ensure_ascii=True`，在 `\u8ff` 中间切断 | ✅ 合法（纯 ASCII 转义） | 无 ``，末尾 `'ef\\u89c2\\u6d4b\\u6027\\u8ff'` | ❌ 非法 JSON + 转义序列断裂 | token 完整；JSON 不可解析 |

---

## 3. 发现（Findings）

### 发现 1：Token 属性 100% 完整保留且支持 TraceQL 检索；不做重复 span 去重（实测）
- 在全部 17 个最小 LLM 场景中，`/api/traces/{id}`、`/api/v2/traces/{id}` 读回的所有 `gen_ai.usage.*`、`llm.token_count.*` 及 Anthropic SDK 私有 TTL 属性（`anthropic.usage.cache_creation.ephemeral_5m_input_tokens`、`ephemeral_1h_input_tokens`）与内存 exporter 捕获值 **100% 一致**。
- TraceQL `/api/search` 实测支持按 token 属性过滤（刷盘完成后查询 `{span.gen_ai.usage.input_tokens > 0}` 命中 15 条、`{span.gen_ai.usage.cache_read.input_tokens > 0}` 命中 6 条、`{span.gen_ai.usage.cache_write.input_tokens > 0}` 命中 5 条、`{span.gen_ai.usage.reasoning.output_tokens > 0}` 命中 1 条、`{span.llm.token_count.prompt > 0}` 命中 11 条、`{span.llm.token_count.completion_details.reasoning > 0}` 命中 3 条）。
- 作为纯存储后端，Tempo 不会对 Anthropic SDK 原生 span 与 OpenLLMetry 的重复 span 去重（5 个 Anthropic OpenLLMetry 场景均原样存成 2 条独立 trace）。

### 发现 2：Tempo 默认把每个属性截到 2048 字节（文档化默认值，用于控制内存），LLM 的 prompt/消息内容几乎必然被截断并破坏 JSON（实测 + 推算）
- 实测查证 Tempo 3.1.1 默认 `distributor.max_attribute_bytes` 为 **`2048` 字节**（`/status/config` 与源码 `modules/distributor/config.go:84` 一致），且在单体模式（`pushLocal`）的 distributor 入口无条件执行。需要说明的是，2048 字节是 Tempo 官方配置手册写明的默认值，排障文档（*Troubleshoot out-of-memory errors*）也推荐用它防止 querier OOM——这是一个内存控制与内容完整性的设计取舍，但**对 LLM prompt/消息内容来说偏小**。
- **对发送方静默，服务端有限频日志与指标（实测）**：本测试 17/17 最小场景（mock 带约 8.7 KB system prompt）全部触发截断（`tempo_distributor_attributes_truncated_total{scope="span",tenant="single-tenant"} 34`）。OTLP 接收端返回成功（发送方完全无感知），服务端有指标计数并在限频日志中输出 warn：
  ```text
  level=warn caller=rate_limited_logger.go:38 msg="attributes truncated" tenant=single-tenant total_truncated=1 max_size_bytes=2048 example_scope=span example_name=gen_ai.system_instructions example_field=value example_orig_size=8733
  ```
- **推断（inferred）**：2048 字节约等于 500 个英文 token（中文约 680 字），实际生产中常规 LLM 调用的系统提示词或对话消息几乎都会超过该阈值。
- 所有 JSON 编码的内容属性（OpenLLMetry `gen_ai.system_instructions`、`gen_ai.input.messages`，OpenInference `input.value`）截断后 **100% 变为无法 `json.loads()` 的非法 JSON**；token 数值属性（intValue）不受影响（实测）。

### 发现 3：属性截断非 UTF-8 安全——3.x 单体模式同样命中，中文 prompt 截断后产生乱码与损坏的 Parquet 文件（实测；对上游 #8467 的补充）
- 核查上游仓库 [grafana/tempo#8467](https://github.com/grafana/tempo/issues/8467)（2026-11-19 创建，截至 2026-12-01 状态仍为 **`open`**；修复 PR [#8474](https://github.com/grafana/tempo/pull/8474) `fix(distributor): truncate attributes on UTF-8 character boundaries` 仍处于 **`open`** 未合并状态）。该 issue 原文认为截断只影响分布式 Kafka 写入路径（2.x 的 gRPC → ingester 路径不经过该代码）；v3.1.1 `modules/distributor/distributor.go` 的 `processAttributes` 仍直接做裸字节切片：
  ```go
  if len(value.StringValue) > maxAttrSize {
      value.StringValue = value.StringValue[:maxAttrSize]
  }
  ```
- **实测结果（对 #8467 的补充：3.x 单体模式 `pushLocal` 同样触发并写入非法 Parquet）**：
  1. **原生 Protobuf API 含非法 UTF-8**：`/api/v2/traces/{id}`（`Accept: application/protobuf`）返回的 2048 字节 string 字段尾端直接残留不完整多字节序列，Python UTF-8 解码精确报错：
     - `zh_cut_2bytes`：`UnicodeDecodeError: 'utf-8' codec can't decode bytes in position 2046-2047: unexpected end of data`（尾字节 `...e4b8`）
     - `zh_cut_1byte`：`UnicodeDecodeError: 'utf-8' codec can't decode byte 0xe4 in position 2047: unexpected end of data`
     - `emoji_cut_3bytes`：`UnicodeDecodeError: 'utf-8' codec can't decode bytes in position 2045-2047: unexpected end of data`（尾字节 `...f09f98`）
     - 真实 OpenInference 中文 prompt：`UnicodeDecodeError: 'utf-8' codec can't decode byte 0xe5 in position 2047: unexpected end of data`
  2. **JSON API 读回出现 ``（`U+FFFD`）乱码**：Go JSON 序列化将每个非法残余字节替换为 3 字节的 `U+FFFD`（`efbfbd`），导致中文 prompt 末尾出现 1–2 个 ``（4 字节 emoji 出现 3 个 ``），字符串总 UTF-8 字节数甚至反增至 2050–2054 B。在真实 OpenInference 调用中，`input.value` 变成 `...需要关注属性截断与多字节字符编码边界问题。大模型`（非法 JSON + 乱码），`llm.input_messages.1.message.content` 变成 `...大模型可观测性追踪平台在处理`（乱码）。
  3. **OpenLLMetry 对比**：OpenLLMetry 使用 Python 默认 `json.dumps(..., ensure_ascii=True)`，中文被转义为 `\uXXXX` 纯 ASCII，因此未产生非法 UTF-8 / ``，但仍被截断在转义码中间（`...\u8ff`）且 JSON 损坏。
  4. **落盘 `vParquet5` 文件已被污染**：等待刷盘（`completed block`）后，从 `/var/tempo/blocks/single-tenant/<blockID>/data.parquet` 取出该 Parquet 文件并用 `pyarrow.parquet.ParquetFile.read().to_pylist()` 读取，立即崩溃并报出与 #8467 完全一致的错误：
     ```text
     UnicodeDecodeError: 'utf-8' codec can't decode bytes in position 2045-2047: unexpected end of data
     ```
  5. **与 #8467 分布式现象的差异**：在单体模式本地存储下，无论是 `live-store` 刷盘前、刷盘后，还是新启只读 Tempo 实例脱离 `live-store` WAL 直接从落盘 `data.parquet` 查询（`inspected_bytes=178185`），Tempo 自身的 `/api/v2/traces/{id}` 仍返回 HTTP 200 及带 `` 的 trace，未复现“整条 trace 不可查、返回空 `{"trace":{}}`”。**推算**：#8467 报告的整条 trace 不可查症状需要分布式 Kafka → `block-builder` 或微服务间严格 UTF-8 校验读取路径才会触发；但即便在单体模式下，乱码与非法 UTF-8 Parquet 数据已经实际落盘。

### 发现 4：默认 OTLP 接收上限为 gRPC 4 MiB / HTTP 20 MiB，超限整批丢失且被拒请求无相关服务端日志（实测）
- Tempo 内嵌 OTel Collector `otlpreceiver`，默认上限与 `otelcol-contrib`（#21、#22）一致：
  - **OTLP/gRPC 4 MiB（4,194,304 B）**：`payload/text_8m` 在 `BatchSpanProcessor` 下整批全丢（OpenLLMetry 0/6、OpenInference 0/3）；10 × 250 KiB 中等 prompt 在 OpenInference 下累加至 5.14 MB 整批全丢（0/10）。精确客户端报错：
    ```text
    Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:41317, retrying in 0.98s. Error details: grpc: received message larger than max (5138426 vs. 4194304)
    ```
    （`SimpleSpanProcessor` 遇到超限 span 时还会触发客户端退避重试，单次调用耗时从 ~1.5 s 拉长至 ~8.8–9.1 s。）
  - **OTLP/HTTP 20 MiB（20,971,520 B）**：实测 20,971,520 B 通过大小校验，20,971,521 B 返回精确报错：
    ```text
    HTTP 400: http: request body too large
    ```
    OTel Python HTTP exporter 日志仅记录：`Failed to export spans batch code: 400, reason: Bad Request`。
- **被拒请求不产生任何相关日志**：在 Tempo 默认 `log_level: info` 下，上述所有被拒的 gRPC（`> 4 MiB`）与 HTTP（`> 20 MiB`）请求在 `docker logs` 中均无任何对应报错或警告行（注：Tempo 3.1.1 单体默认配置下后台会周期性输出与摄取无关的 `level=error ... "error calling scheduler" ... no jobs found` 噪音日志）。

### 发现 5：`max_attribute_bytes` 先于 `max_bytes_per_trace`（5 MB）执行；超 5 MB 的多属性/大 trace 在 HTTP 200 后静默丢失（实测）
- **实测顺序**：经 OTLP/HTTP 推送的单属性 19 MiB span 与 OpenInference 16 MB `payload/text_8m` span 均成功存入 Tempo（1/1、3/3），并未触发默认的 `max_bytes_per_trace = 5,000,000`——因为 distributor 先把大字符串属性截断到 2048 B，再送往 `live-store` 计算 trace 字节数。
- **绕过单属性截断后的静默丢弃**：构造单 trace 含 3000 个各 2000 B 属性（总大小 6,051,316 B > 5,000,000 B），经 OTLP/HTTP 发送后：
  - **OTLP 客户端收到 HTTP 200（`{"partialSuccess":{}}`），stderr 无任何报错**；
  - 查询该 trace 时，旧接口 `/api/traces/{id}` 返回 `404`（0/1），而 `/api/v2/traces/{id}` 返回 **`HTTP 200` + `{"trace":{},"metrics":{}}`**（审核复跑实测——注意 v2 接口返回的空 trace 与 #8467 的症状 `{"trace":{}}` 长得一样，排查时容易混淆）；Tempo 服务端日志与指标记录丢弃：
    ```text
    level=warn caller=rate_limited_logger.go:38 tenant=single-tenant msg=TRACE_TOO_LARGE max=5000000 traceSz=6051316 totalSize=6051316 trace=0f4de230ca348f3b16dcaf7b08b0fe4d insight=true
    tempo_discarded_spans_total{reason="trace_too_large",tenant="single-tenant"} 1
    ```
- **推算影响**：对于含大量多轮调用/工具调用的 Agent trace（或调大了 `max_attribute_bytes` 后），一旦单条 trace 超过 5 MB，应用侧完全无感知，整条 trace 会在接收后被静默丢弃。

### 发现 6：TraceQL 检索存在 live-store 刷盘延迟（实测）
- 写入后 1–2 秒内 `/api/traces/{id}` 与 `/api/v2/traces/{id}` 立即可查，但同期 `/api/search`（TraceQL）返回 0 条；待 `live-store` 完成 block 刷盘（默认 `max_block_duration: 30s`）后，同一 TraceQL 查询正常命中全部 28 条 trace。

---

## 4. 本次测试的局限

1. **未搭建 Kafka 分布式集群**：本次按测试规范使用单体模式 + 本地存储，未部署分布式 Kafka + `block-builder` + 独立 `querier` 拓扑，因此未能实测复现 #8467 中"查询返回空 trace `{"trace":{}}`"的分布式读回故障（仅实测复现了同源的非法 UTF-8 写入、`` 乱码与 `pyarrow` 解析 `data.parquet` 报错）。
2. **未测 OpenLIT**：按 `PROTOCOL.md` 跳过需 `--override` 的 OpenLIT 环境，仅测最小场景集要求的 `openllmetry` 与 `openinference`。
3. **未测速率限制与多租户**：仅单进程串行发包，未触及默认的 `ingestion_rate_limit_bytes`（30 MB/s）与 `max_traces_per_user`（10,000）。
4. **未测 Grafana 前端 UI 展示**：仅通过 Tempo HTTP API（JSON / Protobuf）与 TraceQL 验证，未接入 Grafana UI 观察截断后非法 JSON 及 `` 的界面渲染。
5. **未测试修改 `max_attribute_bytes`（如调大至 64 KB 或设为 0）后的行为变化**：本次聚焦默认配置行为。
