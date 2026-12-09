from __future__ import annotations

from src.oi_sd_memory import _compute_levels
from src.tv_chart import _price_window, _sync_live_candle


def _parsed(bias: str, live: float = 3780.0) -> dict:
    return {
        "cfd_price": live,
        "basis_diff": 20.0,
        "raw_series": {
            "strike_rows": [
                {"strike": 3770.0, "oiCall": 100, "oiPut": 120},
                {"strike": 3780.0, "oiCall": 140, "oiPut": 110},
                {"strike": 3790.0, "oiCall": 110, "oiPut": 130},
                {"strike": 3800.0, "oiCall": 90, "oiPut": 100},
            ],
            "market_state": {"decision": {"structural_bias": bias}},
        },
    }


def test_live_candle_is_anchored_to_cfd():
    candles = [{"open": 3775.0, "high": 3784.0, "low": 3772.0, "close": 3783.5}]
    _sync_live_candle(candles, 3780.02)
    assert candles[-1]["close"] == 3780.02
    assert candles[-1]["high"] == 3784.0
    assert candles[-1]["low"] == 3772.0


def test_live_candle_expands_high_low_when_live_breaks_envelope():
    candles = [{"open": 3775.0, "high": 3778.0, "low": 3772.0, "close": 3777.0}]
    _sync_live_candle(candles, 3780.02)
    assert candles[-1]["close"] == 3780.02
    assert candles[-1]["high"] == 3780.02


def test_bullish_oi_1sd_is_wider_above_live():
    levels = _compute_levels(_parsed("BULLISH"))
    assert levels is not None
    assert levels["+1SD"] - 3780.0 > 3780.0 - levels["-1SD"]


def test_bearish_oi_1sd_is_wider_below_live():
    levels = _compute_levels(_parsed("BEARISH"))
    assert levels is not None
    assert 3780.0 - levels["-1SD"] > levels["+1SD"] - 3780.0


def test_sideways_oi_1sd_is_symmetric():
    levels = _compute_levels(_parsed("SIDEWAYS"))
    assert levels is not None
    assert abs((levels["+1SD"] - 3780.0) - (3780.0 - levels["-1SD"])) < 1e-9


def test_m15_viewport_is_at_least_155_and_bullish_is_top_heavy():
    low, high = _price_window(
        [{"low": 3778.0, "high": 3782.0}],
        3780.0,
        20.0,
        [],
        timeframe="m15",
        direction="BULLISH",
        down_1sd=3766.0,
        up_1sd=3794.0,
    )
    assert high - low >= 155.0
    assert high - 3780.0 > 3780.0 - low
