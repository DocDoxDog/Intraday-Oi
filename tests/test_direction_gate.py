from src.direction_gate import resolve_execution_bias


def test_bullish_structure_below_support_switches_execution_bias():
    out = resolve_execution_bias(
        structural_bias="BULLISH",
        current_price=3655.21,
        structural_support=3676.61,
        structural_resistance=3700.00,
    )
    assert out["execution_bias"] == "BEARISH_TACTICAL_BREACH"
    assert out["breach_side"] == "SHORT"
    assert out["location_state"] == "BELOW_STRUCTURAL_SUPPORT"


def test_bearish_structure_above_resistance_switches_execution_bias():
    out = resolve_execution_bias(
        structural_bias="BEARISH",
        current_price=3710.0,
        structural_support=3650.0,
        structural_resistance=3676.61,
    )
    assert out["execution_bias"] == "BULLISH_TACTICAL_BREACH"
    assert out["breach_side"] == "LONG"


def test_aligned_structure_keeps_original_bias():
    out = resolve_execution_bias(
        structural_bias="BULLISH",
        current_price=3685.0,
        structural_support=3676.61,
        structural_resistance=3700.0,
    )
    assert out["execution_bias"] == "BULLISH"
    assert out["breach_side"] is None
