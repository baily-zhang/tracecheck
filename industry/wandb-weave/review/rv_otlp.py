"""Reviewer re-run of OTLP/HTTP scenarios to https://trace.wandb.ai/otel/v1/traces.

  python rv_otlp.py <stack openllmetry|openinference> <case> <run_id>
  case: anthropic/cache_write | anthropic/cache_read | openai/chat_cached
"""

import sys

STACK, CASE, RUN = sys.argv[1:4]

import json
import os
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.abspath(os.path.join(HERE, "..", "..", ".."))]
import mock_anthropic
import mock_openai
import rv_common as C
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

INSTR = {
    ("anthropic", "openllmetry"): ("opentelemetry.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("anthropic", "openinference"): ("openinference.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("openai", "openllmetry"): ("opentelemetry.instrumentation.openai", "OpenAIInstrumentor"),
    ("openai", "openinference"): ("openinference.instrumentation.openai", "OpenAIInstrumentor"),
}


def main():
    s = C.load()
    prov = CASE.split("/")[0]
    for m, p in ((mock_anthropic, C.PORT_A), (mock_openai, C.PORT_O)):
        threading.Thread(target=m.serve(p).serve_forever, daemon=True).start()
    tp = TracerProvider(resource=Resource.create({"service.name": f"rv-{RUN}-{STACK}", "rv.run": RUN}))
    mem = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(mem))
    tp.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(
        endpoint=f"{C.BASE}/otel/v1/traces", headers={"Authorization": C.auth(s), "project_id": C.project(s)})))
    trace.set_tracer_provider(tp)
    import importlib
    mod, cls = INSTR[(prov, STACK)]
    getattr(importlib.import_module(mod), cls)().instrument(tracer_provider=tp)

    if prov == "anthropic":
        import anthropic
        sc = CASE.split("/")[1]
        anthropic.Anthropic(api_key="test-key", base_url=f"http://127.0.0.1:{C.PORT_A}").messages.create(
            model="claude-sonnet-4-5", max_tokens=200,
            system=[{"type": "text", "text": C.LONG_SYSTEM, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": "hi"}], extra_headers={"x-tracecheck-scenario": sc})
    else:
        import openai
        openai.OpenAI(api_key="test-key", base_url=f"http://127.0.0.1:{C.PORT_O}/v1").chat.completions.create(
            model="gpt-5", messages=[{"role": "system", "content": C.LONG_SYSTEM}, {"role": "user", "content": "hi"}],
            extra_headers={"x-tracecheck-scenario": "cached"})
    tp.force_flush(30000)
    spans = mem.get_finished_spans()
    sent = [{"name": sp.name, "scope": sp.instrumentation_scope.name, "trace_id": format(sp.context.trace_id, "032x"),
             "token_attrs": {k: v for k, v in (sp.attributes or {}).items() if "token" in k}} for sp in spans]
    tids = sorted({x["trace_id"] for x in sent})
    norm = lambda t: (t or "").replace("-", "").lower()
    rows = C.poll(s, lambda r: norm(r.get("trace_id")) in tids, want=len(spans))
    tp.shutdown()
    print(json.dumps(C.scrub({"run": RUN, "stack": STACK, "case": CASE, "sent_spans": sent,
                              "stored": len(rows), "calls": [C.slim(r) for r in rows]}, s), indent=1))


main()
