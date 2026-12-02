"""Run a single tracecheck scenario using native Braintrust Python SDK wrappers.

Usage:
  python run_native_one.py <provider> <case_id> <mock_base_url> <slug> <run_id>

Providers: anthropic (wrap_anthropic), openai (wrap_openai), gemini (setup_genai)
"""

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import bt_common

LONG_SYSTEM = "You are a helpful assistant. " * 300


def run_anthropic_case(base_url: str, case_id: str):
    import anthropic
    from braintrust import wrap_anthropic

    client = wrap_anthropic(anthropic.Anthropic(api_key="test-key", base_url=base_url))
    cases = {
        "create/cache_write": ("create", "cache_write", None),
        "create/cache_read": ("create", "cache_read", None),
        "create_stream/cumulative": ("create_stream", "cache_read", "cumulative"),
        "create_stream/output_only": ("create_stream", "cache_read", "output_only"),
        "stream_ctx/cache_read": ("stream_ctx", "cache_read", "cumulative"),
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
    elif mode == "stream_ctx":
        with client.messages.stream(**kwargs) as stream:
            for _ in stream.text_stream:
                pass


def run_openai_case(base_url: str, case_id: str):
    import openai
    from braintrust import wrap_openai

    client = wrap_openai(openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1"))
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


def run_gemini_case(base_url: str, case_id: str):
    from braintrust.wrappers.google_genai import setup_genai
    setup_genai()
    from google import genai
    from google.genai import types

    cases = {
        "generate/cached": ("generate", "cached"),
        "generate/thinking": ("generate", "thinking"),
        "generate_stream/thinking": ("generate_stream", "thinking"),
    }
    mode, scenario = cases[case_id]
    headers = {"x-tracecheck-scenario": scenario}
    client = genai.Client(
        api_key="test-key",
        http_options=types.HttpOptions(base_url=base_url, headers=headers),
    )
    config = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
    if mode == "generate":
        client.models.generate_content(model="gemini-2.5-pro", contents="hi", config=config)
    elif mode == "generate_stream":
        for _ in client.models.generate_content_stream(model="gemini-2.5-pro", contents="hi", config=config):
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("provider")
    ap.add_argument("case_id")
    ap.add_argument("mock_base_url")
    ap.add_argument("slug")
    ap.add_argument("run_id")
    args = ap.parse_args()

    secrets = bt_common.load_secrets()
    import braintrust

    logger = braintrust.init_logger(
        project=bt_common.PROJECT_NAME,
        api_key=secrets["BRAINTRUST_API_KEY"],
        org_name=secrets["BRAINTRUST_ORG"],
        async_flush=False,
    )

    t0 = time.time()
    err = None
    root_span_id = None
    parent_span_id = None

    with logger.start_span(
        name=f"bt-native-{args.run_id}-{args.slug}",
        type="task",
        metadata={"tc_run": args.run_id, "tc_slug": args.slug, "tc_case": args.case_id},
    ) as span:
        root_span_id = getattr(span, "root_span_id", None) or getattr(span, "id", None)
        parent_span_id = getattr(span, "span_id", None) or getattr(span, "id", None)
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

    logger.flush()
    elapsed = time.time() - t0

    result = {
        "mode": "native_sdk",
        "provider": args.provider,
        "stack": f"braintrust_{args.provider}",
        "case_id": args.case_id,
        "slug": args.slug,
        "root_span_id": root_span_id,
        "parent_span_id": parent_span_id,
        "error": err,
        "elapsed_s": round(elapsed, 3),
        "timestamp": int(time.time()),
    }
    print("TC_JSON:" + json.dumps(result, default=str))


if __name__ == "__main__":
    main()
