from src.main import _sync_live_candles


def _parsed(*, quality="FRESH", quote_time="2026-12-09T23:29:00Z", observed="2026-12-09T23:30:00Z"):
    return {
        "cfd_price": 9999.0,
        "observed_at": observed,
        "delivery_price_snapshot": {
            "price": 3805.0,
            "market_timestamp": quote_time,
            "received_at": observed,
            "quality_status": quality,
        },
        "technical_context": {
            "ohlcv": {
                "m15": [{
                    "datetime": "2026-12-09T23:15:00Z",
                    "open": 3800.0, "high": 3802.0, "low": 3798.0, "close": 3801.0,
                }]
            }
        },
        "raw_series": {},
    }


def test_stale_spot_reference_never_rewrites_historical_candle():
    parsed = _parsed(quality="STALE")
    _sync_live_candles(parsed)
    candle = parsed["technical_context"]["ohlcv"]["m15"][-1]
    assert candle == {
        "datetime": "2026-12-09T23:15:00Z",
        "open": 3800.0, "high": 3802.0, "low": 3798.0, "close": 3801.0,
    }


def test_fresh_quote_during_closed_session_never_rewrites_candle():
    parsed = _parsed(
        quote_time="2026-12-09T22:30:00Z",
        observed="2026-12-09T22:31:00Z",
    )
    parsed["technical_context"]["ohlcv"]["m15"][-1]["datetime"] = "2026-12-09T22:15:00Z"
    _sync_live_candles(parsed)
    candle = parsed["technical_context"]["ohlcv"]["m15"][-1]
    assert candle["close"] == 3801.0
    assert candle["high"] == 3802.0
    assert candle["low"] == 3798.0


def test_fresh_quote_updates_only_the_matching_open_m15_bar():
    parsed = _parsed()
    _sync_live_candles(parsed)
    candle = parsed["technical_context"]["ohlcv"]["m15"][-1]
    assert candle["close"] == 3805.0
    assert candle["high"] == 3805.0
    assert candle["low"] == 3798.0
