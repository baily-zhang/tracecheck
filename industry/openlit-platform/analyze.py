"""Analyze raw_backend.json from OpenLIT Platform ClickHouse."""
import json
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent
data = json.loads((OUT_DIR / "raw_backend.json").read_text())

for block in data:
    prov = block["provider"]
    stack = block["stack"]
    print(f"\n==================== {prov} / {stack} ====================")
    for c in block["cases"]:
        case = c["case"]
        print(f"  Case: {case} (sent={len(c['sent_spans'])}, stored={len(c['stored_spans'])}, err={c['error']})")
        for s in c["stored_spans"]:
            attrs = s["SpanAttributes"]
            usage_attrs = {
                k: v
                for k, v in attrs.items()
                if (
                    any(x in k for x in ("token", "cost", "usage", "model", "operation", "provider"))
                    or k == "gen_ai.system"
                )
                and "instruction" not in k
                and "message" not in k
                and "input.value" not in k
                and "output.value" not in k
                and "time_per_output" not in k
                and "max_tokens" not in k
            }
            scope = s["ScopeName"]
            name = s["SpanName"]
            parent = (s["ParentSpanId"] or "ROOT")[:8]
            print(f"    [{scope}] {name} (parent={parent}) -> {json.dumps(usage_attrs, sort_keys=True)}")
