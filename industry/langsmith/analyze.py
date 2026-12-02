"""Analyze LangSmith raw_results.json against tracecheck ground truth.

Matches all OTLP runs (via metadata.OTEL_TRACE_ID / otel.resource.service.name) and
native SDK wrapper runs (via tags / metadata.tracecheck_slug), computes ground truth
tokens & costs, and prints a complete comparison table.
"""

from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
for p in (HERE, REPO):
    if p not in sys.path:
        sys.path.insert(0, p)

import mock_anthropic
import mock_gemini
import mock_openai

# Official list prices matching LangSmith's built-in /api/v1/model-price-map
# (per token).
PRICES = {
    "anthropic": {
        "input": 3.00e-6,
        "cache_read": 0.30e-6,
        "cache_write_5m": 3.75e-6,
        "cache_write_1h": 6.00e-6,
        "output": 15.00e-6,
    },
    "openai": {
        "input": 1.25e-6,
        "cache_read": 0.125e-6,
        "output": 10.00e-6,
    },
    "gemini": {
        "input": 1.25e-6,
        "cache_read": 0.125e-6,
        "output": 10.00e-6,
    },
}


def truth_for(provider: str, case_id: str) -> dict:
    if provider == "anthropic":
        sc_map = {
            "create/cache_write": "cache_write",
            "create/cache_read": "cache_read",
            "create_stream/cumulative": "cache_read",
            "create_stream/output_only": "cache_read",
            "create/thinking": "thinking",
            "create/cache_write_1h": "cache_write_1h",
            "create/cache_write_mixed": "cache_write_mixed",
        }
        u = mock_anthropic.SCENARIOS[sc_map[case_id]]
        p = PRICES["anthropic"]
        base_in = u["input_tokens"]
        cr = u["cache_read_input_tokens"]
        cw = u["cache_creation_input_tokens"]
        cc = u.get("cache_creation")
        if cc:
            cw_5m = cc.get("ephemeral_5m_input_tokens", 0)
            cw_1h = cc.get("ephemeral_1h_input_tokens", 0)
        else:
            cw_5m = cw
            cw_1h = 0
        out = u["output_tokens"]
        reas = u.get("output_tokens_details", {}).get("thinking_tokens", 0)
        tot_in = base_in + cr + cw
        cost = (
            base_in * p["input"]
            + cr * p["cache_read"]
            + cw_5m * p["cache_write_5m"]
            + cw_1h * p["cache_write_1h"]
            + out * p["output"]
        )
        return {
            "in": tot_in,
            "base_in": base_in,
            "cr": cr,
            "cw": cw,
            "cw_5m": cw_5m,
            "cw_1h": cw_1h,
            "out": out,
            "reas": reas,
            "total": tot_in + out,
            "cost": cost,
        }
    if provider == "openai":
        if case_id == "chat_stream_no_usage/cached":
            return {"in": None, "cr": None, "cw": 0, "cw_5m": 0, "cw_1h": 0, "out": None, "reas": None, "total": None, "cost": None}
        sc = "reasoning" if "reasoning" in case_id else "cached"
        u = mock_openai.SCENARIOS[sc]
        p = PRICES["openai"]
        base_in = u["prompt"] - u["cached"]
        cost = base_in * p["input"] + u["cached"] * p["cache_read"] + u["completion"] * p["output"]
        return {
            "in": u["prompt"],
            "base_in": base_in,
            "cr": u["cached"],
            "cw": 0,
            "cw_5m": 0,
            "cw_1h": 0,
            "out": u["completion"],
            "reas": u["reasoning"],
            "total": u["prompt"] + u["completion"],
            "cost": cost,
        }
    if provider == "gemini":
        sc = "thinking" if "thinking" in case_id else "cached"
        u = mock_gemini.SCENARIOS[sc]
        p = PRICES["gemini"]
        base_in = u["prompt"] - u["cached"]
        out = u["candidates"] + u["thoughts"]
        cost = base_in * p["input"] + u["cached"] * p["cache_read"] + out * p["output"]
        return {
            "in": u["prompt"],
            "base_in": base_in,
            "cr": u["cached"],
            "cw": 0,
            "cw_5m": 0,
            "cw_1h": 0,
            "out": out,
            "reas": u["thoughts"],
            "total": u["prompt"] + out,
            "cost": cost,
        }
    raise ValueError(provider)


def rematch_runs(data: dict) -> list[dict]:
    all_runs = []
    seen = set()
    for r in data.get("results", []):
        for sr in r.get("stored_runs", []):
            if sr["run_id"] not in seen:
                seen.add(sr["run_id"])
                all_runs.append(sr)
    for sr in data.get("unmatched_runs", []):
        if sr["run_id"] not in seen:
            seen.add(sr["run_id"])
            all_runs.append(sr)

    by_otel_tid: dict[str, list[dict]] = {}
    by_otel_svc: dict[str, list[dict]] = {}
    by_slug: dict[str, list[dict]] = {}

    for sr in all_runs:
        meta = sr.get("metadata") or {}
        otid = meta.get("OTEL_TRACE_ID")
        if isinstance(otid, str):
            by_otel_tid.setdefault(otid.lower(), []).append(sr)
        osvc = meta.get("otel.resource.service.name") or meta.get("service.name")
        if isinstance(osvc, str):
            by_otel_svc.setdefault(osvc, []).append(sr)
        tslug = meta.get("tracecheck_slug")
        if isinstance(tslug, str):
            by_slug.setdefault(tslug, []).append(sr)
        for tag in sr.get("tags") or []:
            by_slug.setdefault(tag, []).append(sr)

    matched_ids = set()
    rows = []
    for rec in data["results"]:
        full_slug = rec.get("full_slug") or rec.get("service_name")
        matched = []
        local_seen = set()

        def add(cands):
            for c in cands:
                if c["run_id"] not in local_seen:
                    local_seen.add(c["run_id"])
                    matched.append(c)
                    matched_ids.add(c["run_id"])

        if rec.get("mode") == "otlp":
            for sp in rec.get("sent_spans", []):
                add(by_otel_tid.get(sp["trace_id"].lower(), []))
            if full_slug:
                add(by_otel_svc.get(full_slug, []))
        else:
            if full_slug:
                add(by_slug.get(full_slug, []))

        rows.append({**rec, "stored_runs": matched})

    leftover = [r for r in all_runs if r["run_id"] not in matched_ids]
    print(f"Total runs={len(all_runs)}, matched={len(matched_ids)}, leftover={len(leftover)}")
    return rows


def main():
    path = os.path.join(HERE, "raw_results.json")
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    rows = rematch_runs(data)
    summary = []
    for r in rows:
        prov = r["provider"]
        stack = r["stack"]
        if r.get("anthropic_otel_off"):
            stack += "(no-sdk-otel)"
        case_id = r["case_id"]
        t = truth_for(prov, case_id)
        runs = r["stored_runs"]
        sent_n = len(r.get("sent_spans", [])) if r["mode"] == "otlp" else 1
        sum_in = sum((x.get("prompt_tokens") or 0) for x in runs)
        sum_out = sum((x.get("completion_tokens") or 0) for x in runs)
        sum_tot = sum((x.get("total_tokens") or 0) for x in runs)
        sum_cost = sum((x.get("total_cost") or 0.0) for x in runs)
        ratio = (sum_cost / t["cost"]) if (t["cost"] and t["cost"] > 0) else None
        ratio_s = f"{ratio:.4f}x" if ratio is not None else "n/a"
        tcost_s = f"${t['cost']:.6f}" if t["cost"] is not None else "n/a"
        print(
            f"{prov:9s} | {stack:26s} | {case_id:26s} | "
            f"runs={len(runs)}/{sent_n} | in={sum_in:4d}/{str(t['in']):>4s} out={sum_out:4d}/{str(t['out']):>4s} | "
            f"cost=${sum_cost:.6f}/{tcost_s} ({ratio_s}) | err={r.get('error')}"
        )
        for j, x in enumerate(runs):
            meta = x.get("metadata") or {}
            print(
                f"    run[{j}] name={x['name']!r} type={x['run_type']} model={meta.get('ls_model_name')} "
                f"prov={meta.get('ls_provider')} in={x['prompt_tokens']} out={x['completion_tokens']} tot={x['total_tokens']} "
                f"in_det={x['prompt_token_details']} out_det={x['completion_token_details']} "
                f"cost_in={x['prompt_cost']} cost_out={x['completion_cost']} cost_tot={x['total_cost']} "
                f"in_cdet={x['prompt_cost_details']} out_cdet={x['completion_cost_details']} err={x['error']}"
            )
        summary.append({
            "provider": prov,
            "stack": stack,
            "case_id": case_id,
            "mode": r["mode"],
            "sent_count": sent_n,
            "stored_count": len(runs),
            "truth": t,
            "sum_in": sum_in,
            "sum_out": sum_out,
            "sum_tot": sum_tot,
            "sum_cost": sum_cost,
            "cost_ratio": ratio,
            "error": r.get("error"),
            "runs": runs,
        })

    out_path = os.path.join(HERE, "analyzed_summary.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
