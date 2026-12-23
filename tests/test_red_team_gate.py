from src.continuous_improvement import tuning_advice
from src.direction_gate import enforce_red_team


def _ai():
    return {"trade_plan": {"status": "READY", "execution_plan": {
        "trade_permission": "ALLOW",
        "long_support": {"trigger": 4300},
        "pending_orders": [{"route": "LONG_SUPPORT"}],
        "primary_setup": {"route": "LONG_SUPPORT", "execution_ready": True},
    }}}


def test_shadow_reports_without_changing_the_plan():
    ai = _ai()
    assert enforce_red_team(ai, ["DATA_FEED_SUSPECT"]) == ["BLOCK_ALL:DATA_FEED_SUSPECT"]
    assert ai == _ai()


def test_enforce_blocks_on_bad_feed():
    ai = _ai()
    enforce_red_team(ai, ["DATA_FEED_SUSPECT"], mode="enforce")
    plan = ai["trade_plan"]["execution_plan"]
    assert plan["trade_permission"] == "BLOCKED_RED_TEAM" and not plan["pending_orders"]
    assert plan["primary_setup"]["execution_ready"] is False


def test_enforce_drops_a_poor_route_and_its_orders():
    ai = _ai()
    enforce_red_team(ai, ["TP1_REWARD_BELOW_RISK:long_support"], mode="enforce")
    plan = ai["trade_plan"]["execution_plan"]
    assert plan["long_support"]["enabled"] is False and not plan["pending_orders"]
    assert ai["trade_plan"]["status"] == "WAIT"


def test_tuning_needs_a_sample():
    rows = [{"failure_type": "EARLY_SL_THEN_HIT_TP"}] * 20
    assert tuning_advice(rows[:5])["advice"] == []
    assert tuning_advice(rows)["advice"]


def test_other_ready_route_keeps_the_plan_alive():
    ai = _ai()
    execution = ai["trade_plan"]["execution_plan"]
    execution["secondary_setup"] = {"route": "SHORT_BREAKDOWN", "execution_ready": True}
    enforce_red_team(ai, ["TP1_REWARD_BELOW_RISK:long_support"], mode="enforce")
    assert ai["trade_plan"]["status"] == "READY"
