"""Read-only probes for REVIEW.md (reviewer agent). Sends 0 spans.

(a) input.value integrity of this review run's OpenInference spans (REST)
(b) GraphQL auth with Authorization: Bearer vs x-api-key
(c) GraphQL complexity ceiling on costByModel + spanRecordsPublic(first:100)
(d) account.tierLimits
(e) independent default Cost Config dump: counts, tokenName keys, prices for tested models
(f) Arrow Flight export of this review run's window: row count, columns, estimation-like columns
Writes review_extra.json. Never writes keys, space/org/project IDs or emails.
"""

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ax_common

LONG_SYSTEM = "You are a helpful assistant. " * 300


def main():
    rb = json.load(open(os.path.join(HERE, "review_readback.json")))
    start_iso, end_iso = rb["start_iso"], rb["end_iso"]
    mine = {s["span_id"]: s["label"] for s in rb["spans"] if s["label"]}
    pid = ax_common.find_project_id()
    out = {"run_id": rb["run_id"]}

    st, data = ax_common.rest_request("POST", "/v2/spans", payload={"project_id": pid, "start_time": start_iso, "end_time": end_iso, "limit": 500})
    iv = {}
    for s in data.get("spans", []):
        sid = (s.get("context") or {}).get("span_id")
        v = (s.get("attributes") or {}).get("input.value")
        if sid in mine and isinstance(v, str):
            try:
                j = json.loads(v)
                valid = True
            except Exception:
                j, valid = None, False
            iv[mine[sid]] = {"len": len(v), "valid_json": valid, "has_full_system_prompt": LONG_SYSTEM.strip() in v,
                             "system_repeats": v.count("You are a helpful assistant.")}
    out["a_input_value"] = iv

    s = ax_common.load_secrets()
    req = urllib.request.Request(ax_common.GRAPHQL_URL, data=json.dumps({"query": "{ account { tierLimits { gateType } } }"}).encode(),
                                 headers={"Authorization": f"Bearer {s['ARIZE_API_KEY']}", "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            out["b_bearer_status"] = r.status
            out["b_bearer_body_head"] = r.read().decode()[:200]
    except urllib.error.HTTPError as e:
        out["b_bearer_status"] = e.code
        out["b_bearer_body_head"] = e.read().decode(errors="replace")[:200]
    st_x, _ = ax_common.graphql_query("{ account { tierLimits { gateType } } }")
    out["b_x_api_key_status"] = st_x

    q_big = """query($id: ID!, $start: DateTime!, $end: DateTime!) { node(id: $id) { ... on Model {
      costByModel(startDate: $start, endDate: $end) { llmModelName cost llmCost llmCallCount promptTokens completionTokens }
      spanRecordsPublic(first: 100, dataset: {startTime: $start, endTime: $end, environmentName: tracing, externalModelVersionIds: [], externalBatchIds: []}) {
        edges { node { name spanKind statusCode traceId spanId parentId
          traceTokenCounts { aggregatePromptTokenCount aggregateCompletionTokenCount aggregateTotalTokenCount }
          totalCost { aggregateTotalCost aggregatePromptCost aggregateCompletionCost } attributes } } } } } }"""
    st_c, r_c = ax_common.graphql_query(q_big, {"id": pid, "start": start_iso, "end": end_iso})
    out["c_complex_status"] = st_c
    out["c_complex_errors"] = [e.get("message") for e in (r_c.get("errors") or [])] if isinstance(r_c, dict) else str(r_c)[:300]

    _, r_t = ax_common.graphql_query("{ account { tierLimits { gateType currentValue limitValue queryableLimitValue belowLimit } } }")
    out["d_tierLimits"] = ((r_t.get("data") or {}).get("account") or {}).get("tierLimits")

    q_def = """query($after: String) { account { costConfigs(first: 200, after: $after, isDefault: true) {
      pageInfo { hasNextPage endCursor } edges { node { modelName llmProvider tokenConfigs { tokenName tokenCostDollars pricingStartsAtTokenCount } } } } } }"""
    allc, after = [], None
    for _ in range(30):
        _, r = ax_common.graphql_query(q_def, {"after": after})
        cc = r["data"]["account"]["costConfigs"]
        allc += [e["node"] for e in cc["edges"]]
        if not cc["pageInfo"]["hasNextPage"]:
            break
        after = cc["pageInfo"]["endCursor"]
    _, r_cu = ax_common.graphql_query("{ account { costConfigs(first: 50, isDefault: false) { edges { node { modelName } } } } }")
    tok = Counter(tc["tokenName"] for c in allc for tc in c["tokenConfigs"])
    prov = Counter(c["llmProvider"] for c in allc)
    sel = {}
    for m in ("claude-sonnet-4-5", "gpt-5", "gemini-2.5-pro", "gemini-2.5-flash", "sonar-deep-research"):
        sel[m] = [{"provider": c["llmProvider"], "tokens": sorted(((tc["tokenName"], tc["pricingStartsAtTokenCount"], round(float(tc["tokenCostDollars"]) * 1e6, 6)) for tc in c["tokenConfigs"]))}
                  for c in allc if c["modelName"] == m]
    out["e_cost_configs"] = {
        "default_count": len(allc),
        "custom_count": len(((((r_cu or {}).get("data") or {}).get("account") or {}).get("costConfigs") or {}).get("edges") or []),
        "providers_top": prov.most_common(12),
        "token_names": dict(tok),
        "ttl_like_token_names": [k for k in tok if any(x in k.lower() for x in ("1h", "5m", "ttl", "ephemeral", "hour"))],
        "selected_per_1M": sel,
    }

    code = f"""
import json, os
from datetime import datetime
from arize import ArizeClient
env = {{}}
for line in open(os.path.expanduser("~/.tracecheck-secrets/arize-ax.env")):
    s = line.strip()
    if not s or s.startswith("#") or "=" not in s: continue
    k, v = s.split("=", 1)
    env[k.removeprefix("export ").strip()] = v.strip().strip('"\\'')
try:
    df = ArizeClient(api_key=env["ARIZE_API_KEY"]).spans.export_to_df(space_id=env["ARIZE_SPACE_ID"], project_name={ax_common.PROJECT_NAME!r},
        start_time=datetime.fromisoformat({start_iso!r}), end_time=datetime.fromisoformat({end_iso!r}))
    cols = sorted(df.columns)
    sid = [c for c in cols if c.endswith("span_id")][0]
    rows = {{}}
    for _, row in df.iterrows():
        rows[row[sid]] = {{c: (row[c].item() if hasattr(row[c], "item") else row[c]) for c in cols if ("token_count" in c or "llm.cost.total" in c) and str(row[c]) not in ("nan", "None", "<NA>")}}
    print(json.dumps({{"ok": True, "row_count": len(df), "n_columns": len(cols), "columns": cols, "rows": rows}}, default=str))
except Exception as e:
    print(json.dumps({{"ok": False, "error": f"{{type(e).__name__}}: {{e}}"}}))
"""
    p = subprocess.run(["/tmp/ind-arize-ax-export-venv/bin/python", "-c", code], capture_output=True, text=True)
    lines = [l for l in p.stdout.splitlines() if l.startswith("{")]
    fl = json.loads(lines[-1]) if lines else {"ok": False, "stderr": p.stderr[-400:]}
    if fl.get("ok"):
        fl["estimation_like_columns"] = [c for c in fl["columns"] if any(x in c.lower() for x in ("estimat", "approx", "infer", "derived", "computed", "source"))]
        fl["rows"] = {mine.get(k, k): v for k, v in fl["rows"].items()}
    out["f_flight"] = fl

    with open(os.path.join(HERE, "review_extra.json"), "w") as f:
        json.dump(out, f, indent=2, default=str)
    print(json.dumps({k: v for k, v in out.items() if k not in ("f_flight",)}, indent=1, default=str)[:6000])
    print("flight ok", fl.get("ok"), fl.get("row_count"), fl.get("n_columns"), fl.get("estimation_like_columns"), fl.get("error"))
    print(json.dumps(fl.get("rows"), indent=1, default=str)[:4000])


if __name__ == "__main__":
    main()
