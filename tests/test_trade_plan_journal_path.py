from src.trade_plan_journal import _build_path_summary


class _Client:
    def table(self, *args, **kwargs):
        raise AssertionError("warehouse query should not be needed when technical M5 is present")


def test_path_summary_catches_entry_and_stop_inside_one_m5_candle():
    parsed = {
        "observed_at": "2026-12-09T15:19:00+00:00",
        "technical_context": {
            "ohlcv": {
                "m5": [
                    {
                        "datetime": "2026-12-09T15:15:00+00:00",
                        "open": 3804.0,
                        "high": 3816.0,
                        "low": 3785.0,
                        "close": 3785.5,
                    }
                ]
            }
        },
    }
    plan = {
        "plan_id": "p1",
        "as_of": "2026-12-09T15:04:00+00:00",
        "status": "PENDING",
        "side": "LONG",
        "entry": 3801.33,
        "stop": 3786.33,
        "targets": [3811.33, 3821.33],
        "outcome_snapshot": {"order_type": "BUY_STOP"},
    }
    summary = _build_path_summary(_Client(), parsed, plan)
    assert summary["entry_touched"] is True
    assert summary["closed_status"] == "SL"
    assert summary["exit_price"] == 3786.33


def test_running_plan_replay_ignores_stop_touched_before_entry():
    parsed = {
        "observed_at": "2026-12-09T15:19:00+00:00",
        "technical_context": {
            "ohlcv": {
                "m5": [
                    {
                        "datetime": "2026-12-09T15:05:00+00:00",
                        "open": 99.0,
                        "high": 99.5,
                        "low": 94.0,
                        "close": 95.0,
                    },
                    {
                        "datetime": "2026-12-09T15:15:00+00:00",
                        "open": 98.0,
                        "high": 101.0,
                        "low": 97.0,
                        "close": 100.5,
                    },
                ]
            }
        },
    }
    plan = {
        "plan_id": "running-before-entry",
        "as_of": "2026-12-09T15:04:00+00:00",
        "entry_hit_at": "2026-12-09T15:15:00+00:00",
        "status": "RUNNING",
        "side": "LONG",
        "entry": 100.0,
        "stop": 95.0,
        "targets": [110.0],
        "outcome_snapshot": {"order_type": "BUY_STOP"},
    }

    summary = _build_path_summary(_Client(), parsed, plan)

    assert summary["entry_touched"] is True
    assert summary["entry_hit_at"] == "2026-12-09T15:15:00+00:00"
    assert summary["closed_status"] is None
    assert summary["max_favorable_r"] == 0.2


def test_running_plan_still_scores_stop_after_entry_in_same_m5_bar():
    parsed = {
        "observed_at": "2026-12-09T15:19:00+00:00",
        "technical_context": {
            "ohlcv": {
                "m5": [
                    {
                        "datetime": "2026-12-09T15:05:00+00:00",
                        "open": 99.0,
                        "high": 99.5,
                        "low": 94.0,
                        "close": 95.0,
                    },
                    {
                        "datetime": "2026-12-09T15:15:00+00:00",
                        "open": 98.0,
                        "high": 101.0,
                        "low": 94.0,
                        "close": 94.5,
                    },
                ]
            }
        },
    }
    plan = {
        "plan_id": "running-entry-and-stop",
        "as_of": "2026-12-09T15:04:00+00:00",
        "entry_hit_at": "2026-12-09T15:15:00+00:00",
        "status": "RUNNING",
        "side": "LONG",
        "entry": 100.0,
        "stop": 95.0,
        "targets": [110.0],
        "outcome_snapshot": {"order_type": "BUY_STOP"},
    }

    summary = _build_path_summary(_Client(), parsed, plan)

    assert summary["entry_touched"] is True
    assert summary["closed_status"] == "SL"
    assert summary["exit_price"] == 95.0


def test_running_plan_without_entry_timestamp_must_reconstruct_fill():
    parsed = {
        "observed_at": "2026-12-09T15:19:00+00:00",
        "technical_context": {
            "ohlcv": {
                "m5": [
                    {
                        "datetime": "2026-12-09T15:05:00+00:00",
                        "open": 98.0,
                        "high": 99.0,
                        "low": 94.0,
                        "close": 95.0,
                    },
                    {
                        "datetime": "2026-12-09T15:15:00+00:00",
                        "open": 98.0,
                        "high": 101.0,
                        "low": 97.0,
                        "close": 100.5,
                    },
                ]
            }
        },
    }
    plan = {
        "plan_id": "legacy-running-no-entry-time",
        "as_of": "2026-12-09T15:04:00+00:00",
        "status": "RUNNING",
        "side": "LONG",
        "entry": 100.0,
        "stop": 95.0,
        "targets": [110.0],
        "outcome_snapshot": {"order_type": "BUY_STOP"},
    }

    summary = _build_path_summary(_Client(), parsed, plan)

    assert summary["entry_touched"] is True
    assert summary["entry_hit_at"] == "2026-12-09T15:15:00+00:00"
    assert summary["closed_status"] is None
