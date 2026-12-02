"""Shared helpers for Braintrust cloud tracecheck tests.

Loads credentials from ~/.tracecheck-secrets/braintrust.env in memory only.
NEVER prints, logs, or writes API keys, org names/IDs, project IDs, or emails.
"""

import json
import os
import urllib.error
import urllib.parse
import urllib.request

API_BASE = "https://api.braintrust.dev"
OTLP_TRACES_URL = f"{API_BASE}/otel/v1/traces"
PROJECT_NAME = "tracecheck"
SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/braintrust.env")

# Assigned exclusive port range: 46050-46099
PORT_ANTHROPIC = 46051
PORT_OPENAI = 46052
PORT_GEMINI = 46053

SENSITIVE_KEYS = {
    "project_id", "org_id", "user_id", "api_key", "email",
    "created_by_api_key_id", "created_by_user_id",
}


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
    if "BRAINTRUST_API_KEY" not in env or "BRAINTRUST_ORG" not in env:
        raise RuntimeError("Missing BRAINTRUST_API_KEY or BRAINTRUST_ORG in braintrust.env")
    return env


def api_headers(secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    return {
        "Authorization": f"Bearer {s['BRAINTRUST_API_KEY']}",
        "Accept": "application/json",
    }


def otlp_headers(project_name: str = PROJECT_NAME, secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    return {
        "Authorization": f"Bearer {s['BRAINTRUST_API_KEY']}",
        "x-bt-parent": f"project_name:{project_name}",
    }


def api_request(method: str, path: str, payload: dict | None = None,
                secrets: dict[str, str] | None = None, timeout: int = 30) -> tuple[int, object]:
    url = API_BASE + path
    hdrs = api_headers(secrets)
    data = None
    if payload is not None:
        hdrs["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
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


def get_project_id(project_name: str = PROJECT_NAME, create_if_missing: bool = False,
                   secrets: dict[str, str] | None = None) -> str | None:
    s = secrets or load_secrets()
    qs = urllib.parse.urlencode({"project_name": project_name})
    st, data = api_request("GET", f"/v1/project?{qs}", secrets=s)
    if st == 200 and isinstance(data, dict):
        for obj in data.get("objects", []):
            if obj.get("name") == project_name:
                return obj.get("id")
    if create_if_missing:
        st2, data2 = api_request("POST", "/v1/project", {"name": project_name}, secrets=s)
        if st2 in (200, 201) and isinstance(data2, dict) and data2.get("id"):
            return data2["id"]
        raise RuntimeError(f"Failed to create project {project_name}: HTTP {st2}")
    return None


def btql_query(sql: str, secrets: dict[str, str] | None = None, timeout: int = 45) -> tuple[int, object]:
    return api_request("POST", "/btql", {"query": sql, "fmt": "json"}, secrets=secrets, timeout=timeout)


def fetch_project_logs(project_id: str, limit: int = 200, cursor: str | None = None,
                       secrets: dict[str, str] | None = None, timeout: int = 45) -> tuple[int, object]:
    body: dict[str, object] = {"limit": limit}
    if cursor:
        body["cursor"] = cursor
    return api_request("POST", f"/v1/project_logs/{project_id}/fetch", body, secrets=secrets, timeout=timeout)


def sanitize_obj(obj, secret_values: list[str] | None = None):
    """Recursively strip sensitive ID keys and redact any secret values before persisting JSON."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in SENSITIVE_KEYS:
                continue
            out[k] = sanitize_obj(v, secret_values)
        return out
    if isinstance(obj, list):
        return [sanitize_obj(x, secret_values) for x in obj]
    if isinstance(obj, str) and secret_values:
        val = obj
        for sv in secret_values:
            if sv and sv in val:
                val = val.replace(sv, "<REDACTED>")
        return val
    return obj
