[English](RESULT.md) | 中文

# SigNoz（v0.152.0 / signoz-otel-collector v0.144.19）测试报告

> 测试日期：2026-12-01（同日按 `REVIEW-wave3.md` 第 1 节完成脚本修复、Phase 1/2 完整重跑与报告修订）  
> 定位：开源 OpenTelemetry 原生全栈可观测性平台（自托管官方 Foundry Docker Compose：SigNoz Server + `signoz-otel-collector` + ClickHouse + ClickHouse Keeper + PostgreSQL），内置 AI Observability 视图、系统看板 `AI Observability Overview`（v3）、OpAMP 动态下发的 `signozspanmapper` 与摄入端计价处理器 `signozllmpricing`。  
> 测试重点：OTLP 接收后从 ClickHouse `signoz_traces.signoz_index_v3` 与 SigNoz API（Query Builder v5 `/api/v5/query_range`、`/api/v1/llm_pricing_rules*`）读回 `gen_ai.usage.*` / `llm.token_count.*` 与 `signoz.gen_ai.usage.*.cost` 属性，核对完整性、属性映射、开箱/配价计费准确性、内置看板公式、以及默认 OTLP 接收上限与自监控可见性。  
> 所有结论均已标注 **实测** 或 **推算**（源码/文档核对项亦分别标明）。

---

## 1. 服务、版本与运行方式

| 项目 | 详情 |
|---|---|
| 服务与部署方式 | SigNoz 自托管，官方最新 Docker Compose（`SigNoz/signoz` 的 `deploy/docker` 与 `install.sh` 已弃用，官方已迁移至 `SigNoz/foundry` `v0.5.0` 生成的标准 `compose.yaml` 及配置文件，原样挂载，**未修改任何 OTLP receiver 大小上限、ClickHouse schema、batch、spanmapper 或 llmpricing 默认配置**） |
| 镜像与精确 Digest（`linux/arm64`） | • `signoz/signoz:latest` → API 报告 `v0.152.0` (`ee: Y`)，`sha256:27ed50b3a022f72646675082c65b3011a00df28568488faada71a664651e5387`<br>• `signoz/signoz-otel-collector:latest`（对应上游 release `v0.144.19`，内部 OTel Collector Core `v0.144.0`），`sha256:0d1fbafa9ee8aecc9fead3d577362d04a771158f3622d0e3fcde792017f5faae`<br>• `clickhouse/clickhouse-server:25.12.5`，`sha256:cacf32d6884291dc2ff5e0156a97f46fc53ff7c929a7906d114e268a929dfd3a`<br>• `clickhouse/clickhouse-keeper:25.12.5`，`sha256:525b8b0f93ccb371131c46f22a066ea43d33d74aba314203e8044609945d8524`<br>• `postgres:16`，`sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a` |
| 运行方式与引导说明 | • **首次零参数启动**：严格按官方 `compose.yaml` 启动，在完成首次引导前实测 OTLP 4317/4318 未监听（见发现 1）。<br>• **正式测试启动**：仅给 `ind-signoz-server` 添加官方本地 root 引导变量（`SIGNOZ_USER_ROOT_ENABLED=true`、`SIGNOZ_USER_ROOT_EMAIL=admin@tracecheck.local`、`SIGNOZ_USER_ROOT_PASSWORD=TraceCheck#Local123`，并关闭外发遥测 `SIGNOZ_ANALYTICS_ENABLED=false`、`SIGNOZ_STATSREPORTER_ENABLED=false`），无需联网、无需注册任何外部账号；初始化本地 `default` Organization 后，OpAMP 自动将真实 pipeline 与 3 组默认 `span_mapper_group`（`gen_ai.llm` v5、`gen_ai.agent` v3、`gen_ai.tool` v3）下发至 `ind-signoz-ingester`。 |
| 端口映射与容器名 | 容器前缀 `ind-signoz-*`（7 个容器：`server`、`ingester`、`clickhouse`、`clickhouse-keeper`、`postgres`、`migrator`、`ch-user-scripts`）；宿主机绑定 `127.0.0.1`。<br>• 当前脚本与 `deploy/compose.yaml`（本次修复重跑独占段 `45500-45699`）：UI/API `45580->8080`、OTLP gRPC `45517->4317`、OTLP HTTP `45518->4318`、ClickHouse HTTP `45623->8123`、Collector Health `45633->13133`；Mock 端口 `45691-45694`（初测 `raw_limits.json` 运行于独占段 `44000-44199`，`raw_scenarios.json` 为修复后于 `45500-45699` 完整重跑产物）。 |
| 生效的 Collector 关键默认配置 | 从容器内 `/var/tmp/collector-config.yaml` 读出：<br>• `receivers.otlp.protocols.grpc`：`endpoint: 0.0.0.0:4317`（未设 `max_recv_msg_size_mib`，沿用默认 **4 MiB**）<br>• `receivers.otlp.protocols.http`：`endpoint: 0.0.0.0:4318`（未设 `max_request_body_size`，沿用默认 **20 MiB**）<br>• `service.pipelines.traces.processors`：`[signozspanmetrics/delta, signozspanmapper, signozllmpricing, filter/drop_stale, batch]`<br>• `processors.batch`：`send_batch_size: 50000`、`send_batch_max_size: 55000`、`timeout: 5s`<br>• `processors.signozllmpricing`：`attrs: {model: gen_ai.request.model, in: gen_ai.usage.input_tokens, out: gen_ai.usage.output_tokens, cache_read: gen_ai.usage.cache_read.input_tokens, cache_write: gen_ai.usage.cache_creation.input_tokens}`；默认 `default_pricing.rules: []`<br>• `exporters.clickhousetraces`：`use_new_schema: true`、`sending_queue.enabled: false`、`timeout: 45s` |
| ClickHouse 表结构 | `signoz_traces.signoz_index_v3`（`ENGINE = ReplicatedMergeTree`，TTL 15 天）：<br>• `attributes_number Map(LowCardinality(String), Float64)`<br>• `attributes_string Map(LowCardinality(String), String)`<br>• `attributes_bool Map(LowCardinality(String), Bool)`<br>• `attributes JSON(max_dynamic_paths = 0)`、`resources_string Map(LowCardinality(String), String)` |
| 实测资源占用 | 5 个常驻容器运行期内存合计约 **1.97 GiB**（`docker stats --no-stream`）：ClickHouse `1.033 GiB`、`ind-signoz-ingester` `807.2 MiB`、ClickHouse Keeper `59.4 MiB`、SigNoz Server `49.2 MiB`、Postgres `27.6 MiB`。 |
| 客户端与插桩版本 | `anthropic==2.15.0`、`openai==3.61.0`、`google-genai==3.6.1`、`opentelemetry-sdk==1.45.2`、`opentelemetry-exporter-otlp-proto-{http,grpc}==1.45.2`；OpenLLMetry：`opentelemetry-instrumentation-{anthropic,openai,google-generativeai}==0.63.1`；OpenInference：`openinference-instrumentation-anthropic==3.3.9`、`openinference-instrumentation-openai==0.1.77`、`openinference-instrumentation-google-genai==1.6.7`。 |
| 复现脚本与产物 | `industry/signoz/deploy/`（官方 Foundry 配置 + 端口隔离 `compose.yaml`）；`industry/signoz/test_scenarios.py` → `raw_scenarios.json`（已修复 `PUT /api/v1/llm_pricing_rules` 并在干净实例上完整重跑 Phase 1 + Phase 2）；`industry/signoz/test_limits.py` → `raw_limits.json`；内置系统看板导出 `system_ai_dashboard.json`。 |

---

## 2. 场景 × 插桩测试结果总表

### 2.1 最小场景集（ClickHouse 原表 + SigNoz `signozllmpricing` 计价 + 内置看板 QBv5 API）

> 说明：
> 1. **Phase 1（自托管默认，0 条定价规则——属文档行为，见发现 2）**：全部 23 组场景 span 与 token 属性 **100% 完整落盘**，因自托管社区版默认未配置模型价格表，所有 span 的 `signoz.gen_ai.usage.*.cost` 均为 **未写入 / `$0`**；`/api/v1/llm_pricing_rules/unmapped_models` 返回 4 项未定价模型（实测记录于 `raw_scenarios.json` 的 `phase1_unmapped_models`：`claude-sonnet-4-5/anthropic` 29 spans、`gpt-5/openai` 8 spans、`gemini-2.5-pro/google` 2 spans、`gemini-2.5-pro/gcp.gen_ai` 2 spans）。
> 2. **Phase 2（通过 `PUT /api/v1/llm_pricing_rules` 配置官方标价后）**：写入与真值一致的单价——`claude-sonnet-4-5`（in `$3/M`、out `$15/M`、cache read `$0.30/M`、cache write `$3.75/M`，SigNoz 规则模型**不支持 1h TTL 单价**）、`gpt-5` 与 `gemini-2.5-pro`（in `$1.25/M`、out `$10/M`、cache read `$0.125/M`）。接口返回 `HTTP 204`，OpAMP 在 `4.19 s`（含 3 s Collector 重载等待）内同步到 `ind-signoz-ingester`，随后重跑全部 23 组场景并通过 SigNoz Query Builder v5 API (`/api/v5/query_range`) 执行内置系统看板 `AI Observability Overview` 的真实公式（`Total cost`、`Total tokens`、`Prompt cache hit ratio = (B/(A+B))*100`）；`phase2_unmapped_models` 随之清空为 `[]`。

| Provider / 场景 | 插桩栈 | 发送 / 存入 Span（Trace） | ClickHouse `attributes_number` 合计（映射后 `gen_ai.usage.*`） | Phase 1 未配价成本（文档行为） | Phase 2 成本 vs 真值（ClickHouse & API 一致） | 内置看板 `Prompt cache hit ratio` vs 真实命中率 | 结论 |
|---|---|---|---|---|---|---|---|
| Anthropic `create/cache_write` | `openllmetry` | 2 / 2（2t） | `in=3874, out=222, cr=0, cw=3800`（原 `cache_write` 与 `cache_creation` 均保留） | — 无（`$0`） | ❌ `$0.017802` vs `$0.008901`（**2.000×**） | `0%`（真值 `0%`） | CH 无损；❌ 2× 重复计数（#1）不去重 |
| Anthropic `create/cache_write` | `openinference` | 1 / 1（1t） | `in=1937, out=111, cw=1900`（原 `llm.token_count.*` 保留） | — 无（`$0`） | ✅ `$0.008901` vs `$0.008901`（1.000×） | `None`（无 `cr` 键） | ✅ 配价后完全准确 |
| Anthropic `create/cache_read` | `openllmetry` | 2 / 2（2t） | `in=3908, out=246, cr=3800, cw=26` | — 无（`$0`） | ❌ `$0.005174` vs `$0.002587`（**2.000×**） | ❌ **`49.299%`** vs `97.236%` | ❌ 2× 重复（#1）+ 看板命中率公式错 |
| Anthropic `create/cache_read`（`OUTER_SPAN=1` 对照） | `openllmetry` | 3 / 3（1t） | 同 `trace_id` 存 `app.request` + 2 个兄弟 LLM span，合计同上 | — 无（`$0`） | ❌ `$0.005174` vs `$0.002587`（**2.000×**） | ❌ **`49.299%`** vs `97.236%` | ❌ 同 trace 兄弟 span 同样不去重 |
| Anthropic `create/cache_read` | `openinference` | 1 / 1（1t） | `in=1954, out=123, cr=1900, cw=13` | — 无（`$0`） | ✅ `$0.002587` vs `$0.002587`（1.000×） | ❌ **`49.299%`** vs `97.236%` | 配价准确；❌ 看板缓存命中率腰斩 |
| Anthropic `create_stream/cumulative` | `openllmetry` | 2 / 2（2t） | `in=3908, out=247, cr=3800, cw=26`（含 #2 流式 +1） | — 无（`$0`） | ❌ `$0.005189` vs `$0.002587`（**2.006×**） | ❌ **`49.299%`** vs `97.236%` | ❌ 继承 #1（2×）+ #2（+1 output）+ 命中率错 |
| Anthropic `create_stream/cumulative` | `openinference` | 1 / 1（1t） | `in=1954, out=123, cr=1900, cw=13` | — 无（`$0`） | ✅ `$0.002587` vs `$0.002587`（1.000×） | ❌ **`49.299%`** vs `97.236%` | 配价准确；❌ 看板缓存命中率腰斩 |
| Anthropic `create/thinking` | `openllmetry` | 2 / 2（2t） | `in=58, out=1600, reas=650`（仅 SDK 原生 span 带 reasoning，#4） | — 无（`$0`） | ❌ `$0.024174` vs `$0.012087`（**2.000×**） | `0%` | ❌ 2× 重复（#1）+ OpenLLMetry 缺 reasoning（#4） |
| Anthropic `create/thinking` | `openinference` | 1 / 1（1t） | `in=29, out=800, reas=650` | — 无（`$0`） | ✅ `$0.012087` vs `$0.012087`（1.000×） | `None` | ✅ 存储与配价均准确 |
| Anthropic `create/cache_write_1h`（HTTP & gRPC 均测） | `openllmetry` | 2 / 2（2t） | SDK 原生完整保留私有字段 `ephemeral_1h_input_tokens=1900`、`ephemeral_5m_input_tokens=0`；映射后 `cw=3800` | — 无（`$0`） | ❌ `$0.017802` vs `$0.013176`（**1.351×**；单 span `0.676×`） | `0%` | CH 保留 1h 字段（HTTP/gRPC 一致）；❌ 按 5m 计价（#8）叠加 2× 重复 |
| Anthropic `create/cache_write_1h`（HTTP & gRPC 均测） | `openinference` | 1 / 1（1t） | `in=1937, out=111, cw=1900`（无 1h 明细，#8） | — 无（`$0`） | ❌ `$0.008901` vs `$0.013176`（**0.676×**） | `None` | CH 无损；❌ 按 5m 价 `$3.75/M` 而非 1h 价 `$6/M` 计费 |
| Anthropic `create/cache_write_mixed`（附加） | `openllmetry` / `openinference` | 2/2、1/1 | SDK 原生保留 `ephemeral_5m=400, ephemeral_1h=1500` | — 无（`$0`） | ❌ OLLM `$0.017802`（**1.450×**）；OI `$0.008901`（**0.725×**） | `0%` / `None` | 同上，不支持 TTL 分档 |
| OpenAI `chat/cached` | `openllmetry` | 1 / 1（1t） | `in=2006, out=300, cr=1920, reas=0` | — 无（`$0`） | ✅ `$0.003348` vs `$0.003348`（1.000×） | ❌ **`48.905%`** vs `95.713%` | 配价准确（正确扣减 cached）；❌ 看板命中率腰斩 |
| OpenAI `chat/cached` | `openinference` | 1 / 1（1t） | `in=2006, out=300, cr=1920, reas=0` | — 无（`$0`） | ✅ `$0.003348` vs `$0.003348`（1.000×） | ❌ **`48.905%`** vs `95.713%` | 配价准确；❌ 看板命中率腰斩 |
| OpenAI `chat/reasoning` | `openllmetry` | 1 / 1（1t） | `in=120, out=900, cr=0`；原 `reasoning_tokens=640` 保留并映射出规范 `reasoning.output_tokens=640` | — 无（`$0`） | ✅ `$0.009150` vs `$0.009150`（1.000×） | `0%` | ✅ 映射规范名且不重复计费（优于 Langfuse #14） |
| OpenAI `chat/reasoning` | `openinference` | 1 / 1（1t） | `in=120, out=900, cr=0, reas=640` | — 无（`$0`） | ✅ `$0.009150` vs `$0.009150`（1.000×） | `0%` | ✅ 存储与配价均准确 |
| OpenAI `chat_stream_no_usage/cached` | `openllmetry` & `openinference` | 1 / 1（1t） | `{}`（无 token 属性，#13） | `$0` | ⚠️ `$0.000000`（API 未返回 usage） | `None` | ✅ 原样透传无 usage，成本为空/`$0` |
| Gemini `generate/thinking` | `openinference` | 1 / 1（1t） | `in=120, out=900, reas=640` | — 无（`$0`） | ✅ `$0.009150` vs `$0.009150`（1.000×） | `None` | ✅ 存储与配价均准确 |
| Gemini `generate/thinking`（附加对照） | `openllmetry` | 1 / 1（1t） | `in=120, out=900, reas=640`（原 `reasoning_tokens=640` 保留并映射） | — 无（`$0`） | ✅ `$0.009150` vs `$0.009150`（1.000×） | `None` | ✅ 存储与配价均准确 |

> 注：OpenLIT 依 `PROTOCOL.md` 跳过（依赖锁死 `anthropic<1.0` / `openai<3.0`，与当前 `anthropic 2.15.0` / `openai 3.61.0` 冲突）；但已在下方 2.2C 中通过手工构造 OpenLIT 风格 Anthropic exclusive span 专项验证了 `signozllmpricing` 的处理边界。

---

### 2.2 默认接收上限、批量累积与精确边界探测（PROTOCOL 第 4 条）

#### A. 单 span 大载荷（每组连续发 3 次调用：小 / 大 / 小）

| 场景 | 插桩栈 | 协议 | 处理器 | 发送 / 存入 Span | 发送 / ClickHouse 最大属性字节 | 客户端耗时 | Collector 报错日志 | 客户端精确报错 |
|---|---|---|---|---|---|---|---|---|
| `payload/text_8m` | `openinference` | gRPC | Simple | 3 / **2** | 8,008,928 / 8,953（大 span 丢失） | 8.001 s | **0 行** | ❌ `StatusCode.RESOURCE_EXHAUSTED`, `grpc: received message larger than max (16019690 vs. 4194304)` |
| `payload/text_8m` | `openinference` | gRPC | **Batch** | 3 / **0** | 8,008,928 / 0 | 8.766 s | **0 行** | ❌ `StatusCode.RESOURCE_EXHAUSTED`, `grpc: received message larger than max (16058385 vs. 4194304)`，**整批全丢** |
| `payload/text_8m` | `openinference` | HTTP | Simple | 3 / **3** | 8,008,928 / **8,008,928**（无截断） | 1.197 s | 0 行 | ✅ 无报错 |
| `payload/text_8m` | `openinference` | HTTP | Batch | 3 / **3** | 8,008,928 / **8,008,928**（无截断） | 1.053 s | 0 行 | ✅ 无报错 |
| `payload/text_8m` | `openllmetry` | gRPC | Simple | 6 / **5** | 8,000,054 / 8,733（大 span 丢失，其 SDK 原生 span 存活） | 7.279 s | **0 行** | ❌ `StatusCode.RESOURCE_EXHAUSTED`, `grpc: received message larger than max (8009919 vs. 4194304)` |
| `payload/text_8m` | `openllmetry` | gRPC | **Batch** | 6 / **0** | 8,000,054 / 0 | 8.332 s | **0 行** | ❌ `StatusCode.RESOURCE_EXHAUSTED`, `grpc: received message larger than max (8031388 vs. 4194304)`，**整批 6 个全丢** |
| `payload/text_8m` | `openllmetry` | HTTP | Simple / Batch | 6 / **6** | 8,000,054 / **8,000,054**（无截断） | 1.024 / 1.056 s | 0 行 | ✅ 无报错 |
| `payload/text_2m` | `openinference` | gRPC | Simple / Batch | 3 / **3** | 2,008,928 / **2,008,928**（无截断） | 1.021 / 1.035 s | 0 行 | ✅ 整 span ~4.02 MB < 4 MiB，全部通过 |
| `payload/image_3m` | `openinference` | gRPC / HTTP | Simple | 3 / **3** | 3,009,072 / **3,009,072**（无截断） | 1.021 / 1.036 s | 0 行 | ✅ 3 MB base64 图片完整入库 |

#### B. 批量中等 prompt 累积超限（默认 `BatchSpanProcessor`）

| 场景 | 插桩栈 | 协议 | 压缩 | 发送 / 存入 Span | 批内属性总字节 | Shutdown 耗时 | Collector 报错日志 | 客户端精确报错 |
|---|---|---|---|---|---|---|---|---|
| 10 × 250 KiB | `openinference` | gRPC | 无 | 10 / **0** | 5,128,970 B | 6.777 s | **0 行** | ❌ `StatusCode.RESOURCE_EXHAUSTED`, `grpc: received message larger than max (5138489 vs. 4194304)` |
| 10 × 250 KiB | `openinference` | gRPC | `gzip` | 10 / **0** | 5,128,970 B | 6.299 s | **0 行** | ❌ `StatusCode.RESOURCE_EXHAUSTED`, `grpc: received message after decompression larger than max 4194304` |
| 10 × 250 KiB | `openinference` | HTTP | 无 | 10 / **10** | 5,128,970 B | 0.016 s | 0 行 | ✅ 未超 HTTP 20 MiB |
| 10 × 250 KiB | `openllmetry` | gRPC | 无 | 20 / **20** | 2,564,780 B | 0.011 s | 0 行 | ✅ 单份内容 ~2.56 MB < 4 MiB |
| 20 × 250 KiB | `openllmetry` | gRPC | 无 | 40 / **0** | 5,129,560 B | 7.499 s | **0 行** | ❌ `StatusCode.RESOURCE_EXHAUSTED`, `grpc: received message larger than max (5153319 vs. 4194304)` |
| 45 × 250 KiB | `openinference` | HTTP | 无 | 45 / **0** | 23,080,407 B | 0.057 s | **0 行** | ❌ `Failed to export spans batch code: 400, reason: Bad Request`（超 HTTP 20 MiB） |
| 45 × 250 KiB | `openinference` | HTTP | `gzip` | 45 / **0** | 23,080,410 B | 0.102 s | **0 行** | ❌ `Failed to export spans batch code: 400, reason: Bad Request`（HTTP gzip 同样按解压后校验） |

#### C. 精确字节边界、无截断极限、数据类型与 `signozllmpricing` 边界探针

| 探测项 | 输入规格 | 结果 | 精确响应 / ClickHouse 读回值 |
|---|---|---|---|
| OTLP/gRPC 精确上限 | 序列化后恰好 `4,194,304 B`（4 MiB） | ✅ 存入 1 行 | 无报错 |
| OTLP/gRPC 上限 +1 B | `4,194,305 B`，无压缩 | ❌ 拒绝（0 行，0 日志） | `StatusCode.RESOURCE_EXHAUSTED`: `grpc: received message larger than max (4194305 vs. 4194304)` |
| OTLP/gRPC 上限 +1 B + gzip | 解压后 `4,194,305 B`，gzip 压缩 | ❌ 拒绝（0 行，0 日志） | `StatusCode.RESOURCE_EXHAUSTED`: `grpc: received message after decompression larger than max 4194304` |
| OTLP/HTTP 精确上限 | 请求体恰好 `20,971,520 B`（20 MiB） | ✅ `HTTP 200`，存入 1 行 | `probe.payload` 存回 `20,971,328 B` 无截断 |
| OTLP/HTTP 上限 +1 B | 请求体 `20,971,521 B`（20 MiB + 1 B） | ❌ `HTTP 400`（0 行，0 日志） | protobuf 错误体：`http: request body too large` |
| OTLP/HTTP 上限 +1 B + gzip | 解压后 `20,971,521 B`，线上压缩后仅 `20,603 B` | ❌ `HTTP 400`（0 行，0 日志） | protobuf 错误体：`http: request body too large` |
| 18 MiB 单属性完整性 | `gen_ai.input.messages` = `18,874,368 B`（HTTP） | ✅ `HTTP 200`，100% 完整 | `length=18874368`，SHA-256 `21675883...99f4a631` 逐字节一致，`in_tok=9999` |
| 多字节 UTF-8 中文 + Emoji | `8,500` 字符（`26,714 B`） | ✅ 无截断、无乱码 | `length=26714, lengthUTF8=8500`，SHA-256 `74b0bbd6...0c3c18f8c` 一致 |
| 属性数据类型与 `Float64` 精度 | `int64=9007199254740993`（$2^{53}+1$）、`double`、`bool`、`array`、`kvlist` | ⚠️ **`attributes_number` 丢失末位精度** | `attributes_number['probe.int_over_2p53']=9007199254740992`（截圆）；同行的 `attributes` JSON 列仍为 `9007199254740993`；`kvlist` 拍平写入 `attributes_number`；`array` 序列化存入 `attributes_string` |
| 协议级重复（同 `trace_id + span_id`） | 两次 HTTP POST 完全相同 span | ⚠️ **存入 2 行（不去重）** | `ReplicatedMergeTree` 表保留 2 行完全相同记录 |
| `signozllmpricing`：OpenLIT 风格 exclusive（`cached > in`） | `claude-sonnet-4-5`, `in=41, cr=1900, cw=13, out=123` | ✅ **`$0.00258675`（1.000×）** | `normalize()` 检测到 `1913 > 41` 保持 additive，精确等于真值（不产生负数） |
| `signozllmpricing`：非规范 exclusive 输入且 `cached <= in`（边界） | `claude-sonnet-4-5`, `in=2000, cr=100, out=100` | ⚠️ **`$0.007230` vs `$0.007530`（0.960×）** | 输入本身违反 OTel 规范；`cache.mode` 无效，仅靠 `cached > in` 启发式无法区分，扣减为 `1900` |
| `signozllmpricing`：人工构造字符串类型 token（非规范输入边界） | `gpt-5`, `input_tokens="2000", output_tokens="300"` | ⚠️ **0 成本，不入数值列** | 存入 `attributes_string`，`attributes_number` 为 `{}`，未写入任何 `signoz.gen_ai.*` 成本属性 |
| `signozllmpricing`：客户端伪造 cost 属性 | `gpt-5`, `in=1000, out=100`, 自带 `tokens.cost=999.99` | ✅ **`$0.002250`** | `isReservedCostAttr` 剥离伪造值并按规则重算 |
| `signozllmpricing`：带日期后缀模型名 | `claude-sonnet-4-5-20250929`, `in=1000, out=100` | ✅ **`$0.004500`** | 前缀匹配规则 `["claude-sonnet-4-5"]` 生效 |

---

## 3. 核心发现（Findings）

### 发现 1：官方 Foundry Compose 零参数首次启动后，在完成首次引导之前，健康检查全绿但 OTLP 4317/4318 端口未打开且直接丢数据【实测】
- **正常使用背景**：自托管 SigNoz 首次部署的正常流程是先打开 Web UI 创建本地管理员账号与本地 Organization（**无需注册任何外部账号，也无需联网**），完成引导后 OTLP 端口随即打开。
- **实际风险（实测）**：在完成首次引导之前的窗口期内，按官方 Foundry `compose.yaml` 零参数启动后，`ind-signoz-ingester` 健康检查 `GET :13133/` 已返回 `{"status":"Server available"}`，`ind-signoz-server` 返回 `{"status":"ok"}`，但此时向 OTLP/HTTP `:4318/v1/traces` 发送数据会直接被断开连接、静默丢失：
  ```text
  curl: (52) Empty reply from server
  ```
- **根因（实测核对 `/var/tmp/collector-config.yaml` 与容器日志）**：`ind-signoz-ingester` 携带 `--manager-config=/etc/opamp-config.yaml` 启动时，初始有效配置把 `traces`/`logs`/`metrics` 全部写成了 `receivers: [nop] -> exporters: [nop]`；而 `ind-signoz-server` 在尚未创建本地 Organization（`setupCompleted: false`，`orgs: 0`）时，OpAMP 服务端每 30 秒报错：
  ```text
  "level":"ERROR","msg":"failed to find or create agent","exception.message":"cannot create agent without orgId"
  ```
  同时系统看板与默认 `span_mapper_group` 均以 `"orgs":0` 跳过初始化。
- 只有在完成首次引导创建本地 Organization 后（例如通过 Web UI 建本地管理员账号，或配置官方引导变量 `SIGNOZ_USER_ROOT_ENABLED=true`），OpAMP 才会把真实 `otlp` receiver、3 组 `gen_ai.*` span mapper 与 ClickHouse exporter 下发给 Collector，4317/4318 才真正开始监听。对于自动化部署或先起采集端再配 UI 的团队，容易被全绿的健康检查误导而丢失早期数据。

### 发现 2：自托管社区版按文档默认没有价格表（Cloud 有），必须手动录入或用 OpenRouter 同步脚本；后补的价格不回溯【实测 + 文档核对】
- **文档写明的行为（非缺陷）**：SigNoz 官方文档（AI Observability → Model pricing）明确说明：*"SigNoz Cloud includes default prices… In Self-Hosted SigNoz, add a pricing rule for each of your models, or sync prices from OpenRouter."* 完成本地 Organization 初始化后，自托管社区版自动预置了 1 个系统看板（`signoz---ai-o11y-overview` v3）和 3 组 `span_mapper_group`（共 24 条映射规则），而 PostgreSQL `llm_pricing_rule` 表行数为 **`0`**，`GET /api/v1/llm_pricing_rules` 返回 `{"items":[],"total":0}`，Collector 生效配置中 `signozllmpricing.default_pricing.rules: []`，这与官方文档描述一致。官方同时提供了从 OpenRouter 同步价格的脚本途径（本测试未实测 OpenRouter 同步，因规则禁止外网真实 API 调用）；其写接口 `PUT /api/v1/llm_pricing_rules`（成功返回 `HTTP 204`）在源码与说明中也兼供云端 Zeus 同步任务使用。
- **Phase 1 实测现象**：未配价状态下，Phase 1 全部 23 组场景写入 ClickHouse 后，无任何一条 span 带有 `signoz.gen_ai.usage.*.cost` 属性（内置看板成本全部为 `$0`/空）；`/api/v1/llm_pricing_rules/unmapped_models` 返回 4 项未定价模型（`claude-sonnet-4-5/anthropic` 29 spans、`gpt-5/openai` 8 spans、`gemini-2.5-pro/google` 2 spans、`gemini-2.5-pro/gcp.gen_ai` 2 spans——OpenInference 与 OpenLLMetry 下的 `gemini-2.5-pro` 按不同 provider 拆成了 2 条）。
- **后补价格不回溯历史数据（实测）**：通过 `PUT /api/v1/llm_pricing_rules` 录入 3 条标价规则后（返回 `204`），OpAMP 在 **`4.19 s`**（含 3 s Collector 重载等待）内将其热更新至 `ind-signoz-ingester`，新入库 span 立即产生精确成本属性；但实测回查 Phase 1 已入库的 6 条 Anthropic span，`attributes_number['signoz.gen_ai.usage.tokens.cost']` **永久为 `0`**（因为计价发生在摄入端 Collector processor，不回溯历史数据）。

### 发现 3：内置系统看板 `AI Observability Overview` 的 `Prompt cache hit ratio` 公式存在语义错误，按规范上报时缓存命中率被腰斩且上限锁死在 50%【实测 + 源码核对】
- 从 PostgreSQL `dashboard` 表导出官方预置系统看板 `signoz---ai-o11y-overview`（v3，见 `system_ai_dashboard.json`），其 `Prompt cache hit ratio` 面板定义为：
  - Query A：`sum(gen_ai.usage.input_tokens)`
  - Query B：`sum(gen_ai.usage.cache_read.input_tokens)`
  - Formula F1：**`(B/(A+B))*100`**
- **成立前提（实测 + 源码核对）**：在 OTel GenAI 规范、OpenInference（经 `signozspanmapper` 映射）、SigNoz 自己的 `signozllmpricing`（`processor.go` 注释明写 *"Cache tokens are a subset of input (OTel GenAI, OpenInference)"*）以及**同一个看板的 `Total tokens` 面板**（`sum(gen_ai.usage.input_tokens) + sum(gen_ai.usage.output_tokens)`）中，`gen_ai.usage.input_tokens` 均按**已包含 `cache_read`** 处理。在此前提下，分母 `A+B` 把缓存 token 重复计算了两次，导致即使 100% 命中缓存，该面板最高也只能显示 `50%`。
- **实测结果**：通过 SigNoz 真实 Query Builder v5 API (`/api/v5/query_range`) 执行完全一致的查询证实：
  - Anthropic `create/cache_read`（`1900 / 1954`，真实命中率 **`97.236%`**）→ API 返回 **`49.299%`**（OpenLLMetry 与 OpenInference 一致）；
  - OpenAI `chat/cached`（`1920 / 2006`，真实命中率 **`95.713%`**）→ API 返回 **`48.905%`**（OpenLLMetry 与 OpenInference 一致）。
- **补充说明**：【推算】对于按 Anthropic 原始语义、`input_tokens` 不含缓存（exclusive）发数据的来源（如 OpenLIT，见 README #18），`(B/(A+B))*100` 这个公式碰巧是正确的；但对遵循 OTel GenAI / OpenInference 规范的所有主流插桩与 SigNoz 自身其余面板均不自洽。（检索上游公开信息暂未见针对该面板公式的已知 issue，对外报告前建议复核上游 issue 列表。）

### 发现 4：`signozspanmapper` + `signozllmpricing` 使主流单 span 场景计价 1.000× 准确，但 1h 缓存按 5m 价低估（0.676×），且 `cache.mode` 配置无效【实测 + 源码核对】
- **优势（实测）**：OpAMP 自动下发的 `gen_ai.llm` mapper 把 OpenInference 的 `llm.token_count.*`、Anthropic SDK 的规范 `gen_ai.usage.cache_write.input_tokens`、OpenLLMetry 的非规范 `gen_ai.usage.reasoning_tokens` 全部复制到 SigNoz 内部统一键名上（同时保留原 token 键）；配置标价后，OpenInference 全场景（除 1h 缓存）及 OpenLLMetry 的 OpenAI/Gemini 均达到 **1.000× 精确计价**，**不触发 Langfuse #14 的 OpenAI reasoning 重复收费**，且自动剥离客户端伪造的 `signoz.gen_ai.usage.tokens.cost` 并支持日期快照后缀（如 `claude-sonnet-4-5-20250929`）前缀匹配。
- **缺陷（实测）**：
  1. **1 小时缓存写入（#8）按 5 分钟价低估至 0.676×**：定价规则模型 `LLMRulePricing.Cache` 只有单一 `write` 字段，无 TTL 分档，且 `signozllmpricing` 不读取 ClickHouse 中已完整保留的 `anthropic.usage.cache_creation.ephemeral_1h_input_tokens`。`create/cache_write_1h` 下 OpenInference 算成 `$0.008901`（真值 `$0.013176`，**0.676×**），`create/cache_write_mixed` 算成 `$0.008901`（真值 `$0.012276`，**0.725×**）。
- **配置问题与非规范输入边界（源码核对 + 实测）**：
  2. **`cache.mode` 配置项无效（源码确认）；对 OpenLIT 这类不合规范输入仅靠 `cached > input` 启发式，在 `cached <= input` 时会少算（边界情况）**：`signoz-otel-collector` `v0.144.19` 的 `config.go` 会校验 `cache.mode`（`subtract`/`additive`）的取值，但 `processor.go` 从未读取它，`normalize()` 仅靠 `if cacheRead + cacheWrite > input` 判断是否跳过扣减。对 OpenLIT 风格 Anthropic span（`in=41, cr=1900, cw=13`），启发式命中并精确算出 `$0.00258675`（**1.000×**）；但当不合规范的 exclusive 输入恰好满足 `cached <= input` 时（人工探针 `in=2000, cr=100, out=100`），任何按 OTel 规范处理的后端都无法仅凭数值区分，SigNoz 将输入扣减为 `1900`，算出 `$0.007230`（真值 `$0.007530`，**0.960×**），且用户无法通过把 `cache.mode` 改为 `additive` 来纠正。
- **附注（文档行为与非规范输入探针，非缺陷）**：
  - **`input.value` / `output.value` 被 `move` 转移（文档行为）**：官方文档（Telemetry Requirements 页）写明 *"SigNoz removes the source key after it writes the GenAI attribute"*（适用于 `gen_ai.input.messages` / `gen_ai.output.messages`）。实测 ClickHouse 中 OpenInference span 的 `attributes_string` 不再保留 `input.value` / `output.value`（`has_input_value=False`），但完整内容已无损迁移至 `gen_ai.input.messages` / `gen_ai.output.messages`，未丢失数据。
  - **字符串类型 token 探针（人工构造的非规范输入边界）**：若人为将 `gen_ai.usage.input_tokens` 写为 OTLP `stringValue`（如 `"2000"`），`signozllmpricing` 的 `getTokenCount()` 仅接受 Int/Double 而跳过计价，同时 ClickHouse 将其存入 `attributes_string` 而非 `attributes_number`。主流插桩均以整型上报 token，此探针仅记录类型约束边界。

### 发现 5：语义重复与协议级重复 span 均不去重，Anthropic + OpenLLMetry 成本翻倍（2.000× / 2.006×）【实测】
- **语义重复（#1，实测）**：Anthropic SDK 2.15.0 原生 span 与 OpenLLMetry 0.63.1 span 均满足 `gen_ai.request.model EXISTS` 且各自被 `signozllmpricing` 计价。无论独立 trace 还是同一 trace 内的兄弟 span（`TRACECHECK_OUTER_SPAN=1`），ClickHouse `signoz_index_v3`（`ReplicatedMergeTree`）和内置 AI 看板均将两份用量与成本直接相加：`create/cache_write`、`create/cache_read`、`create/thinking` 均为 **2.000×**，`create_stream/cumulative` 叠加 #2（+1 output token）为 **2.006×**，`create/cache_write_1h`（2× 重复叠加 0.676× 低估）为 **1.351×**。
- **协议级重复**：【实测】连续两次 HTTP POST 发送完全相同的 `trace_id + span_id`，ClickHouse `signoz_index_v3` 存入 **`2` 行**，不做去重；【推算】若出口端发生网络重试重发，token 与成本统计同样会被重复累加。

### 发现 6：ClickHouse `signoz_index_v3` 完整保留所有 token 属性且无截断，但 `attributes_number` 的 `Float64` 类型会对超大整数丢失末位精度【实测】
- 全部 23 组最小场景及大载荷、18 MiB 单属性（SHA-256 `21675883...99f4a631`）、26.7 KB UTF-8 中文/Emoji（SHA-256 `74b0bbd6...0c3c18f8c`）中，所有属性键值 **100% 完整落盘，无截断、无乱码**。
- 与 ClickStack 将全部属性字符串化不同，SigNoz 将数值属性单独写入 `attributes_number Map(LowCardinality(String), Float64)`，可直接做数值 `sum()` 与大小比较，避免了字符串字典序陷阱。
- **精度细节（实测）**：因 `Float64` 仅有 53 位有效尾数，超过 $2^{53}$ 的 `int64` 在 `attributes_number` 中会舍入丢精度——实测传入 `9007199254740993` 存入 `attributes_number` 变成 **`9007199254740992`**（同一行的 `attributes` JSON 列仍保留精确 `9007199254740993`）。对常规 token 数无影响，但若业务在数值属性中存 64 位 ID 或纳秒时间戳会触发精度丢失。

### 发现 7：内置 `signoz-otel-collector` 默认上限为 gRPC 4 MiB / HTTP 20 MiB，批量超限整批丢弃、gzip 无效，且服务端日志与默认自监控指标均为 100% 盲区【实测】
- 精确字节探测证实 `signoz-otel-collector v0.144.19` 沿用上游默认接收上限：
  - **OTLP/gRPC**：`4,194,304 B`（4 MiB）接收并入库；`4,194,305 B` 拒绝（无压缩 `grpc: received message larger than max (4194305 vs. 4194304)`，开启 gzip `grpc: received message after decompression larger than max 4194304`）。
  - **OTLP/HTTP**：`20,971,520 B`（20 MiB）返回 `HTTP 200` 并完整入库；`20,971,521 B` 即使 gzip 压缩到 `20,603 B` 仍返回 `HTTP 400`（`http: request body too large`）。
- **单大 span 与批量累积后果（实测）**：
  - `payload/text_8m` 走 gRPC：`SimpleSpanProcessor` 丢失大 span（OpenInference `2/3`、OpenLLMetry `5/6`）且客户端重试阻塞 `7.3–8.0 s`；`BatchSpanProcessor` **整批全丢（`0/3`、`0/6`）**；走 HTTP 则全部完整入库（`3/3`、`6/6`）。
  - 默认 `BatchSpanProcessor` 批量累积：OpenInference `10 × 250 KiB` 走 gRPC（约 `5.14 MB`）无论是否开 gzip 均 **`0/10` 整批丢弃**；OpenLLMetry `10 × 250 KiB`（~2.56 MB）通过（`20/20`），`20 × 250 KiB`（~5.15 MB）**`0/40` 整批丢弃**；OpenInference `45 × 250 KiB`（~23.08 MB）走 HTTP 无论是否开 gzip 均 **`0/45` 整批丢弃**。
- **服务端完全盲区（实测，与上游 [`opentelemetry-collector#13685`](https://github.com/open-telemetry/opentelemetry-collector/issues/13685) 一致）**：上述全部超限被拒请求期间：
  - `docker logs ind-signoz-ingester` 新增相关错误/警告日志 **`0` 行**；
  - 抓取容器内 Prometheus 端点 `http://127.0.0.1:8888/metrics` 证实：`otelcol_receiver_refused_spans{receiver="otlp",transport="grpc"} 0`、`otelcol_receiver_refused_spans{receiver="otlp",transport="http"} 0`、`otelcol_receiver_failed_spans{...} 0`，且默认配置下**未暴露任何 `rpc_server_*` 或 `http_server_*` 状态码指标**。运维团队单看 SigNoz Collector 日志和默认自监控指标，完全无法察觉大载荷或批量累积导致的静默丢数据。

---

## 4. 测试局限（Limits of the test）

1. **未通过浏览器人工操作前端 UI**：遵守 `PROTOCOL.md` 不注册外部账号的原则，通过 SigNoz 官方本地引导环境变量 `SIGNOZ_USER_ROOT_ENABLED=true` 完成本机 Organization 初始化，直接调用后端 HTTP API（`/api/v5/query_range`、`/api/v1/llm_pricing_rules*`）并查询 ClickHouse `signoz_traces.signoz_index_v3`，同时完整导出了内置系统看板 `signoz---ai-o11y-overview` JSON 进行逐项公式复现，未实际截图浏览器前端渲染效果。
2. **未测试 `signozspanmapper` 关闭或自定义映射规则的情况**：全部最小场景均在 OpAMP 默认下发的 3 组 `gen_ai.*` span mapper 启用状态下测得；【推算】若用户手动禁用 `gen_ai.llm` mapper，因 `signozllmpricing` 默认读取 `cache_write: gen_ai.usage.cache_creation.input_tokens`，Anthropic SDK 原生 span 的规范字段 `gen_ai.usage.cache_write.input_tokens` 与 OpenInference 的 `llm.token_count.*` 将无法被计价（未实测）。
3. **未测试修改 Collector 默认接收上限后的 ClickHouse 写入极限**：单条 20 MiB HTTP 请求体与 18 MiB 单属性在本地低并发下于 `timeout: 45s` 内顺利写入 ClickHouse，但高并发大吞吐下的 `clickhousetraces` 超时、内存占用或 `max_query_size` 边界未实测；调大 `max_recv_msg_size_mib` / `max_request_body_size` 后的放行效果亦未实测（【推算】同上游 OTel Collector，调大即可突破接收端上限）。
4. **未实测 SigNoz Cloud 与 OpenRouter 同步脚本**：仅实测了开源自托管 `signoz/signoz:latest` (`v0.152.0`)，自托管默认 `llm_pricing_rule = 0` 与官方文档描述一致；SigNoz Cloud 托管版内置默认价格表的覆盖范围及自托管 OpenRouter 同步脚本的实际表现未验证（遵守 `PROTOCOL.md` 不注册外部账号、不调用真实外部 API）。
5. **跳过 OpenLIT**：按 `PROTOCOL.md` 跳过需 `--override` 的 OpenLIT 环境，仅通过手工构造 OpenLIT 风格 exclusive span 验证了 `signozllmpricing` 的 `normalize()` 边界行为。
6. **未测试 LangChain / LangGraph 多层框架场景**：仅覆盖 `PROTOCOL.md` 最小场景集及 `OUTER_SPAN=1` 同 trace 兄弟 span 对照（【推算】因 ClickHouse `ReplicatedMergeTree` 与内置看板均按 `gen_ai.request.model EXISTS` 逐 span 求和且不去重，LangChain/LangGraph 下的双 span 同样会 2× 重复计数）。

---

## 5. 修订记录（2026-12-01，按 `REVIEW-wave3.md` 第 1 节审核意见）

1. **修复计价脚本并重跑完整 Phase 1 + Phase 2**：
   - 将 `industry/signoz/test_scenarios.py` 中 `install_pricing_rules()` 的接口方法由错误的 `POST` 修正为 `PUT /api/v1/llm_pricing_rules`，补充状态码校验（`200`/`204`），并将规则字段 `"model"` 修正为 SigNoz API 对应的 `"modelName"`；清理了一处无用死代码，并增加 `os.chdir(REPO_ROOT)` 确保任意工作目录均可直接运行。
   - 将 `deploy/compose.yaml`、`test_scenarios.py`、`test_limits.py` 的宿主机端口统一切换至分配段 `45500-45699`（`45580`/`45517`/`45518`/`45623`/`45633` 与 Mock `45691-45694`）。
   - 在全新干净的 SigNoz 实例上完整重跑 `test_scenarios.py`（镜像 digest 与初测逐字节一致）：`phase1_unmapped_models` 实测捕获全部 4 项未定价模型（`claude-sonnet-4-5/anthropic` 29、`gpt-5/openai` 8、`gemini-2.5-pro/google` 2、`gemini-2.5-pro/gcp.gen_ai` 2）；`PUT /api/v1/llm_pricing_rules` 返回 `204` 并于 `4.19 s` 内热同步到 Collector；Phase 1 旧 span 回溯检查仍为 `0`；Phase 2 全部 23 组场景数据与原报告逐项一致并已覆盖保存至 `raw_scenarios.json`，证据链完整闭环。测试结束后已删除全部 `ind-signoz-*` 容器、卷、网络及拉取的 5 个镜像。
2. **调整报告定性与措辞**：
   - **发现 1**：标题补充“在完成首次引导之前”，正文补全正常使用流程（先在 UI 建本地管理员账号，无需外部注册），聚焦“健康检查全绿但未引导前直接断连丢数据”的实际风险。
   - **发现 2**：由“缺陷”改为“自托管社区版按文档默认没有价格表（Cloud 有），必须手动录入或用 OpenRouter 同步脚本；后补的价格不回溯”，补上官方文档依据、OpenRouter 同步途径（注明未实测）及 `PUT` 接口兼供 Zeus 云端同步的说明；同步将正文中 `POST /api/v1/llm_pricing_rules` 更正为 `PUT`，表 2.1 Phase 1 列去掉 `❌` 标记。
   - **发现 3**：写清公式错误成立的前提（SigNoz 自身 mapper、计价器与同看板 `Total tokens` 均按 `input_tokens` 已含缓存处理），并补充说明对按 Anthropic 原始 exclusive 语义上报的来源（如 OpenLIT，README #18）该公式碰巧是对的（标为【推算】），注明对外发布前建议复核上游 issue。
   - **发现 4**：将原 4.3 改写为“`cache.mode` 配置项无效（源码确认）；对 OpenLIT 这类不合规范输入仅靠 `cached > input` 启发式，在 `cached <= input` 时少算（边界情况）”；将原 4.2（`input.value` 被 `move`，属官方文档写明行为且内容无损）和 4.4（人工构造的字符串类型 token 探针）从缺陷中移出，降为附注，并同步调整表 2.2C 标记。
   - **发现 5**：对协议级重复中的“网络重试导致重复累加”明确标注 **【推算】**，与【实测】的“同 span POST 两次存 2 行”区分。
   - **发现 7**：补充引用上游已知 issue [`open-telemetry/opentelemetry-collector#13685`](https://github.com/open-telemetry/opentelemetry-collector/issues/13685)。
