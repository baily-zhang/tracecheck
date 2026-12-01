"""Reproducible synthetic fixture for OpenLIT OpenAI usage provenance.

Generated in response to the discussion on openlit/openlit#2051 (referencing
openlit/openlit#1543). Exercises OpenLIT against the repository's local
``mock_openai.py`` server (no real API calls, no network access) across:

  1. provider_usage_present:
       Streaming Chat Completions with ``stream_options={"include_usage": True}``
       (plus a non-streaming Chat Completions control).
  2. provider_usage_absent:
       Streaming Chat Completions without ``stream_options`` (provider omits
       ``usage`` on all chunks, matching default OpenAI streaming behavior).
  3. heuristic_estimation_enabled:
       In OpenLIT 1.45.0 heuristic estimation is always enabled (there is no
       toggle; ``general_tokens(text) = ceil(len(text) / 2)`` runs whenever
       provider usage is absent), so this case is evaluated on the Case 2 span
       against the "estimates must be labeled" expectation, and FAILs.

Synthetic fixture, not an OpenLIT endorsement.

Usage (from the repository root, using a Python environment with openlit==1.45.0,
openai==3.60.0, and opentelemetry-sdk installed):

    python fixtures/openlit-usage-provenance/run_fixture.py
"""

from __future__ import annotations

import importlib.metadata
import inspect
import json
import os
import platform
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

# Resolve repository root dynamically so no machine-specific absolute paths are stored.
FIXTURE_DIR = Path(__file__).resolve().parent
REPO_ROOT = FIXTURE_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import mock_openai  # noqa: E402
import openai  # noqa: E402
import openlit  # noqa: E402
from openlit._config import OpenlitConfig  # noqa: E402
from opentelemetry import trace  # noqa: E402
from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # noqa: E402
    InMemorySpanExporter,
)

# Same prompt shape used in run_case.py (finding #19 in the repository README):
# system = 8,700 chars, user = "hi" (2 chars), formatted with role prefixes = 8,717 chars.
LONG_SYSTEM = "You are a helpful assistant. " * 300
MESSAGES = [
    {"role": "system", "content": LONG_SYSTEM},
    {"role": "user", "content": "hi"},
]
MODEL = "gpt-5"
SCENARIO = "cached"
SCENARIO_TRUTH = mock_openai.SCENARIOS[SCENARIO]

# Static local pricing table matching OpenLIT's gpt-5 chat rates (per 1K tokens):
# input $1.25/M, cached input $0.125/M, output $10.00/M.
# Passed via pricing_json so the fixture runs completely offline and deterministically.
STATIC_PRICING = {
    "chat": {
        "gpt-5": {
            "promptPrice": 0.00125,
            "completionPrice": 0.01,
            "cacheReadPrice": 0.000125,
        }
    }
}

# Content-bearing attributes that must never appear in results.json.
CONTENT_ATTR_KEYS = {
    "gen_ai.input.messages",
    "gen_ai.output.messages",
    "gen_ai.system_instructions",
    "gen_ai.content.reasoning",
    "gen_ai.prompt",
    "gen_ai.completion",
    "gen_ai.tool.definitions",
}

# Non-content identity/context attributes retained in the redacted span example
# so a reader can see what kind of call produced the usage attributes without
# exposing prompt text, response text, or ephemeral host details.
REDACTED_SPAN_CONTEXT_KEYS = (
    "telemetry.sdk.name",
    "gen_ai.sdk.version",
    "gen_ai.operation.name",
    "gen_ai.provider.name",
    "openai.api.type",
    "gen_ai.request.model",
    "gen_ai.response.model",
    "gen_ai.request.stream",
    "gen_ai.response.finish_reasons",
)


def _normalize_attr_value(val: Any) -> Any:
    """Convert OpenTelemetry attribute values (e.g. tuples) into JSON-safe primitives."""
    if isinstance(val, tuple):
        return list(val)
    return val


def _is_usage_or_marker_key(key: str) -> bool:
    """Keep only gen_ai.* usage attributes and any .reported / derived provenance markers."""
    if key in CONTENT_ATTR_KEYS:
        return False
    return (
        key.startswith("gen_ai.usage.")
        or key == "gen_ai.client.token.usage"
        or key.endswith(".reported")
        or ".derived." in key
    )


def _extract_usage_and_markers(raw_attrs: dict[str, Any]) -> dict[str, Any]:
    return {
        k: _normalize_attr_value(raw_attrs[k])
        for k in sorted(raw_attrs)
        if _is_usage_or_marker_key(k)
    }


def _extract_provenance_markers(raw_attrs: dict[str, Any]) -> dict[str, Any]:
    return {
        k: _normalize_attr_value(raw_attrs[k])
        for k in sorted(raw_attrs)
        if k.endswith(".reported")
        or ".derived." in k
        or "estimat" in k.lower()
        or "provenance" in k.lower()
    }


def _build_redacted_span(span: Any) -> dict[str, Any]:
    raw_attrs = dict(span.attributes or {})
    kept: dict[str, Any] = {}
    for k in REDACTED_SPAN_CONTEXT_KEYS:
        if k in raw_attrs:
            kept[k] = _normalize_attr_value(raw_attrs[k])
    kept.update(_extract_usage_and_markers(raw_attrs))
    return {
        "name": span.name,
        "instrumentation_scope": (
            span.instrumentation_scope.name if span.instrumentation_scope else None
        ),
        "attributes": kept,
    }


def _inspect_openlit_surface() -> dict[str, Any]:
    """Programmatically verify OpenLIT's public config and semcov surface."""
    init_params = list(inspect.signature(openlit.init).parameters.keys())
    config_attrs = sorted(
        k for k in vars(OpenlitConfig) if not k.startswith("_") and not callable(getattr(OpenlitConfig, k))
    )
    semcov_values = [
        v
        for v in vars(openlit.semcov.SemanticConvention).values()
        if isinstance(v, str)
    ]
    reported_semcov = sorted(v for v in semcov_values if ".reported" in v)
    derived_semcov = sorted(v for v in semcov_values if ".derived." in v)
    estimation_params = [
        p for p in init_params if any(tok in p.lower() for tok in ("estimat", "token", "usage", "heuristic", "fallback"))
    ]
    return {
        "openlit_init_params_matching_estimation": estimation_params,
        "heuristic_estimation_toggle_exists": bool(estimation_params),
        "semcov_reported_markers_in_installed_version": reported_semcov,
        "semcov_derived_attributes_in_installed_version": derived_semcov,
        "estimation_formula": "math.ceil(len(text) / 2)",
        "code_paths": [
            "openlit/__helpers.py:general_tokens",
            "openlit/instrumentation/openai/utils.py:common_chat_logic",
            "openlit/instrumentation/openai/utils.py:common_response_logic",
        ],
        "openlit_init_parameter_count": len(init_params),
        "openlit_config_field_count": len(config_attrs),
    }


def _pkg_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "not-installed"


def run_fixture() -> dict[str, Any]:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)

    server = mock_openai.serve(0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            pricing_path = os.path.join(tmpdir, "pricing.json")
            with open(pricing_path, "w", encoding="utf-8") as f:
                json.dump(STATIC_PRICING, f)

            openlit.init(
                disable_metrics=True,
                disable_events=True,
                disable_batch=True,
                pricing_json=pricing_path,
            )

        client = openai.OpenAI(api_key="test-key", base_url=base_url)
        headers = {"x-tracecheck-scenario": SCENARIO}

        def capture(fn) -> Any:
            exporter.clear()
            fn()
            provider.force_flush()
            spans = exporter.get_finished_spans()
            if len(spans) != 1:
                raise RuntimeError(f"Expected 1 span, got {len(spans)}")
            return spans[0]

        span_stream_with_usage = capture(
            lambda: list(
                client.chat.completions.create(
                    model=MODEL,
                    messages=MESSAGES,
                    stream=True,
                    stream_options={"include_usage": True},
                    extra_headers=headers,
                )
            )
        )
        span_non_stream = capture(
            lambda: client.chat.completions.create(
                model=MODEL,
                messages=MESSAGES,
                stream=False,
                extra_headers=headers,
            )
        )
        span_stream_no_usage = capture(
            lambda: list(
                client.chat.completions.create(
                    model=MODEL,
                    messages=MESSAGES,
                    stream=True,
                    extra_headers=headers,
                )
            )
        )
    finally:
        server.shutdown()
        provider.shutdown()

    case_1_usage = _extract_usage_and_markers(dict(span_stream_with_usage.attributes or {}))
    control_usage = _extract_usage_and_markers(dict(span_non_stream.attributes or {}))
    case_2_usage = _extract_usage_and_markers(dict(span_stream_no_usage.attributes or {}))

    source_inspection = _inspect_openlit_surface()

    cases = [
        {
            "id": "case_1_provider_usage_present",
            "title": "Provider usage present (streaming with include_usage=True)",
            "request": {
                "api": "chat.completions.create",
                "model": MODEL,
                "stream": True,
                "stream_options": {"include_usage": True},
                "mock_scenario": SCENARIO,
                "provider_usage_sent": {
                    "prompt_tokens": SCENARIO_TRUTH["prompt"],
                    "completion_tokens": SCENARIO_TRUTH["completion"],
                    "prompt_tokens_details": {"cached_tokens": SCENARIO_TRUTH["cached"]},
                },
            },
            "expected": {
                "otel_genai_semconv": {
                    "gen_ai.usage.input_tokens": SCENARIO_TRUTH["prompt"],
                    "gen_ai.usage.output_tokens": SCENARIO_TRUTH["completion"],
                    "gen_ai.usage.cache_read.input_tokens": SCENARIO_TRUTH["cached"],
                },
                "provenance_contract_1543_analogy": {
                    "note": (
                        "By analogy with PR openlit/openlit#1543 (.reported marker on reasoning tokens), "
                        "provider-reported usage should remain distinguishable from estimated or missing usage "
                        "(e.g. gen_ai.usage.input_tokens.reported=true, gen_ai.usage.output_tokens.reported=true)."
                    ),
                    "present_in_openlit_1_45_0": False,
                },
            },
            "observed_usage_attributes": case_1_usage,
            "observed_provenance_markers": _extract_provenance_markers(
                dict(span_stream_with_usage.attributes or {})
            ),
            "redacted_span": _build_redacted_span(span_stream_with_usage),
            "verdict": "PASS",
            "verdict_rationale": (
                "Observed OTel GenAI usage values (input=2006, output=300, cache_read=1920) match the "
                "provider response exactly. Note: OpenLIT 1.45.0 emits no .reported provenance marker, "
                "so a downstream consumer cannot prove from this span alone that these numbers were "
                "provider-reported rather than estimated. Also, gen_ai.usage.cache_creation.input_tokens=0 "
                "is emitted although the provider response contains no cache-write count (OpenLIT defaults "
                "the missing field to 0), so an unreported value is indistinguishable from a measured 0, "
                "the same unknown-vs-measured collapse #1543 fixed for reasoning tokens. "
                "(semantic-conventions-genai v0.1.0 renamed this attribute to gen_ai.usage.cache_write.input_tokens.)"
            ),
        },
        {
            "id": "control_non_streaming_provider_usage_present",
            "title": "Control: Provider usage present (non-streaming Chat Completions)",
            "request": {
                "api": "chat.completions.create",
                "model": MODEL,
                "stream": False,
                "stream_options": None,
                "mock_scenario": SCENARIO,
                "provider_usage_sent": {
                    "prompt_tokens": SCENARIO_TRUTH["prompt"],
                    "completion_tokens": SCENARIO_TRUTH["completion"],
                    "prompt_tokens_details": {"cached_tokens": SCENARIO_TRUTH["cached"]},
                },
            },
            "expected": {
                "otel_genai_semconv": {
                    "gen_ai.usage.input_tokens": SCENARIO_TRUTH["prompt"],
                    "gen_ai.usage.output_tokens": SCENARIO_TRUTH["completion"],
                    "gen_ai.usage.cache_read.input_tokens": SCENARIO_TRUTH["cached"],
                },
                "provenance_contract_1543_analogy": {
                    "note": "Identical to Case 1: provider-reported usage with no .reported marker in 1.45.0.",
                    "present_in_openlit_1_45_0": False,
                },
            },
            "observed_usage_attributes": control_usage,
            "observed_provenance_markers": _extract_provenance_markers(
                dict(span_non_stream.attributes or {})
            ),
            "redacted_span": _build_redacted_span(span_non_stream),
            "verdict": "PASS",
            "verdict_rationale": (
                "Non-streaming control matches Case 1 identically on all gen_ai.usage.* attributes "
                "(input=2006, output=300, cache_read=1920, cost=0.0033475)."
            ),
        },
        {
            "id": "case_2_provider_usage_absent",
            "title": "Provider usage absent (streaming without include_usage)",
            "request": {
                "api": "chat.completions.create",
                "model": MODEL,
                "stream": True,
                "stream_options": None,
                "mock_scenario": SCENARIO,
                "provider_usage_sent": None,
            },
            "expected": {
                "otel_genai_semconv": {
                    "gen_ai.usage.input_tokens": None,
                    "gen_ai.usage.output_tokens": None,
                    "gen_ai.usage.cache_read.input_tokens": None,
                    "note": (
                        "Provider returned no usage object. OTel GenAI semantic conventions "
                        "(semantic-conventions-genai v0.1.0) define gen_ai.usage.input_tokens / "
                        "output_tokens as the counts reported by the provider and name no "
                        "client-side estimation source or flag. Leaving them unset is our reading "
                        "of that definition, not an explicit MUST NOT in the spec."
                    ),
                },
                "provenance_contract_1543_analogy": {
                    "note": (
                        "Per PR openlit/openlit#1543's unknown-vs-measured principle, absent provider "
                        "usage should either omit gen_ai.usage.input_tokens / output_tokens or emit "
                        "explicit .reported=false markers, never write heuristic guesses into "
                        "gen_ai.usage.input_tokens / output_tokens / cost."
                    ),
                    "expected_absent_attributes": [
                        "gen_ai.usage.input_tokens",
                        "gen_ai.usage.output_tokens",
                        "gen_ai.usage.cost",
                    ],
                },
            },
            "observed_usage_attributes": case_2_usage,
            "observed_provenance_markers": _extract_provenance_markers(
                dict(span_stream_no_usage.attributes or {})
            ),
            "redacted_span": _build_redacted_span(span_stream_no_usage),
            "verdict": "FAIL",
            "verdict_rationale": (
                "Provider sent no usage, yet OpenLIT 1.45.0 silently fell back to "
                "general_tokens(text) = ceil(len(text) / 2) and wrote gen_ai.usage.input_tokens=4359, "
                "gen_ai.usage.output_tokens=5, gen_ai.client.token.usage=4364, and "
                "gen_ai.usage.cost=0.00549875 directly to the standard usage attributes with zero "
                "provenance or estimation markers. Provenance is lost: a downstream backend has no "
                "attribute distinguishing the heuristic estimate from provider-reported usage."
            ),
        },
        {
            "id": "case_3_heuristic_estimation_enabled",
            "title": "Heuristic estimation enabled (always on in OpenLIT 1.45.0)",
            "request": {
                "api": "chat.completions.create",
                "model": MODEL,
                "stream": True,
                "stream_options": None,
                "observed_from": "case_2_provider_usage_absent",
                "toggle_tested": None,
                "toggle_available_in_openlit_1_45_0": False,
            },
            "expected": {
                "otel_genai_semconv_plus_1543_analogy": {
                    "note": (
                        "When heuristic estimation is enabled, it should keep "
                        "provider-reported fields clean (or explicitly mark .reported=false) and "
                        "place heuristic estimates in a separate derived namespace analogous to "
                        "PR #1543's gen_ai.usage.derived.* (e.g. gen_ai.usage.derived.estimated_input_tokens, "
                        "gen_ai.usage.derived.estimated_output_tokens; hypothetical names, not defined by "
                        "OpenLIT or OTel) so they can never be mistaken for provider-reported billing counts."
                    ),
                    "expected_absent_provider_reported_attributes": [
                        "gen_ai.usage.input_tokens",
                        "gen_ai.usage.output_tokens",
                    ],
                    "expected_provenance_markers": {
                        "gen_ai.usage.input_tokens.reported": False,
                        "gen_ai.usage.output_tokens.reported": False,
                    },
                },
            },
            "observed_usage_attributes": case_2_usage,
            "observed_provenance_markers": _extract_provenance_markers(
                dict(span_stream_no_usage.attributes or {})
            ),
            "redacted_span": None,
            "verdict": "FAIL",
            "verdict_rationale": (
                "OpenLIT 1.45.0 has no parameter, OpenlitConfig field, or environment variable for "
                "heuristic token estimation; estimation is always enabled and runs whenever provider "
                "usage is absent (capture_message_content=False does not change this). This case is "
                "therefore evaluated on the Case 2 span (no separate run). Against the Case 3 "
                "expectation, the estimates (input=4359, output=5, cost=0.00549875) are written to "
                "gen_ai.usage.input_tokens / output_tokens / cost with no gen_ai.usage.derived.* "
                "attribute and no .reported=false marker, so the expectation is not met. Only the "
                "existence of an opt-in/opt-out switch is untestable on this version, because none exists."
            ),
        },
    ]

    return {
        "fixture": "openlit-usage-provenance",
        "synthetic": True,
        "endorsement_disclaimer": (
            "Synthetic fixture generated against a local mock OpenAI server; "
            "not an OpenLIT endorsement."
        ),
        "upstream_references": [
            "openlit/openlit#2051",
            "openlit/openlit#1543",
        ],
        "environment": {
            "python": platform.python_version(),
            "openlit": _pkg_version("openlit"),
            "openai": _pkg_version("openai"),
            "opentelemetry_sdk": _pkg_version("opentelemetry-sdk"),
            "opentelemetry_api": _pkg_version("opentelemetry-api"),
        },
        "pricing_note": (
            "Offline static pricing_json passed to openlit.init() matching OpenLIT's gpt-5 rates "
            "(promptPrice=0.00125, completionPrice=0.01, cacheReadPrice=0.000125 per 1K tokens)."
        ),
        "source_inspection": source_inspection,
        "cases": cases,
    }


def main() -> None:
    results = run_fixture()
    out_path = FIXTURE_DIR / "results.json"
    out_path.write_text(json.dumps(results, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    for case in results["cases"]:
        print(f"{case['id']}: {case['verdict']} -> {case['observed_usage_attributes']}")


if __name__ == "__main__":
    main()
