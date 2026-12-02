"""Shared helpers for Cloudflare AI Gateway tracecheck tests.

Loads credentials from ~/.tracecheck-secrets/cloudflare-aig.env in memory only.
NEVER prints, logs, or writes tokens, account IDs, or emails to stdout/stderr/files.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/cloudflare-aig.env")
CF_API_BASE = "https://api.cloudflare.com/client/v4"
CF_GATEWAY_BASE = "https://gateway.ai.cloudflare.com/v1"
GATEWAY_ID = "tracecheck"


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
    for req_key in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"):
        if req_key not in env or not env[req_key]:
            raise RuntimeError(f"Missing {req_key} in {SECRETS_PATH}")
    return env


def redact(obj: Any, secrets: dict[str, str]) -> Any:
    """Recursively scrub secret values (token, account_id) from any JSON-like object."""
    token = secrets.get("CLOUDFLARE_API_TOKEN", "")
    acct = secrets.get("CLOUDFLARE_ACCOUNT_ID", "")

    def _scrub_str(s: str) -> str:
        if token:
            s = s.replace(token, "<REDACTED_TOKEN>")
        if acct:
            s = s.replace(acct, "<REDACTED_ACCOUNT_ID>")
        return s

    if isinstance(obj, str):
        return _scrub_str(obj)
    if isinstance(obj, list):
        return [redact(x, secrets) for x in obj]
    if isinstance(obj, dict):
        return {_scrub_str(str(k)): redact(v, secrets) for k, v in obj.items()}
    return obj


def _http_request(
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None = None,
    timeout: int = 60,
) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def cf_api(
    method: str,
    path: str,
    secrets: dict[str, str] | None = None,
    payload: dict | None = None,
    timeout: int = 60,
) -> tuple[int, dict[str, str], Any]:
    s = secrets or load_secrets()
    url = CF_API_BASE + path.replace("{account_id}", s["CLOUDFLARE_ACCOUNT_ID"])
    headers = {
        "Authorization": f"Bearer {s['CLOUDFLARE_API_TOKEN']}",
        "Accept": "application/json",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    status, resp_hdrs, raw = _http_request(method, url, headers, data, timeout=timeout)
    text = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = text
    return status, resp_hdrs, parsed


def gateway_url(subpath: str, secrets: dict[str, str] | None = None, gateway_id: str = GATEWAY_ID) -> str:
    s = secrets or load_secrets()
    if not gateway_id.startswith("tracecheck"):
        raise ValueError(f"Refusing to access non-tracecheck gateway: {gateway_id}")
    subpath = subpath.lstrip("/")
    return f"{CF_GATEWAY_BASE}/{s['CLOUDFLARE_ACCOUNT_ID']}/{gateway_id}/{subpath}"


def gateway_post(
    subpath: str,
    payload: dict,
    extra_headers: dict[str, str] | None = None,
    secrets: dict[str, str] | None = None,
    gateway_id: str = GATEWAY_ID,
    timeout: int = 90,
    include_aig_auth: bool = True,
) -> tuple[int, dict[str, str], bytes]:
    s = secrets or load_secrets()
    url = gateway_url(subpath, secrets=s, gateway_id=gateway_id)
    headers = {
        "Authorization": f"Bearer {s['CLOUDFLARE_API_TOKEN']}",
        "Content-Type": "application/json",
    }
    if include_aig_auth:
        headers["cf-aig-authorization"] = f"Bearer {s['CLOUDFLARE_API_TOKEN']}"
    if extra_headers:
        headers.update(extra_headers)
    data = json.dumps(payload).encode("utf-8")
    return _http_request("POST", url, headers, data, timeout=timeout)


def list_gateways(secrets: dict[str, str] | None = None) -> tuple[int, Any]:
    st, _, body = cf_api("GET", "/accounts/{account_id}/ai-gateway/gateways", secrets=secrets)
    return st, body


def create_gateway(
    gateway_id: str = GATEWAY_ID,
    collect_logs: bool = True,
    cache_invalidate_on_update: bool = True,
    cache_ttl: int | None = None,
    rate_limiting_interval: int | None = None,
    rate_limiting_limit: int | None = None,
    rate_limiting_technique: str = "fixed",
    authentication: bool | None = True,
    secrets: dict[str, str] | None = None,
) -> tuple[int, Any]:
    if not gateway_id.startswith("tracecheck"):
        raise ValueError(f"Refusing to create non-tracecheck gateway: {gateway_id}")
    payload: dict[str, Any] = {
        "id": gateway_id,
        "collect_logs": collect_logs,
        "cache_invalidate_on_update": cache_invalidate_on_update,
        "cache_ttl": cache_ttl,
        "rate_limiting_interval": rate_limiting_interval,
        "rate_limiting_limit": rate_limiting_limit,
        "rate_limiting_technique": rate_limiting_technique,
    }
    if authentication is not None:
        payload["authentication"] = authentication
    st, _, body = cf_api("POST", "/accounts/{account_id}/ai-gateway/gateways", secrets=secrets, payload=payload)
    return st, body


def delete_gateway(gateway_id: str = GATEWAY_ID, secrets: dict[str, str] | None = None) -> tuple[int, Any]:
    if not gateway_id.startswith("tracecheck"):
        raise ValueError(f"Refusing to delete non-tracecheck gateway: {gateway_id}")
    st, _, body = cf_api("DELETE", f"/accounts/{{account_id}}/ai-gateway/gateways/{gateway_id}", secrets=secrets)
    return st, body


def list_logs(
    gateway_id: str = GATEWAY_ID,
    per_page: int = 50,
    page: int = 1,
    secrets: dict[str, str] | None = None,
) -> tuple[int, Any]:
    if not gateway_id.startswith("tracecheck"):
        raise ValueError(f"Refusing to read logs of non-tracecheck gateway: {gateway_id}")
    qs = urllib.parse.urlencode({"per_page": str(per_page), "page": str(page)})
    st, _, body = cf_api(
        "GET",
        f"/accounts/{{account_id}}/ai-gateway/gateways/{gateway_id}/logs?{qs}",
        secrets=secrets,
    )
    return st, body


def get_log_detail(
    log_id: str,
    gateway_id: str = GATEWAY_ID,
    secrets: dict[str, str] | None = None,
) -> tuple[int, Any]:
    if not gateway_id.startswith("tracecheck"):
        raise ValueError(f"Refusing to read log of non-tracecheck gateway: {gateway_id}")
    st, _, body = cf_api(
        "GET",
        f"/accounts/{{account_id}}/ai-gateway/gateways/{gateway_id}/logs/{urllib.parse.quote(log_id)}",
        secrets=secrets,
    )
    return st, body
