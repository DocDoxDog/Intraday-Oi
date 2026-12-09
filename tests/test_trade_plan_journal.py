from src.trade_plan_journal import summarize_trade_performance


def test_summarize_trade_performance_uses_closed_realized_r_only():
    rows = [
        {"status": "TP2", "r_multiple": 2.0},
        {"status": "SL", "r_multiple": -1.0},
        {"status": "BREAKEVEN", "r_multiple": 0.0},
        {"status": "PENDING", "r_multiple": 99.0},
    ]
    stats = summarize_trade_performance(rows)
    assert stats["total"] == 3
    assert stats["wins"] == 1
    assert stats["losses"] == 1
    assert stats["breakevens"] == 1
    assert stats["win_rate"] == 50.0
    assert stats["net_r"] == 1.0
    assert stats["expectancy_r"] == round(1.0 / 3.0, 4)
