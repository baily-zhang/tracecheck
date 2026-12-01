"""Test MLflow's own autologging instrumentations against tracecheck's mock provider servers:
  - mlflow.anthropic.autolog()
  - mlflow.openai.autolog()
  - mlflow.gemini.autolog()

Each provider runs in an isolated uv subprocess so monkey-patches cannot interfere.
Traces are sent directly to the local MLflow server (127.0.0.1:41100), one experiment
per test case, and then read back via MlflowClient to check span counts, token usage,
and computed cost against ground truth.

Usage:
    uv run --no-project --with mlflow python industry/mlflow/test_autolog.py
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
sys.path.insert(0, str(REPO_ROOT))

MLFLOW_URI = os.environ.get("MLFLOW_TRACKING_URI", "http://127.0.0.1:41100")
PORT_ANTHROPIC = 41121
PORT_OPENAI = 41122
PORT_GEMINI = 41123

LONG_SYSTEM = "You are a helpful assistant. " * 300


def run_worker(args: argparse.Namespace) -> None:
    import mlflow

    mlflow.set_tracking_uri(args.mlflow_uri)
    provider = args.provider

    pkg_versions = {"mlflow": mlflow.__version__}
    for p in ("anthropic", "openai", "google-genai", "opentelemetry-sdk"):
        try:
            pkg_versions[p] = importlib.metadata.version(p)
        except importlib.metadata.PackageNotFoundError:
            pass

    if provider == "anthropic":
        mlflow.anthropic.autolog()
        cases = _worker_anthropic(args.mock_url, args.prefix)
    elif provider == "openai":
        mlflow.openai.autolog()
        cases = _worker_openai(args.mock_url, args.prefix)
    elif provider == "gemini":
        mlflow.gemini.autolog()
        cases = _worker_gemini(args.mock_url, args.prefix)
    else:
        raise ValueError(f"Unknown provider: {provider}")

    try:
        mlflow.flush_trace_async_logging(terminate=True)
    except Exception:
        pass

    print(json.dumps({"provider": provider, "versions": pkg_versions, "cases": cases}))


def _worker_anthropic(base_url: str, prefix: str) -> list[dict]:
    import anthropic
    import mlflow

    client = anthropic.Anthropic(api_key="test-key", base_url=base_url)

    spec = [
        ("create/cache_write", "create", "cache_write", None),
        ("create/cache_read", "create", "cache_read", None),
        ("create_stream/output_only", "create_stream", "cache_read", "output_only"),
        ("create_stream/cumulative", "create_stream", "cache_read", "cumulative"),
        ("stream_helper/cumulative", "stream_helper", "cache_read", "cumulative"),
        ("create/thinking", "create", "thinking", None),
        ("create_stream/thinking", "create_stream", "thinking", "cumulative"),
        ("create/cache_write_1h", "create", "cache_write_1h", None),
        ("create/cache_write_mixed", "create", "cache_write_mixed", None),
        ("create_stream/cache_write_1h", "create_stream", "cache_write_1h", "cumulative"),
        ("async_create/cache_read", "async_create", "cache_read", None),
        ("async_create_stream/cumulative", "async_create_stream", "cache_read", "cumulative"),
    ]

    out = []
    for case_id, mode, scenario, delta_style in spec:
        exp_name = f"{prefix}-{case_id}"
        exp = mlflow.set_experiment(exp_name)
        headers = {"x-tracecheck-scenario": scenario}
        if delta_style:
            headers["x-tracecheck-delta-style"] = delta_style
        thinking = scenario == "thinking"
        ttl = "1h" if scenario.startswith("cache_write_") else None
        extra = {"thinking": {"type": "enabled", "budget_tokens": 1024}} if thinking else {}
        cache_control = {"type": "ephemeral", **({"ttl": ttl} if ttl else {})}
        kwargs = dict(
            **extra,
            model="claude-sonnet-4-5",
            max_tokens=2000 if thinking else 200,
            system=[{"type": "text", "text": LONG_SYSTEM, "cache_control": cache_control}],
            messages=[{"role": "user", "content": "hi"}],
            extra_headers=headers,
        )
        err = None
        try:
            if mode == "create":
                client.messages.create(**kwargs)
            elif mode == "create_stream":
                for _ in client.messages.create(stream=True, **kwargs):
                    pass
            elif mode == "stream_helper":
                with client.messages.stream(**kwargs) as stream:
                    for _ in stream.text_stream:
                        pass
                    stream.get_final_message()
            elif mode == "async_create":
                async def _ac():
                    ac = anthropic.AsyncAnthropic(api_key="test-key", base_url=base_url)
                    await ac.messages.create(**kwargs)
                asyncio.run(_ac())
            elif mode == "async_create_stream":
                async def _acs():
                    ac = anthropic.AsyncAnthropic(api_key="test-key", base_url=base_url)
                    async for _ in await ac.messages.create(stream=True, **kwargs):
                        pass
                asyncio.run(_acs())
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        out.append({"case": case_id, "scenario": scenario, "experiment_id": exp.experiment_id, "error": err})
    return out


def _worker_openai(base_url: str, prefix: str) -> list[dict]:
    import mlflow
    import openai

    msgs = [{"role": "system", "content": LONG_SYSTEM}, {"role": "user", "content": "hi"}]
    spec = [
        ("chat/cached", "chat", "cached"),
        ("chat/reasoning", "chat", "reasoning"),
        ("chat_stream_usage/cached", "chat_stream_usage", "cached"),
        ("chat_stream_usage/reasoning", "chat_stream_usage", "reasoning"),
        ("chat_stream_no_usage/cached", "chat_stream", "cached"),
        ("responses/cached", "responses", "cached"),
        ("responses/reasoning", "responses", "reasoning"),
        ("responses_stream/cached", "responses_stream", "cached"),
        ("responses_stream/reasoning", "responses_stream", "reasoning"),
        ("async_chat/cached", "async_chat", "cached"),
        ("async_chat_stream_usage/cached", "async_chat_stream_usage", "cached"),
    ]
    client = openai.OpenAI(api_key="test-key", base_url=f"{base_url}/v1")

    out = []
    for case_id, mode, scenario in spec:
        exp_name = f"{prefix}-{case_id}"
        exp = mlflow.set_experiment(exp_name)
        headers = {"x-tracecheck-scenario": scenario}
        kw = dict(model="gpt-5", extra_headers=headers)
        err = None
        try:
            if mode == "chat":
                client.chat.completions.create(messages=msgs, **kw)
            elif mode == "chat_stream_usage":
                for _ in client.chat.completions.create(
                    messages=msgs, stream=True, stream_options={"include_usage": True}, **kw
                ):
                    pass
            elif mode == "chat_stream":
                for _ in client.chat.completions.create(messages=msgs, stream=True, **kw):
                    pass
            elif mode == "responses":
                client.responses.create(instructions=LONG_SYSTEM, input="hi", **kw)
            elif mode == "responses_stream":
                for _ in client.responses.create(instructions=LONG_SYSTEM, input="hi", stream=True, **kw):
                    pass
            elif mode == "async_chat":
                async def _ac():
                    ac = openai.AsyncOpenAI(api_key="test-key", base_url=f"{base_url}/v1")
                    await ac.chat.completions.create(messages=msgs, **kw)
                asyncio.run(_ac())
            elif mode == "async_chat_stream_usage":
                async def _acs():
                    ac = openai.AsyncOpenAI(api_key="test-key", base_url=f"{base_url}/v1")
                    async for _ in await ac.chat.completions.create(
                        messages=msgs, stream=True, stream_options={"include_usage": True}, **kw
                    ):
                        pass
                asyncio.run(_acs())
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        out.append({"case": case_id, "scenario": scenario, "experiment_id": exp.experiment_id, "error": err})
    return out


def _worker_gemini(base_url: str, prefix: str) -> list[dict]:
    from google import genai
    from google.genai import types
    import mlflow

    spec = [
        ("generate/cached", "generate", "cached"),
        ("generate/thinking", "generate", "thinking"),
        ("stream/cached", "stream", "cached"),
        ("stream/thinking", "stream", "thinking"),
        ("async_generate/thinking", "async_generate", "thinking"),
        ("async_stream/thinking", "async_stream", "thinking"),
    ]
    out = []
    for case_id, mode, scenario in spec:
        exp_name = f"{prefix}-{case_id}"
        exp = mlflow.set_experiment(exp_name)
        headers = {"x-tracecheck-scenario": scenario}
        client = genai.Client(
            api_key="test-key",
            http_options=types.HttpOptions(base_url=base_url, headers=headers),
        )
        config = types.GenerateContentConfig(system_instruction=LONG_SYSTEM)
        kw = dict(model="gemini-2.5-pro", contents="hi", config=config)
        err = None
        try:
            if mode == "generate":
                client.models.generate_content(**kw)
            elif mode == "stream":
                for _ in client.models.generate_content_stream(**kw):
                    pass
            elif mode == "async_generate":
                asyncio.run(client.aio.models.generate_content(**kw))
            elif mode == "async_stream":
                async def _as():
                    async for _ in await client.aio.models.generate_content_stream(**kw):
                        pass
                asyncio.run(_as())
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        out.append({"case": case_id, "scenario": scenario, "experiment_id": exp.experiment_id, "error": err})
    return out


def extract_trace(t) -> dict:
    spans = []
    for sp in t.data.spans:
        attrs = dict(sp.attributes or {})
        keep = {
            k: v
            for k, v in attrs.items()
            if k not in ("mlflow.spanInputs", "mlflow.spanOutputs")
            and (
                k.startswith("mlflow.")
                or "token" in k
                or "usage" in k
                or "cost" in k
                or "model" in k
                or "provider" in k
                or "gen_ai" in k
                or "anthropic" in k
            )
        }
        spans.append({
            "name": sp.name,
            "span_id": sp.span_id,
            "parent_id": sp.parent_id,
            "span_type": sp.span_type,
            "status": str(sp.status),
            "token_usage": attrs.get("mlflow.chat.tokenUsage"),
            "cost": attrs.get("mlflow.llm.cost"),
            "model": attrs.get("mlflow.llm.model"),
            "provider": attrs.get("mlflow.llm.provider"),
            "attrs": keep,
        })
    return {
        "trace_id": t.info.trace_id,
        "state": str(t.info.state),
        "token_usage": t.info.token_usage,
        "trace_metadata": dict(t.info.trace_metadata or {}),
        "span_count": len(spans),
        "spans": spans,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--provider")
    parser.add_argument("--mock-url")
    parser.add_argument("--mlflow-uri")
    parser.add_argument("--prefix")
    args = parser.parse_args()

    if args.worker:
        run_worker(args)
        return

    import mlflow
    from mlflow import MlflowClient
    import mock_anthropic
    import mock_gemini
    import mock_openai
    from test_otlp_backend import truth_anthropic, truth_gemini, truth_openai

    mlflow.set_tracking_uri(MLFLOW_URI)
    client = MlflowClient(tracking_uri=MLFLOW_URI)

    s_anth = mock_anthropic.serve(PORT_ANTHROPIC)
    s_oai = mock_openai.serve(PORT_OPENAI)
    s_gem = mock_gemini.serve(PORT_GEMINI)
    for s in (s_anth, s_oai, s_gem):
        threading.Thread(target=s.serve_forever, daemon=True).start()

    ts = int(time.time() * 1000)
    runs = [
        ("anthropic", "anthropic", f"http://127.0.0.1:{PORT_ANTHROPIC}", f"autolog-anth-{ts}", {}),
        (
            "anthropic_nosdk_otel",
            "anthropic",
            f"http://127.0.0.1:{PORT_ANTHROPIC}",
            f"autolog-anth-nosdk-{ts}",
            {"ANTHROPIC_OPEN_TELEMETRY": "false"},
        ),
        ("openai", "openai", f"http://127.0.0.1:{PORT_OPENAI}", f"autolog-oai-{ts}", {}),
        ("gemini", "google-genai", f"http://127.0.0.1:{PORT_GEMINI}", f"autolog-gem-{ts}", {}),
    ]

    all_out = {"mlflow_version": mlflow.__version__, "runs": []}

    for label, sdk_pkg, mock_url, prefix, extra_env in runs:
        provider = "anthropic" if label.startswith("anthropic") else label
        print(f"\n=== Running autolog worker: {label} (pkg={sdk_pkg}) ===", flush=True)
        cmd = [
            "uv", "run", "-q", "--no-project",
            "--with", "mlflow",
            "--with", sdk_pkg,
            "python", str(Path(__file__).resolve()),
            "--worker",
            "--provider", provider,
            "--mock-url", mock_url,
            "--mlflow-uri", MLFLOW_URI,
            "--prefix", prefix,
        ]
        env = os.environ.copy()
        env["MLFLOW_DISABLE_AGENT_HINT"] = "1"
        env.pop("ANTHROPIC_OPEN_TELEMETRY", None)
        env.update(extra_env)
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
        if proc.returncode != 0:
            raise RuntimeError(f"worker {label} failed:\n{proc.stderr[-2000:]}")
        wdata = json.loads(proc.stdout.strip().splitlines()[-1])

        time.sleep(0.5)
        case_records = []
        for c in wdata["cases"]:
            traces = client.search_traces(locations=[c["experiment_id"]], max_results=50)
            extracted = [extract_trace(t) for t in traces]
            if provider == "anthropic":
                tr = truth_anthropic(c["scenario"])
            elif provider == "openai":
                tr = truth_openai(c["case"], c["scenario"])
            else:
                tr = truth_gemini(c["scenario"])

            tok = {
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0,
                "cache_creation_input_tokens_above_1hr": 0,
            }
            cost = 0.0
            for t in extracted:
                tu = t["token_usage"] or {}
                for k in tok:
                    if k in tu and tu[k] is not None:
                        tok[k] += tu[k]
                for sp in t["spans"]:
                    if sp["cost"]:
                        cost += float(sp["cost"].get("total_cost", 0.0))

            rec = {
                "case": c["case"],
                "scenario": c["scenario"],
                "error": c["error"],
                "truth": tr,
                "stored_traces": len(extracted),
                "stored_spans": sum(t["span_count"] for t in extracted),
                "stored_tokens_sum": tok,
                "stored_cost_sum": round(cost, 9),
                "traces": extracted,
            }
            case_records.append(rec)
            print(
                f"  {c['case']:30s} | tr={len(extracted)} sp={rec['stored_spans']} | "
                f"in={tok['input_tokens']}(w:{tr['input_tokens']}) cr={tok['cache_read_input_tokens']}(w:{tr.get('cache_read_input_tokens',0)}) "
                f"cw={tok['cache_creation_input_tokens']}(w:{tr.get('cache_creation_input_tokens',0)}) "
                f"cw1h={tok['cache_creation_input_tokens_above_1hr']}(w:{tr.get('cache_creation_1h',0)}) "
                f"out={tok['output_tokens']}(w:{tr['output_tokens']}) | "
                f"cost={rec['stored_cost_sum']:.8f}(w:{tr['cost_usd']:.8f}) err={c['error']}",
                flush=True,
            )

        all_out["runs"].append({
            "label": label,
            "provider": provider,
            "extra_env": extra_env,
            "versions": wdata["versions"],
            "stderr_tail": proc.stderr.strip()[-1000:],
            "cases": case_records,
        })

    out_path = HERE / "raw_autolog.json"
    out_path.write_text(json.dumps(all_out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved to {out_path}")

    for s in (s_anth, s_oai, s_gem):
        s.shutdown()


if __name__ == "__main__":
    main()
