"""Probe liveness and tokenizer/usage behavior across diverse ':free' models.

Makes at most 5 requests (1 per provider/model), records full response.usage
and GET /api/v1/generation?id=<id> so every call contributes real measurements.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import or_common

OUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "raw_liveness.json")

CANDIDATES = [
    "nvidia/nemotron-3.5-lightning:free",
    "liquid/lfm-3-1.7b:free",
    "baidu/ernie-5.5-flash-preview:free",
    "recursive/flint-v1.0:free",
    "google/gemma-4-31b-it:free",
]


def main() -> None:
    api_key = or_common.load_api_key()
    free_catalog = or_common.fetch_free_models()
    results = []

    for idx, mid in enumerate(CANDIDATES, start=1):
        print(f"[{idx}/{len(CANDIDATES)}] Probing {mid}...")
        payload = {
            "model": mid,
            "messages": [{"role": "user", "content": "Reply with one word: Paris."}],
            "temperature": 0,
            "max_tokens": 64,
        }
        res = or_common.chat_completion_raw(payload, api_key=api_key, free_catalog=free_catalog)
        gen_id = res.get("id")
        gen = None
        if res.get("http_status") == 200 and gen_id:
            gen = or_common.poll_generation(gen_id, api_key=api_key, initial_wait=2.0, timeout=20.0)
            gd = gen.get("data") or {}
            print(
                f"  OK HTTP 200 | provider={res.get('provider')} | resp.usage={res.get('usage')}\n"
                f"  /gen: norm=({gd.get('tokens_prompt')},{gd.get('tokens_completion')}) "
                f"native=({gd.get('native_tokens_prompt')},{gd.get('native_tokens_completion')}) "
                f"cached={gd.get('native_tokens_cached')} reas={gd.get('native_tokens_reasoning')} "
                f"cost={gd.get('total_cost')}"
            )
        else:
            print(f"  HTTP {res.get('http_status')} | err={str(res.get('error'))[:220]}")
        results.append({"model": mid, "response": res, "generation": gen})
        if idx < len(CANDIDATES):
            time.sleep(2.5)

    _, key_after = or_common.get_key_status(api_key)
    print("Key after liveness:", key_after.get("data", {}).get("free_model_daily_requests"))
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(
            {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "results": results,
                "key_after": key_after,
            },
            f,
            indent=2,
            ensure_ascii=False,
        )


if __name__ == "__main__":
    main()
