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


def _time_text(value: Any) -> str:
    return str(value).strip() if value not in (None, "") else "ยังไม่มีเวลา Fill จาก Broker"


def _event(state: dict[str, Any]) -> dict[str, Any]:
    value = state.get("lifecycle_event") or {}
    return value if isinstance(value, dict) else {}


def render_telegram_lifecycle_update(state: dict[str, Any]) -> str:
    event = _event(state)
    evidence = event.get("evidence") if isinstance(event.get("evidence"), dict) else {}
    execution_mode = str(
        state.get("execution_mode")
        or evidence.get("execution_mode")
        or "OHLC_TRIGGER_PROXY"
    ).upper()
    broker_confirmed = execution_mode == "BROKER_CONFIRMED" and bool(state.get("broker_confirmed", True))
    plan_id = str(state.get("plan_id") or event.get("plan_id") or "")[-8:]
    event_type = str(event.get("event_type") or state.get("lifecycle_status") or "UPDATE").upper()
    status = str(state.get("status") or "UNKNOWN").upper()
    side = str(state.get("side") or "").upper()
    current = _fmt(state.get("current_price"))
    r_value = state.get("r_multiple")
    r_text = _fmt(r_value) if r_value is not None and broker_confirmed else "ยังไม่ใช่ Realized R"

    paper_labels = {
        "ENTRY_CONFIRMED": "ราคาเดินถึง Entry ตาม OHLC — ยังไม่ยืนยัน Fill",
        "TP1_HIT": "ราคาแตะระดับ TP1 ตาม OHLC — ยังไม่ยืนยันการปิดจริง",
        "TP2_HIT": "ราคาแตะระดับ TP2 ตาม OHLC — ยังไม่ยืนยันการปิดจริง",
        "TP3_HIT": "ราคาแตะระดับ TP3 ตาม OHLC — ยังไม่ยืนยันการปิดจริง",
        "TP4_HIT": "ราคาแตะระดับ TP4 ตาม OHLC — ยังไม่ยืนยันการปิดจริง",
        "TP5_HIT": "ราคาแตะระดับ TP5 ตาม OHLC — ยังไม่ยืนยันการปิดจริง",
        "SL_HIT": "ราคาแตะระดับ Stop ตาม OHLC — ยังไม่ยืนยันว่า Broker ปิดแล้ว",
        "BREAKEVEN": "ราคาแตะระดับ Breakeven ตาม OHLC — ยังไม่ยืนยันการปิดจริง",
        "INVALIDATED": "แผนถูกยกเลิกจากเงื่อนไขตลาด",
        "EXPIRED": "แผนหมดอายุ",
        "PLAN_CLOSED": "ปิดการติดตามแผน",
    }
    broker_labels = {
        "ENTRY_CONFIRMED": "Broker ยืนยันการ Fill",
        "TP1_HIT": "Broker ยืนยันการปิดที่ TP1",
        "TP2_HIT": "Broker ยืนยันการปิดที่ TP2",
        "TP3_HIT": "Broker ยืนยันการปิดที่ TP3",
        "TP4_HIT": "Broker ยืนยันการปิดที่ TP4",
        "TP5_HIT": "Broker ยืนยันการปิดที่ TP5",
        "SL_HIT": "Broker ยืนยันการปิดด้วย Stop Loss",
        "BREAKEVEN": "Broker ยืนยันการปิดที่ Breakeven",
        "INVALIDATED": "แผนถูกยกเลิกก่อนมี Fill",
        "EXPIRED": "คำสั่งหมดอายุ",
        "PLAN_CLOSED": "ปิดแผน",
    }
    labels = broker_labels if broker_confirmed else paper_labels
    headline = labels.get(event_type, event_type)
    if broker_confirmed:
        fill_time = str(state.get("first_fill_at") or state.get("entry_hit_at") or "ไม่ระบุเวลา")
        fill_price = _fmt(state.get("avg_fill_price") or state.get("avg_entry_price"))
        order_id = str(state.get("broker_order_id") or "ไม่ระบุ")
        position_id = str(state.get("broker_position_id") or "ไม่ระบุ")
        volume = _fmt(state.get("filled_volume") or state.get("initial_volume"))
        proof = f"Fill {fill_price} · เวลา {fill_time} · Volume {volume}"
        refs = f"Order {order_id} · Position {position_id}"
        mode_line = "Execution Source: BROKER_CONFIRMED"
        price_line = f"ราคาอ้างอิงล่าสุด {_fmt(current)} · Realized R={r_text}"
    else:
        plan_entry = _fmt(state.get("entry"))
        proof = f"Entry ตามแผน {plan_entry} · เวลา OHLC แตะ {_time_text(state.get('entry_hit_at'))}"
        refs = "ไม่มี Broker Order ID / Position ID ที่ยืนยันได้"
        mode_line = "PAPER PATH ONLY — ไม่ใช่การยืนยันว่ามีออเดอร์จริง"
        price_line = f"ราคาล่าสุด {_fmt(current)} · Realized P&L ยังไม่ทราบ"

    return "\n".join([
        f"🔎 PLAN MONITOR — {headline}",
        f"Plan …{plan_id} | {side or 'UNKNOWN'} | state={status}",
        proof,
        refs,
        price_line,
        mode_line,
        "การแตะระดับราคาไม่ถือเป็น Broker Fill หรือการปิดสถานะ",
    ])


def build_discord_lifecycle_payload(state: dict[str, Any]) -> dict[str, Any]:
    event = _event(state)
    return {
        "plan_id": state.get("plan_id") or event.get("plan_id"),
        "execution_mode": state.get("execution_mode") or (event.get("evidence") or {}).get("execution_mode") or "OHLC_TRIGGER_PROXY",
        "broker_confirmed": bool(state.get("broker_confirmed")),
        "broker_order_id": state.get("broker_order_id"),
        "broker_position_id": state.get("broker_position_id"),
        "avg_fill_price": state.get("avg_fill_price"),
        "first_fill_at": state.get("first_fill_at"),
        "filled_volume": state.get("filled_volume"),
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
