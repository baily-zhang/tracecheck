English | [中文](CHANGES2.zh-CN.md)

# Grafana Cloud Agent Observability Second-Review Revision Checklist (CHANGES2)

Applied fixes from [`REVIEW2.md`](REVIEW2.md) item by item to [`README_SECTION.md`](README_SECTION.md) (R1–R9) and [`RESULT.md`](RESULT.md) (X1–X3). Per task scope, only those two files were edited; `test_matrix.py`, `CHANGES.md`, and all other files were left untouched. No external services called; no git commits made.

## 1. README_SECTION.md (R1–R9)

| ID | Applied? | Updated Line(s) | Notes / Reason If Not Applied As-Is |
|---|---|---|---|
| R1 | Applied | Line 5 | Replaced verbatim with review text (marking `generations:export` 401 as an unarchived, unverified runtime observation). |
| R2 | Applied | Line 5 | Replaced both passages verbatim: separated review-measured values from official-doc hard limit, updated total count to ~83 (~0.28%), and labeled no-charge as inferred. |
| R3 | Applied | Line 18 | Replaced verbatim with `8 with usage (1 \`chat_stream_no_usage\` has no usage)` and `**0×** (8 scenarios)`. |
| R4 | Applied | Line 19 | Replaced verbatim with `\`agento11y==0.23.0\` SDK (OTel span + record=true, \`events\` only)`. |
| R5 | Applied | Lines 23, 25 | Replaced both passages verbatim, specifying `2.0000×` for synthetic probes and OpenLLMetry dual-root and `1.9526×–2.0000×` for OpenLIT parent-child. |
| R6 | Applied | Line 26 | Replaced verbatim, distinguishing single-span paths (`$0.008901`, `0.6755×`) from dual-span paths (e.g., default OpenLLMetry `$0.017802`, `1.3511×`). |
| R7 | Applied | Lines 16, 17 | Replaced both verdict columns verbatim with `✅ / ❌`. |
| R8 | Applied | Line 40 | Replaced duplicate-span and 1h cache-write wording in English index #36 verbatim. |
| R9 | Applied | Line 41 | Replaced `0 tokens / 0 cost` scope wording in English index #37 verbatim. |

## 2. RESULT.md (X1–X3)

| ID | Applied? | Updated Line(s) | Notes / Reason If Not Applied As-Is |
|---|---|---|---|
| X1 | Applied | Line 202 | Replaced verbatim: labeled `agento11y` path as `agento11y SDK (OTel span + record=true)` and distinguished single-span (`$0.008901`) from dual-span (`$0.017802`, `1.3511×`). |
| X2 | Applied | Line 26 | Replaced verbatim: distinguished `included_usage = 30000` (original runtime readback re-verified in review) from `org_info` and three overage metrics (first measured in review). |
| X3 | Partially applied (all `RESULT.md` edits applied; `test_matrix.py` untouched) | Line 267; lines 293–295; lines 298–303 (inserted line 299) | 1. **X3-1 (`RESULT.md`) applied**: inserted `--with anthropic==1.17.0 --with openai==2.54.0 --with google-genai==1.75.0 \` at line 299 (between `uv run --no-project \` and `--with agento11y==0.23.0 …`).<br>2. **X3-1 (`test_matrix.py`) not applied**: **Reason** — the task strictly limited edits to `README_SECTION.md` and `RESULT.md`, so `STACK_UV_PKGS["agento11y"]` on line 52 of `test_matrix.py` was not modified.<br>3. **X3-2 (`RESULT.md`) applied**: changed line 293 to single-scenario command `.venv-ao-openlit/bin/python industry/grafana-agent-o11y/run_one.py anthropic openlit create/cache_write http://127.0.0.1:46011 ao-manual-olit`, and added a separate commented full-matrix command on lines 294–295 (`AGENTO11Y_OPENLIT_PYTHON=.venv-ao-openlit/bin/python python3 industry/grafana-agent-o11y/test_matrix.py`) noting it writes ~65 generations to the configured Grafana Cloud stack.<br>4. **X3-3 (`RESULT.md`) applied**: replaced line 267 verbatim with instructions to start the three root mock scripts on ports 46011/46012/46013 beforehand. |

## 3. Out-of-Scope Untouched Items

- Edits to `CHANGES.md` in `REVIEW2.md` Section 3 and non-blocking suggestions in Section 4 were outside this task's scope (limited to applying R1–R9 and X1–X3 to `README_SECTION.md` and `RESULT.md` and creating this file), so they were not changed.
