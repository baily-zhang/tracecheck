"""Run Grafana Cloud Agent Observability full scenario matrix + targeted OTel attribute probes.

All traffic uses local mocks on host ports 46011-46013 (within assigned 46000-46099).
Total generations sent is kept well below 1% of the 30,000/month Free tier allowance.
Reads back server-calculated costs (`agento11y_generation_cost_usd_total`),
catalog prices (`agento11y_model_price_usd_per_1k_tokens`), Tempo spans, and billing metrics.
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
RUN_ONE_REL = os.path.join("industry", "grafana-agent-o11y", "run_one.py")
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import ao_common
import mock_anthropic
import mock_gemini
import mock_openai

OTEL_BASE_PKGS = [
    "opentelemetry-sdk==1.45.3",
    "opentelemetry-exporter-otlp-proto-http==1.45.3",
]
PROVIDER_LATEST_PKGS = [
    "anthropic==2.15.0",
    "openai==3.61.0",
    "google-genai==3.6.1",
]
STACK_UV_PKGS = {
    "openllmetry": PROVIDER_LATEST_PKGS + OTEL_BASE_PKGS + [
        "opentelemetry-instrumentation-anthropic==0.63.1",
        "opentelemetry-instrumentation-openai==0.63.1",
        "opentelemetry-instrumentation-google-generativeai==0.63.1",
    ],
    "openinference": PROVIDER_LATEST_PKGS + OTEL_BASE_PKGS + [
        "openinference-instrumentation-anthropic==3.3.9",
        "openinference-instrumentation-openai==0.1.77",
        "openinference-instrumentation-google-genai==1.6.7",
    ],
    "sdk_only": PROVIDER_LATEST_PKGS + OTEL_BASE_PKGS,
    "agento11y": ["anthropic==1.17.0", "openai==2.54.0", "google-genai==1.75.0"] + OTEL_BASE_PKGS + [
        "agento11y==0.23.0",
        "agento11y-anthropic==0.23.0",
        "agento11y-openai==0.23.0",
        "agento11y-gemini==0.23.0",
    ],
    "probes": OTEL_BASE_PKGS,
}
OPENLIT_PKGS = ["openlit==1.45.0"] + PROVIDER_LATEST_PKGS + OTEL_BASE_PKGS


def build_openlit_override_venv(venv_dir: str) -> str:
    """Create an isolated venv with openlit==1.45.0 forced onto latest provider SDKs via overrides.txt."""
    subprocess.run(["uv", "venv", "-q", venv_dir], check=True)
    py = os.path.join(venv_dir, "bin", "python")
    subprocess.run(
        [
            "uv", "pip", "install", "-q",
            "--python", py,
            "--override", os.path.join(HERE, "overrides.txt"),
            *OPENLIT_PKGS,
        ],
        check=True,
    )
    return py


def stack_python_cmd(stack: str, openlit_python: str | None = None) -> list[str]:
    """Return command prefix to launch Python for a given stack via `uv run --no-project --with ...`.

    Supports optional prebuilt venv override via `AGENTO11Y_PYTHON_<STACK>` (or `AGENTO11Y_OPENLIT_PYTHON`).
    """
    env_override = os.environ.get(f"AGENTO11Y_PYTHON_{stack.upper()}")
    if env_override:
        return [env_override]
    if stack == "openlit":
        py = os.environ.get("AGENTO11Y_OPENLIT_PYTHON") or openlit_python
        if not py:
            raise RuntimeError(
                "openlit requires an override venv (set AGENTO11Y_OPENLIT_PYTHON or let main() build one)"
            )
        return [py]
    cmd = ["uv", "run", "-q", "--no-project"]
    for pkg in STACK_UV_PKGS[stack]:
        cmd += ["--with", pkg]
    cmd.append("python")
    return cmd

RUN_ID = time.strftime("%m%d%H%M%S")

# (provider, stack, case_id, anthropic_otel_off, slug)
SCENARIOS = [
    # --- Anthropic: openllmetry (default SDK 2.15 tracing ON -> 2 spans per call) ---
    ("anthropic", "openllmetry", "create/cache_write", False, "anth-ollm-cw"),
    ("anthropic", "openllmetry", "create/cache_read", False, "anth-ollm-cr"),
    ("anthropic", "openllmetry", "create_stream/cumulative", False, "anth-ollm-stream"),
    ("anthropic", "openllmetry", "create/thinking", False, "anth-ollm-think"),
    ("anthropic", "openllmetry", "create/cache_write_1h", False, "anth-ollm-cw1h"),
    # --- Anthropic: openllmetry control (SDK tracing OFF -> 1 span) ---
    ("anthropic", "openllmetry", "create/cache_write", True, "anth-ollm-nootel-cw"),
    ("anthropic", "openllmetry", "create/cache_read", True, "anth-ollm-nootel-cr"),
    ("anthropic", "openllmetry", "create/cache_write_1h", True, "anth-ollm-nootel-cw1h"),
    # --- Anthropic: SDK 2.15 native span only (isolate SDK native span pricing) ---
    ("anthropic", "sdk_only", "create/cache_write", False, "anth-sdkonly-cw"),
    ("anthropic", "sdk_only", "create/cache_read", False, "anth-sdkonly-cr"),
    ("anthropic", "sdk_only", "create/cache_write_1h", False, "anth-sdkonly-cw1h"),
    # --- Anthropic: openinference ---
    ("anthropic", "openinference", "create/cache_write", False, "anth-oinf-cw"),
    ("anthropic", "openinference", "create/cache_read", False, "anth-oinf-cr"),
    ("anthropic", "openinference", "create_stream/cumulative", False, "anth-oinf-stream"),
    ("anthropic", "openinference", "create/thinking", False, "anth-oinf-think"),
    ("anthropic", "openinference", "create/cache_write_1h", False, "anth-oinf-cw1h"),
    # --- Anthropic: openlit (default SDK 2.15 tracing ON -> 2 spans parent-child) ---
    ("anthropic", "openlit", "create/cache_write", False, "anth-olit-cw"),
    ("anthropic", "openlit", "create/cache_read", False, "anth-olit-cr"),
    ("anthropic", "openlit", "create_stream/cumulative", False, "anth-olit-stream"),
    ("anthropic", "openlit", "create/thinking", False, "anth-olit-think"),
    ("anthropic", "openlit", "create/cache_write_1h", False, "anth-olit-cw1h"),
    # --- Anthropic: openlit control (SDK tracing OFF -> 1 span, exclusive input!) ---
    ("anthropic", "openlit", "create/cache_write", True, "anth-olit-nootel-cw"),
    ("anthropic", "openlit", "create/cache_read", True, "anth-olit-nootel-cr"),
    # --- Anthropic: agento11y native SDK ---
    ("anthropic", "agento11y", "create/cache_write", False, "anth-aosdk-cw"),
    ("anthropic", "agento11y", "create/cache_read", False, "anth-aosdk-cr"),
    ("anthropic", "agento11y", "create_stream/cumulative", False, "anth-aosdk-stream"),
    ("anthropic", "agento11y", "create_stream_events_only/cumulative", False, "anth-aosdk-streamevt"),
    ("anthropic", "agento11y", "create/thinking", False, "anth-aosdk-think"),
    ("anthropic", "agento11y", "create/cache_write_1h", False, "anth-aosdk-cw1h"),

    # --- OpenAI: 3 scenarios x 4 stacks (+ stream_usage control for agento11y) ---
    ("openai", "openllmetry", "chat/cached", False, "oai-ollm-cached"),
    ("openai", "openllmetry", "chat/reasoning", False, "oai-ollm-reas"),
    ("openai", "openllmetry", "chat_stream_no_usage/cached", False, "oai-ollm-nousg"),
    ("openai", "openinference", "chat/cached", False, "oai-oinf-cached"),
    ("openai", "openinference", "chat/reasoning", False, "oai-oinf-reas"),
    ("openai", "openinference", "chat_stream_no_usage/cached", False, "oai-oinf-nousg"),
    ("openai", "openlit", "chat/cached", False, "oai-olit-cached"),
    ("openai", "openlit", "chat/reasoning", False, "oai-olit-reas"),
    ("openai", "openlit", "chat_stream_no_usage/cached", False, "oai-olit-nousg"),
    ("openai", "agento11y", "chat/cached", False, "oai-aosdk-cached"),
    ("openai", "agento11y", "chat/reasoning", False, "oai-aosdk-reas"),
    ("openai", "agento11y", "chat_stream_no_usage/cached", False, "oai-aosdk-nousg"),
    ("openai", "agento11y", "chat_stream_usage/cached", False, "oai-aosdk-strusg"),

    # --- Gemini: thinking x 4 stacks + cached control ---
    ("gemini", "openinference", "generate/thinking", False, "gem-oinf-think"),
    ("gemini", "openllmetry", "generate/thinking", False, "gem-ollm-think"),
    ("gemini", "openlit", "generate/thinking", False, "gem-olit-think"),
    ("gemini", "agento11y", "generate/thinking", False, "gem-aosdk-think"),
    ("gemini", "agento11y", "generate/cached", False, "gem-aosdk-cached"),
]


def run_synthetic_probes(run_id: str) -> list[dict]:
    """Send 10 tightly controlled synthetic OTel probes via uv run."""
    probe_script = r'''
import json, sys, time, uuid
sys.path.insert(0, sys.argv[1])
import ao_common
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

run_id = sys.argv[2]
secrets = ao_common.load_secrets()
auth = ao_common.otlp_auth_header(secrets)
traces_url = ao_common.get_otlp_traces_url(secrets)

def send_probe(slug, res_record, spans_spec):
    svc = f"ao-{run_id}-{slug}"
    res_attrs = {"service.name": svc}
    if res_record is not None:
        res_attrs["agento11y.record"] = res_record
    tp = TracerProvider(resource=Resource.create(res_attrs))
    tp.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(
        endpoint=traces_url, headers=auth, timeout=30
    )))
    tracer = tp.get_tracer("tracecheck-probe")
    tids = []
    if len(spans_spec) == 2 and spans_spec[0].get("_nested"):
        p_attrs = {k: v for k, v in spans_spec[0].items() if not k.startswith("_")}
        c_attrs = {k: v for k, v in spans_spec[1].items() if not k.startswith("_")}
        with tracer.start_as_current_span("parent_llm", kind=trace.SpanKind.CLIENT) as sp1:
            sp1.set_attributes(p_attrs)
            tids.append(format(sp1.get_span_context().trace_id, "032x"))
            with tracer.start_as_current_span("child_llm", kind=trace.SpanKind.CLIENT) as sp2:
                sp2.set_attributes(c_attrs)
                tids.append(format(sp2.get_span_context().trace_id, "032x"))
    else:
        for i, sp_attrs in enumerate(spans_spec):
            clean = {k: v for k, v in sp_attrs.items() if not k.startswith("_")}
            with tracer.start_as_current_span(f"probe_{i}", kind=trace.SpanKind.CLIENT) as sp:
                sp.set_attributes(clean)
                tids.append(format(sp.get_span_context().trace_id, "032x"))
    ok = tp.force_flush(30000)
    tp.shutdown()
    return {"slug": slug, "service_name": svc, "trace_ids": sorted(set(tids)), "sent_count": len(spans_spec), "flush_ok": ok}

gpt5_base = {
    "gen_ai.operation.name": "chat",
    "gen_ai.provider.name": "openai",
    "gen_ai.request.model": "gpt-5",
    "gen_ai.usage.input_tokens": 2006,
    "gen_ai.usage.cache_read.input_tokens": 1920,
    "gen_ai.usage.output_tokens": 300,
}

anth_base = {
    "gen_ai.operation.name": "chat",
    "gen_ai.provider.name": "anthropic",
    "gen_ai.request.model": "claude-sonnet-4-5",
    "gen_ai.usage.input_tokens": 1937,
    "gen_ai.usage.output_tokens": 111,
}

probes = [
    # 1. Opt-out / opt-in controls
    ("probe-no-record", None, [{**gpt5_base}]),
    ("probe-span-record-only", None, [{**gpt5_base, "agento11y.record": True}]),
    ("probe-span-record-false", "true", [{**gpt5_base, "agento11y.record": False}]),
    # 2. Anthropic cache_write attribute name & token semantics probes
    ("probe-anth-dot-cw-nosem", "true", [{**anth_base, "gen_ai.usage.cache_write.input_tokens": 1900}]),
    ("probe-anth-dot-cw-incl", "true", [{**anth_base, "gen_ai.usage.cache_write.input_tokens": 1900, "gen_ai.token.semantics": "inclusive"}]),
    ("probe-anth-creation-nosem", "true", [{**anth_base, "gen_ai.usage.cache_creation.input_tokens": 1900}]),
    ("probe-anth-under-cw-incl", "true", [{**anth_base, "gen_ai.usage.cache_write_input_tokens": 1900, "gen_ai.token.semantics": "inclusive"}]),
    ("probe-anth-1h-ttl", "true", [{
        **anth_base,
        "gen_ai.usage.cache_write.input_tokens": 1900,
        "gen_ai.token.semantics": "inclusive",
        "anthropic.usage.cache_creation.ephemeral_5m_input_tokens": 0,
        "anthropic.usage.cache_creation.ephemeral_1h_input_tokens": 1900,
    }]),
    # 3. Duplicate span probes (parent-child in 1 trace vs 2 independent traces)
    ("probe-dup-parent-child", "true", [{"_nested": True, **gpt5_base}, {**gpt5_base}]),
    ("probe-dup-two-traces", "true", [{**gpt5_base}, {**gpt5_base}]),
]

out = []
for slug, res_rec, specs in probes:
    out.append(send_probe(slug, res_rec, specs))
print(json.dumps(out))
'''
    p = subprocess.run(
        [*stack_python_cmd("probes"), "-c", probe_script, HERE, run_id],
        capture_output=True, text=True, cwd=REPO,
    )
    if p.returncode != 0:
        raise RuntimeError(f"Synthetic probes failed: {p.stderr[-1000:]}")
    return json.loads(p.stdout.strip().splitlines()[-1])


def query_prom_all(run_id: str) -> dict:
    secrets = ao_common.load_secrets()
    out = {}
    queries = {
        "cost_by_agent": f'last_over_time(agento11y_generation_cost_usd_total{{gen_ai_agent_name=~"ao-{run_id}-.*"}}[30m])',
        "cost_all_recent": 'last_over_time(agento11y_generation_cost_usd_total[30m])',
        "model_prices": 'last_over_time(agento11y_model_price_usd_per_1k_tokens[30m])',
        "recent_metric_names": 'count by (__name__) (last_over_time({__name__=~".+"}[30m]))',
    }
    for key, expr in queries.items():
        st, res = ao_common.prom_query("grafanacloud-prom", expr, secrets=secrets)
        out[key] = {"status": st, "result": (res.get("data") or {}).get("result", []) if isinstance(res, dict) else res}
    # Also check usage billing metric (scrub account identifiers before saving)
    st_u, res_u = ao_common.prom_query(
        "grafanacloud-usage",
        'last_over_time(grafanacloud_agent_observability_instance_generation_items_per_second[30m])',
        secrets=secrets,
    )
    usage_result = (res_u.get("data") or {}).get("result", []) if isinstance(res_u, dict) else res_u
    if isinstance(usage_result, list):
        for item in usage_result:
            metric = item.get("metric")
            if isinstance(metric, dict):
                if "id" in metric:
                    metric["id"] = "<instance-id>"
                if "org_id" in metric:
                    metric["org_id"] = "<org-id>"
                if "stack_id" in metric:
                    metric["stack_id"] = "<instance-id>"
    out["usage_gen_rate"] = {
        "status": st_u,
        "result": usage_result,
    }
    return out


def main():
    srv_a = mock_anthropic.serve(ao_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(ao_common.PORT_OPENAI)
    srv_g = mock_gemini.serve(ao_common.PORT_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    base_urls = {
        "anthropic": f"http://127.0.0.1:{ao_common.PORT_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{ao_common.PORT_OPENAI}",
        "gemini": f"http://127.0.0.1:{ao_common.PORT_GEMINI}",
    }

    start_ts = int(time.time())
    runs = []
    total_spans_sent = 0
    openlit_tmp = None
    openlit_python = os.environ.get("AGENTO11Y_OPENLIT_PYTHON") or os.environ.get("AGENTO11Y_PYTHON_OPENLIT")
    try:
        if any(stack == "openlit" for _, stack, _, _, _ in SCENARIOS) and not openlit_python:
            openlit_tmp = tempfile.TemporaryDirectory(prefix="tracecheck-ao-openlit-")
            print("Building temporary OpenLIT override venv via uv...", flush=True)
            openlit_python = build_openlit_override_venv(openlit_tmp.name)

        for idx, (prov, stack, case_id, anth_off, slug) in enumerate(SCENARIOS, 1):
            svc = f"ao-{RUN_ID}-{slug}"
            cmd = [
                *stack_python_cmd(stack, openlit_python=openlit_python),
                RUN_ONE_REL,
                prov, stack, case_id, base_urls[prov], svc,
            ]
            if anth_off:
                cmd.append("--anthropic-otel-off")
            p = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO)
            stderr_tail = (p.stderr.strip()[-500:] if p.stderr else "").replace(REPO + os.sep, "")
            if p.returncode != 0:
                print(f"[{idx}/{len(SCENARIOS)}] FAIL {svc}: rc={p.returncode} {stderr_tail}", flush=True)
                runs.append({"slug": slug, "service_name": svc, "provider": prov, "stack": stack,
                             "case_id": case_id, "rc": p.returncode, "stderr": stderr_tail})
                continue
            data = json.loads(p.stdout.strip().splitlines()[-1])
            data["slug"] = slug
            data["stderr_tail"] = stderr_tail
            runs.append(data)
            total_spans_sent += len(data["sent_spans"])
            print(f"[{idx}/{len(SCENARIOS)}] SENT {svc}: spans={len(data['sent_spans'])}, "
                  f"gens={len(data['captured_generations'])}, err={data['error']}", flush=True)
    finally:
        for srv in (srv_a, srv_o, srv_g):
            srv.shutdown()
        if openlit_tmp is not None:
            openlit_tmp.cleanup()

    print("Running 10 synthetic OTel probes...", flush=True)
    probes = run_synthetic_probes(RUN_ID)
    for pr in probes:
        total_spans_sent += pr["sent_count"]
        print(f"  PROBE {pr['slug']}: spans={pr['sent_count']} ok={pr['flush_ok']}", flush=True)

    print(f"Total spans sent in this run: {total_spans_sent}. Waiting 180s for Agent Observability ingest & Mimir flush...", flush=True)
    # Poll every 30s up to 210s, tracking convergence of cost series count
    prev_cnt = -1
    stable_rounds = 0
    prom_snapshot = {}
    for step in range(1, 8):
        time.sleep(30)
        prom_snapshot = query_prom_all(RUN_ID)
        cnt = len(prom_snapshot["cost_by_agent"]["result"])
        prices_cnt = len(prom_snapshot["model_prices"]["result"])
        print(f"  [+{step*30}s] cost_series={cnt}, model_price_series={prices_cnt}", flush=True)
        if cnt > 0 and cnt == prev_cnt:
            stable_rounds += 1
            if stable_rounds >= 2:
                break
        else:
            stable_rounds = 0
        prev_cnt = cnt

    # Also read back Tempo traces for a representative set (all runs)
    secrets = ao_common.load_secrets()
    for r in runs:
        if "sent_spans" not in r:
            continue
        tids = sorted({s["trace_id"] for s in r["sent_spans"]})
        tempo_spans_total = 0
        tempo_scopes = []
        for tid in tids:
            st, tspans = ao_common.wait_for_trace("grafanacloud-traces", tid, timeout=10, secrets=secrets)
            if st == 200 and isinstance(tspans, list):
                tempo_spans_total += len(tspans)
                tempo_scopes.extend([sp.get("scope") for sp in tspans])
        r["tempo_stored_spans"] = tempo_spans_total
        r["tempo_scopes"] = tempo_scopes

    # Attach cost_by_agent directly to each run & probe
    cost_map = {}
    for item in prom_snapshot["cost_by_agent"]["result"]:
        m = item["metric"]
        ag = m.get("gen_ai_agent_name")
        cost_map.setdefault(ag, []).append({
            "provider": m.get("gen_ai_provider_name"),
            "model": m.get("gen_ai_request_model"),
            "context_tier": m.get("context_tier"),
            "cost_usd": float(item["value"][1]),
        })
    for r in runs:
        r["agento11y_cost_series"] = cost_map.get(r["service_name"], [])
    for pr in probes:
        pr["agento11y_cost_series"] = cost_map.get(pr["service_name"], [])

    out_path = os.path.join(HERE, "raw_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({
            "run_id": RUN_ID,
            "start_ts": start_ts,
            "end_ts": int(time.time()),
            "total_spans_sent": total_spans_sent,
            "runs": runs,
            "probes": probes,
            "prom_snapshot": prom_snapshot,
        }, f, indent=2)
    print(f"Saved {out_path}. Cost series found: {len(cost_map)}", flush=True)


if __name__ == "__main__":
    main()
