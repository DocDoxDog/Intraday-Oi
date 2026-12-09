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
    stamp = _utc_now(observed_at)
    path = Path("data/news/news_history.jsonl")
    existing: set[str] = set()
    if path.exists():
        try:
            # News is deduplicated by durable UID, not by heartbeat timestamp.
            # The file is intentionally compact; a full scan avoids a second
            # mutable state database and prevents repeated headlines in Git.
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    uid = json.loads(line).get("news_uid")
                except json.JSONDecodeError:
                    uid = None
                if uid:
                    existing.add(str(uid))
        except OSError:
            existing = set()

    batch_seen: set[str] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        uid = item.get("news_uid") or item.get("news_id")
        if uid:
            uid = str(uid)
            if uid in existing or uid in batch_seen:
                continue
            batch_seen.add(uid)
        row = {
            "recorded_at_utc": stamp.isoformat(),
            "news_uid": uid,
            "source": item.get("source"),
            "currency": item.get("currency"),
            "impact": item.get("impact") or item.get("impact_tier"),
            "title": item.get("title") or item.get("headline"),
            "scheduled_at_utc": item.get("scheduled_at_utc") or item.get("event_time"),
            "published_at_utc": item.get("published_at_utc") or item.get("published_at"),
            "forecast": item.get("forecast"),
            "previous": item.get("previous"),
            "actual": item.get("actual"),
            "m15_range_pts": item.get("m15_range_pts"),
        }
        _append_jsonl(path, row)
