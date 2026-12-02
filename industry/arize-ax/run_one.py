"""Run a single tracecheck scenario against a local mock and export OTLP spans to Arize AX.

Usage:
  python run_one.py <provider> <stack> <case_id> <mock_base_url> [--transport grpc|http] [--model NAME] [--anthropic-otel-off]
"""

import argparse
import importlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import ax_common

LONG_SYSTEM = "You are a helpful assistant. " * 300

INSTRUMENTORS = {
    ("anthropic", "openinference"): ("openinference.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("anthropic", "openllmetry"): ("opentelemetry.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("openai", "openinference"): ("openinference.instrumentation.openai", "OpenAIInstrumentor"),
    ("openai", "openllmetry"): ("opentelemetry.instrumentation.openai", "OpenAIInstrumentor"),
    ("gemini", "openinference"): ("openinference.instrumentation.google_genai", "GoogleGenAIInstrumentor"),
    ("gemini", "openllmetry"): ("opentelemetry.instrumentation.google_generativeai", "GoogleGenerativeAiInstrumentor"),
}


def setup_telemetry(transport: str, stack: str, provider_name: str):
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    headers = ax_common.otlp_headers()
    resource = Resource.create({
        "openinference.project.name": ax_common.PROJECT_NAME,
    })

    mem_spans = InMemorySpanExporter()
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(SimpleSpanProcessor(mem_spans))

    if transport == "grpc":
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        exporter = OTLPSpanExporter(
            endpoint=ax_common.OTLP_GRPC_ENDPOINT,
            headers=list(headers.items()),
            timeout=30,
        )
    elif transport == "http":
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        exporter = OTLPSpanExporter(
            endpoint=ax_common.OTLP_HTTP_ENDPOINT,
            headers=headers,
            timeout=30,
        )
    else:
        raise ValueError(f"Unknown transport: {transport}")

    tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(tracer_provider)

    mod, cls = INSTRUMENTORS[(provider_name, stack)]
    getattr(importlib.import_module(mod), cls)().instrument(tracer_provider=tracer_provider)
    return tracer_provider, mem_spans


def run_anthropic_case(base_url: str, case_id: str, model_override: str | None = None):
    import anthropic

    client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
    cases = {
        "create/cache_write": ("create", "cache_write", None),
        "create/cache_read": ("create", "cache_read", None),
        "create_stream/cumulative": ("create_stream", "cache_read", "cumulative"),
        "create/thinking": ("create", "thinking", None),
        "create/cache_write_1h": ("create", "cache_write_1h", None),
        "create/cache_write_mixed": ("create", "cache_write_mixed", None),
    }
    mode, scenario, delta_style = cases[case_id]
    headers = {"x-tracecheck-scenario": scenario}
    if delta_style:
        headers["x-tracecheck-delta-style"] = delta_style
    thinking = scenario == "thinking"
    ttl = "1h" if scenario.startswith("cache_write_") else None
    extra = {"thinking": {"type": "enabled", "budget_tokens": 1024}} if thinking else {}
    cache_control = {"type": "ephemeral", **({"ttl": ttl} if ttl else {})}
    kwargs = dict(
        **extra,
        model=model_override or "claude-sonnet-4-5",
        max_tokens=2000 if thinking else 200,
        system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": cache_control}],
        messages=[{"role": "user", "content": "hi"}],
        extra_headers=headers,
    )
    if mode == "create":
        client.messages.create(**kwargs)
    elif mode == "create_stream":
        for _ in client.messages.create(stream=True, **kwargs):
            pass


def run_openai_case(base_url: str, case_id: str, model_override: str | None = None):
    import openai

    client = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")
    cases = {
        "chat/cached": ("chat", "cached"),
        "chat/reasoning": ("chat", "reasoning"),
        "chat_stream_no_usage/cached": ("chat_stream", "cached"),
        "chat_stream_usage/cached": ("chat_stream_usage", "cached"),
        "responses/reasoning": ("responses", "reasoning"),
    }
    mode, scenario = cases[case_id]
    headers = {"x-tracecheck-scenario": scenario}
    msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]
    kw = dict(model=model_override or "gpt-5", extra_headers=headers)
    if mode == "chat":
        client.chat.completions.create(messages=msgs, **kw)
    elif mode == "chat_stream_usage":
        for _ in client.chat.completions.create(
            messages=msgs, stream=True, stream_options={"include_usage": True}, **kw
        ):
            pass
    elif mode == "chat_stream":
        for _ in client.chat.completions.create(messages=msgs, stream=True, **kw):
            pass
    elif mode == "responses":
        client.responses.create(instructions=LONG_SYSTEM, input="hi", **kw)


def run_gemini_case(base_url: str, case_id: str, model_override: str | None = None):
    from google import genai
    from google.genai import types

    cases = {
        "generate/cached": "cached",
        "generate/thinking": "thinking",
    }
    scenario = cases[case_id]
    headers = {"x-tracecheck-scenario": scenario}
    client = genai.Client(
        api_key="test-key",
        http_options=types.HttpOptions(base_url=base_url, headers=headers),
    )
    config = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
    client.models.generate_content(
        model=model_override or "gemini-2.5-pro",
        contents="hi",
        config=config,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("provider")
    ap.add_argument("stack")
    ap.add_argument("case_id")
    ap.add_argument("mock_base_url")
    ap.add_argument("--transport", default="grpc", choices=["grpc", "http"])
    ap.add_argument("--model", default=None)
    ap.add_argument("--anthropic-otel-off", action="store_true")
    args = ap.parse_args()

    if args.anthropic_otel_off:
        os.environ["ANTHROPIC_OPEN_TELEMETRY"] = "false"

    t0 = time.time()
    tp, mem_spans = setup_telemetry(args.transport, args.stack, args.provider)
    err = None
    try:
        if args.provider == "anthropic":
            run_anthropic_case(args.mock_base_url, args.case_id, args.model)
        elif args.provider == "openai":
            run_openai_case(args.mock_base_url, args.case_id, args.model)
        elif args.provider == "gemini":
            run_gemini_case(args.mock_base_url, args.case_id, args.model)
        else:
            raise ValueError(f"Unknown provider: {args.provider}")
    except Exception as e:
        err = f"{type(e).__name__}: {e}"

    flush_ok = tp.force_flush(timeout_millis=30000)
    tp.shutdown()
    elapsed = time.time() - t0

    spans_out = []
    for s in mem_spans.get_finished_spans():
        attrs = dict(s.attributes or {})
        interesting_attrs = {
            k: v for k, v in attrs.items()
            if any(tok in k for tok in (
                "token", "cost", "usage", "cache", "reasoning", "model",
                "provider", "system", "openinference", "gen_ai.operation", "anthropic."
            ))
            and len(str(v)) < 500
        }
        spans_out.append({
            "name": s.name,
            "trace_id": format(s.context.trace_id, "032x"),
            "span_id": format(s.context.span_id, "016x"),
            "parent_span_id": format(s.parent.span_id, "016x") if s.parent else None,
            "scope": s.instrumentation_scope.name if s.instrumentation_scope else None,
            "status": s.status.status_code.name,
            "interesting_attrs": interesting_attrs,
            "all_attr_keys": sorted(attrs.keys()),
        })

    result = {
        "provider": args.provider,
        "stack": args.stack,
        "case_id": args.case_id,
        "transport": args.transport,
        "model_override": args.model,
        "anthropic_otel_off": args.anthropic_otel_off,
        "error": err,
        "flush_ok": flush_ok,
        "elapsed_s": round(elapsed, 3),
        "sent_spans": spans_out,
    }
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
