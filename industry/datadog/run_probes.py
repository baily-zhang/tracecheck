"""Targeted diagnostic probes on native ddtrace LLMObs (4 spans):
1. dd-oai-nousg-explicit-false: OpenAI stream with stream_options={"include_usage": False}
   -> tests whether ddtrace falls back to unflagged client-side token estimation.
2. dd-anth-stream-cw1h: Anthropic stream (cumulative) with 1h cache write
   -> tests whether ddtrace preserves ephemeral_1h_input_tokens across message_start + message_delta.
3. dd-anth-stream-cwmix: Anthropic stream (cumulative) with mixed 5m+1h cache write.
4. dd-gem-stream-think: Gemini streaming (cumulative usageMetadata) with thinking tokens.
"""

import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import dd_common
import mock_anthropic
import mock_gemini
import mock_openai
from test_datadog_all import slim_dd_span

PY_DD = "/tmp/ind-datadog-ddtrace-venv/bin/python"

WORKER_CODE = r'''
import json, os, sys, time
os.environ["DD_TRACE_GIT_METADATA_ENABLED"] = "false"
sys.path.insert(0, sys.argv[1])
import dd_common
from ddtrace.llmobs import LLMObs

probe, base_url, ml_app = sys.argv[2], sys.argv[3], sys.argv[4]
LONG_SYSTEM = "You are a helpful assistant. " * 300
secrets = dd_common.load_secrets()
LLMObs.enable(
    ml_app=ml_app, integrations_enabled=True, agentless_enabled=True,
    site=secrets["DD_SITE"], api_key=secrets["DD_API_KEY"], env="tracecheck", service=ml_app,
)
err = None
try:
    if probe == "dd-oai-nousg-explicit-false":
        import openai
        client = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")
        msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]
        for _ in client.chat.completions.create(
            model="gpt-5", messages=msgs, stream=True,
            stream_options={"include_usage": False},
            extra_headers={"x-tracecheck-scenario": "cached"},
        ):
            pass
    elif probe in ("dd-anth-stream-cw1h", "dd-anth-stream-cwmix"):
        import anthropic
        scen = "cache_write_1h" if probe.endswith("cw1h") else "cache_write_mixed"
        client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
        for _ in client.messages.create(
            model="claude-sonnet-4-5", max_tokens=200, stream=True,
            system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
            messages=[{"role": "user", "content": "hi"}],
            extra_headers={"x-tracecheck-scenario": scen, "x-tracecheck-delta-style": "cumulative"},
        ):
            pass
    elif probe == "dd-gem-stream-think":
        from google import genai
        from google.genai import types
        client = genai.Client(
            api_key="test-key",
            http_options=types.HttpOptions(base_url=base_url, headers={"x-tracecheck-scenario": "thinking"}),
        )
        cfg = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
        for _ in client.models.generate_content_stream(model="gemini-2.5-pro", contents="hi", config=cfg):
            pass
except Exception as e:
    err = f"{type(e).__name__}: {e}"

LLMObs.flush()
LLMObs.disable()
print(json.dumps({"probe": probe, "ml_app": ml_app, "error": err, "sent_at": time.time()}))
'''


def main():
    secrets = dd_common.load_secrets()
    srv_a = mock_anthropic.serve(dd_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(dd_common.PORT_OPENAI)
    srv_g = mock_gemini.serve(dd_common.PORT_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    rid = time.strftime("%m%d%H%M%S")
    probes = [
        ("dd-oai-nousg-explicit-false", f"http://127.0.0.1:{dd_common.PORT_OPENAI}"),
        ("dd-anth-stream-cw1h", f"http://127.0.0.1:{dd_common.PORT_ANTHROPIC}"),
        ("dd-anth-stream-cwmix", f"http://127.0.0.1:{dd_common.PORT_ANTHROPIC}"),
        ("dd-gem-stream-think", f"http://127.0.0.1:{dd_common.PORT_GEMINI}"),
    ]

    sent = []
    for name, url in probes:
        ml_app = f"tc-probe-{rid}-{name}"
        p = subprocess.run([PY_DD, "-c", WORKER_CODE, HERE, name, url, ml_app], capture_output=True, text=True, cwd=REPO)
        if p.returncode != 0:
            print("FAIL", name, p.returncode, p.stderr[-400:], flush=True)
            sent.append({"probe": name, "ml_app": ml_app, "rc": p.returncode, "stderr": p.stderr[-400:]})
        else:
            d = json.loads(p.stdout.strip().splitlines()[-1])
            sent.append(d)
            print("SENT", name, "err=", d["error"], flush=True)

    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()

    sentinel = sent[-1]["ml_app"]
    t_last = max(s.get("sent_at", time.time()) for s in sent)
    dd_common.poll_until_spans(tags={"ml_app": sentinel}, min_count=1, from_ts="now-30m", timeout_s=120, interval_s=5, secrets=secrets)
    delay = round(time.time() - t_last, 1)
    time.sleep(10)

    out = []
    for s in sent:
        st, raw = dd_common.fetch_all_spans(from_ts="now-30m", to_ts="now", tags={"ml_app": s["ml_app"]}, secrets=secrets)
        slim = [slim_dd_span(sp) for sp in raw]
        out.append({**s, "read_status": st, "stored_spans": slim})
        for sp in slim:
            m = sp["metrics"]
            costs = {k: round(v / 1e9, 9) for k, v in m.items() if "cost" in k}
            toks = {k: v for k, v in m.items() if "token" in k or "cache" in k or "reason" in k}
            print(f"READ {s['probe']}: tokens={json.dumps(toks, sort_keys=True)}")
            print(f"     costs={json.dumps(costs, sort_keys=True)} meta={json.dumps(sp['metadata'], sort_keys=True)}")

    out_path = os.path.join(HERE, "raw_probes.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"rid": rid, "delay_s": delay, "probes": out}, f, indent=2)
    print(f"Saved {out_path} (delay={delay}s)", flush=True)


if __name__ == "__main__":
    main()
