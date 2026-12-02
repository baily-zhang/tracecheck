"""2-span smoke test for Datadog LLM Observability:
1. Native ddtrace (LLMObs.enable(agentless_enabled=True)) -> OpenAI chat/cached
2. OTLP/HTTP (openllmetry) -> OpenAI chat/cached
Measures ingestion delay on both paths and dumps exact API response schema.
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
import mock_openai

PY_OLLM = "/tmp/ind-datadog-openllmetry-venv/bin/python"
PY_DD = "/tmp/ind-datadog-ddtrace-venv/bin/python"


def main():
    srv = mock_openai.serve(dd_common.PORT_OPENAI)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{dd_common.PORT_OPENAI}"

    rid = time.strftime("%m%d%H%M%S")
    app_dd = f"tc-smoke-{rid}-dd"
    app_otlp = f"tc-smoke-{rid}-otlp"

    print(f"Sending ddtrace smoke span ml_app={app_dd} ...", flush=True)
    p1 = subprocess.run(
        [PY_DD, os.path.join(HERE, "run_ddtrace.py"), "openai", "chat/cached", base_url, app_dd],
        capture_output=True, text=True,
    )
    t_dd_sent = time.time()
    print("ddtrace rc:", p1.returncode, "stderr:", p1.stderr.strip()[-400:], flush=True)
    print("ddtrace out:", p1.stdout.strip()[-500:], flush=True)

    print(f"Sending OTLP smoke span ml_app={app_otlp} ...", flush=True)
    p2 = subprocess.run(
        [PY_OLLM, os.path.join(HERE, "run_otlp.py"), "openai", "openllmetry", "chat/cached", base_url, app_otlp],
        capture_output=True, text=True,
    )
    t_otlp_sent = time.time()
    print("otlp rc:", p2.returncode, "stderr:", p2.stderr.strip()[-400:], flush=True)
    print("otlp out:", p2.stdout.strip()[-500:], flush=True)

    srv.shutdown()

    dd_found = None
    otlp_found = None
    dd_delay = None
    otlp_delay = None

    deadline = time.time() + 360
    attempt = 0
    while time.time() < deadline and (dd_found is None or otlp_found is None):
        attempt += 1
        if dd_found is None:
            st, data = dd_common.llmobs_search_spans(from_ts="now-30m", to_ts="now", tags={"ml_app": app_dd}, limit=10)
            if st == 200 and isinstance(data, dict) and data.get("data"):
                dd_found = data["data"]
                dd_delay = round(time.time() - t_dd_sent, 1)
                print(f"[poll #{attempt}] FOUND ddtrace ({len(dd_found)} spans) in {dd_delay}s!", flush=True)
            else:
                print(f"[poll #{attempt}] ddtrace not yet: status={st} body={str(data)[:200]}", flush=True)

        if otlp_found is None:
            st, data = dd_common.llmobs_search_spans(from_ts="now-30m", to_ts="now", tags={"ml_app": app_otlp}, limit=10)
            if st == 200 and isinstance(data, dict) and data.get("data"):
                otlp_found = data["data"]
                otlp_delay = round(time.time() - t_otlp_sent, 1)
                print(f"[poll #{attempt}] FOUND otlp ({len(otlp_found)} spans) in {otlp_delay}s!", flush=True)
            else:
                print(f"[poll #{attempt}] otlp not yet: status={st} body={str(data)[:200]}", flush=True)

        if dd_found is not None and otlp_found is not None:
            break
        time.sleep(10)

    out = {
        "rid": rid,
        "app_dd": app_dd,
        "app_otlp": app_otlp,
        "dd_delay_s": dd_delay,
        "otlp_delay_s": otlp_delay,
        "dd_spans": dd_found,
        "otlp_spans": otlp_found,
    }
    out_path = os.path.join(HERE, "raw_smoke.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print("Saved", out_path, flush=True)


if __name__ == "__main__":
    main()
