"""Re-read reviewer ml_apps (late OTLP arrivals) and merge into rev_readback.json.

  python rev_recheck.py            # list ml_app counts in the last 3h window (reviewer prefix only)
  python rev_recheck.py --merge    # re-read every run in rev_readback.json and update stored spans
"""

import json
import os
import sys
import time
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from rev_driver import search, slim  # noqa: E402
from rev_one import secrets  # noqa: E402

s = secrets()
path = os.path.join(HERE, "rev_readback.json")
d = json.load(open(path))
st, items = search(s, None, "now-3h")
c = Counter((x.get("attributes") or {}).get("ml_app") for x in items)
print("window status", st, "total", len(items))
for k, v in sorted(c.items(), key=lambda kv: str(kv[0])):
    if str(k).startswith(d["rid"]):
        print(" ", k, v)
print("  non-reviewer spans in window:", sum(v for k, v in c.items() if not str(k).startswith(d["rid"])))
if "--merge" in sys.argv:
    for r in d["runs"]:
        st, got = search(s, {"ml_app": r["ml_app"]}, "now-3h")
        r["stored"] = [slim(x) for x in got] if st == 200 else got
        if r["stored"] and not r.get("first_seen_s"):
            r["first_seen_s"] = f">= recheck at {round(time.time() - r['sent_at'], 1)}s"
        print(r["slug"], "stored=", len(r["stored"]))
    ctrl = next(r for r in d["runs"] if "R4" in r["slug"])
    hits = [x for x in items if ctrl["ml_app"] in json.dumps(x)]
    ctrl["window_scan"] = {"status": st, "spans_in_window": len(items), "hits_for_ctrl_name": len(hits),
                           "checked_s_after_send": round(time.time() - ctrl["sent_at"], 1)}
    json.dump(d, open(path, "w"), indent=2, default=str)
    print("merged")
