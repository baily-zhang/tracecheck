"""Follow-up targeted probes:
1. OpenAI Responses streaming via raw responses.create(stream=True) (no helper error)
2. Anthropic true early stop with 1.0s event delay (verify if gateway drops or keeps message_start usage)
3. Large payload (8 MiB text prompt) through gateway (max_request_bytes=16 MiB) into Langfuse
4. Probe why gemini-2.5-pro on OPENAI connection returned 400 Invalid gateway model, and test with connection prefix / customModels
"""

import base64
import json
import pathlib
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import anthropic
import openai

DIR = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(DIR))
from setup_gateway import Client, load_env, WEB  # noqa: E402

GW_URL = "http://127.0.0.1:44601"
LF_URL = "http://127.0.0.1:44600"
BRIDGE_ANTH = "http://127.0.0.1:44611"
BRIDGE_OAI = "http://127.0.0.1:44612"


def set_bridge(url: str, hdrs: dict):
    req = urllib.request.Request(
        f"{url}/_set_scenario",
        data=json.dumps(hdrs).encode(),
        headers={"content-type": "application/json"},
        method="POST",
    )
    urllib.request.urlopen(req, timeout=10).read()


def get_spend(redis_auth: str) -> float:
    out = subprocess.check_output(
        ["docker", "exec", "ind-langfuse-gateway-redis", "redis-cli", "-a", redis_auth, "--no-auth-warning", "KEYS", "gateway-spend:*"],
        text=True,
    )
    keys = [k.strip() for k in out.splitlines() if k.strip()]
    total = 0.0
    for k in keys:
        v = subprocess.check_output(
            ["docker", "exec", "ind-langfuse-gateway-redis", "redis-cli", "-a", redis_auth, "--no-auth-warning", "GET", k],
            text=True,
        ).strip()
        total += float(v or 0)
    return total


def fetch_obs(auth: str, trace_id: str, timeout: float = 12.0) -> list[dict]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        params = urllib.parse.urlencode({"fields": "core,basic,model,usage,metadata,io", "traceId": trace_id, "limit": 50})
        req = urllib.request.Request(f"{LF_URL}/api/public/v2/observations?{params}", headers={"Authorization": f"Basic {auth}"})
        data = json.load(urllib.request.urlopen(req, timeout=15))["data"]
        if data:
            return data
        time.sleep(0.5)
    return []


def main():
    env = load_env()
    redis_auth = env["REDIS_AUTH"]
    lf_auth = base64.b64encode(
        f"{env['LANGFUSE_INIT_PROJECT_PUBLIC_KEY']}:{env['LANGFUSE_INIT_PROJECT_SECRET_KEY']}".encode()
    ).decode()
    gw_key = json.loads((DIR / "gateway_spend_key.json").read_text())["result"]["data"]["json"]["secretKey"]

    out = {}

    # 1. OpenAI Responses create(stream=True)
    for idx, sc in enumerate(["cached", "reasoning"], start=0xB00001):
        tid = f"{idx:032x}"
        tp = f"00-{tid}-{idx:016x}-01"
        set_bridge(BRIDGE_OAI, {"x-tracecheck-scenario": sc})
        s0 = get_spend(redis_auth)
        c = openai.OpenAI(base_url=f"{GW_URL}/openai/v1", api_key=gw_key, default_headers={"traceparent": tp})
        events = list(c.responses.create(model="gpt-5", input=f"resp raw stream {sc}", stream=True))
        comp = [e for e in events if getattr(e, "type", None) == "response.completed"]
        u = comp[0].response.usage.model_dump() if comp and comp[0].response.usage else None
        time.sleep(1.5)
        obs = fetch_obs(lf_auth, tid)
        s1 = get_spend(redis_auth)
        out[f"openai/responses_raw_stream/{sc}"] = {
            "client_usage": u,
            "obs_count": len(obs),
            "usageDetails": obs[0].get("usageDetails") if obs else None,
            "costDetails": obs[0].get("costDetails") if obs else None,
            "totalCost": obs[0].get("totalCost") if obs else None,
            "redis_delta": round(s1 - s0, 9),
        }
        print(f"[responses_raw_stream/{sc}]", out[f"openai/responses_raw_stream/{sc}"])

    # 2. Anthropic slow early stop (1.0s per event, close immediately after message_start)
    tid = f"{0xB00010:032x}"
    tp = f"00-{tid}-{0xB00010:016x}-01"
    set_bridge(BRIDGE_ANTH, {"x-tracecheck-scenario": "cache_read", "x-tracecheck-delta-style": "cumulative", "x-tracecheck-event-delay": "1.0"})
    s0 = get_spend(redis_auth)
    c = anthropic.Anthropic(base_url=f"{GW_URL}/anthropic", api_key=gw_key, default_headers={"traceparent": tp})
    stream = c.messages.create(model="claude-sonnet-4-5-20250929", max_tokens=64, stream=True, messages=[{"role": "user", "content": "slow early stop"}])
    seen_types = []
    for ev in stream:
        seen_types.append(ev.type)
        if ev.type == "message_start":
            stream.close()
            break
    time.sleep(3.0)
    obs = fetch_obs(lf_auth, tid)
    s1 = get_spend(redis_auth)
    out["anthropic/slow_early_stop"] = {
        "client_seen_events": seen_types,
        "obs_count": len(obs),
        "usageDetails": obs[0].get("usageDetails") if obs else None,
        "costDetails": obs[0].get("costDetails") if obs else None,
        "totalCost": obs[0].get("totalCost") if obs else None,
        "level": obs[0].get("level") if obs else None,
        "statusMessage": obs[0].get("statusMessage") if obs else None,
        "redis_delta": round(s1 - s0, 9),
    }
    print("[anthropic/slow_early_stop]", out["anthropic/slow_early_stop"])

    # 3. Large payload 8 MiB text prompt through gateway
    tid = f"{0xB00020:032x}"
    tp = f"00-{tid}-{0xB00020:016x}-01"
    set_bridge(BRIDGE_ANTH, {"x-tracecheck-scenario": "cache_read"})
    s0 = get_spend(redis_auth)
    c = anthropic.Anthropic(base_url=f"{GW_URL}/anthropic", api_key=gw_key, default_headers={"traceparent": tp})
    big_text = "A" * (8 * 1024 * 1024)
    err_8m = None
    try:
        r = c.messages.create(model="claude-sonnet-4-5-20250929", max_tokens=32, messages=[{"role": "user", "content": big_text}])
    except Exception as e:
        err_8m = f"{type(e).__name__}: {e}"
    time.sleep(3.0)
    obs = fetch_obs(lf_auth, tid)
    s1 = get_spend(redis_auth)
    inp_len = len(json.dumps(obs[0].get("input"))) if obs and obs[0].get("input") is not None else 0
    out["payload/8m_anthropic"] = {
        "error": err_8m,
        "obs_count": len(obs),
        "usageDetails": obs[0].get("usageDetails") if obs else None,
        "totalCost": obs[0].get("totalCost") if obs else None,
        "stored_input_json_len": inp_len,
        "redis_delta": round(s1 - s0, 9),
    }
    print("[payload/8m_anthropic]", out["payload/8m_anthropic"])

    # 4. Large payload 17 MiB (> 16 MiB max_request_bytes)
    tid = f"{0xB00021:032x}"
    tp = f"00-{tid}-{0xB00021:016x}-01"
    c = anthropic.Anthropic(base_url=f"{GW_URL}/anthropic", api_key=gw_key, default_headers={"traceparent": tp})
    err_17m = None
    try:
        c.messages.create(model="claude-sonnet-4-5-20250929", max_tokens=32, messages=[{"role": "user", "content": "B" * (17 * 1024 * 1024)}])
    except Exception as e:
        err_17m = f"{type(e).__name__}: {e}"
    out["payload/17m_anthropic"] = {"error": err_17m}
    print("[payload/17m_anthropic]", out["payload/17m_anthropic"])

    # 5. Probe gemini-2.5-pro with connection prefix "mock-openai:gemini-2.5-pro" and check addConnectionCustomModel
    tid = f"{0xB00030:032x}"
    tp = f"00-{tid}-{0xB00030:016x}-01"
    set_bridge(BRIDGE_OAI, {"x-tracecheck-scenario": "reasoning"})
    c = openai.OpenAI(base_url=f"{GW_URL}/openai/v1", api_key=gw_key, default_headers={"traceparent": tp})
    for mname in ["mock-openai:gemini-2.5-pro", "mock-openai/gemini-2.5-pro"]:
        try:
            r = c.chat.completions.create(model=mname, messages=[{"role": "user", "content": "hi"}])
            print(f"[gemini prefix {mname}] OK:", r.usage.model_dump() if r.usage else None)
            out[f"gemini_prefix/{mname}"] = {"ok": True, "usage": r.usage.model_dump() if r.usage else None}
        except Exception as e:
            print(f"[gemini prefix {mname}] ERR:", e)
            out[f"gemini_prefix/{mname}"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    time.sleep(2.0)
    obs = fetch_obs(lf_auth, tid, timeout=6.0)
    if obs:
        out["gemini_prefix_obs"] = [
            {"usageDetails": o.get("usageDetails"), "costDetails": o.get("costDetails"), "totalCost": o.get("totalCost"), "model": o.get("providedModelName")}
            for o in obs
        ]
        print("[gemini_prefix_obs]", out["gemini_prefix_obs"])

    (DIR / "gateway_probes.json").write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
