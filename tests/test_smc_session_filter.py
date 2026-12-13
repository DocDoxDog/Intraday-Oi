from src.smc_structure_engine import _rows

def test_smc_structure_excludes_large_range_closed_bars():
    parsed={"technical_context":{"ohlcv":{"m15":[
        {"datetime":"2026-12-12T10:00:00Z","open":3800,"high":3820,"low":3780,"close":3810},
        {"datetime":"2026-12-13T23:15:00Z","open":3810,"high":3820,"low":3805,"close":3815},
    ]}}}
    bars=_rows(parsed,"m15")
    assert [bar["datetime"] for bar in bars] == ["2026-12-13T23:15:00Z"]
