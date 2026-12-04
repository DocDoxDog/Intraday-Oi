from src.volatility_profile_chart import render_volatility_profile


def test_render_volatility_profile_png():
    candles = []
    for i in range(30):
        base = 3700 + i * 0.5
        candles.append({
            "datetime": f"2026-12-04T{i:02d}:00:00+00:00",
            "open": base,
            "high": base + 3,
            "low": base - 2,
            "close": base + 1,
        })
    parsed = {
        "future_price": 3725,
        "cfd_price": 3700,
        "basis_diff": 25,
        "dte": 0.18,
        "vol": 22.5,
        "observed_at": "2026-12-04T14:00:00+00:00",
        "technical_context": {"ohlcv": {"h1": candles}},
        "raw_series": {
            "strike_rows": [
                {"strike": 3720, "oiCall": 500, "oiPut": 200},
                {"strike": 3710, "oiCall": 250, "oiPut": 700},
            ],
            "market_state": {
                "gamma": {
                    "call_wall": 3720,
                    "put_wall": 3695,
                    "net_gex": 1_500_000,
                },
                "volatility": {},
                "quant_metrics": {},
            },
        },
    }
    image = render_volatility_profile(parsed, timeframe="h1", sd_window=24, dpi=100)
    assert image[:8] == b"\\x89PNG\\r\\n\\x1a\\n"
    assert len(image) > 10_000
