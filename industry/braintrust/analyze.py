"""Analyze raw_results.json from Braintrust Cloud and compare against ground truth."""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Official list prices for the models requested in mock runs (per 1M tokens)
# Note: claude-sonnet-4-5 official prices: $3/M in, $15/M out, $0.30/M cache read, $3.75/M 5m write, $6.00/M 1h write.
# gpt-5: $1.25/M in, $10/M out, $0.125/M cached.
# gemini-2.5-pro: $1.25/M in, $10/M out, $0.125/M cached (<=200k context).
PRICES = {
    "anthropic": {"in": 3.0, "out": 15.0, "cr": 0.30, "cw5m": 3.75, "cw1h": 6.00},
    "openai": {"in": 1.25, "out": 10.0, "cr": 0.125, "cw5m": 0.0, "cw1h": 0.0},
    "gemini": {"in": 1.25, "out": 10.0, "cr": 0.125, "cw5m": 0.0, "cw1h": 0.0},
}


def truth_for(provider: str, case_id: str) -> dict:
    p = PRICES[provider]
    if provider == "anthropic":
        if case_id in ("create/cache_write",):
            fresh, cr, cw5m, cw1h, out, reas = 37, 0, 1900, 0, 111, 0
        elif case_id in ("create/cache_read", "create_stream/cumulative", "create_stream/output_only", "stream_ctx/cache_read"):
            fresh, cr, cw5m, cw1h, out, reas = 41, 1900, 13, 0, 123, 0
        elif case_id == "create/thinking":
            fresh, cr, cw5m, cw1h, out, reas = 29, 0, 0, 0, 800, 650
        elif case_id == "create/cache_write_1h":
            fresh, cr, cw5m, cw1h, out, reas = 37, 0, 0, 1900, 111, 0
        elif case_id == "create/cache_write_mixed":
            fresh, cr, cw5m, cw1h, out, reas = 37, 0, 400, 1500, 111, 0
        else:
            raise ValueError(case_id)
        total_in = fresh + cr + cw5m + cw1h
    elif provider == "openai":
        if "cached" in case_id:
            fresh, cr, cw5m, cw1h, out, reas = 86, 1920, 0, 0, 300, 0
        elif "reasoning" in case_id:
            fresh, cr, cw5m, cw1h, out, reas = 120, 0, 0, 0, 900, 640
        else:
            raise ValueError(case_id)
        total_in = fresh + cr
    elif provider == "gemini":
        if "cached" in case_id:
            fresh, cr, cw5m, cw1h, out, reas = 86, 1920, 0, 0, 300, 0
        elif "thinking" in case_id:
            fresh, cr, cw5m, cw1h, out, reas = 120, 0, 0, 0, 900, 640
        else:
            raise ValueError(case_id)
        total_in = fresh + cr
    else:
        raise ValueError(provider)

    cost = (
        fresh * p["in"]
        + cr * p["cr"]
        + cw5m * p["cw5m"]
        + cw1h * p["cw1h"]
        + out * p["out"]
    ) / 1_000_000.0
    return {
        "fresh": fresh, "cr": cr, "cw5m": cw5m, "cw1h": cw1h,
        "cw": cw5m + cw1h, "in": total_in, "out": out, "reas": reas,
        "total": total_in + out, "cost": cost,
    }


def main():
    compact = "--compact" in sys.argv
    with open(os.path.join(HERE, "raw_results.json"), "r", encoding="utf-8") as f:
        doc = json.load(f)

    for r in doc["results"]:
        prov = r["provider"]
        stack = r["stack"]
        case_id = r["case_id"]
        slug = r["slug"]
        t = truth_for(prov, case_id)
        bt_spans = r.get("bt_spans", [])
        bt_summaries = r.get("bt_summaries", [])

        # Filter to LLM spans vs task/root spans
        llm_spans = [s for s in bt_spans if (s.get("span_attributes") or {}).get("type") == "llm"]
        non_llm = [s for s in bt_spans if (s.get("span_attributes") or {}).get("type") != "llm"]

        sum_span_cost = sum(s.get("est_cost") or 0.0 for s in bt_spans)
        sum_summary_cost = sum(s.get("est_cost") or 0.0 for s in bt_summaries)
        ratio = sum_span_cost / t["cost"] if t["cost"] > 0 else 0.0

        if compact:
            parts = []
            for s in (llm_spans or bt_spans):
                sa = s.get("span_attributes") or {}
                m = s.get("metrics") or {}
                md = s.get("metadata") or {}
                tag = sa.get("name") if sa.get("type") == "llm" else f"NONLLM:{sa.get('type')}:{sa.get('name')}"
                parts.append(
                    f"{tag}[model={md.get('model')},in={m.get('prompt_tokens')},"
                    f"cr={m.get('prompt_cached_tokens')},"
                    f"cw={m.get('prompt_cache_creation_tokens')},"
                    f"5m={m.get('prompt_cache_creation_5m_tokens')},"
                    f"1h={m.get('prompt_cache_creation_1h_tokens')},"
                    f"out={m.get('completion_tokens')},"
                    f"reas={m.get('completion_reasoning_tokens')},"
                    f"tot={m.get('tokens')},"
                    f"ec={s.get('est_cost')}]"
                )
            print(
                f"{slug:22s} | {prov:9s} | {stack:18s} | sp={len(bt_spans)}/{len(llm_spans)} | "
                f"truth={t['cost']:.6f} | bt={sum_span_cost:.6f} (sm={sum_summary_cost:.6f}) | "
                f"{ratio:6.4f}x | " + " ; ".join(parts)
            )
            continue

        print(f"=== {slug} ({r['mode']} | {prov} | {stack} | {case_id}) ===")
        print(f"  Truth: in={t['in']} (fresh={t['fresh']}, cr={t['cr']}, cw5m={t['cw5m']}, cw1h={t['cw1h']}), "
              f"out={t['out']} (reas={t['reas']}), cost=${t['cost']:.6f}")
        print(f"  Stored spans={len(bt_spans)} (llm={len(llm_spans)}, other={len(non_llm)}), "
              f"summaries={len(bt_summaries)} | sum(span est_cost)=${sum_span_cost:.6f} ({ratio:.4f}x) | "
              f"sum(summary est_cost)=${sum_summary_cost:.6f}")

        for sp in bt_spans:
            sa = sp.get("span_attributes") or {}
            m = sp.get("metrics") or {}
            md = sp.get("metadata") or {}
            bd = sp.get("est_breakdown") or {}
            tok_metrics = {k: v for k, v in m.items() if k not in ("start", "end", "duration", "time_to_first_token")}
            print(f"    SPAN type={sa.get('type')} name={sa.get('name')} root={sp.get('is_root')} "
                  f"model={md.get('model')} prov={md.get('provider')} est_cost={sp.get('est_cost')}")
            print(f"      metrics={tok_metrics}")
            if bd:
                nz = {k: v for k, v in bd.items() if v not in (0, 0.0, None)}
                print(f"      breakdown={nz}")
            # Show interesting unmapped usage metadata if any
            um = {k: v for k, v in md.items() if any(w in k.lower() for w in ("usage", "token", "cache", "reason", "think"))}
            if um:
                print(f"      usage_metadata={um}")

        for sm in bt_summaries:
            m = sm.get("metrics") or {}
            tok_m = {k: v for k, v in m.items() if k not in ("start", "end", "duration", "time_to_first_token")}
            if tok_m or sm.get("est_cost"):
                print(f"    SUMMARY root={sm.get('root_span_id')} est_cost={sm.get('est_cost')} metrics={tok_m}")
        print()


if __name__ == "__main__":
    main()
