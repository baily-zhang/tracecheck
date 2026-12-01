"""Orchestrator for Pydantic Logfire and Traceloop SDK instrumentation tests.

Starts mock provider servers strictly within the assigned port range (41501-41503),
runs each stack in an isolated `uv run --no-project` environment, saves raw results
to `raw_results.json`, and prints a comprehensive comparison report.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent
REPO_ROOT = OUT_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import mock_anthropic
import mock_gemini
import mock_openai

PORTS = {
    "anthropic": 41501,
    "openai": 41502,
    "gemini": 41503,
}

# (stack_name, provider_kind, uv_pkgs, extra_env)
RUNS = [
    # --- Anthropic (PROTOCOL #1) ---
    ("logfire_anthropic", "anthropic", ["logfire", "anthropic", "opentelemetry-sdk"], {}),
    ("logfire_anthropic_suppress", "anthropic", ["logfire", "anthropic", "opentelemetry-sdk"], {}),
    (
        "logfire_anthropic_nosdk",
        "anthropic",
        ["logfire", "anthropic", "opentelemetry-sdk"],
        {"ANTHROPIC_OPEN_TELEMETRY": "false"},
    ),
    ("logfire_anthropic_v1", "anthropic", ["logfire", "anthropic", "opentelemetry-sdk"], {}),
    ("traceloop_anthropic", "anthropic", ["traceloop-sdk", "anthropic"], {}),
    (
        "traceloop_anthropic_nosdk",
        "anthropic",
        ["traceloop-sdk", "anthropic"],
        {"ANTHROPIC_OPEN_TELEMETRY": "false"},
    ),
    # --- OpenAI (PROTOCOL #2) ---
    ("logfire_openai", "openai", ["logfire", "openai", "opentelemetry-sdk"], {}),
    ("logfire_openai_v1", "openai", ["logfire", "openai", "opentelemetry-sdk"], {}),
    ("traceloop_openai", "openai", ["traceloop-sdk", "openai"], {}),
    # --- Gemini (PROTOCOL #3) ---
    ("logfire_gemini", "gemini", ["logfire[google-genai]", "google-genai", "opentelemetry-sdk"], {}),
    (
        "logfire_gemini_v2sdk",
        "gemini",
        ["logfire[google-genai]", "google-genai==2.34.0", "opentelemetry-sdk"],
        {},
    ),
    ("traceloop_gemini", "gemini", ["traceloop-sdk", "google-genai"], {}),
    # --- Anthropic Stream Early-Break & Failure (Finding #9 check) ---
    (
        "logfire_anthropic_nosdk",
        "anthropic_context",
        ["logfire", "anthropic", "opentelemetry-sdk"],
        {"ANTHROPIC_OPEN_TELEMETRY": "false"},
    ),
    (
        "traceloop_anthropic_nosdk",
        "anthropic_context",
        ["traceloop-sdk", "anthropic"],
        {"ANTHROPIC_OPEN_TELEMETRY": "false"},
    ),
]


def run_one(stack_name: str, provider_kind: str, pkgs: list[str], extra_env: dict[str, str], base_url: str) -> dict:
    cmd = ["uv", "run", "-q", "--no-project"]
    for p in pkgs:
        cmd += ["--with", p]
    cmd += ["python", str(OUT_DIR / "worker.py"), stack_name, provider_kind, base_url]

    env = os.environ.copy()
    env.pop("ANTHROPIC_OPEN_TELEMETRY", None)
    env.update(extra_env)

    print(f"==> Running {stack_name} ({provider_kind}) ...", flush=True)
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(REPO_ROOT))
    if proc.returncode != 0:
        print(f"  [ERROR] rc={proc.returncode}\n{proc.stderr[-1500:]}", flush=True)
        return {
            "stack": stack_name,
            "provider": provider_kind,
            "fatal_error": proc.stderr[-2000:],
            "stdout": proc.stdout[-1000:],
            "results": [],
        }

    marker = "TRACECHECK_JSON_START\n"
    if marker not in proc.stdout:
        return {
            "stack": stack_name,
            "provider": provider_kind,
            "fatal_error": f"No JSON marker. stderr={proc.stderr[-1000:]} stdout={proc.stdout[-1000:]}",
            "results": [],
        }
    json_str = proc.stdout.split(marker, 1)[1].strip()
    data = json.loads(json_str)
    data["stderr"] = proc.stderr[-2000:]
    data["stdout_prefix"] = proc.stdout.split(marker, 1)[0][-1000:]
    return data


def main() -> None:
    servers = {
        "anthropic": mock_anthropic.serve(PORTS["anthropic"]),
        "openai": mock_openai.serve(PORTS["openai"]),
        "gemini": mock_gemini.serve(PORTS["gemini"]),
    }
    for s in servers.values():
        threading.Thread(target=s.serve_forever, daemon=True).start()

    base_urls = {k: f"http://127.0.0.1:{p}" for k, p in PORTS.items()}
    base_urls["anthropic_context"] = base_urls["anthropic"]

    all_runs = []
    for stack_name, provider_kind, pkgs, extra_env in RUNS:
        res = run_one(stack_name, provider_kind, pkgs, extra_env, base_urls[provider_kind])
        all_runs.append(res)

    out_path = OUT_DIR / "raw_results.json"
    out_path.write_text(json.dumps(all_runs, indent=2, ensure_ascii=False))
    print(f"\nSaved {len(all_runs)} run(s) to {out_path}")

    for s in servers.values():
        s.shutdown()


if __name__ == "__main__":
    main()
