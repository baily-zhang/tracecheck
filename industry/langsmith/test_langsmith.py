"""Run the full tracecheck scenario matrix against LangSmith Cloud (OTLP + native SDK wrappers).

Starts local mocks on ports 46011-46013, sends minimal OTLP scenarios (openllmetry,
openinference, anthropic-native) and native SDK wrapper scenarios (wrap_anthropic,
wrap_openai, wrap_gemini), then reads back all stored runs, token breakdowns, and
computed costs via the langsmith Client API.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
for p in (HERE, REPO):
    if p not in sys.path:
        sys.path.insert(0, p)

import ls_common
import mock_anthropic
import mock_gemini
import mock_openai

VENV_PY = {
    "openllmetry": "/tmp/ind-langsmith-openllmetry-venv/bin/python",
    "openinference": "/tmp/ind-langsmith-openinference-venv/bin/python",
    "anthropic-native": "/tmp/ind-langsmith-sdk-venv/bin/python",
    "sdk": "/tmp/ind-langsmith-sdk-venv/bin/python",
}

RUN_ID = time.strftime("%m%d%H%M%S")
PROJECT = ls_common.DEFAULT_PROJECT

# OTLP scenarios: (provider, stack, case_id, anthropic_otel_off, slug)
OTLP_SCENARIOS = [
    # --- Anthropic: openllmetry (5 minimal, default SDK tracing ON) ---
    ("anthropic", "openllmetry", "create/cache_write", False, "anth-ollm-cw"),
    ("anthropic", "openllmetry", "create/cache_read", False, "anth-ollm-cr"),
    ("anthropic", "openllmetry", "create_stream/cumulative", False, "anth-ollm-stream"),
    ("anthropic", "openllmetry", "create/thinking", False, "anth-ollm-think"),
    ("anthropic", "openllmetry", "create/cache_write_1h", False, "anth-ollm-cw1h"),
    # --- Anthropic: openllmetry control with ANTHROPIC_OPEN_TELEMETRY=false ---
    ("anthropic", "openllmetry", "create/cache_write", True, "anth-ollm-nootel-cw"),
    ("anthropic", "openllmetry", "create/cache_write_1h", True, "anth-ollm-nootel-cw1h"),
    # --- Anthropic: native SDK built-in OTel only ---
    ("anthropic", "anthropic-native", "create/cache_write_1h", False, "anth-native-cw1h"),
    # --- Anthropic: openinference (5 minimal) ---
    ("anthropic", "openinference", "create/cache_write", False, "anth-oinf-cw"),
    ("anthropic", "openinference", "create/cache_read", False, "anth-oinf-cr"),
    ("anthropic", "openinference", "create_stream/cumulative", False, "anth-oinf-stream"),
    ("anthropic", "openinference", "create/thinking", False, "anth-oinf-think"),
    ("anthropic", "openinference", "create/cache_write_1h", False, "anth-oinf-cw1h"),
    # --- OpenAI: openllmetry (3 minimal + stream with usage) ---
    ("openai", "openllmetry", "chat/cached", False, "oai-ollm-cached"),
    ("openai", "openllmetry", "chat/reasoning", False, "oai-ollm-reas"),
    ("openai", "openllmetry", "chat_stream_no_usage/cached", False, "oai-ollm-nousg"),
    ("openai", "openllmetry", "chat_stream_usage/cached", False, "oai-ollm-strusg"),
    # --- OpenAI: openinference (3 minimal) ---
    ("openai", "openinference", "chat/cached", False, "oai-oinf-cached"),
    ("openai", "openinference", "chat/reasoning", False, "oai-oinf-reas"),
    ("openai", "openinference", "chat_stream_no_usage/cached", False, "oai-oinf-nousg"),
    # --- Gemini: openinference (minimal + cached) & openllmetry ---
    ("gemini", "openinference", "generate/thinking", False, "gem-oinf-think"),
    ("gemini", "openinference", "generate/cached", False, "gem-oinf-cached"),
    ("gemini", "openllmetry", "generate/thinking", False, "gem-ollm-think"),
]

# Native SDK wrapper scenarios: (provider, case_id, slug)
SDK_SCENARIOS = [
    # --- wrap_anthropic ---
    ("anthropic", "create/cache_write", "wrap-anth-cw"),
    ("anthropic", "create/cache_read", "wrap-anth-cr"),
    ("anthropic", "create_stream/cumulative", "wrap-anth-stream-cum"),
    ("anthropic", "create_stream/output_only", "wrap-anth-stream-out"),
    ("anthropic", "create/thinking", "wrap-anth-think"),
    ("anthropic", "create/cache_write_1h", "wrap-anth-cw1h"),
    ("anthropic", "create/cache_write_mixed", "wrap-anth-cwmix"),
    # --- wrap_openai ---
    ("openai", "chat/cached", "wrap-oai-cached"),
    ("openai", "chat/reasoning", "wrap-oai-reas"),
    ("openai", "chat_stream_no_usage/cached", "wrap-oai-nousg"),
    ("openai", "chat_stream_usage/cached", "wrap-oai-strusg"),
    ("openai", "responses/cached", "wrap-oai-respcached"),
    ("openai", "responses/reasoning", "wrap-oai-respreas"),
    ("openai", "responses_stream/reasoning", "wrap-oai-respstreamreas"),
    # --- wrap_gemini ---
    ("gemini", "generate/cached", "wrap-gem-cached"),
    ("gemini", "generate/thinking", "wrap-gem-think"),
    ("gemini", "stream/thinking", "wrap-gem-streamthink"),
]


def main():
    srv_a = mock_anthropic.serve(ls_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(ls_common.PORT_OPENAI)
    srv_g = mock_gemini.serve(ls_common.PORT_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    base_urls = {
        "anthropic": f"http://127.0.0.1:{ls_common.PORT_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{ls_common.PORT_OPENAI}",
        "gemini": f"http://127.0.0.1:{ls_common.PORT_GEMINI}",
    }

    start_dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=5)
    sent_records = []

    total = len(OTLP_SCENARIOS) + len(SDK_SCENARIOS)
    idx = 0

    for prov, stack, case_id, anth_off, slug in OTLP_SCENARIOS:
        idx += 1
        full_slug = f"ls-{RUN_ID}-{slug}"
        cmd = [
            VENV_PY[stack],
            os.path.join(HERE, "run_one_otlp.py"),
            prov, stack, case_id, base_urls[prov], full_slug,
            "--project", PROJECT,
        ]
        if anth_off:
            cmd.append("--anthropic-otel-off")
        p = subprocess.run(cmd, capture_output=True, text=True)
        stderr_tail = p.stderr.strip()[-600:] if p.stderr else ""
        if p.returncode != 0:
            print(f"[{idx}/{total}] FAIL OTLP {full_slug}: rc={p.returncode} {stderr_tail}", flush=True)
            sent_records.append({
                "mode": "otlp", "provider": prov, "stack": stack, "case_id": case_id,
                "service_name": full_slug, "slug": slug, "rc": p.returncode, "stderr_tail": stderr_tail,
            })
            continue
        data = json.loads(p.stdout.strip().splitlines()[-1])
        data["slug"] = slug
        data["full_slug"] = full_slug
        data["stderr_tail"] = stderr_tail
        sent_records.append(data)
        print(f"[{idx}/{total}] SENT OTLP {full_slug}: spans={len(data['sent_spans'])}, err={data['error']}", flush=True)

    for prov, case_id, slug in SDK_SCENARIOS:
        idx += 1
        full_slug = f"ls-{RUN_ID}-{slug}"
        cmd = [
            VENV_PY["sdk"],
            os.path.join(HERE, "run_one_sdk.py"),
            prov, case_id, base_urls[prov], full_slug,
            "--project", PROJECT,
        ]
        p = subprocess.run(cmd, capture_output=True, text=True)
        stderr_tail = p.stderr.strip()[-600:] if p.stderr else ""
        if p.returncode != 0:
            print(f"[{idx}/{total}] FAIL SDK {full_slug}: rc={p.returncode} {stderr_tail}", flush=True)
            sent_records.append({
                "mode": "sdk_wrapper", "provider": prov, "stack": f"wrap_{prov}", "case_id": case_id,
                "slug": slug, "full_slug": full_slug, "rc": p.returncode, "stderr_tail": stderr_tail,
            })
            continue
        data = json.loads(p.stdout.strip().splitlines()[-1])
        data["slug"] = slug
        data["full_slug"] = full_slug
        data["stderr_tail"] = stderr_tail
        sent_records.append(data)
        print(f"[{idx}/{total}] SENT SDK  {full_slug}: err={data['error']}", flush=True)

    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()

    with open(os.path.join(HERE, "raw_sent.json"), "w", encoding="utf-8") as f:
        json.dump({"run_id": RUN_ID, "start_time_utc": start_dt.isoformat(), "records": sent_records}, f, indent=2)

    print("Waiting 20s for LangSmith ingestion and async cost calculation...", flush=True)
    time.sleep(20)

    # Read back all runs via langsmith Client API
    client = ls_common.make_client()
    runs_raw = list(client.list_runs(project_name=PROJECT, start_time=start_dt))
    print(f"Read back {len(runs_raw)} runs from project '{PROJECT}' since {start_dt.isoformat()}", flush=True)

    runs_sanitized = [ls_common.sanitize_run(r) for r in runs_raw]

    # Index runs for matching:
    # 1. By trace_id hex (without hyphens) for OTLP spans
    # 2. By service.name in metadata for OTLP spans
    # 3. By tag / metadata.tracecheck_slug for SDK wrapper runs
    by_trace_hex: dict[str, list[dict]] = {}
    by_service_name: dict[str, list[dict]] = {}
    by_slug: dict[str, list[dict]] = {}

    for r in runs_sanitized:
        tid = (r.get("trace_id") or "").replace("-", "").lower()
        if tid:
            by_trace_hex.setdefault(tid, []).append(r)
        meta = r.get("metadata") or {}
        otel_tid = meta.get("OTEL_TRACE_ID")
        if isinstance(otel_tid, str):
            by_trace_hex.setdefault(otel_tid.lower(), []).append(r)
        sname = meta.get("otel.resource.service.name") or meta.get("service.name") or meta.get("service_name")
        if isinstance(sname, str):
            by_service_name.setdefault(sname, []).append(r)
        tslug = meta.get("tracecheck_slug")
        if isinstance(tslug, str):
            by_slug.setdefault(tslug, []).append(r)
        for tag in r.get("tags") or []:
            if tag.startswith(f"ls-{RUN_ID}-"):
                by_slug.setdefault(tag, []).append(r)

    matched_run_ids = set()
    final_results = []
    for rec in sent_records:
        full_slug = rec.get("full_slug") or rec.get("service_name")
        matched = []
        seen_ids = set()

        def add_runs(candidates):
            for c in candidates:
                rid = c.get("run_id")
                if rid not in seen_ids:
                    seen_ids.add(rid)
                    matched.append(c)
                    matched_run_ids.add(rid)

        if rec.get("mode") == "otlp":
            for sp in rec.get("sent_spans", []):
                add_runs(by_trace_hex.get(sp["trace_id"].lower(), []))
            if full_slug:
                add_runs(by_service_name.get(full_slug, []))
        else:
            if full_slug:
                add_runs(by_slug.get(full_slug, []))

        entry = {
            **rec,
            "stored_runs": matched,
        }
        final_results.append(entry)
        tot_cost = sum((m.get("total_cost") or 0.0) for m in matched)
        tot_in = sum((m.get("prompt_tokens") or 0) for m in matched)
        tot_out = sum((m.get("completion_tokens") or 0) for m in matched)
        print(
            f"MATCH {full_slug:36s} runs={len(matched)} in={tot_in:5d} out={tot_out:4d} cost=${tot_cost:.6f}",
            flush=True,
        )

    unmatched = [r for r in runs_sanitized if r.get("run_id") not in matched_run_ids]
    print(f"Unmatched runs in window: {len(unmatched)}", flush=True)

    out_path = os.path.join(HERE, "raw_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "run_id": RUN_ID,
                "project": PROJECT,
                "start_time_utc": start_dt.isoformat(),
                "total_runs_read": len(runs_sanitized),
                "results": final_results,
                "unmatched_runs": unmatched,
            },
            f,
            indent=2,
        )
    print(f"Saved {out_path}", flush=True)


if __name__ == "__main__":
    main()
