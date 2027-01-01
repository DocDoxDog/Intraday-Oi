"""Deterministic price-action read from completed bars.

Answers what a desk analyst answers first: where price came from, where it sits,
which levels matter and why, and what has to happen to change the view. It never
creates an order, entry, stop or target.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from src.market_calendar import BAR_MINUTES, is_bar_open, is_market_open, parse_market_timestamp

NEW_YORK = ZoneInfo("America/New_York")
MIN_DAY_BARS = 12      # fewer H1 bars than this is not a usable prior session
MIN_ATR_BARS = 15


def _bars(parsed: dict[str, Any], timeframe: str, now: datetime) -> list[tuple[datetime, float, float, float, float]]:
    rows = ((parsed.get("technical_context") or {}).get("ohlcv") or {}).get(timeframe) or []
    length = timedelta(minutes=BAR_MINUTES[timeframe])
    out = []
    for row in rows:
        try:
            start = parse_market_timestamp(row.get("datetime") or row.get("time"))
            o, h, l, c = (float(row[k]) for k in ("open", "high", "low", "close"))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if start is None or start + length > now or not is_bar_open(start, timeframe):
            continue
        out.append((start, o, h, l, c))
    return sorted(out)


def _trading_day(start: datetime):
    # The gold session rolls at 17:00 New York.
    return (start.astimezone(NEW_YORK) + timedelta(hours=7)).date()


def _atr(bars: list[tuple], period: int = 14) -> float | None:
    if len(bars) < MIN_ATR_BARS:
        return None
    ranges = [
        max(h - l, abs(h - prev[4]), abs(l - prev[4]))
        for prev, (_, _, h, l, _) in zip(bars[-period - 1:-1], bars[-period:])
    ]
    return sum(ranges) / len(ranges)


def _swings(bars: list[tuple], wing: int = 2) -> list[tuple[str, float]]:
    out = []
    for i in range(wing, len(bars) - wing):
        window = bars[i - wing:i + wing + 1]
        if bars[i][2] == max(b[2] for b in window):
            out.append(("ยอดเดิม H1", bars[i][2]))
        if bars[i][3] == min(b[3] for b in window):
            out.append(("ฐานเดิม H1", bars[i][3]))
    return out


def _cluster(candidates: list[tuple[str, float]], tolerance: float) -> list[dict[str, Any]]:
    """Merge levels closer than ``tolerance``; the first name added wins the price."""
    levels: list[dict[str, Any]] = []
    for name, price in candidates:
        for level in levels:
            if abs(level["price"] - price) <= tolerance:
                if name not in level["names"]:
                    level["names"].append(name)
                break
        else:
            levels.append({"price": price, "names": [name]})
    return levels


def build_analyst_read(
    parsed: dict[str, Any],
    *,
    now: datetime | None = None,
    extra_levels: list[tuple[str, float | None]] | None = None,
) -> dict[str, Any]:
    """``extra_levels`` are CFD-basis options/auction levels; they rank first."""
    try:
        price = float(parsed.get("cfd_price"))
    except (TypeError, ValueError):
        return {}
    now = now or parse_market_timestamp(parsed.get("observed_at") or parsed.get("retrieved_at")) or datetime.now(timezone.utc)
    m15, h1 = _bars(parsed, "m15", now), _bars(parsed, "h1", now)
    atr = _atr(m15)
    if atr is None or atr <= 0 or not h1:
        return {}

    days: dict[Any, list[tuple]] = {}
    for bar in h1:
        days.setdefault(_trading_day(bar[0]), []).append(bar)
    current_day = _trading_day(now)
    today = days.get(current_day) or []
    prior = [d for d in sorted(days) if d < current_day and len(days[d]) >= MIN_DAY_BARS]

    candidates: list[tuple[str, float]] = [
        (name, float(value)) for name, value in extra_levels or [] if value and value > 0
    ]
    session: dict[str, Any] = {}
    if prior:
        last = days[prior[-1]]
        candidates += [("High วันก่อน", max(b[2] for b in last)), ("Low วันก่อน", min(b[3] for b in last))]
    if today:
        high, low = max(b[2] for b in today), min(b[3] for b in today)
        candidates += [("High วันนี้", high), ("Low วันนี้", low)]
        session = {"open": today[0][1], "high": high, "low": low}
        if len(prior) >= 3:
            ranges = [max(b[2] for b in days[d]) - min(b[3] for b in days[d]) for d in prior]
            session["range_vs_average"] = (high - low) / (sum(ranges) / len(ranges)) if sum(ranges) else None
    candidates += list(reversed(_swings(h1)))

    levels = _cluster(candidates, atr)
    buffer = atr * 0.5
    above = sorted((x for x in levels if x["price"] > price + buffer), key=lambda x: x["price"])[:2]
    below = sorted((x for x in levels if x["price"] < price - buffer), key=lambda x: -x["price"])[:2]
    return {
        "price": price,
        "atr_m15": atr,
        "market_open": is_market_open(now),
        "session": session,
        "move_4h": price - m15[-16][1] if len(m15) >= 16 else None,
        "resistance": above,
        "support": below,
    }


def _p(value: float) -> str:
    return f"{value:,.2f}"


def _level(level: dict[str, Any]) -> str:
    return f"{_p(level['price'])} ({' + '.join(level['names'][:2])})"


def story_lines(read: dict[str, Any], trends: dict[str, str]) -> list[str]:
    if not read:
        return []
    lines = []
    if not read["market_open"]:
        lines.append("⏸ ตลาดปิดอยู่ ระดับด้านล่างใช้เตรียมตัวก่อนเปิด ไม่ใช่สภาพตลาดสด")
    session, move = read["session"], read["move_4h"]
    parts = []
    if session:
        width = session["high"] - session["low"]
        text = f"วันนี้เปิด {_p(session['open'])} แกว่ง {_p(session['low'])}–{_p(session['high'])} ({_p(width)} จุด"
        ratio = session.get("range_vs_average")
        if ratio is not None:
            text += f" หรือ {ratio:.0%} ของกรอบเฉลี่ยต่อวัน"
        parts.append(text + ")")
        if width > 0:
            position = (read["price"] - session["low"]) / width
            parts.append("ตอนนี้อยู่" + ("โซนบน" if position >= 0.67 else "โซนล่าง" if position <= 0.33 else "กลางกรอบ"))
    if move is not None:
        # Under one M15 ATR over four hours is noise, not direction.
        if abs(move) < read["atr_m15"]:
            parts.append("4 ชั่วโมงล่าสุดแทบไม่ไปไหน")
        else:
            parts.append(f"4 ชั่วโมงล่าสุด{'ขึ้น' if move > 0 else 'ลง'} {_p(abs(move))} จุด")
    if parts:
        lines.append(" · ".join(parts))
    high_tf, low_tf = trends.get("h4"), trends.get("m15")
    if {high_tf, low_tf} == {"bullish", "bearish"}:
        lines.append(
            "H4 ยังเป็นขาลง ส่วน M15 เด้งขึ้น: นับเป็นการรีบาวด์ในภาพลงจนกว่า H1 จะยืนยันกลับตัว"
            if high_tf == "bearish" else
            "H4 ยังเป็นขาขึ้น ส่วน M15 ย่อลง: นับเป็นการพักตัวในภาพขึ้นจนกว่า H1 จะยืนยันกลับตัว"
        )
    return lines


def watch_lines(read: dict[str, Any]) -> list[str]:
    """Conditional if/then map. Conditions to observe, not orders."""
    if not read or not (read["resistance"] or read["support"]):
        return []
    lines = []
    for side, above in (("resistance", True), ("support", False)):
        levels = read[side]
        if not levels:
            lines.append(f"• ด้าน{'บน' if above else 'ล่าง'}: ยังไม่มีระดับอ้างอิงในข้อมูลที่มี")
            continue
        first = levels[0]
        word, back = ("เหนือ", "ใต้") if above else ("ใต้", "เหนือ")
        text = f"• ถ้า M15 ปิด{word} {_level(first)} → "
        text += f"มองต่อ {_level(levels[1])}" if len(levels) > 1 else "ยังไม่มีระดับถัดไปอ้างอิง"
        lines.append(text + f"; ถ้าปิดกลับ{back} {_p(first['price'])} ถือว่าเบรกหลอก")
    if read["resistance"] and read["support"]:
        low, high = read["support"][0]["price"], read["resistance"][0]["price"]
        lines.append(f"• ระหว่าง {_p(low)}–{_p(high)} (กว้าง {(high - low) / read['atr_m15']:.1f}× ATR M15) ยังไม่ไล่ราคา")
    return lines
