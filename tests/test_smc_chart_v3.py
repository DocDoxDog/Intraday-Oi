from src.smc_chart_v3 import _gamma_block_rows


def test_gamma_blocks_use_validated_cfd_concentrations_when_strike_rows_missing():
    parsed = {
        "raw_series": {
            "market_state": {
                "gamma": {
                    "rows": [],
                    "positive_concentrations": [
                        {"strike_cfd": 3608.0, "aggregate_gex": 1250000.0},
                    ],
                    "negative_concentrations": [
                        {"strike_cfd": 3592.0, "aggregate_gex": -980000.0},
                    ],
                }
            }
        }
    }

    rows = _gamma_block_rows(parsed, 3580.0, 3620.0)

    assert rows == [(3592.0, -980000.0), (3608.0, 1250000.0)]


def test_gamma_blocks_ignore_unaligned_or_out_of_range_levels():
    parsed = {
        "raw_series": {
            "market_state": {
                "gamma": {
                    "rows": [
                        {"strike_cfd": None, "net_gex": 500000.0},
                        {"strike_cfd": 3650.0, "net_gex": 900000.0},
                    ],
                    "positive_concentrations": [
                        {"strike_cfd": 3640.0, "aggregate_gex": 1000000.0},
                    ],
                    "negative_concentrations": [],
                }
            }
        }
    }

    assert _gamma_block_rows(parsed, 3580.0, 3620.0) == []
