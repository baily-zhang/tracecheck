[English](REVIEW.md) | 中文

# Datadog LLM Observability — RESULT.md 独立交叉验证

> 日期：2026-12-01。审阅对象：`industry/datadog/RESULT.md`（另一 agent 所写，未修改）。
> 规则：`industry/PROTOCOL.md` + `industry/CLOUD_PROTOCOL.md`。凭据仅在内存中加载，未打印、未写入任何文件。

## 1. 方法

- **独立脚本**：`review/rev_one.py`（单场景：本地 mock -> Datadog）、`review/rev_driver.py`（起 mock、跑场景、轮询读回）、`review/rev_recheck.py`（补读迟到的 OTLP span）。不 import 原 agent 的 `dd_common.py` / `run_otlp.py` / `run_ddtrace.py`，只把它们当参考。
- **独立环境**：自建 venv（`/tmp/rev-datadog/{ollm,dd}`），版本与 RESULT 一致：`anthropic 2.16.0`、`openai 3.61.0`、`opentelemetry-sdk 1.45.3`、`opentelemetry-instrumentation-anthropic 0.63.1`、`ddtrace 4.17.2`（measured）。
- **独立端口 / 名称**：mock 跑在 46171-46173（原 agent 用 46151-46153）；每个场景用新的 ml_app `rev12011829-R<n>-...`。
- **读回**：自己调用 `POST /api/v2/llm-obs/v1/spans/events/search`，按 `tags.ml_app` 过滤，结果存 `review/rev_readback.json`。
- **来源说明**：这 9 个场景是本审阅任务较早一轮（18:29，同一套 `review/` 脚本）发出的；本轮没有再发流量，只做了读回、补读、大小写对比和分析。
- **流量**：9 次 mock 调用，导出 10 个 span（OTLP 5 个，含 1 个对照组；ddtrace 5 个），入库 9 个 LLM span。占免费额度 40,000 的 0.02%。

### 重跑的场景（9 个）

| # | 场景 | 路径 / stack | 对应 RESULT 的 finding |
|---|---|---|---|
| R1 | `create/cache_write` | OTLP / openllmetry 默认（SDK 原生 OTel 开） | #1、#2 |
| R2 | `create/cache_write_1h` | OTLP / 只有 Anthropic SDK 原生 span | #1、#3 |
| R3 | `create/cache_write_1h` | OTLP / openllmetry，`ANTHROPIC_OPEN_TELEMETRY=false` | #3 |
| R4 | `chat/cached`，不带 `DD-LLMObs-Enabled` / `dd_llmobs_enabled` | OTLP / openllmetry（对照组） | #6 |
| R5 | `create/cache_write_1h` | 原生 ddtrace | #3 |
| R6 | `create_stream/cache_write_1h` | 原生 ddtrace | #3（流式 bug） |
| R7 | `chat` 流式，`stream_options={"include_usage": False}` | 原生 ddtrace | #5 |
| R8 | `generate/thinking`（gemini-2.5-pro） | 原生 ddtrace | #4、#7 |
| R9 | `create/thinking` | 原生 ddtrace | #4 |

## 2. 逐条 finding 结论

### Finding 1 — OTLP 映射忽略规范键 `gen_ai.usage.cache_write.input_tokens`：**CONFIRMED**

- R1 的 SDK 原生 span（`POST /v1/messages`，scope `com.anthropic.sdk.python`）发送了 `gen_ai.usage.cache_write.input_tokens=1900`。Datadog 存为字符串 tag `usage.cache_write.input_tokens:1900`；`non_cached_input_tokens=1937`，没有 `cache_write_input_tokens` metric；`estimated_total_cost=7476000` 纳美元 = **$0.007476**（0.840x）（measured）。
- 同一调用里 openllmetry 的 span（`anthropic.chat`）发送的是非规范键 `gen_ai.usage.cache_creation.input_tokens=1900`，被映射为 `cache_write_input_tokens=1900`、`non_cached_input_tokens=37`，成本 **$0.008901**（1.000x）（measured）。
- RESULT 还说“这与 Datadog 文档的属性映射表一致”。本次没有核对文档，这一条**未验证**。

### Finding 2 — openllmetry + SDK 原生 OTel 产生重复 LLM span，成本翻倍：**CONFIRMED**（只重跑了 cache_write）

- R1：发出 2 个根 span（trace_id 不同），Datadog 存了 2 个 `span_kind=llm` 的 span，成本合计 8901000 + 7476000 = 16377000 纳美元 = **$0.016377**，是真值 $0.008901 的 **1.840x**，与 RESULT 完全一致（measured）。
- R3（SDK OTel 关闭）：只存了 1 个 span，说明关闭开关后重复消失（measured）。
- cache_read / stream / thinking 这几个重复场景没有重跑，但它们的比值和 R1 是同一机制，算术见第 3 节。

### Finding 3 — 1h / mixed TTL：非流式 ddtrace 精确；所有 OTLP 路径和流式 ddtrace 都失败：**CONFIRMED**

- R5（ddtrace 非流式 1h）：`ephemeral_1h_input_tokens=1900`，`estimated_cache_write_input_cost_1h=11400000`（$0.0114），`estimated_total_cost=13176000` = **$0.013176**（1.000x）（measured）。
- R6（ddtrace 流式 1h）：`ephemeral_1h_input_tokens=0`，`ephemeral_5m_input_tokens=1900`，成本 **$0.008901**（0.6755x，少计 32.45%）（measured）。
- 源码核对：`ddtrace/contrib/internal/anthropic/_streaming.py` 里，`_on_message_start_chunk`（约 139-147 行）和 `_on_message_delta_chunk`（约 229-247 行）只复制 `input_tokens`、`cache_creation_input_tokens`、`cache_read_input_tokens`，丢掉了 `usage.cache_creation`。与 RESULT 描述一致（measured，代码阅读）。
- R3（OTLP openllmetry，SDK 关）：1900 个 token 按 5 分钟费率计价，成本 **$0.008901**（0.6755x）（measured）。
- R2（OTLP，只有 SDK 原生 span）：`anthropic.usage.cache_creation.ephemeral_1h_input_tokens:1900` 和 `usage.cache_write.input_tokens:1900` 都只是字符串 tag，1937 个 token 全按基础输入价计费，成本 **$0.007476**（0.5674x，少计 43.26%）（measured）。
- mixed TTL（流式 / 非流式）没有重跑。

### Finding 4 — reasoning / thinking 处理：**数值 CONFIRMED；机制推断可信（未证实）**

- R9（ddtrace + Anthropic thinking）：`output_tokens=800`，成本 **$0.012087**（1.000x）。没有 `reasoning_output_tokens`，也没有 `estimated_reasoning_output_cost`。`output_tokens_for_role_reasoning=560`，`output_tokens_for_role_assistant=240`。这些都与 RESULT 一致（measured）。
- R8（ddtrace + Gemini thinking）：`reasoning_output_tokens=640`，`estimated_reasoning_output_cost=2400000`（$0.0024），总成本 **$0.003465**。与 RESULT 一致（measured）。
- 机制：RESULT 推断 560/240 来自 thinking 块和文本块的字符长度（26 vs 10 字符），并标为 inferred。直接按字符比例算是 578/222，对不上；但按“字符数 / 4 向上取整”估算，ceil(26/4)=7、ceil(10/4)=3，正好是 7:3，即 560/240。RESULT 里系统角色的 2175 也正好等于 8700 字符 / 4。所以“按字符长度估算”的推断说得通，只是建议写明是 chars/4 取整后按比例分摊。
- openllmetry 的 `gen_ai.usage.reasoning_tokens` 落进 tag 这一点没有重跑。

### Finding 5 — OpenAI 流式不带 usage 时 ddtrace 静默估算：**CONFIRMED**（只重跑了 explicit-false 探针）

- R7：存储的 `metadata.stream_options={"include_usage": False}`，`input_tokens=1970`，`non_cached_input_tokens=1970`（没有 cache read），`output_tokens=2`。tag 为 `cost_estimate_status:success`，没有任何“估算”标记。`estimated_input_cost=2462500`，`estimated_total_cost=2482500` = **$0.0024825**（0.742x）。与 RESULT 逐位一致（measured）。
- “调用方不传 `stream_options` 时 ddtrace 自动注入 `include_usage=True`”这一点没有重跑。

### Finding 6 — OTLP 必须带 LLMObs 开关；OTLP 延迟约 4 分钟，ddtrace 约 17-35 秒：**开关部分 CONFIRMED；延迟部分 CONFIRMED 量级，OTLP 精确值 NOT REPRODUCED**

- R4 对照组：导出返回成功（`flush_ok=True`，无 error）。发送后 **899 秒**扫描最近 3 小时窗口内全部 70 个 span，包含对照组名称的 span 为 0；窗口内 span 数也正好等于原 agent 的 61 个加本次 9 个，没有多出的 span（measured）。
- ddtrace 首次可查延迟不超过 21.0 / 22.0 / 25.9 / 34.8 / 40.2 秒。这些是上界：9 个场景全部发完后才开始轮询。和 RESULT 的 17-35 秒同一量级（measured）。
- OTLP：本次 600 秒的轮询用的是含大写的 ml_app 过滤，而 OTLP span 只能用小写过滤查到（见“新发现 A”，已用两种大小写背靠背复查确认），所以没测出精确延迟。OTLP span 在约 15 分钟后的补读中出现。RESULT 的 241 / 258 秒没有被否定，但本次没有复现精确值。

### Finding 7 — 自定义 base_url 下的模型匹配和 gemini-2.5-pro 价格：**价格 CONFIRMED；“退役改路由”原因未验证**

- ddtrace 指向本地 mock 时 `model_provider="unknown"`（R5/R6/R7/R9），但成本仍按精确模型价格算对（measured）。
- Gemini 存储费率反推为 $0.75 输入 / $3.75 输出（R8：90000 = 120 × 0.75，3375000 = 900 × 3.75）（measured）。
- RESULT 把原因归于“Google 于 2026-12-01 退役 gemini-2.5-pro 并改路由到 gemini-3.8-flash”。它标的是 inferred，本次没有核实这个外部说法。

### Finding 8 — OpenInference 一等支持；`ddtrace-run` 与 `LLMObs.enable` 等价：**NOT REPRODUCED（未重跑）**

- 本次没有重跑 OpenInference 和 `ddtrace-run` 场景，只核对了它们表格行的算术（全部正确）。

### 新发现 A（measured，RESULT 未提及）— 含大写的 ml_app 在搜索 API 中的匹配行为不一致

- 发送时 ml_app 含大写（如 `rev12011829-R1-...`）。入库后，OTLP span 和 ddtrace span 的 `attributes.ml_app` 以及 `ml_app:` tag **都是全小写**。
- 但 `filter.tags.ml_app` 的匹配结果不同（同一时刻背靠背查询）：
  - OTLP（R1）：原始大小写返回 0 条，小写返回 2 条。
  - ddtrace（R5、R7）：原始大小写各返回 1 条，小写返回 0 条。
- 影响：ml_app 含大写时，按同一个名字搜不全两条路径的 span。原 agent 的 ml_app 全是小写，所以它的读回不受影响。建议写进 RESULT 的“限制”或 findings。

## 3. token / 成本真值算术核对（全部重新计算）

费率：claude-sonnet-4-5 $3 / $15，cache read $0.30，5m 写 $3.75，1h 写 $6；gpt-5 $1.25 / $10，cached $0.125；Datadog Gemini 价目 $0.75 / $3.75，cached $0.075。

| 项 | 计算 | 结果 | RESULT |
|---|---|---|---|
| Anth cache_write | 37×3 + 1900×3.75 + 111×15 = 111 + 7125 + 1665 (μ$) | $0.008901 | ✓ |
| Anth cache_read | 41×3 + 1900×0.3 + 13×3.75 + 123×15 | $0.00258675 | ✓ |
| Anth thinking | 29×3 + 800×15 | $0.012087 | ✓ |
| Anth cw_1h | 111 + 1900×6 + 1665 | $0.013176 | ✓ |
| Anth cw_mixed | 111 + 400×3.75 + 1500×6 + 1665 | $0.012276 | ✓ |
| SDK cw（基础价） | 1937×3 + 1665 | $0.007476，0.840x | ✓ |
| SDK cache_read | 54×3 + 570 + 1845 | $0.002577，0.996x | ✓ |
| OLLM 流式 +1 | 2586.75 + 15 | $0.00260175，1.006x | ✓ |
| 重复 span 比值 | 16377/8901、5163.75/2586.75、5178.75/2586.75、24174/12087、16377/13176、16377/12276 | 1.840 / 1.996 / 2.002 / 2.000 / 1.243 / 1.334 | ✓ |
| 1h 少计 | 8901/13176；7476/13176；8901/12276 | 0.6755 / 0.5674 / 0.7251 | ✓ |
| gpt-5 cached | 86×1.25 + 1920×0.125 + 300×10 | $0.0033475 | ✓ |
| gpt-5 reasoning | 120×1.25 + 900×10；reasoning 640×10 | $0.009150；$0.0064 | ✓ |
| ddtrace 估算回退 | 1970×1.25 + 2×10；输入 2462.5 / 347.5 | $0.0024825，0.742x；7.09x | ✓ |
| Gemini cached / thinking | 86×0.75 + 1920×0.075 + 300×3.75；120×0.75 + 900×3.75 | $0.0013335 / $0.003465 | ✓ |
| vs PROTOCOL 价 | 1333.5/3347.5；3465/9150 | 0.398 / 0.379 | ✓ |
| 额度 | 2 + 55 + 4 = 61 存储；62 导出；56 次调用；61/40000 | 0.1525% | ✓ |

算术全部正确。一处口径说明：PROTOCOL 列的 Claude 价格是 Sonnet 5.5（$2 / $10），RESULT 实际请求的是 `claude-sonnet-4-5`，并按 Datadog 自身价目（即 Anthropic 4.5 官方价）作真值。RESULT 已显式说明这一点，符合 PROTOCOL“优先用后端自己的价目表”的规则，不算错误。

## 4. 汇总

| Finding | 结论 |
|---|---|
| #1 规范键 `cache_write.input_tokens` 被忽略 | CONFIRMED |
| #2 SDK 原生 span 重复，1.84x-2.00x | CONFIRMED（cw 场景重跑；其余为算术核对） |
| #3 1h/mixed TTL：ddtrace 非流式对，OTLP 和 ddtrace 流式错 | CONFIRMED（1h 重跑 + 源码核对；mixed 未重跑） |
| #4 reasoning 处理 | 数值 CONFIRMED；字符长度推断可信（chars/4 取整可得 560/240） |
| #5 ddtrace 静默估算回退 | CONFIRMED（自动注入部分未重跑） |
| #6 OTLP 开关；延迟 | 开关 CONFIRMED；ddtrace 延迟 CONFIRMED；OTLP 精确延迟 NOT REPRODUCED |
| #7 base_url 匹配、Gemini 价格 | CONFIRMED；退役原因未验证 |
| #8 OpenInference / ddtrace-run | NOT REPRODUCED（未重跑，算术正确） |

## 5. 凭据泄漏检查

对 `RESULT.md`、`raw_*.json`、原 agent 的全部 `.py`，以及本 REVIEW.md 和 `review/` 下所有文件，逐个检查 key 值、email 和本地 home 路径：命中数均为 0（measured）。

VERDICT: PASS
没有任何实测结论被推翻，真值算术全部正确，也没有凭据泄漏。以下是建议改进，不阻塞：
1. Finding 4：写明角色分摊的推断是 chars/4 向上取整后按比例分摊（7:3 → 560/240），不要只写“26 vs 10 字符”，否则读者直接按 26:10 算会对不上。
2. Finding 7：“Google 退役 gemini-2.5-pro 并改路由到 gemini-3.8-flash”只来自网络搜索，应附出处 URL，或改为“原因未核实”。
3. Finding 1：“与 Datadog 属性映射表一致”应附文档 URL 和具体条目。
4. 补充新发现 A：ml_app 含大写时，OTLP span 只能用小写名搜到，ddtrace span 只能用原始大小写搜到（两者存储值都是小写）。
