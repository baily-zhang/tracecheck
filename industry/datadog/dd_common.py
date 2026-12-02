"""Shared helpers for Datadog LLM Observability (Agent Observability) tracecheck tests.

Loads credentials from ~/.tracecheck-secrets/datadog.env in memory only.
NEVER prints, logs, or writes API keys, application keys, org IDs, or emails.
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/datadog.env")

# Assigned exclusive local port range: 46150-46199
PORT_ANTHROPIC = 46151
PORT_OPENAI = 46152
PORT_GEMINI = 46153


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
    for req in ("DD_API_KEY", "DD_APP_KEY"):
        if req not in env or not env[req]:
            raise RuntimeError(f"Missing {req} in {SECRETS_PATH}")
    env.setdefault("DD_SITE", "datadoghq.com")
    return env


def otlp_traces_url(secrets: dict[str, str] | None = None) -> str:
    s = secrets or load_secrets()
    return f"https://otlp.{s['DD_SITE']}/v1/traces"


def otlp_headers(
    ml_app: str | None = None,
    enable_conversion: bool = True,
    secrets: dict[str, str] | None = None,
) -> dict[str, str]:
    s = secrets or load_secrets()
    hdrs = {
        "dd-api-key": s["DD_API_KEY"],
        "dd-otlp-source": "llmobs",
    }
    if enable_conversion:
        hdrs["DD-LLMObs-Enabled"] = "true"
    if ml_app:
        hdrs["dd-ml-app"] = ml_app
    return hdrs


def llmobs_search_spans(
    *,
    from_ts: str = "now-30m",
    to_ts: str = "now",
    tags: dict[str, str] | None = None,
    span_kind: str | None = None,
    trace_id: str | None = None,
    limit: int = 100,
    cursor: str | None = None,
    secrets: dict[str, str] | None = None,
    timeout: int = 30,
) -> tuple[int, object]:
    """POST /api/v2/llm-obs/v1/spans/events/search"""
    s = secrets or load_secrets()
    url = f"https://api.{s['DD_SITE']}/api/v2/llm-obs/v1/spans/events/search"
    flt: dict[str, object] = {"from": from_ts, "to": to_ts}
    if tags:
        flt["tags"] = tags
    if span_kind:
        flt["span_kind"] = span_kind
    if trace_id:
        flt["trace_id"] = trace_id
    page: dict[str, object] = {"limit": limit}
    if cursor:
        page["cursor"] = cursor
    payload = {
        "data": {
            "type": "spans",
            "attributes": {
                "filter": flt,
                "page": page,
                "sort": "timestamp",
            },
        }
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "DD-API-KEY": s["DD_API_KEY"],
            "DD-APPLICATION-KEY": s["DD_APP_KEY"],
            "Content-Type": "application/vnd.api+json",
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


def llmobs_list_spans(
    *,
    ml_app: str | None = None,
    from_ts: str | None = None,
    to_ts: str | None = None,
    limit: int = 100,
    cursor: str | None = None,
    secrets: dict[str, str] | None = None,
    timeout: int = 30,
) -> tuple[int, object]:
    """GET /api/v2/llm-obs/v1/spans/events"""
    s = secrets or load_secrets()
    params: dict[str, str] = {"page[limit]": str(limit)}
    if ml_app:
        params["filter[tags][ml_app]"] = ml_app
    if from_ts:
        params["filter[from]"] = from_ts
    if to_ts:
        params["filter[to]"] = to_ts
    if cursor:
        params["page[cursor]"] = cursor
    qs = urllib.parse.urlencode(params)
    url = f"https://api.{s['DD_SITE']}/api/v2/llm-obs/v1/spans/events?{qs}"
    req = urllib.request.Request(
        url,
        headers={
            "DD-API-KEY": s["DD_API_KEY"],
            "DD-APPLICATION-KEY": s["DD_APP_KEY"],
            "Accept": "application/json",
        },
        method="GET",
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


def fetch_all_spans(
    *,
    from_ts: str = "now-1h",
    to_ts: str = "now",
    tags: dict[str, str] | None = None,
    secrets: dict[str, str] | None = None,
    max_pages: int = 10,
) -> tuple[int, list[dict]]:
    """Paginate through POST /spans/events/search and return all matching span objects."""
    all_items: list[dict] = []
    cursor = None
    last_st = 0
    for _ in range(max_pages):
        st, data = llmobs_search_spans(
            from_ts=from_ts, to_ts=to_ts, tags=tags, limit=100, cursor=cursor, secrets=secrets
        )
        last_st = st
        if st != 200 or not isinstance(data, dict):
            return st, all_items
        batch = data.get("data") or []
        all_items.extend(batch)
        cursor = ((data.get("meta") or {}).get("page") or {}).get("after")
        if not cursor or not batch:
            break
    return last_st, all_items


def poll_until_spans(
    *,
    tags: dict[str, str],
    min_count: int = 1,
    from_ts: str = "now-15m",
    timeout_s: int = 360,
    interval_s: int = 10,
    secrets: dict[str, str] | None = None,
) -> tuple[float, int, list[dict]]:
    """Poll search API until at least min_count spans appear. Returns (elapsed_s, status, spans)."""
    t0 = time.time()
    deadline = t0 + timeout_s
    last_st = 0
    last_spans: list[dict] = []
    while time.time() < deadline:
        st, spans = fetch_all_spans(from_ts=from_ts, to_ts="now", tags=tags, secrets=secrets)
        last_st = st
        last_spans = spans
        if st == 200 and len(spans) >= min_count:
            return round(time.time() - t0, 2), st, spans
        time.sleep(interval_s)
    return round(time.time() - t0, 2), last_st, last_spans
