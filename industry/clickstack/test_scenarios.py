#!/usr/bin/env python3
"""Run minimum LLM scenario set against ClickStack 2.47.0 and verify via ClickHouse SQL.

- Reuses tracecheck's check.py / check_openai.py / check_gemini.py / mock_*.py without modifying them.
- Binds mock servers strictly within host port range 42100-42199 (42191-42193).
- Sends spans via OTLP/HTTP (127.0.0.1:42118/v1/traces) and cross-checks OTLP/gRPC (127.0.0.1:42117).
- Queries ClickHouse `default.otel_traces` directly via SQL for:
  1) Exact span counts & duplicate spans
  2) Attribute preservation, ClickHouse column/value types, truncation check
  3) Exact evaluation of ClickStack 2.47.0's built-in `/llm` dashboard SQL expressions & bundled price catalog
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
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

CONTAINER = "ind-clickstack-main"
OTLP_HTTP = "http://127.0.0.1:42118/v1/traces"
OTLP_GRPC = "http://127.0.0.1:42117"
API_KEY = "tracecheck-local-key"

MOCK_ANTHROPIC_PORT = 42191
MOCK_OPENAI_PORT = 42192
MOCK_GEMINI_PORT = 42193

# Exact ClickStack 2.47.0 `/llm` SQL expressions extracted from
# /app/packages/app/packages/app/.next/static/chunks/pages/llm-befd3ebcb575a29c.js
CS_MODEL_KEYS = ["gen_ai.response.model", "gen_ai.request.model", "llm.model_name", "ai.model.id"]
CS_INPUT_KEYS = [
    "gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens",
    "llm.token_count.prompt", "ai.usage.inputTokens", "ai.usage.promptTokens", "input_tokens",
]
CS_OUTPUT_KEYS = [
    "gen_ai.usage.output_tokens", "gen_ai.usage.completion_tokens",
    "llm.token_count.completion", "ai.usage.outputTokens", "ai.usage.completionTokens", "output_tokens",
]
CS_COST_KEYS = ["gen_ai.usage.cost", "llm.cost.total", "cost_usd"]
CS_CACHE_READ_KEYS = [
    "gen_ai.usage.cache_read.input_tokens", "gen_ai.usage.cached_input_tokens",
    "gen_ai.usage.input_cached_tokens", "gen_ai.usage.cache_read_input_tokens",
    "llm.token_count.prompt_details.cache_read", "ai.usage.cachedInputTokens",
    "ai.usage.inputTokenDetails.cacheReadTokens", "cache_read_tokens",
]
CS_CACHE_WRITE_KEYS = [
    "gen_ai.usage.cache_creation_input_tokens",
    "llm.token_count.prompt_details.cache_write",
    "ai.usage.inputTokenDetails.cacheWriteTokens",
    "cache_write_tokens",
    "cache_creation_tokens",
]
CS_REASONING_KEYS = [
    "gen_ai.usage.reasoning.output_tokens", "gen_ai.usage.output_reasoning_tokens",
    "gen_ai.usage.reasoning_tokens", "llm.token_count.completion_details.reasoning",
    "ai.usage.reasoningTokens", "reasoning_tokens",
]
CS_REPORTED_TOKEN_KEYS = [
    "gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens",
    "gen_ai.usage.output_tokens", "gen_ai.usage.completion_tokens",
    "llm.token_count.prompt", "llm.token_count.completion", "llm.token_count.total",
    "input_tokens", "output_tokens",
]
CS_IS_LLM_KEYS = [
    "gen_ai.operation.name", "gen_ai.system", "gen_ai.provider.name",
    "gen_ai.request.model", "gen_ai.response.model", "gen_ai.tool.name",
    "gen_ai.tool.call.id", "llm.model_name", "openinference.span.kind",
    "ai.operationId", "ai.model.id",
]

# Relevant models from ClickStack 2.47.0 bundled catalog `Y` (exact patterns & prices per token)
R_ANTHROPIC = r"^((anthropic/)?|(eu\.|us\.|apac\.|au\.|jp\.|global\.)?anthropic\.)"
Q_ANTHROPIC = r"(\[[^\]]+\])?(-v\d+(:\d+)?)?(@\d+)?$"
X_GOOGLE = r"^(google(ai)?/)?"
CS_PRICE_CATALOG = [
    ("gpt-5", r"^(openai/)?gpt-5(-chat-latest|-\d{4}-\d{2}-\d{2})?$", 1.25e-6, 10e-6, 0.125e-6, None),
    ("claude-sonnet-4-x", f"{R_ANTHROPIC}claude-sonnet-4(-[5-9])?(-latest|-\\d{{8}})?{Q_ANTHROPIC}", 3e-6, 15e-6, 0.3e-6, 3.75e-6),
    ("gemini-2.5-pro", f"{X_GOOGLE}gemini-2\\.5-pro$", 1.25e-6, 10e-6, 0.125e-6, None),
]


def ch_query_json(sql: str) -> list[dict]:
    res = subprocess.run(
        ["docker", "exec", CONTAINER, "clickhouse-client", "--format", "JSONEachRow", "-q", sql],
        capture_output=True,
        text=True,
        check=True,
    )
    rows = []
    for line in res.stdout.splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def ch_exec(sql: str) -> str:
    res = subprocess.run(
        ["docker", "exec", CONTAINER, "clickhouse-client", "-q", sql],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def sql_coalesce(keys: list[str], field: str = "SpanAttributes") -> str:
    parts = [f"nullif({field}['{k}'], '')" for k in keys]
    return f"coalesce({', '.join(parts)}, '')"


def sql_greatest_float(keys: list[str], field: str = "SpanAttributes") -> str:
    parts = [f"toFloat64OrZero({field}['{k}'])" for k in keys]
    return parts[0] if len(parts) == 1 else f"greatest({', '.join(parts)})"


def sql_multi_if(model_expr: str, selector) -> str:
    clauses = []
    for _, pattern, inp, outp, cached, cwrite in CS_PRICE_CATALOG:
        val = selector((inp, outp, cached, cwrite))
        pat = f"(?i){pattern}".replace("\\", "\\\\").replace("'", "\\'")
        clauses.append(f"match({model_expr}, '{pat}'), {val}")
    return f"multiIf({', '.join(clauses)}, 0)"


def build_clickstack_llm_sql(trace_ids: list[str]) -> str:
    model = sql_coalesce(CS_MODEL_KEYS)
    inp = sql_greatest_float(CS_INPUT_KEYS)
    outp = sql_greatest_float(CS_OUTPUT_KEYS)
    prov_cost = sql_greatest_float(CS_COST_KEYS)
    cached = sql_greatest_float(CS_CACHE_READ_KEYS)
    cwrite = sql_greatest_float(CS_CACHE_WRITE_KEYS)
    reasoning = sql_greatest_float(CS_REASONING_KEYS)
    eff_in = f"if({cached} + {cwrite} > {inp}, {inp} + {cached} + {cwrite}, {inp})"
    uncached_in = f"greatest(if({cached} + {cwrite} > {inp}, {inp}, {inp} - {cached} - {cwrite}), 0)"
    total_tok = f"({eff_in}) + ({outp})"
    est_cost = (
        f"({uncached_in}) * {sql_multi_if(model, lambda p: p[0])} + "
        f"({cached}) * {sql_multi_if(model, lambda p: p[2] if p[2] is not None else p[0])} + "
        f"({cwrite}) * {sql_multi_if(model, lambda p: p[3] if p[3] is not None else p[0])} + "
        f"({outp}) * {sql_multi_if(model, lambda p: p[1])}"
    )
    cost_usd = f"if(({prov_cost}) > 0, {prov_cost}, {est_cost})"
    is_llm = " OR ".join(f"mapContains(SpanAttributes, '{k}')" for k in CS_IS_LLM_KEYS)
    has_reported_tokens = f"{sql_coalesce(CS_REPORTED_TOKEN_KEYS)} != ''"
    ids_sql = ", ".join(f"'{tid}'" for tid in trace_ids)
    return f"""
    SELECT
        TraceId,
        SpanId,
        ParentSpanId,
        ServiceName,
        SpanName,
        ScopeName,
        ({is_llm}) AS is_llm_span,
        ({has_reported_tokens}) AS has_reported_tokens,
        {model} AS cs_model,
        {inp} AS cs_input_tokens,
        {cached} AS cs_cached_input_tokens,
        {cwrite} AS cs_cache_write_input_tokens,
        {eff_in} AS cs_effective_input_tokens,
        {uncached_in} AS cs_uncached_input_tokens,
        {outp} AS cs_output_tokens,
        {reasoning} AS cs_reasoning_tokens,
        {total_tok} AS cs_total_tokens,
        {cost_usd} AS cs_cost_usd
    FROM default.otel_traces
    WHERE TraceId IN ({ids_sql})
    ORDER BY Timestamp, SpanId
    """


def run_with_env(env_overrides: dict[str, str], fn):
    old = {}
    for k, v in env_overrides.items():
        old[k] = os.environ.get(k)
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        return fn()
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def wait_for_traces(trace_ids: set[str], expected_spans: int, timeout: float = 20.0) -> list[dict]:
    if not trace_ids:
        return []
    ids_sql = ", ".join(f"'{tid}'" for tid in sorted(trace_ids))
    deadline = time.time() + timeout
    rows = []
    while time.time() < deadline:
        rows = ch_query_json(
            f"SELECT TraceId, SpanId, ParentSpanId, SpanName, ServiceName, ScopeName, ScopeVersion, "
            f"toTypeName(SpanAttributes) AS attr_col_type, SpanAttributes, ResourceAttributes, Duration "
            f"FROM default.otel_traces WHERE TraceId IN ({ids_sql}) ORDER BY Timestamp, SpanId"
        )
        if len(rows) >= expected_spans:
            time.sleep(0.5)
            rows = ch_query_json(
                f"SELECT TraceId, SpanId, ParentSpanId, SpanName, ServiceName, ScopeName, ScopeVersion, "
                f"toTypeName(SpanAttributes) AS attr_col_type, SpanAttributes, ResourceAttributes, Duration "
                f"FROM default.otel_traces WHERE TraceId IN ({ids_sql}) ORDER BY Timestamp, SpanId"
            )
            return rows
        time.sleep(1.0)
    return rows


def truth_for_case(provider: str, case_id: str, scenario: str) -> dict:
    if provider == "anthropic":
        u = mock_anthropic.SCENARIOS[scenario]
        base_in = u["input_tokens"]
        cw = u["cache_creation_input_tokens"]
        cr = u["cache_read_input_tokens"]
        outp = u["output_tokens"]
        thinking = u.get("output_tokens_details", {}).get("thinking_tokens", 0)
        cw_detail = u.get("cache_creation", {})
        cw_1h = cw_detail.get("ephemeral_1h_input_tokens", 0)
        cw_5m = cw_detail.get("ephemeral_5m_input_tokens", cw - cw_1h)
        # claude-sonnet-4-5 list prices (matches ClickStack catalog and tracecheck README):
        # base in $3/M, 5m cw $3.75/M, 1h cw $6/M, cr $0.30/M, out $15/M
        cost = (base_in * 3.0 + cw_5m * 3.75 + cw_1h * 6.0 + cr * 0.30 + outp * 15.0) / 1e6
        return {
            "model": "claude-sonnet-4-5",
            "input": base_in + cw + cr,
            "uncached_input": base_in,
            "cache_read": cr,
            "cache_write": cw,
            "cache_write_5m": cw_5m,
            "cache_write_1h": cw_1h,
            "output": outp,
            "reasoning": thinking,
            "total": base_in + cw + cr + outp,
            "cost_usd": round(cost, 9),
        }
    if provider == "openai":
        if case_id.startswith("chat_stream_no_usage"):
            return {
                "model": "gpt-5",
                "input": None, "uncached_input": None, "cache_read": None, "cache_write": None,
                "output": None, "reasoning": None, "total": None, "cost_usd": None,
                "note": "API sends no usage without stream_options.include_usage",
            }
        u = mock_openai.SCENARIOS[scenario]
        uncached = u["prompt"] - u["cached"]
        # gpt-5: in $1.25/M, cached $0.125/M, out $10/M (reasoning included in completion)
        cost = (uncached * 1.25 + u["cached"] * 0.125 + u["completion"] * 10.0) / 1e6
        return {
            "model": "gpt-5",
            "input": u["prompt"],
            "uncached_input": uncached,
            "cache_read": u["cached"],
            "cache_write": 0,
            "output": u["completion"],
            "reasoning": u["reasoning"],
            "total": u["prompt"] + u["completion"],
            "cost_usd": round(cost, 9),
        }
    if provider == "gemini":
        u = mock_gemini.SCENARIOS[scenario]
        outp = u["candidates"] + u["thoughts"]
        uncached = u["prompt"] - u["cached"]
        # gemini-2.5-pro: in $1.25/M, cached $0.125/M, out $10/M
        cost = (uncached * 1.25 + u["cached"] * 0.125 + outp * 10.0) / 1e6
        return {
            "model": "gemini-2.5-pro",
            "input": u["prompt"],
            "uncached_input": uncached,
            "cache_read": u["cached"],
            "cache_write": 0,
            "output": outp,
            "reasoning": u["thoughts"],
            "total": u["prompt"] + outp,
            "cost_usd": round(cost, 9),
        }
    raise ValueError(provider)


def main() -> None:
    # Start mock servers on assigned host port range 42191-42193
    s_anth = mock_anthropic.serve(MOCK_ANTHROPIC_PORT)
    s_oai = mock_openai.serve(MOCK_OPENAI_PORT)
    s_gem = mock_gemini.serve(MOCK_GEMINI_PORT)
    for srv in (s_anth, s_oai, s_gem):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    url_anth = f"http://127.0.0.1:{MOCK_ANTHROPIC_PORT}"
    url_oai = f"http://127.0.0.1:{MOCK_OPENAI_PORT}"
    url_gem = f"http://127.0.0.1:{MOCK_GEMINI_PORT}"

    # Truncate table so counts are clean
    ch_exec("TRUNCATE TABLE default.otel_traces")

    jobs = [
        # Minimum protocol set — Anthropic (HTTP)
        ("anthropic", "openllmetry", "http", False,
         "create/cache_write,create/cache_read,create_stream/cumulative,create/thinking,create/cache_write_1h",
         check.STACKS["openllmetry"], url_anth),
        ("anthropic", "openinference", "http", False,
         "create/cache_write,create/cache_read,create_stream/cumulative,create/thinking,create/cache_write_1h",
         check.STACKS["openinference"], url_anth),
        # Cross-check gRPC on cache_write_1h
        ("anthropic", "openllmetry", "grpc", False,
         "create/cache_write_1h", check.STACKS["openllmetry"], url_anth),
        ("anthropic", "openinference", "grpc", False,
         "create/cache_write_1h", check.STACKS["openinference"], url_anth),
        # Cross-check outer span (same-trace sibling duplicate spans)
        ("anthropic", "openllmetry", "http", True,
         "create/cache_read", check.STACKS["openllmetry"], url_anth),
        # Minimum protocol set — OpenAI (HTTP)
        ("openai", "openllmetry", "http", False,
         "chat/cached,chat/reasoning,chat_stream_no_usage/cached",
         check_openai.STACKS["openllmetry"], url_oai),
        ("openai", "openinference", "http", False,
         "chat/cached,chat/reasoning,chat_stream_no_usage/cached",
         check_openai.STACKS["openinference"], url_oai),
        # Minimum protocol set — Gemini (HTTP)
        ("gemini", "openinference", "http", False,
         "generate/thinking", check_gemini.STACKS["openinference"], url_gem),
        # Extra control: Gemini openllmetry
        ("gemini", "openllmetry", "http", False,
         "generate/thinking", check_gemini.STACKS["openllmetry"], url_gem),
    ]

    all_records = []
    for provider, stack_name, proto, outer, only_filter, stack_def, mock_url in jobs:
        extra_pkgs = ["opentelemetry-exporter-otlp-proto-grpc" if proto == "grpc" else "opentelemetry-exporter-otlp-proto-http"]
        endpoint = OTLP_GRPC if proto == "grpc" else OTLP_HTTP
        env = {
            "TRACECHECK_OTLP_ENDPOINT": endpoint,
            "TRACECHECK_OTLP_PROTOCOL": "grpc" if proto == "grpc" else None,
            "TRACECHECK_ONLY": only_filter,
            "TRACECHECK_OUTER_SPAN": "1" if outer else None,
            "OTEL_EXPORTER_OTLP_TRACES_HEADERS": f"authorization={API_KEY}",
            "TRACECHECK_BATCH": None,
        }
        stderr_buf: list[str] = []
        print(f"==> Running {provider}/{stack_name} ({proto}, outer={outer}, only={only_filter})", flush=True)
        results = run_with_env(
            env,
            lambda: check.run(stack_name, mock_url, extra_pkgs=extra_pkgs, stack=stack_def, stderr=stderr_buf),
        )
        # Collect all trace IDs across cases in this batch
        all_tids = {s["trace"] for r in results for s in r["spans"]}
        total_sent = sum(len(r["spans"]) for r in results)
        stored_rows = wait_for_traces(all_tids, total_sent, timeout=20.0)
        by_trace: dict[str, list[dict]] = {}
        for row in stored_rows:
            by_trace.setdefault(row["TraceId"], []).append(row)

        cs_rows = ch_query_json(build_clickstack_llm_sql(sorted(all_tids))) if all_tids else []
        cs_by_trace: dict[str, list[dict]] = {}
        for row in cs_rows:
            cs_by_trace.setdefault(row["TraceId"], []).append(row)

        for r in results:
            case_id = r["case"]
            scenario = r["scenario"]
            case_tids = sorted({s["trace"] for s in r["spans"]})
            ch_spans = [row for tid in case_tids for row in by_trace.get(tid, [])]
            cs_evals = [row for tid in case_tids for row in cs_by_trace.get(tid, [])]

            # Check attribute fidelity: every sent token attribute must exist in ClickHouse SpanAttributes
            # and verify exact string representation vs original numeric value.
            sent_by_sid = {s["id"]: s for s in r["spans"]}
            stored_by_sid = {row["SpanId"]: row for row in ch_spans}
            attr_checks = []
            for sid, sent in sent_by_sid.items():
                st = stored_by_sid.get(sid)
                if not st:
                    attr_checks.append({"span_id": sid, "missing_span": True})
                    continue
                ch_attrs = st["SpanAttributes"]
                token_diffs = []
                ch_token_attrs = {}
                for k, v in sent["attributes"].items():
                    got = ch_attrs.get(k)
                    ch_token_attrs[k] = {"sent": v, "sent_type": type(v).__name__, "stored": got, "stored_type": type(got).__name__}
                    if got != str(v):
                        token_diffs.append({"key": k, "sent": v, "stored": got})
                # Also check max attribute byte length stored
                max_stored = max(((len(v.encode("utf-8")), k) for k, v in ch_attrs.items()), default=(0, None))
                attr_checks.append({
                    "span_id": sid,
                    "scope": sent["scope"],
                    "stored_scope": st["ScopeName"],
                    "attr_col_type": st["attr_col_type"],
                    "token_attrs": ch_token_attrs,
                    "token_diffs": token_diffs,
                    "sent_max_attr": sent["max_attr"],
                    "stored_max_attr": [max_stored[0], max_stored[1]],
                })

            # Aggregate ClickStack `/llm` evaluation across all LLM spans with reported tokens
            llm_reported = [x for x in cs_evals if x["is_llm_span"] and x["has_reported_tokens"]]
            cs_sum = {
                "llm_spans_matched": sum(1 for x in cs_evals if x["is_llm_span"]),
                "reported_token_spans": len(llm_reported),
                "input_tokens": sum(x["cs_input_tokens"] for x in llm_reported),
                "cached_input_tokens": sum(x["cs_cached_input_tokens"] for x in llm_reported),
                "cache_write_input_tokens": sum(x["cs_cache_write_input_tokens"] for x in llm_reported),
                "effective_input_tokens": sum(x["cs_effective_input_tokens"] for x in llm_reported),
                "uncached_input_tokens": sum(x["cs_uncached_input_tokens"] for x in llm_reported),
                "output_tokens": sum(x["cs_output_tokens"] for x in llm_reported),
                "reasoning_tokens": sum(x["cs_reasoning_tokens"] for x in llm_reported),
                "total_tokens": sum(x["cs_total_tokens"] for x in llm_reported),
                "cost_usd": round(sum(x["cs_cost_usd"] for x in llm_reported), 9),
                "per_span": cs_evals,
            }

            truth = truth_for_case(provider, case_id, scenario)
            rec = {
                "provider": provider,
                "stack": stack_name,
                "protocol": proto,
                "outer_span": outer,
                "case": case_id,
                "scenario": scenario,
                "error": r["error"],
                "sent_spans": len(r["spans"]),
                "stored_spans": len(ch_spans),
                "trace_count": len(case_tids),
                "truth": truth,
                "attr_checks": attr_checks,
                "clickstack_llm_eval": cs_sum,
                "stderr": stderr_buf[0].strip() if stderr_buf else "",
            }
            all_records.append(rec)
            print(
                f"   {case_id:28s} sent={rec['sent_spans']} stored={rec['stored_spans']} "
                f"cs_eff_in={cs_sum['effective_input_tokens']} cs_cw={cs_sum['cache_write_input_tokens']} "
                f"cs_cr={cs_sum['cached_input_tokens']} cs_out={cs_sum['output_tokens']} "
                f"cs_cost=${cs_sum['cost_usd']:.6f} vs truth=${truth['cost_usd'] or 0:.6f}",
                flush=True,
            )

    # Also capture ClickHouse table stats & schema metadata
    schema_ddl = ch_exec("SHOW CREATE TABLE default.otel_traces FORMAT TabSeparatedRaw")
    ch_version = ch_exec("SELECT version()")
    col_types = ch_query_json(
        "SELECT name, type FROM system.columns WHERE database='default' AND table='otel_traces'"
    )
    out_obj = {
        "clickhouse_version": ch_version,
        "schema_ddl": schema_ddl,
        "columns": col_types,
        "records": all_records,
    }
    out_path = HERE / "raw_scenarios.json"
    out_path.write_text(json.dumps(out_obj, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved {len(all_records)} scenario records to {out_path}", flush=True)


if __name__ == "__main__":
    main()
