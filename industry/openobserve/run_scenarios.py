"""Run tracecheck scenarios against OpenObserve v1.2.0 and compare stored fields & cost with ground truth.

Writes raw results to industry/openobserve/raw_scenarios.json.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))

import check
import check_gemini
import check_openai
import mock_anthropic
import mock_gemini
import mock_openai

O2_HTTP = "http://127.0.0.1:42080"
O2_USER = "root@example.com"
O2_PASS = "Complexpass#123"
O2_B64 = base64.b64encode(f"{O2_USER}:{O2_PASS}".encode()).decode()

# Ground-truth unit prices ($ per token), matching OpenObserve's built-in table and PROTOCOL.md / README.md.
# Note: Anthropic 1h cache write official price is 2x base input ($6/M for claude-sonnet-4-5);
# 5m cache write is 1.25x ($3.75/M).
PRICES = {
    "claude-sonnet-4-5": {
        "input": 3.0e-6,
        "cache_write_5m": 3.75e-6,
        "cache_write_1h": 6.0e-6,
        "cache_read": 0.3e-6,
        "output": 15.0e-6,
    },
    "gpt-5": {
        "input": 1.25e-6,
        "cache_read": 0.125e-6,
        "output": 10.0e-6,
    },
    "gemini-2.5-pro": {
        "input": 1.25e-6,
        "cache_read": 0.125e-6,
        "output": 10.0e-6,
    },
}


def o2_request(path: str, method: str = "GET", payload: dict | None = None) -> dict | list:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Authorization": f"Basic {O2_B64}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{O2_HTTP}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def o2_search_stream(stream_name: str, start_us: int, end_us: int, size: int = 200) -> list[dict]:
    body = {
        "query": {
            "sql": f'SELECT * FROM "{stream_name}"',
            "start_time": start_us,
            "end_time": end_us,
            "from": 0,
            "size": size,
        }
    }
    res = o2_request("/api/default/_search?type=traces", method="POST", payload=body)
    return res.get("hits", [])


def anthropic_truth(scenario: str) -> dict:
    u = mock_anthropic.SCENARIOS[scenario]
    p = PRICES["claude-sonnet-4-5"]
    inp = u["input_tokens"]
    cw = u["cache_creation_input_tokens"]
    cr = u["cache_read_input_tokens"]
    out = u["output_tokens"]
    thinking = u.get("output_tokens_details", {}).get("thinking_tokens", 0)
    cc_split = u.get("cache_creation", {})
    cw_5m = cc_split.get("ephemeral_5m_input_tokens", cw)
    cw_1h = cc_split.get("ephemeral_1h_input_tokens", 0)
    cost = (
        inp * p["input"]
        + cw_5m * p["cache_write_5m"]
        + cw_1h * p["cache_write_1h"]
        + cr * p["cache_read"]
        + out * p["output"]
    )
    return {
        "model": "claude-sonnet-4-5",
        "input_total": inp + cw + cr,
        "input_uncached": inp,
        "cache_read": cr,
        "cache_write": cw,
        "cache_write_5m": cw_5m,
        "cache_write_1h": cw_1h,
        "output": out,
        "reasoning": thinking,
        "total": inp + cw + cr + out,
        "cost": round(cost, 9),
    }


def openai_truth(case_id: str, scenario: str) -> dict:
    if case_id.startswith("chat_stream_no_usage"):
        return {
            "model": "gpt-5",
            "input_total": None,
            "input_uncached": None,
            "cache_read": None,
            "cache_write": None,
            "output": None,
            "reasoning": None,
            "total": None,
            "cost": 0.0,
            "no_usage": True,
        }
    u = mock_openai.SCENARIOS[scenario]
    p = PRICES["gpt-5"]
    uncached = u["prompt"] - u["cached"]
    cost = uncached * p["input"] + u["cached"] * p["cache_read"] + u["completion"] * p["output"]
    return {
        "model": "gpt-5",
        "input_total": u["prompt"],
        "input_uncached": uncached,
        "cache_read": u["cached"],
        "cache_write": 0,
        "output": u["completion"],
        "reasoning": u["reasoning"],
        "total": u["prompt"] + u["completion"],
        "cost": round(cost, 9),
    }


def gemini_truth(scenario: str) -> dict:
    u = mock_gemini.SCENARIOS[scenario]
    p = PRICES["gemini-2.5-pro"]
    uncached = u["prompt"] - u["cached"]
    out_total = u["candidates"] + u["thoughts"]
    cost = uncached * p["input"] + u["cached"] * p["cache_read"] + out_total * p["output"]
    return {
        "model": "gemini-2.5-pro",
        "input_total": u["prompt"],
        "input_uncached": uncached,
        "cache_read": u["cached"],
        "cache_write": 0,
        "output": out_total,
        "reasoning": u["thoughts"],
        "total": u["prompt"] + out_total,
        "cost": round(cost, 9),
    }


def extract_stored_span(hit: dict) -> dict:
    """Keep all relevant token, cost, model, scope, trace/span metadata (drop giant prompt bodies)."""
    out = {}
    for k, v in sorted(hit.items()):
        if any(
            kw in k.lower()
            for kw in (
                "token",
                "cost",
                "price",
                "pricing",
                "cache",
                "reason",
                "think",
                "model",
                "gen_ai",
                "llm_",
                "anthropic",
                "openai",
                "openinference",
                "span_id",
                "parent_span_id",
                "trace_id",
                "operation_name",
                "service_name",
                "scope",
                "status",
                "duration",
            )
        ):
            if isinstance(v, str) and len(v) > 300:
                out[k] = f"<len={len(v)}>"
            else:
                out[k] = v
    return out


def run_provider_stack(
    provider_name: str,
    stack_name: str,
    stack_tuple: tuple,
    mock_url: str,
    only_filter: str,
    want_cases: list[str],
    stream_name: str,
) -> dict:
    os.environ["TRACECHECK_OTLP_ENDPOINT"] = f"{O2_HTTP}/api/default/v1/traces"
    os.environ.pop("TRACECHECK_OTLP_PROTOCOL", None)
    os.environ.pop("TRACECHECK_BATCH", None)
    os.environ["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = (
        f"Authorization=Basic%20{O2_B64},stream-name={stream_name}"
    )
    os.environ["TRACECHECK_ONLY"] = only_filter

    t_start_us = int(time.time() * 1_000_000) - 5_000_000
    err: list[str] = []
    # run_case.py must be invoked from REPO_ROOT
    prev_cwd = os.getcwd()
    os.chdir(REPO_ROOT)
    try:
        sent_results = check.run(
            stack_name,
            mock_url,
            extra_pkgs=["opentelemetry-exporter-otlp-proto-http"],
            stack=stack_tuple,
            stderr=err,
        )
    finally:
        os.chdir(prev_cwd)

    # Wait briefly for OpenObserve WAL/index visibility
    time.sleep(2.5)
    t_end_us = int(time.time() * 1_000_000) + 60_000_000
    hits = o2_search_stream(stream_name, t_start_us, t_end_us, size=500)

    # Index hits by span_id (and also group by trace_id)
    hits_by_span = {h.get("span_id"): h for h in hits}
    hits_by_trace: dict[str, list[dict]] = {}
    for h in hits:
        hits_by_trace.setdefault(h.get("trace_id", ""), []).append(h)

    # Also query OpenObserve GenAI / LLM helper endpoints for this stream
    data_health = None
    unpriced = None
    traces_latest = None
    try:
        q = urllib.parse.urlencode(
            {
                "stream_name": stream_name,
                "start_time": t_start_us,
                "end_time": t_end_us,
                "refresh": "true",
                "include_samples": "true",
            }
        )
        data_health = o2_request(f"/api/default/gen_ai/data_health?{q}")
    except Exception as e:
        data_health = {"error": str(e)}
    try:
        q = urllib.parse.urlencode(
            {
                "stream_name": stream_name,
                "start_time": t_start_us,
                "end_time": t_end_us,
            }
        )
        unpriced = o2_request(f"/api/default/llm/models/unpriced?{q}")
    except Exception as e:
        unpriced = {"error": str(e)}
    try:
        q = urllib.parse.urlencode(
            {
                "start_time": t_start_us,
                "end_time": t_end_us,
                "size": 50,
            }
        )
        traces_latest = o2_request(f"/api/default/{stream_name}/traces/latest?{q}")
    except Exception as e:
        traces_latest = {"error": str(e)}

    cases_out = []
    for r in sent_results:
        cid = r["case"]
        if want_cases and cid not in want_cases:
            continue
        if provider_name == "anthropic":
            truth = anthropic_truth(r["scenario"])
        elif provider_name == "openai":
            truth = openai_truth(cid, r["scenario"])
        else:
            truth = gemini_truth(r["scenario"])

        sent_spans = r["spans"]
        trace_ids = sorted({s["trace"] for s in sent_spans})
        stored_for_case = []
        for tid in trace_ids:
            for h in hits_by_trace.get(tid, []):
                stored_for_case.append(extract_stored_span(h))

        # Check span_id match completeness
        sent_ids = {s["id"] for s in sent_spans}
        stored_ids = {h["span_id"] for h in stored_for_case if "span_id" in h}

        # Aggregate OpenObserve's normalized gen_ai_usage_* fields across all stored spans for this call
        sum_in = sum(float(h.get("gen_ai_usage_input_tokens") or 0) for h in stored_for_case)
        sum_out = sum(float(h.get("gen_ai_usage_output_tokens") or 0) for h in stored_for_case)
        sum_cr = sum(float(h.get("gen_ai_usage_cache_read_input_tokens") or 0) for h in stored_for_case)
        sum_cw = sum(float(h.get("gen_ai_usage_cache_creation_input_tokens") or 0) for h in stored_for_case)
        sum_total = sum(float(h.get("gen_ai_usage_total_tokens") or 0) for h in stored_for_case)
        sum_cost = sum(float(h.get("gen_ai_usage_cost") or 0) for h in stored_for_case)

        cases_out.append(
            {
                "provider": provider_name,
                "stack": stack_name,
                "case": cid,
                "scenario": r["scenario"],
                "stream": stream_name,
                "error": r["error"],
                "truth": truth,
                "sent_span_count": len(sent_spans),
                "stored_span_count": len(stored_for_case),
                "missing_span_ids": sorted(sent_ids - stored_ids),
                "sent_spans": sent_spans,
                "stored_spans": stored_for_case,
                "o2_sum": {
                    "input_tokens": sum_in,
                    "output_tokens": sum_out,
                    "cache_read_input_tokens": sum_cr,
                    "cache_creation_input_tokens": sum_cw,
                    "total_tokens": sum_total,
                    "cost": round(sum_cost, 9),
                },
            }
        )

    return {
        "provider": provider_name,
        "stack": stack_name,
        "stream": stream_name,
        "total_stream_hits": len(hits),
        "stderr_tail": err[0][-500:] if err else "",
        "data_health": data_health,
        "unpriced": unpriced,
        "traces_latest_count": len(traces_latest.get("hits", [])) if isinstance(traces_latest, dict) else None,
        "traces_latest_sample": (traces_latest.get("hits", [])[:2] if isinstance(traces_latest, dict) else traces_latest),
        "cases": cases_out,
    }


def main() -> None:
    srv_anth = mock_anthropic.serve(42010)
    srv_oai = mock_openai.serve(42011)
    srv_gem = mock_gemini.serve(42012)
    for srv in (srv_anth, srv_oai, srv_gem):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    anth_cases = [
        "create/cache_write",
        "create/cache_read",
        "create_stream/cumulative",
        "create/thinking",
        "create/cache_write_1h",
        "create/cache_write_mixed",
    ]
    oai_cases = [
        "chat/cached",
        "chat/reasoning",
        "chat_stream_no_usage/cached",
        "chat_stream_usage/reasoning",
        "responses/reasoning",
    ]
    gem_cases = [
        "generate/cached",
        "generate/thinking",
    ]

    runs = []
    # 1. Anthropic x openllmetry, openinference
    for st in ("openllmetry", "openinference"):
        print(f"Running anthropic x {st} ...", flush=True)
        runs.append(
            run_provider_stack(
                "anthropic",
                st,
                check.STACKS[st],
                "http://127.0.0.1:42010",
                "create/cache_write,create/cache_read,create_stream/cumulative,create/thinking",
                anth_cases,
                f"ind_anth_{st}",
            )
        )

    # 2. OpenAI x openllmetry, openinference
    for st in ("openllmetry", "openinference"):
        print(f"Running openai x {st} ...", flush=True)
        runs.append(
            run_provider_stack(
                "openai",
                st,
                check_openai.STACKS[st],
                "http://127.0.0.1:42011",
                "chat/cached,chat/reasoning,chat_stream_no_usage/cached,chat_stream_usage/reasoning,responses/reasoning",
                oai_cases,
                f"ind_oai_{st}",
            )
        )

    # 3. Gemini x openinference, openllmetry
    for st in ("openinference", "openllmetry"):
        print(f"Running gemini x {st} ...", flush=True)
        runs.append(
            run_provider_stack(
                "gemini",
                st,
                check_gemini.STACKS[st],
                "http://127.0.0.1:42012",
                "generate/cached,generate/thinking",
                gem_cases,
                f"ind_gem_{st}",
            )
        )

    out_path = HERE / "raw_scenarios.json"
    out_path.write_text(json.dumps({"runs": runs}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved raw results to {out_path}", flush=True)

    # Print quick summary table
    print("\n=== SUMMARY ===")
    for run in runs:
        print(f"\n[{run['provider']} x {run['stack']}] stream={run['stream']} hits={run['total_stream_hits']}")
        for c in run["cases"]:
            t = c["truth"]
            s = c["o2_sum"]
            ratio = (s["cost"] / t["cost"]) if t["cost"] else (0.0 if s["cost"] == 0 else float("inf"))
            print(
                f"  {c['case']:28s} spans={c['stored_span_count']}/{c['sent_span_count']} "
                f"in={int(s['input_tokens'])}/{t['input_total']} "
                f"cr={int(s['cache_read_input_tokens'])}/{t['cache_read']} "
                f"cw={int(s['cache_creation_input_tokens'])}/{t['cache_write']} "
                f"out={int(s['output_tokens'])}/{t['output']} "
                f"cost=${s['cost']:.6f}/${t['cost']:.6f} ({ratio:.3f}x)"
            )


if __name__ == "__main__":
    main()
