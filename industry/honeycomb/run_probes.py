"""Send targeted field-limit, JSON-prompt, event-size, and cost-edge probe spans to Honeycomb.

Tests Honeycomb's documented limits (https://docs.honeycomb.io/api/events/create-an-event):
  - String field limit: 64 KB (65,536 bytes) -> probed with ~70 KB ASCII, ~70 KB multi-byte UTF-8,
    and ~70 KB JSON prompts (`gen_ai.input.messages`, `input.value`) alongside <64 KB controls.
  - Event size limit: 1 MB uncompressed JSON -> probed with:
      (a) a single ~1.2 MB string attribute (checks if 64 KB truncation precedes 1 MB check),
      (b) 25 x 50 KB string attributes = 1.25 MB total (every attribute < 64 KB),
      (c) a 3-span OTLP batch [small, 1.25 MB oversized, small] (checks batch vs partialSuccess).
  - LLM cost edge probe: Anthropic span where input_tokens excludes cached tokens (37 < 1900)
    to verify Honeycomb's documented negative-subtraction guard in UI readback.

Run inside /tmp/ind-honeycomb-openllmetry-venv/bin/python.
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import hc_common
from opentelemetry.exporter.otlp.proto.http.trace_exporter import Compression, OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


def make_marked_ascii(target_bytes: int, tag: str) -> str:
    prefix = f"START_{tag}:"
    suffix = f":END_{tag}_LEN{target_bytes}"
    pad_len = target_bytes - len(prefix) - len(suffix)
    assert pad_len >= 0
    return prefix + ("A" * pad_len) + suffix


def make_utf8_boundary_string(target_bytes: int) -> str:
    """Build a multi-byte UTF-8 string (~target_bytes) where byte 65536 lands inside a 3-byte char."""
    # Prefix of 1 ASCII byte ('X') so 3-byte Chinese chars start at byte offsets 1, 4, 7, ...
    # 65536 % 3 == 1 -> wait: if prefix is 2 ASCII bytes ('XX'), chars start at 2, 5, 8, ...
    # 65536 = 2 + 21844*3 + 2 -> byte 65535 is byte 2 of a 3-byte char, byte 65536 is byte 3!
    # So cutting strictly at 65536 bytes slices right through a 3-byte UTF-8 character!
    prefix = "XX"
    unit = "中"  # 3 UTF-8 bytes: e4 b8 ad
    count = (target_bytes - len(prefix) - 16) // 3
    suffix = ":END_UTF8_70K"
    s = prefix + (unit * count) + suffix
    return s


def make_json_messages(target_bytes: int, marker: str) -> str:
    """Valid JSON array string matching OTel gen_ai.input.messages shape of exact target_bytes."""
    skeleton = [{"role": "user", "content": ""}]
    base_len = len(json.dumps(skeleton)) + len(marker) + 1
    pad = "x" * max(0, target_bytes - base_len)
    skeleton[0]["content"] = pad + "_" + marker
    out = json.dumps(skeleton)
    assert json.loads(out) is not None
    return out


def make_json_input_value(target_bytes: int, marker: str) -> str:
    """Valid JSON object string matching OpenInference input.value shape of exact target_bytes."""
    skeleton = {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": ""}]}
    base_len = len(json.dumps(skeleton)) + len(marker) + 1
    pad = "y" * max(0, target_bytes - base_len)
    skeleton["messages"][0]["content"] = pad + "_" + marker
    out = json.dumps(skeleton)
    assert json.loads(out) is not None
    return out


def send_probe(
    service_name: str,
    probe_id: str,
    span_specs: list[tuple[str, dict[str, Any]]],
    use_batch: bool = False,
    compression: Compression = Compression.NoCompression,
) -> dict[str, Any]:
    headers = hc_common.otlp_headers()
    rec_session = hc_common.RecordingSession()
    mem_spans = InMemorySpanExporter()

    resource = Resource.create({
        "service.name": service_name,
        "deployment.environment": "tracecheck",
    })
    tp = TracerProvider(resource=resource)
    tp.add_span_processor(SimpleSpanProcessor(mem_spans))
    exp = OTLPSpanExporter(
        endpoint=hc_common.OTLP_TRACES_URL,
        headers=headers,
        timeout=30,
        compression=compression,
        session=rec_session,
    )
    if use_batch:
        tp.add_span_processor(BatchSpanProcessor(exp, max_export_batch_size=len(span_specs) + 5))
    else:
        tp.add_span_processor(SimpleSpanProcessor(exp))

    tracer = tp.get_tracer("tracecheck.probe", "1.0.0")
    t0 = time.time()
    err = None
    try:
        for span_name, attrs in span_specs:
            with tracer.start_as_current_span(span_name) as sp:
                for k, v in attrs.items():
                    sp.set_attribute(k, v)
    except Exception as e:
        err = f"{type(e).__name__}: {e}"

    flush_ok = tp.force_flush(timeout_millis=30000)
    tp.shutdown()
    elapsed = time.time() - t0

    return {
        "probe_id": probe_id,
        "service_name": service_name,
        "use_batch": use_batch,
        "compression": compression.name,
        "error": err,
        "flush_trace_ok": flush_ok,
        "elapsed_s": round(elapsed, 3),
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "sent_spans": [hc_common.summarize_span(s) for s in mem_spans.get_finished_spans()],
        "ingest_http_responses": rec_session.records,
    }


def run_all_probes() -> list[dict[str, Any]]:
    probes: list[dict[str, Any]] = []

    # 1. String field ~70 KB (ASCII + UTF-8 mid-char boundary at 65,536 B + 60 KB control)
    s70 = make_marked_ascii(70_000, "ASCII70K")
    s60 = make_marked_ascii(60_000, "ASCII60K")
    u70 = make_utf8_boundary_string(70_000)
    probes.append(
        send_probe(
            service_name="tc-probe-str70k-custom",
            probe_id="probe/string_70kb",
            span_specs=[
                (
                    "probe.string_70kb",
                    {
                        "probe.type": "string_70kb",
                        "probe.ascii_70kb": s70,
                        "probe.ascii_60kb": s60,
                        "probe.utf8_70kb": u70,
                        "gen_ai.usage.input_tokens": 1234,
                        "gen_ai.usage.output_tokens": 567,
                    },
                )
            ],
        )
    )

    # 2. JSON prompt ~70 KB (`gen_ai.input.messages` + `input.value` + small control)
    j_msg_70 = make_json_messages(70_000, "JSON70K_END")
    j_inval_70 = make_json_input_value(70_000, "INPUTVAL70K_END")
    j_out_small = json.dumps([{"role": "assistant", "content": "small_control_reply"}])
    probes.append(
        send_probe(
            service_name="tc-probe-json70k-custom",
            probe_id="probe/json_prompt_70kb",
            span_specs=[
                (
                    "probe.json_prompt_70kb",
                    {
                        "probe.type": "json_prompt_70kb",
                        "gen_ai.input.messages": j_msg_70,
                        "input.value": j_inval_70,
                        "gen_ai.output.messages": j_out_small,
                        "gen_ai.usage.input_tokens": 2000,
                        "gen_ai.usage.output_tokens": 100,
                    },
                )
            ],
        )
    )

    # 3. Single string attribute ~1.2 MB (tests interaction between 64 KB string limit & 1 MB event limit)
    s1200 = make_marked_ascii(1_200_000, "SINGLE1200K")
    probes.append(
        send_probe(
            service_name="tc-probe-1200kb-single-custom",
            probe_id="probe/single_attr_1200kb",
            span_specs=[
                (
                    "probe.single_attr_1200kb",
                    {
                        "probe.type": "single_attr_1200kb",
                        "probe.str_1200kb": s1200,
                        "gen_ai.usage.input_tokens": 3000,
                        "gen_ai.usage.output_tokens": 300,
                    },
                )
            ],
        )
    )

    # 4. Multi-attribute 1.25 MB event (25 x 50 KB each, every attribute < 64 KB)
    multi_attrs: dict[str, Any] = {
        "probe.type": "multi_attr_1250kb",
        "gen_ai.usage.input_tokens": 4000,
        "gen_ai.usage.output_tokens": 400,
    }
    for i in range(25):
        multi_attrs[f"probe.chunk_{i:02d}"] = make_marked_ascii(50_000, f"CHUNK{i:02d}")
    probes.append(
        send_probe(
            service_name="tc-probe-1200kb-multi-custom",
            probe_id="probe/multi_attr_1250kb",
            span_specs=[("probe.multi_attr_1250kb", multi_attrs)],
        )
    )

    # 5. Mixed OTLP batch: [small_before, 1.25 MB multi-attr oversized, small_after]
    probes.append(
        send_probe(
            service_name="tc-probe-batch-mixed-custom",
            probe_id="probe/batch_mixed_1250kb",
            span_specs=[
                (
                    "probe.batch_small_before",
                    {
                        "probe.type": "batch_mixed",
                        "probe.seq": 1,
                        "gen_ai.usage.input_tokens": 111,
                        "gen_ai.usage.output_tokens": 11,
                    },
                ),
                (
                    "probe.batch_oversized_middle",
                    {**multi_attrs, "probe.type": "batch_mixed", "probe.seq": 2},
                ),
                (
                    "probe.batch_small_after",
                    {
                        "probe.type": "batch_mixed",
                        "probe.seq": 3,
                        "gen_ai.usage.input_tokens": 333,
                        "gen_ai.usage.output_tokens": 33,
                    },
                ),
            ],
            use_batch=True,
        )
    )

    # 6. Synthetic cost-edge probe: Anthropic exclusive input_tokens (37 < cache_creation 1900)
    # Tests Honeycomb's documented negative-subtraction guard (no cost fields should be added).
    probes.append(
        send_probe(
            service_name="tc-probe-anthropic-excl-custom",
            probe_id="probe/anthropic_exclusive_input",
            span_specs=[
                (
                    "chat claude-sonnet-4-5",
                    {
                        "probe.type": "anthropic_exclusive_input",
                        "gen_ai.provider.name": "anthropic",
                        "gen_ai.operation.name": "chat",
                        "gen_ai.request.model": "claude-sonnet-4-5",
                        "gen_ai.response.model": "claude-sonnet-4-5",
                        "gen_ai.usage.input_tokens": 37,
                        "gen_ai.usage.cache_creation.input_tokens": 1900,
                        "gen_ai.usage.output_tokens": 111,
                    },
                )
            ],
        )
    )

    return probes


def main() -> None:
    out = run_all_probes()
    print(json.dumps(out, default=str))


if __name__ == "__main__":
    main()
