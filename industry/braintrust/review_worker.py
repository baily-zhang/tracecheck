"""Independent review worker (cross-validation of RESULT.md). Runs ONE call inside a stack venv.

argv: kind provider stack case base_url svc [flags...]
  kind: otlp | native
  flags: otel_off, outer, also_otlp (native + active OTLP exporter)
Prints one line "RV_JSON:{...}" with trace ids / root span id. Never prints credentials.
"""

import json
import os
import sys

kind, provider, stack, case, base_url, svc = sys.argv[1:7]
flags = set(sys.argv[7:])
if "otel_off" in flags:
    os.environ["ANTHROPIC_OPEN_TELEMETRY"] = "false"


def secrets():
    env = {}
    with open(os.path.expanduser("~/.tracecheck-secrets/braintrust.env"), encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if ln and not ln.startswith("#") and "=" in ln:
                k, v = ln.split("=", 1)
                env[k.removeprefix("export ").strip()] = v.strip().strip("\"'")
    return env


S = secrets()
SYSTEM = "You are a helpful assistant. " * 300
mem = tp = None

if kind == "otlp" or "also_otlp" in flags:
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    mem = InMemorySpanExporter()
    tp = TracerProvider(resource=Resource.create({"service.name": svc}))
    tp.add_span_processor(SimpleSpanProcessor(mem))
    tp.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(
        endpoint="https://api.braintrust.dev/otel/v1/traces",
        headers={"Authorization": f"Bearer {S['BRAINTRUST_API_KEY']}", "x-bt-parent": "project_name:tracecheck"},
        timeout=30,
    )))
    trace.set_tracer_provider(tp)
    if kind == "otlp":
        if stack == "openlit":
            import openlit
            openlit.init(environment="tracecheck", application_name=svc, service_name=svc,
                         disable_metrics=True, disable_events=True, disable_batch=True)
        elif stack == "openllmetry":
            mod = {"anthropic": "opentelemetry.instrumentation.anthropic",
                   "openai": "opentelemetry.instrumentation.openai"}[provider]
            cls = {"anthropic": "AnthropicInstrumentor", "openai": "OpenAIInstrumentor"}[provider]
            getattr(__import__(mod, fromlist=[cls]), cls)().instrument(tracer_provider=tp)
        elif stack == "openinference":
            mod = {"anthropic": "openinference.instrumentation.anthropic",
                   "openai": "openinference.instrumentation.openai"}[provider]
            cls = {"anthropic": "AnthropicInstrumentor", "openai": "OpenAIInstrumentor"}[provider]
            getattr(__import__(mod, fromlist=[cls]), cls)().instrument(tracer_provider=tp)
        # sdk_only: Anthropic SDK built-in OTel only


def call():
    if provider == "anthropic":
        import anthropic
        client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
        if kind == "native":
            from braintrust import wrap_anthropic
            client = wrap_anthropic(client)
        mode, scen = case.split("/")
        style = None
        if mode == "create_stream" and scen in ("cumulative", "output_only"):
            style, scen = scen, "cache_read"
        elif mode == "create_stream":
            style = "cumulative"
        hdr = {"x-tracecheck-scenario": scen}
        if style:
            hdr["x-tracecheck-delta-style"] = style
        cc = {"type": "ephemeral"}
        if scen.startswith("cache_write_"):
            cc["ttl"] = "1h"
        kw = dict(model="claude-sonnet-4-5", max_tokens=200,
                  system=[{"type": "text", "text": SYSTEM, "cache_control": cc}],
                  messages=[{"role": "user", "content": "hi"}], extra_headers=hdr)
        if scen == "thinking":
            kw.update(max_tokens=2000, thinking={"type": "enabled", "budget_tokens": 1024})
        if mode == "create_stream":
            for _ in client.messages.create(stream=True, **kw):
                pass
        else:
            client.messages.create(**kw)
    elif provider == "openai":
        import openai
        client = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")
        if kind == "native":
            from braintrust import wrap_openai
            client = wrap_openai(client)
        mode, scen = case.split("/")
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "hi"}]
        kw = dict(model="gpt-5", messages=msgs, extra_headers={"x-tracecheck-scenario": scen})
        if mode == "chat":
            client.chat.completions.create(**kw)
        elif mode == "chat_stream_no_usage":
            for _ in client.chat.completions.create(stream=True, **kw):
                pass
        else:
            raise ValueError(case)


err = None
root = None
if kind == "native":
    import braintrust
    logger = braintrust.init_logger(project="tracecheck", api_key=S["BRAINTRUST_API_KEY"],
                                    org_name=S["BRAINTRUST_ORG"], async_flush=False)
    with logger.start_span(name=svc, type="task", metadata={"rv_svc": svc}) as span:
        root = span.root_span_id
        try:
            call()
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
    logger.flush()
else:
    try:
        if "outer" in flags:
            with tp.get_tracer("review.outer").start_as_current_span(f"app.{svc}"):
                call()
        else:
            call()
    except Exception as e:
        err = f"{type(e).__name__}: {e}"

sent = []
if tp is not None:
    tp.force_flush(30000)
    for s in mem.get_finished_spans():
        sent.append({"name": s.name, "scope": s.instrumentation_scope.name,
                     "trace_id": format(s.context.trace_id, "032x"),
                     "span_id": format(s.context.span_id, "016x"),
                     "parent": format(s.parent.span_id, "016x") if s.parent else None,
                     "usage_attrs": {k: v for k, v in (s.attributes or {}).items()
                                     if any(t in k for t in ("token", "usage", "cache", "cost"))},
                     "n_events": len(s.events)})
    tp.shutdown()
print("RV_JSON:" + json.dumps({"svc": svc, "root_span_id": root, "sent": sent, "error": err}, default=str))
