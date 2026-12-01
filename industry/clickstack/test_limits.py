#!/usr/bin/env python3
"""Test ClickStack 2.47.0 OTel Collector default limits, batch accumulation,
exact gRPC/HTTP byte boundaries, ClickHouse storage truncation, duplicate spans,
and auth behavior.

Host port range strictly within 42100-42199:
  - ClickStack OTLP gRPC: 127.0.0.1:42117
  - ClickStack OTLP HTTP: 127.0.0.1:42118
  - Mock Anthropic server: 127.0.0.1:42194
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))

CONTAINER = "ind-clickstack-main"
OTLP_GRPC = "http://127.0.0.1:42117"
OTLP_HTTP = "http://127.0.0.1:42118/v1/traces"
API_KEY = "tracecheck-local-key"
MOCK_PORT = 42194

ENGLISH_UNIT = (
    "In a production observability pipeline, normal application requests carry moderate "
    "context windows, system instructions, retrieved passages, and conversation history. "
)


def make_prompt(size_kib: int, idx: int) -> str:
    target = size_kib * 1024
    prefix = f"[Request {idx:03d}] Please summarize the following technical notes:\n"
    repeats = (target // len(ENGLISH_UNIT)) + 2
    return (prefix + ENGLISH_UNIT * repeats)[:target]


def ch_exec(sql: str) -> str:
    res = subprocess.run(
        ["docker", "exec", CONTAINER, "clickhouse-client", "-q", sql],
        capture_output=True, text=True, check=True,
    )
    return res.stdout.strip()


def ch_query_json(sql: str) -> list[dict]:
    res = subprocess.run(
        ["docker", "exec", CONTAINER, "clickhouse-client", "--format", "JSONEachRow", "-q", sql],
        capture_output=True, text=True, check=True,
    )
    return [json.loads(line) for line in res.stdout.splitlines() if line.strip()]


def container_log_lines() -> dict[str, int]:
    res = subprocess.run(
        [
            "docker", "exec", CONTAINER, "sh", "-c",
            "wc -l /var/log/otel-collector.log /var/log/clickhouse.log /var/log/app.log 2>/dev/null"
        ],
        capture_output=True, text=True, check=False,
    )
    counts = {}
    for line in res.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1].startswith("/var/log/"):
            counts[parts[1]] = int(parts[0])
    dlogs = subprocess.run(["docker", "logs", CONTAINER], capture_output=True, text=True, check=False)
    counts["docker_logs"] = len(((dlogs.stdout or "") + (dlogs.stderr or "")).splitlines())
    return counts


def tail_new_logs(before: dict[str, int], after: dict[str, int]) -> dict[str, list[str]]:
    diffs: dict[str, list[str]] = {}
    for path in ("/var/log/otel-collector.log", "/var/log/clickhouse.log", "/var/log/app.log"):
        delta = after.get(path, 0) - before.get(path, 0)
        if delta > 0:
            res = subprocess.run(
                ["docker", "exec", CONTAINER, "tail", "-n", str(delta), path],
                capture_output=True, text=True, check=False,
            )
            diffs[path] = res.stdout.splitlines()
    return diffs


def wait_ch_service(service_name: str, expected: int, timeout: float = 12.0) -> list[dict]:
    deadline = time.time() + timeout
    rows: list[dict] = []
    while time.time() < deadline:
        rows = ch_query_json(
            f"SELECT TraceId, SpanId, SpanName, ScopeName, "
            f"arrayReduce('max', arrayMap(v -> length(v), mapValues(SpanAttributes))) AS max_attr_bytes, "
            f"arraySum(arrayMap(v -> length(v), mapValues(SpanAttributes))) AS total_attr_bytes, "
            f"SpanAttributes['gen_ai.usage.input_tokens'] AS gai_in, "
            f"SpanAttributes['llm.token_count.prompt'] AS oi_in "
            f"FROM default.otel_traces WHERE ServiceName = '{service_name}'"
        )
        if expected > 0 and len(rows) >= expected:
            time.sleep(0.5)
            rows = ch_query_json(
                f"SELECT TraceId, SpanId, SpanName, ScopeName, "
                f"arrayReduce('max', arrayMap(v -> length(v), mapValues(SpanAttributes))) AS max_attr_bytes, "
                f"arraySum(arrayMap(v -> length(v), mapValues(SpanAttributes))) AS total_attr_bytes, "
                f"SpanAttributes['gen_ai.usage.input_tokens'] AS gai_in, "
                f"SpanAttributes['llm.token_count.prompt'] AS oi_in "
                f"FROM default.otel_traces WHERE ServiceName = '{service_name}'"
            )
            return rows
        time.sleep(1.0)
    return rows


# ---------------------------------------------------------------------------
# Worker for batch accumulation scenarios (runs inside isolated uv env)
# ---------------------------------------------------------------------------
def run_batch_worker(args: argparse.Namespace) -> None:
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    in_mem = InMemorySpanExporter()
    provider = TracerProvider(resource=Resource.create({"service.name": args.service}))
    provider.add_span_processor(SimpleSpanProcessor(in_mem))

    if args.protocol == "grpc":
        import grpc
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        comp = grpc.Compression.Gzip if args.gzip else grpc.Compression.NoCompression
        exp = OTLPSpanExporter(
            endpoint=args.endpoint, insecure=True,
            headers=(("authorization", API_KEY),),
            compression=comp,
        )
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import Compression, OTLPSpanExporter
        comp = Compression.Gzip if args.gzip else Compression.NoCompression
        exp = OTLPSpanExporter(
            endpoint=args.endpoint,
            headers={"authorization": API_KEY},
            compression=comp,
        )

    provider.add_span_processor(BatchSpanProcessor(exp))
    trace.set_tracer_provider(provider)

    if args.stack == "openinference":
        mod = importlib.import_module("openinference.instrumentation.anthropic")
    else:
        mod = importlib.import_module("opentelemetry.instrumentation.anthropic")
    mod.AnthropicInstrumentor().instrument(tracer_provider=provider)

    import anthropic
    client = anthropic.Anthropic(api_key="test-key", base_url=args.mock_url)
    t0 = time.monotonic()
    for i in range(args.calls):
        client.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=200,
            system="You are a helpful assistant.",
            messages=[{"role": "user", "content": make_prompt(args.size_kib, i + 1)}],
            extra_headers={"x-tracecheck-scenario": "cache_read"},
        )
    calls_s = time.monotonic() - t0
    t1 = time.monotonic()
    provider.shutdown()
    shutdown_s = time.monotonic() - t1

    spans = in_mem.get_finished_spans()
    total_attr_bytes = sum(
        sum(len(str(v).encode("utf-8")) for v in (s.attributes or {}).values())
        for s in spans
    )
    print(json.dumps({
        "sent_spans": len(spans),
        "total_attr_bytes": total_attr_bytes,
        "calls_s": round(calls_s, 3),
        "shutdown_s": round(shutdown_s, 3),
    }))


# ---------------------------------------------------------------------------
# Worker for synthetic exact-byte gRPC probe (needs grpcio + otel proto)
# ---------------------------------------------------------------------------
def run_grpc_probe_worker(args: argparse.Namespace) -> None:
    import grpc
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2, trace_service_pb2_grpc
    from opentelemetry.proto.common.v1 import common_pb2
    from opentelemetry.proto.resource.v1 import resource_pb2
    from opentelemetry.proto.trace.v1 import trace_pb2

    def build_req(target_bytes: int, svc: str) -> tuple[trace_service_pb2.ExportTraceServiceRequest, str]:
        tid = secrets.token_bytes(16)
        sid = secrets.token_bytes(8)
        now = time.time_ns()

        def make_with_len(n: int) -> trace_service_pb2.ExportTraceServiceRequest:
            span = trace_pb2.Span(
                trace_id=tid, span_id=sid, name="probe-grpc",
                kind=trace_pb2.Span.SPAN_KIND_INTERNAL,
                start_time_unix_nano=now, end_time_unix_nano=now + 1000,
                attributes=[
                    common_pb2.KeyValue(key="gen_ai.usage.input_tokens", value=common_pb2.AnyValue(int_value=1234)),
                    common_pb2.KeyValue(key="probe.payload", value=common_pb2.AnyValue(string_value="A" * n)),
                ],
            )
            return trace_service_pb2.ExportTraceServiceRequest(
                resource_spans=[trace_pb2.ResourceSpans(
                    resource=resource_pb2.Resource(attributes=[
                        common_pb2.KeyValue(key="service.name", value=common_pb2.AnyValue(string_value=svc)),
                    ]),
                    scope_spans=[trace_pb2.ScopeSpans(spans=[span])],
                )]
            )

        # Binary search exact payload length so SerializeToString() == target_bytes
        lo, hi = max(1, target_bytes - 512), target_bytes
        while lo < hi:
            mid = (lo + hi) // 2
            sz = len(make_with_len(mid).SerializeToString())
            if sz < target_bytes:
                lo = mid + 1
            else:
                hi = mid
        req = make_with_len(lo)
        assert len(req.SerializeToString()) == target_bytes, f"got {len(req.SerializeToString())} != {target_bytes}"
        return req, tid.hex()

    results = []
    for label, target, use_gzip in [
        ("grpc_exact_4mib", 4 * 1024 * 1024, False),
        ("grpc_4mib_plus_1b", 4 * 1024 * 1024 + 1, False),
        ("grpc_4mib_plus_1b_gzip", 4 * 1024 * 1024 + 1, True),
    ]:
        svc = f"probe-{label}"
        req, tid = build_req(target, svc)
        ch = grpc.insecure_channel(
            "127.0.0.1:42117",
            options=[
                ("grpc.max_send_message_length", 64 * 1024 * 1024),
                ("grpc.max_receive_message_length", 64 * 1024 * 1024),
            ],
        )
        stub = trace_service_pb2_grpc.TraceServiceStub(ch)
        comp = grpc.Compression.Gzip if use_gzip else grpc.Compression.NoCompression
        ok, err = True, None
        try:
            stub.Export(req, metadata=(("authorization", API_KEY),), compression=comp, timeout=15)
        except grpc.RpcError as e:
            ok = False
            err = f"{e.code()}: {e.details()}"
        ch.close()
        results.append({
            "label": label, "service": svc, "trace_id": tid,
            "wire_serialized_bytes": len(req.SerializeToString()),
            "gzip": use_gzip, "ok": ok, "error": err,
        })
    print(json.dumps(results))


# ---------------------------------------------------------------------------
# Pure stdlib HTTP probes (exact 20 MiB boundary, 18 MiB attribute, duplicate span, auth check)
# ---------------------------------------------------------------------------
def build_otlp_json_span(
    svc: str,
    trace_id: str,
    span_id: str,
    attrs: list[dict],
    end_offset_ns: int = 1000,
) -> dict:
    now = time.time_ns()
    return {
        "resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": svc}}]},
            "scopeSpans": [{
                "scope": {"name": "tracecheck.probe"},
                "spans": [{
                    "traceId": trace_id,
                    "spanId": span_id,
                    "name": "probe-http",
                    "kind": 1,
                    "startTimeUnixNano": str(now),
                    "endTimeUnixNano": str(now + end_offset_ns),
                    "attributes": attrs,
                }],
            }],
        }]
    }


def post_otlp_json(payload_bytes: bytes, use_gzip: bool = False, include_auth: bool = True) -> dict:
    headers = {"Content-Type": "application/json"}
    if include_auth:
        headers["Authorization"] = API_KEY
    body = payload_bytes
    if use_gzip:
        body = gzip.compress(payload_bytes)
        headers["Content-Encoding"] = "gzip"
    req = urllib.request.Request(OTLP_HTTP, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return {
                "status": resp.status,
                "body": resp.read().decode("utf-8", errors="replace"),
                "raw_bytes": len(payload_bytes),
                "wire_bytes": len(body),
            }
    except urllib.error.HTTPError as e:
        return {
            "status": e.code,
            "body": e.read().decode("utf-8", errors="replace"),
            "raw_bytes": len(payload_bytes),
            "wire_bytes": len(body),
        }


def make_exact_json_body(svc: str, target_bytes: int) -> tuple[bytes, str]:
    tid = secrets.token_hex(16)
    sid = secrets.token_hex(8)
    base = build_otlp_json_span(svc, tid, sid, [
        {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "1234"}},
        {"key": "probe.payload", "value": {"stringValue": ""}},
    ])
    empty_bytes = len(json.dumps(base, separators=(",", ":")).encode("utf-8"))
    pad_len = target_bytes - empty_bytes
    assert pad_len > 0
    base["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"][1]["value"]["stringValue"] = "B" * pad_len
    out = json.dumps(base, separators=(",", ":")).encode("utf-8")
    assert len(out) == target_bytes, f"{len(out)} != {target_bytes}"
    return out, tid


def run_payload_case(
    case_id: str, stack_name: str, proto: str, batch: bool, mock_url: str
) -> dict:
    import check

    svc_tag = f"tracecheck-{'openinference.anthropic' if stack_name == 'openinference' else 'openllmetry.anthropic'}"
    ch_exec("TRUNCATE TABLE default.otel_traces")
    logs_before = container_log_lines()

    extra_pkgs = ["opentelemetry-exporter-otlp-proto-grpc" if proto == "grpc" else "opentelemetry-exporter-otlp-proto-http"]
    env = {
        "TRACECHECK_OTLP_ENDPOINT": OTLP_GRPC if proto == "grpc" else OTLP_HTTP,
        "TRACECHECK_OTLP_PROTOCOL": "grpc" if proto == "grpc" else None,
        "TRACECHECK_BATCH": "1" if batch else None,
        "TRACECHECK_ONLY": case_id,
        "OTEL_EXPORTER_OTLP_TRACES_HEADERS": f"authorization={API_KEY}",
    }
    old = {}
    for k, v in env.items():
        old[k] = os.environ.get(k)
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

    stderr_buf: list[str] = []
    t0 = time.monotonic()
    try:
        results = check.run(stack_name, mock_url, extra_pkgs=extra_pkgs, stack=(
            check.STACKS[stack_name][0], check.STACKS[stack_name][1], "payload"
        ), stderr=stderr_buf)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    elapsed = round(time.monotonic() - t0, 3)

    sent_spans = results[0]["spans"] if results else []
    expected = len(sent_spans)
    rows = wait_ch_service(svc_tag, expected, timeout=12.0)
    logs_after = container_log_lines()

    sent_max_attr = max((s["max_attr"][0] for s in sent_spans), default=0)
    stored_max_attr = max((int(r["max_attr_bytes"]) for r in rows), default=0)
    return {
        "case": case_id,
        "stack": stack_name,
        "protocol": proto,
        "processor": "Batch" if batch else "Simple",
        "elapsed_s": elapsed,
        "sent_spans": expected,
        "stored_spans": len(rows),
        "sent_max_attr_bytes": sent_max_attr,
        "stored_max_attr_bytes": stored_max_attr,
        "stderr": stderr_buf[0].strip() if stderr_buf else "",
        "log_deltas": {k: logs_after.get(k, 0) - logs_before.get(k, 0) for k in logs_after},
        "new_logs": tail_new_logs(logs_before, logs_after),
    }


def run_batch_case(
    label: str, stack: str, proto: str, size_kib: int, calls: int, use_gzip: bool, mock_url: str
) -> dict:
    svc = f"batch-{label}"
    ch_exec("TRUNCATE TABLE default.otel_traces")
    logs_before = container_log_lines()

    inst_pkg = "openinference-instrumentation-anthropic" if stack == "openinference" else "opentelemetry-instrumentation-anthropic"
    exp_pkg = "opentelemetry-exporter-otlp-proto-grpc" if proto == "grpc" else "opentelemetry-exporter-otlp-proto-http"
    cmd = [
        "uv", "run", "-q", "--no-project",
        "--with", "anthropic",
        "--with", "opentelemetry-sdk",
        "--with", exp_pkg,
        "--with", inst_pkg,
        "python", str(Path(__file__).resolve()),
        "--batch-worker",
        "--stack", stack,
        "--protocol", proto,
        "--size-kib", str(size_kib),
        "--calls", str(calls),
        "--service", svc,
        "--mock-url", mock_url,
        "--endpoint", OTLP_GRPC if proto == "grpc" else OTLP_HTTP,
    ]
    if use_gzip:
        cmd.append("--gzip")
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    wout = json.loads(proc.stdout.strip().splitlines()[-1])
    rows = wait_ch_service(svc, wout["sent_spans"], timeout=12.0)
    logs_after = container_log_lines()
    return {
        "label": label,
        "stack": stack,
        "protocol": proto,
        "size_kib": size_kib,
        "calls": calls,
        "gzip": use_gzip,
        "sent_spans": wout["sent_spans"],
        "stored_spans": len(rows),
        "total_attr_bytes": wout["total_attr_bytes"],
        "calls_s": wout["calls_s"],
        "shutdown_s": wout["shutdown_s"],
        "stderr": proc.stderr.strip(),
        "log_deltas": {k: logs_after.get(k, 0) - logs_before.get(k, 0) for k in logs_after},
        "new_logs": tail_new_logs(logs_before, logs_after),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch-worker", action="store_true")
    parser.add_argument("--grpc-probe-worker", action="store_true")
    parser.add_argument("--stack")
    parser.add_argument("--protocol")
    parser.add_argument("--size-kib", type=int)
    parser.add_argument("--calls", type=int)
    parser.add_argument("--service")
    parser.add_argument("--mock-url")
    parser.add_argument("--endpoint")
    parser.add_argument("--gzip", action="store_true")
    args = parser.parse_args()

    if args.batch_worker:
        run_batch_worker(args)
        return
    if args.grpc_probe_worker:
        run_grpc_probe_worker(args)
        return

    import mock_anthropic
    srv = mock_anthropic.serve(MOCK_PORT)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    mock_url = f"http://127.0.0.1:{MOCK_PORT}"

    # 1. Single large span tests
    payload_results = []
    payload_matrix = [
        ("payload/text_8m", "openinference", "grpc", False),
        ("payload/text_8m", "openinference", "grpc", True),
        ("payload/text_8m", "openinference", "http", False),
        ("payload/text_8m", "openinference", "http", True),
        ("payload/text_8m", "openllmetry", "grpc", False),
        ("payload/text_8m", "openllmetry", "grpc", True),
        ("payload/text_8m", "openllmetry", "http", False),
        ("payload/text_8m", "openllmetry", "http", True),
        ("payload/text_2m", "openinference", "grpc", False),
        ("payload/text_2m", "openinference", "grpc", True),
        ("payload/image_3m", "openinference", "grpc", False),
        ("payload/image_3m", "openinference", "http", False),
    ]
    print("=== 1. Single Large Span Tests ===", flush=True)
    for cid, st, pr, ba in payload_matrix:
        rec = run_payload_case(cid, st, pr, ba, mock_url)
        payload_results.append(rec)
        print(
            f"  {cid:17s} {st:13s} {pr:4s} {rec['processor']:6s} "
            f"stored={rec['stored_spans']}/{rec['sent_spans']} "
            f"max_attr={rec['stored_max_attr_bytes']}/{rec['sent_max_attr_bytes']} "
            f"t={rec['elapsed_s']}s otel_log_delta={rec['log_deltas'].get('/var/log/otel-collector.log', 0)}",
            flush=True,
        )

    # 2. Batch accumulation tests
    batch_results = []
    batch_matrix = [
        ("oi-10x250k-grpc", "openinference", "grpc", 250, 10, False),
        ("oi-10x250k-grpc-gzip", "openinference", "grpc", 250, 10, True),
        ("oi-10x250k-http", "openinference", "http", 250, 10, False),
        ("ollm-10x250k-grpc", "openllmetry", "grpc", 250, 10, False),
        ("ollm-20x250k-grpc", "openllmetry", "grpc", 250, 20, False),
        ("oi-45x250k-http", "openinference", "http", 250, 45, False),
        ("oi-45x250k-http-gzip", "openinference", "http", 250, 45, True),
    ]
    print("\n=== 2. Batch Accumulation Tests ===", flush=True)
    for lbl, st, pr, sk, n, gz in batch_matrix:
        rec = run_batch_case(lbl, st, pr, sk, n, gz, mock_url)
        batch_results.append(rec)
        print(
            f"  {lbl:22s} stored={rec['stored_spans']}/{rec['sent_spans']} "
            f"attr_bytes={rec['total_attr_bytes']:,} "
            f"otel_log_delta={rec['log_deltas'].get('/var/log/otel-collector.log', 0)} "
            f"err={(rec['stderr'].splitlines()[-1][:100] if rec['stderr'] else 'none')}",
            flush=True,
        )

    # 3. Exact gRPC 4 MiB boundary probe
    print("\n=== 3. Exact gRPC 4 MiB Boundary Probe ===", flush=True)
    ch_exec("TRUNCATE TABLE default.otel_traces")
    logs_before = container_log_lines()
    proc = subprocess.run(
        [
            "uv", "run", "-q", "--no-project",
            "--with", "opentelemetry-exporter-otlp-proto-grpc",
            "python", str(Path(__file__).resolve()),
            "--grpc-probe-worker",
        ],
        capture_output=True, text=True, check=True,
    )
    grpc_probes = json.loads(proc.stdout.strip().splitlines()[-1])
    time.sleep(7.0)
    logs_after = container_log_lines()
    for p in grpc_probes:
        rows = ch_query_json(f"SELECT count() AS c FROM default.otel_traces WHERE TraceId = '{p['trace_id']}'")
        p["stored_rows"] = int(rows[0]["c"]) if rows else 0
        print(f"  {p['label']:24s} bytes={p['wire_serialized_bytes']} ok={p['ok']} stored={p['stored_rows']} err={p['error']}", flush=True)
    grpc_probe_logs = {
        "deltas": {k: logs_after.get(k, 0) - logs_before.get(k, 0) for k in logs_after},
        "new_logs": tail_new_logs(logs_before, logs_after),
    }

    # 4. Exact HTTP 20 MiB boundary, 18 MiB single attribute integrity, protocol duplicates, auth check
    print("\n=== 4. Exact HTTP 20 MiB, 18 MiB Integrity, Duplicate & Auth Probes ===", flush=True)
    ch_exec("TRUNCATE TABLE default.otel_traces")
    http_probes = {}

    # 4a. Exact 20 MiB vs 20 MiB + 1 B (plain & gzip)
    for label, target, gz in [
        ("http_exact_20mib", 20 * 1024 * 1024, False),
        ("http_20mib_plus_1b", 20 * 1024 * 1024 + 1, False),
        ("http_20mib_plus_1b_gzip", 20 * 1024 * 1024 + 1, True),
    ]:
        lb = container_log_lines()
        body, tid = make_exact_json_body(f"probe-{label}", target)
        resp = post_otlp_json(body, use_gzip=gz, include_auth=True)
        time.sleep(6.5)
        la = container_log_lines()
        rows = ch_query_json(
            f"SELECT count() AS c, max(length(SpanAttributes['probe.payload'])) AS payload_len "
            f"FROM default.otel_traces WHERE TraceId = '{tid}'"
        )
        http_probes[label] = {
            **resp,
            "trace_id": tid,
            "stored_rows": int(rows[0]["c"]),
            "stored_payload_len": int(rows[0]["payload_len"]),
            "log_deltas": {k: la.get(k, 0) - lb.get(k, 0) for k in la},
            "new_logs": tail_new_logs(lb, la),
        }
        print(f"  {label:24s} status={resp['status']} wire={resp['wire_bytes']} stored={rows[0]['c']} len={rows[0]['payload_len']} body={resp['body'][:80]}", flush=True)

    # 4b. 18 MiB single attribute SHA-256 round-trip via ClickHouse
    payload_18m = ("ClickStack18MiB!" * ((18 * 1024 * 1024) // 16))
    sha_sent = hashlib.sha256(payload_18m.encode("utf-8")).hexdigest()
    tid_18m, sid_18m = secrets.token_hex(16), secrets.token_hex(8)
    span_18m = build_otlp_json_span("probe-18mib", tid_18m, sid_18m, [
        {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "9999"}},
        {"key": "gen_ai.input.messages", "value": {"stringValue": payload_18m}},
    ])
    resp_18m = post_otlp_json(json.dumps(span_18m, separators=(",", ":")).encode("utf-8"))
    time.sleep(7.0)
    rows_18m = ch_query_json(
        f"SELECT length(SpanAttributes['gen_ai.input.messages']) AS len_b, "
        f"lower(hex(SHA256(SpanAttributes['gen_ai.input.messages']))) AS sha256, "
        f"SpanAttributes['gen_ai.usage.input_tokens'] AS in_tok "
        f"FROM default.otel_traces WHERE TraceId = '{tid_18m}'"
    )
    http_probes["single_attr_18mib"] = {
        "http_status": resp_18m["status"],
        "sent_bytes": len(payload_18m),
        "sent_sha256": sha_sent,
        "stored": rows_18m,
        "sha256_match": bool(rows_18m and rows_18m[0]["sha256"] == sha_sent),
    }
    print(f"  single_attr_18mib        status={resp_18m['status']} stored={rows_18m} match={http_probes['single_attr_18mib']['sha256_match']}", flush=True)

    # 4c. Protocol-level duplicate span (identical traceId + spanId sent twice)
    tid_dup, sid_dup = secrets.token_hex(16), secrets.token_hex(8)
    dup_span = build_otlp_json_span("probe-dup", tid_dup, sid_dup, [
        {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "500"}},
    ])
    dup_bytes = json.dumps(dup_span, separators=(",", ":")).encode("utf-8")
    r1 = post_otlp_json(dup_bytes)
    r2 = post_otlp_json(dup_bytes)
    time.sleep(6.5)
    dup_rows = ch_query_json(
        f"SELECT TraceId, SpanId, SpanAttributes['gen_ai.usage.input_tokens'] AS in_tok "
        f"FROM default.otel_traces WHERE TraceId = '{tid_dup}'"
    )
    http_probes["protocol_duplicate_identical"] = {
        "post1_status": r1["status"], "post2_status": r2["status"],
        "stored_rows": len(dup_rows), "rows": dup_rows,
    }
    print(f"  protocol_dup_identical   stored_rows={len(dup_rows)}", flush=True)

    # 4d. Auth check: send OTLP/HTTP WITHOUT Authorization header when INGESTION_API_KEY is set (no team created)
    tid_noauth, sid_noauth = secrets.token_hex(16), secrets.token_hex(8)
    noauth_span = build_otlp_json_span("probe-noauth", tid_noauth, sid_noauth, [
        {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "42"}},
    ])
    r_noauth = post_otlp_json(json.dumps(noauth_span, separators=(",", ":")).encode("utf-8"), include_auth=False)
    time.sleep(6.5)
    noauth_rows = ch_query_json(f"SELECT count() AS c FROM default.otel_traces WHERE TraceId = '{tid_noauth}'")
    http_probes["no_auth_header_probe"] = {
        "http_status": r_noauth["status"], "body": r_noauth["body"],
        "stored_rows": int(noauth_rows[0]["c"]),
    }
    print(f"  no_auth_header_probe     status={r_noauth['status']} stored={noauth_rows[0]['c']}", flush=True)

    # 4e. ClickHouse SQL string-type pitfalls (lexical comparison & direct SUM)
    sql_pitfalls = {}
    try:
        ch_exec("SELECT sum(SpanAttributes['gen_ai.usage.input_tokens']) FROM default.otel_traces")
        sql_pitfalls["direct_sum_error"] = None
    except subprocess.CalledProcessError as e:
        sql_pitfalls["direct_sum_error"] = e.stderr.strip()
    sql_pitfalls["lexical_gt_check"] = ch_query_json(
        "SELECT ('900' > '2006') AS str_900_gt_2006, (toInt64OrZero('900') > toInt64OrZero('2006')) AS int_900_gt_2006"
    )[0]
    # Test UTF-8 Chinese attribute preservation (no truncation)
    zh_text = "中文多字节字符截断与编码边界测试😀" * 500  # ~25 KB UTF-8
    tid_zh, sid_zh = secrets.token_hex(16), secrets.token_hex(8)
    zh_span = build_otlp_json_span("probe-utf8", tid_zh, sid_zh, [
        {"key": "gen_ai.input.messages", "value": {"stringValue": zh_text}},
    ])
    r_zh = post_otlp_json(json.dumps(zh_span, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    time.sleep(6.5)
    zh_rows = ch_query_json(
        f"SELECT length(SpanAttributes['gen_ai.input.messages']) AS byte_len, "
        f"lengthUTF8(SpanAttributes['gen_ai.input.messages']) AS char_len, "
        f"lower(hex(SHA256(SpanAttributes['gen_ai.input.messages']))) AS sha256 "
        f"FROM default.otel_traces WHERE TraceId = '{tid_zh}'"
    )
    http_probes["utf8_chinese_probe"] = {
        "http_status": r_zh["status"],
        "sent_bytes": len(zh_text.encode("utf-8")),
        "sent_chars": len(zh_text),
        "sent_sha256": hashlib.sha256(zh_text.encode("utf-8")).hexdigest(),
        "stored": zh_rows,
        "exact_match": bool(zh_rows and zh_rows[0]["sha256"] == hashlib.sha256(zh_text.encode("utf-8")).hexdigest()),
    }
    print(f"  utf8_chinese_probe       match={http_probes['utf8_chinese_probe']['exact_match']}", flush=True)

    out = {
        "payload_results": payload_results,
        "batch_results": batch_results,
        "grpc_probes": grpc_probes,
        "grpc_probe_logs": grpc_probe_logs,
        "http_probes": http_probes,
        "sql_pitfalls": sql_pitfalls,
    }
    out_path = HERE / "raw_limits.json"
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved limits & probe results to {out_path}", flush=True)


if __name__ == "__main__":
    main()
