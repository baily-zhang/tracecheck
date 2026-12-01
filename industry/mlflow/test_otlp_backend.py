"""Test MLflow Tracing OTLP backend (/v1/traces) ingestion, token usage, and cost calculation.

Sends spans produced by real SDK + instrumentation stacks (via repo's run_case.py)
to a local MLflow server's OTLP/HTTP endpoint and reads back stored traces/spans
via MlflowClient to compare against ground truth.

Usage:
    uv run --no-project --with mlflow python industry/mlflow/test_otlp_backend.py
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))

import mlflow
from mlflow import MlflowClient

import check
import check_gemini
import check_openai
import mock_anthropic
import mock_gemini
import mock_openai

MLFLOW_URI = os.environ.get("MLFLOW_TRACKING_URI", "http://127.0.0.1:41100")
OTLP_ENDPOINT = f"{MLFLOW_URI}/v1/traces"

# Fixed ports within assigned host range 41100-41199
PORT_ANTHROPIC = 41111
PORT_OPENAI = 41112
PORT_GEMINI = 41113


def truth_anthropic(scenario: str) -> dict:
    u = mock_anthropic.SCENARIOS[scenario]
    reg_in = u["input_tokens"]
    cw = u["cache_creation_input_tokens"]
    cr = u["cache_read_input_tokens"]
    out = u["output_tokens"]
    thinking = u.get("output_tokens_details", {}).get("thinking_tokens", 0)
    cc = u.get("cache_creation")
    if cc:
        cw_5m = cc.get("ephemeral_5m_input_tokens", 0)
        cw_1h = cc.get("ephemeral_1h_input_tokens", 0)
    else:
        cw_5m = cw
        cw_1h = 0
    total_in = reg_in + cw + cr
    # Official claude-sonnet-4-5 list prices (also MLflow builtin prices):
    # input $3/M, cache_read $0.30/M, cache_write_5m $3.75/M, cache_write_1h $6/M, output $15/M
    cost = (reg_in * 3.0 + cr * 0.30 + cw_5m * 3.75 + cw_1h * 6.0 + out * 15.0) / 1e6
    return {
        "input_tokens": total_in,
        "regular_input": reg_in,
        "cache_read_input_tokens": cr,
        "cache_creation_input_tokens": cw,
        "cache_creation_5m": cw_5m,
        "cache_creation_1h": cw_1h,
        "output_tokens": out,
        "reasoning_tokens": thinking,
        "total_tokens": total_in + out,
        "cost_usd": round(cost, 9),
    }


def truth_openai(case_id: str, scenario: str) -> dict:
    if case_id.startswith("chat_stream_no_usage"):
        return {
            "input_tokens": 0,
            "cache_read_input_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
            "total_tokens": 0,
            "cost_usd": 0.0,
            "no_usage": True,
        }
    u = mock_openai.SCENARIOS[scenario]
    reg_in = u["prompt"] - u["cached"]
    # Official gpt-5 prices (also MLflow builtin): input $1.25/M, cached $0.125/M, output $10/M
    cost = (reg_in * 1.25 + u["cached"] * 0.125 + u["completion"] * 10.0) / 1e6
    return {
        "input_tokens": u["prompt"],
        "cache_read_input_tokens": u["cached"],
        "output_tokens": u["completion"],
        "reasoning_tokens": u["reasoning"],
        "total_tokens": u["prompt"] + u["completion"],
        "cost_usd": round(cost, 9),
    }


def truth_gemini(scenario: str) -> dict:
    u = mock_gemini.SCENARIOS[scenario]
    reg_in = u["prompt"] - u["cached"]
    out = u["candidates"] + u["thoughts"]
    # Official gemini-2.5-pro prices (also MLflow builtin): input $1.25/M, cached $0.125/M, output $10/M
    cost = (reg_in * 1.25 + u["cached"] * 0.125 + out * 10.0) / 1e6
    return {
        "input_tokens": u["prompt"],
        "cache_read_input_tokens": u["cached"],
        "output_tokens": out,
        "reasoning_tokens": u["thoughts"],
        "total_tokens": u["prompt"] + out,
        "cost_usd": round(cost, 9),
    }


def extract_trace_record(trace) -> dict:
    info = trace.info
    spans_out = []
    for sp in trace.data.spans:
        attrs = dict(sp.attributes or {})
        interesting = {}
        for k, v in attrs.items():
            if (
                k.startswith("mlflow.")
                or "token" in k
                or "usage" in k
                or "cost" in k
                or "model" in k
                or "provider" in k
                or "system" in k
                or "operation" in k
                or "span.kind" in k
            ):
                if k not in ("mlflow.spanInputs", "mlflow.spanOutputs"):
                    interesting[k] = v
        spans_out.append({
            "name": sp.name,
            "span_id": sp.span_id,
            "parent_id": sp.parent_id,
            "span_type": sp.span_type,
            "status": str(sp.status),
            "token_usage": attrs.get("mlflow.chat.tokenUsage"),
            "cost": attrs.get("mlflow.llm.cost"),
            "model": attrs.get("mlflow.llm.model"),
            "provider": attrs.get("mlflow.llm.provider"),
            "attrs": interesting,
        })
    return {
        "trace_id": info.trace_id,
        "state": str(info.state),
        "token_usage": info.token_usage,
        "trace_metadata": dict(info.trace_metadata or {}),
        "tags": dict(info.tags or {}),
        "span_count": len(spans_out),
        "spans": spans_out,
    }


def run_one(
    client: MlflowClient,
    provider: str,
    stack_label: str,
    stack_tuple: tuple,
    base_url: str,
    case_id: str,
    truth: dict,
    extra_env: dict[str, str] | None = None,
) -> dict:
    exp_name = f"otlp-{provider}-{stack_label}-{case_id}-{int(time.time()*1000)}"
    exp_id = client.create_experiment(exp_name)

    old_env = {}
    new_env = {
        "TRACECHECK_OTLP_ENDPOINT": OTLP_ENDPOINT,
        "OTEL_EXPORTER_OTLP_TRACES_HEADERS": f"x-mlflow-experiment-id={exp_id}",
        "TRACECHECK_ONLY": case_id,
        "TRACECHECK_BATCH": "0",
    }
    if extra_env:
        new_env.update(extra_env)

    # Clear potentially interfering env vars
    for k in ("TRACECHECK_OTLP_PROTOCOL", "ANTHROPIC_OPEN_TELEMETRY", "TRACECHECK_OUTER_SPAN"):
        if k in os.environ:
            old_env[k] = os.environ[k]
            del os.environ[k]
    for k, v in new_env.items():
        if k in os.environ:
            old_env[k] = os.environ[k]
        os.environ[k] = v

    stderr_buf: list[str] = []
    run_err = None
    sent_results = []
    try:
        sent_results = check.run(
            stack_label,
            base_url,
            extra_pkgs=["opentelemetry-exporter-otlp-proto-http"],
            stack=stack_tuple,
            stderr=stderr_buf,
        )
    except Exception as e:
        run_err = str(e)
    finally:
        for k in new_env:
            if k in old_env:
                os.environ[k] = old_env[k]
            else:
                os.environ.pop(k, None)
        for k, v in old_env.items():
            os.environ[k] = v

    # Give server a moment to persist
    time.sleep(0.3)
    traces = client.search_traces(locations=[exp_id], max_results=50)
    all_stored_traces = [extract_trace_record(t) for t in traces]

    # Match the exact case from sent_results (TRACECHECK_ONLY is substring match, so filter exact)
    exact_sent = [r for r in sent_results if r["case"] == case_id]
    sent_spans = exact_sent[0]["spans"] if exact_sent else []
    sent_span_ids = {s["id"] for s in sent_spans}
    stored_traces = [
        t for t in all_stored_traces if {sp["span_id"] for sp in t["spans"]} & sent_span_ids
    ]

    # Aggregate stored tokens & costs across all traces in this experiment
    stored_span_count = sum(t["span_count"] for t in stored_traces)
    agg_tokens = {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "cache_creation_input_tokens_above_1hr": 0,
    }
    has_any_token_usage = False
    for t in stored_traces:
        tu = t["token_usage"] or {}
        if tu:
            has_any_token_usage = True
        for k in agg_tokens:
            if k in tu and tu[k] is not None:
                agg_tokens[k] += tu[k]

    agg_span_cost = {"input_cost": 0.0, "output_cost": 0.0, "total_cost": 0.0}
    priced_span_count = 0
    for t in stored_traces:
        for sp in t["spans"]:
            if sp["cost"]:
                priced_span_count += 1
                for k in agg_span_cost:
                    agg_span_cost[k] += float(sp["cost"].get(k, 0.0))

    # Check if trace_metadata also has cost
    trace_meta_costs = [
        t["trace_metadata"].get("mlflow.trace.cost")
        for t in stored_traces
        if "mlflow.trace.cost" in t["trace_metadata"]
    ]

    return {
        "provider": provider,
        "stack": stack_label,
        "case": case_id,
        "experiment_id": exp_id,
        "extra_env": extra_env or {},
        "truth": truth,
        "run_error": run_err,
        "stderr_tail": (stderr_buf[0][-500:] if stderr_buf and stderr_buf[0] else ""),
        "sent_span_count": len(sent_spans),
        "sent_spans": sent_spans,
        "stored_trace_count": len(stored_traces),
        "stored_span_count": stored_span_count,
        "has_any_token_usage": has_any_token_usage,
        "stored_tokens_sum": agg_tokens,
        "priced_span_count": priced_span_count,
        "stored_span_cost_sum": {k: round(v, 9) for k, v in agg_span_cost.items()},
        "trace_meta_costs": trace_meta_costs,
        "stored_traces": stored_traces,
    }


def main() -> None:
    os.chdir(REPO_ROOT)
    mlflow.set_tracking_uri(MLFLOW_URI)
    client = MlflowClient(tracking_uri=MLFLOW_URI)

    # Start local mock provider servers on assigned ports
    s_anth = mock_anthropic.serve(PORT_ANTHROPIC)
    s_oai = mock_openai.serve(PORT_OPENAI)
    s_gem = mock_gemini.serve(PORT_GEMINI)
    for s in (s_anth, s_oai, s_gem):
        threading.Thread(target=s.serve_forever, daemon=True).start()

    url_anth = f"http://127.0.0.1:{PORT_ANTHROPIC}"
    url_oai = f"http://127.0.0.1:{PORT_OPENAI}"
    url_gem = f"http://127.0.0.1:{PORT_GEMINI}"

    records: list[dict] = []

    # 1. Anthropic scenarios
    anth_cases = [
        ("create/cache_write", "cache_write"),
        ("create/cache_read", "cache_read"),
        ("create_stream/cumulative", "cache_read"),
        ("create/thinking", "thinking"),
        ("create/cache_write_1h", "cache_write_1h"),
        ("create/cache_write_mixed", "cache_write_mixed"),
    ]
    anth_stacks = [
        ("openllmetry", check.STACKS["openllmetry"], {}),
        ("openinference", check.STACKS["openinference"], {}),
        ("openllmetry_nosdk", check.STACKS["openllmetry"], {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        ("sdk_native_only", ([], [], "sdk"), {}),
    ]
    for stack_label, stack_tuple, extra_env in anth_stacks:
        # For control stacks, run representative subset to save time while covering all key edge cases
        cases_to_run = anth_cases
        if stack_label == "openllmetry_nosdk":
            cases_to_run = [
                ("create/cache_write", "cache_write"),
                ("create/cache_read", "cache_read"),
                ("create_stream/cumulative", "cache_read"),
                ("create/thinking", "thinking"),
                ("create/cache_write_1h", "cache_write_1h"),
            ]
        elif stack_label == "sdk_native_only":
            cases_to_run = [
                ("create/cache_read", "cache_read"),
                ("create/thinking", "thinking"),
                ("create/cache_write_1h", "cache_write_1h"),
            ]
        for case_id, scen in cases_to_run:
            print(f"[OTLP] anthropic | {stack_label} | {case_id} ...", flush=True)
            rec = run_one(client, "anthropic", stack_label, stack_tuple, url_anth, case_id, truth_anthropic(scen), extra_env)
            records.append(rec)
            print(
                f"   sent={rec['sent_span_count']} stored={rec['stored_trace_count']}t/{rec['stored_span_count']}s "
                f"tok={rec['stored_tokens_sum']} cost={rec['stored_span_cost_sum']['total_cost']} "
                f"(truth_cost={rec['truth']['cost_usd']})",
                flush=True,
            )

    # 2. OpenAI scenarios
    oai_cases = [
        ("chat/cached", "cached"),
        ("chat/reasoning", "reasoning"),
        ("chat_stream_no_usage/cached", "cached"),
        ("chat_stream_usage/cached", "cached"),
        ("responses/cached", "cached"),
        ("responses/reasoning", "reasoning"),
    ]
    for stack_label in ("openllmetry", "openinference"):
        for case_id, scen in oai_cases:
            print(f"[OTLP] openai | {stack_label} | {case_id} ...", flush=True)
            rec = run_one(
                client, "openai", stack_label, check_openai.STACKS[stack_label], url_oai, case_id, truth_openai(case_id, scen)
            )
            records.append(rec)
            print(
                f"   sent={rec['sent_span_count']} stored={rec['stored_trace_count']}t/{rec['stored_span_count']}s "
                f"tok={rec['stored_tokens_sum']} cost={rec['stored_span_cost_sum']['total_cost']} "
                f"(truth_cost={rec['truth']['cost_usd']})",
                flush=True,
            )

    # 3. Gemini scenarios
    gem_cases = [
        ("generate/thinking", "thinking"),
        ("generate/cached", "cached"),
        ("stream/thinking", "thinking"),
    ]
    for stack_label in ("openinference", "openllmetry"):
        for case_id, scen in gem_cases:
            print(f"[OTLP] gemini | {stack_label} | {case_id} ...", flush=True)
            rec = run_one(
                client, "gemini", stack_label, check_gemini.STACKS[stack_label], url_gem, case_id, truth_gemini(scen)
            )
            records.append(rec)
            print(
                f"   sent={rec['sent_span_count']} stored={rec['stored_trace_count']}t/{rec['stored_span_count']}s "
                f"tok={rec['stored_tokens_sum']} cost={rec['stored_span_cost_sum']['total_cost']} "
                f"(truth_cost={rec['truth']['cost_usd']})",
                flush=True,
            )

    out_path = HERE / "raw_otlp_backend.json"
    out_path.write_text(json.dumps({"mlflow_version": mlflow.__version__, "records": records}, indent=2), encoding="utf-8")
    print(f"\nSaved {len(records)} records to {out_path}")

    for s in (s_anth, s_oai, s_gem):
        s.shutdown()


if __name__ == "__main__":
    main()
