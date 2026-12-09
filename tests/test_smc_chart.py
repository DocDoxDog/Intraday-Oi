from io import BytesIO

from PIL import Image

from src.smc_chart import render_smc_chart


def _parsed():
    candles = []
    base = 3750.0
    for i in range(115):
        close = base + (i % 12) * 0.8 + (4.0 if i > 70 else 0.0)
        candles.append({
            "datetime": f"2026-12-09T{(i // 4) % 24:02d}:{(i % 4) * 15:02d}:00Z",
            "open": close - 0.8,
            "high": close + 2.0,
            "low": close - 2.0,
            "close": close,
            "volume": 1000 + i,
        })
    return {
        "cfd_price": candles[-1]["close"],
        "technical_context": {
            "ohlcv": {
                "m15": candles,
                "h1": candles,
            }
        },
        "raw_series": {},
    }


def test_smc_chart_renders_png():
    data = render_smc_chart(_parsed(), "m15")
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    image = Image.open(BytesIO(data)).convert("RGB")
    assert image.width >= 2500
    assert image.height >= 1300


def test_smc_chart_requires_enough_candles():
    parsed = _parsed()
    parsed["technical_context"]["ohlcv"]["m15"] = parsed["technical_context"]["ohlcv"]["m15"][:10]
    try:
        render_smc_chart(parsed, "m15")
    except ValueError as exc:
        assert "SMC_M15_NOT_ENOUGH_CANDLES" in str(exc)
    else:
        raise AssertionError("expected insufficient-candle guard")


def test_smc_chart_writes_current_price_and_structure_helpers():
    import src.smc_chart as smc

    rows = _parsed()["technical_context"]["ohlcv"]["m15"]
    clean = smc._rows(_parsed(), "m15", 115)
    highs, lows = smc._pivots(clean, radius=2)
    events = smc._structure_events(clean, highs, lows)
    assert clean
    assert highs or lows
    assert isinstance(events, list)
