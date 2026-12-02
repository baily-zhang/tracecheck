"""Independent cross-check (REVIEW.md): re-run key OTLP scenarios with fresh service names
and read Span / LlmChatCompletionSummary / LlmChatCompletionMessage back via NerdGraph.

Run with the system python3 (only stdlib + repo mocks); scenarios run in the existing
/tmp/ind-newrelic-*-venv interpreters through run_one.py.
"""

import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path[:0] = [HERE, REPO]

import mock_anthropic
import mock_openai
import nr_common

VENV_PY = {
    "openllmetry": "/tmp/ind-newrelic-openllmetry-venv/bin/python",
    "openinference": "/tmp/ind-newrelic-openinference-venv/bin/python",
}
RUN_ID = "rv" + time.strftime("%m%d%H%M%S")
PORT_A, PORT_O = 46231, 46232

SCENARIOS = [
    ("anthropic", "openllmetry", "create/cache_write", "anth-ollm-cw"),
    ("anthropic", "openllmetry", "create/thinking", "anth-ollm-think"),
    ("anthropic", "openinference", "create/cache_write", "anth-oinf-cw"),
    ("openai", "openllmetry", "chat/reasoning", "oai-ollm-reas"),
]

TOKEN_HINTS = ("token", "usage", "cache", "reasoning")


def main():
    srv_a, srv_o = mock_anthropic.serve(PORT_A), mock_openai.serve(PORT_O)
    for s in (srv_a, srv_o):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    base = {"anthropic": f"http://127.0.0.1:{PORT_A}", "openai": f"http://127.0.0.1:{PORT_O}"}

    runs = []
    for prov, stack, case, slug in SCENARIOS:
        svc = f"nrrv-{RUN_ID}-{slug}"
        p = subprocess.run([VENV_PY[stack], os.path.join(HERE, "run_one.py"), prov, stack, case, base[prov], svc],
                           capture_output=True, text=True)
        d = json.loads(p.stdout.strip().splitlines()[-1]) if p.returncode == 0 else {"rc": p.returncode}
        sent = [{"name": s["name"], "scope": s["scope"],
                 "tok": {k: v for k, v in s["usage_attrs"].items() if any(h in k for h in TOKEN_HINTS)}}
                for s in d.get("sent_spans", [])]
        runs.append({"svc": svc, "slug": slug, "stack": stack, "case": case, "error": d.get("error"), "sent": sent})
        print(f"SENT {slug}: spans={len(sent)} err={d.get('error')}", flush=True)
    for s in (srv_a, srv_o):
        s.shutdown()

    n_sent = sum(len(r["sent"]) for r in runs)
    time.sleep(40)
    like = f"nrrv-{RUN_ID}-%"
    _, spans, _ = nr_common.wait_for_nrql(
        f"FROM Span SELECT * WHERE service.name LIKE '{like}' SINCE 1 hour ago LIMIT MAX", min_rows=n_sent, timeout=120, poll_interval=6)
    _, sums, _ = nr_common.wait_for_nrql(
        f"FROM LlmChatCompletionSummary SELECT * WHERE appName LIKE '{like}' SINCE 1 hour ago LIMIT MAX", min_rows=5, timeout=60, poll_interval=6)
    _, msgs, _ = nr_common.nerdgraph_nrql(
        f"FROM LlmChatCompletionMessage SELECT * WHERE appName LIKE '{like}' SINCE 1 hour ago LIMIT MAX")
    _, agg, _ = nr_common.nerdgraph_nrql(
        f"FROM LlmChatCompletionSummary SELECT count(*), sum(response.usage.prompt_tokens), sum(response.usage.completion_tokens), "
        f"sum(response.usage.total_tokens), uniqueCount(request_id) WHERE appName LIKE '{like}' FACET appName SINCE 1 hour ago")

    out = {"run_id": RUN_ID, "sent_spans": n_sent, "stored_spans": len(spans or []), "runs": []}
    for r in runs:
        sp = [nr_common.sanitize_record(x) for x in (spans or []) if x.get("service.name") == r["svc"]]
        sm = [nr_common.sanitize_record(x) for x in (sums or []) if x.get("appName") == r["svc"]]
        mg = [x for x in (msgs or []) if x.get("appName") == r["svc"]]
        stored = []
        for x in sp:
            content = {}
            for k, v in x.items():
                if isinstance(v, str) and any(c in k for c in ("input.value", "output.value", "gen_ai.input.messages", "gen_ai.system_instructions")):
                    try:
                        json.loads(v)
                        ok = True
                    except json.JSONDecodeError:
                        ok = False
                    content[k] = {"chars": len(v), "valid_json": ok}
            stored.append({"name": x.get("name"), "otel.library.name": x.get("otel.library.name"),
                           "tok": {k: v for k, v in x.items() if any(h in k for h in TOKEN_HINTS) and len(str(v)) < 200},
                           "content": content})
        summ = [{k: v for k, v in x.items() if k.startswith("response.usage") or k in ("request_id", "ingest_source", "instrumentation.provider", "response.model")}
                for x in sm]
        out["runs"].append({**r, "stored_spans": stored, "summaries": summ, "message_count": len(mg),
                            "message_token_counts": sorted(((m.get("role"), m.get("token_count")) for m in mg), key=str)})
    out["summary_agg_by_app"] = agg
    with open(os.path.join(HERE, "review_raw_otlp.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, default=str)
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
