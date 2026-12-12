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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests
from jsonschema import Draft202012Validator, SchemaError, ValidationError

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
    from .point_in_time import validate_snapshot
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
    from point_in_time import validate_snapshot


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "llm_benchmark.json"
BENCHMARK_VERSION = "llm-shadow-benchmark-v1"
TASK = "market.narrative"


class BenchmarkInputError(ValueError):
    pass


def _required_schema() -> dict[str, Any]:
    schema = _schema_for_task(TASK)
    if not isinstance(schema, dict):
        raise BenchmarkInputError("MARKET_NARRATIVE_SCHEMA_MISSING")
    return schema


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
            raise BenchmarkInputError(f"CASE_JSON_INVALID:line={line_number}") from exc
        if not isinstance(case, dict):
            raise BenchmarkInputError(f"CASE_NOT_OBJECT:line={line_number}")
        case_id = str(case.get("case_id") or "").strip()
        if not case_id or case_id in seen:
            raise BenchmarkInputError(
                f"CASE_ID_MISSING_OR_DUPLICATE:line={line_number}"
            )
        seen.add(case_id)
        cases.append(case)
    if not cases:
        raise BenchmarkInputError("BENCHMARK_CASES_EMPTY")
    validate_cases(cases)
    return cases


def validate_cases(cases: list[dict[str, Any]]) -> None:
    schema = _required_schema()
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
        if (
            not isinstance(case.get("static_prefix"), str)
            or not case["static_prefix"].strip()
        ):
            raise BenchmarkInputError(f"CASE_STATIC_PROMPT_MISSING:{case_id}")
        if not isinstance(case.get("dynamic_suffix"), dict):
            raise BenchmarkInputError(f"CASE_DYNAMIC_CONTEXT_INVALID:{case_id}")
        try:
            validate_request(envelope)
            Draft202012Validator.check_schema(schema)
        except (
            LLMGatewayError,
            SchemaError,
            ValidationError,
            json.JSONDecodeError,
            ValueError,
            TypeError,
            KeyError,
        ) as exc:
            raise BenchmarkInputError(
                f"CASE_ENVELOPE_REJECTED:{case_id}:{type(exc).__name__}"
            ) from exc

        for evidence_ref, evidence_item in envelope["evidence"].items():
            if not isinstance(evidence_item, dict):
                raise BenchmarkInputError(
                    f"CASE_PIT_REJECTED:{case_id}:{evidence_ref}:EVIDENCE_NOT_OBJECT"
                )
            pit_issues = validate_snapshot(evidence_item, envelope["as_of"])
            if pit_issues:
                raise BenchmarkInputError(
                    f"CASE_PIT_REJECTED:{case_id}:{evidence_ref}:{pit_issues[0]}"
                )


def _schema_instruction(schema: dict[str, Any]) -> str:
    return (
        "\n\nBENCHMARK OUTPUT CONTRACT:\n"
        "Return exactly one JSON object. Do not use Markdown fences or add prose "
        "outside the JSON. Match this JSON Schema exactly:\n" + _canonical_json(schema)
    )


def build_case_request(case: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
    envelope = case["envelope"]
    schema = _required_schema()
    system_instruction = build_system_instruction(
        case["static_prefix"], task=TASK
    ) + _schema_instruction(schema)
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
        raise TypeError("PROVIDER_RESPONSE_INVALID")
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
            "max_completion_tokens": int(model_config.get("max_output_tokens", 4800)),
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
    if raw.startswith(chr(96) * 3):
        raw = raw.split("\n", 1)[1] if "\n" in raw else ""
        if raw.rstrip().endswith(chr(96) * 3):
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


def _summarize_model(
    model_key: str, model_config: dict[str, Any], records: list[dict[str, Any]]
) -> dict[str, Any]:
    total = len(records)
    latencies = [
        float(item["latency_ms"])
        for item in records
        if isinstance(item.get("latency_ms"), (int, float))
    ]
    costs = [
        float(item["estimated_cost_usd"])
        for item in records
        if isinstance(item.get("estimated_cost_usd"), (int, float))
    ]

    def rate(key: str) -> float:
        return (
            round(sum(bool(item.get(key)) for item in records) / total, 4)
            if total
            else 0.0
        )

    return {
        "model_key": model_key,
        "provider": model_config["provider"],
        "model": model_config["model"],
        "model_status": model_config.get("status", "unspecified"),
        "runs": total,
        "transport_success_rate": rate("transport_ok"),
        "json_valid_rate": rate("json_valid"),
        "schema_pass_rate": rate("schema_valid"),
        "verifier_pass_rate": rate("verifier_pass"),
        "median_latency_ms": (
            round(statistics.median(latencies), 2) if latencies else None
        ),
        "p95_latency_ms": (
            round(
                sorted(latencies)[max(0, (95 * len(latencies) + 99) // 100 - 1)],
                2,
            )
            if latencies
            else None
        ),
        "mean_latency_ms": (
            round(statistics.mean(latencies), 2) if latencies else None
        ),
        "total_input_tokens": sum(
            int(item.get("input_tokens") or 0) for item in records
        ),
        "total_output_tokens": sum(
            int(item.get("output_tokens") or 0) for item in records
        ),
        "estimated_total_cost_usd": (
            round(sum(costs), 8) if len(costs) == len(records) and records else None
        ),
        "estimated_mean_cost_usd": (
            round(statistics.mean(costs), 8)
            if len(costs) == len(records) and records
            else None
        ),
        **_consistency(records),
    }


def run_benchmark(
    cases: list[dict[str, Any]],
    *,
    config: dict[str, Any],
    model_keys: list[str],
    api_keys: dict[str, str],
    replicates: int = 1,
    timeout_seconds: int = 60,
    include_output: bool = False,
) -> dict[str, Any]:
    if replicates < 1 or replicates > 10:
        raise BenchmarkInputError("REPLICATES_OUT_OF_RANGE")
    validate_cases(cases)
    models = config["models"]
    unknown = [key for key in model_keys if key not in models]
    if unknown:
        raise BenchmarkInputError("UNKNOWN_MODEL_KEYS:" + ",".join(unknown))
    for key in model_keys:
        provider = str(models[key].get("provider") or "").lower()
        if provider not in {"gemini", "groq"}:
            raise BenchmarkInputError(f"MODEL_PROVIDER_INVALID:{key}")
        if not models[key].get("model"):
            raise BenchmarkInputError(f"MODEL_ID_MISSING:{key}")
        if not api_keys.get(provider):
            raise BenchmarkInputError(f"API_KEY_MISSING:{provider}")

    schema = _required_schema()
    records_by_model: dict[str, list[dict[str, Any]]] = {}
    for model_key in model_keys:
        model_config = models[model_key]
        records: list[dict[str, Any]] = []
        for case in cases:
            system_instruction, user_payload, fingerprint = build_case_request(case)
            level_ids = [
                str(item.get("id"))
                for item in (
                    case["envelope"]
                    .get("input_payload", {})
                    .get("deterministic_levels")
                    or []
                )
                if isinstance(item, dict) and item.get("id") is not None
            ]
            for replicate in range(1, replicates + 1):
                record: dict[str, Any] = {
                    "run_id": str(uuid.uuid4()),
                    "case_id": case["case_id"],
                    "replicate": replicate,
                    "model_key": model_key,
                    "provider": model_config["provider"],
                    "model": model_config["model"],
                    "request_fingerprint": fingerprint,
                    "input_refs_hash": _sha256(case["envelope"]["input_refs"]),
                    "deterministic_level_ids_hash": _sha256(level_ids),
                    "transport_ok": False,
                    "json_valid": False,
                    "schema_valid": False,
                    "verifier_pass": False,
                }
                try:
                    response = call_provider(
                        model_config,
                        system_instruction=system_instruction,
                        user_payload=user_payload,
                        api_keys=api_keys,
                        timeout_seconds=timeout_seconds,
                    )
                    record.update(
                        {
                            "transport_ok": True,
                            "latency_ms": response.get("latency_ms"),
                            "actual_model": response.get("actual_model"),
                            "response_id": response.get("response_id"),
                            "input_tokens": response.get("input_tokens"),
                            "output_tokens": response.get("output_tokens"),
                            "cached_tokens": response.get("cached_tokens"),
                        }
                    )
                    record["estimated_cost_usd"] = _estimated_cost(
                        model_config,
                        response.get("input_tokens"),
                        response.get("output_tokens"),
                    )
                    try:
                        output = _parse_output(str(response["text"]))
                        record["json_valid"] = True
                    except (TypeError, ValueError, json.JSONDecodeError):
                        record["error_code"] = "OUTPUT_NOT_JSON"
                        output = None
                    if output is not None:
                        try:
                            Draft202012Validator(schema).validate(output)
                            record["schema_valid"] = True
                        except ValidationError:
                            record["error_code"] = "SCHEMA_VALIDATION_FAILED"
                        if record["schema_valid"]:
                            try:
                                verification = verify_output(
                                    envelope=case["envelope"],
                                    output=output,
                                    schema=schema,
                                )
                                record["verifier_pass"] = (
                                    verification.get("verdict") == "PASS"
                                )
                                record["verifier_version"] = verification.get(
                                    "verifier_version"
                                )
                            except LLMVerificationError as exc:
                                record["error_code"] = str(exc).split(":", 1)[0]
                        if record["schema_valid"]:
                            record["decision_fields"] = _trade_decisions(output)
                            record["output_hash"] = _sha256(output)
                            record["evidence_refs_hash"] = _sha256(
                                output.get("evidence_refs", [])
                                if isinstance(output, dict)
                                else []
                            )
                            if include_output:
                                record["output"] = output
                except requests.Timeout:
                    record["error_code"] = "PROVIDER_TIMEOUT"
                except requests.RequestException:
                    record["error_code"] = "PROVIDER_REQUEST_FAILED"
                except (RuntimeError, ValueError, TypeError) as exc:
                    safe_code = str(exc).split(":", 1)[0]
                    record["error_code"] = safe_code[:80] or type(exc).__name__
                records.append(record)
        records_by_model[model_key] = records

    summaries = [
        _summarize_model(key, config["models"][key], records)
        for key, records in records_by_model.items()
    ]
    return {
        "benchmark_version": BENCHMARK_VERSION,
        "task": TASK,
        "created_at": datetime.now(UTC).isoformat(),
        "case_count": len(cases),
        "replicates": replicates,
        "model_count": len(model_keys),
        "production_routes_modified": False,
        "execution_authority_exposed": False,
        "summaries": summaries,
        "runs": [item for records in records_by_model.values() for item in records],
        "limitations": [
            "LLM outputs are evaluated on a frozen evidence snapshot; this is not a trading-edge or profitability test.",
            "The deterministic verifier checks schema, input evidence references, numeric support and forbidden execution claims; it does not prove every qualitative claim is true.",
            "Decision agreement measures only bias and trade-plan status/direction across repeated calls; it is not probability calibration.",
            "No automatic repair, fallback, tool calling, model routing change or execution action is performed.",
            "Cost is estimated from the versioned rate card and provider-reported token usage; provider billing may differ.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the Intraday-Oi shadow LLM benchmark."
    )
    parser.add_argument("--cases", required=True, help="JSONL frozen evidence cases.")
    parser.add_argument(
        "--output", required=True, help="Path for the benchmark JSON report."
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument(
        "--models",
        default="",
        help="Comma-separated model keys; default is all configured models.",
    )
    parser.add_argument("--replicates", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument(
        "--confirm-external",
        action="store_true",
        help="Required acknowledgement that case prompts/evidence are sent to model providers.",
    )
    parser.add_argument(
        "--include-output",
        action="store_true",
        help="Include full model answers in the report; off by default.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate cases and model selection without API calls.",
    )
    args = parser.parse_args(argv)

    if not args.dry_run and not args.confirm_external:
        parser.error("Provider calls require --confirm-external.")
    config = load_config(args.config)
    cases = load_cases(args.cases)
    model_keys = (
        [item.strip() for item in args.models.split(",") if item.strip()]
        if args.models.strip()
        else list(config["models"])
    )
    if args.dry_run:
        missing = [key for key in model_keys if key not in config["models"]]
        if missing:
            raise BenchmarkInputError("UNKNOWN_MODEL_KEYS:" + ",".join(missing))
        print(
            json.dumps(
                {
                    "status": "READY",
                    "case_count": len(cases),
                    "model_keys": model_keys,
                    "external_calls": 0,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    api_keys = {
        "gemini": os.environ.get("GEMINI_API_KEY", ""),
        "groq": os.environ.get("GROQ_API_KEY", ""),
    }
    report = run_benchmark(
        cases,
        config=config,
        model_keys=model_keys,
        api_keys=api_keys,
        replicates=args.replicates,
        timeout_seconds=args.timeout,
        include_output=args.include_output,
    )
    destination = Path(args.output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "status": "COMPLETED",
                "report": str(destination),
                "case_count": report["case_count"],
                "summaries": report["summaries"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
