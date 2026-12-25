from src.data_health import build_data_health


def _parsed(*, spot_timestamp, news_status="NO_NEWS"):
    now = "2026-12-25T12:00:00+00:00"
    return {
        "observed_at": now,
        "future_price": 4300.0,
        "cfd_price": 4295.0,
        "basis_diff": 5.0,
        "spot_price": 4295.0,
        "price_conversion": {
            "source_timestamp": spot_timestamp,
            "source": {"timestamp": spot_timestamp},
        },
        "technical_context": {
            "ohlcv": {
                tf: [{"datetime": now, "open": 1, "high": 2, "low": 1, "close": 2}]
                for tf in ("m5", "m15", "h1", "h4")
            }
        },
        "vol": 20.0,
        "raw_series": {
            "totals": {"open_interest_view_total": 1000},
            "gex": {"rows": [{"strike": 4300}], "net_gex": 10.0},
            "time_series": {
                "as_of": now,
                "timeframes": {
                    tf: {
                        "status": "VALID",
                        "latest_event_time": now,
                        "latest_final_time": now,
                        "staleness_seconds": 0,
                    }
                    for tf in ("m5", "m15", "h1", "h4")
                },
            },
            "news_source_health": {
                "status": news_status,
                "checked_at_utc": now,
                "sources_succeeded": 2 if news_status in {"HEALTHY", "NO_NEWS"} else 1,
                "sources_failed": 1 if news_status == "PARTIAL" else 0,
                "items_returned": 0,
            },
        },
    }


def test_cfd_and_basis_use_spot_source_timestamp_not_heartbeat_timestamp():
    parsed = _parsed(spot_timestamp="2026-12-25T11:30:00+00:00")
    health = build_data_health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}
    assert by_name["CFD"]["status"] == "STALE"
    assert by_name["BASIS"]["status"] == "STALE"
    assert by_name["FUTURES"]["status"] == "LIVE"
    assert health["fail_closed"] is True
    assert health["decision_status"] == "STALE"


def test_successful_no_news_feed_is_not_marked_missing():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00", news_status="NO_NEWS")
    health = build_data_health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}
    assert by_name["NEWS"]["status"] == "LIVE"
    assert by_name["TIME_SERIES"]["status"] == "LIVE"
    assert health["decision_status"] == "HEALTHY"


def test_partial_news_provider_health_is_visible_in_data_health():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00", news_status="PARTIAL")
    health = build_data_health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}
    assert by_name["NEWS"]["status"] == "PARTIAL"
    assert health["overall"] == "PARTIAL"
    assert health["decision_status"] == "HEALTHY"


def test_missing_spot_source_timestamp_is_unknown_and_fail_closed():
    parsed = _parsed(spot_timestamp=None)
    health = build_data_health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}
    assert by_name["CFD"]["status"] == "UNKNOWN"
    assert by_name["BASIS"]["status"] == "UNKNOWN"
    assert health["fail_closed"] is True
    assert health["decision_status"] == "PARTIAL"


def test_explicit_stale_delivery_quality_overrides_a_recent_timestamp():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["delivery_price_snapshot"] = {
        "market_timestamp": "2026-12-25T11:59:55+00:00",
        "quality_status": "STALE",
    }
    health = build_data_health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}
    assert by_name["CFD"]["status"] == "STALE"
    assert health["fail_closed"] is True


def test_stale_futures_basis_hold_is_not_reported_live():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["price_conversion"]["basis_filter"] = {"status": "STALE_FUTURES_HOLD"}
    health = build_data_health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}
    assert by_name["BASIS"]["status"] == "STALE"
    assert health["fail_closed"] is True


def test_partial_news_feed_with_stale_health_timestamp_is_marked_stale():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00", news_status="PARTIAL")
    parsed["raw_series"]["news_source_health"]["checked_at_utc"] = "2026-12-25T11:30:00+00:00"
    health = build_data_health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}
    assert by_name["NEWS"]["status"] == "STALE"


def test_time_series_uses_real_latest_bar_time_not_build_time():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["raw_series"]["time_series"] = {
        "as_of": "2026-12-25T12:00:00+00:00",
        "timeframes": {
            "m15": {
                "status": "VALID",
                "latest_event_time": "2026-12-25T11:30:00+00:00",
                "latest_final_time": "2026-12-25T11:30:00+00:00",
            }
        },
    }
    health = build_data_health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}
    assert by_name["TIME_SERIES"]["status"] == "STALE"


def test_stale_h1_timeframe_is_not_hidden_by_fresh_m1_or_m15():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    now = "2026-12-25T12:00:00+00:00"
    parsed["raw_series"]["time_series"]["timeframes"]["h1"]["latest_final_time"] = "2026-12-25T08:00:00+00:00"
    parsed["raw_series"]["time_series"]["timeframes"]["h1"]["latest_event_time"] = "2026-12-25T08:00:00+00:00"
    parsed["raw_series"]["time_series"]["timeframes"]["h1"]["staleness_seconds"] = 14400
    health = build_data_health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}
    assert by_name["TIMEFRAME_H1"]["status"] == "STALE"
    assert by_name["TIMEFRAME_M15"]["status"] == "LIVE"
    assert by_name["TIMEFRAME_H4"]["status"] == "LIVE"
    assert health["decision_status"] == "STALE"


def test_forming_timeframe_without_final_bar_is_partial_not_live():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["raw_series"]["time_series"]["timeframes"]["h1"]["latest_final_time"] = None
    health = build_data_health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}
    assert by_name["TIMEFRAME_H1"]["status"] == "PARTIAL"
    assert health["decision_status"] == "PARTIAL"
