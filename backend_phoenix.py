"""Backend layer: what does Phoenix compute from each instrumentation's spans?

Sends the same calls (via OTLP) to a running Phoenix, one fresh project per
instrumentation, then compares Phoenix's project totals (traces, tokens, cost)
with the ground truth computed from the mock's usage numbers and list prices.

Start Phoenix first:  uv run --with arize-phoenix phoenix serve
Usage:               python3 backend_phoenix.py [phoenix_url]
"""

import json
import os
import sys
import threading
import time
import urllib.request

import mock_anthropic
from check import run, selected_stacks

PHOENIX = next((a for a in sys.argv[1:] if a.startswith("http")), "http://127.0.0.1:6006")

# USD per token, claude-sonnet-4-5 list prices (Anthropic pricing page):
# input $3/M, 5-minute cache write $3.75/M, 1-hour cache write $6/M,
# cache read $0.30/M, output $15/M.
PRICE = {"input": 3e-6, "cache_write": 3.75e-6, "cache_write_1h": 6e-6, "cache_read": 0.30e-6, "output": 15e-6}


def truth(scenarios: list[str]) -> dict:
    t = {"traces": len(scenarios), "prompt": 0, "completion": 0, "cost": 0.0}
    for name in [c for s in scenarios for c in mock_anthropic.calls_for(s)]:
        u = mock_anthropic.SCENARIOS[name]
        t["prompt"] += u["input_tokens"] + u["cache_creation_input_tokens"] + u["cache_read_input_tokens"]
        t["completion"] += u["output_tokens"]
        w1h = u.get("cache_creation", {}).get("ephemeral_1h_input_tokens", 0)
        t["cost"] += (u["input_tokens"] * PRICE["input"]
                      + (u["cache_creation_input_tokens"] - w1h) * PRICE["cache_write"]
                      + w1h * PRICE["cache_write_1h"]
                      + u["cache_read_input_tokens"] * PRICE["cache_read"]
                      + u["output_tokens"] * PRICE["output"])
    return t


def project_totals(name: str) -> dict | None:
    query = """{ projects(first: 100) { edges { node { name traceCount
                 tokenCountPrompt tokenCountCompletion costSummary { total { cost } } } } } }"""
    req = urllib.request.Request(f"{PHOENIX}/graphql", data=json.dumps({"query": query}).encode(),
                                 headers={"content-type": "application/json"})
    data = json.load(urllib.request.urlopen(req))
    for edge in data["data"]["projects"]["edges"]:
        n = edge["node"]
        if n["name"] == name:
            return {"traces": n["traceCount"], "prompt": n["tokenCountPrompt"],
                    "completion": n["tokenCountCompletion"], "cost": n["costSummary"]["total"]["cost"]}
    return None


def main() -> None:
    server = mock_anthropic.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    stamp = time.strftime("%H%M%S")

    rows = []
    for inst in selected_stacks():
        project = f"tc-{inst.replace('+', '_')}-{stamp}"
        os.environ["TRACECHECK_OTLP_ENDPOINT"] = f"{PHOENIX}/v1/traces"
        os.environ["TRACECHECK_PROJECT"] = project
        results = run(inst, base_url, ["opentelemetry-exporter-otlp-proto-http"])
        want = truth([r["scenario"] for r in results])
        got = None
        for _ in range(20):  # ingestion is asynchronous
            got = project_totals(project)
            if got and got["traces"] >= want["traces"]:
                break
            time.sleep(0.5)
        rows.append((inst, project, want, got))

    print(f"\n## Phoenix ({PHOENIX}) vs ground truth\n")
    print("| instrumentation | metric | truth | Phoenix | ratio |\n|---|---|---|---|---|")
    for inst, project, want, got in rows:
        for k in ["traces", "prompt", "completion", "cost"]:
            g = (got or {}).get(k)
            ratio = f"{g / want[k]:.3f}×" if g is not None and want[k] else "—"
            mark = "✅" if g is not None and abs(g - want[k]) < 1e-9 else "❌"
            fmt = (lambda v: f"${v:.6f}") if k == "cost" else (lambda v: f"{v:g}")
            print(f"| {inst} | {k} | {fmt(want[k])} | {fmt(g) if g is not None else 'missing'} | {mark} {ratio} |")


if __name__ == "__main__":
    main()
