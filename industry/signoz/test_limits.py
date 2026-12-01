"""SigNoz default ingestion limits, batch accumulation, exact byte boundaries, and edge probes.

Tests PROTOCOL.md #4 (large payloads & batch accumulation over gRPC and HTTP with default config),
exact gRPC/HTTP byte limits, Collector logs & Prometheus metrics (/metrics on 127.0.0.1:8888),
ClickHouse attribute storage types/precision/truncation, protocol-level duplicates, and
signozllmpricing edge cases.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib
import json
import os
import re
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

import check
import mock_anthropic

CH_HTTP = os.environ.get("SIGNOZ_CH_HTTP", "http://127.0.0.1:45623")
OTLP_HTTP = os.environ.get("SIGNOZ_OTLP_HTTP", "http://127.0.0.1:45518/v1/traces")
OTLP_GRPC = os.environ.get("SIGNOZ_OTLP_GRPC", "http://127.0.0.1:45517")
MOCK_PORT = int(os.environ.get("SIGNOZ_LIMITS_MOCK_PORT", "45694"))

ENGLISH_UNIT = (
    "In a production observability pipeline, normal application requests carry moderate "
    "context windows, system instructions, retrieved passages, and conversation history. "
)


def make_prompt(size_kib: int, call_idx: int) -> str:
    target_bytes = size_kib * 1024
    prefix = f"[Request {call_idx:03d}] Please summarize the following technical notes:\n"
    repeats = (target_bytes // len(ENGLISH_UNIT)) + 2
    return (prefix + (ENGLISH_UNIT * repeats))[:target_bytes]


def ch_query(sql: str) -> list[dict]:
    req = urllib.request.Request(
        f"{CH_HTTP}/?default_format=JSONEachRow",
        data=sql.encode("utf-8"),
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        text = resp.read().decode("utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def scrape_collector_metrics() -> dict[str, float]:
    """Read Prometheus metrics from ind-signoz-ingester 127.0.0.1:8888/metrics via bash /dev/tcp."""
    cmd = [
        "docker", "exec", "ind-signoz-ingester", "bash", "-c",
        'exec 3<>/dev/tcp/127.0.0.1/8888; printf "GET /metrics HTTP/1.0\\r\\nHost: localhost\\r\\n\\r\\n" >&3; cat <&3',
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, check=False)
    metrics: dict[str, float] = {}
    for line in p.stdout.splitlines():
        if not line or line.startswith("#") or line.startswith("HTTP/") or ":" in line.split(" ")[0]:
            continue
        if any(line.startswith(pref) for pref in (
            "otelcol_receiver_accepted_spans",
            "otelcol_receiver_refused_spans",
            "otelcol_receiver_failed_spans",
            "rpc_server_call_duration_seconds_count",
            "http_server_request_duration_seconds_count",
        )):
            parts = line.rsplit(" ", 1)
            if len(parts) == 2:
                try:
                    metrics[parts[0].strip()] = float(parts[1].strip())
                except ValueError:
                    pass
    return metrics


def diff_metrics(before: dict[str, float], after: dict[str, float]) -> dict[str, float]:
    out = {}
    for k in sorted(set(before) | set(after)):
        d = after.get(k, 0.0) - before.get(k, 0.0)
        if abs(d) > 1e-9:
            out[k] = round(d, 4)
    return out


def get_ingester_log_lines() -> list[str]:
    p = subprocess.run(["docker", "logs", "ind-signoz-ingester"], capture_output=True, text=True, check=False)
    return (p.stdout + "\n" + p.stderr).splitlines()


def filter_error_logs(lines: list[str]) -> list[str]:
    out = []
    for l in lines:
        if not l.strip():
            continue
        if re.search(r'"level"\s*:\s*"(error|warn)"|resource_exhausted|too large|exceed|failed', l, re.I):
            # exclude unrelated opamp periodic noise if any
            if "opamp" in l.lower():
                continue
            out.append(l)
    return out


def wait_ch_project(project: str, expected: int, wait_s: float = 8.0) -> list[dict]:
    deadline = time.time() + wait_s
    sql = (
        "SELECT trace_id, span_id, name, "
        "arrayMax(arrayMap(v -> length(v), mapValues(attributes_string))) AS max_str_bytes, "
        "arraySum(arrayMap(v -> length(v), mapValues(attributes_string))) AS sum_str_bytes, "
        "attributes_number "
        "FROM signoz_traces.signoz_index_v3 "
        f"WHERE resources_string['openinference.project.name'] = '{project}'"
    )
    rows: list[dict] = []
    while time.time() < deadline:
        rows = ch_query(sql)
        if expected > 0 and len(rows) >= expected:
            time.sleep(0.5)
            return ch_query(sql)
        time.sleep(0.6)
    return ch_query(sql)


def run_payload_case(
    case_id: str, stack_name: str, protocol: str, batch: bool, mock_url: str, run_tag: str = "r1",
) -> dict:
    project = f"tc-lim-{run_tag}-{case_id.replace('/', '_')}-{stack_name}-{protocol}-{'batch' if batch else 'simple'}"
    env_backup = {k: os.environ.get(k) for k in (
        "TRACECHECK_OTLP_ENDPOINT", "TRACECHECK_OTLP_PROTOCOL",
        "TRACECHECK_ONLY", "TRACECHECK_PROJECT", "TRACECHECK_BATCH",
    )}
    logs_before = len(get_ingester_log_lines())
    m_before = scrape_collector_metrics()
    t0 = time.monotonic()
    try:
        os.environ["TRACECHECK_OTLP_ENDPOINT"] = OTLP_GRPC if protocol == "grpc" else OTLP_HTTP
        if protocol == "grpc":
            os.environ["TRACECHECK_OTLP_PROTOCOL"] = "grpc"
        else:
            os.environ.pop("TRACECHECK_OTLP_PROTOCOL", None)
        os.environ["TRACECHECK_ONLY"] = case_id
        os.environ["TRACECHECK_PROJECT"] = project
        if batch:
            os.environ["TRACECHECK_BATCH"] = "1"
        else:
            os.environ.pop("TRACECHECK_BATCH", None)

        extra_pkgs = ["opentelemetry-exporter-otlp-proto-grpc" if protocol == "grpc"
                      else "opentelemetry-exporter-otlp-proto-http"]
        base_stack = check.STACKS[stack_name]
        payload_stack = (base_stack[0], base_stack[1], "payload")
        stderr_list: list[str] = []
        results = check.run(stack_name, mock_url, extra_pkgs=extra_pkgs, stack=payload_stack, stderr=stderr_list)
        elapsed_s = round(time.monotonic() - t0, 3)
        rec = [r for r in results if r["case"] == case_id][0]
        sent_spans = rec["spans"]
        rows = wait_ch_project(project, len(sent_spans), wait_s=8.5)
        logs_after = get_ingester_log_lines()[logs_before:]
        m_after = scrape_collector_metrics()
        sent_max_attr = max((s["max_attr"][0] for s in sent_spans), default=0)
        ch_max_attr = max((int(r["max_str_bytes"]) for r in rows), default=0)
        return {
            "kind": "single_payload",
            "case": case_id,
            "stack": stack_name,
            "protocol": protocol,
            "processor": "batch" if batch else "simple",
            "project": project,
            "sent_spans": len(sent_spans),
            "stored_spans": len(rows),
            "sent_max_attr_bytes": sent_max_attr,
            "stored_max_attr_bytes": ch_max_attr,
            "elapsed_s": elapsed_s,
            "client_stderr": stderr_list[0].strip() if stderr_list else "",
            "collector_new_log_lines": len(logs_after),
            "collector_error_logs": filter_error_logs(logs_after),
            "metrics_delta": diff_metrics(m_before, m_after),
        }
    finally:
        for k, v in env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def batch_worker(args: argparse.Namespace) -> None:
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    in_mem = InMemorySpanExporter()
    resource = Resource.create({
        "service.name": f"tc-batch-{args.stack}",
        "openinference.project.name": args.project,
    })
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(SimpleSpanProcessor(in_mem))

    if args.protocol == "grpc":
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import Compression, OTLPSpanExporter
        comp = Compression.Gzip if args.gzip else Compression.NoCompression
        otlp_exp = OTLPSpanExporter(endpoint=args.endpoint, insecure=True, compression=comp)
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import Compression, OTLPSpanExporter
        comp = Compression.Gzip if args.gzip else Compression.NoCompression
        otlp_exp = OTLPSpanExporter(endpoint=args.endpoint, compression=comp)

    bsp = BatchSpanProcessor(otlp_exp)
    provider.add_span_processor(bsp)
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
    calls_s = round(time.monotonic() - t0, 3)
    t1 = time.monotonic()
    provider.shutdown()
    shutdown_s = round(time.monotonic() - t1, 3)

    spans = in_mem.get_finished_spans()
    total_attr_bytes = sum(
        sum(len(str(v).encode("utf-8")) for v in (s.attributes or {}).values())
        for s in spans
    )
    print(json.dumps({
        "sent_spans": len(spans),
        "total_attr_bytes": total_attr_bytes,
        "calls_s": calls_s,
        "shutdown_s": shutdown_s,
    }))


def run_batch_case(
    scenario_id: str, stack_name: str, size_kib: int, calls: int,
    protocol: str, use_gzip: bool, mock_url: str, run_tag: str = "r1",
) -> dict:
    project = f"tc-batch-{run_tag}-{scenario_id}"
    logs_before = len(get_ingester_log_lines())
    m_before = scrape_collector_metrics()

    pkg_inst = ("openinference-instrumentation-anthropic" if stack_name == "openinference"
                else "opentelemetry-instrumentation-anthropic")
    pkg_exp = ("opentelemetry-exporter-otlp-proto-grpc" if protocol == "grpc"
               else "opentelemetry-exporter-otlp-proto-http")
    cmd = [
        "uv", "run", "-q", "--no-project",
        "--with", "anthropic", "--with", "opentelemetry-sdk",
        "--with", pkg_inst, "--with", pkg_exp,
        "python", str(Path(__file__).resolve()),
        "--batch-worker",
        "--stack", stack_name,
        "--size-kib", str(size_kib),
        "--calls", str(calls),
        "--protocol", protocol,
        "--project", project,
        "--mock-url", mock_url,
        "--endpoint", OTLP_GRPC if protocol == "grpc" else OTLP_HTTP,
    ]
    if use_gzip:
        cmd.append("--gzip")

    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    worker_out = json.loads(proc.stdout.strip().splitlines()[-1])
    rows = wait_ch_project(project, worker_out["sent_spans"], wait_s=8.5)
    logs_after = get_ingester_log_lines()[logs_before:]
    m_after = scrape_collector_metrics()
    return {
        "kind": "batch_accumulation",
        "scenario_id": scenario_id,
        "stack": stack_name,
        "size_kib": size_kib,
        "calls": calls,
        "protocol": protocol,
        "gzip": use_gzip,
        "project": project,
        "sent_spans": worker_out["sent_spans"],
        "stored_spans": len(rows),
        "total_attr_bytes": worker_out["total_attr_bytes"],
        "calls_s": worker_out["calls_s"],
        "shutdown_s": worker_out["shutdown_s"],
        "client_stderr": proc.stderr.strip(),
        "collector_new_log_lines": len(logs_after),
        "collector_error_logs": filter_error_logs(logs_after),
        "metrics_delta": diff_metrics(m_before, m_after),
    }


def probe_worker(run_tag: str = "r1") -> None:
    """Runs inside a uv env with opentelemetry-proto + grpcio to test exact byte boundaries & edge probes."""
    import grpc
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2, trace_service_pb2_grpc
    from opentelemetry.proto.common.v1 import common_pb2
    from opentelemetry.proto.resource.v1 import resource_pb2
    from opentelemetry.proto.trace.v1 import trace_pb2

    def p(name: str) -> str:
        return f"tc-probe-{run_tag}-{name}"

    def make_req(project: str, trace_id_hex: str, span_id_hex: str, attrs: list[common_pb2.KeyValue], name: str = "probe"):
        now_ns = int(time.time() * 1e9)
        sp = trace_pb2.Span(
            trace_id=bytes.fromhex(trace_id_hex),
            span_id=bytes.fromhex(span_id_hex),
            name=name,
            kind=trace_pb2.Span.SPAN_KIND_CLIENT,
            start_time_unix_nano=now_ns - 1_000_000,
            end_time_unix_nano=now_ns,
            attributes=attrs,
        )
        rs = trace_pb2.ResourceSpans(
            resource=resource_pb2.Resource(attributes=[
                common_pb2.KeyValue(key="service.name", value=common_pb2.AnyValue(string_value="tc-probe")),
                common_pb2.KeyValue(key="openinference.project.name", value=common_pb2.AnyValue(string_value=project)),
            ]),
            scope_spans=[trace_pb2.ScopeSpans(spans=[sp])],
        )
        return trace_service_pb2.ExportTraceServiceRequest(resource_spans=[rs])

    def build_exact_size_req(project: str, trace_id_hex: str, span_id_hex: str, target_bytes: int):
        # Measure overhead with 1000-byte placeholder and adjust exact payload length
        # Protobuf varint length prefix for payload changes around 16384 / 2097152, so converge iteratively
        n = target_bytes - 300
        for _ in range(10):
            req = make_req(project, trace_id_hex, span_id_hex, [
                common_pb2.KeyValue(key="probe.payload", value=common_pb2.AnyValue(string_value="A" * n)),
            ])
            raw = req.SerializeToString()
            diff = target_bytes - len(raw)
            if diff == 0:
                return req, raw
            n += diff
        raise RuntimeError(f"Failed to converge to {target_bytes}, got {len(raw)}")

    results: dict = {}

    # 1. Exact gRPC 4 MiB boundary (4,194,304 vs 4,194,305 no-gzip & gzip)
    ch_grpc = grpc.insecure_channel(
        OTLP_GRPC.replace("http://", "").replace("https://", ""),
        options=[("grpc.max_send_message_length", 32 * 1024 * 1024)],
    )
    stub = trace_service_pb2_grpc.TraceServiceStub(ch_grpc)
    for label, sz, use_gz in [
        ("grpc_4mib_exact", 4 * 1024 * 1024, False),
        ("grpc_4mib_plus1", 4 * 1024 * 1024 + 1, False),
        ("grpc_4mib_plus1_gzip", 4 * 1024 * 1024 + 1, True),
    ]:
        proj = p(label)
        tid = hashlib.md5(proj.encode()).hexdigest()
        sid = tid[:16]
        req, raw = build_exact_size_req(proj, tid, sid, sz)
        comp = grpc.Compression.Gzip if use_gz else grpc.Compression.NoCompression
        try:
            stub.Export(req, compression=comp, timeout=15)
            results[label] = {"wire_uncompressed_bytes": len(raw), "ok": True, "error": None, "project": proj}
        except grpc.RpcError as e:
            results[label] = {
                "wire_uncompressed_bytes": len(raw),
                "ok": False,
                "code": str(e.code()),
                "details": e.details(),
                "project": proj,
            }

    # 2. Exact HTTP 20 MiB boundary (20,971,520 vs 20,971,521 no-gzip & gzip)
    for label, sz, use_gz in [
        ("http_20mib_exact", 20 * 1024 * 1024, False),
        ("http_20mib_plus1", 20 * 1024 * 1024 + 1, False),
        ("http_20mib_plus1_gzip", 20 * 1024 * 1024 + 1, True),
    ]:
        proj = p(label)
        tid = hashlib.md5(proj.encode()).hexdigest()
        sid = tid[:16]
        _, raw = build_exact_size_req(proj, tid, sid, sz)
        body = gzip.compress(raw) if use_gz else raw
        headers = {"Content-Type": "application/x-protobuf"}
        if use_gz:
            headers["Content-Encoding"] = "gzip"
        http_req = urllib.request.Request(OTLP_HTTP, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(http_req, timeout=30) as resp:
                results[label] = {
                    "uncompressed_bytes": len(raw),
                    "wire_bytes": len(body),
                    "status": resp.status,
                    "body": resp.read().decode("utf-8", errors="replace"),
                    "project": proj,
                }
        except urllib.error.HTTPError as e:
            results[label] = {
                "uncompressed_bytes": len(raw),
                "wire_bytes": len(body),
                "status": e.code,
                "body": e.read().decode("utf-8", errors="replace"),
                "project": proj,
            }

    # 3. Single 18 MiB attribute SHA-256 integrity + UTF-8 Chinese/Emoji + Type/Precision + Protocol Duplicate + Pricing Edges
    def post_pb(req) -> tuple[int, str]:
        raw = req.SerializeToString()
        r = urllib.request.Request(OTLP_HTTP, data=raw, headers={"Content-Type": "application/x-protobuf"}, method="POST")
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")

    # 3a. 18 MiB single attribute
    big_text = ("SigNoz18MiBTest_" * (18 * 1024 * 1024 // 16))[:18 * 1024 * 1024]
    big_sha = hashlib.sha256(big_text.encode("utf-8")).hexdigest()
    proj_18m = p("attr-18m")
    tid_18m = hashlib.md5(proj_18m.encode()).hexdigest()
    st, bd = post_pb(make_req(proj_18m, tid_18m, tid_18m[:16], [
        common_pb2.KeyValue(key="gen_ai.request.model", value=common_pb2.AnyValue(string_value="claude-sonnet-4-5")),
        common_pb2.KeyValue(key="gen_ai.usage.input_tokens", value=common_pb2.AnyValue(int_value=9999)),
        common_pb2.KeyValue(key="gen_ai.input.messages", value=common_pb2.AnyValue(string_value=big_text)),
    ]))
    results["attr_18m"] = {"status": st, "body": bd, "sent_bytes": len(big_text), "sent_sha256": big_sha, "project": proj_18m}

    # 3b. UTF-8 Chinese + Emoji (25,500 B / 8,500 chars)
    utf8_text = ("你好世界测试😀" * 1500)[:8500]
    utf8_bytes = utf8_text.encode("utf-8")
    utf8_sha = hashlib.sha256(utf8_bytes).hexdigest()
    proj_utf8 = p("utf8")
    tid_utf8 = hashlib.md5(proj_utf8.encode()).hexdigest()
    st, bd = post_pb(make_req(proj_utf8, tid_utf8, tid_utf8[:16], [
        common_pb2.KeyValue(key="probe.utf8", value=common_pb2.AnyValue(string_value=utf8_text)),
    ]))
    results["utf8"] = {
        "status": st, "sent_chars": len(utf8_text), "sent_bytes": len(utf8_bytes),
        "sent_sha256": utf8_sha, "project": proj_utf8,
    }

    # 3c. Attribute data types & Float64 precision (> 2^53)
    proj_types = p("types")
    tid_types = hashlib.md5(proj_types.encode()).hexdigest()
    st, bd = post_pb(make_req(proj_types, tid_types, tid_types[:16], [
        common_pb2.KeyValue(key="probe.int_normal", value=common_pb2.AnyValue(int_value=1937)),
        common_pb2.KeyValue(key="probe.int_over_2p53", value=common_pb2.AnyValue(int_value=9007199254740993)),
        common_pb2.KeyValue(key="probe.double", value=common_pb2.AnyValue(double_value=0.008901)),
        common_pb2.KeyValue(key="probe.bool", value=common_pb2.AnyValue(bool_value=True)),
        common_pb2.KeyValue(key="probe.array", value=common_pb2.AnyValue(array_value=common_pb2.ArrayValue(values=[
            common_pb2.AnyValue(string_value="end_turn"),
            common_pb2.AnyValue(string_value="stop"),
        ]))),
        common_pb2.KeyValue(key="probe.kvlist", value=common_pb2.AnyValue(kvlist_value=common_pb2.KeyValueList(values=[
            common_pb2.AnyValue(int_value=1900) if False else common_pb2.KeyValue(key="ephemeral_1h", value=common_pb2.AnyValue(int_value=1900)),
            common_pb2.KeyValue(key="ephemeral_5m", value=common_pb2.AnyValue(int_value=0)),
        ]))),
    ]))
    results["types"] = {"status": st, "project": proj_types}

    # 3d. Protocol-level duplicate (same trace_id + span_id sent twice)
    proj_dup = p("proto-dup")
    tid_dup = hashlib.md5(proj_dup.encode()).hexdigest()
    dup_req = make_req(proj_dup, tid_dup, tid_dup[:16], [
        common_pb2.KeyValue(key="gen_ai.request.model", value=common_pb2.AnyValue(string_value="gpt-5")),
        common_pb2.KeyValue(key="gen_ai.usage.input_tokens", value=common_pb2.AnyValue(int_value=1000)),
        common_pb2.KeyValue(key="gen_ai.usage.output_tokens", value=common_pb2.AnyValue(int_value=100)),
    ])
    st1, _ = post_pb(dup_req)
    st2, _ = post_pb(dup_req)
    results["proto_dup"] = {"status1": st1, "status2": st2, "project": proj_dup}

    # 3e. signozllmpricing edge probes (with Phase 2 rules active!)
    pricing_edges = [
        ("edge_excl_cached_le_in", [
            common_pb2.KeyValue(key="gen_ai.request.model", value=common_pb2.AnyValue(string_value="claude-sonnet-4-5")),
            common_pb2.KeyValue(key="gen_ai.usage.input_tokens", value=common_pb2.AnyValue(int_value=2000)),
            common_pb2.KeyValue(key="gen_ai.usage.cache_read.input_tokens", value=common_pb2.AnyValue(int_value=100)),
            common_pb2.KeyValue(key="gen_ai.usage.output_tokens", value=common_pb2.AnyValue(int_value=100)),
        ]),
        ("edge_openlit_excl_cached_gt_in", [
            common_pb2.KeyValue(key="gen_ai.request.model", value=common_pb2.AnyValue(string_value="claude-sonnet-4-5")),
            common_pb2.KeyValue(key="gen_ai.usage.input_tokens", value=common_pb2.AnyValue(int_value=41)),
            common_pb2.KeyValue(key="gen_ai.usage.cache_read.input_tokens", value=common_pb2.AnyValue(int_value=1900)),
            common_pb2.KeyValue(key="gen_ai.usage.cache_creation.input_tokens", value=common_pb2.AnyValue(int_value=13)),
            common_pb2.KeyValue(key="gen_ai.usage.output_tokens", value=common_pb2.AnyValue(int_value=123)),
        ]),
        ("edge_string_tokens", [
            common_pb2.KeyValue(key="gen_ai.request.model", value=common_pb2.AnyValue(string_value="gpt-5")),
            common_pb2.KeyValue(key="gen_ai.usage.input_tokens", value=common_pb2.AnyValue(string_value="2000")),
            common_pb2.KeyValue(key="gen_ai.usage.output_tokens", value=common_pb2.AnyValue(string_value="300")),
        ]),
        ("edge_spoofed_cost", [
            common_pb2.KeyValue(key="gen_ai.request.model", value=common_pb2.AnyValue(string_value="gpt-5")),
            common_pb2.KeyValue(key="gen_ai.usage.input_tokens", value=common_pb2.AnyValue(int_value=1000)),
            common_pb2.KeyValue(key="gen_ai.usage.output_tokens", value=common_pb2.AnyValue(int_value=100)),
            common_pb2.KeyValue(key="signoz.gen_ai.usage.tokens.cost", value=common_pb2.AnyValue(double_value=999.99)),
        ]),
        ("edge_model_snapshot", [
            common_pb2.KeyValue(key="gen_ai.request.model", value=common_pb2.AnyValue(string_value="claude-sonnet-4-5-20250929")),
            common_pb2.KeyValue(key="gen_ai.usage.input_tokens", value=common_pb2.AnyValue(int_value=1000)),
            common_pb2.KeyValue(key="gen_ai.usage.output_tokens", value=common_pb2.AnyValue(int_value=100)),
        ]),
    ]
    for label, attrs in pricing_edges:
        proj = p(label)
        tid = hashlib.md5(proj.encode()).hexdigest()
        st, _ = post_pb(make_req(proj, tid, tid[:16], attrs))
        results[label] = {"status": st, "project": proj}

    print(json.dumps(results))


def run_probes(run_tag: str = "r2") -> dict:
    logs_before = len(get_ingester_log_lines())
    m_before = scrape_collector_metrics()
    cmd = [
        "uv", "run", "-q", "--no-project",
        "--with", "opentelemetry-proto", "--with", "grpcio",
        "python", str(Path(__file__).resolve()),
        "--probe-worker",
        "--probe-run-tag", run_tag,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    res = json.loads(proc.stdout.strip().splitlines()[-1])
    # Wait for batch processor flush (5s) + CH write
    time.sleep(7.5)
    logs_after = get_ingester_log_lines()[logs_before:]
    m_after = scrape_collector_metrics()

    # Verify stored rows in ClickHouse for each probe
    for label, info in res.items():
        proj = info["project"]
        if label == "attr_18m":
            rows = ch_query(
                "SELECT count() AS cnt, "
                "max(length(attributes_string['gen_ai.input.messages'])) AS stored_len, "
                "any(lower(hex(SHA256(attributes_string['gen_ai.input.messages'])))) AS stored_sha256, "
                "any(attributes_number['gen_ai.usage.input_tokens']) AS in_tok "
                "FROM signoz_traces.signoz_index_v3 "
                f"WHERE resources_string['openinference.project.name'] = '{proj}'"
            )
            info["ch"] = rows[0] if rows else {}
        elif label == "utf8":
            rows = ch_query(
                "SELECT count() AS cnt, "
                "max(length(attributes_string['probe.utf8'])) AS stored_bytes, "
                "max(lengthUTF8(attributes_string['probe.utf8'])) AS stored_chars, "
                "any(lower(hex(SHA256(attributes_string['probe.utf8'])))) AS stored_sha256 "
                "FROM signoz_traces.signoz_index_v3 "
                f"WHERE resources_string['openinference.project.name'] = '{proj}'"
            )
            info["ch"] = rows[0] if rows else {}
        elif label == "types":
            rows = ch_query(
                "SELECT attributes_number, attributes_string, attributes_bool, toString(attributes) AS attr_json "
                "FROM signoz_traces.signoz_index_v3 "
                f"WHERE resources_string['openinference.project.name'] = '{proj}'"
            )
            info["ch"] = rows[0] if rows else {}
        elif label.startswith("http_20mib_exact"):
            rows = ch_query(
                "SELECT count() AS cnt, max(length(attributes_string['probe.payload'])) AS stored_len "
                "FROM signoz_traces.signoz_index_v3 "
                f"WHERE resources_string['openinference.project.name'] = '{proj}'"
            )
            info["ch"] = rows[0] if rows else {}
        else:
            rows = ch_query(
                "SELECT span_id, attributes_number, attributes_string "
                "FROM signoz_traces.signoz_index_v3 "
                f"WHERE resources_string['openinference.project.name'] = '{proj}'"
            )
            info["ch_row_count"] = len(rows)
            if rows and label.startswith("edge_"):
                info["ch_num"] = rows[0].get("attributes_number")
                info["ch_str"] = rows[0].get("attributes_string")

    return {
        "probes": res,
        "collector_new_log_lines": len(logs_after),
        "collector_error_logs": filter_error_logs(logs_after),
        "metrics_delta": diff_metrics(m_before, m_after),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch-worker", action="store_true")
    parser.add_argument("--probe-worker", action="store_true")
    parser.add_argument("--probe-run-tag", type=str, default="r2")
    parser.add_argument("--part-c-only", action="store_true")
    parser.add_argument("--stack", type=str)
    parser.add_argument("--size-kib", type=int)
    parser.add_argument("--calls", type=int)
    parser.add_argument("--protocol", type=str)
    parser.add_argument("--project", type=str)
    parser.add_argument("--mock-url", type=str)
    parser.add_argument("--endpoint", type=str)
    parser.add_argument("--gzip", action="store_true")
    args = parser.parse_args()

    if args.batch_worker:
        batch_worker(args)
        return
    if args.probe_worker:
        probe_worker(args.probe_run_tag)
        return

    if args.part_c_only:
        print("=== Part C only ===", flush=True)
        part_c = run_probes(args.probe_run_tag)
        for k, v in part_c["probes"].items():
            print(f"[C] {k}: {json.dumps(v, ensure_ascii=False)}", flush=True)
        print(f"[C] collector_error_logs={len(part_c['collector_error_logs'])}, metrics_delta={part_c['metrics_delta']}", flush=True)
        out_path = HERE / "raw_probes.json"
        out_path.write_text(json.dumps(part_c, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Saved {out_path}", flush=True)
        return

    srv = mock_anthropic.serve(MOCK_PORT)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    mock_url = f"http://127.0.0.1:{MOCK_PORT}"

    print("=== Part A: Single-span large payloads ===", flush=True)
    payload_cases = [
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
    part_a = []
    for case_id, stack, proto, batch in payload_cases:
        rec = run_payload_case(case_id, stack, proto, batch, mock_url, run_tag=args.probe_run_tag)
        part_a.append(rec)
        err_line = rec["client_stderr"].splitlines()[-1][:110] if rec["client_stderr"] else "none"
        print(
            f"[A] {case_id:16s} {stack:13s} {proto:4s} {rec['processor']:6s} | "
            f"stored={rec['stored_spans']}/{rec['sent_spans']} maxB={rec['stored_max_attr_bytes']}/{rec['sent_max_attr_bytes']} "
            f"t={rec['elapsed_s']}s col_err={len(rec['collector_error_logs'])} | err={err_line}",
            flush=True,
        )

    print("\n=== Part B: Batch accumulation (default BatchSpanProcessor) ===", flush=True)
    batch_cases = [
        ("oi-10x250k-grpc", "openinference", 250, 10, "grpc", False),
        ("oi-10x250k-grpc-gzip", "openinference", 250, 10, "grpc", True),
        ("oi-10x250k-http", "openinference", 250, 10, "http", False),
        ("ollm-10x250k-grpc", "openllmetry", 250, 10, "grpc", False),
        ("ollm-20x250k-grpc", "openllmetry", 250, 20, "grpc", False),
        ("oi-45x250k-http", "openinference", 250, 45, "http", False),
        ("oi-45x250k-http-gzip", "openinference", 250, 45, "http", True),
    ]
    part_b = []
    for sid, stack, skib, ncalls, proto, gz in batch_cases:
        rec = run_batch_case(sid, stack, skib, ncalls, proto, gz, mock_url, run_tag=args.probe_run_tag)
        part_b.append(rec)
        err_line = rec["client_stderr"].splitlines()[-1][:110] if rec["client_stderr"] else "none"
        print(
            f"[B] {sid:22s} | stored={rec['stored_spans']}/{rec['sent_spans']} "
            f"attrB={rec['total_attr_bytes']:,} shut={rec['shutdown_s']}s "
            f"col_err={len(rec['collector_error_logs'])} | err={err_line}",
            flush=True,
        )

    print("\n=== Part C: Exact byte boundaries, data types, duplicates & pricing edge probes ===", flush=True)
    part_c = run_probes(args.probe_run_tag)
    for k, v in part_c["probes"].items():
        print(f"[C] {k}: {json.dumps(v, ensure_ascii=False)[:220]}", flush=True)
    print(f"[C] collector_error_logs={len(part_c['collector_error_logs'])}, metrics_delta={part_c['metrics_delta']}", flush=True)

    out_path = HERE / "raw_limits.json"
    out_path.write_text(json.dumps({
        "part_a_single_payloads": part_a,
        "part_b_batch_accumulation": part_b,
        "part_c_probes": part_c,
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved {out_path}", flush=True)


if __name__ == "__main__":
    main()
