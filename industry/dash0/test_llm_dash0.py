"""Run the PROTOCOL.md minimum LLM scenario set against Dash0 (us-east-1).

Each scenario uses a unique service.name (tc-d0-<run_id>-<slug>) so spans and
Dash0 synthetic metrics (dash0_gen_ai_*) are cleanly isolated per scenario.
"""

import base64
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

import dash0_common
import mock_anthropic
import mock_gemini
import mock_openai

VENV_PY = {
    "openllmetry": "/tmp/ind-dash0-openllmetry-venv/bin/python",
    "openinference": "/tmp/ind-dash0-openinference-venv/bin/python",
}

RUN_ID = time.strftime("%m%d%H%M%S")

# (provider, stack, case_id, anthropic_otel_off, slug)
SCENARIOS = [
    # --- Anthropic: openllmetry (5 minimal + mixed + 1h control w/ SDK tracing off) ---
    ("anthropic", "openllmetry", "create/cache_write", False, "anth-ollm-cw"),
    ("anthropic", "openllmetry", "create/cache_read", False, "anth-ollm-cr"),
    ("anthropic", "openllmetry", "create_stream/cumulative", False, "anth-ollm-stream"),
    ("anthropic", "openllmetry", "create/thinking", False, "anth-ollm-think"),
    ("anthropic", "openllmetry", "create/cache_write_1h", False, "anth-ollm-cw1h"),
    ("anthropic", "openllmetry", "create/cache_write_mixed", False, "anth-ollm-cwmix"),
    ("anthropic", "openllmetry", "create/cache_write_1h", True, "anth-ollm-nootel-cw1h"),
    # --- Anthropic: openinference (5 minimal) ---
    ("anthropic", "openinference", "create/cache_write", False, "anth-oinf-cw"),
    ("anthropic", "openinference", "create/cache_read", False, "anth-oinf-cr"),
    ("anthropic", "openinference", "create_stream/cumulative", False, "anth-oinf-stream"),
    ("anthropic", "openinference", "create/thinking", False, "anth-oinf-think"),
    ("anthropic", "openinference", "create/cache_write_1h", False, "anth-oinf-cw1h"),
    # --- OpenAI: openllmetry (3 minimal) ---
    ("openai", "openllmetry", "chat/cached", False, "oai-ollm-cached"),
    ("openai", "openllmetry", "chat/reasoning", False, "oai-ollm-reas"),
    ("openai", "openllmetry", "chat_stream_no_usage/cached", False, "oai-ollm-nousg"),
    # --- OpenAI: openinference (3 minimal) ---
    ("openai", "openinference", "chat/cached", False, "oai-oinf-cached"),
    ("openai", "openinference", "chat/reasoning", False, "oai-oinf-reas"),
    ("openai", "openinference", "chat_stream_no_usage/cached", False, "oai-oinf-nousg"),
    # --- Gemini: openinference (minimal) + openllmetry (thinking & cached) ---
    ("gemini", "openinference", "generate/thinking", False, "gem-oinf-think"),
    ("gemini", "openllmetry", "generate/thinking", False, "gem-ollm-think"),
    ("gemini", "openllmetry", "generate/cached", False, "gem-ollm-cached"),
]

PROM_METRICS = [
    "dash0_spans_total",
    "dash0_gen_ai_chats_total",
    "dash0_gen_ai_tokens_input_total",
    "dash0_gen_ai_tokens_output_total",
    "dash0_gen_ai_cache_tokens_input_total",
    "dash0_gen_ai_cache_tokens_output_total",
    "dash0_gen_ai_usage_cost_total",
]


def _span_id_to_hex(sid: str | None) -> str | None:
    """Normalize Dash0 OTLP JSON spanId (base64) to 16-char lowercase hex."""
    if not sid:
        return None
    if len(sid) == 16:
        try:
            bytes.fromhex(sid)
            return sid.lower()
        except ValueError:
            pass
    try:
        raw = base64.b64decode(sid, validate=True)
        if len(raw) == 8:
            return raw.hex()
    except Exception:
        pass
    return sid


def main():
    srv_a = mock_anthropic.serve(dash0_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(dash0_common.PORT_OPENAI)
    srv_g = mock_gemini.serve(dash0_common.PORT_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    base_urls = {
        "anthropic": f"http://127.0.0.1:{dash0_common.PORT_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{dash0_common.PORT_OPENAI}",
        "gemini": f"http://127.0.0.1:{dash0_common.PORT_GEMINI}",
    }

    runs = []
    total_sent_spans = 0
    for idx, (prov, stack, case_id, anth_off, slug) in enumerate(SCENARIOS, 1):
        svc = f"tc-d0-{RUN_ID}-{slug}"
        cmd = [
            VENV_PY[stack],
            os.path.join(HERE, "run_one.py"),
            prov, stack, case_id, base_urls[prov], svc,
        ]
        if anth_off:
            cmd.append("--anthropic-otel-off")
        p = subprocess.run(cmd, capture_output=True, text=True)
        stderr_tail = p.stderr.strip()[-600:] if p.stderr else ""
        if p.returncode != 0:
            print(f"[{idx}/{len(SCENARIOS)}] FAIL {svc}: rc={p.returncode} {stderr_tail}", flush=True)
            runs.append({
                "service_name": svc, "provider": prov, "stack": stack, "case_id": case_id,
                "slug": slug, "rc": p.returncode, "stderr": stderr_tail,
            })
            continue
        data = json.loads(p.stdout.strip().splitlines()[-1])
        data["stderr_tail"] = stderr_tail
        data["slug"] = slug
        total_sent_spans += len(data["sent_spans"])
        runs.append(data)
        print(
            f"[{idx}/{len(SCENARIOS)}] SENT {svc}: spans={len(data['sent_spans'])}, "
            f"attr_counts={[s['attr_count'] for s in data['sent_spans']]}, err={data['error']}",
            flush=True,
        )

    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()

    print(f"Sent {total_sent_spans} spans across {len(runs)} runs. Waiting 25s for Dash0 ingestion...", flush=True)
    time.sleep(25)

    # Read back spans per service via POST /api/spans
    results = []
    for idx, r in enumerate(runs, 1):
        if "sent_spans" not in r:
            results.append(r)
            continue
        svc = r["service_name"]
        expected_n = len(r["sent_spans"])
        st, spans = dash0_common.wait_for_service_spans(svc, expected_min=expected_n, timeout=30)

        sent_by_sid = {s["span_id"]: s for s in r["sent_spans"]}
        stored_summary = []
        for sp in spans:
            attrs = sp["attributes"]
            sent_sp = sent_by_sid.get(_span_id_to_hex(sp["span_id"]))
            sent_keys = set(sent_sp["attr_keys"]) if sent_sp else set()
            stored_keys = set(attrs.keys())
            missing_keys = sorted(sent_keys - stored_keys)
            added_keys = sorted(stored_keys - sent_keys)
            truncated_keys = sorted(
                k for k, v in attrs.items()
                if isinstance(v, str) and v.endswith("(dash0_truncated)")
            )
            relevant_attrs = {
                k: v for k, v in attrs.items()
                if any(tok in k for tok in (
                    "token", "cost", "usage", "cache", "reasoning", "model",
                    "provider", "system", "operation", "dash0."
                )) and len(str(v)) < 500
            }
            stored_summary.append({
                "name": sp["name"],
                "trace_id": sp["trace_id"],
                "span_id": sp["span_id"],
                "parent_span_id": sp["parent_span_id"],
                "scope": sp["scope"],
                "stored_attr_count": len(attrs),
                "dropped_attributes_count": sp["dropped_attributes_count"],
                "missing_sent_keys": missing_keys,
                "added_dash0_keys": added_keys,
                "truncated_keys": truncated_keys,
                "dash0_cost": attrs.get("dash0.gen_ai.usage.cost"),
                "relevant_attrs": relevant_attrs,
            })

        entry = {
            **r,
            "readback_status": st,
            "stored_span_count": len(spans),
            "stored_spans": stored_summary,
        }
        results.append(entry)
        costs = [s["dash0_cost"] for s in stored_summary]
        drops = [(s["scope"], len(s["missing_sent_keys"]), s["dropped_attributes_count"]) for s in stored_summary]
        print(
            f"[{idx}/{len(runs)}] READ {svc}: sent={expected_n} stored={len(spans)} "
            f"costs={costs} drops={drops}",
            flush=True,
        )

    # Query Dash0 synthetic metrics via PromQL grouped by service_name
    prom_by_service: dict[str, dict[str, float]] = {}
    prom_raw: dict[str, object] = {}
    for m in PROM_METRICS:
        expr = f'sum by (service_name) (increase({m}{{service_name=~"tc-d0-{RUN_ID}-.*"}}[30m]))'
        pst, pres = dash0_common.prom_query(expr)
        prom_raw[m] = {"status": pst, "expr": expr, "response": pres}
        if pst == 200 and isinstance(pres, dict) and pres.get("status") == "success":
            for item in pres.get("data", {}).get("result", []):
                sname = item.get("metric", {}).get("service_name")
                val = float(item["value"][1])
                if sname:
                    prom_by_service.setdefault(sname, {})[m] = val
        print(f"PROM {m}: status={pst}, series={len(pres.get('data', {}).get('result', [])) if isinstance(pres, dict) else 'err'}", flush=True)

    for entry in results:
        sname = entry["service_name"]
        entry["prom_metrics"] = prom_by_service.get(sname, {})

    out_path = os.path.join(HERE, "raw_llm_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({
            "run_id": RUN_ID,
            "total_sent_spans": total_sent_spans,
            "results": results,
            "prom_raw": prom_raw,
        }, f, indent=2)
    print(f"Saved {out_path}", flush=True)


if __name__ == "__main__":
    main()
