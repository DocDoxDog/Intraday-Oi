from src.options_data_quality import assess_options_data


def _rows(n=3, *, with_oi=True):
    return [
        {
            "strike": 4200 + i * 5,
            "oiCall": 10 + i if with_oi else None,
            "oiPut": 8 + i if with_oi else None,
            "gamma": 0.01,
            "vol": 20.0,
            "callIV": 21.0,
            "putIV": 23.0,
            "callDelta": 0.5,
            "putDelta": -0.5,
            "volume": 100,
        }
        for i in range(n)
    ]


def test_missing_oi_is_unknown_not_zero():
    rows = _rows(with_oi=False)
    q = assess_options_data(rows)
    assert q["coverage"]["call_oi"]["valid"] == 0
    assert q["coverage"]["put_oi"]["valid"] == 0
    assert not q["gates"]["gex"]
    assert not q["gates"]["max_pain"]
    assert not q["gates"]["oi_sd"]


def test_zero_oi_is_a_valid_observation():
    rows = _rows()
    rows[0]["oiCall"] = 0
    rows[0]["oiPut"] = 0
    q = assess_options_data(rows)
    assert q["coverage"]["call_oi"]["valid"] == 3
    assert q["coverage"]["put_oi"]["valid"] == 3
    assert q["gates"]["max_pain"]


def test_iv_expected_range_is_independent_from_oi():
    rows = _rows(with_oi=False)
    q = assess_options_data(rows)
    assert q["gates"]["expected_range"] is True
    assert not q["gates"]["gex"]


def test_paired_oi_coverage_is_reported():
    rows = _rows()
    rows[1]["oiPut"] = None
    q = assess_options_data(rows)
    assert q["coverage"]["paired_oi"]["valid"] == 2
    assert q["coverage"]["paired_oi"]["ratio"] == 2 / 3
