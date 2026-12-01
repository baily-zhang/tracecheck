"""Configure local Langfuse AI Gateway via Langfuse Web's tRPC endpoints."""

import http.cookiejar
import json
import os
import pathlib
import urllib.error
import urllib.parse
import urllib.request

DIR = pathlib.Path(__file__).resolve().parent
WEB = f"http://127.0.0.1:{os.environ.get('LF_WEB_PORT', '44600')}"
ANTH_BRIDGE_PORT = os.environ.get("ANTHROPIC_BRIDGE_PORT", "44611")
OAI_BRIDGE_PORT = os.environ.get("OPENAI_BRIDGE_PORT", "44612")


def load_env() -> dict[str, str]:
    env = {}
    for line in (DIR / ".env").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"')
    return env


class Client:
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
        assert st == 200, f"csrf failed: {st} {body}"
        csrf = json.loads(body)["csrfToken"]
        form = urllib.parse.urlencode({
            "email": email,
            "password": password,
            "csrfToken": csrf,
            "callbackUrl": f"{self.base}/",
            "json": "true",
        }).encode()
        st, body = self.request(
            "POST",
            "/api/auth/callback/credentials",
            data=form,
            headers={"content-type": "application/x-www-form-urlencoded"},
        )
        print("login:", st, body[:200])
        st2, sess = self.request("GET", "/api/auth/session")
        print("session:", st2, sess[:300])
        assert "ind-gw@example.local" in sess, "login failed"

    def trpc_mutation(self, proc: str, payload: dict):
        body = json.dumps({"json": payload}).encode()
        st, text = self.request(
            "POST",
            f"/api/trpc/{proc}",
            data=body,
            headers={"content-type": "application/json"},
        )
        return st, text

    def trpc_query(self, proc: str, payload: dict):
        q = urllib.parse.urlencode({"input": json.dumps({"json": payload})})
        st, text = self.request("GET", f"/api/trpc/{proc}?{q}")
        return st, text


def main() -> None:
    env = load_env()
    org_id = env["LANGFUSE_INIT_ORG_ID"]
    proj_id = env["LANGFUSE_INIT_PROJECT_ID"]

    c = Client(WEB)
    c.login(env["LANGFUSE_INIT_USER_EMAIL"], env["LANGFUSE_INIT_USER_PASSWORD"])

    # 1. Check current config
    print("\n--- getConfig ---")
    st, txt = c.trpc_query("aiGateway.getConfig", {"orgId": org_id})
    print(st, txt[:500])

    # 2. Update config to full ingestion into our project
    print("\n--- updateConfig ---")
    st, txt = c.trpc_mutation("aiGateway.updateConfig", {
        "orgId": org_id,
        "defaultIngestionProjectId": proj_id,
        "ingestionMode": "FULL",
    })
    print(st, txt[:500])
    if st != 200:
        st, txt = c.trpc_mutation("aiGateway.updateConfig", {
            "orgId": org_id,
            "defaultIngestionProjectId": proj_id,
            "ingestionMode": "full",
        })
        print("retry lowercase:", st, txt[:500])

    # 3. Create ANTHROPIC connection
    print("\n--- createConnection ANTHROPIC ---")
    st, txt = c.trpc_mutation("aiGateway.createConnection", {
        "orgId": org_id,
        "name": "mock-anthropic",
        "provider": "ANTHROPIC",
        "credential": "sk-ant-mock-test-key",
        "baseURL": f"http://host.docker.internal:{ANTH_BRIDGE_PORT}",
    })
    print(st, txt[:800])

    # 4. Create OPENAI connection
    print("\n--- createConnection OPENAI ---")
    st, txt = c.trpc_mutation("aiGateway.createConnection", {
        "orgId": org_id,
        "name": "mock-openai",
        "provider": "OPENAI",
        "credential": "sk-oai-mock-test-key",
        "baseURL": f"http://host.docker.internal:{OAI_BRIDGE_PORT}/v1",
    })
    print(st, txt[:800])

    # 5. Probe GOOGLE_AI_STUDIO custom baseURL rejection
    print("\n--- createConnection GOOGLE_AI_STUDIO (probe) ---")
    st, txt = c.trpc_mutation("aiGateway.createConnection", {
        "orgId": org_id,
        "name": "mock-google",
        "provider": "GOOGLE_AI_STUDIO",
        "credential": "mock-google-key",
        "baseURL": f"http://host.docker.internal:{OAI_BRIDGE_PORT}/v1",
    })
    print(st, txt[:800])

    # 6. Sync models
    print("\n--- syncModels ---")
    st, txt = c.trpc_mutation("aiGateway.syncModels", {"orgId": org_id})
    print(st, txt[:1000])

    # 7. Create gateway API key (no spend limit; used by run_stack_tests.py)
    # Note: secretKey is never printed to stdout; delete local key files after testing.
    print("\n--- createApiKey (default) ---")
    st, txt = c.trpc_mutation("aiGateway.createApiKey", {
        "orgId": org_id,
        "name": "tracecheck-gw-key",
        "issuedAs": "serviceAccount",
    })
    print("http_status:", st)
    if st == 200:
        data = json.loads(txt)
        (DIR / "gateway_key.json").write_text(json.dumps(data, indent=2) + "\n")
        print("Saved gateway_key.json (id=", data.get("result", {}).get("data", {}).get("json", {}).get("id"), ")")

    # 8. Create budgeted gateway API key ($1000/DAILY; used by run_gateway_tests.py & run_probes.py)
    print("\n--- createApiKey ($1000/DAILY spendLimit) ---")
    st2, txt2 = c.trpc_mutation("aiGateway.createApiKey", {
        "orgId": org_id,
        "name": "tracecheck-gw-spend-key",
        "issuedAs": "serviceAccount",
        "spendLimit": {"interval": "DAILY", "limitUsd": 1000},
    })
    print("http_status:", st2)
    if st2 == 200:
        data2 = json.loads(txt2)
        (DIR / "gateway_spend_key.json").write_text(json.dumps(data2, indent=2) + "\n")
        print("Saved gateway_spend_key.json (id=", data2.get("result", {}).get("data", {}).get("json", {}).get("id"), ")")


if __name__ == "__main__":
    main()
