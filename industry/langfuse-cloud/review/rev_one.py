"""Independent reviewer runner: one scenario, local mock -> Langfuse Cloud.

Usage: python rev_one.py <scenario> <mock_base_url> <service_name>

Credentials are read in memory from ~/.tracecheck-secrets/langfuse-cloud.env and never printed.
Prints one JSON line describing the spans that were sent (attributes only, no secrets).
"""

import base64
import json
import os
import sys
import time

SECRETS = os.path.expanduser("~/.tracecheck-secrets/langfuse-cloud.env")
SYSTEM = "You are a helpful assistant. " * 300


def secrets() -> dict:
    out = {}
    for line in open(SECRETS, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.removeprefix("export ").strip()] = v.strip().strip("\"'")
    return out


def otel(service: str, instrumentor=None):
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    s = secrets()
    auth = base64.b64encode(f"{s['LANGFUSE_PUBLIC_KEY']}:{s['LANGFUSE_SECRET_KEY']}".encode()).decode()
    tp = TracerProvider(resource=Resource.create({"service.name": service}))
    mem = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(mem))
    tp.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(
        endpoint=s["LANGFUSE_HOST"].rstrip("/") + "/api/public/otel/v1/traces",
        headers={"Authorization": f"Basic {auth}"}, timeout=30)))
    trace.set_tracer_provider(tp)
    if instrumentor:
        instrumentor().instrument(tracer_provider=tp)
    return tp, mem


def anthropic_call(base, scenario):
    import anthropic
    c = anthropic.Anthropic(api_key="mock", base_url=base)
    return c.messages.create(
        model="claude-sonnet-4-5", max_tokens=200,
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
        messages=[{"role": "user", "content": "hi"}],
        extra_headers={"x-tracecheck-scenario": scenario})


def main():
    scen, base, service = sys.argv[1:4]
    tp = mem = None
    err = None
    try:
        if scen == "oai_ollm_chat_reasoning":
            from opentelemetry.instrumentation.openai import OpenAIInstrumentor
            tp, mem = otel(service, OpenAIInstrumentor)
            import openai
            openai.OpenAI(api_key="mock", base_url=base + "/v1").chat.completions.create(
                model="gpt-5", messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": "hi"}],
                extra_headers={"x-tracecheck-scenario": "reasoning"})
        elif scen in ("syn_nonstandard", "syn_spec"):
            tp, mem = otel(service)
            from opentelemetry import trace
            with trace.get_tracer("rev.synthetic").start_as_current_span("chat gpt-5") as sp:
                sp.set_attribute("gen_ai.operation.name", "chat")
                sp.set_attribute("gen_ai.provider.name", "openai")
                sp.set_attribute("gen_ai.request.model", "gpt-5")
                sp.set_attribute("gen_ai.response.model", "gpt-5")
                sp.set_attribute("gen_ai.usage.input_tokens", 120)
                sp.set_attribute("gen_ai.usage.output_tokens", 900)
                sp.set_attribute("gen_ai.usage.reasoning_tokens" if scen == "syn_nonstandard"
                                 else "gen_ai.usage.reasoning.output_tokens", 640)
        elif scen == "ant_ollm_1h":
            from opentelemetry.instrumentation.anthropic import AnthropicInstrumentor
            tp, mem = otel(service, AnthropicInstrumentor)
            anthropic_call(base, "cache_write_1h")
        elif scen == "ant_oinf_mixed":
            from openinference.instrumentation.anthropic import AnthropicInstrumentor
            tp, mem = otel(service, AnthropicInstrumentor)
            anthropic_call(base, "cache_write_mixed")
        elif scen == "gem_contrib_cached":
            from opentelemetry.instrumentation.google_genai import GoogleGenAiSdkInstrumentor
            tp, mem = otel(service, GoogleGenAiSdkInstrumentor)
            from google import genai
            from google.genai import types
            gclient = genai.Client(api_key="mock", http_options=types.HttpOptions(
                base_url=base, headers={"x-tracecheck-scenario": "cached"}))
            gclient.models.generate_content(
                model="gemini-2.5-pro", contents="hi", config=types.GenerateContentConfig(system_instruction=SYSTEM))
        elif scen == "native_observe_gen_1h":
            return native_observe_gen(base, service)
        else:
            raise SystemExit(f"unknown scenario {scen}")
    except Exception as e:  # record, do not hide
        err = f"{type(e).__name__}: {e}"
    flushed = tp.force_flush(30000) if tp else None
    if tp:
        tp.shutdown()
    emit(scen, service, err, flushed, mem.get_finished_spans() if mem else [])


def emit(scen, service, err, flushed, spans):
    out = []
    for s in spans:
        a = dict(s.attributes or {})
        out.append({
            "name": s.name,
            "trace_id": format(s.context.trace_id, "032x"),
            "span_id": format(s.context.span_id, "016x"),
            "parent_span_id": format(s.parent.span_id, "016x") if s.parent else None,
            "scope": s.instrumentation_scope.name if s.instrumentation_scope else None,
            "usage_attrs": {k: v for k, v in a.items()
                            if any(t in k for t in ("token", "usage", "cache", "reasoning", "model"))
                            and len(str(v)) < 400},
        })
    print(json.dumps({"scenario": scen, "service": service, "error": err, "flushed": flushed,
                      "t": time.time(), "sent_spans": out}, default=str))


def native_observe_gen(base, service):
    s = secrets()
    os.environ["LANGFUSE_PUBLIC_KEY"] = s["LANGFUSE_PUBLIC_KEY"]
    os.environ["LANGFUSE_SECRET_KEY"] = s["LANGFUSE_SECRET_KEY"]
    os.environ["LANGFUSE_HOST"] = os.environ["LANGFUSE_BASE_URL"] = s["LANGFUSE_HOST"].rstrip("/")
    from langfuse import get_client, observe
    from opentelemetry import trace
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    lf = get_client()
    mem = InMemorySpanExporter()
    trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(mem))

    @observe(name=service, as_type="generation")
    def run():
        r = anthropic_call(base, "cache_write_1h")
        u = r.usage
        lf.update_current_generation(model="claude-sonnet-4-5", usage_details={
            "input": u.input_tokens, "output": u.output_tokens,
            "input_cache_creation_1h": u.cache_creation.ephemeral_1h_input_tokens})

    err = None
    try:
        run()
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    lf.flush()
    lf.shutdown()
    emit("native_observe_gen_1h", service, err, True, mem.get_finished_spans())


if __name__ == "__main__":
    main()
