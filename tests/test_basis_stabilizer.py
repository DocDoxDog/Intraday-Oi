from src.twelve_data import stabilize_basis


def test_basis_anchor_damps_large_one_tick_jump():
    history = [
        {"basis_diff": 22.0, "used_basis": 22.0, "contract": "GOLD-A"},
        {"basis_diff": 22.4, "used_basis": 22.2, "contract": "GOLD-A"},
        {"basis_diff": 22.6, "used_basis": 22.4, "contract": "GOLD-A"},
    ]
    out = stabilize_basis(
        33.45,
        history,
        contract="GOLD-A",
        max_step=2.0,
    )
    assert out["used_basis"] < 24.0
    assert abs(out["used_basis"] - 22.4) < 0.2
    assert out["status"] in {"MEDIAN_ANCHORED", "MEDIAN_ANCHORED_CLAMP"}


def test_basis_anchor_does_not_mix_contracts():
    history = [
        {"basis_diff": 22.0, "used_basis": 22.0, "contract": "GOLD-A"},
        {"basis_diff": 40.0, "used_basis": 40.0, "contract": "GOLD-B"},
        {"basis_diff": 41.0, "used_basis": 41.0, "contract": "GOLD-B"},
    ]
    out = stabilize_basis(
        23.0,
        history,
        contract="GOLD-A",
        max_step=2.0,
    )
    assert out["history_count"] == 1
    assert out["used_basis"] <= 23.0


def test_basis_anchor_moves_when_new_level_persists():
    history = [
        {"basis_diff": 22.0, "used_basis": 22.0, "contract": "GOLD-A"},
        {"basis_diff": 30.0, "used_basis": 22.0, "contract": "GOLD-A"},
        {"basis_diff": 30.0, "used_basis": 24.0, "contract": "GOLD-A"},
        {"basis_diff": 30.0, "used_basis": 26.0, "contract": "GOLD-A"},
    ]
    out = stabilize_basis(
        30.0,
        history,
        contract="GOLD-A",
        max_step=2.0,
    )
    assert out["used_basis"] == 28.0
    assert out["step_applied"] == 2.0


def test_basis_history_falls_back_to_recent_unfiltered_roll_when_contract_changes():
    history = [
        {"basis_diff": 19.0, "used_basis": 19.0, "contract": "GOLD-A"},
        {"basis_diff": 19.2, "used_basis": 19.0, "contract": "GOLD-A"},
        {"basis_diff": 19.1, "used_basis": 19.1, "contract": "GOLD-A"},
    ]
    out = stabilize_basis(
        23.7,
        history,
        contract="GOLD-B",
        max_step=0.75,
    )
    assert out["history_count"] == 3
    assert out["used_basis"] <= 19.75
