"""Jaeger v2.23.0 补充边界探测：
1. 相同 (trace_id, span_id) + 相同 name/时间戳，仅 token 属性不同时是否并存
2. 相同 (trace_id, span_id) + 相同 name/属性，仅 endTimeUnixNano 差 1 ns 时是否并存
3. 单条 trace 含 2 个 12 MiB span（合计 > 24 MiB）经 HTTP Query API 一次性读回
"""

from __future__ import annotations

import json
import socket
import subprocess
import time
import urllib.request

IMAGE = "jaegertracing/jaeger:2.23.0"
CONTAINER_NAME = "ind-jaeger-extra"
HOST_OTLP_HTTP = 41218
HOST_QUERY_HTTP = 41286


def main() -> None:
    subprocess.run(["docker", "rm", "-f", "-v", CONTAINER_NAME], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        subprocess.run(
            [
                "docker", "run", "-d", "--name", CONTAINER_NAME,
                "-p", f"127.0.0.1:{HOST_OTLP_HTTP}:4318",
                "-p", f"127.0.0.1:{HOST_QUERY_HTTP}:16686",
                IMAGE,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        for _ in range(50):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", HOST_OTLP_HTTP)) == 0:
                    break
            time.sleep(0.2)
        time.sleep(1.0)

        def post(payload: dict) -> None:
            req = urllib.request.Request(
                f"http://127.0.0.1:{HOST_OTLP_HTTP}/v1/traces",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=30).read()

        now = int(time.time() * 1e9)

        # 1. 相同 (trace_id, span_id, name, timestamps)，仅 token 属性不同
        tid1 = "eeee0000000000000000000000000001"
        sid1 = "eeee000000000001"
        for tok in (100, 200):
            post({
                "resourceSpans": [{
                    "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "dup-same-name"}}]},
                    "scopeSpans": [{
                        "scope": {"name": "s"},
                        "spans": [{
                            "traceId": tid1,
                            "spanId": sid1,
                            "name": "identical-name",
                            "startTimeUnixNano": str(now - 1000),
                            "endTimeUnixNano": str(now),
                            "attributes": [{"key": "gen_ai.usage.input_tokens", "value": {"intValue": str(tok)}}],
                        }],
                    }],
                }]
            })
        time.sleep(0.3)
        v3 = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{HOST_QUERY_HTTP}/api/v3/traces/{tid1}").read())
        spans1 = [sp for rs in v3["result"]["resourceSpans"] for ss in rs["scopeSpans"] for sp in ss["spans"]]
        print("same_name_diff_attr:", len(spans1), [(sp["name"], sp["attributes"]) for sp in spans1])

        # 2. 相同 (trace_id, span_id, name, attrs)，仅 endTimeUnixNano 差 1 ns
        tid2 = "eeee0000000000000000000000000002"
        sid2 = "eeee000000000002"
        for dt in (0, 1):
            post({
                "resourceSpans": [{
                    "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "dup-diff-time"}}]},
                    "scopeSpans": [{
                        "scope": {"name": "s"},
                        "spans": [{
                            "traceId": tid2,
                            "spanId": sid2,
                            "name": "identical-name",
                            "startTimeUnixNano": str(now - 1000),
                            "endTimeUnixNano": str(now + dt),
                            "attributes": [{"key": "gen_ai.usage.input_tokens", "value": {"intValue": "100"}}],
                        }],
                    }],
                }]
            })
        time.sleep(0.3)
        v3_2 = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{HOST_QUERY_HTTP}/api/v3/traces/{tid2}").read())
        spans2 = [sp for rs in v3_2["result"]["resourceSpans"] for ss in rs["scopeSpans"] for sp in ss["spans"]]
        print("same_attr_diff_end_1ns:", len(spans2))

        # 3. 同一 trace 含 2 个 12 MiB span（合计 > 24 MiB）分两次写入并一次读回
        tid3 = "eeee0000000000000000000000000003"
        for i in (1, 2):
            post({
                "resourceSpans": [{
                    "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "big-trace-24m"}}]},
                    "scopeSpans": [{
                        "scope": {"name": "s"},
                        "spans": [{
                            "traceId": tid3,
                            "spanId": f"eeee00000000001{i}",
                            "name": f"big-{i}",
                            "startTimeUnixNano": str(now - 1000),
                            "endTimeUnixNano": str(now),
                            "attributes": [{"key": "gen_ai.input.messages", "value": {"stringValue": "B" * (12 * 1024 * 1024)}}],
                        }],
                    }],
                }]
            })
        time.sleep(0.5)
        body3 = urllib.request.urlopen(f"http://127.0.0.1:{HOST_QUERY_HTTP}/api/v3/traces/{tid3}", timeout=30).read()
        v3_3 = json.loads(body3)
        spans3 = [sp for rs in v3_3["result"]["resourceSpans"] for ss in rs["scopeSpans"] for sp in ss["spans"]]
        print(
            "24mib_trace_v3_read_bytes:", len(body3),
            "spans:", len(spans3),
            "attr_lens:", [len(sp["attributes"][0]["value"]["stringValue"]) for sp in spans3],
        )
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", CONTAINER_NAME], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
