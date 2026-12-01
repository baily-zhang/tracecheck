"""Test Grafana Tempo #8467: UTF-8 multi-byte truncation (Chinese prompts & emoji)
both BEFORE block flush (live-store) and AFTER block flush (completed Parquet block).

Checks:
  1. Synthetic OTLP/HTTP spans with Chinese & emoji attributes > 2048 bytes:
     - zh_cut_2bytes: "中" * 1000 (2048 % 3 == 2 -> cuts after 2/3 bytes of '中': 0xE4 0xB8)
     - zh_cut_1byte:  "a" + "中" * 1000 (2047 % 3 == 1 -> cuts after 1/3 bytes of '中': 0xE4)
     - zh_exact:      "ab" + "中" * 1000 (2046 % 3 == 0 -> exact rune boundary control)
     - emoji_cut_3b:  "a" + "😀" * 600 (2047 % 4 == 3 -> cuts after 3/4 bytes of '😀')
  2. Real LLM instrumentation calls (Anthropic OpenLLMetry & OpenInference) with a
     4 KB Chinese prompt against mock_anthropic.
  3. Reads back via /api/traces/{id} (JSON), /api/v2/traces/{id} (JSON & protobuf),
     and TraceQL /api/search BOTH immediately (live-store) AND after Tempo flushes
     the WAL into a completed Parquet block (~45s).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))
os.chdir(REPO_ROOT)

import mock_anthropic

TEMPO_API = "http://127.0.0.1:41320"
TEMPO_HTTP = "http://127.0.0.1:41318/v1/traces"
PORT_ANTHROPIC = 41356

SYNTH_WORKER = r'''
import json, sys
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

endpoint = sys.argv[1]
cases = {
    "zh_cut_2bytes": "中" * 1000,
    "zh_cut_1byte": "a" + "中" * 1000,
    "zh_exact_boundary": "ab" + "中" * 1000,
    "emoji_cut_3bytes": "a" + "😀" * 600,
    "zh_json_prompt": json.dumps([{"role": "user", "content": "请总结以下中文技术文档内容：" + "可观测性与链路追踪系统" * 200}], ensure_ascii=False),
}

tp = TracerProvider(resource=Resource.create({"service.name": "tempo-utf8-test"}))
tp.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
tracer = tp.get_tracer("utf8.probe")

tids = {}
for name, text in cases.items():
    with tracer.start_as_current_span(f"utf8.{name}") as sp:
        sp.set_attribute("test.case", name)
        sp.set_attribute("gen_ai.usage.input_tokens", 1234)
        sp.set_attribute("gen_ai.usage.output_tokens", 56)
        sp.set_attribute("gen_ai.prompt", text)
        tids[name] = {
            "trace_id": format(sp.get_span_context().trace_id, "032x"),
            "orig_chars": len(text),
            "orig_utf8_bytes": len(text.encode("utf-8")),
        }
tp.shutdown()
print(json.dumps(tids, ensure_ascii=False))
'''

LLM_CHINESE_WORKER = r'''
import json, sys
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

endpoint, mock_url, stack_name = sys.argv[1:4]
in_mem = InMemorySpanExporter()
tp = TracerProvider(resource=Resource.create({"service.name": f"tempo-zh-llm-{stack_name}"}))
tp.add_span_processor(SimpleSpanProcessor(in_mem))
tp.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
trace.set_tracer_provider(tp)

if stack_name == "openinference":
    from openinference.instrumentation.anthropic import AnthropicInstrumentor
    AnthropicInstrumentor().instrument(tracer_provider=tp)
else:
    from opentelemetry.instrumentation.anthropic import AnthropicInstrumentor
    AnthropicInstrumentor().instrument(tracer_provider=tp)

import anthropic
client = anthropic.Anthropic(api_key="test-key", base_url=mock_url)
# ~4500 UTF-8 bytes of Chinese text (will cross 2048 byte boundary in both JSON and plain text attrs)
zh_prompt = "请详细分析以下中文系统设计说明并给出优化建议：" + ("大模型可观测性追踪平台在处理长上下文提示词时需要关注属性截断与多字节字符编码边界问题。" * 45)
client.messages.create(
    model="claude-sonnet-4-5",
    max_tokens=200,
    system="你是一个资深系统架构师，请用中文回答。",
    messages=[{"role": "user", "content": zh_prompt}],
    extra_headers={"x-tracecheck-scenario": "cache_read"},
)
tp.shutdown()
spans = in_mem.get_finished_spans()
print(json.dumps({
    "stack": stack_name,
    "prompt_utf8_bytes": len(zh_prompt.encode("utf-8")),
    "sent_spans": [
        {
            "trace_id": format(s.context.trace_id, "032x"),
            "name": s.name,
            "scope": s.instrumentation_scope.name if s.instrumentation_scope else "",
        }
        for s in spans
    ],
}, ensure_ascii=False))
'''


def http_get_raw(url: str, accept: str = "application/json") -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"Accept": accept})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return 0, f"{type(e).__name__}: {e}".encode("utf-8")


def inspect_trace(trace_id: str) -> dict:
    # 1. /api/traces/{id} JSON
    st1, raw1 = http_get_raw(f"{TEMPO_API}/api/traces/{trace_id}", "application/json")
    # 2. /api/v2/traces/{id} JSON
    st2, raw2 = http_get_raw(f"{TEMPO_API}/api/v2/traces/{trace_id}", "application/json")
    # 3. /api/v2/traces/{id} protobuf
    stp, rawp = http_get_raw(f"{TEMPO_API}/api/v2/traces/{trace_id}", "application/protobuf")

    info = {
        "v1_status": st1,
        "v2_status": st2,
        "v2_proto_status": stp,
        "v2_proto_bytes": len(rawp),
        "v1_raw_contains_fffd_bytes": b"\xef\xbf\xbd" in raw1,
        "v2_raw_contains_fffd_bytes": b"\xef\xbf\xbd" in raw2,
        "v2_proto_contains_e4b8_tail": False,
        "v2_metrics": None,
        "spans": [],
    }

    # Check if raw protobuf contains invalid UTF-8 sequences near known patterns
    # Try parsing v2 JSON
    try:
        j2 = json.loads(raw2.decode("utf-8"))
        info["v2_metrics"] = j2.get("metrics")
        batches = (j2.get("trace") or {}).get("batches", [])
        info["v2_batch_count"] = len(batches)
    except Exception as e:
        info["v2_json_err"] = str(e)
        batches = []

    try:
        j1 = json.loads(raw1.decode("utf-8"))
        b1 = j1.get("batches", [])
        info["v1_batch_count"] = len(b1)
    except Exception as e:
        info["v1_json_err"] = str(e)
        b1 = []

    # Inspect string attributes from v1 JSON (or v2 if v1 empty)
    use_batches = b1 or batches
    for b in use_batches:
        for ss in b.get("scopeSpans", []):
            scope = (ss.get("scope") or {}).get("name", "")
            for s in ss.get("spans", []):
                sp_info = {"name": s.get("name"), "scope": scope, "token_attrs": {}, "long_attrs": {}}
                for a in s.get("attributes", []):
                    k = a["key"]
                    val = a.get("value", {})
                    if "token" in k:
                        sp_info["token_attrs"][k] = val
                    if "stringValue" in val:
                        sv = val["stringValue"]
                        utf8_b = sv.encode("utf-8")
                        if len(utf8_b) >= 1500 or "\ufffd" in sv:
                            json_valid = None
                            if sv.lstrip().startswith(("{", "[")):
                                try:
                                    json.loads(sv)
                                    json_valid = True
                                except Exception:
                                    json_valid = False
                            sp_info["long_attrs"][k] = {
                                "chars": len(sv),
                                "utf8_bytes": len(utf8_b),
                                "has_replacement_char_U_FFFD": "\ufffd" in sv,
                                "fffd_count": sv.count("\ufffd"),
                                "tail_repr": repr(sv[-25:]),
                                "tail_hex": utf8_b[-12:].hex(),
                                "json_valid": json_valid,
                            }
                info["spans"].append(sp_info)

    # Also check raw protobuf for invalid UTF-8 inside the wire payload
    # In protobuf, string fields are length-delimited; check if valid utf-8 decoding of rawp snippet around Chinese fails
    # Specifically look for the 2048-byte string field in protobuf: 0x0a <varint 2048 = 0x80 0x10>
    idx = rawp.find(b"\x0a\x80\x10")
    if idx != -1 and idx + 3 + 2048 <= len(rawp):
        field_bytes = rawp[idx + 3 : idx + 3 + 2048]
        try:
            field_bytes.decode("utf-8")
            info["proto_2048_field_valid_utf8"] = True
        except UnicodeDecodeError as e:
            info["proto_2048_field_valid_utf8"] = False
            info["proto_2048_field_decode_error"] = str(e)
            info["proto_2048_field_tail_hex"] = field_bytes[-12:].hex()
    return info


def main() -> None:
    srv = mock_anthropic.serve(PORT_ANTHROPIC)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    mock_url = f"http://127.0.0.1:{PORT_ANTHROPIC}"

    # 1. Send synthetic UTF-8 boundary cases
    print("Sending synthetic Chinese/emoji UTF-8 truncation test spans...", flush=True)
    p_synth = subprocess.run(
        [
            "uv", "run", "-q", "--no-project",
            "--with", "opentelemetry-sdk",
            "--with", "opentelemetry-exporter-otlp-proto-http",
            "python", "-c", SYNTH_WORKER, TEMPO_HTTP,
        ],
        capture_output=True, text=True, check=True,
    )
    synth_tids = json.loads(p_synth.stdout.strip().splitlines()[-1])

    # 2. Send real LLM Chinese prompt calls (openllmetry & openinference)
    llm_tids = {}
    for stack_name, pkg in (
        ("openllmetry", "opentelemetry-instrumentation-anthropic"),
        ("openinference", "openinference-instrumentation-anthropic"),
    ):
        print(f"Sending real Chinese LLM prompt via {stack_name}...", flush=True)
        p_llm = subprocess.run(
            [
                "uv", "run", "-q", "--no-project",
                "--with", "anthropic",
                "--with", "opentelemetry-sdk",
                "--with", "opentelemetry-exporter-otlp-proto-http",
                "--with", pkg,
                "python", "-c", LLM_CHINESE_WORKER, TEMPO_HTTP, mock_url, stack_name,
            ],
            capture_output=True, text=True, check=True,
        )
        llm_tids[stack_name] = json.loads(p_llm.stdout.strip().splitlines()[-1])

    time.sleep(2)

    print("=== PHASE 1: Read back immediately (live-store / pre-flush) ===", flush=True)
    phase1 = {"synthetic": {}, "llm": {}}
    for name, meta in synth_tids.items():
        res = inspect_trace(meta["trace_id"])
        phase1["synthetic"][name] = {"meta": meta, "readback": res}
        print(f"  [P1 synth] {name}: v1={res['v1_status']} v2={res['v2_status']} protoValidUTF8={res.get('proto_2048_field_valid_utf8')} spans={res['spans']}", flush=True)
    for stack_name, info in llm_tids.items():
        phase1["llm"][stack_name] = []
        for s in info["sent_spans"]:
            res = inspect_trace(s["trace_id"])
            phase1["llm"][stack_name].append({"sent": s, "readback": res})
            print(f"  [P1 llm] {stack_name}/{s['scope']}: v1={res['v1_status']} v2={res['v2_status']} protoValidUTF8={res.get('proto_2048_field_valid_utf8')} long={res['spans'][0]['long_attrs'] if res['spans'] else None}", flush=True)

    # Wait for Tempo live-store to flush block to Parquet (max_block_duration=30s + flush_check_period=5s)
    print("Waiting 45s for Tempo live-store to flush completed Parquet block...", flush=True)
    time.sleep(45)

    # Also check container logs and blocks on disk
    logs = subprocess.run(["docker", "logs", "--since", "90s", "ind-tempo-server"], capture_output=True, text=True).stdout + \
           subprocess.run(["docker", "logs", "--since", "90s", "ind-tempo-server"], capture_output=True, text=True).stderr
    blocks_ls = subprocess.run(
        ["docker", "exec", "ind-tempo-server", "sh", "-c", "ls -la /var/tempo/blocks /var/tempo/blocks/single-tenant 2>&1 || true"],
        capture_output=True, text=True,
    ).stdout

    print("=== PHASE 2: Read back AFTER Parquet block flush ===", flush=True)
    phase2 = {"synthetic": {}, "llm": {}, "traceql": {}}
    for name, meta in synth_tids.items():
        res = inspect_trace(meta["trace_id"])
        phase2["synthetic"][name] = {"meta": meta, "readback": res}
        print(f"  [P2 synth] {name}: v1={res['v1_status']} v2={res['v2_status']} v2_batches={res.get('v2_batch_count')} metrics={res.get('v2_metrics')} protoValidUTF8={res.get('proto_2048_field_valid_utf8')} spans={res['spans']}", flush=True)
    for stack_name, info in llm_tids.items():
        phase2["llm"][stack_name] = []
        for s in info["sent_spans"]:
            res = inspect_trace(s["trace_id"])
            phase2["llm"][stack_name].append({"sent": s, "readback": res})
            print(f"  [P2 llm] {stack_name}/{s['scope']}: v1={res['v1_status']} v2={res['v2_status']} v2_batches={res.get('v2_batch_count')} metrics={res.get('v2_metrics')} protoValidUTF8={res.get('proto_2048_field_valid_utf8')} long={res['spans'][0]['long_attrs'] if res['spans'] else None}", flush=True)

    # TraceQL search for the UTF-8 test service
    for q in ['{resource.service.name="tempo-utf8-test"}', '{resource.service.name=~"tempo-zh-llm-.*"}']:
        st, raw = http_get_raw(f"{TEMPO_API}/api/search?q={urllib.parse.quote(q)}&limit=50")
        j = json.loads(raw.decode("utf-8", errors="replace")) if st == 200 else raw.decode("utf-8", errors="replace")
        phase2["traceql"][q] = {
            "status": st,
            "matched_traces": len(j.get("traces", [])) if isinstance(j, dict) else 0,
            "trace_ids": [t.get("traceID") for t in j.get("traces", [])] if isinstance(j, dict) else [],
            "metrics": j.get("metrics") if isinstance(j, dict) else None,
        }
        print(f"  [P2 TraceQL] {q} -> HTTP {st}, matched={phase2['traceql'][q]['matched_traces']}", flush=True)

    out = {
        "phase1_pre_flush": phase1,
        "phase2_post_flush": phase2,
        "blocks_ls": blocks_ls,
        "tempo_logs_tail": [
            l for l in logs.splitlines()
            if any(w in l.lower() for w in ("truncat", "utf", "parquet", "error", "warn", "completed block", "flushed"))
        ][-40:],
    }
    out_path = HERE / "raw_utf8_results.json"
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print(f"Saved {out_path}")


if __name__ == "__main__":
    main()
