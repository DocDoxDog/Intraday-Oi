from io import BytesIO

from PIL import Image

from src.tv_chart import extract_setups, render_tv_chart


def _parsed():
    candles = [
        {
            "datetime": f"2026-12-09T{i // 4:02d}:{(i % 4) * 15:02d}:00Z",
            "open": 3740 + i * 0.35,
            "high": 3744 + i * 0.35,
            "low": 3737 + i * 0.35,
            "close": 3742 + i * 0.35,
        }
        for i in range(72)
    ]
    return {
        "observed_at": "2026-12-09T06:30:00+00:00",
        "cfd_price": 3754.40,
        "future_price": 3779.50,
        "basis_diff": 25.10,
        "vol": 37.03,
        "dte": 0.43,
        "technical_context": {"ohlcv": {"m15": candles, "h1": candles}},
        "raw_series": {
            "market_state": {
                "levels": {
                    "support_current": 3749.90,
                    "resistance_current": 3764.90,
                },
                "gamma": {
                    "call_wall": 3764.90,
                    "put_wall": 3749.90,
                    "gamma_flip": 3760.00,
                    "positive_concentrations": [
                        {"strike_cfd": 3768.0, "aggregate_gex": 50_000_000}
                    ],
                    "negative_concentrations": [
                        {"strike_cfd": 3742.0, "aggregate_gex": -45_000_000}
                    ],
                },
            },
            "strike_rows": [
                {"strike": 3770, "oiCall": 500, "oiPut": 100, "oiCallChange": 90, "oiPutChange": 20},
                {"strike": 3765, "oiCall": 295, "oiPut": 174, "oiCallChange": 93, "oiPutChange": 52},
                {"strike": 3755, "oiCall": 150, "oiPut": 300, "oiCallChange": -20, "oiPutChange": 40},
                {"strike": 3745, "oiCall": 100, "oiPut": 500, "oiCallChange": 10, "oiPutChange": -15},
            ],
        },
    }


def _ai():
    return {
        "trade_plan": {
            "execution_plan": {
                "pending_orders": [
                    {
                        "role": "PRIMARY",
                        "side": "LONG",
                        "order_type": "BUY_STOP",
                        "entry": 3764.90,
                        "stop": 3757.40,
                        "targets": [3774.90, 3784.90, 3794.90],
                        "rr": [1.33, 2.67, 4.00],
                    },
                    {
                        "role": "ALT",
                        "side": "SHORT",
                        "order_type": "SELL_STOP",
                        "entry": 3749.90,
                        "stop": 3757.40,
                        "targets": [3742.40, 3734.90],
                        "rr": [1.0, 2.0],
                    },
                ]
            }
        }
    }


def test_tv_chart_reads_only_canonical_execution_plan():
    parsed = _parsed()
    ai = _ai()
    setups = extract_setups(parsed, ai_result=ai)
    assert len(setups) == 2
    assert setups[0]["order_type"] == "BUY STOP"
    assert setups[1]["order_type"] == "SELL STOP"


def test_tv_chart_does_not_import_legacy_chart_modules():
    import inspect
    import src.tv_chart as tv_chart

    source = inspect.getsource(tv_chart)
    assert "market_story_chart" not in source
    assert "volatility_profile_chart" not in source


def test_tv_chart_renders_high_resolution_two_axis_png():
    data = render_tv_chart(_parsed(), "m15", ai_result=_ai())
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    image = Image.open(BytesIO(data)).convert("RGB")
    assert image.width >= 4000
    assert image.height >= 2400


def test_tv_chart_h1_uses_h1_bars_and_rejects_missing_timeframe():
    import pytest

    parsed = _parsed()
    assert render_tv_chart(parsed, "h1", ai_result=_ai())[:8] == b"\x89PNG\r\n\x1a\n"
    parsed["technical_context"]["ohlcv"]["h1"] = parsed["technical_context"]["ohlcv"]["h1"][:5]
    with pytest.raises(ValueError, match="TV_CHART_H1_NOT_ENOUGH_CANDLES"):
        render_tv_chart(parsed, "h1", ai_result=_ai())


def test_tv_chart_setup_filter_hides_sub_one_r_plan():
    parsed = _parsed()
    ai = _ai()
    ai["trade_plan"]["execution_plan"]["pending_orders"][0]["rr"] = [0.33, 1.67, 3.0]
    setups = extract_setups(parsed, ai_result=ai)
    assert len(setups) == 1
    assert setups[0]["side"] == "SHORT"
