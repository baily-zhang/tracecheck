"""Run the PROTOCOL.md minimum LLM scenario matrix against New Relic OTLP/HTTP.

Sends OTLP/HTTP traces to https://otlp.nr-data.net:4318/v1/traces (header api-key)
and reads back all stored spans via NerdGraph NRQL.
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

import mock_anthropic
import mock_gemini
import mock_openai
import nr_common

VENV_PY = {
    "openllmetry": "/tmp/ind-newrelic-openllmetry-venv/bin/python",
    "openinference": "/tmp/ind-newrelic-openinference-venv/bin/python",
}

RUN_ID = time.strftime("%m%d%H%M%S")

# Minimum scenario set per PROTOCOL.md sections 1-3 (+ 1 Gemini openllmetry for parity)
SCENARIOS = [
    # Anthropic: openllmetry (5 minimal)
    ("anthropic", "openllmetry", "create/cache_write", False, "anth-ollm-cw"),
    ("anthropic", "openllmetry", "create/cache_read", False, "anth-ollm-cr"),
    ("anthropic", "openllmetry", "create_stream/cumulative", False, "anth-ollm-stream"),
    ("anthropic", "openllmetry", "create/thinking", False, "anth-ollm-think"),
    ("anthropic", "openllmetry", "create/cache_write_1h", False, "anth-ollm-cw1h"),
    # Anthropic: openinference (5 minimal)
    ("anthropic", "openinference", "create/cache_write", False, "anth-oinf-cw"),
    ("anthropic", "openinference", "create/cache_read", False, "anth-oinf-cr"),
    ("anthropic", "openinference", "create_stream/cumulative", False, "anth-oinf-stream"),
    ("anthropic", "openinference", "create/thinking", False, "anth-oinf-think"),
    ("anthropic", "openinference", "create/cache_write_1h", False, "anth-oinf-cw1h"),
    # OpenAI: openllmetry (3 minimal)
    ("openai", "openllmetry", "chat/cached", False, "oai-ollm-cached"),
    ("openai", "openllmetry", "chat/reasoning", False, "oai-ollm-reas"),
    ("openai", "openllmetry", "chat_stream_no_usage/cached", False, "oai-ollm-nousg"),
    # OpenAI: openinference (3 minimal)
    ("openai", "openinference", "chat/cached", False, "oai-oinf-cached"),
    ("openai", "openinference", "chat/reasoning", False, "oai-oinf-reas"),
    ("openai", "openinference", "chat_stream_no_usage/cached", False, "oai-oinf-nousg"),
    # Gemini: openinference (1 minimal) + openllmetry (1 extra)
    ("gemini", "openinference", "generate/thinking", False, "gem-oinf-think"),
    ("gemini", "openllmetry", "generate/thinking", False, "gem-ollm-think"),
]


def is_valid_json(val) -> bool | None:
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not (s.startswith("{") or s.startswith("[")):
        return None
    try:
        json.loads(s)
        return True
    except json.JSONDecodeError:
        return False


def main():
    srv_a = mock_anthropic.serve(nr_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(nr_common.PORT_OPENAI)
    srv_g = mock_gemini.serve(nr_common.PORT_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    base_urls = {
        "anthropic": f"http://127.0.0.1:{nr_common.PORT_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{nr_common.PORT_OPENAI}",
        "gemini": f"http://127.0.0.1:{nr_common.PORT_GEMINI}",
    }

    runs = []
    for idx, (prov, stack, case_id, anth_off, slug) in enumerate(SCENARIOS, 1):
        svc = f"nr-{RUN_ID}-{slug}"
        cmd = [
            VENV_PY[stack],
            os.path.join(HERE, "run_one.py"),
            prov, stack, case_id, base_urls[prov], svc,
        ]
        if anth_off:
            cmd.append("--anthropic-otel-off")
        p = subprocess.run(cmd, capture_output=True, text=True)
        stderr_clean = p.stderr.strip()[-600:] if p.stderr else ""
        if p.returncode != 0:
            print(f"[{idx}/{len(SCENARIOS)}] FAIL {svc}: rc={p.returncode} {stderr_clean}", flush=True)
            runs.append({
                "service_name": svc, "provider": prov, "stack": stack, "case_id": case_id,
                "rc": p.returncode, "stderr": stderr_clean,
            })
            continue
        data = json.loads(p.stdout.strip().splitlines()[-1])
        data["stderr_tail"] = stderr_clean
        data["slug"] = slug
        runs.append(data)
        print(f"[{idx}/{len(SCENARIOS)}] SENT {svc}: spans={len(data['sent_spans'])}, err={data['error']}", flush=True)

    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()

    total_sent_spans = sum(len(r.get("sent_spans", [])) for r in runs)
    print(f"Total sent spans: {total_sent_spans}. Waiting 45s for New Relic ingestion...", flush=True)
    time.sleep(45)

    # Wait until our batch is visible
    nrql_all = f"FROM Span SELECT * WHERE service.name LIKE 'nr-{RUN_ID}-%' SINCE 1 hour ago LIMIT MAX"
    st, rows, err = nr_common.wait_for_nrql(nrql_all, min_rows=total_sent_spans, timeout=60, poll_interval=5.0)
    print(f"NRQL readback status={st}, rows={len(rows)}/{total_sent_spans}, err={err}", flush=True)

    # Check if OTLP spans created any Llm* events or NrIntegrationError
    _, llm_types, _ = nr_common.nerdgraph_nrql("SHOW EVENT TYPES SINCE 1 hour ago")
    _, int_errs, _ = nr_common.nerdgraph_nrql("FROM NrIntegrationError SELECT * SINCE 1 hour ago LIMIT 50")
    nrql_sum = f"FROM LlmChatCompletionSummary SELECT * WHERE appName LIKE 'nr-{RUN_ID}-%' SINCE 1 hour ago LIMIT MAX"
    _, llm_summary_rows, _ = nr_common.wait_for_nrql(nrql_sum, min_rows=1, timeout=30, poll_interval=5.0)
    nrql_msg = f"FROM LlmChatCompletionMessage SELECT * WHERE appName LIKE 'nr-{RUN_ID}-%' SINCE 1 hour ago LIMIT MAX"
    _, llm_message_rows, _ = nr_common.nerdgraph_nrql(nrql_msg)

    summaries_out = {
        "summaries": [nr_common.sanitize_record(x) for x in (llm_summary_rows or [])],
        "messages": [nr_common.sanitize_record(x) for x in (llm_message_rows or [])],
    }
    summaries_path = os.path.join(HERE, "raw_otlp_llm_summaries.json")
    with open(summaries_path, "w", encoding="utf-8") as f:
        json.dump(summaries_out, f, indent=2)
    print(f"Saved {summaries_path} (summaries={len(summaries_out['summaries'])}, messages={len(summaries_out['messages'])})", flush=True)

    by_svc: dict[str, list[dict]] = {}
    for row in rows:
        clean = nr_common.sanitize_record(row)
        svc = clean.get("service.name", "UNKNOWN")
        by_svc.setdefault(svc, []).append(clean)

    final_results = []
    for r in runs:
        svc = r["service_name"]
        stored_rows = by_svc.get(svc, [])
        slim_stored = []
        for sp in stored_rows:
            tok_attrs = {
                k: v for k, v in sp.items()
                if any(x in k for x in ("token", "cost", "usage", "cache", "reasoning", "model", "provider"))
                and len(str(v)) < 500
            }
            content_check = {}
            for k, v in sp.items():
                if any(c in k for c in ("messages", "instructions", "input.value", "output.value", "prompt", "completion")) and isinstance(v, str):
                    content_check[k] = {
                        "chars": len(v),
                        "utf8_bytes": len(v.encode("utf-8")),
                        "valid_json": is_valid_json(v),
                        "tail": v[-40:],
                    }
            slim_stored.append({
                "name": sp.get("name"),
                "id": sp.get("id"),
                "trace.id": sp.get("trace.id"),
                "parent.id": sp.get("parent.id"),
                "otel.library.name": sp.get("otel.library.name"),
                "otel.scope.name": sp.get("otel.scope.name"),
                "all_keys": sorted(sp.keys()),
                "token_attrs": tok_attrs,
                "content_check": content_check,
                "nr_dropped_attr_count": sp.get("otel.dropped_attributes_count"),
            })
        entry = {
            **r,
            "stored_span_count": len(stored_rows),
            "stored_spans": slim_stored,
        }
        final_results.append(entry)
        print(f"  {svc}: sent={len(r.get('sent_spans', []))} stored={len(stored_rows)}", flush=True)

    # Also test NRQL aggregation queries across our RUN_ID
    nrql_checks = {}
    for q_label, q in [
        ("gen_ai_input_sum", f"FROM Span SELECT sum(gen_ai.usage.input_tokens) WHERE service.name LIKE 'nr-{RUN_ID}-%' SINCE 1 hour ago"),
        ("gen_ai_cache_read_sum", f"FROM Span SELECT sum(gen_ai.usage.cache_read.input_tokens) WHERE service.name LIKE 'nr-{RUN_ID}-%' SINCE 1 hour ago"),
        ("gen_ai_cache_write_sum", f"FROM Span SELECT sum(gen_ai.usage.cache_write.input_tokens) WHERE service.name LIKE 'nr-{RUN_ID}-%' SINCE 1 hour ago"),
        ("gen_ai_cache_creation_sum", f"FROM Span SELECT sum(gen_ai.usage.cache_creation.input_tokens) WHERE service.name LIKE 'nr-{RUN_ID}-%' SINCE 1 hour ago"),
        ("openinf_prompt_sum", f"FROM Span SELECT sum(llm.token_count.prompt) WHERE service.name LIKE 'nr-{RUN_ID}-%' SINCE 1 hour ago"),
        ("openinf_reasoning_sum", f"FROM Span SELECT sum(llm.token_count.completion_details.reasoning) WHERE service.name LIKE 'nr-{RUN_ID}-%' SINCE 1 hour ago"),
    ]:
        qst, qres, qerr = nr_common.nerdgraph_nrql(q)
        nrql_checks[q_label] = {"status": qst, "results": qres, "errors": qerr}

    out = {
        "run_id": RUN_ID,
        "total_sent_spans": total_sent_spans,
        "total_stored_spans": len(rows),
        "event_types": llm_types,
        "llm_summary_from_otlp_count": len(llm_summary_rows) if isinstance(llm_summary_rows, list) else llm_summary_rows,
        "integration_errors": [nr_common.sanitize_record(x) for x in (int_errs or [])],
        "nrql_checks": nrql_checks,
        "results": final_results,
    }
    out_path = os.path.join(HERE, "raw_otlp_llm_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(f"Saved {out_path}", flush=True)


if __name__ == "__main__":
    main()
