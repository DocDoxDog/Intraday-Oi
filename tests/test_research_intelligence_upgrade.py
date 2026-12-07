import json
from datetime import datetime, timedelta, timezone

from src.expiry_intelligence import build_expiry_intelligence
from src.plan_outcome_engine import evaluate_plan


UTC = timezone.utc


def _expiry(code, dte, call, put, observed_at="2026-12-08T00:00:00+00:00"):
    return {
        "expiration_code": code,
        "dte": dte,
        "observed_at": observed_at,
        "raw_series": {
            "expiration_selection": {"selected": code},
            "strike_rows": [
                {"strike": 4200, "oiCall": call / 2, "oiPut": put / 2},
                {"strike": 4250, "oiCall": call / 2, "oiPut": put / 2},
            ],
        },
    }


def test_expiry_intelligence_orders_front_and_next_by_dte():
    result = build_expiry_intelligence(
        [
            _expiry("G2", 2.0, 200, 100),
            _expiry("G1", 1.0, 300, 150),
        ]
    )

    assert result["status"] == "VALID"
    assert result["front"]["code"] == "G1"
    assert result["next"]["code"] == "G2"
    assert result["front"]["total_oi"] == 450


def test_expiry_intelligence_detects_front_to_next_oi_migration_only():
    previous = [
        _expiry("G1", 1.0, 300, 200),
        _expiry("G2", 2.0, 100, 100),
    ]
    current = [
        _expiry("G1", 1.0, 260, 180),
        _expiry("G2", 2.0, 140, 120),
    ]

    result = build_expiry_intelligence(
        current,
        previous,
        current_observed_at="2026-12-08T01:00:00+00:00",
        previous_observed_at="2026-12-08T00:00:00+00:00",
    )
    roll = result["comparison"]["front_to_next"]

    assert roll["roll_candidate"] is True
    assert roll["estimated_roll_oi"] == 60
    assert "directional trading signal" in " ".join(result["comparison"]["limitations"])


def test_plan_outcome_same_bar_stop_wins_target():
    plan_time = datetime(2026, 12, 8, 0, 0, tzinfo=UTC)
    plan = {
        "as_of": plan_time.isoformat(),
        "entry": 100,
        "stop": 98,
        "side": "LONG",
        "targets": json.dumps([104, 106, 108]),
    }
    bars = [
        {
            "bar_time": (plan_time + timedelta(minutes=5)).isoformat(),
            "high": 105,
            "low": 97,
            "close": 100,
        }
    ]

    result = evaluate_plan(
        plan,
        bars,
        now=plan_time + timedelta(hours=4),
        horizon_seconds=4 * 3600,
    )

    assert result["status"] == "SL"
    assert result["outcome_state"] == "STOP"
    assert result["r_multiple"] == -1.0
    assert result["tp1_hit_at"] is None


def test_plan_outcome_records_positive_target_r():
    plan_time = datetime(2026, 12, 8, 0, 0, tzinfo=UTC)
    plan = {
        "as_of": plan_time.isoformat(),
        "entry": 100,
        "stop": 98,
        "side": "LONG",
        "targets": [104, 106, 108],
    }
    bars = [
        {
            "bar_time": (plan_time + timedelta(minutes=5)).isoformat(),
            "high": 100.5,
            "low": 99.5,
            "close": 100.25,
        },
        {
            "bar_time": (plan_time + timedelta(minutes=10)).isoformat(),
            "high": 104,
            "low": 100,
            "close": 103,
        },
    ]

    result = evaluate_plan(
        plan,
        bars,
        now=plan_time + timedelta(hours=4),
        horizon_seconds=4 * 3600,
    )

    assert result["status"] == "TP1"
    assert result["r_multiple"] == 2.0
    assert result["entry_hit_at"].startswith("2026-12-08T00:05:00")


def test_plan_outcome_does_not_close_before_horizon_is_covered():
    plan_time = datetime(2026, 12, 8, 0, 0, tzinfo=UTC)
    plan = {
        "as_of": plan_time.isoformat(),
        "entry": 100,
        "stop": 98,
        "side": "LONG",
        "targets": [104],
    }
    bars = [
        {
            "bar_time": (plan_time + timedelta(minutes=5)).isoformat(),
            "high": 101,
            "low": 99,
            "close": 100.5,
        }
    ]

    result = evaluate_plan(
        plan,
        bars,
        now=plan_time + timedelta(minutes=10),
        horizon_seconds=4 * 3600,
    )

    assert result is None
