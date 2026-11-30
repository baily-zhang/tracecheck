"""A fake Anthropic Messages API that returns fixed, known `usage` numbers.

The numbers are the ground truth: we control them, so we know exactly what a
correct instrumentation should report. Every value is distinct so a mix-up
(e.g. cache_read reported as cache_write) is visible.

Usage: python mock_anthropic.py [port]   (stdlib only, no dependencies)
"""

import itertools
import json
import time
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Raw provider usage, in Anthropic's own (exclusive) format:
# `input_tokens` does NOT include cached tokens.
SCENARIOS = {
    # 1st call: writes the long system prompt into the cache.
    "cache_write": {
        "input_tokens": 37,
        "cache_creation_input_tokens": 1900,
        "cache_read_input_tokens": 0,
        "output_tokens": 111,
    },
    # 2nd call: reads the prompt from cache and writes a small new suffix.
    "cache_read": {
        "input_tokens": 41,
        "cache_creation_input_tokens": 13,
        "cache_read_input_tokens": 1900,
        "output_tokens": 123,
    },
    # Extended thinking: thinking_tokens is a SUBSET of output_tokens
    # (output_tokens stays the inclusive, billed total).
    "thinking": {
        "input_tokens": 29,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "output_tokens": 800,
        "output_tokens_details": {"thinking_tokens": 650},
    },
    # Agent loop: step 1 asks for a tool, step 2 answers using the tool result.
    "agent_step1": {
        "input_tokens": 300,
        "cache_creation_input_tokens": 1500,
        "cache_read_input_tokens": 0,
        "output_tokens": 47,
    },
    "agent_step2": {
        "input_tokens": 360,
        "cache_creation_input_tokens": 21,
        "cache_read_input_tokens": 1500,
        "output_tokens": 93,
    },
}

# 1-hour cache writes cost 2x base input; 5-minute writes 1.25x. The total stays
# in cache_creation_input_tokens; the split by TTL is in `cache_creation`
# (real API responses always carry this breakdown in message_start).
SCENARIOS["cache_write_1h"] = {
    "input_tokens": 37,
    "cache_creation_input_tokens": 1900,
    "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 1900},
    "cache_read_input_tokens": 0,
    "output_tokens": 111,
}
SCENARIOS["cache_write_mixed"] = {
    "input_tokens": 37,
    "cache_creation_input_tokens": 1900,
    "cache_creation": {"ephemeral_5m_input_tokens": 400, "ephemeral_1h_input_tokens": 1500},
    "cache_read_input_tokens": 0,
    "output_tokens": 111,
}

# A scenario name a test case uses -> the model calls it makes, in order.
MULTI_CALL = {"agent": ["agent_step1", "agent_step2"]}


def calls_for(scenario: str) -> list[str]:
    return MULTI_CALL.get(scenario, [scenario])


TOOL_USE = {"type": "tool_use", "id": "toolu_mock_1", "name": "get_weather", "input": {"city": "Toronto"}}

THINKING = "Let me think step by step."
SIGNATURE = "mock-signature"

_counter = itertools.count(1)


class Handler(BaseHTTPRequestHandler):
    # HTTP/1.1 + chunked streaming, like the real API: a stream cut off before
    # the final empty chunk is then a protocol error the client can detect,
    # not a clean end of body (as a connection close would be under HTTP/1.0).
    protocol_version = "HTTP/1.1"
    def do_POST(self):
        length = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        # The test case tells us which scenario it wants via a header.
        scenario = self.headers.get("x-tracecheck-scenario", "cache_read")
        tool_call = False
        if scenario == "agent":
            # Step 2 once the conversation contains a tool result, else step 1.
            has_result = any(
                isinstance(m.get("content"), list)
                and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in m["content"])
                for m in body.get("messages", []))
            scenario = "agent_step2" if has_result else "agent_step1"
            tool_call = not has_result
        usage = SCENARIOS[scenario]
        msg_id = f"msg_mock_{next(_counter)}"
        model = body.get("model", "claude-mock")
        if body.get("stream"):
            delta_style = self.headers.get("x-tracecheck-delta-style", "output_only")
            # Optional pause between SSE events, so concurrent streams interleave.
            delay = float(self.headers.get("x-tracecheck-event-delay", "0"))
            # Optional: drop the connection after N events (a network failure mid-stream).
            fail_after = int(self.headers.get("x-tracecheck-fail-after", "0"))
            self._stream(msg_id, model, usage, delta_style, tool_call, delay, fail_after)
            return
        resp = {
            "id": msg_id,
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": ([{"type": "thinking", "thinking": THINKING, "signature": SIGNATURE}]
                        if "output_tokens_details" in usage else [])
                       + ([TOOL_USE] if tool_call else [{"type": "text", "text": "mock reply"}]),
            "stop_reason": "tool_use" if tool_call else "end_turn",
            "stop_sequence": None,
            "usage": usage,
        }
        data = json.dumps(resp).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _stream(self, msg_id: str, model: str, usage: dict, delta_style: str, tool_call: bool = False,
                delay: float = 0.0, fail_after: int = 0):
        """Anthropic SSE streaming. Usage is split across two events:

        - message_start: input + cache counts, and a placeholder output_tokens (1)
        - message_delta: the FINAL cumulative output_tokens. With
          delta_style="cumulative" it also repeats the input/cache counts
          (cumulative, not additional), as newer API versions do. An
          instrumentation that SUMS start + delta will double count.
        """
        # Output details (thinking tokens) are only known at the end, so they
        # arrive in message_delta, never in message_start.
        start_usage = {k: v for k, v in usage.items() if k != "output_tokens_details"}
        start_usage["output_tokens"] = 1
        delta_usage = {"output_tokens": usage["output_tokens"]}
        if "output_tokens_details" in usage:
            delta_usage["output_tokens_details"] = usage["output_tokens_details"]
        if delta_style == "cumulative":
            # Real message_delta repeats the cumulative counts but not the TTL breakdown.
            delta_usage = {k: v for k, v in usage.items() if k != "cache_creation"}
        blocks = []
        if "output_tokens_details" in usage:
            blocks += [
                ("content_block_start", {"type": "content_block_start", "index": 0,
                                         "content_block": {"type": "thinking", "thinking": "", "signature": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "thinking_delta", "thinking": THINKING}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "signature_delta", "signature": SIGNATURE}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ]
        t = 1 if blocks else 0  # index of the text / tool_use block
        if tool_call:
            blocks += [
                ("content_block_start", {"type": "content_block_start", "index": t,
                                         "content_block": {**TOOL_USE, "input": {}}}),
                ("content_block_delta", {"type": "content_block_delta", "index": t,
                                         "delta": {"type": "input_json_delta",
                                                   "partial_json": json.dumps(TOOL_USE["input"])}}),
                ("content_block_stop", {"type": "content_block_stop", "index": t}),
            ]
        else:
            blocks += [
                ("content_block_start", {"type": "content_block_start", "index": t,
                                         "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": t,
                                         "delta": {"type": "text_delta", "text": "mock "}}),
                ("content_block_delta", {"type": "content_block_delta", "index": t,
                                         "delta": {"type": "text_delta", "text": "reply"}}),
                ("content_block_stop", {"type": "content_block_stop", "index": t}),
            ]
        events = [
            ("message_start", {"type": "message_start", "message": {
                "id": msg_id, "type": "message", "role": "assistant", "model": model,
                "content": [], "stop_reason": None, "stop_sequence": None, "usage": start_usage}}),
            *blocks,
            ("message_delta", {"type": "message_delta",
                               "delta": {"stop_reason": "tool_use" if tool_call else "end_turn",
                                         "stop_sequence": None},
                               "usage": delta_usage}),
            ("message_stop", {"type": "message_stop"}),
        ]
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.send_header("transfer-encoding", "chunked")
        self.send_header("connection", "close")
        self.end_headers()

        def chunk(b: bytes) -> None:
            self.wfile.write(f"{len(b):x}\r\n".encode() + b + b"\r\n")
            self.wfile.flush()

        for n, (name, data) in enumerate(events):
            if fail_after and n == fail_after:
                chunk(b"event: content_block_delta\ndata: {\"type\": \"content_bl")
                self.close_connection = True
                return  # truncated event, then the connection closes
            try:
                chunk(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())
            except (BrokenPipeError, ConnectionResetError):
                return  # client stopped reading early (a test case, not an error)
            if delay:
                time.sleep(delay)
        try:
            self.wfile.write(b"0\r\n\r\n")  # final chunk: the body is complete
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True

    def log_message(self, *args):  # keep test output quiet
        pass


def serve(port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"mock anthropic on http://127.0.0.1:{port}")
    serve(port).serve_forever()
