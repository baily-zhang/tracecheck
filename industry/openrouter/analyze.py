"""Analyze all collected OpenRouter tracecheck artifacts and print summary tables.

Reads:
  - raw_liveness.json
  - raw_probes.json
  - raw_instrumentors.json
  - raw_followup.json
  - raw_recheck.json
"""

from __future__ import annotations

import json
import os
import statistics
import sys

DIR = os.path.dirname(os.path.abspath(__file__))


def load_json(name: str) -> dict:
    with open(os.path.join(DIR, name), "r", encoding="utf-8") as f:
        return json.load(f)


def fmt_ratio(a, b) -> str:
    if a is None or b is None or b == 0:
        return "—"
    return f"{a / b:.3f}×"


def main() -> None:
    live = load_json("raw_liveness.json")
    probes = load_json("raw_probes.json")
    inst = load_json("raw_instrumentors.json")
    follow = load_json("raw_followup.json")
    recheck = load_json("raw_recheck.json")

    rows = []
    char_rows = []
    liveness_prompt = "Reply with one word: Paris."
    inst_prompt = (
        "How many times does the letter 'r' appear in the word 'strawberry'? "
        "Think briefly, then state the final integer."
    )

    # 1. Liveness
    for r in live["results"]:
        resp = r["response"]
        if resp.get("http_status") != 200:
            rows.append({
                "phase": "liveness",
                "id": f"live_{r['model'].split('/')[0]}",
                "model": r["model"],
                "api": "chat.completions",
                "stream_req": False,
                "include_usage": False,
                "status": resp.get("http_status"),
                "error": resp.get("error"),
            })
            continue
        u = resp.get("usage") or {}
        g = (r.get("generation") or {}).get("data") or {}
        cs0 = (resp.get("choices_summary") or [{}])[0]
        char_rows.append((
            f"live_{r['model'].split('/')[0]}",
            len(liveness_prompt),
            g.get("tokens_prompt"),
            (cs0.get("content_len") or 0) + (cs0.get("reasoning_len") or 0),
            g.get("tokens_completion"),
        ))
        rows.append({
            "phase": "liveness",
            "id": f"live_{r['model'].split('/')[0]}",
            "model": r["model"],
            "gen_model": g.get("model"),
            "provider": resp.get("provider"),
            "api": "chat.completions",
            "stream_req": False,
            "gen_streamed": g.get("streamed"),
            "cancelled": g.get("cancelled"),
            "gen_api_type": g.get("api_type"),
            "status": 200,
            "resp_in": u.get("prompt_tokens"),
            "resp_out": u.get("completion_tokens"),
            "resp_cached": (u.get("prompt_tokens_details") or {}).get("cached_tokens"),
            "resp_reas": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
            "resp_cost": u.get("cost"),
            "gen_norm_in": g.get("tokens_prompt"),
            "gen_norm_out": g.get("tokens_completion"),
            "gen_nat_in": g.get("native_tokens_prompt"),
            "gen_nat_out": g.get("native_tokens_completion"),
            "gen_nat_cached": g.get("native_tokens_cached"),
            "gen_nat_reas": g.get("native_tokens_reasoning"),
            "gen_cost": g.get("total_cost"),
            "poll_s": (r.get("generation") or {}).get("elapsed_s"),
            "poll_tries": (r.get("generation") or {}).get("attempts"),
        })

    # 2. Probes
    for p in probes["probes"]:
        resp = p["response"]
        req = p["request"]
        if resp.get("http_status") != 200:
            rows.append({
                "phase": "probes",
                "id": p["id"],
                "model": req.get("model"),
                "api": "chat.completions",
                "stream_req": bool(req.get("stream", False)),
                "status": resp.get("http_status"),
                "error": resp.get("error"),
            })
            continue
        u = resp.get("usage") or {}
        g = (p.get("generation") or {}).get("data") or {}
        pchars = sum(
            m["content_len"] if "content_len" in m else len(m.get("content") or "")
            for m in (req.get("messages") or [])
        )
        if resp.get("choices_summary"):
            cs0 = resp["choices_summary"][0]
            cchars = (cs0.get("content_len") or 0) + (cs0.get("reasoning_len") or 0)
        elif resp.get("stream_stats"):
            ss = resp["stream_stats"]
            cchars = (ss.get("content_len") or 0) + (ss.get("reasoning_len") or 0)
        else:
            cchars = None
        char_rows.append((p["id"], pchars, g.get("tokens_prompt"), cchars, g.get("tokens_completion")))
        rows.append({
            "phase": "probes",
            "id": p["id"],
            "model": req.get("model"),
            "gen_model": g.get("model"),
            "provider": resp.get("provider"),
            "api": "chat.completions",
            "stream_req": bool(req.get("stream", False)),
            "gen_streamed": g.get("streamed"),
            "cancelled": g.get("cancelled"),
            "gen_api_type": g.get("api_type"),
            "status": 200,
            "resp_in": u.get("prompt_tokens") if u else None,
            "resp_out": u.get("completion_tokens") if u else None,
            "resp_cached": (u.get("prompt_tokens_details") or {}).get("cached_tokens") if u else None,
            "resp_reas": (u.get("completion_tokens_details") or {}).get("reasoning_tokens") if u else None,
            "resp_cost": u.get("cost") if u else None,
            "gen_norm_in": g.get("tokens_prompt"),
            "gen_norm_out": g.get("tokens_completion"),
            "gen_nat_in": g.get("native_tokens_prompt"),
            "gen_nat_out": g.get("native_tokens_completion"),
            "gen_nat_cached": g.get("native_tokens_cached"),
            "gen_nat_reas": g.get("native_tokens_reasoning"),
            "gen_cost": g.get("total_cost"),
            "poll_s": (p.get("generation") or {}).get("elapsed_s"),
            "poll_tries": (p.get("generation") or {}).get("attempts"),
            "aborted": bool(p.get("abort_after_content_chunks")),
        })

    # 3. Follow-up
    for p in follow["probes"]:
        resp = p["response"]
        req = p["request"]
        u = resp.get("usage") or {}
        g_obj = p.get("generation") or {}
        g = g_obj.get("data") or {}
        is_responses = p.get("api") == "responses"
        if is_responses and not g:
            g = ((recheck.get("responses_generation_recheck") or {}).get("body") or {}).get("data") or {}
            pchars = len(req.get("input") or "")
            cchars = None
        else:
            pchars = sum(
                m["content_len"] if "content_len" in m else len(m.get("content") or "")
                for m in (req.get("messages") or [])
            )
            cs0 = (resp.get("choices_summary") or [{}])[0]
            cchars = (cs0.get("content_len") or 0) + (cs0.get("reasoning_len") or 0)
        char_rows.append((p["id"], pchars, g.get("tokens_prompt"), cchars, g.get("tokens_completion")))
        rows.append({
            "phase": "followup",
            "id": p["id"],
            "model": req.get("model"),
            "gen_model": g.get("model"),
            "provider": resp.get("provider") or g.get("provider_name"),
            "api": p.get("api"),
            "stream_req": bool(req.get("stream", False)),
            "gen_streamed": g.get("streamed"),
            "cancelled": g.get("cancelled"),
            "gen_api_type": g.get("api_type"),
            "status": resp.get("http_status"),
            "resp_in": u.get("input_tokens") if is_responses else u.get("prompt_tokens"),
            "resp_out": u.get("output_tokens") if is_responses else u.get("completion_tokens"),
            "resp_cached": (u.get("input_tokens_details") or {}).get("cached_tokens") if is_responses else (u.get("prompt_tokens_details") or {}).get("cached_tokens"),
            "resp_reas": (u.get("output_tokens_details") or {}).get("reasoning_tokens") if is_responses else (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
            "resp_cost": u.get("cost"),
            "gen_norm_in": g.get("tokens_prompt"),
            "gen_norm_out": g.get("tokens_completion"),
            "gen_nat_in": g.get("native_tokens_prompt"),
            "gen_nat_out": g.get("native_tokens_completion"),
            "gen_nat_cached": g.get("native_tokens_cached"),
            "gen_nat_reas": g.get("native_tokens_reasoning"),
            "gen_cost": g.get("total_cost"),
            "poll_s": g_obj.get("elapsed_s"),
            "poll_tries": g_obj.get("attempts"),
            "gen_status": g_obj.get("status"),
        })

    # 4. Instrumentors
    for stack_name, sdata in inst["stacks"].items():
        for c in sdata["cases"]:
            u = c.get("response_usage") or {}
            g_obj = c.get("generation") or {}
            g = g_obj.get("data") or {}
            char_rows.append((f"{stack_name}_{c['case']}", len(inst_prompt), g.get("tokens_prompt"), None, g.get("tokens_completion")))
            rows.append({
                "phase": f"inst:{stack_name}",
                "id": f"{stack_name}_{c['case']}",
                "model": c["model"],
                "gen_model": g.get("model"),
                "provider": g.get("provider_name"),
                "api": "chat.completions",
                "stream_req": c["stream"],
                "gen_streamed": g.get("streamed"),
                "cancelled": g.get("cancelled"),
                "gen_api_type": g.get("api_type"),
                "status": 200 if not c.get("error") else "ERR",
                "resp_in": u.get("prompt_tokens"),
                "resp_out": u.get("completion_tokens"),
                "resp_cached": (u.get("prompt_tokens_details") or {}).get("cached_tokens"),
                "resp_reas": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                "resp_cost": u.get("cost"),
                "gen_norm_in": g.get("tokens_prompt"),
                "gen_norm_out": g.get("tokens_completion"),
                "gen_nat_in": g.get("native_tokens_prompt"),
                "gen_nat_out": g.get("native_tokens_completion"),
                "gen_nat_cached": g.get("native_tokens_cached"),
                "gen_nat_reas": g.get("native_tokens_reasoning"),
                "gen_cost": g.get("total_cost"),
                "poll_s": g_obj.get("elapsed_s"),
                "poll_tries": g_obj.get("attempts"),
            })

    print(f"{'ID':36s} | {'Strm':4s} | {'GenS':4s} | {'Resp(in/out/c/r)':18s} | {'GenNat(in/out/c/r)':18s} | {'GenNorm(in/out)':15s} | {'Norm/Nat in':11s} | {'Norm/Nat out':12s} | {'Poll':7s}")
    print("-" * 145)
    exact_matches = 0
    total_completed_with_gen = 0
    poll_times = []
    nonstream_marked_streamed = 0
    nonstream_total = 0

    for r in rows:
        if r.get("status") != 200:
            print(f"{r['id']:36s} | HTTP {r.get('status')} ERROR")
            continue
        if not r.get("stream_req") and r.get("gen_streamed") is not None:
            nonstream_total += 1
            if r.get("gen_streamed") is True:
                nonstream_marked_streamed += 1
        if r.get("poll_s") is not None and r.get("gen_nat_in") is not None:
            poll_times.append(r["poll_s"])
        if not r.get("aborted") and r.get("gen_nat_in") is not None:
            total_completed_with_gen += 1
            if (
                r["resp_in"] == r["gen_nat_in"]
                and r["resp_out"] == r["gen_nat_out"]
                and (r["resp_cached"] or 0) == (r["gen_nat_cached"] or 0)
                and (r["resp_reas"] or 0) == (r["gen_nat_reas"] or 0)
                and (r["resp_cost"] or 0) == (r["gen_cost"] or 0)
            ):
                exact_matches += 1

        resp_s = f"{r['resp_in']}/{r['resp_out']}/{r['resp_cached']}/{r['resp_reas']}"
        nat_s = f"{r['gen_nat_in']}/{r['gen_nat_out']}/{r['gen_nat_cached']}/{r['gen_nat_reas']}"
        norm_s = f"{r['gen_norm_in']}/{r['gen_norm_out']}"
        print(
            f"{r['id']:36s} | {str(r['stream_req'])[0]:4s} | {str(r.get('gen_streamed'))[0]:4s} | "
            f"{resp_s:18s} | {nat_s:18s} | {norm_s:15s} | "
            f"{fmt_ratio(r['gen_norm_in'], r['gen_nat_in']):11s} | "
            f"{fmt_ratio(r['gen_norm_out'], r['gen_nat_out']):12s} | "
            f"{r.get('poll_s')}s({r.get('poll_tries')})"
        )

    print("\nSummary:")
    reasoning_calls = [r for r in rows if r.get("status") == 200 and (r.get("resp_reas") or 0) > 0]
    reasoning_subset_ok = sum(1 for r in reasoning_calls if r["resp_reas"] <= r["resp_out"])
    print(f"  Completed calls with /generation match (incl. recheck): {exact_matches}/{total_completed_with_gen}")
    print(f"  Reasoning calls (reasoning_tokens > 0): {len(reasoning_calls)} (subset ok: {reasoning_subset_ok}/{len(reasoning_calls)})")
    print(f"  Non-streaming calls marked streamed=True in /generation: {nonstream_marked_streamed}/{nonstream_total}")
    if poll_times:
        chat_poll_times = [
            r["poll_s"]
            for r in rows
            if r.get("status") == 200 and r.get("api") != "responses" and r.get("poll_s") is not None and r.get("gen_nat_in") is not None
        ]
        print(
            f"  /generation indexing lag (Chat 200 within 25s): min={min(chat_poll_times):.2f}s, "
            f"median={statistics.median(chat_poll_times):.2f}s, max={max(chat_poll_times):.2f}s (n={len(chat_poll_times)})"
        )

    # Check char/normalized-token ratios across all recorded probes
    en_p = [(pc / np, rid, pc, np) for rid, pc, np, _, _ in char_rows if np and "cjk" not in rid]
    all_p = [(pc / np, rid, pc, np) for rid, pc, np, _, _ in char_rows if np]
    en_c_ge31 = [(cc / nc, rid, cc, nc) for rid, _, _, cc, nc in char_rows if cc is not None and nc and "cjk" not in rid and cc >= 31]
    all_c = [(cc / nc, rid, cc, nc) for rid, _, _, cc, nc in char_rows if cc is not None and nc]
    print("\nNormalized chars/token ratios (all recorded HTTP 200 calls):")
    print(f"  English prompts (n={len(en_p)}, 27..16644 chars): min={min(en_p)[0]:.3f} ({min(en_p)[1]} {min(en_p)[2]}/{min(en_p)[3]}), max={max(en_p)[0]:.3f} ({max(en_p)[1]} {max(en_p)[2]}/{max(en_p)[3]})")
    print(f"  All prompts incl. CJK (n={len(all_p)}): min={min(all_p)[0]:.3f} ({min(all_p)[1]} {min(all_p)[2]}/{min(all_p)[3]}), max={max(all_p)[0]:.3f}")
    print(f"  English completions >=31 chars (n={len(en_c_ge31)}): min={min(en_c_ge31)[0]:.3f} ({min(en_c_ge31)[1]} {min(en_c_ge31)[2]}/{min(en_c_ge31)[3]}), max={max(en_c_ge31)[0]:.3f} ({max(en_c_ge31)[1]} {max(en_c_ge31)[2]}/{max(en_c_ge31)[3]})")
    print(f"  All completions with char counts (n={len(all_c)}): min={min(all_c)[0]:.3f} ({min(all_c)[1]} {min(all_c)[2]}/{min(all_c)[3]}), max={max(all_c)[0]:.3f}")

    # Instrumentor span attribute audit
    print("\n=== Instrumentor Span Audit ===")
    for stack_name, sdata in inst["stacks"].items():
        print(f"\nStack: {stack_name} | versions: {sdata['versions']}")
        for c in sdata["cases"]:
            u = c.get("response_usage") or {}
            print(f"  Case: {c['case']} (model={c['model']}, stream={c['stream']}, include_usage={c['include_usage']})")
            print(f"    Truth (resp.usage): in={u.get('prompt_tokens')}, out={u.get('completion_tokens')}, "
                  f"cached={(u.get('prompt_tokens_details') or {}).get('cached_tokens')}, "
                  f"reas={(u.get('completion_tokens_details') or {}).get('reasoning_tokens')}, cost={u.get('cost')}")
            for sp in c["spans"]:
                print(f"    Span [{sp['scope']}] {sp['name']} (status={sp['status']}):")
                for k in sorted(sp["attributes"]):
                    if any(w in k for w in ("usage", "token", "cost", "model", "provider", "system", "finish")):
                        print(f"      {k} = {sp['attributes'][k]!r}")


if __name__ == "__main__":
    main()
