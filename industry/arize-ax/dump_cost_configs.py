"""Dump Arize AX default Cost Config summary (read-only) and verify all scenario numbers vs truth."""

import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import ax_common


def dump_cost_configs() -> dict:
    q_custom = """
    {
      account {
        costConfigs(first: 50, isDefault: false) {
          edges { node { modelName llmProvider isDefault } }
        }
      }
    }
    """
    _, r_custom = ax_common.graphql_query(q_custom)
    custom_edges = ((((r_custom or {}).get("data") or {}).get("account") or {}).get("costConfigs") or {}).get("edges") or []

    q_default = """
    query($after: String) {
      account {
        costConfigs(first: 200, after: $after, isDefault: true) {
          pageInfo { hasNextPage endCursor }
          edges {
            node {
              modelName
              modelRegex
              llmProvider
              tokenConfigs { tokenName tokenCostDollars pricingStartsAtTokenCount }
            }
          }
        }
      }
    }
    """
    all_default = []
    after = None
    for _ in range(30):
        _, r = ax_common.graphql_query(q_default, {"after": after})
        cc = r["data"]["account"]["costConfigs"]
        all_default.extend(e["node"] for e in cc["edges"])
        if not cc["pageInfo"]["hasNextPage"]:
            break
        after = cc["pageInfo"]["endCursor"]

    tok_names = Counter()
    providers = Counter()
    for c in all_default:
        providers[c["llmProvider"]] += 1
        for tc in c["tokenConfigs"]:
            tok_names[tc["tokenName"]] += 1

    key_models = [
        ("claude-sonnet-4-5", "anthropic"),
        ("claude-opus-5-5", "anthropic"),
        ("claude-sonnet-5-5", "anthropic"),
        ("claude-haiku-4-5", "anthropic"),
        ("gpt-5", "openai"),
        ("gemini-2.5-pro", "gemini"),
        ("gemini-2.5-flash", "gemini"),
        ("sonar-deep-research", "perplexity"),
    ]
    selected = []
    for m, prov in key_models:
        for c in all_default:
            if c["modelName"] == m and c["llmProvider"] == prov:
                selected.append(c)

    summary = {
        "custom_cost_config_count": len(custom_edges),
        "default_cost_config_count": len(all_default),
        "token_names_across_defaults": dict(tok_names),
        "top_providers": providers.most_common(15),
        "selected_models": selected,
    }
    with open(os.path.join(HERE, "cost_configs_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    return summary


# Truth prices per token (matching Arize AX default Cost Configs & official list prices)
# Note: 1h Anthropic cache write is officially 2.0x base input ($6.00/1M for claude-sonnet-4-5),
# while 5m cache write is 1.25x ($3.75/1M).
TRUTH = {
    # label -> (in_fresh, cache_read, cache_write_5m, cache_write_1h, out_total, reasoning, truth_cost, notes)
    "anth-oinf-cw":        (37, 0, 1900, 0, 111, 0, 37*3e-6 + 1900*3.75e-6 + 111*15e-6, "claude-sonnet-4-5"),
    "anth-oinf-cr":        (41, 1900, 13, 0, 123, 0, 41*3e-6 + 1900*0.3e-6 + 13*3.75e-6 + 123*15e-6, "claude-sonnet-4-5"),
    "anth-oinf-stream":    (41, 1900, 13, 0, 123, 0, 41*3e-6 + 1900*0.3e-6 + 13*3.75e-6 + 123*15e-6, "claude-sonnet-4-5"),
    "anth-oinf-think":     (29, 0, 0, 0, 800, 650, 29*3e-6 + 800*15e-6, "claude-sonnet-4-5"),
    "anth-oinf-cw1h":      (37, 0, 0, 1900, 111, 0, 37*3e-6 + 1900*6.0e-6 + 111*15e-6, "claude-sonnet-4-5"),
    "anth-ollm-cw":        (37, 0, 1900, 0, 111, 0, 37*3e-6 + 1900*3.75e-6 + 111*15e-6, "claude-sonnet-4-5"),
    "anth-ollm-cr":        (41, 1900, 13, 0, 123, 0, 41*3e-6 + 1900*0.3e-6 + 13*3.75e-6 + 123*15e-6, "claude-sonnet-4-5"),
    "anth-ollm-stream":    (41, 1900, 13, 0, 123, 0, 41*3e-6 + 1900*0.3e-6 + 13*3.75e-6 + 123*15e-6, "claude-sonnet-4-5"),
    "anth-ollm-think":     (29, 0, 0, 0, 800, 650, 29*3e-6 + 800*15e-6, "claude-sonnet-4-5"),
    "anth-ollm-cw1h":      (37, 0, 0, 1900, 111, 0, 37*3e-6 + 1900*6.0e-6 + 111*15e-6, "claude-sonnet-4-5"),
    "anth-ollm-nootel-cw": (37, 0, 1900, 0, 111, 0, 37*3e-6 + 1900*3.75e-6 + 111*15e-6, "claude-sonnet-4-5"),
    "anth-ollm-nootel-cr": (41, 1900, 13, 0, 123, 0, 41*3e-6 + 1900*0.3e-6 + 13*3.75e-6 + 123*15e-6, "claude-sonnet-4-5"),
    "oai-oinf-cached":     (86, 1920, 0, 0, 300, 0, 86*1.25e-6 + 1920*0.125e-6 + 300*10e-6, "gpt-5"),
    "oai-oinf-reas":       (120, 0, 0, 0, 900, 640, 120*1.25e-6 + 900*10e-6, "gpt-5"),
    "oai-oinf-nousg":      (86, 1920, 0, 0, 300, 0, 86*1.25e-6 + 1920*0.125e-6 + 300*10e-6, "gpt-5 (API sent no usage)"),
    "oai-oinf-cached-http":(86, 1920, 0, 0, 300, 0, 86*1.25e-6 + 1920*0.125e-6 + 300*10e-6, "gpt-5"),
    "oai-ollm-cached":     (86, 1920, 0, 0, 300, 0, 86*1.25e-6 + 1920*0.125e-6 + 300*10e-6, "gpt-5"),
    "oai-ollm-reas":       (120, 0, 0, 0, 900, 640, 120*1.25e-6 + 900*10e-6, "gpt-5"),
    "oai-ollm-nousg":      (86, 1920, 0, 0, 300, 0, 86*1.25e-6 + 1920*0.125e-6 + 300*10e-6, "gpt-5 (API sent no usage)"),
    "gem-oinf-think":      (120, 0, 0, 0, 900, 640, 120*1.25e-6 + 900*10e-6, "gemini-2.5-pro"),
    "gem-oinf-cached":     (86, 1920, 0, 0, 300, 0, 86*1.25e-6 + 1920*0.125e-6 + 300*10e-6, "gemini-2.5-pro"),
    "gem-oinf-flash-think":(120, 0, 0, 0, 900, 640, 120*0.3e-6 + 900*2.5e-6, "gemini-2.5-flash"),
    "gem-ollm-think":      (120, 0, 0, 0, 900, 640, 120*1.25e-6 + 900*10e-6, "gemini-2.5-pro"),
}


def main():
    cc_summary = dump_cost_configs()
    print(f"Custom CostConfigs: {cc_summary['custom_cost_config_count']}, Default CostConfigs: {cc_summary['default_cost_config_count']}")

    raw = json.load(open(os.path.join(HERE, "raw_results.json")))
    rest_by_sid = {s["context"]["span_id"]: s for s in raw["rest_spans"]}

    print("\n=== VERIFICATION TABLE ===")
    print(f"{'label':22s} | {'spans':5s} | {'stored_in':9s} | {'cr':4s} | {'cw':4s} | {'out':4s} | {'reas':4s} | {'stored_cost':11s} | {'truth_cost':10s} | {'ratio':7s}")
    print("-" * 112)
    by_model_check = {}
    for r in raw["sent_runs"]:
        lbl = r["label"]
        t_in, t_cr, t_cw5, t_cw1h, t_out, t_reas, t_cost, model = TRUTH[lbl]
        s_spans = [rest_by_sid[ss["span_id"]] for ss in r["sent_spans"] if ss["span_id"] in rest_by_sid]
        sum_prompt = 0
        sum_cr = 0
        sum_cw = 0
        sum_out = 0
        sum_reas = 0
        sum_cost = 0.0
        for sp in s_spans:
            ka = sp["kept_attrs"]
            sum_prompt += int(ka.get("llm.token_count.prompt") or 0)
            pd = ka.get("llm.token_count.prompt_details") or {}
            sum_cr += int(pd.get("cache_read") or 0)
            sum_cw += int(pd.get("cache_write") or 0)
            sum_out += int(ka.get("llm.token_count.completion") or 0)
            cd = ka.get("llm.token_count.completion_details") or {}
            sum_reas += int(cd.get("reasoning") or 0)
            sum_cost += float(ka.get("llm.cost.total") or 0.0)
            mname = ka.get("llm.model_name")
            by_model_check.setdefault(mname, [0, 0.0, 0, 0])
            by_model_check[mname][0] += 1
            by_model_check[mname][1] += float(ka.get("llm.cost.total") or 0.0)
            by_model_check[mname][2] += int(ka.get("llm.token_count.prompt") or 0)
            by_model_check[mname][3] += int(ka.get("llm.token_count.completion") or 0)
        ratio = sum_cost / t_cost if t_cost else 0.0
        print(f"{lbl:22s} | {len(s_spans):2d}/{len(r['sent_spans']):<2d} | {sum_prompt:9d} | {sum_cr:4d} | {sum_cw:4d} | {sum_out:4d} | {sum_reas:4d} | ${sum_cost:10.7f} | ${t_cost:9.7f} | {ratio:6.3f}x")

    print("\n=== AGGREGATE CHECK VS GRAPHQL costByModel ===")
    for m, (cnt, cost, pin, pout) in by_model_check.items():
        print(f"  {m:20s}: calls={cnt:2d}, prompt={pin:6d}, completion={pout:5d}, cost=${cost:.7f}")


if __name__ == "__main__":
    main()
