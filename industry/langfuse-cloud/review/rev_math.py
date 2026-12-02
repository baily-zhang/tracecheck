"""Recompute every RESULT.md section-2 row: truth (from the mocks + Langfuse's own Standard prices)
and stored sums (from the original agent's raw JSON), then compare with the numbers printed in RESULT.md.
"""

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LF = os.path.dirname(HERE)
sys.path.insert(0, os.path.abspath(os.path.join(LF, "..", "..")))
import mock_anthropic  # noqa: E402
import mock_gemini  # noqa: E402
import mock_openai  # noqa: E402

P = json.load(open(os.path.join(HERE, "rev_readback.json")))["models"]["targets"]
SON = P["claude-sonnet-4-5-20250929"]["standard_prices"]
GPT = P["gpt-5"]["standard_prices"]
GEM = P["gemini-2.5-pro"]["standard_prices"]


def truth(provider, case_id):
    scen = case_id.split("/")[-1]
    if provider == "anthropic":
        u = mock_anthropic.SCENARIOS["cache_read" if case_id.startswith("create_stream") else scen]
        cw = u["cache_creation_input_tokens"]
        split = u.get("cache_creation") or {"ephemeral_5m_input_tokens": cw, "ephemeral_1h_input_tokens": 0}
        cost = (u["input_tokens"] * SON["input"] + u["cache_read_input_tokens"] * SON["input_cache_read"]
                + split["ephemeral_5m_input_tokens"] * SON["input_cache_creation_5m"]
                + split["ephemeral_1h_input_tokens"] * SON["input_cache_creation_1h"]
                + u["output_tokens"] * SON["output"])
        return u["input_tokens"] + u["cache_read_input_tokens"] + cw + u["output_tokens"], cost
    if provider in ("openai", "synthetic"):
        if "no_usage" in case_id:
            return None, None
        u = mock_openai.SCENARIOS["reasoning" if "reasoning" in case_id else "cached"]
        cost = ((u["prompt"] - u["cached"]) * GPT["input"] + u["cached"] * GPT["input_cache_read"]
                + u["completion"] * GPT["output"])
        return u["prompt"] + u["completion"], cost
    u = mock_gemini.SCENARIOS[scen]
    cost = ((u["prompt"] - u["cached"]) * GEM["input"] + u["cached"] * GEM["input_cache_read"]
            + (u["candidates"] + u["thoughts"]) * GEM["output"])
    return u["prompt"] + u["candidates"] + u["thoughts"], cost


def rows_from_result():
    rows = []
    for line in open(os.path.join(LF, "RESULT.md"), encoding="utf-8"):
        if not line.startswith("| `") or "Stored" in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        cost_cell, truth_cell = cells[4], cells[5]
        m_cost = re.search(r"\$([0-9.]+)", cost_cell)
        m_ratio = re.search(r"([0-9.]+)×", cost_cell)
        m_truth = re.match(r"`(\d+)`; `\$([0-9.]+)`", truth_cell)
        rows.append({
            "row": f"{cells[0]} | {cells[1][:40]}",
            "claim_cost": float(m_cost.group(1)) if m_cost else None,
            "claim_ratio": float(m_ratio.group(1)) if m_ratio else None,
            "claim_truth_tok": int(m_truth.group(1)) if m_truth else None,
            "claim_truth_cost": float(m_truth.group(2)) if m_truth else None,
        })
    return rows


def raw_rows():
    out = []
    for fn in ("raw_otlp_results.json", "raw_native_results.json"):
        for r in json.load(open(os.path.join(LF, fn)))["results"]:
            obs = r["stored_observations"]
            out.append({
                "label": r["label"], "provider": "openai" if r["provider"] == "synthetic" else r["provider"],
                "case_id": r["case_id"], "n_obs": len(obs),
                "n_traces": len({o["traceId"] for o in obs}),
                "cost": sum(o.get("totalCost") or 0 for o in obs),
                "tok": sum((o.get("usageDetails") or {}).get("total", 0) for o in obs),
                "uncosted_usage": sum(1 for o in obs if o.get("usageDetails") and o.get("totalCost") is None),
                "types": [o["type"] for o in obs],
            })
    return out


def main():
    claims, raws = rows_from_result(), raw_rows()
    assert len(claims) == len(raws), (len(claims), len(raws))
    bad = 0
    for c, r in zip(claims, raws):
        tt, tc = truth(r["provider"], r["case_id"])
        ratio = r["cost"] / tc if tc else None
        probs = []
        if c["claim_cost"] is not None and abs(c["claim_cost"] - r["cost"]) > 1e-9:
            probs.append(f"stored cost claim {c['claim_cost']} != raw {r['cost']:.10g}")
        if c["claim_cost"] is None and r["cost"]:
            probs.append(f"claimed no cost, raw {r['cost']}")
        if tc is not None and c["claim_truth_cost"] is not None and abs(c["claim_truth_cost"] - tc) > 1e-9:
            probs.append(f"truth cost claim {c['claim_truth_cost']} != mine {tc:.10g}")
        if tt is not None and c["claim_truth_tok"] is not None and c["claim_truth_tok"] != tt:
            probs.append(f"truth tok claim {c['claim_truth_tok']} != mine {tt}")
        if ratio is not None and c["claim_ratio"] is not None and abs(round(ratio, 4) - c["claim_ratio"]) > 1e-9:
            probs.append(f"ratio claim {c['claim_ratio']} != mine {ratio:.4f}")
        bad += bool(probs)
        print(f"{'OK ' if not probs else 'BAD'} {r['label']:<58} obs={r['n_obs']} tr={r['n_traces']} "
              f"cost={r['cost']:.8g} tok={r['tok']} truth=({tt}, {tc if tc is None else round(tc, 10)}) "
              f"ratio={'-' if ratio is None else f'{ratio:.4f}'} uncosted={r['uncosted_usage']} {'; '.join(probs)}")
    print(f"\nrows={len(claims)} mismatches={bad}")
    print("totals: obs", sum(r["n_obs"] for r in raws), "traces", sum(r["n_traces"] for r in raws),
          "uncosted usage obs", sum(r["uncosted_usage"] for r in raws))


if __name__ == "__main__":
    main()
