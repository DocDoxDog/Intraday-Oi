from src.market_story_chart import render_market_story_chart


def test_market_story_chart_renders_m15_price_journey_with_clear_oi_ladder():
    parsed = {
        "cfd_price": 3795.73,
        "future_price": 3813.60,
        "basis_diff": 17.87,
        "vol": 22.35,
        "dte": 0.41,
        "technical_context": {
            "ohlcv": {
                "m15": [
                    {
                        "datetime": f"2026-12-07T{(i // 4):02d}:{(i % 4) * 15:02d}:00Z",
                        "open": 3760 + i * 0.35,
                        "high": 3764 + i * 0.35,
                        "low": 3757 + i * 0.35,
                        "close": 3762 + i * 0.35,
                    }
                    for i in range(96)
                ]
            },
            "m15": {"trend": "bullish", "bos": "bullish_bos", "sweep": "sell_side_sweep"},
            "m5": {"trend": "bullish", "bos": "bullish_bos", "sweep": "none"},
        },
        "raw_series": {
            "market_state": {
                "gamma": {
                    "net_gex": 42000000,
                    "call_wall": 3800,
                    "put_wall": 3770,
                    "gamma_flip": 3782,
                }
            },
            "market_psychology": {
                "state": "BREAK_ACCEPT_UP",
                "squeeze": {"status": "DEVELOPING", "score": 3, "direction": "UP"},
                "wall_events": [
                    {"wall": "CALL_WALL", "level": 3800, "reaction": "REJECT_UP",
                     "time": "2026-12-07T23:45:00Z"}
                ],
            },
            "strike_rows": [
                {"strike": 3790, "oiCall": 500, "oiPut": 100, "oiCallChange": 50, "oiPutChange": 10},
                {"strike": 3800, "oiCall": 700, "oiPut": 300, "oiCallChange": 70, "oiPutChange": 30},
                {"strike": 3810, "oiCall": 900, "oiPut": 500, "oiCallChange": 90, "oiPutChange": 20},
                {"strike": 3770, "oiCall": 200, "oiPut": 800, "oiCallChange": 20, "oiPutChange": 80},
            ],
        },
    }

    data = render_market_story_chart(parsed)

    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(data) > 20_000

    from PIL import Image
    from io import BytesIO

    image = Image.open(BytesIO(data)).convert("RGB")
    assert image.width > image.height
    assert image.getpixel((20, 20))[0] < 80
