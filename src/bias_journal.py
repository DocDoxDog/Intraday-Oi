"""Remember each directional call and grade it against later M15 bars.

A new call is stored only when the side changes or the last one is 4h old, so
the scorecard is not inflated by the same view repeated every 15 minutes.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

TABLE = "desk_bias_journal"
HORIZON = timedelta(hours=4)
BAR = timedelta(minutes=15)
MIN_SAMPLE = 20
RIGHT = {"HIT", "DRIFT_RIGHT"}
WRONG = {"MISS", "DRIFT_WRONG"}


def _dt(value: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def grade(row: dict[str, Any], bars: list[dict[str, Any]], now: datetime) -> str | None:
    """HIT/MISS when a level is touched, DRIFT_* at the horizon, None if open."""
    start = _dt(row.get("as_of"))
    if start is None:
        return "UNGRADED"
    sign = 1 if row["side"] == "UP" else -1
    entry = float(row["price"])
    target, line = row.get("target"), row.get("invalidation")
    timed = sorted(((t, b) for b in bars if (t := _dt(b.get("datetime")))), key=lambda x: x[0])
    after = [(t, b) for t, b in timed if start <= t and t + BAR <= now and t < start + HORIZON]
    if now >= start + HORIZON and (not after or after[0][0] > start + 2 * BAR):
        return "UNGRADED"  # history no longer covers this call
    for _, bar in after:
        best = float(bar["high"] if sign > 0 else bar["low"])
        worst = float(bar["low"] if sign > 0 else bar["high"])
        if line is not None and (worst - float(line)) * sign <= 0:
            return "MISS"  # both levels in one bar counts as a miss
        if target is not None and (best - float(target)) * sign >= 0:
            return "HIT"
    if now < start + HORIZON or not after:
        return None
    return "DRIFT_RIGHT" if (float(after[-1][1]["close"]) - entry) * sign > 0 else "DRIFT_WRONG"


def update_journal(client: Any, parsed: dict[str, Any], decision: Any, now: datetime | None = None) -> dict[str, Any]:
    """Grade open calls, store the new one, and return what the note should say."""
    from src.desk_voice import call_levels

    now = now or datetime.now(timezone.utc)
    bars = ((parsed.get("technical_context") or {}).get("ohlcv") or {}).get("m15") or []
    rows = list(client.table(TABLE).select("*").order("as_of", desc=True).limit(60).execute().data or [])
    for row in rows:
        if row.get("outcome") is None:
            outcome = grade(row, bars, now)
            if outcome:
                row["outcome"] = outcome
                client.table(TABLE).update({"outcome": outcome}).eq("as_of", row["as_of"]).execute()

    previous = rows[0] if rows else None
    graded = [r["outcome"] for r in rows if r.get("outcome") in RIGHT | WRONG]
    review: dict[str, Any] = {"previous": previous, "right": sum(o in RIGHT for o in graded), "total": len(graded)}

    call = call_levels(decision)
    as_of = _dt(parsed.get("observed_at") or parsed.get("retrieved_at")) or now
    last = _dt(previous.get("as_of")) if previous else None
    if call and (previous is None or previous["side"] != call["side"] or last is None or as_of - last >= HORIZON):
        client.table(TABLE).insert({"as_of": as_of.isoformat(), **call, "outcome": None}).execute()
    return review


def review_lines(review: dict[str, Any], side: str) -> list[str]:
    lines = []
    previous = review.get("previous")
    if previous:
        said = "ขึ้น" if previous["side"] == "UP" else "ลง"
        result = previous.get("outcome")
        verdict = "ถูกทาง" if result in RIGHT else "ผมพลาด" if result in WRONG else "ยังไม่รู้ผล" if result is None else "ตัดสินไม่ได้"
        flip = " รอบนี้ผมกลับความคิดแล้ว" if side in ("UP", "DOWN") and side != previous["side"] else ""
        lines.append(f"ครั้งก่อนผมบอกฝั่ง{said}ที่ {float(previous['price']):,.0f} → {verdict}{flip}")
    if review.get("total", 0) >= MIN_SAMPLE:
        lines.append(f"สถิติล่าสุด ถูก {review['right']}/{review['total']} ครั้ง")
    return lines
