from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from difflib import SequenceMatcher
import re
import hashlib
from typing import Any

from intelligence.news.dedupe import cluster_news
from intelligence.news.normalization import normalize_news
from intelligence.news.usd_filter import gold_relevance


_SOURCE_SCORE = {
    "FED_MONETARY": 24,
    "BLS_EMPLOYMENT": 24,
    "BLS_CPI": 24,
    "BLS_PPI": 24,
    "BLS_JOLTS": 24,
    "BEA_RELEASES": 24,
    "ECB": 24,
    "CME": 24,
    "Forex Factory": 18,
    "GDELT": 12,
}

_OFFICIAL_SOURCES = {
    "FED_MONETARY",
    "BLS_EMPLOYMENT",
    "BLS_CPI",
    "BLS_PPI",
    "BLS_JOLTS",
    "BEA_RELEASES",
    "ECB",
    "CME",
}

_EVENT_WORDS = {
    "MONETARY_POLICY": ("fomc", "fed", "interest rate", "rate decision", "rate cut", "rate hike", "monetary"),
    "INFLATION": ("cpi", "ppi", "pce", "inflation", "consumer price", "producer price"),
    "LABOR": ("payroll", "employment", "unemployment", "jobless", "jobs report", "jolts", "wages"),
    "GROWTH": ("gdp", "growth", "consumer spending", "retail sales", "personal income"),
    "RATES_LIQUIDITY": ("treasury", "yield", "real yield", "liquidity", "balance sheet", "yield curve"),
    "FISCAL_POLICY": ("fiscal", "budget", "deficit", "debt ceiling", "government shutdown", "tax"),
    "TRADE_POLICY": ("tariff", "tariffs", "trade restriction", "export control", "import duty", "trade war"),
    "FINANCIAL_STRESS": ("bank failure", "banking stress", "credit stress", "credit spread", "liquidity crisis", "funding stress"),
    "ENERGY_SUPPLY": ("oil supply", "energy supply", "shipping disruption", "strait", "blockade", "pipeline"),
    "WORLD_RISK": ("geopolitical", "war", "conflict", "missile", "airstrike", "invasion", "sanctions", "ceasefire", "military", "attack"),
    "GOLD_DEMAND": ("gold", "central bank", "gold etf", "reserve", "bullion"),
}

_GEO_SUPPORTIVE = ("war", "conflict", "missile", "airstrike", "invasion", "sanctions", "military", "attack", "escalation")
_GEO_RELIEF = ("ceasefire", "truce", "de-escalation", "peace deal", "peace talks")
_UNEMPLOYMENT_WORDS = ("unemployment", "jobless")
_SURPRISE_RE = re.compile(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?\s*(?:%|[KMB])?", re.IGNORECASE)


def _num(value: object) -> float | None:
    if value in (None, ""):
        return None
    text = str(value).strip().replace(",", "")
    match = _SURPRISE_RE.search(text)
    if not match:
        return None
    token = match.group(0).replace("%", "").strip()
    multiplier = 1.0
    if token.upper().endswith("K"):
        multiplier = 1_000.0
        token = token[:-1]
    elif token.upper().endswith("M"):
        multiplier = 1_000_000.0
        token = token[:-1]
    elif token.upper().endswith("B"):
        multiplier = 1_000_000_000.0
        token = token[:-1]
    try:
        return float(token) * multiplier
    except ValueError:
        return None


def _age_hours(published_at: object, detected_at: datetime) -> float | None:
    if not published_at:
        return None
    try:
        value = published_at if isinstance(published_at, datetime) else datetime.fromisoformat(str(published_at).replace("Z", "+00:00"))
        if value.tzinfo is None:
            return None
        return max(0.0, (detected_at.astimezone(timezone.utc) - value.astimezone(timezone.utc)).total_seconds() / 3600.0)
    except (TypeError, ValueError):
        return None


def _source_score(source: str) -> int:
    if source in _SOURCE_SCORE:
        return _SOURCE_SCORE[source]
    lowered = source.lower()
    if "reuters" in lowered or "bloomberg" in lowered or "cme" in lowered:
        return 22
    if "government" in lowered or ".gov" in lowered:
        return 22
    if "forex factory" in lowered:
        return 18
    if "gdelt" in lowered:
        return 12
    return 8


def _source_tier(source: str) -> str:
    if source in _OFFICIAL_SOURCES or source.upper().endswith("_RELEASES") or source.upper().startswith("BLS_") or source == "ECB":
        return "OFFICIAL"
    if "forex factory" in source.lower():
        return "CALENDAR"
    if "gdelt" in source.lower():
        return "DISCOVERY"
    return "MARKET_SOURCE"


def _market_relevance(item: dict[str, Any]) -> tuple[int, list[str]]:
    text = f"{item.get('headline') or ''} {item.get('summary') or ''}".lower()
    channels = [str(x).upper() for x in (item.get("market_channels") or [])]
    hits: list[str] = []
    for category, keywords in _EVENT_WORDS.items():
        if any(keyword in text for keyword in keywords):
            hits.append(category)

    score = 4
    if "GOLD" in channels or "GOLD_DEMAND" in hits:
        score = max(score, 15)
    if any(x in channels for x in ("RATES", "REAL_YIELD", "USD", "LIQUIDITY")) or any(x in hits for x in ("MONETARY_POLICY", "RATES_LIQUIDITY")):
        score = max(score, 14)
    if any(x in channels for x in ("INFLATION", "LABOR", "GROWTH")) or any(x in hits for x in ("INFLATION", "LABOR", "GROWTH")):
        score = max(score, 12)
    if "RISK_SENTIMENT" in channels or any(x in hits for x in ("WORLD_RISK", "FINANCIAL_STRESS", "ENERGY_SUPPLY")):
        score = max(score, 14)
    if any(x in hits for x in ("FISCAL_POLICY", "TRADE_POLICY")):
        score = max(score, 10)
    return score, hits


def _surprise_info(item: dict[str, Any]) -> dict[str, Any]:
    actual = _num(item.get("actual"))
    forecast = _num(item.get("forecast"))
    previous = _num(item.get("previous"))
    if actual is None or forecast is None:
        return {
            "status": "UNAVAILABLE",
            "actual": actual,
            "forecast": forecast,
            "previous": previous,
            "delta": None,
            "direction": "UNKNOWN",
        }
    delta = actual - forecast
    return {
        "status": "AVAILABLE",
        "actual": actual,
        "forecast": forecast,
        "previous": previous,
        "delta": round(delta, 8),
        "direction": "ABOVE_FORECAST" if delta > 0 else "BELOW_FORECAST" if delta < 0 else "AT_FORECAST",
    }


def _gold_bias(item: dict[str, Any], surprise: dict[str, Any], categories: list[str]) -> tuple[str, str, list[str]]:
    text = f"{item.get('headline') or ''} {item.get('summary') or ''}".lower()
    direction = surprise.get("direction")
    if any(x in categories for x in ("GEOPOLITICAL", "WORLD_RISK", "FINANCIAL_STRESS")):
        if any(word in text for word in _GEO_SUPPORTIVE):
            return "POTENTIALLY_SUPPORTIVE", "risk-off / safe-haven channel", ["geopolitical risk headline", "observe Gold price response"]
        if any(word in text for word in _GEO_RELIEF):
            return "POTENTIALLY_NEGATIVE", "risk-relief channel", ["de-escalation headline", "observe Gold price response"]
        return "UNKNOWN", "headline alone is not enough", ["wait for price / volatility response"]

    if "TRADE_POLICY" in categories or "FISCAL_POLICY" in categories or "ENERGY_SUPPLY" in categories:
        return "MIXED", "policy/supply shock can push both yields and risk demand; market confirmation is required", [
            "policy or supply headline",
            "watch yields / USD / risk assets",
            "watch Gold response",
        ]

    if not direction:
        if "GOLD_DEMAND" in categories:
            return "POTENTIALLY_SUPPORTIVE", "gold-demand channel", ["gold demand / reserve theme", "observe confirmation in price and flow"]
        return "UNKNOWN", "no validated surprise value", ["headline is context, not a trade trigger"]

    if any(cat in categories for cat in ("MONETARY_POLICY", "INFLATION", "RATES_LIQUIDITY", "GROWTH")):
        if direction == "ABOVE_FORECAST":
            return "POTENTIALLY_NEGATIVE", "higher macro pressure can support yields / USD", ["actual above forecast", "watch US yields / USD", "watch Gold response"]
        if direction == "BELOW_FORECAST":
            return "POTENTIALLY_SUPPORTIVE", "softer macro pressure can reduce yields / USD support", ["actual below forecast", "watch US yields / USD", "watch Gold response"]
        return "MIXED", "release was near forecast", ["watch the post-release market response"]

    if "LABOR" in categories:
        weaker_is_supportive = any(word in text for word in _UNEMPLOYMENT_WORDS)
        if weaker_is_supportive:
            if direction == "ABOVE_FORECAST":
                return "POTENTIALLY_SUPPORTIVE", "higher unemployment can reduce rate pressure", ["actual above forecast", "watch yields / USD"]
            if direction == "BELOW_FORECAST":
                return "POTENTIALLY_NEGATIVE", "lower unemployment can reinforce rate pressure", ["actual below forecast", "watch yields / USD"]
        else:
            if direction == "ABOVE_FORECAST":
                return "POTENTIALLY_NEGATIVE", "stronger labor data can reinforce rate pressure", ["actual above forecast", "watch yields / USD"]
            if direction == "BELOW_FORECAST":
                return "POTENTIALLY_SUPPORTIVE", "softer labor data can reduce rate pressure", ["actual below forecast", "watch yields / USD"]

    return "UNKNOWN", "not enough validated context", ["do not convert headline into a trade signal"]


def _why_it_matters(item: dict[str, Any], bias: str, surprise: dict[str, Any], categories: list[str]) -> str:
    if surprise["status"] == "AVAILABLE":
        a = item.get("actual")
        f = item.get("forecast")
        return f"Actual {a} vs Forecast {f} → {bias.replace('_', ' ').lower()}; confirm with yields, USD and Gold price response."
    if "GEOPOLITICAL" in categories:
        return "Geopolitical headline can change safe-haven demand, but direction must be confirmed by price and volatility response."
    if "GOLD_DEMAND" in categories:
        return "Gold-demand headline is structurally relevant; use it as context and wait for price/flow confirmation."
    return "Relevant macro context; no validated surprise value, so it should not drive a trade by itself."


def _news_key(row: dict[str, Any]) -> tuple[str, str, str, str]:
    published = row.get("published_at")
    if isinstance(published, datetime):
        published_key = published.astimezone(timezone.utc).isoformat()
    else:
        try:
            published_key = datetime.fromisoformat(
                str(published).replace("Z", "+00:00")
            ).astimezone(timezone.utc).isoformat()
        except (TypeError, ValueError):
            published_key = str(published or "").strip()
    return (
        str(row.get("source") or "").strip().lower(),
        str(row.get("url") or "").strip(),
        published_key,
        str(row.get("headline") or "").strip().lower(),
    )


# Hours until a story loses half its freshness weight.
_HALF_LIFE_HOURS = {"GEOPOLITICAL": 48.0, "MACRO": 18.0, "INFLATION": 18.0, "LABOR": 18.0}
_DEFAULT_HALF_LIFE_HOURS = 12.0


def _freshness_score(age_hours: float | None, category: str = "") -> int:
    if age_hours is None:
        return 4
    half_life = _HALF_LIFE_HOURS.get(str(category).upper(), _DEFAULT_HALF_LIFE_HOURS)
    return max(2, round(24 * 0.5 ** (max(0.0, age_hours) / half_life)))



def _event_type(item: dict[str, Any]) -> str:
    """Classify news as calendar, breaking, or ongoing without guessing."""
    event_time = item.get("event_time")
    category = str(item.get("category") or "").upper()
    source = str(item.get("source") or "").lower()
    if event_time or category == "MACRO" or "forex factory" in source:
        return "SCHEDULED_CALENDAR"
    if category == "GEOPOLITICAL" or any(
        word in f"{item.get('headline') or ''} {item.get('summary') or ''}".lower()
        for word in ("breaking", "attack", "strike", "missile", "invasion", "sanctions", "ceasefire")
    ):
        return "UNSCHEDULED_BREAKING"
    return "MARKET_CONTEXT"


def _novelty(item: dict[str, Any], previous_items: list[dict[str, Any]]) -> tuple[str, float]:
    """Compare with prior snapshot headlines; never call an old story new."""
    headline = str(item.get("headline") or "").strip().lower()
    if not headline or not previous_items:
        return ("NEW", 1.0)
    best = 0.0
    for old in previous_items:
        old_headline = str(old.get("headline") or "").strip().lower()
        if not old_headline:
            continue
        best = max(best, SequenceMatcher(None, headline, old_headline, autojunk=False).ratio())
    if best >= 0.92:
        return ("REPEAT", best)
    if best >= 0.78:
        return ("UPDATE", best)
    return ("NEW", best)


def _impact_reason(item: dict[str, Any], surprise: dict[str, Any], source_count: int, novelty: str) -> str:
    parts: list[str] = []
    if surprise.get("status") == "AVAILABLE":
        parts.append("มี Actual เทียบ Forecast")
    if source_count >= 2:
        parts.append(f"ยืนยันหลายแหล่ง {source_count} แหล่ง")
    if novelty == "NEW":
        parts.append("เป็นเรื่องใหม่จาก baseline ก่อนหน้า")
    elif novelty == "UPDATE":
        parts.append("มีการอัปเดตจากเรื่องเดิม")
    if not parts:
        parts.append("เป็นบริบทตลาดที่ยังไม่มี evidence ใหม่เพียงพอ")
    return " · ".join(parts)

def build_news_state(
    ranked: list[dict[str, Any]],
    *,
    previous_items: list[dict[str, Any]] | None = None,
    detected_at: datetime | None = None,
) -> dict[str, Any]:
    """Build the news state consumed by analyst/dashboard/Telegram.

    The state separates scheduled macro calendar from unscheduled headlines,
    preserves provenance, and distinguishes novelty from corroboration.
    """
    previous = previous_items or []
    now = detected_at or datetime.now(timezone.utc)
    for row in ranked:
        novelty, similarity = _novelty(row, previous)
        row["event_type"] = _event_type(row)
        row["novelty"] = novelty
        row["novelty_similarity"] = round(similarity, 3)
        row["impact_reason"] = _impact_reason(
            row,
            row.get("surprise") or {},
            int(row.get("cross_source_count") or 1),
            novelty,
        )
        # News is evidence. It becomes "market confirmed" only when a later
        # market-response layer explicitly supplies a response.
        row.setdefault("market_response_state", "UNVERIFIED")
        row.setdefault("transmission_state", "NEWS_ONLY")
        row.setdefault("transmission_evidence", [])

    calendar = [x for x in ranked if x.get("event_type") == "SCHEDULED_CALENDAR"]
    breaking = [x for x in ranked if x.get("event_type") == "UNSCHEDULED_BREAKING"]
    context = [x for x in ranked if x.get("event_type") == "MARKET_CONTEXT"]
    new_items = [x for x in ranked if x.get("novelty") == "NEW"]
    updates = [x for x in ranked if x.get("novelty") == "UPDATE"]
    actionable = [
        x for x in ranked
        if x.get("novelty") in {"NEW", "UPDATE"}
        and x.get("impact_tier") in {"CRITICAL", "HIGH"}
    ]
    source_counts: dict[str, int] = defaultdict(int)
    for row in ranked:
        source_counts[str(row.get("source") or "UNKNOWN")] += 1

    return {
        "version": "news-state-v3",
        "as_of": now.astimezone(timezone.utc).isoformat(),
        "calendar": calendar[:12],
        "breaking": breaking[:12],
        "context": context[:12],
        "new_items": new_items[:20],
        "updates": updates[:20],
        "announcement_candidates": actionable[:8],
        "source_counts": dict(sorted(source_counts.items(), key=lambda x: (-x[1], x[0]))),
        "stats": {
            "total": len(ranked),
            "calendar": len(calendar),
            "breaking": len(breaking),
            "context": len(context),
            "new": len(new_items),
            "updates": len(updates),
            "high_impact": sum(1 for x in ranked if x.get("impact_tier") in {"CRITICAL", "HIGH"}),
            "corroborated": sum(1 for x in ranked if int(x.get("cross_source_count") or 1) >= 2),
        },
        "limitations": [
            "News direction is a hypothesis until price/volatility/flow response confirms it.",
            "Scheduled calendar events and unscheduled headlines are intentionally separated.",
            "Missing provider data is not treated as a neutral market signal.",
        ],
    }


def rank_news(items: list[dict[str, Any]], *, detected_at: datetime | None = None, previous_items: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    now = detected_at or datetime.now(timezone.utc)
    previous_items = previous_items or []
    if now.tzinfo is None:
        raise ValueError("DETECTED_AT_MUST_BE_TIMEZONE_AWARE")
    if not items:
        return []

    # Defense-in-depth: scheduled non-USD calendar rows are excluded, while
    # global-risk/gold-specific discovery is allowed into the Gold universe.
    items = [row for row in items if isinstance(row, dict) and gold_relevance(row)[0]]
    if not items:
        return []

    normalized: list[dict[str, Any]] = []
    typed = []
    normalized_by_key: dict[tuple[str, str, str, str], Any] = {}
    for raw in items:
        row = dict(raw)
        try:
            published_value = row.get("published_at")
            if not isinstance(published_value, datetime):
                parsed_published = datetime.fromisoformat(str(published_value).replace("Z", "+00:00"))
                if parsed_published.tzinfo is None:
                    parsed_published = parsed_published.replace(tzinfo=timezone.utc)
                row["published_at"] = parsed_published.astimezone(timezone.utc)
            parsed = normalize_news(row, detected_at=now)
            typed.append(parsed)
            normalized_by_key[_news_key(row)] = parsed
        except (TypeError, ValueError):
            continue
    if typed:
        clusters = cluster_news(typed)
        cluster_map = {
            news_id: cluster
            for cluster in clusters
            for news_id in cluster.news_ids
        }
    else:
        cluster_map = {}

    cluster_source_count: dict[str, int] = {}
    cluster_members: dict[str, list[str]] = defaultdict(list)
    for news_id, cluster in cluster_map.items():
        cluster_source_count[cluster.cluster_id] = cluster.source_count
        cluster_members[cluster.cluster_id].append(news_id)

    for item in items:
        row = dict(item)
        published = row.get("published_at")
        age = _age_hours(published, now)
        source = str(row.get("source") or "UNKNOWN")
        freshness = _freshness_score(age, row.get("category"))
        source_score = _source_score(source)
        relevance_score, categories = _market_relevance(row)
        severity_map = {"CRITICAL": 25, "HIGH": 21, "MEDIUM": 13, "LOW": 5, "IGNORE": 0}
        severity = severity_map.get(str(row.get("severity") or "MEDIUM").upper(), 8)
        surprise = _surprise_info(row)
        surprise_bonus = 12 if surprise["status"] == "AVAILABLE" else 0
        normalized_item = normalized_by_key.get(_news_key(row))
        cluster = cluster_map.get(normalized_item.news_id) if normalized_item is not None else None
        if cluster is None:
            canonical = str(row.get("headline") or "").strip().lower()
            digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
            cluster_id = f"story-{digest}"
            source_count = 1
        else:
            cluster_id = cluster.cluster_id
            source_count = cluster.source_count
        cross_source_bonus = min(8, max(0, source_count - 1) * 4)

        # Components are intentionally additive: each represents a distinct
        # piece of evidence. The raw total is capped to 100 so an official,
        # fresh, highly relevant release with an actual-vs-forecast surprise
        # naturally reaches HIGH/CRITICAL instead of being compressed into LOW.
        score = max(0, min(100, int(round(
            freshness
            + source_score
            + relevance_score
            + severity
            + surprise_bonus
            + cross_source_bonus
        ))))

        bias, channel, evidence = _gold_bias(row, surprise, categories)
        novelty, similarity = _novelty(row, previous_items)
        row.update({
            "news_score": score,
            "impact_tier": "CRITICAL" if score >= 85 else "HIGH" if score >= 70 else "MEDIUM" if score >= 50 else "LOW",
            "source_tier": _source_tier(source),
            "source_quality_score": source_score,
            "freshness_score": freshness,
            "story_age_hours": round(age, 2) if age is not None else None,
            "market_relevance_score": relevance_score,
            "detected_categories": categories,
            "surprise": surprise,
            "gold_bias": bias,
            "gold_channel": channel,
            "evidence_chain": evidence,
            "fact_status": str(row.get("fact_status") or (
                "OFFICIAL_CONFIRMED" if str(row.get("fact_source") or "").strip() else
                "CALENDAR_ONLY" if surprise["status"] == "AVAILABLE" else
                "DISCOVERY_ONLY"
            )),
            "fact_source": row.get("fact_source"),
            "consensus_source": row.get("consensus_source"),
            "source_provenance": list(row.get("source_provenance") or [source]),
            "analysis_mode": (
                "EVENT_SURPRISE" if surprise["status"] == "AVAILABLE"
                else "BREAKING_RISK" if "WORLD_RISK" in categories or "GEOPOLITICAL" in categories
                else "GOLD_CONTEXT" if "GOLD_DEMAND" in categories
                else "MACRO_CONTEXT" if categories else "GENERAL_CONTEXT"
            ),
            "why_it_matters": _why_it_matters(row, bias, surprise, categories),
            "story_cluster_id": cluster_id.cluster_id if hasattr(cluster_id, "cluster_id") else str(cluster_id),
            "cross_source_count": source_count,
            "cross_source_confirmed": source_count >= 2,
            "actionability": "WATCH_NOW" if score >= 80 else "WATCH" if score >= 60 else "CONTEXT" if score >= 40 else "BACKGROUND",
            "event_type": _event_type(row),
            "novelty": novelty,
            "novelty_similarity": round(similarity, 3),
            "market_response_state": "UNVERIFIED",
            "transmission_state": "NEWS_ONLY",
        })
        normalized.append(row)

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in normalized:
        grouped[str(row.get("story_cluster_id"))].append(row)

    primaries: dict[str, dict[str, Any]] = {}
    for cluster_id, rows in grouped.items():
        rows.sort(key=lambda x: (x.get("news_score", 0), x.get("published_at") or ""), reverse=True)
        primary_id = str(rows[0].get("external_id") or rows[0].get("news_id") or "")
        for idx, row in enumerate(rows):
            row["story_primary"] = idx == 0
            row["story_primary_id"] = primary_id
        primaries[cluster_id] = rows[0]

    return sorted(
        normalized,
        key=lambda x: (
            bool(x.get("story_primary")),
            int(x.get("news_score") or 0),
            x.get("published_at") or "",
        ),
        reverse=True,
    )


def build_news_intelligence(items: list[dict[str, Any]], *, detected_at: datetime | None = None, top_n: int = 8, previous_items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    ranked = rank_news(items, detected_at=detected_at, previous_items=previous_items)
    news_state = build_news_state(ranked, previous_items=previous_items, detected_at=detected_at)
    primaries = []
    seen: set[str] = set()
    for row in ranked:
        cluster = str(row.get("story_cluster_id") or "")
        if not row.get("story_primary") or cluster in seen:
            continue
        seen.add(cluster)
        primaries.append(row)
        if len(primaries) >= max(1, int(top_n)):
            break

    channels: dict[str, int] = defaultdict(int)
    tiers: dict[str, int] = defaultdict(int)
    for row in ranked:
        for channel in row.get("detected_categories") or []:
            channels[str(channel)] += 1
        tiers[str(row.get("source_tier") or "UNKNOWN")] += 1

    return {
        "version": "news-intelligence-v3",
        "as_of": (detected_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(),
        "total_items": len(ranked),
        "primary_stories": primaries,
        "all_ranked": ranked,
        "market_categories": dict(sorted(channels.items(), key=lambda x: (-x[1], x[0]))),
        "source_tiers": dict(sorted(tiers.items(), key=lambda x: (-x[1], x[0]))),
        "news_state": news_state,
        "limitations": [
            "gold_bias is a directional hypothesis, not observed price response",
            "headline/news does not become a trade trigger without market confirmation",
        ],
    }
