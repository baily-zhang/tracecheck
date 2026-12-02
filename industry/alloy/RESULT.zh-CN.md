[English](RESULT.md) | 中文

# Grafana Alloy 测试结果（industry/alloy）

## 1. 服务、版本与运行方式（全部实测）

- **服务名称**：Grafana Alloy（Grafana 官方的 OpenTelemetry Collector 发行版）
- **Docker 镜像**：`grafana/alloy:latest`
  - **版本**：`v1.22.0`（revision `3e1d273`，build date `2026-11-13T03:31:34Z`，`go1.27.3`，`linux/arm64`）
  - **Digest**：`grafana/alloy@sha256:9acc2529bc1edb7f5b2bd801dd8334ebc80c158e3a9e5526ecd7c9a273d43189`
- **客户端依赖版本**（uv 隔离环境实测）：
  - `anthropic`: `2.15.0`
  - `opentelemetry-sdk`: `1.45.2`
  - `opentelemetry-exporter-otlp-proto-grpc`: `1.45.2`（默认 `compression=0`，不压缩）
  - `opentelemetry-exporter-otlp-proto-http`: `1.45.2`（默认 `Compression.NONE`，不压缩）
  - `openinference-instrumentation-anthropic`: `3.3.9`
  - `opentelemetry-instrumentation-anthropic` (OpenLLMetry): `0.63.1`
  - `grpcio`: `1.86.0`
- **运行方式与配置文件**（全部位于 `industry/alloy/`）：
  - 容器名前缀 `ind-alloy-`，端口映射均在 `41400-41499` 范围内：OTLP/gRPC `127.0.0.1:41417 -> 4317`，OTLP/HTTP `127.0.0.1:41418 -> 4318`，Alloy HTTP/metrics `127.0.0.1:41434 -> 12345`；Mock 服务使用 `41450`（Anthropic）、`41451`（OpenAI）、`41452`（Gemini）；本地 OTLP/HTTP JSON 接收器（Sink）监听 `0.0.0.0:41460`。
  - **`alloy-default.alloy`**：默认 `otelcol.receiver.otlp` 配置，仅配置 `grpc { endpoint = "0.0.0.0:4317" }` 与 `http { endpoint = "0.0.0.0:4318" }`，**不设置** `max_recv_msg_size` 或 `max_request_body_size`；同时转发至 `otelcol.exporter.otlphttp`（`encoding = "json"`，指向本地 Sink 精确比对每个 `spanId` 与属性）与 `otelcol.exporter.debug`（`verbosity = "basic"`, `sampling_initial = 1000`, `sampling_thereafter = 1`）。因 `otelcol.exporter.debug` 处于 `experimental` 级别，运行时传入 `--stability.level=experimental`。
  - **`alloy-default-ga.alloy`**：纯 GA 组件对照配置（移除 `otelcol.exporter.debug`，不传 `--stability.level=experimental`），验证实验标志不影响默认上限与日志静默行为。
  - **`alloy-64mib.alloy`**：对照组配置，仅将 `grpc.max_recv_msg_size` 与 `http.max_request_body_size` 设为 `"64MiB"`。
- **复现命令**：
  ```bash
  cd <tracecheck-repo-root>
  python3 industry/alloy/run_experiment.py --part all
  ```
  原始数据保存于 `industry/alloy/raw_results.json`。

---

## 2. 场景 × 插桩结果汇总表（全部实测）

Grafana Alloy 是遥测收集与转发发行版，本身不存储也不计费（计费列标 `N/A`），因此重点核查：**默认大小上限、是否整批丢失、日志与指标是否静默、以及常规 LLM span 的属性与重复 span 透传行为**。

### 2.1 实验 A：单个大 Span（重复 README 发现 #21，每场景 3 次调用：小 / 大 / 小）

| 场景 ID | Alloy 配置 | 协议 | 处理器 | 插桩 | 期望 Span（进程内） | Alloy 转发 Span（Sink / Debug） | 存活明细（小前 / 大中 / 小后） | Alloy 日志报错行数 | 应用侧错误摘要 | 结论 |
|---|---|---|---|---|---:|---:|---|---:|---|---|
| `default-grpc-simple-2m` | 默认 | gRPC | Simple | `openinference` | 3 | 3 / 3 | 存活 / 存活 / 存活 | 0 | 无 | ✅ 通过（单条 ~4.02 MB < 4 MiB） |
| `default-grpc-simple-8m` | 默认 | gRPC | Simple | `openinference` | 3 | **2 / 2** | 存活 / **丢失** / 存活 | 0 | `RESOURCE_EXHAUSTED (16019667 vs. 4194304)` | ❌ 大 span 被拒，Alloy 日志静默 |
| `default-grpc-batch-2m` | 默认 | gRPC | Batch | `openinference` | 3 | 3 / 3 | 存活 / 存活 / 存活 | 0 | 无 | ✅ 通过 |
| `default-grpc-batch-8m` | 默认 | gRPC | **Batch** | `openinference` | 3 | **0 / 0** | **丢失 / 丢失 / 丢失** | 0 | `RESOURCE_EXHAUSTED (16058365 vs. 4194304)` | ❌ **整批丢失**（同批 2 条正常小调用连带丢失），Alloy 日志静默 |
| `default-ga-grpc-batch-8m` | 默认（纯 GA） | gRPC | **Batch** | `openinference` | 3 | **0 / —** | **丢失 / 丢失 / 丢失** | 0 | `RESOURCE_EXHAUSTED (16058368 vs. 4194304)` | ❌ 与带 debug exporter 结果完全一致 |
| `default-grpc-batch-8m-ollm` | 默认 | gRPC | **Batch** | `openllmetry` | 6（含 3 条 SDK 原生） | **0 / 0** | 全部 6 条**丢失** | 0 | `RESOURCE_EXHAUSTED (8031372 vs. 4194304)` | ❌ 8 MB span 连带拖垮同批 5 条小 span，整批丢失 |
| `64mib-grpc-simple-8m` | `64MiB` 对照 | gRPC | Simple | `openinference` | 3 | 3 / 3 | 存活 / 存活 / 存活 | 0 | 无 | ✅ 调大 `max_recv_msg_size` 后全部通过 |
| `64mib-grpc-batch-8m` | `64MiB` 对照 | gRPC | Batch | `openinference` | 3 | 3 / 3 | 存活 / 存活 / 存活 | 0 | 无 | ✅ 调大 `max_recv_msg_size` 后全部通过 |
| `default-http-simple-2m` | 默认 | HTTP | Simple | `openinference` | 3 | 3 / 3 | 存活 / 存活 / 存活 | 0 | 无 | ✅ 通过（< 20 MiB） |
| `default-http-simple-8m` | 默认 | HTTP | Simple | `openinference` | 3 | 3 / 3 | 存活 / 存活 / 存活 | 0 | 无 | ✅ 通过（~16.0 MB < 20 MiB） |
| `default-http-batch-2m` | 默认 | HTTP | Batch | `openinference` | 3 | 3 / 3 | 存活 / 存活 / 存活 | 0 | 无 | ✅ 通过 |
| `default-http-batch-8m` | 默认 | HTTP | Batch | `openinference` | 3 | 3 / 3 | 存活 / 存活 / 存活 | 0 | 无 | ✅ 通过（~16.06 MB < 20 MiB） |
| `default-http-batch-8m-ollm` | 默认 | HTTP | Batch | `openllmetry` | 6 | 6 / 6 | 全部 6 条存活 | 0 | 无 | ✅ 通过（~8.03 MB < 20 MiB） |

#### 2.1.1 OTLP/HTTP 默认请求体上限边界探测（`alloy-default.alloy`，未压缩 POST `/v1/traces`）

| 请求体字节数 | 对应大小 | HTTP 状态码 | Alloy 返回响应原文 | Alloy 日志报错行数 |
|---:|---|---:|---|---:|
| `4,194,304 B` | 4 MiB | `200` | `{"partialSuccess":{}}` | 0 |
| `16,777,216 B` | 16 MiB | `200` | `{"partialSuccess":{}}` | 0 |
| `20,971,520 B` | **20 MiB（精确）** | `200` | `{"partialSuccess":{}}` | 0 |
| `20,971,521 B` | **20 MiB + 1 B** | **`400`** | `{"code":3,"message":"http: request body too large"}` | 0 |
| `22,020,096 B` | 21 MiB | **`400`** | `{"code":3,"message":"http: request body too large"}` | 0 |

---

### 2.2 实验 B：BatchSpanProcessor 批量累积（重复 README 发现 #22，默认 Alloy 配置）

单次调用真值（`cache_read`）：输入 1,954 tokens，输出 123 tokens，合计 2,077 tokens。

| 场景 ID | 插桩 | 协议 | 调用规模 | 缓解措施 | 进程内 Span（单条均字节） | Alloy 转发 Span（Sink / Debug） | 转发 Token / 期望 Token | Alloy 日志报错行数 | 应用侧错误摘要 | 结论 |
|---|---|---|---|---|---:|---:|---:|---:|---|---|
| `oi-10x250k-grpc-default` | `openinference` | gRPC | 10 × 250 KiB | 无（默认） | 10（512,897 B） | **0 / 0** | **0** / 20,770 | 0 | `RESOURCE_EXHAUSTED (5138431 vs. 4194304)` | ❌ **整批丢失**（单条仅上限 12%，累加超 4 MiB） |
| `oi-10x250k-http-default` | `openinference` | HTTP | 10 × 250 KiB | 无（默认） | 10（512,897 B） | 10 / 10 | 20,770 / 20,770 | 0 | 无 | ✅ 通过（~5.13 MB < 20 MiB） |
| `ollm-10x250k-grpc-default` | `openllmetry` | gRPC | 10 × 250 KiB | 无（默认） | 20（256,313 B） | 20 / 20 | 41,540 / 41,540（含 SDK 2×） | 0 | 无 | ✅ 通过（~2.56 MB < 4 MiB，但保留了 SDK 重复 span） |
| `ollm-20x250k-grpc-default` | `openllmetry` | gRPC | 20 × 250 KiB | 无（默认） | 40（256,313 B） | **0 / 0** | **0** / 83,080 | 0 | `RESOURCE_EXHAUSTED (5153259 vs. 4194304)` | ❌ **整批丢失**（20 次累加 ~5.15 MB > 4 MiB） |
| `ollm-10x250k-http-default` | `openllmetry` | HTTP | 10 × 250 KiB | 无（默认） | 20（256,313 B） | 20 / 20 | 41,540 / 41,540 | 0 | 无 | ✅ 通过 |
| `oi-45x250k-http-default` | `openinference` | **HTTP** | **45 × 250 KiB** | 无（默认） | 45（512,898 B） | **0 / 0** | **0** / 93,465 | 0 | `Failed to export spans batch code: 400, reason: Bad Request` | ❌ **HTTP 同样整批丢失**（累加 ~23.08 MB > 20 MiB），日志静默 |
| `oi-10x250k-grpc-gzip` | `openinference` | gRPC | 10 × 250 KiB | `gzip` 压缩 | 10（512,898 B） | **0 / 0** | **0** / 20,770 | 0 | `RESOURCE_EXHAUSTED (after decompression larger than max 4194304)` | ❌ **gzip 无效**：Alloy 按解压后大小检查 4 MiB 上限 |
| `oi-40x100k-grpc-attr100k` | `openinference` | gRPC | 40 × 100 KiB | `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000` | 40（200,701 B） | **0 / 0** | **0** / 83,080 | 0 | `RESOURCE_EXHAUSTED (8065041 vs. 4194304)` | ❌ **单属性截断无效**：40 条各 200 KB 合计 ~8.06 MB 仍超限 |
| `oi-10x250k-grpc-bsp5` | `openinference` | gRPC | 10 × 250 KiB | `OTEL_BSP_MAX_EXPORT_BATCH_SIZE=5` | 10（512,898 B） | 10 / 10（分 2 批：`[5, 5]`） | 20,770 / 20,770 | 0 | 无 | ✅ 有效（每批 ~2.56 MB < 4 MiB） |
| `oi-10x250k-grpc-nocontent` | `openinference` | gRPC | 10 × 250 KiB | 关闭内容记录 | 10（**140 B**） | 10 / 10 | 20,770 / 20,770 | 0 | 无 | ✅ 有效（单 span 缩小 3,663×） |

---

### 2.3 实验 C：标准 LLM 场景 OTLP 透传完整性（PROTOCOL.md 第 1–3 项，默认 Alloy 配置 + gRPC Batch）

| Provider | 场景 | 插桩 | 发出 Span | Alloy 转发 Span | 转发 Token 字段（对比真值） | 计费 | 结论 |
|---|---|---|---:|---:|---|---|---|
| Anthropic | `create/cache_write` | `openllmetry` | 2（SDK + OLLM） | 2 | SDK: `in=1937, cw=1900, cr=0, out=111`; OLLM: `in=1937, cache_creation=1900, cr=0, out=111` | N/A | ⚠️ 属性 100% 精确透传；Alloy 不去重（#1 重复 span 原样透传） |
| Anthropic | `create/cache_read` | `openllmetry` | 2 | 2 | SDK: `in=1954, cw=13, cr=1900, out=123`; OLLM: `in=1954, cache_creation=13, cr=1900, out=123` | N/A | ⚠️ 精确透传，不去重 |
| Anthropic | `create_stream/cumulative` | `openllmetry` | 2 | 2 | SDK: `in=1954, out=123`; OLLM: `in=1954, out=124`（保留了 #2 的 +1） | N/A | ⚠️ 精确透传，不去重 |
| Anthropic | `create/thinking` | `openllmetry` | 2 | 2 | SDK: `in=29, out=800, reasoning=650`; OLLM: `in=29, out=800`（无 reasoning） | N/A | ⚠️ 精确透传，不去重 |
| Anthropic | `create/cache_write_1h` | `openllmetry` | 2 | 2 | SDK 私有 TTL 字段 `ephemeral_1h_input_tokens=1900` / `5m=0` 完整保留 | N/A | ⚠️ 精确透传（私有 TTL 属性未丢），不去重 |
| Anthropic | `create/cache_write_mixed` | `openllmetry` | 2 | 2 | SDK 私有 TTL 字段 `ephemeral_5m=400`, `1h=1500` 完整保留 | N/A | ⚠️ 精确透传，不去重 |
| Anthropic | `create/cache_write` | `openinference` | 1 | 1 | `prompt=1937, cw=1900, completion=111, total=2048`（匹配真值） | N/A | ✅ 100% 精确透传 |
| Anthropic | `create/cache_read` | `openinference` | 1 | 1 | `prompt=1954, cr=1900, cw=13, completion=123, total=2077`（匹配真值） | N/A | ✅ 100% 精确透传 |
| Anthropic | `create_stream/cumulative` | `openinference` | 1 | 1 | `prompt=1954, cr=1900, cw=13, completion=123, total=2077`（匹配真值） | N/A | ✅ 100% 精确透传 |
| Anthropic | `create/thinking` | `openinference` | 1 | 1 | `prompt=29, completion=800, reasoning=650, total=829`（匹配真值） | N/A | ✅ 100% 精确透传 |
| Anthropic | `create/cache_write_1h` | `openinference` | 1 | 1 | `prompt=1937, cw=1900, completion=111, total=2048`（插桩层无 1h 拆分） | N/A | ✅ 精确透传（#8 归因于插桩层） |
| Anthropic | `create/cache_write_mixed` | `openinference` | 1 | 1 | `prompt=1937, cw=1900, completion=111, total=2048` | N/A | ✅ 精确透传 |
| OpenAI | `chat/cached` | `openllmetry` | 1 | 1 | `in=2006, cr=1920, out=300, total=2306, reasoning_tokens=0` | N/A | ✅ 精确透传 |
| OpenAI | `chat/reasoning` | `openllmetry` | 1 | 1 | `in=120, out=900, total=1020, reasoning_tokens=640`（非规范键名原样透传） | N/A | ✅ 精确透传 |
| OpenAI | `chat_stream_no_usage/cached` | `openllmetry` | 1 | 1 | `{}`（空 usage 原样透传） | N/A | ✅ 精确透传 |
| OpenAI | `async_chat/cached` | `openllmetry` | 1 | 1 | `in=2006, cr=1920, out=300, total=2306` | N/A | ✅ 精确透传 |
| OpenAI | `chat/cached` | `openinference` | 1 | 1 | `prompt=2006, cr=1920, completion=300, total=2306`（匹配真值） | N/A | ✅ 100% 精确透传 |
| OpenAI | `chat/reasoning` | `openinference` | 1 | 1 | `prompt=120, completion=900, reasoning=640, total=1020`（匹配真值） | N/A | ✅ 100% 精确透传 |
| OpenAI | `chat_stream_no_usage/cached` | `openinference` | 1 | 1 | `{}` | N/A | ✅ 精确透传 |
| OpenAI | `async_chat/cached` | `openinference` | 1 | 1 | `prompt=2006, cr=1920, completion=300, total=2306` | N/A | ✅ 100% 精确透传 |
| Gemini | `generate/thinking` | `openinference` | 1 | 1 | `prompt=120, completion=900, reasoning=640, total=1020`（匹配真值） | N/A | ✅ 100% 精确透传 |
| Gemini | `async_generate/thinking` | `openinference` | 1 | 1 | `prompt=120, completion=900, reasoning=640, total=1020`（匹配真值） | N/A | ✅ 100% 精确透传 |

---

## 3. 核心发现（逐条标注「实测」或「推测」）

### 发现 1【实测】：Grafana Alloy 完整继承了上游 OTel Collector 的默认接收上限——OTLP/gRPC 默认 4 MiB，OTLP/HTTP 默认 20 MiB
- `otelcol.receiver.otlp` 不配置上限时，gRPC 端口（4317）硬上限为精确的 **`4,194,304 B`（4 MiB）**，HTTP 端口（4318）硬上限为精确的 **`20,971,520 B`（20 MiB）**。
- 仅将配置中 `max_recv_msg_size` 改为 `"64MiB"` 后，`payload/text_8m`（~16 MB）在 Simple 与 Batch 下均 `3 / 3` 零报错通过，证实默认拦截完全来自 `otelcol.receiver.otlp` 的默认值。
- **报错原文（gRPC 单条 8 MB Simple）**：
  ```text
  Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:41417, retrying in 1.02s. Error details: grpc: received message larger than max (16019667 vs. 4194304)
  Failed to export traces to 127.0.0.1:41417, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (16019667 vs. 4194304)
  ```
- **报错原文（HTTP 20 MiB + 1 B 边界探测）**：
  ```text
  HTTP 400
  {"code":3,"message":"http: request body too large"}
  ```

### 发现 2【实测】：单个大 span 或一批中等 prompt（10×250 KiB）在 BatchSpanProcessor 下均导致整批静默丢失（gRPC 和 HTTP 都会触发）
- **单条大 span 拖垮同批小 span（复现 #21）**：
  - `openinference` + `payload/text_8m` + Batch + gRPC：`0 / 3`（同批前后 2 次正常小调用一并丢失）。
  - `openllmetry` + `payload/text_8m` + Batch + gRPC：`0 / 6`（3 条 SDK 原生小 span 与 2 条普通调用 span 全部陪葬）。
  - 报错原文（`default-grpc-batch-8m`）：
    ```text
    Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:41417, retrying in 0.87s. Error details: grpc: received message larger than max (16058365 vs. 4194304)
    Failed to export traces to 127.0.0.1:41417, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (16058365 vs. 4194304)
    ```
- **批量中等 prompt 累积超限（复现 #22）**：
  - `openinference` 10 × 250 KiB 走默认 gRPC：每条 span 约 513 KB（仅为 4 MiB 上限的 12%），但 10 条合并为一个 batch 后达 `5,138,431 B`，整批被拒，收到 **`0 / 10`**（20,770 tokens 全部丢失），且客户端对 `RESOURCE_EXHAUSTED` 退避重试拖慢退出（`shutdown_elapsed_s = 7.836s`，而正常 HTTP 仅 `0.019s`）。
    ```text
    Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:41417, retrying in 0.88s. Error details: grpc: received message larger than max (5138431 vs. 4194304)
    Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:41417, retrying in 4.59s. Error details: grpc: received message larger than max (5138431 vs. 4194304)
    Failed to export traces to 127.0.0.1:41417, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (5138431 vs. 4194304)
    ```
  - `openllmetry` 10 × 250 KiB（仅存一份内容，合计 ~2.56 MB）走 gRPC 勉强通过（`20 / 20`），增至 20 × 250 KiB（合计 `5,153,259 B`）同样整批归零（**`0 / 40`**）。
- **OTLP/HTTP 20 MiB 批量累积整批丢失（首次实测证实此前 README #21/#22 的推测）**：
  - `openinference` 45 × 250 KiB 走默认 OTLP/HTTP：45 条 span 合计 ~23.08 MB > 20 MiB，收到 **`0 / 45`**（93,465 tokens 全部丢失）。
  - 报错原文（`oi-45x250k-http-default`）：
    ```text
    Failed to export spans batch code: 400, reason: Bad Request
    ```
  - 与 gRPC 不同，OTel Python HTTP exporter 对 `400 Bad Request` 不做重试（`shutdown_elapsed_s = 0.060s`），批次直接丢弃。

### 发现 3【实测】：Alloy 侧日志完全静默，且 `otelcol_receiver_refused_spans_total` 指标同样看不出任何拒收
- **日志静默**：所有超限拒收场景（无论 gRPC 还是 HTTP、无论带 `--stability.level=experimental` 还是纯 GA 模式），Alloy 默认 `info` 级别日志中均只有正常启动行，**没有任何 `level=error` 或 `level=warn` 记录（全部 0 行）**。
- **管线级指标静默（重要监控盲区）**：抓取 Alloy 自身 `/metrics` 发现，超限请求在到达 `receiverhelper` 之前就被传输层拦下，因此 **`otelcol_receiver_refused_spans_total` 与 `otelcol_receiver_failed_spans_total` 均为 0（在无成功请求时甚至根本没有暴露该指标序列）**。
- **唯一可见的服务端信号在传输层指标**：
  - gRPC：`rpc_server_call_duration_seconds_count{component_id="otelcol.receiver.otlp.default", rpc_method="opentelemetry.proto.collector.trace.v1.TraceService/Export", rpc_response_status_code="RESOURCE_EXHAUSTED", rpc_system_name="grpc"} 4`（每批被拒触发了 4 次 RPC 尝试）。
  - HTTP：`http_server_request_duration_seconds_count{component_id="otelcol.receiver.otlp.default", http_request_method="POST", http_response_status_code="400", http_route="/v1/traces"} 1`。
- 这意味着如果运维团队只盯 Alloy 错误日志或 `otelcol_receiver_refused_spans_total` 告警面板，大载荷/大批量导致的 LLM span 整批丢失在服务端将**完全不可见**。
- **跨产品推断（未在 `otelcol-contrib` 上实测）**：Alloy、Jaeger、Tempo 共用上游同一 `otlpreceiver`，因此上游 `otelcol-contrib`（README #22）在传输层拒收时很可能同样不计入 `otelcol_receiver_refused_spans_total`（同轮 wave 3 已在 `signoz-otel-collector` 上复现该指标盲区）。

### 发现 4【实测】：gzip 压缩和单属性长度截断均挡不住 Alloy gRPC 批量累积超限；缩小 Batch 大小或关闭内容记录有效
- **gzip 压缩无效**：开启 `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION=gzip` 发送 10 × 250 KiB（OpenInference）仍然 **`0 / 10`**，因为 Alloy 的 gRPC 服务端按**解压后**大小检查 4 MiB 上限。
  - 报错原文：
    ```text
    Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:41417, retrying in 1.03s. Error details: grpc: received message after decompression larger than max 4194304
    Failed to export traces to 127.0.0.1:41417, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message after decompression larger than max 4194304
    ```
- **属性长度限制无效**：设置 `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000` 发送 40 × 100 KiB（OpenInference）仍然 **`0 / 40`**（`8065041 vs. 4194304`），因为 OpenInference 每条 span 有两份 100k 字符属性（合计 ~200 KB/span），40 条打包后仍远超 4 MiB。
- **缩小批大小有效（有前提）**：`OTEL_BSP_MAX_EXPORT_BATCH_SIZE=5` 将 10 条 250 KiB 拆成两批 `[5, 5]`（每批 ~2.56 MB），全部通过（`10 / 10`）。但【推测】当单条 prompt 更大（例如 > 800 KiB 的 OpenInference span，每条 ~1.6 MB）时，5 条一批仍会超过 4 MiB。
- **关闭内容记录最稳妥**：设置 `OPENINFERENCE_HIDE_INPUTS=true` 与 `OPENINFERENCE_HIDE_OUTPUTS=true` 后，单条 span 从 `512,897 B` 降至 **`140 B`**（缩小约 3,663 倍），`10 / 10` 一次通过。

### 发现 5【实测】：常规大小下 Alloy 100% 精确透传所有 LLM span 与 token 属性，不做去重也不做字段改写
- 在 PROTOCOL.md 第 1–3 项的 22 个常规场景（Anthropic / OpenAI / Gemini × OpenLLMetry / OpenInference，共 28 条 span）中，Alloy 转发前后的 `spanId`、scope 与全部 `*token*` 属性完全一致（100% 精确匹配，含 Anthropic SDK 私有 1h TTL 属性 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens`）。
- 作为透明转发层，Alloy 不会对上游问题兜底：OpenLLMetry + Anthropic SDK 原生的重复 span（#1）、流式 +1（#2）以及非规范键名（#3/#14）都会原样发往下游后端。

### 发现 6【实测，工程使用注意】：`otelcol.exporter.debug` 在 Alloy v1.22.0 仍需 `--stability.level=experimental`
- 使用 `otelcol.exporter.debug` 排查 OTLP span 时，默认运行会被 Alloy 拒绝并报错：
  ```text
  Error: /etc/alloy/config.alloy:16:1: component "otelcol.exporter.debug" is at stability level "experimental", which is below the minimum allowed stability level "generally-available". Use --stability.level command-line flag to enable "experimental" features
  ```
- 对照验证表明，是否开启 `--stability.level=experimental` 不影响 `otelcol.receiver.otlp`（GA 组件）的默认上限与日志静默行为。

---

## 4. 本次测试的局限

1. **未测下游整条链路的多跳上限**：本测试仅在「应用 → Alloy → 本地不限大小 JSON Sink」单跳中验证；生产环境常见的「应用 → Alloy → 远端 Collector / Tempo / Grafana Cloud / Phoenix」链路中，即便把 Alloy 的 `max_recv_msg_size` 调大到 64 MiB，若下游 gRPC/HTTP 接收端或 `otelcol.processor.batch` 的分批上限更小，仍可能在下一跳被拒。
2. **未测 OTLP/HTTP + gzip 压缩场景**：本次实测了 gRPC + gzip 按解压后大小限制，未在 Alloy 上单独验证 OTLP/HTTP 启用 gzip 时的行为（注：同轮 Jaeger v2.23.0、ClickStack 与 SigNoz 使用同一 `otlpreceiver`，均已实测 HTTP + gzip 按解压后大小检查，gzip 无法绕过 20 MiB 上限）。
3. **未测 `otelcol.processor.batch` 与 `otelcol.processor.memory_limiter` 组合**：本测试聚焦 Alloy 默认 `otelcol.receiver.otlp` 接收行为，未在 Alloy 内部串联 `otelcol.processor.batch`（按字节/条数重新合批）对下游导出产生二次超限的影响。
4. **未测真实高并发稳态流量**：Batch 累积实验在单进程内串行快速触发（几十毫秒内完成全部 mock 请求，落入同一个 5 秒 Batch 窗口），用于验证协议与默认参数下的确定性边界；真实线上是否触发取决于单个进程的吞吐与 5 秒窗口内结束的 span 字节总和。
5. **未测 OpenLIT**：Alloy 本身是协议无关的 OTLP 收集器，协议层行为不受具体插桩品牌影响，按 PROTOCOL.md 仅在标准场景中使用 `openllmetry` 与 `openinference`。

---

## 5. 附：本目录文件清单（可独立复现）

- `industry/alloy/alloy-default.alloy`：默认 `otelcol.receiver.otlp` 配置（不设任何上限，接 debug + 本地 JSON sink）
- `industry/alloy/alloy-default-ga.alloy`：纯 GA 组件默认配置（不需 `--stability.level=experimental`）
- `industry/alloy/alloy-64mib.alloy`：对照组配置（gRPC 与 HTTP 接收上限设为 `64MiB`）
- `industry/alloy/run_experiment.py`：完整自动化测试脚本（支持 `--part all|payload|batch|passthrough|smoke`）
- `industry/alloy/raw_results.json`：全部 28 组实验与 HTTP 边界探测的原始 JSON 记录
- `industry/alloy/RESULT.md`：本报告
