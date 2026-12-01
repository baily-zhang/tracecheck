"""Run a single tracecheck scenario against local mocks and export to Grafana Cloud Agent Observability via OTLP.

Usage:
  python run_one.py <provider> <stack> <case_id> <mock_base_url> <service_name> [--anthropic-otel-off] [--no-record]

Providers: anthropic, openai, gemini
Stacks: openllmetry, openinference, openlit, sdk_only, agento11y
"""

import argparse
import dataclasses
import importlib
import json
import os
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import ao_common

LONG_SYSTEM = "You are a helpful assistant. " * 300

INSTRUMENTORS = {
    ("anthropic", "openllmetry"): ("opentelemetry.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("anthropic", "openinference"): ("openinference.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("openai", "openllmetry"): ("opentelemetry.instrumentation.openai", "OpenAIInstrumentor"),
    ("openai", "openinference"): ("openinference.instrumentation.openai", "OpenAIInstrumentor"),
    ("gemini", "openllmetry"): ("opentelemetry.instrumentation.google_generativeai", "GoogleGenerativeAiInstrumentor"),
    ("gemini", "openinference"): ("openinference.instrumentation.google_genai", "GoogleGenAIInstrumentor"),
}


def setup_telemetry(service_name: str, stack: str, provider_name: str, record: bool = True):
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    secrets = ao_common.load_secrets()
    auth = ao_common.otlp_auth_header(secrets)
    res_attrs = {
        "service.name": service_name,
        "deployment.environment": "tracecheck-agento11y",
    }
    if record:
        res_attrs["agento11y.record"] = "true"
    resource = Resource.create(res_attrs)

    mem_spans = InMemorySpanExporter()
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(SimpleSpanProcessor(mem_spans))
    otlp_span_exp = OTLPSpanExporter(
        endpoint=ao_common.get_otlp_traces_url(secrets),
        headers=auth,
        timeout=30,
    )
    tracer_provider.add_span_processor(SimpleSpanProcessor(otlp_span_exp))
    trace.set_tracer_provider(tracer_provider)

    if stack == "openlit":
        import openlit

        openlit.init(
            environment="tracecheck-agento11y",
            application_name=service_name,
            service_name=service_name,
            disable_metrics=True,
            disable_events=True,
            disable_batch=True,
        )
    elif stack in ("openllmetry", "openinference"):
        mod, cls = INSTRUMENTORS[(provider_name, stack)]
        getattr(importlib.import_module(mod), cls)().instrument(tracer_provider=tracer_provider)
    elif stack in ("sdk_only", "agento11y"):
        pass
    else:
        raise ValueError(f"Unknown stack: {stack}")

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
        "chat_stream_no_usage/cached": ("chat_stream", "cached"),
        "chat_stream_usage/cached": ("chat_stream_usage", "cached"),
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


def run_agento11y_case(provider: str, base_url: str, case_id: str, service_name: str, tracer_provider) -> list[dict]:
    """Run using Grafana's official agento11y Python SDK against local mocks.

    Captures the structured Generation payload via an in-memory exporter (since
    GRAFANA_OTLP_TOKEN lacks sigil:write scope for /api/v1/generations:export),
    while simultaneously letting the SDK emit its OTel span (with agento11y.record=true)
    to Grafana Cloud OTLP /v1/traces.
    """
    from agento11y import Client, ClientConfig
    from agento11y.models import ExportGenerationResult, ExportGenerationsResponse

    captured_gens: list[dict] = []

    class CapturingExporter:
        def export_generations(self, request):
            results = []
            for g in request.generations:
                u = g.usage
                captured_gens.append({
                    "id": g.id,
                    "conversation_id": g.conversation_id,
                    "agent_name": g.agent_name,
                    "mode": str(g.mode),
                    "model": {"provider": g.model.provider, "name": g.model.name},
                    "response_model": g.response_model,
                    "usage": {
                        "input_tokens": u.input_tokens,
                        "output_tokens": u.output_tokens,
                        "total_tokens": u.total_tokens,
                        "cache_read_input_tokens": u.cache_read_input_tokens,
                        "cache_write_input_tokens": u.cache_write_input_tokens,
                        "reasoning_tokens": u.reasoning_tokens,
                        "input_semantics": str(u.input_semantics),
                    } if u else None,
                    "metadata": g.metadata,
                })
                results.append(ExportGenerationResult(generation_id=g.id, accepted=True))
            return ExportGenerationsResponse(results=results)

        def shutdown(self):
            pass

    ao_client = Client(
        ClientConfig(
            generation_exporter=CapturingExporter(),
            tracer_provider=tracer_provider,
            agent_name=service_name,
        )
    )
    conv_id = str(uuid.uuid4())
    try:
        if provider == "anthropic":
            import anthropic
            from agento11y_anthropic import AnthropicOptions, AnthropicStreamSummary, messages as ao_messages

            anth = anthropic.Anthropic(api_key="test-key", base_url=base_url)
            cases = {
                "create/cache_write": ("create", "cache_write", None),
                "create/cache_read": ("create", "cache_read", None),
                "create_stream/cumulative": ("stream_final", "cache_read", "cumulative"),
                "create_stream_events_only/cumulative": ("stream_events", "cache_read", "cumulative"),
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
            req_dict = dict(
                **extra,
                model="claude-sonnet-4-5",
                max_tokens=2000 if thinking else 200,
                system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": cache_control}],
                messages=[{"role": "user", "content": "hi"}],
            )
            opts = AnthropicOptions(conversation_id=conv_id, agent_name=service_name)
            if mode == "create":
                ao_messages.create(
                    ao_client,
                    req_dict,
                    lambda r: anth.messages.create(**r, extra_headers=headers),
                    opts,
                )
            elif mode == "stream_final":
                def do_stream_final(r):
                    events = []
                    with anth.messages.stream(**r, extra_headers=headers) as st:
                        for ev in st:
                            events.append(ev)
                        final_msg = st.get_final_message()
                    return AnthropicStreamSummary(final_response=final_msg, events=events)

                ao_messages.stream(ao_client, req_dict, do_stream_final, opts)
            elif mode == "stream_events":
                def do_stream_events(r):
                    events = list(anth.messages.create(stream=True, **r, extra_headers=headers))
                    return AnthropicStreamSummary(events=events)

                ao_messages.stream(ao_client, req_dict, do_stream_events, opts)

        elif provider == "openai":
            import openai
            from agento11y_openai import ChatCompletionsStreamSummary, OpenAIOptions, chat as ao_chat

            oai = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")
            cases = {
                "chat/cached": ("chat", "cached"),
                "chat/reasoning": ("chat", "reasoning"),
                "chat_stream_no_usage/cached": ("chat_stream", "cached"),
                "chat_stream_usage/cached": ("chat_stream_usage", "cached"),
            }
            mode, scenario = cases[case_id]
            headers = {"x-tracecheck-scenario": scenario}
            msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]
            opts = OpenAIOptions(conversation_id=conv_id, agent_name=service_name)
            if mode == "chat":
                req_dict = {"model": "gpt-5", "messages": msgs}
                ao_chat.completions.create(
                    ao_client,
                    req_dict,
                    lambda r: oai.chat.completions.create(**r, extra_headers=headers),
                    opts,
                )
            elif mode == "chat_stream":
                req_dict = {"model": "gpt-5", "messages": msgs, "stream": True}
                def do_stream(r):
                    evts = list(oai.chat.completions.create(**r, extra_headers=headers))
                    return ChatCompletionsStreamSummary(events=evts)
                ao_chat.completions.stream(ao_client, req_dict, do_stream, opts)
            elif mode == "chat_stream_usage":
                req_dict = {"model": "gpt-5", "messages": msgs, "stream": True, "stream_options": {"include_usage": True}}
                def do_stream_u(r):
                    evts = list(oai.chat.completions.create(**r, extra_headers=headers))
                    return ChatCompletionsStreamSummary(events=evts)
                ao_chat.completions.stream(ao_client, req_dict, do_stream_u, opts)

        elif provider == "gemini":
            from google import genai
            from google.genai import types
            from agento11y_gemini import GeminiOptions, models as ao_models

            scenario = {"generate/cached": "cached", "generate/thinking": "thinking"}[case_id]
            headers = {"x-tracecheck-scenario": scenario}
            gclient = genai.Client(
                api_key="test-key",
                http_options=types.HttpOptions(base_url=base_url, headers=headers),
            )
            config = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
            opts = GeminiOptions(conversation_id=conv_id, agent_name=service_name)
            ao_models.generate_content(
                ao_client,
                "gemini-2.5-pro",
                ["hi"],
                config,
                lambda m, c, cfg: gclient.models.generate_content(model=m, contents=c, config=cfg),
                opts,
            )
    finally:
        ao_client.flush()
        ao_client.shutdown()

    return captured_gens


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("provider")
    ap.add_argument("stack")
    ap.add_argument("case_id")
    ap.add_argument("mock_base_url")
    ap.add_argument("service_name")
    ap.add_argument("--anthropic-otel-off", action="store_true")
    ap.add_argument("--no-record", action="store_true")
    args = ap.parse_args()

    if args.anthropic_otel_off:
        os.environ["ANTHROPIC_OPEN_TELEMETRY"] = "false"

    t0 = time.time()
    tp, mem_spans = setup_telemetry(
        args.service_name, args.stack, args.provider, record=not args.no_record
    )
    err = None
    captured_gens = []
    try:
        if args.stack == "agento11y":
            captured_gens = run_agento11y_case(args.provider, args.mock_base_url, args.case_id, args.service_name, tp)
        elif args.provider == "anthropic":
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
            if any(tok in k for tok in ("token", "cost", "usage", "cache", "reasoning", "model", "provider", "operation", "record", "agent", "semantics"))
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
            "all_attr_keys": sorted(attrs.keys()),
        })

    result = {
        "provider": args.provider,
        "stack": args.stack,
        "case_id": args.case_id,
        "service_name": args.service_name,
        "anthropic_otel_off": args.anthropic_otel_off,
        "record": not args.no_record,
        "error": err,
        "flush_ok": flush_ok,
        "elapsed_s": round(elapsed, 3),
        "timestamp": int(time.time()),
        "sent_spans": spans_out,
        "captured_generations": captured_gens,
    }
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
