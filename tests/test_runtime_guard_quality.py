from src.runtime_guard import audit_runtime_payload


def test_runtime_guard_blocks_degraded_twelve_data_ohlc():
    payload = {
        "future_price": 100,
        "market_price": 99,
        "spot_price": 99,
        "price_source": "twelve_data",
        "price_timestamp": "2026-12-04T12:00:00+00:00",
        "price_source_status": {"status": "LIVE", "source": "twelve_data"},
        "cfd_price": 99,
        "observed_at": "2026-12-04T12:00:00+00:00",
        "technical_context": {
            "ohlcv": {"m5": [{"datetime": "2026-12-04T12:00:00+00:00", "open": 98, "high": 100, "low": 97, "close": 99}]},
            "data_quality": {
                "status": "DEGRADED",
                "timeframes": {
                    "h1": {"status": "DEGRADED"},
                },
            }
        },
        "raw_series": {
            "market_state": {},
            "news_state": {"as_of": "2026-12-04T12:00:00+00:00"},
        },
        "news_context": [{"headline": "x"}],
    }
    result = audit_runtime_payload(
        payload,
        now=__import__("datetime").datetime(2026, 12, 4, 12, 1, tzinfo=__import__("datetime").timezone.utc),
    )
    assert result["status"] == "BLOCKED"
    assert "TWELVEDATA_OHLC_DEGRADED" in result["issues"]
