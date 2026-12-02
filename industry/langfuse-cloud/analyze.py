"""Analyze raw_otlp_results.json and raw_native_results.json against tracecheck ground truth."""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# Official list prices used by Langfuse Cloud 4.91.0 (verified via /api/public/models):
# claude-sonnet-4-5-20250929: input $3/M, 5m cache write $3.75/M, 1h cache write $6/M, cache read $0.30/M, output $15/M
# gpt-5: input $1.25/M, cached $0.125/M, output (incl. reasoning) $10/M
# gemini-2.5-pro (<=200k): input $1.25/M, cached $0.125/M, output (candidates + thoughts) $10/M

TRUTH = {
    ("anthropic", "create/cache_write"): {
        "in_total": 1937, "in_fresh": 37, "cr": 0, "cw5m": 1900, "cw1h": 0, "out": 111, "reas": 0, "tot": 2048,
        "cost": 37 * 3e-6 + 1900 * 3.75e-6 + 111 * 15e-6,  # 0.008901
    },
    ("anthropic", "create/cache_read"): {
        "in_total": 1954, "in_fresh": 41, "cr": 1900, "cw5m": 13, "cw1h": 0, "out": 123, "reas": 0, "tot": 2077,
        "cost": 41 * 3e-6 + 1900 * 0.30e-6 + 13 * 3.75e-6 + 123 * 15e-6,  # 0.00258675
    },
    ("anthropic", "create_stream/cumulative"): {
        "in_total": 1954, "in_fresh": 41, "cr": 1900, "cw5m": 13, "cw1h": 0, "out": 123, "reas": 0, "tot": 2077,
        "cost": 41 * 3e-6 + 1900 * 0.30e-6 + 13 * 3.75e-6 + 123 * 15e-6,  # 0.00258675
    },
    ("anthropic", "create/thinking"): {
        "in_total": 29, "in_fresh": 29, "cr": 0, "cw5m": 0, "cw1h": 0, "out": 800, "reas": 650, "tot": 829,
        "cost": 29 * 3e-6 + 800 * 15e-6,  # 0.012087
    },
    ("anthropic", "create/cache_write_1h"): {
        "in_total": 1937, "in_fresh": 37, "cr": 0, "cw5m": 0, "cw1h": 1900, "out": 111, "reas": 0, "tot": 2048,
        "cost": 37 * 3e-6 + 1900 * 6e-6 + 111 * 15e-6,  # 0.013176
    },
    ("anthropic", "create/cache_write_mixed"): {
        "in_total": 1937, "in_fresh": 37, "cr": 0, "cw5m": 400, "cw1h": 1500, "out": 111, "reas": 0, "tot": 2048,
        "cost": 37 * 3e-6 + 400 * 3.75e-6 + 1500 * 6e-6 + 111 * 15e-6,  # 0.012276
    },
    ("openai", "chat/cached"): {
        "in_total": 2006, "in_fresh": 86, "cr": 1920, "cw5m": 0, "cw1h": 0, "out": 300, "reas": 0, "tot": 2306,
        "cost": 86 * 1.25e-6 + 1920 * 0.125e-6 + 300 * 10e-6,  # 0.0033475
    },
    ("openai", "chat_stream_usage/cached"): {
        "in_total": 2006, "in_fresh": 86, "cr": 1920, "cw5m": 0, "cw1h": 0, "out": 300, "reas": 0, "tot": 2306,
        "cost": 86 * 1.25e-6 + 1920 * 0.125e-6 + 300 * 10e-6,
    },
    ("openai", "chat_stream_no_usage/cached"): {
        "in_total": None, "in_fresh": None, "cr": None, "cw5m": None, "cw1h": None, "out": None, "reas": None, "tot": None,
        "cost": None,
    },
    ("openai", "chat/reasoning"): {
        "in_total": 120, "in_fresh": 120, "cr": 0, "cw5m": 0, "cw1h": 0, "out": 900, "reas": 640, "tot": 1020,
        "cost": 120 * 1.25e-6 + 900 * 10e-6,  # 0.00915
    },
    ("openai", "responses/reasoning"): {
        "in_total": 120, "in_fresh": 120, "cr": 0, "cw5m": 0, "cw1h": 0, "out": 900, "reas": 640, "tot": 1020,
        "cost": 120 * 1.25e-6 + 900 * 10e-6,  # 0.00915
    },
    ("synthetic", "openai_reasoning_spec"): {
        "in_total": 120, "in_fresh": 120, "cr": 0, "cw5m": 0, "cw1h": 0, "out": 900, "reas": 640, "tot": 1020,
        "cost": 120 * 1.25e-6 + 900 * 10e-6,
    },
    ("synthetic", "openai_reasoning_nonstandard"): {
        "in_total": 120, "in_fresh": 120, "cr": 0, "cw5m": 0, "cw1h": 0, "out": 900, "reas": 640, "tot": 1020,
        "cost": 120 * 1.25e-6 + 900 * 10e-6,
    },
    ("gemini", "generate/cached"): {
        "in_total": 2006, "in_fresh": 86, "cr": 1920, "cw5m": 0, "cw1h": 0, "out": 300, "reas": 0, "tot": 2306,
        "cost": 86 * 1.25e-6 + 1920 * 0.125e-6 + 300 * 10e-6,  # 0.0033475
    },
    ("gemini", "generate/thinking"): {
        "in_total": 120, "in_fresh": 120, "cr": 0, "cw5m": 0, "cw1h": 0, "out": 900, "reas": 640, "tot": 1020,
        "cost": 120 * 1.25e-6 + 900 * 10e-6,  # 0.00915
    },
}


def scope_of(obs: dict) -> str:
    md = obs.get("metadata") or {}
    if "scope.name" in md:
        return str(md["scope.name"])
    sc = md.get("scope")
    if isinstance(sc, dict):
        return sc.get("name", "")
    return str(sc or "")


def print_suite(title: str, records: list[dict], model_id_map: dict[str, str]):
    print(f"\n================ {title} ================")
    for r in records:
        label = r["label"]
        t = TRUTH.get((r["provider"], r["case_id"]), {})
        obs_list = r["stored_observations"]
        sent = r["sent_spans"]
        tot_cost = sum(o.get("totalCost") or 0.0 for o in obs_list)
        tot_tokens = sum((o.get("usageDetails") or {}).get("total", 0) for o in obs_list)
        want_cost = t.get("cost")
        want_tot = t.get("tot")
        cost_ratio = f"{tot_cost / want_cost:.4f}x" if want_cost else "N/A"
        tok_ratio = f"{tot_tokens / want_tot:.4f}x" if want_tot else "N/A"
        print(f"\n[{label}] sent={len(sent)} stored={len(obs_list)} | sum_tok={tot_tokens} (want={want_tot}, {tok_ratio}) | sum_cost=${tot_cost:.7f} (want={f'${want_cost:.7f}' if want_cost is not None else 'N/A'}, {cost_ratio})")
        for s in sent:
            print(f"  SENT   scope={s['scope']} name={s['name']} attrs={json.dumps(s['usage_attrs'])}")
        for o in obs_list:
            mid = o.get("internalModelId")
            mname = model_id_map.get(mid, mid)
            print(
                f"  STORED type={o.get('type')} name={o.get('name')} scope={scope_of(o)} "
                f"model={o.get('model')} matched={mname} tier={o.get('usagePricingTierName')}\n"
                f"         usage(in/out/tot)={o.get('inputUsage')}/{o.get('outputUsage')}/{o.get('totalUsage')} "
                f"usageDetails={json.dumps(o.get('usageDetails'))}\n"
                f"         cost(in/out/tot)={o.get('inputCost')}/{o.get('outputCost')}/{o.get('totalCost')} "
                f"costDetails={json.dumps(o.get('costDetails'))} "
                f"prices(in/out/tot)={o.get('inputPrice')}/{o.get('outputPrice')}/{o.get('totalPrice')}"
            )


def main():
    otlp = json.load(open(os.path.join(HERE, "raw_otlp_results.json")))
    native = json.load(open(os.path.join(HERE, "raw_native_results.json")))

    model_id_map = {m["id"]: m["modelName"] for m in otlp["models"]["target_models"]}
    print("Cloud version:", otlp["health"])
    print("OTLP totals:", otlp["totals"])
    print("Native totals:", native["totals"])
    print("Native packages:", native["packages"])
    # Collect unique OTLP package versions
    pkgs = {}
    for r in otlp["results"]:
        pkgs.update(r.get("packages") or {})
    print("OTLP packages:", json.dumps(pkgs, sort_keys=True))

    print_suite("OTLP SUITE", otlp["results"], model_id_map)
    print_suite("NATIVE LANGFUSE PYTHON SDK SUITE", native["results"], model_id_map)


if __name__ == "__main__":
    main()
