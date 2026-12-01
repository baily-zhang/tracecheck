#!/usr/bin/env python3
"""Targeted ClickHouse SQL probes on ClickStack 2.47.0:
1. How all OTLP AnyValue types (int, double, bool, string, array, kvlist) serialize
   into ClickHouse `SpanAttributes Map(LowCardinality(String), String)`.
2. Exact A/B comparison of 4 cache_write key names under ClickStack `/llm` SQL.
3. Exact verification of ClickStack `/llm` `eI` deduplication rule (with vs without provided cost).
"""

from __future__ import annotations

import json
import secrets
import subprocess
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONTAINER = "ind-clickstack-main"
OTLP_HTTP = "http://127.0.0.1:42118/v1/traces"
API_KEY = "tracecheck-local-key"

# Import SQL builder from test_scenarios.py
import sys
sys.path.insert(0, str(HERE))
import test_scenarios as ts


def post_spans(spans: list[dict], svc: str) -> int:
    body = json.dumps({
        "resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": svc}}]},
            "scopeSpans": [{"scope": {"name": "tracecheck.probe"}, "spans": spans}],
        }]
    }, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(
        OTLP_HTTP, data=body,
        headers={"Content-Type": "application/json", "Authorization": API_KEY},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status


def make_span(tid: str, name: str, attrs: list[dict]) -> dict:
    now = time.time_ns()
    return {
        "traceId": tid,
        "spanId": secrets.token_hex(8),
        "name": name,
        "kind": 1,
        "startTimeUnixNano": str(now),
        "endTimeUnixNano": str(now + 1000),
        "attributes": attrs,
    }


def main() -> None:
    ts.ch_exec("TRUNCATE TABLE default.otel_traces")

    # 1. All OTLP attribute types probe
    tid_types = secrets.token_hex(16)
    span_types = make_span(tid_types, "probe-types", [
        {"key": "t.int", "value": {"intValue": "1937"}},
        {"key": "t.int_large", "value": {"intValue": "9007199254740993"}},
        {"key": "t.double", "value": {"doubleValue": 0.008901}},
        {"key": "t.bool", "value": {"boolValue": True}},
        {"key": "t.string", "value": {"stringValue": "claude-sonnet-4-5"}},
        {"key": "t.array", "value": {"arrayValue": {"values": [{"stringValue": "end_turn"}, {"stringValue": "stop"}]}}},
        {"key": "t.kvlist", "value": {"kvlistValue": {"values": [
            {"key": "ephemeral_1h", "value": {"intValue": "1900"}},
            {"key": "ephemeral_5m", "value": {"intValue": "0"}},
        ]}}},
    ])
    post_spans([span_types], "probe-types")

    # 2. Four cache_write key variants (same Anthropic cache_write numbers: base=37, cw=1900, out=111 -> total_in=1937, truth=$0.008901)
    variants = [
        ("otel_spec_cache_write", "gen_ai.usage.cache_write.input_tokens"),
        ("openllmetry_dot_cache_creation", "gen_ai.usage.cache_creation.input_tokens"),
        ("legacy_underscore_cache_creation", "gen_ai.usage.cache_creation_input_tokens"),
        ("openinference_cache_write", "llm.token_count.prompt_details.cache_write"),
    ]
    cw_tids = {}
    cw_spans = []
    for label, cw_key in variants:
        tid = secrets.token_hex(16)
        cw_tids[label] = tid
        if cw_key.startswith("llm."):
            attrs = [
                {"key": "openinference.span.kind", "value": {"stringValue": "LLM"}},
                {"key": "llm.model_name", "value": {"stringValue": "claude-sonnet-4-5"}},
                {"key": "llm.token_count.prompt", "value": {"intValue": "1937"}},
                {"key": "llm.token_count.completion", "value": {"intValue": "111"}},
                {"key": cw_key, "value": {"intValue": "1900"}},
            ]
        else:
            attrs = [
                {"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
                {"key": "gen_ai.request.model", "value": {"stringValue": "claude-sonnet-4-5"}},
                {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "1937"}},
                {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "111"}},
                {"key": cw_key, "value": {"intValue": "1900"}},
            ]
        cw_spans.append(make_span(tid, label, attrs))
    post_spans(cw_spans, "probe-cw-keys")

    # 3. eI deduplication rule probe:
    # Case 3a: two duplicate spans in same service, NEITHER has gen_ai.usage.cost
    # Case 3b: two duplicate spans in same service, ONE has gen_ai.usage.cost
    tid_nocost = secrets.token_hex(16)
    post_spans([
        make_span(tid_nocost, "dup-a", [
            {"key": "gen_ai.request.model", "value": {"stringValue": "gpt-5"}},
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "2006"}},
            {"key": "gen_ai.usage.cache_read.input_tokens", "value": {"intValue": "1920"}},
            {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "300"}},
        ]),
        make_span(tid_nocost, "dup-b", [
            {"key": "gen_ai.request.model", "value": {"stringValue": "gpt-5"}},
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "2006"}},
            {"key": "gen_ai.usage.cache_read.input_tokens", "value": {"intValue": "1920"}},
            {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "300"}},
        ]),
    ], "probe-dedup-nocost")

    tid_onecost = secrets.token_hex(16)
    post_spans([
        make_span(tid_onecost, "dup-with-cost", [
            {"key": "gen_ai.request.model", "value": {"stringValue": "gpt-5"}},
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "2006"}},
            {"key": "gen_ai.usage.cache_read.input_tokens", "value": {"intValue": "1920"}},
            {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "300"}},
            {"key": "gen_ai.usage.cost", "value": {"doubleValue": 0.0033475}},
        ]),
        make_span(tid_onecost, "dup-no-cost", [
            {"key": "gen_ai.request.model", "value": {"stringValue": "gpt-5"}},
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "2006"}},
            {"key": "gen_ai.usage.cache_read.input_tokens", "value": {"intValue": "1920"}},
            {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "300"}},
        ]),
    ], "probe-dedup-onecost")

    time.sleep(7.0)

    type_rows = ts.ch_query_json(
        f"SELECT SpanAttributes, toTypeName(SpanAttributes) AS col_type, "
        f"toTypeName(SpanAttributes['t.int']) AS val_type "
        f"FROM default.otel_traces WHERE TraceId = '{tid_types}'"
    )
    cw_rows = ts.ch_query_json(ts.build_clickstack_llm_sql(list(cw_tids.values())))

    # Run ClickStack's exact `eI` service-level aggregation SQL for probe-dedup-*
    def run_ei_for_service(svc: str) -> dict:
        inp = ts.sql_greatest_float(ts.CS_INPUT_KEYS)
        outp = ts.sql_greatest_float(ts.CS_OUTPUT_KEYS)
        cached = ts.sql_greatest_float(ts.CS_CACHE_READ_KEYS)
        cwrite = ts.sql_greatest_float(ts.CS_CACHE_WRITE_KEYS)
        prov_cost = ts.sql_greatest_float(ts.CS_COST_KEYS)
        model = ts.sql_coalesce(ts.CS_MODEL_KEYS)
        eff_in = f"if({cached} + {cwrite} > {inp}, {inp} + {cached} + {cwrite}, {inp})"
        uncached_in = f"greatest(if({cached} + {cwrite} > {inp}, {inp}, {inp} - {cached} - {cwrite}), 0)"
        est_cost = (
            f"({uncached_in}) * {ts.sql_multi_if(model, lambda p: p[0])} + "
            f"({cached}) * {ts.sql_multi_if(model, lambda p: p[2] if p[2] is not None else p[0])} + "
            f"({cwrite}) * {ts.sql_multi_if(model, lambda p: p[3] if p[3] is not None else p[0])} + "
            f"({outp}) * {ts.sql_multi_if(model, lambda p: p[1])}"
        )
        cost_usd = f"if(({prov_cost}) > 0, {prov_cost}, {est_cost})"
        has_cost = f"({prov_cost} > 0)"
        has_tok = f"({ts.sql_coalesce(ts.CS_REPORTED_TOKEN_KEYS)} != '')"
        def ei(expr: str) -> str:
            a = f"sumMap(map(ServiceName, toUInt64({has_cost})))"
            l = f"sumMap(map(ServiceName, toUInt64({has_tok})))"
            i = f"sumMap(map(ServiceName, if({has_cost}, toFloat64({expr}), 0.)))"
            r = f"sumMap(map(ServiceName, if({has_tok}, toFloat64({expr}), 0.)))"
            return f"arraySum(arrayMap(k -> if({a}[k] > 0, {i}[k], {r}[k]), arrayDistinct(arrayConcat(mapKeys({a}), mapKeys({l})))))"
        sql = f"""
        SELECT
            count() AS raw_rows,
            {ei('1')} AS ei_calls,
            {ei(f'({eff_in}) + ({outp})')} AS ei_total_tokens,
            {ei(cost_usd)} AS ei_cost_usd
        FROM default.otel_traces
        WHERE ServiceName = '{svc}'
        """
        return ts.ch_query_json(sql)[0]

    dedup_results = {
        "neither_has_cost": run_ei_for_service("probe-dedup-nocost"),
        "one_has_cost": run_ei_for_service("probe-dedup-onecost"),
    }

    out = {
        "otlp_types_in_clickhouse": type_rows,
        "cache_write_key_ab": cw_rows,
        "ei_dedup_ab": dedup_results,
    }
    out_path = HERE / "raw_probes.json"
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
