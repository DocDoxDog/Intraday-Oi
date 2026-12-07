from src.market_story_chart import render_market_story_chart


def test_market_story_chart_renders_png():
    parsed = {
        "cfd_price": 3760.0,
        "future_price": 3780.0,
        "technical_context": {
            "ohlcv": {
                "m15": [
                    {"bar_time": f"2026-12-07T00:{i:02d}:00Z", "open": 3720+i, "high": 3728+i, "low": 3718+i, "close": 3724+i}
                    for i in range(0, 120, 15)
                ]
            }
        },
        "raw_series": {
            "market_psychology": {
                "walls": {"call_wall": 3770, "put_wall": 3710, "gamma_flip": 3740},
                "squeeze": {"status": "DEVELOPING", "score": 3},
                "wall_events": [],
                "structure_events": [],
                "positioning_events": [],
            },
            "strike_rows": [
                {"strike": 3740, "oi_delta_call": 500, "oi_delta_put": 100},
                {"strike": 3760, "oi_delta_call": -200, "oi_delta_put": 400},
            ],
        },
    }
    data = render_market_story_chart(parsed)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(data) > 20_000
