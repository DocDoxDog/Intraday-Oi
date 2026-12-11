"""Small, append-only Git archive for structured quant evidence.

The live bot writes only compact JSON/JSONL records here. Binary chart images
stay out of Git. Monthly FE snapshots use gzip so the working tree remains
small enough for a 15-minute heartbeat.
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


def archive_trade_plan(
    parsed: dict[str, Any],
    execution: dict[str, Any],
    *,
    active_trade_state: dict[str, Any] | None = None,
    conviction: dict[str, Any] | None = None,
) -> None:
    observed = _utc_now(parsed.get("observed_at") or parsed.get("retrieved_at"))
    targets = execution.get("targets") or execution.get("take_profits") or []
    row = {
        "recorded_at_utc": observed.isoformat(),
        "source_observed_at": parsed.get("observed_at"),
        "source_retrieved_at": parsed.get("retrieved_at"),
        "price_source_timestamp": (parsed.get("price_conversion") or {}).get("source_timestamp"),
        "price_refresh_status": ((parsed.get("raw_series") or {}).get("late_price_refresh") or {}).get("status"),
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
        "conviction_score": (conviction or {}).get("score"),
        "conviction_grade": (conviction or {}).get("grade"),
        "active_trade_status": (active_trade_state or {}).get("status"),
    }
    _append_jsonl(Path("data/plans/all_plans.jsonl"), row)
    Path("data/plans").mkdir(parents=True, exist_ok=True)
    Path("data/plans/latest_plan.json").write_text(
        json.dumps(_safe_json(row), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def archive_fe_snapshot(parsed: dict[str, Any], fe_metrics: dict[str, Any]) -> None:
    observed = _utc_now(parsed.get("observed_at") or parsed.get("retrieved_at"))
    gamma = ((parsed.get("market_state") or {}).get("gamma") or {})
    row = {
        "observed_at_utc": observed.isoformat(),
        "cfd": parsed.get("cfd_price"),
        "fut": parsed.get("future_price"),
        "basis": parsed.get("basis_diff"),
        "basis_z": (fe_metrics.get("basis") or {}).get("basis_zscore"),
        "iv": parsed.get("vol"),
        "vol": parsed.get("vol"),
        "dte": parsed.get("dte"),
        "net_gex": gamma.get("net_gex"),
        "net_vanna": (fe_metrics.get("greeks") or {}).get("net_vanna_exposure"),
        "net_charm": (fe_metrics.get("greeks") or {}).get("net_charm_exposure"),
        "skew_25d": (fe_metrics.get("volatility_surface") or {}).get("risk_reversal_25d"),
        "call_wall": gamma.get("call_wall"),
        "put_wall": gamma.get("put_wall"),
        "gamma_flip": gamma.get("gamma_flip"),
        "vanna_regime": (fe_metrics.get("regimes") or {}).get("vanna"),
        "charm_regime": (fe_metrics.get("regimes") or {}).get("charm"),
        "term_regime": (fe_metrics.get("volatility_surface") or {}).get("term_regime"),
        "skew_regime": (fe_metrics.get("volatility_surface") or {}).get("skew_regime"),
    }
    path = Path("data/options_snapshots") / f"FE_SNAP_{observed:%Y-%m}.jsonl.gz"
    _append_gzip_jsonl(path, row)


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


def archive_oi_snapshot(
    parsed: dict[str, Any],
    *,
    include_chain: bool = True,
    include_expirations: bool = False,
) -> str:
    """Archive detailed source OI evidence without duplicating the strike matrix."""
    observed = _utc_now(parsed.get("observed_at") or parsed.get("retrieved_at"))
    raw = parsed.get("raw_series") or {}
    totals = raw.get("totals") or {}
    gex = raw.get("gex") or {}
    strike_rows = raw.get("strike_rows") or raw.get("options_chain") or []
    expirations = raw.get("expiration_snapshots") or []
    row = {
        "record_type": "oi_snapshot",
        "captured_at": observed.isoformat(),
        "source_observed_at": parsed.get("observed_at"),
        "source_retrieved_at": parsed.get("retrieved_at"),
        "contract": parsed.get("contract"),
        "expiry": parsed.get("expiry") or parsed.get("expiration") or parsed.get("expiration_code"),
        "dte": parsed.get("dte"),
        "future_price": parsed.get("future_price"),
        "cfd_price": parsed.get("cfd_price"),
        "spot_price": parsed.get("spot_price"),
        "spot_source_timestamp": (parsed.get("price_conversion") or {}).get("source_timestamp"),
        "basis": parsed.get("basis_diff"),
        "iv": parsed.get("vol"),
        "totals": totals,
        "gex": gex,
        "expected_ranges": raw.get("expected_ranges") or [],
        "delta_markers": raw.get("delta_markers") or parsed.get("delta_levels") or {},
        "cme_volume_oi": raw.get("cme_gold_volume_oi") or {},
        "strike_count": len(strike_rows) if isinstance(strike_rows, list) else 0,
        "strike_rows": strike_rows if include_chain else [],
        "expiry_snapshots": expirations if include_expirations else [],
        "full_expiry_capture": bool(include_expirations),
        "data_clock": raw.get("data_clock") or {},
    }
    path = Path("data/options_snapshots") / f"OI_CHAIN_{observed:%Y-%m}.jsonl.gz"
    _append_gzip_jsonl(path, row)
    return str(path)


def archive_analysis_snapshot(parsed: dict[str, Any], ai_result: dict[str, Any]) -> str:
    """Persist point-in-time analysis, the SMC evidence and a compact OHLC replay window."""
    observed = _utc_now(parsed.get("observed_at") or parsed.get("retrieved_at"))
    raw = parsed.get("raw_series") or {}
    technical = parsed.get("technical_context") or {}
    source_ohlcv = technical.get("ohlcv") or {}
    compact_ohlcv: dict[str, list[dict[str, Any]]] = {}
    for timeframe, candles in source_ohlcv.items():
        if not isinstance(candles, list):
            continue
        compact_ohlcv[str(timeframe).lower()] = [
            {
                key: candle.get(key)
                for key in ("datetime", "time", "open", "high", "low", "close", "volume")
                if key in candle
            }
            for candle in candles[-120:]
            if isinstance(candle, dict)
        ]
    compact_technical = {
        "source": technical.get("source"),
        "symbol": technical.get("symbol"),
        "timeframes": technical.get("timeframes") or {},
        "data_quality": technical.get("data_quality") or {},
        "fetch_errors": technical.get("fetch_errors") or {},
        "ohlcv": compact_ohlcv,
    }
    row = {
        "record_type": "analysis_snapshot",
        "captured_at": observed.isoformat(),
        "source_observed_at": parsed.get("observed_at"),
        "source_retrieved_at": parsed.get("retrieved_at"),
        "contract": parsed.get("contract"),
        "future_price": parsed.get("future_price"),
        "cfd_price": parsed.get("cfd_price"),
        "basis": parsed.get("basis_diff"),
        "price_conversion": parsed.get("price_conversion") or {},
        "late_price_refresh": raw.get("late_price_refresh") or {},
        "data_clock": raw.get("data_clock") or {},
        "market_state": raw.get("market_state") or {},
        "multi_domain": raw.get("multi_domain") or {},
        "smc_structure": raw.get("smc_structure") or {},
        "smc_structure_h1": raw.get("smc_structure_h1") or {},
        "market_flow": raw.get("market_flow") or {},
        "macro_state": raw.get("macro_state") or {},
        "market_psychology": raw.get("market_psychology") or {},
        "time_series": raw.get("time_series") or {},
        "analysis_audit": raw.get("analysis_audit") or {},
        "technical_context": compact_technical,
        "analyst_output": ai_result or {},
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


def load_oi_archive(
    start: Any = None,
    end: Any = None,
    *,
    limit: int = 5000,
) -> list[dict[str, Any]]:
    """Read archived OI snapshots for weekly reporting and historical replay."""
    lower, upper = _archive_stamp(start), _archive_stamp(end)
    rows: list[dict[str, Any]] = []
    root = Path("data/options_snapshots")
    if not root.exists():
        return rows
    for path in sorted(root.glob("OI_CHAIN_*.jsonl.gz")):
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
                    if "raw_series" not in row:
                        row["raw_series"] = {
                            "totals": row.get("totals") or {},
                            "gex": row.get("gex") or {},
                            "expected_ranges": row.get("expected_ranges") or [],
                            "delta_markers": row.get("delta_markers") or [],
                            "strike_rows": row.get("strike_rows") or [],
                            "expiry_snapshots": row.get("expiry_snapshots") or [],
                        }
                    rows.append(row)
        except (OSError, EOFError):
            continue
    rows.sort(key=lambda item: _archive_stamp(item.get("captured_at")) or datetime.min.replace(tzinfo=timezone.utc))
    return rows[-max(1, int(limit)):]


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
