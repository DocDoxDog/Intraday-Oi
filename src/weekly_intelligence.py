"""Weekly intelligence reports for GOLD OI BOT.

Saturday:
- recap the completed Monday-Friday trading week
- summarize price/trend/volatility/OI/GEX
- summarize the most relevant released macro/news events
- identify what actually changed during the week

Sunday:
- build the next Monday-Friday plan
- list the upcoming macro/news calendar
- carry forward current structural levels
- produce bull/base/bear conditions and a watchlist

This module is deterministic and source-bound. It does not scrape QuikStrike and
does not invent prices or event values when the source is unavailable.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Any
from src.delivery_outbox import (
    DeliveryClaim,
    claim_delivery_outbox,
    complete_delivery_outbox,
    fail_delivery_outbox,
)

BANGKOK = timezone(timedelta(hours=7))
UTC = timezone.utc

NEWS_FIELDS = (
    "source,external_id,headline,summary,url,published_at,event_time,actual,forecast,"
    "previous,event_status,category,relevance,calendar_data_status"
)
SNAP_FIELDS = "captured_at,contract,future_price,vol,dte,raw_series"


def _n(v: Any) -> float | None:
    if v in (None, "") or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _dt(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d.astimezone(UTC) if d.tzinfo else None
    except (TypeError, ValueError):
        return None


def _show(v: Any, digits: int = 2) -> str:
    n = _n(v)
    return f"{n:,.{digits}f}" if n is not None else "—"


def _week_bounds(now: datetime) -> tuple[datetime, datetime]:
    local = now.astimezone(BANGKOK)
    # Monday 00:00 ICT -> Friday 23:59:59 ICT for the completed week.
    monday = (local - timedelta(days=local.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    if local.weekday() >= 5:
        end = monday + timedelta(days=5)
    else:
        end = monday + timedelta(days=local.weekday() + 1)
    return monday.astimezone(UTC), end.astimezone(UTC)


def _next_week_bounds(now: datetime) -> tuple[datetime, datetime]:
    local = now.astimezone(BANGKOK)
    monday = (local - timedelta(days=local.weekday()) + timedelta(days=7)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    friday_end = monday + timedelta(days=5)
    return monday.astimezone(UTC), friday_end.astimezone(UTC)


def _dedupe_news(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for row in rows:
        key = (str(row.get("source") or ""), str(row.get("external_id") or ""))
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


def _news_rank(row: dict[str, Any], *, upcoming: bool = False) -> tuple:
    relevance = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}.get(
        str(row.get("relevance") or "").upper(), 0
    )
    category = str(row.get("category") or "").upper()
    category_weight = {
        "MONETARY_POLICY": 6,
        "LABOR": 5,
        "INFLATION": 5,
        "RATES_LIQUIDITY": 4,
        "GROWTH": 3,
    }.get(category, 0)
    event_time = _dt(row.get("event_time")) or _dt(row.get("published_at"))
    timestamp = event_time.timestamp() if event_time else 0
    # For upcoming events, earlier events should come first after priority.
    return (relevance, category_weight, -timestamp if upcoming else timestamp)


def _compact_news(row: dict[str, Any]) -> str:
    headline = str(row.get("headline") or "ข่าวไม่มีหัวข้อ").strip()
    actual = row.get("actual")
    forecast = row.get("forecast")
    previous = row.get("previous")
    facts = []
    if actual not in (None, ""):
        facts.append(f"Actual {_show(actual, 2)}")
    if forecast not in (None, ""):
        facts.append(f"Forecast {_show(forecast, 2)}")
    if previous not in (None, ""):
        facts.append(f"Previous {_show(previous, 2)}")
    suffix = f" | {' / '.join(facts)}" if facts else ""
    return headline + suffix


def _news_reaction(row: dict[str, Any]) -> str:
    points = _n(row.get("m15_range_pts"))
    if points is None:
        return "reaction: not stored"
    return f"M15 range {points:,.1f} pts"


def _weekly_trade_stats(start: datetime, end: datetime) -> dict[str, Any]:
    path = Path("data/journal/trade_history.jsonl")
    if not path.exists():
        return {"total": 0, "available": False, "by_setup": {}}
    closed = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except (TypeError, ValueError):
            continue
        stamp = _dt(row.get("closed_at") or row.get("updated_at"))
        outcome = str(row.get("outcome") or "").upper()
        if stamp is None or not (start <= stamp < end):
            continue
        if outcome not in {"WIN", "LOSS", "BE", "EXPIRED"}:
            continue
        closed.append(row)
    wins = sum(str(row.get("outcome")).upper() == "WIN" for row in closed)
    losses = sum(str(row.get("outcome")).upper() == "LOSS" for row in closed)
    breakeven = sum(str(row.get("outcome")).upper() in {"BE", "EXPIRED"} for row in closed)
    values = [_n(row.get("realized_r")) for row in closed]
    values = [value for value in values if value is not None]
    gross_profit = sum(value for value in values if value > 0)
    gross_loss = abs(sum(value for value in values if value < 0))
    grouped: dict[str, dict[str, Any]] = {}
    for row in closed:
        key = str(row.get("order_type") or row.get("vanna_regime") or "UNKNOWN")
        bucket = grouped.setdefault(key, {"trades": 0, "net_r": 0.0, "wins": 0})
        bucket["trades"] += 1
        bucket["net_r"] += _n(row.get("realized_r")) or 0.0
        bucket["wins"] += int(str(row.get("outcome")).upper() == "WIN")
    return {
        "total": len(closed), "available": True,
        "wins": wins, "losses": losses, "breakeven": breakeven,
        "win_rate": wins / max(wins + losses, 1) * 100.0,
        "net_r": sum(values),
        "expectancy_r": sum(values) / len(values) if values else None,
        "profit_factor": gross_profit / gross_loss if gross_loss else None,
        "by_setup": grouped,
    }


def _load_news_archive(start: datetime, end: datetime) -> list[dict[str, Any]]:
    path = Path("data/news/news_history.jsonl")
    if not path.exists():
        return []
    merged: dict[str, dict[str, Any]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line)
        except (TypeError, ValueError):
            continue
        uid = str(item.get("news_uid") or item.get("title") or item.get("recorded_at_utc") or "")
        prior = merged.get(uid, {})
        merged[uid] = {
            **prior,
            **{key: value for key, value in item.items() if value not in (None, "")},
        }
    rows = []
    for item in merged.values():
        event_time = item.get("scheduled_at_utc") or item.get("event_time") or item.get("published_at_utc")
        stamp = _dt(event_time)
        if stamp is None or not (start <= stamp < end):
            continue
        rows.append({
            **item,
            "external_id": item.get("news_uid"),
            "headline": item.get("title") or item.get("headline"),
            "event_time": event_time,
            "relevance": item.get("relevance") or item.get("impact"),
            "published_at": item.get("published_at_utc"),
        })
    return _dedupe_news(rows)


def _normalize_market_news(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        normalized.append({
            **item,
            "external_id": item.get("news_uid") or item.get("external_id"),
            "headline": item.get("title") or item.get("headline"),
            "event_time": item.get("scheduled_at_utc") or item.get("published_at_utc") or item.get("event_time"),
            "published_at": item.get("published_at_utc") or item.get("published_at"),
            "relevance": item.get("impact") or item.get("relevance"),
        })
    return _dedupe_news(normalized)


def _fetch_market_news(
    client: Any,
    start: datetime,
    end: datetime,
    *,
    upcoming: bool = False,
) -> list[dict[str, Any]]:
    fields = (
        "news_uid,source,currency,impact,title,summary,scheduled_at_utc,"
        "published_at_utc,forecast,previous,actual,m15_range_pts"
    )
    data: dict[str, dict[str, Any]] = {}
    date_fields = ("scheduled_at_utc",) if upcoming else ("scheduled_at_utc", "published_at_utc")
    for field in date_fields:
        try:
            query = (
                client.table("market_news")
                .select(fields)
                .gte(field, start.isoformat())
                .lt(field, end.isoformat())
                .order(field, desc=False)
            )
            for row in query.execute().data or []:
                if isinstance(row, dict):
                    uid = str(row.get("news_uid") or f"{row.get('title')}|{row.get(field)}")
                    data[uid] = {**data.get(uid, {}), **row}
        except Exception:
            continue
    return _normalize_market_news(list(data.values()))


def _fetch_snapshots(client, start: datetime, end: datetime, contract: str | None = None) -> list[dict[str, Any]]:
    """Read OI snapshots from Supabase only; no public Git fallback."""
    if client is None:
        return []
    try:
        query = (
            client.table("options_flow_snapshots")
            .select(SNAP_FIELDS)
            .gte("captured_at", start.isoformat())
            .lt("captured_at", end.isoformat())
            .order("captured_at", desc=False)
        )
        if contract:
            prefix = str(contract).split(" (", 1)[0].strip()
            query = query.ilike("contract", prefix + "%")
        return query.execute().data or []
    except Exception:
        return []


def _fetch_latest_snapshot(client, contract: str | None = None) -> dict[str, Any] | None:
    """Read the latest options snapshot from Supabase only."""
    if client is None:
        return None
    try:
        query = (
            client.table("options_flow_snapshots")
            .select(SNAP_FIELDS)
            .order("captured_at", desc=True)
            .limit(1)
        )
        if contract:
            prefix = str(contract).split(" (", 1)[0].strip()
            query = query.ilike("contract", prefix + "%")
        rows = query.execute().data or []
        return rows[0] if rows else None
    except Exception:
        return None


def _fetch_news(client, start: datetime, end: datetime) -> list[dict[str, Any]]:
    try:
        rows = _fetch_market_news(client, start, end) if client is not None else []
        if rows:
            return rows
    except Exception:
        pass
    if client is not None:
        try:
            query = (
                client.table("news_announcements")
                .select(NEWS_FIELDS)
                .gte("event_time", start.isoformat())
                .lt("event_time", end.isoformat())
                .order("event_time", desc=False)
            )
            rows = query.execute().data or []
            if rows:
                return _dedupe_news(rows)
        except Exception:
            pass
    return _load_news_archive(start, end)


def _fetch_upcoming_news(client, start: datetime, end: datetime) -> list[dict[str, Any]]:
    try:
        rows = _fetch_market_news(client, start, end, upcoming=True) if client is not None else []
        if rows:
            return rows
    except Exception:
        pass
    if client is not None:
        try:
            query = (
                client.table("news_announcements")
                .select(NEWS_FIELDS)
                .gte("event_time", start.isoformat())
                .lt("event_time", end.isoformat())
                .order("event_time", desc=False)
            )
            return _dedupe_news(query.execute().data or [])
        except Exception:
            pass
    return _load_news_archive(start, end)


def _snapshot_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"count": 0}
    prices = [_n(r.get("future_price")) for r in rows if _n(r.get("future_price")) is not None]
    vols = [_n(r.get("vol")) for r in rows if _n(r.get("vol")) is not None]
    first = rows[0]
    last = rows[-1]
    first_raw = first.get("raw_series") or {}
    last_raw = last.get("raw_series") or {}
    first_totals = first_raw.get("totals") or {}
    last_totals = last_raw.get("totals") or {}
    first_gex = first_raw.get("gex") or {}
    last_gex = last_raw.get("gex") or {}
    open_px = prices[0] if prices else None
    close_px = prices[-1] if prices else None
    return {
        "count": len(rows),
        "start": first.get("captured_at"),
        "end": last.get("captured_at"),
        "open": open_px,
        "high": max(prices) if prices else None,
        "low": min(prices) if prices else None,
        "close": close_px,
        "return": (close_px - open_px) / open_px if open_px else None,
        "vol_low": min(vols) if vols else None,
        "vol_high": max(vols) if vols else None,
        "vol_close": vols[-1] if vols else None,
        "oi_open": first_totals.get("open_interest_view_total", first_totals.get("open_interest_total")),
        "oi_close": last_totals.get("open_interest_view_total", last_totals.get("open_interest_total")),
        "gex_open": first_gex.get("net_gex"),
        "gex_close": last_gex.get("net_gex"),
        "call_wall": last_gex.get("call_wall"),
        "put_wall": last_gex.get("put_wall"),
        "gamma_flip": last_gex.get("gamma_flip"),
        "contract": last.get("contract"),
        "oi_totals": last_totals,
        "gex_details": last_gex,
        "expected_ranges": last_raw.get("expected_ranges") or [],
        "latest_captured_at": last.get("captured_at"),
        "dte": last.get("dte"),
        "strike_count": len(last_raw.get("strike_rows") or []),
    }


def _trend_label(metrics: dict[str, Any]) -> str:
    op, cl = _n(metrics.get("open")), _n(metrics.get("close"))
    hi, lo = _n(metrics.get("high")), _n(metrics.get("low"))
    if op is None or cl is None:
        return "ยังสรุปเทรนด์ไม่ได้"
    change = cl - op
    span = (hi - lo) if hi is not None and lo is not None else None
    if span and abs(change) < span * 0.15:
        return "แกว่งออกข้าง / ปิดใกล้กึ่งกลางช่วง"
    return "ขาขึ้น" if change > 0 else "ขาลง" if change < 0 else "ทรงตัว"


def _week_recap_text(
    metrics: dict[str, Any],
    news: list[dict[str, Any]],
    now: datetime,
    trade_stats: dict[str, Any] | None = None,
) -> str:
    """Summarize the completed trading week as a connected market article."""
    local_start = _dt(metrics.get("start"))
    local_end = _dt(metrics.get("end"))
    start_label = local_start.astimezone(BANGKOK).strftime("%d %b") if local_start else "—"
    end_label = local_end.astimezone(BANGKOK).strftime("%d %b") if local_end else "—"
    trend = _trend_label(metrics)
    ret = _n(metrics.get("return"))
    oi_open, oi_close = _n(metrics.get("oi_open")), _n(metrics.get("oi_close"))
    gex_open, gex_close = _n(metrics.get("gex_open")), _n(metrics.get("gex_close"))

    opening = (
        f"ระหว่างวันที่ {start_label} ถึง {end_label} ทองคำเคลื่อนไหวในภาพรวมแบบ{trend} "
        f"โดยเปิดที่ {_show(metrics.get('open'))} ทำจุดสูงสุด {_show(metrics.get('high'))} "
        f"และต่ำสุด {_show(metrics.get('low'))} ก่อนปิดที่ {_show(metrics.get('close'))}."
    )
    if ret is not None:
        opening += f" คิดเป็นการเปลี่ยนแปลง {ret:+.2%} ตลอดสัปดาห์."
    vol_low, vol_high = _n(metrics.get("vol_low")), _n(metrics.get("vol_high"))
    if vol_low is not None and vol_high is not None:
        opening += f" ความผันผวนโดยนัยเคลื่อนไหวในช่วง {vol_low:.2f}% ถึง {vol_high:.2f}%."

    structure = []
    if oi_open is not None and oi_close is not None:
        structure.append(f"OI รวมเปลี่ยนจาก {_show(oi_open, 0)} เป็น {_show(oi_close, 0)}")
    if gex_open is not None and gex_close is not None:
        structure.append(f"Net Gamma เปลี่ยนจาก {_show(gex_open / 1_000_000, 2)}M เป็น {_show(gex_close / 1_000_000, 2)}M")
    walls = (
        f"ระดับอ้างอิงล่าสุดคือ Call Wall {_show(metrics.get('call_wall'))}, "
        f"Put Wall {_show(metrics.get('put_wall'))} และ Gamma Flip {_show(metrics.get('gamma_flip'))}"
    )
    structure_text = (
        "ด้านโครงสร้าง Options พบว่า " + " ขณะที่ ".join(structure) + ". " + walls + "."
        if structure else
        "ข้อมูล OI และ Gamma สำหรับสัปดาห์นี้ยังไม่ครบ จึงยังสรุปการเปลี่ยนแปลงของโครงสร้าง Options ไม่ได้. " + walls + "."
    )

    high_news = sorted(news, key=_news_rank, reverse=True)[:5]
    if high_news:
        news_text = "ข่าวที่มีน้ำหนักในสัปดาห์นี้ ได้แก่ " + "; ".join(
            f"{_compact_news(row)} ({_news_reaction(row)})" for row in high_news
        ) + "."
    else:
        news_text = "ฐานข้อมูลยังไม่มีข่าวย้อนหลังที่เพียงพอสำหรับสรุปปัจจัยเศรษฐกิจของสัปดาห์นี้."

    stats = trade_stats or {}
    if stats.get("available") and stats.get("total"):
        wr = stats.get("win_rate") or 0.0
        pf = stats.get("profit_factor")
        expectancy = stats.get("expectancy_r")
        performance = (
            f"ในบรรดาแผนที่ปิดแล้ว มีทั้งหมด {stats['total']} แผน: "
            f"ชนะ {stats['wins']} แผน แพ้ {stats['losses']} แผน และเสมอหรือหมดอายุ {stats['breakeven']} แผน "
            f"คิดเป็นอัตราชนะ {wr:.1f}% และผลรวม {stats['net_r']:+.2f}R."
        )
        if expectancy is not None:
            performance += f" ค่า Expectancy เฉลี่ย {expectancy:+.2f}R ต่อแผน."
        if pf is not None:
            performance += f" Profit Factor อยู่ที่ {pf:.2f}."
        setups = sorted(
            ((key, value) for key, value in (stats.get("by_setup") or {}).items() if value["trades"] >= 2),
            key=lambda item: item[1]["net_r"], reverse=True,
        )
        if setups:
            key, best = setups[0]
            performance += (
                f" กลุ่มแผนที่ให้ผลรวม R สูงสุดในตัวอย่างนี้คือ {key} "
                f"({best['trades']} แผน, {best['net_r']:+.2f}R)."
            )
        performance += " ผลลัพธ์แสดงเป็นหน่วย R และยังไม่แปลงเป็นเงินบาท เพราะไม่มีข้อมูลความเสี่ยงต่อแผนและขนาดบัญชีที่ยืนยัน."
    else:
        performance = "ยังไม่มีประวัติผลปิดแผนที่ยืนยันได้สำหรับสัปดาห์นี้ จึงไม่คำนวณอัตราชนะหรือผลตอบแทนของระบบ."

    conclusion = (
        "สำหรับสัปดาห์ถัดไป ควรใช้พฤติกรรมราคาที่ระดับสำคัญเป็นหลัก และใช้ OI, Gamma, IV กับข่าวเป็นข้อมูลประกอบ "
        "การเพิ่มหรือลด OI ไม่ได้บอกโดยตรงว่าเป็นแรงซื้อหรือแรงขาย และควรประเมิน Gap กับระดับ Wall ใหม่ก่อนเริ่มแผนทุกครั้ง."
    )
    return "\n\n".join([
        f"🗓 GOLD WEEKLY RECAP — {start_label} ถึง {end_label}",
        opening,
        structure_text,
        news_text,
        performance,
        conclusion,
    ])

def _upcoming_plan_text(
    metrics: dict[str, Any],
    upcoming: list[dict[str, Any]],
    now: datetime,
    previous_news: list[dict[str, Any]] | None = None,
) -> str:
    """Prepare the next trading week as a readable scenario-led article."""
    start, end = _next_week_bounds(now)
    start_label = start.astimezone(BANGKOK).strftime("%d %b")
    end_label = (end - timedelta(seconds=1)).astimezone(BANGKOK).strftime("%d %b")
    trend = _trend_label(metrics)

    events = sorted(
        upcoming,
        key=lambda row: _dt(row.get("event_time")) or datetime.max.replace(tzinfo=UTC),
    )
    events = [
        e for e in events
        if str(e.get("relevance") or "").upper() in {"HIGH", "MEDIUM"}
    ][:8]

    call_wall = metrics.get("call_wall")
    put_wall = metrics.get("put_wall")
    gamma_flip = metrics.get("gamma_flip")
    close = metrics.get("close")
    oi_totals = metrics.get("oi_totals") or {}
    gex_details = metrics.get("gex_details") or {}
    call_oi = (
        oi_totals.get("open_interest_view_call")
        or oi_totals.get("open_interest_call")
        or oi_totals.get("call_open_interest")
        or oi_totals.get("call_oi")
    )
    put_oi = (
        oi_totals.get("open_interest_view_put")
        or oi_totals.get("open_interest_put")
        or oi_totals.get("put_open_interest")
        or oi_totals.get("put_oi")
    )
    total_oi = metrics.get("oi_close")
    latest_stamp = _dt(metrics.get("latest_captured_at"))
    captured_label = (
        latest_stamp.astimezone(BANGKOK).strftime("%a %d %b %H:%M ICT")
        if latest_stamp else "ไม่ทราบเวลา"
    )
    age_hours = (
        (now.astimezone(UTC) - latest_stamp).total_seconds() / 3600
        if latest_stamp else None
    )
    snapshot_recent = age_hours is not None and 0 <= age_hours <= 120
    snapshot_label = (
        "ข้อมูล OI ล่าสุดจากวันศุกร์"
        if snapshot_recent and latest_stamp.astimezone(BANGKOK).weekday() == 4
        else "ข้อมูล OI ล่าสุดที่มี แต่ยังยืนยันไม่ได้ว่าเป็นของวันศุกร์"
        if snapshot_recent
        else "ข้อมูล OI เก่าหรือไม่มี snapshot ล่าสุด จึงห้ามถือระดับเหล่านี้เป็นระดับปัจจุบัน"
    )

    ranges = [
        f"{item.get('title') or item.get('label') or item.get('percent') or 'กรอบราคา'} "
        f"{_show(item.get('lower_cfd', item.get('lower')))} ถึง "
        f"{_show(item.get('upper_cfd', item.get('upper')))}"
        for item in (metrics.get("expected_ranges") or [])[:4]
        if isinstance(item, dict)
        and (item.get("lower_cfd") is not None or item.get("lower") is not None)
        and (item.get("upper_cfd") is not None or item.get("upper") is not None)
    ]

    baseline = (
        f"สัปดาห์ก่อนทองคำปิดในภาพ{trend} ที่ {_show(close)}. "
        f"ระดับ Options ที่ใช้เป็นจุดอ้างอิงคือ Call Wall {_show(call_wall)}, "
        f"Put Wall {_show(put_wall)} และ Gamma Flip {_show(gamma_flip)}."
    )
    inventory = (
        f"{snapshot_label} บันทึกไว้เมื่อ {captured_label} สำหรับสัญญา {metrics.get('contract') or 'ไม่ระบุ'} "
        f"โดยเหลืออายุสัญญา {_show(metrics.get('dte'), 1)} วัน. "
        f"OI รวม {_show(total_oi, 0)} แบ่งเป็น Call {_show(call_oi, 0)} และ Put {_show(put_oi, 0)}; "
        f"การเปลี่ยนแปลงรอบล่าสุดคือ Call {_show(oi_totals.get('oi_change_call'), 0)} และ "
        f"Put {_show(oi_totals.get('oi_change_put'), 0)}. "
        f"Net Gamma อยู่ที่ {_show(gex_details.get('net_gex'))} จากข้อมูล {metrics.get('strike_count', 0)} strikes. "
        "OI เป็นสถานะคงค้าง ไม่ใช่คำสั่งซื้อขายแบบเรียลไทม์ จึงต้องอ่านร่วมกับราคาและปริมาณการซื้อขาย."
    )
    range_text = (
        "Expected Range จาก snapshot นี้อยู่ที่ " + "; ".join(ranges) + "."
        if ranges else
        "snapshot นี้ไม่มี Expected Range ที่ผ่านการปรับให้อยู่บนฐานราคาเดียวกัน จึงไม่แสดงกรอบคาดการณ์."
    )

    scenarios = [
        (
            f"กรณีขาขึ้น: หากราคาทะลุและยืนเหนือ Call Wall {_show(call_wall)} ได้ "
            "พร้อมกลับมาทดสอบแล้วไม่หลุด จึงค่อยประเมินโอกาสต่อเนื่องขึ้น "
            "แต่หากกลับลงมาต่ำกว่าระดับดังกล่าว ให้ยกเลิกสมมติฐานนี้."
        ),
        (
            f"กรณีขาลง: หากราคาหลุดและยืนต่ำกว่า Put Wall {_show(put_wall)} ได้ "
            "พร้อมกลับมาทดสอบแล้วไม่ผ่าน จึงค่อยประเมินโอกาสลงต่อ "
            "แต่หากกลับขึ้นเหนือระดับดังกล่าว ให้ยกเลิกสมมติฐานนี้."
        ),
        (
            f"กรณีแกว่งในกรอบ: หากราคายังอยู่ระหว่าง Put Wall {_show(put_wall)} และ "
            f"Call Wall {_show(call_wall)} ให้ถือว่าตลาดยังอยู่ในช่วงสมดุล และหลีกเลี่ยงการไล่ราคาแถวกลางกรอบ."
        ),
        (
            "กรณีเปิด Gap: หากราคาเปิดสัปดาห์ด้วยช่องว่างที่ข้าม Wall ใด Wall หนึ่ง "
            "ให้รอการค้นหาราคาและการยืนยันบนกรอบ M15 หรือ H1 ก่อนเลือกแผน "
            "ไม่ใช้ระดับเดิมตั้งคำสั่งล่วงหน้าทันที."
        ),
    ]

    if events:
        event_paragraphs = []
        for row in events:
            event_dt = _dt(row.get("event_time"))
            stamp = event_dt.astimezone(BANGKOK).strftime("%a %d %b %H:%M ICT") if event_dt else "เวลาไม่ระบุ"
            event_paragraphs.append(f"{_compact_news(row)} มีกำหนด {stamp}")
        news_text = "ปฏิทินเศรษฐกิจที่ควรติดตามในสัปดาห์ใหม่ ได้แก่ " + "; ".join(event_paragraphs) + "."
    else:
        news_text = "ยังไม่มีปฏิทินข่าวสำคัญที่บันทึกไว้สำหรับสัปดาห์ใหม่; ควรตรวจสอบกำหนดการอีกครั้งก่อนเริ่มซื้อขาย."

    carried = sorted(previous_news or [], key=_news_rank, reverse=True)[:3]
    if carried:
        carry_text = (
            "ประเด็นจากสัปดาห์ก่อนที่ควรติดตามต่อ ได้แก่ "
            + "; ".join(
                f"{_compact_news(row)} ({_news_reaction(row)})"
                for row in carried
            )
            + "."
        )
    else:
        carry_text = "ยังไม่มีข่าวย้อนหลังที่บันทึกไว้เพียงพอสำหรับระบุประเด็นที่ต้องติดตามต่อ."

    risk = (
        "หาก IV เพิ่มขึ้นพร้อมกับราคาทะลุระดับสำคัญ ความเสี่ยงที่ราคาเร่งตัวและเกิด Slippage จะสูงขึ้น; "
        "แต่ถ้า IV ลดลงและราคายังอยู่ระหว่าง Wall ให้ระวังการแกว่งกลับเข้ากรอบมากกว่าการไล่ Breakout. "
        "การเคลื่อนไหวหลังข่าวควรแยกแรงกระแทกระยะสั้นออกจากการเปลี่ยนแปลงแนวโน้มนโยบาย."
    )
    execution = (
        "นี่คือแผนเชิงเงื่อนไขสำหรับเตรียมตัว ไม่ใช่คำสั่งซื้อขายล่วงหน้า จึงยังไม่กำหนด Entry, SL หรือ TP "
        "จนกว่าจะเห็นราคาเปิดและสัญญาณยืนยันจริงในสัปดาห์ใหม่. ก่อนเปิดสถานะต้องตรวจราคา CFD-equivalent, Basis, "
        "OI/Gamma และข่าวอีกครั้ง; หาก snapshot เป็น STALE หรือ INVALID ให้ยกเลิกการใช้ระดับนั้น. "
        "ในเช้าวันจันทร์ให้เริ่มจากตรวจ Gap เทียบกรอบเดิม แล้วจึงประเมิน Wall, Gamma, IV และข่าวก่อนเลือก setup."
    )

    return "\n\n".join([
        f"🧭 GOLD WEEKLY PLAN — {start_label} ถึง {end_label}",
        baseline,
        inventory,
        range_text,
        *scenarios,
        news_text,
        carry_text,
        risk,
        execution,
    ])

def build_weekly_report(mode: str, *, now: datetime | None = None) -> str:
    from src.supabase_client import get_client

    current = now or datetime.now(UTC)
    try:
        try:
            client = get_client()
        except Exception as database_error:
            client = None
            print(
                f"🟠 Weekly report using committed GitHub archives; Supabase unavailable: "
                f"{type(database_error).__name__}",
                flush=True,
            )

        if mode == "weekly_recap":
            start, end = _week_bounds(current)
            latest = _fetch_latest_snapshot(client)
            latest_contract = latest.get("contract") if latest else None
            rows = _fetch_snapshots(client, start, end, contract=latest_contract)
            metrics = _snapshot_metrics(rows)
            news = _fetch_news(client, start, end)
            trade_stats = _weekly_trade_stats(start, end)
            if not rows:
                if client is None:
                    return (
                        "<b>🗓 GOLD WEEKLY RECAP</b>\\n\\n"
                        "ไม่มี OI snapshot ใน Supabase และแหล่งข้อมูลใช้งานไม่ได้ "
                        "(source unavailable); ไม่สร้างตัวเลขประมาณค่า"
                    )
                return (
                    "<b>🗓 GOLD WEEKLY RECAP</b>\\n\\n"
                    "ยังไม่มีข้อมูลสัปดาห์ที่ปิดล่าสุด จึงไม่สร้างตัวเลขประมาณค่า"
                )
            return _week_recap_text(metrics, news, current, trade_stats)

        if mode == "weekly_plan":
            previous_start, previous_end = _week_bounds(current)
            latest = _fetch_latest_snapshot(client)
            latest_contract = latest.get("contract") if latest else None
            rows = _fetch_snapshots(client, previous_start, previous_end, contract=latest_contract)
            metrics = _snapshot_metrics(rows)
            if latest:
                latest_metrics = _snapshot_metrics([latest])
                for key in (
                    "close", "oi_close", "call_wall", "put_wall", "gamma_flip", "contract",
                    "oi_totals", "gex_details", "latest_captured_at",
                    "dte", "strike_count", "expected_ranges",
                ):
                    if latest_metrics.get(key) is not None:
                        metrics[key] = latest_metrics[key]
            start, end = _next_week_bounds(current)
            upcoming = _fetch_upcoming_news(client, start, end)
            previous_news = _fetch_news(client, previous_start, previous_end)
            if not metrics.get("close"):
                if client is None:
                    return (
                        "<b>🧭 GOLD WEEKLY PLAN</b>\\n\\n"
                        "ไม่มี OI snapshot ล่าสุดใน Supabase และแหล่งข้อมูลใช้งานไม่ได้ "
                        "(source unavailable); ไม่สร้างแผนจากข้อมูลที่ไม่ยืนยัน"
                    )
                return (
                    "<b>🧭 GOLD WEEKLY PLAN</b>\\n\\n"
                    "ยังไม่มีข้อมูล closing state ที่เพียงพอสำหรับวางแผนสัปดาห์ใหม่"
                )
            return _upcoming_plan_text(metrics, upcoming, current, previous_news)

        raise ValueError(f"UNKNOWN_WEEKLY_MODE:{mode}")
    except Exception as exc:
        label = "GOLD WEEKLY RECAP" if mode == "weekly_recap" else "GOLD WEEKLY PLAN"
        return (
            f"<b>🟠 {label}</b>\\n\\n"
            "ฐานข้อมูลสรุปรายสัปดาห์ใช้ไม่ได้ในรอบนี้ จึงไม่สร้างตัวเลขจากข้อมูลที่ไม่ยืนยัน "
            f"(source unavailable: {type(exc).__name__})\\n\\n"
            "Telegram delivery ยังทำงานผ่าน recipient registry / cache ตามที่มีอยู่"
        )

WEEKLY_DELIVERY_STATE_PATH = Path(
    os.environ.get("OI_WEEKLY_DELIVERY_STATE_PATH") or ".runtime/weekly_delivery_state.json"
)
WEEKLY_STATE_MAX_AGE_DAYS = 180


def _load_weekly_delivery_state() -> dict[str, Any]:
    path = WEEKLY_DELIVERY_STATE_PATH
    if not path.exists():
        return {"sent": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError("WEEKLY_DELIVERY_STATE_UNREADABLE") from exc
    sent = payload.get("sent") if isinstance(payload, dict) else None
    if not isinstance(sent, dict):
        raise RuntimeError("WEEKLY_DELIVERY_STATE_INVALID_SCHEMA")
    return {"sent": sent}


def _save_weekly_delivery_state(state: dict[str, Any]) -> None:
    path = WEEKLY_DELIVERY_STATE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)


def _weekly_delivery_identity(mode: str, report: str, now: datetime) -> tuple[str, str]:
    local = now.astimezone(BANGKOK)
    iso_year, iso_week, _ = local.isocalendar()
    digest = hashlib.sha256(report.encode("utf-8")).hexdigest()[:20]
    week_key = f"{iso_year}-W{iso_week:02d}"
    return week_key, f"{mode}:{week_key}:{digest}"


def _weekly_state_key(platform: str, recipient_id: str, report_key: str) -> str:
    return f"{platform}:{recipient_id}:{report_key}"


def _weekly_state_mark_sent(
    state: dict[str, Any],
    *,
    platform: str,
    recipient_id: str,
    report_key: str,
    now: datetime,
) -> None:
    state.setdefault("sent", {})[
        _weekly_state_key(platform, recipient_id, report_key)
    ] = now.astimezone(UTC).isoformat()
    cutoff = now.astimezone(UTC) - timedelta(days=WEEKLY_STATE_MAX_AGE_DAYS)
    kept: dict[str, str] = {}
    for key, value in state["sent"].items():
        try:
            stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if stamp.tzinfo is not None and stamp >= cutoff:
            kept[str(key)] = stamp.astimezone(UTC).isoformat()
    state["sent"] = kept
    _save_weekly_delivery_state(state)


def send_weekly_report(
    mode: str,
    *,
    now: datetime | None = None,
    dry_run: bool | None = None,
) -> dict[str, Any]:
    """Build and deliver a weekly report under durable per-recipient claims."""
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("WEEKLY_REPORT_TIME_MUST_BE_TIMEZONE_AWARE")
    if mode not in {"weekly_recap", "weekly_plan"}:
        raise ValueError(f"UNKNOWN_WEEKLY_MODE:{mode}")

    report = build_weekly_report(mode, now=current)
    if dry_run is None:
        dry_run = os.environ.get("OI_DRY_RUN", "").strip().lower() in {
            "1", "true", "yes", "on",
        }
    week_key, report_key = _weekly_delivery_identity(mode, report, current)
    phase = f"WEEKLY_{mode.upper()}"
    payload_metadata = {
        "mode": mode,
        "week": week_key,
        "report_chars": len(report),
    }
    diagnostics: dict[str, Any] = {
        "mode": mode,
        "week": week_key,
        "report_chars": len(report),
        "dry_run": bool(dry_run),
        "channels": {},
        "errors": [],
    }
    if dry_run:
        diagnostics["status"] = "DRY_RUN"
        diagnostics["preview"] = report[:500]
        print(
            f"[weekly] DRY_RUN mode={mode} week={week_key} "
            f"report_chars={len(report)}; no customer channel was contacted",
            flush=True,
        )
        return diagnostics

    from src.supabase_client import (
        get_active_chat_ids,
        get_active_line_user_ids,
        record_delivery_event,
    )
    from src.recipient_memory import clean_chat_ids, load_cached_chat_ids
    from src import telegram, line, discord

    try:
        state = _load_weekly_delivery_state()
        # Fail closed before any channel call if the local recovery checkpoint
        # cannot be read or persisted.
        _save_weekly_delivery_state(state)
    except Exception as exc:
        diagnostics["status"] = "STATE_UNAVAILABLE"
        diagnostics["errors"].append(f"delivery_state:{type(exc).__name__}")
        print("[weekly] delivery state unavailable; no customer channel was contacted", flush=True)
        return diagnostics

    def _claim(platform: str, recipient_id: str) -> DeliveryClaim:
        return claim_delivery_outbox(
            channel=platform,
            recipient_id=recipient_id,
            event_id=report_key,
            phase=phase,
            payload=payload_metadata,
        )

    def _record_audit(
        platform: str,
        recipient_id: str,
        status: str,
        count: int,
        error: str | None,
    ) -> None:
        try:
            record_delivery_event(
                platform=platform,
                recipient_id=recipient_id,
                ref_id=report_key,
                status=status,
                message_count=count,
                error=error,
                source="weekly_intelligence",
            )
        except Exception as audit_error:
            diagnostics["errors"].append(
                f"{platform}_audit:{type(audit_error).__name__}"
            )

    def _finalize_claim(
        platform: str,
        recipient_id: str,
        claim: DeliveryClaim,
        status: str,
        count: int,
        error: str | None,
    ) -> None:
        try:
            if str(status).upper() == "SENT":
                finalized = complete_delivery_outbox(
                    claim,
                    channel=platform,
                    recipient_id=recipient_id,
                    event_id=report_key,
                    phase=phase,
                    message_count=count,
                )
                if not finalized:
                    diagnostics["errors"].append(f"{platform}_outbox_complete:LEASE_LOST")
                # The provider confirmed delivery. Keep the runner-local
                # recovery checkpoint even if the subsequent outbox update fails.
                _weekly_state_mark_sent(
                    state,
                    platform=platform,
                    recipient_id=recipient_id,
                    report_key=report_key,
                    now=current,
                )
            else:
                failed = fail_delivery_outbox(
                    claim,
                    channel=platform,
                    recipient_id=recipient_id,
                    event_id=report_key,
                    phase=phase,
                    message_count=count,
                    error=error or status,
                )
                if not failed:
                    diagnostics["errors"].append(f"{platform}_outbox_fail:LEASE_LOST")
        except Exception as outbox_error:
            diagnostics["errors"].append(
                f"{platform}_outbox_finalize:{type(outbox_error).__name__}"
            )
        _record_audit(platform, recipient_id, status, count, error)

    def _claim_recipients(
        platform: str,
        recipient_ids: list[str],
    ) -> tuple[dict[str, DeliveryClaim], dict[str, str]]:
        claims: dict[str, DeliveryClaim] = {}
        denied: dict[str, str] = {}
        for recipient_id in recipient_ids:
            key = _weekly_state_key(platform, recipient_id, report_key)
            if key in state["sent"]:
                denied[recipient_id] = "LOCAL_ALREADY_SENT"
                continue
            try:
                claim = _claim(platform, recipient_id)
            except Exception as exc:
                diagnostics["errors"].append(
                    f"{platform}_outbox_claim:{type(exc).__name__}"
                )
                denied[recipient_id] = "OUTBOX_UNAVAILABLE"
                continue
            if claim.claimed:
                claims[recipient_id] = claim
            else:
                denied[recipient_id] = claim.status
        return claims, denied

    registry_available = False
    try:
        registry_ids = clean_chat_ids(get_active_chat_ids())
        registry_available = True
    except Exception as exc:
        registry_ids = []
        diagnostics["errors"].append(f"telegram_registry:{type(exc).__name__}")
    try:
        cached_ids = load_cached_chat_ids()
    except Exception as exc:
        cached_ids = []
        diagnostics["errors"].append(f"telegram_cached_recipients:{type(exc).__name__}")
    configured = clean_chat_ids(
        str(os.environ.get("OI_ACTIVE_TELEGRAM_CHAT_IDS") or "").split(",")
    )
    if registry_available:
        chat_ids = clean_chat_ids(list(registry_ids or []) + list(configured or []))
    else:
        chat_ids = clean_chat_ids(list(cached_ids or []) + list(configured or []))

    telegram_claims, telegram_denied = _claim_recipients("telegram", chat_ids)
    telegram_statuses: dict[str, str] = {}
    if telegram_claims:
        try:
            from src.recipient_memory import save_authorized_chat_ids
            save_authorized_chat_ids(chat_ids)
        except Exception as exc:
            diagnostics["errors"].append(f"telegram_recipient_cache:{type(exc).__name__}")

        def telegram_audit(status: str, cid: str, count: int, error: str | None) -> None:
            claim = telegram_claims.get(cid)
            if claim is None:
                return
            normalized = str(status).upper()
            telegram_statuses[cid] = normalized
            _finalize_claim("telegram", cid, claim, normalized, count, error)

        try:
            telegram.send_news(
                report,
                chat_ids=list(telegram_claims),
                audit_callback=telegram_audit,
            )
        except Exception as exc:
            diagnostics["errors"].append(f"telegram_delivery:{type(exc).__name__}")
            for cid, claim in telegram_claims.items():
                if cid not in telegram_statuses:
                    telegram_statuses[cid] = "FAILED"
                    _finalize_claim(
                        "telegram", cid, claim, "FAILED", 0,
                        f"{type(exc).__name__}",
                    )
        diagnostics["channels"]["telegram"] = {
            "status": (
                "PARTIAL_OR_FAILED"
                if any(reason == "OUTBOX_UNAVAILABLE" for reason in telegram_denied.values())
                or not telegram_statuses
                or not all(value == "SENT" for value in telegram_statuses.values())
                else "SENT"
            ),
            "recipients_attempted": len(telegram_claims),
            "recipients_skipped": telegram_denied,
        }
    else:
        diagnostics["channels"]["telegram"] = {
            "status": (
                "ALREADY_SENT" if chat_ids and all(v == "LOCAL_ALREADY_SENT" for v in telegram_denied.values())
                else "OUTBOX_BLOCKED" if any(v == "OUTBOX_UNAVAILABLE" for v in telegram_denied.values())
                else "ALREADY_SENT_OR_IN_PROGRESS" if telegram_denied
                else "NO_RECIPIENTS"
            ),
            "recipients_attempted": 0,
            "recipients_skipped": telegram_denied,
        }

    # The Discord digest uses its own per-chunk checkpoint as well as the
    # recipient-level outbox claim. Together they cover runner restart midway
    # through a multi-message digest.
    if getattr(discord, "enabled", lambda: False)() and hasattr(discord, "send_weekly_report"):
        discord_claims, discord_denied = _claim_recipients("discord", ["weekly-webhook"])
        if discord_claims:
            claim = discord_claims["weekly-webhook"]
            try:
                discord_result = discord.send_weekly_report(mode, report, now=current)
                if discord_result:
                    _finalize_claim("discord", "weekly-webhook", claim, "SENT", 1, None)
                    diagnostics["channels"]["discord"] = {"status": "SENT"}
                else:
                    # False means the local per-chunk state already confirms
                    # delivery or there were no unsent chunks.
                    _finalize_claim("discord", "weekly-webhook", claim, "SENT", 0, None)
                    diagnostics["channels"]["discord"] = {"status": "ALREADY_SENT"}
            except Exception as exc:
                _finalize_claim(
                    "discord", "weekly-webhook", claim, "FAILED", 0,
                    type(exc).__name__,
                )
                diagnostics["channels"]["discord"] = {"status": "FAILED"}
                diagnostics["errors"].append(f"discord_delivery:{type(exc).__name__}")
        else:
            diagnostics["channels"]["discord"] = {
                "status": (
                    "OUTBOX_BLOCKED"
                    if any(reason == "OUTBOX_UNAVAILABLE" for reason in discord_denied.values())
                    else "ALREADY_SENT_OR_IN_PROGRESS" if discord_denied
                    else "NO_RECIPIENTS"
                ),
                "recipients_skipped": discord_denied,
            }
    else:
        diagnostics["channels"]["discord"] = {"status": "DISABLED_OR_SENDER_UNAVAILABLE"}

    try:
        line_ids = sorted({
            str(cid).strip()
            for cid in (get_active_line_user_ids() or [])
            if str(cid).strip()
        })
    except Exception as exc:
        line_ids = []
        diagnostics["errors"].append(f"line_registry:{type(exc).__name__}")

    line_claims, line_denied = _claim_recipients("line", line_ids)
    line_statuses: dict[str, str] = {}
    if line_claims:
        def line_audit(status: str, cid: str, count: int, error: str | None) -> None:
            claim = line_claims.get(cid)
            if claim is None:
                return
            normalized = str(status).upper()
            line_statuses[cid] = normalized
            _finalize_claim("line", cid, claim, normalized, count, error)

        try:
            line.send_news(
                report,
                recipient_ids=list(line_claims),
                audit_callback=line_audit,
            )
        except Exception as exc:
            diagnostics["errors"].append(f"line_delivery:{type(exc).__name__}")
            for cid, claim in line_claims.items():
                if cid not in line_statuses:
                    line_statuses[cid] = "FAILED"
                    _finalize_claim(
                        "line", cid, claim, "FAILED", 0,
                        type(exc).__name__,
                    )
        diagnostics["channels"]["line"] = {
            "status": (
                "PARTIAL_OR_FAILED"
                if any(reason == "OUTBOX_UNAVAILABLE" for reason in line_denied.values())
                or not line_statuses
                or not all(value == "SENT" for value in line_statuses.values())
                else "SENT"
            ),
            "recipients_attempted": len(line_claims),
            "recipients_skipped": line_denied,
        }
    else:
        diagnostics["channels"]["line"] = {
            "status": (
                "ALREADY_SENT" if line_ids and all(v == "LOCAL_ALREADY_SENT" for v in line_denied.values())
                else "OUTBOX_BLOCKED" if any(v == "OUTBOX_UNAVAILABLE" for v in line_denied.values())
                else "ALREADY_SENT_OR_IN_PROGRESS" if line_denied
                else "NO_RECIPIENTS"
            ),
            "recipients_attempted": 0,
            "recipients_skipped": line_denied,
        }

    states = [str(value.get("status")) for value in diagnostics["channels"].values()]
    failed = any(
        state in {"FAILED", "PARTIAL_OR_FAILED", "OUTBOX_BLOCKED"}
        for state in states
    )
    delivered = any(state == "SENT" for state in states)
    diagnostics["status"] = (
        "PARTIAL" if failed and delivered
        else "FAILED" if failed
        else "SENT" if delivered
        else "NO_NEW_DELIVERIES"
    )
    print(
        f"[weekly] status={diagnostics['status']} mode={mode} week={week_key} "
        + " ".join(f"{key}={value.get('status')}" for key, value in diagnostics["channels"].items()),
        flush=True,
    )
    return diagnostics


__all__ = ["build_weekly_report", "send_weekly_report"]
