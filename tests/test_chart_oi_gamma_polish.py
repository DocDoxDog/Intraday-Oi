from datetime import datetime, timezone
from pathlib import Path

from src.gamma_chart import _trim_full_rows
from src.oi_sd_memory import OISDLockStore
from src.tv_chart import _extract_candles
from src.volatility_profile_chart import _cfd_ohlcv


def _rows():
    return [
        {"datetime": "2026-12-08T20:00:00+00:00", "open": 3780, "high": 3781, "low": 3779, "close": 3780},
        # 04:00 ICT daily maintenance break
        {"datetime": "2026-12-09T04:15:00+07:00", "open": 3780, "high": 3780.1, "low": 3780.0, "close": 3780.05},
        # H1 synthetic 0.10-point bar outside the break
        {"datetime": "2026-12-09T07:00:00+07:00", "open": 3781, "high": 3781.10, "low": 3781.00, "close": 3781.05},
        {"datetime": "2026-12-09T08:00:00+07:00", "open": 3781, "high": 3784, "low": 3780, "close": 3783},
    ]


def test_cfd_ohlcv_filters_closed_and_h1_synthetic_before_slice():
    parsed = {"technical_context": {"ohlcv": {"h1": _rows()}}}
    out = _cfd_ohlcv(parsed, "h1", limit=115)
    assert len(out) == 2
    assert all(row["high"] - row["low"] >= 0.25 for row in out)


def test_tv_chart_filters_same_market_closed_artifacts():
    parsed = {"technical_context": {"ohlcv": {"h1": _rows()}}}
    out = _extract_candles(parsed, "h1", 115)
    assert len(out) == 2
    assert out[-1]["close"] == 3783


def test_directional_oi_sd_lock_has_asymmetric_bounds(tmp_path: Path):
    parsed = {
        "contract": "GC (0.30 DTE)",
        "observed_at": "2026-12-09T11:00:00+00:00",
        "basis_diff": 0,
        "cfd_price": 3780,
        "raw_series": {
            "market_state": {"decision": {"structural_bias": "BULLISH"}},
            "strike_rows": [
                {"strike": 3760, "oiCall": 100, "oiPut": 100},
                {"strike": 3770, "oiCall": 100, "oiPut": 100},
                {"strike": 3780, "oiCall": 100, "oiPut": 100},
                {"strike": 3790, "oiCall": 100, "oiPut": 100},
                {"strike": 3800, "oiCall": 100, "oiPut": 100},
            ],
        },
    }
    store = OISDLockStore(tmp_path / "oi_sd.json")
    lock = store.build(parsed, force_refresh=True)
    assert lock is not None
    assert lock["expected_range_upper"] > lock["expected_range_lower"]
    assert lock["direction"] == "BULLISH"


def test_full_gamma_rows_keep_local_range_and_strong_far_gex():
    rows = [
        {"strike": 3500, "A": 900_000},
        {"strike": 3700, "A": 100_000},
        {"strike": 3780, "A": 100_000},
        {"strike": 3900, "A": 1_100_000},
    ]
    columns = [{"code": "A"}]
    context = {"future_price": 3800, "cfd_price": 3780}
    kept = _trim_full_rows(rows, columns, context)
    assert rows[0] not in kept
    assert rows[1] in kept
    assert rows[2] in kept
    assert rows[3] in kept
