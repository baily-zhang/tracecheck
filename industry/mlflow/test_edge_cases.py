"""Targeted edge-case checks for MLflow Tracing:
1. OTLP parent-child nested spans both carrying gen_ai.usage.* (finding #20 counterpart).
2. Does MLflow autologging register a global OTel TracerProvider (triggering Anthropic SDK 2.x native span)?
   And what happens when OTEL_EXPORTER_OTLP_ENDPOINT is set with mlflow.anthropic.autolog()?
3. Exact package versions resolved by uv for all test stacks.
4. Check whether reasoning tokens appear in any span attribute of autolog traces, and check SQLite storage size for 8MB OpenInference span.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))

MLFLOW_URI = os.environ.get("MLFLOW_TRACKING_URI", "http://127.0.0.1:41100")
OTLP_ENDPOINT = f"{MLFLOW_URI}/v1/traces"


def test_parent_child_usage_otlp() -> dict:
    """Send parent LLM span + child LLM span (both with gen_ai.usage.*) via OTLP/HTTP to MLflow."""
    import mlflow
    from mlflow import MlflowClient

    mlflow.set_tracking_uri(MLFLOW_URI)
    client = MlflowClient(tracking_uri=MLFLOW_URI)
    exp_id = client.create_experiment(f"edge-parent-child-otlp-{int(time.time()*1000)}")

    code = f"""
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

provider = TracerProvider()
exp = OTLPSpanExporter(endpoint={OTLP_ENDPOINT!r}, headers={{"x-mlflow-experiment-id": {exp_id!r}}})
provider.add_span_processor(SimpleSpanProcessor(exp))
tracer = provider.get_tracer("edge.test")
with tracer.start_as_current_span("manual.chat") as parent:
    parent.set_attribute("gen_ai.operation.name", "chat")
    parent.set_attribute("gen_ai.provider.name", "openai")
    parent.set_attribute("gen_ai.response.model", "gpt-5")
    parent.set_attribute("gen_ai.usage.input_tokens", 2006)
    parent.set_attribute("gen_ai.usage.cache_read.input_tokens", 1920)
    parent.set_attribute("gen_ai.usage.output_tokens", 300)
    with tracer.start_as_current_span("auto.chat") as child:
        child.set_attribute("gen_ai.operation.name", "chat")
        child.set_attribute("gen_ai.provider.name", "openai")
        child.set_attribute("gen_ai.response.model", "gpt-5")
        child.set_attribute("gen_ai.usage.input_tokens", 2006)
        child.set_attribute("gen_ai.usage.cache_read.input_tokens", 1920)
        child.set_attribute("gen_ai.usage.output_tokens", 300)
provider.shutdown()
"""
    proc = subprocess.run(
        [
            "uv", "run", "-q", "--no-project",
            "--with", "opentelemetry-sdk",
            "--with", "opentelemetry-exporter-otlp-proto-http",
            "python", "-c", code,
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr)
    time.sleep(0.4)
    traces = client.search_traces(locations=[exp_id], max_results=10)
    out = []
    for t in traces:
        out.append({
            "trace_id": t.info.trace_id,
            "token_usage": t.info.token_usage,
            "trace_cost": t.info.trace_metadata.get("mlflow.trace.cost"),
            "spans": [
                {
                    "name": sp.name,
                    "parent_id": sp.parent_id,
                    "token_usage": sp.attributes.get("mlflow.chat.tokenUsage"),
                    "cost": sp.attributes.get("mlflow.llm.cost"),
                }
                for sp in t.data.spans
            ],
        })
    return {"trace_count": len(out), "traces": out}


def test_mlflow_otel_provider_and_anthropic() -> dict:
    """Check what TracerProvider MLflow sets globally and whether Anthropic SDK native span fires
    when user configures OTEL_EXPORTER_OTLP_TRACES_ENDPOINT alongside mlflow.anthropic.autolog()."""
    import mock_anthropic

    server = mock_anthropic.serve(41125)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    mock_url = "http://127.0.0.1:41125"

    code = f"""
import json, mlflow
from opentelemetry import trace
mlflow.set_tracking_uri({MLFLOW_URI!r})
exp = mlflow.set_experiment("edge-anth-provider-" + str(id(mlflow)))
mlflow.anthropic.autolog()
prov_before = type(trace.get_tracer_provider()).__name__
import anthropic
c = anthropic.Anthropic(api_key="test-key", base_url={mock_url!r})
c.messages.create(
    model="claude-sonnet-4-5", max_tokens=200,
    messages=[{{"role": "user", "content": "hi"}}],
    extra_headers={{"x-tracecheck-scenario": "cache_read"}},
)
prov_after = type(trace.get_tracer_provider()).__name__
mlflow.flush_trace_async_logging(terminate=True)
print(json.dumps({{"exp_id": exp.experiment_id, "prov_before": prov_before, "prov_after": prov_after}}))
"""
    # Mode A: default MLflow tracing
    env_a = os.environ.copy()
    env_a["MLFLOW_DISABLE_AGENT_HINT"] = "1"
    proc_a = subprocess.run(
        ["uv", "run", "-q", "--no-project", "--with", "mlflow", "--with", "anthropic", "python", "-c", code],
        capture_output=True, text=True, env=env_a,
    )
    info_a = json.loads(proc_a.stdout.strip().splitlines()[-1])

    # Mode B: user ALSO has global OTel TracerProvider exporting to MLflow OTLP (common hybrid setup)
    import mlflow
    from mlflow import MlflowClient
    mlflow.set_tracking_uri(MLFLOW_URI)
    client = MlflowClient(tracking_uri=MLFLOW_URI)
    exp_b = client.create_experiment(f"edge-anth-hybrid-{int(time.time()*1000)}")
    code_b = f"""
import json, mlflow
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

provider = TracerProvider()
provider.add_span_processor(SimpleSpanProcessor(
    OTLPSpanExporter(endpoint={OTLP_ENDPOINT!r}, headers={{"x-mlflow-experiment-id": {exp_b!r}}})
))
trace.set_tracer_provider(provider)

mlflow.set_tracking_uri({MLFLOW_URI!r})
mlflow.set_experiment(experiment_id={exp_b!r})
mlflow.anthropic.autolog()

import anthropic
c = anthropic.Anthropic(api_key="test-key", base_url={mock_url!r})
c.messages.create(
    model="claude-sonnet-4-5", max_tokens=200,
    messages=[{{"role": "user", "content": "hi"}}],
    extra_headers={{"x-tracecheck-scenario": "cache_read"}},
)
mlflow.flush_trace_async_logging(terminate=True)
provider.shutdown()
print(json.dumps({{"exp_id": {exp_b!r}}}))
"""
    proc_b = subprocess.run(
        [
            "uv", "run", "-q", "--no-project",
            "--with", "mlflow", "--with", "anthropic",
            "--with", "opentelemetry-sdk", "--with", "opentelemetry-exporter-otlp-proto-http",
            "python", "-c", code_b,
        ],
        capture_output=True, text=True, env=env_a,
    )
    if proc_b.returncode != 0:
        raise RuntimeError(proc_b.stderr)
    time.sleep(0.5)
    traces_b = client.search_traces(locations=[exp_b], max_results=20)
    b_summary = [
        {
            "trace_id": t.info.trace_id,
            "token_usage": t.info.token_usage,
            "trace_cost": t.info.trace_metadata.get("mlflow.trace.cost"),
            "spans": [{"name": sp.name, "parent_id": sp.parent_id} for sp in t.data.spans],
        }
        for t in traces_b
    ]
    server.shutdown()
    return {"default_autolog_provider": info_a, "hybrid_global_otel_plus_autolog": b_summary}


def collect_versions() -> dict:
    pkgs = [
        "mlflow",
        "anthropic",
        "openai",
        "google-genai",
        "opentelemetry-sdk",
        "opentelemetry-exporter-otlp-proto-http",
        "opentelemetry-instrumentation-anthropic",
        "openinference-instrumentation-anthropic",
        "opentelemetry-instrumentation-openai",
        "openinference-instrumentation-openai",
        "opentelemetry-instrumentation-google-generativeai",
        "openinference-instrumentation-google-genai",
    ]
    # Query in small compatible groups so uv resolves identically to our test runs
    groups = [
        ["mlflow", "anthropic", "openai", "google-genai", "opentelemetry-sdk", "opentelemetry-exporter-otlp-proto-http"],
        ["anthropic", "opentelemetry-instrumentation-anthropic", "openinference-instrumentation-anthropic"],
        ["openai", "opentelemetry-instrumentation-openai", "openinference-instrumentation-openai"],
        ["google-genai", "opentelemetry-instrumentation-google-generativeai", "openinference-instrumentation-google-genai"],
    ]
    vers = {}
    for g in groups:
        cmd = ["uv", "run", "-q", "--no-project"]
        for p in g:
            cmd += ["--with", p]
        cmd += [
            "python", "-c",
            "import importlib.metadata, json; "
            f"print(json.dumps({{p: importlib.metadata.version(p) for p in {g!r}}}))",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
        vers.update(json.loads(proc.stdout.strip().splitlines()[-1]))
    return vers


def check_8mb_storage_amplification() -> dict:
    db_path = HERE / "_tmp_mlflow.db"
    if not db_path.exists():
        return {}
    con = sqlite3.connect(str(db_path))
    cur = con.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [r[0] for r in cur.fetchall()]
    max_content = None
    if "spans" in tables:
        cur.execute("SELECT name, length(content) FROM spans ORDER BY length(content) DESC LIMIT 5")
        max_content = cur.fetchall()
    con.close()
    return {"db_size_bytes": db_path.stat().st_size, "top_spans_content_bytes": max_content}


def main() -> None:
    out = {}
    print("1) Parent-child nested usage OTLP test ...", flush=True)
    out["parent_child_otlp"] = test_parent_child_usage_otlp()
    print("  ->", json.dumps(out["parent_child_otlp"]), flush=True)

    print("2) MLflow autolog global TracerProvider & hybrid OTel test ...", flush=True)
    out["anth_provider_hybrid"] = test_mlflow_otel_provider_and_anthropic()
    print("  ->", json.dumps(out["anth_provider_hybrid"]), flush=True)

    print("3) Package versions ...", flush=True)
    out["versions"] = collect_versions()
    print("  ->", json.dumps(out["versions"], indent=2), flush=True)

    print("4) SQLite storage check for 8MB spans ...", flush=True)
    out["sqlite_storage"] = check_8mb_storage_amplification()
    print("  ->", json.dumps(out["sqlite_storage"]), flush=True)

    (HERE / "raw_edge_cases.json").write_text(json.dumps(out, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
