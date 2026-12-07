from src.cfd_anchor import build_cfd_price_anchor, futures_to_cfd


def test_snapshot_basis_anchor_converts_levels():
    parsed = {"future_price": 3700, "cfd_price": 3675, "basis_diff": 25}
    anchor = build_cfd_price_anchor(parsed)
    assert anchor["status"] == "VALID"
    assert anchor["lock_scope"] == "SAME_SNAPSHOT"
    assert futures_to_cfd(3725, anchor) == 3700


def test_missing_basis_derives_from_futures_and_cfd():
    parsed = {"future_price": 3700, "cfd_price": 3675}
    anchor = build_cfd_price_anchor(parsed)
    assert anchor["basis_futures_minus_cfd"] == 25



def test_basis_stabilization_degrades_to_raw_without_history(monkeypatch):
    monkeypatch.delenv("OI_BASIS_MAX_STEP", raising=False)
    monkeypatch.delenv("OI_BASIS_MAX_DAILY_DRIFT", raising=False)

    from src.twelve_data import stabilize_basis

    result = stabilize_basis(
        5.5,
        history=[],
        future_price=3750.0,
        observed_at="2026-12-07T16:00:00+00:00",
    )

    assert result["used_basis"] == 5.5
    assert result["daily_anchor"] == 5.5
    assert result["daily_drift"] == 0.0



def test_basis_step_env_falls_back_when_malformed(monkeypatch):
    monkeypatch.setenv("OI_BASIS_MAX_STEP", "not-a-number")
    from src.twelve_data import stabilize_basis

    result = stabilize_basis(
        5.5,
        history=[],
        future_price=3750.0,
        observed_at="2026-12-07T16:00:00+00:00",
    )

    assert result["step_limit"] == 0.75
