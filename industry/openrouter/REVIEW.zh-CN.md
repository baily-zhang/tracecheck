[English](REVIEW.md) | 中文

# OpenRouter RESULT.md 独立交叉验证（REVIEW）

- 日期：2026-12-01
- 方法：real provider, response usage as truth（遵循 `industry/PROTOCOL.md` 与 `industry/CLOUD_PROTOCOL.md`）
- 复核者自己的客户端：`crossval_rerun.py`（不依赖 `or_common.py`）→ `crossval_raw.json`；`crossval_abort.py` → `crossval_abort_raw.json`
- 只使用 `:free` 且 `/api/v1/models` 定价全为 0 的模型（脚本内有断言）：`nvidia/nemotron-3.5-lightning:free`、`baidu/ernie-5.5-flash-preview:free`
- 本次推理请求共 **7 次**（上限 10）：`free_model_daily_requests.used` 从 `33` → `39`（第一个脚本 6 次）→ `40`（重跑中断流 1 次），计数与请求数一一对应。开始时为 33 而非 RESULT 结束时的 25；多出的 8 次推断来自本次之前的另一轮复核（目录中的 `review_rerun.py` 设计为 6 次 + `review_instr_*.json` 2 次，25 + 6 + 2 = 33，inferred），不是本次产生。
- 花费：`usage = 0`、`usage_daily = 0`、`limit_remaining = 0.01`（前后不变）。未改账户、未加额度。
- 另外用 RESULT 自带的 raw_*.json 独立重算了全部比值与统计量。

## 逐条结论

### Finding 1：response `usage` 与 `/generation` `native_tokens_*` 100% 一致 —— **CONFIRMED**（附一处需要收窄的概括）
- 重跑：6 次完成的调用（nemotron 短 prompt 非流式、ernie 流式无 `stream_options`、ernie 长到 max_tokens 的流式、nemotron 缓存一对、ernie Responses API）全部 4 个字段与 `/generation` 完全一致，`cost = total_cost = upstream_inference_cost = 0`。例：`cv_short_nonstream` usage `23/64/0/64` = native `23/64/0/64`；`cv_cache_hit` `2756/16/2112/16` = native `2756/16/2112/16`；`cv_responses` `35/49/0/32` = native `35/49/0/32`。
- raw 重算：23 次 Chat Completions + 1 次 Responses（取 `raw_recheck.json` 中的记录 `52/120/89`）全部一致，24/24 成立。
- **WRONG（计数）**：RESULT 写“14 个 reasoning 调用”，按 raw 数据 reasoning_tokens > 0 的调用是 **16 个**（15 次 chat + 1 次 Responses）。
- **需修正 2（概括过宽）**：RESULT 把“`reasoning_tokens <= completion_tokens`（OpenAI 子集语义）”写成普遍结论。重跑中 `cv_stream_abort`（第一次尝试，模型在 `max_tokens=1200` 处被截断，`finish_reason=length`）返回 `completion_tokens = 1200`、`reasoning_tokens = 1203`，`/generation` 也同样记录 `native_tokens_completion = 1200`、`native_tokens_reasoning = 1203`（measured）。即 Baidu 在截断时 reasoning 可以超过 completion，子集关系不总成立。RESULT 自己的 16 个样本里没有反例，所以它对自己数据的陈述没错，但应改为“本次样本中成立；截断时观察到 reasoning > completion 的反例”。

### Finding 2：`tokens_prompt/tokens_completion`（归一化）与 native 双向大幅偏离 —— **CONFIRMED**
- 重跑：同一 27 字符 prompt `"Reply with one word: Paris."` 在 nemotron 上再次得到 `tokens_prompt = 7` vs `native_tokens_prompt = 23`（0.304×，与 RESULT 完全一致）。长 prompt（16,654 字符系统提示）`tokens_prompt = 4172` vs native `2756`（1.514×，偏离比 RESULT 的 1.264× 还大）。ernie 流式 `15 vs 41`（0.366×）。
- raw 重算全部比值正确：7/32=0.219、7/23=0.304、7/17=0.412、7/9=0.778、4180/3077=1.358、4180/3306=1.264、324/429=0.755、279/352=0.793、83/128=0.648、87/134=0.649、432/363=1.190、1/4=0.250。
- **WRONG（小数学错误）**：RESULT 称 `pchars / tokens_prompt = 3.88–4.00`“覆盖从 27 到 16,644 字符的每一个 prompt”，但 27/7 = **3.857**，低于所写下界；且 `analyze.py` 只计算了长 prompt 一个点，这个区间无法用其脚本复现。建议改为“约 3.86–4.0”并标注出处。

### Finding 3：不传 `usage`/`stream_options` 也会自动返回完整 usage；终止 chunk `choices` 长度为 1 —— **CONFIRMED**
- 重跑 `cv_stream_noopt`（ernie，stream，无 `stream_options`）：收到终止 usage 事件，`41/63/0/61`，与 `/generation` 一致；最后两个事件均为 `choices_len = 1`、`finish_reason = "stop"`，usage 在最后一个事件上，和 RESULT 描述一致。
- `usage: {include: true}` 为 no-op 的部分本次未重跑，raw 数据（两次 `29/8/0/0`）支持。

### Finding 4：客户端中断流时客户端拿不到 usage，`/generation` 的 `native_tokens_*` 被填成归一化估算 —— **CONFIRMED**
- 第一次尝试没有成功中断（ernie 默认开启 reasoning，正文 chunk 数始终未到 5，流跑完了），因此按 RESULT 的原始载荷（关闭 reasoning、40 个城市列表、`max_tokens=800`）用 `crossval_abort.py` 重做 1 次。
- 结果：5 个事件后关闭，`usage = null`、`done_seen = false`；`/generation`：`cancelled = true`、`finish_reason = null`、`tokens_prompt = native_tokens_prompt = 25`、`tokens_completion = native_tokens_completion = 170`，30 s 后再读不变，没有任何“估算”标记字段（measured）。prompt 25 与 RESULT 完全相同（同一 97 字符 prompt，97/3.88 ≈ 25），两次中断（RESULT 的 25/249 与本次 25/170）均为 native 与归一化两列完全相等，且 657 字符 / 170 ≈ 3.86 正是归一化的字符启发式比例，而正常完成的短 prompt ernie 调用 native 总是大于归一化（本次 41 vs 15、43 vs 23、35 vs 10），所以“native 列写入的是归一化估算”的推断成立（inferred，与 RESULT 标注一致）。
- **WRONG（支撑论据表述）**：RESULT 写“每一个完成的 Baidu ERNIE 调用 native_tokens_prompt 都比 tokens_prompt 多 24–25 个模板 token”。这对其自身长 prompt 行不成立（`ernie_cache_prime` native 3077 < 归一化 4180），本次短 prompt 的差值也有 20（43 vs 23）。结论本身不受影响，但这句应限定为“短 prompt”并去掉固定差值。
- 付费模型下会按估算计费属于推断，本次无法验证（免费模型 cost 恒为 0）。

### Finding 5：`/generation` 异步索引延迟 + `streamed:true`、`api_type:"completions"`、带日期的 permaslug —— **部分 CONFIRMED；Responses API“>25 s”NOT REPRODUCED**
- 索引延迟：重跑 7 条记录从响应结束到首次 200 为 6.1–11.9 s（1 s 间隔轮询），与 RESULT 的 4.25–21.57 s 范围一致。raw 重算 24 条 Chat 记录：min 4.254、median 9.256、max 21.571，与 RESULT 一致（注意该“lag”包含 `or_common` 的 2.5 s 初始等待和轮询粒度，是上界近似值）。
- `streamed: true`：重跑 4 次非流式（`cv_short_nonstream`、`cv_cache_prime`、`cv_cache_hit` 三次 chat + 1 次 Responses）全部 `streamed: true`；raw 中 16/16 非流式也全部为 true —— CONFIRMED。
- `api_type: "completions"`：重跑的 `POST /api/v1/responses` 同样记录为 `"completions"` —— CONFIRMED。
- 模型名：响应返回 `nvidia/nemotron-3.5-lightning:free`，`/generation` 记为 `nvidia/nemotron-3.5-lightning-20260807:free`；ernie 记为 `...-20261110:free` —— CONFIRMED。
- **NOT REPRODUCED**：RESULT 称 Responses API 记录“>25 s 内一直 404、约 60 s 才 200”。重跑中 `cv_responses` 在 **11.85 s** 就已可查，与 Chat 记录无差别。RESULT 的结论只有 1 个样本，不能写成 Responses API 的固有特性。

### Finding 6：Nvidia `:free` 在 `supports_implicit_caching:false` 下仍命中隐式缓存 —— **CONFIRMED**
- 重跑：新的 16,654 字符系统提示（带随机前缀，排除旧缓存），间隔 1 s：prime `cached = 0`，hit `cached_tokens = 2112`（/2756 = 76.6%），`/generation` `native_tokens_cached = 2112` 一致。命中数又恰好是 2112，与 RESULT 相同，暗示按固定块大小缓存（inferred）。
- RESULT 的 2112/3305 = 63.9% 计算正确。Baidu 侧“无缓存”未重跑，raw 数据支持。

### Finding 7：`/api/v1/activity` 对普通 key 返回 403；`free_model_daily_requests` 异步更新 —— **CONFIRMED（基于 raw 数据与计数一致性）**
- raw：`activity_check` 为 HTTP 403 `"Only management keys can fetch activity for an account"`；计数序列 4 → 14（11 次 200 后只增 10）→ 20 → 24 → 25，与 RESULT 一致。
- 重跑：7 次 200 请求使 `used` 从 33 增至 40，计数准确；本次未观察到滞后（第一个脚本结束前有 20 s 等待）。activity 403 本次未重新请求。

### Finding 8：OpenLLMetry 去掉 `author/` 前缀、流式丢 reasoning；OpenInference token 正确但 `llm.system="openai"`；都不记 cost —— **CONFIRMED（核对 raw，未重跑）**
- 为节省免费额度，本次未重跑插桩器。在 `raw_instrumentors.json` 中逐项 grep 核对：OpenLLMetry 非流式 span 有 `gen_ai.usage.reasoning_tokens = 99`，两次流式 span 无 reasoning 属性（真值 110、311）；`gen_ai.request.model = "ernie-5.5-flash-preview:free"`；OpenInference 三次 reasoning 105/103/500 与真值一致，`llm.system = "openai"`；两者 span 中均无 cost 字段。表格数值与 raw 完全一致。
- 旁证：目录中先前一轮复核留下的 `review_instr_*.json`（流式、ernie）显示同样模式（OpenLLMetry 无 reasoning 属性、模型名无前缀；OpenInference reasoning 15/15、`llm.system="openai"`）。

### Finding 9：Google AI Studio 上游 429；Liquid 强制 reasoning 400 —— **CONFIRMED（部分证据缺失）**
- raw：`raw_liveness.json` 中 `google/gemma-4-31b-it:free` 为 HTTP 429；`raw_probes.json` 中 `liquid_cjk_nonstream` 为 HTTP 400，报错文字一致。
- **证据缺口**：RESULT 已说明 `gemma-4-26b` 的 3 次 429 来自“aborted initial run”，但该运行没有保留任何 raw（`gemma-4-26b` 只出现在模型目录里），引用的 26b 报错 JSON 却标为 (measured)。应补 raw，或把这部分改标为未存档的观察。

## 额度与数学的其它核对
- “0 → 25 / 50”、25 次 200 的分解（4 + 11 + 6 + 4）、1 次 400 与 4 次 429 不计入：与 raw 计数序列一致（429 的数量见上条缺口）。
- 花费 $0：raw 中 `key`/`credits` 前后不变，与本次观察一致。

## 本次未覆盖
- 插桩器未重跑（只核对 raw）；`usage:{include:true}`、Baidu 缓存未命中、activity 403 未重新请求。
- 各结论在单次或少量样本上成立，无法排除上游提供商的随机差异。

VERDICT: FIX
1. Finding 1（WRONG 子项）：把“reasoning ⊆ completion 子集语义”收窄为“本次样本成立”，并补充截断（`finish_reason=length`）时 Baidu 返回 `reasoning_tokens 1203 > completion_tokens 1200` 的反例；“14 个 reasoning 调用”改为 16。
2. Finding 5：Responses API “>25 s 404”只是一次观察，复核重跑 11.85 s 即可查；改写为单样本观察，不作为 Responses API 的固有延迟。
3. Finding 2（WRONG 子项）：`chars/token = 3.88–4.00` 区间与 27/7 = 3.857 矛盾，且 `analyze.py` 不能复现该区间；修正数值或补上计算脚本。
4. Finding 4（WRONG 子项）：删除“每个完成的 ERNIE 调用 native 比归一化多 24–25 token”的说法（长 prompt 行 3077 < 4180 即反例），改为仅限短 prompt、不写固定差值。
5. Finding 9 / 额度部分：`gemma-4-26b` 的 3 次 429 及引用的报错标为 (measured) 却没有 raw 记录，补证据或改标。
