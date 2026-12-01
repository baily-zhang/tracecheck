"""Test Logfire 6.1.0 with optional `genai-prices` installed to measure client-side `operation.cost`
across Anthropic (including 1h cache write & mixed TTL & thinking & streaming) and OpenAI (cached & reasoning).
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent
REPO_ROOT = OUT_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import mock_anthropic
import mock_openai

PORT_ANT = 41505
PORT_OAI = 41506


def run_logfire_with_prices(base_ant: str, base_oai: str) -> dict:
    code = f"""
import importlib.metadata as m, json, os, sys
from pathlib import Path
sys.path.insert(0, {str(REPO_ROOT)!r})
import logfire, anthropic, run_case
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

exp = InMemorySpanExporter()
logfire.configure(send_to_logfire=False, console=False, metrics=False,
                  additional_span_processors=[SimpleSpanProcessor(exp)])
logfire.instrument_anthropic(suppress_other_instrumentation=True)
logfire.instrument_openai()

versions = {{p: m.version(p) for p in ['logfire', 'genai-prices', 'anthropic', 'openai']}}

ant_client = anthropic.Anthropic(api_key='test-key', base_url={base_ant!r})
ant_out = []
for case_id, mode, scenario, delta_style in run_case.SDK_CASES:
    exp.clear()
    headers = {{'x-tracecheck-scenario': scenario}}
    if delta_style:
        headers['x-tracecheck-delta-style'] = delta_style
    run_case.call_sdk(ant_client, mode, headers, thinking=(scenario == 'thinking'),
                      ttl='1h' if scenario.startswith('cache_write_') else None)
    logfire.force_flush()
    spans = [{{
        'name': s.name, 'scope': s.instrumentation_scope.name,
        'cost': s.attributes.get('operation.cost'),
        'in': s.attributes.get('gen_ai.usage.input_tokens'),
        'out': s.attributes.get('gen_ai.usage.output_tokens'),
        'cache_read': s.attributes.get('gen_ai.usage.cache_read.input_tokens'),
        'cache_creation': s.attributes.get('gen_ai.usage.cache_creation.input_tokens'),
    }} for s in exp.get_finished_spans() if 'gen_ai.usage.input_tokens' in s.attributes or 'operation.cost' in s.attributes]
    ant_out.append({{'case': case_id, 'scenario': scenario, 'spans': spans}})

oai_out = []
for case_id, mode, scenario, _ in run_case.OPENAI_CASES:
    exp.clear()
    headers = {{'x-tracecheck-scenario': scenario}}
    run_case.call_openai({base_oai!r}, mode, headers)
    logfire.force_flush()
    spans = [{{
        'name': s.name, 'scope': s.instrumentation_scope.name,
        'cost': s.attributes.get('operation.cost'),
        'in': s.attributes.get('gen_ai.usage.input_tokens'),
        'out': s.attributes.get('gen_ai.usage.output_tokens'),
        'cache_read': s.attributes.get('gen_ai.usage.cache_read.input_tokens'),
    }} for s in exp.get_finished_spans() if 'gen_ai.usage.input_tokens' in s.attributes or 'operation.cost' in s.attributes]
    oai_out.append({{'case': case_id, 'scenario': scenario, 'spans': spans}})

# Also inspect genai_prices exact rates for claude-sonnet-4-5 and gpt-5
from genai_prices.data_snapshot import get_snapshot
snap = get_snapshot()
rates = {{}}
for pid, mid in [('anthropic', 'claude-sonnet-4-5'), ('openai', 'gpt-5')]:
    prov = snap.find_provider(None, pid, None)
    model = prov.find_model(mid)
    rates[f'{{pid}}/{{mid}}'] = str(model.prices) if model else None

logfire.shutdown()
print('JSON_START')
print(json.dumps({{'versions': versions, 'rates': rates, 'anthropic': ant_out, 'openai': oai_out}}, indent=2))
"""
    p = subprocess.run(
        ["uv", "run", "-q", "--no-project", "--with", "logfire", "--with", "genai-prices",
         "--with", "anthropic", "--with", "openai", "--with", "opentelemetry-sdk", "python", "-c", code],
        capture_output=True, text=True, check=True,
    )
    return json.loads(p.stdout.split("JSON_START\n", 1)[1])


def main() -> None:
    s_ant = mock_anthropic.serve(PORT_ANT)
    s_oai = mock_openai.serve(PORT_OAI)
    threading.Thread(target=s_ant.serve_forever, daemon=True).start()
    threading.Thread(target=s_oai.serve_forever, daemon=True).start()
    try:
        res = run_logfire_with_prices(f"http://127.0.0.1:{PORT_ANT}", f"http://127.0.0.1:{PORT_OAI}")
        (OUT_DIR / "logfire_genai_prices.json").write_text(json.dumps(res, indent=2))
        print(json.dumps(res, indent=2))
    finally:
        s_ant.shutdown()
        s_oai.shutdown()


if __name__ == "__main__":
    main()
