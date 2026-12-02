"""Test New Relic Python APM Agent (newrelic==14.3.0) with AI Monitoring enabled
against local tracecheck mocks (Anthropic, OpenAI, Gemini), then read back
LlmChatCompletionSummary, LlmChatCompletionMessage, and Span events via NerdGraph NRQL.

Credentials are loaded in memory only from ~/.tracecheck-secrets/newrelic.env.
"""

import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import nr_common

# Load secrets in memory and set New Relic agent env vars BEFORE importing/initializing newrelic
RUN_ID = time.strftime("%m%d%H%M%S")
APP_NAME = f"nr-aim-{RUN_ID}"
SECRETS = nr_common.load_secrets()

os.environ["NEW_RELIC_LICENSE_KEY"] = SECRETS["NEW_RELIC_LICENSE_KEY"]
os.environ["NEW_RELIC_APP_NAME"] = APP_NAME
os.environ["NEW_RELIC_MONITOR_MODE"] = "true"
os.environ["NEW_RELIC_AI_MONITORING_ENABLED"] = "true"
os.environ["NEW_RELIC_AI_MONITORING_RECORD_CONTENT_ENABLED"] = "true"
os.environ["NEW_RELIC_DISTRIBUTED_TRACING_ENABLED"] = "true"
os.environ["NEW_RELIC_STARTUP_TIMEOUT"] = "20.0"
os.environ["NEW_RELIC_SHUTDOWN_TIMEOUT"] = "20.0"
os.environ["NEW_RELIC_LOG"] = "stderr"
os.environ["NEW_RELIC_LOG_LEVEL"] = "warning"

import newrelic
import newrelic.agent

newrelic.agent.initialize()

# Import provider SDKs AFTER newrelic.agent.initialize() so import hooks attach
import anthropic
import openai
from google import genai
from google.genai import types

import mock_anthropic
import mock_gemini
import mock_openai

LONG_SYSTEM = "You are a helpful assistant. " * 300


def run_anthropic(base_url: str, case_id: str):
    client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
    cases = {
        "create/cache_write": ("create", "cache_write", None),
        "create/cache_read": ("create", "cache_read", None),
        "create_stream/cumulative": ("create_stream", "cache_read", "cumulative"),
        "create/thinking": ("create", "thinking", None),
        "create/cache_write_1h": ("create", "cache_write_1h", None),
    }
    mode, scenario, delta_style = cases[case_id]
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
    else:
        for _ in client.messages.create(stream=True, **kwargs):
            pass


def run_openai(base_url: str, case_id: str):
    client = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")
    cases = {
        "chat/cached": ("chat", "cached"),
        "chat/reasoning": ("chat", "reasoning"),
        "chat_stream_no_usage/cached": ("chat_stream", "cached"),
        "chat_stream_usage/cached": ("chat_stream_usage", "cached"),
        "responses/reasoning": ("responses", "reasoning"),
    }
    mode, scenario = cases[case_id]
    headers = {"x-tracecheck-scenario": scenario}
    msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]
    kw = dict(model="gpt-5", extra_headers=headers)
    if mode == "chat":
        client.chat.completions.create(messages=msgs, **kw)
    elif mode == "chat_stream":
        for _ in client.chat.completions.create(messages=msgs, stream=True, **kw):
            pass
    elif mode == "chat_stream_usage":
        for _ in client.chat.completions.create(
            messages=msgs, stream=True, stream_options={"include_usage": True}, **kw
        ):
            pass
    elif mode == "responses":
        client.responses.create(instructions=LONG_SYSTEM, input="hi", **kw)


def run_gemini(base_url: str, case_id: str):
    scenario = "cached" if case_id == "generate/cached" else "thinking"
    headers = {"x-tracecheck-scenario": scenario}
    client = genai.Client(
        api_key="test-key",
        http_options=types.HttpOptions(base_url=base_url, headers=headers),
    )
    config = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
    client.models.generate_content(model="gemini-2.5-pro", contents="hi", config=config)


SCENARIOS = [
    ("anthropic", "create/cache_write", "aim-anth-cw"),
    ("anthropic", "create/cache_read", "aim-anth-cr"),
    ("anthropic", "create_stream/cumulative", "aim-anth-stream"),
    ("anthropic", "create/thinking", "aim-anth-think"),
    ("anthropic", "create/cache_write_1h", "aim-anth-cw1h"),
    ("openai", "chat/cached", "aim-oai-cached"),
    ("openai", "chat/reasoning", "aim-oai-reas"),
    ("openai", "chat_stream_no_usage/cached", "aim-oai-nousg"),
    ("openai", "chat_stream_usage/cached", "aim-oai-strusg"),
    ("openai", "responses/reasoning", "aim-oai-respreas"),
    ("gemini", "generate/cached", "aim-gem-cached"),
    ("gemini", "generate/thinking", "aim-gem-think"),
]


def main():
    print(f"New Relic Python Agent {newrelic.version}, appName={APP_NAME}", flush=True)
    app = newrelic.agent.register_application(timeout=20.0)
    print(f"Agent registered: active={app.active}", flush=True)

    srv_a = mock_anthropic.serve(nr_common.PORT_NR_ANTHROPIC)
    srv_o = mock_openai.serve(nr_common.PORT_NR_OPENAI)
    srv_g = mock_gemini.serve(nr_common.PORT_NR_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    base_urls = {
        "anthropic": f"http://127.0.0.1:{nr_common.PORT_NR_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{nr_common.PORT_NR_OPENAI}",
        "gemini": f"http://127.0.0.1:{nr_common.PORT_NR_GEMINI}",
    }

    run_log = []
    for prov, case_id, slug in SCENARIOS:
        err = None
        with newrelic.agent.BackgroundTask(app, name=f"llm/{slug}"):
            newrelic.agent.add_custom_attribute("llm.case_id", slug)
            newrelic.agent.add_custom_attribute("llm.provider_case", f"{prov}:{case_id}")
            try:
                if prov == "anthropic":
                    run_anthropic(base_urls[prov], case_id)
                elif prov == "openai":
                    run_openai(base_urls[prov], case_id)
                elif prov == "gemini":
                    run_gemini(base_urls[prov], case_id)
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
        run_log.append({"provider": prov, "case_id": case_id, "slug": slug, "error": err})
        print(f"  RAN {slug} ({prov}/{case_id}): err={err}", flush=True)

    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()

    print("Shutting down New Relic agent to flush harvest...", flush=True)
    newrelic.agent.shutdown_agent(timeout=20.0)
    print("Waiting 45s for New Relic ingestion...", flush=True)
    time.sleep(45)

    q_sum = f"FROM LlmChatCompletionSummary SELECT * WHERE appName = '{APP_NAME}' SINCE 1 hour ago LIMIT 100"
    st_s, sums, err_s = nr_common.wait_for_nrql(q_sum, min_rows=len(SCENARIOS), timeout=60, poll_interval=5.0)
    print(f"LlmChatCompletionSummary readback: st={st_s} count={len(sums)}/{len(SCENARIOS)} err={err_s}", flush=True)

    q_msg = f"FROM LlmChatCompletionMessage SELECT * WHERE appName = '{APP_NAME}' SINCE 1 hour ago LIMIT 100"
    st_m, msgs, err_m = nr_common.nerdgraph_nrql(q_msg)
    print(f"LlmChatCompletionMessage readback: st={st_m} count={len(msgs or [])} err={err_m}", flush=True)

    q_sp = f"FROM Span SELECT * WHERE appName = '{APP_NAME}' SINCE 1 hour ago LIMIT 100"
    st_sp, spans, err_sp = nr_common.nerdgraph_nrql(q_sp)
    print(f"APM Span readback: st={st_sp} count={len(spans or [])} err={err_sp}", flush=True)

    q_tx = f"FROM Transaction SELECT * WHERE appName = '{APP_NAME}' SINCE 1 hour ago LIMIT 100"
    st_tx, txs, err_tx = nr_common.nerdgraph_nrql(q_tx)
    print(f"APM Transaction readback: st={st_tx} count={len(txs or [])} err={err_tx}", flush=True)

    clean_sums = [nr_common.sanitize_record(r) for r in (sums or [])]
    clean_msgs = [nr_common.sanitize_record(r) for r in (msgs or [])]
    clean_spans = [nr_common.sanitize_record(r) for r in (spans or [])]
    clean_txs = [nr_common.sanitize_record(r) for r in (txs or [])]

    for r in sorted(clean_sums, key=lambda x: str(x.get("llm.case_id", ""))):
        toks = {k: v for k, v in r.items() if "token" in k or k in (
            "llm.case_id", "llm.provider_case", "vendor", "request.model", "response.model",
            "response.number_of_messages", "response.choices.finish_reason", "error", "ingest_source",
        )}
        print("  SUMMARY:", json.dumps(toks, sort_keys=True), flush=True)

    out = {
        "run_id": RUN_ID,
        "app_name": APP_NAME,
        "newrelic_agent_version": newrelic.version,
        "run_log": run_log,
        "summaries": clean_sums,
        "messages": clean_msgs,
        "spans": clean_spans,
        "transactions": clean_txs,
    }
    out_path = os.path.join(HERE, "raw_nr_ai_monitoring_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(f"Saved {out_path}", flush=True)


if __name__ == "__main__":
    main()
