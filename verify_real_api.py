"""One real Anthropic API call, to check that the mock's stream format matches.

Prints only event types and their `usage` fields (token counts and field
names). It never prints the API key, prompt or response text.

The key is read from the ANTHROPIC_API_KEY environment variable. Set it in
your own terminal; do not paste it anywhere else.

Usage:
    export ANTHROPIC_API_KEY=...
    uv run --no-project --with anthropic python verify_real_api.py

Cost: one short request to claude-haiku-4-5, well under one US cent.
"""

import importlib.metadata
import json
import os
import sys

import anthropic

key = os.environ.get("ANTHROPIC_API_KEY")
if not key:
    if not sys.stdin.isatty():
        sys.exit("ANTHROPIC_API_KEY is not set, and this is not an interactive terminal.\n"
                 "Run this command by typing it into a terminal (not from the chat box).")
    import getpass

    key = getpass.getpass("Paste your Anthropic API key (input is hidden), then press Enter: ").strip()

client = anthropic.Anthropic(api_key=key)
print(f"anthropic SDK {importlib.metadata.version('anthropic')}")

stream = client.messages.create(
    model="claude-haiku-4-5",
    max_tokens=20,
    messages=[{"role": "user", "content": "Say hi in three words."}],
    stream=True,
)
for event in stream:
    line = {"event": event.type}
    if event.type == "message_start":
        line["usage"] = event.message.usage.model_dump(exclude_none=True)
    elif event.type == "message_delta":
        line["usage"] = event.usage.model_dump(exclude_none=True)
    print(json.dumps(line))

print("\nWhat to look for: does message_delta.usage include input_tokens and the cache fields")
print("(the mock's 'cumulative' style), or only output_tokens (the 'output_only' style)?")
