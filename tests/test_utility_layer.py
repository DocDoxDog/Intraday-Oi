from src.market_snapshot import build_snapshot, futures_to_cfd, cfd_to_futures, session_clock
from src.utility_layer import build_utility_layer


def _parsed():
    return {
        "observed_at": "2026-12-04T14:00:00+00:00",
        "future_price": 3655,
        "market_price": 3627.59,
        "spot_price": 3627.59,
        "cfd_price": 3627.59,  # compatibility alias to canonical Twelve Data Spot
        "price_source": "twelve_data",
        "price_timestamp": "2026-12-04T14:00:00+00:00",
        "price_source_status": {"status": "LIVE", "source": "twelve_data"},
        "delivery_price_snapshot": {
            "source": "twelve_data", "symbol": "XAU/USD", "price": 3627.59,
            "market_timestamp": "2026-12-04T14:00:00+00:00", "quality_status": "FRESH"
        },
        "price_conversion": {"basis_aligned": True},
        "basis_diff": 27.41,
        "vol": 22.16,
        "technical_context": {
            "ohlcv": {"m15": [{"close": 3620+i} for i in range(30)]},
            "timeframes": {
                "h1": {"vwap": 3625},
                "m15": {"vwap": 3622},
                "m5": {"vwap": 3624},
            },
        },
        "raw_series": {
            "totals": {
                "open_interest_view_put": 1000,
                "open_interest_view_call": 1200,
            },
            "gex": {
                "rows": [{"strike": 3655, "net_gex": 1000000}],
                "call_wall": 3655,
                "put_wall": 3600,
            },
            "market_state": {
                "volatility": {"iv": 22.16},
                "levels": {"resistance_main": 3627.59, "support_main": 3572.59},
                "regime": {"regime": "RANGE"},
            },
            "time_series": {"version": "time-series-v1", "status": "OK"},
        },
        "news_context": [{"headline": "NFP", "event_time": "2026-12-04T13:30:00+00:00"}],
    }


def test_snapshot_uses_one_basis_coordinate():
    snapshot = build_snapshot(_parsed())
    assert snapshot["coordinate"]["source"] == "TWELVE_DATA"
    assert snapshot["coordinate"]["customer"] == "XAU/USD_SPOT"
    assert snapshot["coordinate"]["market_price"] == 3627.59
    assert snapshot["coordinate"]["basis"] == 27.41
    assert futures_to_cfd(3655, snapshot) == 3627.59
    assert cfd_to_futures(3627.59, snapshot) == 3655.0


def test_unaligned_options_basis_cannot_be_used_to_convert_spot():
    parsed = _parsed()
    parsed["price_conversion"]["basis_aligned"] = False
    snapshot = build_snapshot(parsed)
    assert snapshot["coordinate"]["basis"] is None
    assert futures_to_cfd(3655, snapshot) is None
    assert cfd_to_futures(3627.59, snapshot) is None

def test_session_clock_uses_bangkok():
    assert session_clock("2026-12-04T14:00:00+00:00")["session"] == "NEW_YORK"


def test_utility_layer_contains_shared_packets():
    layer = build_utility_layer(_parsed(), {})
    assert layer["version"] == "utility-layer-v1"
    assert layer["snapshot"]["coordinate"]["customer"] == "XAU/USD_SPOT"
    assert "data_health" in layer
    assert "historical_comparison" in layer
    assert "iv" in layer
    assert "liquidity" in layer
