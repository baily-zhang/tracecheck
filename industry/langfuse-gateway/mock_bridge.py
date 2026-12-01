"""Bridge between Docker Langfuse AI Gateway and tracecheck's unmodified mock servers.

Starts tracecheck's mock_anthropic (127.0.0.1:44621) and mock_openai (127.0.0.1:44622)
without modifying them, and exposes 0.0.0.0:44611 (Anthropic) & 0.0.0.0:44612 (OpenAI)
so the gateway container can reach them via host.docker.internal.

Also serves GET /v1/models (and /models) for Langfuse's catalog sync / credential check,
logs every upstream request (path, headers, body) to upstream_requests.jsonl, and supports
a fallback active-scenario control endpoint (POST /_set_scenario) if the gateway strips
client x-tracecheck-* headers.
"""

import http.client
import json
import os
import pathlib
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import mock_anthropic  # noqa: E402
import mock_openai  # noqa: E402

OUT_DIR = pathlib.Path(__file__).resolve().parent
LOG_PATH = OUT_DIR / "upstream_requests.jsonl"
LOG_LOCK = threading.Lock()

ANTHROPIC_MOCK_PORT = int(os.environ.get("ANTHROPIC_MOCK_PORT", "44621"))
OPENAI_MOCK_PORT = int(os.environ.get("OPENAI_MOCK_PORT", "44622"))
ANTHROPIC_BRIDGE_PORT = int(os.environ.get("ANTHROPIC_BRIDGE_PORT", "44611"))
OPENAI_BRIDGE_PORT = int(os.environ.get("OPENAI_BRIDGE_PORT", "44612"))

FALLBACK_HEADERS: dict[str, dict[str, str]] = {
    "anthropic": {},
    "openai": {},
}

ANTHROPIC_MODELS = {
    "data": [
        {
            "id": "claude-sonnet-4-5-20250929",
            "display_name": "Claude Sonnet 4.5",
            "created_at": "2025-09-29T00:00:00Z",
        },
        {
            "id": "claude-haiku-4-5-20251001",
            "display_name": "Claude Haiku 4.5",
            "created_at": "2025-10-01T00:00:00Z",
        },
    ],
    "has_more": False,
    "last_id": "claude-haiku-4-5-20251001",
}

OPENAI_MODELS = {
    "object": "list",
    "data": [
        {"id": "gpt-5", "object": "model", "created": 1754524800, "owned_by": "openai"},
        {"id": "gpt-4o-mini", "object": "model", "created": 1721260800, "owned_by": "openai"},
        {"id": "gemini-2.5-pro", "object": "model", "created": 1742860800, "owned_by": "google"},
    ],
}


def log_record(rec: dict) -> None:
    with LOG_LOCK:
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def make_handler(kind: str, target_port: int, models_payload: dict):
    class BridgeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            if self.path.split("?")[0] in ("/v1/models", "/models"):
                data = json.dumps(models_payload).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self.send_response(404)
            self.send_header("content-length", "0")
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("content-length", 0))
            raw_body = self.rfile.read(length) if length > 0 else b""
            if self.path == "/_set_scenario":
                payload = json.loads(raw_body or b"{}")
                FALLBACK_HEADERS[kind] = {k.lower(): str(v) for k, v in payload.items()}
                resp = json.dumps({"ok": True, "kind": kind, "headers": FALLBACK_HEADERS[kind]}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

            in_headers = {k.lower(): v for k, v in self.headers.items()}
            try:
                parsed_body = json.loads(raw_body.decode("utf-8")) if raw_body else None
            except Exception:
                parsed_body = None

            log_record({
                "ts": time.time(),
                "kind": kind,
                "method": "POST",
                "path": self.path,
                "headers": in_headers,
                "body": parsed_body,
            })

            fwd_headers = dict(in_headers)
            for hop in ("host", "connection", "transfer-encoding", "keep-alive", "proxy-connection"):
                fwd_headers.pop(hop, None)
            # Only inject fallback x-tracecheck-* headers if not already present from gateway
            for k, v in FALLBACK_HEADERS[kind].items():
                if k not in fwd_headers:
                    fwd_headers[k] = v
            fwd_headers["content-length"] = str(len(raw_body))

            conn = http.client.HTTPConnection("127.0.0.1", target_port, timeout=30)
            try:
                conn.request("POST", self.path, body=raw_body, headers=fwd_headers)
                up = conn.getresponse()
                ct = up.getheader("content-type", "application/json")
                if "text/event-stream" in ct:
                    self.send_response(up.status)
                    self.send_header("content-type", ct)
                    self.send_header("cache-control", "no-cache")
                    self.send_header("transfer-encoding", "chunked")
                    self.send_header("connection", "close")
                    self.end_headers()
                    while True:
                        chunk = up.read1(4096)
                        if not chunk:
                            break
                        self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                        self.wfile.flush()
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                    self.close_connection = True
                else:
                    body_out = up.read()
                    self.send_response(up.status)
                    self.send_header("content-type", ct)
                    self.send_header("content-length", str(len(body_out)))
                    self.end_headers()
                    self.wfile.write(body_out)
            finally:
                conn.close()

        def log_message(self, *args):
            pass

    return BridgeHandler


def main() -> None:
    if LOG_PATH.exists():
        LOG_PATH.unlink()

    anth_mock = mock_anthropic.serve(ANTHROPIC_MOCK_PORT)
    oai_mock = mock_openai.serve(OPENAI_MOCK_PORT)
    threading.Thread(target=anth_mock.serve_forever, daemon=True).start()
    threading.Thread(target=oai_mock.serve_forever, daemon=True).start()

    anth_bridge = ThreadingHTTPServer(
        ("0.0.0.0", ANTHROPIC_BRIDGE_PORT),
        make_handler("anthropic", ANTHROPIC_MOCK_PORT, ANTHROPIC_MODELS),
    )
    oai_bridge = ThreadingHTTPServer(
        ("0.0.0.0", OPENAI_BRIDGE_PORT),
        make_handler("openai", OPENAI_MOCK_PORT, OPENAI_MODELS),
    )
    threading.Thread(target=anth_bridge.serve_forever, daemon=True).start()
    threading.Thread(target=oai_bridge.serve_forever, daemon=True).start()

    print(
        f"mock_bridge ready: anthropic=0.0.0.0:{ANTHROPIC_BRIDGE_PORT}->{ANTHROPIC_MOCK_PORT}, "
        f"openai=0.0.0.0:{OPENAI_BRIDGE_PORT}->{OPENAI_MOCK_PORT}",
        flush=True,
    )
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
