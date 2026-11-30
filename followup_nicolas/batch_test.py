"""Task B: Batch accumulation of normal-sized prompts exceeding Collector's 4 MiB gRPC limit.

Tests whether N sequential normal-sized LLM calls (each prompt S KiB of English text)
in a single process using BatchSpanProcessor (OTel SDK defaults) + OTLP/gRPC exporter
accumulate past OTel Collector's default 4 MiB gRPC limit and cause batch loss.

Also evaluates two mitigations:
  (a) Smaller OTEL_BSP_MAX_EXPORT_BATCH_SIZE (e.g., 5)
  (b) Disabling prompt/response content capture:
      - OpenLLMetry: TRACELOOP_TRACE_CONTENT=false
      - OpenInference: OPENINFERENCE_HIDE_INPUTS=true & OPENINFERENCE_HIDE_OUTPUTS=true

Usage:
    python3 followup_nicolas/batch_test.py
    python3 followup_nicolas/batch_test.py --smoke
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
CONFIG_PATH = HERE / "collector-config.yaml"
RAW_OUT_PATH = HERE / "raw_results_b.json"

IMAGE = "otel/opentelemetry-collector-contrib:0.166.0"
GRPC_PORT = 34317
CONTAINER_NAME = "nicolas-collector"

STACKS = {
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

COMMON_PKGS = [
    "anthropic",
    "opentelemetry-sdk",
    "opentelemetry-exporter-otlp-proto-grpc",
]

# Ground truth for mock_anthropic.SCENARIOS["cache_read"]:
# input = 41 + 13 + 1900 = 1954, output = 123, total = 2077
GROUND_TRUTH_IN_PER_CALL = 1954
GROUND_TRUTH_OUT_PER_CALL = 123

ENGLISH_UNIT = (
    "In a production observability pipeline, normal application requests carry moderate "
    "context windows, system instructions, retrieved passages, and conversation history. "
)


def make_prompt(size_kib: int, call_idx: int) -> str:
    """Build an English prompt of exact length size_kib * 1024 bytes."""
    target_bytes = size_kib * 1024
    prefix = f"[Request {call_idx:03d}] Please summarize the following technical notes:\n"
    repeats = (target_bytes // len(ENGLISH_UNIT)) + 2
    text = prefix + (ENGLISH_UNIT * repeats)
    return text[:target_bytes]


def span_tokens_from_dict(attrs: dict) -> tuple[int, int]:
    """Extract (input_tokens, output_tokens) from OpenInference or OTel GenAI attrs."""
    if any(k.startswith("llm.") for k in attrs):
        return (
            int(attrs.get("llm.token_count.prompt", 0) or 0),
            int(attrs.get("llm.token_count.completion", 0) or 0),
        )
    return (
        int(attrs.get("gen_ai.usage.input_tokens", 0) or 0),
        int(attrs.get("gen_ai.usage.output_tokens", 0) or 0),
    )


def run_worker(args: argparse.Namespace) -> None:
    """Worker entry point: runs inside an isolated uv environment for one stack."""
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    stack_cfg = STACKS[args.stack]
    in_mem = InMemorySpanExporter()
    resource = Resource.create({"service.name": f"nicolas-batch-{args.stack}"})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(SimpleSpanProcessor(in_mem))

    otlp_exporter = OTLPSpanExporter(endpoint=args.endpoint, insecure=True)
    # Use OTel SDK default BatchSpanProcessor parameters (honors OTEL_BSP_* env vars).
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

    versions = {}
    for pkg in COMMON_PKGS + [stack_cfg["pkg"], "grpcio"]:
        try:
            versions[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            versions[pkg] = None

    bsp_config = {
        "max_queue_size": getattr(bsp, "_max_queue_size", None),
        "schedule_delay_millis": getattr(bsp, "_schedule_delay_millis", getattr(bsp, "_schedule_delay", None)),
        "max_export_batch_size": getattr(bsp, "_max_export_batch_size", None),
        "export_timeout_millis": getattr(bsp, "_export_timeout_millis", None),
        "compression": str(getattr(otlp_exporter, "_compression", None)),
    }

    payload = {
        "stack": args.stack,
        "size_kib": args.size_kib,
        "prompt_bytes": args.size_kib * 1024,
        "calls": args.calls,
        "call_error": call_error,
        "calls_elapsed_s": round(calls_elapsed_s, 3),
        "shutdown_elapsed_s": round(shutdown_elapsed_s, 3),
        "bsp_config": bsp_config,
        "versions": versions,
        "spans": spans_out,
    }
    print(json.dumps(payload, ensure_ascii=False))


def wait_port(host: str, port: int, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            if s.connect_ex((host, port)) == 0:
                return
        time.sleep(0.2)
    raise TimeoutError(f"Port {host}:{port} did not become ready within {timeout}s")


def remove_container(name: str) -> None:
    subprocess.run(
        ["docker", "rm", "-f", name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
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
    return None


def parse_file_spans(jsonl_path: Path) -> list[dict]:
    """Parse spans and token counts from Collector file exporter JSONL."""
    if not jsonl_path.exists():
        return []
    received: list[dict] = []
    with jsonl_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            for rs in obj.get("resourceSpans", []):
                for ss in rs.get("scopeSpans", []):
                    scope_name = (ss.get("scope") or {}).get("name", "")
                    for sp in ss.get("spans", []):
                        attrs = {}
                        for kv in sp.get("attributes", []):
                            k = kv.get("key", "")
                            if "token" in k:
                                attrs[k] = parse_otlp_attr_value(kv.get("value", {}))
                        in_tok, out_tok = span_tokens_from_dict(attrs)
                        received.append({
                            "spanId": sp.get("spanId", "").lower(),
                            "traceId": sp.get("traceId", "").lower(),
                            "name": sp.get("name", ""),
                            "scope": scope_name,
                            "in_tokens": in_tok,
                            "out_tokens": out_tok,
                            "has_usage": bool(attrs),
                        })
    return received


def parse_debug_log_batches(logs: str) -> list[int]:
    """Return list of span counts per batch printed by Collector debug exporter."""
    return [int(m.group(1)) for m in re.finditer(r'"spans"\s*:\s*(\d+)', logs)]


def extract_collector_errors(logs: str) -> list[str]:
    out = []
    for line in logs.splitlines():
        if re.search(r"\b(error|warn|failed|resourceexhausted|too large|exceed|status)\b", line, re.I):
            if "\tinfo\t" in line and not re.search(r"error|failed|exceed|too large|exhausted", line, re.I):
                continue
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


def run_scenario(
    scenario_id: str,
    stack: str,
    size_kib: int,
    calls: int,
    mitigation: str,
    extra_env: dict[str, str],
    mock_url: str,
) -> dict:
    data_dir = Path(tempfile.mkdtemp(prefix=f"nicolas-{scenario_id}-"))
    os.chmod(data_dir, 0o777)
    remove_container(CONTAINER_NAME)

    try:
        subprocess.run(
            [
                "docker", "run", "-d",
                "--name", CONTAINER_NAME,
                "-p", f"127.0.0.1:{GRPC_PORT}:4317",
                "-v", f"{CONFIG_PATH}:/etc/otelcol-contrib/config.yaml:ro",
                "-v", f"{data_dir}:/data",
                IMAGE,
                "--config=/etc/otelcol-contrib/config.yaml",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        wait_port("127.0.0.1", GRPC_PORT)
        time.sleep(1.0)

        stack_cfg = STACKS[stack]
        cmd = ["uv", "run", "-q", "--no-project"]
        for pkg in COMMON_PKGS + [stack_cfg["pkg"]]:
            cmd += ["--with", pkg]
        cmd += [
            "python",
            str(Path(__file__).resolve()),
            "--worker",
            "--stack", stack,
            "--size-kib", str(size_kib),
            "--calls", str(calls),
            "--mock-url", mock_url,
            "--endpoint", f"http://127.0.0.1:{GRPC_PORT}",
        ]

        env = os.environ.copy()
        # Ensure clean baseline of relevant env vars before applying scenario overrides
        for k in (
            "OTEL_BSP_MAX_EXPORT_BATCH_SIZE",
            "OTEL_BSP_SCHEDULE_DELAY",
            "OTEL_BSP_MAX_QUEUE_SIZE",
            "OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT",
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
                f"Worker failed for {scenario_id} (rc={proc.returncode}):\n"
                f"STDOUT: {proc.stdout[-1000:]}\nSTDERR: {proc.stderr[-2000:]}"
            )
        worker_out = json.loads(proc.stdout.strip().splitlines()[-1])

        # Let Collector flush file & debug exporters
        time.sleep(1.2)

        logs_proc = subprocess.run(
            ["docker", "logs", CONTAINER_NAME],
            capture_output=True,
            text=True,
            check=False,
        )
        collector_logs = (logs_proc.stdout or "") + (logs_proc.stderr or "")
        file_spans = parse_file_spans(data_dir / "traces.jsonl")
        debug_batches = parse_debug_log_batches(collector_logs)

        in_mem_spans = worker_out["spans"]
        exp_total_spans = len(in_mem_spans)
        exp_in_tokens = sum(s["in_tokens"] for s in in_mem_spans)
        exp_out_tokens = sum(s["out_tokens"] for s in in_mem_spans)

        got_total_spans = len(file_spans)
        got_in_tokens = sum(s["in_tokens"] for s in file_spans)
        got_out_tokens = sum(s["out_tokens"] for s in file_spans)

        # Single-span byte stats for the instrumentation's own spans
        inst_scope = stack_cfg["module"]
        inst_spans = [s for s in in_mem_spans if s["scope"] == inst_scope] or in_mem_spans
        avg_inst_attr_bytes = round(sum(s["attr_bytes"] for s in inst_spans) / max(len(inst_spans), 1))
        total_attr_bytes = sum(s["attr_bytes"] for s in in_mem_spans)

        return {
            "scenario_id": scenario_id,
            "stack": stack,
            "size_kib": size_kib,
            "prompt_bytes": size_kib * 1024,
            "calls": calls,
            "mitigation": mitigation,
            "extra_env": extra_env,
            "ground_truth_tokens": {
                "in": calls * GROUND_TRUTH_IN_PER_CALL,
                "out": calls * GROUND_TRUTH_OUT_PER_CALL,
                "total": calls * (GROUND_TRUTH_IN_PER_CALL + GROUND_TRUTH_OUT_PER_CALL),
            },
            "in_process": {
                "spans": exp_total_spans,
                "in_tokens": exp_in_tokens,
                "out_tokens": exp_out_tokens,
                "total_tokens": exp_in_tokens + exp_out_tokens,
                "by_scope": summarize_by_scope(in_mem_spans),
                "avg_inst_span_attr_bytes": avg_inst_attr_bytes,
                "total_attr_bytes": total_attr_bytes,
                "max_attr_key": inst_spans[0]["max_attr_key"] if inst_spans else None,
                "max_attr_bytes": inst_spans[0]["max_attr_bytes"] if inst_spans else 0,
                "calls_elapsed_s": worker_out["calls_elapsed_s"],
                "shutdown_elapsed_s": worker_out["shutdown_elapsed_s"],
                "bsp_config": worker_out["bsp_config"],
                "versions": worker_out["versions"],
                "call_error": worker_out["call_error"],
            },
            "collector": {
                "file_spans": got_total_spans,
                "debug_spans": sum(debug_batches),
                "debug_batches": debug_batches,
                "in_tokens": got_in_tokens,
                "out_tokens": got_out_tokens,
                "total_tokens": got_in_tokens + got_out_tokens,
                "by_scope": summarize_by_scope(file_spans),
                "error_lines": extract_collector_errors(collector_logs),
            },
            "app_stderr": proc.stderr.strip(),
        }
    finally:
        remove_container(CONTAINER_NAME)
        shutil.rmtree(data_dir, ignore_errors=True)


def build_scenarios(smoke: bool = False) -> list[tuple[str, str, int, int, str, dict[str, str]]]:
    if smoke:
        return [
            ("smoke-oi-250k-n10-default", "openinference", 250, 10, "无（默认）", {}),
            ("smoke-oi-250k-n10-bsp5", "openinference", 250, 10, "BSP_BATCH=5", {"OTEL_BSP_MAX_EXPORT_BATCH_SIZE": "5"}),
            ("smoke-oi-250k-n10-hide", "openinference", 250, 10, "关闭内容记录", {
                "OPENINFERENCE_HIDE_INPUTS": "true",
                "OPENINFERENCE_HIDE_OUTPUTS": "true",
            }),
        ]

    scenarios: list[tuple[str, str, int, int, str, dict[str, str]]] = []

    # 1. Baseline: default BatchSpanProcessor (no mitigation)
    for size_kib in (100, 250):
        for calls in (10, 20, 40):
            scenarios.append((
                f"oi-s{size_kib}-n{calls}-default",
                "openinference", size_kib, calls, "无（默认）", {},
            ))
    for size_kib in (100, 250):
        n_list = (10, 20, 40, 50) if size_kib == 100 else (10, 20, 40)
        for calls in n_list:
            scenarios.append((
                f"ollm-s{size_kib}-n{calls}-default",
                "openllmetry", size_kib, calls, "无（默认）", {},
            ))
    # Control: OpenLLMetry with Anthropic SDK native tracing disabled (1 span/call)
    scenarios.append((
        "ollm-s250-n20-default-nosdk",
        "openllmetry", 250, 20, "无（默认，关闭 SDK 原生 span）",
        {"ANTHROPIC_OPEN_TELEMETRY": "false"},
    ))

    # 2. Mitigation (a): OTEL_BSP_MAX_EXPORT_BATCH_SIZE=5
    for size_kib, calls in ((100, 40), (250, 10), (250, 20), (250, 40)):
        scenarios.append((
            f"oi-s{size_kib}-n{calls}-bsp5",
            "openinference", size_kib, calls, "BSP_BATCH=5",
            {"OTEL_BSP_MAX_EXPORT_BATCH_SIZE": "5"},
        ))
    for size_kib, calls in ((100, 50), (250, 20), (250, 40)):
        scenarios.append((
            f"ollm-s{size_kib}-n{calls}-bsp5",
            "openllmetry", size_kib, calls, "BSP_BATCH=5",
            {"OTEL_BSP_MAX_EXPORT_BATCH_SIZE": "5"},
        ))
    scenarios.append((
        "ollm-s250-n20-bsp5-nosdk",
        "openllmetry", 250, 20, "BSP_BATCH=5（关闭 SDK 原生 span）",
        {"OTEL_BSP_MAX_EXPORT_BATCH_SIZE": "5", "ANTHROPIC_OPEN_TELEMETRY": "false"},
    ))

    # 3. Mitigation (b): disable content capture
    for size_kib, calls in ((100, 40), (250, 10), (250, 20), (250, 40)):
        scenarios.append((
            f"oi-s{size_kib}-n{calls}-nocontent",
            "openinference", size_kib, calls, "关闭内容记录",
            {"OPENINFERENCE_HIDE_INPUTS": "true", "OPENINFERENCE_HIDE_OUTPUTS": "true"},
        ))
    for size_kib, calls in ((100, 50), (250, 20), (250, 40)):
        scenarios.append((
            f"ollm-s{size_kib}-n{calls}-nocontent",
            "openllmetry", size_kib, calls, "关闭内容记录",
            {"TRACELOOP_TRACE_CONTENT": "false"},
        ))

    return scenarios


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--stack", choices=list(STACKS))
    parser.add_argument("--size-kib", type=int)
    parser.add_argument("--calls", type=int)
    parser.add_argument("--mock-url", type=str)
    parser.add_argument("--endpoint", type=str)
    parser.add_argument("--smoke", action="store_true", help="Run a 3-scenario smoke test only")
    args = parser.parse_args()

    if args.worker:
        run_worker(args)
        return

    sys.path.insert(0, str(REPO_ROOT))
    import mock_anthropic

    server = mock_anthropic.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    mock_url = f"http://127.0.0.1:{server.server_address[1]}"

    scenarios = build_scenarios(smoke=args.smoke)
    records = []
    for scenario_id, stack, size_kib, calls, mitigation, extra_env in scenarios:
        print(
            f"==> [{len(records) + 1}/{len(scenarios)}] {scenario_id} "
            f"({stack}, S={size_kib}KiB, N={calls}, {mitigation}) ...",
            flush=True,
        )
        rec = run_scenario(scenario_id, stack, size_kib, calls, mitigation, extra_env, mock_url)
        records.append(rec)
        inp = rec["in_process"]
        col = rec["collector"]
        err_tail = rec["app_stderr"].splitlines()[-1][:140] if rec["app_stderr"] else "无"
        print(
            f"    in_proc={inp['spans']} spans ({inp['total_tokens']} tok, avg_span={inp['avg_inst_span_attr_bytes']:,}B) | "
            f"collector={col['file_spans']}/{col['debug_spans']} spans ({col['total_tokens']} tok, batches={col['debug_batches']}) | "
            f"err={err_tail}",
            flush=True,
        )

    out_path = HERE / ("raw_results_smoke.json" if args.smoke else "raw_results_b.json")
    out_path.write_text(json.dumps({"scenarios": records}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved results to {out_path}", flush=True)


if __name__ == "__main__":
    main()
