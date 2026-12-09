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
