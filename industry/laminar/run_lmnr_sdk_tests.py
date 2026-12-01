"""Test lmnr Python SDK built-in instrumentations (Anthropic, OpenAI, Gemini) end-to-end against Laminar,
plus targeted backend verification probes (ephemeral_1h key name, OpenLIT exclusive input, outer-span dedup).

Usage:
    python3 industry/laminar/run_lmnr_sdk_tests.py [--http-port 44400] [--grpc-port 44401] [--ch-port 44423]
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO_ROOT))

RAW_API_KEY = "lmnr_test_key_" + "a" * 50
PROJECT_ID = "22222222-2222-2222-2222-222222222222"
LONG_SYSTEM = "You are a helpful assistant. " * 300


def ch_query(sql: str, ch_port: int) -> list[dict]:
    url = f"http://127.0.0.1:{ch_port}/?user=ch_user&password=ch_passwd"
    req = urllib.request.Request(url, data=(sql + "\nFORMAT JSONEachRow").encode("utf-8"), method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        text = resp.read().decode("utf-8").strip()
    if not text:
        return []
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def wait_for_traces(trace_ids: set[str], ch_port: int, expected_min: int = 1, timeout: float = 15.0) -> list[dict]:
    if not trace_ids:
        return []
    in_list = ", ".join(f"'{tid}'" for tid in sorted(trace_ids))
    sql = f"""
    SELECT
        lower(replaceAll(toString(trace_id), '-', '')) AS trace_hex,
        lower(replaceAll(toString(span_id), '-', '')) AS span_hex,
        lower(replaceAll(toString(parent_span_id), '-', '')) AS parent_hex,
        name,
        span_type,
        model,
        provider,
        request_model,
        response_model,
        input_tokens,
        output_tokens,
        total_tokens,
        cache_read_input_tokens,
        cache_creation_input_tokens,
        reasoning_tokens,
        input_cost,
        output_cost,
        total_cost,
        status,
        attributes
    FROM spans
    WHERE project_id = '{PROJECT_ID}'
      AND lower(replaceAll(toString(trace_id), '-', '')) IN ({in_list})
    ORDER BY start_time ASC
    """
    deadline = time.time() + timeout
    last_rows: list[dict] = []
    stable = 0
    while time.time() < deadline:
        rows = ch_query(sql, ch_port)
        if len(rows) >= expected_min:
            if len(rows) == len(last_rows):
                stable += 1
                if stable >= 3:
                    return rows
            else:
                stable = 0
        last_rows = rows
        time.sleep(0.5)
    return last_rows


def run_worker(args: argparse.Namespace) -> None:
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from lmnr import Instruments, Laminar, get_laminar_tracer_provider

    inst_map = {
        "anthropic": [Instruments.ANTHROPIC],
        "openai": [Instruments.OPENAI],
        "gemini": [Instruments.GOOGLE_GENAI],
    }

    Laminar.initialize(
        project_api_key=RAW_API_KEY,
        base_url="http://127.0.0.1",
        http_port=args.http_port,
        grpc_port=args.grpc_port,
        instruments=inst_map[args.provider],
        disable_batch=True,
    )

    in_mem = InMemorySpanExporter()
    tp = get_laminar_tracer_provider()
    tp.add_span_processor(SimpleSpanProcessor(in_mem))

    results = []

    if args.provider == "anthropic":
        import anthropic

        client = anthropic.Anthropic(api_key="test-key", base_url=args.mock_url, max_retries=0)
        cases = [
            ("create/cache_write", "create", "cache_write", None),
            ("create/cache_read", "create", "cache_read", None),
            ("create_stream/output_only", "create_stream", "cache_read", "output_only"),
            ("create_stream/cumulative", "create_stream", "cache_read", "cumulative"),
            ("stream_helper/cumulative", "stream_helper", "cache_read", "cumulative"),
            ("create/thinking", "create", "thinking", None),
            ("create_stream/thinking", "create_stream", "thinking", "output_only"),
            ("create/cache_write_1h", "create", "cache_write_1h", None),
            ("create/cache_write_mixed", "create", "cache_write_mixed", None),
            ("create_stream/cache_write_1h", "create_stream", "cache_write_1h", "cumulative"),
            ("stream_break/create_stream", "break_stream", "cache_read", "cumulative"),
            ("stream_fail/create_stream", "fail_stream", "cache_read", "cumulative"),
        ]
        for case_id, mode, scenario, delta_style in cases:
            in_mem.clear()
            headers = {"x-tracecheck-scenario": scenario}
            if delta_style:
                headers["x-tracecheck-delta-style"] = delta_style
            if mode == "fail_stream":
                headers["x-tracecheck-fail-after"] = "3"
            thinking = scenario == "thinking"
            extra = {"thinking": {"type": "enabled", "budget_tokens": 1024}} if thinking else {}
            ttl = "1h" if scenario.startswith("cache_write_") else None
            cache_control = {"type": "ephemeral", **({"ttl": ttl} if ttl else {})}
            kwargs = dict(
                **extra,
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
                elif mode == "break_stream":
                    for i, _ in enumerate(client.messages.create(stream=True, **kwargs)):
                        if i >= 1:
                            break
                elif mode == "fail_stream":
                    try:
                        for _ in client.messages.create(stream=True, **kwargs):
                            pass
                    except Exception:
                        pass
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
            import gc
            gc.collect()
            Laminar.flush()
            spans = []
            for s in in_mem.get_finished_spans():
                attrs = dict(s.attributes or {})
                token_attrs = {k: v for k, v in attrs.items() if "token" in k or "usage" in k or "model" in k or "provider" in k or "system" in k}
                spans.append({
                    "name": s.name,
                    "trace": format(s.context.trace_id, "032x"),
                    "id": format(s.context.span_id, "016x"),
                    "scope": s.instrumentation_scope.name if s.instrumentation_scope else "",
                    "status": s.status.status_code.name,
                    "token_attrs": token_attrs,
                })
            results.append({"case": case_id, "scenario": scenario, "error": err, "spans": spans})

    elif args.provider == "openai":
        import openai

        client = openai.OpenAI(api_key="test-key", base_url=f"{args.mock_url}/v1")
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
        for case_id, mode, scenario in cases:
            in_mem.clear()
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
                        stream_options={"include_usage": True}, extra_headers=headers,
                    ):
                        pass
                elif mode == "responses":
                    client.responses.create(model="gpt-5", instructions=LONG_SYSTEM, input="hi", extra_headers=headers)
                elif mode == "responses_stream":
                    for _ in client.responses.create(model="gpt-5", instructions=LONG_SYSTEM, input="hi", stream=True, extra_headers=headers):
                        pass
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
            Laminar.flush()
            spans = []
            for s in in_mem.get_finished_spans():
                attrs = dict(s.attributes or {})
                token_attrs = {k: v for k, v in attrs.items() if "token" in k or "usage" in k or "model" in k or "provider" in k or "system" in k}
                spans.append({
                    "name": s.name,
                    "trace": format(s.context.trace_id, "032x"),
                    "id": format(s.context.span_id, "016x"),
                    "scope": s.instrumentation_scope.name if s.instrumentation_scope else "",
                    "status": s.status.status_code.name,
                    "token_attrs": token_attrs,
                })
            results.append({"case": case_id, "scenario": scenario, "error": err, "spans": spans})

    elif args.provider == "gemini":
        from google import genai
        from google.genai import types

        cases = [
            ("generate/cached", "generate", "cached"),
            ("generate/thinking", "generate", "thinking"),
            ("stream/cached", "stream", "cached"),
            ("stream/thinking", "stream", "thinking"),
        ]
        for case_id, mode, scenario in cases:
            in_mem.clear()
            headers = {"x-tracecheck-scenario": scenario}
            client = genai.Client(api_key="test-key", http_options=types.HttpOptions(base_url=args.mock_url, headers=headers))
            err = None
            try:
                if mode == "generate":
                    client.models.generate_content(model="gemini-2.5-pro", contents="hi")
                elif mode == "stream":
                    for _ in client.models.generate_content_stream(model="gemini-2.5-pro", contents="hi"):
                        pass
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
            Laminar.flush()
            spans = []
            for s in in_mem.get_finished_spans():
                attrs = dict(s.attributes or {})
                token_attrs = {k: v for k, v in attrs.items() if "token" in k or "usage" in k or "model" in k or "provider" in k or "system" in k}
                spans.append({
                    "name": s.name,
                    "trace": format(s.context.trace_id, "032x"),
                    "id": format(s.context.span_id, "016x"),
                    "scope": s.instrumentation_scope.name if s.instrumentation_scope else "",
                    "status": s.status.status_code.name,
                    "token_attrs": token_attrs,
                })
            results.append({"case": case_id, "scenario": scenario, "error": err, "spans": spans})

    Laminar.shutdown()
    versions = {}
    for pkg in ("lmnr", "anthropic", "openai", "google-genai", "opentelemetry-sdk"):
        try:
            versions[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            versions[pkg] = None
    print(json.dumps({"versions": versions, "results": results}))


def run_probes_worker(args: argparse.Namespace) -> None:
    """Send targeted synthetic OTLP/HTTP spans to verify exact Laminar backend rules."""
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor

    exp = OTLPSpanExporter(
        endpoint=f"http://127.0.0.1:{args.http_port}/v1/traces",
        headers={"Authorization": f"Bearer {RAW_API_KEY}"},
    )
    tp = TracerProvider(resource=Resource.create({"service.name": "laminar-probes"}))
    tp.add_span_processor(SimpleSpanProcessor(exp))
    tracer = tp.get_tracer("laminar.probes")

    probes = {}

    # Probe 1: 1h cache write using Laminar's own attribute key
    with tracer.start_as_current_span("probe.ephemeral_1h_laminar_key") as s:
        s.set_attribute("gen_ai.system", "anthropic")
        s.set_attribute("gen_ai.request.model", "claude-sonnet-4-5")
        s.set_attribute("gen_ai.response.model", "claude-sonnet-4-5")
        s.set_attribute("gen_ai.usage.input_tokens", 1937)
        s.set_attribute("gen_ai.usage.output_tokens", 111)
        s.set_attribute("gen_ai.usage.cache_write.input_tokens", 1900)
        s.set_attribute("gen_ai.usage.cache_creation.input_tokens.ephemeral_1h", 1900)
        s.set_attribute("gen_ai.usage.cache_creation.input_tokens.ephemeral_5m", 0)
        probes["ephemeral_1h_laminar_key"] = format(s.get_span_context().trace_id, "032x")

    # Probe 2: 1h cache write mixed using Laminar's own attribute keys (400 5m + 1500 1h)
    with tracer.start_as_current_span("probe.ephemeral_mixed_laminar_key") as s:
        s.set_attribute("gen_ai.system", "anthropic")
        s.set_attribute("gen_ai.request.model", "claude-sonnet-4-5")
        s.set_attribute("gen_ai.response.model", "claude-sonnet-4-5")
        s.set_attribute("gen_ai.usage.input_tokens", 1937)
        s.set_attribute("gen_ai.usage.output_tokens", 111)
        s.set_attribute("gen_ai.usage.cache_write.input_tokens", 1900)
        s.set_attribute("gen_ai.usage.cache_creation.input_tokens.ephemeral_5m", 400)
        s.set_attribute("gen_ai.usage.cache_creation.input_tokens.ephemeral_1h", 1500)
        probes["ephemeral_mixed_laminar_key"] = format(s.get_span_context().trace_id, "032x")

    # Probe 3: OpenLIT-style exclusive input_tokens (37 instead of 1937) + cache_creation=1900
    with tracer.start_as_current_span("probe.openlit_exclusive_input") as s:
        s.set_attribute("gen_ai.system", "anthropic")
        s.set_attribute("gen_ai.request.model", "claude-sonnet-4-5")
        s.set_attribute("gen_ai.response.model", "claude-sonnet-4-5")
        s.set_attribute("gen_ai.usage.input_tokens", 37)
        s.set_attribute("gen_ai.usage.output_tokens", 111)
        s.set_attribute("gen_ai.usage.cache_creation.input_tokens", 1900)
        probes["openlit_exclusive_input"] = format(s.get_span_context().trace_id, "032x")

    # Probe 4: Parent + child spans both carrying usage (does Laminar deduplicate parent/child in traces_agg?)
    with tracer.start_as_current_span("probe.parent_llm") as parent:
        parent.set_attribute("gen_ai.system", "anthropic")
        parent.set_attribute("gen_ai.request.model", "claude-sonnet-4-5")
        parent.set_attribute("gen_ai.usage.input_tokens", 1937)
        parent.set_attribute("gen_ai.usage.output_tokens", 111)
        parent.set_attribute("gen_ai.usage.cache_write.input_tokens", 1900)
        with tracer.start_as_current_span("probe.child_llm") as child:
            child.set_attribute("gen_ai.system", "anthropic")
            child.set_attribute("gen_ai.request.model", "claude-sonnet-4-5")
            child.set_attribute("gen_ai.usage.input_tokens", 1937)
            child.set_attribute("gen_ai.usage.output_tokens", 111)
            child.set_attribute("gen_ai.usage.cache_write.input_tokens", 1900)
        probes["parent_child_duplicate"] = format(parent.get_span_context().trace_id, "032x")

    tp.shutdown()
    print(json.dumps(probes))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--probes", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--provider", choices=["anthropic", "openai", "gemini"])
    parser.add_argument("--mock-url", type=str)
    parser.add_argument("--http-port", type=int, default=44400)
    parser.add_argument("--grpc-port", type=int, default=44401)
    parser.add_argument("--ch-port", type=int, default=44423)
    parser.add_argument("--mock-base-port", type=int, default=44510)
    args = parser.parse_args()

    if args.worker:
        run_worker(args)
        return
    if args.probes:
        run_probes_worker(args)
        return

    import mock_anthropic
    import mock_gemini
    import mock_openai
    from run_otlp_tests import truth_anthropic, truth_gemini, truth_openai, query_traces_agg

    srv_anth = mock_anthropic.serve(args.mock_base_port)
    srv_oai = mock_openai.serve(args.mock_base_port + 1)
    srv_gem = mock_gemini.serve(args.mock_base_port + 2)
    for srv in (srv_anth, srv_oai, srv_gem):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    urls = {
        "anthropic": (f"http://127.0.0.1:{args.mock_base_port}", ["lmnr", "anthropic"]),
        "openai": (f"http://127.0.0.1:{args.mock_base_port + 1}", ["lmnr", "openai"]),
        "gemini": (f"http://127.0.0.1:{args.mock_base_port + 2}", ["lmnr", "google-genai"]),
    }

    output = {"sdk": {}, "probes": {}}

    for prov, (murl, pkgs) in urls.items():
        print(f"==> lmnr SDK | {prov} ...", flush=True)
        cmd = ["uv", "run", "-q", "--no-project"]
        for p in pkgs:
            cmd += ["--with", p]
        cmd += [
            "python", str(Path(__file__).resolve()),
            "--worker", "--provider", prov,
            "--mock-url", murl,
            "--http-port", str(args.http_port),
            "--grpc-port", str(args.grpc_port),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"lmnr {prov} failed:\n{proc.stderr[-2000:]}")
        wout = json.loads(proc.stdout.strip().splitlines()[-1])

        all_tids = {s["trace"] for r in wout["results"] for s in r["spans"]}
        # Wait for ClickHouse
        time.sleep(2.5)
        ch_rows = wait_for_traces(all_tids, args.ch_port, expected_min=1, timeout=12.0)
        by_trace: dict[str, list[dict]] = {}
        for row in ch_rows:
            by_trace.setdefault(row["trace_hex"], []).append(row)

        enriched = []
        for r in wout["results"]:
            case_tids = list(dict.fromkeys(s["trace"] for s in r["spans"]))
            stored = []
            for tid in case_tids:
                stored.extend(by_trace.get(tid, []))
            if prov == "anthropic":
                truth = truth_anthropic(r["scenario"])
            elif prov == "openai":
                truth = truth_openai(r["case"], r["scenario"])
            else:
                truth = truth_gemini(r["scenario"])
            s_in = sum(int(x["input_tokens"]) for x in stored)
            s_out = sum(int(x["output_tokens"]) for x in stored)
            s_cr = sum(int(x["cache_read_input_tokens"]) for x in stored)
            s_cw = sum(int(x["cache_creation_input_tokens"]) for x in stored)
            s_reas = sum(int(x["reasoning_tokens"]) for x in stored)
            s_cost = sum(float(x["total_cost"]) for x in stored)
            ratio = (s_cost / truth["total_cost"]) if truth["total_cost"] > 0 else None
            ratio_s = f"{ratio:.3f}x" if ratio is not None else "n/a"
            scopes = [s["scope"] for s in r["spans"]]
            print(
                f"    {r['case']:30s} in_mem={len(r['spans'])}{scopes} stored={len(stored)} "
                f"in={s_in}(t:{truth['total_input']}) cr={s_cr}(t:{truth['cache_read']}) "
                f"cw={s_cw}(t:{truth['cache_write']}) out={s_out}(t:{truth['output']}) "
                f"reas={s_reas}(t:{truth['reasoning']}) cost=${s_cost:.6f}(t:${truth['total_cost']:.6f}, {ratio_s})",
                flush=True,
            )
            enriched.append({
                **r,
                "truth": truth,
                "stored_spans": stored,
                "stored_sum": {
                    "input_tokens": s_in,
                    "output_tokens": s_out,
                    "cache_read_input_tokens": s_cr,
                    "cache_creation_input_tokens": s_cw,
                    "reasoning_tokens": s_reas,
                    "total_cost": s_cost,
                },
                "cost_ratio": ratio,
            })
        output["sdk"][prov] = {
            "versions": wout["versions"],
            "stderr": proc.stderr.strip(),
            "cases": enriched,
        }

    # Also test lmnr Anthropic with ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE=content
    print("==> lmnr SDK | anthropic (native opt-in mode) ...", flush=True)
    env_optin = os.environ.copy()
    env_optin["ANTHROPIC_OPEN_TELEMETRY_TRACES_CONTENT_MODE"] = "content"
    cmd_optin = [
        "uv", "run", "-q", "--no-project",
        "--with", "lmnr", "--with", "anthropic",
        "python", str(Path(__file__).resolve()),
        "--worker", "--provider", "anthropic",
        "--mock-url", urls["anthropic"][0],
        "--http-port", str(args.http_port),
        "--grpc-port", str(args.grpc_port),
    ]
    proc = subprocess.run(cmd_optin, capture_output=True, text=True, env=env_optin)
    if proc.returncode == 0:
        wout = json.loads(proc.stdout.strip().splitlines()[-1])
        all_tids = {s["trace"] for r in wout["results"] for s in r["spans"]}
        time.sleep(2.0)
        ch_rows = wait_for_traces(all_tids, args.ch_port, expected_min=1, timeout=10.0)
        by_trace = {}
        for row in ch_rows:
            by_trace.setdefault(row["trace_hex"], []).append(row)
        optin_cases = []
        for r in wout["results"]:
            case_tids = list(dict.fromkeys(s["trace"] for s in r["spans"]))
            stored = [x for tid in case_tids for x in by_trace.get(tid, [])]
            truth = truth_anthropic(r["scenario"])
            s_cost = sum(float(x["total_cost"]) for x in stored)
            s_reas = sum(int(x["reasoning_tokens"]) for x in stored)
            ratio = (s_cost / truth["total_cost"]) if truth["total_cost"] > 0 else None
            print(
                f"    [opt-in] {r['case']:28s} in_mem={len(r['spans'])} stored={len(stored)} "
                f"reas={s_reas}(t:{truth['reasoning']}) cost=${s_cost:.6f}({ratio:.3f}x)" if ratio else
                f"    [opt-in] {r['case']:28s} in_mem={len(r['spans'])} stored={len(stored)}",
                flush=True,
            )
            optin_cases.append({**r, "truth": truth, "stored_spans": stored})
        output["sdk"]["anthropic_native_optin"] = {"versions": wout["versions"], "cases": optin_cases}

    # Run targeted backend probes
    print("==> Backend probes ...", flush=True)
    cmd_p = [
        "uv", "run", "-q", "--no-project",
        "--with", "opentelemetry-sdk",
        "--with", "opentelemetry-exporter-otlp-proto-http",
        "python", str(Path(__file__).resolve()),
        "--probes",
        "--http-port", str(args.http_port),
    ]
    proc = subprocess.run(cmd_p, capture_output=True, text=True, check=True)
    probes = json.loads(proc.stdout.strip().splitlines()[-1])
    time.sleep(2.0)
    ch_rows = wait_for_traces(set(probes.values()), args.ch_port, expected_min=5, timeout=12.0)
    agg_rows = query_traces_agg(set(probes.values()), args.ch_port)
    by_trace = {}
    for row in ch_rows:
        by_trace.setdefault(row["trace_hex"], []).append(row)
    agg_by_trace = {row["trace_hex"]: row for row in agg_rows}

    for pname, tid in probes.items():
        spans = by_trace.get(tid, [])
        agg = agg_by_trace.get(tid)
        print(
            f"    probe {pname:28s}: spans={len(spans)} "
            f"sum_in={sum(int(x['input_tokens']) for x in spans)} "
            f"sum_cw={sum(int(x['cache_creation_input_tokens']) for x in spans)} "
            f"sum_cost=${sum(float(x['total_cost']) for x in spans):.6f} "
            f"agg_cost=${float(agg['total_cost']):.6f}" if agg else
            f"    probe {pname:28s}: spans={len(spans)}",
            flush=True,
        )
        output["probes"][pname] = {"trace_id": tid, "spans": spans, "traces_agg": agg}

    out_path = HERE / "lmnr_sdk_results.json"
    out_path.write_text(json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved to {out_path}", flush=True)


if __name__ == "__main__":
    main()
