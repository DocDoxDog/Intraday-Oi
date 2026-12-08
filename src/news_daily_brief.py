"""Daily USD news board built from the existing governed news payload.

This module is presentation/state only. It does not invent a new news signal or
change the existing ranking/event-clock logic.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ICT = ZoneInfo("Asia/Bangkok")
DEFAULT_STATE = Path(".runtime/news_daily_delivery.json")


def _dt(value: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _impact_rank(value: Any) -> int:
    return {"CRITICAL": 3, "HIGH": 3, "MEDIUM": 2, "LOW": 1}.get(
        str(value or "").upper(), 0
    )


def _day_events(rows: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    local_day = now.astimezone(ICT).date()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        currency = str(row.get("currency") or row.get("country") or "").upper()
        if currency != "USD":
            continue
        if _impact_rank(row.get("impact_tier") or row.get("impact")) < 2:
            continue
        event_dt = _dt(row.get("event_time") or row.get("published_at"))
        if event_dt is None or event_dt.astimezone(ICT).date() != local_day:
            continue
        key = str(
            row.get("event_key")
            or row.get("external_id")
            or row.get("headline")
            or row.get("event")
            or ""
        ).strip().lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    out.sort(
        key=lambda row: (
            _dt(row.get("event_time") or row.get("published_at")) or datetime.max.replace(tzinfo=timezone.utc),
            -_impact_rank(row.get("impact_tier") or row.get("impact")),
        )
    )
    return out


def _state_path() -> Path:
    return Path(
        __import__("os").environ.get("OI_NEWS_DAILY_STATE_PATH") or DEFAULT_STATE
    )


def _load() -> dict[str, Any]:
    path = _state_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _save(state: dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _key(kind: str, now: datetime) -> str:
    return f"{now.astimezone(ICT).date().isoformat()}:{kind}"


def already_sent(kind: str, now: datetime) -> bool:
    return bool(_load().get(_key(kind, now)))


def mark_sent(kind: str, now: datetime) -> None:
    state = _load()
    state[_key(kind, now)] = now.astimezone(timezone.utc).isoformat()
    _save(state)


def _fmt_time(value: Any) -> str:
    dt = _dt(value)
    return dt.astimezone(ICT).strftime("%H:%M") if dt else "—"


def _fmt_value(value: Any) -> str:
    return "—" if value in (None, "") else str(value)


def _event_line(row: dict[str, Any], now: datetime, *, evening: bool) -> str:
    title = str(row.get("event") or row.get("headline") or "USD event").strip()
    impact = str(row.get("impact_tier") or row.get("impact") or "UNKNOWN").upper()
    actual = row.get("actual")
    forecast = row.get("forecast")
    previous = row.get("previous")
    event_dt = _dt(row.get("event_time") or row.get("published_at"))
    released = event_dt is not None and event_dt <= now.astimezone(timezone.utc)
    status = "ออกแล้ว" if released else "รอประกาศ"
    values = []
    if actual not in (None, ""):
        values.append(f"A {_fmt_value(actual)}")
    if forecast not in (None, ""):
        values.append(f"F {_fmt_value(forecast)}")
    if previous not in (None, ""):
        values.append(f"P {_fmt_value(previous)}")
    value_text = " | ".join(values)
    why = str(row.get("why_it_matters") or row.get("summary") or "").strip()
    if len(why) > 120:
        why = why[:117].rstrip() + "..."
    line = f"{_fmt_time(row.get('event_time') or row.get('published_at'))} | {impact} | {title} | {status}"
    if value_text:
        line += f" | {value_text}"
    if evening and why:
        line += f" | {why}"
    return line


def build_daily_news_board(
    rows: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    evening: bool = False,
) -> str:
    now = now or datetime.now(timezone.utc)
    events = _day_events(rows, now)
    label = "NEWS — EVENING MAP" if evening else "NEWS — TODAY"
    lines = [label, f"USD events: {len(events)}"]
    if not events:
        lines.append("วันนี้ยังไม่พบ USD event ระดับ Medium/High จาก news feed ที่ผ่านการคัดกรอง")
        return "\n".join(lines)

    for row in events:
        lines.append(_event_line(row, now, evening=evening))

    if evening:
        released = [r for r in events if (_dt(r.get("event_time") or r.get("published_at")) or datetime.max.replace(tzinfo=timezone.utc)) <= now.astimezone(timezone.utc)]
        upcoming = [r for r in events if r not in released]
        lines.append("")
        lines.append(
            f"สถานะเย็นนี้: ประกาศแล้ว {len(released)} | เหลือรอ {len(upcoming)}"
        )
        lines.append(
            "อ่านข่าวร่วมกับ price reaction และระดับจาก market plan เดิม; "
            "ตัวเลขข่าวอย่างเดียวไม่ใช่สัญญาณเข้าเทรด"
        )
    return "\n".join(lines)


def maybe_daily_board(
    rows: list[dict[str, Any]],
    *,
    now: datetime,
) -> tuple[str, str] | None:
    local = now.astimezone(ICT)
    kind = None
    if local.hour == 7 and local.minute < 30:
        kind = "morning"
    elif local.hour == 18 and local.minute < 30:
        kind = "evening"
    if not kind or already_sent(kind, now):
        return None
    return kind, build_daily_news_board(rows, now=now, evening=(kind == "evening"))


__all__ = ["build_daily_news_board", "maybe_daily_board", "already_sent", "mark_sent"]


__all__ = ["build_daily_news_board", "maybe_daily_board"]
