"""Shadow-only LLM benchmark for Intraday-Oi market analysis.

This module compares providers against identical, point-in-time evidence cases.
It never changes production routing, trade plans, risk gates, or execution state.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from jsonschema import Draft202012Validator

try:
    from .llm_gateway import (
        LLMGatewayError,
        _schema_for_task,
        _schema_version_for_task,
        build_system_instruction,
        build_user_payload,
        validate_request,
    )
    from .llm_verifier import LLMVerificationError, verify_output
except ImportError:
    from llm_gateway import (
        LLMGatewayError,
        _schema_for_task,
        _schema_version_for_task,
        build_system_instruction,
        build_user_payload,
        validate_request,
    )
    from llm_verifier import LLMVerificationError, verify_output


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "llm_benchmark.json"
BENCHMARK_VERSION = "llm-shadow-benchmark-v1"
TASK = "market.narrative"


class BenchmarkInputError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def load_config(path: str | Path = DEFAULT_CONFIG) -> dict[str, Any]:
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if config.get("version") != 1 or not isinstance(config.get("models"), dict):
        raise BenchmarkInputError("BENCHMARK_CONFIG_INVALID")
    return config


def load_cases(path: str | Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_number, raw in enumerate(
        Path(path).read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not raw.strip():
            continue
        try:
            case = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise BenchmarkInputError(
                f"CASE_JSON_INVALID:line={line_number}"
            ) from exc
        if not isinstance(case, dict):
            raise BenchmarkInputError(f"CASE_NOT_OBJECT:line={line_number}")
        case_id = str(case.get("case_id") or "").strip()
        if not case_id or case_id in seen:
            raise BenchmarkInputError(f"CASE_ID_MISSING_OR_DUPLICATE:line={line_number}")
        seen.add(case_id)
        cases.append(case)
    if not cases:
        raise BenchmarkInputError("BENCHMARK_CASES_EMPTY")
    validate_cases(cases)
    return cases


def validate_cases(cases: list[dict[str, Any]]) -> None:
    schema = _schema_for_task(TASK)
    expected_version = _schema_version_for_task(TASK)
    for index, case in enumerate(cases):
        case_id = str(case.get("case_id") or index)
        envelope = case.get("envelope")
        if not isinstance(envelope, dict):
            raise BenchmarkInputError(f"CASE_ENVELOPE_INVALID:{case_id}")
        if envelope.get("task") != TASK:
            raise BenchmarkInputError(f"CASE_TASK_MISMATCH:{case_id}")
        if str(envelope.get("output_schema_version")) != str(expected_version):
            raise BenchmarkInputError(f"CASE_SCHEMA_VERSION_MISMATCH:{case_id}")
        if not isinstance(case.get("static_prefix"), str) or not case["static_prefix"].strip():
            raise BenchmarkInputError(f"CASE_STATIC_PROMPT_MISSING:{case_id}")
        if not isinstance(case.get("dynamic_suffix"), dict):
            raise BenchmarkInputError(f"CASE_DYNAMIC_CONTEXT_INVALID:{case_id}")
        try:
            validate_request(envelope)
            Draft202012Validator.check_schema(schema)
        except Exception as exc:
            raise BenchmarkInputError(
                f"CASE_ENVELOPE_REJECTED:{case_id}:{type(exc).__name__}"
            ) from exc


def _schema_instruction(schema: dict[str, Any]) -> str:
    return (
        "\n\nBENCHMARK OUTPUT CONTRACT:\n"
        "Return exactly one JSON object. Do not use Markdown fences or add prose "
        "outside the JSON. Match this JSON Schema exactly:\n"
        + _canonical_json(schema)
    )


def build_case_request(case: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
    envelope = case["envelope"]
    schema = _schema_for_task(TASK)
    system_instruction = (
        build_system_instruction(case["static_prefix"], task=TASK)
        + _schema_instruction(schema)
    )
    user_payload = build_user_payload(envelope, case["dynamic_suffix"])
    request_fingerprint = _sha256(
        {
            "task": TASK,
            "system_instruction": system_instruction,
            "user_payload": user_payload,
        }
    )
    return system_instruction, user_payload, request_fingerprint
