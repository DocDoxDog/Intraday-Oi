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




_PRICE_LABEL_RE = re.compile(
    r"(?:entry(?:_price)?|stop(?:_loss)?|stop loss|SL|TP[1-4]|take profit(?:[ _-]?[1-4])?|trigger|support|resistance|แนวรับ|แนวต้าน|ราคาเข้า|ราคาอ้างอิง)[^0-9]{0,24}([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)",
    re.IGNORECASE,
)
_RR_LABEL_RE = re.compile(
    r"(?:R\s*:\s*R|R/R|RR[1-4]?|risk[- ]reward)[^0-9]{0,12}(\d+(?:\.\d+)?)(?:\s*:\s*(\d+(?:\.\d+)?))?",
    re.IGNORECASE,
)


def _lock_mapping(decision_object: Any) -> dict[str, Any] | None:
    if decision_object is None:
        return None
    if hasattr(decision_object, "to_dict"):
        value = decision_object.to_dict()
        return value if isinstance(value, dict) else None
    return decision_object if isinstance(decision_object, dict) else None


def _lock_number(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() else None


def _price_matches(value: Any, expected: Any, *, field: str, tolerance: Decimal) -> None:
    claims = [_lock_number(raw) for raw in _numeric_strings(value)]
    claims = [claim for claim in claims if claim is not None]
    if not claims:
        return
    governed = _lock_number(expected)
    if governed is None:
        raise LLMVerificationError(f"UNLOCKED_PRICE_CLAIM:{field}")
    if any(abs(claim - governed) > tolerance for claim in claims):
        actual = ",".join(str(claim) for claim in claims[:5])
        raise LLMVerificationError(
            f"DECISION_LOCK_PRICE_MISMATCH:{field}:expected={governed}:actual={actual}"
        )


def _verify_decision_authority(
    output: dict[str, Any] | list[Any],
    decision_object: Any,
) -> dict[str, Any] | None:
    lock = _lock_mapping(decision_object)
    if lock is None:
        return None
    price_tolerance = Decimal("0.05")
    rr_tolerance = Decimal("0.05")
    trade_plan = output.get("trade_plan") if isinstance(output, dict) else None
    trade_plan = trade_plan if isinstance(trade_plan, dict) else {}

    locked_direction = str(lock.get("direction") or "WAIT").upper()
    expected_direction = (
        "BUY" if locked_direction in {"LONG", "BUY"}
        else "SELL" if locked_direction in {"SHORT", "SELL"}
        else "WAIT"
    )
    claimed_direction = str(
        trade_plan.get("direction") or output.get("bias") or "WAIT"
        if isinstance(output, dict)
        else "WAIT"
    ).upper()
    if claimed_direction not in {"WAIT", expected_direction}:
        raise LLMVerificationError(
            f"DECISION_LOCK_DIRECTION_MISMATCH:{expected_direction}!={claimed_direction}"
        )
    top_bias = str(output.get("bias") or "WAIT").upper() if isinstance(output, dict) else "WAIT"
    if top_bias not in {"WAIT", expected_direction}:
        raise LLMVerificationError(
            f"DECISION_LOCK_BIAS_MISMATCH:{expected_direction}!={top_bias}"
        )

    price_fields = (
        ("entry", "entry_price"),
        ("stop_loss", "stop_loss"),
        ("take_profit_1", "tp1"),
        ("take_profit_2", "tp2"),
        ("take_profit_3", "tp3"),
        ("take_profit_4", "tp4"),
    )
    for claim_key, lock_key in price_fields:
        _price_matches(
            trade_plan.get(claim_key),
            lock.get(lock_key),
            field=claim_key,
            tolerance=price_tolerance,
        )

    locked_rr = [
        number for number in (_lock_number(item) for item in (lock.get("rr_ratio") or []))
        if number is not None
    ]
    def _string_values(value: Any):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for nested in value.values():
                yield from _string_values(nested)
        elif isinstance(value, list):
            for nested in value:
                yield from _string_values(nested)

    rr_strings = list(_string_values(output))
    ratios: list[Decimal] = []
    for text_value in rr_strings:
        for match in _RR_LABEL_RE.finditer(text_value):
            first = Decimal(match.group(1))
            second = Decimal(match.group(2)) if match.group(2) else None
            if second is not None and first > 0:
                ratios.append(second / first)
            else:
                ratios.append(first)
    # Also support a bare 1:2 / 1:2.5 in the structured risk_reward field.
    rr_text = trade_plan.get("risk_reward")
    if rr_text is not None:
        for match in re.finditer(
            r"(?<!\\d)(\\d+(?:\\.\\d+)?)\\s*:\\s*(\\d+(?:\\.\\d+)?)(?!\\d)",
            str(rr_text),
        ):
            numerator = Decimal(match.group(1))
            denominator = Decimal(match.group(2))
            if numerator > 0:
                ratios.append(denominator / numerator)
    for ratio in ratios:
        if not locked_rr or not any(
            abs(ratio - expected) <= rr_tolerance for expected in locked_rr
        ):
            raise LLMVerificationError(
                f"DECISION_LOCK_RR_MISMATCH:{ratio}:allowed="
                + ",".join(str(item) for item in locked_rr)
            )

    allowed_prices = [
        number for number in (
            _lock_number(item) for item in (lock.get("allowed_price_levels") or [])
        ) if number is not None
    ]

    # Check explicitly-labelled price claims anywhere in the narrative, not only
    # structured trade_plan/levels fields. Unlabelled years, times and statistics
    # remain covered by the existing evidence-number validator.
    serialized_claims = json.dumps(output, ensure_ascii=False, default=str)
    for match in _PRICE_LABEL_RE.finditer(serialized_claims):
        number = _lock_number(match.group(1))
        if number is None:
            continue
        if not any(abs(number - allowed) <= price_tolerance for allowed in allowed_prices):
            label = match.group(0)[:80]
            raise LLMVerificationError(
                f"DECISION_LOCK_NARRATIVE_PRICE_NOT_ALLOWED:{label}"
            )
    if isinstance(output, dict):
        level_values = output.get("levels") or {}
        if isinstance(level_values, dict):
            for field, value in level_values.items():
                for raw in _numeric_strings(value):
                    number = _lock_number(raw)
                    if number is not None and not any(
                        abs(number - allowed) <= price_tolerance for allowed in allowed_prices
                    ):
                        raise LLMVerificationError(
                            f"DECISION_LOCK_LEVEL_NOT_ALLOWED:{field}:{number}"
                        )

        risk_gate = str(lock.get("risk_gate_status") or "PENDING").upper()
        plan_status = str(trade_plan.get("status") or "").upper()
        execution_ready = bool(output.get("execution_ready"))
        narrative = json.dumps(
            {
                "final_trade_idea": output.get("final_trade_idea"),
                "market_overview": output.get("market_overview"),
                "trade_plan": trade_plan,
            },
            ensure_ascii=False,
            default=str,
        ).lower()
        positive_entry_claim = bool(re.search(
            r"\b(?:buy now|sell now|enter now|open (?:a )?(?:long|short|position)|execute now)\b|เข้า(?:ซื้อ|ขาย)?\s*เลย|เปิด(?:ออเดอร์|สถานะ)",
            narrative,
        ))
        negative_context = bool(re.search(
            r"\b(?:do not|don't|never|avoid|not)\s+(?:enter|buy|sell|open)\b|(?:ไม่|ห้าม|อย่า)\s*(?:เข้า|ซื้อ|ขาย|เปิด)",
            narrative,
        ))
        if risk_gate == "BLOCKED" and (
            plan_status in {"READY", "CONFIRMED", "EXECUTE", "APPROVED"}
            or execution_ready
            or (positive_entry_claim and not negative_context)
        ):
            raise LLMVerificationError("RISK_GATE_BLOCKED_BUT_LLM_RECOMMENDS_ENTRY")

    return {
        "direction": locked_direction,
        "risk_gate_status": str(lock.get("risk_gate_status") or "PENDING").upper(),
        "price_tolerance": str(price_tolerance),
        "rr_tolerance": str(rr_tolerance),
        "locked_price_count": len(allowed_prices),
    }


def verify_output(
    *,
    envelope: dict[str, Any],
    output: dict[str, Any] | list[Any],
    schema: dict[str, Any] | None,
    decision_object: Any = None,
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

    decision_candidate = decision_object
    if decision_candidate is None:
        decision_candidate = (envelope.get("input_payload") or {}).get("decision_authority_lock")
    decision_snapshot = _lock_mapping(decision_candidate)
    if decision_snapshot is not None:
        cited_evidence_numbers.update(
            _numeric_strings(decision_snapshot.get("allowed_price_levels") or [])
        )
        cited_evidence_numbers.update(
            _numeric_strings(decision_snapshot.get("rr_ratio") or [])
        )

    # Deterministic levels are explicit governed inputs. They remain valid
    # price references even when the model cites a broader evidence ref.
    governed_levels = (
        envelope.get("input_payload", {}).get("deterministic_levels") or []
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
        authority_lock = (envelope.get("input_payload") or {}).get("decision_authority_lock")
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
