"""Targeted follow-up probes for LangSmith Cloud (3 traces + 1 gRPC check).

Probes:
  1. wrap_anthropic via `client.messages.stream()` context manager (`cache_read`, cumulative)
     to contrast with the `messages.create(stream=True)` crash on anthropic==2.16.0.
  2. wrap_anthropic via `client.messages.stream()` on `cache_write_1h` to test 1h TTL preservation
     when streaming.
  3. Synthetic OTLP/HTTP span for OpenAI `gpt-5` carrying the spec attribute
     `gen_ai.usage.reasoning.output_tokens=640` (vs OpenLLMetry's `gen_ai.usage.reasoning_tokens`)
     to verify LangSmith does not double-bill reasoning when the model price map has
     `completion_cost_details.reasoning`.
  4. OTLP/gRPC probe against `api.smith.langchain.com:443` to confirm whether gRPC is supported.
"""

from __future__ import annotations

import datetime
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
for p in (HERE, REPO):
    if p not in sys.path:
        sys.path.insert(0, p)

import ls_common
import mock_anthropic

LONG_SYSTEM = "You are a helpful assistant. " * 300
RUN_ID = time.strftime("%m%d%H%M%S")
PROJECT = ls_common.DEFAULT_PROJECT


def run_wrap_messages_stream(base_url: str, scenario: str, slug: str, client):
    import anthropic
    from langsmith.wrappers import wrap_anthropic

    aclient = wrap_anthropic(
        anthropic.Anthropic(api_key="test-key", base_url=base_url),
        tracing_extra={"client": client, "tags": [slug], "metadata": {"tracecheck_slug": slug}},
    )
    headers = {"x-tracecheck-scenario": scenario, "x-tracecheck-delta-style": "cumulative"}
    ttl = "1h" if scenario == "cache_write_1h" else None
    cache_control = {"type": "ephemeral", **({"ttl": ttl} if ttl else {})}
    err = None
    text = ""
    try:
        with aclient.messages.stream(
            model="claude-sonnet-4-5",
            max_tokens=200,
            system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": cache_control}],
            messages=[{"role": "user", "content": "hi"}],
            extra_headers=headers,
        ) as stream:
            for chunk in stream.text_stream:
                text += chunk
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    return {"slug": slug, "scenario": scenario, "text": text, "error": err}


def send_synthetic_oai_spec_reasoning(slug: str, secrets: dict[str, str]):
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    res = Resource.create({"service.name": slug, "deployment.environment": "tracecheck"})
    mem = InMemorySpanExporter()
    tp = TracerProvider(resource=res)
    tp.add_span_processor(SimpleSpanProcessor(mem))
    tp.add_span_processor(
        SimpleSpanProcessor(
            OTLPSpanExporter(
                endpoint=ls_common.otlp_traces_url(secrets),
                headers=ls_common.otlp_headers(project=PROJECT, secrets=secrets),
                timeout=30,
            )
        )
    )
    tracer = tp.get_tracer("tracecheck.probe")
    with tracer.start_as_current_span("openai.chat.spec_reasoning") as sp:
        sp.set_attribute("gen_ai.operation.name", "chat")
        sp.set_attribute("gen_ai.provider.name", "openai")
        sp.set_attribute("gen_ai.request.model", "gpt-5")
        sp.set_attribute("gen_ai.response.model", "gpt-5")
        sp.set_attribute("gen_ai.usage.input_tokens", 120)
        sp.set_attribute("gen_ai.usage.output_tokens", 900)
        sp.set_attribute("gen_ai.usage.reasoning.output_tokens", 640)
    ok = tp.force_flush(30000)
    tp.shutdown()
    spans = mem.get_finished_spans()
    tid = format(spans[0].context.trace_id, "032x") if spans else None
    return {"slug": slug, "flush_ok": ok, "trace_id": tid}


def probe_grpc_support():
    """Check whether LangSmith exposes OTLP/gRPC on api.smith.langchain.com:443."""
    import urllib.error
    import urllib.request

    # Standard OTLP/gRPC service path over HTTP/2 or HTTP/1.1 check via plain HTTPS POST
    # with application/grpc content-type to see exact HTTP status / response.
    secrets = ls_common.load_secrets()
    url = f"{ls_common.endpoint_base(secrets)}/opentelemetry.proto.collector.trace.v1.TraceService/Export"
    req = urllib.request.Request(
        url,
        data=b"\x00\x00\x00\x00\x00",
        headers={
            "x-api-key": secrets["LANGSMITH_API_KEY"],
            "Langsmith-Project": PROJECT,
            "Content-Type": "application/grpc",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return {"status": r.status, "body": r.read(300).decode("utf-8", errors="replace")}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "body": e.read(300).decode("utf-8", errors="replace")}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


def main():
    secrets = ls_common.load_secrets()
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_PROJECT"] = PROJECT
    os.environ["LANGSMITH_ENDPOINT"] = ls_common.endpoint_base(secrets)
    os.environ["LANGSMITH_API_KEY"] = secrets["LANGSMITH_API_KEY"]

    srv = mock_anthropic.serve(ls_common.PORT_ANTHROPIC)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{ls_common.PORT_ANTHROPIC}"

    start_dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=5)
    client = ls_common.make_client(secrets)

    r1 = run_wrap_messages_stream(base_url, "cache_read", f"ls-fu-{RUN_ID}-stream-cr", client)
    r2 = run_wrap_messages_stream(base_url, "cache_write_1h", f"ls-fu-{RUN_ID}-stream-cw1h", client)
    client.flush()
    srv.shutdown()

    r3 = send_synthetic_oai_spec_reasoning(f"ls-fu-{RUN_ID}-oai-specreas", secrets)
    r4 = probe_grpc_support()

    print("SENT:", json.dumps({"stream_cr": r1, "stream_cw1h": r2, "oai_specreas": r3, "grpc_probe": r4}, indent=2), flush=True)
    print("Waiting 15s for LangSmith ingestion...", flush=True)
    time.sleep(15)

    runs = [ls_common.sanitize_run(r) for r in client.list_runs(project_name=PROJECT, start_time=start_dt)]
    by_key = {}
    for r in runs:
        meta = r.get("metadata") or {}
        slug = meta.get("tracecheck_slug") or meta.get("otel.resource.service.name")
        if slug:
            by_key.setdefault(slug, []).append(r)

    out = {
        "run_id": RUN_ID,
        "probes": {
            "stream_cr": {**r1, "stored_runs": by_key.get(r1["slug"], [])},
            "stream_cw1h": {**r2, "stored_runs": by_key.get(r2["slug"], [])},
            "oai_specreas": {**r3, "stored_runs": by_key.get(r3["slug"], [])},
            "grpc_probe": r4,
        },
    }
    out_path = os.path.join(HERE, "raw_followup.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    for k, v in out["probes"].items():
        if isinstance(v, dict) and "stored_runs" in v:
            for sr in v["stored_runs"]:
                print(
                    f"READ {k}: status={sr['status']} in={sr['prompt_tokens']} out={sr['completion_tokens']} "
                    f"in_det={sr['prompt_token_details']} out_det={sr['completion_token_details']} "
                    f"cost={sr['total_cost']} in_cdet={sr['prompt_cost_details']} out_cdet={sr['completion_cost_details']} err={sr['error']}"
                )
    print(f"Saved {out_path}")


if __name__ == "__main__":
    main()
