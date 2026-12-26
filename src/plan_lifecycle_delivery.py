"""Channel-neutral lifecycle update formatting.

Telegram receives the compact update; Discord can use the detailed payload.
Neither formatter owns plan state or outcome calculations.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Any


def _fmt(value: Any) -> str:
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return "n/a"


def _time_text(value: Any) -> str:
    if value in (None, ""):
        return "ยังไม่มีเวลา Fill จาก Broker"
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return parsed.astimezone(ZoneInfo("Asia/Bangkok")).strftime("%Y-%m-%d %H:%M:%S ICT")
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _event(state: dict[str, Any]) -> dict[str, Any]:
    value = state.get("lifecycle_event") or {}
    return value if isinstance(value, dict) else {}


def _target_lines(targets: Any) -> list[str]:
    if not isinstance(targets, list):
        return []
    lines = []
    for target in sorted(
        (item for item in targets if isinstance(item, dict)),
        key=lambda item: int(item.get("target_index") or 999),
    ):
        index = target.get("target_index")
        price = target.get("avg_executed_price")
        volume = target.get("executed_volume")
        when = target.get("first_executed_at") or target.get("last_executed_at")
        deals = target.get("deal_count")
        if index is None:
            continue
        lines.append(
            f"TP{index}: {_fmt(price)} · ปิด {volume} lot · {deals or 1} deal · {_time_text(when)}"
        )
    return lines


def render_telegram_lifecycle_update(state: dict[str, Any]) -> str:
    event = _event(state)
    evidence = event.get("evidence") if isinstance(event.get("evidence"), dict) else {}
    execution_mode = str(
        state.get("execution_mode")
        or evidence.get("execution_mode")
        or "OHLC_TRIGGER_PROXY"
    ).upper()
    broker_fill_confirmed = execution_mode == "BROKER_CONFIRMED" and bool(state.get("broker_confirmed", False))
    broker_order_reported = execution_mode == "BROKER_CONFIRMED" and bool(state.get("broker_order_reported", False))
    snapshot_only = (
        broker_fill_confirmed
        and bool(state.get("snapshot_confirmed"))
        and not bool(state.get("fill_deal_confirmed"))
    )
    broker_event_confirmed = broker_fill_confirmed or broker_order_reported
    plan_id = str(state.get("plan_id") or event.get("plan_id") or "")[-8:]
    event_type = str(event.get("event_type") or state.get("lifecycle_status") or "UPDATE").upper()
    status = str(state.get("status") or "UNKNOWN").upper()
    side = str(state.get("side") or "").upper()
    current = _fmt(state.get("current_price"))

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
        "ORDER_SUBMITTED": "ส่งคำสั่งไปยัง Broker แล้ว",
        "ORDER_ACCEPTED": "Broker รับคำสั่งแล้ว — รอ Fill",
        "ORDER_REJECTED": "Broker ปฏิเสธคำสั่ง",
        "ORDER_CANCELLED": "Broker ยืนยันการยกเลิกคำสั่ง",
        "ORDER_EXPIRED": "คำสั่งหมดอายุที่ Broker",
    }
    headline = (broker_labels if broker_event_confirmed else paper_labels).get(event_type, event_type)
    if snapshot_only:
        headline = "Broker Snapshot ยืนยัน Position เปิดอยู่ — ยังไม่มีเวลา Fill จาก Deal"
    executed_targets = state.get("executed_targets") or []
    target_indices = {
        int(row.get("target_index"))
        for row in executed_targets
        if isinstance(row, dict) and row.get("target_index") is not None
    }
    if broker_fill_confirmed and event_type.startswith("TP") and event_type.endswith("_HIT"):
        try:
            required_target = int(event_type[2:event_type.index("_")])
        except (TypeError, ValueError):
            required_target = None
        if required_target is not None and required_target not in target_indices:
            headline = "Broker ยืนยันการปิดบางส่วน แต่ยังจับคู่กับ TP ตามแผนไม่ได้"
    if broker_fill_confirmed and event_type == "SL_HIT" and str(state.get("closed_by") or "").upper() != "SL":
        headline = "Broker มีการเปลี่ยนสถานะ แต่ยังไม่มีหลักฐานยืนยันว่าออกด้วย Stop Loss"

    if broker_order_reported and not broker_fill_confirmed:
        order_id = str(state.get("broker_order_id") or "ไม่ระบุ")
        requested = state.get("requested_volume")
        filled = state.get("filled_volume") or 0
        remaining = state.get("remaining_volume")
        proof = f"Order {order_id} · status {status} · ยังไม่มี Deal Fill ที่ยืนยัน"
        refs = f"Client Order {state.get('client_order_id') or 'ไม่ระบุ'}"
        volume_line = f"Requested {requested or '—'} lot · Filled {filled} lot · Remaining {remaining if remaining is not None else '—'} lot"
        pnl_line = "ยังไม่มี Position Fill หรือ Realized P&L"
        target_lines = []
        mode_line = "BROKER ORDER STATUS CONFIRMED — ยังไม่ใช่ Position Fill"
        price_line = f"ราคาอ้างอิงล่าสุด {_fmt(current)}"
    elif broker_fill_confirmed:
        order_id = str(state.get("broker_order_id") or "ไม่ระบุ")
        position_id = str(state.get("broker_position_id") or "ไม่ระบุ")
        entry_price = _fmt(state.get("avg_fill_price") or state.get("avg_entry_price"))
        fill_time = _time_text(state.get("first_fill_at"))
        filled_volume = state.get("filled_volume") or state.get("initial_volume")
        if snapshot_only:
            proof = (
                f"Broker Position Snapshot · Average Entry {entry_price} · "
                "ไม่พบประวัติ Deal เข้า จึงไม่มีเวลา Fill แรกที่ยืนยันได้"
            )
        else:
            proof = f"ราคา Fill เฉลี่ย {entry_price} · Fill แรก {fill_time} · รับจริง {filled_volume} lot"
        refs = f"Order {order_id} · Position {position_id}" if not snapshot_only else f"Position {position_id} · Order ID ไม่อยู่ใน Snapshot"
        volume_line = (
            f"ปิดสะสม {state.get('closed_volume', '—')} lot · "
            f"คงเหลือ {state.get('open_volume', '—')} lot"
        )
        pnl = state.get("realized_net_pnl")
        currency = str(state.get("currency") or "")
        pnl_line = f"Realized Net P&L {_fmt(pnl)} {currency}".strip() if pnl is not None else "Realized P&L ยังไม่มีข้อมูลจาก Deal ครบ"
        floating = state.get("floating_pnl")
        if floating is not None:
            pnl_line += f" · Floating {_fmt(floating)} {currency}".rstrip()
        target_lines = _target_lines(executed_targets)
        mode_line = "Execution Source: BROKER_CONFIRMED"
        realized_r = state.get("realized_r_multiple")
        price_line = f"ราคาล่าสุด {_fmt(current)} · Realized R={realized_r if realized_r is not None else 'ยังไม่คำนวณ'}"
    else:
        plan_entry = _fmt(state.get("entry"))
        proof = f"Entry ตามแผน {plan_entry} · เวลา OHLC แตะ {_time_text(state.get('entry_hit_at'))}"
        refs = "ไม่มี Broker Order ID / Position ID ที่ยืนยันได้"
        volume_line = "ยังไม่มีปริมาณ Fill หรือปิดสถานะจริง"
        pnl_line = "Realized P&L ยังไม่ทราบ"
        target_lines = [f"OHLC target touches: {state.get('hit_tps') or []} — ไม่ใช่การปิดจริง"]
        mode_line = "PAPER PATH ONLY — ไม่ใช่การยืนยันว่ามีออเดอร์จริง"
        price_line = f"ราคาล่าสุด {_fmt(current)}"

    return "\n".join([
        f"🔎 PLAN MONITOR — {headline}",
        f"Plan …{plan_id} | {side or 'UNKNOWN'} | state={status}",
        proof,
        refs,
        volume_line,
        pnl_line,
        *target_lines,
        price_line,
        mode_line,
        "การแตะระดับราคาไม่ถือเป็น Broker Fill หรือการปิดสถานะ",
    ])

def render_discord_lifecycle_update(state: dict[str, Any]) -> str:
    payload = build_discord_lifecycle_payload(state)
    event_type = str(payload.get("event_type") or "PLAN_UPDATE")
    broker_mode = str(payload.get("execution_mode") or "").upper() == "BROKER_CONFIRMED"
    broker_confirmed = broker_mode and bool(payload.get("broker_confirmed"))
    broker_order_reported = broker_mode and bool(payload.get("broker_order_reported"))
    snapshot_only = (
        broker_confirmed
        and bool(payload.get("snapshot_confirmed"))
        and not bool(payload.get("fill_deal_confirmed"))
    )

    if broker_confirmed:
        headline = (
            "BROKER SNAPSHOT CONFIRMED — Open Position; Fill Time Not Available"
            if snapshot_only else "BROKER CONFIRMED — Position Fill / Deal Evidence"
        )
        tp_rows = payload.get("executed_targets") or []
        target_indices = {
            int(row.get("target_index"))
            for row in tp_rows if isinstance(row, dict) and row.get("target_index") is not None
        }
        if event_type.startswith("TP") and event_type.endswith("_HIT"):
            try:
                required_target = int(event_type[2:event_type.index("_")])
            except (TypeError, ValueError):
                required_target = None
            if required_target is not None and required_target not in target_indices:
                headline = "BROKER PARTIAL CLOSE — Could not match planned TP"
        if event_type == "SL_HIT" and str(payload.get("closed_by") or "").upper() != "SL":
            headline = "BROKER POSITION UPDATE — SL reason not confirmed"

        if snapshot_only:
            fill = (
                f"Broker-reported average entry: {payload.get('avg_entry_price') or payload.get('avg_fill_price')} "
                "| first deal fill: NOT IN EVENT HISTORY"
            )
            ids = f"Position: {payload.get('broker_position_id')} | order id: not present in snapshot"
        else:
            fill = (
                f"Avg entry: {payload.get('avg_entry_price') or payload.get('avg_fill_price')} "
                f"| first fill: {payload.get('first_fill_at_ict') or _time_text(payload.get('first_fill_at'))}"
            )
            ids = f"Order: {payload.get('broker_order_id')} | Position: {payload.get('broker_position_id')}"
        volume = f"Closed: {payload.get('closed_volume')} | Remaining: {payload.get('open_volume')}"
        currency = str(payload.get("currency") or "")
        pnl = f"Realized net P&L: {payload.get('realized_net_pnl')} {currency}".strip()
        if payload.get("floating_pnl") is not None:
            pnl += f" | Floating: {payload.get('floating_pnl')} {currency}".rstrip()
        tp_lines = [] if snapshot_only else [
            f"TP{row.get('target_index')}: {row.get('avg_executed_price')} | "
            f"{row.get('executed_volume')} lot | deals={row.get('deal_count')} | "
            f"{row.get('first_executed_at_ict') or row.get('first_executed_at')}"
            for row in tp_rows if isinstance(row, dict)
        ]
        reconciliation = payload.get("reconciliation_flags") or []
        reconciliation_line = (
            "Snapshot only; historical entry/TP deal history unavailable"
            if snapshot_only else
            f"Reconciliation flags: {reconciliation}" if reconciliation else "Reconciliation: OK"
        )
        result_line = (
            "Position snapshot only; no realized trade outcome inferred"
            if snapshot_only else
            f"Realized R: {payload.get('realized_r_multiple') or 'ยังไม่คำนวณ'}"
        )
    elif broker_order_reported:
        headline = "BROKER ORDER REPORTED — Awaiting Fill"
        fill = "Position Fill: NOT CONFIRMED"
        ids = f"Broker order: {payload.get('broker_order_id')} | Client order: {payload.get('client_order_id') or 'not supplied'}"
        filled_value = payload.get("filled_volume")
        try:
            filled_text = f"{float(filled_value):.1f}" if filled_value is not None else "0.0"
        except (TypeError, ValueError):
            filled_text = str(filled_value)
        volume = (
            f"Order status: {payload.get('order_status')} | Requested: {payload.get('requested_volume')} | "
            f"Filled: {filled_text} | Remaining: {payload.get('remaining_volume') or '—'}"
        )
        pnl = "Position / realized P&L: NOT AVAILABLE — no confirmed entry deal"
        tp_lines = []
        reconciliation_line = "Reconciliation: order event only; no position fill to reconcile"
        result_line = "Not a realized trade outcome"
    else:
        headline = "PAPER PATH ONLY — OHLC level touch, not broker execution"
        fill = "Broker Fill: NOT CONFIRMED"
        ids = "Broker Order / Position ID: NOT AVAILABLE"
        volume = "Actual closed / remaining volume: UNKNOWN"
        pnl = "Actual realized / floating P&L: UNKNOWN"
        tp_lines = [f"Paper OHLC target touches: {payload.get('hit_tps') or []}"]
        reconciliation_line = "No broker reconciliation"
        result_line = "Paper outcome only; not realized R"

    return "\n".join([
        f"**TRADE PLAN LIFECYCLE — {headline}**",
        f"Event: {event_type} | Plan: {payload.get('plan_id')}",
        f"State: {payload.get('previous_status')} → {payload.get('new_status')}",
        f"Route / Side: {payload.get('route')} / {payload.get('side')}",
        fill,
        ids,
        volume,
        pnl,
        *tp_lines,
        reconciliation_line,
        result_line,
        f"Entry plan: {payload.get('entry')} | Current price: {payload.get('current_price')}",
        f"Evidence: {payload.get('evidence')}",
    ])


def build_discord_lifecycle_payload(state: dict[str, Any]) -> dict[str, Any]:
    event = _event(state)
    return {
        "plan_id": state.get("plan_id") or event.get("plan_id"),
        "execution_mode": state.get("execution_mode") or (event.get("evidence") or {}).get("execution_mode") or "OHLC_TRIGGER_PROXY",
        "broker_confirmed": bool(state.get("broker_confirmed")),
        "fill_deal_confirmed": bool(state.get("fill_deal_confirmed")),
        "snapshot_confirmed": bool(state.get("snapshot_confirmed")),
        "fill_time_status": state.get("fill_time_status") or "UNKNOWN",
        "broker_order_reported": bool(state.get("broker_order_reported")),
        "broker_order_id": state.get("broker_order_id"),
        "client_order_id": state.get("client_order_id"),
        "order_status": state.get("status"),
        "requested_volume": state.get("requested_volume"),
        "remaining_volume": state.get("remaining_volume"),
        "broker_position_id": state.get("broker_position_id"),
        "avg_fill_price": state.get("avg_fill_price"),
        "first_fill_at": state.get("first_fill_at"),
        "first_fill_at_ict": _time_text(state.get("first_fill_at")),
        "filled_volume": state.get("filled_volume"),
        "initial_volume": state.get("initial_volume"),
        "open_volume": state.get("open_volume"),
        "closed_volume": state.get("closed_volume"),
        "avg_entry_price": state.get("avg_entry_price"),
        "avg_exit_price": state.get("avg_exit_price"),
        "closed_by": state.get("closed_by"),
        "executed_targets": [
            {
                **row,
                "first_executed_at_ict": _time_text(row.get("first_executed_at")),
                "last_executed_at_ict": _time_text(row.get("last_executed_at")),
            }
            for row in (state.get("executed_targets") or [])
            if isinstance(row, dict)
        ],
        "realized_net_pnl": state.get("realized_net_pnl"),
        "realized_r_multiple": state.get("realized_r_multiple"),
        "floating_pnl": state.get("floating_pnl"),
        "currency": state.get("currency"),
        "reconciliation_flags": state.get("reconciliation_flags") or [],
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


__all__ = ["build_discord_lifecycle_payload", "render_discord_lifecycle_update", "render_telegram_lifecycle_update"]
