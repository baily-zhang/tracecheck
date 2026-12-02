"""Reviewer's independent driver: local mocks on 46031-46033, fresh run id, read back via LangSmith API.

Run with the sdk venv (has langsmith):  /tmp/rev-langsmith-sdk/bin/python rev_driver.py
Writes rev_sent.json, rev_readback.json, rev_pricemap.json (no secrets / org / project IDs).
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, REPO)
sys.path.insert(0, HERE)

import mock_anthropic  # noqa: E402
import mock_gemini  # noqa: E402
import mock_openai  # noqa: E402
from rev_one import PROJECT, secrets  # noqa: E402

PY = {"ollm": "/tmp/rev-langsmith-ollm/bin/python", "oinf": "/tmp/rev-langsmith-oinf/bin/python",
      "sdk": "/tmp/rev-langsmith-sdk/bin/python"}
RID = "rev" + time.strftime("%d%H%M%S")
A, O, G = (f"http://127.0.0.1:{p}" for p in (46031, 46032, 46033))

SCENARIOS = [
    # key, venv, argv tail
    ("ollm-default-cw1h", "ollm", ["otlp", "anthropic", "openllmetry", "create/cache_write_1h", A]),
    ("ollm-nootel-cw1h", "ollm", ["otlp", "anthropic", "openllmetry", "create/cache_write_1h", A, "--otel-off"]),
    ("oinf-anth-cr", "oinf", ["otlp", "anthropic", "openinference", "create/cache_read", A]),
    ("oinf-oai-cached", "oinf", ["otlp", "openai", "openinference", "chat/cached", O]),
    ("wrap-anth-stream", "sdk", ["wrap", "anthropic", "create_stream/cumulative", A]),
    ("wrap-anth-cw1h", "sdk", ["wrap", "anthropic", "create/cache_write_1h", A]),
    ("wrap-gem-think", "sdk", ["wrap", "gemini", "generate/thinking", G]),
    ("grpc-probe", "sdk", ["grpc"]),
]


def pricemap(s):
    req = urllib.request.Request(s["LANGSMITH_ENDPOINT"].rstrip("/") + "/api/v1/model-price-map",
                                 headers={"x-api-key": s["LANGSMITH_API_KEY"]})
    data = json.load(urllib.request.urlopen(req, timeout=30))
    keep = ("name", "match_pattern", "prompt_cost", "completion_cost", "prompt_cost_details",
            "completion_cost_details", "provider", "scope", "start_time")
    out = [{k: e.get(k) for k in keep} for e in data
           if e.get("name") in ("claude-sonnet-4-5", "gpt-5", "gemini-2.5-pro")]
    return {"n_entries": len(data), "entries": out}


def slim(r):
    md = (r.extra or {}).get("metadata") or {}
    return {
        "name": r.name, "run_type": r.run_type, "status": r.status, "error": r.error,
        "is_root": r.parent_run_id is None,
        "otel_trace_id": md.get("OTEL_TRACE_ID"), "service": md.get("otel.resource.service.name"),
        "ls_provider": md.get("ls_provider"), "ls_model_name": md.get("ls_model_name"),
        "rev_slug": md.get("rev_slug"), "tags": list(r.tags or []),
        "prompt_tokens": r.prompt_tokens, "completion_tokens": r.completion_tokens,
        "total_tokens": r.total_tokens,
        "prompt_token_details": getattr(r, "prompt_token_details", None),
        "completion_token_details": getattr(r, "completion_token_details", None),
        "prompt_cost": float(r.prompt_cost) if r.prompt_cost is not None else None,
        "completion_cost": float(r.completion_cost) if r.completion_cost is not None else None,
        "total_cost": float(r.total_cost) if r.total_cost is not None else None,
        "prompt_cost_details": getattr(r, "prompt_cost_details", None),
        "completion_cost_details": getattr(r, "completion_cost_details", None),
        "outputs_is_none": r.outputs is None, "end_time_is_none": r.end_time is None,
    }


def main():
    s = secrets()
    from langsmith import Client
    ls = Client(api_url=s["LANGSMITH_ENDPOINT"], api_key=s["LANGSMITH_API_KEY"])

    before = sum(1 for _ in ls.list_runs(project_name=PROJECT))
    srvs = [mock_anthropic.serve(46031), mock_openai.serve(46032), mock_gemini.serve(46033)]
    for srv in srvs:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    t0 = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=5)

    sent = []
    for key, venv, tail in SCENARIOS:
        name = f"{RID}-{key}"
        argv = tail + [name] if tail[0] != "grpc" else ["grpc", name]
        p = subprocess.run([PY[venv], os.path.join(HERE, "rev_one.py"), *argv], capture_output=True, text=True)
        rec = {"key": key, "name": name, "rc": p.returncode, "stderr_tail": p.stderr[-800:]}
        if p.stdout.strip():
            rec.update(json.loads(p.stdout.strip().splitlines()[-1]))
        sent.append(rec)
        print("SENT", key, "rc", p.returncode, "err", rec.get("error"), "spans", len(rec.get("spans", [])),
              rec.get("export_result", ""), flush=True)
    for srv in srvs:
        srv.shutdown()

    time.sleep(30)
    runs = [slim(r) for r in ls.list_runs(project_name=PROJECT, start_time=t0)]
    after = sum(1 for _ in ls.list_runs(project_name=PROJECT))
    for rec in sent:
        tids = {sp["trace_id"] for sp in rec.get("spans", [])} | ({rec["trace_id"]} if rec.get("trace_id") else set())
        rec["stored"] = [r for r in runs if r["service"] == rec["name"] or r["rev_slug"] == rec["name"]
                         or rec["name"] in r["tags"] or (r["otel_trace_id"] or "").lower() in tids]
    json.dump({"run_id": RID, "runs_in_project_before": before, "runs_in_project_after": after,
               "runs_in_window": len(runs), "sent": sent},
              open(os.path.join(HERE, "rev_readback.json"), "w"), indent=2, default=str)
    json.dump(pricemap(s), open(os.path.join(HERE, "rev_pricemap.json"), "w"), indent=2, default=str)
    for rec in sent:
        for r in rec["stored"]:
            print("READ", rec["key"], r["name"], r["status"], r["prompt_tokens"], r["completion_tokens"],
                  r["total_tokens"], r["prompt_token_details"], r["completion_token_details"], r["total_cost"],
                  r["error"], flush=True)
        if not rec["stored"]:
            print("READ", rec["key"], "NO RUNS", flush=True)
    print("before", before, "after", after, "window", len(runs))


if __name__ == "__main__":
    main()
