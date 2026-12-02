"""Path (a) follow-up: Test native Weave SDK with google-genai imported BEFORE weave.init().

When `from google import genai` is imported after `weave.init()`, Weave's import hook
checks `fullname.split('.')[0]` ('google') against `INTEGRATION_MODULE_MAPPING`
(which has 'google.genai'), so it silently fails to patch. Importing `google.genai`
before `weave.init()` triggers `implicit_patch()` via `sys.modules`.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import threading
import time

# Import google.genai BEFORE weave.init() so implicit_patch() finds it in sys.modules
from google import genai
from google.genai import types

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
for p in (HERE, REPO):
    if p not in sys.path:
        sys.path.insert(0, p)

import mock_gemini
import weave_common

LONG_SYSTEM = "You are a helpful assistant. " * 300
RUN_ID = f"native-gem-{time.strftime('%m%d%H%M%S')}"

GEMINI_CASES = [
    ("generate/thinking", "generate", "thinking"),
    ("generate/cached", "generate", "cached"),
    ("stream/thinking", "stream", "thinking"),
]


def main() -> None:
    secrets = weave_common.load_secrets()
    os.environ["WANDB_API_KEY"] = secrets["WANDB_API_KEY"]
    os.environ["WEAVE_PRINT_CALL_LINK"] = "false"

    import weave

    srv_g = mock_gemini.serve(weave_common.PORT_GEMINI)
    threading.Thread(target=srv_g.serve_forever, daemon=True).start()
    url_g = f"http://127.0.0.1:{weave_common.PORT_GEMINI}"

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        client = weave.init(weave_common.project_id(secrets))

    sent_log = []
    for case_id, mode, scenario in GEMINI_CASES:
        err = None
        try:
            with weave.attributes({
                "tc_run": RUN_ID,
                "tc_path": "native-preimport",
                "tc_provider": "gemini",
                "tc_case": case_id,
            }):
                gclient = genai.Client(
                    api_key="test-key",
                    http_options=types.HttpOptions(
                        base_url=url_g,
                        headers={"x-tracecheck-scenario": scenario},
                    ),
                )
                cfg = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
                if mode == "generate":
                    gclient.models.generate_content(model="gemini-2.5-pro", contents="hi", config=cfg)
                else:
                    for _ in gclient.models.generate_content_stream(model="gemini-2.5-pro", contents="hi", config=cfg):
                        pass
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        sent_log.append({"case_id": case_id, "error": err})
        print(f"RUN native-preimport gemini {case_id:20s} err={err}", flush=True)

    client.flush()
    srv_g.shutdown()

    print("Waiting 8s for Weave ingestion...", flush=True)
    time.sleep(8)

    st, rows = weave_common.query_calls_http(secrets=secrets, limit=50, include_costs=True, include_storage_size=True)
    matched = []
    if isinstance(rows, list):
        for r in rows:
            if (r.get("attributes") or {}).get("tc_run") == RUN_ID:
                matched.append({
                    "id": r.get("id"),
                    "trace_id": r.get("trace_id"),
                    "op_name": r.get("op_name"),
                    "attributes": r.get("attributes"),
                    "summary": r.get("summary"),
                    "storage_size_bytes": r.get("storage_size_bytes"),
                    "output_usage_metadata": (r.get("output") or {}).get("usage_metadata") if isinstance(r.get("output"), dict) else None,
                })

    out = weave_common.sanitize({
        "run_id": RUN_ID,
        "sent_log": sent_log,
        "matched_calls_count": len(matched),
        "matched_calls": matched,
    }, secrets)
    out_path = os.path.join(HERE, "raw_native_gemini_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, default=str)

    print(f"Saved {out_path} ({len(matched)} matched calls)")
    for c in matched:
        a = c.get("attributes") or {}
        s = c.get("summary") or {}
        print(
            f"{a.get('tc_case'):20s} | usage={json.dumps(s.get('usage'))} | costs={json.dumps((s.get('weave') or {}).get('costs'))}"
        )

    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2), contextlib.redirect_stderr(buf2):
        weave.finish()


if __name__ == "__main__":
    main()
