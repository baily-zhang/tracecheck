"""Isolated per-stack verification against OpenLIT Platform 2.2.0 HTTP APIs.

Truncates ClickHouse tables before each isolated run so every dashboard API
(total_usage_cost, prompttokens, completiontokens, totaltokens, total_requests,
average tokens/cost) reflects ONLY that single stack/scenario, revealing the
exact numbers a user sees in OpenLIT UI.
"""

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(OUT_DIR))

import check
import check_gemini
import check_openai
import mock_anthropic
import mock_gemini
import mock_openai
from test_backend import CH_URL, OTLP_HTTP, VENV_DEFAULT, VENV_LATEST, ch_exec, ch_query, run_stack, wait_for_traces
from test_platform_api import OpenLITClient


def clear_ch() -> None:
    for tbl in ("otel_traces", "otel_traces_trace_id_ts", "openlit_llm_rollups"):
        ch_exec(f"TRUNCATE TABLE IF EXISTS openlit.{tbl}")


def snapshot_platform(client: OpenLITClient) -> dict:
    now = datetime.now(timezone.utc)
    tl = {
        "start": (now - timedelta(hours=1)).isoformat(),
        "end": (now + timedelta(minutes=5)).isoformat(),
        "type": "24H",
    }
    res = {}
    res["ch_span_count"] = ch_query("SELECT count() AS c FROM openlit.otel_traces")[0]["c"]
    res["ch_sums"] = ch_query("""
        SELECT
            count() AS spans,
            sum(toInt64OrZero(SpanAttributes['gen_ai.usage.input_tokens'])) AS sum_in,
            sum(toInt64OrZero(SpanAttributes['gen_ai.usage.output_tokens'])) AS sum_out,
            sum(toInt64OrZero(SpanAttributes['gen_ai.usage.total_tokens'])) AS sum_total_attr,
            sum(toInt64OrZero(SpanAttributes['gen_ai.client.token.usage'])) AS sum_client_usage,
            sum(toInt64OrZero(SpanAttributes['gen_ai.usage.cache_read.input_tokens'])) AS sum_cache_read,
            sum(toInt64OrZero(SpanAttributes['gen_ai.usage.cache_write.input_tokens'])) AS sum_cache_write,
            sum(toInt64OrZero(SpanAttributes['gen_ai.usage.cache_creation.input_tokens'])) AS sum_cache_creation,
            sum(toFloat64OrZero(SpanAttributes['gen_ai.usage.cost'])) AS sum_cost
        FROM openlit.otel_traces
    """)[0]

    for name, ep, extra in [
        ("request_total_llm", "/api/metrics/request/total", {"operationType": "llm"}),
        ("cost_total", "/api/metrics/llm/cost/total", {}),
        ("cost_avg", "/api/metrics/llm/cost/request/average", {}),
        ("cost_by_model", "/api/metrics/llm/cost/model", {}),
        ("token_time", "/api/metrics/llm/token/time", {}),
        ("token_avg_prompt", "/api/metrics/llm/token/request/average", {"type": "prompt"}),
        ("token_avg_completion", "/api/metrics/llm/token/request/average", {"type": "completion"}),
        ("token_avg_total", "/api/metrics/llm/token/request/average", {"type": "total"}),
        ("requests_list", "/api/metrics/request", {"limit": 50, "offset": 0}),
    ]:
        code, body = client.post_json(ep, {"timeLimit": tl, **extra})
        if name == "requests_list" and isinstance(body, dict):
            res[name] = {
                "status": code,
                "total": body.get("total"),
                "count": len(body.get("records") or []),
            }
        else:
            res[name] = {"status": code, "body": body}
    return res


def run_special_inline(py_exe: str, code: str) -> str:
    proc = subprocess.run([py_exe, "-c", code], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"inline script failed:\n{proc.stderr[-1500:]}")
    return proc.stdout


def main() -> None:
    srv_a = mock_anthropic.serve(42501)
    srv_o = mock_openai.serve(42502)
    srv_g = mock_gemini.serve(42503)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    client = OpenLITClient()
    if not client.login_default_user():
        raise SystemExit("login failed")

    url_a = "http://127.0.0.1:42501"
    url_o = "http://127.0.0.1:42502"
    url_g = "http://127.0.0.1:42503"

    # Focused single-case & batch isolated API checks
    tests = [
        # Finding #18 in isolation: single cache_read & cache_write on Anthropic
        ("anth_openlit_cache_read_no_sdk", url_a, check.STACKS["openlit"], "create/cache_read", VENV_LATEST, {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        ("anth_openlit_cache_write_no_sdk", url_a, check.STACKS["openlit"], "create/cache_write", VENV_LATEST, {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        ("anth_openlit_cache_read_with_sdk_dup", url_a, check.STACKS["openlit"], "create/cache_read", VENV_LATEST, {}),
        ("anth_openlit_default_cache_read", url_a, check.STACKS["openlit"], "create/cache_read", VENV_DEFAULT, {}),
        ("anth_openlit_cache_write_1h_no_sdk", url_a, check.STACKS["openlit"], "create/cache_write_1h", VENV_LATEST, {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        # OpenLLMetry & OpenInference on Anthropic
        ("anth_openllmetry_5cases", url_a, check.STACKS["openllmetry"], "create/cache_write,create/cache_read,create_stream/cumulative,create/thinking,create/cache_write_1h", None, {}),
        ("anth_openllmetry_no_sdk_cache_read", url_a, check.STACKS["openllmetry"], "create/cache_read", None, {"ANTHROPIC_OPEN_TELEMETRY": "false"}),
        ("anth_openinference_5cases", url_a, check.STACKS["openinference"], "create/cache_write,create/cache_read,create_stream/cumulative,create/thinking,create/cache_write_1h", None, {}),
        # Finding #19 in isolation: OpenAI stream without include_usage
        ("openai_openlit_stream_no_usage", url_o, check_openai.STACKS["openlit"], "chat_stream_no_usage/cached", VENV_LATEST, {}),
        ("openai_openlit_chat_cached", url_o, check_openai.STACKS["openlit"], "chat/cached", VENV_LATEST, {}),
        ("openai_openllmetry_3cases", url_o, check_openai.STACKS["openllmetry"], "chat/cached,chat/reasoning,chat_stream_no_usage/cached", None, {}),
        ("openai_openinference_3cases", url_o, check_openai.STACKS["openinference"], "chat/cached,chat/reasoning,chat_stream_no_usage/cached", None, {}),
        # Gemini thinking bug in isolation
        ("gemini_openlit_thinking", url_g, (["openlit"], ["google-genai", "openlit"], "gemini"), "generate/thinking", VENV_LATEST, {}),
        ("gemini_openlit_cached", url_g, (["openlit"], ["google-genai", "openlit"], "gemini"), "generate/cached", VENV_LATEST, {}),
        ("gemini_openinference_thinking", url_g, check_gemini.STACKS["openinference"], "generate/thinking", None, {}),
    ]

    results = {}
    for name, url, stack_def, only, py_ov, extra_env in tests:
        clear_ch()
        sent = run_stack(name, url, stack_def, only, python_override=py_ov, extra_env=extra_env)
        tids = {s["trace"] for c in sent for s in c["spans"] if s.get("trace")}
        wait_for_traces(tids)
        snap = snapshot_platform(client)
        results[name] = {"sent_cases": len(sent), "sent_spans": sum(len(c["spans"]) for c in sent), "platform": snap}
        tt = (snap["token_time"]["body"].get("data") or [{}])[0] if isinstance(snap["token_time"]["body"], dict) else {}
        cost = (snap["cost_total"]["body"].get("data") or [{}])[0] if isinstance(snap["cost_total"]["body"], dict) else {}
        avg_tot = (snap["token_avg_total"]["body"].get("data") or [{}])[0] if isinstance(snap["token_avg_total"]["body"], dict) else {}
        req_tot = (snap["request_total_llm"]["body"].get("data") or [{}])[0] if isinstance(snap["request_total_llm"]["body"], dict) else {}
        print(
            f"{name:38s} | spans={int(snap['ch_span_count']):2d} req_llm={req_tot.get('total_requests')} "
            f"| API prompt={tt.get('prompttokens')} comp={tt.get('completiontokens')} total={tt.get('totaltokens')} avg_tot={avg_tot.get('total_tokens')} "
            f"| API cost={cost.get('total_usage_cost')}",
            flush=True,
        )

    # Extra 1: Native openlit.init(otlp_endpoint=...) with default settings (batch=False, metrics enabled)
    clear_ch()
    run_special_inline(VENV_LATEST, f"""
import os, time
os.environ['ANTHROPIC_OPEN_TELEMETRY'] = 'false'
import openlit
openlit.init(otlp_endpoint='http://127.0.0.1:42418', disable_batch=True, application_name='native-openlit-init')
import openai
c = openai.OpenAI(api_key='test-key', base_url='{url_o}/v1')
c.chat.completions.create(model='gpt-5', messages=[{{'role':'user','content':'hi'}}], extra_headers={{'x-tracecheck-scenario':'cached'}})
from opentelemetry import trace
trace.get_tracer_provider().force_flush()
time.sleep(1.5)
""")
    time.sleep(1.5)
    results["native_openlit_init_openai_cached"] = {"platform": snapshot_platform(client)}
    print("native_openlit_init_openai_cached:", json.dumps(results["native_openlit_init_openai_cached"]["platform"]["token_time"]), results["native_openlit_init_openai_cached"]["platform"]["cost_total"])

    # Extra 2: Offline / unreachable pricing_json -> cost becomes 0
    clear_ch()
    run_special_inline(VENV_LATEST, f"""
import os, time
os.environ['ANTHROPIC_OPEN_TELEMETRY'] = 'false'
import openlit
openlit.init(otlp_endpoint='http://127.0.0.1:42418', disable_batch=True, disable_metrics=True, pricing_json='/nonexistent/pricing.json')
import openai
c = openai.OpenAI(api_key='test-key', base_url='{url_o}/v1')
c.chat.completions.create(model='gpt-5', messages=[{{'role':'user','content':'hi'}}], extra_headers={{'x-tracecheck-scenario':'cached'}})
from opentelemetry import trace
trace.get_tracer_provider().force_flush()
time.sleep(1.0)
""")
    time.sleep(1.5)
    results["openlit_unreachable_pricing_json"] = {"platform": snapshot_platform(client)}
    print("openlit_unreachable_pricing_json:", results["openlit_unreachable_pricing_json"]["platform"]["cost_total"], results["openlit_unreachable_pricing_json"]["platform"]["ch_sums"])

    # Extra 3: Parent + child nested spans both carrying gen_ai.usage.* & gen_ai.usage.cost (finding #20)
    clear_ch()
    run_special_inline(VENV_LATEST, f"""
import time
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
import openlit

prov = TracerProvider(resource=Resource.create({{'service.name': 'nested-test'}}))
prov.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(endpoint='{OTLP_HTTP}')))
trace.set_tracer_provider(prov)
openlit.init(disable_metrics=True, disable_events=True, disable_batch=True)
import openai
c = openai.OpenAI(api_key='test-key', base_url='{url_o}/v1')
tracer = trace.get_tracer('app.manual')
with tracer.start_as_current_span('chat gpt-5') as sp:
    resp = c.chat.completions.create(model='gpt-5', messages=[{{'role':'user','content':'hi'}}], extra_headers={{'x-tracecheck-scenario':'cached'}})
    sp.set_attribute('gen_ai.operation.name', 'chat')
    sp.set_attribute('gen_ai.request.model', 'gpt-5')
    sp.set_attribute('gen_ai.usage.input_tokens', resp.usage.prompt_tokens)
    sp.set_attribute('gen_ai.usage.output_tokens', resp.usage.completion_tokens)
    sp.set_attribute('gen_ai.usage.total_tokens', resp.usage.total_tokens)
    sp.set_attribute('gen_ai.usage.cost', 0.0033475)
prov.force_flush()
prov.shutdown()
""")
    time.sleep(1.5)
    results["nested_parent_child_cost_dedup"] = {"platform": snapshot_platform(client)}
    print("nested_parent_child_cost_dedup:", results["nested_parent_child_cost_dedup"]["platform"]["token_time"], results["nested_parent_child_cost_dedup"]["platform"]["cost_total"])

    out_path = OUT_DIR / "raw_api_isolated.json"
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False))
    print(f"\nSaved isolated API results to {out_path}")

    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()


if __name__ == "__main__":
    main()
