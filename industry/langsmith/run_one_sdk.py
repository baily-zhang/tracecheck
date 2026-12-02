"""Run a single tracecheck scenario using LangSmith native SDK wrappers.

Wrappers tested:
  - langsmith.wrappers.wrap_anthropic
  - langsmith.wrappers.wrap_openai
  - langsmith.wrappers.wrap_gemini

Usage:
  python run_one_sdk.py <provider> <case_id> <mock_base_url> <slug> [--project tracecheck]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
for p in (HERE, REPO):
    if p not in sys.path:
        sys.path.insert(0, p)

import ls_common

LONG_SYSTEM = "You are a helpful assistant. " * 300


def run_anthropic_wrapped(base_url: str, case_id: str, tracing_extra: dict):
    import anthropic
    from langsmith.wrappers import wrap_anthropic

    client = wrap_anthropic(
        anthropic.Anthropic(api_key="test-key", base_url=base_url),
        tracing_extra=tracing_extra,
    )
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


def run_openai_wrapped(base_url: str, case_id: str, tracing_extra: dict):
    import openai
    from langsmith.wrappers import wrap_openai

    client = wrap_openai(
        openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1"),
        tracing_extra=tracing_extra,
    )
    cases = {
        "chat/cached": ("chat", "cached"),
        "chat/reasoning": ("chat", "reasoning"),
        "chat_stream_usage/cached": ("chat_stream_usage", "cached"),
        "chat_stream_no_usage/cached": ("chat_stream", "cached"),
        "responses/cached": ("responses", "cached"),
        "responses/reasoning": ("responses", "reasoning"),
        "responses_stream/reasoning": ("responses_stream", "reasoning"),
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
    elif mode == "responses_stream":
        for _ in client.responses.create(instructions=LONG_SYSTEM, input="hi", stream=True, **kw):
            pass


def run_gemini_wrapped(base_url: str, case_id: str, tracing_extra: dict):
    from google import genai
    from google.genai import types
    from langsmith.wrappers import wrap_gemini

    cases = {
        "generate/cached": ("generate", "cached"),
        "generate/thinking": ("generate", "thinking"),
        "stream/thinking": ("stream", "thinking"),
    }
    mode, scenario = cases[case_id]
    headers = {"x-tracecheck-scenario": scenario}
    raw_client = genai.Client(
        api_key="test-key",
        http_options=types.HttpOptions(base_url=base_url, headers=headers),
    )
    client = wrap_gemini(raw_client, tracing_extra=tracing_extra)
    config = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
    if mode == "generate":
        client.models.generate_content(model="gemini-2.5-pro", contents="hi", config=config)
    else:
        for _ in client.models.generate_content_stream(model="gemini-2.5-pro", contents="hi", config=config):
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("provider")
    ap.add_argument("case_id")
    ap.add_argument("mock_base_url")
    ap.add_argument("slug")
    ap.add_argument("--project", default=ls_common.DEFAULT_PROJECT)
    args = ap.parse_args()

    secrets = ls_common.load_secrets()
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_PROJECT"] = args.project
    os.environ["LANGSMITH_ENDPOINT"] = ls_common.endpoint_base(secrets)
    os.environ["LANGSMITH_API_KEY"] = secrets["LANGSMITH_API_KEY"]

    client = ls_common.make_client(secrets)
    tracing_extra = {
        "client": client,
        "tags": [args.slug],
        "metadata": {"tracecheck_slug": args.slug},
    }

    t0 = time.time()
    err = None
    try:
        if args.provider == "anthropic":
            run_anthropic_wrapped(args.mock_base_url, args.case_id, tracing_extra)
        elif args.provider == "openai":
            run_openai_wrapped(args.mock_base_url, args.case_id, tracing_extra)
        elif args.provider == "gemini":
            run_gemini_wrapped(args.mock_base_url, args.case_id, tracing_extra)
        else:
            raise ValueError(f"Unknown provider: {args.provider}")
    except Exception as e:
        err = f"{type(e).__name__}: {e}"

    client.flush()
    elapsed = time.time() - t0

    result = {
        "mode": "sdk_wrapper",
        "provider": args.provider,
        "stack": f"wrap_{args.provider}",
        "case_id": args.case_id,
        "slug": args.slug,
        "error": err,
        "elapsed_s": round(elapsed, 3),
        "timestamp": int(time.time()),
    }
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
