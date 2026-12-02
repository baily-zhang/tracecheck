"""Targeted low-volume probes against Dash0 (us-east-1):
1. Price table extraction & cache/reasoning/exclusive-input semantics
2. Attribute precedence & client-supplied cost handling
3. Attribute count limit (documented: 32 attrs/span)
4. String attribute truncation (documented: 128 KiB + '(dash0_truncated)') & UTF-8 safety
5. OTLP/gRPC (:4317) ingestion & cost enrichment verification
"""

import json
import os
import subprocess
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import dash0_common

RUN_ID = time.strftime("%m%d%H%M%S")
VENV_PY = "/tmp/ind-dash0-openllmetry-venv/bin/python"


def make_attr(k: str, v):
    if isinstance(v, bool):
        return {"key": k, "value": {"boolValue": v}}
    if isinstance(v, int):
        return {"key": k, "value": {"intValue": str(v)}}
    if isinstance(v, float):
        return {"key": k, "value": {"doubleValue": v}}
    return {"key": k, "value": {"stringValue": str(v)}}


def send_span(svc: str, name: str, attrs: list[tuple[str, object]], scope_name: str = "tracecheck.probe"):
    tid = uuid.uuid4().hex
    sid = uuid.uuid4().hex[:16]
    now_ns = time.time_ns()
    payload = {
        "resourceSpans": [{
            "resource": {"attributes": [
                make_attr("service.name", svc),
                make_attr("deployment.environment.name", "tracecheck"),
            ]},
            "scopeSpans": [{
                "scope": {"name": scope_name, "version": "0.1"},
                "spans": [{
                    "traceId": tid,
                    "spanId": sid,
                    "name": name,
                    "kind": 3,
                    "startTimeUnixNano": str(now_ns - 200_000_000),
                    "endTimeUnixNano": str(now_ns),
                    "attributes": [make_attr(k, v) for k, v in attrs],
                    "status": {"code": 1},
                }]
            }]
        }]
    }
    st, body, hdrs = dash0_common.post_otlp_json_traces(payload)
    return {"service_name": svc, "trace_id": tid, "span_id": sid, "http_status": st, "http_body": body[:300]}


def run_grpc_probe(svc: str) -> dict:
    """Send 1 span via OTLP/gRPC (:4317) using the openllmetry venv (which has grpcio)."""
    code = r"""
import json, sys, time
sys.path.insert(0, sys.argv[1])
import dash0_common
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

svc = sys.argv[2]
secrets = dash0_common.load_secrets()
ep = dash0_common.endpoints(secrets)
hdrs = (
    ("authorization", f"Bearer {secrets['DASH0_AUTH_TOKEN']}"),
    ("dash0-dataset", ep["dataset"]),
)
tp = TracerProvider(resource=Resource.create({"service.name": svc, "deployment.environment.name": "tracecheck"}))
exp = OTLPSpanExporter(endpoint=ep["otlp_grpc_host"], headers=hdrs, insecure=False, timeout=20)
tp.add_span_processor(SimpleSpanProcessor(exp))
tracer = tp.get_tracer("tracecheck.grpc")
with tracer.start_as_current_span("chat gpt-5") as sp:
    sp.set_attribute("gen_ai.operation.name", "chat")
    sp.set_attribute("gen_ai.provider.name", "openai")
    sp.set_attribute("gen_ai.request.model", "gpt-5")
    sp.set_attribute("gen_ai.response.model", "gpt-5")
    sp.set_attribute("gen_ai.usage.input_tokens", 2006)
    sp.set_attribute("gen_ai.usage.output_tokens", 300)
    sp.set_attribute("gen_ai.usage.cache_read.input_tokens", 1920)
ok = tp.force_flush(timeout_millis=20000)
tp.shutdown()
print(json.dumps({"flush_ok": ok}))
"""
    p = subprocess.run([VENV_PY, "-c", code, HERE, svc], capture_output=True, text=True)
    return {
        "service_name": svc,
        "rc": p.returncode,
        "stdout": p.stdout.strip()[-400:],
        "stderr": p.stderr.strip()[-600:],
    }


def main():
    sent = []

    def add(slug: str, attrs: list[tuple[str, object]], span_name: str = "probe"):
        svc = f"tc-d0p-{RUN_ID}-{slug}"
        res = send_span(svc, span_name, attrs)
        res["slug"] = slug
        res["sent_attr_count"] = len(attrs)
        sent.append(res)
        print(f"SENT {slug}: http={res['http_status']} attrs={len(attrs)} body={res['http_body'][:80]}", flush=True)

    # --- 1. Price table extraction (1M tokens per dimension) ---
    base_anth = [("gen_ai.operation.name", "chat"), ("gen_ai.provider.name", "anthropic")]
    for mslug, model in [
        ("sonnet45", "claude-sonnet-4-5"),
        ("opus45", "claude-opus-4-5"),
        ("haiku45", "claude-haiku-4-5"),
        ("opus55", "claude-opus-5-5"),
        ("sonnet55", "claude-sonnet-5-5"),
    ]:
        add(f"px-{mslug}-in", base_anth + [("gen_ai.request.model", model), ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0)])
        add(f"px-{mslug}-out", base_anth + [("gen_ai.request.model", model), ("gen_ai.usage.input_tokens", 0), ("gen_ai.usage.output_tokens", 1_000_000)])

    # Anthropic cache keys on sonnet-4-5 (1M tokens each)
    m = "claude-sonnet-4-5"
    add("px-sonnet45-cr", base_anth + [("gen_ai.request.model", m), ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.cache_read.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0)])
    add("px-sonnet45-cw-spec", base_anth + [("gen_ai.request.model", m), ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.cache_write.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0)])
    add("px-sonnet45-cw-ollm", base_anth + [("gen_ai.request.model", m), ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.cache_creation.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0)])
    add("px-sonnet45-cw-old", base_anth + [("gen_ai.request.model", m), ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.cache_creation_input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0)])
    add("px-sonnet45-cw-both", base_anth + [("gen_ai.request.model", m), ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.cache_write.input_tokens", 1_000_000), ("gen_ai.usage.cache_creation.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0)])

    # OpenLIT-style exclusive input_tokens < cache_read + cache_creation (bug #18 interaction)
    add("openlit-excl-cr", base_anth + [
        ("gen_ai.request.model", m),
        ("gen_ai.usage.input_tokens", 41),
        ("gen_ai.usage.cache_read.input_tokens", 1900),
        ("gen_ai.usage.cache_creation.input_tokens", 13),
        ("gen_ai.usage.output_tokens", 123),
    ])
    add("openlit-excl-cw", base_anth + [
        ("gen_ai.request.model", m),
        ("gen_ai.usage.input_tokens", 37),
        ("gen_ai.usage.cache_creation.input_tokens", 1900),
        ("gen_ai.usage.output_tokens", 111),
    ])

    # OpenAI & Gemini reasoning probes (spec vs non-spec, inclusive vs exclusive)
    add("oai-reas-spec", [
        ("gen_ai.operation.name", "chat"), ("gen_ai.provider.name", "openai"), ("gen_ai.request.model", "gpt-5"),
        ("gen_ai.usage.input_tokens", 120), ("gen_ai.usage.output_tokens", 900), ("gen_ai.usage.reasoning.output_tokens", 640),
    ])
    add("oai-reas-nonspec", [
        ("gen_ai.operation.name", "chat"), ("gen_ai.provider.name", "openai"), ("gen_ai.request.model", "gpt-5"),
        ("gen_ai.usage.input_tokens", 120), ("gen_ai.usage.output_tokens", 900), ("gen_ai.usage.reasoning_tokens", 640),
    ])
    add("gem-reas-excl", [
        ("gen_ai.operation.name", "generate_content"), ("gen_ai.provider.name", "gcp.gen_ai"), ("gen_ai.request.model", "gemini-2.5-pro"),
        ("gen_ai.usage.input_tokens", 120), ("gen_ai.usage.output_tokens", 260), ("gen_ai.usage.reasoning.output_tokens", 640),
    ])
    add("gem-reas-incl", [
        ("gen_ai.operation.name", "generate_content"), ("gen_ai.provider.name", "gcp.gen_ai"), ("gen_ai.request.model", "gemini-2.5-pro"),
        ("gen_ai.usage.input_tokens", 120), ("gen_ai.usage.output_tokens", 900), ("gen_ai.usage.reasoning.output_tokens", 640),
    ])

    # --- 2. Attribute precedence & client-supplied cost ---
    add("prec-req-vs-resp-model", [
        ("gen_ai.operation.name", "chat"), ("gen_ai.provider.name", "anthropic"),
        ("gen_ai.request.model", "claude-haiku-4-5"), ("gen_ai.response.model", "claude-sonnet-4-5"),
        ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0),
    ])
    add("prec-no-op-name", [
        ("gen_ai.provider.name", "openai"), ("gen_ai.request.model", "gpt-5"),
        ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0),
    ])
    add("prec-client-cost", [
        ("gen_ai.operation.name", "chat"), ("gen_ai.provider.name", "openai"), ("gen_ai.request.model", "gpt-5"),
        ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0),
        ("gen_ai.usage.cost", 99.99), ("dash0.gen_ai.usage.cost", 88.88),
    ])
    add("prec-legacy-system", [
        ("gen_ai.operation.name", "chat"), ("gen_ai.system", "openai"), ("gen_ai.request.model", "gpt-5"),
        ("gen_ai.usage.input_tokens", 1_000_000), ("gen_ai.usage.output_tokens", 0),
    ])

    # --- 3. Attribute count limit probes (docs claim max 32 attrs/span) ---
    for n_pad in (30, 35, 50, 100, 140):
        # Put gen_ai.* at the END after n_pad filler attributes
        pad = [(f"custom.pad.{i:03d}", f"v{i}") for i in range(n_pad)]
        genai = [
            ("gen_ai.operation.name", "chat"),
            ("gen_ai.provider.name", "openai"),
            ("gen_ai.request.model", "gpt-5"),
            ("gen_ai.usage.input_tokens", 1000),
            ("gen_ai.usage.output_tokens", 100),
        ]
        add(f"attrcap-{n_pad}pad-end", pad + genai)

    # --- 4. 128 KiB string attribute truncation & UTF-8 boundary probe ---
    zh_3b = "中" * 48000  # 144,000 bytes (3 bytes/char; 131072 % 3 == 2)
    emoji_4b = "a" + ("😀" * 35000)  # 140,001 bytes (4 bytes/char; misaligned at 131072)
    json_big = json.dumps({"text": "x" * 140000})
    add("trunc-128k-ascii", [
        ("s_128k_exact", "a" * 131072),
        ("s_128k_plus1", "a" * 131073),
        ("s_140k_ascii", "a" * 143360),
    ])
    add("trunc-128k-utf8", [
        ("s_140k_json", json_big),
        ("s_140k_zh", zh_3b),
        ("s_140k_emoji", emoji_4b),
    ])

    # --- 5. OTLP/gRPC (:4317) probe ---
    grpc_svc = f"tc-d0p-{RUN_ID}-grpc-oai"
    grpc_res = run_grpc_probe(grpc_svc)
    print(f"SENT grpc-oai: rc={grpc_res['rc']} stdout={grpc_res['stdout']} stderr={grpc_res['stderr'][:200]}", flush=True)

    print(f"Sent {len(sent)} HTTP probe spans + 1 gRPC probe span. Waiting 25s for Dash0 ingestion...", flush=True)
    time.sleep(25)

    # Read back all HTTP probes
    probe_results = []
    for item in sent:
        svc = item["service_name"]
        st, spans = dash0_common.wait_for_service_spans(svc, expected_min=1, timeout=20)
        summary_spans = []
        for sp in spans:
            attrs = sp["attributes"]
            # Summarize large string values safely
            str_checks = {}
            for k, v in attrs.items():
                if k.startswith("s_") and isinstance(v, str):
                    b = v.encode("utf-8")
                    has_fffd = "\ufffd" in v
                    valid_json = None
                    if k.endswith("_json"):
                        try:
                            json.loads(v)
                            valid_json = True
                        except json.JSONDecodeError:
                            valid_json = False
                    str_checks[k] = {
                        "char_len": len(v),
                        "utf8_bytes": len(b),
                        "ends_with_marker": v.endswith("(dash0_truncated)"),
                        "tail_30": v[-30:],
                        "has_fffd": has_fffd,
                        "valid_json": valid_json,
                    }
            genai_attrs = {
                k: v for k, v in attrs.items()
                if k.startswith(("gen_ai.", "dash0.gen_ai.", "anthropic."))
            }
            custom_count = sum(1 for k in attrs if k.startswith("custom.pad."))
            summary_spans.append({
                "stored_attr_count": len(attrs),
                "custom_pad_kept": custom_count,
                "dropped_attributes_count": sp["dropped_attributes_count"],
                "dash0_cost": attrs.get("dash0.gen_ai.usage.cost"),
                "genai_attrs": genai_attrs,
                "str_checks": str_checks,
            })
        rec = {**item, "readback_status": st, "stored_count": len(spans), "spans": summary_spans}
        probe_results.append(rec)
        c0 = summary_spans[0]["dash0_cost"] if summary_spans else None
        a0 = summary_spans[0]["stored_attr_count"] if summary_spans else None
        d0 = summary_spans[0]["dropped_attributes_count"] if summary_spans else None
        print(f"READ {item['slug']}: stored={len(spans)} cost={c0} attrs={a0} drop={d0}", flush=True)

    # Read back gRPC probe
    gst, gspans = dash0_common.wait_for_service_spans(grpc_svc, expected_min=1, timeout=20)
    grpc_readback = {
        **grpc_res,
        "readback_status": gst,
        "stored_count": len(gspans),
        "spans": [
            {
                "name": sp["name"],
                "scope": sp["scope"],
                "dash0_cost": sp["attributes"].get("dash0.gen_ai.usage.cost"),
                "genai_attrs": {k: v for k, v in sp["attributes"].items() if k.startswith(("gen_ai.", "dash0.gen_ai."))},
            }
            for sp in gspans
        ],
    }
    print(f"READ grpc-oai: stored={len(gspans)} spans={grpc_readback['spans']}", flush=True)

    out_path = os.path.join(HERE, "raw_probes_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({
            "run_id": RUN_ID,
            "total_probe_spans_sent": len(sent) + 1,
            "http_probes": probe_results,
            "grpc_probe": grpc_readback,
        }, f, indent=2)
    print(f"Saved {out_path}", flush=True)


if __name__ == "__main__":
    main()
