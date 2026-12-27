from datetime import datetime, timezone
import json

import src.cftc_cot as cot


def test_build_cot_state_computes_weekly_positioning_and_caches(tmp_path, monkeypatch):
    calls = []
    rows = [
        {
            "report_date_as_yyyy_mm_dd": "2026-12-08T00:00:00.000",
            "open_interest_all": "500000",
            "m_money_positions_long_all": "2000",
            "m_money_positions_short_all": "1500",
            "swap_positions_long_all": "1200",
            "swap__positions_short_all": "800",
            "prod_merc_positions_long": "900",
            "prod_merc_positions_short": "1100",
        },
        {
            "report_date_as_yyyy_mm_dd": "2026-12-01T00:00:00.000",
            "open_interest_all": "490000",
            "m_money_positions_long_all": "1800",
            "m_money_positions_short_all": "1600",
            "swap_positions_long_all": "1000",
            "swap__positions_short_all": "900",
            "prod_merc_positions_long": "850",
            "prod_merc_positions_short": "1050",
        },
        {
            "report_date_as_yyyy_mm_dd": "2026-11-24T00:00:00.000",
            "open_interest_all": "480000",
            "m_money_positions_long_all": "1600",
            "m_money_positions_short_all": "1700",
            "swap_positions_long_all": "900",
            "swap__positions_short_all": "1000",
            "prod_merc_positions_long": "800",
            "prod_merc_positions_short": "1000",
        },
    ]

    def fake_fetch(**kwargs):
        calls.append(kwargs)
        return rows

    monkeypatch.setattr(cot, "fetch_cot_rows", fake_fetch)
    cache = tmp_path / "cot_state.json"
    now = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
    first = cot.build_cot_state(now=now, cache_path=cache)
    second = cot.build_cot_state(now=now, cache_path=cache)

    assert first["status"] == "OK"
    assert first["managed_money_net"] == 500
    assert first["managed_money_net_change"] == 300
    assert first["swap_dealer_net"] == 400
    assert first["producer_merchant_net"] == -200
    assert first["report_age_days"] == 3.5
    assert first["history_points"] == 3
    assert first["history_complete_52w"] is False
    assert first["managed_money_net_percentile_52w"] is None
    assert first["managed_money_net_percentile_available_history"] == 100.0
    assert second["cache_status"] == "HIT"
    assert len(calls) == 1


def test_cot_failure_is_fail_open_and_does_not_create_position_signal(tmp_path, monkeypatch):
    def broken(**kwargs):
        raise cot.CFTCError("CFTC_COT_HTTP_503")

    monkeypatch.setattr(cot, "fetch_cot_rows", broken)
    result = cot.build_cot_state(
        now=datetime(2026, 12, 11, tzinfo=timezone.utc),
        cache_path=tmp_path / "missing.json",
    )
    assert result["status"] == "UNAVAILABLE"
    assert result["error"] == "CFTCError"


def test_fetch_cot_rows_uses_official_combined_gold_dataset_fields():
    class Response:
        def raise_for_status(self): pass
        def json(self):
            return [{"contract_market_name": "GOLD - COMMODITY EXCHANGE INC."}]

    class Session:
        def __init__(self): self.call = None
        def get(self, url, **kwargs):
            self.call = (url, kwargs)
            return Response()

    session = Session()
    rows = cot.fetch_cot_rows(session=session, limit=52)
    url, kwargs = session.call
    assert url == "https://publicreporting.cftc.gov/resource/kh3c-gbw2.json"
    assert kwargs["params"]["$limit"] == "52"
    assert kwargs["params"]["$where"] == "contract_market_name = 'GOLD - COMMODITY EXCHANGE INC.'"
    assert kwargs["params"]["$where"] == "contract_market_name = 'GOLD - COMMODITY EXCHANGE INC.'"
    assert "m_money_positions_long_all" in kwargs["params"]["$select"]
    assert "m_money_positions_short_all" in kwargs["params"]["$select"]
    assert rows[0]["contract_market_name"].startswith("GOLD")


def test_cot_52_week_statistics_require_52_observations(tmp_path, monkeypatch):
    from datetime import timedelta
    rows = []
    for i in range(52):
        day = datetime(2025, 12, 9, tzinfo=timezone.utc) + timedelta(weeks=i)
        rows.append({
            "report_date_as_yyyy_mm_dd": day.isoformat(),
            "open_interest_all": "500000",
            "m_money_positions_long_all": str(2000 + i),
            "m_money_positions_short_all": "1500",
            "swap_positions_long_all": "1200",
            "swap__positions_short_all": "800",
            "prod_merc_positions_long": "900",
            "prod_merc_positions_short": "1100",
        })
    monkeypatch.setattr(cot, "fetch_cot_rows", lambda **kwargs: rows)
    result = cot.build_cot_state(
        now=datetime(2026, 12, 11, tzinfo=timezone.utc),
        cache_path=tmp_path / "cot.json",
    )
    assert result["history_points"] == 52
    assert result["history_complete_52w"] is True
    assert result["managed_money_net_percentile_52w"] is not None
    assert result["managed_money_net_zscore_52w"] is not None


def test_cot_refresh_failure_retains_verified_cache_but_marks_retrieval_degraded(tmp_path, monkeypatch):
    rows = [{
        "report_date_as_yyyy_mm_dd": "2026-12-08T00:00:00.000",
        "open_interest_all": "500000",
        "m_money_positions_long_all": "2000",
        "m_money_positions_short_all": "1500",
        "swap_positions_long_all": "1200",
        "swap__positions_short_all": "800",
        "prod_merc_positions_long": "900",
        "prod_merc_positions_short": "1100",
    }]
    cache = tmp_path / "cot_state.json"
    first_time = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(cot, "fetch_cot_rows", lambda **kwargs: rows)
    first = cot.build_cot_state(now=first_time, cache_path=cache)

    def unavailable(**kwargs):
        raise cot.CFTCError("CFTC_COT_HTTP_503")

    monkeypatch.setattr(cot, "fetch_cot_rows", unavailable)
    fallback = cot.build_cot_state(
        now=datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
        cache_path=cache,
    )

    assert first["refresh_status"] == "SUCCESS"
    assert fallback["status"] == "OK"  # The weekly report itself is still within its age window.
    assert fallback["refresh_status"] == "FAILED"
    assert fallback["cache_status"] == "STALE_FALLBACK"
    assert fallback["cache_age_hours"] == 24.0
    assert fallback["managed_money_net"] == 500.0
    assert fallback["as_of"] == "2026-12-08T00:00:00+00:00"
    assert fallback["refresh_error"] == "CFTC_COT_HTTP_503"
    assert "refresh_status" in " ".join(fallback["limitations"])


def test_cot_refresh_failure_preserves_stale_label_for_old_report(tmp_path, monkeypatch):
    rows = [{
        "report_date_as_yyyy_mm_dd": "2026-12-01T00:00:00.000",
        "open_interest_all": "500000",
        "m_money_positions_long_all": "2000",
        "m_money_positions_short_all": "1500",
        "swap_positions_long_all": "1200",
        "swap__positions_short_all": "800",
        "prod_merc_positions_long": "900",
        "prod_merc_positions_short": "1100",
    }]
    cache = tmp_path / "cot_state.json"
    monkeypatch.setattr(cot, "fetch_cot_rows", lambda **kwargs: rows)
    cot.build_cot_state(
        now=datetime(2026, 12, 3, 12, tzinfo=timezone.utc),
        cache_path=cache,
    )

    monkeypatch.setattr(
        cot,
        "fetch_cot_rows",
        lambda **kwargs: (_ for _ in ()).throw(cot.CFTCError("CFTC_COT_HTTP_503")),
    )
    result = cot.build_cot_state(
        now=datetime(2026, 12, 20, 12, tzinfo=timezone.utc),
        cache_path=cache,
    )

    assert result["status"] == "STALE"
    assert result["cache_status"] == "STALE_FALLBACK"
    assert result["refresh_status"] == "FAILED"
    assert result["report_age_days"] == 19.5


def test_cot_cache_rejects_non_finite_position_values(tmp_path, monkeypatch):
    cache = tmp_path / "cot_state.json"
    cache.write_text(
        json.dumps({
            "version": "cftc-cot-v1",
            "source": "CFTC_DISAGGREGATED_COMBINED",
            "market": "COMEX Gold",
            "as_of": "2026-12-08T00:00:00+00:00",
            "fetched_at": "2026-12-11T12:00:00+00:00",
            "managed_money_long": 2000,
            "managed_money_short": 1500,
            "managed_money_net": "NaN",
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        cot,
        "fetch_cot_rows",
        lambda **kwargs: (_ for _ in ()).throw(cot.CFTCError("CFTC_COT_HTTP_503")),
    )
    result = cot.build_cot_state(
        now=datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
        cache_path=cache,
    )
    assert result["status"] == "UNAVAILABLE"
    assert result["cache_status"] == "MISS"
    assert result["refresh_status"] == "FAILED"


def test_cot_missing_swap_or_producer_legs_remain_unknown_not_zero(tmp_path, monkeypatch):
    rows = [{
        "report_date_as_yyyy_mm_dd": "2026-12-08T00:00:00.000",
        "open_interest_all": "500000",
        "m_money_positions_long_all": "2000",
        "m_money_positions_short_all": "1500",
        "swap_positions_long_all": None,
        "swap__positions_short_all": "800",
        "prod_merc_positions_long": "900",
        "prod_merc_positions_short": None,
    }]
    monkeypatch.setattr(cot, "fetch_cot_rows", lambda **kwargs: rows)
    result = cot.build_cot_state(
        now=datetime(2026, 12, 11, tzinfo=timezone.utc),
        cache_path=tmp_path / "cot.json",
    )
    assert result["status"] == "OK"
    assert result["swap_dealer_net"] is None
    assert result["producer_merchant_net"] is None


def test_cot_cache_hit_recomputes_report_age_and_does_not_claim_refresh(tmp_path, monkeypatch):
    rows = [{
        "report_date_as_yyyy_mm_dd": "2026-12-01T00:00:00.000",
        "open_interest_all": "500000",
        "m_money_positions_long_all": "2000",
        "m_money_positions_short_all": "1500",
        "swap_positions_long_all": "1200",
        "swap__positions_short_all": "800",
        "prod_merc_positions_long": "900",
        "prod_merc_positions_short": "1100",
    }]
    cache = tmp_path / "cot.json"
    monkeypatch.setattr(cot, "fetch_cot_rows", lambda **kwargs: rows)
    cot.build_cot_state(
        now=datetime(2026, 12, 3, tzinfo=timezone.utc),
        cache_path=cache,
    )
    monkeypatch.setattr(
        cot,
        "fetch_cot_rows",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("cache hit should not refresh")),
    )
    result = cot.build_cot_state(
        now=datetime(2026, 12, 3, 4, tzinfo=timezone.utc),
        cache_path=cache,
    )
    assert result["status"] == "OK"
    assert result["report_age_days"] == 2.2
    assert result["cache_status"] == "HIT"
    assert result["refresh_status"] == "NOT_ATTEMPTED"


def test_cot_cache_rejects_inconsistent_managed_money_net(tmp_path, monkeypatch):
    cache = tmp_path / "cot_state.json"
    cache.write_text(
        json.dumps({
            "version": "cftc-cot-v1",
            "source": "CFTC_DISAGGREGATED_COMBINED",
            "market": "COMEX Gold",
            "as_of": "2026-12-08T00:00:00+00:00",
            "fetched_at": "2026-12-11T12:00:00+00:00",
            "managed_money_long": 2000,
            "managed_money_short": 1500,
            "managed_money_net": 9000,
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        cot,
        "fetch_cot_rows",
        lambda **kwargs: (_ for _ in ()).throw(cot.CFTCError("CFTC_COT_HTTP_503")),
    )
    result = cot.build_cot_state(
        now=datetime(2026, 12, 12, 12, tzinfo=timezone.utc),
        cache_path=cache,
    )
    assert result["status"] == "UNAVAILABLE"
    assert result["cache_status"] == "MISS"


def test_cot_rows_with_future_report_dates_are_not_accepted(tmp_path, monkeypatch):
    rows = [{
        "report_date_as_yyyy_mm_dd": "2026-12-20T00:00:00+00:00",
        "open_interest_all": "500000",
        "m_money_positions_long_all": "2000",
        "m_money_positions_short_all": "1500",
    }]
    monkeypatch.setattr(cot, "fetch_cot_rows", lambda **kwargs: rows)
    result = cot.build_cot_state(
        now=datetime(2026, 12, 11, tzinfo=timezone.utc),
        cache_path=tmp_path / "cot.json",
    )
    assert result["status"] == "UNAVAILABLE"
    assert result["reason"] == "NO_VALID_GOLD_ROWS"


def test_cot_fallback_keeps_verified_report_when_cache_timestamp_is_missing(tmp_path, monkeypatch):
    cache = tmp_path / "cot_state.json"
    cache.write_text(
        json.dumps({
            "version": "cftc-cot-v1",
            "source": "CFTC_DISAGGREGATED_COMBINED",
            "market": "COMEX Gold",
            "as_of": "2026-12-08T00:00:00+00:00",
            "managed_money_long": 2000,
            "managed_money_short": 1500,
            "managed_money_net": 500,
            "fetched_at": None,
            "limitations": [],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        cot,
        "fetch_cot_rows",
        lambda **kwargs: (_ for _ in ()).throw(cot.CFTCError("CFTC_COT_HTTP_503")),
    )
    result = cot.build_cot_state(
        now=datetime(2026, 12, 12, tzinfo=timezone.utc),
        cache_path=cache,
    )
    assert result["status"] == "OK"
    assert result["cache_status"] == "STALE_FALLBACK"
    assert result["refresh_status"] == "FAILED"
    assert result["cache_age_hours"] is None
    assert result["managed_money_net"] == 500


def test_cot_fallback_keeps_verified_report_when_cache_timestamp_is_future(tmp_path, monkeypatch):
    cache = tmp_path / "cot_state.json"
    cache.write_text(
        json.dumps({
            "version": "cftc-cot-v1",
            "source": "CFTC_DISAGGREGATED_COMBINED",
            "market": "COMEX Gold",
            "as_of": "2026-12-08T00:00:00+00:00",
            "managed_money_long": 2000,
            "managed_money_short": 1500,
            "managed_money_net": 500,
            "fetched_at": "2027-01-01T00:00:00+00:00",
            "limitations": [],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        cot,
        "fetch_cot_rows",
        lambda **kwargs: (_ for _ in ()).throw(cot.CFTCError("CFTC_COT_HTTP_503")),
    )
    result = cot.build_cot_state(
        now=datetime(2026, 12, 12, tzinfo=timezone.utc),
        cache_path=cache,
    )
    assert result["status"] == "OK"
    assert result["cache_status"] == "STALE_FALLBACK"
    assert result["refresh_status"] == "FAILED"
    assert result["cache_age_hours"] is None
    assert result["managed_money_net"] == 500


def test_successful_cot_refresh_resets_cache_age_to_zero(tmp_path, monkeypatch):
    previous_rows = [{
        "report_date_as_yyyy_mm_dd": "2026-12-01T00:00:00.000",
        "open_interest_all": "500000",
        "m_money_positions_long_all": "2000",
        "m_money_positions_short_all": "1500",
        "swap_positions_long_all": "1200",
        "swap__positions_short_all": "800",
        "prod_merc_positions_long": "900",
        "prod_merc_positions_short": "1100",
    }]
    fresh_rows = [{
        "report_date_as_yyyy_mm_dd": "2026-12-08T00:00:00.000",
        "open_interest_all": "510000",
        "m_money_positions_long_all": "2100",
        "m_money_positions_short_all": "1400",
        "swap_positions_long_all": "1200",
        "swap__positions_short_all": "800",
        "prod_merc_positions_long": "900",
        "prod_merc_positions_short": "1100",
    }]
    cache = tmp_path / "cot_state.json"
    now_old = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(cot, "fetch_cot_rows", lambda **kwargs: previous_rows)
    cot.build_cot_state(now=now_old, cache_path=cache)

    now_new = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(cot, "fetch_cot_rows", lambda **kwargs: fresh_rows)
    result = cot.build_cot_state(now=now_new, cache_path=cache)

    assert result["cache_status"] == "REFRESHED"
    assert result["refresh_status"] == "SUCCESS"
    assert result["cache_age_hours"] == 0.0
    assert result["fetched_at"] == now_new.isoformat()
