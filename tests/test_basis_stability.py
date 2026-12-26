"""Regression tests for same-day Futures-Spot basis stability."""
from datetime import datetime, timezone

import pytest

from src.twelve_data import stabilize_basis, enrich_with_basis


def _row(ts: int, future: float, spot: float) -> dict:
    return {
        "captured_at": datetime.fromtimestamp(ts, timezone.utc).isoformat(),
        "future_price": future,
        "spot_price": spot,
        "basis_diff": future - spot,
        "used_basis": future - spot,
    }


def test_stale_futures_at_session_open_does_not_move_basis():
    base = 1794880000
    history = [
        _row(base + i * 1800, 3870.0 + i, 3865.0 + i)
        for i in range(8)
    ]
    out = stabilize_basis(
        60.0,
        history,
        future_price=history[-1]["future_price"],
        now=datetime.fromtimestamp(base + 8 * 1800, timezone.utc),
    )
    assert out["status"] == "STALE_FUTURES_HOLD"
    assert out["stale_futures"] is True
    assert abs(out["used_basis"]) <= 5.5


def test_daily_basis_cap_stops_five_to_ten_dollar_intraday_jump():
    base = 1794900000
    history = [
        _row(base + i * 900, 4000.0 + i, 3995.0 + i)
        for i in range(8)
    ]
    out = stabilize_basis(
        40.0,
        history,
        future_price=4040.0,
        now=datetime.fromtimestamp(base + 8 * 900, timezone.utc),
    )
    assert 5.0 <= out["daily_cap"] <= 10.0
    assert abs(out["daily_drift"]) <= out["daily_cap"] + 1e-9
    assert abs(out["used_basis"] - out["daily_anchor"]) <= out["daily_cap"] + 1e-9


def test_persistent_shift_is_flagged_not_reanchored_within_same_day():
    base = 1794000000
    history = [
        _row(base + i * 1800, 4000.0 + i, 3995.0 + i)
        for i in range(8)
    ]
    out = None
    for k in range(5):
        future = 4020.0 + k * 0.2
        spot = 3990.0 + k * 0.2
        now = datetime.fromtimestamp(base + (10 + k) * 1800, timezone.utc)
        out = stabilize_basis(
            future - spot,
            history,
            future_price=future,
            now=now,
        )
        history.append(_row(int(now.timestamp()), future, spot))
    assert out is not None
    assert out["reanchored"] is False
    assert out["daily_cap"] <= 10.0


def test_enrich_keeps_cfd_consistent_with_locked_basis():
    parsed = {
        "future_price": 100.0,
        "raw_series": {
            "strike_rows": [{"strike": 110.0, "oiCall": 10, "oiPut": 20}],
            "expected_ranges": [],
            "delta_markers": [],
        },
    }
    out = enrich_with_basis(
        parsed,
        {
            "spot_price": 94.0,
            "symbol": "XAU/USD",
            "timestamp": "2026-12-07T10:00:00+00:00",
            "age_seconds": 1.0,
        },
        basis_history=[{"basis_diff": 5.0, "used_basis": 5.0}] * 6,
    )
    assert out["market_price"] == pytest.approx(94.0)
    assert out["spot_price"] == pytest.approx(94.0)
    assert out["cfd_price"] == pytest.approx(94.0)
    assert out["basis_diff"] is None
    assert out["price_conversion"]["basis_aligned"] is False
    assert "strike_cfd" not in out["raw_series"]["strike_rows"][0]
