"""Run the full tracecheck scenario matrix against Datadog LLM Observability
(Agent Observability) over BOTH paths:
  (a) OTLP/HTTP intake (openllmetry, openinference, Anthropic native OTel, plus no-conversion control)
  (b) Native ddtrace LLMObs SDK (LLMObs.enable(agentless_enabled=True) + ddtrace-run)

Reads back every span, token metric, and estimated cost via
POST /api/v2/llm-obs/v1/spans/events/search and saves industry/datadog/raw_results.json.
"""

import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import dd_common
import mock_anthropic
import mock_gemini
import mock_openai

VENV_PY = {
    "openllmetry": "/tmp/ind-datadog-openllmetry-venv/bin/python",
    "openinference": "/tmp/ind-datadog-openinference-venv/bin/python",
    "none": "/tmp/ind-datadog-openllmetry-venv/bin/python",
    "ddtrace": "/tmp/ind-datadog-ddtrace-venv/bin/python",
}
DDTRACE_RUN = "/tmp/ind-datadog-ddtrace-venv/bin/ddtrace-run"

RUN_ID = time.strftime("%m%d%H%M%S")

# OTLP scenarios: (provider, stack, case_id, extra_flags, slug)
OTLP_SCENARIOS = [
    # --- Anthropic: openllmetry default (SDK native OTel ON -> duplicate spans) ---
    ("anthropic", "openllmetry", "create/cache_write", [], "otlp-anth-ollm-cw"),
    ("anthropic", "openllmetry", "create/cache_read", [], "otlp-anth-ollm-cr"),
    ("anthropic", "openllmetry", "create_stream/cumulative", [], "otlp-anth-ollm-stream"),
    ("anthropic", "openllmetry", "create/thinking", [], "otlp-anth-ollm-think"),
    ("anthropic", "openllmetry", "create/cache_write_1h", [], "otlp-anth-ollm-cw1h"),
    ("anthropic", "openllmetry", "create/cache_write_mixed", [], "otlp-anth-ollm-cwmix"),
    # --- Anthropic: openllmetry control (ANTHROPIC_OPEN_TELEMETRY=false) ---
    ("anthropic", "openllmetry", "create/cache_write", ["--anthropic-otel-off"], "otlp-anth-ollm-nootel-cw"),
    ("anthropic", "openllmetry", "create/cache_read", ["--anthropic-otel-off"], "otlp-anth-ollm-nootel-cr"),
    ("anthropic", "openllmetry", "create_stream/cumulative", ["--anthropic-otel-off"], "otlp-anth-ollm-nootel-stream"),
    ("anthropic", "openllmetry", "create/thinking", ["--anthropic-otel-off"], "otlp-anth-ollm-nootel-think"),
    ("anthropic", "openllmetry", "create/cache_write_1h", ["--anthropic-otel-off"], "otlp-anth-ollm-nootel-cw1h"),
    # --- Anthropic: SDK native OTel span ONLY (stack=none) ---
    ("anthropic", "none", "create/cache_write", [], "otlp-anth-sdkonly-cw"),
    ("anthropic", "none", "create/cache_read", [], "otlp-anth-sdkonly-cr"),
    ("anthropic", "none", "create/thinking", [], "otlp-anth-sdkonly-think"),
    ("anthropic", "none", "create/cache_write_1h", [], "otlp-anth-sdkonly-cw1h"),
    # --- Anthropic: openinference (5 minimal) ---
    ("anthropic", "openinference", "create/cache_write", [], "otlp-anth-oinf-cw"),
    ("anthropic", "openinference", "create/cache_read", [], "otlp-anth-oinf-cr"),
    ("anthropic", "openinference", "create_stream/cumulative", [], "otlp-anth-oinf-stream"),
    ("anthropic", "openinference", "create/thinking", [], "otlp-anth-oinf-think"),
    ("anthropic", "openinference", "create/cache_write_1h", [], "otlp-anth-oinf-cw1h"),
    # --- OpenAI: openllmetry (3 minimal + streaming_usage + responses) ---
    ("openai", "openllmetry", "chat/cached", [], "otlp-oai-ollm-cached"),
    ("openai", "openllmetry", "chat/reasoning", [], "otlp-oai-ollm-reas"),
    ("openai", "openllmetry", "chat_stream_no_usage/cached", [], "otlp-oai-ollm-nousg"),
    ("openai", "openllmetry", "chat_stream_usage/cached", [], "otlp-oai-ollm-strusg"),
    ("openai", "openllmetry", "responses/reasoning", [], "otlp-oai-ollm-respreas"),
    # --- OpenAI: openinference (3 minimal + responses) ---
    ("openai", "openinference", "chat/cached", [], "otlp-oai-oinf-cached"),
    ("openai", "openinference", "chat/reasoning", [], "otlp-oai-oinf-reas"),
    ("openai", "openinference", "chat_stream_no_usage/cached", [], "otlp-oai-oinf-nousg"),
    ("openai", "openinference", "responses/reasoning", [], "otlp-oai-oinf-respreas"),
    # --- Gemini: openinference (minimal + cached) + openllmetry ---
    ("gemini", "openinference", "generate/thinking", [], "otlp-gem-oinf-think"),
    ("gemini", "openinference", "generate/cached", [], "otlp-gem-oinf-cached"),
    ("gemini", "openllmetry", "generate/thinking", [], "otlp-gem-ollm-think"),
    ("gemini", "openllmetry", "generate/cached", [], "otlp-gem-ollm-cached"),
    # --- Control: OTLP with dd-otlp-source=llmobs ONLY (no DD-LLMObs-Enabled / dd_llmobs_enabled) ---
    ("openai", "openllmetry", "chat/cached", ["--no-conversion-flag", "--no-dd-ml-app-header"], "otlp-ctrl-no-conv-flag"),
]

# Native ddtrace scenarios: (provider, case_id, via_ddtrace_run, slug)
DDTRACE_SCENARIOS = [
    # --- Anthropic ---
    ("anthropic", "create/cache_write", False, "dd-anth-cw"),
    ("anthropic", "create/cache_read", False, "dd-anth-cr"),
    ("anthropic", "create_stream/cumulative", False, "dd-anth-stream-cum"),
    ("anthropic", "create_stream/output_only", False, "dd-anth-stream-out"),
    ("anthropic", "create/thinking", False, "dd-anth-think"),
    ("anthropic", "create/cache_write_1h", False, "dd-anth-cw1h"),
    ("anthropic", "create/cache_write_mixed", False, "dd-anth-cwmix"),
    # --- Anthropic via ddtrace-run CLI ---
    ("anthropic", "create/cache_read", True, "ddrun-anth-cr"),
    # --- OpenAI ---
    ("openai", "chat/cached", False, "dd-oai-cached"),
    ("openai", "chat/reasoning", False, "dd-oai-reas"),
    ("openai", "chat_stream_usage/cached", False, "dd-oai-strusg"),
    ("openai", "chat_stream_no_usage/cached", False, "dd-oai-nousg"),
    ("openai", "responses/cached", False, "dd-oai-respcached"),
    ("openai", "responses/reasoning", False, "dd-oai-respreas"),
    # --- Gemini ---
    ("gemini", "generate/cached", False, "dd-gem-cached"),
    ("gemini", "generate/thinking", False, "dd-gem-think"),
]


def slim_dd_span(sp: dict) -> dict:
    attrs = sp.get("attributes") or {}
    # Strip repetitive system prompt body to keep raw_results.json compact, preserve lengths
    inp = attrs.get("input") or {}
    out = attrs.get("output") or {}
    inp_summary = {
        "has_value": bool(inp.get("value")),
        "value_len": len(str(inp.get("value") or "")),
        "num_messages": len(inp.get("messages") or []),
        "roles": [m.get("role") for m in (inp.get("messages") or []) if isinstance(m, dict)],
    }
    out_summary = {
        "has_value": bool(out.get("value")),
        "value_preview": str(out.get("value") or "")[:120],
        "num_messages": len(out.get("messages") or []),
    }
    # Redact any git_repository_url tag just in case
    tags = [t for t in (attrs.get("tags") or []) if not str(t).startswith("git_repository_url:")]
    return {
        "id": sp.get("id"),
        "name": attrs.get("name"),
        "span_kind": attrs.get("span_kind"),
        "status": attrs.get("status"),
        "ml_app": attrs.get("ml_app"),
        "model_name": attrs.get("model_name"),
        "model_provider": attrs.get("model_provider"),
        "trace_id": attrs.get("trace_id"),
        "span_id": attrs.get("span_id"),
        "parent_id": attrs.get("parent_id"),
        "duration_ns": attrs.get("duration"),
        "metrics": attrs.get("metrics") or {},
        "metadata": attrs.get("metadata") or {},
        "tags": tags,
        "input_summary": inp_summary,
        "output_summary": out_summary,
    }


def main():
    secrets = dd_common.load_secrets()

    srv_a = mock_anthropic.serve(dd_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(dd_common.PORT_OPENAI)
    srv_g = mock_gemini.serve(dd_common.PORT_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    base_urls = {
        "anthropic": f"http://127.0.0.1:{dd_common.PORT_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{dd_common.PORT_OPENAI}",
        "gemini": f"http://127.0.0.1:{dd_common.PORT_GEMINI}",
    }

    runs = []

    # 1. Run OTLP scenarios first (longer ingestion delay ~3-5 min)
    t_otlp_start = time.time()
    total_otlp = len(OTLP_SCENARIOS)
    for idx, (prov, stack, case_id, extra_flags, slug) in enumerate(OTLP_SCENARIOS, 1):
        ml_app = f"tc-{RUN_ID}-{slug}"
        cmd = [
            VENV_PY[stack],
            os.path.join(HERE, "run_otlp.py"),
            prov, stack, case_id, base_urls[prov], ml_app,
            *extra_flags,
        ]
        p = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO)
        stderr_tail = p.stderr.strip()[-600:] if p.stderr else ""
        if p.returncode != 0:
            print(f"[OTLP {idx}/{total_otlp}] FAIL {slug}: rc={p.returncode} {stderr_tail}", flush=True)
            runs.append({"slug": slug, "ml_app": ml_app, "path": "otlp", "provider": prov,
                         "stack": stack, "case_id": case_id, "rc": p.returncode, "stderr": stderr_tail})
            continue
        data = json.loads(p.stdout.strip().splitlines()[-1])
        data["slug"] = slug
        data["extra_flags"] = extra_flags
        data["stderr_tail"] = stderr_tail
        runs.append(data)
        print(f"[OTLP {idx}/{total_otlp}] SENT {slug}: spans={len(data['sent_spans'])}, err={data['error']}", flush=True)
    t_otlp_done = time.time()

    # 2. Run native ddtrace scenarios
    t_dd_start = time.time()
    total_dd = len(DDTRACE_SCENARIOS)
    for idx, (prov, case_id, via_ddrun, slug) in enumerate(DDTRACE_SCENARIOS, 1):
        ml_app = f"tc-{RUN_ID}-{slug}"
        env = os.environ.copy()
        env["DD_TRACE_GIT_METADATA_ENABLED"] = "false"
        if via_ddrun:
            env["DD_LLMOBS_ENABLED"] = "1"
            env["DD_LLMOBS_AGENTLESS_ENABLED"] = "1"
            env["DD_LLMOBS_ML_APP"] = ml_app
            env["DD_API_KEY"] = secrets["DD_API_KEY"]
            env["DD_SITE"] = secrets["DD_SITE"]
            env["DD_ENV"] = "tracecheck"
            env["DD_SERVICE"] = ml_app
            cmd = [
                DDTRACE_RUN,
                VENV_PY["ddtrace"],
                os.path.join(HERE, "run_ddtrace.py"),
                prov, case_id, base_urls[prov], ml_app, "--via-ddtrace-run",
            ]
        else:
            cmd = [
                VENV_PY["ddtrace"],
                os.path.join(HERE, "run_ddtrace.py"),
                prov, case_id, base_urls[prov], ml_app,
            ]
        p = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO, env=env)
        stderr_tail = p.stderr.strip()[-600:] if p.stderr else ""
        if p.returncode != 0:
            print(f"[DD   {idx}/{total_dd}] FAIL {slug}: rc={p.returncode} {stderr_tail}", flush=True)
            runs.append({"slug": slug, "ml_app": ml_app, "path": "ddtrace-run" if via_ddrun else "ddtrace",
                         "provider": prov, "stack": "ddtrace", "case_id": case_id, "rc": p.returncode, "stderr": stderr_tail})
            continue
        data = json.loads(p.stdout.strip().splitlines()[-1])
        data["slug"] = slug
        data["stderr_tail"] = stderr_tail
        runs.append(data)
        print(f"[DD   {idx}/{total_dd}] SENT {slug}: spans={len(data['sent_spans'])}, err={data['error']}", flush=True)
    t_dd_done = time.time()

    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()

    with open(os.path.join(HERE, "raw_sent.json"), "w", encoding="utf-8") as f:
        json.dump({"run_id": RUN_ID, "runs": runs}, f, indent=2)

    # 3. Poll until ddtrace spans appear, then poll until OTLP spans appear
    # Check ddtrace sentinel (last ddtrace run) and OTLP sentinel (last non-control OTLP run)
    dd_sentinel = f"tc-{RUN_ID}-{DDTRACE_SCENARIOS[-1][3]}"
    otlp_sentinel = f"tc-{RUN_ID}-otlp-gem-ollm-cached"

    print(f"Polling for ddtrace sentinel ({dd_sentinel})...", flush=True)
    dd_delay, _, _ = dd_common.poll_until_spans(
        tags={"ml_app": dd_sentinel}, min_count=1, from_ts="now-30m", timeout_s=180, interval_s=5, secrets=secrets
    )
    dd_total_delay = round(time.time() - t_dd_done, 1)
    print(f"ddtrace sentinel visible! (~{dd_total_delay}s after last ddtrace send)", flush=True)

    print(f"Polling for OTLP sentinel ({otlp_sentinel})...", flush=True)
    otlp_poll_s, _, _ = dd_common.poll_until_spans(
        tags={"ml_app": otlp_sentinel}, min_count=1, from_ts="now-30m", timeout_s=420, interval_s=10, secrets=secrets
    )
    otlp_total_delay = round(time.time() - t_otlp_done, 1)
    print(f"OTLP sentinel visible! (~{otlp_total_delay}s after last OTLP send)", flush=True)

    # Extra 20s settle buffer so any straggler OTLP batches finish indexing
    print("Waiting 20s settle buffer before reading all ml_apps...", flush=True)
    time.sleep(20)

    # 4. Read back every ml_app individually (100% isolated)
    final_results = []
    for idx, r in enumerate(runs, 1):
        ml_app = r["ml_app"]
        st, raw_spans = dd_common.fetch_all_spans(
            from_ts="now-1h", to_ts="now", tags={"ml_app": ml_app}, secrets=secrets
        )
        slim = [slim_dd_span(sp) for sp in raw_spans]
        entry = {
            **r,
            "read_status": st,
            "stored_span_count": len(slim),
            "stored_spans": slim,
        }
        final_results.append(entry)
        # Concise live summary
        costs = [round((s["metrics"].get("estimated_total_cost") or 0) / 1e9, 6) for s in slim]
        in_toks = [s["metrics"].get("input_tokens") for s in slim]
        out_toks = [s["metrics"].get("output_tokens") for s in slim]
        print(
            f"[{idx:02d}/{len(runs)}] {r['slug']:30s} sent={len(r.get('sent_spans', []))} "
            f"stored={len(slim)} in={in_toks} out={out_toks} cost={costs}",
            flush=True,
        )

    out_path = os.path.join(HERE, "raw_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "run_id": RUN_ID,
                "dd_ingestion_delay_s": dd_total_delay,
                "otlp_ingestion_delay_s": otlp_total_delay,
                "total_scenarios": len(final_results),
                "total_sent_spans": sum(len(r.get("sent_spans", [])) for r in final_results),
                "total_stored_spans": sum(r.get("stored_span_count", 0) for r in final_results),
                "results": final_results,
            },
            f,
            indent=2,
        )
    print(f"Saved {out_path}", flush=True)


if __name__ == "__main__":
    main()
