# Industry sweep: shared test protocol

Every service in the sweep is tested the same way, so results are comparable.
Each agent tests ONE service and writes only into `industry/<service>/`.

## Ground truth

The mocks return token counts we choose (see the main README):
- `mock_anthropic.py`: scenarios `cache_write`, `cache_read`, `thinking`, `cache_write_1h`, `cache_write_mixed`; streaming styles `output_only` / `cumulative`.
- `mock_openai.py`: Chat Completions + Responses, scenarios `cached` (prompt 2006 incl. 1920 cached, 300 out) and `reasoning` (120 in, 900 out incl. 640 reasoning); streaming with and without `include_usage`.
- `mock_gemini.py`: `cached` and `thinking` (candidates 260 + thoughts 640).

Truth semantics (what a correct consumer should end up with):
- Anthropic `input_tokens` excludes cache; total input = input + cache read + cache write. 1-hour cache writes cost 2x input, 5-minute 1.25x.
- OpenAI `prompt_tokens` includes cached; `completion_tokens` includes reasoning.
- Gemini `candidatesTokenCount` excludes `thoughtsTokenCount`; total output = candidates + thoughts.
- Prices: use the backend's own price table if it has one, and report what it used. For Claude, official list prices (per 1M): Opus 5.5 4/20, cache read 0.20; Sonnet 5.5 2/10, cache read 0.10; Haiku 4.5 1/5. gpt-5 1.25/10, cached 0.125. gemini-2.5-pro 1.25/10, cached 0.125.

## How to generate traffic (reuse, do not modify existing files)

- `check.run(name, base_url, extra_pkgs, stack=..., pins=...)` runs `run_case.py` in its own uv env. Environment variables:
  - `TRACECHECK_OTLP_ENDPOINT` (comma-separated, OTLP/HTTP `/v1/traces` URLs), `TRACECHECK_OTLP_PROTOCOL=grpc` for gRPC, `TRACECHECK_BATCH=1` for BatchSpanProcessor, `OTEL_EXPORTER_OTLP_TRACES_HEADERS` for auth headers.
  - `TRACECHECK_ONLY` (substring filter on case ids), `TRACECHECK_PROJECT` (resource attr `openinference.project.name`), `TRACECHECK_STACKS`.
- Stacks: `check.STACKS` (Anthropic: `openllmetry`, `openinference`, `openlit`), `check_openai.STACKS`, `check_gemini.STACKS`. Drivers: `sdk`, `openai`, `gemini`, `payload`, `context`.
- OpenLIT on current SDKs needs an override venv (see README "OpenLIT"); skip it if building one is not feasible and say so.
- Gateways: point the SDK at the gateway and point the gateway's upstream at the mock (`mock_*.serve(port)`).

## Minimum scenario set per service

1. Anthropic: `create/cache_write`, `create/cache_read`, `create_stream/cumulative`, `create/thinking`, `create/cache_write_1h` with stacks `openllmetry` and `openinference` (these also exercise the duplicate SDK-native span, finding #1).
2. OpenAI: `chat/cached`, `chat/reasoning`, `chat_stream_no_usage/cached` with `openllmetry` and `openinference`.
3. Gemini: `generate/thinking` with `openinference`.
4. Receivers/collectors only: the large-payload cases (`payload/text_8m` single span; and a batch of ~10 x 250 KiB prompts with BatchSpanProcessor, see `followup_nicolas/batch_test.py`) over gRPC and HTTP with the service's DEFAULT config.

Pick what applies: a pure storage backend (Jaeger, Tempo) is checked for attribute preservation, truncation limits and size limits, not cost. A gateway is checked for its own usage/spend records.

## What to record (per scenario)

- Spans/generations the service stored vs spans sent (count duplicates).
- Token fields as stored (input, cached/cache read, cache write incl. 1h split if any, output, reasoning, total), compared with truth.
- Cost the service computed, compared with truth, and the price it used.
- Any error, silent drop, truncation or limit, with the exact message.

## Rules

- Write only into `industry/<service>/`. Do not modify any other file in the repo.
- No real API calls, no account sign-ups, no credentials of the user's. If the service cannot run without an account, stop and say so.
- No git commit / push, no posting anywhere, no GitHub issues or comments.
- Docker: name every container `ind-<service>-*`; use ONLY your assigned host port range; never touch other containers (an `lgtm` container and Langfuse containers may exist; ports 3000, 3001, 4317, 4318, 6006, 5432, 55432 may be taken). When done, `docker rm -f` your containers, remove your volumes and `docker rmi` the images you pulled. Disk is tight (about 13 GB free): pull only what you need.
- Mark every conclusion "measured" or "inferred".

## Output

`industry/<service>/RESULT.md`:
1. Service, version, how it was run (exact image/package versions, config).
2. A table: scenario x stack -> stored spans, tokens, cost, vs truth, verdict.
3. Findings (numbered), each marked measured / inferred, with exact error text.
4. Limits of the test.
Plus the scripts/configs used, so it can be re-run.
