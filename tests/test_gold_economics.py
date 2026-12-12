from datetime import datetime, timezone

from src.gold_economics import build_gold_market_economics_context


NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def _metric(value, as_of="2026-12-01", source="World Gold Council"):
    return {
        "value": value,
        "unit": "tonnes",
        "as_of": as_of,
        "source": source,
        "source_url": "https://www.gold.org/goldhub/data/gold-demand-by-country",
    }


def test_missing_physical_gold_feed_is_explicitly_unavailable():
    result = build_gold_market_economics_context({"raw_series": {}}, now=NOW)

    assert result["status"] == "UNKNOWN"
    assert result["directional_signal"] == "NONE"
    assert result["coverage"]["demand_coverage"] == 0
    assert result["coverage"]["supply_coverage"] == 0


def test_fresh_demand_and_supply_records_are_available_but_not_intraday_signal():
    parsed = {
        "raw_series": {
            "gold_market_economics": {
                "metrics": {
                    "gold_etf_demand_tonnes": _metric(48, "2026-12-10"),
                    "jewellery_demand_tonnes": _metric(320, "2026-11-30"),
                    "mine_production_tonnes": _metric(900, "2026-11-30"),
                    "recycling_tonnes": _metric(350, "2026-11-30"),
                }
            }
        }
    }

    result = build_gold_market_economics_context(parsed, now=NOW)

    assert result["status"] == "AVAILABLE"
    assert result["coverage"]["demand_coverage"] == 2
    assert result["coverage"]["supply_coverage"] == 2
    assert result["metrics"]["gold_etf_demand_tonnes"]["usable"] is True
    assert result["directional_signal"] == "NONE"
    assert result["horizon"] == "STRUCTURAL_SLOW_CONTEXT"


def test_stale_metrics_are_retained_for_audit_but_not_counted_as_available():
    parsed = {
        "raw_series": {
            "gold_market_economics": {
                "metrics": {
                    "gold_etf_net_flows_tonnes": _metric(48, "2026-06-01"),
                    "mine_production_tonnes": _metric(900, "2026-06-01"),
                }
            }
        }
    }

    result = build_gold_market_economics_context(parsed, now=NOW)

    assert result["status"] == "UNKNOWN"
    assert result["stale_metrics"] == [
        "gold_etf_net_flows_tonnes",
        "mine_production_tonnes",
    ]
    assert result["metrics"]["gold_etf_net_flows_tonnes"]["usable"] is False


def test_metrics_without_source_date_or_tonnage_units_are_rejected():
    parsed = {
        "raw_series": {
            "gold_economics": {
                "metrics": {
                    "central_bank_net_purchases_tonnes": {
                        "value": 300,
                        "unit": "ounces",
                        "source": "",
                        "as_of": "2026-12-01",
                    }
                }
            }
        }
    }

    result = build_gold_market_economics_context(parsed, now=NOW)

    assert result["status"] == "UNKNOWN"
    assert result["invalid_metrics"] == ["central_bank_net_purchases_tonnes"]


def test_future_dated_physical_metric_is_rejected_not_marked_stale():
    parsed = {
        "raw_series": {
            "gold_market_economics": {
                "metrics": {
                    "central_bank_net_purchases_tonnes": _metric(300, "2026-12-20"),
                }
            }
        }
    }

    result = build_gold_market_economics_context(parsed, now=NOW)

    assert result["status"] == "UNKNOWN"
    assert result["invalid_metrics"] == ["central_bank_net_purchases_tonnes"]
    assert result["stale_metrics"] == []


def test_wgc_metrics_from_different_reporting_periods_are_partial():
    demand = _metric(48, "2026-09-30")
    demand["period"] = "2026-Q3"
    supply = _metric(900, "2026-06-30")
    supply["period"] = "2026-Q2"
    parsed = {
        "raw_series": {
            "gold_market_economics": {
                "source": "World Gold Council",
                "dataset": "wgc_gold_supply_demand_quarterly",
                "period": "2026-Q3",
                "metrics": {
                    "gold_etf_demand_tonnes": demand,
                    "mine_production_tonnes": supply,
                },
            }
        }
    }

    result = build_gold_market_economics_context(parsed, now=NOW)

    assert result["status"] == "PARTIAL"
    assert result["period_consistent"] is False
    assert result["period"] is None


def test_wgc_same_quarter_context_preserves_publication_and_retrieval_metadata():
    demand = _metric(48, "2026-09-30")
    demand.update({
        "period": "2026-Q3",
        "published_at": "2026-11-03",
        "retrieved_at": "2026-12-12T12:00:00+00:00",
        "definition": "Quarterly change in physically-backed ETF holdings, tonnes; not USD fund flows.",
        "source_api_url": "https://fsapi.gold.org/api/v11/charts/supply-and-demand/44",
    })
    supply = _metric(900, "2026-09-30")
    supply["period"] = "2026-Q3"
    parsed = {
        "raw_series": {
            "gold_market_economics": {
                "source": "World Gold Council",
                "dataset": "wgc_gold_supply_demand_quarterly",
                "period": "2026-Q3",
                "published_at": "2026-11-03",
                "page_data_as_of": "2026-09-30",
                "retrieved_at": "2026-12-12T12:00:00+00:00",
                "metrics": {
                    "gold_etf_demand_tonnes": demand,
                    "mine_production_tonnes": supply,
                },
            }
        }
    }

    result = build_gold_market_economics_context(parsed, now=NOW)

    assert result["status"] == "AVAILABLE"
    assert result["period"] == "2026-Q3"
    assert result["published_at"] == "2026-11-03"
    assert result["page_data_as_of"] == "2026-09-30"
    assert "not USD fund flows" in result["metrics"]["gold_etf_demand_tonnes"]["definition"]


def test_incomplete_source_packet_cannot_be_promoted_to_available():
    demand = _metric(48, "2026-09-30")
    demand["period"] = "2026-Q3"
    supply = _metric(900, "2026-09-30")
    supply["period"] = "2026-Q3"
    parsed = {
        "raw_series": {
            "gold_market_economics": {
                "status": "PARTIAL",
                "period": "2026-Q3",
                "missing_metrics": ["gold_etf_demand_tonnes"],
                "metrics": {
                    "central_bank_net_purchases_tonnes": demand,
                    "mine_production_tonnes": supply,
                },
            }
        }
    }

    result = build_gold_market_economics_context(parsed, now=NOW)

    assert result["status"] == "PARTIAL"
    assert result["source_status"] == "PARTIAL"
    assert result["missing_metrics"] == ["gold_etf_demand_tonnes"]


def test_unknown_source_status_cannot_be_promoted_to_available():
    demand = _metric(48, "2026-09-30")
    demand["period"] = "2026-Q3"
    supply = _metric(900, "2026-09-30")
    supply["period"] = "2026-Q3"
    parsed = {
        "raw_series": {
            "gold_market_economics": {
                "status": "UNKNOWN",
                "metrics": {
                    "central_bank_net_purchases_tonnes": demand,
                    "mine_production_tonnes": supply,
                },
            }
        }
    }

    result = build_gold_market_economics_context(parsed, now=NOW)

    assert result["status"] == "PARTIAL"
    assert result["source_status"] == "UNKNOWN"
