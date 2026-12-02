#!/usr/bin/env python3
"""Analyze captured Cloudflare AI Gateway telemetry: response usage (truth) vs REST logs vs GraphQL analytics."""

from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NEURON_USD = 0.011 / 1000.0  # $0.011 per 1,000 Neurons (official Workers AI rate)

# Official per-token rates (USD per 1M tokens) from https://developers.cloudflare.com/workers-ai/platform/pricing/
# and /ai/models/search API metadata
MODEL_RATES = {
    "@cf/ibm-granite/granite-4.0-h-micro": (0.017, 0.112),
    "@cf/meta/llama-3.2-11b-vision-instruct": (0.0485, 0.676),
    "@cf/openai/gpt-oss-20b": (0.200, 0.300),
    "@cf/google/gemma-4-26b-a4b-it": (0.100, 0.300),
}


def load_json_if_exists(name: str):
    p = os.path.join(HERE, name)
    if not os.path.exists(p):
        return None
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def main() -> int:
    main_r = load_json_if_exists("results_raw.json") or {}
    pref_r = load_json_if_exists("prefix_cache_raw.json") or {}
    snap = load_json_if_exists("telemetry_snapshot.json")

    if snap:
        rest_logs = snap.get("rest_logs") or []
        gql = snap.get("graphql_analytics") or {}
    else:
        rest_logs = main_r.get("all_logs") or []
        gql = main_r.get("graphql_analytics") or {}

    accts = (((gql.get("body") or {}).get("data") or {}).get("viewer") or {}).get("accounts") or []
    gql_per = {}
    gql_by_mod = []
    if accts:
        gql_by_mod = accts[0].get("byModelCached") or []
        for row in accts[0].get("perRequest") or []:
            rid = (row.get("dimensions") or {}).get("requestId")
            if rid:
                gql_per[rid] = row

    case_by_id = {}
    for c in (main_r.get("cases") or []) + (pref_r.get("cases") or []):
        if c.get("log_id"):
            case_by_id[c["log_id"]] = c

    print(f"Total REST logs: {len(rest_logs)} | Total GraphQL perRequest rows: {len(gql_per)}")
    tot_rest_cost = 0.0
    tot_gql_cost = 0.0
    tot_neurons = 0.0
    tot_in = 0
    tot_out = 0
    tot_gql_in = 0
    tot_gql_out = 0

    for r in sorted(rest_logs, key=lambda x: x.get("created_at", "")):
        lid = r["id"]
        c = case_by_id.get(lid)
        cname = c["id"] if c else (r.get("metadata") or {}).get("case", "?")
        gq = gql_per.get(lid)
        um = r.get("usage_metadata") or {}
        ru = (c.get("response_usage") or {}) if c else {}
        neurons = float(um.get("neurons") or 0.0)
        if not r.get("cached"):
            tot_neurons += neurons
        rcost = float(r.get("cost") or 0.0)
        tot_rest_cost += rcost
        tot_in += int(r.get("tokens_in") or 0)
        tot_out += int(r.get("tokens_out") or 0)

        if gq:
            gsum = gq["sum"]
            tot_gql_cost += float(gsum.get("cost") or 0.0)
            tot_gql_in += int(gsum.get("tokensIn") or 0)
            tot_gql_out += int(gsum.get("tokensOut") or 0)
            gql_str = (
                f"OK in={gsum['tokensIn']} out={gsum['tokensOut']} "
                f"c_in={gsum['cachedTokensIn']} c_out={gsum['cachedTokensOut']} "
                f"cost={gsum['cost']:.9f}"
            )
        else:
            gql_str = "MISSING"

        calc_n = neurons * NEURON_USD if neurons else 0.0
        m = r.get("model", "")
        calc_t = None
        if m in MODEL_RATES and r.get("status_code") == 200 and not r.get("cached"):
            rin, rout = MODEL_RATES[m]
            calc_t = (int(r["tokens_in"]) * rin + int(r["tokens_out"]) * rout) / 1e6
        t_str = f"{calc_t:.9f}" if calc_t is not None else "-"
        r_in_resp = ru.get("prompt_tokens", "-")
        r_out_resp = ru.get("completion_tokens", "-")
        print(
            f"{r['created_at']} | {cname:36s} | {r['model']:36s} | {r['path']:36s} | "
            f"st={r['status_code']} cached={str(r['cached']):5s} | "
            f"resp={r_in_resp}/{r_out_resp} | "
            f"rest={r['tokens_in']}/{r['tokens_out']} cost={rcost:.9f} | "
            f"n_usd={calc_n:.9f} t_usd={t_str:11s} | gql={gql_str}"
        )

    print(
        f"\nTOTALS: uncached_neurons={tot_neurons:.4f}/10000 ({tot_neurons/100:.2f}%) | "
        f"REST in={tot_in} out={tot_out} cost=${tot_rest_cost:.9f} | "
        f"GQL in={tot_gql_in} out={tot_gql_out} cost=${tot_gql_cost:.9f}"
    )
    print("\nGRAPHQL BY MODEL/CACHED:")
    print(json.dumps(gql_by_mod, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
