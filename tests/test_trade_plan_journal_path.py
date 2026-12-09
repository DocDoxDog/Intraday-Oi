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
