# OpenTelemetry Collector 默认 OTLP 接收上限实验结果

## 1. 实验环境与版本（实测）

- **Collector 镜像**：`otel/opentelemetry-collector-contrib:0.166.0`（Digest：`sha256:3e18fe04181de50bdd72e23ad4a4d6214b54351e63d496f1c58127cc4541ad7f`）
- **应用侧栈**：`check_payload.STACKS["openinference"]`（通过 `check.run()` 调用 `run_case.py`）
  - `opentelemetry-sdk`: `1.45.2`
  - `opentelemetry-exporter-otlp-proto-grpc`: `1.45.2`（默认压缩：`0` / 不压缩）
  - `opentelemetry-exporter-otlp-proto-http`: `1.45.2`（默认压缩：`Compression.NONE` / 不压缩）
  - `openinference-instrumentation-anthropic`: `3.3.9`
  - `grpcio`: `1.86.0`
- **测试场景结构**：每个 case 依次发起 3 次 Anthropic API 调用——**小（前）、大（中）、小（后）**，进程内 `InMemorySpanExporter` 均稳定捕获 **3 个 span**（期望 span 数 = 3）。
  - `payload/text_2m`：大调用用户输入 2 MB 文本，因 OpenInference 同时写入 `input.value` 与消息属性，单条大 span 属性总字节约 **4,018,295 B（~3.83 MiB）**，小 span 约 **18.3 KB**。
  - `payload/text_8m`：大调用用户输入 8 MB 文本，单条大 span 属性总字节约 **16,018,296 B（~15.28 MiB）**，小 span 约 **18.3 KB**。
- **计数校验方式**：每个场景单独启动干净容器，同时启用 `debug` exporter（`verbosity: basic`，`sampling_initial: 1000`，`sampling_thereafter: 1`）与 `file` exporter（`/data/traces.jsonl`），通过比对 `spanId` 与日志计数双重确认 Collector 实际收到的 span 数量及具体存活情况。

---

## 2. 核心结论（区分「实测」与「推测」）

1. **【实测】Collector 默认配置下，OTLP/gRPC 接收端存在 4 MiB（4,194,304 B）硬上限，超过即拒收。**
   - `otel-collector-default.yaml` 未配置 `max_recv_msg_size_mib` 时，发送 `payload/text_8m`（单条大 span 序列化后 `16,019,671 B`）直接触发 gRPC `RESOURCE_EXHAUSTED`：`grpc: received message larger than max (16019671 vs. 4194304)`。
   - `payload/text_2m`（单条大 span 约 `4.02 MB`，Batch 3 条合计约 `4.06 MB` < `4,194,304 B`）贴近上限但未超限，Simple 与 Batch 下均为 `3 / 3` 通过。
2. **【实测】应用侧使用 `BatchSpanProcessor` 时，同批中只要包含一个超过 4 MiB 的大 span，整批的小 span 会一起丢失。**
   - `SimpleSpanProcessor` + `payload/text_8m`：Collector 收到 **2 / 3**（小前、小后均存活，仅大 span 被拒）。
   - `BatchSpanProcessor` + `payload/text_8m`：3 条 span 打包在同一个 `ExportTraceServiceRequest` 中（总大小 `16,058,369 B` > `4,194,304 B`），整批被拒，Collector 收到 **0 / 3**，同批前后 2 次完全正常的小调用一并丢失。
3. **【实测】Collector 默认 `info` 日志级别下，对 gRPC 超限拒收与 HTTP 超限拒收均不打印任何 error/warn 日志（Collector 侧静默）。**
   - 所有被拒场景中，Collector 容器日志仅包含启动日志和成功放行的 `Traces` debug 行，没有任何拒绝或报错提示；错误只返回给应用侧 exporter。
   - 同时，OTel Python gRPC exporter 将 `RESOURCE_EXHAUSTED` 当作可重试瞬态错误（`Transient error ... retrying`），会对必败的超限请求反复退避重试后才放弃。
4. **【实测】仅将 `receivers.otlp.protocols.grpc.max_recv_msg_size_mib` 设为 `64` 后，`payload/text_8m` 在 Simple 与 Batch 下均全部通过（`3 / 3`），零报错。**
   - 直接证实前述丢 span 完全由 Collector gRPC 接收端默认 4 MiB 上限导致（与客户端 gRPC 限制或应用逻辑无关）。
5. **【实测】Collector 默认配置下，OTLP/HTTP 接收端（4318）能让 `payload/text_8m`（~16 MB）通过（Simple/Batch 均 `3 / 3`），但 HTTP 接收端并非无上限——默认上限实测为精确的 20 MiB（20,971,520 B）。**
   - 直接向默认配置容器的 `http://127.0.0.1:14318/v1/traces` 发送未压缩请求体探测：
     - `20,971,520 B`（精确 20 MiB）→ `HTTP 200 {"partialSuccess":{}}`
     - `20,971,521 B`（20 MiB + 1 B）→ `HTTP 400 {"code":3,"message":"http: request body too large"}`
   - `payload/text_8m` 在 OTLP/HTTP 下通过，是因为约 16 MB 的未压缩请求体小于 20 MiB 默认上限。
6. **【推测】如果 OTLP/HTTP 下未开启压缩，且单条 span 或同批多条 span 合计超过 20 MiB（例如单个 >10 MB 文本在 OpenInference 下膨胀到 >20 MB，或同一批内出现两条 `text_8m` 合计 ~32 MB），`BatchSpanProcessor` 同样会因 `HTTP 400` 触发整批丢弃。**
   - 本次未用 `check.run()` 构造 >20 MiB 的 HTTP `BatchSpanProcessor` 用例，因此该连锁效果标注为**推测**（20 MiB HTTP 接收上限本身为**实测**）。

---

## 3. 实验结果汇总表（全部为「实测」）

### 3.1 `check.run()` 端到端实验（`openinference`，每场景 3 次调用：小 / 大 / 小）

| Collector 配置 | 协议 | 处理器 | 用例（大调用输入） | 应用侧报错 | Collector 收到 span（file / debug） | 期望 span | 存活明细（小前 / 大中 / 小后） | 性质 |
|---|---|---|---|---|---:|---:|---|---|
| 默认（未设上限） | OTLP/gRPC (`:14317`) | Simple (`BATCH=0`) | `payload/text_2m` | 无 | 3 / 3 | 3 | 存活 / 存活 / 存活 | 实测 |
| 默认（未设上限） | OTLP/gRPC (`:14317`) | Simple (`BATCH=0`) | `payload/text_8m` | `StatusCode.RESOURCE_EXHAUSTED` (`16019671 vs. 4194304`) | **2 / 2** | 3 | 存活 / **丢失** / 存活 | 实测 |
| 默认（未设上限） | OTLP/gRPC (`:14317`) | Batch (`BATCH=1`) | `payload/text_2m` | 无 | 3 / 3 | 3 | 存活 / 存活 / 存活 | 实测 |
| 默认（未设上限） | OTLP/gRPC (`:14317`) | Batch (`BATCH=1`) | `payload/text_8m` | `StatusCode.RESOURCE_EXHAUSTED` (`16058369 vs. 4194304`) | **0 / 0** | 3 | **丢失 / 丢失 / 丢失** | 实测 |
| 对照（gRPC `64 MiB`） | OTLP/gRPC (`:14317`) | Simple (`BATCH=0`) | `payload/text_8m` | 无 | 3 / 3 | 3 | 存活 / 存活 / 存活 | 实测 |
| 对照（gRPC `64 MiB`） | OTLP/gRPC (`:14317`) | Batch (`BATCH=1`) | `payload/text_8m` | 无 | 3 / 3 | 3 | 存活 / 存活 / 存活 | 实测 |
| 默认（未设上限） | OTLP/HTTP (`:14318`) | Simple (`BATCH=0`) | `payload/text_2m` | 无 | 3 / 3 | 3 | 存活 / 存活 / 存活 | 实测 |
| 默认（未设上限） | OTLP/HTTP (`:14318`) | Simple (`BATCH=0`) | `payload/text_8m` | 无 | 3 / 3 | 3 | 存活 / 存活 / 存活 | 实测 |
| 默认（未设上限） | OTLP/HTTP (`:14318`) | Batch (`BATCH=1`) | `payload/text_2m` | 无 | 3 / 3 | 3 | 存活 / 存活 / 存活 | 实测 |
| 默认（未设上限） | OTLP/HTTP (`:14318`) | Batch (`BATCH=1`) | `payload/text_8m` | 无 | 3 / 3 | 3 | 存活 / 存活 / 存活 | 实测 |

### 3.2 补充：OTLP/HTTP 默认请求体大小边界探测（`otel-collector-default.yaml`，未压缩 POST `/v1/traces`）

| 请求体字节数 | 对应大小 | HTTP 状态码 | Collector 返回响应原文 | Collector 容器错误日志 | 性质 |
|---:|---|---:|---|---|---|
| `16,777,216 B` | 16 MiB | `200` | `{"partialSuccess":{}}` | 无 | 实测 |
| `20,971,520 B` | 20 MiB（精确） | `200` | `{"partialSuccess":{}}` | 无 | 实测 |
| `20,971,521 B` | 20 MiB + 1 B | **`400`** | `{"code":3,"message":"http: request body too large"}` | 无 | 实测 |
| `22,020,096 B` | 21 MiB | **`400`** | `{"code":3,"message":"http: request body too large"}` | 无 | 实测 |

---

## 4. 原始报错原文（实测）

### 4.1 应用侧 `stderr` 原文：`default-grpc-simple-8m`（SimpleSpanProcessor + `payload/text_8m`）

```text
Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:14317, retrying in 1.20s. Error details: grpc: received message larger than max (16019671 vs. 4194304)
Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:14317, retrying in 4.35s. Error details: grpc: received message larger than max (16019671 vs. 4194304)
Failed to export traces to 127.0.0.1:14317, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (16019671 vs. 4194304)
```

### 4.2 应用侧 `stderr` 原文：`default-grpc-batch-8m`（BatchSpanProcessor + `payload/text_8m`）

```text
Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:14317, retrying in 1.14s. Error details: grpc: received message larger than max (16058369 vs. 4194304)
Failed to export traces to 127.0.0.1:14317, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (16058369 vs. 4194304)
```

### 4.3 Collector 侧日志原文：`default-grpc-batch-8m`（默认 `info` 级别下无任何 error/warn 行）

```text
2026-11-30T16:56:30.887Z	info	otelconftelemetry/tracer.go:47	Internal trace telemetry disabled	{"resource": {"service.instance.id": "a0982eb8-d690-4eb4-83bc-918b9688b6e2", "service.name": "otelcol-contrib", "service.version": "0.166.0"}}
2026-11-30T16:56:30.889Z	info	service@v0.166.0/service.go:234	Starting otelcol-contrib...	{"resource": {"service.instance.id": "a0982eb8-d690-4eb4-83bc-918b9688b6e2", "service.name": "otelcol-contrib", "service.version": "0.166.0"}, "Version": "0.166.0", "NumCPU": 18, "FIPS140": false}
2026-11-30T16:56:30.889Z	info	extensions/extensions.go:43	Starting extensions...	{"resource": {"service.instance.id": "a0982eb8-d690-4eb4-83bc-918b9688b6e2", "service.name": "otelcol-contrib", "service.version": "0.166.0"}}
2026-11-30T16:56:30.889Z	info	otlpreceiver@v0.166.0/otlp.go:150	Starting GRPC server	{"resource": {"service.instance.id": "a0982eb8-d690-4eb4-83bc-918b9688b6e2", "service.name": "otelcol-contrib", "service.version": "0.166.0"}, "otelcol.component.id": "otlp", "otelcol.component.kind": "receiver", "endpoint": "[::]:4317"}
2026-11-30T16:56:30.889Z	info	otlpreceiver@v0.166.0/otlp.go:205	Starting HTTP server	{"resource": {"service.instance.id": "a0982eb8-d690-4eb4-83bc-918b9688b6e2", "service.name": "otelcol-contrib", "service.version": "0.166.0"}, "otelcol.component.id": "otlp", "otelcol.component.kind": "receiver", "endpoint": "[::]:4318"}
2026-11-30T16:56:30.889Z	info	service@v0.166.0/service.go:258	Everything is ready. Begin running and processing data.	{"resource": {"service.instance.id": "a0982eb8-d690-4eb4-83bc-918b9688b6e2", "service.name": "otelcol-contrib", "service.version": "0.166.0"}}
```

（注：`default-grpc-simple-8m` 中 Collector 仅额外输出 2 条 `spans: 1` 的正常 `Traces` 日志，同样没有任何 error/warn 行。）

### 4.4 OTLP/HTTP 超限响应原文（`20,971,521 B`）

```text
HTTP 400
{"code":3,"message":"http: request body too large"}
```

---

## 5. 复现方式

```bash
cd .
python3 collector/run_experiment.py
```

脚本会逐场景拉起独立的 `otel/opentelemetry-collector-contrib:0.166.0` 容器（映射 `127.0.0.1:14317` / `14318`，不触碰宿主机 4317/6006 与其他容器），执行完自动 `docker rm -f` 清理，并将原始日志与 span 存活记录写入 `collector/raw_results.json`。
