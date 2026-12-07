from src.technical_analysis import _structure


def _candles(count=260):
    rows = []
    for i in range(count):
        close = 3700.0 + i * 0.8 + ((i % 7) - 3) * 0.15
        rows.append({
            "datetime": f"2026-12-07T{i % 24:02d}:{(i * 5) % 60:02d}:00Z",
            "open": close - 0.4,
            "high": close + 1.2,
            "low": close - 1.2,
            "close": close,
        })
    return rows


def test_structure_exposes_requested_ema_rsi_and_bollinger_fields():
    out = _structure(_candles())
    assert out["ema14"] is not None
    assert out["ema21"] is not None
    assert out["ema34"] is not None
    assert out["rsi14"] is not None
    assert out["rsi21"] is not None
    assert out["rsi34"] is not None
    assert out["bollinger"]["middle"] is not None
    assert out["bollinger"]["upper"] is not None
    assert out["bollinger"]["lower"] is not None
    assert out["bollinger"]["bandwidth"] is not None
    assert out["bollinger"]["percent_b"] is not None
    assert out["ema_alignment"] in {"bullish", "bearish", "mixed", "unknown"}
