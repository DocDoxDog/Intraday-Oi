from __future__ import annotations

from typing import Any


def _client():
    try:
        from .supabase_client import get_client
    except ImportError:
        from supabase_client import get_client
    return get_client()


def persist_llm_run(result: dict[str, Any], envelope: dict[str, Any]) -> None:
    raw_claims = result.get("claims")
    claims: dict[str, Any] = (
        raw_claims if isinstance(raw_claims, dict) else {}
    )
    raw_verification = result.get("verification")
    verification: dict[str, Any] = (
        raw_verification if isinstance(raw_verification, dict) else {}
    )
    latency = result.get("latency_ms")
    payload = {
        "run_id": str(result["run_id"]),
        "request_id": str(envelope["request_id"]),
        "task": str(envelope["task"]),
        "model": str(
            result.get("actual_model")
            or result.get("model")
            or "deterministic_analyst"
        ),
        "prompt_version": str(envelope["prompt_version"]),
        "output_schema_version": str(envelope["output_schema_version"]),
        "schema_version": str(
            result.get("schema_version")
            or envelope["output_schema_version"]
        ),
        "narrative_source": str(result.get("narrative_source") or "llm"),
        "fallback_reason": result.get("fallback_reason"),
        "as_of": envelope["as_of"],
        "input_refs": envelope.get("input_refs") or [],
        "evidence_refs": claims.get("evidence_refs") or [],
        "data_status": str(envelope.get("data_status") or "UNKNOWN"),
        "validation_status": str(
            verification.get("verdict")
            or result.get("status")
            or "UNKNOWN"
        ),
        "response": claims,
        "verifier_result": verification,
        "latency_ms": (
            int(latency)
            if isinstance(latency, (int, float)) and latency >= 0
            else None
        ),
        "error_code": result.get("error_code"),
    }
    _client().table("llm_analysis_runs").insert(payload).execute()


def persist_llm_verification(
    run_id: str, verification: dict[str, Any]
) -> None:
    _client().table("llm_analysis_runs").update(
        {
            "verifier_result": verification,
            "validation_status": str(verification.get("verdict") or "UNKNOWN"),
        }
    ).eq("run_id", run_id).execute()
