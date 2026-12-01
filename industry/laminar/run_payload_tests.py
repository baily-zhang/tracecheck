"""Large-payload and batch-accumulation tests against self-hosted Laminar (HTTP & gRPC).

Tests PROTOCOL.md #4:
1. Single large span: payload/text_8m (small / 8 MB / small) with SimpleSpanProcessor and BatchSpanProcessor,
   over both OTLP/HTTP (default limit 5 MiB) and OTLP/gRPC (default limit 25 MiB).
2. Batch of 10 x 250 KiB prompts with BatchSpanProcessor (OpenInference & OpenLLMetry),
   plus threshold probes (12 x 250 KiB over HTTP to cross 5 MiB; 55 x 250 KiB over gRPC to cross 25 MiB).

Usage:
    python3 industry/laminar/run_payload_tests.py [--http-port 44400] [--grpc-port 44401] [--ch-port 44423]
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))

RAW_API_KEY = "lmnr_test_key_" + "a" * 50
PROJECT_ID = "22222222-2222-2222-2222-222222222222"

ENGLISH_UNIT = (
    "In a production observability pipeline, normal application requests carry moderate "
    "context windows, system instructions, retrieved passages, and conversation history. "
)

STACK_CFGS = {
    "openinference": {
        "module": "openinference.instrumentation.anthropic",
        "cls": "AnthropicInstrumentor",
        "pkg": "openinference-instrumentation-anthropic",
    },
    "openllmetry": {
        "module": "opentelemetry.instrumentation.anthropic",
        "cls": "AnthropicInstrumentor",
        "pkg": "opentelemetry-instrumentation-anthropic",
    },
}


def make_prompt(size_kib: int, call_idx: int) -> str:
    target_bytes = size_kib * 1024
    prefix = f"[Request {call_idx:03d}] Please summarize the following technical notes:\n"
    repeats = (target_bytes // len(ENGLISH_UNIT)) + 2
    return (prefix + ENGLISH_UNIT * repeats)[:target_bytes]


def run_worker(args: argparse.Namespace) -> None:
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    if args.protocol == "grpc":
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        otlp_exporter = OTLPSpanExporter(
            endpoint=args.endpoint,
            insecure=True,
            headers=(("authorization", f"Bearer {RAW_API_KEY}"),),
        )
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        otlp_exporter = OTLPSpanExporter(
            endpoint=args.endpoint,
            headers={"Authorization": f"Bearer {RAW_API_KEY}"},
        )

    in_mem = InMemorySpanExporter()
    resource = Resource.create({"service.name": f"laminar-payload-{args.stack}"})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(SimpleSpanProcessor(in_mem))
    if args.batch:
        provider.add_span_processor(BatchSpanProcessor(otlp_exporter))
    else:
        provider.add_span_processor(SimpleSpanProcessor(otlp_exporter))
    trace.set_tracer_provider(provider)

    cfg = STACK_CFGS[args.stack]
    mod = importlib.import_module(cfg["module"])
    getattr(mod, cfg["cls"])().instrument(tracer_provider=provider)

    import anthropic

    client = anthropic.Anthropic(api_key="test-key", base_url=args.mock_url)
    headers = {"x-tracecheck-scenario": "cache_read"}

    t0 = time.monotonic()
    if args.mode == "single_8m":
        # Same pattern as run_case.py payload/text_8m: small, 8_000_000 chars, small
        prompts = ["hi", "x" * 8_000_000, "hi"]
        for p in prompts:
            client.messages.create(
                model="claude-sonnet-4-5",
                max_tokens=200,
                system="You are a helpful assistant.",
                messages=[{"role": "user", "content": p}],
                extra_headers=headers,
            )
    elif args.mode == "batch":
        for i in range(args.calls):
            prompt = make_prompt(args.size_kib, i + 1)
            client.messages.create(
                model="claude-sonnet-4-5",
                max_tokens=200,
                system="You are a helpful assistant.",
                messages=[{"role": "user", "content": prompt}],
                extra_headers=headers,
            )
    calls_s = time.monotonic() - t0

    t1 = time.monotonic()
    provider.shutdown()
    shutdown_s = time.monotonic() - t1

    spans = []
    for s in in_mem.get_finished_spans():
        attrs = dict(s.attributes or {})
        attr_bytes = sum(len(str(v).encode("utf-8")) for v in attrs.values())
        spans.append({
            "trace": format(s.context.trace_id, "032x"),
            "id": format(s.context.span_id, "016x"),
            "name": s.name,
            "scope": s.instrumentation_scope.name if s.instrumentation_scope else "",
            "attr_bytes": attr_bytes,
        })
    print(json.dumps({
        "calls_s": round(calls_s, 3),
        "shutdown_s": round(shutdown_s, 3),
        "spans": spans,
    }))


def ch_query(sql: str, ch_port: int) -> list[dict]:
    url = f"http://127.0.0.1:{ch_port}/?user=ch_user&password=ch_passwd"
    req = urllib.request.Request(url, data=(sql + "\nFORMAT JSONEachRow").encode("utf-8"), method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        text = resp.read().decode("utf-8").strip()
    if not text:
        return []
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def wait_traces(trace_ids: set[str], ch_port: int, expected: int, timeout: float = 12.0) -> list[dict]:
    if not trace_ids:
        return []
    in_list = ", ".join(f"'{t}'" for t in sorted(trace_ids))
    sql = f"""
    SELECT
        lower(replaceAll(toString(trace_id), '-', '')) AS trace_hex,
        lower(replaceAll(toString(span_id), '-', '')) AS span_hex,
        name,
        span_type,
        input_tokens,
        output_tokens,
        total_cost,
        size_bytes,
        original_size_bytes,
        input_offloaded,
        output_offloaded,
        length(input) AS input_len,
        length(attributes) AS attrs_len
    FROM spans
    WHERE project_id = '{PROJECT_ID}'
      AND lower(replaceAll(toString(trace_id), '-', '')) IN ({in_list})
    """
    deadline = time.time() + timeout
    last: list[dict] = []
    stable = 0
    while time.time() < deadline:
        rows = ch_query(sql, ch_port)
        if len(rows) >= expected:
            return rows
        if len(rows) == len(last):
            stable += 1
            if stable >= 6 and time.time() > deadline - (timeout - 4.0):
                return rows
        else:
            stable = 0
        last = rows
        time.sleep(0.5)
    return last


def get_app_server_logs_since(since_ts: str) -> list[str]:
    res = subprocess.run(
        ["docker", "logs", "--since", since_ts, "ind-laminar-app-server"],
        capture_output=True, text=True, check=False,
    )
    lines = (res.stdout + "\n" + res.stderr).splitlines()
    # Filter out the known LITE mode sp_versioning cold-start noise
    return [l for l in lines if l.strip() and "SP_VERSIONING" not in l]


def run_case(
    case_id: str,
    mode: str,
    stack: str,
    protocol: str,
    batch: bool,
    endpoint: str,
    mock_url: str,
    ch_port: int,
    calls: int = 10,
    size_kib: int = 250,
    extra_env: dict[str, str] | None = None,
) -> dict:
    since_ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    cfg = STACK_CFGS[stack]
    otlp_pkg = (
        "opentelemetry-exporter-otlp-proto-grpc"
        if protocol == "grpc"
        else "opentelemetry-exporter-otlp-proto-http"
    )
    cmd = [
        "uv", "run", "-q", "--no-project",
        "--with", "anthropic",
        "--with", "opentelemetry-sdk",
        "--with", otlp_pkg,
        "--with", cfg["pkg"],
        "python", str(Path(__file__).resolve()),
        "--worker",
        "--mode", mode,
        "--stack", stack,
        "--protocol", protocol,
        "--endpoint", endpoint,
        "--mock-url", mock_url,
        "--calls", str(calls),
        "--size-kib", str(size_kib),
    ]
    if batch:
        cmd.append("--batch")

    env = os.environ.copy()
    env.pop("ANTHROPIC_OPEN_TELEMETRY", None)
    if extra_env:
        env.update(extra_env)

    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"{case_id} worker failed: {proc.stderr[-1500:]}")
    wout = json.loads(proc.stdout.strip().splitlines()[-1])

    tids = {s["trace"] for s in wout["spans"]}
    stored = wait_traces(tids, ch_port, expected=len(wout["spans"]), timeout=10.0)
    srv_logs = get_app_server_logs_since(since_ts)

    # Also check spans_large_io
    in_list = ", ".join(f"'{t}'" for t in sorted(tids))
    large_io = ch_query(
        f"SELECT lower(replaceAll(toString(trace_id), '-', '')) AS trace_hex, is_output, length(content) AS len "
        f"FROM spans_large_io WHERE project_id = '{PROJECT_ID}' AND lower(replaceAll(toString(trace_id), '-', '')) IN ({in_list})",
        ch_port,
    ) if tids else []

    rec = {
        "case_id": case_id,
        "mode": mode,
        "stack": stack,
        "protocol": protocol,
        "batch": batch,
        "calls": calls,
        "size_kib": size_kib,
        "extra_env": extra_env or {},
        "sent_spans": len(wout["spans"]),
        "total_attr_bytes": sum(s["attr_bytes"] for s in wout["spans"]),
        "max_span_attr_bytes": max((s["attr_bytes"] for s in wout["spans"]), default=0),
        "stored_spans": len(stored),
        "stored_total_tokens": sum(int(r["input_tokens"]) + int(r["output_tokens"]) for r in stored),
        "stored_total_cost": sum(float(r["total_cost"]) for r in stored),
        "stored_details": stored,
        "large_io_rows": large_io,
        "calls_s": wout["calls_s"],
        "shutdown_s": wout["shutdown_s"],
        "client_stderr": proc.stderr.strip(),
        "server_logs": srv_logs,
    }
    return rec


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--mode", choices=["single_8m", "batch"])
    parser.add_argument("--stack", choices=list(STACK_CFGS))
    parser.add_argument("--protocol", choices=["http", "grpc"])
    parser.add_argument("--batch", action="store_true")
    parser.add_argument("--endpoint", type=str)
    parser.add_argument("--mock-url", type=str)
    parser.add_argument("--calls", type=int, default=10)
    parser.add_argument("--size-kib", type=int, default=250)
    parser.add_argument("--http-port", type=int, default=44400)
    parser.add_argument("--grpc-port", type=int, default=44401)
    parser.add_argument("--ch-port", type=int, default=44423)
    parser.add_argument("--mock-port", type=int, default=44505)
    args = parser.parse_args()

    if args.worker:
        run_worker(args)
        return

    import mock_anthropic
    srv = mock_anthropic.serve(args.mock_port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    mock_url = f"http://127.0.0.1:{args.mock_port}"
    http_ep = f"http://127.0.0.1:{args.http_port}/v1/traces"
    grpc_ep = f"http://127.0.0.1:{args.grpc_port}"

    cases = [
        # 1. Single 8 MB span (small / 8 MB / small)
        ("text_8m-ollm-http-simple", "single_8m", "openllmetry", "http", False, http_ep, 3, 0, {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        ("text_8m-ollm-http-batch", "single_8m", "openllmetry", "http", True, http_ep, 3, 0, {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        ("text_8m-ollm-grpc-simple", "single_8m", "openllmetry", "grpc", False, grpc_ep, 3, 0, {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        ("text_8m-ollm-grpc-batch", "single_8m", "openllmetry", "grpc", True, grpc_ep, 3, 0, {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        ("text_8m-oi-http-simple", "single_8m", "openinference", "http", False, http_ep, 3, 0, None),
        ("text_8m-oi-grpc-simple", "single_8m", "openinference", "grpc", False, grpc_ep, 3, 0, None),
        ("text_8m-oi-grpc-batch", "single_8m", "openinference", "grpc", True, grpc_ep, 3, 0, None),
        # 2. Batch 10 x 250 KiB (PROTOCOL #4 baseline)
        ("batch-10x250k-oi-http", "batch", "openinference", "http", True, http_ep, 10, 250, None),
        ("batch-10x250k-oi-grpc", "batch", "openinference", "grpc", True, grpc_ep, 10, 250, None),
        ("batch-10x250k-ollm-http", "batch", "openllmetry", "http", True, http_ep, 10, 250, None),
        ("batch-10x250k-ollm-grpc", "batch", "openllmetry", "grpc", True, grpc_ep, 10, 250, None),
        # 3. Threshold crossing probes:
        # HTTP 5 MiB: 12 x 250 KiB OpenInference (~6.15 MB > 5 MiB) and 22 x 250 KiB OpenLLMetry (~5.6 MB > 5 MiB)
        ("batch-12x250k-oi-http", "batch", "openinference", "http", True, http_ep, 12, 250, None),
        ("batch-22x250k-ollm-http", "batch", "openllmetry", "http", True, http_ep, 22, 250, {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        # gRPC 25 MiB: 55 x 250 KiB OpenInference (~28.2 MB > 25 MiB)
        ("batch-55x250k-oi-grpc", "batch", "openinference", "grpc", True, grpc_ep, 55, 250, None),
    ]

    records = []
    for cid, mode, stack, proto, batch, ep, calls, skib, env_extra in cases:
        print(f"==> {cid} ...", flush=True)
        rec = run_case(cid, mode, stack, proto, batch, ep, mock_url, args.ch_port, calls, skib, env_extra)
        records.append(rec)
        err_line = rec["client_stderr"].splitlines()[-1][:140] if rec["client_stderr"] else "none"
        print(
            f"    sent={rec['sent_spans']} stored={rec['stored_spans']} "
            f"attr_bytes={rec['total_attr_bytes']:,} (max={rec['max_span_attr_bytes']:,}) "
            f"large_io={len(rec['large_io_rows'])} t_call={rec['calls_s']}s t_shut={rec['shutdown_s']}s "
            f"srv_logs={len(rec['server_logs'])} err={err_line}",
            flush=True,
        )

    out_path = HERE / "payload_results.json"
    out_path.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved {len(records)} payload records to {out_path}", flush=True)


if __name__ == "__main__":
    main()
