"""Quick 3-call probe against Weave's newer /agents/otel/v1/traces endpoint.

Checks whether /agents/otel/v1/traces (recommended in current CoreWeave docs)
stores calls in the same Weave project and whether OpenInference cache mapping
differs from /otel/v1/traces.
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
import mock_openai
import weave_common

VENV_PY = {
    "openinference": "/tmp/ind-wandb-weave-openinference-venv/bin/python",
}
RUN_ID = f"agents-{time.strftime('%m%d%H%M%S')}"

PROBES = [
    ("anthropic", "openinference", "create/cache_read", "apikey", "agents"),
    ("openai", "openinference", "chat/cached", "apikey", "agents"),
    ("openai", "openinference", "chat/cached", "basic", "agents"),
]


def norm_tid(tid: str | None) -> str:
    return (tid or "").replace("-", "").lower()


def main() -> None:
    secrets = weave_common.load_secrets()
    srv_a = mock_anthropic.serve(weave_common.PORT_ANTHROPIC)
    srv_o = mock_openai.serve(weave_common.PORT_OPENAI)
    for srv in (srv_a, srv_o):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    base_urls = {
        "anthropic": f"http://127.0.0.1:{weave_common.PORT_ANTHROPIC}",
        "openai": f"http://127.0.0.1:{weave_common.PORT_OPENAI}",
    }

    runs = []
    for prov, stack, case_id, auth, ep in PROBES:
        cmd = [
            VENV_PY[stack],
            os.path.join(HERE, "run_one_otlp.py"),
            prov, stack, case_id, base_urls[prov], RUN_ID,
            "--auth", auth, "--endpoint", ep,
        ]
        p = subprocess.run(cmd, capture_output=True, text=True)
        stderr_clean = weave_common.sanitize(p.stderr.strip()[-600:], secrets) if p.stderr else ""
        data = json.loads(p.stdout.strip().splitlines()[-1])
        data["stderr_tail"] = stderr_clean
        runs.append(data)
        print(f"SENT {ep} {auth:6s} {prov:9s} {case_id:18s} flush={data['flush_ok']} stderr={stderr_clean[:160]!r}", flush=True)

    for srv in (srv_a, srv_o):
        srv.shutdown()

    time.sleep(8)
    st, rows = weave_common.query_calls_http(secrets=secrets, limit=250, include_costs=True, include_storage_size=True)
    by_tid: dict[str, list[dict]] = {}
    if isinstance(rows, list):
        for r in rows:
            by_tid.setdefault(norm_tid(r.get("trace_id")), []).append({
                "id": r.get("id"),
                "trace_id": r.get("trace_id"),
                "op_name": r.get("op_name"),
                "summary": r.get("summary"),
                "storage_size_bytes": r.get("storage_size_bytes"),
            })

    out_rows = []
    for r in runs:
        tids = [norm_tid(s["trace_id"]) for s in r.get("sent_spans", [])]
        stored = [c for t in tids for c in by_tid.get(t, [])]
        out_rows.append({**r, "stored_calls_count": len(stored), "stored_calls": stored})
        print(f"READ {r['endpoint']} {r['auth']:6s} {r['provider']:9s} {r['case_id']:18s} stored={len(stored)} "
              f"usage={[((c.get('summary') or {}).get('usage')) for c in stored]} "
              f"costs={[(((c.get('summary') or {}).get('weave') or {}).get('costs')) for c in stored]}", flush=True)

    out_path = os.path.join(HERE, "raw_agents_probe.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(weave_common.sanitize({"run_id": RUN_ID, "results": out_rows}, secrets), f, indent=2, default=str)
    print(f"Saved {out_path}")


if __name__ == "__main__":
    main()
