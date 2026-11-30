# 审核意见：followup_nicolas 实验 A / B

审核日期 2026-11-30。复现时没有修改 `followup_nicolas/` 里的任何已有文件：A 直接调用 `truncation_test.invoke_worker`，B 直接调用 `batch_test.run_scenario`（把容器名改成 `nicolas-review`、端口改成 `35317`），都没有走会覆盖 `raw_results_*.json` 的 `main()`。复现驱动和输出放在 `/tmp/nicolas_review/`（`rerun_a.py`、`rerun_b.py`、`size_worker.py`、`size_driver.py`、`rerun_*.json`）。容器已执行 `docker rm -f nicolas-review`，`docker ps -a` 为空。

---

## 实验 A：截断后 JSON 是否还能解析

VERDICT: FIX

数据可靠，可以完整复现。需要改的是一处越界结论和几处适用范围的写法。

### 复现结果（4 个场景，和 RESULT_A 逐字一致）

| 场景 | 属性 | 复现结果 | RESULT_A |
|---|---|---|---|
| OpenLLMetry @100000 | `gen_ai.input.messages` | 100,000，`Unterminated string … (char 56)` | 一致 |
| OpenLLMetry @100000 | `gen_ai.system_instructions` | 8,733，有效 JSON | 一致 |
| OpenInference @4096 | `input.value` | 4,096，`(char 86)`，结尾仍在 system 文本里 | 一致 |
| OpenInference @4096 | `llm.input_messages.1.message.content` | 4,096（纯文本，保留 user 前 4,096 字符） | 一致 |
| OpenInference @100000 | `input.value` | 100,000，`(char 8873)` | 一致 |
| OpenLIT 默认环境 @4096 | `gen_ai.input.messages` / `system_instructions` | 4,096 `(char 84)` / 4,096 `(char 55)` | 一致 |
| 以上全部 | token 属性 | 与真值一致（OpenLIT 的 input=41 是已知的 #18，与截断无关） | 一致 |

我还核实了 `openlit 1.45.0` 的依赖声明是 `anthropic (>=0.42.0,<1.0.0)`，所以"默认环境只能装到 anthropic 0.125.0"这个说法成立。

### 方法

- 测对了对象：就是 OTel SDK 的 `max_attribute_length` 对 span 属性做了什么。每个限制单独起一个子进程，并读回 `_span_limits.max_attribute_length` 确认生效，这一点做得好。
- `json.loads` 只对原本就是 JSON 对象或数组的属性做，口径正确。

### 问题与修改建议

1. **结论 2 越界（必须改）**：「`OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000` 确实能保住 span 送达」这句没有在 A 里测过。A 只用了 InMemorySpanExporter，没有任何导出。而且这句话**在一般情况下不成立**，我在 B 的环境里实测了反例：OpenInference、100 KiB prompt × 40 次、`OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000`，Collector 收到 **0 / 40**，应用侧仍然是 `RESOURCE_EXHAUSTED`。原因是这个限制只管单个属性：OpenInference 每个 span 有两个 10 万字符的属性，单 span 实测 201,899 B（OTLP 编码后），40 个 span 约 8 MB。
   建议改成：「在**单个超大 span** 的场景下（README #10），100000 能让 span 送达，token 不受影响（引用 README，不是本实验测的）；它不限制 span 总大小，也不限制一批的总大小，挡不住 B 那种累积超限。」
2. **结论 1 可以写得更强，但范围要写清楚**：一个紧凑 JSON 对象或数组的任何真前缀都缺少结尾的 `}` / `]`，所以截断后无法解析是**必然的**，不只是"本次观察到"。建议这样写，同时注明范围：只测了 `opentelemetry-sdk` Python 1.45.2 和这 3 家 Anthropic 插桩，其他语言的 SDK 没测。
3. **「排在后面的 user 消息整条消失」只对本例成立**：这是因为 8.7 KB 的 system 排在前面，又大于 4096。要写成"截断点之后的内容全部丢失，丢哪部分取决于 JSON 里的字段顺序"。更值得指出的是多轮对话：最新一轮的问题排在数组**最后**，最先被截掉。这一点现在只写在局限里，建议在结论里点明，并标「推测，未测」。
4. **"代价"的严重程度没有实测支撑**：后端（Phoenix 按 `input.mime_type=application/json` 渲染 `input.value`，Langfuse 读 `gen_ai.input.messages`）实际怎么显示截坏的 JSON 没测。仓库里已经有 `backend_phoenix.py` / `backend_langfuse.py`，建议补一个场景：把 @100000 的 span 发到这两家后端，截图或记录 UI 和 API 返回什么。补之前不要写"下游无法使用"，只写"`json.loads` 失败"。
5. **字符和字节**：限制按 Unicode 字符计数。本例是纯 ASCII，所以字符数等于字节数。中文最多 3 倍、emoji 4 倍字节，这会让"100000 ≈ 100 KB"的直觉偏小。局限里提到了，建议在结论 2 旁边也加一句。
6. **脚本可移植性（小问题）**：`DEFAULT_OPENLIT_LATEST_PYTHON` 硬编码了一个别的会话的临时路径，建议删掉，只保留环境变量方式。另外 `OpenLIT（最新 SDK 虚拟环境）` 这一行在结果里可以删掉，或者直接写"受 `anthropic<1.0.0` 依赖约束，装不了"。

---

## 实验 B：一批普通 prompt 累积超过 Collector 4 MiB 上限

VERDICT: FIX

核心现象成立，可以复现，方法也测到了要测的东西。需要修正一处推测（方向写反了）和几处措辞，再把两个关键反例补成实测。

### 方法检查

- **同一批里的 span 确实在同一个导出请求里**：
  - 失败场景里，Collector 报出的字节数约等于 N × 单 span 大小，比如 OI 250 KiB × 10 是 5,138,433 B，而进程内属性值合计 5,128,970 B。
  - 我用 `encode_spans()` 把同样 10 个 span 编成一个请求，实测 **5,138,424 B**，和本次 Collector 报的数字**完全相同**。
  - 成功场景里 debug exporter 只打印一批（例如 `[80]`）。
  - 结论：确实是单个请求。
- **没有混入单个超大 span**：最大单 span 是 OI 250 KiB，OTLP 编码后 514,096 B，只有上限的 12%。system 提示词是短文本。✅
- **"普通大小"的说法偏宽**：100 / 250 KiB 约等于 2.5 万 / 6.4 万 token，属于长上下文、agent、RAG，不是普通聊天。我补测了 **20 KiB（约 5k token）**：OI × 120 次是 **0 / 120**（5,133,354 B）；OLLM × 120 次（240 span，约 2.5 MB）是 240 / 240。所以累积超限不需要长上下文，但需要每 5 秒的窗口里有足够多的调用。
- **调用节奏**：mock 的 N 次串行调用在 0.02–0.08 s 内跑完，然后由 `provider.shutdown()` 一次性冲刷。所以这里测的是"N 个 span 落在同一个 BSP 窗口里会怎样"，没有测"真实流量会不会攒出这样一批"。

### 复现结果

| 场景 | 复现：Collector 收到 / 期望 | 复现：报错字节 | RESULT_B |
|---|---|---|---|
| OI 250 KiB × 10，默认 | 0 / 10 | 5,138,424 | 0 / 10，5,138,433 ✅ |
| OLLM 100 KiB × 40，默认（边界） | 80 / 80，批次 `[80]` | — | 80 / 80 ✅ |
| OLLM 100 KiB × 50，默认 | 0 / 100 | 5,202,674 | 0 / 100，5,202,772 ✅ |
| OI 250 KiB × 10，`BSP_BATCH=5` | 10 / 10，批次 `[5, 5]` | — | 10 / 10 ✅ |
| Collector 日志里的 error/warn（以上失败场景） | 0 行 | | 0 行 ✅ |
| shutdown 耗时（失败场景） | 6.37 s、7.76 s | | 6.08–7.82 s ✅ |

字节数有几十字节的抖动（时间戳、ID 的 varint 长度不同），不影响结论。

**新增反例（RESULT_B 里没测或只是推测）：**

| 场景 | 结果 | 含义 |
|---|---|---|
| OI 100 KiB × 40 + `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000` | **0 / 40**，`RESOURCE_EXHAUSTED` | 局限 3 的推测得到证实；README #10 的"修法"挡不住累积超限 |
| OI 250 KiB × 10 + `OTEL_EXPORTER_OTLP_COMPRESSION=gzip` | **0 / 10**，`received message after decompression larger than max 4194304` | **结论 5 的 gzip 推测是错的**：Collector 按解压后的大小检查，gzip 一点也推迟不了触发点 |
| OI 20 KiB × 120，默认 | **0 / 120**（5,133,354 B） | 约 5k token 的 prompt 也会触发 |
| OLLM 20 KiB × 120，默认 | 240 / 240 | 对照组 |

### 问题与修改建议

1. **结论 5 的 gzip 推测要改（必须改）**：「开启 gzip 对高冗余英文文本应能显著延迟触发点」和实测相反。改成实测结论：「OTLP/gRPC 开 gzip 后，Collector（grpc-go）对**解压后**的消息执行同一个 4 MiB 上限，触发点不变（实测 0 / 10）。」局限 2 里"需要另行在真实语料上实测压缩"的说法也一并删掉，因为语料的压缩率与此无关。
2. **把 `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000` 的反例写进结论（必须改）**：局限 3 现在是"推算（未实测）"，应改成实测（0 / 40），并明确指出它和 README #10 的修法建议冲突：截断只能防单个超大 span，防不了累积。建议 README #10 / #21 在对外发布前一起更新。
3. **结论 1 缺少触发条件（必须改）**：「一批普通大小 prompt 在默认 BSP 下就会累计突破」必须加上前提：**同一个进程里，在一个 BSP 调度窗口（默认 5 s，或者攒满 512 个 span 之前）内结束的 span 合计超过约 4 MiB**。这个条件现在只写在局限 1 里，正文的结论读起来像是无条件成立。建议补一条推算（标明是推算）：持续流量下，每个进程每 5 s 产生的 span 超过 4 MiB，也就是约 0.8 MiB/s 时，**每一批都会被拒**。按这个算，OI 250 KiB 约 1.6 次/s/进程，OLLM 250 KiB 约 3.2 次/s/进程。
4. **"普通大小"的措辞**：建议写成"中长上下文（约 2.5 万–6.4 万 token）"，再加上 20 KiB 的反例（这次我补测的）。同时给出公式：N* ≈ 4,194,304 / 单 span 的 OTLP 编码字节数，比如 OI 约 2 × prompt + 0.6–1 KB。这比"普通"这个定性说法更有说服力。
5. **"单条 span 均值"和"88–140 B"的口径有误（必须改）**：脚本里的 `attr_bytes` 只是属性**值**的 `str` 长度之和，不含 key、trace/span ID、时间戳和 resource，并不是 span 的大小。实测 OTLP 编码大小：
   - OI 隐藏内容：单 span 请求 924 B，10 个 span 一起是 6,729 B，约 650 B/span
   - OLLM `TRACE_CONTENT=false`：828 B
   - Anthropic SDK 原生 span：1,033 B

   所以「缩小 3 个数量级」对 OI 250 KiB 基本成立（512.9 KB → 约 0.65 KB，约 790×），对 OLLM 100 KiB 只有约 2 个数量级（102.7 KB → 约 0.6–0.8 KB，约 130–170×）。建议把表头改成"属性值字节（不含 key 等开销）"，另加一列 OTLP 编码大小，结论改成"缩小 2–3 个数量级"。
6. **「双份存储使阈值直接减半」写法过强**：实测网格比较粗，OI 100 KiB 在 20 次通过、40 次失败；OLLM 在 40 次通过、50 次失败。"减半"是按字节算出来的，不是测出来的阈值。建议改成「单 span 约 2×，按字节推算阈值约减半（OI 约 20 次，OLLM 约 40 次），实测网格与此一致」。另外 OLLM 100 KiB × 40 只比上限少约 30 KB（约 0.8%），多一个属性就会翻转，应该注明这是边界点。
7. **结论 5 的阈值推算有误**：OLLM 每次调用产生 2 个 span（其中一个是不到 1 KB 的 SDK 原生 span），批大小为 5 时一批里只有 2–3 个大 span，所以「OLLM 单条阈值约 820 KiB」偏低（关闭 SDK 原生 span 时才成立）。另外 5 × 820 KiB = 4,100 KiB ≈ 4.0 MiB，不是 4.1 MiB。
8. **漏了最直接的修法**：缓解措施只比较了调小批大小和关闭内容记录，没有把调大 Collector 的 `max_recv_msg_size_mib`（README #21 已经验证 64 可以通过）放进来，也没有指出 OTel Python 的 BSP 只按 span **个数**分批、没有按字节分批的参数。我核实过 1.45.2 的 `_batch_processor` 只有 `max_queue_size` / `schedule_delay` / `max_export_batch_size` / `export_timeout` 这几个参数。所以调小批大小只是把问题推迟到更大的 prompt，并不能根治。建议在结论 3 里说明。
9. **raw 和文字不一致（小问题）**：`raw_results_b.json` 里 `bsp_config` 的 4 项全是 `None`，因为 1.45.2 把这些参数放在 `bsp._batch_processor` 下面。RESULT 第 2 节标成"实测"的默认值 512 / 5000 / 2048 本身是对的（我单独核实过），但 raw 里没有证据。建议修脚本，或者把这一句改成"SDK 默认值，已另行核实"。
10. **重试次数不固定**：OI 250 × 10 这次复现重试了 2 次，RESULT 的节选里是 1 次。"拖慢关闭"的说法没问题，但建议注明：导出在 BSP 后台线程里进行，**LLM 调用本身不会变慢**（`calls_elapsed` 一直是 0.02–0.08 s）。这和 README #10 里 Simple 处理器"多等 7 秒"不一样，读者容易混淆。
11. **局限可以补两条**：
    - OTLP/HTTP（默认 20 MiB）一次都没跑过。OI 250 KiB 只需要约 41 个 span 就能超过，成本很低，建议补一个场景，把 README #21 里的推测变成实测。
    - Collector 静默只看了日志，没看内部指标（例如 `otelcol_receiver_refused_spans`）。在 gRPC 层就被拒的请求很可能也不计入这个指标，但没测，不要写成"运维完全无法发现"。
12. **脚本小问题**：容器名和端口硬编码成 `nicolas-collector` / 34317，建议改成参数或环境变量。debug exporter 只打印前 10 批的原因（Collector 自身日志默认每秒最多记 10 条，超出部分采样丢弃）目前标为推测，这一点是对的。

---

## 最终可以对外说的结论

**English**
- A: OTel's `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT` does a plain prefix cut, so any JSON-encoded content attribute that exceeds the limit (OpenLLMetry/OpenLIT `gen_ai.input.messages`, OpenInference `input.value`) always becomes unparseable JSON. Everything after the cut point is lost. Token counts are unaffected. Tested with the Python SDK 1.45.2; backend rendering was not tested.
- B: With default BatchSpanProcessor + OTLP/gRPC, mid-sized prompts (20–250 KiB) finishing within one 5 s batch window add up past the Collector's 4 MiB default, and the whole batch is silently dropped (e.g. 10 × 250 KiB with OpenInference: 0/10 delivered). The Collector logs nothing.
- Neither the 100k attribute limit nor gzip prevents this (measured: 0/40 and 0/10; gzip is checked after decompression). A smaller `OTEL_BSP_MAX_EXPORT_BATCH_SIZE` or disabling content capture does (measured). Raising `max_recv_msg_size_mib` was verified only for the single-large-span case (README #21).

**中文**
- A：`OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT` 是直接按前缀切掉，超过上限的 JSON 内容属性（OpenLLMetry/OpenLIT 的 `gen_ai.input.messages`、OpenInference 的 `input.value`）截断后必然无法解析，截断点之后的内容全部丢失；token 数不受影响。只测了 Python SDK 1.45.2，后端怎么显示没测。
- B：默认 BatchSpanProcessor + OTLP/gRPC 下，在同一个 5 秒窗口内结束的多个中等 prompt（20–250 KiB）累计超过 Collector 默认的 4 MiB，整批会被静默丢弃（例如 OpenInference 下 10 × 250 KiB：0/10 送达），Collector 日志里没有任何记录。
- 属性截断到 100000 和开 gzip 都挡不住（实测 0/40、0/10，gzip 按解压后的大小检查）；调小 `OTEL_BSP_MAX_EXPORT_BATCH_SIZE` 或关闭内容记录可以解决（实测）；调大 `max_recv_msg_size_mib` 只在单个超大 span 场景验证过（README #21）。
