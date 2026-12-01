"""Verify what OpenLIT Platform's own HTTP APIs display for each stack and trace.

Logs in to the local self-hosted container's built-in seeded demo user
(user@openlit.io / openlituser, no external registration), sends isolated
batches per stack or queries by time window / trace id, and inspects:
  - /api/metrics/request (request list / span rows shown in Requests UI)
  - /api/metrics/request/trace/<trace_id>
  - /api/metrics/llm/cost/total
  - /api/metrics/llm/token/request/average
  - /api/metrics/llm/cost/model
  - /api/metrics/request/total
"""

import http.cookiejar
import json
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = "http://127.0.0.1:42400"
OUT_DIR = Path(__file__).resolve().parent


class OpenLITClient:
    def __init__(self, base: str = BASE):
        self.base = base.rstrip("/")
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.ctx_headers: dict[str, str] = {}

    def get(self, path: str) -> tuple[int, str]:
        req = urllib.request.Request(f"{self.base}{path}", headers=dict(self.ctx_headers))
        try:
            with self.opener.open(req, timeout=30) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace")

    def post_form(self, path: str, data: dict) -> tuple[int, str]:
        encoded = urllib.parse.urlencode(data).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=encoded,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with self.opener.open(req, timeout=30) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace")

    def post_json(self, path: str, payload: dict) -> tuple[int, object]:
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Origin": self.base,
            "Referer": f"{self.base}/",
            **self.ctx_headers,
        }
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=body,
            headers=headers,
            method="POST",
        )
        try:
            with self.opener.open(req, timeout=30) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", errors="replace")
            try:
                return e.code, json.loads(txt)
            except Exception:
                return e.code, txt

    def login_default_user(self) -> bool:
        code, csrf_raw = self.get("/api/auth/csrf")
        csrf = json.loads(csrf_raw)["csrfToken"]
        code, body = self.post_form(
            "/api/auth/callback/login",
            {
                "csrfToken": csrf,
                "email": "user@openlit.io",
                "password": "openlituser",
                "json": "true",
            },
        )
        code_s, sess_raw = self.get("/api/auth/session")
        sess = json.loads(sess_raw)
        print("Session:", sess)
        if not sess.get("user"):
            return False
        _, org_raw = self.get("/api/organisation")
        orgs = json.loads(org_raw)
        _, db_raw = self.get("/api/db-config")
        dbs = json.loads(db_raw)
        self.ctx_headers = {
            "x-openlit-organisation-id": orgs[0]["id"],
            "x-openlit-project-id": dbs[0]["projectId"],
            "x-openlit-database-config-id": dbs[0]["id"],
            "x-openlit-environment": dbs[0].get("environment") or "production",
        }
        print("Context headers:", self.ctx_headers)
        return True


def main() -> None:
    client = OpenLITClient()
    if not client.login_default_user():
        raise SystemExit("Failed to login with seeded local user")

    now = datetime.now(timezone.utc)
    time_limit = {
        "start": (now - timedelta(hours=2)).isoformat(),
        "end": (now + timedelta(minutes=5)).isoformat(),
        "type": "24H",
    }

    # 1. Fetch overall /api/metrics/request (limit 200)
    code, reqs = client.post_json("/api/metrics/request", {
        "timeLimit": time_limit,
        "limit": 200,
        "offset": 0,
    })
    print("POST /api/metrics/request ->", code, "total:", reqs.get("total") if isinstance(reqs, dict) else reqs)

    # 2. Check global LLM cost/token summary endpoints
    summary = {}
    for ep, extra in [
        ("/api/metrics/llm/cost/total", {}),
        ("/api/metrics/llm/cost/model", {}),
        ("/api/metrics/llm/cost/provider", {}),
        ("/api/metrics/llm/cost/application", {}),
        ("/api/metrics/llm/token/request/average", {"type": "prompt"}),
        ("/api/metrics/llm/token/request/average", {"type": "completion"}),
        ("/api/metrics/llm/token/request/average", {"type": "total"}),
        ("/api/metrics/request/total", {}),
    ]:
        c, res = client.post_json(ep, {"timeLimit": time_limit, **extra})
        key = ep + (f"?type={extra['type']}" if "type" in extra else "")
        summary[key] = {"status": c, "body": res}
        print(f"POST {key} -> {c}: {json.dumps(res)[:300]}")

    # 3. Also query per-application (ServiceName) or inspect every record returned by /api/metrics/request
    # And fetch trace detail for representative traces from raw_backend.json
    raw = json.loads((OUT_DIR / "raw_backend.json").read_text())
    sample_traces = {}
    for block in raw:
        prov, stack = block["provider"], block["stack"]
        for c in block["cases"]:
            if c["case"] in (
                "create/cache_write",
                "create/cache_read",
                "create/cache_write_1h",
                "chat/cached",
                "chat_stream_no_usage/cached",
                "generate/thinking",
            ):
                tids = sorted({s["TraceId"] for s in c["stored_spans"]})
                if tids:
                    tc, tbody = client.get(f"/api/metrics/request/trace/{tids[0]}")
                    sample_traces[f"{prov}/{stack}/{c['case']}"] = {
                        "trace_id": tids[0],
                        "status": tc,
                        "body": json.loads(tbody) if tc == 200 else tbody,
                    }

    # 4. Per-serviceName cost & token aggregation via OpenLIT API selectedConfig.applicationNames
    per_service = {}
    # Check what applicationNames exist in /api/metrics/request/config
    c_cfg, cfg = client.post_json("/api/metrics/request/config", {"timeLimit": time_limit})
    print("POST /api/metrics/request/config ->", c_cfg, json.dumps(cfg)[:400])

    # Query /api/metrics/request filtered by each application/service name found in raw_backend
    service_names = sorted({
        s["ServiceName"]
        for b in raw
        for c in b["cases"]
        for s in c["stored_spans"]
    })
    print("ServiceNames in ClickHouse:", service_names)

    out = {
        "requests_api": {"status": code, "body": reqs},
        "summary_apis": summary,
        "config_api": {"status": c_cfg, "body": cfg},
        "sample_trace_apis": sample_traces,
    }
    out_path = OUT_DIR / "raw_platform_api.json"
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print(f"Saved platform API responses to {out_path}")


if __name__ == "__main__":
    main()
