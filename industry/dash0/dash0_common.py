"""Shared helpers for Dash0 tracecheck tests.

Loads credentials from ~/.tracecheck-secrets/dash0.env in memory only.
NEVER prints, logs, or writes tokens or token prefixes to stdout/stderr/files.
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/dash0.env")

# Assigned exclusive local port range: 46250-46299
PORT_ANTHROPIC = 46251
PORT_OPENAI = 46252
PORT_GEMINI = 46253

DEFAULT_REGION = "us-east-1"
DEFAULT_DATASET = "default"

# Sensitive Dash0 resource attributes to strip before saving or returning
REDACTED_RESOURCE_KEYS = {"dash0.auth.token"}


def load_secrets() -> dict[str, str]:
    env: dict[str, str] = {}
    with open(SECRETS_PATH, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            k = k.removeprefix("export ").strip()
            v = v.strip().strip("\"'")
            env[k] = v
    if "DASH0_AUTH_TOKEN" not in env:
        raise RuntimeError("Missing DASH0_AUTH_TOKEN in dash0.env")
    env.setdefault("DASH0_REGION", DEFAULT_REGION)
    env.setdefault("DASH0_DATASET", DEFAULT_DATASET)
    return env


def endpoints(secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    region = s.get("DASH0_REGION", DEFAULT_REGION)
    return {
        "otlp_http_traces": f"https://ingress.{region}.aws.dash0.com/v1/traces",
        "otlp_http_metrics": f"https://ingress.{region}.aws.dash0.com/v1/metrics",
        "otlp_grpc_host": f"ingress.{region}.aws.dash0.com:4317",
        "api_base": f"https://api.{region}.aws.dash0.com",
        "dataset": s.get("DASH0_DATASET", DEFAULT_DATASET),
    }


def otlp_headers(secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    return {
        "Authorization": f"Bearer {s['DASH0_AUTH_TOKEN']}",
        "Dash0-Dataset": s.get("DASH0_DATASET", DEFAULT_DATASET),
    }


def api_headers(secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    return {
        "Authorization": f"Bearer {s['DASH0_AUTH_TOKEN']}",
        "Accept": "application/json",
    }


def decode_otlp_attr_value(val: dict):
    if not isinstance(val, dict):
        return val
    if "intValue" in val:
        try:
            return int(val["intValue"])
        except (ValueError, TypeError):
            return val["intValue"]
    if "doubleValue" in val:
        return float(val["doubleValue"])
    if "stringValue" in val:
        return val["stringValue"]
    if "boolValue" in val:
        return bool(val["boolValue"])
    if "arrayValue" in val:
        return [decode_otlp_attr_value(x) for x in val["arrayValue"].get("values", [])]
    if "kvlistValue" in val:
        return {
            kv["key"]: decode_otlp_attr_value(kv.get("value", {}))
            for kv in val["kvlistValue"].get("values", [])
        }
    return val


def post_otlp_json_traces(payload: dict, secrets: dict[str, str] | None = None,
                          timeout: int = 30) -> tuple[int, str, dict]:
    ep = endpoints(secrets)
    hdrs = otlp_headers(secrets)
    hdrs["Content-Type"] = "application/json"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(ep["otlp_http_traces"], data=data, headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace"), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace"), dict(e.headers)


def query_spans(filters: list[dict] | None = None, time_from: str = "now-30m", time_to: str = "now",
                limit: int = 100, secrets: dict[str, str] | None = None,
                timeout: int = 30) -> tuple[int, object]:
    ep = endpoints(secrets)
    hdrs = api_headers(secrets)
    hdrs["Content-Type"] = "application/json"
    body: dict = {
        "dataset": ep["dataset"],
        "timeRange": {"from": time_from, "to": time_to},
        "pagination": {"limit": limit},
    }
    if filters:
        body["filter"] = filters
    req = urllib.request.Request(
        f"{ep['api_base']}/api/spans",
        data=json.dumps(body).encode("utf-8"),
        headers=hdrs,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw


def parse_otlp_spans(data: dict) -> list[dict]:
    """Extract spans from Dash0 POST /api/spans response, stripping sensitive resource attrs."""
    spans = []
    for rs in data.get("resourceSpans", []):
        res_attrs = {}
        for a in rs.get("resource", {}).get("attributes", []):
            k = a["key"]
            if k in REDACTED_RESOURCE_KEYS:
                continue
            res_attrs[k] = decode_otlp_attr_value(a.get("value", {}))
        for ss in rs.get("scopeSpans", []):
            scope = ss.get("scope") or {}
            scope_name = scope.get("name")
            for sp in ss.get("spans", []):
                attrs = {
                    a["key"]: decode_otlp_attr_value(a.get("value", {}))
                    for a in sp.get("attributes", [])
                }
                spans.append({
                    "name": sp.get("name"),
                    "trace_id": sp.get("traceId"),
                    "span_id": sp.get("spanId"),
                    "parent_span_id": sp.get("parentSpanId"),
                    "scope": scope_name,
                    "service_name": res_attrs.get("service.name"),
                    "resource_attributes": res_attrs,
                    "attributes": attrs,
                    "dropped_attributes_count": sp.get("droppedAttributesCount", 0),
                    "events_count": len(sp.get("events", [])),
                    "dropped_events_count": sp.get("droppedEventsCount", 0),
                    "status": sp.get("status"),
                })
    return spans


def wait_for_service_spans(service_name: str, expected_min: int = 1, timeout: int = 45,
                           time_from: str = "now-30m",
                           secrets: dict[str, str] | None = None) -> tuple[int, list[dict]]:
    deadline = time.time() + timeout
    last_st = 0
    last_spans: list[dict] = []
    flt = [{"key": "service.name", "operator": "is", "value": service_name}]
    while time.time() < deadline:
        st, data = query_spans(filters=flt, time_from=time_from, time_to="now", limit=100, secrets=secrets)
        last_st = st
        if st == 200 and isinstance(data, dict):
            spans = parse_otlp_spans(data)
            last_spans = spans
            if len(spans) >= expected_min:
                return 200, spans
        time.sleep(2)
    return last_st, last_spans


def prom_query(expr: str, secrets: dict[str, str] | None = None,
               timeout: int = 30) -> tuple[int, object]:
    ep = endpoints(secrets)
    qs = urllib.parse.urlencode({"query": expr, "dataset": ep["dataset"]})
    url = f"{ep['api_base']}/api/prometheus/api/v1/query?{qs}"
    req = urllib.request.Request(url, headers=api_headers(secrets))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw
