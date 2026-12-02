"""Independent cross-validation helpers (reviewer). Secrets stay in memory; output is scrubbed."""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.request

SECRETS = os.path.expanduser("~/.tracecheck-secrets/wandb-weave.env")
BASE = "https://trace.wandb.ai"
PORT_A, PORT_O, PORT_G = 46371, 46372, 46373
LONG_SYSTEM = "You are a helpful assistant. " * 300


def load() -> dict[str, str]:
    env = {}
    for line in open(SECRETS, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.removeprefix("export ").strip()] = v.strip().strip("\"'")
    return env


def project(s) -> str:
    return f"{s['WANDB_ENTITY']}/tracecheck"


def auth(s) -> str:
    return "Basic " + base64.b64encode(f"api:{s['WANDB_API_KEY']}".encode()).decode()


def scrub(obj, s):
    txt = json.dumps(obj, default=str)
    for v in (s.get("WANDB_API_KEY"), s.get("WANDB_ENTITY")):
        if v:
            txt = txt.replace(v, "<X>")
    return json.loads(txt)


def stream_query(s, limit=60, trace_ids=None) -> list[dict]:
    body = {"project_id": project(s), "limit": limit, "include_costs": True,
            "include_storage_size": True, "sort_by": [{"field": "started_at", "direction": "desc"}]}
    if trace_ids:
        body["filter"] = {"trace_ids": trace_ids}
    req = urllib.request.Request(f"{BASE}/calls/stream_query", data=json.dumps(body).encode(),
                                 headers={"Authorization": auth(s), "Content-Type": "application/json"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return [json.loads(l) for l in r.read().decode().splitlines() if l.strip()]


def slim(r: dict) -> dict:
    out = r.get("output")
    return {
        "op": str(r.get("op_name")).rsplit("/", 1)[-1].split(":")[0],
        "trace_id": r.get("trace_id"),
        "parent_id": r.get("parent_id"),
        "attributes_tc": {k: v for k, v in (r.get("attributes") or {}).items() if k.startswith("rv_")},
        "usage": (r.get("summary") or {}).get("usage"),
        "costs": ((r.get("summary") or {}).get("weave") or {}).get("costs"),
        "output_type": type(out).__name__,
        "output_len": len(out) if isinstance(out, (str, list, dict)) else None,
        "storage_size_bytes": r.get("storage_size_bytes"),
        "exception": r.get("exception"),
    }


def poll(s, pred, want: int, timeout=60, **kw) -> list[dict]:
    t0, rows = time.time(), []
    while time.time() - t0 < timeout:
        rows = [r for r in stream_query(s, **kw) if pred(r)]
        if len(rows) >= want and all(((r.get("summary") or {}).get("weave") or {}).get("status") != "running" for r in rows):
            time.sleep(5)
            rows = [r for r in stream_query(s, **kw) if pred(r)]
            break
        time.sleep(5)
    return rows
