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
    assert _market_ohlcv_symbol("XAU/USD") == "XAU/USD"
    assert _market_ohlcv_symbol("XAUUSDm") == "XAU/USD"
    assert _market_ohlcv_symbol("GCZ6") == "GC"


def test_paper_summary_excludes_unfilled_and_invalidated_from_win_rate():
    from src.plan_outcome_engine import summarize_paper_outcomes

    summary = summarize_paper_outcomes([
        {"status": "TP1", "entry_hit_at": "2026-12-12T10:05:00+00:00", "gross_r": 1.0},
        {"status": "SL", "entry_hit_at": "2026-12-12T10:05:00+00:00", "gross_r": -1.0},
        {"status": "CLOSED", "entry_hit_at": "2026-12-12T10:05:00+00:00", "gross_r": -0.2},
        {"status": "CLOSED", "entry_hit_at": "2026-12-12T10:05:00+00:00", "gross_r": 0.0},
        {"status": "EXPIRED_UNFILLED", "entry_hit_at": None, "gross_r": None},
        {"status": "INVALIDATED", "entry_hit_at": None, "gross_r": None},
    ])

    assert summary["closed_filled_count"] == 4
    assert summary["wins"] == 1
    assert summary["losses"] == 2
    assert summary["breakeven"] == 1
    assert summary["unfilled_expired"] == 1
    assert summary["invalidated"] == 1
    assert "win_rate_percent" not in summary
    assert summary["win_rate_status"] == "SUPPRESSED_INSUFFICIENT_SAMPLE"
    assert summary["basis"] == "OHLC_GROSS_PROXY_NOT_REALIZED_PNL"


def test_paper_summary_uses_wilson_interval_and_hides_rate_for_truncated_history():
    from src.plan_outcome_engine import fetch_paper_outcome_summary

    rows = [
        {
            "signal_id": str(index),
            "status": "TP1" if index < 700 else "SL",
            "entry_hit_at": "2026-12-12T10:05:00+00:00",
            "gross_r": 1.0 if index < 700 else -1.0,
        }
        for index in range(1100)
    ]

    class Query:
        def __init__(self):
            self.start = 0
            self.end = len(rows)
        def select(self, *_args): return self
        def eq(self, *_args): return self
        def order(self, *_args, **_kwargs): return self
        def range(self, start, end):
            self.start, self.end = start, end + 1
            return self
        def execute(self):
            return type("Response", (), {"data": rows[self.start:self.end]})()

    class Client:
        def table(self, name):
            assert name == "trade_plan_paper_execution_runs"
            return Query()

    full = fetch_paper_outcome_summary(Client())
    assert full["status"] == "VALID"
    assert full["closed_filled_count"] == 1100
    assert full["win_rate_status"] == "AVAILABLE"
    assert 0 < full["win_rate_percent"] < 100
    assert full["win_rate_95ci"][0] < full["win_rate_percent"] < full["win_rate_95ci"][1]

    capped = fetch_paper_outcome_summary(Client(), max_rows=1000)
    assert capped["status"] == "PARTIAL_LIMIT_REACHED"
    assert capped["truncated"] is True
    assert "win_rate_percent" not in capped
    assert capped["win_rate_status"] == "SUPPRESSED_INCOMPLETE_HISTORY"


def test_evaluate_open_counts_only_filled_closures(monkeypatch):
    import src.plan_outcome_engine as engine

    signals = [
        {
            "signal_id": "unfilled",
            "instrument": "XAU/USD",
            "as_of_ts_utc": "2026-12-12T10:00:00+00:00",
            "expires_at_ts_utc": "2026-12-12T14:00:00+00:00",
            "direction": "LONG",
            "entry_price": 100.0,
            "stop_loss": 95.0,
            "tp1": 105.0,
        },
        {
            "signal_id": "filled",
            "instrument": "XAU/USD",
            "as_of_ts_utc": "2026-12-12T10:00:00+00:00",
            "expires_at_ts_utc": "2026-12-12T14:00:00+00:00",
            "direction": "LONG",
            "entry_price": 100.0,
            "stop_loss": 95.0,
            "tp1": 105.0,
        },
    ]
    written = []

    class Query:
        def __init__(self, table):
            self.table_name = table
            self.start = 0
            self.end = 1000
            self.payload = None
        def select(self, *_args): return self
        def lte(self, *_args): return self
        def order(self, *_args, **_kwargs): return self
        def eq(self, *_args): return self
        def gte(self, *_args): return self
        def in_(self, *_args): return self
        def range(self, start, end):
            self.start, self.end = start, end + 1
            return self
        def upsert(self, payload, **_kwargs):
            self.payload = payload
            return self
        def execute(self):
            if self.table_name == "signal_plan_ledger":
                return type("Response", (), {"data": signals[self.start:self.end]})()
            if self.table_name == "trade_plan_paper_execution_runs":
                if self.payload:
                    written.append(self.payload)
                return type("Response", (), {"data": []})()
            if self.table_name == "market_bars":
                return type("Response", (), {"data": []})()
            raise AssertionError(self.table_name)

    class Client:
        def table(self, name):
            return Query(name)

    def grade(signal, *_args, **_kwargs):
        if signal["signal_id"] == "unfilled":
            return {"status": "EXPIRED_UNFILLED", "outcome_state": "EXPIRED_UNFILLED", "entry_hit_at": None}
        return {"status": "TP1", "outcome_state": "TARGET_1", "entry_hit_at": "2026-12-12T10:05:00+00:00"}

    monkeypatch.setattr(engine, "evaluate_plan", grade)
    result = engine.evaluate_open_trade_plans(
        Client(),
        now=datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc),
        max_plans=100,
    )

    assert result["evaluated"] == 2
    assert result["filled"] == 1
    assert result["closed"] == 1
    assert result["unfilled_expired"] == 1
    assert result["status"] == "VALID"
    assert len(written) == 2


def test_paper_summary_reports_not_triggered_separately_from_expired():
    from src.plan_outcome_engine import summarize_paper_outcomes

    summary = summarize_paper_outcomes([
        {"status": "NOT_TRIGGERED", "entry_hit_at": None},
        {"status": "EXPIRED_UNFILLED", "entry_hit_at": None},
    ])
    assert summary["not_triggered"] == 1
    assert summary["unfilled_expired"] == 1
    assert summary["closed_filled_count"] == 0
