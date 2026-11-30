# OTel Collector 默认接收上限实验（README 片段）

本目录用于独立验证 `otel/opentelemetry-collector-contrib:0.166.0` 在默认配置下的 OTLP gRPC / HTTP 载荷上限，以及应用侧 `BatchSpanProcessor` 在遇到单个超大 span 时的同批丢弃行为。

## 目录内容

- `otel-collector-default.yaml`：默认 OTLP 接收配置（仅开启 gRPC `:4317` 与 HTTP `:4318`，未设置 `max_recv_msg_size_mib` / `max_request_body_size`），导出至 `debug` + `file` 以便精确计数。
- `otel-collector-64mib.yaml`：对照配置，仅添加 `receivers.otlp.protocols.grpc.max_recv_msg_size_mib: 64`。
- `run_experiment.py`：复现脚本，复用仓库根目录的 `check.run()`、`check_payload.STACKS["openinference"]` 与 `mock_anthropic`，将 Collector 映射到宿主机 `127.0.0.1:14317`（gRPC）与 `127.0.0.1:14318`（HTTP），测完自动 `docker rm -f` 清理自建容器。
- `RESULT.md`：完整实验表格、应用侧与 Collector 侧原始报错原文、实测/推测标注。
- `raw_results.json`：最近一次运行采集的原始结构化记录与完整容器日志。

## 运行命令

```bash
cd .
python3 collector/run_experiment.py
```

## 摘要（可摘录至主 README）

- **OTLP/gRPC（默认 4 MiB = 4,194,304 B）**：`openinference` 栈下 `payload/text_8m`（约 16 MB span）触发 `StatusCode.RESOURCE_EXHAUSTED: grpc: received message larger than max (16019671 vs. 4194304)`。使用 `SimpleSpanProcessor` 时仅大 span 被拒（收到 `2/3`）；使用 `BatchSpanProcessor` 时同批前后 2 次正常小调用一并丢失（收到 `0/3`，批量消息 `16058369 B`）。将 `max_recv_msg_size_mib` 调至 `64` 后两种处理器均 `3/3` 通过。
- **OTLP/HTTP（默认 20 MiB = 20,971,520 B）**：`payload/text_8m`（约 16 MB 未压缩请求体）在 Simple 与 Batch 下均 `3/3` 通过；直接边界探测确认 `20,971,520 B` 返回 `HTTP 200`，`20,971,521 B` 返回 `HTTP 400 {"code":3,"message":"http: request body too large"}`。
- **静默失败**：上述 gRPC 与 HTTP 超限拒收在 Collector 默认 `info` 日志级别下均不输出任何 error/warn 日志。
