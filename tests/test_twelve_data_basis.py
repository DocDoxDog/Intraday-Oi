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
