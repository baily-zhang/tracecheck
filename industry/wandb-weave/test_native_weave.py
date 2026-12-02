"""Path (a): Test native W&B Weave Python SDK auto-patching against local mocks.

Runs Anthropic, OpenAI (Chat Completions + Responses), and Gemini (google-genai)
scenarios against tracecheck's local mocks, reads back stored calls with
`include_costs=True` and `include_storage_size=True`, and inspects Weave's
server-side price table.

Usage:
  /tmp/ind-wandb-weave-native-venv/bin/python industry/wandb-weave/test_native_weave.py
"""

from __future__ import annotations

import contextlib
import importlib.metadata
import io
import json
import os
import sys
import threading
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
for p in (HERE, REPO):
    if p not in sys.path:
        sys.path.insert(0, p)

import mock_anthropic
import mock_gemini
import mock_openai
import weave_common

LONG_SYSTEM = "You are a helpful assistant. " * 300
RUN_ID = f"native-{time.strftime('%m%d%H%M%S')}"

ANTHROPIC_CASES = [
    ("create/cache_write", "create", "cache_write", None),
    ("create/cache_read", "create", "cache_read", None),
    ("create_stream/cumulative", "create_stream", "cache_read", "cumulative"),
    ("stream_helper/cumulative", "stream_helper", "cache_read", "cumulative"),
    ("create/thinking", "create", "thinking", None),
    ("create/cache_write_1h", "create", "cache_write_1h", None),
    ("create/cache_write_mixed", "create", "cache_write_mixed", None),
]

OPENAI_CASES = [
    ("chat/cached", "chat", "cached"),
    ("chat/reasoning", "chat", "reasoning"),
    ("chat_stream_no_usage/cached", "chat_stream_no_usage", "cached"),
    ("chat_stream_usage/cached", "chat_stream_usage", "cached"),
    ("responses/cached", "responses", "cached"),
    ("responses/reasoning", "responses", "reasoning"),
]

GEMINI_CASES = [
    ("generate/thinking", "generate", "thinking"),
    ("generate/cached", "generate", "cached"),
    ("stream/thinking", "stream", "thinking"),
]


def run_anthropic(base_url: str, mode: str, scenario: str, delta_style: str | None) -> None:
    import anthropic

    client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
    headers = {"x-tracecheck-scenario": scenario}
    if delta_style:
        headers["x-tracecheck-delta-style"] = delta_style
    thinking = scenario == "thinking"
    ttl = "1h" if scenario.startswith("cache_write_") else None
    extra = {"thinking": {"type": "enabled", "budget_tokens": 1024}} if thinking else {}
    cache_control = {"type": "ephemeral", **({"ttl": ttl} if ttl else {})}
    kwargs = dict(
        **extra,
        model="claude-sonnet-4-5",
        max_tokens=2000 if thinking else 200,
        system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": cache_control}],
        messages=[{"role": "user", "content": "hi"}],
        extra_headers=headers,
    )
    if mode == "create":
        client.messages.create(**kwargs)
    elif mode == "create_stream":
        for _ in client.messages.create(stream=True, **kwargs):
            pass
    elif mode == "stream_helper":
        with client.messages.stream(**kwargs) as stream:
            for _ in stream.text_stream:
                pass
            stream.get_final_message()


def run_openai(base_url: str, mode: str, scenario: str) -> None:
    import openai

    client = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")
    headers = {"x-tracecheck-scenario": scenario}
    msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]
    kw = dict(model="gpt-5", extra_headers=headers)
    if mode == "chat":
        client.chat.completions.create(messages=msgs, **kw)
    elif mode == "chat_stream_usage":
        for _ in client.chat.completions.create(
            messages=msgs, stream=True, stream_options={"include_usage": True}, **kw
        ):
            pass
    elif mode == "chat_stream_no_usage":
        for _ in client.chat.completions.create(messages=msgs, stream=True, **kw):
            pass
    elif mode == "responses":
        client.responses.create(instructions=LONG_SYSTEM, input="hi", **kw)


def run_gemini(base_url: str, mode: str, scenario: str) -> None:
    from google import genai
    from google.genai import types

    headers = {"x-tracecheck-scenario": scenario}
    client = genai.Client(
        api_key="test-key",
        http_options=types.HttpOptions(base_url=base_url, headers=headers),
    )
    config = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
    if mode == "generate":
        client.models.generate_content(model="gemini-2.5-pro", contents="hi", config=config)
    elif mode == "stream":
        for _ in client.models.generate_content_stream(model="gemini-2.5-pro", contents="hi", config=config):
            pass


def main() -> None:
    secrets = weave_common.load_secrets()
    os.environ["WANDB_API_KEY"] = secrets["WANDB_API_KEY"]
    os.environ["WEAVE_PRINT_CALL_LINK"] = "false"

    import weave

    versions = {
        pkg: importlib.metadata.version(pkg)
        for pkg in ("weave", "anthropic", "openai", "google-genai", "opentelemetry-sdk")
    }
    print("Package versions:", json.dumps(versions), flush=True)

    srv_a = mock_anthropic.serve(weave_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(weave_common.PORT_OPENAI)
    srv_g = mock_gemini.serve(weave_common.PORT_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    url_a = f"http://127.0.0.1:{weave_common.PORT_ANTHROPIC}"
    url_o = f"http://127.0.0.1:{weave_common.PORT_OPENAI}"
    url_g = f"http://127.0.0.1:{weave_common.PORT_GEMINI}"

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        client = weave.init(weave_common.project_id(secrets))
    init_banner = weave_common.sanitize(buf.getvalue(), secrets)
    print("weave.init banner (sanitized):", init_banner.strip(), flush=True)

    sent_log: list[dict[str, Any]] = []

    def exec_case(provider: str, case_id: str, fn) -> None:
        err = None
        t0 = time.time()
        try:
            with weave.attributes({
                "tc_run": RUN_ID,
                "tc_path": "native",
                "tc_provider": provider,
                "tc_case": case_id,
            }):
                fn()
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        sent_log.append({
            "provider": provider,
            "case_id": case_id,
            "elapsed_s": round(time.time() - t0, 3),
            "error": err,
        })
        print(f"RUN native {provider:9s} {case_id:28s} err={err}", flush=True)

    for case_id, mode, scenario, delta_style in ANTHROPIC_CASES:
        exec_case("anthropic", case_id, lambda m=mode, s=scenario, d=delta_style: run_anthropic(url_a, m, s, d))

    for case_id, mode, scenario in OPENAI_CASES:
        exec_case("openai", case_id, lambda m=mode, s=scenario: run_openai(url_o, m, s))

    for case_id, mode, scenario in GEMINI_CASES:
        exec_case("gemini", case_id, lambda m=mode, s=scenario: run_gemini(url_g, m, s))

    # Flush all buffered calls to Weave trace server
    client.flush()
    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()

    print("Waiting 8s for Weave server ingestion & cost enrichment...", flush=True)
    time.sleep(8)

    # Read back via HTTP /calls/stream_query with include_costs=True
    st, rows = weave_common.query_calls_http(secrets=secrets, limit=200, include_costs=True, include_storage_size=True)
    print(f"HTTP /calls/stream_query status={st}, total_rows={len(rows) if isinstance(rows, list) else 'ERR'}", flush=True)

    matched_calls = []
    if isinstance(rows, list):
        for r in rows:
            attrs = r.get("attributes") or {}
            if attrs.get("tc_run") == RUN_ID:
                matched_calls.append(r)

    # Also read back via weave Python SDK client.get_calls(include_costs=True) for cross-check
    sdk_calls_summary = []
    try:
        for c in client.get_calls(include_costs=True, include_storage_size=True, limit=50):
            attrs = dict(c.attributes or {})
            if attrs.get("tc_run") == RUN_ID:
                sdk_calls_summary.append({
                    "id": c.id,
                    "trace_id": c.trace_id,
                    "parent_id": c.parent_id,
                    "op_name": c.op_name,
                    "tc_provider": attrs.get("tc_provider"),
                    "tc_case": attrs.get("tc_case"),
                    "summary": dict(c.summary or {}),
                    "storage_size_bytes": getattr(c, "storage_size_bytes", None),
                })
    except Exception as e:
        sdk_calls_summary = [{"sdk_read_error": f"{type(e).__name__}: {e}"}]

    # Query Weave server's built-in cost table for the models used
    st_c, cost_rows = weave_common.query_costs_http(
        ["claude-sonnet-4-5", "claude-sonnet-4-5-20250929", "gpt-5", "gemini-2.5-pro"],
        secrets=secrets,
    )
    print(f"HTTP /cost/query status={st_c}", flush=True)

    # Trim large prompt payloads in saved JSON while preserving full summary/usage/costs/attributes
    slim_calls = []
    for r in matched_calls:
        slim_calls.append({
            "id": r.get("id"),
            "trace_id": r.get("trace_id"),
            "parent_id": r.get("parent_id"),
            "op_name": r.get("op_name"),
            "display_name": r.get("display_name"),
            "attributes": r.get("attributes"),
            "summary": r.get("summary"),
            "exception": r.get("exception"),
            "storage_size_bytes": r.get("storage_size_bytes"),
            "output_keys": list((r.get("output") or {}).keys()) if isinstance(r.get("output"), dict) else type(r.get("output")).__name__,
            "output_usage": (r.get("output") or {}).get("usage") if isinstance(r.get("output"), dict) else None,
            "output_usage_metadata": (r.get("output") or {}).get("usage_metadata") if isinstance(r.get("output"), dict) else None,
        })

    out = weave_common.sanitize({
        "run_id": RUN_ID,
        "versions": versions,
        "sent_log": sent_log,
        "http_calls_status": st,
        "matched_calls_count": len(slim_calls),
        "matched_calls": slim_calls,
        "sdk_calls_count": len(sdk_calls_summary),
        "sdk_calls": sdk_calls_summary,
        "cost_table_status": st_c,
        "cost_table": cost_rows,
    }, secrets)

    out_path = os.path.join(HERE, "raw_native_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, default=str)

    print(f"\nSaved {out_path} ({len(slim_calls)} matched HTTP calls, {len(sdk_calls_summary)} SDK calls)")
    print("\n--- Quick Summary ---")
    for c in slim_calls:
        a = c.get("attributes") or {}
        s = c.get("summary") or {}
        print(
            f"{a.get('tc_provider'):9s} | {a.get('tc_case'):28s} | op={str(c.get('op_name')).split('/')[-1]:35s} "
            f"| usage={json.dumps(s.get('usage'))} | costs={json.dumps((s.get('weave') or {}).get('costs'))}"
        )

    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2), contextlib.redirect_stderr(buf2):
        weave.finish()


if __name__ == "__main__":
    main()
