from datetime import datetime, timezone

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
