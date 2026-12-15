from datetime import datetime, UTC

import pytest

from src.plan_outcome_engine import _num as _outcome_num, evaluate_plan
from src.trade_plan_journal import _num as _journal_num, append_signal_plan_ledger


class _Result:
    def __init__(self, data):
        self.data = data


class _InsertQuery:
    def __init__(self, client, table_name):
        self.client = client
        self.table_name = table_name
        self._result = []

    def insert(self, rows):
        self.client.inserted[self.table_name] = rows
        self._result = rows
        return self

    def upsert(self, rows, *, on_conflict=None, ignore_duplicates=False):
        self.client.upsert_options = {
            "on_conflict": on_conflict,
            "ignore_duplicates": ignore_duplicates,
        }
        existing = self.client.inserted.setdefault(self.table_name, [])
        existing_ids = {row.get("signal_id") for row in existing}
        inserted = []
        for row in rows:
            if ignore_duplicates and row.get("signal_id") in existing_ids:
                continue
            existing.append(row)
            existing_ids.add(row.get("signal_id"))
            inserted.append(row)
        self._result = inserted
        return self

    def execute(self):
        return _Result(self._result)


class _LedgerClient:
    def __init__(self, *, active_plan_exists=False):
        self.active_plan_exists = active_plan_exists
        self.inserted = {}
        self.tables_called = []

    def table(self, name):
        self.tables_called.append(name)
        return _InsertQuery(self, name)


def _signal(**overrides):
    signal = {
        "signal_id": "00000000-0000-0000-0000-000000000123",
        "run_id": "run-123",
        "as_of_ts_utc": "2026-12-12T10:00:00+00:00",
        "expires_at_ts_utc": "2026-12-12T10:20:00+00:00",
        "instrument": "XAU/USD",
        "route": "LONG_RECLAIM",
        "direction": "LONG",
        "order_type": "BUY_LIMIT",
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "tp1": 105.0,
        "tp2": 110.0,
        "tp3": None,
        "tp4": None,
        "regime_label": "POS_GEX",
        "session_label": "LONDON",
        "spread_at_signal": None,
    }
    signal.update(overrides)
    return signal


def _bar(ts, *, open_, high, low, close):
    return {
        "bar_time": ts,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
    }


def test_append_only_ledger_records_even_when_active_plan_exists():
    client = _LedgerClient(active_plan_exists=True)
    parsed = {
        "observed_at": "2026-12-12T10:00:00+00:00",
        "symbol": "XAU/USD",
        "raw_series": {
            "market_state": {"gex_regime": "POS_GEX"},
            "gex": {"net_gex": 1200},
        },
        "technical_context": {"symbol": "XAU/USD"},
        # Even if a provider payload happens to contain quote-like fields, the
        # approved research contract remains OHLC-only and records no spread.
        "quote": {"bid": 99.9, "ask": 100.1, "spread_usd": 0.2},
    }
    ai = {
        "llm_run_id": "run-append-only-123",
        "trade_plan": {
            "execution_plan": {
                "pending_orders": [
                    {
                        "route": "LONG_RECLAIM",
                        "side": "LONG",
                        "state": "PENDING",
                        "entry": 100.0,
                        "stop": 95.0,
                        "targets": [105.0, 110.0],
                        "order_type": "BUY_LIMIT",
                    }
                ]
            }
        },
    }

    written = append_signal_plan_ledger(
        client, parsed, ai, was_notified=False, expiry_hours=4
    )

    assert written == 1
    assert client.tables_called == ["signal_plan_ledger"]
    assert client.upsert_options == {
        "on_conflict": "signal_id",
        "ignore_duplicates": True,
    }
    row = client.inserted["signal_plan_ledger"][0]
    assert row["run_id"] == "run-append-only-123"
    assert row["entry_price"] == 100.0
    assert row["was_notified"] is False
    assert row["bid_at_signal"] is None
    assert row["ask_at_signal"] is None
    assert row["spread_at_signal"] is None
    assert row["regime_label"] == "POS_GEX"
    assert row["expires_at_ts_utc"] == "2026-12-12T14:00:00+00:00"


def test_expired_unfilled_calculates_missed_mfe():
    plan = _signal(expires_at_ts_utc="2026-12-12T10:15:00+00:00")
    bars = [
        _bar("2026-12-12T10:00:00+00:00", open_=102, high=103, low=101, close=102),
        _bar("2026-12-12T10:05:00+00:00", open_=103, high=108, low=101, close=107),
        _bar("2026-12-12T10:10:00+00:00", open_=107, high=112, low=101, close=111),
        # A later closed candle proves the pending order has expired. Its high
        # is intentionally excluded from the missed-MFE lifetime window.
        _bar("2026-12-12T10:20:00+00:00", open_=111, high=120, low=110, close=119),
    ]

    result = evaluate_plan(
        plan,
        bars,
        now=datetime(2026, 12, 12, 10, 25, tzinfo=UTC),
        horizon_seconds=4 * 3600,
    )

    assert result is not None
    assert result["status"] == "EXPIRED_UNFILLED"
    assert result["outcome_state"] == "EXPIRED_UNFILLED"
    assert result["entry_hit_at"] is None
    assert result["missed_mfe_r"] == pytest.approx(2.4)
    assert result["gross_r"] is None
    assert result["outcome_snapshot"]["pnl_basis"] == "NO_FILL_NO_PNL"


def test_bar_timestamp_boundary_excludes_prior_bars():
    plan = _signal()
    bars = [
        # This candle touched the BUY_LIMIT before signal creation; it cannot fill it.
        _bar("2026-12-12T09:55:00+00:00", open_=101, high=103, low=99, close=101),
        _bar("2026-12-12T10:00:00+00:00", open_=102, high=104, low=101, close=103),
        _bar("2026-12-12T10:05:00+00:00", open_=103, high=104, low=101, close=103),
    ]

    result = evaluate_plan(
        plan,
        bars,
        now=datetime(2026, 12, 12, 10, 10, tzinfo=UTC),
        horizon_seconds=4 * 3600,
    )

    assert result is not None
    assert result["status"] == "NOT_TRIGGERED"
    assert result["entry_hit_at"] is None


def test_gross_r_never_labeled_net_without_quote_fill():
    plan = _signal(
        expires_at_ts_utc="2026-12-12T11:00:00+00:00",
        spread_at_signal=None,
    )
    bars = [
        _bar("2026-12-12T10:00:00+00:00", open_=101, high=102, low=99, close=101),
        _bar("2026-12-12T10:05:00+00:00", open_=101, high=106, low=99, close=105),
    ]

    result = evaluate_plan(
        plan,
        bars,
        now=datetime(2026, 12, 12, 10, 15, tzinfo=UTC),
        horizon_seconds=4 * 3600,
    )

    assert result is not None
    assert result["status"] == "TP1"
    assert result["gross_r"] == pytest.approx(1.0)
    assert result["r_multiple"] == pytest.approx(1.0)
    assert "net_r" not in result
    assert result["outcome_snapshot"]["pnl_basis"] == "GROSS_PRICE_ONLY"
    assert result["outcome_snapshot"]["cost_adjusted"] is False
    assert result["outcome_snapshot"]["quote_fill_available"] is False


@pytest.mark.parametrize(
    "value",
    [float("nan"), float("inf"), float("-inf"), "NaN", "Infinity"],
)
def test_numeric_parsers_reject_non_finite_values(value):
    assert _journal_num(value) is None
    assert _outcome_num(value) is None


def test_repeated_signal_ledger_append_returns_zero_and_preserves_original_snapshot():
    client = _LedgerClient()
    parsed = {
        "observed_at": "2026-12-12T10:00:00+00:00",
        "symbol": "XAU/USD",
        "technical_context": {"symbol": "XAU/USD"},
    }
    ai = {
        "llm_run_id": "run-append-only-123",
        "trade_plan": {
            "execution_plan": {
                "pending_orders": [{
                    "route": "LONG_RECLAIM",
                    "side": "LONG",
                    "state": "PENDING",
                    "entry": 100.0,
                    "stop": 95.0,
                    "targets": [105.0, 110.0],
                    "order_type": "BUY_LIMIT",
                }]
            }
        },
    }

    first = append_signal_plan_ledger(client, parsed, ai, was_notified=False)
    original = client.inserted["signal_plan_ledger"][0]["signal_snapshot"]
    ai["trade_plan"]["execution_plan"]["pending_orders"][0]["entry"] = 100.5
    second = append_signal_plan_ledger(client, parsed, ai, was_notified=True)

    assert first == 1
    assert second == 1  # changed execution geometry represents a different signal
    assert len(client.inserted["signal_plan_ledger"]) == 2
    assert client.inserted["signal_plan_ledger"][0]["signal_snapshot"] == original
