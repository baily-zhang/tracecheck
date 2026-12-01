"""Summarize raw Grafana Cloud test outputs and compare against ground truth."""

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))

# Ground truth cost using OpenLIT pricing.json / official list prices for tested models:
# claude-sonnet-4-5: input $3/M, output $15/M, cache_read $0.30/M, cache_write_5m $3.75/M, cache_write_1h $6.00/M
# gpt-5: input $1.25/M, cached $0.125/M, output $10/M (incl. reasoning)
# gemini-2.5-pro: input $1.25/M, cached $0.125/M, output $10/M (candidates + thoughts)
TRUTH = {
    ("anthropic", "create/cache_write"): dict(
        in_tok=1937, cr=0, cw=1900, cw1h=0, out=111, reas=0,
        cost=(37 * 3.0 + 1900 * 3.75 + 111 * 15.0) / 1e6,
    ),
    ("anthropic", "create/cache_read"): dict(
        in_tok=1954, cr=1900, cw=13, cw1h=0, out=123, reas=0,
        cost=(41 * 3.0 + 1900 * 0.30 + 13 * 3.75 + 123 * 15.0) / 1e6,
    ),
    ("anthropic", "create_stream/cumulative"): dict(
        in_tok=1954, cr=1900, cw=13, cw1h=0, out=123, reas=0,
        cost=(41 * 3.0 + 1900 * 0.30 + 13 * 3.75 + 123 * 15.0) / 1e6,
    ),
    ("anthropic", "create/thinking"): dict(
        in_tok=29, cr=0, cw=0, cw1h=0, out=800, reas=650,
        cost=(29 * 3.0 + 800 * 15.0) / 1e6,
    ),
    ("anthropic", "create/cache_write_1h"): dict(
        in_tok=1937, cr=0, cw=1900, cw1h=1900, out=111, reas=0,
        cost=(37 * 3.0 + 1900 * 6.0 + 111 * 15.0) / 1e6,
    ),
    ("anthropic", "create/cache_write_mixed"): dict(
        in_tok=1937, cr=0, cw=1900, cw1h=1500, out=111, reas=0,
        cost=(37 * 3.0 + 400 * 3.75 + 1500 * 6.0 + 111 * 15.0) / 1e6,
    ),
    ("openai", "chat/cached"): dict(
        in_tok=2006, cr=1920, cw=0, cw1h=0, out=300, reas=0,
        cost=(86 * 1.25 + 1920 * 0.125 + 300 * 10.0) / 1e6,
    ),
    ("openai", "chat/reasoning"): dict(
        in_tok=120, cr=0, cw=0, cw1h=0, out=900, reas=640,
        cost=(120 * 1.25 + 900 * 10.0) / 1e6,
    ),
    ("openai", "chat_stream_usage/cached"): dict(
        in_tok=2006, cr=1920, cw=0, cw1h=0, out=300, reas=0,
        cost=(86 * 1.25 + 1920 * 0.125 + 300 * 10.0) / 1e6,
    ),
    ("openai", "chat_stream_no_usage/cached"): dict(
        in_tok=None, cr=None, cw=None, cw1h=None, out=None, reas=None,
        cost=None,
    ),
    ("openai", "responses/reasoning"): dict(
        in_tok=120, cr=0, cw=0, cw1h=0, out=900, reas=640,
        cost=(120 * 1.25 + 900 * 10.0) / 1e6,
    ),
    ("gemini", "generate/cached"): dict(
        in_tok=2006, cr=1920, cw=0, cw1h=0, out=300, reas=0,
        cost=(86 * 1.25 + 1920 * 0.125 + 300 * 10.0) / 1e6,
    ),
    ("gemini", "generate/thinking"): dict(
        in_tok=120, cr=0, cw=0, cw1h=0, out=900, reas=640,
        cost=(120 * 1.25 + 900 * 10.0) / 1e6,
    ),
}


def main():
    with open(os.path.join(HERE, "raw_llm_results.json"), encoding="utf-8") as f:
        d = json.load(f)

    for r in d["results"]:
        slug = r["slug"]
        prov, stack, case = r["provider"], r["stack"], r["case_id"]
        t = TRUTH[(prov, case)]
        stored_spans = [sp for tv in r["tempo_traces"].values() for sp in tv.get("spans", [])]
        print(f"=== {slug} ({prov} | {stack} | {case} | anth_otel_off={r.get('anthropic_otel_off')}) ===")
        print(f"  svc={r['service_name']} | spans={len(stored_spans)}/{len(r['sent_spans'])} | tql_svc={r['traceql_service_hits']}")
        for sp in stored_spans:
            tok = {k: v for k, v in sorted(sp["token_attrs"].items()) if any(x in k for x in ("usage", "token", "cost"))}
            print(f"  Tempo [{sp['scope']}] {sp['name']}: {tok}")
            if sp["content_check"]:
                cc = {k: (v["utf8_bytes"], v["valid_json"]) for k, v in sp["content_check"].items()}
                print(f"    content: {cc}")
        if r.get("prom_metrics"):
            pm = r["prom_metrics"]
            tok_map = {x["token_type"]: float(x["value"]) for x in pm.get("gen_ai_client_token_usage_sum", [])}
            cost_vals = [float(x["value"]) for x in pm.get("gen_ai_usage_cost_USD_sum", [])]
            cost_val = cost_vals[0] if cost_vals else None
            ratio = (cost_val / t["cost"]) if (cost_val is not None and t["cost"]) else None
            print(f"  Prom: tokens={tok_map} (truth in={t['in_tok']}, out={t['out']})")
            print(f"  Prom: cost={cost_val} (truth={t['cost']}, ratio={f'{ratio:.4f}x' if ratio else 'N/A'})")

    print("\n=== TraceQL Attribute Filter Checks ===")
    print(json.dumps(d["traceql_attr_checks"], indent=2))
    print("/api/ds/query status:", d["ds_query_prom_status"])


if __name__ == "__main__":
    main()
