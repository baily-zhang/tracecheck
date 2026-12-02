#!/usr/bin/env bash
set -euo pipefail

# Build isolated uv virtual environments for LangSmith tracecheck tests.
uv venv /tmp/ind-langsmith-openllmetry-venv
uv pip install --python /tmp/ind-langsmith-openllmetry-venv/bin/python \
  anthropic openai google-genai opentelemetry-sdk opentelemetry-exporter-otlp-proto-http \
  opentelemetry-instrumentation-anthropic opentelemetry-instrumentation-openai opentelemetry-instrumentation-google-generativeai

uv venv /tmp/ind-langsmith-openinference-venv
uv pip install --python /tmp/ind-langsmith-openinference-venv/bin/python \
  anthropic openai google-genai opentelemetry-sdk opentelemetry-exporter-otlp-proto-http \
  openinference-instrumentation-anthropic openinference-instrumentation-openai openinference-instrumentation-google-genai

uv venv /tmp/ind-langsmith-sdk-venv
uv pip install --python /tmp/ind-langsmith-sdk-venv/bin/python \
  langsmith anthropic openai google-genai opentelemetry-sdk opentelemetry-exporter-otlp-proto-http
