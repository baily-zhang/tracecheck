"""Gemini provider: does each instrumentation report Gemini usage correctly?

Correct span (OTel GenAI or OpenInference): input = promptTokenCount (already
includes cache), cache_read = cachedContentTokenCount, output = candidates +
thoughts (thinking is part of the response), reasoning = thoughts.

Usage: python3 check_gemini.py [--raw]
"""

import json
import sys
import threading

import mock_gemini
from check import run, verdict

GENAI = ["google-genai"]
STACKS = {
    "none": ([], GENAI, "gemini"),
    "openllmetry": (["openllmetry.gemini"], GENAI + ["opentelemetry-instrumentation-google-generativeai"], "gemini"),
    "openinference": (["openinference.gemini"], GENAI + ["openinference-instrumentation-google-genai"], "gemini"),
    # The OTel contrib instrumentation declares google-genai < 3: on the latest SDK it
    # instruments nothing, so it is also run against google-genai 2.34.0 (the last 2.x).
    "otel-contrib": (["otel.gemini"], GENAI + ["opentelemetry-instrumentation-google-genai"], "gemini"),
    "otel-contrib@genai2": (["otel.gemini"], ["google-genai==2.34.0", "opentelemetry-instrumentation-google-genai"],
                            "gemini"),
}


def expected(convention: str, u: dict) -> dict:
    out = u["candidates"] + u["thoughts"]
    if convention == "otel_genai":
        want = {"gen_ai.usage.input_tokens": u["prompt"], "gen_ai.usage.output_tokens": out,
                "gen_ai.usage.cache_read.input_tokens": u["cached"]}
        if u["thoughts"]:
            want["gen_ai.usage.reasoning.output_tokens"] = u["thoughts"]
        return want
    want = {"llm.token_count.prompt": u["prompt"], "llm.token_count.completion": out,
            "llm.token_count.total": u["prompt"] + out,
            "llm.token_count.prompt_details.cache_read": u["cached"]}
    if u["thoughts"]:
        want["llm.token_count.completion_details.reasoning"] = u["thoughts"]
    return want


def main() -> None:
    server = mock_gemini.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    summary: dict[str, dict[str, str]] = {}
    for name, stack in STACKS.items():
        err: list[str] = []
        results = run(name, base_url, stack=stack, stderr=err)
        print(f"\n## {name}\n")
        warn = [l for l in err[0].splitlines() if "falls outside" in l or "nothing can be instrumented" in l]
        if warn:
            print(f"instrumentor warning: {warn[0][:200]}")
        for r in results:
            u = mock_gemini.SCENARIOS[r["scenario"]]
            print(f"### {r['case']}  truth: {u}")
            problems = [f"crashed: {r['error']}"] if r["error"] else []
            usage_spans = [s for s in r["spans"] if any(k.startswith(("gen_ai.usage", "llm.token_count"))
                                                         for k in s["attributes"])]
            if "--raw" in sys.argv:
                for s in r["spans"]:
                    print(f"raw [{s['scope']}] {s['name']}: {json.dumps(s['attributes'])}")
            if name != "none":
                if not usage_spans:
                    problems.append("no span with token usage" + (f" ({len(r['spans'])} spans)" if r["spans"] else
                                                                   " (no spans at all)"))
                elif len(usage_spans) > 1:
                    problems.append(f"{len(usage_spans)} usage spans")
            for s in usage_spans:
                conv = "openinference" if any(k.startswith("llm.token_count") for k in s["attributes"]) else "otel_genai"
                for key, want in expected(conv, u).items():
                    v = verdict(want, s["attributes"].get(key))
                    if v.startswith("❌"):
                        short = key.removeprefix("gen_ai.usage.").removeprefix("llm.token_count.")
                        problems.append(f"{short}: {v[2:]}")
            for p in problems:
                print(f"- ❌ {p}")
            summary.setdefault(r["case"], {})[name] = "✅" if not problems else "❌ " + "; ".join(problems)
    print("\n## Summary\n")
    print("| case | " + " | ".join(STACKS) + " |\n|---|" + "---|" * len(STACKS))
    for case, cells in summary.items():
        print(f"| {case} | " + " | ".join(cells.get(n, "?") for n in STACKS) + " |")


if __name__ == "__main__":
    main()
