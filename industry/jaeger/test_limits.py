"""Jaeger v2.23.0 — OTLP gRPC/HTTP 默认接收上限、批量累积丢包、大属性截断与查询读回测试。

严格遵守 industry/PROTOCOL.md：
- 只使用宿主机独占端口范围 41200-41299
- 容器名全部以 ind-jaeger- 开头，结束后用 docker rm -f -v 清理
- 不修改仓库中任何已有文件
- 原始结果输出至 industry/jaeger/limits_raw.json
"""

from __future__ import annotations

import argparse
import datetime
import gzip
import hashlib
import importlib
import importlib.metadata
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))

IMAGE = "jaegertracing/jaeger:2.23.0"
CONTAINER_NAME = "ind-jaeger-limits"

HOST_OTLP_GRPC = 41217
HOST_OTLP_HTTP = 41218
HOST_QUERY_HTTP = 41286
HOST_QUERY_GRPC = 41285
MOCK_ANTHROPIC_PORT = 41254

OTLP_HTTP_URL = f"http://127.0.0.1:{HOST_OTLP_HTTP}/v1/traces"
OTLP_GRPC_URL = f"http://127.0.0.1:{HOST_OTLP_GRPC}"
QUERY_HTTP_BASE = f"http://127.0.0.1:{HOST_QUERY_HTTP}"

BATCH_STACKS = {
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

ENGLISH_UNIT = (
    "In a production observability pipeline, normal application requests carry moderate "
    "context windows, system instructions, retrieved passages, and conversation history. "
)


def make_prompt(size_kib: int, call_idx: int) -> str:
    target_bytes = size_kib * 1024
    prefix = f"[Request {call_idx:03d}] Please summarize the following technical notes:\n"
    repeats = (target_bytes // len(ENGLISH_UNIT)) + 2
    return (prefix + ENGLISH_UNIT * repeats)[:target_bytes]


def wait_port(host: str, port: int, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            if s.connect_ex((host, port)) == 0:
                return
        time.sleep(0.2)
    raise TimeoutError(f"Port {host}:{port} not ready in {timeout}s")


def remove_container(name: str = CONTAINER_NAME) -> None:
    subprocess.run(
        ["docker", "rm", "-f", "-v", name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def start_jaeger(name: str = CONTAINER_NAME) -> str:
    """重启干净的默认配置 Jaeger v2 容器，返回启动完成后的初始日志行数基线。"""
    remove_container(name)
    subprocess.run(
        [
            "docker", "run", "-d",
            "--name", name,
            "-p", f"127.0.0.1:{HOST_OTLP_GRPC}:4317",
            "-p", f"127.0.0.1:{HOST_OTLP_HTTP}:4318",
            "-p", f"127.0.0.1:{HOST_QUERY_HTTP}:16686",
            "-p", f"127.0.0.1:{HOST_QUERY_GRPC}:16685",
            IMAGE,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    wait_port("127.0.0.1", HOST_OTLP_GRPC)
    wait_port("127.0.0.1", HOST_OTLP_HTTP)
    wait_port("127.0.0.1", HOST_QUERY_HTTP)
    time.sleep(1.0)
    return get_logs(name)


def get_logs(name: str = CONTAINER_NAME) -> str:
    p = subprocess.run(["docker", "logs", name], capture_output=True, text=True, check=False)
    return (p.stdout or "") + (p.stderr or "")


def new_log_lines(before: str, after: str) -> list[str]:
    if after.startswith(before):
        delta = after[len(before):]
    else:
        delta = after
    return [line for line in delta.splitlines() if line.strip()]


def parse_otlp_value(val: dict):
    if not isinstance(val, dict):
        return None
    if "intValue" in val:
        return int(val["intValue"])
    if "doubleValue" in val:
        return float(val["doubleValue"])
    if "stringValue" in val:
        return val["stringValue"]
    if "boolValue" in val:
        return bool(val["boolValue"])
    return val


def parse_v3_spans(data: dict) -> list[dict]:
    spans = []
    for rs in (data.get("result") or {}).get("resourceSpans") or []:
        for ss in rs.get("scopeSpans") or []:
            scope = (ss.get("scope") or {}).get("name", "")
            for sp in ss.get("spans") or []:
                attrs = {
                    kv["key"]: parse_otlp_value(kv.get("value", {}))
                    for kv in (sp.get("attributes") or [])
                }
                spans.append({
                    "trace_id": sp.get("traceId", "").lower(),
                    "span_id": sp.get("spanId", "").lower(),
                    "name": sp.get("name", ""),
                    "scope": scope,
                    "attributes": attrs,
                })
    return spans


def query_v3_trace(trace_id: str) -> tuple[list[dict], str | None]:
    url = f"{QUERY_HTTP_BASE}/api/v3/traces/{trace_id}"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            body = r.read().decode("utf-8")
        return parse_v3_spans(json.loads(body)), None
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")[:300]
        return [], f"HTTP {e.code}: {err_body}"
    except Exception as e:
        return [], f"{type(e).__name__}: {e}"


def query_v2_trace(trace_id: str) -> tuple[dict | None, str | None]:
    url = f"{QUERY_HTTP_BASE}/api/traces/{trace_id}"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.loads(r.read().decode("utf-8")), None
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")[:300]
        return None, f"HTTP {e.code}: {err_body}"
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def query_v3_service_spans(service_name: str) -> list[dict]:
    now = datetime.datetime.now(datetime.timezone.utc)
    t0 = (now - datetime.timedelta(minutes=30)).isoformat().replace("+00:00", "Z")
    t1 = (now + datetime.timedelta(minutes=30)).isoformat().replace("+00:00", "Z")
    qs = urllib.parse.urlencode({
        "query.service_name": service_name,
        "query.start_time_min": t0,
        "query.start_time_max": t1,
        "query.search_depth": "1000",
    })
    url = f"{QUERY_HTTP_BASE}/api/v3/traces?{qs}"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return parse_v3_spans(json.loads(r.read().decode("utf-8")))
    except Exception:
        return []


# ======================== Worker 子进程入口 ========================


def run_batch_worker(args: argparse.Namespace) -> None:
    """运行批量中等大小 prompt 测试（参照 followup_nicolas/batch_test.py）。"""
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    if args.protocol == "grpc":
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

        otlp_exporter = OTLPSpanExporter(endpoint=args.endpoint, insecure=True)
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        otlp_exporter = OTLPSpanExporter(endpoint=args.endpoint)

    stack_cfg = BATCH_STACKS[args.stack]
    in_mem = InMemorySpanExporter()
    svc_name = args.service_name
    provider = TracerProvider(resource=Resource.create({"service.name": svc_name}))
    provider.add_span_processor(SimpleSpanProcessor(in_mem))
    provider.add_span_processor(BatchSpanProcessor(otlp_exporter))
    trace.set_tracer_provider(provider)

    mod = importlib.import_module(stack_cfg["module"])
    getattr(mod, stack_cfg["cls"])().instrument(tracer_provider=provider)

    import anthropic

    client = anthropic.Anthropic(api_key="test-key", base_url=args.mock_url)
    headers = {"x-tracecheck-scenario": "cache_read"}

    t0 = time.monotonic()
    for i in range(args.calls):
        client.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=200,
            system="You are a helpful assistant.",
            messages=[{"role": "user", "content": make_prompt(args.size_kib, i + 1)}],
            extra_headers=headers,
        )
    calls_s = time.monotonic() - t0
    t1 = time.monotonic()
    provider.shutdown()
    shutdown_s = time.monotonic() - t1

    spans_out = []
    for s in in_mem.get_finished_spans():
        attrs = dict(s.attributes or {})
        spans_out.append({
            "id": format(s.context.span_id, "016x"),
            "trace": format(s.context.trace_id, "032x"),
            "name": s.name,
            "scope": s.instrumentation_scope.name if s.instrumentation_scope else "",
            "attr_bytes": sum(len(str(v).encode("utf-8")) for v in attrs.values()),
            "max_attr": max(
                ((len(str(v).encode("utf-8")), k) for k, v in attrs.items()),
                default=(0, None),
            ),
        })
    print(json.dumps({
        "service_name": svc_name,
        "calls_elapsed_s": round(calls_s, 3),
        "shutdown_elapsed_s": round(shutdown_s, 3),
        "spans": spans_out,
    }))


def run_grpc_boundary_worker(args: argparse.Namespace) -> None:
    """精确探测 Jaeger OTLP/gRPC 默认接收消息字节上限（4 MiB = 4,194,304 字节）以及 gzip 压缩行为。"""
    import grpc
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2, trace_service_pb2_grpc
    from opentelemetry.proto.common.v1 import common_pb2
    from opentelemetry.proto.resource.v1 import resource_pb2
    from opentelemetry.proto.trace.v1 import trace_pb2

    def build_request(payload_len: int, tid_byte: int) -> trace_service_pb2.ExportTraceServiceRequest:
        now = int(time.time() * 1e9)
        req = trace_service_pb2.ExportTraceServiceRequest(
            resource_spans=[
                trace_pb2.ResourceSpans(
                    resource=resource_pb2.Resource(
                        attributes=[
                            common_pb2.KeyValue(
                                key="service.name",
                                value=common_pb2.AnyValue(string_value="grpc-boundary-probe"),
                            )
                        ]
                    ),
                    scope_spans=[
                        trace_pb2.ScopeSpans(
                            spans=[
                                trace_pb2.Span(
                                    trace_id=bytes([tid_byte] * 16),
                                    span_id=bytes([tid_byte] * 8),
                                    name="boundary-span",
                                    start_time_unix_nano=now - 1000,
                                    end_time_unix_nano=now,
                                    attributes=[
                                        common_pb2.KeyValue(
                                            key="gen_ai.input.messages",
                                            value=common_pb2.AnyValue(string_value="A" * payload_len),
                                        )
                                    ],
                                )
                            ]
                        )
                    ],
                )
            ]
        )
        return req

    # 通过微调 payload_len 让序列化后的 protobuf 消息恰好等于目标字节数
    def make_exact_size(target_bytes: int, tid_byte: int):
        # 粗估开销
        probe = build_request(10000, tid_byte)
        overhead = len(probe.SerializeToString()) - 10000
        # 迭代微调（考虑 protobuf varint 长度前缀可能增减 1 字节）
        length = target_bytes - overhead
        for _ in range(10):
            req = build_request(length, tid_byte)
            actual = len(req.SerializeToString())
            if actual == target_bytes:
                return req, actual
            length += (target_bytes - actual)
        req = build_request(length, tid_byte)
        return req, len(req.SerializeToString())

    # 客户端设足够大的 max_send_message_length，确保测到的是服务端（Jaeger）的上限
    opts = [
        ("grpc.max_send_message_length", 64 * 1024 * 1024),
        ("grpc.max_receive_message_length", 64 * 1024 * 1024),
    ]
    channel = grpc.insecure_channel(f"127.0.0.1:{HOST_OTLP_GRPC}", options=opts)
    stub = trace_service_pb2_grpc.TraceServiceStub(channel)

    limit = 4 * 1024 * 1024  # 4,194,304
    tests = [
        ("exact_4mib", limit, grpc.Compression.NoCompression, 0x11),
        ("4mib_plus_1", limit + 1, grpc.Compression.NoCompression, 0x12),
        ("4mib_plus_1_gzip", limit + 1, grpc.Compression.Gzip, 0x13),
        ("5mib_gzip", 5 * 1024 * 1024, grpc.Compression.Gzip, 0x14),
    ]
    out = []
    for label, target, comp, tid_b in tests:
        req, actual_bytes = make_exact_size(target, tid_b)
        try:
            stub.Export(req, compression=comp, timeout=15)
            out.append({
                "label": label,
                "serialized_bytes": actual_bytes,
                "compression": str(comp),
                "ok": True,
                "error_code": None,
                "error_details": None,
            })
        except grpc.RpcError as e:
            out.append({
                "label": label,
                "serialized_bytes": actual_bytes,
                "compression": str(comp),
                "ok": False,
                "error_code": str(e.code()),
                "error_details": e.details(),
            })
    channel.close()
    print(json.dumps(out, ensure_ascii=False))


# ======================== 主流程测试函数 ========================


def run_single_payload_case(
    case_id: str,
    stack_name: str,
    protocol: str,
    batch: bool,
    mock_url: str,
) -> dict:
    import check

    before_logs = start_jaeger(CONTAINER_NAME)
    endpoint = OTLP_GRPC_URL if protocol == "grpc" else OTLP_HTTP_URL
    extra_pkg = (
        "opentelemetry-exporter-otlp-proto-grpc"
        if protocol == "grpc"
        else "opentelemetry-exporter-otlp-proto-http"
    )
    inst_names, pkgs, _ = check.STACKS[stack_name]
    payload_stack = (inst_names, pkgs, "payload")

    env_overrides = {
        "TRACECHECK_OTLP_ENDPOINT": endpoint,
        "TRACECHECK_ONLY": case_id,
    }
    if protocol == "grpc":
        env_overrides["TRACECHECK_OTLP_PROTOCOL"] = "grpc"
    if batch:
        env_overrides["TRACECHECK_BATCH"] = "1"

    old_env = {}
    for k in (
        "TRACECHECK_OTLP_ENDPOINT",
        "TRACECHECK_OTLP_PROTOCOL",
        "TRACECHECK_BATCH",
        "TRACECHECK_ONLY",
        "TRACECHECK_OUTER_SPAN",
    ):
        old_env[k] = os.environ.get(k)
        os.environ.pop(k, None)
    os.environ.update(env_overrides)

    stderr_buf: list[str] = []
    old_cwd = os.getcwd()
    try:
        os.chdir(REPO_ROOT)
        t0 = time.monotonic()
        results = check.run(
            f"{stack_name}-payload",
            mock_url,
            extra_pkgs=[extra_pkg],
            stack=payload_stack,
            stderr=stderr_buf,
        )
        elapsed_s = round(time.monotonic() - t0, 3)
    finally:
        os.chdir(old_cwd)
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    time.sleep(0.8)
    after_logs = get_logs(CONTAINER_NAME)
    delta_logs = new_log_lines(before_logs, after_logs)

    case_res = results[0]
    sent_spans = case_res["spans"]

    # 逐条按 trace_id 从 Jaeger /api/v3/traces/{trace_id} 查询，并校验大属性是否被截断
    stored_spans = []
    attr_integrity = []
    v2_read_check = []
    seen_traces = set()
    for s in sent_spans:
        tid = s["trace"]
        if tid in seen_traces:
            continue
        seen_traces.add(tid)
        fetched, err = query_v3_trace(tid)
        for fs in fetched:
            stored_spans.append(fs)
            if fs["span_id"] == s["id"] and s["max_attr"][1]:
                max_k = s["max_attr"][1]
                sent_len = s["max_attr"][0]
                got_val = fs["attributes"].get(max_k)
                got_len = len(str(got_val)) if got_val is not None else -1
                attr_integrity.append({
                    "span_id": s["id"],
                    "scope": s["scope"],
                    "key": max_k,
                    "sent_len": sent_len,
                    "fetched_len": got_len,
                    "truncated": got_len != sent_len,
                })
        # 如果是超大 span（> 1 MB）且成功存入，同时检查 /api/traces/{trace_id}（v2 兼容查询 API）
        if fetched and any(x["max_attr"][0] > 1_000_000 for x in sent_spans if x["trace"] == tid):
            v2_obj, v2_err = query_v2_trace(tid)
            v2_max_len = 0
            if v2_obj:
                for tr in v2_obj.get("data") or []:
                    for sp in tr.get("spans") or []:
                        for tg in sp.get("tags") or []:
                            v2_max_len = max(v2_max_len, len(str(tg.get("value", ""))))
            v2_read_check.append({
                "trace_id": tid,
                "v2_ok": v2_err is None,
                "v2_error": v2_err,
                "v2_max_tag_len": v2_max_len,
            })

    sent_ids = {s["id"] for s in sent_spans}
    stored_ids = {fs["span_id"] for fs in stored_spans}
    matched_count = len(sent_ids & stored_ids)

    return {
        "case": case_id,
        "stack": stack_name,
        "protocol": protocol,
        "processor": "batch" if batch else "simple",
        "elapsed_s": elapsed_s,
        "sent_spans": len(sent_spans),
        "stored_spans": matched_count,
        "sent_span_sizes": [
            {"scope": s["scope"], "attr_bytes": s["attr_bytes"], "max_attr": s["max_attr"]}
            for s in sent_spans
        ],
        "attr_integrity": attr_integrity,
        "v2_read_check": v2_read_check,
        "client_stderr": (stderr_buf[0] if stderr_buf else "").strip(),
        "jaeger_new_logs": delta_logs,
    }


def run_batch_case(
    label: str,
    stack: str,
    protocol: str,
    size_kib: int,
    calls: int,
    mock_url: str,
    extra_env: dict[str, str] | None = None,
) -> dict:
    before_logs = start_jaeger(CONTAINER_NAME)
    endpoint = OTLP_GRPC_URL if protocol == "grpc" else OTLP_HTTP_URL
    extra_pkg = (
        "opentelemetry-exporter-otlp-proto-grpc"
        if protocol == "grpc"
        else "opentelemetry-exporter-otlp-proto-http"
    )
    svc_name = f"batch-{label}"
    stack_cfg = BATCH_STACKS[stack]

    cmd = ["uv", "run", "-q", "--no-project"]
    for pkg in ("anthropic", "opentelemetry-sdk", extra_pkg, stack_cfg["pkg"]):
        cmd += ["--with", pkg]
    cmd += [
        "python",
        str(Path(__file__).resolve()),
        "--batch-worker",
        "--stack", stack,
        "--protocol", protocol,
        "--size-kib", str(size_kib),
        "--calls", str(calls),
        "--mock-url", mock_url,
        "--endpoint", endpoint,
        "--service-name", svc_name,
    ]
    env = os.environ.copy()
    for k in (
        "OTEL_BSP_MAX_EXPORT_BATCH_SIZE",
        "OTEL_BSP_SCHEDULE_DELAY",
        "OTEL_EXPORTER_OTLP_TRACES_COMPRESSION",
        "OTEL_EXPORTER_OTLP_COMPRESSION",
        "OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT",
        "ANTHROPIC_OPEN_TELEMETRY",
    ):
        env.pop(k, None)
    if extra_env:
        env.update(extra_env)

    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"Batch worker failed ({label}):\n{proc.stderr[-2000:]}")
    worker_out = json.loads(proc.stdout.strip().splitlines()[-1])

    time.sleep(1.0)
    after_logs = get_logs(CONTAINER_NAME)
    delta_logs = new_log_lines(before_logs, after_logs)

    # 通过服务名查询，并逐条按 trace_id 核实，避免 search_depth 影响
    sent_spans = worker_out["spans"]
    sent_ids = {s["id"] for s in sent_spans}
    stored_ids = set()
    for tid in {s["trace"] for s in sent_spans}:
        fetched, _ = query_v3_trace(tid)
        for fs in fetched:
            if fs["span_id"] in sent_ids:
                stored_ids.add(fs["span_id"])

    return {
        "label": label,
        "stack": stack,
        "protocol": protocol,
        "size_kib": size_kib,
        "calls": calls,
        "extra_env": extra_env or {},
        "sent_spans": len(sent_spans),
        "stored_spans": len(stored_ids),
        "total_attr_bytes": sum(s["attr_bytes"] for s in sent_spans),
        "avg_span_attr_bytes": round(
            sum(s["attr_bytes"] for s in sent_spans) / max(len(sent_spans), 1)
        ),
        "calls_elapsed_s": worker_out["calls_elapsed_s"],
        "shutdown_elapsed_s": worker_out["shutdown_elapsed_s"],
        "client_stderr": proc.stderr.strip(),
        "jaeger_new_logs": delta_logs,
    }


def run_http_boundary_and_large_attr_tests() -> dict:
    """精确探测 OTLP/HTTP 20 MiB 边界、gzip 行为以及 18 MiB 单属性无截断读回。"""
    before_logs = start_jaeger(CONTAINER_NAME)
    out: dict = {"http_boundary": [], "large_attr_18mib": {}}

    def make_exact_json_body(target_bytes: int, tid_hex: str, sid_hex: str) -> bytes:
        now = int(time.time() * 1e9)
        tmpl = {
            "resourceSpans": [{
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "http-boundary"}}]},
                "scopeSpans": [{
                    "scope": {"name": "boundary.test"},
                    "spans": [{
                        "traceId": tid_hex,
                        "spanId": sid_hex,
                        "name": "http-boundary-span",
                        "startTimeUnixNano": str(now - 1000),
                        "endTimeUnixNano": str(now),
                        "attributes": [
                            {"key": "gen_ai.input.messages", "value": {"stringValue": ""}},
                        ],
                    }],
                }],
            }]
        }
        empty_len = len(json.dumps(tmpl, separators=(",", ":")).encode("utf-8"))
        pad = target_bytes - empty_len
        assert pad >= 0
        tmpl["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"][0]["value"]["stringValue"] = "X" * pad
        body = json.dumps(tmpl, separators=(",", ":")).encode("utf-8")
        assert len(body) == target_bytes
        return body

    limit = 20 * 1024 * 1024  # 20,971,520
    cases = [
        ("exact_20mib", limit, False, "10000000000000000000000000000001", "1000000000000001"),
        ("20mib_plus_1", limit + 1, False, "10000000000000000000000000000002", "1000000000000002"),
        ("20mib_plus_1_gzip", limit + 1, True, "10000000000000000000000000000003", "1000000000000003"),
        ("25mib_gzip", 25 * 1024 * 1024, True, "10000000000000000000000000000004", "1000000000000004"),
    ]
    for label, target, use_gzip, tid, sid in cases:
        raw_body = make_exact_json_body(target, tid, sid)
        send_body = gzip.compress(raw_body) if use_gzip else raw_body
        headers = {"Content-Type": "application/json"}
        if use_gzip:
            headers["Content-Encoding"] = "gzip"
        req = urllib.request.Request(OTLP_HTTP_URL, data=send_body, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                status = r.status
                resp_text = r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            status = e.code
            resp_text = e.read().decode("utf-8", errors="replace")
        time.sleep(0.3)
        fetched, q_err = query_v3_trace(tid)
        out["http_boundary"].append({
            "label": label,
            "uncompressed_bytes": len(raw_body),
            "wire_bytes": len(send_body),
            "gzip": use_gzip,
            "http_status": status,
            "response_body": resp_text.strip()[:400],
            "stored_in_jaeger": len(fetched) > 0,
            "query_error": q_err,
        })

    # 18 MiB 单属性写入 + 逐字节校验（v3 HTTP 和 v2 HTTP 读回）
    tid_18 = "18000000000000000000000000000018"
    sid_18 = "1800000000000018"
    val_18_len = 18 * 1024 * 1024
    head = "HEAD_MARKER_START_"
    tail = "_TAIL_MARKER_END"
    big_str = head + ("0123456789abcdef" * ((val_18_len - len(head) - len(tail)) // 16 + 1))
    big_str = big_str[: val_18_len - len(tail)] + tail
    assert len(big_str) == val_18_len
    expected_sha256 = hashlib.sha256(big_str.encode("utf-8")).hexdigest()

    now = int(time.time() * 1e9)
    payload_18 = json.dumps({
        "resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "large-attr-18m"}}]},
            "scopeSpans": [{
                "scope": {"name": "large.attr.test"},
                "spans": [{
                    "traceId": tid_18,
                    "spanId": sid_18,
                    "name": "single-attr-18mib",
                    "startTimeUnixNano": str(now - 1000),
                    "endTimeUnixNano": str(now),
                    "attributes": [
                        {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "4500000"}},
                        {"key": "gen_ai.input.messages", "value": {"stringValue": big_str}},
                    ],
                }],
            }],
        }]
    }, separators=(",", ":")).encode("utf-8")

    req = urllib.request.Request(
        OTLP_HTTP_URL, data=payload_18, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        post_status = r.status
    time.sleep(0.5)

    v3_spans, v3_err = query_v3_trace(tid_18)
    v3_got = v3_spans[0]["attributes"].get("gen_ai.input.messages") if v3_spans else None
    v3_sha = hashlib.sha256(v3_got.encode("utf-8")).hexdigest() if isinstance(v3_got, str) else None

    v2_obj, v2_err = query_v2_trace(tid_18)
    v2_got = None
    if v2_obj:
        for tg in ((v2_obj.get("data") or [{}])[0].get("spans") or [{}])[0].get("tags", []):
            if tg.get("key") == "gen_ai.input.messages":
                v2_got = tg.get("value")
    v2_sha = hashlib.sha256(v2_got.encode("utf-8")).hexdigest() if isinstance(v2_got, str) else None

    after_logs = get_logs(CONTAINER_NAME)
    out["large_attr_18mib"] = {
        "sent_attr_bytes": val_18_len,
        "expected_sha256": expected_sha256,
        "post_status": post_status,
        "v3_query_error": v3_err,
        "v3_got_bytes": len(v3_got) if isinstance(v3_got, str) else -1,
        "v3_sha256_match": v3_sha == expected_sha256,
        "v3_token_preserved": (
            v3_spans[0]["attributes"].get("gen_ai.usage.input_tokens") if v3_spans else None
        ),
        "v2_query_error": v2_err,
        "v2_got_bytes": len(v2_got) if isinstance(v2_got, str) else -1,
        "v2_sha256_match": v2_sha == expected_sha256,
    }
    out["jaeger_new_logs"] = new_log_lines(before_logs, after_logs)
    return out


def run_grpc_boundary_test() -> dict:
    before_logs = start_jaeger(CONTAINER_NAME)
    cmd = [
        "uv", "run", "-q", "--no-project",
        "--with", "grpcio",
        "--with", "opentelemetry-proto",
        "python", str(Path(__file__).resolve()), "--grpc-boundary-worker",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"gRPC boundary worker failed:\n{proc.stderr[-2000:]}")
    results = json.loads(proc.stdout.strip().splitlines()[-1])
    time.sleep(0.5)
    after_logs = get_logs(CONTAINER_NAME)
    return {
        "cases": results,
        "jaeger_new_logs": new_log_lines(before_logs, after_logs),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch-worker", action="store_true")
    parser.add_argument("--grpc-boundary-worker", action="store_true")
    parser.add_argument("--stack", type=str)
    parser.add_argument("--protocol", type=str)
    parser.add_argument("--size-kib", type=int)
    parser.add_argument("--calls", type=int)
    parser.add_argument("--mock-url", type=str)
    parser.add_argument("--endpoint", type=str)
    parser.add_argument("--service-name", type=str)
    args = parser.parse_args()

    if args.batch_worker:
        run_batch_worker(args)
        return
    if args.grpc_boundary_worker:
        run_grpc_boundary_worker(args)
        return

    import mock_anthropic

    srv = mock_anthropic.serve(MOCK_ANTHROPIC_PORT)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    mock_url = f"http://127.0.0.1:{MOCK_ANTHROPIC_PORT}"

    all_out: dict = {
        "image": IMAGE,
        "single_payload": [],
        "batch_accumulation": [],
        "grpc_boundary": {},
        "http_boundary_and_large_attr": {},
    }

    try:
        # 1. 单 span 大载荷测试（PROTOCOL 第 4 条）
        single_matrix = [
            # 核心：payload/text_8m × 2 stacks × 2 protocols × 2 processors
            ("payload/text_8m", "openinference", "grpc", False),
            ("payload/text_8m", "openinference", "grpc", True),
            ("payload/text_8m", "openinference", "http", False),
            ("payload/text_8m", "openinference", "http", True),
            ("payload/text_8m", "openllmetry", "grpc", False),
            ("payload/text_8m", "openllmetry", "grpc", True),
            ("payload/text_8m", "openllmetry", "http", False),
            ("payload/text_8m", "openllmetry", "http", True),
            # 补充边界：payload/text_2m（OpenInference ~4.02 MB，刚好贴着 4 MiB）
            ("payload/text_2m", "openinference", "grpc", False),
            ("payload/text_2m", "openinference", "grpc", True),
            # 补充：3 MB base64 图片（验证大 base64 属性是否保留无截断）
            ("payload/image_3m", "openinference", "grpc", False),
            ("payload/image_3m", "openinference", "http", False),
        ]
        for case_id, stack_name, proto, batch in single_matrix:
            print(
                f"==> Single payload: {case_id} | {stack_name} | {proto} | {'batch' if batch else 'simple'} ...",
                flush=True,
            )
            r = run_single_payload_case(case_id, stack_name, proto, batch, mock_url)
            all_out["single_payload"].append(r)
            err_line = r["client_stderr"].splitlines()[-1][:120] if r["client_stderr"] else "无"
            print(
                f"    stored={r['stored_spans']}/{r['sent_spans']} | "
                f"jaeger_logs={len(r['jaeger_new_logs'])} | err={err_line}",
                flush=True,
            )

        # 2. 一批中等大小 span 累积超限（PROTOCOL 第 4 条，BatchSpanProcessor 默认配置）
        batch_matrix = [
            ("oi-10x250k-grpc", "openinference", "grpc", 250, 10, {}),
            ("oi-10x250k-grpc-gzip", "openinference", "grpc", 250, 10, {"OTEL_EXPORTER_OTLP_TRACES_COMPRESSION": "gzip"}),
            ("oi-10x250k-http", "openinference", "http", 250, 10, {}),
            ("ollm-10x250k-grpc", "openllmetry", "grpc", 250, 10, {}),
            ("ollm-20x250k-grpc", "openllmetry", "grpc", 250, 20, {}),
            ("ollm-10x250k-http", "openllmetry", "http", 250, 10, {}),
            # HTTP 20 MiB 批量累积上限验证（45 × 250 KiB × OpenInference 双份 ≈ 22.5 MiB）
            ("oi-45x250k-http", "openinference", "http", 250, 45, {}),
            ("oi-45x250k-http-gzip", "openinference", "http", 250, 45, {"OTEL_EXPORTER_OTLP_TRACES_COMPRESSION": "gzip"}),
        ]
        for label, stack, proto, size_kib, calls, extra_env in batch_matrix:
            print(
                f"==> Batch accumulation: {label} ({stack}, {calls}x{size_kib}KiB, {proto}) ...",
                flush=True,
            )
            r = run_batch_case(label, stack, proto, size_kib, calls, mock_url, extra_env)
            all_out["batch_accumulation"].append(r)
            err_line = r["client_stderr"].splitlines()[-1][:120] if r["client_stderr"] else "无"
            print(
                f"    stored={r['stored_spans']}/{r['sent_spans']} | "
                f"total_attr={r['total_attr_bytes']:,}B | jaeger_logs={len(r['jaeger_new_logs'])} | err={err_line}",
                flush=True,
            )

        # 3. 精确边界探测：OTLP/gRPC 4 MiB 精确字节边界
        print("==> Exact gRPC 4 MiB boundary probe ...", flush=True)
        all_out["grpc_boundary"] = run_grpc_boundary_test()
        print(json.dumps(all_out["grpc_boundary"], indent=2, ensure_ascii=False), flush=True)

        # 4. 精确边界探测：OTLP/HTTP 20 MiB 精确字节边界 & 18 MiB 单属性读回校验
        print("==> Exact HTTP 20 MiB boundary & 18 MiB single-attribute fidelity probe ...", flush=True)
        all_out["http_boundary_and_large_attr"] = run_http_boundary_and_large_attr_tests()
        print(json.dumps(all_out["http_boundary_and_large_attr"], indent=2, ensure_ascii=False), flush=True)

    finally:
        remove_container(CONTAINER_NAME)
        srv.shutdown()

    out_path = HERE / "limits_raw.json"
    out_path.write_text(json.dumps(all_out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved limits results to {out_path}", flush=True)


if __name__ == "__main__":
    main()
