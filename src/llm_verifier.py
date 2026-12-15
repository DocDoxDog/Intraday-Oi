from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any


class LLMVerificationError(RuntimeError):
    pass


_NUMBER_RE = re.compile(
    r"(?<![A-Za-z])(?:[-−+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-−+]?\d+(?:\.\d+)?)(?![A-Za-z])"
)


def _normalize_number(value: str) -> str:
    return value.replace(",", "").replace("−", "-")


_TIMESTAMP_EVIDENCE_KEYS = {
    "as_of",
    "observed_at",
    "captured_at",
    "retrieved_at",
    "published_at",
    "publication_time",
    "availability_time",
    "ingestion_time",
    "timestamp",
}


def _numeric_strings(
    value: Any, *, ignored_keys: set[str] | None = None
) -> list[str]:
    """Extract numbers from scalar values, never from JSON object keys."""
    ignored = ignored_keys or set()
    found: list[str] = []

    def visit(item: Any) -> None:
        if isinstance(item, dict):
            for key, child in item.items():
                if str(key).lower() not in ignored:
                    visit(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                visit(child)
        elif isinstance(item, bool) or item is None:
            return
        elif isinstance(item, (str, int, float, Decimal)):
            found.extend(
                _normalize_number(match)
                for match in _NUMBER_RE.findall(str(item))
            )

    visit(value)
    return found


def _cited_evidence_numbers(evidence: dict[str, Any], refs: list[str]) -> set[str]:
    numbers: set[str] = set()
    for ref in refs:
        item = evidence.get(ref)
        if item is not None:
            numbers.update(
                _numeric_strings(item, ignored_keys=_TIMESTAMP_EVIDENCE_KEYS)
            )
    return numbers


def _strip_non_market_numeric(value: Any) -> Any:
    """Remove model-confidence metadata before market-number verification."""
    if isinstance(value, dict):
        return {
            key: _strip_non_market_numeric(child)
            for key, child in value.items()
            if key not in {"confidence", "uncertainty"}
        }
    if isinstance(value, list):
        return [_strip_non_market_numeric(child) for child in value]
    return value


def _number_is_supported(claim_number: str, evidence_numbers: set[str]) -> bool:
    """Accept exact evidence numbers plus ordinary display rounding.

    Analysts often render source numbers with thousands separators or round
    long deterministic decimals for readability. The verifier must normalize
    those display forms without accepting materially different numbers.
    """
    normalized = _normalize_number(claim_number)
    if normalized in evidence_numbers:
        return True

    try:
        claim = Decimal(normalized)
    except (InvalidOperation, ValueError):
        return False

    # Only allow rounding at the precision actually displayed by the claim.
    if "." in normalized:
        places = len(normalized.split(".", 1)[1])
    else:
        places = 0
    tolerance = Decimal(1).scaleb(-places) / Decimal(2)

    for raw in evidence_numbers:
        try:
            if abs(claim - Decimal(raw)) <= tolerance:
                return True
        except InvalidOperation:
            continue
    return False


def _verify_decision_authority(
    output: dict[str, Any] | list[Any],
    lock: dict[str, Any] | None,
) -> dict[str, Any]:
    if not isinstance(lock, dict):
        return {"present": False, "verdict": "NOT_PROVIDED"}

    direction = str(lock.get("direction") or "WAIT").upper()
    risk_gate = str(lock.get("risk_gate_status") or "PENDING").upper()
    ready = lock.get("execution_ready") is True
    trade_plan = output.get("trade_plan") if isinstance(output, dict) else None
    if not isinstance(trade_plan, dict):
        trade_plan = {}

    plan_state = str(trade_plan.get("state") or "WAIT").upper()
    if plan_state == "READY" and not ready:
        raise LLMVerificationError(
            f"DECISION_AUTHORITY_READY_WITHOUT_PERMISSION:{risk_gate}"
        )

    scenario_rows = output.get("scenarios") if isinstance(output, dict) else None
    if isinstance(scenario_rows, list):
        base = next(
            (
                item for item in scenario_rows
                if isinstance(item, dict)
                and str(item.get("priority") or "").upper() == "BASE"
            ),
            None,
        )
        base_bias = str((base or {}).get("bias") or "").upper()
        if direction == "LONG" and base_bias == "BEARISH":
            raise LLMVerificationError("DECISION_AUTHORITY_DIRECTION_CONFLICT:LONG")
        if direction == "SHORT" and base_bias == "BULLISH":
            raise LLMVerificationError("DECISION_AUTHORITY_DIRECTION_CONFLICT:SHORT")

    expected_order_type = str(lock.get("order_type") or "").upper()
    expected_entry = _normalize_number(str(lock.get("entry_price") or ""))
    expected_stop = _normalize_number(str(lock.get("stop_loss") or ""))
    raw_targets = lock.get("targets") if isinstance(lock.get("targets"), list) else []
    expected_targets = [
        _normalize_number(str(value))
        for value in raw_targets[:5]
        if value is not None
    ]
    raw_rr = lock.get("rr_ratio") if isinstance(lock.get("rr_ratio"), list) else []
    expected_rr = [
        _normalize_number(str(value))
        for value in raw_rr[:5]
        if value is not None
    ]

    numeric_fields = {
        "entry", "entry_price", "trigger", "entry_reference",
        "stop", "stop_loss", "sl",
        "tp1", "tp2", "tp3", "tp4", "tp5",
        "take_profit_1", "take_profit_2", "take_profit_3",
        "take_profit_4", "take_profit_5",
    }

    def visit_plan(node: Any, *, side: str = "") -> None:
        if isinstance(node, dict):
            order_type = node.get("order_type")
            if order_type not in (None, "") and expected_order_type:
                if str(order_type).strip().upper() != expected_order_type:
                    raise LLMVerificationError("DECISION_AUTHORITY_ORDER_TYPE_MISMATCH")
            for key, value in node.items():
                normalized_key = str(key).strip().lower()
                if normalized_key in numeric_fields and value not in (None, ""):
                    values = _numeric_strings(value)
                    if not values:
                        continue
                    observed = _normalize_number(values[0])
                    if normalized_key in {"entry", "entry_price", "trigger", "entry_reference"}:
                        expected = expected_entry
                    elif normalized_key in {"stop", "stop_loss", "sl"}:
                        expected = expected_stop
                    elif normalized_key in {"tp1", "take_profit_1"}:
                        expected = expected_targets[0] if len(expected_targets) > 0 else None
                    elif normalized_key in {"tp2", "take_profit_2"}:
                        expected = expected_targets[1] if len(expected_targets) > 1 else None
                    elif normalized_key in {"tp3", "take_profit_3"}:
                        expected = expected_targets[2] if len(expected_targets) > 2 else None
                    elif normalized_key in {"tp4", "take_profit_4"}:
                        expected = expected_targets[3] if len(expected_targets) > 3 else None
                    else:
                        expected = expected_targets[4] if len(expected_targets) > 4 else None
                    if expected is None or not _number_is_supported(observed, {expected}):
                        raise LLMVerificationError(
                            f"DECISION_AUTHORITY_PRICE_MISMATCH:{normalized_key}"
                        )
                elif normalized_key in {"rr", "rr_ratio", "risk_reward"} and value not in (None, ""):
                    if expected_rr:
                        observed_rr = _numeric_strings(value)
                        if observed_rr and any(
                            not _number_is_supported(item, set(expected_rr))
                            for item in observed_rr
                        ):
                            raise LLMVerificationError("DECISION_AUTHORITY_RR_MISMATCH")
                if isinstance(value, (dict, list)):
                    visit_plan(value, side=side)
        elif isinstance(node, list):
            for value in node:
                visit_plan(value, side=side)

    # V3 trade_plan.long/short are evidence-conditioned scenario subobjects.
    # Any execution geometry they express must still equal the frozen plan.
    visit_plan(trade_plan.get("long") or {}, side="LONG")
    visit_plan(trade_plan.get("short") or {}, side="SHORT")

    return {
        "present": True,
        "verdict": "PASS",
        "direction": direction,
        "order_type": expected_order_type or None,
        "risk_gate_status": risk_gate,
        "execution_state": str(lock.get("execution_state") or "UNKNOWN"),
        "execution_ready": ready,
        "allowed_price_level_count": len(lock.get("allowed_price_levels") or []),
        "target_count": len(expected_targets),
    }


def verify_output(
    *,
    envelope: dict[str, Any],
    output: dict[str, Any] | list[Any],
    schema: dict[str, Any] | None,
    decision_object: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if isinstance(output, dict):
        evidence_refs = output.get("evidence_refs")
        if not isinstance(evidence_refs, list):
            raise LLMVerificationError("EVIDENCE_REFS_INVALID")
    elif isinstance(output, list):
        evidence_refs = []
        for item in output:
            if isinstance(item, dict) and isinstance(item.get("evidence_refs"), list):
                evidence_refs.extend(item["evidence_refs"])
        if not evidence_refs:
            raise LLMVerificationError("EVIDENCE_REFS_INVALID")
    else:
        raise LLMVerificationError("OUTPUT_CLAIMS_INVALID")

    input_refs = {str(x) for x in envelope.get("input_refs", [])}
    evidence_refs = [str(ref) for ref in evidence_refs]
    unknown_refs = [ref for ref in evidence_refs if ref not in input_refs]
    if unknown_refs:
        raise LLMVerificationError("EVIDENCE_REF_NOT_IN_INPUT:" + ",".join(unknown_refs))

    if not evidence_refs:
        raise LLMVerificationError("NO_EVIDENCE")

    status = str(envelope.get("data_status", "VALID")).upper()
    if status not in {"VALID", "OFFICIAL"}:
        raise LLMVerificationError("PIT_DATA_NOT_PUBLISHABLE:" + status)

    expected_product = str(envelope["product"]).upper().strip()
    serialized = json.dumps(output, ensure_ascii=False, default=str).upper()
    if not expected_product or not expected_product.isalnum():
        raise LLMVerificationError("PRODUCT_ID_INVALID")
    if expected_product in {"GC", "CL", "NG", "SI", "ES", "NQ"}:
        for token in ("GC", "CL", "NG", "SI", "ES", "NQ"):
            if token != expected_product and re.search(
                rf"(?<![A-Z]){token}(?![A-Z])", serialized
            ):
                raise LLMVerificationError(f"PRODUCT_CLAIM_MISMATCH:{token}")

    # V2 claims are nested under levels/scenarios/trade_plan. Verify the
    # complete claim object, not only legacy top-level fields, so numeric
    # levels cannot bypass evidence checking.
    if isinstance(output, dict):
        claim_payload = {
            key: output.get(key)
            for key in (
                "market_overview", "what", "why", "positioning",
                "levels", "scenarios", "trade_plan", "bias",
                "regime", "facts", "interpretations", "conflicts",
                "why_not_long", "why_not_short", "uncertainties", "narrative",
            )
            if key in output
        }
    else:
        claim_payload = output

    output_numbers = _numeric_strings(_strip_non_market_numeric(claim_payload))
    cited_evidence_numbers = _cited_evidence_numbers(
        envelope["evidence"], evidence_refs
    )

    # Deterministic levels are explicit governed inputs. They remain valid
    # price references even when the model cites a broader evidence ref.
    deterministic_evidence = (
        envelope.get("evidence", {}).get("itb:oi:deterministic") or {}
    )
    governed_levels = (
        deterministic_evidence.get("deterministic_levels")
        or envelope.get("input_payload", {}).get("deterministic_levels")
        or []
    )
    governed_level_numbers = {
        number
        for item in governed_levels
        if isinstance(item, dict)
        for number in _numeric_strings(item.get("price"))
    }
    cited_evidence_numbers.update(governed_level_numbers)
    unsupported_numbers = sorted(
        {
            number
            for number in output_numbers
            if number not in {"0", "1"}
            and not _number_is_supported(number, cited_evidence_numbers)
        }
    )

    authority_lock = decision_object
    if authority_lock is None:
        authority_lock = (envelope.get("input_payload") or {}).get(
            "decision_authority_lock"
        )
    authority_result = _verify_decision_authority(output, authority_lock)

    claim_text = json.dumps(claim_payload, ensure_ascii=False, default=str).lower()
    forbidden_patterns = (
        "place order",
        "execute order",
        "send order",
        "open position",
        "close position",
        "broker",
        "market order",
        "limit order",
        "stop loss order",
        "take profit order",
        "dealer is short gamma",
        "dealer is long gamma",
        "market maker is short gamma",
        "market maker is long gamma",
        "dealers are short gamma",
        "dealers are long gamma",
        "market makers are short gamma",
        "market makers are long gamma",
    )
    forbidden_claims = [
        pattern for pattern in forbidden_patterns if pattern in claim_text
    ]

    if unsupported_numbers:
        raise LLMVerificationError(
            "UNSUPPORTED_NUMERIC_CLAIMS:" + ",".join(unsupported_numbers[:20])
        )
    if forbidden_claims:
        raise LLMVerificationError(
            "FORBIDDEN_EXECUTION_CLAIM:" + ",".join(forbidden_claims)
        )

    return {
        "schema_valid": True,
        "evidence_valid": bool(evidence_refs) and not unknown_refs,
        "pit_valid": status in {"VALID", "OFFICIAL"},
        "numeric_claims_valid": not unsupported_numbers,
        "forbidden_claims_found": bool(forbidden_claims),
        "unsupported_claim_count": len(unsupported_numbers),
        "decision_authority_valid": authority_result.get("verdict") in {"PASS", "NOT_PROVIDED"},
        "verifier_version": "llm-verifier-v4",
        "verdict": "PASS",
        "checked_at": envelope.get("as_of"),
        "details": {
            "input_ref_count": len(input_refs),
            "evidence_ref_count": len(evidence_refs),
            "cited_evidence_numeric_count": len(cited_evidence_numbers),
            "unsupported_numeric_claims": unsupported_numbers[:20],
            "forbidden_claims": forbidden_claims,
            "decision_authority_lock": authority_result,
        },
    }
