"""Small, append-only Git archive for structured quant evidence.

The live bot writes only non-OI JSON/JSONL records here. Raw options chains,
OI snapshots and OI-derived analytics stay in Supabase, never in public Git.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import gzip
import json
from typing import Any, Iterable


def _safe_json(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _safe_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_json(v) for v in value]
    return str(value)


def _utc_now(value: Any = None) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif value:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    else:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_safe_json(row), ensure_ascii=False, separators=(",", ":")) + "\n")


def _append_gzip_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # gzip append creates valid concatenated gzip members and avoids rewriting
    # the current month on every 15-minute heartbeat.
    with gzip.open(path, "at", encoding="utf-8") as handle:
        handle.write(json.dumps(_safe_json(row), ensure_ascii=False, separators=(",", ":")) + "\n")


def _archive_plan_setup(setup: Any) -> dict[str, Any] | None:
    if not isinstance(setup, dict):
        return None
    fields = (
        "route", "side", "state", "strategy", "order_type",
        "entry", "trigger", "entry_reference", "stop", "invalidation",
        "targets", "max_chase", "rr", "risk_status", "risk_plan_status",
        "pending_order_ready", "execution_ready", "conditions",
    )
    return {key: _safe_json(setup[key]) for key in fields if key in setup}


def _archive_delivery_price_snapshot(parsed: dict[str, Any]) -> dict[str, Any] | None:
    raw = parsed.get("raw_series") or {}
    snapshot = parsed.get("delivery_price_snapshot") or raw.get("delivery_price_snapshot")
    if not isinstance(snapshot, dict):
        return None
    fields = (
        "snapshot_id", "instrument", "symbol", "source", "source_endpoint",
        "price", "analysis_cfd_price", "market_timestamp", "received_at",
        "quality_status", "price_role",
    )
    return {key: _safe_json(snapshot[key]) for key in fields if key in snapshot}


def archive_trade_plan(
    parsed: dict[str, Any],
    execution: dict[str, Any],
    *,
    active_trade_state: dict[str, Any] | None = None,
) -> None:
    observed = _utc_now(parsed.get("observed_at") or parsed.get("retrieved_at"))
    targets = execution.get("targets") or execution.get("take_profits") or []
    conversion = parsed.get("price_conversion") or {}
    delivery_reference = conversion.get("delivery_reference") or {}
    delivery_snapshot = _archive_delivery_price_snapshot(parsed)
    primary_setup = _archive_plan_setup(execution.get("primary_setup"))
    alternative_setup = _archive_plan_setup(execution.get("alternative_setup"))
    archived_routes = [
        item for item in (_archive_plan_setup(route) for route in (execution.get("routes") or []))
        if item is not None
    ]
    row = {
        "record_type": "trade_plan_snapshot",
        "schema_version": 2,
        "recorded_at_utc": observed.isoformat(),
        "source_observed_at": parsed.get("observed_at"),
        "source_retrieved_at": parsed.get("retrieved_at"),
        "price_source_timestamp": conversion.get("source_timestamp"),
        "cfd_equivalent_source": conversion.get("source") or "futures_minus_stabilized_basis",
        "cfd_equivalent_at_delivery": parsed.get("cfd_price"),
        "cfd_basis_at_analysis": conversion.get("used_diff") or parsed.get("basis_diff"),
        "price_refresh_status": ((parsed.get("raw_series") or {}).get("late_price_refresh") or {}).get("status"),
        "delivery_price_snapshot": delivery_snapshot,
        "spot_reference_price_at_delivery": (delivery_snapshot or {}).get("price"),
        "spot_reference_timestamp": (
            (delivery_snapshot or {}).get("market_timestamp")
            or delivery_reference.get("source_timestamp")
        ),
        "spot_reference_source": (delivery_snapshot or {}).get("source") or delivery_reference.get("source"),
        "spot_reference_quality": (delivery_snapshot or {}).get("quality_status") or "UNAVAILABLE",
        "market_price_snapshot_id": (delivery_snapshot or {}).get("snapshot_id"),
        # Preserve the old key for older performance/report consumers.
        "live_cfd_at_delivery": parsed.get("cfd_price"),
        "future_price_at_snapshot": parsed.get("future_price"),
        "contract": parsed.get("contract"),
        "plan_id": execution.get("plan_id") or execution.get("id"),
        "status": execution.get("status") or execution.get("state") or "PENDING",
        "order_type": execution.get("order_type"),
        "route": execution.get("route") or execution.get("route_bias"),
        "side": execution.get("side") or execution.get("direction"),
        "entry": execution.get("entry"),
        "stop": execution.get("stop") or execution.get("sl"),
        "tp1": targets[0] if len(targets) > 0 else execution.get("tp1"),
        "tp2": targets[1] if len(targets) > 1 else execution.get("tp2"),
        "tp3": targets[2] if len(targets) > 2 else execution.get("tp3"),
        "tp4": targets[3] if len(targets) > 3 else execution.get("tp4"),
        "rr": execution.get("rr") or execution.get("risk_reward"),
        "skip_reason": execution.get("skip_reason") or execution.get("pending_order_block_reason"),
        "market_bias": execution.get("structural_bias") or execution.get("route_bias"),
        "trade_permission": execution.get("trade_permission"),
        "publication_reason": execution.get("publication_reason"),
        "primary_setup": primary_setup,
        "alternative_setup": alternative_setup,
        "routes": archived_routes,
        "active_trade_status": (active_trade_state or {}).get("status"),
    }
    _append_jsonl(Path("data/plans/all_plans.jsonl"), row)
    Path("data/plans").mkdir(parents=True, exist_ok=True)
    Path("data/plans/latest_plan.json").write_text(
        json.dumps(_safe_json(row), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def archive_news_rows(rows: Iterable[dict[str, Any]], *, observed_at: Any = None) -> None:
    """Append only new or enriched news records; retain later price-reaction updates."""
    stamp = _utc_now(observed_at)
    path = Path("data/news/news_history.jsonl")
    existing: dict[str, dict[str, Any]] = {}
    if path.exists():
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    stored = json.loads(line)
                except (TypeError, ValueError):
                    continue
                uid = stored.get("news_uid")
                if uid:
                    existing[str(uid)] = stored
        except OSError:
            existing = {}

    batch_seen: set[str] = set()
    enrichment_fields = (
        "impact", "relevance", "category", "summary",
        "forecast", "previous", "actual", "m15_range_pts",
    )
    for item in rows:
        if not isinstance(item, dict):
            continue
        uid = item.get("news_uid") or item.get("news_id") or item.get("external_id")
        uid = str(uid) if uid else None
        if uid and uid in batch_seen:
            continue
        if uid:
            batch_seen.add(uid)
        previous = existing.get(uid, {}) if uid else {}
        has_enrichment = any(
            item.get(field) not in (None, "")
            and item.get(field) != previous.get(field)
            for field in enrichment_fields
        )
        if previous and not has_enrichment:
            continue
        row = {
            "record_type": "news_update" if previous else "news",
            "recorded_at_utc": stamp.isoformat(),
            "news_uid": uid,
            "source": item.get("source"),
            "currency": item.get("currency"),
            "impact": item.get("impact") or item.get("impact_tier"),
            "relevance": item.get("relevance") or item.get("impact_tier") or item.get("impact"),
            "category": item.get("category"),
            "title": item.get("title") or item.get("headline"),
            "summary": item.get("summary"),
            "scheduled_at_utc": item.get("scheduled_at_utc") or item.get("event_time"),
            "published_at_utc": item.get("published_at_utc") or item.get("published_at"),
            "forecast": item.get("forecast"),
            "previous": item.get("previous"),
            "actual": item.get("actual"),
            "m15_range_pts": item.get("m15_range_pts"),
        }
        _append_jsonl(path, row)
        if uid:
            existing[uid] = {**previous, **row}


_OI_SENSITIVE_KEY_PARTS = (
    "openinterest", "gex", "gamma", "vanna", "charm", "strike",
    "option", "expiry", "expiration", "delta", "impliedvol",
    "expectedrange", "callwall", "putwall", "dealer", "greeks",
    "volatilitysurface", "riskreversal", "skew", "dte", "iv",
)


def _without_oi_payload(value: Any) -> Any:
    """Recursively remove OI/options-derived fields before data is written to Git."""
    if isinstance(value, dict):
        clean = {}
        for key, item in value.items():
            compact = str(key).lower().replace("_", "").replace("-", "").replace(" ", "")
            if compact in {"oi", "calloi", "putoi", "totaloi"} or compact.startswith("oi") or compact.endswith("oi") or any(part in compact for part in _OI_SENSITIVE_KEY_PARTS):
                continue
            clean[str(key)] = _without_oi_payload(item)
        return clean
    if isinstance(value, (list, tuple)):
        return [_without_oi_payload(item) for item in value]
    return _safe_json(value)


def archive_analysis_snapshot(parsed: dict[str, Any], ai_result: dict[str, Any] | None = None) -> str:
    """Persist non-OI analysis only; OI-derived prose and options data stay outside Git."""
    observed = _utc_now(parsed.get("observed_at") or parsed.get("retrieved_at"))
    raw = parsed.get("raw_series") or {}
    technical = parsed.get("technical_context") or {}
    source_ohlcv = technical.get("ohlcv") or {}
    compact_ohlcv = {
        str(timeframe).lower(): [
            {key: candle.get(key) for key in ("datetime", "time", "open", "high", "low", "close", "volume") if key in candle}
            for candle in candles[-120:] if isinstance(candle, dict)
        ]
        for timeframe, candles in source_ohlcv.items() if isinstance(candles, list)
    }
    compact_technical = {
        "source": technical.get("source"),
        "symbol": technical.get("symbol"),
        "timeframes": _without_oi_payload(technical.get("timeframes") or {}),
        "data_quality": technical.get("data_quality") or {},
        "fetch_errors": technical.get("fetch_errors") or {},
        "ohlcv": compact_ohlcv,
    }
    raw_market_state = raw.get("market_state") or {}
    market_state = {
        key: raw_market_state[key]
        for key in ("data_health", "cfd_complete")
        if key in raw_market_state
    }
    multi_domain = raw.get("multi_domain") or {}
    safe_multi_domain = {
        key: multi_domain[key]
        for key in ("macro", "microstructure", "microeconomics", "quant", "conflicts", "method")
        if key in multi_domain
    }
    safe_summary = _without_oi_payload({
        "analysis_status": (ai_result or {}).get("analysis_status"),
        
    })
    row = {
        "record_type": "analysis_snapshot",
        "captured_at": observed.isoformat(),
        "source_observed_at": parsed.get("observed_at"),
        "source_retrieved_at": parsed.get("retrieved_at"),
        "future_price": parsed.get("future_price"),
        "cfd_price": parsed.get("cfd_price"),
        "basis": parsed.get("basis_diff"),
        "price_conversion": _without_oi_payload(parsed.get("price_conversion") or {}),
        "late_price_refresh": raw.get("late_price_refresh") or {},
        "data_clock": _without_oi_payload(raw.get("data_clock") or {}),
        "market_state": _without_oi_payload(market_state),
        "multi_domain": _without_oi_payload(safe_multi_domain),
        "smc_structure": _without_oi_payload(raw.get("smc_structure") or {}),
        "smc_structure_h1": _without_oi_payload(raw.get("smc_structure_h1") or {}),
        "market_flow": {
            "status": (raw.get("market_flow") or {}).get("status"),
            "price_memory": _without_oi_payload((raw.get("market_flow") or {}).get("price_memory") or {}),
        },
        "macro_state": _without_oi_payload(raw.get("macro_state") or {}),
        "technical_context": compact_technical,
        "analysis_summary": safe_summary,
    }
    path = Path("data/analysis") / f"analysis_{observed:%Y-%m}.jsonl.gz"
    _append_gzip_jsonl(path, row)
    return str(path)


def _archive_stamp(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def load_analysis_archive(
    start: Any = None,
    end: Any = None,
    *,
    limit: int = 1000,
) -> list[dict[str, Any]]:
    """Read the compressed analysis ledger for audit and replay workflows."""
    lower, upper = _archive_stamp(start), _archive_stamp(end)
    rows: list[dict[str, Any]] = []
    root = Path("data/analysis")
    if not root.exists():
        return rows
    for path in sorted(root.glob("analysis_*.jsonl.gz")):
        try:
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        row = json.loads(line)
                    except (TypeError, ValueError):
                        continue
                    stamp = _archive_stamp(row.get("captured_at"))
                    if stamp is None or (lower and stamp < lower) or (upper and stamp >= upper):
                        continue
                    rows.append(row)
        except (OSError, EOFError):
            continue
    rows.sort(key=lambda item: _archive_stamp(item.get("captured_at")) or datetime.min.replace(tzinfo=timezone.utc))
    return rows[-max(1, int(limit)):]
