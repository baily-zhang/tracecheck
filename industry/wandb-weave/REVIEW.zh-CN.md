[English](REVIEW.md) | 中文

# W&B Weave RESULT.md 独立交叉验证

> 验证日期：2026-12-01
> 方法：复用仓库内 mock（`mock_anthropic` / `mock_openai` / `mock_gemini`，本次使用端口 46381、46383、46384、46385）和原 agent 已建好的三个 uv venv（`weave==0.54.1`、`anthropic==2.16.0`、`google-genai==3.6.1`，版本已本地核实）。用全新 run id 重跑关键场景，再由我自己的脚本调用 `POST https://trace.wandb.ai/calls/stream_query`（`include_costs=true`）读回 `summary.usage` 与 `summary.weave.costs`。没有读原 agent 的 raw JSON 作为证据。凭据只在内存中加载，没有打印或写入任何文件。
> 流量：native 4 次调用（存下 3 条），OTLP 3 次运行（发出 4 个 span，存下 4 条），合计 7 条 stored call。

本次 run id：`rv-pre-1201184457`（native，google.genai 在 `weave.init` 之前导入）、`rv-post-1201184523`（native，google.genai 在之后导入）、`rv-otlp-1201...`（OTLP，经 `run_one_otlp.py`，Basic auth + `/otel/v1/traces`）。

---

## 逐条结论

### Finding 1：native Gemini `thoughts_tokens` 不计费（0.3005×）：**CONFIRMED**
- 重跑 `generate/thinking`（预先导入）：`usage = {prompt_tokens:120, completion_tokens:260, total_tokens:1020, thoughts_tokens:640}`。
- `costs`：`prompt_tokens_total_cost = 0.00015`，`completion_tokens_total_cost = 0.0026`，合计 **$0.002750**。真值为 120×1.25/M + 900×10/M = **$0.009150**，比值 0.3005×，与 RESULT 完全一致。

### Finding 2：`google.genai` 在 `weave.init()` 之后导入时被静默漏掉：**CONFIRMED**
- `rv-post-*`：发出 1 次 `generate/thinking`，mock 正常返回，没有异常，读回 **0 条**。
- 根因核实：`weave/integrations/patch.py` 第 511 行把 patcher 挂在 `"google.genai"` 键下，第 549 行用 `root_module = fullname.split(".")[0]`（即 `"google"`）去查表，所以永远匹配不上。**但 RESULT 写的类名 `IntegrationImportHook` 有误**，实际是 `WeaveImportHook`（第 539 行）。结论不受影响。

### Finding 3：native `anthropic.Messages.stream()` 丢失全部 usage、cost 和 output：**CONFIRMED**
- 重跑 `stream_helper/cumulative`：存下 1 条 `anthropic.Messages.stream`，`summary.usage = null`，`summary.weave.costs = null`，`output` 为空字符串 `""`。
- 根因分析（`ParsedMessageStopEvent` 不是 `MessageStopEvent`）没有在本地复现，只核实了现象。

### Finding 4：Anthropic 1 小时 cache write 按 5 分钟费率计价：**CONFIRMED**（native 路径）
- 重跑 `create/cache_write_1h`：`usage.cache_creation = {ephemeral_1h_input_tokens:1900, ephemeral_5m_input_tokens:0}`，说明 TTL 拆分已被记录。但 `cache_creation_input_token_cost = 3.75e-06`，`cache_creation_input_tokens_total_cost = 0.007125`。合计 0.000111 + 0.007125 + 0.001665 = **$0.008901**。真值为 37×3 + 1900×6 + 111×15 = **$0.013176**，比值 0.6755×，一致。
- OTLP 的 1h 行和 mixed 行本次没有重跑，但它们的算术已核对正确（见下文）。

### Finding 5：OTLP 忽略 OpenInference 的 cache 属性：**CONFIRMED**
- Anthropic openinference `create/cache_read`：`prompt_tokens=1954, completion_tokens=123, cache_read/cache_creation = null`，费用 **$0.007707**（真值 $0.002587，2.9794×）。
- OpenAI openinference `chat/cached`：`prompt_tokens=2006, completion_tokens=300, cache_read = null`，费用 **$0.0055075**（真值 $0.0033475，1.6453×）。
- 两项与 RESULT 一致。

### Finding 6：Anthropic SDK 原生 span 与 OpenLLMetry span 未去重，费用 2×：**CONFIRMED**
- openllmetry `create/cache_read`：发出 2 个 span，scope 分别为 `com.anthropic.sdk.python` 和 `opentelemetry.instrumentation.anthropic`，且分属两个不同的 trace_id（各自是根 span）。读回 **2 条不同的 call**（`anthropic.messages.create` 与 `anthropic.chat`），每条 `input=1954, cr=1900, cw=13, out=123`，费用 $0.0025867。合计 $0.005173，比值 2.0×。
- 每条单独的 span 计费准确，说明 OTel GenAI 的 cache 字段映射正确，这也佐证了 Finding 5 中的对照结论。

### Finding 7：OTLP reasoning 不进 `summary.usage`，但计费准确：**未重跑**
- 本次没有重跑 reasoning 场景。表中的成本算术（120×1.25 + 900×10 = $0.009150）正确。

### Finding 8：schema 怪癖、Float32 精度、`/agents/otel` 分流：**部分 CONFIRMED**
- 本次读回中，native Anthropic 的 `costs.total_tokens = 0`，OTLP 的 `requests = null`，两者都复现。
- Float32 漂移也复现，例如 `0.00014999999621068127`、`0.0016649999579385621`。
- 认证方式等价和 `/agents/otel/v1/traces` 的结论本次没有重跑。

---

## 表格算术核对（按 claude-sonnet-4-5：3 / 3.75 / 6 / 0.30 / 15；gpt-5 与 gemini-2.5-pro：1.25 / 0.125 / 10）

| 场景 | 计算（单位：$/1M token × token 数） | 结果 | RESULT |
|---|---|---:|---|
| A cache_write | 37×3 + 1900×3.75 + 111×15 | 0.008901 | ✓ |
| A cache_read | 41×3 + 13×3.75 + 1900×0.3 + 123×15 | 0.0025868 | ✓ |
| A thinking | 29×3 + 800×15 | 0.012087 | ✓ |
| A cache_write_1h | 37×3 + 1900×6 + 111×15 | 0.013176；0.008901/0.013176 = 0.6755 | ✓ |
| A cache_write_mixed | 37×3 + 400×3.75 + 1500×6 + 111×15 | 0.012276；比值 0.7251 | ✓ |
| OpenAI/Gemini cached | 86×1.25 + 1920×0.125 + 300×10 | 0.0033475 | ✓（表中记为 0.003348，属于四舍五入） |
| reasoning/thinking | 120×1.25 + 900×10 | 0.009150 | ✓ |
| Gemini native thinking | 120×1.25 + 260×10 | 0.002750；比值 0.3005 | ✓ |
| OI A cache_write | 1937×3 + 111×15 | 0.007476；比值 0.8399 | ✓ |
| OI A cache_read | 1954×3 + 123×15 | 0.007707；比值 2.9794 | ✓ |
| OI A 1h | 0.007476 / 0.013176 | 0.5674 | ✓ |
| OI cached | 2006×1.25 + 300×10 | 0.0055075；比值 1.6453 | ✓ |
| OLL stream dup | 0.0025868 + (0.0025868 + 1×15e-6) | 0.0051885；比值 2.0058 | ✓ |
| OLL 1h dup | 2×0.008901 / 0.013176 | 1.3511 | ✓ |

配额数字自洽：142,458 + 64,954 + 531,644 = 739,056 字节；OTLP 共 21 次运行，加上 5 个重复 span，正好 26 条；native 发出 16 次、漏掉 3 次，正好 13 条。

## 小问题（不影响结论）
1. Finding 2 根因中的类名应为 `WeaveImportHook`，不是 `IntegrationImportHook`（行号 511 和 549 正确）。
2. §1 价格表下方的注释称官方价格（含 1h 的 $6/M）“match `strict_cost.py`”。实际上 `strict_cost.py` 只有 5 分钟费率（3 / 3.75 / 0.30 / 15）。$6/M 来自 PROTOCOL 中“1h = 2× input”的规则，应改写出处。
3. 套餐 / Pro 试用剩余天数等账户信息本次未核实（按规则不访问账户设置），仅作记录。

VERDICT: FIX
1. Finding 2：把 `IntegrationImportHook` 改为 `WeaveImportHook`。
2. §1 注释：1h cache write $6/M 的出处改为 PROTOCOL.md 的“1h = 2× input”规则，不要写成来自 `strict_cost.py`。
（所有数值结论均已复现或核对无误，以上两项只是文字修正。）
