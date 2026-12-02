"""Path (b): Run OTLP/HTTP scenarios (openllmetry & openinference) against W&B Weave.

Sends the PROTOCOL.md minimum scenarios to https://trace.wandb.ai/otel/v1/traces
using Basic auth (api:<key>) + project_id header, plus one control with
ANTHROPIC_OPEN_TELEMETRY=false and one control using the wandb-api-key header +
wandb.entity/wandb.project resource attributes.

Reads back stored calls from Weave Trace Server (/calls/stream_query) with
include_costs=True and include_storage_size=True.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
for p in (HERE, REPO):
    if p not in sys.path:
        sys.path.insert(0, p)

import mock_anthropic
import mock_gemini
import mock_openai
import weave_common

VENV_PY = {
    "openllmetry": "/tmp/ind-wandb-weave-openllmetry-venv/bin/python",
    "openinference": "/tmp/ind-wandb-weave-openinference-venv/bin/python",
}

RUN_ID = f"otlp-{time.strftime('%m%d%H%M%S')}"

# (provider, stack, case_id, auth_mode, endpoint_mode, anth_otel_off)
SCENARIOS = [
    # Anthropic x openllmetry (5 minimal)
    ("anthropic", "openllmetry", "create/cache_write", "basic", "legacy", False),
    ("anthropic", "openllmetry", "create/cache_read", "basic", "legacy", False),
    ("anthropic", "openllmetry", "create_stream/cumulative", "basic", "legacy", False),
    ("anthropic", "openllmetry", "create/thinking", "basic", "legacy", False),
    ("anthropic", "openllmetry", "create/cache_write_1h", "basic", "legacy", False),
    # Anthropic x openllmetry control with ANTHROPIC_OPEN_TELEMETRY=false
    ("anthropic", "openllmetry", "create/cache_read", "basic", "legacy", True),
    # Anthropic x openinference (5 minimal)
    ("anthropic", "openinference", "create/cache_write", "basic", "legacy", False),
    ("anthropic", "openinference", "create/cache_read", "basic", "legacy", False),
    ("anthropic", "openinference", "create_stream/cumulative", "basic", "legacy", False),
    ("anthropic", "openinference", "create/thinking", "basic", "legacy", False),
    ("anthropic", "openinference", "create/cache_write_1h", "basic", "legacy", False),
    # OpenAI x openllmetry (3 minimal)
    ("openai", "openllmetry", "chat/cached", "basic", "legacy", False),
    ("openai", "openllmetry", "chat/reasoning", "basic", "legacy", False),
    ("openai", "openllmetry", "chat_stream_no_usage/cached", "basic", "legacy", False),
    # OpenAI x openinference (3 minimal)
    ("openai", "openinference", "chat/cached", "basic", "legacy", False),
    ("openai", "openinference", "chat/reasoning", "basic", "legacy", False),
    ("openai", "openinference", "chat_stream_no_usage/cached", "basic", "legacy", False),
    # Gemini x openinference (minimal + cached) & openllmetry
    ("gemini", "openinference", "generate/thinking", "basic", "legacy", False),
    ("gemini", "openinference", "generate/cached", "basic", "legacy", False),
    ("gemini", "openllmetry", "generate/thinking", "basic", "legacy", False),
    # Auth-method comparison: wandb-api-key header + resource attrs (docs current default)
    ("openai", "openinference", "chat/cached", "apikey", "legacy", False),
]


def norm_tid(tid: str | None) -> str:
    return (tid or "").replace("-", "").lower()


def main() -> None:
    secrets = weave_common.load_secrets()

    srv_a = mock_anthropic.serve(weave_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(weave_common.PORT_OPENAI)
    srv_g = mock_gemini.serve(weave_common.PORT_GEMINI)
    for srv in (srv_a, srv_o, srv_g):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    base_urls = {
        "anthropic": f"http://127.0.0.1:{weave_common.PORT_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{weave_common.PORT_OPENAI}",
        "gemini": f"http://127.0.0.1:{weave_common.PORT_GEMINI}",
    }

    runs = []
    for idx, (prov, stack, case_id, auth_mode, ep_mode, anth_off) in enumerate(SCENARIOS, 1):
        cmd = [
            VENV_PY[stack],
            os.path.join(HERE, "run_one_otlp.py"),
            prov, stack, case_id, base_urls[prov], RUN_ID,
            "--auth", auth_mode,
            "--endpoint", ep_mode,
        ]
        if anth_off:
            cmd.append("--anthropic-otel-off")
        p = subprocess.run(cmd, capture_output=True, text=True)
        stderr_clean = weave_common.sanitize(p.stderr.strip()[-600:], secrets) if p.stderr else ""
        if p.returncode != 0:
            print(f"[{idx}/{len(SCENARIOS)}] FAIL {prov}/{stack}/{case_id}: rc={p.returncode} {stderr_clean}", flush=True)
            runs.append({"provider": prov, "stack": stack, "case_id": case_id, "auth": auth_mode,
                         "anthropic_otel_off": anth_off, "rc": p.returncode, "stderr": stderr_clean})
            continue
        data = json.loads(p.stdout.strip().splitlines()[-1])
        data["stderr_tail"] = stderr_clean
        runs.append(data)
        print(
            f"[{idx}/{len(SCENARIOS)}] SENT {prov:9s} {stack:13s} {case_id:27s} "
            f"(auth={auth_mode}, nootel={anth_off}) spans={len(data['sent_spans'])} "
            f"flush={data['flush_ok']} err={data['error']} stderr={stderr_clean[:120]!r}",
            flush=True,
        )

    for srv in (srv_a, srv_o, srv_g):
        srv.shutdown()

    print("\nWaiting 10s for Weave OTLP ingestion & cost computation...", flush=True)
    time.sleep(10)

    st, rows = weave_common.query_calls_http(secrets=secrets, limit=250, include_costs=True, include_storage_size=True)
    print(f"HTTP /calls/stream_query status={st}, total_project_rows={len(rows) if isinstance(rows, list) else 'ERR'}", flush=True)

    # Index stored calls by normalized trace_id
    by_tid: dict[str, list[dict]] = {}
    if isinstance(rows, list):
        for r in rows:
            nt = norm_tid(r.get("trace_id"))
            slim = {
                "id": r.get("id"),
                "trace_id": r.get("trace_id"),
                "parent_id": r.get("parent_id"),
                "op_name": r.get("op_name"),
                "display_name": r.get("display_name"),
                "attributes": r.get("attributes"),
                "summary": r.get("summary"),
                "exception": r.get("exception"),
                "storage_size_bytes": r.get("storage_size_bytes"),
            }
            by_tid.setdefault(nt, []).append(slim)

    results = []
    for idx, r in enumerate(runs, 1):
        sent_tids = sorted({norm_tid(s["trace_id"]) for s in r.get("sent_spans", [])})
        stored = []
        for tid in sent_tids:
            stored.extend(by_tid.get(tid, []))
        # Also keep raw trace_id lookup info
        entry = {
            **r,
            "sent_trace_ids": sent_tids,
            "stored_calls_count": len(stored),
            "stored_calls": stored,
        }
        results.append(entry)
        usages = [((c.get("summary") or {}).get("usage")) for c in stored]
        costs = [(((c.get("summary") or {}).get("weave") or {}).get("costs")) for c in stored]
        print(
            f"[{idx}/{len(runs)}] READ {r['provider']:9s} {r['stack']:13s} {r['case_id']:27s} "
            f"sent={len(r.get('sent_spans', []))} stored={len(stored)} "
            f"usage={json.dumps(usages)} costs={json.dumps(costs)}",
            flush=True,
        )

    out = weave_common.sanitize({
        "run_id": RUN_ID,
        "http_calls_status": st,
        "total_project_rows": len(rows) if isinstance(rows, list) else None,
        "results": results,
    }, secrets)
    out_path = os.path.join(HERE, "raw_otlp_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, default=str)
    print(f"\nSaved {out_path}")


if __name__ == "__main__":
    main()
