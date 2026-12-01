"""Run the minimum PROTOCOL.md LLM scenario suite against Grafana Tempo (monolithic default config).

Sends spans via OTLP/HTTP to Tempo (127.0.0.1:41318/v1/traces), then reads every
trace back via Tempo's query APIs:
  - /api/traces/{traceID}
  - /api/v2/traces/{traceID}
  - /api/search?q={trace_ql} (TraceQL verification for gen_ai.usage.* & llm.token_count.*)

Saves full structured results to industry/tempo/raw_llm_results.json.
"""

from __future__ import annotations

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
os.chdir(REPO_ROOT)

import check
import check_gemini
import check_openai
import mock_anthropic
import mock_gemini
import mock_openai

TEMPO_API = "http://127.0.0.1:41320"
TEMPO_OTLP_HTTP = "http://127.0.0.1:41318/v1/traces"

# Dedicated mock ports inside assigned range 41300-41399
PORT_ANTHROPIC = 41351
PORT_OPENAI = 41352
PORT_GEMINI = 41353


def http_get_json(url: str, timeout: float = 10.0) -> tuple[int, dict | str]:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(body)
            except json.JSONDecodeError:
                return resp.status, body
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        return e.code, body
    except Exception as e:
        return 0, f"{type(e).__name__}: {e}"


def decode_otlp_value(val: dict):
    if not isinstance(val, dict):
        return val
    if "stringValue" in val:
        return val["stringValue"]
    if "intValue" in val:
        try:
            return int(val["intValue"])
        except (ValueError, TypeError):
            return val["intValue"]
    if "doubleValue" in val:
        return float(val["doubleValue"])
    if "boolValue" in val:
        return bool(val["boolValue"])
    if "arrayValue" in val:
        return [decode_otlp_value(v) for v in val["arrayValue"].get("values", [])]
    if "kvlistValue" in val:
        return {kv["key"]: decode_otlp_value(kv.get("value", {})) for kv in val["kvlistValue"].get("values", [])}
    return val


def parse_tempo_trace(payload: dict) -> list[dict]:
    """Parse spans from Tempo /api/traces/{id} (batches) or /api/v2/traces/{id} (trace.batches)."""
    batches = payload.get("batches")
    if batches is None and isinstance(payload.get("trace"), dict):
        batches = payload["trace"].get("batches", [])
    spans = []
    for batch in batches or []:
        res_attrs = {
            a["key"]: decode_otlp_value(a.get("value", {}))
            for a in (batch.get("resource") or {}).get("attributes", [])
        }
        for scope_spans in batch.get("scopeSpans", []) or batch.get("instrumentationLibrarySpans", []):
            scope = (scope_spans.get("scope") or scope_spans.get("instrumentationLibrary") or {}).get("name", "")
            for s in scope_spans.get("spans", []):
                attrs = {
                    a["key"]: decode_otlp_value(a.get("value", {}))
                    for a in s.get("attributes", [])
                }
                spans.append({
                    "name": s.get("name", ""),
                    "spanId": s.get("spanId", ""),
                    "traceId": s.get("traceId", ""),
                    "scope": scope,
                    "resource": res_attrs,
                    "attributes": attrs,
                })
    return spans


def fetch_trace_with_retry(trace_id: str, retries: int = 15, delay: float = 0.5) -> tuple[int, dict | str, list[dict]]:
    for _ in range(retries):
        status, data = http_get_json(f"{TEMPO_API}/api/traces/{trace_id}")
        if status == 200 and isinstance(data, dict):
            spans = parse_tempo_trace(data)
            if spans:
                return status, data, spans
        time.sleep(delay)
    status, data = http_get_json(f"{TEMPO_API}/api/traces/{trace_id}")
    spans = parse_tempo_trace(data) if isinstance(data, dict) else []
    return status, data, spans


def run_suite() -> dict:
    # Start mocks on assigned ports
    s_anth = mock_anthropic.serve(PORT_ANTHROPIC)
    s_oai = mock_openai.serve(PORT_OPENAI)
    s_gem = mock_gemini.serve(PORT_GEMINI)
    for srv in (s_anth, s_oai, s_gem):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    url_anth = f"http://127.0.0.1:{PORT_ANTHROPIC}"
    url_oai = f"http://127.0.0.1:{PORT_OPENAI}"
    url_gem = f"http://127.0.0.1:{PORT_GEMINI}"

    os.environ["TRACECHECK_OTLP_ENDPOINT"] = TEMPO_OTLP_HTTP
    os.environ["TRACECHECK_OTLP_PROTOCOL"] = "http"
    os.environ["TRACECHECK_BATCH"] = "0"

    extra_pkgs = ["opentelemetry-exporter-otlp-proto-http"]

    # Plan: (provider, stack_name, stack_tuple, base_url, case_filter_csv)
    plan = [
        ("anthropic", "openllmetry", check.STACKS["openllmetry"], url_anth,
         "create/cache_write,create/cache_read,create_stream/cumulative,create/thinking,create/cache_write_1h"),
        ("anthropic", "openinference", check.STACKS["openinference"], url_anth,
         "create/cache_write,create/cache_read,create_stream/cumulative,create/thinking,create/cache_write_1h"),
        ("openai", "openllmetry", check_openai.STACKS["openllmetry"], url_oai,
         "chat/cached,chat/reasoning,chat_stream_no_usage/cached"),
        ("openai", "openinference", check_openai.STACKS["openinference"], url_oai,
         "chat/cached,chat/reasoning,chat_stream_no_usage/cached"),
        ("gemini", "openinference", check_gemini.STACKS["openinference"], url_gem,
         "generate/thinking"),
    ]

    all_records = []
    for provider, stack_name, stack_tuple, base_url, case_filter in plan:
        # Note: TRACECHECK_ONLY does substring match; for create/cache_write vs create/cache_write_1h
        # exact matching is filtered below.
        os.environ["TRACECHECK_ONLY"] = case_filter
        os.environ["TRACECHECK_PROJECT"] = f"tempo-{provider}-{stack_name}"
        stderr_buf: list[str] = []
        print(f"Running {provider} / {stack_name} ...", flush=True)
        results = check.run(stack_name, base_url, extra_pkgs=extra_pkgs, stack=stack_tuple, stderr=stderr_buf)
        wanted_cases = set(case_filter.split(","))
        for r in results:
            if r["case"] not in wanted_cases:
                continue
            sent_spans = r["spans"]
            trace_ids = sorted({s["trace"] for s in sent_spans})
            tempo_spans = []
            tempo_errors = []
            v2_check = {}
            for tid in trace_ids:
                st, raw, tspans = fetch_trace_with_retry(tid)
                if st != 200 or not tspans:
                    tempo_errors.append(f"trace {tid}: HTTP {st}")
                tempo_spans.extend(tspans)
                st2, raw2 = http_get_json(f"{TEMPO_API}/api/v2/traces/{tid}")
                v2_check[tid] = {
                    "status": st2,
                    "span_count": len(parse_tempo_trace(raw2)) if isinstance(raw2, dict) else 0,
                    "metrics": raw2.get("metrics") if isinstance(raw2, dict) else None,
                }

            # Compare token attributes sent vs read back from Tempo
            sent_by_name_scope = []
            for s in sent_spans:
                sent_by_name_scope.append({
                    "trace": s["trace"],
                    "id": s["id"],
                    "name": s["name"],
                    "scope": s["scope"],
                    "token_attrs": s["attributes"],
                    "attr_bytes": s["attr_bytes"],
                    "max_attr": s["max_attr"],
                })

            tempo_summary = []
            truncated_attrs = []
            for ts in tempo_spans:
                tok_attrs = {k: v for k, v in ts["attributes"].items() if "token" in k}
                # Check if any string attribute hit 2048 bytes (Tempo default max_attribute_bytes)
                for k, v in ts["attributes"].items():
                    if isinstance(v, str) and len(v.encode("utf-8")) == 2048:
                        truncated_attrs.append({"span": ts["name"], "key": k, "bytes": 2048})
                tempo_summary.append({
                    "name": ts["name"],
                    "scope": ts["scope"],
                    "token_attrs": tok_attrs,
                    "all_attr_keys": sorted(ts["attributes"].keys()),
                    "max_attr_bytes": max((len(str(v).encode("utf-8")) for v in ts["attributes"].values()), default=0),
                })

            # Compare token attr dicts match between sent and stored
            sent_tok_multiset = sorted(json.dumps(s["token_attrs"], sort_keys=True) for s in sent_by_name_scope)
            tempo_tok_multiset = sorted(json.dumps(s["token_attrs"], sort_keys=True) for s in tempo_summary)
            tokens_exact_match = (sent_tok_multiset == tempo_tok_multiset)

            rec = {
                "provider": provider,
                "stack": stack_name,
                "case": r["case"],
                "scenario": r["scenario"],
                "driver_error": r["error"],
                "sent_span_count": len(sent_spans),
                "stored_span_count": len(tempo_spans),
                "trace_ids": trace_ids,
                "tokens_exact_match": tokens_exact_match,
                "sent_spans": sent_by_name_scope,
                "tempo_spans": tempo_summary,
                "tempo_errors": tempo_errors,
                "v2_check": v2_check,
                "truncated_at_2048": truncated_attrs,
                "exporter_stderr_tail": stderr_buf[0][-500:] if stderr_buf else "",
            }
            all_records.append(rec)
            print(
                f"  {provider}/{stack_name}/{r['case']}: sent={len(sent_spans)} stored={len(tempo_spans)} "
                f"tok_match={tokens_exact_match} trunc2048={len(truncated_attrs)}",
                flush=True,
            )

    # TraceQL verification queries
    traceql_queries = {
        "genai_input_tokens_gt_0": "{span.gen_ai.usage.input_tokens > 0}",
        "genai_cache_read_gt_0": "{span.gen_ai.usage.cache_read.input_tokens > 0}",
        "genai_cache_write_gt_0": "{span.gen_ai.usage.cache_write.input_tokens > 0}",
        "genai_reasoning_gt_0": "{span.gen_ai.usage.reasoning.output_tokens > 0}",
        "openinference_prompt_gt_0": "{span.llm.token_count.prompt > 0}",
        "openinference_reasoning_gt_0": "{span.llm.token_count.completion_details.reasoning > 0}",
    }
    traceql_results = {}
    for label, q in traceql_queries.items():
        url = f"{TEMPO_API}/api/search?q={urllib.parse.quote(q)}&limit=50"
        st, data = http_get_json(url)
        traces = data.get("traces", []) if isinstance(data, dict) else []
        traceql_results[label] = {
            "query": q,
            "status": st,
            "matched_traces": len(traces),
            "sample_trace_ids": [t.get("traceID") for t in traces[:5]],
        }
        print(f"TraceQL {label}: HTTP {st}, matched={len(traces)}", flush=True)

    # Check Tempo truncation metrics after LLM suite
    req = urllib.request.Request(f"{TEMPO_API}/metrics")
    with urllib.request.urlopen(req, timeout=5) as resp:
        metrics_text = resp.read().decode("utf-8", errors="replace")
    trunc_metrics = [
        line for line in metrics_text.splitlines()
        if ("truncated" in line or "discarded_spans" in line) and not line.startswith("#")
    ]

    output = {
        "records": all_records,
        "traceql": traceql_results,
        "tempo_metrics": trunc_metrics,
    }
    out_path = HERE / "raw_llm_results.json"
    out_path.write_text(json.dumps(output, indent=2, ensure_ascii=False))
    print(f"Saved {out_path}")
    return output


if __name__ == "__main__":
    run_suite()
