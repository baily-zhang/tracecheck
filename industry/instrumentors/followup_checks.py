"""Targeted follow-up checks for edge cases & root causes:
1. Full span attributes & trace IDs for Logfire streaming (prompt duplication, outer span parent-child).
2. Exact attribute diff between Traceloop.init() and standalone OpenLLMetry instrumentors.
3. Local OTLP/HTTP wire export verification (port 41518) for both Logfire and Traceloop.init().
4. Logfire source inspection for cache_creation and reasoning token handling.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent
REPO_ROOT = OUT_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import mock_anthropic

PORT_MOCK = 41504
PORT_OTLP = 41518


def check_raw_logfire_details() -> dict:
    """Inspect exact keys & trace IDs from raw_results.json."""
    runs = json.loads((OUT_DIR / "raw_results.json").read_text())
    out = {}
    for run in runs:
        if run["stack"] == "logfire_anthropic" and run["provider"] == "anthropic":
            for r in run["results"]:
                if r["case"] in ("create/cache_write", "create_stream/cumulative"):
                    out[r["case"]] = [
                        {
                            "name": s["name"],
                            "scope": s["scope"],
                            "id": s["id"],
                            "parent": s["parent"],
                            "trace": s["trace"],
                            "attr_bytes": s["attr_bytes"],
                            "has_input_messages": "gen_ai.input.messages" in s["attributes"],
                            "has_output_messages": "gen_ai.output.messages" in s["attributes"],
                            "has_system_instructions": "gen_ai.system_instructions" in s["attributes"],
                            "all_keys": sorted(s["attributes"].keys()),
                        }
                        for s in r["spans"]
                    ]
        if run["stack"] == "logfire_openai" and run["provider"] == "openai":
            for r in run["results"]:
                if r["case"] in ("chat/cached", "chat_stream_usage/cached"):
                    out[f"openai_{r['case']}"] = [
                        {
                            "name": s["name"],
                            "scope": s["scope"],
                            "id": s["id"],
                            "parent": s["parent"],
                            "trace": s["trace"],
                            "attr_bytes": s["attr_bytes"],
                            "has_input_messages": "gen_ai.input.messages" in s["attributes"],
                            "has_output_messages": "gen_ai.output.messages" in s["attributes"],
                            "all_keys": sorted(s["attributes"].keys()),
                        }
                        for s in r["spans"]
                    ]
    return out


def run_outer_span_logfire(base_url: str) -> dict:
    """Check Logfire span hierarchy when wrapped inside an application outer span."""
    code = f"""
import json, anthropic, logfire
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

exp = InMemorySpanExporter()
logfire.configure(send_to_logfire=False, console=False, metrics=False,
                  additional_span_processors=[SimpleSpanProcessor(exp)])
logfire.instrument_anthropic()
client = anthropic.Anthropic(api_key="test", base_url={base_url!r})
tracer = trace.get_tracer("app")

out = {{}}
for mode in ["create", "stream"]:
    exp.clear()
    with tracer.start_as_current_span("app.request"):
        kw = dict(model="claude-sonnet-4-5", max_tokens=200,
                  messages=[{{"role": "user", "content": "hi"}}],
                  extra_headers={{"x-tracecheck-scenario": "cache_read", "x-tracecheck-delta-style": "cumulative"}})
        if mode == "create":
            client.messages.create(**kw)
        else:
            for _ in client.messages.create(stream=True, **kw):
                pass
    logfire.force_flush()
    out[mode] = [{{
        "name": s.name, "scope": s.instrumentation_scope.name,
        "id": format(s.context.span_id, "016x"),
        "parent": format(s.parent.span_id, "016x") if s.parent else None,
        "trace": format(s.context.trace_id, "032x"),
        "usage_keys": sorted(k for k in s.attributes if "usage" in k),
    }} for s in exp.get_finished_spans()]
print(json.dumps(out))
"""
    p = subprocess.run(
        ["uv", "run", "-q", "--no-project", "--with", "logfire", "--with", "anthropic", "--with", "opentelemetry-sdk", "python", "-c", code],
        capture_output=True, text=True, check=True,
    )
    return json.loads(p.stdout.strip().splitlines()[-1])


def compare_traceloop_vs_standalone(base_url: str) -> dict:
    """Diff span attributes, names, resource attrs, and behavior between Traceloop.init()
    and standalone opentelemetry-instrumentation-anthropic."""
    code_tl = f"""
import json, anthropic
from opentelemetry import trace
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from traceloop.sdk import Traceloop

exp = InMemorySpanExporter()
Traceloop.init(app_name="diff-test", exporter=exp, disable_batch=True, telemetry_enabled=False)
client = anthropic.Anthropic(api_key="test", base_url={base_url!r})
with trace.get_tracer("app").start_as_current_span("app.request"):
    client.messages.create(model="claude-sonnet-4-5", max_tokens=200,
        messages=[{{"role": "user", "content": "hi"}}],
        extra_headers={{"x-tracecheck-scenario": "cache_read"}})
tp = trace.get_tracer_provider()
if hasattr(tp, "force_flush"): tp.force_flush()
spans = []
for s in exp.get_finished_spans():
    spans.append({{
        "name": s.name, "scope": s.instrumentation_scope.name,
        "parent": format(s.parent.span_id, "016x") if s.parent else None,
        "trace": format(s.context.trace_id, "032x"),
        "resource": dict(s.resource.attributes),
        "attr_keys": sorted(s.attributes.keys()),
        "attrs": {{k: str(v)[:120] for k, v in s.attributes.items()}},
    }})
print(json.dumps({{"spans": spans, "processors": [type(p).__name__ for p in getattr(tp, "_active_span_processor", None)._span_processors]}}))
"""
    code_sa = f"""
import json, anthropic
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.instrumentation.anthropic import AnthropicInstrumentor

exp = InMemorySpanExporter()
tp = TracerProvider()
tp.add_span_processor(SimpleSpanProcessor(exp))
trace.set_tracer_provider(tp)
AnthropicInstrumentor().instrument(tracer_provider=tp)
client = anthropic.Anthropic(api_key="test", base_url={base_url!r})
with trace.get_tracer("app").start_as_current_span("app.request"):
    client.messages.create(model="claude-sonnet-4-5", max_tokens=200,
        messages=[{{"role": "user", "content": "hi"}}],
        extra_headers={{"x-tracecheck-scenario": "cache_read"}})
tp.force_flush()
spans = []
for s in exp.get_finished_spans():
    spans.append({{
        "name": s.name, "scope": s.instrumentation_scope.name,
        "parent": format(s.parent.span_id, "016x") if s.parent else None,
        "trace": format(s.context.trace_id, "032x"),
        "resource": dict(s.resource.attributes),
        "attr_keys": sorted(s.attributes.keys()),
        "attrs": {{k: str(v)[:120] for k, v in s.attributes.items()}},
    }})
print(json.dumps({{"spans": spans}}))
"""
    p_tl = subprocess.run(
        ["uv", "run", "-q", "--no-project", "--with", "traceloop-sdk", "--with", "anthropic", "python", "-c", code_tl],
        capture_output=True, text=True, check=True,
    )
    p_sa = subprocess.run(
        ["uv", "run", "-q", "--no-project", "--with", "opentelemetry-instrumentation-anthropic", "--with", "anthropic", "--with", "opentelemetry-sdk", "python", "-c", code_sa],
        capture_output=True, text=True, check=True,
    )
    return {
        "traceloop_init": json.loads(p_tl.stdout.strip().splitlines()[-1]),
        "standalone_anthropic": json.loads(p_sa.stdout.strip().splitlines()[-1]),
    }


def check_otlp_wire_export(base_url: str) -> dict:
    """Start a local OTLP/HTTP receiver on port 41518 and test exporting from both
    Logfire (via OTLPSpanExporter in additional_span_processors) and Traceloop.init(api_endpoint=...)."""
    received = []

    class OTLPHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("content-length", 0))
            body = self.rfile.read(n)
            received.append({
                "path": self.path,
                "content_type": self.headers.get("content-type"),
                "bytes": len(body),
                "has_auth": "authorization" in {k.lower() for k in self.headers.keys()},
            })
            self.send_response(200)
            self.send_header("content-type", "application/x-protobuf")
            self.send_header("content-length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", PORT_OTLP), OTLPHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    out = {}
    try:
        # 1. Traceloop.init(api_endpoint="http://127.0.0.1:41518", disable_batch=True) WITHOUT api_key
        received.clear()
        code_tl_otlp = f"""
import anthropic
from traceloop.sdk import Traceloop
Traceloop.init(app_name="otlp-test", api_endpoint="http://127.0.0.1:{PORT_OTLP}", disable_batch=True, telemetry_enabled=False)
client = anthropic.Anthropic(api_key="test", base_url={base_url!r})
client.messages.create(model="claude-sonnet-4-5", max_tokens=200,
    messages=[{{"role": "user", "content": "hi"}}],
    extra_headers={{"x-tracecheck-scenario": "cache_write"}})
"""
        p1 = subprocess.run(
            ["uv", "run", "-q", "--no-project", "--with", "traceloop-sdk", "--with", "anthropic", "python", "-c", code_tl_otlp],
            capture_output=True, text=True,
        )
        out["traceloop_otlp_no_key"] = {
            "rc": p1.returncode,
            "stdout": p1.stdout.strip()[:500],
            "stderr": p1.stderr.strip()[:500],
            "received": list(received),
        }

        # 2. Logfire with OTLPSpanExporter to port 41518
        received.clear()
        code_lf_otlp = f"""
import anthropic, logfire
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
exp = OTLPSpanExporter(endpoint="http://127.0.0.1:{PORT_OTLP}/v1/traces")
logfire.configure(send_to_logfire=False, console=False, metrics=False,
                  additional_span_processors=[SimpleSpanProcessor(exp)])
logfire.instrument_anthropic()
client = anthropic.Anthropic(api_key="test", base_url={base_url!r})
client.messages.create(model="claude-sonnet-4-5", max_tokens=200,
    messages=[{{"role": "user", "content": "hi"}}],
    extra_headers={{"x-tracecheck-scenario": "cache_write"}})
logfire.force_flush()
logfire.shutdown()
"""
        p2 = subprocess.run(
            ["uv", "run", "-q", "--no-project", "--with", "logfire", "--with", "anthropic",
             "--with", "opentelemetry-exporter-otlp-proto-http", "python", "-c", code_lf_otlp],
            capture_output=True, text=True,
        )
        out["logfire_otlp"] = {
            "rc": p2.returncode,
            "stdout": p2.stdout.strip()[:500],
            "stderr": p2.stderr.strip()[:500],
            "received": list(received),
        }
    finally:
        srv.shutdown()
    return out


def inspect_logfire_usage_source() -> dict:
    """Inspect Logfire's source code for how it maps Anthropic/OpenAI usage attributes."""
    code = """
import inspect, json
from logfire._internal.integrations.llm_providers import anthropic as lf_ant, openai as lf_oai, semconv
print(json.dumps({
    "anthropic_src": inspect.getsource(lf_ant),
    "openai_src": inspect.getsource(lf_oai),
}))
"""
    p = subprocess.run(
        ["uv", "run", "-q", "--no-project", "--with", "logfire", "python", "-c", code],
        capture_output=True, text=True, check=True,
    )
    return json.loads(p.stdout.strip().splitlines()[-1])


def main() -> None:
    srv = mock_anthropic.serve(PORT_MOCK)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{PORT_MOCK}"
    try:
        report = {
            "raw_logfire_details": check_raw_logfire_details(),
            "outer_span_logfire": run_outer_span_logfire(base_url),
            "traceloop_vs_standalone": compare_traceloop_vs_standalone(base_url),
            "otlp_wire_export": check_otlp_wire_export(base_url),
        }
        (OUT_DIR / "followup_results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
        print(json.dumps(report, indent=2, ensure_ascii=False))

        src = inspect_logfire_usage_source()
        # Print only lines mentioning usage / cache / reasoning / thinking
        for name, txt in src.items():
            print(f"\n=== {name} (usage/cache/reasoning lines) ===")
            for i, line in enumerate(txt.splitlines(), 1):
                if any(k in line.lower() for k in ("usage", "cache", "reason", "think", "token")):
                    print(f"  L{i}: {line}")
    finally:
        srv.shutdown()


if __name__ == "__main__":
    main()
