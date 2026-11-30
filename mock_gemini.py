"""A fake Gemini API (google-genai generateContent / streamGenerateContent).

Gemini's usage semantics differ from both Anthropic and OpenAI:
- promptTokenCount INCLUDES cachedContentTokenCount (like OpenAI)
- candidatesTokenCount EXCLUDES thinking: thoughtsTokenCount is counted
  SEPARATELY (unlike OpenAI, where reasoning is a subset of completion)
- totalTokenCount = prompt + candidates + thoughts

The OTel spec's gen_ai.usage.output_tokens covers the whole response, with
gen_ai.usage.reasoning.output_tokens as a sub-count, so a correct span has
output = candidates + thoughts. Billing: thinking tokens cost the output price.

Streaming sends usageMetadata on EVERY chunk; counts are cumulative, the
last chunk has the final numbers. An instrumentation that sums chunks overcounts.
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCENARIOS = {
    "cached": {"prompt": 2006, "cached": 1920, "candidates": 300, "thoughts": 0},
    # thinking model: 640 thinking + 260 visible = 900 billed output tokens
    "thinking": {"prompt": 120, "cached": 0, "candidates": 260, "thoughts": 640},
}


def usage(u: dict, candidates: int | None = None) -> dict:
    c = u["candidates"] if candidates is None else candidates
    m = {"promptTokenCount": u["prompt"], "candidatesTokenCount": c,
         "totalTokenCount": u["prompt"] + c + u["thoughts"],
         "promptTokensDetails": [{"modality": "TEXT", "tokenCount": u["prompt"]}]}
    if u["cached"]:
        m["cachedContentTokenCount"] = u["cached"]
        m["cacheTokensDetails"] = [{"modality": "TEXT", "tokenCount": u["cached"]}]
    if u["thoughts"]:
        m["thoughtsTokenCount"] = u["thoughts"]
    return m


def response(text: str, model: str, usage_md: dict, done: bool) -> dict:
    cand = {"content": {"role": "model", "parts": [{"text": text}]}, "index": 0}
    if done:
        cand["finishReason"] = "STOP"
    return {"candidates": [cand], "usageMetadata": usage_md, "modelVersion": model, "responseId": "mock-resp"}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length", 0)))
        u = SCENARIOS[self.headers.get("x-tracecheck-scenario", "cached")]
        model = self.path.split("/models/")[-1].split(":")[0]
        if ":streamGenerateContent" in self.path:
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            # thoughts come first in thinking models; candidates grow cumulatively
            chunks = [response("mock ", model, usage(u, candidates=100), False),
                      response("reply", model, usage(u), True)]
            for c in chunks:
                self.wfile.write(f"data: {json.dumps(c)}\r\n\r\n".encode())
            return
        data = json.dumps(response("mock reply", model, usage(u), True)).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def serve(port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8767).serve_forever()
