"""Phase 3: Targeted follow-up probes (4 requests total, keeping overall total <= 24 < 30).

1. liquid_cjk_nonstream_retry: Mixed CJK + Python code on liquid/lfm-3-1.7b:free
   without reasoning.enabled=False (since Liquid enforces mandatory reasoning).
2-3. nemotron_cache_prime + nemotron_cache_hit: ~2.6k-token static system prompt
   repeated back-to-back on nvidia/nemotron-3.5-lightning:free (check both implicit
   caching on Nvidia backend and long-prompt normalized vs native divergence).
4. ernie_responses_api: POST /api/v1/responses on baidu/ernie-5.5-flash-preview:free
   (check Responses API usage fields + GET /api/v1/generation?id=<id> reconciliation).

Output: industry/openrouter/raw_followup.json
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import or_common
from run_probes import build_long_system_prompt

OUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "raw_followup.json")


def main() -> None:
    api_key = or_common.load_api_key()
    free_catalog = or_common.fetch_free_models()
    _, key_before = or_common.get_key_status(api_key)
    print("Before Phase 3:", key_before.get("data", {}).get("free_model_daily_requests"))

    long_sys = build_long_system_prompt()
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

    results = []

    chat_probes = [
        {
            "id": "liquid_cjk_reasoning_nonstream",
            "desc": "Mixed CJK + Python code prompt on Liquid LFM-3 (mandatory reasoning enabled)",
            "payload": {
                "model": "liquid/lfm-3-1.7b:free",
                "messages": cjk_code_msg,
                "temperature": 0,
                "max_tokens": 500,
            },
        },
        {
            "id": "nemotron_cache_prime",
            "desc": "Prompt caching probe step 1 on Nvidia Nemotron (~2.6k-token static system prompt)",
            "payload": {
                "model": "nvidia/nemotron-3.5-lightning:free",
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
            "id": "nemotron_cache_hit",
            "desc": "Prompt caching probe step 2 on Nvidia Nemotron (identical static system prompt)",
            "payload": {
                "model": "nvidia/nemotron-3.5-lightning:free",
                "messages": [
                    {"role": "system", "content": long_sys},
                    {"role": "user", "content": "From Section 5 above, what is the maximum batch size in spans? Reply in one sentence."},
                ],
                "temperature": 0,
                "max_tokens": 120,
                "reasoning": {"enabled": False},
            },
        },
    ]

    for idx, p in enumerate(chat_probes, start=1):
        pid = p["id"]
        print(f"\n[{idx}/4] Running {pid}...")
        res = or_common.chat_completion_raw(p["payload"], api_key=api_key, free_catalog=free_catalog)
        gen_id = res.get("id")
        gen = None
        if res.get("http_status") == 200 and gen_id:
            gen = or_common.poll_generation(gen_id, api_key=api_key, initial_wait=2.5, timeout=25.0)
            gd = gen.get("data") or {}
            print(
                f"  HTTP 200 | resp.usage={res.get('usage')}\n"
                f"  /gen ({gen.get('status')}, {gen.get('attempts')} tries): "
                f"norm=({gd.get('tokens_prompt')},{gd.get('tokens_completion')}) "
                f"native=({gd.get('native_tokens_prompt')},{gd.get('native_tokens_completion')}) "
                f"cached={gd.get('native_tokens_cached')} reas={gd.get('native_tokens_reasoning')} "
                f"cost={gd.get('total_cost')} streamed={gd.get('streamed')}"
            )
        else:
            print(f"  HTTP {res.get('http_status')} | err={res.get('error')}")

        saved_req = dict(p["payload"])
        if "cache" in pid:
            saved_req["messages"] = [
                {"role": "system", "content_len": len(long_sys), "content_preview": long_sys[:120] + "..."},
                p["payload"]["messages"][1],
            ]
        results.append({
            "id": pid,
            "api": "chat.completions",
            "desc": p["desc"],
            "request": saved_req,
            "response": res,
            "generation": gen,
        })
        time.sleep(1.0 if pid == "nemotron_cache_prime" else 3.5)

    # Probe 4: Responses API
    print("\n[4/4] Running ernie_responses_api (POST /api/v1/responses)...")
    resp_payload = {
        "model": "baidu/ernie-5.5-flash-preview:free",
        "input": "How many times does the letter 'r' appear in the word 'strawberry'? Think briefly, then state the final integer.",
        "max_output_tokens": 500,
        "temperature": 0,
    }
    rres = or_common.responses_raw(resp_payload, api_key=api_key, free_catalog=free_catalog)
    rgen_id = rres.get("id")
    rgen = None
    if rres.get("http_status") == 200 and rgen_id:
        rgen = or_common.poll_generation(rgen_id, api_key=api_key, initial_wait=2.5, timeout=25.0)
        gd = rgen.get("data") or {}
        print(
            f"  HTTP 200 | id={rgen_id} | resp.usage={rres.get('usage')}\n"
            f"  /gen ({rgen.get('status')}, {rgen.get('attempts')} tries): "
            f"api_type={gd.get('api_type')} norm=({gd.get('tokens_prompt')},{gd.get('tokens_completion')}) "
            f"native=({gd.get('native_tokens_prompt')},{gd.get('native_tokens_completion')}) "
            f"cached={gd.get('native_tokens_cached')} reas={gd.get('native_tokens_reasoning')} "
            f"cost={gd.get('total_cost')} streamed={gd.get('streamed')}"
        )
    else:
        print(f"  HTTP {rres.get('http_status')} | err={rres.get('error')}")

    results.append({
        "id": "ernie_responses_api",
        "api": "responses",
        "desc": "OpenRouter Responses API (/api/v1/responses) on Baidu ERNIE 5.5 Flash Preview",
        "request": resp_payload,
        "response": rres,
        "generation": rgen,
    })

    _, key_after = or_common.get_key_status(api_key)
    _, credits_after = or_common.get_credits(api_key)
    print("\nAfter Phase 3:", key_after.get("data", {}).get("free_model_daily_requests"))
    print("Credits after:", credits_after)

    out = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "key_before": key_before,
        "key_after": key_after,
        "credits_after": credits_after,
        "probes": results,
    }
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"Saved {OUT_PATH}")


if __name__ == "__main__":
    main()
