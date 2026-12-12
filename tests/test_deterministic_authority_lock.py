from __future__ import annotations

from dataclasses import FrozenInstanceError
import json

import pytest
import requests

from src import supabot_llm
from src.decision_object import ImmutableDecisionObject
from src.llm_router import GeminiRouter, LLMRouterError
from src.llm_verifier import LLMVerificationError, verify_output
from src.local_supabot import LocalSupaBOTError


def _plan(*, risk_status="PASS", risk_blocked=False, side="LONG"):
    return {
        "trade_permission": "PLACE_PENDING_ORDERS",
        "pending_orders": [{
            "side": side,
            "route": "BUY_BREAKOUT" if side == "LONG" else "SELL_BREAKDOWN",
            "order_type": "BUY_STOP" if side == "LONG" else "SELL_STOP",
            "entry": 4300.0,
            "stop": 4280.0,
            "targets": [4340.0, 4360.0],
            "rr": [2.0, 3.0],
            "risk_status": risk_status,
            "risk_blocked": risk_blocked,
        }],
    }


def _lock(*, risk_status="PASS", risk_blocked=False, side="LONG"):
    return ImmutableDecisionObject.from_execution_plan(
        _plan(risk_status=risk_status, risk_blocked=risk_blocked, side=side),
        allowed_price_levels=[4320.0, 4340.0, 4360.0],
    )


def _envelope(lock, *, macro_regime="NEUTRAL", intraday_gex="UNKNOWN"):
    return {
        "product": "GC",
        "data_status": "VALID",
        "as_of": "2026-12-12T10:00:00+00:00",
        "input_refs": ["PRICE"],
        "input_payload": {
            "decision_authority_lock": lock.to_dict(),
            "macro_regime": macro_regime,
            "intraday_gex_regime": intraday_gex,
        },
        "evidence": {
            "PRICE": {
                "price": 4300.0,
                "entry_display_rounding": 4300.05,
                "entry_outside_tolerance": 4300.051,
                "stop": 4280.0,
                "tp1": 4340.0,
                "tp2": 4360.0,
                "allowed_other_level": 4320.0,
                "rr1": 2.0,
                "rr2": 3.0,
                "rr_rounding": 2.05,
                "rr_outside_tolerance": 2.051,
                "narrative_price": 4350.0,
            },
        },
    }


def _output(*, direction="BUY", status="CONDITIONAL"):
    return {
        "analysis_status": "CONFIRMED",
        "market_overview": "Gold is near the supplied reference 4300.",
        "bias": direction,
        "uncertainty": 0.3,
        "levels": {
            "resistance_current": "4320",
            "support_current": "4280",
        },
        "trade_plan": {
            "status": status,
            "direction": direction,
            "entry": "4300",
            "stop_loss": "4280",
            "take_profit_1": "4340",
            "take_profit_2": "4360",
            "take_profit_3": "UNKNOWN",
            "take_profit_4": "UNKNOWN",
            "risk_reward": "RR1 2.0R",
            "setup": "Conditional route.",
            "trigger": "Wait for trigger.",
            "confirmation": "No action before confirmation.",
            "invalidation": "The locked stop is the invalidation.",
            "market_condition": "Conditional.",
            "position_risk": "Use deterministic risk gate.",
            "risk_note": "Risk gate remains authoritative.",
        },
        "final_trade_idea": "Wait for the deterministic trigger.",
        "evidence_refs": ["PRICE"],
        "data_limitations": [],
    }


def test_decision_object_is_frozen_and_uses_deterministic_plan():
    decision = _lock()
    assert decision.direction == "LONG"
    assert decision.order_type == "BUY_STOP"
    assert decision.entry_price == 4300
    assert decision.risk_gate_status == "PASS"
    assert decision.tp1 == 4340
    assert 4320 in decision.allowed_price_levels
    with pytest.raises(FrozenInstanceError):
        decision.direction = "SHORT"


def test_modified_stop_or_take_profit_is_rejected():
    lock = _lock()
    output = _output()
    output["trade_plan"]["stop_loss"] = "4270"
    with pytest.raises(LLMVerificationError, match="DECISION_LOCK_PRICE_MISMATCH:stop_loss"):
        verify_output(envelope=_envelope(lock), output=output, schema=None)

    output = _output()
    output["trade_plan"]["take_profit_1"] = "4350"
    with pytest.raises(LLMVerificationError, match="DECISION_LOCK_PRICE_MISMATCH:take_profit_1"):
        verify_output(envelope=_envelope(lock), output=output, schema=None)


def test_direction_conflict_is_rejected():
    lock = _lock(side="LONG")
    with pytest.raises(LLMVerificationError, match="DECISION_LOCK_DIRECTION_MISMATCH"):
        verify_output(envelope=_envelope(lock), output=_output(direction="SELL"), schema=None)


def test_price_tolerance_is_bounded_at_five_cents():
    lock = _lock()
    output = _output()
    output["trade_plan"]["entry"] = "4300.05"
    assert verify_output(envelope=_envelope(lock), output=output, schema=None)["verdict"] == "PASS"

    output["trade_plan"]["entry"] = "4300.051"
    with pytest.raises(LLMVerificationError, match="DECISION_LOCK_PRICE_MISMATCH:entry"):
        verify_output(envelope=_envelope(lock), output=output, schema=None)


def test_rr_tolerance_is_bounded_at_point_zero_five():
    lock = _lock()
    output = _output()
    output["trade_plan"]["risk_reward"] = "RR1 2.05R"
    assert verify_output(envelope=_envelope(lock), output=output, schema=None)["verdict"] == "PASS"

    output["trade_plan"]["risk_reward"] = "RR1 2.051R"
    with pytest.raises(LLMVerificationError, match="DECISION_LOCK_RR_MISMATCH"):
        verify_output(envelope=_envelope(lock), output=output, schema=None)


def test_unapproved_price_inside_narrative_is_rejected():
    lock = _lock()
    output = _output()
    output["final_trade_idea"] = "Entry at 4350 after trigger."
    with pytest.raises(LLMVerificationError, match="DECISION_LOCK_NARRATIVE_PRICE_NOT_ALLOWED"):
        verify_output(envelope=_envelope(lock), output=output, schema=None)


def test_blocked_risk_gate_cannot_be_promoted_to_ready_entry():
    lock = _lock(risk_status="WARNING", risk_blocked=True)
    output = _output(status="READY")
    with pytest.raises(LLMVerificationError, match="RISK_GATE_BLOCKED_BUT_LLM_RECOMMENDS_ENTRY"):
        verify_output(envelope=_envelope(lock), output=output, schema=None)


def test_regime_conflict_does_not_override_locked_direction():
    # Macro is bullish while intraday GEX is negative. The LLM can explain
    # this conflict, but it cannot reverse the deterministic SHORT contract.
    lock = _lock(side="SHORT")
    env = _envelope(lock, macro_regime="BULLISH", intraday_gex="NEG_GEX")
    with pytest.raises(LLMVerificationError, match="DECISION_LOCK_DIRECTION_MISMATCH"):
        verify_output(envelope=env, output=_output(direction="BUY"), schema=None)


class _FakeResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {
            "modelVersion": "gemini-test",
            "candidates": [{"content": {"parts": [{"text": '{"ok":true}'}]}}],
        }


def _router_config(*, retry_max=1, fallback=None):
    return {
        "api": {"base_url": "https://generativelanguage.googleapis.com/v1beta"},
        "models": {
            "standard": {"model": "gemini-2.5-flash", "stable": True, "enabled": True},
            "fast": {"model": "gemini-3.5-flash-lite", "stable": True, "enabled": True},
        },
        "tasks": {
            "market.narrative": {
                "route": "standard",
                "fallback": fallback,
                "retry_max": retry_max,
                "temperature": 0.1,
                "max_output_tokens": 100,
                "enabled": True,
            }
        },
    }


def test_live_router_is_bounded_to_twelve_seconds_and_one_retry(monkeypatch, tmp_path):
    config_path = tmp_path / "routes.json"
    config_path.write_text(json.dumps(_router_config()), encoding="utf-8")
    router = GeminiRouter(config_path=config_path, api_key="test-key")
    calls = []

    def fake_post(url, **kwargs):
        calls.append(kwargs["timeout"])
        if len(calls) == 1:
            raise requests.Timeout("simulated timeout")
        return _FakeResponse()

    monkeypatch.setattr("src.llm_router.requests.post", fake_post)
    result = router.generate(
        "market.narrative",
        system_instruction="test",
        user_payload={"decision": "immutable"},
    )
    assert calls == [12, 12]
    assert result["attempt_count"] == 2
    assert result["fallback_used"] is False


def test_live_router_does_not_try_another_model_after_timeout(monkeypatch, tmp_path):
    config_path = tmp_path / "routes.json"
    config_path.write_text(json.dumps(_router_config(fallback=None)), encoding="utf-8")
    router = GeminiRouter(config_path=config_path, api_key="test-key")
    calls = []

    def timeout_post(url, **kwargs):
        calls.append(url)
        raise requests.Timeout("simulated timeout")

    monkeypatch.setattr("src.llm_router.requests.post", timeout_post)
    with pytest.raises(LLMRouterError, match="LLM_TASK_FAILED:market.narrative"):
        router.generate(
            "market.narrative",
            system_instruction="test",
            user_payload={"decision": "immutable"},
        )
    assert len(calls) == 2
    assert all("/models/gemini-2.5-flash:" in url for url in calls)


def _patch_fallback_adapter(monkeypatch, reason):
    persisted = []
    deterministic_output = {
        "bias": "WAIT",
        "trade_plan": {"status": "NO_TRADE", "direction": "WAIT"},
        "evidence_refs": [],
        "data_limitations": ["Deterministic test fallback."],
    }
    monkeypatch.setattr(supabot_llm, "desk_note_schedule", lambda as_of: {"slot": "TEST"})
    monkeypatch.setattr(
        supabot_llm,
        "_summarize_input",
        lambda parsed, history: {
            "current": {"raw_series": {"market_state": {}}},
            "history": {},
            "deterministic_levels": [{"id": "L1", "price": 4300.0}],
            "data_limitations": ["Test fixture."],
        },
    )
    monkeypatch.setattr(supabot_llm, "build_deep_reasoning_context", lambda parsed, history: {})
    monkeypatch.setattr(
        supabot_llm,
        "generate_market_narrative",
        lambda *args, **kwargs: (_ for _ in ()).throw(LocalSupaBOTError(reason)),
    )
    monkeypatch.setattr(
        supabot_llm,
        "build_deterministic_fallback",
        lambda parsed, history, error: dict(deterministic_output),
    )
    monkeypatch.setattr(
        supabot_llm,
        "persist_llm_run",
        lambda result, envelope: persisted.append((result, envelope)),
    )
    return {
        "product_symbol": "GC",
        "observed_at": "2026-12-12T10:00:00+00:00",
        "raw_series": {"market_state": {}},
    }, persisted


def test_degraded_data_uses_deterministic_fallback_without_calling_llm(monkeypatch):
    parsed, persisted = _patch_fallback_adapter(monkeypatch, "SHOULD_NOT_CALL_LLM")
    parsed.pop("data_status", None)
    parsed["raw_series"]["runtime_quality"] = {
        "status": "BLOCKED",
        "delivery_allowed": False,
        "issues": ["TEST_DEGRADED"],
    }
    monkeypatch.setattr(
        supabot_llm,
        "generate_market_narrative",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("LLM must not be called")),
    )
    result = supabot_llm.analyze_with_supabot(parsed)
    assert result["narrative_source"] == "deterministic_fallback"
    assert result["schema_version"] == "market-analyst.canonical.v1"
    assert result["_llm_telemetry"]["narrative_source"] == "deterministic_fallback"
    assert persisted[0][0]["status"] == "DETERMINISTIC_FALLBACK"


def test_verifier_rejection_routes_to_deterministic_fallback(monkeypatch):
    parsed, persisted = _patch_fallback_adapter(
        monkeypatch,
        "LLM_VERIFICATION_REJECTED:DECISION_LOCK_PRICE_MISMATCH",
    )
    parsed["data_status"] = "VALID"
    result = supabot_llm.analyze_with_supabot(parsed)
    assert result["narrative_source"] == "deterministic_fallback"
    assert persisted[0][0]["fallback_reason"].startswith("LLM_VERIFICATION_REJECTED")
