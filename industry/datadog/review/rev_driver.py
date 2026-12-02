"""Independent reviewer driver for industry/datadog/RESULT.md.

Starts the repo mocks on reviewer ports 46171-46173 (original agent used 46151-46153),
runs each scenario via rev_one.py in reviewer-built venvs (/tmp/rev-datadog/{ollm,dd}),
then reads every span back from POST /api/v2/llm-obs/v1/spans/events/search
filtered by the reviewer's own ml_app names. Writes review/rev_readback.json.
Credentials stay in memory (rev_one.secrets()).
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path[:0] = [HERE, REPO]

import mock_anthropic  # noqa: E402
import mock_gemini  # noqa: E402
import mock_openai  # noqa: E402
from rev_one import secrets  # noqa: E402

PY = {"ollm": "/tmp/rev-datadog/ollm/bin/python", "none": "/tmp/rev-datadog/ollm/bin/python",
      "dd": "/tmp/rev-datadog/dd/bin/python"}
PORTS = {"anthropic": 46171, "openai": 46172, "gemini": 46173}
RID = "rev" + time.strftime("%m%d%H%M")

# (slug, mode, stack, provider, case, flags)
SCEN = [
    ("R1-otlp-ollm-default-cw", "otlp", "ollm", "anthropic", "create/cache_write", []),
    ("R2-otlp-sdkonly-cw1h", "otlp", "none", "anthropic", "create/cache_write_1h", []),
    ("R3-otlp-ollm-sdkoff-cw1h", "otlp", "ollm", "anthropic", "create/cache_write_1h", ["--sdk-otel-off"]),
    ("R4-ctrl-no-llmobs-flag", "otlp", "ollm", "openai", "chat/cached", ["--no-llmobs-flag"]),
    ("R5-dd-anth-cw1h", "ddtrace", "dd", "anthropic", "create/cache_write_1h", []),
    ("R6-dd-anth-stream-cw1h", "ddtrace", "dd", "anthropic", "create_stream/cache_write_1h", []),
    ("R7-dd-oai-stream-usage-false", "ddtrace", "dd", "openai", "chat_stream_usage_false/cached", []),
    ("R8-dd-gem-think", "ddtrace", "dd", "gemini", "generate/thinking", []),
    ("R9-dd-anth-think", "ddtrace", "dd", "anthropic", "create/thinking", []),
]

KEEP_TAG = ("cost_estimate_status", "matched_model", "model_match", "context_tier", "ml_app", "service:",
            "otel.library.name", "usage.", "anthropic.usage.", "source:", "otel.trace_id", "trace_root",
            "integration", "is_streaming")


def search(s: dict, tags: dict | None, frm: str = "now-1h") -> tuple[int, list]:
    flt = {"from": frm, "to": "now", **({"tags": tags} if tags else {})}
    items, cursor = [], None
    for _ in range(20):
        page = {"limit": 100, **({"cursor": cursor} if cursor else {})}
        body = {"data": {"type": "spans", "attributes": {"filter": flt, "page": page, "sort": "timestamp"}}}
        req = urllib.request.Request(
            f"https://api.{s['DD_SITE']}/api/v2/llm-obs/v1/spans/events/search",
            data=json.dumps(body).encode(), method="POST",
            headers={"DD-API-KEY": s["DD_API_KEY"], "DD-APPLICATION-KEY": s["DD_APP_KEY"],
                     "Content-Type": "application/vnd.api+json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, [e.read().decode()[:300]]
        items += d.get("data") or []
        cursor = ((d.get("meta") or {}).get("page") or {}).get("after")
        if not cursor or not d.get("data"):
            break
    return 200, items


def slim(sp: dict) -> dict:
    a = sp.get("attributes") or {}
    return {
        "name": a.get("name"), "span_kind": a.get("span_kind"), "model_name": a.get("model_name"),
        "model_provider": a.get("model_provider"), "trace_id": a.get("trace_id"),
        "span_id": a.get("span_id"), "parent_id": a.get("parent_id"),
        "metrics": a.get("metrics") or {}, "metadata": a.get("metadata") or {},
        "tags": sorted(t for t in (a.get("tags") or []) if any(t.startswith(k) for k in KEEP_TAG)),
        "output_preview": [str(m.get("content"))[:60] for m in ((a.get("output") or {}).get("messages") or [])],
    }


def main():
    s = secrets()
    srvs = [mock_anthropic.serve(PORTS["anthropic"]), mock_openai.serve(PORTS["openai"]),
            mock_gemini.serve(PORTS["gemini"])]
    for v in srvs:
        threading.Thread(target=v.serve_forever, daemon=True).start()
    runs = []
    for slug, mode, stack, prov, case, flags in SCEN:
        ml_app = f"{RID}-{slug}"
        args = [PY[stack], os.path.join(HERE, "rev_one.py"), mode]
        args += ([stack] if mode == "otlp" else []) + [prov, case, f"http://127.0.0.1:{PORTS[prov]}", ml_app, *flags]
        p = subprocess.run(args, capture_output=True, text=True, cwd=REPO)
        line = next((ln for ln in p.stdout.splitlines() if ln.startswith("REV_RESULT ")), None)
        res = json.loads(line[11:]) if line else {"rc": p.returncode, "stderr": p.stderr[-400:]}
        res.update(slug=slug, ml_app=ml_app, mode=mode, stack=stack, provider=prov, case=case,
                   flags=flags, sent_at=time.time())
        runs.append(res)
        print("SENT", slug, "err=", res.get("error"), "rc=", p.returncode, flush=True)
    for v in srvs:
        v.shutdown()

    pending = {r["ml_app"] for r in runs if "R4" not in r["slug"]}
    first_seen = {}
    t0 = time.time()
    while pending and time.time() - t0 < 600:
        for r in runs:
            if r["ml_app"] in pending:
                st, items = search(s, {"ml_app": r["ml_app"]})
                if st == 200 and items:
                    first_seen[r["ml_app"]] = round(time.time() - r["sent_at"], 1)
                    pending.discard(r["ml_app"])
        print(f"poll t={time.time() - t0:.0f}s pending={len(pending)}", flush=True)
        if pending:
            time.sleep(15)
    time.sleep(60)  # settle: let late OTLP duplicates / control span land if they ever will

    for r in runs:
        st, items = search(s, {"ml_app": r["ml_app"]})
        r["read_status"] = st
        r["first_seen_s"] = first_seen.get(r["ml_app"])
        r["stored"] = [slim(x) for x in items] if st == 200 else items
    ctrl = next(r for r in runs if "R4" in r["slug"])
    st, all_items = search(s, None, "now-2h")
    hits = [x for x in all_items if ctrl["ml_app"] in json.dumps(x)]
    ctrl["window_scan"] = {"status": st, "spans_in_window": len(all_items), "hits_for_ctrl_name": len(hits)}
    for r in runs:
        print(r["slug"], "stored=", len(r["stored"]) if isinstance(r["stored"], list) else r["stored"],
              "first_seen_s=", r["first_seen_s"], flush=True)
    with open(os.path.join(HERE, "rev_readback.json"), "w") as f:
        json.dump({"rid": RID, "runs": runs}, f, indent=2, default=str)
    print("saved rev_readback.json", flush=True)


if __name__ == "__main__":
    main()
