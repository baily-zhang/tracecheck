"""Run comprehensive LiteLLM proxy spend-tracking & OTel span tests against tracecheck mocks."""

import json
import os
import subprocess
import sys
import time
import urllib.request

import anthropic
import openai
import psycopg
from google import genai
from google.genai import types

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
REQ_LOG = os.path.join(OUT_DIR, "mock_requests.jsonl")
OTEL_LOG = os.path.join(OUT_DIR, "otel_spans.jsonl")
GEMINI_FALLBACK_FILE = os.path.join(OUT_DIR, ".gemini_scenario")
PROXY_URL = "http://127.0.0.1:41000"
PG_DSN = "postgresql://litellm:litellm@127.0.0.1:41054/litellm"
LONG_SYSTEM = "You are a helpful assistant. " * 300


def truth_anthropic(scenario: str) -> dict:
    # Prices from LiteLLM built-in model_cost for claude-sonnet-4-5:
    # input=3e-6, output=15e-6, cache_write_5m=3.75e-6, cache_write_1h=6e-6, cache_read=0.3e-6
    p_in, p_out, p_cw5, p_cw1h, p_cr = 3e-6, 15e-6, 3.75e-6, 6e-6, 0.3e-6
    tbl = {
        "cache_write": (37, 1900, 0, 0, 111, 0),
        "cache_read": (41, 13, 0, 1900, 123, 0),
        "thinking": (29, 0, 0, 0, 800, 650),
        "cache_write_1h": (37, 0, 1900, 0, 111, 0),
        "cache_write_mixed": (37, 400, 1500, 0, 111, 0),
    }
    inp, cw5, cw1h, cr, out, reas = tbl[scenario]
    total_in = inp + cw5 + cw1h + cr
    cost = inp * p_in + cw5 * p_cw5 + cw1h * p_cw1h + cr * p_cr + out * p_out
    return {
        "input_total": total_in,
        "input_uncached": inp,
        "cache_write": cw5 + cw1h,
        "cache_write_5m": cw5,
        "cache_write_1h": cw1h,
        "cache_read": cr,
        "output": out,
        "reasoning": reas,
        "total": total_in + out,
        "cost": round(cost, 10),
    }


def truth_openai(scenario: str) -> dict:
    # Prices: input=1.25e-6, cached=0.125e-6, output=10e-6
    p_in, p_cr, p_out = 1.25e-6, 0.125e-6, 10e-6
    if scenario == "cached":
        prompt, cached, comp, reas = 2006, 1920, 300, 0
    else:
        prompt, cached, comp, reas = 120, 0, 900, 640
    uncached = prompt - cached
    cost = uncached * p_in + cached * p_cr + comp * p_out
    return {
        "input_total": prompt,
        "input_uncached": uncached,
        "cache_write": 0,
        "cache_read": cached,
        "output": comp,
        "reasoning": reas,
        "total": prompt + comp,
        "cost": round(cost, 10),
    }


def truth_gemini(scenario: str) -> dict:
    # Prices: input=1.25e-6, cached=0.125e-6, output=10e-6
    p_in, p_cr, p_out = 1.25e-6, 0.125e-6, 10e-6
    if scenario == "cached":
        prompt, cached, cand, thoughts = 2006, 1920, 300, 0
    else:
        prompt, cached, cand, thoughts = 120, 0, 260, 640
    out = cand + thoughts
    uncached = prompt - cached
    cost = uncached * p_in + cached * p_cr + out * p_out
    return {
        "input_total": prompt,
        "input_uncached": uncached,
        "cache_write": 0,
        "cache_read": cached,
        "output": out,
        "candidates": cand,
        "reasoning": thoughts,
        "total": prompt + out,
        "cost": round(cost, 10),
    }


def clear_state(conn):
    with conn.cursor() as cur:
        cur.execute('TRUNCATE "LiteLLM_SpendLogs"')
    conn.commit()
    for p in (REQ_LOG, OTEL_LOG):
        open(p, "w", encoding="utf-8").close()
    if os.path.exists(GEMINI_FALLBACK_FILE):
        os.remove(GEMINI_FALLBACK_FILE)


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


def fetch_pg_spend_logs(conn) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            'SELECT request_id, call_type, model, api_base, prompt_tokens, '
            'completion_tokens, total_tokens, spend, cache_hit, metadata '
            'FROM "LiteLLM_SpendLogs" ORDER BY "startTime"'
        )
        cols = [d.name for d in cur.description]
        rows = []
        for r in cur.fetchall():
            rows.append(dict(zip(cols, r)))
        return rows


def fetch_api_spend_logs() -> list[dict] | dict:
    req = urllib.request.Request(
        f"{PROXY_URL}/spend/logs",
        headers={"Authorization": "Bearer test-key"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"error": str(e)}


def wait_for_flush(conn, expect_db: bool = True, timeout: float = 12.0):
    deadline = time.time() + timeout
    rows = []
    spans = []
    while time.time() < deadline:
        rows = fetch_pg_spend_logs(conn)
        spans = read_jsonl(OTEL_LOG)
        has_req_span = any(s.get("name") == "litellm_request" for s in spans)
        if (rows or not expect_db) and has_req_span:
            time.sleep(0.5)
            return fetch_pg_spend_logs(conn), read_jsonl(OTEL_LOG)
        time.sleep(0.4)
    return fetch_pg_spend_logs(conn), read_jsonl(OTEL_LOG)


def call_anthropic_native(scenario: str, stream: bool = False, delta_style: str | None = None):
    c = anthropic.Anthropic(api_key="test-key", base_url=PROXY_URL, max_retries=0)
    headers = {"x-tracecheck-scenario": scenario}
    if delta_style:
        headers["x-tracecheck-delta-style"] = delta_style
    thinking = scenario == "thinking"
    ttl = "1h" if scenario.startswith("cache_write_") else None
    cache_control = {"type": "ephemeral", **({"ttl": ttl} if ttl else {})}
    extra = {"thinking": {"type": "enabled", "budget_tokens": 1024}} if thinking else {}
    kw = dict(
        **extra,
        model="claude-sonnet-4-5",
        max_tokens=2000 if thinking else 200,
        system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": cache_control}],
        messages=[{"role": "user", "content": "hi"}],
        extra_headers=headers,
    )
    if not stream:
        r = c.messages.create(**kw)
        return r.usage.model_dump() if r.usage else None
    events = []
    for ev in c.messages.create(stream=True, **kw):
        if ev.type == "message_start" and getattr(ev, "message", None):
            events.append({"event": "message_start", "usage": ev.message.usage.model_dump()})
        elif ev.type == "message_delta":
            events.append({"event": "message_delta", "usage": ev.usage.model_dump() if ev.usage else None})
    return {"stream_usage_events": events}


def call_openai_compat(model: str, scenario: str, stream: bool = False, include_usage: bool = True,
                       delta_style: str | None = None, thinking: bool = False):
    c = openai.OpenAI(api_key="test-key", base_url=f"{PROXY_URL}/v1", max_retries=0)
    headers = {"x-tracecheck-scenario": scenario}
    if delta_style:
        headers["x-tracecheck-delta-style"] = delta_style
    msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]
    kw = dict(model=model, messages=msgs, extra_headers=headers)
    if thinking:
        kw["extra_body"] = {"thinking": {"type": "enabled", "budget_tokens": 1024}}
        kw["max_tokens"] = 2000
    if not stream:
        r = c.chat.completions.create(**kw)
        return r.usage.model_dump() if r.usage else None
    if include_usage:
        kw["stream_options"] = {"include_usage": True}
    usages = []
    for ch in c.chat.completions.create(stream=True, **kw):
        if getattr(ch, "usage", None):
            usages.append(ch.usage.model_dump())
    return {"stream_usages": usages}


def call_openai_responses(scenario: str, stream: bool = False):
    c = openai.OpenAI(api_key="test-key", base_url=f"{PROXY_URL}/v1", max_retries=0)
    headers = {"x-tracecheck-scenario": scenario}
    kw = dict(model="gpt-5", instructions=LONG_SYSTEM, input="hi", extra_headers=headers)
    if not stream:
        r = c.responses.create(**kw)
        return r.usage.model_dump() if r.usage else None
    usages = []
    for ev in c.responses.create(stream=True, **kw):
        resp = getattr(ev, "response", None)
        if resp and getattr(resp, "usage", None):
            usages.append(resp.usage.model_dump())
    return {"stream_usages": usages}


def call_gemini_native(scenario: str, stream: bool = False, api_version: str | None = "v1beta"):
    # Write fallback scenario in case LiteLLM does not forward x-tracecheck-scenario
    with open(GEMINI_FALLBACK_FILE, "w", encoding="utf-8") as f:
        f.write(scenario)
    opts_kw = dict(base_url=PROXY_URL, headers={"x-tracecheck-scenario": scenario})
    if api_version is not None:
        opts_kw["api_version"] = api_version
    c = genai.Client(api_key="test-key", http_options=types.HttpOptions(**opts_kw))
    config = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
    kw = dict(model="gemini-2.5-pro", contents="hi", config=config)
    if not stream:
        r = c.models.generate_content(**kw)
        return r.usage_metadata.model_dump() if r.usage_metadata else None
    usages = []
    for ch in c.models.generate_content_stream(**kw):
        if ch.usage_metadata:
            usages.append(ch.usage_metadata.model_dump())
    return {"stream_usages": usages}


CASES = [
    # --- Anthropic native (/v1/messages) ---
    ("anthropic/native/cache_write", truth_anthropic("cache_write"), lambda: call_anthropic_native("cache_write")),
    ("anthropic/native/cache_read", truth_anthropic("cache_read"), lambda: call_anthropic_native("cache_read")),
    ("anthropic/native/stream_output_only", truth_anthropic("cache_read"), lambda: call_anthropic_native("cache_read", stream=True, delta_style="output_only")),
    ("anthropic/native/stream_cumulative", truth_anthropic("cache_read"), lambda: call_anthropic_native("cache_read", stream=True, delta_style="cumulative")),
    ("anthropic/native/thinking", truth_anthropic("thinking"), lambda: call_anthropic_native("thinking")),
    ("anthropic/native/stream_thinking", truth_anthropic("thinking"), lambda: call_anthropic_native("thinking", stream=True, delta_style="output_only")),
    ("anthropic/native/cache_write_1h", truth_anthropic("cache_write_1h"), lambda: call_anthropic_native("cache_write_1h")),
    ("anthropic/native/cache_write_mixed", truth_anthropic("cache_write_mixed"), lambda: call_anthropic_native("cache_write_mixed")),
    ("anthropic/native/stream_cache_write_1h", truth_anthropic("cache_write_1h"), lambda: call_anthropic_native("cache_write_1h", stream=True, delta_style="cumulative")),

    # --- Anthropic via OpenAI-compatible (/v1/chat/completions) ---
    ("anthropic/oai_compat/cache_write", truth_anthropic("cache_write"), lambda: call_openai_compat("claude-sonnet-4-5", "cache_write")),
    ("anthropic/oai_compat/cache_read", truth_anthropic("cache_read"), lambda: call_openai_compat("claude-sonnet-4-5", "cache_read")),
    ("anthropic/oai_compat/stream_cumulative", truth_anthropic("cache_read"), lambda: call_openai_compat("claude-sonnet-4-5", "cache_read", stream=True, include_usage=True, delta_style="cumulative")),
    ("anthropic/oai_compat/stream_output_only", truth_anthropic("cache_read"), lambda: call_openai_compat("claude-sonnet-4-5", "cache_read", stream=True, include_usage=True, delta_style="output_only")),
    ("anthropic/oai_compat/thinking", truth_anthropic("thinking"), lambda: call_openai_compat("claude-sonnet-4-5", "thinking", thinking=True)),
    ("anthropic/oai_compat/cache_write_1h", truth_anthropic("cache_write_1h"), lambda: call_openai_compat("claude-sonnet-4-5", "cache_write_1h")),
    ("anthropic/oai_compat/cache_write_mixed", truth_anthropic("cache_write_mixed"), lambda: call_openai_compat("claude-sonnet-4-5", "cache_write_mixed")),
    ("anthropic/oai_compat/stream_cache_write_1h", truth_anthropic("cache_write_1h"), lambda: call_openai_compat("claude-sonnet-4-5", "cache_write_1h", stream=True, include_usage=True, delta_style="cumulative")),

    # --- OpenAI (/v1/chat/completions & /v1/responses) ---
    ("openai/chat/cached", truth_openai("cached"), lambda: call_openai_compat("gpt-5", "cached")),
    ("openai/chat/reasoning", truth_openai("reasoning"), lambda: call_openai_compat("gpt-5", "reasoning")),
    ("openai/chat_stream_usage/cached", truth_openai("cached"), lambda: call_openai_compat("gpt-5", "cached", stream=True, include_usage=True)),
    ("openai/chat_stream_usage/reasoning", truth_openai("reasoning"), lambda: call_openai_compat("gpt-5", "reasoning", stream=True, include_usage=True)),
    ("openai/chat_stream_no_usage/cached", truth_openai("cached"), lambda: call_openai_compat("gpt-5", "cached", stream=True, include_usage=False)),
    ("openai/chat_stream_no_usage/reasoning", truth_openai("reasoning"), lambda: call_openai_compat("gpt-5", "reasoning", stream=True, include_usage=False)),
    ("openai/responses/cached", truth_openai("cached"), lambda: call_openai_responses("cached")),
    ("openai/responses/reasoning", truth_openai("reasoning"), lambda: call_openai_responses("reasoning")),
    ("openai/responses_stream/cached", truth_openai("cached"), lambda: call_openai_responses("cached", stream=True)),
    ("openai/responses_stream/reasoning", truth_openai("reasoning"), lambda: call_openai_responses("reasoning", stream=True)),

    # --- Gemini native (/v1 default error, and /v1beta) ---
    ("gemini/native_default_v1/thinking", truth_gemini("thinking"), lambda: call_gemini_native("thinking", stream=False, api_version=None)),
    ("gemini/native_v1beta/cached", truth_gemini("cached"), lambda: call_gemini_native("cached", stream=False, api_version="v1beta")),
    ("gemini/native_v1beta/thinking", truth_gemini("thinking"), lambda: call_gemini_native("thinking", stream=False, api_version="v1beta")),
    ("gemini/native_v1beta/stream_cached", truth_gemini("cached"), lambda: call_gemini_native("cached", stream=True, api_version="v1beta")),
    ("gemini/native_v1beta/stream_thinking", truth_gemini("thinking"), lambda: call_gemini_native("thinking", stream=True, api_version="v1beta")),

    # --- Gemini via OpenAI-compatible (/v1/chat/completions) ---
    ("gemini/oai_compat/cached", truth_gemini("cached"), lambda: call_openai_compat("gemini-2.5-pro", "cached")),
    ("gemini/oai_compat/thinking", truth_gemini("thinking"), lambda: call_openai_compat("gemini-2.5-pro", "thinking")),
    ("gemini/oai_compat/stream_cached", truth_gemini("cached"), lambda: call_openai_compat("gemini-2.5-pro", "cached", stream=True, include_usage=True)),
    ("gemini/oai_compat/stream_thinking", truth_gemini("thinking"), lambda: call_openai_compat("gemini-2.5-pro", "thinking", stream=True, include_usage=True)),
]


def summarize_otel(spans: list[dict]) -> dict:
    req_spans = [s for s in spans if s.get("name") == "litellm_request"]
    raw_spans = [s for s in spans if s.get("name") == "raw_gen_ai_request"]
    summary = {
        "total_spans": len(spans),
        "span_names": [s.get("name") for s in spans],
        "litellm_request_count": len(req_spans),
    }
    if req_spans:
        a = req_spans[-1]["attributes"]
        summary["litellm_request_attrs"] = {
            k: v for k, v in a.items()
            if k.startswith(("gen_ai.", "llm.", "litellm.")) or k == "metadata.usage_object"
        }
    if raw_spans:
        summary["raw_gen_ai_request_keys"] = sorted(raw_spans[-1]["attributes"].keys())
    return summary


def main():
    conn = psycopg.connect(PG_DSN)
    all_results = []

    for cid, truth, fn in CASES:
        clear_state(conn)
        err = None
        client_resp = None
        try:
            client_resp = fn()
        except Exception as e:
            err = f"{type(e).__name__}: {e}"

        expect_db = err is None
        pg_rows, otel_spans = wait_for_flush(conn, expect_db=expect_db, timeout=10.0 if expect_db else 3.0)
        api_logs = fetch_api_spend_logs() if pg_rows else []
        mock_reqs = read_jsonl(REQ_LOG)

        rec = {
            "case": cid,
            "truth": truth,
            "error": err,
            "client_resp": client_resp,
            "mock_reqs": mock_reqs,
            "pg_rows": pg_rows,
            "api_logs_count": len(api_logs) if isinstance(api_logs, list) else api_logs,
            "otel": summarize_otel(otel_spans),
        }
        all_results.append(rec)

        # Print compact live summary line
        if err:
            print(f"[ERR] {cid}: {err[:120]}")
        else:
            row = pg_rows[0] if pg_rows else None
            if row:
                sp = row["spend"]
                ratio = sp / truth["cost"] if truth["cost"] else 0
                ok_tok = (row["prompt_tokens"] == truth["input_total"] and row["completion_tokens"] == truth["output"])
                ok_cost = abs(sp - truth["cost"]) < 1e-8
                flag = "OK  " if (ok_tok and ok_cost) else "DIFF"
                print(
                    f"[{flag}] {cid:40s} | pg in={row['prompt_tokens']}/{truth['input_total']} "
                    f"out={row['completion_tokens']}/{truth['output']} "
                    f"cost={sp:.6f}/{truth['cost']:.6f} ({ratio:.3f}x)"
                )
            else:
                print(f"[NODB] {cid:40s} | 0 pg rows! spans={len(otel_spans)}")

    # Part 2: Duplicate request_id test (2 consecutive Gemini calls with same responseId="mock-resp")
    print("\n--- Duplicate request_id test (Gemini mock-resp x2) ---")
    clear_state(conn)
    call_openai_compat("gemini-2.5-pro", "cached")
    call_openai_compat("gemini-2.5-pro", "thinking")
    time.sleep(8)
    dup_pg = fetch_pg_spend_logs(conn)
    dup_otel = read_jsonl(OTEL_LOG)
    dup_summary = {
        "calls_sent": 2,
        "pg_rows_count": len(dup_pg),
        "pg_rows": dup_pg,
        "otel_litellm_request_count": sum(1 for s in dup_otel if s.get("name") == "litellm_request"),
    }
    print(f"2 calls -> pg_rows={len(dup_pg)}, otel_litellm_request={dup_summary['otel_litellm_request_count']}")

    out_path = os.path.join(OUT_DIR, "results_part1.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"cases": all_results, "duplicate_id_test": dup_summary}, f, indent=2, default=str)
    print(f"\nSaved detailed results to {out_path}")
    conn.close()


if __name__ == "__main__":
    main()
