"""Run a single tracecheck scenario against a local mock and export to Grafana Cloud OTLP.

Usage:
  python run_one.py <provider> <stack> <case_id> <mock_base_url> <service_name> [--enable-metrics] [--batch] [--anthropic-otel-off]

Providers: anthropic, openai, gemini, payload
Stacks: openllmetry, openinference, openlit
"""

import argparse
import importlib
import json
import os
import sys
import time

# Allow importing repo-root helpers and gc_common
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import gc_common

LONG_SYSTEM = "You are a helpful assistant. " * 300

INSTRUMENTORS = {
    ("anthropic", "openllmetry"): ("opentelemetry.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("anthropic", "openinference"): ("openinference.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("openai", "openllmetry"): ("opentelemetry.instrumentation.openai", "OpenAIInstrumentor"),
    ("openai", "openinference"): ("openinference.instrumentation.openai", "OpenAIInstrumentor"),
    ("gemini", "openllmetry"): ("opentelemetry.instrumentation.google_generativeai", "GoogleGenerativeAiInstrumentor"),
    ("gemini", "openinference"): ("openinference.instrumentation.google_genai", "GoogleGenAIInstrumentor"),
    ("payload", "openllmetry"): ("opentelemetry.instrumentation.anthropic", "AnthropicInstrumentor"),
    ("payload", "openinference"): ("openinference.instrumentation.anthropic", "AnthropicInstrumentor"),
}


def setup_telemetry(service_name: str, enable_metrics: bool, use_batch: bool, stack: str, provider_name: str):
    from opentelemetry import metrics, trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    auth = gc_common.otlp_auth_header()
    resource = Resource.create({
        "service.name": service_name,
        "deployment.environment": "tracecheck",
    })

    mem_spans = InMemorySpanExporter()
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(SimpleSpanProcessor(mem_spans))

    otlp_span_exp = OTLPSpanExporter(
        endpoint=gc_common.OTLP_TRACES_URL,
        headers=auth,
        timeout=30,
    )
    if use_batch:
        tracer_provider.add_span_processor(BatchSpanProcessor(otlp_span_exp))
    else:
        tracer_provider.add_span_processor(SimpleSpanProcessor(otlp_span_exp))
    trace.set_tracer_provider(tracer_provider)

    meter_provider = None
    mem_metrics = None
    if enable_metrics:
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import (
            InMemoryMetricReader,
            PeriodicExportingMetricReader,
        )

        mem_metrics = InMemoryMetricReader()
        otlp_metric_exp = OTLPMetricExporter(
            endpoint=gc_common.OTLP_METRICS_URL,
            headers=auth,
            timeout=30,
        )
        otlp_reader = PeriodicExportingMetricReader(otlp_metric_exp, export_interval_millis=60000)
        meter_provider = MeterProvider(
            resource=resource,
            metric_readers=[mem_metrics, otlp_reader],
        )
        metrics.set_meter_provider(meter_provider)

    if stack == "openlit":
        import openlit

        openlit.init(
            environment="tracecheck",
            application_name=service_name,
            service_name=service_name,
            disable_metrics=not enable_metrics,
            disable_events=True,
            disable_batch=not use_batch,
        )
    else:
        mod, cls = INSTRUMENTORS[(provider_name, stack)]
        getattr(importlib.import_module(mod), cls)().instrument(tracer_provider=tracer_provider)

    return tracer_provider, mem_spans, meter_provider, mem_metrics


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


def run_payload_case(base_url: str, case_id: str):
    import anthropic

    client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
    headers = {"x-tracecheck-scenario": "cache_read"}

    def call(content):
        client.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=200,
            system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": content}],
            extra_headers=headers,
        )

    if case_id == "payload/text_8m":
        big = "lorem ipsum " * (8_000_000 // 12)
        call("small call before")
        call(big)
        call("small call after")
    elif case_id == "payload/batch_10x250k":
        prompt = "lorem ipsum " * (250_000 // 12)
        for i in range(10):
            call(f"[{i}] " + prompt)
    elif case_id == "payload/zh_prompt":
        zh = "这是一个用于验证托管 Tempo 中文多字节 UTF-8 属性截断行为的测试提示词。" * 100
        call(zh)
    else:
        raise ValueError(f"Unknown payload case: {case_id}")


def dump_in_memory_metrics(mem_metrics) -> list[dict]:
    if mem_metrics is None:
        return []
    md = mem_metrics.get_metrics_data()
    if md is None:
        return []
    out = []
    for rm in md.resource_metrics:
        for sm in rm.scope_metrics:
            for m in sm.metrics:
                pts = []
                for dp in m.data.data_points:
                    item = {"attributes": dict(dp.attributes or {})}
                    if hasattr(dp, "sum"):
                        item["sum"] = dp.sum
                        item["count"] = dp.count
                    elif hasattr(dp, "value"):
                        item["value"] = dp.value
                    pts.append(item)
                out.append({
                    "name": m.name,
                    "unit": m.unit,
                    "scope": sm.scope.name if sm.scope else None,
                    "data_points": pts,
                })
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("provider")
    ap.add_argument("stack")
    ap.add_argument("case_id")
    ap.add_argument("mock_base_url")
    ap.add_argument("service_name")
    ap.add_argument("--enable-metrics", action="store_true")
    ap.add_argument("--batch", action="store_true")
    ap.add_argument("--anthropic-otel-off", action="store_true")
    args = ap.parse_args()

    if args.anthropic_otel_off:
        os.environ["ANTHROPIC_OPEN_TELEMETRY"] = "false"

    t0 = time.time()
    tp, mem_spans, mp, mem_metrics = setup_telemetry(
        args.service_name, args.enable_metrics, args.batch, args.stack, args.provider
    )
    err = None
    try:
        if args.provider == "anthropic":
            run_anthropic_case(args.mock_base_url, args.case_id)
        elif args.provider == "openai":
            run_openai_case(args.mock_base_url, args.case_id)
        elif args.provider == "gemini":
            run_gemini_case(args.mock_base_url, args.case_id)
        elif args.provider == "payload":
            run_payload_case(args.mock_base_url, args.case_id)
        else:
            raise ValueError(f"Unknown provider: {args.provider}")
    except Exception as e:
        err = f"{type(e).__name__}: {e}"

    flush_trace_ok = tp.force_flush(timeout_millis=30000)
    captured_metrics = dump_in_memory_metrics(mem_metrics)
    flush_metric_ok = mp.force_flush(timeout_millis=30000) if mp else None
    tp.shutdown()
    if mp:
        mp.shutdown()
    elapsed = time.time() - t0

    spans_out = []
    for s in mem_spans.get_finished_spans():
        attrs = dict(s.attributes or {})
        usage_attrs = {
            k: v for k, v in attrs.items()
            if any(tok in k for tok in ("token", "cost", "usage", "cache", "reasoning", "model", "provider"))
            and len(str(v)) < 500
        }
        attr_sizes = {k: len(str(v).encode("utf-8")) for k, v in attrs.items()}
        spans_out.append({
            "name": s.name,
            "trace_id": format(s.context.trace_id, "032x"),
            "span_id": format(s.context.span_id, "016x"),
            "parent_span_id": format(s.parent.span_id, "016x") if s.parent else None,
            "scope": s.instrumentation_scope.name if s.instrumentation_scope else None,
            "status": s.status.status_code.name,
            "usage_attrs": usage_attrs,
            "attr_utf8_bytes": attr_sizes,
            "total_attr_bytes": sum(attr_sizes.values()),
            "events": [e.name for e in (s.events or [])],
        })

    result = {
        "provider": args.provider,
        "stack": args.stack,
        "case_id": args.case_id,
        "service_name": args.service_name,
        "enable_metrics": args.enable_metrics,
        "batch": args.batch,
        "anthropic_otel_off": args.anthropic_otel_off,
        "error": err,
        "flush_trace_ok": flush_trace_ok,
        "flush_metric_ok": flush_metric_ok,
        "elapsed_s": round(elapsed, 3),
        "timestamp": int(time.time()),
        "sent_spans": spans_out,
        "sent_metrics": captured_metrics,
    }
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
