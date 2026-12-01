"""Verify LiteLLM OTel span attributes under OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental."""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_tests import (
    OTEL_LOG,
    OUT_DIR,
    call_anthropic_native,
    call_gemini_native,
    call_openai_compat,
    call_openai_responses,
    read_jsonl,
)

CASES = [
    ("anthropic/native/cache_write", lambda: call_anthropic_native("cache_write")),
    ("anthropic/native/cache_read", lambda: call_anthropic_native("cache_read")),
    ("anthropic/native/thinking", lambda: call_anthropic_native("thinking")),
    ("anthropic/native/cache_write_1h", lambda: call_anthropic_native("cache_write_1h")),
    ("openai/chat/cached", lambda: call_openai_compat("gpt-5", "cached")),
    ("openai/chat/reasoning", lambda: call_openai_compat("gpt-5", "reasoning")),
    ("openai/responses/cached", lambda: call_openai_responses("cached")),
    ("gemini/native_v1beta/cached", lambda: call_gemini_native("cached", stream=False, api_version="v1beta")),
    ("gemini/native_v1beta/thinking", lambda: call_gemini_native("thinking", stream=False, api_version="v1beta")),
    ("gemini/native_v1beta/stream_thinking", lambda: call_gemini_native("thinking", stream=True, api_version="v1beta")),
    ("gemini/oai_compat/cached", lambda: call_openai_compat("gemini-2.5-pro", "cached")),
]


def main():
    out = []
    for cid, fn in CASES:
        open(OTEL_LOG, "w", encoding="utf-8").close()
        fn()
        time.sleep(1.5)
        spans = read_jsonl(OTEL_LOG)
        # Find spans with gen_ai.usage.*
        usage_spans = [s for s in spans if any(k.startswith("gen_ai.usage") for k in s.get("attributes", {}))]
        raw_spans = [s for s in spans if s.get("name") == "raw_gen_ai_request"]
        rec = {
            "case": cid,
            "span_names": [s["name"] for s in spans],
            "raw_span_count": len(raw_spans),
            "usage_spans": [
                {
                    "name": s["name"],
                    "kind": s["kind"],
                    "attrs": {
                        k: v for k, v in s["attributes"].items()
                        if k.startswith(("gen_ai.usage", "gen_ai.cost", "gen_ai.provider", "gen_ai.system", "gen_ai.operation", "gen_ai.request.stream", "llm.is_streaming"))
                    },
                }
                for s in usage_spans
            ],
        }
        out.append(rec)
        print(f"=== {cid} === raw={len(raw_spans)}")
        for us in rec["usage_spans"]:
            print(f"  span={us['name']!r} kind={us['kind']} attrs={json.dumps(us['attrs'])}")

    out_path = os.path.join(OUT_DIR, "results_semconv_optin.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(f"Saved to {out_path}")


if __name__ == "__main__":
    main()
