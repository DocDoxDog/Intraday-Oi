from __future__ import annotations

import pytest

from src import local_supabot
from src.local_supabot import LocalSupaBOTError


def test_numeric_verifier_rejects_derived_numbers_without_llm_repair(monkeypatch):
    calls = []

    class FakeGateway:
        def generate(self, envelope, *, static_prefix, dynamic_suffix):
            calls.append(static_prefix)
            return {
                "status": "SUCCESS",
                "claims": {
                    "evidence_refs": ["E1"],
                    "narrative": {"summary": "risk/reward 1.5"},
                },
                "run_id": "r1",
            }

    monkeypatch.setattr(local_supabot, "LLMGateway", FakeGateway)
    monkeypatch.setattr(
        local_supabot, "_persist_non_blocking", lambda *args, **kwargs: None
    )

    envelope = {
        "product": "GC",
        "data_status": "VALID",
        "as_of": "2026-10-07T08:51:18+00:00",
        "input_refs": ["E1"],
        "evidence": {"E1": {"price": 4126.55326}},
        "input_payload": {
            "deterministic_levels": [{"price": 4126.55326}],
        },
    }

    with pytest.raises(
        LocalSupaBOTError,
        match="LLM_VERIFICATION_REJECTED:UNSUPPORTED_NUMERIC_CLAIMS:1.5",
    ):
        local_supabot.generate_market_narrative(
            envelope,
            static_prefix="analyst contract",
            dynamic={"derived_numeric_policy": "deterministic engine owns derived numbers"},
        )

    # The verifier rejection is final for the LLM path. The caller must use
    # deterministic_analyst fallback rather than invoking a repair completion.
    assert len(calls) == 1
