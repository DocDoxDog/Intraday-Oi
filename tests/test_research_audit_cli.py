from src.research_audit_cli import build_report


def test_cli_requires_point_in_time_rows_before_paper_eligibility():
    report = build_report(
        {
            "strategy_id": "test",
            "strategy_version": "v1",
            "oos_months": 6,
            "trades_r": [0.2, -0.08, 0.17, -0.03] * 40,
            "strategy_trial_count": 5,
            "max_drawdown_r": -1.5,
            "cost_degradation_r": 0.05,
        }
    )

    assert report["pit"]["status"] == "DATA_INSUFFICIENT"
    assert report["checks"]["point_in_time"] is False
    assert report["stage"] == "RESEARCH_ONLY"


def test_cli_records_strategy_trial_count_and_pit_audit():
    report = build_report(
        {
            "strategy_id": "test",
            "strategy_version": "v1",
            "oos_months": 6,
            "trades_r": [0.2, -0.08, 0.17, -0.03] * 40,
            "strategy_trial_count": 17,
            "strategy_trials": [
                [0.2, 0.3, 0.1, 0.25],
                [0.1, 0.15, 0.12, 0.08],
                [-0.1, -0.05, 0.0, -0.02],
            ],
            "max_drawdown_r": -1.5,
            "cost_degradation_r": 0.05,
            "pit_rows": [
                {
                    "event_time": "2026-11-20T10:00:00Z",
                    "as_of": "2026-11-20T09:59:00Z",
                }
            ],
        }
    )

    assert report["pit"]["status"] == "PASS"
    assert report["strategy_trial_count"] == 17
    assert report["strategy_trials"] == 17
    assert report["checks"]["point_in_time"] is True
    assert report["checks"]["strategy_trial_count"] is True
