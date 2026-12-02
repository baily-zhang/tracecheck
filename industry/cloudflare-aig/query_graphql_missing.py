#!/usr/bin/env python3
"""Read-only GraphQL check for sampleInterval, the two missing requestIds (Finding #2),
and schema introspection of AI Gateway Sum/Dimensions fields (Finding #4).

Sends NO inference traffic and mutates NO gateways. Queries historical analytics
for the deleted 'tracecheck' gateway (2026-12-01T23:00Z-2026-12-02T00:00Z) and
checks `requestId_in` across a 24h window without a gateway filter.
Saves the redacted query and response to graphql_missing_check.json.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cf_common  # noqa: E402

MISSING_IDS = [
    "01a233ee-f4b0-7347-b932-131b6ab73fa5",  # probe_rest_v1_chat
    "01a233ee-f882-72e6-9f30-d3b7bdbd42d5",  # probe_compat_chat
]

QUERY = """
query (
  $accountTag: string!,
  $hourStart: Time!,
  $hourEnd: Time!,
  $dayStart: Time!,
  $dayEnd: Time!,
  $missingIds: [string!]!
) {
  viewer {
    accounts(filter: { accountTag: $accountTag }) {
      tracecheckRows: aiGatewayRequestsAdaptiveGroups(
        limit: 100
        filter: { datetimeHour_geq: $hourStart, datetimeHour_leq: $hourEnd, gateway: "tracecheck" }
        orderBy: [datetime_ASC]
      ) {
        count
        sum {
          cost
          tokensIn
          tokensOut
          cachedRequests
          erroredRequests
        }
        dimensions {
          datetime
          requestId
          sampleInterval
          model
          statusCode
          cached
        }
      }
      missingByRequestId: aiGatewayRequestsAdaptiveGroups(
        limit: 100
        filter: { datetimeHour_geq: $dayStart, datetimeHour_leq: $dayEnd, requestId_in: $missingIds }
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
  sumType: __type(name: "AccountAiGatewayRequestsAdaptiveGroupsSum") {
    fields {
      name
    }
  }
  dimsType: __type(name: "AccountAiGatewayRequestsAdaptiveGroupsDimensions") {
    fields {
      name
    }
  }
}
""".strip()


def main() -> int:
    secrets = cf_common.load_secrets()
    now = dt.datetime.now(dt.timezone.utc)
    variables = {
        "accountTag": secrets["CLOUDFLARE_ACCOUNT_ID"],
        "hourStart": "2026-12-01T23:00:00Z",
        "hourEnd": "2026-12-02T00:00:00Z",
        "dayStart": "2026-12-01T00:00:00Z",
        "dayEnd": "2026-12-02T00:00:00Z",
        "missingIds": MISSING_IDS,
    }
    st, _, body = cf_common.cf_api(
        "POST",
        "/graphql",
        secrets=secrets,
        payload={"query": QUERY, "variables": variables},
    )

    data = (body or {}).get("data") or {}
    accts = ((data.get("viewer") or {}).get("accounts")) or []
    rows = accts[0].get("tracecheckRows") or [] if accts else []
    missing = accts[0].get("missingByRequestId") or [] if accts else []
    sample_intervals = sorted({(r.get("dimensions") or {}).get("sampleInterval") for r in rows})
    sum_fields = [f["name"] for f in ((data.get("sumType") or {}).get("fields") or [])]
    dim_fields = [f["name"] for f in ((data.get("dimsType") or {}).get("fields") or [])]
    reasoning_fields = [
        n for n in sum_fields + dim_fields if "reason" in n.lower() or "think" in n.lower()
    ]

    out = cf_common.redact(
        {
            "captured_utc": now.isoformat(),
            "http_status": st,
            "query": QUERY,
            "variables": variables,
            "summary": {
                "tracecheck_row_count": len(rows),
                "distinct_sample_intervals": sample_intervals,
                "missing_request_ids_queried": MISSING_IDS,
                "missing_by_request_id_count": len(missing),
                "sum_field_count": len(sum_fields),
                "dimensions_field_count": len(dim_fields),
                "reasoning_or_thinking_fields_found": reasoning_fields,
            },
            "response": body,
        },
        secrets,
    )
    out_path = os.path.join(HERE, "graphql_missing_check.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(
        f"HTTP={st} rows={len(rows)} sampleIntervals={sample_intervals} "
        f"missingByRequestId={len(missing)} sumFields={len(sum_fields)} "
        f"dimFields={len(dim_fields)} reasoningFields={reasoning_fields} "
        f"errors={body.get('errors') if isinstance(body, dict) else None}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
