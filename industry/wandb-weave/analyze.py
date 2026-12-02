"""Re-compute summary tables and cost ratios from saved raw_*.json artifacts."""

from __future__ import annotations

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))

TRUTH = {
    ("anthropic", "create/cache_write"): (37 * 3.0 + 1900 * 3.75 + 111 * 15.0) / 1e6,
    ("anthropic", "create/cache_read"): (41 * 3.0 + 13 * 3.75 + 1900 * 0.30 + 123 * 15.0) / 1e6,
    ("anthropic", "create_stream/cumulative"): (41 * 3.0 + 13 * 3.75 + 1900 * 0.30 + 123 * 15.0) / 1e6,
    ("anthropic", "stream_helper/cumulative"): (41 * 3.0 + 13 * 3.75 + 1900 * 0.30 + 123 * 15.0) / 1e6,
    ("anthropic", "create/thinking"): (29 * 3.0 + 800 * 15.0) / 1e6,
    ("anthropic", "create/cache_write_1h"): (37 * 3.0 + 1900 * 6.0 + 111 * 15.0) / 1e6,
    ("anthropic", "create/cache_write_mixed"): (37 * 3.0 + 400 * 3.75 + 1500 * 6.0 + 111 * 15.0) / 1e6,
    ("openai", "chat/cached"): (86 * 1.25 + 1920 * 0.125 + 300 * 10.0) / 1e6,
    ("openai", "chat_stream_usage/cached"): (86 * 1.25 + 1920 * 0.125 + 300 * 10.0) / 1e6,
    ("openai", "responses/cached"): (86 * 1.25 + 1920 * 0.125 + 300 * 10.0) / 1e6,
    ("openai", "chat/reasoning"): (120 * 1.25 + 900 * 10.0) / 1e6,
    ("openai", "responses/reasoning"): (120 * 1.25 + 900 * 10.0) / 1e6,
    ("openai", "chat_stream_no_usage/cached"): 0.0,
    ("gemini", "generate/thinking"): (120 * 1.25 + 900 * 10.0) / 1e6,
    ("gemini", "stream/thinking"): (120 * 1.25 + 900 * 10.0) / 1e6,
    ("gemini", "generate/cached"): (86 * 1.25 + 1920 * 0.125 + 300 * 10.0) / 1e6,
}


def call_cost(call: dict) -> float:
    costs = ((call.get("summary") or {}).get("weave") or {}).get("costs") or {}
    total = 0.0
    for cv in costs.values():
        total += (
            (cv.get("prompt_tokens_total_cost") or 0.0)
            + (cv.get("completion_tokens_total_cost") or 0.0)
            + (cv.get("cache_read_input_tokens_total_cost") or 0.0)
            + (cv.get("cache_creation_input_tokens_total_cost") or 0.0)
        )
    return total


def main() -> None:
    nat = json.load(open(os.path.join(HERE, "raw_native_results.json"), encoding="utf-8"))
    gem = json.load(open(os.path.join(HERE, "raw_native_gemini_results.json"), encoding="utf-8"))
    otlp = json.load(open(os.path.join(HERE, "raw_otlp_results.json"), encoding="utf-8"))

    print("=== Path (a): Native weave SDK ===")
    for label, calls in [("native", nat["matched_calls"]), ("native-preimport", gem["matched_calls"])]:
        for c in reversed(calls):
            a = c["attributes"]
            prov, case = a["tc_provider"], a["tc_case"]
            truth = TRUTH[(prov, case)]
            got = call_cost(c)
            ratio = f"{got / truth:.4f}x" if truth > 0 else "n/a"
            print(f"{label:16s} | {prov:9s} | {case:27s} | truth=${truth:.6f} | got=${got:.6f} | {ratio}")

    print("\n=== Path (b): Weave OTLP (/otel/v1/traces) ===")
    for r in otlp["results"]:
        prov, stack, case = r["provider"], r["stack"], r["case_id"]
        truth = TRUTH[(prov, case)]
        got = sum(call_cost(c) for c in r["stored_calls"])
        ratio = f"{got / truth:.4f}x" if truth > 0 else "n/a"
        print(
            f"{prov:9s} | {stack:13s} | {case:27s} | spans={len(r['sent_spans'])}/{r['stored_calls_count']} "
            f"| auth={r['auth']:6s} | nootel={str(r['anthropic_otel_off']):5s} "
            f"| truth=${truth:.6f} | got=${got:.6f} | {ratio}"
        )

    b_nat = sum((c.get("storage_size_bytes") or 0) for c in nat["matched_calls"])
    b_gem = sum((c.get("storage_size_bytes") or 0) for c in gem["matched_calls"])
    b_otlp = sum((c.get("storage_size_bytes") or 0) for r in otlp["results"] for c in r["stored_calls"])
    n_tot = len(nat["matched_calls"]) + len(gem["matched_calls"]) + sum(len(r["stored_calls"]) for r in otlp["results"])
    print(f"\nTotal stored in Weave: {n_tot} calls, {b_nat + b_gem + b_otlp:,} bytes ({(b_nat + b_gem + b_otlp)/1e6:.3f} MB)")


if __name__ == "__main__":
    main()
