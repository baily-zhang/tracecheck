"""Shared helpers for OpenRouter tracecheck real-provider tests.

Credentials are loaded in memory only from ~/.tracecheck-secrets/openrouter.env.
NEVER prints, logs, or writes API key values, account labels, user IDs,
workspace IDs, or email addresses to stdout, stderr, or files.

Strict guard: refuses to invoke any model unless its ID ends in ':free' AND
every numeric pricing field in GET /api/v1/models is 0.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

OPENROUTER_BASE = "https://openrouter.ai/api/v1"
SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/openrouter.env")

# Assigned exclusive local port range (unused unless local mock/receiver needed)
PORT_RANGE = (46450, 46499)

SENSITIVE_KEY_FIELDS = {
    "label",
    "name",
    "hash",
    "key",
    "email",
    "creator_user_id",
    "workspace_id",
    "organization_id",
    "user_id",
}


def load_api_key() -> str:
    """Load OPENROUTER_API_KEY from ~/.tracecheck-secrets/openrouter.env in memory only."""
    with open(SECRETS_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.removeprefix("export ").strip()
            v = v.strip().strip("\"'")
            if k == "OPENROUTER_API_KEY" and v:
                return v
    raise RuntimeError(f"OPENROUTER_API_KEY not found in {SECRETS_PATH}")


def redact_dict(obj: Any) -> Any:
    """Recursively redact sensitive account/key identifier fields."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k.lower() in SENSITIVE_KEY_FIELDS:
                out[k] = "<REDACTED>"
            else:
                out[k] = redact_dict(v)
        return out
    if isinstance(obj, list):
        return [redact_dict(x) for x in obj]
    return obj


def _auth_headers(api_key: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    hdrs = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "User-Agent": "tracecheck-openrouter-eval/1.0",
    }
    if extra:
        hdrs.update(extra)
    return hdrs


def get_json(path: str, api_key: str | None = None, timeout: int = 30) -> tuple[int, dict[str, str], Any]:
    url = path if path.startswith("http") else f"{OPENROUTER_BASE}{path}"
    hdrs = _auth_headers(api_key) if api_key else {"Accept": "application/json"}
    req = urllib.request.Request(url, headers=hdrs, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                parsed = body
            return resp.status, dict(resp.headers), parsed
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = body
        return e.code, dict(e.headers), parsed


def fetch_free_models() -> dict[str, dict[str, Any]]:
    """Return dict of model_id -> model metadata for all strict ':free' all-zero-pricing models."""
    st, _, data = get_json("/models", api_key=None, timeout=30)
    if st != 200 or not isinstance(data, dict):
        raise RuntimeError(f"Failed to fetch /models: HTTP {st}")
    free_catalog: dict[str, dict[str, Any]] = {}
    for m in data.get("data", []):
        mid = m.get("id", "")
        if not mid.endswith(":free"):
            continue
        pricing = m.get("pricing") or {}
        if not pricing:
            continue
        all_zero = True
        for pv in pricing.values():
            if pv is None:
                continue
            try:
                if float(pv) != 0.0:
                    all_zero = False
                    break
            except (TypeError, ValueError):
                all_zero = False
                break
        if all_zero:
            free_catalog[mid] = {
                "id": mid,
                "name": m.get("name"),
                "context_length": m.get("context_length"),
                "pricing": pricing,
                "tokenizer": (m.get("architecture") or {}).get("tokenizer"),
                "supported_parameters": m.get("supported_parameters", []),
            }
    return free_catalog


def assert_free_model(model_id: str, free_catalog: dict[str, dict[str, Any]]) -> None:
    """Ironclad guard ensuring only verified $0 ':free' models are ever called."""
    if not isinstance(model_id, str) or not model_id.endswith(":free"):
        raise ValueError(f"BLOCKED non-free model: {model_id!r}")
    if model_id not in free_catalog:
        raise ValueError(f"BLOCKED model not in verified $0 :free catalog: {model_id!r}")
    pricing = free_catalog[model_id].get("pricing") or {}
    for k, v in pricing.items():
        if v is not None and float(v) != 0.0:
            raise ValueError(f"BLOCKED model {model_id!r} with non-zero pricing {k}={v}")


def get_key_status(api_key: str) -> tuple[int, Any]:
    st, _, data = get_json("/key", api_key=api_key)
    return st, redact_dict(data)


def get_credits(api_key: str) -> tuple[int, Any]:
    st, _, data = get_json("/credits", api_key=api_key)
    return st, redact_dict(data)


def get_activity(api_key: str) -> tuple[int, Any]:
    st, _, data = get_json("/activity", api_key=api_key)
    return st, redact_dict(data)


def poll_generation(
    gen_id: str,
    api_key: str,
    initial_wait: float = 2.0,
    timeout: float = 25.0,
    interval: float = 1.5,
) -> dict[str, Any]:
    """Poll GET /api/v1/generation?id=<gen_id> until HTTP 200 or timeout."""
    t0 = time.monotonic()
    if initial_wait > 0:
        time.sleep(initial_wait)
    attempts = 0
    last_st = 0
    last_data: Any = None
    qs = urllib.parse.urlencode({"id": gen_id})
    while True:
        attempts += 1
        st, _, data = get_json(f"/generation?{qs}", api_key=api_key, timeout=20)
        last_st, last_data = st, data
        if st == 200 and isinstance(data, dict) and isinstance(data.get("data"), dict):
            return {
                "status": st,
                "attempts": attempts,
                "elapsed_s": round(time.monotonic() - t0, 3),
                "data": redact_dict(data["data"]),
            }
        if time.monotonic() - t0 >= timeout:
            return {
                "status": last_st,
                "attempts": attempts,
                "elapsed_s": round(time.monotonic() - t0, 3),
                "error": redact_dict(last_data),
            }
        time.sleep(interval)


def _select_interesting_headers(hdrs: dict[str, str]) -> dict[str, str]:
    keep_prefixes = ("x-ratelimit", "x-openrouter", "x-request", "retry-after", "content-type")
    out = {}
    for k, v in hdrs.items():
        if k.lower().startswith(keep_prefixes):
            out[k.lower()] = v
    return out


def chat_completion_raw(
    payload: dict[str, Any],
    api_key: str,
    free_catalog: dict[str, dict[str, Any]],
    abort_after_content_chunks: int | None = None,
    timeout: int = 90,
) -> dict[str, Any]:
    """Send raw POST /api/v1/chat/completions with strict free-model guard."""
    assert_free_model(payload.get("model", ""), free_catalog)
    url = f"{OPENROUTER_BASE}/chat/completions"
    stream = bool(payload.get("stream", False))
    hdrs = _auth_headers(api_key, {"Content-Type": "application/json"})
    body_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body_bytes, headers=hdrs, method="POST")
    t0 = time.monotonic()

    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        try:
            err_parsed = json.loads(err_body)
        except json.JSONDecodeError:
            err_parsed = err_body
        return {
            "http_status": e.code,
            "headers": _select_interesting_headers(dict(e.headers)),
            "elapsed_s": round(time.monotonic() - t0, 3),
            "error": redact_dict(err_parsed),
        }

    sel_hdrs = _select_interesting_headers(dict(resp.headers))
    if not stream:
        raw = resp.read().decode("utf-8", errors="replace")
        resp.close()
        parsed = json.loads(raw)
        return {
            "http_status": resp.status,
            "headers": sel_hdrs,
            "elapsed_s": round(time.monotonic() - t0, 3),
            "id": parsed.get("id"),
            "model": parsed.get("model"),
            "provider": parsed.get("provider"),
            "usage": parsed.get("usage"),
            "choices_summary": [
                {
                    "finish_reason": c.get("finish_reason"),
                    "native_finish_reason": c.get("native_finish_reason"),
                    "content_len": len((c.get("message") or {}).get("content") or ""),
                    "content_preview": ((c.get("message") or {}).get("content") or "")[:160],
                    "reasoning_len": len((c.get("message") or {}).get("reasoning") or ""),
                    "has_reasoning_details": bool((c.get("message") or {}).get("reasoning_details")),
                }
                for c in (parsed.get("choices") or [])
            ],
            "raw_top_keys": sorted(parsed.keys()),
        }

    # Streaming SSE handling
    gen_id = None
    resp_model = None
    resp_provider = None
    total_sse_events = 0
    comment_lines = 0
    content_chunks = 0
    reasoning_chunks = 0
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    usage_events: list[dict[str, Any]] = []
    finish_reasons: list[dict[str, Any]] = []
    aborted = False
    done_seen = False

    try:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            if line.startswith(":"):
                comment_lines += 1
                continue
            if not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                done_seen = True
                break
            total_sse_events += 1
            try:
                ev = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            if gen_id is None and ev.get("id"):
                gen_id = ev["id"]
            if resp_model is None and ev.get("model"):
                resp_model = ev["model"]
            if resp_provider is None and ev.get("provider"):
                resp_provider = ev["provider"]

            for c in (ev.get("choices") or []):
                delta = c.get("delta") or {}
                if delta.get("content"):
                    content_chunks += 1
                    content_parts.append(delta["content"])
                if delta.get("reasoning"):
                    reasoning_chunks += 1
                    reasoning_parts.append(delta["reasoning"])
                if c.get("finish_reason") is not None:
                    finish_reasons.append({
                        "event_idx": total_sse_events,
                        "finish_reason": c.get("finish_reason"),
                        "native_finish_reason": c.get("native_finish_reason"),
                    })

            if ev.get("usage") is not None:
                usage_events.append({
                    "event_idx": total_sse_events,
                    "choices_len": len(ev.get("choices") or []),
                    "usage": ev["usage"],
                })

            if abort_after_content_chunks is not None and content_chunks >= abort_after_content_chunks:
                aborted = True
                break
    finally:
        resp.close()

    content_text = "".join(content_parts)
    reasoning_text = "".join(reasoning_parts)
    return {
        "http_status": resp.status,
        "headers": sel_hdrs,
        "elapsed_s": round(time.monotonic() - t0, 3),
        "id": gen_id,
        "model": resp_model,
        "provider": resp_provider,
        "stream_stats": {
            "total_sse_events": total_sse_events,
            "comment_lines": comment_lines,
            "content_chunks": content_chunks,
            "reasoning_chunks": reasoning_chunks,
            "content_len": len(content_text),
            "content_preview": content_text[:160],
            "reasoning_len": len(reasoning_text),
            "finish_reasons": finish_reasons,
            "usage_events_count": len(usage_events),
            "done_seen": done_seen,
            "aborted_early": aborted,
        },
        "usage_events": usage_events,
        "usage": usage_events[-1]["usage"] if usage_events else None,
    }


def responses_raw(
    payload: dict[str, Any],
    api_key: str,
    free_catalog: dict[str, dict[str, Any]],
    timeout: int = 90,
) -> dict[str, Any]:
    """Send raw POST /api/v1/responses with strict free-model guard."""
    assert_free_model(payload.get("model", ""), free_catalog)
    url = f"{OPENROUTER_BASE}/responses"
    hdrs = _auth_headers(api_key, {"Content-Type": "application/json"})
    body_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body_bytes, headers=hdrs, method="POST")
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw)
            return {
                "http_status": resp.status,
                "headers": _select_interesting_headers(dict(resp.headers)),
                "elapsed_s": round(time.monotonic() - t0, 3),
                "id": parsed.get("id"),
                "model": parsed.get("model"),
                "status": parsed.get("status"),
                "usage": parsed.get("usage"),
                "output_types": [o.get("type") for o in (parsed.get("output") or [])],
                "raw_top_keys": sorted(parsed.keys()),
            }
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        try:
            err_parsed = json.loads(err_body)
        except json.JSONDecodeError:
            err_parsed = err_body
        return {
            "http_status": e.code,
            "headers": _select_interesting_headers(dict(e.headers)),
            "elapsed_s": round(time.monotonic() - t0, 3),
            "error": redact_dict(err_parsed),
        }
