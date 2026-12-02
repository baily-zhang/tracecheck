"""Reviewer's independent single-scenario runner (does not import the original agent's scripts).

Usage:
  python rev_one.py otlp <provider> <stack> <case> <mock_url> <service_name> [--otel-off]
  python rev_one.py wrap <provider> <case> <mock_url> <slug>
  python rev_one.py grpc <service_name>

Credentials are read from ~/.tracecheck-secrets/langsmith.env into memory only.
Prints one JSON line (no secrets).
"""

from __future__ import annotations

import json
import os
import sys

PROJECT = "tracecheck"
SYS = "You are a helpful assistant. " * 300


def secrets() -> dict[str, str]:
    env = {}
    with open(os.path.expanduser("~/.tracecheck-secrets/langsmith.env")) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.removeprefix("export ").strip()] = v.strip().strip("\"'")
    env.setdefault("LANGSMITH_ENDPOINT", "https://api.smith.langchain.com")
    return env


def anthropic_call(client, case: str):
    mode, scen, style = {
        "create/cache_read": ("create", "cache_read", None),
        "create/cache_write_1h": ("create", "cache_write_1h", None),
        "create_stream/cumulative": ("stream", "cache_read", "cumulative"),
    }[case]
    h = {"x-tracecheck-scenario": scen}
    if style:
        h["x-tracecheck-delta-style"] = style
    cc = {"type": "ephemeral", **({"ttl": "1h"} if scen == "cache_write_1h" else {})}
    kw = dict(model="claude-sonnet-4-5", max_tokens=200,
              system=[{"type": "text", "text": SYS, "cache_control": cc}],
              messages=[{"role": "user", "content": "hi"}], extra_headers=h)
    if mode == "create":
        client.messages.create(**kw)
    else:
        for _ in client.messages.create(stream=True, **kw):
            pass


def openai_call(client, case: str):
    assert case == "chat/cached"
    client.chat.completions.create(
        model="gpt-5", extra_headers={"x-tracecheck-scenario": "cached"},
        messages=[{"role": "system", "content": SYS}, {"role": "user", "content": "hi"}])


def gemini_call(client, case: str):
    from google.genai import types
    assert case == "generate/thinking"
    client.models.generate_content(model="gemini-2.5-pro", contents="hi",
                                   config=types.GenerateContentConfig(system_instruction=SYS))


def otlp(provider, stack, case, url, service, otel_off):
    if otel_off:
        os.environ["ANTHROPIC_OPEN_TELEMETRY"] = "false"
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    s = secrets()
    tp = TracerProvider(resource=Resource.create({"service.name": service}))
    mem = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(mem))
    tp.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(
        endpoint=s["LANGSMITH_ENDPOINT"].rstrip("/") + "/otel/v1/traces",
        headers={"x-api-key": s["LANGSMITH_API_KEY"], "Langsmith-Project": PROJECT})))
    trace.set_tracer_provider(tp)
    if stack == "openllmetry":
        from opentelemetry.instrumentation.anthropic import AnthropicInstrumentor
        AnthropicInstrumentor().instrument(tracer_provider=tp)
    elif stack == "openinference" and provider == "anthropic":
        from openinference.instrumentation.anthropic import AnthropicInstrumentor
        AnthropicInstrumentor().instrument(tracer_provider=tp)
    elif stack == "openinference" and provider == "openai":
        from openinference.instrumentation.openai import OpenAIInstrumentor
        OpenAIInstrumentor().instrument(tracer_provider=tp)
    err = None
    try:
        if provider == "anthropic":
            import anthropic
            anthropic_call(anthropic.Anthropic(api_key="x", base_url=url), case)
        else:
            import openai
            openai_call(openai.OpenAI(api_key="x", base_url=url + "/v1"), case)
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    ok = tp.force_flush(30000)
    tp.shutdown()
    spans = [{
        "name": sp.name,
        "scope": sp.instrumentation_scope.name if sp.instrumentation_scope else None,
        "trace_id": format(sp.context.trace_id, "032x"),
        "span_id": format(sp.context.span_id, "016x"),
        "usage_attrs": {k: v for k, v in (sp.attributes or {}).items()
                        if any(t in k for t in ("token", "cache", "usage", "model"))},
    } for sp in mem.get_finished_spans()]
    return {"kind": "otlp", "service": service, "error": err, "flush_ok": ok, "spans": spans}


def wrap(provider, case, url, slug):
    s = secrets()
    os.environ.update(LANGSMITH_TRACING="true", LANGSMITH_PROJECT=PROJECT,
                      LANGSMITH_ENDPOINT=s["LANGSMITH_ENDPOINT"], LANGSMITH_API_KEY=s["LANGSMITH_API_KEY"])
    from langsmith import Client
    from langsmith import wrappers
    ls = Client(api_url=s["LANGSMITH_ENDPOINT"], api_key=s["LANGSMITH_API_KEY"])
    extra = {"client": ls, "tags": [slug], "metadata": {"rev_slug": slug}}
    err = None
    try:
        if provider == "anthropic":
            import anthropic
            anthropic_call(wrappers.wrap_anthropic(anthropic.Anthropic(api_key="x", base_url=url),
                                                   tracing_extra=extra), case)
        else:
            from google import genai
            from google.genai import types
            raw = genai.Client(api_key="x", http_options=types.HttpOptions(
                base_url=url, headers={"x-tracecheck-scenario": "thinking"}))
            gemini_call(wrappers.wrap_gemini(raw, tracing_extra=extra), case)
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    ls.flush()
    return {"kind": "wrap", "slug": slug, "error": err}


def grpc(service):
    """Real OTLP/gRPC export (HTTP/2) to api.smith.langchain.com:443."""
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SpanExportResult
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor

    s = secrets()
    host = s["LANGSMITH_ENDPOINT"].split("://", 1)[-1].rstrip("/")
    tp = TracerProvider(resource=Resource.create({"service.name": service}))
    mem = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(mem))
    with tp.get_tracer("rev.grpc").start_as_current_span("rev.grpc.probe"):
        pass
    exp = OTLPSpanExporter(endpoint=f"{host}:443", insecure=False, timeout=15,
                           headers=(("x-api-key", s["LANGSMITH_API_KEY"]), ("langsmith-project", PROJECT)))
    res = exp.export(mem.get_finished_spans())
    exp.shutdown()
    return {"kind": "grpc", "service": service, "export_result": res.name,
            "success": res == SpanExportResult.SUCCESS,
            "trace_id": format(mem.get_finished_spans()[0].context.trace_id, "032x")}


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "otlp":
        out = otlp(a[1], a[2], a[3], a[4], a[5], "--otel-off" in a)
    elif a[0] == "wrap":
        out = wrap(a[1], a[2], a[3], a[4])
    else:
        out = grpc(a[1])
    print(json.dumps(out, default=str))
