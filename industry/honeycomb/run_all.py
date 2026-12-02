"""Run the complete Honeycomb tracecheck suite (minimum LLM scenarios + field-limit probes).

Writes exact sent span details, token attributes, attribute byte sizes, and ingest HTTP
responses to industry/honeycomb/sent.json.

Usage:
  python3 industry/honeycomb/run_all.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import hc_common
import mock_anthropic
import mock_gemini
import mock_openai

VENV_PY = {
    "openllmetry": "/tmp/ind-honeycomb-openllmetry-venv/bin/python",
    "openinference": "/tmp/ind-honeycomb-openinference-venv/bin/python",
}

VENV_PKGS = {
    "openllmetry": [
        "anthropic",
        "openai",
        "google-genai",
        "opentelemetry-sdk",
        "opentelemetry-exporter-otlp-proto-http",
        "opentelemetry-instrumentation-anthropic",
        "opentelemetry-instrumentation-openai",
        "opentelemetry-instrumentation-google-generativeai",
    ],
    "openinference": [
        "anthropic",
        "openai",
        "google-genai",
        "opentelemetry-sdk",
        "opentelemetry-exporter-otlp-proto-http",
        "openinference-instrumentation-anthropic",
        "openinference-instrumentation-openai",
        "openinference-instrumentation-google-genai",
    ],
}

# PROTOCOL.md minimum scenarios (sections 1-3) + 1 Gemini openllmetry control
# Format: (provider, stack, case_id, service_name)
# Distinct service.name per scenario: tc-<case>-<stack>
SCENARIOS = [
    # Anthropic x openllmetry (5 minimal; exercises duplicate SDK-native span, #1, #2, #3, #4, #8)
    ("anthropic", "openllmetry", "create/cache_write", "tc-create-cache_write-openllmetry"),
    ("anthropic", "openllmetry", "create/cache_read", "tc-create-cache_read-openllmetry"),
    ("anthropic", "openllmetry", "create_stream/cumulative", "tc-create_stream-cumulative-openllmetry"),
    ("anthropic", "openllmetry", "create/thinking", "tc-create-thinking-openllmetry"),
    ("anthropic", "openllmetry", "create/cache_write_1h", "tc-create-cache_write_1h-openllmetry"),
    # Anthropic x openinference (5 minimal)
    ("anthropic", "openinference", "create/cache_write", "tc-create-cache_write-openinference"),
    ("anthropic", "openinference", "create/cache_read", "tc-create-cache_read-openinference"),
    ("anthropic", "openinference", "create_stream/cumulative", "tc-create_stream-cumulative-openinference"),
    ("anthropic", "openinference", "create/thinking", "tc-create-thinking-openinference"),
    ("anthropic", "openinference", "create/cache_write_1h", "tc-create-cache_write_1h-openinference"),
    # OpenAI x openllmetry (3 minimal)
    ("openai", "openllmetry", "chat/cached", "tc-chat-cached-openllmetry"),
    ("openai", "openllmetry", "chat/reasoning", "tc-chat-reasoning-openllmetry"),
    ("openai", "openllmetry", "chat_stream_no_usage/cached", "tc-chat_stream_no_usage-cached-openllmetry"),
    # OpenAI x openinference (3 minimal)
    ("openai", "openinference", "chat/cached", "tc-chat-cached-openinference"),
    ("openai", "openinference", "chat/reasoning", "tc-chat-reasoning-openinference"),
    ("openai", "openinference", "chat_stream_no_usage/cached", "tc-chat_stream_no_usage-cached-openinference"),
    # Gemini x openinference (1 minimal) + openllmetry control (1 extra to separate provider vs schema)
    ("gemini", "openinference", "generate/thinking", "tc-generate-thinking-openinference"),
    ("gemini", "openllmetry", "generate/thinking", "tc-generate-thinking-openllmetry"),
]


def ensure_venvs() -> None:
    for stack, py in VENV_PY.items():
        if os.path.exists(py):
            continue
        venv_dir = os.path.dirname(os.path.dirname(py))
        subprocess.run(["uv", "venv", venv_dir], check=True)
        subprocess.run(["uv", "pip", "install", "--python", py, *VENV_PKGS[stack]], check=True)


def get_pkg_versions() -> dict[str, dict[str, str]]:
    versions: dict[str, dict[str, str]] = {}
    code = (
        "import importlib.metadata as m, json; "
        "pkgs = ['anthropic','openai','google-genai','opentelemetry-sdk',"
        "'opentelemetry-exporter-otlp-proto-http','opentelemetry-proto',"
        "'opentelemetry-instrumentation-anthropic','opentelemetry-instrumentation-openai',"
        "'opentelemetry-instrumentation-google-generativeai',"
        "'openinference-instrumentation-anthropic','openinference-instrumentation-openai',"
        "'openinference-instrumentation-google-genai','openinference-semantic-conventions']; "
        "out = {}; "
        "\nfor p in pkgs:\n"
        "  try: out[p] = m.version(p)\n"
        "  except m.PackageNotFoundError: pass\n"
        "print(json.dumps(out))"
    )
    for stack, py in VENV_PY.items():
        p = subprocess.run([py, "-c", code], capture_output=True, text=True, check=True)
        versions[stack] = json.loads(p.stdout.strip())
    return versions


def main() -> None:
    ensure_venvs()
    # Verify secrets exist before starting mocks (in memory only)
    _ = hc_common.otlp_headers()

    pkg_versions = get_pkg_versions()

    srv_a = mock_anthropic.serve(hc_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(hc_common.PORT_OPENAI)
    srv_g = mock_gemini.serve(hc_common.PORT_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    base_urls = {
        "anthropic": f"http://127.0.0.1:{hc_common.PORT_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{hc_common.PORT_OPENAI}",
        "gemini": f"http://127.0.0.1:{hc_common.PORT_GEMINI}",
    }

    started_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    scenario_runs = []

    try:
        for idx, (prov, stack, case_id, svc) in enumerate(SCENARIOS, 1):
            cmd = [
                VENV_PY[stack],
                os.path.join(HERE, "run_one.py"),
                prov,
                stack,
                case_id,
                base_urls[prov],
                svc,
            ]
            p = subprocess.run(cmd, capture_output=True, text=True)
            stderr_tail = p.stderr.strip()[-800:] if p.stderr else ""
            if p.returncode != 0:
                print(f"[{idx}/{len(SCENARIOS)}] FAIL {svc}: rc={p.returncode} {stderr_tail}", flush=True)
                scenario_runs.append({
                    "provider": prov,
                    "stack": stack,
                    "case_id": case_id,
                    "service_name": svc,
                    "rc": p.returncode,
                    "stderr_tail": stderr_tail,
                })
                continue
            data = json.loads(p.stdout.strip().splitlines()[-1])
            data["stderr_tail"] = stderr_tail
            scenario_runs.append(data)
            statuses = [r["status_code"] for r in data.get("ingest_http_responses", [])]
            print(
                f"[{idx}/{len(SCENARIOS)}] SENT {svc}: spans={len(data['sent_spans'])}, "
                f"http={statuses}, err={data['error']}",
                flush=True,
            )
    finally:
        for srv in (srv_a, srv_o, srv_g):
            srv.shutdown()

    # Run field-limit, JSON-prompt, event-size, and cost-edge probes
    print("\nRunning field-limit & size probes...", flush=True)
    p_probe = subprocess.run(
        [VENV_PY["openllmetry"], os.path.join(HERE, "run_probes.py")],
        capture_output=True,
        text=True,
    )
    probe_stderr = p_probe.stderr.strip()[-1200:] if p_probe.stderr else ""
    if p_probe.returncode != 0:
        raise RuntimeError(f"run_probes.py failed (rc={p_probe.returncode}): {probe_stderr}")
    probe_runs = json.loads(p_probe.stdout.strip().splitlines()[-1])
    for pr in probe_runs:
        statuses = [
            (r["status_code"], r.get("otlp_response") or r.get("body_text", "")[:120])
            for r in pr.get("ingest_http_responses", [])
        ]
        print(
            f"  PROBE {pr['service_name']}: spans={len(pr['sent_spans'])}, http={statuses}",
            flush=True,
        )

    # Compute quota summary
    all_entries = scenario_runs + probe_runs
    total_spans_sent = sum(len(e.get("sent_spans", [])) for e in all_entries)
    all_http = [r for e in all_entries for r in e.get("ingest_http_responses", [])]
    http_2xx = sum(1 for r in all_http if 200 <= r.get("status_code", 0) < 300)
    http_non2xx = len(all_http) - http_2xx
    total_wire_bytes = sum(r.get("request_wire_bytes", 0) for r in all_http)
    total_uncompressed_bytes = sum(r.get("request_uncompressed_bytes", 0) for r in all_http)

    payload = {
        "service": "honeycomb",
        "endpoint": hc_common.OTLP_TRACES_URL,
        "started_utc": started_utc,
        "finished_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "package_versions": pkg_versions,
        "quota_summary": {
            "llm_scenarios_count": len(scenario_runs),
            "llm_spans_sent": sum(len(e.get("sent_spans", [])) for e in scenario_runs),
            "probe_scenarios_count": len(probe_runs),
            "probe_spans_sent": sum(len(e.get("sent_spans", [])) for e in probe_runs),
            "total_spans_sent": total_spans_sent,
            "total_http_requests": len(all_http),
            "http_2xx_requests": http_2xx,
            "http_non2xx_requests": http_non2xx,
            "total_wire_bytes": total_wire_bytes,
            "total_uncompressed_bytes": total_uncompressed_bytes,
        },
        "scenarios": scenario_runs,
        "probes": probe_runs,
        "probe_stderr_tail": probe_stderr,
    }

    out_path = os.path.join(HERE, "sent.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"\nSaved {out_path}")
    print("Quota summary:", json.dumps(payload["quota_summary"], indent=2))


if __name__ == "__main__":
    main()
