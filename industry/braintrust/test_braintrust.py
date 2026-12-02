"""Run the full tracecheck scenario matrix against Braintrust Cloud (OTLP + Native Python SDK).

Mocks run locally on assigned exclusive ports 46051-46053.
Only telemetry goes to Braintrust Cloud (project_name: tracecheck).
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

import bt_common
import mock_anthropic
import mock_gemini
import mock_openai

VENV_PY = {
    "openllmetry": "/tmp/ind-braintrust-openllmetry-venv/bin/python",
    "openinference": "/tmp/ind-braintrust-openinference-venv/bin/python",
    "openlit": "/tmp/ind-braintrust-openlit-venv/bin/python",
    "sdk_only": "/tmp/ind-braintrust-openllmetry-venv/bin/python",
    "native_sdk": "/tmp/ind-braintrust-sdk-venv/bin/python",
}

RUN_ID = time.strftime("%m%d%H%M%S")

# (provider, stack, case_id, anthropic_otel_off, outer_span, slug)
OTLP_SCENARIOS = [
    # --- Anthropic: openllmetry (default, Anthropic SDK 2.16 OTel ON) ---
    ("anthropic", "openllmetry", "create/cache_write", False, False, "anth-ollm-cw"),
    ("anthropic", "openllmetry", "create/cache_read", False, False, "anth-ollm-cr"),
    ("anthropic", "openllmetry", "create_stream/cumulative", False, False, "anth-ollm-stream"),
    ("anthropic", "openllmetry", "create/thinking", False, False, "anth-ollm-think"),
    ("anthropic", "openllmetry", "create/cache_write_1h", False, False, "anth-ollm-cw1h"),
    ("anthropic", "openllmetry", "create/cache_write_mixed", False, False, "anth-ollm-cwmix"),
    ("anthropic", "openllmetry", "create/cache_read", False, True, "anth-ollm-cr-outer"),
    # --- Anthropic: openllmetry control (ANTHROPIC_OPEN_TELEMETRY=false) ---
    ("anthropic", "openllmetry", "create/cache_write", True, False, "anth-ollm-nootel-cw"),
    ("anthropic", "openllmetry", "create/cache_read", True, False, "anth-ollm-nootel-cr"),
    ("anthropic", "openllmetry", "create_stream/cumulative", True, False, "anth-ollm-nootel-stream"),
    ("anthropic", "openllmetry", "create/thinking", True, False, "anth-ollm-nootel-think"),
    ("anthropic", "openllmetry", "create/cache_write_1h", True, False, "anth-ollm-nootel-cw1h"),
    # --- Anthropic: SDK built-in OTel only (no 3rd-party instrumentor) ---
    ("anthropic", "sdk_only", "create/cache_write", False, False, "anth-sdk-cw"),
    ("anthropic", "sdk_only", "create/cache_read", False, False, "anth-sdk-cr"),
    ("anthropic", "sdk_only", "create/thinking", False, False, "anth-sdk-think"),
    ("anthropic", "sdk_only", "create/cache_write_1h", False, False, "anth-sdk-cw1h"),
    ("anthropic", "sdk_only", "create/cache_write_mixed", False, False, "anth-sdk-cwmix"),
    # --- Anthropic: openinference ---
    ("anthropic", "openinference", "create/cache_write", False, False, "anth-oinf-cw"),
    ("anthropic", "openinference", "create/cache_read", False, False, "anth-oinf-cr"),
    ("anthropic", "openinference", "create_stream/cumulative", False, False, "anth-oinf-stream"),
    ("anthropic", "openinference", "create/thinking", False, False, "anth-oinf-think"),
    ("anthropic", "openinference", "create/cache_write_1h", False, False, "anth-oinf-cw1h"),
    ("anthropic", "openinference", "create/cache_write_mixed", False, False, "anth-oinf-cwmix"),
    # --- Anthropic: openlit (override venv; default + 1 control) ---
    ("anthropic", "openlit", "create/cache_write", False, False, "anth-olit-cw"),
    ("anthropic", "openlit", "create/cache_read", False, False, "anth-olit-cr"),
    ("anthropic", "openlit", "create_stream/cumulative", False, False, "anth-olit-stream"),
    ("anthropic", "openlit", "create/thinking", False, False, "anth-olit-think"),
    ("anthropic", "openlit", "create/cache_write_1h", False, False, "anth-olit-cw1h"),
    ("anthropic", "openlit", "create/cache_read", True, False, "anth-olit-nootel-cr"),
    # --- OpenAI: openllmetry ---
    ("openai", "openllmetry", "chat/cached", False, False, "oai-ollm-cached"),
    ("openai", "openllmetry", "chat/reasoning", False, False, "oai-ollm-reas"),
    ("openai", "openllmetry", "chat_stream_no_usage/cached", False, False, "oai-ollm-nousg"),
    ("openai", "openllmetry", "chat_stream_usage/cached", False, False, "oai-ollm-strusg"),
    ("openai", "openllmetry", "responses/reasoning", False, False, "oai-ollm-respreas"),
    # --- OpenAI: openinference ---
    ("openai", "openinference", "chat/cached", False, False, "oai-oinf-cached"),
    ("openai", "openinference", "chat/reasoning", False, False, "oai-oinf-reas"),
    ("openai", "openinference", "chat_stream_no_usage/cached", False, False, "oai-oinf-nousg"),
    ("openai", "openinference", "chat_stream_usage/cached", False, False, "oai-oinf-strusg"),
    ("openai", "openinference", "responses/reasoning", False, False, "oai-oinf-respreas"),
    # --- OpenAI: openlit ---
    ("openai", "openlit", "chat/cached", False, False, "oai-olit-cached"),
    ("openai", "openlit", "chat/reasoning", False, False, "oai-olit-reas"),
    ("openai", "openlit", "chat_stream_no_usage/cached", False, False, "oai-olit-nousg"),
    # --- Gemini: openinference + openllmetry + openlit ---
    ("gemini", "openinference", "generate/thinking", False, False, "gem-oinf-think"),
    ("gemini", "openinference", "generate/cached", False, False, "gem-oinf-cached"),
    ("gemini", "openllmetry", "generate/thinking", False, False, "gem-ollm-think"),
    ("gemini", "openllmetry", "generate/cached", False, False, "gem-ollm-cached"),
    ("gemini", "openlit", "generate/thinking", False, False, "gem-olit-think"),
    ("gemini", "openlit", "generate/cached", False, False, "gem-olit-cached"),
]

# (provider, case_id, slug)
NATIVE_SCENARIOS = [
    # --- wrap_anthropic ---
    ("anthropic", "create/cache_write", "nat-anth-cw"),
    ("anthropic", "create/cache_read", "nat-anth-cr"),
    ("anthropic", "create_stream/cumulative", "nat-anth-stream-cum"),
    ("anthropic", "create_stream/output_only", "nat-anth-stream-out"),
    ("anthropic", "stream_ctx/cache_read", "nat-anth-stream-ctx"),
    ("anthropic", "create/thinking", "nat-anth-think"),
    ("anthropic", "create/cache_write_1h", "nat-anth-cw1h"),
    ("anthropic", "create/cache_write_mixed", "nat-anth-cwmix"),
    # --- wrap_openai ---
    ("openai", "chat/cached", "nat-oai-cached"),
    ("openai", "chat/reasoning", "nat-oai-reas"),
    ("openai", "chat_stream_usage/cached", "nat-oai-strusg"),
    ("openai", "chat_stream_no_usage/cached", "nat-oai-nousg"),
    ("openai", "responses/cached", "nat-oai-respcached"),
    ("openai", "responses/reasoning", "nat-oai-respreas"),
    ("openai", "responses_stream/reasoning", "nat-oai-respstrreas"),
    # --- setup_genai (Gemini) ---
    ("gemini", "generate/cached", "nat-gem-cached"),
    ("gemini", "generate/thinking", "nat-gem-think"),
    ("gemini", "generate_stream/thinking", "nat-gem-strthink"),
]


def query_by_root_ids(pid: str, root_ids: list[str], shape: str, secrets: dict[str, str]) -> list[dict]:
    rows = []
    chunk_size = 25
    for i in range(0, len(root_ids), chunk_size):
        chunk = root_ids[i:i + chunk_size]
        in_list = ", ".join(f"'{rid}'" for rid in chunk)
        if shape == "spans":
            sql = (
                "SELECT id, span_id, root_span_id, span_parents, is_root, span_attributes, "
                "metadata, metrics, error, "
                "estimated_cost() AS est_cost, estimated_cost_breakdown() AS est_breakdown "
                f"FROM project_logs('{pid}', shape => 'spans') "
                f"WHERE root_span_id IN ({in_list}) LIMIT 500"
            )
        else:
            sql = (
                "SELECT id, span_id, root_span_id, span_attributes, metadata, metrics, "
                "estimated_cost() AS est_cost, estimated_cost_breakdown() AS est_breakdown "
                f"FROM project_logs('{pid}', shape => 'summary') "
                f"WHERE root_span_id IN ({in_list}) LIMIT 200"
            )
        st, data = bt_common.btql_query(sql, secrets=secrets)
        if st != 200 or not isinstance(data, dict):
            raise RuntimeError(f"BTQL {shape} failed: HTTP {st}: {str(data)[:300]}")
        rows.extend(data.get("data", []))
    return rows


def main():
    secrets = bt_common.load_secrets()
    secret_vals = [secrets["BRAINTRUST_API_KEY"], secrets["BRAINTRUST_ORG"]]

    srv_a = mock_anthropic.serve(bt_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(bt_common.PORT_OPENAI)
    srv_g = mock_gemini.serve(bt_common.PORT_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    base_urls = {
        "anthropic": f"http://127.0.0.1:{bt_common.PORT_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{bt_common.PORT_OPENAI}",
        "gemini": f"http://127.0.0.1:{bt_common.PORT_GEMINI}",
    }

    start_ts = int(time.time())
    runs = []

    print(f"=== Running {len(OTLP_SCENARIOS)} OTLP scenarios (RUN_ID={RUN_ID}) ===", flush=True)
    for idx, (prov, stack, case_id, anth_off, outer, slug) in enumerate(OTLP_SCENARIOS, 1):
        svc = f"bt-{RUN_ID}-{slug}"
        cmd = [
            VENV_PY[stack],
            os.path.join(HERE, "run_otlp_one.py"),
            prov, stack, case_id, base_urls[prov], svc,
        ]
        if anth_off:
            cmd.append("--anthropic-otel-off")
        if outer:
            cmd.append("--outer-span")
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode != 0:
            err_tail = bt_common.sanitize_obj(p.stderr.strip()[-400:], secret_vals)
            print(f"[OTLP {idx}/{len(OTLP_SCENARIOS)}] FAIL {slug}: rc={p.returncode} {err_tail}", flush=True)
            runs.append({"mode": "otlp", "slug": slug, "provider": prov, "stack": stack,
                         "case_id": case_id, "rc": p.returncode, "stderr_tail": err_tail})
            continue
        data = json.loads(p.stdout.strip().splitlines()[-1])
        data["slug"] = slug
        runs.append(data)
        print(f"[OTLP {idx}/{len(OTLP_SCENARIOS)}] SENT {slug}: spans={len(data['sent_spans'])}, "
              f"flush={data['flush_ok']}, err={data['error']}", flush=True)

    print(f"\n=== Running {len(NATIVE_SCENARIOS)} Native Braintrust SDK scenarios ===", flush=True)
    for idx, (prov, case_id, slug) in enumerate(NATIVE_SCENARIOS, 1):
        cmd = [
            VENV_PY["native_sdk"],
            os.path.join(HERE, "run_native_one.py"),
            prov, case_id, base_urls[prov], slug, RUN_ID,
        ]
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode != 0:
            err_tail = bt_common.sanitize_obj(p.stderr.strip()[-400:], secret_vals)
            print(f"[NATIVE {idx}/{len(NATIVE_SCENARIOS)}] FAIL {slug}: rc={p.returncode} {err_tail}", flush=True)
            runs.append({"mode": "native_sdk", "slug": slug, "provider": prov,
                         "stack": f"braintrust_{prov}", "case_id": case_id,
                         "rc": p.returncode, "stderr_tail": err_tail})
            continue
        json_lines = [ln for ln in p.stdout.splitlines() if ln.startswith("TC_JSON:")]
        if not json_lines:
            err_tail = bt_common.sanitize_obj(p.stderr.strip()[-400:], secret_vals)
            print(f"[NATIVE {idx}/{len(NATIVE_SCENARIOS)}] NO JSON {slug}: {err_tail}", flush=True)
            runs.append({"mode": "native_sdk", "slug": slug, "provider": prov,
                         "stack": f"braintrust_{prov}", "case_id": case_id, "error": "no TC_JSON"})
            continue
        data = json.loads(json_lines[-1].removeprefix("TC_JSON:"))
        runs.append(data)
        print(f"[NATIVE {idx}/{len(NATIVE_SCENARIOS)}] SENT {slug}: root={data.get('root_span_id')}, "
              f"err={data.get('error')}", flush=True)

    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()

    with open(os.path.join(HERE, "raw_sent.json"), "w", encoding="utf-8") as f:
        json.dump(bt_common.sanitize_obj({"run_id": RUN_ID, "start_ts": start_ts, "runs": runs}, secret_vals), f, indent=2)

    print("\nWaiting 12s for Braintrust ingestion...", flush=True)
    time.sleep(12)

    pid = bt_common.get_project_id(bt_common.PROJECT_NAME, secrets=secrets)
    if not pid:
        raise RuntimeError("Project tracecheck not found after ingestion")

    all_root_ids = []
    for r in runs:
        if r.get("mode") == "otlp":
            for sp in r.get("sent_spans", []):
                if sp["trace_id"] not in all_root_ids:
                    all_root_ids.append(sp["trace_id"])
        elif r.get("mode") == "native_sdk" and r.get("root_span_id"):
            if r["root_span_id"] not in all_root_ids:
                all_root_ids.append(r["root_span_id"])

    print(f"Querying Braintrust BTQL for {len(all_root_ids)} root_span_ids...", flush=True)

    # Retry once if some root_span_ids haven't landed yet
    span_rows = query_by_root_ids(pid, all_root_ids, "spans", secrets)
    seen_roots = {row.get("root_span_id") for row in span_rows}
    missing = [rid for rid in all_root_ids if rid not in seen_roots]
    if missing:
        print(f"{len(missing)} root_span_ids not yet visible; waiting 10s and retrying...", flush=True)
        time.sleep(10)
        span_rows = query_by_root_ids(pid, all_root_ids, "spans", secrets)

    summary_rows = query_by_root_ids(pid, all_root_ids, "summary", secrets)

    # Also spot-check REST /v1/project_logs/{pid}/fetch
    rest_st, rest_data = bt_common.fetch_project_logs(pid, limit=5, secrets=secrets)
    rest_check = {
        "status": rest_st,
        "event_count": len(rest_data.get("events", [])) if isinstance(rest_data, dict) else None,
        "sample_keys": sorted(rest_data["events"][0].keys()) if (isinstance(rest_data, dict) and rest_data.get("events")) else None,
    }

    # Index spans & summaries by root_span_id
    spans_by_root: dict[str, list[dict]] = {}
    for row in span_rows:
        spans_by_root.setdefault(row.get("root_span_id", ""), []).append(row)
    summary_by_root: dict[str, list[dict]] = {}
    for row in summary_rows:
        summary_by_root.setdefault(row.get("root_span_id", ""), []).append(row)

    results = []
    for r in runs:
        if r.get("mode") == "otlp":
            rids = sorted({sp["trace_id"] for sp in r.get("sent_spans", [])})
        else:
            rids = [r["root_span_id"]] if r.get("root_span_id") else []
        matched_spans = []
        matched_summaries = []
        for rid in rids:
            matched_spans.extend(spans_by_root.get(rid, []))
            matched_summaries.extend(summary_by_root.get(rid, []))
        # Slim metadata to avoid storing huge prompt strings while keeping all usage/model/provider/service keys
        slim_spans = []
        for sp in matched_spans:
            md = sp.get("metadata") or {}
            slim_md = {k: v for k, v in md.items() if len(str(v)) < 400} if isinstance(md, dict) else md
            bd = sp.get("est_breakdown")
            if isinstance(bd, str):
                try:
                    bd = json.loads(bd)
                except json.JSONDecodeError:
                    pass
            slim_spans.append({
                "id": sp.get("id"),
                "span_id": sp.get("span_id"),
                "root_span_id": sp.get("root_span_id"),
                "span_parents": sp.get("span_parents"),
                "is_root": sp.get("is_root"),
                "span_attributes": sp.get("span_attributes"),
                "metadata": slim_md,
                "metrics": sp.get("metrics"),
                "error": sp.get("error"),
                "est_cost": sp.get("est_cost"),
                "est_breakdown": bd,
            })
        slim_summaries = []
        for sm in matched_summaries:
            bd = sm.get("est_breakdown")
            if isinstance(bd, str):
                try:
                    bd = json.loads(bd)
                except json.JSONDecodeError:
                    pass
            slim_summaries.append({
                "root_span_id": sm.get("root_span_id"),
                "span_attributes": sm.get("span_attributes"),
                "metrics": sm.get("metrics"),
                "est_cost": sm.get("est_cost"),
                "est_breakdown": bd,
            })
        results.append({
            **r,
            "query_root_ids": rids,
            "bt_spans": slim_spans,
            "bt_summaries": slim_summaries,
        })

    out = bt_common.sanitize_obj({
        "run_id": RUN_ID,
        "start_ts": start_ts,
        "end_ts": int(time.time()),
        "rest_fetch_check": rest_check,
        "total_queried_roots": len(all_root_ids),
        "total_retrieved_spans": len(span_rows),
        "total_retrieved_summaries": len(summary_rows),
        "results": results,
    }, secret_vals)

    out_path = os.path.join(HERE, "raw_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(f"Saved {out_path}: roots={len(all_root_ids)}, spans={len(span_rows)}, summaries={len(summary_rows)}, rest={rest_check}", flush=True)


if __name__ == "__main__":
    main()
