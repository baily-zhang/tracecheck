"""Reviewer re-run of native weave SDK scenarios.

  python rv_native.py post <run_id>  # anthropic cache_write_1h, messages.stream, gemini thinking (genai imported AFTER weave.init)
  python rv_native.py pre  <run_id>  # gemini thinking with google.genai imported BEFORE weave.init
"""

import sys

MODE, RUN = sys.argv[1], sys.argv[2]
if MODE == "pre":
    from google import genai  # noqa: F401  (must precede weave.init)

import contextlib
import io
import json
import os
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.abspath(os.path.join(HERE, "..", "..", ".."))]
import mock_anthropic
import mock_gemini
import rv_common as C


def anth(kind):
    import anthropic
    c = anthropic.Anthropic(api_key="test-key", base_url=f"http://127.0.0.1:{C.PORT_A}")
    if kind == "cache_write_1h":
        c.messages.create(model="claude-sonnet-4-5", max_tokens=200,
                          system=[{"type": "text", "text": C.LONG_SYSTEM, "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
                          messages=[{"role": "user", "content": "hi"}],
                          extra_headers={"x-tracecheck-scenario": "cache_write_1h"})
    else:
        with c.messages.stream(model="claude-sonnet-4-5", max_tokens=200,
                               system=[{"type": "text", "text": C.LONG_SYSTEM, "cache_control": {"type": "ephemeral"}}],
                               messages=[{"role": "user", "content": "hi"}],
                               extra_headers={"x-tracecheck-scenario": "cache_read",
                                              "x-tracecheck-delta-style": "cumulative"}) as st:
            for _ in st.text_stream:
                pass
            m = st.get_final_message()
            print("client-side final usage:", m.usage.model_dump(exclude_none=True), flush=True)


def gem():
    from google import genai
    from google.genai import types
    g = genai.Client(api_key="test-key", http_options=types.HttpOptions(
        base_url=f"http://127.0.0.1:{C.PORT_G}", headers={"x-tracecheck-scenario": "thinking"}))
    r = g.models.generate_content(model="gemini-2.5-pro", contents="hi",
                                  config=types.GenerateContentConfig(system_instruction=C.LONG_SYSTEM))
    print("client-side usage_metadata:", r.usage_metadata.model_dump(exclude_none=True), flush=True)


def main():
    s = C.load()
    os.environ["WANDB_API_KEY"] = s["WANDB_API_KEY"]
    os.environ["WEAVE_PRINT_CALL_LINK"] = "false"
    import weave
    for m, p in ((mock_anthropic, C.PORT_A), (mock_gemini, C.PORT_G)):
        threading.Thread(target=m.serve(p).serve_forever, daemon=True).start()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        client = weave.init(C.project(s))
    print("google.genai in sys.modules right after weave.init:", "google.genai" in sys.modules, flush=True)

    cases = [("gemini/generate_thinking", gem)] if MODE == "pre" else [
        ("anthropic/create_cache_write_1h", lambda: anth("cache_write_1h")),
        ("anthropic/messages_stream_cache_read", lambda: anth("stream")),
        ("gemini/generate_thinking", gem),
    ]
    for case, fn in cases:
        with weave.attributes({"rv_run": RUN, "rv_mode": MODE, "rv_case": case}):
            try:
                fn()
                print("sent", case, flush=True)
            except Exception as e:
                print("ERR", case, type(e).__name__, e, flush=True)
    client.flush()
    rows = C.poll(s, lambda r: (r.get("attributes") or {}).get("rv_run") == RUN, want=len(cases) if MODE == "pre" else 2)
    print(json.dumps({"run": RUN, "mode": MODE, "stored": len(rows),
                      "calls": C.scrub([C.slim(r) for r in rows], s)}, indent=1))
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        weave.finish()


main()
