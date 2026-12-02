"""Shared helpers for New Relic tracecheck tests.

Loads credentials from ~/.tracecheck-secrets/newrelic.env in memory only.
NEVER prints, logs, or writes keys, account IDs, or emails to stdout/stderr/files.
"""

import json
import os
import time
import urllib.error
import urllib.request

OTLP_HTTP_TRACES_URL = "https://otlp.nr-data.net/v1/traces"
OTLP_HTTP_4318_TRACES_URL = "https://otlp.nr-data.net:4318/v1/traces"
OTLP_GRPC_ENDPOINT = "https://otlp.nr-data.net:4317"
OTLP_GRPC_443_ENDPOINT = "https://otlp.nr-data.net:443"
NERDGRAPH_URL = "https://api.newrelic.com/graphql"
SECRETS_PATH = os.path.expanduser("~/.tracecheck-secrets/newrelic.env")

# Assigned exclusive port range: 46200-46249
PORT_ANTHROPIC = 46211
PORT_OPENAI = 46212
PORT_GEMINI = 46213
PORT_NR_ANTHROPIC = 46221
PORT_NR_OPENAI = 46222
PORT_NR_GEMINI = 46223


def load_secrets() -> dict[str, str]:
    env: dict[str, str] = {}
    with open(SECRETS_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.removeprefix("export ").strip()
            v = v.strip().strip("\"'")
            env[k] = v
    for req in ("NEW_RELIC_LICENSE_KEY", "NEW_RELIC_USER_KEY", "NEW_RELIC_ACCOUNT_ID"):
        if req not in env or not env[req]:
            raise RuntimeError(f"Missing {req} in newrelic.env")
    return env


def otlp_headers(secrets: dict[str, str] | None = None) -> dict[str, str]:
    s = secrets or load_secrets()
    return {"api-key": s["NEW_RELIC_LICENSE_KEY"]}


def nerdgraph_nrql(nrql: str, secrets: dict[str, str] | None = None, timeout: int = 30) -> tuple[int, list[dict] | None, object]:
    """Run an NRQL query via NerdGraph and return (http_status, results_list_or_None, errors_or_raw)."""
    s = secrets or load_secrets()
    gql = """
    query($accountId: Int!, $nrql: Nrql!) {
      actor {
        account(id: $accountId) {
          nrql(query: $nrql) {
            results
            metadata {
              eventTypes
              facets
            }
          }
        }
      }
    }
    """
    payload = {
        "query": gql,
        "variables": {
            "accountId": int(s["NEW_RELIC_ACCOUNT_ID"]),
            "nrql": nrql,
        },
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        NERDGRAPH_URL,
        data=data,
        headers={
            "Content-Type": "application/json",
            "API-Key": s["NEW_RELIC_USER_KEY"],
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
            errs = body.get("errors")
            acct = (((body.get("data") or {}).get("actor") or {}).get("account") or {})
            nrql_obj = acct.get("nrql") or {}
            return resp.status, nrql_obj.get("results"), errs
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        return e.code, None, body[:500]


def wait_for_nrql(
    nrql: str,
    min_rows: int = 1,
    timeout: int = 45,
    poll_interval: float = 3.0,
    secrets: dict[str, str] | None = None,
) -> tuple[int, list[dict], object]:
    """Poll NRQL until at least min_rows are returned or timeout expires."""
    deadline = time.time() + timeout
    last_st, last_res, last_err = 0, [], None
    while time.time() < deadline:
        st, res, err = nerdgraph_nrql(nrql, secrets=secrets)
        last_st, last_err = st, err
        if st == 200 and isinstance(res, list):
            last_res = res
            if len(res) >= min_rows:
                return st, res, err
        time.sleep(poll_interval)
    return last_st, last_res, last_err


def sanitize_record(rec: dict, secrets: dict[str, str] | None = None) -> dict:
    """Strip any accidental account ID, entity GUID, or key occurrences before saving."""
    s = secrets or load_secrets()
    forbidden = [
        s["NEW_RELIC_LICENSE_KEY"],
        s["NEW_RELIC_USER_KEY"],
        s["NEW_RELIC_ACCOUNT_ID"],
    ]
    out = {}
    for k, v in rec.items():
        kl = k.lower()
        if "guid" in kl or "accountid" in kl or "apikey" in kl or "api_key" in kl or kl in ("realagentid", "host", "hostname", "blob.id"):
            continue
        if isinstance(v, str):
            for f in forbidden:
                if f and f in v:
                    v = v.replace(f, "<REDACTED>")
        out[k] = v
    return out
