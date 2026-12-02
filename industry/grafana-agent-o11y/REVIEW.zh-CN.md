[English](REVIEW.md) | 中文

VERDICT: FIX

数字可以复现：复跑的 5 个场景，读回的服务端成本、token 字段、Tempo span 数和原报告逐项一致；原始 JSON 里 47 个场景加 10 个探针的成本，也都和 RESULT 表格对得上。
但有几处需要改了才能对外：
- 泄露了账号标识；
- "官方 SDK 自身也中招"的说法和官方文档的警告相冲突；
- 账单层面"不去重"的证据太弱；
- 缓存写入属性哪个算"规范"写反了；
- 好几条"实测"在目录里没有存档证据；
- 脚本没法按原样复跑。

审核日期：2026-12-01。审核方式：只读通读 RESULT.md、全部脚本和 raw_results.json；打开官方定价页和文档原文核对；读 `agento11y==0.23.0` 及其 provider helper 的源码；复跑 5 个场景。仓库里的已有文件一个都没改，只新建了本文件。

---

## 一、必须修改的具体文本

### M1. 账号标识泄露（必须脱敏，参照 `../grafana-cloud/RESULT.md` 的写法 `<stack>` / `<instance-id>`）

| 文件 | 位置 | 现在 | 改成 |
|---|---|---|---|
| RESULT.md | 第 27 行 | 括号里的真实 `org_id` | 删除括号内容 |
| RESULT.md | 第 46 行 | 真实栈子域名 URL 和真实实例 ID | `https://<stack>.grafana.net`（…实例 ID `<instance-id>`） |
| RESULT.md | 第 56 行 | `用户名 <真实实例 ID>` | `用户名 <instance-id>` |
| RESULT.md | 第 68 行 | 括号里的真实服务账号名 | `（Viewer 角色服务账号）` |
| raw_results.json | `prom_snapshot.usage_gen_rate.result[0].metric` | `"id"`、`"org_id"`、`"stack_id"` 三个真实 ID | 替换为 `"<instance-id>"` / `"<org-id>"` / `"<instance-id>"` |
| raw_results.json | 5 处 `stderr_tail` | 以本机绝对路径 `/Users/<用户名>/Downloads/Code/tracecheck/...` 开头 | 改成仓库相对路径 `industry/grafana-agent-o11y/run_one.py:…`，或整段删掉（只是 DeprecationWarning） |
| ao_common.py | 第 16、21 行 | 硬编码实例 ID 和栈 URL | 改为从 `grafana.env` 读取（例如 `GRAFANA_INSTANCE_ID`、`GRAFANA_URL`），代码里只留占位。注意：`../grafana-cloud/gc_common.py` 已经提交过同样两个值，这一处只是"不要再扩大"；`org_id` 只在本目录出现过，是新泄露 |

令牌本身没有泄露：在全部文件里搜 `glc_` / `glsa_` / `eyJ` / `Basic xxx` / `Bearer xxx` / `TOKEN=`，结果都是 0；`Authorization` 只出现在 `ao_common.py` 拼请求头的代码里，没有落盘的值。

### M2. 发现 1 第三条"官方 agento11y SDK 自身也中招"：前提和官方文档冲突，必须重写（RESULT 第 193 行，标题第 190 行同步改）

- 官方 OTel 接入文档原文："Don't opt in calls that the Agent Observability SDK already exports as generations, because you can create duplicate records."
- SDK 的正规路径是 `generations:export`。本次因为令牌没有 `sigil:write`，改走的是"给 SDK 发出的 OTel span 加 `agento11y.record=true`"，而这正是文档不建议的做法。
- 所以 2× 是"Anthropic SDK 原生 span 和 agento11y SDK span 都被 resource 级 `record=true` 打开"造成的，不能写成官方 SDK 默认就会重复计费。"必须设置 `ANTHROPIC_OPEN_TELEMETRY=false` 才能消除"也不对：按文档不给 SDK 调用打 `record=true`，同样能避免。

建议替换为：
> **在非文档路径下实测**：本测试因令牌缺 `sigil:write`，没有走 SDK 的 `generations:export`，而是给 SDK 发出的 OTel span 打了资源级 `agento11y.record=true`（官方文档明确提示这样做"可能产生重复记录"）。在这个设置下，`agento11y-anthropic==0.23.0` 锁定的 `anthropic==1.17.0` 自带 OTel span（`com.anthropic.sdk.python`）也被一并计入，每次调用产生 2 个独立根 span，服务端计费 2.0000×（`anth-aosdk-cw`：`$0.017802`，真值 `$0.008901`）。SDK 原生 `generations:export` 路径是否重复**未测**。

同样地，3.1 / 3.2 / 3.3 表里所有 `agento11y SDK` 行的"服务端成本"，测的是"服务端怎么给 SDK 发出的 OTel span 计价"，不是 SDK 原生导出的计价。这些行的"插桩栈"列建议改成 `agento11y SDK（OTel span + record=true）`。第 5 节局限 2 也要补一句：上述 SDK 行全部走的是文档不推荐的路径。

### M3. "不对任何形式的重复 span 去重"：措辞超出了实际测试范围（第 190 行标题）

实际只测了两种重复：两条 span_id 不同、属性相同的 span，以及不同插桩各发一条 span。同一 `trace_id+span_id` 重复发送的情况没测。
→ 把"任何形式的"改成"父子与双根两种形式的"。另外建议补一句文档依据：官方文档本身就提示重复 opt-in 会产生重复记录，这一点属于文档已说明的行为，不是暗藏的缺陷。

### M4. 账单层面"不去重"的证据不足，必须降级为推测，或者补上可复核的证据（第 37、194 行）

- `60.78 generations` 在目录里任何文件中都查不到，算法（"60s 积分"）也没写清楚。
- 审核时我对 `grafanacloud_agent_observability_instance_generation_items_per_second` 做了 `sum_over_time(...[2d:1m])*60`。复跑前是 `63.03`，复跑后几分钟是 `63.78`：我这次只加了约 5 个合格 generation，读数却只涨了 0.75。说明这个速率指标延迟大、采样稀疏（2 天内只有 21 个样本），用它的积分来区分 47 和 65，精度不够。
- 这个积分还包含冒烟 span，也可能包含 agy 调试时发的其他流量。

第 194 行改为：
> **推测**：成本指标已实测翻倍。按文档对 generation 的定义（每导出一次即计 1 次），重复 span 很可能也会双倍消耗 generation 配额。账单速率指标的积分约为 63（2 天窗口，含冒烟与调试流量，指标有延迟），与"不去重"一致，但精度不足以作为定量证据。

第 37 行的"已实测达到 60.78 generations（完整收敛约 65）"按同样口径改写。

### M5. 1.1 节缺少"本账号是 Free 计划"的证据，"不会产生费用"的论证不完整（第 24–27 行）

- 第 27 行用 `grafanacloud_org_agent_o11y_generations_included_usage = 30000` 来"确认免费额度"，但 Pro 计划同样包含 30000，这个值证明不了账号是 Free。
- 审核实测：`grafanacloud_org_info{org_grafana_cloud="free", org_contract_type="none"}`；`grafanacloud_org_total_overage = 0`、`grafanacloud_org_ai_tokens_overage = 0`、`grafanacloud_org_traces_overage = 0`。
- 第 24 行"不会产生意外账单"是推论，不是文档原文。文档原文只有："On the Free plan this is a hard limit, and you can't purchase additional generations."

把第 27 行改为：
> 实测 `grafanacloud_org_info` 标签 `org_grafana_cloud="free"`、`org_contract_type="none"`，即本账号为 Free 计划；`grafanacloud_org_agent_o11y_generations_included_usage = 30000`；`grafanacloud_org_total_overage = 0`。按文档，Free 计划的 generation 额度是硬上限、不能加购，因此本测试不会产生费用（推论）。

第 24 行"文档原文明确说明……不会产生意外账单"改为"文档原文：Free 计划为 hard limit，不能购买额外 generations"。

另外，第 37 行"Evals & Guards 消耗为 `0 tokens`"没有存档证据。要么附上查询和结果，要么改为"未启用 evaluations/guards；`grafanacloud_org_ai_tokens_overage = 0`"。

### M6. 缓存写入属性哪个是"规范名"写反了（第 197 行，及第 178、180 行探针说明）

- OTel GenAI 语义约定新仓库 `open-telemetry/semantic-conventions-genai` 的 main 分支（`model/gen-ai/registry.yaml`）用的是 `gen_ai.usage.cache_write.input_tokens`。
- opentelemetry.io 上已迁移的旧 registry 用的是 `gen_ai.usage.cache_creation.input_tokens`，现已标记 Deprecated/Moved。

→ 把"OpenLLMetry/OpenLIT 非规范 `gen_ai.usage.cache_creation.input_tokens`"改成"旧版语义约定名 `gen_ai.usage.cache_creation.input_tokens`（OpenLLMetry/OpenLIT 仍在使用）"。

### M7. 一批写成"实测"的结论，目录里没有存档证据，要补原始输出或者改标注

raw_results.json 里查不到下面这些内容（关键字搜索结果均为 0）：
- 插件版本 `1.35.0` / `updated: 2026-11-23` / `jsonData` 端点（第 47–51 行）；
- `HTTP 401 … invalid scope requested`（第 64 行）；
- 两条 `403 permission denied …`（第 69–70 行），以及"`plugin.json` 仅向 Editor/Admin 授权"（第 68 行）；
- `included_usage = 30000`（第 27 行；审核已独立复核，值为 30000）；
- `60.78`（见 M4）；
- 冒烟 span 的 Tempo 读回，以及 `module.js` 的引文（第 223–224 行）。

做法二选一：把这些请求的原始响应（脱敏后）存成 `raw_probes.json`，或者把对应句子的标注改成"运行时观察，未存档"。审核独立复核了 `30000`、Free 计划，以及第 223 行的现象（见第二节复跑表的最后一列）。插件版本和 401/403 我没有复核。

### M8. 发现 3（1h 缓存）：归因要拆开写（第 202 行）

- OpenLLMetry 和 OpenInference 的 span 里根本没有 TTL 信息（复跑读回确认：OpenLLMetry span 只有 `cache_creation.input_tokens=1900`，没有任何 1h 字段），服务端无从得知这是 1h 写入。这两条路径的少算，根源在插桩，不在服务端。
- 能证明服务端不支持 1h 的只有两点：价格目录里没有 1h 单价；`sdk_only` 和 `probe-anth-1h-ttl` 带了私有属性 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`，服务端仍按 5m 计价。
- 另外，OTel 语义约定本身没有 1h 写入的标准属性。

→ 第 202 行"无论经 `openllmetry`、…，1 小时缓存写入均计为 `$0.008901`"之后补一句：
> 其中 OpenLLMetry/OpenInference/OpenLIT 的 span 不携带 TTL 信息，服务端无法区分；可归因于服务端的证据是价格目录缺 1h 单价，以及服务端忽略了私有 1h 属性。

### M9. 发现 5 第 1 条："严重 SDK 缺陷"的措辞要收敛（第 159、210–212 行）

源码核实结论成立：`agento11y_openai/provider.py` 的 `_chat_from_stream()`、`agento11y_anthropic/provider.py` 的 `_messages_from_stream()`，在 `final_response is None` 时都不从 events 提取 usage；而同一个文件里的 Responses 流程会用 `_find_responses_final_from_events()` 从 events 回找 final 响应。我的复跑也确认 `Generation.usage` 全为 0，服务端 0 条成本序列。

但这只在"调用方只传 `events`、不传 `final_response`"时发生，`StreamSummary` 本身提供了 `final_response` 字段。
→ 把"严重 SDK 缺陷"改为"SDK 行为不一致：Chat Completions / Messages 流在只传 `events` 时不从 chunk 中提取 usage（Responses 流会），导致 token 与成本全部丢失"。第 159 行表格结论同步改。

### M10. 复现脚本没法按原样复跑（PROTOCOL 要求 "so it can be re-run"）

- `test_matrix.py` 第 30–34 行硬编码了 5 个 `/tmp/ind-agento11y-*-venv` 路径，这些 venv 已被删除，报告里也没有建 venv 的命令（包括 OpenLIT 的 `--override` 命令）。
- → 在 RESULT 第 6 节补上每个 venv 的确切安装命令，或者改用仓库既有的 `uv run --no-project --with …` 方式（审核复跑就是这么做的，见下）。

---

## 二、核实证据

### 定价与免费额度（打开官方页面原文核对）

| 结论 | 官方来源原文 | 核对 |
|---|---|---|
| 三套独立计量：Generations、Evaluation/Guard tokens、Telemetry | 计费文档："Three meters run independently" | ✅ |
| Free：30k generations/月 + 25M system-initiated tokens/月 | 定价页："Limited to 30k generations per month & 25M tokens per month for system-initiated usage (Evals & Guards)" | ✅ |
| Free 是硬上限 | 计费文档："On the Free plan this is a hard limit, and you can't purchase additional generations." | ✅（"不会产生意外账单"是推论，见 M5） |
| Pro：$19/月平台费，含 30k/25M，超出部分 $1.50/1k generations、$2/1M tokens | 定价页原文一致 | ✅ |
| 2026-10-01 起计量计费 | 计费文档："Pricing and metering … start on October 1, 2026" | ✅ |
| Free 遥测额度 10k series / 50 GB / 14 天 | 定价页 Metrics/Logs/Traces 三栏 | ✅ |
| 原 AI Observability，2026 年 7 月 GA | whats-new 2026-07-22 更名公告；2026-07-30 "now generally available" | ✅ |
| 本账号是 Free 计划，当前 overage 为 0 | 审核实测，见 M5 | ✅（原报告缺这条证据） |

**费用结论（实测加文档）**：账号是 Free 计划，generation 额度是硬上限，`total_overage = 0`。原测试约 65 个合格 generation，加上审核复跑约 5 个，合计约占月额度的 0.23%。这次测试没有产生费用，也不可能产生费用。附带说明（推测）：每个场景用唯一的 `service.name`，服务端会在 Prometheus 里为每个 agent 名新建 `agento11y_*` 序列，这些序列计入 10k active series 的免费额度，但量级只有几十条，可以忽略。

### 复跑（实测）

方式：把 `run_one.py` 和 `ao_common.py` 复制到临时目录，只改了 mock 端口（46011–46013 → 46111/46112）。环境用 `uv run --offline --no-project --with …` 从本机缓存搭建，版本和原报告一致：`anthropic==2.15.0`、`opentelemetry-sdk==1.45.3`、`opentelemetry-instrumentation-anthropic==0.63.1`、`openinference-instrumentation-anthropic==3.3.9`，以及 `agento11y==0.23.0`（它带入了 `anthropic==1.17.0`、`openai==2.54.0`）。`service.name` 前缀是 `rev-agento11y-1201100844-*`。共发 6 条 span，其中合格 generation 约 5 个；凭证只在内存里读取，没有打印。

| 场景 | 原报告 | 复跑：发送/Tempo | 复跑：读回的 token | 复跑：服务端成本 | 一致？ |
|---|---|---|---|---|---|
| Anthropic `create/cache_write` × OpenLLMetry（SDK 原生 tracing 开） | 2/2，`$0.017802`（2.0000×） | 2/2（`com.anthropic.sdk.python` + `opentelemetry.instrumentation.anthropic`，两个独立根） | 两条都是 `in=1937, out=111`；一条 `cache_write.input_tokens=1900`，一条 `cache_creation.input_tokens=1900` | `$0.017802` | ✅ |
| 同上，`ANTHROPIC_OPEN_TELEMETRY=false` | 1/1，`$0.008901`（1.0000×） | 1/1 | `1937/0/1900(cache_creation)/111` | `$0.008901` | ✅ |
| `create/cache_write_1h` × sdk_only | `$0.008901`（真值 `$0.013176`，0.6755×） | 1/1 | `1937/0/1900/111`，带 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900` | `$0.008901` | ✅ |
| `create/cache_read` × OpenInference | NONE（0 条序列） | 1/1 | 只有 `llm.token_count.*`（prompt 1954 / cache_read 1900 / cache_write 13 / completion 123） | 0 条序列 | ✅ |
| OpenAI `chat_stream_usage/cached` × agento11y SDK（只传 events） | NONE；`Generation.usage` 全 0 | 1/1 | span 上没有任何 usage 属性；`Generation.usage` 全为 0 | 0 条序列 | ✅ |
| 附带：内容属性 | 第 223 行：Tempo 中没有 `gen_ai.input.messages` | OpenLLMetry span 发送时带 `gen_ai.input.messages`，Tempo 读回不带 | — | — | ✅（只能证明"Tempo 中没有"；"正文存进了 Agent Observability"仍是推测） |

### 原始 JSON 核对

- 47 个场景加 10 个探针的服务端成本，逐条和 RESULT 表格一致。
- 真值成本按 `analyze.py` 的单价重算，全部一致。
- span 计数一致：63 + 12 + 1 = 76；合格的 65。
- 价格目录 11 条和 2.4 节一致。
- `agento11y-anthropic` 要求 `anthropic<2,>=0.79.0`，`agento11y-openai` 要求 `openai<3,>=1.66.0`，和发现 5 第 2 条一致（gemini 的锁没有复核）。
- `agento11y/usage.py` 的 `from_anthropic()` 不读 `thinking_tokens` 和 `ephemeral_1h`，和发现 3、发现 5 第 3 条一致。

### 清理

- 没有启动任何容器。
- 端口 46100–46199 上已经没有监听。
- 临时目录（脚本副本、复跑输出、定价页快照）已删除。
- `uv run --with` 用的是本机 uv 缓存，没有清理用户缓存。
- 没有提交 git，也没有发帖。

---

## 三、可以对外说的结论（3 行）

1. Grafana Agent Observability 的 OTel 入口按服务端价格目录计价。单 span 场景下，Anthropic 5 分钟缓存、OpenAI 缓存/推理、Gemini thinking 的成本都与真值一致（1.0000×），三种缓存写入属性名都能识别。
2. 同一次调用如果有两条 opt-in 的 GenAI span（例如 Anthropic SDK 自带 span 加 OpenLLMetry/OpenLIT），服务端不去重，成本按 2× 计（复跑实测）。1 小时缓存写入一律按 5 分钟价计，少算 32.45%。OpenInference span 因为没有 `gen_ai.*` 属性，完全不计入。
3. 本次测试账号是 Free 计划（generation 额度为硬上限），用量约占月额度的 0.2%，overage 为 0，没有产生费用。
