from src.smc_structure_engine import _confirmed_pivots, build_smc_structure


def _rows(values):
    return [
        {
            "open": close - 0.3, "high": close + 0.5, "low": close - 0.5,
            "close": close, "datetime": f"2026-12-11T00:{i:02d}:00Z",
        }
        for i, close in enumerate(values)
    ]


def test_pivot_is_only_confirmed_after_right_side_candles():
    rows = _rows([10, 11, 14, 11, 10, 9, 10, 11])
    highs, _ = _confirmed_pivots(rows, left=1, right=2)
    pivot = next(item for item in highs if item["index"] == 2)
    assert pivot["confirmed_at"] == 4


def test_structure_requires_minimum_history():
    parsed = {"technical_context": {"ohlcv": {"m15": _rows([10, 11, 12])}}}
    result = build_smc_structure(parsed, "m15")
    assert result["status"] == "INSUFFICIENT_DATA"
    assert result["structure_bias"] == "UNKNOWN"


def test_smc_structure_marks_close_break_rule_and_no_lookahead():
    values = [10, 11, 12, 15, 12, 11, 10, 11, 12, 13, 16, 17] + [16, 17, 18] * 12
    candles = _rows(values)
    parsed = {"cfd_price": values[-1], "technical_context": {"ohlcv": {"m15": candles}}}
    result = build_smc_structure(parsed, "m15")
    assert result["status"] == "OK"
    assert result["diagnostics"]["break_rule"] == "CLOSE_THROUGH_CONFIRMED_SWING"
    assert result["diagnostics"]["lookahead_bias"] is False
    assert all(event["close_confirmed"] for event in result["events"])


def test_structure_does_not_replace_ohlc_close_with_live_quote():
    candles = _rows([10 + (i % 7) for i in range(60)])
    parsed = {"cfd_price": 999, "technical_context": {"ohlcv": {"m15": candles}}}
    result = build_smc_structure(parsed, "m15")
    assert result["current_quote"] == 999
    assert candles[-1]["close"] != 999
