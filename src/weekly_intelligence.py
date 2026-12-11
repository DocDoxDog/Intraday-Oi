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

import json
import os
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Any

BANGKOK = timezone(timedelta(hours=7))
UTC = timezone.utc

NEWS_FIELDS = (
    "source,external_id,headline,summary,url,published_at,event_time,actual,forecast,"
    "previous,event_status,category,relevance,calendar_data_status"
)
SNAP_FIELDS = "captured_at,contract,future_price,vol,raw_series"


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


def _load_oi_archive_rows(start: datetime | None = None, end: datetime | None = None) -> list[dict[str, Any]]:
    from src.github_quant_archive import load_oi_archive

    archived = load_oi_archive(start, end, limit=10000)
    rows = []
    for item in archived:
        rows.append({
            "captured_at": item.get("captured_at"),
            "contract": item.get("contract"),
            "future_price": item.get("future_price"),
            "vol": item.get("vol", item.get("iv")),
            "raw_series": item.get("raw_series") or {
                "totals": item.get("totals") or {},
                "gex": item.get("gex") or {},
                "expected_ranges": item.get("expected_ranges") or [],
                "strike_rows": item.get("strike_rows") or [],
                "delta_markers": item.get("delta_markers") or [],
            },
            "dte": item.get("dte"),
        })
    return rows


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
    rows = []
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
        rows = query.execute().data or []
    except Exception:
        rows = []
    if rows:
        return rows
    archived = _load_oi_archive_rows(start, end)
    if contract:
        prefix = str(contract).split(" (", 1)[0].strip().upper()
        archived = [row for row in archived if str(row.get("contract") or "").upper().startswith(prefix)]
    return archived


def _fetch_latest_snapshot(client, contract: str | None = None) -> dict[str, Any] | None:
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
        if rows:
            return rows[0]
    except Exception:
        pass
    archived = _load_oi_archive_rows()
    if contract:
        prefix = str(contract).split(" (", 1)[0].strip().upper()
        archived = [row for row in archived if str(row.get("contract") or "").upper().startswith(prefix)]
    return archived[-1] if archived else None


def _fetch_news(client, start: datetime, end: datetime) -> list[dict[str, Any]]:
    try:
        rows = _fetch_market_news(client, start, end)
        if rows:
            return rows
    except Exception:
        pass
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
        rows = _fetch_market_news(client, start, end, upcoming=True)
        if rows:
            return rows
    except Exception:
        pass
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
        return _load_news_archive(start, end)


def _fetch_snapshots(client, start: datetime, end: datetime, contract: str | None = None) -> list[dict[str, Any]]:
    rows = []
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
        rows = query.execute().data or []
    except Exception:
        rows = []
    if rows:
        return rows
    archived = _load_oi_archive_rows(start, end)
    if contract:
        prefix = str(contract).split(" (", 1)[0].strip().upper()
        archived = [row for row in archived if str(row.get("contract") or "").upper().startswith(prefix)]
    return archived


def _fetch_latest_snapshot(client, contract: str | None = None) -> dict[str, Any] | None:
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
        if rows:
            return rows[0]
    except Exception:
        pass
    archived = _load_oi_archive_rows()
    if contract:
        prefix = str(contract).split(" (", 1)[0].strip().upper()
        archived = [row for row in archived if str(row.get("contract") or "").upper().startswith(prefix)]
    return archived[-1] if archived else None


def _fetch_news(client, start: datetime, end: datetime) -> list[dict[str, Any]]:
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
        query = (
            client.table("news_announcements")
            .select(NEWS_FIELDS)
            .gte("event_time", start.isoformat())
            .lt("event_time", end.isoformat())
            .order("event_time", desc=False)
        )
        return _dedupe_news(query.execute().data or [])
    except Exception:
        return []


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
    local_start = _dt(metrics.get("start"))
    local_end = _dt(metrics.get("end"))
    start_label = local_start.astimezone(BANGKOK).strftime("%d %b") if local_start else "—"
    end_label = local_end.astimezone(BANGKOK).strftime("%d %b") if local_end else "—"
    trend = _trend_label(metrics)
    ret = _n(metrics.get("return"))
    oi_open, oi_close = _n(metrics.get("oi_open")), _n(metrics.get("oi_close"))
    gex_open, gex_close = _n(metrics.get("gex_open")), _n(metrics.get("gex_close"))

    high_news = sorted(news, key=_news_rank, reverse=True)[:5]
    lines = [
        f"<b>🗓 GOLD WEEKLY RECAP — {start_label} → {end_label}</b>",
        "",
        f"<b>ภาพรวม</b> • {trend}",
        f"เปิด {_show(metrics.get('open'))} | สูง {_show(metrics.get('high'))} | ต่ำ {_show(metrics.get('low'))} | ปิด {_show(metrics.get('close'))}",
        f"ผลตอบแทนสัปดาห์ <b>{ret:+.2%}</b>" if ret is not None else "ผลตอบแทนสัปดาห์ —",
        f"IV ช่วงนี้ {_show(metrics.get('vol_low'), 2)}% → {_show(metrics.get('vol_high'), 2)}%",
        "",
        "<b>OI / Gamma</b>",
    ]
    if oi_open is not None and oi_close is not None:
        lines.append(f"OI รวม {_show(oi_open, 0)} → {_show(oi_close, 0)}")
    else:
        lines.append("OI รวม —")
    if gex_open is not None and gex_close is not None:
        lines.append(f"Net GEX {_show(gex_open/1_000_000, 2)}M → {_show(gex_close/1_000_000, 2)}M")
    else:
        lines.append("Net GEX —")
    lines.extend([
        f"Call Wall {_show(metrics.get('call_wall'))} | Put Wall {_show(metrics.get('put_wall'))} | Gamma Flip {_show(metrics.get('gamma_flip'))}",
        "",
        "<b>ข่าวที่มีน้ำหนัก</b>",
    ])
    if high_news:
        for idx, row in enumerate(high_news, 1):
            lines.append(f"{idx}. {_compact_news(row)} · {_news_reaction(row)}")
    else:
        lines.append("ยังไม่มีข่าวย้อนหลังในฐานข้อมูล")
    stats = trade_stats or {}
    lines.extend(["", "<b>ผลลัพธ์แผนเทรด (เฉพาะแผนที่ปิดแล้ว)</b>"])
    if stats.get("available") and stats.get("total"):
        wr = stats.get("win_rate") or 0.0
        pf = stats.get("profit_factor")
        expectancy = stats.get("expectancy_r")
        lines.append(
            f"ปิด {stats['total']} แผน | W {stats['wins']} / L {stats['losses']} / BE {stats['breakeven']} "
            f"| Win rate {wr:.1f}% | Net {stats['net_r']:+.2f}R"
        )
        lines.append(
            f"Expectancy {expectancy:+.2f}R/แผน" if expectancy is not None else "Expectancy —"
        )
        lines.append(f"Profit factor {pf:.2f}" if pf is not None else "Profit factor —")
        setups = sorted(
            ((key, value) for key, value in (stats.get("by_setup") or {}).items() if value["trades"] >= 2),
            key=lambda item: item[1]["net_r"], reverse=True,
        )
        if setups:
            key, best = setups[0]
            lines.append(
                f"Setup ที่ Net R สูงสุดใน sample นี้: {key} ({best['trades']} แผน, {best['net_r']:+.2f}R)"
            )
        lines.append("หมายเหตุ: แสดงผลเป็น R; ยังไม่แปลงเป็น THB เพราะไม่มี risk ต่อแผน/ขนาดบัญชีที่ยืนยัน")
    else:
        lines.append("ยังไม่มี trade-history ที่ยืนยันผลปิดแผนสำหรับสัปดาห์นี้")
    lines.extend([
        "",
        "<b>สิ่งที่ต้องเอาไปต่อ</b>",
        "• อย่าตีความ OI เพิ่ม/ลดเป็นแรงซื้อขายโดยตรง",
        "• ใช้ราคาเป็น directional evidence และ Gamma/OI เป็นโครงสร้างกับกลไก",
        "• สัปดาห์ใหม่ให้เฝ้า gap ของราคา, wall หลัก, IV และข่าวระดับสูงร่วมกัน",
    ])
    return "\n".join(lines)


def _upcoming_plan_text(
    metrics: dict[str, Any],
    upcoming: list[dict[str, Any]],
    now: datetime,
    previous_news: list[dict[str, Any]] | None = None,
) -> str:
    start, end = _next_week_bounds(now)
    start_label = start.astimezone(BANGKOK).strftime("%d %b")
    end_label = (end - timedelta(seconds=1)).astimezone(BANGKOK).strftime("%d %b")
    trend = _trend_label(metrics)

    events = sorted(upcoming, key=lambda row: _dt(row.get("event_time")) or datetime.max.replace(tzinfo=UTC))
    events = [e for e in events if str(e.get("relevance") or "").upper() in {"HIGH", "MEDIUM"}][:8]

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
    captured_label = latest_stamp.astimezone(BANGKOK).strftime("%a %d %b %H:%M ICT") if latest_stamp else "timestamp unknown"
    snapshot_label = (
        "Friday OI snapshot"
        if latest_stamp and latest_stamp.astimezone(BANGKOK).weekday() == 4
        else "Latest available OI snapshot — not confirmed Friday"
    )
    range_lines = [
        f"• {item.get('title') or item.get('label') or item.get('percent') or 'Range'}: "
        f"{_show(item.get('lower_cfd', item.get('lower')))} – "
        f"{_show(item.get('upper_cfd', item.get('upper')))}"
        for item in (metrics.get("expected_ranges") or [])[:4]
        if isinstance(item, dict)
        and (item.get("lower_cfd") is not None or item.get("lower") is not None)
        and (item.get("upper_cfd") is not None or item.get("upper") is not None)
    ]
    if not range_lines:
        range_lines = ["• ไม่มี Expected Range ที่ผ่านการ normalize สำหรับ snapshot นี้"]
    lines = [
        f"<b>🧭 GOLD WEEKLY PLAN — {start_label} → {end_label}</b>",
        "",
        f"<b>Baseline</b> • สัปดาห์ก่อนปิดในภาพ {trend}",
        f"ราคาล่าสุด {_show(close)} | Call Wall {_show(call_wall)} | Put Wall {_show(put_wall)} | Gamma Flip {_show(gamma_flip)}",
        "",
        "<b>Friday OI snapshot</b>",
        f"ข้อมูล ณ {captured_label} | Contract {metrics.get('contract') or '—'} | DTE {_show(metrics.get('dte'), 1)}",
        f"Total OI {_show(total_oi, 0)} | Call OI {_show(call_oi, 0)} | Put OI {_show(put_oi, 0)}",
        f"ΔOI Call {_show(oi_totals.get('oi_change_call'), 0)} | ΔOI Put {_show(oi_totals.get('oi_change_put'), 0)}",
        f"Net GEX {_show(gex_details.get('net_gex'))} | strike rows {metrics.get('strike_count', 0)}",
        "OI คือสถานะคงค้าง ไม่ใช่ order flow แบบ real-time; ใช้คู่กับราคา/volume และเวลา snapshot",
        "",
        "<b>Expected Range จาก Friday OI</b>",
        *range_lines,
        "",
        "<b>แผนหลัก</b>",
        f"1) ถ้ายืนเหนือ Call Wall {_show(call_wall)} ได้ → มอง continuation และใช้ node/ระดับถัดไปเป็นเป้าหมาย",
        f"2) ถ้ายืนต่ำกว่า Put Wall {_show(put_wall)} → ระวัง downside continuation",
        f"3) ถ้าแกว่งระหว่าง Wall → ไม่ไล่กลางกรอบ; รอขอบกรอบและพฤติกรรมราคา",
        "",
        "<b>Macro / News Watch</b>",
    ]
    if events:
        for idx, row in enumerate(events, 1):
            event_dt = _dt(row.get("event_time"))
            stamp = event_dt.astimezone(BANGKOK).strftime("%a %d %H:%M") if event_dt else "เวลา—"
            lines.append(f"{idx}. {stamp} — {_compact_news(row)}")
    else:
        lines.append("ยังไม่มี upcoming calendar ที่เก็บไว้สำหรับสัปดาห์ใหม่")
    carried = sorted(previous_news or [], key=_news_rank, reverse=True)[:3]
    lines.extend(["", "<b>ข่าวสัปดาห์ก่อนที่ยังต้อง carry forward</b>"])
    if carried:
        for row in carried:
            lines.append(f"• {_compact_news(row)} · {_news_reaction(row)}")
    else:
        lines.append("ไม่มีข่าวย้อนหลังที่บันทึกไว้พอสำหรับ carry forward")
    lines.extend([
        "หมายเหตุ: M15 range เป็น reaction metric ไม่ใช่หลักฐานว่าเหตุการณ์นั้นเป็นสาเหตุของการเคลื่อนไหว",
        "",
        "<b>Risk / Regime Watch</b>",
        "• ถ้า IV ขยายพร้อมราคาทะลุระดับสำคัญ ให้ระวังการเร่งตัวและ slippage",
        "• ถ้า IV ลดลงและราคาอยู่ระหว่าง Wall ให้เน้น mean/reversion มากกว่าไล่ breakout",
        "• ข่าวระดับสูงต้องแยก shock ระยะสั้นออกจาก policy path ระยะถัดไป",
        "",
        "<b>Checklist จันทร์เช้า</b>",
        "ราคาเปิดเทียบกับกรอบเดิม → Wall/Gamma → IV → ข่าวสำคัญของวัน → ค่อยเลือก setup",
    ])
    return "\n".join(lines)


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
            rows = _fetch_snapshots(client, start, end)
            metrics = _snapshot_metrics(rows)
            news = _fetch_news(client, start, end)
            trade_stats = _weekly_trade_stats(start, end)
            if not rows:
                if client is None:
                    return (
                        "<b>🗓 GOLD WEEKLY RECAP</b>\\n\\n"
                        "ไม่มี snapshot ใน GitHub archive และ Supabase ใช้งานไม่ได้ "
                        "(source unavailable); ไม่สร้างตัวเลขประมาณค่า"
                    )
                return (
                    "<b>🗓 GOLD WEEKLY RECAP</b>\\n\\n"
                    "ยังไม่มีข้อมูลสัปดาห์ที่ปิดล่าสุด จึงไม่สร้างตัวเลขประมาณค่า"
                )
            return _week_recap_text(metrics, news, current, trade_stats)

        if mode == "weekly_plan":
            previous_start, previous_end = _week_bounds(current)
            rows = _fetch_snapshots(client, previous_start, previous_end)
            latest = _fetch_latest_snapshot(client)
            metrics = _snapshot_metrics(rows)
            if latest:
                latest_metrics = _snapshot_metrics([latest])
                for key in (
                    "close", "call_wall", "put_wall", "gamma_flip", "contract",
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
                        "ไม่มี Friday OI/price archive และ Supabase ใช้งานไม่ได้ "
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

def send_weekly_report(mode: str, *, now: datetime | None = None) -> None:
    from src.supabase_client import get_active_chat_ids, get_active_line_user_ids, record_delivery_event
    from src.recipient_memory import clean_chat_ids, load_cached_chat_ids
    from src import telegram, line

    report = build_weekly_report(mode, now=now)

    registry_available = False
    try:
        registry_ids = clean_chat_ids(get_active_chat_ids())
        registry_available = True
    except Exception:
        registry_ids = []
    cached_ids = load_cached_chat_ids()
    configured = clean_chat_ids(
        str(os.environ.get("OI_ACTIVE_TELEGRAM_CHAT_IDS") or "").split(",")
    )
    if registry_available:
        chat_ids = clean_chat_ids(list(registry_ids or []) + list(configured or []))
    else:
        chat_ids = clean_chat_ids(list(cached_ids or []) + list(configured or []))

    if chat_ids:
        # Keep the last known authorized set available for the next degraded run.
        try:
            from src.recipient_memory import save_authorized_chat_ids
            save_authorized_chat_ids(chat_ids)
        except Exception:
            pass
        telegram.send_news(
            report,
            chat_ids=chat_ids,
            audit_callback=lambda status, cid, count, error: record_delivery_event(
                platform="telegram",
                recipient_id=cid,
                ref_id=f"{mode}:{now or datetime.now(UTC):%Y-%m-%d}",
                status=status,
                message_count=count,
                error=error,
                source="weekly_intelligence",
            ),
        )

    # Discord mirrors the weekly report as one digest post, separate from
    # the higher-frequency event feed used during the trading week.
    try:
        from src import discord
        discord.send_weekly_report(mode, report, now=now)
    except Exception as discord_error:
        print(f"🟠 Weekly Discord digest skipped: {type(discord_error).__name__}: {discord_error}", flush=True)

    try:
        line_ids = get_active_line_user_ids()
    except Exception:
        line_ids = []
    if line_ids:
        line.send_news(
            report,
            recipient_ids=line_ids,
            audit_callback=lambda status, cid, count, error: record_delivery_event(
                platform="line",
                recipient_id=cid,
                ref_id=f"{mode}:{now or datetime.now(UTC):%Y-%m-%d}",
                status=status,
                message_count=count,
                error=error,
                source="weekly_intelligence",
            ),
        )



__all__ = ["build_weekly_report", "send_weekly_report"]
