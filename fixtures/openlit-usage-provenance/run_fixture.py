"""Reproducible synthetic fixture for OpenLIT OpenAI usage provenance.

Generated in response to the discussion on openlit/openlit#2051 (referencing
openlit/openlit#1543 and openlit/openlit#2052). Exercises any installed OpenLIT
version against the repository's local ``mock_openai.py`` server (no real API
calls, no network access) across three cases plus a non-streaming control:

  1. provider_usage_present:
       Streaming Chat Completions with ``stream_options={"include_usage": True}``
       (plus a non-streaming Chat Completions control).
  2. provider_usage_absent:
       Streaming Chat Completions without ``stream_options`` (provider omits
       ``usage`` on all chunks, matching default OpenAI streaming behavior).
  3. heuristic_estimation_enabled:
       Evaluates whether heuristic estimates (when enabled or always-on) stay
       out of provider-reported ``gen_ai.usage.*`` fields and are placed only
       under ``derived.*`` (``gen_ai.usage.derived.*`` per openlit/openlit#1543).

All cases are evaluated automatically by ``evaluate_usage_provenance_contract()``
against the observable contract proposed by Roy Tong in openlit/openlit#2051:

    Absence of provider usage must not populate ``gen_ai.usage.*`` as if
    reported, while any estimate goes to ``derived.*``.

Two compliant implementations satisfy this contract when provider usage is
absent:
  - Emit no heuristic estimates and omit ``gen_ai.usage.*`` / ``gen_ai.client.token.usage``
    (e.g., the approach in PR openlit/openlit#2052).
  - Leave provider-reported ``gen_ai.usage.*`` fields unset (optionally setting
    ``.reported=false`` markers per openlit/openlit#1543) and write heuristic
    estimates exclusively under ``derived.*`` (e.g., ``gen_ai.usage.derived.*``).

Synthetic fixture, not an OpenLIT endorsement.

Usage (from the repository root):

    # Run using the active Python interpreter (with openlit, openai, opentelemetry-sdk)
    python3 fixtures/openlit-usage-provenance/run_fixture.py

    # Run against any installed OpenLIT version by specifying its interpreter
    OPENLIT_PYTHON=.venv-openlit/bin/python python3 fixtures/openlit-usage-provenance/run_fixture.py

    # Write output to a custom path (or '-' for stdout only) without overwriting results.json
    OPENLIT_PYTHON=.venv-openlit-pr2052/bin/python \\
        python3 fixtures/openlit-usage-provenance/run_fixture.py --output -

    # Run built-in contract checker self-tests (no openlit install required)
    python3 fixtures/openlit-usage-provenance/run_fixture.py --self-test
"""

from __future__ import annotations

import argparse
import importlib.metadata
import inspect
import json
import os
import platform
import subprocess
import sys
import tempfile
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# Resolve repository root dynamically so no machine-specific absolute paths are stored.
FIXTURE_DIR = Path(__file__).resolve().parent
REPO_ROOT = FIXTURE_DIR.parents[1]

PROVENANCE_CONTRACT = {
    "proposed_by": "Roy Tong (openlit/openlit#2051)",
    "statement": (
        "Absence of provider usage must not populate gen_ai.usage.* as if "
        "reported, while any estimate goes to derived.*."
    ),
    "convention_reference": "openlit/openlit#1543 (.reported / gen_ai.usage.derived.*)",
    "accepted_compliant_implementations": [
        (
            "Omit provider-reported usage/cost attributes when provider usage is "
            "absent and emit no heuristic estimates (e.g., PR openlit/openlit#2052)."
        ),
        (
            "Leave provider-reported gen_ai.usage.* fields unset (optionally "
            "emitting .reported=false markers per openlit/openlit#1543) and write "
            "any heuristic estimates exclusively under derived.* (e.g., "
            "gen_ai.usage.derived.*)."
        ),
    ],
}

# Same prompt shape used in run_case.py (finding #19 in the repository README):
# system = 8,700 chars, user = "hi" (2 chars), formatted with role prefixes = 8,717 chars.
LONG_SYSTEM = "You are a helpful assistant. " * 300
MESSAGES = [
    {"role": "system", "content": LONG_SYSTEM},
    {"role": "user", "content": "hi"},
]
MODEL = "gpt-5"
SCENARIO = "cached"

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


def _is_numeric(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _is_derived_key(key: str) -> bool:
    """Return True if key belongs to the derived.* / gen_ai.usage.derived.* namespace."""
    return (
        key.startswith("gen_ai.usage.derived.")
        or key.startswith("derived.")
        or ".derived." in key
    )


def _is_reported_marker_key(key: str) -> bool:
    """Return True if key is an explicit boolean .reported provenance marker."""
    return key.endswith(".reported")


def _is_reported_like_usage_key(key: str) -> bool:
    """Return True for span keys that assert provider-reported usage or cost.

    Excludes ``derived.*`` / ``gen_ai.usage.derived.*`` estimate attributes and
    boolean ``.reported`` provenance markers. Includes OpenLIT's top-level
    ``gen_ai.client.token.usage`` span attribute because it mirrors the sum of
    input and output token counts as if reported.
    """
    if key in CONTENT_ATTR_KEYS or _is_derived_key(key) or _is_reported_marker_key(key):
        return False
    return key.startswith("gen_ai.usage.") or key == "gen_ai.client.token.usage"


def _is_usage_or_marker_key(key: str) -> bool:
    """Keep only gen_ai.* usage attributes and any .reported / derived provenance markers."""
    if key in CONTENT_ATTR_KEYS:
        return False
    return (
        key.startswith("gen_ai.usage.")
        or key == "gen_ai.client.token.usage"
        or _is_derived_key(key)
        or _is_reported_marker_key(key)
    )


def _extract_usage_and_markers(raw_attrs: Mapping[str, Any]) -> dict[str, Any]:
    return {
        k: _normalize_attr_value(raw_attrs[k])
        for k in sorted(raw_attrs)
        if _is_usage_or_marker_key(k) and raw_attrs[k] is not None
    }


def _extract_provenance_markers(raw_attrs: Mapping[str, Any]) -> dict[str, Any]:
    return {
        k: _normalize_attr_value(raw_attrs[k])
        for k in sorted(raw_attrs)
        if raw_attrs[k] is not None
        and (
            _is_reported_marker_key(k)
            or _is_derived_key(k)
            or "estimat" in k.lower()
            or "provenance" in k.lower()
        )
    }


def _format_kv(attrs: Mapping[str, Any]) -> str:
    return ", ".join(f"{k}={attrs[k]!r}" for k in sorted(attrs))


def evaluate_usage_provenance_contract(
    span_attributes: Mapping[str, Any] | None,
    provider_usage_present: bool | None,
    *,
    expected_provider_usage: Mapping[str, int | float] | None = None,
    require_estimate_in_derived: bool = False,
) -> dict[str, Any]:
    """Evaluate a span against the Roy Tong / #2051 usage provenance contract.

    Contract:
        When provider usage is absent, an instrumentation MUST NOT populate
        ``gen_ai.usage.*`` (or ``gen_ai.client.token.usage``) as if reported;
        any client-side estimate MUST live exclusively under ``derived.*``
        (e.g., ``gen_ai.usage.derived.*`` following openlit/openlit#1543).

    Args:
        span_attributes: Span attribute mapping (or ``None`` if no span was captured).
        provider_usage_present: ``True`` if the provider response included usage,
            ``False`` if the provider omitted usage, or ``None`` if unknown.
        expected_provider_usage: Optional expected provider-reported attribute values
            checked when ``provider_usage_present=True``.
        require_estimate_in_derived: When ``True`` (Case 3: heuristic estimation
            enabled), a clean span with no ``gen_ai.usage.*`` pollution AND no
            ``derived.*`` estimate returns ``UNPROVABLE`` rather than ``PASS``,
            because no heuristic estimate was emitted to test isolation on.

    Returns:
        A dict containing ``verdict`` (``"PASS"`` | ``"FAIL"`` | ``"UNPROVABLE"``),
        ``reason`` (human-readable explanation), ``compliance_mode``, and
        ``checked`` diagnostic fields.
    """
    if span_attributes is None:
        return {
            "verdict": "UNPROVABLE",
            "reason": (
                "No span attributes were supplied for evaluation; contract "
                "compliance cannot be determined."
            ),
            "compliance_mode": "no_span",
            "checked": {
                "provider_usage_present": provider_usage_present,
                "require_estimate_in_derived": require_estimate_in_derived,
                "reported_like_usage_attributes": {},
                "derived_attributes": {},
                "reported_markers": {},
            },
        }

    present_attrs = {
        k: _normalize_attr_value(v)
        for k, v in span_attributes.items()
        if v is not None
    }
    reported_like = {
        k: present_attrs[k]
        for k in sorted(present_attrs)
        if _is_reported_like_usage_key(k)
    }
    derived_attrs = {
        k: present_attrs[k]
        for k in sorted(present_attrs)
        if _is_derived_key(k)
    }
    reported_markers = {
        k: present_attrs[k]
        for k in sorted(present_attrs)
        if _is_reported_marker_key(k)
    }

    checked = {
        "provider_usage_present": provider_usage_present,
        "require_estimate_in_derived": require_estimate_in_derived,
        "reported_like_usage_attributes": reported_like,
        "derived_attributes": derived_attrs,
        "reported_markers": reported_markers,
    }

    if provider_usage_present is None:
        if reported_like:
            false_markers = {
                k: v
                for k, v in reported_markers.items()
                if v is False and k[: -len(".reported")] in reported_like
            }
            if false_markers:
                return {
                    "verdict": "FAIL",
                    "reason": (
                        "Span populates reported-style usage attributes "
                        f"({_format_kv(reported_like)}) while also asserting "
                        f"unreported markers ({_format_kv(false_markers)})."
                    ),
                    "compliance_mode": "contradictory_markers",
                    "checked": checked,
                }
            if not reported_markers:
                return {
                    "verdict": "UNPROVABLE",
                    "reason": (
                        "Provider usage presence is unknown and the span populates "
                        f"gen_ai.usage.* ({_format_kv(reported_like)}) with no "
                        ".reported provenance markers; provenance cannot be proved "
                        "from the span alone."
                    ),
                    "compliance_mode": "unprovable_without_ground_truth",
                    "checked": checked,
                }
        return {
            "verdict": "UNPROVABLE",
            "reason": (
                "Provider usage presence is unknown; without knowing whether the "
                "provider returned usage, contract compliance cannot be proved."
            ),
            "compliance_mode": "unprovable_without_ground_truth",
            "checked": checked,
        }

    if provider_usage_present:
        expected_map = (
            dict(expected_provider_usage)
            if expected_provider_usage is not None
            else None
        )
        missing: list[str] = []
        mismatched: list[str] = []
        contradictory_markers: dict[str, Any] = {}

        if expected_map is not None:
            keys_to_check = sorted(expected_map)
            for key in keys_to_check:
                exp_val = expected_map[key]
                if key not in present_attrs:
                    missing.append(key)
                elif not _is_numeric(present_attrs[key]) or present_attrs[key] != exp_val:
                    mismatched.append(
                        f"{key} (expected {exp_val!r}, got {present_attrs[key]!r})"
                    )
                marker_key = f"{key}.reported"
                if reported_markers.get(marker_key) is False:
                    contradictory_markers[marker_key] = False
        else:
            for key in ("gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens"):
                if key not in present_attrs or not _is_numeric(present_attrs[key]):
                    missing.append(key)
                marker_key = f"{key}.reported"
                if reported_markers.get(marker_key) is False:
                    contradictory_markers[marker_key] = False

        if missing or mismatched or contradictory_markers:
            parts: list[str] = []
            if missing:
                parts.append(f"missing expected provider usage attributes: {', '.join(missing)}")
            if mismatched:
                parts.append(f"value mismatches: {'; '.join(mismatched)}")
            if contradictory_markers:
                parts.append(
                    f"contradictory .reported=false markers: {_format_kv(contradictory_markers)}"
                )
            return {
                "verdict": "FAIL",
                "reason": "Provider returned usage, but span failed validation: " + "; ".join(parts) + ".",
                "compliance_mode": "provider_usage_mismatch",
                "checked": checked,
            }

        notes: list[str] = []
        if expected_map is not None:
            matched_summary = _format_kv(
                {k: present_attrs[k] for k in sorted(expected_map)}
            )
            notes.append(
                f"Provider-reported usage attributes match the mock provider response ({matched_summary})."
            )
        else:
            notes.append(
                "Provider-reported usage attributes are present as numeric values."
            )

        if reported_markers:
            notes.append(f"Observed provenance markers: {_format_kv(reported_markers)}.")
        else:
            notes.append(
                "No .reported provenance markers were emitted, so a downstream consumer "
                "cannot prove from this span alone that these counts came from the provider."
            )

        if (
            "gen_ai.usage.cache_creation.input_tokens" in reported_like
            and (expected_map is None or "gen_ai.usage.cache_creation.input_tokens" not in expected_map)
            and reported_like["gen_ai.usage.cache_creation.input_tokens"] == 0
        ):
            notes.append(
                "Also observed gen_ai.usage.cache_creation.input_tokens=0 although the "
                "provider sent no cache-write count (unknown-vs-measured 0 collapse; "
                "semantic-conventions-genai v0.1.0 renamed this attribute to "
                "gen_ai.usage.cache_write.input_tokens)."
            )

        return {
            "verdict": "PASS",
            "reason": " ".join(notes),
            "compliance_mode": "provider_reported_matched",
            "checked": checked,
        }

    # provider_usage_present is False
    false_positive_markers = {
        k: v for k, v in reported_markers.items() if v is True
    }
    if reported_like or false_positive_markers:
        problems: list[str] = []
        if reported_like:
            problems.append(
                "populated reported-style usage attributes "
                f"({_format_kv(reported_like)}) while provider usage was absent"
            )
        if false_positive_markers:
            problems.append(
                f"emitted {_format_kv(false_positive_markers)} while provider usage was absent"
            )
        marker_note = (
            f"Observed provenance markers: {_format_kv(reported_markers)}."
            if reported_markers
            else "No .reported markers were emitted."
        )
        derived_note = (
            f"Derived attributes also present: {_format_kv(derived_attrs)}."
            if derived_attrs
            else "No derived.* attributes were emitted."
        )
        return {
            "verdict": "FAIL",
            "reason": (
                "Contract violation: " + " and ".join(problems) + ". "
                + marker_note + " " + derived_note
            ),
            "compliance_mode": "contract_violation",
            "checked": checked,
        }

    # Core contract satisfied: no gen_ai.usage.* (as-if-reported) and no .reported=True.
    if derived_attrs:
        marker_note = (
            f" Provenance markers: {_format_kv(reported_markers)}."
            if reported_markers
            else ""
        )
        return {
            "verdict": "PASS",
            "reason": (
                "Contract satisfied (derived.* isolation mode): provider usage was absent, "
                "gen_ai.usage.* reported fields were left unset, and client estimates were "
                f"isolated under derived.* ({_format_kv(derived_attrs)}).{marker_note}"
            ),
            "compliance_mode": "isolated_in_derived",
            "checked": checked,
        }

    if require_estimate_in_derived:
        return {
            "verdict": "UNPROVABLE",
            "reason": (
                "Core absence contract is satisfied (no gen_ai.usage.* values were populated), "
                "but no derived.* estimate attributes were emitted. This implementation omits "
                "heuristic estimation rather than isolating estimates under derived.*, so "
                "heuristic-estimation isolation cannot be proven on this span."
            ),
            "compliance_mode": "no_estimate_emitted",
            "checked": checked,
        }

    marker_note = (
        f" Provenance markers: {_format_kv(reported_markers)}."
        if reported_markers
        else ""
    )
    return {
        "verdict": "PASS",
        "reason": (
            "Contract satisfied (omission mode): provider usage was absent, "
            "gen_ai.usage.* and gen_ai.client.token.usage were left unset, and no "
            f"heuristic estimates were written.{marker_note}"
        ),
        "compliance_mode": "omitted_no_estimate",
        "checked": checked,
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


def _inspect_openlit_surface(openlit_mod: Any) -> dict[str, Any]:
    """Programmatically verify the installed OpenLIT package's config and semcov surface."""
    init_params = list(inspect.signature(openlit_mod.init).parameters.keys())
    config_field_count: int | None = None
    try:
        from openlit._config import OpenlitConfig  # type: ignore[import-not-found]

        config_attrs = sorted(
            k
            for k in vars(OpenlitConfig)
            if not k.startswith("_") and not callable(getattr(OpenlitConfig, k))
        )
        config_field_count = len(config_attrs)
    except Exception:
        config_field_count = None

    semcov_values: list[str] = []
    try:
        semcov_cls = openlit_mod.semcov.SemanticConvention
        semcov_values = [
            v for v in vars(semcov_cls).values() if isinstance(v, str)
        ]
    except Exception:
        semcov_values = []

    reported_semcov = sorted(v for v in semcov_values if ".reported" in v)
    derived_semcov = sorted(v for v in semcov_values if ".derived." in v)
    estimation_params = [
        p
        for p in init_params
        if any(
            tok in p.lower()
            for tok in ("estimat", "token", "usage", "heuristic", "fallback")
        )
    ]

    openai_utils_uses_general_tokens: dict[str, bool | None] = {
        "module_imports_general_tokens": None,
        "common_chat_logic_calls_general_tokens": None,
        "common_response_logic_calls_general_tokens": None,
    }
    try:
        from openlit.instrumentation.openai import utils as openai_utils  # type: ignore[import-not-found]

        openai_utils_uses_general_tokens["module_imports_general_tokens"] = hasattr(
            openai_utils, "general_tokens"
        )
        for fn_name, key in (
            ("common_chat_logic", "common_chat_logic_calls_general_tokens"),
            ("common_response_logic", "common_response_logic_calls_general_tokens"),
        ):
            fn = getattr(openai_utils, fn_name, None)
            if fn is not None:
                try:
                    src = inspect.getsource(fn)
                    openai_utils_uses_general_tokens[key] = "general_tokens(" in src
                except (OSError, TypeError):
                    openai_utils_uses_general_tokens[key] = None
    except Exception:
        pass

    return {
        "openlit_init_params_matching_estimation": estimation_params,
        "heuristic_estimation_toggle_exists": bool(estimation_params),
        "semcov_reported_markers_in_installed_version": reported_semcov,
        "semcov_derived_attributes_in_installed_version": derived_semcov,
        "openai_utils_general_tokens_check": openai_utils_uses_general_tokens,
        "openlit_init_parameter_count": len(init_params),
        "openlit_config_field_count": config_field_count,
    }


def _pkg_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "not-installed"


def _filtered_openlit_init_kwargs(openlit_mod: Any, desired: Mapping[str, Any]) -> dict[str, Any]:
    """Pass only init kwargs accepted by the installed openlit version."""
    sig = inspect.signature(openlit_mod.init)
    accepts_var_kw = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    if accepts_var_kw:
        return dict(desired)
    return {k: v for k, v in desired.items() if k in sig.parameters}


def run_fixture() -> dict[str, Any]:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    import mock_openai  # noqa: PLC0415
    import openai  # noqa: PLC0415
    import openlit  # noqa: PLC0415
    from opentelemetry import trace  # noqa: PLC0415
    from opentelemetry.sdk.trace import TracerProvider  # noqa: PLC0415
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: PLC0415
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # noqa: PLC0415
        InMemorySpanExporter,
    )

    scenario_truth = mock_openai.SCENARIOS[SCENARIO]
    expected_provider_usage = {
        "gen_ai.usage.input_tokens": scenario_truth["prompt"],
        "gen_ai.usage.output_tokens": scenario_truth["completion"],
        "gen_ai.usage.cache_read.input_tokens": scenario_truth["cached"],
    }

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

            init_kwargs = _filtered_openlit_init_kwargs(
                openlit,
                {
                    "disable_metrics": True,
                    "disable_events": True,
                    "disable_batch": True,
                    "pricing_json": pricing_path,
                },
            )
            openlit.init(**init_kwargs)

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

    case_1_raw = dict(span_stream_with_usage.attributes or {})
    control_raw = dict(span_non_stream.attributes or {})
    case_2_raw = dict(span_stream_no_usage.attributes or {})

    case_1_usage = _extract_usage_and_markers(case_1_raw)
    control_usage = _extract_usage_and_markers(control_raw)
    case_2_usage = _extract_usage_and_markers(case_2_raw)

    case_1_markers = _extract_provenance_markers(case_1_raw)
    control_markers = _extract_provenance_markers(control_raw)
    case_2_markers = _extract_provenance_markers(case_2_raw)

    source_inspection = _inspect_openlit_surface(openlit)
    openlit_version = _pkg_version("openlit")

    # Evaluate all cases through the single contract checker.
    case_1_eval = evaluate_usage_provenance_contract(
        case_1_raw,
        provider_usage_present=True,
        expected_provider_usage=expected_provider_usage,
    )
    control_eval = evaluate_usage_provenance_contract(
        control_raw,
        provider_usage_present=True,
        expected_provider_usage=expected_provider_usage,
    )
    case_2_eval = evaluate_usage_provenance_contract(
        case_2_raw,
        provider_usage_present=False,
        require_estimate_in_derived=False,
    )
    case_3_eval = evaluate_usage_provenance_contract(
        case_2_raw,
        provider_usage_present=False,
        require_estimate_in_derived=True,
    )

    toggle_exists = source_inspection["heuristic_estimation_toggle_exists"]
    case_3_title = (
        "Heuristic estimation enabled (toggle detected in installed version; "
        "evaluated on Case 2 default span)"
        if toggle_exists
        else f"Heuristic estimation enabled (no toggle in openlit {openlit_version}; evaluated on Case 2 span)"
    )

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
                "provider_usage_present": True,
                "provider_usage_sent": {
                    "prompt_tokens": scenario_truth["prompt"],
                    "completion_tokens": scenario_truth["completion"],
                    "prompt_tokens_details": {"cached_tokens": scenario_truth["cached"]},
                    "completion_tokens_details": {
                        "reasoning_tokens": scenario_truth["reasoning"]
                    },
                },
            },
            "expected": {
                "otel_genai_semconv": expected_provider_usage,
                "provenance_contract": {
                    "rule": (
                        "Provider-reported usage values match the provider response "
                        "and carry no contradictory .reported=false marker."
                    ),
                    "reported_markers_present_in_installed_version": any(
                        _is_reported_marker_key(k) for k in case_1_markers
                    ),
                },
            },
            "observed_usage_attributes": case_1_usage,
            "observed_provenance_markers": case_1_markers,
            "redacted_span": _build_redacted_span(span_stream_with_usage),
            "contract_evaluation": case_1_eval,
            "verdict": case_1_eval["verdict"],
            "verdict_rationale": case_1_eval["reason"],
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
                "provider_usage_present": True,
                "provider_usage_sent": {
                    "prompt_tokens": scenario_truth["prompt"],
                    "completion_tokens": scenario_truth["completion"],
                    "prompt_tokens_details": {"cached_tokens": scenario_truth["cached"]},
                    "completion_tokens_details": {
                        "reasoning_tokens": scenario_truth["reasoning"]
                    },
                },
            },
            "expected": {
                "otel_genai_semconv": expected_provider_usage,
                "provenance_contract": {
                    "rule": "Same as Case 1 on the non-streaming path.",
                    "reported_markers_present_in_installed_version": any(
                        _is_reported_marker_key(k) for k in control_markers
                    ),
                },
            },
            "observed_usage_attributes": control_usage,
            "observed_provenance_markers": control_markers,
            "redacted_span": _build_redacted_span(span_non_stream),
            "contract_evaluation": control_eval,
            "verdict": control_eval["verdict"],
            "verdict_rationale": control_eval["reason"],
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
                "provider_usage_present": False,
                "provider_usage_sent": None,
            },
            "expected": {
                "provenance_contract": {
                    "rule": PROVENANCE_CONTRACT["statement"],
                    "compliant_option_a": (
                        "Omit gen_ai.usage.* and gen_ai.client.token.usage and emit "
                        "no heuristic estimates (e.g., PR openlit/openlit#2052)."
                    ),
                    "compliant_option_b": (
                        "Keep gen_ai.usage.* reported fields unset (optionally emit "
                        ".reported=false markers per #1543) and write any heuristic "
                        "estimates only under derived.* (e.g., gen_ai.usage.derived.*)."
                    ),
                },
            },
            "observed_usage_attributes": case_2_usage,
            "observed_provenance_markers": case_2_markers,
            "redacted_span": _build_redacted_span(span_stream_no_usage),
            "contract_evaluation": case_2_eval,
            "verdict": case_2_eval["verdict"],
            "verdict_rationale": case_2_eval["reason"],
        },
        {
            "id": "case_3_heuristic_estimation_enabled",
            "title": case_3_title,
            "request": {
                "api": "chat.completions.create",
                "model": MODEL,
                "stream": True,
                "stream_options": None,
                "mock_scenario": SCENARIO,
                "provider_usage_present": False,
                "provider_usage_sent": None,
                "observed_from": "case_2_provider_usage_absent",
                "toggle_tested": None,
                "toggle_available_in_installed_version": toggle_exists,
            },
            "expected": {
                "provenance_contract": {
                    "rule": (
                        "When heuristic estimation runs, provider-reported gen_ai.usage.* "
                        "fields must remain unset (optionally marked .reported=false) and "
                        "all estimates must be written only under derived.* (e.g., "
                        "gen_ai.usage.derived.* per openlit/openlit#1543). If an "
                        "implementation omits heuristic estimation altogether (e.g., PR #2052) "
                        "and exposes no toggle, this case is UNPROVABLE while Case 2 PASSes."
                    ),
                },
            },
            "observed_usage_attributes": case_2_usage,
            "observed_provenance_markers": case_2_markers,
            "redacted_span": None,
            "contract_evaluation": case_3_eval,
            "verdict": case_3_eval["verdict"],
            "verdict_rationale": case_3_eval["reason"],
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
            "openlit/openlit#2052",
        ],
        "contract": PROVENANCE_CONTRACT,
        "environment": {
            "python": platform.python_version(),
            "openlit": openlit_version,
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


def _run_self_tests() -> None:
    """Verify evaluate_usage_provenance_contract() across all contract branches."""
    # 1. Provider usage present & matching -> PASS
    r1 = evaluate_usage_provenance_contract(
        {
            "gen_ai.usage.input_tokens": 2006,
            "gen_ai.usage.output_tokens": 300,
            "gen_ai.usage.cache_read.input_tokens": 1920,
        },
        provider_usage_present=True,
        expected_provider_usage={
            "gen_ai.usage.input_tokens": 2006,
            "gen_ai.usage.output_tokens": 300,
            "gen_ai.usage.cache_read.input_tokens": 1920,
        },
    )
    assert r1["verdict"] == "PASS", r1

    # 2. Provider usage absent + 1.45.0 unflagged estimates in gen_ai.usage.* -> FAIL
    r2_145 = evaluate_usage_provenance_contract(
        {
            "gen_ai.usage.input_tokens": 4359,
            "gen_ai.usage.output_tokens": 5,
            "gen_ai.usage.cost": 0.00549875,
            "gen_ai.client.token.usage": 4364,
        },
        provider_usage_present=False,
    )
    assert r2_145["verdict"] == "FAIL", r2_145

    # 3. Provider usage absent + PR #2052 style (omit all usage/cost, no estimates) ->
    #    Case 2 PASS, Case 3 UNPROVABLE
    r2_2052 = evaluate_usage_provenance_contract(
        {"gen_ai.request.model": "gpt-5", "gen_ai.request.stream": True},
        provider_usage_present=False,
    )
    assert r2_2052["verdict"] == "PASS", r2_2052
    assert r2_2052["compliance_mode"] == "omitted_no_estimate", r2_2052

    r3_2052 = evaluate_usage_provenance_contract(
        {"gen_ai.request.model": "gpt-5", "gen_ai.request.stream": True},
        provider_usage_present=False,
        require_estimate_in_derived=True,
    )
    assert r3_2052["verdict"] == "UNPROVABLE", r3_2052

    # 4. Provider usage absent + #1543 style (estimates only in derived.*, optional .reported=False) ->
    #    Case 2 PASS, Case 3 PASS
    derived_span = {
        "gen_ai.usage.input_tokens.reported": False,
        "gen_ai.usage.output_tokens.reported": False,
        "gen_ai.usage.derived.estimated_input_tokens": 4359,
        "gen_ai.usage.derived.estimated_output_tokens": 5,
    }
    r2_1543 = evaluate_usage_provenance_contract(derived_span, provider_usage_present=False)
    assert r2_1543["verdict"] == "PASS", r2_1543
    assert r2_1543["compliance_mode"] == "isolated_in_derived", r2_1543

    r3_1543 = evaluate_usage_provenance_contract(
        derived_span,
        provider_usage_present=False,
        require_estimate_in_derived=True,
    )
    assert r3_1543["verdict"] == "PASS", r3_1543

    # 5. Provider usage absent + estimates in gen_ai.usage.* even with .reported=False -> FAIL
    r_leak = evaluate_usage_provenance_contract(
        {
            "gen_ai.usage.input_tokens": 4359,
            "gen_ai.usage.input_tokens.reported": False,
        },
        provider_usage_present=False,
    )
    assert r_leak["verdict"] == "FAIL", r_leak

    # 6. Provider usage absent + false-positive .reported=True -> FAIL
    r_fp = evaluate_usage_provenance_contract(
        {"gen_ai.usage.input_tokens.reported": True},
        provider_usage_present=False,
    )
    assert r_fp["verdict"] == "FAIL", r_fp

    # 7. Unknown provider usage presence + unflagged gen_ai.usage.* -> UNPROVABLE
    r_unk = evaluate_usage_provenance_contract(
        {"gen_ai.usage.input_tokens": 2006, "gen_ai.usage.output_tokens": 300},
        provider_usage_present=None,
    )
    assert r_unk["verdict"] == "UNPROVABLE", r_unk

    # 8. Unrelated .reported=False (e.g. reasoning.output_tokens.reported=False alongside
    #    populated input/output_tokens) is NOT a contradiction:
    #    - provider_usage_present=None -> UNPROVABLE (not FAIL/contradictory_markers)
    #    - provider_usage_present=True -> PASS
    unrelated_false_marker_span = {
        "gen_ai.usage.input_tokens": 2006,
        "gen_ai.usage.output_tokens": 300,
        "gen_ai.usage.reasoning.output_tokens.reported": False,
    }
    r_unrelated_unk = evaluate_usage_provenance_contract(
        unrelated_false_marker_span,
        provider_usage_present=None,
    )
    assert r_unrelated_unk["verdict"] == "UNPROVABLE", r_unrelated_unk
    assert r_unrelated_unk["compliance_mode"] == "unprovable_without_ground_truth", r_unrelated_unk

    r_unrelated_present = evaluate_usage_provenance_contract(
        unrelated_false_marker_span,
        provider_usage_present=True,
        expected_provider_usage={
            "gen_ai.usage.input_tokens": 2006,
            "gen_ai.usage.output_tokens": 300,
        },
    )
    assert r_unrelated_present["verdict"] == "PASS", r_unrelated_present

    # 9. Same-key .reported=False alongside populated gen_ai.usage.* when
    #    provider_usage_present=None IS a contradiction -> FAIL
    r_same_key_contradiction = evaluate_usage_provenance_contract(
        {
            "gen_ai.usage.input_tokens": 2006,
            "gen_ai.usage.input_tokens.reported": False,
        },
        provider_usage_present=None,
    )
    assert r_same_key_contradiction["verdict"] == "FAIL", r_same_key_contradiction
    assert r_same_key_contradiction["compliance_mode"] == "contradictory_markers", r_same_key_contradiction

    print("All evaluate_usage_provenance_contract() self-tests passed.")


def _maybe_delegate_to_interpreter(target_python: str | None) -> None:
    """Re-exec this script under a user-specified Python interpreter if needed."""
    if not target_python or os.environ.get("_OPENLIT_FIXTURE_DELEGATED") == "1":
        return
    # Compare abspath (not realpath) so venv symlinks to a base python still delegate.
    if os.path.abspath(target_python) == os.path.abspath(sys.executable):
        return
    if not os.path.exists(target_python):
        raise SystemExit(f"Specified Python interpreter does not exist: {target_python}")
    env = dict(os.environ)
    env["_OPENLIT_FIXTURE_DELEGATED"] = "1"
    proc = subprocess.run(
        [target_python, str(Path(__file__).resolve()), *sys.argv[1:]],
        env=env,
        check=False,
    )
    raise SystemExit(proc.returncode)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the synthetic OpenLIT OpenAI usage provenance fixture against "
            "any installed OpenLIT version."
        )
    )
    parser.add_argument(
        "--python",
        default=os.environ.get("OPENLIT_PYTHON"),
        help=(
            "Path to the Python interpreter with openlit installed "
            "(defaults to $OPENLIT_PYTHON or the active interpreter)."
        ),
    )
    parser.add_argument(
        "--output",
        default=os.environ.get("OPENLIT_FIXTURE_OUTPUT"),
        help=(
            "Path to write JSON results, or '-' for stdout only "
            "(defaults to fixtures/openlit-usage-provenance/results.json)."
        ),
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run built-in unit checks for evaluate_usage_provenance_contract() and exit.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    if args.self_test:
        _run_self_tests()
        return

    _maybe_delegate_to_interpreter(args.python)

    results = run_fixture()
    payload = json.dumps(results, indent=2, sort_keys=False) + "\n"

    if args.output == "-":
        sys.stdout.write(payload)
    else:
        out_path = Path(args.output) if args.output else (FIXTURE_DIR / "results.json")
        out_path.write_text(payload, encoding="utf-8")
        for case in results["cases"]:
            print(f"{case['id']}: {case['verdict']} -> {case['observed_usage_attributes']}")


if __name__ == "__main__":
    main()
