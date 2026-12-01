"""Run tracecheck OTLP scenarios against self-hosted Laminar and compare ClickHouse records with ground truth.

Usage:
    python3 industry/laminar/run_otlp_tests.py [--http-port 44400] [--grpc-port 44401] [--ch-port 44423]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))
os.chdir(REPO_ROOT)

import check
import check_gemini
import check_openai
import mock_anthropic
import mock_gemini
import mock_openai

RAW_API_KEY = "lmnr_test_key_" + "a" * 50
PROJECT_ID = "22222222-2222-2222-2222-222222222222"
WORKSPACE_ID = "11111111-1111-1111-1111-111111111111"

# Ground-truth prices per token (matching Laminar's built-in `model_costs` table)
PRICES = {
    "claude-sonnet-4-5": {
        "input": 3.0 / 1e6,
        "output": 15.0 / 1e6,
        "cache_read": 0.30 / 1e6,
        "cache_write_5m": 3.75 / 1e6,
        "cache_write_1h": 6.0 / 1e6,
    },
    "gpt-5": {
        "input": 1.25 / 1e6,
        "output": 10.0 / 1e6,
        "cache_read": 0.125 / 1e6,
    },
    "gemini-2.5-pro": {
        "input": 1.25 / 1e6,
        "output": 10.0 / 1e6,
        "cache_read": 0.125 / 1e6,
    },
}


def ensure_api_key(pg_container: str = "ind-laminar-postgres") -> str:
    key_hash = hashlib.sha3_256(RAW_API_KEY.encode()).hexdigest()
    shorthand = f"{RAW_API_KEY[:4]}...{RAW_API_KEY[-4:]}"
    sql = f"""
    INSERT INTO workspaces (id, name, tier_id)
      VALUES ('{WORKSPACE_ID}', 'tracecheck-ws', 1) ON CONFLICT (id) DO NOTHING;
    INSERT INTO projects (id, name, workspace_id)
      VALUES ('{PROJECT_ID}', 'tracecheck-proj', '{WORKSPACE_ID}') ON CONFLICT (id) DO NOTHING;
    INSERT INTO project_api_keys (project_id, name, shorthand, hash, is_ingest_only)
      SELECT '{PROJECT_ID}', 'tracecheck-key', '{shorthand}', '{key_hash}', false
      WHERE NOT EXISTS (SELECT 1 FROM project_api_keys WHERE hash = '{key_hash}');
    """
    res = subprocess.run(
        ["docker", "exec", "-i", pg_container, "psql", "-U", "postgres", "-d", "postgres"],
        input=sql, text=True, capture_output=True, check=True,
    )
    return RAW_API_KEY


def ch_query(sql: str, ch_port: int = 44423) -> list[dict]:
    url = f"http://127.0.0.1:{ch_port}/?user=ch_user&password=ch_passwd"
    req = urllib.request.Request(url, data=(sql + "\nFORMAT JSONEachRow").encode("utf-8"), method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        text = resp.read().decode("utf-8").strip()
    if not text:
        return []
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def wait_for_traces(trace_ids: set[str], ch_port: int, expected_min: int = 1, timeout: float = 15.0) -> list[dict]:
    if not trace_ids:
        return []
    in_list = ", ".join(f"'{tid}'" for tid in sorted(trace_ids))
    sql = f"""
    SELECT
        lower(replaceAll(toString(trace_id), '-', '')) AS trace_hex,
        lower(replaceAll(toString(span_id), '-', '')) AS span_hex,
        lower(replaceAll(toString(parent_span_id), '-', '')) AS parent_hex,
        name,
        span_type,
        model,
        provider,
        request_model,
        response_model,
        input_tokens,
        output_tokens,
        total_tokens,
        cache_read_input_tokens,
        cache_creation_input_tokens,
        reasoning_tokens,
        input_cost,
        output_cost,
        total_cost,
        status,
        size_bytes,
        original_size_bytes,
        input_offloaded,
        output_offloaded,
        attributes
    FROM spans
    WHERE project_id = '{PROJECT_ID}'
      AND lower(replaceAll(toString(trace_id), '-', '')) IN ({in_list})
    ORDER BY start_time ASC
    """
    deadline = time.time() + timeout
    last_rows: list[dict] = []
    stable_ticks = 0
    while time.time() < deadline:
        rows = ch_query(sql, ch_port)
        if len(rows) >= expected_min:
            if len(rows) == len(last_rows):
                stable_ticks += 1
                if stable_ticks >= 3:
                    return rows
            else:
                stable_ticks = 0
        last_rows = rows
        time.sleep(0.5)
    return last_rows


def query_traces_agg(trace_ids: set[str], ch_port: int) -> list[dict]:
    if not trace_ids:
        return []
    in_list = ", ".join(f"'{tid}'" for tid in sorted(trace_ids))
    sql = f"""
    SELECT
        lower(replaceAll(toString(id), '-', '')) AS trace_hex,
        sum(num_spans) AS num_spans,
        sum(input_tokens) AS input_tokens,
        sum(output_tokens) AS output_tokens,
        sum(total_tokens) AS total_tokens,
        sum(cache_read_input_tokens) AS cache_read_input_tokens,
        sum(cache_creation_input_tokens) AS cache_creation_input_tokens,
        sum(reasoning_tokens) AS reasoning_tokens,
        sum(input_cost) AS input_cost,
        sum(output_cost) AS output_cost,
        sum(total_cost) AS total_cost
    FROM traces_agg
    WHERE project_id = '{PROJECT_ID}'
      AND lower(replaceAll(toString(id), '-', '')) IN ({in_list})
    GROUP BY id
    """
    return ch_query(sql, ch_port)


def truth_anthropic(scenario: str) -> dict:
    u = mock_anthropic.SCENARIOS[scenario]
    p = PRICES["claude-sonnet-4-5"]
    inp = u["input_tokens"]
    cr = u["cache_read_input_tokens"]
    cw = u["cache_creation_input_tokens"]
    out = u["output_tokens"]
    reasoning = u.get("output_tokens_details", {}).get("thinking_tokens", 0)
    cc = u.get("cache_creation")
    if cc:
        cw_5m = cc.get("ephemeral_5m_input_tokens", 0)
        cw_1h = cc.get("ephemeral_1h_input_tokens", 0)
    else:
        cw_5m = cw
        cw_1h = 0
    in_cost = inp * p["input"] + cr * p["cache_read"] + cw_5m * p["cache_write_5m"] + cw_1h * p["cache_write_1h"]
    out_cost = out * p["output"]
    return {
        "model": "claude-sonnet-4-5",
        "non_cached_input": inp,
        "total_input": inp + cr + cw,
        "cache_read": cr,
        "cache_write": cw,
        "cache_write_5m": cw_5m,
        "cache_write_1h": cw_1h,
        "output": out,
        "reasoning": reasoning,
        "total": inp + cr + cw + out,
        "input_cost": in_cost,
        "output_cost": out_cost,
        "total_cost": in_cost + out_cost,
    }


def truth_openai(case_id: str, scenario: str) -> dict:
    if case_id.startswith("chat_stream_no_usage"):
        return {
            "model": "gpt-5",
            "non_cached_input": 0,
            "total_input": 0,
            "cache_read": 0,
            "cache_write": 0,
            "output": 0,
            "reasoning": 0,
            "total": 0,
            "input_cost": 0.0,
            "output_cost": 0.0,
            "total_cost": 0.0,
            "no_usage": True,
        }
    u = mock_openai.SCENARIOS[scenario]
    p = PRICES["gpt-5"]
    non_cached = u["prompt"] - u["cached"]
    in_cost = non_cached * p["input"] + u["cached"] * p["cache_read"]
    out_cost = u["completion"] * p["output"]
    return {
        "model": "gpt-5",
        "non_cached_input": non_cached,
        "total_input": u["prompt"],
        "cache_read": u["cached"],
        "cache_write": 0,
        "output": u["completion"],
        "reasoning": u["reasoning"],
        "total": u["prompt"] + u["completion"],
        "input_cost": in_cost,
        "output_cost": out_cost,
        "total_cost": in_cost + out_cost,
    }


def truth_gemini(scenario: str) -> dict:
    u = mock_gemini.SCENARIOS[scenario]
    p = PRICES["gemini-2.5-pro"]
    non_cached = u["prompt"] - u["cached"]
    total_out = u["candidates"] + u["thoughts"]
    in_cost = non_cached * p["input"] + u["cached"] * p["cache_read"]
    out_cost = total_out * p["output"]
    return {
        "model": "gemini-2.5-pro",
        "non_cached_input": non_cached,
        "total_input": u["prompt"],
        "cache_read": u["cached"],
        "cache_write": 0,
        "output": total_out,
        "reasoning": u["thoughts"],
        "total": u["prompt"] + total_out,
        "input_cost": in_cost,
        "output_cost": out_cost,
        "total_cost": in_cost + out_cost,
    }


def run_suite(
    provider_name: str,
    stack_name: str,
    stack_tuple: tuple,
    base_url: str,
    only_filter: str,
    endpoint: str,
    protocol: str,
    ch_port: int,
    extra_env: dict[str, str] | None = None,
) -> list[dict]:
    old_env = os.environ.copy()
    try:
        os.environ["TRACECHECK_OTLP_ENDPOINT"] = endpoint
        os.environ["TRACECHECK_OTLP_PROTOCOL"] = protocol
        os.environ["TRACECHECK_ONLY"] = only_filter
        os.environ["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = f"authorization=Bearer%20{RAW_API_KEY}"
        os.environ.pop("TRACECHECK_BATCH", None)
        if extra_env:
            os.environ.update(extra_env)

        otlp_pkg = (
            "opentelemetry-exporter-otlp-proto-grpc"
            if protocol == "grpc"
            else "opentelemetry-exporter-otlp-proto-http"
        )
        stderr_buf: list[str] = []
        results = check.run(
            stack_name,
            base_url,
            extra_pkgs=[otlp_pkg],
            stack=stack_tuple,
            stderr=stderr_buf,
        )
    finally:
        os.environ.clear()
        os.environ.update(old_env)

    # Collect all trace IDs across this run
    all_tids: set[str] = set()
    total_sent = 0
    for r in results:
        for s in r["spans"]:
            all_tids.add(s["trace"])
            total_sent += 1

    stored_rows = wait_for_traces(all_tids, ch_port, expected_min=total_sent, timeout=15.0)
    traces_agg_rows = query_traces_agg(all_tids, ch_port)

    by_trace: dict[str, list[dict]] = {}
    for row in stored_rows:
        by_trace.setdefault(row["trace_hex"], []).append(row)
    agg_by_trace = {row["trace_hex"]: row for row in traces_agg_rows}

    records = []
    for r in results:
        case_id = r["case"]
        scenario = r["scenario"]
        sent_spans = r["spans"]
        case_tids = list(dict.fromkeys(s["trace"] for s in sent_spans))
        ch_spans = []
        ch_agg = []
        for tid in case_tids:
            ch_spans.extend(by_trace.get(tid, []))
            if tid in agg_by_trace:
                ch_agg.append(agg_by_trace[tid])

        if provider_name == "anthropic":
            truth = truth_anthropic(scenario)
        elif provider_name == "openai":
            truth = truth_openai(case_id, scenario)
        else:
            truth = truth_gemini(scenario)

        sum_in = sum(int(x["input_tokens"]) for x in ch_spans)
        sum_out = sum(int(x["output_tokens"]) for x in ch_spans)
        sum_tot = sum(int(x["total_tokens"]) for x in ch_spans)
        sum_cr = sum(int(x["cache_read_input_tokens"]) for x in ch_spans)
        sum_cw = sum(int(x["cache_creation_input_tokens"]) for x in ch_spans)
        sum_reas = sum(int(x["reasoning_tokens"]) for x in ch_spans)
        sum_in_cost = sum(float(x["input_cost"]) for x in ch_spans)
        sum_out_cost = sum(float(x["output_cost"]) for x in ch_spans)
        sum_tot_cost = sum(float(x["total_cost"]) for x in ch_spans)

        ratio = (sum_tot_cost / truth["total_cost"]) if truth["total_cost"] > 0 else None

        rec = {
            "provider": provider_name,
            "stack": stack_name,
            "protocol": protocol,
            "case": case_id,
            "scenario": scenario,
            "error": r["error"],
            "stderr_tail": stderr_buf[0][-500:] if stderr_buf else "",
            "sent_spans": sent_spans,
            "stored_spans_count": len(ch_spans),
            "stored_spans": ch_spans,
            "traces_agg": ch_agg,
            "truth": truth,
            "stored_sum": {
                "input_tokens": sum_in,
                "output_tokens": sum_out,
                "total_tokens": sum_tot,
                "cache_read_input_tokens": sum_cr,
                "cache_creation_input_tokens": sum_cw,
                "reasoning_tokens": sum_reas,
                "input_cost": sum_in_cost,
                "output_cost": sum_out_cost,
                "total_cost": sum_tot_cost,
            },
            "cost_ratio": ratio,
        }
        records.append(rec)
    return records


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--http-port", type=int, default=44400)
    parser.add_argument("--grpc-port", type=int, default=44401)
    parser.add_argument("--ch-port", type=int, default=44423)
    parser.add_argument("--mock-base-port", type=int, default=44501)
    args = parser.parse_args()

    ensure_api_key()

    # Start mocks on assigned host port range
    srv_anth = mock_anthropic.serve(args.mock_base_port)
    srv_oai = mock_openai.serve(args.mock_base_port + 1)
    srv_gem = mock_gemini.serve(args.mock_base_port + 2)
    for srv in (srv_anth, srv_oai, srv_gem):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    url_anth = f"http://127.0.0.1:{args.mock_base_port}"
    url_oai = f"http://127.0.0.1:{args.mock_base_port + 1}"
    url_gem = f"http://127.0.0.1:{args.mock_base_port + 2}"
    http_ep = f"http://127.0.0.1:{args.http_port}/v1/traces"
    grpc_ep = f"http://127.0.0.1:{args.grpc_port}"

    all_records: list[dict] = []

    anth_cases = "create/cache_write,create/cache_read,create_stream/cumulative,create/thinking,create/cache_write_1h,create/cache_write_mixed"
    anth_stacks = [
        ("openllmetry", check.STACKS["openllmetry"], None),
        ("openllmetry+nosdk", check.STACKS["openllmetry"], {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        ("openinference", check.STACKS["openinference"], None),
        ("sdk-native-only", ([], [], "sdk"), None),
    ]
    for sname, stuple, env_extra in anth_stacks:
        print(f"==> Anthropic | {sname} | http ...", flush=True)
        recs = run_suite("anthropic", sname, stuple, url_anth, anth_cases, http_ep, "http", args.ch_port, env_extra)
        all_records.extend(recs)
        for r in recs:
            s = r["stored_sum"]
            t = r["truth"]
            ratio_s = f"{r['cost_ratio']:.3f}x" if r["cost_ratio"] is not None else "n/a"
            print(
                f"    {r['case']:28s} spans={len(r['sent_spans'])}->{r['stored_spans_count']} "
                f"in={s['input_tokens']}(t:{t['total_input']}/{t['non_cached_input']}) "
                f"cr={s['cache_read_input_tokens']}(t:{t['cache_read']}) "
                f"cw={s['cache_creation_input_tokens']}(t:{t['cache_write']}) "
                f"out={s['output_tokens']}(t:{t['output']}) reas={s['reasoning_tokens']}(t:{t['reasoning']}) "
                f"cost=${s['total_cost']:.6f}(t:${t['total_cost']:.6f}, {ratio_s})",
                flush=True,
            )

    # Also test gRPC ingestion on Anthropic openinference
    print("==> Anthropic | openinference | grpc ...", flush=True)
    recs = run_suite(
        "anthropic", "openinference-grpc", check.STACKS["openinference"], url_anth,
        "create/cache_read,create/cache_write_1h", grpc_ep, "grpc", args.ch_port,
    )
    all_records.extend(recs)
    for r in recs:
        s = r["stored_sum"]
        t = r["truth"]
        ratio_s = f"{r['cost_ratio']:.3f}x" if r["cost_ratio"] is not None else "n/a"
        print(
            f"    {r['case']:28s} spans={len(r['sent_spans'])}->{r['stored_spans_count']} "
            f"in={s['input_tokens']} cr={s['cache_read_input_tokens']} cw={s['cache_creation_input_tokens']} "
            f"out={s['output_tokens']} cost=${s['total_cost']:.6f}({ratio_s})",
            flush=True,
        )

    oai_cases = "chat/cached,chat/reasoning,chat_stream_no_usage/cached,chat_stream_usage/cached,responses/cached,responses/reasoning"
    for sname in ("openllmetry", "openinference"):
        print(f"==> OpenAI | {sname} | http ...", flush=True)
        recs = run_suite("openai", sname, check_openai.STACKS[sname], url_oai, oai_cases, http_ep, "http", args.ch_port)
        all_records.extend(recs)
        for r in recs:
            s = r["stored_sum"]
            t = r["truth"]
            ratio_s = f"{r['cost_ratio']:.3f}x" if r["cost_ratio"] is not None else "n/a"
            print(
                f"    {r['case']:28s} spans={len(r['sent_spans'])}->{r['stored_spans_count']} "
                f"in={s['input_tokens']}(t:{t['total_input']}/{t['non_cached_input']}) "
                f"cr={s['cache_read_input_tokens']}(t:{t['cache_read']}) "
                f"out={s['output_tokens']}(t:{t['output']}) reas={s['reasoning_tokens']}(t:{t['reasoning']}) "
                f"cost=${s['total_cost']:.6f}(t:${t['total_cost']:.6f}, {ratio_s})",
                flush=True,
            )

    gem_cases = "generate/thinking,generate/cached"
    for sname in ("openinference", "openllmetry", "otel-contrib@genai2"):
        print(f"==> Gemini | {sname} | http ...", flush=True)
        recs = run_suite("gemini", sname, check_gemini.STACKS[sname], url_gem, gem_cases, http_ep, "http", args.ch_port)
        all_records.extend(recs)
        for r in recs:
            s = r["stored_sum"]
            t = r["truth"]
            ratio_s = f"{r['cost_ratio']:.3f}x" if r["cost_ratio"] is not None else "n/a"
            print(
                f"    {r['case']:28s} spans={len(r['sent_spans'])}->{r['stored_spans_count']} "
                f"in={s['input_tokens']}(t:{t['total_input']}/{t['non_cached_input']}) "
                f"cr={s['cache_read_input_tokens']}(t:{t['cache_read']}) "
                f"out={s['output_tokens']}(t:{t['output']}) reas={s['reasoning_tokens']}(t:{t['reasoning']}) "
                f"cost=${s['total_cost']:.6f}(t:${t['total_cost']:.6f}, {ratio_s})",
                flush=True,
            )

    out_path = HERE / "otlp_results.json"
    out_path.write_text(json.dumps(all_records, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved {len(all_records)} records to {out_path}", flush=True)


if __name__ == "__main__":
    main()
