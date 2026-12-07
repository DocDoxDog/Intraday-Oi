from src.squeeze_engine import build_squeeze_playbook


def _parsed(direction="UP"):
    return {
        "cfd_price": 3805.0 if direction == "UP" else 3755.0,
        "vol": 25.0,
        "technical_context": {
            "m5": {
                "atr14": 10.0,
                "trend": "bullish" if direction == "UP" else "bearish",
                "bos": "bullish_bos" if direction == "UP" else "bearish_bos",
                "fvg": {
                    "side": "BULLISH" if direction == "UP" else "BEARISH",
                    "low": 3790.0 if direction == "UP" else 3760.0,
                    "high": 3800.0 if direction == "UP" else 3770.0,
                },
                "order_block": {
                    "side": "BULLISH" if direction == "UP" else "BEARISH",
                    "low": 3785.0 if direction == "UP" else 3765.0,
                    "high": 3795.0 if direction == "UP" else 3775.0,
                },
                "fibonacci": {},
            },
            "m15": {"atr14": 15.0},
        },
        "raw_series": {
            "market_state": {
                "gamma": {
                    "net_gex": -50_000_000,
                    "call_wall": 3800.0,
                    "put_wall": 3760.0,
                    "volatility": {"iv": 25.0, "iv_change_1h": 0.5},
                },
            },
        },
    }


def test_negative_gamma_wall_break_requires_acceptance_before_squeeze_trigger():
    parsed = _parsed("UP")
    parsed["raw_series"]["market_state"]["volatility"] = {"iv": 25.0, "iv_change_1h": 0.5}
    out = build_squeeze_playbook(
        parsed,
        psychology={"price_journey": {"timeframes": {"m5": {"range_expansion": 1.6}}}},
    )
    assert out["direction"] == "UP"
    assert out["status"] in {"DEVELOPING", "TRIGGERED"}
    assert out["negative_gamma"] is True
    assert out["wall_broken"] is True


def test_squeeze_prefers_retest_over_chase_when_extended():
    parsed = _parsed("UP")
    parsed["cfd_price"] = 3850.0
    out = build_squeeze_playbook(
        parsed,
        psychology={"price_journey": {"timeframes": {"m5": {"range_expansion": 2.0}}}},
    )
    assert out["action"] == "WAIT_RETEST"
    assert out["retest_zone"] is not None
    assert out["retest_zone"]["type"] in {"FVG", "ORDER_BLOCK", "FIB_62_79", "BROKEN_WALL"}


def test_squeeze_rules_never_mean_market_order():
    out = build_squeeze_playbook(_parsed("DOWN"), psychology={})
    assert "Do not chase a squeeze solely because gamma is negative." in out["rules"]


def test_squeeze_classifies_multiple_mechanisms_separately():
    parsed = _parsed("UP")
    parsed["raw_series"]["market_state"]["flow"] = {
        "delta_oi_put": 500,
        "delta_oi_call": 300,
    }
    parsed["raw_series"]["market_state"]["liquidity"] = {
        "gate": "SWEEP_DETECTED",
        "preferred_event": "SELL_SIDE_SWEEP",
    }
    out = build_squeeze_playbook(
        parsed,
        psychology={
            "price_journey": {"timeframes": {"m5": {"range_expansion": 1.8}}},
        },
    )
    assert out["types"]["gamma"] == "TRIGGERED"
    assert out["types"]["volatility"] == "TRIGGERED"
    assert out["types"]["liquidity"] == "TRIGGERED"
    assert out["types"]["positioning"] == "DEVELOPING"
