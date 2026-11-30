"""Run every case under ONE instrumentation stack and dump captured spans as JSON.

A stack is one or more instrumentors installed together (e.g. the LangChain
and Anthropic instrumentors from the same vendor). Each stack runs in its own
process (and its own uv environment), because auto-instrumentation
monkey-patches libraries globally.

Usage: python run_case.py <instrumentor[,instrumentor...]> <mock_base_url> <sdk|langchain|langgraph>
"""

import contextlib
import importlib
import json
import os
import sys

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

INSTRUMENTORS = {
    "openllmetry.anthropic": ("opentelemetry.instrumentation.anthropic", "AnthropicInstrumentor"),
    "openllmetry.langchain": ("opentelemetry.instrumentation.langchain", "LangchainInstrumentor"),
    "openinference.anthropic": ("openinference.instrumentation.anthropic", "AnthropicInstrumentor"),
    "openinference.langchain": ("openinference.instrumentation.langchain", "LangChainInstrumentor"),
    "openllmetry.openai": ("opentelemetry.instrumentation.openai", "OpenAIInstrumentor"),
    "openinference.openai": ("openinference.instrumentation.openai", "OpenAIInstrumentor"),
    # The OpenTelemetry project's own (contrib) OpenAI instrumentation.
    "otel.openai_v2": ("opentelemetry.instrumentation.openai_v2", "OpenAIInstrumentor"),
    "openllmetry.gemini": ("opentelemetry.instrumentation.google_generativeai", "GoogleGenerativeAiInstrumentor"),
    "openinference.gemini": ("openinference.instrumentation.google_genai", "GoogleGenAIInstrumentor"),
    "otel.gemini": ("opentelemetry.instrumentation.google_genai", "GoogleGenAiSdkInstrumentor"),
}

# (case id, how to call, scenario = which usage numbers, SSE delta style)
SDK_CASES = [
    ("create/cache_write", "create", "cache_write", None),
    ("create/cache_read", "create", "cache_read", None),
    ("create_stream/output_only", "create_stream", "cache_read", "output_only"),
    ("create_stream/cumulative", "create_stream", "cache_read", "cumulative"),
    ("stream_helper/output_only", "stream_helper", "cache_read", "output_only"),
    ("stream_helper/cumulative", "stream_helper", "cache_read", "cumulative"),
    ("create/thinking", "create", "thinking", None),
    ("create_stream/thinking", "create_stream", "thinking", "output_only"),
    ("stream_helper/thinking", "stream_helper", "thinking", "output_only"),
    ("create/cache_write_1h", "create", "cache_write_1h", None),
    ("create/cache_write_mixed", "create", "cache_write_mixed", None),
    ("create_stream/cache_write_1h", "create_stream", "cache_write_1h", "cumulative"),
]
# Streaming uses the "cumulative" delta style: current API versions repeat the
# input/cache counts in message_delta, and langchain-anthropic reads usage ONLY
# from message_delta (it ignores message_start usage by design), so with the
# legacy "output_only" style LangChain itself reports input_tokens=0.
LANGCHAIN_CASES = [
    ("lc_invoke/cache_write", "lc_invoke", "cache_write", None),
    ("lc_invoke/cache_read", "lc_invoke", "cache_read", None),
    ("lc_stream/cache_read", "lc_stream", "cache_read", "cumulative"),
    ("lc_invoke/thinking", "lc_invoke", "thinking", None),
    ("lc_stream/thinking", "lc_stream", "thinking", "cumulative"),
]

# LangGraph: a hand-built one-node graph, and a tool-calling agent
# (langchain.agents.create_agent, which runs on LangGraph). The "agent"
# scenario makes TWO model calls per run: tool request, then final answer.
LANGGRAPH_CASES = [
    ("lg_graph/cache_read", "lg_graph", "cache_read", None),
    ("lg_agent_invoke/agent", "lg_agent_invoke", "agent", None),
    ("lg_agent_stream/agent", "lg_agent_stream", "agent", "cumulative"),
    ("lg_agent_ainvoke/agent", "lg_agent_ainvoke", "agent", None),
]

# Context propagation: several calls at once, each inside its own app span.
# Every task uses a DIFFERENT scenario, so a usage span attached to the wrong
# parent (or usage leaking between concurrent streams) is detectable.
# (case id, mode, scenarios one per task, delta style)
CONTEXT_TASKS = ["cache_write", "cache_read", "thinking"]
CONTEXT_CASES = [
    ("async_gather/create", "async_create", CONTEXT_TASKS, None),
    ("async_gather/stream", "async_stream", CONTEXT_TASKS, "cumulative"),
    ("async_gather/stream_helper", "async_stream_helper", CONTEXT_TASKS, "cumulative"),
    # One app span in the main thread, calls run in a thread pool.
    ("threads/plain", "threads_plain", CONTEXT_TASKS, None),
    ("threads/copy_context", "threads_copy_ctx", CONTEXT_TASKS, None),
    # Consumer stops reading a stream early (e.g. user hit "stop").
    ("stream_break/create_stream", "break_create_stream", ["cache_read"], "cumulative"),
    ("stream_break/stream_helper", "break_stream_helper", ["cache_read"], "cumulative"),
    ("stream_break/async_stream", "break_async_stream", ["cache_read"], "cumulative"),
    # Same, but the stream is used as a context manager, so it is closed explicitly.
    ("stream_break/create_stream_with", "break_create_stream_with", ["cache_read"], "cumulative"),
    ("stream_break/async_stream_with", "break_async_stream_with", ["cache_read"], "cumulative"),
    # The connection drops mid-stream (after message_start and one text chunk).
    ("stream_fail/create_stream", "fail_create_stream", ["cache_read"], "cumulative"),
    ("stream_fail/async_stream", "fail_async_stream", ["cache_read"], "cumulative"),
]

# Large payloads: each case makes three calls, small / LARGE / small, so a
# backend or exporter that rejects the large span shows whether the small
# neighbours (and their token usage) survive.
# (case id, mode, scenario, payload size in bytes)
PAYLOAD_CASES = [
    ("payload/text_100k", "text", "cache_read", 100_000),
    ("payload/text_2m", "text", "cache_read", 2_000_000),
    ("payload/text_8m", "text", "cache_read", 8_000_000),
    ("payload/image_3m", "image", "cache_read", 3_000_000),
]

# OpenAI (mock_openai.py). (case id, mode, scenario, unused)
OPENAI_CASES = [
    ("chat/cached", "chat", "cached", None),
    ("chat/reasoning", "chat", "reasoning", None),
    ("chat_stream_usage/cached", "chat_stream_usage", "cached", None),
    ("chat_stream_usage/reasoning", "chat_stream_usage", "reasoning", None),
    # Without stream_options.include_usage the API sends NO usage at all.
    ("chat_stream_no_usage/cached", "chat_stream", "cached", None),
    ("responses/cached", "responses", "cached", None),
    ("responses/reasoning", "responses", "reasoning", None),
    ("responses_stream/cached", "responses_stream", "cached", None),
    ("responses_stream/reasoning", "responses_stream", "reasoning", None),
    ("async_chat/cached", "async_chat", "cached", None),
    ("async_chat_stream_usage/cached", "async_chat_stream_usage", "cached", None),
]

# Gemini (mock_gemini.py). (case id, mode, scenario, unused)
GEMINI_CASES = [
    ("generate/cached", "generate", "cached", None),
    ("generate/thinking", "generate", "thinking", None),
    ("stream/cached", "stream", "cached", None),
    ("stream/thinking", "stream", "thinking", None),
    ("async_generate/thinking", "async_generate", "thinking", None),
    ("async_stream/thinking", "async_stream", "thinking", None),
]

LONG_SYSTEM = "You are a helpful assistant. " * 300


def instrument(names: list[str], provider: TracerProvider) -> None:
    for name in names:
        if name == "openlit":
            # OpenLIT has no instrumentor class to pass a provider to: openlit.init()
            # instruments every library it finds and reuses an existing global
            # SDK TracerProvider (set before this call).
            import openlit

            openlit.init(disable_metrics=True, disable_events=True, disable_batch=True)
            continue
        module, cls = INSTRUMENTORS[name]
        getattr(importlib.import_module(module), cls)().instrument(tracer_provider=provider)


def call_sdk(client, mode: str, headers: dict, thinking: bool, ttl: str | None = None) -> None:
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
        # Low-level: iterate raw SSE events until the stream ends.
        for _ in client.messages.create(stream=True, **kwargs):
            pass
    elif mode == "stream_helper":
        # High-level helper: context manager + accumulated final message.
        with client.messages.stream(**kwargs) as stream:
            for _ in stream.text_stream:
                pass
            stream.get_final_message()


def call_context(base_url: str, mode: str, scenarios: list[str], delta_style: str | None) -> None:
    import asyncio
    import concurrent.futures
    import contextvars
    import gc

    import anthropic

    tracer = trace.get_tracer("tracecheck.app")

    def kwargs(scenario: str, stream: bool = False) -> dict:
        headers = {"x-tracecheck-scenario": scenario, "x-tracecheck-event-delay": "0.02"}
        if mode.startswith("fail_"):
            headers["x-tracecheck-fail-after"] = "3"
        if isinstance(delta_style, str):  # (payload cases put a size here)
            headers["x-tracecheck-delta-style"] = delta_style
        thinking = scenario == "thinking"
        return dict(
            **({"thinking": {"type": "enabled", "budget_tokens": 1024}} if thinking else {}),
            **({"stream": True} if stream else {}),
            model="claude-sonnet-4-5", max_tokens=2000 if thinking else 200,
            system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": "hi"}], extra_headers=headers)

    if mode == "fail_create_stream":
        client = anthropic.Anthropic(api_key="test-key", base_url=base_url, max_retries=0)
        with tracer.start_as_current_span("app.request.0"):
            try:
                for _ in client.messages.create(**kwargs(scenarios[0], stream=True)):
                    pass
            except Exception:
                pass  # the app handles the error; the trace should still show the call
        return
    if mode == "fail_async_stream":
        async def go_fail() -> None:
            aclient = anthropic.AsyncAnthropic(api_key="test-key", base_url=base_url, max_retries=0)
            with tracer.start_as_current_span("app.request.0"):
                try:
                    async for _ in await aclient.messages.create(**kwargs(scenarios[0], stream=True)):
                        pass
                except Exception:
                    pass
        asyncio.run(go_fail())
        return

    if mode.startswith("async_"):
        client = anthropic.AsyncAnthropic(api_key="test-key", base_url=base_url)

        async def task(i: int, scenario: str) -> None:
            with tracer.start_as_current_span(f"app.request.{i}"):
                if mode == "async_create":
                    await client.messages.create(**kwargs(scenario))
                elif mode == "async_stream":
                    async for _ in await client.messages.create(**kwargs(scenario, stream=True)):
                        await asyncio.sleep(0)
                elif mode == "async_stream_helper":
                    k = kwargs(scenario)
                    async with client.messages.stream(**k) as st:
                        async for _ in st:
                            await asyncio.sleep(0)
                        await st.get_final_message()

        async def main() -> None:
            await asyncio.gather(*(task(i, s) for i, s in enumerate(scenarios)))

        asyncio.run(main())
        return

    client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
    if mode.startswith("threads_"):
        with tracer.start_as_current_span("app.request.0"):
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(scenarios)) as pool:
                futs = []
                for s in scenarios:
                    fn = lambda s=s: client.messages.create(**kwargs(s))
                    if mode == "threads_copy_ctx":
                        ctx = contextvars.copy_context()
                        futs.append(pool.submit(ctx.run, fn))
                    else:
                        futs.append(pool.submit(fn))
                for f in futs:
                    f.result()
        return

    with tracer.start_as_current_span("app.request.0"):
        if mode == "break_create_stream":
            for event in client.messages.create(**kwargs(scenarios[0], stream=True)):
                if event.type == "content_block_delta":
                    break  # stop after the first chunk of text
        elif mode == "break_create_stream_with":
            with client.messages.create(**kwargs(scenarios[0], stream=True)) as stream:
                for event in stream:
                    if event.type == "content_block_delta":
                        break
        elif mode == "break_async_stream_with":
            async def go_with() -> None:
                aclient = anthropic.AsyncAnthropic(api_key="test-key", base_url=base_url)
                async with await aclient.messages.create(**kwargs(scenarios[0], stream=True)) as stream:
                    async for event in stream:
                        if event.type == "content_block_delta":
                            break
            asyncio.run(go_with())
        elif mode == "break_stream_helper":
            with client.messages.stream(**kwargs(scenarios[0])) as st:
                for _ in st.text_stream:
                    break
        elif mode == "break_async_stream":
            async def go() -> None:
                aclient = anthropic.AsyncAnthropic(api_key="test-key", base_url=base_url)
                async for event in await aclient.messages.create(**kwargs(scenarios[0], stream=True)):
                    if event.type == "content_block_delta":
                        break
            asyncio.run(go())
    gc.collect()  # give abandoned stream objects a chance to be finalized


def call_payload(client, mode: str, headers: dict, size: int) -> None:
    def call(content) -> None:
        client.messages.create(
            model="claude-sonnet-4-5", max_tokens=200,
            system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": content}], extra_headers=headers)

    if mode == "text":
        big = "lorem ipsum " * (size // 12)
    else:  # a base64 image block (the mock does not decode it)
        big = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                            "data": "iVBORw0KGgo" + "A" * (size - 11)}},
               {"type": "text", "text": "Describe this image."}]
    call("small call before")
    call(big)
    call("small call after")


def call_openai(base_url: str, mode: str, headers: dict) -> None:
    import asyncio

    import openai

    msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]
    kw = dict(model="gpt-5", extra_headers=headers)
    if mode.startswith("async_"):
        client = openai.AsyncOpenAI(api_key="test-key", base_url=f"{base_url}/v1")

        async def go() -> None:
            if mode == "async_chat":
                await client.chat.completions.create(messages=msgs, **kw)
            else:
                async for _ in await client.chat.completions.create(
                        messages=msgs, stream=True, stream_options={"include_usage": True}, **kw):
                    pass
        asyncio.run(go())
        return
    client = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")
    if mode == "chat":
        client.chat.completions.create(messages=msgs, **kw)
    elif mode == "chat_stream_usage":
        for _ in client.chat.completions.create(messages=msgs, stream=True,
                                                stream_options={"include_usage": True}, **kw):
            pass
    elif mode == "chat_stream":
        for _ in client.chat.completions.create(messages=msgs, stream=True, **kw):
            pass
    elif mode == "responses":
        client.responses.create(instructions=LONG_SYSTEM, input="hi", **kw)
    elif mode == "responses_stream":
        for _ in client.responses.create(instructions=LONG_SYSTEM, input="hi", stream=True, **kw):
            pass


def call_gemini(base_url: str, mode: str, headers: dict) -> None:
    import asyncio

    from google import genai
    from google.genai import types

    client = genai.Client(api_key="test-key",
                          http_options=types.HttpOptions(base_url=base_url, headers=headers))
    config = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
    kw = dict(model="gemini-2.5-pro", contents="hi", config=config)
    if mode == "generate":
        client.models.generate_content(**kw)
    elif mode == "stream":
        for _ in client.models.generate_content_stream(**kw):
            pass
    elif mode == "async_generate":
        asyncio.run(client.aio.models.generate_content(**kw))
    elif mode == "async_stream":
        async def go() -> None:
            async for _ in await client.aio.models.generate_content_stream(**kw):
                pass
        asyncio.run(go())


def call_langchain(base_url: str, mode: str, headers: dict, thinking: bool) -> None:
    from langchain_anthropic import ChatAnthropic
    from langchain_core.messages import HumanMessage, SystemMessage

    extra = {"thinking": {"type": "enabled", "budget_tokens": 1024}} if thinking else {}
    llm = ChatAnthropic(
        model="claude-sonnet-4-5",
        api_key="test-key",
        base_url=base_url,
        max_tokens=2000 if thinking else 200,
        default_headers=headers,
        **extra,
    )
    messages = [
        SystemMessage(content=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral"}}]),
        HumanMessage(content="hi"),
    ]
    if mode == "lc_invoke":
        llm.invoke(messages)
    elif mode == "lc_stream":
        for _ in llm.stream(messages):
            pass


def call_langgraph(base_url: str, mode: str, headers: dict) -> None:
    import asyncio

    from langchain_anthropic import ChatAnthropic
    from langchain_core.messages import HumanMessage, SystemMessage

    llm = ChatAnthropic(model="claude-sonnet-4-5", api_key="test-key", base_url=base_url,
                        max_tokens=200, default_headers=headers,
                        streaming=(mode == "lg_agent_stream"))
    system = SystemMessage(content=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral"}}])

    if mode == "lg_graph":
        from typing import TypedDict

        from langgraph.graph import END, START, StateGraph

        class State(TypedDict):
            messages: list

        def chat(state: State) -> State:
            return {"messages": state["messages"] + [llm.invoke(state["messages"])]}

        graph = StateGraph(State)
        graph.add_node("chat", chat)
        graph.add_edge(START, "chat")
        graph.add_edge("chat", END)
        graph.compile().invoke({"messages": [system, HumanMessage(content="hi")]})
        return

    from langchain.agents import create_agent

    def get_weather(city: str) -> str:
        """Get the current weather for a city."""
        return f"It is sunny in {city}."

    agent = create_agent(model=llm, tools=[get_weather], system_prompt=system)
    inputs = {"messages": [HumanMessage(content="What is the weather in Toronto?")]}
    if mode == "lg_agent_invoke":
        agent.invoke(inputs)
    elif mode == "lg_agent_stream":
        for _ in agent.stream(inputs, stream_mode="messages"):
            pass
    elif mode == "lg_agent_ainvoke":
        asyncio.run(agent.ainvoke(inputs))


def main() -> None:
    names, base_url, driver = sys.argv[1].split(","), sys.argv[2], sys.argv[3]
    names = [n for n in names if n != "none"]  # "none": only the SDK's own tracing
    label = "+".join(names) or "none"

    exporter = InMemorySpanExporter()
    otlp = os.environ.get("TRACECHECK_OTLP_ENDPOINT")  # e.g. http://127.0.0.1:6006/v1/traces
    resource = Resource.create({
        "service.name": f"tracecheck-{label}",
        # Phoenix routes spans to a project by this resource attribute.
        "openinference.project.name": os.environ.get("TRACECHECK_PROJECT", f"tracecheck-{label}"),
    })
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    # Several endpoints may be given, comma-separated (send the same spans to two backends).
    for endpoint in filter(None, (otlp or "").split(",")):
        if os.environ.get("TRACECHECK_OTLP_PROTOCOL") == "grpc":  # endpoint like http://127.0.0.1:4317
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

            exporter_otlp = OTLPSpanExporter(endpoint=endpoint, insecure=True)
        else:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            exporter_otlp = OTLPSpanExporter(endpoint=endpoint)
        if os.environ.get("TRACECHECK_BATCH") == "1":
            # What most SDKs install by default (Traceloop.init, Langfuse SDK).
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            provider.add_span_processor(BatchSpanProcessor(exporter_otlp))
        else:
            provider.add_span_processor(SimpleSpanProcessor(exporter_otlp))
    trace.set_tracer_provider(provider)
    instrument(names, provider)

    import anthropic  # import after instrumenting

    client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
    cases = {"langchain": LANGCHAIN_CASES, "langgraph": LANGGRAPH_CASES,
             "context": CONTEXT_CASES, "payload": PAYLOAD_CASES,
             "openai": OPENAI_CASES, "gemini": GEMINI_CASES}.get(driver, SDK_CASES)
    if only := os.environ.get("TRACECHECK_ONLY"):  # comma-separated substrings of case ids
        cases = [c for c in cases if any(p in c[0] for p in only.split(","))]

    results = []
    for case_id, mode, scenario, delta_style in cases:
        exporter.clear()
        headers = {"x-tracecheck-scenario": scenario}
        if isinstance(delta_style, str):  # (payload cases put a size here)
            headers["x-tracecheck-delta-style"] = delta_style
        error = None
        # Real apps usually wrap LLM calls in an outer span (an HTTP request,
        # an agent run). TRACECHECK_OUTER_SPAN=1 simulates that.
        outer = (trace.get_tracer("tracecheck.app").start_as_current_span("app.request")
                 if os.environ.get("TRACECHECK_OUTER_SPAN") == "1" else contextlib.nullcontext())
        try:
            with outer:
                if driver == "gemini":
                    call_gemini(base_url, mode, headers)
                elif driver == "openai":
                    call_openai(base_url, mode, headers)
                elif driver == "payload":
                    call_payload(client, mode, headers, delta_style)
                elif driver == "context":
                    call_context(base_url, mode, scenario, delta_style)
                elif driver == "langgraph":
                    call_langgraph(base_url, mode, headers)
                elif driver == "langchain":
                    call_langchain(base_url, mode, headers, thinking=(scenario == "thinking"))
                else:
                    call_sdk(client, mode, headers, thinking=(scenario == "thinking"),
                             ttl="1h" if scenario.startswith("cache_write_") else None)
        except Exception as e:  # a crash caused by instrumentation is a finding too
            error = f"{type(e).__name__}: {e}"
        if driver == "context":
            import gc
            import time
            gc.collect()
            time.sleep(0.3)  # let streams finalized by gc end their spans
        provider.force_flush()
        spans = [
            {
                "name": s.name,
                "id": format(s.context.span_id, "016x"),
                "parent": format(s.parent.span_id, "016x") if s.parent else None,
                "trace": format(s.context.trace_id, "032x"),
                "scope": s.instrumentation_scope.name if s.instrumentation_scope else None,
                "attributes": {k: v for k, v in s.attributes.items() if "token" in k},
                "status": s.status.status_code.name,
                # Size of the whole span's attributes, and of its largest single value.
                "attr_bytes": sum(len(str(v)) for v in s.attributes.values()),
                "max_attr": max(((len(str(v)), k) for k, v in s.attributes.items()), default=(0, None)),
            }
            for s in exporter.get_finished_spans()
        ]
        results.append({"case": case_id, "scenario": scenario, "error": error, "spans": spans})

    provider.shutdown()  # flush a BatchSpanProcessor before exit
    print(json.dumps(results))


if __name__ == "__main__":
    main()
