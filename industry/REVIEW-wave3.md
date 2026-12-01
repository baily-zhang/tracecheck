# 第三轮行业测试审核（wave 3）：signoz / opik / laminar / langfuse-gateway

审核日期：2026-12-01。审核方式：
- 只读通读 `PROTOCOL.md`、根目录 `README.md`、4 个目录的 `RESULT.md`、脚本和原始 JSON；
- 逐行把 RESULT 表格里的数字和原始 JSON 对过一遍；
- 对照上游源码核对 RESULT 里的"源码确认"：signoz-otel-collector `v0.144.19`、SigNoz `main`、comet-ml/opik `2.3.9`、lmnr-ai/lmnr `v0.3.5`，以及本机 uv 缓存里的 `lmnr==0.9.4` 和 `anthropic==2.15.0`；
- 除 langfuse-gateway 外，每个服务都复跑了关键场景。

**复跑环境**
- 容器名 `rev-<服务>-*`，宿主机端口只用 43500–43999，全部绑定 127.0.0.1。
- 所有脚本和 compose 都是复制到 `/tmp/rev-wave3/<服务>/` 后改的副本。改动只有四类：端口、容器名、仓库根路径、输出路径，另外按下文说明裁剪了场景子集。仓库里的已有文件一个都没改（按 mtime 核对过）。
- 复跑原始输出在 `/tmp/rev-wave3/<服务>/out/`。
- 镜像 digest 和原报告逐个核对，**全部一致**：
  - signoz：`signoz/signoz:latest` `27ed50b3…`，`signoz-otel-collector:latest` `0d1fbafa…`，`clickhouse-server/keeper:25.12.5`，`postgres:16` `ce811508…`
  - opik：`opik-backend:2.3.9` `f55d23e5…`，`opik-frontend:2.3.9` `222e7ca2…`
  - laminar：`app-server:latest` `d2457055…`，`frontend:latest` `a8b845c3…`，`clickhouse-server:26.5` `84d05b9c…`，`quickwit:v0.9.1` `3e0f079e…`
- **清理**：复跑结束后已删除全部 `rev-*` 容器、卷、网络，以及我拉的镜像（signoz 5 个、opik 8 个、laminar 5 个）。现在的容器、卷、镜像清单与开始前**逐行一致**：只剩原有的 `lgtm` 容器、6 个原有卷、9 个原有镜像。

**没复跑的部分**
- **langfuse-gateway 没有复跑**。原目录缺 `.env`，复跑要先用 openssl 在 /tmp 下本地生成一份（SALT、ES256 JWT 私钥、本地测试账号密码等）。这一步在本次会话里被拒绝了，所以只做了静态审核和原始数据核对（见第 4 节）。
- 凭证文件 `~/.tracecheck-secrets/` 全程没有读取。

---

## 1. SigNoz（v0.152.0 / signoz-otel-collector v0.144.19）

**VERDICT: FIX**（复跑数字全部一致，但计价脚本有 bug，几处"缺陷"需要改成"文档行为"或"非规范输入的边界"）

### 复跑（实测）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| 零参数启动（去掉 `SIGNOZ_USER_ROOT_*`）后 POST `:4318/v1/traces` | `curl: (52) Empty reply` | `curl: (52) Empty reply from server`，两个健康检查都是绿的；`/var/tmp/collector-config.yaml` 的 traces/logs/metrics 全是 `receivers: [nop] → exporters: [nop]`；server 日志里 `cannot create agent without orgId` 出现 2 次 | ✅ |
| 加 root 引导后 | 端口开始监听 | 同一请求 HTTP 200 | ✅ |
| 默认定价规则 | 0 条 | Postgres `llm_pricing_rule` 0 行，`GET /api/v1/llm_pricing_rules` 返回 `total: 0`；server 日志里没有任何 pricing / zeus / openrouter 相关行 | ✅ |
| Phase 1：cache_read（OLLM/OI）、1h（OI）、OpenAI cached（OI） | 无 cost 属性 | 4 组都是 `cost=None`；`unmapped_models` 返回 `claude-sonnet-4-5`（4 span）和 `gpt-5`（2 span） | ✅ |
| Phase 2：Anthropic `create/cache_read` × OpenLLMetry | $0.005174（2.000×），命中率 49.299% | $0.005174（2.000×），API 成本 0.00517，49.299% | ✅ |
| 同上 × OpenInference | $0.002587（1.000×），49.299% | 相同 | ✅ |
| `create/cache_write_1h` × OpenInference | $0.008901（0.676×） | 相同 | ✅ |
| OpenAI `chat/cached` × OpenInference | $0.003348（1.000×），48.905% | 相同 | ✅ |
| 补价之后，Phase 1 的旧 span | cost 永久为 0 | 2 个 span 都是 0 | ✅ |
| `payload/text_8m` × OI × gRPC × Batch | 0/3，`RESOURCE_EXHAUSTED` | 0/3，相同报错，8.16 s | ✅ |
| `10×250 KiB` × OI × gRPC | 0/10，Collector 日志 0 行 | 0/10，5,128,964 B，日志 0 行；`metrics_delta` 为空（refused/failed 都没有增加） | ✅ |
| 精确边界 | gRPC 4,194,304 / +1；HTTP 20,971,520 / +1（含 gzip） | 完全相同，报错原文相同 | ✅ |
| 同 `trace_id+span_id` POST 两次 | 存 2 行 | 2 行 | ✅ |
| `signozllmpricing` 边界探针 4 个 | 见原表 2.2C | exclusive 且 cached ≤ input 时 $0.00723；字符串 token 不计价；伪造 cost 被剥离；带日期后缀的模型名能匹配 | ✅ |

源码核对：
- 看板公式：`system_ai_dashboard.json` 里 `Prompt cache hit ratio` 面板，A = `sum(gen_ai.usage.input_tokens)`，B = `sum(gen_ai.usage.cache_read.input_tokens)`，F1 = `(B/(A+B))*100`。
- 同一个看板的 `Total tokens` 是 `sum(input)+sum(output)`，说明它自己也把 input 当作已经包含缓存。
- `processor.go`（v0.144.19）的 `normalize()` 只看 `cacheRead+cacheWrite > input`。`config.go` 会校验 `cache.mode` 的取值，但 processor 里从来不读它（已核对）。

### 问题与修改建议

1. **`test_scenarios.py` 的 `install_pricing_rules()` 用的是 `POST`，脚本原样跑不通。**
   - SigNoz 的写接口是 `PUT /api/v1/llm_pricing_rules`（`pkg/apiserver/signozapiserver/llmpricingrule.go`，成功返回 204）。
   - `POST` 会落到前端 SPA 的回退页，返回 200 加 HTML，脚本随即报 `JSONDecodeError`（复跑实测）。
   - 原始 `raw_scenarios.json` 里写的是 `"create_resp": {"skipped": "already installed"}`，说明当时的规则是在没有记录的步骤里装上的。
   - → 改成 `PUT`（我在副本里改成 PUT 后复跑通过，204，3.1 s 同步到 Collector），并在 RESULT 里注明。
2. **`raw_scenarios.json` 支撑不了正文里"unmapped_models 返回 4 项"这句话。** 文件里 phase1 和 phase2 的 `unmapped_models` 都是 `items: []`，看起来是一次 `--phase2-only` 重跑的产物。复跑时 phase1 确实返回了未定价模型（我跑的子集是 2 项），所以结论本身成立。→ 重新导出能支撑正文的原始数据，或者把"4 项"改成引用实际的原始输出。
3. **发现 2（默认 0 条定价规则）是 SigNoz 文档写明的行为，不是缺陷。**
   - 官方文档（AI Observability → Model pricing）："SigNoz Cloud includes default prices… In Self-Hosted SigNoz, add a pricing rule for each of your models, or sync prices from OpenRouter."
   - PUT 接口的说明里也写了，这个接口同时供 Zeus（云端）同步任务使用。
   - → 标题改为"自托管社区版按文档默认没有价格表（Cloud 有），必须手动录入或用 OpenRouter 同步脚本；后补的价格不回溯"，并补上 OpenRouter 同步这条路（没测）。"不回溯"那一半是实测，保留。
4. **发现 3（缓存命中率公式）成立，是本轮最有价值的新发现**，但要写清它成立的前提：
   - SigNoz 自己的 mapper 和计价器都按"input 已包含缓存"处理，同一看板的 `Total tokens` 也是这样算的。
   - 所以分母 A+B 把缓存算了两次，命中率最高只能到 50%。
   - → 建议先查上游有没有 issue 再对外说。另外加一句：对按 Anthropic 原始语义、input 不含缓存发数据的来源（OpenLIT，README #18），这个公式碰巧是对的。
5. **发现 4.3 的措辞要改。** 实际问题是"`cache.mode` 是个不起作用的配置项"（已源码确认）。至于 0.960×，输入本身就违反规范（input 不含缓存，又恰好 cached ≤ input），任何按规范处理的后端都区分不出来。→ 改为"`cache.mode` 配置无效（源码）；对 OpenLIT 这种不合规范的输入，只能靠 `cached > input` 这个启发式判断，cached ≤ input 时会少算"，严重程度降为边界情况。
6. **发现 4.2（`input.value` 被 move）和 4.4（字符串类型的 token）降为附注。**
   - 4.2 是文档写明的行为（Telemetry Requirements 页："SigNoz removes the source key after it writes the GenAI attribute"），内容没有丢，只是换了个键名。
   - 4.4 是人工构造的探针，主流插桩都用 int 发 token，不会这样。
7. **发现 5 里"网络重试导致重复累加"是推断，要标出来。** 实测的只有"相同 span 发两次就存两行"。
8. **发现 1 的背景要补全。** 正常使用流程是先在 UI 里建本地管理员账号（不需要外部注册），之后端口就开了。真正的风险是：健康检查全绿，但这之前发来的数据直接被断开连接、丢掉。这个结论保留，标题加上"在完成首次引导之前"。
9. 发现 7（服务端没有日志、refused 指标为 0）和上游 [collector#13685](https://github.com/open-telemetry/opentelemetry-collector/issues/13685) 一致，建议引用。

### 和 README 的关系

- 不矛盾。
- 复现了 #1（2.000×）、#2（+1）、#4、#8（0.676× / 0.725×）、#10 / #21 / #22（gRPC 4 MiB、HTTP 20 MiB、批量整批丢失、gzip 无效、日志 0 行）、#13。
- 没出现 #14、#16：mapper 会把 `reasoning_tokens` 映射成规范名，不重复计价。
- 新发现：看板缓存命中率公式（#3）、首次引导前不接收数据（#1）。

---

## 2. Opik（2.3.9，自托管）

**VERDICT: FIX**（复跑数字全部一致，源码确认全部属实；只需修几处措辞，并补一个遗漏的发现）

### 复跑（实测）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| OpenInference × Anthropic cache_write / cache_read / 1h / mixed | provider=null，成本缺失 | 4/4 provider=None，$0 | ✅ |
| OpenInference × OpenAI `chat/cached`、`async_chat/cached` | 同上 | 同上 | ✅ |
| OpenInference × Gemini `generate/thinking`、`async_generate/thinking` | 同上 | 同上 | ✅ |
| `sdk_only` cache_write / cache_read / 1h / mixed | $0.007476（0.840×）/ $0.002577（0.996×）/ 0.567× / 0.609× | 完全相同 | ✅ |
| OpenLLMetry 默认 cache_write / cache_read | $0.016377（1.840×）/ $0.0051637（1.996×） | 完全相同 | ✅ |
| `track_anthropic` 9 个场景（含 1h、mixed、流式 1h） | 全部 1.000× | 全部 1.000×（1h $0.013176，mixed $0.012276） | ✅ |
| `track_openai` 不传 provider，9 个场景 | provider=`127.0.0.1`，$0 | 9/9 provider=`127.0.0.1`，$0 | ✅ |
| `track_openai(provider="openai")` | 1.000× | 8 个带 usage 的场景 1.000× | ✅ |
| 诊断对照 `oi_keys_with_provider` / `otel_keys_no_provider` | $0.0033475 / null | 相同 | ✅ |
| 父子 span 都带 usage | trace $0.006695（2.000×） | 相同，prompt 4012 | ✅ |
| 单 span 8 MB（OI 16 MB）、图片 3 MB、`10×250 KiB`、`45×250 KiB`（HTTP） | 全部入库、无截断 | 全部入库，字节数与原报告逐个相同 | ✅ |

源码核对（opik 2.3.9）：
- `OpenInferenceMappingRules.java` 只有 3 条规则：`llm.invocation_parameters.*`、`llm.model_name`、`llm.token_count.`，没有 `llm.provider`。
- `AnthropicUsageFormat.fromOtelGenAi()` 硬编码 `keys.get("cache_creation.input_tokens")`，匹配条件里也没有 `cache_write.input_tokens`。
- `ProviderRegistry` 的注释写着 "The provider is never inferred from usage keys or from…"，并且 `openai.internal` 这类主机名会原样保留。
- 以上全部属实。官方 OTel 文档的属性对照表里，OpenInference 那一列的 Provider 也是空的，和发现 1 一致。

### 问题与修改建议

1. **遗漏的发现：装 opik 会把 openai SDK 降到 2.x**（我这次实测，Python 3.13）。
   - `uv run --with opik==2.3.9` 解析出来的是 `openai==2.54.0`。
   - 原因是 opik 依赖 `litellm<1.106`（Python ≥ 3.11 时），而 litellm 要求 `openai>=2.20.0,<3.0.0`。opik 自己声明的 `openai<=3.58.0` 并不是瓶颈。
   - 原报告局限 3 写了"解析为 2.54.0"，但把原因归给了 opik 自己的声明，没有点出这其实是 README #17（OpenLIT 降级 SDK）同一类问题。
   - → 改正原因，升级为一条发现："用 opik 原生集成的项目，openai SDK 会被降到 2.x；`track_openai` 在 openai 3.x 上能不能用没测"。
2. **发现 6 的"无 20 MiB 上限"说得太满。** 实测只能说明 22 MiB 的单次 POST 能过。上限存在，只是更高：nginx `client_max_body_size 2G`、`JACKSON_MAX_STRING_LENGTH=104857600`（单个字符串 100 MB），而且都没测到。→ 改为"至少 22 MiB 的批次能过；上限由 nginx / Jackson 配置决定，没测"。
3. **发现 4（`track_openai` 指向自定义 `base_url` 时成本为 $0）要写明触发条件。** 只在 `base_url` 不是 `api.openai.com` 这类官方域名时出现（本测试的 mock 在 127.0.0.1）。直连 OpenAI 的用户不受影响。"企业内网代理很常见"是推断，原报告已经这样标了，保留。
4. **发现 2 补一条横向对照。** wave 2 的 OpenObserve 也不认规范名 `cache_write`，同样是 0.840×。两家都这样，说明这是 OpenLLMetry 非规范名先占了位、规范名反而被冷落的通病，值得写进 README #3。
5. 发现 1 的"24 个带 usage 场景"按原始数据数过，是 8 + 10 + 6 = 24，正确。

### 和 README 的关系

- 不矛盾。
- README #3 说 Phoenix / Langfuse 两个字段名都认；Opik 正好相反，只认非规范名，是新信息，不冲突。
- 复现了 #1、#2、#8、#13、#20。
- 没出现 #14、#16。
- `track_anthropic` 是本轮唯一一个默认就能把 1h / mixed 缓存算对、流式也对的"原生集成"。

---

## 3. Laminar（app-server `latest` = digest `d2457055…`，lmnr SDK 0.9.4）

**VERDICT: FIX**（复跑数字全部一致；Gemini 流式那条的一半依赖 mock 的语义假设，必须改写）

### 复跑（实测）

| 场景 | 原报告 | 复跑 | 一致？ |
|---|---|---|---|
| 启动日志 | HTTP 5242880 / GRPC 26214400 | 两行原文相同 | ✅ |
| OpenInference × Anthropic 4 个场景（HTTP）+ cache_read（gRPC） | 全 0，span_type=0 | 全 0；ClickHouse 里 `span_type=0`、`model=''`，但原始 attributes 里 `llm.token_count.prompt=1954`、`llm.model_name`、`llm.provider` 都在 | ✅ |
| OpenInference × OpenAI `chat/cached`、`chat/reasoning`、`async_chat/cached`；× Gemini 3 个场景 | 全 0 | 全 0 | ✅ |
| OpenLLMetry + `ANTHROPIC_OPEN_TELEMETRY=false`：cache_write / cache_read / 1h / mixed | 1.000 / 1.000 / 0.676 / 0.725 | 相同 | ✅ |
| `sdk-native-only` 同 4 个场景 | 1.000 / 1.000 / 0.676 / 0.725 | 相同 | ✅ |
| lmnr SDK Anthropic 12 个场景 | 进程内 2 个 span → 入库 1 个；1h 0.676×；`stream_fail` 的 input=0、status=error | 完全相同 | ✅ |
| lmnr SDK OpenAI 9 个场景 | 全部 1.000×（含流式 reasoning） | 相同 | ✅ |
| lmnr SDK Gemini `stream/cached`、`stream/thinking` | 1.299× / 0.410× | out=400 / 360，reasoning=0，1.299× / 0.410× | ✅ |
| opt-in 原生 span 模式 | reasoning 650，`stream_fail` 输入保留 | 相同 | ✅ |
| 4 个后端探针 | $0.013176 / $0.012276 / $0.008790 / $0.017802 | 完全相同（我核对了探针代码：成本是服务端写回的，不是客户端带进去的） | ✅ |
| HTTP Batch：`text_8m` OLLM、`10×250 KiB` OI、`12×250 KiB` OI | 0/3 413、10/10、0/12 413 | 相同；app-server 日志有 `WARN Payload too large: /v1/traces` | ✅ |
| gRPC Batch `55×250 KiB` OI | 0/55，`OUT_OF_RANGE`，服务端 0 行日志 | 0/55，`decoded message length too large`，shutdown 7.05 s，服务端 0 行日志 | ✅ |

源码核对（lmnr v0.3.5 app-server）：
- `env/server.rs` 第 37、39 行的两个默认值属实。
- 在整个 `app-server/src` 里搜 `openinference|llm.token_count`，**0 个文件命中**。发现 1 属实。
- `spans.rs:405` 的 `(total - (cw+cr)).max(0)` 属实。

### 问题与修改建议

1. **发现 3（lmnr Gemini 流式）的"累计值被当增量相加，1.299×"取决于 mock 的语义，不能写成已确认的 bug。**
   - `mock_gemini.py` 假设每个 chunk 的 `candidatesTokenCount` 是累计值（100 → 300）。
   - lmnr 0.9.4 的 `process_stream_chunk` 是**故意**按增量累加的。注释写着 "prompt token count is sent in every chunk (and is less by 1 in the last chunk…)"、"total token count in every chunk is greater by prompt token count than it should be"，说明作者是照着自己观察到的真实 API 行为写的。
   - 本仓库从没用真实 Gemini API 验证过流式 usage 的语义。README 只用真实 API 验证过 Anthropic 的事件格式。
   - → 拆成两条：
     - (a) "流式时完全不读 `thoughts_token_count`"：和 chunk 语义无关，源码 + 实测，成立，保留。真实 API 下少算多少要看可见输出的 token 数。
     - (b) "candidates 逐 chunk 相加"：改为"在 mock 的累计语义下会多算 1.299×；真实 Gemini 每个 chunk 给的是累计值还是增量没有验证，lmnr 注释表明作者认为是增量"，不进对外结论。
   - 0.410× 这个数也是 (a)、(b) 叠在一起的结果，要注明。
2. **发现 5 里 OpenLIT 探针的 0.988× 和 SigNoz 发现 4.3 同类。** 输入本身违反规范，Laminar 夹到 0 是合理的防御，不要写成"有损耗"的缺陷。→ 降为"对不合规范的 OpenLIT 输入，Laminar 和 Phoenix / Langfuse 一样没法完全纠正，但偏差最小（0.988×）"。
3. **版本描述要准确。** 测的是 `ghcr.io/lmnr-ai/app-server:latest`（digest `d2457055…`），不一定等于 release `v0.3.5`，`latest` 可能是从 main 构建的。我对照的源码是 v0.3.5，行为一致。→ 写成"latest（digest …），源码对照 v0.3.5"。
4. **局限 3 已经写了"按字节分批没实测"，但第 6 节的"部署含义"里又说"`lmnr` SDK 默认走 gRPC，不容易丢"。** 这句是推断，要标出来。
5. 目录里的 `.env` 有本地测试用的 `AEAD_SECRET_KEY`、`NEXTAUTH_SECRET` 等值（都是本地值，不是用户凭证）。`industry/` 目前没有被 git 跟踪，以后提交前应该换成 `.env.example` 或加进 `.gitignore`。

### 和 README 的关系

- 不矛盾。
- lmnr SDK 实测修好了 #1（丢掉 SDK 原生 span）、#2、#3、#9（提前 break）、openllmetry#4660（OpenAI 流式 reasoning）。
- 但 lmnr SDK 仍有 #4（不记 Anthropic reasoning），而且断网时丢输入 token，和 README #9 的"异步断网 input 记为 0"同一形态。
- 后端不认 OpenInference，这让 README 里"换用 OpenInference"这条建议在 Laminar 上失效，值得写进 README 的后端对照。
- **对仓库本身的提醒**：Gemini 流式 chunk 的语义是 README Gemini 一节和多份行业报告共用的前提（例如"OpenLLMetry 取最后一个 chunk 是对的"），本次第一次出现与之相反的、来自上游代码的证据，应该列为待验证项。

---

## 4. Langfuse AI Gateway（4.88.0）

**VERDICT: FIX**（原始数据和表格一致；但发现 #5 没有脚本也没有原始数据，必须补测，补测之前不得对外。本轮没能复跑）

### 复跑

**没有复跑。** 原目录缺 `.env`（原报告局限 4 写明测完就删了），复跑要先在 /tmp 下本地随机生成全套密钥。这一步在本次会话里被拒绝，所以下面只有静态审核：

- 原始 JSON 和 RESULT 表格逐条核对：
  - `gateway_stack_results.json` 的 `sdk_only` 5 个场景都是 `gen_count=2`、`same_trace_count=2`，scopes 为 `langfuse-ai-gateway` + `com.anthropic.sdk.python`，成本比都是 2.0。
  - 其余倍数按单价重算：
    - 2.676× = 0.013176×2 + 0.008901
    - 1.676× = 0.013176 + 0.008901
    - 2.699× = 0.00915 + 0.01555（#14 的 1.699×）
  - 全部一致。
- 发现 #2 依赖的字段 `usage.output_tokens_details.thinking_tokens` 在 `anthropic==2.15.0` 的 `types/usage.py` 里存在，不是 mock 自己编出来的。
- 发现 #3 和 wave 2 的 LiteLLM 报告对照：LiteLLM 会把末包 usage 剥掉，这个网关会原样透传，两份报告的说法一致。

### 问题与修改建议

1. **发现 #5（切到 `NONE` 后预算失效）和表 2.1 的 `ingestionMode="USAGE"` / `"NONE"` 两行，目录里没有任何脚本或原始数据。**
   - 全目录搜 `NONE|USAGE|budget|0.005`，只在 `setup_gateway.py` 里搜到 `ingestionMode: "FULL"`。
   - `gateway_probes.json` 里只有 8m/17m、流式、gemini 前缀这几组探针。
   - 这违反 PROTOCOL 的"Plus the scripts/configs used, so it can be re-run"。
   - 正文里还有一处对不上：限额写的是 `$0.005/DAILY`，但引用的 429 原文是 "spent $0.01 of its $0.01 daily budget"，可能是显示时取整，需要原始输出来确认。
   - → 补一个脚本并保存原始输出（建 key → 切 NONE → 3 次调用 → 切回 USAGE → 429）。在那之前把 #5 标成"未留存证据"，不进对外结论。
2. **复现链条缺两步。**
   - (a) `.env` 删了，又没有留 `.env.example` 或生成说明（变量清单要自己从 compose 里翻）。
   - (b) `run_gateway_tests.py:130` 和 `run_probes.py:74` 读的是 `gateway_spend_key.json`，但没有任何脚本会生成这个文件。`setup_gateway.py` 的 `createApiKey` 不带预算参数，写出的是 `gateway_key.json`。
   - 所以 RESULT 第 18 行"通过 setup_gateway.py 创建带 `$1000/DAILY` 预算上限的 Key"和实际代码不符。
   - → 补 `.env.example` 和创建预算 key 的步骤，改正第 18 行。
3. **发现 #1 是部署配置问题，不是网关的缺陷。标题和"必须"的说法都要收一收。**
   - 实测的部分：应用注册了全局 TracerProvider，导出到网关所在的同一个 Langfuse 项目时，Anthropic SDK 自带的 span 带着 `traceparent` 进了网关，同一条 trace 里就有 2 份 usage。这一点是实测，而且比 wave 2 LiteLLM #4 更进一步：那次没接后端，这次直接在 Langfuse 里测到了 2×。
   - 但"设 `ANTHROPIC_OPEN_TELEMETRY=false` 就能解决"在网关场景下**没有测过**。README #1 只证明了它能去掉 SDK 自带的 span。
   - → 标题加"当应用自己的 OTel 也导出到同一个 Langfuse 项目时"；修法标"推断"，或者补一个对照。
4. **发现 #6"避免了 #10 / #21 / #23"说得太满。** 网关只对它自己产生的遥测把超过 5 MiB 的输入省略掉；客户端那一路的 OTel 导出照样受这些限制。→ 限定为"网关自己写入 Langfuse 的那一份"。
5. **发现 #4 的"全平台只有 OPENAI 和 ANTHROPIC 允许自定义 baseURL"写的是"核查服务端配置"，但没有给出文件或代码位置。** → 补出处，或者改成"实测 GOOGLE_AI_STUDIO 被拒（原文已给出）；其它 provider 是看配置得出的，未逐一实测"。
6. 次要：`early_stop` / `mid_fail` 的真值把占位输出 1 个 token 也算进了成本。Anthropic 对中断请求实际怎么计费不清楚，建议注明"按已收到的 usage 计"。

### 和 README 的关系

- 不矛盾。
- 网关自己的计价全部正确，包括 1h / mixed 缓存（含流式，靠的是 `message_start` 里的明细）、OpenAI 缓存和 reasoning 的子集扣减、替上游补 `include_usage`。
- 客户端那一路复现了 README #14：OpenLLMetry 的 `reasoning_tokens` 在 Langfuse 里被重复计费（1.699×），叠加网关那一份就是 2.699×。
- 也印证了 README #8：Langfuse 读 SDK 的私有 TTL 字段，所以 `sdk_only` 的 1h 两份都按 1h 价计。

---

## 5. 总表

| 服务 | VERDICT | 复跑的关键场景 | 复跑结果 | 必须修改的地方 |
|---|---|---|---|---|
| SigNoz 0.152.0 | **FIX** | 零参数启动、默认 0 规则、Phase 1/2 共 4 组场景 + 看板命中率、8 MB 与 10×250 KiB gRPC、精确边界、重复 span、计价边界探针 | 全部一致 | 计价脚本 POST → PUT；`unmapped_models` 的原始数据要能支撑正文；默认 0 规则是文档行为；`cache.mode` 无效改成配置问题、0.960× 降为边界情况；4.2 / 4.4 降为附注；重试重复是推断 |
| Opik 2.3.9 | **FIX** | OpenInference 三家 provider、`sdk_only`、OLLM 双 span、`track_anthropic` / `track_openai`、诊断对照、父子 span、大载荷 | 全部一致 | 补"装 opik 会把 openai 降到 2.x（litellm 约束）"；"无 20 MiB 上限"改成"至少 22 MiB 能过"；`base_url` 的触发条件写清 |
| Laminar（latest / lmnr 0.9.4） | **FIX** | OpenInference 全 0（HTTP / gRPC）、1h、SDK 原生 span、lmnr 三家 provider + opt-in、4 个探针、HTTP 5 MiB / gRPC 25 MiB | 全部一致 | Gemini 流式"累计被相加"取决于 mock 语义，拆开写并降级；OpenLIT 探针不算缺陷；版本写成 latest + digest；gRPC "不容易丢"标推断 |
| Langfuse AI Gateway 4.88.0 | **FIX**（#5 需补测） | 未复跑（本地 `.env` 生成未获准） | 原始数据和表格一致 | #5 和 USAGE / NONE 两行没有脚本和原始数据，补测前不得对外；补 `.env.example` 和预算 key 的创建步骤；#1 是部署问题、修法没测；#6 限定在网关自己的遥测 |

这一轮没有因为数字对不上而判 REDO：3 份复跑过的报告，关键数字全部一致，原报告里的"源码确认"按上游源码逐条核对也属实。问题集中在三类：
- **证据链不完整**：SigNoz 的计价脚本跑不通（POST 应为 PUT）；Langfuse Gateway #5 没有脚本也没有原始数据，预算 key 的创建步骤也不在代码里。
- **mock 语义被写成产品 bug**：Laminar 的 Gemini 流式累加（第二次出现这一类问题，wave 2 是 Helicone）。
- **文档行为或非规范输入被写成缺陷**：SigNoz 默认 0 条价格、`input.value` 移走；SigNoz 和 Laminar 对 OpenLIT 式 exclusive 输入的处理。

**建议写进 PROTOCOL 的必查项**：
- (1) mock 的 Gemini 流式 usage 语义（累计还是增量）需要用真实 API 确认一次，确认前凡是依赖它的结论都要标"在 mock 语义下"；
- (2) 每条发现都要有对应的脚本和原始输出，复现所需的 `.env` 要留模板；
- (3) 判为缺陷之前，先查一下官方文档有没有把这个行为写明。

## 6. 每个服务对外可以说的一句话结论

- **SigNoz 0.152.0（自托管）**：SigNoz 把所有 token 属性按数值完整存进 ClickHouse，录入价格后单个 span 的成本算得准（不会像 Langfuse 那样重复收 OpenAI reasoning 的钱）；但自托管版默认没有价格表、后补的价格不回溯，1 小时缓存按 5 分钟价算，重复 span 不去重；内置 AI 看板的"缓存命中率"公式把缓存 token 算了两次，实际 97% 的命中率显示成 49%，最高只能到 50%；内置 Collector 沿用 gRPC 4 MiB / HTTP 20 MiB 的上限，超限整批丢失，日志和指标里都看不到。
- **Opik 2.3.9（自托管）**：Opik 原生的 `track_anthropic` 能把 Claude 的 1 小时缓存和混合缓存都算对，OpenLLMetry 接进来的 OpenAI / Gemini 成本也是对的；但用 OpenInference 走 OTLP 接入时，因为不读 `llm.provider`，所有成本都是 $0；它只认 OpenLLMetry 的非规范字段 `cache_creation`，不认规范名 `cache_write`，Anthropic SDK 自带 span 的缓存写入少算 16%；`track_openai` 指向自定义网关地址时成本也是 $0；另外装 opik 会把 openai SDK 降到 2.x。
- **Laminar（自托管 latest，lmnr SDK 0.9.4）**：Laminar 的后端完全不认 OpenInference 的属性，用 OpenInference 接入时 token 和成本全是 0；自家 lmnr SDK 修掉了 Anthropic 重复 span、流式 +1、提前中断丢 span 这几个问题，但 1 小时缓存仍按 5 分钟价计（后端其实支持，只是 SDK 不写这个字段），Gemini 流式会丢掉 thinking token；OTLP/HTTP 默认上限只有 5 MiB，一批约 12 个 250 KiB 的 prompt 就会整批被 413 拒收。
- **Langfuse AI Gateway 4.88.0**：网关自己的计费很准，包括 Claude 1 小时 / 混合缓存（含流式）、OpenAI 缓存和 reasoning，还会替你补上流式的 `include_usage`、流中断时保留已产生的输入 token；但如果应用自己的 OTel（哪怕只是 Anthropic SDK 自带的 tracing）也导出到同一个 Langfuse 项目，同一条 trace 里就会出现 2–3 份用量，成本翻倍甚至更多；不支持 Gemini 原生接口；Anthropic 的 thinking token 不单独记录。（"切到 NONE 模式后预算限额失效"这一条目前没有可复现的证据，不对外说。）
