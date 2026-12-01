"""Test OpenLIT Platform (self-hosted, official docker compose) as an OTLP backend.

Runs Anthropic, OpenAI, and Gemini mock servers on ports 42501-42503, sends spans
via check.run() to OpenLIT Platform OTLP/HTTP (127.0.0.1:42418/v1/traces), and
reads back every stored span from ClickHouse (127.0.0.1:42423) plus verifies
OpenLIT Platform's own HTTP APIs (127.0.0.1:42400).
"""

import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))

import check
import check_gemini
import check_openai
import mock_anthropic
import mock_gemini
import mock_openai

OTLP_HTTP = "http://127.0.0.1:42418/v1/traces"
CH_URL = "http://127.0.0.1:42423/"
CH_AUTH = ("default", "OPENLIT")
OPENLIT_UI = "http://127.0.0.1:42400"

VENV_LATEST = str(OUT_DIR / "_venv_openlit_latest" / "bin" / "python")
VENV_DEFAULT = str(OUT_DIR / "_venv_openlit_default" / "bin" / "python")

ANTHROPIC_CASES = (
    "create/cache_write,"
    "create/cache_read,"
    "create_stream/cumulative,"
    "create_stream/output_only,"
    "create/thinking,"
    "create/cache_write_1h,"
    "create/cache_write_mixed"
)
OPENAI_CASES = (
    "chat/cached,"
    "chat/reasoning,"
    "chat_stream_usage/cached,"
    "chat_stream_no_usage/cached,"
    "responses/cached,"
    "responses/reasoning,"
    "responses_stream/reasoning"
)
GEMINI_CASES = "generate/cached,generate/thinking,stream/thinking"


def ch_query(sql: str) -> list[dict]:
    params = urllib.parse.urlencode({"database": "openlit", "default_format": "JSON"})
    req = urllib.request.Request(
        f"{CH_URL}?{params}",
        data=sql.encode("utf-8"),
        method="POST",
    )
    import base64
    creds = base64.b64encode(f"{CH_AUTH[0]}:{CH_AUTH[1]}".encode()).decode()
    req.add_header("Authorization", f"Basic {creds}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = resp.read().decode("utf-8")
        if not body.strip():
            return []
        return json.loads(body).get("data", [])


def ch_exec(sql: str) -> str:
    params = urllib.parse.urlencode({"database": "openlit"})
    req = urllib.request.Request(
        f"{CH_URL}?{params}",
        data=sql.encode("utf-8"),
        method="POST",
    )
    import base64
    creds = base64.b64encode(f"{CH_AUTH[0]}:{CH_AUTH[1]}".encode()).decode()
    req.add_header("Authorization", f"Basic {creds}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def run_stack(
    label: str,
    base_url: str,
    stack: tuple,
    only: str,
    python_override: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> list[dict]:
    env_backup = dict(os.environ)
    try:
        os.environ["TRACECHECK_OTLP_ENDPOINT"] = OTLP_HTTP
        os.environ["TRACECHECK_ONLY"] = only
        os.environ["TRACECHECK_PROJECT"] = f"openlit-test-{label}"
        if python_override:
            os.environ["TRACECHECK_PYTHON"] = python_override
        else:
            os.environ.pop("TRACECHECK_PYTHON", None)
        if extra_env:
            os.environ.update(extra_env)
        extra_pkgs = [] if python_override else ["opentelemetry-exporter-otlp-proto-http"]
        old_cwd = os.getcwd()
        os.chdir(REPO_ROOT)
        try:
            return check.run(label, base_url, extra_pkgs=extra_pkgs, stack=stack)
        finally:
            os.chdir(old_cwd)
    finally:
        os.environ.clear()
        os.environ.update(env_backup)


def wait_for_traces(trace_ids: set[str], timeout: float = 20.0) -> list[dict]:
    if not trace_ids:
        return []
    quoted = ",".join(f"'{t}'" for t in sorted(trace_ids))
    sql = f"""
    SELECT
        Timestamp,
        TraceId,
        SpanId,
        ParentSpanId,
        SpanName,
        SpanKind,
        ServiceName,
        ScopeName,
        ScopeVersion,
        StatusCode,
        StatusMessage,
        ResourceAttributes,
        SpanAttributes
    FROM openlit.otel_traces
    WHERE TraceId IN ({quoted})
    ORDER BY Timestamp ASC
    """
    deadline = time.time() + timeout
    rows = []
    while time.time() < deadline:
        rows = ch_query(sql)
        found = {r["TraceId"] for r in rows}
        if trace_ids.issubset(found):
            time.sleep(1.0)
            rows = ch_query(sql)
            break
        time.sleep(0.5)
    return rows


def main() -> None:
    # Start mocks on dedicated ports 42501-42503
    srv_a = mock_anthropic.serve(42501)
    srv_o = mock_openai.serve(42502)
    srv_g = mock_gemini.serve(42503)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    url_a = "http://127.0.0.1:42501"
    url_o = "http://127.0.0.1:42502"
    url_g = "http://127.0.0.1:42503"

    # Truncate otel_traces so ClickHouse & UI API reflect only this clean test run
    ch_exec("TRUNCATE TABLE IF EXISTS openlit.otel_traces")
    ch_exec("TRUNCATE TABLE IF EXISTS openlit.otel_traces_trace_id_ts")

    runs = [
        # Anthropic
        ("anthropic", "openlit_latest", url_a, check.STACKS["openlit"], ANTHROPIC_CASES, VENV_LATEST, {}),
        ("anthropic", "openlit_latest_no_sdk_otel", url_a, check.STACKS["openlit"], ANTHROPIC_CASES, VENV_LATEST, {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        ("anthropic", "openlit_default", url_a, check.STACKS["openlit"], ANTHROPIC_CASES, VENV_DEFAULT, {}),
        ("anthropic", "openllmetry", url_a, check.STACKS["openllmetry"], ANTHROPIC_CASES, None, {}),
        ("anthropic", "openllmetry_no_sdk_otel", url_a, check.STACKS["openllmetry"], ANTHROPIC_CASES, None, {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        ("anthropic", "openinference", url_a, check.STACKS["openinference"], ANTHROPIC_CASES, None, {}),
        # OpenAI
        ("openai", "openlit_latest", url_o, check_openai.STACKS["openlit"], OPENAI_CASES, VENV_LATEST, {}),
        ("openai", "openlit_default", url_o, check_openai.STACKS["openlit"], OPENAI_CASES, VENV_DEFAULT, {}),
        ("openai", "openllmetry", url_o, check_openai.STACKS["openllmetry"], OPENAI_CASES, None, {}),
        ("openai", "openinference", url_o, check_openai.STACKS["openinference"], OPENAI_CASES, None, {}),
        # Gemini
        ("gemini", "openlit_latest", url_g, (["openlit"], ["google-genai", "openlit"], "gemini"), GEMINI_CASES, VENV_LATEST, {}),
        ("gemini", "openinference", url_g, check_gemini.STACKS["openinference"], GEMINI_CASES, None, {}),
        ("gemini", "openllmetry", url_g, check_gemini.STACKS["openllmetry"], GEMINI_CASES, None, {}),
    ]

    all_output = []
    for provider, stack_name, base_url, stack_def, only, py_override, extra_env in runs:
        tag = f"{provider}/{stack_name}"
        print(f"Running {tag} ...", flush=True)
        try:
            sent_cases = run_stack(
                tag.replace("/", "_"),
                base_url,
                stack_def,
                only,
                python_override=py_override,
                extra_env=extra_env,
            )
        except Exception as e:
            print(f"  ERROR in {tag}: {e}", flush=True)
            all_output.append({"provider": provider, "stack": stack_name, "error": str(e), "cases": []})
            continue

        all_trace_ids = {
            s["trace"]
            for c in sent_cases
            for s in c["spans"]
            if s.get("trace")
        }
        stored_rows = wait_for_traces(all_trace_ids)
        by_trace: dict[str, list[dict]] = {}
        for r in stored_rows:
            by_trace.setdefault(r["TraceId"], []).append(r)

        cases_out = []
        for c in sent_cases:
            tids = sorted({s["trace"] for s in c["spans"]})
            ch_spans = []
            for tid in tids:
                ch_spans.extend(by_trace.get(tid, []))
            cases_out.append({
                "case": c["case"],
                "scenario": c["scenario"],
                "error": c["error"],
                "sent_spans": c["spans"],
                "stored_spans": ch_spans,
            })
            print(f"  {c['case']}: sent={len(c['spans'])} stored={len(ch_spans)} err={c['error']}", flush=True)

        all_output.append({
            "provider": provider,
            "stack": stack_name,
            "error": None,
            "cases": cases_out,
        })

    out_path = OUT_DIR / "raw_backend.json"
    out_path.write_text(json.dumps(all_output, indent=2, ensure_ascii=False))
    print(f"\nSaved raw results to {out_path}")

    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()


if __name__ == "__main__":
    main()
