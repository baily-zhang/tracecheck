#!/usr/bin/env python3
"""Reproducible script for the 7 endpoint/auth probe requests (probe_* cases).

In the original 2026-12-01 run these 7 probes were executed interactively before
run_tests.py, so their raw HTTP response bodies were not saved to results_raw.json.
This script was added post-review for re-run reproducibility; it was NOT executed
against live traffic during the post-review revision.

Usage:
    python3 run_probes.py [--out probes_raw.json]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cf_common  # noqa: E402
import run_tests  # noqa: E402


def build_probes() -> list[dict[str, Any]]:
    return [
        {
            "id": "probe_native_llama",
            "description": "Legacy native gateway path /workers-ai/@cf/... with Authorization + cf-aig-authorization (expected HTTP 401)",
            "endpoint_mode": "gateway",
            "path": "workers-ai/@cf/meta/llama-3.1-8b-instruct-fp8-fast",
            "model_label": "@cf/meta/llama-3.1-8b-instruct-fp8-fast",
            "payload": {
                "messages": [{"role": "user", "content": "Say hello."}],
                "max_tokens": 10,
            },
        },
        {
            "id": "probe_rest_v1_chat",
            "description": "REST API /ai/v1/chat/completions with cf-aig-gateway-id (Granite 4.0 Micro)",
            "endpoint_mode": "rest_api",
            "path": "ai/v1/chat/completions",
            "payload": {
                "model": "@cf/ibm-granite/granite-4.0-h-micro",
                "messages": [{"role": "user", "content": "Reply with one word: ok."}],
                "max_tokens": 10,
                "temperature": 0,
            },
        },
        {
            "id": "probe_compat_chat",
            "description": "OpenAI-compat /compat/chat/completions (Granite 4.0 Micro)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "payload": {
                "model": "workers-ai/@cf/ibm-granite/granite-4.0-h-micro",
                "messages": [{"role": "user", "content": "Reply with one word: ok."}],
                "max_tokens": 10,
                "temperature": 0,
            },
        },
        {
            "id": "probe_native_granite",
            "description": "Legacy native gateway path /workers-ai/@cf/... with Granite + both auth headers (expected HTTP 401)",
            "endpoint_mode": "gateway",
            "path": "workers-ai/@cf/ibm-granite/granite-4.0-h-micro",
            "model_label": "@cf/ibm-granite/granite-4.0-h-micro",
            "payload": {
                "messages": [{"role": "user", "content": "Say hello."}],
                "max_tokens": 10,
            },
        },
        {
            "id": "probe_native_aig_auth_only",
            "description": "Legacy native gateway path /workers-ai/@cf/... with cf-aig-authorization only (expected HTTP 401)",
            "endpoint_mode": "gateway_aig_auth_only",
            "path": "workers-ai/@cf/ibm-granite/granite-4.0-h-micro",
            "model_label": "@cf/ibm-granite/granite-4.0-h-micro",
            "payload": {
                "messages": [{"role": "user", "content": "Say hello."}],
                "max_tokens": 10,
            },
        },
        {
            "id": "probe_workersai_v1_chat",
            "description": "Workers AI OpenAI-compat /workers-ai/v1/chat/completions (Granite 4.0 Micro)",
            "endpoint_mode": "gateway",
            "path": "workers-ai/v1/chat/completions",
            "payload": {
                "model": "@cf/ibm-granite/granite-4.0-h-micro",
                "messages": [{"role": "user", "content": "Reply with two words: blue sky."}],
                "max_tokens": 16,
                "temperature": 0,
            },
        },
        {
            "id": "probe_rest_ai_run",
            "description": "Native REST /ai/run/@cf/... with cf-aig-gateway-id (Granite 4.0 Micro)",
            "endpoint_mode": "rest_api",
            "path": "ai/run/@cf/ibm-granite/granite-4.0-h-micro",
            "model_label": "@cf/ibm-granite/granite-4.0-h-micro",
            "payload": {
                "messages": [{"role": "user", "content": "Reply with two words: blue sky."}],
                "max_tokens": 16,
                "temperature": 0,
            },
        },
    ]


def send_probe(spec: dict[str, Any], secrets: dict[str, str], run_id: str) -> dict[str, Any]:
    if spec["endpoint_mode"] != "gateway_aig_auth_only":
        return run_tests.send_case(spec, secrets, run_id)

    url = cf_common.gateway_url(spec["path"], secrets=secrets)
    headers = {
        "cf-aig-authorization": f"Bearer {secrets['CLOUDFLARE_API_TOKEN']}",
        "Content-Type": "application/json",
        "User-Agent": run_tests.UA,
        "cf-aig-metadata": json.dumps({"case": spec["id"], "run": run_id}),
    }
    t0 = time.time()
    status, hdrs, raw = cf_common._http_request(
        "POST", url, headers, json.dumps(spec["payload"]).encode("utf-8"), timeout=90
    )
    elapsed_ms = round((time.time() - t0) * 1000, 1)
    cf_hdrs = {k: v for k, v in hdrs.items() if k.startswith("cf-aig") or k in ("content-type", "cf-ray")}
    parsed = run_tests.parse_json_response(raw)
    return {
        "id": spec["id"],
        "description": spec["description"],
        "endpoint_mode": spec["endpoint_mode"],
        "path": spec["path"],
        "request_model": spec.get("model_label"),
        "http_status": status,
        "elapsed_ms": elapsed_ms,
        "cf_headers": cf_hdrs,
        "log_id": cf_hdrs.get("cf-aig-log-id"),
        "response_usage": parsed.get("usage"),
        "parsed": parsed,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "probes_raw.json"))
    args = ap.parse_args()

    secrets = cf_common.load_secrets()
    run_id = dt.datetime.now(dt.timezone.utc).strftime("probe%Y%m%d%H%M%S")
    results = []
    for spec in build_probes():
        res = send_probe(spec, secrets, run_id)
        print(f"{spec['id']}: HTTP={res['http_status']} log_id={res['log_id']} usage={res['response_usage']}")
        results.append(res)

    out_obj = cf_common.redact(
        {
            "run_id": run_id,
            "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "gateway_id": cf_common.GATEWAY_ID,
            "cases": results,
        },
        secrets,
    )
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out_obj, f, indent=2)
    print(f"Wrote redacted probe results to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
