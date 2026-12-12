from pathlib import Path
import gzip
import json

from src.github_quant_archive import archive_news_rows, archive_trade_plan, archive_analysis_snapshot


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
    archive_trade_plan(parsed, {"plan_id": "p1", "entry": 3801.0, "stop": 3790.0, "targets": [3810.0]})
    news = {"news_id": "n1", "headline": "US CPI", "actual": "3.1"}
    archive_news_rows([news], observed_at=parsed["observed_at"])
    archive_news_rows([news], observed_at=parsed["observed_at"])

    assert Path("data/plans/all_plans.jsonl").exists()
    assert Path("data/plans/latest_plan.json").exists()
    news_path = Path("data/news/news_history.jsonl")
    assert news_path.exists()
    assert len(news_path.read_text(encoding="utf-8").splitlines()) == 1



def test_git_analysis_archive_excludes_oi_payloads(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    parsed = {
        "observed_at": "2026-12-11T10:15:00+00:00",
        "contract": "GCZ6",
        "future_price": 4200.0,
        "cfd_price": 4178.0,
        "raw_series": {
            "totals": {"open_interest_view_total": 123456},
            "gex": {"net_gex": 12000000, "call_wall": 4250},
            "strike_rows": [{"strike": 4200, "call_oi": 1000}],
            "market_state": {"gamma": {"net_gex": 12000000}, "trend": "BULLISH"},
            "macro_state": {"macro_bias": "MIXED"},
            "market_psychology": {"state": "OBSERVE", "positioning_events": [{"oi_change": 22, "hypothesis": "dealer short gamma near 4200"}]},
            "multi_domain": {
                "macro": {"regime": "GOLD_SUPPORTIVE"},
                "psychology": {"oi_effects": [{"strike": 4200, "delta_oi": 50, "read": "call build"}]},
                "evidence_fusion": {"oi_context": {"net_gex_estimate": 12000000}},
                "quant": {"options_surface": {"skew": 0.3}, "timeframes": {"m15": {"atr14": 4.2}}},
            },
        },
        "technical_context": {
            "timeframes": {"m15": {"atr14": 4.2}},
            "ohlcv": {"m15": [{"datetime": "2026-12-11T10:00:00Z", "open": 1, "high": 2, "low": 0, "close": 1.5}]},
        },
    }
    archive_analysis_snapshot(parsed, {
        "analysis_status": "OK", "market_view": "WAIT",
        "expectation": "Range", "narrative": "Call wall at 4250; OI 123456",
    })
    files = list(Path("data/analysis").glob("*.gz"))
    assert len(files) == 1
    with gzip.open(files[0], "rt", encoding="utf-8") as handle:
        row = json.loads(handle.readline())
    serialized = json.dumps(row).lower()
    for forbidden in ("open_interest", "call_oi", "net_gex", "call_wall", "strike_rows", "4250", "123456"):
        assert forbidden not in serialized
    assert row["market_state"] == {}
    assert row["market_flow"].get("price_memory") == {}
    assert "path" not in row["market_flow"]
    assert row["technical_context"]["timeframes"]["m15"]["atr14"] == 4.2
    assert row["analysis_summary"]["analysis_status"] == "OK"
    assert "market_view" not in row["analysis_summary"]
    assert "analyst_output" not in row
    assert "market_psychology" not in row
    assert "psychology" not in row["multi_domain"]
    assert "evidence_fusion" not in row["multi_domain"]
    assert "options_surface" not in row["multi_domain"]["quant"]
    assert "market_psychology" not in row
    assert "time_series" not in row
    assert "analysis_audit" not in row
    assert row["multi_domain"]["macro"]["regime"] == "GOLD_SUPPORTIVE"
    assert not Path("data/options_snapshots").exists()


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

def test_trade_plan_archive_keeps_delivery_price_provenance_and_both_scenarios(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    parsed = {
        "observed_at": "2026-12-12T05:00:00+00:00",
        "cfd_price": 3754.4,
        "future_price": 3779.5,
        "basis_diff": 25.1,
        "price_conversion": {
            "source": "futures_minus_stabilized_basis",
            "source_timestamp": "2026-12-12T04:55:00+00:00",
            "used_diff": 25.1,
            "delivery_reference": {
                "source": "twelve_data",
                "source_timestamp": "2026-12-12T05:00:00+00:00",
            },
        },
        "delivery_price_snapshot": {
            "snapshot_id": "spot-snapshot-123",
            "instrument": "XAUUSD_SPOT_REFERENCE",
            "symbol": "XAU/USD",
            "source": "twelve_data",
            "source_endpoint": "quote",
            "price": 3755.2,
            "analysis_cfd_price": 3754.4,
            "market_timestamp": "2026-12-12T05:00:00+00:00",
            "received_at": "2026-12-12T05:00:02+00:00",
            "quality_status": "FRESH",
            "price_role": "SPOT_REFERENCE_NOT_BROKER_EXECUTION_QUOTE",
            "private_unneeded_field": "must_not_be_archived",
        },
        "raw_series": {
            "late_price_refresh": {"status": "REFRESHED"},
        },
    }
    execution = {
        "plan_id": "plan-123",
        "state": "WAIT",
        "trade_permission": "WAIT_CONFIRMATION",
        "structural_bias": "BULLISH",
        "publication_reason": "PRIMARY_SELECTED_SINGLE_DIRECTION",
        "primary_setup": {
            "route": "LONG_RECLAIM",
            "side": "LONG",
            "state": "ARMED",
            "order_type": "BUY_STOP",
            "trigger": 3764.9,
            "stop": 3757.4,
            "targets": [3774.9, 3784.9],
            "pending_order_ready": True,
            "execution_ready": False,
            "conditions": ["M15 close above trigger"],
            "raw_open_interest": 123456,
        },
        "alternative_setup": {
            "route": "SHORT_REJECTION",
            "side": "SHORT",
            "state": "ARMED",
            "order_type": "SELL_LIMIT",
            "trigger": 3749.9,
            "stop": 3757.4,
            "targets": [3739.9],
            "pending_order_ready": False,
            "execution_ready": False,
        },
        "routes": [
            {"route": "LONG_RECLAIM", "side": "LONG", "trigger": 3764.9},
            {"route": "SHORT_REJECTION", "side": "SHORT", "trigger": 3749.9},
        ],
    }

    archive_trade_plan(parsed, execution)

    row = json.loads(Path("data/plans/latest_plan.json").read_text(encoding="utf-8"))
    assert row["schema_version"] == 2
    assert row["cfd_equivalent_at_delivery"] == 3754.4
    assert row["spot_reference_price_at_delivery"] == 3755.2
    assert row["spot_reference_timestamp"] == "2026-12-12T05:00:00+00:00"
    assert row["market_price_snapshot_id"] == "spot-snapshot-123"
    assert row["primary_setup"]["route"] == "LONG_RECLAIM"
    assert row["alternative_setup"]["route"] == "SHORT_REJECTION"
    assert len(row["routes"]) == 2
    serialized = json.dumps(row)
    assert "must_not_be_archived" not in serialized
    assert "raw_open_interest" not in serialized
    assert "123456" not in serialized
