[English](REVIEW2.md) | 中文

VERDICT: FIX

二审日期：2026-12-01。方式：只读核对 `REVIEW.md`、`CHANGES.md`、`RESULT.md`、`README_SECTION.md`、`raw_results.json`、`ao_common.py`、`run_one.py`、`test_matrix.py`、`VERIFY-fable.md`、`verify_fable/`，以及根 `README.md` 的索引表（#14/#18/#19/#25/#29/#35）。没有调用外部服务，没有改任何已有文件，只新建了本文件。

## 总体结论

- REVIEW 的 M1、M3、M4、M5、M6、M7、M9 在 RESULT.md 里已经按意见改好。M2、M8 主体改好了，但第 202 行漏改了一句，见 X1。M10 只改了一半，见 X3。
- `raw_results.json` 的 47 个场景、10 个探针成本，Tempo 存入数（全部 = 发送数），span 总数 63 + 12 = 75（加冒烟 = 76），合格数 65，都和 RESULT 表一致。README_SECTION 里的每个美元数和倍率（`$0.008901`、`$0.017802`、`$0.017691`、`$0.008790`、`$0.002464`、`$0.003348`、`$0.009150`、`$0.005499`、`$0.002750`、`$0.013176`，以及 0.6755×、−32.45%、1.643×、0.3005×、−69.95%、1.9875×、0.9875×）我逐个和 raw 对过，都对得上。
- 泄露检查：所有文件里都没有令牌（`glc_`/`glsa_`/`eyJ`/`Bearer`/`Basic` 后面跟真实值的情况都是 0），没有 `/Users/…` 这类本机绝对路径，5 处 `stderr_tail` 已改为仓库相对路径，`org_id`/`stack_id`/`id` 都换成了占位符，`verify_fable/` 里也全是 `<x>`。保留的区域名 `prod-ca-east-0` 是 REVIEW 认可过的。README_SECTION 里没有任何路径或令牌。
- README_SECTION 没有收录 REVIEW 禁止对外的内容（"官方 SDK 自身也中招"、`60.78`、403/`plugin.json`、`module.js`、正文存进 Agent Observability 等都不在里面）。但还有以下问题：一条未存档的运行时观察写成了事实；用量合计数已经过时；"推论"被写成了实测；有 3 处数字结论的适用范围说大了；英文索引有两处措辞不准。

---

## 一、README_SECTION.md 必须修改

### R1. 未存档的运行时观察写成了事实（第 5 行）
`sigil:write`/401 是 REVIEW M7 列出的"未存档、未复核"项，RESULT 第 62、231 行也是这么标注的。
- 原文：`因 OTLP 令牌不具备 \`sigil:write\`，服务端计价实测全部经由 OTLP/HTTP + \`agento11y.record=true\` 入口`
- 改后：`本次服务端计价实测全部经由 OTLP/HTTP + \`agento11y.record=true\` 入口（未走 SDK 原生 \`generations:export\`：运行时观察到 OTLP 令牌调用该端点返回 401 \`invalid scope requested\`，该响应未存档、未经审核复核）`

### R2. 用量合计数过时；文档内容混进了"实测"；"推论"写成了实测（第 5 行）
`VERIFY-fable.md` 的第三方复核又发了 13 个带 `gen_ai.*` 的 span（最多 13 条 generation），README 写的"合计"没算进去。"30,000 硬上限、不可加购"来自文档，不是 `org_info` 的实测值。RESULT 第 27 行把"不会产生费用"标成了**推论**。
- 原文：`（实测 \`grafanacloud_org_info\` 标签 \`org_grafana_cloud="free"\`、\`org_contract_type="none"\`，包含 30,000 generations/月硬上限、不可加购，\`grafanacloud_org_total_overage = 0\`）`
- 改后：`（审核实测 \`grafanacloud_org_info\` 标签 \`org_grafana_cloud="free"\`、\`org_contract_type="none"\`，\`grafanacloud_org_agent_o11y_generations_included_usage = 30000\`，\`grafanacloud_org_total_overage = 0\`；官方文档：Free 计划 generation 额度为硬上限、不能加购）`
- 原文：`原测试约 65 条合格 generation 加审核复跑约 5 条，合计约占月额度的 0.23%，未产生任何费用。`
- 改后：`原测试 65 条合格 span、审核复跑约 5 条、第三方复核最多 13 条，合计约 83 条，约占月额度的 0.28%；overage 实测为 0，按文档硬上限推论不会产生费用。`

### R3. OpenInference 行的"真值成本"说大了（第 18 行）
9 组里的 `oai-oinf-nousg`（`chat_stream_no_usage`）本身就没有 usage（RESULT 第 152 行真值是 N/A），不能算作"有 usage、0×"。
- 原文：`| 全三家 9 组场景 | OpenInference（已设 \`agento11y.record=true\`） | **0 条序列** | 有 usage | **0×** |`
- 改后：`| 全三家 9 组场景 | OpenInference（已设 \`agento11y.record=true\`） | **0 条序列** | 其中 8 组有 usage（另 1 组 \`chat_stream_no_usage\` 本身无 usage） | **0×**（8 组） |`

### R4. SDK 行没有带上 M2 要求的路径说明（第 19 行）
这一行的"0 条序列"也是通过 OTel span + 资源级 `record=true` 这条非文档路径测出来的。
- 原文：`| \`agento11y==0.23.0\` SDK（仅传 \`events\`） |`
- 改后：`| \`agento11y==0.23.0\` SDK（OTel span + record=true，仅传 \`events\`） |`

### R5. "精确翻倍"把 OpenLIT 也算进去了（第 23、25 行）
OpenLIT 父子组合实测是 1.9526×–2.0000×（cw 1.9875×），只有 OpenLLMetry 双根和两个合成探针是精确的 2.0000×。`VERIFY-fable.md` 也专门提醒过这一点。
- 第 23 行原文：`但对父子与双根重复 span 不去重（2× 成本）`
- 改后：`但对父子与双根重复 span 不去重（约 2× 成本；合成探针精确 2.0000×）`
- 第 25 行原文：`服务端不去重，成本精确翻倍（**2.0000×**；`
- 改后：`服务端不去重，成本约翻倍（合成探针与 OpenLLMetry 双根为 **2.0000×**，OpenLIT 父子因自身 #18 扣零为 **1.9526×–2.0000×**；`

### R6. "所有 1h 场景均计为 $0.008901"不对（第 26 行）
双 span 的 1h 场景，`anth-ollm-cw1h` 和 `anth-aosdk-cw1h` 实测是 `$0.017802`，`anth-olit-cw1h` 是 `$0.017691`；OpenInference 是 0。
- 原文：`所有 1h 场景均按 \`$3.75/M\` 计为 \`$0.008901\`（真值 \`$0.013176\`，**0.6755×**）。`
- 改后：`每条 span 的 1h 缓存写入都按 5m 单价 \`$3.75/M\` 计价：单 span 路径（\`sdk_only\`、OpenLLMetry 关 SDK、探针 \`probe-anth-1h-ttl\`）计为 \`$0.008901\`（真值 \`$0.013176\`，**0.6755×**）；双 span 路径再叠加 2× 重复（如 OpenLLMetry 默认 \`$0.017802\`，1.3511×）。`

### R7. 结论列的符号和 RESULT 不一致（第 16、17 行）
RESULT 第 155、167 行把 OpenLIT 标为 ❌，README 只写了 ✅。
- 第 16 行原文：`| ✅ 服务端不自行估算；但照单全收 OpenLIT 伪造值（#19） |`
- 改后：`| ✅ / ❌ 服务端不自行估算；但照单全收 OpenLIT 伪造值（#19） |`
- 第 17 行原文：`| ✅ OpenLLMetry 精确；OpenLIT 漏计 thoughts（#25，少算 69.95%） |`
- 改后：`| ✅ / ❌ OpenLLMetry 精确；OpenLIT 漏计 thoughts（#25，少算 69.95%） |`

### R8. 英文索引 #36（第 40 行）："documented"和"2×"都说过头了
文档只提醒"可能产生重复记录"，没有说会按 2× 计费。2× 是实测结果，而且 OpenLIT 的组合不是整 2×。
- 原文：`but duplicate opt-in spans (parent-child or dual-root, e.g. Anthropic SDK + OpenLLMetry/OpenLIT) bill 2× (documented), 1h cache writes bill at the 5m rate (−32.45%, ignoring SDK private 1h attributes)`
- 改后：`but duplicate opt-in spans (parent-child or dual-root, e.g. Anthropic SDK + OpenLLMetry/OpenLIT) are not deduplicated and bill ~2× (exactly 2.0000× in synthetic probes; docs warn duplicate opt-in creates duplicate records), 1h cache writes are priced at the 5m rate per span (−32.45% on single-span paths, ignoring SDK private 1h attributes)`

### R9. 英文索引 #37（第 41 行）："0 cost"的适用范围说大了
Anthropic 那个场景（`anth-aosdk-streamevt`）里，服务端仍按 Anthropic SDK 原生 span 计了 `$0.002587`；只有 SDK 自己的 span 和 `Generation` 是 0。
- 原文：`drop all usage (0 tokens, 0 cost) when given only \`events\` without \`final_response\``
- 改后：`drop all usage (0 tokens in the captured \`Generation\` and on the SDK's own span; 0 cost series in the OpenAI case) when given only \`events\` without \`final_response\``

---

## 二、RESULT.md 必须修改

### X1. 第 202 行：M2/M8 漏改的一句（数字也不对）
`anth-ollm-cw1h` 和 `anth-aosdk-cw1h` 实测是 `$0.017802`，不是 `$0.008901`。"`agento11y` 原生 SDK"这个说法也和 M2 冲突：走的是 OTel span 路径，不是原生路径。
- 原文：`无论经 \`openllmetry\`、\`anthropic\` SDK 原生 span（带私有字段 \`anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900\`）、合成探针 \`probe-anth-1h-ttl\`，还是 \`agento11y\` 原生 SDK，1 小时缓存写入均计为 **\`$0.008901\`**（真值 \`$0.013176\`，**0.6755×**，少算 **32.45%**）。`
- 改后：`无论经 \`openllmetry\`、\`anthropic\` SDK 原生 span（带私有字段 \`anthropic.usage.cache_creation.ephemeral_1h_input_tokens=1900\`）、合成探针 \`probe-anth-1h-ttl\`，还是 \`agento11y SDK（OTel span + record=true）\`，每条 span 的 1 小时缓存写入都按 5m 价计；单 span 路径计为 **\`$0.008901\`**（真值 \`$0.013176\`，**0.6755×**，少算 **32.45%**），双 span 路径（OpenLLMetry 默认、agento11y SDK）因重复计费为 \`$0.017802\`（1.3511×）。`

### X2. 第 26 行：数据来源写错了
`org_info`、三个 overage 是审核**第一次**实测的，原测试没有查过，不能叫"复核"；只有 `30000` 是原测试读过但没存档的值。
- 原文：`- **用户实例实测确认（实测；由独立审核复核确认，原 \`raw_results.json\` 未存档）**：`
- 改后：`- **用户实例实测确认（实测；\`included_usage = 30000\` 为原测试运行时读回、未存档，经审核复核；\`org_info\` 与三项 overage 由审核首次实测，均未存档于 \`raw_results.json\`）**：`

### X3. 第 6 节复现命令：M10 只完成了一半
1. agento11y 栈没有钉住 provider SDK 版本：RESULT 第 297–301 行，以及 `test_matrix.py` 里 `STACK_UV_PKGS["agento11y"]`，都没有钉 `anthropic`/`openai`/`google-genai`，会解析到 `<2`/`<3` 范围内最新的版本，不一定是原测试用的 `1.17.0`/`2.54.0`/`1.75.0`。这和第 267 行"与原测试包版本完全一致"的说法矛盾。
   - RESULT 第 297–299 行原文：`uv run --no-project \` / `--with agento11y==0.23.0 --with agento11y-anthropic==0.23.0 \`
   - 改后：在 `--with agento11y==0.23.0 …` 之前插一行 `--with anthropic==1.17.0 --with openai==2.54.0 --with google-genai==1.75.0 \`；`test_matrix.py` 的 `"agento11y": OTEL_BASE_PKGS + [` 改为 `"agento11y": ["anthropic==1.17.0", "openai==2.54.0", "google-genai==1.75.0"] + OTEL_BASE_PKGS + [`。
2. OpenLIT 这一段标题写的是"单个场景"，实际跑的是整个矩阵（会再写入约 65 条 generation）：
   - 原文：`AGENTO11Y_OPENLIT_PYTHON=.venv-ao-openlit/bin/python \` / `python3 industry/grafana-agent-o11y/test_matrix.py`
   - 改后：`.venv-ao-openlit/bin/python industry/grafana-agent-o11y/run_one.py anthropic openlit create/cache_write http://127.0.0.1:46011 ao-manual-olit`（如要跑全矩阵，就另起一行写明 `AGENTO11Y_OPENLIT_PYTHON=… python3 …/test_matrix.py`，并注明会写入约 65 条 generation）
3. 单场景命令没有说明要先启动 mock：只有 `test_matrix.py` 会自动调用 `mock_*.serve()`，`run_one.py` 本身不会起 mock。
   - 第 267 行原文：`4. 如需单独按各栈复现单个场景（与原测试包版本完全一致）：`
   - 改后：`4. 如需单独按各栈复现单个场景（与原测试包版本一致；须先在本机 46011/46012/46013 启动仓库根目录的 \`mock_anthropic.py\` / \`mock_openai.py\` / \`mock_gemini.py\`，\`test_matrix.py\` 会自动启动，\`run_one.py\` 不会）：`

---

## 三、CHANGES.md 必须修改（和实际不符）

- 第 18 行 M10：`（精确钉住原测试包版本）` 不对，agento11y 栈没有钉住 provider SDK。按 X3 修完后改为"已钉住全部栈的包版本（含 agento11y 栈的 `anthropic==1.17.0`/`openai==2.54.0`/`google-genai==1.75.0`）"。
- 第 22 行：`（剔除所有未存档/未复核项及推测项）` 不对，README 第 5 行还留着未存档的 `sigil:write`。按 R1 修完后再这样写，或者改为"未存档项仅以'运行时观察，未存档'的标注出现"。
- 补一行：把本次 R1–R9、X1–X3 的修改加进清单。

---

## 四、建议（不阻塞）

- README 第 3 行 `在本地自托管 15 款服务（#24–#35）`：根 README 的说法是"可本地自托管或本地运行的 15 款"，建议照抄。
- README 第 30 行标题 `（Responses 会提取）`：这一点只有源码依据，没有实测。建议写成 `（源码显示 Responses 流会提取）`。
- README 第 31 行 `（须通过 \`messages.stream(...).get_final_message()\` 填入 \`final_response\` 规避）`：RESULT 原文是"可规避"，建议把"须"改成"可"。
