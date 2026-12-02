"""Independent cross-validation re-run of key Braintrust scenarios (for REVIEW.md).

Own run id / service names, own worker (review_worker.py), own BTQL readback, own truth math.
Mocks on 46071-46073 (inside the assigned 46050-46099 range). Writes review_raw.json (sanitized).
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, REPO)
import mock_anthropic  # noqa: E402
import mock_openai  # noqa: E402

RID = "rv" + time.strftime("%H%M%S")
PY = {k: f"/tmp/ind-braintrust-{v}-venv/bin/python" for k, v in
      {"openllmetry": "openllmetry", "sdk_only": "openllmetry", "openinference": "openinference",
       "openlit": "openlit", "native": "sdk"}.items()}

# (slug, kind, provider, stack, case, flags, finding)
SCEN = [
    ("sdk-cwmix", "otlp", "anthropic", "sdk_only", "create/cache_write_mixed", [], "F1/F4"),
    ("sdk-cw", "otlp", "anthropic", "sdk_only", "create/cache_write", [], "F1"),
    ("oinf-cw1h", "otlp", "anthropic", "openinference", "create/cache_write_1h", [], "F4"),
    ("ollm-cr", "otlp", "anthropic", "openllmetry", "create/cache_read", [], "F3 dual-root"),
    ("ollm-cr-outer", "otlp", "anthropic", "openllmetry", "create/cache_read", ["outer"], "F3 sibling"),
    ("nat-cwmix", "native", "anthropic", "native", "create/cache_write_mixed", [], "F2"),
    ("nat-str-cw1h", "native", "anthropic", "native", "create_stream/cache_write_1h", [], "F2 stream"),
    ("nat-plus-otlp", "native", "anthropic", "native", "create/cache_read", ["also_otlp"], "F3 mixed"),
    ("ollm-oai-reas", "otlp", "openai", "openllmetry", "chat/reasoning", [], "F6"),
    ("ollm-oai-nousg", "otlp", "openai", "openllmetry", "chat_stream_no_usage/cached", [], "F8"),
    ("olit-nootel-cr", "otlp", "anthropic", "openlit", "create/cache_read", ["otel_off"], "F7"),
]

# Independent truth: mock usage + list prices (Braintrust registry model names).
RATE = {"anthropic": dict(i=3.0, cr=0.30, w5=3.75, w1=6.0, o=15.0),
        "openai": dict(i=1.25, cr=0.125, w5=0, w1=0, o=10.0)}
TRUTH = {  # fresh, cache_read, cw5m, cw1h, out
    ("anthropic", "cache_write"): (37, 0, 1900, 0, 111),
    ("anthropic", "cache_read"): (41, 1900, 13, 0, 123),
    ("anthropic", "cache_write_1h"): (37, 0, 0, 1900, 111),
    ("anthropic", "cache_write_mixed"): (37, 0, 400, 1500, 111),
    ("openai", "reasoning"): (120, 0, 0, 0, 900),
    ("openai", "cached"): (86, 1920, 0, 0, 300),
}


def truth(provider, case):
    scen = case.split("/")[1]
    scen = "cache_read" if scen in ("cumulative", "output_only") else scen
    f, cr, w5, w1, o = TRUTH[(provider, scen)]
    r = RATE[provider]
    return (f * r["i"] + cr * r["cr"] + w5 * r["w5"] + w1 * r["w1"] + o * r["o"]) / 1e6


def secrets():
    env = {}
    with open(os.path.expanduser("~/.tracecheck-secrets/braintrust.env"), encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if ln and not ln.startswith("#") and "=" in ln:
                k, v = ln.split("=", 1)
                env[k.removeprefix("export ").strip()] = v.strip().strip("\"'")
    return env


S = secrets()


def api(method, path, body=None):
    hdr = {"Authorization": f"Bearer {S['BRAINTRUST_API_KEY']}", "Accept": "application/json"}
    data = None
    if body is not None:
        hdr["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    for attempt in range(4):
        req = urllib.request.Request("https://api.braintrust.dev" + path, data=data, headers=hdr, method=method)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(errors="replace")[:300]
        except TimeoutError:
            print(f"  timeout on {method} {path.split('?')[0][:12]} (attempt {attempt + 1})", flush=True)
            time.sleep(5)
    raise TimeoutError(f"{method} {path.split('?')[0][:12]} timed out 4x")


def btql(q):
    st, d = api("POST", "/btql", {"query": q, "fmt": "json"})
    if st != 200:
        raise RuntimeError(f"BTQL HTTP {st}: {d}")
    return d["data"]


def scrub(obj, secret_vals):
    drop = {"project_id", "org_id", "user_id", "api_key", "email", "created_by_api_key_id",
            "created_by_user_id", "log_id", "_xact_id", "_pagination_key"}
    if isinstance(obj, dict):
        return {k: scrub(v, secret_vals) for k, v in obj.items() if k not in drop}
    if isinstance(obj, list):
        return [scrub(x, secret_vals) for x in obj]
    if isinstance(obj, str):
        if len(obj) > 300:
            obj = obj[:120] + f"...<{len(obj)} chars>"
        for sv in secret_vals:
            if sv:
                obj = obj.replace(sv, "<REDACTED>")
    return obj


SENT_PATH = os.path.join(HERE, "review_sent.json")


def main():
    if "--readback" in sys.argv:
        with open(SENT_PATH, encoding="utf-8") as f:
            saved = json.load(f)
        readback(saved["runs"], saved["t_start"], saved["run_id"])
        return
    only = set(sys.argv[1:])
    servers = [mock_anthropic.serve(46071), mock_openai.serve(46072)]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    base = {"anthropic": "http://127.0.0.1:46071", "openai": "http://127.0.0.1:46072"}
    t_start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 5))

    runs = []
    for slug, kind, prov, stack, case, flags, finding in SCEN:
        if only and slug not in only:
            continue
        svc = f"{RID}-{slug}"
        p = subprocess.run([PY[stack], os.path.join(HERE, "review_worker.py"), kind, prov, stack, case,
                            base[prov], svc, *flags], capture_output=True, text=True, timeout=180)
        line = [ln for ln in p.stdout.splitlines() if ln.startswith("RV_JSON:")]
        if not line:
            tail = p.stderr[-600:]
            for sv in S.values():
                tail = tail.replace(sv, "<REDACTED>")
            print(f"FAIL {slug} rc={p.returncode}: {tail}")
            continue
        d = json.loads(line[-1][8:])
        d.update(slug=slug, kind=kind, provider=prov, stack=stack, case=case, flags=flags, finding=finding)
        roots = sorted({s["trace_id"] for s in d["sent"]} | ({d["root_span_id"]} if d["root_span_id"] else set()))
        d["roots"] = roots
        runs.append(d)
        print(f"SENT {slug}: otel_spans={len(d['sent'])} roots={len(roots)} err={d['error']}", flush=True)
    for s in servers:
        s.shutdown()
    with open(SENT_PATH, "w", encoding="utf-8") as f:
        json.dump({"run_id": RID, "t_start": t_start, "runs": runs}, f, indent=2)
    readback(runs, t_start, RID)


def readback(runs, t_start, rid):
    print("readback: project lookup", flush=True)
    st, pj = api("GET", "/v1/project?" + urllib.parse.urlencode({"project_name": "tracecheck"}))
    pid = next(o["id"] for o in pj["objects"] if o["name"] == "tracecheck")
    all_roots = sorted({r for d in runs for r in d["roots"]})
    inl = ", ".join(f"'{r}'" for r in all_roots)
    cols = ("id, span_id, root_span_id, span_parents, is_root, created, span_attributes, metadata, metrics, "
            "estimated_cost() AS ec, estimated_cost_breakdown() AS bd")
    for attempt in range(8):
        time.sleep(10)
        print(f"readback: spans query #{attempt + 1}", flush=True)
        spans = btql(f"SELECT {cols} FROM project_logs('{pid}', shape => 'spans') "
                     f"WHERE root_span_id IN ({inl}) LIMIT 500")
        if {s["root_span_id"] for s in spans} >= set(all_roots):
            break
    time.sleep(5)
    print("readback: final spans / summary / window / REST", flush=True)
    spans = btql(f"SELECT {cols} FROM project_logs('{pid}', shape => 'spans') "
                 f"WHERE root_span_id IN ({inl}) LIMIT 500")
    summ = btql(f"SELECT root_span_id, span_attributes, metrics, estimated_cost() AS ec "
                f"FROM project_logs('{pid}', shape => 'summary') WHERE root_span_id IN ({inl}) LIMIT 200")
    window = btql(f"SELECT root_span_id, span_attributes FROM project_logs('{pid}', shape => 'spans') "
                  f"WHERE created >= '{t_start}' LIMIT 500")
    rest_st, rest = api("POST", f"/v1/project_logs/{pid}/fetch", {"limit": 30})
    rest_ev = [e for e in rest.get("events", []) if e.get("root_span_id") in set(all_roots)] if rest_st == 200 else []

    out = []
    for d in runs:
        mine = [s for s in spans if s["root_span_id"] in d["roots"]]
        sm = [s for s in summ if s["root_span_id"] in d["roots"]]
        tc = truth(d["provider"], d["case"])
        bt = sum(s.get("ec") or 0 for s in mine)
        bt_sum = sum(s.get("ec") or 0 for s in sm)
        print(f"\n=== {d['slug']} [{d['finding']}] sent_otel={len(d['sent'])} roots={len(d['roots'])} "
              f"rows={len(mine)} truth={tc:.8f} bt_spans={bt:.8f} bt_summary={bt_sum:.8f} ratio={bt / tc:.4f}")
        for s in mine:
            sa = s.get("span_attributes") or {}
            m = {k: v for k, v in (s.get("metrics") or {}).items()
                 if k not in ("start", "end", "duration", "time_to_first_token")}
            md = s.get("metadata") or {}
            mdu = {k: v for k, v in md.items() if any(t in k for t in ("token", "usage", "cache", "cost"))}
            print(f"  {sa.get('type')}:{sa.get('name')} root={s.get('is_root')} ec={s.get('ec')} metrics={m}")
            if mdu:
                print(f"     md_usage={mdu}")
            bd = s.get("bd")
            if isinstance(bd, str):
                bd = json.loads(bd)
            if bd:
                print(f"     breakdown={ {k: v for k, v in bd.items() if v} }")
        for s in sm:
            m = {k: v for k, v in (s.get("metrics") or {}).items()
                 if k not in ("start", "end", "duration", "time_to_first_token")}
            print(f"  SUMMARY ec={s.get('ec')} metrics={m}")
        out.append({**d, "truth_cost": tc, "bt_span_cost": bt, "bt_summary_cost": bt_sum,
                    "bt_rows": mine, "bt_summary": sm})
    win_roots = {w["root_span_id"] for w in window}
    print(f"\nwindow rows since {t_start}: {len(window)} (roots={len(win_roots)}); "
          f"root-id rows: {len(spans)} (roots={len({s['root_span_id'] for s in spans})}); "
          f"window-only roots not in my runs: {len(win_roots - set(all_roots))}; "
          f"REST fetch HTTP {rest_st}, my events in last 30: {len(rest_ev)}")
    secret_vals = [S["BRAINTRUST_API_KEY"], S["BRAINTRUST_ORG"], pid]
    with open(os.path.join(HERE, "review_raw.json"), "w", encoding="utf-8") as f:
        json.dump(scrub({"run_id": rid, "t_start": t_start, "window_rows": len(window),
                         "window_roots": len(win_roots), "rest_status": rest_st,
                         "rest_my_events": len(rest_ev), "runs": out}, secret_vals), f, indent=2, default=str)
    print("saved review_raw.json")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"
        for sv in S.values():
            msg = msg.replace(sv, "<REDACTED>")
        import re
        print("ERROR " + re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<UUID>", msg)[:800])
        sys.exit(1)
