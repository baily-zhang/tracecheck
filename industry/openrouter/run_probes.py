"""Phase 1B: Direct OpenRouter real-provider probes (FREE MODELS ONLY).

Runs 12 requests against live verified $0 ':free' models across Nvidia, Baidu,
and Liquid providers:
  1-4: Non-stream default vs usage:{include:true} vs stream default vs stream include_usage
       (identical prompt on nvidia/nemotron-3.5-lightning:free with reasoning disabled)
  5-6: Reasoning non-stream vs stream on nvidia/nemotron-3.5-lightning:free
  7-8: Reasoning non-stream vs stream (without include_usage) on baidu/ernie-5.5-flash-preview:free
  9:   Mixed CJK + Python code prompt on liquid/lfm-3-1.7b:free (native vs normalized tokenizer)
  10-11: Prompt caching pair (~2,600-token static system prompt) on baidu/ernie-5.5-flash-preview:free
  12:  Early stream abort after 5 content chunks on baidu/ernie-5.5-flash-preview:free

For every call, records the full response usage object (and SSE chunk details),
polls GET /api/v1/generation?id=<id>, and snapshots /api/v1/key, /api/v1/credits,
and /api/v1/activity.

Output: industry/openrouter/raw_probes.json
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import or_common

OUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "raw_probes.json")


def build_long_system_prompt() -> str:
    """Build a ~2,600-token deterministic technical specification for cache testing."""
    sections = []
    topics = [
        ("Architecture Overview", "distributed telemetry ingestion, span validation, attribute normalization, and multi-tenant isolation"),
        ("Transport & Framing", "HTTP/2 multiplexing, protobuf serialization, gzip decompression limits, and connection pooling"),
        ("Retry & Backoff Policy", "exponential backoff starting at 250 milliseconds with full jitter up to 30000 milliseconds cap"),
        ("Schema Validation", "OpenTelemetry GenAI semantic conventions, token count monotonicity, and timestamp sanity checks"),
        ("Batching & Flush Controls", "maximum batch size of 512 spans or 4194304 bytes uncompressed with a 5000 millisecond flush timer"),
        ("Sampling & Filtering", "tail-based sampling policies, error retention guarantees, and high-latency trace promotion"),
        ("Security & Redaction", "header scrubbing, bearer token redaction, PII regex stripping, and tenant-scoped encryption keys"),
        ("Storage Compaction", "columnar block merging, inverted index construction, bloom filters on trace IDs, and tiering"),
        ("Query Execution", "predicate pushdown, time-range partition pruning, concurrent fan-out, and result pagination"),
        ("Alerting & SLO Tracking", "burn-rate calculations, ingestion lag budgets, drop-rate counters, and synthetic canary probes"),
        ("Cost Attribution", "per-model token pricing tables, cache read discounts, cache write TTL multipliers, and reasoning subsets"),
        ("Incident Runbook", "backpressure mitigation, dead-letter replay procedures, schema rollback, and quota escalation"),
    ]
    for idx, (title, focus) in enumerate(topics, start=1):
        paras = [
            f"## Section {idx}: {title}",
            (
                f"Component group {idx} governs {focus} across regional edge gateways and core storage nodes. "
                f"Every record entering stage {idx} carries a deterministic correlation identifier, a monotonic sequence "
                f"counter, a normalized provider slug, and an immutable pricing snapshot version tag (v2026.{idx:02d})."
            ),
            (
                f"Operational invariants for {title.lower()}: (a) partial failures must never silently drop usage "
                f"accounting fields; (b) counters for prompt, completion, cached-read, cache-write, and reasoning tokens "
                f"must preserve exact provider semantics without double counting subsets; (c) queue depth threshold "
                f"for stage {idx} is {100 * idx} pending frames with a circuit-breaker cooldown of {5 * idx} seconds."
            ),
            (
                f"Audit checklist {idx}.1 through {idx}.4: verify serialization round-trip fidelity, inspect raw HTTP "
                f"response headers for rate-limit signals, reconcile client-observed usage objects against asynchronous "
                f"server-side generation ledgers, and confirm zero unexpected billing drift on zero-cost test tiers."
            ),
            (
                f"Extended diagnostics for stage {idx}: record both provider-native tokenizer counters and normalized "
                f"cross-model token counts, verify streaming terminal usage emission when stream_options is omitted, "
                f"and track client-cancelled streams separately from completed generations in downstream cost ledgers."
            ),
        ]
        sections.append("\n".join(paras))
    return "\n\n".join(sections)


def main() -> None:
    api_key = or_common.load_api_key()
    free_catalog = or_common.fetch_free_models()
    print(f"Verified strict $0 :free models: {len(free_catalog)}")

    key_before = or_common.get_key_status(api_key)
    credits_before = or_common.get_credits(api_key)
    activity_before = or_common.get_activity(api_key)

    before_used = (key_before[1].get("data") or {}).get("free_model_daily_requests", {}).get("used")
    before_rem = (key_before[1].get("data") or {}).get("free_model_daily_requests", {}).get("remaining")
    print(f"Before run: free_model_daily_requests used={before_used}, remaining={before_rem}")
    print(f"Before run: /activity HTTP {activity_before[0]} -> {activity_before[1]}")

    simple_msg = [{"role": "user", "content": "Reply in one short sentence: what is the capital of France?"}]
    reasoning_msg = [
        {
            "role": "user",
            "content": "How many times does the letter 'r' appear in the word 'strawberry'? Think briefly, then state the final integer.",
        }
    ]
    cjk_code_msg = [
        {
            "role": "user",
            "content": (
                "请用中文简短解释下面这段 Python 代码的时间复杂度，并给出一个优化建议（不超过三句话）：\n"
                "```python\n"
                "def find_dups(items):\n"
                "    out = []\n"
                "    for i in range(len(items)):\n"
                "        for j in range(i + 1, len(items)):\n"
                "            if items[i] == items[j] and items[i] not in out:\n"
                "                out.append(items[i])\n"
                "    return out\n"
                "```"
            ),
        }
    ]
    long_sys = build_long_system_prompt()

    probes = [
        {
            "id": "nemotron_nonstream_default",
            "desc": "Non-streaming without usage:{include:true} (verify auto usage & cost fields)",
            "payload": {
                "model": "nvidia/nemotron-3.5-lightning:free",
                "messages": simple_msg,
                "temperature": 0,
                "max_tokens": 120,
                "reasoning": {"enabled": False},
            },
        },
        {
            "id": "nemotron_nonstream_usage_include",
            "desc": "Non-streaming WITH deprecated usage:{include:true} (diff vs default)",
            "payload": {
                "model": "nvidia/nemotron-3.5-lightning:free",
                "messages": simple_msg,
                "temperature": 0,
                "max_tokens": 120,
                "reasoning": {"enabled": False},
                "usage": {"include": True},
            },
        },
        {
            "id": "nemotron_stream_default",
            "desc": "Streaming WITHOUT stream_options.include_usage (check auto usage chunk)",
            "payload": {
                "model": "nvidia/nemotron-3.5-lightning:free",
                "messages": simple_msg,
                "temperature": 0,
                "max_tokens": 120,
                "reasoning": {"enabled": False},
                "stream": True,
            },
        },
        {
            "id": "nemotron_stream_include_usage",
            "desc": "Streaming WITH stream_options:{include_usage:true} and usage:{include:true}",
            "payload": {
                "model": "nvidia/nemotron-3.5-lightning:free",
                "messages": simple_msg,
                "temperature": 0,
                "max_tokens": 120,
                "reasoning": {"enabled": False},
                "stream": True,
                "stream_options": {"include_usage": True},
                "usage": {"include": True},
            },
        },
        {
            "id": "nemotron_reasoning_nonstream",
            "desc": "Reasoning model (Nvidia Nemotron 3.5 Lightning) non-streaming",
            "payload": {
                "model": "nvidia/nemotron-3.5-lightning:free",
                "messages": reasoning_msg,
                "temperature": 0,
                "max_tokens": 600,
                "reasoning": {"effort": "medium"},
            },
        },
        {
            "id": "nemotron_reasoning_stream",
            "desc": "Reasoning model (Nvidia Nemotron 3.5 Lightning) streaming with include_usage",
            "payload": {
                "model": "nvidia/nemotron-3.5-lightning:free",
                "messages": reasoning_msg,
                "temperature": 0,
                "max_tokens": 600,
                "reasoning": {"effort": "medium"},
                "stream": True,
                "stream_options": {"include_usage": True},
            },
        },
        {
            "id": "ernie_reasoning_nonstream",
            "desc": "Reasoning model (Baidu ERNIE 5.5 Flash Preview) non-streaming",
            "payload": {
                "model": "baidu/ernie-5.5-flash-preview:free",
                "messages": reasoning_msg,
                "temperature": 0,
                "max_tokens": 600,
                "reasoning": {"effort": "medium"},
            },
        },
        {
            "id": "ernie_reasoning_stream_no_opt",
            "desc": "Reasoning model (Baidu ERNIE 5.5 Flash Preview) streaming WITHOUT stream_options",
            "payload": {
                "model": "baidu/ernie-5.5-flash-preview:free",
                "messages": reasoning_msg,
                "temperature": 0,
                "max_tokens": 600,
                "reasoning": {"effort": "medium"},
                "stream": True,
            },
        },
        {
            "id": "liquid_cjk_nonstream",
            "desc": "Mixed CJK + Python code prompt on Liquid LFM-3 (native vs normalized tokenizer probe)",
            "payload": {
                "model": "liquid/lfm-3-1.7b:free",
                "messages": cjk_code_msg,
                "temperature": 0,
                "max_tokens": 400,
                "reasoning": {"enabled": False},
            },
        },
        {
            "id": "ernie_cache_prime",
            "desc": "Prompt caching probe step 1 (prime ~2.6k-token static system prompt on Baidu ERNIE)",
            "payload": {
                "model": "baidu/ernie-5.5-flash-preview:free",
                "messages": [
                    {"role": "system", "content": long_sys},
                    {"role": "user", "content": "From Section 3 above, what is the starting exponential backoff in milliseconds? Reply in one sentence."},
                ],
                "temperature": 0,
                "max_tokens": 120,
                "reasoning": {"enabled": False},
            },
        },
        {
            "id": "ernie_cache_hit",
            "desc": "Prompt caching probe step 2 (repeat identical ~2.6k-token system prompt immediately on Baidu ERNIE)",
            "payload": {
                "model": "baidu/ernie-5.5-flash-preview:free",
                "messages": [
                    {"role": "system", "content": long_sys},
                    {"role": "user", "content": "From Section 5 above, what is the maximum batch size in spans? Reply in one sentence."},
                ],
                "temperature": 0,
                "max_tokens": 120,
                "reasoning": {"enabled": False},
            },
        },
        {
            "id": "ernie_stream_abort",
            "desc": "Early stream abort after 5 content chunks on Baidu ERNIE (check server-side generation record)",
            "abort_after_content_chunks": 5,
            "payload": {
                "model": "baidu/ernie-5.5-flash-preview:free",
                "messages": [
                    {
                        "role": "user",
                        "content": "Write a numbered list of 40 distinct European cities with one-sentence historical facts for each.",
                    }
                ],
                "temperature": 0,
                "max_tokens": 800,
                "reasoning": {"enabled": False},
                "stream": True,
                "stream_options": {"include_usage": True},
            },
        },
    ]

    results = []
    for idx, probe in enumerate(probes, start=1):
        pid = probe["id"]
        payload = probe["payload"]
        abort_n = probe.get("abort_after_content_chunks")
        print(f"\n[{idx}/{len(probes)}] Running {pid} ({payload['model']}, stream={payload.get('stream', False)})...")
        res = or_common.chat_completion_raw(
            payload=payload,
            api_key=api_key,
            free_catalog=free_catalog,
            abort_after_content_chunks=abort_n,
        )
        gen_id = res.get("id")
        print(f"  HTTP {res.get('http_status')} | id={gen_id} | provider={res.get('provider')} | elapsed={res.get('elapsed_s')}s")
        if res.get("error"):
            print(f"  ERROR: {json.dumps(res['error'])[:300]}")
            gen_record = None
        else:
            print(f"  resp.usage: {json.dumps(res.get('usage'))}")
            if res.get("stream_stats"):
                print(f"  stream_stats: {json.dumps(res['stream_stats'])}")
            if gen_id:
                gen_record = or_common.poll_generation(gen_id, api_key=api_key, initial_wait=2.5, timeout=25.0)
                gd = gen_record.get("data") or {}
                print(
                    f"  /generation ({gen_record.get('status')}, {gen_record.get('attempts')} tries, {gen_record.get('elapsed_s')}s): "
                    f"norm=({gd.get('tokens_prompt')},{gd.get('tokens_completion')}) "
                    f"native=({gd.get('native_tokens_prompt')},{gd.get('native_tokens_completion')}) "
                    f"cached={gd.get('native_tokens_cached')} reas={gd.get('native_tokens_reasoning')} "
                    f"cost={gd.get('total_cost')} cancelled={gd.get('cancelled')} streamed={gd.get('streamed')}"
                )
            else:
                gen_record = None

        saved_req = dict(payload)
        if pid in ("ernie_cache_prime", "ernie_cache_hit"):
            saved_req = {
                **payload,
                "messages": [
                    {"role": "system", "content_len": len(long_sys), "content_preview": long_sys[:120] + "..."},
                    payload["messages"][1],
                ],
            }

        results.append({
            "id": pid,
            "desc": probe["desc"],
            "abort_after_content_chunks": abort_n,
            "request": saved_req,
            "response": res,
            "generation": gen_record,
        })

        if idx < len(probes):
            pause = 1.0 if pid == "ernie_cache_prime" else 3.5
            time.sleep(pause)

    key_after = or_common.get_key_status(api_key)
    credits_after = or_common.get_credits(api_key)

    after_used = (key_after[1].get("data") or {}).get("free_model_daily_requests", {}).get("used")
    after_rem = (key_after[1].get("data") or {}).get("free_model_daily_requests", {}).get("remaining")
    print(f"\nAfter run: free_model_daily_requests used={after_used}, remaining={after_rem}")
    print(f"Credits after: {credits_after}")

    out = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "free_models_count": len(free_catalog),
        "free_models_catalog": list(free_catalog.values()),
        "key_before": key_before[1],
        "key_after": key_after[1],
        "credits_before": credits_before[1],
        "credits_after": credits_after[1],
        "activity_check": {"http_status": activity_before[0], "body": activity_before[1]},
        "probes": results,
    }
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"Saved {OUT_PATH}")


if __name__ == "__main__":
    main()
