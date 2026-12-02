#!/usr/bin/env bash
set -euo pipefail

# Create the three isolated uv virtual environments used by the Arize AX tracecheck scripts.
uv venv /tmp/ind-arize-ax-openinference-venv
uv pip install --python /tmp/ind-arize-ax-openinference-venv/bin/python \
  anthropic openai google-genai \
  opentelemetry-sdk opentelemetry-exporter-otlp-proto-http opentelemetry-exporter-otlp-proto-grpc \
  openinference-instrumentation-anthropic openinference-instrumentation-openai openinference-instrumentation-google-genai arize-otel

uv venv /tmp/ind-arize-ax-openllmetry-venv
uv pip install --python /tmp/ind-arize-ax-openllmetry-venv/bin/python \
  anthropic openai google-genai \
  opentelemetry-sdk opentelemetry-exporter-otlp-proto-http opentelemetry-exporter-otlp-proto-grpc \
  opentelemetry-instrumentation-anthropic opentelemetry-instrumentation-openai opentelemetry-instrumentation-google-generativeai

uv venv /tmp/ind-arize-ax-export-venv
uv pip install --python /tmp/ind-arize-ax-export-venv/bin/python arize pandas pyarrow
