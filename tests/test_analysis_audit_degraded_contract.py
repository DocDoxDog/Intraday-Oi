from tests.test_analysis_audit import _base_state, _ready_ai
from src.analysis_audit import audit_analysis


def test_audit_accepts_sell_execution_direction():
    parsed = _base_state()
    ai = _ready_ai()
    ai["trade_plan"]["direction"] = "SELL"
    out = audit_analysis(parsed, ai)
    assert "UNKNOWN_ANALYST_DIRECTION_LABEL" not in out["warnings"]


def test_audit_does_not_flag_correct_oi_buy_sell_limitation_wording():
    parsed = _base_state()
    parsed["raw_series"]["market_psychology"]["positioning_context"] = {
        "interpretation": (
            "This is a context matrix, not a buy/sell classifier. "
            "Trade initiation data would be needed to identify whether "
            "OI was bought or written."
        )
    }
    out = audit_analysis(parsed, _ready_ai())
    assert "POSITIONING_CONTEXT_WORDING_REVIEW" not in out["warnings"]


def test_colliding_option_walls_are_quiet_when_reaction_boundaries_are_distinct():
    parsed = _base_state()
    parsed["raw_series"]["gex"]["call_wall"] = 3770.0
    parsed["raw_series"]["gex"]["put_wall"] = 3770.0
    parsed["raw_series"]["market_state"]["gamma"]["call_wall"] = 3746.0
    parsed["raw_series"]["market_state"]["gamma"]["put_wall"] = 3746.0
    parsed["raw_series"]["market_state"]["levels"]["resistance_main"] = 3746.0
    parsed["raw_series"]["market_state"]["levels"]["support_main"] = 3746.0
    parsed["raw_series"]["market_state"]["levels"]["resistance_current"] = 3756.0
    parsed["raw_series"]["market_state"]["levels"]["support_current"] = 3736.0

    out = audit_analysis(parsed, _ready_ai())
    assert "OPTION_WALLS_COLLIDE_USE_REACTION_BOUNDARIES" not in out["warnings"]
