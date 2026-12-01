"""Jaeger v2.23.0 — 最小场景集（属性保留 + 重复 span 行为）测试脚本。

严格遵守 industry/PROTOCOL.md：
- 只使用宿主机独占端口范围 41200-41299
- 容器名全部以 ind-jaeger- 开头，结束后用 docker rm -f -v 清理
- 复用项目根目录的 check.py / check_openai.py / check_gemini.py / mock_*.py，不修改它们
- 将结果写入 industry/jaeger/scenarios_raw.json
"""

from __future__ import annotations

import datetime
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))

import check  # noqa: E402
import check_gemini  # noqa: E402
import check_openai  # noqa: E402
import mock_anthropic  # noqa: E402
import mock_gemini  # noqa: E402
import mock_openai  # noqa: E402

IMAGE = "jaegertracing/jaeger:2.23.0"
CONTAINER_NAME = "ind-jaeger-scenarios"

# 独占宿主机端口范围：41200-41299
HOST_OTLP_GRPC = 41217
HOST_OTLP_HTTP = 41218
HOST_QUERY_HTTP = 41286
HOST_QUERY_GRPC = 41285
MOCK_ANTHROPIC_PORT = 41251
MOCK_OPENAI_PORT = 41252
MOCK_GEMINI_PORT = 41253

OTLP_HTTP_URL = f"http://127.0.0.1:{HOST_OTLP_HTTP}/v1/traces"
OTLP_GRPC_URL = f"http://127.0.0.1:{HOST_OTLP_GRPC}"
QUERY_HTTP_BASE = f"http://127.0.0.1:{HOST_QUERY_HTTP}"


def wait_port(host: str, port: int, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            if s.connect_ex((host, port)) == 0:
                return
        time.sleep(0.2)
    raise TimeoutError(f"Port {host}:{port} not ready in {timeout}s")


def remove_container(name: str) -> None:
    subprocess.run(
        ["docker", "rm", "-f", "-v", name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def start_jaeger(name: str = CONTAINER_NAME) -> None:
    remove_container(name)
    subprocess.run(
        [
            "docker", "run", "-d",
            "--name", name,
            "-p", f"127.0.0.1:{HOST_OTLP_GRPC}:4317",
            "-p", f"127.0.0.1:{HOST_OTLP_HTTP}:4318",
            "-p", f"127.0.0.1:{HOST_QUERY_HTTP}:16686",
            "-p", f"127.0.0.1:{HOST_QUERY_GRPC}:16685",
            IMAGE,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    wait_port("127.0.0.1", HOST_OTLP_GRPC)
    wait_port("127.0.0.1", HOST_OTLP_HTTP)
    wait_port("127.0.0.1", HOST_QUERY_HTTP)
    time.sleep(1.0)


def parse_otlp_value(val: dict):
    if not isinstance(val, dict):
        return None
    if "intValue" in val:
        return int(val["intValue"])
    if "doubleValue" in val:
        return float(val["doubleValue"])
    if "stringValue" in val:
        return val["stringValue"]
    if "boolValue" in val:
        return bool(val["boolValue"])
    if "arrayValue" in val:
        return [parse_otlp_value(v) for v in val["arrayValue"].get("values", [])]
    if "kvlistValue" in val:
        return {kv["key"]: parse_otlp_value(kv["value"]) for kv in val["kvlistValue"].get("values", [])}
    return val


def parse_v3_response(data: dict) -> list[dict]:
    """将 Jaeger /api/v3/traces 返回的 OTLP JSON 解析为 span 列表。"""
    spans = []
    rs_list = (data.get("result") or {}).get("resourceSpans") or []
    for rs in rs_list:
        res_attrs = {
            kv["key"]: parse_otlp_value(kv.get("value", {}))
            for kv in (rs.get("resource") or {}).get("attributes", [])
        }
        service_name = res_attrs.get("service.name", "")
        for ss in rs.get("scopeSpans") or []:
            scope = (ss.get("scope") or {}).get("name", "")
            for sp in ss.get("spans") or []:
                attrs = {}
                attr_types = {}
                for kv in sp.get("attributes") or []:
                    k = kv["key"]
                    v = kv.get("value", {})
                    attrs[k] = parse_otlp_value(v)
                    attr_types[k] = next(iter(v.keys()), "unknown") if isinstance(v, dict) else type(v).__name__
                spans.append({
                    "trace_id": sp.get("traceId", "").lower(),
                    "span_id": sp.get("spanId", "").lower(),
                    "parent_span_id": sp.get("parentSpanId", "").lower() or None,
                    "name": sp.get("name", ""),
                    "scope": scope,
                    "service": service_name,
                    "attributes": attrs,
                    "attr_types": attr_types,
                })
    return spans


def query_v3_trace(trace_id: str) -> list[dict]:
    url = f"{QUERY_HTTP_BASE}/api/v3/traces/{trace_id}"
    with urllib.request.urlopen(url, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))
    return parse_v3_response(data)


def query_v2_trace(trace_id: str) -> dict:
    url = f"{QUERY_HTTP_BASE}/api/traces/{trace_id}"
    with urllib.request.urlopen(url, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def query_v3_by_service(service_name: str, minutes: int = 30) -> list[dict]:
    now = datetime.datetime.now(datetime.timezone.utc)
    t0 = (now - datetime.timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")
    t1 = (now + datetime.timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")
    qs = urllib.parse.urlencode({
        "query.service_name": service_name,
        "query.start_time_min": t0,
        "query.start_time_max": t1,
        "query.search_depth": "1000",
    })
    url = f"{QUERY_HTTP_BASE}/api/v3/traces?{qs}"
    with urllib.request.urlopen(url, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))
    return parse_v3_response(data)


def run_with_env(
    env_overrides: dict[str, str],
    name: str,
    base_url: str,
    extra_pkgs: list[str],
    stack: tuple | None = None,
) -> tuple[list[dict], str]:
    old_env = {}
    keys_to_clear = [
        "TRACECHECK_OTLP_ENDPOINT",
        "TRACECHECK_OTLP_PROTOCOL",
        "TRACECHECK_BATCH",
        "TRACECHECK_ONLY",
        "TRACECHECK_OUTER_SPAN",
        "TRACECHECK_PROJECT",
        "OTEL_EXPORTER_OTLP_TRACES_HEADERS",
    ]
    for k in set(keys_to_clear) | set(env_overrides):
        old_env[k] = os.environ.get(k)
        os.environ.pop(k, None)
    os.environ.update(env_overrides)
    stderr_buf: list[str] = []
    old_cwd = os.getcwd()
    try:
        os.chdir(REPO_ROOT)
        res = check.run(name, base_url, extra_pkgs=extra_pkgs, stack=stack, stderr=stderr_buf)
        return res, (stderr_buf[0] if stderr_buf else "")
    finally:
        os.chdir(old_cwd)
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def extract_token_attrs(attrs: dict) -> dict:
    return {k: v for k, v in attrs.items() if "token" in k}


def verify_case_in_jaeger(case_result: dict) -> dict:
    """将发送侧 InMemorySpanExporter 捕获的 span 与 Jaeger v3 Query API 读回的 span 逐项比对。"""
    sent_spans = case_result["spans"]
    trace_ids = sorted({s["trace"] for s in sent_spans})
    fetched_spans: list[dict] = []
    for tid in trace_ids:
        fetched_spans.extend(query_v3_trace(tid))

    sent_by_id = {s["id"]: s for s in sent_spans}
    fetched_by_id = {}
    for fs in fetched_spans:
        fetched_by_id.setdefault(fs["span_id"], []).append(fs)

    diffs = []
    stored_token_details = []
    for s in sent_spans:
        sid = s["id"]
        matches = fetched_by_id.get(sid, [])
        if len(matches) != 1:
            diffs.append(f"span {sid}: sent 1, fetched {len(matches)}")
            continue
        fs = matches[0]
        got_tokens = extract_token_attrs(fs["attributes"])
        sent_tokens = s["attributes"]
        if got_tokens != sent_tokens:
            diffs.append(f"span {sid} token attr mismatch: sent={sent_tokens} vs fetched={got_tokens}")
        if fs["scope"] != (s["scope"] or ""):
            diffs.append(f"span {sid} scope mismatch: sent={s['scope']} vs fetched={fs['scope']}")
        stored_token_details.append({
            "trace_id": fs["trace_id"],
            "span_id": fs["span_id"],
            "name": fs["name"],
            "scope": fs["scope"],
            "token_attrs": got_tokens,
            "all_attr_keys": sorted(fs["attributes"].keys()),
            "attr_types_sample": {k: fs["attr_types"][k] for k in got_tokens},
        })

    # 也检查兼容旧版 /api/traces/{trace_id}
    v2_compat_notes = []
    for tid in trace_ids[:1]:
        v2 = query_v2_trace(tid)
        v2_spans = (v2.get("data") or [{}])[0].get("spans", [])
        v2_tags_map = {
            sp["spanID"]: {t["key"]: (t["type"], t["value"]) for t in sp.get("tags", [])}
            for sp in v2_spans
        }
        for s in sent_spans:
            if s["trace"] == tid and s["id"] in v2_tags_map:
                tags = v2_tags_map[s["id"]]
                for k, v in s["attributes"].items():
                    if k not in tags:
                        v2_compat_notes.append(f"v2 missing tag {k}")
                    elif tags[k][1] != v:
                        v2_compat_notes.append(f"v2 tag {k} value={tags[k]} != {v}")

    return {
        "case": case_result["case"],
        "scenario": case_result["scenario"],
        "error": case_result["error"],
        "sent_span_count": len(sent_spans),
        "sent_trace_count": len(trace_ids),
        "fetched_span_count": len(fetched_spans),
        "fetched_trace_count": len({fs["trace_id"] for fs in fetched_spans}),
        "exact_match": (len(diffs) == 0 and len(sent_spans) == len(fetched_spans)),
        "diffs": diffs,
        "v2_compat_notes": v2_compat_notes,
        "stored_spans": stored_token_details,
    }


def test_duplicate_span_protocol_level() -> dict:
    """专门验证协议级重复 span（相同 trace_id + 相同 span_id）以及 Jaeger v2 内存存储的行为。"""
    now = int(time.time() * 1e9)
    results = {}

    def post_otlp(payload: dict) -> tuple[int, str]:
        req = urllib.request.Request(
            OTLP_HTTP_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read().decode("utf-8")

    # (a) 同一 OTLP batch 中发送两个完全相同的 (trace_id, span_id)
    tid_a = "aaaa0000000000000000000000000001"
    sid_a = "aaaa000000000001"
    span_a = {
        "traceId": tid_a,
        "spanId": sid_a,
        "name": "dup-same-batch",
        "kind": 3,
        "startTimeUnixNano": str(now - 5_000_000),
        "endTimeUnixNano": str(now),
        "attributes": [
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "1954"}},
            {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "123"}},
        ],
    }
    st, body = post_otlp({
        "resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "dup-test-a"}}]},
            "scopeSpans": [{"scope": {"name": "dup.test"}, "spans": [span_a, span_a]}],
        }]
    })
    time.sleep(0.3)
    got_v3 = query_v3_trace(tid_a)
    got_v2 = query_v2_trace(tid_a)
    results["same_batch_identical_span_id"] = {
        "post_status": st,
        "sent_spans": 2,
        "v3_stored_spans": len(got_v3),
        "v2_stored_spans": len((got_v2.get("data") or [{}])[0].get("spans", [])),
        "v2_warnings": (got_v2.get("data") or [{}])[0].get("warnings"),
        "v2_span_warnings": [sp.get("warnings") for sp in (got_v2.get("data") or [{}])[0].get("spans", [])],
        "v3_tokens": [extract_token_attrs(s["attributes"]) for s in got_v3],
    }

    # (b) 两次独立 OTLP POST 重发完全相同的 (trace_id, span_id)
    tid_b = "bbbb0000000000000000000000000002"
    sid_b = "bbbb000000000002"
    span_b = {
        "traceId": tid_b,
        "spanId": sid_b,
        "name": "dup-two-posts-identical",
        "kind": 3,
        "startTimeUnixNano": str(now - 5_000_000),
        "endTimeUnixNano": str(now),
        "attributes": [
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "1954"}},
            {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "123"}},
        ],
    }
    for _ in range(2):
        post_otlp({
            "resourceSpans": [{
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "dup-test-b"}}]},
                "scopeSpans": [{"scope": {"name": "dup.test"}, "spans": [span_b]}],
            }]
        })
    time.sleep(0.3)
    got_v3 = query_v3_trace(tid_b)
    got_v2 = query_v2_trace(tid_b)
    results["two_posts_identical_span_id"] = {
        "sent_spans": 2,
        "v3_stored_spans": len(got_v3),
        "v2_stored_spans": len((got_v2.get("data") or [{}])[0].get("spans", [])),
        "v2_warnings": (got_v2.get("data") or [{}])[0].get("warnings"),
        "v2_span_warnings": [sp.get("warnings") for sp in (got_v2.get("data") or [{}])[0].get("spans", [])],
        "v3_tokens": [extract_token_attrs(s["attributes"]) for s in got_v3],
    }

    # (c) 两次独立 OTLP POST 发送相同 (trace_id, span_id) 但不同属性值（检验是覆盖还是两条并存）
    tid_c = "cccc0000000000000000000000000003"
    sid_c = "cccc000000000003"
    for tok in (100, 200):
        span_c = {
            "traceId": tid_c,
            "spanId": sid_c,
            "name": f"dup-diff-attrs-{tok}",
            "kind": 3,
            "startTimeUnixNano": str(now - 5_000_000),
            "endTimeUnixNano": str(now),
            "attributes": [
                {"key": "gen_ai.usage.input_tokens", "value": {"intValue": str(tok)}},
            ],
        }
        post_otlp({
            "resourceSpans": [{
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "dup-test-c"}}]},
                "scopeSpans": [{"scope": {"name": "dup.test"}, "spans": [span_c]}],
            }]
        })
    time.sleep(0.3)
    got_v3 = query_v3_trace(tid_c)
    got_v2 = query_v2_trace(tid_c)
    results["two_posts_same_span_id_diff_attrs"] = {
        "sent_spans": 2,
        "v3_stored_spans": len(got_v3),
        "v2_stored_spans": len((got_v2.get("data") or [{}])[0].get("spans", [])),
        "v2_span_warnings": [sp.get("warnings") for sp in (got_v2.get("data") or [{}])[0].get("spans", [])],
        "v3_names_and_tokens": [
            {"name": s["name"], "tokens": extract_token_attrs(s["attributes"])}
            for s in got_v3
        ],
    }

    # (d) 特殊属性类型保真测试（int64 / double / bool / string / arrayValue / kvlistValue / 含点号与中文键）
    tid_d = "dddd0000000000000000000000000004"
    sid_d = "dddd000000000004"
    span_d = {
        "traceId": tid_d,
        "spanId": sid_d,
        "name": "attr-types-fidelity",
        "kind": 3,
        "startTimeUnixNano": str(now - 5_000_000),
        "endTimeUnixNano": str(now),
        "attributes": [
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "1954"}},
            {"key": "gen_ai.usage.cache_read.input_tokens", "value": {"intValue": "1900"}},
            {"key": "gen_ai.usage.cache_write.input_tokens", "value": {"intValue": "13"}},
            {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "123"}},
            {"key": "gen_ai.usage.reasoning.output_tokens", "value": {"intValue": "650"}},
            {"key": "anthropic.usage.cache_creation.ephemeral_1h_input_tokens", "value": {"intValue": "1900"}},
            {"key": "test.double", "value": {"doubleValue": 0.058096}},
            {"key": "test.bool", "value": {"boolValue": True}},
            {"key": "test.array", "value": {"arrayValue": {"values": [{"stringValue": "x"}, {"intValue": "42"}]}}},
            {"key": "test.kvlist", "value": {"kvlistValue": {"values": [{"key": "nested", "value": {"stringValue": "ok"}}]}}},
        ],
    }
    post_otlp({
        "resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "attr-types-test"}}]},
            "scopeSpans": [{"scope": {"name": "attr.test"}, "spans": [span_d]}],
        }]
    })
    time.sleep(0.3)
    got_v3 = query_v3_trace(tid_d)
    got_v2 = query_v2_trace(tid_d)
    results["attr_types_fidelity"] = {
        "v3_attrs": got_v3[0]["attributes"] if got_v3 else {},
        "v3_types": got_v3[0]["attr_types"] if got_v3 else {},
        "v2_tags": (got_v2.get("data") or [{}])[0].get("spans", [{}])[0].get("tags", []),
    }

    return results


def main() -> None:
    # 启动本地 mock 服务器（仅用 41200-41299 范围端口）
    srv_anth = mock_anthropic.serve(MOCK_ANTHROPIC_PORT)
    srv_oai = mock_openai.serve(MOCK_OPENAI_PORT)
    srv_gem = mock_gemini.serve(MOCK_GEMINI_PORT)
    for srv in (srv_anth, srv_oai, srv_gem):
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    anth_url = f"http://127.0.0.1:{MOCK_ANTHROPIC_PORT}"
    oai_url = f"http://127.0.0.1:{MOCK_OPENAI_PORT}"
    gem_url = f"http://127.0.0.1:{MOCK_GEMINI_PORT}"

    all_output: dict = {
        "image": IMAGE,
        "ports": {
            "otlp_grpc": HOST_OTLP_GRPC,
            "otlp_http": HOST_OTLP_HTTP,
            "query_http": HOST_QUERY_HTTP,
            "query_grpc": HOST_QUERY_GRPC,
        },
        "anthropic": {},
        "anthropic_outer_span": {},
        "anthropic_grpc_crosscheck": {},
        "openai": {},
        "gemini": {},
        "protocol_duplicate_and_types": {},
    }

    try:
        print(f"==> Starting {IMAGE} ({CONTAINER_NAME}) with default all-in-one memory config...", flush=True)
        start_jaeger(CONTAINER_NAME)

        # 1. Anthropic 最小场景集（5 个场景 × openllmetry, openinference）via OTLP/HTTP
        anth_only = "create/cache_write,create/cache_read,create_stream/cumulative,create/thinking,create/cache_write_1h"
        for stack_name in ("openllmetry", "openinference"):
            print(f"==> Running Anthropic [{stack_name}] via OTLP/HTTP ...", flush=True)
            results, stderr = run_with_env(
                {
                    "TRACECHECK_OTLP_ENDPOINT": OTLP_HTTP_URL,
                    "TRACECHECK_ONLY": anth_only,
                },
                name=stack_name,
                base_url=anth_url,
                extra_pkgs=["opentelemetry-exporter-otlp-proto-http"],
            )
            # 过滤精确匹配（避免 create/cache_write 顺带匹配 create/cache_write_mixed 或 create_stream/cache_write_1h）
            wanted_ids = set(anth_only.split(","))
            time.sleep(0.5)
            verified = []
            for r in results:
                if r["case"] in wanted_ids:
                    verified.append(verify_case_in_jaeger(r))
            all_output["anthropic"][stack_name] = {
                "cases": verified,
                "stderr_tail": stderr.strip()[-500:],
            }
            for v in verified:
                print(
                    f"    {v['case']:26s} sent={v['sent_span_count']} ({v['sent_trace_count']}t) "
                    f"stored={v['fetched_span_count']} ({v['fetched_trace_count']}t) match={v['exact_match']}",
                    flush=True,
                )

        # 1b. 同 trace 内兄弟重复 span（TRACECHECK_OUTER_SPAN=1，Anthropic openllmetry create/cache_read）
        print("==> Running Anthropic [openllmetry] with TRACECHECK_OUTER_SPAN=1 (sibling duplicate in 1 trace) ...", flush=True)
        results, stderr = run_with_env(
            {
                "TRACECHECK_OTLP_ENDPOINT": OTLP_HTTP_URL,
                "TRACECHECK_ONLY": "create/cache_read",
                "TRACECHECK_OUTER_SPAN": "1",
            },
            name="openllmetry",
            base_url=anth_url,
            extra_pkgs=["opentelemetry-exporter-otlp-proto-http"],
        )
        time.sleep(0.4)
        all_output["anthropic_outer_span"]["openllmetry"] = [verify_case_in_jaeger(r) for r in results]

        # 1c. OTLP/gRPC 交叉验证（Anthropic openllmetry + openinference on create/cache_write_1h）
        for stack_name in ("openllmetry", "openinference"):
            print(f"==> Cross-checking Anthropic [{stack_name}] create/cache_write_1h via OTLP/gRPC ...", flush=True)
            results, stderr = run_with_env(
                {
                    "TRACECHECK_OTLP_ENDPOINT": OTLP_GRPC_URL,
                    "TRACECHECK_OTLP_PROTOCOL": "grpc",
                    "TRACECHECK_ONLY": "create/cache_write_1h",
                },
                name=stack_name,
                base_url=anth_url,
                extra_pkgs=["opentelemetry-exporter-otlp-proto-grpc"],
            )
            time.sleep(0.4)
            verified = [verify_case_in_jaeger(r) for r in results if r["case"] == "create/cache_write_1h"]
            all_output["anthropic_grpc_crosscheck"][stack_name] = {
                "cases": verified,
                "stderr_tail": stderr.strip()[-500:],
            }

        # 2. OpenAI 最小场景集（3 个场景 × openllmetry, openinference）via OTLP/HTTP
        oai_only = "chat/cached,chat/reasoning,chat_stream_no_usage/cached"
        for stack_name in ("openllmetry", "openinference"):
            print(f"==> Running OpenAI [{stack_name}] via OTLP/HTTP ...", flush=True)
            results, stderr = run_with_env(
                {
                    "TRACECHECK_OTLP_ENDPOINT": OTLP_HTTP_URL,
                    "TRACECHECK_ONLY": oai_only,
                },
                name=stack_name,
                base_url=oai_url,
                extra_pkgs=["opentelemetry-exporter-otlp-proto-http"],
                stack=check_openai.STACKS[stack_name],
            )
            wanted_ids = set(oai_only.split(","))
            time.sleep(0.5)
            verified = [verify_case_in_jaeger(r) for r in results if r["case"] in wanted_ids]
            all_output["openai"][stack_name] = {
                "cases": verified,
                "stderr_tail": stderr.strip()[-500:],
            }
            for v in verified:
                print(
                    f"    {v['case']:28s} sent={v['sent_span_count']} stored={v['fetched_span_count']} match={v['exact_match']}",
                    flush=True,
                )

        # 3. Gemini 最小场景集（generate/thinking × openinference，另加 openllmetry 对照）via OTLP/HTTP
        gem_only = "generate/thinking"
        for stack_name in ("openinference", "openllmetry"):
            print(f"==> Running Gemini [{stack_name}] via OTLP/HTTP ...", flush=True)
            results, stderr = run_with_env(
                {
                    "TRACECHECK_OTLP_ENDPOINT": OTLP_HTTP_URL,
                    "TRACECHECK_ONLY": gem_only,
                },
                name=stack_name,
                base_url=gem_url,
                extra_pkgs=["opentelemetry-exporter-otlp-proto-http"],
                stack=check_gemini.STACKS[stack_name],
            )
            time.sleep(0.5)
            verified = [verify_case_in_jaeger(r) for r in results if r["case"] == gem_only]
            all_output["gemini"][stack_name] = {
                "cases": verified,
                "stderr_tail": stderr.strip()[-500:],
            }
            for v in verified:
                print(
                    f"    {v['case']:26s} sent={v['sent_span_count']} stored={v['fetched_span_count']} match={v['exact_match']}",
                    flush=True,
                )

        # 4. 协议级重复 span & 属性类型保真专项测试
        print("==> Running protocol-level duplicate span & attribute type fidelity tests ...", flush=True)
        all_output["protocol_duplicate_and_types"] = test_duplicate_span_protocol_level()
        print(json.dumps(all_output["protocol_duplicate_and_types"], indent=2, ensure_ascii=False))

        # 5. 检查按 service.name 查询返回的列表（确认服务汇总与 jaeger 自身 span 共存情况）
        with urllib.request.urlopen(f"{QUERY_HTTP_BASE}/api/v3/services", timeout=10) as r:
            all_output["services_recorded"] = json.loads(r.read().decode("utf-8"))

        # 抓取容器日志
        logs_proc = subprocess.run(
            ["docker", "logs", CONTAINER_NAME],
            capture_output=True,
            text=True,
            check=False,
        )
        all_output["jaeger_logs_tail"] = ((logs_proc.stdout or "") + (logs_proc.stderr or ""))[-3000:]

    finally:
        remove_container(CONTAINER_NAME)
        for srv in (srv_anth, srv_oai, srv_gem):
            srv.shutdown()

    out_path = HERE / "scenarios_raw.json"
    out_path.write_text(json.dumps(all_output, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved scenario results to {out_path}", flush=True)


if __name__ == "__main__":
    main()
