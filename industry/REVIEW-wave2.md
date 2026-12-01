# 第二轮行业测试审核（wave 2）：litellm / grafana-cloud / openobserve / clickstack / helicone / openlit-platform

审核日期：2026-12-01。审核方式：只读通读 `PROTOCOL.md`、根目录 `README.md`、6 个目录的 `RESULT.md`、脚本和原始数据；对照已安装包或上游源码；每个已完成的服务至少复跑 1 个关键场景。

复跑环境：容器名 `rev-<服务>-*`，宿主机端口 43500–43999。所有驱动脚本都是复制到 `/tmp/rev-wave2/<服务>/` 后改了端口的副本，仓库里的已有文件一个都没改。原始复跑数据在 `/tmp/rev-wave2/` 下。镜像与原报告一致，digest 逐个核对过：
- `openobserve/openobserve:v1.2.0`（`sha256:896361d5…`）
- `clickhouse/clickstack-all-in-one:2.47.0`（`sha256:fba5495c…`）
- `ghcr.io/openlit/openlit:latest`（`sha256:ccbd4883…`，即 2.2.0）
- `clickhouse/clickhouse-server:24.4.1`、`nats:2.10-alpine`

Python 包版本：`litellm[proxy]==1.111.1`，`openlit==1.45.0`（用 override 装在 anthropic 2.15.0 / openai 3.61.0 / google-genai 3.6.1 上）。Helicone 用的是上游仓库同一个提交 `9254d10e5f11`（它也仍是当前 `main` 的最新提交）。

复跑结束后已删除所有 `rev-*` 容器、卷、网络和我拉的镜像，后台进程已全部停止。只剩原有的 `lgtm` 容器和 9 个原有镜像。

**复跑没做到的部分**：LiteLLM 带 Postgres 的 SpendLogs 落库需要 `prisma generate`，这一步没有获得执行许可，所以 **SpendLogs 的数字没有独立复跑**。LiteLLM 只复跑了不依赖数据库的部分（OTel span 上的 token 和成本、路由、上游请求），另外从源码和 wheel 核对了 prisma 问题。Helicone 没有重建整套栈，复跑的是它的 usage 解析器和计价函数本身（见第 5 节）。

---

## 1. LiteLLM Proxy（1.111.1）

**VERDICT: FIX**

### 复跑（实测，无数据库模式，13 个场景）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| Anthropic `/v1/messages`：cache_write / 1h / mixed / stream_cumulative / thinking | OTel `gen_ai.cost.total_cost` 依次为 $0.008901 / $0.013176 / $0.012276 / $0.00258675 / $0.012087 | 完全相同；token 1937/111、1954/123、29/800 | ✅ |
| 同上：OTel 字段 | 只有 `input/output/total`，`gen_ai.system=""` | 只有 `gen_ai.usage.{input,output,total}_tokens`，`gen_ai.system=""` | ✅ |
| `cache_write` 的成本字段是否重叠 | `input_cost` 0.007236 已包含 `cache_creation_cost` 0.007125 | 完全相同 | ✅ |
| OpenAI `chat/cached`、`responses/reasoning` | $0.0033475、$0.00915 | 相同 | ✅ |
| OpenAI `chat_stream_no_usage/cached` | 代理替上游补上 `include_usage`，成本对 | mock 实际收到 `stream_options: {"include_usage": true}`，OTel 成本 $0.0033475 | ✅ |
| Gemini 原生，SDK 默认配置 | `405 Method Not Allowed` | `ClientError: 405 None. {'detail': 'Method Not Allowed'}`；代理日志 `POST /v1/models/gemini-2.5-pro:generateContent 405`；google-genai 3.6.1 源码 `GOOGLE_AI_API_DEFAULT_VERSION = 'v1'` | ✅ |
| Gemini 原生 `v1beta` 非流式 / 流式 cached / 流式 thinking | 非流式 $0.0033475；流式 OTel 成本 0，`llm.is_streaming="False"` | 非流式 $0.0033475；两个流式场景 `gen_ai.cost.*` 全部为 0.0，token 2006/300、120/900 正确，`llm.is_streaming="False"` | ✅ |
| Gemini 经 OpenAI 兼容接口流式 | $0.0033475 | $0.0033475，`llm.is_streaming="True"` | ✅ |
| 根因源码 | `gemini_passthrough_logging_handler.py:338` 直接调 `completion_cost`；`opentelemetry.py` 只读 `cost_breakdown` | 已核对，行号一致 | ✅ |
| 发现 #7 prisma | prisma 0.15.0 没有 `prisma.builder` | `litellm/proxy/db/prisma_engine.py:71` 是 `from prisma.builder import dumps`；prisma 0.15.0 的 wheel 里只有 `prisma/_builder.py` | ✅（源码 + wheel 核对，没有复跑启动崩溃） |

### 问题与修改建议

1. **发现 #6（`request_id` 重复导致 SpendLogs 丢记录）是 mock 造成的，不应列为发现。** `mock_gemini.py` 固定返回 `"responseId": "mock-resp"`。agy 自己也知道这一点：`run_db_exact.py` 专门把复用这个 ID 的 Gemini 场景拆出来，逐个清表再跑。真实的 Gemini 和 Anthropic 响应 ID 都是唯一的。"主键冲突时静默丢弃"这个行为本身成立：`schema.prisma` 里 SpendLogs 的 `request_id String @id`。但触发条件是上游返回重复 ID，很少见。
   → 降为"附注 / 边缘情况"，标题写明"仅在上游复用响应 ID 时（本测试的 mock 就是这样）"；不要放进对外结论。
2. **发现 #7 要写准是哪个 extra。** `litellm[proxy]` 本身**不依赖** prisma；`prisma>=0.11.0,<1.0` 声明在 `extra-proxy` 里（METADATA 第 37 行）。正文"使用 uv/pip 安装最新版 `litellm[proxy]` + `prisma`"会让读者以为是 `[proxy]` 带进来的。
   → 改为"按文档另装 `prisma`（或装 `litellm[extra-proxy]`）时，会解析到 0.15.0，而 LiteLLM 代码仍 `import prisma.builder`（源码 + wheel 核对；启动崩溃为原报告实测）"。官方 Docker 镜像里 prisma 钉的是哪个版本没有核对，对外不要说"带数据库启动必崩"。
3. **发现 #4（客户端与网关同时导出，2×–3×）是部署配置问题，不是 LiteLLM 的缺陷。** "同一个收集器里 span 数是几倍"是实测的；"后端成本翻倍、变三倍"没有接 Phoenix/Langfuse，是推断（局限 3 已经写了）。另外，LiteLLM 的 span 和客户端 span 在同一条 trace 里，会不会被重复计算取决于后端：MLflow 会对父子 span 做 trace 级去重（wave 1），Phoenix/Langfuse 不会。
   → 标题加"当客户端插桩和网关 OTel 回调同时开启并发往同一后端时"，影响部分标"推断"，并引用 wave 1 的 MLflow 结论。
4. **发现 #1 补一句影响范围。** 只有 Gemini **原生流式**接口的 OTel span 成本为 0，SpendLogs 正确（原报告实测，我没有复跑）。用 LiteLLM 自带看板或 SpendLogs 的人不受影响，只影响拿 LiteLLM OTel span 算成本的下游。
5. 其余数字已核对无误：35/35（36 个场景中有 1 个是 405），各项成本都能由单价算出来，比如 37×3 + 1900×6 + 111×15 = 13,176 → $0.013176。

### 和 README 的关系

- 不矛盾。
- 发现 #5（网关替上游补 `include_usage`）是 README #13 的一个**网关层解法**，同时也说明了"网关有数、客户端为 0"的口径分裂，值得写进 #13。
- LiteLLM 读原始响应做计价，所以 1h 缓存算对。这和 README #8 的规范缺口不冲突：缺口在 OTel 字段层，LiteLLM 发出的 OTel span 同样没有 TTL 字段。
- 发现 #3 的 `gen_ai.usage.cache_creation.input_tokens`（opt-in 模式）和 README #3 是同一类非规范字段名。

---

## 2. Grafana Cloud AI Observability

**VERDICT: REDO（未完成：`industry/grafana-cloud/` 是空目录，没有 RESULT.md，也没有脚本）**

- 没有可审核的内容。按 PROTOCOL："If the service cannot run without an account, stop and say so." Grafana Cloud 必须注册账号，按规则本来就不能测。正确的做法是写一份简短的 RESULT.md 说明"需要账号，未测"，而不是留一个空目录。
- 建议：补一份 RESULT.md，写明三点：
  1. 未测的原因；
  2. 能间接说明的部分，即 OpenLIT SDK 层的问题（README #17/#18/#19 与本轮 openlit-platform 的 Gemini thinking 漏计），全部标"推断：Grafana Cloud AI Observability 基于 OpenLIT"；
  3. Grafana Cloud 后端自己怎么计价、怎么去重、接收上限多少，全部未知。
- 在此之前，对外**不要**说任何关于 Grafana Cloud 的实测结论。

---

## 3. OpenObserve（v1.2.0）

**VERDICT: FIX**（复跑数字全部一致，只需修一处表格错误和几处措辞）

### 复跑（实测）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| Anthropic × OpenLLMetry `cache_write`、`cache_write_1h` | 各 2 span，3874/0/1900/222/4096，$0.016377 | 完全相同；单 span 分别为 `anthropic.chat` $0.008901、`anthropic.messages.create` $0.007476 | ✅ |
| Anthropic × OpenInference `cache_write`、`cache_write_1h` | 1 span，$0.008901 | 相同 | ✅ |
| 只有 SDK 自带 span，`cache_write` | `cache_write` 存成字符串 `"1900"`，$0.007476 | 相同 | ✅ |
| 合成对照 B1 / B2 / B3 / B8 | $0.007476 / $0.008901 / $0.007476 / $0.00246375（`net_cache_impact` −0.00049575） | 全部相同 | ✅ |
| 合成对照 C2 / C4 | C2：0/0/0，成本 `-0.0`；C4：input 0、output 0，但 total 1804、成本 0.0022725 | 相同 | ✅ |
| OpenAI × OpenInference `chat_stream_no_usage/cached` | 存成 1802/2/1804，$0.0022725，没有估算标记 | 相同；列出了存下的全部 41 个字段，没有任何估算标记（`flags=1` 是 W3C trace flags） | ✅ |
| OpenInference 10 × 250 KiB，gRPC，Batch | 10/10 | 10/10 | ✅ |
| gRPC 精确边界 | 33,554,433 B → `OUT_OF_RANGE ... found 33554433 bytes, the limit is: 33554432 bytes` | 逐字相同；33,554,432 B 通过；服务端没有记录这次拒绝的日志行 | ✅ |

### 问题与修改建议

1. **表 2.1 里 `chat_stream_no_usage/cached` 的"真值成本 $0（无 usage）"是错的。** 调用实际发生了，provider 照样收费。按协议，真值是 mock 定义的 2006（其中缓存 1920）/ 300，即 **$0.0033475**。"API 没返回 usage"说的是可观测性的输入，不是真值。
   → 真值列改为 $0.0033475，倍率写 **0.679×**，并说明：估算按未缓存全价计输入，但输出只算到 2 个 token。
2. **估算准确度的说法要加限定。** OpenObserve 用 o200k 分词器数 prompt 正文，1802 和 tiktoken 完全一致，这一点是实测。但 mock 的回复正文只有 "mock reply"（2 个 token），它声称的 300 个输出 token 并不存在于正文中，所以输出被低估是 mock 造成的。在真实流量下，估算的输出接近实际，输入按全价计，缓存命中的调用会**多算**。
   → 发现 4 的"关键风险"里把这两种情况分开写。另外建议补一句对比：OpenObserve 用真实分词器，比 OpenLIT 的"字符数 ÷ 2"（README #19，2.42×）准得多；它的问题是"没有估算标记、看不到缓存"，不是"数字离谱"。
3. **发现 1 的 B3 根因是推断，已标"推断"，但说法过于具体**（"在 `.`→`_` 扁平化之前按原始属性名查找，只查了两个名字"）。OpenObserve 是开源的，建议引用源码，或者改成"现象：下划线旧名被归一化到数值列，却没有按缓存写入价计价，原因未查"。
4. **发现 1 的影响要写全。** Anthropic 官方 Python 和 TypeScript SDK 自带的 span 都用规范名 `cache_write`。所以单用 SDK 自带 tracing（这正是 README #1 推荐用来去重的方案：`ANTHROPIC_OPEN_TELEMETRY` 保持开启、不装第三方插桩）在 OpenObserve 上会稳定少算 16%。这一点值得写进"影响"。
5. 小问题：发现 8 的"无冷启动价格表竞态"只启动了一次，样本量是 1，建议写"本次启动未出现"。

### 和 README 的关系

- 不矛盾。和 README #3 方向**相反**：Phoenix/Langfuse 兼容 OpenLLMetry 的非规范名，严格解析器只认规范名；OpenObserve 认非规范名，却**不认规范名**。这是新信息，建议写进 README #3。
- 不受 #14、#16 影响（实测）。
- 1h 缓存的结果与 #8 一致。
- 估算行为是 #13、#19 的后端版本。
- 接收上限（gRPC 32 MiB / HTTP 200 MiB）比 #21 宽松，但超限时整批丢弃、服务端没有日志，这一点与 #21/#22 一致。

---

## 4. ClickStack / HyperDX（2.47.0）

**VERDICT: FIX**（复跑数字全部一致，需要修改的是证据性质的标注和几处措辞）

### 复跑（实测）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| 不设任何环境变量启动 | 启动日志宣称监听 4317/4318，实际没有监听；`curl: (52) Empty reply` | 横幅原文相同；容器内监听端口里**没有 4317/4318**（netstat 和 `/proc/net/tcp` 一致）；`effective.yaml` 中 `traces.receivers: [nop]`；宿主机 `Empty reply from server`，容器内 `Connection refused`；发 1 个 span，ClickHouse 里 0 行 | ✅ |
| 只设 `INGESTION_API_KEY`，请求不带 Authorization | HTTP 200，数据入库 | HTTP 200 `{"partialSuccess":{}}`，有 1 行入库；收集器没有 auth 扩展 | ✅ |
| `/llm` 前端产物里的键列表 | `cacheWrite` 只认 `gen_ai.usage.cache_creation_input_tokens`、`llm.token_count.prompt_details.cache_write` 等 5 个 | 我从 `llm-befd3ebcb575a29c.js` 逐字核对：`ex=["gen_ai.usage.cache_creation_input_tokens","llm.token_count.prompt_details.cache_write","ai.usage.inputTokenDetails.cacheWriteTokens","cache_write_tokens","cache_creation_tokens"]`，规范名和 OpenLLMetry 的点号名**都不在**里面；`/llm` 路由在 build-manifest 中 | ✅ |
| 包含 / 排除语义判断与 `eI` | `if(cached+cw > input, …)`；同服务内只要有带成本的 span，就只统计带成本的 span | 逐字核对：`m=if(u + d > i, i + u + d, i)`，`p=greatest(if(u + d > i, i, i - u - d), 0)`；`eI` 用 `sumMap(map(service, …))`，`if(a[k] > 0, 带成本之和, 带 token 之和)` | ✅ |
| `/llm` 成本：OLLM cache_write / 1h / mixed；OI cache_write / 1h / mixed；OLLM OpenAI reasoning | $0.014952 ×3；$0.008901 ×3；$0.009150 | 完全相同 | ✅ |
| OpenInference 10 × 250 KiB，gRPC，Batch | 0/10，`5138427 vs. 4194304` | 0/10，`5138418 vs. 4194304`（相差 9 B，是每次运行 span 内容不同造成的，wave 1 也有同样的浮动） | ✅ |
| OpenInference 45 × 250 KiB，HTTP，Batch | 0/45，400 | 0/45，`400, reason: Bad Request`；收集器日志只新增 1 行 OpAMP info，0 条 error/warn | ✅ |

### 问题与修改建议

1. **"ClickStack `/llm` 成本"的证据性质要写清楚。** 这些数字不是在 UI 上看到的，而是把前端产物里的 SQL 表达式提取出来，由测试脚本在 ClickHouse 上执行得到的。我核对过，键列表、公式和 `eI` 与产物逐字一致，所以结论可信。但"实测"应改为"**实测（按 `/llm` 前端产物中的 SQL 在 ClickHouse 上执行，未经浏览器渲染）**"。局限 1 已经说明，但表头和各条发现都写成了"实测"。
2. **发现 1 要补上背景。** `REQUIRED_AUTH` 模式下，正常流程是先在 UI 里建 Team、拿到 ingestion key，之后收集器才接上 OTLP。"零参数启动时端口不通"更接近"引导步骤没完成"，问题在于启动横幅**误导**。
   → 标题改为"零参数启动时横幅提示可以发 OTLP，实际 OTLP 接收端没有接入 pipeline（要先在 UI 建 Team 或设置 `INGESTION_API_KEY`）"。"建 Team 后会接入"没有测，标"推断"。
3. **"只设 key 不建 Team 时不校验鉴权"是真的，但要限定场景。** 这是一个"引导中"的中间状态。建 Team 后 `collectorAuthenticationEnforced` 的行为没有测（局限 3）。对外不要说成"ClickStack 不校验 OTLP 鉴权"。
4. **遗漏了一个正面结论。** 从公式推导：`if(u + d > i, …)` 这个判断会把 OpenLIT 的 exclusive 输入（41，缓存读 1900）**正确识别成"不含缓存"**。所以 README #18 的问题在 ClickStack `/llm` 里不会出现，这和 OpenObserve 的 0.952× 不同（推断，未实测）。建议在发现 5 里补上，并标"推断"。
5. 发现 4 的"协议级重复不去重"是 ClickHouse `MergeTree` 的通用行为，和 LLM 成本关系不大，可以挪到附录。
6. 发现 4 里 `eI` 的潜在副作用（同一服务里混有报成本和不报成本的路径时，后者会被整体忽略）：A/B 机制是实测的，推广到真实部署是推断，原报告已经分开标注，可以保留。

### 和 README 的关系

- 不矛盾。
- 收集器部分完整复现了 README #10/#21/#22（gRPC 4 MiB / HTTP 20 MiB、整批丢失、gzip 无效、服务端 0 日志），并且再次实测了 HTTP 20 MiB 下的批量累积。
- `/llm` 不认规范名 `cache_write`，和 OpenObserve 是同一类问题，与 README #3 的方向相反；而且它连 OpenLLMetry 的点号名也不认。建议在 README 里把"哪些后端认哪个缓存写入字段名"做成一张表。

---

## 5. Helicone（自托管，源码 `9254d10e5f11`）

**VERDICT: FIX**（Anthropic 部分需要补测：两条主要的 ❌ 都是 mock 的响应格式和真实 API 不同造成的）

### 复跑（实测：直接执行 Helicone 自己的 `AnthropicUsageProcessor` + `calculateModelCostBreakdown`，同一提交，用 tsx 运行）

| 输入 usage | 计价用的 model | 原报告（整套栈） | 复跑 | 一致？ |
|---|---|---|---|---|
| cache_write，**没有** `usage.cache_creation` 子对象 | `claude-sonnet-4-5-20250929` | $0.001776（0.200×） | **$0.001776**，`cacheDetails` 为空 | ✅ |
| cache_write，有 5m 子对象（真实 API 的格式） | 同上 | $0.008901 | **$0.008901** | ✅ |
| cache_read，没有子对象 | 同上 | $0.002538（0.981×），cw 被记成 0 | **$0.002538**，`cacheDetails={cachedInput:1900}`，没有 write5m | ✅ |
| cache_read，有 5m 子对象 | 同上 | $0.00258675 | **$0.00258675** | ✅ |
| cache_write_1h / mixed | 同上 | $0.013176 / $0.012276 | **$0.013176 / $0.012276** | ✅ |
| 以上全部 | `claude-sonnet-4-5`（不带日期的别名） | $0 | `calculateModelCostBreakdown` 返回 **null**（没有成本） | ✅ |

源码核对（同一提交）：
- `anthropicUsageProcessor.ts` 只读 `usage.cache_creation.ephemeral_{5m,1h}`，不读顶层 `cache_creation_input_tokens`；
- `HandlerContext.getPromptCacheWriteTokens` 只要 `cacheDetails` 非空，就不再回退到旧字段；
- `request.ts:198,281` 的 `total_tokens = prompt + completion + reasoning`；
- `MetricsManager.ts:438,770` 只算 `prompt + completion`；
- 价格表里 Sonnet 4.5 / Haiku 4.5 只注册了带日期的 ID，Opus 4.5 有 `matches: ["claude-opus-4-5-20251101","claude-opus-4-5"]`；
- 官方 compose 里 `jawn` 没有 `REQUEST_CACHE_KEY`，`dockerfile_worker` 是 `FROM node:18.11.0`，worker 的 `context: ../worker` + `dockerfile: docker/dockerfiles/dockerfile_worker`。

这些都和原报告一致。整套栈（compose、Worker、Jawn、ClickHouse）没有重建。

### 问题与修改建议

1. **发现 2（缓存写入按 $0 计）只在响应缺少 `usage.cache_creation` 子对象时出现，而真实 Anthropic API 总会带这个子对象。** 仓库自己的 `mock_anthropic.py` 第 57–59 行注释写着 "real API responses always carry this breakdown"；README 里用真实 API 的验证（`verify_real_api.py`）也看到了 `cache_creation.ephemeral_5m/1h_input_tokens`。mock 的 5 分钟场景省掉了这个子对象，所以表 2.1-A 里 `cache_write` 0.200×、`cache_read` 0.981× 这 5 行 ❌ **对真实 Anthropic 流量不成立**。原报告"影响"一段已经写了"真实 API 通常带 cache_creation（此时 Helicone 正常）"，但总表和标题仍然把它当主要缺陷。
   → 总表的 Anthropic 部分改用"真实格式"（带子对象）的结果作为主行，现在的 5 行降为"兼容上游缺少子对象时"的附加对照；标题改为"如果 Anthropic 兼容上游的响应里没有 `usage.cache_creation`，Helicone 会把缓存写入按 $0 计（源码 + 实测）"；适用范围（哪些兼容网关或代理会这样）标"推断"。
2. **发现 4（不带日期的别名按 $0 计）很可能也是 mock 造成的。** Jawn 用 `calculateModel(request, response, override, path)` 决定按哪个 model 计价，顺序是 `modelOverride ?? responseModel ?? requestModel`，**响应体里的 model 优先**（`modelMapper.ts:65-78`，`ResponseBodyHandler.ts:84-94`）。`mock_anthropic.py` 原样回显请求里的 `model`（`"claude-sonnet-4-5"`）；真实 Anthropic API 在请求用别名时，响应里返回的是带日期的 ID（推断：这是 API 的一贯行为，但本仓库的真实 API 验证没有记录 `model` 字段）。
   → 这一条必须补测后才能对外说：让 mock 在响应里返回 `claude-sonnet-4-5-20250929`、请求仍用别名，看成本是否恢复。在那之前改成"如果上游响应的 `model` 也是不带日期的别名（mock、部分兼容网关），Sonnet 4.5 / Haiku 4.5 按 $0 计价且没有提示（源码 + 实测）；真实 Anthropic API 是否触发待验证"。
3. **发现 5（`total_tokens` 不含缓存）成立，而且不受 mock 影响**，是 Helicone 这一份里最可靠的负面结论。OpenAI `chat/cached` 显示 386，实际 2306；Metrics 接口在 reasoning 场景显示 380，实际 1020。建议把它提到第一条。
4. **发现 1 的"4 处开箱即坏"里第 4 条不算"坏"**：Docker Hub 镜像停在 2025-08-21 是事实，但不影响源码栈能不能跑。"官方文档声明 Jawn 的 `/v1/gateway/*` 已移除"没有给出处。
   → 改成"3 处缺陷 + 1 条备注"，给文档那句补上链接，否则删掉。另外要说明：被测对象是 `main` 源码自行构建的栈（加了 PostgREST 补丁、去掉了 prompt_security），不是官方发布的产物。对外结论要带上这个限定。
5. 发现 7（OTLP 摄取只读旧字段）已经标了"源码推断"，可以保留，但不要进入对外结论。

### 和 README 的关系

- 不矛盾。
- 发现 3（网关读原始响应，1h / 混合缓存全部算对）补充了 README #8：网关层没有 OTel 规范缺口，前提是上游带着 TTL 明细。
- OpenAI 部分不受 #13 以外的问题影响：不注入 `include_usage`，记为 0，和 README #13 一致，也和 LiteLLM 的做法相反。

---

## 6. OpenLIT 平台（2.2.0）+ OpenLIT SDK（1.45.0）

**VERDICT: FIX**（复跑数字全部一致，新发现成立；需要修 1 处事实错误和 2 处措辞）

### 复跑（实测）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| SDK：Gemini `generate/thinking`、`stream/thinking` | output 260、reasoning 640、`client.token.usage` 380、cost 0.00275 | 4 个变体（含 async）全部是 120 / 260 / 640 / 380 / 0.00275 | ✅ |
| SDK 源码 `google_ai_studio/utils.py` | L549–550、L621–629、L717–720 | 内容逐字一致（行号差约 5 行）：`_output_tokens = candidates_token_count`，`_reasoning_tokens = thoughts_token_count`，成本用 `output_tokens` 算，`CLIENT_TOKEN_USAGE = input + output` | ✅ |
| SDK：OpenAI `chat_stream_no_usage/cached` | 4359 / 5，$0.00549875 | 相同 | ✅ |
| 平台：OpenLIT Anthropic `cache_read`，SDK 自带 tracing 关闭 | prompt 41 / comp 123 / total 164，$0.00258675 | 相同 | ✅ |
| 平台：同上，SDK 自带 tracing 开启 | 请求数 2，1995 / 246 / 164，$0.00258675 | 相同 | ✅ |
| 平台：OpenLLMetry Anthropic `cache_read` | token 正确，成本 $0 | 1954 / 123 / 2077，成本 0 | ✅ |
| 平台：OpenLIT Gemini thinking | comp 260 / total 380 / $0.00275 | 单次相同（同时跑了 async 变体，API 合计是 2 倍：240 / 520 / 760 / $0.0055） | ✅ |
| HTTP 精确边界 | 33,554,433 B → 413 `payload too large`，0 行日志 | 33,554,432 B → 200；33,554,433 B → 413 `payload too large`；0 行日志 | ✅ |
| OpenInference **45** × 250 KiB，HTTP，Batch（补测） | 原报告只测了 40 × 250 KiB | **45/45 入库**（属性合计 23,080,311 B > 20 MiB） | 补测 |

### 问题与修改建议

1. **"40 × 250 KiB 高于 OTel Collector 默认 20 MiB HTTP 上限"是错的（和 wave 1 MLflow 同一个错误）。** 20,515,880 B < 20,971,520 B（20 MiB），这组根本没有超过上限。我用 45 × 250 KiB（23.08 MB）补测，45/45 入库，结论本身成立。
   → 把 2.4 表和发现 7 里这一行改成"45 × 250 KiB（约 23.1 MB，大于 20 MiB）经 OTLP/HTTP 全部入库（审核补测）"。
2. **gRPC 上限"精确探针"名不副实。** gRPC 只测了 31 MiB 和 33 MiB，32 MiB 这个值来自错误信息（`(34603338 vs. 33554432)`）。
   → 改为"上限 32 MiB（取自服务端错误信息；只有 HTTP 做了逐字节边界探针）"。
3. **"服务端完全不计算成本"要加"默认配置下"。** 局限 4 提到平台可以在 UI 里配置价格同步任务（启动日志：`No auto-pricing configs to restore`），这个没有测。
   → 改成"默认安装下，平台不会为不带 `gen_ai.usage.cost` 的 span 补算成本"。
4. **新发现 3（Gemini thinking 漏计，成本 0.301×）是这一轮最重要的新结论**，SDK 层和平台层都已复核，源码也已核对。
   - 它和 README Gemini 一节"三家插桩都正确处理了 thinking"不矛盾，因为 README 那一节没有测 OpenLIT；
   - 但 README #17–#19 应该补上这一条；
   - 我简单搜索后没找到 OpenLIT 的相关 issue，回写 README 前需要再查一次重；
   - "Grafana Cloud 侧也会这样"必须保持"推断"标注。
5. **"默认降级 SDK 时 `httpx POST` 子 span 让请求数翻倍"没有复跑**，原报告是实测。建议在表里写明这是旧 SDK（0.125.0 / 2.54.0）环境下才出现的。
6. 小问题：`with_sdk_dup` 场景里"total 164 比 prompt、completion 都小"的原因是 SDK 自带 span 没有 `total_tokens` 属性，平台对 total 只求和、不回退到 `in + out`。原报告已经说明，可以保留。

### 和 README 的关系

- 不矛盾。
- #18（input 不含缓存）在平台上最终表现为"token 面板和成本面板对不上"。
- #19 的估算值被计入了真实总成本。
- #20 的父子 span 不去重，在平台上同样是 2.000×。
- #8 的 1h 缓存是 0.676×。
- Gemini thinking 漏计是新发现。

---

## 7. 总表

| 服务 | VERDICT | 复跑的关键场景 | 复跑结果 | 必须修改的地方 |
|---|---|---|---|---|
| LiteLLM 1.111.1 | **FIX** | Anthropic 5 个、OpenAI 3 个、Gemini 5 个（OTel span）；405 路由；prisma 源码 + wheel | 全部一致（SpendLogs 落库没有复跑） | #6 是 mock 固定 `responseId` 造成的，降为附注；#7 写准 `extra-proxy`；#4 是配置问题，后端影响标推断 |
| Grafana Cloud | **REDO（未完成）** | — | 空目录 | 补一份 RESULT.md 说明需要账号、未测；对外不出任何实测结论 |
| OpenObserve 1.2.0 | **FIX** | OLLM / OI / SDK-only 缓存写入、8 个合成对照、无 usage 估算、gRPC 批量和边界 | 全部一致 | 无 usage 行的真值不是 $0（是 $0.0033475，0.679×）；估算准确度要和 mock 回复正文分开说；B3 根因改为引用源码或删掉 |
| ClickStack 2.47.0 | **FIX** | 零参数启动、无鉴权入库、`/llm` 产物逐字核对、6 个缓存场景、gRPC / HTTP 批量 | 全部一致 | `/llm` 成本的证据性质（SQL 复现，不是 UI）；发现 1 补引导背景；鉴权问题限定在"未建 Team"状态；补上能正确处理 OpenLIT 输入语义的推断 |
| Helicone（main@9254d10e） | **FIX**（Anthropic 部分需补测） | usage 解析器 + 计价函数 12 组；源码 6 处 | 全部一致 | #2 只在缺少 `cache_creation` 子对象时触发（真实 API 不会）；#4 的别名问题因为"响应 model 优先"，很可能不适用于真实 API，必须补测；#5 提到第一条 |
| OpenLIT 2.2.0 / SDK 1.45.0 | **FIX** | SDK 层 Gemini / OpenAI、平台 4 组、HTTP 边界、45 × 250 KiB | 全部一致 | 40 × 250 KiB 并没有超过 20 MiB（事实错误）；gRPC "精确"措辞；"完全不计算成本"加"默认配置下" |

这一轮没有因为数字对不上而判 REDO：5 份完成的报告，复跑的关键数字全部一致。主要问题集中在两类：
- **mock 造成的结论被写成了产品缺陷**：LiteLLM #6、Helicone #2/#4；
- **证据性质或阈值写错**：OpenLIT 的 20 MiB、ClickStack 的"实测"标注、OpenObserve 的真值列。

这再次说明：mock 和真实 API 的格式差异（固定 ID、缺少 `cache_creation` 子对象、回显请求里的 model）需要在 PROTOCOL 里写明，作为每份报告的必查项。

## 8. 每个服务对外可以说的一句话结论

- **LiteLLM Proxy 1.111.1**：LiteLLM 用自己的价格表，能把 Claude 缓存（包括 1 小时和混合 TTL）、OpenAI 缓存和 reasoning、Gemini thinking 的成本都算对，OpenAI 流式没设 `include_usage` 时还会替你向上游补上；但它导出的 OTel span 只有 input/output/total，没有缓存和 reasoning 字段，Gemini 原生流式接口的 span 成本恒为 0，google-genai 3.x 默认走 `/v1` 会直接 405（要设 `api_version="v1beta"`）。
- **Grafana Cloud AI Observability**：未测（需要注册账号）；只能推断它继承 OpenLIT SDK 层的问题（输入不含缓存、无 usage 时按字符估算、Gemini thinking 漏计），后端行为未知。
- **OpenObserve 1.2.0**：OpenObserve 内置价格表能算对 OpenAI 和 Gemini 的缓存与 reasoning，也不会像 Langfuse 那样重复收费；但它不认 OTel 规范的 `gen_ai.usage.cache_write.input_tokens`（Anthropic SDK 自带 tracing 用的正是这个名字），缓存写入少算 16%，1 小时缓存按 5 分钟价算，不对重复 span 去重，而且没有 usage 的 span 会被它悄悄按分词器估算并计费，没有任何标记。
- **ClickStack 2.47.0**：ClickStack 把所有 token 属性原样存进 ClickHouse（全部是字符串），它的 `/llm` 看板能算对 OpenAI 和 Gemini，但不认规范名 `cache_write` 和 OpenLLMetry 的 `cache_creation`（缓存写入按普通输入价算），不支持 1 小时缓存，也不去重；内置 Collector 沿用 gRPC 4 MiB / HTTP 20 MiB 的默认上限，超限整批丢失，日志里一行都没有。
- **Helicone（自托管 main@9254d10e）**：Helicone 网关直接读原始响应，Claude 1 小时 / 混合缓存和 OpenAI 缓存、reasoning 的成本都算得对；但请求列表和看板里的 `total_tokens` 不含缓存 token（OpenAI 缓存命中的调用显示 386，实际 2306），官方 docker-compose 需要几处补丁才能跑起来；另外，响应里缺少 `cache_creation` 明细或只带无日期模型名时会按 $0 计价，这是在 mock 上测到的，真实 Anthropic API 是否触发还没有验证。
- **OpenLIT 2.2.0 + SDK 1.45.0**：OpenLIT 平台自己不算成本，只显示 SDK 写进 span 的成本，所以 OpenLLMetry 和 OpenInference 接进来成本恒为 $0（OpenInference 连 token 都不显示）；用 OpenLIT SDK 时，Gemini 的 thinking token 不计入输出也不计费（成本只有实际的 30%），Claude 的 token 面板不含缓存、和成本面板对不上；内置接收端上限 32 MiB，比 Collector 宽松，但超限同样静默丢弃。
