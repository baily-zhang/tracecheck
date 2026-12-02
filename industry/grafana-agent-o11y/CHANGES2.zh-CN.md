[English](CHANGES2.md) | 中文

# Grafana Cloud Agent Observability 二审修改清单（CHANGES2）

依据 [`REVIEW2.md`](REVIEW2.md) 对 [`README_SECTION.md`](README_SECTION.md)（R1–R9）与 [`RESULT.md`](RESULT.md)（X1–X3）逐条执行修改；按任务限定仅修改上述两个文件，未改动 `test_matrix.py`、`CHANGES.md` 及其他文件，未调用外部服务，未提交 git。

## 一、README_SECTION.md（R1–R9）

| 编号 | 是否已改 | 改后文本所在行号 | 说明 / 无法照改原因 |
|---|---|---|---|
| R1 | 已改 | 第 5 行 | 已逐字替换为审核意见给出的“改后”文本（标注 `generations:export` 401 为未存档、未经审核复核的运行时观察）。 |
| R2 | 已改 | 第 5 行 | 两处均已逐字替换：区分审核实测项与官方文档硬上限，并更新合计数为约 83 条（约 0.28%）、将不产生费用标为推论。 |
| R3 | 已改 | 第 18 行 | 已逐字替换为 `其中 8 组有 usage（另 1 组 \`chat_stream_no_usage\` 本身无 usage）` 与 `**0×**（8 组）`。 |
| R4 | 已改 | 第 19 行 | 已逐字替换为 `\`agento11y==0.23.0\` SDK（OTel span + record=true，仅传 \`events\`）`。 |
| R5 | 已改 | 第 23 行、第 25 行 | 两处均已逐字替换，明确合成探针与 OpenLLMetry 双根为 `2.0000×`，OpenLIT 父子为 `1.9526×–2.0000×`。 |
| R6 | 已改 | 第 26 行 | 已逐字替换，区分单 span 路径（`$0.008901`，`0.6755×`）与双 span 路径（如 OpenLLMetry 默认 `$0.017802`，`1.3511×`）。 |
| R7 | 已改 | 第 16 行、第 17 行 | 两处结论列均已逐字替换为 `✅ / ❌`。 |
| R8 | 已改 | 第 40 行 | 已逐字替换英文索引 #36 的重复 span 与 1h 缓存写入措辞。 |
| R9 | 已改 | 第 41 行 | 已逐字替换英文索引 #37 的 `0 tokens / 0 cost` 适用范围措辞。 |

## 二、RESULT.md（X1–X3）

| 编号 | 是否已改 | 改后文本所在行号 | 说明 / 无法照改原因 |
|---|---|---|---|
| X1 | 已改 | 第 202 行 | 已逐字替换，将 `agento11y` 路径标为 `agento11y SDK（OTel span + record=true）`，并区分单 span（`$0.008901`）与双 span（`$0.017802`，`1.3511×`）。 |
| X2 | 已改 | 第 26 行 | 已逐字替换，区分原测试读回经审核复核的 `included_usage = 30000` 与审核首次实测的 `org_info` 及三项 overage。 |
| X3 | 部分已改（`RESULT.md` 全部已改；`test_matrix.py` 未改） | 第 267 行；第 293–295 行；第 298–303 行（新增行在第 299 行） | 1. **X3-1（`RESULT.md`）已改**：在第 299 行（`uv run --no-project \` 与 `--with agento11y==0.23.0 …` 之间）插入 `--with anthropic==1.17.0 --with openai==2.54.0 --with google-genai==1.75.0 \`。<br>2. **X3-1（`test_matrix.py`）未改**：**无法照改原因**——本次任务明确限定“只改 `README_SECTION.md` 和 `RESULT.md` 这两个文件”，因此未修改 `test_matrix.py` 第 52 行的 `STACK_UV_PKGS["agento11y"]`。<br>3. **X3-2（`RESULT.md`）已改**：第 293 行改为单场景命令 `.venv-ao-openlit/bin/python industry/grafana-agent-o11y/run_one.py anthropic openlit create/cache_write http://127.0.0.1:46011 ao-manual-olit`，并在第 294–295 行另起注释写明全矩阵命令 `AGENTO11Y_OPENLIT_PYTHON=.venv-ao-openlit/bin/python python3 industry/grafana-agent-o11y/test_matrix.py` 及“会向配置的 Grafana Cloud 写入约 65 条 generation”。<br>4. **X3-3（`RESULT.md`）已改**：第 267 行已逐字替换，补全在 46011/46012/46013 启动根目录三个 mock 脚本的前置说明。 |

## 三、范围外未改动项备注

- `REVIEW2.md` 第三节涉及的 `CHANGES.md` 修改，以及第四节不阻塞建议，均不在本次指令范围内（指令限定仅按 R1–R9、X1–X3 修改 `README_SECTION.md` 与 `RESULT.md` 并新建本文件），故均未改动。
