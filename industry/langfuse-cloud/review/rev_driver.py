"""Independent reviewer driver for industry/langfuse-cloud/RESULT.md.

Starts local mocks on 46431-46433, runs each scenario in its own pinned uv env via rev_one.py,
then reads the observations back from GET /api/public/v2/observations and the model table from
GET /api/public/models. Writes review/rev_readback.json (ids of project/org stripped).
"""

import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, REPO)
import mock_anthropic  # noqa: E402
import mock_gemini  # noqa: E402
import mock_openai  # noqa: E402

from rev_one import secrets  # noqa: E402

OTEL = ["opentelemetry-sdk==1.45.3", "opentelemetry-exporter-otlp-proto-http==1.45.3"]
SCEN = [
    ("oai_ollm_chat_reasoning", "openai", OTEL + ["openai==3.62.0", "opentelemetry-instrumentation-openai==0.63.1"]),
    ("syn_nonstandard", None, OTEL),
    ("syn_spec", None, OTEL),
    ("ant_ollm_1h", "anthropic", OTEL + ["anthropic==2.16.0", "opentelemetry-instrumentation-anthropic==0.63.1"]),
    ("ant_oinf_mixed", "anthropic", OTEL + ["anthropic==2.16.0", "openinference-instrumentation-anthropic==3.3.9"]),
    ("gem_contrib_cached", "gemini", OTEL + ["google-genai==2.34.0", "opentelemetry-instrumentation-google-genai==1.3b0"]),
    ("native_observe_gen_1h", "anthropic", ["langfuse==5.2.0", "anthropic==2.16.0"]),
]
PORTS = {"anthropic": 46431, "openai": 46432, "gemini": 46433}
DROP = {"projectId", "organizationId", "orgId", "userId", "publicKey", "secretKey", "email"}


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def get(s, path, params=None, auth=True):
    url = s["LANGFUSE_HOST"].rstrip("/") + path + ("?" + urllib.parse.urlencode(params) if params else "")
    h = {"Accept": "application/json"}
    if auth:
        h["Authorization"] = "Basic " + base64.b64encode(
            f"{s['LANGFUSE_PUBLIC_KEY']}:{s['LANGFUSE_SECRET_KEY']}".encode()).decode()
    for _ in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            if e.code == 429:
                time.sleep(10)
                continue
            try:
                return e.code, json.loads(body)
            except json.JSONDecodeError:
                return e.code, body
    return 429, None


def strip(o):
    if isinstance(o, dict):
        return {k: strip(v) for k, v in o.items()
                if k not in DROP and not k.endswith(("public_key", "secret_key"))}
    if isinstance(o, list):
        return [strip(x) for x in o]
    if isinstance(o, str):
        return re.sub(r"(?:pk|sk)-lf-[A-Za-z0-9_-]+", "<REDACTED>", o)
    return o


def main():
    s = secrets()
    run_id = "rev" + time.strftime("%m%d%H%M%S")
    for prov, port in PORTS.items():
        srv = {"anthropic": mock_anthropic, "openai": mock_openai, "gemini": mock_gemini}[prov].serve(port)
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    t0 = time.time() - 5
    sent = []
    only = sys.argv[1].split(",") if len(sys.argv) > 1 else None
    for scen, prov, pkgs in SCEN:
        if only and scen not in only:
            continue
        svc = f"{run_id}-{scen}"
        cmd = ["uv", "run", "-q", "--no-project"] + sum((["--with", p] for p in pkgs), []) + [
            "python", os.path.join(HERE, "rev_one.py"), scen,
            f"http://127.0.0.1:{PORTS[prov]}" if prov else "-", svc]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=300, cwd=HERE)
        if p.returncode != 0:
            print(f"{scen}: rc={p.returncode}\n{p.stderr[-1500:]}", flush=True)
            continue
        rec = json.loads(p.stdout.strip().splitlines()[-1])
        sent.append(rec)
        print(f"{scen}: sent {len(rec['sent_spans'])} span(s) err={rec['error']}", flush=True)
    t1 = time.time() + 15

    want = {sp["trace_id"] for r in sent for sp in r["sent_spans"]}
    n_sent = sum(len(r["sent_spans"]) for r in sent)
    obs = []
    for attempt in range(10):
        time.sleep(15 if attempt == 0 else 10)
        obs, cursor = [], None
        while True:
            q = {"fields": "core,basic,model,usage,metadata", "limit": 100,
                 "fromStartTime": iso(t0), "toStartTime": iso(t1)}
            if cursor:
                q["cursor"] = cursor
            st, d = get(s, "/api/public/v2/observations", q)
            if st != 200:
                raise SystemExit(f"v2/observations {st}: {d}")
            obs += d.get("data", [])
            cursor = (d.get("meta") or {}).get("cursor")
            if not cursor or not d.get("data"):
                break
            time.sleep(2.5)
        got = [o for o in obs if o.get("traceId") in want]
        costed = [o for o in got if not o.get("usageDetails") or o.get("totalCost") is not None]
        print(f"poll {attempt + 1}: {len(got)}/{n_sent} observations, {len(costed)} costed", flush=True)
        if len(got) >= n_sent and len(costed) == len(got):
            break

    for r in sent:
        tids = {sp["trace_id"] for sp in r["sent_spans"]}
        r["stored"] = [strip(o) for o in obs if o.get("traceId") in tids]

    models, page = [], 1
    while True:
        st, d = get(s, "/api/public/models", {"limit": 100, "page": page})
        models += d["data"]
        if page >= d["meta"]["totalPages"]:
            break
        page += 1
        time.sleep(2.5)

    def prices(m):
        tiers = m.get("pricingTiers") or []
        std = next((t for t in tiers if t.get("isDefault") or t.get("name") == "Standard"), None)
        return (std or {}).get("prices") or m.get("prices") or {}

    targets = {m["modelName"]: {"matchPattern": m.get("matchPattern"), "standard_prices": prices(m)}
               for m in models if m.get("modelName") in ("claude-sonnet-4-5-20250929", "gpt-5", "gemini-2.5-pro")}
    out = {
        "run_id": run_id,
        "health": get(s, "/api/public/health", auth=False),
        "legacy": {p: get(s, p, {"limit": 1}) for p in ("/api/public/traces", "/api/public/observations")},
        "models": {"total": len(models),
                   "with_reasoning_tokens_key": sum("reasoning_tokens" in prices(m) for m in models),
                   "with_1h_key": sum(any("1h" in k for k in prices(m)) for m in models),
                   "with_reasoning_tokens_key_toplevel": sum("reasoning_tokens" in (m.get("prices") or {}) for m in models),
                   "with_1h_key_toplevel": sum(any("1h" in k for k in (m.get("prices") or {})) for m in models),
                   "targets": targets},
        "scenarios": sent,
    }
    name = sys.argv[2] if len(sys.argv) > 2 else "rev_readback.json"
    with open(os.path.join(HERE, name), "w") as f:
        json.dump(out, f, indent=2, default=str)
    print(f"saved {name}", flush=True)


if __name__ == "__main__":
    main()
