"""Phase 2: Run OpenLLMetry and OpenInference instrumentors against real OpenRouter calls.

Uses isolated uv environments exporting spans to a local InMemorySpanExporter
(no cloud backend). Compares span attributes against real OpenRouter response
usage AND GET /api/v1/generation?id=<id>.

Output: industry/openrouter/raw_instrumentors.json
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import or_common

DIR = os.path.dirname(os.path.abspath(__file__))
WORKER = os.path.join(DIR, "instrumentor_worker.py")
OUT_PATH = os.path.join(DIR, "raw_instrumentors.json")

STACKS = {
    "openllmetry": ["openai", "opentelemetry-sdk", "opentelemetry-instrumentation-openai"],
    "openinference": ["openai", "opentelemetry-sdk", "openinference-instrumentation-openai"],
}


def run_stack(stack: str, pkgs: list[str], api_key: str) -> dict:
    cmd = ["uv", "run", "--no-project"]
    for p in pkgs:
        cmd.extend(["--with", p])
    cmd.extend(["python", WORKER, stack])

    env = os.environ.copy()
    env["OPENROUTER_API_KEY"] = api_key
    # Keep OpenLLMetry/OpenInference clean and deterministic
    env["TRACELOOP_TELEMETRY"] = "false"

    print(f"Running stack '{stack}' via uv ({', '.join(pkgs)})...")
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=240)
    if proc.returncode != 0:
        raise RuntimeError(f"Stack {stack} failed (rc={proc.returncode}):\n{proc.stderr[-1500:]}")
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    return json.loads(lines[-1])


def main() -> None:
    api_key = or_common.load_api_key()
    _, key_before = or_common.get_key_status(api_key)
    print("Before Phase 2:", key_before.get("data", {}).get("free_model_daily_requests"))

    stack_results = {}
    for idx, (stack, pkgs) in enumerate(STACKS.items(), start=1):
        res = run_stack(stack, pkgs, api_key)
        stack_results[stack] = res
        print(f"  {stack} versions: {res['versions']}")
        for c in res["cases"]:
            u = c.get("response_usage") or {}
            gd = (c.get("generation") or {}).get("data") or {}
            span_summary = []
            for s in c.get("spans", []):
                tok_attrs = {
                    k: v for k, v in s["attributes"].items()
                    if any(w in k for w in ("usage", "token", "cost", "model", "provider", "system"))
                }
                span_summary.append({"name": s["name"], "scope": s["scope"], "tok_attrs": tok_attrs})
            print(
                f"    [{c['case']}] err={c.get('error')} resp=({u.get('prompt_tokens')},{u.get('completion_tokens')},"
                f"reas={(u.get('completion_tokens_details') or {}).get('reasoning_tokens')},cost={u.get('cost')}) "
                f"gen_native=({gd.get('native_tokens_prompt')},{gd.get('native_tokens_completion')},"
                f"reas={gd.get('native_tokens_reasoning')}) spans={len(span_summary)}"
            )
            for ss in span_summary:
                print(f"      span {ss['name']} [{ss['scope']}]: {json.dumps(ss['tok_attrs'])}")
        if idx < len(STACKS):
            time.sleep(3.5)

    _, key_after = or_common.get_key_status(api_key)
    _, credits_after = or_common.get_credits(api_key)
    print("After Phase 2:", key_after.get("data", {}).get("free_model_daily_requests"))

    out = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "key_before": key_before,
        "key_after": key_after,
        "credits_after": credits_after,
        "stacks": stack_results,
    }
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"Saved {OUT_PATH}")


if __name__ == "__main__":
    main()
