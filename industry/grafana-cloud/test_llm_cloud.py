"""Run the LLM scenario matrix against Grafana Cloud (Tempo + Prometheus/Mimir).

Covers PROTOCOL.md minimum scenarios across openllmetry, openinference, and openlit
(with OpenLIT metrics enabled), using a unique service.name per run.
"""

import json
import os
import re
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

import gc_common
import mock_anthropic
import mock_gemini
import mock_openai

VENV_PY = {
    "openllmetry": "/tmp/ind-grafana-cloud-openllmetry-venv/bin/python",
    "openinference": "/tmp/ind-grafana-cloud-openinference-venv/bin/python",
    "openlit": "/tmp/ind-grafana-cloud-openlit-venv/bin/python",
}

RUN_ID = time.strftime("%m%d%H%M%S")

# (provider, stack, case_id, enable_metrics, anthropic_otel_off, label)
SCENARIOS = [
    # --- Anthropic: openllmetry (5 minimal) ---
    ("anthropic", "openllmetry", "create/cache_write", False, False, "anth-ollm-cw"),
    ("anthropic", "openllmetry", "create/cache_read", False, False, "anth-ollm-cr"),
    ("anthropic", "openllmetry", "create_stream/cumulative", False, False, "anth-ollm-stream"),
    ("anthropic", "openllmetry", "create/thinking", False, False, "anth-ollm-think"),
    ("anthropic", "openllmetry", "create/cache_write_1h", False, False, "anth-ollm-cw1h"),
    # --- Anthropic: openinference (5 minimal) ---
    ("anthropic", "openinference", "create/cache_write", False, False, "anth-oinf-cw"),
    ("anthropic", "openinference", "create/cache_read", False, False, "anth-oinf-cr"),
    ("anthropic", "openinference", "create_stream/cumulative", False, False, "anth-oinf-stream"),
    ("anthropic", "openinference", "create/thinking", False, False, "anth-oinf-think"),
    ("anthropic", "openinference", "create/cache_write_1h", False, False, "anth-oinf-cw1h"),
    # --- Anthropic: openlit with metrics ON (default SDK tracing ON) ---
    ("anthropic", "openlit", "create/cache_write", True, False, "anth-olit-cw"),
    ("anthropic", "openlit", "create/cache_read", True, False, "anth-olit-cr"),
    ("anthropic", "openlit", "create_stream/cumulative", True, False, "anth-olit-stream"),
    ("anthropic", "openlit", "create/thinking", True, False, "anth-olit-think"),
    ("anthropic", "openlit", "create/cache_write_1h", True, False, "anth-olit-cw1h"),
    ("anthropic", "openlit", "create/cache_write_mixed", True, False, "anth-olit-cwmix"),
    # --- Anthropic: openlit control with ANTHROPIC_OPEN_TELEMETRY=false ---
    ("anthropic", "openlit", "create/cache_read", True, True, "anth-olit-nootel-cr"),
    ("anthropic", "openlit", "create/cache_write_1h", True, True, "anth-olit-nootel-cw1h"),
    # --- OpenAI: openllmetry (3 minimal) ---
    ("openai", "openllmetry", "chat/cached", False, False, "oai-ollm-cached"),
    ("openai", "openllmetry", "chat/reasoning", False, False, "oai-ollm-reas"),
    ("openai", "openllmetry", "chat_stream_no_usage/cached", False, False, "oai-ollm-nousg"),
    # --- OpenAI: openinference (3 minimal) ---
    ("openai", "openinference", "chat/cached", False, False, "oai-oinf-cached"),
    ("openai", "openinference", "chat/reasoning", False, False, "oai-oinf-reas"),
    ("openai", "openinference", "chat_stream_no_usage/cached", False, False, "oai-oinf-nousg"),
    # --- OpenAI: openlit with metrics ON ---
    ("openai", "openlit", "chat/cached", True, False, "oai-olit-cached"),
    ("openai", "openlit", "chat/reasoning", True, False, "oai-olit-reas"),
    ("openai", "openlit", "chat_stream_no_usage/cached", True, False, "oai-olit-nousg"),
    ("openai", "openlit", "chat_stream_usage/cached", True, False, "oai-olit-strusg"),
    ("openai", "openlit", "responses/reasoning", True, False, "oai-olit-respreas"),
    # --- Gemini: openinference (minimal) + openllmetry + openlit with metrics ON ---
    ("gemini", "openinference", "generate/thinking", False, False, "gem-oinf-think"),
    ("gemini", "openllmetry", "generate/thinking", False, False, "gem-ollm-think"),
    ("gemini", "openlit", "generate/cached", True, False, "gem-olit-cached"),
    ("gemini", "openlit", "generate/thinking", True, False, "gem-olit-think"),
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
    srv_a = mock_anthropic.serve(gc_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(gc_common.PORT_OPENAI)
    srv_g = mock_gemini.serve(gc_common.PORT_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    base_urls = {
        "anthropic": f"http://127.0.0.1:{gc_common.PORT_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{gc_common.PORT_OPENAI}",
        "gemini": f"http://127.0.0.1:{gc_common.PORT_GEMINI}",
    }

    start_ts = int(time.time()) - 10
    runs = []
    for idx, (prov, stack, case_id, en_metrics, anth_off, slug) in enumerate(SCENARIOS, 1):
        svc = f"gc-{RUN_ID}-{slug}"
        cmd = [
            VENV_PY[stack],
            os.path.join(HERE, "run_one.py"),
            prov, stack, case_id, base_urls[prov], svc,
        ]
        if en_metrics:
            cmd.append("--enable-metrics")
        if anth_off:
            cmd.append("--anthropic-otel-off")
        p = subprocess.run(cmd, capture_output=True, text=True)
        stderr_clean = p.stderr.strip()[-600:] if p.stderr else ""
        if p.returncode != 0:
            print(f"[{idx}/{len(SCENARIOS)}] FAIL {svc}: rc={p.returncode} {stderr_clean}", flush=True)
            runs.append({"service_name": svc, "provider": prov, "stack": stack, "case_id": case_id,
                         "rc": p.returncode, "stderr": stderr_clean})
            continue
        data = json.loads(p.stdout.strip().splitlines()[-1])
        data["stderr_tail"] = stderr_clean
        data["slug"] = slug
        runs.append(data)
        print(f"[{idx}/{len(SCENARIOS)}] SENT {svc}: spans={len(data['sent_spans'])}, "
              f"metrics={len(data['sent_metrics'])}, err={data['error']}", flush=True)

    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()

    with open(os.path.join(HERE, "raw_llm_sent.json"), "w", encoding="utf-8") as f:
        json.dump({"run_id": RUN_ID, "start_ts": start_ts, "runs": runs}, f, indent=2)

    print("Waiting 15s for Grafana Cloud Tempo & Mimir ingestion...", flush=True)
    time.sleep(15)

    uids = gc_common.get_datasource_uids()
    print("Datasources:", uids, flush=True)

    end_ts = int(time.time()) + 60
    final_results = []
    for idx, r in enumerate(runs, 1):
        if "sent_spans" not in r:
            final_results.append(r)
            continue
        svc = r["service_name"]
        tids = sorted({s["trace_id"] for s in r["sent_spans"]})
        tempo_traces = {}
        for tid in tids:
            st, spans = gc_common.wait_for_trace(uids["tempo"], tid, timeout=30)
            if st == 200 and isinstance(spans, list):
                slim_spans = []
                for sp in spans:
                    attrs = sp["attributes"]
                    tok_attrs = {
                        k: v for k, v in attrs.items()
                        if any(x in k for x in ("token", "cost", "usage", "cache", "reasoning", "model", "provider"))
                        and len(str(v)) < 500
                    }
                    attr_sizes = {k: len(str(v).encode("utf-8")) for k, v in attrs.items()}
                    content_check = {}
                    for k, v in attrs.items():
                        if any(c in k for c in ("messages", "instructions", "input.value", "output.value", "prompt", "completion")) and isinstance(v, str):
                            content_check[k] = {
                                "utf8_bytes": len(v.encode("utf-8")),
                                "valid_json": is_valid_json(v),
                                "tail": v[-40:],
                            }
                    slim_spans.append({
                        "name": sp["name"],
                        "scope": sp["scope"],
                        "service_name": sp["service_name"],
                        "span_id": sp["span_id"],
                        "parent_span_id": sp["parent_span_id"],
                        "token_attrs": tok_attrs,
                        "attr_utf8_bytes": attr_sizes,
                        "content_check": content_check,
                    })
                tempo_traces[tid] = {"status": st, "spans": slim_spans}
            else:
                tempo_traces[tid] = {"status": st, "raw": str(spans)[:400]}

        # TraceQL check by service.name
        st_q, q_res = gc_common.tempo_search(
            uids["tempo"], f'{{resource.service.name="{svc}"}}', start=start_ts, end=end_ts, limit=20
        )
        tql_traces = len(q_res.get("traces", [])) if (st_q == 200 and isinstance(q_res, dict)) else None

        # PromQL check if metrics enabled
        prom_data = {}
        if r.get("enable_metrics"):
            for mname in [
                "gen_ai_client_token_usage_sum",
                "gen_ai_client_token_usage_count",
                "gen_ai_usage_cost_USD_sum",
                "gen_ai_usage_cost_USD_count",
                "gen_ai_client_operation_duration_seconds_count",
            ]:
                expr = f'{mname}{{service_name="{svc}"}}'
                pst, pres = gc_common.prom_query(uids["prometheus"], expr)
                if pst == 200 and isinstance(pres, dict) and pres.get("status") == "success":
                    vec = pres.get("data", {}).get("result", [])
                    prom_data[mname] = [
                        {
                            "token_type": item["metric"].get("gen_ai_token_type"),
                            "provider": item["metric"].get("gen_ai_provider_name"),
                            "model": item["metric"].get("gen_ai_request_model"),
                            "op": item["metric"].get("gen_ai_operation_name"),
                            "value": item["value"][1],
                        }
                        for item in vec
                    ]
                else:
                    prom_data[mname] = {"status": pst, "raw": str(pres)[:300]}

        # Compare sent vs stored attribute keys
        stored_span_count = sum(len(v.get("spans", [])) for v in tempo_traces.values())
        entry = {
            **r,
            "tempo_stored_span_count": stored_span_count,
            "tempo_traces": tempo_traces,
            "traceql_service_hits": tql_traces,
            "prom_metrics": prom_data,
        }
        final_results.append(entry)
        print(f"[{idx}/{len(runs)}] READ {svc}: sent={len(r['sent_spans'])} stored={stored_span_count} "
              f"tql={tql_traces} prom_tok={prom_data.get('gen_ai_client_token_usage_sum')} "
              f"prom_cost={prom_data.get('gen_ai_usage_cost_USD_sum')}", flush=True)

    # Also test TraceQL attribute filter across our RUN_ID and /api/ds/query
    tql_attr_checks = {}
    for q in [
        f'{{resource.service.name=~"gc-{RUN_ID}-.*" && span.gen_ai.usage.input_tokens > 0}}',
        f'{{resource.service.name=~"gc-{RUN_ID}-.*" && span.gen_ai.usage.cache_read.input_tokens > 0}}',
        f'{{resource.service.name=~"gc-{RUN_ID}-.*" && span.gen_ai.usage.cache_write.input_tokens > 0}}',
        f'{{resource.service.name=~"gc-{RUN_ID}-.*" && span.gen_ai.usage.reasoning.output_tokens > 0}}',
        f'{{resource.service.name=~"gc-{RUN_ID}-.*" && span.llm.token_count.prompt > 0}}',
        f'{{resource.service.name=~"gc-{RUN_ID}-.*" && span.llm.token_count.completion_details.reasoning > 0}}',
    ]:
        st_q, q_res = gc_common.tempo_search(uids["tempo"], q, start=start_ts, end=end_ts, limit=100)
        tql_attr_checks[q] = {
            "status": st_q,
            "count": len(q_res.get("traces", [])) if (st_q == 200 and isinstance(q_res, dict)) else None,
        }

    # Test Grafana unified /api/ds/query for Prometheus
    ds_query_payload = {
        "queries": [{
            "refId": "A",
            "datasource": {"type": "prometheus", "uid": uids["prometheus"]},
            "expr": f'sum by (service_name, gen_ai_token_type) (gen_ai_client_token_usage_sum{{service_name=~"gc-{RUN_ID}-.*"}})',
            "instant": True,
        }],
        "from": "now-15m",
        "to": "now",
    }
    ds_st, ds_res = gc_common.grafana_post_json("/api/ds/query", ds_query_payload)

    out_path = os.path.join(HERE, "raw_llm_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({
            "run_id": RUN_ID,
            "start_ts": start_ts,
            "end_ts": end_ts,
            "datasources": uids,
            "results": final_results,
            "traceql_attr_checks": tql_attr_checks,
            "ds_query_prom_status": ds_st,
        }, f, indent=2)
    print(f"Saved {out_path}. TraceQL attr checks: {tql_attr_checks}, /api/ds/query status: {ds_st}", flush=True)


if __name__ == "__main__":
    main()
