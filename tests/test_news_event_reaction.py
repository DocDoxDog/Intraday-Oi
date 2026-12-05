from src.news_event import format_news_event_alert


def test_post_release_alert_renders_measured_reaction():
    action = {
        "event_phase": "POST_T30",
        "headline": "CPI release",
        "source": "BLS_CPI",
        "event_time": "2026-12-06T00:00:00+00:00",
        "event_priority": "CRITICAL",
        "gold_bias": "POTENTIALLY_NEGATIVE",
        "actual": "3.3",
        "forecast": "3.2",
        "previous": "3.1",
        "reaction": {
            "horizons": {
                "t_plus_5m": {"price_return_from_release": 0.01},
                "t_plus_30m": {
                    "price_return_from_release": -0.005,
                    "wall_state": "REJECT_PUT",
                },
                "t_plus_60m": {"price_return_from_release": -0.008},
                "t_plus_240m": {"price_return_from_release": -0.012},
            },
            "reversal_5m_to_30m": True,
            "surprise": {
                "status": "AVAILABLE",
                "direction": "ABOVE_FORECAST",
                "delta": 0.1,
            },
        },
    }
    parsed = {
        "cfd_price": 4000,
        "vol": 25,
        "future_price": 4010,
        "technical_context": {"timeframes": {"m5": {}}},
        "raw_series": {
            "market_state": {
                "gamma": {"net_gex": -10_000_000, "put_wall": 3985, "call_wall": 4045},
                "decision": {"structural_bias": "BEARISH"},
            }
        },
    }
    text = format_news_event_alert(action, parsed)
    assert (
        "Measured response: T+5 +1.00% | T+30 -0.50% | T+1h -0.80% | T+4h -1.20%"
        in text
    )
    assert "reversal detected" in text
    assert "Gamma-wall response at T+30: REJECT_PUT" in text
    assert "Surprise: ABOVE_FORECAST" in text
