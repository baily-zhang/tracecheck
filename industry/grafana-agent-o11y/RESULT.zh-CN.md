[English](RESULT.md) | 中文

# Grafana Cloud Agent Observability 测试报告

> 角色：Grafana Cloud 托管 AI Agent 可观测性应用（原 AI Observability，2026 年 7 月 GA；插件 ID `grafana-agento11y-app`），支持自有 `agento11y` SDK（`generations:export`）及 OpenTelemetry 原生接入（`agento11y.record=true`），在服务端入库时解析用量并按目录/租户价格表计价。
> 测试日期：2026-12-01。所有结论均已明确标注 **实测**、**运行时观察（未存档）** 或 **推测**。所有凭证均仅在内存中从 `~/.tracecheck-secrets/grafana.env` 读取，未打印、记录或写入任何文件；未调用任何真实模型 API。

---

## 1. 定价与免费额度核实（硬性前提）

### 1.1 官方定价与额度结论

根据 Grafana 官方定价页与 Agent Observability 计费文档（查阅日期 `2026-12-01`）：

- **官方文档链接**：
  - Agent Observability 计费说明：<https://grafana.com/docs/grafana-cloud/platform/pricing-and-usage/agent-observability/>
  - Grafana Cloud 官方定价页：<https://grafana.com/pricing/>
  - Grafana Cloud Free Tier 说明：<https://grafana.com/products/cloud/free-tier/>
- **计费维度（三套独立计量）**：
  1. **Generations（生成次数）**：被监控的应用/Agent 每调用一次 AI 模型并导出，计为 1 次 generation（单次 Agent 任务若触发多次模型调用，计为多次 generation）。
  2. **Evaluation and Guard Tokens**：LLM 评测器（LLM judge）与同步防护栏（guards）消耗的系统发起 token，从组织级 `system initiated token pool` 扣除（与 Grafana Assistant 等功能共享）。
  3. **Standard Telemetry**：SDK/OTel 发出的 traces、metrics、logs 按 Grafana Cloud 标准遥测计费与额度另算。
- **计费生效日期**：文档明确标注 Generations 与 Evaluation/Guard Tokens 计量与计费自 **2026 年 10 月 1 日** 起生效。
- **免费版（Free Plan）与付费版（Pro Plan）额度**：
  - **Free Plan（$0/月）**：包含 **30,000 generations / 月** + **25M system-initiated tokens / 月（Evals & Guards）** + 标准 Grafana Cloud 免费遥测额度（10k active metric series、50 GB logs/traces、14 天保留）。文档原文：Free 计划为 hard limit，不能购买额外 generations（*"On the Free plan this is a hard limit, and you can't purchase additional generations."*）。
  - **Pro Plan（$19/月平台费起）**：包含同等的 30,000 generations / 月与 25M tokens / 月免费额度，超额后按量计费：**`$1.50 / 1,000 generations`**、**`$2.00 / 1M evaluation & guard tokens`**。
- **用户实例实测确认（实测；`included_usage = 30000` 为原测试运行时读回、未存档，经审核复核；`org_info` 与三项 overage 由审核首次实测，均未存档于 `raw_results.json`）**：
  - 实测 `grafanacloud_org_info` 标签 `org_grafana_cloud="free"`、`org_contract_type="none"`，即本账号为 Free 计划；`grafanacloud_org_agent_o11y_generations_included_usage = 30000`；`grafanacloud_org_total_overage = 0`、`grafanacloud_org_ai_tokens_overage = 0`、`grafanacloud_org_traces_overage = 0`。按文档，Free 计划的 generation 额度是硬上限、不能加购，因此本测试不会产生费用（**推论**）。

### 1.2 本次测试实际消耗统计（实测）

- **5% 硬性红线**：`30,000 × 5% = 1,500 generations`。
- **本次实际发送量**：
  - 1 条 OTel 冒烟探针 span（`ao-smoke-1796136216`）
  - 47 个真实 mock 场景（共发出 63 条 span，其中 9 条 OpenInference 因缺 `gen_ai.*` 必填字段未被 Agent Observability 摄取）
  - 10 个合成机制探针（共发出 12 条 span，其中 2 条为 opt-out 对照未摄取）
  - **合计发送 76 条 OTel span，命中 Agent Observability 摄取条件的合格 span 共 65 条**（占月免费额度 `30,000` 的 **`0.22%`**，远低于 `5%` 红线）。
  - 账单速率指标 `grafanacloud_agent_observability_instance_generation_items_per_second` 延迟较大且采样稀疏（2 天窗口内仅 21 个样本），独立审核复核 2 天窗口积分约为 63（含冒烟与调试流量），与“不去重”方向一致，但精度不足以作为本次流量的定量计量证据（**推测**；单次瞬时读回快照存档于 `raw_results.json`）。本次未启用 evaluations/guards；独立审核复核 `grafanacloud_org_ai_tokens_overage = 0`（原 `raw_results.json` 未存档）。

---

## 2. 服务版本、接入方式与运行配置

### 2.1 云端服务版本（运行时观察，未存档）

经 `GET /api/plugins/grafana-agento11y-app/settings` 读回（**运行时观察，未在 `raw_results.json` 存档，未经审核复核**；其中 `grafanacloud-prom` 与 `grafanacloud-usage` 的 PromQL 读回已存档）：
- **Grafana Cloud 实例**：`https://<stack>.grafana.net`（区域 `prod-ca-east-0`，实例 ID `<instance-id>`）
- **Agent Observability 插件**：`grafana-agento11y-app` 版本 **`1.35.0`**（`updated: 2026-11-23`，`enabled: true`，后端可执行文件 `gpx_agento11y_app`）
- **后端服务端点**（来自插件 `jsonData`）：
  - `agento11yApiURL`：`https://agento11y-prod-ca-east-0.grafana.net`
  - `otlpGatewayUrl`：`https://otlp-gateway-prod-ca-east-0.grafana.net`
  - 关联数据源：`prometheusDatasourceUID="grafanacloud-prom"`、`tempoDatasourceUID="grafanacloud-traces"`

### 2.2 接入方式（文档核对 + 实测）

1. **OpenTelemetry 原生接入**（文档：<https://grafana.com/docs/grafana-cloud/observe-and-act/agent-observability/get-started/opentelemetry/>）：
   - **端点与认证**：直接发往标准 OTLP/HTTP 网关 `https://otlp-gateway-prod-ca-east-0.grafana.net/otlp/v1/traces`（仅支持 HTTP，Basic Auth，用户名 `<instance-id>`，密码 `GRAFANA_OTLP_TOKEN`，只需 `traces:write`）。
   - **Opt-in / Opt-out**：设置资源属性 `OTEL_RESOURCE_ATTRIBUTES="agento11y.record=true"`，或在单条 span 上设 `agento11y.record=True`；可用 span 属性 `agento11y.record=False` 排除个别 span（均已实测生效）。
   - **必填语义属性**：`gen_ai.operation.name`（文档列明 `chat` / `generate_content` / `text_completion` / `invoke_agent`，实测还兼容 `agento11y` SDK 发出的 `generateText` / `streamText`）、`gen_ai.provider.name`、`gen_ai.request.model`。
   - **可选属性**：`gen_ai.agent.name`（未设置时自动回退至资源属性 `service.name`，实测确认）、`gen_ai.conversation.id`、内容属性 `gen_ai.input.messages` / `gen_ai.output.messages`。
2. **Agent Observability 自有 Python SDK**（文档：<https://grafana.com/docs/grafana-cloud/observe-and-act/agent-observability/reference/sdks/python/>）：
   - **安装包**：`agento11y==0.23.0` 与 provider helper `agento11y-anthropic==0.23.0`、`agento11y-openai==0.23.0`、`agento11y-gemini==0.23.0`。
   - **直连认证限制（运行时观察，未存档，未经审核复核）**：SDK 原生 `POST https://agento11y-prod-ca-east-0.grafana.net/api/v1/generations:export` 需要具备 `sigil:write` 权限的令牌；使用 `GRAFANA_OTLP_TOKEN`（仅 OTLP 权限）发空批次时运行时观察到报错：
     ```text
     HTTP 401 {"status":"error","error":"authentication error: invalid scope requested"}
     ```
   - **本地 mock 测试方法**：`agento11y` 的 `ClientConfig` 支持注入自定义 `generation_exporter` 与 `tracer_provider`，且其 provider helper（`agento11y_anthropic.messages.*`、`agento11y_openai.chat.completions.*`、`agento11y_gemini.models.*`）通过回调包装用户自己的客户端实例，可直接指向本机 mock。本次通过内存 `CapturingExporter` 完整捕获 SDK 原生 `Generation` 载荷，同时将 SDK 发出的 OTel span 打上资源级 `agento11y.record=true` 经 OTLP 网关发往 Grafana Cloud Agent Observability 实测服务端计价。**注意**：官方文档明确不建议对 SDK 已导出的调用再打 OTel `agento11y.record=true`（见发现 1 与第 5 节局限 2），因此下表所有 `agento11y SDK` 行的服务端成本仅反映“服务端如何给 SDK 发出的 OTel span 计价”，而非原生 `generations:export` 路径。
3. **读回通道与 RBAC 权限（权限探测为运行时观察，未存档；Prometheus / Tempo 读回为实测）**：
   - 运行时观察（未在 `raw_results.json` 存档，未经审核复核）：经 `GET /api/access-control/user/permissions` 与 `plugin.json` 检查，`GRAFANA_READ_TOKEN`（Viewer 角色服务账号）对 `grafanacloud-prom`、`grafanacloud-traces`、`grafanacloud-usage` 均拥有查询权限；对插件专属 HTTP API（`/api/plugins/grafana-agento11y-app/resources/query/{conversations,model-cards,settings}`）因 `plugin.json` 仅向 `Editor`/`Admin` 默认授予 `grafana-agento11y-app.data:read` 与 `conversations:read`，Viewer 调用返回：
     - `403 permission denied: grafana-agento11y-app.data:read required`
     - `403 permission denied: grafana-agento11y-app.conversations:read required`
   - **关键发现（实测）**：Agent Observability 服务端在消费 OTLP span 后，自动将**服务端计价结果**与**实际使用的目录价格表**写入 `grafanacloud-prom`（Viewer 完全可读）：
     - `agento11y_generation_cost_usd_total{context_tier, gen_ai_agent_name, gen_ai_provider_name, gen_ai_request_model}`（精确到 `$0.000001` 的服务端计算美元成本）
     - `agento11y_model_price_usd_per_1k_tokens{context_tier, gen_ai_provider_name, gen_ai_request_model, gen_ai_token_type}`（服务端公开目录单价）
   - 本次通过为每个场景分配唯一 `service.name`（`ao-1201095120-<slug>`，映射为 `gen_ai_agent_name`），在 `grafanacloud-prom` 中 100% 精确读回每个场景的独立服务端成本，并在 `grafanacloud-traces`（Tempo）与 `grafanacloud-usage` 中核验 span 保存与账单速率快照。

### 2.3 客户端包版本与本地 Mock 配置

所有本地 mock 运行于本机独占端口段 `46000–46099`（Anthropic `46011`、OpenAI `46012`、Gemini `46013`），未启动任何 Docker 容器。

| 插桩栈 | Provider SDK 版本 | OTel / 插桩包版本 | 备注 |
|---|---|---|---|
| `openllmetry` | `anthropic==2.15.0`, `openai==3.61.0`, `google-genai==3.6.1` | `opentelemetry-sdk==1.45.3`, `opentelemetry-instrumentation-{anthropic,openai,google-generativeai}==0.63.1` | 默认开启 `anthropic 2.15` 原生 tracing，另配 `ANTHROPIC_OPEN_TELEMETRY=false` 对照 |
| `openinference` | 同上 | `openinference-instrumentation-anthropic==3.3.9`, `openai==0.1.77`, `google-genai==1.6.7` | — |
| `openlit` | 同上（经 [`overrides.txt`](overrides.txt) 强制覆盖） | `openlit==1.45.0`（`disable_metrics=True`，仅发 OTel traces） | `openlit 1.45` 元数据声明 `anthropic<1`/`openai<3`，同前序报告用 `--override` |
| `agento11y` | **`anthropic==1.17.0`**, **`openai==2.54.0`**, **`google-genai==1.75.0`** | `agento11y==0.23.0`, `agento11y-{anthropic,openai,gemini}==0.23.0` | **包依赖强制锁定旧大版本**（`anthropic<2`, `openai<3`, `google-genai<2`） |

### 2.4 服务端目录价格表实测值 vs `PROTOCOL.md` 参考价

由 `grafanacloud-prom` 中 `agento11y_model_price_usd_per_1k_tokens` 实测读回（换算为每 1M tokens）：

| Provider / Model | `context_tier` | Input | Cache Read | Cache Write | Output | 与官方/PROTOCOL 价格对比 |
|---|---|---:|---:|---:|---:|---|
| `anthropic` / `claude-sonnet-4-5` | `base` | `$3.00/M` | `$0.30/M` | `$3.75/M` | `$15.00/M` | 与 Anthropic `claude-sonnet-4-5` 官方定价及 5m 缓存 1.25× 一致；**无 1 小时缓存写入（2× = `$6.00/M`）单价**。（注：`PROTOCOL.md` 所列 Claude 价格为 Sonnet 5.5 `$2/$10`，而本仓库 `run_one.py` 请求模型为 `claude-sonnet-4-5`，下表真值成本按 `claude-sonnet-4-5` 官方价 `$3/$15`、5m `$3.75`、1h `$6.00` 计算以与后端目录对齐。） |
| `openai` / `gpt-5` | `base` | `$1.25/M` | `$0.125/M` | — | `$10.00/M` | 与 `PROTOCOL.md` 完全一致 |
| `gemini` / `gemini-2.5-pro` | `base` | `$1.25/M` | `$0.125/M` | `$0.375/M` | `$10.00/M` | Input / Output / Cache Read 与 `PROTOCOL.md` 完全一致 |

---

## 3. 场景 × 插桩测试结果表

> 说明：本表“服务端成本”均实测读回自 `grafanacloud-prom` 的 `agento11y_generation_cost_usd_total{gen_ai_agent_name="ao-1201095120-<slug>"}`；`NONE (0 series)` 表示 Agent Observability 服务端未产生任何计费记录。**注意**：3.1 / 3.2 / 3.3 中全部 `agento11y SDK（OTel span + record=true）` 行的服务端成本，测的是服务端在资源级 `agento11y.record=true`（非文档推荐路径）下如何给 SDK 发出的 OTel span 计价，不代表原生 `generations:export` 路径。Anthropic / OpenAI / Gemini 真值 token 与按服务端模型目录价（含 Anthropic 1h 缓存 2× = `$6.00/M`）计算的真值成本如下：
> - Anthropic `cache_write`: `37 fresh + 1900 cw_5m, 111 out` → **`$0.008901`**
> - Anthropic `cache_read` / `stream`: `41 fresh + 1900 cr + 13 cw_5m, 123 out` → **`$0.00258675`**（6 位小数 `$0.002587`）
> - Anthropic `thinking`: `29 in, 800 out (含 650 thinking)` → **`$0.012087`**
> - Anthropic `cache_write_1h`: `37 fresh + 1900 cw_1h, 111 out` → **`$0.013176`**
> - OpenAI `cached` / Gemini `cached`: `86 fresh + 1920 cr (=2006 in), 300 out` → **`$0.0033475`**（6 位小数 `$0.003348`）
> - OpenAI `reasoning` / Gemini `thinking`: `120 in, 900 out (含 640 reasoning/thoughts)` → **`$0.009150`**

### 3.1 Anthropic（模型 `claude-sonnet-4-5`，29 组场景）

| 场景 | 插桩栈 | 发送 / Tempo 存入 Span | 发送的 Token 字段（`in / cr / cw / out`；`SDK_GEN`） | 服务端成本（`agento11y_generation_cost_usd_total`） | 真值成本 | 倍率（实测/真值） | 结论 |
|---|---|---:|---|---:|---:|---:|---|
| `create/cache_write` | `openllmetry`（默认） | 2 / 2（双根） | SDK: `1937/0/1900/111`; OLLM: `1937/0/1900/111` | **`$0.017802`** | `$0.008901` | **2.0000×** | ❌ 重复 span 计费 2 次（不去重） |
| `create/cache_read` | `openllmetry`（默认） | 2 / 2（双根） | SDK: `1954/1900/13/123`; OLLM: `1954/1900/13/123` | **`$0.005174`** | `$0.002587` | **2.0002×** | ❌ 重复 span 计费 2 次 |
| `create_stream/cumulative` | `openllmetry`（默认） | 2 / 2（双根） | SDK: `1954/1900/13/123`; OLLM: `1954/1900/13/124(#2)` | **`$0.005189`** | `$0.002587` | **2.0060×** | ❌ 2× 重复 + OLLM 流式 +1 输出（多 `$0.000015`） |
| `create/thinking` | `openllmetry`（默认） | 2 / 2（双根） | SDK: `29/0/0/800(reas=650)`; OLLM: `29/0/0/800` | **`$0.024174`** | `$0.012087` | **2.0000×** | ❌ 重复 span 计费 2 次（单条未重复收 reasoning） |
| `create/cache_write_1h` | `openllmetry`（默认） | 2 / 2（双根） | SDK: `1937/0/1900(含私有1h)/111`; OLLM: `1937/0/1900/111` | **`$0.017802`** | `$0.013176` | **1.3511×** | ❌ 2× 重复 × 0.6755×（1h 按 5m 价算） |
| `create/cache_write` | `openllmetry`（关 SDK） | 1 / 1 | OLLM: `1937/0/1900(cache_creation)/111` | **`$0.008901`** | `$0.008901` | **1.0000×** | ✅ 精确（服务端识别旧版 `cache_creation` 且按 inclusive 扣减） |
| `create/cache_read` | `openllmetry`（关 SDK） | 1 / 1 | OLLM: `1954/1900/13(cache_creation)/123` | **`$0.002587`** | `$0.002587` | **1.0001×** | ✅ 精确（6 位微美元舍入） |
| `create/cache_write_1h` | `openllmetry`（关 SDK） | 1 / 1 | OLLM: `1937/0/1900/111` | **`$0.008901`** | `$0.013176` | **0.6755×** | ❌ 1h 缓存写入按 5m 计价，少算 **32.45%**（OLLM span 不带 TTL 信息，根源在插桩） |
| `create/cache_write` | `sdk_only`（Anthropic 2.15） | 1 / 1 | SDK: `1937/0/1900(cache_write)/111` | **`$0.008901`** | `$0.008901` | **1.0000×** | ✅ 精确（识别新版 OTel 规范 `cache_write.input_tokens`） |
| `create/cache_read` | `sdk_only`（Anthropic 2.15） | 1 / 1 | SDK: `1954/1900/13(cache_write)/123` | **`$0.002587`** | `$0.002587` | **1.0001×** | ✅ 精确 |
| `create/cache_write_1h` | `sdk_only`（Anthropic 2.15） | 1 / 1 | SDK: `1937/0/1900(含私有1h=1900)/111` | **`$0.008901`** | `$0.013176` | **0.6755×** | ❌ 即使带 SDK 私有 1h 字段，服务端仍按 5m 计价（**-32.45%**） |
| `create/cache_write` | `openinference` | 1 / 1 | `llm.token_count.*`: `1937/—/1900/111`（无 `gen_ai.*`） | **NONE (0)** | `$0.008901` | **0×** | ❌ 完全不识别 OpenInference span |
| `create/cache_read` | `openinference` | 1 / 1 | `llm.token_count.*`: `1954/1900/13/123` | **NONE (0)** | `$0.002587` | **0×** | ❌ 完全不识别 OpenInference span |
| `create_stream/cumulative` | `openinference` | 1 / 1 | `llm.token_count.*`: `1954/1900/13/123` | **NONE (0)** | `$0.002587` | **0×** | ❌ 完全不识别 OpenInference span |
| `create/thinking` | `openinference` | 1 / 1 | `llm.token_count.*`: `29/—/—/800(reas=650)` | **NONE (0)** | `$0.012087` | **0×** | ❌ 完全不识别 OpenInference span |
| `create/cache_write_1h` | `openinference` | 1 / 1 | `llm.token_count.*`: `1937/—/1900/111` | **NONE (0)** | `$0.013176` | **0×** | ❌ 完全不识别 OpenInference span |
| `create/cache_write` | `openlit`（默认） | 2 / 2（父子） | SDK: `1937/0/1900/111`; OLIT: **`37`**`/0/1900/111` | **`$0.017691`** | `$0.008901` | **1.9875×** | ❌ 父子双 span 计费 2 次（`$0.008901 + $0.008790`） |
| `create/cache_read` | `openlit`（默认） | 2 / 2（父子） | SDK: `1954/1900/13/123`; OLIT: **`41`**`/1900/13/123` | **`$0.005051`** | `$0.002587` | **1.9526×** | ❌ 父子双 span 计费 2 次（`$0.002587 + $0.002464`） |
| `create_stream/cumulative` | `openlit`（默认） | 2 / 2（父子） | SDK: `1954/1900/13/123`; OLIT: **`41`**`/1900/13/123` | **`$0.005051`** | `$0.002587` | **1.9526×** | ❌ 同上（父子不去重 + OLIT exclusive 扣零） |
| `create/thinking` | `openlit`（默认） | 2 / 2（父子） | SDK: `29/0/0/800`; OLIT: `29/0/0/800` | **`$0.024174`** | `$0.012087` | **2.0000×** | ❌ 父子双 span 计费 2 次 |
| `create/cache_write_1h` | `openlit`（默认） | 2 / 2（父子） | SDK: `1937/0/1900/111`; OLIT: **`37`**`/0/1900/111` | **`$0.017691`** | `$0.013176` | **1.3427×** | ❌ 父子 2 次 + OLIT 扣零 + 1h 按 5m 计价 |
| `create/cache_write` | `openlit`（关 SDK） | 1 / 1 | OLIT: **`37`**`/0/1900/111`（exclusive，#18） | **`$0.008790`** | `$0.008901` | **0.9875×** | ❌ **fresh input 被扣成 0**（`max(0, 37-1900)=0`，丢 `$0.000111`） |
| `create/cache_read` | `openlit`（关 SDK） | 1 / 1 | OLIT: **`41`**`/1900/13/123`（exclusive，#18） | **`$0.002464`** | `$0.002587` | **0.9525×** | ❌ **fresh input 被扣成 0**（`max(0, 41-1913)=0`，丢 `$0.000123`） |
| `create/cache_write` | `agento11y SDK（OTel span + record=true）` | **2 / 2**（双根） | SDK(1.17): `1937/0/1900/111`; AO: `1937/0/1900/111(incl)`；GEN: `1937/0/1900/111` | **`$0.017802`** | `$0.008901` | **2.0000×** | ❌ 非文档路径（资源级 `record=true`）下与 `anthropic 1.17` 原生 span 撞双根 2×（原生 `generations:export` 未测） |
| `create/cache_read` | `agento11y SDK（OTel span + record=true）` | **2 / 2**（双根） | SDK(1.17): `1954/1900/13/123`; AO: `1954/1900/13/123(incl)`；GEN: `1954/1900/13/123` | **`$0.005174`** | `$0.002587` | **2.0002×** | ❌ 同上（非文档路径下双根重复 2×；原生路径未测） |
| `create_stream/cumulative` | `agento11y SDK（OTel span + record=true，final_response）` | **2 / 2**（双根） | SDK(1.17): `1954/1900/13/123`; AO: `1954/1900/13/123(incl)`；GEN: `1954/1900/13/123` | **`$0.005174`** | `$0.002587` | **2.0002×** | ❌ 传 `get_final_message()` 时用量准确；非文档路径下与 `anthropic 1.17` 撞双根 2× |
| `create_stream/cumulative` | `agento11y SDK（OTel span + record=true，仅传 events）` | **2 / 2**（双根） | SDK(1.17): `1954/1900/13/123`; AO: **无 usage**；GEN: **全 0** | **`$0.002587`** | `$0.002587` | **1.0001×** | ❌ **SDK 行为不一致**：Messages 流只传 `events`（不传 `final_response`）时不提取 usage，`agento11y` span 与 `Generation` 全 0（仅靠非文档路径下的 SDK 原生 span 凑出 1×） |
| `create/thinking` | `agento11y SDK（OTel span + record=true）` | **2 / 2**（双根） | SDK(1.17): `29/0/0/800(reas=650)`; AO: `29/0/0/800`；GEN: `29/0/0/800, reas=0` | **`$0.024174`** | `$0.012087` | **2.0000×** | ❌ 非文档路径下双根重复 2×；且 `agento11y` 原生 `Generation` 不读 Anthropic `thinking_tokens`（`reas=0`） |
| `create/cache_write_1h` | `agento11y SDK（OTel span + record=true）` | **2 / 2**（双根） | SDK(1.17): `1937/0/1900/111`; AO: `1937/0/1900/111`；GEN: `1937/0/1900/111`（无 1h） | **`$0.017802`** | `$0.013176` | **1.3511×** | ❌ 非文档路径下双根 2× + 1h 按 5m 计价；SDK 亦不提取 1h TTL |

### 3.2 OpenAI（模型 `gpt-5`，13 组场景）

| 场景 | 插桩栈 | 发送 / Tempo 存入 Span | 发送的 Token 字段（`in / cr / out / reas`；`SDK_GEN`） | 服务端成本 | 真值成本 | 倍率 | 结论 |
|---|---|---:|---|---:|---:|---:|---|
| `chat/cached` | `openllmetry` | 1 / 1 | `2006 / 1920 / 300 / 0` | **`$0.003348`** | `$0.003348` | **1.0001×** | ✅ 精确（正确按 inclusive 扣除 1920 缓存） |
| `chat/reasoning` | `openllmetry` | 1 / 1 | `120 / 0 / 900 / 640(reasoning_tokens)` | **`$0.009150`** | `$0.009150` | **1.0000×** | ✅ 精确（未重复计费 reasoning） |
| `chat_stream_no_usage/cached` | `openllmetry` | 1 / 1 | `{}`（API 无 usage） | **NONE (0)** | N/A（无 usage） | — | ✅ 服务端不捏造估算成本 |
| `chat/cached` | `openinference` | 1 / 1 | `llm.token_count.*`: `2006 / 1920 / 300 / 0` | **NONE (0)** | `$0.003348` | **0×** | ❌ 完全不识别 OpenInference span |
| `chat/reasoning` | `openinference` | 1 / 1 | `llm.token_count.*`: `120 / 0 / 900 / 640` | **NONE (0)** | `$0.009150` | **0×** | ❌ 完全不识别 OpenInference span |
| `chat_stream_no_usage/cached` | `openinference` | 1 / 1 | `{}` | **NONE (0)** | N/A | — | ❌ 不识别 OpenInference |
| `chat/cached` | `openlit` | 1 / 1 | `2006 / 1920 / 300 / —` | **`$0.003348`** | `$0.003348` | **1.0001×** | ✅ 精确 |
| `chat/reasoning` | `openlit` | 1 / 1 | `120 / 0 / 900 / —` | **`$0.009150`** | `$0.009150` | **1.0000×** | ✅ 精确 |
| `chat_stream_no_usage/cached` | `openlit` | 1 / 1 | **`4359 / — / 5 / —`**（OpenLIT 估算，#19） | **`$0.005499`** | N/A（cached 真值 `$0.003348`） | **1.643×** | ❌ 服务端照单全收 OpenLIT 伪造 token 并按无缓存原价计费（无估算标记） |
| `chat/cached` | `agento11y SDK（OTel span + record=true）` | 1 / 1 | AO span: `2006/1920/300/—(incl)`；GEN: `2006/1920/300/0` | **`$0.003348`** | `$0.003348` | **1.0001×** | ✅ 精确 |
| `chat/reasoning` | `agento11y SDK（OTel span + record=true）` | 1 / 1 | AO span: `120/0/900/640(incl)`；GEN: `120/0/900/640` | **`$0.009150`** | `$0.009150` | **1.0000×** | ✅ 精确（span 与 `Generation` 均保留 `reasoning_tokens=640`） |
| `chat_stream_no_usage/cached` | `agento11y SDK（OTel span + record=true）` | 1 / 1 | AO span: 无 usage；GEN: 全 0 | **NONE (0)** | N/A（无 usage） | — | ✅ 不捏造估算 |
| `chat_stream_usage/cached` | `agento11y SDK（OTel span + record=true，include_usage=True，仅传 events）` | 1 / 1 | AO span: **无 usage**；GEN: **全 0** | **NONE (0)** | `$0.003348` | **0×** | ❌ **SDK 行为不一致**：Chat Completions 流在只传 `events`（不传 `final_response`）时不从 chunk 中提取 usage（Responses 流会），即使开启 `include_usage=True` 也导致 token 与成本全部丢失 |

### 3.3 Gemini（模型 `gemini-2.5-pro`，5 组场景）

| 场景 | 插桩栈 | 发送 / Tempo 存入 Span | 发送的 Token 字段（`in / cr / out / reas`；`SDK_GEN`） | 服务端成本 | 真值成本 | 倍率 | 结论 |
|---|---|---:|---|---:|---:|---:|---|
| `generate/thinking` | `openinference` | 1 / 1 | `llm.token_count.*`: `120 / — / 900 / 640` | **NONE (0)** | `$0.009150` | **0×** | ❌ 完全不识别 OpenInference span |
| `generate/thinking` | `openllmetry` | 1 / 1 | `prov=gcp.gen_ai, op=generate_content`: `120 / — / 900 / 640` | **`$0.009150`** | `$0.009150` | **1.0000×** | ✅ 精确（正确识别 `gcp.gen_ai` 且未重复计费 reasoning） |
| `generate/thinking` | `openlit` | 1 / 1 | `prov=gemini, op=chat`: `120 / 0 /` **`260`** `/ 640` | **`$0.002750`** | `$0.009150` | **0.3005×** | ❌ OpenLIT 漏加 640 thoughts 至 `output_tokens`，服务端按 `260` 计费，**少算 69.95%**（未将 `reasoning_tokens` 加回） |
| `generate/thinking` | `agento11y SDK（OTel span + record=true）` | 1 / 1 | AO span: `120/0/900/640(incl)`；GEN: `120/0/900/640` | **`$0.009150`** | `$0.009150` | **1.0000×** | ✅ 精确（`from_gemini` 正确将 `candidates+thoughts` 合并入 `output_tokens`） |
| `generate/cached` | `agento11y SDK（OTel span + record=true）` | 1 / 1 | AO span: `2006/1920/300/0(incl)`；GEN: `2006/1920/300/0` | **`$0.003348`** | `$0.003348` | **1.0001×** | ✅ 精确 |

### 3.4 合成 OTel 机制探针（10 组单变量对照）

| 探针 Slug | 构造内容 | 发送 Span 数 | 服务端成本 | 验证结论 |
|---|---|---:|---:|---|
| `probe-no-record` | 标准 `gpt-5` OTel span，**无** `agento11y.record` | 1 | **NONE (0)** | ✅ 未 opt-in 确不进入 Agent Observability |
| `probe-span-record-only` | Resource 无标记，仅 span 设 `agento11y.record=True` | 1 | **`$0.003348`** | ✅ 单 span opt-in 生效 |
| `probe-span-record-false` | Resource 设 `"true"`，span 设 `agento11y.record=False` | 1 | **NONE (0)** | ✅ 单 span opt-out 精确排除 |
| `probe-anth-dot-cw-nosem` | `claude-sonnet-4-5`, `input=1937`, **`cache_write.input_tokens=1900`**, 无 `semantics` | 1 | **`$0.008901`** | ✅ 识别新版 OTel GenAI 规范名 `cache_write.input_tokens`，默认按 inclusive 扣减 |
| `probe-anth-dot-cw-incl` | 同上 + `gen_ai.token.semantics="inclusive"` | 1 | **`$0.008901`** | ✅ 结果完全一致 |
| `probe-anth-creation-nosem` | `claude-sonnet-4-5`, `input=1937`, **`cache_creation.input_tokens=1900`**, 无 `semantics` | 1 | **`$0.008901`** | ✅ 兼容旧版语义约定名 `cache_creation.input_tokens`（OpenLLMetry/OpenLIT 仍在使用） |
| `probe-anth-under-cw-incl` | `claude-sonnet-4-5`, `input=1937`, **`cache_write_input_tokens=1900`** + `inclusive` | 1 | **`$0.008901`** | ✅ 兼容 `agento11y` SDK 自家的下划线 `cache_write_input_tokens` |
| `probe-anth-1h-ttl` | 同上 + `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900` | 1 | **`$0.008901`** | ❌ 忽略 1h 私有 TTL 字段，仍按 5m 单价 `$3.75/M` 计费（0.6755×） |
| `probe-dup-parent-child` | 同 trace 内父子 2 条相同 `gpt-5` span | 2 | **`$0.006696`** | ❌ **父子重复不去除**（`$0.003348 × 2 = 2.0000×`） |
| `probe-dup-two-traces` | 2 条独立 trace 各 1 条相同 `gpt-5` span | 2 | **`$0.006696`** | ❌ **双根重复不去除**（`$0.003348 × 2 = 2.0000×`） |

---

## 4. 发现（Findings）

### 发现 1：Agent Observability 不对父子与双根两种形式的重复 span 去重——服务端计费成本翻倍（实测；账单配额影响为推测）
- **父子重复与双根重复均 2× 计费**：合成探针 `probe-dup-parent-child`（同 trace 父子双 span）与 `probe-dup-two-traces`（双独立 trace）在 `agento11y_generation_cost_usd_total` 中均精确计为 **`$0.006696`**（单次 `$0.003348` 的 **2.0000×**）。（注：本次只测了 `span_id` 不同的父子与双根重复，**未测**同一 `trace_id+span_id` 重复发送的情形；此外，官方文档本身已提示重复 opt-in 会产生重复记录——*"Don't opt in calls that the Agent Observability SDK already exports as generations, because you can create duplicate records."*，属于文档已说明的行为，并非暗藏缺陷。）
- **OpenLLMetry 与 OpenLIT 默认全线翻倍**：搭配 `anthropic==2.15.0` 默认开启的 SDK 原生 span，OpenLLMetry 的 5 个 Anthropic 场景计费全部翻倍（`2.0000×`–`2.0060×`，1h 场景叠加折价为 `1.3511×`）；OpenLIT 的父子双 span 同样计费 2 次（`1.9526×`–`2.0000×`）。
- **在非文档路径下实测**：本测试因令牌缺 `sigil:write`，没有走 SDK 的 `generations:export`，而是给 SDK 发出的 OTel span 打了资源级 `agento11y.record=true`（官方文档明确提示这样做“可能产生重复记录”）。在这个设置下，`agento11y-anthropic==0.23.0` 锁定的 `anthropic==1.17.0` 自带 OTel span（`com.anthropic.sdk.python`）也被一并计入，每次调用产生 2 个独立根 span，服务端计费 **2.0000×**（`anth-aosdk-cw`：`$0.017802`，真值 `$0.008901`）。SDK 原生 `generations:export` 路径是否重复**未测**。
- **账单层面（推测）**：成本指标已实测翻倍。按文档对 generation 的定义（每导出一次即计 1 次），重复 span 很可能也会双倍消耗 generation 配额。账单速率指标 `grafanacloud_agent_observability_instance_generation_items_per_second` 的积分约为 63（2 天窗口，含冒烟与调试流量，指标有延迟且采样稀疏），与“不去重”一致，但精度不足以作为定量证据。

### 发现 2：服务端 OTel 计价器兼容三种 `cache_write` 键名且默认按 OTel inclusive 语义扣减缓存，但 OpenLIT 的 exclusive 上报会导致全部非缓存 fresh input 成本归零（实测）
- **正面亮点**：与 ClickStack / OpenObserve / Opik 不同，Grafana Agent Observability 服务端在 OTel 入口同时识别 OTel GenAI 新版规范名 `gen_ai.usage.cache_write.input_tokens`、旧版语义约定名 `gen_ai.usage.cache_creation.input_tokens`（OpenLLMetry/OpenLIT 仍在使用）以及自家 SDK 下划线 `gen_ai.usage.cache_write_input_tokens`，且对 `gcp.gen_ai` / `gemini` 与 `generateText` / `streamText` 均正常计价。单 span 场景下，Anthropic 5m 缓存、OpenAI 缓存/reasoning、Gemini thinking 均达到 **1.0000×–1.0001×**（微美元 6 位舍入）。
- **OpenLIT（#18）叠加效应**：服务端默认对 OTel span 执行 `fresh_input = max(0, input_tokens - cache_read - cache_write)`（即使 span 未带 `gen_ai.token.semantics`）。当 OpenLIT 按 Anthropic 原始 exclusive 语义上报 `input_tokens=37, cache_creation=1900`（`anth-olit-nootel-cw`）或 `input_tokens=41, cache_read=1900, cache_creation=13`（`anth-olit-nootel-cr`）时，服务端把 `fresh_input` 截断为 `0`，精确丢弃全部非缓存输入成本（`$0.008790` vs `$0.008901`，恰好差 `37 × $3/M = $0.000111`；`$0.002464` vs `$0.002587`，恰好差 `41 × $3/M = $0.000123`）。**推测**：在长用户输入叠加缓存系统提示词（fresh input 占比较高）的生产场景下，配 OpenLIT 走 OTel 接入会导致可观的输入成本漏算。

### 发现 3：不支持 Anthropic 1 小时缓存写入单价，所有路径统一按 5 分钟价计费（少算 32.45%）（实测）
- 服务端目录价格指标 `agento11y_model_price_usd_per_1k_tokens` 中，`claude-sonnet-4-5` 仅有一个 `cache_write = $3.75/M`（5 分钟 1.25×），无 1 小时缓存写入（2× = `$6.00/M`）条目。
- 无论经 `openllmetry`、`anthropic` SDK 原生 span（带私有字段 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900`）、合成探针 `probe-anth-1h-ttl`，还是 `agento11y SDK（OTel span + record=true）`，每条 span 的 1 小时缓存写入都按 5m 价计；单 span 路径计为 **`$0.008901`**（真值 `$0.013176`，**0.6755×**，少算 **32.45%**），双 span 路径（OpenLLMetry 默认、agento11y SDK）因重复计费为 `$0.017802`（1.3511×）。**归因拆分**：其中 OpenLLMetry/OpenInference/OpenLIT 的 span 不携带 TTL 信息（且 OTel 语义约定本身没有 1h 写入的标准属性），服务端无法区分，这些路径少算的根源在插桩层而不在服务端；可归因于服务端的证据是价格目录缺 1h 单价，以及服务端忽略了 `sdk_only` 与 `probe-anth-1h-ttl` 携带的私有 1h 属性 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens`。
- 源码核实：`agento11y==0.23.0` 的 `agento11y/usage.py:from_anthropic()` 本身也不读取 `cache_creation.ephemeral_1h_input_tokens` 或 `output_tokens_details.thinking_tokens`（在 `anth-aosdk-think` 中 `Generation.usage.reasoning_tokens` 实测为 `0`）。

### 发现 4：完全不识别 OpenInference 语义约定（全部 9 组场景 0 计费、0 录入）（实测）
- 在全部 9 个 OpenInference 场景（Anthropic 5 + OpenAI 3 + Gemini 1）中，即使资源已设置 `agento11y.record="true"` 且 Tempo 均 1/1 完整存入 span，Agent Observability 服务端对全部 9 个场景均返回 **0 条成本序列**（完全忽略）。
- 原因明确（实测）：OpenInference 仅写入 `llm.provider` / `llm.model_name` / `llm.token_count.*`，不写文档要求的 `gen_ai.operation.name`、`gen_ai.provider.name`、`gen_ai.request.model`。

### 发现 5：Grafana 自有 `agento11y` Python SDK（`0.23.0`）的三项行为不一致与局限（实测 + 源码核实）
1. **SDK 行为不一致：Chat Completions / Messages 流在只传 `events` 时不从 chunk 中提取 usage（Responses 流会），导致 token 与成本全部丢失**：
   - 源码核实：`agento11y_openai/provider.py` 的 `_chat_from_stream()` 与 `agento11y_anthropic/provider.py` 的 `_messages_from_stream()`，在调用方只传 `events`、不传 `final_response`（`StreamSummary` 本身提供了 `final_response` 字段）时，均不从 `events` 提取 usage；而同一文件内的 Responses 流会用 `_find_responses_final_from_events()` 从 `events` 回找最终响应。
   - 实测：`oai-aosdk-strusg` 即使显式传 `stream_options={"include_usage": True}` 并且 mock 末包返回完整 `usage`，在只传 `events` 时 SDK 捕获的 `Generation.usage` 全为 **`0`**、OTel span 无任何 token 属性、服务端计费 **`NONE (0)`**；`anth-aosdk-streamevt`（使用 `messages.create(stream=True)` 仅传 `events`）同样全 `0`（改用 `messages.stream(...).get_final_message()` 填入 `final_response` 可规避）。
2. **依赖强锁旧版主流 LLM SDK**：
   - `agento11y-anthropic==0.23.0` 锁死 `anthropic<2,>=0.79.0`（装入 `1.17.0`）、`agento11y-openai==0.23.0` 锁死 `openai<3,>=1.66.0`（装入 `2.54.0`）、`agento11y-gemini==0.23.0` 锁死 `google-genai<2`（装入 `1.75.0`，其中 gemini 依赖上限为原环境观察，未在审核中二次复核），与当前主流 2.x/3.x SDK 冲突。
3. **Anthropic `thinking_tokens` 丢失**：
   - `from_anthropic()` 不读 `output_tokens_details.thinking_tokens`，`anth-aosdk-think` 中 `Generation.usage.reasoning_tokens` 为 `0`（虽然 `output_tokens=800` 总输出和成本不受影响，但失去了 thinking 细分）。

### 发现 6：OpenAI 无 `include_usage` 流式与 Gemini thinking 的上游传导行为（实测）
- **OpenAI 流式不带 `include_usage`**：Agent Observability 服务端**不自行估算**缺失 usage（`oai-ollm-nousg` 与 `oai-aosdk-nousg` 均为 0 成本），避免伪造账单；但若上游使用 **OpenLIT**，OpenLIT 捏造的 `input=4359, output=5` 会被服务端直接按无缓存原价计费 **`$0.005499`**（cached 真值 `$0.003348` 的 **1.643×**），且无估算标记。
- **Gemini thinking**：服务端不把 `gen_ai.usage.reasoning_tokens` 额外加到 `output_tokens` 上，因此 `openllmetry` 与 `agento11y` SDK（`output_tokens=900` 已含 thoughts）计费精确（`$0.009150`，1.0000×）；但 **OpenLIT** 只报 `output_tokens=260`（漏 640 thoughts），服务端按 260 计为 **`$0.002750`**（**0.3005×**，少算 **69.95%**）。

### 发现 7：回溯前序 `grafana-cloud/RESULT.md` 的内容属性消失之谜（运行时观察 + 独立复核 + 推测）
- 冒烟 `ao-smoke-1796136216`（带 `agento11y.record=true` 与 `gen_ai.input.messages` / `gen_ai.output.messages`）的成本指标已存档于 `raw_results.json`（`$0.003348`）；其 Tempo 读回不含 `gen_ai.input.messages` / `gen_ai.output.messages` 为**运行时观察，未存档**（但独立审核在复跑 OpenLLMetry 场景时已独立实测确认：发送端携带 `gen_ai.input.messages`，Tempo 读回不带）。
- 插件前端 `module.js` 提示文本（*"Agent Observability stores message text with each generation: system prompt, input and output messages, and tool definitions... Tempo spans can carry only metadata"*）为**运行时观察，未存档，未经审核复核**。结合上述现象，**推测** Grafana Cloud OTLP 网关对全部 4 个 OTel GenAI 内容属性在入 Tempo 前统一剥离（以免大文本/PII 污染 Tempo），而当打上 `agento11y.record=true` 时分流进 Agent Observability 存储（因 Viewer 权限限制未能调 `conversations` API 读回正文，“正文存进 Agent Observability”仍为**推测**）。

---

## 5. 测试局限性（Limits of the test）

1. **Viewer 令牌无插件 Conversation API 读回权限**：`GRAFANA_READ_TOKEN` 所属服务账号为 `Viewer` 角色，运行时观察（未存档，未经审核复核）显示缺少 `grafana-agento11y-app.data:read` 与 `conversations:read` 权限（请求 `/api/plugins/grafana-agento11y-app/resources/query/{conversations,model-cards,settings}` 均返回 HTTP 403）。因此无法逐条读回 Agent Observability 内部存储的 conversation/generation JSON 与消息正文，仅能通过 `grafanacloud-prom`（`agento11y_generation_cost_usd_total`、`agento11y_model_price_usd_per_1k_tokens`）、`grafanacloud-traces`（Tempo）与 `grafanacloud-usage` 读回服务端计价、价格表、span 属性与账单速率快照。
2. **OTLP 令牌无 `sigil:write` 权限且 SDK 行走的是非文档路径**：运行时观察（未存档，未经审核复核）显示 `GRAFANA_OTLP_TOKEN` 调用原生 `POST https://agento11y-prod-ca-east-0.grafana.net/api/v1/generations:export` 返回 HTTP 401（`invalid scope requested`）。因此表 3.1 / 3.2 / 3.3 中全部 `agento11y SDK` 行的云端计价实测走的都是资源级 `agento11y.record=true` 这一**官方文档明确不推荐的路径**（文档警告不要对 SDK 已导出的调用再做 OTel opt-in），测得的是服务端对 SDK 所发 OTel span 的计价；原生 `Generation` 载荷仅通过本机内存 exporter 捕获校验，**原生 `generations:export` 路径的计价与去重行为均未测**。
3. **未测同一 `trace_id+span_id` 重复发送**：本次重复 span 测试覆盖了父子双 span 与双独立根 span 两种 `span_id` 不同的形式，未测同一 `trace_id+span_id` 重复投递时的服务端去重行为。
4. **未测前端 UI 与 Evaluations/Guards**：未在浏览器中验证 Agent Observability UI 面板，也未启用 LLM-based evaluations 或 guards（避免消耗 system-initiated token pool）。
5. **未重复测大载荷与 OTLP 网关上限**：OTLP 网关载荷上限、UTF-8 截断与限流已由前序 [`../grafana-cloud/RESULT.md`](../grafana-cloud/RESULT.md) 实测，本测试聚焦 Agent Observability 计费额度、接入机制、token/成本准确性与重复 span 行为。

---

## 6. 复现脚本与原始产出

全部位于 `industry/grafana-agent-o11y/`：
- [`overrides.txt`](overrides.txt)：OpenLIT 强制覆盖最新 provider SDK 版本清单（`anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`）
- [`ao_common.py`](ao_common.py)：内存凭证与实例配置加载（从 `~/.tracecheck-secrets/grafana.env` 或环境变量读取 `GRAFANA_OTLP_TOKEN`、`GRAFANA_READ_TOKEN`、`GRAFANA_INSTANCE_ID`、`GRAFANA_URL`，不含任何硬编码账号标识）、OTLP/Grafana API 与 PromQL/Tempo 查询辅助（本地 mock 端口 `46011–46013`）
- [`run_one.py`](run_one.py)：单场景隔离运行器（支持 `openllmetry` / `openinference` / `openlit` / `sdk_only` / `agento11y`）
- [`test_matrix.py`](test_matrix.py)：47 场景 + 10 探针批量执行与云端读回脚本（已改为直接调用 `uv run --no-project --with …` 并在需要时自动为 OpenLIT 建临时 `--override` 虚拟环境，不再依赖硬编码 `/tmp` 路径）
- [`analyze.py`](analyze.py)：离线分析脚本，基于 `raw_results.json` 输出服务端目录价格、实测成本与真值对比
- [`raw_results.json`](raw_results.json)：本次完整运行（`run_id=1201095120`）的脱敏原始收发与云端读回数据（不含凭证、账号 ID 或本机绝对路径）

### 复现步骤

1. 在 `~/.tracecheck-secrets/grafana.env` 写入账号配置（仅本地读取，切勿提交）：
   ```sh
   GRAFANA_INSTANCE_ID="<instance-id>"
   GRAFANA_URL="https://<stack>.grafana.net"
   GRAFANA_OTLP_TOKEN="<otlp-traces-write-token>"
   GRAFANA_READ_TOKEN="<viewer-service-account-token>"
   # 如栈不在 prod-ca-east-0 区域，另设：
   # GRAFANA_OTLP_BASE="https://otlp-gateway-<region>.grafana.net/otlp"
   ```
2. 离线重算本报告的全部数字（不访问任何外部服务）：
   ```sh
   python3 industry/grafana-agent-o11y/analyze.py
   ```
3. 在仓库根目录重跑完整矩阵（自动用 `uv run --no-project --with …` 拉起各栈隔离环境，并为 OpenLIT 临时创建 `--override` 环境；**会向配置的 Grafana Cloud 写入约 65 条合格 generation**）：
   ```sh
   python3 industry/grafana-agent-o11y/test_matrix.py
   ```
4. 如需单独按各栈复现单个场景（与原测试包版本一致；须先在本机 46011/46012/46013 启动仓库根目录的 `mock_anthropic.py` / `mock_openai.py` / `mock_gemini.py`，`test_matrix.py` 会自动启动，`run_one.py` 不会）：
   ```sh
   # OpenLLMetry / sdk_only
   uv run --no-project \
     --with anthropic==2.15.0 --with openai==3.61.0 --with google-genai==3.6.1 \
     --with opentelemetry-sdk==1.45.3 --with opentelemetry-exporter-otlp-proto-http==1.45.3 \
     --with opentelemetry-instrumentation-anthropic==0.63.1 \
     --with opentelemetry-instrumentation-openai==0.63.1 \
     --with opentelemetry-instrumentation-google-generativeai==0.63.1 \
     python industry/grafana-agent-o11y/run_one.py anthropic openllmetry create/cache_write http://127.0.0.1:46011 ao-manual-cw

   # OpenInference
   uv run --no-project \
     --with anthropic==2.15.0 --with openai==3.61.0 --with google-genai==3.6.1 \
     --with opentelemetry-sdk==1.45.3 --with opentelemetry-exporter-otlp-proto-http==1.45.3 \
     --with openinference-instrumentation-anthropic==3.3.9 \
     --with openinference-instrumentation-openai==0.1.77 \
     --with openinference-instrumentation-google-genai==1.6.7 \
     python industry/grafana-agent-o11y/run_one.py anthropic openinference create/cache_read http://127.0.0.1:46011 ao-manual-oinf

   # OpenLIT（须用 --override 覆盖其旧版 SDK 依赖上限）
   uv venv .venv-ao-openlit
   uv pip install --python .venv-ao-openlit/bin/python \
     --override industry/grafana-agent-o11y/overrides.txt \
     openlit==1.45.0 anthropic==2.15.0 openai==3.61.0 google-genai==3.6.1 \
     opentelemetry-sdk==1.45.3 opentelemetry-exporter-otlp-proto-http==1.45.3
   .venv-ao-openlit/bin/python industry/grafana-agent-o11y/run_one.py anthropic openlit create/cache_write http://127.0.0.1:46011 ao-manual-olit
   # 如要复用该环境跑全矩阵（会向配置的 Grafana Cloud 写入约 65 条 generation）：
   # AGENTO11Y_OPENLIT_PYTHON=.venv-ao-openlit/bin/python python3 industry/grafana-agent-o11y/test_matrix.py

   # agento11y Python SDK
   uv run --no-project \
     --with anthropic==1.17.0 --with openai==2.54.0 --with google-genai==1.75.0 \
     --with agento11y==0.23.0 --with agento11y-anthropic==0.23.0 \
     --with agento11y-openai==0.23.0 --with agento11y-gemini==0.23.0 \
     --with opentelemetry-sdk==1.45.3 --with opentelemetry-exporter-otlp-proto-http==1.45.3 \
     python industry/grafana-agent-o11y/run_one.py openai agento11y chat_stream_usage/cached http://127.0.0.1:46012 ao-manual-aosdk
   ```
