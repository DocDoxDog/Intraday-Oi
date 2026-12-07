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
    assert out["step_applied"] <= 0.25
    assert out["outlier"] is True


def test_default_basis_step_is_bounded_after_persistent_shift():
    history = [
        {"basis_diff": 22.0, "used_basis": 22.0, "contract": "GOLD"},
        {"basis_diff": 28.0, "used_basis": 22.75, "contract": "GOLD"},
        {"basis_diff": 34.0, "used_basis": 23.50, "contract": "GOLD"},
        {"basis_diff": 40.0, "used_basis": 24.25, "contract": "GOLD"},
    ]
    out = stabilize_basis(40.0, history, contract="GOLD")
    assert out["step_limit"] == 0.25
    assert out["step_applied"] <= 0.75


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
