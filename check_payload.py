"""Large payloads: how big do spans get, and is content truncated?

Each case makes three calls: small, LARGE (text or base64 image), small.
Prints, per usage span, the total attribute size and the largest attribute.
Backend survival is checked by backend_payload.py.

Usage: python check_payload.py
"""

import threading

import mock_anthropic
from check import run

STACKS = {
    "sdk-native": ([], [], "payload"),
    "openllmetry": (["openllmetry.anthropic"], ["opentelemetry-instrumentation-anthropic"], "payload"),
    "openinference": (["openinference.anthropic"], ["openinference-instrumentation-anthropic"], "payload"),
}


def mb(n: int) -> str:
    return f"{n / 1e6:.2f} MB" if n >= 1e5 else f"{n / 1e3:.1f} KB"


def main() -> None:
    server = mock_anthropic.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    rows = []
    for name, stack in STACKS.items():
        for r in run(name, base_url, stack=stack):
            usage = [s for s in r["spans"] if s["attributes"]]
            # the large call is the 2nd of 3; spans finish in call order per scope
            for scope in sorted({s["scope"] for s in usage}):
                mine = [s for s in usage if s["scope"] == scope]
                big = max(mine, key=lambda s: s["attr_bytes"])
                small = min(mine, key=lambda s: s["attr_bytes"])
                rows.append((r["case"], name, scope, len(mine), small["attr_bytes"], big["attr_bytes"],
                             big["max_attr"], r["error"]))
    print("| case | stack | scope | usage spans | small span | large span | largest attribute | error |")
    print("|---|---|---|---|---|---|---|---|")
    for case, name, scope, n, sm, bg, (ml, mk), err in rows:
        print(f"| {case} | {name} | {scope} | {n} | {mb(sm)} | {mb(bg)} | `{mk}` {mb(ml)} | {err or ''} |")


if __name__ == "__main__":
    main()
