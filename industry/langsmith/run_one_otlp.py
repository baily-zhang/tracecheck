"""Run a single tracecheck OTLP scenario against a local mock and export to LangSmith OTLP.

Usage:
  python run_one_otlp.py <provider> <stack> <case_id> <mock_base_url> <service_name> [--anthropic-otel-off]

Providers: anthropic, openai, gemini
Stacks: openllmetry, openinference, anthropic-native
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
for p in (HERE, REPO):
    if p not in sys.path:
        sys.path.insert(0, p)

import ls_common

LONG_SYSTEM = "You are a helpful assistant. " * 300

INSTRUMENTORS = {
    ("anthropic", "openllmetry"): ("opentelemetry.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("anthropic", "openinference"): ("openinference.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("openai", "openllmetry"): ("opentelemetry.instrumentation.openai", "OpenAIInstrumentor"),
    ("openai", "openinference"): ("openinference.instrumentation.openai", "OpenAIInstrumentor"),
    ("gemini", "openllmetry"): ("opentelemetry.instrumentation.google_generativeai", "GoogleGenerativeAiInstrumentor"),
    ("gemini", "openinference"): ("openinference.instrumentation.google_genai", "GoogleGenAIInstrumentor"),
}


def setup_telemetry(service_name: str, stack: str, provider_name: str, project: str):
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    secrets = ls_common.load_secrets()
    resource = Resource.create({
        "service.name": service_name,
        "deployment.environment": "tracecheck",
    })

    mem_spans = InMemorySpanExporter()
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(SimpleSpanProcessor(mem_spans))

    otlp_span_exp = OTLPSpanExporter(
        endpoint=ls_common.otlp_traces_url(secrets),
        headers=ls_common.otlp_headers(project=project, secrets=secrets),
        timeout=30,
    )
    tracer_provider.add_span_processor(SimpleSpanProcessor(otlp_span_exp))
    trace.set_tracer_provider(tracer_provider)

    if stack != "anthropic-native":
        mod, cls = INSTRUMENTORS[(provider_name, stack)]
        getattr(importlib.import_module(mod), cls)().instrument(tracer_provider=tracer_provider)

    return tracer_provider, mem_spans


def run_anthropic_case(base_url: str, case_id: str):
    import anthropic

    client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
    cases = {
        "create/cache_write": ("create", "cache_write", None),
        "create/cache_read": ("create", "cache_read", None),
        "create_stream/cumulative": ("create_stream", "cache_read", "cumulative"),
        "create_stream/output_only": ("create_stream", "cache_read", "output_only"),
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
        model="claude-sonnet-4-5",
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


def run_openai_case(base_url: str, case_id: str):
    import openai

    client = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")
    cases = {
        "chat/cached": ("chat", "cached"),
        "chat/reasoning": ("chat", "reasoning"),
        "chat_stream_usage/cached": ("chat_stream_usage", "cached"),
        "chat_stream_no_usage/cached": ("chat_stream", "cached"),
        "responses/cached": ("responses", "cached"),
        "responses/reasoning": ("responses", "reasoning"),
    }
    mode, scenario = cases[case_id]
    headers = {"x-tracecheck-scenario": scenario}
    msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]
    kw = dict(model="gpt-5", extra_headers=headers)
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


def run_gemini_case(base_url: str, case_id: str):
    from google import genai
    from google.genai import types

    cases = {
        "generate/cached": ("generate", "cached"),
        "generate/thinking": ("generate", "thinking"),
        "stream/thinking": ("stream", "thinking"),
    }
    mode, scenario = cases[case_id]
    headers = {"x-tracecheck-scenario": scenario}
    client = genai.Client(
        api_key="test-key",
        http_options=types.HttpOptions(base_url=base_url, headers=headers),
    )
    config = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
    if mode == "generate":
        client.models.generate_content(model="gemini-2.5-pro", contents="hi", config=config)
    else:
        for _ in client.models.generate_content_stream(model="gemini-2.5-pro", contents="hi", config=config):
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("provider")
    ap.add_argument("stack")
    ap.add_argument("case_id")
    ap.add_argument("mock_base_url")
    ap.add_argument("service_name")
    ap.add_argument("--project", default=ls_common.DEFAULT_PROJECT)
    ap.add_argument("--anthropic-otel-off", action="store_true")
    args = ap.parse_args()

    if args.anthropic_otel_off:
        os.environ["ANTHROPIC_OPEN_TELEMETRY"] = "false"

    t0 = time.time()
    tp, mem_spans = setup_telemetry(args.service_name, args.stack, args.provider, args.project)
    err = None
    try:
        if args.provider == "anthropic":
            run_anthropic_case(args.mock_base_url, args.case_id)
        elif args.provider == "openai":
            run_openai_case(args.mock_base_url, args.case_id)
        elif args.provider == "gemini":
            run_gemini_case(args.mock_base_url, args.case_id)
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
        usage_attrs = {
            k: v for k, v in attrs.items()
            if any(tok in k for tok in ("token", "cost", "usage", "cache", "reasoning", "model", "provider", "system", "kind"))
            and len(str(v)) < 500
        }
        spans_out.append({
            "name": s.name,
            "trace_id": format(s.context.trace_id, "032x"),
            "span_id": format(s.context.span_id, "016x"),
            "parent_span_id": format(s.parent.span_id, "016x") if s.parent else None,
            "scope": s.instrumentation_scope.name if s.instrumentation_scope else None,
            "status": s.status.status_code.name,
            "usage_attrs": usage_attrs,
        })

    result = {
        "mode": "otlp",
        "provider": args.provider,
        "stack": args.stack,
        "case_id": args.case_id,
        "service_name": args.service_name,
        "anthropic_otel_off": args.anthropic_otel_off,
        "error": err,
        "flush_ok": flush_ok,
        "elapsed_s": round(elapsed, 3),
        "timestamp": int(time.time()),
        "sent_spans": spans_out,
    }
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
