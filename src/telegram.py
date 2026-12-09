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
from src.recipient_memory import forget_cached_chat_id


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


def _desk_status_label(execution: dict) -> str:
    primary = execution.get("primary_setup") or {}
    route = str(primary.get("route") or "").upper()
    state = str(primary.get("state") or "").upper()
    permission = str(execution.get("trade_permission") or "").upper()
    if route == "WAIT_RANGE" or state == "WAIT":
        return "รอยืนยันกรอบ (WAIT)"
    if permission == "ENTER_CONDITION_SATISFIED":
        return "พร้อมเข้า"
    if state in {"ARMED", "TRIGGERED_WAIT_CONFIRMATION", "PENDING_LIQUIDITY_SWEEP", "WAIT_LIQUIDITY_SWEEP"}:
        return "รอยืนยันเงื่อนไข (WAIT)"
    return "รอยืนยัน (WAIT)"


def _format_analysis_message(parsed: dict, ai_result: dict) -> str:
    """Render the canonical institutional market commentary."""
    observed = parsed.get("observed_at") or parsed.get("retrieved_at")
    schedule = ai_result.get("desk_note_context") or desk_note_schedule(observed)
    slot = str(schedule.get("slot") or "-")

    raw = parsed.get("raw_series") or {}
    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    status = _desk_status_label(execution)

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

    return "\n".join(
        [
            f"<b>GOLD MARKET COMMENTARY — {slot} น.</b>",
            _escape(
                f"สถานะ: {status} | ราคา: CFD {s(cfd)} · FUT {s(fut)} "
                f"(Basis {basis:+.2f})"
                if basis is not None
                else f"สถานะ: {status} | ราคา: CFD {s(cfd)} · FUT {s(fut)}"
            ),
            _escape(f"IV {s(iv)}% · DTE {s(dte)} วัน"),
            "",
            _escape(story),
        ]
    )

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
    """Render the canonical execution plan in a compact institutional format."""
    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    pending_orders = [
        x for x in (execution.get("pending_orders") or [])
        if isinstance(x, dict)
        and x.get("entry") is not None
        and x.get("stop") is not None
    ]
    schedule = ai_result.get("desk_note_context") or desk_note_schedule(
        parsed.get("observed_at") or parsed.get("retrieved_at")
    )
    slot = str(schedule.get("slot") or "-")
    valid_until = str(
        ai_result.get("valid_until_label")
        or schedule.get("valid_until_label")
        or "-"
    )
    status = _desk_status_label(execution)

    def _rr(order: dict) -> float | None:
        values = [x for x in (order.get("rr") or []) if x is not None]
        return n(values[0]) if values else None

    def n(v):
        try:
            return float(v) if v not in (None, "") else None
        except (TypeError, ValueError):
            return None

    def order_block(order: dict, emoji: str) -> list[str]:
        side = str(order.get("side") or "").upper()
        title = "BUY" if side.startswith("LONG") else "SELL"
        order_type = str(order.get("order_type") or "").upper() or f"{title}_STOP"
        entry_raw = order.get("entry")
        entry = _show(entry_raw)
        stop = n(order.get("stop"))
        entry_num = n(entry_raw)
        risk_points = abs(entry_num - stop) if entry_num is not None and stop is not None else None
        targets = [x for x in (order.get("targets") or []) if x is not None][:4]
        rr_values = [x for x in (order.get("rr") or []) if x is not None][:4]

        lines = [
            f"{emoji} <b>{order_type} : {_escape(entry)}</b>",
        ]
        sl_text = _show(stop)
        if risk_points is not None:
            sl_text += f" ({risk_points:.1f} จุด)"
        lines.append(f"• SL : <b>{_escape(sl_text)}</b>")

        if targets:
            tp_parts = []
            for idx, target in enumerate(targets, 1):
                rr = n(rr_values[idx - 1]) if idx - 1 < len(rr_values) else None
                tp_parts.append(
                    f"TP{idx} {_show(target)}"
                    + (f" ({rr:.2f}R)" if rr is not None else "")
                )
            lines.append("• TP : " + " · ".join(_escape(x) for x in tp_parts))
        return lines

    lines = [
        f"<b>🎯 TRADE PLAN — XAUUSD ({_escape(slot)} น.)</b>",
        f"สถานะ: <b>{_escape(status)}</b>",
    ]

    if pending_orders:
        first_rr = _rr(pending_orders[0])
        risk_warning = str(
            pending_orders[0].get("risk_warning")
            or pending_orders[0].get("risk_plan_warning")
            or ""
        ).strip()
        risk_status = str(
            pending_orders[0].get("risk_status")
            or pending_orders[0].get("risk_plan_status")
            or ""
        ).upper()

        if first_rr is not None and first_rr < 1.0:
            lines.append(
                f"⚠️ Risk Gate: <b>R:R1 ต่ำกว่าเกณฑ์ ({first_rr:.2f})</b>"
            )
        elif risk_status == "WARNING":
            lines.append(
                f"⚠️ Risk Gate: <b>ยังไม่ผ่าน</b>"
                + (f" — {_escape(risk_warning)}" if risk_warning else "")
            )
        else:
            lines.append("Risk Gate: <b>ผ่าน</b>")

        lines.append(f"ใช้ได้ถึง: <b>{_escape(valid_until)}</b>")
        for idx, order in enumerate(pending_orders[:2]):
            if idx:
                lines.append("")
            lines.extend(order_block(order, "🟢" if str(order.get("side") or "").upper().startswith("LONG") else "🔴"))

        lines.extend(
            [
                "",
                "<b>กฎการบริหารออเดอร์:</b>",
                "• รอแท่ง M15 ปิดยืนยันก่อนเข้า หรือลดขนาด Lot หากตั้ง Pending ล่วงหน้า",
                "• ตั้ง SL ทันทีที่เปิดสถานะ และเลื่อน SL มาจุดเข้าเมื่อถึง TP1",
                "• ยกเลิกแผนเมื่อราคาหลุดกรอบฝั่งตรงข้ามหรือเงื่อนไขตามแผนถูกยกเลิก",
            ]
        )
        return "\n".join(lines)

    primary = execution.get("primary_setup")
    if not isinstance(primary, dict):
        routes = [x for x in (execution.get("routes") or []) if isinstance(x, dict)]
        bias = str(ai_result.get("structural_bias") or ai_result.get("bias") or "").upper()
        preferred = "SHORT" if bias in {"BEARISH", "SELL"} else "LONG" if bias in {"BULLISH", "BUY"} else ""
        primary = next(
            (x for x in routes if str(x.get("side") or "").upper().startswith(preferred)),
            routes[0] if routes else {},
        )

    primary_setup = primary
    side = str(primary_setup.get("side") or "").upper()
    title = "BUY" if side.startswith("LONG") else "SELL" if side.startswith("SHORT") else ""
    primary_execution_ready = bool(primary_setup.get("execution_ready"))
    permission = str(execution.get("trade_permission") or "").upper()
    execution_ready = primary_execution_ready and permission == "ENTER_CONDITION_SATISFIED"
    trigger = primary_setup.get("trigger") or primary_setup.get("entry_reference") or primary_setup.get("entry")
    stop = primary_setup.get("stop")
    targets = [x for x in (primary_setup.get("targets") or []) if x is not None][:4]
    primary_state = str(primary_setup.get("state") or "").upper()
    risk_warning = str(
        primary_setup.get("risk_warning")
        or primary_setup.get("risk_plan_warning")
        or ""
    ).strip()

    # A bare NO_TRADE route with no targets is not a publishable setup.
    # Never reconstruct Entry/SL/TP from legacy market-map values here.
    if primary_state == "NO_TRADE" and not targets:
        lines.append("ยังไม่มี Entry/SL/TP ที่ยืนยันได้จาก execution plan")
        lines.append("รอ M15 ยืนยันเงื่อนไขเข้า before เลือกฝั่ง")
    elif title and trigger is not None:
        lines.append(
            f"{'🟢' if title == 'BUY' else '🔴'} <b>{title}</b> : {_escape(_show(trigger))}"
        )
        if not execution_ready:
            event_raw = str(
                primary_setup.get("preferred_liquidity_event")
                or primary_setup.get("event_required")
                or ""
            ).upper()
            event_label = {
                "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
                "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
                "BUY_SIDE_LIQUIDITY": "ทดสอบสภาพคล่องฝั่งซื้อ",
                "SELL_SIDE_LIQUIDITY": "ทดสอบสภาพคล่องฝั่งขาย",
            }.get(event_raw)
            if event_label:
                lines.append(f"• เงื่อนไขเข้า: {_escape(event_label)} แล้วดู price reaction")
            else:
                lines.append("• เงื่อนไขเข้า: รอเงื่อนไขตาม execution plan")
        # Without a canonical pending order or a passed execution gate, keep
        # Entry/SL/TP hidden. This avoids turning a conditional setup into a
        # customer-facing fill instruction.
        if execution_ready:
            if stop is not None:
                trigger_num = n(trigger)
                stop_num = n(stop)
                risk_points = (
                    abs(trigger_num - stop_num)
                    if trigger_num is not None and stop_num is not None
                    else None
                )
                sl_text = _show(stop)
                if risk_points is not None:
                    sl_text += f" ({risk_points:.1f} จุด)"
                lines.append(f"• SL : <b>{_escape(sl_text)}</b>")
            if targets:
                lines.append(
                    "• TP : "
                    + " · ".join(
                        f"TP{i} {_escape(_show(tp))}"
                        for i, tp in enumerate(targets, 1)
                    )
                )
            rr_values = [x for x in (primary_setup.get("rr") or []) if x is not None]
            rr1 = n(rr_values[0]) if rr_values else None
            if rr1 is None:
                entry_num = n(trigger)
                stop_num = n(stop)
                tp_num = n(targets[0]) if targets else None
                if entry_num is not None and stop_num is not None and tp_num is not None:
                    risk = entry_num - stop_num if title == "BUY" else stop_num - entry_num
                    reward = tp_num - entry_num if title == "BUY" else entry_num - tp_num
                    if risk > 0 and reward > 0:
                        rr1 = reward / risk
            if rr1 is not None:
                lines.append(f"R:R1 <b>{rr1:.2f}</b>")
        lines.append(
            f"⚠️ Risk Gate: <b>{_escape(risk_warning or 'ยังไม่ผ่าน execution gate')}</b>"
            if risk_warning or str(execution.get("trade_permission") or "").upper() != "ENTER_CONDITION_SATISFIED"
            else "Risk Gate: <b>ผ่าน</b>"
        )
    else:
        lines.append("ยังไม่มี Entry/SL/TP ที่ยืนยันได้จาก execution plan")
        lines.append("รอ M15 ยืนยันเงื่อนไขเข้า before เลือกฝั่ง")

    lines.append(f"ใช้ได้ถึง: <b>{_escape(valid_until)}</b>")
    return "\n".join(lines)


def _fallback_analysis_message(parsed: dict, ai_result: dict) -> str:
    """Render a minimal deterministic customer message when narrative rendering fails."""
    observed = parsed.get("observed_at") or parsed.get("retrieved_at")
    schedule = ai_result.get("desk_note_context") or desk_note_schedule(observed)
    slot = str(schedule.get("slot") or "-")
    valid_until = str(ai_result.get("valid_until_label") or schedule.get("valid_until_label") or "-")
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    decision = state.get("decision") or {}
    levels = state.get("levels") or {}
    cfd = _show(parsed.get("cfd_price"))
    fut = _show(parsed.get("future_price"))
    basis = _show(parsed.get("basis_diff"))
    iv = _show(parsed.get("vol"))
    dte = _show(parsed.get("dte"))
    bias = str(
        decision.get("structural_bias")
        or ai_result.get("structural_bias")
        or ai_result.get("bias")
        or "MIXED"
    ).upper()
    overview = _single_line(
        ai_result.get("market_overview")
        or ai_result.get("liquidity_story")
        or ai_result.get("what")
        or "ข้อมูลตลาดพร้อมแล้ว แต่บทวิเคราะห์ฉบับเต็มมีปัญหาชั่วคราว"
    )
    support = levels.get("support_current")
    resistance = levels.get("resistance_current")
    location = []
    if support is not None:
        location.append(f"Support {_show(support)}")
    if resistance is not None:
        location.append(f"Resistance {_show(resistance)}")
    context = " | ".join(x for x in location if x)
    lines = [
        f"<b>GOLD MARKET — {slot}</b>",
        _escape(f"CFD {cfd} | FUT. {fut} | BASIS {basis} | IV {iv}% | DTE {dte}"),
        _escape(f"Bias: {bias}"),
        _escape(overview),
    ]
    if context:
        lines.append(_escape(context))
    lines.append("⚠️ บทวิเคราะห์ฉบับเต็มขัดข้องชั่วคราว จึงใช้ deterministic fallback และยังไม่สรุปทิศทางจาก OI เพียงอย่างเดียว")
    lines.append(_escape(f"ใช้ได้ถึง: {valid_until}"))
    return "\n".join(lines)


def _fallback_trade_plan_message(parsed: dict, ai_result: dict) -> str:
    """Render a deterministic trade-plan fallback without invoking narrative code."""
    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    pending = [
        x for x in (execution.get("pending_orders") or [])
        if isinstance(x, dict) and x.get("entry") is not None
    ]
    if pending:
        lines = ["<b>🎯 TRADE PLAN</b>", "แผน Pending จาก execution engine:"]
        for order in pending[:4]:
            order_type = str(order.get("order_type") or "PENDING").upper()
            entry = _show(order.get("entry"))
            stop = _show(order.get("stop"))
            targets = [x for x in (order.get("targets") or []) if x is not None][:4]
            line = f"{order_type} {entry}"
            if order.get("stop") is not None:
                line += f" | SL {_escape(stop)}"
            for i, target in enumerate(targets, 1):
                line += f" | TP{i} {_escape(_show(target))}"
            lines.append(line)
        lines.append("ใช้เฉพาะเมื่อ trigger และ Risk Gate ของ execution plan ผ่าน")
        return "\n".join(lines)
    primary = execution.get("primary_setup") or {}
    if isinstance(primary, dict) and (primary.get("trigger") is not None or primary.get("entry_reference") is not None):
        entry = primary.get("trigger") or primary.get("entry_reference")
        lines = ["<b>🎯 TRADE PLAN</b>", f"รอเงื่อนไขที่ {_escape(_show(entry))}"]
        if primary.get("stop") is not None:
            lines.append(f"SL {_escape(_show(primary.get('stop')))}")
        targets = [x for x in (primary.get("targets") or []) if x is not None][:4]
        for i, target in enumerate(targets, 1):
            lines.append(f"TP{i} {_escape(_show(target))}")
        lines.append("ยังไม่ส่งคำสั่งจนกว่า execution gate จะผ่าน")
        return "\n".join(lines)
    return "<b>🎯 TRADE PLAN</b>\nยังไม่มี execution plan ที่ยืนยันได้ — รอข้อมูลรอบถัดไป"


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


def _is_permanent_recipient_error(exc: Exception) -> bool:
    """Return True for Telegram errors that make a cached recipient unusable."""
    text = str(exc or "").lower()
    permanent_markers = (
        "chat not found",
        "user is deactivated",
        "bot was blocked by the user",
        "forbidden: bot was kicked",
        "forbidden: the group",
        "peer_id_invalid",
    )
    return any(marker in text for marker in permanent_markers)


def _quarantine_recipient(chat_id: str, exc: Exception) -> bool:
    """Remove only stale cached IDs; active authorization remains untouched."""
    if not _is_permanent_recipient_error(exc):
        return False
    try:
        changed = forget_cached_chat_id(chat_id)
        print(
            f"🧹 Telegram recipient quarantined: {chat_id} "
            f"(cache_removed={changed}) reason={type(exc).__name__}",
            flush=True,
        )
    except Exception as cleanup_error:
        print(
            f"⚠️ Telegram recipient quarantine cleanup failed for {chat_id}: "
            f"{cleanup_error}",
            flush=True,
        )
    return True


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
            if _quarantine_recipient(cid, exc):
                if audit_callback:
                    audit_callback("QUARANTINED", cid, sent_messages, str(exc))
                continue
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
    market_story_h1_bytes: bytes | None = None,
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
            if market_story_h1_bytes:  # optional extra page: never counted as a missing source
                photo_jobs.append((market_story_h1_bytes, None, "GOLD MARKET STORY H1 — Context & Positioning"))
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

            # Text delivery is isolated from narrative/plan rendering. A single
            # renderer regression must never erase the customer text after images succeed.
            text_jobs = (
                (_format_analysis_message, _fallback_analysis_message, "analysis"),
                (_format_trade_plan_message, _fallback_trade_plan_message, "trade plan"),
            )
            for renderer, fallback, label in text_jobs:
                try:
                    message = renderer(parsed, ai_result)
                except Exception as exc:
                    print(
                        f"⚠️ Telegram {label} renderer failed for {cid}: {exc}; using deterministic fallback",
                        flush=True,
                    )
                    message = fallback(parsed, ai_result)
                for chunk in _chunk(message):
                    try:
                        _post_with_retry(
                            TELEGRAM_API.format(token=token),
                            {"chat_id": cid, "text": chunk, "parse_mode": "HTML"},
                        )
                        sent_messages += 1
                        time.sleep(0.25)
                    except Exception as exc:
                        print(
                            f"⚠️ Telegram {label} text send failed for {cid}: {exc}",
                            flush=True,
                        )
                        raise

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
            if _quarantine_recipient(cid, exc):
                if audit_callback:
                    audit_callback("QUARANTINED", cid, sent_messages, str(exc))
                continue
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
