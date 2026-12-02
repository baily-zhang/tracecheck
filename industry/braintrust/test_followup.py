"""Follow-up probes for Braintrust native SDK streaming edge cases and mixed OTel+wrap_anthropic."""

import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import bt_common
import mock_anthropic

SDK_PY = "/tmp/ind-braintrust-sdk-venv/bin/python"
RUN_ID = time.strftime("%m%d%H%M%S")

WORKER_CODE = r"""
import json, os, sys, time
sys.path.insert(0, sys.argv[1])
import bt_common
import anthropic
import braintrust
from braintrust import wrap_anthropic

mode = sys.argv[2]
base_url = sys.argv[3]
run_id = sys.argv[4]

secrets = bt_common.load_secrets()
LONG_SYSTEM = "You are a helpful assistant. " * 300

logger = braintrust.init_logger(
    project=bt_common.PROJECT_NAME,
    api_key=secrets["BRAINTRUST_API_KEY"],
    org_name=secrets["BRAINTRUST_ORG"],
    async_flush=False,
)

otel_tids = []
tp = None
if mode == "mixed_otel_wrap":
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    mem = InMemorySpanExporter()
    tp = TracerProvider(resource=Resource.create({"service.name": f"bt-mixed-{run_id}"}))
    tp.add_span_processor(SimpleSpanProcessor(mem))
    tp.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(
        endpoint=bt_common.OTLP_TRACES_URL,
        headers=bt_common.otlp_headers(),
        timeout=30,
    )))
    trace.set_tracer_provider(tp)

client = wrap_anthropic(anthropic.Anthropic(api_key="test-key", base_url=base_url))

root_id = None
err = None
with logger.start_span(name=f"bt-fu-{run_id}-{mode}", type="task", metadata={"tc_mode": mode}) as span:
    root_id = getattr(span, "root_span_id", None) or getattr(span, "id", None)
    try:
        if mode == "stream_cw1h":
            kwargs = dict(
                model="claude-sonnet-4-5", max_tokens=200,
                system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
                messages=[{"role": "user", "content": "hi"}],
                extra_headers={"x-tracecheck-scenario": "cache_write_1h", "x-tracecheck-delta-style": "cumulative"},
            )
            for _ in client.messages.create(stream=True, **kwargs):
                pass
        elif mode == "stream_cwmix":
            kwargs = dict(
                model="claude-sonnet-4-5", max_tokens=200,
                system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
                messages=[{"role": "user", "content": "hi"}],
                extra_headers={"x-tracecheck-scenario": "cache_write_mixed", "x-tracecheck-delta-style": "cumulative"},
            )
            for _ in client.messages.create(stream=True, **kwargs):
                pass
        elif mode == "stream_thinking":
            kwargs = dict(
                model="claude-sonnet-4-5", max_tokens=2000,
                thinking={"type": "enabled", "budget_tokens": 1024},
                system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": "hi"}],
                extra_headers={"x-tracecheck-scenario": "thinking", "x-tracecheck-delta-style": "cumulative"},
            )
            for _ in client.messages.create(stream=True, **kwargs):
                pass
        elif mode == "mixed_otel_wrap":
            kwargs = dict(
                model="claude-sonnet-4-5", max_tokens=200,
                system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": "hi"}],
                extra_headers={"x-tracecheck-scenario": "cache_read"},
            )
            client.messages.create(**kwargs)
    except Exception as e:
        err = f"{type(e).__name__}: {e}"

logger.flush()
if tp is not None:
    tp.force_flush(timeout_millis=15000)
    otel_tids = sorted({format(s.context.trace_id, "032x") for s in mem.get_finished_spans()})
    tp.shutdown()

print("TC_JSON:" + json.dumps({"mode": mode, "root_span_id": root_id, "otel_tids": otel_tids, "error": err}))
"""


def main():
    secrets = bt_common.load_secrets()
    secret_vals = [secrets["BRAINTRUST_API_KEY"], secrets["BRAINTRUST_ORG"]]

    srv = mock_anthropic.serve(bt_common.PORT_ANTHROPIC)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{bt_common.PORT_ANTHROPIC}"

    modes = ["stream_cw1h", "stream_cwmix", "stream_thinking", "mixed_otel_wrap"]
    sent = []
    for m in modes:
        p = subprocess.run([SDK_PY, "-c", WORKER_CODE, HERE, m, base_url, RUN_ID], capture_output=True, text=True)
        lines = [ln for ln in p.stdout.splitlines() if ln.startswith("TC_JSON:")]
        if not lines:
            print(f"FAIL {m}: rc={p.returncode}", flush=True)
            continue
        d = json.loads(lines[-1].removeprefix("TC_JSON:"))
        sent.append(d)
        print(f"SENT {m}: root={d['root_span_id']} otel_tids={d['otel_tids']} err={d['error']}", flush=True)

    srv.shutdown()
    time.sleep(10)

    pid = bt_common.get_project_id(bt_common.PROJECT_NAME, secrets=secrets)
    rids = []
    for d in sent:
        for rid in [d["root_span_id"], *d["otel_tids"]]:
            if rid and rid not in rids:
                rids.append(rid)

    in_list = ", ".join(f"'{rid}'" for rid in rids)
    sql = (
        "SELECT id, span_id, root_span_id, span_parents, is_root, span_attributes, "
        "metadata, metrics, error, estimated_cost() AS est_cost, estimated_cost_breakdown() AS est_breakdown "
        f"FROM project_logs('{pid}', shape => 'spans') WHERE root_span_id IN ({in_list}) LIMIT 100"
    )
    st, data = bt_common.btql_query(sql, secrets=secrets)
    if st != 200:
        raise RuntimeError(f"BTQL failed: {st}")
    rows = data.get("data", [])

    by_root = {}
    for row in rows:
        bd = row.get("est_breakdown")
        if isinstance(bd, str):
            try:
                bd = json.loads(bd)
            except json.JSONDecodeError:
                pass
        md = row.get("metadata") or {}
        slim_md = {k: v for k, v in md.items() if len(str(v)) < 400} if isinstance(md, dict) else md
        by_root.setdefault(row["root_span_id"], []).append({
            "id": row.get("id"),
            "span_id": row.get("span_id"),
            "root_span_id": row.get("root_span_id"),
            "span_parents": row.get("span_parents"),
            "is_root": row.get("is_root"),
            "span_attributes": row.get("span_attributes"),
            "metadata": slim_md,
            "metrics": row.get("metrics"),
            "est_cost": row.get("est_cost"),
            "est_breakdown": bd,
        })

    out = []
    for d in sent:
        matched = []
        for rid in [d["root_span_id"], *d["otel_tids"]]:
            matched.extend(by_root.get(rid, []))
        out.append({**d, "bt_spans": matched})
        print(f"\n=== FOLLOWUP {d['mode']} (spans={len(matched)}) ===")
        for sp in matched:
            sa = sp.get("span_attributes") or {}
            m = {k: v for k, v in (sp.get("metrics") or {}).items() if k not in ("start", "end", "duration", "time_to_first_token")}
            print(f"  {sa.get('type')}:{sa.get('name')} root={sp['is_root']} est_cost={sp['est_cost']} metrics={m}")

    out_path = os.path.join(HERE, "raw_followup.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(bt_common.sanitize_obj({"run_id": RUN_ID, "results": out}, secret_vals), f, indent=2)
    print(f"\nSaved {out_path}", flush=True)


if __name__ == "__main__":
    main()
