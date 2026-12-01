"""Independent verification (Fable) of the Grafana Cloud Agent Observability claims.

  python verify.py send   -> starts the repo mocks, sends the minimum scenarios, writes sent.json
  python verify.py read   -> reads cost / price / usage metrics + Tempo back, writes readback.json
  python verify.py report -> prints the comparison table (truth computed here, independently)

Traffic generation reuses ../run_one.py (unmodified). Readback and truth are my own.
Never prints tokens. Needs GRAFANA_OTLP_TOKEN / GRAFANA_READ_TOKEN / GRAFANA_INSTANCE_ID /
GRAFANA_URL in the environment (ao_common.load_secrets).
"""

import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SVC_DIR = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(SVC_DIR, "..", ".."))
sys.path.insert(0, SVC_DIR)
sys.path.insert(0, REPO)

import ao_common  # noqa: E402

PORTS = {"anthropic": 46031, "openai": 46032, "gemini": 46033}
OTEL = ["opentelemetry-sdk==1.45.3", "opentelemetry-exporter-otlp-proto-http==1.45.3"]
SDKS = ["anthropic==2.15.0", "openai==3.61.0", "google-genai==3.6.1"]
PKGS = {
    "sdk_only": SDKS + OTEL,
    "openllmetry": SDKS + OTEL + [
        "opentelemetry-instrumentation-anthropic==0.63.1",
        "opentelemetry-instrumentation-openai==0.63.1",
        "opentelemetry-instrumentation-google-generativeai==0.63.1",
    ],
    "openinference": SDKS + OTEL + [
        "openinference-instrumentation-anthropic==3.3.9",
        "openinference-instrumentation-openai==0.1.77",
        "openinference-instrumentation-google-genai==1.6.7",
    ],
    "agento11y": OTEL + ["agento11y==0.23.0", "agento11y-anthropic==0.23.0",
                         "agento11y-openai==0.23.0", "agento11y-gemini==0.23.0"],
}
OPENLIT = ["openlit==1.45.0"] + SDKS + OTEL

# slug, provider, stack, case, anthropic_otel_off, expected opted-in gen_ai spans
SCENARIOS = [
    # claim 1: one GenAI span per call
    ("c1-anth-sdk-cw", "anthropic", "sdk_only", "create/cache_write", False),
    ("c1-anth-sdk-cr", "anthropic", "sdk_only", "create/cache_read", False),
    ("c1-anth-ollm1-cr", "anthropic", "openllmetry", "create/cache_read", True),
    ("c1-oai-ollm-cached", "openai", "openllmetry", "chat/cached", False),
    ("c1-oai-ollm-reas", "openai", "openllmetry", "chat/reasoning", False),
    ("c1-gem-ollm-think", "gemini", "openllmetry", "generate/thinking", False),
    ("c1-gem-aosdk-think", "gemini", "agento11y", "generate/thinking", False),
    # claim 2a: two opted-in GenAI spans for one call
    ("c2a-anth-ollm2-cr", "anthropic", "openllmetry", "create/cache_read", False),
    ("c2a-anth-olit2-cr", "anthropic", "openlit", "create/cache_read", False),
    # claim 2b: 1-hour cache write
    ("c2b-anth-sdk-cw1h", "anthropic", "sdk_only", "create/cache_write_1h", False),
    ("c2b-anth-ollm1-cw1h", "anthropic", "openllmetry", "create/cache_write_1h", True),
    # claim 2c: OpenInference only (no gen_ai.* attributes)
    ("c2c-anth-oinf-cw", "anthropic", "openinference", "create/cache_write", True),
    ("c2c-oai-oinf-cached", "openai", "openinference", "chat/cached", False),
]

# Official list prices, USD per 1M tokens.
PRICE = {
    "anthropic": dict(inp=3.0, out=15.0, cr=0.30, cw5=3.75, cw1h=6.0),   # claude-sonnet-4-5
    "openai": dict(inp=1.25, out=10.0, cr=0.125, cw5=0, cw1h=0),         # gpt-5
    "gemini": dict(inp=1.25, out=10.0, cr=0.125, cw5=0, cw1h=0),         # gemini-2.5-pro
}
# Mock ground truth -> (fresh input, cache read, 5m write, 1h write, total billed output)
TRUTH = {
    ("anthropic", "create/cache_write"): (37, 0, 1900, 0, 111),
    ("anthropic", "create/cache_read"): (41, 1900, 13, 0, 123),
    ("anthropic", "create/cache_write_1h"): (37, 0, 0, 1900, 111),
    ("openai", "chat/cached"): (2006 - 1920, 1920, 0, 0, 300),
    ("openai", "chat/reasoning"): (120, 0, 0, 0, 900),
    ("gemini", "generate/thinking"): (120, 0, 0, 0, 260 + 640),
}


def truth_cost(provider, case):
    f, cr, cw5, cw1h, out = TRUTH[(provider, case)]
    p = PRICE[provider]
    return (f * p["inp"] + cr * p["cr"] + cw5 * p["cw5"] + cw1h * p["cw1h"] + out * p["out"]) / 1e6


def py_cmd(stack, openlit_py):
    if stack == "openlit":
        return [openlit_py]
    cmd = ["uv", "run", "-q", "--no-project"]
    for p in PKGS[stack]:
        cmd += ["--with", p]
    return cmd + ["python"]


def send():
    import mock_anthropic
    import mock_gemini
    import mock_openai

    run_id = time.strftime("%m%d%H%M%S")
    srvs = [mock_anthropic.serve(PORTS["anthropic"]), mock_openai.serve(PORTS["openai"]),
            mock_gemini.serve(PORTS["gemini"])]
    for s in srvs:
        threading.Thread(target=s.serve_forever, daemon=True).start()

    venv = os.path.join("/tmp", f"verify-fable-openlit-{run_id}")
    subprocess.run(["uv", "venv", "-q", venv], check=True)
    openlit_py = os.path.join(venv, "bin", "python")
    subprocess.run(["uv", "pip", "install", "-q", "--python", openlit_py, "--override",
                    os.path.join(SVC_DIR, "overrides.txt"), *OPENLIT], check=True)

    only = os.environ.get("VF_ONLY")
    runs = []
    try:
        for slug, prov, stack, case, off in SCENARIOS:
            if only and only not in slug:
                continue
            svc = f"vf-{run_id}-{slug}"
            cmd = [*py_cmd(stack, openlit_py), os.path.join(SVC_DIR, "run_one.py"), prov, stack, case,
                   f"http://127.0.0.1:{PORTS[prov]}", svc]
            if off:
                cmd.append("--anthropic-otel-off")
            p = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO)
            if p.returncode != 0:
                print(f"FAIL {svc} rc={p.returncode} {p.stderr[-800:]}", flush=True)
                runs.append({"slug": slug, "service_name": svc, "provider": prov, "stack": stack,
                             "case_id": case, "failed": True, "stderr": p.stderr[-800:]})
                continue
            d = json.loads(p.stdout.strip().splitlines()[-1])
            d["slug"] = slug
            d["stderr_tail"] = p.stderr.strip()[-600:]
            runs.append(d)
            print(f"SENT {svc}: spans={len(d['sent_spans'])} scopes={[s['scope'] for s in d['sent_spans']]} "
                  f"err={d['error']} flush={d['flush_ok']}", flush=True)
    finally:
        for s in srvs:
            s.shutdown()
        subprocess.run(["rm", "-rf", venv])
    path = os.path.join(HERE, f"sent-{run_id}.json")
    with open(path, "w") as f:
        json.dump({"run_id": run_id, "sent_at": int(time.time()), "runs": runs}, f, indent=1)
    print("saved", path)


def _result(res):
    return (res.get("data") or {}).get("result", []) if isinstance(res, dict) else res


def _scrub(result):
    if isinstance(result, list):
        for it in result:
            m = it.get("metric") if isinstance(it, dict) else None
            if isinstance(m, dict):
                for k in ("id", "org_id", "stack_id", "instance_id", "org_slug", "org_name", "name", "slug"):
                    if k in m:
                        m[k] = f"<{k}>"
    return result


def read(sent_files):
    secrets = ao_common.load_secrets()
    out = {"read_at": int(time.time()), "runs": []}
    for sf in sent_files:
        sent = json.load(open(sf))
        rid = sent["run_id"]
        st, res = ao_common.prom_query(
            "grafanacloud-prom",
            f'last_over_time({{__name__=~"agento11y_.*",gen_ai_agent_name=~"vf-{rid}-.*"}}[3h])', secrets=secrets)
        series = _result(res)
        print(f"run {rid}: prom status={st} series={len(series) if isinstance(series, list) else series}")
        for r in sent["runs"]:
            if r.get("failed"):
                continue
            mine = [s for s in series if s["metric"].get("gen_ai_agent_name") == r["service_name"]] \
                if isinstance(series, list) else []
            tempo = []
            for tid in sorted({s["trace_id"] for s in r["sent_spans"]}):
                tst, tsp = ao_common.wait_for_trace("grafanacloud-traces", tid, timeout=6, secrets=secrets)
                if tst == 200 and isinstance(tsp, list):
                    tempo += [{"scope": s["scope"], "name": s["name"],
                               "has_gen_ai": any(k.startswith("gen_ai.") for k in s["attributes"]),
                               "record_res": s["resource_attributes"].get("agento11y.record")} for s in tsp]
                else:
                    tempo.append({"error": tst})
            out["runs"].append({
                "slug": r["slug"], "service_name": r["service_name"], "provider": r["provider"],
                "stack": r["stack"], "case_id": r["case_id"],
                "sent_spans": [{"scope": s["scope"], "name": s["name"], "usage_attrs": s["usage_attrs"]}
                               for s in r["sent_spans"]],
                "captured_generations": r.get("captured_generations"),
                "metrics": [{"metric": s["metric"], "value": float(s["value"][1])} for s in mine],
                "tempo": tempo,
            })
    st, res = ao_common.prom_query("grafanacloud-prom",
                                   'last_over_time(agento11y_model_price_usd_per_1k_tokens[3h])', secrets=secrets)
    out["prices"] = [{"metric": s["metric"], "value": float(s["value"][1])} for s in _result(res)] \
        if st == 200 else {"status": st}
    usage = {}
    for name, expr in {
        "gen_items_per_second_now": 'grafanacloud_agent_observability_instance_generation_items_per_second',
        "gens_last_24h": 'sum(sum_over_time(grafanacloud_agent_observability_instance_generation_items_per_second[24h:1m]))*60',
        "gens_last_31d": 'sum(sum_over_time(grafanacloud_agent_observability_instance_generation_items_per_second[31d:1m]))*60',
        "ao_usage_metric_names": 'count by (__name__) ({__name__=~"grafanacloud_agent_observability.*"})',
        "ao_billing_like": 'count by (__name__) ({__name__=~"grafanacloud_.*(agent|generation|overage).*"})',
    }.items():
        st, res = ao_common.prom_query("grafanacloud-usage", expr, secrets=secrets)
        usage[name] = {"status": st, "result": _scrub(_result(res))}
    out["usage"] = usage
    with open(os.path.join(HERE, "readback.json"), "w") as f:
        json.dump(out, f, indent=1)
    print("saved readback.json")


def report():
    d = json.load(open(os.path.join(HERE, "readback.json")))
    for r in d["runs"]:
        cost = [m for m in r["metrics"] if m["metric"].get("__name__") == "agento11y_generation_cost_usd_total"]
        total = sum(m["value"] for m in cost)
        key = (r["provider"], r["case_id"])
        t = truth_cost(*key) if key in TRUTH else None
        ratio = f"{total / t:.4f}x" if t and cost else "-"
        other = {m["metric"].get("__name__") + "/" + str(m["metric"].get("gen_ai_token_type", "")): m["value"]
                 for m in r["metrics"] if m not in cost}
        print(f"{r['slug']:22s} sent={len(r['sent_spans'])} tempo={len(r['tempo'])} cost_series={len(cost)} "
              f"cost={total:.8f} truth={t if t is None else round(t, 8)} ratio={ratio}")
        for s in r["sent_spans"]:
            print("     span", s["scope"], {k: v for k, v in s["usage_attrs"].items() if "usage" in k or "token" in k})
        if other:
            print("     other", other)
    print("usage:", json.dumps(d["usage"])[:3000])


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "send":
        send()
    elif mode == "read":
        read(sys.argv[2:])
    else:
        report()
