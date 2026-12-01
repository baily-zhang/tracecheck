"""Run comprehensive SDK -> Langfuse AI Gateway -> tracecheck mock tests.

Measures simultaneously:
1. Client SDK response & usage
2. Upstream request received by mock_bridge (headers, stream_options injection)
3. Gateway internal Rust spend counter delta (Redis) & gateway debug logs
4. Langfuse v2 observations API stored generation (usageDetails, costDetails, totalCost)

Run via:
    uv run --with anthropic --with openai --with google-genai python3 industry/langfuse-gateway/run_gateway_tests.py
"""

import base64
import json
import pathlib
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import anthropic
import openai
from google import genai
from google.genai import types as genai_types

DIR = pathlib.Path(__file__).resolve().parent
GW_URL = "http://127.0.0.1:44601"
LF_URL = "http://127.0.0.1:44600"
BRIDGE_ANTH = "http://127.0.0.1:44611"
BRIDGE_OAI = "http://127.0.0.1:44612"
UPSTREAM_LOG = DIR / "upstream_requests.jsonl"


def load_env() -> dict[str, str]:
    env = {}
    for line in (DIR / ".env").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"')
    return env


def set_bridge_scenario(bridge_url: str, headers: dict[str, str]) -> None:
    req = urllib.request.Request(
        f"{bridge_url}/_set_scenario",
        data=json.dumps(headers).encode(),
        headers={"content-type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        assert r.status == 200


def get_redis_spend_total(redis_auth: str) -> tuple[int, dict[str, str]]:
    """Read all gateway spend keys from Redis (returns raw values and sum if numeric)."""
    out = subprocess.check_output(
        ["docker", "exec", "ind-langfuse-gateway-redis", "redis-cli", "-a", redis_auth, "--no-auth-warning", "KEYS", "*"],
        text=True,
    )
    keys = [k.strip() for k in out.splitlines() if k.strip()]
    vals = {}
    for k in keys:
        t = subprocess.check_output(
            ["docker", "exec", "ind-langfuse-gateway-redis", "redis-cli", "-a", redis_auth, "--no-auth-warning", "TYPE", k],
            text=True,
        ).strip()
        if t == "string":
            v = subprocess.check_output(
                ["docker", "exec", "ind-langfuse-gateway-redis", "redis-cli", "-a", redis_auth, "--no-auth-warning", "GET", k],
                text=True,
            ).strip()
            vals[k] = v
    return len(vals), vals


def make_traceparent(idx: int) -> tuple[str, str]:
    tid = f"{idx:032x}"
    sid = f"{idx:016x}"
    return tid, f"00-{tid}-{sid}-01"


def fetch_observations_by_trace(auth: str, trace_id: str, timeout: float = 20.0) -> list[dict]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        params = urllib.parse.urlencode({
            "fields": "core,basic,model,usage,metadata",
            "traceId": trace_id,
            "limit": 50,
        })
        req = urllib.request.Request(
            f"{LF_URL}/api/public/v2/observations?{params}",
            headers={"Authorization": f"Basic {auth}"},
        )
        data = json.load(urllib.request.urlopen(req, timeout=15))["data"]
        if data:
            return data
        time.sleep(0.5)
    return []


def last_upstream_req() -> dict | None:
    if not UPSTREAM_LOG.exists():
        return None
    lines = UPSTREAM_LOG.read_text().splitlines()
    return json.loads(lines[-1]) if lines else None


def count_upstream_reqs() -> int:
    if not UPSTREAM_LOG.exists():
        return 0
    return len(UPSTREAM_LOG.read_text().splitlines())


def gateway_logs_since(since_iso: str) -> str:
    return subprocess.check_output(
        ["docker", "logs", "--since", since_iso, "ind-langfuse-gateway-gateway"],
        stderr=subprocess.STDOUT,
        text=True,
    )


def main() -> None:
    env = load_env()
    redis_auth = env["REDIS_AUTH"]
    lf_auth = base64.b64encode(
        f"{env['LANGFUSE_INIT_PROJECT_PUBLIC_KEY']}:{env['LANGFUSE_INIT_PROJECT_SECRET_KEY']}".encode()
    ).decode()
    gw_key = json.loads((DIR / "gateway_spend_key.json").read_text())["result"]["data"]["json"]["secretKey"]

    print(f"SDK versions: anthropic={anthropic.__version__}, openai={openai.__version__}, google-genai={genai.__version__}")

    results = []
    idx = 0xA00001

    def run_case(case_id: str, provider: str, bridge_url: str | None, bridge_headers: dict[str, str], fn):
        nonlocal idx
        idx += 1
        trace_id, tp = make_traceparent(idx)
        if bridge_url:
            set_bridge_scenario(bridge_url, bridge_headers)
        before_n = count_upstream_reqs()
        _, redis_before = get_redis_spend_total(redis_auth)
        since_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        client_info = {}
        err = None
        try:
            client_info = fn(tp, gw_key)
        except Exception as e:
            err = f"{type(e).__name__}: {e}"

        time.sleep(1.5)
        after_n = count_upstream_reqs()
        up_req = last_upstream_req() if after_n > before_n else None
        obs = fetch_observations_by_trace(lf_auth, trace_id, timeout=10.0)
        _, redis_after = get_redis_spend_total(redis_auth)
        logs = gateway_logs_since(since_iso)

        # Find gateway spend charged lines in logs
        spend_lines = [l for l in logs.splitlines() if "spend" in l.lower() or "cost_usd" in l.lower() or "zero_cost" in l.lower() or "usage" in l.lower()]
        redis_delta = {k: (redis_before.get(k), redis_after.get(k)) for k in set(redis_before) | set(redis_after) if redis_before.get(k) != redis_after.get(k)}

        rec = {
            "case_id": case_id,
            "provider": provider,
            "trace_id": trace_id,
            "error": err,
            "client_info": client_info,
            "upstream_received": {
                "path": up_req["path"],
                "headers": up_req["headers"],
                "stream_options": (up_req.get("body") or {}).get("stream_options") if isinstance(up_req.get("body"), dict) else None,
                "model": (up_req.get("body") or {}).get("model") if isinstance(up_req.get("body"), dict) else None,
            } if up_req else None,
            "observations": [
                {
                    "id": o.get("id"),
                    "name": o.get("name"),
                    "type": o.get("type"),
                    "model": o.get("providedModelName") or o.get("model"),
                    "internalModelId": o.get("internalModelId"),
                    "usageDetails": o.get("usageDetails"),
                    "costDetails": o.get("costDetails"),
                    "totalCost": o.get("totalCost"),
                    "statusMessage": o.get("statusMessage"),
                    "level": o.get("level"),
                    "metadata_subset": {
                        k: v for k, v in (o.get("metadata") or {}).items()
                        if k.startswith("langfuse.gateway.") or k in ("scope.name",)
                    },
                }
                for o in obs
            ],
            "redis_delta": redis_delta,
            "gateway_spend_logs": spend_lines[-10:],
        }
        results.append(rec)
        o0 = rec["observations"][0] if rec["observations"] else None
        print(
            f"[{case_id}] obs={len(obs)} err={err} "
            f"usage={o0['usageDetails'] if o0 else None} "
            f"cost={o0['totalCost'] if o0 else None} "
            f"redis_delta={redis_delta}"
        )

    # ---------- ANTHROPIC SCENARIOS ----------
    def make_anth(tp: str, key: str, scenario_hdr: str, extra_hdrs: dict | None = None):
        hdrs = {"traceparent": tp, "x-tracecheck-scenario": scenario_hdr}
        if extra_hdrs:
            hdrs.update(extra_hdrs)
        return anthropic.Anthropic(
            base_url=f"{GW_URL}/anthropic",
            api_key=key,
            default_headers=hdrs,
        )

    anth_model = "claude-sonnet-4-5-20250929"

    for sc in ["cache_write", "cache_read", "thinking", "cache_write_1h", "cache_write_mixed"]:
        def _anth_sync(tp, key, sc=sc):
            c = make_anth(tp, key, sc)
            r = c.messages.create(model=anth_model, max_tokens=64, messages=[{"role": "user", "content": f"test {sc}"}])
            return {"usage": r.usage.model_dump() if r.usage else None}
        run_case(f"anthropic/create/{sc}", "anthropic", BRIDGE_ANTH, {"x-tracecheck-scenario": sc}, _anth_sync)

    # Anthropic streaming: output_only, cumulative, thinking (cumulative & output_only), cache_write_1h (cumulative), cache_write_mixed (cumulative)
    stream_cases = [
        ("create_stream/output_only", "cache_read", "output_only"),
        ("create_stream/cumulative", "cache_read", "cumulative"),
        ("create_stream/thinking_cumulative", "thinking", "cumulative"),
        ("create_stream/thinking_output_only", "thinking", "output_only"),
        ("create_stream/cache_write_1h", "cache_write_1h", "cumulative"),
        ("create_stream/cache_write_mixed", "cache_write_mixed", "cumulative"),
    ]
    for cname, sc, dstyle in stream_cases:
        def _anth_stream(tp, key, sc=sc, dstyle=dstyle):
            c = make_anth(tp, key, sc, {"x-tracecheck-delta-style": dstyle})
            events = []
            with c.messages.stream(model=anth_model, max_tokens=64, messages=[{"role": "user", "content": f"stream {cname}"}]) as s:
                for _ in s.text_stream:
                    pass
                msg = s.get_final_message()
                events.append(msg.usage.model_dump() if msg.usage else None)
            return {"final_usage": events[0]}
        run_case(
            f"anthropic/{cname}",
            "anthropic",
            BRIDGE_ANTH,
            {"x-tracecheck-scenario": sc, "x-tracecheck-delta-style": dstyle},
            _anth_stream,
        )

    # Anthropic stream early stop & mid-stream upstream disconnect
    def _anth_early_stop(tp, key):
        c = make_anth(tp, key, "cache_read", {"x-tracecheck-delta-style": "cumulative", "x-tracecheck-event-delay": "0.1"})
        stream = c.messages.create(model=anth_model, max_tokens=64, stream=True, messages=[{"role": "user", "content": "early stop"}])
        got = 0
        for ev in stream:
            got += 1
            if got >= 2:
                stream.close()
                break
        return {"events_read": got}
    run_case(
        "anthropic/create_stream/early_stop",
        "anthropic",
        BRIDGE_ANTH,
        {"x-tracecheck-scenario": "cache_read", "x-tracecheck-delta-style": "cumulative", "x-tracecheck-event-delay": "0.1"},
        _anth_early_stop,
    )

    def _anth_mid_fail(tp, key):
        c = make_anth(tp, key, "cache_read", {"x-tracecheck-delta-style": "cumulative", "x-tracecheck-fail-after": "2"})
        stream = c.messages.create(model=anth_model, max_tokens=64, stream=True, messages=[{"role": "user", "content": "mid fail"}])
        got = 0
        for _ in stream:
            got += 1
        return {"events_read": got}
    run_case(
        "anthropic/create_stream/mid_fail",
        "anthropic",
        BRIDGE_ANTH,
        {"x-tracecheck-scenario": "cache_read", "x-tracecheck-delta-style": "cumulative", "x-tracecheck-fail-after": "2"},
        _anth_mid_fail,
    )

    # ---------- OPENAI SCENARIOS ----------
    def make_oai(tp: str, key: str, sc: str):
        return openai.OpenAI(
            base_url=f"{GW_URL}/openai/v1",
            api_key=key,
            default_headers={"traceparent": tp, "x-tracecheck-scenario": sc},
        )

    for sc in ["cached", "reasoning"]:
        def _oai_chat(tp, key, sc=sc):
            c = make_oai(tp, key, sc)
            r = c.chat.completions.create(model="gpt-5", messages=[{"role": "user", "content": f"chat {sc}"}])
            return {"usage": r.usage.model_dump() if r.usage else None}
        run_case(f"openai/chat/{sc}", "openai", BRIDGE_OAI, {"x-tracecheck-scenario": sc}, _oai_chat)

        def _oai_chat_stream_usage(tp, key, sc=sc):
            c = make_oai(tp, key, sc)
            s = c.chat.completions.create(
                model="gpt-5",
                messages=[{"role": "user", "content": f"stream usage {sc}"}],
                stream=True,
                stream_options={"include_usage": True},
            )
            usages = [ch.usage.model_dump() for ch in s if ch.usage]
            return {"stream_usages": usages}
        run_case(f"openai/chat_stream_usage/{sc}", "openai", BRIDGE_OAI, {"x-tracecheck-scenario": sc}, _oai_chat_stream_usage)

        def _oai_chat_stream_no_usage(tp, key, sc=sc):
            c = make_oai(tp, key, sc)
            s = c.chat.completions.create(
                model="gpt-5",
                messages=[{"role": "user", "content": f"stream no usage {sc}"}],
                stream=True,
            )
            usages = [ch.usage.model_dump() for ch in s if ch.usage]
            return {"stream_usages": usages}
        run_case(f"openai/chat_stream_no_usage/{sc}", "openai", BRIDGE_OAI, {"x-tracecheck-scenario": sc}, _oai_chat_stream_no_usage)

        def _oai_responses(tp, key, sc=sc):
            c = make_oai(tp, key, sc)
            r = c.responses.create(model="gpt-5", input=f"responses {sc}")
            return {"usage": r.usage.model_dump() if r.usage else None}
        run_case(f"openai/responses/{sc}", "openai", BRIDGE_OAI, {"x-tracecheck-scenario": sc}, _oai_responses)

        def _oai_responses_stream(tp, key, sc=sc):
            c = make_oai(tp, key, sc)
            usages = []
            with c.responses.stream(model="gpt-5", input=f"responses stream {sc}") as s:
                for ev in s:
                    if getattr(ev, "type", None) == "response.completed":
                        u = getattr(ev.response, "usage", None)
                        if u:
                            usages.append(u.model_dump())
            return {"stream_usages": usages}
        run_case(f"openai/responses_stream/{sc}", "openai", BRIDGE_OAI, {"x-tracecheck-scenario": sc}, _oai_responses_stream)

    # ---------- GEMINI SCENARIOS ----------
    # 1. Native google-genai SDK pointed at gateway (probe unsupported route)
    def _gemini_native(tp, key):
        c = genai.Client(
            api_key=key,
            http_options=genai_types.HttpOptions(
                base_url=GW_URL,
                headers={"traceparent": tp, "x-tracecheck-scenario": "thinking"},
            ),
        )
        r = c.models.generate_content(model="gemini-2.5-pro", contents="hi")
        return {"text": r.text}
    run_case("gemini/native_sdk/thinking", "gemini", None, {}, _gemini_native)

    # 2. Gemini model via OpenAI-compat route (the only API format Langfuse AI Gateway exposes for Gemini)
    for sc in ["cached", "reasoning"]:
        def _gemini_oai(tp, key, sc=sc):
            c = make_oai(tp, key, sc)
            r = c.chat.completions.create(model="gemini-2.5-pro", messages=[{"role": "user", "content": f"gemini oai {sc}"}])
            return {"usage": r.usage.model_dump() if r.usage else None}
        run_case(f"gemini/oai_compat/{sc}", "gemini", BRIDGE_OAI, {"x-tracecheck-scenario": sc}, _gemini_oai)

    out_path = DIR / "gateway_sdk_results.json"
    out_path.write_text(json.dumps({
        "sdk_versions": {
            "anthropic": anthropic.__version__,
            "openai": openai.__version__,
            "google_genai": genai.__version__,
        },
        "results": results,
    }, indent=2, ensure_ascii=False) + "\n")
    print(f"\nWrote {len(results)} results to {out_path}")


if __name__ == "__main__":
    main()
