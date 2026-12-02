[English](REVIEW.md) | 中文

# Cloudflare AI Gateway (`cloudflare-aig`) — 独立复核（REVIEW）

**复核日期：** 2026-12-01（UTC 23:45–23:52）
**方法：** real provider, response usage as truth（按 `PROTOCOL.md` + `CLOUD_PROTOCOL.md`）。上游仅 Workers AI。
**被复核文件：** `RESULT.md`（未改动）。
**复核用网关：** `tracecheck-review`（仅此一个，未触碰账户内其他任何资源，未购买额度）。

## 0. 复核过程与资源清理

- 复核开始时 `GET /ai-gateway/gateways` 返回空列表：**原 agent 的 `tracecheck` 网关已不存在**（与 RESULT 的"已删除、剩余 0"一致）。
- 创建 `tracecheck-review`，共发送 **10 个推理请求**（上限 10）：8 个未缓存 200、1 个缓存 HIT、1 个 401 探针。全部为 `granite-4.0-h-micro` / `gpt-oss-20b` 小请求，合计 **2.6583 neurons**（约 $2.92e-5 等值，全部落在每日免费 10,000 neurons 内）。
- 结束时 `DELETE /ai-gateway/gateways/tracecheck-review` → `HTTP 200`；随后列表返回 `[]`。**`tracecheck-review` 已删除，账户内当前无 AI Gateway 网关。**
- 另做了只读 GraphQL 查询：原 `tracecheck` 网关的 analytics 在网关删除后仍可查询（见 Finding 2）。

### 本次复核请求明细（response usage = truth）

| 请求 | 路径 | 模式 | 响应 usage（in/out/neurons） | REST log（in/out/cached/cost） | GraphQL（in/out/cached/cost） | 结论 |
|---|---|---|---|---|---|---|
| r1 | `/ai/v1/chat/completions` + `cf-aig-gateway-id` | 非流式 | 35/2/0.074275 | 35/2/false/8.1702e-7 | 35/2/0/8.1702e-7 | 一致 |
| r2 | `/compat/chat/completions` | 非流式 | 37/2/0.077358 | 37/2/false/8.5094e-7 | 37/2/0/8.5094e-7 | 一致 |
| r3 | `/compat` + `cf-aig-cache-ttl: 300` | 非流式 MISS | 39/2/0.080441 | 39/2/false/8.8486e-7 | 39/2/0/8.8486e-7 | 一致 |
| r4 | 同 r3 prompt，但 `cf-aig-metadata` 不同、间隔 <1 s | 非流式 **MISS** | 39/2/0.080441 | 39/2/false/8.8486e-7 | 同左 | 未命中缓存（被计费） |
| r5 | `/compat` 流式 `include_usage` + ttl 300 | MISS | 38/2/0.078900 | 38/2/false/8.6790e-7 | 同左 | 一致 |
| r6 | 同 r5 prompt，metadata 不同、间隔 <1 s | 流式 **MISS** | 38/2/0.078900 | 38/2/false/8.6790e-7 | 同左 | 未命中缓存（被计费） |
| r7 | `/compat` `gpt-oss-20b`，`reasoning_effort: low` | 非流式 | 82/19/2.009089 | 82/19/false/2.2100e-5 | 82/19/0/2.2100e-5 | 一致；无 reasoning 拆分 |
| r8 | `/workers-ai/@cf/ibm-granite/granite-4.0-h-micro`（旧原生路径） | — | 401 | 0/0/$0，已记录 | erroredRequests 1 | 与 RESULT 一致 |
| r9 | `/workers-ai/v1/chat/completions` 流式，无 `stream_options` | — | 37/12/0.178941 | 37/12/false/1.9684e-6 | 37/12/0/1.9684e-6 | 一致（仍下发 usage） |
| r10 | 与 r3 完全相同（含相同 metadata），约 24 s 后 | 非流式 **HIT** | 回放 39/2/0.080441，body `id` 与 r3 相同 | 0/0/**true**/$0，`usage_metadata: null` | 0/0/cached=1/$0，`cachedTokensIn=0` | 与 RESULT 一致 |

本次合计（8 个未缓存 200）：REST = GraphQL = 响应 truth = **345 in / 43 out / $2.92418e-5**，`cost == neurons × 0.011/1000` 的最大相对误差为 **0**。GraphQL 10/10 行全部出现（第 2 次查询，约在请求后 4.5 分钟），`sampleInterval` 全部为 1。

## 1. 逐条结论

### 头部/配额/汇总表（§2.3）的数学 — **CONFIRMED**

用 `telemetry_snapshot.json` 独立重算：
- REST logs 24 条（200×16，401×3，403×5，cached 2），tokens 9,279 / 371，cost 合计 `0.0010152689`，折合 **92.2972 neurons**（0.92% 日额度）。全部与 RESULT 一致。
- GraphQL `byModelCached` 计数 22，9,207 / 367，cost `0.0010136010`，cachedRequests 2，erroredRequests 8。差值 −72 / −4 / −1.668e-6 恰好等于两个缺失请求（各 36/2/8.3398e-7）。正确。
- 价格交叉验算：gpt-oss `(84×0.20+30×0.30)/1e6 = 2.58e-5`；gemma `(33×0.10+200×0.30)/1e6 = 6.33e-5`；本次 r7 `82×18182/1e6 + 19×27273/1e6 = 2.00909 neurons`，与响应完全一致。正确。

### Finding 1（REST logs 与响应 usage/neurons 精确一致）— **CONFIRMED**

- 原始数据：把 `results_raw.json` 的响应 usage 按 log id 与 snapshot 对齐，11 个可对齐的未缓存 200 中 tokens 与 neurons 全部 1:1，`cost` 相对 `neurons×1.1e-5` 的最大误差为 **2.14e-16**（"约 16 位有效数字"的说法成立）。
- 复核：8/8 未缓存 200 在 REST 中 1:1 一致，无重复（10 个请求对应 10 条 log）。r9 证实 Workers AI 在不带 `include_usage` 时仍下发 usage，且网关记录正确。
- 未复测：原生 `/ai/run` SSE 的逐 token usage 去重（受预算限制）。

### Finding 2（GraphQL 漏掉 2/24 条，sampleInterval = 1）— **CONFIRMED（原数据）/ NOT REPRODUCED（新一轮）**

- **原数据仍然缺失：** 在 23:47 之后（距原请求约 20 分钟，且原网关已删除）只读查询 `gateway:"tracecheck"` 的 23:00 小时：仍是 **22 行**，9,207 / 367 / $0.0010136010，`sampleInterval` 只有 `{1}`；按 `requestId_in` 查两个缺失 ID（不加 gateway 过滤，24 小时窗口）返回 `[]`。原 agent 的事实陈述成立，且现在多了"约 20 分钟后仍未回填"的证据。
- **新一轮未复现：** 新网关创建后立刻发出的同样两条路径（r1 `/ai/v1`，r2 `/compat`）都在 GraphQL 中出现，10/10 齐全。所以这是间歇性丢失，不是稳定行为。
- **需修正的细节：**
  - "after 19 subsequent requests sent between 23:27:29Z and 23:32:27Z" 有误：该时间段内 REST log 实为 **21** 条。
  - "Cause (inferred): ... shortly after gateway creation" 证据偏弱：网关创建后的第一个请求（23:25:39 的 401 探针 `probe_native_llama`）**出现在** GraphQL 里，本次新网关创建后立即发的请求也全部出现。
  - `sampleInterval = 1` 和 `requestId_in` 查询在任何脚本或 JSON 中都**没有保存**（grep 无结果），RESULT 却标为 measured。本复核已用独立查询证实两者，但 RESULT 应保存查询与结果。
  - 两个缺失请求属于 `probe_*` 用例，**不在 `run_tests.py` 中，响应体也不在 `results_raw.json` 中**。它们的 "Response usage truth"（36/2/0.075816）实际上只来自 REST log，不是响应本身。

### Finding 3（网关缓存：$0、token 全归零、回放原始 usage）— **非流式 CONFIRMED；流式 NOT REPRODUCED**

- 非流式：r10 返回 `cf-aig-cache-status: HIT`，耗时 114.5 ms（MISS 为 544 ms），body `id` 与 r3 相同（`id-1796168763495`），并原样回放 `usage` 39/2/0.0804。REST 为 `cached: true, tokens 0/0, cost 0, usage_metadata: null`；GraphQL 为 `cached=1, cachedRequests=1, tokensIn/Out=0, cachedTokensIn/Out=0, cost=0`。与 RESULT 完全一致。
- 流式：本次 r6 未命中（见下），因此流式 HIT 未复测。原数据 `results_raw.json` 中 `cache_stream_hit` 的响应头确为 `HIT`，log 为 0/0/$0，原结论有原始证据支撑。
- **新发现（measured 现象，原因 inferred）：** r4/r6 与 r3/r5 的 prompt 和 ttl 相同，但 `cf-aig-metadata` 不同，且紧接着发送（<1 s），结果都是 **MISS 并被计费**。原 agent 的命中用例使用了相同 metadata，并在两次请求之间 sleep 3 s。由于两个变量同时变化，无法判定是 metadata 进入了缓存 key，还是缓存写入有延迟。RESULT 应注明命中条件，否则读者可能以为任意两次相同 prompt 就会命中。

### Finding 4（reasoning 计入 completion_tokens，无拆分字段）— **CONFIRMED（小修正）**

- r7：响应 usage 只有 `prompt_tokens / completion_tokens / total_tokens / prompt_tokens_details.cached_tokens / neurons`，没有 `completion_tokens_details` / `reasoning_tokens`；REST `tokens_out=19` 等于 `completion_tokens`；GraphQL 的 Sum 与 Dimensions 两个类型共 60 个字段，没有一个含 `reason` 或 `think`。
- 修正：本次 gpt-oss-20b 非流式响应的 message 键为 `reasoning_content`（**没有** `reasoning` 键）；RESULT 写的是 `message.reasoning`。原 `results_raw.json` 只存了 `reasoning_preview`，无法判断原始字段名。应写明真实字段名，或写成 `reasoning` / `reasoning_content`。
- 未复测：gemma-4 100% reasoning 用例。

### Finding 5（认证/路由坑）— **部分 CONFIRMED，部分 WRONG（可复现性）**

- 旧路径 `/workers-ai/@cf/...` 返回 401，body 与 RESULT 引用的完全一致：`{"result":null,"success":false,"errors":[{"code":10000,"message":"Authentication error"}],"messages":[]}`，同一 token 在 `/compat`、`/workers-ai/v1`、`/ai/v1` 上都返回 200。**CONFIRMED。**
- "省略 `authentication` 时被强制设为 true"：省略字段创建时返回 `authentication: true, workers_ai_billing_mode: postpaid, log_management: 100000, DELETE_OLDEST`。**CONFIRMED。**
- **WRONG（脚本不可复现）：** `cf_common.create_gateway()` 的默认参数为 `authentication=False` 且会**显式发送**该字段，`run_tests.py --create-gateway` 没有覆盖它。实测返回 **HTTP 400**：`code 7001, "New gateways must have authentication enabled. Set authentication to true."`。`results_raw.json` 中的 `gateway_create` 为 `null`，说明原网关并非由所附脚本创建。RESULT 的"Re-run scripts"按原样无法重跑。
- 未复测（预算）：默认 Python UA 被边缘 403、Llama 3.2 许可 403（5016）。

### Finding 6（GraphQL orderBy 报错 + 约 2–3 分钟延迟）— **报错 CONFIRMED；延迟未精确复测**

- 报错文本完全一致：`cannot order by datetime: it is neither aggregated, nor a dimension`（`code: "syntax"`）。
- 延迟：本次第一次查询（约请求后 0.8 分钟）因我自己的查询字段错误未拿到行；第二次（约 4.5 分钟）10/10 全部出现。与"分钟级延迟"不矛盾，但 2–3 分钟这个数值本次未独立测出。原 RESULT 的延迟也没有保存时间戳证据。

### 其他陈述
- 延迟数值（808.1/175.0 ms、635.4/51.6 ms 等）与 `results_raw.json` 的 `elapsed_ms` 一致。
- 限制部分（§4）表述合理。

## 2. 结论

主要的计量结论（REST logs 与 response usage/neurons/cost 精确一致；缓存命中记 $0 但 token 归零并回放旧 usage；无 reasoning 拆分；GraphQL 曾漏掉 2 条）都经得起复核，数学全部正确。需要修正的是可复现性和几处证据与措辞问题。

**VERDICT: FIX**

修正清单：
1. `cf_common.create_gateway()` 默认 `authentication=False` 会导致 400（code 7001）。改为默认 `True` 或不发送该字段，并在 Finding 5 中写入这条确切报错。同时说明原网关实际是如何创建的（`results_raw.json` 中 `gateway_create` 为 null）。
2. 7 个 `probe_*` 请求（含 GraphQL 缺失的两条，以及 3 个 401）不在任何脚本中，响应体也未保存。补上脚本和原始响应，或在 RESULT 中注明这两条的 "truth" 实际来自 REST log。
3. Finding 2："19 subsequent requests" 改为 **21**；保存 `sampleInterval` 与 `requestId_in` 的查询和结果（否则不应标 measured）；弱化"网关刚创建导致"的推断（网关创建后的第一个请求已入库，复核时新网关未复现）；补充"约 20 分钟后仍未回填"，并注明该现象为间歇性（复核时 10/10 齐全）。
4. Finding 3：注明缓存命中所用条件（相同 `cf-aig-metadata` + 间隔约 3 s）。复核中 metadata 不同且紧接着发送的相同 prompt 为 MISS 并被计费，原因未定。
5. Finding 4：把 `message.reasoning` 改为实际字段名（复核中 gpt-oss-20b 返回 `reasoning_content`）。
6. Finding 6：2–3 分钟延迟缺少保存的时间戳证据，应补证据或改为 inferred / 约数。
