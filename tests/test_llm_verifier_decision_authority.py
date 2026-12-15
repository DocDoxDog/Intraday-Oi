from __future__ import annotations

import pytest

from src.llm_verifier import LLMVerificationError, verify_output


def _envelope(lock):
    return {
        "product": "XAUUSD",
        "data_status": "VALID",
        "as_of": "2026-12-15T08:00:00+00:00",
        "input_refs": ["itb:oi:deterministic"],
        "evidence": {
            "itb:oi:deterministic": {
                "observed_at": "2026-12-15T08:00:00+00:00",
                "payload": {"last_price": 4300},
                "deterministic_levels": [{"price": 4290}, {"price": 4270}, {"price": 4310}],
            }
        },
        "input_payload": {"decision_authority_lock": lock},
    }


def _lock(**changes):
    value = {
        "version": "decision-authority.v2",
        "direction": "LONG",
        "order_type": "BUY_LIMIT",
        "entry_price": "4290",
        "stop_loss": "4270",
        "targets": ["4310", "4320", "4330", "4340", "4350"],
        "rr_ratio": [],
        "risk_gate_status": "PASS",
        "execution_state": "ARMED",
        "trade_permission": "WAIT_CONFIRMATION",
        "execution_ready": False,
        "allowed_price_levels": ["4270", "4290", "4310", "4320", "4330", "4340", "4350"],
    }
    value.update(changes)
    return value


def _claims(*, state="CONDITIONAL", bias="BULLISH", trade_plan=None):
    return {
        "evidence_refs": ["itb:oi:deterministic"],
        "regime": {"state": "RANGE", "confidence": 0.8},
        "scenarios": [{
            "id": "base",
            "priority": "BASE",
            "bias": bias,
            "conditions": [],
            "triggers": [],
            "invalidation": [],
            "targets": [],
            "evidence_refs": ["itb:oi:deterministic"],
            "confidence": 0.8,
        }],
        "trade_plan": trade_plan or {"state": state, "long": {}, "short": {}},
    }


def test_pending_risk_or_confirmation_gate_cannot_be_upgraded_to_ready():
    lock = _lock(risk_gate_status="PENDING", trade_permission="WAIT_CONFIRMATION")
    with pytest.raises(LLMVerificationError, match="DECISION_AUTHORITY_READY_WITHOUT_PERMISSION"):
        verify_output(
            envelope=_envelope(lock),
            output=_claims(state="READY"),
            schema=None,
        )


def test_blocked_risk_gate_cannot_be_upgraded_to_ready():
    lock = _lock(risk_gate_status="BLOCKED", trade_permission="WAIT_RISK")
    with pytest.raises(LLMVerificationError, match="DECISION_AUTHORITY_READY_WITHOUT_PERMISSION"):
        verify_output(
            envelope=_envelope(lock),
            output=_claims(state="READY"),
            schema=None,
        )


def test_opposite_base_case_cannot_override_immutable_direction():
    with pytest.raises(LLMVerificationError, match="DECISION_AUTHORITY_DIRECTION_CONFLICT"):
        verify_output(
            envelope=_envelope(_lock(direction="LONG")),
            output=_claims(bias="BEARISH"),
            schema=None,
        )


def test_v3_trade_plan_cannot_change_locked_entry_stop_or_tp5():
    output = _claims(
        trade_plan={
            "state": "CONDITIONAL",
            "long": {"entry": 4291, "stop_loss": 4270, "take_profit_5": 4350},
            "short": {},
        }
    )
    with pytest.raises(LLMVerificationError, match="DECISION_AUTHORITY_PRICE_MISMATCH:entry"):
        verify_output(
            envelope=_envelope(_lock()),
            output=output,
            schema=None,
        )


def test_v3_trade_plan_must_not_change_fifth_target():
    output = _claims(
        trade_plan={
            "state": "CONDITIONAL",
            "long": {"entry": 4290, "stop_loss": 4270, "take_profit_5": 4351},
            "short": {},
        }
    )
    with pytest.raises(LLMVerificationError, match="DECISION_AUTHORITY_PRICE_MISMATCH:take_profit_5"):
        verify_output(
            envelope=_envelope(_lock()),
            output=output,
            schema=None,
        )


def test_valid_conditional_narrative_passes_and_reports_authority_lock():
    output = _claims(state="CONDITIONAL", bias="BULLISH")
    result = verify_output(
        envelope=_envelope(_lock()),
        output=output,
        schema=None,
    )
    assert result["verdict"] == "PASS"
    assert result["decision_authority_valid"] is True
    assert result["details"]["decision_authority_lock"]["direction"] == "LONG"
    assert result["details"]["decision_authority_lock"]["target_count"] == 5
