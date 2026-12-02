"""Independent cross-check (REVIEW.md): a reduced set of OTLP limit probes with fresh service names.

Run with /tmp/ind-newrelic-openllmetry-venv/bin/python (needs opentelemetry-proto).
Reuses send_raw_otlp() from test_limits.py.
"""

import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import nr_common
from test_limits import send_raw_otlp

RUN_ID = "rv" + time.strftime("%m%d%H%M%S")


def main():
    t0 = int(time.time() * 1000)
    attrlen = [
        ("ascii_4095", "A" * 4095),
        ("ascii_4096", "A" * 4096),
        ("zh_4095", "中" * 4095),
        ("zh_4096", "中" * 4096),
        ("emoji_2047", "😀" * 2047),
        ("emoji_2048", "😀" * 2048),
        ("json_5000", json.dumps({"role": "user", "text": "x" * 5000})),
    ]
    attrcnt = [(f"a_{i:03d}", i) for i in range(140)] + [("gen_ai.usage.input_tokens", 777)]
    sent = {
        "attrlen": send_raw_otlp(f"nrrv-lim-{RUN_ID}-attrlen", "attrlen", attrlen),
        "attrcnt": send_raw_otlp(f"nrrv-lim-{RUN_ID}-attrcnt", "attrcnt", attrcnt),
    }
    # 1,000,000 < 1,020,000 < 1,048,576 discriminates "1 MB = 10^6" vs "1 MiB"
    for label, sz, gz in [("raw_1020k", 1_020_000, False), ("raw_1050k", 1_050_000, False), ("gzip_5000k", 5_000_000, True)]:
        sent[label] = send_raw_otlp(f"nrrv-lim-{RUN_ID}-{label}", label, [("big_blob", "B" * sz), ("gen_ai.usage.input_tokens", 42)], use_gzip=gz)
    for k, v in sent.items():
        print(k, {x: v.get(x) for x in ("raw_bytes", "wire_bytes", "http_status", "resp_body")}, flush=True)

    time.sleep(40)
    _, rows, _ = nr_common.wait_for_nrql(
        f"FROM Span SELECT * WHERE service.name LIKE 'nrrv-lim-{RUN_ID}-%' SINCE 1 hour ago LIMIT MAX", min_rows=4, timeout=120, poll_interval=6)
    by = {r.get("service.name"): r for r in rows or []}
    rep = {"run_id": RUN_ID, "sent": {k: {x: v.get(x) for x in ("raw_bytes", "wire_bytes", "http_status", "resp_body")} for k, v in sent.items()}}

    sp = by.get(f"nrrv-lim-{RUN_ID}-attrlen") or {}
    rep["attrlen"] = {}
    for k, orig in attrlen:
        got = sp.get(k)
        if isinstance(got, str):
            item = {"sent_chars": len(orig), "got_chars": len(got), "got_utf16": len(got.encode("utf-16-le")) // 2,
                    "got_utf8_bytes": len(got.encode("utf-8")), "fffd": "\ufffd" in got, "intact": got == orig}
            if k == "json_5000":
                try:
                    json.loads(got)
                    item["valid_json"] = True
                except json.JSONDecodeError:
                    item["valid_json"] = False
            rep["attrlen"][k] = item
        else:
            rep["attrlen"][k] = {"got": got}

    sp = by.get(f"nrrv-lim-{RUN_ID}-attrcnt") or {}
    a = sorted(k for k in sp if k.startswith("a_"))
    rep["attrcnt"] = {"stored": bool(sp), "a_keys": len(a), "first": a[:1], "last": a[-1:], "gen_ai.usage.input_tokens": sp.get("gen_ai.usage.input_tokens")}

    rep["payload_presence"] = {}
    for label in ("raw_1020k", "raw_1050k", "gzip_5000k"):
        s = by.get(f"nrrv-lim-{RUN_ID}-{label}")
        rep["payload_presence"][label] = {"stored": bool(s), "big_blob_chars": len(s["big_blob"]) if s and "big_blob" in s else None,
                                          "token": s.get("gen_ai.usage.input_tokens") if s else None}

    _, errs, _ = nr_common.nerdgraph_nrql(
        f"FROM NrIntegrationError SELECT message, attributeName, level, category, name WHERE timestamp >= {t0} SINCE 1 hour ago LIMIT 100")
    rep["integration_errors"] = [nr_common.sanitize_record(e) for e in (errs or [])]
    with open(os.path.join(HERE, "review_raw_limits.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=2, ensure_ascii=False)
    print(json.dumps(rep, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
