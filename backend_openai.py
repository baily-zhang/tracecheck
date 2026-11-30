"""Backend layer for OpenAI: do Phoenix and Langfuse price OpenAI usage correctly?

OpenAI's prompt_tokens INCLUDES cached tokens, and reasoning tokens are a
SUBSET of completion_tokens. A backend that bills "input" and "cache read"
separately, or "output" and "reasoning" separately, without subtracting the
subset first, charges those tokens twice.

Each case is sent once to both backends (two OTLP exporters in one process).
Truth uses OpenAI's gpt-5 list prices (the same as Langfuse's built-in table):
input $1.25/M, cached input $0.125/M, output (incl. reasoning) $10/M.

Usage: python3 backend_openai.py [gemini]   (Phoenix on :6006 and Langfuse on :3000 running)

With `gemini`, the same is done for Gemini (mock_gemini.py, check_gemini.STACKS).
gemini-2.5-pro (<=200k prompt tier) has the same list prices as gpt-5.
"""

import json
import os
import threading
import time
import urllib.request

import sys

import backend_langfuse as lf
import check_gemini
import check_openai
import mock_gemini
import mock_openai
from check import run

GEMINI = "gemini" in sys.argv[1:]
MOCK = mock_gemini if GEMINI else mock_openai
STACKS = check_gemini.STACKS if GEMINI else check_openai.STACKS

PHOENIX = "http://127.0.0.1:6006"
PRICE = {"input": 1.25e-6, "cached": 0.125e-6, "output": 10e-6}
CASES = ["generate/cached", "generate/thinking", "stream/cached", "stream/thinking"] if GEMINI else [
         "chat/cached", "chat/reasoning", "chat_stream_usage/cached", "chat_stream_usage/reasoning",
         "responses/cached", "responses/reasoning", "responses_stream/cached", "responses_stream/reasoning"]


def truth_cost(scenario: str) -> float:
    u = MOCK.SCENARIOS[scenario]
    out = u["candidates"] + u["thoughts"] if GEMINI else u["completion"]  # thinking billed as output
    return ((u["prompt"] - u["cached"]) * PRICE["input"] + u["cached"] * PRICE["cached"] + out * PRICE["output"])


def gql(q: str) -> dict:
    req = urllib.request.Request(f"{PHOENIX}/graphql", data=json.dumps({"query": q}).encode(),
                                 headers={"content-type": "application/json"})
    return json.load(urllib.request.urlopen(req))["data"]


def phoenix_spans(project: str) -> list[dict]:
    pid = next((e["node"]["id"] for e in gql("{projects(first:500){edges{node{id name}}}}")["projects"]["edges"]
                if e["node"]["name"] == project), None)
    if not pid:
        return []
    d = gql('{node(id:"%s"){... on Project{spans(first:20){edges{node{name tokenCountPrompt '
            'costSummary{total{cost}} costDetailSummaryEntries{tokenType isPrompt value{cost tokens}}}}}}}}' % pid)
    out = []
    for e in d["node"]["spans"]["edges"]:
        n = e["node"]
        if n["tokenCountPrompt"] is None:
            continue
        detail = {f"{'in' if x['isPrompt'] else 'out'}:{x['tokenType']}": x["value"]["tokens"]
                  for x in n["costDetailSummaryEntries"] if x["value"]["tokens"]}
        out.append({"cost": (n["costSummary"]["total"] or {}).get("cost"), "detail": detail})
    return out


def langfuse_gens(auth: str, t0: float, t1: float) -> list[dict]:
    return [{"cost": o.get("totalCost"), "detail": {k: v for k, v in (o.get("usageDetails") or {}).items() if v},
             "costs": o.get("costDetails")} for o in lf.generations(auth, t0, t1)]


def main() -> None:
    server = MOCK.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    auth = lf.load_keys()
    os.environ["TRACECHECK_OTLP_ENDPOINT"] = f"{PHOENIX}/v1/traces,{lf.LANGFUSE}/api/public/otel/v1/traces"
    os.environ["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = f"Authorization=Basic%20{auth}"
    run_id = time.strftime("%H%M%S")
    rows = []
    for name, stack in STACKS.items():
        if name in ("none", "otel-contrib") and GEMINI or name == "none":  # contrib@genai2 covers contrib
            continue
        for case in CASES:
            os.environ["TRACECHECK_ONLY"] = case
            project = f"{'gm' if GEMINI else 'oa'}-{run_id}-{name}-{case.replace('/', '-')}"
            os.environ["TRACECHECK_PROJECT"] = project
            t0 = time.time()
            res = run(name, base_url, ["opentelemetry-exporter-otlp-proto-http"], stack=stack)
            t1 = time.time()
            # TRACECHECK_ONLY matches substrings ("chat/cached" also runs "async_chat/cached"),
            # so count every case that ran.
            sent = sum(1 for r in res
                       for s in r["spans"] if any(k.startswith(("gen_ai.usage", "llm.token_count"))
                                                  for k in s["attributes"]))
            want = sum(truth_cost(r["scenario"]) for r in res)
            px, lfg = [], []
            for _ in range(30):
                px, lfg = phoenix_spans(project), langfuse_gens(auth, t0 - 1, t1 + 1)
                if len(px) >= sent and len(lfg) >= sent and all(g["cost"] is not None for g in lfg):
                    break
                time.sleep(1)
            label = " + ".join(r["case"] for r in res)
            rows.append((name, label, want, sent, px, lfg))
            print(json.dumps({"stack": name, "case": label, "truth": want, "sent": sent,
                              "phoenix": px, "langfuse": lfg}), flush=True)
            time.sleep(2)  # keep Langfuse time windows apart

    print("\n| stack | case | truth | Phoenix | Langfuse |\n|---|---|---|---|---|")
    for name, case, want, sent, px, lfg in rows:
        def cell(items):
            if sent == 0:
                return "— (no usage span sent)"
            if len(items) != sent:
                return f"❌ {len(items)} spans for {sent}"
            got = sum(i["cost"] or 0 for i in items)
            ok = abs(got - want) < 1e-9
            return f"{'✅' if ok else '❌'} ${got:.7f}" + ("" if ok else f" ({got / want:.3f}×)")
        print(f"| {name} | {case} | ${want:.7f} | {cell(px)} | {cell(lfg)} |")


if __name__ == "__main__":
    main()
