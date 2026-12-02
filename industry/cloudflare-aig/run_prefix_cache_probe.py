#!/usr/bin/env python3
"""2-request Workers AI upstream prefix-caching probe through Cloudflare AI Gateway.

Tests whether upstream prompt prefix caching (prompt_tokens_details.cached_tokens > 0)
on @cf/google/gemma-4-26b-a4b-it ($0.10/M input, $0.05/M cached input, $0.30/M output)
is accurately reflected in AI Gateway REST logs and GraphQL analytics.

Uses cf-aig-skip-cache: true so the AI Gateway response cache does not intercept the pair,
and x-session-affinity to route both requests to the same Workers AI prefix-cache worker.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cf_common  # noqa: E402
import run_tests  # noqa: E402


def build_shared_prefix() -> str:
    # ~1,300 tokens of deterministic structured reference text to cross prefix-cache threshold (typically 1024 tokens)
    lines = [
        "Reference catalog of synthetic inventory items for prefix caching verification:"
    ]
    for i in range(1, 95):
        lines.append(
            f"Item-{i:03d}: code=TC{i:04d}, category=widget-{(i % 7) + 1}, "
            f"warehouse=zone-{(i % 5) + 1}, mass_grams={100 + i * 3}, "
            f"note=standard calibration reference unit number {i}."
        )
    return "\n".join(lines)


def main() -> int:
    secrets = cf_common.load_secrets()
    run_id = dt.datetime.now(dt.timezone.utc).strftime("p%Y%m%d%H%M%S")
    prefix = build_shared_prefix()
    session_id = f"tracecheck-prefix-{run_id}"

    specs = [
        {
            "id": "prefix_cache_cold",
            "description": "Upstream prefix cache cold request (Gemma 4 26B A4B, cf-aig-skip-cache=true)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "headers": {
                "cf-aig-skip-cache": "true",
                "x-session-affinity": session_id,
            },
            "payload": {
                "model": "workers-ai/@cf/google/gemma-4-26b-a4b-it",
                "messages": [
                    {"role": "system", "content": prefix},
                    {"role": "user", "content": "What is the code for Item-010? Reply with only the code."},
                ],
                "max_tokens": 32,
                "temperature": 0,
            },
        },
        {
            "id": "prefix_cache_warm",
            "description": "Upstream prefix cache warm request (same system prefix, different question)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "headers": {
                "cf-aig-skip-cache": "true",
                "x-session-affinity": session_id,
            },
            "payload": {
                "model": "workers-ai/@cf/google/gemma-4-26b-a4b-it",
                "messages": [
                    {"role": "system", "content": prefix},
                    {"role": "user", "content": "What is the code for Item-020? Reply with only the code."},
                ],
                "max_tokens": 32,
                "temperature": 0,
            },
        },
    ]

    out_cases = []
    for idx, spec in enumerate(specs, 1):
        print(f"[{idx}/2] Running {spec['id']}...", flush=True)
        res = run_tests.send_case(spec, secrets, run_id)
        print(
            f"    HTTP={res['http_status']} cache={res['cache_status_header']} "
            f"log_id={res['log_id']} usage={res['response_usage']}",
            flush=True,
        )
        out_cases.append(res)
        if idx == 1:
            time.sleep(2)

    time.sleep(6)
    st_logs, logs_body = cf_common.list_logs(cf_common.GATEWAY_ID, per_page=50, page=1, secrets=secrets)
    logs_list = logs_body.get("result", []) if isinstance(logs_body, dict) else []
    logs_by_id = {row.get("id"): row for row in logs_list if isinstance(row, dict) and row.get("id")}
    for c in out_cases:
        c["gateway_log"] = logs_by_id.get(c.get("log_id"))

    out_path = os.path.join(HERE, "prefix_cache_raw.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(cf_common.redact({"run_id": run_id, "cases": out_cases}, secrets), f, indent=2)
    print(f"Wrote {out_path}")
    for c in out_cases:
        gl = c.get("gateway_log") or {}
        print(
            c["id"],
            "REST LOG: in=", gl.get("tokens_in"),
            "out=", gl.get("tokens_out"),
            "cost=", gl.get("cost"),
            "usage_metadata=", gl.get("usage_metadata"),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
