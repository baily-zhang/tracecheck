"""Context propagation: concurrent calls, thread pools, streams stopped early.

For each case, every model call is made inside an app span (`app.request.N`).
A correct trace puts each call's usage span(s) under that call's own app span,
with that call's own token counts. Each concurrent task uses a different
scenario, so usage attached to the wrong parent, or leaking between streams,
shows up as a mismatch.

Usage: python check_context.py [--raw]
"""

import json
import sys
import threading

import mock_anthropic
from check import run, span_tokens

SDK_SCOPE = "com.anthropic.sdk.python"
STACKS = {
    # The Anthropic SDK's own tracing only (on by default), no third-party instrumentor.
    "sdk-native": ([], [], "context"),
    "openllmetry": (["openllmetry.anthropic"], ["opentelemetry-instrumentation-anthropic"], "context"),
    "openinference": (["openinference.anthropic"], ["openinference-instrumentation-anthropic"], "context"),
}
# Scopes that should produce a usage span for every call, per stack.
EXPECTED_SCOPES = {
    "sdk-native": [SDK_SCOPE],
    "openllmetry": [SDK_SCOPE, "opentelemetry.instrumentation.anthropic"],
    "openinference": ["openinference.instrumentation.anthropic"],
}


def truth_in_out(scenario: str) -> tuple[int, int]:
    u = mock_anthropic.SCENARIOS[scenario]
    return (u["input_tokens"] + u["cache_creation_input_tokens"] + u["cache_read_input_tokens"],
            u["output_tokens"])


def app_ancestor(span: dict, by_id: dict) -> str | None:
    """Name of the nearest app.request.* ancestor, or None if orphaned."""
    p = span["parent"]
    while p and p in by_id:
        if by_id[p]["name"].startswith("app.request"):
            return by_id[p]["name"]
        p = by_id[p]["parent"]
    return None


def judge(r: dict, expected_scopes: list[str]) -> list[str]:
    by_id = {s["id"]: s for s in r["spans"]}
    usage = [s for s in r["spans"] if s["attributes"]]
    scopes = sorted({s["scope"] for s in usage} | set(expected_scopes))
    # Spans per instrumentation scope: with SDK native tracing on, each call
    # yields one span per scope (finding #1); judge each scope on its own.
    problems = []
    tasks = r["scenario"]
    case = r["case"]
    for scope in scopes:
        mine = [s for s in usage if s["scope"] == scope]
        short = scope.split(".")[-1] if scope.startswith("com.anthropic") else scope.split(".")[0]
        if case.startswith(("stream_break", "stream_fail")):
            if not mine:
                problems.append(f"[{short}] no usage span (span never ended/exported)")
            for s in mine:
                i, o = span_tokens(s["attributes"])
                print(f"  - [{scope}] `{s['name']}` in={i} out={o} status={s['status']} "
                      f"parent={app_ancestor(s, by_id)}")
            continue
        if len(mine) != len(tasks):
            problems.append(f"[{short}] {len(mine)} usage spans for {len(tasks)} calls")
        for s in mine:
            i, o = span_tokens(s["attributes"])
            anc = app_ancestor(s, by_id)
            matches = [sc for sc in tasks if truth_in_out(sc) == (i, o)]
            print(f"  - [{scope}] `{s['name']}` in={i} out={o} parent={anc} "
                  f"trace={s['trace'][:8]} -> {matches or 'matches no task'}")
            if anc is None:
                problems.append(f"[{short}] orphan span (not under any app span, own trace)")
            elif case.startswith("async_gather"):
                want = tasks[int(anc.rsplit(".", 1)[1])]
                if truth_in_out(want) != (i, o):
                    problems.append(f"[{short}] under {anc} but in/out={i}/{o}, want {truth_in_out(want)} ({want})")
    # stream_break: any span left without usage still counts as a leak
    if case.startswith(("stream_break", "stream_fail")) and not usage:
        problems.append("no usage span from any scope")
    return sorted(set(problems))


def main() -> None:
    server = mock_anthropic.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    summary: dict[str, dict[str, str]] = {}
    for name, stack in STACKS.items():
        results = run(name, base_url, stack=stack)
        print(f"\n## {name}\n")
        for r in results:
            print(f"### {r['case']}  tasks={r['scenario']}")
            if "--raw" in sys.argv:
                print(json.dumps(r["spans"], indent=1))
            problems = ([f"crashed: {r['error']}"] if r["error"] else []) + judge(r, EXPECTED_SCOPES[name])
            for p in problems:
                print(f"- ❌ {p}")
            print()
            summary.setdefault(r["case"], {})[name] = "✅" if not problems else "❌ " + "; ".join(problems)
    print("\n## Summary\n")
    print("| case | " + " | ".join(STACKS) + " |\n|---|" + "---|" * len(STACKS))
    for case, cells in summary.items():
        print(f"| {case} | " + " | ".join(cells.get(n, "?") for n in STACKS) + " |")


if __name__ == "__main__":
    main()
