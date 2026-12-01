"""Sidecar running inside ind-helicone-mock (shared network namespace with workers):
1. Realistic Anthropic mock variant (mock_anthropic_realistic.py) on 127.0.0.1:45180
   (translating allowlisted `anthropic-tracecheck-*` headers to `x-tracecheck-*`
   because Helicone worker's outboundHeaders.ts allowlist strips unknown `x-*` headers)
2. tracecheck mock_openai on 127.0.0.1:45181 (translating `openai-tracecheck-*`
   headers to `x-tracecheck-*`)
3. Minimal /rest/v1/* -> http://postgrest:3000/* shim on 127.0.0.1:45195
   so Helicone worker's @supabase/supabase-js client queries the local Postgres DB.
"""

import http.client
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/tracecheck")
sys.path.insert(0, "/app")
import mock_anthropic_realistic  # noqa: E402
import mock_openai  # noqa: E402

POSTGREST_HOST = "postgrest"
POSTGREST_PORT = 3000


class AnthropicAdapterHandler(mock_anthropic_realistic.Handler):
    def do_POST(self):
        for suffix in (
            "scenario",
            "delta-style",
            "event-delay",
            "fail-after",
            "compat-no-cache-creation",
            "echo-alias-model",
        ):
            v = self.headers.get(f"anthropic-tracecheck-{suffix}")
            if v is not None and self.headers.get(f"x-tracecheck-{suffix}") is None:
                self.headers[f"x-tracecheck-{suffix}"] = v
        return super().do_POST()


class OpenAIAdapterHandler(mock_openai.Handler):
    def do_POST(self):
        for suffix in ("scenario",):
            v = self.headers.get(f"openai-tracecheck-{suffix}")
            if v is not None and self.headers.get(f"x-tracecheck-{suffix}") is None:
                self.headers[f"x-tracecheck-{suffix}"] = v
        return super().do_POST()


class SupabaseRestShim(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _proxy(self):
        path = self.path
        if path.startswith("/rest/v1"):
            path = path[len("/rest/v1"):] or "/"
        length = int(self.headers.get("content-length", 0))
        body = self.rfile.read(length) if length > 0 else None
        headers = {}
        for k, v in self.headers.items():
            kl = k.lower()
            if kl in ("host", "connection", "authorization", "apikey", "content-length"):
                continue
            headers[k] = v
        conn = http.client.HTTPConnection(POSTGREST_HOST, POSTGREST_PORT, timeout=15)
        try:
            conn.request(self.command, path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                kl = k.lower()
                if kl in ("transfer-encoding", "connection", "content-length"):
                    continue
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Exception as exc:
            err_msg = str(exc).encode()
            self.send_response(502)
            self.send_header("Content-Length", str(len(err_msg)))
            self.end_headers()
            self.wfile.write(err_msg)
        finally:
            conn.close()

    do_GET = _proxy
    do_POST = _proxy
    do_PATCH = _proxy
    do_PUT = _proxy
    do_DELETE = _proxy
    do_HEAD = _proxy

    def log_message(self, fmt, *args):
        pass


def main():
    s_ant = ThreadingHTTPServer(("127.0.0.1", 45180), AnthropicAdapterHandler)
    s_oai = ThreadingHTTPServer(("127.0.0.1", 45181), OpenAIAdapterHandler)
    s_supa = ThreadingHTTPServer(("127.0.0.1", 45195), SupabaseRestShim)

    threading.Thread(target=s_ant.serve_forever, daemon=True).start()
    threading.Thread(target=s_oai.serve_forever, daemon=True).start()
    print("mock_anthropic_realistic listening on 127.0.0.1:45180", flush=True)
    print("mock_openai listening on 127.0.0.1:45181", flush=True)
    print("supabase REST shim listening on 127.0.0.1:45195 -> postgrest:3000", flush=True)
    s_supa.serve_forever()


if __name__ == "__main__":
    main()
