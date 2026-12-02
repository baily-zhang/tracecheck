"""Shared helpers for Langfuse Cloud tracecheck tests.

Loads credentials from ~/.tracecheck-secrets/langfuse-cloud.env in memory only.
NEVER prints, logs, or writes keys, project IDs, org IDs, or emails.
"""

import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/langfuse-cloud.env")

# Exclusive local port range: 46400-46449
PORT_ANTHROPIC = 46411
PORT_OPENAI = 46412
PORT_GEMINI = 46413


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
    for req in ("LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        if req not in env or not env[req]:
            raise RuntimeError(f"Missing {req} in {SECRETS_PATH}")
    return env


def host_url(secrets: dict[str, str] | None = None) -> str:
    s = secrets or load_secrets()
    return s["LANGFUSE_HOST"].rstrip("/")


def otlp_traces_url(secrets: dict[str, str] | None = None) -> str:
    return f"{host_url(secrets)}/api/public/otel/v1/traces"


def basic_auth_b64(secrets: dict[str, str] | None = None) -> str:
    s = secrets or load_secrets()
    pair = f"{s['LANGFUSE_PUBLIC_KEY']}:{s['LANGFUSE_SECRET_KEY']}".encode("utf-8")
    return base64.b64encode(pair).decode("ascii")


def auth_headers(secrets: dict[str, str] | None = None) -> dict[str, str]:
    return {
        "Authorization": f"Basic {basic_auth_b64(secrets)}",
        "Accept": "application/json",
    }


def iso_utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def api_get(path: str, params: dict | None = None, secrets: dict[str, str] | None = None,
            timeout: int = 30, retries: int = 4) -> tuple[int, object]:
    url = host_url(secrets) + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    for attempt in range(retries):
        req = urllib.request.Request(url, headers=auth_headers(secrets))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                try:
                    return resp.status, json.loads(body)
                except json.JSONDecodeError:
                    return resp.status, body
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            if e.code == 429 and attempt < retries - 1:
                retry_after = float(e.headers.get("Retry-After", "5") or "5")
                time.sleep(min(max(retry_after, 2.0), 15.0))
                continue
            try:
                return e.code, json.loads(body)
            except json.JSONDecodeError:
                return e.code, body
    return 429, {"error": "rate limited after retries"}


def get_health(secrets: dict[str, str] | None = None) -> tuple[int, object]:
    url = host_url(secrets) + "/api/public/health"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


_KEY_VAL_RE = re.compile(r"(?:pk-lf-|sk-lf-)[A-Za-z0-9_-]+")


def redact_record(obj):
    """Strip account/project identifiers and key strings from API payloads before saving to disk."""
    DROP_KEYS = {
        "projectId", "organizationId", "orgId", "userId",
        "publicKey", "secretKey", "public_key", "secret_key", "email",
    }
    if isinstance(obj, dict):
        return {
            k: redact_record(v)
            for k, v in obj.items()
            if k not in DROP_KEYS and not k.endswith(("public_key", "secret_key"))
        }
    if isinstance(obj, list):
        return [redact_record(x) for x in obj]
    if isinstance(obj, str):
        return _KEY_VAL_RE.sub("<REDACTED>", obj)
    return obj


def fetch_all_models(secrets: dict[str, str] | None = None) -> list[dict]:
    models: list[dict] = []
    page = 1
    while True:
        st, data = api_get("/api/public/models", {"limit": 100, "page": page}, secrets=secrets)
        if st != 200 or not isinstance(data, dict):
            raise RuntimeError(f"GET /api/public/models failed: {st} {data}")
        chunk = data.get("data", [])
        models.extend(chunk)
        total_pages = (data.get("meta") or {}).get("totalPages", 1)
        if page >= total_pages or not chunk:
            break
        page += 1
        time.sleep(0.25)
    return models


def fetch_observations_v2(from_ts: float, to_ts: float, obs_type: str | None = None,
                          trace_id: str | None = None, fields: str = "core,basic,model,usage,metadata",
                          limit: int = 100, secrets: dict[str, str] | None = None) -> tuple[int, list[dict]]:
    params: dict[str, object] = {
        "fields": fields,
        "limit": limit,
        "fromStartTime": iso_utc(from_ts),
        "toStartTime": iso_utc(to_ts),
    }
    if obs_type:
        params["type"] = obs_type
    if trace_id:
        params["traceId"] = trace_id
    st, data = api_get("/api/public/v2/observations", params, secrets=secrets)
    if st == 200 and isinstance(data, dict):
        return st, data.get("data", [])
    return st, []


def fetch_observations_v1(trace_id: str | None = None, from_ts: float | None = None,
                          to_ts: float | None = None, limit: int = 100,
                          secrets: dict[str, str] | None = None) -> tuple[int, list[dict]]:
    params: dict[str, object] = {"limit": limit}
    if trace_id:
        params["traceId"] = trace_id
    if from_ts is not None:
        params["fromStartTime"] = iso_utc(from_ts)
    if to_ts is not None:
        params["toStartTime"] = iso_utc(to_ts)
    st, data = api_get("/api/public/observations", params, secrets=secrets)
    if st == 200 and isinstance(data, dict):
        return st, data.get("data", [])
    return st, []


def fetch_trace(trace_id: str, secrets: dict[str, str] | None = None) -> tuple[int, object]:
    return api_get(f"/api/public/traces/{trace_id}", secrets=secrets)


def fetch_traces(from_ts: float, to_ts: float, name: str | None = None,
                 limit: int = 100, secrets: dict[str, str] | None = None) -> tuple[int, list[dict]]:
    params: dict[str, object] = {
        "limit": limit,
        "fromTimestamp": iso_utc(from_ts),
        "toTimestamp": iso_utc(to_ts),
    }
    if name:
        params["name"] = name
    st, data = api_get("/api/public/traces", params, secrets=secrets)
    if st == 200 and isinstance(data, dict):
        return st, data.get("data", [])
    return st, []
