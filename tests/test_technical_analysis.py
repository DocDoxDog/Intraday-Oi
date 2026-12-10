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



def test_build_context_keeps_chart_timeframes_when_daily_provider_call_fails(monkeypatch):
    from src import technical_analysis as ta

    data = _candles(260)

    def fake_fetch(symbol, interval, key):
        if interval == "1day":
            raise RuntimeError("HTTP 500")
        return data

    monkeypatch.setattr(ta, "_fetch", fake_fetch)

    out = ta.build_context(api_key="test", symbol="XAU/USD")

    assert len(out["ohlcv"]["m15"]) == 260
    assert len(out["ohlcv"]["h1"]) == 260
    assert out["timeframes"]["m15"]["close"] is not None
    assert out["timeframes"]["h1"]["close"] is not None
    assert out["timeframes"]["d1"]["trend"] == "neutral"
    assert out["data_quality"]["status"] == "DEGRADED"
    assert out["fetch_errors"]["d1"]["error"] == "RuntimeError"


def test_build_context_raises_only_when_all_timeframes_fail(monkeypatch):
    from src import technical_analysis as ta

    monkeypatch.setattr(
        ta,
        "_fetch",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("provider down")),
    )

    try:
        ta.build_context(api_key="test", symbol="XAU/USD")
    except RuntimeError as exc:
        assert "all timeframes" in str(exc)
    else:
        raise AssertionError("build_context should fail when no timeframe is available")
