"""Run PROTOCOL.md instrumentation stacks (openllmetry, openinference, plus sdk_only)
through Langfuse AI Gateway while also exporting client OTLP traces to the SAME Langfuse.

Each stack runs in its own isolated `uv run` subprocess so instrumentors do not interfere.
"""

import base64
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

DIR = pathlib.Path(__file__).resolve().parent
GW_URL = "http://127.0.0.1:44601"
LF_URL = "http://127.0.0.1:44600"
BRIDGE_ANTH = "http://127.0.0.1:44611"
BRIDGE_OAI = "http://127.0.0.1:44612"

ANTH_CASES = [
    ("create/cache_write", "cache_write", False, None),
    ("create/cache_read", "cache_read", False, None),
    ("create_stream/cumulative", "cache_read", True, "cumulative"),
    ("create/thinking", "thinking", False, None),
    ("create/cache_write_1h", "cache_write_1h", False, None),
]

OAI_CASES = [
    ("chat/cached", "cached", False),
    ("chat/reasoning", "reasoning", False),
    ("chat_stream_no_usage/cached", "cached", True),
]

TRUTH = {
    "anthropic:create/cache_write": {"in": 1937, "out": 111, "cost": 0.008901},
    "anthropic:create/cache_read": {"in": 1954, "out": 123, "cost": 0.00258675},
    "anthropic:create_stream/cumulative": {"in": 1954, "out": 123, "cost": 0.00258675},
    "anthropic:create/thinking": {"in": 29, "out": 800, "cost": 0.012087},
    "anthropic:create/cache_write_1h": {"in": 1937, "out": 111, "cost": 0.013176},
    "openai:chat/cached": {"in": 2006, "out": 300, "cost": 0.0033475},
    "openai:chat/reasoning": {"in": 120, "out": 900, "cost": 0.00915},
    "openai:chat_stream_no_usage/cached": {"in": 2006, "out": 300, "cost": 0.0033475},
}

WORKER_CODE = r'''
import json, os, sys, time, urllib.request
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

provider = TracerProvider()
provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)

kind = sys.argv[1]
stack = sys.argv[2]
gw_url = sys.argv[3]
gw_key = sys.argv[4]
bridge_url = sys.argv[5]
cases = json.loads(sys.argv[6])

pkg_versions = {}
if kind == "anthropic":
    import anthropic
    pkg_versions["anthropic"] = anthropic.__version__
    if stack == "openllmetry":
        from opentelemetry.instrumentation.anthropic import AnthropicInstrumentor
        import importlib.metadata
        pkg_versions["openllmetry"] = importlib.metadata.version("opentelemetry-instrumentation-anthropic")
        AnthropicInstrumentor().instrument(tracer_provider=provider)
    elif stack == "openinference":
        from openinference.instrumentation.anthropic import AnthropicInstrumentor
        import importlib.metadata
        pkg_versions["openinference"] = importlib.metadata.version("openinference-instrumentation-anthropic")
        AnthropicInstrumentor().instrument(tracer_provider=provider)
elif kind == "openai":
    import openai
    pkg_versions["openai"] = openai.__version__
    if stack == "openllmetry":
        from opentelemetry.instrumentation.openai import OpenAIInstrumentor
        import importlib.metadata
        pkg_versions["openllmetry"] = importlib.metadata.version("opentelemetry-instrumentation-openai")
        OpenAIInstrumentor().instrument(tracer_provider=provider)
    elif stack == "openinference":
        from openinference.instrumentation.openai import OpenAIInstrumentor
        import importlib.metadata
        pkg_versions["openinference"] = importlib.metadata.version("openinference-instrumentation-openai")
        OpenAIInstrumentor().instrument(tracer_provider=provider)

def set_bridge(h):
    req = urllib.request.Request(
        f"{bridge_url}/_set_scenario",
        data=json.dumps(h).encode(),
        headers={"content-type": "application/json"},
        method="POST",
    )
    urllib.request.urlopen(req, timeout=10).read()

tracer = trace.get_tracer("tracecheck.test")
windows = []
for case in cases:
    if kind == "anthropic":
        cname, sc, is_stream, dstyle = case
        hdrs = {"x-tracecheck-scenario": sc}
        if dstyle:
            hdrs["x-tracecheck-delta-style"] = dstyle
        set_bridge(hdrs)
        t0 = time.time()
        with tracer.start_as_current_span(f"app.{cname}") as sp:
            app_tid = f"{sp.get_span_context().trace_id:032x}"
            c = anthropic.Anthropic(base_url=f"{gw_url}/anthropic", api_key=gw_key)
            if is_stream:
                with c.messages.stream(model="claude-sonnet-4-5-20250929", max_tokens=64, messages=[{"role": "user", "content": cname}]) as s:
                    for _ in s.text_stream:
                        pass
            else:
                c.messages.create(model="claude-sonnet-4-5-20250929", max_tokens=64, messages=[{"role": "user", "content": cname}])
        t1 = time.time()
        windows.append({"case": cname, "app_trace_id": app_tid, "t0": t0, "t1": t1})
    elif kind == "openai":
        cname, sc, is_stream = case
        set_bridge({"x-tracecheck-scenario": sc})
        t0 = time.time()
        with tracer.start_as_current_span(f"app.{cname}") as sp:
            app_tid = f"{sp.get_span_context().trace_id:032x}"
            c = openai.OpenAI(base_url=f"{gw_url}/openai/v1", api_key=gw_key)
            if is_stream:
                for _ in c.chat.completions.create(model="gpt-5", messages=[{"role": "user", "content": cname}], stream=True):
                    pass
            else:
                c.chat.completions.create(model="gpt-5", messages=[{"role": "user", "content": cname}])
        t1 = time.time()
        windows.append({"case": cname, "app_trace_id": app_tid, "t0": t0, "t1": t1})
    time.sleep(1.2)

provider.force_flush()
print("RESULT_JSON:" + json.dumps({"pkg_versions": pkg_versions, "windows": windows}))
'''


def load_env() -> dict[str, str]:
    env = {}
    for line in (DIR / ".env").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"')
    return env


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def fetch_window(auth: str, t0: float, t1: float) -> list[dict]:
    params = urllib.parse.urlencode({
        "fields": "core,basic,model,usage,metadata",
        "limit": 200,
        "fromStartTime": iso(t0),
        "toStartTime": iso(t1),
        "type": "GENERATION",
    })
    req = urllib.request.Request(
        f"{LF_URL}/api/public/v2/observations?{params}",
        headers={"Authorization": f"Basic {auth}"},
    )
    return json.load(urllib.request.urlopen(req, timeout=20))["data"]


def main() -> None:
    env = load_env()
    lf_auth = base64.b64encode(
        f"{env['LANGFUSE_INIT_PROJECT_PUBLIC_KEY']}:{env['LANGFUSE_INIT_PROJECT_SECRET_KEY']}".encode()
    ).decode()
    gw_key = json.loads((DIR / "gateway_key.json").read_text())["result"]["data"]["json"]["secretKey"]

    runs = [
        ("anthropic", "sdk_only", ["anthropic", "opentelemetry-sdk", "opentelemetry-exporter-otlp-proto-http"], BRIDGE_ANTH, ANTH_CASES),
        ("anthropic", "openllmetry", ["anthropic", "opentelemetry-sdk", "opentelemetry-exporter-otlp-proto-http", "opentelemetry-instrumentation-anthropic"], BRIDGE_ANTH, ANTH_CASES),
        ("anthropic", "openinference", ["anthropic", "opentelemetry-sdk", "opentelemetry-exporter-otlp-proto-http", "openinference-instrumentation-anthropic"], BRIDGE_ANTH, ANTH_CASES),
        ("openai", "openllmetry", ["openai", "opentelemetry-sdk", "opentelemetry-exporter-otlp-proto-http", "opentelemetry-instrumentation-openai"], BRIDGE_OAI, OAI_CASES),
        ("openai", "openinference", ["openai", "opentelemetry-sdk", "opentelemetry-exporter-otlp-proto-http", "openinference-instrumentation-openai"], BRIDGE_OAI, OAI_CASES),
    ]

    all_out = []
    for kind, stack, pkgs, bridge_url, cases in runs:
        print(f"\n>>> Running {kind} x {stack} <<<")
        sub_env = os.environ.copy()
        sub_env["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"] = f"{LF_URL}/api/public/otel/v1/traces"
        sub_env["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = f"Authorization=Basic%20{lf_auth}"
        cmd = ["uv", "run"]
        for p in pkgs:
            cmd += ["--with", p]
        cmd += ["python3", "-c", WORKER_CODE, kind, stack, GW_URL, gw_key, bridge_url, json.dumps(cases)]
        t_start = time.time()
        proc = subprocess.run(cmd, env=sub_env, capture_output=True, text=True, check=True)
        res_line = [l for l in proc.stdout.splitlines() if l.startswith("RESULT_JSON:")][-1]
        payload = json.loads(res_line.split("RESULT_JSON:", 1)[1])
        time.sleep(5.0)
        t_end = time.time()

        obs_all = fetch_window(lf_auth, t_start - 1.0, t_end + 1.0)
        print(f"  pkg_versions={payload['pkg_versions']} total_generations_in_window={len(obs_all)}")

        # Group by app_trace_id or window time
        case_summaries = []
        for w in payload["windows"]:
            cname = w["case"]
            app_tid = w["app_trace_id"]
            # Match observations either by traceId == app_tid OR startTime within [t0 - 0.3, t1 + 0.5]
            matched = []
            for o in obs_all:
                st_str = o.get("startTime") or ""
                try:
                    st_ts = datetime.fromisoformat(st_str.replace("Z", "+00:00")).timestamp()
                except Exception:
                    st_ts = 0
                if o.get("traceId") == app_tid or (w["t0"] - 0.3 <= st_ts <= w["t1"] + 0.5):
                    matched.append(o)
            scopes = []
            same_trace = 0
            total_cost = 0.0
            total_tokens = 0
            per_gen = []
            for o in matched:
                md = o.get("metadata") or {}
                sc_name = md.get("scope.name") or md.get("resourceAttributes.service.name") or "unknown"
                scopes.append(sc_name)
                if o.get("traceId") == app_tid:
                    same_trace += 1
                total_cost += float(o.get("totalCost") or 0)
                total_tokens += int((o.get("usageDetails") or {}).get("total", 0))
                per_gen.append({
                    "id": o.get("id"),
                    "traceId": o.get("traceId"),
                    "same_as_app_trace": o.get("traceId") == app_tid,
                    "name": o.get("name"),
                    "scope": sc_name,
                    "usageDetails": o.get("usageDetails"),
                    "totalCost": o.get("totalCost"),
                })
            tr = TRUTH[f"{kind}:{cname}"]
            tr_tok = tr["in"] + tr["out"]
            tr_cost = tr["cost"]
            cs = {
                "case": cname,
                "app_trace_id": app_tid,
                "gen_count": len(matched),
                "same_trace_count": same_trace,
                "scopes": scopes,
                "sum_tokens": total_tokens,
                "truth_tokens": tr_tok,
                "token_ratio": round(total_tokens / tr_tok, 3) if tr_tok else None,
                "sum_cost": round(total_cost, 9),
                "truth_cost": tr_cost,
                "cost_ratio": round(total_cost / tr_cost, 3) if tr_cost else None,
                "generations": per_gen,
            }
            case_summaries.append(cs)
            print(
                f"  [{cname}] gens={cs['gen_count']} (same_trace={same_trace}) "
                f"scopes={scopes} tokens={total_tokens}/{tr_tok} ({cs['token_ratio']}x) "
                f"cost=${total_cost:.6f}/${tr_cost:.6f} ({cs['cost_ratio']}x)"
            )

        all_out.append({
            "kind": kind,
            "stack": stack,
            "pkg_versions": payload["pkg_versions"],
            "cases": case_summaries,
        })
        time.sleep(2.5)

    out_path = DIR / "gateway_stack_results.json"
    out_path.write_text(json.dumps(all_out, indent=2, ensure_ascii=False) + "\n")
    print(f"\nWrote stack results to {out_path}")


if __name__ == "__main__":
    main()
