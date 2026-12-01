"""Shared helpers for Grafana Cloud tracecheck tests.

Loads credentials from ~/.tracecheck-secrets/grafana.env in memory only.
NEVER prints, logs, or writes tokens to stdout/stderr/files.
"""

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

INSTANCE_ID = "1519715"
OTLP_BASE = "https://otlp-gateway-prod-ca-east-0.grafana.net/otlp"
OTLP_TRACES_URL = f"{OTLP_BASE}/v1/traces"
OTLP_METRICS_URL = f"{OTLP_BASE}/v1/metrics"
GRAFANA_BASE = "https://bailyzhang.grafana.net"
SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/grafana.env")

# Assigned exclusive port range: 45000-45099
PORT_ANTHROPIC = 45011
PORT_OPENAI = 45012
PORT_GEMINI = 45013
PORT_PAYLOAD = 45014


def load_secrets() -> dict[str, str]:
    env: dict[str, str] = {}
    with open(SECRETS_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.removeprefix("export ").strip()
            v = v.strip().strip("\"'")
            env[k] = v
    if "GRAFANA_OTLP_TOKEN" not in env or "GRAFANA_READ_TOKEN" not in env:
        raise RuntimeError("Missing GRAFANA_OTLP_TOKEN or GRAFANA_READ_TOKEN in grafana.env")
    return env


def otlp_auth_header(secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    raw = f"{INSTANCE_ID}:{s['GRAFANA_OTLP_TOKEN']}".encode("utf-8")
    b64 = base64.b64encode(raw).decode("ascii")
    return {"Authorization": f"Basic {b64}"}


def grafana_headers(secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    return {
        "Authorization": f"Bearer {s['GRAFANA_READ_TOKEN']}",
        "Accept": "application/json",
    }


def grafana_get_json(path: str, secrets: dict[str, str] | None = None, timeout: int = 30) -> tuple[int, object]:
    url = GRAFANA_BASE + path
    req = urllib.request.Request(url, headers=grafana_headers(secrets))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(body)
            except json.JSONDecodeError:
                return resp.status, body
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(body)
        except json.JSONDecodeError:
            return e.code, body


def grafana_get_raw(path: str, accept: str = "application/json", secrets: dict[str, str] | None = None,
                    timeout: int = 30) -> tuple[int, bytes, dict]:
    url = GRAFANA_BASE + path
    hdrs = grafana_headers(secrets)
    hdrs["Accept"] = accept
    req = urllib.request.Request(url, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def grafana_post_json(path: str, payload: dict, secrets: dict[str, str] | None = None,
                      timeout: int = 30) -> tuple[int, object]:
    url = GRAFANA_BASE + path
    hdrs = grafana_headers(secrets)
    hdrs["Content-Type"] = "application/json"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(body)
            except json.JSONDecodeError:
                return resp.status, body
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(body)
        except json.JSONDecodeError:
            return e.code, body


def get_datasource_uids(secrets: dict[str, str] | None = None) -> dict[str, str]:
    status, data = grafana_get_json("/api/datasources", secrets=secrets)
    if status != 200 or not isinstance(data, list):
        raise RuntimeError(f"Failed to list datasources: {status} {data}")
    out = {}
    for d in data:
        if d.get("type") == "tempo" and "tempo" not in out:
            out["tempo"] = d["uid"]
        elif d.get("type") == "prometheus" and d.get("uid") == "grafanacloud-prom":
            out["prometheus"] = d["uid"]
    if "prometheus" not in out:
        for d in data:
            if d.get("type") == "prometheus" and "usage" not in d.get("uid", ""):
                out["prometheus"] = d["uid"]
                break
    return out


def tempo_get_trace(tempo_uid: str, trace_id: str, secrets: dict[str, str] | None = None,
                    v2: bool = True) -> tuple[int, object]:
    ep = f"/api/datasources/proxy/uid/{tempo_uid}/api/{'v2/' if v2 else ''}traces/{trace_id}"
    return grafana_get_json(ep, secrets=secrets)


def tempo_search(tempo_uid: str, traceql: str, start: int | None = None, end: int | None = None,
                 limit: int = 50, secrets: dict[str, str] | None = None) -> tuple[int, object]:
    params = {"q": traceql, "limit": str(limit)}
    if start is not None:
        params["start"] = str(start)
    if end is not None:
        params["end"] = str(end)
    qs = urllib.parse.urlencode(params)
    ep = f"/api/datasources/proxy/uid/{tempo_uid}/api/search?{qs}"
    return grafana_get_json(ep, secrets=secrets)


def prom_query(prom_uid: str, expr: str, query_time: int | None = None,
               secrets: dict[str, str] | None = None) -> tuple[int, object]:
    params = {"query": expr}
    if query_time is not None:
        params["time"] = str(query_time)
    qs = urllib.parse.urlencode(params)
    ep = f"/api/datasources/proxy/uid/{prom_uid}/api/v1/query?{qs}"
    return grafana_get_json(ep, secrets=secrets)


def prom_label_values(prom_uid: str, label: str = "__name__", match: str | None = None,
                      secrets: dict[str, str] | None = None) -> tuple[int, object]:
    ep = f"/api/datasources/proxy/uid/{prom_uid}/api/v1/label/{urllib.parse.quote(label)}/values"
    if match:
        ep += "?" + urllib.parse.urlencode({"match[]": match})
    return grafana_get_json(ep, secrets=secrets)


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
        return {kv["key"]: decode_otlp_attr_value(kv.get("value", {}))
                for kv in val["kvlistValue"].get("values", [])}
    return val


def parse_tempo_trace(data: dict) -> list[dict]:
    """Extract spans from Tempo /api/traces/{id} or /api/v2/traces/{id} response."""
    batches = []
    if "batches" in data:
        batches = data["batches"]
    elif "trace" in data and isinstance(data["trace"], dict):
        batches = data["trace"].get("resourceSpans", [])
    elif "resourceSpans" in data:
        batches = data["resourceSpans"]
    spans = []
    for b in batches:
        res_attrs = {a["key"]: decode_otlp_attr_value(a.get("value", {}))
                     for a in b.get("resource", {}).get("attributes", [])}
        scope_list = b.get("scopeSpans") or b.get("instrumentationLibrarySpans") or []
        for ss in scope_list:
            scope = ss.get("scope") or ss.get("instrumentationLibrary") or {}
            scope_name = scope.get("name")
            for sp in ss.get("spans", []):
                attrs = {a["key"]: decode_otlp_attr_value(a.get("value", {}))
                         for a in sp.get("attributes", [])}
                spans.append({
                    "name": sp.get("name"),
                    "trace_id": sp.get("traceId"),
                    "span_id": sp.get("spanId"),
                    "parent_span_id": sp.get("parentSpanId"),
                    "scope": scope_name,
                    "service_name": res_attrs.get("service.name"),
                    "resource_attributes": res_attrs,
                    "attributes": attrs,
                    "status": sp.get("status"),
                })
    return spans


def wait_for_trace(tempo_uid: str, trace_id: str, timeout: int = 45,
                   secrets: dict[str, str] | None = None) -> tuple[int, list[dict] | object]:
    deadline = time.time() + timeout
    last_st, last_data = 0, None
    while time.time() < deadline:
        st, data = tempo_get_trace(tempo_uid, trace_id, secrets=secrets, v2=True)
        last_st, last_data = st, data
        if st == 200 and isinstance(data, dict):
            spans = parse_tempo_trace(data)
            if spans:
                return 200, spans
        time.sleep(2)
    return last_st, last_data
