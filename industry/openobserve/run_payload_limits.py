"""Test OpenObserve v1.2.0 default payload & batch ingestion limits over OTLP/HTTP and OTLP/gRPC.

Covers:
1. payload/text_8m (small / 8 MB / small) with OpenInference (~16 MB span) and OpenLLMetry (~8 MB span),
   over HTTP and gRPC, with SimpleSpanProcessor and BatchSpanProcessor.
2. Batch accumulation: 10 x 250 KiB prompts with default BatchSpanProcessor (OpenInference ~5 MB batch)
   over gRPC and HTTP (and 70 x 250 KiB ~35 MB over gRPC to exceed 32 MiB if applicable).
3. Exact boundary probe for OTLP/gRPC and OTLP/HTTP default max message / body size, plus checking
   OpenObserve server logs and whether stored large attributes are truncated.

Writes raw results to industry/openobserve/raw_payload_limits.json.
"""

from __future__ import annotations

import argparse
import base64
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

O2_HTTP = "http://127.0.0.1:42080"
O2_GRPC = "http://127.0.0.1:42081"
O2_USER = "root@example.com"
O2_PASS = "Complexpass#123"
O2_B64 = base64.b64encode(f"{O2_USER}:{O2_PASS}".encode()).decode()
CONTAINER = "ind-openobserve-main"

ENGLISH_UNIT = (
    "In a production observability pipeline, normal application requests carry moderate "
    "context windows, system instructions, retrieved passages, and conversation history. "
)


def make_prompt(size_kib: int, call_idx: int) -> str:
    target = size_kib * 1024
    prefix = f"[Request {call_idx:03d}] Please summarize:\n"
    repeats = (target // len(ENGLISH_UNIT)) + 2
    return (prefix + ENGLISH_UNIT * repeats)[:target]


def o2_search_stream(stream_name: str, start_us: int, end_us: int, size: int = 200) -> list[dict]:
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
            # Stream was never created because nothing got ingested
            return []
        raise


def docker_logs_since(since_iso: str) -> str:
    p = subprocess.run(
        ["docker", "logs", "--since", since_iso, CONTAINER],
        capture_output=True,
        text=True,
        check=False,
    )
    return (p.stdout or "") + (p.stderr or "")


def run_batch_worker(args: argparse.Namespace) -> None:
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    in_mem = InMemorySpanExporter()
    provider = TracerProvider(resource=Resource.create({"service.name": f"o2-batch-{args.stack}"}))
    provider.add_span_processor(SimpleSpanProcessor(in_mem))

    if args.protocol == "grpc":
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

        exp = OTLPSpanExporter(
            endpoint=O2_GRPC,
            insecure=True,
            headers=(
                ("authorization", f"Basic {O2_B64}"),
                ("organization", "default"),
                ("stream-name", args.stream),
            ),
        )
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exp = OTLPSpanExporter(
            endpoint=f"{O2_HTTP}/api/default/v1/traces",
            headers={
                "Authorization": f"Basic {O2_B64}",
                "stream-name": args.stream,
            },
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
    for i in range(args.calls):
        client.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=200,
            system="You are a helpful assistant.",
            messages=[{"role": "user", "content": make_prompt(args.size_kib, i + 1)}],
            extra_headers={"x-tracecheck-scenario": "cache_read"},
        )

    provider.shutdown()
    finished = in_mem.get_finished_spans()
    total_attr_bytes = sum(
        sum(len(str(v).encode("utf-8")) for v in (s.attributes or {}).values())
        for s in finished
    )
    print(
        json.dumps(
            {
                "sent_spans": len(finished),
                "total_attr_bytes": total_attr_bytes,
                "span_ids": [format(s.context.span_id, "016x") for s in finished],
            }
        )
    )


def run_probe_worker(args: argparse.Namespace) -> None:
    """Send a single synthetic OTLP ExportTraceServiceRequest of exact payload size over gRPC or HTTP."""
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2
    from opentelemetry.proto.common.v1 import common_pb2
    from opentelemetry.proto.resource.v1 import resource_pb2
    from opentelemetry.proto.trace.v1 import trace_pb2

    def build_request(payload_bytes: int, span_id_int: int) -> trace_service_pb2.ExportTraceServiceRequest:
        now_ns = time.time_ns()
        span = trace_pb2.Span(
            trace_id=os.urandom(16),
            span_id=span_id_int.to_bytes(8, "big"),
            name="size-probe",
            kind=trace_pb2.Span.SPAN_KIND_CLIENT,
            start_time_unix_nano=now_ns - 1_000_000,
            end_time_unix_nano=now_ns,
            attributes=[
                common_pb2.KeyValue(
                    key="gen_ai.request.model",
                    value=common_pb2.AnyValue(string_value="claude-sonnet-4-5"),
                ),
                common_pb2.KeyValue(
                    key="gen_ai.usage.input_tokens",
                    value=common_pb2.AnyValue(int_value=100),
                ),
                common_pb2.KeyValue(
                    key="probe.payload",
                    value=common_pb2.AnyValue(string_value="A" * payload_bytes),
                ),
            ],
        )
        return trace_service_pb2.ExportTraceServiceRequest(
            resource_spans=[
                trace_pb2.ResourceSpans(
                    resource=resource_pb2.Resource(
                        attributes=[
                            common_pb2.KeyValue(
                                key="service.name",
                                value=common_pb2.AnyValue(string_value="o2-size-probe"),
                            )
                        ]
                    ),
                    scope_spans=[trace_pb2.ScopeSpans(spans=[span])],
                )
            ]
        )

    size_bytes = args.probe_bytes
    req_msg = build_request(size_bytes, int(time.time() * 1000) & 0xFFFFFFFFFFFFFFFF)
    wire_bytes = len(req_msg.SerializeToString())

    if args.protocol == "grpc":
        import grpc
        from opentelemetry.proto.collector.trace.v1 import trace_service_pb2_grpc

        # Raise client-side send limit so we measure the SERVER's limit, not the client's!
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
            ("stream-name", args.stream),
        )
        try:
            stub.Export(req_msg, metadata=md, timeout=30)
            print(json.dumps({"ok": True, "wire_bytes": wire_bytes, "error": None}))
        except grpc.RpcError as e:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "wire_bytes": wire_bytes,
                        "code": str(e.code()),
                        "details": e.details(),
                    }
                )
            )
    else:
        raw = req_msg.SerializeToString()
        req = urllib.request.Request(
            f"{O2_HTTP}/api/default/v1/traces",
            data=raw,
            headers={
                "Authorization": f"Basic {O2_B64}",
                "stream-name": args.stream,
                "Content-Type": "application/x-protobuf",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                print(
                    json.dumps(
                        {
                            "ok": True,
                            "status": resp.status,
                            "wire_bytes": wire_bytes,
                            "body": resp.read().decode(errors="replace")[:300],
                        }
                    )
                )
        except urllib.error.HTTPError as e:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "status": e.code,
                        "wire_bytes": wire_bytes,
                        "body": e.read().decode(errors="replace")[:500],
                    }
                )
            )
        except Exception as e:
            print(json.dumps({"ok": False, "wire_bytes": wire_bytes, "error": f"{type(e).__name__}: {e}"}))


def run_text_8m_case(stack_name: str, protocol: str, batch: bool, mock_url: str, stream_name: str) -> dict:
    import check

    env_backup = {k: os.environ.get(k) for k in ("TRACECHECK_OTLP_ENDPOINT", "TRACECHECK_OTLP_PROTOCOL", "TRACECHECK_BATCH", "OTEL_EXPORTER_OTLP_TRACES_HEADERS", "TRACECHECK_ONLY")}
    try:
        if protocol == "grpc":
            os.environ["TRACECHECK_OTLP_ENDPOINT"] = O2_GRPC
            os.environ["TRACECHECK_OTLP_PROTOCOL"] = "grpc"
            os.environ["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = (
                f"authorization=Basic%20{O2_B64},organization=default,stream-name={stream_name}"
            )
            extra = ["opentelemetry-exporter-otlp-proto-grpc"]
        else:
            os.environ["TRACECHECK_OTLP_ENDPOINT"] = f"{O2_HTTP}/api/default/v1/traces"
            os.environ.pop("TRACECHECK_OTLP_PROTOCOL", None)
            os.environ["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = (
                f"Authorization=Basic%20{O2_B64},stream-name={stream_name}"
            )
            extra = ["opentelemetry-exporter-otlp-proto-http"]

        if batch:
            os.environ["TRACECHECK_BATCH"] = "1"
        else:
            os.environ.pop("TRACECHECK_BATCH", None)
        os.environ["TRACECHECK_ONLY"] = "payload/text_8m"

        t_start_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        t_start_us = int(time.time() * 1_000_000) - 5_000_000
        err: list[str] = []
        inst, pkgs, _ = check.STACKS[stack_name]
        prev_cwd = os.getcwd()
        os.chdir(REPO_ROOT)
        try:
            res = check.run(
                stack_name,
                mock_url,
                extra_pkgs=extra,
                stack=(inst, pkgs, "payload"),
                stderr=err,
            )
        finally:
            os.chdir(prev_cwd)

        time.sleep(2.5)
        t_end_us = int(time.time() * 1_000_000) + 60_000_000
        hits = o2_search_stream(stream_name, t_start_us, t_end_us, size=50)
        srv_logs = docker_logs_since(t_start_iso)

        sent_spans = res[0]["spans"] if res else []
        # Measure max stored string field lengths to check for silent truncation!
        stored_summary = []
        for h in hits:
            str_lens = sorted(
                ((len(v), k) for k, v in h.items() if isinstance(v, str)),
                reverse=True,
            )[:4]
            stored_summary.append(
                {
                    "span_id": h.get("span_id"),
                    "operation_name": h.get("operation_name"),
                    "gen_ai_usage_input_tokens": h.get("gen_ai_usage_input_tokens"),
                    "gen_ai_usage_output_tokens": h.get("gen_ai_usage_output_tokens"),
                    "gen_ai_usage_cost": h.get("gen_ai_usage_cost"),
                    "largest_fields": str_lens,
                }
            )

        err_lines = [
            l for l in srv_logs.splitlines()
            if any(w in l.lower() for w in ("error", "warn", "large", "limit", "exceed", "413", "400", "resource_exhausted", "rejected", "too big"))
            and "access_log" not in l.lower() or (" 4" in l and "/v1/traces" in l)
        ]

        return {
            "case": f"text_8m/{stack_name}/{protocol}/{'batch' if batch else 'simple'}",
            "stream": stream_name,
            "sent_spans": len(sent_spans),
            "sent_max_attr_bytes": max((s["attr_bytes"] for s in sent_spans), default=0),
            "stored_spans": len(hits),
            "stored_summary": stored_summary,
            "app_stderr": err[0].strip()[-1000:] if err else "",
            "server_error_logs": err_lines[-10:],
        }
    finally:
        for k, v in env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def run_batch_case(stack: str, protocol: str, size_kib: int, calls: int, mock_url: str, stream_name: str) -> dict:
    extra_pkg = (
        "opentelemetry-exporter-otlp-proto-grpc"
        if protocol == "grpc"
        else "opentelemetry-exporter-otlp-proto-http"
    )
    inst_pkg = (
        "openinference-instrumentation-anthropic"
        if stack == "openinference"
        else "opentelemetry-instrumentation-anthropic"
    )
    cmd = [
        "uv", "run", "-q", "--no-project",
        "--with", "anthropic",
        "--with", "opentelemetry-sdk",
        "--with", extra_pkg,
        "--with", inst_pkg,
        "python", str(Path(__file__).resolve()),
        "--batch-worker",
        "--stack", stack,
        "--protocol", protocol,
        "--size-kib", str(size_kib),
        "--calls", str(calls),
        "--mock-url", mock_url,
        "--stream", stream_name,
    ]
    t_start_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    t_start_us = int(time.time() * 1_000_000) - 5_000_000
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"batch worker failed: {proc.stderr[-1500:]}")
    wout = json.loads(proc.stdout.strip().splitlines()[-1])
    time.sleep(2.5)
    t_end_us = int(time.time() * 1_000_000) + 60_000_000
    hits = o2_search_stream(stream_name, t_start_us, t_end_us, size=200)
    srv_logs = docker_logs_since(t_start_iso)
    err_lines = [
        l for l in srv_logs.splitlines()
        if any(w in l.lower() for w in ("error", "warn", "large", "limit", "exceed", "413", "resource_exhausted"))
        and "access_log" not in l.lower()
    ]
    return {
        "case": f"batch_{calls}x{size_kib}k/{stack}/{protocol}",
        "stream": stream_name,
        "sent_spans": wout["sent_spans"],
        "total_attr_bytes": wout["total_attr_bytes"],
        "stored_spans": len(hits),
        "app_stderr": proc.stderr.strip()[-1000:],
        "server_error_logs": err_lines[-10:],
    }


def run_probe(protocol: str, probe_bytes: int, stream_name: str) -> dict:
    pkgs = ["opentelemetry-proto"]
    if protocol == "grpc":
        pkgs.append("grpcio")
    cmd = ["uv", "run", "-q", "--no-project"]
    for p in pkgs:
        cmd += ["--with", p]
    cmd += [
        "python", str(Path(__file__).resolve()),
        "--probe-worker",
        "--protocol", protocol,
        "--probe-bytes", str(probe_bytes),
        "--stream", stream_name,
    ]
    t_start_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        return {"ok": False, "probe_bytes": probe_bytes, "worker_err": proc.stderr[-500:]}
    res = json.loads(proc.stdout.strip().splitlines()[-1])
    res["probe_bytes"] = probe_bytes
    time.sleep(0.5)
    srv_logs = docker_logs_since(t_start_iso)
    res["server_logs_tail"] = [
        l for l in srv_logs.splitlines()
        if any(w in l.lower() for w in ("error", "warn", "large", "limit", "exceed", "413", "/v1/traces", "grpc"))
    ][-5:]
    return res


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch-worker", action="store_true")
    parser.add_argument("--probe-worker", action="store_true")
    parser.add_argument("--stack", type=str)
    parser.add_argument("--protocol", type=str)
    parser.add_argument("--size-kib", type=int)
    parser.add_argument("--calls", type=int)
    parser.add_argument("--mock-url", type=str)
    parser.add_argument("--stream", type=str)
    parser.add_argument("--probe-bytes", type=int)
    args = parser.parse_args()

    if args.batch_worker:
        run_batch_worker(args)
        return
    if args.probe_worker:
        run_probe_worker(args)
        return

    import mock_anthropic

    srv = mock_anthropic.serve(42013)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    mock_url = "http://127.0.0.1:42013"

    results: dict = {"text_8m": [], "batch": [], "probes": {"grpc": [], "http": []}}

    # 1. payload/text_8m
    for stack, proto, batch in [
        ("openinference", "http", False),
        ("openinference", "http", True),
        ("openinference", "grpc", False),
        ("openinference", "grpc", True),
        ("openllmetry", "http", True),
        ("openllmetry", "grpc", True),
    ]:
        stream = f"ind_p8m_{stack[:2]}_{proto}_{'b' if batch else 's'}"
        print(f"==> Running text_8m: {stack} {proto} batch={batch}", flush=True)
        r = run_text_8m_case(stack, proto, batch, mock_url, stream)
        results["text_8m"].append(r)
        print(
            f"    sent={r['sent_spans']} stored={r['stored_spans']} "
            f"err={r['app_stderr'].splitlines()[-1][:140] if r['app_stderr'] else 'none'}",
            flush=True,
        )

    # 2. Batch accumulation: 10 x 250 KiB (OpenInference ~5 MB, OpenLLMetry ~2.5 MB)
    for stack, proto, size_kib, calls in [
        ("openinference", "grpc", 250, 10),
        ("openinference", "http", 250, 10),
        ("openllmetry", "grpc", 250, 10),
        ("openinference", "grpc", 250, 20),  # ~10 MB batch
    ]:
        stream = f"ind_bat_{stack[:2]}_{proto}_{calls}x{size_kib}"
        print(f"==> Running batch: {stack} {proto} {calls}x{size_kib}KiB", flush=True)
        r = run_batch_case(stack, proto, size_kib, calls, mock_url, stream)
        results["batch"].append(r)
        print(
            f"    sent={r['sent_spans']} (~{r['total_attr_bytes']/1024/1024:.2f} MiB) "
            f"stored={r['stored_spans']} err={r['app_stderr'].splitlines()[-1][:140] if r['app_stderr'] else 'none'}",
            flush=True,
        )

    # 3. Exact limit probes (gRPC & HTTP)
    print("==> Probing gRPC size limit...", flush=True)
    for mb in [4, 16, 31, 32, 33]:
        # Test slightly under / over key MiB boundaries
        probe_b = mb * 1024 * 1024 - 1024 if mb in (4, 16, 32) else mb * 1024 * 1024
        r = run_probe("grpc", probe_b, "ind_probe_grpc")
        results["probes"]["grpc"].append(r)
        print(f"    gRPC ~{mb} MiB (wire={r.get('wire_bytes')}): ok={r.get('ok')} details={r.get('details') or r.get('code')}", flush=True)
        if not r.get("ok"):
            # Also test exact boundary around failure if 32 MiB didn't already trigger
            break
    # Also test just over 32 MiB if 32 MiB-1K passed
    if results["probes"]["grpc"] and results["probes"]["grpc"][-1].get("ok"):
        for extra_mb in [32, 64]:
            r = run_probe("grpc", extra_mb * 1024 * 1024 + 1024, "ind_probe_grpc")
            results["probes"]["grpc"].append(r)
            print(f"    gRPC >{extra_mb} MiB (wire={r.get('wire_bytes')}): ok={r.get('ok')} details={r.get('details') or r.get('code')}", flush=True)
            if not r.get("ok"):
                break

    print("==> Probing HTTP size limit...", flush=True)
    for mb in [16, 32, 64, 100, 200, 205]:
        probe_b = mb * 1024 * 1024 - 4096 if mb == 200 else mb * 1024 * 1024
        r = run_probe("http", probe_b, "ind_probe_http")
        results["probes"]["http"].append(r)
        print(f"    HTTP ~{mb} MiB (wire={r.get('wire_bytes')}): ok={r.get('ok')} status={r.get('status')} body={str(r.get('body',''))[:120]}", flush=True)
        if not r.get("ok"):
            break

    out_path = HERE / "raw_payload_limits.json"
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved payload limit results to {out_path}", flush=True)


if __name__ == "__main__":
    main()
