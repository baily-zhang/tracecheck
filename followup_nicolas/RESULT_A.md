> 注：这是 agy 的原始实验报告。devin 审核后更正了其中几处推测（见 `REVIEW.md`），最终结论以仓库 README 的「补充：批量累积超限与截断后的 JSON」一节为准。

# 任务 A 实验结果：OTel 属性截断（`OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT`）后 JSON 还能不能解析

## 1. 实验设计、环境与版本（实测）

- **实验脚本**：`followup_nicolas/truncation_test.py`（原始抓取数据见 `followup_nicolas/raw_results_a.json`）
- **Mock API**：本地 `mock_anthropic.py`（场景 `cache_read`，真值：`input_tokens=41`、`cache_creation_input_tokens=13`、`cache_read_input_tokens=1900`，合计输入 `1954`、`output_tokens=123`，回复正文 `"mock reply"`）
- **单次请求载荷**（对齐 `run_case.py` 的 `PAYLOAD_CASES` / `payload/text_2m` 大调用）：
  - `model="claude-sonnet-4-5"`, `max_tokens=200`
  - `system`：`[{"type": "text", "text": "You are a helpful assistant. " * 300, "cache_control": {"type": "ephemeral"}}]`（纯文本 **8,700 字符**）
  - `messages`：`[{"role": "user", "content": "lorem ipsum " * (2_000_000 // 12)}]`（纯文本 **1,999,992 字符**，约 2 MB）
- **环境变量对照**：每组 `(插桩, 限制)` 在独立子进程中运行，使用 `InMemorySpanExporter` 捕获全部 span，并核对 `TracerProvider._span_limits.max_attribute_length` 确认生效：
  1. `unset`（不设 `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT`，SDK `max_attribute_length = None`）
  2. `100000`（SDK `max_attribute_length = 100000`）
  3. `4096`（SDK `max_attribute_length = 4096`）
- **实测包版本**：
  - **OpenLLMetry**：`opentelemetry-instrumentation-anthropic 0.63.1` + `anthropic 2.15.0` + `opentelemetry-sdk 1.45.2`
  - **OpenInference**：`openinference-instrumentation-anthropic 3.3.9` + `anthropic 2.15.0` + `opentelemetry-sdk 1.45.2`
  - **OpenLIT（最新 SDK 虚拟环境）**：**已跳过**。任务指定的虚拟环境路径 `<openlit-venv>/bin/python` 在本机不存在（`No such file or directory`）。
  - **OpenLIT（补充实测：默认锁定 SDK 环境）**：`openlit 1.45.0` + `anthropic 0.125.0`（其依赖锁定 `anthropic<1.0.0`）+ `opentelemetry-sdk 1.45.2`（`openlit.init(disable_metrics=True, disable_events=True, disable_batch=True)`）。

---

## 2. 实测结果总表（插桩 × 限制 × 属性）

> 说明：
> - 仅对在 `unset`（未截断）状态下本身为有效 JSON 对象/数组（`dict`/`list`）的属性执行 `json.loads()` 检查；原本为纯文本的属性标注「非 JSON（纯文本）」。
> - 长度单位为 Python `len(str)`（本例载荷为纯 ASCII，字符数等于 UTF-8 字节数）。
> - OpenLLMetry 进程中还会产生 Anthropic SDK 2.15.0 自带的第二个 span（scope `com.anthropic.sdk.python`，span 名 `anthropic.messages.create`），该 span **不记录任何内容属性**（19 个属性总计 164 字符），在三种限制下完全不受影响；OpenLIT 进程中附带的 `opentelemetry.instrumentation.httpx` `POST` span 同理不含内容属性。下表聚焦各插桩实际承载内容的主 span。

### 2.1 OpenLLMetry（scope `opentelemetry.instrumentation.anthropic`，span `anthropic.chat`）

| 限制 (`OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT`) | 属性 | 原长度 | 截断后长度 | 是否被截断 | 是否有效 JSON (`json.loads`) | `json.loads` 报错摘要 |
|---|---|---:|---:|---|---|---|
| `unset` | `gen_ai.input.messages` | 2,000,054 | 2,000,054 | 否 | ✅ 有效 (`list`) | — |
| `unset` | `gen_ai.system_instructions` | 8,733 | 8,733 | 否 | ✅ 有效 (`list`) | — |
| `unset` | `gen_ai.output.messages` | 102 | 102 | 否 | ✅ 有效 (`list`) | — |
| `100000` | `gen_ai.input.messages` | 2,000,054 | **100,000** | **是** | ❌ **无效** | `JSONDecodeError: Unterminated string starting at: line 1 column 57 (char 56)` |
| `100000` | `gen_ai.system_instructions` | 8,733 | 8,733 | 否 | ✅ 有效 (`list`) | — |
| `100000` | `gen_ai.output.messages` | 102 | 102 | 否 | ✅ 有效 (`list`) | — |
| `4096` | `gen_ai.input.messages` | 2,000,054 | **4,096** | **是** | ❌ **无效** | `JSONDecodeError: Unterminated string starting at: line 1 column 57 (char 56)` |
| `4096` | `gen_ai.system_instructions` | 8,733 | **4,096** | **是** | ❌ **无效** | `JSONDecodeError: Unterminated string starting at: line 1 column 30 (char 29)` |
| `4096` | `gen_ai.output.messages` | 102 | 102 | 否 | ✅ 有效 (`list`) | — |

### 2.2 OpenInference（scope `openinference.instrumentation.anthropic`，span `messages.create`）

| 限制 (`OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT`) | 属性 | 原长度 | 截断后长度 | 是否被截断 | 是否有效 JSON (`json.loads`) | 备注 / 报错摘要 |
|---|---|---:|---:|---|---|---|
| `unset` | `input.value` | 2,008,928 | 2,008,928 | 否 | ✅ 有效 (`dict`) | `input.mime_type = "application/json"` |
| `unset` | `output.value` | 490 | 490 | 否 | ✅ 有效 (`dict`) | `output.mime_type = "application/json"` |
| `unset` | `llm.invocation_parameters` | 19 | 19 | 否 | ✅ 有效 (`dict`) | `{"max_tokens": 200}` |
| `unset` | `llm.input_messages.0.message.contents.0.message_content.text` | 8,700 | 8,700 | 否 | —（非 JSON，纯文本） | system 提示词 |
| `unset` | `llm.input_messages.1.message.content` | 1,999,992 | 1,999,992 | 否 | —（非 JSON，纯文本） | user 消息 |
| `unset` | `llm.output_messages.0.message.contents.0.message_content.text` | 10 | 10 | 否 | —（非 JSON，纯文本） | `"mock reply"` |
| `100000` | `input.value` | 2,008,928 | **100,000** | **是** | ❌ **无效** | `JSONDecodeError: Unterminated string ... (char 8873)`；`input.mime_type` 仍为 `"application/json"` |
| `100000` | `output.value` | 490 | 490 | 否 | ✅ 有效 (`dict`) | 未超限 |
| `100000` | `llm.invocation_parameters` | 19 | 19 | 否 | ✅ 有效 (`dict`) | 未超限 |
| `100000` | `llm.input_messages.0.message.contents.0.message_content.text` | 8,700 | 8,700 | 否 | —（非 JSON，纯文本） | 未超限，完整保留 |
| `100000` | `llm.input_messages.1.message.content` | 1,999,992 | **100,000** | **是** | —（非 JSON，纯文本） | 仅截去尾部纯文本，不破坏结构字段 |
| `100000` | `llm.output_messages.0.message.contents.0.message_content.text` | 10 | 10 | 否 | —（非 JSON，纯文本） | 未超限 |
| `4096` | `input.value` | 2,008,928 | **4,096** | **是** | ❌ **无效** | `JSONDecodeError: Unterminated string ... (char 86)`；**截在 `system` 字段内，`messages`（全部用户输入）彻底丢失**；`input.mime_type` 仍为 `"application/json"` |
| `4096` | `output.value` | 490 | 490 | 否 | ✅ 有效 (`dict`) | 未超限 |
| `4096` | `llm.invocation_parameters` | 19 | 19 | 否 | ✅ 有效 (`dict`) | 未超限 |
| `4096` | `llm.input_messages.0.message.contents.0.message_content.text` | 8,700 | **4,096** | **是** | —（非 JSON，纯文本） | 仅截去尾部纯文本 |
| `4096` | `llm.input_messages.1.message.content` | 1,999,992 | **4,096** | **是** | —（非 JSON，纯文本） | 独立属性，**仍保留 user 消息前 4,096 字符** |
| `4096` | `llm.output_messages.0.message.contents.0.message_content.text` | 10 | 10 | 否 | —（非 JSON，纯文本） | 未超限 |

（注：OpenInference 同 span 上其余短结构字段，如 `llm.input_messages.{0,1}.message.role`、`llm.output_messages.0.message.role`、各 `*.message_content.type`，长度 4–9 字符，三种限制下均未截断。）

### 2.3 OpenLIT（补充实测：默认锁定 SDK `anthropic 0.125.0`，scope `openlit.instrumentation.anthropic`，span `chat claude-sonnet-4-5`）

> 预设的最新 SDK 虚拟环境（`olit-latest`）在本机不存在，已跳过。以下为 `uv run --with openlit` 默认环境（`openlit 1.45.0` + `anthropic 0.125.0` + `opentelemetry-sdk 1.45.2`）的补充实测结果。

| 限制 (`OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT`) | 属性 | 原长度 | 截断后长度 | 是否被截断 | 是否有效 JSON (`json.loads`) | 备注 / 报错摘要 |
|---|---|---:|---:|---|---|---|
| `unset` | `gen_ai.input.messages` | 2,008,886 | 2,008,886 | 否 | ✅ 有效 (`list`) | 内含 `system` + `user` 两条消息 |
| `unset` | `gen_ai.system_instructions` | 8,801 | 8,801 | 否 | ✅ 有效 (`list`) | 单独再存一份 `system` |
| `unset` | `gen_ai.output.messages` | 102 | 102 | 否 | ✅ 有效 (`list`) | — |
| `100000` | `gen_ai.input.messages` | 2,008,886 | **100,000** | **是** | ❌ **无效** | `JSONDecodeError: Unterminated string ... (char 8888)` |
| `100000` | `gen_ai.system_instructions` | 8,801 | 8,801 | 否 | ✅ 有效 (`list`) | 未超限 |
| `100000` | `gen_ai.output.messages` | 102 | 102 | 否 | ✅ 有效 (`list`) | 未超限 |
| `4096` | `gen_ai.input.messages` | 2,008,886 | **4,096** | **是** | ❌ **无效** | `JSONDecodeError: Unterminated string ... (char 84)`；**截在 `system` 消息内，`user` 消息彻底丢失** |
| `4096` | `gen_ai.system_instructions` | 8,801 | **4,096** | **是** | ❌ **无效** | `JSONDecodeError: Unterminated string ... (char 55)` |
| `4096` | `gen_ai.output.messages` | 102 | 102 | 否 | ✅ 有效 (`list`) | 未超限 |

---

## 3. Token 数属性留存检查（实测）

所有插桩在 `unset`、`100000`、`4096` 三种限制下，**全部 token 属性 100% 完整保留、数值分毫不差**：

| 插桩 / Scope | `unset` | `100000` | `4096` | 是否完整保留 |
|---|---|---|---|---|
| OpenLLMetry (`opentelemetry.instrumentation.anthropic`) | `input=1954, output=123, total=2077, cache_read=1900, cache_creation=13, max_tokens=200` | 完全一致 | 完全一致 | ✅ 全部保留 |
| OpenLLMetry 同进程 SDK 原生 (`com.anthropic.sdk.python`) | `input=1954, output=123, cache_read=1900, cache_write=13, max_tokens=200` | 完全一致 | 完全一致 | ✅ 全部保留 |
| OpenInference (`openinference.instrumentation.anthropic`) | `prompt=1954, completion=123, total=2077, cache_read=1900, cache_write=13` | 完全一致 | 完全一致 | ✅ 全部保留 |
| OpenLIT 默认环境 (`openlit.instrumentation.anthropic`) | `input=41*, output=123, client.token.usage=164, cache_read=1900, cache_creation=13, max_tokens=200` | 完全一致 | 完全一致 | ✅ 全部保留（`*`OpenLIT 自身已知不含缓存，与截断无关） |

---

## 4. 结论（区分「实测」与「推测」）

### 实测结论

1. **OTel 的 `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT` 会直接截坏所有超限的 JSON 属性，截断后全部无法通过 `json.loads()`。**
   - `opentelemetry-sdk 1.45.2` 对超长字符串属性执行的是机械前缀切片（`str[:limit]`），不理解 JSON 语法，也不补闭合引号/括号。
   - 只要 JSON 字符串超过上限——无论是 `100000` 下的 `gen_ai.input.messages` / `input.value`，还是 `4096` 下的 `gen_ai.system_instructions`——`json.loads()` 一律抛 `JSONDecodeError: Unterminated string`。
2. **因此，`OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000` 确实能保住 span 送达和 token/成本计量，但代价是破坏了超限 JSON 属性的结构化可读性。**
   - 所有独立整型 token 属性（`gen_ai.usage.*` / `llm.token_count.*`）完全不受影响，100% 原样保留。
   - 但依赖 `json.loads()` 解析 `gen_ai.input.messages`、`gen_ai.system_instructions` 或 `input.value` 的下游消费者，将无法把截断后的字符串当 JSON 解析。
3. **「单 JSON 打包」与「拆平纯文本属性」在被截断时的退化表现存在实质差异：**
   - **单 JSON 打包**（OpenLLMetry 的 `gen_ai.input.messages` / `gen_ai.system_instructions`、OpenLIT 的同名字段、OpenInference 的 `input.value`）：一旦超限，整条 JSON 失效；而且如果一个 JSON 里顺序塞了多段内容（例如 OpenInference 的 `input.value` 和 OpenLIT 的 `gen_ai.input.messages` 都把 8.7 KB 的 `system` 放在 `user` 前面），在 `limit=4096` 下连 `system` 都没写完，**排在后面的 `user` 消息会整条消失**。
   - **拆平纯文本属性**（OpenInference 的 `llm.input_messages.<idx>.message.content` / `*.message_content.text`）：截断只切掉各自超长字段的尾部文本，不会破坏 JSON 语法，也不会连累同 span 里的其他消息（在 `limit=4096` 下，system 与 user 各自都保留了前 4,096 字符及各自的 `role`）。
   - 同时观察到 OpenInference 在 `input.value` 被截坏后，伴随属性 `input.mime_type` 仍保持 `"application/json"`，出现声明类型与实际内容不一致。

### 推测（未在本次实验中实测）

1. **后端 UI / 摄取层如何处理被截坏的 JSON 属性（推测，未实测）**：本实验只停留在 `InMemorySpanExporter` 层，没有把被截断的 span 发送给 Phoenix、Langfuse、Grafana 或其他 OTel 后端。如果后端严格按 JSON 解析 `gen_ai.input.messages` / `input.value`（且没有回退到原始字符串展示，也没有回退读取 OpenInference 的 `llm.input_messages.*`），则该次调用在 UI 里可能显示为空、报错或只剩原始截断文本；而计费与 token 汇总因读取独立整型属性，预期不受影响。
2. **长模型输出（`gen_ai.output.messages` / `output.value`）与 `llm.invocation_parameters`（推测，未实测）**：本例 mock 回复仅 `"mock reply"`，长度 102 / 490 字符，未触发截断。按 OTel SDK 对所有字符串属性统一应用 `max_attribute_length` 的机制，若长回答或大 tool call 输出使 `gen_ai.output.messages` / `output.value` 超过上限，同样会被截成非法 JSON。
3. **OpenLIT 配最新 `anthropic 2.15.0` 的表现（推测，未实测）**：截断由 `opentelemetry-sdk`（1.45.2）执行，与 `anthropic` SDK 版本无关；若在最新 SDK 环境中运行 OpenLIT，其 `openlit.instrumentation.anthropic` span 的截断结果预期与默认环境一致（仅会额外多出一条不含内容的 `com.anthropic.sdk.python` 原生 span，同 README #17）。

---

## 5. 局限

1. **未包含 OpenLIT 最新 SDK 虚拟环境**：任务指定的 `<openlit-venv>/bin/python` 不存在，仅补充测试了 OpenLIT 默认依赖环境（`anthropic 0.125.0`）。
2. **仅测了 `InMemorySpanExporter`，未测真实后端摄取/展示**：验证了 `json.loads()` 是否失败，未验证具体后端（Phoenix / Langfuse / 等）对残缺 JSON 的容错或降级策略。
3. **仅测了单轮长用户输入 + 短 mock 回复 + 纯 ASCII 文本**：
   - 未触发 `gen_ai.output.messages`、`output.value`、`llm.invocation_parameters` 的截断。
   - 未测多轮对话（例如 20 轮历史消息打包在 `gen_ai.input.messages` 中时，截断会直接切掉后半段对话与最新一轮问题）。
   - 未测中文 / Emoji 等多字节 UTF-8 字符（Python SDK 按 Unicode 字符数切片，UTF-8 字节长度可能大于字符限制）。
4. **仅测了 Anthropic Python SDK 的 3 家插桩**：未测 OpenAI / Gemini 插桩，也未测开启 OTel Events/Logs 承载 prompt 的模式（本实验与 `run_case.py` 一致，聚焦 span attributes，且 OpenLIT 传入 `disable_events=True`）。

---

## 6. 复现方式

```bash
cd .
python3 followup_nicolas/truncation_test.py
```

脚本会启动本地 `mock_anthropic`、在隔离的 `uv` 临时环境中依次执行全部插桩 × 限制组合，将完整结构化结果写入 `followup_nicolas/raw_results_a.json` 并在终端打印核对汇总。如需指定已准备好的 OpenLIT 最新 SDK 环境，可传 `TRACECHECK_OPENLIT_PYTHON=/path/to/python`。
