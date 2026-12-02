"""Independent cross-validation re-run for REVIEW.md (reviewer agent).

Re-sends a small subset of scenarios with a fresh service.name / run id (via
OTEL_SERVICE_NAME + OTEL_RESOURCE_ATTRIBUTES, run_one.py unchanged), then reads
the spans back from Arize AX REST /v2/spans and GraphQL costByModel restricted
to this run's own time window. Writes review_sent.json / review_readback.json.
Never writes keys, space/org/project IDs or emails.
"""

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path[:0] = [HERE, REPO]

import ax_common
import mock_anthropic
import mock_gemini
import mock_openai

VENV_PY = {
    "openinference": "/tmp/ind-arize-ax-openinference-venv/bin/python",
    "openllmetry": "/tmp/ind-arize-ax-openllmetry-venv/bin/python",
}
PORTS = {"anthropic": 46321, "openai": 46322, "gemini": 46323}

SCENARIOS = [
    ("rv-anth-oinf-cw1h", "anthropic", "openinference", "create/cache_write_1h", None),
    ("rv-anth-ollm-cr", "anthropic", "openllmetry", "create/cache_read", None),
    ("rv-anth-ollm-cw1h", "anthropic", "openllmetry", "create/cache_write_1h", None),
    ("rv-oai-ollm-cached", "openai", "openllmetry", "chat/cached", None),
    ("rv-oai-oinf-nousg", "openai", "openinference", "chat_stream_no_usage/cached", None),
    ("rv-gem-oinf-flash-think", "gemini", "openinference", "generate/thinking", "gemini-2.5-flash"),
]

KEEP = ("cost", "token", "model", "provider", "gen_ai.usage", "anthropic.usage", "service", "tracecheck")


def fetch_rest(project_id, start_iso, end_iso):
    out, cursor = [], None
    for _ in range(10):
        body = {"project_id": project_id, "start_time": start_iso, "end_time": end_iso, "limit": 500}
        if cursor:
            body["cursor"] = cursor
        st, data = ax_common.rest_request("POST", "/v2/spans", payload=body)
        if st != 200:
            raise RuntimeError(f"/v2/spans {st}")
        out += data.get("spans", [])
        pag = data.get("pagination") or {}
        if not pag.get("has_more") or not pag.get("next_cursor"):
            break
        cursor = pag["next_cursor"]
    return out


def main():
    run_id = "tcrev-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    start_iso = (datetime.now(timezone.utc) - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    servers = [mock_anthropic.serve(PORTS["anthropic"]), mock_openai.serve(PORTS["openai"]), mock_gemini.serve(PORTS["gemini"])]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()

    env = dict(os.environ, OTEL_SERVICE_NAME=f"{run_id}-svc", OTEL_RESOURCE_ATTRIBUTES=f"tracecheck.run_id={run_id}")
    sent = []
    for label, prov, stack, case, model in SCENARIOS:
        cmd = [VENV_PY[stack], os.path.join(HERE, "run_one.py"), prov, stack, case,
               f"http://127.0.0.1:{PORTS[prov]}", "--transport", "grpc"]
        if model:
            cmd += ["--model", model]
        p = subprocess.run(cmd, capture_output=True, text=True, env=env)
        if p.returncode != 0:
            print(f"FAIL {label}: {p.stderr[-400:]}", flush=True)
            sent.append({"label": label, "rc": p.returncode})
            continue
        d = json.loads(p.stdout.strip().splitlines()[-1])
        d["label"] = label
        sent.append(d)
        print(f"SENT {label}: spans={len(d['sent_spans'])} flush_ok={d['flush_ok']} err={d['error']}", flush=True)
    for s in servers:
        s.shutdown()

    with open(os.path.join(HERE, "review_sent.json"), "w") as f:
        json.dump({"run_id": run_id, "start_iso": start_iso, "runs": sent}, f, indent=2, default=str)

    want = {s["span_id"]: r["label"] for r in sent for s in r.get("sent_spans", [])}
    project_id = ax_common.find_project_id()
    rest = []
    for i in range(24):
        time.sleep(5)
        end_iso = (datetime.now(timezone.utc) + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rest = fetch_rest(project_id, start_iso, end_iso)
        got = {(s.get("context") or {}).get("span_id") for s in rest}
        mine = [s for s in rest if (s.get("context") or {}).get("span_id") in want]
        costed = [s for s in mine if "llm.cost.total" in (s.get("attributes") or {})]
        print(f"poll {i+1}: window spans={len(rest)} mine={len(mine)}/{len(want)} with_cost={len(costed)}", flush=True)
        if len(want.keys() & got) == len(want) and len(costed) == len(want) and i >= 1:
            time.sleep(10)
            rest = fetch_rest(project_id, start_iso, end_iso)
            break

    q_cost = """query($id: ID!, $start: DateTime!, $end: DateTime!) { node(id: $id) { ... on Model {
      costByModel(startDate: $start, endDate: $end) { llmModelName cost llmCost llmCallCount promptTokens completionTokens } } } }"""
    st_c, r_c = ax_common.graphql_query(q_cost, {"id": project_id, "start": start_iso, "end": end_iso})

    spans = []
    for s in rest:
        sid = (s.get("context") or {}).get("span_id")
        attrs = s.get("attributes") or {}
        spans.append({
            "label": want.get(sid),
            "name": s.get("name"),
            "span_id": sid,
            "trace_id": (s.get("context") or {}).get("trace_id"),
            "parent_id": s.get("parent_id"),
            "kept_attrs": {k: v for k, v in attrs.items() if any(x in k for x in KEEP) and len(str(v)) < 500},
            "input_value_len": len(attrs["input.value"]) if isinstance(attrs.get("input.value"), str) else None,
            "all_attr_keys": sorted(attrs.keys()),
        })
    out = {
        "run_id": run_id,
        "start_iso": start_iso,
        "end_iso": end_iso,
        "window_span_count": len(rest),
        "foreign_spans_in_window": sum(1 for s in spans if s["label"] is None),
        "spans": spans,
        "graphql_costByModel_status": st_c,
        "graphql_costByModel": ((r_c.get("data") or {}).get("node") or {}).get("costByModel") if isinstance(r_c, dict) else None,
        "graphql_errors": r_c.get("errors") if isinstance(r_c, dict) else str(r_c)[:300],
    }
    with open(os.path.join(HERE, "review_readback.json"), "w") as f:
        json.dump(out, f, indent=2, default=str)
    print(json.dumps(out["graphql_costByModel"], indent=1))


if __name__ == "__main__":
    main()
