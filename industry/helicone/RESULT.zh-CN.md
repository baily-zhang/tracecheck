[English](RESULT.md) | 中文

# Helicone（自托管）测试结果

测试日期：2026-12-01（同日按 `REVIEW-wave2.md` 第 5 节审核意见完成 Anthropic 真实格式补测与修订）  
工作目录：`industry/helicone/`

> **状态与未解决项说明**：`REVIEW-wave2.md` 第 5 节要求的全部修订及真实 Anthropic 响应格式（含 `usage.cache_creation` 与响应带日期 ID）全栈补测已于 2026-12-01 完成并留存 `results_raw.json`。**未解决**：① 真实 Anthropic API 在请求无日期别名时是否总返回带日期 `model` ID，受协议不调真实 API 约束，仍待真实 API 验证；② 本次补测的 44 场景全栈结果尚未经 devin 二次复核（核心负面结论“发现 1：`total_tokens` 漏缓存、Metrics 漏 reasoning”与源码逻辑已由 devin 在 wave 2 核实）。

## 1. 被测服务、版本与运行方式

- **被测对象限定**：本次测试的是 Helicone 上游 `main` 分支源码（`9254d10e5f11`）**自行构建的自托管代理栈**（为跑通官方 compose 额外补配了 `postgrest:v12.2.3`，并省去了与计费无关的 `prompt_security` 进程），**并非官方 Docker Hub 发布的预构建产物**。
- **服务**：Helicone（网关代理 Worker + Jawn 后端 + ClickHouse + PostgreSQL + MinIO）
- **版本**：
  - 上游仓库：`https://github.com/Helicone/helicone` `main` 分支最新提交 `9254d10e5f11`（2026-11-17，`fix(bifrost): show unavailable model-comparison states (#5878)`）。
  - 备注：Docker Hub 预构建镜像 `helicone/helicone-all-in-one:latest` 与 `helicone/jawn` 均停留在 `v2025.08.21`，大幅落后于官方仓库的 `docker/docker-compose.yml`（最近更新于 2026-10-19）。
- **组件与镜像版本（宿主机端口均在 `45100-45299`）**：
  - PostgreSQL：`postgres:17.4`（宿主机 `127.0.0.1:45132`）
  - ClickHouse：`clickhouse/clickhouse-server:24.3.13.40`（宿主机 `127.0.0.1:45123` / `45190`）
  - MinIO：`pgsty/minio:RELEASE.2026-08-04T00-00-00Z` + `pgsty/mc:RELEASE.2026-09-16T00-00-00Z`（宿主机 `127.0.0.1:45100` / `45101`）
  - 数据库迁移：`docker/dockerfiles/dockerfile_migrations` 原样构建（Flyway 10.5.0 + ClickHouse `ch_hcone.py`，基于 `python:3.12-slim-bookworm`）
  - Jawn 后端：`Dockerfile.jawn`（基于 `node:20-bookworm-slim`，编译并运行原样 `valhalla/jawn`，省去与计费无关且需 3 GB PyTorch 的 `prompt_security` 进程，宿主机 `127.0.0.1:45185`）
  - 代理网关：`Dockerfile.worker`（基于 `node:20-bookworm-slim`，使用 `wrangler 4.27.0` 本地运行原样 `worker` 源码：`OPENAI_PROXY` 映射 `127.0.0.1:45187`，`ANTHROPIC_PROXY` 映射 `127.0.0.1:45188`）
  - PostgREST：`postgrest/postgrest:v12.2.3`（为补齐官方 `docker-compose.yml` 缺失的 Supabase REST 层，见发现 #4）
  - 客户端 SDK：`anthropic==2.15.0`、`openai==3.61.0`（均经 `uv run --no-project` 运行 `run_proxy_tests.py`）
- **转发到 mock 的方式（不修改 Helicone 任何源码，也不修改仓库根目录 `mock_anthropic.py`）**：
  - Helicone 的 `packages/cost/providers/mappings.ts` 内置本地开发白名单 `localProxyPattern = /^http:\/\/127\.0\.0\.1:\d+\/v\d+\/?$/`，允许通过请求头 `Helicone-Target-URL` / `Helicone-OpenAI-Api-Base` 指向 `http://127.0.0.1:<port>/v1`。
  - 在 `industry/helicone/mock_anthropic_realistic.py` 中编写了贴近真实 Anthropic Messages API 响应格式的 mock 变体：复用根目录 `mock_anthropic.py` 的全部真值 token 数，仅修正两处格式差异——① 在非流式响应与 SSE `message_start` 中始终附带 `usage.cache_creation: {ephemeral_5m_input_tokens, ephemeral_1h_input_tokens}`；② 将无日期模型别名在响应 `model` 字段（含 SSE `message_start.message.model`）解析为带日期快照 ID（如 `claude-sonnet-4-5` → `claude-sonnet-4-5-20250929`、`claude-haiku-4-5` → `claude-haiku-4-5-20251001`、`claude-opus-4-5` → `claude-opus-4-5-20251101`）。同时支持通过请求头关闭任一行为，以便同轮对比兼容上游/旧格式场景。
  - `ind-helicone-mock` 容器运行 `mock_anthropic_realistic.py`（`127.0.0.1:45180`）和原样 `mock_openai.py`（`127.0.0.1:45181`），两个 Worker 容器通过 `network_mode: "service:mock"` 共享 loopback，保留真实的 `ANTHROPIC` / `OPENAI` provider 路径。
  - 因 Helicone Worker 的出站请求头白名单（`worker/src/lib/security/outboundHeaders.ts`）会剥离未知 `x-*` 请求头、但放行 `anthropic-*` 与 `openai-*` 前缀，`mock_sidecar.py` 仅将 `anthropic-tracecheck-*` / `openai-tracecheck-*` 翻译回 `x-tracecheck-*` 后交给 mock 处理。
- **本地初始化**：
  - 官方自托管数据库初始化后无默认账号。在本地 Postgres（`helicone_test`）插入本地测试用户（`tracecheck@local.test`）、组织（`Tracecheck Test Org`）、`organization_member` 及合规格式的本地测试 API Key（`sk-helicone-aaaaaaa-bbbbbbb-ccccccc-ddddddd`，`SHA-256("Bearer <key>")` 存入 `helicone_api_keys`）。未注册任何外部账号，未调用任何真实 API。
- **Helicone 内置价格表（用于本次真值核对）**：
  - `claude-sonnet-4-5-20250929`（`packages/cost/models/authors/anthropic/claude-sonnet-4-5-20250929/endpoints.ts`）：输入 `$3/M`，输出 `$15/M`，缓存读 `$0.30/M`（0.1×），5 分钟缓存写 `$3.75/M`（1.25×），1 小时缓存写 `$6.00/M`（2.0×）。
  - `claude-haiku-4-5-20251001`（`packages/cost/models/authors/anthropic/claude-haiku-4-5-20251001/endpoints.ts`）：输入 `$1/M`，输出 `$5/M`，缓存读 `$0.10/M`（0.1×），5 分钟缓存写 `$1.25/M`（1.25×），1 小时缓存写 `$2.00/M`（2.0×）。
  - `claude-opus-4-5`（`packages/cost/providers/anthropic/index.ts`）：输入 `$5/M`，输出 `$25/M`，缓存读 `$0.50/M`，5 分钟缓存写 `$6.25/M`，1 小时缓存写 `$10.00/M`。
  - `claude-sonnet-4-6`：输入 `$3/M`，输出 `$15/M`，缓存读 `$0.30/M`，5 分钟缓存写 `$3.75/M`，1 小时缓存写 `$6.00/M`。
  - `gpt-5`（`packages/cost/models/authors/openai/gpt-5/endpoints.ts`）：输入 `$1.25/M`，缓存读 `$0.125/M`（0.1×），输出 `$10/M`（含 reasoning）。
  - （注：ClickHouse `default.request_response_rmt.cost` 为 `UInt64`，单位为 `10^-9` 美元，即 `cost / 1_000_000_000 = USD`；Jawn API `/v1/request/query-clickhouse` 直接返回该换算后的美元值，两者在全部 44 条记录中完全一致。）

---

## 2. 场景比对表（ClickHouse + Jawn API + Metrics API 实测）

说明：
- Helicone `prompt_tokens` 存的是**不含缓存**的非缓存输入 token；`completion_tokens` 对 OpenAI 存的是**扣除 reasoning 后**的可见输出 token（`reasoning_tokens` 单列）。
- 全部 44 条请求均在 ClickHouse 与 Jawn API 中各存 1 条记录（**无重复计数**，44 / 44）。
- 原始结果见 `industry/helicone/results_raw.json`。

### 2.1 Anthropic（经 `worker-anthropic` 代理，`anthropic 2.15.0`）

#### A. 主测：真实 Anthropic API 响应格式（含 `usage.cache_creation` 子对象，模型 `claude-sonnet-4-5-20250929`）

| 场景 | 真值（in / cr / cw / out / rsn / total） | ClickHouse 存储（in / cr / cw / out / rsn） | Jawn API `total_tokens` | Metrics API `avg_total` | Helicone 成本 | 真值成本（按 Helicone 单价） | 判定 |
|---|---|---|---|---|---|---|---|
| `create/cache_write` | 37 / 0 / 1900(5m) / 111 / 0 / 2048 | 37 / 0 / 1900 / 111 / 0 | ❌ **148**（0.072×，漏 cw） | ❌ **148** | ✅ **$0.008901**（1.000×） | $0.008901 | ⚠️ 成本精确；`total_tokens` 漏缓存 |
| `create/cache_read` | 41 / 1900 / 13(5m) / 123 / 0 / 2077 | 41 / 1900 / 13 / 123 / 0 | ❌ **164**（0.079×，漏 cr+cw） | ❌ **164** | ✅ **$0.00258675**（1.000×） | $0.00258675 | ⚠️ 成本精确；`total_tokens` 漏缓存 |
| `create_stream/cumulative` | 41 / 1900 / 13(5m) / 123 / 0 / 2077 | 41 / 1900 / 13 / 123 / 0 | ❌ **164** | — | ✅ **$0.00258675**（1.000×） | $0.00258675 | ⚠️ 流式输出 123（无 +1）且成本精确；`total_tokens` 漏缓存 |
| `create_stream/output_only` | 41 / 1900 / 13(5m) / 123 / 0 / 2077 | 41 / 1900 / 13 / 123 / 0 | ❌ **164** | — | ✅ **$0.00258675**（1.000×） | $0.00258675 | ⚠️ 正确合并 `message_start` + `message_delta` 且成本精确；`total_tokens` 漏缓存 |
| `stream_helper/cumulative` | 41 / 1900 / 13(5m) / 123 / 0 / 2077 | 41 / 1900 / 13 / 123 / 0 | ❌ **164** | — | ✅ **$0.00258675**（1.000×） | $0.00258675 | ⚠️ 同上 |
| `create/thinking` | 29 / 0 / 0 / 800 / 650 / 829 | 29 / 0 / 0 / 800 / **❌ 0** | ✅ 829 | — | ✅ **$0.012087**（1.000×） | $0.012087 | ⚠️ 成本精确，但不记录 Anthropic `reasoning_tokens` |
| `create_stream/thinking` | 29 / 0 / 0 / 800 / 650 / 829 | 29 / 0 / 0 / 800 / **❌ 0** | ✅ 829 | — | ✅ **$0.012087**（1.000×） | $0.012087 | ⚠️ 同上 |
| `create/cache_write_1h` | 37 / 0 / 1900(1h) / 111 / 0 / 2048 | 37 / 0 / 1900 / 111 / 0 | ❌ **148**（漏 cw） | ❌ **148** | ✅ **$0.013176**（1.000×） | $0.013176 | ⚠️ 1h 成本 100% 精确；`total_tokens` 漏缓存 |
| `create/cache_write_mixed` | 37 / 0 / 400(5m)+1500(1h) / 111 / 0 / 2048 | 37 / 0 / 1900 / 111 / 0 | ❌ **148**（漏 cw） | — | ✅ **$0.012276**（1.000×） | $0.012276 | ⚠️ 5m+1h 混合成本 100% 精确；`total_tokens` 漏缓存 |
| `create_stream/cache_write_1h` | 37 / 0 / 1900(1h) / 111 / 0 / 2048 | 37 / 0 / 1900 / 111 / 0 | ❌ **148**（漏 cw） | — | ✅ **$0.013176**（1.000×） | $0.013176 | ⚠️ 流式 1h 成本 100% 精确；`total_tokens` 漏缓存 |

#### B. 主测：请求使用无日期模型别名，响应体返回带日期快照 ID（模拟真实 Anthropic API 行为；均带 `usage.cache_creation`）

| 请求 `model` | 响应 `model` | 场景 | ClickHouse 存储 `model` | ClickHouse 存储（in / cr / cw / out） | Helicone 成本 | 真值成本（按 Helicone 单价） | 判定 |
|---|---|---|---|---|---|---|---|
| `claude-sonnet-4-5` | `claude-sonnet-4-5-20250929` | 全部 10 项（含非流式 + 5 项流式） | `claude-sonnet-4-5-20250929` | 与 A 组完全一致 | ✅ **$0.00258675 – $0.013176**（10/10 全部 1.000×） | $0.00258675 – $0.013176 | ✅ 响应体带日期 ID 优先，全部恢复精确 |
| `claude-haiku-4-5` | `claude-haiku-4-5-20251001` | `create/cache_write_1h` | `claude-haiku-4-5-20251001` | 37 / 0 / 1900 / 111 | ✅ **$0.004392**（1.000×） | $0.004392 | ✅ 响应体带日期 ID 优先，1h 计价精确 |
| `claude-haiku-4-5` | `claude-haiku-4-5-20251001` | `create_stream/cumulative` | `claude-haiku-4-5-20251001` | 41 / 1900 / 13 / 123 | ✅ **$0.00086225**（1.000×） | $0.00086225 | ✅ 流式 SSE `message_start` 也正确解析带日期 ID |
| `claude-opus-4-5` | `claude-opus-4-5-20251101` | `create/cache_write_1h` | `claude-opus-4-5-20251101` | 37 / 0 / 1900 / 111 | ✅ **$0.021960**（1.000×） | $0.021960 | ✅ 精确 |
| `claude-sonnet-4-6` | `claude-sonnet-4-6` | `create/cache_write_1h` | `claude-sonnet-4-6` | 37 / 0 / 1900 / 111 | ✅ **$0.013176**（1.000×） | $0.013176 | ✅ 精确 |

#### C. 附加对照：兼容上游 / 旧格式响应（缺少 `usage.cache_creation` 子对象，或响应回显无日期别名）

| 对照类别 | 场景 / 模型 | ClickHouse 存储（in / cr / cw / out） | Helicone 成本 | 真值成本 | 判定 |
|---|---|---|---|---|---|
| 缺 `usage.cache_creation` 子对象 | `create/cache_write`（`claude-sonnet-4-5-20250929`） | 37 / 0 / 1900 / 111 | ❌ **$0.001776**（0.200×） | $0.008901 | ❌ 缓存写按 $0 计费（仅缺子对象时触发） |
| 缺 `usage.cache_creation` 子对象 | `create/cache_read`（`claude-sonnet-4-5-20250929`） | 41 / 1900 / **❌ 0** / 123 | ❌ **$0.002538**（0.981×） | $0.00258675 | ❌ 13 个 cw 被抹为 0 且漏计费 |
| 缺 `usage.cache_creation` 子对象 | `create_stream/cumulative`、`output_only`、`stream_helper/cumulative`（共 3 项） | 41 / 1900 / **❌ 0** / 123 | ❌ **$0.002538**（0.981×） | $0.00258675 | ❌ 同上（3 项结果完全一致） |
| 响应 `model` 回显无日期别名（带子对象） | `claude-sonnet-4-5`（`cache_write` / `stream_cumulative` / `cache_write_1h`） | 37/0/1900/111、41/1900/13/123 | ❌ **$0.000000**（3 项均为 0） | $0.00258675 – $0.013176 | ❌ 响应无日期别名未注册，静默计价 $0 |
| 响应 `model` 回显无日期别名（带子对象） | `claude-haiku-4-5`（`cache_write_1h`） | 37 / 0 / 1900 / 111 | ❌ **$0.000000** | $0.004392 | ❌ 同上，静默计价 $0 |
| 响应 `model` 回显无日期别名（带子对象） | `claude-opus-4-5`（`cache_write_1h`） | 37 / 0 / 1900 / 111 | ✅ **$0.021960**（1.000×） | $0.021960 | ✅ 价格表已显式注册该别名 |
| 响应 `model` 回显无日期别名（带子对象） | `claude-sonnet-4-6`（`cache_write_1h`） | 37 / 0 / 1900 / 111 | ✅ **$0.013176**（1.000×） | $0.013176 | ✅ 价格表已显式注册该别名 |

### 2.2 OpenAI（经 `worker-openai` 代理，`openai 3.61.0`，模型 `gpt-5`）

| 场景 | 真值（in_uncached / cr / out_vis / rsn / total） | ClickHouse 存储（in / cr / cw / out / rsn） | Jawn API `total_tokens` | Metrics API `avg_total` | Helicone 成本 | 真值成本 | 判定 |
|---|---|---|---|---|---|---|---|
| `chat/cached` | 86 / 1920 / 300 / 0 / 2306 | 86 / 1920 / 0 / 300 / 0 | ❌ **386**（0.167×） | ❌ **386**（0.167×） | ✅ **$0.0033475**（1.000×） | $0.0033475 | ⚠️ 成本精确；`total_tokens` 漏 1920 缓存 |
| `chat/reasoning` | 120 / 0 / 260 / 640 / 1020 | 120 / 0 / 0 / 260 / 640 | ✅ 1020 | ❌ **380**（0.373×） | ✅ **$0.0091500**（1.000×） | $0.0091500 | ⚠️ 成本与列表 total 精确；看板 Metrics 漏 640 reasoning |
| `chat_stream_usage/cached` | 86 / 1920 / 300 / 0 / 2306 | 86 / 1920 / 0 / 300 / 0 | ❌ **386** | — | ✅ **$0.0033475**（1.000×） | $0.0033475 | ⚠️ 成本精确；`total_tokens` 漏缓存 |
| `chat_stream_usage/reasoning` | 120 / 0 / 260 / 640 / 1020 | 120 / 0 / 0 / 260 / 640 | ✅ 1020 | — | ✅ **$0.0091500**（1.000×） | $0.0091500 | ✅（同 `chat/reasoning`，看板指标会漏 reasoning） |
| `chat_stream_no_usage/cached` | 86 / 1920 / 300 / 0 / 2306（API 未返回 usage） | 0 / 0 / 0 / 0 / 0 | 0 | — | ❌ $0.000000（0.000×） | $0.0033475 | ⚠️ 静默记 0 与 $0（不注入 `include_usage`，不估算，无缺失标记） |
| `responses/cached` | 86 / 1920 / 300 / 0 / 2306 | 86 / 1920 / 0 / 300 / 0 | ❌ **386** | — | ✅ **$0.0033475**（1.000×） | $0.0033475 | ⚠️ 成本精确；`total_tokens` 漏缓存 |
| `responses/reasoning` | 120 / 0 / 260 / 640 / 1020 | 120 / 0 / 0 / 260 / 640 | ✅ 1020 | — | ✅ **$0.0091500**（1.000×） | $0.0091500 | ✅（同 `chat/reasoning`） |
| `responses_stream/cached` | 86 / 1920 / 300 / 0 / 2306 | 86 / 1920 / 0 / 300 / 0 | ❌ **386** | — | ✅ **$0.0033475**（1.000×） | $0.0033475 | ⚠️ 成本精确；`total_tokens` 漏缓存 |
| `responses_stream/reasoning` | 120 / 0 / 260 / 640 / 1020 | 120 / 0 / 0 / 260 / 640 | ✅ 1020 | — | ✅ **$0.0091500**（1.000×） | $0.0091500 | ✅（同 `chat/reasoning`） |

---

## 3. 发现（Findings）

### 发现 1：Jawn API 与看板 Metrics 的 `total_tokens` 均漏掉全部缓存 token，且看板 Metrics 还额外漏掉 OpenAI `reasoning_tokens`（**实测**）

这是本次测试中最可靠、完全不受 mock 格式影响的产品缺陷：

- **请求列表 API（`POST /v1/request/query-clickhouse`）**：
  - SQL 定义为 `(prompt_tokens + completion_tokens + reasoning_tokens) AS total_tokens`（`valhalla/jawn/src/lib/stores/request/request.ts:198,281`），**未包含** `prompt_cache_read_tokens` 和 `prompt_cache_write_tokens`。
  - 由于 Helicone 对 OpenAI 也把 `prompt_tokens` 减去了 `cached_tokens`（2006 − 1920 = 86），因此 `oai-gpt5/chat/cached`、`responses/cached` 等 4 个缓存场景的 `total_tokens` 全被报为 **386**（真值 **2306**，仅 **0.167×**，漏掉 83.3%）；Anthropic 真实格式 `cache_write` 报 **148**（真值 **2048**，0.072×）；`cache_read` 报 **164**（真值 **2077**，0.079×）。
- **看板统计 API（`POST /v1/metrics/averageTokensPerRequest`）**：
  - 实测 `oai-gpt5/chat/cached` 返回 `average_total_tokens_per_response = 386`（真值 2306）；`ant-dated-real/create/cache_write` 与 `cache_write_1h` 均返回 `148`（真值 2048）；`ant-dated-real/create/cache_read` 返回 `164`（真值 2077）。
  - 更严重的是，实测 `oai-gpt5/chat/reasoning` 返回 `average_prompt_tokens_per_response = 120`、`average_completion_tokens_per_response = 260`、**`average_total_tokens_per_response = 380`**（真值 **1020**，仅 **0.373×**）。因为 OpenAI 路径已将 640 个 reasoning token 从 `completion_tokens` 拆到了 `reasoning_tokens` 列，而 Metrics SQL（`MetricsManager.ts:438,770`）仅求 `prompt_tokens + completion_tokens`，导致同一笔推理请求在请求列表显示 1020 token、在统计指标里只显示 380 token（而成本 `$0.00915` 正常）。

### 发现 2：在真实 Anthropic 响应格式下，Helicone 原生正确支持 5m / 1h / 混合缓存计价（含流式），并优先按响应体模型名计价（**实测**）

- 当响应携带 `usage.cache_creation.ephemeral_{5m,1h}_input_tokens`（真实 Anthropic API 的返回格式），Helicone 网关直接读取原始响应体（不受 OTel semconv 缺失 TTL 字段的限制），在全部 10 个 Anthropic 场景下成本均**精确命中真值（1.000×）**：
  - 5 分钟缓存：`create/cache_write` = `$0.008901`，`create/cache_read` 及 3 个流式变体（`cumulative` / `output_only` / `stream_helper`）均为 `cw=13` 且 `$0.00258675`。
  - 1 小时与混合缓存：`create/cache_write_1h` = `$0.013176`（按 2.0× = `$6/M`），`create/cache_write_mixed`（400 5m + 1500 1h）= `$0.012276`，`create_stream/cache_write_1h` = `$0.013176`。
- 流式合并（`packages/cost/usage/anthropicUsageProcessor.ts:78-93`）用 `{ ...message_start.usage, ...message_delta.usage }` 覆盖，因此既保留了 `message_start` 中的 `cache_creation` 分档明细，又正确用最终 `output_tokens` 覆盖了占位值 `1`（无 OpenLLMetry #2 的 +1 问题），且对 `cumulative` 与 `output_only` 两种 SSE 风格均有效。
- 请求使用无日期别名（`claude-sonnet-4-5`、`claude-haiku-4-5`）时，只要响应体（非流式 JSON 或流式 SSE `message_start.message.model`）返回带日期快照 ID，Jawn 的 `calculateModel` 优先采用 `responseModel`（`valhalla/jawn/src/utils/modelMapper.ts:65-78`、`ResponseBodyHandler.ts:84-94`），实测 14/14 项（含非流式和全部流式）成本 100% 精确（13 项存为带日期 ID，加 1 项价格表已注册的别名 `claude-sonnet-4-6`）。（注：真实 Anthropic API 在请求无日期别名时返回带日期 ID 这一前提为**推断**，本测试未调用真实 API。）
- 唯一不足是 ClickHouse 表 `request_response_rmt` 只有合并后的 `prompt_cache_write_tokens` 一列，未分别持久化 5m / 1h 拆分列（仅在入库时算进 `cost`）。

### 发现 3：OpenAI 缓存、reasoning 与 Responses API 成本全数精确，但流式不带 `include_usage` 静默记 0，且 Anthropic 不记录 `reasoning_tokens`（**实测**）

- **OpenAI 正面表现**：`gpt-5` 下 Chat Completions（非流式、流式带 `include_usage`）与 Responses API（非流式、流式）全部 8 组带 usage 场景，缓存扣减（`2006 - 1920 = 86`）与 reasoning 拆列（`900 - 640 = 260` + `reasoning 640`）全部正确，无重复收费，成本全部精确命中真值（`$0.0033475` / `$0.0091500`，1.000×）。
- **OpenAI 流式不带 `include_usage`（`oai-gpt5/chat_stream_no_usage/cached`）**：Helicone 代理**不会**主动替客户端注入 `stream_options: {"include_usage": true}`，也不做本地 tokenizer 估算；ClickHouse 静默记录全 0 token 与 `$0` 成本（真值 `$0.0033475`），无“usage 缺失”标识。
- **Anthropic extended thinking（`create/thinking`、`create_stream/thinking`）**：`AnthropicUsageProcessor` 未读取 `usage.output_tokens_details.thinking_tokens`，`reasoning_tokens` 始终存为 `0`，800 个输出 token 全部保留在 `completion_tokens` 中。因 thinking token 与普通输出同价，成本 `$0.012087` 准确（1.000×），但无法在 Helicone 中按 reasoning 维度统计 Anthropic 思考用量。

### 发现 4：自托管源码栈（`main@9254d10e5f11`）的官方 `docker/docker-compose.yml` 存在 3 处开箱即坏的缺陷 + 1 条备注（**实测**）

本节针对 `main` 分支源码自行构建的 Docker Compose 栈（非官方预构建镜像）：

1. **Worker 构建路径与 Node 版本错误**：直接对官方 `docker/docker-compose.yml` 执行 `docker compose --profile workers build worker-openai-proxy`，立即报错退出：
   ```
   resolve : lstat .../worker/docker: no such file or directory
   ```
   原因是 compose 为 worker 指定了 `context: ../worker` 与 `dockerfile: docker/dockerfiles/dockerfile_worker`，而 `dockerfile_worker` 位于仓库根目录 `../docker/dockerfiles/`，且 worker 源码依赖 monorepo 根目录下的 `@helicone-package/cost` 与 `@helicone-package/secrets`。此外 `dockerfile_worker` 仍写着 `FROM node:18.11.0`，而 `worker/package.json` 要求 `node >= 20`（`wrangler ^4.27.0`）。
2. **缺少 Supabase / PostgREST 导致 Worker 无法鉴权**：官方 `docker-compose.yml` 已移除 Supabase，仅运行裸 Postgres（供 Jawn 的 Better Auth 直连）；但 Worker 源码（`worker/src/lib/db/DBWrapper.ts`）仍通过 `@supabase/supabase-js` 向 `env.SUPABASE_URL`（`wrangler.toml` 默认 `http://localhost:54321`）请求 `/rest/v1/helicone_api_keys` 和 `/rest/v1/organization`。不额外补配 PostgREST 无法落库。
3. **Jawn 漏配 `REQUEST_CACHE_KEY` 导致全部代理日志被静默丢弃**：官方 `docker-compose.yml` 的 `jawn` 服务未设置 `REQUEST_CACHE_KEY`，但 `worker/wrangler.toml` 默认带了开发密钥。Worker 发到 Jawn `/v1/log/request` 后，Jawn 返回 `200` 但在后台打印报错并丢弃整条请求（ClickHouse 0 行）：
   ```
   Reproducing error for request 0b1ad945-8a51-48fb-a69c-8f9cf28329dd for batch : Error processing authentication: Error: REQUEST_CACHE_KEY is not set, Context: AuthenticationHandler
   ```
- **备注（非源码栈故障）**：Docker Hub 预构建镜像 `helicone/helicone-all-in-one:latest` 与 `helicone/jawn` 停留在 `v2025.08.21`；同时上游文档 [`docs/getting-started/self-host/docker.mdx`](https://github.com/Helicone/helicone/blob/9254d10e5f11/docs/getting-started/self-host/docker.mdx)（第 33、129 行）及 [`docs/getting-started/self-host/manual.mdx`](https://github.com/Helicone/helicone/blob/9254d10e5f11/docs/getting-started/self-host/manual.mdx)（第 104 行）明确说明 Jawn 的 `/v1/gateway/*` 代理路由已移除，须配合独立网关运行。

### 发现 5：如果 Anthropic 兼容上游的响应里没有 `usage.cache_creation`，Helicone 会把缓存写入按 `$0` 计价（**源码 + 实测**）

- **实测表现（附加对照，2.1-C）**：
  - `ant-compat-no-subobj/create/cache_write`（in=37, `cache_creation_input_tokens=1900`, cr=0, out=111，无 `usage.cache_creation`）：ClickHouse 存 `prompt_cache_write_tokens = 1900`，但 `cost = $0.001776`（真值 `$0.008901`，**仅 0.200×**，1900 个缓存写 token 按 `$0` 计费）。
  - `ant-compat-no-subobj/create/cache_read` 及 3 个流式变体（in=41, `cache_creation_input_tokens=13`, `cache_read_input_tokens=1900`, out=123，无 `usage.cache_creation`）：ClickHouse 存 **`prompt_cache_write_tokens = 0`**（13 个写入 token 彻底丢失），`cost = $0.002538`（真值 `$0.00258675`，0.981×）。
- **源码根因（已核实）**：
  - `AnthropicUsageProcessor`（`packages/cost/usage/anthropicUsageProcessor.ts:107-134`）**完全忽略顶层 `usage.cache_creation_input_tokens`**，只读 `usage.cache_creation.ephemeral_5m_input_tokens` 和 `ephemeral_1h_input_tokens`。
  - 无 `cache_creation` 子对象时：若 `cache_read == 0`，`modelUsage.cacheDetails` 为 `undefined`，ClickHouse 写列回退读到 `legacyUsage.promptCacheWriteTokens = 1900`，但计价函数 `calculateModelCostBreakdown(modelUsage)` 看到 `cacheDetails` 为空于是缓存写计费 `$0`；若 `cache_read > 0`，`modelUsage.cacheDetails = { cachedInput: 1900 }` 非空，`HandlerContext.getPromptCacheWriteTokens`（`valhalla/jawn/src/lib/handlers/HandlerContext.ts:337-342`）直接返回 `0 + 0 = 0` 而不再回退 `legacyUsage`，把 13 个缓存写 token 连同费用一并抹零。
- **适用范围**：真实 Anthropic 原生 API 响应总带有 `usage.cache_creation` 细分对象（见仓库根目录 `mock_anthropic.py` L57–59 与 `verify_real_api.py` 实测记录），因此**对真实 Anthropic 原生流量不成立**；但**推断**任何省略该子对象的 Anthropic 兼容网关、代理或旧格式中转层都会触发此静默漏计与丢数。

### 发现 6：如果上游响应的 `model` 也是不带日期的别名，Sonnet 4.5 / Haiku 4.5 按 `$0` 计价且没有提示（**源码 + 实测**）

- **实测对比（2.1-B vs 2.1-C）**：
  - 当请求用 `claude-sonnet-4-5` 或 `claude-haiku-4-5`，且**响应体 `model` 返回带日期 ID**（如 `claude-sonnet-4-5-20250929`、`claude-haiku-4-5-20251001`，包含流式 SSE 的 `message_start.message.model`）时，Helicone 全部 12 项均按响应体的带日期 ID 入库并**100% 精确计价**（2.1-B）。
  - 当上游响应体**原样回显无日期别名**时（2.1-C）：`claude-sonnet-4-5`（`cache_write`、`stream_cumulative`、`cache_write_1h`）与 `claude-haiku-4-5`（`cache_write_1h`）全部静默计价 **`$0.000000`**，无任何报错或告警；同代 `claude-opus-4-5`（`$0.021960`）与 `claude-sonnet-4-6`（`$0.013176`）因价格表显式注册了无日期别名而计价正常。
- **源码根因（已核实）**：
  - `calculateModel` 优先级为 `modelOverride ?? responseModel ?? requestModel ?? modelFromPath`（`valhalla/jawn/src/utils/modelMapper.ts:65-78`、`ResponseBodyHandler.ts:84-94`），响应体模型名优先。
  - `packages/cost/providers/anthropic/index.ts:165,194` 中 Sonnet 4.5 与 Haiku 4.5 仅以带日期版本（`claude-sonnet-4-5-20250929`、`claude-haiku-4-5-20251001`）精确注册，未注册无日期别名；Opus 4.5（L669–671 `matches: ["claude-opus-4-5-20251101", "claude-opus-4-5"]`）与 Sonnet 4.6（L208）则注册了别名。
- **适用范围**：对于真实 Anthropic API，请求别名时响应通常会返回带日期 ID（**推断**，本仓库 `verify_real_api.py` 未打印 `model` 字段，真实 API 是否始终返回带日期 ID **待真实 API 验证**）；若经由不展开别名的兼容上游或测试 mock，则会触发 `$0` 静默计价。

### 发现 7：Jawn 的 OTLP 摄取端仅读已废弃的旧字段名，不支持现行 OTel GenAI 与 OpenInference 缓存/推理字段（**推断 / 源码审阅，未实测，不作为实测结论**）

- 审阅 `valhalla/jawn/src/managers/traceManager.ts:239-245`：`/v1/trace/log` 与 `/v1/trace/log-python` 仅映射 `gen_ai.usage.prompt_tokens`、`gen_ai.usage.completion_tokens`、`llm.usage.total_tokens`，不读取现行 OTel GenAI 规范的 `gen_ai.usage.input_tokens` / `output_tokens` / `cache_read` / `cache_write` / `reasoning`，也不读取 OpenInference 的 `llm.token_count.*`。该条仅为源码推断，未通过 OTLP 流量实测。

---

## 4. 测试局限与复现说明

- **测试局限**：
  1. 被测对象为上游 `main@9254d10e5f11` 源码自行构建的代理栈（额外补配 `postgrest:v12.2.3`、未启用 `prompt_security` 与 `web` 前端容器），不是官方预构建镜像；所有验证均直接读取 ClickHouse 原表、Jawn `/v1/request/query-clickhouse` 与 `/v1/metrics/averageTokensPerRequest`。
  2. 未调用真实 Anthropic / OpenAI API。主测使用 `industry/helicone/mock_anthropic_realistic.py` 模拟真实 Anthropic 响应格式（附带 `usage.cache_creation` 并将无日期别名解析为带日期 ID）；其中“真实 Anthropic API 请求无日期别名时响应总是返回带日期 ID”为**推断**，需真实 API 调用进一步确认。
  3. 未测试官方独立 Rust 网关 `helicone/ai-gateway`（Docker Hub 镜像停留在 2025-07-30），本次测的是 `Helicone/helicone` 仓库内随官方 `docker-compose.yml` 维护的 `worker`（`OPENAI_PROXY` / `ANTHROPIC_PROXY`）+ `jawn` 组合。
  4. 未实测 Gemini 代理路径、大载荷（8 MiB）及 Jawn OTLP 接口的运行时行为（仅源码审阅）。
- **复现步骤**（均在 `industry/helicone/` 下，宿主机端口 `45100-45299`）：
  1. 浅克隆上游仓库：`git clone --depth 1 https://github.com/Helicone/helicone.git industry/helicone/upstream`
  2. 启动栈：`cd industry/helicone && COMPOSE_BAKE=false docker compose up -d --build`
  3. 在 Postgres 写入本地测试用户、组织、`organization_member` 及 API key `sk-helicone-aaaaaaa-bbbbbbb-ccccccc-ddddddd`（`SHA-256("Bearer <key>")`，`key_permissions='rw'`）。
  4. 运行测试：`uv run --no-project --with anthropic --with openai python3 industry/helicone/run_proxy_tests.py`
  5. 保留的复现文件：`docker-compose.yml`、`Dockerfile.jawn`、`Dockerfile.worker`、`mock_anthropic_realistic.py`、`mock_sidecar.py`、`run_proxy_tests.py`、`results_raw.json`。

---

## 5. 修订说明（2026-12-01 按 `REVIEW-wave2.md` 第 5 节修订）

- **改了什么**：
  1. **新增贴近真实 Anthropic API 响应格式的 mock 变体**（`industry/helicone/mock_anthropic_realistic.py`，未改动根目录 `mock_anthropic.py`）：为全部 5 分钟缓存场景补上 `usage.cache_creation: {ephemeral_5m_input_tokens, ephemeral_1h_input_tokens}`，并将无日期模型别名在响应 `model` 字段（含 SSE `message_start.message.model`）解析为带日期快照 ID；同时保留请求头开关以复现旧格式/兼容上游对照。
  2. **使用新端口范围（`45100-45299`）重建并重跑整套 Helicone 栈（44 个端到端场景 + 5 组 Metrics API 查询）**：
     - 实测确认：在真实响应格式下，Anthropic 全部 10 个带日期场景及 14 个“请求无日期别名”场景（其中 13 项响应返回带日期 ID，1 项为价格表已注册的别名 `claude-sonnet-4-6`，覆盖 `claude-sonnet-4-5`、`claude-haiku-4-5`、`claude-opus-4-5`、`claude-sonnet-4-6` 的非流式与流式 SSE）**成本全部 100% 精确命中真值（1.000×）**。
     - 实测确认：原报告表 2.1 中缓存写 `$0`（0.200× / 0.981×）与别名 `$0` 两组 ❌ 均只在响应缺少 `usage.cache_creation` 子对象或响应 `model` 回显无日期别名时出现。
  3. **重构表 2.1 与第 3 节发现排序及定性**：
     - 表 2.1 以真实格式结果为主表（A 组 + B 组），将缺子对象与回显别名两组降为“兼容上游 / 旧格式附加对照”（C 组）。
     - 将不受 mock 影响的 `total_tokens` 漏缓存与 Metrics 漏 reasoning（原发现 5）提升为**发现 1**。
     - 原发现 2、4 降级为**发现 5、6**，明确限定触发条件（兼容上游缺子对象 / 响应回显无日期别名），并对“真实 API 总是返回带日期 ID”及“哪些兼容网关会触发”严格标注“推断”。
     - 原发现 1 改为**3 处缺陷 + 1 条备注**（见发现 4），补充了上游文档 `docs/getting-started/self-host/docker.mdx`（L33、L129）与 `manual.mdx`（L104）中移除 `/v1/gateway/*` 的准确出处，并在第 1 节与第 4 节明确限定被测对象为 `main@9254d10e5f11` 源码自行构建的栈。
     - 同步修正表 2.2 中 `chat_stream_no_usage/cached` 的真值成本列为 `$0.0033475`（按 `PROTOCOL.md` 协议）。
- **为什么改**：
  - `REVIEW-wave2.md` 第 5 节指出，原报告中 Anthropic 部分最显眼的两条 ❌（5m 缓存写按 `$0` 计费、无日期别名按 `$0` 计费）是由根目录 `mock_anthropic.py` 省略 `usage.cache_creation` 子对象且原样回显请求别名造成的，与真实 Anthropic API 响应格式不符。直接将其作为 Helicone 对真实 Anthropic 流量的主要缺陷会误导读者；补测真实格式并区分为“主测”与“兼容上游对照”后，报告更准确地反映了 Helicone 的真实表现（成本计价准确，主要可靠缺陷集中在 `total_tokens` 漏缓存、Metrics 漏 reasoning 与官方自托管 compose 缺陷）。
