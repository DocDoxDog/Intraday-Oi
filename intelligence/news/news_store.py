"""Persistent market-news warehouse and cross-run alert idempotency.

The live bot uses GitHub Actions runners that may be ephemeral. This module
keeps the existing news pipeline intact while making four customer-alert stages
durable in Supabase: NEW, PRE_30M, ACTUAL_RELEASED, BREAKING_SENT.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Any, Iterable

from src.supabase_client import get_client
from intelligence.news.normalization import validate_surprise

_STAGE_ORDER = {
    None: 0,
    "NEW": 1,
    "PRE_30M": 2,
    "ACTUAL_RELEASED": 3,
    "BREAKING_SENT": 4,
}


def _utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif value:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    else:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _text(value: Any) -> str | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    return text or None


def _canonical_source(item: dict[str, Any]) -> str:
    raw = str(item.get("source") or "").strip().casefold()
    category = str(item.get("category") or "").strip().upper()
    if category == "BREAKING" or "breaking" in raw:
        return "ff_breaking"
    if "forex factory" in raw or "ff_calendar" in raw or category == "MACRO":
        return "ff_calendar"
    return raw or "unknown"


def _currency(item: dict[str, Any], source: str) -> str | None:
    calendar = item.get("calendar") if isinstance(item.get("calendar"), dict) else {}
    value = _text(
        item.get("currency")
        or calendar.get("country")
        or (item.get("entities") or [None])[0]
    )
    if value:
        return value.upper()
    if source == "ff_breaking":
        return "USD"
    return None


def _impact(item: dict[str, Any], source: str) -> str | None:
    calendar = item.get("calendar") if isinstance(item.get("calendar"), dict) else {}
    raw = _text(
        item.get("impact")
        or calendar.get("impact")
        or item.get("impact_tier")
        or item.get("severity")
    )
    if source == "ff_breaking":
        return "BREAKING"
    return raw.upper() if raw else None


def build_market_news_row(
    item: dict[str, Any],
    *,
    detected_at: datetime | None = None,
) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None

    source = _canonical_source(item)
    title = _text(item.get("title") or item.get("headline"))
    if not title:
        return None

    scheduled = _utc(item.get("scheduled_at_utc") or item.get("event_time"))
    published = _utc(item.get("published_at_utc") or item.get("published_at"))

    # Calendar rows are scheduled at the release time. Only treat that
    # timestamp as a published/released timestamp once Actual exists; this
    # prevents m15 impact calculations from starting before release.
    actual = _text(item.get("actual") or (item.get("calendar") or {}).get("actual"))
    if source == "ff_calendar":
        if actual and published is None:
            published = scheduled
        if not actual:
            published = None

    if source == "ff_breaking" and published is None:
        published = _utc(item.get("detected_at_utc")) or _utc(detected_at)

    external_id = _text(
        item.get("external_id")
        or item.get("news_id")
        or (item.get("calendar") or {}).get("event_id")
    )
    seed_time = scheduled or published or _utc(detected_at)
    seed = "|".join(
        (
            source,
            title.casefold(),
            seed_time.isoformat() if seed_time else "",
            external_id or "",
        )
    )
    news_uid = sha256(seed.encode("utf-8")).hexdigest()

    summary = _text(item.get("summary") or item.get("summary_snippet"))
    calendar = item.get("calendar") if isinstance(item.get("calendar"), dict) else {}
    forecast = _text(item.get("forecast") or calendar.get("forecast"))
    actual_source = _text(item.get("actual_source") or calendar.get("actual_source"))
    forecast_source = _text(item.get("forecast_source") or calendar.get("forecast_source"))
    surprise = validate_surprise(
        actual,
        forecast,
        actual_source=actual_source,
        forecast_source=forecast_source,
    )
    return {
        "news_uid": news_uid,
        "source": source,
        "currency": _currency(item, source),
        "impact": _impact(item, source),
        "title": title,
        "summary": summary,
        "scheduled_at_utc": scheduled.isoformat() if scheduled else None,
        "published_at_utc": published.isoformat() if published else None,
        "forecast": forecast,
        "previous": _text(item.get("previous") or calendar.get("previous")),
        "actual": actual,
        "actual_source": actual_source,
        "forecast_source": forecast_source,
        "surprise_status": str(item.get("surprise_status") or surprise["status"]),
        "surprise_value": item.get("surprise_value") or surprise["value"],
        "surprise_unit": item.get("surprise_unit") or surprise["unit"],
        "surprise_direction": item.get("surprise_direction") or surprise["direction"],
    }


def build_market_news_rows(
    items: Iterable[dict[str, Any]],
    *,
    detected_at: datetime | None = None,
) -> list[dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for item in items:
        row = build_market_news_row(item, detected_at=detected_at)
        if row:
            rows[row["news_uid"]] = row
    return list(rows.values())


def upsert_market_news(
    items: Iterable[dict[str, Any]],
    *,
    client: Any | None = None,
    detected_at: datetime | None = None,
) -> int:
    rows = build_market_news_rows(items, detected_at=detected_at)
    if not rows:
        return 0

    db = client or get_client()
    uids = [row["news_uid"] for row in rows]
    existing: dict[str, dict[str, Any]] = {}
    try:
        response = (
            db.table("market_news")
            .select("news_uid,forecast,previous,actual,published_at_utc,alert_stage,surprise_status,surprise_value,surprise_unit,surprise_direction")
            .in_("news_uid", uids)
            .execute()
        )
        existing = {
            str(item.get("news_uid")): dict(item)
            for item in (response.data or [])
            if isinstance(item, dict)
        }
    except Exception:
        # An initial table rollout may briefly precede schema cache refresh.
        # Let the write below surface the actual database error.
        existing = {}

    payload: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc).isoformat()
    for row in rows:
        old = existing.get(row["news_uid"]) or {}
        merged = dict(row)
        for field in (
            "forecast", "previous", "actual", "published_at_utc",
            "surprise_status", "surprise_value", "surprise_unit", "surprise_direction",
        ):
            if not merged.get(field) and old.get(field):
                merged[field] = old[field]
        merged["updated_at"] = now
        payload.append(merged)

    db.table("market_news").upsert(payload, on_conflict="news_uid").execute()
    return len(payload)


def load_market_news_stages(
    news_uids: Iterable[str],
    *,
    client: Any | None = None,
) -> dict[str, str | None]:
    uids = [str(uid).strip() for uid in news_uids if str(uid).strip()]
    if not uids:
        return {}

    db = client or get_client()
    response = (
        db.table("market_news")
        .select("news_uid,alert_stage")
        .in_("news_uid", sorted(set(uids)))
        .execute()
    )
    return {
        str(row.get("news_uid")): row.get("alert_stage")
        for row in (response.data or [])
        if isinstance(row, dict)
    }


def _desired_stage(action: dict[str, Any]) -> str | None:
    phase = str(action.get("event_phase") or "").upper()
    if phase == "BREAKING":
        return "BREAKING_SENT"
    if phase in {"NEW"}:
        return "NEW"
    if phase in {"PRE_EVENT", "PRE_T15", "LOCK"}:
        return "PRE_30M"
    if phase == "PRE_T90":
        return "NEW"
    if phase in {"RELEASED", "RELEASE"}:
        return "ACTUAL_RELEASED"
    return None


def filter_market_news_actions(
    actions: Iterable[dict[str, Any]],
    *,
    stages: dict[str, str | None],
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for action in actions:
        if not isinstance(action, dict):
            continue
        persisted = build_market_news_row(action)
        uid = persisted.get("news_uid") if persisted else None
        desired = _desired_stage(action)
        if not desired:
            output.append(action)
            continue
        current = stages.get(uid)
        allowed = (
            (desired == "NEW" and current is None)
            or (desired == "PRE_30M" and _STAGE_ORDER.get(current, 0) < _STAGE_ORDER["PRE_30M"])
            or (desired == "ACTUAL_RELEASED" and _STAGE_ORDER.get(current, 0) < _STAGE_ORDER["ACTUAL_RELEASED"])
            or (desired == "BREAKING_SENT" and current != "BREAKING_SENT")
        )
        if allowed:
            copied = dict(action)
            copied["_market_news_uid"] = uid
            copied["_market_news_stage"] = desired
            output.append(copied)
    return output


def mark_market_news_stage(
    action: dict[str, Any],
    *,
    client: Any | None = None,
) -> bool:
    uid = str(action.get("_market_news_uid") or "").strip()
    stage = str(action.get("_market_news_stage") or "").strip().upper()
    if not uid or stage not in _STAGE_ORDER or stage is None:
        return False

    db = client or get_client()
    response = db.rpc(
        "claim_market_news_stage",
        {"p_news_uid": uid, "p_stage": stage},
    ).execute()
    data = response.data
    if isinstance(data, bool):
        return data
    if isinstance(data, list) and data:
        return bool(data[0])
    return bool(data)


def backfill_market_news_m15_ranges(
    *,
    client: Any | None = None,
    now: datetime | None = None,
    max_rows: int = 100,
) -> int:
    db = client or get_client()
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    response = (
        db.table("market_news")
        .select("news_uid,published_at_utc,m15_range_pts")
        .not_.is_("published_at_utc", "null")
        .is_("m15_range_pts", "null")
        .order("published_at_utc")
        .limit(max(1, int(max_rows)))
        .execute()
    )
    changed = 0
    for item in response.data or []:
        published = _utc(item.get("published_at_utc"))
        if published is None or current < published + timedelta(minutes=15):
            continue

        highs: list[float] = []
        lows: list[float] = []
        for instrument in ("XAU/USD", "XAUUSD"):
            bars = (
                db.table("market_bars")
                .select("bar_time,high,low")
                .eq("source", "twelve_data")
                .eq("instrument", instrument)
                .eq("timeframe", "m5")
                .eq("is_final", True)
                .gte("bar_time", published.isoformat())
                .lt("bar_time", (published + timedelta(minutes=15)).isoformat())
                .order("bar_time")
                .execute()
            ).data or []
            for bar in bars:
                try:
                    highs.append(float(bar["high"]))
                    lows.append(float(bar["low"]))
                except (KeyError, TypeError, ValueError):
                    continue
            if highs:
                break

        if not highs or not lows:
            continue

        range_pts = max(highs) - min(lows)
        db.table("market_news").update(
            {
                "m15_range_pts": range_pts,
                "updated_at": current.isoformat(),
            }
        ).eq("news_uid", item["news_uid"]).execute()
        changed += 1
    return changed
