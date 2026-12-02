[English](CHANGES.md) | 中文

# 审核意见修订清单（对照 `REVIEW.md`）

修订日期：2026-12-01。本轮未调用 Grafana Cloud 或任何外部服务，未修改根 `README.md`，未执行 git 提交，未发帖。

## 逐条修订核对（M1–M10）

| 编号 | 审核意见摘要 | 状态 | 修改文件与具体改动 |
|---|---|---|---|
| **M1** | 账号标识与本机路径泄露（`RESULT.md` 4 处、`raw_results.json` 2 类、`ao_common.py` 2 处硬编码） | ✅ 已改 | 1. `RESULT.md`：删除第 27 行真实 `org_id`；第 46 行改为 `https://<stack>.grafana.net` 与实例 ID `<instance-id>`；第 56 行改为 `用户名 <instance-id>`；第 68 行移除真实服务账号名，改为 `（Viewer 角色服务账号）`。<br>2. `raw_results.json`：将 `prom_snapshot.usage_gen_rate.result[0].metric` 中的 `id`、`org_id`、`stack_id` 替换为 `"<instance-id>"` / `"<org-id>"` / `"<instance-id>"`；将 5 处 `stderr_tail` 的路径前缀统一改为仓库相对路径 `industry/grafana-agent-o11y/run_one.py:...`（确认无任何本机绝对路径残留）。<br>3. `ao_common.py`：移除硬编码实例 ID 与栈 URL，仅留占位符常量，改为在 `load_secrets()` / `get_instance_id()` / `get_grafana_base()` / `get_otlp_traces_url()` 中从 `~/.tracecheck-secrets/grafana.env`（或环境变量）读取 `GRAFANA_INSTANCE_ID`、`GRAFANA_URL`（以及可选的 `GRAFANA_OTLP_BASE`）。同步更新 `run_one.py` 与 `test_matrix.py` 调用 `get_otlp_traces_url()`，并在 `test_matrix.py` 写盘前自动脱敏 `usage_gen_rate` 标签及去掉仓库绝对路径前缀。 |
| **M2** | 发现 1 第三条“官方 `agento11y` SDK 自身也中招”前提与官方文档冲突；3.1–3.3 表 SDK 行与局限 2 须同步说明非文档路径 | ✅ 已改 | 1. `RESULT.md` 发现 1 标题及第三条按审核建议重写：明确说明本次因缺 `sigil:write` 未走 `generations:export`，而是对 SDK 发出的 OTel span 打了资源级 `agento11y.record=true`（官方文档明确警告这可能产生重复记录），并写明原生 `generations:export` 路径是否重复**未测**；删除“必须设置 `ANTHROPIC_OPEN_TELEMETRY=false` 才能消除”的绝对说法。<br>2. `RESULT.md` 第 2.2 节、第 3 节顶部说明、表 3.1/3.2/3.3 全部 `agento11y SDK` 行的“插桩栈”列均改为 `agento11y SDK（OTel span + record=true）`（保留原括号后缀），表 3.1 结论列同步改为“非文档路径下与 `anthropic 1.17` 撞双根 2×（原生 `generations:export` 未测）”。<br>3. `RESULT.md` 第 5 节局限 2 明确补充：表 3.1–3.3 全部 `agento11y SDK` 行均走的是官方文档不推荐的 OTel opt-in 路径，不代表原生 `generations:export` 行为。 |
| **M3** | “不对任何形式的重复 span 去重”措辞超出测试范围；需补文档依据 | ✅ 已改 | `RESULT.md` 发现 1 标题与首条将“任何形式的”改为“父子与双根两种形式的”，注明仅测了 `span_id` 不同的两种形式、**未测**同一 `trace_id+span_id` 重复投递（并在第 5 节局限 3 同步列出），同时引用官方文档原文说明重复 opt-in 产生重复记录属于文档已说明的行为，并非暗藏缺陷。 |
| **M4** | 账单层面“不去重”证据不足（`60.78` 无据、速率指标延迟大采样稀疏），须降级为推测 | ✅ 已改 | `RESULT.md` 第 1.2 节与发现 1 第四条均删除无存档依据的 `60.78 generations`，按审核口径改写并标注为**推测**：说明成本指标已实测翻倍，按文档定义很可能双倍消耗 generation 配额，而账单速率指标 2 天窗口积分约 63（含冒烟与调试流量，延迟大且采样稀疏），仅与方向一致，精度不足以作为定量证据。 |
| **M5** | 1.1 节缺 Free 计划证据，“不会产生意外账单”为推论而非文档原文；Evals & Guards `0 tokens` 无证据 | ✅ 已改 | 1. `RESULT.md` 第 1.1 节第 24 行改为准确引述文档原文（Free 计划为 hard limit，不能购买额外 generations）。<br>2. 第 27 行按审核实测结果重写：写明 `grafanacloud_org_info` 标签 `org_grafana_cloud="free"`、`org_contract_type="none"`、`included_usage = 30000`、`total_overage / ai_tokens_overage / traces_overage = 0`（注明为独立审核复核确认、原 `raw_results.json` 未存档），并将“不会产生费用”明确标为**推论**。<br>3. 第 1.2 节第 37 行将“Evals & Guards 消耗为 `0 tokens`”改为“未启用 evaluations/guards；独立审核复核 `grafanacloud_org_ai_tokens_overage = 0`（原 `raw_results.json` 未存档）”。 |
| **M6** | 缓存写入属性“规范名”写反（`cache_write.input_tokens` 为新仓库规范名，`cache_creation.input_tokens` 为已迁移旧版） | ✅ 已改 | `RESULT.md` 发现 2、表 3.1（第 118/121 行）与表 3.4（`probe-anth-dot-cw-nosem`、`probe-anth-creation-nosem`）统一改写：将 `gen_ai.usage.cache_write.input_tokens` 标为“新版 OTel GenAI 规范名”，将 `gen_ai.usage.cache_creation.input_tokens` 从“OpenLLMetry/OpenLIT 非规范”改为“旧版语义约定名 `gen_ai.usage.cache_creation.input_tokens`（OpenLLMetry/OpenLIT 仍在使用）”。 |
| **M7** | 多项写为“实测”的内容在 `raw_results.json` 中无存档证据（插件版本/`jsonData`、401、403/`plugin.json`、`30000`、`60.78`、冒烟 Tempo 读回与 `module.js` 引文） | ✅ 已改 | 因本轮不访问外部服务，采用审核方案二全部改为明确标注：<br>- 第 2.1 节（插件版本 `1.35.0`、`updated: 2026-11-23`、`jsonData`）、第 2.2 节与局限 1/2（401、403 与 `plugin.json` 授权说明）、发现 7（`module.js` 引文与冒烟 Tempo 读回）均改标为**运行时观察，未存档，未经审核复核**；<br>- 审核已独立复核的项（`30000`、Free 计划标签、`overage=0`，以及发送带 `gen_ai.input.messages` 但 Tempo 读回不带的现象）分别如实标注“由独立审核复核确认，原 `raw_results.json` 未存档”；<br>- `60.78` 已按 M4 删除并降级为推测。 |
| **M8** | 发现 3（1h 缓存）归因须拆分插桩层与服务端 | ✅ 已改 | `RESULT.md` 发现 3（及表 3.1 OpenLLMetry 1h 行）补入归因拆分：明确指出 OpenLLMetry/OpenInference/OpenLIT 的 span 不带 TTL 信息（且 OTel 规范无 1h 标准属性），其少算根源在插桩层；可归因于服务端的证据是价格目录缺少 1h 单价，以及服务端忽略了 `sdk_only` 与 `probe-anth-1h-ttl` 携带的私有 1h 属性 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens`。 |
| **M9** | 发现 5 第 1 条“严重 SDK 缺陷”措辞收敛 | ✅ 已改 | `RESULT.md` 表 3.1（第 139 行）、表 3.2（第 159 行）与发现 5 标题及第 1 条全部收敛为“SDK 行为不一致：Chat Completions / Messages 流在只传 `events`（不传 `final_response`）时不从 chunk 中提取 usage（Responses 流会），导致 token 与成本全部丢失”，并注明 `StreamSummary` 本身提供了 `final_response` 字段及对应源码函数名。 |
| **M10** | `test_matrix.py` 硬编码已删除的 `/tmp/ind-agento11y-*-venv` 路径，无法按原样复跑 | ✅ 已改 | 1. 修改 `test_matrix.py`：移除硬编码 `/tmp` venv 路径，改为通过 `uv run -q --no-project --with …` 拉起 `openllmetry`、`openinference`、`sdk_only`、`agento11y` 与合成探针环境（精确钉住原测试包版本）；对需要 `--override overrides.txt` 的 `openlit` 栈，支持环境变量 `AGENTO11Y_OPENLIT_PYTHON` 或自动创建并在结束后清理临时 override 虚拟环境。<br>2. 在 `RESULT.md` 第 6 节补全 `grafana.env` 占位配置模板、离线分析命令、完整矩阵命令以及全部 4 套环境的精确 `uv run` / `uv pip install --override` 复现命令。 |

## 其他产出与合规检查

- **新增 [`README_SECTION.md`](README_SECTION.md)**：标题为 `## Grafana Agent Observability（2026-12-01）`，仅收录经 `REVIEW.md` 认可、可对外发布的实测结论（剔除所有未存档/未复核项及推测项），新发现编号为 `#36`、`#37`，并附符合根 `README.md` 格式的英文索引表新增行。根 `README.md` 未作任何修改。
- **合规自检**：
  - 未调用 Grafana Cloud 或任何外部服务。
  - 未提交 git，未发帖。
  - 全部改动文件（`RESULT.md`、`raw_results.json`、`ao_common.py`、`run_one.py`、`test_matrix.py`、`README_SECTION.md`、`CHANGES.md`）均不含本机绝对路径、真实令牌或真实账号标识（`org_id`、实例 ID、栈子域名、服务账号名）。
