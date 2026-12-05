"""Export the news -> market reaction research set without writing to production tables."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from supabase import create_client

from src.news_reaction import build_news_reaction_research

UTC = timezone.utc
OUTPUT = Path("artifacts/news-reaction-research.json")


def _as_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat()


def _client():
    url = os.environ.get("SUPABASE_URL", "").strip()
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not url or not key:
        raise RuntimeError("SUPABASE_CREDENTIALS_MISSING")
    return create_client(url, key)


def _rows(client: Any, instrument: str, since: datetime) -> tuple[list[dict], list[dict]]:
    news = (
        client.table("news_announcements")
        .select(
            "source,external_id,headline,summary,url,published_at,detected_at,event_time,"
            "actual,forecast,previous,event_status,category,relevance"
        )
        .order("event_time", desc=True)
        .limit(1000)
        .execute()
        .data
        or []
    )

    bars = (
        client.table("market_bars")
        .select("bar_time,open,high,low,close,volume,is_final")
        .eq("source", "twelve_data")
        .eq("instrument", instrument)
        .eq("timeframe", "m5")
        .gte("bar_time", _as_iso(since))
        .order("bar_time", desc=False)
        .limit(6000)
        .execute()
        .data
        or []
    )
    return news, bars


def main() -> int:
    now = datetime.now(UTC)
    lookback_days = max(1, int(os.environ.get("NEWS_REACTION_LOOKBACK_DAYS", "14")))
    instrument = os.environ.get("OI_INSTRUMENT", "XAU/USD")
    since = now - timedelta(days=lookback_days)

    client = _client()
    news, bars = _rows(client, instrument, since)
    result = build_news_reaction_research(
        news,
        technical_context={"ohlcv": {"m5": bars}},
        as_of=now,
        limit=200,
    )
    result["export"] = {
        "instrument": instrument,
        "lookback_days": lookback_days,
        "news_rows": len(news),
        "bar_rows": len(bars),
        "generated_at": _as_iso(now),
        "write_mode": "ARTIFACT_ONLY",
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    stats = result.get("stats") or {}
    print(
        "news-reaction export: events={} ready={} T+5={} T+30={} T+4h={}".format(
            stats.get("events", 0),
            stats.get("ready", 0),
            stats.get("ready_5m", 0),
            stats.get("ready_30m", 0),
            stats.get("ready_4h", 0),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
