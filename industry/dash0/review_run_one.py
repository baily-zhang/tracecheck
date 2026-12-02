"""Reviewer's independent single-scenario runner (child process).

python review_run_one.py <provider> <stack> <case> <mock_base_url> <service_name>
Prints one JSON line describing the spans that were exported (keys + token attrs).
Credentials: read in memory from ~/.tracecheck-secrets/dash0.env, never printed.
"""

import importlib
import json
import os
import sys

SECRETS = os.path.expanduser("~/.tracecheck-secrets/dash0.env")
SYSTEM = "You are a helpful assistant. " * 300
INSTR = {
    ("anthropic", "openllmetry"): ("opentelemetry.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("anthropic", "openinference"): ("openinference.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("openai", "openllmetry"): ("opentelemetry.instrumentation.openai", "OpenAIInstrumentor"),
    ("openai", "openinference"): ("openinference.instrumentation.openai", "OpenAIInstrumentor"),
    ("gemini", "openllmetry"): ("opentelemetry.instrumentation.google_generativeai", "GoogleGenerativeAiInstrumentor"),
}
TOKENISH = ("token", "cost", "usage", "cache", "reasoning", "model", "provider", "system", "operation", "span.kind")


def env():
    out = {}
    for line in open(SECRETS, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.removeprefix("export ").strip()] = v.strip().strip("\"'")
    return out


def main():
    prov, stack, case, base, svc = sys.argv[1:6]
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    e = env()
    region = e.get("DASH0_REGION", "us-east-1")
    tp = TracerProvider(resource=Resource.create({"service.name": svc}))
    mem = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(mem))
    tp.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(
        endpoint=f"https://ingress.{region}.aws.dash0.com/v1/traces",
        headers={"Authorization": f"Bearer {e['DASH0_AUTH_TOKEN']}", "Dash0-Dataset": "default"},
        timeout=30,
    )))
    trace.set_tracer_provider(tp)
    mod, cls = INSTR[(prov, stack)]
    getattr(importlib.import_module(mod), cls)().instrument(tracer_provider=tp)

    err = None
    try:
        if prov == "anthropic":
            import anthropic
            scen = {"create/cache_write_1h": "cache_write_1h", "create/cache_read": "cache_read"}[case]
            cc = {"type": "ephemeral", **({"ttl": "1h"} if scen == "cache_write_1h" else {})}
            anthropic.Anthropic(api_key="test-key", base_url=base).messages.create(
                model="claude-sonnet-4-5", max_tokens=200,
                system=[{"type": "text", "text": SYSTEM, "cache_control": cc}],
                messages=[{"role": "user", "content": "hi"}],
                extra_headers={"x-tracecheck-scenario": scen},
            )
        elif prov == "openai":
            import openai
            scen = {"chat/cached": "cached"}[case]
            openai.OpenAI(api_key="test-key", base_url=f"{base}/v1").chat.completions.create(
                model="gpt-5",
                messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": "hi"}],
                extra_headers={"x-tracecheck-scenario": scen},
            )
        elif prov == "gemini":
            from google import genai
            from google.genai import types
            scen = {"generate/thinking": "thinking"}[case]
            client = genai.Client(api_key="test-key", http_options=types.HttpOptions(
                base_url=base, headers={"x-tracecheck-scenario": scen}))
            client.models.generate_content(
                model="gemini-2.5-pro", contents="hi",
                config=types.GenerateContentConfig(system_instruction=SYSTEM))
    except Exception as ex:
        err = f"{type(ex).__name__}: {ex}"

    ok = tp.force_flush(timeout_millis=30000)
    tp.shutdown()
    spans = []
    for s in mem.get_finished_spans():
        a = dict(s.attributes or {})
        spans.append({
            "span_id": format(s.context.span_id, "016x"),
            "trace_id": format(s.context.trace_id, "032x"),
            "scope": s.instrumentation_scope.name if s.instrumentation_scope else None,
            "keys": sorted(a),
            "tok": {k: v for k, v in a.items() if any(t in k for t in TOKENISH) and len(str(v)) < 300},
        })
    print(json.dumps({"error": err, "flush_ok": ok, "spans": spans}, default=str))


if __name__ == "__main__":
    main()
