"""Run the tracecheck scenario matrix against Arize AX and read back spans & costs.

Sends the PROTOCOL.md minimum scenarios (plus targeted controls for OpenLLMetry-only,
HTTP vs gRPC transport, Gemini cached, and Gemini 2.5 Flash reasoning pricing) to
Arize AX project `tracecheck`, then reads back via REST v2, GraphQL, and Arize SDK
Arrow Flight export.
"""

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import ax_common
import mock_anthropic
import mock_gemini
import mock_openai

VENV_PY = {
    "openinference": "/tmp/ind-arize-ax-openinference-venv/bin/python",
    "openllmetry": "/tmp/ind-arize-ax-openllmetry-venv/bin/python",
    "export": "/tmp/ind-arize-ax-export-venv/bin/python",
}

# (label, provider, stack, case_id, transport, model_override, anthropic_otel_off)
SCENARIOS = [
    # --- Anthropic: OpenInference (5 minimum) ---
    ("anth-oinf-cw", "anthropic", "openinference", "create/cache_write", "grpc", None, False),
    ("anth-oinf-cr", "anthropic", "openinference", "create/cache_read", "grpc", None, False),
    ("anth-oinf-stream", "anthropic", "openinference", "create_stream/cumulative", "grpc", None, False),
    ("anth-oinf-think", "anthropic", "openinference", "create/thinking", "grpc", None, False),
    ("anth-oinf-cw1h", "anthropic", "openinference", "create/cache_write_1h", "grpc", None, False),
    # --- Anthropic: OpenLLMetry default (5 minimum; exercises duplicate SDK-native span #1) ---
    ("anth-ollm-cw", "anthropic", "openllmetry", "create/cache_write", "grpc", None, False),
    ("anth-ollm-cr", "anthropic", "openllmetry", "create/cache_read", "grpc", None, False),
    ("anth-ollm-stream", "anthropic", "openllmetry", "create_stream/cumulative", "grpc", None, False),
    ("anth-ollm-think", "anthropic", "openllmetry", "create/thinking", "grpc", None, False),
    ("anth-ollm-cw1h", "anthropic", "openllmetry", "create/cache_write_1h", "grpc", None, False),
    # --- Anthropic: OpenLLMetry control with ANTHROPIC_OPEN_TELEMETRY=false ---
    ("anth-ollm-nootel-cw", "anthropic", "openllmetry", "create/cache_write", "grpc", None, True),
    ("anth-ollm-nootel-cr", "anthropic", "openllmetry", "create/cache_read", "grpc", None, True),
    # --- OpenAI: OpenInference (3 minimum + HTTP transport control) ---
    ("oai-oinf-cached", "openai", "openinference", "chat/cached", "grpc", None, False),
    ("oai-oinf-reas", "openai", "openinference", "chat/reasoning", "grpc", None, False),
    ("oai-oinf-nousg", "openai", "openinference", "chat_stream_no_usage/cached", "grpc", None, False),
    ("oai-oinf-cached-http", "openai", "openinference", "chat/cached", "http", None, False),
    # --- OpenAI: OpenLLMetry (3 minimum) ---
    ("oai-ollm-cached", "openai", "openllmetry", "chat/cached", "grpc", None, False),
    ("oai-ollm-reas", "openai", "openllmetry", "chat/reasoning", "grpc", None, False),
    ("oai-ollm-nousg", "openai", "openllmetry", "chat_stream_no_usage/cached", "grpc", None, False),
    # --- Gemini: OpenInference (1 minimum + cached + gemini-2.5-flash reasoning pricing probe) ---
    ("gem-oinf-think", "gemini", "openinference", "generate/thinking", "grpc", None, False),
    ("gem-oinf-cached", "gemini", "openinference", "generate/cached", "grpc", None, False),
    ("gem-oinf-flash-think", "gemini", "openinference", "generate/thinking", "grpc", "gemini-2.5-flash", False),
    # --- Gemini: OpenLLMetry (1 extra to check gen_ai.* mapping for Gemini) ---
    ("gem-ollm-think", "gemini", "openllmetry", "generate/thinking", "grpc", None, False),
]


def fetch_rest_spans(project_id: str, start_iso: str, end_iso: str) -> list[dict]:
    all_spans = []
    cursor = None
    for _ in range(20):
        body = {
            "project_id": project_id,
            "start_time": start_iso,
            "end_time": end_iso,
            "limit": 500,
        }
        if cursor:
            body["cursor"] = cursor
        st, data = ax_common.rest_request("POST", "/v2/spans", payload=body)
        if st != 200 or not isinstance(data, dict):
            raise RuntimeError(f"POST /v2/spans failed: {st} {str(data)[:300]}")
        batch = data.get("spans", [])
        all_spans.extend(batch)
        pag = data.get("pagination") or {}
        if not pag.get("has_more") or not pag.get("next_cursor"):
            break
        cursor = pag["next_cursor"]
    return all_spans


def fetch_graphql_spans_and_costs(project_id: str, start_iso: str, end_iso: str) -> dict:
    q = """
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
          spanRecordsPublic(
            first: 100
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
                attributes
              }
            }
          }
        }
      }
    }
    """
    st, res = ax_common.graphql_query(q, {"id": project_id, "start": start_iso, "end": end_iso})
    if st != 200 or not isinstance(res, dict):
        return {"status": st, "error": str(res)[:300]}
    node = (res.get("data") or {}).get("node") or {}
    spans = []
    for e in (node.get("spanRecordsPublic") or {}).get("edges") or []:
        sn = e["node"]
        attrs = {}
        try:
            attrs = json.loads(sn.get("attributes") or "{}")
        except Exception:
            pass
        spans.append({
            "name": sn.get("name"),
            "spanKind": sn.get("spanKind"),
            "statusCode": sn.get("statusCode"),
            "traceId": sn.get("traceId"),
            "spanId": sn.get("spanId"),
            "parentId": sn.get("parentId"),
            "traceTokenCounts": sn.get("traceTokenCounts"),
            "totalCost": sn.get("totalCost"),
            "cost_token_attrs": {
                k: v for k, v in attrs.items()
                if any(x in k for x in ("cost", "token", "model", "provider", "system", "gen_ai", "llm", "openinference", "anthropic"))
                and len(str(v)) < 500
            },
        })
    return {
        "status": st,
        "errors": res.get("errors"),
        "costByModel": node.get("costByModel"),
        "spans": spans,
    }


def fetch_flight_export(start_iso: str, end_iso: str) -> dict:
    code = f"""
import json, os, sys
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
        if any(x in c.lower() for x in ("trace_id", "span_id", "parent_id", "name", "span_kind", "cost", "token", "model", "provider", "gen_ai", "system", "anthropic"))
        and "input_messages" not in c and "output_messages" not in c and "input.value" not in c and "output.value" not in c
    ]
    rows = []
    for _, row in df[interesting_cols].iterrows():
        rec = {{}}
        for c in interesting_cols:
            v = row[c]
            if v is not None and str(v) != "nan" and str(v) != "None" and str(v) != "<NA>":
                rec[c] = v.item() if hasattr(v, "item") else v
        rows.append(rec)
    print(json.dumps({{"ok": True, "row_count": len(df), "all_columns": cols, "rows": rows}}, default=str))
except Exception as e:
    print(json.dumps({{"ok": False, "error": f"{{type(e).__name__}}: {{e}}"}}))
"""
    p = subprocess.run([VENV_PY["export"], "-c", code], capture_output=True, text=True)
    lines = [l for l in p.stdout.strip().splitlines() if l.strip().startswith("{")]
    if not lines:
        return {"ok": False, "rc": p.returncode, "stderr": p.stderr[-500:]}
    return json.loads(lines[-1])


def main():
    start_dt = datetime.now(timezone.utc) - timedelta(minutes=2)
    start_iso = start_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    srv_a = mock_anthropic.serve(ax_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(ax_common.PORT_OPENAI)
    srv_g = mock_gemini.serve(ax_common.PORT_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    base_urls = {
        "anthropic": f"http://127.0.0.1:{ax_common.PORT_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{ax_common.PORT_OPENAI}",
        "gemini": f"http://127.0.0.1:{ax_common.PORT_GEMINI}",
    }

    sent_runs = []
    total_sent_spans = 0
    for idx, (label, prov, stack, case_id, transport, model_override, anth_off) in enumerate(SCENARIOS, 1):
        cmd = [
            VENV_PY[stack],
            os.path.join(HERE, "run_one.py"),
            prov, stack, case_id, base_urls[prov],
            "--transport", transport,
        ]
        if model_override:
            cmd.extend(["--model", model_override])
        if anth_off:
            cmd.append("--anthropic-otel-off")
        p = subprocess.run(cmd, capture_output=True, text=True)
        stderr_tail = p.stderr.strip()[-500:] if p.stderr else ""
        if p.returncode != 0:
            print(f"[{idx}/{len(SCENARIOS)}] FAIL {label}: rc={p.returncode} {stderr_tail}", flush=True)
            sent_runs.append({"label": label, "rc": p.returncode, "stderr": stderr_tail})
            continue
        data = json.loads(p.stdout.strip().splitlines()[-1])
        data["label"] = label
        data["stderr_tail"] = stderr_tail
        sent_runs.append(data)
        total_sent_spans += len(data["sent_spans"])
        print(
            f"[{idx}/{len(SCENARIOS)}] SENT {label} ({transport}): spans={len(data['sent_spans'])} "
            f"flush_ok={data['flush_ok']} err={data['error']} stderr={stderr_tail[:120]}",
            flush=True,
        )

    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()

    with open(os.path.join(HERE, "raw_sent.json"), "w", encoding="utf-8") as f:
        json.dump({"start_iso": start_iso, "total_sent_spans": total_sent_spans, "runs": sent_runs}, f, indent=2)

    print(f"\nTotal sent spans: {total_sent_spans}. Waiting for Arize AX ingestion...", flush=True)

    # Poll until project exists and spans stabilize (up to 120s)
    project_id = None
    for attempt in range(24):
        time.sleep(5)
        if not project_id:
            project_id = ax_common.find_project_id(ax_common.PROJECT_NAME)
        if not project_id:
            print(f"  poll {attempt+1}: project '{ax_common.PROJECT_NAME}' not visible yet...", flush=True)
            continue
        end_iso = (datetime.now(timezone.utc) + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            rest_spans = fetch_rest_spans(project_id, start_iso, end_iso)
        except Exception as e:
            print(f"  poll {attempt+1}: REST error: {e}", flush=True)
            continue
        sent_span_ids = {s["span_id"] for r in sent_runs for s in r.get("sent_spans", [])}
        got_ids = {(s.get("context") or {}).get("span_id") for s in rest_spans}
        matched = len(sent_span_ids & got_ids)
        print(f"  poll {attempt+1}: REST spans={len(rest_spans)}, matched={matched}/{len(sent_span_ids)}", flush=True)
        if matched >= len(sent_span_ids) and attempt >= 2:
            # Give 10s extra for async cost computation / Flight indexing
            time.sleep(10)
            break

    end_iso = (datetime.now(timezone.utc) + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not project_id:
        raise RuntimeError(f"Project {ax_common.PROJECT_NAME!r} never appeared in /v2/projects")

    rest_spans = fetch_rest_spans(project_id, start_iso, end_iso)
    gql_data = fetch_graphql_spans_and_costs(project_id, start_iso, end_iso)
    flight_data = fetch_flight_export(start_iso, end_iso)

    # Query account usage (sanitized)
    q_usage = """
    query($start: DateTime!, $end: DateTime!) {
      account {
        usage(startDate: $start, endDate: $end) {
          usageDate
          ingestedSize
          ingestedRows
          mediaIngestedSize
        }
      }
    }
    """
    _, usage_res = ax_common.graphql_query(q_usage, {"start": start_iso, "end": end_iso})

    # Strip large prompt strings from REST spans when saving, keep all cost/token/meta attrs
    rest_slim = []
    for sp in rest_spans:
        attrs = sp.get("attributes") or {}
        kept = {}
        for k, v in attrs.items():
            if any(x in k for x in (
                "cost", "token", "model", "provider", "system", "gen_ai", "llm.", "openinference", "anthropic"
            )) and not any(skip in k for skip in ("input_messages", "output_messages", "input.value", "output.value", "invocation_parameters", "prompt.", "completion.")):
                kept[k] = v
            elif k in ("llm.invocation_parameters", "openinference.span.kind"):
                kept[k] = str(v)[:300]
        rest_slim.append({
            "name": sp.get("name"),
            "kind": sp.get("kind"),
            "status_code": sp.get("status_code"),
            "context": sp.get("context"),
            "parent_id": sp.get("parent_id"),
            "kept_attrs": kept,
            "all_attr_keys": sorted(attrs.keys()),
        })

    out = {
        "start_iso": start_iso,
        "end_iso": end_iso,
        "total_sent_spans": total_sent_spans,
        "sent_runs": sent_runs,
        "rest_span_count": len(rest_spans),
        "rest_spans": rest_slim,
        "graphql": gql_data,
        "flight_export": flight_data,
        "account_usage": (usage_res.get("data") or {}).get("account", {}).get("usage") if isinstance(usage_res, dict) else None,
    }
    out_path = os.path.join(HERE, "raw_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, default=str)
    print(f"\nSaved {out_path}")
    print(f"REST spans: {len(rest_spans)}, GQL spans: {len(gql_data.get('spans', []))}, "
          f"Flight ok={flight_data.get('ok')} rows={flight_data.get('row_count')}")
    print("GQL costByModel:", json.dumps(gql_data.get("costByModel"), indent=2))


if __name__ == "__main__":
    main()
