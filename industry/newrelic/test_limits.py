"""Probe New Relic OTLP limits: attribute length (chars vs bytes vs UTF-16), UTF-8 safety,
key length, attribute count, GenAI key preservation, OTLP/gRPC, and OTLP/HTTP payload size.
"""

import gzip
import json
import os
import secrets as pysecrets
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import nr_common

from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.trace.v1.trace_pb2 import ResourceSpans, ScopeSpans, Span

RUN_ID = time.strftime("%m%d%H%M%S")


def make_kv(k: str, v) -> KeyValue:
    if isinstance(v, bool):
        return KeyValue(key=k, value=AnyValue(bool_value=v))
    if isinstance(v, int):
        return KeyValue(key=k, value=AnyValue(int_value=v))
    return KeyValue(key=k, value=AnyValue(string_value=str(v)))


def send_raw_otlp(svc: str, span_name: str, attrs: list[tuple[str, object]], use_gzip: bool = False,
                  url: str = nr_common.OTLP_HTTP_4318_TRACES_URL) -> dict:
    now_ns = time.time_ns()
    tid = pysecrets.token_bytes(16)
    sid = pysecrets.token_bytes(8)
    req_pb = ExportTraceServiceRequest(
        resource_spans=[ResourceSpans(
            resource={"attributes": [make_kv("service.name", svc)]},
            scope_spans=[ScopeSpans(
                scope={"name": "nr-limit-probe"},
                spans=[Span(
                    trace_id=tid,
                    span_id=sid,
                    name=span_name,
                    kind=1,  # INTERNAL
                    start_time_unix_nano=now_ns - 10_000_000,
                    end_time_unix_nano=now_ns,
                    attributes=[make_kv(k, v) for k, v in attrs],
                )],
            )],
        )]
    )
    raw = req_pb.SerializeToString()
    body = gzip.compress(raw) if use_gzip else raw
    hdrs = nr_common.otlp_headers()
    hdrs["Content-Type"] = "application/x-protobuf"
    if use_gzip:
        hdrs["Content-Encoding"] = "gzip"
    req = urllib.request.Request(url, data=body, headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            rbody = resp.read()
            return {
                "service_name": svc,
                "span_name": span_name,
                "trace_id": tid.hex(),
                "raw_bytes": len(raw),
                "wire_bytes": len(body),
                "gzip": use_gzip,
                "http_status": resp.status,
                "resp_body": rbody.decode("utf-8", errors="replace")[:400],
                "nr_rate_limited": resp.headers.get("nr-rate-limited"),
            }
    except urllib.error.HTTPError as e:
        rbody = e.read().decode("utf-8", errors="replace")
        return {
            "service_name": svc,
            "span_name": span_name,
            "trace_id": tid.hex(),
            "raw_bytes": len(raw),
            "wire_bytes": len(body),
            "gzip": use_gzip,
            "http_status": e.code,
            "resp_body": rbody[:600],
        }
    except Exception as e:
        return {
            "service_name": svc,
            "span_name": span_name,
            "trace_id": tid.hex(),
            "raw_bytes": len(raw),
            "wire_bytes": len(body),
            "gzip": use_gzip,
            "http_status": None,
            "exception": f"{type(e).__name__}: {e}",
        }


def test_grpc_endpoint(endpoint: str, svc: str) -> dict:
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    import io, logging

    log_buf = io.StringIO()
    handler = logging.StreamHandler(log_buf)
    root_logger = logging.getLogger("opentelemetry")
    root_logger.addHandler(handler)
    old_level = root_logger.level
    root_logger.setLevel(logging.WARNING)
    try:
        tp = TracerProvider(resource=Resource.create({"service.name": svc}))
        hdrs = tuple(nr_common.otlp_headers().items())
        exp = OTLPSpanExporter(endpoint=endpoint, headers=hdrs, insecure=False, timeout=15)
        tp.add_span_processor(SimpleSpanProcessor(exp))
        tr = tp.get_tracer("grpc-probe")
        with tr.start_as_current_span("grpc-op") as sp:
            sp.set_attribute("grpc.endpoint", endpoint)
        ok = tp.force_flush(15000)
        tp.shutdown()
        return {
            "endpoint": endpoint,
            "service_name": svc,
            "flush_ok": ok,
            "otel_warnings": log_buf.getvalue()[:600],
        }
    except Exception as e:
        return {
            "endpoint": endpoint,
            "service_name": svc,
            "exception": f"{type(e).__name__}: {e}",
            "otel_warnings": log_buf.getvalue()[:600],
        }
    finally:
        root_logger.removeHandler(handler)
        root_logger.setLevel(old_level)


def main():
    sent = {}

    # 1. Attribute length & UTF-8 / UTF-16 boundary probe
    attrlen_svc = f"nr-lim-{RUN_ID}-attrlen"
    attrlen_attrs = [
        ("ascii_4094", "A" * 4094),
        ("ascii_4095", "A" * 4095),
        ("ascii_4096", "A" * 4096),
        ("ascii_5000", "A" * 5000),
        ("zh_1365", "中" * 1365),          # 1365 chars, 4095 UTF-8 bytes
        ("zh_1366", "中" * 1366),          # 1366 chars, 4098 UTF-8 bytes
        ("zh_4095", "中" * 4095),          # 4095 chars, 12285 UTF-8 bytes
        ("zh_4096", "中" * 4096),          # 4096 chars, 12288 UTF-8 bytes
        ("zh_off1", "a" + "中" * 1366),    # 1367 chars, 4099 UTF-8 bytes
        ("zh_off2", "aa" + "中" * 1366),   # 1368 chars, 4100 UTF-8 bytes
        ("emoji_1024", "😀" * 1024),       # 1024 chars, 2048 UTF-16 units, 4096 UTF-8 bytes
        ("emoji_2048", "😀" * 2048),       # 2048 chars, 4096 UTF-16 units, 8192 UTF-8 bytes
        ("emoji_4096", "😀" * 4096),       # 4096 chars, 8192 UTF-16 units, 16384 UTF-8 bytes
        ("json_5000", json.dumps({"role": "user", "text": "x" * 5000})),
    ]
    sent["attrlen"] = send_raw_otlp(attrlen_svc, "attrlen-probe", attrlen_attrs)
    print("attrlen:", sent["attrlen"]["http_status"], sent["attrlen"]["raw_bytes"], flush=True)

    # 2. GenAI content key preservation probe (14 content keys + 1 token attr = 15 attributes)
    keyprobe_svc = f"nr-lim-{RUN_ID}-keyprobe"
    keyprobe_attrs = [
        ("gen_ai.input.messages", "0123456789abcdef"),
        ("gen_ai.output.messages", "0123456789abcdef"),
        ("gen_ai.system_instructions", "0123456789abcdef"),
        ("gen_ai.tool.definitions", "0123456789abcdef"),
        ("gen_ai.prompt", "0123456789abcdef"),
        ("gen_ai.completion", "0123456789abcdef"),
        ("gen_ai.prompt.0.content", "0123456789abcdef"),
        ("gen_ai.completion.0.content", "0123456789abcdef"),
        ("gen_ai.content.prompt", "0123456789abcdef"),
        ("gen_ai.content.completion", "0123456789abcdef"),
        ("gen_ai.custom.keep", "0123456789abcdef"),
        ("gen_ai.usage.input_tokens", 123),
        ("input.value", "0123456789abcdef"),
        ("output.value", "0123456789abcdef"),
        ("llm.input_messages.0.message.content", "0123456789abcdef"),
    ]
    sent["keyprobe"] = send_raw_otlp(keyprobe_svc, "keyprobe", keyprobe_attrs)
    print("keyprobe:", sent["keyprobe"]["http_status"], flush=True)

    # 3. Attribute key length probe (254, 255, 256, 300 chars)
    keylen_svc = f"nr-lim-{RUN_ID}-keylen"
    keylen_attrs = [
        ("k254_" + "x" * (254 - 5), "v254"),
        ("k255_" + "x" * (255 - 5), "v255"),
        ("k256_" + "x" * (256 - 5), "v256"),
        ("k300_" + "x" * (300 - 5), "v300"),
    ]
    sent["keylen"] = send_raw_otlp(keylen_svc, "keylen-probe", keylen_attrs)
    print("keylen:", sent["keylen"]["http_status"], flush=True)

    # 4. Attribute count limit probe (140 attrs + token attr at end)
    attrcnt_svc = f"nr-lim-{RUN_ID}-attrcnt"
    attrcnt_attrs = [(f"a_{i:03d}", i) for i in range(140)] + [("gen_ai.usage.input_tokens", 777)]
    sent["attrcnt"] = send_raw_otlp(attrcnt_svc, "attrcnt-probe", attrcnt_attrs)
    print("attrcnt:", sent["attrcnt"]["http_status"], flush=True)

    # 5. OTLP/gRPC probes (:4317 and :443)
    sent["grpc_4317"] = test_grpc_endpoint(nr_common.OTLP_GRPC_ENDPOINT, f"nr-lim-{RUN_ID}-grpc4317")
    print("grpc_4317:", sent["grpc_4317"], flush=True)
    sent["grpc_443"] = test_grpc_endpoint(nr_common.OTLP_GRPC_443_ENDPOINT, f"nr-lim-{RUN_ID}-grpc443")
    print("grpc_443:", sent["grpc_443"], flush=True)

    # 6. OTLP/HTTP payload size probes (around documented 1 MB limit, raw vs gzip)
    # Use multi-attribute spans or single-attribute spans of specific sizes
    payload_specs = [
        ("http_raw_500k", 500_000, False),
        ("http_raw_950k", 950_000, False),
        ("http_raw_1050k", 1_050_000, False),
        ("http_gzip_1500k", 1_500_000, True),
        ("http_gzip_5000k", 5_000_000, True),
    ]
    sent["payloads"] = {}
    for label, sz, use_gz in payload_specs:
        svc = f"nr-lim-{RUN_ID}-{label}"
        # Use single large attribute so wire size is tiny under gzip and exact under raw
        res = send_raw_otlp(svc, label, [("big_blob", "B" * sz), ("gen_ai.usage.input_tokens", 42)], use_gzip=use_gz)
        sent["payloads"][label] = res
        print(f"payload {label}: raw={res['raw_bytes']} wire={res['wire_bytes']} status={res.get('http_status')} body={res.get('resp_body', '')[:120]}", flush=True)

    print("Waiting 45s for New Relic ingestion of limit probes...", flush=True)
    time.sleep(45)

    # Read back all limit spans
    nrql = f"FROM Span SELECT * WHERE service.name LIKE 'nr-lim-{RUN_ID}-%' SINCE 1 hour ago LIMIT MAX"
    st, rows, err = nr_common.wait_for_nrql(nrql, min_rows=5, timeout=45, poll_interval=5.0)
    print(f"Limit readback: st={st}, rows={len(rows)}, err={err}", flush=True)

    by_svc = {}
    for row in rows:
        clean = nr_common.sanitize_record(row)
        by_svc.setdefault(clean.get("service.name", "UNKNOWN"), []).append(clean)

    # Analyze attrlen
    attrlen_report = {}
    if attrlen_svc in by_svc:
        sp = by_svc[attrlen_svc][0]
        for k, orig in attrlen_attrs:
            got = sp.get(k)
            if isinstance(got, str):
                attrlen_report[k] = {
                    "chars": len(got),
                    "utf16_units": len(got.encode("utf-16-le")) // 2,
                    "utf8_bytes": len(got.encode("utf-8")),
                    "has_fffd": "\ufffd" in got,
                    "tail": repr(got[-8:]),
                    "last_ord": hex(ord(got[-1])) if got else None,
                }
                if k == "json_5000":
                    try:
                        json.loads(got)
                        attrlen_report[k]["valid_json"] = True
                    except json.JSONDecodeError:
                        attrlen_report[k]["valid_json"] = False
            else:
                attrlen_report[k] = {"got": got}

    # Analyze keyprobe
    keyprobe_report = {}
    if keyprobe_svc in by_svc:
        sp = by_svc[keyprobe_svc][0]
        present = [k for k, _ in keyprobe_attrs if k in sp]
        dropped = [k for k, _ in keyprobe_attrs if k not in sp]
        keyprobe_report = {"present_count": len(present), "present": present, "dropped": dropped}

    # Analyze keylen
    keylen_report = {}
    if keylen_svc in by_svc:
        sp = by_svc[keylen_svc][0]
        matched = {k: v for k, v in sp.items() if k.startswith("k25") or k.startswith("k30")}
        keylen_report = {k: {"len": len(k), "val": v} for k, v in matched.items()}

    # Analyze attrcnt
    attrcnt_report = {}
    if attrcnt_svc in by_svc:
        sp = by_svc[attrcnt_svc][0]
        a_keys = sorted(k for k in sp if k.startswith("a_"))
        attrcnt_report = {
            "total_keys": len(sp),
            "a_keys_stored": len(a_keys),
            "a_first5": a_keys[:5],
            "a_last5": a_keys[-5:],
            "gen_ai_input_tokens": sp.get("gen_ai.usage.input_tokens"),
            "non_a_keys": sorted(k for k in sp if not k.startswith("a_")),
        }

    # Analyze grpc & payloads presence
    presence = {}
    for tag, svc in [
        ("grpc4317", f"nr-lim-{RUN_ID}-grpc4317"),
        ("grpc443", f"nr-lim-{RUN_ID}-grpc443"),
    ] + [(label, f"nr-lim-{RUN_ID}-{label}") for label, _, _ in payload_specs]:
        sps = by_svc.get(svc, [])
        item = {"stored_spans": len(sps)}
        if sps:
            sp = sps[0]
            if "big_blob" in sp:
                item["big_blob_chars"] = len(str(sp["big_blob"]))
            item["gen_ai_input_tokens"] = sp.get("gen_ai.usage.input_tokens")
        presence[tag] = item

    # Check NrIntegrationError
    _, int_errs, _ = nr_common.nerdgraph_nrql("FROM NrIntegrationError SELECT * SINCE 1 hour ago LIMIT 100")
    clean_errs = [nr_common.sanitize_record(x) for x in (int_errs or [])]

    out = {
        "run_id": RUN_ID,
        "sent": sent,
        "attrlen_report": attrlen_report,
        "keyprobe_report": keyprobe_report,
        "keylen_report": keylen_report,
        "attrcnt_report": attrcnt_report,
        "presence": presence,
        "integration_errors": clean_errs,
    }
    out_path = os.path.join(HERE, "raw_limits_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"Saved {out_path}", flush=True)
    print("attrlen_report:", json.dumps(attrlen_report, indent=2, ensure_ascii=False))
    print("keyprobe_report:", json.dumps(keyprobe_report, indent=2))
    print("keylen_report:", json.dumps(keylen_report, indent=2))
    print("attrcnt_report:", json.dumps(attrcnt_report, indent=2))
    print("presence:", json.dumps(presence, indent=2))
    print("integration_errors count:", len(clean_errs))


if __name__ == "__main__":
    main()
