"""Re-run only gemini/openllmetry generate/thinking (reviewer runner fix). Output: review_raw_gemini.json."""

import json
import os
import subprocess
import threading
import time
import urllib.parse

import review_cross as rc

svc = f"tc-d0rv-g{time.strftime('%H%M%S')}-gem-ollm-think"
srv = rc.mock_gemini.serve(rc.PORTS["gemini"])
threading.Thread(target=srv.serve_forever, daemon=True).start()
p = subprocess.run([rc.PY["openllmetry"], os.path.join(rc.HERE, "review_run_one.py"), "gemini", "openllmetry",
                    "generate/thinking", f"http://127.0.0.1:{rc.PORTS['gemini']}", svc], capture_output=True, text=True)
srv.shutdown()
sent = json.loads(p.stdout.strip().splitlines()[-1])
print("SENT", sent["error"], [s["tok"] for s in sent["spans"]], flush=True)
time.sleep(20)
stored = [{"scope": s["scope"], "dropped": s["dropped"], "attrs": rc.summarize(s["attrs"])}
          for s in rc.read_spans(svc, len(sent["spans"]))]
print("STORED", json.dumps(stored), flush=True)
time.sleep(30)
prom = {}
for m in ["dash0_spans_total", "dash0_gen_ai_chats_total", "dash0_gen_ai_tokens_input_total",
          "dash0_gen_ai_tokens_output_total", "dash0_gen_ai_usage_cost_total"]:
    st, raw = rc.http(f"{rc.API}/api/prometheus/api/v1/query?" + urllib.parse.urlencode(
        {"query": f'sum(increase({m}{{service_name="{svc}"}}[30m]))', "dataset": "default"}))
    r = json.loads(raw).get("data", {}).get("result", []) if st == 200 else []
    prom[m] = float(r[0]["value"][1]) if r else None
print("PROM", prom, flush=True)
text = json.dumps({"svc": svc, "sent": sent, "stored": stored, "prom": prom}, indent=2, default=str)
open(os.path.join(rc.HERE, "review_raw_gemini.json"), "w").write(text.replace(rc.S["DASH0_AUTH_TOKEN"], "<REDACTED>"))
