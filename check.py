"""tracecheck: does each LLM instrumentation report token usage correctly?

Starts the mock Anthropic server, runs the cache case under each
instrumentation (each in its own uv environment), and compares captured span
attributes against the ground truth, using the convention that
instrumentation claims to follow.

Usage: python check.py [--raw] [--driver sdk|langchain|langgraph|all]
"""

import json
import os
import subprocess
import sys
import threading

import mock_anthropic

# stack -> (instrumentors installed together, pip packages, driver)
STACKS = {
    "openllmetry": (["openllmetry.anthropic"], ["opentelemetry-instrumentation-anthropic"], "sdk"),
    "openinference": (["openinference.anthropic"], ["openinference-instrumentation-anthropic"], "sdk"),
    "openlit": (["openlit"], ["openlit"], "sdk"),
    # LangChain: framework instrumentor alone, and framework + provider instrumentor
    # together (what auto-instrumentation / Traceloop.init() typically installs).
    "openllmetry-lc": (["openllmetry.langchain"], ["opentelemetry-instrumentation-langchain"], "langchain"),
    "openllmetry-lc+anthropic": (["openllmetry.langchain", "openllmetry.anthropic"],
                                 ["opentelemetry-instrumentation-langchain",
                                  "opentelemetry-instrumentation-anthropic"], "langchain"),
    "openinference-lc": (["openinference.langchain"], ["openinference-instrumentation-langchain"], "langchain"),
    "openinference-lc+anthropic": (["openinference.langchain", "openinference.anthropic"],
                                   ["openinference-instrumentation-langchain",
                                    "openinference-instrumentation-anthropic"], "langchain"),
    # LangGraph is traced by the same LangChain instrumentors (callback-based).
    "openllmetry-lg": (["openllmetry.langchain"], ["opentelemetry-instrumentation-langchain"], "langgraph"),
    "openllmetry-lg+anthropic": (["openllmetry.langchain", "openllmetry.anthropic"],
                                 ["opentelemetry-instrumentation-langchain",
                                  "opentelemetry-instrumentation-anthropic"], "langgraph"),
    "openinference-lg": (["openinference.langchain"], ["openinference-instrumentation-langchain"], "langgraph"),
    "openinference-lg+anthropic": (["openinference.langchain", "openinference.anthropic"],
                                   ["openinference-instrumentation-langchain",
                                    "openinference-instrumentation-anthropic"], "langgraph"),
}
COMMON = ["anthropic", "opentelemetry-sdk"]
LANGCHAIN_PKGS = ["langchain-anthropic", "langchain-core"]
LANGGRAPH_PKGS = LANGCHAIN_PKGS + ["langgraph", "langchain"]


def span_tokens(attrs: dict) -> tuple[int, int]:
    """(total input incl. cache, output) from either convention."""
    if any(k.startswith("llm.") for k in attrs):
        return attrs.get("llm.token_count.prompt", 0), attrs.get("llm.token_count.completion", 0)
    return attrs.get("gen_ai.usage.input_tokens", 0), attrs.get("gen_ai.usage.output_tokens", 0)


def multi_call_report(r: dict) -> list[str]:
    """For runs that make several model calls: count usage spans and compare the
    SUM over all usage spans (what a backend shows for the run) with the truth."""
    calls = mock_anthropic.calls_for(r["scenario"])
    want_in = sum(mock_anthropic.SCENARIOS[c]["input_tokens"] + mock_anthropic.SCENARIOS[c]["cache_creation_input_tokens"]
                  + mock_anthropic.SCENARIOS[c]["cache_read_input_tokens"] for c in calls)
    want_out = sum(mock_anthropic.SCENARIOS[c]["output_tokens"] for c in calls)
    usage_spans = [s for s in r["spans"] if s["attributes"]]
    got_in = sum(span_tokens(s["attributes"])[0] for s in usage_spans)
    got_out = sum(span_tokens(s["attributes"])[1] for s in usage_spans)
    print(f"- model calls: {len(calls)}; usage spans: {len(usage_spans)} in "
          f"{len({s['trace'] for s in usage_spans})} trace(s)")
    for s in usage_spans:
        i, o = span_tokens(s["attributes"])
        print(f"  - `{s['name']}` [{s['scope']}] in={i} out={o}")
    print(f"- summed over usage spans: in={got_in} (want {want_in}), out={got_out} (want {want_out})")
    problems = []
    if len(usage_spans) != len(calls):
        problems.append(f"{len(usage_spans)} usage spans for {len(calls)} calls")
    if got_in != want_in:
        problems.append(f"input sum {got_in} (want {want_in}, {got_in / want_in:.2f}×)")
    if got_out != want_out:
        problems.append(f"output sum {got_out} (want {want_out}, {got_out / want_out:.2f}×)")
    return problems


def selected_stacks() -> dict:
    driver = sys.argv[sys.argv.index("--driver") + 1] if "--driver" in sys.argv else "sdk"
    only = os.environ.get("TRACECHECK_STACKS")  # e.g. "openlit" or "openllmetry,openinference"
    return {k: v for k, v in STACKS.items() if (driver == "all" or v[2] == driver)
            and (not only or k in only.split(","))}


def expected(convention: str, u: dict) -> dict:
    """What a correct span should contain, per the convention's spec.

    Both specs say the total input count INCLUDES cached tokens, while
    Anthropic's raw `input_tokens` excludes them, so the instrumentation must
    add them back:
    - OTel: registry.yaml, gen_ai.usage.input_tokens "SHOULD include cached tokens"
    - OpenInference: spec/spans/llm.md, prompt_details.* "are sub-counts of llm.token_count.prompt"
    """
    total_in = u["input_tokens"] + u["cache_creation_input_tokens"] + u["cache_read_input_tokens"]
    # Reasoning tokens are a subset of output_tokens in both specs.
    thinking = u.get("output_tokens_details", {}).get("thinking_tokens")
    if convention == "otel_genai":
        want = {
            "gen_ai.usage.input_tokens": total_in,
            "gen_ai.usage.output_tokens": u["output_tokens"],
            "gen_ai.usage.cache_read.input_tokens": u["cache_read_input_tokens"],
            "gen_ai.usage.cache_write.input_tokens": u["cache_creation_input_tokens"],
        }
        if thinking is not None:
            want["gen_ai.usage.reasoning.output_tokens"] = thinking
        return want
    want = {
        "llm.token_count.prompt": total_in,
        "llm.token_count.completion": u["output_tokens"],
        "llm.token_count.total": total_in + u["output_tokens"],
        "llm.token_count.prompt_details.cache_read": u["cache_read_input_tokens"],
        "llm.token_count.prompt_details.cache_write": u["cache_creation_input_tokens"],
    }
    if thinking is not None:
        want["llm.token_count.completion_details.reasoning"] = thinking
    return want


def run(name: str, base_url: str, extra_pkgs: list[str] = (), stack: tuple | None = None,
        stderr: list | None = None, pins: dict | None = None) -> list[dict]:
    """pins: package name -> version, e.g. {"anthropic": "1.0.0"} (version matrix)."""
    instrumentors, pkgs, driver = stack or STACKS[name]
    if driver == "langchain":
        pkgs = pkgs + LANGCHAIN_PKGS
    elif driver == "langgraph":
        pkgs = pkgs + LANGGRAPH_PKGS
    cmd = ["uv", "run", "-q", "--no-project"]
    for p in COMMON + pkgs + list(extra_pkgs):
        cmd += ["--with", f"{p}=={pins[p]}" if pins and p in pins else p]
    cmd += ["python", "run_case.py", ",".join(instrumentors) or "none", base_url, driver]
    # TRACECHECK_PYTHON: run in a prepared environment instead (e.g. one built with
    # `uv pip install --override` to force SDK versions a package's metadata forbids).
    if py := os.environ.get("TRACECHECK_PYTHON"):
        cmd = [py, "run_case.py", ",".join(instrumentors) or "none", base_url, driver]
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"{name} failed:\n{out.stderr[-2000:]}")
    if stderr is not None:
        stderr.append(out.stderr)
    return json.loads(out.stdout.strip().splitlines()[-1])


def verdict(want, got) -> str:
    if got is None:
        # Omitting a zero count is lossless; omitting a real count is a bug.
        return "⚪ omitted (value is 0)" if want == 0 else "❌ missing"
    if got == want:
        return "✅"
    return f"❌ {got} (want {want})"


def evaluate(results: list[dict], verbose: bool = True) -> dict[str, str]:
    """Judge each case's spans; returns case -> "✅" or "❌ problems"."""
    out = print if verbose else (lambda *a, **k: None)
    cells: dict[str, str] = {}
    for r in results:
        if r["scenario"] in mock_anthropic.MULTI_CALL:
            out(f"### {r['case']}")
            problems = ([f"crashed: {r['error']}"] if r["error"] else []) + multi_call_report(r)
            for p in problems:
                out(f"- ❌ {p}")
            out()
            cells[r["case"]] = "✅" if not problems else "❌ " + "; ".join(problems)
            continue
        truth = mock_anthropic.SCENARIOS[r["scenario"]]
        out(f"### {r['case']}  raw usage: {truth}")
        problems = []
        if r["error"]:
            problems.append(f"crashed: {r['error']}")
        # One call should yield exactly one span carrying token usage.
        # More than one means a backend summing a trace counts tokens twice.
        usage_spans = [s for s in r["spans"] if s["attributes"]]
        if not usage_spans:
            problems.append("no span with token usage")
        elif len(usage_spans) > 1:
            scopes = ", ".join(s["scope"] for s in usage_spans)
            traces = len({s["trace"] for s in usage_spans})
            out(f"- {len(usage_spans)} usage spans in {traces} trace(s) from: {scopes}")
            problems.append(f"{len(usage_spans)} usage spans/{traces} traces")
        # Judge each span on its own, by the convention its attributes use.
        for s in usage_spans:
            conv = "openinference" if any(k.startswith("llm.") for k in s["attributes"]) else "otel_genai"
            if "--raw" in sys.argv:
                out(f"raw [{s['scope']}]: {json.dumps(s['attributes'])}")
            out(f"span `{s['name']}` from `{s['scope']}` ({conv})\n")
            out("| attribute | result |\n|---|---|")
            for key, want in expected(conv, truth).items():
                v = verdict(want, s["attributes"].get(key))
                out(f"| `{key}` | {v} |")
                if v.startswith("❌"):
                    short = key.removeprefix("gen_ai.usage.").removeprefix("llm.token_count.")
                    problems.append(f"{short}: {v[2:]}")
            out()
        for p in problems:
            out(f"- ❌ {p}")
        out()
        cells[r["case"]] = "✅" if not problems else "❌ " + "; ".join(problems)

    return cells


def main() -> None:
    server = mock_anthropic.serve(0)  # port 0 = pick a free port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"

    summary: dict[str, dict[str, str]] = {}  # case -> instrumentation -> cell
    stacks = selected_stacks()
    for name in stacks:
        results = run(name, base_url)
        print(f"\n## {name}  (instrumentors: {', '.join(stacks[name][0])})\n")
        for case, cell in evaluate(results).items():
            summary.setdefault(case, {})[name] = cell

    names = list(stacks)
    print("\n## Summary\n")
    print("| case | " + " | ".join(names) + " |")
    print("|---|" + "---|" * len(names))
    for case, cells in summary.items():
        print(f"| {case} | " + " | ".join(cells.get(n, "?") for n in names) + " |")


if __name__ == "__main__":
    main()
