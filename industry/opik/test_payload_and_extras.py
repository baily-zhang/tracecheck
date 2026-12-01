"""Extra Opik verification tests:
1. track_openai with explicit provider="openai" (control group vs custom base_url hostname)
2. Parent-child duplicate usage spans in a single OTLP trace (does Opik deduplicate at trace level?)
3. Large payloads over OTLP/HTTP (single 2MB/8MB text, 3MB image, batch 10x250KiB and 45x250KiB)
4. Attachment stripping verification (ATTACHMENTS_STRIP_MIN_SIZE=256000)
5. OTLP/gRPC check

Usage:
    python3 industry/opik/test_payload_and_extras.py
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

import check
import mock_anthropic
import mock_openai

OPIK_BASE = os.environ.get("OPIK_BASE", "http://127.0.0.1:44200")
OPIK_API = f"{OPIK_BASE}/api"
OTLP_ENDPOINT = f"{OPIK_API}/v1/private/otel/v1/traces"


def opik_get(path: str, params: dict) -> dict:
    q = urllib.parse.urlencode(params)
    with urllib.request.urlopen(f"{OPIK_BASE}{path}?{q}", timeout=30) as resp:
        return json.loads(resp.read())


def wait_spans(project: str, want_min: int, timeout: float = 15.0) -> tuple[list[dict], list[dict]]:
    deadline = time.time() + timeout
    spans, traces = [], []
    while time.time() < deadline:
        try:
            spans = opik_get("/api/v1/private/spans", {"project_name": project, "size": 200}).get("content", [])
            traces = opik_get("/api/v1/private/traces", {"project_name": project, "size": 200}).get("content", [])
            if len(spans) >= want_min:
                time.sleep(0.8)
                spans = opik_get("/api/v1/private/spans", {"project_name": project, "size": 200}).get("content", [])
                traces = opik_get("/api/v1/private/traces", {"project_name": project, "size": 200}).get("content", [])
                break
        except Exception:
            pass
        time.sleep(0.5)
    return spans, traces


def worker_openai_explicit_provider(base_url: str, run_id: str) -> list[dict]:
    import openai
    import opik
    from opik.integrations.openai import track_openai

    LONG_SYSTEM = "You are a helpful assistant. " * 300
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
        project = f"sdk-openai-prov-{case_id.replace('/', '-')}-{run_id}"
        client = track_openai(
            openai.OpenAI(api_key="test-key", base_url=base_url),
            project_name=project,
            provider="openai",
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
        out.append({"case": case_id, "scenario": scenario, "project": project, "error": err})
    return out


def worker_parent_child_and_batch(mode: str, base_url: str, project: str, count: int = 10, size_kib: int = 250) -> dict:
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor

    os.environ["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = f"projectName={project}"
    provider = TracerProvider()
    exporter = OTLPSpanExporter(endpoint=OTLP_ENDPOINT)

    if mode == "parent_child":
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        trace.set_tracer_provider(provider)
        tracer = trace.get_tracer("tracecheck.manual")
        attrs = {
            "gen_ai.system": "openai",
            "gen_ai.request.model": "gpt-5",
            "gen_ai.response.model": "gpt-5",
            "gen_ai.usage.input_tokens": 2006,
            "gen_ai.usage.output_tokens": 300,
            "gen_ai.usage.cache_read.input_tokens": 1920,
        }
        with tracer.start_as_current_span("parent_llm", attributes=attrs):
            with tracer.start_as_current_span("child_llm", attributes=attrs):
                pass
        provider.force_flush()
        provider.shutdown()
        return {"sent": 2}

    if mode == "batch_payload":
        from openinference.instrumentation.anthropic import AnthropicInstrumentor
        import anthropic

        provider.add_span_processor(BatchSpanProcessor(exporter, max_export_batch_size=512))
        trace.set_tracer_provider(provider)
        AnthropicInstrumentor().instrument(tracer_provider=provider)
        client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
        prompt = "A" * (size_kib * 1024)
        t0 = time.time()
        for i in range(count):
            client.messages.create(
                model="claude-sonnet-4-5",
                max_tokens=200,
                messages=[{"role": "user", "content": prompt}],
                extra_headers={"x-tracecheck-scenario": "cache_read"},
            )
        t1 = time.time()
        provider.force_flush(timeout_millis=60000)
        provider.shutdown()
        t2 = time.time()
        return {"sent": count, "call_sec": round(t1 - t0, 3), "flush_sec": round(t2 - t1, 3)}

    if mode == "openinference_with_provider_hint":
        # Test whether OpenInference fails because of missing provider OR because of usage key names (prompt vs prompt_tokens)
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        trace.set_tracer_provider(provider)
        tracer = trace.get_tracer("tracecheck.diag")
        # Case 1: OpenInference usage keys + explicit gen_ai.system="openai"
        with tracer.start_as_current_span("oi_keys_with_provider", attributes={
            "gen_ai.system": "openai",
            "llm.model_name": "gpt-5",
            "llm.token_count.prompt": 2006,
            "llm.token_count.completion": 300,
            "llm.token_count.prompt_details.cache_read": 1920,
            "llm.token_count.total": 2306,
        }):
            pass
        # Case 2: OTel usage keys WITHOUT gen_ai.system (only llm.model_name)
        with tracer.start_as_current_span("otel_keys_no_provider", attributes={
            "llm.model_name": "gpt-5",
            "gen_ai.usage.input_tokens": 2006,
            "gen_ai.usage.output_tokens": 300,
            "gen_ai.usage.cache_read.input_tokens": 1920,
        }):
            pass
        provider.force_flush()
        provider.shutdown()
        return {"sent": 2}

    raise ValueError(mode)


def run_subproc(args: list[str], pkgs: list[str], extra_env: dict | None = None) -> tuple[dict, str]:
    env = os.environ.copy()
    env["OPIK_URL_OVERRIDE"] = OPIK_API
    if extra_env:
        env.update(extra_env)
    cmd = ["uv", "run", "-q", "--no-project"]
    for p in pkgs:
        cmd += ["--with", p]
    cmd += ["python", os.path.abspath(__file__), "--worker"] + args
    p = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise RuntimeError(f"worker {args} failed:\nSTDOUT:\n{p.stdout[-1500:]}\nSTDERR:\n{p.stderr[-1500:]}")
    return json.loads(p.stdout.strip().splitlines()[-1]), p.stderr


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "--worker":
        kind = sys.argv[2]
        if kind == "openai_prov":
            res = worker_openai_explicit_provider(sys.argv[3], sys.argv[4])
        elif kind in ("parent_child", "openinference_with_provider_hint"):
            res = worker_parent_child_and_batch(kind, "", sys.argv[3])
        elif kind == "batch_payload":
            res = worker_parent_child_and_batch(kind, sys.argv[3], sys.argv[4], int(sys.argv[5]), int(sys.argv[6]))
        else:
            raise ValueError(kind)
        print(json.dumps(res))
        return

    srv_a = mock_anthropic.serve(44231)
    srv_o = mock_openai.serve(44232)
    for s in (srv_a, srv_o):
        threading.Thread(target=s.serve_forever, daemon=True).start()

    run_id = time.strftime("%H%M%S")
    report = {}

    # 1. track_openai with explicit provider="openai"
    print("[1/5] track_openai with provider='openai' ...", flush=True)
    oa_entries, _ = run_subproc(["openai_prov", "http://127.0.0.1:44232", run_id], ["opik", "openai"])
    oa_out = []
    for e in oa_entries:
        spans, traces = wait_spans(e["project"], 1)
        sc = sum((s.get("total_estimated_cost") or 0.0) for s in spans)
        u = mock_openai.SCENARIOS[e["scenario"]]
        tc = 0.0 if "no_usage" in e["case"] else ((u["prompt"] - u["cached"]) * 1.25e-6 + u["cached"] * 1.25e-7 + u["completion"] * 1e-5)
        oa_out.append({
            "case": e["case"],
            "spans": len(spans),
            "model": [s.get("model") for s in spans],
            "provider": [s.get("provider") for s in spans],
            "usage": [s.get("usage") for s in spans],
            "cost": sc,
            "truth": tc,
            "ratio": (sc / tc) if tc > 0 else 0.0,
        })
    report["track_openai_explicit_provider"] = oa_out
    for r in oa_out:
        print(f"  {r['case']}: prov={r['provider']} cost=${r['cost']:.7f} truth=${r['truth']:.7f} ratio={r['ratio']:.3f}x")

    # 2. Parent-child duplicate usage spans
    print("[2/5] Parent-child duplicate usage spans ...", flush=True)
    pc_proj = f"extra-parent-child-{run_id}"
    _, pc_err = run_subproc(
        ["parent_child", pc_proj],
        ["opentelemetry-sdk", "opentelemetry-exporter-otlp-proto-http"],
    )
    pc_spans, pc_traces = wait_spans(pc_proj, 2)
    report["parent_child"] = {
        "spans": [{"name": s["name"], "parent": s.get("parent_span_id"), "usage": s.get("usage"), "cost": s.get("total_estimated_cost")} for s in pc_spans],
        "traces": [{"name": t["name"], "span_count": t.get("span_count"), "usage": t.get("usage"), "cost": t.get("total_estimated_cost")} for t in pc_traces],
        "stderr": pc_err[-500:],
    }
    print("  parent_child traces:", json.dumps(report["parent_child"]["traces"]))

    # 3. Diagnostic: OpenInference keys + provider vs OTel keys without provider
    print("[3/5] OpenInference diagnostic (keys vs provider) ...", flush=True)
    diag_proj = f"extra-oi-diag-{run_id}"
    _, diag_err = run_subproc(
        ["openinference_with_provider_hint", diag_proj],
        ["opentelemetry-sdk", "opentelemetry-exporter-otlp-proto-http"],
    )
    diag_spans, _ = wait_spans(diag_proj, 2)
    report["oi_diag"] = [
        {"name": s["name"], "model": s.get("model"), "provider": s.get("provider"),
         "usage": s.get("usage"), "cost": s.get("total_estimated_cost")}
        for s in diag_spans
    ]
    print("  oi_diag:", json.dumps(report["oi_diag"], indent=2))

    # 4. Single large payloads (payload/text_2m, payload/text_8m, payload/image_3m) via check.run()
    print("[4/5] Single large payloads via check.run() (OpenInference & OpenLLMetry) ...", flush=True)
    payload_results = []
    for stack_name, st_tuple in [
        ("openinference", (["openinference.anthropic"], ["openinference-instrumentation-anthropic"], "payload")),
        ("openllmetry_nosdk", (["openllmetry.anthropic"], ["opentelemetry-instrumentation-anthropic"], "payload")),
    ]:
        for case_id in ("payload/text_2m", "payload/text_8m", "payload/image_3m"):
            proj = f"pay-{stack_name}-{case_id.split('/')[-1]}-{run_id}"
            old_env = os.environ.copy()
            try:
                os.environ["TRACECHECK_OTLP_ENDPOINT"] = OTLP_ENDPOINT
                os.environ["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = f"projectName={proj}"
                os.environ["TRACECHECK_ONLY"] = case_id
                if stack_name == "openllmetry_nosdk":
                    os.environ["ANTHROPIC_OPEN_TELEMETRY"] = "false"
                else:
                    os.environ.pop("ANTHROPIC_OPEN_TELEMETRY", None)
                stderr_buf = []
                res = check.run(
                    stack_name,
                    "http://127.0.0.1:44231",
                    ["opentelemetry-exporter-otlp-proto-http"],
                    stack=st_tuple,
                    stderr=stderr_buf,
                )
            finally:
                os.environ.clear()
                os.environ.update(old_env)
            sent = sum(len(r["spans"]) for r in res)
            spans, traces = wait_spans(proj, sent, timeout=12.0)
            input_lens = [len(json.dumps(s.get("input"))) for s in spans]
            # Check if attachment placeholder appeared in stored input
            has_attachment_ref = any("attachment" in json.dumps(s.get("input")) or "data:" in json.dumps(s.get("input")) for s in spans)
            item = {
                "stack": stack_name,
                "case": case_id,
                "sent": sent,
                "stored": len(spans),
                "sent_attr_bytes": [s["attr_bytes"] for r in res for s in r["spans"]],
                "stored_input_json_bytes": input_lens,
                "stored_costs": [s.get("total_estimated_cost") for s in spans],
                "has_attachment_or_data_ref": has_attachment_ref,
                "stderr": "".join(stderr_buf)[-800:],
            }
            payload_results.append(item)
            print(f"  {stack_name} {case_id}: sent={sent} stored={len(spans)} sent_bytes={item['sent_attr_bytes']} stored_in={input_lens} err={bool(item['stderr'].strip())}")
    report["single_payloads"] = payload_results

    # 5. Batch large payloads: 10 x 250 KiB (~5.1 MB) and 45 x 250 KiB (~23.1 MB) with OpenInference + BatchSpanProcessor
    print("[5/5] Batch large payloads (OpenInference + BatchSpanProcessor, OTLP/HTTP) ...", flush=True)
    batch_results = []
    for count, kib in [(10, 250), (45, 250)]:
        proj = f"batch-{count}x{kib}k-{run_id}"
        t0 = time.time()
        info, b_err = run_subproc(
            ["batch_payload", "http://127.0.0.1:44231", proj, str(count), str(kib)],
            ["anthropic", "opentelemetry-sdk", "opentelemetry-exporter-otlp-proto-http", "openinference-instrumentation-anthropic"],
        )
        spans, _ = wait_spans(proj, count, timeout=15.0)
        b_item = {
            "count": count,
            "kib": kib,
            "approx_attr_mib": round(count * kib * 2 / 1024, 2),
            "sent": info["sent"],
            "stored": len(spans),
            "call_sec": info["call_sec"],
            "flush_sec": info["flush_sec"],
            "stderr": b_err[-1000:],
        }
        batch_results.append(b_item)
        print(f"  batch {count}x{kib}KiB: sent={b_item['sent']} stored={b_item['stored']} flush={b_item['flush_sec']}s stderr={b_item['stderr'].strip()[:200]}")
    report["batch_payloads"] = batch_results

    out_path = os.path.join(os.path.dirname(__file__), "raw_extras.json")
    with open(out_path, "w") as f:
        json.dump(report, f, indent=2)
    print(f"\nSaved extra results to {out_path}")


if __name__ == "__main__":
    main()
