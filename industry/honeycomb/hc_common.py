"""Shared helpers for Honeycomb Cloud tracecheck tests.

Loads credentials from ~/.tracecheck-secrets/honeycomb.env in memory only.
NEVER prints, logs, or writes key values, org IDs, or emails anywhere.
"""

from __future__ import annotations

import gzip
import json
import os
import time
from typing import Any

try:
    import requests
    _SessionBase = requests.Session
except ImportError:  # pragma: no cover - stdlib-only host runner
    requests = None  # type: ignore[assignment]
    _SessionBase = object  # type: ignore[assignment]

OTLP_TRACES_URL = "https://api.honeycomb.io/v1/traces"
SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/honeycomb.env")

# Assigned exclusive local port range: 46100-46149
PORT_ANTHROPIC = 46111
PORT_OPENAI = 46112
PORT_GEMINI = 46113

# Safe response headers worth recording (never contains ingest key)
SAFE_RESP_HEADERS = (
    "content-type",
    "content-length",
    "date",
    "x-honeycomb-error",
    "x-ratelimit-limit",
    "x-ratelimit-remaining",
    "x-ratelimit-reset",
    "ratelimit",
    "ratelimit-policy",
    "retry-after",
    "server",
    "via",
    "grpc-status",
    "grpc-message",
)


def load_secrets() -> dict[str, str]:
    """Load honeycomb.env into memory only."""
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
    if "HONEYCOMB_INGEST_KEY_ID" not in env or "HONEYCOMB_INGEST_KEY_SECRET" not in env:
        raise RuntimeError(
            "Missing HONEYCOMB_INGEST_KEY_ID or HONEYCOMB_INGEST_KEY_SECRET in honeycomb.env"
        )
    return env


def otlp_headers(secrets: dict[str, str] | None = None) -> dict[str, str]:
    """Build x-honeycomb-team header from HONEYCOMB_INGEST_KEY_ID and HONEYCOMB_INGEST_KEY_SECRET.

    Honeycomb v2 ingest keys have the form <id><secret>. If HONEYCOMB_INGEST_KEY_SECRET
    already starts with HONEYCOMB_INGEST_KEY_ID (full combined key), use it directly;
    otherwise concatenate ID + SECRET.
    """
    s = secrets or load_secrets()
    key_id = s["HONEYCOMB_INGEST_KEY_ID"]
    key_secret = s["HONEYCOMB_INGEST_KEY_SECRET"]
    team_key = key_secret if key_secret.startswith(key_id) else (key_id + key_secret)
    return {"x-honeycomb-team": team_key}


def decode_otlp_response(content: bytes, content_type: str) -> dict[str, Any]:
    """Decode OTLP ExportTraceServiceResponse (protobuf or JSON) without leaking anything."""
    info: dict[str, Any] = {
        "body_bytes": len(content),
    }
    if not content:
        info["body_text"] = ""
        return info

    ct_low = (content_type or "").lower()
    if "json" in ct_low:
        try:
            text = content.decode("utf-8", errors="replace")
            info["body_text"] = text[:2000]
            info["body_json"] = json.loads(text)
            return info
        except Exception:
            pass

    if "protobuf" in ct_low:
        try:
            from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
                ExportTraceServiceResponse,
            )

            msg = ExportTraceServiceResponse()
            msg.ParseFromString(content)
            ps = msg.partial_success
            info["otlp_response"] = {
                "has_partial_success": msg.HasField("partial_success"),
                "rejected_spans": ps.rejected_spans if msg.HasField("partial_success") else 0,
                "error_message": ps.error_message if msg.HasField("partial_success") else "",
            }
            if len(content) <= 256:
                info["body_hex"] = content.hex()
            return info
        except Exception as e:
            info["protobuf_decode_error"] = f"{type(e).__name__}: {e}"

    text = content.decode("utf-8", errors="replace")
    info["body_text"] = text[:2000]
    if len(content) <= 256:
        info["body_hex"] = content.hex()
    return info


class RecordingSession(_SessionBase):
    """requests.Session subclass that records OTLP ingest HTTP responses (never request auth)."""

    def __init__(self) -> None:
        if requests is None:
            raise RuntimeError("RecordingSession requires requests (run inside a test venv)")
        super().__init__()
        self.records: list[dict[str, Any]] = []

    def send(self, request: Any, **kwargs: Any) -> Any:
        body = request.body
        if isinstance(body, str):
            body_bytes = body.encode("utf-8")
        elif isinstance(body, (bytes, bytearray)):
            body_bytes = bytes(body)
        else:
            body_bytes = b""

        req_ct = request.headers.get("Content-Type", "")
        req_enc = request.headers.get("Content-Encoding", "")
        uncompressed_bytes = len(body_bytes)
        if req_enc.lower() == "gzip" and body_bytes:
            try:
                uncompressed_bytes = len(gzip.decompress(body_bytes))
            except Exception:
                pass

        t0 = time.monotonic()
        resp = super().send(request, **kwargs)
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)

        resp_ct = resp.headers.get("Content-Type", "")
        safe_headers = {
            k.lower(): v
            for k, v in resp.headers.items()
            if k.lower() in SAFE_RESP_HEADERS or k.lower().startswith("x-honeycomb-")
        }
        rec: dict[str, Any] = {
            "url": request.url,
            "method": request.method,
            "request_content_type": req_ct,
            "request_content_encoding": req_enc or "identity",
            "request_wire_bytes": len(body_bytes),
            "request_uncompressed_bytes": uncompressed_bytes,
            "status_code": resp.status_code,
            "reason": resp.reason,
            "latency_ms": elapsed_ms,
            "response_headers": safe_headers,
            **decode_otlp_response(resp.content, resp_ct),
        }
        self.records.append(rec)
        return resp


def is_valid_json(val: Any) -> bool | None:
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not (s.startswith("{") or s.startswith("[")):
        return None
    try:
        json.loads(s)
        return True
    except json.JSONDecodeError:
        return False


def summarize_span(span: Any) -> dict[str, Any]:
    """Capture full sent metadata, token attributes, attribute byte sizes, and content summaries."""
    attrs = dict(span.attributes or {})
    meta_tokens = (
        "token",
        "cost",
        "usage",
        "cache",
        "reasoning",
        "thinking",
        "model",
        "provider",
        "gen_ai.system",
        "gen_ai.operation",
        "gen_ai.response",
        "gen_ai.request",
        "llm.provider",
        "llm.system",
        "llm.model",
        "openinference.span.kind",
        "anthropic.",
        "probe.",
    )
    usage_and_meta: dict[str, Any] = {}
    for k, v in attrs.items():
        if any(tok in k for tok in meta_tokens) and len(str(v)) < 500:
            usage_and_meta[k] = v

    attr_utf8_bytes = {k: len(str(v).encode("utf-8")) for k, v in attrs.items()}

    content_summary: dict[str, Any] = {}
    content_keys = (
        "messages",
        "instructions",
        "input.value",
        "output.value",
        "prompt",
        "completion",
        "probe.ascii",
        "probe.utf8",
        "probe.str",
        "probe.chunk",
    )
    for k, v in attrs.items():
        if isinstance(v, str) and any(c in k for c in content_keys):
            raw_b = v.encode("utf-8")
            content_summary[k] = {
                "utf8_bytes": len(raw_b),
                "chars": len(v),
                "valid_json": is_valid_json(v),
                "head": v[:80],
                "tail": v[-80:],
            }

    return {
        "name": span.name,
        "trace_id": format(span.context.trace_id, "032x"),
        "span_id": format(span.context.span_id, "016x"),
        "parent_span_id": format(span.parent.span_id, "016x") if span.parent else None,
        "scope": span.instrumentation_scope.name if span.instrumentation_scope else None,
        "scope_version": span.instrumentation_scope.version if span.instrumentation_scope else None,
        "status": span.status.status_code.name,
        "usage_and_meta_attrs": usage_and_meta,
        "all_attr_keys": sorted(attrs.keys()),
        "attr_count": len(attrs),
        "attr_utf8_bytes": attr_utf8_bytes,
        "total_attr_bytes": sum(attr_utf8_bytes.values()),
        "max_attr": (
            max(((b, k) for k, b in attr_utf8_bytes.items()), default=(0, None))
        ),
        "content_summary": content_summary,
        "events": [e.name for e in (span.events or [])],
    }
