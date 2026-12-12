from datetime import datetime, timezone

from src.multi_domain_engine import build_multi_domain_context, build_quant_evidence, rank_trade_candidates, _market_microstructure


def _bars(base: float, n: int = 60, spread: float = 1.0):
    rows = []
    for i in range(n):
        close = base - i * 0.1
        rows.append({
            "open": close + 0.05,
            "high": close + spread,
            "low": close - spread,
            "close": close,
            "datetime": f"2026-10-30T00:{i:02d}:00+00:00",
        })
    return rows


def test_quant_engine_consumes_m30_ohlcv():
    parsed = {
        "technical_context": {
            "ohlcv": {"m30": _bars(120.0)},
        }
    }
    out = build_quant_evidence(parsed)
    assert "m30" in out["timeframes"]
    assert out["timeframes"]["m30"]["atr14"] is not None


def test_ranker_can_return_five_distinct_ohlc_setups():
    tfs = ("d1", "h4", "h1", "m30", "m15", "m5")
    # Same market area across horizons, with different observed ranges so the
    # resulting Fibonacci geometries are genuinely distinct and risk-valid.
    ohlcv = {tf: _bars(101.24, spread=0.5 + i * 0.25) for i, tf in enumerate(tfs)}
    state = {
        "price": {"cfd": 100.0},
        "decision": {"structural_bias": "BEARISH"},
        "technical": {tf: {"trend": "bearish"} for tf in tfs},
        "market_map": {},
        "gamma": {"net_gex": 100.0},
    }
    parsed = {"technical_context": {"ohlcv": ohlcv}}
    candidates = rank_trade_candidates(state, {"routes": []}, parsed)
    assert len(candidates) >= 5
    assert len({c["route"] for c in candidates[:5]}) == 5
    assert all(c["side"] == "SHORT" for c in candidates[:5])



def test_microstructure_uses_timestamped_aggressor_and_book_data_only():
    trades = [
        *[{"aggressor_side": "BUY", "price": 4200.0, "size": 5.0} for _ in range(14)],
        *[{"aggressor_side": "SELL", "price": 4199.75, "size": 5.0} for _ in range(6)],
    ]
    parsed = {
        "product_symbol": "XAUUSDm",
        "raw_series": {
            "order_flow_source": {
                "source": "CME_TEST_FIXTURE",
                "instrument": "GCZ6",
                "observed_at": "2026-12-12T10:00:00Z",
                "trades": trades,
                "book": [{
                    "bid_price": 4199.90,
                    "ask_price": 4200.00,
                    "bid_size": 120.0,
                    "ask_size": 80.0,
                }],
            }
        }
    }
    now = datetime(2026, 12, 12, 10, 1, tzinfo=timezone.utc)

    out = _market_microstructure({}, parsed, now=now)

    assert out["status"] == "AVAILABLE"
    assert out["instrument_relation"] == "CROSS_MARKET_GOLD_FUTURES"
    assert out["target_instrument"] == "XAUUSDm"
    assert out["aggressor_flow"]["classification"] == "NET_AGGRESSIVE_BUYING"
    assert out["aggressor_flow"]["buy_volume"] == 70.0
    assert out["aggressor_flow"]["sell_volume"] == 30.0
    assert out["order_book"]["depth_bias"] == "BID_DEPTH_HEAVY"
    assert out["price_impact"]["volume_per_price_range_proxy"] == 400.0
    assert len(out["absorption_hypotheses"]) == 1


def test_microstructure_stays_unknown_without_trade_or_book_observations():
    out = _market_microstructure({}, {"raw_series": {}})

    assert out["status"] == "UNKNOWN"
    assert out["aggressor_flow"]["classification"] == "UNKNOWN"
    assert out["order_book"]["depth_bias"] == "UNKNOWN"
    assert out["price_impact"]["volume_per_price_range_proxy"] is None



def test_ranker_deduplicates_same_setup_across_strategy_labels():
    state = {
        "price": {"cfd": 100.0},
        "decision": {"structural_bias": "MIXED"},
        "technical": {},
        "market_map": {},
        "gamma": {},
    }
    execution = {
        "routes": [
            {"route": "FVG_M5", "side": "LONG", "trigger": 100, "stop": 98, "targets": [104, 106]},
            {"route": "FIB_M15", "side": "LONG", "trigger": 100, "stop": 98, "targets": [104, 108]},
            {"route": "BOS_H1", "side": "LONG", "trigger": 101, "stop": 98, "targets": [104]},
        ]
    }
    rows = rank_trade_candidates(state, execution, {"technical_context": {"ohlcv": {}}})
    assert len(rows) == 2
    assert {(x["side"], x["entry"], x["stop"], x["targets"][0]) for x in rows} == {
        ("LONG", 100.0, 98.0, 104.0),
        ("LONG", 101.0, 98.0, 104.0),
    }


def test_multi_domain_context_fuses_physical_gold_economics_as_its_own_domain():
    tfs = ("d1", "h4", "h1", "m30", "m15", "m5")
    ohlcv = {tf: _bars(101.24, spread=0.5 + i * 0.25) for i, tf in enumerate(tfs)}
    state = {
        "price": {"cfd": 100.0},
        "decision": {"structural_bias": "UNKNOWN"},
        "technical": {tf: {"trend": "mixed"} for tf in tfs},
        "market_map": {},
        "gamma": {"net_gex": 0.0},
    }
    parsed = {
        "technical_context": {"ohlcv": ohlcv},
        "cfd_price": 100.0,
        "raw_series": {
            "gold_market_economics": {
                "status": "AVAILABLE",
                "source": "World Gold Council",
                "period": "2026-Q3",
                "metrics": {
                    "central_bank_net_purchases_tonnes": {
                        "value": 321.224, "unit": "tonnes", "source": "World Gold Council",
                        "as_of": "2026-09-30", "period": "2026-Q3",
                    },
                    "mine_production_tonnes": {
                        "value": 1070.87, "unit": "tonnes", "source": "World Gold Council",
                        "as_of": "2026-09-30", "period": "2026-Q3",
                    },
                },
            }
        },
    }

    result = build_multi_domain_context(parsed, state, {"routes": []})

    assert result["microeconomics"]["status"] == "AVAILABLE"
    assert result["evidence_fusion"]["microeconomics"]["status"] == "AVAILABLE"
    assert result["evidence_fusion"]["gold_market_economics"]["period"] == "2026-Q3"


def test_microstructure_rejects_unmapped_instrument_for_gold_target():
    parsed = {
        "product_symbol": "XAUUSDm",
        "raw_series": {
            "order_flow_source": {
                "source": "TEST_FEED",
                "instrument": "CLZ6",
                "observed_at": "2026-12-12T10:00:00Z",
                "trades": [{"aggressor_side": "BUY", "price": 70.0, "size": 1}],
            }
        },
    }
    out = _market_microstructure(
        {}, parsed, now=datetime(2026, 12, 12, 10, 1, tzinfo=timezone.utc)
    )

    assert out["status"] == "UNKNOWN"
    assert out["instrument_relation"] == "INSTRUMENT_RELATION_UNMAPPED"
    assert out["aggressor_flow"]["classification"] == "UNKNOWN"


def test_microstructure_accepts_direct_target_instrument():
    parsed = {
        "product_symbol": "XAUUSDm",
        "raw_series": {
            "order_flow_source": {
                "source": "BROKER_TEST_FEED",
                "instrument": "XAUUSDm",
                "observed_at": "2026-12-12T10:00:00Z",
                "trades": [
                    {"aggressor_side": "BUY", "price": 4200.0, "size": 2},
                    {"aggressor_side": "BUY", "price": 4200.1, "size": 2},
                ],
            }
        },
    }
    out = _market_microstructure(
        {}, parsed, now=datetime(2026, 12, 12, 10, 1, tzinfo=timezone.utc)
    )

    assert out["status"] == "AVAILABLE"
    assert out["instrument_relation"] == "DIRECT_TARGET"
