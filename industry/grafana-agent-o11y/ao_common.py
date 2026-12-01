"""Shared helpers for Grafana Cloud Agent Observability tracecheck tests.

Loads credentials from ~/.tracecheck-secrets/grafana.env in memory only.
NEVER prints, logs, or writes tokens to stdout/stderr/files.
Host port range: 46000-46099.
"""

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

# Account-specific values (GRAFANA_INSTANCE_ID, GRAFANA_URL) MUST come from
# ~/.tracecheck-secrets/grafana.env (or environment variables), never hardcoded.
DEFAULT_OTLP_BASE = "https://otlp-gateway-prod-ca-east-0.grafana.net/otlp"
DEFAULT_AGENTO11Y_INGEST_URL = "https://agento11y-prod-ca-east-0.grafana.net/api/v1/generations:export"
OTLP_BASE = os.environ.get("GRAFANA_OTLP_BASE", DEFAULT_OTLP_BASE).rstrip("/")
OTLP_TRACES_URL = f"{OTLP_BASE}/v1/traces"
OTLP_METRICS_URL = f"{OTLP_BASE}/v1/metrics"
AGENTO11Y_INGEST_URL = os.environ.get("GRAFANA_AGENTO11Y_INGEST_URL", DEFAULT_AGENTO11Y_INGEST_URL)
INSTANCE_ID = "<instance-id>"
GRAFANA_BASE = "https://<stack>.grafana.net"
SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/grafana.env")

# Assigned exclusive port range: 46000-46099
PORT_ANTHROPIC = 46011
PORT_OPENAI = 46012
PORT_GEMINI = 46013


def load_secrets() -> dict[str, str]:
    env: dict[str, str] = {}
    if os.path.exists(SECRETS_PATH):
        with open(SECRETS_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.removeprefix("export ").strip()
                v = v.strip().strip("\"'")
                env[k] = v
    for key in (
        "GRAFANA_OTLP_TOKEN",
        "GRAFANA_READ_TOKEN",
        "GRAFANA_INSTANCE_ID",
        "GRAFANA_URL",
        "GRAFANA_OTLP_BASE",
        "GRAFANA_AGENTO11Y_INGEST_URL",
    ):
        if key not in env and key in os.environ:
            env[key] = os.environ[key]
    missing = [
        k for k in ("GRAFANA_OTLP_TOKEN", "GRAFANA_READ_TOKEN", "GRAFANA_INSTANCE_ID", "GRAFANA_URL")
        if not env.get(k)
    ]
    if missing:
        raise RuntimeError(
            f"Missing {', '.join(missing)} in {SECRETS_PATH} (or environment variables)"
        )
    return env


def get_instance_id(secrets: dict[str, str] | None = None) -> str:
    s = secrets or load_secrets()
    return s["GRAFANA_INSTANCE_ID"].strip()


def get_grafana_base(secrets: dict[str, str] | None = None) -> str:
    s = secrets or load_secrets()
    return s["GRAFANA_URL"].strip().rstrip("/")


def get_otlp_traces_url(secrets: dict[str, str] | None = None) -> str:
    s = secrets or load_secrets()
    base = s.get("GRAFANA_OTLP_BASE", DEFAULT_OTLP_BASE).strip().rstrip("/")
    return f"{base}/v1/traces"


def otlp_auth_header(secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    raw = f"{get_instance_id(s)}:{s['GRAFANA_OTLP_TOKEN']}".encode("utf-8")
    b64 = base64.b64encode(raw).decode("ascii")
    return {"Authorization": f"Basic {b64}"}


def grafana_headers(secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    return {
        "Authorization": f"Bearer {s['GRAFANA_READ_TOKEN']}",
        "Accept": "application/json",
    }


def grafana_get_json(path: str, secrets: dict[str, str] | None = None, timeout: int = 30) -> tuple[int, object]:
    s = secrets or load_secrets()
    url = get_grafana_base(s) + path
    req = urllib.request.Request(url, headers=grafana_headers(s))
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


def prom_query(prom_uid: str, expr: str, query_time: int | None = None,
               secrets: dict[str, str] | None = None) -> tuple[int, object]:
    params = {"query": expr}
    if query_time is not None:
        params["time"] = str(query_time)
    qs = urllib.parse.urlencode(params)
    ep = f"/api/datasources/proxy/uid/{prom_uid}/api/v1/query?{qs}"
    return grafana_get_json(ep, secrets=secrets)


def tempo_get_trace(tempo_uid: str, trace_id: str, secrets: dict[str, str] | None = None,
                    v2: bool = True) -> tuple[int, object]:
    ep = f"/api/datasources/proxy/uid/{tempo_uid}/api/{'v2/' if v2 else ''}traces/{trace_id}"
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


def wait_for_trace(tempo_uid: str, trace_id: str, timeout: int = 20,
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
