from datetime import datetime, timezone

from src.decision_map_chart import map_rows, render_decision_map
from src.decision_object import build_decision_object, render_market_analysis_card


def _decision():
    return build_decision_object({
        "cfd_price": 3658.01, "future_price": 3679.20,
        "price_conversion": {"basis_aligned": True},
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "raw_series": {"market_state": {
            "technical": {"h4": {"trend": "bearish"}, "h1": {"trend": "bearish"}},
            "levels": {"support_current": 3653.81, "resistance_current": 3663.81},
            "gamma": {"net_gex": -77e6, "call_wall": 3703.81, "put_wall": 3578.81},
        }},
    }, {})


def test_brief_has_levels_and_no_order(monkeypatch):
    monkeypatch.setenv("OI_CARD_STYLE", "brief")
    card = render_market_analysis_card(_decision(), allow_brief=True)
    assert "XAUUSD ANALYSIS" in card and "Gamma: NEGATIVE" in card
    assert "3,653.81" in card and "Entry" not in card and "TP1" not in card


def test_map_is_sorted_and_renders():
    rows = map_rows({"cfd": 10.0, "call_wall": 12.0, "put_wall": 12.0, "low": 9.0, "high": None, "max_pain": None})
    assert [r[0] for r in rows] == [12.0, 10.0, 9.0] and "+" in rows[0][1]
    assert render_decision_map(_decision()).startswith(b"\x89PNG")


def test_brief_is_opt_in_and_has_no_empty_values(monkeypatch):
    monkeypatch.setenv("OI_CARD_STYLE", "brief")
    decision = _decision()
    assert "Gamma: NEGATIVE" not in render_market_analysis_card(decision)
    card = render_market_analysis_card(decision, allow_brief=True)
    assert "n/a%" not in card and "\n\n\n" not in card
