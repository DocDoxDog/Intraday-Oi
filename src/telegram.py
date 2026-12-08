"""Telegram delivery and presentation for the GOLD Market Analyst."""

from __future__ import annotations

import html
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

import requests

from src.customer_narrative import build_customer_narrative
from src.customer_narrative_writer import build_human_article
from src.market_state import desk_note_schedule
from src.telegram_delivery import post_json_with_retry


TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"
TELEGRAM_PHOTO_API = "https://api.telegram.org/bot{token}/sendPhoto"
BANGKOK_TZ = timezone(timedelta(hours=7))
MAX_MESSAGE_LEN = 3900


def _thai_datetime_str(dt: datetime | None = None) -> str:
    months = [
        "", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
        "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
    ]
    dt = (dt or datetime.now(timezone.utc)).astimezone(BANGKOK_TZ)
    return f"วันที่ {dt.day} {months[dt.month]} {dt.year + 543} | เวลา {dt:%H:%M} น."


def _escape(value: object) -> str:
    return html.escape(str(value or "-"), quote=False)


def _show(value: object, digits: int = 2) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, (int, float)):
        return f"{float(value):,.{digits}f}"
    text = str(value).strip()
    try:
        return f"{float(text):,.{digits}f}"
    except ValueError:
        return text


def _pending_condition(order: dict) -> str:
    order_type = str(order.get("order_type") or "").upper()
    return {
        "BUY_LIMIT": "ย่อถึงขอบล่างแล้วเห็นแรงรับ",
        "SELL_LIMIT": "ขึ้นทดสอบขอบบนแล้วถูกกดกลับ",
        "BUY_STOP": "ทะลุขอบบนแล้วราคายืนเหนือได้",
        "SELL_STOP": "หลุดขอบล่างแล้วราคายืนต่ำได้",
    }.get(order_type, "ผ่านเงื่อนไขของ route ก่อนเข้า")


def _collect_pending_orders(execution: dict) -> list[dict]:
    pending = [
        x for x in (execution.get("pending_orders") or [])
        if isinstance(x, dict) and x.get("entry") is not None and x.get("stop") is not None
    ]
    if pending:
        return pending

    # Some delivery paths carry route objects but not the compact list.
    # Reuse only source-derived geometry; never invent Entry/SL/TP here.
    for key in ("long_support", "short_rejection", "long_reclaim", "short_breakdown"):
        candidate = execution.get(key)
        if not isinstance(candidate, dict):
            continue
        if not candidate.get("pending_order_ready") or not candidate.get("worthwhile", True):
            continue
        entry = candidate.get("trigger") or candidate.get("entry_reference") or candidate.get("entry")
        stop = candidate.get("stop")
        if entry is None or stop is None:
            continue
        pending.append({
            "route": candidate.get("route"),
            "side": candidate.get("side"),
            "order_type": candidate.get("order_type"),
            "entry": entry,
            "stop": stop,
            "targets": candidate.get("targets") or [],
            "rr": candidate.get("rr") or [],
            "state": candidate.get("state"),
            "risk_status": candidate.get("risk_plan_status"),
            "risk_warning": candidate.get("risk_plan_warning"),
            "worthwhile": candidate.get("worthwhile", True),
        })
    return pending


def _text(value: object) -> str:
    return str(value or "-").strip()


def _chunk(text: str, limit: int = MAX_MESSAGE_LEN) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        chunks.append(rest)
    return chunks


def _clean_article_text(value: object) -> str:
    """Remove raw telemetry/data-dump fragments from the customer article."""
    text = str(value or "").strip()
    if not text:
        return ""
    kept: list[str] = []
    for paragraph in re.split(r"\n\s*\n", text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if re.match(r"^(?:1H|2H|TODAY|YESTERDAY)\s*:", paragraph, flags=re.IGNORECASE):
            continue
        if re.match(r"^(?:OI|GEX|IV|TECHNICAL|MACRO|NEWS)\s*:", paragraph, flags=re.IGNORECASE):
            continue
        kept.append(paragraph)
    unique: list[str] = []
    seen: set[str] = set()
    for paragraph in kept:
        key = re.sub(r"\s+", " ", paragraph).strip().lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(paragraph)
    return "\n\n".join(unique)


def _single_line(value: object) -> str:
    """Flatten analyst prose into one Desk Note line without raw telemetry."""  # [run-live] verify placeholder filter
    text = _clean_article_text(value)
    text = re.sub(r"(?:^|\n)(?:NOW|CHANGE|CAUSE|CONFLICT|ACTION)\s*[:\-]?", " ", text, flags=re.IGNORECASE)
    # Customer-facing copy must never expose unresolved telemetry placeholders.
    text = re.sub(r"\bUNKNOWN\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\bN/?A\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*บริเวณ\s*(?=แล้ว|และ|แต่|ก่อน|หลัง|$)", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _note_levels(parsed: dict, ai_result: dict) -> tuple[list[float], list[float]]:
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    market_map = ai_result.get("market_map") or {}
    level_sources = [
        market_map.get("R1"), market_map.get("R2"),
        market_map.get("S1"), market_map.get("S2"),
        (state.get("levels") or {}).get("resistance_current"),
        (state.get("levels") or {}).get("support_current"),
        (state.get("levels") or {}).get("resistance_main"),
        (state.get("levels") or {}).get("support_main"),
        (state.get("levels") or {}).get("gamma_wall_up_next"),
        (state.get("levels") or {}).get("gamma_wall_down_next"),
        *((state.get("levels") or {}).get("gamma_wall_up_chain") or [])[:3],
        *((state.get("levels") or {}).get("gamma_wall_down_chain") or [])[:3],
    ]
    resist = []
    support = []
    current = parsed.get("cfd_price")
    try:
        current_f = float(current) if current is not None else None
    except (TypeError, ValueError):
        current_f = None
    for value in level_sources:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if current_f is None or number > current_f:
            if number not in resist:
                resist.append(number)
        elif number < current_f:
            if number not in support:
                support.append(number)
    return sorted(resist)[:2], sorted(support, reverse=True)[:2]


def _format_analysis_message(parsed: dict, ai_result: dict) -> str:
    """Render the canonical customer narrative with deterministic execution context."""  # [run-live] full contract verification
    observed = parsed.get("observed_at") or parsed.get("retrieved_at")
    schedule = ai_result.get("desk_note_context") or desk_note_schedule(observed)
    slot = str(schedule.get("slot") or "-")
    valid_until = str(ai_result.get("valid_until_label") or schedule.get("valid_until_label") or "-")

    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    gamma = state.get("gamma") or {}
    liquidity = state.get("liquidity") or {}
    decision = state.get("decision") or {}
    levels = state.get("levels") or {}

    def n(v):
        try:
            return float(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None

    def s(v, d=2):
        x = n(v)
        return f"{x:,.{d}f}" if x is not None else "-"

    cfd = n(parsed.get("cfd_price"))
    fut = n(parsed.get("future_price"))
    basis = n(parsed.get("basis_diff"))
    iv = n(parsed.get("vol"))
    dte = n(parsed.get("dte"))

    # Execution uses nearest structural boundaries; true option walls stay in
    # the evidence layer and must not silently replace a collision-safe map.
    put_wall = n(levels.get("support_current"))
    call_wall = n(levels.get("resistance_current"))

    structural = str(
        decision.get("structural_bias")
        or ai_result.get("structural_bias")
        or ai_result.get("bias")
        or "MIXED"
    ).upper()
    b = "BEARISH" if structural in {"SELL", "BEARISH"} else "BULLISH" if structural in {"BUY", "BULLISH"} else "MIXED"

    narrative = build_customer_narrative(parsed, ai_result)
    story = build_human_article(parsed, narrative, ai_result).strip()
    if not story:
        story = _single_line(
            ai_result.get("market_overview")
            or ai_result.get("liquidity_story")
            or ai_result.get("what")
            or ""
        )
    if not story:
        story = f"ราคาปัจจุบันอยู่แถว {s(cfd)} และยังรอการตอบสนองที่ระดับสำคัญ"

    # Preserve explicitly supplied analyst fields when deterministic canonical
    # evidence is sparse, and keep the liquidity event visible in the customer note.
    legacy_parts = []
    if not (raw.get("market_state") or {}):
        for key in ("what", "why"):
            value = _single_line(ai_result.get(key))
            if value:
                legacy_parts.append(value)
    if legacy_parts:
        story = "\n\n".join(legacy_parts)
    liquidity_gate = str(liquidity.get("gate") or "").upper()
    preferred_event = str(liquidity.get("preferred_event") or "").upper()
    wait_event = {
        "BUY_SIDE_SWEEP": "การกวาดสภาพคล่องฝั่งซื้อ",
        "SELL_SIDE_SWEEP": "การกวาดสภาพคล่องฝั่งขาย",
    }.get(preferred_event)
    if wait_event:
        if liquidity_gate in {"WAITING", "SWEEP_PENDING"} and f"กำลังรอ{wait_event}" not in story:
            story = f"{story}\n\nตอนนี้กำลังรอ{wait_event}"
        elif liquidity_gate == "SWEEP_DETECTED" and wait_event not in story:
            story = f"{story}\n\nเกิด{wait_event}แล้ว ให้ดูการตอบสนองของราคาต่อระดับสำคัญต่อ";


    in_range = (
        cfd is not None
        and put_wall is not None
        and call_wall is not None
        and put_wall < cfd < call_wall
    )
    next_up = n(levels.get("gamma_wall_up_next"))
    next_down = n(levels.get("gamma_wall_down_next"))

    # Trade wording comes only from the canonical execution plan.
    # Presentation must never invent a route from walls/in-range state.
    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    primary_setup = execution.get("primary_setup") or {}
    primary_state = str(primary_setup.get("state") or "").upper()
    primary_side = str(primary_setup.get("side") or "").upper()
    permission = str(execution.get("trade_permission") or "").upper()
    primary_execution_ready = bool(primary_setup.get("execution_ready"))
    primary_ready = primary_execution_ready and permission == "ENTER_CONDITION_SATISFIED"

    def _plan_numbers():
        trigger = n(primary_setup.get("trigger") or primary_setup.get("entry_reference") or primary_setup.get("entry"))
        stop = n(primary_setup.get("stop"))
        targets = [n(x) for x in (primary_setup.get("targets") or []) if n(x) is not None]
        return trigger, stop, targets

    trigger, stop, targets = _plan_numbers()
    pending_orders = _collect_pending_orders(execution)
    wait_range = str(execution.get("preferred_setup") or "").upper() == "WAIT_RANGE"
    if str(primary_setup.get("route") or "").upper() == "WAIT_RANGE":
        wait_range = True

    if pending_orders:
        parts = []
        for order in (pending_orders[:2] if not wait_range else pending_orders[:4]):
            order_type = str(order.get("order_type") or "").upper()
            entry = n(order.get("entry"))
            sl = n(order.get("stop"))
            tps = [n(x) for x in (order.get("targets") or [])[:4] if n(x) is not None]
            if entry is None or sl is None:
                continue
            text = f"{order_type} {s(entry)} | SL {s(sl)}"
            if tps:
                text += " | " + " | ".join(f"TP{i} {s(tp)}" for i, tp in enumerate(tps, 1))
            if wait_range:
                text += f" | เงื่อนไข: {_pending_condition(order)}"
            parts.append(text)
        if wait_range:
            plan = "แผน: WAIT RANGE — " + " • ".join(parts) if parts else "แผน: WAIT RANGE"
        else:
            plan = "แผน: " + " • ".join(parts) if parts else "แผน: รอเงื่อนไขจาก execution plan ก่อนเลือกฝั่ง"
    elif wait_range:
        plan = "แผน: WAIT RANGE — รอให้ขอบกรอบถูกทดสอบ"
    elif primary_setup and primary_side in {"LONG", "SHORT"}:
        action = "BUY" if primary_side == "LONG" else "SELL"
        if permission == "ENTER_CONDITION_SATISFIED" and primary_execution_ready and trigger is not None and stop is not None and targets:
            plan = f"แผน: {action} {s(trigger)} | SL {s(stop)} | TP {s(targets[0])}"
        elif trigger is not None:
            pending_parts = [f"Pending {action} {s(trigger)}"]
            if stop is not None:
                pending_parts.append(f"SL {s(stop)}")
            if targets:
                pending_parts.append(f"TP {s(targets[0])}")
            plan = "แผน: " + " | ".join(pending_parts) + " — รอเงื่อนไขตามแผน"
        else:
            plan = "แผน: รอเงื่อนไขจาก execution plan ก่อนเลือกฝั่ง"
    else:
        plan = "แผน: รอเงื่อนไขจาก execution plan ก่อนเลือกฝั่ง"

    lines = [
        f"<b>GOLD MARKET — {slot}</b>",
        _escape(f"CFD {s(cfd)} | FUT. {s(fut)} | BASIS {s(basis)} | IV {s(iv)}%"),
        _escape(f"DTE. {s(dte)}"),
    ]
    # Preserve blank lines so the desk note reads as a compact article:
    # thesis -> evidence -> mechanism -> action, rather than a telemetry list.
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", story) if p.strip()]
    for paragraph in paragraphs:
        lines.append(_escape(paragraph))
        lines.append("")
    
    lines.append(_escape(plan))
    lines.append(_escape(f"ใช้ได้ถึง: {valid_until}"))
    return "\n".join(lines)

def _friendly_regime(state: dict, ai_result: dict) -> str:
    from src.customer_narrative import _friendly_regime as _map_regime
    return _map_regime(ai_result.get("market_regime") or (state.get("regime") or {}).get("regime") or "UNKNOWN")


def _friendly_bias(value: object) -> str:
    from src.customer_narrative import _friendly_bias as _map_bias
    return _map_bias(value)


def _format_levels_message(parsed: dict, ai_result: dict) -> str:
    """Show real structural nodes in descending price order."""
    raw=parsed.get("raw_series") or {}
    path=ai_result.get("structural_path") or (raw.get("market_flow") or {}).get("path") or (raw.get("market_state") or {}).get("path") or {}
    nodes=list(path.get("nodes") or (ai_result.get("market_map") or {}).get("structural_nodes") or [])
    current=path.get("current_price") or parsed.get("cfd_price")
    priced=[]
    for n in nodes:
        try:
            level=float(n.get("level",n) if isinstance(n,dict) else n)
        except (TypeError,ValueError):
            continue
        priced.append((level,n))
    priced=sorted({round(level,5):n for level,n in priced}.items(),reverse=True)
    lines=["<b>📍 KEY LEVELS — จุดสำคัญของตลาด</b>"]
    if current is not None: lines.append(f"ราคาปัจจุบัน • <b>{_show(current)}</b>")
    if not priced:
        lines.append("ยังไม่มีจุดสำคัญที่ข้อมูลยืนยันได้")
        return "\n".join(lines)
    for level,n in priced:
        if isinstance(n,dict):
            role=str(n.get("role") or n.get("node_type") or "จุดสำคัญ").replace("_"," ").lower()
        else:
            role="จุดสำคัญ"
        side="เหนือราคา" if current is not None and level>float(current) else "ใต้ราคา"
        lines.append(f"{'↑' if side=='เหนือราคา' else '↓'} <b>{_show(level)}</b> • {role}")
    return "\n".join(lines)

def _format_path_message(parsed: dict, ai_result: dict) -> str:
    """Compact conditional path used when a separate path block is requested."""
    raw=parsed.get("raw_series") or {}
    path=ai_result.get("structural_path") or ((raw.get("market_flow") or {}).get("path")) or ((raw.get("market_state") or {}).get("path")) or {}
    if not isinstance(path,dict) or path.get("status")=="UNKNOWN":
        return ""
    current=path.get("current_price") or parsed.get("cfd_price")
    up=path.get("upper_node") or {}
    down=path.get("lower_node") or {}
    nu=path.get("next_up") or {}
    nd=path.get("next_down") or {}
    lines=["<b>🧭 CONDITIONAL MARKET PATH</b>",f"ตอนนี้ • <b>{_show(current)}</b>"]
    if up.get("level") is not None:
        lines.append(f"ถ้าผ่าน <b>{_show(up['level'])}</b> และยืนได้ → <b>{_show(nu.get('level'))}</b>" if nu.get("level") is not None else f"ถ้าผ่าน <b>{_show(up['level'])}</b> → รอดู node ถัดไป")
        lines.append(f"ถ้าไม่ผ่าน → กลับเข้าโซนเดิม")
    if down.get("level") is not None:
        lines.append(f"ถ้าหลุด <b>{_show(down['level'])}</b> และยืนต่ำกว่า → <b>{_show(nd.get('level'))}</b>" if nd.get("level") is not None else f"ถ้าหลุด <b>{_show(down['level'])}</b> → รอดู node ถัดไป")
        lines.append(f"ถ้าหลุดแล้ว reclaim → กลับเข้าโซนเดิม")
    return "\n".join(lines)

def _format_trade_plan_message(parsed: dict, ai_result: dict) -> str:
    """Render actionable pending orders or the confirmed execution plan."""
    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    pending_orders = _collect_pending_orders(execution)
    schedule = ai_result.get("desk_note_context") or desk_note_schedule(
        parsed.get("observed_at") or parsed.get("retrieved_at")
    )
    valid_until = str(ai_result.get("valid_until_label") or schedule.get("valid_until_label") or "-")

    wait_range = str(execution.get("preferred_setup") or "").upper() == "WAIT_RANGE"
    primary_route = str((execution.get("primary_setup") or {}).get("route") or "").upper()
    if primary_route == "WAIT_RANGE":
        wait_range = True

    if pending_orders and str(execution.get("trade_permission") or "").upper() == "PLACE_PENDING_ORDERS":
        # A pending route is a conditional plan, not a live fill. Keep the
        # customer-facing contract close to the desk note: show the trigger
        # and condition, but do not expose SL/TP until the execution/risk gate
        # is actually satisfied.
        primary_order = pending_orders[0]
        order_type = str(primary_order.get("order_type") or "").upper()
        entry = primary_order.get("entry")
        if entry is not None:
            side = str(primary_order.get("side") or "").upper()
            title = "BUY" if side.startswith("LONG") else "SELL" if side.startswith("SHORT") else order_type
            emoji = "🟢" if title == "BUY" else "🔴" if title == "SELL" else "🟡"
            route = str(primary_order.get("route") or "").upper()
            route_label = {
                "BUY_BREAKOUT": "เบรกแนวต้าน → รีเทสต์แล้วยืนได้",
                "LONG_RECLAIM": "เบรกแนวต้าน → รีเทสต์แล้วยืนได้",
                "BUY_SUPPORT": "รับแนวรับ → มีแรงตอบสนองขึ้น",
                "LONG_SUPPORT": "รับแนวรับ → มีแรงตอบสนองขึ้น",
                "SELL_REJECTION": "ต้านไม่ผ่าน → กลับตัวลง",
                "SHORT_REJECTION": "ต้านไม่ผ่าน → กลับตัวลง",
                "SELL_BREAKDOWN": "หลุดแนวรับ → รีเทสต์ไม่ผ่าน",
                "SHORT_BREAKDOWN": "หลุดแนวรับ → รีเทสต์ไม่ผ่าน",
            }.get(route, "รอเงื่อนไขตาม route")

            action = str(primary_order.get("action") or "").strip()
            action_map = {
                "เบรกและยืนเหนือโซน → รีเทสต์ไม่หลุด → BUY": "เบรกต้าน → รีเทสต์แล้วไม่หลุด → M5 ทำโครงสร้างขึ้นต่อ",
                "แตะโซนรับ → มีแรงตอบสนองราคา → M5 BOS ขึ้น → BUY": "แตะรับ → มีแรงตอบสนอง → M5 ทำโครงสร้างขึ้นต่อ",
                "เด้งกลับต้าน → rejection → M5 BOS ลง → SELL": "ขึ้นทดสอบต้าน → ถูกปฏิเสธ → M5 ทำโครงสร้างลงต่อ",
                "หลุดแนวรับ → รีเทสต์ไม่ผ่าน → M5 BOS ลง → SELL": "หลุดแนวรับ → รีเทสต์ไม่ผ่าน → M5 ทำโครงสร้างลงต่อ",
            }
            condition = action_map.get(action) or _pending_condition(primary_order)
            risk_status = str(
                primary_order.get("risk_status")
                or primary_order.get("risk_plan_status")
                or ""
            ).upper()
            execution_ready = bool(
                primary_order.get("execution_ready")
                and str(execution.get("trade_permission") or "").upper() == "ENTER_CONDITION_SATISFIED"
            )

            lines = [
                "<b>🎯 TRADE PLAN</b>",
                f"{emoji} <b>{_escape(title)} — {_escape(route_label)}</b>",
                "สถานะ <b>พร้อมวาง Pending แต่ยังไม่ควรเข้าเทรด</b>",
                f"คำสั่งรอ: <b>{_escape(order_type)}</b> ที่ <b>{_escape(_show(entry))}</b>",
                f"ทางเข้า: {_escape(condition)}",
            ]
            if execution_ready and risk_status == "PASS":
                stop = primary_order.get("stop")
                targets = [x for x in (primary_order.get("targets") or []) if x is not None][:4]
                if stop is not None:
                    lines.append(f"SL <b>{_escape(_show(stop))}</b>")
                for i, tp in enumerate(targets, 1):
                    lines.append(f"TP{i} <b>{_escape(_show(tp))}</b>")
            else:
                lines.append("ยังไม่ส่ง Entry/SL/TP จนกว่าเงื่อนไขราคากับ Risk Gate จะผ่านครบ")
            lines.append(f"ใช้ได้ถึง <b>{_escape(valid_until)}</b>")
            return "\n".join(lines)

        return "<b>🎯 TRADE PLAN</b>\nรอดู — pending route ยังไม่มี trigger ที่ใช้ได้"

    # WAIT_RANGE is a state, not a direction. If pending routes exist,
    # never fall through to a single BUY/SELL primary route for presentation.
    if wait_range:
        if pending_orders:
            lines = [
                "<b>🎯 TRADE PLAN</b>",
                "WAIT RANGE — รอให้ขอบกรอบถูกทดสอบ; ใช้ pending ตามเงื่อนไข",
            ]
            for idx, order in enumerate(pending_orders[:4], 1):
                order_type = str(order.get("order_type") or "").upper()
                entry = order.get("entry")
                stop = order.get("stop")
                targets = [x for x in (order.get("targets") or []) if x is not None][:4]
                if entry is None or stop is None:
                    continue
                lines.append(f"🟡 <b>{_escape(order_type)} {_show(entry)}</b>")
                lines.append(f"SL <b>{_escape(_show(stop))}</b>")
                for i, tp in enumerate(targets, 1):
                    lines.append(f"TP{i} <b>{_escape(_show(tp))}</b>")
                lines.append(f"เงื่อนไข: {_escape(_pending_condition(order))}")
                if idx < min(4, len(pending_orders)):
                    lines.append("—")
            lines.append("ยังไม่เลือกฝั่งหลักจนกว่าจะมี trigger ตาม route; ใช้เฉพาะแผนที่ผ่าน 1R และ Risk Gate.")
            lines.append(f"ใช้ได้ถึง <b>{_escape(valid_until)}</b>")
            return "\n".join(lines)
        return "<b>🎯 TRADE PLAN</b>\nWAIT RANGE — ยังไม่มี geometry สำหรับ pending order"

    primary = execution.get("primary_setup")
    legacy_fallback = False

    if not isinstance(primary, dict):
        legacy_fallback = True
        # Legacy payloads may expose only route arrays. Keep the customer contract
        # conservative: without an explicit execution gate, never publish fills.
        bias = str(ai_result.get("structural_bias") or ai_result.get("bias") or "").upper()
        preferred = "SHORT" if bias == "BEARISH" else "LONG" if bias == "BULLISH" else ""
        candidates = [x for x in (execution.get("routes") or []) if isinstance(x, dict)]
        primary = next(
            (x for x in candidates if str(x.get("side") or "").upper().startswith(preferred)),
            candidates[0] if candidates else None,
        )

    if not isinstance(primary, dict):
        return "<b>🎯 TRADE PLAN</b>\nรอดู — ยังไม่มีแผนหลักที่ยืนยันได้"

    side = str(primary.get("side") or "").upper()
    title = "BUY" if side.startswith("LONG") else "SELL" if side.startswith("SHORT") else side
    emoji = "🟢" if title == "BUY" else "🔴" if title == "SELL" else "⚪"

    state_name = str(primary.get("state") or "").upper()
    permission = str(execution.get("trade_permission") or "").upper()
    primary_execution_ready = bool(primary.get("execution_ready"))
    execution_ready = primary_execution_ready and permission == "ENTER_CONDITION_SATISFIED"

    if not execution_ready:
        event_raw = (
            primary.get("preferred_liquidity_event")
            or primary.get("event_required")
            or ""
        )
        event_map = {
            "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
            "BUY_SIDE_LIQUIDITY": "สภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_LIQUIDITY": "สภาพคล่องฝั่งขาย",
        }
        event = event_map.get(str(event_raw).upper())
        route = str(primary.get("route") or primary.get("strategy") or "").upper()
        route_label = {
            "SHORT_BREAKDOWN": "หลุดแนวรับ → รีเทสต์ไม่ผ่าน",
            "SELL_BREAKDOWN": "หลุดแนวรับ → รีเทสต์ไม่ผ่าน",
            "SHORT_REJECTION": "ต้านไม่ผ่าน → กลับตัวลง",
            "SELL_REJECTION": "ต้านไม่ผ่าน → กลับตัวลง",
            "LONG_RECLAIM": "เบรกแนวต้าน → รีเทสต์แล้วยืนได้",
            "BUY_BREAKOUT": "เบรกแนวต้าน → รีเทสต์แล้วยืนได้",
            "LONG_SUPPORT": "รับแนวรับ → มีแรงตอบสนองขึ้น",
            "BUY_SUPPORT": "รับแนวรับ → มีแรงตอบสนองขึ้น",
            "BREAKOUT_RETEST": "เบรกแล้วรีเทสต์",
            "REVERSAL / FAILED_RETEST": "กลับตัวหลังผ่านระดับไม่สำเร็จ",
            "SQUEEZE_RETEST": "Squeeze → รอ retest โซน",
            "REVERSAL": "กลับตัว",
        }.get(route, "รอพฤติกรรมราคาตามแผน")
        state_label = {
            "PENDING_LIQUIDITY_SWEEP": "รอการกวาดสภาพคล่อง",
            "WAIT_LIQUIDITY_SWEEP": "รอการกวาดสภาพคล่อง",
            "TRIGGERED_WAIT_CONFIRMATION": "แตะระดับแล้ว — รอพฤติกรรมราคาที่ระดับ",
            "TRIGGERED_WAIT_RISK_REWARD": "แตะระดับแล้ว — รอตรวจความเสี่ยง",
            "ARMED": "เข้าใกล้จุดเข้า — ยังไม่ครบเงื่อนไข",
            "APPROACHING": "ราคาเข้าใกล้โซน",
            "IN_ZONE": "อยู่ในโซน — รอเงื่อนไขเข้า",
            "NO_TRADE": "ยังไม่ควรเข้าเทรด",
        }.get(state_name, "รอเงื่อนไขเข้า")
        trigger = primary.get("trigger") or primary.get("entry_reference")
        action = str(primary.get("action") or "").strip()
        if action:
            action_map = {
                "หลุดแนวรับ → รีเทสต์ไม่ผ่าน → M5 BOS ลง → SELL": "หลุดแนวรับ → รีเทสต์ไม่ผ่าน → M5 ทำโครงสร้างลงต่อ",
                "เด้งกลับต้าน → rejection → M5 BOS ลง → SELL": "ขึ้นทดสอบต้าน → ถูกปฏิเสธ → M5 ทำโครงสร้างลงต่อ",
                "เบรกและยืนเหนือโซน → รีเทสต์ไม่หลุด → BUY": "เบรกต้าน → รีเทสต์แล้วไม่หลุด → M5 ทำโครงสร้างขึ้นต่อ",
                "แตะโซนรับ → มีแรงตอบสนองราคา → M5 BOS ขึ้น → BUY": "แตะรับ → มีแรงตอบสนอง → M5 ทำโครงสร้างขึ้นต่อ",
            }
            action = action_map.get(action, action)
        lines = [
            "<b>🎯 TRADE PLAN</b>",
            f"{emoji} <b>{title or 'รอดู'}</b> — {_escape(route_label)}",
            f"สถานะ <b>{_escape(state_label)}</b>",
        ]
        if trigger is not None:
            if primary.get("order_type"):
                lines.append(f"คำสั่งรอ: <b>{_escape(str(primary.get('order_type')))}</b> ที่ <b>{_escape(_show(trigger))}</b>")
            else:
                lines.append(f"โซนสำคัญ <b>{_escape(_show(trigger))}</b>")
        if action:
            lines.append(f"ทางเข้า: {_escape(action)}")
        if event:
            lines.append(f"ต้องเห็นก่อนเข้า: {_escape(event)}")
        pending_states = {
            "PENDING_LIQUIDITY_SWEEP",
            "WAIT_LIQUIDITY_SWEEP",
            "TRIGGERED_WAIT_CONFIRMATION",
            "TRIGGERED_WAIT_RISK_REWARD",
            "ARMED",
            "APPROACHING",
            "IN_ZONE",
            "PENDING",
            "WAITING",
            "READY",
        }
        can_publish_pending = (
            not legacy_fallback
            and state_name in pending_states
            and not execution_ready
        )
        pending_entry = primary.get("trigger") or primary.get("entry_reference") or primary.get("entry")
        pending_stop = primary.get("stop")
        pending_targets = [x for x in (primary.get("targets") or []) if x is not None][:3]
        if can_publish_pending and pending_entry is not None and pending_stop is not None and pending_targets:
            lines.append(f"Pending Entry <b>{_escape(_show(pending_entry))}</b>")
            lines.append(f"SL <b>{_escape(_show(pending_stop))}</b>")
            for i, tp in enumerate(pending_targets, 1):
                lines.append(f"TP{i} <b>{_escape(_show(tp))}</b>")
            lines.append("ยังไม่เข้าออเดอร์ — รอ execution gate ผ่านครบก่อน")
        else:
            lines.append("ยังไม่ส่ง Entry/SL/TP จนกว่าเงื่อนไขราคากับ Risk Gate จะผ่านครบ")
        lines.append(f"ใช้ได้ถึง <b>{_escape(valid_until)}</b>")
        return "\\n".join(lines)

    entry = primary.get("trigger")
    if entry is None:
        entry = primary.get("entry_reference")
    if entry is None:
        entry = primary.get("entry")
    stop = primary.get("stop")
    targets = [x for x in (primary.get("targets") or []) if x is not None][:5]
    if entry is None or stop is None or not targets:
        return "<b>🎯 TRADE PLAN</b>\nNO TRADE — source-derived Entry/SL/TP ไม่ครบ"

    rr_values = [x for x in (primary.get("rr") or []) if x is not None]
    if rr_values:
        rr_text = _show(rr_values[0])
    else:
        try:
            entry_f, stop_f, tp_f = float(entry), float(stop), float(targets[0])
            risk = (entry_f - stop_f) if title == "BUY" else (stop_f - entry_f)
            reward = (tp_f - entry_f) if title == "BUY" else (entry_f - tp_f)
            rr_text = f"{reward / risk:.2f}" if risk > 0 and reward > 0 else "-"
        except (TypeError, ValueError, ZeroDivisionError):
            rr_text = "-"

    lines = [
        "<b>🎯 TRADE PLAN</b>",
        f"{emoji} <b>{title}</b> — {_escape({'BREAKOUT_RETEST': 'เบรกแล้วกลับมาทดสอบ', 'REVERSAL': 'กลับตัว', 'REVERSAL / FAILED_RETEST': 'กลับตัวหลังผ่านไม่สำเร็จ'}.get(str(primary.get('strategy') or ''), str(primary.get('strategy') or primary.get('route') or 'แผนหลัก')))}",
        "สถานะ <b>พร้อมเข้า</b>",
        f"Entry <b>{_escape(_show(entry))}</b>",
        f"SL <b>{_escape(_show(stop))}</b>",
    ]
    for i, tp in enumerate(targets, 1):
        lines.append(f"TP{i} <b>{_escape(_show(tp))}</b>")
    lines.append(f"R:R <b>{_escape(rr_text)}</b>")
    lines.append(f"ใช้ได้ถึง <b>{_escape(valid_until)}</b>")
    return "\n".join(lines)

def format_message(parsed: dict, ai_result: dict) -> str:
    return _format_analysis_message(parsed, ai_result)

def _post_with_retry(url: str, payload: dict, timeout: int = 20) -> None:
    """POST to Telegram with bounded retries and HTML-safe fallback."""
    try:
        post_json_with_retry(url, payload, timeout=timeout)
        return
    except RuntimeError as exc:
        if payload.get("parse_mode") != "HTML" or "HTTP 400" not in str(exc):
            raise

    plain_payload = dict(payload)
    plain_payload.pop("parse_mode", None)
    plain_payload["text"] = re.sub(
        r"<[^>]*>", "", str(plain_payload.get("text") or "")
    )
    post_json_with_retry(url, plain_payload, timeout=timeout)


def send_news(
    news_text: str,
    *,
    chat_ids: list[str],
    audit_callback: Callable[[str, str, int, str | None], None] | None = None,
) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN ไม่ได้ตั้งค่า")
    errors: list[str] = []
    for cid in [str(x).strip() for x in chat_ids if str(x).strip()]:
        sent_messages = 0
        try:
            for chunk in _chunk(news_text):
                _post_with_retry(
                    TELEGRAM_API.format(token=token),
                    {"chat_id": cid, "text": chunk, "parse_mode": "HTML"},
                )
                sent_messages += 1
            if audit_callback:
                audit_callback("SENT", cid, sent_messages, None)
            print(f"✅ Telegram NEWS ANNOUNCEMENT sent to {cid}")
        except Exception as exc:
            if audit_callback:
                audit_callback(
                    "PARTIAL" if sent_messages > 0 else "FAILED",
                    cid,
                    sent_messages,
                    str(exc),
                )
            errors.append(f"{cid}: {exc}")
            print(f"⚠️ Telegram NEWS ANNOUNCEMENT failed for {cid}: {exc}", flush=True)
    if errors:
        raise RuntimeError("Telegram news delivery failed: " + " | ".join(errors))

def _prepare_telegram_photo(image_bytes: bytes) -> tuple[bytes, str, str]:
    """Preserve chart text sharpness; JPEG is only a size fallback."""
    try:
        from io import BytesIO
        from PIL import Image

        source = Image.open(BytesIO(image_bytes))
        source.load()
        source.thumbnail((4500, 4500), Image.Resampling.LANCZOS)
        if source.mode not in {"RGB", "RGBA"}:
            source = source.convert("RGB")

        png_output = BytesIO()
        source.save(png_output, format="PNG", optimize=True)
        png_bytes = png_output.getvalue()
        if len(png_bytes) <= 9_500_000:
            return png_bytes, "chart.png", "image/png"

        rgb = source.convert("RGB")
        jpg_output = BytesIO()
        rgb.save(jpg_output, format="JPEG", quality=95, optimize=True)
        return jpg_output.getvalue(), "chart.jpg", "image/jpeg"
    except Exception:
        return image_bytes, "image.png", "image/png"


def _send_photo_with_fallback(token: str, chat_id: str, photo_url: str, caption: str, image_bytes: bytes | None = None) -> None:
    """Prefer direct multipart delivery so Telegram does not fetch private Supabase URLs."""
    url = TELEGRAM_PHOTO_API.format(token=token)
    if image_bytes:
        upload_bytes, filename, content_type = _prepare_telegram_photo(image_bytes)
        upload = requests.post(
            url,
            data={"chat_id": chat_id, "caption": caption},
            files={"photo": (filename, upload_bytes, content_type)},
            timeout=30,
        )
        if upload.status_code < 400:
            return
        raise RuntimeError(
            f"Telegram direct photo upload failed HTTP {upload.status_code}: {(upload.text or '')[:500]}"
        )
    response = requests.post(
        url,
        json={"chat_id": chat_id, "photo": photo_url, "caption": caption},
        timeout=20,
    )
    if response.status_code < 400:
        return
    if response.status_code != 400:
        response.raise_for_status()
    try:
        image = requests.get(photo_url, timeout=20)
        image.raise_for_status()
        upload_bytes, filename, content_type = _prepare_telegram_photo(image.content)
        upload = requests.post(
            url,
            data={"chat_id": chat_id, "caption": caption},
            files={"photo": (filename, upload_bytes, content_type)},
            timeout=30,
        )
        if upload.status_code >= 400:
            raise RuntimeError(
                f"Telegram photo upload failed HTTP {upload.status_code}: {(upload.text or '')[:500]}"
            )
    except Exception as exc:
        raise RuntimeError(
            f"Telegram photo URL rejected HTTP 400; multipart fallback failed: {exc}"
        ) from exc


def send(
    parsed: dict,
    ai_result: dict,
    screenshot_url: str | None = None,
    chat_ids: list[str] | None = None,
    gamma_table_url: str | None = None,
    gamma_table_full_url: str | None = None,
    screenshot_bytes: bytes | None = None,
    gamma_table_bytes: bytes | None = None,
    gamma_table_full_bytes: bytes | None = None,
    volatility_profile_bytes: bytes | None = None,
    market_story_bytes: bytes | None = None,
    audit_callback: Callable[[str, str, int, str | None], None] | None = None,
    recipient_success_callback: Callable[[str], None] | None = None,
) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN ไม่ได้ตั้งค่า")
    if chat_ids is None:
        raise RuntimeError("ต้องระบุ chat_ids ที่ผ่านการอนุมัติจาก customer registry")
    chat_ids = [str(cid).strip() for cid in chat_ids if str(cid).strip()]
    if not chat_ids:
        raise RuntimeError("ไม่มี authorized chat_ids ให้ส่ง")

    errors: list[str] = []
    for cid in chat_ids:
        sent_messages = 0
        try:
            photo_jobs = [
                (gamma_table_bytes, gamma_table_url, "GOLD GAMMA TABLE — Multi-Expiration"),
                (gamma_table_full_bytes, gamma_table_full_url, "GOLD GAMMA TABLE — FULL DATA"),
                (screenshot_bytes, screenshot_url, "QUIKSTRIKE OI — Source Screenshot"),
                (market_story_bytes or volatility_profile_bytes, None, "GOLD MARKET STORY — Price Journey & Positioning"),
            ]
            photo_failures = []
            photo_requested = any(image_bytes or image_url for image_bytes, image_url, _ in photo_jobs)
            for image_bytes, image_url, caption in photo_jobs:
                if not (image_bytes or image_url):
                    photo_failures.append(f"{caption}: MISSING_SOURCE")
                    print(f"⚠️ Telegram photo missing ({caption}) for {cid}", flush=True)
                    continue
                try:
                    _send_photo_with_fallback(
                        token, cid, image_url or "", caption, image_bytes=image_bytes
                    )
                except Exception as exc:
                    photo_failures.append(f"{caption}: {exc}")
                    print(f"⚠️ Telegram photo failed ({caption}) for {cid}: {exc}", flush=True)

            for message in (
                _format_analysis_message(parsed, ai_result),
                _format_trade_plan_message(parsed, ai_result),
            ):
                for chunk in _chunk(message):
                    _post_with_retry(
                        TELEGRAM_API.format(token=token),
                        {"chat_id": cid, "text": chunk, "parse_mode": "HTML"},
                    )
                    sent_messages += 1
                    time.sleep(0.25)

            if audit_callback:
                audit_callback(
                    "PARTIAL" if photo_failures else "SENT",
                    cid,
                    sent_messages,
                    " | ".join(photo_failures) if photo_failures else None,
                )
            # A recipient is "notified" only when the complete analyst
            # bundle is delivered. Text-only success after chart failure must
            # remain PARTIAL so the next cycle can retry the missing bundle.
            if recipient_success_callback and (not photo_requested or not photo_failures):
                try:
                    recipient_success_callback(cid)
                except Exception as callback_error:
                    print(
                        f"⚠️ recipient success callback failed for {cid}: {callback_error}",
                        flush=True,
                    )
            if photo_failures:
                print(
                    f"🟠 Telegram analyst bundle sent partially to {cid}; "
                    f"photo failures={len(photo_failures)}",
                    flush=True,
                )
            else:
                print(f"✅ Telegram analyst bundle sent to {cid}")
        except Exception as exc:
            if audit_callback:
                audit_callback(
                    "PARTIAL" if sent_messages > 0 else "FAILED",
                    cid,
                    sent_messages,
                    str(exc),
                )
            errors.append(f"{cid}: {exc}")
            print(f"⚠️ Telegram analyst bundle failed for {cid}: {exc}", flush=True)

    if errors:
        raise RuntimeError("Telegram delivery failed for one or more recipients: " + " | ".join(errors))
