"""Orchestrate native Langfuse Python SDK scenarios against local mocks and read back from Langfuse Cloud.

Uses ports 46421 (Anthropic) and 46422 (OpenAI) within assigned range 46400-46449.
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

import lf_common
import mock_anthropic
import mock_openai

PORT_NATIVE_ANT = 46421
PORT_NATIVE_OAI = 46422


def fetch_all_observations_in_window(t0: float, t1: float, secrets: dict[str, str]) -> list[dict]:
    all_obs: list[dict] = []
    cursor = None
    fields = "core,basic,model,usage,metadata,time"
    while True:
        params: dict[str, object] = {
            "fields": fields,
            "limit": 100,
            "fromStartTime": lf_common.iso_utc(t0),
            "toStartTime": lf_common.iso_utc(t1),
        }
        if cursor:
            params["cursor"] = cursor
        st, data = lf_common.api_get("/api/public/v2/observations", params, secrets=secrets)
        if st != 200 or not isinstance(data, dict):
            raise RuntimeError(f"GET /api/public/v2/observations failed: {st} {data}")
        batch = data.get("data", [])
        all_obs.extend(batch)
        cursor = (data.get("meta") or {}).get("cursor")
        if not cursor or not batch:
            break
        time.sleep(0.5)
    return all_obs


def main():
    secrets = lf_common.load_secrets()
    srv_ant = mock_anthropic.serve(PORT_NATIVE_ANT)
    srv_oai = mock_openai.serve(PORT_NATIVE_OAI)
    for srv in (srv_ant, srv_oai):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    oai_url = f"http://127.0.0.1:{PORT_NATIVE_OAI}"
    ant_url = f"http://127.0.0.1:{PORT_NATIVE_ANT}"

    t_window_start = time.time() - 5.0
    cmd = [
        "uv", "run", "-q", "--no-project",
        "--with", "langfuse",
        "--with", "openai",
        "--with", "anthropic",
        "python", os.path.join(HERE, "run_native_sdk.py"),
        oai_url, ant_url,
    ]
    print("Running native langfuse Python SDK scenarios...", flush=True)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raise RuntimeError(f"run_native_sdk.py failed (rc={proc.returncode}):\n{proc.stderr[-2500:]}")
    lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
    sent = json.loads(lines[-1])
    t_window_end = time.time() + 15.0

    expected_tids: set[str] = set()
    total_sent = 0
    for sc in sent["scenarios"]:
        for tid in sc["trace_ids"]:
            expected_tids.add(tid)
        total_sent += len(sc["sent_spans"])
        print(f"  {sc['label']}: sent {len(sc['sent_spans'])} span(s), err={sc['error']}", flush=True)

    print(f"\nWaiting for Langfuse Cloud ingestion (expected {total_sent} spans across {len(expected_tids)} traces)...", flush=True)
    obs_list: list[dict] = []
    for attempt in range(10):
        time.sleep(5 if attempt == 0 else 4)
        obs_list = fetch_all_observations_in_window(t_window_start, t_window_end, secrets)
        matched = [o for o in obs_list if o.get("traceId") in expected_tids]
        print(f"  poll {attempt + 1}: fetched {len(matched)}/{total_sent} matching observations", flush=True)
        if len(matched) >= total_sent:
            time.sleep(3)
            obs_list = fetch_all_observations_in_window(t_window_start, t_window_end, secrets)
            break

    by_trace: dict[str, list[dict]] = {}
    for o in obs_list:
        tid = o.get("traceId")
        if tid in expected_tids:
            by_trace.setdefault(tid, []).append(lf_common.redact_record(o))

    results = []
    for sc in sent["scenarios"]:
        stored = []
        for tid in sc["trace_ids"]:
            stored.extend(by_trace.get(tid, []))
        results.append({
            **sc,
            "stored_observations": stored,
        })

    output = {
        "host": lf_common.host_url(secrets),
        "packages": sent["packages"],
        "totals": {
            "scenarios": len(results),
            "sent_spans": total_sent,
            "sent_traces": len(expected_tids),
            "stored_observations": sum(len(r["stored_observations"]) for r in results),
        },
        "results": results,
    }
    out_path = os.path.join(HERE, "raw_native_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, default=str)
    print(f"\nSaved {out_path}", flush=True)

    for srv in (srv_ant, srv_oai):
        srv.shutdown()


if __name__ == "__main__":
    main()
