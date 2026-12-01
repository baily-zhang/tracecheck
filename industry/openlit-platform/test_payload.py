"""Large payload & batch limit tests against OpenLIT Platform's built-in otlp-receiver.

Tests default docker-compose configuration on both:
  - OTLP/gRPC: http://127.0.0.1:42417
  - OTLP/HTTP: http://127.0.0.1:42418/v1/traces

Scenarios (per industry/PROTOCOL.md item 4):
  1. payload/text_8m (small / 8 MB / small) with SimpleSpanProcessor and BatchSpanProcessor
     (OpenInference ~16 MB span, OpenLIT ~8 MB span)
  2. Batch of 10 x 250 KiB prompts with default BatchSpanProcessor (OpenInference ~5.1 MiB batch,
     and OpenLIT ~2.6 MiB / 20 x 250 KiB ~5.2 MiB batch)
"""

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(OUT_DIR))

import check
import mock_anthropic
from test_backend import VENV_LATEST, ch_exec, ch_query

OTLP_HTTP = "http://127.0.0.1:42418/v1/traces"
OTLP_GRPC = "http://127.0.0.1:42417"

ENGLISH_UNIT = (
    "In a production observability pipeline, normal application requests carry moderate "
    "context windows, system instructions, retrieved passages, and conversation history. "
)


def make_prompt(size_kib: int, call_idx: int) -> str:
    target_bytes = size_kib * 1024
    prefix = f"[Request {call_idx:03d}] Please summarize the following technical notes:\n"
    repeats = (target_bytes // len(ENGLISH_UNIT)) + 2
    return (prefix + (ENGLISH_UNIT * repeats))[:target_bytes]


def clear_traces() -> None:
    ch_exec("TRUNCATE TABLE IF EXISTS openlit.otel_traces")
    ch_exec("TRUNCATE TABLE IF EXISTS openlit.otel_traces_trace_id_ts")


def docker_logs_since(since_iso: str) -> str:
    p = subprocess.run(
        ["docker", "logs", "--since", since_iso, "ind-openlit-platform-openlit"],
        capture_output=True,
        text=True,
        check=False,
    )
    return ((p.stdout or "") + (p.stderr or "")).strip()


def query_ch_stats() -> dict:
    row = ch_query("""
        SELECT
            count() AS spans,
            sum(toInt64OrZero(SpanAttributes['gen_ai.usage.input_tokens'])) AS sum_genai_in,
            sum(toInt64OrZero(SpanAttributes['llm.token_count.prompt'])) AS sum_oi_in,
            max(arrayMax(arrayMap(v -> length(v), mapValues(SpanAttributes)))) AS max_attr_bytes,
            max(arraySum(arrayMap(v -> length(v), mapValues(SpanAttributes)))) AS max_span_attr_bytes
        FROM openlit.otel_traces
    """)[0]
    return {k: int(v) if str(v).isdigit() else v for k, v in row.items()}


def run_payload_8m(name: str, stack_name: str, protocol: str, batch: bool, base_url: str) -> dict:
    clear_traces()
    since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    env_backup = dict(os.environ)
    stderr_list: list[str] = []
    try:
        os.environ["TRACECHECK_OTLP_ENDPOINT"] = OTLP_GRPC if protocol == "grpc" else OTLP_HTTP
        if protocol == "grpc":
            os.environ["TRACECHECK_OTLP_PROTOCOL"] = "grpc"
        else:
            os.environ.pop("TRACECHECK_OTLP_PROTOCOL", None)
        if batch:
            os.environ["TRACECHECK_BATCH"] = "1"
        else:
            os.environ.pop("TRACECHECK_BATCH", None)
        os.environ["TRACECHECK_ONLY"] = "payload/text_8m"
        os.environ["ANTHROPIC_OPEN_TELEMETRY"] = "false"

        if stack_name == "openlit":
            os.environ["TRACECHECK_PYTHON"] = VENV_LATEST
            stack_def = (["openlit"], ["openlit"], "payload")
            extra_pkgs = []
        elif stack_name == "openinference":
            os.environ.pop("TRACECHECK_PYTHON", None)
            stack_def = (["openinference.anthropic"], ["openinference-instrumentation-anthropic"], "payload")
            extra_pkgs = [
                "opentelemetry-exporter-otlp-proto-grpc" if protocol == "grpc" else "opentelemetry-exporter-otlp-proto-http"
            ]
        else:
            raise ValueError(stack_name)

        old_cwd = os.getcwd()
        os.chdir(REPO_ROOT)
        try:
            sent = check.run(name, base_url, extra_pkgs=extra_pkgs, stack=stack_def, stderr=stderr_list)
        finally:
            os.chdir(old_cwd)
    finally:
        os.environ.clear()
        os.environ.update(env_backup)

    time.sleep(2.0)
    stats = query_ch_stats()
    logs = docker_logs_since(since)
    sent_spans = sum(len(c["spans"]) for c in sent)
    max_sent_bytes = max((s["attr_bytes"] for c in sent for s in c["spans"]), default=0)
    rec = {
        "test": name,
        "stack": stack_name,
        "protocol": protocol,
        "processor": "Batch" if batch else "Simple",
        "sent_spans": sent_spans,
        "max_sent_attr_bytes": max_sent_bytes,
        "stored": stats,
        "app_stderr": (stderr_list[0] if stderr_list else "").strip(),
        "container_logs": logs,
    }
    print(
        f"{name:34s} | sent={sent_spans} (max={max_sent_bytes:,}B) | stored={stats['spans']} "
        f"(max_attr={stats['max_attr_bytes']:,}B) | stderr={rec['app_stderr'].splitlines()[-1][:100] if rec['app_stderr'] else 'none'}",
        flush=True,
    )
    return rec


def run_batch_250k(name: str, stack_name: str, protocol: str, calls: int, size_kib: int, base_url: str) -> dict:
    clear_traces()
    since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    endpoint = OTLP_GRPC if protocol == "grpc" else OTLP_HTTP
    worker_code = f"""
import json, os, sys
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

if '{protocol}' == 'grpc':
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    exp = OTLPSpanExporter(endpoint='{endpoint}', insecure=True)
else:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    exp = OTLPSpanExporter(endpoint='{endpoint}')

in_mem = InMemorySpanExporter()
prov = TracerProvider(resource=Resource.create({{'service.name': '{name}'}}))
prov.add_span_processor(SimpleSpanProcessor(in_mem))
prov.add_span_processor(BatchSpanProcessor(exp))
trace.set_tracer_provider(prov)

if '{stack_name}' == 'openlit':
    import openlit
    openlit.init(disable_metrics=True, disable_events=True, disable_batch=True)
elif '{stack_name}' == 'openinference':
    from openinference.instrumentation.anthropic import AnthropicInstrumentor
    AnthropicInstrumentor().instrument(tracer_provider=prov)

import anthropic
client = anthropic.Anthropic(api_key='test-key', base_url='{base_url}')
unit = {ENGLISH_UNIT!r}
for i in range({calls}):
    target = {size_kib} * 1024
    prefix = f'[Request {{i+1:03d}}] '
    prompt = (prefix + unit * ((target // len(unit)) + 2))[:target]
    client.messages.create(
        model='claude-sonnet-4-5', max_tokens=200,
        system='You are a helpful assistant.',
        messages=[{{'role': 'user', 'content': prompt}}],
        extra_headers={{'x-tracecheck-scenario': 'cache_read'}},
    )
prov.shutdown()
spans = in_mem.get_finished_spans()
total_bytes = sum(sum(len(str(v).encode('utf-8')) for v in (s.attributes or {{}}).values()) for s in spans)
print(json.dumps({{'sent_spans': len(spans), 'total_attr_bytes': total_bytes}}))
"""
    env = dict(os.environ)
    env["ANTHROPIC_OPEN_TELEMETRY"] = "false"
    if stack_name == "openlit":
        cmd = [VENV_LATEST, "-c", worker_code]
    else:
        exp_pkg = "opentelemetry-exporter-otlp-proto-grpc" if protocol == "grpc" else "opentelemetry-exporter-otlp-proto-http"
        cmd = [
            "uv", "run", "-q", "--no-project",
            "--with", "anthropic",
            "--with", "opentelemetry-sdk",
            "--with", exp_pkg,
            "--with", "openinference-instrumentation-anthropic",
            "python", "-c", worker_code,
        ]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"{name} failed:\n{proc.stderr[-1500:]}")
    out_json = json.loads(proc.stdout.strip().splitlines()[-1])
    time.sleep(2.0)
    stats = query_ch_stats()
    logs = docker_logs_since(since)
    rec = {
        "test": name,
        "stack": stack_name,
        "protocol": protocol,
        "processor": "Batch",
        "calls": calls,
        "size_kib": size_kib,
        "sent_spans": out_json["sent_spans"],
        "total_sent_attr_bytes": out_json["total_attr_bytes"],
        "stored": stats,
        "app_stderr": proc.stderr.strip(),
        "container_logs": logs,
    }
    print(
        f"{name:34s} | sent={out_json['sent_spans']} (tot={out_json['total_attr_bytes']:,}B) | stored={stats['spans']} "
        f"| stderr={rec['app_stderr'].splitlines()[-1][:100] if rec['app_stderr'] else 'none'}",
        flush=True,
    )
    return rec


def main() -> None:
    srv = mock_anthropic.serve(42505)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base_url = "http://127.0.0.1:42505"

    results = []
    # 1. Single 8 MB payload tests
    for stack_name in ("openinference", "openlit"):
        for protocol in ("grpc", "http"):
            for batch in (False, True):
                tid = f"8m_{stack_name}_{protocol}_{'batch' if batch else 'simple'}"
                results.append(run_payload_8m(tid, stack_name, protocol, batch, base_url))

    # 2. Batch 10 x 250 KiB (OpenInference ~5.1 MiB; OpenLIT ~2.6 MiB and 20 x 250 KiB ~5.2 MiB)
    for protocol in ("grpc", "http"):
        results.append(run_batch_250k(f"batch_10x250k_oi_{protocol}", "openinference", protocol, 10, 250, base_url))
        results.append(run_batch_250k(f"batch_10x250k_openlit_{protocol}", "openlit", protocol, 10, 250, base_url))
        results.append(run_batch_250k(f"batch_20x250k_openlit_{protocol}", "openlit", protocol, 20, 250, base_url))

    # 3. Also test HTTP limit probe (e.g. 40 x 250 KiB ~20.5 MiB OpenInference over HTTP)
    results.append(run_batch_250k("batch_40x250k_oi_http", "openinference", "http", 40, 250, base_url))

    out_path = OUT_DIR / "raw_payload.json"
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False))
    print(f"\nSaved payload test results to {out_path}")
    srv.shutdown()


if __name__ == "__main__":
    main()
