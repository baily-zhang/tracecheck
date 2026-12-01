"""Start mock_anthropic (41001), mock_openai (41002), mock_gemini (41003), and OTLP receiver (41018)."""

import io
import json
import os
import sys
import threading
import time
from http.server import ThreadingHTTPServer

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(__file__))

import mock_anthropic
import mock_gemini
import mock_openai
import otlp_receiver

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
REQ_LOG = os.path.join(OUT_DIR, "mock_requests.jsonl")
OTEL_LOG = os.path.join(OUT_DIR, "otel_spans.jsonl")
GEMINI_FALLBACK_FILE = os.path.join(OUT_DIR, ".gemini_scenario")
_log_lock = threading.Lock()


def _wrap_handler(provider: str, handler_cls):
    orig_do_post = handler_cls.do_POST

    class LoggingHandler(handler_cls):
        def do_POST(self):
            length = int(self.headers.get("content-length", 0))
            raw_body = self.rfile.read(length) if length else b""
            hdrs = {k.lower(): v for k, v in self.headers.items()}
            try:
                parsed = json.loads(raw_body) if raw_body else {}
            except Exception:
                parsed = {}

            entry = {
                "ts": time.time(),
                "provider": provider,
                "path": self.path,
                "header_scenario": hdrs.get("x-tracecheck-scenario"),
                "header_delta_style": hdrs.get("x-tracecheck-delta-style"),
                "traceparent": hdrs.get("traceparent"),
                "stream": parsed.get("stream"),
                "stream_options": parsed.get("stream_options"),
            }

            # For Gemini /v1beta where LiteLLM does not forward custom headers,
            # allow test harness to specify the mock scenario via a control file
            # while still recording header_scenario=None above.
            if provider == "gemini" and not hdrs.get("x-tracecheck-scenario"):
                if os.path.exists(GEMINI_FALLBACK_FILE):
                    fb = open(GEMINI_FALLBACK_FILE, encoding="utf-8").read().strip()
                    if fb:
                        self.headers["x-tracecheck-scenario"] = fb
                        entry["fallback_scenario"] = fb

            with _log_lock:
                with open(REQ_LOG, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry) + "\n")

            # Replay raw_body to the underlying unmodified mock handler
            self.rfile = io.BytesIO(raw_body)
            return orig_do_post(self)

    return LoggingHandler


def main():
    for p in (REQ_LOG, OTEL_LOG):
        if os.path.exists(p):
            os.remove(p)

    servers = [
        ("mock_anthropic", 41001, ThreadingHTTPServer(("127.0.0.1", 41001), _wrap_handler("anthropic", mock_anthropic.Handler))),
        ("mock_openai", 41002, ThreadingHTTPServer(("127.0.0.1", 41002), _wrap_handler("openai", mock_openai.Handler))),
        ("mock_gemini", 41003, ThreadingHTTPServer(("127.0.0.1", 41003), _wrap_handler("gemini", mock_gemini.Handler))),
        ("otlp_receiver", 41018, ThreadingHTTPServer(("127.0.0.1", 41018), otlp_receiver.make_handler(OTEL_LOG))),
    ]
    for name, port, srv in servers:
        t = threading.Thread(target=srv.serve_forever, daemon=True, name=name)
        t.start()
        print(f"started {name} on 127.0.0.1:{port}", flush=True)

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        for _, _, srv in servers:
            srv.shutdown()


if __name__ == "__main__":
    main()
