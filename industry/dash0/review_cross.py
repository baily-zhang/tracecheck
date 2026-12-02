"""Reviewer's independent cross-validation run against Dash0 (small traffic).

Live scenarios (local mocks -> instrumented SDK -> Dash0 OTLP/HTTP) + a few synthetic
OTLP/JSON probes + 1 OTLP/gRPC probe. Readback via POST /api/spans and PromQL.
Output: review_raw.json (no secrets, no resource attributes except service.name).
"""

import base64
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, REPO)
import mock_anthropic  # noqa: E402
import mock_gemini  # noqa: E402
import mock_openai  # noqa: E402

SECRETS = os.path.expanduser("~/.tracecheck-secrets/dash0.env")
PY = {"openllmetry": "/tmp/ind-dash0-openllmetry-venv/bin/python",
      "openinference": "/tmp/ind-dash0-openinference-venv/bin/python"}
PORTS = {"anthropic": 46260, "openai": 46261, "gemini": 46262}
RUN = "rv" + time.strftime("%H%M%S")
PFX = f"tc-d0rv-{RUN}"

LIVE = [
    ("anthropic", "openllmetry", "create/cache_write_1h", "anth-ollm-cw1h"),
    ("anthropic", "openinference", "create/cache_read", "anth-oinf-cr"),
    ("openai", "openinference", "chat/cached", "oai-oinf-cached"),
    ("openai", "openllmetry", "chat/cached", "oai-ollm-cached"),
    ("gemini", "openllmetry", "generate/thinking", "gem-ollm-think"),
]
M = "claude-sonnet-4-5"
ANTH = [("gen_ai.operation.name", "chat"), ("gen_ai.provider.name", "anthropic")]
OAI = [("gen_ai.operation.name", "chat"), ("gen_ai.provider.name", "openai"), ("gen_ai.request.model", "gpt-5")]
PROBES = {
    "p-cw-spec": ANTH + [("gen_ai.request.model", M), ("gen_ai.usage.input_tokens", 1_000_000),
                         ("gen_ai.usage.cache_write.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0)],
    "p-cw-ollm": ANTH + [("gen_ai.request.model", M), ("gen_ai.usage.input_tokens", 1_000_000),
                         ("gen_ai.usage.cache_creation.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0)],
    "p-cw-1h": ANTH + [("gen_ai.request.model", M), ("gen_ai.usage.input_tokens", 1_000_000),
                       ("gen_ai.usage.cache_creation.input_tokens", 1_000_000),
                       ("anthropic.usage.cache_creation.ephemeral_1h_input_tokens", 1_000_000),
                       ("anthropic.usage.cache_creation.ephemeral_5m_input_tokens", 0),
                       ("gen_ai.usage.output_tokens", 0)],
    "p-model-prec": ANTH + [("gen_ai.request.model", "claude-haiku-4-5"), ("gen_ai.response.model", M),
                            ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0)],
    "p-preset-cost": OAI + [("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0),
                            ("gen_ai.usage.cost", 99.99), ("dash0.gen_ai.usage.cost", 88.88)],
    "p-openlit-excl-cr": ANTH + [("gen_ai.request.model", M), ("gen_ai.usage.input_tokens", 41),
                                 ("gen_ai.usage.cache_read.input_tokens", 1900),
                                 ("gen_ai.usage.cache_creation.input_tokens", 13), ("gen_ai.usage.output_tokens", 123)],
    "p-gem-reas-excl": [("gen_ai.operation.name", "generate_content"), ("gen_ai.provider.name", "gcp.gen_ai"),
                        ("gen_ai.request.model", "gemini-2.5-pro"), ("gen_ai.usage.input_tokens", 120),
                        ("gen_ai.usage.output_tokens", 260), ("gen_ai.usage.reasoning.output_tokens", 640)],
    "p-attrcap-145": [(f"custom.pad.{i:03d}", f"v{i}") for i in range(140)] + OAI[:2] + [
        ("gen_ai.request.model", "gpt-5"), ("gen_ai.usage.input_tokens", 1000), ("gen_ai.usage.output_tokens", 100)],
    "p-trunc": [("s_128k_plus1", "a" * 131073), ("s_emoji", "a" + "\U0001F600" * 35000)],
}


def secrets():
    out = {}
    for line in open(SECRETS, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.removeprefix("export ").strip()] = v.strip().strip("\"'")
    return out


S = secrets()
REGION = S.get("DASH0_REGION", "us-east-1")
API = f"https://api.{REGION}.aws.dash0.com"
INGEST = f"https://ingress.{REGION}.aws.dash0.com/v1/traces"


def http(url, body=None, method="GET", extra=None):
    h = {"Authorization": f"Bearer {S['DASH0_AUTH_TOKEN']}", "Accept": "application/json", **(extra or {})}
    data = json.dumps(body).encode() if body is not None else None
    if data:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def val(v):
    for k in ("stringValue", "boolValue", "doubleValue"):
        if k in v:
            return v[k]
    if "intValue" in v:
        return int(v["intValue"])
    return v


def av(k, v):
    if isinstance(v, int):
        return {"key": k, "value": {"intValue": str(v)}}
    if isinstance(v, float):
        return {"key": k, "value": {"doubleValue": v}}
    return {"key": k, "value": {"stringValue": v}}


def send_probe(svc, attrs):
    now = time.time_ns()
    payload = {"resourceSpans": [{"resource": {"attributes": [av("service.name", svc)]},
               "scopeSpans": [{"scope": {"name": "tracecheck.review"}, "spans": [{
                   "traceId": uuid.uuid4().hex, "spanId": uuid.uuid4().hex[:16], "name": "review-probe",
                   "kind": 3, "startTimeUnixNano": str(now - 100_000_000), "endTimeUnixNano": str(now),
                   "attributes": [av(k, v) for k, v in attrs]}]}]}]}
    return http(INGEST, payload, "POST", {"Dash0-Dataset": "default"})[0]


def b64_to_hex(s):
    try:
        return base64.b64decode(s).hex()
    except Exception:
        return s


def read_spans(svc, want, timeout=90):
    deadline = time.time() + timeout
    spans = []
    while time.time() < deadline:
        st, raw = http(f"{API}/api/spans", {
            "dataset": "default", "timeRange": {"from": "now-30m", "to": "now"},
            "pagination": {"limit": 50},
            "filter": [{"key": "service.name", "operator": "is", "value": svc}]}, "POST")
        if st == 200:
            spans = []
            for rs in json.loads(raw).get("resourceSpans", []):
                for ss in rs.get("scopeSpans", []):
                    for sp in ss.get("spans", []):
                        spans.append({
                            "span_id": b64_to_hex(sp.get("spanId", "")),
                            "trace_id": b64_to_hex(sp.get("traceId", "")),
                            "scope": (ss.get("scope") or {}).get("name"),
                            "dropped": sp.get("droppedAttributesCount", 0),
                            "attrs": {a["key"]: val(a.get("value", {})) for a in sp.get("attributes", [])},
                        })
            if len(spans) >= want:
                return spans
        time.sleep(3)
    return spans


def summarize(attrs):
    out = {}
    for k, v in attrs.items():
        if "auth" in k.lower():
            continue
        if isinstance(v, str) and len(v) > 300:
            b = v.encode()
            out[k] = {"utf8_bytes": len(b), "marker": v.endswith("(dash0_truncated)"),
                      "has_fffd": "\ufffd" in v}
        elif any(t in k for t in ("token", "cost", "usage", "cache", "reasoning", "model", "provider",
                                  "operation", "span.kind", "dash0.")):
            out[k] = v
    return out


GRPC_CODE = r"""
import json, os, sys
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
e = {}
for l in open(os.path.expanduser("~/.tracecheck-secrets/dash0.env")):
    l = l.strip()
    if l and not l.startswith("#") and "=" in l:
        k, v = l.split("=", 1); e[k.removeprefix("export ").strip()] = v.strip().strip("\"'")
tp = TracerProvider(resource=Resource.create({"service.name": sys.argv[1]}))
tp.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(
    endpoint=f"ingress.{e.get('DASH0_REGION','us-east-1')}.aws.dash0.com:4317", insecure=False, timeout=20,
    headers=(("authorization", "Bearer " + e["DASH0_AUTH_TOKEN"]), ("dash0-dataset", "default")))))
with tp.get_tracer("tracecheck.review.grpc").start_as_current_span("chat gpt-5") as sp:
    for k, v in [("gen_ai.operation.name","chat"),("gen_ai.provider.name","openai"),("gen_ai.request.model","gpt-5"),
                 ("gen_ai.usage.input_tokens",2006),("gen_ai.usage.output_tokens",300),
                 ("gen_ai.usage.cache_read.input_tokens",1920)]:
        sp.set_attribute(k, v)
print(json.dumps({"flush_ok": tp.force_flush(20000)})); tp.shutdown()
"""


def main():
    servers = [mock_anthropic.serve(PORTS["anthropic"]), mock_openai.serve(PORTS["openai"]),
               mock_gemini.serve(PORTS["gemini"])]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()

    out = {"run": RUN, "prefix": PFX, "live": [], "probes": [], "grpc": None, "prom": {}}
    for prov, stack, case, slug in LIVE:
        svc = f"{PFX}-{slug}"
        p = subprocess.run([PY[stack], os.path.join(HERE, "review_run_one.py"), prov, stack, case,
                            f"http://127.0.0.1:{PORTS[prov]}", svc], capture_output=True, text=True)
        if p.returncode:
            print("FAIL", slug, p.stderr[-500:], flush=True)
            out["live"].append({"slug": slug, "svc": svc, "rc": p.returncode, "stderr": p.stderr[-500:]})
            continue
        sent = json.loads(p.stdout.strip().splitlines()[-1])
        print("SENT", slug, len(sent["spans"]), sent["error"], flush=True)
        out["live"].append({"slug": slug, "svc": svc, "stack": stack, "case": case, "sent": sent})
    for s in servers:
        s.shutdown()

    for slug, attrs in PROBES.items():
        svc = f"{PFX}-{slug}"
        st = send_probe(svc, attrs)
        print("PROBE", slug, st, len(attrs), flush=True)
        out["probes"].append({"slug": slug, "svc": svc, "http": st, "sent_n": len(attrs),
                              "sent_keys": [k for k, _ in attrs]})
    gsvc = f"{PFX}-grpc"
    g = subprocess.run([PY["openllmetry"], "-c", GRPC_CODE, gsvc], capture_output=True, text=True)
    out["grpc"] = {"svc": gsvc, "rc": g.returncode, "stdout": g.stdout.strip()[-200:], "stderr": g.stderr[-300:]}
    print("GRPC", g.returncode, g.stdout.strip()[-100:], flush=True)

    time.sleep(20)
    for r in out["live"]:
        if "sent" not in r:
            continue
        stored = read_spans(r["svc"], len(r["sent"]["spans"]))
        by = {s["span_id"]: s for s in r["sent"]["spans"]}
        r["stored"] = []
        for sp in stored:
            snt = by.get(sp["span_id"])
            sk = set(snt["keys"]) if snt else None
            r["stored"].append({
                "scope": sp["scope"], "span_id": sp["span_id"], "trace_id": sp["trace_id"],
                "matched_sent": snt is not None, "stored_n": len(sp["attrs"]),
                "sent_n": len(sk) if sk is not None else None, "dropped": sp["dropped"],
                "missing": sorted(sk - set(sp["attrs"])) if sk is not None else None,
                "added": sorted(set(sp["attrs"]) - sk) if sk is not None else None,
                "attrs": summarize(sp["attrs"]),
            })
        print("READ", r["slug"], [(s["scope"], s["attrs"].get("dash0.gen_ai.usage.cost"), s["missing"])
                                  for s in r["stored"]], flush=True)
    for r in out["probes"]:
        stored = read_spans(r["svc"], 1)
        r["stored"] = [{"stored_n": len(sp["attrs"]), "dropped": sp["dropped"],
                        "missing": sorted(set(r["sent_keys"]) - set(sp["attrs"])),
                        "attrs": summarize(sp["attrs"])} for sp in stored]
        del r["sent_keys"]
        print("READ", r["slug"], [(s["attrs"].get("dash0.gen_ai.usage.cost"), s["stored_n"], s["dropped"])
                                  for s in r["stored"]], flush=True)
    gs = read_spans(gsvc, 1)
    out["grpc"]["stored"] = [{"scope": sp["scope"], "attrs": summarize(sp["attrs"])} for sp in gs]
    print("READ grpc", [s["attrs"].get("dash0.gen_ai.usage.cost") for s in out["grpc"]["stored"]], flush=True)

    time.sleep(30)
    for m in ["dash0_spans_total", "dash0_gen_ai_chats_total", "dash0_gen_ai_tokens_input_total",
              "dash0_gen_ai_tokens_output_total", "dash0_gen_ai_cache_tokens_input_total",
              "dash0_gen_ai_usage_cost_total"]:
        expr = f'sum by (service_name) (increase({m}{{service_name=~"{PFX}-.*"}}[30m]))'
        st, raw = http(f"{API}/api/prometheus/api/v1/query?" + urllib.parse.urlencode(
            {"query": expr, "dataset": "default"}))
        res = {}
        if st == 200:
            for it in json.loads(raw).get("data", {}).get("result", []):
                res[it["metric"].get("service_name", "?").removeprefix(PFX + "-")] = float(it["value"][1])
        out["prom"][m] = {"status": st, "expr": expr.replace(PFX, "<PFX>"), "by_slug": res}
        print("PROM", m, st, res, flush=True)

    text = json.dumps(out, indent=2, default=str)
    text = text.replace(S["DASH0_AUTH_TOKEN"], "<REDACTED>")
    open(os.path.join(HERE, "review_raw.json"), "w", encoding="utf-8").write(text)
    print("saved review_raw.json", flush=True)


if __name__ == "__main__":
    main()
