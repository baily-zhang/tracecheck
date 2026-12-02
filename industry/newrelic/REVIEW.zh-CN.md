[English](REVIEW.md) | 中文

# New Relic Cloud RESULT.md 交叉验证（独立复核）

审核日期：2026-12-01。规则：`industry/PROTOCOL.md` + `industry/CLOUD_PROTOCOL.md`。

**结论**：7 条 Finding 的核心数字都能复现。我用新的 service name / appName 复跑了 **3 组共 10 个场景/探针**，从 NerdGraph NRQL 读回的 token 字段、事件数、截断边界和 HTTP 状态码，和 RESULT.md 说的一致，没有一条核心结论被推翻。
需要改的是证据和记账层面：流量字节数算错了、两个 raw JSON 找不到能生成它们的脚本、§1 关于成本列的说法和表格对不上、"exact 1 MB" 说过头了，另外 tiktoken 那句没有证据。具体见文末 VERDICT。

RESULT.md、原 agent 的脚本和 raw JSON 我都没有动。新建的文件只有：本文件、`review_otlp.py`、`review_aim.py`、`review_limits.py`，以及它们的输出 `review_raw_otlp.json`、`review_raw_aim.json`、`review_raw_limits.json`。

---

## 1. 我怎么复核的

- **新 run id**：`rv1201182932`（OTLP 和 APM agent），`rv1201182933`（limit 探针）。service name / appName 都用 `nrrv-` 前缀（原 agent 用的是 `nr-` / `nr-aim-` / `nr-lim-`），读回时按这个前缀精确过滤，不会读到原 agent 的数据。
- **端口**：mock 用 46231–46232（OTLP）和 46241–46243（APM agent），都在分配的 46200–46249 内，和原 agent 用的 46211–46223 分开。
- **环境**：复用了原 agent 的 `/tmp/ind-newrelic-{openllmetry,openinference,agent}-venv`。我逐个核对了包版本，和 RESULT §1 一致：`anthropic==2.16.0`、`openai==3.61.0`、`google-genai==3.6.1`、`opentelemetry-sdk==1.45.3`、`opentelemetry-exporter-otlp-proto-http==1.45.3`、`opentelemetry-instrumentation-{anthropic,openai}==0.63.1`、`openinference-instrumentation-anthropic==3.3.9`、`openinference-instrumentation-openai==0.1.77`、`newrelic==14.3.0`。
- **复用了什么**：OTLP 场景通过原 agent 的 `run_one.py` 子进程发送（它只负责发流量，客户端发出的属性它会原样打出来，我拿这份对照读回结果）。limit 探针复用了 `test_limits.send_raw_otlp()`。读回、过滤和比对是我自己写的（`review_*.py`），没有读原 agent 的 raw JSON 来下结论。原 raw JSON 只拿来核对 RESULT 表格里那些我没复跑的数字。
- **凭证**：通过 `nr_common.load_secrets()` 只读进内存，不打印、不落盘。APM agent 通过进程环境变量拿 license key，读完就 `del` 了。
- **本次复核的流量（实测）**：
  - OTLP `Span` 入库 9 条：6 条 LLM span（发 6 存 6），3 条 limit 探针（发 5 条，2 条被 413 拒收）。
  - 自动合成的事件：`LlmChatCompletionSummary` 5 条、`LlmChatCompletionMessage` 14 条。
  - APM agent：`LlmChatCompletionSummary` 3 条、`LlmChatCompletionMessage` 7 条、`Transaction` 3 条。
  - limit 探针线上字节 2,131,968 B，其中 2,070,394 B 是两个被 413 拒收的 raw POST。这两个 POST 是专门用来区分 10^6 和 1 MiB 的（见 R10）。
  - 合计远低于 100 GB/月的免费额度。

## 2. 复跑场景：RESULT 的说法 vs 我读回的结果（全部实测）

| # | 场景 / 路径 | RESULT 的说法 | 我读回的结果（`nrrv-rv12011829xx-*`） | 判定 |
|---|---|---|---|---|
| R1 | Anthropic `create/cache_write`，`openllmetry`，OTLP | `Span` 2/2，两条都无损；`aim-otel` 合成 **2 条** Summary，`request_id` 相同，各 `1937/111/2048`，没有 `cw` | 发 2 存 2：`anthropic.messages.create`（scope `com.anthropic.sdk.python`，`cache_write.input_tokens=1900`）和 `anthropic.chat`（OpenLLMetry，`cache_creation.input_tokens=1900`，`total=2048`），属性逐字一致。Summary **count=2**，`uniqueCount(request_id)=1`（`msg_mock_1`），`sum(prompt)=3874`、`sum(completion)=222`、`sum(total)=4096`，正好是真值的 **2.00×**。两条 Summary 都没有任何 cache 字段 | CONFIRMED |
| R2 | Anthropic `create/thinking`，`openllmetry`，OTLP | 2 条 Summary（2.00×）；SDK span 带了规范名 `gen_ai.usage.reasoning.output_tokens=650`，`aim-otel` 把它**丢了** | SDK span 发出并存下了 `gen_ai.usage.reasoning.output_tokens=650`。OpenLLMetry span 没有 reasoning 属性。Summary count=2，`request_id` 相同，各 `29/800/829`，**两条都没有** `response.usage.reasoning_tokens`。sum `58/1600/1658` = 2.00× | CONFIRMED |
| R3 | Anthropic `create/cache_write`，`openinference`，OTLP | `Span` 1/1，`llm.token_count.*` 精确；0 条 AI Monitoring 事件；`input.value` 被截到 4095，变成非法 JSON | 发 1 存 1：`prompt 1937 / completion 111 / prompt_details.cache_write 1900 / total 2048`，和发出的一致。Summary **0** 条、Message **0** 条。`input.value` 存下来 4095 字符，`json.loads` 失败；`output.value` 489 字符，是合法 JSON。`NrIntegrationError` 里有 `input.value` 和 `llm.input_messages.0.message.contents.0.message_content.text` 的截断警告 | CONFIRMED |
| R4 | OpenAI `chat/reasoning`，`openllmetry`，OTLP | 1 条 Summary：`120/900/640/1020`（非规范名 `gen_ai.usage.reasoning_tokens` 被映射了） | span 带 `gen_ai.usage.reasoning_tokens=640`。Summary 1 条：`prompt 120 / completion 900 / reasoning_tokens 640 / total 1020` | CONFIRMED |
| R5 | Anthropic `create/cache_write`，APM agent | `prompt 37 / completion 111 / total 148`（0.019× 输入）；Message 里没有 system | Summary：`prompt 37 / completion 111 / total 148`，`response.number_of_messages=2`。Message 只有 `user` 和 `assistant`，都是 `token_count=0` | CONFIRMED |
| R6 | Gemini `generate/thinking`，APM agent | `120 / 260 / 380`（输出 0.289×，总量 0.373×，把 1020 覆盖成了 380） | Summary：`prompt 120 / completion 260 / total 380`，没有 thoughts 字段 | CONFIRMED |
| R7 | OpenAI `chat_stream_no_usage/cached`，APM agent | Summary 没有 `response.usage.*`；Message 的 `token_count` 被填成 `system 1801 / user 1 / assistant 2`，没有任何"估算"标记 | Summary 只有 `time_to_first_token`，没有 usage 字段。Message：`system 1801`、`user 1`、`assistant 2`。Message 上和 token 相关的键只有 `token_count`，没有 estimate 类标记。agent 源码 `newrelic/hooks/mlmodel_openai.py:203-204, 245-246, 618, 784-785` 证实：有完整 usage 时 agent 主动设 `token_count=0`，注释写的是 "so the pipeline tokenizer does not run" | CONFIRMED（tiktoken 那句见 §3 F4） |
| R8 | 属性值长度（ASCII / CJK / emoji / JSON） | 按 4,095 个 UTF-16 code unit 截断；UTF-8 安全；emoji 截到 2,047 个；`json_5000` 截完是非法 JSON | `ascii_4095` 原样保留，`ascii_4096` 变 4095。`zh_4095` 原样保留（12,285 B），`zh_4096` 变 4095 字符 / 12,285 B，没有 U+FFFD。我**新加**了 `emoji_2047`（4,094 个 UTF-16 code unit），原样保留；`emoji_2048`（4,096 个 code unit）变成 2,047 个 emoji / 8,188 B，没有 U+FFFD。说明限制不是按 codepoint 算的（否则 2,048 个 emoji 会原样保留），是按 UTF-16 算，落在代理对中间时退一位。`json_5000` 被截到 4095，`valid_json=false`。每个被截断的属性都有一条 `NrIntegrationError`（`warn` / `IngestException` / `Bad Request`），文案和 RESULT 一字不差 | CONFIRMED |
| R9 | 属性数量（140 个 `a_*` + 最后插入的 `gen_ai.usage.input_tokens=777`） | 保留 128 个：`a_000..a_126` 加上 `gen_ai.usage.input_tokens` | `a_*` 保留 127 个（`a_000`…`a_126`），`gen_ai.usage.input_tokens=777` 也在。`NrIntegrationError`："…because the record had too many attributes." | CONFIRMED |
| R10 | OTLP/HTTP 包大小 | raw 1,050,203 B 返回 413，空 body，没有 `NrIntegrationError`；gzip 5 MB（线上 5 KB）返回 200 并入库 | raw **1,020,197 B**（我新加的点，夹在 10^6 和 2^20=1,048,576 之间）返回 **413**；raw 1,050,197 B 返回 413。两个响应 body 都是空的，都没入库，同一时间窗口里也没有对应的 `big_blob` `NrIntegrationError`（窗口里唯一一条 `big_blob` 警告对应的是入库的那个 gzip span）。gzip 5,000,205 B（线上 5,123 B）返回 200，`big_blob` 截到 4095，`input_tokens=42` 保留 | CONFIRMED（措辞见 §3 F6） |

## 3. 逐条判定

### 头部 / §1

- **免费额度**（100 GB/月、4,095 / 255 / 128、1 MB/POST）：我没有重新抓定价页。4,095 / 255 / 128 这三个数我在 R8 / R9 实测过，都对得上。1 MB 和实测一致（见 F6）。**CONFIRMED（实测部分）**
- **"Stored NRDB events: 36 Span / 26 Summary / 67 Message"**：我没在账号上重新数。拿原 raw JSON 核对，内部是一致的：OTLP Summary 14 + APM 12 = 26，Message 38 + 29 = 67，Span 3 + 23 + 10 = 36。**未复跑，raw 内部一致**
- **"Total raw bytes … ~1.8 MiB on the wire"**（第 15 行）和 §4 的 **"using < 2 MiB on the wire"**（第 153 行）：**WRONG**。按原 agent 自己的 `raw_limits_results.json` 把 `sent.*.wire_bytes` 加起来，光 limit 探针就有 **2,603,867 B（≈2.48 MiB）**（500,201 + 950,201 + 1,050,203 + 92,368 + 1,712 + 5,126 + 其余小探针）。再加上 23 条 LLM span 约 246 KB 的属性，总量大约 2.7 MiB。量还是很小，但写的数字不对。
- **"Ground-truth list-price costs are shown in tables only for reference where relevant"**（第 33 行）：**WRONG**。§2 每一行的 Cost 列都只写了 `N/A`，没有任何真值成本。PROTOCOL 要求"cost the service computed, compared with truth"。New Relic 不算成本，所以 N/A 本身没问题，但这句说明和表格对不上。参考真值见 §4。
- 包版本、端点、"没有服务端 cost 字段"：版本核对一致。我的读回里 Summary / Message / Span 都没有 cost 类属性。**CONFIRMED**

### Finding 1：OTLP `Span` 无损保留 token 属性 —— **CONFIRMED**（R1–R4 共 6 条 span）

6 条 span 的 `gen_ai.usage.*`（包括 `cache_write` 和 `cache_creation` 两种写法）、`gen_ai.usage.reasoning.output_tokens`、`llm.token_count.*` 都逐字保留。1h TTL 私有属性和 15 个 key 的 keyprobe 我没复跑。小问题：所谓 "15/15 GenAI content keys"，实际是 14 个内容 key 加 1 个 `gen_ai.usage.input_tokens`（见 `test_limits.py:170-186`），措辞不准。

### Finding 2：`aim-otel` 桥 —— **CONFIRMED**（R1–R4）

- Anthropic + OpenLLMetry 下 2.00× 重复计数，`request_id` 相同：实测（R1、R2）。
- cache 字段全部丢失：实测（R1）。
- 规范名 `reasoning.output_tokens` 被丢，非规范名 `reasoning_tokens` 被映射：实测（R2 和 R4 对照）。
- OpenInference 完全不可见：只复跑了 1/9（R3），结果和说法一致。

### Finding 3：APM agent 少算 —— **CONFIRMED**（R5、R6）

Anthropic `37/111/148`，Gemini `120/260/380`，和 RESULT 一模一样。比率我重算了：37/1937 = 0.0191，148/2048 = 0.0723，41/1954 = 0.0210，164/2077 = 0.0790，260/900 = 0.2889，380/1020 = 0.3725。§2.2 表格和 F3 写的 −98.1% / −97.9% / −92.1%~−92.8% / −71.1% / −62.7% 全部正确。

补充：Gemini 的 `system_instruction` 在 APM Message 里**也没有**（R6 只有 `user` 和 `model` 两条，`number_of_messages=2`），不只是 Anthropic 的 `system=` 会这样。可以顺手写进 F3。

### Finding 4：no-usage 时后端 tokenizer 填 `token_count` —— **CONFIRMED，但有一句没证据**

数字和行为都复现了（R7）。原 raw 里 OTLP `oai-ollm-nousg` 的 Message 上确实没有 `token_count`，而带 usage 的 OTLP Message 是 `token_count=0`（我的 R1–R4 也一样）。

但 "matching `o200k` tiktoken" 这句**没有证据**：三个 venv 里都没装 `tiktoken`，脚本里也没有这一步计算。这句要么补上证据，要么标成 inferred。

另外有个细节值得写进去：R7 存下来的 system message `content` 只有 **4,096 字符**（原文 8,700 字符，被截了），`token_count` 却是 1801，大约等于完整 prompt 的 token 数。这说明 token 数是在截断前，基于完整内容算出来的（inferred）。

### Finding 5：4,095 UTF-16 限制、`NrIntegrationError` —— **CONFIRMED**（R8、R9，外加 R1 / R4）

OpenLLMetry span 上 `gen_ai.system_instructions` 存下来是 230 字符、`gen_ai.input.messages` 是 315 字符（R4），都是合法 JSON，和 RESULT 的 `8733→230`、`8828→315` 一致。这两个 key 也各自触发了 `NrIntegrationError` 截断警告。"内层 content 截到 200 字符" 和 `has_blob` 我没单独核对。

### Finding 6：1 MB 按压缩后线上字节算 —— **CONFIRMED，措辞要收窄**

413 / 没有 `NrIntegrationError` / gzip 能绕过，这三点都复现了（R10）。

但 RESULT 只发了 950,201 B（200）和 1,050,203 B（413）两个点，§4 却写 "verified the exact 1 MB wire limit"，说过头了。我加的 1,020,197 B 也被拒收，所以上限落在 **(950,201, 1,020,197] B** 之间。这排除了 1 MiB，和"1 MB = 10^6 B"一致，但确切边界并没有测出来。

### Finding 7：不算成本 —— **CONFIRMED**

我读回的 Summary / Message / Span 都没有 cost 类字段。AI Costs / Cloud Cost Intelligence 那段原文就标了 inferred，我没核对。

### §4 Limits / 可复现性 —— **WRONG（可复现性）**

- RESULT §1 写 `test_otlp_llm.py → raw_otlp_llm_results.json, raw_otlp_llm_summaries.json`。但 `test_otlp_llm.py` 只写 `raw_otlp_llm_results.json`，里面也只存了 Summary 的**条数**（`llm_summary_from_otlp_count`）。目录里**没有任何脚本**会生成 `raw_otlp_llm_summaries.json`，而 §2.1 的 "Auto-Synthesized Summary" 一整列全靠这个文件。
- `raw_limits_results.json` 的字段名和现在的 `test_limits.py` 对不上：raw 里是 `presence.grpc4317`、`attrcnt_report.a_first5`、`total_keys`、`gen_ai_input_tokens`，脚本写的却是 `grpc_4317`、`a_keys_first_5`、`total_span_keys`、`token_val`。说明 raw 是另一个版本的脚本生成的。数字本身我复跑后是对的，但用现在提交的脚本重跑，生成不出这份 raw。
- 文中提到的 "3 smoke" span 也没有对应的脚本。

## 4. token / 成本真值核算（真值来自 mock 文件；价格用 PROTOCOL 列表价；New Relic 自己不算成本，所以下表只是参考，是我算的，不是测出来的）

价格：Anthropic 按 PROTOCOL 的 Sonnet 5.5 价格（2/10 每 1M，cache read 0.10，5m 写 2.5，1h 写 4）。注意 mock 请求里的模型 id 是 `claude-sonnet-4-5`，不在 PROTOCOL 的价格表里，RESULT 应该说明用的是哪个价。gpt-5 和 gemini-2.5-pro 都是 1.25/10，cached 0.125。

| 场景 | 真值 token（in / cr / cw / out） | 真值成本 | 按 APM agent 存下的 token 计价 | 按 `aim-otel` 2 条 Summary 计价（prompt 全按 input 价） |
|---|---|---:|---:|---:|
| Anthropic `cache_write`（5m） | 37 / 0 / 1900 / 111 | $0.0059340 | $0.0011840（0.200×） | $0.0099680（1.680×） |
| Anthropic `cache_read` / `create_stream` | 41 / 1900 / 13 / 123 | $0.0015345 | $0.0013120（0.855×） | $0.0102760（6.697×） |
| Anthropic `thinking` | 29 / 0 / 0 / 800 | $0.0080580 | $0.0080580（1.000×） | $0.0161160（2.000×） |
| Anthropic `cache_write_1h` | 37 / 0 / 1900(1h) / 111 | $0.0087840 | $0.0011840（0.135×） | $0.0099680（1.135×） |
| OpenAI `chat/cached` | 2006（含 1920 cached）/ 300 | $0.0033475 | $0.0055075（1.645×，没有 cached 拆分） | 只有 1 条：$0.0055075（1.645×） |
| OpenAI `chat/reasoning` | 120 / 900（含 640 reasoning） | $0.0091500 | $0.0091500（1.000×） | 只有 1 条：$0.0091500（1.000×） |
| Gemini `generate/thinking` | 120 / 260 + 640 thoughts | $0.0091500 | $0.0027500（0.301×） | （OpenLLMetry）只有 1 条：$0.0091500（1.000×） |

RESULT 表格里的 token 真值列、比率列（0.019× / 0.021× / 0.072× / 0.079× / 0.289× / 0.373× / 2.00× / 2.008×），我按 mock 真值逐个重算，**0 处不一致**。2.008× = (124+123)/123。

## 5. 泄露检查

把三个凭证值只读进内存，对 `industry/newrelic/` 下的所有文件（包括本文件、我的三个脚本和三个 `review_raw_*.json`，也包括原 agent 的文件）逐个搜索：license key、user key、account ID、`NRAK-` 前缀、邮箱正则、`/Users/` 路径、`entity.guid` / `entityGuid`。**结果 0 处命中。**

---

需要修改的地方（§2 表格里的 token 数字不用改）：
1. **流量记账**：第 15 行的 "~1.8 MiB on the wire" 和第 153 行的 "< 2 MiB"，改成实际值：limit 探针 2,603,867 B（≈2.48 MiB，含 1,050,203 B 的 413 拒收包），加上 LLM span 约 0.25 MB，总量约 2.7 MiB。
2. **可复现性**：补上生成 `raw_otlp_llm_summaries.json` 的脚本（或者把 Summary/Message 的读回合并进 `test_otlp_llm.py`）；让 `test_limits.py` 和 `raw_limits_results.json` 的字段名一致（用现在的脚本重新生成，或者提交当时实际用的那个版本）；在 §1 写明 "3 smoke" span 是怎么发的。
3. **成本说明**：第 33 行说表格里有真值成本作参考，实际只有 `N/A`。要么加一列真值成本（见 §4），要么删掉这句。同时写明 `claude-sonnet-4-5` 套的是哪个价格。
4. **F6 / §4 措辞**：把 "exact 1 MB wire limit" 改成 "上限落在 950,201 B（200）和 1,050,203 B（413）之间"。可以补上复核的数据点：1,020,197 B 也是 413，所以上限 < 1 MiB，和 10^6 一致。
5. **F4**：给 "matching o200k tiktoken" 补上证据，或者改标 inferred。
6. 可选：F1 的 "15/15 content keys" 改成 "14 个内容 key + 1 个 token 属性"；F3 补上 Gemini 的 system_instruction 也不会写进 APM Message；F4 补上 system content 存了 4,096 字符，但 token_count 是按完整内容算的。

VERDICT: FIX — 1) 改正流量字节数（≈2.6–2.7 MiB，不是 ~1.8 / <2 MiB）；2) 补齐或对齐生成 `raw_otlp_llm_summaries.json` 和 `raw_limits_results.json` 的脚本；3) 修正第 33 行的成本说明（加真值成本列或删掉这句），并写明 Sonnet 用的价格；4) "exact 1 MB" 改成区间描述；5) tiktoken 那句补证据或标 inferred。
