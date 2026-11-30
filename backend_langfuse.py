"""Backend layer: what does a self-hosted Langfuse compute from each instrumentation?

Sends the same calls via OTLP to Langfuse (one time window per
instrumentation), reads the generations back through the v2 observations API,
and compares count, total tokens and cost with the ground truth.

Start Langfuse first (see backends/langfuse/), then:
    python3 backend_langfuse.py
Credentials are read from backends/langfuse/.env (local test keys).
"""

import base64
import json
import os
import pathlib
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import mock_anthropic
from backend_phoenix import truth
from check import run, selected_stacks

LANGFUSE = "http://127.0.0.1:3000"
ENV = pathlib.Path(__file__).parent / "backends/langfuse/.env"


def load_keys() -> str:
    env = dict(line.split("=", 1) for line in ENV.read_text().splitlines() if "=" in line and not line.startswith("#"))
    pair = f"{env['LANGFUSE_INIT_PROJECT_PUBLIC_KEY']}:{env['LANGFUSE_INIT_PROJECT_SECRET_KEY']}"
    return base64.b64encode(pair.encode()).decode()


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def generations(auth: str, t0: float, t1: float) -> list[dict]:
    params = urllib.parse.urlencode({
        "fields": "core,basic,model,usage", "limit": 1000,
        "fromStartTime": iso(t0), "toStartTime": iso(t1), "type": "GENERATION",
    })
    req = urllib.request.Request(f"{LANGFUSE}/api/public/v2/observations?{params}",
                                 headers={"Authorization": f"Basic {auth}"})
    return json.load(urllib.request.urlopen(req))["data"]


def summarize(obs: list[dict]) -> dict:
    return {
        "traces": len({o["traceId"] for o in obs}),
        "generations": len(obs),
        "tokens": sum((o.get("usageDetails") or {}).get("total", 0) for o in obs),
        "cost": sum(o.get("totalCost") or 0 for o in obs),
        "uncosted": sum(1 for o in obs if not o.get("totalCost")),
    }


def main() -> None:
    auth = load_keys()
    server = mock_anthropic.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    os.environ["TRACECHECK_OTLP_ENDPOINT"] = f"{LANGFUSE}/api/public/otel/v1/traces"
    os.environ["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = f"Authorization=Basic%20{auth}"

    rows = []
    for inst in selected_stacks():
        t0 = time.time()
        results = run(inst, base_url, ["opentelemetry-exporter-otlp-proto-http"])
        t1 = time.time()
        want = truth([r["scenario"] for r in results])
        n_calls = sum(len(mock_anthropic.calls_for(r["scenario"])) for r in results)
        want = {"traces": want["traces"], "generations": n_calls,
                "tokens": want["prompt"] + want["completion"], "cost": want["cost"], "uncosted": 0}
        got = {}
        for _ in range(60):  # ingestion goes through the worker queue
            got = summarize(generations(auth, t0 - 1, t1 + 1))
            if got["generations"] >= want["generations"] and got["uncosted"] == 0:
                break
            time.sleep(1)
        rows.append((inst, want, got))
        time.sleep(2)  # keep the time windows apart

    print(f"\n## Langfuse ({LANGFUSE}) vs ground truth\n")
    print("| instrumentation | metric | truth | Langfuse | |\n|---|---|---|---|---|")
    for inst, want, got in rows:
        for k in ["traces", "generations", "tokens", "cost", "uncosted"]:
            g, w = got.get(k), want[k]
            ok = g is not None and abs(g - w) < 1e-9
            ratio = f" {g / w:.3f}×" if w and g is not None else ""
            fmt = (lambda v: f"${v:.6f}") if k == "cost" else (lambda v: f"{v:g}")
            print(f"| {inst} | {k} | {fmt(w)} | {fmt(g) if g is not None else 'missing'} | {'✅' if ok else '❌'}{ratio} |")


if __name__ == "__main__":
    main()
