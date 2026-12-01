"""SigNoz self-hosted scenario test runner (Phase 1 default + Phase 2 with pricing rules).

Runs the PROTOCOL.md minimum scenario set (plus key controls) against local SigNoz
(OTLP/HTTP on 45518, OTLP/gRPC on 45517), queries ClickHouse signoz_traces.signoz_index_v3
and SigNoz HTTP APIs (45580), and saves full raw results to industry/signoz/raw_scenarios.json.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))

import check
import check_gemini
import check_openai
import mock_anthropic
import mock_gemini
import mock_openai

SIGNOZ_API = os.environ.get("SIGNOZ_API", "http://127.0.0.1:45580")
CH_HTTP = os.environ.get("SIGNOZ_CH_HTTP", "http://127.0.0.1:45623")
OTLP_HTTP = os.environ.get("SIGNOZ_OTLP_HTTP", "http://127.0.0.1:45518/v1/traces")
OTLP_GRPC = os.environ.get("SIGNOZ_OTLP_GRPC", "http://127.0.0.1:45517")

MOCK_ANTH_PORT = int(os.environ.get("SIGNOZ_MOCK_ANTH_PORT", "45691"))
MOCK_OAI_PORT = int(os.environ.get("SIGNOZ_MOCK_OAI_PORT", "45692"))
MOCK_GEM_PORT = int(os.environ.get("SIGNOZ_MOCK_GEM_PORT", "45693"))

ROOT_EMAIL = "admin@tracecheck.local"
ROOT_PASS = "TraceCheck#Local123"

# Ground-truth official list prices (USD per 1M tokens) per README.md / PROTOCOL.md
# Note: mock_anthropic uses model="claude-sonnet-4-5" (3/15, cache_read 0.30, 5m write 3.75, 1h write 6.00)
# mock_openai uses model="gpt-5" (1.25/10, cache_read 0.125)
# mock_gemini uses model="gemini-2.5-pro" (1.25/10, cache_read 0.125)
TRUTH_PRICES = {
    "claude-sonnet-4-5": {"in": 3.0, "out": 15.0, "cache_read": 0.30, "cache_write_5m": 3.75, "cache_write_1h": 6.00},
    "gpt-5": {"in": 1.25, "out": 10.0, "cache_read": 0.125, "cache_write_5m": 0.0, "cache_write_1h": 0.0},
    "gemini-2.5-pro": {"in": 1.25, "out": 10.0, "cache_read": 0.125, "cache_write_5m": 0.0, "cache_write_1h": 0.0},
}


def truth_for(provider: str, case_id: str, scenario: str) -> dict:
    if provider == "anthropic":
        u = mock_anthropic.SCENARIOS[scenario]
        p = TRUTH_PRICES["claude-sonnet-4-5"]
        base_in = u["input_tokens"]
        cr = u["cache_read_input_tokens"]
        cw = u["cache_creation_input_tokens"]
        cc = u.get("cache_creation") or {}
        cw5 = cc.get("ephemeral_5m_input_tokens", cw)
        cw1h = cc.get("ephemeral_1h_input_tokens", 0)
        out = u["output_tokens"]
        reas = (u.get("output_tokens_details") or {}).get("thinking_tokens", 0)
        tot_in = base_in + cr + cw
        cost = (base_in * p["in"] + cr * p["cache_read"] + cw5 * p["cache_write_5m"]
                + cw1h * p["cache_write_1h"] + out * p["out"]) / 1e6
        return {
            "model": "claude-sonnet-4-5",
            "input": tot_in, "base_input": base_in, "cache_read": cr,
            "cache_write": cw, "cache_write_5m": cw5, "cache_write_1h": cw1h,
            "output": out, "reasoning": reas, "total": tot_in + out,
            "cost": round(cost, 9),
        }
    if provider == "openai":
        if case_id.startswith("chat_stream_no_usage"):
            return {
                "model": "gpt-5", "input": 0, "base_input": 0, "cache_read": 0,
                "cache_write": 0, "cache_write_5m": 0, "cache_write_1h": 0,
                "output": 0, "reasoning": 0, "total": 0, "cost": 0.0,
            }
        u = mock_openai.SCENARIOS[scenario]
        p = TRUTH_PRICES["gpt-5"]
        tot_in = u["prompt"]
        cr = u["cached"]
        base_in = tot_in - cr
        out = u["completion"]
        reas = u["reasoning"]
        cost = (base_in * p["in"] + cr * p["cache_read"] + out * p["out"]) / 1e6
        return {
            "model": "gpt-5",
            "input": tot_in, "base_input": base_in, "cache_read": cr,
            "cache_write": 0, "cache_write_5m": 0, "cache_write_1h": 0,
            "output": out, "reasoning": reas, "total": tot_in + out,
            "cost": round(cost, 9),
        }
    if provider == "gemini":
        u = mock_gemini.SCENARIOS[scenario]
        p = TRUTH_PRICES["gemini-2.5-pro"]
        tot_in = u["prompt"]
        cr = u["cached"]
        base_in = tot_in - cr
        out = u["candidates"] + u["thoughts"]
        reas = u["thoughts"]
        cost = (base_in * p["in"] + cr * p["cache_read"] + out * p["out"]) / 1e6
        return {
            "model": "gemini-2.5-pro",
            "input": tot_in, "base_input": base_in, "cache_read": cr,
            "cache_write": 0, "cache_write_5m": 0, "cache_write_1h": 0,
            "output": out, "reasoning": reas, "total": tot_in + out,
            "cost": round(cost, 9),
        }
    raise ValueError(provider)


def api_req(path: str, method: str = "GET", body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{SIGNOZ_API}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8").strip()
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace").strip()
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {"raw": raw}
        return e.code, parsed


def login_signoz() -> str:
    _, ctx = api_req(f"/api/v2/sessions/context?email={urllib.parse.quote(ROOT_EMAIL)}")
    org_id = ctx["data"]["orgs"][0]["id"]
    st, sess = api_req("/api/v2/sessions/email_password", "POST", {
        "email": ROOT_EMAIL, "password": ROOT_PASS, "orgId": org_id,
    })
    assert st == 200, f"Login failed: {st} {sess}"
    return sess["data"]["accessToken"]


def ch_query(sql: str) -> list[dict]:
    req = urllib.request.Request(
        f"{CH_HTTP}/?default_format=JSONEachRow",
        data=sql.encode("utf-8"),
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        text = resp.read().decode("utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def wait_for_spans(project: str, expected_min: int, timeout: float = 15.0) -> list[dict]:
    deadline = time.time() + timeout
    sql = (
        "SELECT trace_id, span_id, parent_span_id, name, "
        "attributes_number, attributes_string, attributes_bool, resources_string, "
        "toString(attributes) AS attributes_json "
        "FROM signoz_traces.signoz_index_v3 "
        f"WHERE resources_string['openinference.project.name'] = '{project}' "
        "ORDER BY timestamp, span_id"
    )
    rows: list[dict] = []
    while time.time() < deadline:
        rows = ch_query(sql)
        if len(rows) >= expected_min:
            time.sleep(0.5)
            rows = ch_query(sql)
            return rows
        time.sleep(0.5)
    return rows


def run_single(
    phase: str,
    provider: str,
    case_id: str,
    stack_name: str,
    base_url: str,
    protocol: str = "http",
    outer_span: bool = False,
) -> dict:
    project = f"tc-{phase}-{provider}-{case_id.replace('/', '_')}-{stack_name}-{protocol}"
    if outer_span:
        project += "-outer"

    env_backup = {k: os.environ.get(k) for k in (
        "TRACECHECK_OTLP_ENDPOINT", "TRACECHECK_OTLP_PROTOCOL",
        "TRACECHECK_ONLY", "TRACECHECK_PROJECT", "TRACECHECK_OUTER_SPAN",
        "TRACECHECK_BATCH",
    )}
    try:
        os.environ["TRACECHECK_OTLP_ENDPOINT"] = OTLP_GRPC if protocol == "grpc" else OTLP_HTTP
        if protocol == "grpc":
            os.environ["TRACECHECK_OTLP_PROTOCOL"] = "grpc"
        else:
            os.environ.pop("TRACECHECK_OTLP_PROTOCOL", None)
        os.environ["TRACECHECK_ONLY"] = case_id
        os.environ["TRACECHECK_PROJECT"] = project
        if outer_span:
            os.environ["TRACECHECK_OUTER_SPAN"] = "1"
        else:
            os.environ.pop("TRACECHECK_OUTER_SPAN", None)
        os.environ.pop("TRACECHECK_BATCH", None)

        extra_pkgs = ["opentelemetry-exporter-otlp-proto-grpc" if protocol == "grpc"
                      else "opentelemetry-exporter-otlp-proto-http"]

        if provider == "anthropic":
            stack = check.STACKS[stack_name]
        elif provider == "openai":
            stack = check_openai.STACKS[stack_name]
        elif provider == "gemini":
            stack = check_gemini.STACKS[stack_name]
        else:
            raise ValueError(provider)

        stderr_list: list[str] = []
        results = check.run(stack_name, base_url, extra_pkgs=extra_pkgs, stack=stack, stderr=stderr_list)
        # Filter exact case_id match (TRACECHECK_ONLY is substring match, e.g. create/cache_write matches create/cache_write_1h)
        matched = [r for r in results if r["case"] == case_id]
        assert len(matched) == 1, f"Expected 1 case for {case_id}, got {[r['case'] for r in results]}"
        rec = matched[0]
        # Wait for ALL spans sent in this subprocess (including any substring-matched cases that ran in same process)
        all_sent_ids = {s["id"] for r in results for s in r["spans"]}
        target_ids = {s["id"] for s in rec["spans"]}
        rows = wait_for_spans(project, len(all_sent_ids), timeout=15.0)
        target_rows = [row for row in rows if row["span_id"] in target_ids]
        truth = truth_for(provider, case_id, rec["scenario"])

        # Summarize stored token & cost attributes
        sum_num: dict[str, float] = {}
        stored_spans = []
        for row in target_rows:
            an = row.get("attributes_number") or {}
            astr = row.get("attributes_string") or {}
            interesting_num = {k: v for k, v in an.items()
                               if any(p in k for p in ("token", "cost", "gen_ai", "llm.", "anthropic."))}
            interesting_str = {k: (v[:120] + f"...({len(v)}B)" if len(v) > 120 else v)
                               for k, v in astr.items()
                               if any(p in k for p in ("model", "provider", "system", "operation", "token", "cost", "input.value", "output.value", "messages", "span.kind"))}
            for k, v in interesting_num.items():
                sum_num[k] = round(sum_num.get(k, 0.0) + float(v), 9)
            stored_spans.append({
                "trace_id": row["trace_id"],
                "span_id": row["span_id"],
                "parent_span_id": row["parent_span_id"],
                "name": row["name"],
                "num_attrs": interesting_num,
                "str_attrs": interesting_str,
                "has_input_value": "input.value" in astr,
                "has_output_value": "output.value" in astr,
                "has_gen_ai_input_messages": "gen_ai.input.messages" in astr,
                "has_gen_ai_output_messages": "gen_ai.output.messages" in astr,
            })

        return {
            "phase": phase,
            "project": project,
            "provider": provider,
            "case": case_id,
            "scenario": rec["scenario"],
            "stack": stack_name,
            "protocol": protocol,
            "outer_span": outer_span,
            "truth": truth,
            "sent_spans": rec["spans"],
            "sent_span_count": len(rec["spans"]),
            "sent_trace_count": len({s["trace"] for s in rec["spans"]}),
            "stored_span_count": len(target_rows),
            "stored_trace_count": len({r["trace_id"] for r in target_rows}),
            "stored_spans": stored_spans,
            "sum_num_attrs": sum_num,
            "stderr": stderr_list[0][-500:] if stderr_list else "",
        }
    finally:
        for k, v in env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def query_ai_dashboard_api(token: str, trace_ids: list[str], start_ms: int, end_ms: int) -> dict:
    """Execute the exact QBv5 queries from SigNoz's built-in AI Observability Overview dashboard."""
    in_list = ", ".join(f"'{t}'" for t in sorted(set(trace_ids)))
    base_filter = f"trace_id IN [{in_list}] AND gen_ai.request.model EXISTS"
    body = {
        "schemaVersion": "v1",
        "start": start_ms,
        "end": end_ms,
        "requestType": "scalar",
        "compositeQuery": {
            "queries": [
                {
                    "type": "builder_query",
                    "spec": {
                        "name": "A",
                        "signal": "traces",
                        "aggregations": [{"expression": "sum(gen_ai.usage.input_tokens)"}],
                        "filter": {"expression": base_filter},
                    },
                },
                {
                    "type": "builder_query",
                    "spec": {
                        "name": "B",
                        "signal": "traces",
                        "aggregations": [{"expression": "sum(gen_ai.usage.cache_read.input_tokens)"}],
                        "filter": {"expression": base_filter},
                    },
                },
                {
                    "type": "builder_query",
                    "spec": {
                        "name": "C",
                        "signal": "traces",
                        "aggregations": [{"expression": "sum(gen_ai.usage.output_tokens)"}],
                        "filter": {"expression": base_filter},
                    },
                },
                {
                    "type": "builder_query",
                    "spec": {
                        "name": "D",
                        "signal": "traces",
                        "aggregations": [{"expression": "sum(gen_ai.usage.cache_creation.input_tokens)"}],
                        "filter": {"expression": base_filter},
                    },
                },
                {
                    "type": "builder_query",
                    "spec": {
                        "name": "E",
                        "signal": "traces",
                        "aggregations": [{"expression": "sum(signoz.gen_ai.usage.tokens.cost)"}],
                        "filter": {"expression": base_filter},
                    },
                },
                {
                    "type": "builder_query",
                    "spec": {
                        "name": "G",
                        "signal": "traces",
                        "aggregations": [{"expression": "sum(gen_ai.usage.input_tokens) + sum(gen_ai.usage.output_tokens)"}],
                        "filter": {"expression": base_filter},
                    },
                },
                {
                    "type": "builder_query",
                    "spec": {
                        "name": "H",
                        "signal": "traces",
                        "aggregations": [{"expression": "count()"}],
                        "filter": {"expression": base_filter},
                    },
                },
                {
                    "type": "builder_formula",
                    "spec": {
                        "name": "F_cache_hit_ratio",
                        "expression": "(B/(A+B))*100",
                    },
                },
            ]
        },
    }
    st, resp = api_req("/api/v5/query_range", "POST", body, token=token)
    out = {"http_status": st}
    if st == 200 and resp.get("data", {}).get("data", {}).get("results"):
        for res in resp["data"]["data"]["results"]:
            qname = res.get("queryName")
            rows = res.get("data") or []
            out[qname] = rows[0][0] if rows and rows[0] else None
    else:
        out["raw"] = resp
    return out


def install_pricing_rules(token: str) -> dict:
    """Create official list-price rules via SigNoz's PUT /api/v1/llm_pricing_rules API."""
    rules_payload = {
        "rules": [
            {
                "modelName": "claude-sonnet-4-5",
                "provider": "anthropic",
                "modelPattern": ["claude-sonnet-4-5"],
                "unit": "per_million_tokens",
                "pricing": {
                    "input": 3.0,
                    "output": 15.0,
                    "cache": {"mode": "subtract", "read": 0.30, "write": 3.75},
                },
                "enabled": True,
            },
            {
                "modelName": "gpt-5",
                "provider": "openai",
                "modelPattern": ["gpt-5"],
                "unit": "per_million_tokens",
                "pricing": {
                    "input": 1.25,
                    "output": 10.0,
                    "cache": {"mode": "subtract", "read": 0.125, "write": 0.0},
                },
                "enabled": True,
            },
            {
                "modelName": "gemini-2.5-pro",
                "provider": "google",
                "modelPattern": ["gemini-2.5-pro"],
                "unit": "per_million_tokens",
                "pricing": {
                    "input": 1.25,
                    "output": 10.0,
                    "cache": {"mode": "subtract", "read": 0.125, "write": 0.0},
                },
                "enabled": True,
            },
        ]
    }
    t0 = time.monotonic()
    _, existing = api_req("/api/v1/llm_pricing_rules", token=token)
    if (existing.get("data") or {}).get("total", 0) >= 3:
        st, resp = 200, {"skipped": "already installed"}
    else:
        st, resp = api_req("/api/v1/llm_pricing_rules", "PUT", rules_payload, token=token)
        assert st in (200, 204), f"PUT /api/v1/llm_pricing_rules failed: {st} {resp}"
    # Wait for OpAMP to propagate rules into ind-signoz-ingester effective config
    propagated = False
    deadline = time.time() + 45.0
    effective_snippet = ""
    while time.time() < deadline:
        p = subprocess.run(
            ["docker", "exec", "ind-signoz-ingester", "cat", "/var/tmp/collector-config.yaml"],
            capture_output=True, text=True, check=False,
        )
        if "claude-sonnet-4-5" in p.stdout and "gpt-5" in p.stdout and "gemini-2.5-pro" in p.stdout:
            propagated = True
            # Give collector ~2s to finish reloading pipelines
            time.sleep(3.0)
            lines = p.stdout.splitlines()
            idx = next((i for i, l in enumerate(lines) if "signozllmpricing:" in l), 0)
            effective_snippet = "\n".join(lines[idx:idx + 55])
            break
        time.sleep(1.0)
    elapsed = round(time.monotonic() - t0, 2)
    _, list_resp = api_req("/api/v1/llm_pricing_rules", token=token)
    return {
        "create_status": st,
        "create_resp": resp,
        "propagated_to_collector": propagated,
        "propagation_elapsed_s": elapsed,
        "rules_list": list_resp,
        "collector_pricing_config": effective_snippet,
    }


def collect_pkg_versions() -> dict:
    pkgs = [
        "anthropic", "openai", "google-genai",
        "opentelemetry-sdk",
        "opentelemetry-exporter-otlp-proto-http",
        "opentelemetry-exporter-otlp-proto-grpc",
        "opentelemetry-instrumentation-anthropic",
        "opentelemetry-instrumentation-openai",
        "opentelemetry-instrumentation-google-generativeai",
        "openinference-instrumentation-anthropic",
        "openinference-instrumentation-openai",
        "openinference-instrumentation-google-genai",
    ]
    cmd = ["uv", "run", "-q", "--no-project"]
    for p in pkgs:
        cmd += ["--with", p]
    cmd += [
        "python", "-c",
        "import importlib.metadata, json; "
        f"pkgs = {pkgs!r}; "
        "print(json.dumps({p: importlib.metadata.version(p) for p in pkgs}))",
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


SCENARIO_MATRIX = [
    # Anthropic minimum set (PROTOCOL.md)
    ("anthropic", "create/cache_write", "openllmetry", "http", False),
    ("anthropic", "create/cache_write", "openinference", "http", False),
    ("anthropic", "create/cache_read", "openllmetry", "http", False),
    ("anthropic", "create/cache_read", "openllmetry", "http", True),  # OUTER_SPAN=1 control
    ("anthropic", "create/cache_read", "openinference", "http", False),
    ("anthropic", "create_stream/cumulative", "openllmetry", "http", False),
    ("anthropic", "create_stream/cumulative", "openinference", "http", False),
    ("anthropic", "create/thinking", "openllmetry", "http", False),
    ("anthropic", "create/thinking", "openinference", "http", False),
    ("anthropic", "create/cache_write_1h", "openllmetry", "http", False),
    ("anthropic", "create/cache_write_1h", "openinference", "http", False),
    ("anthropic", "create/cache_write_1h", "openllmetry", "grpc", False),  # gRPC cross-check
    ("anthropic", "create/cache_write_1h", "openinference", "grpc", False),  # gRPC cross-check
    ("anthropic", "create/cache_write_mixed", "openllmetry", "http", False),
    ("anthropic", "create/cache_write_mixed", "openinference", "http", False),
    # OpenAI minimum set (PROTOCOL.md)
    ("openai", "chat/cached", "openllmetry", "http", False),
    ("openai", "chat/cached", "openinference", "http", False),
    ("openai", "chat/reasoning", "openllmetry", "http", False),
    ("openai", "chat/reasoning", "openinference", "http", False),
    ("openai", "chat_stream_no_usage/cached", "openllmetry", "http", False),
    ("openai", "chat_stream_no_usage/cached", "openinference", "http", False),
    # Gemini minimum set + openllmetry control
    ("gemini", "generate/thinking", "openinference", "http", False),
    ("gemini", "generate/thinking", "openllmetry", "http", False),
]


def main() -> None:
    os.chdir(REPO_ROOT)
    s_anth = mock_anthropic.serve(MOCK_ANTH_PORT)
    s_oai = mock_openai.serve(MOCK_OAI_PORT)
    s_gem = mock_gemini.serve(MOCK_GEM_PORT)
    for srv in (s_anth, s_oai, s_gem):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    urls = {
        "anthropic": f"http://127.0.0.1:{MOCK_ANTH_PORT}",
        "openai": f"http://127.0.0.1:{MOCK_OAI_PORT}",
        "gemini": f"http://127.0.0.1:{MOCK_GEM_PORT}",
    }

    token = login_signoz()
    start_ms = int(time.time() * 1000) - 60_000

    print("=== Collecting client/instrumentor package versions ===", flush=True)
    pkg_versions = collect_pkg_versions()
    print(json.dumps(pkg_versions, indent=2), flush=True)

    skip_p1_send = "--phase2-only" in sys.argv
    phase1 = []
    if not skip_p1_send:
        print("\n=== Phase 1: Out-of-the-box default (0 pricing rules) ===", flush=True)
        for provider, case_id, stack_name, proto, outer in SCENARIO_MATRIX:
            rec = run_single("p1", provider, case_id, stack_name, urls[provider], proto, outer)
            phase1.append(rec)
            cost = rec["sum_num_attrs"].get("signoz.gen_ai.usage.tokens.cost", None)
            print(
                f"[P1] {provider:9s} {case_id:27s} {stack_name:13s} {proto:4s} outer={int(outer)} | "
                f"spans={rec['stored_span_count']}/{rec['sent_span_count']} | "
                f"in={rec['sum_num_attrs'].get('gen_ai.usage.input_tokens')} "
                f"out={rec['sum_num_attrs'].get('gen_ai.usage.output_tokens')} "
                f"cr={rec['sum_num_attrs'].get('gen_ai.usage.cache_read.input_tokens')} "
                f"cw={rec['sum_num_attrs'].get('gen_ai.usage.cache_creation.input_tokens')} "
                f"reas={rec['sum_num_attrs'].get('gen_ai.usage.reasoning.output_tokens')} "
                f"cost={cost}",
                flush=True,
            )
    else:
        print("\n=== Phase 1: Reading existing P1 spans from ClickHouse ===", flush=True)
        for provider, case_id, stack_name, proto, outer in SCENARIO_MATRIX:
            project = (
                f"tc-p1-{provider}-{case_id.replace('/', '_')}-{stack_name}-{proto}"
                + ("-outer" if outer else "")
            )
            rows = ch_query(
                "SELECT trace_id, span_id, parent_span_id, name, "
                "attributes_number, attributes_string, attributes_bool "
                "FROM signoz_traces.signoz_index_v3 "
                f"WHERE resources_string['openinference.project.name'] = '{project}' "
                "ORDER BY timestamp, span_id"
            )
            phase1.append({
                "phase": "p1",
                "project": project,
                "provider": provider,
                "case": case_id,
                "stack": stack_name,
                "protocol": proto,
                "outer_span": outer,
                "stored_span_count": len(rows),
                "stored_trace_count": len({r["trace_id"] for r in rows}),
                "has_any_cost": any("signoz.gen_ai.usage.tokens.cost" in (r.get("attributes_number") or {}) for r in rows),
            })

    time.sleep(1.0)
    st_unmapped, unmapped_p1 = api_req("/api/v1/llm_pricing_rules/unmapped_models", token=token)
    print(f"\n[P1] unmapped_models ({st_unmapped}): {unmapped_p1}", flush=True)

    print("\n=== Installing official list-price rules via API ===", flush=True)
    pricing_setup = install_pricing_rules(token)
    print(f"Pricing setup: status={pricing_setup['create_status']}, propagated={pricing_setup['propagated_to_collector']} ({pricing_setup['propagation_elapsed_s']}s)", flush=True)

    # Check if Phase 1 spans were retroactively priced (expect: NO)
    p1_sample_proj = phase1[0]["project"]
    p1_retro_rows = ch_query(
        "SELECT span_id, attributes_number['signoz.gen_ai.usage.tokens.cost'] AS cost "
        "FROM signoz_traces.signoz_index_v3 "
        f"WHERE resources_string['openinference.project.name'] = '{p1_sample_proj}'"
    )
    print(f"[Retroactive check on {p1_sample_proj}]: {p1_retro_rows}", flush=True)

    print("\n=== Phase 2: With official list-price rules active in OpAMP ===", flush=True)
    phase2 = []
    for provider, case_id, stack_name, proto, outer in SCENARIO_MATRIX:
        rec = run_single("p2", provider, case_id, stack_name, urls[provider], proto, outer)
        end_ms = int(time.time() * 1000) + 60_000
        tids = [s["trace_id"] for s in rec["stored_spans"]]
        rec["dashboard_api"] = query_ai_dashboard_api(token, tids, start_ms, end_ms) if tids else {}
        phase2.append(rec)
        cost = rec["sum_num_attrs"].get("signoz.gen_ai.usage.tokens.cost", 0.0)
        truth_cost = rec["truth"]["cost"]
        ratio = f"{cost / truth_cost:.3f}x" if truth_cost > 0 else ("0" if cost == 0 else "INF")
        hr = rec["dashboard_api"].get("F_cache_hit_ratio")
        print(
            f"[P2] {provider:9s} {case_id:27s} {stack_name:13s} {proto:4s} outer={int(outer)} | "
            f"spans={rec['stored_span_count']}/{rec['sent_span_count']} | "
            f"cost=${cost:.6f} vs ${truth_cost:.6f} ({ratio}) | "
            f"api_cost={rec['dashboard_api'].get('E')} api_tot_tok={rec['dashboard_api'].get('G')} hit_ratio={hr}",
            flush=True,
        )

    st_unmapped2, unmapped_p2 = api_req("/api/v1/llm_pricing_rules/unmapped_models", token=token)
    print(f"\n[P2] unmapped_models ({st_unmapped2}): {unmapped_p2}", flush=True)

    out_data = {
        "pkg_versions": pkg_versions,
        "phase1_unmapped_models": {"status": st_unmapped, "body": unmapped_p1},
        "phase1_scenarios": phase1,
        "pricing_setup": pricing_setup,
        "phase1_retroactive_check": p1_retro_rows,
        "phase2_unmapped_models": {"status": st_unmapped2, "body": unmapped_p2},
        "phase2_scenarios": phase2,
    }
    out_path = HERE / "raw_scenarios.json"
    out_path.write_text(json.dumps(out_data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved {out_path}", flush=True)


if __name__ == "__main__":
    main()
