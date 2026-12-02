[English](REVIEW.md) | 中文

# Langfuse Cloud RESULT.md 交叉验证（独立复核）

审核日期：2026-12-01。规则：`industry/PROTOCOL.md` + `industry/CLOUD_PROTOCOL.md`。

**结论：数字全部能复现。** 我用自己写的脚本、新的 run id 和 service name、不同的本地端口，复跑了 7 个场景，覆盖 RESULT 里最重要的 5 条发现：#14 reasoning 重复计费及其 A/B 对照、#1 重复 span、#8 1h TTL 丢失、#16 模态子计数、原生 SDK `as_type="generation"` 计 2 倍。然后我自己从 `GET /api/public/v2/observations` 读回，token 字段、成本、条数和 trace 数和 RESULT 逐项一致。RESULT §2 的 35 行表格，我也用 mock 源码里的真值和 Langfuse 自己的 Standard 价格独立重算了一遍：真值 token、真值成本、落库成本合计、倍数，0 行不一致。
需要改的只有文字：交叉引用编号有歧义，Finding 1 的 measured/inferred 标注不准，§2 的一句总述说过头了。具体见文末 VERDICT。

RESULT.md、原 agent 的脚本和 raw JSON 我都没有改。新建的文件只有本文件和 `review/` 目录。

---

## 1. 我怎么复核的

- **独立脚本**（没有 import 原 agent 的 `lf_common.py`、`run_otlp_one.py`、`run_native_sdk.py`）：
  - `review/rev_one.py`：单场景 runner。凭证只在内存里从 `~/.tracecheck-secrets/langfuse-cloud.env` 读取。OTLP/HTTP 用 `SimpleSpanProcessor`，同时挂一个 InMemory exporter，记录实际发出的 span 属性。
  - `review/rev_driver.py`：在 **46431–46433** 端口起本地 mock（原 agent 用的是 46411–46413 / 46421–46422），每个场景在独立的 `uv run --no-project` 环境里跑。之后按时间窗口分页读取 v2 observations，再按我自己发出的 OTel `traceId` 精确匹配。另外分页读取 `/api/public/models`（3 页，共 265 条），检查 health 和两个 v3 旧端点。
  - `review/rev_math.py`：从 RESULT.md 的表格里逐行解析出声称的数字，和两样东西对比：一是用 `mock_*.py` 里的 SCENARIOS 加我读回的 Standard 价格重算的真值，二是原 agent raw JSON 里每行的落库合计。
  - 证据：`review/rev_readback.json`（主跑）、`review/rev_readback_gemini.json`（Gemini 补跑）。两个文件都已去掉 projectId/orgId/`*public_key` 等字段（见 §5）。
- **新 run id**：主跑 `rev1201182953`，Gemini 补跑 `rev1201183045`。service name 和 `@observe` 名字都是 `<run id>-<场景>`。
- **版本钉死，和 RESULT 一致**：`opentelemetry-sdk==1.45.3`、`opentelemetry-exporter-otlp-proto-http==1.45.3`、`openai==3.62.0`、`opentelemetry-instrumentation-openai==0.63.1`、`anthropic==2.16.0`、`opentelemetry-instrumentation-anthropic==0.63.1`、`openinference-instrumentation-anthropic==3.3.9`、`google-genai==2.34.0`、`opentelemetry-instrumentation-google-genai==1.3b0`、`langfuse==5.2.0`。原 raw JSON 的 `packages` 字段也是这一套。
- **我产生的流量（实测）**：主跑 8 个 trace、9 条 observation；Gemini 补跑 1 个 trace、1 条 observation。合计 **19 个 billable unit**，计费口径按 <https://langfuse.com/docs/administration/billable-units.md>：traces + observations + scores + facet summaries。读 API 一共约 17 次，没有触到 30 req/min 的限额。
  - 主跑里 Gemini 那一条是我自己脚本的 bug：`genai.Client(...)` 没绑定变量，`google-genai 2.34` 抛了 `RuntimeError: Cannot send a request, as the client has been closed.`。这条留下了 1 条空 usage 的 GENERATION（`usageDetails={}`、`totalCost=None`，服务端没有编造用量）。修好脚本后单独补跑了一次。

## 2. 复跑场景：RESULT 的说法 vs 我读回的结果（全部实测）

| # | 场景 / 栈 | RESULT 的说法 | 我读回的结果 | 判定 |
|---|---|---|---|---|
| R1 | OpenAI `chat/reasoning`，`openllmetry` | 发出的属性是 `gen_ai.usage.reasoning_tokens=640`；落库 `usageDetails={reasoning_tokens:640,input:120,output:900,total:1020,input_cached_tokens:0}`，`costDetails.reasoning_tokens=0.0064`，`totalCost=$0.01555`，**1.6995×**；`inputCost+outputCost=$0.00915≠totalCost` | 发出的属性完全一样（另有 `total_tokens=1020`、`cache_read.input_tokens=0`）。读回 `usageDetails`、`costDetails`、`totalCost=0.01555`、`inputCost=0.00015`、`outputCost=0.009`、`totalUsage=1020` 和 RESULT 一字不差。0.01555/0.00915 = **1.6995×** | CONFIRMED |
| R2 | 手写 span，`gen_ai.usage.reasoning_tokens=640`，不带 `total_tokens` | `total=1660`（**1.6275×**），`$0.01555`（**1.6995×**） | `usageDetails={reasoning_tokens:640,input:120,output:900,total:1660}`，`totalUsage=1660`，`totalCost=0.01555` | CONFIRMED |
| R3 | 手写 span，规范字段 `gen_ai.usage.reasoning.output_tokens=640` | 输出里扣掉 reasoning：`output:260, output_reasoning_tokens:640, total:1020`，`$0.00915`，**1.0000×** | `usageDetails={input:120,output:260,output_reasoning_tokens:640,total:1020}`，`costDetails={input:0.00015,output:0.0026,output_reasoning_tokens:0.0064,total:0.00915}`。这一行 `inputCost+outputCost = totalCost` | CONFIRMED |
| R4 | Anthropic `create/cache_write_1h`，`openllmetry`，默认（SDK 自带 OTel 开着） | 2 个 root GENERATION，分属 2 个 trace。SDK span：`cw5m=0, cw1h=1900`，`$0.013176`；OLLM span：`cw=1900`（按 5m 计），`$0.008901`。合计 `$0.022077`，**1.6755×** | 发出 2 个 root span：`anthropic.messages.create`（scope `com.anthropic.sdk.python`，带 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`）和 `anthropic.chat`（OLLM，只有 `cache_creation.input_tokens=1900`），trace id 不同。读回：SDK span `input_cache_creation=0, _5m=0, _1h=1900`，`costDetails.input_cache_creation_1h=0.0114`（=1900×$6/M），`totalCost=0.013176`；OLLM span `input_cache_creation=1900`，`cost=0.007125`（=1900×$3.75/M），`totalCost=0.008901`。合计 0.022077，**1.6755×** | CONFIRMED |
| R5 | Anthropic `create/cache_write_mixed`，`openinference` | `cw=1900` 全按 5m 计，`$0.008901`，**0.7251×** | 发出的属性只有 `llm.token_count.prompt_details.cache_write=1900`，没有 TTL 拆分。读回 `usageDetails={input:37,output:111,total:2048,input_cache_creation:1900}`，`totalCost=0.008901`。真值 $0.012276，**0.7251×** | CONFIRMED |
| R6 | Gemini `generate/cached`，`otel-contrib@genai2` | `text.input_tokens:2006`、`text.cache_read.input_tokens:1920` 原样当用量键存下，`total=6232`（**2.7025×**），`inputUsage=5932`（**2.9571×**），成本 1.00× | 发出 `gen_ai.usage.text.input_tokens=2006`、`gen_ai.usage.text.cache_read.input_tokens=1920`。读回 `usageDetails={text.input_tokens:2006,text.cache_read.input_tokens:1920,input:86,output:300,input_cached_tokens:1920,total:6232}`，`inputUsage=5932`，`totalUsage=6232`，`totalCost=0.0033475`；`costDetails` 里没有 `text.*` 这两个键 | CONFIRMED |
| R7 | 原生 `langfuse==5.2.0`：`@observe(as_type="generation")` + `update_current_generation` + 普通 `anthropic.Anthropic`，`cache_write_1h` | 同一个 trace 里有 2 个 GENERATION（父：手写的；子：`anthropic.messages.create`，`parentObservationId` 指向父），各 `$0.013176`，合计 `$0.026352`，**2.0000×** | 发出 2 个 span，同一个 trace：scope `langfuse-sdk` 的根 span（`langfuse.observation.usage_details={"input":37,"output":111,"input_cache_creation_1h":1900}`），和 scope `com.anthropic.sdk.python` 的子 span。读回 2 个 GENERATION，子的 `parentObservationId` 有值，各 `totalCost=0.013176`，合计 0.026352，**2.0000×** | CONFIRMED |

## 3. 逐条判定

### 头部和 §1 的说法

| 说法 | 判定 | 证据 |
|---|---|---|
| Hobby：每月 50k units、30 天数据访问、2 个用户、摄取 1,000 req/min、General API 和 Observations v2 各 30 req/min、Datasets 100 req/min、Metrics v2 和 Legacy Metrics 各 100 req/day | CONFIRMED（文档） | 我重新抓了 `https://langfuse.com/pricing.md`，第 19–22、116、152–156 行逐项一致 |
| 1 unit = 1 trace / observation / score | CONFIRMED（文档），说法不全 | billable-units 文档的公式还包括 `Count of Facet Summaries`。本测试里是 0，不影响数字 |
| 用量：OTLP 33 traces + 33 obs，原生 SDK 8 traces + 11 obs（9 GENERATION + 2 SPAN），合计 85 units | CONFIRMED（查 raw） | `rev_math.py` 汇总：observation 44 条、trace 41 个。原生 SDK 的 obs 类型逐个数过，是 9 GEN + 2 SPAN |
| `GET /api/public/health` → `{"status":"OK","version":"4.91.0"}` | CONFIRMED（实测） | 两次复跑都返回同样结果 |
| `/api/public/models` 共 265 个，其中带 `reasoning_tokens` 键的 113 个，带 `1h` 键的 31 个 | CONFIRMED（实测） | 我分页取全量：265 / 113 / 31。用 Standard tier 和顶层 `prices` 两种口径统计，结果相同 |
| `claude-sonnet-4-5-20250929` 的 `matchPattern` 能匹配 `claude-sonnet-4-5`；价格 3 / 15，cache read 0.30，cache write 5m 3.75，1h 6.00，reasoning 15 | CONFIRMED（实测） | `matchPattern` 是 `(?i)^(anthropic/)?(claude-sonnet-4-5(-20250929)?|…)$`。Standard tier 价格逐键一致 |
| `gpt-5`：1.25 / 10，cached 0.125，reasoning（含非标准键 `reasoning_tokens`）10 | CONFIRMED（实测） | 一致。RESULT 没写 `gpt-5` 还有 `input_cache_creation=1.25`，不影响任何一行 |
| `gemini-2.5-pro`：1.25 / 10，cached 0.125，**没有 `reasoning_tokens` 键** | CONFIRMED（实测） | Standard tier 有 `thoughts_token_count`、`output_reasoning_tokens` 等键，确实没有 `reasoning_tokens`，也没有 `text.input_tokens` |
| v3 旧端点 `GET /api/public/traces`、`/api/public/observations` 返回 410 `LANGFUSE_V3_API_REMOVED`，引文一字不差 | CONFIRMED（实测） | 我两次请求的响应体（`message` 和 `_deprecation.message`）和原 raw JSON 逐字相同 |
| 按 32 位十六进制 OTel `traceId` 精确匹配 | CONFIRMED（实测） | v2 observation 的 `traceId` 就是 OTel trace id 的十六进制形式，我的匹配也靠它 |

### §2 表格（35 行）— CONFIRMED（独立重算），其中一句总述 WRONG（措辞）

- `rev_math.py` 输出 `rows=35 mismatches=0`，逐行核对了四样：声称的落库成本合计和 raw 合计；声称的真值 token / 真值成本和我从 mock 重算的值；声称的倍数和我算的倍数（保留 4 位小数）。几个关键值的手算：
  - Anthropic `cache_write`：37×3 + 1900×3.75 + 111×15 = **$0.008901**。`cache_read`：41×3 + 13×3.75 + 1900×0.30 + 123×15 = **$0.00258675**。`thinking`：29×3 + 800×15 = **$0.012087**。`1h`：37×3 + 1900×6 + 111×15 = **$0.013176**。`mixed`：37×3 + 400×3.75 + 1500×6 + 111×15 = **$0.012276**（单位都是 $/M）。
  - OpenAI / Gemini `cached`：86×1.25 + 1920×0.125 + 300×10 = **$0.0033475**。`reasoning` / `thinking`：120×1.25 + 900×10 = **$0.00915**。
  - 倍数：0.022077/0.013176 = 1.6755；0.021177/0.012276 = 1.7251；0.008901/0.013176 = 0.6755（−32.45%）；0.008901/0.012276 = 0.7251（−27.49%）；0.0051885/0.00258675 = 2.0058；0.01555/0.00915 = 1.6995；1660/1020 = 1.6275；6232/2306 = 2.7025；5932/2006 = 2.9571；1140/1020 = 1.1176。全对。
- 每条 observation 的 `usageDetails` 单元格，我把 raw 全部打出来逐格对过，都一致。只有一处遗漏（不算错）：§2.2 `openinference` `chat/cached` 那一行，落库的还有非标准键 `prompt_details.audio: 0` 和 `output_audio_tokens: 0`，表格没列。
- **WRONG（措辞）**：第 59 行写 "All matched observations had `usagePricingTierName="Standard"`"。实际 44 条里有 5 条是 `null`：3 条 `chat_stream_no_usage` 的 GENERATION（没有 usage），加 2 条原生 SDK 的空 `SPAN`。应改为"所有带用量的 observation"。

### Finding 1（Cloud 4.91.0 与自托管 4.88.0 行为一致；避开 #5；v3 读接口已删除）— 数字 CONFIRMED，标注要改

- "0 条带用量却未计价的 observation"：CONFIRMED（`rev_math.py`：`uncosted usage obs 0`；我自己复跑的 10 条也全部有成本）。
- "README #1/#8/#14/#16 在 Cloud 上原样复现"：Cloud 这一侧 CONFIRMED（R1–R6）。但"和自托管 4.88.0 一致"是拿 README 的记录比的，这次没有重跑自托管。"避开 #5"也是推断：#5 是自托管全新安装时 worker 和迁移抢跑，Cloud 用户根本碰不到这个条件。这两句应标 **[inferred]**，不该整条标 [measured]。

### Finding 2（README #14：OpenAI reasoning 被重复计费 1.6995×）— CONFIRMED（R1、R2、R3 复跑）

- 重复计费、`inputCost+outputCost ≠ totalCost`、带 `total_tokens` 时 total 保持 1020 而不带时变成 1660、规范字段能正确扣减：全部复现。
- Gemini `openllmetry` 那一行：没有复跑，raw 是 `output:900, reasoning_tokens:640`、`$0.00915`。我读回的价格表确认 `gemini-2.5-pro` 没有 `reasoning_tokens` 键，所以数据和"因为价格表没有这个键才碰巧 1.00×"的解释相符。但 "solely because" 是对机制的推断，建议这半句标 [inferred]。

### Finding 3（README #16：模态子计数把 total 放大到 2.7025×）— CONFIRMED（R6 复跑）

- `generate/cached` 复现。`inputUsage=5932` 是把 `input`、`input_cached_tokens`、`text.input_tokens`、`text.cache_read.input_tokens` 四个键加在一起（86+1920+2006+1920），和 RESULT 的解释一致。
- `generate/thinking`（1140 / 240）没有复跑，查 raw 属实：`text.input_tokens:120` 被加进了 total。
- 成本 1.00× 的原因：我读回的 `costDetails` 里确实没有 `text.*` 键，价格表里也没有这两个键。CONFIRMED。

### Finding 4（有 SDK 私有 TTL 属性时，1h 和混合缓存计价准确）— CONFIRMED（R4、R5、R7 复跑）

- SDK span 上 `input_cache_creation` 被清零，按 `_5m`/`_1h` 分开计价（1900×$6/M = 0.0114）：复现。
- OpenInference 丢掉 TTL、按 5m 计（R5，0.7251×）：复现。`openllmetry` 关掉 SDK 自带 OTel 的那一行（0.6755×）我没有复跑；不过 R4 里那条 OLLM span 同样只有 `input_cache_creation=1900`，按 $3.75/M 计价，和这一行是同一个机制。

### Finding 5（README #1 重复 span；原生 SDK `as_type="generation"` 计 2 倍）— CONFIRMED（R4、R7 复跑 + 源码）

- OTLP + OpenLLMetry：2 个 root GENERATION 分属 2 个 trace，复现。"每次调用 4 个 unit 而不是 2 个"是按 billable-units 公式（2 traces + 2 obs）推出来的，和 raw 计数一致。
- 原生 SDK：R7 复现了 2.0000×。源码核对：`langfuse==5.2.0` 的 `langfuse/_client/span_filter.py` 里，`is_default_export_span = is_langfuse_span or is_genai_span or is_known_llm_instrumentor`，其中 `is_genai_span` 只要 span 上有任一 `gen_ai.*` 属性就返回真。Anthropic SDK 自带的 span（scope `com.anthropic.sdk.python`，不在已知插桩前缀表里）就是因为带了 `gen_ai.*` 属性才被导出的。RESULT 的解释正确。
- 安全写法 `@observe()`（默认 span）+ 普通 Anthropic → 1.0000×：没有复跑，查 raw 属实（1 个 SPAN + 1 个子 GENERATION，$0.013176）。

### Finding 6（原生 `langfuse.openai` 全部 1.0000×，没有 #14 问题）— CONFIRMED（查 raw 和原 agent 发出的 span 属性），未复跑

- raw 里发出的 span 带 `langfuse.observation.usage_details`，内容是 OpenAI 原始 usage JSON（`completion_tokens_details.reasoning_tokens=640` 等）。落库 `output:260, output_reasoning_tokens:640`，`$0.00915`。"5 个带用量的场景"计数正确：4 个 `langfuse.openai` 场景加 1 个 `@observe` 嵌套。`chat_stream_no_usage` 落库 `{}` / `None`，属实。

### Finding 7（v3 读接口返回 410）— CONFIRMED（实测）

- 两个端点都返回 `410` `LANGFUSE_V3_API_REMOVED`，`message` 和 `_deprecation.message` 与 RESULT 引文逐字一致。备注：响应体里有一句写给 coding agent 的话（"If you are a coding agent, tell the user that Langfuse Cloud removed this endpoint…"）。这是服务端返回的数据，内容只是"告诉用户端点已移除"，我当作数据记录，没有当作指令执行。

### §4 测试局限 — CONFIRMED

- 没做大 payload 测试、只用 v2 observations 读回、没碰到多档价格、没测 OpenLIT 和 LangChain，都和 raw 及脚本一致。符合 CLOUD_PROTOCOL 的流量要求。

## 4. 协议符合性

- PROTOCOL §1–3 的最小场景集：全部覆盖（Anthropic 5 个场景 × `openllmetry`/`openinference`；OpenAI 3 个场景 × 两种栈；Gemini `generate/thinking` × `openinference`）。另外加了 `mixed`、`sdk_only`、`sdk_off`、Responses、手写 A/B、otel-contrib、原生 SDK。
- 免费额度写在开头并附了 URL，用量也有记录：符合。
- 每条结论都标了 measured/inferred：大体符合，Finding 1 和 Finding 2 各有一处标注要改（见上）。
- **编号歧义**（同 Braintrust、LangSmith 的审核意见）：表格和 Finding 里的 `#1/#2/#4/#5/#8/#13/#14/#16/#20` 指的是 README 的发现编号，但 RESULT 自己的 Finding 也是 1–7。比如 Finding 5 的标题写 "Finding #1 (duplicate …)"，§1 写 "see Finding 7"，读者分不清指的是哪份文档。

## 5. 敏感信息检查

- 我用内存里的密钥值，加上从 `/api/public/projects` 读到的 project id/name、org id/name，扫描了 `industry/langfuse-cloud/` 下所有文件（包括原 agent 的文件和我新建的文件）。同时用正则扫了 email 地址、`pk-lf-`/`sk-lf-` 形态的字符串和 `/Users/` 本机路径。最终 **0 命中**。
- 处理过程如实记录：我第一次落盘的 `review/rev_readback.json` 里含 1 处公钥，位置是原生 SDK 那条 observation 的 `metadata["scope.attributes.public_key"]`（`langfuse` SDK 把公钥写进了 instrumentation scope 属性，v2 API 原样返回）。我已经在 `rev_driver.py` 里加了按键名后缀和 `pk-lf-`/`sk-lf-` 正则的脱敏，对两个 JSON 重新脱敏，复扫 0 命中。原 agent 的 `redact_record` 本来就会删除以 `public_key` 结尾的键，所以它的 raw JSON 是干净的。

---

VERDICT: FIX — 只改文字，数字不用改：1) RESULT 里指向 README 的编号统一加 "README" 前缀（例如 "README #1"、"README #14"），和本文 Finding 1–7 区分开；Finding 5 标题里的 "Finding #1" 改为 "README #1"。2) Finding 1 中"与自托管 4.88.0 原样一致"和"避开 #5"两句改标 [inferred]（自托管没有重跑，#5 的触发条件在 Cloud 上不存在）；"0 条未计价"保留 [measured]。3) 第 59 行 "All matched observations had `usagePricingTierName="Standard"`" 改为"所有带用量的 observation"（44 条里有 5 条是 `null`）。4) 建议：Finding 2 里 "solely because `gemini-2.5-pro` lacks a `reasoning_tokens` key" 这半句标 [inferred]；免费额度那段的 unit 定义补上 facet summaries；§2.2 `openinference` `chat/cached` 一行补上落库的非标准键 `prompt_details.audio`。
