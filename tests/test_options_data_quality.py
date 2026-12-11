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
    q = assess_options_data(_rows(with_oi=False))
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
    assert q["gates"]["gex"]


def test_expected_range_is_independent_from_oi_but_needs_pricing_context():
    rows = _rows(with_oi=False)
    without_context = assess_options_data(rows)
    with_context = assess_options_data(rows, underlying=4200, dte=1.0, iv=20.0)

    assert without_context["gates"]["expected_range"] is False
    assert with_context["gates"]["expected_range"] is True
    assert not with_context["gates"]["gex"]


def test_expected_range_rejects_zero_or_missing_pricing_inputs():
    rows = _rows()
    assert not assess_options_data(rows, underlying=4200, dte=0, iv=20)["gates"]["expected_range"]
    assert not assess_options_data(rows, underlying=0, dte=1, iv=20)["gates"]["expected_range"]
    assert not assess_options_data(rows, underlying=4200, dte=1, iv=0)["gates"]["expected_range"]
    assert not assess_options_data(rows, underlying=4200, dte=1)["gates"]["expected_range"]


def test_gex_requires_paired_gamma_even_when_iv_is_available():
    rows = _rows()
    for row in rows:
        row.pop("gamma")
    q = assess_options_data(rows, underlying=4200, dte=1.0, iv=20.0)
    assert q["coverage"]["iv"]["valid"] == 3
    assert q["gates"]["expected_range"]
    assert not q["gates"]["gex"]
    assert q["provenance"]["gex"] == "UNKNOWN"


def test_delta_exposure_requires_paired_call_and_put_deltas_on_oi_rows():
    rows = _rows()
    rows[0]["callDelta"] = None
    rows[1]["putDelta"] = None
    q = assess_options_data(rows)
    assert q["coverage"]["call_delta"]["valid"] == 2
    assert q["coverage"]["put_delta"]["valid"] == 2
    assert q["coverage"]["paired_delta"]["valid"] == 1
    assert not q["gates"]["delta_exposure"]


def test_paired_oi_coverage_is_reported():
    rows = _rows()
    rows[1]["oiPut"] = None
    q = assess_options_data(rows)
    assert q["coverage"]["paired_oi"]["valid"] == 2
    assert q["coverage"]["paired_oi"]["ratio"] == 2 / 3


def test_min_rows_must_be_positive():
    import pytest

    with pytest.raises(ValueError, match="min_rows"):
        assess_options_data(_rows(), min_rows=0)
