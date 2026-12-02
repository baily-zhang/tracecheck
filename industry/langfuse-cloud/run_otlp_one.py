"""Run a single tracecheck scenario against a local mock and export to Langfuse Cloud OTLP.

Usage:
  python run_otlp_one.py <provider> <stack> <case_id> <mock_base_url> <service_name> [--anthropic-otel-off]

Providers: anthropic, openai, gemini, synthetic
Stacks: openllmetry, openinference, sdk_only, otel-contrib@genai2, synthetic
"""

import argparse
import importlib
import importlib.metadata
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

import lf_common

LONG_SYSTEM = "You are a helpful assistant. " * 300

INSTRUMENTORS = {
    ("anthropic", "openllmetry"): ("opentelemetry.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("anthropic", "openinference"): ("openinference.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("openai", "openllmetry"): ("opentelemetry.instrumentation.openai", "OpenAIInstrumentor"),
    ("openai", "openinference"): ("openinference.instrumentation.openai", "OpenAIInstrumentor"),
    ("gemini", "openllmetry"): ("opentelemetry.instrumentation.google_generativeai", "GoogleGenerativeAiInstrumentor"),
    ("gemini", "openinference"): ("openinference.instrumentation.google_genai", "GoogleGenAIInstrumentor"),
    ("gemini", "otel-contrib@genai2"): ("opentelemetry.instrumentation.google_genai", "GoogleGenAiSdkInstrumentor"),
}


def pkg_versions() -> dict[str, str]:
    pkgs = [
        "anthropic",
        "openai",
        "google-genai",
        "opentelemetry-sdk",
        "opentelemetry-exporter-otlp-proto-http",
        "opentelemetry-instrumentation-anthropic",
        "opentelemetry-instrumentation-openai",
        "opentelemetry-instrumentation-google-generativeai",
        "opentelemetry-instrumentation-google-genai",
        "openinference-instrumentation-anthropic",
        "openinference-instrumentation-openai",
        "openinference-instrumentation-google-genai",
    ]
    out = {}
    for p in pkgs:
        try:
            out[p] = importlib.metadata.version(p)
        except importlib.metadata.PackageNotFoundError:
            pass
    return out


def setup_telemetry(service_name: str, stack: str, provider_name: str):
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    secrets = lf_common.load_secrets()
    endpoint = lf_common.otlp_traces_url(secrets)
    headers = {"Authorization": f"Basic {lf_common.basic_auth_b64(secrets)}"}

    resource = Resource.create({
        "service.name": service_name,
        "deployment.environment": "tracecheck",
    })

    mem_spans = InMemorySpanExporter()
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(SimpleSpanProcessor(mem_spans))
    tracer_provider.add_span_processor(
        SimpleSpanProcessor(OTLPSpanExporter(endpoint=endpoint, headers=headers, timeout=30))
    )
    trace.set_tracer_provider(tracer_provider)

    if (provider_name, stack) in INSTRUMENTORS:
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
    client.models.generate_content(model="gemini-2.5-pro", contents="hi", config=config)


def run_synthetic_case(case_id: str):
    from opentelemetry import trace

    tracer = trace.get_tracer("tracecheck.synthetic")
    if case_id == "openai_reasoning_spec":
        with tracer.start_as_current_span("chat gpt-5") as span:
            span.set_attribute("gen_ai.operation.name", "chat")
            span.set_attribute("gen_ai.provider.name", "openai")
            span.set_attribute("gen_ai.request.model", "gpt-5")
            span.set_attribute("gen_ai.response.model", "gpt-5")
            span.set_attribute("gen_ai.usage.input_tokens", 120)
            span.set_attribute("gen_ai.usage.output_tokens", 900)
            span.set_attribute("gen_ai.usage.reasoning.output_tokens", 640)
    elif case_id == "openai_reasoning_nonstandard":
        with tracer.start_as_current_span("chat gpt-5") as span:
            span.set_attribute("gen_ai.operation.name", "chat")
            span.set_attribute("gen_ai.provider.name", "openai")
            span.set_attribute("gen_ai.request.model", "gpt-5")
            span.set_attribute("gen_ai.response.model", "gpt-5")
            span.set_attribute("gen_ai.usage.input_tokens", 120)
            span.set_attribute("gen_ai.usage.output_tokens", 900)
            span.set_attribute("gen_ai.usage.reasoning_tokens", 640)
    else:
        raise ValueError(f"Unknown synthetic case: {case_id}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("provider")
    ap.add_argument("stack")
    ap.add_argument("case_id")
    ap.add_argument("mock_base_url")
    ap.add_argument("service_name")
    ap.add_argument("--anthropic-otel-off", action="store_true")
    args = ap.parse_args()

    if args.anthropic_otel_off:
        os.environ["ANTHROPIC_OPEN_TELEMETRY"] = "false"

    t0 = time.time()
    tp, mem_spans = setup_telemetry(args.service_name, args.stack, args.provider)
    err = None
    try:
        if args.provider == "anthropic":
            run_anthropic_case(args.mock_base_url, args.case_id)
        elif args.provider == "openai":
            run_openai_case(args.mock_base_url, args.case_id)
        elif args.provider == "gemini":
            run_gemini_case(args.mock_base_url, args.case_id)
        elif args.provider == "synthetic":
            run_synthetic_case(args.case_id)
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
            if any(tok in k for tok in ("token", "cost", "usage", "cache", "reasoning", "model", "provider", "operation"))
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
        "provider": args.provider,
        "stack": args.stack,
        "case_id": args.case_id,
        "service_name": args.service_name,
        "anthropic_otel_off": args.anthropic_otel_off,
        "error": err,
        "flush_ok": flush_ok,
        "elapsed_s": round(elapsed, 3),
        "t_start": t0,
        "t_end": time.time(),
        "packages": pkg_versions(),
        "sent_spans": spans_out,
    }
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
