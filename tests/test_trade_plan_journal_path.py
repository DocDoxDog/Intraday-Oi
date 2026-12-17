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


def test_new_opposite_thesis_does_not_invalidate_or_replace_pending_plan():
    from src.trade_plan_journal import sync_active_trade_plan

    active = {
        "plan_id": "original-sell-limit",
        "instrument": "XAU/USD",
        "as_of": "2026-12-16T10:00:00+00:00",
        "route": "SHORT_REJECTION",
        "side": "SHORT",
        "entry": 3703.0,
        "stop": 3718.0,
        "targets": [3688.0, 3673.0],
        "status": "PENDING",
        "outcome_snapshot": {
            "order_type": "SELL_LIMIT",
            "original_stop": 3718.0,
            "active_stop": 3718.0,
            "hit_tps": [],
        },
    }

    class _Query:
        def __init__(self, table):
            self.table_name = table
            self.operation = "select"
            self.filters = []
            self.payload = None

        def select(self, *args, **kwargs): return self
        def eq(self, key, value): self.filters.append((key, value)); return self
        def in_(self, key, values): self.filters.append((key, values)); return self
        def order(self, *args, **kwargs): return self
        def limit(self, *args, **kwargs): return self
        def update(self, payload):
            self.operation, self.payload = "update", payload
            return self
        def execute(self):
            if self.operation == "update":
                updates.append(self.payload)
                return type("Result", (), {"data": []})()
            if self.table_name == "trade_plan_journal" and any(
                key == "status" and isinstance(value, list) and "PENDING" in value
                for key, value in self.filters
            ):
                return type("Result", (), {"data": [active]})()
            return type("Result", (), {"data": []})()

    class _DB:
        def table(self, name): return _Query(name)

    updates = []
    parsed = {
        "observed_at": "2026-12-16T10:15:00+00:00",
        "cfd_price": 3650.0,
        "technical_context": {"symbol": "XAU/USD", "ohlcv": {"m5": []}},
        "raw_series": {},
    }
    new_thesis = {
        "pending_orders": [{
            "role": "PRIMARY",
            "side": "LONG",
            "order_type": "BUY_STOP",
            "entry": 3660.0,
            "stop": 3645.0,
            "targets": [3675.0, 3690.0],
        }]
    }

    state = sync_active_trade_plan(_DB(), parsed, new_thesis)

    assert state["plan_id"] == "original-sell-limit"
    assert state["status"] == "PENDING"
    assert state["entry"] == 3703.0
    assert state["original_stop"] == 3718.0
    assert state["targets"] == [3688.0, 3673.0]
    assert not any("status" in update and update["status"] == "INVALIDATED" for update in updates)
    assert any(update.get("outcome_snapshot", {}).get("latest_thesis", {}).get(
        "does_not_replace_active_plan"
    ) for update in updates)


def test_pending_plan_path_ignores_entry_touch_after_expiry():
    parsed = {
        "observed_at": "2026-12-17T07:30:00+00:00",
        "technical_context": {"ohlcv": {"m5": [{
            "datetime": "2026-12-17T07:20:00+00:00",
            "open": 3688.0, "high": 3693.0, "low": 3687.0, "close": 3692.0,
        }]}},
    }
    plan = {
        "plan_id": "expired-pending",
        "as_of": "2026-12-17T06:32:00+00:00",
        "status": "PENDING", "side": "SHORT",
        "entry": 3690.77, "stop": 3695.77,
        "targets": [3685.77, 3680.77, 3677.02, 3675.77, 3665.77],
        "outcome_snapshot": {
            "order_type": "SELL_LIMIT",
            "expires_at_utc": "2026-12-17T07:15:00+00:00",
        },
    }
    summary = _build_path_summary(_Client(), parsed, plan)
    assert summary["entry_touched"] is False
    assert summary["closed_status"] is None




def test_legacy_pending_plan_uses_scheduled_expiry_when_snapshot_has_no_expiry():
    parsed = {
        "observed_at": "2026-12-17T07:30:00+00:00",
        "technical_context": {"ohlcv": {"m5": [{
            "datetime": "2026-12-17T07:20:00+00:00",
            "open": 3688.0, "high": 3693.0, "low": 3687.0, "close": 3692.0,
        }]}},
    }
    plan = {
        "plan_id": "legacy-expired-pending",
        "as_of": "2026-12-17T06:32:00+00:00",
        "status": "PENDING", "side": "SHORT",
        "entry": 3690.77, "stop": 3695.77,
        "targets": [3685.77, 3680.77, 3677.02, 3675.77, 3665.77],
        "outcome_snapshot": {"order_type": "SELL_LIMIT"},
    }
    summary = _build_path_summary(_Client(), parsed, plan)
    assert summary["entry_touched"] is False
    assert summary["closed_status"] is None


def test_git_mirrored_pending_plan_is_restored_when_supabase_query_succeeds_but_returns_no_row():
    from src.trade_plan_journal import sync_active_trade_plan

    class _Query:
        def __init__(self):
            self.operation = "select"
            self.filters = []

        def select(self, *args, **kwargs): return self
        def eq(self, key, value): self.filters.append((key, value)); return self
        def in_(self, key, values): self.filters.append((key, list(values))); return self
        def order(self, *args, **kwargs): return self
        def limit(self, *args, **kwargs): return self
        def update(self, payload):
            self.operation = "update"
            self.payload = payload
            return self
        def execute(self):
            return type("Result", (), {"data": []})()

    class _DB:
        def table(self, _name): return _Query()

    parsed = {
        "observed_at": "2026-12-17T06:45:00+00:00",
        "cfd_price": 3685.37,
        "technical_context": {
            "symbol": "XAU/USD",
            "ohlcv": {"m5": [{
                "datetime": "2026-12-17T06:40:00+00:00",
                "open": 3684.0, "high": 3688.0, "low": 3683.0, "close": 3685.37,
            }]},
        },
        "raw_series": {},
    }
    git_plan = {
        "plan_id": "original-sell-limit-1332",
        "status": "PENDING",
        "side": "SHORT",
        "route": "SHORT_REJECTION",
        "order_type": "SELL_LIMIT",
        "origin_as_of": "2026-12-17T06:32:00+00:00",
        "expires_at_utc": "2026-12-17T07:15:00+00:00",
        "expires_at_ict": "17 Dec 2026 14:15",
        "entry": 3690.77,
        "original_stop": 3695.77,
        "active_stop": 3695.77,
        "targets": [3685.77, 3680.77, 3677.02, 3675.77, 3665.77],
        "rr": [1.0, 2.0, 2.75, 3.0, 5.0],
        "hit_tps": [],
        "outcome_snapshot": {
            "order_type": "SELL_LIMIT",
            "original_stop": 3695.77,
            "active_stop": 3695.77,
            "expires_at_utc": "2026-12-17T07:15:00+00:00",
            "expires_at_ict": "17 Dec 2026 14:15",
        },
    }
    latest_candidate = {
        "state": "WAIT",
        "trade_permission": "WAIT_PRICE_REVALIDATION",
        "pending_orders": [{
            "side": "SHORT",
            "order_type": "SELL_LIMIT",
            "entry": 3688.15,
            "stop": 3693.15,
            "targets": [3683.15, 3678.15, 3673.15, 3668.15, 3663.15],
        }],
    }

    state = sync_active_trade_plan(
        _DB(), parsed, latest_candidate, fallback_active_plan=git_plan
    )

    assert state is not None
    assert state["recovered_from_git_ledger"] is True
    assert state["plan_id"] == "original-sell-limit-1332"
    assert state["status"] == "PENDING"
    assert state["entry"] == 3690.77
    assert state["original_stop"] == 3695.77
    assert state["targets"] == [3685.77, 3680.77, 3677.02, 3675.77, 3665.77]
    assert state["expires_at_ict"] == "17 Dec 2026 14:15"
    assert state.get("entry_hit_at") is None
