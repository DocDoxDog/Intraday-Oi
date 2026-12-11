from pathlib import Path
import gzip
import json

from src.github_quant_archive import archive_fe_snapshot, archive_news_rows, archive_trade_plan


def test_quant_archive_writes_structured_records(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    parsed = {
        "observed_at": "2026-12-09T16:15:00+00:00",
        "cfd_price": 3800.0,
        "future_price": 3820.0,
        "basis_diff": 20.0,
        "vol": 35.0,
        "dte": 0.5,
        "raw_series": {},
    }
    fe = {
        "basis": {"basis_zscore": 2.1},
        "greeks": {"net_vanna_exposure": 10.0, "net_charm_exposure": -4.0},
        "regimes": {"vanna": "VANNA_TAILWIND", "charm": "CHARM_PINNING"},
        "volatility_surface": {"risk_reversal_25d": 0.02, "term_regime": "BACKWARDATION"},
    }
    archive_fe_snapshot(parsed, fe)
    archive_trade_plan(parsed, {"plan_id": "p1", "entry": 3801.0, "stop": 3790.0, "targets": [3810.0]}, conviction={"score": 80, "grade": "A+"})
    news = {"news_id": "n1", "headline": "US CPI", "actual": "3.1"}
    archive_news_rows([news], observed_at=parsed["observed_at"])
    archive_news_rows([news], observed_at=parsed["observed_at"])

    fe_files = list(Path("data/options_snapshots").glob("*.gz"))
    assert len(fe_files) == 1
    with gzip.open(fe_files[0], "rt", encoding="utf-8") as handle:
        assert json.loads(handle.readline())["basis_z"] == 2.1
    assert Path("data/plans/all_plans.jsonl").exists()
    assert Path("data/plans/latest_plan.json").exists()
    news_path = Path("data/news/news_history.jsonl")
    assert news_path.exists()
    assert len(news_path.read_text(encoding="utf-8").splitlines()) == 1



def test_oi_and_analysis_archives_round_trip_for_replay(tmp_path, monkeypatch):
    from src.github_quant_archive import (
        archive_oi_snapshot, archive_analysis_snapshot, load_oi_archive,
        load_analysis_archive,
    )

    monkeypatch.chdir(tmp_path)
    parsed = {
        "observed_at": "2026-12-11T10:15:00+00:00",
        "contract": "GCZ6",
        "future_price": 4200.0,
        "cfd_price": 4178.0,
        "vol": 25.0,
        "price_conversion": {"source_timestamp": "2026-12-11T10:14:58+00:00"},
        "raw_series": {
            "totals": {"open_interest_view_total": 123456, "oi_change_total": 321},
            "gex": {"net_gex": 12_000_000, "call_wall": 4250, "put_wall": 4100},
            "strike_rows": [{"strike": 4200, "call_oi": 1000, "put_oi": 900}],
            "expected_ranges": [{"title": "1SD", "lower": 4140, "upper": 4260}],
            "delta_markers": [{"delta": 25, "strike": 4220}],
            "expiration_snapshots": [{"contract": "GCZ6", "strike_rows": [{"strike": 4200}]}],
        },
        "technical_context": {"timeframes": {"m15": {"atr14": 4.2}}},
    }
    archive_oi_snapshot(parsed, include_chain=True, include_expirations=True)
    archive_analysis_snapshot(parsed, {"analysis_status": "OK", "trade_plan": {"direction": "WAIT"}})

    oi = load_oi_archive(limit=10)
    analysis = load_analysis_archive(limit=10)
    assert len(oi) == 1
    assert oi[0]["raw_series"]["strike_rows"][0]["strike"] == 4200
    assert oi[0]["raw_series"]["expiry_snapshots"][0]["contract"] == "GCZ6"
    assert len(analysis) == 1
    assert analysis[0]["analyst_output"]["trade_plan"]["direction"] == "WAIT"



def test_news_archive_appends_later_actual_and_m15_reaction(tmp_path, monkeypatch):
    from src.github_quant_archive import archive_news_rows

    monkeypatch.chdir(tmp_path)
    start = {
        "news_uid": "cpi-001", "source": "ff_calendar", "title": "US CPI",
        "scheduled_at_utc": "2026-12-10T13:30:00+00:00",
        "impact": "HIGH", "forecast": "3.0", "previous": "3.1",
    }
    archive_news_rows([start], observed_at="2026-12-10T13:00:00+00:00")
    enriched = {
        **start, "actual": "2.9", "m15_range_pts": 18.5,
    }
    archive_news_rows([enriched], observed_at="2026-12-10T13:50:00+00:00")
    path = Path("data/news/news_history.jsonl")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2
    assert rows[1]["record_type"] == "news_update"
    assert rows[1]["actual"] == "2.9"
    assert rows[1]["m15_range_pts"] == 18.5
