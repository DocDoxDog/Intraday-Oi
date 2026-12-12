from src.supabot_llm import _summarize_input


def test_summarize_input_carries_separated_multi_domain_evidence():
    parsed = {
        "raw_series": {
            "market_state": {
                "market_structure": {"structure_events": ["h1:bos=bullish_bos"]},
                "microstructure": {
                    "status": "AVAILABLE",
                    "order_book": {"depth_bias": "BID_DEPTH_HEAVY"},
                },
                "microeconomics": {
                    "status": "UNKNOWN",
                    "directional_signal": "NONE",
                },
            },
            "multi_domain": {
                "macro": {"regime": "GOLD_SUPPORTIVE", "bias_eligible": True},
                "market_structure": {"structure_events": ["h1:bos=bullish_bos"]},
                "microstructure": {
                    "status": "AVAILABLE",
                    "aggressor_flow": {"classification": "NET_AGGRESSIVE_BUYING"},
                },
                "microeconomics": {
                    "status": "UNKNOWN",
                    "directional_signal": "NONE",
                },
                "gold_market_economics": {"status": "UNKNOWN"},
                "psychology": {"mechanisms": ["liquidity_sweep"]},
                "strategy_candidates": [{"route": "FIB_OTE_LONG_M15", "score": 72.0}],
            },
        },
        "technical_context": {"timeframes": {}},
    }
    out = _summarize_input(parsed, {})
    evidence = out["current"]["raw_series"]["multi_domain"]

    assert evidence["macro"]["regime"] == "GOLD_SUPPORTIVE"
    assert evidence["market_structure"]["structure_events"] == ["h1:bos=bullish_bos"]
    assert evidence["microstructure"]["aggressor_flow"]["classification"] == "NET_AGGRESSIVE_BUYING"
    assert evidence["microeconomics"]["directional_signal"] == "NONE"
    assert evidence["gold_market_economics"]["status"] == "UNKNOWN"
    assert evidence["strategy_candidates"][0]["route"] == "FIB_OTE_LONG_M15"
