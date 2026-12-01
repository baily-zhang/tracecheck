"""Grafana Alloy OTLP receiver & passthrough test suite for tracecheck industry sweep.

Covers:
  1. Part A (README #21): Large single spans (payload/text_2m, payload/text_8m)
     over OTLP/gRPC and OTLP/HTTP with Alloy default config, GA-only config,
     and 64 MiB control config; plus empirical OTLP/HTTP default body limit probe
     and Alloy internal Prometheus /metrics inspection.
  2. Part B (README #22): BatchSpanProcessor accumulation (10x250 KiB prompts and
     boundaries) over OTLP/gRPC and OTLP/HTTP, plus mitigation checks (gzip,
     attribute length limit, BSP batch size 5, disabling content capture).
  3. Part C (PROTOCOL.md #1-#3): Standard Anthropic, OpenAI, and Gemini spans
     forwarded through Alloy to verify span count and token attribute preservation.

Host ports used (all strictly within 41400-41499):
  - 41417: Alloy OTLP/gRPC (container 4317)
  - 41418: Alloy OTLP/HTTP (container 4318)
  - 41434: Alloy HTTP/metrics (container 12345)
  - 41450: mock_anthropic
  - 41451: mock_openai
  - 41452: mock_gemini
  - 41460: local OTLP/HTTP JSON sink server (receives spans forwarded by Alloy)

Docker container prefix: ind-alloy-

Usage:
    python3 industry/alloy/run_experiment.py [--part all|payload|batch|passthrough|smoke]
"""

from __future__ import annotations

import argparse
import gzip
import importlib
import importlib.metadata
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))

IMAGE = "grafana/alloy:latest"
CONTAINER_NAME = "ind-alloy-exp"

GRPC_PORT = 41417
HTTP_PORT = 41418
METRICS_PORT = 41434
MOCK_ANTHROPIC_PORT = 41450
MOCK_OPENAI_PORT = 41451
MOCK_GEMINI_PORT = 41452
SINK_PORT = 41460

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

GROUND_TRUTH_IN_PER_CALL = 1954   # cache_read: 41 + 13 + 1900
GROUND_TRUTH_OUT_PER_CALL = 123

ENGLISH_UNIT = (
    "In a production observability pipeline, normal application requests carry moderate "
    "context windows, system instructions, retrieved passages, and conversation history. "
)


def make_prompt(size_kib: int, call_idx: int) -> str:
    target_bytes = size_kib * 1024
    prefix = f"[Request {call_idx:03d}] Please summarize the following technical notes:\n"
    repeats = (target_bytes // len(ENGLISH_UNIT)) + 2
    return (prefix + ENGLISH_UNIT * repeats)[:target_bytes]


def span_tokens_from_dict(attrs: dict) -> tuple[int, int]:
    if any(k.startswith("llm.") for k in attrs):
        return (
            int(attrs.get("llm.token_count.prompt", 0) or 0),
            int(attrs.get("llm.token_count.completion", 0) or 0),
        )
    return (
        int(attrs.get("gen_ai.usage.input_tokens", 0) or 0),
        int(attrs.get("gen_ai.usage.output_tokens", 0) or 0),
    )


def parse_otlp_attr_value(val: dict):
    if not isinstance(val, dict):
        return None
    if "intValue" in val:
        return int(val["intValue"])
    if "doubleValue" in val:
        return float(val["doubleValue"])
    if "stringValue" in val:
        return val["stringValue"]
    if "boolValue" in val:
        return val["boolValue"]
    if "arrayValue" in val:
        return [parse_otlp_attr_value(v) for v in val["arrayValue"].get("values", [])]
    return val


class OtlpJsonSink:
    """Local OTLP/HTTP JSON receiver for spans forwarded by Grafana Alloy."""

    def __init__(self, port: int = SINK_PORT) -> None:
        self.port = port
        self._lock = threading.Lock()
        self.requests: list[dict] = []
        self.spans: list[dict] = []
        sink = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b""
                if self.headers.get("Content-Encoding", "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                obj = json.loads(raw.decode("utf-8")) if raw else {}
                parsed_spans = []
                for rs in obj.get("resourceSpans", []):
                    for ss in rs.get("scopeSpans", []):
                        scope_name = (ss.get("scope") or {}).get("name", "")
                        for sp in ss.get("spans", []):
                            all_attrs = {}
                            token_attrs = {}
                            attr_bytes = 0
                            for kv in sp.get("attributes", []):
                                k = kv.get("key", "")
                                v = parse_otlp_attr_value(kv.get("value", {}))
                                all_attrs[k] = v
                                attr_bytes += len(str(v).encode("utf-8"))
                                if "token" in k:
                                    token_attrs[k] = v
                            in_tok, out_tok = span_tokens_from_dict(token_attrs)
                            parsed_spans.append({
                                "spanId": sp.get("spanId", "").lower(),
                                "traceId": sp.get("traceId", "").lower(),
                                "name": sp.get("name", ""),
                                "scope": scope_name,
                                "token_attrs": token_attrs,
                                "attr_count": len(all_attrs),
                                "attr_bytes": attr_bytes,
                                "in_tokens": in_tok,
                                "out_tokens": out_tok,
                                "has_usage": bool(token_attrs),
                            })
                with sink._lock:
                    sink.requests.append({
                        "path": self.path,
                        "bytes": len(raw),
                        "span_count": len(parsed_spans),
                    })
                    sink.spans.extend(parsed_spans)
                resp = b'{"partialSuccess":{}}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        class ReuseThreadingHTTPServer(ThreadingHTTPServer):
            allow_reuse_address = True

        self._server = ReuseThreadingHTTPServer(("0.0.0.0", port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def clear(self) -> None:
        with self._lock:
            self.requests.clear()
            self.spans.clear()

    def snapshot(self) -> tuple[list[dict], list[dict]]:
        with self._lock:
            return list(self.requests), list(self.spans)

    def shutdown(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def wait_port(host: str, port: int, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            if s.connect_ex((host, port)) == 0:
                return
        time.sleep(0.2)
    raise TimeoutError(f"Port {host}:{port} not ready after {timeout}s")


def remove_container(name: str = CONTAINER_NAME) -> None:
    subprocess.run(
        ["docker", "rm", "-f", name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def start_alloy(config_file: str, experimental: bool = True) -> None:
    remove_container(CONTAINER_NAME)
    config_path = HERE / config_file
    cmd = [
        "docker", "run", "-d",
        "--name", CONTAINER_NAME,
        "--add-host=host.docker.internal:host-gateway",
        "-p", f"127.0.0.1:{GRPC_PORT}:4317",
        "-p", f"127.0.0.1:{HTTP_PORT}:4318",
        "-p", f"127.0.0.1:{METRICS_PORT}:12345",
        "-v", f"{config_path}:/etc/alloy/config.alloy:ro",
        IMAGE,
        "run",
        "--server.http.listen-addr=0.0.0.0:12345",
        "--disable-reporting",
    ]
    if experimental:
        cmd.append("--stability.level=experimental")
    cmd.append("/etc/alloy/config.alloy")
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    wait_port("127.0.0.1", GRPC_PORT)
    wait_port("127.0.0.1", HTTP_PORT)
    wait_port("127.0.0.1", METRICS_PORT)
    time.sleep(1.2)


def get_alloy_logs() -> str:
    proc = subprocess.run(
        ["docker", "logs", CONTAINER_NAME],
        capture_output=True,
        text=True,
        check=False,
    )
    return (proc.stdout or "") + (proc.stderr or "")


def get_alloy_metrics_subset() -> dict[str, list[str]]:
    """Scrape Alloy /metrics and keep OTLP receiver / rpc / http size metrics."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{METRICS_PORT}/metrics", timeout=5) as resp:
            text = resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        return {"error": [str(e)]}

    patterns = [
        "otelcol_receiver_",
        "otelcol_exporter_",
        "rpc_server_",
        "http_server_",
    ]
    matched: dict[str, list[str]] = {p: [] for p in patterns}
    for line in text.splitlines():
        if line.startswith("#") or not line.strip():
            continue
        if "_bucket{" in line:
            continue
        for p in patterns:
            if line.startswith(p):
                matched[p].append(line)
                break
    return {k: v for k, v in matched.items() if v}


def parse_alloy_debug_spans(logs: str) -> list[int]:
    """Parse span counts from otelcol.exporter.debug basic output in Alloy logs."""
    # Alloy prints logfmt: ... msg=Traces ... resource_spans=1 spans=3
    counts = []
    for line in logs.splitlines():
        if "otelcol.exporter.debug" in line or "msg=Traces" in line:
            m = re.search(r'(?:"spans"\s*:\s*|\bspans=)(\d+)', line)
            if m:
                counts.append(int(m.group(1)))
    return counts


def extract_alloy_error_lines(logs: str) -> list[str]:
    out = []
    for line in logs.splitlines():
        if re.search(r'level=(error|warn)\b', line, re.I):
            out.append(line)
        elif re.search(r'\b(resourceexhausted|larger than max|request body too large|413|400|failed to|rejected)\b', line, re.I):
            out.append(line)
    return out


def summarize_by_scope(spans: list[dict]) -> dict[str, dict]:
    by_scope: dict[str, dict] = {}
    for s in spans:
        sc = s.get("scope") or "(unknown)"
        entry = by_scope.setdefault(sc, {"spans": 0, "in_tokens": 0, "out_tokens": 0})
        entry["spans"] += 1
        entry["in_tokens"] += s.get("in_tokens", 0)
        entry["out_tokens"] += s.get("out_tokens", 0)
    return by_scope


# =====================================================================
# Batch worker (runs in isolated uv venv)
# =====================================================================

def run_batch_worker(args: argparse.Namespace) -> None:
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
    resource = Resource.create({"service.name": f"alloy-batch-{args.stack}"})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(SimpleSpanProcessor(in_mem))
    bsp = BatchSpanProcessor(otlp_exporter)
    provider.add_span_processor(bsp)
    trace.set_tracer_provider(provider)

    mod = importlib.import_module(stack_cfg["module"])
    getattr(mod, stack_cfg["cls"])().instrument(tracer_provider=provider)

    import anthropic

    client = anthropic.Anthropic(api_key="test-key", base_url=args.mock_url)
    headers = {"x-tracecheck-scenario": "cache_read"}

    t0 = time.monotonic()
    call_error = None
    try:
        for i in range(args.calls):
            prompt = make_prompt(args.size_kib, i + 1)
            client.messages.create(
                model="claude-sonnet-4-5",
                max_tokens=200,
                system="You are a helpful assistant.",
                messages=[{"role": "user", "content": prompt}],
                extra_headers=headers,
            )
    except Exception as e:
        call_error = f"{type(e).__name__}: {e}"
    calls_elapsed_s = time.monotonic() - t0

    t_flush0 = time.monotonic()
    provider.shutdown()
    shutdown_elapsed_s = time.monotonic() - t_flush0

    finished = in_mem.get_finished_spans()
    spans_out = []
    for s in finished:
        attrs = dict(s.attributes or {})
        token_attrs = {k: v for k, v in attrs.items() if "token" in k}
        in_tok, out_tok = span_tokens_from_dict(token_attrs)
        attr_bytes = sum(len(str(v).encode("utf-8")) for v in attrs.values())
        max_attr = max(
            ((len(str(v).encode("utf-8")), k) for k, v in attrs.items()),
            default=(0, None),
        )
        spans_out.append({
            "id": format(s.context.span_id, "016x"),
            "trace": format(s.context.trace_id, "032x"),
            "name": s.name,
            "scope": s.instrumentation_scope.name if s.instrumentation_scope else "",
            "attr_bytes": attr_bytes,
            "max_attr_bytes": max_attr[0],
            "max_attr_key": max_attr[1],
            "in_tokens": in_tok,
            "out_tokens": out_tok,
            "has_usage": bool(token_attrs),
        })

    pkgs = [
        "anthropic",
        "opentelemetry-sdk",
        "opentelemetry-exporter-otlp-proto-grpc" if args.protocol == "grpc" else "opentelemetry-exporter-otlp-proto-http",
        stack_cfg["pkg"],
        "grpcio",
    ]
    versions = {}
    for pkg in pkgs:
        try:
            versions[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            versions[pkg] = None

    payload = {
        "stack": args.stack,
        "protocol": args.protocol,
        "size_kib": args.size_kib,
        "calls": args.calls,
        "call_error": call_error,
        "calls_elapsed_s": round(calls_elapsed_s, 3),
        "shutdown_elapsed_s": round(shutdown_elapsed_s, 3),
        "bsp_config": {
            "max_queue_size": getattr(bsp, "_max_queue_size", None),
            "schedule_delay_millis": getattr(bsp, "_schedule_delay_millis", getattr(bsp, "_schedule_delay", None)),
            "max_export_batch_size": getattr(bsp, "_max_export_batch_size", None),
            "export_timeout_millis": getattr(bsp, "_export_timeout_millis", None),
            "compression": str(getattr(otlp_exporter, "_compression", None)),
        },
        "versions": versions,
        "spans": spans_out,
    }
    print(json.dumps(payload, ensure_ascii=False))


# =====================================================================
# Part A: Single large span (README #21) + HTTP boundary probe
# =====================================================================

def run_payload_part(sink: OtlpJsonSink, mock_url: str, smoke: bool = False) -> dict:
    from check import run
    from check_payload import STACKS as PAYLOAD_STACKS

    if smoke:
        scenarios = [
            ("smoke-grpc-batch-8m", "alloy-default.alloy", True, "grpc", True, "openinference", "payload/text_8m"),
            ("smoke-http-batch-8m", "alloy-default.alloy", True, "http", True, "openinference", "payload/text_8m"),
        ]
    else:
        scenarios = [
            # 1. Default config + OTLP/gRPC (OpenInference: 2m ~4.02MB, 8m ~16.0MB)
            ("default-grpc-simple-2m", "alloy-default.alloy", True, "grpc", False, "openinference", "payload/text_2m"),
            ("default-grpc-simple-8m", "alloy-default.alloy", True, "grpc", False, "openinference", "payload/text_8m"),
            ("default-grpc-batch-2m", "alloy-default.alloy", True, "grpc", True, "openinference", "payload/text_2m"),
            ("default-grpc-batch-8m", "alloy-default.alloy", True, "grpc", True, "openinference", "payload/text_8m"),
            # Pure GA config (without --stability.level=experimental) control
            ("default-ga-grpc-batch-8m", "alloy-default-ga.alloy", False, "grpc", True, "openinference", "payload/text_8m"),
            # OpenLLMetry 8m (~8 MB span + SDK native small spans in same batch)
            ("default-grpc-batch-8m-ollm", "alloy-default.alloy", True, "grpc", True, "openllmetry", "payload/text_8m"),
            # 2. Control: raise max_recv_msg_size to 64MiB
            ("64mib-grpc-simple-8m", "alloy-64mib.alloy", True, "grpc", False, "openinference", "payload/text_8m"),
            ("64mib-grpc-batch-8m", "alloy-64mib.alloy", True, "grpc", True, "openinference", "payload/text_8m"),
            # 3. Default config + OTLP/HTTP
            ("default-http-simple-2m", "alloy-default.alloy", True, "http", False, "openinference", "payload/text_2m"),
            ("default-http-simple-8m", "alloy-default.alloy", True, "http", False, "openinference", "payload/text_8m"),
            ("default-http-batch-2m", "alloy-default.alloy", True, "http", True, "openinference", "payload/text_2m"),
            ("default-http-batch-8m", "alloy-default.alloy", True, "http", True, "openinference", "payload/text_8m"),
            ("default-http-batch-8m-ollm", "alloy-default.alloy", True, "http", True, "openllmetry", "payload/text_8m"),
        ]

    os.chdir(REPO_ROOT)
    records = []
    for scenario_id, config_file, experimental, protocol, batch, stack_name, case_id in scenarios:
        print(
            f"==> [Part A] {scenario_id} ({config_file}, {protocol}, batch={int(batch)}, {stack_name}, {case_id}) ...",
            flush=True,
        )
        sink.clear()
        start_alloy(config_file, experimental=experimental)
        try:
            env_backup = {
                k: os.environ.get(k)
                for k in (
                    "TRACECHECK_OTLP_ENDPOINT",
                    "TRACECHECK_OTLP_PROTOCOL",
                    "TRACECHECK_BATCH",
                    "TRACECHECK_ONLY",
                    "TRACECHECK_PROJECT",
                )
            }
            try:
                if protocol == "grpc":
                    os.environ["TRACECHECK_OTLP_ENDPOINT"] = f"http://127.0.0.1:{GRPC_PORT}"
                    os.environ["TRACECHECK_OTLP_PROTOCOL"] = "grpc"
                    extra_pkg = "opentelemetry-exporter-otlp-proto-grpc"
                else:
                    os.environ["TRACECHECK_OTLP_ENDPOINT"] = f"http://127.0.0.1:{HTTP_PORT}/v1/traces"
                    os.environ.pop("TRACECHECK_OTLP_PROTOCOL", None)
                    extra_pkg = "opentelemetry-exporter-otlp-proto-http"

                os.environ["TRACECHECK_BATCH"] = "1" if batch else "0"
                os.environ["TRACECHECK_ONLY"] = case_id
                os.environ["TRACECHECK_PROJECT"] = f"alloy-{scenario_id}"

                app_stderr_list: list[str] = []
                results = run(
                    stack_name,
                    mock_url,
                    extra_pkgs=[extra_pkg],
                    stack=PAYLOAD_STACKS[stack_name],
                    stderr=app_stderr_list,
                )
            finally:
                for k, v in env_backup.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

            time.sleep(1.5)
            logs = get_alloy_logs()
            metrics = get_alloy_metrics_subset()
            sink_reqs, sink_spans = sink.snapshot()
            debug_batches = parse_alloy_debug_spans(logs)

            in_mem_spans = [s for r in results for s in r["spans"]]
            received_ids = {s["spanId"] for s in sink_spans}
            call_survival = [
                {
                    "index": i + 1,
                    "scope": s["scope"],
                    "span_id": s["id"],
                    "attr_bytes": s["attr_bytes"],
                    "max_attr": s["max_attr"],
                    "received": s["id"].lower() in received_ids,
                }
                for i, s in enumerate(in_mem_spans)
            ]

            rec = {
                "scenario_id": scenario_id,
                "config": config_file,
                "experimental": experimental,
                "protocol": protocol,
                "processor": "BatchSpanProcessor" if batch else "SimpleSpanProcessor",
                "batch": batch,
                "stack": stack_name,
                "case_id": case_id,
                "expected_spans": len(in_mem_spans),
                "sink_spans": len(sink_spans),
                "sink_requests": sink_reqs,
                "debug_spans": sum(debug_batches),
                "debug_batches": debug_batches,
                "call_survival": call_survival,
                "app_stderr": app_stderr_list[0].strip() if app_stderr_list else "",
                "alloy_error_lines": extract_alloy_error_lines(logs),
                "alloy_logs": logs,
                "alloy_metrics": metrics,
            }
            records.append(rec)
            err_tail = rec["app_stderr"].splitlines()[-1][:140] if rec["app_stderr"] else "无"
            print(
                f"    expected={rec['expected_spans']} sink={rec['sink_spans']} debug={rec['debug_spans']} "
                f"alloy_err_lines={len(rec['alloy_error_lines'])} | app_err={err_tail}",
                flush=True,
            )
        finally:
            remove_container(CONTAINER_NAME)

    # Probe OTLP/HTTP default max_request_body_size boundary
    print("==> [Part A] Probing Alloy OTLP/HTTP default max_request_body_size ...", flush=True)
    http_probes = probe_http_default_limit(sink)
    return {"scenarios": records, "http_probes": http_probes}


def probe_http_default_limit(sink: OtlpJsonSink) -> dict:
    """Empirically probe Alloy OTLP/HTTP default max_request_body_size boundary."""
    sink.clear()
    start_alloy("alloy-default.alloy", experimental=True)
    probes = []
    try:
        # Check common boundaries: 4 MiB, 16 MiB, 20 MiB, 20 MiB + 1 B, 21 MiB, 32 MiB
        sizes = [
            4 * 1024 * 1024,
            16 * 1024 * 1024,
            20 * 1024 * 1024,
            20 * 1024 * 1024 + 1,
            21 * 1024 * 1024,
        ]
        # If 21 MiB succeeds, also probe larger sizes to find the actual ceiling
        first_fail = None
        for size in sizes:
            res = _send_http_probe(size)
            probes.append(res)
            print(f"    HTTP probe {size:,} B -> HTTP {res['http_status']} {res['response'][:120]}", flush=True)
            if res["http_status"] != 200 and first_fail is None:
                first_fail = size

        if first_fail is None:
            for mib in (32, 64, 100):
                res = _send_http_probe(mib * 1024 * 1024)
                probes.append(res)
                print(f"    HTTP probe {mib} MiB -> HTTP {res['http_status']} {res['response'][:120]}", flush=True)
                if res["http_status"] != 200:
                    first_fail = mib * 1024 * 1024
                    break

        time.sleep(0.8)
        logs = get_alloy_logs()
        metrics = get_alloy_metrics_subset()
        return {
            "probes": probes,
            "alloy_error_lines": extract_alloy_error_lines(logs),
            "alloy_logs": logs,
            "alloy_metrics": metrics,
        }
    finally:
        remove_container(CONTAINER_NAME)


def _send_http_probe(size: int) -> dict:
    body = ('{"resourceSpans":[]}' + " " * (size - 20)).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{HTTP_PORT}/v1/traces",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            status, resp_body = resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        status, resp_body = e.code, e.read().decode("utf-8", errors="replace")
    except Exception as e:
        status, resp_body = -1, f"{type(e).__name__}: {e}"
    return {"bytes": size, "http_status": status, "response": resp_body}


# =====================================================================
# Part B: Batch accumulation (README #22)
# =====================================================================

def run_batch_part(sink: OtlpJsonSink, mock_url: str, smoke: bool = False) -> dict:
    if smoke:
        scenarios = [
            ("smoke-oi-10x250k-grpc", "openinference", "grpc", 250, 10, "无（默认）", {}),
        ]
    else:
        scenarios = [
            # Core #22: 10 x 250 KiB prompts over gRPC and HTTP (OpenInference & OpenLLMetry)
            ("oi-10x250k-grpc-default", "openinference", "grpc", 250, 10, "无（默认）", {}),
            ("oi-10x250k-http-default", "openinference", "http", 250, 10, "无（默认）", {}),
            ("ollm-10x250k-grpc-default", "openllmetry", "grpc", 250, 10, "无（默认）", {}),
            ("ollm-20x250k-grpc-default", "openllmetry", "grpc", 250, 20, "无（默认）", {}),
            ("ollm-10x250k-http-default", "openllmetry", "http", 250, 10, "无（默认）", {}),
            # HTTP 20 MiB batch accumulation test (45 x 250 KiB OpenInference ≈ 22.5 MB > 20 MiB)
            ("oi-45x250k-http-default", "openinference", "http", 250, 45, "无（默认，测试 HTTP 20MiB 累积）", {}),
            # Mitigations on Alloy gRPC default config
            (
                "oi-10x250k-grpc-gzip",
                "openinference", "grpc", 250, 10, "gzip 压缩",
                {"OTEL_EXPORTER_OTLP_TRACES_COMPRESSION": "gzip"},
            ),
            (
                "oi-40x100k-grpc-attr100k",
                "openinference", "grpc", 100, 40, "OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT=100000",
                {"OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT": "100000"},
            ),
            (
                "oi-10x250k-grpc-bsp5",
                "openinference", "grpc", 250, 10, "OTEL_BSP_MAX_EXPORT_BATCH_SIZE=5",
                {"OTEL_BSP_MAX_EXPORT_BATCH_SIZE": "5"},
            ),
            (
                "oi-10x250k-grpc-nocontent",
                "openinference", "grpc", 250, 10, "关闭内容记录",
                {"OPENINFERENCE_HIDE_INPUTS": "true", "OPENINFERENCE_HIDE_OUTPUTS": "true"},
            ),
        ]

    records = []
    for scenario_id, stack, protocol, size_kib, calls, mitigation, extra_env in scenarios:
        print(
            f"==> [Part B] {scenario_id} ({stack}, {protocol}, {calls}x{size_kib}KiB, {mitigation}) ...",
            flush=True,
        )
        sink.clear()
        start_alloy("alloy-default.alloy", experimental=True)
        try:
            stack_cfg = BATCH_STACKS[stack]
            exporter_pkg = (
                "opentelemetry-exporter-otlp-proto-grpc"
                if protocol == "grpc"
                else "opentelemetry-exporter-otlp-proto-http"
            )
            endpoint = (
                f"http://127.0.0.1:{GRPC_PORT}"
                if protocol == "grpc"
                else f"http://127.0.0.1:{HTTP_PORT}/v1/traces"
            )
            cmd = [
                "uv", "run", "-q", "--no-project",
                "--with", "anthropic",
                "--with", "opentelemetry-sdk",
                "--with", exporter_pkg,
                "--with", stack_cfg["pkg"],
                "python", str(Path(__file__).resolve()),
                "--worker",
                "--stack", stack,
                "--protocol", protocol,
                "--size-kib", str(size_kib),
                "--calls", str(calls),
                "--mock-url", mock_url,
                "--endpoint", endpoint,
            ]
            env = os.environ.copy()
            for k in (
                "OTEL_BSP_MAX_EXPORT_BATCH_SIZE",
                "OTEL_BSP_SCHEDULE_DELAY",
                "OTEL_BSP_MAX_QUEUE_SIZE",
                "OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT",
                "OTEL_EXPORTER_OTLP_TRACES_COMPRESSION",
                "OTEL_EXPORTER_OTLP_COMPRESSION",
                "TRACELOOP_TRACE_CONTENT",
                "OPENINFERENCE_HIDE_INPUTS",
                "OPENINFERENCE_HIDE_OUTPUTS",
                "ANTHROPIC_OPEN_TELEMETRY",
            ):
                env.pop(k, None)
            env.update(extra_env)

            proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Batch worker failed for {scenario_id} (rc={proc.returncode}):\n"
                    f"STDOUT: {proc.stdout[-1000:]}\nSTDERR: {proc.stderr[-2000:]}"
                )
            worker_out = json.loads(proc.stdout.strip().splitlines()[-1])

            time.sleep(1.5)
            logs = get_alloy_logs()
            metrics = get_alloy_metrics_subset()
            sink_reqs, sink_spans = sink.snapshot()
            debug_batches = parse_alloy_debug_spans(logs)

            in_mem = worker_out["spans"]
            inst_scope = stack_cfg["module"]
            inst_spans = [s for s in in_mem if s["scope"] == inst_scope] or in_mem
            avg_inst_bytes = round(sum(s["attr_bytes"] for s in inst_spans) / max(len(inst_spans), 1))

            rec = {
                "scenario_id": scenario_id,
                "stack": stack,
                "protocol": protocol,
                "size_kib": size_kib,
                "calls": calls,
                "mitigation": mitigation,
                "extra_env": extra_env,
                "ground_truth_tokens": {
                    "in": calls * GROUND_TRUTH_IN_PER_CALL,
                    "out": calls * GROUND_TRUTH_OUT_PER_CALL,
                    "total": calls * (GROUND_TRUTH_IN_PER_CALL + GROUND_TRUTH_OUT_PER_CALL),
                },
                "in_process": {
                    "spans": len(in_mem),
                    "in_tokens": sum(s["in_tokens"] for s in in_mem),
                    "out_tokens": sum(s["out_tokens"] for s in in_mem),
                    "total_tokens": sum(s["in_tokens"] + s["out_tokens"] for s in in_mem),
                    "by_scope": summarize_by_scope(in_mem),
                    "avg_inst_span_attr_bytes": avg_inst_bytes,
                    "total_attr_bytes": sum(s["attr_bytes"] for s in in_mem),
                    "calls_elapsed_s": worker_out["calls_elapsed_s"],
                    "shutdown_elapsed_s": worker_out["shutdown_elapsed_s"],
                    "bsp_config": worker_out["bsp_config"],
                    "versions": worker_out["versions"],
                    "call_error": worker_out["call_error"],
                },
                "alloy": {
                    "sink_spans": len(sink_spans),
                    "debug_spans": sum(debug_batches),
                    "debug_batches": debug_batches,
                    "in_tokens": sum(s["in_tokens"] for s in sink_spans),
                    "out_tokens": sum(s["out_tokens"] for s in sink_spans),
                    "total_tokens": sum(s["in_tokens"] + s["out_tokens"] for s in sink_spans),
                    "by_scope": summarize_by_scope(sink_spans),
                    "error_lines": extract_alloy_error_lines(logs),
                    "metrics": metrics,
                },
                "app_stderr": proc.stderr.strip(),
            }
            records.append(rec)
            err_tail = rec["app_stderr"].splitlines()[-1][:140] if rec["app_stderr"] else "无"
            print(
                f"    in_proc={rec['in_process']['spans']} spans (avg={avg_inst_bytes:,}B) | "
                f"alloy sink={rec['alloy']['sink_spans']} debug={rec['alloy']['debug_spans']} "
                f"err_lines={len(rec['alloy']['error_lines'])} | app_err={err_tail}",
                flush=True,
            )
        finally:
            remove_container(CONTAINER_NAME)

    return {"scenarios": records}


# =====================================================================
# Part C: PROTOCOL.md standard scenarios (#1-#3) passthrough integrity
# =====================================================================

def run_passthrough_part(sink: OtlpJsonSink, mock_urls: dict[str, str]) -> dict:
    from check import STACKS as ANTHROPIC_STACKS, run
    from check_gemini import STACKS as GEMINI_STACKS
    from check_openai import STACKS as OPENAI_STACKS

    os.chdir(REPO_ROOT)
    # Run one clean Alloy instance (default config) and forward all minimum scenarios over OTLP/gRPC
    runs_spec = [
        (
            "anthropic",
            "openllmetry",
            ANTHROPIC_STACKS["openllmetry"],
            mock_urls["anthropic"],
            "create/cache_write,create/cache_read,create_stream/cumulative,create/thinking,create/cache_write_1h",
        ),
        (
            "anthropic",
            "openinference",
            ANTHROPIC_STACKS["openinference"],
            mock_urls["anthropic"],
            "create/cache_write,create/cache_read,create_stream/cumulative,create/thinking,create/cache_write_1h",
        ),
        (
            "openai",
            "openllmetry",
            OPENAI_STACKS["openllmetry"],
            mock_urls["openai"],
            "chat/cached,chat/reasoning,chat_stream_no_usage/cached",
        ),
        (
            "openai",
            "openinference",
            OPENAI_STACKS["openinference"],
            mock_urls["openai"],
            "chat/cached,chat/reasoning,chat_stream_no_usage/cached",
        ),
        (
            "gemini",
            "openinference",
            GEMINI_STACKS["openinference"],
            mock_urls["gemini"],
            "generate/thinking",
        ),
    ]

    records = []
    start_alloy("alloy-default.alloy", experimental=True)
    try:
        for provider_name, stack_name, stack_tuple, mock_url, only_filter in runs_spec:
            print(f"==> [Part C] {provider_name} / {stack_name} ({only_filter}) ...", flush=True)
            sink.clear()
            env_backup = {
                k: os.environ.get(k)
                for k in (
                    "TRACECHECK_OTLP_ENDPOINT",
                    "TRACECHECK_OTLP_PROTOCOL",
                    "TRACECHECK_BATCH",
                    "TRACECHECK_ONLY",
                    "TRACECHECK_PROJECT",
                )
            }
            try:
                os.environ["TRACECHECK_OTLP_ENDPOINT"] = f"http://127.0.0.1:{GRPC_PORT}"
                os.environ["TRACECHECK_OTLP_PROTOCOL"] = "grpc"
                os.environ["TRACECHECK_BATCH"] = "1"
                os.environ["TRACECHECK_ONLY"] = only_filter
                os.environ["TRACECHECK_PROJECT"] = f"alloy-pass-{provider_name}-{stack_name}"

                app_stderr_list: list[str] = []
                results = run(
                    f"{provider_name}-{stack_name}",
                    mock_url,
                    extra_pkgs=["opentelemetry-exporter-otlp-proto-grpc"],
                    stack=stack_tuple,
                    stderr=app_stderr_list,
                )
            finally:
                for k, v in env_backup.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

            time.sleep(1.2)
            _, sink_spans = sink.snapshot()
            sink_by_id = {s["spanId"]: s for s in sink_spans}

            case_rows = []
            for r in results:
                sent_spans = r["spans"]
                matched = []
                attr_mismatches = []
                for sp in sent_spans:
                    sid = sp["id"].lower()
                    got = sink_by_id.get(sid)
                    if got is None:
                        attr_mismatches.append(f"missing span {sid}")
                    else:
                        matched.append(got)
                        if got["token_attrs"] != sp["attributes"]:
                            attr_mismatches.append(
                                f"span {sid} token_attrs differ: sent={sp['attributes']} got={got['token_attrs']}"
                            )
                case_rows.append({
                    "case": r["case"],
                    "scenario": r["scenario"],
                    "error": r["error"],
                    "sent_spans": len(sent_spans),
                    "forwarded_spans": len(matched),
                    "sent_scopes": [s["scope"] for s in sent_spans],
                    "sent_token_attrs": [s["attributes"] for s in sent_spans],
                    "forwarded_token_attrs": [s["token_attrs"] for s in matched],
                    "attr_mismatches": attr_mismatches,
                    "passthrough_exact": (len(sent_spans) == len(matched) and not attr_mismatches),
                })

            all_exact = all(c["passthrough_exact"] for c in case_rows)
            print(
                f"    cases={len(case_rows)} total_sent={sum(c['sent_spans'] for c in case_rows)} "
                f"total_forwarded={sum(c['forwarded_spans'] for c in case_rows)} exact={all_exact}",
                flush=True,
            )
            records.append({
                "provider": provider_name,
                "stack": stack_name,
                "cases": case_rows,
                "app_stderr": app_stderr_list[0].strip() if app_stderr_list else "",
            })

        logs = get_alloy_logs()
        return {
            "runs": records,
            "alloy_error_lines": extract_alloy_error_lines(logs),
        }
    finally:
        remove_container(CONTAINER_NAME)


def get_alloy_image_info() -> dict:
    ver = subprocess.run(
        ["docker", "run", "--rm", "--name", "ind-alloy-info", IMAGE, "--version"],
        capture_output=True, text=True, check=False,
    )
    ins = subprocess.run(
        ["docker", "image", "inspect", IMAGE, "--format", "{{json .RepoDigests}}"],
        capture_output=True, text=True, check=False,
    )
    return {
        "image": IMAGE,
        "version_output": (ver.stdout + ver.stderr).strip(),
        "repo_digests": ins.stdout.strip(),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--stack", choices=list(BATCH_STACKS))
    parser.add_argument("--protocol", choices=["grpc", "http"], default="grpc")
    parser.add_argument("--size-kib", type=int)
    parser.add_argument("--calls", type=int)
    parser.add_argument("--mock-url", type=str)
    parser.add_argument("--endpoint", type=str)
    parser.add_argument(
        "--part",
        choices=["all", "payload", "batch", "passthrough", "smoke"],
        default="all",
    )
    args = parser.parse_args()

    if args.worker:
        run_batch_worker(args)
        return

    import mock_anthropic
    import mock_gemini
    import mock_openai

    # Start local sink and mock servers strictly within 41400-41499
    sink = OtlpJsonSink(SINK_PORT)
    sink.start()

    srv_anthropic = mock_anthropic.serve(MOCK_ANTHROPIC_PORT)
    threading.Thread(target=srv_anthropic.serve_forever, daemon=True).start()
    srv_openai = mock_openai.serve(MOCK_OPENAI_PORT)
    threading.Thread(target=srv_openai.serve_forever, daemon=True).start()
    srv_gemini = mock_gemini.serve(MOCK_GEMINI_PORT)
    threading.Thread(target=srv_gemini.serve_forever, daemon=True).start()

    mock_urls = {
        "anthropic": f"http://127.0.0.1:{MOCK_ANTHROPIC_PORT}",
        "openai": f"http://127.0.0.1:{MOCK_OPENAI_PORT}",
        "gemini": f"http://127.0.0.1:{MOCK_GEMINI_PORT}",
    }

    output: dict = {"alloy_info": get_alloy_image_info()}
    try:
        if args.part == "smoke":
            output["payload"] = run_payload_part(sink, mock_urls["anthropic"], smoke=True)
            output["batch"] = run_batch_part(sink, mock_urls["anthropic"], smoke=True)
            out_path = HERE / "raw_results_smoke.json"
        else:
            if args.part in ("all", "payload"):
                output["payload"] = run_payload_part(sink, mock_urls["anthropic"], smoke=False)
            if args.part in ("all", "batch"):
                output["batch"] = run_batch_part(sink, mock_urls["anthropic"], smoke=False)
            if args.part in ("all", "passthrough"):
                output["passthrough"] = run_passthrough_part(sink, mock_urls)
            out_path = HERE / (
                "raw_results.json" if args.part == "all" else f"raw_results_{args.part}.json"
            )

        out_path.write_text(json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nSaved raw results to {out_path}", flush=True)
    finally:
        remove_container(CONTAINER_NAME)
        sink.shutdown()
        for srv in (srv_anthropic, srv_openai, srv_gemini):
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    main()
