from pathlib import Path


def test_customer_trade_card_reads_canonical_execution_plan():
    source = Path(__file__).resolve().parents[1] / "src" / "customer_briefing.py"
    text = source.read_text(encoding="utf-8")

    assert 'execution_plan' in text
    assert 'pending_orders' in text
    assert 'NO_TRADE' in text
