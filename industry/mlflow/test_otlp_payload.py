"""Test MLflow OTLP receiver limits: gRPC support, required headers, large single span (8 MB),
batch accumulation (10x250 KiB and 40x250 KiB), and outer-span duplicate aggregation.

Usage:
    uv run --no-project --with mlflow python industry/mlflow/test_otlp_payload.py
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
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))

MLFLOW_URI = os.environ.get("MLFLOW_TRACKING_URI", "http://127.0.0.1:41100")
OTLP_ENDPOINT = f"{MLFLOW_URI}/v1/traces"
PORT_ANTHROPIC = 41114

ENGLISH_UNIT = (
    "In a production observability pipeline, normal application requests carry moderate "
    "context windows, system instructions, retrieved passages, and conversation history. "
)


def make_prompt(size_kib: int, call_idx: int) -> str:
    target_bytes = size_kib * 1024
    prefix = f"[Request {call_idx:03d}] Please summarize the following technical notes:\n"
    repeats = (target_bytes // len(ENGLISH_UNIT)) + 2
    return (prefix + (ENGLISH_UNIT * repeats))[:target_bytes]


def run_batch_worker(args: argparse.Namespace) -> None:
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    in_mem = InMemorySpanExporter()
    provider = TracerProvider(resource=Resource.create({"service.name": f"mlflow-batch-{args.stack}"}))
    provider.add_span_processor(SimpleSpanProcessor(in_mem))

    if args.protocol == "grpc":
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

        exp = OTLPSpanExporter(
            endpoint=args.endpoint,
            insecure=True,
            headers=(("x-mlflow-experiment-id", args.exp_id),),
        )
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exp = OTLPSpanExporter(
            endpoint=args.endpoint,
            headers={"x-mlflow-experiment-id": args.exp_id},
        )

    provider.add_span_processor(BatchSpanProcessor(exp) if args.batch else SimpleSpanProcessor(exp))
    trace.set_tracer_provider(provider)

    if args.stack == "openinference":
        from openinference.instrumentation.anthropic import AnthropicInstrumentor

        AnthropicInstrumentor().instrument(tracer_provider=provider)
    else:
        from opentelemetry.instrumentation.anthropic import AnthropicInstrumentor

        AnthropicInstrumentor().instrument(tracer_provider=provider)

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
    shut_s = time.monotonic() - t1

    spans = in_mem.get_finished_spans()
    out = {
        "sent_spans": len(spans),
        "span_ids": [format(s.context.span_id, "016x") for s in spans],
        "total_attr_bytes": sum(sum(len(str(v).encode()) for v in (s.attributes or {}).values()) for s in spans),
        "max_span_attr_bytes": max(
            (sum(len(str(v).encode()) for v in (s.attributes or {}).values()) for s in spans),
            default=0,
        ),
        "calls_s": round(calls_s, 3),
        "shutdown_s": round(shut_s, 3),
    }
    print(json.dumps(out))


def test_missing_header() -> dict:
    req = urllib.request.Request(
        OTLP_ENDPOINT,
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return {"status": resp.status, "body": resp.read().decode("utf-8", errors="replace")}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "body": e.read().decode("utf-8", errors="replace")}


def run_payload_8m(client, mock_url: str, stack_name: str, batch: bool, protocol: str = "http") -> dict:
    import check

    exp_id = client.create_experiment(f"payload-8m-{stack_name}-{protocol}-b{int(batch)}-{int(time.time()*1000)}")
    old_env = {}
    new_env = {
        "TRACECHECK_OTLP_ENDPOINT": MLFLOW_URI if protocol == "grpc" else OTLP_ENDPOINT,
        "TRACECHECK_OTLP_PROTOCOL": protocol,
        "OTEL_EXPORTER_OTLP_TRACES_HEADERS": f"x-mlflow-experiment-id={exp_id}",
        "TRACECHECK_ONLY": "payload/text_8m",
        "TRACECHECK_BATCH": "1" if batch else "0",
    }
    for k, v in new_env.items():
        if k in os.environ:
            old_env[k] = os.environ[k]
        os.environ[k] = v

    extra_pkg = (
        "opentelemetry-exporter-otlp-proto-grpc"
        if protocol == "grpc"
        else "opentelemetry-exporter-otlp-proto-http"
    )
    inst, pkgs, _ = check.STACKS[stack_name]
    stack_tuple = (inst, pkgs, "payload")
    stderr_buf: list[str] = []
    t0 = time.monotonic()
    err = None
    sent = []
    try:
        sent = check.run(stack_name, mock_url, extra_pkgs=[extra_pkg], stack=stack_tuple, stderr=stderr_buf)
    except Exception as e:
        err = str(e)
    finally:
        for k in new_env:
            if k in old_env:
                os.environ[k] = old_env[k]
            else:
                os.environ.pop(k, None)
    elapsed = round(time.monotonic() - t0, 3)

    time.sleep(0.5)
    traces = client.search_traces(locations=[exp_id], max_results=50)
    sent_spans = sent[0]["spans"] if sent else []
    stored_spans = [sp for t in traces for sp in t.data.spans]
    max_stored_input_len = 0
    max_stored_attr_len = 0
    stored_in_tok = 0
    stored_out_tok = 0
    stored_cost = 0.0
    for t in traces:
        tu = t.info.token_usage or {}
        stored_in_tok += tu.get("input_tokens", 0) or 0
        stored_out_tok += tu.get("output_tokens", 0) or 0
        for sp in t.data.spans:
            attrs = dict(sp.attributes or {})
            if attrs.get("mlflow.llm.cost"):
                stored_cost += float(attrs["mlflow.llm.cost"].get("total_cost", 0.0))
            if "mlflow.spanInputs" in attrs:
                max_stored_input_len = max(max_stored_input_len, len(str(attrs["mlflow.spanInputs"])))
            for v in attrs.values():
                max_stored_attr_len = max(max_stored_attr_len, len(str(v)))

    return {
        "test": f"payload_8m_{stack_name}_{protocol}_{'batch' if batch else 'simple'}",
        "stack": stack_name,
        "protocol": protocol,
        "batch": batch,
        "elapsed_s": elapsed,
        "run_error": err,
        "stderr": (stderr_buf[0].strip()[-1000:] if stderr_buf and stderr_buf[0] else ""),
        "sent_spans": len(sent_spans),
        "sent_max_attr": max((s["max_attr"][0] for s in sent_spans), default=0),
        "sent_max_span_bytes": max((s["attr_bytes"] for s in sent_spans), default=0),
        "stored_traces": len(traces),
        "stored_spans": len(stored_spans),
        "stored_in_tokens": stored_in_tok,
        "stored_out_tokens": stored_out_tok,
        "stored_cost": round(stored_cost, 9),
        "max_stored_spanInputs_len": max_stored_input_len,
        "max_stored_single_attr_len": max_stored_attr_len,
    }


def run_batch_case(
    client, mock_url: str, stack_name: str, size_kib: int, calls: int, protocol: str = "http"
) -> dict:
    exp_id = client.create_experiment(
        f"batch-{stack_name}-{protocol}-{calls}x{size_kib}k-{int(time.time()*1000)}"
    )
    inst_pkg = (
        "openinference-instrumentation-anthropic"
        if stack_name == "openinference"
        else "opentelemetry-instrumentation-anthropic"
    )
    exp_pkg = (
        "opentelemetry-exporter-otlp-proto-grpc"
        if protocol == "grpc"
        else "opentelemetry-exporter-otlp-proto-http"
    )
    cmd = [
        "uv", "run", "-q", "--no-project",
        "--with", "anthropic",
        "--with", "opentelemetry-sdk",
        "--with", inst_pkg,
        "--with", exp_pkg,
        "python", str(Path(__file__).resolve()),
        "--worker",
        "--stack", stack_name,
        "--size-kib", str(size_kib),
        "--calls", str(calls),
        "--mock-url", mock_url,
        "--endpoint", MLFLOW_URI if protocol == "grpc" else OTLP_ENDPOINT,
        "--exp-id", exp_id,
        "--protocol", protocol,
        "--batch",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"batch worker failed:\n{proc.stderr[-1500:]}")
    wout = json.loads(proc.stdout.strip().splitlines()[-1])

    time.sleep(0.6)
    traces = client.search_traces(locations=[exp_id], max_results=100)
    stored_spans = [sp for t in traces for sp in t.data.spans]
    stored_in = sum((t.info.token_usage or {}).get("input_tokens", 0) or 0 for t in traces)
    stored_out = sum((t.info.token_usage or {}).get("output_tokens", 0) or 0 for t in traces)
    return {
        "test": f"batch_{stack_name}_{protocol}_{calls}x{size_kib}k",
        "stack": stack_name,
        "protocol": protocol,
        "size_kib": size_kib,
        "calls": calls,
        "sent_spans": wout["sent_spans"],
        "total_attr_bytes": wout["total_attr_bytes"],
        "max_span_attr_bytes": wout["max_span_attr_bytes"],
        "calls_s": wout["calls_s"],
        "shutdown_s": wout["shutdown_s"],
        "stored_traces": len(traces),
        "stored_spans": len(stored_spans),
        "stored_in_tokens": stored_in,
        "stored_out_tokens": stored_out,
        "stderr": proc.stderr.strip()[-1000:],
    }


def run_outer_span_dup_test(client, mock_url: str) -> dict:
    """Verify whether MLflow deduplicates duplicate sibling LLM spans within the same trace."""
    import check

    exp_id = client.create_experiment(f"outer-span-dup-{int(time.time()*1000)}")
    old_env = {}
    new_env = {
        "TRACECHECK_OTLP_ENDPOINT": OTLP_ENDPOINT,
        "OTEL_EXPORTER_OTLP_TRACES_HEADERS": f"x-mlflow-experiment-id={exp_id}",
        "TRACECHECK_ONLY": "create/cache_read",
        "TRACECHECK_OUTER_SPAN": "1",
        "TRACECHECK_BATCH": "0",
    }
    for k, v in new_env.items():
        if k in os.environ:
            old_env[k] = os.environ[k]
        os.environ[k] = v
    try:
        check.run(
            "openllmetry",
            mock_url,
            extra_pkgs=["opentelemetry-exporter-otlp-proto-http"],
            stack=check.STACKS["openllmetry"],
        )
    finally:
        for k in new_env:
            if k in old_env:
                os.environ[k] = old_env[k]
            else:
                os.environ.pop(k, None)
    time.sleep(0.4)
    traces = client.search_traces(locations=[exp_id], max_results=20)
    out_traces = []
    for t in traces:
        out_traces.append({
            "trace_id": t.info.trace_id,
            "token_usage": t.info.token_usage,
            "trace_cost": t.info.trace_metadata.get("mlflow.trace.cost"),
            "spans": [
                {
                    "name": sp.name,
                    "parent_id": sp.parent_id,
                    "span_type": sp.span_type,
                    "token_usage": sp.attributes.get("mlflow.chat.tokenUsage"),
                    "cost": sp.attributes.get("mlflow.llm.cost"),
                }
                for sp in t.data.spans
            ],
        })
    return {"test": "outer_span_same_trace_dup", "trace_count": len(out_traces), "traces": out_traces}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--stack")
    parser.add_argument("--size-kib", type=int)
    parser.add_argument("--calls", type=int)
    parser.add_argument("--mock-url")
    parser.add_argument("--endpoint")
    parser.add_argument("--exp-id")
    parser.add_argument("--protocol", default="http")
    parser.add_argument("--batch", action="store_true")
    args = parser.parse_args()

    if args.worker:
        run_batch_worker(args)
        return

    import mlflow
    from mlflow import MlflowClient
    import mock_anthropic

    os.chdir(REPO_ROOT)
    mlflow.set_tracking_uri(MLFLOW_URI)
    client = MlflowClient(tracking_uri=MLFLOW_URI)

    server = mock_anthropic.serve(PORT_ANTHROPIC)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    mock_url = f"http://127.0.0.1:{PORT_ANTHROPIC}"

    results = {}

    print("1) Missing x-mlflow-experiment-id header ...", flush=True)
    results["missing_header"] = test_missing_header()
    print("  ->", results["missing_header"], flush=True)

    print("2) Outer span + OpenLLMetry sibling duplicate in single trace ...", flush=True)
    results["outer_span_dup"] = run_outer_span_dup_test(client, mock_url)
    print("  ->", json.dumps(results["outer_span_dup"], ensure_ascii=False)[:400], flush=True)

    payload_cases = [
        ("openinference", False, "http"),
        ("openinference", True, "http"),
        ("openllmetry", False, "http"),
        ("openllmetry", True, "http"),
        ("openinference", False, "grpc"),
    ]
    results["payload_8m"] = []
    for st, batch, proto in payload_cases:
        print(f"3) payload/text_8m {st} {proto} batch={batch} ...", flush=True)
        r = run_payload_8m(client, mock_url, st, batch, proto)
        results["payload_8m"].append(r)
        print(
            f"  -> sent={r['sent_spans']} stored={r['stored_traces']}t/{r['stored_spans']}s "
            f"max_in_len={r['max_stored_spanInputs_len']} err={r['stderr'][-160:]!r}",
            flush=True,
        )

    batch_cases = [
        ("openinference", 250, 10, "http"),
        ("openllmetry", 250, 10, "http"),
        ("openinference", 250, 40, "http"),
        ("openinference", 250, 10, "grpc"),
    ]
    results["batch"] = []
    for st, sk, n, proto in batch_cases:
        print(f"4) batch {st} {proto} {n}x{sk}KiB ...", flush=True)
        r = run_batch_case(client, mock_url, st, sk, n, proto)
        results["batch"].append(r)
        print(
            f"  -> sent={r['sent_spans']} ({r['total_attr_bytes']:,}B) stored={r['stored_traces']}t/{r['stored_spans']}s "
            f"tok_in={r['stored_in_tokens']} err={r['stderr'][-160:]!r}",
            flush=True,
        )

    out_path = HERE / "raw_otlp_payload.json"
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved to {out_path}")
    server.shutdown()


if __name__ == "__main__":
    main()
