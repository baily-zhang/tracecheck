"""Isolated worker that runs tracecheck scenarios under Logfire or Traceloop SDK.

Reuses tracecheck's existing call_* functions and case definitions from the repo
root without modifying any existing file.
"""

from __future__ import annotations

import gc
import importlib.metadata
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

# Allow importing run_case from tracecheck repo root
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def safe_json(val: Any) -> Any:
    if isinstance(val, (str, int, float, bool)) or val is None:
        return val
    if isinstance(val, (list, tuple)):
        return [safe_json(x) for x in val]
    if isinstance(val, dict):
        return {str(k): safe_json(v) for k, v in val.items()}
    return repr(val)


def pkg_versions() -> dict[str, str]:
    pkgs = [
        "logfire",
        "logfire-sdk",
        "traceloop-sdk",
        "anthropic",
        "openai",
        "google-genai",
        "opentelemetry-api",
        "opentelemetry-sdk",
        "opentelemetry-instrumentation-anthropic",
        "opentelemetry-instrumentation-openai",
        "opentelemetry-instrumentation-google-generativeai",
        "opentelemetry-instrumentation-google-genai",
        "opentelemetry-util-genai",
    ]
    out: dict[str, str] = {}
    for p in pkgs:
        try:
            out[p] = importlib.metadata.version(p)
        except importlib.metadata.PackageNotFoundError:
            pass
    return out


def setup_stack(stack_name: str, provider_kind: str):
    """Initialize Logfire or Traceloop SDK and return (exporter, flush_fn, shutdown_fn, init_error)."""
    from opentelemetry import trace
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    init_error: str | None = None

    if stack_name.startswith("logfire_"):
        import logfire

        logfire.configure(
            send_to_logfire=False,
            console=False,
            metrics=False,
            additional_span_processors=[SimpleSpanProcessor(exporter)],
        )
        try:
            if provider_kind == "anthropic":
                suppress = stack_name.endswith("_suppress")
                version = 1 if stack_name.endswith("_v1") else 2
                logfire.instrument_anthropic(
                    suppress_other_instrumentation=suppress,
                    version=version,
                )
            elif provider_kind == "openai":
                version = 1 if stack_name.endswith("_v1") else 2
                logfire.instrument_openai(version=version)
            elif provider_kind == "gemini":
                logfire.instrument_google_genai()
            else:
                raise ValueError(f"Unknown provider: {provider_kind}")
        except Exception as e:
            init_error = f"{type(e).__name__}: {e}"

        def flush_fn():
            logfire.force_flush()

        def shutdown_fn():
            logfire.shutdown()

        return exporter, flush_fn, shutdown_fn, init_error

    if stack_name.startswith("traceloop_"):
        from traceloop.sdk import Traceloop

        try:
            Traceloop.init(
                app_name="tracecheck-traceloop",
                exporter=exporter,
                disable_batch=True,
                telemetry_enabled=False,
            )
        except Exception as e:
            init_error = f"{type(e).__name__}: {e}"

        def flush_fn():
            tp = trace.get_tracer_provider()
            if hasattr(tp, "force_flush"):
                tp.force_flush()

        def shutdown_fn():
            tp = trace.get_tracer_provider()
            if hasattr(tp, "shutdown"):
                tp.shutdown()

        return exporter, flush_fn, shutdown_fn, init_error

    raise ValueError(f"Unknown stack: {stack_name}")


def serialize_span(s) -> dict[str, Any]:
    raw_attrs = dict(s.attributes or {})
    # Keep full token/usage/gen_ai/llm/anthropic/logfire/request/response attrs;
    # trim only huge prompt text blobs (> 2000 chars) into preview + length so JSON stays readable.
    attrs: dict[str, Any] = {}
    for k, v in raw_attrs.items():
        sv = safe_json(v)
        if isinstance(sv, str) and len(sv) > 2000:
            attrs[k] = sv[:300] + f"... <truncated len={len(sv)}>"
        else:
            attrs[k] = sv

    events = [
        {
            "name": ev.name,
            "attributes": {
                k: (str(v)[:300] + f"... <len={len(str(v))}>" if len(str(v)) > 1000 else safe_json(v))
                for k, v in (ev.attributes or {}).items()
            },
        }
        for ev in (s.events or [])
    ]

    return {
        "name": s.name,
        "id": format(s.context.span_id, "016x"),
        "parent": format(s.parent.span_id, "016x") if s.parent else None,
        "trace": format(s.context.trace_id, "032x"),
        "scope": s.instrumentation_scope.name if s.instrumentation_scope else None,
        "scope_version": s.instrumentation_scope.version if s.instrumentation_scope else None,
        "kind": s.kind.name if s.kind else None,
        "status": s.status.status_code.name if s.status else None,
        "status_desc": s.status.description if s.status else None,
        "attributes": attrs,
        "token_attributes": {
            k: safe_json(v)
            for k, v in raw_attrs.items()
            if any(tok in k.lower() for tok in ("token", "usage", "cost", "reasoning", "thinking", "cache"))
        },
        "events": events,
        "attr_bytes": sum(len(str(v)) for v in raw_attrs.values()),
    }


def main() -> None:
    stack_name = sys.argv[1]
    provider_kind = sys.argv[2]  # anthropic | openai | gemini | anthropic_context
    base_url = sys.argv[3]

    actual_provider = "anthropic" if provider_kind == "anthropic_context" else provider_kind
    exporter, flush_fn, shutdown_fn, init_error = setup_stack(stack_name, actual_provider)

    import run_case

    if provider_kind == "anthropic":
        import anthropic

        client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
        cases = run_case.SDK_CASES
    elif provider_kind == "openai":
        cases = run_case.OPENAI_CASES
    elif provider_kind == "gemini":
        cases = run_case.GEMINI_CASES
    elif provider_kind == "anthropic_context":
        # Focus on stream early-break & mid-stream network failure cases (Finding #9 check)
        cases = [c for c in run_case.CONTEXT_CASES if c[0].startswith(("stream_break/", "stream_fail/"))]
    else:
        raise ValueError(f"Unknown provider_kind: {provider_kind}")

    if only := os.environ.get("TRACECHECK_ONLY"):
        cases = [c for c in cases if any(p in c[0] for p in only.split(","))]

    results = []
    for case_id, mode, scenario, delta_style in cases:
        exporter.clear()
        headers = {"x-tracecheck-scenario": scenario} if isinstance(scenario, str) else {}
        if isinstance(delta_style, str):
            headers["x-tracecheck-delta-style"] = delta_style
        error = None
        try:
            if provider_kind == "anthropic":
                run_case.call_sdk(
                    client,
                    mode,
                    headers,
                    thinking=(scenario == "thinking"),
                    ttl="1h" if scenario.startswith("cache_write_") else None,
                )
            elif provider_kind == "openai":
                run_case.call_openai(base_url, mode, headers)
            elif provider_kind == "gemini":
                run_case.call_gemini(base_url, mode, headers)
            elif provider_kind == "anthropic_context":
                run_case.call_context(base_url, mode, scenario, delta_style)
        except Exception as e:
            error = f"{type(e).__name__}: {e}"

        if provider_kind == "anthropic_context":
            gc.collect()
            time.sleep(0.3)

        flush_fn()
        spans = [serialize_span(s) for s in exporter.get_finished_spans()]
        results.append(
            {
                "case": case_id,
                "scenario": scenario,
                "error": error,
                "spans": spans,
            }
        )

    shutdown_fn()
    payload = {
        "stack": stack_name,
        "provider": provider_kind,
        "versions": pkg_versions(),
        "init_error": init_error,
        "env": {
            "ANTHROPIC_OPEN_TELEMETRY": os.environ.get("ANTHROPIC_OPEN_TELEMETRY"),
        },
        "results": results,
    }
    print("TRACECHECK_JSON_START")
    print(json.dumps(payload))


if __name__ == "__main__":
    main()
