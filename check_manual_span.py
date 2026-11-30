"""Auto-instrumentation + a hand-written GenAI span around the same call.

A pattern seen in practice: OpenLIT auto-instruments the SDK, and the app also
writes its own span per model call following the OTel GenAI conventions, with
token counts copied from response.usage. If both spans carry gen_ai.usage.*,
does a backend summing a trace count the call twice?

Runs one OpenAI chat call (mock, cached scenario) in two variants:
- "with-tokens":    the app span carries gen_ai.usage.* (the risky pattern)
- "without-tokens": the app span carries only operation/model (the control)
and reads back the trace cost from Phoenix and Langfuse.

Run with a Python that has openlit, openai, opentelemetry-sdk and the OTLP
HTTP exporter installed (openlit pins openai<3, so build it with
`uv pip install --override`), Phoenix on :6006 and Langfuse on :3000:
    <venv>/bin/python check_manual_span.py
"""

import base64
import json
import os
import pathlib
import sys
import threading
import time
import urllib.parse
import urllib.request

import mock_openai

PHOENIX = "http://127.0.0.1:6006"
LANGFUSE = "http://127.0.0.1:3000"
PRICE = {"input": 1.25e-6, "cached": 0.125e-6, "output": 10e-6}  # gpt-5
U = mock_openai.SCENARIOS["cached"]
TRUTH = (U["prompt"] - U["cached"]) * PRICE["input"] + U["cached"] * PRICE["cached"] + U["completion"] * PRICE["output"]


def langfuse_auth() -> str:
    env = dict(l.split("=", 1) for l in (pathlib.Path(__file__).parent / "backends/langfuse/.env").read_text().splitlines()
               if "=" in l and not l.startswith("#"))
    return base64.b64encode(f"{env['LANGFUSE_INIT_PROJECT_PUBLIC_KEY']}:{env['LANGFUSE_INIT_PROJECT_SECRET_KEY']}"
                            .encode()).decode()


def send(variant: str, project: str, auth: str, base_url: str) -> str:
    """Make the call in a fresh process state; returns the trace id."""
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": "manual-span",
                                                        "openinference.project.name": project}))
    provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(endpoint=f"{PHOENIX}/v1/traces")))
    provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(
        endpoint=f"{LANGFUSE}/api/public/otel/v1/traces", headers={"Authorization": f"Basic {auth}"})))
    trace.set_tracer_provider(provider)
    import openlit

    openlit.init(disable_metrics=True, disable_events=True, disable_batch=True)
    import openai

    client = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")
    tracer = trace.get_tracer("my.app")
    with tracer.start_as_current_span("chat gpt-5") as span:  # the hand-written GenAI span
        span.set_attributes({"gen_ai.operation.name": "chat", "gen_ai.provider.name": "openai",
                             "gen_ai.request.model": "gpt-5"})
        resp = client.chat.completions.create(model="gpt-5", messages=[{"role": "user", "content": "hi"}],
                                              extra_headers={"x-tracecheck-scenario": "cached"})
        span.set_attribute("gen_ai.response.model", resp.model)
        if variant == "with-tokens":
            span.set_attributes({
                "gen_ai.usage.input_tokens": resp.usage.prompt_tokens,
                "gen_ai.usage.output_tokens": resp.usage.completion_tokens,
                "gen_ai.usage.cache_read.input_tokens": resp.usage.prompt_tokens_details.cached_tokens})
        trace_id = format(span.get_span_context().trace_id, "032x")
    provider.force_flush()
    return trace_id


def phoenix_trace(project: str) -> dict:
    q = ('{projects(first:500){edges{node{name traceCount tokenCountPrompt costSummary{total{cost}} '
         'spans(first:10){edges{node{name parentId cumulativeTokenCountPrompt}}}}}}}')
    req = urllib.request.Request(f"{PHOENIX}/graphql", data=json.dumps({"query": q}).encode(),
                                 headers={"content-type": "application/json"})
    for e in json.load(urllib.request.urlopen(req))["data"]["projects"]["edges"]:
        n = e["node"]
        if n["name"] == project:
            root = [s["node"] for s in n["spans"]["edges"] if s["node"]["parentId"] is None]
            return {"cost": n["costSummary"]["total"]["cost"], "prompt_tokens": n["tokenCountPrompt"],
                    "root_cumulative_prompt": root[0]["cumulativeTokenCountPrompt"] if root else None,
                    "spans": [s["node"]["name"] for s in n["spans"]["edges"]]}
    return {}


def langfuse_trace(auth: str, trace_id: str) -> dict:
    # Langfuse v4 (events-only mode) serves observations through the v2 API.
    q = urllib.parse.urlencode({"fields": "core,basic,usage", "limit": 50, "traceId": trace_id})
    req = urllib.request.Request(f"{LANGFUSE}/api/public/v2/observations?{q}", headers={"Authorization": f"Basic {auth}"})
    obs = json.load(urllib.request.urlopen(req))["data"]
    gens = [o for o in obs if o.get("type") == "GENERATION"]
    return {"totalCost": sum(o.get("totalCost") or 0 for o in gens) if gens else None,
            "observations": [(o["name"], o.get("type"), o.get("totalCost")) for o in obs]}


def main() -> None:
    if len(sys.argv) > 2:  # child: one variant per process (OpenLIT patches globally)
        server = mock_openai.serve(0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(send(sys.argv[1], sys.argv[2], langfuse_auth(), f"http://127.0.0.1:{server.server_address[1]}"))
        return
    import subprocess

    auth = langfuse_auth()
    run_id = time.strftime("%H%M%S")
    print(f"truth for one call: ${TRUTH:.7f}\n")
    for variant in ["with-tokens", "without-tokens"]:
        project = f"manual-{run_id}-{variant}"
        out = subprocess.run([sys.executable, __file__, variant, project], capture_output=True, text=True)
        trace_id = out.stdout.strip().splitlines()[-1]
        px, lf = {}, {}
        for _ in range(30):
            time.sleep(1)
            px = phoenix_trace(project)
            try:
                lf = langfuse_trace(auth, trace_id)
            except Exception:
                continue
            if px and lf.get("totalCost") is not None:
                time.sleep(3)
                lf = langfuse_trace(auth, trace_id)
                break
        print(f"## {variant}")
        print(f"- Phoenix: {json.dumps(px)}  -> {(px.get('cost') or 0) / TRUTH:.2f}× truth")
        print(f"- Langfuse: {json.dumps(lf)}  -> {(lf.get('totalCost') or 0) / TRUTH:.2f}× truth\n")


if __name__ == "__main__":
    main()
