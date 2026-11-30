> 注：这是 agy 的原始实验报告。devin 审核后更正了其中几处推测（见 `REVIEW.md`），最终结论以仓库 README 的「补充：批量累积超限与截断后的 JSON」一节为准。

# 任务 B 实验结果：普通大小 prompt 批量累积触发 OTel Collector 4 MiB gRPC 上限

## 1. 实验目的与背景

针对先前「单条 8 MB 大 span 超过 Collector 4 MiB gRPC 上限导致整批丢失」的结论，一位 OTel 维护者指出：现实中未必需要单条超大 prompt，**多个普通大小的 prompt 在 `BatchSpanProcessor` 里攒成一批后，同样可能累计超过 4 MiB 导致整批丢失**。本实验在真实 `otel/opentelemetry-collector-contrib:0.166.0` 容器上实测验证该现象，并对比两类缓解措施（调小批大小、关闭内容记录）的实际效果。

---

## 2. 实验环境与方法（实测）

- **Collector 镜像**：`otel/opentelemetry-collector-contrib:0.166.0`
- **Collector 配置**：[`followup_nicolas/collector-config.yaml`](collector-config.yaml)
  - OTLP/gRPC 接收端监听 `0.0.0.0:4317`（映射到宿主机 `127.0.0.1:34317`，容器名 `nicolas-collector`），**未设置 `max_recv_msg_size_mib`**（沿用 gRPC 默认 4 MiB = `4,194,304 B`）。
  - 同时启用 `file`（`/data/traces.jsonl`）与 `debug`（`verbosity: basic`）exporter；每个场景独立启动干净容器，结束后 `docker rm -f nicolas-collector` 清理。
- **应用侧版本（各自独立 `uv` 环境，全部使用本地 `mock_anthropic.py`，不调用真实 API）**：
  - `anthropic`: `2.15.0`
  - `opentelemetry-sdk`: `1.45.2`（`BatchSpanProcessor` 不传构造参数，沿用 SDK 默认值：`max_export_batch_size=512`、`schedule_delay_millis=5000`、`max_queue_size=2048`）
  - `opentelemetry-exporter-otlp-proto-grpc`: `1.45.2`（默认 `compression=0`，即不压缩）
  - `grpcio`: `1.86.0`
  - OpenInference：`openinference-instrumentation-anthropic` `3.3.9`
  - OpenLLMetry：`opentelemetry-instrumentation-anthropic` `0.63.1`
- **单次调用构造**：
  - 每个进程内串行发起 `N` 次非流式 `client.messages.create` 请求（`mock_anthropic.py` 的 `cache_read` 场景），每次真值 token 为：**输入 1,954（含缓存 1,900 + 缓存写 13 + 非缓存 41）+ 输出 123 = 2,077 tokens**。
  - 系统提示词固定为短文本 `"You are a helpful assistant."`；用户 prompt 为精确 `S × 1024` 字节的英文文本（`S=100` 即 `102,400 B` ≈ 约 2.5 万英文 token，`S=250` 即 `256,000 B` ≈ 约 6.4 万英文 token，远小于 4 MiB）。
  - 进程内同时挂载 `SimpleSpanProcessor(InMemorySpanExporter())` 作为对照真值，记录捕获的 span 数、单条 span 属性字节数与 token 总和；`N` 次调用结束后调用 `provider.shutdown()` 冲刷 `BatchSpanProcessor`。
- **关于 OpenLLMetry 的 span 数量说明**：
  - 因 `anthropic 2.15.0` 自带原生 OTel tracing（`com.anthropic.sdk.python`，见仓库 `README.md` 发现 #1），默认不设 `ANTHROPIC_OPEN_TELEMETRY=false` 时，OpenLLMetry 下每次调用会产生 **2 条带 token 的 span**（1 条约 `S` KiB 的 OpenLLMetry span + 1 条约 `0.2` KB 的 SDK 原生 span），因此进程内期望 span 数为 `2N`、进程内汇总 token 为真值的 2 倍。
  - 为排除「是否由 SDK 原生重复 span 引起」的干扰，本实验额外加入了 `ANTHROPIC_OPEN_TELEMETRY=false` 对照组（每次调用仅 1 条 span）。

---

## 3. 实验结果总表（全部为「实测」）

> 说明：
> - 「期望 span（进程内）」指同一进程内 `InMemorySpanExporter` 捕获的 span 总数；括号内标注 OpenLLMetry 的按 scope 拆分情况（`OLLM + SDK原生`）。
> - 「Collector 收到 span」以 `file` exporter 落盘的 `/data/traces.jsonl` 精确解析为准；`debug` exporter 批次记录用于核验分批行为（见第 6 节注记）。
> - 「Token 总和（收 / 进程内 / 调用真值）」为 `input + output` 合计；单次调用真值 = `2,077` tokens。
> - 完整原始数据与完整 stderr 保存在 [`followup_nicolas/raw_results_b.json`](raw_results_b.json)。

### 3.1 基准测试：默认 `BatchSpanProcessor`（无缓解）

| 插桩 | S (KiB) | N (次) | 缓解方式 | 单条插桩 span 均值 | 期望 span（进程内） | Collector 收到 span | Token 总和（Collector / 进程内 / 真值） | 应用侧导出错误（节选） |
|---|---:|---:|---|---:|---:|---:|---|---|
| OpenInference | 100 | 10 | 无（默认） | 205,696 B | 10 | **10** (✅) | 20,770 / 20,770 / 20,770 | 无 |
| OpenInference | 100 | 20 | 无（默认） | 205,697 B | 20 | **20** (✅) | 41,540 / 41,540 / 41,540 | 无 |
| OpenInference | 100 | 40 | 无（默认） | 205,697 B | 40 | **0** (❌ 整批丢失) | **0** / 83,080 / 83,080 | `RESOURCE_EXHAUSTED` (`8264883 vs. 4194304`) |
| OpenInference | 250 | 10 | 无（默认） | 512,897 B | 10 | **0** (❌ 整批丢失) | **0** / 20,770 / 20,770 | `RESOURCE_EXHAUSTED` (`5138433 vs. 4194304`) |
| OpenInference | 250 | 20 | 无（默认） | 512,897 B | 20 | **0** (❌ 整批丢失) | **0** / 41,540 / 41,540 | `RESOURCE_EXHAUSTED` (`10276584 vs. 4194304`) |
| OpenInference | 250 | 40 | 无（默认） | 512,898 B | 40 | **0** (❌ 整批丢失) | **0** / 83,080 / 83,080 | `RESOURCE_EXHAUSTED` (`20552923 vs. 4194304`) |
| OpenLLMetry | 100 | 10 | 无（默认） | 102,714 B | 20 (10+10) | **20** (✅) | 41,540 / 41,540 / 20,770 | 无 |
| OpenLLMetry | 100 | 20 | 无（默认） | 102,714 B | 40 (20+20) | **40** (✅) | 83,080 / 83,080 / 41,540 | 无 |
| OpenLLMetry | 100 | 40 | 无（默认） | 102,714 B | 80 (40+40) | **80** (✅) | 166,160 / 166,160 / 83,080 | 无 |
| OpenLLMetry | 100 | 50 | 无（默认） | 102,714 B | 100 (50+50) | **0** (❌ 整批丢失) | **0** / 207,700 / 103,850 | `RESOURCE_EXHAUSTED` (`5202772 vs. 4194304`) |
| OpenLLMetry | 250 | 10 | 无（默认） | 256,314 B | 20 (10+10) | **20** (✅) | 41,540 / 41,540 / 20,770 | 无 |
| OpenLLMetry | 250 | 20 | 无（默认） | 256,314 B | 40 (20+20) | **0** (❌ 整批丢失) | **0** / 83,080 / 41,540 | `RESOURCE_EXHAUSTED` (`5153301 vs. 4194304`) |
| OpenLLMetry | 250 | 40 | 无（默认） | 256,314 B | 80 (40+40) | **0** (❌ 整批丢失) | **0** / 166,160 / 83,080 | `RESOURCE_EXHAUSTED` (`10306282 vs. 4194304`) |
| OpenLLMetry（对照） | 250 | 20 | 无（默认，关 SDK 原生 span） | 256,314 B | 20 (20+0) | **0** (❌ 整批丢失) | **0** / 41,540 / 41,540 | `RESOURCE_EXHAUSTED` (`5137842 vs. 4194304`) |

### 3.2 缓解措施 (a)：调小批大小（`OTEL_BSP_MAX_EXPORT_BATCH_SIZE=5`）

对表 3.1 中全部触发丢批的组合重测：

| 插桩 | S (KiB) | N (次) | 缓解方式 | 单条插桩 span 均值 | 期望 span（进程内） | Collector 收到 span | Token 总和（Collector / 进程内 / 真值） | 应用侧导出错误 |
|---|---:|---:|---|---:|---:|---:|---|---|
| OpenInference | 100 | 40 | `BSP_BATCH=5` | 205,698 B | 40 | **40** (✅，8 批×5) | 83,080 / 83,080 / 83,080 | 无 |
| OpenInference | 250 | 10 | `BSP_BATCH=5` | 512,898 B | 10 | **10** (✅，2 批×5) | 20,770 / 20,770 / 20,770 | 无 |
| OpenInference | 250 | 20 | `BSP_BATCH=5` | 512,898 B | 20 | **20** (✅，4 批×5) | 41,540 / 41,540 / 41,540 | 无 |
| OpenInference | 250 | 40 | `BSP_BATCH=5` | 512,898 B | 40 | **40** (✅，8 批×5) | 83,080 / 83,080 / 83,080 | 无 |
| OpenLLMetry | 100 | 50 | `BSP_BATCH=5` | 102,714 B | 100 (50+50) | **100** (✅，20 批×5) | 207,700 / 207,700 / 103,850 | 无 |
| OpenLLMetry | 250 | 20 | `BSP_BATCH=5` | 256,314 B | 40 (20+20) | **40** (✅，8 批×5) | 83,080 / 83,080 / 41,540 | 无 |
| OpenLLMetry | 250 | 40 | `BSP_BATCH=5` | 256,314 B | 80 (40+40) | **80** (✅，16 批×5) | 166,160 / 166,160 / 83,080 | 无 |
| OpenLLMetry（对照） | 250 | 20 | `BSP_BATCH=5`（关 SDK 原生 span） | 256,314 B | 20 (20+0) | **20** (✅，4 批×5) | 41,540 / 41,540 / 41,540 | 无 |

### 3.3 缓解措施 (b)：关闭内容记录（沿用默认批大小 512）

- OpenInference：`OPENINFERENCE_HIDE_INPUTS=true` + `OPENINFERENCE_HIDE_OUTPUTS=true`
- OpenLLMetry：`TRACELOOP_TRACE_CONTENT=false`

| 插桩 | S (KiB) | N (次) | 缓解方式 | 单条插桩 span 均值 | 期望 span（进程内） | Collector 收到 span | Token 总和（Collector / 进程内 / 真值） | 应用侧导出错误 |
|---|---:|---:|---|---:|---:|---:|---|---|
| OpenInference | 100 | 40 | 关闭内容记录 | **140 B** | 40 | **40** (✅，单批 40) | 83,080 / 83,080 / 83,080 | 无 |
| OpenInference | 250 | 10 | 关闭内容记录 | **140 B** | 10 | **10** (✅，单批 10) | 20,770 / 20,770 / 20,770 | 无 |
| OpenInference | 250 | 20 | 关闭内容记录 | **140 B** | 20 | **20** (✅，单批 20) | 41,540 / 41,540 / 41,540 | 无 |
| OpenInference | 250 | 40 | 关闭内容记录 | **140 B** | 40 | **40** (✅，单批 40) | 83,080 / 83,080 / 83,080 | 无 |
| OpenLLMetry | 100 | 50 | 关闭内容记录 | **88 B** | 100 (50+50) | **100** (✅，单批 100) | 207,700 / 207,700 / 103,850 | 无 |
| OpenLLMetry | 250 | 20 | 关闭内容记录 | **88 B** | 40 (20+20) | **40** (✅，单批 40) | 83,080 / 83,080 / 41,540 | 无 |
| OpenLLMetry | 250 | 40 | 关闭内容记录 | **88 B** | 80 (40+40) | **80** (✅，单批 80) | 166,160 / 166,160 / 83,080 | 无 |

---

## 4. 应用侧报错原文摘录（实测）

OpenInference `S=250 KiB, N=10`（默认）：
```text
Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:34317, retrying in 0.82s. Error details: grpc: received message larger than max (5138433 vs. 4194304)
Failed to export traces to 127.0.0.1:34317, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (5138433 vs. 4194304)
```

OpenLLMetry `S=250 KiB, N=20`（默认）：
```text
Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:34317, retrying in 1.02s. Error details: grpc: received message larger than max (5153301 vs. 4194304)
Failed to export traces to 127.0.0.1:34317, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (5153301 vs. 4194304)
```

OpenLLMetry `S=250 KiB, N=20`（对照，`ANTHROPIC_OPEN_TELEMETRY=false`）：
```text
Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:34317, retrying in 0.99s. Error details: grpc: received message larger than max (5137842 vs. 4194304)
Failed to export traces to 127.0.0.1:34317, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (5137842 vs. 4194304)
```

OpenLLMetry `S=100 KiB, N=50`（默认）：
```text
Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:34317, retrying in 1.02s. Error details: grpc: received message larger than max (5202772 vs. 4194304)
Transient error StatusCode.RESOURCE_EXHAUSTED encountered while exporting traces to 127.0.0.1:34317, retrying in 3.65s. Error details: grpc: received message larger than max (5202772 vs. 4194304)
Failed to export traces to 127.0.0.1:34317, error code: StatusCode.RESOURCE_EXHAUSTED, error details: grpc: received message larger than max (5202772 vs. 4194304)
```

---

## 5. 结论（区分「实测」与「推测」）

1. **【实测】不需要任何"超大单条请求"，一批普通大小的 prompt 在默认 `BatchSpanProcessor` 下就会累计突破 Collector 4 MiB gRPC 上限并导致整批 100% 丢失。**
   - 当每次 prompt 仅为 **250 KiB**（占 4 MiB 上限的 6.1%，常见于多轮对话或 RAG 场景）：
     - **OpenInference** 仅 **10 次**调用在同一批内就达到 `5,138,433 B`（> `4,194,304 B`），整批 **0 / 10** 送达，20,770 tokens 全部丢失。
     - **OpenLLMetry** 在 **20 次**调用时达到 `5,153,301 B`（关闭 SDK 原生 span 对照为 `5,137,842 B`），整批 **0 / 40**（对照组 **0 / 20**）送达，token 归零。
   - 当每次 prompt 仅为 **100 KiB**（占 4 MiB 上限的 2.4%）：
     - **OpenInference** 在 **40 次**调用时达到 `8,264,883 B`，整批 **0 / 40** 送达。
     - **OpenLLMetry** 在 **40 次**调用时刚好位于上限以内（`80 / 80` 送达），到 **50 次**调用时达到 `5,202,772 B`，整批 **0 / 100** 送达（同批里原本只有 0.2 KB 的 50 条 SDK 原生 span 也被连带丢弃）。
2. **【实测】OpenInference 的双份存储使触发批超限的并发/批量阈值直接减半。**
   - 因 OpenInference 把 prompt 同时写入 `input.value` 与 `llm.input_messages.*`，单条 span 体积约为 OpenLLMetry 的 **2.0×**（`S=100 KiB`：`205.7 KB` vs `102.7 KB`；`S=250 KiB`：`512.9 KB` vs `256.3 KB`）。
   - 在完全相同的 `S=100 KiB, N=40` 与 `S=250 KiB, N=10` 组合下，OpenLLMetry 全部送达，而 OpenInference 已 100% 整批丢失。
3. **【实测】两种缓解措施在本实验矩阵中均将丢失率从 100% 降为 0%，但适用边界与代价不同。**
   - **缓解 (a) `OTEL_BSP_MAX_EXPORT_BATCH_SIZE=5`**：所有 8 组原失败组合均 100% 恢复送达，且完整保留了 prompt 内容与全部 token 统计；但它是把单批上限压缩到 5 条 span（本例最重单批约 `2.57 MB` < `4 MiB`），并非根除上限。
   - **缓解 (b) 关闭内容记录**（OpenInference `OPENINFERENCE_HIDE_INPUTS=true` + `OPENINFERENCE_HIDE_OUTPUTS=true`；OpenLLMetry `TRACELOOP_TRACE_CONTENT=false`）：单条 span 属性体积从 `103–513 KB` 骤降至 **`88–140 B`**（缩小 3 个数量级），即使维持默认 512 批大小也能一次性整批送达且保留完整 token 用量；代价是失去 prompt/completion 原文用于调试。
4. **【实测】Collector 侧静默 + 应用侧重试拖慢关闭。**
   - 所有 8 组丢批场景中，Collector 容器默认 `info` 日志里均出现 **0 行** error/warn 日志。
   - 应用侧 OTLP/gRPC exporter 仍将 `RESOURCE_EXHAUSTED` 当作瞬态错误重试退避，导致 `provider.shutdown()` 耗时从正常时的 `0.00–0.04 s` 拉长到 **`6.08–7.82 s`** 后放弃。
5. **【推测】单靠 `OTEL_BSP_MAX_EXPORT_BATCH_SIZE=5` 不能覆盖更大的普通 prompt，且会增加导出 RPC 次数；开启 gRPC 压缩（`OTEL_EXPORTER_OTLP_COMPRESSION=gzip`）对高冗余英文文本应能显著延迟触发点，但对低压缩率或更大批量仍受限于服务端解压后/接收消息上限。**
   - 按本次实测的单条 span 体积推算：OpenInference 下单次 prompt 若达到 ~410 KiB（单条 span ~820 KiB），即便批大小设为 5，单批仍约 `4.1 MiB` 贴近/超过默认 4 MiB 上限；OpenLLMetry 对应的单条阈值推算约为 ~820 KiB。以上阈值及压缩效果本次未实测，标注为推测。

---

## 6. 局限与说明

1. **调用节奏比真实 LLM 更快**：本地 `mock_anthropic.py` 响应耗时约 1–2 ms，40–50 次串行调用在 `0.01–0.08 s` 内全部结束，远小于 `BatchSpanProcessor` 默认的 `schedule_delay_millis=5000`（5 秒），因此所有 span 必然落入同一导出批次。真实生产中如果单进程 QPS 很低（例如每 5 秒仅 1–2 次调用），不会把 40 次攒在同一批；但在高并发服务、批处理任务或一个 agent 并发/快速连续发起多次工具调用的场景下，5 秒内结束 10–20 个带 100–250 KiB 上下文的 LLM span 是常见情况。
2. **默认未开启 OTLP 压缩**：本实验沿用 `opentelemetry-exporter-otlp-proto-grpc` `1.45.2` 默认值（`compression=0`，不压缩）。若用户显式开启 `OTEL_EXPORTER_OTLP_COMPRESSION=gzip`，需要另行在真实非重复语料上实测（重复模板文本会被 gzip 过度压缩而失真）。
3. **未涵盖 `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT` 与更高 `S` 的组合**：`OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000` 只限制单个属性值长度，不限制单批总字节数；推算（未实测）若 50 条被截断到 100 KB 的 span 落入同一批，合计仍可达 ~5–10 MB > 4 MiB。
4. **`debug` exporter 日志采样差异（实测注记）**：在 `ollm-s100-n50-bsp5`（20 批 × 5 = 100 spans）与 `ollm-s250-n40-bsp5`（16 批 × 5 = 80 spans）两组中，`file` exporter 确认收到全部 100 / 80 条 span 与全部 token，但 `debug` exporter 日志仅打印了前 10 批（50 spans）。原因是 16–20 个 batch 在 `< 0.1 s` 内集中到达，触发了 Collector 内部日志器（zap）的每秒采样上限（推测，未单独改 `service.telemetry.logs.sampling` 复测）。因此计数均以 `file` exporter 为准。
5. **仅测 Anthropic Python SDK + gRPC**：未在本次实验里测试 OpenAI / Gemini 插桩或 OTLP/HTTP（默认 20 MiB 上限下同理会在更高批量时触发，属推测）。

---

## 7. 复现方式

```bash
cd .
python3 followup_nicolas/batch_test.py
```

脚本会自动启动本地 `mock_anthropic`、逐组拉起并销毁 `nicolas-collector`（端口 `127.0.0.1:34317`，不触碰宿主机其他端口与容器），并将全部原始结果保存至 `followup_nicolas/raw_results_b.json`。
