"""Writes forecast scores, news revisions and news price reactions.

Observation only: nothing here changes a plan or a delivery decision.
Every public function takes a Supabase client; callers isolate failures.
"""
from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

from .performance_metrics import brier_score

BASE_RATE_MODEL = "base-rate-v1"
HORIZONS_MINUTES = (5, 15, 60)
_VALUE_FIELDS = ("actual", "forecast", "previous", "revised_previous")


def _time(value: Any) -> datetime | None:
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else None


def _number(value: Any) -> float | None:
    """Parse calendar values such as '4.2%', '-12K' or '1,250'."""
    text = str(value if value is not None else "").strip().upper().replace(",", "").rstrip("%")
    scale = {"K": 1e3, "M": 1e6, "B": 1e9}.get(text[-1:], 1.0)
    if scale != 1.0:
        text = text[:-1]
    try:
        number = float(text) * scale
    except ValueError:
        return None
    return number if abs(number) < float("inf") else None


# ---------------------------------------------------------------- forecasts
def base_rate(history: list[dict[str, Any]], route: str) -> float:
    """Laplace-smoothed TP1-before-stop rate of past filled plans on this route."""
    outcomes = [
        1 if row.get("tp1_hit_at") else 0
        for row in history
        if row.get("route") == route and row.get("entry_hit_at") and (row.get("tp1_hit_at") or row.get("sl_hit_at"))
    ]
    return (sum(outcomes) + 1) / (len(outcomes) + 2)


def record_forecasts(client: Any, signals: list[dict[str, Any]]) -> int:
    """Store one point-in-time probability per new signal."""
    if not signals:
        return 0
    history = (
        client.table("trade_plan_paper_execution_runs")
        .select("route,entry_hit_at,tp1_hit_at,sl_hit_at")
        .order("evaluated_at", desc=True)
        .limit(1000)
        .execute()
        .data
        or []
    )
    rows = [
        {
            "plan_id": signal["signal_id"],
            "model_version": BASE_RATE_MODEL,
            "probability": round(base_rate(history, signal.get("route")), 4),
        }
        for signal in signals
    ]
    client.table("quant_forecast_scores").upsert(
        rows, on_conflict="plan_id,model_version", ignore_duplicates=True
    ).execute()
    return len(rows)


def resolve_forecast(client: Any, signal_id: str, result: dict[str, Any], now: datetime) -> None:
    if not result.get("entry_hit_at") or not (result.get("tp1_hit_at") or result.get("sl_hit_at")):
        return
    (
        client.table("quant_forecast_scores")
        .update({"outcome": 1 if result.get("tp1_hit_at") else 0, "resolved_at": now.isoformat()})
        .eq("plan_id", signal_id)
        .is_("outcome", "null")
        .execute()
    )


def calibration_report(client: Any) -> dict[str, Any]:
    rows = (
        client.table("quant_forecast_scores")
        .select("probability,outcome")
        .eq("model_version", BASE_RATE_MODEL)
        .not_.is_("outcome", "null")
        .order("resolved_at", desc=True)
        .limit(1000)
        .execute()
        .data
        or []
    )
    if not rows:
        return {"n": 0, "brier": None}
    brier = brier_score([float(r["probability"]) for r in rows], [int(r["outcome"]) for r in rows])
    return {"n": len(rows), "brier": round(brier, 4)}


# --------------------------------------------------------------------- news
def _event_key(item: dict[str, Any], when: datetime) -> str:
    text = "|".join([str(item.get("source") or ""), str(item.get("headline") or "").strip().lower(), when.isoformat()])
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def record_news_revisions(client: Any, items: list[dict[str, Any]]) -> int:
    """Append a row only when a scheduled event's numbers change."""
    current: dict[str, dict[str, Any]] = {}
    for item in items:
        when = _time(item.get("event_time")) if isinstance(item, dict) else None
        if when is None:
            continue
        values = {name: _number(item.get(name)) for name in _VALUE_FIELDS}
        if all(v is None for v in values.values()):
            continue
        key = _event_key(item, when)
        current[key] = {
            "event_key": key,
            "event_time": when.isoformat(),
            "source": str(item.get("source") or "UNKNOWN")[:120],
            "unit": str(item.get("unit") or "")[:24] or None,
            **values,
        }
    if not current:
        return 0
    stored = (
        client.table("market_news_revisions")
        .select("event_key," + ",".join(_VALUE_FIELDS))
        .in_("event_key", list(current))
        .order("recorded_at", desc=True)
        .limit(1000)
        .execute()
        .data
        or []
    )
    latest: dict[str, tuple] = {}
    for row in stored:
        latest.setdefault(row["event_key"], tuple(_number(row.get(n)) for n in _VALUE_FIELDS))
    changed = [r for k, r in current.items() if latest.get(k) != tuple(r[n] for n in _VALUE_FIELDS)]
    if changed:
        client.table("market_news_revisions").insert(changed).execute()
    return len(changed)


def price_change(bars: list[dict[str, Any]], event: datetime, minutes: int) -> float | None:
    """Close-to-close move on M5 bars (timestamps are bar opens). None across gaps."""
    step = timedelta(minutes=5)
    closes = {t: float(b["close"]) for b in bars if (t := _time(b.get("bar_time") or b.get("ts_utc"))) and b.get("close") is not None}

    def close_at(moment: datetime) -> float | None:
        found = [t for t in closes if moment - step * 2 < t <= moment - step]
        return closes[max(found)] if found else None

    before, after = close_at(event), close_at(event + timedelta(minutes=minutes))
    return None if before is None or after is None else round(after - before, 4)


def record_news_reactions(client: Any, *, now: datetime | None = None, symbol: str = "XAUUSD") -> int:
    """Measure gold's move after each released event of the last 24 hours."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    events = (
        client.table("market_news_revisions")
        .select("event_key,event_time")
        .gte("event_time", (now - timedelta(hours=24)).isoformat())
        .lte("event_time", (now - timedelta(minutes=min(HORIZONS_MINUTES))).isoformat())
        .not_.is_("actual", "null")
        .limit(500)
        .execute()
        .data
        or []
    )
    times = {row["event_key"]: _time(row.get("event_time")) for row in events}
    rows: list[dict[str, Any]] = []
    cache: dict[datetime, list[dict[str, Any]]] = {}
    for key, event in times.items():
        if event is None:
            continue
        if event not in cache:
            # Market reactions use the same canonical Twelve Data spot bars
            # persisted by the live pipeline. No legacy market_ohlcv mirror.
            instruments = list(dict.fromkeys([symbol, "XAU/USD", "XAUUSD"]))
            bars: list[dict[str, Any]] = []
            for instrument in instruments:
                bars = (
                    client.table("market_bars")
                    .select("bar_time,close")
                    .eq("source", "twelve_data")
                    .eq("instrument", instrument)
                    .eq("timeframe", "m5")
                    .eq("is_final", True)
                    .gte("bar_time", (event - timedelta(minutes=15)).isoformat())
                    .lte("bar_time", (event + timedelta(minutes=max(HORIZONS_MINUTES))).isoformat())
                    .order("bar_time")
                    .execute()
                    .data
                    or []
                )
                if bars:
                    break
            cache[event] = bars
        for minutes in HORIZONS_MINUTES:
            if event + timedelta(minutes=minutes) > now:
                continue
            change = price_change(cache[event], event, minutes)
            if change is not None:
                rows.append({"event_key": key, "horizon_minutes": minutes, "xau_change": change})
    if rows:
        client.table("market_news_reactions").upsert(rows, on_conflict="event_key,horizon_minutes").execute()
    return len(rows)
