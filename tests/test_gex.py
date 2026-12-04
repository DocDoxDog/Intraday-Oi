from src.gex import calculate_gex, black76_gamma


def test_black76_gamma_positive():
    gamma = black76_gamma(4300, 4300, 25.0, 3.0)
    assert gamma is not None
    assert gamma > 0


def test_gex_call_positive_put_negative():
    result = calculate_gex(
        [{"strike": 4300, "gamma": 0.001, "oiCall": 100, "oiPut": 50}],
        4300,
        dte_days=3,
    )
    row = result["rows"][0]
    assert row["call_gex"] > 0
    assert row["put_gex"] < 0
    assert result["net_gex"] > 0
    assert result["call_wall"] == 4300
    assert result["put_wall"] == 4300


def test_gex_derives_gamma_from_iv_when_missing():
    result = calculate_gex(
        [{"strike": 4300, "vol": 25.0, "oiCall": 100, "oiPut": 50}],
        4300,
        dte_days=3,
    )
    assert result["status"] == "ok"
    assert result["derived_gamma_count"] == 1
    assert result["rows"][0]["gamma_source"] == "black76_from_iv"


def test_gex_does_not_treat_missing_oi_as_zero():
    result = calculate_gex(
        [{"strike": 4300, "gamma": 0.001, "oiCall": None, "oiPut": 50}],
        4300,
        dte_days=3,
    )
    row = result["rows"][0]
    assert row["call_gex"] is None
    assert row["put_gex"] < 0
    assert row["net_gex"] is None
    assert result["net_gex"] is None


def test_gex_exposes_versioned_evidence_contract():
    result = calculate_gex(
        [{"strike": 4300, "gamma": 0.001, "oiCall": 100, "oiPut": 50}],
        4300,
        dte_days=3,
    )
    assert result["convention_version"] == "gex-v2"
    assert result["model_version"] == "black76-gc-v1"
    assert result["evidence_class"] == "DERIVED"
    assert result["model_assumption_class"] == "MODEL_ASSUMPTION"
    assert result["inventory_assumption"]["put"] == "negative"
