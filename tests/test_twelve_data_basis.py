from src.twelve_data import stabilize_basis


def test_stabilize_basis_damps_large_jump():
    history = [
        {"basis_diff": 22.0, "used_basis": 22.0, "contract": "GOLD"},
        {"basis_diff": 22.2, "used_basis": 22.0, "contract": "GOLD"},
        {"basis_diff": 22.4, "used_basis": 22.0, "contract": "GOLD"},
        {"basis_diff": 22.1, "used_basis": 22.0, "contract": "GOLD"},
        {"basis_diff": 22.3, "used_basis": 22.0, "contract": "GOLD"},
        {"basis_diff": 22.2, "used_basis": 22.0, "contract": "GOLD"},
    ]
    out = stabilize_basis(33.45, history, contract="GOLD")
    assert out["raw_basis"] == 33.45
    assert out["used_basis"] <= 22.75
    assert out["step_applied"] <= 0.75
    assert out["outlier"] is True


def test_default_basis_step_is_bounded_after_persistent_shift():
    history = [
        {"basis_diff": 22.0, "used_basis": 22.0, "contract": "GOLD"},
        {"basis_diff": 28.0, "used_basis": 22.75, "contract": "GOLD"},
        {"basis_diff": 34.0, "used_basis": 23.50, "contract": "GOLD"},
        {"basis_diff": 40.0, "used_basis": 24.25, "contract": "GOLD"},
    ]
    out = stabilize_basis(40.0, history, contract="GOLD")
    assert out["step_limit"] == 0.75
    assert out["step_applied"] <= 0.25


def test_default_basis_deadband_holds_small_anchor_noise():
    history = [
        {"basis_diff": 22.0, "used_basis": 22.0, "contract": "GOLD"},
        {"basis_diff": 22.1, "used_basis": 22.0, "contract": "GOLD"},
        {"basis_diff": 22.2, "used_basis": 22.0, "contract": "GOLD"},
    ]
    out = stabilize_basis(22.25, history, contract="GOLD")
    assert out["used_basis"] == 22.0
    assert out["step_applied"] == 0.0
    assert out["status"] == "MEDIAN_ANCHORED"


def test_stale_futures_holds_last_good_basis():
    history = [
        {
            "captured_at": "2026-11-18T10:00:00+00:00",
            "future_price": 3850.0,
            "spot_price": 3828.0,
            "basis_diff": 22.0,
            "used_basis": 22.0,
            "contract": "GOLD",
        },
        {
            "captured_at": "2026-11-18T10:30:00+00:00",
            "future_price": 3850.0,
            "spot_price": 3820.0,
            "basis_diff": 30.0,
            "used_basis": 22.0,
            "contract": "GOLD",
        },
    ]
    out = stabilize_basis(
        66.0,
        history,
        contract="GOLD",
        current_futures=3850.0,
        observed_at="2026-11-18T11:00:00+00:00",
    )
    assert out["status"] == "STALE_FUTURES_HOLD"
    assert out["used_basis"] == 22.0
    assert out["stale_futures"] is True
