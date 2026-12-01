# 第一轮行业测试审核（wave 1）：mlflow / jaeger / tempo / alloy / instrumentors

审核日期：2026-12-01。审核方式：只读通读 `PROTOCOL.md`、根目录 `README.md`、5 个目录的 `RESULT.md`、脚本和原始数据；对照已安装包的源码；每个服务至少复跑 1 个关键场景。

复跑环境：容器名 `rev-<服务>-1`，宿主机端口 43001–43460，mock 在 43001/43002/43003。复跑用的是各目录里**现成的、参数全部走命令行的 worker**（`industry/mlflow/test_otlp_payload.py --worker`、`industry/mlflow/test_autolog.py --worker`、`industry/instrumentors/worker.py`），外加 `/tmp/rev-wave1/` 下几个临时驱动脚本，没有改动仓库里任何已有文件。镜像与原报告一致：`jaegertracing/jaeger:2.23.0`、`grafana/tempo:3.1.1`、`grafana/alloy:v1.22.0`（digest 均与 RESULT 记录的相同），`mlflow==3.18.0`，`logfire==6.1.0`，`traceloop-sdk==0.63.1`，`anthropic==2.15.0`，`google-genai==3.6.1`。复跑结束后已 `docker rm -f -v` 容器、`docker rmi` 这 3 个镜像，后台进程已全部停止。

---

## 1. MLflow（3.18.0）

**VERDICT: FIX**

### 复跑（实测）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| `mlflow.anthropic.autolog()` 12 个场景 | 非流式全对，含 1h（$0.013176）、mixed（$0.012276）；5 个 `create(stream=True)` 有 span 但无 usage、无成本；`messages.stream()` 0 trace | 完全相同（`create_stream/*` 和 `async_create_stream` 的 `tokenUsage=None`、`cost=None`；`stream_helper` 0 trace；1h 拆分 `cache_creation_input_tokens_above_1hr=1900/1500`） | ✅ |
| `mlflow.gemini.autolog()` 6 个场景 | 非流式每次调用 2 个父子 span，trace 级 1.00×；3 个流式场景 0 trace | 完全相同 | ✅ |
| OTLP/HTTP 批量 **45 × 250 KiB**（OpenInference，BatchSpanProcessor，属性合计 23,080,365 B） | 原报告没测这个规模 | **45/45 入库**，无报错；SQLite 单 span `content` 771,515 B，客户端 span 属性 512,897 B | 补测 |

### 问题与修改建议

1. **"40 × 250 KiB 已超过 20 MiB" 是错的（事实错误）。** 40 × 250 KiB 的属性合计是 20,515,880 B，而 20 MiB = 20,971,520 B，**没有超过**。所以原报告的证据推不出"MLflow 没有 20 MiB 上限"。我用 45 × 250 KiB（23.08 MB）补测，45/45 入库，结论本身成立。
   → 改成："45 × 250 KiB（约 23.1 MB，大于 20 MiB）经 OTLP/HTTP 全部入库（审核复跑实测）"，删掉 40 × 250 KiB 那一行里"超过 OTel Collector 默认 20 MiB 上限"这句话。
2. **"3× 存储放大"把 OpenInference 自己存两份的问题算到了 MLflow 头上。** OpenInference 发出来的 span 本来就是 prompt 的 2 倍（README 大载荷一节）。MLflow 自己的放大是"收到多少，再多存一份输入"：OpenInference 场景下是收到量的 **1.5×**（复跑：771,515 / 512,897 = 1.50），OpenLLMetry 场景下是 2.0×。
   → 改成："MLflow 会把输入另存一份到 `mlflow.spanInputs`，存储量是收到量的 1.5×（OpenInference）到 2×（OpenLLMetry）；相对原始 prompt，OpenInference + MLflow 一共是 3×。"
3. **发现 2 对 Gemini 父子双 span 的定性过重。** 源码 `mlflow/gemini/__init__.py` 写明是故意 patch `generate_content` 和 `_generate_content` 两个方法（SDK 会在前者里面循环调用后者，用于自动函数调用）；`_aggregate_from_nodes` 的 docstring 也写明会"skipping nodes whose ancestors already have the data"。trace 级 1.00× 是**设计行为，不是碰巧**。"导出到 Phoenix/Langfuse 会变成 2×"这一步前提是用户把 MLflow 产生的 span 再转发出去，这种用法少见，而且没有实测。
   → 标题改成"`mlflow.gemini.autolog()` 不记录任何流式调用（0 trace）"；双 span 降为"⚠️ 注意事项：MLflow 内部按 trace 去重，结果正确；只有按 span 自行求和的下游才会 2×（推断）"。
4. **Anthropic 流式不记录是官方声明过的限制。** `mlflow.anthropic.autolog()` 的 docstring 写着 "Streaming is not recorded."。原报告在"机制"里提到了，但标题和影响写的是"静默归零"。
   → 标题保留，补一句"这是 docstring 已声明的限制，运行时没有任何警告，span 上也看不出 usage 缺失"。Gemini 的流式缺失 docstring 里**没有**声明，这一条才是真正没披露的。
5. **gRPC 的证据只说明端口不对。** 那条报错是 gRPC 客户端连到 HTTP/1.1 端口得到的，只能说明 41100 不是 gRPC 端口。结论"MLflow 不提供 OTLP/gRPC 接收端"本身成立：`mlflow/server` 里只有 FastAPI 的 `/v1/traces`（`otel_api.py`），没有 gRPC 服务。
   → 证据改成引用源码；补一句对用户的含义："Collector/Alloy 转发到 MLflow 必须用 `otlphttp` exporter"。
6. **重要遗漏：装了 litellm 时的计价路径没测。** 源码 `calculate_cost_by_model_and_token_usage` 只要能 `import litellm` 就走 litellm，而且注释写明 litellm 的接口不接受 `cache_creation_input_tokens_above_1hr`。`pip install mlflow[genai]` 等常见装法很可能带上 litellm，这时 autolog 的"1h 计价全对"可能不成立。原报告在"局限"里标了推断，但这正是对外结论的前提。
   → 对外说"autolog 1h 计价正确"时必须加限定"在未安装 litellm 时"；建议下一轮补测装 litellm 的情况。
7. 其余数字已核对无误：0.676×、0.725×、1.351×、1.450×、2.006× 都能由表中的成本算出来；OTLP 翻译层 `_get_token_usage()` 确实没有读 1h 字段（源码已核对）。

### 和 README 的关系

- 与 README 不矛盾，并补充了几点：
  - 父子 span 在 trace 级去重，这一点比 README #20 里 Phoenix/Langfuse 的 2.00× 要好；
  - 兄弟 span 和独立 trace 不去重，与 README #1 一致；
  - OTLP 路径不读 SDK 私有的 1h 字段，和 README #8 里的 Phoenix 一样；
  - 不会像 #14 那样把 reasoning 收两次钱。
- "全局 OTel TracerProvider + `mlflow.anthropic.autolog()` → 2×"是 #1 的新变体，值得写进 README。

---

## 2. Jaeger（v2.23.0，all-in-one 内存存储，默认配置）

**VERDICT: PASS**

### 复跑（实测）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| OpenInference 10 × 250 KiB，gRPC，Batch | 0/10，`5138427 vs. 4194304` | **0/10**，`grpc: received message larger than max (5138436 vs. 4194304)`，关闭耗时 7.9 s | ✅ |
| OpenInference 45 × 250 KiB，HTTP，Batch | 0/45，`400 Bad Request` | **0/45**，`Failed to export spans batch code: 400, reason: Bad Request`，不重试（0.058 s） | ✅ |
| 对照：OpenLLMetry 10 × 250 KiB，gRPC | 20/20 | **20/20** | ✅ |
| 服务端日志 | 0 行 | 上面 3 次运行期间 Jaeger **新增 0 行日志** | ✅ |
| `GET /api/services`、`/api/traces?service=` | 404 | 两个都是 404 | ✅ |

### 问题与修改建议（都不影响结论）

1. **自监控指标没查。** Alloy 那份发现超限请求不计入 `otelcol_receiver_refused_spans_total`，Jaeger 内置的是同一个 `otlpreceiver`，大概率一样（推断）。建议补一句"Jaeger 自身 `/metrics` 未检查"，或者下一轮顺手测一下。
2. "协议级重复去重"那一条和 LLM 成本关系不大，可以挪到附录，免得冲淡主结论。
3. 发现 2 写"证实了 README #21 的推测"是对的，同时也补上了 README #22 的"未测：OTLP/HTTP 20 MiB 下的累积"。建议回写 README 时两处都更新。真实流量能不能在一个 5 秒窗口里攒出 20 MiB，依然没测，原报告"局限 6"已经说明。

### 和 README 的关系

不矛盾。gRPC 4 MiB / HTTP 20 MiB、Batch 时整批丢、gzip 无效、服务端 0 日志，这些和 README #10/#21/#22 一致，字节数也一致（5,138,4xx）。

---

## 3. Tempo（3.1.1，单体模式 + 本地存储）

**VERDICT: FIX**（结论正确，措辞需要修）

### 复跑（实测）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| `/status/config` 默认值 | `max_attribute_bytes: 2048`，`max_bytes_per_trace: 5000000` | 相同 | ✅ |
| 8.7 KB 的 JSON 消息属性（OTLP/HTTP） | 截到 2048 B，JSON 失效 | 读回 2048 B，`json.loads` 失败；warn 日志 `msg="attributes truncated" ... max_size_bytes=2048 ... example_orig_size=8770`；`tempo_distributor_attributes_truncated_total{scope="span"} 4` | ✅ |
| `"中"*1000` / `"a"+"中"*1000` / `"a"+"😀"*600` | 分别出现 2 / 1 / 3 个 U+FFFD | 分别出现 **2 / 1 / 3 个** U+FFFD（读回 2052 / 2050 / 2054 B） | ✅ |
| 3000 × 2000 B 属性（6.1 MB）的 trace | 客户端 HTTP 200，随后被丢 | 客户端 **HTTP 200 `{"partialSuccess":{}}`**；日志 `TRACE_TOO_LARGE max=5000000 traceSz=6048107`；`tempo_discarded_spans_total{reason="trace_too_large"} 1` | ✅ |
| OpenInference 10 × 250 KiB，gRPC，Batch | 0/10 | 客户端报 `RESOURCE_EXHAUSTED (5138442 vs. 4194304)`；Tempo 新增日志里没有和这次拒绝相关的行 | ✅ |

### 问题与修改建议

1. **"默认 2048 过小、静默截断"写得过重。** 2048 是 Tempo 文档里写明的默认值（配置手册 `max_attribute_bytes: 2048`；排障文档"Troubleshoot out-of-memory errors"建议用它防止 querier OOM），而且有 warn 日志和 `tempo_distributor_attributes_truncated_total` 指标。准确的说法是"**对发送方静默**（OTLP 返回成功），服务端有限频日志和指标"。
   → 标题改成"Tempo 默认把每个属性截到 2048 字节（文档化默认值，用于控制内存），LLM 的 prompt/消息内容几乎必然被截断"；把"过小"换成"对 LLM 内容来说偏小"，并说明这是一个取舍。
2. **"常规 LLM 调用全部触发"是推断。** 17/17 场景被截断，是因为 mock 用了 8.7 KB 的系统提示词。2048 B 约等于 500 个英文 token，实际大多数调用都会超过，这个推断合理，但要标"推断"。
3. **读回超大 trace 时的返回值写错了接口。** 复跑时 `/api/v2/traces/{id}` 返回的是 **HTTP 200 + `{"trace":{},"metrics":{}}`**，不是 404。原报告的 404 应该来自 `/api/traces/{id}`。
   → 写明是哪个接口。顺便指出：v2 接口返回的空 trace 和 #8467 的症状 `{"trace":{}}` 长得一样，排查时容易混淆。
4. **"服务端 0 行日志"要加限定。** Tempo 3.1.1 单体默认配置下，后台会周期性地打 `level=error ... "error calling scheduler" ... no jobs found` 这类和摄取无关的噪音。准确说法是"被拒的请求不产生任何相关日志"。
5. **#8467 的定位可以写得更有价值。** 该 issue 原文认为截断只影响 Kafka 写入路径（2.x 的 gRPC→ingester 路径不经过这段代码）。原报告实测 3.x **单体模式**（`pushLocal`）同样会截断，并把非法 UTF-8 写进 parquet。这是对 issue 的补充，建议明确写出来；同时保留"单体模式下 Tempo 自己的查询仍能返回（带 U+FFFD），没有复现整条 trace 不可查"的说明。
6. 遗漏：没测调大 `max_attribute_bytes`（如 64 KiB 或设为 0）之后的效果，也没测 Grafana UI 怎么显示截坏的内容。这两项已列在"局限"里；前者是唯一可行的修法，建议下一轮补测。

### 和 README 的关系

不矛盾，而且是重要补充：README #23 说的是**SDK 侧**截断会截坏 JSON；Tempo 说明即使用户什么都没设置，**后端**也会在 2 KiB 处截断，中文还会截在字符中间。receiver 上限部分和 #21/#22 一致。

---

## 4. Grafana Alloy（v1.22.0）

**VERDICT: PASS**

### 复跑（实测，用 GA 配置 `alloy-default-ga.alloy`，sink 改指向 43460）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| OpenInference 10 × 250 KiB，gRPC，Batch | 0/10，`5138431 vs. 4194304` | sink 收到 **0**，`(5138442 vs. 4194304)` | ✅ |
| OpenInference 45 × 250 KiB，HTTP，Batch | 0/45 | sink 收到 **0**，`400 Bad Request` | ✅ |
| 对照：OpenLLMetry 10 × 250 KiB，gRPC | 20/20 | sink 收到 **20** | ✅ |
| Alloy 日志 | 0 行 | 新增 **0 行** | ✅ |
| 指标 | `refused_spans`=0；`rpc_server_call_duration...RESOURCE_EXHAUSTED` 4；HTTP 400 为 1 | `otelcol_receiver_refused_spans_total{transport="grpc"} 0`，`failed` 0，`accepted` 20；`rpc_server_call_duration_seconds_count{...rpc_response_status_code="RESOURCE_EXHAUSTED"} 4`；`http_server_request_duration_seconds_count{...http_response_status_code="400"} 1` | ✅ |

### 问题与修改建议（都不影响结论）

1. **发现 3（拒收不进 `otelcol_receiver_refused_spans_total`）是这一轮最有价值的新信息。** 它正好回答了 README #22 的"Collector 内部指标是否会计数没有测"。Alloy、Jaeger、Tempo 用的都是上游同一个 `otlpreceiver`，所以 otelcol-contrib 很可能也一样，但这是**推断**，要在 otelcol-contrib 上跑一遍才能写进 README 的 #22。建议原报告加一句跨产品的推断说明，并标"推断"。
2. 局限 2 写"HTTP + gzip 未测"。Jaeger 那份已经用同一个 receiver 实测过（按解压后的大小检查，gzip 无效），可以直接引用。
3. 发现 6（debug exporter 需要 experimental）是工程备注，不是发现，可以挪到"运行方式"一节。

### 和 README 的关系

不矛盾，复现了 #21/#22，并补上 HTTP 20 MiB 下批量累积的实测和指标盲区。

---

## 5. 插桩层：Pydantic Logfire 6.1.0 与 Traceloop SDK 0.63.1

**VERDICT: FIX**

### 复跑（实测，`industry/instrumentors/worker.py`，mock 在 43001/43003）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| Logfire 默认，`create/cache_read` | 2 个 span，父子关系 | 2 个：`Message with ...`（logfire.anthropic，根）是 `anthropic.messages.create`（com.anthropic.sdk.python）的父 span，两个都带 usage | ✅ |
| Logfire 默认，`create/cache_write`、`thinking` | Logfire span 写 `cache_creation.input_tokens`，没有 `cache_write`、没有 reasoning | 相同；reasoning 只出现在 `gen_ai.usage.raw` 里（`"thinking_tokens":650`） | ✅ |
| Logfire 默认，`create_stream/cumulative` | 3 个 span，其中 2 个带 usage，输出 123 | 3 个 span，其中 2 个带 usage，输出 123；`streaming response` 是独立根 span | ✅ |
| Logfire `suppress_other_instrumentation=True` | 非流式 1 个 span，流式 2 个（1 个带 usage） | 相同 | ✅ |
| Logfire Gemini，google-genai 3.6.1 | 0 span，并有一行警告 | **0 span**，警告原文一致（`... "google-genai>=1.32.0,<3" ... nothing can be instrumented.`） | ✅ |
| Traceloop.init() 默认，Anthropic | 2 个独立根 span；流式输出 124 | 2 个根 span（都没有 parent）；`create_stream/cumulative` 的 OpenLLMetry span 输出 **124** | ✅ |

### 问题与修改建议

1. **"`gen_ai.headers` 是 Traceloop.init() 和单装插桩的差异"——归因错了。** 源码 `opentelemetry/instrumentation/openai/shared/__init__.py`（`opentelemetry-instrumentation-openai` 0.63.1）第 169–171 行：只要有 `extra_headers` 或 `headers`，就无条件写 `gen_ai.headers`。**单装 OpenLLMetry 的 OpenAI 插桩也会这样**，不是 Traceloop.init() 特有的。原报告的单装对比只做了 Anthropic，没做 OpenAI，所以"4 处实际差异（均为实测）"里的第 4 条不成立。
   → 从"差异"里移出去，改成一条独立发现："OpenLLMetry 的 OpenAI 插桩把 `extra_headers` 原样写进 `gen_ai.headers`（源码确认 + Traceloop.init 下实测）"。泄露风险保留"推断"标注。另外**建议补测**：设置 `TRACELOOP_TRACE_CONTENT=false` 后这个属性还在不在。如果还在，README 的"综合建议：关闭内容记录"对自定义鉴权头就不够用了。
2. **"能顺带修复线程池上下文丢失"没有标注。** 它和 langchain 的推断写在同一个"推断"句子里，但后半句读起来像实测。
   → 单独标"推断（未测）"，或者用 `check_context.py` 的线程池场景跑一次。
3. **严格解析器的倍数容易让人低估真实后端里的影响。** 表里 Logfire 默认和 Traceloop 默认的 `create/cache_write` 是 1.840×，这是"只认规范字段"的假想消费方的结果。按 README #1/#20，在 Phoenix/Langfuse 里会是 **2.00×**（它们认 `cache_creation`，而且不对父子或兄弟去重）；在 MLflow 里，Logfire 的**父子**重复会在 trace 级被去重成 1.00×，Traceloop 的**兄弟/双根**重复则仍是 2.00×。
   → 在 2.1 表的表头或脚注里说明"strict 倍数不等于后端倍数"，并加一句跨服务对比。这一点对 Logfire 用户很重要："重复会不会被算进去"取决于后端。
4. **Logfire Gemini 0 span 不是新问题。** 它底层就是 OTel contrib 的 `opentelemetry-instrumentation-google-genai==1.3b0`，和 README #15 同一个原因。
   → 写明"README #15 传导到 Logfire"，对外不要当成 Logfire 自己的新发现。
5. 版本、计价与数字已核对无误：价格改用了 Sonnet 4.5 的 3/15，报告说明了倍数和协议给的价格一致；1.243×、0.567×、1.334×、0.609× 都能由表中成本算出来。
6. 主要局限：没有接 Logfire Cloud。对 Logfire 用户来说，最终的消费方就是 Logfire 自己的后端，它会不会解析 `gen_ai.usage.raw`、会不会去重，决定了上面几条发现对实际用户有多大影响。原报告已经标明，对外表述时也要带上这个限定。

### 和 README 的关系

不矛盾。Traceloop.init() 完整复现了 #1、#2、#3、#4、#8、#9、#14；Logfire 的 `cache_creation` 和 #3 是同一类问题；Gemini 部分与 #15 是同一个原因。

---

## 6. 总表

| 服务 | VERDICT | 复跑的关键场景 | 复跑结果 | 必须修改的地方 |
|---|---|---|---|---|
| MLflow 3.18.0 | **FIX** | anthropic/gemini autolog 全部 18 个场景；OTLP/HTTP 45 × 250 KiB | 与原报告完全一致；45/45 入库（补测） | 40 × 250 KiB 并没有超过 20 MiB（事实错误）；存储放大归因；Gemini 双 span 定性过重；litellm 计价路径没测，结论要加限定 |
| Jaeger 2.23.0 | **PASS** | gRPC 10 × 250 KiB、HTTP 45 × 250 KiB、OpenLLMetry 对照、legacy API | 0/10、0/45、20/20、0 行日志、404，全部一致 | 无（建议补查 `/metrics`） |
| Tempo 3.1.1 | **FIX** | 2048 截断、中文/emoji 截断、5 MB trace、gRPC 批量 | 全部一致 | "过小/静默"措辞；"全部触发"要标推断；v2 接口返回 200 空 trace 而不是 404；日志噪音要加限定 |
| Alloy 1.22.0 | **PASS** | gRPC 10 × 250 KiB、HTTP 45 × 250 KiB、对照、指标 | 0、0、20、0 行日志；`refused_spans`=0；`RESOURCE_EXHAUSTED` 4，全部一致 | 无（建议给指标盲区加跨产品推断说明） |
| Logfire 6.1.0 / Traceloop 0.63.1 | **FIX** | Logfire 默认 / suppress / Gemini 3.6.1；Traceloop 默认 Anthropic | 全部一致 | `gen_ai.headers` 归因错误；threading 修复没有标注；strict 倍数不等于后端倍数；Gemini 要注明是 #15 传导 |

这一轮没有 REDO：5 份报告复跑的关键数字全部一致，问题都集中在措辞、归因和少数证据不足的地方。

## 7. 每个服务对外可以说的一句话结论

- **MLflow 3.18**：MLflow 内置价格表开箱就能算对 Claude、GPT-5、Gemini 的缓存与 reasoning 成本，trace 级汇总会去掉父子重复；但走 OTLP 时它不读 1 小时缓存的时长（这部分少算约 32%），也不去重 Anthropic SDK 自带 span 与 OpenLLMetry 的重复（成本 2×），而它自带的 `mlflow.anthropic.autolog()` 不记录流式调用的用量，`mlflow.gemini.autolog()` 根本不记录流式调用。
- **Jaeger 2.23**：Jaeger 默认配置会原样、不截断地保存所有 token 属性和大 prompt，但沿用 OTel Collector 的接收上限（gRPC 4 MiB、HTTP 20 MiB）：一批超限就整批丢弃，gzip 没用，Jaeger 自己的日志里一行都没有。
- **Tempo 3.1.1**：Tempo 默认把每个属性截到 2048 字节（这是文档写明的默认值），所以 LLM 的 prompt 和消息内容几乎都会被截断、JSON 解析失败，中文和 emoji 会被截在字符中间变成乱码；token 数不受影响，但超过 5 MB 的 trace 会在返回 HTTP 200 之后被丢掉。
- **Grafana Alloy 1.22**：Alloy 的默认接收上限和 OTel Collector 相同（gRPC 4 MiB、HTTP 20 MiB），一批超限会整批丢失，而且日志和 `otelcol_receiver_refused_spans_total` 都看不出来，只有 gRPC/HTTP 服务端请求时长指标里的状态码能看到。
- **Logfire 6.1 / Traceloop SDK 0.63.1**：Logfire 默认会和 Anthropic SDK 自带的 span 各记一份用量（父子两份），设 `suppress_other_instrumentation=True` 可以去掉；它的规范字段缺缓存写入和 reasoning，Gemini 插桩在 google-genai 3.x 上一个 span 都不产生；`Traceloop.init()` 的 token 和重复计数行为和单装 OpenLLMetry 完全一样，README 里已知的 OpenLLMetry 问题全部复现。
