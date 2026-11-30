"""Backend layer for large payloads: does every span (and its token usage) arrive?

For each instrumentation, span processor (simple / batch) and payload case,
sends small / LARGE / small calls over OTLP/HTTP to Phoenix or Langfuse and
compares what the backend stored with what the in-memory exporter captured in
the same process (so duplicate spans from finding #1 are not counted as loss).

Usage: python3 backend_payload.py phoenix|phoenix-grpc|langfuse
"""

import os
import re
import sys
import threading
import time

import backend_langfuse as lf
import backend_phoenix as px
import mock_anthropic
from check import run, span_tokens
from check_payload import STACKS
PAYLOAD_CASES = [("payload/text_100k",), ("payload/text_2m",), ("payload/text_8m",), ("payload/image_3m",)]  # = run_case.PAYLOAD_CASES ids


def captured(results: list[dict]) -> dict:
    usage = [s for r in results for s in r["spans"] if s["attributes"]]
    return {"spans": len(usage), "traces": len({s["trace"] for s in usage}),
            "prompt": sum(span_tokens(s["attributes"])[0] for s in usage),
            "completion": sum(span_tokens(s["attributes"])[1] for s in usage)}


def export_errors(stderr: str) -> str:
    lines = [l for l in stderr.splitlines() if re.search(r"export|Failed|status|413|exceed|too large", l, re.I)]
    return " / ".join(sorted({l.strip()[:110] for l in lines}))[:300]


def main() -> None:
    target = sys.argv[1]
    server = mock_anthropic.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    if target == "langfuse":
        auth = lf.load_keys()
        os.environ["TRACECHECK_OTLP_ENDPOINT"] = f"{lf.LANGFUSE}/api/public/otel/v1/traces"
        os.environ["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = f"Authorization=Basic%20{auth}"
    elif target == "phoenix-grpc":
        os.environ["TRACECHECK_OTLP_ENDPOINT"] = "http://127.0.0.1:4317"
        os.environ["TRACECHECK_OTLP_PROTOCOL"] = "grpc"
    else:
        os.environ["TRACECHECK_OTLP_ENDPOINT"] = f"{px.PHOENIX}/v1/traces"
    run_id = time.strftime("%H%M%S")
    print("| stack | processor | case | spans sent | backend | prompt tokens sent | backend | exporter log |")
    print("|---|---|---|---|---|---|---|---|")
    for name, stack in STACKS.items():
        for processor in ["simple", "batch"]:
            for case_id, *_ in PAYLOAD_CASES:
                os.environ["TRACECHECK_ONLY"] = case_id
                os.environ["TRACECHECK_BATCH"] = "1" if processor == "batch" else "0"
                project = f"payload-{run_id}-{name}-{processor}-{case_id.split('/')[1]}"
                os.environ["TRACECHECK_PROJECT"] = project
                err: list[str] = []
                t0 = time.time()
                want = captured(run(name, base_url, [f"opentelemetry-exporter-otlp-proto-{'grpc' if target.endswith('grpc') else 'http'}"], stack=stack, stderr=err))
                t1 = time.time()
                got_spans, got_prompt = None, None
                for _ in range(30):
                    if target == "langfuse":
                        obs = lf.generations(auth, t0 - 1, t1 + 1)
                        got_spans = len(obs)
                        got_prompt = sum((o.get("usageDetails") or {}).get("input", 0)
                                         + sum(v for k, v in (o.get("usageDetails") or {}).items()
                                               if k.startswith("input_")) for o in obs)
                    else:
                        tot = px.project_totals(project)
                        got_spans = tot["traces"] if tot else 0  # one usage span per trace here
                        got_prompt = tot["prompt"] if tot else 0
                    if got_spans >= want["spans"] and got_prompt >= want["prompt"]:
                        break
                    time.sleep(1)
                want_spans = want["spans"] if target == "langfuse" else want["traces"]
                ok = lambda g, w: "✅" if g == w else "❌"
                print(f"| {name} | {processor} | {case_id} | {want_spans} | {ok(got_spans, want_spans)} {got_spans} "
                      f"| {want['prompt']} | {ok(got_prompt, want['prompt'])} {got_prompt} | {export_errors(err[0])} |",
                      flush=True)
                if target == "langfuse":
                    time.sleep(2)  # keep time windows apart


if __name__ == "__main__":
    main()
