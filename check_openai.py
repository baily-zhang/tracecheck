"""OpenAI provider: does each instrumentation report OpenAI usage correctly?

OpenAI's prompt_tokens already INCLUDES cached tokens, so a correct span has
input = prompt_tokens (no adding the cache back, unlike Anthropic).

Usage: python3 check_openai.py [--raw]
"""

import json
import sys
import threading

import mock_openai
from check import run, verdict

STACKS = {
    "none": ([], ["openai"], "openai"),  # does the OpenAI SDK trace by itself?
    "openllmetry": (["openllmetry.openai"], ["openai", "opentelemetry-instrumentation-openai"], "openai"),
    "openinference": (["openinference.openai"], ["openai", "openinference-instrumentation-openai"], "openai"),
    "openlit": (["openlit"], ["openai", "openlit"], "openai"),
    # openai >= 3.0 depends on httpx2, but openai-v2 still imports httpx (finding #12),
    # so httpx is installed explicitly; util-genai >= 1.0 removed a module it imports,
    # so util-genai is pinned to 0.4b0 (released the same day as openai-v2 2.4b0).
    "otel-contrib": (["otel.openai_v2"], ["openai", "opentelemetry-instrumentation-openai-v2", "httpx",
                                     "opentelemetry-util-genai==0.4b0"], "openai"),
}


def expected(convention: str, u: dict | None) -> dict:
    if u is None:  # the API returned no usage: nothing to report
        return {}
    if convention == "otel_genai":
        want = {"gen_ai.usage.input_tokens": u["prompt"], "gen_ai.usage.output_tokens": u["completion"],
                "gen_ai.usage.cache_read.input_tokens": u["cached"]}
        if u["reasoning"]:
            want["gen_ai.usage.reasoning.output_tokens"] = u["reasoning"]
        return want
    want = {"llm.token_count.prompt": u["prompt"], "llm.token_count.completion": u["completion"],
            "llm.token_count.total": u["prompt"] + u["completion"],
            "llm.token_count.prompt_details.cache_read": u["cached"]}
    if u["reasoning"]:
        want["llm.token_count.completion_details.reasoning"] = u["reasoning"]
    return want


def main() -> None:
    server = mock_openai.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    summary: dict[str, dict[str, str]] = {}
    for name, stack in STACKS.items():
        results = run(name, base_url, stack=stack)
        print(f"\n## {name}\n")
        for r in results:
            no_usage = r["case"].startswith("chat_stream_no_usage")
            u = None if no_usage else mock_openai.SCENARIOS[r["scenario"]]
            print(f"### {r['case']}  truth: {u if u else 'API sends no usage'}")
            problems = [f"crashed: {r['error']}"] if r["error"] else []
            usage_spans = [s for s in r["spans"] if any(k.startswith(("gen_ai.usage", "llm.token_count"))
                                                         for k in s["attributes"])]
            if "--raw" in sys.argv:
                for s in r["spans"]:
                    print(f"raw [{s['scope']}] {s['name']}: {json.dumps(s['attributes'])}")
            if no_usage:
                for s in usage_spans:
                    problems.append(f"reports usage the API never sent: {json.dumps(s['attributes'])[:120]}")
            elif name != "none":
                if not usage_spans:
                    problems.append("no span with token usage")
                elif len(usage_spans) > 1:
                    problems.append(f"{len(usage_spans)} usage spans")
            for s in usage_spans:
                conv = "openinference" if any(k.startswith("llm.token_count") for k in s["attributes"]) else "otel_genai"
                print(f"span `{s['name']}` [{s['scope']}] ({conv})")
                for key, want in expected(conv, u).items():
                    v = verdict(want, s["attributes"].get(key))
                    print(f"  {key}: {v}")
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
