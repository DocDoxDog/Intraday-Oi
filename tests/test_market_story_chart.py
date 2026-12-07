from src.market_story_chart import render_market_story_chart


def test_market_story_chart_renders_dark_terminal_png():
    parsed = {
        "cfd_price": 3760.0,
        "future_price": 3780.0,
        "basis_diff": 20.0,
        "vol": 22.34,
        "dte": 0.47,
        "technical_context": {
            "ohlcv": {
                "h1": [
                    {
                        "datetime": f"2026-12-0{3 + (i // 24)}T{i % 24:02d}:00:00Z",
                        "open": 3720 + i,
                        "high": 3728 + i,
                        "low": 3718 + i,
                        "close": 3724 + i,
                    }
                    for i in range(0, 72)
                ]
            }
        },
        "raw_series": {
            "market_state": {
                "gamma": {
                    "call_wall": 3770,
                    "put_wall": 3710,
                    "gamma_flip": 3740,
                }
            },
            "market_psychology": {
                "state": "OBSERVE",
                "walls": {"call_wall": 3770, "put_wall": 3710, "gamma_flip": 3740},
                "squeeze": {"status": "DEVELOPING", "score": 3},
            },
            "strike_rows": [
                {"strike": 3740, "oiCall": 500, "oiPut": 100, "oiCallChange": 50, "oiPutChange": 10},
                {"strike": 3760, "oiCall": 200, "oiPut": 400, "oiCallChange": -20, "oiPutChange": 40},
                {"strike": 3780, "oiCall": 700, "oiPut": 300, "oiCallChange": 70, "oiPutChange": 30},
            ],
        },
    }

    data = render_market_story_chart(parsed)

    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(data) > 20_000

    # The customer chart should be a dark terminal-style image rather than
    # the old white two-panel analysis chart.
    from PIL import Image
    from io import BytesIO

    image = Image.open(BytesIO(data)).convert("RGB")
    assert image.getpixel((20, 20))[0] < 80
