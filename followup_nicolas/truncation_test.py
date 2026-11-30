"""Task A: Does OTel attribute truncation break JSON span attributes?

Runs a single large-prompt Anthropic SDK call (matching PAYLOAD_CASES
`payload/text_2m`: ~8.7 KB system prompt + ~2 MB user message, scenario
`cache_read`) against the local `mock_anthropic` server under each
instrumentation stack and three `OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT` settings:
  - unset (no limit)
  - 100000
  - 4096

Captures finished spans with `InMemorySpanExporter`, inspects every attribute
and event on every span, checks length, truncation, `json.loads()` validity
(for attributes whose untruncated value is valid JSON), and whether token
usage attributes survive intact.

Usage:
    python3 followup_nicolas/truncation_test.py
"""

from __future__ import annotations

import importlib
import importlib.metadata
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = Path(__file__).resolve().parent

LONG_SYSTEM = "You are a helpful assistant. " * 300  # 8,700 chars (same as run_case.py)
TEXT_2M_SIZE = 2_000_000
BIG_USER_CONTENT = "lorem ipsum " * (TEXT_2M_SIZE // 12)  # 1,999,992 chars (same as run_case.py)

# Prebuilt venv with OpenLIT + latest SDKs mentioned in the task prompt (optional).
DEFAULT_OPENLIT_LATEST_PYTHON = None  # set TRACECHECK_OPENLIT_PYTHON to a venv with openlit + current SDKs

LIMITS: list[str | None] = [None, "100000", "4096"]

STACK_SPECS: list[dict[str, Any]] = [
    {
        "id": "openllmetry",
        "label": "OpenLLMetry",
        "pkgs": ["anthropic", "opentelemetry-sdk", "opentelemetry-instrumentation-anthropic"],
        "instrumentor_pkg": "opentelemetry-instrumentation-anthropic",
    },
    {
        "id": "openinference",
        "label": "OpenInference",
        "pkgs": ["anthropic", "opentelemetry-sdk", "openinference-instrumentation-anthropic"],
        "instrumentor_pkg": "openinference-instrumentation-anthropic",
    },
    {
        "id": "openlit-latest",
        "label": "OpenLIT (latest SDK venv)",
        "python_env": "TRACECHECK_OPENLIT_PYTHON",
        "default_python": DEFAULT_OPENLIT_LATEST_PYTHON,
        "instrumentor_pkg": "openlit",
    },
    {
        "id": "openlit-default",
        "label": "OpenLIT (default pinned SDK)",
        "pkgs": ["anthropic", "opentelemetry-sdk", "openlit"],
        "instrumentor_pkg": "openlit",
    },
]


def inspect_value(val: Any) -> dict[str, Any]:
    """Summarize an attribute value without dumping megabytes into stdout."""
    info: dict[str, Any] = {"type": type(val).__name__}
    if isinstance(val, str):
        info["len"] = len(val)
        info["head"] = val[:120]
        info["tail"] = val[-120:] if len(val) > 120 else val
        try:
            parsed = json.loads(val)
            info["json_valid"] = True
            info["json_type"] = type(parsed).__name__
            info["json_error"] = None
        except Exception as exc:
            info["json_valid"] = False
            info["json_type"] = None
            info["json_error"] = f"{type(exc).__name__}: {exc}"
        if len(val) <= 300:
            info["value"] = val
    elif isinstance(val, (int, float, bool)):
        info["value"] = val
        info["len"] = len(str(val))
    elif isinstance(val, (tuple, list)):
        info["len"] = len(val)
        info["element_types"] = sorted({type(x).__name__ for x in val})
        info["element_lens"] = [len(x) if isinstance(x, str) else len(str(x)) for x in val[:10]]
        info["total_chars"] = sum(len(x) if isinstance(x, str) else len(str(x)) for x in val)
    else:
        s = str(val)
        info["len"] = len(s)
        info["head"] = s[:120]
    return info


def run_worker(stack_id: str, base_url: str) -> dict[str, Any]:
    """Run inside the isolated stack environment with OTEL_* already configured."""
    from opentelemetry import trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    versions: dict[str, str | None] = {}
    for pkg in [
        "anthropic",
        "opentelemetry-sdk",
        "opentelemetry-instrumentation-anthropic",
        "openinference-instrumentation-anthropic",
        "openlit",
    ]:
        try:
            versions[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            versions[pkg] = None

    exporter = InMemorySpanExporter()
    resource = Resource.create({"service.name": f"tracecheck-trunc-{stack_id}"})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)

    if stack_id == "openllmetry":
        mod = importlib.import_module("opentelemetry.instrumentation.anthropic")
        mod.AnthropicInstrumentor().instrument(tracer_provider=provider)
    elif stack_id == "openinference":
        mod = importlib.import_module("openinference.instrumentation.anthropic")
        mod.AnthropicInstrumentor().instrument(tracer_provider=provider)
    elif stack_id in ("openlit-latest", "openlit-default"):
        import openlit

        openlit.init(disable_metrics=True, disable_events=True, disable_batch=True)
    else:
        raise ValueError(f"Unknown stack_id: {stack_id}")

    import anthropic

    client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
    error = None
    try:
        client.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=200,
            system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": BIG_USER_CONTENT}],
            extra_headers={"x-tracecheck-scenario": "cache_read"},
        )
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"

    provider.force_flush()

    span_limits = getattr(provider, "_span_limits", None)
    max_attr_len = getattr(span_limits, "max_attribute_length", None)

    spans_out = []
    for s in exporter.get_finished_spans():
        attrs = dict(s.attributes or {})
        attrs_info = {k: inspect_value(v) for k, v in attrs.items()}
        token_attrs = {k: v for k, v in attrs.items() if "token" in k}
        events_out = []
        for ev in s.events:
            ev_attrs = dict(ev.attributes or {})
            events_out.append({
                "name": ev.name,
                "attributes": {k: inspect_value(v) for k, v in ev_attrs.items()},
            })
        spans_out.append({
            "name": s.name,
            "scope": s.instrumentation_scope.name if s.instrumentation_scope else None,
            "status": s.status.status_code.name,
            "attr_count": len(attrs),
            "attr_bytes": sum(len(str(v)) for v in attrs.values()),
            "token_attrs": token_attrs,
            "attributes": attrs_info,
            "events": events_out,
        })

    provider.shutdown()
    return {
        "stack": stack_id,
        "env_limit": os.environ.get("OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT"),
        "sdk_max_attribute_length": max_attr_len,
        "versions": {k: v for k, v in versions.items() if v is not None},
        "error": error,
        "spans": spans_out,
    }


def invoke_worker(spec: dict[str, Any], base_url: str, limit: str | None) -> dict[str, Any]:
    env = os.environ.copy()
    env.pop("OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT", None)
    env.pop("OTEL_SPAN_ATTRIBUTE_VALUE_LENGTH_LIMIT", None)
    if limit is not None:
        env["OTEL_ATTRIBUTE_VALUE_LENGTH_LIMIT"] = limit

    script_path = str(Path(__file__).resolve())
    if "python_env" in spec:
        py = os.environ.get(spec["python_env"]) or spec["default_python"]
        if not py or not Path(py).exists():
            return {
                "stack": spec["id"],
                "env_limit": limit,
                "skipped": True,
                "reason": f"Python interpreter not found: {py}",
            }
        cmd = [py, script_path, "--worker", spec["id"], base_url]
    else:
        cmd = ["uv", "run", "-q", "--no-project"]
        for pkg in spec["pkgs"]:
            cmd += ["--with", pkg]
        cmd += ["python", script_path, "--worker", spec["id"], base_url]

    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(REPO_ROOT))
    if proc.returncode != 0:
        raise RuntimeError(
            f"Worker failed for {spec['id']} (limit={limit}):\n"
            f"CMD: {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout[-1500:]}\n"
            f"STDERR:\n{proc.stderr[-1500:]}"
        )
    lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
    return json.loads(lines[-1])


def is_content_attr(key: str) -> bool:
    """Identify attributes that carry prompt / completion / system / payload content."""
    exact = {
        "gen_ai.input.messages",
        "gen_ai.output.messages",
        "gen_ai.system_instructions",
        "gen_ai.prompt",
        "gen_ai.completion",
        "input.value",
        "output.value",
        "llm.invocation_parameters",
    }
    if key in exact:
        return True
    prefixes = (
        "gen_ai.prompt.",
        "gen_ai.completion.",
        "gen_ai.content.",
        "llm.input_messages.",
        "llm.output_messages.",
    )
    return key.startswith(prefixes)


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "--worker":
        result = run_worker(sys.argv[2], sys.argv[3])
        print(json.dumps(result, ensure_ascii=False))
        return

    sys.path.insert(0, str(REPO_ROOT))
    import mock_anthropic

    server = mock_anthropic.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"

    all_runs: dict[str, dict[str, Any]] = {}
    for spec in STACK_SPECS:
        stack_id = spec["id"]
        all_runs[stack_id] = {"label": spec["label"], "runs": {}}
        for limit in LIMITS:
            limit_key = "unset" if limit is None else limit
            res = invoke_worker(spec, base_url, limit)
            all_runs[stack_id]["runs"][limit_key] = res
            if res.get("skipped"):
                print(f"[SKIP] {stack_id} (limit={limit_key}): {res['reason']}")
                break
            print(
                f"[OK]   {stack_id:15s} limit={limit_key:6s} "
                f"sdk_limit={res['sdk_max_attribute_length']} "
                f"spans={len(res['spans'])} versions={res['versions']}"
            )

    raw_path = OUT_DIR / "raw_results_a.json"
    raw_path.write_text(json.dumps(all_runs, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nSaved raw results to {raw_path}")

    # Print quick summary per stack & scope
    for stack_id, sdata in all_runs.items():
        runs = sdata["runs"]
        base = runs.get("unset")
        if not base or base.get("skipped"):
            continue
        print(f"\n=== {sdata['label']} ({stack_id}) ===")
        for span in base["spans"]:
            scope = span["scope"]
            print(f"  Scope: {scope} (span: {span['name']}, attrs={span['attr_count']}, events={len(span['events'])})")
            print(f"  All attr keys: {sorted(span['attributes'].keys())}")
            if span["events"]:
                print(f"  Events: {[e['name'] for e in span['events']]}")
            content_keys = sorted(k for k in span["attributes"] if is_content_attr(k))
            for limit_key in ["unset", "100000", "4096"]:
                run_s = next(
                    (sp for sp in runs[limit_key]["spans"] if sp["scope"] == scope),
                    None,
                )
                if not run_s:
                    continue
                print(f"    limit={limit_key} | token_attrs={run_s['token_attrs']}")
                for k in content_keys:
                    orig = span["attributes"][k]
                    cur = run_s["attributes"].get(k)
                    orig_is_json = orig.get("json_valid") and orig.get("json_type") in ("dict", "list")
                    cur_len = cur.get("len") if cur else None
                    truncated = (cur_len is not None and orig.get("len") is not None and cur_len < orig["len"])
                    if orig_is_json:
                        json_status = "VALID" if cur.get("json_valid") else f"BROKEN ({cur.get('json_error')})"
                    else:
                        json_status = "N/A (plain text)"
                    print(
                        f"      {k}: orig={orig.get('len')} -> cur={cur_len} "
                        f"truncated={truncated} json={json_status}"
                    )


if __name__ == "__main__":
    main()
