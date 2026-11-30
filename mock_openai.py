"""A fake OpenAI API (Chat Completions + Responses) that returns usage numbers we choose.

OpenAI's usage semantics are the OPPOSITE of Anthropic's on caching:
`prompt_tokens` / `input_tokens` already INCLUDES cached tokens, and
`cached_tokens` is a subset. Reasoning tokens are a subset of the output.
An instrumentation that reuses Anthropic logic ("add the cache back") would
double count cached input here.

Streaming Chat Completions only reports usage when the request sets
stream_options={"include_usage": true}: a final chunk with empty choices.
"""

import itertools
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCENARIOS = {
    # long cached system prompt
    "cached": {"prompt": 2006, "cached": 1920, "completion": 300, "reasoning": 0},
    # reasoning model: most of the output is hidden reasoning
    "reasoning": {"prompt": 120, "cached": 0, "completion": 900, "reasoning": 640},
}

_ids = itertools.count(1)


def chat_usage(u: dict) -> dict:
    return {"prompt_tokens": u["prompt"], "completion_tokens": u["completion"],
            "total_tokens": u["prompt"] + u["completion"],
            "prompt_tokens_details": {"cached_tokens": u["cached"], "audio_tokens": 0},
            "completion_tokens_details": {"reasoning_tokens": u["reasoning"], "audio_tokens": 0,
                                          "accepted_prediction_tokens": 0, "rejected_prediction_tokens": 0}}


def responses_usage(u: dict) -> dict:
    return {"input_tokens": u["prompt"], "input_tokens_details": {"cached_tokens": u["cached"]},
            "output_tokens": u["completion"], "output_tokens_details": {"reasoning_tokens": u["reasoning"]},
            "total_tokens": u["prompt"] + u["completion"]}


def response_obj(rid: str, model: str, usage: dict | None, done: bool) -> dict:
    return {
        "id": rid, "object": "response", "created_at": int(time.time()),
        "status": "completed" if done else "in_progress", "model": model,
        "output": ([{"type": "message", "id": "msg_mock", "status": "completed", "role": "assistant",
                     "content": [{"type": "output_text", "text": "mock reply", "annotations": []}]}]
                   if done else []),
        "usage": usage, "error": None, "incomplete_details": None, "instructions": None,
        "metadata": {}, "parallel_tool_calls": True, "temperature": 1.0, "top_p": 1.0,
        "tool_choice": "auto", "tools": [], "text": {"format": {"type": "text"}},
    }


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        u = SCENARIOS[self.headers.get("x-tracecheck-scenario", "cached")]
        model = body.get("model", "gpt-mock")
        n = next(_ids)
        if self.path.endswith("/chat/completions"):
            if body.get("stream"):
                return self._chat_stream(n, model, u, (body.get("stream_options") or {}).get("include_usage"))
            return self._json({
                "id": f"chatcmpl-{n}", "object": "chat.completion", "created": int(time.time()), "model": model,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "mock reply", "refusal": None},
                             "finish_reason": "stop", "logprobs": None}],
                "usage": chat_usage(u)})
        if self.path.endswith("/responses"):
            rid = f"resp_{n}"
            if body.get("stream"):
                return self._responses_stream(rid, model, u)
            return self._json(response_obj(rid, model, responses_usage(u), True))
        self.send_error(404)

    def _json(self, obj: dict) -> None:
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _sse_start(self) -> None:
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()

    def _chat_stream(self, n: int, model: str, u: dict, include_usage: bool) -> None:
        self._sse_start()
        base = {"id": f"chatcmpl-{n}", "object": "chat.completion.chunk", "created": int(time.time()), "model": model}
        extra = {"usage": None} if include_usage else {}
        deltas = [{"role": "assistant", "content": ""}, {"content": "mock "}, {"content": "reply"}]
        chunks = [{**base, **extra, "choices": [{"index": 0, "delta": d, "finish_reason": None}]} for d in deltas]
        chunks.append({**base, **extra, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        if include_usage:  # final chunk: no choices, only usage
            chunks.append({**base, "choices": [], "usage": chat_usage(u)})
        for c in chunks:
            self.wfile.write(f"data: {json.dumps(c)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def _responses_stream(self, rid: str, model: str, u: dict) -> None:
        self._sse_start()
        events = [
            {"type": "response.created", "response": response_obj(rid, model, None, False)},
            {"type": "response.output_text.delta", "item_id": "msg_mock", "output_index": 0,
             "content_index": 0, "delta": "mock "},
            {"type": "response.output_text.delta", "item_id": "msg_mock", "output_index": 0,
             "content_index": 0, "delta": "reply"},
            {"type": "response.completed", "response": response_obj(rid, model, responses_usage(u), True)},
        ]
        for i, e in enumerate(events):
            e["sequence_number"] = i
            self.wfile.write(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode())

    def log_message(self, *args):
        pass


def serve(port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8766
    serve(port).serve_forever()
