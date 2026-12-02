[English](REVIEW.md) | 中文

# LangSmith Cloud RESULT.md 交叉验证（独立复核）

审核日期：2026-12-01。规则：`industry/PROTOCOL.md` + `industry/CLOUD_PROTOCOL.md`。

结论先说：数字能复现。我用自己的脚本、新的 run id，复跑了 7 个场景外加 1 个真实 gRPC 探针，从 LangSmith API 读回的 token 字段、成本和 run 数，和 RESULT.md 的说法逐项一致。RESULT §2 表格里的 32 行成本/真值/比率，我也用 mock 真值和 LangSmith 自己的价格表独立重算了一遍，0 行不一致。
需要改的都是文字和证据层面的问题：gRPC 结论的证据方法描述有误、表格里交叉引用的编号和本文 Finding 编号撞车、Finding 1 有一句说过头了、raw JSON 里留着本机用户名路径。具体见文末 VERDICT。

RESULT.md 我没有改，原 agent 的脚本和 raw JSON 也没有改。新建的文件只有本文件和 `review/` 目录。

---

## 1. 我怎么复核的

- **独立脚本**（没有 import 原 agent 的 `ls_common.py` / `run_one_*.py`）：
  - `review/rev_one.py`：单场景 runner（OTLP / `wrap_*` / 真实 gRPC），凭证只在内存里从 `~/.tracecheck-secrets/langsmith.env` 读取。
  - `review/rev_driver.py`：在 **46031–46033** 端口起本地 mock（和原 agent 用的 46011–46013 分开），逐个子进程跑场景，等 30 秒后用 `langsmith.Client.list_runs(project_name="tracecheck", start_time=…)` 读回，按我自己的 `service.name` / tag / `OTEL_TRACE_ID` 匹配。同时分页读取 `GET /api/v1/model-price-map`。
  - `review/rev_math.py`：用 mock 文件里的真值和 LangSmith BUILTIN 价格，重算 RESULT §2 每一行。
  - 证据：`review/rev_readback.json`（发出的 span 属性 + 读回的 run，不含 org/tenant/project/session ID）、`review/rev_pricemap.json`。
- **新 run id**：`rev01181008`，service name / tag 都是 `rev01181008-<场景>`。
- **自建 venv**（`/tmp/rev-langsmith-{ollm,oinf,sdk}`，版本钉死成 RESULT 写的那套）：`anthropic==2.16.0`、`openai==3.61.0`、`google-genai==3.6.1`、`opentelemetry-sdk==1.45.3`、`opentelemetry-exporter-otlp-proto-http==1.45.3`（sdk venv 另装 `-proto-grpc==1.45.3`）、`opentelemetry-instrumentation-anthropic==0.63.1`、`openinference-instrumentation-anthropic==3.3.9`、`openinference-instrumentation-openai==0.1.77`、`langsmith==0.16.4`。
- **流量（实测）**：项目 `tracecheck` 复跑前有 **48** 个 run，复跑后有 **56** 个，窗口内新增 8 个（2+1+1+1+1+1+1；gRPC 探针 0 个）。没发任何大 payload。
- 其余核对：服务端 `client.info`；官方文档页 <https://docs.langchain.com/langsmith/trace-with-opentelemetry>、<https://docs.langchain.com/langsmith/billing>；已安装包源码。

## 2. 复跑场景：RESULT 的说法 vs 我读回的结果（全部实测）

| # | 场景 / 栈 | RESULT 的说法 | 我读回的结果（`rev01181008-*`） | 判定 |
|---|---|---|---|---|
| R1 | `create/cache_write_1h`，`openllmetry`，默认（SDK 自带 OTel 开着） | 2 个 run，各自 `1937/cw 1900/111/2048`，各 `$0.008901`，合计 `$0.017802`，相对真值 `$0.013176` 是 **1.3511×** | 2 个**根** run：`anthropic.messages.create`（scope `com.anthropic.sdk.python`）和 `anthropic.chat`（OpenLLMetry），两者 OTel trace id 不同。每个都是 `prompt 1937 / completion 111 / total 2048`，`prompt_token_details={cache_creation:1900, cache_read:0}`，`prompt_cost_details={cache_creation:0.007125}`，`total_cost=0.008901`。合计 `0.017802`，**1.3511×** | CONFIRMED |
| R2 | `create/cache_write_1h`，`openllmetry`，`ANTHROPIC_OPEN_TELEMETRY=false` | 1 个 run，`$0.008901`，**0.6755×**（1h 写入按 5m 计价） | 1 个 run（`anthropic.chat`），`cache_creation=1900`，`total_cost=0.008901`。`0.007125/1900 = $3.75/M`，就是 5m 价格。**0.6755×** | CONFIRMED |
| R3 | `create/cache_read`，`openinference`（Anthropic） | `prompt_token_details={}`，`$0.007707`，**2.9794×** | 客户端 span 确实带了 `llm.token_count.prompt_details.cache_read=1900` 和 `cache_write=13`，读回却是 `prompt 1954 / completion 123`，`prompt_token_details={}`，`prompt_cost=0.005862`（=1954×$3/M），`total_cost=0.007707`。**2.9794×** | CONFIRMED |
| R4 | `chat/cached`，`openinference`（OpenAI） | `in_det={}`，`$0.0055075`，**1.6453×** | span 带了 `llm.token_count.prompt_details.cache_read=1920`，读回 `prompt 2006 / completion 300 / total 2306`，`prompt_token_details={}`，`prompt_cost=0.0025075`（=2006×$1.25/M），`total_cost=0.0055075`。**1.6453×** | CONFIRMED |
| R5 | `create_stream/cumulative`，`wrap_anthropic` | 调用方抛 `TypeError: accumulate_event() missing 1 required keyword-only argument: 'json_bufs'`；遗留一个 `pending`、`error=None`、`$0` 的 run | 调用方抛出的异常文本和 RESULT 一字不差。读回 1 个 `ChatAnthropic` run：`status=pending`、`error=None`、`outputs=None`、`end_time=None`、token 全 0、`total_cost=0.0` | CONFIRMED |
| R6 | `create/cache_write_1h`，`wrap_anthropic` | `ephemeral_1h_input_tokens=1900`，`$0.013176`，**1.0000×** | `prompt_token_details={ephemeral_1h_input_tokens:1900}`，`prompt_cost_details={ephemeral_1h_input_tokens:0.0114}`（=1900×$6/M），`total_cost=0.013176`。**1.0000×** | CONFIRMED |
| R7 | `generate/thinking`，`wrap_gemini` | `120 / 260 / 1020`，`reasoning=640`，`$0.00655`，**0.7158×** | `prompt 120 / completion 260 / total 1020`，`completion_token_details={over_200k:0, reasoning:640}`，`prompt_cost=0.00015`，`completion_cost=0.0064`，`completion_cost_details={reasoning:0.0064}`，`total_cost=0.00655`。**0.7158×** | CONFIRMED |
| R8 | 真实 OTLP/gRPC 导出到 `api.smith.langchain.com:443`（TLS，HTTP/2，`opentelemetry-exporter-otlp-proto-grpc`） | RESULT 只做了 HTTP/1.1 的 urllib POST（见 §4 Fix 1） | 导出结果 `FAILURE`，exporter 日志：`Failed to export traces to api.smith.langchain.com:443, error code: StatusCode.UNIMPLEMENTED, error details: Received http2 header with status: 404`。项目里没有新增 run | 结论 CONFIRMED，证据方法需要改 |

## 3. 逐条判定

### 头部 / §1 的说法

| 说法 | 判定 | 证据 |
|---|---|---|
| 免费额度：Developer 计划，个人组织每月 5,000 traces，绑卡前封顶（引用 billing 页原文） | CONFIRMED（文档） | billing 页原文：*"Personal organizations are limited to 5,000 free traces per month until a credit card is added."* |
| 用量：项目 `tracecheck` 一共 48 个 run | CONFIRMED（实测） | 我复跑前 `list_runs(project_name="tracecheck")` 数到 48 |
| 服务端版本 `0.19.6`；`batch_ingest_config` 为 `use_multipart_endpoint=True, size_limit=100, size_limit_bytes=20971520` | CONFIRMED（实测） | `client.info`，结果一致 |
| `/api/v1/model-price-map` 有 1,317 条 BUILTIN 条目；`claude-sonnet-4-5` 3/15，cache read 0.30，5m 3.75，1h 6.00（`ephemeral_1h_input_tokens` / `ephemeral_1hr_input_tokens`）；`gpt-5` 1.25/10，cached 0.125，reasoning 10；`gemini-2.5-pro` ≤200k 1.25/10，cached 0.125 | CONFIRMED（实测） | 响应头 `x-pagination-total: 1317`，按 100 一页分页拉全 1317 条，scope 全是 `BUILTIN`，价格一致。补充：`gemini-2.5-pro` 有 4 条 BUILTIN，其中两条是 $2.5/$15（一条 `prompt_tokens_above=200000`，另一条没设阈值、`start_time=2026-10-27`）。实际计费按 $1.25/$10（R7 的 `prompt_cost=0.00015`），所以不影响任何结果，只是 RESULT 表格简化了 |
| 价格表里没有 `cache_creation` 这个键，但 `cache_creation` 按 5m 价 $3.75/M 计费 | CONFIRMED（实测） | R1/R2：`prompt_cost_details.cache_creation=0.007125` = 1900 × $3.75/M |
| 单 span OTLP run 的 `run.trace_id` 是补零的 64 位 span id | 未复核 | 我的 `slim()` 没存 `run.trace_id`；原 raw 里能看到 `00000000-0000-0000-…` 形式，但我没独立核对 |

### Finding 1（OpenInference 的 `prompt_details.*` / `completion_details.*` 被忽略）— CONFIRMED（R3、R4 复跑 + 文档）

- 复跑的两个场景里，客户端 span 带了 `llm.token_count.prompt_details.cache_read` / `cache_write`，读回的 `prompt_token_details` 都是 `{}`，所有输入 token 都按基础价计费：Anthropic 2.9794×，OpenAI 1.6453×。
- 文档核对：OTel 映射表里 OpenInference 部分只列了 `llm.system`、`llm.token_count.{prompt,completion,total}`，没有 `prompt_details.*`、`completion_details.*`、`llm.provider`。和 RESULT 的说法一致。
- 文字问题（Fix 3）：第 131 行写的是 "Across every OpenInference OTLP scenario … the client emitted `…prompt_details.cache_read`, `…cache_write`, and `…completion_details.reasoning`"。原 agent 自己的 `raw_sent.json` 显示每个场景只发了相关的属性，比如 `anth-oinf-cw` 只有 `cache_write`，`anth-oinf-think` 只有 `completion_details.reasoning`，`gem-oinf-*` 没有 `cache_write`。结论不受影响，但这句话说过头了。
- Gemini `ls_provider=None`（`llm.provider="google"`，没有 `llm.system`）：没有复跑，查 raw 属实（`gem-oinf-*` 的 span 只有 `llm.provider`），文档也没映射 `llm.provider`。判 CONFIRMED（查 raw + 文档）。

### Finding 2（`wrap_anthropic` + `messages.create(stream=True)` 崩溃，遗留 pending run）— CONFIRMED（R5 复跑 + 源码）

- 异常文本、run 状态、0 token、$0，全部复现。
- 源码：`langsmith==0.16.4` 的 `langsmith/wrappers/_anthropic.py` 里，`_reduce_chat_chunks` 在第 209–225 行，`accumulate(event=chunk, current_snapshot=full_message)` 在第 216–219 行，`except RuntimeError` 在第 220 行。`anthropic==2.16.0` 的 `anthropic/lib/streaming/_messages.py:480–486` 里，`accumulate_event(*, event, current_snapshot, json_bufs, …)` 要求必填的仅限关键字参数 `json_bufs`。`TypeError` 不会被 `except RuntimeError` 接住。RESULT 写的 "216–222" 基本准确。
- 没复核：异常是否"在流迭代结束时"才抛出；`messages.stream()` 作为对照不崩、计费准确（follow-up 的那两行），我没有复跑，只查了 `raw_followup.json` 里的值（`$0.00258675` / `$0.013176`，都和真值一致）。

### Finding 3（`wrap_gemini` 思考调用少计 28.42%）— CONFIRMED（R7 复跑 + 源码）；推广部分标为 inferred 是对的

- R7 的数字和 RESULT 完全一致。`completion_cost=0.0064`，正好是 640 个 reasoning token × $10/M，260 个可见输出 token 计 $0。
- 源码：`langsmith/wrappers/_gemini.py:206–227`，`output_tokens=candidates_token_count`，`output_token_details["reasoning"]=thoughts_token_count`，`total_tokens=total_token_count`。和 RESULT 一致。
- "少计 `min(candidates, thoughts) × 输出价`"这个推广：它依赖服务端公式 `base = max(0, completion − reasoning)`。在这个公式下推导是对的（计费 = max(c, t)，真值 c + t），RESULT 也标的是 inferred。`candidates > thoughts` 这一支没有实测。
- `stream/thinking` 没有复跑（只查了 raw）。

### Finding 4（OTLP 双 span 计 2 倍；OTLP 把 1h TTL 当 5m；`wrap_anthropic` 1h/混合 TTL 计费准确）— CONFIRMED（R1、R2、R6 复跑）

- R1：确实是 2 个独立的根 run、2 条不同的 OTel trace。SDK 自带的 span 上有 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`，LangSmith 存的却是 `cache_creation=1900`，按 5m 价计费。
- R2：关掉 SDK 自带 OTel 后只剩 1 个 run，0.6755×。
- R6：`wrap_anthropic` 在 1h 上是 1.0000×。混合 TTL（`cache_write_mixed`）没有复跑，查 raw 属实：`{ephemeral_5m:400, ephemeral_1h:1500}`，`$0.0015 + $0.0090`，`$0.012276`。
- 两种属性名都被接受：R1 的 SDK span 用 `gen_ai.usage.cache_write.input_tokens`，R2 的 OpenLLMetry span 用 `gen_ai.usage.cache_creation.input_tokens`，读回都是 `cache_creation=1900`。CONFIRMED。措辞小问题（Nit 1）：RESULT 把 `gen_ai.usage.cache_creation.input_tokens` 叫作 "OpenLLMetry's spelling"。OpenLLMetry 0.63.1 发的确实是这个名字（我的 span 里看到了），但 LangSmith 文档把它列为 "deprecated" 的点号写法，文档里另有一个下划线的 `gen_ai.usage.cache_creation_input_tokens` 才叫 "OpenLLMetry spelling"。

### Finding 5（OpenLLMetry 的 `gen_ai.usage.reasoning_tokens` 和 `wrap_anthropic` 的 `thinking_tokens` 被丢，但不重复计费）— CONFIRMED（查 raw + 文档，未复跑）

- `raw_sent.json`：`oai-ollm-reas` / `gem-ollm-think` 发的是 `gen_ai.usage.reasoning_tokens=640`，读回 `completion_token_details={}`，`$0.009150`。
- 文档映射表只认 `gen_ai.usage.reasoning.output_tokens` 和 `gen_ai.usage.details.reasoning_tokens`，不认 `gen_ai.usage.reasoning_tokens`，和观察到的一致。
- 合成的规范属性探针（`raw_followup.json`）：`completion_tokens=900, reasoning=640`，`completion_cost=0.009`，说明 reasoning 被当成子集计费。这和 R7 的观察（`completion=260 < reasoning=640` 时 base 计 0）在同一个公式下是自洽的。

### Finding 6（`wrap_openai` 全部准确；没有 stream usage 时三个栈都记 $0）— CONFIRMED（查 raw，未复跑）

- raw 里 `wrap-oai-*` 各行的 token 和成本，经 `rev_math.py` 重算都等于真值；三个 `*-nousg` 都是 0 token / $0。我这次没有复跑 OpenAI 的 wrapper 和 no-usage 场景。

### Finding 7（OTLP 只支持 HTTP；长 prompt 不截断；`list_runs` 弃用警告）

- OTLP/gRPC 不可用：**结论 CONFIRMED（R8，真实 gRPC 实测）；但 RESULT 的证据方法描述有误。** `test_followup.py:102–127` 的 `probe_grpc_support()` 是用 `urllib` 发的 HTTP/1.1 POST（`Content-Type: application/grpc`，body 只有 5 个零字节），这不是 gRPC 调用，只能说明"这个 HTTP 路径不存在"。RESULT 第 18、30、173 行却把它写成了 "OTLP/gRPC probe"。我改用真实的 gRPC exporter（HTTP/2 + TLS）复测，得到 `StatusCode.UNIMPLEMENTED` / `http2 … status: 404`，结论成立（Fix 1）。
- `list_runs()` 弃用警告：CONFIRMED（实测，我的 driver 调 `list_runs` 时同样打出了 `LangSmithDeprecationWarning`）。
- 8.8–9.8 KB 的 `inputs` 不截断、OpenLLMetry Anthropic 的 `inputs` 只有 77 字节：未复核（我的 `slim()` 没存 inputs）。

### §2 表格的 token / 成本真值核算 — CONFIRMED（`review/rev_math.py`）

- 真值取自 `mock_anthropic.py` / `mock_openai.py` / `mock_gemini.py` 的 `SCENARIOS`。价格取自 LangSmith BUILTIN 表：Sonnet 4.5 是 3 / 0.30 / 3.75 / 6 / 15，gpt-5 和 gemini-2.5-pro 都是 1.25 / 0.125 / 10。Anthropic 基础输入 = 存储的输入 − cache read − cache write；Gemini 真值输出 = candidates + thoughts。
- 32 行全部一致：存储成本（用表里存的 token 重算）、真值成本、4 位比率、百分比（−16.01%、+197.94%、+64.53%、−43.26%、−32.45%、−28.42%、+35.11%、+100.58%），都和 RESULT 相符。`mismatching rows: 0`。
- 模型选的是 `claude-sonnet-4-5`，不是 PROTOCOL 里列的 Sonnet 5.5。价格表里其实有 `claude-sonnet-5-5`，但仓库自己的 `run_case.py` 统一用的是 `claude-sonnet-4-5`，PROTOCOL 也允许"用后端自己的价格表并写明"。不算问题。

## 4. 其他问题

- **表格里交叉引用的编号有歧义（Fix 2）。** 表格里的 `#1`、`#2`、`#4`、`#13`、`Langfuse #14` 指的是仓库 `README.md` 的全局发现编号（README #1 = Anthropic 双 span，#2 = 流式 +1，#4 = OpenLLMetry 不记 Anthropic reasoning，#13 = 没有 `include_usage`，#14 = Langfuse 重复计费），但 RESULT 没说明这一点，而且和 RESULT 自己的 Finding 1–7 撞号。比如 `create/thinking | openllmetry` 那一行的 "`—(#4)`" 指 README #4，可 RESULT 的 Finding 4 讲的是双 span；"(#1)" 指的双 span 在 RESULT 里其实是 Finding 4。
- **本机用户名路径（Fix 4）。** `raw_sent.json`（第 1093、1105、1117 行）和 `raw_results.json`（第 2303、2407、2499 行）的 `stderr_tail` 都以 `/Users/<用户名>/Downloads/Code/tracecheck/...` 开头（只是 `LangSmithBetaWarning`）。不是密钥，但和 grafana-agent-o11y 那次评审的处理标准一致，应改成仓库相对路径或删掉。
- **可复跑性（Nit 2）。** 原 agent 提交的 `raw_results.json` 里，23 个 OTLP 场景的 `stored_runs` 全是空的，28 个 OTLP run 都在 `unmatched_runs` 里。§2 表格实际靠 `analyze.py` 重新匹配得到。单跑 `test_langsmith.py` 时，它打印的 `MATCH … runs=0` 会误导人。建议在 §1.2 写明"表格以 `analyze.py` 输出为准"，或者修好 `test_langsmith.py` 的匹配逻辑。这里没有深究原因（inferred：可能是脚本改过版本，raw 是旧版本生成的）。
- **展示细节（Nit 3）。** `create/cache_write | openllmetry` 那行的 "Sum: `3874 / — / — / — / 222 / — / 4096`"，cr/cw 写的是 "—"，应该是 `0 / 3800`。`wrap_anthropic` 的 1h 行，`cw` 列写的 `0`，实际存储里根本没有 5m 键（`{ephemeral_1h_input_tokens:1900}`），写 "—" 更准确。
- **文档的路由方式（仅提示，不用改）。** 现在的官方文档推荐用 `Langsmith-Agent-Id` + `Langsmith-Agent-Environment` 头，并说明这两个头和 `Langsmith-Project` 一起发会返回 400。RESULT 和我的复测都只发了 `Langsmith-Project`，摄取正常。

## 5. 泄露检查

把密钥值只读进内存，对 `industry/langsmith/` 下所有文件（含本文件和 `review/`）逐个搜索密钥值、`lsv2_`、邮箱正则、`tenant_id` / `organization_id`。结果：密钥值 0 处、邮箱 0 处、`lsv2_` 0 处、tenant/org ID 0 处。`ls_common.py` 里命中的 `session_id` 只是过滤列表里的字符串。`/Users/` 路径只出现在原 agent 的两个 raw JSON 里（见 Fix 4）；我自己 `rev_readback.json` 里的 stderr 路径已改成仓库相对路径。

---

需要修改的地方（都只是文字/证据层面，§2 表格的数字不用动）：
1. **gRPC 证据**：把 RESULT 第 18、30、173 行的 "OTLP/gRPC probe … returned HTTP 404" 改成如实描述——原探针是 HTTP/1.1 POST，不是 gRPC；换成真实 gRPC 的证据（`StatusCode.UNIMPLEMENTED, Received http2 header with status: 404`，0 个 run 入库）。否则就把这条结论改标为 inferred。
2. **交叉引用编号**：把表格里的 `#1` / `#2` / `#4` / `#13` / `#14` 改成 `README #N`，或者在表头加注说明，避免和 RESULT 自己的 Finding 1–7 混淆。
3. **Finding 1 第一句**：改成"每个场景发出的相关 detail 属性（cache_read / cache_write / reasoning，视场景而定）都被丢弃"，不要说每个场景都发了这三个属性。
4. **脱敏**：把 `raw_sent.json` / `raw_results.json` 共 6 处 `stderr_tail` 里的 `/Users/<用户名>/…` 改成仓库相对路径，或者删掉。
5. 可选（Nits）：Finding 4 里属性名的叫法；§1.2 写明表格来自 `analyze.py`；"Sum" 行和 `cw` 列的显示细节；价格表注明 `gemini-2.5-pro` 有多条 BUILTIN 条目。

VERDICT: FIX — 1) gRPC 证据方法改为真实 gRPC 或改标 inferred；2) 表格交叉引用改成 README #N；3) Finding 1 首句收窄；4) raw JSON 6 处本机路径脱敏。
