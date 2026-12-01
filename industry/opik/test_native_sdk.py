"""Test Opik native Python SDK integrations: track_anthropic, track_openai, track_genai.

Runs each provider in an isolated uv environment with opik==latest (2.3.9),
against tracecheck's mock provider APIs on ports 44221-44223, sending traces
to self-hosted Opik via OPIK_URL_OVERRIDE (without modifying ~/.opik.config).

Usage:
    python3 industry/opik/test_native_sdk.py
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, REPO_ROOT)

import mock_anthropic
import mock_gemini
import mock_openai

OPIK_BASE = os.environ.get("OPIK_BASE", "http://127.0.0.1:44200")
OPIK_API = f"{OPIK_BASE}/api"

PRICES = {
    "anthropic": {
        "input": 3e-6,
        "cache_read": 3e-7,
        "cache_write_5m": 3.75e-6,
        "cache_write_1h": 6e-6,
        "output": 1.5e-5,
    },
    "openai": {"input": 1.25e-6, "cache_read": 1.25e-7, "output": 1e-5},
    "gemini": {"input": 1.25e-6, "cache_read": 1.25e-7, "output": 1e-5},
}

LONG_SYSTEM = "You are a helpful assistant. " * 300


def truth_anthropic(scenario: str) -> float:
    u = mock_anthropic.SCENARIOS[scenario]
    p = PRICES["anthropic"]
    cc = u.get("cache_creation")
    cw_5m = cc.get("ephemeral_5m_input_tokens", 0) if cc else u["cache_creation_input_tokens"]
    cw_1h = cc.get("ephemeral_1h_input_tokens", 0) if cc else 0
    return (
        u["input_tokens"] * p["input"]
        + u["cache_read_input_tokens"] * p["cache_read"]
        + cw_5m * p["cache_write_5m"]
        + cw_1h * p["cache_write_1h"]
        + u["output_tokens"] * p["output"]
    )


def truth_openai(scenario: str, case_id: str) -> float:
    if "no_usage" in case_id:
        return 0.0
    u = mock_openai.SCENARIOS[scenario]
    p = PRICES["openai"]
    return (u["prompt"] - u["cached"]) * p["input"] + u["cached"] * p["cache_read"] + u["completion"] * p["output"]


def truth_gemini(scenario: str) -> float:
    u = mock_gemini.SCENARIOS[scenario]
    p = PRICES["gemini"]
    out = u["candidates"] + u["thoughts"]
    return (u["prompt"] - u["cached"]) * p["input"] + u["cached"] * p["cache_read"] + out * p["output"]


def opik_get(path: str, params: dict) -> dict:
    q = urllib.parse.urlencode(params)
    with urllib.request.urlopen(f"{OPIK_BASE}{path}?{q}", timeout=30) as resp:
        return json.loads(resp.read())


def wait_project(project: str, timeout: float = 12.0) -> tuple[list[dict], list[dict]]:
    deadline = time.time() + timeout
    spans, traces = [], []
    while time.time() < deadline:
        try:
            spans = opik_get("/api/v1/private/spans", {"project_name": project, "size": 50}).get("content", [])
            traces = opik_get("/api/v1/private/traces", {"project_name": project, "size": 50}).get("content", [])
            if spans or traces:
                time.sleep(0.6)
                spans = opik_get("/api/v1/private/spans", {"project_name": project, "size": 50}).get("content", [])
                traces = opik_get("/api/v1/private/traces", {"project_name": project, "size": 50}).get("content", [])
                break
        except Exception:
            pass
        time.sleep(0.4)
    return spans, traces


def slim_span(s: dict) -> dict:
    return {
        "id": s.get("id"),
        "trace_id": s.get("trace_id"),
        "parent_span_id": s.get("parent_span_id"),
        "name": s.get("name"),
        "type": s.get("type"),
        "model": s.get("model"),
        "provider": s.get("provider"),
        "usage": s.get("usage"),
        "total_estimated_cost": s.get("total_estimated_cost"),
        "metadata": s.get("metadata"),
    }


def slim_trace(t: dict) -> dict:
    return {
        "id": t.get("id"),
        "name": t.get("name"),
        "usage": t.get("usage"),
        "total_estimated_cost": t.get("total_estimated_cost"),
        "span_count": t.get("span_count"),
        "llm_span_count": t.get("llm_span_count"),
        "providers": t.get("providers"),
    }


# ---------------- Worker mode (runs inside uv env with opik + provider SDK) ----------------

def worker_anthropic(base_url: str, run_id: str, with_otel: bool) -> list[dict]:
    import anthropic
    import opik
    from opik.integrations.anthropic import track_anthropic

    cases = [
        ("create/cache_write", "create", "cache_write", None),
        ("create/cache_read", "create", "cache_read", None),
        ("create_stream/cumulative", "create_stream", "cache_read", "cumulative"),
        ("stream_helper/cumulative", "stream_helper", "cache_read", "cumulative"),
        ("create/thinking", "create", "thinking", None),
        ("create_stream/thinking", "create_stream", "thinking", "output_only"),
        ("create/cache_write_1h", "create", "cache_write_1h", None),
        ("create/cache_write_mixed", "create", "cache_write_mixed", None),
        ("create_stream/cache_write_1h", "create_stream", "cache_write_1h", "cumulative"),
    ]
    provider = None
    shared_otel_project = f"sdk-anthropic-otel-{run_id}"
    if with_otel:
        # Simulate user who ALSO has a global OTel TracerProvider exporting to Opik
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor

        os.environ["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = f"projectName={shared_otel_project}"
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(
            OTLPSpanExporter(endpoint=f"{OPIK_API}/v1/private/otel/v1/traces")
        ))
        trace.set_tracer_provider(provider)
        cases = [
            ("create/cache_write", "create", "cache_write", None),
        ]

    out = []
    for case_id, mode, scenario, delta_style in cases:
        project = shared_otel_project if with_otel else f"sdk-anthropic-native-{case_id.replace('/', '-')}-{run_id}"

        client = track_anthropic(
            anthropic.Anthropic(api_key="test-key", base_url=base_url),
            project_name=project,
        )
        headers = {"x-tracecheck-scenario": scenario}
        if delta_style:
            headers["x-tracecheck-delta-style"] = delta_style
        thinking = scenario == "thinking"
        ttl = "1h" if scenario.startswith("cache_write_") else None
        cache_control = {"type": "ephemeral", **({"ttl": ttl} if ttl else {})}
        kwargs = dict(
            **({"thinking": {"type": "enabled", "budget_tokens": 1024}} if thinking else {}),
            model="claude-sonnet-4-5",
            max_tokens=2000 if thinking else 200,
            system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": cache_control}],
            messages=[{"role": "user", "content": "hi"}],
            extra_headers=headers,
        )
        err = None
        try:
            if mode == "create":
                client.messages.create(**kwargs)
            elif mode == "create_stream":
                for _ in client.messages.create(stream=True, **kwargs):
                    pass
            elif mode == "stream_helper":
                with client.messages.stream(**kwargs) as st:
                    for _ in st.text_stream:
                        pass
                    st.get_final_message()
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        opik.flush_tracker()
        if provider is not None:
            provider.force_flush()
            provider.shutdown()
        out.append({"provider": "anthropic", "integration": f"track_anthropic{'+otel' if with_otel else ''}",
                    "case": case_id, "scenario": scenario, "project": project, "error": err,
                    "versions": {"opik": opik.__version__, "anthropic": anthropic.__version__}})
    return out


def worker_openai(base_url: str, run_id: str) -> list[dict]:
    import openai
    import opik
    from opik.integrations.openai import track_openai

    cases = [
        ("chat/cached", "chat", "cached"),
        ("chat/reasoning", "chat", "reasoning"),
        ("chat_stream_usage/cached", "chat_stream_usage", "cached"),
        ("chat_stream_usage/reasoning", "chat_stream_usage", "reasoning"),
        ("chat_stream_no_usage/cached", "chat_stream", "cached"),
        ("responses/cached", "responses", "cached"),
        ("responses/reasoning", "responses", "reasoning"),
        ("responses_stream/cached", "responses_stream", "cached"),
        ("responses_stream/reasoning", "responses_stream", "reasoning"),
    ]
    out = []
    for case_id, mode, scenario in cases:
        project = f"sdk-openai-{case_id.replace('/', '-')}-{run_id}"
        client = track_openai(
            openai.OpenAI(api_key="test-key", base_url=base_url),
            project_name=project,
        )
        headers = {"x-tracecheck-scenario": scenario}
        msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]
        err = None
        try:
            if mode == "chat":
                client.chat.completions.create(model="gpt-5", messages=msgs, extra_headers=headers)
            elif mode == "chat_stream":
                for _ in client.chat.completions.create(model="gpt-5", messages=msgs, stream=True, extra_headers=headers):
                    pass
            elif mode == "chat_stream_usage":
                for _ in client.chat.completions.create(
                    model="gpt-5", messages=msgs, stream=True,
                    stream_options={"include_usage": True}, extra_headers=headers
                ):
                    pass
            elif mode == "responses":
                client.responses.create(model="gpt-5", input="hi", instructions=LONG_SYSTEM, extra_headers=headers)
            elif mode == "responses_stream":
                for _ in client.responses.create(
                    model="gpt-5", input="hi", instructions=LONG_SYSTEM, stream=True, extra_headers=headers
                ):
                    pass
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        opik.flush_tracker()
        out.append({"provider": "openai", "integration": "track_openai",
                    "case": case_id, "scenario": scenario, "project": project, "error": err,
                    "versions": {"opik": opik.__version__, "openai": openai.__version__}})
    return out


def worker_gemini(base_url: str, run_id: str) -> list[dict]:
    from google import genai
    from google.genai import types
    import opik
    from opik.integrations.genai import track_genai

    cases = [
        ("generate/cached", "generate", "cached"),
        ("generate/thinking", "generate", "thinking"),
        ("stream/cached", "stream", "cached"),
        ("stream/thinking", "stream", "thinking"),
    ]
    out = []
    for case_id, mode, scenario in cases:
        project = f"sdk-gemini-{case_id.replace('/', '-')}-{run_id}"
        headers = {"x-tracecheck-scenario": scenario}
        raw_client = genai.Client(
            api_key="test-key",
            http_options=types.HttpOptions(base_url=base_url, headers=headers),
        )
        client = track_genai(raw_client, project_name=project)
        err = None
        try:
            if mode == "generate":
                client.models.generate_content(model="gemini-2.5-pro", contents="hi")
            elif mode == "stream":
                for _ in client.models.generate_content_stream(model="gemini-2.5-pro", contents="hi"):
                    pass
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        opik.flush_tracker()
        out.append({"provider": "gemini", "integration": "track_genai",
                    "case": case_id, "scenario": scenario, "project": project, "error": err,
                    "versions": {"opik": opik.__version__}})
    return out


def run_worker_subproc(kind: str, base_url: str, run_id: str, extra_pkgs: list[str]) -> list[dict]:
    env = os.environ.copy()
    env["OPIK_URL_OVERRIDE"] = OPIK_API
    env["OPIK_TRACK_DISABLE"] = "false"
    cmd = ["uv", "run", "-q", "--no-project", "--with", "opik"]
    for p in extra_pkgs:
        cmd += ["--with", p]
    cmd += ["python", os.path.abspath(__file__), "--worker", kind, base_url, run_id]
    p = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise RuntimeError(f"worker {kind} failed:\nSTDOUT:\n{p.stdout[-1500:]}\nSTDERR:\n{p.stderr[-1500:]}")
    return json.loads(p.stdout.strip().splitlines()[-1])


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "--worker":
        kind, base_url, run_id = sys.argv[2], sys.argv[3], sys.argv[4]
        if kind == "anthropic":
            res = worker_anthropic(base_url, run_id, with_otel=False)
        elif kind == "anthropic_otel":
            res = worker_anthropic(base_url, run_id, with_otel=True)
        elif kind == "openai":
            res = worker_openai(base_url, run_id)
        elif kind == "gemini":
            res = worker_gemini(base_url, run_id)
        else:
            raise ValueError(kind)
        print(json.dumps(res))
        return

    srv_a = mock_anthropic.serve(44221)
    srv_o = mock_openai.serve(44222)
    srv_g = mock_gemini.serve(44223)
    for s in (srv_a, srv_o, srv_g):
        threading.Thread(target=s.serve_forever, daemon=True).start()

    run_id = time.strftime("%H%M%S")
    entries = []
    for kind, url, pkgs in [
        ("anthropic", "http://127.0.0.1:44221", ["anthropic"]),
        ("anthropic_otel", "http://127.0.0.1:44221", ["anthropic", "opentelemetry-sdk", "opentelemetry-exporter-otlp-proto-http"]),
        ("openai", "http://127.0.0.1:44222", ["openai"]),
        ("gemini", "http://127.0.0.1:44223", ["google-genai"]),
    ]:
        print(f"[RUN] native SDK worker: {kind} ...", flush=True)
        entries.extend(run_worker_subproc(kind, url, run_id, pkgs))

    # Query back from Opik
    results = []
    print("\n| integration | case | spans/traces | model / provider | stored usage | stored cost | truth cost | ratio | error |")
    print("|---|---|---|---|---|---|---|---|---|")
    for e in entries:
        spans, traces = wait_project(e["project"])
        sl_spans = [slim_span(s) for s in spans]
        sl_traces = [slim_trace(t) for t in traces]
        if e["provider"] == "anthropic":
            tc = truth_anthropic(e["scenario"])
        elif e["provider"] == "openai":
            tc = truth_openai(e["scenario"], e["case"])
        else:
            tc = truth_gemini(e["scenario"])

        total_cost = sum((s.get("total_estimated_cost") or 0.0) for s in sl_spans)
        trace_cost = sum((t.get("total_estimated_cost") or 0.0) for t in sl_traces)
        # Some integrations log usage on trace rather than span, or on span; capture both!
        effective_cost = total_cost if sl_spans else trace_cost
        models = ",".join(sorted({str(s.get("model")) for s in sl_spans})) or "-"
        provs = ",".join(sorted({str(s.get("provider")) for s in sl_spans})) or ",".join(sorted({str(t.get("providers")) for t in sl_traces}))
        usages = [s.get("usage") for s in sl_spans] if sl_spans else [t.get("usage") for t in sl_traces]
        ratio = f"{effective_cost / tc:.3f}x" if tc > 0 else ("0" if effective_cost == 0 else f"${effective_cost}")

        e["truth_cost"] = tc
        e["stored_spans"] = sl_spans
        e["stored_traces"] = sl_traces
        e["span_cost_sum"] = total_cost
        e["trace_cost_sum"] = trace_cost
        results.append(e)

        print(
            f"| {e['integration']} | {e['case']} | {len(sl_spans)}/{len(sl_traces)} | "
            f"{models} / {provs} | `{json.dumps(usages)}` | ${effective_cost:.7f} (trace:${trace_cost:.7f}) | "
            f"${tc:.7f} | {ratio} | {e['error'] or ''} |"
        )

    out_path = os.path.join(os.path.dirname(__file__), "raw_native_sdk.json")
    with open(out_path, "w") as f:
        json.dump(results, f, indent=2)
    print(f"\nSaved raw results to {out_path}")


if __name__ == "__main__":
    main()
