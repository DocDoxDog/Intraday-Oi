from src.live_price_refresh import refresh_delivery_price


def _parsed():
    candles = []
    for i in range(30):
        close = 3800 + (i % 3) * 0.2
        candles.append({
            "open": close - 0.1, "high": close + 0.4,
            "low": close - 0.4, "close": close,
        })
    return {
        "cfd_price": 3800.0,
        "technical_context": {"ohlcv": {"m15": candles}},
        "raw_series": {},
    }


def _ai():
    return {"trade_plan": {
        "status": "READY",
        "execution_plan": {
            "status": "READY",
            "pending_orders": [{"side": "LONG", "entry": 3801}],
            "routes": [{"side": "LONG"}],
        },
    }}


def test_refresh_updates_current_price_and_timestamp():
    parsed, ai = _parsed(), _ai()
    result = refresh_delivery_price(
        parsed, ai,
        fetcher=lambda **kwargs: {
            "spot_price": 3800.4, "timestamp": "2026-12-11T10:00:00+00:00",
            "age_seconds": 5, "source": "twelve_data",
        },
    )
    assert result["status"] == "REFRESHED"
    assert parsed["cfd_price"] == 3800.4
    assert parsed["price_conversion"]["source_timestamp"].startswith("2026-12-11")
    assert len(ai["trade_plan"]["execution_plan"]["pending_orders"]) == 1


def test_large_price_move_invalidates_only_new_entries():
    parsed, ai = _parsed(), _ai()
    result = refresh_delivery_price(
        parsed, ai,
        fetcher=lambda **kwargs: {
            "spot_price": 3810.0, "timestamp": "2026-12-11T10:00:00+00:00",
            "age_seconds": 3, "source": "twelve_data",
        },
    )
    assert result["status"] == "PRICE_MOVED"
    assert result["new_entries_allowed"] is False
    assert ai["trade_plan"]["execution_plan"]["pending_orders"] == []
    assert ai["trade_plan"]["execution_plan"]["skip_reason"] == "PRICE_MOVED_AFTER_ANALYSIS"


def test_failed_price_refresh_blocks_new_entries():
    parsed, ai = _parsed(), _ai()
    result = refresh_delivery_price(parsed, ai, fetcher=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("offline")))
    assert result["status"] == "FAILED"
    assert ai["trade_plan"]["execution_plan"]["pending_orders"] == []
