"""Follow-up precision probe for Grafana Cloud OTLP Gateway & Managed Tempo:
1. multi_6m (3000 x 2000B = ~6 MB) after burst bucket refill -> exact HTTP status/body & Tempo storage.
2. OpenInference payload/text_8m in BatchSpanProcessor with HTTP request/response hook -> see exact batch count, wire sizes, HTTP status codes, and response bodies.
3. Re-verify TraceQL hit for gem-olit-think (which had search index lag in test_llm_cloud.py).
"""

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

import gc_common
import mock_anthropic
from test_limits_cloud import send_raw_otlp_trace

VENV_OINF = "/tmp/ind-grafana-cloud-openinference-venv/bin/python"
RUN_ID = time.strftime("%m%d%H%M%S")


def run_hooked_batch_8m(base_url: str, service_name: str, use_batch: bool) -> dict:
    script = """
import json, sys, time
sys.path.insert(0, sys.argv[1])
import gc_common
import requests
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from openinference.instrumentation.anthropic import AnthropicInstrumentor

http_log = []
orig_post = requests.Session.post
def hooked_post(self, url, *args, **kwargs):
    data = kwargs.get("data", b"")
    hdrs = kwargs.get("headers", {})
    t0 = time.time()
    resp = orig_post(self, url, *args, **kwargs)
    http_log.append({
        "url": url,
        "req_bytes": len(data) if data else 0,
        "content_encoding": hdrs.get("Content-Encoding"),
        "status": resp.status_code,
        "reason": resp.reason,
        "resp_body": resp.text[:500],
        "elapsed_s": round(time.time() - t0, 3),
    })
    return resp
requests.Session.post = hooked_post

base_url = sys.argv[2]
svc = sys.argv[3]
use_batch = sys.argv[4] == "1"

auth = gc_common.otlp_auth_header()
mem = InMemorySpanExporter()
tp = TracerProvider(resource=Resource.create({"service.name": svc, "deployment.environment": "tracecheck"}))
tp.add_span_processor(SimpleSpanProcessor(mem))
exp = OTLPSpanExporter(endpoint=gc_common.OTLP_TRACES_URL, headers=auth, timeout=60)
tp.add_span_processor(BatchSpanProcessor(exp) if use_batch else SimpleSpanProcessor(exp))
trace.set_tracer_provider(tp)
AnthropicInstrumentor().instrument(tracer_provider=tp)

import anthropic
client = anthropic.Anthropic(api_key="test-key", base_url=base_url)
LONG_SYSTEM = "You are a helpful assistant. " * 300
headers = {"x-tracecheck-scenario": "cache_read"}
def call(content):
    client.messages.create(
        model="claude-sonnet-4-5", max_tokens=200,
        system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": content}],
        extra_headers=headers,
    )
big = "lorem ipsum " * (8_000_000 // 12)
call("small call before")
call(big)
call("small call after")

ok = tp.force_flush(timeout_millis=60000)
tp.shutdown()
spans = [{"trace_id": format(s.context.trace_id, "032x"), "attr_bytes": sum(len(str(v).encode()) for v in (s.attributes or {}).values())}
         for s in mem.get_finished_spans()]
print(json.dumps({"service_name": svc, "use_batch": use_batch, "flush_ok": ok, "spans": spans, "http_log": http_log}))
"""
    p = subprocess.run(
        [VENV_OINF, "-c", script, HERE, base_url, service_name, "1" if use_batch else "0"],
        capture_output=True, text=True,
    )
    if p.returncode != 0:
        return {"rc": p.returncode, "stderr": p.stderr[-1000:]}
    res = json.loads(p.stdout.strip().splitlines()[-1])
    res["stderr"] = p.stderr.strip()[-1000:]
    return res


def main():
    uids = gc_common.get_datasource_uids()
    out = {"run_id": RUN_ID}

    # 1. multi_6m (3000 x 2000B = ~6 MB) cleanly without prior burst exhaustion
    print("=== 1. Clean multi_6m probe ===", flush=True)
    attrs6 = {f"a_{i:04d}": {"__repeat__": "z", "count": 2000} for i in range(3000)}
    attrs6["gen_ai.usage.input_tokens"] = 777
    r6 = send_raw_otlp_trace(f"gc-{RUN_ID}-multi6m-clean", "multi_6m_clean", attrs6, use_gzip=True)
    print("multi_6m_clean:", r6, flush=True)
    out["multi_6m_clean"] = r6

    # Wait 15s for bucket headroom before hooked 8m batch
    time.sleep(15)

    # 2. Hooked Batch & Simple 8m with OpenInference
    srv = mock_anthropic.serve(gc_common.PORT_PAYLOAD)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{gc_common.PORT_PAYLOAD}"

    print("=== 2. Hooked OpenInference payload/text_8m (Batch) ===", flush=True)
    rb = run_hooked_batch_8m(base_url, f"gc-{RUN_ID}-hook-8m-batch", use_batch=True)
    print("hooked batch:", json.dumps(rb, indent=2), flush=True)
    out["hooked_8m_batch"] = rb

    time.sleep(10)
    print("=== 3. Hooked OpenInference payload/text_8m (Simple) ===", flush=True)
    rs = run_hooked_batch_8m(base_url, f"gc-{RUN_ID}-hook-8m-simple", use_batch=False)
    print("hooked simple:", json.dumps(rs, indent=2), flush=True)
    out["hooked_8m_simple"] = rs
    srv.shutdown()

    print("Waiting 20s for Tempo ingestion...", flush=True)
    time.sleep(20)

    # Read back multi_6m_clean
    if r6.get("status") == 200:
        st, sp = gc_common.wait_for_trace(uids["tempo"], r6["trace_id"], timeout=20)
        r6["tempo_read_status"] = st
        r6["tempo_stored_spans"] = len(sp) if (st == 200 and isinstance(sp, list)) else 0
        print(f"READ multi_6m_clean: st={st}, stored={r6['tempo_stored_spans']}", flush=True)

    for label, rr in [("hooked_8m_batch", rb), ("hooked_8m_simple", rs)]:
        details = []
        for s in rr.get("spans", []):
            st, sp = gc_common.wait_for_trace(uids["tempo"], s["trace_id"], timeout=15)
            details.append({"trace_id": s["trace_id"], "attr_bytes": s["attr_bytes"],
                            "status": st, "stored": len(sp) if (st == 200 and isinstance(sp, list)) else 0})
        rr["tempo_details"] = details
        print(f"READ {label}:", details, flush=True)

    # Also re-check gem-olit-think TraceQL from raw_llm_results.json
    with open(os.path.join(HERE, "raw_llm_results.json")) as f:
        llm = json.load(f)
    gem = [x for x in llm["results"] if x["slug"] == "gem-olit-think"][0]
    st_q, q_res = gc_common.tempo_search(
        uids["tempo"], f'{{resource.service.name="{gem["service_name"]}"}}',
        start=llm["start_ts"], end=int(time.time()) + 60, limit=10,
    )
    out["gem_olit_think_tql_recheck"] = {
        "service_name": gem["service_name"],
        "status": st_q,
        "count": len(q_res.get("traces", [])) if (st_q == 200 and isinstance(q_res, dict)) else None,
    }
    print("gem-olit-think TraceQL recheck:", out["gem_olit_think_tql_recheck"], flush=True)

    out_path = os.path.join(HERE, "raw_limits_followup.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"Saved {out_path}", flush=True)


if __name__ == "__main__":
    main()
