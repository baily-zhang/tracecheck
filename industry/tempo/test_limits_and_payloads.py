"""Test Tempo 3.1.1 default OTLP receive limits (gRPC & HTTP), batch accumulation,
max_attribute_bytes truncation, and max_bytes_per_trace enforcement.

Covers PROTOCOL.md item 4:
  - payload/text_8m (and payload/text_2m) over gRPC and HTTP, Simple and Batch processors
  - Batch of 10 x 250 KiB prompts with BatchSpanProcessor over gRPC and HTTP
  - Exact boundary probes for gRPC, HTTP, and max_bytes_per_trace (5,000,000 B)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))
os.chdir(REPO_ROOT)

import check
import mock_anthropic

TEMPO_API = "http://127.0.0.1:41320"
TEMPO_GRPC = "http://127.0.0.1:41317"
TEMPO_HTTP = "http://127.0.0.1:41318/v1/traces"
PORT_ANTHROPIC = 41355

PAYLOAD_STACKS = {
    "openllmetry": (["openllmetry.anthropic"], ["opentelemetry-instrumentation-anthropic"], "payload"),
    "openinference": (["openinference.anthropic"], ["openinference-instrumentation-anthropic"], "payload"),
}


def fetch_trace_spans(trace_id: str, retries: int = 8, delay: float = 0.4) -> list[dict]:
    url = f"{TEMPO_API}/api/traces/{trace_id}"
    for _ in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            spans = []
            for b in data.get("batches", []):
                for ss in b.get("scopeSpans", []):
                    for s in ss.get("spans", []):
                        spans.append(s)
            if spans:
                return spans
        except Exception:
            pass
        time.sleep(delay)
    return []


def extract_errors(stderr: str) -> str:
    lines = [
        l.strip() for l in stderr.splitlines()
        if re.search(r"export|Failed|status|413|400|exceed|too large|RESOURCE_EXHAUSTED|Error|Exception", l, re.I)
    ]
    uniq = []
    for l in lines:
        if l not in uniq:
            uniq.append(l)
    return " | ".join(uniq)[:400]


def test_single_large_payloads(base_url: str) -> list[dict]:
    print("=== PART A: Large payload cases (payload/text_2m, payload/text_8m) ===", flush=True)
    rows = []
    for proto in ("grpc", "http"):
        os.environ["TRACECHECK_OTLP_PROTOCOL"] = proto
        os.environ["TRACECHECK_OTLP_ENDPOINT"] = TEMPO_GRPC if proto == "grpc" else TEMPO_HTTP
        extra = [f"opentelemetry-exporter-otlp-proto-{proto}"]
        for stack_name, stack_tuple in PAYLOAD_STACKS.items():
            for proc in ("simple", "batch"):
                os.environ["TRACECHECK_BATCH"] = "1" if proc == "batch" else "0"
                for case_id in ("payload/text_2m", "payload/text_8m"):
                    os.environ["TRACECHECK_ONLY"] = case_id
                    os.environ["TRACECHECK_PROJECT"] = f"tempo-pay-{proto}-{stack_name}-{proc}"
                    err_buf: list[str] = []
                    t0 = time.monotonic()
                    res = check.run(stack_name, base_url, extra_pkgs=extra, stack=stack_tuple, stderr=err_buf)
                    elapsed = round(time.monotonic() - t0, 2)
                    sent_spans = [s for r in res for s in r["spans"]]
                    trace_ids = sorted({s["trace"] for s in sent_spans})
                    stored_spans = 0
                    max_stored_attr = 0
                    for tid in trace_ids:
                        tsp = fetch_trace_spans(tid)
                        stored_spans += len(tsp)
                        for s in tsp:
                            for a in s.get("attributes", []):
                                sv = a.get("value", {}).get("stringValue")
                                if isinstance(sv, str):
                                    max_stored_attr = max(max_stored_attr, len(sv.encode("utf-8")))
                    row = {
                        "proto": proto,
                        "stack": stack_name,
                        "processor": proc,
                        "case": case_id,
                        "sent_spans": len(sent_spans),
                        "stored_spans": stored_spans,
                        "sent_max_attr": max((s["max_attr"][0] for s in sent_spans), default=0),
                        "stored_max_attr_bytes": max_stored_attr,
                        "elapsed_s": elapsed,
                        "exporter_error": extract_errors(err_buf[0] if err_buf else ""),
                    }
                    rows.append(row)
                    print(
                        f"  {proto:4s} {stack_name:13s} {proc:6s} {case_id:15s}: "
                        f"stored={stored_spans}/{len(sent_spans)} maxAttrSent={row['sent_max_attr']} "
                        f"maxAttrStored={max_stored_attr} t={elapsed}s err={row['exporter_error'][:100]}",
                        flush=True,
                    )
    return rows


BATCH_WORKER_CODE = r'''
import importlib, json, os, sys, time
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

proto, endpoint, mock_url, stack_name, calls_s, size_kib_s = sys.argv[1:7]
calls, size_kib = int(calls_s), int(size_kib_s)

if proto == "grpc":
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    otlp = OTLPSpanExporter(endpoint=endpoint, insecure=True)
else:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    otlp = OTLPSpanExporter(endpoint=endpoint)

in_mem = InMemorySpanExporter()
provider = TracerProvider(resource=Resource.create({"service.name": f"tempo-batch-{proto}-{stack_name}"}))
provider.add_span_processor(SimpleSpanProcessor(in_mem))
provider.add_span_processor(BatchSpanProcessor(otlp))
trace.set_tracer_provider(provider)

if stack_name == "openinference":
    from openinference.instrumentation.anthropic import AnthropicInstrumentor
    AnthropicInstrumentor().instrument(tracer_provider=provider)
else:
    from opentelemetry.instrumentation.anthropic import AnthropicInstrumentor
    AnthropicInstrumentor().instrument(tracer_provider=provider)

import anthropic
client = anthropic.Anthropic(api_key="test-key", base_url=mock_url)
unit = "In a production observability pipeline, normal application requests carry moderate context windows and history. "
target = size_kib * 1024
for i in range(calls):
    prompt = (f"[Req {i+1:03d}] " + unit * (target // len(unit) + 2))[:target]
    client.messages.create(
        model="claude-sonnet-4-5",
        max_tokens=200,
        system="You are a helpful assistant.",
        messages=[{"role": "user", "content": prompt}],
        extra_headers={"x-tracecheck-scenario": "cache_read"},
    )
provider.shutdown()
spans = in_mem.get_finished_spans()
print(json.dumps({
    "sent_spans": len(spans),
    "trace_ids": sorted({format(s.context.trace_id, "032x") for s in spans}),
}))
'''


def test_batch_accumulation(base_url: str) -> list[dict]:
    print("=== PART B: Batch accumulation (10 x 250 KiB with BatchSpanProcessor) ===", flush=True)
    rows = []
    for proto in ("grpc", "http"):
        endpoint = TEMPO_GRPC if proto == "grpc" else TEMPO_HTTP
        exp_pkg = f"opentelemetry-exporter-otlp-proto-{proto}"
        for stack_name, inst_pkg in (
            ("openinference", "openinference-instrumentation-anthropic"),
            ("openllmetry", "opentelemetry-instrumentation-anthropic"),
        ):
            cmd = [
                "uv", "run", "-q", "--no-project",
                "--with", "anthropic",
                "--with", "opentelemetry-sdk",
                "--with", exp_pkg,
                "--with", inst_pkg,
                "python", "-c", BATCH_WORKER_CODE,
                proto, endpoint, base_url, stack_name, "10", "250",
            ]
            t0 = time.monotonic()
            proc = subprocess.run(cmd, capture_output=True, text=True)
            elapsed = round(time.monotonic() - t0, 2)
            if proc.returncode != 0:
                rows.append({"proto": proto, "stack": stack_name, "error": proc.stderr[-500:]})
                continue
            info = json.loads(proc.stdout.strip().splitlines()[-1])
            stored = 0
            for tid in info["trace_ids"]:
                stored += len(fetch_trace_spans(tid, retries=5, delay=0.3))
            row = {
                "proto": proto,
                "stack": stack_name,
                "calls": 10,
                "size_kib": 250,
                "sent_spans": info["sent_spans"],
                "stored_spans": stored,
                "elapsed_s": elapsed,
                "exporter_error": extract_errors(proc.stderr),
            }
            rows.append(row)
            print(
                f"  {proto:4s} {stack_name:13s} 10x250KiB: stored={stored}/{info['sent_spans']} "
                f"t={elapsed}s err={row['exporter_error'][:120]}",
                flush=True,
            )
    return rows


PROBE_WORKER_CODE = r'''
import json, sys, time, urllib.request
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

mode = sys.argv[1]

def send_one(proto, endpoint, attrs_dict):
    if proto == "grpc":
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        exp = OTLPSpanExporter(endpoint=endpoint, insecure=True)
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        exp = OTLPSpanExporter(endpoint=endpoint)
    tp = TracerProvider(resource=Resource.create({"service.name": f"probe-{mode}"}))
    tp.add_span_processor(SimpleSpanProcessor(exp))
    tracer = tp.get_tracer("probe")
    with tracer.start_as_current_span("probe_span") as sp:
        for k, v in attrs_dict.items():
            sp.set_attribute(k, v)
        tid = format(sp.get_span_context().trace_id, "032x")
    tp.shutdown()
    return tid

if mode == "grpc_boundary":
    # Test gRPC single span sizes around 4 MiB: 3.9 MiB vs 4.1 MiB
    out = {}
    for label, nbytes in [("3.9MiB", 3_900_000), ("4.1MiB", 4_250_000)]:
        tid = send_one("grpc", sys.argv[2], {"big": "x" * nbytes})
        out[label] = tid
    print(json.dumps(out))
elif mode == "http_boundary":
    # Test HTTP single span sizes: 19 MiB vs 21 MiB (raw OTLP HTTP POST to check exact 20 MiB limit)
    out = {}
    for label, nbytes in [("19MiB", 19_000_000), ("21MiB", 21_500_000)]:
        tid = send_one("http", sys.argv[2], {"big": "x" * nbytes})
        out[label] = tid
    print(json.dumps(out))
elif mode == "trace_5mb_many_attrs":
    # Bypass max_attribute_bytes (2048) by sending 3000 attributes x 2000 bytes (~6 MB) in ONE trace over HTTP
    # Wait: OTel SDK default attribute_count_limit is 128! Override SpanLimits to allow 4000 attrs.
    from opentelemetry.sdk.trace import SpanLimits
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    out = {}
    for label, n_attrs in [("3MB_1500x2000", 1500), ("6MB_3000x2000", 3000)]:
        exp = OTLPSpanExporter(endpoint=sys.argv[2])
        limits = SpanLimits(max_attributes=5000, max_attribute_length=4096)
        tp = TracerProvider(resource=Resource.create({"service.name": f"probe-5mb-{label}"}), span_limits=limits)
        tp.add_span_processor(SimpleSpanProcessor(exp))
        tracer = tp.get_tracer("probe")
        with tracer.start_as_current_span("many_attrs_span") as sp:
            for i in range(n_attrs):
                sp.set_attribute(f"k_{i:04d}", "a" * 2000)
            tid = format(sp.get_span_context().trace_id, "032x")
        tp.shutdown()
        out[label] = tid
    print(json.dumps(out))
'''


def test_exact_boundaries() -> dict:
    print("=== PART C: Exact boundary probes (gRPC 4 MiB, HTTP 20 MiB, max_bytes_per_trace 5 MB) ===", flush=True)
    res = {}
    for mode, proto, endpoint in (
        ("grpc_boundary", "grpc", TEMPO_GRPC),
        ("http_boundary", "http", TEMPO_HTTP),
        ("trace_5mb_many_attrs", "http", TEMPO_HTTP),
    ):
        cmd = [
            "uv", "run", "-q", "--no-project",
            "--with", "opentelemetry-sdk",
            "--with", f"opentelemetry-exporter-otlp-proto-{proto}",
            "python", "-c", PROBE_WORKER_CODE, mode, endpoint,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        info = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.returncode == 0 else {}
        checked = {}
        for label, tid in info.items():
            spans = fetch_trace_spans(tid, retries=6, delay=0.4)
            checked[label] = {"trace_id": tid, "stored_spans": len(spans)}
        res[mode] = {
            "cases": checked,
            "stderr": extract_errors(proc.stderr),
        }
        print(f"  {mode}: {checked} | err={res[mode]['stderr'][:160]}", flush=True)

    # Also test exact HTTP raw body size around 20 MiB (20,971,520 B vs 20,971,521 B)
    http_raw = {}
    for label, sz in [("20MiB_exact", 20 * 1024 * 1024), ("20MiB_plus_1", 20 * 1024 * 1024 + 1)]:
        # Send invalid/dummy protobuf of exact length to see if HTTP size limit triggers 400 body too large vs protobuf parse error
        req = urllib.request.Request(
            TEMPO_HTTP,
            data=b"\x00" * sz,
            headers={"Content-Type": "application/x-protobuf"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                http_raw[label] = {"status": resp.status, "body": resp.read().decode("utf-8", errors="replace")[:200]}
        except urllib.error.HTTPError as e:
            http_raw[label] = {"status": e.code, "body": e.read().decode("utf-8", errors="replace")[:200]}
        except Exception as e:
            http_raw[label] = {"status": 0, "body": f"{type(e).__name__}: {e}"}
    res["http_raw_20mib_probe"] = http_raw
    print(f"  http_raw_20mib_probe: {http_raw}", flush=True)
    return res


def main() -> None:
    srv = mock_anthropic.serve(PORT_ANTHROPIC)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{PORT_ANTHROPIC}"

    out = {
        "large_payloads": test_single_large_payloads(base_url),
        "batch_10x250kib": test_batch_accumulation(base_url),
        "boundaries": test_exact_boundaries(),
    }
    out_path = HERE / "raw_limits_results.json"
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print(f"Saved {out_path}")


if __name__ == "__main__":
    main()
