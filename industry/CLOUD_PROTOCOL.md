# Cloud sweep addendum (2026-12-01)

This addendum overrides three rules in `PROTOCOL.md` for the cloud sweep only.
Everything else in `PROTOCOL.md` still applies: same ground truth, same scenario set, same output format, the same "measured / inferred" labels.

## What changes

1. **The account already exists.** The orchestrator signed up and created the key. Do not sign up, change account settings, invite people, start paid plans or touch billing.
2. **Credentials live in `~/.tracecheck-secrets/<service>.env`**, outside the repo. Load them in memory only, like `industry/grafana-cloud/gc_common.py` does. Never print, log or write a key, org ID, project ID or email into any file under `industry/`, stdout or a RESULT. Before finishing, grep your own outputs for the key values and remove any hit.
3. **Mocks stay local and only telemetry goes to the cloud.** The LLM traffic still hits the local mocks (`mock_*.serve(port)`); spans/logs are exported to the service's ingest endpoint. Template: `industry/grafana-cloud/` (`gc_common.py`, `run_one.py`, `test_llm_cloud.py`) and `industry/grafana-agent-o11y/`.

## Quota

- Before sending anything, read the service's free tier / trial limits from its own pricing or docs page and record them at the top of RESULT.md (with the URL).
- Keep traffic small: the minimum scenario set from `PROTOCOL.md` sections 1-3, once each. No large-payload cases (section 4) unless the free tier clearly allows it. Record how much you used (spans/traces/events).

## Gateways (Helicone cloud, Portkey cloud)

A cloud gateway cannot reach a localhost mock. Do not open a public tunnel. Test only a non-proxy ingestion path (async logging API, OTLP ingest, "log a request" endpoint) by sending the mock's real request/response pair with known usage. If no such path exists, write "not testable without a real provider" and stop.

## Real-provider services (OpenRouter, Cloudflare AI Gateway)

Free models / free tier only; never add credits. There is no chosen ground truth: the truth is the `usage` object in the response you received. Compare it with what the service's own activity/log/analytics record shows, and label the method "real provider, response usage as truth" in RESULT.md.

## Rules kept

No git commit/push, no posting anywhere, write only into `industry/<service>/`. Docker containers (if any) named `ind-<service>-*`, cleaned up afterwards. Use only your assigned port range.
