"""Test Opik OTLP/HTTP ingestion across Anthropic, OpenAI, and Gemini.

Reuses tracecheck's mock servers and check.run() drivers without modifying
any existing repo files. Matches each sent OTel span 1:1 with Opik's stored
span using Opik's deterministic SHA-256 -> UUIDv7 suffix algorithm.

Usage:
    python3 industry/opik/test_otel.py
"""

import hashlib
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, REPO_ROOT)

import check
import check_gemini
import check_openai
import mock_anthropic
import mock_gemini
import mock_openai

OPIK_BASE = os.environ.get("OPIK_BASE", "http://127.0.0.1:44200")
OTLP_ENDPOINT = f"{OPIK_BASE}/api/v1/private/otel/v1/traces"

# Exact prices from Opik 2.3.9 built-in model_prices_and_context_window.json
PRICES = {
    "anthropic": {
        "input": 3e-6,
        "cache_read": 3e-7,
        "cache_write_5m": 3.75e-6,
        "cache_write_1h": 6e-6,
        "output": 1.5e-5,
    },
    "openai": {
        "input": 1.25e-6,
        "cache_read": 1.25e-7,
        "output": 1e-5,
    },
    "gemini": {
        "input": 1.25e-6,
        "cache_read": 1.25e-7,
        "output": 1e-5,
    },
}


def otel_id_suffix(hex_id: str) -> str:
    """Reproduce Opik OpenTelemetryMapper.convertOtelIdToUUIDv7 bytes 6..15."""
    h = bytearray(hashlib.sha256(bytes.fromhex(hex_id)).digest()[:10])
    h[0] = (h[0] & 0x0F) | 0x70
    h[2] = (h[2] & 0x3F) | 0x80
    return h.hex()


def uuid_suffix(u: str) -> str:
    return uuid.UUID(u).hex[12:]


def opik_get(path: str, params: dict) -> dict:
    q = urllib.parse.urlencode(params)
    url = f"{OPIK_BASE}{path}?{q}"
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.loads(resp.read())


def wait_for_spans(project: str, expected_min: int, timeout: float = 15.0) -> tuple[list[dict], list[dict]]:
    deadline = time.time() + timeout
    spans, traces = [], []
    while time.time() < deadline:
        try:
            spans = opik_get("/api/v1/private/spans", {"project_name": project, "size": 200}).get("content", [])
            traces = opik_get("/api/v1/private/traces", {"project_name": project, "size": 200}).get("content", [])
            if len(spans) >= expected_min:
                time.sleep(0.8)  # allow ClickHouse async updates/traces to settle
                spans = opik_get("/api/v1/private/spans", {"project_name": project, "size": 200}).get("content", [])
                traces = opik_get("/api/v1/private/traces", {"project_name": project, "size": 200}).get("content", [])
                break
        except Exception:
            pass
        time.sleep(0.5)
    return spans, traces


def truth_anthropic(scenario: str) -> dict:
    u = mock_anthropic.SCENARIOS[scenario]
    p = PRICES["anthropic"]
    cc = u.get("cache_creation")
    if cc:
        cw_5m = cc.get("ephemeral_5m_input_tokens", 0)
        cw_1h = cc.get("ephemeral_1h_input_tokens", 0)
    else:
        cw_5m = u["cache_creation_input_tokens"]
        cw_1h = 0
    total_in = u["input_tokens"] + u["cache_creation_input_tokens"] + u["cache_read_input_tokens"]
    out = u["output_tokens"]
    thinking = u.get("output_tokens_details", {}).get("thinking_tokens", 0)
    cost = (
        u["input_tokens"] * p["input"]
        + u["cache_read_input_tokens"] * p["cache_read"]
        + cw_5m * p["cache_write_5m"]
        + cw_1h * p["cache_write_1h"]
        + out * p["output"]
    )
    return {
        "input_uncached": u["input_tokens"],
        "input_total": total_in,
        "cache_read": u["cache_read_input_tokens"],
        "cache_write": u["cache_creation_input_tokens"],
        "cache_write_5m": cw_5m,
        "cache_write_1h": cw_1h,
        "output": out,
        "reasoning": thinking,
        "total": total_in + out,
        "cost": cost,
    }


def truth_openai(scenario: str, case_id: str) -> dict:
    if "no_usage" in case_id:
        return {"input_total": 0, "cache_read": 0, "output": 0, "reasoning": 0, "total": 0, "cost": 0.0, "no_usage": True}
    u = mock_openai.SCENARIOS[scenario]
    p = PRICES["openai"]
    cost = (u["prompt"] - u["cached"]) * p["input"] + u["cached"] * p["cache_read"] + u["completion"] * p["output"]
    return {
        "input_total": u["prompt"],
        "cache_read": u["cached"],
        "output": u["completion"],
        "reasoning": u["reasoning"],
        "total": u["prompt"] + u["completion"],
        "cost": cost,
    }


def truth_gemini(scenario: str) -> dict:
    u = mock_gemini.SCENARIOS[scenario]
    p = PRICES["gemini"]
    out = u["candidates"] + u["thoughts"]
    cost = (u["prompt"] - u["cached"]) * p["input"] + u["cached"] * p["cache_read"] + out * p["output"]
    return {
        "input_total": u["prompt"],
        "cache_read": u["cached"],
        "output": out,
        "candidates": u["candidates"],
        "reasoning": u["thoughts"],
        "total": u["prompt"] + out,
        "cost": cost,
    }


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
        "total_estimated_cost_version": s.get("total_estimated_cost_version"),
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


def run_suite(provider_name: str, stack_label: str, stack_tuple: tuple, base_url: str,
              only_filter: str, extra_env: dict | None = None) -> dict:
    run_id = time.strftime("%H%M%S")
    project = f"otel-{provider_name}-{stack_label}-{run_id}"
    old_env = os.environ.copy()
    try:
        os.environ["TRACECHECK_OTLP_ENDPOINT"] = OTLP_ENDPOINT
        os.environ["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = f"projectName={project}"
        os.environ["TRACECHECK_PROJECT"] = project
        if only_filter:
            os.environ["TRACECHECK_ONLY"] = only_filter
        else:
            os.environ.pop("TRACECHECK_ONLY", None)
        if extra_env:
            os.environ.update(extra_env)
        else:
            os.environ.pop("ANTHROPIC_OPEN_TELEMETRY", None)

        stderr_buf: list[str] = []
        res = check.run(
            stack_label,
            base_url,
            ["opentelemetry-exporter-otlp-proto-http"],
            stack=stack_tuple,
            stderr=stderr_buf,
        )
    finally:
        os.environ.clear()
        os.environ.update(old_env)

    total_sent = sum(len(r["spans"]) for r in res)
    opik_spans, opik_traces = wait_for_spans(project, total_sent)

    by_span_suffix = {uuid_suffix(s["id"]): s for s in opik_spans}
    by_trace_suffix = {uuid_suffix(t["id"]): t for t in opik_traces}

    case_records = []
    for r in res:
        matched_spans = []
        matched_trace_ids = set()
        for sent_s in r["spans"]:
            suf = otel_id_suffix(sent_s["id"])
            sp = by_span_suffix.get(suf)
            matched_spans.append({
                "sent": sent_s,
                "stored": slim_span(sp) if sp else None,
            })
            if sp:
                matched_trace_ids.add(sp["trace_id"])
            else:
                tsuf = otel_id_suffix(sent_s["trace"])
                if tsuf in by_trace_suffix:
                    matched_trace_ids.add(by_trace_suffix[tsuf]["id"])

        matched_traces = [slim_trace(t) for t in opik_traces if t["id"] in matched_trace_ids]
        if provider_name == "anthropic":
            truth = truth_anthropic(r["scenario"])
        elif provider_name == "openai":
            truth = truth_openai(r["scenario"], r["case"])
        else:
            truth = truth_gemini(r["scenario"])

        case_records.append({
            "case": r["case"],
            "scenario": r["scenario"],
            "error": r["error"],
            "truth": truth,
            "sent_span_count": len(r["spans"]),
            "stored_span_count": sum(1 for m in matched_spans if m["stored"] is not None),
            "stored_trace_count": len(matched_traces),
            "spans": matched_spans,
            "traces": matched_traces,
        })

    return {
        "provider": provider_name,
        "stack": stack_label,
        "project": project,
        "total_sent_spans": total_sent,
        "total_stored_spans": len(opik_spans),
        "total_stored_traces": len(opik_traces),
        "stderr": "".join(stderr_buf)[-1000:],
        "cases": case_records,
    }


def main() -> None:
    srv_a = mock_anthropic.serve(44211)
    srv_o = mock_openai.serve(44212)
    srv_g = mock_gemini.serve(44213)
    for s in (srv_a, srv_o, srv_g):
        threading.Thread(target=s.serve_forever, daemon=True).start()

    anthropic_only = ",".join([
        "create/cache_write",
        "create/cache_read",
        "create_stream/cumulative",
        "create/thinking",
        "create_stream/thinking",
        "create_stream/cache_write_1h",
    ])
    openai_only = ",".join([
        "chat/cached",
        "chat/reasoning",
        "chat_stream_usage/cached",
        "chat_stream_usage/reasoning",
        "chat_stream_no_usage/cached",
        "responses/cached",
        "responses/reasoning",
        "responses_stream/cached",
        "responses_stream/reasoning",
    ])
    gemini_only = "generate/cached,generate/thinking,stream/cached,stream/thinking"

    all_results = []

    # 1. Anthropic
    anthropic_stacks = [
        ("openllmetry", check.STACKS["openllmetry"], None),
        ("openllmetry_nosdk", check.STACKS["openllmetry"], {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        ("openinference", check.STACKS["openinference"], None),
        ("sdk_only", ([], [], "sdk"), None),
    ]
    for label, st, env in anthropic_stacks:
        print(f"[RUN] anthropic / {label} ...", flush=True)
        all_results.append(run_suite("anthropic", label, st, "http://127.0.0.1:44211", anthropic_only, env))

    # 2. OpenAI
    for label in ("openllmetry", "openinference"):
        print(f"[RUN] openai / {label} ...", flush=True)
        all_results.append(run_suite("openai", label, check_openai.STACKS[label], "http://127.0.0.1:44212", openai_only))

    # 3. Gemini
    for label in ("openinference", "openllmetry"):
        print(f"[RUN] gemini / {label} ...", flush=True)
        all_results.append(run_suite("gemini", label, check_gemini.STACKS[label], "http://127.0.0.1:44213", gemini_only))

    out_path = os.path.join(os.path.dirname(__file__), "raw_otel.json")
    with open(out_path, "w") as f:
        json.dump(all_results, f, indent=2)
    print(f"\nSaved raw results to {out_path}\n")

    # Summary print
    print("| provider | stack | case | sent/stored | model / provider | stored usage | stored cost | truth cost | ratio |")
    print("|---|---|---|---|---|---|---|---|---|")
    for suite in all_results:
        for c in suite["cases"]:
            stored_list = [m["stored"] for m in c["spans"] if m["stored"]]
            total_cost = sum((s.get("total_estimated_cost") or 0.0) for s in stored_list)
            models = ",".join(sorted({str(s.get("model")) for s in stored_list}))
            provs = ",".join(sorted({str(s.get("provider")) for s in stored_list}))
            usages = [s.get("usage") for s in stored_list]
            tc = c["truth"]["cost"]
            ratio = f"{total_cost / tc:.3f}x" if tc > 0 else ("0" if total_cost == 0 else f"${total_cost}")
            print(
                f"| {suite['provider']} | {suite['stack']} | {c['case']} | "
                f"{c['sent_span_count']}/{c['stored_span_count']} | {models} / {provs} | "
                f"`{json.dumps(usages)}` | ${total_cost:.7f} | ${tc:.7f} | {ratio} |"
            )


if __name__ == "__main__":
    main()
