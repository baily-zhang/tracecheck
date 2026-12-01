"""Run tracecheck's OpenLLMetry & OpenInference stacks through LiteLLM proxy (PROTOCOL.md minimum set)."""

import json
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
OUT_DIR = os.path.dirname(os.path.abspath(__file__))
OTEL_LOG = os.path.join(OUT_DIR, "otel_spans.jsonl")
GEMINI_FALLBACK_FILE = os.path.join(OUT_DIR, ".gemini_scenario")
PROXY_URL = "http://127.0.0.1:41000"

import check
import check_gemini
import check_openai


def read_jsonl(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def run_one(label: str, stack_name: str, stack_tuple, only: str):
    open(OTEL_LOG, "w", encoding="utf-8").close()
    os.environ["TRACECHECK_ONLY"] = only
    os.environ["TRACECHECK_OTLP_ENDPOINT"] = "http://127.0.0.1:41018/v1/traces"
    os.environ["TRACECHECK_PROJECT"] = f"litellm-{label}"
    results = check.run(stack_name, PROXY_URL, extra_pkgs=["opentelemetry-exporter-otlp-proto-http"], stack=stack_tuple)
    time.sleep(2.0)  # let LiteLLM BatchSpanProcessor flush
    otel_spans = read_jsonl(OTEL_LOG)

    # Categorize spans received by shared OTLP collector
    client_usage_spans = []
    proxy_usage_spans = []
    for sp in otel_spans:
        attrs = sp.get("attributes", {})
        has_usage = any(k.startswith(("gen_ai.usage", "llm.token_count")) for k in attrs)
        if not has_usage:
            continue
        if sp.get("scope") == "litellm":
            proxy_usage_spans.append({
                "name": sp["name"],
                "scope": sp["scope"],
                "trace_id": sp["trace_id"],
                "input": attrs.get("gen_ai.usage.input_tokens"),
                "output": attrs.get("gen_ai.usage.output_tokens"),
                "total_cost": attrs.get("gen_ai.cost.total_cost"),
                "model": attrs.get("gen_ai.request.model"),
            })
        else:
            client_usage_spans.append({
                "name": sp["name"],
                "scope": sp["scope"],
                "trace_id": sp["trace_id"],
                "attrs": {k: v for k, v in attrs.items() if "token" in k},
            })

    shared_traces = set(s["trace_id"] for s in client_usage_spans) & set(s["trace_id"] for s in proxy_usage_spans)
    print(
        f"=== {label} === cases={len(results)} | "
        f"collector client_usage_spans={len(client_usage_spans)} "
        f"proxy_usage_spans={len(proxy_usage_spans)} shared_traces={len(shared_traces)}"
    )
    for r in results:
        if r["error"]:
            print(f"  [ERR] {r['case']}: {r['error'][:120]}")
        else:
            us = [s for s in r["spans"] if any(k.startswith(("gen_ai.usage", "llm.token_count")) for k in s["attributes"])]
            print(f"  [OK ] {r['case']:28s} | client_inmem_usage_spans={len(us)} scopes={[s['scope'] for s in us]}")
            for s in us:
                print(f"        {s['scope']}: {json.dumps(s['attributes'])}")
    return {
        "label": label,
        "only": only,
        "client_results": results,
        "collector_client_usage_spans": client_usage_spans,
        "collector_proxy_usage_spans": proxy_usage_spans,
        "shared_trace_count": len(shared_traces),
    }


def main():
    all_out = []

    # 1. Anthropic minimum set: create/cache_write, create/cache_read, create_stream/cumulative, create/thinking, create/cache_write_1h
    anth_only = "create/cache_write,create/cache_read,create_stream/cumulative,create/thinking,create/cache_write_1h"
    for st in ("openllmetry", "openinference"):
        all_out.append(run_one(f"anthropic/{st}", st, check.STACKS[st], anth_only))

    # 2. OpenAI minimum set: chat/cached, chat/reasoning, chat_stream_no_usage/cached
    oai_only = "chat/cached,chat/reasoning,chat_stream_no_usage/cached"
    for st in ("openllmetry", "openinference"):
        all_out.append(run_one(f"openai/{st}", st, check_openai.STACKS[st], oai_only))

    # 3. Gemini minimum set: generate/thinking with openinference (default google-genai 3.x -> /v1 -> 405)
    with open(GEMINI_FALLBACK_FILE, "w", encoding="utf-8") as f:
        f.write("thinking")
    all_out.append(run_one("gemini/openinference_default_v1", "openinference", check_gemini.STACKS["openinference"], "generate/thinking"))

    out_path = os.path.join(OUT_DIR, "results_instrumentors.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(all_out, f, indent=2, default=str)
    print(f"\nSaved instrumentor results to {out_path}")


if __name__ == "__main__":
    main()
