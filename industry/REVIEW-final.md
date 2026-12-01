# 终审：SUMMARY.md / README_SECTION.md 及四个补测目录（grafana-cloud / helicone / langfuse-gateway / signoz）

VERDICT: FIX

审核日期：2026-12-01。结论：四个目录的关键数字在独立复跑中全部复现，没有因数字对不上而需要 REDO 的项目。问题出在两份汇总上：
- 有的结论是推测，却写成了实测；
- 有的倍数区间写错了；
- 有的句子把单个产品的结果外推成了通用结论；
- 有一处违背 PROTOCOL 的情况没有披露；
- 复核完成后，“待复核”等状态文字已经过时。

两份汇总本身没有泄露令牌或本机路径；但 `industry/` 下其他文件仍有账号标识和本机路径，对外发布前必须处理（见第 4 节）。

---

## 0. 审核方法

- 全程只读，仓库里只新建了本文件。开工和收尾时都用 `git status` 与 mtime 核对过：仓库没有被改动。
- 逐条核对了 SUMMARY / README_SECTION 里的数字和结论。依据包括：
  - 各目录的 RESULT.md 与原始 JSON（用脚本重算，不是目测）；
  - REVIEW-wave1/2/3 里要求“不得对外”的条目；
  - 上游文档和源码。
- 四个目录各复跑了关键场景：
  - 副本放在 `/tmp/rev-final/<服务>/`，原始输出在 `/tmp/rev-final/<服务>/out/`；
  - 容器名都是 `rev-*`，宿主机端口只用 45700–45999，全部绑定 127.0.0.1；
  - Grafana 凭证只在内存里读取。复跑后扫描了 `/tmp/rev-final` 与 `industry/` 下 184 个文件，没有任何文件含有两个 token 或 Basic 头的值。
- 清理情况：
  - 已删除全部 `rev-*` 容器、卷、网络，以及新拉取或新构建的 14 个镜像；
  - 现在只剩 `lgtm` 1 个容器，镜像与开工前的 9 个逐行一致，卷是原有的 6 个；
  - 没有残留进程；临时生成的 Langfuse `.env` 和 key 文件已删除。
  - 唯一残留是 Docker 构建缓存，从 18 项/391.5 MB 增加到 19 项/396.7 MB。原有缓存不能连带删除，所以没有 prune。

## 1. 复跑结果

### 1.1 Grafana Cloud（无 docker；service.name 前缀为 `rev-1201051654-*` 与 `rev-1201052854-*`）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| 15 键探针，每个值 16 B ASCII | HTTP 200；Tempo 读回少了 `gen_ai.input.messages` / `gen_ai.output.messages` / `gen_ai.system_instructions` / `gen_ai.tool.definitions` 4 个键，其余 11 个保留 | HTTP 200，`partial_success` 为空；丢掉的 4 个键和保留的 11 个键都与原报告相同 | ✅ |
| UTF-8 截断探针 | `s_2048/2049/5000` 都截到 2048 B；protobuf 尾字节 `e4b8` / `e4` / `f09f98`；JSON 尾部 U+FFFD 分别 2/1/3 个 | 都截到 2048 B；尾字节 `…e4b8` / `…e4` / `…f09f98`，均为非法 UTF-8；U+FFFD 2/1/3 个（2052/2050/2054 B）；`zh_exact` 合法 | ✅ |
| `[18 KB, 16 MB, 18 KB]` 三个 span 一次批量 POST | 第一次 429，重试后 200 并带 PartialSuccess；入库 2/3 | 第一次 `429 grpc: received message larger than max (16036322 vs. 15728640)`；重试后 `200`，`rejected_spans=1`，`TRACE_TOO_LARGE: max trace size (7500000) exceeded, dropped 1 (of 3) spans accounting for 16000086 (of 16036322) bytes`；读回 1/0/1 | ✅ |
| 单个 16 MB span | 第一次 429，重试后 422 | 第一次 429，重试后 `422 … TRACE_TOO_LARGE: max trace size (7500000) exceeded while adding 16000149 bytes`；读回 0 | ✅ |
| OTel Python SDK 是否解析 `partial_success` | 不解析 | 源码确认：`opentelemetry-exporter-otlp-proto-http==1.45.2` 的 `opentelemetry/exporter/otlp/common/http.py:203` 只要 `200 <= status_code < 400` 就判为成功 | ✅ |
| OpenLIT 指标写入 Mimir 的数值 | Anthropic in=37/41；1h 0.6755×；Gemini out=260、$0.00275；无 usage 时 4359/5、$0.00549875 | 没有重跑，只用脚本把 `raw_llm_results.json` 的 `prom_metrics` 15 项逐条与 RESULT 核对，全部一致 | 静态 ✅ |
| 20 MiB 返回 413（gzip 同样）、15 MiB 返回 429、6 MB 多属性 trace 返回 200 后读回为空 | 见 RESULT 2.4 | 没有重跑；`raw_limits_results.json` / `raw_limits_followup.json` 与 RESULT 一致。6 MB 那条只有 1 次样本 | 静态 ✅ |

**证据缺口：**
- 422 与 PartialSuccess 的错误原文在目录里没有原始留存。`raw_limits_followup.json` 的 `http_log` 为空，也找不到运行 `single16m`/`batch16m` 的脚本或输出。上表是终审复跑后补上的证据。
- RESULT 写“全部 5 次独立 16 MB 实测”，后面却列了 6 个名字。

### 1.2 SigNoz（`rev-signoz-*`，端口 45717/45718/45720/45723/45733，mock 用 45751–45753）

5 个镜像的 digest 与 RESULT 第 1 节逐个一致：`27ed50b3…`、`0d1fbafa…`、keeper `525b8b0f…`、server `cacf32d6…`、postgres `ce811508…`。完整重跑了 `test_scenarios.py`，Phase 1 和 Phase 2 各 23 组：

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| Phase 1 的 `unmapped_models` | 4 项（29/8/2/2） | 4 项（29/8/2/2） | ✅ |
| `PUT /api/v1/llm_pricing_rules` | 204，4.19 s 同步完成 | 204，3.09 s 同步完成 | ✅ |
| 补价后 Phase 1 的旧 span | 6 条，cost 都是 0 | 6 条，cost 都是 0 | ✅ |
| Phase 2 的 23 组（span 数、`tokens.cost`、看板 A/B、命中率） | 见表 2.1 | **23/23 完全相同**：cache_read 49.299%、chat/cached 48.905%、OLLM 2.000×、OI 1h $0.008901 等 | ✅ |
| 上游有没有同类 issue（wave3 要求对外前先查） | “暂未见” | 2026-12-01 在 SigNoz/signoz 检索了 issue/PR，关键词 `"cache hit"`、`"cache hit ratio"`、`"hit ratio" OR "cache_read"`，**没有同类报告** | ✅ |

### 1.3 Langfuse AI Gateway（`rev-langfuse-gateway-*`，端口 45760–45773，复用本机 `ai-gateway:4`/`langfuse:4`/`langfuse-worker:4`，digest `44d58fc7…/272161cf…/95286937…` 与 RESULT 一致）

| 场景 | 原报告 / 原始 JSON | 复跑 | 一致？ |
|---|---|---|---|
| `run_budget_and_modes_test.py --manage-stack`，test_a（USAGE 模式） | 1 条 observation，不存 input，$0.0033475，Redis 增加 0.0033475 | 相同 | ✅ |
| test_b（发现 #5） | NONE 模式下新建预算 key 报 400；在 USAGE 下建 $0.005/DAILY key 后切到 NONE，返回 200；随后 3 次调用都是 200，observation 0，Redis 增量 0；切回 USAGE 后两次 200，第 3 次 429；b6 对照相同 | 逐步相同，400 和 429 的原文也逐字相同；NONE 期间网关日志都是 `capture_complete=false`，没有出现 `ai_gateway::spend` | ✅ |
| test_c（发现 #1 的对照） | 默认 2 条 GENERATION、2.0×；关掉 `ANTHROPIC_OPEN_TELEMETRY` 后 1 条、不同 trace、1.0× | 相同 | ✅ |
| `setup_gateway.py` + `run_gateway_tests.py`（表 2.1，26 个用例） | `gateway_sdk_results.json` | 24/26 与原始 JSON 逐项相同 | ✅ |
| 其中 `early_stop` / `mid_fail` | RESULT 写的是 1955 token、$0.00075675、WARNING/ERROR；**但仓库里的 `gateway_sdk_results.json` 是 2077 token / $0.00258675 / DEFAULT，以及 `{}` / null / 不扣费** | 复跑结果与 **RESULT 文字一致**：两者都是 1955 / $0.00075675，Redis 都扣了 $0.00075675 | ⚠️ 结论成立，但原始 JSON 已过时 |

说明：
- 原始 JSON 产生于 02:52，当时的 `mock_bridge.py` 会缓冲 SSE。该文件 04:26 改成了非缓冲，之后的复测结果没有导出。所以 RESULT 的发现 #6 和表 2.1 这两行在仓库里没有证据，而且与原始数据矛盾。必须用新 bridge 重新导出 `gateway_sdk_results.json`。终审的产物在 `/tmp/rev-final/langfuse-gateway/out/gateway_sdk_results.json`，可以直接用。
- 表 2.2（`run_stack_tests.py`，各客户端插桩栈的 2×–3×）没有复跑，只有 sdk_only cache_read 一项通过 test_c 默认组复现。我用脚本重算了 `gateway_stack_results.json` 全部 21 行的倍数，都与 RESULT 一致：成本最低 **1.676×**（OI 1h），最高 **3.006×**（OLLM 流式）。

### 1.4 Helicone（`rev-helicone-*`，端口 45800–45846，上游 `9254d10e5f11`，按 RESULT 第 4 节从源码重建全栈，Postgres 写入本地测试账号）

| 场景 | 复跑 | 一致？ |
|---|---|---|
| 44 个场景的 ClickHouse 行（model、各项 token、cost） | 与 `results_raw.json` **44/44 逐字段相同** | ✅ |
| 44 条 Jawn `/v1/request/query-clickhouse` 的 `total_tokens` 和 cost | 44/44 相同（OpenAI cached 386、reasoning 1020） | ✅ |
| 5 组 Metrics `averageTokensPerRequest` | 5/5 相同（386、380、148、164、148） | ✅ |

RESULT 里有一处小错，不影响汇总：发现 2 写“实测 14/14 项均存为带日期 ID”。实际 `ant-alias-resolved/sonnet_4_6` 的响应 model 就是不带日期的 `claude-sonnet-4-6`，所以应是“13 项带日期，加 1 项价格表已注册的别名”。

---

## 2. SUMMARY.md：必须修改的文本

**S1（第 7 行，状态说明已过时）**
- 原文：`其中 **Helicone**、**SigNoz**、**Langfuse AI Gateway** 及 **Grafana Cloud** 在审核后由其他 agent 进行了补测或重跑。凡**尚未经 devin 二次复核**的补测结论，均已在下方“是否可以对外说”与“不能对外说的结论及原因”中明确隔离。`
- 改后：`其中 **Helicone**、**SigNoz**、**Langfuse AI Gateway** 及 **Grafana Cloud** 在审核后由其他 agent 补测或重跑，并已于 2026-12-01 经终审（[`REVIEW-final.md`](REVIEW-final.md)）独立复跑关键场景、结果一致；终审未复跑的部分在下表“实测 / 推测”列与第 3 节单独注明。`

**S2（第 22 行，Grafana Cloud 整行）**

问题有四个：
- 状态过时；
- 4 个键“静默丢弃”只是 Tempo 读回时缺失，键被没被转存到别处并没有查过；
- OpenLIT 指标失真是 SDK 行为传到了 Grafana Cloud 上，不是 Grafana 后端的缺陷，必须写明归属；
- 这是唯一使用了用户账号的测试，没有披露。

整行替换为：

`| **Grafana Cloud**（[`grafana-cloud/RESULT.md`](grafana-cloud/RESULT.md)） | 托管云可观测性平台（AI Observability 底座） | 托管 Tempo `weekly-r279` + Mimir `r419` + OpenLIT `1.45.0`（经用户授权使用其 Free Tier 账号，未调用真实模型 API） | **FIX**（wave2 时为空目录；补测已经终审复跑：键名探针、UTF-8 探针、16 MB 批量/单 span 一致） | 1. OTLP 写入后，Tempo 读回中缺少 `gen_ai.{input,output}.messages`、`gen_ai.system_instructions`、`gen_ai.tool.definitions` 4 个键（16 B 也一样），旧版 `gen_ai.prompt` 与 OpenInference `input.value` 保留；Loki 同期 0 条，是否被分流到 Agent Observability 等其他存储未查；<br>2. 托管 Tempo 同样在 2048 B 处按字节截断且不保证 UTF-8 完整（中文/emoji 尾部为非法 UTF-8 与 U+FFFD）；<br>3. 多层上限：HTTP 解压后 20 MiB 返回 413（gzip 无效）；内部 15 MiB 上限返回可重试 429，重试后 16 MB 请求撞到 7.5 MB 单 trace 上限，单 span 返回 422，批量返回 200 加 `partial_success`（OTel Python SDK 1.45.2 不解析，客户端无任何提示）；6 MB 多属性 trace 返回 200 后读回为空（1 次样本）。另：OpenLIT SDK 的 #18 / #8 / #19 / Gemini thinking 漏计原样进入 Mimir 指标（SDK 行为的传导，不是 Grafana 后端计价） | 实测（是否转存其他存储、7.5 MB 与 5 MB 两道上限的内部路由为推测） | **是（带限定）**：须注明“Tempo 读回缺失，非确认删除”与“使用用户账号” |`

**S3（第 25 行，Helicone）**
- 原文 `**FIX**（已补测修订；补测待 devin 复核）` → 改为 `**FIX**（已补测修订；终审从源码重建全栈复跑 44 场景，与 `results_raw.json` 逐条一致）`
- 原文 `实测 + 源码核对（真实 Anthropic API 别名响应 `model` 行为、兼容上游范围与 Jawn OTLP 为推测；44 场景全栈补测待复核）` → 改为 `实测 + 源码核对（真实 Anthropic API 别名响应 `model` 行为、兼容上游范围与 Jawn OTLP 为推测）`
- 原文 `**部分可说**：`total_tokens`/Metrics 漏数、OpenAI 计价、compose 缺陷可对外说（须限定源码栈）；mock 相关的 Anthropic `$0` 不对外说` → 改为 `**部分可说**：`total_tokens`/Metrics 漏数、OpenAI 计价、真实响应格式下（带 `usage.cache_creation`）Claude 1h/混合缓存计价准确、compose 缺陷可对外说（须限定源码栈）；mock 相关的 Anthropic `$0` 不对外说`
- 理由：README_SECTION 第 20 行已经对外写了“真实响应格式下 Claude 1h/混合缓存…成本全准”，SUMMARY 的“可说”清单里却没有，两份不一致。

**S4（第 27 行，SigNoz）**
- 原文 `**FIX**（已修复脚本并重跑修订）` → `**FIX**（已修复脚本并重跑修订；终审完整复跑 Phase 1+2 共 23 组，逐项一致）`
- 原文 `**是**（看板公式建议公开发布前复核上游 issue）` → `**是**（2026-12-01 已检索上游 issue/PR，未见同类报告）`

**S5（第 30 行，Langfuse AI Gateway）**
- 原文 `**FIX**（静态核对通过；#5 已补测，**待 devin 复核**）` → `**FIX**（终审已复跑预算/摄取模式补测与表 2.1 全部 26 个用例；`gateway_sdk_results.json` 中 `early_stop`/`mid_fail` 两条须用新版 `mock_bridge.py` 重新导出）`
- 原文 `2. 当应用自己的 OTel（哪怕仅 Anthropic SDK 自带 tracing）也导出到同一 Langfuse 项目时，同 trace 产生 2×–3× 重复计费；` → `2. 当应用自己的 OTel（哪怕仅 Anthropic SDK 自带 tracing）也导出到同一 Langfuse 项目时，同一调用落库 2–3 份用量（token 2.000×–3.000×，成本 1.676×–3.006×）；`
  - 理由：OI 1h 是 1.676×，OLLM 1h 是 2.676×，OLLM 流式是 3.006×，“2×–3× 计费”与数据不符。
- 原文 `（#5 切 `NONE` 后预算失效已补测留证，待 devin 复核）` → `（#5：UI 禁止在 `NONE` 下新建预算，却允许已有预算 Key 的组织切到 `NONE`，且没有警告；切换后预算不再执行，实测）`
- 原文 `实测（devin 仅做静态原始 JSON 核对，未独立复跑容器；发现 #5 补测待复核）` → `实测（终审复跑；表 2.2 客户端插桩栈倍数仅复跑 sdk_only 一项，其余为原始 JSON 重算；#5 的合规影响为推测）`
- 原文 `**部分可说**：主结论与 #1/#2/#3/#4/#6 可说（须注明未独立复跑）；**发现 #5 在 devin 复核前不对外说**` → `**是（带限定）**：#1 须写明是部署配置问题；#5 须写明“官方文档未说明 `NONE` 与预算的交互”`

**S6（第 17、46 行，Tempo 的“静默丢弃”）**

wave1 复跑确认：服务端有 `TRACE_TOO_LARGE` warn 日志和 `tempo_discarded_spans_total` 指标；wave1 定稿的说法是“返回 HTTP 200 之后被丢掉”，没有“静默”二字。
- 第 17 行原文 `超 `max_bytes_per_trace`（5 MB）的 trace 返回 HTTP 200 后静默丢弃` → `超 `max_bytes_per_trace`（5 MB）的 trace 返回 HTTP 200 后被丢弃（对发送方静默，服务端有 `TRACE_TOO_LARGE` warn 与 `tempo_discarded_spans_total` 指标）`
- 第 46 行原文 `but traces over 5 MB are silently dropped after returning HTTP 200.` → `but traces over 5 MB are dropped after returning HTTP 200 (silent to the sender; Tempo logs a warning and counts the discard).`

**S7（第 64–66 行，Grafana Cloud 的一句话结论）**，整条替换为：
- 中文：`**Grafana Cloud（AI Observability 底座，经用户授权使用其 Free Tier 账号测试）**：OTLP 写入后，托管 Tempo 读回中缺少 OTel GenAI 的 4 个内容属性（`gen_ai.input.messages` 等，哪怕只有 16 字节；是否转存到其他存储未查），其余属性在 2048 字节处按字节截断，中文和 emoji 会变成乱码；16 MB 的 span 先收到可重试的 429，重试后批量请求返回 200 并在 `partial_success` 里说明丢了这一条，而 OTel Python SDK 不读这个字段，客户端毫无提示；Mimir 里的 token 与成本指标完全照搬 OpenLIT SDK 的缺陷（输入不含缓存、1 小时缓存少算 32%、无 usage 时按字符估算、Gemini thinking 漏计 70%）。`
- English：`**Grafana Cloud (AI Observability backend, tested with the user's Free Tier account)**: after OTLP ingest, hosted Tempo returns spans without the four OTel GenAI content attributes (`gen_ai.input.messages` etc., even at 16 bytes; whether they are routed to another store was not checked) and truncates other attributes at 2,048 bytes mid-character; a 16 MB span gets a retryable 429, then the retried batch returns HTTP 200 with a `partial_success` the OTel Python SDK never reads; Mimir metrics inherit OpenLIT SDK's errors (cache-less input, 1h cache −32%, char-based estimates, Gemini thinking −70%).`

**S8（第 97–98 行，Langfuse 的一句话结论）**
- 中文原文 `同 trace 会出现 2–3 份用量、成本翻倍甚至更多；不支持 Gemini 原生接口，也不单独记录 Anthropic thinking token。（“切到 `NONE` 后预算失效”已补测留证，待 devin 复核前不对外说；本服务审核为静态核对，未独立复跑容器。）` → `同一调用会落 2–3 份用量（成本 1.7–3.0 倍）；不支持 Gemini 原生接口，也不单独记录 Anthropic thinking token；另外，把已有预算 Key 的组织切到 `NONE` 摄取模式后，预算不再执行，且没有任何提示。`
- 英文原文 `but doubles or triples billing if app-side OTel (even Anthropic's built-in tracing) exports to the same Langfuse project, lacks native Gemini routing, and drops Anthropic thinking-token breakdown (audited statically from raw JSON; the `NONE`-mode budget finding awaits devin re-audit).` → `but records 2–3 usage copies (1.7–3.0× cost) if app-side OTel (even Anthropic's built-in tracing) exports to the same Langfuse project, lacks native Gemini routing, drops Anthropic thinking-token breakdown, and stops enforcing existing key budgets once the org is switched to `NONE` ingestion, without warning.`

**S9（第 3 节“不能对外说”的表）**
- 第 108 行 Grafana Cloud 整行替换为：`| **Grafana Cloud** | “Grafana Cloud 主动删除 GenAI 内容属性”（确定性措辞）；“7.5 MB / 5 MB 上限分别来自哪一层”；Free Tier 速率限制参数对付费租户的适用性 | 只实测了 Tempo 读回缺失与 Loki 0 条，没有查 Agent Observability（需 `agento11y.record=true` 主动开启）等其他存储；云端内部路由是黑盒；只测了 Free Tier。 |`
- 第 109 行 Langfuse #5 整行**删除**（终审已复跑，并入 S5）。
- 第 110 行原因列中的 `，且补测 44 场景待 devin 复核` **删除**。
- 第 121 行原因列中的 `另看板命中率公式在公开发布前建议复核上游 issue 查重。` **删除**。

**S10（第 127 行，第 4 节导语与事实不符）**
- 原文：`严格遵守 [`PROTOCOL.md`](PROTOCOL.md) 规则（不注册账号、不使用用户凭证、不调用真实云端模型 API），以下服务未纳入实测：`
- 改后：`除 Grafana Cloud 外（经用户授权使用其 Free Tier 账号，仍未调用真实模型 API，属 [`PROTOCOL.md`](PROTOCOL.md) “不使用用户凭证”的明示例外），均遵守 PROTOCOL 规则（不注册账号、不使用用户凭证、不调用真实云端模型 API）；以下服务未纳入实测：`

---

## 3. README_SECTION.md：必须修改的文本

**R1（第 3 行，状态说明已过时）**
- 原文：`未测云服务与待复核项（如 Grafana Cloud 补测、Langfuse AI Gateway #5 补测等）的完整清单见 [`industry/SUMMARY.md`](industry/SUMMARY.md)。`
- 改后：`未测云服务、使用用户账号测试的 Grafana Cloud，以及各项未对外结论的完整清单见 [`industry/SUMMARY.md`](industry/SUMMARY.md)。`

**R2（第 5 行，Grafana Cloud 的状态与凭证使用没有披露）**
- 原文：`；Grafana Cloud 审核时未完成（后续已补测，待复核，暂不计入下方已确认结论）。`
- 改后：`；Grafana Cloud 是唯一的例外：经用户授权使用其 Free Tier 账号测试（未调用真实模型 API），已通过终审复跑，结论见 SUMMARY（未计入下表的“本地运行 15 款”）。`
- 如果决定把 Grafana Cloud 放进总表：把 SUMMARY S2 的发现精简成一行加入，同时把本行和第 3 行的“15 款”一并改掉。

**R3（第 25 行，Langfuse 总表行）**
- 原文 `但客户端 OTel（哪怕仅 Anthropic SDK 自带 tracing）同发 Langfuse 会产生 2×–3× 重复计费；不支持 Gemini 原生接口，不单独记录 Anthropic thinking（本项审核为静态原始 JSON 核对，未独立复跑容器）`
- 改后 `但客户端 OTel（哪怕仅 Anthropic SDK 自带 tracing）同发 Langfuse 会落 2–3 份用量（成本 1.676×–3.006×）；不支持 Gemini 原生接口，不单独记录 Anthropic thinking；组织切到 `NONE` 摄取模式后已有 Key 的预算不再执行（无警告）`

**R4（第 53 行标题、第 56 行，Tempo 的“静默”）**
- 第 53 行原文 `超 5 MB trace 返回 HTTP 200 后静默丢弃**` → `超 5 MB trace 返回 HTTP 200 后被丢弃（对发送方静默）**`
- 第 56 行原文 `OTLP 客户端收到 **HTTP 200**，随后被服务端静默丢弃（` → `OTLP 客户端收到 **HTTP 200**，随后被服务端丢弃（发送方无感知；服务端有 `TRACE_TOO_LARGE` warn 与 `tempo_discarded_spans_total` 指标；`

**R5（第 54 行，把推测写成了实测）**
- 原文：`实测 17/17 mock 场景的 JSON 内容属性全部被截断为非法 JSON（2048 B 约合 500 英文 token，生产中常规 LLM 调用几乎都会触发）。`
- 改后：`实测 17/17 mock 场景（含约 8.7 KB system prompt）的 JSON 内容属性全部被截断为非法 JSON（推断：2048 B 约合 500 英文 token，生产中常规 LLM 调用大多会触发）。`

**R6（第 58–60 行，发现 #28 的外推与 gzip 说法过度）**
- 第 58 行标题原文 `**发现 #28：Collector 传输层超限拒收连 `otelcol_receiver_refused_spans_total` 指标也为 0；` → `**发现 #28：Grafana Alloy 与 SigNoz Collector 传输层超限拒收连 `otelcol_receiver_refused_spans_total` 指标也为 0（上游 otelcol-contrib 未测）；`
- 第 59 行原文 `- 回答了 #22 中“Collector 内部指标是否计数”的未测项：` → `- 部分回答了 #22 中“Collector 内部指标是否计数”的未测项（仅在以下两个发行版上实测；上游 otelcol-contrib 未测，推断相同）：`
- 第 60 行原文 `四家均实测 `45 × 250 KiB`（OpenInference 约 23.1 MB）经 HTTP Batch 整批丢失（**0/45**，客户端收 `400 Bad Request` 不重试，gzip 同样按解压后大小校验无效，服务端 0 行报错日志）。` → `四家均实测 `45 × 250 KiB`（OpenInference 约 23.1 MB）经 HTTP Batch 整批丢失（**0/45**，客户端收 `400 Bad Request` 不重试，服务端 0 行报错日志）；Jaeger、ClickStack、SigNoz 另实测 HTTP + gzip 同样按解压后大小校验、无效（Alloy 未测 HTTP + gzip，见其 RESULT 局限 2）。`

**R7（第 73 行，推测没有标注）**
- 原文 `且无法感知缓存命中（真实流量下命中缓存的调用会被按全价高估）。` → `且无法感知缓存命中（推断：真实流量下命中缓存的调用会被按全价高估；本测试中 mock 回复正文仅 2 token，实测总成本为 0.679×）。`

**R8（第 83 行，#33 的 Langfuse 部分）**
- 原文 `- **Langfuse AI Gateway `4.88.0`**（审核静态核对原始 JSON，未独立复跑容器）：` → `- **Langfuse AI Gateway `4.88.0`**（终审复跑；客户端插桩栈倍数除 sdk_only 外为原始 JSON 重算）：`
- 原文 `同一条 trace 内落库 **2–3 条 `GENERATION`**，成本变成 **2.0×–3.0×**（OpenAI + OpenLLMetry 叠加 #14 达 **2.699×**）` → `同一调用落库 **2–3 条 `GENERATION`**（token 2.000×–3.000×），成本 **1.676×–3.006×**（OpenAI + OpenLLMetry 叠加 #14 为 **2.699×**；OpenInference 未注入 `traceparent` 时两条分属不同 trace）`
- 理由：OpenAI × OpenInference 的 `same_trace_count=1`，“同一条 trace 内”不成立。

**R9（第 90 行，推测没有标注）**
- 原文 `拆成 2 个 span 且**双倍存储 prompt**（加速触碰 OTLP 4 MiB 墙）` → `拆成 2 个 span 且**双倍存储 prompt**（推断：会更快触碰 OTLP gRPC 4 MiB 上限）`

**R10（英文索引表）**
- 第 102 行原文 `OTLP/HTTP 20 MiB batches also drop whole silently even with gzip (verified on Jaeger, Alloy, ClickStack, SigNoz)` → `OTLP/HTTP 20 MiB batches also drop whole silently (verified on Jaeger, Alloy, ClickStack, SigNoz; gzip verified ineffective on Jaeger, ClickStack, SigNoz)`
- 第 107 行原文 `exporting app-side OTel alongside Langfuse Gateway to the same project bills 2×–3×` → `exporting app-side OTel alongside Langfuse Gateway to the same project records 2–3 usage copies (1.68×–3.01× cost)`

---

## 4. 对外发布 `industry/` 前必须处理的问题（不涉及汇总文本，但会泄露信息或破坏证据链）

1. **Grafana 账号标识**。不是令牌，但能定位到用户本人的账号。
   - 出现位置：`grafana-cloud/RESULT.md` 第 13、19、160、166、175 行（带个人用户名的 stack 子域名、实例 ID、租户 ID；本文不复述具体值），`gc_common.py` 第 15/19 行，`raw_limits_results.json`（错误原文里的租户 ID）。
   - 处理：分别替换为 `<stack>.grafana.net`、`<instance-id>`、`<tenant-id>`。
   - 另外，RESULT 第 6 行的 `~/.tracecheck-secrets/grafana.env` 建议改写成“本地凭证文件”。
2. **本机路径**。
   - `helicone/run_proxy_tests.py:322` 把输出写死为 本机绝对路径：既泄露路径，复跑时还会覆盖仓库里的原始数据。应改成相对 `__file__` 的路径。
   - `alloy/RESULT.md:24`；`mlflow/raw_autolog.json`、`mlflow/raw_otlp_backend.json`、`instrumentors/raw_results.json` 里有多处本机绝对路径（`/Users/<用户名>/...`）。
3. `laminar/.env` 仍在目录里，wave3 已指出这个问题。另外 `signoz/deploy/compose.yaml` 和 `test_scenarios.py` 里有本地测试密码，只是本地值，可以保留，但建议注明。
4. **证据链需要补齐**：
   - `langfuse-gateway/gateway_sdk_results.json` 用新版 `mock_bridge.py` 重新导出，见 1.3；
   - `grafana-cloud/` 补存 422 与 PartialSuccess 的原始响应（或引用本文 1.1），并把“5 次”改成实际次数，同时补上 `single16m`/`batch16m` 的脚本；
   - `helicone/RESULT.md` 里的“14/14 均存为带日期 ID”改为“13 项带日期 + 1 项已注册别名”。

## 5. 已核对、无需修改的部分（摘要）

- **Wave1/2/3 的 12 个服务**：总表和一句话结论中的数字都已对照对应 RESULT 和 REVIEW 核过，包括 0.676×、0.840×、0.301×、49.3%、386/2306、380/1020、24 个场景、5 MiB / 12×250 KiB、18 MiB、32 MiB 等。
- **“不得对外”的条目**：LiteLLM #6、Laminar 的 candidates 累加、MLflow 不带限定的 1h 说法、Helicone mock 造成的 `$0`、ClickStack 鉴权、OpenLIT 的“绝对不算成本”，都没有进入 README_SECTION。
- **泄露检查**：SUMMARY 和 README_SECTION 里没有令牌、没有本机路径，也没有 Grafana 账号标识。
- **SUMMARY 第 3 行的数量**：“15 个目录 / 16 个产品”计数正确；README 总表也确实是 15 行。
