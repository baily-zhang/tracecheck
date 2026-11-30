"""A minimal cost calculator that reads ONLY OTel GenAI semantic-convention fields.

Models a consumer that trusts the spec (e.g. a cost tool reading GenAI spans):
- gen_ai.usage.input_tokens               total input, INCLUDING cached tokens (spec: SHOULD include)
- gen_ai.usage.cache_read.input_tokens    sub-count of input
- gen_ai.usage.cache_write.input_tokens   sub-count of input
- gen_ai.usage.output_tokens
Anything else (cache_creation.*, llm.token_count.*, anthropic.*) is ignored.

Feeds it the spans each instrumentation produces for the Anthropic cache
scenarios and compares with the true cost (Claude Sonnet 4.5 list prices).
No clamping: a naive parser that trusts the spec computes exactly this.

Usage: python3 strict_cost.py
"""

import os
import threading

import mock_anthropic
from check import STACKS, run

PRICE = {"input": 3e-6, "cache_write": 3.75e-6, "cache_read": 0.30e-6, "output": 15e-6}  # 5-minute cache
CASES = ["create/cache_write", "create/cache_read", "create_stream/cumulative"]


def strict_cost(a: dict) -> tuple[float, dict]:
    inp = a.get("gen_ai.usage.input_tokens", 0)
    read = a.get("gen_ai.usage.cache_read.input_tokens", 0)
    write = a.get("gen_ai.usage.cache_write.input_tokens", 0)
    out = a.get("gen_ai.usage.output_tokens", 0)
    uncached = inp - read - write
    cost = (uncached * PRICE["input"] + read * PRICE["cache_read"] + write * PRICE["cache_write"]
            + out * PRICE["output"])
    return cost, {"uncached_input": uncached, "read": read, "write": write, "out": out}


def truth(scenario: str) -> float:
    u = mock_anthropic.SCENARIOS[scenario]
    return (u["input_tokens"] * PRICE["input"] + u["cache_creation_input_tokens"] * PRICE["cache_write"]
            + u["cache_read_input_tokens"] * PRICE["cache_read"] + u["output_tokens"] * PRICE["output"])


def main() -> None:
    server = mock_anthropic.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    os.environ["TRACECHECK_ONLY"] = ",".join(CASES)
    print("| instrumentation (span scope) | case | truth | strict parser | what it read |\n|---|---|---|---|---|")
    for name in ["openllmetry", "openinference", "openlit"]:
        for r in run(name, base_url):
            if r["case"] not in CASES:
                continue
            want = truth(r["scenario"])
            for s in r["spans"]:
                if not s["attributes"]:
                    continue
                got, seen = strict_cost(s["attributes"])
                mark = "✅" if abs(got - want) < 1e-12 else f"❌ {got / want:.3f}×"
                print(f"| {name} (`{s['scope']}`) | {r['case']} | ${want:.6f} | ${got:.6f} {mark} | {seen} |")


if __name__ == "__main__":
    main()
