"""Read back all scenarios recorded in raw_sent.json from Datadog LLM Observability
Spans Search API, polling until both ddtrace and OTLP sentinels appear.
"""

import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import dd_common
from test_datadog_all import slim_dd_span


def main():
    secrets = dd_common.load_secrets()
    sent_path = os.path.join(HERE, "raw_sent.json")
    with open(sent_path, "r", encoding="utf-8") as f:
        sent_doc = json.load(f)

    run_id = sent_doc["run_id"]
    runs = sent_doc["runs"]

    otlp_runs = [r for r in runs if r.get("path") == "otlp" and r.get("slug") != "otlp-ctrl-no-conv-flag"]
    dd_runs = [r for r in runs if r.get("path") in ("ddtrace", "ddtrace-run")]

    t_otlp_last = max(r.get("sent_at", 0) for r in otlp_runs)
    t_dd_last = max(r.get("sent_at", 0) for r in dd_runs)

    dd_sentinel = dd_runs[-1]["ml_app"]
    otlp_sentinel = otlp_runs[-1]["ml_app"]

    print(f"Polling ddtrace sentinel ({dd_sentinel})...", flush=True)
    _, st_dd, spans_dd = dd_common.poll_until_spans(
        tags={"ml_app": dd_sentinel}, min_count=1, from_ts="now-1h", timeout_s=180, interval_s=5, secrets=secrets
    )
    dd_delay = round(time.time() - t_dd_last, 1)
    print(f"ddtrace sentinel status={st_dd} count={len(spans_dd)} (~{dd_delay}s after last dd send)", flush=True)

    print(f"Polling OTLP sentinel ({otlp_sentinel})...", flush=True)
    _, st_otlp, spans_otlp = dd_common.poll_until_spans(
        tags={"ml_app": otlp_sentinel}, min_count=1, from_ts="now-1h", timeout_s=420, interval_s=10, secrets=secrets
    )
    otlp_delay = round(time.time() - t_otlp_last, 1)
    print(f"OTLP sentinel status={st_otlp} count={len(spans_otlp)} (~{otlp_delay}s after last OTLP send)", flush=True)

    print("Waiting 20s settle buffer before reading all ml_apps...", flush=True)
    time.sleep(20)

    final_results = []
    for idx, r in enumerate(runs, 1):
        ml_app = r["ml_app"]
        st, raw_spans = dd_common.fetch_all_spans(
            from_ts="now-1h", to_ts="now", tags={"ml_app": ml_app}, secrets=secrets
        )
        slim = [slim_dd_span(sp) for sp in raw_spans]
        entry = {
            **r,
            "read_status": st,
            "stored_span_count": len(slim),
            "stored_spans": slim,
        }
        final_results.append(entry)
        costs = [round((s["metrics"].get("estimated_total_cost") or 0) / 1e9, 6) for s in slim]
        in_toks = [s["metrics"].get("input_tokens") for s in slim]
        out_toks = [s["metrics"].get("output_tokens") for s in slim]
        print(
            f"[{idx:02d}/{len(runs)}] {r['slug']:30s} sent={len(r.get('sent_spans', []))} "
            f"stored={len(slim)} in={in_toks} out={out_toks} cost={costs}",
            flush=True,
        )

    out_path = os.path.join(HERE, "raw_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "run_id": run_id,
                "dd_ingestion_delay_s": dd_delay,
                "otlp_ingestion_delay_s": otlp_delay,
                "total_scenarios": len(final_results),
                "total_sent_otlp_spans": sum(len(r.get("sent_spans", [])) for r in final_results if r.get("path") == "otlp"),
                "total_stored_spans": sum(r.get("stored_span_count", 0) for r in final_results),
                "results": final_results,
            },
            f,
            indent=2,
        )
    print(f"Saved {out_path}", flush=True)


if __name__ == "__main__":
    main()
