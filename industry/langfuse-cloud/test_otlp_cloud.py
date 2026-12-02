"""Run the Langfuse Cloud OTLP test matrix against local mocks and read back via v2 observations API.

All local mocks bind exclusively inside port range 46400-46449.
Credentials are loaded in memory only via lf_common.load_secrets().
"""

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

import lf_common
import mock_anthropic
import mock_gemini
import mock_openai

UV_BASE = ["opentelemetry-sdk", "opentelemetry-exporter-otlp-proto-http"]

STACK_PKGS = {
    ("anthropic", "openllmetry"): ["anthropic", "opentelemetry-instrumentation-anthropic"],
    ("anthropic", "openinference"): ["anthropic", "openinference-instrumentation-anthropic"],
    ("anthropic", "sdk_only"): ["anthropic"],
    ("openai", "openllmetry"): ["openai", "opentelemetry-instrumentation-openai"],
    ("openai", "openinference"): ["openai", "openinference-instrumentation-openai"],
    ("gemini", "openllmetry"): ["google-genai", "opentelemetry-instrumentation-google-generativeai"],
    ("gemini", "openinference"): ["google-genai", "openinference-instrumentation-google-genai"],
    ("gemini", "otel-contrib@genai2"): ["google-genai==2.34.0", "opentelemetry-instrumentation-google-genai"],
    ("synthetic", "synthetic"): [],
}

# (label, provider, stack, case_id, extra_flags)
SCENARIOS = [
    # Anthropic — OpenLLMetry (also exercises finding #1 duplicate SDK-native span + #2 + #3 + #4 + #8)
    ("anthropic/openllmetry/create_cache_write", "anthropic", "openllmetry", "create/cache_write", []),
    ("anthropic/openllmetry/create_cache_read", "anthropic", "openllmetry", "create/cache_read", []),
    ("anthropic/openllmetry/create_stream_cumulative", "anthropic", "openllmetry", "create_stream/cumulative", []),
    ("anthropic/openllmetry/create_thinking", "anthropic", "openllmetry", "create/thinking", []),
    ("anthropic/openllmetry/create_cache_write_1h", "anthropic", "openllmetry", "create/cache_write_1h", []),
    ("anthropic/openllmetry/create_cache_write_mixed", "anthropic", "openllmetry", "create/cache_write_mixed", []),
    # Anthropic — OpenLLMetry with ANTHROPIC_OPEN_TELEMETRY=false (control for #1 vs #8 trade-off)
    ("anthropic/openllmetry_sdk_off/create_cache_write_1h", "anthropic", "openllmetry", "create/cache_write_1h", ["--anthropic-otel-off"]),
    # Anthropic — SDK native only (clean 1-span 1h cache test)
    ("anthropic/sdk_only/create_cache_write_1h", "anthropic", "sdk_only", "create/cache_write_1h", []),
    # Anthropic — OpenInference
    ("anthropic/openinference/create_cache_write", "anthropic", "openinference", "create/cache_write", []),
    ("anthropic/openinference/create_cache_read", "anthropic", "openinference", "create/cache_read", []),
    ("anthropic/openinference/create_stream_cumulative", "anthropic", "openinference", "create_stream/cumulative", []),
    ("anthropic/openinference/create_thinking", "anthropic", "openinference", "create/thinking", []),
    ("anthropic/openinference/create_cache_write_1h", "anthropic", "openinference", "create/cache_write_1h", []),
    ("anthropic/openinference/create_cache_write_mixed", "anthropic", "openinference", "create/cache_write_mixed", []),
    # OpenAI — OpenLLMetry (re-checks #14 reasoning double-billing)
    ("openai/openllmetry/chat_cached", "openai", "openllmetry", "chat/cached", []),
    ("openai/openllmetry/chat_reasoning", "openai", "openllmetry", "chat/reasoning", []),
    ("openai/openllmetry/chat_stream_no_usage_cached", "openai", "openllmetry", "chat_stream_no_usage/cached", []),
    ("openai/openllmetry/responses_reasoning", "openai", "openllmetry", "responses/reasoning", []),
    # OpenAI — OpenInference
    ("openai/openinference/chat_cached", "openai", "openinference", "chat/cached", []),
    ("openai/openinference/chat_reasoning", "openai", "openinference", "chat/reasoning", []),
    ("openai/openinference/chat_stream_no_usage_cached", "openai", "openinference", "chat_stream_no_usage/cached", []),
    # Synthetic A/B control for #14: spec gen_ai.usage.reasoning.output_tokens vs non-standard gen_ai.usage.reasoning_tokens
    ("synthetic/openai_reasoning_spec", "synthetic", "synthetic", "openai_reasoning_spec", []),
    ("synthetic/openai_reasoning_nonstandard", "synthetic", "synthetic", "openai_reasoning_nonstandard", []),
    # Gemini — OpenInference (PROTOCOL minimum) + OpenLLMetry (#14 asymmetry) + otel-contrib@genai2 (#16 modality sub-counts)
    ("gemini/openinference/generate_thinking", "gemini", "openinference", "generate/thinking", []),
    ("gemini/openllmetry/generate_thinking", "gemini", "openllmetry", "generate/thinking", []),
    ("gemini/otel_contrib_genai2/generate_cached", "gemini", "otel-contrib@genai2", "generate/cached", []),
    ("gemini/otel_contrib_genai2/generate_thinking", "gemini", "otel-contrib@genai2", "generate/thinking", []),
]


def run_one(provider: str, stack: str, case_id: str, mock_url: str, service_name: str, extra_flags: list[str]) -> dict:
    pkgs = UV_BASE + STACK_PKGS[(provider, stack)]
    cmd = ["uv", "run", "-q", "--no-project"]
    for p in pkgs:
        cmd += ["--with", p]
    cmd += [
        "python",
        os.path.join(HERE, "run_otlp_one.py"),
        provider,
        stack,
        case_id,
        mock_url,
        service_name,
        *extra_flags,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raise RuntimeError(f"Scenario {provider}/{stack}/{case_id} failed (rc={proc.returncode}):\n{proc.stderr[-2000:]}")
    lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
    return json.loads(lines[-1])


def fetch_all_observations_in_window(t0: float, t1: float, secrets: dict[str, str]) -> list[dict]:
    """Fetch all observations via v2 cursor pagination without exceeding 30 req/min."""
    all_obs: list[dict] = []
    cursor = None
    fields = "core,basic,model,usage,metadata,time"
    while True:
        params: dict[str, object] = {
            "fields": fields,
            "limit": 100,
            "fromStartTime": lf_common.iso_utc(t0),
            "toStartTime": lf_common.iso_utc(t1),
        }
        if cursor:
            params["cursor"] = cursor
        st, data = lf_common.api_get("/api/public/v2/observations", params, secrets=secrets)
        if st != 200 or not isinstance(data, dict):
            raise RuntimeError(f"GET /api/public/v2/observations failed: {st} {data}")
        batch = data.get("data", [])
        all_obs.extend(batch)
        cursor = (data.get("meta") or {}).get("cursor")
        if not cursor or not batch:
            break
        time.sleep(0.5)
    return all_obs


def main():
    secrets = lf_common.load_secrets()
    health_st, health_body = lf_common.get_health(secrets)
    print(f"Langfuse Cloud health: {health_st} {health_body}", flush=True)

    # Check legacy v3 endpoints (410 check)
    v1_traces_st, v1_traces_body = lf_common.api_get("/api/public/traces", {"limit": 1}, secrets=secrets)
    v1_obs_st, v1_obs_body = lf_common.api_get("/api/public/observations", {"limit": 1}, secrets=secrets)

    # Start local mocks on exclusive ports 46411-46413
    srv_ant = mock_anthropic.serve(lf_common.PORT_ANTHROPIC)
    srv_oai = mock_openai.serve(lf_common.PORT_OPENAI)
    srv_gem = mock_gemini.serve(lf_common.PORT_GEMINI)
    for srv in (srv_ant, srv_oai, srv_gem):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    mock_urls = {
        "anthropic": f"http://127.0.0.1:{lf_common.PORT_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{lf_common.PORT_OPENAI}",
        "gemini": f"http://127.0.0.1:{lf_common.PORT_GEMINI}",
        "synthetic": "http://127.0.0.1:0",
    }

    run_id = time.strftime("%Y%m%d-%H%M%S")
    t_window_start = time.time() - 5.0
    sent_records = []

    for idx, (label, provider, stack, case_id, extra_flags) in enumerate(SCENARIOS, 1):
        svc = f"lfcloud-{run_id}-{idx:02d}"
        print(f"[{idx:02d}/{len(SCENARIOS)}] Running {label} ...", flush=True)
        rec = run_one(provider, stack, case_id, mock_urls[provider], svc, extra_flags)
        rec["label"] = label
        sent_records.append(rec)
        spans = rec["sent_spans"]
        print(f"    sent {len(spans)} span(s), flush_ok={rec['flush_ok']}, err={rec['error']}", flush=True)

    t_window_end = time.time() + 15.0

    # Expected trace_ids and total spans
    expected_trace_ids: set[str] = set()
    total_sent_spans = 0
    for rec in sent_records:
        for sp in rec["sent_spans"]:
            expected_trace_ids.add(sp["trace_id"])
            total_sent_spans += 1

    print(f"\nWaiting for Langfuse Cloud ingestion (expected {total_sent_spans} spans across {len(expected_trace_ids)} traces)...", flush=True)
    obs_list: list[dict] = []
    for attempt in range(12):
        time.sleep(5 if attempt == 0 else 4)
        obs_list = fetch_all_observations_in_window(t_window_start, t_window_end, secrets)
        matched = [o for o in obs_list if o.get("traceId") in expected_trace_ids]
        print(f"  poll {attempt + 1}: fetched {len(matched)}/{total_sent_spans} matching observations", flush=True)
        if len(matched) >= total_sent_spans:
            # Give a brief moment for async cost calculation if any usage obs has no cost yet
            time.sleep(3)
            obs_list = fetch_all_observations_in_window(t_window_start, t_window_end, secrets)
            break

    # Group matched observations by trace_id
    by_trace: dict[str, list[dict]] = {}
    for o in obs_list:
        tid = o.get("traceId")
        if tid in expected_trace_ids:
            by_trace.setdefault(tid, []).append(lf_common.redact_record(o))

    # Build combined per-scenario results
    results = []
    for rec in sent_records:
        tids = sorted({sp["trace_id"] for sp in rec["sent_spans"]})
        stored_obs = []
        for tid in tids:
            stored_obs.extend(by_trace.get(tid, []))
        results.append({
            "label": rec["label"],
            "provider": rec["provider"],
            "stack": rec["stack"],
            "case_id": rec["case_id"],
            "anthropic_otel_off": rec["anthropic_otel_off"],
            "error": rec["error"],
            "flush_ok": rec["flush_ok"],
            "packages": rec["packages"],
            "sent_spans": rec["sent_spans"],
            "stored_observations": stored_obs,
        })

    # Snapshot relevant model table entries
    all_models = lf_common.fetch_all_models(secrets)
    target_models = [
        lf_common.redact_record(m)
        for m in all_models
        if m.get("modelName") in ("claude-sonnet-4-5-20250929", "gpt-5", "gemini-2.5-pro")
    ]
    model_summary = {
        "total_models": len(all_models),
        "models_with_reasoning_tokens_price": sum(
            1 for m in all_models if "reasoning_tokens" in (m.get("prices") or {})
        ),
        "models_with_1h_cache_price": sum(
            1 for m in all_models if any("1h" in k for k in (m.get("prices") or {}))
        ),
        "target_models": target_models,
    }

    output = {
        "run_id": run_id,
        "host": lf_common.host_url(secrets),
        "health": {"status": health_st, "body": health_body},
        "legacy_api_checks": {
            "/api/public/traces": {"status": v1_traces_st, "body": v1_traces_body},
            "/api/public/observations": {"status": v1_obs_st, "body": v1_obs_body},
        },
        "models": model_summary,
        "totals": {
            "scenarios": len(SCENARIOS),
            "sent_spans": total_sent_spans,
            "sent_traces": len(expected_trace_ids),
            "stored_observations": sum(len(r["stored_observations"]) for r in results),
        },
        "results": results,
    }

    out_path = os.path.join(HERE, "raw_otlp_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, default=str)
    print(f"\nSaved {out_path}", flush=True)

    for srv in (srv_ant, srv_oai, srv_gem):
        srv.shutdown()


if __name__ == "__main__":
    main()
