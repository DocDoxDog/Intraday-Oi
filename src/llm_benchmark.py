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


def _provider_error(response: requests.Response) -> RuntimeError:
    status = response.status_code
    # Provider response bodies are deliberately excluded from logs and artifacts.
    return RuntimeError(f"PROVIDER_HTTP_{status}")


def _post_json(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_seconds: int,
) -> dict[str, Any]:
    response = requests.post(
        url, headers=headers, json=payload, timeout=timeout_seconds
    )
    if not response.ok:
        raise _provider_error(response)
    data = response.json()
    if not isinstance(data, dict):
        raise RuntimeError("PROVIDER_RESPONSE_INVALID")
    return data


def call_provider(
    model_config: dict[str, Any],
    *,
    system_instruction: str,
    user_payload: dict[str, Any],
    api_keys: dict[str, str],
    timeout_seconds: int = 60,
) -> dict[str, Any]:
    provider = str(model_config["provider"]).lower()
    model = str(model_config["model"])
    api_key = api_keys.get(provider)
    if not api_key:
        raise RuntimeError(f"API_KEY_MISSING:{provider}")

    started = time.perf_counter()
    if provider == "gemini":
        body = {
            "systemInstruction": {"parts": [{"text": system_instruction}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": _canonical_json(user_payload)}],
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "maxOutputTokens": int(model_config.get("max_output_tokens", 4800)),
            },
        }
        # Gemini 3.x controls reasoning internally; match the production router.
        if not model.startswith("gemini-3."):
            body["generationConfig"]["temperature"] = float(
                model_config.get("temperature", 0.0)
            )
        data = _post_json(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={
                "x-goog-api-key": api_key,
                "Content-Type": "application/json",
            },
            payload=body,
            timeout_seconds=timeout_seconds,
        )
        candidates = data.get("candidates") or []
        parts = (
            ((candidates[0].get("content") or {}).get("parts") or [])
            if candidates
            else []
        )
        text_parts = [
            str(part.get("text") or "")
            for part in parts
            if isinstance(part, dict) and part.get("text") and not part.get("thought")
        ]
        output_text = "".join(text_parts).strip()
        usage = data.get("usageMetadata") or {}
        metadata = {
            "actual_model": data.get("modelVersion") or model,
            "response_id": data.get("responseId"),
            "input_tokens": usage.get("promptTokenCount"),
            "output_tokens": usage.get("candidatesTokenCount"),
            "cached_tokens": usage.get("cachedContentTokenCount"),
        }
    elif provider == "groq":
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": _canonical_json(user_payload)},
            ],
            "temperature": float(model_config.get("temperature", 0.0)),
            "max_completion_tokens": int(
                model_config.get("max_output_tokens", 4800)
            ),
            "response_format": {"type": "json_object"},
        }
        reasoning_effort = model_config.get("reasoning_effort")
        if reasoning_effort:
            body["reasoning_effort"] = str(reasoning_effort)
        data = _post_json(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            payload=body,
            timeout_seconds=timeout_seconds,
        )
        choices = data.get("choices") or []
        output_text = ""
        if choices:
            output_text = str(
                ((choices[0].get("message") or {}).get("content")) or ""
            ).strip()
        usage = data.get("usage") or {}
        metadata = {
            "actual_model": data.get("model") or model,
            "response_id": data.get("id"),
            "input_tokens": usage.get("prompt_tokens"),
            "output_tokens": usage.get("completion_tokens"),
            "cached_tokens": None,
        }
    else:
        raise RuntimeError(f"PROVIDER_UNSUPPORTED:{provider}")

    latency_ms = round((time.perf_counter() - started) * 1000, 2)
    if not output_text:
        raise RuntimeError("PROVIDER_EMPTY_OUTPUT")
    return {
        "text": output_text,
        "latency_ms": latency_ms,
        **metadata,
    }


def _parse_output(text: str) -> Any:
    raw = text.strip()
    if raw.startswith("\`\`\`"):
        raw = raw.split("\n", 1)[1] if "\n" in raw else ""
        if raw.rstrip().endswith("\`\`\`"):
            raw = raw.rstrip()[:-3].rstrip()
    return json.loads(raw)


def _estimated_cost(
    model_config: dict[str, Any], input_tokens: Any, output_tokens: Any
) -> float | None:
    input_rate = model_config.get("input_usd_per_million")
    output_rate = model_config.get("output_usd_per_million")
    if input_rate is None or output_rate is None:
        return None
    if not isinstance(input_tokens, int) or not isinstance(output_tokens, int):
        return None
    return round(
        (input_tokens * float(input_rate) + output_tokens * float(output_rate))
        / 1_000_000,
        8,
    )


def _trade_decisions(output: Any) -> dict[str, str]:
    if not isinstance(output, dict):
        return {}
    trade_plan = output.get("trade_plan")
    trade_plan = trade_plan if isinstance(trade_plan, dict) else {}
    fields = {
        "bias": output.get("bias"),
        "trade_status": trade_plan.get("status"),
        "trade_direction": trade_plan.get("direction"),
    }
    return {key: str(value) for key, value in fields.items() if value is not None}


def _consistency(records: list[dict[str, Any]]) -> dict[str, float | int | None]:
    buckets: dict[tuple[str, str], list[str]] = defaultdict(list)
    for record in records:
        for field, value in (record.get("decision_fields") or {}).items():
            if value is not None:
                buckets[(str(record["case_id"]), str(field))].append(str(value))
    scores = []
    for values in buckets.values():
        if len(values) < 2:
            continue
        counts = Counter(values)
        scores.append(max(counts.values()) / len(values))
    return {
        "decision_field_groups": len(scores),
        "majority_agreement_rate": (
            round(sum(scores) / len(scores), 4) if scores else None
        ),
    }
