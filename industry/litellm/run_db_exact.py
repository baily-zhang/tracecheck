"""Exact, race-free verification of LiteLLM Postgres SpendLogs, /spend/logs API, and OTel spans."""

import json
import os
import sys
import time
import urllib.request

import psycopg

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_tests import (
    CASES,
    GEMINI_FALLBACK_FILE,
    OTEL_LOG,
    OUT_DIR,
    PG_DSN,
    PROXY_URL,
    REQ_LOG,
    fetch_api_spend_logs,
    fetch_pg_spend_logs,
    read_jsonl,
    summarize_otel,
)


def flush_and_clear(conn):
    # Wait >12s so LiteLLM's 10s SpendUpdateQueue finishes any prior batch
    time.sleep(13)
    with conn.cursor() as cur:
        cur.execute('TRUNCATE "LiteLLM_SpendLogs"')
    conn.commit()
    for p in (REQ_LOG, OTEL_LOG):
        open(p, "w", encoding="utf-8").close()


def run_batch(conn, batch_cases):
    """Run a batch of cases with unique response IDs, wait for full DB flush, and match by call_id/response_id."""
    results = []
    for cid, truth, fn in batch_cases:
        open(OTEL_LOG, "w", encoding="utf-8").close()
        open(REQ_LOG, "w", encoding="utf-8").close()
        err = None
        client_resp = None
        try:
            client_resp = fn()
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        # Wait for OTel span (500ms BSP)
        deadline = time.time() + 4.0
        otel_spans = []
        while time.time() < deadline:
            otel_spans = read_jsonl(OTEL_LOG)
            if any(s.get("name") == "litellm_request" for s in otel_spans) or err:
                time.sleep(0.3)
                otel_spans = read_jsonl(OTEL_LOG)
                break
            time.sleep(0.2)
        otel = summarize_otel(otel_spans)
        attrs = otel.get("litellm_request_attrs", {})
        results.append({
            "case": cid,
            "truth": truth,
            "error": err,
            "client_resp": client_resp,
            "mock_reqs": read_jsonl(REQ_LOG),
            "otel": otel,
            "expected_request_id": attrs.get("gen_ai.response.id"),
            "expected_call_id": attrs.get("litellm.call_id"),
        })

    # Wait 15s for Postgres SpendUpdateQueue to flush everything in this batch
    time.sleep(15)
    pg_rows = fetch_pg_spend_logs(conn)
    api_logs = fetch_api_spend_logs()

    by_req_id = {r["request_id"]: r for r in pg_rows}
    by_call_id = {}
    for r in pg_rows:
        md = r.get("metadata") or {}
        if isinstance(md, dict) and md.get("litellm_call_id"):
            by_call_id[md["litellm_call_id"]] = r

    api_by_req_id = {}
    if isinstance(api_logs, list):
        for r in api_logs:
            api_by_req_id[r.get("request_id")] = r

    for item in results:
        row = by_req_id.get(item["expected_request_id"]) or by_call_id.get(item["expected_call_id"])
        item["pg_row"] = row
        item["api_row"] = api_by_req_id.get(row["request_id"]) if row else None

    return results, pg_rows


def main():
    conn = psycopg.connect(PG_DSN)
    # Split cases into:
    # 1. Batch of all cases with unique response IDs (Anthropic + OpenAI + Gemini v1beta streams + default v1 error)
    # 2. Individual Gemini cases that reuse responseId="mock-resp"
    unique_cases = []
    gemini_mock_resp_cases = []
    for item in CASES:
        cid = item[0]
        if cid in (
            "gemini/native_v1beta/cached",
            "gemini/native_v1beta/thinking",
            "gemini/oai_compat/cached",
            "gemini/oai_compat/thinking",
            "gemini/oai_compat/stream_cached",
            "gemini/oai_compat/stream_thinking",
        ):
            gemini_mock_resp_cases.append(item)
        else:
            unique_cases.append(item)

    flush_and_clear(conn)
    print(f"Running unique batch ({len(unique_cases)} cases)...", flush=True)
    all_results, batch_pg = run_batch(conn, unique_cases)
    print(f"Unique batch done: {len(batch_pg)} PG rows written.", flush=True)

    for item in gemini_mock_resp_cases:
        flush_and_clear(conn)
        print(f"Running isolated Gemini case: {item[0]}...", flush=True)
        res, _ = run_batch(conn, [item])
        all_results.extend(res)

    print("\n=== EXACT RESULTS (PG SpendLogs vs OTel vs Truth) ===")
    for r in all_results:
        cid = r["case"]
        t = r["truth"]
        if r["error"]:
            print(f"[ERR ] {cid:40s} | {r['error'][:100]}")
            continue
        pg = r["pg_row"]
        oa = r["otel"].get("litellm_request_attrs", {})
        o_in = oa.get("gen_ai.usage.input_tokens")
        o_out = oa.get("gen_ai.usage.output_tokens")
        o_cost = oa.get("gen_ai.cost.total_cost")
        if not pg:
            print(f"[NODB] {cid:40s} | otel in={o_in} out={o_out} cost={o_cost} (truth={t['cost']})")
            continue
        p_in, p_out, p_cost = pg["prompt_tokens"], pg["completion_tokens"], pg["spend"]
        p_ratio = p_cost / t["cost"] if t["cost"] else 0
        o_ratio = (o_cost / t["cost"]) if (o_cost is not None and t["cost"]) else -1
        ok_pg = (p_in == t["input_total"] and p_out == t["output"] and abs(p_cost - t["cost"]) < 1e-8)
        ok_ot = (o_in == t["input_total"] and o_out == t["output"] and o_cost is not None and abs(o_cost - t["cost"]) < 1e-8)
        flag = "OK  " if (ok_pg and ok_ot) else "DIFF"
        print(
            f"[{flag}] {cid:40s} | PG in={p_in}/{t['input_total']} out={p_out}/{t['output']} "
            f"$={p_cost:.6f}/{t['cost']:.6f} ({p_ratio:.3f}x) | "
            f"OTel $={o_cost if o_cost is not None else -1:.6f} ({o_ratio:.3f}x)"
        )

    out_path = os.path.join(OUT_DIR, "results_exact.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(all_results, f, indent=2, default=str)
    print(f"\nSaved {len(all_results)} exact results to {out_path}")
    conn.close()


if __name__ == "__main__":
    main()
