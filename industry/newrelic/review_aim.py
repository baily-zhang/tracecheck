"""Independent cross-check (REVIEW.md): New Relic Python agent AI Monitoring, fresh appName.

Run with /tmp/ind-newrelic-agent-venv/bin/python. Reuses the scenario drivers of
test_nr_ai_monitoring.py by importing them is not possible (module initializes the agent at
import with its own appName), so the three drivers needed are re-declared minimally here.
"""

import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path[:0] = [HERE, REPO]

import nr_common

RUN_ID = "rv" + time.strftime("%m%d%H%M%S")
APP_NAME = f"nrrv-aim-{RUN_ID}"
_S = nr_common.load_secrets()
os.environ.update({
    "NEW_RELIC_LICENSE_KEY": _S["NEW_RELIC_LICENSE_KEY"],
    "NEW_RELIC_APP_NAME": APP_NAME,
    "NEW_RELIC_MONITOR_MODE": "true",
    "NEW_RELIC_AI_MONITORING_ENABLED": "true",
    "NEW_RELIC_AI_MONITORING_RECORD_CONTENT_ENABLED": "true",
    "NEW_RELIC_DISTRIBUTED_TRACING_ENABLED": "true",
    "NEW_RELIC_STARTUP_TIMEOUT": "20.0",
    "NEW_RELIC_SHUTDOWN_TIMEOUT": "20.0",
    "NEW_RELIC_LOG": "stderr",
    "NEW_RELIC_LOG_LEVEL": "error",
})
del _S

import newrelic.agent

newrelic.agent.initialize()

import anthropic
import openai
from google import genai
from google.genai import types

import mock_anthropic
import mock_gemini
import mock_openai

LONG_SYSTEM = "You are a helpful assistant. " * 300
PORT_A, PORT_O, PORT_G = 46241, 46242, 46243


def anth_cache_write():
    anthropic.Anthropic(api_key="test-key", base_url=f"http://127.0.0.1:{PORT_A}").messages.create(
        model="claude-sonnet-4-5", max_tokens=200,
        system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": "hi"}],
        extra_headers={"x-tracecheck-scenario": "cache_write"})


def oai_stream_no_usage():
    c = openai.OpenAI(api_key="test-key", base_url=f"http://127.0.0.1:{PORT_O}/v1")
    for _ in c.chat.completions.create(model="gpt-5", stream=True,
                                       messages=[{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}],
                                       extra_headers={"x-tracecheck-scenario": "cached"}):
        pass


def gem_thinking():
    c = genai.Client(api_key="test-key", http_options=types.HttpOptions(
        base_url=f"http://127.0.0.1:{PORT_G}", headers={"x-tracecheck-scenario": "thinking"}))
    c.models.generate_content(model="gemini-2.5-pro", contents="hi",
                              config=types.GenerateContentConfig(system_instruction=LONG_SYSTEM))


SCENARIOS = [("rv-anth-cw", anth_cache_write), ("rv-oai-nousg", oai_stream_no_usage), ("rv-gem-think", gem_thinking)]


def main():
    app = newrelic.agent.register_application(timeout=20.0)
    servers = [mock_anthropic.serve(PORT_A), mock_openai.serve(PORT_O), mock_gemini.serve(PORT_G)]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    log = []
    for slug, fn in SCENARIOS:
        err = None
        with newrelic.agent.BackgroundTask(app, name=f"llm/{slug}"):
            newrelic.agent.add_custom_attribute("llm.case_id", slug)
            try:
                fn()
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
        log.append({"slug": slug, "error": err})
        print("RAN", slug, err, flush=True)
    for s in servers:
        s.shutdown()
    newrelic.agent.shutdown_agent(timeout=20.0)
    time.sleep(40)

    _, sums, _ = nr_common.wait_for_nrql(
        f"FROM LlmChatCompletionSummary SELECT * WHERE appName = '{APP_NAME}' SINCE 1 hour ago LIMIT 100", min_rows=3, timeout=120, poll_interval=6)
    _, msgs, _ = nr_common.nerdgraph_nrql(
        f"FROM LlmChatCompletionMessage SELECT * WHERE appName = '{APP_NAME}' SINCE 1 hour ago LIMIT 100")
    out = {"run_id": RUN_ID, "app_name": APP_NAME, "log": log, "summaries": [], "messages": []}
    for x in sums or []:
        out["summaries"].append({k: v for k, v in x.items()
                                 if "token" in k or k in ("llm.case_id", "vendor", "request.model", "ingest_source", "response.number_of_messages")})
    for x in msgs or []:
        c = x.get("content")
        out["messages"].append({"llm.case_id": x.get("llm.case_id"), "role": x.get("role"), "token_count": x.get("token_count"),
                                "is_response": x.get("is_response"), "content_chars": len(c) if isinstance(c, str) else None,
                                "keys": sorted(k for k in x if "token" in k or "estimat" in k.lower())})
    out["messages"].sort(key=lambda m: (str(m["llm.case_id"]), str(m["role"])))
    with open(os.path.join(HERE, "review_raw_aim.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, default=str)
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
