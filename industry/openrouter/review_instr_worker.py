"""Reviewer's own instrumentor check: one real OpenRouter streaming call (ernie :free,
reasoning on, NO stream_options) under OpenLLMetry or OpenInference, spans to
InMemorySpanExporter. Prints one JSON line (no credentials). Usage:
  uv run --no-project --with openai==3.62.0 --with opentelemetry-sdk==1.45.3 \
    --with <instrumentor==ver> python review_instr_worker.py <openllmetry|openinference> <run_id>
"""

import importlib.metadata as md
import json
import os
import sys
import time
import urllib.parse
import urllib.request

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

stack, run = sys.argv[1], sys.argv[2]
key = None
for line in open(os.path.expanduser("~/.tracecheck-secrets/openrouter.env"), encoding="utf-8"):
    k, _, v = line.strip().partition("=")
    if k.removeprefix("export ").strip() == "OPENROUTER_API_KEY":
        key = v.strip().strip("\"'")
MODEL = "baidu/ernie-5.5-flash-preview:free"
models = json.load(urllib.request.urlopen("https://openrouter.ai/api/v1/models", timeout=30))["data"]
m = next(x for x in models if x["id"] == MODEL)
assert all(v is None or float(v) == 0 for v in m["pricing"].values()), "non-free"

exp = InMemorySpanExporter()
tp = TracerProvider()
tp.add_span_processor(SimpleSpanProcessor(exp))
trace.set_tracer_provider(tp)
if stack == "openllmetry":
    from opentelemetry.instrumentation.openai import OpenAIInstrumentor
    OpenAIInstrumentor().instrument()
else:
    from openinference.instrumentation.openai import OpenAIInstrumentor
    OpenAIInstrumentor().instrument(tracer_provider=tp)
import openai

client = openai.OpenAI(base_url="https://openrouter.ai/api/v1", api_key=key)
usage, gid, rmodel = None, None, None
for ch in client.chat.completions.create(
    model=MODEL, stream=True, temperature=0, max_tokens=500, user=f"{run}-{stack}",
    messages=[{"role": "user", "content": "Is 91 a prime number? Think briefly, then answer yes or no."}],
    extra_body={"reasoning": {"effort": "medium"}},
):
    gid = gid or ch.id
    rmodel = rmodel or ch.model
    if ch.usage is not None:
        usage = ch.usage.model_dump()
spans = [{"name": s.name, "scope": s.instrumentation_scope.name,
          "attrs": {k: (list(v) if isinstance(v, tuple) else v) for k, v in (s.attributes or {}).items()
                    if any(w in k for w in ("usage", "token", "model", "provider", "system", "cost"))}}
         for s in exp.get_finished_spans()]
gen = None
for _ in range(90):
    req = urllib.request.Request("https://openrouter.ai/api/v1/generation?" + urllib.parse.urlencode({"id": gid}),
                                 headers={"Authorization": f"Bearer {key}"})
    try:
        d = json.load(urllib.request.urlopen(req, timeout=30))["data"]
        gen = {k: d.get(k) for k in ("external_user", "model", "native_tokens_prompt", "native_tokens_completion",
                                       "native_tokens_cached", "native_tokens_reasoning", "tokens_prompt",
                                       "tokens_completion", "total_cost", "provider_name")}
        break
    except urllib.error.HTTPError:
        time.sleep(1)
vers = {p: md.version(p) for p in ("openai", "opentelemetry-sdk") }
for p in ("opentelemetry-instrumentation-openai", "openinference-instrumentation-openai"):
    try:
        vers[p] = md.version(p)
    except md.PackageNotFoundError:
        pass
print(json.dumps({"stack": stack, "versions": vers, "id": gid, "resp_model": rmodel, "usage": usage, "spans": spans, "generation": gen}))
