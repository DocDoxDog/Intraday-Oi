from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src import llm_benchmark


def make_case() -> dict:
    as_of = datetime.now(UTC).replace(microsecond=0)
    stamp = as_of.isoformat()
    return {
        "case_id": "gold-balanced-001",
        "envelope": {
            "request_id": "benchmark-request-001",
            "run_id": "benchmark-run-001",
            "task": "market.narrative",
            "repo": "DocDoxDog/Intraday-Oi",
            "product": "GC",
            "as_of": stamp,
            "data_status": "VALID",
            "dataset_version": "benchmark-fixture-v1",
            "calculation_version": "deterministic-fixture-v1",
            "prompt_version": "benchmark-prompt-v1",
            "input_refs": ["EVIDENCE_PRICE"],
            "input_payload": {
                "deterministic_levels": [{"id": "LVL_CURRENT", "price": 4321.25}]
            },
            "evidence": {
                "EVIDENCE_PRICE": {
                    "price": 4321.25,
                    "observed_at": stamp,
                }
            },
            "model_policy": {"provider": "shadow-benchmark"},
            "output_schema_version": "market-analyst.canonical.v1",
        },
        "static_prefix": "Analyze the supplied evidence only. Do not invent prices.",
        "dynamic_suffix": {"benchmark_mode": True},
    }


def make_output() -> dict:
    return {
        "analysis_status": "CONFIRMED",
        "market_overview": "Gold is trading around the supplied reference.",
        "market_regime": "BALANCE",
        "macro": "No additional macro evidence supplied.",
        "financial_engineering": "Options-derived values are not inferred.",
        "market_microstructure": "Order-flow evidence is unavailable.",
        "market_psychology": "Wait for a confirmed reaction.",
        "history_comparison": "No historical comparison supplied.",
        "base_case": "Remain inside the observed range.",
        "alternative_case": "A confirmed break would invalidate the base case.",
        "invalidation_case": "A sustained move away from the range invalidates this view.",
        "final_trade_idea": "WAIT for confirmation.",
        "what": "Price is near the supplied reference.",
        "why": "Only the supplied price reference is available.",
        "positioning": "Positioning cannot be inferred from this evidence alone.",
        "levels": {
            "resistance_far": "UNKNOWN",
            "resistance_main": "UNKNOWN",
            "resistance_current": "UNKNOWN",
            "support_current": "4321.25",
            "support_main": "UNKNOWN",
            "support_deep": "UNKNOWN",
        },
        "scenarios": {
            "bull": "Requires a confirmed upside trigger.",
            "bear": "Requires a confirmed downside trigger.",
            "sideway": "Wait while price remains balanced.",
        },
        "bias": "WAIT",
        "uncertainty": 0.4,
        "trade_plan": {
            "status": "NO_TRADE",
            "direction": "WAIT",
            "entry": "UNKNOWN",
            "stop_loss": "UNKNOWN",
            "take_profit_1": "UNKNOWN",
            "take_profit_2": "UNKNOWN",
            "setup": "No validated setup.",
            "trigger": "No trigger supplied.",
            "confirmation": "Wait for confirmation.",
            "invalidation": "Reassess after a confirmed structural change.",
            "risk_reward": "Not calculated by the language model.",
            "market_condition": "Insufficient evidence for execution.",
            "position_risk": "No position proposed.",
            "risk_note": "Deterministic risk controls remain authoritative.",
        },
        "evidence_refs": ["EVIDENCE_PRICE"],
        "data_limitations": ["Only one price evidence item is available."],
    }


class FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200):
        self.payload = payload
        self.status_code = status_code
        self.ok = 200 <= status_code < 300

    def json(self):
        return self.payload


def test_build_case_request_is_stable_and_preserves_level_ids():
    case = make_case()
    first = llm_benchmark.build_case_request(case)
    second = llm_benchmark.build_case_request(case)
    assert first == second
    assert "LVL_CURRENT" in str(first[1])
    assert case["envelope"]["input_refs"] == ["EVIDENCE_PRICE"]


def test_validate_cases_rejects_future_evidence_clock():
    case = make_case()
    future = datetime.now(UTC) + timedelta(minutes=10)
    case["envelope"]["evidence"]["EVIDENCE_PRICE"]["observed_at"] = future.isoformat()
    with pytest.raises(
        llm_benchmark.BenchmarkInputError, match="CASE_ENVELOPE_REJECTED"
    ):
        llm_benchmark.validate_cases([case])


def test_parse_output_accepts_json_fence():
    fence = chr(96) * 3
    assert llm_benchmark._parse_output(fence + 'json\n{"ok": true}\n' + fence) == {
        "ok": True
    }


def test_validate_cases_requires_evidence_availability_clock():
    case = make_case()
    case["envelope"]["evidence"]["EVIDENCE_PRICE"].pop("observed_at")
    with pytest.raises(
        llm_benchmark.BenchmarkInputError,
        match="CASE_PIT_REJECTED:.*missing_availability_clock",
    ):
        llm_benchmark.validate_cases([case])


def test_estimated_cost_uses_configured_token_rates():
    model = {
        "input_usd_per_million": 0.33,
        "output_usd_per_million": 0.71,
    }
    assert llm_benchmark._estimated_cost(model, 1_000_000, 1_000_000) == 1.04


def test_gemini_provider_request_uses_common_json_prompt(monkeypatch):
    calls = []

    def fake_post(url, *, headers, json, timeout):
        calls.append((url, headers, json, timeout))
        return FakeResponse(
            {
                "modelVersion": "gemini-test-version",
                "candidates": [{"content": {"parts": [{"text": '{"ok":true}'}]}}],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
            }
        )

    monkeypatch.setattr(llm_benchmark.requests, "post", fake_post)
    result = llm_benchmark.call_provider(
        {"provider": "gemini", "model": "gemini-3.6-flash", "max_output_tokens": 500},
        system_instruction="same-system",
        user_payload={"same": "payload"},
        api_keys={"gemini": "test-key"},
    )
    assert calls[0][0].endswith("/models/gemini-3.6-flash:generateContent")
    assert calls[0][1]["x-goog-api-key"] == "test-key"
    assert calls[0][2]["generationConfig"]["responseMimeType"] == "application/json"
    assert result["text"] == '{"ok":true}'
    assert result["input_tokens"] == 10
    assert result["output_tokens"] == 5


def test_groq_provider_request_uses_json_mode_and_reports_usage(monkeypatch):
    calls = []

    def fake_post(url, *, headers, json, timeout):
        calls.append((url, headers, json, timeout))
        return FakeResponse(
            {
                "id": "groq-response",
                "model": "openai/gpt-oss-120b",
                "choices": [{"message": {"content": '{"ok":true}'}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 7},
            }
        )

    monkeypatch.setattr(llm_benchmark.requests, "post", fake_post)
    result = llm_benchmark.call_provider(
        {
            "provider": "groq",
            "model": "openai/gpt-oss-120b",
            "reasoning_effort": "medium",
        },
        system_instruction="same-system",
        user_payload={"same": "payload"},
        api_keys={"groq": "test-key"},
    )
    assert calls[0][0] == "https://api.groq.com/openai/v1/chat/completions"
    assert calls[0][1]["Authorization"] == "Bearer test-key"
    assert calls[0][2]["response_format"] == {"type": "json_object"}
    assert calls[0][2]["reasoning_effort"] == "medium"
    assert result["input_tokens"] == 20
    assert result["output_tokens"] == 7


def test_run_benchmark_sends_same_snapshot_and_verifies_each_model(monkeypatch):
    output_text = llm_benchmark._canonical_json(make_output())
    calls = []

    def fake_call_provider(model_config, **kwargs):
        calls.append((model_config["model"], kwargs["user_payload"]))
        return {
            "text": output_text,
            "latency_ms": 125.0,
            "actual_model": model_config["model"],
            "input_tokens": 100,
            "output_tokens": 50,
            "response_id": "fake-id",
        }

    monkeypatch.setattr(llm_benchmark, "call_provider", fake_call_provider)
    case = make_case()
    config = {
        "models": {
            "gemini_test": {
                "provider": "gemini",
                "model": "gemini-test",
                "input_usd_per_million": 0.3,
                "output_usd_per_million": 2.5,
            },
            "groq_test": {
                "provider": "groq",
                "model": "groq-test",
                "input_usd_per_million": 0.33,
                "output_usd_per_million": 0.71,
            },
        }
    }
    report = llm_benchmark.run_benchmark(
        [case],
        config=config,
        model_keys=["gemini_test", "groq_test"],
        api_keys={"gemini": "test", "groq": "test"},
        replicates=2,
    )
    assert len(report["runs"]) == 4
    assert all(item["schema_valid"] for item in report["runs"])
    assert all(item["verifier_pass"] for item in report["runs"])
    assert all(
        item["request_fingerprint"] == report["runs"][0]["request_fingerprint"]
        for item in report["runs"]
    )
    assert report["summaries"][0]["verifier_pass_rate"] == 1.0
    assert report["summaries"][0]["majority_agreement_rate"] == 1.0
    assert len({llm_benchmark._sha256(payload) for _, payload in calls}) == 1
    assert report["production_routes_modified"] is False
    assert report["execution_authority_exposed"] is False


def test_run_benchmark_fails_closed_when_api_key_is_missing():
    with pytest.raises(llm_benchmark.BenchmarkInputError, match="API_KEY_MISSING"):
        llm_benchmark.run_benchmark(
            [make_case()],
            config={
                "models": {
                    "groq_test": {
                        "provider": "groq",
                        "model": "openai/gpt-oss-120b",
                    }
                }
            },
            model_keys=["groq_test"],
            api_keys={"groq": ""},
        )


def test_p95_latency_uses_nearest_rank_percentile():
    summary = llm_benchmark._summarize_model(
        "test",
        {"provider": "gemini", "model": "test-model"},
        [
            {"latency_ms": 10},
            {"latency_ms": 20},
            {"latency_ms": 30},
            {"latency_ms": 40},
            {"latency_ms": 50},
        ],
    )
    assert summary["p95_latency_ms"] == 50.0


def test_p95_latency_is_null_when_no_latency_samples():
    summary = llm_benchmark._summarize_model(
        "test",
        {"provider": "gemini", "model": "test-model"},
        [{"latency_ms": None}],
    )
    assert summary["p95_latency_ms"] is None
