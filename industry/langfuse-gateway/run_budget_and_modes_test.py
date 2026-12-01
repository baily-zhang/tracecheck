"""Reproducible test for Langfuse AI Gateway:
1. ingestionMode="USAGE" (no I/O stored, usage/cost & Redis spend active)
2. Finding #5: spend limit enforcement across ingestionMode="NONE" vs "USAGE"
   - Reject creating new budgeted key while in NONE
   - Create $0.005/DAILY key in USAGE -> switch org to NONE -> 3 calls (>2x budget)
   - Switch org back to USAGE -> repeat calls until 429 (capture exact error & Redis spend)
   - Control: fresh $0.005/DAILY key staying in USAGE (verify baseline enforcement & rounding)
3. Finding #1 mitigation control:
   - Client OTLP -> same Langfuse with anthropic SDK default vs ANTHROPIC_OPEN_TELEMETRY=false

All temporary local secrets are generated in memory when --manage-stack is passed,
never printed to stdout, and never written to disk or JSON outputs.
Default ports are strictly within 45300-45499.

Run via:
    uv run --with openai --with anthropic --with opentelemetry-sdk \
      --with opentelemetry-exporter-otlp-proto-http \
      python3 industry/langfuse-gateway/run_budget_and_modes_test.py --manage-stack
"""

import argparse
import base64
import http.cookiejar
import json
import os
import pathlib
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import openai

DIR = pathlib.Path(__file__).resolve().parent

DEFAULT_PORTS = {
    "LF_WEB_PORT": "45300",
    "LF_GW_PORT": "45301",
    "LF_WORKER_PORT": "45302",
    "LF_MINIO_PORT": "45303",
    "LF_MINIO_CONSOLE_PORT": "45304",
    "LF_CH_HTTP_PORT": "45305",
    "LF_CH_NATIVE_PORT": "45306",
    "LF_REDIS_PORT": "45307",
    "LF_PG_PORT": "45308",
    "ANTHROPIC_BRIDGE_PORT": "45311",
    "OPENAI_BRIDGE_PORT": "45312",
    "ANTHROPIC_MOCK_PORT": "45321",
    "OPENAI_MOCK_PORT": "45322",
}


def generate_ephemeral_env(ports: dict[str, str]) -> dict[str, str]:
    """Generate ephemeral local-only secrets in memory (never logged or saved)."""
    minio_pw = secrets.token_hex(16)
    pem_raw = subprocess.check_output(
        ["sh", "-c", "openssl ecparam -name prime256v1 -genkey -noout | openssl pkcs8 -topk8 -nocrypt"],
        stderr=subprocess.DEVNULL,
        text=True,
    ).strip()
    env = {
        **ports,
        "SALT": secrets.token_hex(24),
        "ENCRYPTION_KEY": secrets.token_hex(32),
        "NEXTAUTH_SECRET": secrets.token_hex(24),
        "CLICKHOUSE_PASSWORD": secrets.token_hex(16),
        "REDIS_AUTH": secrets.token_hex(16),
        "MINIO_ROOT_PASSWORD": minio_pw,
        "LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY": minio_pw,
        "LANGFUSE_S3_MEDIA_UPLOAD_SECRET_ACCESS_KEY": minio_pw,
        "LANGFUSE_S3_BATCH_EXPORT_SECRET_ACCESS_KEY": minio_pw,
        "LANGFUSE_INIT_ORG_ID": "ind-lf-gw-org",
        "LANGFUSE_INIT_ORG_NAME": "ind-lf-gw-org",
        "LANGFUSE_INIT_PROJECT_ID": "ind-lf-gw-proj",
        "LANGFUSE_INIT_PROJECT_NAME": "ind-lf-gw-proj",
        "LANGFUSE_INIT_PROJECT_PUBLIC_KEY": f"pk-lf-{secrets.token_hex(12)}",
        "LANGFUSE_INIT_PROJECT_SECRET_KEY": f"sk-lf-{secrets.token_hex(16)}",
        "LANGFUSE_INIT_USER_EMAIL": "ind-gw@example.local",
        "LANGFUSE_INIT_USER_NAME": "Ind GW",
        "LANGFUSE_INIT_USER_PASSWORD": secrets.token_hex(16),
        "LANGFUSE_AI_GATEWAY_SERVICE_KEY": secrets.token_hex(24),
        "LANGFUSE_AI_GATEWAY_JWT_PRIVATE_KEY": pem_raw,
    }
    return env


def load_dotenv(ports: dict[str, str]) -> dict[str, str]:
    env = dict(ports)
    for line in (DIR / ".env").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"')
    return env


def redact_secrets(text: str, secret_values: list[str]) -> str:
    out = text
    for sv in secret_values:
        if sv and len(sv) >= 8:
            out = out.replace(sv, "[REDACTED]")
    out = re.sub(r"sk-lf-[A-Za-z0-9_-]+", "[REDACTED_LF_SK]", out)
    out = re.sub(r"pk-lf-[A-Za-z0-9_-]+", "[REDACTED_LF_PK]", out)
    out = re.sub(r"lf-gw-[A-Za-z0-9_-]+", "[REDACTED_GW_KEY]", out)
    out = re.sub(r"Bearer\s+[A-Za-z0-9._-]+", "Bearer [REDACTED]", out)
    return out


class WebClient:
    def __init__(self, base: str):
        self.base = base
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))

    def request(self, method: str, path: str, data: bytes | None = None, headers: dict | None = None):
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers or {}, method=method)
        try:
            with self.opener.open(req, timeout=30) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace")

    def login(self, email: str, password: str) -> None:
        st, body = self.request("GET", "/api/auth/csrf")
        assert st == 200, f"csrf failed: {st}"
        csrf = json.loads(body)["csrfToken"]
        form = urllib.parse.urlencode({
            "email": email,
            "password": password,
            "csrfToken": csrf,
            "callbackUrl": f"{self.base}/",
            "json": "true",
        }).encode()
        st, _ = self.request(
            "POST",
            "/api/auth/callback/credentials",
            data=form,
            headers={"content-type": "application/x-www-form-urlencoded"},
        )
        assert st in (200, 302), f"login status={st}"
        st2, sess = self.request("GET", "/api/auth/session")
        assert st2 == 200 and email in sess, f"session check failed: {st2}"

    def trpc_mutation(self, proc: str, payload: dict) -> tuple[int, dict]:
        body = json.dumps({"json": payload}).encode()
        st, text = self.request(
            "POST",
            f"/api/trpc/{proc}",
            data=body,
            headers={"content-type": "application/json"},
        )
        try:
            parsed = json.loads(text)
        except Exception:
            parsed = {"raw": text}
        return st, parsed

    def trpc_query(self, proc: str, payload: dict) -> tuple[int, dict]:
        q = urllib.parse.urlencode({"input": json.dumps({"json": payload})})
        st, text = self.request("GET", f"/api/trpc/{proc}?{q}")
        try:
            parsed = json.loads(text)
        except Exception:
            parsed = {"raw": text}
        return st, parsed


def wait_http_ok(url: str, timeout: float = 180.0, label: str = "") -> None:
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                if resp.status == 200:
                    print(f"  ready: {label} ({url})", flush=True)
                    return
        except Exception as e:
            last_err = str(e)
        time.sleep(2.0)
    raise RuntimeError(f"Timeout waiting for {label} ({url}): {last_err}")


def set_bridge(url: str, hdrs: dict[str, str]) -> None:
    req = urllib.request.Request(
        f"{url}/_set_scenario",
        data=json.dumps(hdrs).encode(),
        headers={"content-type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        assert r.status == 200


def get_redis_spend_map(redis_auth: str) -> dict[str, float]:
    out = subprocess.check_output(
        [
            "docker", "exec", "-e", f"REDISCLI_AUTH={redis_auth}",
            "ind-langfuse-gateway-redis", "redis-cli", "KEYS", "gateway-spend:*",
        ],
        stderr=subprocess.DEVNULL,
        text=True,
    )
    keys = sorted(k.strip() for k in out.splitlines() if k.strip())
    res: dict[str, float] = {}
    for k in keys:
        v = subprocess.check_output(
            [
                "docker", "exec", "-e", f"REDISCLI_AUTH={redis_auth}",
                "ind-langfuse-gateway-redis", "redis-cli", "GET", k,
            ],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        try:
            res[k] = float(v)
        except Exception:
            res[k] = 0.0
    return res


def fetch_obs(lf_url: str, lf_auth: str, trace_id: str, timeout: float = 8.0) -> list[dict]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        params = urllib.parse.urlencode({
            "fields": "core,basic,model,usage,metadata,io",
            "traceId": trace_id,
            "limit": 50,
        })
        req = urllib.request.Request(
            f"{lf_url}/api/public/v2/observations?{params}",
            headers={"Authorization": f"Basic {lf_auth}"},
        )
        data = json.load(urllib.request.urlopen(req, timeout=15))["data"]
        if data:
            return data
        time.sleep(0.5)
    return []


def gateway_logs_since(since_iso: str, secret_values: list[str]) -> list[str]:
    raw = subprocess.check_output(
        ["docker", "logs", "--since", since_iso, "ind-langfuse-gateway-gateway"],
        stderr=subprocess.STDOUT,
        text=True,
    )
    keep = []
    for line in raw.splitlines():
        low = line.lower()
        if any(tok in low for tok in ("spend", "budget", "capture_complete", "ingestion", "429", "rate_limit", "exceeded")):
            keep.append(redact_secrets(line, secret_values))
    return keep[-20:]


def extract_trpc_error(parsed: dict) -> str | None:
    err = parsed.get("error", {}).get("json")
    if isinstance(err, dict):
        code = err.get("data", {}).get("code")
        msg = err.get("message")
        return f"{code}: {msg}" if code else str(msg)
    return None


def make_traceparent(idx: int) -> tuple[str, str]:
    tid = f"{idx:032x}"
    sid = f"{idx:016x}"
    return tid, f"00-{tid}-{sid}-01"


def sanitize_key_resp(st: int, parsed: dict) -> dict:
    """Return key creation metadata without ever exposing secretKey."""
    if st != 200:
        return {"http_status": st, "error": extract_trpc_error(parsed) or str(parsed)[:300]}
    data = parsed.get("result", {}).get("data", {}).get("json", {})
    return {
        "http_status": st,
        "id": data.get("id"),
        "name": data.get("name"),
        "displaySecretKey_prefix_only": (data.get("displaySecretKey") or "")[:10] + "..." if data.get("displaySecretKey") else None,
        "spendLimit": data.get("spendLimit"),
        "secretKey_present": bool(data.get("secretKey")),
    }


def run_anthropic_otel_control(lf_url: str, gw_url: str, gw_key: str, lf_auth: str, bridge_anth: str, disable_sdk_otel: bool) -> dict:
    """Run anthropic sdk_only via gateway with client OTLP -> same Langfuse, toggling ANTHROPIC_OPEN_TELEMETRY."""
    worker = r'''
import json, os, sys, time, urllib.request
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
import anthropic

provider = TracerProvider()
provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)

gw_url = os.environ["TEST_GW_URL"]
gw_key = os.environ["TEST_GW_KEY"]
bridge_url = os.environ["TEST_BRIDGE_ANTH"]

req = urllib.request.Request(
    f"{bridge_url}/_set_scenario",
    data=json.dumps({"x-tracecheck-scenario": "cache_read"}).encode(),
    headers={"content-type": "application/json"},
    method="POST",
)
urllib.request.urlopen(req, timeout=10).read()

tracer = trace.get_tracer("tracecheck.control")
with tracer.start_as_current_span("app.create/cache_read") as sp:
    app_tid = f"{sp.get_span_context().trace_id:032x}"
    c = anthropic.Anthropic(base_url=f"{gw_url}/anthropic", api_key=gw_key)
    r = c.messages.create(
        model="claude-sonnet-4-5-20250929",
        max_tokens=64,
        messages=[{"role": "user", "content": "otel control test"}],
    )
    usage = r.usage.model_dump() if r.usage else None

provider.force_flush()
print("CONTROL_JSON:" + json.dumps({
    "anthropic_version": anthropic.__version__,
    "env_ANTHROPIC_OPEN_TELEMETRY": os.environ.get("ANTHROPIC_OPEN_TELEMETRY"),
    "app_trace_id": app_tid,
    "client_usage": usage,
}))
'''
    sub_env = os.environ.copy()
    sub_env["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"] = f"{lf_url}/api/public/otel/v1/traces"
    sub_env["OTEL_EXPORTER_OTLP_TRACES_HEADERS"] = f"Authorization=Basic%20{lf_auth}"
    sub_env["TEST_GW_URL"] = gw_url
    sub_env["TEST_GW_KEY"] = gw_key
    sub_env["TEST_BRIDGE_ANTH"] = bridge_anth
    if disable_sdk_otel:
        sub_env["ANTHROPIC_OPEN_TELEMETRY"] = "false"
    else:
        sub_env.pop("ANTHROPIC_OPEN_TELEMETRY", None)

    t_start = time.time()
    cmd = [
        "uv", "run",
        "--with", "anthropic",
        "--with", "opentelemetry-sdk",
        "--with", "opentelemetry-exporter-otlp-proto-http",
        "python3", "-c", worker,
    ]
    proc = subprocess.run(cmd, env=sub_env, capture_output=True, text=True, check=True)
    line = [l for l in proc.stdout.splitlines() if l.startswith("CONTROL_JSON:")][-1]
    res = json.loads(line.split("CONTROL_JSON:", 1)[1])

    time.sleep(5.0)
    t_end = time.time()
    obs_by_trace = fetch_obs(lf_url, lf_auth, res["app_trace_id"], timeout=8.0)

    # Also query by time window so we don't miss gateway generations if traceparent wasn't propagated
    def iso_ts(ts: float) -> str:
        return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    params = urllib.parse.urlencode({
        "fields": "core,basic,model,usage,metadata",
        "limit": 100,
        "fromStartTime": iso_ts(t_start - 1.0),
        "toStartTime": iso_ts(t_end + 1.0),
        "type": "GENERATION",
    })
    req = urllib.request.Request(
        f"{lf_url}/api/public/v2/observations?{params}",
        headers={"Authorization": f"Basic {lf_auth}"},
    )
    gens = json.load(urllib.request.urlopen(req, timeout=15))["data"]
    spans = [o for o in obs_by_trace if o.get("type") != "GENERATION"]
    total_cost = round(sum(float(o.get("totalCost") or 0) for o in gens), 9)
    total_tokens = sum(int((o.get("usageDetails") or {}).get("total", 0)) for o in gens)
    scopes = [
        (o.get("metadata") or {}).get("scope.name") or (o.get("metadata") or {}).get("resourceAttributes.service.name")
        for o in gens
    ]
    same_trace_gens = sum(1 for o in gens if o.get("traceId") == res["app_trace_id"])
    return {
        **res,
        "non_generation_spans_in_app_trace": [{"name": o.get("name"), "type": o.get("type")} for o in spans],
        "generation_count": len(gens),
        "same_trace_generation_count": same_trace_gens,
        "generation_scopes": scopes,
        "sum_tokens": total_tokens,
        "truth_tokens": 2077,
        "token_ratio": round(total_tokens / 2077, 3),
        "sum_cost": total_cost,
        "truth_cost": 0.00258675,
        "cost_ratio": round(total_cost / 0.00258675, 3),
        "generations": [
            {
                "id": o.get("id"),
                "traceId": o.get("traceId"),
                "same_as_app_trace": o.get("traceId") == res["app_trace_id"],
                "name": o.get("name"),
                "scope": (o.get("metadata") or {}).get("scope.name"),
                "usageDetails": o.get("usageDetails"),
                "totalCost": o.get("totalCost"),
            }
            for o in gens
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manage-stack", action="store_true", help="Start & tear down docker compose and mock_bridge automatically.")
    args = parser.parse_args()

    ports = {k: os.environ.get(k, v) for k, v in DEFAULT_PORTS.items()}
    env = generate_ephemeral_env(ports) if args.manage_stack else load_dotenv(ports)

    lf_url = f"http://127.0.0.1:{ports['LF_WEB_PORT']}"
    gw_url = f"http://127.0.0.1:{ports['LF_GW_PORT']}"
    bridge_anth = f"http://127.0.0.1:{ports['ANTHROPIC_BRIDGE_PORT']}"
    bridge_oai = f"http://127.0.0.1:{ports['OPENAI_BRIDGE_PORT']}"

    secret_values = [
        env["SALT"],
        env["ENCRYPTION_KEY"],
        env["NEXTAUTH_SECRET"],
        env["CLICKHOUSE_PASSWORD"],
        env["REDIS_AUTH"],
        env["MINIO_ROOT_PASSWORD"],
        env["LANGFUSE_INIT_PROJECT_SECRET_KEY"],
        env["LANGFUSE_INIT_USER_PASSWORD"],
        env["LANGFUSE_AI_GATEWAY_SERVICE_KEY"],
    ]

    compose_env = {**os.environ, **env}
    bridge_proc = None

    try:
        if args.manage_stack:
            print("[1/5] Starting mock_bridge on ports 45311/45312 -> 45321/45322...", flush=True)
            bridge_proc = subprocess.Popen(
                [sys.executable, str(DIR / "mock_bridge.py")],
                env=compose_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            time.sleep(1.5)
            assert bridge_proc.poll() is None, "mock_bridge exited prematurely"

            print("[2/5] Starting docker compose stack (ind-langfuse-gateway-*, ports 45300-45308)...", flush=True)
            subprocess.run(
                ["docker", "compose", "-f", str(DIR / "docker-compose.yml"), "up", "-d"],
                env=compose_env,
                check=True,
            )
            wait_http_ok(f"{lf_url}/api/public/health", timeout=240.0, label="langfuse-web")
            wait_http_ok(f"{gw_url}/health", timeout=90.0, label="langfuse-ai-gateway")
            # Wait briefly for worker model price upsert
            time.sleep(4.0)

        org_id = env["LANGFUSE_INIT_ORG_ID"]
        proj_id = env["LANGFUSE_INIT_PROJECT_ID"]
        redis_auth = env["REDIS_AUTH"]
        lf_auth = base64.b64encode(
            f"{env['LANGFUSE_INIT_PROJECT_PUBLIC_KEY']}:{env['LANGFUSE_INIT_PROJECT_SECRET_KEY']}".encode()
        ).decode()

        web = WebClient(lf_url)
        web.login(env["LANGFUSE_INIT_USER_EMAIL"], env["LANGFUSE_INIT_USER_PASSWORD"])
        print("[3/5] Configuring connections and syncing models...", flush=True)

        # Ensure FULL mode initially & configure connections
        st_cfg_init, cfg_init = web.trpc_mutation("aiGateway.updateConfig", {
            "orgId": org_id,
            "defaultIngestionProjectId": proj_id,
            "ingestionMode": "FULL",
        })
        assert st_cfg_init == 200, f"init updateConfig failed: {st_cfg_init} {cfg_init}"

        for name, provider, base_url, cred in [
            ("mock-anthropic", "ANTHROPIC", f"http://host.docker.internal:{ports['ANTHROPIC_BRIDGE_PORT']}", "sk-ant-mock-test-key"),
            ("mock-openai", "OPENAI", f"http://host.docker.internal:{ports['OPENAI_BRIDGE_PORT']}/v1", "sk-oai-mock-test-key"),
        ]:
            st_c, txt_c = web.trpc_mutation("aiGateway.createConnection", {
                "orgId": org_id,
                "name": name,
                "provider": provider,
                "credential": cred,
                "baseURL": base_url,
            })
            print(f"  createConnection {provider}: http={st_c}", flush=True)

        st_sync, _ = web.trpc_mutation("aiGateway.syncModels", {"orgId": org_id})
        print(f"  syncModels: http={st_sync}", flush=True)
        assert st_sync == 200

        # Create $1000/DAILY key for USAGE mode & OTel control
        st_k1000, k1000_raw = web.trpc_mutation("aiGateway.createApiKey", {
            "orgId": org_id,
            "name": "budget-1000-daily",
            "issuedAs": "serviceAccount",
            "spendLimit": {"interval": "DAILY", "limitUsd": 1000.0},
        })
        assert st_k1000 == 200, f"create 1000 key failed: {st_k1000}"
        key_1000 = k1000_raw["result"]["data"]["json"]["secretKey"]
        secret_values.append(key_1000)

        results: dict = {
            "meta": {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "ports": {k: int(v) for k, v in ports.items()},
                "openai_sdk_version": openai.__version__,
                "truth_openai_chat_cached": {
                    "input_tokens": 2006,
                    "cached_tokens": 1920,
                    "output_tokens": 300,
                    "total_tokens": 2306,
                    "cost_usd": 0.0033475,
                },
            },
            "setup": {
                "budget_1000_key": sanitize_key_resp(st_k1000, k1000_raw),
            },
        }

        idx = 0xC00001

        def call_openai_cached(api_key: str, label: str, wait_obs: bool = True) -> dict:
            nonlocal idx
            idx += 1
            tid, tp = make_traceparent(idx)
            set_bridge(bridge_oai, {"x-tracecheck-scenario": "cached"})
            r_before = get_redis_spend_map(redis_auth)
            since_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

            err = None
            http_status = 200
            client_usage = None
            c = openai.OpenAI(
                base_url=f"{gw_url}/openai/v1",
                api_key=api_key,
                max_retries=0,
                default_headers={"traceparent": tp},
            )
            try:
                r = c.chat.completions.create(model="gpt-5", messages=[{"role": "user", "content": label}])
                client_usage = r.usage.model_dump() if r.usage else None
            except openai.APIStatusError as e:
                http_status = e.status_code
                err = redact_secrets(f"{type(e).__name__}: {e}", secret_values)
            except Exception as e:
                http_status = -1
                err = redact_secrets(f"{type(e).__name__}: {e}", secret_values)

            time.sleep(1.5)
            r_after = get_redis_spend_map(redis_auth)
            obs = fetch_obs(lf_url, lf_auth, tid, timeout=6.0 if wait_obs else 2.5)
            logs = gateway_logs_since(since_iso, secret_values)
            delta = {}
            for k in sorted(set(r_before) | set(r_after)):
                b = r_before.get(k, 0.0)
                a = r_after.get(k, 0.0)
                if abs(a - b) > 1e-12 or (k not in r_before and k in r_after):
                    delta[k] = {"before": b, "after": a, "delta": round(a - b, 9)}
            total_redis_delta = round(sum(r_after.values()) - sum(r_before.values()), 9)

            o0 = obs[0] if obs else None
            rec = {
                "label": label,
                "trace_id": tid,
                "http_status": http_status,
                "error": err,
                "client_usage": client_usage,
                "obs_count": len(obs),
                "obs_summary": {
                    "id": o0.get("id"),
                    "input": o0.get("input"),
                    "output": o0.get("output"),
                    "usageDetails": o0.get("usageDetails"),
                    "costDetails": o0.get("costDetails"),
                    "totalCost": o0.get("totalCost"),
                } if o0 else None,
                "redis_total_delta": total_redis_delta,
                "redis_changed_keys": delta,
                "gateway_logs": logs,
            }
            print(
                f"  [{label}] http={http_status} obs={len(obs)} "
                f"cost={o0.get('totalCost') if o0 else None} redis_delta={total_redis_delta} err={err}",
                flush=True,
            )
            return rec

        # =====================================================================
        # TEST A: ingestionMode = "USAGE"
        # =====================================================================
        print("\n[4/5] Running TEST A: ingestionMode=USAGE...", flush=True)
        st_u, resp_u = web.trpc_mutation("aiGateway.updateConfig", {
            "orgId": org_id,
            "defaultIngestionProjectId": proj_id,
            "ingestionMode": "USAGE",
        })
        time.sleep(2.0)
        usage_call = call_openai_cached(key_1000, "usage_mode_call", wait_obs=True)
        results["test_a_ingestion_mode_usage"] = {
            "updateConfig_http_status": st_u,
            "updateConfig_result": resp_u.get("result", {}).get("data", {}).get("json"),
            "call": usage_call,
        }

        # =====================================================================
        # TEST B: Finding #5 — NONE mode vs existing $0.005/DAILY budget
        # =====================================================================
        print("\n[4/5] Running TEST B: Finding #5 (NONE vs $0.005/DAILY budget)...", flush=True)
        # B1: Switch to NONE and try creating a NEW budgeted key (should fail 400)
        st_to_none_0, resp_to_none_0 = web.trpc_mutation("aiGateway.updateConfig", {
            "orgId": org_id,
            "defaultIngestionProjectId": proj_id,
            "ingestionMode": "NONE",
        })
        st_new_in_none, raw_new_in_none = web.trpc_mutation("aiGateway.createApiKey", {
            "orgId": org_id,
            "name": "budget-key-in-none-should-fail",
            "issuedAs": "serviceAccount",
            "spendLimit": {"interval": "DAILY", "limitUsd": 0.005},
        })
        print(f"  create budgeted key in NONE -> http={st_new_in_none} err={extract_trpc_error(raw_new_in_none)}", flush=True)

        # B2: Switch back to USAGE and create $0.005/DAILY key
        st_to_usage_1, _ = web.trpc_mutation("aiGateway.updateConfig", {
            "orgId": org_id,
            "defaultIngestionProjectId": proj_id,
            "ingestionMode": "USAGE",
        })
        assert st_to_usage_1 == 200
        st_kb, kb_raw = web.trpc_mutation("aiGateway.createApiKey", {
            "orgId": org_id,
            "name": "budget-0.005-daily-finding5",
            "issuedAs": "serviceAccount",
            "spendLimit": {"interval": "DAILY", "limitUsd": 0.005},
        })
        assert st_kb == 200, f"create $0.005 key failed: {st_kb}"
        budget_key = kb_raw["result"]["data"]["json"]["secretKey"]
        budget_key_id = kb_raw["result"]["data"]["json"]["id"]
        secret_values.append(budget_key)
        print(f"  created $0.005/DAILY key (id={budget_key_id})", flush=True)

        # B3: Switch org to NONE with existing budgeted key
        st_to_none_1, resp_to_none_1 = web.trpc_mutation("aiGateway.updateConfig", {
            "orgId": org_id,
            "defaultIngestionProjectId": proj_id,
            "ingestionMode": "NONE",
        })
        print(f"  switch to NONE with existing budgeted key -> http={st_to_none_1}", flush=True)
        time.sleep(2.5)

        # B4: Make 3 calls in NONE mode (3 * $0.0033475 = $0.0100425 > 2x $0.005)
        none_calls = []
        for i in range(1, 4):
            none_calls.append(call_openai_cached(budget_key, f"none_mode_budget_call_{i}", wait_obs=False))

        # B5: Switch org back to USAGE and call with the same key up to 4 times
        st_back_usage, resp_back_usage = web.trpc_mutation("aiGateway.updateConfig", {
            "orgId": org_id,
            "defaultIngestionProjectId": proj_id,
            "ingestionMode": "USAGE",
        })
        print(f"  switch back to USAGE -> http={st_back_usage}", flush=True)
        time.sleep(2.5)

        after_usage_calls = []
        for i in range(1, 5):
            rec = call_openai_cached(budget_key, f"back_to_usage_budget_call_{i}", wait_obs=True)
            after_usage_calls.append(rec)
            if rec["http_status"] == 429:
                break

        # B6: Control — fresh $0.005/DAILY key staying in USAGE from the start
        st_kctrl, kctrl_raw = web.trpc_mutation("aiGateway.createApiKey", {
            "orgId": org_id,
            "name": "budget-0.005-daily-usage-control",
            "issuedAs": "serviceAccount",
            "spendLimit": {"interval": "DAILY", "limitUsd": 0.005},
        })
        assert st_kctrl == 200
        ctrl_key = kctrl_raw["result"]["data"]["json"]["secretKey"]
        secret_values.append(ctrl_key)
        ctrl_calls = []
        for i in range(1, 5):
            rec = call_openai_cached(ctrl_key, f"control_usage_only_call_{i}", wait_obs=True)
            ctrl_calls.append(rec)
            if rec["http_status"] == 429:
                break

        results["test_b_finding5_none_mode_budget"] = {
            "step_b1_create_budget_key_in_none": {
                "update_to_none_http_status": st_to_none_0,
                "create_key_response": sanitize_key_resp(st_new_in_none, raw_new_in_none),
            },
            "step_b2_create_budget_key_in_usage": sanitize_key_resp(st_kb, kb_raw),
            "step_b3_switch_org_to_none": {
                "http_status": st_to_none_1,
                "result": resp_to_none_1.get("result", {}).get("data", {}).get("json"),
            },
            "step_b4_calls_while_in_none": none_calls,
            "step_b5_switch_back_to_usage": {
                "http_status": st_back_usage,
                "result": resp_back_usage.get("result", {}).get("data", {}).get("json"),
                "calls": after_usage_calls,
            },
            "step_b6_control_fresh_key_in_usage": {
                "key": sanitize_key_resp(st_kctrl, kctrl_raw),
                "calls": ctrl_calls,
            },
        }

        # =====================================================================
        # TEST C: Finding #1 mitigation control (ANTHROPIC_OPEN_TELEMETRY=false)
        # =====================================================================
        print("\n[4/5] Running TEST C: Finding #1 mitigation control (ANTHROPIC_OPEN_TELEMETRY=false)...", flush=True)
        st_full, _ = web.trpc_mutation("aiGateway.updateConfig", {
            "orgId": org_id,
            "defaultIngestionProjectId": proj_id,
            "ingestionMode": "FULL",
        })
        assert st_full == 200
        time.sleep(2.5)

        ctrl_default = run_anthropic_otel_control(lf_url, gw_url, key_1000, lf_auth, bridge_anth, disable_sdk_otel=False)
        print(
            f"  [otel_control default] gens={ctrl_default['generation_count']} "
            f"scopes={ctrl_default['generation_scopes']} cost_ratio={ctrl_default['cost_ratio']}x",
            flush=True,
        )
        ctrl_disabled = run_anthropic_otel_control(lf_url, gw_url, key_1000, lf_auth, bridge_anth, disable_sdk_otel=True)
        print(
            f"  [otel_control ANTHROPIC_OPEN_TELEMETRY=false] gens={ctrl_disabled['generation_count']} "
            f"scopes={ctrl_disabled['generation_scopes']} cost_ratio={ctrl_disabled['cost_ratio']}x",
            flush=True,
        )
        results["test_c_finding1_mitigation_control"] = {
            "default_sdk_otel_enabled": ctrl_default,
            "with_ANTHROPIC_OPEN_TELEMETRY_false": ctrl_disabled,
        }

        out_path = DIR / "gateway_budget_and_modes.json"
        serialized = json.dumps(results, indent=2, ensure_ascii=False) + "\n"
        # Final safety check: ensure no ephemeral secret appears in serialized JSON
        for sv in secret_values:
            assert not sv or sv not in serialized, "Safety check failed: secret value detected in output!"
        out_path.write_text(serialized, encoding="utf-8")
        print(f"\n[5/5] Saved raw results to {out_path}", flush=True)

    finally:
        if args.manage_stack:
            print("Cleaning up docker compose containers, volumes, networks, and mock_bridge...", flush=True)
            subprocess.run(
                ["docker", "compose", "-f", str(DIR / "docker-compose.yml"), "down", "-v", "--remove-orphans"],
                env=compose_env,
                check=False,
            )
            if bridge_proc is not None:
                bridge_proc.terminate()
                try:
                    bridge_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    bridge_proc.kill()
            up_log = DIR / "upstream_requests.jsonl"
            if up_log.exists():
                up_log.unlink()


if __name__ == "__main__":
    main()
