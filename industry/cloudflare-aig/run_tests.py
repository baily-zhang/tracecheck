#!/usr/bin/env python3
"""Run Cloudflare AI Gateway tracecheck suite against Workers AI (real provider, response usage as truth).

Usage:
    python3 run_tests.py [--create-gateway] [--delete-gateway] [--out results_raw.json]

Loads credentials from ~/.tracecheck-secrets/cloudflare-aig.env in memory only.
All saved outputs are scrubbed of API tokens and account IDs.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cf_common  # noqa: E402

UA = "curl/8.7.1"


def parse_sse(raw: bytes) -> dict[str, Any]:
    """Parse SSE stream bytes into events, assembled text/reasoning, and final usage."""
    text = raw.decode("utf-8", errors="replace")
    events: list[Any] = []
    usage_events: list[dict[str, Any]] = []
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    reasoning_fields: list[str] = []
    models_seen: list[str] = []
    done_seen = False

    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload_str = line[5:].strip()
        if payload_str == "[DONE]":
            done_seen = True
            continue
        try:
            obj = json.loads(payload_str)
        except json.JSONDecodeError:
            events.append({"_raw": payload_str[:200]})
            continue
        events.append(obj)
        if isinstance(obj, dict):
            if obj.get("model") and obj["model"] not in models_seen:
                models_seen.append(obj["model"])
            if obj.get("usage"):
                usage_events.append(obj["usage"])
            # OpenAI-compat chunk
            for ch in obj.get("choices") or []:
                delta = ch.get("delta") or {}
                if delta.get("content"):
                    content_parts.append(str(delta["content"]))
                for rkey in ("reasoning_content", "reasoning"):
                    if delta.get(rkey):
                        reasoning_parts.append(str(delta[rkey]))
                        if rkey not in reasoning_fields:
                            reasoning_fields.append(rkey)
            # Native Workers AI SSE chunk
            if "response" in obj and isinstance(obj["response"], str):
                content_parts.append(obj["response"])

    return {
        "event_count": len(events),
        "done_seen": done_seen,
        "models_seen": models_seen,
        "usage_events": usage_events,
        "final_usage": usage_events[-1] if usage_events else None,
        "content_preview": "".join(content_parts)[:300],
        "reasoning_fields": reasoning_fields,
        "reasoning_preview": "".join(reasoning_parts)[:300],
        "last_event": events[-1] if events else None,
    }


def parse_json_response(raw: bytes) -> dict[str, Any]:
    text = raw.decode("utf-8", errors="replace")
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return {"raw_preview": text[:500], "usage": None}
    if not isinstance(obj, dict):
        return {"raw_preview": str(obj)[:500], "usage": None}

    # Native /ai/run envelope wraps inside "result"
    inner = obj.get("result") if isinstance(obj.get("result"), dict) else obj
    usage = inner.get("usage")
    content = None
    reasoning = None
    reasoning_field = None
    if isinstance(inner.get("choices"), list) and inner["choices"]:
        msg = inner["choices"][0].get("message") or {}
        content = msg.get("content")
        for rkey in ("reasoning_content", "reasoning"):
            if msg.get(rkey):
                reasoning = msg.get(rkey)
                reasoning_field = rkey
                break
    elif "response" in inner:
        content = inner.get("response")

    return {
        "model": inner.get("model"),
        "usage": usage,
        "content_preview": str(content)[:300] if content is not None else None,
        "reasoning_field": reasoning_field,
        "reasoning_preview": str(reasoning)[:300] if reasoning is not None else None,
        "errors": obj.get("errors") or obj.get("error"),
        "success": obj.get("success"),
    }


def send_case(spec: dict[str, Any], secrets: dict[str, str], run_id: str) -> dict[str, Any]:
    acct = secrets["CLOUDFLARE_ACCOUNT_ID"]
    tok = secrets["CLOUDFLARE_API_TOKEN"]
    mode = spec["endpoint_mode"]
    payload = spec["payload"]
    extra_hdrs = dict(spec.get("headers") or {})
    if spec.get("include_case_metadata", True):
        extra_hdrs["cf-aig-metadata"] = json.dumps({"case": spec["id"], "run": run_id})
    extra_hdrs.setdefault("User-Agent", UA)

    t0 = time.time()
    if mode == "gateway":
        status, hdrs, raw = cf_common.gateway_post(
            spec["path"],
            payload,
            extra_headers=extra_hdrs,
            secrets=secrets,
            timeout=120,
        )
    elif mode == "rest_api":
        url = f"{cf_common.CF_API_BASE}/accounts/{acct}/{spec['path'].lstrip('/')}"
        headers = {
            "Authorization": f"Bearer {tok}",
            "Content-Type": "application/json",
            "cf-aig-gateway-id": cf_common.GATEWAY_ID,
            **extra_hdrs,
        }
        status, hdrs, raw = cf_common._http_request(
            "POST", url, headers, json.dumps(payload).encode("utf-8"), timeout=120
        )
    else:
        raise ValueError(f"Unknown endpoint_mode: {mode}")
    elapsed_ms = round((time.time() - t0) * 1000, 1)

    cf_hdrs = {k: v for k, v in hdrs.items() if k.startswith("cf-aig") or k in ("content-type", "cf-ray")}
    is_stream = bool(payload.get("stream"))
    if status == 200 and (is_stream or "text/event-stream" in hdrs.get("content-type", "")):
        parsed = parse_sse(raw)
        resp_usage = parsed["final_usage"]
    else:
        parsed = parse_json_response(raw)
        resp_usage = parsed.get("usage")

    return {
        "id": spec["id"],
        "description": spec["description"],
        "endpoint_mode": mode,
        "path": spec["path"],
        "request_model": payload.get("model") or spec.get("model_label"),
        "stream": is_stream,
        "stream_options": payload.get("stream_options"),
        "cache_ttl_header": extra_hdrs.get("cf-aig-cache-ttl"),
        "http_status": status,
        "elapsed_ms": elapsed_ms,
        "cf_headers": cf_hdrs,
        "log_id": cf_hdrs.get("cf-aig-log-id"),
        "cache_status_header": cf_hdrs.get("cf-aig-cache-status"),
        "response_usage": resp_usage,
        "parsed": parsed,
    }


def build_cases(run_id: str) -> list[dict[str, Any]]:
    # Unique token inside cache prompts per run_id so repeated re-runs always test a fresh MISS -> HIT pair.
    cache_ns_prompt = f"Answer in exactly 3 words: what color is a clear sky? [tag:{run_id}-ns]"
    cache_st_prompt = f"Answer in exactly 3 words: what color is fresh grass? [tag:{run_id}-st]"

    return [
        # 1. Small Meta Llama non-streaming via /compat/chat/completions
        {
            "id": "compat_llama_nonstream",
            "description": "OpenAI compat non-streaming (Meta Llama 3.2 11B)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "payload": {
                "model": "workers-ai/@cf/meta/llama-3.2-11b-vision-instruct",
                "messages": [{"role": "user", "content": "Reply with exactly two words: blue ocean."}],
                "max_tokens": 20,
                "temperature": 0,
            },
        },
        # 2. Small Meta Llama non-streaming via /workers-ai/v1/chat/completions
        {
            "id": "workersai_v1_llama_nonstream",
            "description": "Workers AI OpenAI-compat path via gateway non-streaming (Meta Llama 3.2 11B)",
            "endpoint_mode": "gateway",
            "path": "workers-ai/v1/chat/completions",
            "payload": {
                "model": "@cf/meta/llama-3.2-11b-vision-instruct",
                "messages": [{"role": "user", "content": "Reply with exactly two words: green forest."}],
                "max_tokens": 20,
                "temperature": 0,
            },
        },
        # 3. Native Workers AI REST /ai/run/@cf/... routed through gateway via cf-aig-gateway-id
        {
            "id": "rest_airun_llama_nonstream",
            "description": "REST API /ai/run/@cf/... with cf-aig-gateway-id non-streaming (Meta Llama 3.2 11B)",
            "endpoint_mode": "rest_api",
            "path": "ai/run/@cf/meta/llama-3.2-11b-vision-instruct",
            "model_label": "@cf/meta/llama-3.2-11b-vision-instruct",
            "payload": {
                "messages": [{"role": "user", "content": "Reply with exactly two words: red apple."}],
                "max_tokens": 20,
                "temperature": 0,
            },
        },
        # 4. Streaming WITH include_usage via /compat/chat/completions (Llama)
        {
            "id": "compat_llama_stream_usage",
            "description": "OpenAI compat streaming WITH include_usage=true (Meta Llama 3.2 11B)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "payload": {
                "model": "workers-ai/@cf/meta/llama-3.2-11b-vision-instruct",
                "messages": [{"role": "user", "content": "Count from 1 to 5 separated by commas."}],
                "max_tokens": 30,
                "temperature": 0,
                "stream": True,
                "stream_options": {"include_usage": True},
            },
        },
        # 5. Streaming WITHOUT include_usage via /compat/chat/completions (Llama)
        {
            "id": "compat_llama_stream_no_usage",
            "description": "OpenAI compat streaming WITHOUT include_usage (Meta Llama 3.2 11B)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "payload": {
                "model": "workers-ai/@cf/meta/llama-3.2-11b-vision-instruct",
                "messages": [{"role": "user", "content": "Count from 6 to 10 separated by commas."}],
                "max_tokens": 30,
                "temperature": 0,
                "stream": True,
            },
        },
        # 6. Streaming WITH include_usage via /workers-ai/v1/chat/completions (Granite)
        {
            "id": "workersai_v1_granite_stream_usage",
            "description": "Workers AI v1 path streaming WITH include_usage=true (Granite 4.0 Micro)",
            "endpoint_mode": "gateway",
            "path": "workers-ai/v1/chat/completions",
            "payload": {
                "model": "@cf/ibm-granite/granite-4.0-h-micro",
                "messages": [{"role": "user", "content": "Name three primary colors in one short line."}],
                "max_tokens": 30,
                "temperature": 0,
                "stream": True,
                "stream_options": {"include_usage": True},
            },
        },
        # 7. Streaming WITHOUT include_usage via /workers-ai/v1/chat/completions (Granite)
        {
            "id": "workersai_v1_granite_stream_no_usage",
            "description": "Workers AI v1 path streaming WITHOUT include_usage (Granite 4.0 Micro)",
            "endpoint_mode": "gateway",
            "path": "workers-ai/v1/chat/completions",
            "payload": {
                "model": "@cf/ibm-granite/granite-4.0-h-micro",
                "messages": [{"role": "user", "content": "Name three planets in one short line."}],
                "max_tokens": 30,
                "temperature": 0,
                "stream": True,
            },
        },
        # 8. Native REST /ai/run/@cf/... streaming (Granite)
        {
            "id": "rest_airun_granite_stream",
            "description": "REST API /ai/run/@cf/... streaming with cf-aig-gateway-id (Granite 4.0 Micro)",
            "endpoint_mode": "rest_api",
            "path": "ai/run/@cf/ibm-granite/granite-4.0-h-micro",
            "model_label": "@cf/ibm-granite/granite-4.0-h-micro",
            "payload": {
                "messages": [{"role": "user", "content": "Name two oceans in one short line."}],
                "max_tokens": 30,
                "temperature": 0,
                "stream": True,
            },
        },
        # 9. Reasoning model non-streaming: @cf/openai/gpt-oss-20b via /compat/chat/completions
        {
            "id": "compat_gptoss20b_reasoning_nonstream",
            "description": "Reasoning model non-streaming via /compat (OpenAI gpt-oss-20b, effort=low)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "payload": {
                "model": "workers-ai/@cf/openai/gpt-oss-20b",
                "messages": [{"role": "user", "content": "What is 23 * 19? Reply with only the final integer."}],
                "reasoning_effort": "low",
                "max_tokens": 200,
                "temperature": 0,
            },
        },
        # 10. Reasoning model streaming WITH include_usage: @cf/openai/gpt-oss-20b via /compat
        {
            "id": "compat_gptoss20b_reasoning_stream",
            "description": "Reasoning model streaming WITH include_usage via /compat (OpenAI gpt-oss-20b, effort=low)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "payload": {
                "model": "workers-ai/@cf/openai/gpt-oss-20b",
                "messages": [{"role": "user", "content": "What is 17 * 24? Reply with only the final integer."}],
                "reasoning_effort": "low",
                "max_tokens": 200,
                "temperature": 0,
                "stream": True,
                "stream_options": {"include_usage": True},
            },
        },
        # 11. Second reasoning model (also priced for cached input): @cf/google/gemma-4-26b-a4b-it
        {
            "id": "compat_gemma4_reasoning_nonstream",
            "description": "Reasoning model non-streaming via /compat (Google Gemma 4 26B A4B)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "payload": {
                "model": "workers-ai/@cf/google/gemma-4-26b-a4b-it",
                "messages": [{"role": "user", "content": "What is 14 * 18? Reply with only the final integer."}],
                "max_tokens": 200,
                "temperature": 0,
            },
        },
        # 12a. Gateway cache MISS (non-streaming, cf-aig-cache-ttl: 300)
        {
            "id": "cache_nonstream_miss",
            "description": "Gateway cache MISS non-streaming (cf-aig-cache-ttl: 300, Granite 4.0 Micro)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "include_case_metadata": False,
            "headers": {
                "cf-aig-cache-ttl": "300",
                "cf-aig-metadata": json.dumps({"case": "cache_nonstream", "run": run_id}),
            },
            "payload": {
                "model": "workers-ai/@cf/ibm-granite/granite-4.0-h-micro",
                "messages": [{"role": "user", "content": cache_ns_prompt}],
                "max_tokens": 20,
                "temperature": 0,
            },
            "sleep_after": 3,
        },
        # 12b. Gateway cache HIT (identical request to 12a)
        {
            "id": "cache_nonstream_hit",
            "description": "Gateway cache HIT non-streaming (identical to 12a, cf-aig-cache-ttl: 300)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "include_case_metadata": False,
            "headers": {
                "cf-aig-cache-ttl": "300",
                "cf-aig-metadata": json.dumps({"case": "cache_nonstream", "run": run_id}),
            },
            "payload": {
                "model": "workers-ai/@cf/ibm-granite/granite-4.0-h-micro",
                "messages": [{"role": "user", "content": cache_ns_prompt}],
                "max_tokens": 20,
                "temperature": 0,
            },
        },
        # 13a. Gateway cache MISS (streaming, cf-aig-cache-ttl: 300)
        {
            "id": "cache_stream_miss",
            "description": "Gateway cache MISS streaming (cf-aig-cache-ttl: 300, Granite 4.0 Micro)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "include_case_metadata": False,
            "headers": {
                "cf-aig-cache-ttl": "300",
                "cf-aig-metadata": json.dumps({"case": "cache_stream", "run": run_id}),
            },
            "payload": {
                "model": "workers-ai/@cf/ibm-granite/granite-4.0-h-micro",
                "messages": [{"role": "user", "content": cache_st_prompt}],
                "max_tokens": 20,
                "temperature": 0,
                "stream": True,
                "stream_options": {"include_usage": True},
            },
            "sleep_after": 3,
        },
        # 13b. Gateway cache HIT (identical streaming request to 13a)
        {
            "id": "cache_stream_hit",
            "description": "Gateway cache HIT streaming (identical to 13a, cf-aig-cache-ttl: 300)",
            "endpoint_mode": "gateway",
            "path": "compat/chat/completions",
            "include_case_metadata": False,
            "headers": {
                "cf-aig-cache-ttl": "300",
                "cf-aig-metadata": json.dumps({"case": "cache_stream", "run": run_id}),
            },
            "payload": {
                "model": "workers-ai/@cf/ibm-granite/granite-4.0-h-micro",
                "messages": [{"role": "user", "content": cache_st_prompt}],
                "max_tokens": 20,
                "temperature": 0,
                "stream": True,
                "stream_options": {"include_usage": True},
            },
        },
    ]


def fetch_graphql_analytics(secrets: dict[str, str], start_iso: str, end_iso: str) -> dict[str, Any]:
    acct = secrets["CLOUDFLARE_ACCOUNT_ID"]
    query = """
    query ($accountTag: string!, $limit: uint64!, $start: Time!, $end: Time!) {
      viewer {
        accounts(filter: { accountTag: $accountTag }) {
          byModelCached: aiGatewayRequestsAdaptiveGroups(
            limit: $limit
            filter: { datetimeHour_geq: $start, datetimeHour_leq: $end, gateway: "tracecheck" }
          ) {
            count
            sum {
              cachedRequests
              erroredRequests
              cost
              tokensIn
              tokensOut
              totalTokens
              uncachedTokensIn
              uncachedTokensOut
              cachedTokensIn
              cachedTokensOut
              freshInputTokens
              cacheReadTokens
              cacheWriteTokens
              contextTokens
            }
            dimensions {
              provider
              model
              cached
              statusCode
            }
          }
          perRequest: aiGatewayRequestsAdaptiveGroups(
            limit: $limit
            filter: { datetimeHour_geq: $start, datetimeHour_leq: $end, gateway: "tracecheck" }
            orderBy: [datetime_ASC]
          ) {
            count
            sum {
              cost
              tokensIn
              tokensOut
              totalTokens
              uncachedTokensIn
              uncachedTokensOut
              cachedTokensIn
              cachedTokensOut
              cacheReadTokens
              cacheWriteTokens
            }
            dimensions {
              datetime
              requestId
              sampleInterval
              model
              provider
              cached
              statusCode
              tokensIn
              tokensOut
              cost
              usageMetadataRaw
            }
          }
        }
      }
    }
    """
    st, _, body = cf_common.cf_api(
        "POST",
        "/graphql",
        secrets=secrets,
        payload={
            "query": query,
            "variables": {
                "accountTag": acct,
                "limit": 100,
                "start": start_iso,
                "end": end_iso,
            },
        },
    )
    return {"http_status": st, "body": body}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--create-gateway", action="store_true")
    ap.add_argument("--delete-gateway", action="store_true")
    ap.add_argument("--wait-logs", type=int, default=12, help="Seconds to wait before reading logs/analytics")
    ap.add_argument("--out", default=os.path.join(HERE, "results_raw.json"))
    args = ap.parse_args()

    secrets = cf_common.load_secrets()
    run_id = dt.datetime.now(dt.timezone.utc).strftime("r%Y%m%d%H%M%S")
    start_dt = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)

    gw_create_resp = None
    if args.create_gateway:
        st_c, gw_create_resp = cf_common.create_gateway(
            gateway_id=cf_common.GATEWAY_ID,
            collect_logs=True,
            cache_invalidate_on_update=True,
            cache_ttl=0,
            rate_limiting_interval=0,
            rate_limiting_limit=0,
            rate_limiting_technique="fixed",
            secrets=secrets,
        )
        print(f"Create gateway HTTP: {st_c}")

    cases = build_cases(run_id)
    results = []
    for idx, spec in enumerate(cases, 1):
        print(f"[{idx:02d}/{len(cases)}] Running {spec['id']} ({spec['path']})...", flush=True)
        res = send_case(spec, secrets, run_id)
        print(
            f"    HTTP={res['http_status']} cache={res['cache_status_header']} "
            f"log_id={res['log_id']} usage={res['response_usage']}",
            flush=True,
        )
        results.append(res)
        if spec.get("sleep_after"):
            time.sleep(spec["sleep_after"])

    print(f"Waiting {args.wait_logs}s for logs and GraphQL analytics to settle...", flush=True)
    time.sleep(args.wait_logs)

    st_logs, logs_body = cf_common.list_logs(cf_common.GATEWAY_ID, per_page=50, page=1, secrets=secrets)
    logs_list = logs_body.get("result", []) if isinstance(logs_body, dict) else []
    logs_by_id = {row.get("id"): row for row in logs_list if isinstance(row, dict) and row.get("id")}

    # Fetch individual log detail for a few representative cases (non-stream, stream, reasoning, cache hit)
    detail_ids = [
        r["log_id"]
        for r in results
        if r.get("log_id")
        and r["id"]
        in (
            "compat_llama_nonstream",
            "compat_llama_stream_no_usage",
            "compat_gptoss20b_reasoning_nonstream",
            "cache_nonstream_hit",
            "cache_stream_hit",
        )
    ]
    log_details: dict[str, Any] = {}
    for lid in detail_ids:
        st_d, d_body = cf_common.get_log_detail(lid, cf_common.GATEWAY_ID, secrets=secrets)
        log_details[lid] = {"http_status": st_d, "body": d_body}

    end_dt = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
    gql = fetch_graphql_analytics(
        secrets,
        start_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        end_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )

    # Match each case to its gateway log row
    for r in results:
        lid = r.get("log_id")
        r["gateway_log"] = logs_by_id.get(lid) if lid else None

    gw_delete_resp = None
    if args.delete_gateway:
        st_del, gw_delete_resp = cf_common.delete_gateway(cf_common.GATEWAY_ID, secrets=secrets)
        print(f"Delete gateway HTTP: {st_del}")

    out_obj = cf_common.redact(
        {
            "run_id": run_id,
            "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "gateway_id": cf_common.GATEWAY_ID,
            "gateway_create": gw_create_resp,
            "gateway_delete": gw_delete_resp,
            "cases": results,
            "all_logs_http_status": st_logs,
            "all_logs_result_info": logs_body.get("result_info") if isinstance(logs_body, dict) else None,
            "all_logs": logs_list,
            "log_details": log_details,
            "graphql_analytics": gql,
        },
        secrets,
    )

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out_obj, f, indent=2)
    print(f"Wrote redacted results to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
