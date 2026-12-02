"""Worker executed inside an isolated uv venv for OpenLLMetry or OpenInference.

Invoked by run_instrumentors.py with OPENROUTER_API_KEY in process env only.
Exports spans to an InMemorySpanExporter (no cloud backend) and outputs JSON
to stdout without ever printing or writing credentials.
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import sys
import time

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import or_common


def pkg_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def serialize_spans(spans) -> list[dict]:
    out = []
    for sp in spans:
        attrs = {}
        for k, v in (sp.attributes or {}).items():
            # Never serialize auth headers if an instrumentor copies them
            if "authorization" in k.lower() or "api_key" in k.lower():
                attrs[k] = "<REDACTED>"
            elif isinstance(v, (str, int, float, bool)) or v is None:
                attrs[k] = v
            elif isinstance(v, (list, tuple)):
                attrs[k] = list(v)
            else:
                attrs[k] = str(v)
        out.append({
            "name": sp.name,
            "scope": sp.instrumentation_scope.name if sp.instrumentation_scope else None,
            "scope_version": sp.instrumentation_scope.version if sp.instrumentation_scope else None,
            "status": sp.status.status_code.name if sp.status else None,
            "attributes": attrs,
        })
    return out


def main() -> None:
    stack = sys.argv[1]
    api_key = os.environ.get("OPENROUTER_API_KEY") or or_common.load_api_key()
    free_catalog = or_common.fetch_free_models()

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)

    if stack == "openllmetry":
        from opentelemetry.instrumentation.openai import OpenAIInstrumentor
        OpenAIInstrumentor().instrument()
    elif stack == "openinference":
        from openinference.instrumentation.openai import OpenAIInstrumentor
        OpenAIInstrumentor().instrument(tracer_provider=provider)
    else:
        raise ValueError(f"Unknown stack: {stack}")

    import openai

    client = openai.OpenAI(
        base_url="https://openrouter.ai/api/v1",
        api_key=api_key,
    )

    reasoning_prompt = (
        "How many times does the letter 'r' appear in the word 'strawberry'? "
        "Think briefly, then state the final integer."
    )

    cases = [
        {
            "case": "ernie_nonstream_reasoning",
            "model": "baidu/ernie-5.5-flash-preview:free",
            "stream": False,
            "include_usage": False,
            "messages": [{"role": "user", "content": reasoning_prompt}],
            "extra_body": {"reasoning": {"effort": "medium"}},
            "max_tokens": 500,
        },
        {
            "case": "ernie_stream_no_include_usage",
            "model": "baidu/ernie-5.5-flash-preview:free",
            "stream": True,
            "include_usage": False,
            "messages": [{"role": "user", "content": reasoning_prompt}],
            "extra_body": {"reasoning": {"effort": "medium"}},
            "max_tokens": 500,
        },
        {
            "case": "nemotron_stream_include_usage",
            "model": "nvidia/nemotron-3.5-lightning:free",
            "stream": True,
            "include_usage": True,
            "messages": [{"role": "user", "content": reasoning_prompt}],
            "extra_body": {"reasoning": {"effort": "medium"}},
            "max_tokens": 500,
        },
    ]

    case_results = []
    for idx, c in enumerate(cases, start=1):
        or_common.assert_free_model(c["model"], free_catalog)
        exporter.clear()
        kwargs = {
            "model": c["model"],
            "messages": c["messages"],
            "temperature": 0,
            "max_tokens": c["max_tokens"],
            "extra_body": c["extra_body"],
        }
        if c["stream"]:
            kwargs["stream"] = True
            if c["include_usage"]:
                kwargs["stream_options"] = {"include_usage": True}

        gen_id = None
        resp_model = None
        resp_usage = None
        error_text = None
        chunk_count = 0
        usage_chunk_count = 0

        try:
            if not c["stream"]:
                resp = client.chat.completions.create(**kwargs)
                gen_id = resp.id
                resp_model = resp.model
                if resp.usage is not None:
                    resp_usage = resp.usage.model_dump()
            else:
                stream = client.chat.completions.create(**kwargs)
                for chunk in stream:
                    chunk_count += 1
                    if gen_id is None and chunk.id:
                        gen_id = chunk.id
                    if resp_model is None and chunk.model:
                        resp_model = chunk.model
                    if chunk.usage is not None:
                        usage_chunk_count += 1
                        resp_usage = chunk.usage.model_dump()
        except Exception as e:
            error_text = f"{type(e).__name__}: {e}"

        spans = serialize_spans(exporter.get_finished_spans())
        gen_record = None
        if gen_id:
            gen_record = or_common.poll_generation(gen_id, api_key=api_key, initial_wait=2.5, timeout=25.0)

        case_results.append({
            "case": c["case"],
            "model": c["model"],
            "stream": c["stream"],
            "include_usage": c["include_usage"],
            "id": gen_id,
            "resp_model": resp_model,
            "chunk_count": chunk_count,
            "usage_chunk_count": usage_chunk_count,
            "response_usage": resp_usage,
            "error": error_text,
            "spans": spans,
            "generation": gen_record,
        })
        if idx < len(cases):
            time.sleep(3.5)

    versions = {
        "python": sys.version.split()[0],
        "openai": pkg_version("openai"),
        "opentelemetry-sdk": pkg_version("opentelemetry-sdk"),
        "opentelemetry-instrumentation-openai": pkg_version("opentelemetry-instrumentation-openai"),
        "openinference-instrumentation-openai": pkg_version("openinference-instrumentation-openai"),
    }
    print(json.dumps({"stack": stack, "versions": versions, "cases": case_results}, ensure_ascii=False))


if __name__ == "__main__":
    main()
