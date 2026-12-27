"""Canonical customer-facing briefing language.

Deterministic presentation only: this module reads the canonical market state and
canonical execution plan. It never recalculates trade direction or invents prices.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import html
import re

from src.customer_news import select_customer_news


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _f(value: Any, digits: int = 2) -> str:
    number = _n(value)
    return f"{number:,.{digits}f}" if number is not None else "-"


def _display(value: Any, digits: int = 2) -> str:
    number = _n(value)
    if number is not None:
        return f"{number:,.{digits}f}"
    return html.escape(str(value or "-"), quote=False)


def _clean_legacy(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = re.sub(r"\bบริเวณ\s+UNKNOWN\b", "บริเวณระดับสำคัญ", text, flags=re.IGNORECASE)
    text = re.sub(r"\bUNKNOWN\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\bN/?A\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+บริเวณ\s+(?=แล้ว|และ|แต่|ก่อน|หลัง|\.|,|$)", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _trend(value: Any) -> str:
    return {
        "bullish": "ขาขึ้น",
        "bearish": "ขาลง",
        "mixed": "กลาง",
        "neutral": "กลาง",
    }.get(str(value or "").lower(), "ยังไม่ชัด")


def _execution(parsed: dict[str, Any], ai_result: dict[str, Any]) -> dict[str, Any]:
    plan = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    if plan:
        return plan
    return ((parsed.get("raw_series") or {}).get("canonical_execution_plan") or {})


def _state(parsed: dict[str, Any]) -> dict[str, Any]:
    return ((parsed.get("raw_series") or {}).get("market_state") or {})


def _observed_local(parsed: dict[str, Any]) -> str:
    conversion = parsed.get("price_conversion") or {}
    raw = conversion.get("source_timestamp") or parsed.get("observed_at") or parsed.get("retrieved_at")
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(
            timezone.utc
        )
        # Customer clock is Thailand time.
        from datetime import timedelta
        dt = dt + timedelta(hours=7)
        return dt.strftime("%H:%M")
    except (TypeError, ValueError):
        return "--:--"


def _direction_label(execution: dict[str, Any], state: dict[str, Any]) -> str:
    status = str(execution.get("state") or "").upper()
    permission = str(execution.get("trade_permission") or "").upper()
    if status in {"CONFIRMED", "TRIGGERED"} and permission == "ENTER_CONDITION_SATISFIED":
        return "พร้อมตามเงื่อนไข"
    if str(execution.get("route_bias") or "").upper() in {"BULLISH", "BULLISH_TACTICAL_BREACH"}:
        return "รอยืนยันฝั่งขึ้น"
    if str(execution.get("route_bias") or "").upper() in {"BEARISH", "BEARISH_TACTICAL_BREACH"}:
        return "รอยืนยันฝั่งลง"
    if str(execution.get("preferred_setup") or "").upper() == "WAIT_RANGE":
        return "รอยืนยันกรอบ"
    return "รอยืนยันทิศทาง"


def _market_condition_label(
    state: dict[str, Any],
    cfd: float | None,
    range_low: float | None,
    range_high: float | None,
    net_gex: float | None,
    gamma_flip: float | None,
) -> str:
    """Map deterministic state into one customer-facing market condition."""
    liquidity = state.get("liquidity") or {}
    psychology = ((state.get("psychology") or {}) if isinstance(state.get("psychology"), dict) else {})
    squeeze = ((state.get("squeeze_playbook") or {}) if isinstance(state.get("squeeze_playbook"), dict) else {})
    thesis = ((state.get("thesis") or {}) if isinstance(state.get("thesis"), dict) else {})
    gate = str(liquidity.get("gate") or "").upper()
    psych_state = str(psychology.get("state") or "").upper()
    squeeze_status = str(squeeze.get("status") or "").upper()
    regime = str(thesis.get("regime") or "").upper()

    if "SQUEEZE" in squeeze_status or "SQUEEZE" in psych_state:
        return "ผันผวนเร่งตัว"
    if gate == "SWEEP_DETECTED" or "SWEEP" in psych_state or "SWEEP" in regime:
        return "กวาดสภาพคล่องแล้วรอดูแรงดึงกลับ"
    if cfd is not None and range_low is not None and range_high is not None and range_low < cfd < range_high:
        if net_gex is not None and net_gex > 0:
            return "แกว่งในกรอบ"
    if (
        cfd is not None
        and range_low is not None
        and range_high is not None
        and ((cfd > range_high) or (cfd < range_low))
    ):
        return "รอการยอมรับนอกกรอบ"
    if gamma_flip is not None and cfd is not None and net_gex is not None and net_gex < 0 and cfd < gamma_flip:
        return "ผันผวนเร่งตัว"
    return "แกว่งในกรอบ" if net_gex is not None and net_gex > 0 else "รอการยอมรับนอกกรอบ"


def _safe_customer_text(value: Any) -> str:
    """Accept only plain customer prose; never stringify nested state dictionaries."""
    if isinstance(value, dict):
        for key in ("read", "summary", "text", "message", "market_read"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        return ""
    if isinstance(value, (list, tuple, set)):
        parts = [str(item).strip() for item in value if isinstance(item, str) and item.strip()]
        return " · ".join(parts)
    return str(value or "").strip()


def _customer_copy_filter(text: str) -> str:
    """Last-mile hard guard for the customer-facing Card 1 contract."""
    out = str(text or "")
    # Never expose Python/container representations or internal debug text.
    out = re.sub(r"\{[^{}]*\}", "", out)
    out = re.sub(
        r"(?im)^.*(?:Wyckoff:|ยังไม่มีหลักฐานพอระบุ phase|ตอนนี้ยังไม่มีหลักฐานพอชี้ว่าฝั่งใดกำลังติดกับดัก|สัญญาหลักถูกสลับไป|ระบบสลับน้ำหนักไปสัญญาถัดไป).*?$",
        "",
        out,
    )
    out = re.sub(r"\b[A-Za-z_]+_v\d+\b", "", out)
    out = re.sub(r"\bflow_state\b|\bregime_state\b|\braw_series\b", "", out, flags=re.IGNORECASE)
    out = re.sub(r"\b(?:SMC|Wyckoff|CRT|Elliott|MSNR|CISD|BSL|SSL|FVG)\b", "", out, flags=re.IGNORECASE)
    out = re.sub(r"\s*สถานะตลาด:\s*[^.。]+[.。]", "", out)
    out = re.sub(r"\s*ส่วนต่าง\s+Futures-CFD\s+[+\-\d,.]+\s*(?:ใช้เทียบระดับราคาสองตลาด)?[.。]?", "", out)
    out = out.replace("\r\n", "\n").replace("\r", "\n")
    out = re.sub(r"[ \t\f\v]+", " ", out)
    out = re.sub(r" *\n *", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    # Braces are a hard regression invariant for Card 1.
    return out.replace("{", "").replace("}", "").strip()


def _render_legacy_market_commentary(parsed: dict[str, Any], ai_result: dict[str, Any]) -> str:
    """Render the single canonical customer-facing Card 1."""
    raw_series = parsed.get("raw_series") or {}
    state = _state(parsed)
    levels = state.get("levels") or {}
    technical = state.get("technical") or (parsed.get("technical_context") or {}).get("timeframes") or {}
    gamma = state.get("gamma") or state.get("gex") or {}
    volatility = state.get("volatility") or {}
    flow = state.get("flow") or state.get("order_flow") or {}
    decision = state.get("decision") or {}
    execution = _execution(parsed, ai_result)

    cfd = _n(parsed.get("cfd_price"))
    fut = _n(parsed.get("future_price"))
    basis = _n(parsed.get("basis_diff"))
    iv = _n(parsed.get("vol")) or _n(volatility.get("iv"))
    dte = _n(parsed.get("dte"))
    net_gex = _n(gamma.get("net_gex"))
    gamma_flip = _n(gamma.get("gamma_flip"))
    call_wall = _n(gamma.get("call_wall"))
    put_wall = _n(gamma.get("put_wall"))

    # Presentation fallback: canonical walls are preferred, but invalid
    # customer-facing walls (None/0/wrong side) are replaced from real source data.
    strike_rows = raw_series.get("oi_positioning_rows") or raw_series.get("strike_rows") or []
    future = _n(parsed.get("future_price"))
    call_wall_source = "canonical"
    put_wall_source = "canonical"

    if isinstance(strike_rows, list) and cfd is not None and future is not None:
        valid_rows = [r for r in strike_rows if isinstance(r, dict) and _n(r.get("strike")) is not None]

        def to_cfd(strike: Any) -> float | None:
            value = _n(strike)
            return None if value is None else value - future + cfd

        call_invalid = call_wall is None or call_wall <= 0 or call_wall <= cfd
        put_invalid = put_wall is None or put_wall <= 0 or put_wall >= cfd

        if call_invalid:
            candidates = []
            for row in valid_rows:
                level = to_cfd(row.get("strike"))
                call_oi = _n(row.get("oiCall"))
                if level is not None and level > cfd and call_oi is not None:
                    candidates.append((call_oi, -abs(level - cfd), level))
            if candidates:
                call_wall = max(candidates, key=lambda item: (item[0], item[1]))[2]
                call_wall_source = "fallback"

        if put_invalid:
            candidates = []
            for row in valid_rows:
                level = to_cfd(row.get("strike"))
                put_oi = _n(row.get("oiPut"))
                if level is not None and level < cfd and put_oi is not None:
                    candidates.append((put_oi, -abs(level - cfd), level))
            if candidates:
                put_wall = max(candidates, key=lambda item: (item[0], item[1]))[2]
                put_wall_source = "fallback"

    # Preserve a valid same-level Call/Put collision as a pinning zone even
    # when the shared level sits on the same side of spot. A single wall that
    # is on the wrong side is still rejected.
    walls_collide = (
        call_wall is not None
        and put_wall is not None
        and call_wall > 0
        and put_wall > 0
        and abs(call_wall - put_wall) <= 0.25
    )
    if not walls_collide:
        if call_wall is not None and (call_wall <= 0 or (cfd is not None and call_wall <= cfd)):
            call_wall = None
        if put_wall is not None and (put_wall <= 0 or (cfd is not None and put_wall >= cfd)):
            put_wall = None

    range_data = state.get("range") or state.get("price_range") or {}
    range_support = (
        put_wall
        if put_wall is not None and (cfd is None or put_wall < cfd)
        else levels.get("support_current")
    )
    range_resistance = (
        call_wall
        if call_wall is not None and (cfd is None or call_wall > cfd)
        else levels.get("resistance_current")
    )
    range_low = _n(
        state.get("range_low")
        if state.get("range_low") is not None
        else range_data.get("low")
        if isinstance(range_data, dict) and range_data.get("low") is not None
        else range_support
    )
    range_high = _n(
        state.get("range_high")
        if state.get("range_high") is not None
        else range_data.get("high")
        if isinstance(range_data, dict) and range_data.get("high") is not None
        else range_resistance
    )

    trends = {
        tf: _trend((technical.get(tf) or {}).get("trend"))
        for tf in ("h4", "h1", "m15", "m5")
    }
    route_bias = str(
        execution.get("route_bias")
        or decision.get("structural_bias")
        or execution.get("bias")
        or decision.get("tactical_direction")
        or ""
    ).upper()
    bias_label = "Bullish Bias" if "BULL" in route_bias else "Bearish Bias" if "BEAR" in route_bias else "Balanced Bias"
    status_label = _direction_label(execution, state)

    upper_test = lower_test = False
    if cfd is not None and range_low is not None and range_high is not None and range_high > range_low:
        edge = max(2.0, (range_high - range_low) * 0.05)
        upper_test = cfd >= range_high - edge
        lower_test = cfd <= range_low + edge

    if upper_test:
        structure_read = (
            f"ราคาทองคำกำลังทดสอบกรอบ {_f(range_low)}–{_f(range_high)} ที่ {_f(cfd)} "
            f"ใกล้ขอบบน {_f(range_high)}; H4 {trends['h4']} / H1 {trends['h1']} / M15 {trends['m15']} / M5 {trends['m5']}. "
            "ต้องปิดยืนเหนือขอบบนแล้ว retest ยืนได้ จึงตามฝั่งขึ้น."
        )
    elif lower_test:
        structure_read = (
            f"ราคาทองคำกำลังทดสอบกรอบ {_f(range_low)}–{_f(range_high)} ที่ {_f(cfd)} "
            f"ใกล้ขอบล่าง {_f(range_low)}; H4 {trends['h4']} / H1 {trends['h1']} / M15 {trends['m15']} / M5 {trends['m5']}. "
            "ต้องปิดยืนต่ำกว่าขอบล่างแล้ว retest ไม่ผ่าน จึงตามฝั่งลง."
        )
    else:
        structure_read = (
            f"ราคาทองคำยังอยู่ในกรอบ {_f(range_low)} – {_f(range_high)} ที่ {_f(cfd)} "
            f"โดย H4 {trends['h4']} / H1 {trends['h1']} / M15 {trends['m15']} / M5 {trends['m5']}. "
            "กลางกรอบยังไม่มีจุดได้เปรียบ จึงรอการตอบสนองที่ขอบหรือระดับสำคัญ."
        )

    liquidity = state.get("liquidity") or {}
    sweep_event = str(liquidity.get("preferred_event") or "").upper()
    sweep_label = {
        "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
        "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
    }.get(sweep_event)
    if sweep_label and str(liquidity.get("gate") or "").upper() == "SWEEP_DETECTED":
        structure_read += f" ล่าสุดเกิด{ sweep_label} ที่ระดับสำคัญ จึงรอการยืนยันของราคาก่อนเพิ่มความเสี่ยง."
    if cfd is not None and put_wall is not None and call_wall is not None:
        if abs(call_wall - put_wall) <= 0.25:
            structure_read += f" Call/Put Wall ซ้อนกันที่ {_f(call_wall)} เป็นโซนแม่เหล็กของราคา."
        elif cfd <= put_wall + 3.0:
            structure_read += f" ราคากำลังทดสอบ Put Wall {_f(put_wall)} เป็นฐาน."
        elif cfd >= call_wall - 3.0:
            structure_read += f" ราคากำลังทดสอบ Call Wall {_f(call_wall)} เป็นเพดาน."

    if net_gex is None:
        gamma_read = "Net Gamma ยังไม่มีค่าที่ใช้จำแนกภาวะได้."
    elif net_gex > 0:
        gamma_read = f"Net Gamma +{_f(net_gex / 1_000_000, 2)}M อยู่ใน Positive Gamma; ราคาโดยทั่วไปมีแรงหน่วงเมื่อแกว่งออกจากโซนหนาแน่น."
    else:
        gamma_read = f"Net Gamma {_f(net_gex / 1_000_000, 2)}M อยู่ใน Negative Gamma; การหลุดระดับสำคัญมีโอกาสเร่งตัวมากขึ้น."

    flip_read = ""
    if gamma_flip is not None and cfd is not None:
        relation = "เหนือ" if cfd > gamma_flip else "ใต้" if cfd < gamma_flip else "ตรงกับ"
        flip_read = f" Gamma Flip {_f(gamma_flip)} อยู่{relation}ราคา."

    if call_wall is not None and put_wall is not None:
        wall_source_note = "อ้างอิงจากข้อมูล OI" if "fallback" in {call_wall_source, put_wall_source} else ""
        wall_read = (
            f" Call/Put Wall ซ้อนกันที่ {_f(call_wall)} เป็นโซนแม่เหล็ก"
            + (f" ({wall_source_note})" if wall_source_note else "")
            + "."
            if abs(call_wall - put_wall) <= 0.25
            else f" Put Wall {_f(put_wall)} ใต้ราคา · Call Wall {_f(call_wall)} เหนือราคา"
            + (f" · {wall_source_note}" if wall_source_note else "")
            + "."
        )
    elif put_wall is not None:
        wall_read = f" Put Wall {_f(put_wall)} เป็นแนวรับอ้างอิง" + (" (อ้างอิงจากข้อมูล OI)." if put_wall_source == "fallback" else ".")
    elif call_wall is not None:
        wall_read = f" Call Wall {_f(call_wall)} เป็นแนวต้านอ้างอิง" + (" (อ้างอิงจากข้อมูล OI)." if call_wall_source == "fallback" else ".")
    else:
        wall_read = ""

    oi_parts = []
    oi_put = _n(flow.get("oi_change_put"))
    oi_call = _n(flow.get("oi_change_call"))
    if oi_put is not None:
        oi_parts.append(f"Put {oi_put:+,.0f}")
    if oi_call is not None:
        oi_parts.append(f"Call {oi_call:+,.0f}")
    oi_total = f" OI รอบนี้ {' · '.join(oi_parts)}." if oi_parts else ""

    nearby: list[tuple[float, float, str, float]] = []
    if isinstance(strike_rows, list) and cfd is not None and future is not None:
        for row in strike_rows:
            if not isinstance(row, dict):
                continue
            strike = _n(row.get("strike"))
            if strike is None:
                continue
            level = strike - future + cfd
            if abs(level - cfd) > 30.0:
                continue
            d_put = _n(row.get("oiPutChange"))
            d_call = _n(row.get("oiCallChange"))
            d_oi = d_call if abs(d_call or 0.0) >= abs(d_put or 0.0) else d_put
            if d_oi is None or d_oi == 0:
                continue
            side = "เหนือราคา" if level > cfd else "ใต้ราคา"
            nearby.append((abs(d_oi), level, side, d_oi))
    nearby.sort(key=lambda item: item[0], reverse=True)
    strike_bits = [
        f"{_f(level)} {side} {d_oi:+,.0} ΔOI"
        for _, level, side, d_oi in nearby[:3]
    ]
    strike_read = (" ΔOI เด่นตาม Strike (จำนวนสัญญาที่เปลี่ยน ไม่ใช่ระยะห่างจากราคาปัจจุบัน): " + " · ".join(strike_bits) + ".") if strike_bits else ""

    fe_metrics = raw_series.get("fe_metrics") or state.get("fe_metrics") or {}
    fe_surface = fe_metrics.get("volatility_surface") or {}
    fe_basis = fe_metrics.get("basis") or {}
    fe_regimes = fe_metrics.get("regimes") or {}
    basis_z = _n(fe_basis.get("basis_zscore"))
    fe_bits = []
    if str(fe_surface.get("term_regime") or "").upper() == "BACKWARDATION":
        fe_bits.append("IV ระยะสั้นตึงกว่าสัญญาถัดไป")
    elif str(fe_surface.get("term_regime") or "").upper() == "CONTANGO":
        fe_bits.append("IV ระยะสั้นผ่อนลงเมื่อเทียบสัญญาถัดไป")
    skew = str(fe_surface.get("skew_regime") or "").upper()
    if skew == "CALL_SKEW_DEMAND":
        fe_bits.append("25Δ Call skew เด่น")
    elif skew == "PUT_SKEW_DEMAND":
        fe_bits.append("25Δ Put skew เด่น")
    vanna = str(fe_regimes.get("vanna") or "").upper()
    if vanna == "VANNA_TAILWIND":
        fe_bits.append("Vanna เป็นแรงส่งเมื่อ IV ลด")
    elif vanna == "VANNA_HEADWIND":
        fe_bits.append("Vanna เป็นแรงต้านเมื่อ IV เปลี่ยน")
    charm = str(fe_regimes.get("charm") or "").upper()
    if charm == "CHARM_PINNING":
        fe_bits.append("Charm มีโอกาสหน่วงราคาเมื่อ DTE ต่ำ")
    if basis_z is not None and abs(basis_z) >= 2.0:
        fe_bits.append(f"Basis Z {basis_z:+.2f}")
    fe_read = (" " + " · ".join(fe_bits) + ".") if fe_bits else ""

    options_read = (
        f"{gamma_read}{flip_read}{wall_read}"
        + (f" IV {_f(iv)}% · DTE {_f(dte)}d." if iv is not None and dte is not None else "")
        + oi_total + strike_read + fe_read
        + " ข้อมูล OI เป็นยอดสะสมที่เผยแพร่ ใช้ประเมินแนวปะทะร่วมกับพฤติกรรมราคาเท่านั้น."
    )

    primary = execution.get("primary_setup") or {}
    trigger = _n(primary.get("trigger") if primary.get("trigger") is not None else primary.get("entry"))
    stop = _n(primary.get("stop") or primary.get("invalidation") or primary.get("risk_stop"))
    risk_status = str(primary.get("risk_status") or primary.get("risk_gate") or execution.get("risk_status") or "").upper()

    if trigger is not None:
        if "BEAR" in route_bias or str(primary.get("side") or "").upper().startswith("SHORT"):
            confirmation = f"รอราคายืนยันใต้ {_f(trigger)} แล้วค่อยตามฝั่งลง"
            default_stop = range_high if range_high is not None else call_wall
        else:
            confirmation = f"รอราคายืนเหนือ {_f(trigger)} แล้วค่อยตามฝั่งขึ้น"
            default_stop = range_low if range_low is not None else put_wall
    elif upper_test and range_high is not None:
        confirmation = f"รอ M15 ปิดเหนือ {_f(range_high)} แล้ว retest ยืนได้"
        default_stop = range_high
    elif lower_test and range_low is not None:
        confirmation = f"รอ M15 ปิดต่ำกว่า {_f(range_low)} แล้ว retest ไม่ผ่าน"
        default_stop = range_low
    else:
        confirmation = "รอราคาทดสอบขอบกรอบก่อนเพิ่มความเสี่ยง"
        default_stop = put_wall if "BULL" in route_bias else call_wall

    invalidation = stop if stop is not None else default_stop
    if invalidation is not None:
        invalidation_text = (
            f"ยกเลิกฝั่งลงเมื่อราคากลับเหนือ {_f(invalidation)}"
            if "BEAR" in route_bias or str(primary.get("side") or "").upper().startswith("SHORT")
            else f"ยกเลิกฝั่งขึ้นเมื่อราคากลับต่ำกว่า {_f(invalidation)}"
        )
    else:
        invalidation_text = "ยกเลิกทันทีเมื่อระดับที่ใช้ยืนยันถูกทำลาย"

    risk_clause = (
        "Risk Gate ยังไม่ผ่าน จึงไม่เพิ่มความเสี่ยงก่อนเงื่อนไขครบ."
        if risk_status in {"RR_BELOW_MIN", "BLOCKED", "FAIL"}
        else "ไม่ไล่ราคากลางกรอบ; เพิ่มความเสี่ยงหลังยืนยันเท่านั้น."
    )

    psychology = raw_series.get("market_psychology") or {}
    players = psychology.get("players") or {}
    trapped = str(players.get("trapped_side") or "").lower().replace("_", " ")
    psychology_text = ""
    if trapped in {"bull trap", "failed breakout"}:
        psychology_text = " หากเบรกขึ้นแล้วกลับลงใต้ระดับเดิม ฝั่งที่ไล่ซื้อมีโอกาสติดอยู่."
    elif trapped in {"bear trap", "failed breakdown"}:
        psychology_text = " หากหลุดลงแล้ว reclaim กลับ ฝั่งที่ไล่ขายมีโอกาสติดอยู่."

    price_refresh = raw_series.get("late_price_refresh") or ai_result.get("price_refresh") or {}
    quote_age = _n(price_refresh.get("age_seconds"))
    if quote_age is None:
        quote_age = _n((parsed.get("price_conversion") or {}).get("age_seconds"))
    quote_status = str(price_refresh.get("status") or "").upper()
    quote_note = ""
    if quote_status == "FAILED":
        quote_note = (
            f"\n⚠️ ราคา spot ใช้ค่าล่าสุดที่ยืนยันได้ อายุ {_f(quote_age, 0)} วินาที; "
            "ระบบระงับแผนเข้าใหม่จนกว่าจะได้ quote สด"
        )
    elif quote_status == "PRICE_MOVED":
        quote_note = (
            f"\n⚠️ ราคาเปลี่ยน {_f(price_refresh.get('move_points'))} จุดหลังวิเคราะห์; "
            "ยกเลิก pending entry ใหม่และรอคำนวณแผนรอบถัดไป"
        )
    elif quote_age is not None:
        quote_note = f"\nSpot quote age {_f(quote_age, 0)} วินาที"
    result = "\n\n".join(
        [
            f"<b>GOLD MARKET COMMENTARY — SPOT {_observed_local(parsed)} ICT</b>\n"
            f"<b>สถานะ: {status_label} · {bias_label}</b>\n"
            f"ราคา: CFD {_f(cfd)} · FUT {_f(fut)}"
            + (f" · Basis {_f(basis)}" if basis is not None else "")
            + (f" · IV {_f(iv)}%" if iv is not None else "")
            + (f" · DTE {_f(dte)}d" if dte is not None else "")
            + quote_note,
            "<b>โครงสร้างราคาและโมเมนตัม</b>\n" + structure_read + psychology_text,
            "<b>มุมมองออปชันและสถานะคงค้าง (OI)</b>\n" + options_read,
            "<b>กลยุทธ์</b>\n" + f"{confirmation}. {invalidation_text}. {risk_clause}",
        ]
    )
    return _customer_copy_filter(result)

def _valid_until(parsed: dict[str, Any]) -> str:
    try:
        from src.market_state import desk_note_schedule
        return str(
            desk_note_schedule(parsed.get("observed_at") or parsed.get("retrieved_at"))
            .get("valid_until_label")
            or "-"
        )
    except Exception:
        return "-"


def _wall_tag(target: float | None, gamma: dict[str, Any]) -> str:
    if target is None:
        return ""
    put_wall = _n(gamma.get("put_wall"))
    call_wall = _n(gamma.get("call_wall"))
    if call_wall is not None and abs(target - call_wall) <= 0.25:
        return " · Call Wall"
    if put_wall is not None and abs(target - put_wall) <= 0.25:
        return " · Put Wall"
    return ""


def _render_legacy_trade_plan(parsed: dict[str, Any], ai_result: dict[str, Any]) -> str:
    execution = _execution(parsed, ai_result)
    active = execution.get("active_trade_state") or (parsed.get("raw_series") or {}).get("active_trade_state") or {}
    if isinstance(active, dict) and str(active.get("status") or "").upper() in {"RUNNING", "TP1_SECURED", "TRAILING"}:
        side = str(active.get("side") or "").upper()
        title = "BUY" if side.startswith("LONG") else "SELL"
        emoji = "🟢" if title == "BUY" else "🔴"
        entry = _n(active.get("entry"))
        current = _n(active.get("current_price") or parsed.get("cfd_price"))
        original_stop = _n(active.get("original_stop"))
        active_stop = _n(active.get("active_stop"))
        unrealized_points = _n(active.get("unrealized_points"))
        unrealized_r = _n(active.get("unrealized_r"))
        hit_tps = [int(x) for x in (active.get("hit_tps") or []) if str(x).isdigit()]
        targets = list(active.get("targets") or [])[:4]
        rr = list(active.get("rr") or [])[:4]
        lines = [
            "<b>🔄 ACTIVE TRADE UPDATE — XAUUSD</b>",
            f"สถานะ: {str(active.get('status')).replace('_', ' ')}"
            + (f" · {unrealized_r:+.2f}R" if unrealized_r is not None else "")
            + (f" · แผนต้นฉบับรอบ: {_observed_local({'observed_at': active.get('origin_as_of')})} น." if active.get("origin_as_of") else ""),
            f"{emoji} <b>{title} @ <code>{_display(entry)}</code></b>"
            + (f" · ราคาปัจจุบัน <code>{_display(current)}</code>" if current is not None else "")
            + (f" · {unrealized_points:+.1f} จุด" if unrealized_points is not None else ""),
            f"• Original SL : <code>{_display(original_stop)}</code>"
            + (f" → Updated SL : <code>{_display(active_stop)}</code>" if active_stop is not None else ""),
        ]
        for i, target in enumerate(targets, 1):
            rr_text = f" ({_n(rr[i-1]):.2f}R)" if i-1 < len(rr) and _n(rr[i-1]) is not None else ""
            marker = " ✅ HIT" if i in hit_tps else " ⏳"
            lines.append(f"• TP{i} : <code>{_display(target)}</code>{rr_text}{marker}")
        if active.get("early_exit"):
            lines.append(f"⚠️ EARLY EXIT / TRAIL SL: {str(active.get('early_exit_reason') or 'โครงสร้างสวนทาง')} ")
        elif 1 in hit_tps and active_stop == entry:
            lines.append("• จัดการออเดอร์: TP1 ถูกแตะแล้ว — SL เลื่อนมาที่ Breakeven เพื่อถือลุ้น TP ต่อ")
        else:
            lines.append("• จัดการออเดอร์: ถือแผนเดิมต่อ ตราบใดที่ Active SL และโครงสร้างยังไม่ถูกทำลาย")
        stats = active.get("stats") or {}
        if stats.get("total"):
            lines.append(
                f"📊 สถิติระบบ: Win Rate {float(stats.get('win_rate') or 0):.1f}% · "
                f"Net {float(stats.get('net_r') or 0):+.1f}R · {int(stats.get('total') or 0)} เทรด"
            )
        return "\n".join(lines)

    pending = [x for x in (execution.get("pending_orders") or []) if isinstance(x, dict)]
    primary = execution.get("primary_setup")
    if not isinstance(primary, dict):
        routes = [x for x in (execution.get("routes") or []) if isinstance(x, dict)]
        bias = str(ai_result.get("structural_bias") or ai_result.get("bias") or "").upper()
        preferred_side = "SHORT" if bias in {"BEARISH", "SELL"} else "LONG" if bias in {"BULLISH", "BUY"} else ""
        primary = next(
            (route for route in routes if str(route.get("side") or "").upper().startswith(preferred_side)),
            routes[0] if routes else {},
        )

    state = str(execution.get("state") or primary.get("state") or "WAIT").upper()
    if (
        not pending
        and str(primary.get("state") or "").upper() not in {"NO_TRADE", "DATA_INSUFFICIENT"}
        and primary.get("trigger") is not None
        and primary.get("stop") is not None
    ):
        targets = [x for x in (primary.get("targets") or []) if x is not None][:4]
        if targets:
            side = str(primary.get("side") or "").upper()
            route = str(primary.get("route") or "").upper()
            order_type = (
                "BUY_LIMIT" if route == "LONG_SUPPORT"
                else "BUY_STOP" if side.startswith("LONG")
                else "SELL_LIMIT" if route == "SELL_REJECTION"
                else "SELL_STOP"
            )
            pending = [{
                "role": "PRIMARY",
                "side": primary.get("side"),
                "order_type": primary.get("order_type") or order_type,
                "entry": primary.get("trigger") or primary.get("entry_reference") or primary.get("entry"),
                "stop": primary.get("stop"),
                "targets": targets,
                "rr": list(primary.get("rr") or [])[:4],
                "risk_status": primary.get("risk_plan_status"),
                "risk_warning": primary.get("risk_plan_warning"),
                "preferred_liquidity_event": primary.get("preferred_liquidity_event"),
            }]

    state_label = {
        "WAIT": "รอยืนยันกรอบ",
        "ARMED": "เข้าใกล้จุดเข้า — ยังไม่ครบเงื่อนไข",
        "TRIGGERED": "แตะระดับแล้ว — รอยืนยัน",
        "TRIGGERED_WAIT_CONFIRMATION": "แตะระดับแล้ว — รอพฤติกรรมราคาที่ระดับ",
        "PENDING_LIQUIDITY_SWEEP": "รอการกวาดสภาพคล่อง",
        "WAIT_LIQUIDITY_SWEEP": "รอการกวาดสภาพคล่อง",
        "CONFIRMED": "พร้อมตามเงื่อนไข",
        "NO_TRADE": "พร้อมวาง Pending แต่ยังไม่ควรเข้าเทรด",
        "COUNTERTREND_ROUTE_CONFIRMED": "สวนโครงสร้างหลัก — รอเพิ่มหลักฐาน",
    }.get(state, "รอยืนยัน")

    risk_warning = ""
    for order in pending:
        rr = list(order.get("rr") or [])
        rr1 = _n(rr[0]) if rr else None
        risk_state = str(order.get("risk_status") or "").upper()
        if risk_state in {"WARNING", "RR_BELOW_MIN", "BLOCKED", "FAIL"}:
            reason = str(order.get("risk_warning") or risk_state).upper()
            if "RR_BELOW_MIN" in reason and rr1 is not None:
                risk_warning = f"R:R1 = {rr1:.2f} (ต่ำกว่าเกณฑ์)"
            elif rr1 is not None and rr1 < 1.0:
                risk_warning = f"R:R1 = {rr1:.2f} (ต่ำกว่าเกณฑ์)"
            else:
                risk_warning = str(order.get("risk_warning") or "เงื่อนไขความเสี่ยงยังไม่ผ่าน")
            break

    header = [
        "<b>🎯 TRADE PLAN — XAUUSD</b>",
        f"สถานะ: {state_label} ({state})" + (f" · ⚠️ {risk_warning}" if risk_warning else ""),
        f"ใช้ได้ถึง: {_valid_until(parsed)}",
    ]
    if not pending:
        header.append("ยังไม่มี Pending Order ที่พร้อมใช้งาน; รอระดับตัดสินถัดไป")
        return "\n".join(header)

    gamma = (_state(parsed).get("gamma") or _state(parsed).get("gex") or {})
    for idx, order in enumerate(pending[:2]):
        side = str(order.get("side") or "").upper()
        title = "BUY" if side.startswith("LONG") else "SELL" if side.startswith("SHORT") else side
        emoji = "🟢" if title == "BUY" else "🔴" if title == "SELL" else "⚪"
        order_type = str(order.get("order_type") or "").replace("_", " ")
        entry = _n(order.get("entry"))
        stop = _n(order.get("stop"))
        risk = abs(entry - stop) if entry is not None and stop is not None else None
        entry_display = _display(order.get("entry"))
        stop_display = _display(order.get("stop"))
        header.append(f"{emoji} <b>{order_type or f'{title} STOP'} : <code>{entry_display}</code></b>")
        header.append(f"• SL : <code>{stop_display}</code>" + (f" ({risk:.1f} จุด)" if risk is not None else ""))
        targets = list(order.get("targets") or [])[:4]
        rr = list(order.get("rr") or [])
        for i, target in enumerate(targets, 1):
            value = _n(target)
            reward = _n(rr[i - 1]) if i - 1 < len(rr) else None
            reward_text = f" ({reward:.2f}R" if reward is not None else " ("
            reward_text += _wall_tag(value, gamma) + ")" if reward is not None else ")"
            if reward is None:
                reward_text = _wall_tag(value, gamma)
            header.append(
                f"• TP{i} : <code>{_display(value)}</code>"
                + (reward_text if reward_text.strip(" ()") else "")
            )
        event = str(order.get("preferred_liquidity_event") or "").upper()
        event_label = {
            "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
        }.get(event)
        if event_label:
            header.append(f"• ก่อนเข้า: ต้องเห็น{event_label}ตามเงื่อนไขของแผน")
        barriers = [
            item for item in (order.get("intervening_levels") or [])
            if isinstance(item, dict) and item.get("price") is not None
        ]
        if barriers:
            barrier_text = " · ".join(
                f"{str(item.get('role') or 'ระดับสำคัญ')} {_f(item.get('price'))}"
                for item in barriers[:3]
            )
            header.append(f"• ระหว่างทาง: {barrier_text}")

        if idx == 0 and len(pending) > 1:
            header.append("—")

    header.extend([
        "เงื่อนไขบริหารออเดอร์:",
        "• ตั้ง SL ทันทีที่เปิดสถานะ และเลื่อน SL มาจุดเข้าเมื่อถึง TP1",
        "• ยกเลิกแผนเมื่อโครงสร้างที่ใช้เป็นเงื่อนไขถูกยกเลิก",
    ])
    return "\n".join(header)



def render_market_commentary(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    *,
    decision: Any = None,
) -> str:
    """Render Card 1 from a supplied canonical DecisionObject when provided.

    Preserve the historical public wrapper for callers that have not migrated.
    The Telegram/LINE/Discord delivery pipeline passes one shared DecisionObject
    explicitly, so its customer messages still use the unified contract.
    """
    if decision is not None:
        from src.decision_object import render_market_analysis_card

        return render_market_analysis_card(decision)
    return _render_legacy_market_commentary(parsed, ai_result)


def render_trade_plan(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    *,
    decision: Any = None,
) -> str:
    """Render Card 2 from a supplied canonical DecisionObject when provided."""
    if decision is not None:
        from src.decision_object import render_trade_plan_card

        return render_trade_plan_card(decision)
    return _render_legacy_trade_plan(parsed, ai_result)


def _news_fresh(item: dict[str, Any]) -> bool:
    freshness = str(item.get("freshness") or item.get("novelty") or "").upper()
    return freshness not in {"STALE", "EXPIRED"}


def _normalize_news_number(value: Any, headline: str) -> str:
    text = str(value).strip()
    if re.search(r"existing\\s+home\\s+sales|home\\s+sales", headline, re.I):
        text = re.sub(r"(?<=\\d)B\\b", "M", text, flags=re.I)
    return text


def _parse_macro_number(value: Any) -> tuple[float, str] | None:
    """Parse comparable numeric macro values; never guess missing units."""
    if value in (None, "") or isinstance(value, bool):
        return None
    text = str(value).strip().replace(",", "").replace("−", "-")
    match = re.fullmatch(
        r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(%|[KMB])?",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    try:
        number = float(match.group(1))
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number):
        return None
    suffix = (match.group(2) or "").upper()
    if suffix == "%":
        return number, "PERCENT"
    scale = {"": 1.0, "K": 1_000.0, "M": 1_000_000.0, "B": 1_000_000_000.0}[suffix]
    return number * scale, "COUNT"


def _macro_surprise(actual: Any, forecast: Any) -> dict[str, Any] | None:
    actual_value = _parse_macro_number(actual)
    forecast_value = _parse_macro_number(forecast)
    if actual_value is None or forecast_value is None:
        return None
    actual_number, actual_unit = actual_value
    forecast_number, forecast_unit = forecast_value
    if actual_unit != forecast_unit:
        return None
    delta = actual_number - forecast_number
    if not math.isfinite(delta):
        return None
    return {
        "actual": actual_number,
        "forecast": forecast_number,
        "delta": delta,
        "unit": actual_unit,
        "relation": (
            "ABOVE" if delta > 1e-9
            else "BELOW" if delta < -1e-9
            else "IN_LINE"
        ),
    }


def _macro_event_kind(headline: str) -> str:
    text = str(headline or "").lower()
    # Check unemployment/claims first: "unemployment" contains "employment".
    if re.search(
        r"unemployment|jobless\\s+claims?|initial\\s+claims|continuing\\s+claims",
        text,
    ):
        return "UNEMPLOYMENT"
    if re.search(r"non.?farm|payroll|adp\\s+employment|employment\\s+change|jobs\\s+added", text):
        return "PAYROLLS"
    if re.search(r"\\bcpi\\b|\\bppi\\b|\\bpce\\b|inflation|consumer\\s+price|producer\\s+price", text):
        return "INFLATION"
    return "OTHER"


def _macro_surprise_note(actual: Any, forecast: Any) -> str:
    if actual in (None, "") or forecast in (None, ""):
        return ""
    surprise = _macro_surprise(actual, forecast)
    if surprise is None:
        return "ยังคำนวณส่วนต่าง Actual/Forecast ไม่ได้ เพราะรูปแบบตัวเลขหรือหน่วยไม่สามารถเทียบกันได้"
    relation = surprise["relation"]
    if relation == "IN_LINE":
        return "ผลจริงเท่ากับคาดการณ์"
    return "ผลจริงสูงกว่าคาดการณ์" if relation == "ABOVE" else "ผลจริงต่ำกว่าคาดการณ์"


def _macro_event_implication(headline: str, actual: Any, forecast: Any) -> str:
    kind = _macro_event_kind(headline)
    surprise = _macro_surprise(actual, forecast)
    if surprise is None:
        return (
            "ยังระบุทิศทาง surprise ไม่ได้จากค่าที่เทียบกันได้ "
            "จึงไม่ควรอนุมานผลต่อ USD หรือทองจาก Actual/Forecast ชุดนี้"
        )

    relation = surprise["relation"]
    if relation == "IN_LINE":
        return (
            "ผลจริงตรงกับคาดการณ์ จึงยังไม่มี surprise จากตัวเลขนี้ "
            "ให้ใช้การตอบสนองของ USD และ Treasury yields ยืนยัน"
        )

    above = relation == "ABOVE"
    if kind == "UNEMPLOYMENT":
        if above:
            return (
                "ตัวเลขสูงกว่าคาดสะท้อนแรงงานอ่อนกว่าคาด ซึ่งอาจลดแรงหนุน USD "
                "และ Treasury yields และอาจหนุนทองคำ ทั้งนี้ให้ยืนยันจากราคา USD/yields หลังประกาศ"
            )
        return (
            "ตัวเลขต่ำกว่าคาดสะท้อนแรงงานแข็งกว่าคาด ซึ่งอาจหนุน USD "
            "และ Treasury yields และอาจกดดันทองคำ ควรยืนยันจากปฏิกิริยาตลาด"
        )
    if kind == "PAYROLLS":
        if above:
            return (
                "การจ้างงานสูงกว่าคาดสะท้อนแรงงานแข็งกว่าคาด ซึ่งอาจหนุน USD "
                "และ Treasury yields และกดดันทองคำ ควรยืนยันจากปฏิกิริยาตลาด"
            )
        return (
            "การจ้างงานต่ำกว่าคาดสะท้อนแรงงานอ่อนกว่าคาด ซึ่งอาจกด USD/yields "
            "และหนุนทองคำ ทั้งนี้ต้องดูการตอบสนองของตลาดจริง"
        )
    if kind == "INFLATION":
        if above:
            return (
                "เงินเฟ้อสูงกว่าคาดอาจเพิ่มแรงกดดันต่อ yields และ USD "
                "ซึ่งอาจกดดันทองคำระยะสั้น แต่ต้องตรวจว่าตลาดตีความผ่าน real yields อย่างไร"
            )
        return (
            "เงินเฟ้อต่ำกว่าคาดอาจลดแรงกดดันต่อ yields/USD และช่วยพยุงทองคำ "
            "แต่ต้องยืนยันกับทิศทาง real yields หลังประกาศ"
        )
    return (
        "ตัวเลขสูง/ต่ำกว่าคาดเป็นข้อมูล surprise เท่านั้น แต่ยังไม่กำหนดทิศทางทองโดยอัตโนมัติ "
        "ให้ตรวจลักษณะของตัวชี้วัดและการตอบสนองของ USD/yields ก่อน"
    )


def render_macro_news(parsed: dict[str, Any], ai_result: dict[str, Any]) -> str:
    """Render the same validated customer event set used by Telegram and Discord."""
    selection = select_customer_news(parsed, limit=5)
    rows = [
        item for item in (selection.get("items") or [])
        if isinstance(item, dict)
    ]
    status = str(selection.get("status") or "UNKNOWN").upper()
    pipeline_status = str(selection.get("pipeline_status") or "UNKNOWN").upper()

    if not rows:
        if status == "NO_NEWS" and pipeline_status == "OK":
            return (
                "📰 ข่าวเศรษฐกิจสหรัฐฯ ที่ควรติดตาม\n"
                "ตรวจสอบ feed สำเร็จแล้วและไม่พบข่าวระดับกลางขึ้นไปในช่วงเวลาที่กำหนด"
            )
        if status in {"PARTIAL", "FAILED", "UNKNOWN"} or pipeline_status != "OK":
            return (
                "📰 ข่าวเศรษฐกิจสหรัฐฯ ที่ควรติดตาม\n"
                "⚠️ รอบนี้ยังยืนยันไม่ได้ว่าไม่มีข่าว เนื่องจาก feed หรือขั้นตอนประมวลผลไม่สมบูรณ์"
            )
        return (
            "📰 ข่าวเศรษฐกิจสหรัฐฯ ที่ควรติดตาม\n"
            "ไม่พบข่าวระดับกลางขึ้นไปในช่วงเวลาที่กำหนดจาก feed ที่ตรวจสอบได้"
        )

    impact_labels = {"CRITICAL": "สำคัญมาก", "HIGH": "สูง", "MEDIUM": "ปานกลาง"}
    stage_labels = {
        "NEW": "เป็นข่าวใหม่",
        "PRE_EVENT": "ใกล้ถึงกำหนดประกาศ",
        "PRE_T15": "ใกล้ถึงกำหนดประกาศ",
        "RELEASED": "ประกาศแล้ว",
        "POST_T5": "ประกาศแล้ว",
    }
    paragraphs = ["📰 ข่าวเศรษฐกิจสหรัฐฯ ที่อาจส่งผลต่อทองคำ"]
    for item in rows:
        headline = str(item.get("headline") or item.get("title") or "ข่าวเศรษฐกิจ").strip()
        impact = str(
            item.get("impact_tier") or item.get("impact") or item.get("event_priority") or "MEDIUM"
        ).upper()
        phase = str(item.get("event_phase") or item.get("phase") or "").strip().upper()
        actual = item.get("actual")
        forecast = item.get("forecast")
        previous = item.get("previous")
        actual = _normalize_news_number(actual, headline) if actual not in (None, "") else actual
        forecast = _normalize_news_number(forecast, headline) if forecast not in (None, "") else forecast
        previous = _normalize_news_number(previous, headline) if previous not in (None, "") else previous
        headline_l = headline.lower()

        if actual not in (None, ""):
            data_text = f"ประกาศจริง {actual}"
            if forecast not in (None, ""):
                data_text += f" เทียบกับคาดการณ์ {forecast}"
            if previous not in (None, ""):
                data_text += f" และครั้งก่อน {previous}"
        elif forecast not in (None, ""):
            data_text = f"ตลาดคาดการณ์ {forecast}"
            if previous not in (None, ""):
                data_text += f" เทียบกับครั้งก่อน {previous}"
            data_text += " โดยยังรอผลประกาศจริง"
        elif previous not in (None, ""):
            data_text = f"ตัวเลขครั้งก่อนอยู่ที่ {previous} และยังไม่มีค่าคาดการณ์รอบใหม่"
        else:
            data_text = "เป็นถ้อยแถลงหรือรายงานที่ไม่มีตัวเลขคาดการณ์ล่วงหน้า"

        surprise_note = _macro_surprise_note(actual, forecast)
        if surprise_note:
            data_text += f" · {surprise_note}"

        if re.search(r"speaks|speech|bessent|powell|federal reserve|treasury", headline_l):
            implication = (
                "ตลาดจะให้น้ำหนักกับน้ำเสียงของผู้กล่าวและทิศทาง Treasury yields มากกว่าตัวเลข "
                "จึงควรรอให้การแถลงจบและดูว่าราคาเคลื่อนไหวสอดคล้องกับ yields หรือไม่"
            )
        elif _macro_event_kind(headline_l) in {"UNEMPLOYMENT", "PAYROLLS", "INFLATION"}:
            implication = _macro_event_implication(headline, actual, forecast)
        elif re.search(r"existing home sales|home sales|housing|building permits|housing starts", headline_l):
            implication = (
                "ข้อมูลนี้สะท้อนภาคที่อยู่อาศัยและกำลังซื้อ ผลต่อทองคำจะมีน้ำหนักขึ้นเมื่อเบี่ยงจากคาดการณ์มาก "
                "และส่งผลต่อมุมมองดอกเบี้ยหรือ Treasury yields"
            )
        elif re.search(r"wholesale inventories|inventories|inventory", headline_l):
            implication = (
                "ข้อมูลสต็อกสินค้ามักมีผลต่อทองคำน้อยกว่าข่าวเงินเฟ้อและแรงงาน "
                "เว้นแต่ผลจริงจะเบี่ยงจากคาดการณ์มากหรือเปลี่ยนมุมมองการเติบโต"
            )
        elif re.search(r"gdp|gross domestic product", headline_l):
            implication = (
                "GDP ที่แข็งกว่าคาดอาจหนุน USD และ yields ขณะที่ตัวเลขอ่อนกว่าคาดอาจกดดันทั้งสองปัจจัย "
                "ทั้งนี้ต้องดูปฏิกิริยาของตลาดหลังประกาศ"
            )
        elif re.search(r"manufacturing|ism|pmi", headline_l):
            implication = (
                "ข้อมูลนี้สะท้อนกิจกรรมเศรษฐกิจและจะมีน้ำหนักมากขึ้นเมื่อ surprise สูง "
                "จึงควรเทียบผลจริงกับคาดการณ์ก่อนประเมินผลต่อ USD และทองคำ"
            )
        elif re.search(r"api|crude|oil|statistical bulletin|energy", headline_l):
            implication = (
                "ผลต่อทองคำโดยตรงมักจำกัด เว้นแต่ข้อมูลพลังงานจะเปลี่ยนมุมมองเงินเฟ้อหรือทิศทาง USD อย่างมีนัยสำคัญ"
            )
        else:
            implication = (
                "ผลต่อทองคำยังขึ้นกับทิศทาง USD และ Treasury yields หลังตลาดรับข้อมูล "
                "จึงไม่ควรใช้ข่าวเพียงอย่างเดียวกำหนดทิศทาง"
            )

        stage = stage_labels.get(phase, "")
        impact_label = impact_labels.get(impact, "ติดตาม")
        event_time = str(item.get("event_time") or "").strip()
        time_note = f" (กำหนดการ {event_time})" if event_time else ""
        paragraphs.append(
            f"{headline} เป็นข่าวระดับ{impact_label}"
            + (f" และ{stage}" if stage else "")
            + time_note
            + f" {data_text}. {implication}"
        )

    if status in {"PARTIAL", "FAILED", "UNKNOWN"} or pipeline_status != "OK":
        paragraphs.append(
            "⚠️ รายการที่แสดงเป็นข้อมูลบางส่วนหรือยังยืนยันสถานะ feed ไม่ได้ "
            "จึงอาจมีเหตุการณ์อื่นที่ยังไม่ถูกดึงเข้ามา"
        )
    paragraphs.append(
        "ในภาพรวม ควรหลีกเลี่ยงการเปิดสถานะระหว่างช่วงประกาศข่าว "
        "และรอให้ราคาแสดงการยืนเหนือหรือใต้ระดับสำคัญ พร้อมดูทิศทาง USD และ Treasury yields ก่อนใช้แผน"
    )
    return "\n\n".join(paragraphs)

__all__ = ["render_market_commentary", "render_trade_plan", "render_macro_news"]
