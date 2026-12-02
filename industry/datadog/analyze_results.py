"""Summarize raw_results.json into detailed per-scenario token/cost comparisons."""

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))

with open(os.path.join(HERE, "raw_results.json"), "r", encoding="utf-8") as f:
    doc = json.load(f)

print(
    f"Run ID: {doc['run_id']} | dd_delay={doc['dd_ingestion_delay_s']}s | "
    f"otlp_delay={doc['otlp_ingestion_delay_s']}s"
)
print(
    f"Total scenarios={doc['total_scenarios']} | "
    f"sent_otlp_spans={doc['total_sent_otlp_spans']} | "
    f"stored_spans={doc['total_stored_spans']}\n"
)

for r in doc["results"]:
    print(f"=== {r['slug']} ({r['path']} | {r['provider']} | {r['stack']} | {r['case_id']}) ===")
    if r.get("sent_spans"):
        for s in r["sent_spans"]:
            print("  SENT:", s.get("name"), "scope=", s.get("scope"), "usage=", s.get("usage_attrs"))
    for sp in r["stored_spans"]:
        m = sp["metrics"]
        interesting_tags = [
            t for t in sp["tags"]
            if any(k in t for k in (
                "matched_", "model_match", "cost_estimate", "context_tier",
                "source:", "usage.", "otel.library", "error", "mapping", "warning",
            ))
        ]
        # Print cost breakdown in USD alongside raw nanodollars
        cost_usd = {k: round(v / 1e9, 9) for k, v in m.items() if "cost" in k}
        toks = {k: v for k, v in m.items() if "token" in k or "cache" in k or "reason" in k}
        print(
            f"  STORED: name={sp['name']} kind={sp['span_kind']} "
            f"prov={sp['model_provider']} model={sp['model_name']} "
            f"trace={str(sp['trace_id'])[:12]} parent={sp['parent_id']}"
        )
        print(f"    tokens={json.dumps(toks, sort_keys=True)}")
        print(f"    costs_usd={json.dumps(cost_usd, sort_keys=True)}")
        print(f"    meta={json.dumps(sp['metadata'], sort_keys=True)}")
        print(f"    tags={interesting_tags}")
    if not r["stored_spans"]:
        print("  STORED: NONE (0 spans)")
