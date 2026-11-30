"""Verify OpenTelemetry Collector default OTLP gRPC / HTTP payload size limits.

Runs check.run() with check_payload.STACKS["openinference"] against an isolated
otel/opentelemetry-collector-contrib container mapped to 127.0.0.1:14317 (gRPC)
and 127.0.0.1:14318 (HTTP), without touching Phoenix or Langfuse.

Usage:
    python3 collector/run_experiment.py
"""

from __future__ import annotations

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
import urllib.error
import urllib.request
from pathlib import Path

COLLECTOR_DIR = Path(__file__).resolve().parent
REPO_ROOT = COLLECTOR_DIR.parent
sys.path.insert(0, str(REPO_ROOT))

import mock_anthropic  # noqa: E402
from check import run  # noqa: E402
from check_payload import STACKS  # noqa: E402

IMAGE = "otel/opentelemetry-collector-contrib:0.166.0"
GRPC_PORT = 14317
HTTP_PORT = 14318
CONTAINER_NAME = "tracecheck-otel-collector-exp"

SCENARIOS = [
    # 1. 默认配置 + OTLP/gRPC（未设置 max_recv_msg_size_mib）
    ("default-grpc-simple-2m", "otel-collector-default.yaml", "grpc", False, "payload/text_2m"),
    ("default-grpc-simple-8m", "otel-collector-default.yaml", "grpc", False, "payload/text_8m"),
    ("default-grpc-batch-2m", "otel-collector-default.yaml", "grpc", True, "payload/text_2m"),
    ("default-grpc-batch-8m", "otel-collector-default.yaml", "grpc", True, "payload/text_8m"),
    # 2. 对照组：仅设置 max_recv_msg_size_mib: 64 + OTLP/gRPC
    ("64mib-grpc-simple-8m", "otel-collector-64mib.yaml", "grpc", False, "payload/text_8m"),
    ("64mib-grpc-batch-8m", "otel-collector-64mib.yaml", "grpc", True, "payload/text_8m"),
    # 3. 默认配置 + OTLP/HTTP
    ("default-http-simple-2m", "otel-collector-default.yaml", "http", False, "payload/text_2m"),
    ("default-http-simple-8m", "otel-collector-default.yaml", "http", False, "payload/text_8m"),
    ("default-http-batch-2m", "otel-collector-default.yaml", "http", True, "payload/text_2m"),
    ("default-http-batch-8m", "otel-collector-default.yaml", "http", True, "payload/text_8m"),
]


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


def parse_file_spans(jsonl_path: Path) -> list[dict]:
    """Extract received spans from Collector file exporter JSONL."""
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
                    for sp in ss.get("spans", []):
                        received.append({
                            "spanId": sp.get("spanId", "").lower(),
                            "traceId": sp.get("traceId", "").lower(),
                            "name": sp.get("name", ""),
                        })
    return received


def parse_debug_log_spans(logs: str) -> int:
    """Sum span counts printed by Collector debug exporter (verbosity: basic)."""
    total = 0
    for m in re.finditer(r'"spans"\s*:\s*(\d+)', logs):
        total += int(m.group(1))
    return total


def extract_collector_errors(logs: str) -> list[str]:
    """Pick out warn/error lines (or rejection messages) from Collector logs."""
    out = []
    for line in logs.splitlines():
        if re.search(r"\b(error|warn|failed|resourceexhausted|too large|exceed|413|status)\b", line, re.I):
            # Ignore normal startup info lines mentioning status/config unless error/warn
            if "\tinfo\t" in line and not re.search(r"error|failed|exceed|too large|413|exhausted", line, re.I):
                continue
            out.append(line)
    return out


def run_one(
    scenario_id: str,
    config_file: str,
    protocol: str,
    batch: bool,
    case_id: str,
    base_url: str,
) -> dict:
    config_path = COLLECTOR_DIR / config_file
    data_dir = Path(tempfile.mkdtemp(prefix=f"otel-{scenario_id}-"))
    os.chmod(data_dir, 0o777)
    remove_container(CONTAINER_NAME)

    try:
        subprocess.run(
            [
                "docker", "run", "-d",
                "--name", CONTAINER_NAME,
                "-p", f"127.0.0.1:{GRPC_PORT}:4317",
                "-p", f"127.0.0.1:{HTTP_PORT}:4318",
                "-v", f"{config_path}:/etc/otelcol-contrib/config.yaml:ro",
                "-v", f"{data_dir}:/data",
                IMAGE,
                "--config=/etc/otelcol-contrib/config.yaml",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        wait_port("127.0.0.1", GRPC_PORT)
        wait_port("127.0.0.1", HTTP_PORT)
        # Wait briefly for collector pipeline initialization to complete
        time.sleep(1.0)

        # Configure environment for run_case.py via check.run()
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
            os.environ["TRACECHECK_PROJECT"] = f"collector-{scenario_id}"

            app_stderr_list: list[str] = []
            results = run(
                "openinference",
                base_url,
                extra_pkgs=[extra_pkg],
                stack=STACKS["openinference"],
                stderr=app_stderr_list,
            )
        finally:
            for k, v in env_backup.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

        # Allow collector exporters to flush
        time.sleep(1.5)

        logs_proc = subprocess.run(
            ["docker", "logs", CONTAINER_NAME],
            capture_output=True,
            text=True,
            check=False,
        )
        collector_logs = (logs_proc.stdout or "") + (logs_proc.stderr or "")
        file_spans = parse_file_spans(data_dir / "traces.jsonl")
        debug_span_count = parse_debug_log_spans(collector_logs)

        in_mem_spans = [s for r in results for s in r["spans"]]
        received_ids = {s["spanId"] for s in file_spans}
        call_survival = [
            {
                "index": i + 1,
                "label": ["小(前)", "大(中)", "小(后)"][i] if i < 3 else f"#{i + 1}",
                "span_id": s["id"],
                "attr_bytes": s["attr_bytes"],
                "max_attr": s["max_attr"],
                "received": s["id"].lower() in received_ids,
            }
            for i, s in enumerate(in_mem_spans)
        ]

        return {
            "scenario_id": scenario_id,
            "config": config_file,
            "protocol": protocol,
            "processor": "BatchSpanProcessor" if batch else "SimpleSpanProcessor",
            "batch": batch,
            "case_id": case_id,
            "expected_spans": len(in_mem_spans),
            "collector_file_spans": len(file_spans),
            "collector_debug_spans": debug_span_count,
            "call_survival": call_survival,
            "app_stderr": app_stderr_list[0] if app_stderr_list else "",
            "collector_error_lines": extract_collector_errors(collector_logs),
            "collector_logs": collector_logs,
        }
    finally:
        remove_container(CONTAINER_NAME)
        shutil.rmtree(data_dir, ignore_errors=True)


def probe_http_default_limit() -> list[dict]:
    """Empirically probe Collector OTLP/HTTP default max_request_body_size boundary."""
    config_path = COLLECTOR_DIR / "otel-collector-default.yaml"
    data_dir = Path(tempfile.mkdtemp(prefix="otel-http-probe-"))
    os.chmod(data_dir, 0o777)
    remove_container(CONTAINER_NAME)
    probes = []
    try:
        subprocess.run(
            [
                "docker", "run", "-d",
                "--name", CONTAINER_NAME,
                "-p", f"127.0.0.1:{HTTP_PORT}:4318",
                "-v", f"{config_path}:/etc/otelcol-contrib/config.yaml:ro",
                "-v", f"{data_dir}:/data",
                IMAGE,
                "--config=/etc/otelcol-contrib/config.yaml",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        wait_port("127.0.0.1", HTTP_PORT)
        time.sleep(1.0)
        for size in (16 * 1024 * 1024, 20 * 1024 * 1024, 20 * 1024 * 1024 + 1, 21 * 1024 * 1024):
            body = ('{"resourceSpans":[]}' + " " * (size - 20)).encode()
            req = urllib.request.Request(
                f"http://127.0.0.1:{HTTP_PORT}/v1/traces",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    status, resp_body = resp.status, resp.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                status, resp_body = e.code, e.read().decode(errors="replace")
            probes.append({"bytes": size, "http_status": status, "response": resp_body})
            print(f"    HTTP probe {size:,} B -> HTTP {status} {resp_body}", flush=True)
    finally:
        remove_container(CONTAINER_NAME)
        shutil.rmtree(data_dir, ignore_errors=True)
    return probes


def main() -> None:
    os.chdir(REPO_ROOT)
    if "--probe-only" in sys.argv:
        print("==> Probing OTLP/HTTP default max_request_body_size ...", flush=True)
        probe_http_default_limit()
        return

    server = mock_anthropic.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"

    all_records = []
    for scenario_id, config_file, protocol, batch, case_id in SCENARIOS:
        print(f"==> Running {scenario_id} ({config_file}, {protocol}, batch={int(batch)}, {case_id}) ...", flush=True)
        rec = run_one(scenario_id, config_file, protocol, batch, case_id, base_url)
        all_records.append(rec)
        surv = ", ".join(
            f"{c['label']}:{'OK' if c['received'] else 'LOST'}({c['attr_bytes']:,}B)"
            for c in rec["call_survival"]
        )
        print(
            f"    expected={rec['expected_spans']} file={rec['collector_file_spans']} "
            f"debug={rec['collector_debug_spans']} | {surv}",
            flush=True,
        )
        if rec["app_stderr"].strip():
            first_err = rec["app_stderr"].strip().splitlines()[-1]
            print(f"    app_stderr: {first_err[:200]}", flush=True)
        if rec["collector_error_lines"]:
            print(f"    collector_err: {rec['collector_error_lines'][-1][:200]}", flush=True)

    print("==> Probing OTLP/HTTP default max_request_body_size ...", flush=True)
    http_probes = probe_http_default_limit()

    out_json = COLLECTOR_DIR / "raw_results.json"
    out_json.write_text(
        json.dumps({"scenarios": all_records, "http_probes": http_probes}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"\nSaved raw results to {out_json}", flush=True)


if __name__ == "__main__":
    main()
