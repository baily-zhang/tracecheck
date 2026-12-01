"""Run tracecheck Anthropic (realistic + compat controls) & OpenAI scenarios through
self-hosted Helicone proxy workers and dump stored token, cost & metrics records
from both ClickHouse and the Helicone Jawn API.

Usage:
  uv run --no-project --with anthropic --with openai python3 industry/helicone/run_proxy_tests.py
"""

import json
import subprocess
import time
import urllib.request

import anthropic
import openai

HELICONE_API_KEY = "sk-helicone-aaaaaaa-bbbbbbb-ccccccc-ddddddd"
ANT_PROXY = "http://127.0.0.1:45188"
OAI_PROXY = "http://127.0.0.1:45187/v1"
JAWN_URL = "http://127.0.0.1:45185"
ANT_MOCK_TARGET = "http://127.0.0.1:45180/v1"
OAI_MOCK_TARGET = "http://127.0.0.1:45181/v1"

LONG_SYSTEM = "You are a helpful assistant. " * 300

ANT_CASES = [
    ("create/cache_write", "create", "cache_write", None, None),
    ("create/cache_read", "create", "cache_read", None, None),
    ("create_stream/cumulative", "create_stream", "cache_read", "cumulative", None),
    ("create_stream/output_only", "create_stream", "cache_read", "output_only", None),
    ("stream_helper/cumulative", "stream_helper", "cache_read", "cumulative", None),
    ("create/thinking", "create", "thinking", None, None),
    ("create_stream/thinking", "create_stream", "thinking", "output_only", None),
    ("create/cache_write_1h", "create", "cache_write_1h", None, "1h"),
    ("create/cache_write_mixed", "create", "cache_write_mixed", None, "1h"),
    ("create_stream/cache_write_1h", "create_stream", "cache_write_1h", "cumulative", "1h"),
]

ANT_5M_CASES = ANT_CASES[:5]

OAI_CASES = [
    ("chat/cached", "chat", "cached"),
    ("chat/reasoning", "chat", "reasoning"),
    ("chat_stream_usage/cached", "chat_stream_usage", "cached"),
    ("chat_stream_usage/reasoning", "chat_stream_usage", "reasoning"),
    ("chat_stream_no_usage/cached", "chat_stream", "cached"),
    ("responses/cached", "responses", "cached"),
    ("responses/reasoning", "responses", "reasoning"),
    ("responses_stream/cached", "responses_stream", "cached"),
    ("responses_stream/reasoning", "responses_stream", "reasoning"),
]


def run_anthropic_case(
    client: anthropic.Anthropic,
    full_case: str,
    model: str,
    mode: str,
    scenario: str,
    delta_style: str | None = None,
    ttl: str | None = None,
    extra_mock_headers: dict[str, str] | None = None,
) -> dict:
    headers = {
        "Helicone-Auth": f"Bearer {HELICONE_API_KEY}",
        "Helicone-Target-URL": ANT_MOCK_TARGET,
        "Helicone-Property-Case": full_case,
        "anthropic-tracecheck-scenario": scenario,
    }
    if delta_style:
        headers["anthropic-tracecheck-delta-style"] = delta_style
    if extra_mock_headers:
        headers.update(extra_mock_headers)

    thinking = scenario == "thinking"
    extra = {"thinking": {"type": "enabled", "budget_tokens": 1024}} if thinking else {}
    cache_control = {"type": "ephemeral", **({"ttl": ttl} if ttl else {})}
    kwargs = dict(
        **extra,
        model=model,
        max_tokens=2000 if thinking else 200,
        system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": cache_control}],
        messages=[{"role": "user", "content": "hi"}],
        extra_headers=headers,
    )
    err = None
    resp_model = None
    try:
        if mode == "create":
            msg = client.messages.create(**kwargs)
            resp_model = msg.model
        elif mode == "create_stream":
            for ev in client.messages.create(stream=True, **kwargs):
                if getattr(ev, "type", None) == "message_start":
                    resp_model = ev.message.model
        elif mode == "stream_helper":
            with client.messages.stream(**kwargs) as stream:
                for _ in stream.text_stream:
                    pass
                final_msg = stream.get_final_message()
                resp_model = final_msg.model
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    print(f"  [ANT] {full_case:48s} req={model} resp={resp_model} err={err}", flush=True)
    return {
        "case": full_case,
        "provider": "ANTHROPIC",
        "req_model": model,
        "resp_model": resp_model,
        "scenario": scenario,
        "mode": mode,
        "error": err,
    }


def run_anthropic_suite(
    model: str,
    prefix: str,
    cases: list = ANT_CASES,
    extra_mock_headers: dict[str, str] | None = None,
) -> list[dict]:
    client = anthropic.Anthropic(
        api_key="test-anthropic-key",
        base_url=ANT_PROXY,
        max_retries=0,
    )
    out = []
    for case_id, mode, scenario, delta_style, ttl in cases:
        out.append(
            run_anthropic_case(
                client,
                f"{prefix}/{case_id}",
                model,
                mode,
                scenario,
                delta_style=delta_style,
                ttl=ttl,
                extra_mock_headers=extra_mock_headers,
            )
        )
    return out


def run_openai_suite(model: str, prefix: str) -> list[dict]:
    client = openai.OpenAI(
        api_key="test-openai-key",
        base_url=OAI_PROXY,
        max_retries=0,
    )
    out = []
    for case_id, mode, scenario in OAI_CASES:
        full_case = f"{prefix}/{case_id}"
        headers = {
            "Helicone-Auth": f"Bearer {HELICONE_API_KEY}",
            "Helicone-OpenAI-Api-Base": OAI_MOCK_TARGET,
            "Helicone-Property-Case": full_case,
            "openai-tracecheck-scenario": scenario,
        }
        err = None
        try:
            if mode == "chat":
                client.chat.completions.create(
                    model=model,
                    messages=[{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}],
                    extra_headers=headers,
                )
            elif mode == "chat_stream":
                for _ in client.chat.completions.create(
                    model=model,
                    stream=True,
                    messages=[{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}],
                    extra_headers=headers,
                ):
                    pass
            elif mode == "chat_stream_usage":
                for _ in client.chat.completions.create(
                    model=model,
                    stream=True,
                    stream_options={"include_usage": True},
                    messages=[{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}],
                    extra_headers=headers,
                ):
                    pass
            elif mode == "responses":
                client.responses.create(model=model, input="hi", extra_headers=headers)
            elif mode == "responses_stream":
                for _ in client.responses.create(model=model, input="hi", stream=True, extra_headers=headers):
                    pass
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        print(f"  [OAI] {full_case:48s} req={model} err={err}", flush=True)
        out.append({"case": full_case, "provider": "OPENAI", "req_model": model, "scenario": scenario, "mode": mode, "error": err})
    return out


def query_clickhouse() -> list[dict]:
    sql = """
    SELECT
        request_id,
        model,
        provider,
        status,
        prompt_tokens,
        prompt_cache_read_tokens,
        prompt_cache_write_tokens,
        prompt_audio_tokens,
        completion_tokens,
        completion_audio_tokens,
        reasoning_tokens,
        cost,
        properties['case'] AS case_id,
        target_url
    FROM default.request_response_rmt FINAL
    ORDER BY request_created_at ASC
    FORMAT JSONEachRow
    """
    proc = subprocess.run(
        ["docker", "exec", "ind-helicone-clickhouse", "clickhouse-client", "--query", sql],
        capture_output=True, text=True, check=True,
    )
    return [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]


def query_jawn_api() -> list[dict]:
    req = urllib.request.Request(
        f"{JAWN_URL}/v1/request/query-clickhouse",
        data=json.dumps({"filter": "all", "limit": 200}).encode(),
        headers={
            "Authorization": f"Bearer {HELICONE_API_KEY}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode())
    return payload.get("data", [])


def query_metrics_for_case(case_id: str) -> dict:
    body = {
        "filter": {"request_response_rmt": {"properties": {"case": {"equals": case_id}}}},
        "timeFilter": {"start": "2020-01-01T00:00:00Z", "end": "2030-01-01T00:00:00Z"},
    }
    req = urllib.request.Request(
        f"{JAWN_URL}/v1/metrics/averageTokensPerRequest",
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {HELICONE_API_KEY}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())
    except Exception as exc:
        return {"error": str(exc)}


def main():
    print(f"SDK versions: anthropic={anthropic.__version__}, openai={openai.__version__}", flush=True)
    subprocess.run(
        ["docker", "exec", "ind-helicone-clickhouse", "clickhouse-client", "--query",
         "TRUNCATE TABLE default.request_response_rmt"],
        check=True,
    )

    sent = []
    # 1. Primary Anthropic suite (realistic format: `usage.cache_creation` always present, dated model)
    sent += run_anthropic_suite("claude-sonnet-4-5-20250929", "ant-dated-real")

    # 2. Primary Anthropic alias suite (request uses un-dated alias, realistic API resolves response `model` to dated ID)
    sent += run_anthropic_suite("claude-sonnet-4-5", "ant-alias-resolved")
    ant_client = anthropic.Anthropic(api_key="test-anthropic-key", base_url=ANT_PROXY, max_retries=0)
    sent.append(run_anthropic_case(ant_client, "ant-alias-resolved/haiku_4_5/cache_write_1h", "claude-haiku-4-5", "create", "cache_write_1h", ttl="1h"))
    sent.append(run_anthropic_case(ant_client, "ant-alias-resolved/haiku_4_5/stream_cumulative", "claude-haiku-4-5", "create_stream", "cache_read", delta_style="cumulative"))
    sent.append(run_anthropic_case(ant_client, "ant-alias-resolved/opus_4_5/cache_write_1h", "claude-opus-4-5", "create", "cache_write_1h", ttl="1h"))
    sent.append(run_anthropic_case(ant_client, "ant-alias-resolved/sonnet_4_6/cache_write_1h", "claude-sonnet-4-6", "create", "cache_write_1h", ttl="1h"))

    # 3. Compat control A: Anthropic-compatible upstream omitting `usage.cache_creation` sub-object on 5m scenarios
    sent += run_anthropic_suite(
        "claude-sonnet-4-5-20250929",
        "ant-compat-no-subobj",
        cases=ANT_5M_CASES,
        extra_mock_headers={"anthropic-tracecheck-compat-no-cache-creation": "1"},
    )

    # 4. Compat control B: Upstream echoing un-dated alias verbatim in response `model` (with `usage.cache_creation` present)
    echo_hdr = {"anthropic-tracecheck-echo-alias-model": "1"}
    sent.append(run_anthropic_case(ant_client, "ant-compat-alias-echo/sonnet_4_5/cache_write", "claude-sonnet-4-5", "create", "cache_write", extra_mock_headers=echo_hdr))
    sent.append(run_anthropic_case(ant_client, "ant-compat-alias-echo/sonnet_4_5/stream_cumulative", "claude-sonnet-4-5", "create_stream", "cache_read", delta_style="cumulative", extra_mock_headers=echo_hdr))
    sent.append(run_anthropic_case(ant_client, "ant-compat-alias-echo/sonnet_4_5/cache_write_1h", "claude-sonnet-4-5", "create", "cache_write_1h", ttl="1h", extra_mock_headers=echo_hdr))
    sent.append(run_anthropic_case(ant_client, "ant-compat-alias-echo/haiku_4_5/cache_write_1h", "claude-haiku-4-5", "create", "cache_write_1h", ttl="1h", extra_mock_headers=echo_hdr))
    sent.append(run_anthropic_case(ant_client, "ant-compat-alias-echo/opus_4_5/cache_write_1h", "claude-opus-4-5", "create", "cache_write_1h", ttl="1h", extra_mock_headers=echo_hdr))
    sent.append(run_anthropic_case(ant_client, "ant-compat-alias-echo/sonnet_4_6/cache_write_1h", "claude-sonnet-4-6", "create", "cache_write_1h", ttl="1h", extra_mock_headers=echo_hdr))

    # 5. OpenAI suite (gpt-5)
    sent += run_openai_suite("gpt-5", "oai-gpt5")

    print("Waiting 8s for async ingestion into ClickHouse...", flush=True)
    time.sleep(8)

    ch_rows = query_clickhouse()
    api_rows = query_jawn_api()

    metrics_cases = [
        "ant-dated-real/create/cache_write",
        "ant-dated-real/create/cache_read",
        "ant-dated-real/create/cache_write_1h",
        "oai-gpt5/chat/cached",
        "oai-gpt5/chat/reasoning",
    ]
    metrics_rows = {cid: query_metrics_for_case(cid) for cid in metrics_cases}

    data = {
        "sdk_versions": {"anthropic": anthropic.__version__, "openai": openai.__version__},
        "sent": sent,
        "clickhouse": ch_rows,
        "jawn_api": api_rows,
        "metrics_api": metrics_rows,
    }
    with open("./industry/helicone/results_raw.json", "w") as f:
        json.dump(data, f, indent=2)

    print(f"\nSent: {len(sent)} | ClickHouse rows: {len(ch_rows)} | Jawn API rows: {len(api_rows)}")
    by_case = {r["case_id"]: r for r in ch_rows}
    api_by_case = {r.get("properties", {}).get("case", ""): r for r in api_rows}

    print(f"\n{'case':50s} {'stored_model':27s} {'in':>4} {'cr':>5} {'cw':>5} {'out':>4} {'rsn':>4} {'api_tot':>7} {'ch_cost_usd':>12}")
    print("-" * 128)
    for item in sent:
        c = item["case"]
        r = by_case.get(c)
        a = api_by_case.get(c)
        if not r:
            print(f"{c:50s} MISSING IN CLICKHOUSE (err={item['error']})")
            continue
        ch_cost = int(r["cost"]) / 1_000_000_000
        api_tot = a.get("total_tokens") if a else None
        print(
            f"{c:50s} {str(r['model']):27s} {str(r['prompt_tokens']):>4} "
            f"{str(r['prompt_cache_read_tokens']):>5} {str(r['prompt_cache_write_tokens']):>5} "
            f"{str(r['completion_tokens']):>4} {str(r['reasoning_tokens']):>4} "
            f"{str(api_tot):>7} ${ch_cost:11.8f}"
        )

    print("\nMetrics API (averageTokensPerRequest):")
    for cid, m in metrics_rows.items():
        print(f"  {cid}: {json.dumps(m)}")


if __name__ == "__main__":
    main()
