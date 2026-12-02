"""Second independent cross-validation of RESULT.md (own client; does not import or_common).

Six inference calls on verified $0 ':free' models only:
  cv_short_nonstream   nemotron, "Reply with one word: Paris.", non-stream   (F1, F2, F5 streamed flag)
  cv_stream_noopt      ernie, stream, NO stream_options, reasoning medium   (F1, F3 + terminal chunk shape)
  cv_stream_abort      ernie, stream, client closes after 5 content chunks  (F4)
  cv_cache_prime/hit   nemotron, fresh ~16.6k-char system prompt, 1 s apart (F6, F2 long prompt)
  cv_responses         ernie, POST /api/v1/responses, non-stream            (F5 api_type / lag)
Each response's usage is compared with GET /api/v1/generation?id=..., polled every 1 s.
The key is loaded in memory only; sensitive fields are scrubbed; nothing secret is printed or written.
Output: crossval_raw.json
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE = "https://openrouter.ai/api/v1"
DIR = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(DIR, "crossval_raw.json")
RUN = "cv-" + uuid.uuid4().hex[:8]
SENSITIVE = {"label", "name", "hash", "key", "email", "creator_user_id", "workspace_id", "organization_id", "user_id"}
NEM = "nvidia/nemotron-3.5-lightning:free"
ERN = "baidu/ernie-5.5-flash-preview:free"
MAX_INFERENCE = 6
sent = 0


def load_key() -> str:
    for line in open(os.path.expanduser("~/.tracecheck-secrets/openrouter.env"), encoding="utf-8"):
        k, _, v = line.strip().partition("=")
        if k.removeprefix("export ").strip() == "OPENROUTER_API_KEY" and v.strip():
            return v.strip().strip("\"'")
    raise RuntimeError("OPENROUTER_API_KEY missing")


KEY = load_key()
HDR = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}


def scrub(o):
    if isinstance(o, dict):
        return {k: ("<REDACTED>" if k.lower() in SENSITIVE else scrub(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [scrub(x) for x in o]
    return o


def req(method, path, body=None, auth=True):
    h = HDR if auth else {"Content-Type": "application/json"}
    return urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                                  headers=h, method=method)


def get(path, auth=True):
    try:
        with urllib.request.urlopen(req("GET", path, auth=auth), timeout=60) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:300]


def free_guard(models, mid):
    assert mid.endswith(":free"), mid
    m = next(x for x in models if x["id"] == mid)
    assert all(v is None or float(v) == 0 for v in m["pricing"].values()), f"non-free {mid}"


def count():
    global sent
    sent += 1
    assert sent <= MAX_INFERENCE, "request budget exceeded"


def post_json(path, body):
    count()
    t0 = time.time()
    try:
        with urllib.request.urlopen(req("POST", path, body), timeout=120) as r:
            return r.status, json.load(r), time.time()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:500], time.time()


def post_stream(body, abort_after=None):
    count()
    r = urllib.request.urlopen(req("POST", "/chat/completions", body), timeout=120)
    events, usage, gid, content_chunks, chars, done = [], None, None, 0, 0, False
    for raw in r:
        line = raw.decode(errors="replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            done = True
            break
        ev = json.loads(data)
        gid = gid or ev.get("id")
        ch = ev.get("choices") or []
        delta = (ch[0].get("delta") or {}) if ch else {}
        txt = (delta.get("content") or "") + (delta.get("reasoning") or "")
        if delta.get("content"):
            content_chunks += 1
        chars += len(txt)
        events.append({"choices_len": len(ch), "finish_reason": ch[0].get("finish_reason") if ch else None,
                       "has_usage": ev.get("usage") is not None})
        if ev.get("usage") is not None:
            usage = ev["usage"]
        if abort_after and content_chunks >= abort_after:
            break
    r.close()
    return {"id": gid, "usage": usage, "done_seen": done, "n_events": len(events), "chars_seen": chars,
            "tail_events": events[-3:]}, time.time()


def poll_gen(gid, t_done, limit=90):
    tries = 0
    while time.time() - t_done < limit:
        tries += 1
        st, d = get("/generation?" + urllib.parse.urlencode({"id": gid}))
        if st == 200:
            g = d["data"]
            keep = ("model", "provider_name", "api_type", "streamed", "cancelled", "finish_reason",
                    "native_finish_reason", "tokens_prompt", "tokens_completion", "native_tokens_prompt",
                    "native_tokens_completion", "native_tokens_cached", "native_tokens_reasoning",
                    "total_cost", "upstream_inference_cost", "external_user")
            return {"lag_s": round(time.time() - t_done, 2), "polls": tries, **{k: g.get(k) for k in keep}}
        time.sleep(1)
    return {"lag_s": None, "polls": tries, "status": "not indexed within %ss" % limit}


def usage_view(u):
    if not u:
        return None
    pd = u.get("prompt_tokens_details") or u.get("input_tokens_details") or {}
    cd = u.get("completion_tokens_details") or u.get("output_tokens_details") or {}
    return {"in": u.get("prompt_tokens", u.get("input_tokens")), "out": u.get("completion_tokens", u.get("output_tokens")),
            "cached": pd.get("cached_tokens"), "reasoning": cd.get("reasoning_tokens"), "cost": u.get("cost")}


def main():
    models = get("/models", auth=False)[1]["data"]
    for mid in (NEM, ERN):
        free_guard(models, mid)
    KEEP = ("is_free_tier", "limit", "limit_remaining", "usage", "usage_daily", "free_model_daily_requests")
    def keyview():
        d = get("/key")[1].get("data", {})
        return {k: d.get(k) for k in KEEP}
    out = {"run": RUN, "key_before": keyview(), "cases": {}}

    def chat_nonstream(name, body):
        st, d, t = post_json("/chat/completions", body)
        if st != 200:
            out["cases"][name] = {"http": st, "body": d}
            return
        out["cases"][name] = {"http": st, "id": d["id"], "resp_model": d.get("model"),
                              "usage": usage_view(d.get("usage")), "raw_usage": d.get("usage"),
                              "generation": poll_gen(d["id"], t)}

    chat_nonstream("cv_short_nonstream", {"model": NEM, "max_tokens": 64, "temperature": 0, "user": RUN + "-short",
                                          "messages": [{"role": "user", "content": "Reply with one word: Paris."}]})

    s, t = post_stream({"model": ERN, "stream": True, "temperature": 0, "max_tokens": 400, "user": RUN + "-noopt",
                        "reasoning": {"effort": "medium"},
                        "messages": [{"role": "user", "content": "Is 91 a prime number? Think briefly, then answer yes or no."}]})
    out["cases"]["cv_stream_noopt"] = {**s, "usage": usage_view(s["usage"]), "generation": poll_gen(s["id"], t)}

    abort_prompt = "Write a detailed 600-word essay about the history of the printing press. Start immediately."
    s, t = post_stream({"model": ERN, "stream": True, "temperature": 0, "max_tokens": 1200, "user": RUN + "-abort",
                        "messages": [{"role": "user", "content": abort_prompt}]}, abort_after=5)
    out["cases"]["cv_stream_abort"] = {**s, "prompt_chars": len(abort_prompt), "usage": usage_view(s["usage"]),
                                       "generation": poll_gen(s["id"], t)}

    para = ("Observability pipelines must reconcile provider usage with stored spans so cost dashboards stay honest. ")
    sys_prompt = f"[{RUN}] " + para * 160
    msgs = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": "Reply with the single word OK."}]
    chat_nonstream("cv_cache_prime", {"model": NEM, "max_tokens": 16, "temperature": 0, "user": RUN + "-cp", "messages": msgs})
    time.sleep(1)
    chat_nonstream("cv_cache_hit", {"model": NEM, "max_tokens": 16, "temperature": 0, "user": RUN + "-ch", "messages": msgs})
    out["cases"]["cv_cache_prime"]["system_chars"] = len(sys_prompt)

    st, d, t = post_json("/responses", {"model": ERN, "input": "Is 91 a prime number? Answer briefly.",
                                        "reasoning": {"effort": "medium"}, "max_output_tokens": 400, "user": RUN + "-resp"})
    if st == 200:
        out["cases"]["cv_responses"] = {"http": st, "id": d["id"], "usage": usage_view(d.get("usage")),
                                        "generation": poll_gen(d["id"], t, limit=120)}
    else:
        out["cases"]["cv_responses"] = {"http": st, "body": d}

    time.sleep(20)
    gid = out["cases"]["cv_stream_abort"]["id"]
    out["cases"]["cv_stream_abort"]["generation_reread"] = poll_gen(gid, time.time(), limit=10)
    out["key_after"] = keyview()
    out["inference_requests_sent"] = sent
    json.dump(out, open(OUT, "w"), indent=2, ensure_ascii=False)
    print(json.dumps({k: {kk: v.get(kk) for kk in ("usage", "generation")} for k, v in out["cases"].items()}, indent=1))
    print("sent", sent, "key_after", out["key_after"].get("free_model_daily_requests"))


if __name__ == "__main__":
    main()
