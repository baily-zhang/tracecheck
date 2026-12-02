"""Verify all Dash0 test numbers against tracecheck ground truth."""

import base64
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))

# Unit prices ($ per 1M tokens) — verified directly against Dash0's own built-in catalog
PRICES = {
    "claude-sonnet-4-5": {"in": 3.0, "out": 15.0, "cr": 0.30, "cw5m": 3.75, "cw1h": 6.0},
    "gpt-5": {"in": 1.25, "out": 10.0, "cr": 0.125},
    "gemini-2.5-pro": {"in": 1.25, "out": 10.0, "cr": 0.125},
}

# Ground truth per (provider, case_id)
TRUTH = {
    ("anthropic", "create/cache_write"): dict(model="claude-sonnet-4-5", total_in=1937, fresh_in=37, cr=0, cw5m=1900, cw1h=0, out=111, reas=0),
    ("anthropic", "create/cache_read"): dict(model="claude-sonnet-4-5", total_in=1954, fresh_in=41, cr=1900, cw5m=13, cw1h=0, out=123, reas=0),
    ("anthropic", "create_stream/cumulative"): dict(model="claude-sonnet-4-5", total_in=1954, fresh_in=41, cr=1900, cw5m=13, cw1h=0, out=123, reas=0),
    ("anthropic", "create/thinking"): dict(model="claude-sonnet-4-5", total_in=29, fresh_in=29, cr=0, cw5m=0, cw1h=0, out=800, reas=650),
    ("anthropic", "create/cache_write_1h"): dict(model="claude-sonnet-4-5", total_in=1937, fresh_in=37, cr=0, cw5m=0, cw1h=1900, out=111, reas=0),
    ("anthropic", "create/cache_write_mixed"): dict(model="claude-sonnet-4-5", total_in=1937, fresh_in=37, cr=0, cw5m=400, cw1h=1500, out=111, reas=0),
    ("openai", "chat/cached"): dict(model="gpt-5", total_in=2006, fresh_in=86, cr=1920, cw5m=0, cw1h=0, out=300, reas=0),
    ("openai", "chat/reasoning"): dict(model="gpt-5", total_in=120, fresh_in=120, cr=0, cw5m=0, cw1h=0, out=900, reas=640),
    ("openai", "chat_stream_no_usage/cached"): None,
    ("gemini", "generate/thinking"): dict(model="gemini-2.5-pro", total_in=120, fresh_in=120, cr=0, cw5m=0, cw1h=0, out=900, reas=640),
    ("gemini", "generate/cached"): dict(model="gemini-2.5-pro", total_in=2006, fresh_in=86, cr=1920, cw5m=0, cw1h=0, out=300, reas=0),
}


def truth_cost(t: dict | None) -> float | None:
    if t is None:
        return None
    p = PRICES[t["model"]]
    return (
        t["fresh_in"] * p["in"]
        + t["cr"] * p["cr"]
        + t["cw5m"] * p.get("cw5m", p["in"])
        + t["cw1h"] * p.get("cw1h", p["in"])
        + t["out"] * p["out"]
    ) / 1_000_000.0


def main():
    with open(os.path.join(HERE, "raw_llm_results.json"), encoding="utf-8") as f:
        llm = json.load(f)

    print(f"=== LLM Matrix ({len(llm['results'])} runs, {llm['total_sent_spans']} spans sent) ===")
    for r in llm["results"]:
        t = TRUTH[(r["provider"], r["case_id"])]
        tc = truth_cost(t)
        pm = r["prom_metrics"]
        p_cost = pm.get("dash0_gen_ai_usage_cost_total", 0.0)
        p_in = pm.get("dash0_gen_ai_tokens_input_total", 0.0)
        p_out = pm.get("dash0_gen_ai_tokens_output_total", 0.0)
        p_cr = pm.get("dash0_gen_ai_cache_tokens_input_total", 0.0)
        p_chats = pm.get("dash0_gen_ai_chats_total", 0.0)
        span_costs = [(s["scope"], s["dash0_cost"]) for s in r["stored_spans"]]
        ratio = (p_cost / tc) if tc else None
        per_span_ratios = [
            (sc, c, round(c / tc, 4) if (c is not None and tc) else None)
            for sc, c in span_costs
        ]
        print(
            f"{r['slug']:24s} | sent={len(r['sent_spans'])} stored={r['stored_span_count']} | "
            f"prom in={p_in:.0f} cr={p_cr:.0f} out={p_out:.0f} chats={p_chats:.0f} cost=${p_cost:.8f} | "
            f"truth=${tc:.8f} ratio={ratio:.4f}x | spans={per_span_ratios}"
            if tc is not None
            else f"{r['slug']:24s} | sent={len(r['sent_spans'])} stored={r['stored_span_count']} | "
                 f"prom in={p_in:.0f} cr={p_cr:.0f} out={p_out:.0f} chats={p_chats:.0f} cost=${p_cost:.8f} | "
                 f"truth=no_usage | spans={span_costs}"
        )

    # Offline R1 verification: decode Dash0 base64 spanId/traceId to hex and verify 100% sent-key preservation
    matched = 0
    unmatched = 0
    total_missing = 0
    for r in llm["results"]:
        sent_by_sid = {s["span_id"]: s for s in r["sent_spans"]}
        for sp in r["stored_spans"]:
            sid_raw = sp["span_id"]
            sid_hex = base64.b64decode(sid_raw).hex() if len(sid_raw) != 16 else sid_raw.lower()
            sent_sp = sent_by_sid.get(sid_hex)
            if sent_sp is None:
                unmatched += 1
                continue
            matched += 1
            sent_keys = set(sent_sp["attr_keys"])
            # In raw_llm_results.json from the pre-fix run, sent_sp was None so added_dash0_keys holds all stored keys
            stored_keys = set(sp["added_dash0_keys"])
            if len(stored_keys) < sp["stored_attr_count"]:
                stored_keys |= sent_keys - set(sp["missing_sent_keys"])
            missing = sorted(sent_keys - stored_keys)
            total_missing += len(missing)
    print(
        f"\n=== Attribute Preservation (base64->hex spanId match) ===\n"
        f"runs={len(llm['results'])}, matched_spans={matched}/{llm['total_sent_spans']}, "
        f"unmatched={unmatched}, missing_sent_keys={total_missing}"
    )


if __name__ == "__main__":
    main()
