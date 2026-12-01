"""Realistic Anthropic Messages API mock variant for Helicone re-testing.

Lives strictly under industry/helicone/ without modifying the repository root's
mock_anthropic.py. Reuses mock_anthropic.SCENARIOS ground-truth token counts,
while aligning two response format details with the real Anthropic Messages API:

1. Always attaches `usage.cache_creation: {ephemeral_5m_input_tokens,
   ephemeral_1h_input_tokens}` to non-streaming responses and SSE `message_start`
   (real API responses always carry this breakdown; `message_delta` in
   `cumulative` mode repeats cumulative top-level counts without the TTL
   sub-object, matching root mock_anthropic.py L158).
   Pass header `x-tracecheck-compat-no-cache-creation: 1` to omit the sub-object
   on 5m scenarios (emulating legacy/compatible upstreams).

2. Resolves un-dated Anthropic model aliases to their dated snapshot IDs in the
   response `model` field (both JSON and SSE `message_start.message.model`),
   matching real Anthropic API behavior.
   Pass header `x-tracecheck-echo-alias-model: 1` to echo the requested alias
   verbatim (emulating compatible upstreams that do not expand aliases).
"""

import itertools
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/tracecheck")
import mock_anthropic  # noqa: E402

ALIAS_TO_DATED = {
    "claude-sonnet-4-5": "claude-sonnet-4-5-20250929",
    "claude-haiku-4-5": "claude-haiku-4-5-20251001",
    "claude-opus-4-5": "claude-opus-4-5-20251101",
}

_counter = itertools.count(1)


def build_usage(scenario: str, omit_5m_subobj: bool = False) -> dict:
    base = dict(mock_anthropic.SCENARIOS[scenario])
    if "cache_creation" in base:
        base["cache_creation"] = dict(base["cache_creation"])
    elif not omit_5m_subobj:
        cw = base.get("cache_creation_input_tokens", 0)
        base["cache_creation"] = {
            "ephemeral_5m_input_tokens": cw,
            "ephemeral_1h_input_tokens": 0,
        }
    return base


def resolve_response_model(req_model: str, echo_alias: bool = False) -> str:
    if echo_alias:
        return req_model
    return ALIAS_TO_DATED.get(req_model, req_model)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        length = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")

        scenario = self.headers.get("x-tracecheck-scenario", "cache_read")
        omit_5m_subobj = self.headers.get("x-tracecheck-compat-no-cache-creation") == "1"
        echo_alias = self.headers.get("x-tracecheck-echo-alias-model") == "1"

        tool_call = False
        if scenario == "agent":
            has_result = any(
                isinstance(m.get("content"), list)
                and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in m["content"])
                for m in body.get("messages", [])
            )
            scenario = "agent_step2" if has_result else "agent_step1"
            tool_call = not has_result

        usage = build_usage(scenario, omit_5m_subobj=omit_5m_subobj)
        msg_id = f"msg_mock_{next(_counter)}"
        req_model = body.get("model", "claude-mock")
        resp_model = resolve_response_model(req_model, echo_alias=echo_alias)

        if body.get("stream"):
            delta_style = self.headers.get("x-tracecheck-delta-style", "output_only")
            delay = float(self.headers.get("x-tracecheck-event-delay", "0"))
            fail_after = int(self.headers.get("x-tracecheck-fail-after", "0"))
            self._stream(msg_id, resp_model, usage, delta_style, tool_call, delay, fail_after)
            return

        resp = {
            "id": msg_id,
            "type": "message",
            "role": "assistant",
            "model": resp_model,
            "content": (
                [{"type": "thinking", "thinking": mock_anthropic.THINKING, "signature": mock_anthropic.SIGNATURE}]
                if "output_tokens_details" in usage
                else []
            )
            + ([mock_anthropic.TOOL_USE] if tool_call else [{"type": "text", "text": "mock reply"}]),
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

    def _stream(
        self,
        msg_id: str,
        model: str,
        usage: dict,
        delta_style: str,
        tool_call: bool = False,
        delay: float = 0.0,
        fail_after: int = 0,
    ):
        start_usage = {k: v for k, v in usage.items() if k != "output_tokens_details"}
        start_usage["output_tokens"] = 1
        delta_usage = {"output_tokens": usage["output_tokens"]}
        if "output_tokens_details" in usage:
            delta_usage["output_tokens_details"] = usage["output_tokens_details"]
        if delta_style == "cumulative":
            # Real message_delta repeats cumulative counts without the TTL breakdown sub-object.
            delta_usage = {k: v for k, v in usage.items() if k != "cache_creation"}

        blocks = []
        if "output_tokens_details" in usage:
            blocks += [
                (
                    "content_block_start",
                    {
                        "type": "content_block_start",
                        "index": 0,
                        "content_block": {"type": "thinking", "thinking": "", "signature": ""},
                    },
                ),
                (
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "thinking_delta", "thinking": mock_anthropic.THINKING},
                    },
                ),
                (
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "signature_delta", "signature": mock_anthropic.SIGNATURE},
                    },
                ),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ]
        t = 1 if blocks else 0
        if tool_call:
            blocks += [
                (
                    "content_block_start",
                    {
                        "type": "content_block_start",
                        "index": t,
                        "content_block": {**mock_anthropic.TOOL_USE, "input": {}},
                    },
                ),
                (
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": t,
                        "delta": {
                            "type": "input_json_delta",
                            "partial_json": json.dumps(mock_anthropic.TOOL_USE["input"]),
                        },
                    },
                ),
                ("content_block_stop", {"type": "content_block_stop", "index": t}),
            ]
        else:
            blocks += [
                (
                    "content_block_start",
                    {
                        "type": "content_block_start",
                        "index": t,
                        "content_block": {"type": "text", "text": ""},
                    },
                ),
                (
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": t,
                        "delta": {"type": "text_delta", "text": "mock "},
                    },
                ),
                (
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": t,
                        "delta": {"type": "text_delta", "text": "reply"},
                    },
                ),
                ("content_block_stop", {"type": "content_block_stop", "index": t}),
            ]

        events = [
            (
                "message_start",
                {
                    "type": "message_start",
                    "message": {
                        "id": msg_id,
                        "type": "message",
                        "role": "assistant",
                        "model": model,
                        "content": [],
                        "stop_reason": None,
                        "stop_sequence": None,
                        "usage": start_usage,
                    },
                },
            ),
            *blocks,
            (
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "tool_use" if tool_call else "end_turn", "stop_sequence": None},
                    "usage": delta_usage,
                },
            ),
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
                chunk(b'event: content_block_delta\ndata: {"type": "content_bl')
                self.close_connection = True
                return
            try:
                chunk(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())
            except (BrokenPipeError, ConnectionResetError):
                return
            if delay:
                time.sleep(delay)
        try:
            self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True

    def log_message(self, *args):
        pass


def serve(port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
