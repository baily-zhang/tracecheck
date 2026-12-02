"""Tiny 4-span follow-up probe to close remaining edge questions:
1. Client-supplied gen_ai.usage.cost alone (without dash0.gen_ai.usage.cost)
2. gen_ai.response.model alone (without gen_ai.request.model)
3. claude-opus-5-5 and claude-sonnet-5-5 cache_read unit prices (vs PROTOCOL list prices)
4. Verify PromQL dash0_gen_ai_usage_cost_total includes spans without gen_ai.operation.name
"""

import json
import os
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import dash0_common

RUN_ID = time.strftime("%m%d%H%M%S")


def make_attr(k: str, v):
    if isinstance(v, bool):
        return {"key": k, "value": {"boolValue": v}}
    if isinstance(v, int):
        return {"key": k, "value": {"intValue": str(v)}}
    if isinstance(v, float):
        return {"key": k, "value": {"doubleValue": v}}
    return {"key": k, "value": {"stringValue": str(v)}}


def send_span(svc: str, name: str, attrs: list[tuple[str, object]]):
    tid = uuid.uuid4().hex
    sid = uuid.uuid4().hex[:16]
    now_ns = time.time_ns()
    payload = {
        "resourceSpans": [{
            "resource": {"attributes": [
                make_attr("service.name", svc),
                make_attr("deployment.environment.name", "tracecheck"),
            ]},
            "scopeSpans": [{
                "scope": {"name": "tracecheck.followup", "version": "0.1"},
                "spans": [{
                    "traceId": tid,
                    "spanId": sid,
                    "name": name,
                    "kind": 3,
                    "startTimeUnixNano": str(now_ns - 200_000_000),
                    "endTimeUnixNano": str(now_ns),
                    "attributes": [make_attr(k, v) for k, v in attrs],
                    "status": {"code": 1},
                }]
            }]
        }]
    }
    st, body, _ = dash0_common.post_otlp_json_traces(payload)
    return {"service_name": svc, "http_status": st, "http_body": body[:200]}


def main():
    probes = [
        ("client-genai-cost-only", [
            ("gen_ai.operation.name", "chat"), ("gen_ai.provider.name", "openai"), ("gen_ai.request.model", "gpt-5"),
            ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0),
            ("gen_ai.usage.cost", 99.99),
        ]),
        ("resp-model-only", [
            ("gen_ai.operation.name", "chat"), ("gen_ai.provider.name", "anthropic"),
            ("gen_ai.response.model", "claude-sonnet-4-5"),
            ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0),
        ]),
        ("px-opus55-cr", [
            ("gen_ai.operation.name", "chat"), ("gen_ai.provider.name", "anthropic"),
            ("gen_ai.request.model", "claude-opus-5-5"),
            ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.cache_read.input_tokens", 1_000_000),
            ("gen_ai.usage.output_tokens", 0),
        ]),
        ("px-sonnet55-cr", [
            ("gen_ai.operation.name", "chat"), ("gen_ai.provider.name", "anthropic"),
            ("gen_ai.request.model", "claude-sonnet-5-5"),
            ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.cache_read.input_tokens", 1_000_000),
            ("gen_ai.usage.output_tokens", 0),
        ]),
    ]

    sent = []
    for slug, attrs in probes:
        svc = f"tc-d0f-{RUN_ID}-{slug}"
        r = send_span(svc, slug, attrs)
        r["slug"] = slug
        sent.append(r)
        print(f"SENT {slug}: http={r['http_status']}", flush=True)

    print("Waiting 20s for Dash0 ingestion...", flush=True)
    time.sleep(20)

    out = []
    for item in sent:
        st, spans = dash0_common.wait_for_service_spans(item["service_name"], expected_min=1, timeout=20)
        sp = spans[0] if spans else {}
        cost = sp.get("attributes", {}).get("dash0.gen_ai.usage.cost") if sp else None
        out.append({**item, "readback_status": st, "dash0_cost": cost, "genai_attrs": {
            k: v for k, v in sp.get("attributes", {}).items() if k.startswith(("gen_ai.", "dash0.gen_ai."))
        }})
        print(f"READ {item['slug']}: cost={cost}", flush=True)

    # Also check PromQL for prec-no-op-name from previous probe run
    pst, pres = dash0_common.prom_query(
        'sum by (service_name) (increase(dash0_gen_ai_usage_cost_total{service_name=~".*prec-.*|.*openlit-excl-.*"}[30m]))'
    )
    print("PROM prec/openlit:", pst, json.dumps(pres)[:600], flush=True)

    out_path = os.path.join(HERE, "raw_probes_followup.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"run_id": RUN_ID, "probes": out, "prom_check": pres}, f, indent=2)
    print(f"Saved {out_path}", flush=True)


if __name__ == "__main__":
    main()
