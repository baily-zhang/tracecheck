[English](REVIEW.md) | 中文

# Braintrust Cloud RESULT.md 交叉验证（独立复核）

审核日期：2026-12-01。规则：`industry/PROTOCOL.md` + `industry/CLOUD_PROTOCOL.md`。`RESULT.md` 未改动。

结论先说：**数字全部能复现**。我用自己写的 worker 和编排脚本（不复用原作者的 `run_otlp_one.py` / `run_native_one.py` / `test_*.py` / `analyze.py`），用新的 run id `rv182129`、新的 service 名 `rv182129-<slug>`，复跑了 11 个场景，覆盖 RESULT 的 Finding 1–4、6–8。然后自己用 BTQL（`shape => 'spans'` 和 `'summary'`）和 REST `/v1/project_logs/{id}/fetch` 读回结果。token 字段、`estimated_cost()`、summary 汇总、行数、父子结构都和 RESULT 一致。§2 表格的真值和比率我也按 mock 用量手算了一遍，全部一致。
要改的只有文字：Finding 3 标题里的倍数区间和它自己的表格对不上；还有一处推断被标成了实测；另外一些交叉引用编号有歧义。

---

## 0. 复核方法与用量

- **脚本（均为新写）**：`review_worker.py`（在原作者已建好的 4 个 `/tmp/ind-braintrust-*-venv` 里各跑一次调用，自己搭 TracerProvider / OTLP exporter / `init_logger`）、`review_rerun.py`（起 mock、调 worker、BTQL/REST 读回、独立真值）。
- **端口**：mock 用 46071（Anthropic）和 46072（OpenAI），在分配区间 46050–46099 内。没用 Docker。
- **版本**（`uv pip list` 实测，与 RESULT §1 一致）：`anthropic 2.16.0`、`openai 3.61.0`、`google-genai 3.6.1`、`opentelemetry-sdk 1.45.3`、`opentelemetry-instrumentation-anthropic/openai 0.63.1`、`openinference-instrumentation-anthropic 3.3.9` / `-openai 0.1.77`、`openlit 1.45.0`、`braintrust 0.54.0`。
- **读回完整性**：按 `root_span_id IN (...)` 读回 22 行、13 条 trace。另按时间窗 `created >= 2026-12-01T23:21:24Z` 查也是 22 行、13 条 trace，窗口里没有多出不属于我的 trace。REST fetch 返回 HTTP 200，最近 30 条里有 22 条是我的。
- **我的用量**：一共发了两轮，每轮 22 行、13 条 trace。第一轮已经写入，但读回时 BTQL 超时（`TimeoutError`，没有保存结果）。我加了重试后用新 run id 重发了一轮。合计 **44 行、26 条 trace**，约 0.1 MB，不到免费额度的 0.01%。
- **证据文件**：`review_run.log`（读回明细）、`review_raw.json`（脱敏后的 BTQL 原始行）、`review_sent.json`（发送端 span 和 usage 属性）。

---

## 1. 逐条结论

### 免费额度（RESULT 顶部）— CONFIRMED
2026-12-01 重新抓了 <https://www.braintrust.dev/pricing>：Starter 计划 $0/月，含 1 GB 处理数据（超出 $4/GB）、10k scores（超出 $2.50/1k）、10 个 Braintrust credits、14 天保留期，用户、项目等数量不限。与 RESULT 一致。

### 用量计数（78 traces / 118 rows）— CONFIRMED（独立实测）
我对项目做了一次全量 BTQL 计数：`count(1)=162`、`count_distinct(root_span_id)=104`。减去我自己两轮的 44 行、26 条 trace，得到 **118 行、78 条 trace**，与 RESULT 完全一致。`created < 23:00Z` 只有 1 行 `llm`，就是 smoke probe。
raw JSON 里的数也对得上：`total_queried_roots=72`（54+18），`total_retrieved_spans=108`（61+11+36）。follow-up 是 9 行、5 条 trace。OTLP 属性字节数从 `raw_sent.json` 重算为 608,861，一致。

### 价格表（§1）— CONFIRMED
用我自己读回的 `estimated_cost_breakdown()` 反推单价：
- claude-sonnet-4-5：输入 0.005811/1937 = $3.00/M，缓存读 0.00057/1900 = $0.30/M，5m 写 0.0015/400 = $3.75/M，1h 写 0.009/1500 = $6.00/M，输出 0.001665/111 = $15.00/M；
- gpt-5：输入 0.00015/120 = $1.25/M，输出 0.009/900 = $10.00/M。

gemini-2.5-pro 这次没有复跑，只核对了 raw JSON。另外，RESULT 注明 PROTOCOL 里写的是 Sonnet 5.5（$2/$10），而 mock 请求的是 `claude-sonnet-4-5`。按 PROTOCOL"用后端自己的价目表"这条规则，这样处理是合规的。

### 真值与比率计算（§2 全表）— CONFIRMED
mock 用量已对照 `mock_anthropic.py` / `mock_openai.py` / `mock_gemini.py` 源码核实。手算结果（单位：百万分之一美元）：
- Anthropic：cache_write 111+7125+1665 = **8901**；cache_read 123+570+48.75+1845 = **2586.75**；thinking 87+12000 = **12087**；cw_1h 111+11400+1665 = **13176**；mixed 111+1500+9000+1665 = **12276**。
- OpenAI/Gemini：cached 107.5+240+3000 = **3347.5**；reasoning/thinking 150+9000 = **9150**。
- 抽查的错误路径：
  - SDK span 不认 cache_write：1937×3+1665 = 7476 → 0.8399× / 0.5674× / 0.6090×；
  - SDK cache_read 少了 cw：54×3+570+1845 = 2577 → 0.9962×；
  - OLLM 流式 +1：2601.75 → 1.0058×；
  - OpenLIT 截断为 0：cw 情形 7125+1665 = 8790，cr 情形 570+48.75+1845 = 2463.75 → 0.9524×；
  - 双份合计：16377 → 1.8399× / 1.2429× / 1.3341×；5163.75 → 1.9962×；5178.75 → 2.0020×；16266 → 1.8274× / 1.2345×；5040.75 → 1.9487×；
  - OpenLIT 伪造用量：4359×1.25+50 = 5498.75 → 1.6426×；
  - OpenLIT 丢 thoughts：150+2600 = 2750 → 0.3005×。

全部与表格一致，没发现算错的行。我另外跑了一遍原作者的 `analyze.py --compact`，66 行输出和 §2 表格逐行一致。

### Finding 1（OTLP 不认规范名 `cache_write.input_tokens` 和 SDK 私有 TTL 属性）— CONFIRMED
- 复跑 `sdk-cw`：0.007476 / 0.008901 = **0.8399×**。
- 复跑 `sdk-cwmix`：0.007476 / 0.012276 = **0.6090×**。
- 两条 span 的 metadata 里原样保留了 `gen_ai.usage.cache_write.input_tokens=1900`；cwmix 还保留了 `anthropic.usage.cache_creation.ephemeral_5m_input_tokens=400` 和 `ephemeral_1h_input_tokens=1500`。但 metrics 里只有 `prompt_tokens=1937 / prompt_cached_tokens=0 / completion_tokens=111`，breakdown 把 1937 个 token 全部算成 `promptUncachedTokens`。
- 规范核对：OTel GenAI registry（`semantic-conventions-genai` main 分支）里定义的是 `gen_ai.usage.cache_write.input_tokens`，没有 `cache_creation`。而 Braintrust 自己的属性映射文档（`/integrations/sdk-integrations/opentelemetry/attributes`）只列了 `gen_ai.usage.cache_creation.input_tokens → metrics.prompt_cache_creation_tokens`。所以 RESULT 对"哪个才是规范名"的判断是对的，"反向兼容"这个结论成立，与 README #24 的描述一致。
- `sdk-cw1h`（0.5674×）这次没有复跑。它和 cwmix 是同一条映射路径，从 cwmix 的读回可以直接推出来。

### Finding 2（原生 SDK 在 20 个带 usage 的场景里都是 1.0000×）— CONFIRMED（抽样复跑）
- `nat-cwmix`：llm span 的 `prompt_cache_creation_5m_tokens=400`、`1h=1500`，breakdown 里 5m 计 $0.0015、1h 计 $0.009，合计 **$0.012276 = 1.0000×**。
- `nat-str-cw1h`（流式）：span 名 `anthropic.messages.stream`，`1h=1900`，**$0.013176 = 1.0000×**。说明 `message_start` 里的 TTL 拆分在流式下被保留了。
- 计数核对：主矩阵 18 + follow-up 流式 3 = 21，减去无 usage 的 1 个，正好 20。
- OpenAI 和 Gemini 的原生场景没有复跑，只核对了 raw JSON（`analyze.py` 输出都是 1.0000×）。
- 补充观察（不影响结论，可选补进 RESULT）：原生 TTL 拆分路径**不写** `metrics.prompt_cache_creation_tokens`，summary 里这一项是 0，cache 写入只出现在 5m/1h 两个字段里。OTLP 路径则只写 `prompt_cache_creation_tokens`。这和 Finding 6 一样是字段分裂：只按 `prompt_cache_creation_tokens` 求和的看板会漏掉原生 SDK 的缓存写入。这一点是根据实测字段推断的。

### Finding 3（任何拓扑都不去重）— 现象 CONFIRMED，标题和首段区间 WRONG
- 双根，复跑 `ollm-cr`：2 条 trace，每条 summary 都是 `llm_calls=1`，合计 0.00258675 + 0.002577 = **1.9962×**。
- 兄弟节点，复跑 `ollm-cr-outer`：1 个 task root 下挂 2 条 llm。summary 为 `llm_calls=2, prompt_tokens=3908, completion_tokens=246, estimated_cost=0.00516375`，与 RESULT 逐字一致。
- 原生 + OTLP 混用，复跑 `nat-plus-otlp`：原生子 span 0.00258675，加上另一条独立的 SDK OTel root 0.002577，合计 **1.9962×**。
- 父子嵌套（OpenLIT）没有复跑。raw JSON 显示 `anthropic.messages.create` 的 `span_parents` 是 `chat claude-sonnet-4-5`，和描述相符。
- **WRONG**：标题写"doubling cost to `1.83×–2.00×`"，双根那条写"summing to `1.8399×–2.0020×`"。但 §2.1 自己的表格里，双根 cw1h 是 **1.2429×**，cwmix 是 **1.3341×**，OpenLIT 嵌套 cw1h 是 **1.2345×**，都在 OTLP 1h 少算的基础上又翻了一倍。相对真值，正确区间应为 **1.23×–2.00×**；或者改成"相对单条 span 的成本恒为约 2×"。
- **标签问题**：混用那一条结尾写"unless `ANTHROPIC_OPEN_TELEMETRY=false` is set"，但原生加 OTLP 且关闭 SDK OTel 的组合并没有测过，只在 OpenLLMetry 的 nootel 对照组里测过。这句应标为 **(inferred)**，或者补一个探针。

### Finding 4（OTLP 1h 缓存写入一律少算）— CONFIRMED
- 复跑 `oinf-cw1h`：`prompt_cache_creation_tokens=1900`，按 5m 档计 0.007125，合计 **$0.008901 = 0.6755×**。
- sdk 路径（0.5674× 这一类）复跑见 Finding 1。
- 引擎本身支持两档 TTL 计价，已由 `nat-cwmix` 和 `nat-str-cw1h` 的 breakdown 证实。

### Finding 5（OpenInference 一等支持）— CONFIRMED（部分）
- `oinf-cw1h` 读回证实 `llm.token_count.prompt_details.cache_write` 被映射成了 `prompt_cache_creation_tokens`，Braintrust 文档也列了这条映射。
- 和 Laminar、Opik 等的对比引自 README #29/#36，编号核对无误。
- 文字问题：括号里的 "Finding #8" / "Finding #13" 指的是 **README** 的 #8（1h TTL）和 #13，但 RESULT 自己也有 Finding 8（日志行），容易看错。

### Finding 6（OpenLLMetry 的 reasoning 存在 `metrics.reasoning_tokens`）— CONFIRMED
- 复跑 `ollm-oai-reas`：span 上是 `reasoning_tokens=640`，没有 `completion_reasoning_tokens` 这个键。summary 里 `completion_reasoning_tokens=0`、`reasoning_tokens=640`，成本 **$0.00915 = 1.0000×**。
- 小问题：§2.2 `responses/reasoning` 行和 §2.3 `generate/thinking`（openllmetry）行写的是"`completion_reasoning_tokens=0`"。实测 span 层**没有这个键**，0 只出现在 summary 里。Finding 6 正文的写法（unset，summary 为 0）是准确的，建议表格统一成同样的说法。

### Finding 7（OpenLIT 不含缓存的 input 被截断为 0）— CONFIRMED
复跑 `olit-nootel-cr`：
- `prompt_tokens=41`、`cached=1900`、`cache_creation=13`、`tokens=164`；
- `metrics.cost=0.00258675`，来自 `gen_ai.usage.cost`；
- `estimated_cost=0.00246375`，即 **0.9524×**；
- breakdown 里没有 `promptUncachedTokens` 这一项，说明截断为 0。

与 RESULT 一致。其中 `max(0, 41-1900-13)` 是根据 breakdown 推断出的机制，读回结果与此相符。

### Finding 8（流式 span event 被存成单独的 `log` 行）— CONFIRMED
- 复跑 `ollm-oai-nousg`：1 条 llm span 加 4 条 `gen_ai.content.completion.chunk` 的 `log` 行，共 5 行。log 行 `is_root=true`、metrics 为空、`ec=None`。summary 是 `llm_calls=1`、`estimated_cost=None`，没有被这些行干扰。
- 补充：Braintrust 文档明确写了"OpenTelemetry span events … are also stored as separate log rows"。这是官方设计行为，不是缺陷。建议 RESULT 引用这句文档，避免读者当成 bug。

### 其他（§1 / §4）
- "首次 OTLP 写入自动创建项目"：这次无法复核，项目已存在，查到名为 `tracecheck` 的项目只有 1 个；RESULT 也没有存档证据。建议标 (inferred) 或注明来源。
- Finding 2 末尾"与 OpenLIT / Grafana agento11y 不同，安装不冲突"：braintrust 这边是实测；拿来对比的另外两家是引用其他目录的结论，建议注明出处。
- 泄露检查：`industry/braintrust/` 下所有文件（含原作者的 RESULT.md、raw JSON、脚本，以及我新写的文件）都扫了一遍：API key 0 处、org 名 0 处、邮箱 0 处、本机路径 0 处。raw JSON 里的 UUID 只出现在 row `id` 字段（原生 SDK 的行 id），没有 project_id / org_id 字段。

---

## 2. 需要修改的地方

1. **Finding 3 标题和首段**：把 "`1.83×–2.00×`" / "`1.8399×–2.0020×`" 改为相对真值 **`1.23×–2.00×`**（cw1h / cwmix / OpenLIT cw1h 分别为 1.2429× / 1.3341× / 1.2345×）；或者改写为"相对单条 span 成本约为 2×"。
2. **Finding 3 混用那一条**："unless `ANTHROPIC_OPEN_TELEMETRY=false` is set" 改标 **(inferred)**，或者补测原生加 OTLP 且 SDK OTel 关闭的组合。
3. **交叉引用编号**：所有指向 README 的编号（表格里的 #2/#4/#13/#18/#19/#25，Finding 5 里的 "Finding #8/#13"）统一写成 "README #N"，避免和 RESULT 自己的 Finding 1–8 混淆。
4. **可选（Nits）**：
   - §2.2 和 §2.3 中 OLLM reasoning 行，把 "`completion_reasoning_tokens=0`" 改为"span 层没有这个键（summary 为 0）"；
   - Finding 8 引用官方文档里"span event 存为 log 行"的说明；
   - 补一句原生 TTL 拆分路径不写 `prompt_cache_creation_tokens` 的观察；
   - §1 "自动创建项目"标注来源或改为 inferred。

VERDICT: FIX — 1) Finding 3 的倍数区间改为 1.23×–2.00×（或改写成"相对单 span 约 2×"）；2) Finding 3 中 `ANTHROPIC_OPEN_TELEMETRY=false` 那句改标 inferred；3) 指向 README 的编号统一加 "README" 前缀。
