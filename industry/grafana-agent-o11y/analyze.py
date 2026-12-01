"""Analyze Grafana Cloud Agent Observability test results against ground truth."""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Official list prices per 1M tokens (from PROTOCOL.md & backend catalog comparison)
# Note: we compare BOTH against PROTOCOL.md official prices AND against Agent Observability's
# own reported catalog prices (from `agento11y_model_price_usd_per_1k_tokens`).
TRUTH_TOKENS = {
    ("anthropic", "create/cache_write"): dict(in_fresh=37, cr=0, cw_5m=1900, cw_1h=0, out=111, reas=0),
    ("anthropic", "create/cache_read"): dict(in_fresh=41, cr=1900, cw_5m=13, cw_1h=0, out=123, reas=0),
    ("anthropic", "create_stream/cumulative"): dict(in_fresh=41, cr=1900, cw_5m=13, cw_1h=0, out=123, reas=0),
    ("anthropic", "create_stream_events_only/cumulative"): dict(in_fresh=41, cr=1900, cw_5m=13, cw_1h=0, out=123, reas=0),
    ("anthropic", "create/thinking"): dict(in_fresh=29, cr=0, cw_5m=0, cw_1h=0, out=800, reas=650),
    ("anthropic", "create/cache_write_1h"): dict(in_fresh=37, cr=0, cw_5m=0, cw_1h=1900, out=111, reas=0),
    ("openai", "chat/cached"): dict(in_fresh=86, cr=1920, cw_5m=0, cw_1h=0, out=300, reas=0),
    ("openai", "chat/reasoning"): dict(in_fresh=120, cr=0, cw_5m=0, cw_1h=0, out=900, reas=640),
    ("openai", "chat_stream_no_usage/cached"): None,  # API returned no usage
    ("openai", "chat_stream_usage/cached"): dict(in_fresh=86, cr=1920, cw_5m=0, cw_1h=0, out=300, reas=0),
    ("gemini", "generate/thinking"): dict(in_fresh=120, cr=0, cw_5m=0, cw_1h=0, out=900, reas=640),
    ("gemini", "generate/cached"): dict(in_fresh=86, cr=1920, cw_5m=0, cw_1h=0, out=300, reas=0),
}


def main():
    with open(os.path.join(HERE, "raw_results.json"), encoding="utf-8") as f:
        data = json.load(f)

    print(f"RUN_ID: {data['run_id']}  total_spans_sent={data['total_spans_sent']}")
    print("\n=== 1. Agent Observability Server Catalog Prices (agento11y_model_price_usd_per_1k_tokens) ===")
    prices = {}
    for item in data["prom_snapshot"]["model_prices"]["result"]:
        m = item["metric"]
        key = (m.get("gen_ai_provider_name"), m.get("gen_ai_request_model"), m.get("context_tier"))
        tt = m.get("gen_ai_token_type")
        per_1k = float(item["value"][1])
        prices.setdefault(key, {})[tt] = per_1k * 1000.0  # per 1M
    for k in sorted(prices):
        p = prices[k]
        print(f"  {k}: " + ", ".join(f"{tt}=${v:.4f}/M" for tt, v in sorted(p.items())))

    def truth_cost(provider, case_id):
        t = TRUTH_TOKENS.get((provider, case_id))
        if t is None:
            return None
        # Compute using Agent Observability's own catalog price for that model (and 2x input for 1h cache write)
        if provider == "anthropic":
            # claude-sonnet-4-5 catalog: $3/M in, $15/M out, $0.30/M cr, $3.75/M cw_5m, $6.00/M cw_1h (2x input)
            p_in, p_out, p_cr, p_cw5, p_cw1h = 3.0, 15.0, 0.30, 3.75, 6.0
        elif provider == "openai":
            p_in, p_out, p_cr, p_cw5, p_cw1h = 1.25, 10.0, 0.125, 0.0, 0.0
        elif provider == "gemini":
            p_in, p_out, p_cr, p_cw5, p_cw1h = 1.25, 10.0, 0.125, 0.0, 0.0
        else:
            return None
        return (
            t["in_fresh"] * p_in
            + t["cr"] * p_cr
            + t["cw_5m"] * p_cw5
            + t["cw_1h"] * p_cw1h
            + t["out"] * p_out
        ) / 1e6

    print("\n=== 2. Scenarios Matrix ===")
    for r in data["runs"]:
        slug = r["slug"]
        prov = r["provider"]
        stack = r["stack"]
        cid = r["case_id"]
        sent_n = len(r.get("sent_spans", []))
        tempo_n = r.get("tempo_stored_spans", "?")
        costs = r.get("agento11y_cost_series", [])
        tot_cost = sum(c["cost_usd"] for c in costs) if costs else None
        tc = truth_cost(prov, cid)
        ratio = f"{tot_cost / tc:.4f}x" if (tot_cost is not None and tc) else ("N/A" if tot_cost is None else "no-truth")
        cost_str = f"${tot_cost:.6f}" if tot_cost is not None else "NONE(0 series)"
        tc_str = f"${tc:.6f}" if tc is not None else "N/A(no-usage)"
        # Summarize sent spans token attrs
        sp_summaries = []
        for sp in r.get("sent_spans", []):
            ua = sp.get("usage_attrs", {})
            sp_summaries.append(f"[{sp['scope']}: prov={ua.get('gen_ai.provider.name')} op={ua.get('gen_ai.operation.name')} "
                                f"in={ua.get('gen_ai.usage.input_tokens', ua.get('llm.token_count.prompt'))} "
                                f"cr={ua.get('gen_ai.usage.cache_read.input_tokens', ua.get('gen_ai.usage.cache_read_input_tokens', ua.get('llm.token_count.prompt_details.cache_read')))} "
                                f"cw={ua.get('gen_ai.usage.cache_write.input_tokens', ua.get('gen_ai.usage.cache_creation.input_tokens', ua.get('gen_ai.usage.cache_write_input_tokens', ua.get('llm.token_count.prompt_details.cache_write'))))} "
                                f"out={ua.get('gen_ai.usage.output_tokens', ua.get('llm.token_count.completion'))} "
                                f"sem={ua.get('gen_ai.token.semantics')}]")
        gen_str = ""
        if r.get("captured_generations"):
            g = r["captured_generations"][0]
            gen_str = f" | SDK_GEN_USAGE={g['usage']}"
        print(f"{slug:24s} | sent={sent_n} tempo={tempo_n} | cost={cost_str:14s} vs truth={tc_str:14s} ({ratio:8s}) | {' ; '.join(sp_summaries)}{gen_str}")

    print("\n=== 3. Synthetic Probes ===")
    for pr in data["probes"]:
        slug = pr["slug"]
        costs = pr.get("agento11y_cost_series", [])
        tot_cost = sum(c["cost_usd"] for c in costs) if costs else None
        cost_str = f"${tot_cost:.6f}" if tot_cost is not None else "NONE(0 series)"
        print(f"{slug:26s} | sent={pr['sent_count']} | cost={cost_str:14s} | detail={costs}")

    print("\n=== 4. Recent Metric Names & Usage Rate ===")
    print("recent_metric_names:", data["prom_snapshot"]["recent_metric_names"])
    print("usage_gen_rate:", data["prom_snapshot"]["usage_gen_rate"])


if __name__ == "__main__":
    main()
