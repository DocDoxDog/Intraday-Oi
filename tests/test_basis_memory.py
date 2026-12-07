from pathlib import Path

from src.basis_memory import append_basis_observation, load_basis_memory


def test_basis_memory_round_trips_without_supabase(tmp_path):
    path = Path(tmp_path) / "basis.json"
    append_basis_observation(
        8.5,
        used_basis=8.4,
        captured_at="2026-12-07T10:00:00Z",
        path=path,
    )
    append_basis_observation(
        8.7,
        used_basis=8.5,
        captured_at="2026-12-07T10:15:00Z",
        path=path,
    )

    rows = load_basis_memory(path)
    assert [row["basis_diff"] for row in rows] == [8.5, 8.7]
    assert rows[-1]["used_basis"] == 8.5


def test_basis_memory_is_bounded(tmp_path):
    path = Path(tmp_path) / "basis.json"
    for i in range(40):
        append_basis_observation(
            float(i),
            captured_at=f"2026-12-07T10:{i:02d}:00Z",
            path=path,
            limit=7,
        )

    rows = load_basis_memory(path)
    assert len(rows) == 7
    assert rows[0]["basis_diff"] == 33.0
    assert rows[-1]["basis_diff"] == 39.0


def test_basis_memory_can_be_scoped_to_contract(tmp_path):
    path = Path(tmp_path) / "basis.json"
    append_basis_observation(
        20.0,
        used_basis=20.0,
        captured_at="2026-12-07T10:00:00Z",
        contract="GOLD-A",
        path=path,
    )
    append_basis_observation(
        40.0,
        used_basis=40.0,
        captured_at="2026-12-07T10:15:00Z",
        contract="GOLD-B",
        path=path,
    )

    rows = load_basis_memory(path, contract="GOLD-A")
    assert len(rows) == 1
    assert rows[0]["basis_diff"] == 20.0
    assert rows[0]["contract"] == "GOLD-A"


def test_basis_memory_preserves_futures_and_spot_legs(tmp_path):
    path = Path(tmp_path) / "basis.json"
    append_basis_observation(
        22.0,
        used_basis=21.8,
        captured_at="2026-12-07T10:00:00Z",
        contract="GOLD",
        future_price=3850.0,
        spot_price=3828.0,
        path=path,
    )
    row = load_basis_memory(path)[0]
    assert row["future_price"] == 3850.0
    assert row["spot_price"] == 3828.0
