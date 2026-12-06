from src.market_psychology_chart import render_market_psychology_chart


def test_market_psychology_chart_renders_png():
    bars = [
        {
            "datetime": f"2026-12-06T00:{i:02d}:00Z",
            "open": 100 + i,
            "high": 102 + i,
            "low": 99 + i,
            "close": 101 + i,
        }
        for i in range(12)
    ]
    parsed = {
        "cfd_price": 111,
        "technical_context": {"ohlcv": {"m5": bars}},
        "raw_series": {
            "market_state": {
                "gamma": {"put_wall": 103, "call_wall": 110, "net_gex": -10}
            }
        },
    }
    image = render_market_psychology_chart(parsed)
    assert image[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(image) > 10_000
