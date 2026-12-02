"""Run a single tracecheck scenario and export OTLP/HTTP spans to W&B Weave.

Usage:
  python run_one_otlp.py <provider> <stack> <case_id> <mock_base_url> <run_id> [--auth basic|apikey] [--endpoint legacy|agents] [--anthropic-otel-off]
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

import weave_common

LONG_SYSTEM = "You are a helpful assistant. " * 300

INSTRUMENTORS = {
    ("anthropic", "openllmetry"): ("opentelemetry.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("anthropic", "openinference"): ("openinference.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("openai", "openllmetry"): ("opentelemetry.instrumentation.openai", "OpenAIInstrumentor"),
    ("openai", "openinference"): ("openinference.instrumentation.openai", "OpenAIInstrumentor"),
    ("gemini", "openllmetry"): ("opentelemetry.instrumentation.google_generativeai", "GoogleGenerativeAiInstrumentor"),
    ("gemini", "openinference"): ("openinference.instrumentation.google_genai", "GoogleGenAIInstrumentor"),
}


def setup_telemetry(provider_name: str, stack: str, case_id: str, run_id: str, auth_mode: str, endpoint_mode: str):
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    secrets = weave_common.load_secrets()
    endpoint = weave_common.OTLP_TRACES_URL if endpoint_mode == "legacy" else weave_common.OTLP_AGENTS_TRACES_URL

    res_attrs = {
        "service.name": f"tc-{run_id}-{provider_name}-{stack}",
        "tc.run": run_id,
        "tc.path": f"otlp-{endpoint_mode}-{auth_mode}",
        "tc.provider": provider_name,
        "tc.stack": stack,
        "tc.case": case_id,
    }
    if auth_mode == "basic":
        headers = weave_common.otlp_headers_basic(secrets)
    else:
        headers = weave_common.otlp_headers_apikey(secrets)
        res_attrs["wandb.entity"] = secrets["WANDB_ENTITY"]
        res_attrs["wandb.project"] = weave_common.PROJECT_NAME

    resource = Resource.create(res_attrs)
    mem_spans = InMemorySpanExporter()
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(SimpleSpanProcessor(mem_spans))

    otlp_exp = OTLPSpanExporter(endpoint=endpoint, headers=headers, timeout=30)
    tracer_provider.add_span_processor(SimpleSpanProcessor(otlp_exp))
    trace.set_tracer_provider(tracer_provider)

    mod, cls = INSTRUMENTORS[(provider_name, stack)]
    getattr(importlib.import_module(mod), cls)().instrument(tracer_provider=tracer_provider)
    return tracer_provider, mem_spans


def run_anthropic(base_url: str, case_id: str) -> None:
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


def run_openai(base_url: str, case_id: str) -> None:
    import openai

    client = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")
    cases = {
        "chat/cached": ("chat", "cached"),
        "chat/reasoning": ("chat", "reasoning"),
        "chat_stream_no_usage/cached": ("chat_stream", "cached"),
        "chat_stream_usage/cached": ("chat_stream_usage", "cached"),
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


def run_gemini(base_url: str, case_id: str) -> None:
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
    cfg = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
    client.models.generate_content(model="gemini-2.5-pro", contents="hi", config=cfg)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("provider")
    ap.add_argument("stack")
    ap.add_argument("case_id")
    ap.add_argument("mock_base_url")
    ap.add_argument("run_id")
    ap.add_argument("--auth", choices=["basic", "apikey"], default="basic")
    ap.add_argument("--endpoint", choices=["legacy", "agents"], default="legacy")
    ap.add_argument("--anthropic-otel-off", action="store_true")
    args = ap.parse_args()

    if args.anthropic_otel_off:
        os.environ["ANTHROPIC_OPEN_TELEMETRY"] = "false"

    t0 = time.time()
    tp, mem_spans = setup_telemetry(args.provider, args.stack, args.case_id, args.run_id, args.auth, args.endpoint)
    err = None
    try:
        if args.provider == "anthropic":
            run_anthropic(args.mock_base_url, args.case_id)
        elif args.provider == "openai":
            run_openai(args.mock_base_url, args.case_id)
        elif args.provider == "gemini":
            run_gemini(args.mock_base_url, args.case_id)
        else:
            raise ValueError(f"Unknown provider: {args.provider}")
    except Exception as e:
        err = f"{type(e).__name__}: {e}"

    flush_ok = tp.force_flush(timeout_millis=30000)
    tp.shutdown()

    spans_out = []
    for s in mem_spans.get_finished_spans():
        attrs = dict(s.attributes or {})
        usage_attrs = {
            k: v for k, v in attrs.items()
            if any(tok in k for tok in ("token", "cost", "usage", "cache", "reasoning", "model", "provider", "system"))
            and len(str(v)) < 500
        }
        spans_out.append({
            "name": s.name,
            "trace_id": format(s.context.trace_id, "032x"),
            "span_id": format(s.context.span_id, "016x"),
            "parent_span_id": format(s.parent.span_id, "016x") if s.parent else None,
            "scope": s.instrumentation_scope.name if s.instrumentation_scope else None,
            "usage_attrs": usage_attrs,
        })

    result = weave_common.sanitize({
        "provider": args.provider,
        "stack": args.stack,
        "case_id": args.case_id,
        "auth": args.auth,
        "endpoint": args.endpoint,
        "anthropic_otel_off": args.anthropic_otel_off,
        "error": err,
        "flush_ok": flush_ok,
        "elapsed_s": round(time.time() - t0, 3),
        "sent_spans": spans_out,
    })
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
