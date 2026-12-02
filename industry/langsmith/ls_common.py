"""Shared helpers for LangSmith tracecheck tests.

Loads credentials from ~/.tracecheck-secrets/langsmith.env in memory only.
NEVER prints, logs, or writes API keys, org/tenant IDs, project/session IDs,
or emails to stdout, stderr, or files.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/langsmith.env")
DEFAULT_ENDPOINT = "https://api.smith.langchain.com"
DEFAULT_PROJECT = "tracecheck"

# Exclusive local port range assigned to langsmith: 46000-46049
PORT_ANTHROPIC = 46011
PORT_OPENAI = 46012
PORT_GEMINI = 46013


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
    if "LANGSMITH_API_KEY" not in env:
        raise RuntimeError("Missing LANGSMITH_API_KEY in langsmith.env")
    env.setdefault("LANGSMITH_ENDPOINT", DEFAULT_ENDPOINT)
    return env


def endpoint_base(secrets: dict[str, str] | None = None) -> str:
    s = secrets or load_secrets()
    return s["LANGSMITH_ENDPOINT"].rstrip("/")


def otlp_traces_url(secrets: dict[str, str] | None = None) -> str:
    return f"{endpoint_base(secrets)}/otel/v1/traces"


def otlp_headers(project: str = DEFAULT_PROJECT, secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    return {
        "x-api-key": s["LANGSMITH_API_KEY"],
        "Langsmith-Project": project,
    }


def api_get_json(path: str, secrets: dict[str, str] | None = None, timeout: int = 30) -> tuple[int, Any]:
    s = secrets or load_secrets()
    url = f"{endpoint_base(s)}{path}"
    req = urllib.request.Request(
        url,
        headers={
            "x-api-key": s["LANGSMITH_API_KEY"],
            "Accept": "application/json",
        },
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


def make_client(secrets: dict[str, str] | None = None):
    from langsmith import Client

    s = secrets or load_secrets()
    return Client(api_url=endpoint_base(s), api_key=s["LANGSMITH_API_KEY"])


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _clean_cost_dict(d: Any) -> dict[str, float] | None:
    if not isinstance(d, dict):
        return None
    return {str(k): float(v) for k, v in d.items() if v is not None}


def _clean_int_dict(d: Any) -> dict[str, int] | None:
    if not isinstance(d, dict):
        return None
    out: dict[str, int] = {}
    for k, v in d.items():
        if v is not None:
            try:
                out[str(k)] = int(v)
            except (TypeError, ValueError):
                pass
    return out


def sanitize_run(run: Any) -> dict[str, Any]:
    """Convert a langsmith Run object into a sanitized dict (no session/org/project IDs)."""
    extra = run.extra or {}
    metadata = extra.get("metadata") if isinstance(extra, dict) else None
    safe_meta: dict[str, Any] = {}
    if isinstance(metadata, dict):
        for k, v in metadata.items():
            kl = str(k).lower()
            if any(bad in kl for bad in ("api_key", "secret", "token", "email", "tenant", "org", "session_id", "project_id")):
                # Keep harmless token-related LLM metadata (e.g. max_tokens, ls_*, token_count)
                if not any(ok in kl for ok in ("max_tokens", "token_count", "token_details", "usage", "ls_")):
                    continue
            if isinstance(v, (str, int, float, bool)) or v is None:
                safe_meta[k] = v if not isinstance(v, str) or len(v) < 300 else v[:300] + "..."
            elif isinstance(v, dict):
                safe_meta[k] = {str(mk): mv for mk, mv in v.items() if len(str(mv)) < 300}

    usage_meta = None
    if isinstance(extra, dict):
        usage_meta = extra.get("usage_metadata")
    # Also inspect outputs.usage_metadata or outputs.llm_output if present
    out_usage = None
    if isinstance(run.outputs, dict):
        if "usage" in run.outputs:
            out_usage = run.outputs.get("usage")
        elif "usage_metadata" in run.outputs:
            out_usage = run.outputs.get("usage_metadata")

    return {
        "name": run.name,
        "run_type": run.run_type,
        "status": run.status,
        "error": run.error,
        "is_root": run.parent_run_id is None,
        "has_parent": run.parent_run_id is not None,
        "trace_id": str(run.trace_id) if run.trace_id else None,
        "run_id": str(run.id) if run.id else None,
        "parent_run_id": str(run.parent_run_id) if run.parent_run_id else None,
        "dotted_order": run.dotted_order,
        "tags": list(run.tags or []),
        "prompt_tokens": run.prompt_tokens,
        "completion_tokens": run.completion_tokens,
        "total_tokens": run.total_tokens,
        "prompt_token_details": _clean_int_dict(getattr(run, "prompt_token_details", None)),
        "completion_token_details": _clean_int_dict(getattr(run, "completion_token_details", None)),
        "prompt_cost": _to_float(run.prompt_cost),
        "completion_cost": _to_float(run.completion_cost),
        "total_cost": _to_float(run.total_cost),
        "prompt_cost_details": _clean_cost_dict(getattr(run, "prompt_cost_details", None)),
        "completion_cost_details": _clean_cost_dict(getattr(run, "completion_cost_details", None)),
        "extra_usage_metadata": usage_meta,
        "outputs_usage": out_usage,
        "metadata": safe_meta,
        "inputs_keys": list(run.inputs.keys()) if isinstance(run.inputs, dict) else None,
        "outputs_keys": list(run.outputs.keys()) if isinstance(run.outputs, dict) else None,
        "start_time": run.start_time.isoformat() if run.start_time else None,
        "end_time": run.end_time.isoformat() if run.end_time else None,
    }
