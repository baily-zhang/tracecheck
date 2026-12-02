"""Run a single tracecheck LLM scenario against a local mock and export to Honeycomb OTLP/HTTP.

Usage:
  python run_one.py <provider> <stack> <case_id> <mock_base_url> <service_name>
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
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import hc_common

LONG_SYSTEM = "You are a helpful assistant. " * 300

INSTRUMENTORS = {
    ("anthropic", "openllmetry"): ("opentelemetry.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("anthropic", "openinference"): ("openinference.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("openai", "openllmetry"): ("opentelemetry.instrumentation.openai", "OpenAIInstrumentor"),
    ("openai", "openinference"): ("openinference.instrumentation.openai", "OpenAIInstrumentor"),
    ("gemini", "openllmetry"): ("opentelemetry.instrumentation.google_generativeai", "GoogleGenerativeAiInstrumentor"),
    ("gemini", "openinference"): ("openinference.instrumentation.google_genai", "GoogleGenAIInstrumentor"),
}


def setup_telemetry(service_name: str, stack: str, provider_name: str):
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    headers = hc_common.otlp_headers()
    rec_session = hc_common.RecordingSession()

    resource = Resource.create({
        "service.name": service_name,
        "deployment.environment": "tracecheck",
    })

    mem_spans = InMemorySpanExporter()
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(SimpleSpanProcessor(mem_spans))

    otlp_span_exp = OTLPSpanExporter(
        endpoint=hc_common.OTLP_TRACES_URL,
        headers=headers,
        timeout=30,
        session=rec_session,
    )
    tracer_provider.add_span_processor(SimpleSpanProcessor(otlp_span_exp))
    trace.set_tracer_provider(tracer_provider)

    mod, cls = INSTRUMENTORS[(provider_name, stack)]
    getattr(importlib.import_module(mod), cls)().instrument(tracer_provider=tracer_provider)

    return tracer_provider, mem_spans, rec_session


def run_anthropic_case(base_url: str, case_id: str) -> None:
    import anthropic

    client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
    cases = {
        "create/cache_write": ("create", "cache_write", None),
        "create/cache_read": ("create", "cache_read", None),
        "create_stream/cumulative": ("create_stream", "cache_read", "cumulative"),
        "create/thinking": ("create", "thinking", None),
        "create/cache_write_1h": ("create", "cache_write_1h", None),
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


def run_openai_case(base_url: str, case_id: str) -> None:
    import openai

    client = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")
    cases = {
        "chat/cached": ("chat", "cached"),
        "chat/reasoning": ("chat", "reasoning"),
        "chat_stream_no_usage/cached": ("chat_stream", "cached"),
    }
    mode, scenario = cases[case_id]
    headers = {"x-tracecheck-scenario": scenario}
    msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]
    kw = dict(model="gpt-5", extra_headers=headers)
    if mode == "chat":
        client.chat.completions.create(messages=msgs, **kw)
    elif mode == "chat_stream":
        for _ in client.chat.completions.create(messages=msgs, stream=True, **kw):
            pass


def run_gemini_case(base_url: str, case_id: str) -> None:
    from google import genai
    from google.genai import types

    cases = {
        "generate/thinking": "thinking",
        "generate/cached": "cached",
    }
    scenario = cases[case_id]
    headers = {"x-tracecheck-scenario": scenario}
    client = genai.Client(
        api_key="test-key",
        http_options=types.HttpOptions(base_url=base_url, headers=headers),
    )
    config = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
    client.models.generate_content(model="gemini-2.5-pro", contents="hi", config=config)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("provider")
    ap.add_argument("stack")
    ap.add_argument("case_id")
    ap.add_argument("mock_base_url")
    ap.add_argument("service_name")
    args = ap.parse_args()

    t0 = time.time()
    tp, mem_spans, rec_session = setup_telemetry(args.service_name, args.stack, args.provider)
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

    spans_out = [hc_common.summarize_span(s) for s in mem_spans.get_finished_spans()]
    result = {
        "provider": args.provider,
        "stack": args.stack,
        "case_id": args.case_id,
        "service_name": args.service_name,
        "error": err,
        "flush_trace_ok": flush_ok,
        "elapsed_s": round(elapsed, 3),
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "sent_spans": spans_out,
        "ingest_http_responses": rec_session.records,
    }
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
