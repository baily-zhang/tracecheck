"""Shared helpers for W&B Weave (CoreWeave Forge) tracecheck tests.

Loads credentials from ~/.tracecheck-secrets/wandb-weave.env in memory only.
NEVER prints, logs, or writes API keys, entity names, or emails to stdout/files.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from typing import Any

SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/wandb-weave.env")
PROJECT_NAME = "tracecheck"

TRACE_SERVER_BASE = "https://trace.wandb.ai"
OTLP_TRACES_URL = f"{TRACE_SERVER_BASE}/otel/v1/traces"
OTLP_AGENTS_TRACES_URL = f"{TRACE_SERVER_BASE}/agents/otel/v1/traces"

# Assigned exclusive port range: 46350-46399
PORT_ANTHROPIC = 46351
PORT_OPENAI = 46352
PORT_GEMINI = 46353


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
    if "WANDB_API_KEY" not in env or "WANDB_ENTITY" not in env:
        raise RuntimeError("Missing WANDB_API_KEY or WANDB_ENTITY in wandb-weave.env")
    return env


def project_id(secrets: dict[str, str] | None = None) -> str:
    s = secrets or load_secrets()
    return f"{s['WANDB_ENTITY']}/{PROJECT_NAME}"


def basic_auth_header(secrets: dict[str, str] | None = None) -> str:
    s = secrets or load_secrets()
    raw = f"api:{s['WANDB_API_KEY']}".encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")


def otlp_headers_basic(secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    return {
        "Authorization": basic_auth_header(s),
        "project_id": project_id(s),
    }


def otlp_headers_apikey(secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    return {
        "wandb-api-key": s["WANDB_API_KEY"],
    }


def sanitize(obj: Any, secrets: dict[str, str] | None = None) -> Any:
    """Recursively scrub WANDB_API_KEY and WANDB_ENTITY from any structure before logging/saving."""
    s = secrets or load_secrets()
    key = s.get("WANDB_API_KEY", "")
    ent = s.get("WANDB_ENTITY", "")

    def _clean(x: Any) -> Any:
        if isinstance(x, str):
            out = x
            if key:
                out = out.replace(key, "<REDACTED_KEY>")
            if ent:
                out = out.replace(ent, "<ENTITY>")
            return out
        if isinstance(x, dict):
            return {_clean(k): _clean(v) for k, v in x.items()}
        if isinstance(x, list):
            return [_clean(v) for v in x]
        if isinstance(x, tuple):
            return [_clean(v) for v in x]
        return x

    return _clean(obj)


def trace_server_post(path: str, payload: dict[str, Any],
                      secrets: dict[str, str] | None = None,
                      timeout: int = 30) -> tuple[int, Any]:
    s = secrets or load_secrets()
    url = f"{TRACE_SERVER_BASE}{path}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": basic_auth_header(s),
            "Content-Type": "application/json",
            "Accept": "application/json",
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


def query_calls_http(
    secrets: dict[str, str] | None = None,
    limit: int = 200,
    include_costs: bool = True,
    include_storage_size: bool = True,
    trace_ids: list[str] | None = None,
) -> tuple[int, list[dict[str, Any]] | Any]:
    """Query calls directly from Weave Trace Server (/calls/stream_query) with costs."""
    s = secrets or load_secrets()
    payload: dict[str, Any] = {
        "project_id": project_id(s),
        "limit": limit,
        "include_costs": include_costs,
        "include_storage_size": include_storage_size,
        "sort_by": [{"field": "started_at", "direction": "desc"}],
    }
    if trace_ids:
        payload["filter"] = {"trace_ids": trace_ids}

    url = f"{TRACE_SERVER_BASE}/calls/stream_query"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": basic_auth_header(s),
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            rows = []
            for line in body.splitlines():
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
            return resp.status, rows
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


def query_costs_http(
    llm_ids: list[str],
    secrets: dict[str, str] | None = None,
) -> tuple[int, Any]:
    """Query Weave's built-in + custom cost table via /cost/query."""
    s = secrets or load_secrets()
    payload = {
        "project_id": project_id(s),
        "fields": [
            "id",
            "llm_id",
            "prompt_token_cost",
            "prompt_token_cost_unit",
            "completion_token_cost",
            "completion_token_cost_unit",
            "effective_date",
            "created_by",
            "provider_id",
        ],
        "query": {
            "$expr": {
                "$or": [
                    {"$eq": [{"$getField": "llm_id"}, {"$literal": m}]}
                    for m in llm_ids
                ]
            }
        },
        "limit": 100,
    }
    return trace_server_post("/cost/query", payload, secrets=s)
