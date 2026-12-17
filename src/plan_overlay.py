"""Trade-plan view for charts: pending setup or the filled plan locked until it closes.

Source order
  1. ``raw_series.active_trade_state`` (Supabase-backed lifecycle, set by main.py)
  2. the Git ledger ``data/journal/active_order.json`` (survives Supabase outages)
  3. the canonical execution plan (pending setups, via tv_chart.extract_setups)
Once a plan is filled (OPEN / RUNNING / TP1_SECURED / TRAILING) it is drawn with its
ORIGINAL Entry / SL / TP geometry plus the active stop, and stays on the chart until
the lifecycle closes it.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FILLED = {"OPEN", "RUNNING", "TP1_SECURED", "TRAILING"}
PENDING = {"PENDING"}


def _num(v: Any) -> float | None:
    try:
        if v is None or isinstance(v, bool) or v == "":
            return None
        x = float(v)
        return x if x == x and abs(x) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _targets(raw: Any, hit: set[int]) -> list[dict[str, Any]]:
    out = []
    for i, t in enumerate(raw or [], 1):
        if isinstance(t, dict):
            price, is_hit = _num(t.get("price")), bool(t.get("hit")) or i in hit
        else:
            price, is_hit = _num(t), i in hit
        if price is not None:
            out.append({"label": f"TP{i}", "price": price, "hit": is_hit})
    return out[:5]


def _from_state(state: dict[str, Any], source: str) -> dict[str, Any] | None:
    status = str(state.get("status") or "NONE").upper()
    if status not in FILLED | PENDING:
        return None
    if status in PENDING:
        expires_raw = state.get("expires_at_utc")
        if not expires_raw:
            origin = state.get("origin_as_of") or state.get("created_at_ict")
            if origin:
                try:
                    from src.market_state import desk_note_schedule
                    expires_raw = desk_note_schedule(origin).get("valid_until")
                except Exception:
                    expires_raw = None
        if expires_raw:
            try:
                expiry = datetime.fromisoformat(str(expires_raw).replace("Z", "+00:00"))
                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) >= expiry.astimezone(timezone.utc):
                    return None
            except (TypeError, ValueError):
                pass
    entry = _num(state.get("entry"))
    stop = _num(state.get("original_stop") if state.get("original_stop") is not None else state.get("original_sl"))
    if stop is None:
        stop = _num(state.get("stop"))
    active_stop = _num(state.get("active_stop"))
    hit = {int(x) for x in (state.get("hit_tps") or []) if str(x).isdigit()}
    targets = _targets(state.get("targets"), hit)
    if entry is None or stop is None or not targets:
        return None
    side = str(state.get("side") or "").upper()
    if not side.startswith(("LONG", "SHORT", "BUY", "SELL")):
        side = "LONG" if targets[0]["price"] > entry else "SHORT"
    side = "LONG" if side.startswith(("LONG", "BUY")) else "SHORT"
    return {
        "mode": "FILLED" if status in FILLED else "PENDING", "status": status, "side": side,
        "entry": entry, "stop": stop, "active_stop": active_stop if active_stop not in (None, stop) else None,
        "targets": targets, "r": _num(state.get("unrealized_r")),
        "entry_time": state.get("entry_hit_at") or state.get("triggered_at_ict"),
        "plan_id": state.get("plan_id"), "source": source,
    }


def _ledger_path() -> Path:
    return Path(os.getenv("OI_ACTIVE_ORDER_PATH", "data/journal/active_order.json"))


def load_plan_view(parsed: dict[str, Any]) -> dict[str, Any] | None:
    raw = (parsed or {}).get("raw_series") or {}
    state = raw.get("active_trade_state")
    if isinstance(state, dict):
        view = _from_state(state, "lifecycle")
        if view:
            return view
    try:
        data = json.loads(_ledger_path().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            view = _from_state(data, "git-ledger")
            if view:
                return view
    except (OSError, ValueError):
        pass
    try:
        from src.tv_chart import extract_setups

        setups = extract_setups(parsed, min_rr=None)
    except Exception:
        setups = []
    if setups:
        s = setups[0]
        return {
            "mode": "PENDING", "status": "PENDING" if not s.get("confirmed") else "CONFIRMED", "side": s["side"],
            "entry": s["entry"], "stop": s["stop"], "active_stop": None,
            "targets": [{"label": f"TP{i}", "price": t, "hit": False} for i, t in enumerate(s["targets"][:5], 1)],
            "r": None, "entry_time": None, "plan_id": None, "source": "canonical-plan",
        }
    return None
