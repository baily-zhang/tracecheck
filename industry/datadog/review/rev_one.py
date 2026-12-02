"""Independent reviewer runner: one scenario -> local mock -> Datadog LLM Observability.

Does NOT import the original agent's dd_common/run_otlp/run_ddtrace.
Credentials are read from ~/.tracecheck-secrets/datadog.env into memory only.

  python rev_one.py otlp <stack: ollm|none> <provider> <case> <base_url> <ml_app> [--sdk-otel-off] [--no-llmobs-flag]
  python rev_one.py ddtrace <provider> <case> <base_url> <ml_app>
"""

import json
import os
import sys

SYSTEM = "You are a helpful assistant. " * 300


def secrets() -> dict:
    out = {}
    with open(os.path.expanduser("~/.tracecheck-secrets/datadog.env")) as f:
        for ln in f:
            ln = ln.strip()
            if ln and not ln.startswith("#") and "=" in ln:
                k, v = ln.split("=", 1)
                out[k.removeprefix("export ").strip()] = v.strip().strip("'\"")
    out.setdefault("DD_SITE", "datadoghq.com")
    return out


def anthropic_call(base_url: str, case: str):
    import anthropic

    mode, scen = case.split("/")
    hdr = {"x-tracecheck-scenario": scen}
    if mode == "create_stream":
        hdr["x-tracecheck-delta-style"] = "cumulative"
    cc = {"type": "ephemeral"}
    if scen in ("cache_write_1h", "cache_write_mixed"):
        cc["ttl"] = "1h"
    kw = dict(
        model="claude-sonnet-4-5",
        max_tokens=2000 if scen == "thinking" else 200,
        system=[{"type": "text", "text": SYSTEM, "cache_control": cc}],
        messages=[{"role": "user", "content": "hi"}],
        extra_headers=hdr,
    )
    if scen == "thinking":
        kw["thinking"] = {"type": "enabled", "budget_tokens": 1024}
    c = anthropic.Anthropic(api_key="test-key", base_url=base_url)
    if mode == "create_stream":
        for _ in c.messages.create(stream=True, **kw):
            pass
    else:
        c.messages.create(**kw)


def openai_call(base_url: str, case: str):
    import openai

    c = openai.OpenAI(api_key="test-key", base_url=base_url + "/v1")
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "hi"}]
    hdr = {"x-tracecheck-scenario": "cached"}
    if case == "chat/cached":
        c.chat.completions.create(model="gpt-5", messages=msgs, extra_headers=hdr)
    elif case == "chat_stream_usage_false/cached":
        for _ in c.chat.completions.create(model="gpt-5", messages=msgs, stream=True,
                                           stream_options={"include_usage": False}, extra_headers=hdr):
            pass
    else:
        raise ValueError(case)


def gemini_call(base_url: str, case: str):
    from google import genai
    from google.genai import types

    scen = case.split("/")[1]
    c = genai.Client(api_key="test-key", http_options=types.HttpOptions(
        base_url=base_url, headers={"x-tracecheck-scenario": scen}))
    c.models.generate_content(model="gemini-2.5-pro", contents="hi",
                              config=types.GenerateContentConfig(system_instruction=SYSTEM))


CALLS = {"anthropic": anthropic_call, "openai": openai_call, "gemini": gemini_call}


def run_otlp(argv):
    stack, provider, case, base_url, ml_app = argv[:5]
    flags = set(argv[5:])
    if "--sdk-otel-off" in flags:
        os.environ["ANTHROPIC_OPEN_TELEMETRY"] = "false"
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    s = secrets()
    llmobs_flag = "--no-llmobs-flag" not in flags
    res = {"service.name": ml_app, "deployment.environment": "tracecheck-review"}
    hdrs = {"dd-api-key": s["DD_API_KEY"], "dd-otlp-source": "llmobs"}
    if llmobs_flag:
        res["dd_llmobs_enabled"] = "true"
        hdrs["DD-LLMObs-Enabled"] = "true"
        hdrs["dd-ml-app"] = ml_app
    tp = TracerProvider(resource=Resource.create(res))
    mem = InMemorySpanExporter()
    tp.add_span_processor(SimpleSpanProcessor(mem))
    tp.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(
        endpoint=f"https://otlp.{s['DD_SITE']}/v1/traces", headers=hdrs, timeout=30)))
    trace.set_tracer_provider(tp)
    if stack == "ollm":
        if provider == "anthropic":
            from opentelemetry.instrumentation.anthropic import AnthropicInstrumentor as I
        else:
            from opentelemetry.instrumentation.openai import OpenAIInstrumentor as I
        I().instrument(tracer_provider=tp)
    err = None
    try:
        CALLS[provider](base_url, case)
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    ok = tp.force_flush(30000)
    tp.shutdown()
    sent = []
    for sp in mem.get_finished_spans():
        a = {k: v for k, v in (sp.attributes or {}).items()
             if ("token" in k or "usage" in k or "model" in k) and len(str(v)) < 300}
        sent.append({"name": sp.name, "scope": sp.instrumentation_scope.name,
                     "trace_id": format(sp.context.trace_id, "032x"),
                     "parent": format(sp.parent.span_id, "016x") if sp.parent else None, "attrs": a})
    return {"error": err, "flush_ok": ok, "llmobs_flag": llmobs_flag, "sent": sent}


def run_ddtrace(argv):
    provider, case, base_url, ml_app = argv[:4]
    os.environ["DD_TRACE_GIT_METADATA_ENABLED"] = "false"
    from ddtrace.llmobs import LLMObs

    s = secrets()
    LLMObs.enable(ml_app=ml_app, integrations_enabled=True, agentless_enabled=True,
                  site=s["DD_SITE"], api_key=s["DD_API_KEY"], env="tracecheck-review", service=ml_app)
    err = None
    try:
        CALLS[provider](base_url, case)
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    LLMObs.flush()
    LLMObs.disable()
    return {"error": err}


if __name__ == "__main__":
    mode = sys.argv[1]
    out = run_otlp(sys.argv[2:]) if mode == "otlp" else run_ddtrace(sys.argv[2:])
    print("REV_RESULT " + json.dumps(out, default=str))
