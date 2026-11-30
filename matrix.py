"""Version matrix: when did each behaviour start (or stop)?

Runs the SDK cases (check.py --driver sdk) under older releases and reports,
per configuration, NUMBERS rather than attribute names (field names changed
across semconv versions; a rename is not a counting bug):

- dup:     does each call also produce an Anthropic-SDK-native usage span (finding #1)?
- input:   cases where the instrumentation's span has the right input total (incl. cache)
- output:  cases with the right output count (streaming +1 is finding #2)
- cache:   attribute names used for cache read / write
- reason:  cases where reasoning tokens are recorded (finding #4)
- crash:   cases that raised

Usage: python3 matrix.py [anthropic|openllmetry|openinference ...]
"""

import json
import sys
import threading
import urllib.request

import mock_anthropic
from check import STACKS, run

SDK_SCOPE = "com.anthropic.sdk.python"
OLL = "opentelemetry-instrumentation-anthropic"
OI = "openinference-instrumentation-anthropic"


def releases(pkg: str) -> list[tuple[str, str]]:
    d = json.load(urllib.request.urlopen(f"https://pypi.org/pypi/{pkg}/json"))
    out = []
    for v, files in d["releases"].items():
        if files and all(c.isdigit() or c == "." for c in v):
            out.append((min(f["upload_time"] for f in files), v))
    return sorted(out)


def anthropic_as_of(date: str, anth: list[tuple[str, str]]) -> str:
    """The newest anthropic release published before `date` (what a user had then)."""
    return [v for t, v in anth if t <= date][-1]


def nums(a: dict) -> dict:
    """Normalize old and new attribute names to numbers."""
    def first(*keys):
        return next((a[k] for k in keys if k in a), None)
    if any(k.startswith("llm.token_count.") for k in a):  # (old OpenLLMetry has llm.usage.*)
        return {"in": a.get("llm.token_count.prompt"), "out": a.get("llm.token_count.completion"),
                "cr": first("llm.token_count.prompt_details.cache_read"),
                "cw": first("llm.token_count.prompt_details.cache_write"),
                "reason": first("llm.token_count.completion_details.reasoning"),
                "names": sorted(k.rsplit(".", 1)[-1] for k in a if "cache" in k)}
    return {"in": first("gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens"),
            "out": first("gen_ai.usage.output_tokens", "gen_ai.usage.completion_tokens"),
            "cr": first("gen_ai.usage.cache_read.input_tokens", "gen_ai.usage.cache_read_input_tokens"),
            "cw": first("gen_ai.usage.cache_write.input_tokens", "gen_ai.usage.cache_creation.input_tokens",
                        "gen_ai.usage.cache_creation_input_tokens"),
            "reason": first("gen_ai.usage.reasoning.output_tokens", "gen_ai.usage.reasoning_tokens"),
            "names": sorted(k.removeprefix("gen_ai.usage.") for k in a if "cache" in k)}


def summarize(results: list[dict]) -> dict:
    n = len(results)
    row = {"dup": 0, "input": 0, "output": 0, "reason": 0, "reason_cases": 0, "crash": [], "names": set(),
           "out_err": set(), "in_err": set(), "missing": []}
    for r in results:
        if r["error"]:
            row["crash"].append(f"{r['case']}: {r['error'][:60]}")
        u = mock_anthropic.SCENARIOS[r["scenario"]]
        want_in = u["input_tokens"] + u["cache_creation_input_tokens"] + u["cache_read_input_tokens"]
        spans = [s for s in r["spans"] if s["attributes"]]
        own = [s for s in spans if s["scope"] != SDK_SCOPE]
        if any(s["scope"] == SDK_SCOPE for s in spans) and any(s["scope"] != SDK_SCOPE for s in spans):
            row["dup"] += 1
        if not own:
            row["missing"].append(r["case"])
            continue
        x = nums(own[0]["attributes"])
        row["names"].update(x["names"])
        if x["in"] == want_in:
            row["input"] += 1
        else:
            row["in_err"].add(f"{x['in']}≠{want_in}")
        if x["out"] == u["output_tokens"]:
            row["output"] += 1
        else:
            row["out_err"].add(f"{x['out']}≠{u['output_tokens']}")
        if "output_tokens_details" in u:
            row["reason_cases"] += 1
            row["reason"] += x["reason"] == u["output_tokens_details"]["thinking_tokens"]
    row["n"] = n
    return row


def fmt(label: str, row: dict) -> str:
    n = row["n"]
    ex = lambda errs: f" ({', '.join(sorted(errs)[:3])})" if errs else ""
    miss = f" — no usage span: {', '.join(row['missing'])}" if row["missing"] else ""
    return (f"| {label}{miss} | {row['dup']}/{n} | {row['input']}/{n}{ex(row['in_err'])} | "
            f"{row['output']}/{n}{ex(row['out_err'])} | {', '.join(sorted(row['names'])) or '—'} | "
            f"{row['reason']}/{row['reason_cases']} | {'; '.join(row['crash'][:2]) or ''} |")


def main() -> None:
    axes = sys.argv[1:] or ["anthropic", "openllmetry", "openinference"]
    server = mock_anthropic.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    anth = releases("anthropic")
    header = ("| config | dup | input ok | output ok | cache attrs | reasoning ok | crash |\n"
              "|---|---|---|---|---|---|---|")

    def go(stack: str, pins: dict, label: str) -> None:
        try:
            print(fmt(label, summarize(run(stack, base_url, pins=pins))), flush=True)
        except RuntimeError as e:
            print(f"| {label} | install/run failed: {str(e).splitlines()[-1][:120]} |||||", flush=True)

    if "anthropic" in axes:
        print("\n## anthropic SDK versions (latest instrumentations)\n\n" + header)
        for v in ["0.125.0", "1.0.0", "1.5.0", "1.10.0", "1.17.0", "2.0.0", "2.7.0", "2.14.0"]:
            for stack in ["openllmetry", "openinference"]:
                go(stack, {"anthropic": v}, f"anthropic {v} + {stack}")
    for axis, pkg, versions in [
        ("openllmetry", OLL, ["0.45.6", "0.50.1", "0.55.0", "0.60.0", "0.61.0", "0.62.0", "0.62.4", "0.63.1"]),
        ("openinference", OI, ["0.1.20", "1.0.6", "1.1.2", "2.1.7", "3.0.3", "3.1.0", "3.2.0", "3.3.0",
                            "3.3.5", "3.3.9"]),
    ]:
        if axis not in axes:
            continue
        dates = dict((v, t) for t, v in releases(pkg))
        print(f"\n## {axis} versions\n\n" + header)
        for v in versions:
            a_then = anthropic_as_of(dates[v], anth)
            go(axis, {pkg: v, "anthropic": a_then}, f"{v} + anthropic {a_then} (same era)")
            go(axis, {pkg: v}, f"{v} + anthropic latest")


if __name__ == "__main__":
    main()
