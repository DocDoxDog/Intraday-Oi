from src.gamma_liquidity_engine import build_gamma_liquidity_context


def _state(*, aligned=True, age_seconds=30):
    observed = "2026-12-29T01:00:00+00:00"
    stamp = "2026-12-29T00:59:30+00:00" if age_seconds == 30 else "2026-12-28T23:00:00+00:00"
    return {
        "observed_at": observed,
        "price": {"cfd": 3605.0, "source": "twelve_data", "timestamp": stamp},
        "price_conversion": {"basis_aligned": aligned},
        "options_price_basis_aligned": aligned,
        "technical": {"m15": {"atr14": 10.0}},
        "auction": {"intraday_tpo": {
            "status": "VALID", "poc": 3605.0, "vah": 3610.0, "val": 3600.0,
        }},
        "liquidity": {"internal": {"highs": [3605.5], "lows": [3594.0]},
                      "external": {"highs": [3630.0], "lows": [3580.0]}},
        "levels": {"support_current": 3595.0, "resistance_current": 3615.0},
        "gamma": {"net_gex": -12_000_000, "gamma_flip": 3605.5,
                  "call_wall": 3620.0, "put_wall": 3590.0},
    }


def test_gamma_liquidity_clusters_only_independent_domains_near_same_price():
    result = build_gamma_liquidity_context(_state(aligned=True))

    assert result["status"] == "VALID"
    assert result["options_comparable"] is True
    cluster = result["strongest_cluster"]
    assert cluster["domain_count"] >= 3
    assert {"AUCTION", "LIQUIDITY", "OPTIONS"}.issubset(set(cluster["domains"]))
    assert cluster["interpretation"] == "PRICE_LEVEL_CONFLUENCE_NOT_DIRECTIONAL_SIGNAL"


def test_unaligned_options_levels_are_excluded_from_confluence_map():
    result = build_gamma_liquidity_context(_state(aligned=False))

    assert result["status"] == "VALID"
    assert result["options_comparable"] is False
    assert result["options_exclusion_reason"] == "OPTIONS_STRIKE_BASIS_NOT_VALIDATED"
    assert all(row["domain"] != "OPTIONS" for row in result["levels"])
    assert all("OPTIONS" not in cluster["domains"] for cluster in result["clusters"])


def test_stale_spot_disables_all_confluence_levels():
    result = build_gamma_liquidity_context(_state(aligned=True, age_seconds=9999))

    assert result["status"] == "STALE"
    assert result["clusters"] == []
    assert result["levels"] == []


def test_missing_canonical_twelve_data_timestamp_fails_closed():
    state = _state(aligned=True)
    state["price"]["timestamp"] = None
    result = build_gamma_liquidity_context(state)

    assert result["status"] == "UNAVAILABLE"
    assert result["clusters"] == []
