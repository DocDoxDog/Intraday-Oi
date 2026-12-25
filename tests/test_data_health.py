from src.data_health import build_data_health


def _parsed(*, spot_timestamp, news_status="NO_NEWS"):
    observed_at = "2026-12-25T12:00:00+00:00"
    return {
        "observed_at": observed_at,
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
                tf: [{"datetime": observed_at, "open": 1, "high": 2, "low": 1, "close": 2}]
                for tf in ("m5", "m15", "h1", "h4")
            }
        },
        "vol": 20.0,
        "raw_series": {
            "totals": {"open_interest_view_total": 1000},
            "gex": {"rows": [{"strike": 4300}], "net_gex": 10.0},
            "time_series": {
                "as_of": observed_at,
                "timeframes": {
                    tf: {
                        "status": "VALID",
                        "latest_event_time": observed_at,
                        "latest_final_time": observed_at,
                        "staleness_seconds": 0,
                    }
                    for tf in ("m5", "m15", "h1", "h4")
                },
            },
            "news_source_health": {
                "status": news_status,
                "checked_at_utc": observed_at,
                "sources_succeeded": 2 if news_status in {"HEALTHY", "NO_NEWS"} else 1,
                "sources_failed": 1 if news_status == "PARTIAL" else 0,
                "items_returned": 0,
            },
        },
    }


def _health(parsed, *, checked_at=None, max_age_seconds=900, history=None):
    return build_data_health(
        parsed,
        history=history,
        checked_at=checked_at or parsed["observed_at"],
        max_age_seconds=max_age_seconds,
    )


def test_spot_timestamp_mismatch_is_diagnostic_not_a_market_decision_veto():
    parsed = _parsed(spot_timestamp="2026-12-25T11:30:00+00:00")
    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert by_name["CFD"]["status"] == "STALE"
    assert by_name["BASIS"]["status"] == "STALE"
    assert by_name["FUTURES"]["status"] == "LIVE"
    assert by_name["OI"]["status"] == "LIVE"
    assert by_name["GEX"]["status"] == "LIVE"
    assert health["decision_source"] == "QuikStrike"
    assert health["decision_status"] == "HEALTHY"
    assert health["fail_closed"] is False
    assert health["execution_status"] == "WAIT_PRICE_REFERENCE"


def test_one_quikstrike_timestamp_is_shared_by_all_required_decision_fields():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    timestamps = {
        by_name[name]["observed_at"]
        for name in ("FUTURES", "OI", "GEX")
    }
    assert timestamps == {"2026-12-25T12:00:00+00:00"}
    assert {by_name[name]["source"] for name in ("FUTURES", "OI", "GEX")} == {"QuikStrike"}


def test_stale_quikstrike_snapshot_blocks_core_market_decision():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    health = _health(parsed, checked_at="2026-12-25T12:20:00+00:00")
    by_name = {row["name"]: row for row in health["checks"]}

    assert all(by_name[name]["status"] == "STALE" for name in ("FUTURES", "OI", "GEX"))
    assert health["decision_status"] == "STALE"
    assert health["fail_closed"] is True


def test_missing_quikstrike_gex_blocks_core_market_decision():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["raw_series"]["gex"] = {"rows": [], "net_gex": None}
    health = _health(parsed)

    assert health["decision_status"] == "INVALID"
    assert health["fail_closed"] is True
    assert "GEX" in health["missing"]


def test_missing_iv_is_supplemental_and_does_not_block_core_decision():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["vol"] = None
    health = _health(parsed)

    assert health["decision_status"] == "HEALTHY"
    assert health["fail_closed"] is False
    assert "IV" in health["missing"]


def test_successful_no_news_feed_is_not_marked_missing():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00", news_status="NO_NEWS")
    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert by_name["NEWS"]["status"] == "LIVE"
    assert by_name["TIME_SERIES"]["status"] == "LIVE"
    assert health["decision_status"] == "HEALTHY"


def test_partial_news_provider_health_is_visible_but_not_a_decision_veto():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00", news_status="PARTIAL")
    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert by_name["NEWS"]["status"] == "PARTIAL"
    assert health["overall"] == "PARTIAL"
    assert health["decision_status"] == "HEALTHY"
    assert health["fail_closed"] is False


def test_missing_spot_timestamp_is_diagnostic_and_blocks_only_execution_readiness():
    parsed = _parsed(spot_timestamp=None)
    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert by_name["CFD"]["status"] == "UNKNOWN"
    assert by_name["BASIS"]["status"] == "UNKNOWN"
    assert health["fail_closed"] is False
    assert health["decision_status"] == "HEALTHY"
    assert health["execution_status"] == "WAIT_PRICE_REFERENCE"


def test_explicit_stale_delivery_quality_remains_a_spot_diagnostic():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["delivery_price_snapshot"] = {
        "market_timestamp": "2026-12-25T11:59:55+00:00",
        "quality_status": "STALE",
    }
    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert by_name["CFD"]["status"] == "STALE"
    assert health["fail_closed"] is False
    assert health["decision_status"] == "HEALTHY"
    # Freshness of the last-mile spot quote is handled by the delivery gate;
    # this readiness field covers the Futures-to-CFD Basis transform only.
    assert health["execution_status"] == "READY"


def test_stale_basis_filter_blocks_execution_not_market_read():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["price_conversion"]["basis_filter"] = {"status": "STALE_FUTURES_HOLD"}
    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert by_name["BASIS"]["status"] == "STALE"
    assert health["fail_closed"] is False
    assert health["decision_status"] == "HEALTHY"
    assert health["execution_status"] == "WAIT_PRICE_REFERENCE"


def test_partial_news_feed_with_old_health_timestamp_is_marked_stale():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00", news_status="PARTIAL")
    parsed["raw_series"]["news_source_health"]["checked_at_utc"] = "2026-12-25T11:30:00+00:00"
    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert by_name["NEWS"]["status"] == "STALE"
    assert health["decision_status"] == "HEALTHY"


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
    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert by_name["TIME_SERIES"]["status"] == "STALE"
    assert health["decision_status"] == "HEALTHY"


def test_stale_h1_timeframe_is_context_only_and_not_a_decision_veto():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["raw_series"]["time_series"]["timeframes"]["h1"]["latest_final_time"] = "2026-12-25T08:00:00+00:00"
    parsed["raw_series"]["time_series"]["timeframes"]["h1"]["latest_event_time"] = "2026-12-25T08:00:00+00:00"
    parsed["raw_series"]["time_series"]["timeframes"]["h1"]["staleness_seconds"] = 14400
    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert by_name["TIMEFRAME_H1"]["status"] == "STALE"
    assert by_name["TIMEFRAME_M15"]["status"] == "LIVE"
    assert by_name["TIMEFRAME_H4"]["status"] == "LIVE"
    assert health["decision_status"] == "HEALTHY"
    assert health["fail_closed"] is False


def test_forming_timeframe_without_final_bar_is_partial_context_not_decision_block():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["raw_series"]["time_series"]["timeframes"]["h1"]["latest_final_time"] = None
    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert by_name["TIMEFRAME_H1"]["status"] == "PARTIAL"
    assert health["decision_status"] == "HEALTHY"
    assert health["fail_closed"] is False



def test_quikstrike_source_timestamp_overrides_scrape_capture_time():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "version": "quikstrike-heartbeat-v1",
        "captured_at": "2026-12-25T12:00:00+00:00",
        "timestamp_status": "VERIFIED",
        "source_timestamp": "2026-12-25T11:55:00+00:00",
        "selected_timestamp_field": "last_updated",
        "content_fingerprint": "abc123",
    }

    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert health["decision_status"] == "HEALTHY"
    assert {by_name[name]["observed_at"] for name in ("FUTURES", "OI", "GEX")} == {
        "2026-12-25T11:55:00+00:00"
    }
    assert by_name["FUTURES"]["age_seconds"] == 300.0
    assert health["freshness_anchor"]["timestamp"] == "2026-12-25T11:55:00+00:00"
    assert health["freshness_anchor"]["captured_at"] == "2026-12-25T12:00:00+00:00"
    assert health["freshness_anchor"]["timestamp_status"] == "VERIFIED"


def test_unverified_quikstrike_timestamp_fails_closed_without_using_capture_time():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "version": "quikstrike-heartbeat-v1",
        "captured_at": parsed["observed_at"],
        "timestamp_status": "UNVERIFIED",
        "source_timestamp": None,
        "content_fingerprint": "same-content",
    }

    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert all(by_name[name]["status"] == "UNKNOWN" for name in ("FUTURES", "OI", "GEX"))
    assert by_name["QUIKSTRIKE_HEARTBEAT"]["status"] == "UNKNOWN"
    assert health["decision_status"] == "PARTIAL"
    assert health["fail_closed"] is True
    assert health["freshness_anchor"]["timestamp"] is None
    assert health["freshness_anchor"]["captured_at"] == parsed["observed_at"]


def test_eod_trade_date_matches_latest_completed_cme_date_without_fabricating_timestamp():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["observed_at"] = "2026-12-25T18:00:00+00:00"  # 12:00 CT; Christmas full closure
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "version": "quikstrike-heartbeat-v1",
        "captured_at": parsed["observed_at"],
        "timestamp_status": "DATE_ONLY",
        "source_timestamp": None,
        "source_trade_date": "2026-12-24",
        "source_trade_date_field": "Trade Date",
        "data_cadence": "EOD_SETTLEMENT",
        "content_fingerprint": "daily-oi-1",
    }

    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert health["freshness_anchor"]["freshness_basis"] == "CME_EOD_TRADE_DATE"
    assert health["freshness_anchor"]["source_trade_date"] == "2026-12-24"
    assert health["freshness_anchor"]["expected_trade_date"] == "2026-12-24"
    assert health["freshness_anchor"]["timestamp"] is None
    assert by_name["QUIKSTRIKE_HEARTBEAT"]["status"] == "LIVE"
    assert all(by_name[name]["status"] == "LIVE" for name in ("FUTURES", "OI", "GEX", "IV"))
    assert health["decision_status"] == "HEALTHY"
    assert health["fail_closed"] is False


def test_eod_trade_date_from_prior_session_is_stale():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["observed_at"] = "2026-12-25T18:00:00+00:00"
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "timestamp_status": "DATE_ONLY", "source_timestamp": None,
        "source_trade_date": "2026-12-23", "data_cadence": "EOD_SETTLEMENT",
    }

    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert health["freshness_anchor"]["expected_trade_date"] == "2026-12-24"
    assert all(by_name[name]["status"] == "STALE" for name in ("FUTURES", "OI", "GEX"))
    assert health["decision_status"] == "STALE"
    assert health["fail_closed"] is True


def test_eod_trade_date_from_future_is_invalid():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["observed_at"] = "2026-12-25T18:00:00+00:00"
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "timestamp_status": "DATE_ONLY", "source_timestamp": None,
        "source_trade_date": "2026-12-26", "data_cadence": "EOD_SETTLEMENT",
    }

    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert all(by_name[name]["status"] == "INVALID" for name in ("FUTURES", "OI", "GEX"))
    assert health["decision_status"] == "INVALID"
    assert health["fail_closed"] is True


def test_eod_trade_date_calendar_skips_weekend_and_christmas_closure():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["observed_at"] = "2026-12-28T16:00:00+00:00"  # 10:00 CT Monday after Christmas
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "timestamp_status": "DATE_ONLY", "source_timestamp": None,
        "source_trade_date": "2026-12-24", "data_cadence": "EOD_SETTLEMENT",
    }

    health = _health(parsed)

    assert health["freshness_anchor"]["expected_trade_date"] == "2026-12-24"
    assert health["decision_status"] == "HEALTHY"
    assert health["fail_closed"] is False


def test_eod_trade_date_missing_still_fails_closed_and_never_uses_capture_time():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "captured_at": parsed["observed_at"],
        "timestamp_status": "MISSING",
        "source_timestamp": None,
        "source_trade_date": None,
        "data_cadence": "EOD_SETTLEMENT",
    }

    health = _health(parsed)

    assert health["decision_status"] == "PARTIAL"
    assert health["fail_closed"] is True
    assert health["freshness_anchor"]["timestamp"] is None
    assert health["freshness_anchor"]["source_trade_date"] is None
    assert health["freshness_anchor"]["freshness_basis"] == "SOURCE_TIMESTAMP_FALLBACK_NO_TRADE_DATE"


def test_quikstrike_source_timestamp_older_than_session_tolerance_is_stale():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "version": "quikstrike-heartbeat-v1",
        "captured_at": parsed["observed_at"],
        "timestamp_status": "VERIFIED",
        "source_timestamp": "2026-12-22T11:59:00+00:00",
    }

    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert all(by_name[name]["status"] == "STALE" for name in ("FUTURES", "OI", "GEX"))
    assert health["decision_status"] == "STALE"
    assert health["fail_closed"] is True


def test_unchanged_oi_fingerprint_is_reported_but_not_a_veto_with_fresh_source_time():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "version": "quikstrike-heartbeat-v1",
        "captured_at": parsed["observed_at"],
        "timestamp_status": "VERIFIED",
        "source_timestamp": "2026-12-25T11:55:00+00:00",
        "content_fingerprint": "identical-oi-payload",
    }
    history = {
        "hour_ago": {
            "captured_at": "2026-12-25T11:00:00+00:00",
            "raw_series": {
                "quikstrike_heartbeat": {
                    "captured_at": "2026-12-25T11:00:00+00:00",
                    "content_fingerprint": "identical-oi-payload",
                }
            },
        },
        "two_hours_ago": {
            "captured_at": "2026-12-25T10:00:00+00:00",
            "raw_series": {
                "quikstrike_heartbeat": {
                    "captured_at": "2026-12-25T10:00:00+00:00",
                    "content_fingerprint": "identical-oi-payload",
                }
            },
        },
    }

    health = _health(parsed, history=history)

    assert health["content_heartbeat"]["status"] == "UNCHANGED"
    assert health["content_heartbeat"]["previous_samples"] == 2
    assert health["content_heartbeat"]["unchanged_samples"] == 2
    assert health["content_heartbeat"]["unchanged_seconds"] == 7200.0
    assert health["decision_status"] == "HEALTHY"
    assert health["fail_closed"] is False


def test_changed_oi_fingerprint_is_visible_against_previous_snapshot():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "version": "quikstrike-heartbeat-v1",
        "captured_at": parsed["observed_at"],
        "timestamp_status": "VERIFIED",
        "source_timestamp": "2026-12-25T11:55:00+00:00",
        "content_fingerprint": "new-oi-payload",
    }
    history = {
        "hour_ago": {
            "captured_at": "2026-12-25T11:00:00+00:00",
            "raw_series": {"quikstrike_heartbeat": {"content_fingerprint": "old-oi-payload"}},
        }
    }

    health = _health(parsed, history=history)

    assert health["content_heartbeat"]["status"] == "CHANGED"
    assert health["content_heartbeat"]["unchanged_samples"] == 0
    assert health["decision_status"] == "HEALTHY"



def test_eod_trade_date_uses_trade_date_over_contract_settlement_date():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["observed_at"] = "2026-12-25T18:00:00+00:00"
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "timestamp_status": "DATE_ONLY",
        "source_timestamp": None,
        "source_trade_date": "2026-12-24",
        "source_trade_date_field": "Trade Date",
        "data_cadence": "EOD_SETTLEMENT",
    }

    health = _health(parsed)

    assert health["freshness_anchor"]["source_trade_date_field"] == "Trade Date"
    assert health["decision_status"] == "HEALTHY"


def test_same_day_eod_trade_date_becomes_current_after_publication_grace():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["observed_at"] = "2026-12-28T19:30:00+00:00"  # 13:30 CT; 60-minute grace elapsed
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "timestamp_status": "DATE_ONLY",
        "source_timestamp": None,
        "source_trade_date": "2026-12-28",
        "data_cadence": "EOD_SETTLEMENT",
    }

    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert health["freshness_anchor"]["expected_trade_date"] == "2026-12-28"
    assert by_name["QUIKSTRIKE_HEARTBEAT"]["status"] == "LIVE"
    assert health["decision_status"] == "HEALTHY"


def test_before_same_day_eod_publication_grace_previous_business_date_is_expected():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["observed_at"] = "2026-12-28T19:29:00+00:00"  # 13:29 CT; grace not elapsed
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "timestamp_status": "DATE_ONLY",
        "source_timestamp": None,
        "source_trade_date": "2026-12-24",
        "data_cadence": "EOD_SETTLEMENT",
    }

    health = _health(parsed)

    assert health["freshness_anchor"]["expected_trade_date"] == "2026-12-24"
    assert health["decision_status"] == "HEALTHY"


def test_matching_eod_date_does_not_override_missing_required_gex():
    parsed = _parsed(spot_timestamp="2026-12-25T11:59:55+00:00")
    parsed["observed_at"] = "2026-12-28T19:30:00+00:00"
    parsed["raw_series"]["gex"] = {"rows": [], "net_gex": None}
    parsed["raw_series"]["quikstrike_heartbeat"] = {
        "timestamp_status": "DATE_ONLY",
        "source_timestamp": None,
        "source_trade_date": "2026-12-28",
        "data_cadence": "EOD_SETTLEMENT",
    }

    health = _health(parsed)
    by_name = {row["name"]: row for row in health["checks"]}

    assert by_name["QUIKSTRIKE_HEARTBEAT"]["status"] == "LIVE"
    assert by_name["FUTURES"]["status"] == "LIVE"
    assert by_name["OI"]["status"] == "LIVE"
    assert by_name["GEX"]["status"] == "MISSING"
    assert health["decision_status"] == "INVALID"
    assert health["fail_closed"] is True
