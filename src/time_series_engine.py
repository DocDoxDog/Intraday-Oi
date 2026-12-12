"""Point-in-time time-series engine for GOLD OI BOT.

Design goals:
- event_time is the market observation clock; ingested_at is operational metadata.
- incomplete bars are visible but never treated as final evidence.
- every feature is computed only from observations <= as_of (no look-ahead).
- compare market/OI/news on explicit horizons instead of mixing snapshot ages.
- preserve coverage/gap diagnostics so missing history is not silently treated as flat.

The engine consumes Twelve Data OHLCV already fetched by the runtime and optional
option/news snapshots. It is intentionally deterministic and LLM-free.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone, timedelta
from math import sqrt
from statistics import mean, pstdev
from typing import Any, Iterable

UTC = timezone.utc


@dataclass(frozen=True)
class Observation:
    event_time: datetime
    value: float
    is_final: bool = True
    source: str = "unknown"

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_time": self.event_time.isoformat(),
            "value": self.value,
            "is_final": self.is_final,
            "source": self.source,
        }


def _dt(value: Any) -> datetime | None:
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
    return dt.astimezone(UTC)


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _finite(value: Any) -> bool:
    return _n(value) is not None


def _bar_rows(
    bars: Iterable[dict[str, Any]],
    *,
    as_of: datetime,
    require_final: bool = False,
    expected_minutes: int | None = None,
) -> list[dict[str, Any]]:
    rows = []
    cutoff = as_of.astimezone(UTC)
    for bar in bars or []:
        ts = _dt(bar.get("datetime") or bar.get("bar_time"))
        close = _n(bar.get("close"))
        if ts is None or close is None or ts > cutoff:
            continue
        elapsed_final = (
            expected_minutes is None
            or ts + timedelta(minutes=expected_minutes) <= cutoff
        )
        is_final = bar.get("is_final") is not False and elapsed_final
        if require_final and not is_final:
            continue
        rows.append({
            **bar,
            "event_time": ts,
            "close": close,
            "open": _n(bar.get("open")),
            "high": _n(bar.get("high")),
            "low": _n(bar.get("low")),
            "volume": _n(bar.get("volume")),
            "is_final": is_final,
        })
    rows.sort(key=lambda row: row["event_time"])
    dedup = {}
    for row in rows:
        dedup[row["event_time"]] = row
    return list(dedup.values())


def _returns(rows: list[dict[str, Any]]) -> list[float]:
    out = []
    for previous, current in zip(rows, rows[1:]):
        p, c = previous["close"], current["close"]
        if p not in (None, 0) and c is not None:
            out.append(c / p - 1.0)
    return out


def _rolling_stats(rows: list[dict[str, Any]], lookback: int = 20) -> dict[str, Any]:
    closes = [r["close"] for r in rows if _finite(r.get("close"))]
    if len(closes) < 2:
        return {"status": "INSUFFICIENT"}
    sample = closes[-lookback:]
    rets = _returns(rows[-(lookback + 1):])
    last_return = rets[-1] if rets else None
    vol = pstdev(rets) if len(rets) >= 2 else None
    z = None
    if vol not in (None, 0) and len(rets) >= 3:
        z = (last_return - mean(rets)) / vol
    close_mean = mean(sample)
    close_std = pstdev(sample) if len(sample) >= 2 else 0.0
    return {
        "status": "VALID",
        "lookback_bars": len(sample),
        "return_last": last_return,
        "return_mean": mean(rets) if rets else None,
        "return_volatility": vol,
        "return_z": z,
        "close_mean": close_mean,
        "close_std": close_std,
        "three_sigma_lower": close_mean - 3.0 * close_std,
        "three_sigma_upper": close_mean + 3.0 * close_std,
        "high": max(r["high"] for r in rows[-lookback:] if r.get("high") is not None),
        "low": min(r["low"] for r in rows[-lookback:] if r.get("low") is not None),
    }


def _time_return(rows: list[dict[str, Any]], minutes: int) -> float | None:
    if not rows:
        return None

    def event_time(row: dict[str, Any]) -> datetime | None:
        raw = row.get("event_time")
        if isinstance(raw, datetime):
            return raw
        parsed = _dt(raw)
        if parsed is not None:
            return parsed
        return _dt(row.get("datetime") or row.get("bar_time"))

    latest_time = event_time(rows[-1])
    latest_close = _n(rows[-1].get("close"))
    if latest_time is None or latest_close in (None, 0):
        return None

    target = latest_time - timedelta(minutes=minutes)
    prior = None
    for row in reversed(rows[:-1]):
        row_time = event_time(row)
        if row_time is not None and row_time <= target:
            prior = row
            break

    prior_close = _n(prior.get("close")) if prior else None
    if prior_close in (None, 0):
        return None
    return latest_close / prior_close - 1.0


def _gap_stats(rows: list[dict[str, Any]], expected_minutes: int) -> dict[str, Any]:
    if len(rows) < 2 or expected_minutes <= 0:
        return {"status": "INSUFFICIENT", "gaps": 0}
    gaps = []
    for prev, cur in zip(rows, rows[1:]):
        mins = (cur["event_time"] - prev["event_time"]).total_seconds() / 60.0
        if mins > expected_minutes * 1.75:
            gaps.append(round(mins, 2))
    span = (rows[-1]["event_time"] - rows[0]["event_time"]).total_seconds() / 60.0
    return {
        "status": "VALID",
        "gaps": len(gaps),
        "largest_gap_minutes": max(gaps) if gaps else 0.0,
        "span_minutes": round(span, 2),
    }


def _timeframe_summary(
    bars: list[dict[str, Any]],
    *,
    as_of: datetime,
    expected_minutes: int,
) -> dict[str, Any]:
    rows = _bar_rows(bars, as_of=as_of, require_final=False, expected_minutes=expected_minutes)
    final_rows = [r for r in rows if r["is_final"]]
    if not rows:
        return {"status": "NO_DATA", "bars": 0}

    latest = rows[-1]
    latest_final = final_rows[-1] if final_rows else None
    stats = _rolling_stats(final_rows)
    returns = {
        "5m": _time_return(final_rows, 5),
        "15m": _time_return(final_rows, 15),
        "1h": _time_return(final_rows, 60),
        "4h": _time_return(final_rows, 240),
        "1d": _time_return(final_rows, 1440),
    }
    return {
        "status": "VALID",
        "bars": len(rows),
        "final_bars": len(final_rows),
        "latest_event_time": latest["event_time"].isoformat(),
        "latest_final_time": latest_final["event_time"].isoformat() if latest_final else None,
        "latest_is_final": bool(latest["is_final"]),
        "staleness_seconds": round(max(0.0, (as_of - latest["event_time"]).total_seconds()), 2),
        "returns": returns,
        "rolling": stats,
        "coverage": _gap_stats(final_rows, expected_minutes),
    }


def _session_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"status": "NO_DATA"}
    latest = rows[-1]
    session_day = latest["event_time"].date()
    session = [r for r in rows if r["event_time"].date() == session_day]
    if not session:
        return {"status": "NO_DATA"}
    prices = [r["close"] for r in session]
    high_rows = [r for r in session if r.get("high") is not None]
    low_rows = [r for r in session if r.get("low") is not None]
    volumes = [r["volume"] for r in session if r.get("volume") is not None]
    return {
        "status": "VALID",
        "session_date_utc": session_day.isoformat(),
        "open": session[0]["open"],
        "last": session[-1]["close"],
        "high": max((r["high"] for r in high_rows), default=max(prices)),
        "low": min((r["low"] for r in low_rows), default=min(prices)),
        "volume": sum(volumes) if volumes else None,
        "range": max(prices) - min(prices) if prices else None,
        "location_pct": (
            (session[-1]["close"] - min(prices)) / (max(prices) - min(prices))
            if prices and max(prices) > min(prices)
            else None
        ),
    }


def _latest_at_or_before(rows: list[dict[str, Any]], target: datetime) -> dict[str, Any] | None:
    eligible = [r for r in rows if r["event_time"] <= target]
    return eligible[-1] if eligible else None


def _news_event_windows(
    bars_5m: list[dict[str, Any]],
    news: list[dict[str, Any]],
    *,
    as_of: datetime,
) -> list[dict[str, Any]]:
    """Build a point-in-time event study around each verified news timestamp."""
    final_bars = _bar_rows(bars_5m, as_of=as_of, require_final=True, expected_minutes=5)
    output = []
    for event in news or []:
        event_time = _dt(event.get("event_time") or event.get("published_at"))
        if event_time is None or event_time > as_of:
            continue

        targets = {
            "pre_90m": event_time - timedelta(minutes=90),
            "pre_15m": event_time - timedelta(minutes=15),
            "release": event_time,
            "post_5m": event_time + timedelta(minutes=5),
            "post_15m": event_time + timedelta(minutes=15),
            "post_30m": event_time + timedelta(minutes=30),
            "post_60m": event_time + timedelta(minutes=60),
            "post_4h": event_time + timedelta(hours=4),
            "next_day": event_time + timedelta(days=1),
        }

        def latest_closed_at_or_before(target: datetime) -> dict[str, Any] | None:
            # Provider OHLC timestamps label the bar open. Its close is not
            # observable until open_time + 5m; selecting by open_time alone
            # leaks up to five minutes of post-event price into the event study.
            eligible = [
                row for row in final_bars
                if row["event_time"] + timedelta(minutes=5) <= target
            ]
            return eligible[-1] if eligible else None

        points = {
            name: (
                latest_closed_at_or_before(target)
                if as_of >= target
                else None
            )
            for name, target in targets.items()
        }

        def ret(a: dict[str, Any] | None, b: dict[str, Any] | None) -> float | None:
            if not a or not b or a["close"] in (None, 0):
                return None
            return b["close"] / a["close"] - 1.0

        release_bar = points["release"]
        base = release_bar
        output.append({
            "external_id": event.get("external_id") or event.get("news_id"),
            "headline": event.get("headline"),
            "event_time": event_time.isoformat(),
            "measurement_resolution_minutes": 5,
            "measurement_method": "M5 close-to-close; only bars completed by each event-window cutoff are eligible.",
            "impact_tier": event.get("impact_tier"),
            "phase": event.get("event_phase"),
            "pre_90m_return": ret(points["pre_90m"], release_bar),
            "pre_15m_return": ret(points["pre_15m"], release_bar),
            "post_5m_return": ret(base, points["post_5m"]),
            "post_15m_return": ret(base, points["post_15m"]),
            "post_30m_return": ret(base, points["post_30m"]),
            "post_60m_return": ret(base, points["post_60m"]),
            "post_4h_return": ret(base, points["post_4h"]),
            "next_day_return": ret(base, points["next_day"]),
            "release_price": release_bar.get("close") if release_bar else None,
            "baseline_bar_time": release_bar["event_time"].isoformat() if release_bar else None,
            "post_5m_bar_time": points["post_5m"]["event_time"].isoformat() if points["post_5m"] else None,
            "post_30m_bar_time": points["post_30m"]["event_time"].isoformat() if points["post_30m"] else None,
            "post_5m_price": points["post_5m"].get("close") if points["post_5m"] else None,
            "post_15m_price": points["post_15m"].get("close") if points["post_15m"] else None,
            "post_30m_price": points["post_30m"].get("close") if points["post_30m"] else None,
            "post_60m_price": points["post_60m"].get("close") if points["post_60m"] else None,
            "post_4h_price": points["post_4h"].get("close") if points["post_4h"] else None,
            "next_day_price": points["next_day"].get("close") if points["next_day"] else None,
            "response_ready": bool(base and points["post_5m"]),
            "long_horizon_ready": bool(base and (points["post_4h"] or points["next_day"])),
        })
    return output
def _oi_series_summary(points: list[dict[str, Any]]) -> dict[str, Any]:
    if len(points) < 2:
        return {"status": "INSUFFICIENT", "points": len(points)}
    previous = points[-2]
    latest = points[-1]
    t0 = _dt(previous.get("event_time"))
    t1 = _dt(latest.get("event_time"))
    elapsed_h = (
        (t1 - t0).total_seconds() / 3600.0
        if t0 is not None and t1 is not None and t1 > t0
        else None
    )

    def delta(field: str) -> float | None:
        a = _n(latest.get(field))
        b = _n(previous.get(field))
        return a - b if a is not None and b is not None else None

    oi_delta = delta("oi_total")
    gex_delta = delta("net_gex")
    return {
        "status": "VALID",
        "latest_time": latest.get("event_time"),
        "previous_time": previous.get("event_time"),
        "elapsed_hours": elapsed_h,
        "oi_total": latest.get("oi_total"),
        "oi_delta": oi_delta,
        "oi_velocity_per_hour": oi_delta / elapsed_h if oi_delta is not None and elapsed_h else None,
        "net_gex": latest.get("net_gex"),
        "gex_delta": gex_delta,
        "gex_velocity_per_hour": gex_delta / elapsed_h if gex_delta is not None and elapsed_h else None,
    }


def _cross_timeframe_alignment(summaries: dict[str, dict[str, Any]]) -> dict[str, Any]:
    directions = {}
    for tf, payload in summaries.items():
        ret = ((payload.get("returns") or {}).get("15m"))
        if ret is None:
            continue
        directions[tf] = "UP" if ret > 0 else "DOWN" if ret < 0 else "FLAT"
    up = sum(1 for x in directions.values() if x == "UP")
    down = sum(1 for x in directions.values() if x == "DOWN")
    if not directions:
        state = "UNKNOWN"
    elif up and down:
        state = "MIXED"
    elif up:
        state = "ALIGNED_UP"
    elif down:
        state = "ALIGNED_DOWN"
    else:
        state = "FLAT"
    return {
        "state": state,
        "directions": directions,
        "up_count": up,
        "down_count": down,
    }


def build_time_series_context(
    technical_context: dict[str, Any] | None,
    *,
    as_of: datetime | None = None,
    news_items: list[dict[str, Any]] | None = None,
    option_snapshots: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build point-in-time multi-resolution context without look-ahead."""
    now = (as_of or datetime.now(UTC)).astimezone(UTC)
    technical_context = technical_context or {}
    ohlcv = technical_context.get("ohlcv") or {}
    expected = {
        "m1": 1, "m5": 5, "m15": 15, "m30": 30,
        "h1": 60, "h4": 240, "d1": 1440,
    }

    summaries = {
        tf: _timeframe_summary(ohlcv.get(tf) or [], as_of=now, expected_minutes=expected[tf])
        for tf in expected
    }
    usable = {
        tf: _bar_rows(ohlcv.get(tf) or [], as_of=now, require_final=True, expected_minutes=expected[tf])
        for tf in expected
    }

    # Snapshot time series is kept separate from price bars because OI is not
    # assumed to be intraday-final unless the source proves it.
    oi_points = []
    for row in option_snapshots or []:
        ts = _dt(row.get("captured_at") or row.get("event_time"))
        if ts is None or ts > now:
            continue
        totals = row.get("totals") or row.get("raw_series", {}).get("totals") or {}
        oi = _n(totals.get("open_interest_view_total") or totals.get("open_interest_total"))
        gex = _n(row.get("net_gex"))
        if gex is None:
            gex = _n((row.get("gex") or row.get("raw_series", {}).get("gex") or {}).get("net_gex"))
        if oi is None and gex is None:
            continue
        oi_points.append({
            "event_time": ts.isoformat(),
            "oi_total": oi,
            "net_gex": gex,
        })
    oi_points.sort(key=lambda x: x["event_time"])

    return {
        "version": "time-series-v1",
        "as_of": now.isoformat(),
        "clock": {
            "event_time_policy": "POINT_IN_TIME",
            "lookahead_protected": True,
            "timezone": "UTC",
        },
        "timeframes": summaries,
        "alignment": _cross_timeframe_alignment(summaries),
        "session": _session_stats(usable.get("m5") or []),
        "news_event_windows": _news_event_windows(
            ohlcv.get("m5") or [],
            news_items or [],
            as_of=now,
        ),
        "oi_series": {
            "status": "AVAILABLE" if oi_points else "NO_DATA",
            "points": oi_points[-288:],
            "summary": _oi_series_summary(oi_points[-288:]),
            "note": "OI is a snapshot dimension; velocity describes observation change, not buy/sell intent.",
        },
        "quality": {
            "timeframes_available": [tf for tf, row in summaries.items() if row.get("status") == "VALID"],
            "missing_timeframes": [tf for tf, row in summaries.items() if row.get("status") != "VALID"],
            "latest_staleness_seconds": {
                tf: row.get("staleness_seconds")
                for tf, row in summaries.items()
                if row.get("staleness_seconds") is not None
            },
        },
    }


__all__ = ["build_time_series_context", "Observation"]
