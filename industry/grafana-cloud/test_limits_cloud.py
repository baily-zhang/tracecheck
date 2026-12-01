"""Probe Grafana Cloud OTLP Gateway & Managed Tempo attribute dropping, truncation, UTF-8 safety, and payload limits.

Carefully minimizes large-payload requests to stay well within Grafana Cloud Free Tier.
Every test uses a unique service.name.
"""

import gzip
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import gc_common
import mock_anthropic

VENV_OINF = "/tmp/ind-grafana-cloud-openinference-venv/bin/python"
RUN_ID = time.strftime("%m%d%H%M%S")


def send_raw_otlp_trace(service_name: str, span_name: str, attrs: dict, use_gzip: bool = False) -> dict:
    """Build a single OTLP ExportTraceServiceRequest protobuf via opentelemetry-proto and POST to Grafana Cloud."""
    # Run using openinference venv which has opentelemetry-proto installed
    script = """
import base64, gzip, json, os, sys, time, urllib.error, urllib.request, secrets
sys.path.insert(0, sys.argv[1])
import gc_common
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.resource.v1.resource_pb2 import Resource
from opentelemetry.proto.trace.v1.trace_pb2 import ResourceSpans, ScopeSpans, Span

spec = json.loads(sys.stdin.read())
svc = spec["service_name"]
span_name = spec["span_name"]
use_gzip = spec["use_gzip"]

trace_id_bytes = secrets.token_bytes(16)
span_id_bytes = secrets.token_bytes(8)
now_ns = time.time_ns()

kv_list = []
for k, v in spec["attrs"].items():
    if isinstance(v, dict) and "__repeat__" in v:
        sval = v["__repeat__"] * v["count"]
        if "prefix" in v:
            sval = v["prefix"] + sval
        kv_list.append(KeyValue(key=k, value=AnyValue(string_value=sval)))
    elif isinstance(v, int):
        kv_list.append(KeyValue(key=k, value=AnyValue(int_value=v)))
    else:
        kv_list.append(KeyValue(key=k, value=AnyValue(string_value=str(v))))

sp = Span(
    trace_id=trace_id_bytes,
    span_id=span_id_bytes,
    name=span_name,
    kind=Span.SPAN_KIND_CLIENT,
    start_time_unix_nano=now_ns - 50_000_000,
    end_time_unix_nano=now_ns,
    attributes=kv_list,
)
req_pb = ExportTraceServiceRequest(
    resource_spans=[
        ResourceSpans(
            resource=Resource(attributes=[
                KeyValue(key="service.name", value=AnyValue(string_value=svc)),
                KeyValue(key="deployment.environment", value=AnyValue(string_value="tracecheck")),
            ]),
            scope_spans=[ScopeSpans(spans=[sp])],
        )
    ]
)
raw = req_pb.SerializeToString()
body = gzip.compress(raw) if use_gzip else raw
hdrs = {
    **gc_common.otlp_auth_header(),
    "Content-Type": "application/x-protobuf",
}
if use_gzip:
    hdrs["Content-Encoding"] = "gzip"
t0 = time.time()
req = urllib.request.Request(gc_common.OTLP_TRACES_URL, data=body, headers=hdrs, method="POST")
try:
    with urllib.request.urlopen(req, timeout=60) as resp:
        rbody = resp.read().decode("utf-8", errors="replace")[:500]
        res = {"status": resp.status, "body": rbody, "resp_headers": dict(resp.headers)}
except urllib.error.HTTPError as e:
    rbody = e.read().decode("utf-8", errors="replace")[:500]
    res = {"status": e.code, "body": rbody, "resp_headers": dict(e.headers)}
except Exception as e:
    res = {"status": -1, "body": f"{type(e).__name__}: {e}"}
res["trace_id"] = trace_id_bytes.hex()
res["raw_bytes"] = len(raw)
res["wire_bytes"] = len(body)
res["elapsed_s"] = round(time.time() - t0, 3)
res["service_name"] = svc
print(json.dumps(res))
"""
    p = subprocess.run(
        [VENV_OINF, "-c", script, HERE],
        input=json.dumps({"service_name": service_name, "span_name": span_name, "attrs": attrs, "use_gzip": use_gzip}),
        capture_output=True, text=True,
    )
    if p.returncode != 0:
        return {"status": -2, "stderr": p.stderr[-1000:], "service_name": service_name}
    return json.loads(p.stdout.strip().splitlines()[-1])


def test_grpc_probe(service_name: str) -> dict:
    """Confirm Grafana Cloud OTLP gateway gRPC behavior."""
    script = """
import json, sys, time
sys.path.insert(0, sys.argv[1])
import gc_common
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

auth = gc_common.otlp_auth_header()
headers = [("authorization", auth["Authorization"])]
exp = OTLPSpanExporter(endpoint="https://otlp-gateway-prod-ca-east-0.grafana.net:443", headers=headers, timeout=10)
tp = TracerProvider(resource=Resource.create({"service.name": sys.argv[2]}))
tp.add_span_processor(SimpleSpanProcessor(exp))
tr = tp.get_tracer("probe")
with tr.start_as_current_span("grpc_probe") as sp:
    sp.set_attribute("test", "1")
    tid = format(sp.get_span_context().trace_id, "032x")
ok = tp.force_flush(timeout_millis=15000)
tp.shutdown()
print(json.dumps({"trace_id": tid, "flush_ok": ok}))
"""
    # Use openlit venv which has grpc exporter installed
    p = subprocess.run(
        ["/tmp/ind-grafana-cloud-openlit-venv/bin/python", "-c", script, HERE, service_name],
        capture_output=True, text=True,
    )
    return {
        "rc": p.returncode,
        "stdout": p.stdout.strip()[-500:],
        "stderr": p.stderr.strip()[-1000:],
    }


def main():
    uids = gc_common.get_datasource_uids()
    out = {"run_id": RUN_ID, "datasources": uids}

    # 1. Key-name dropping probe (all values 16 bytes plain ASCII)
    print("=== 1. Key-name dropping probe ===", flush=True)
    key_probe_attrs = {
        "gen_ai.input.messages": "short plain text",
        "gen_ai.output.messages": "short plain text",
        "gen_ai.system_instructions": "short plain text",
        "gen_ai.prompt": "short plain text",
        "gen_ai.completion": "short plain text",
        "gen_ai.prompt.0.content": "short plain text",
        "gen_ai.completion.0.content": "short plain text",
        "gen_ai.tool.definitions": "short plain text",
        "gen_ai.content.prompt": "short plain text",
        "gen_ai.content.completion": "short plain text",
        "gen_ai.custom.keep": "short plain text",
        "input.value": "short plain text",
        "output.value": "short plain text",
        "llm.input_messages.0.message.content": "short plain text",
        "gen_ai.usage.input_tokens": 123,
    }
    r_keys = send_raw_otlp_trace(f"gc-{RUN_ID}-keyprobe", "key_filter_probe", key_probe_attrs)
    print("keyprobe send:", r_keys, flush=True)

    # 2. Size truncation & UTF-8 boundary probe
    print("=== 2. Size truncation & UTF-8 probe ===", flush=True)
    utf8_attrs = {
        "s_2048": {"__repeat__": "a", "count": 2048},
        "s_2049": {"__repeat__": "a", "count": 2049},
        "s_5000": {"__repeat__": "a", "count": 5000},
        "zh_cut_2bytes": {"__repeat__": "中", "count": 1000},           # 3000 B, cut at 2048 -> 2 residual bytes
        "zh_cut_1byte": {"prefix": "a", "__repeat__": "中", "count": 1000},  # 3001 B, cut at 2048 -> 1 residual byte
        "zh_exact": {"prefix": "ab", "__repeat__": "中", "count": 1000},     # 3002 B, exact boundary
        "emoji_cut_3bytes": {"prefix": "a", "__repeat__": "😀", "count": 600}, # 2401 B, cut at 2048 -> 3 residual bytes
        "gen_ai.usage.input_tokens": 999,
    }
    r_utf8 = send_raw_otlp_trace(f"gc-{RUN_ID}-utf8probe", "utf8_trunc_probe", utf8_attrs)
    print("utf8probe send:", r_utf8, flush=True)

    # 3. OTLP/gRPC probe
    print("=== 3. OTLP/gRPC probe ===", flush=True)
    r_grpc = test_grpc_probe(f"gc-{RUN_ID}-grpcprobe")
    print("grpc probe:", r_grpc, flush=True)
    out["grpc_probe"] = r_grpc

    # 4. OTLP Gateway HTTP body size boundary probe (few calls, adaptive!)
    print("=== 4. HTTP body size boundary probe ===", flush=True)
    size_probes = []
    # Test 1 MiB, 4 MiB, 5 MiB, 10 MiB, 20 MiB (stop once we hit rejection and narrow once)
    test_sizes_mib = [1.0, 4.0, 5.0, 10.0, 20.0]
    first_reject_mib = None
    last_accept_mib = None
    for mib in test_sizes_mib:
        nbytes = int(mib * 1024 * 1024)
        svc = f"gc-{RUN_ID}-sz-{str(mib).replace('.', 'p')}m"
        res = send_raw_otlp_trace(svc, f"size_{mib}m", {
            "big_attr": {"__repeat__": "x", "count": nbytes},
            "gen_ai.usage.input_tokens": 100,
        }, use_gzip=False)
        res["target_mib"] = mib
        size_probes.append(res)
        print(f"  {mib} MiB (raw={res.get('raw_bytes')} B): HTTP {res.get('status')} body={res.get('body')!r}", flush=True)
        if res.get("status") == 200:
            last_accept_mib = mib
        else:
            first_reject_mib = mib
            break

    # If rejected between last_accept and first_reject, do ONE midpoint check and ONE gzip check at first_reject
    if first_reject_mib is not None:
        if last_accept_mib is not None and (first_reject_mib - last_accept_mib) > 1.0:
            mid = round((last_accept_mib + first_reject_mib) / 2, 2)
            svc = f"gc-{RUN_ID}-sz-{str(mid).replace('.', 'p')}m"
            res = send_raw_otlp_trace(svc, f"size_{mid}m", {
                "big_attr": {"__repeat__": "x", "count": int(mid * 1024 * 1024)},
                "gen_ai.usage.input_tokens": 100,
            }, use_gzip=False)
            res["target_mib"] = mid
            size_probes.append(res)
            print(f"  midpoint {mid} MiB (raw={res.get('raw_bytes')} B): HTTP {res.get('status')} body={res.get('body')!r}", flush=True)
        # Also test gzip at first_reject_mib (highly compressible 'x' -> tiny wire body!)
        svc_gz = f"gc-{RUN_ID}-sz-gz-{str(first_reject_mib).replace('.', 'p')}m"
        res_gz = send_raw_otlp_trace(svc_gz, f"size_gz_{first_reject_mib}m", {
            "big_attr": {"__repeat__": "x", "count": int(first_reject_mib * 1024 * 1024)},
            "gen_ai.usage.input_tokens": 100,
        }, use_gzip=True)
        res_gz["target_mib"] = first_reject_mib
        res_gz["use_gzip"] = True
        size_probes.append(res_gz)
        print(f"  gzip {first_reject_mib} MiB (raw={res_gz.get('raw_bytes')} B, wire={res_gz.get('wire_bytes')} B): HTTP {res_gz.get('status')} body={res_gz.get('body')!r}", flush=True)

    out["size_probes"] = size_probes

    # 5. Multi-attribute bypass of 2048B truncation (test Managed Tempo max_bytes_per_trace)
    # 1500 attrs * 2000 B = ~3 MB vs 3000 attrs * 2000 B = ~6 MB (only 2 spans, gzipped wire size < 20 KB!)
    print("=== 5. Multi-attribute trace size limit probe ===", flush=True)
    multi_probes = []
    for label, nattrs in [("multi_3m", 1500), ("multi_6m", 3000)]:
        attrs = {f"a_{i:04d}": {"__repeat__": "z", "count": 2000} for i in range(nattrs)}
        attrs["gen_ai.usage.input_tokens"] = 777
        res = send_raw_otlp_trace(f"gc-{RUN_ID}-{label}", label, attrs, use_gzip=True)
        res["label"] = label
        multi_probes.append(res)
        print(f"  {label} (raw={res.get('raw_bytes')} B, wire={res.get('wire_bytes')} B): HTTP {res.get('status')} body={res.get('body')!r}", flush=True)
    out["multi_probes"] = multi_probes

    # 6. Real instrumentation large-payload cases (PROTOCOL.md #4: text_8m Simple/Batch + batch_10x250k Batch, OpenInference)
    print("=== 6. Real instrumentation payload cases ===", flush=True)
    srv = mock_anthropic.serve(gc_common.PORT_PAYLOAD)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    payload_runs = []
    for case_id, use_batch, slug in [
        ("payload/text_8m", False, "pay-oinf-8m-simple"),
        ("payload/text_8m", True, "pay-oinf-8m-batch"),
        ("payload/batch_10x250k", True, "pay-oinf-10x250k-batch"),
    ]:
        svc = f"gc-{RUN_ID}-{slug}"
        cmd = [
            VENV_OINF, os.path.join(HERE, "run_one.py"),
            "payload", "openinference", case_id, f"http://127.0.0.1:{gc_common.PORT_PAYLOAD}", svc,
        ]
        if use_batch:
            cmd.append("--batch")
        p = subprocess.run(cmd, capture_output=True, text=True)
        entry = {"slug": slug, "service_name": svc, "case_id": case_id, "batch": use_batch,
                 "rc": p.returncode, "stderr": p.stderr.strip()[-1500:]}
        if p.returncode == 0 and p.stdout.strip():
            entry["run"] = json.loads(p.stdout.strip().splitlines()[-1])
        payload_runs.append(entry)
        print(f"  {slug}: rc={p.returncode}, sent={len(entry.get('run',{}).get('sent_spans',[]))}, "
              f"flush={entry.get('run',{}).get('flush_trace_ok')}, elapsed={entry.get('run',{}).get('elapsed_s')}s, "
              f"stderr_tail={entry['stderr'][-250:]!r}", flush=True)
    srv.shutdown()
    out["payload_runs"] = payload_runs

    # Wait for Tempo ingestion and read everything back
    print("Waiting 20s for Grafana Cloud Tempo ingestion...", flush=True)
    time.sleep(20)

    # Read back keyprobe
    st_k, spans_k = gc_common.wait_for_trace(uids["tempo"], r_keys["trace_id"], timeout=30)
    out["key_probe"] = {
        "send": r_keys,
        "read_status": st_k,
        "stored_keys": sorted(spans_k[0]["attributes"].keys()) if (st_k == 200 and isinstance(spans_k, list) and spans_k) else None,
        "dropped_keys": sorted(set(key_probe_attrs.keys()) - set(spans_k[0]["attributes"].keys())) if (st_k == 200 and isinstance(spans_k, list) and spans_k) else None,
    }
    print("KEY PROBE stored:", out["key_probe"]["stored_keys"], flush=True)
    print("KEY PROBE dropped:", out["key_probe"]["dropped_keys"], flush=True)

    # Read back utf8probe (BOTH JSON and raw Protobuf!)
    st_u, spans_u = gc_common.wait_for_trace(uids["tempo"], r_utf8["trace_id"], timeout=30)
    utf8_json_analysis = {}
    if st_u == 200 and isinstance(spans_u, list) and spans_u:
        for k, v in spans_u[0]["attributes"].items():
            if isinstance(v, str):
                utf8_json_analysis[k] = {
                    "char_len": len(v),
                    "utf8_bytes": len(v.encode("utf-8")),
                    "replacement_chars": v.count("\ufffd"),
                    "tail": v[-20:],
                }
    # Raw protobuf check
    pb_st, pb_raw, _ = gc_common.grafana_get_raw(
        f"/api/datasources/proxy/uid/{uids['tempo']}/api/v2/traces/{r_utf8['trace_id']}",
        accept="application/protobuf",
    )
    utf8_pb_analysis = {"http_status": pb_st, "pb_bytes": len(pb_raw)}
    if pb_st == 200:
        # Inspect raw protobuf wire bytes for string values
        pb_check_script = """
import json, sys
from google.protobuf.internal.decoder import _DecodeVarint32
data = sys.stdin.buffer.read()
# Search for attribute keys inside raw protobuf bytes
keys = ["s_2048", "s_2049", "s_5000", "zh_cut_2bytes", "zh_cut_1byte", "zh_exact", "emoji_cut_3bytes"]
res = {}
for k in keys:
    kb = k.encode("utf-8")
    idx = data.find(kb)
    if idx == -1:
        res[k] = {"found": False}
        continue
    # Next field in KeyValue is field 2 (value: AnyValue), wire type 2 (0x12), then inside AnyValue field 1 (string_value), wire type 2 (0x0a)
    pos = idx + len(kb)
    if pos < len(data) and data[pos] == 0x12:
        val_len, pos2 = _DecodeVarint32(data, pos + 1)
        any_bytes = data[pos2:pos2 + val_len]
        if any_bytes and any_bytes[0] == 0x0a:
            str_len, spos = _DecodeVarint32(any_bytes, 1)
            raw_str = any_bytes[spos:spos + str_len]
            try:
                raw_str.decode("utf-8")
                valid, err = True, None
            except UnicodeDecodeError as e:
                valid, err = False, str(e)
            res[k] = {
                "found": True,
                "raw_byte_len": len(raw_str),
                "utf8_valid": valid,
                "decode_error": err,
                "tail_hex": raw_str[-8:].hex(),
            }
        else:
            res[k] = {"found": True, "note": "not string_value"}
    else:
        res[k] = {"found": True, "note": f"unexpected next byte {data[pos:pos+4].hex()}"}
print(json.dumps(res))
"""
        p_pb = subprocess.run([VENV_OINF, "-c", pb_check_script], input=pb_raw, capture_output=True)
        if p_pb.returncode == 0:
            utf8_pb_analysis["fields"] = json.loads(p_pb.stdout.decode())
        else:
            utf8_pb_analysis["err"] = p_pb.stderr.decode()[-400:]
    out["utf8_probe"] = {"send": r_utf8, "json_analysis": utf8_json_analysis, "protobuf_analysis": utf8_pb_analysis}
    print("UTF8 JSON:", json.dumps(utf8_json_analysis, ensure_ascii=False), flush=True)
    print("UTF8 PB:", json.dumps(utf8_pb_analysis, ensure_ascii=False), flush=True)

    # Read back size_probes that returned HTTP 200
    for sp in size_probes:
        if sp.get("status") == 200:
            st, spans = gc_common.wait_for_trace(uids["tempo"], sp["trace_id"], timeout=25)
            sp["tempo_read_status"] = st
            sp["tempo_stored_spans"] = len(spans) if (st == 200 and isinstance(spans, list)) else 0
            if st == 200 and isinstance(spans, list) and spans:
                sp["stored_big_attr_bytes"] = len(str(spans[0]["attributes"].get("big_attr", "")).encode("utf-8"))
            print(f"  READ size {sp['target_mib']} MiB (gz={sp.get('use_gzip', False)}): status={st}, stored={sp['tempo_stored_spans']}, big_attr_len={sp.get('stored_big_attr_bytes')}", flush=True)

    # Read back multi_probes
    for mp in multi_probes:
        if mp.get("status") == 200:
            st, spans = gc_common.wait_for_trace(uids["tempo"], mp["trace_id"], timeout=25)
            mp["tempo_read_status"] = st
            mp["tempo_stored_spans"] = len(spans) if (st == 200 and isinstance(spans, list)) else 0
            print(f"  READ {mp['label']}: status={st}, stored={mp['tempo_stored_spans']}", flush=True)

    # Read back payload_runs
    for pr in payload_runs:
        if "run" not in pr:
            continue
        tids = sorted({s["trace_id"] for s in pr["run"]["sent_spans"]})
        found = 0
        stored_details = []
        for tid in tids:
            st, spans = gc_common.wait_for_trace(uids["tempo"], tid, timeout=15)
            if st == 200 and isinstance(spans, list) and spans:
                found += len(spans)
                max_len = max((len(str(v).encode("utf-8")) for v in spans[0]["attributes"].values()), default=0)
                stored_details.append({"trace_id": tid, "stored": len(spans), "max_attr_bytes": max_len})
            else:
                stored_details.append({"trace_id": tid, "stored": 0, "status": st})
        pr["tempo_stored_total"] = found
        pr["tempo_details"] = stored_details
        print(f"  READ {pr['slug']}: sent={len(pr['run']['sent_spans'])}, stored={found}", flush=True)

    out_path = os.path.join(HERE, "raw_limits_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"Saved {out_path}", flush=True)


if __name__ == "__main__":
    main()
