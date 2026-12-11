import pytest

from src.paper_execution import PaperOrder, Quote, evaluate_fill_quality, simulate_fill


def test_buy_crosses_ask_and_cost_is_not_double_counted():
    order = PaperOrder(
        "o1",
        "XAUUSD",
        "BUY",
        0.1,
        "2026-11-20T10:00:00Z",
        3980.0,
    )
    quote = Quote("2026-11-20T10:00:00.200Z", 3979.9, 3980.1)
    fill = simulate_fill(
        order,
        quote,
        latency_ms=200,
        extra_slippage_ticks=1,
        tick_size=0.01,
    )

    assert fill is not None
    assert fill.fill_price == pytest.approx(3980.11)
    assert fill.spread_cost == pytest.approx(0.1)
    assert fill.slippage_cost == pytest.approx(0.01)
    quality = evaluate_fill_quality(fill, tick_size=0.01)
    assert quality["total_execution_cost"] == pytest.approx(0.11)
    assert quality["cost_basis"] == "PER_UNIT"


def test_unmarketable_limit_order_does_not_get_an_invented_fill():
    order = PaperOrder(
        "limit-1",
        "XAUUSD",
        "BUY",
        0.1,
        "2026-11-20T10:00:00Z",
        3979.5,
        limit_price=3979.5,
        order_type="LIMIT",
    )
    quote = Quote("2026-11-20T10:00:00.200Z", 3979.9, 3980.1)

    assert simulate_fill(order, quote, latency_ms=200) is None


def test_marketable_limit_respects_its_price_cap():
    order = PaperOrder(
        "limit-2",
        "XAUUSD",
        "BUY",
        0.1,
        "2026-11-20T10:00:00Z",
        3980.2,
        limit_price=3980.2,
        order_type="LIMIT",
    )
    quote = Quote("2026-11-20T10:00:00.200Z", 3979.9, 3980.1)
    fill = simulate_fill(
        order,
        quote,
        latency_ms=200,
        extra_slippage_ticks=30,
        tick_size=0.01,
    )

    assert fill is not None
    assert fill.fill_price <= 3980.2
    assert fill.fill_price == pytest.approx(3980.2)


def test_quote_must_be_after_order_arrival():
    order = PaperOrder(
        "late-quote",
        "XAUUSD",
        "BUY",
        0.1,
        "2026-11-20T10:00:00Z",
        3980.0,
    )
    quote = Quote("2026-11-20T10:00:00.100Z", 3979.9, 3980.1)

    with pytest.raises(ValueError, match="predates order arrival"):
        simulate_fill(order, quote, latency_ms=200)


def test_invalid_tick_size_is_rejected():
    order = PaperOrder("o2", "XAUUSD", "BUY", 0.1, "2026-11-20T10:00:00Z", 3980.0)
    quote = Quote("2026-11-20T10:00:00.200Z", 3979.9, 3980.1)
    with pytest.raises(ValueError, match="tick_size"):
        simulate_fill(order, quote, latency_ms=100, tick_size=0)



def test_reference_price_drift_is_counted_as_slippage_not_ignored():
    order = PaperOrder(
        "gap-1",
        "XAUUSD",
        "BUY",
        0.1,
        "2026-11-20T10:00:00Z",
        3980.0,
    )
    quote = Quote("2026-11-20T10:00:00.200Z", 3980.9, 3981.1)
    fill = simulate_fill(order, quote, latency_ms=200)

    assert fill is not None
    assert fill.spread_cost == pytest.approx(0.1)
    assert fill.slippage_cost == pytest.approx(1.0)
    assert fill.spread_cost + fill.slippage_cost == pytest.approx(
        fill.fill_price - order.entry_reference
    )
