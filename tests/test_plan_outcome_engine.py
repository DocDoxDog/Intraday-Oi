from datetime import datetime, timezone

import pytest

from src.plan_outcome_engine import (
    PAPER_EXECUTION_MODEL,
    _market_ohlcv_symbol,
    _session_bucket,
    evaluate_plan,
)


def test_entry_bar_is_excluded_from_mfe_mae_and_exit_grading():
    plan = {
        "as_of": "2026-12-12T10:00:00+00:00",
        "side": "LONG",
        "entry": 100.0,
        "stop": 95.0,
        "targets": [105.0, 110.0],
    }
    bars = [
        {
            "bar_time": "2026-12-12T10:05:00+00:00",
            "open": 99.0,
            "high": 101.0,
            "low": 90.0,
            "close": 100.0,
        },
        {
            "bar_time": "2026-12-12T10:10:00+00:00",
            "open": 100.0,
            "high": 106.0,
            "low": 99.0,
            "close": 105.5,
        },
    ]

    result = evaluate_plan(
        plan,
        bars,
        now=datetime(2026, 12, 12, 10, 20, tzinfo=timezone.utc),
        horizon_seconds=3600,
    )

    assert result is not None
    assert result["status"] == "TP1"
    assert result["mfe"] == pytest.approx(1.2)
    assert result["mae"] == pytest.approx(0.2)
    assert result["time_to_target_seconds"] == 300
    assert result["session"] == "LONDON"


def test_session_bucket_uses_bangkok_market_time():
    assert _session_bucket(datetime.fromisoformat("2026-12-12T02:00:00+00:00")) == "ASIA"
    assert _session_bucket(datetime.fromisoformat("2026-12-12T08:00:00+00:00")) == "LONDON"
    assert _session_bucket(datetime.fromisoformat("2026-12-12T13:00:00+00:00")) == "NY_OVERLAP"


def test_paper_execution_model_is_explicitly_ohlc_proxy():
    assert PAPER_EXECUTION_MODEL == "OHLC_TRIGGER_PROXY_V2"


def test_buy_limit_entry_uses_low_not_high():
    plan = {
        "as_of": "2026-12-12T10:00:00+00:00",
        "side": "LONG",
        "entry": 100.0,
        "stop": 95.0,
        "targets": [105.0],
        "evidence_snapshot": {"active_order": {"order_type": "BUY_LIMIT"}},
    }
    bars = [
        {
            "bar_time": "2026-12-12T10:05:00+00:00",
            "open": 102.0,
            "high": 106.0,
            "low": 101.0,
            "close": 104.0,
        },
        {
            "bar_time": "2026-12-12T10:10:00+00:00",
            "open": 101.0,
            "high": 102.0,
            "low": 99.0,
            "close": 100.5,
        },
        {
            "bar_time": "2026-12-12T10:15:00+00:00",
            "open": 100.5,
            "high": 106.0,
            "low": 100.0,
            "close": 105.0,
        },
    ]
    result = evaluate_plan(
        plan,
        bars,
        now=datetime(2026, 12, 12, 10, 20, tzinfo=timezone.utc),
        horizon_seconds=3600,
    )
    assert result is not None
    assert result["status"] == "TP1"
    assert result["entry_hit_at"] == "2026-12-12T10:10:00+00:00"


def test_entry_bar_dual_touch_uses_pessimistic_stop_first_rule():
    plan = {
        "as_of": "2026-12-12T10:00:00+00:00",
        "side": "LONG",
        "entry": 100.0,
        "stop": 98.0,
        "targets": [104.0, 106.0, 108.0],
    }
    bars = [
        {
            "bar_time": "2026-12-12T10:05:00+00:00",
            "open": 100.0,
            "high": 105.0,
            "low": 97.0,
            "close": 100.0,
        },
    ]

    result = evaluate_plan(
        plan,
        bars,
        now=datetime(2026, 12, 12, 14, 0, tzinfo=timezone.utc),
        horizon_seconds=4 * 3600,
    )

    assert result is not None
    assert result["status"] == "SL"
    assert result["outcome_state"] == "STOP"
    assert result["r_multiple"] == -1.0
    assert result["mfe"] == 0.0
    assert result["mae"] == 1.0
    assert result["sl_hit_at"] == result["entry_hit_at"]
    assert result["outcome_snapshot"]["same_bar_rule"] == "STOP_FIRST_ENTRY_BAR_COLLISION"
    assert result["outcome_snapshot"]["pnl_basis"] == "GROSS_PRICE_ONLY"
    assert result["outcome_snapshot"]["cost_adjusted"] is False


def test_entry_bar_stop_without_target_remains_excluded_as_ambiguous():
    plan = {
        "as_of": "2026-12-12T10:00:00+00:00",
        "side": "LONG",
        "entry": 100.0,
        "stop": 98.0,
        "targets": [104.0],
    }
    bars = [
        {
            "bar_time": "2026-12-12T10:05:00+00:00",
            "open": 100.0,
            "high": 101.0,
            "low": 97.0,
            "close": 99.0,
        },
    ]

    result = evaluate_plan(
        plan,
        bars,
        now=datetime(2026, 12, 12, 10, 20, tzinfo=timezone.utc),
        horizon_seconds=3600,
    )

    assert result is None


def test_market_ohlcv_symbol_matches_persisted_warehouse_keys():
    assert _market_ohlcv_symbol("XAU/USD") == "XAUUSD"
    assert _market_ohlcv_symbol("XAUUSDm") == "XAUUSD"
    assert _market_ohlcv_symbol("GCZ6") == "GC"
