from __future__ import annotations

import json

from src.plan_overlay import load_plan_view


def _parsed(state=None):
    return {"raw_series": {"active_trade_state": state} if state else {}}


def test_filled_plan_keeps_original_geometry_and_active_stop():
    v = load_plan_view(_parsed({"status": "RUNNING", "entry": 100, "original_stop": 110, "active_stop": 105,
                                "targets": [90, 80], "hit_tps": [1], "unrealized_r": 0.5}))
    assert v["mode"] == "FILLED" and v["side"] == "SHORT"
    assert v["stop"] == 110 and v["active_stop"] == 105
    assert v["targets"][0]["hit"] is True and v["targets"][1]["hit"] is False


def test_closed_plan_is_not_drawn():
    assert load_plan_view(_parsed({"status": "SL", "entry": 100, "original_stop": 90, "targets": [110]})) is None


def test_git_ledger_is_fallback_when_lifecycle_missing(tmp_path, monkeypatch):
    f = tmp_path / "active_order.json"
    f.write_text(json.dumps({"status": "TRAILING", "entry": 100, "original_sl": 95, "active_sl": 100,
                             "targets": [{"level": "TP1", "price": 105, "hit": True}]}))
    monkeypatch.setenv("OI_ACTIVE_ORDER_PATH", str(f))
    v = load_plan_view(_parsed())
    assert v and v["source"] == "git-ledger" and v["side"] == "LONG" and v["targets"][0]["hit"]


def test_pending_state_is_marked_pending():
    v = load_plan_view(_parsed({"status": "PENDING", "entry": 100, "original_stop": 95, "targets": [106]}))
    assert v["mode"] == "PENDING"



def test_filled_plan_overlay_preserves_fifth_target():
    targets = [110, 120, 130, 140, 150]
    view = load_plan_view(
        _parsed({"status": "RUNNING", "entry": 100, "original_stop": 90, "targets": targets})
    )
    assert view is not None
    assert [item["price"] for item in view["targets"]] == targets


def test_pending_plan_overlay_preserves_fifth_target():
    targets = [110, 120, 130, 140, 150]
    view = load_plan_view(
        _parsed({"status": "PENDING", "entry": 100, "original_stop": 90, "targets": targets})
    )
    assert view is not None
    assert [item["price"] for item in view["targets"]] == targets


def test_expired_pending_plan_is_not_drawn_even_if_git_mirror_still_says_pending():
    state = {
        "status": "PENDING",
        "entry": 100,
        "original_stop": 105,
        "side": "SHORT",
        "targets": [95, 90, 85, 80, 75],
        "expires_at_utc": "2026-12-16T07:15:00+00:00",
    }
    assert load_plan_view(_parsed(state)) is None
