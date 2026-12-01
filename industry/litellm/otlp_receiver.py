"""Minimal OTLP/HTTP trace receiver that decodes protobuf/JSON spans to JSONL."""

import gzip
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from google.protobuf.json_format import MessageToDict
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)


def _decode_any_value(v: dict):
    if not isinstance(v, dict):
        return v
    for k in ("stringValue", "boolValue", "doubleValue"):
        if k in v:
            return v[k]
    if "intValue" in v:
        return int(v["intValue"])
    if "arrayValue" in v:
        return [_decode_any_value(x) for x in v["arrayValue"].get("values", [])]
    if "kvlistValue" in v:
        return {kv["key"]: _decode_any_value(kv.get("value", {})) for kv in v["kvlistValue"].get("values", [])}
    return v


def _kv_to_dict(attrs: list[dict]) -> dict:
    return {a["key"]: _decode_any_value(a.get("value", {})) for a in attrs}


def extract_spans(payload: dict) -> list[dict]:
    out = []
    for rs in payload.get("resourceSpans", []):
        res_attrs = _kv_to_dict(rs.get("resource", {}).get("attributes", []))
        for ss in rs.get("scopeSpans", []):
            scope = ss.get("scope", {})
            for sp in ss.get("spans", []):
                out.append({
                    "name": sp.get("name"),
                    "trace_id": sp.get("traceId"),
                    "span_id": sp.get("spanId"),
                    "parent_span_id": sp.get("parentSpanId"),
                    "kind": sp.get("kind"),
                    "start_time_unix_nano": sp.get("startTimeUnixNano"),
                    "end_time_unix_nano": sp.get("endTimeUnixNano"),
                    "status": sp.get("status", {}),
                    "scope": scope.get("name"),
                    "resource": res_attrs,
                    "attributes": _kv_to_dict(sp.get("attributes", [])),
                    "events": [
                        {
                            "name": ev.get("name"),
                            "attributes": _kv_to_dict(ev.get("attributes", [])),
                        }
                        for ev in sp.get("events", [])
                    ],
                })
    return out


def make_handler(out_path: str):
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("content-length", 0))
            raw = self.rfile.read(length) if length else b""
            if self.headers.get("content-encoding", "").lower() == "gzip":
                raw = gzip.decompress(raw)
            ctype = self.headers.get("content-type", "")
            if "json" in ctype:
                payload = json.loads(raw.decode("utf-8"))
            else:
                req = ExportTraceServiceRequest()
                req.ParseFromString(raw)
                payload = MessageToDict(req, preserving_proto_field_name=False)

            spans = extract_spans(payload)
            with lock:
                with open(out_path, "a", encoding="utf-8") as f:
                    for sp in spans:
                        f.write(json.dumps(sp, ensure_ascii=False) + "\n")

            if "json" in ctype:
                body = b"{}"
                resp_ct = "application/json"
            else:
                body = ExportTraceServiceResponse().SerializeToString()
                resp_ct = "application/x-protobuf"
            self.send_response(200)
            self.send_header("content-type", resp_ct)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 41018
    out_path = sys.argv[2] if len(sys.argv) > 2 else "otel_spans.jsonl"
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(out_path))
    print(f"OTLP receiver listening on http://127.0.0.1:{port} -> {out_path}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
