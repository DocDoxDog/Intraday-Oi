import pytest

from src.main import _filter_telegram_recipients
from src.twelve_data import enrich_with_basis, stabilize_basis
from src.supabase_client import _delivery_state_key
from src.volatility_profile_chart import _oi_weighted_sd_levels


def test_oi_sd_is_weighted_by_real_combined_open_interest():
    rows = [
        {"strike": 100, "call": 1, "put": 0},
        {"strike": 110, "call": 1, "put": 1},
        {"strike": 120, "call": 0, "put": 1},
    ]
    out = _oi_weighted_sd_levels(rows)

    assert out["status"] == "VALID"
    assert out["rows_used"] == 3
    assert out["weight_total"] == 4
    assert out["mean"] == pytest.approx(110.0)
    assert out["std"] == pytest.approx(50.0 ** 0.5)
    assert out["levels"]["+3SD"] == pytest.approx(110.0 + 3 * (50.0 ** 0.5))
    assert out["levels"]["-3SD"] == pytest.approx(110.0 - 3 * (50.0 ** 0.5))


def test_oi_sd_does_not_invent_levels_from_sparse_oi():
    out = _oi_weighted_sd_levels([
        {"strike": 100, "call": 10, "put": 0},
        {"strike": 110, "call": 0, "put": 0},
    ])
    assert out["status"] == "UNKNOWN"
    assert out["levels"] == {}


def test_basis_outlier_is_clamped_but_raw_value_is_preserved():
    out = stabilize_basis(
        -24.28544,
        [
            {"basis_diff": 5.78},
            {"basis_diff": 6.05},
            {"basis_diff": 6.28},
            {"basis_diff": 5.94},
            {"basis_diff": 6.10},
            {"basis_diff": 5.89},
        ],
    )
    assert out["status"] == "MEDIAN_CLAMP"
    assert out["outlier"] is True
    assert out["raw_basis"] == pytest.approx(-24.28544)
    assert out["used_basis"] == pytest.approx(6.0, abs=0.2)


def test_basis_used_for_cfd_level_conversion_is_stabilized():
    parsed = {
        "future_price": 100.0,
        "raw_series": {
            "strike_rows": [
                {"strike": 110.0, "oiCall": 10, "oiPut": 20},
            ],
            "expected_ranges": [],
            "delta_markers": [],
        },
    }
    out = enrich_with_basis(
        parsed,
        {
            "spot_price": 94.0,
            "symbol": "XAU/USD",
            "timestamp": "2026-12-07T10:00:00+00:00",
            "age_seconds": 1.0,
        },
        basis_history=[
            {"basis_diff": 5.0},
            {"basis_diff": 5.0},
            {"basis_diff": 5.0},
            {"basis_diff": 5.0},
            {"basis_diff": 5.0},
            {"basis_diff": 5.0},
        ],
    )

    assert out["basis_observed_diff"] == pytest.approx(6.0)
    assert out["basis_diff"] == pytest.approx(5.0)
    assert out["cfd_price"] == pytest.approx(95.0)
    assert out["future_price"] - out["cfd_price"] == pytest.approx(out["basis_diff"])
    assert out["raw_series"]["strike_rows"][0]["strike_cfd"] == pytest.approx(105.0)


def test_telegram_cooldown_is_scoped_per_recipient():
    calls = []

    def fake_can_notify(channel, cooldown_minutes, recipient_id=None):
        calls.append((channel, cooldown_minutes, recipient_id))
        if recipient_id == "old":
            return False, 900.0
        return True, None

    eligible, skipped = _filter_telegram_recipients(
        ["old", "new"],
        30,
        force_notify=False,
        can_notify_fn=fake_can_notify,
    )

    assert eligible == ["new"]
    assert skipped == [("old", 900.0)]
    assert calls == [
        ("telegram", 30, "old"),
        ("telegram", 30, "new"),
    ]


def test_telegram_force_notify_bypasses_recipient_cooldown():
    def should_not_be_called(*args, **kwargs):
        raise AssertionError("force notify should not query cooldown")

    eligible, skipped = _filter_telegram_recipients(
        ["old", "new"],
        30,
        force_notify=True,
        can_notify_fn=should_not_be_called,
    )

    assert eligible == ["old", "new"]
    assert skipped == []


def test_delivery_state_key_isolated_per_telegram_recipient():
    assert _delivery_state_key("telegram", "8622081180") == "telegram:8622081180"
    assert _delivery_state_key("telegram") == "telegram"
