#!/usr/bin/env python3
"""Fetch complete REST logs + GraphQL analytics for gateway 'tracecheck' and save redacted snapshot."""

from __future__ import annotations

import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cf_common  # noqa: E402
import run_tests  # noqa: E402


def main() -> int:
    secrets = cf_common.load_secrets()
    now = dt.datetime.now(dt.timezone.utc)
    start = (now - dt.timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end = (now + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    st_logs, logs_body = cf_common.list_logs(cf_common.GATEWAY_ID, per_page=50, page=1, secrets=secrets)
    logs_list = logs_body.get("result", []) if isinstance(logs_body, dict) else []

    gql = run_tests.fetch_graphql_analytics(secrets, start, end)
    accts = (((gql.get("body") or {}).get("data") or {}).get("viewer") or {}).get("accounts") or []
    per_req = accts[0].get("perRequest") or [] if accts else []
    by_mod = accts[0].get("byModelCached") or [] if accts else []

    gql_ids = {(r.get("dimensions") or {}).get("requestId") for r in per_req}
    missing_ids = [r["id"] for r in logs_list if r.get("id") and r["id"] not in gql_ids]
    missing_check = None
    if missing_ids:
        day_start = (now - dt.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
        q_missing = """
        query ($accountTag: string!, $start: Time!, $end: Time!, $ids: [string!]!) {
          viewer {
            accounts(filter: { accountTag: $accountTag }) {
              aiGatewayRequestsAdaptiveGroups(
                limit: 100
                filter: { datetimeHour_geq: $start, datetimeHour_leq: $end, requestId_in: $ids }
              ) {
                count
                dimensions {
                  datetime
                  gateway
                  requestId
                  sampleInterval
                  model
                  statusCode
                }
              }
            }
          }
        }
        """.strip()
        st_m, _, body_m = cf_common.cf_api(
            "POST",
            "/graphql",
            secrets=secrets,
            payload={
                "query": q_missing,
                "variables": {
                    "accountTag": secrets["CLOUDFLARE_ACCOUNT_ID"],
                    "start": day_start,
                    "end": end,
                    "ids": missing_ids,
                },
            },
        )
        missing_check = {"missing_ids": missing_ids, "http_status": st_m, "query": q_missing, "body": body_m}

    out_path = os.path.join(HERE, "telemetry_snapshot.json")
    snap = cf_common.redact(
        {
            "captured_utc": now.isoformat(),
            "rest_logs_http": st_logs,
            "rest_logs_result_info": logs_body.get("result_info") if isinstance(logs_body, dict) else None,
            "rest_logs": logs_list,
            "graphql_analytics": gql,
            "missing_request_id_check": missing_check,
        },
        secrets,
    )
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=2)

    print(f"REST logs count: {len(logs_list)} | GraphQL perRequest count: {len(per_req)} | byModelCached groups: {len(by_mod)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
