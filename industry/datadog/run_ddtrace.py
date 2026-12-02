"""Run a single tracecheck scenario against a local mock using the native
ddtrace LLM Observability SDK (`LLMObs.enable(agentless_enabled=True, ...)`
or `ddtrace-run` with DD_LLMOBS_* environment variables).

Usage:
  python run_ddtrace.py <provider> <case_id> <mock_base_url> <ml_app> \
      [--anthropic-otel-off] [--via-ddtrace-run]
"""

import argparse
import copy
import json
import os
import sys
import time

# Disable git repository metadata injection before importing ddtrace
os.environ.setdefault("DD_TRACE_GIT_METADATA_ENABLED", "false")

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import dd_common

LONG_SYSTEM = "You are a helpful assistant. " * 300


def run_anthropic_case(base_url: str, case_id: str):
    import anthropic

    client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
    cases = {
        "create/cache_write": ("create", "cache_write", None),
        "create/cache_read": ("create", "cache_read", None),
        "create_stream/cumulative": ("create_stream", "cache_read", "cumulative"),
        "create_stream/output_only": ("create_stream", "cache_read", "output_only"),
        "create/thinking": ("create", "thinking", None),
        "create/cache_write_1h": ("create", "cache_write_1h", None),
        "create/cache_write_mixed": ("create", "cache_write_mixed", None),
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
    elif mode == "create_stream":
        for _ in client.messages.create(stream=True, **kwargs):
            pass


def run_openai_case(base_url: str, case_id: str):
    import openai

    client = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")
    cases = {
        "chat/cached": ("chat", "cached"),
        "chat/reasoning": ("chat", "reasoning"),
        "chat_stream_usage/cached": ("chat_stream_usage", "cached"),
        "chat_stream_no_usage/cached": ("chat_stream", "cached"),
        "responses/cached": ("responses", "cached"),
        "responses/reasoning": ("responses", "reasoning"),
    }
    mode, scenario = cases[case_id]
    headers = {"x-tracecheck-scenario": scenario}
    msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]
    kw = dict(model="gpt-5", extra_headers=headers)
    if mode == "chat":
        client.chat.completions.create(messages=msgs, **kw)
    elif mode == "chat_stream_usage":
        for _ in client.chat.completions.create(
            messages=msgs, stream=True, stream_options={"include_usage": True}, **kw
        ):
            pass
    elif mode == "chat_stream":
        for _ in client.chat.completions.create(messages=msgs, stream=True, **kw):
            pass
    elif mode == "responses":
        client.responses.create(instructions=LONG_SYSTEM, input="hi", **kw)


def run_gemini_case(base_url: str, case_id: str):
    from google import genai
    from google.genai import types

    cases = {
        "generate/cached": "cached",
        "generate/thinking": "thinking",
    }
    scenario = cases[case_id]
    headers = {"x-tracecheck-scenario": scenario}
    client = genai.Client(
        api_key="test-key",
        http_options=types.HttpOptions(base_url=base_url, headers=headers),
    )
    config = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
    client.models.generate_content(model="gemini-2.5-pro", contents="hi", config=config)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("provider")
    ap.add_argument("case_id")
    ap.add_argument("mock_base_url")
    ap.add_argument("ml_app")
    ap.add_argument("--anthropic-otel-off", action="store_true")
    ap.add_argument("--via-ddtrace-run", action="store_true")
    args = ap.parse_args()

    if args.anthropic_otel_off:
        os.environ["ANTHROPIC_OPEN_TELEMETRY"] = "false"

    from ddtrace.llmobs import LLMObs
    from ddtrace.llmobs import _writer

    captured = []
    orig_enqueue = _writer.LLMObsSpanWriter.enqueue

    def spy_enqueue(self, event, *a, **kw):
        try:
            ev = copy.deepcopy(event) if isinstance(event, dict) else {"raw": str(event)[:300]}
            if isinstance(ev, dict) and isinstance(ev.get("meta"), dict):
                ev["meta"] = {k: v for k, v in ev["meta"].items() if k not in ("input", "output")}
            captured.append(ev)
        except Exception as exc:
            captured.append({"spy_err": str(exc)})
        return orig_enqueue(self, event, *a, **kw)

    _writer.LLMObsSpanWriter.enqueue = spy_enqueue

    t0 = time.time()
    if not args.via_ddtrace_run:
        secrets = dd_common.load_secrets()
        LLMObs.enable(
            ml_app=args.ml_app,
            integrations_enabled=True,
            agentless_enabled=True,
            site=secrets["DD_SITE"],
            api_key=secrets["DD_API_KEY"],
            env="tracecheck",
            service=args.ml_app,
        )

    err = None
    try:
        if args.provider == "anthropic":
            run_anthropic_case(args.mock_base_url, args.case_id)
        elif args.provider == "openai":
            run_openai_case(args.mock_base_url, args.case_id)
        elif args.provider == "gemini":
            run_gemini_case(args.mock_base_url, args.case_id)
        else:
            raise ValueError(f"Unknown provider: {args.provider}")
    except Exception as e:
        err = f"{type(e).__name__}: {e}"

    LLMObs.flush()
    if not args.via_ddtrace_run:
        LLMObs.disable()
    elapsed = time.time() - t0

    result = {
        "path": "ddtrace-run" if args.via_ddtrace_run else "ddtrace",
        "provider": args.provider,
        "stack": "ddtrace-run" if args.via_ddtrace_run else "ddtrace",
        "case_id": args.case_id,
        "ml_app": args.ml_app,
        "anthropic_otel_off": args.anthropic_otel_off,
        "error": err,
        "elapsed_s": round(elapsed, 3),
        "sent_at": time.time(),
        "sent_spans": captured,
    }
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
