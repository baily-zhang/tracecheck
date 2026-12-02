"""Run native Langfuse Python SDK scenarios against local mocks and export to Langfuse Cloud.

Credentials are loaded in memory from ~/.tracecheck-secrets/langfuse-cloud.env via lf_common.
NEVER prints or writes credentials.
"""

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


def main():
    oai_url = sys.argv[1]
    ant_url = sys.argv[2]

    secrets = lf_common.load_secrets()
    # Inject in-memory only for langfuse SDK (supports both LANGFUSE_BASE_URL and LANGFUSE_HOST)
    os.environ["LANGFUSE_PUBLIC_KEY"] = secrets["LANGFUSE_PUBLIC_KEY"]
    os.environ["LANGFUSE_SECRET_KEY"] = secrets["LANGFUSE_SECRET_KEY"]
    os.environ["LANGFUSE_HOST"] = lf_common.host_url(secrets)
    os.environ["LANGFUSE_BASE_URL"] = lf_common.host_url(secrets)

    # Also attach an InMemorySpanExporter on the global TracerProvider after Langfuse initializes
    import langfuse
    from langfuse import get_client, observe
    from langfuse.openai import OpenAI as LangfuseOpenAI
    import anthropic
    from opentelemetry import trace
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    client = get_client()
    tp = trace.get_tracer_provider()
    mem_spans = InMemorySpanExporter()
    if hasattr(tp, "add_span_processor"):
        tp.add_span_processor(SimpleSpanProcessor(mem_spans))

    oai = LangfuseOpenAI(api_key="test-key", base_url=f"{oai_url}/v1")
    ant = anthropic.Anthropic(api_key="test-key", base_url=ant_url)
    msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]

    scenarios_out = []

    def record_case(label: str, provider: str, case_id: str, fn):
        mem_spans.clear()
        err = None
        trace_id = None
        t0 = time.time()
        try:
            trace_id = fn()
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        t1 = time.time()
        captured = []
        for s in mem_spans.get_finished_spans():
            attrs = dict(s.attributes or {})
            usage_attrs = {
                k: v for k, v in attrs.items()
                if any(tok in k for tok in ("token", "cost", "usage", "cache", "reasoning", "model", "provider", "langfuse"))
                and len(str(v)) < 500
            }
            captured.append({
                "name": s.name,
                "trace_id": format(s.context.trace_id, "032x"),
                "span_id": format(s.context.span_id, "016x"),
                "parent_span_id": format(s.parent.span_id, "016x") if s.parent else None,
                "scope": s.instrumentation_scope.name if s.instrumentation_scope else None,
                "usage_attrs": usage_attrs,
            })
        tids = sorted({c["trace_id"] for c in captured} | ({trace_id} if trace_id else set()))
        scenarios_out.append({
            "label": label,
            "provider": provider,
            "stack": "langfuse-sdk",
            "case_id": case_id,
            "error": err,
            "t_start": t0,
            "t_end": t1,
            "trace_ids": tids,
            "sent_spans": captured,
        })

    # 1. langfuse.openai chat/cached
    def c1():
        oai.chat.completions.create(model="gpt-5", messages=msgs, extra_headers={"x-tracecheck-scenario": "cached"})
    record_case("native/langfuse_openai/chat_cached", "openai", "chat/cached", c1)

    # 2. langfuse.openai chat/reasoning
    def c2():
        oai.chat.completions.create(model="gpt-5", messages=msgs, extra_headers={"x-tracecheck-scenario": "reasoning"})
    record_case("native/langfuse_openai/chat_reasoning", "openai", "chat/reasoning", c2)

    # 3. langfuse.openai chat_stream_usage/cached
    def c3():
        for _ in oai.chat.completions.create(
            model="gpt-5",
            messages=msgs,
            stream=True,
            stream_options={"include_usage": True},
            extra_headers={"x-tracecheck-scenario": "cached"},
        ):
            pass
    record_case("native/langfuse_openai/chat_stream_usage_cached", "openai", "chat_stream_usage/cached", c3)

    # 4. langfuse.openai chat_stream_no_usage/cached
    def c4():
        for _ in oai.chat.completions.create(
            model="gpt-5",
            messages=msgs,
            stream=True,
            extra_headers={"x-tracecheck-scenario": "cached"},
        ):
            pass
    record_case("native/langfuse_openai/chat_stream_no_usage_cached", "openai", "chat_stream_no_usage/cached", c4)

    # 5. langfuse.openai responses/reasoning
    def c5():
        oai.responses.create(
            model="gpt-5",
            instructions=LONG_SYSTEM,
            input="hi",
            extra_headers={"x-tracecheck-scenario": "reasoning"},
        )
    record_case("native/langfuse_openai/responses_reasoning", "openai", "responses/reasoning", c5)

    # 6. @observe() wrapping langfuse.openai chat/reasoning
    @observe(name="tracecheck-observe-openai-reasoning")
    def c6():
        tid = client.get_current_trace_id()
        oai.chat.completions.create(model="gpt-5", messages=msgs, extra_headers={"x-tracecheck-scenario": "reasoning"})
        return tid
    record_case("native/observe_plus_langfuse_openai/chat_reasoning", "openai", "chat/reasoning", c6)

    # 7. @observe() wrapping plain anthropic.Anthropic (default SDK native OTel ON)
    @observe(name="tracecheck-observe-anthropic-1h")
    def c7():
        tid = client.get_current_trace_id()
        ant.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=200,
            system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
            messages=[{"role": "user", "content": "hi"}],
            extra_headers={"x-tracecheck-scenario": "cache_write_1h"},
        )
        return tid
    record_case("native/observe_plus_anthropic_sdk/cache_write_1h", "anthropic", "create/cache_write_1h", c7)

    # 8. @observe(as_type="generation") + manual update_current_generation + plain anthropic.Anthropic (SDK OTel ON)
    @observe(name="tracecheck-observe-gen-anthropic-1h", as_type="generation")
    def c8():
        tid = client.get_current_trace_id()
        resp = ant.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=200,
            system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
            messages=[{"role": "user", "content": "hi"}],
            extra_headers={"x-tracecheck-scenario": "cache_write_1h"},
        )
        u = resp.usage
        client.update_current_generation(
            model="claude-sonnet-4-5",
            usage_details={
                "input": u.input_tokens,
                "output": u.output_tokens,
                "input_cache_creation_1h": u.cache_creation.ephemeral_1h_input_tokens,
            },
        )
        return tid
    record_case("native/observe_gen_plus_anthropic_sdk/cache_write_1h", "anthropic", "create/cache_write_1h", c8)

    client.flush()
    client.shutdown()

    pkgs = {}
    for p in ("langfuse", "openai", "anthropic", "opentelemetry-sdk"):
        try:
            pkgs[p] = importlib.metadata.version(p)
        except importlib.metadata.PackageNotFoundError:
            pass

    print(json.dumps({"packages": pkgs, "scenarios": scenarios_out}, default=str))


if __name__ == "__main__":
    main()
