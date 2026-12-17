from test_customer_narrative_writer import _sample
from src.customer_narrative_writer import build_human_article


def test_sparse_liquidity_state_is_still_named_in_customer_story():
    parsed = _sample()
    parsed["raw_series"]["market_state"]["liquidity"] = {
        "gate": "WAITING",
        "preferred_event": None,
    }
    article = build_human_article(parsed, {}, {})
    assert "สภาพคล่อง" in article


def test_waiting_liquidity_story_does_not_duplicate_sweep_language():
    article = build_human_article(_sample(), {}, {})
    assert article.count("รอการกวาดสภาพคล่องฝั่งขายและดู rejection/acceptance") == 1
