"""Verify all three readback paths on Arize AX Free plan:
  1. REST API v2 (POST /v2/spans)
  2. GraphQL API (https://app.arize.com/graphql: costByModel, spanRecordsPublic, account.usage)
  3. Arize Python SDK v8 Arrow Flight (ArizeClient.spans.export_to_df)

Read-only: sends 0 spans and modifies no account settings.
"""

import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import ax_common

EXPORT_PY = "/tmp/ind-arize-ax-export-venv/bin/python"


def query_graphql(project_id: str, start_iso: str, end_iso: str) -> dict:
    # Keep complexity under Arize's 1000 limit by splitting costByModel and spanRecordsPublic
    q_cost = """
    query($id: ID!, $start: DateTime!, $end: DateTime!) {
      node(id: $id) {
        ... on Model {
          name
          costByModel(startDate: $start, endDate: $end) {
            llmModelName
            cost
            llmCost
            llmCallCount
            promptTokens
            completionTokens
          }
        }
      }
    }
    """
    st1, r1 = ax_common.graphql_query(q_cost, {"id": project_id, "start": start_iso, "end": end_iso})

    q_spans = """
    query($id: ID!, $start: DateTime!, $end: DateTime!) {
      node(id: $id) {
        ... on Model {
          spanRecordsPublic(
            first: 30
            dataset: {
              startTime: $start
              endTime: $end
              environmentName: tracing
              externalModelVersionIds: []
              externalBatchIds: []
            }
          ) {
            edges {
              node {
                name
                spanKind
                statusCode
                traceId
                spanId
                parentId
                traceTokenCounts {
                  aggregatePromptTokenCount
                  aggregateCompletionTokenCount
                  aggregateTotalTokenCount
                }
                totalCost {
                  aggregateTotalCost
                  aggregatePromptCost
                  aggregateCompletionCost
                }
              }
            }
          }
        }
      }
    }
    """
    st2, r2 = ax_common.graphql_query(q_spans, {"id": project_id, "start": start_iso, "end": end_iso})

    q_usage = """
    query($start: DateTime!, $end: DateTime!) {
      account {
        tierLimits {
          gateType
          currentValue
          limitValue
          queryableLimitValue
          belowLimit
        }
        usage(startDate: $start, endDate: $end) {
          usageDate
          ingestedSize
          ingestedRows
          mediaIngestedSize
          deletedSize
          deletedRows
        }
      }
    }
    """
    st3, r3 = ax_common.graphql_query(q_usage, {"start": start_iso, "end": end_iso})

    return {
        "cost_status": st1,
        "cost_data": r1,
        "spans_status": st2,
        "spans_count": len((((r2.get("data") or {}).get("node") or {}).get("spanRecordsPublic") or {}).get("edges") or []) if isinstance(r2, dict) else 0,
        "spans_sample": [e["node"] for e in ((((r2.get("data") or {}).get("node") or {}).get("spanRecordsPublic") or {}).get("edges") or [])[:5]] if isinstance(r2, dict) else r2,
        "spans_errors": r2.get("errors") if isinstance(r2, dict) else None,
        "usage_status": st3,
        "usage_data": r3,
    }


def query_flight(start_iso: str, end_iso: str) -> dict:
    code = f"""
import json, os
from datetime import datetime
from arize import ArizeClient

env = {{}}
with open(os.path.expanduser("~/.tracecheck-secrets/arize-ax.env")) as f:
    for line in f:
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s: continue
        k, v = s.split("=", 1)
        env[k.removeprefix("export ").strip()] = v.strip().strip('"\\'')

client = ArizeClient(api_key=env["ARIZE_API_KEY"])
try:
    df = client.spans.export_to_df(
        space_id=env["ARIZE_SPACE_ID"],
        project_name={ax_common.PROJECT_NAME!r},
        start_time=datetime.fromisoformat({start_iso!r}),
        end_time=datetime.fromisoformat({end_iso!r}),
    )
    cols = sorted(list(df.columns))
    interesting_cols = [
        c for c in cols
        if any(x in c.lower() for x in ("trace_id", "span_id", "parent_id", "name", "span_kind", "cost", "token", "model", "provider", "gen_ai", "system", "anthropic", "estimat"))
        and not any(s in c.lower() for s in ("input_messages", "output_messages", "input.value", "output.value", "prompt_template"))
    ]
    rows = []
    for _, row in df[interesting_cols].iterrows():
        rec = {{}}
        for c in interesting_cols:
            v = row[c]
            if hasattr(v, "tolist"):
                v = v.tolist()
            if v is None:
                continue
            if isinstance(v, float) and v != v:
                continue
            if str(v) in ("nan", "None", "<NA>"):
                continue
            rec[c] = v
        rows.append(rec)
    print(json.dumps({{"ok": True, "row_count": len(df), "all_columns": cols, "rows": rows}}, default=str))
except Exception as e:
    print(json.dumps({{"ok": False, "error": f"{{type(e).__name__}}: {{e}}"}}))
"""
    p = subprocess.run([EXPORT_PY, "-c", code], capture_output=True, text=True)
    lines = [l for l in p.stdout.strip().splitlines() if l.strip().startswith("{")]
    if not lines:
        return {"ok": False, "rc": p.returncode, "stderr": p.stderr[-500:]}
    return json.loads(lines[-1])


def main():
    raw = json.load(open(os.path.join(HERE, "raw_results.json")))
    start_iso = raw["start_iso"]
    end_iso = raw["end_iso"]

    project_id = ax_common.find_project_id(ax_common.PROJECT_NAME)
    if not project_id:
        raise RuntimeError("Project not found")

    gql = query_graphql(project_id, start_iso, end_iso)
    flight = query_flight(start_iso, end_iso)

    # Inspect all_attr_keys on oai-oinf-nousg, oai-ollm-nousg, and anth-ollm-cw1h
    rest_by_sid = {s["context"]["span_id"]: s for s in raw["rest_spans"]}
    key_checks = {}
    for r in raw["sent_runs"]:
        if r["label"] in ("oai-oinf-nousg", "oai-ollm-nousg", "anth-ollm-cw1h", "anth-oinf-cw1h"):
            key_checks[r["label"]] = []
            for ss in r["sent_spans"]:
                rs = rest_by_sid.get(ss["span_id"])
                key_checks[r["label"]].append({
                    "name": ss["name"],
                    "scope": ss["scope"],
                    "sent_keys": ss["all_attr_keys"],
                    "stored_keys": rs["all_attr_keys"] if rs else None,
                })

    out = {
        "graphql": gql,
        "flight": flight,
        "key_checks": key_checks,
    }
    out_path = os.path.join(HERE, "readback_verify.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, default=str)

    print("GQL cost_status:", gql["cost_status"], "spans_status:", gql["spans_status"], "spans_count:", gql["spans_count"])
    print("GQL cost_data:", json.dumps(gql["cost_data"], indent=2))
    print("GQL spans_sample[0]:", json.dumps(gql["spans_sample"][:2], indent=2))
    print("GQL usage:", json.dumps(gql["usage_data"], indent=2))
    print("Flight ok:", flight.get("ok"), "row_count:", flight.get("row_count"), "error:", flight.get("error"))
    if flight.get("ok"):
        print("Flight cost/token columns:", [c for c in flight["all_columns"] if any(x in c.lower() for x in ("cost", "token", "gen_ai", "anthropic", "estimat"))])
    print("\nKey checks:")
    for lbl, items in key_checks.items():
        for it in items:
            added = sorted(set(it["stored_keys"] or []) - set(it["sent_keys"] or []))
            dropped = sorted(set(it["sent_keys"] or []) - set(it["stored_keys"] or []))
            print(f"  {lbl} ({it['scope']}): added={added} dropped={dropped}")


if __name__ == "__main__":
    main()
