"""Channel-neutral lifecycle update formatting.

Telegram receives the compact update; Discord can use the detailed payload.
Neither formatter owns plan state or outcome calculations.
"""
from __future__ import annotations

from typing import Any


def _fmt(value: Any) -> str:
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return "n/a"


def _event(state: dict[str, Any]) -> dict[str, Any]:
    value = state.get("lifecycle_event") or {}
    return value if isinstance(value, dict) else {}


def render_telegram_lifecycle_update(state: dict[str, Any]) -> str:
    event = _event(state)
    plan_id = str(state.get("plan_id") or event.get("plan_id") or "")[-8:]
    event_type = str(event.get("event_type") or state.get("lifecycle_status") or "UPDATE").upper()
    status = str(state.get("status") or "UNKNOWN").upper()
    side = str(state.get("side") or "").upper()
    entry = _fmt(state.get("entry"))
    current = _fmt(state.get("current_price"))
    r_value = state.get("r_multiple")
    r_text = _fmt(r_value) if r_value is not None else "n/a"
    labels = {
        "ENTRY_CONFIRMED": "ยืนยันเข้าแผน",
        "TP1_HIT": "แตะ TP1",
        "TP2_HIT": "แตะ TP2",
        "TP3_HIT": "แตะ TP3",
        "TP4_HIT": "แตะ TP4",
        "TP5_HIT": "แตะ TP5",
        "SL_HIT": "โดน Stop Loss",
        "BREAKEVEN": "ปิดที่ Breakeven",
        "INVALIDATED": "ยกเลิกแผนก่อนเข้า",
        "EXPIRED": "แผนหมดอายุ",
        "PLAN_CLOSED": "ปิดแผน",
    }
    headline = labels.get(event_type, event_type)
    return "\n".join([
        f"🔄 PLAN UPDATE — {headline}",
        f"Plan …{plan_id} | {side or 'UNKNOWN'} | status={status}",
        f"Entry {_fmt(entry)} | ราคา {_fmt(current)} | R={r_text}",
        "บันทึก event แล้วใน lifecycle journal; Telegram เป็นเพียง delivery surface",
    ])


def build_discord_lifecycle_payload(state: dict[str, Any]) -> dict[str, Any]:
    event = _event(state)
    return {
        "plan_id": state.get("plan_id") or event.get("plan_id"),
        "event_key": event.get("event_key"),
        "event_type": event.get("event_type"),
        "previous_status": event.get("previous_status"),
        "new_status": event.get("new_status") or state.get("lifecycle_status"),
        "legacy_status": state.get("status"),
        "side": state.get("side"),
        "route": state.get("route"),
        "entry": state.get("entry"),
        "current_price": state.get("current_price"),
        "hit_tps": state.get("hit_tps") or [],
        "r_multiple": state.get("r_multiple"),
        "early_exit_reason": state.get("early_exit_reason"),
        "evidence": event.get("evidence") or {},
        "outcome_snapshot": event.get("outcome_snapshot") or state,
    }


__all__ = ["build_discord_lifecycle_payload", "render_telegram_lifecycle_update"]
