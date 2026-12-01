"""Controlled experiments for OpenObserve v1.2.0 findings:
A. Anthropic SDK native tracing alone (no third-party instrumentor)
B. Synthetic OTLP span matrix (cache_write vs cache_creation, 1h TTL, modality subcounts, exclusive input_tokens)
C. Backend token estimation boundaries (no content, Anthropic no usage, explicit 0 usage)
D. Exact 1-byte limits for gRPC (32 MiB) & HTTP (200 MiB) + 70x250KiB (>32 MiB) gRPC batch drop test

Writes raw results to industry/openobserve/raw_controls.json.
"""

from __future__ import annotations

import argparse
import base64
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

O2_HTTP = "http://127.0.0.1:42080"
O2_GRPC = "http://127.0.0.1:42081"
O2_USER = "root@example.com"
O2_PASS = "Complexpass#123"
O2_B64 = base64.b64encode(f"{O2_USER}:{O2_PASS}".encode()).decode()
CONTAINER = "ind-openobserve-main"


def o2_search(stream_name: str, start_us: int, end_us: int, size: int = 200) -> list[dict]:
    body = json.dumps(
        {
            "query": {
                "sql": f'SELECT * FROM "{stream_name}"',
                "start_time": start_us,
                "end_time": end_us,
                "from": 0,
                "size": size,
            }
        }
    ).encode()
    req = urllib.request.Request(
        f"{O2_HTTP}/api/default/_search?type=traces",
        data=body,
        headers={"Authorization": f"Basic {O2_B64}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode()).get("hits", [])
    except urllib.error.HTTPError as e:
        if e.code == 400:
            return []
        raise


def run_synthetic_worker() -> None:
    """Send controlled synthetic spans B1..B8 and C1..C4 over OTLP/HTTP."""
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2
    from opentelemetry.proto.common.v1 import common_pb2
    from opentelemetry.proto.resource.v1 import resource_pb2
    from opentelemetry.proto.trace.v1 import trace_pb2

    def kv(k: str, v):
        if isinstance(v, bool):
            av = common_pb2.AnyValue(bool_value=v)
        elif isinstance(v, int):
            av = common_pb2.AnyValue(int_value=v)
        elif isinstance(v, float):
            av = common_pb2.AnyValue(double_value=v)
        else:
            av = common_pb2.AnyValue(string_value=str(v))
        return common_pb2.KeyValue(key=k, value=av)

    long_sys = "You are a helpful assistant. " * 300
    msg_in = json.dumps([
        {"role": "system", "parts": [{"type": "text", "content": long_sys}]},
        {"role": "user", "parts": [{"type": "text", "content": "hi"}]},
    ])
    msg_out = json.dumps([
        {"role": "assistant", "parts": [{"type": "text", "content": "mock reply"}]}
    ])

    cases = [
        ("B1_spec_cache_write", {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "anthropic",
            "gen_ai.request.model": "claude-sonnet-4-5",
            "gen_ai.response.model": "claude-sonnet-4-5",
            "gen_ai.usage.input_tokens": 1937,
            "gen_ai.usage.output_tokens": 111,
            "gen_ai.usage.cache_write.input_tokens": 1900,
            "gen_ai.usage.cache_read.input_tokens": 0,
        }),
        ("B2_ollm_cache_creation", {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "anthropic",
            "gen_ai.request.model": "claude-sonnet-4-5",
            "gen_ai.response.model": "claude-sonnet-4-5",
            "gen_ai.usage.input_tokens": 1937,
            "gen_ai.usage.output_tokens": 111,
            "gen_ai.usage.cache_creation.input_tokens": 1900,
            "gen_ai.usage.cache_read.input_tokens": 0,
        }),
        ("B3_legacy_cache_creation_underscore", {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "anthropic",
            "gen_ai.request.model": "claude-sonnet-4-5",
            "gen_ai.response.model": "claude-sonnet-4-5",
            "gen_ai.usage.input_tokens": 1937,
            "gen_ai.usage.output_tokens": 111,
            "gen_ai.usage.cache_creation_input_tokens": 1900,
            "gen_ai.usage.cache_read_input_tokens": 0,
        }),
        ("B4_spec_plus_1h_private", {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "anthropic",
            "gen_ai.request.model": "claude-sonnet-4-5",
            "gen_ai.response.model": "claude-sonnet-4-5",
            "gen_ai.usage.input_tokens": 1937,
            "gen_ai.usage.output_tokens": 111,
            "gen_ai.usage.cache_write.input_tokens": 1900,
            "anthropic.usage.cache_creation.ephemeral_1h_input_tokens": 1900,
            "anthropic.usage.cache_creation.ephemeral_5m_input_tokens": 0,
        }),
        ("B5_ollm_plus_1h_private", {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "anthropic",
            "gen_ai.request.model": "claude-sonnet-4-5",
            "gen_ai.response.model": "claude-sonnet-4-5",
            "gen_ai.usage.input_tokens": 1937,
            "gen_ai.usage.output_tokens": 111,
            "gen_ai.usage.cache_creation.input_tokens": 1900,
            "anthropic.usage.cache_creation.ephemeral_1h_input_tokens": 1900,
            "anthropic.usage.cache_creation.ephemeral_5m_input_tokens": 0,
        }),
        ("B6_openinference_cache_write", {
            "openinference.span.kind": "LLM",
            "llm.provider": "anthropic",
            "llm.model_name": "claude-sonnet-4-5",
            "llm.token_count.prompt": 1937,
            "llm.token_count.completion": 111,
            "llm.token_count.prompt_details.cache_write": 1900,
            "llm.token_count.total": 2048,
        }),
        ("B7_modality_subcounts", {
            "gen_ai.operation.name": "generate_content",
            "gen_ai.provider.name": "gcp.vertex_ai",
            "gen_ai.request.model": "gemini-2.5-pro",
            "gen_ai.response.model": "gemini-2.5-pro",
            "gen_ai.usage.input_tokens": 2006,
            "gen_ai.usage.cache_read.input_tokens": 1920,
            "gen_ai.usage.output_tokens": 300,
            "gen_ai.usage.text.input_tokens": 2006,
            "gen_ai.usage.text.cache_read.input_tokens": 1920,
            "gen_ai.usage.text.output_tokens": 300,
        }),
        ("B8_openlit_exclusive_input", {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "anthropic",
            "gen_ai.request.model": "claude-sonnet-4-5",
            "gen_ai.response.model": "claude-sonnet-4-5",
            "gen_ai.usage.input_tokens": 41,
            "gen_ai.usage.cache_read.input_tokens": 1900,
            "gen_ai.usage.cache_creation.input_tokens": 13,
            "gen_ai.usage.output_tokens": 123,
        }),
        ("C1_oai_no_usage_with_content", {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "openai",
            "gen_ai.request.model": "gpt-5",
            "gen_ai.response.model": "gpt-5",
            "gen_ai.input.messages": msg_in,
            "gen_ai.output.messages": msg_out,
        }),
        ("C2_oai_no_usage_no_content", {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "openai",
            "gen_ai.request.model": "gpt-5",
            "gen_ai.response.model": "gpt-5",
        }),
        ("C3_anth_no_usage_with_content", {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "anthropic",
            "gen_ai.request.model": "claude-sonnet-4-5",
            "gen_ai.response.model": "claude-sonnet-4-5",
            "gen_ai.input.messages": msg_in,
            "gen_ai.output.messages": msg_out,
        }),
        ("C4_oai_zero_usage_with_content", {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "openai",
            "gen_ai.request.model": "gpt-5",
            "gen_ai.response.model": "gpt-5",
            "gen_ai.usage.input_tokens": 0,
            "gen_ai.usage.output_tokens": 0,
            "gen_ai.input.messages": msg_in,
            "gen_ai.output.messages": msg_out,
        }),
    ]

    spans = []
    now_ns = time.time_ns()
    for i, (name, attrs) in enumerate(cases):
        spans.append(
            trace_pb2.Span(
                trace_id=os.urandom(16),
                span_id=os.urandom(8),
                name=name,
                kind=trace_pb2.Span.SPAN_KIND_CLIENT,
                start_time_unix_nano=now_ns - 5_000_000 + i * 1000,
                end_time_unix_nano=now_ns + i * 1000,
                attributes=[kv(k, v) for k, v in attrs.items()],
            )
        )

    req_msg = trace_service_pb2.ExportTraceServiceRequest(
        resource_spans=[
            trace_pb2.ResourceSpans(
                resource=resource_pb2.Resource(attributes=[kv("service.name", "o2-controls")]),
                scope_spans=[trace_pb2.ScopeSpans(spans=spans)],
            )
        ]
    )
    req = urllib.request.Request(
        f"{O2_HTTP}/api/default/v1/traces",
        data=req_msg.SerializeToString(),
        headers={
            "Authorization": f"Basic {O2_B64}",
            "stream-name": "ind_controls",
            "Content-Type": "application/x-protobuf",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        print(json.dumps({"status": resp.status, "sent": len(spans)}))


def run_exact_boundary_worker() -> None:
    """Test exact 1-byte boundaries: gRPC 33,554,432 vs 33,554,433; HTTP 209,715,200 vs 209,715,201."""
    import grpc
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2, trace_service_pb2_grpc
    from opentelemetry.proto.common.v1 import common_pb2
    from opentelemetry.proto.resource.v1 import resource_pb2
    from opentelemetry.proto.trace.v1 import trace_pb2

    def build_exact_wire(target_wire_bytes: int) -> tuple[trace_service_pb2.ExportTraceServiceRequest, bytes]:
        # Build with placeholder, measure overhead, then adjust string length so SerializeToString() == target_wire_bytes
        def make(n: int):
            now_ns = 1796106500000000000
            span = trace_pb2.Span(
                trace_id=b"\x01" * 16,
                span_id=b"\x02" * 8,
                name="exact-probe",
                kind=trace_pb2.Span.SPAN_KIND_CLIENT,
                start_time_unix_nano=now_ns - 1000,
                end_time_unix_nano=now_ns,
                attributes=[
                    common_pb2.KeyValue(
                        key="probe.pad",
                        value=common_pb2.AnyValue(string_value="B" * n),
                    )
                ],
            )
            return trace_service_pb2.ExportTraceServiceRequest(
                resource_spans=[
                    trace_pb2.ResourceSpans(
                        resource=resource_pb2.Resource(
                            attributes=[
                                common_pb2.KeyValue(
                                    key="service.name",
                                    value=common_pb2.AnyValue(string_value="o2-exact"),
                                )
                            ]
                        ),
                        scope_spans=[trace_pb2.ScopeSpans(spans=[span])],
                    )
                ]
            )

        # Iterative adjustment (converges in 2 steps because varint length prefix stabilizes)
        guess = target_wire_bytes - 128
        for _ in range(5):
            msg = make(guess)
            raw = msg.SerializeToString()
            diff = target_wire_bytes - len(raw)
            if diff == 0:
                return msg, raw
            guess += diff
        msg = make(guess)
        raw = msg.SerializeToString()
        assert len(raw) == target_wire_bytes, f"got {len(raw)} vs {target_wire_bytes}"
        return msg, raw

    out = {"grpc": [], "http": []}

    ch = grpc.insecure_channel(
        "127.0.0.1:42081",
        options=[
            ("grpc.max_send_message_length", 256 * 1024 * 1024),
            ("grpc.max_receive_message_length", 256 * 1024 * 1024),
        ],
    )
    stub = trace_service_pb2_grpc.TraceServiceStub(ch)
    md = (
        ("authorization", f"Basic {O2_B64}"),
        ("organization", "default"),
        ("stream-name", "ind_exact_grpc"),
    )
    for target in (33_554_432, 33_554_433):
        msg, raw = build_exact_wire(target)
        try:
            stub.Export(msg, metadata=md, timeout=30)
            out["grpc"].append({"wire_bytes": len(raw), "ok": True})
        except grpc.RpcError as e:
            out["grpc"].append({"wire_bytes": len(raw), "ok": False, "code": str(e.code()), "details": e.details()})

    for target in (209_715_200, 209_715_201):
        _, raw = build_exact_wire(target)
        req = urllib.request.Request(
            f"{O2_HTTP}/api/default/v1/traces",
            data=raw,
            headers={
                "Authorization": f"Basic {O2_B64}",
                "stream-name": "ind_exact_http",
                "Content-Type": "application/x-protobuf",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                out["http"].append({"wire_bytes": len(raw), "ok": True, "status": resp.status})
        except urllib.error.HTTPError as e:
            out["http"].append({
                "wire_bytes": len(raw),
                "ok": False,
                "status": e.code,
                "body": e.read().decode(errors="replace")[:300],
            })

    print(json.dumps(out))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--synthetic-worker", action="store_true")
    parser.add_argument("--exact-worker", action="store_true")
    args = parser.parse_args()

    if args.synthetic_worker:
        run_synthetic_worker()
        return
    if args.exact_worker:
        run_exact_boundary_worker()
        return

    import check
    import mock_anthropic

    results: dict = {}

    # A. Anthropic SDK native tracing alone (no instrumentor)
    srv = mock_anthropic.serve(42014)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ["TRACECHECK_OTLP_ENDPOINT"] = f"{O2_HTTP}/api/default/v1/traces"
    os.environ.pop("TRACECHECK_OTLP_PROTOCOL", None)
    os.environ.pop("TRACECHECK_BATCH", None)
    os.environ["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = (
        f"Authorization=Basic%20{O2_B64},stream-name=ind_anth_sdk_only"
    )
    os.environ["TRACECHECK_ONLY"] = "create/cache_write,create/cache_read,create/thinking"
    t0 = int(time.time() * 1_000_000) - 5_000_000
    prev = os.getcwd()
    os.chdir(REPO_ROOT)
    try:
        sdk_res = check.run(
            "none",
            "http://127.0.0.1:42014",
            extra_pkgs=["opentelemetry-exporter-otlp-proto-http"],
            stack=([], [], "sdk"),
        )
    finally:
        os.chdir(prev)
    time.sleep(2.5)
    t1 = int(time.time() * 1_000_000) + 60_000_000
    sdk_hits = o2_search("ind_anth_sdk_only", t0, t1, size=50)
    by_trace = {h["trace_id"]: h for h in sdk_hits}
    results["anthropic_sdk_only"] = []
    for r in sdk_res:
        tid = r["spans"][0]["trace"] if r["spans"] else None
        h = by_trace.get(tid, {})
        results["anthropic_sdk_only"].append({
            "case": r["case"],
            "sent_attrs": r["spans"][0]["attributes"] if r["spans"] else {},
            "stored": {k: v for k, v in sorted(h.items()) if any(w in k for w in ("usage", "token", "cost", "cache", "anthropic", "model", "operation"))},
        })

    # B & C. Synthetic spans
    t0 = int(time.time() * 1_000_000) - 5_000_000
    proc = subprocess.run(
        ["uv", "run", "-q", "--no-project", "--with", "opentelemetry-proto", "python", str(Path(__file__).resolve()), "--synthetic-worker"],
        capture_output=True, text=True, check=True,
    )
    time.sleep(2.5)
    t1 = int(time.time() * 1_000_000) + 60_000_000
    syn_hits = o2_search("ind_controls", t0, t1, size=100)
    results["synthetic"] = {}
    for h in syn_hits:
        op = h.get("operation_name")
        results["synthetic"][op] = {
            k: (f"<len={len(v)}>" if isinstance(v, str) and len(v) > 200 else v)
            for k, v in sorted(h.items())
            if any(w in k for w in ("usage", "token", "cost", "cache", "anthropic", "llm_", "gen_ai", "model", "operation"))
        }

    # D1. Exact 1-byte boundaries
    proc2 = subprocess.run(
        ["uv", "run", "-q", "--no-project", "--with", "opentelemetry-proto", "--with", "grpcio", "python", str(Path(__file__).resolve()), "--exact-worker"],
        capture_output=True, text=True, check=True,
    )
    results["exact_boundaries"] = json.loads(proc2.stdout.strip().splitlines()[-1])

    # D2. 70 x 250 KiB (>32 MiB) OpenInference gRPC BatchSpanProcessor test
    from run_payload_limits import run_batch_case
    results["batch_over_32m_grpc"] = run_batch_case(
        "openinference", "grpc", 250, 70, "http://127.0.0.1:42014", "ind_bat_oi_grpc_70x250"
    )

    out_path = HERE / "raw_controls.json"
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
