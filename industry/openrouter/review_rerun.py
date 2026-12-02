"""Independent cross-validation re-run for RESULT.md (reviewer's own client, not or_common).

Six direct inference calls on verified $0 ':free' models, each tagged with a fresh
run id via the OpenAI `user` field (read back as /generation `external_user`):
  rv_short_nonstream      nemotron, short prompt, non-stream          (F1, F2, F5)
  rv_stream_noopt_reason  ernie, stream, no stream_options, reasoning (F1, F3)
  rv_stream_abort         ernie, stream, client abort after 5 chunks  (F4)
  rv_cache_prime/hit      nemotron, fresh ~16.6k-char system prompt   (F6)
  rv_responses            ernie, POST /api/v1/responses               (F5)

/generation is polled every 1 s from the moment the response finished, to measure
indexing lag; the abort record is read again at the end to see whether it changes.
Key values are loaded in memory only; nothing sensitive is printed or written.
Output: review_raw.json
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

BASE = "https://openrouter.ai/api/v1"
DIR = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(DIR, "review_raw.json")
RUN = "rv-" + uuid.uuid4().hex[:10]
SENSITIVE = {"label", "hash", "key", "email", "creator_user_id", "workspace_id", "organization_id", "user_id"}


def load_key() -> str:
    for line in open(os.path.expanduser("~/.tracecheck-secrets/openrouter.env"), encoding="utf-8"):
        k, _, v = line.strip().partition("=")
        if k.removeprefix("export ").strip() == "OPENROUTER_API_KEY" and v.strip():
            return v.strip().strip("\"'")
    raise RuntimeError("OPENROUTER_API_KEY missing")


def scrub(o):
    if isinstance(o, dict):
        return {k: ("<REDACTED>" if k.lower() in SENSITIVE else scrub(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [scrub(x) for x in o]
    return o


KEY = load_key()
HDR = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json", "User-Agent": f"tracecheck-review/{RUN}"}


def http(method, path, body=None, timeout=90):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body else None, headers=HDR, method=method)
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        return r.status, r
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(txt)
        except json.JSONDecodeError:
            return e.code, txt


def get(path):
    st, r = http("GET", path, timeout=30)
    if st == 200:
        return st, json.loads(r.read().decode())
    return st, r


def free_catalog():
    st, d = get("/models")
    out = {}
    for m in d["data"]:
        p = m.get("pricing") or {}
        if m["id"].endswith(":free") and p and all(v is None or float(v) == 0 for v in p.values()):
            out[m["id"]] = m
    return out


CAT = free_catalog()


def guard(model):
    if not model.endswith(":free") or model not in CAT:
        raise SystemExit(f"BLOCKED {model}")


def chat(payload, abort_after=None):
    guard(payload["model"])
    payload = {**payload, "user": RUN}
    t0 = time.monotonic()
    st, r = http("POST", "/chat/completions", payload)
    if st != 200:
        return {"http_status": st, "error": scrub(r)}, time.monotonic()
    hdr = {k.lower(): v for k, v in r.headers.items() if k.lower().startswith("x-openrouter")}
    if not payload.get("stream"):
        d = json.loads(r.read().decode())
        r.close()
        ch = d["choices"][0]
        msg = ch.get("message") or {}
        return {"http_status": 200, "headers": hdr, "id": d["id"], "model": d.get("model"), "provider": d.get("provider"),
                "usage": d.get("usage"), "finish_reason": ch.get("finish_reason"),
                "content_len": len(msg.get("content") or ""), "reasoning_len": len(msg.get("reasoning") or ""),
                "elapsed_s": round(time.monotonic() - t0, 2)}, time.monotonic()
    events, usage_events, gid, model, content, reasoning, nchunks, done = 0, [], None, None, "", "", 0, False
    finishes = []
    try:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            s = line[5:].strip()
            if s == "[DONE]":
                done = True
                break
            events += 1
            ev = json.loads(s)
            gid = gid or ev.get("id")
            model = model or ev.get("model")
            for c in ev.get("choices") or []:
                dl = c.get("delta") or {}
                if dl.get("content"):
                    nchunks += 1
                    content += dl["content"]
                if dl.get("reasoning"):
                    reasoning += dl["reasoning"]
                if c.get("finish_reason"):
                    finishes.append((events, c["finish_reason"]))
            if ev.get("usage") is not None:
                usage_events.append({"event": events, "choices_len": len(ev.get("choices") or []), "usage": ev["usage"]})
            if abort_after and nchunks >= abort_after:
                break
    finally:
        r.close()
    return {"http_status": 200, "headers": hdr, "id": gid, "model": model, "sse_events": events, "done_seen": done,
            "finish_reasons": finishes, "usage_events": usage_events,
            "usage": usage_events[-1]["usage"] if usage_events else None,
            "content_len": len(content), "reasoning_len": len(reasoning), "content_chunks": nchunks,
            "elapsed_s": round(time.monotonic() - t0, 2)}, time.monotonic()


def responses(payload):
    guard(payload["model"])
    payload = {**payload, "user": RUN}
    t0 = time.monotonic()
    st, r = http("POST", "/responses", payload)
    if st != 200:
        return {"http_status": st, "error": scrub(r)}, time.monotonic()
    d = json.loads(r.read().decode())
    r.close()
    return {"http_status": 200, "id": d.get("id"), "model": d.get("model"), "usage": d.get("usage"),
            "elapsed_s": round(time.monotonic() - t0, 2)}, time.monotonic()


def poll_gen(gid, t_done, timeout=90.0):
    attempts = 0
    while True:
        attempts += 1
        st, d = get("/generation?" + urllib.parse.urlencode({"id": gid}))
        lag = round(time.monotonic() - t_done, 2)
        if st == 200:
            return {"status": 200, "attempts": attempts, "lag_s": lag, "data": scrub(d["data"])}
        if lag > timeout:
            return {"status": st, "attempts": attempts, "lag_s": lag, "error": scrub(d)}
        time.sleep(1.0)


def cache_prompt():
    from run_probes import build_long_system_prompt  # same size as RESULT.md, fresh prefix => cold cache
    return f"Review session {RUN}. Treat the following as a fixed reference document.\n\n" + build_long_system_prompt()


def main():
    _, key0 = get("/key")
    k0 = key0["data"]["free_model_daily_requests"]
    print("run", RUN, "key before", k0)
    N, E = "nvidia/nemotron-3.5-lightning:free", "baidu/ernie-5.5-flash-preview:free"
    sysp = cache_prompt()
    calls = []

    def rec(cid, req_desc, res, t_done):
        calls.append({"id": cid, "request": req_desc, "response": res, "t_done": t_done})
        print(cid, res.get("http_status"), res.get("id"), json.dumps(res.get("usage"))[:300])

    p = {"model": N, "messages": [{"role": "user", "content": "Reply with one word: Berlin."}], "temperature": 0, "max_tokens": 64}
    rec("rv_short_nonstream", p, *chat(p))
    time.sleep(3)
    p = {"model": E, "messages": [{"role": "user", "content": "Is 91 a prime number? Think briefly, then answer yes or no."}],
         "temperature": 0, "max_tokens": 600, "reasoning": {"effort": "medium"}, "stream": True}
    rec("rv_stream_noopt_reason", p, *chat(p))
    time.sleep(3)
    p = {"model": E, "messages": [{"role": "user", "content": "Write a numbered list of 40 famous rivers of the world with one sentence about each."}],
         "temperature": 0, "max_tokens": 800, "reasoning": {"enabled": False}, "stream": True, "stream_options": {"include_usage": True}}
    rec("rv_stream_abort", p, *chat(p, abort_after=5))
    time.sleep(3)
    for cid, q in (("rv_cache_prime", "From Section 2 above, what is used for serialization? One sentence."),
                   ("rv_cache_hit", "From Section 9 above, name one query technique. One sentence.")):
        p = {"model": N, "messages": [{"role": "system", "content": sysp}, {"role": "user", "content": q}],
             "temperature": 0, "max_tokens": 120, "reasoning": {"enabled": False}}
        res, td = chat(p)
        rec(cid, {**p, "messages": [{"role": "system", "content_len": len(sysp)}, p["messages"][1]]}, res, td)
        time.sleep(1)
    time.sleep(2)
    p = {"model": E, "input": "Is 91 a prime number? Think briefly, then answer yes or no.", "max_output_tokens": 500, "temperature": 0}
    rec("rv_responses", p, *responses(p))

    for c in calls:
        if c["response"].get("http_status") == 200 and c["response"].get("id"):
            c["generation"] = poll_gen(c["response"]["id"], c.pop("t_done"))
            g = c["generation"].get("data") or {}
            print(" gen", c["id"], c["generation"]["status"], c["generation"]["lag_s"], g.get("external_user") == RUN,
                  g.get("tokens_prompt"), g.get("tokens_completion"), g.get("native_tokens_prompt"), g.get("native_tokens_completion"),
                  g.get("native_tokens_cached"), g.get("native_tokens_reasoning"), g.get("streamed"), g.get("cancelled"), g.get("api_type"), g.get("model"))
        else:
            c.pop("t_done", None)

    time.sleep(45)
    ab = next(c for c in calls if c["id"] == "rv_stream_abort")
    st, d = get("/generation?" + urllib.parse.urlencode({"id": ab["response"]["id"]}))
    ab["generation_recheck"] = {"status": st, "data": scrub(d.get("data")) if st == 200 else None}
    _, key1 = get("/key")
    _, cred = get("/credits")
    out = {"run_id": RUN, "timestamp_utc": datetime.now(timezone.utc).isoformat(), "free_models": sorted(CAT),
           "key_before": k0, "key_after": key1["data"]["free_model_daily_requests"],
           "key_usage_after": {k: key1["data"].get(k) for k in ("usage", "usage_daily", "limit", "limit_remaining")},
           "credits_after": cred.get("data"), "calls": calls}
    json.dump(out, open(OUT, "w"), indent=2, ensure_ascii=False)
    print("key after", out["key_after"], out["key_usage_after"], out["credits_after"])


if __name__ == "__main__":
    main()
