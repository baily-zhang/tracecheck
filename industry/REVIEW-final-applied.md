# 终审修改落实清单（对照 `REVIEW-final.md`）

落实日期：2026-12-01  
本次修改范围：仅修改 `industry/SUMMARY.md`、`industry/README_SECTION.md` 以及意见涉及的 3 份 `RESULT.md`（`industry/grafana-cloud/RESULT.md`、`industry/helicone/RESULT.md`、`industry/alloy/RESULT.md`），并新增本清单文件；未改动根 `README.md` 或 `industry/` 以外的任何文件，未提交 git，未运行任何外部服务。

---

## 一、`industry/SUMMARY.md`（第 2 节 S1–S10）

| 编号 | 审核意见 | 是否已改 | 改在哪里 | 说明 / 未改原因 |
|---|---|---|---|---|
| **S1** | 更新第 7 行过时的“尚未经 devin 二次复核”状态说明，改写为 2026-12-01 经终审独立复跑一致并指向 `REVIEW-final.md` | 已改 | `industry/SUMMARY.md` 第 7 行 | 按原文与改后逐字替换 |
| **S2** | 整行替换第 22 行 Grafana Cloud 总表行（更新审核状态、改“静默丢弃”为 Tempo 读回缺失且未查其他存储、写明 OpenLIT 指标失真归属 SDK、披露经授权使用用户 Free Tier 账号） | 已改 | `industry/SUMMARY.md` 第 22 行 | 按改后整行逐字替换 |
| **S3** | 更新第 25 行 Helicone：更新终审复跑状态、删去“44 场景全栈补测待复核”、在“是否可以对外说”补齐“真实响应格式下（带 `usage.cache_creation`）Claude 1h/混合缓存计价准确”以与 `README_SECTION.md` 一致 | 已改 | `industry/SUMMARY.md` 第 25 行 | 3 处文本全部按要求逐字替换 |
| **S4** | 更新第 27 行 SigNoz：补充终审完整复跑 Phase 1+2 共 23 组一致、将“建议公开发布前复核上游 issue”改为“2026-12-01 已检索上游 issue/PR，未见同类报告” | 已改 | `industry/SUMMARY.md` 第 27 行 | 2 处文本全部按要求逐字替换 |
| **S5** | 更新第 30 行 Langfuse AI Gateway：更新终审复跑状态并注明 `gateway_sdk_results.json` 两条须重新导出；修正重复计费倍数为“同一调用落库 2–3 份用量（token 2.000×–3.000×，成本 1.676×–3.006×）”；更新 #5 实测表述；更新“实测 / 推测”与“是否可以对外说”列 | 已改 | `industry/SUMMARY.md` 第 30 行 | 5 处文本全部按要求逐字替换 |
| **S6** | 修正 Grafana Tempo 超 5 MB trace 的“静默丢弃”措辞，改为对发送方静默、服务端有 `TRACE_TOO_LARGE` warn 与 `tempo_discarded_spans_total` 指标（中英文两处） | 已改 | `industry/SUMMARY.md` 第 17 行、第 46 行 | 2 处文本全部按要求逐字替换 |
| **S7** | 整条替换第 64–66 行 Grafana Cloud 中英文一句话结论（反映终审复跑结果、限定读回缺失与用户账号、写明 OpenLIT SDK 归属） | 已改 | `industry/SUMMARY.md` 第 64–66 行 | 按改后中英文逐字替换，同步更新该条小标题括号限定 |
| **S8** | 更新第 97–98 行 Langfuse AI Gateway 中英文一句话结论（修正倍数为 1.7–3.0 倍、纳入 `NONE` 模式预算失效实测、移除过时的“待 devin 复核 / 未独立复跑”） | 已改 | `industry/SUMMARY.md` 第 97–98 行 | 中英文 2 处全部按要求逐字替换 |
| **S9** | 更新第 3 节“不能对外说”的表：整行替换 Grafana Cloud 行（收窄为不可确定性宣称主动删除、内部路由与付费租户适用性）、删除 Langfuse #5 整行、删去 Helicone 原因列“且补测 44 场景待 devin 复核”、删去 SigNoz 原因列“另看板命中率公式在公开发布前建议复核上游 issue 查重。” | 已改 | `industry/SUMMARY.md` 第 108 行（替换）、原第 109 行（已删）、现第 109 行（Helicone）、现第 120 行（SigNoz） | 4 处全部落实 |
| **S10** | 修正第 4 节导语（原第 127 行），明示除 Grafana Cloud 经用户授权使用其 Free Tier 账号外均遵守 `PROTOCOL.md` 规则 | 已改 | `industry/SUMMARY.md` 第 126 行（因删除 Langfuse #5 行后行号前移 1 行） | 按改后逐字替换 |

---

## 二、`industry/README_SECTION.md`（第 3 节 R1–R10）

| 编号 | 审核意见 | 是否已改 | 改在哪里 | 说明 / 未改原因 |
|---|---|---|---|---|
| **R1** | 更新第 3 行过时的待复核状态说明，改为指向“未测云服务、使用用户账号测试的 Grafana Cloud，以及各项未对外结论” | 已改 | `industry/README_SECTION.md` 第 3 行 | 按改后逐字替换 |
| **R2** | 更新第 5 行，披露 Grafana Cloud 经用户授权使用 Free Tier 账号测试且已通过终审复跑、未计入下表“本地运行 15 款” | 已改 | `industry/README_SECTION.md` 第 5 行 | 采用 R2 默认改后文本，维持下表为 15 款本地运行服务（未并入 Grafana Cloud） |
| **R3** | 更新第 25 行 Langfuse AI Gateway 总表行：修正成本倍数为 `1.676×–3.006×`、纳入 `NONE` 模式预算失效、移除“未独立复跑容器” | 已改 | `industry/README_SECTION.md` 第 25 行 | 按改后逐字替换 |
| **R4** | 修正发现 #27（第 53 行标题、第 56 行）中 Tempo 超 5 MB 的“静默丢弃”措辞，明确对发送方静默、服务端有 warn 日志与 discard 指标 | 已改 | `industry/README_SECTION.md` 第 53 行、第 56 行（另同步修正第 13 行总表同源措辞） | 按改后逐字替换；并同步将第 13 行总表中相同短语改为“被丢弃（对发送方静默）”以保持全文口径一致 |
| **R5** | 修正第 54 行，补充 mock 含约 8.7 KB system prompt，并将“生产中常规 LLM 调用几乎都会触发”明确标注为“推断” | 已改 | `industry/README_SECTION.md` 第 54 行 | 按改后逐字替换 |
| **R6** | 修正发现 #28（第 58–60 行）：将结论限定为 Grafana Alloy 与 SigNoz Collector（注明上游 `otelcol-contrib` 未测），并细分 HTTP + gzip 仅在 Jaeger、ClickStack、SigNoz 上实测（Alloy 未测 HTTP + gzip） | 已改 | `industry/README_SECTION.md` 第 58–60 行 | 3 处全部按改后逐字替换 |
| **R7** | 修正第 73 行，将 OpenObserve 真实流量下缓存命中被按全价高估标为“推断”，并补齐本测试中 mock 实测总成本为 `0.679×` | 已改 | `industry/README_SECTION.md` 第 73 行 | 按改后逐字替换 |
| **R8** | 修正第 83 行发现 #33 的 Langfuse 部分：更新终审复跑状态、修正为“同一调用落库 2–3 条 `GENERATION`（token 2.000×–3.000×），成本 1.676×–3.006×”，并补充 OpenInference 未注入 `traceparent` 时两条分属不同 trace | 已改 | `industry/README_SECTION.md` 第 83 行 | 2 处全部按改后逐字替换 |
| **R9** | 修正第 90 行发现 #35 中 Logfire 双倍存储 prompt 对 4 MiB 上限的影响，明确标为“推断” | 已改 | `industry/README_SECTION.md` 第 90 行 | 按改后逐字替换 |
| **R10** | 修正英文索引表第 102 行（#28 区分 gzip 仅在 Jaeger/ClickStack/SigNoz 验证）与第 107 行（#33 改为 `records 2–3 usage copies (1.68×–3.01× cost)`） | 已改 | `industry/README_SECTION.md` 第 102 行、第 107 行 | 2 处全部按改后逐字替换 |

---

## 三、涉及各目录 `RESULT.md` 的意见（第 1 节与第 4 节）

| 编号 / 来源 | 审核意见 | 是否已改 | 改在哪里 | 说明 / 未改原因 |
|---|---|---|---|---|
| **第 4 节 #1（`grafana-cloud/RESULT.md` 账号脱敏）** | 将第 13、19、160、166、175 行的个人 stack 子域名、实例 ID、租户 ID 分别替换为 `<stack>.grafana.net`、`<instance-id>`、`<tenant-id>`；第 6 行的本地凭证路径改写成“本地凭证文件” | 已改 | `industry/grafana-cloud/RESULT.md` 第 6、13、19、160、166、176 行（因插注记行号顺延 1 行） | 已逐处脱敏并核对全文无残留 |
| **第 1.1 节 & 第 4 节 #4（`grafana-cloud/RESULT.md` 次数与证据链）** | 将“全部 5 次独立 16 MB 实测”（后面列了 6 个名字）改为实际次数；补存 422 与 PartialSuccess 的原始响应或引用 `REVIEW-final.md` 1.1 | 已改 | `industry/grafana-cloud/RESULT.md` 第 157 行、第 169 行 | “5 次”改为“6 次”；并在该条下新增“证据链注记”，引用 `../REVIEW-final.md` 第 1.1 节终审复跑留证 |
| **第 1.4 节 & 第 4 节 #4（`helicone/RESULT.md` 别名表述）** | 发现 2 中“实测 14/14 项均存为带日期 ID”应改为“13 项带日期 + 1 项已注册别名”（`claude-sonnet-4-6` 响应即为无日期别名） | 已改 | `industry/helicone/RESULT.md` 第 122 行、第 194 行 | 发现 2 已按要求修正；同时修订说明第 194 行的同源表述也已一并修正，避免同文件前后矛盾 |
| **第 4 节 #2（`alloy/RESULT.md` 本机路径）** | 移除 `alloy/RESULT.md` 第 24 行的本机绝对路径 | 已改 | `industry/alloy/RESULT.md` 第 24 行 | 改为 `cd <tracecheck-repo-root>`，并核对全文无其他本机绝对路径 |

---

## 四、`REVIEW-final.md` 中未改条目及原因（超出本次允许修改文件范围或需外部运行）

以下条目均来自 `REVIEW-final.md` 第 1.3 节与第 4 节，涉及脚本、原始 JSON、环境变量文件或新建/重跑产出。由于本次任务明确限定**只修改 `industry/SUMMARY.md`、`industry/README_SECTION.md` 及意见涉及的 `RESULT.md`，不修改其他文件、不运行任何外部服务**，因此均未改动，留待后续专门清理/重跑处理：

| 来源 | 审核意见 | 是否已改 | 无法照改的原因 |
|---|---|---|---|
| **第 4 节 #1** | 脱敏 `industry/grafana-cloud/gc_common.py`（第 15/19 行）与 `industry/grafana-cloud/raw_limits_results.json` 中的账号标识/租户 ID | 未改 | 非 `SUMMARY.md` / `README_SECTION.md` / `RESULT.md`，超出本次允许修改的文件范围 |
| **第 4 节 #2** | 修改 `industry/helicone/run_proxy_tests.py:322` 硬编码绝对路径为相对 `__file__` 路径 | 未改 | 属于测试脚本，非本次允许修改的文件范围 |
| **第 4 节 #2** | 清理 `industry/mlflow/raw_autolog.json`、`industry/mlflow/raw_otlp_backend.json`、`industry/instrumentors/raw_results.json` 中的本机绝对路径 | 未改 | 属于原始 JSON 数据文件，非本次允许修改的文件范围 |
| **第 4 节 #3** | 处理 `industry/laminar/.env` 文件；在 `industry/signoz/deploy/compose.yaml` 与 `industry/signoz/test_scenarios.py` 中注明本地测试密码 | 未改 | 属于 `.env` / Compose / 测试脚本文件，非本次允许修改的文件范围 |
| **第 1.3 节 & 第 4 节 #4** | 用新版 `mock_bridge.py` 重新导出 `industry/langfuse-gateway/gateway_sdk_results.json`（或从 `/tmp/rev-final/...` 替换） | 未改 | 属于原始 JSON 文件，且重新导出需运行网关服务/替换非文档文件，超出本次范围 |
| **第 4 节 #4** | 为 `industry/grafana-cloud/` 补上 `single16m`/`batch16m` 脚本与原始响应文件 | 未改 | 需新增脚本/数据文件，超出本次“仅修改汇总与 `RESULT.md`”的范围（已在 `grafana-cloud/RESULT.md` 中引用 `REVIEW-final.md` 第 1.1 节补齐文档层证据链） |
