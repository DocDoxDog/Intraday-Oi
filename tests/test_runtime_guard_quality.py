from src.runtime_guard import audit_runtime_payload


def test_runtime_guard_warns_when_ohlc_quality_degraded():
    payload = {
        "future_price": 100,
        "cfd_price": 99,
        "observed_at": "2026-12-04T12:00:00+00:00",
        "technical_context": {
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
    assert result["status"] == "PASS"
    assert "OHLC_DATA_QUALITY_DEGRADED" in result["warnings"]
    assert "OHLC_H1_DEGRADED" in result["warnings"]
