"""Self-contained supaBOT execution core for Intraday-Oi."""
from __future__ import annotations

from typing import Any

try:
    from .llm_gateway import LLMGateway, LLMGatewayError, _schema_for_task
    from .llm_verifier import LLMVerificationError, verify_output
    from .llm_telemetry import persist_llm_run, persist_llm_verification
except ImportError:
    from llm_gateway import LLMGateway, LLMGatewayError, _schema_for_task
    from llm_verifier import LLMVerificationError, verify_output
    from llm_telemetry import persist_llm_run, persist_llm_verification


class LocalSupaBOTError(RuntimeError):
    pass


def generate_market_narrative(
    envelope: dict[str, Any],
    *,
    static_prefix: str,
    dynamic: dict[str, Any],
) -> dict[str, Any]:
    """Run one bounded LLM sequence and verify before returning any claims.

    There is intentionally no LLM repair pass. Provider errors and verifier
    rejections go immediately to deterministic_analyst.py in the adapter.
    """
    gateway = LLMGateway()
    try:
        result = gateway.generate(
            envelope,
            static_prefix=static_prefix,
            dynamic_suffix=dynamic,
        )
    except LLMGatewayError as exc:
        raise LocalSupaBOTError(f"LLM_PROVIDER_OR_SCHEMA_ERROR:{exc}") from exc

    claims = result.get("claims")
    if not isinstance(claims, (dict, list)):
        raise LocalSupaBOTError("GATEWAY_CLAIMS_INVALID")

    schema = _schema_for_task(str(envelope.get("task") or "market.narrative"))
    decision_lock = (envelope.get("input_payload") or {}).get(
        "decision_authority_lock"
    )
    try:
        verification = verify_output(
            envelope=envelope,
            output=claims,
            schema=schema,
            decision_object=decision_lock,
        )
    except LLMVerificationError as exc:
        raise LocalSupaBOTError(f"LLM_VERIFICATION_REJECTED:{exc}") from exc

    result["verification"] = verification
    result["narrative_source"] = "llm"
    result["schema_version"] = envelope.get("output_schema_version")
    _persist_non_blocking(result, envelope, verification)
    return result


def _persist_non_blocking(
    result: dict[str, Any],
    envelope: dict[str, Any],
    verification: dict[str, Any] | None,
) -> None:
    """Telemetry must never make market analysis unavailable."""
    try:
        persist_llm_run(result, envelope)
        if verification is not None:
            persist_llm_verification(result["run_id"], verification)
        result["telemetry_status"] = "PERSISTED"
    except Exception as exc:
        result["telemetry_status"] = "UNAVAILABLE"
        result["telemetry_error"] = str(exc)[:300]
