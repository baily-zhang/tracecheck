"""Analyze raw_results.json from Logfire and Traceloop SDK instrumentation runs."""

from __future__ import annotations

import json
import sys
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent
REPO_ROOT = OUT_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import mock_anthropic
import mock_gemini
import mock_openai

# Official prices per token used in tracecheck:
# Claude Sonnet 4.5 (used in check.py / strict_cost.py):
#   input $3/M, cache_write_5m $3.75/M, cache_write_1h $6/M, cache_read $0.30/M, output $15/M
# Note: PROTOCOL.md also mentions Sonnet 5.5 (2/10) and Opus 5.5 (4/20), while run_case.py calls
# model="claude-sonnet-4-5" (as in strict_cost.py). Let's compute using Claude Sonnet 4.5 list prices
# (matching strict_cost.py / README) AND report exact ratios (ratios for cache_write 1.25x/2x,
# cache_read 0.1x, output 5x are IDENTICAL between Sonnet 4.5 3/15 and Sonnet 5.5 2/10!).
ANTHROPIC_PRICE = {
    "input": 3e-6,
    "cache_write_5m": 3.75e-6,
    "cache_write_1h": 6.0e-6,
    "cache_read": 0.30e-6,
    "output": 15e-6,
}
OPENAI_PRICE = {"input": 1.25e-6, "cache_read": 0.125e-6, "output": 10e-6}  # gpt-5
GEMINI_PRICE = {"input": 1.25e-6, "cache_read": 0.125e-6, "output": 10e-6}  # gemini-2.5-pro


def strict_otel_cost(provider: str, attrs: dict) -> tuple[float, dict]:
    """Strict OTel GenAI semconv cost calculator (only reads standard gen_ai.usage.* keys)."""
    inp = attrs.get("gen_ai.usage.input_tokens", 0) or 0
    out = attrs.get("gen_ai.usage.output_tokens", 0) or 0
    read = attrs.get("gen_ai.usage.cache_read.input_tokens", 0) or 0
    write = attrs.get("gen_ai.usage.cache_write.input_tokens", 0) or 0
    uncached = inp - read - write
    if provider == "anthropic":
        p = ANTHROPIC_PRICE
        cost = uncached * p["input"] + read * p["cache_read"] + write * p["cache_write_5m"] + out * p["output"]
    elif provider == "openai":
        p = OPENAI_PRICE
        cost = uncached * p["input"] + read * p["cache_read"] + out * p["output"]
    else:
        p = GEMINI_PRICE
        cost = uncached * p["input"] + read * p["cache_read"] + out * p["output"]
    return cost, {"inp": inp, "uncached": uncached, "read": read, "write": write, "out": out}


def truth_cost(provider: str, scenario: str, no_usage: bool = False) -> float:
    if no_usage:
        return 0.0
    if provider == "anthropic":
        u = mock_anthropic.SCENARIOS[scenario]
        p = ANTHROPIC_PRICE
        cc = u.get("cache_creation")
        if cc:
            w_cost = cc["ephemeral_5m_input_tokens"] * p["cache_write_5m"] + cc["ephemeral_1h_input_tokens"] * p["cache_write_1h"]
        else:
            w_cost = u["cache_creation_input_tokens"] * p["cache_write_5m"]
        return u["input_tokens"] * p["input"] + w_cost + u["cache_read_input_tokens"] * p["cache_read"] + u["output_tokens"] * p["output"]
    if provider == "openai":
        u = mock_openai.SCENARIOS[scenario]
        p = OPENAI_PRICE
        return (u["prompt"] - u["cached"]) * p["input"] + u["cached"] * p["cache_read"] + u["completion"] * p["output"]
    u = mock_gemini.SCENARIOS[scenario]
    p = GEMINI_PRICE
    return (u["prompt"] - u["cached"]) * p["input"] + u["cached"] * p["cache_read"] + (u["candidates"] + u["thoughts"]) * p["output"]


def expected_otel(provider: str, scenario: str, no_usage: bool = False) -> dict:
    if no_usage:
        return {}
    if provider == "anthropic":
        u = mock_anthropic.SCENARIOS[scenario]
        tot_in = u["input_tokens"] + u["cache_creation_input_tokens"] + u["cache_read_input_tokens"]
        want = {
            "gen_ai.usage.input_tokens": tot_in,
            "gen_ai.usage.output_tokens": u["output_tokens"],
            "gen_ai.usage.cache_read.input_tokens": u["cache_read_input_tokens"],
            "gen_ai.usage.cache_write.input_tokens": u["cache_creation_input_tokens"],
        }
        thinking = u.get("output_tokens_details", {}).get("thinking_tokens")
        if thinking is not None:
            want["gen_ai.usage.reasoning.output_tokens"] = thinking
        return want
    if provider == "openai":
        u = mock_openai.SCENARIOS[scenario]
        want = {
            "gen_ai.usage.input_tokens": u["prompt"],
            "gen_ai.usage.output_tokens": u["completion"],
            "gen_ai.usage.cache_read.input_tokens": u["cached"],
        }
        if u["reasoning"]:
            want["gen_ai.usage.reasoning.output_tokens"] = u["reasoning"]
        return want
    u = mock_gemini.SCENARIOS[scenario]
    want = {
        "gen_ai.usage.input_tokens": u["prompt"],
        "gen_ai.usage.output_tokens": u["candidates"] + u["thoughts"],
        "gen_ai.usage.cache_read.input_tokens": u["cached"],
    }
    if u["thoughts"]:
        want["gen_ai.usage.reasoning.output_tokens"] = u["thoughts"]
    return want


def main() -> None:
    runs = json.loads((OUT_DIR / "raw_results.json").read_text())
    for run in runs:
        print("=" * 90)
        print(f"STACK: {run['stack']}  |  PROVIDER: {run['provider']}  |  ENV: {run.get('env')}")
        print(f"VERSIONS: {run.get('versions')}")
        if run.get("init_error"):
            print(f"INIT_ERROR: {run['init_error']}")
        if run.get("fatal_error"):
            print(f"FATAL_ERROR: {run['fatal_error']}")
            continue
        if run.get("stderr"):
            errs = [line for line in run["stderr"].splitlines() if line.strip()]
            if errs:
                print(f"STDERR ({len(errs)} lines, first 5):")
                for line in errs[:5]:
                    print("  ", line)

        provider = run["provider"]
        for r in run["results"]:
            case = r["case"]
            scenario = r["scenario"]
            spans = r["spans"]
            print(f"\n--- {case} (scenario={scenario}) | error={r['error']} | total_spans={len(spans)} ---")
            traces = {}
            for s in spans:
                traces.setdefault(s["trace"], []).append(s)
            print(f"  traces={len(traces)}")
            for s in spans:
                tok_a = s["token_attributes"]
                non_tok_gen_ai = {
                    k: v
                    for k, v in s["attributes"].items()
                    if (k.startswith(("gen_ai.", "llm.", "anthropic.", "traceloop.", "logfire.msg", "request_data", "response_data"))
                        and k not in tok_a
                        and not k.endswith(("messages", "instructions")))
                }
                print(
                    f"  span name={s['name']!r} scope={s['scope']!r} parent={s['parent']} "
                    f"trace={s['trace'][:8]} status={s['status']} attr_bytes={s['attr_bytes']}"
                )
                if tok_a:
                    print(f"    token_attrs: {json.dumps(tok_a, ensure_ascii=False)}")
                if non_tok_gen_ai:
                    # Keep brief
                    brief = {k: (v[:80] + "..." if isinstance(v, str) and len(v) > 80 else v) for k, v in non_tok_gen_ai.items()}
                    print(f"    other_attrs: {json.dumps(brief, ensure_ascii=False)}")
                if s.get("events"):
                    print(f"    events ({len(s['events'])}): {[e['name'] for e in s['events']]}")

            # Evaluate against truth for standard providers
            if provider in ("anthropic", "openai", "gemini"):
                no_usage = case.startswith("chat_stream_no_usage")
                want = expected_otel(provider, scenario, no_usage=no_usage)
                t_cost = truth_cost(provider, scenario, no_usage=no_usage)
                usage_spans = [
                    s
                    for s in spans
                    if any(
                        k.startswith(("gen_ai.usage", "llm.token_count", "llm.usage"))
                        or k in ("response_data",)
                        for k in s["attributes"]
                    )
                ]
                tot_strict_cost = 0.0
                for s in usage_spans:
                    c, seen = strict_otel_cost(provider, s["attributes"])
                    tot_strict_cost += c
                    diffs = []
                    for k, wv in want.items():
                        gv = s["attributes"].get(k)
                        if gv is None:
                            if wv != 0:
                                diffs.append(f"{k}: MISSING (want {wv})")
                        elif gv != wv:
                            diffs.append(f"{k}: {gv} (want {wv})")
                    if diffs:
                        print(f"    [DIFF on {s['scope']}/{s['name']}]: " + "; ".join(diffs))
                    else:
                        print(f"    [MATCH on {s['scope']}/{s['name']}]: all expected OTel GenAI fields match")
                if t_cost > 0:
                    ratio = tot_strict_cost / t_cost
                    print(f"  => usage_spans={len(usage_spans)}, strict_otel_cost_sum=${tot_strict_cost:.6f} vs truth=${t_cost:.6f} ({ratio:.3f}x)")


if __name__ == "__main__":
    main()
