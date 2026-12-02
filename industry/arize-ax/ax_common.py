"""Shared helpers for Arize AX cloud tracecheck tests.

Loads credentials from ~/.tracecheck-secrets/arize-ax.env in memory only.
NEVER prints, logs, or writes API keys, space IDs, org IDs, project IDs, or emails.
"""

import json
import os
import urllib.error
import urllib.request

SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/arize-ax.env")

OTLP_GRPC_ENDPOINT = "https://otlp.arize.com/v1"
OTLP_HTTP_ENDPOINT = "https://otlp.arize.com/v1/traces"
GRAPHQL_URL = "https://app.arize.com/graphql"
REST_BASE = "https://api.arize.com"
PROJECT_NAME = "tracecheck"

# Exclusive local port range: 46300-46349
PORT_ANTHROPIC = 46311
PORT_OPENAI = 46312
PORT_GEMINI = 46313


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
    if "ARIZE_API_KEY" not in env or "ARIZE_SPACE_ID" not in env:
        raise RuntimeError("Missing ARIZE_API_KEY or ARIZE_SPACE_ID in arize-ax.env")
    return env


def otlp_headers(secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    return {
        "space_id": s["ARIZE_SPACE_ID"],
        "api_key": s["ARIZE_API_KEY"],
    }


def rest_request(
    method: str,
    path: str,
    payload: dict | None = None,
    secrets: dict[str, str] | None = None,
    timeout: int = 30,
) -> tuple[int, object]:
    s = secrets or load_secrets()
    url = REST_BASE + path
    headers = {
        "Authorization": f"Bearer {s['ARIZE_API_KEY']}",
        "Accept": "application/json",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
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


def graphql_query(
    query: str,
    variables: dict | None = None,
    secrets: dict[str, str] | None = None,
    timeout: int = 30,
) -> tuple[int, object]:
    s = secrets or load_secrets()
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=json.dumps({"query": query, "variables": variables or {}}).encode("utf-8"),
        headers={
            "x-api-key": s["ARIZE_API_KEY"],
            "Content-Type": "application/json",
        },
        method="POST",
    )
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


def find_project_id(project_name: str = PROJECT_NAME, secrets: dict[str, str] | None = None) -> str | None:
    st, data = rest_request("GET", "/v2/projects", secrets=secrets)
    if st != 200 or not isinstance(data, dict):
        return None
    for p in data.get("projects", []):
        if p.get("name") == project_name:
            return p.get("id")
    return None
