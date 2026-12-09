"""Small, append-only Git data lake for structured intraday evidence.

Binary chart assets stay outside Git. OHLCV remains compressed by month in the
existing warehouse exporter; FE snapshots use concatenated gzip members so every
15-minute run adds one compact record without rewriting the month.
"""
from __future__ import annotations

import gzip
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


def _safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, dict):
        return {str(k): _safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(v) for v in value]
    return str(value)


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(_safe(row), ensure_ascii=False, separators=(",", ":")) + "\n")
            count += 1
    return count


def _append_unique_jsonl(
    path: Path,
    rows: Iterable[dict[str, Any]],
    *,
    key_fields: tuple[str, ...],
) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    if path.exists():
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                try:
                    item = json.loads(line)
                except (TypeError, ValueError):
                    continue
                key = "|".join(str(item.get(field) or "") for field in key_fields)
                if key.strip("|"):
                    seen.add(key)
    added = 0
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            key = "|".join(str(row.get(field) or "") for field in key_fields)
            if not key.strip("|") or key in seen:
                continue
            handle.write(json.dumps(_safe(row), ensure_ascii=False, separators=(",", ":")) + "\n")
            seen.add(key)
            added += 1
    return added


def _observed(parsed: dict[str, Any]) -> str:
    raw = parsed.get("observed_at") or parsed.get("retrieved_at")
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        return datetime.now(timezone.utc).isoformat()


def _month_stamp(observed: str) -> str:
    return observed[:7]


def _nearest_strikes(parsed: dict[str, Any], current: float | None) -> list[dict[str, Any]]:
    rows = (parsed.get("raw_series") or {}).get("strike_rows") or []
    scored = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        strike = row.get("strike_cfd") or row.get("strike")
        try:
            strike_f = float(strike)
        except (TypeError, ValueError):
            continue
        distance = abs(strike_f - current) if current is not None else 0.0
        scored.append((distance, {
            "strike": strike_f,
            "call_oi": row.get("oiCall") or row.get("call"),
            "put_oi": row.get("oiPut") or row.get("put"),
            "delta_call": row.get("oiCallChange") or row.get("call_change"),
            "delta_put": row.get("oiPutChange") or row.get("put_change"),
        }))
    return [item for _, item in sorted(scored, key=lambda pair: pair[0])[:12]]


def archive_runtime_data(
    parsed: dict[str, Any],
    ai_result: dict[str, Any],
    active_trade_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw = parsed.get("raw_series") or {}
    observed = _observed(parsed)
    stamp = _month_stamp(observed)

    plan = (
        (parsed.get("raw_series") or {}).get("canonical_execution_plan")
        or ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    )
    conviction = raw.get("conviction") or {}
    plan_record = {
        "observed_at_utc": observed,
        "plan_id": plan.get("plan_id"),
        "status": plan.get("status") or plan.get("state") or "NO_PLAN",
        "side": plan.get("side") or plan.get("direction") or plan.get("route_bias"),
        "order_type": plan.get("order_type"),
        "entry": plan.get("entry"),
        "stop": plan.get("stop") or plan.get("sl"),
        "targets": plan.get("targets") or [plan.get(k) for k in ("tp1", "tp2", "tp3", "tp4") if plan.get(k) is not None],
        "rr": plan.get("rr"),
        "route_bias": plan.get("route_bias"),
        "preferred_setup": plan.get("preferred_setup"),
        "pending_order_block_reason": plan.get("pending_order_block_reason"),
        "risk_plan_warning": plan.get("risk_plan_warning"),
        "skip_reason": plan.get("skip_reason") or plan.get("publication_reason"),
        "conviction_score": conviction.get("score"),
        "conviction_grade": conviction.get("grade"),
        "active_trade_state": active_trade_state.get("status") if isinstance(active_trade_state, dict) else None,
    }
    latest_path = Path("data/plans/latest_plan.json")
    latest_path.parent.mkdir(parents=True, exist_ok=True)
    latest_path.write_text(json.dumps(_safe(plan_record), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    plan_added = _write_jsonl(Path("data/plans/all_plans.jsonl"), [plan_record])

    fe = raw.get("fe_metrics") or {}
    state = raw.get("market_state") or {}
    gamma = state.get("gamma") or {}
    surface = fe.get("volatility_surface") or {}
    basis = fe.get("basis") or {}
    greeks = fe.get("greeks") or {}
    snapshot = {
        "observed_at_utc": observed,
        "cfd": parsed.get("cfd_price") or parsed.get("spot_price"),
        "fut": parsed.get("future_price"),
        "basis": parsed.get("basis_diff"),
        "basis_z": basis.get("basis_zscore"),
        "iv": parsed.get("vol"),
        "dte": parsed.get("dte"),
        "net_gex": gamma.get("net_gex"),
        "net_vanna": greeks.get("net_vanna_exposure"),
        "near_spot_vanna": greeks.get("near_spot_vanna_exposure"),
        "net_charm": greeks.get("net_charm_exposure"),
        "near_spot_charm": greeks.get("near_spot_charm_exposure"),
        "25d_skew": surface.get("risk_reversal_25d"),
        "call_wall": gamma.get("call_wall"),
        "put_wall": gamma.get("put_wall"),
        "gamma_flip": gamma.get("gamma_flip"),
        "near_spot_strikes": _nearest_strikes(
            parsed,
            float(parsed.get("cfd_price")) if parsed.get("cfd_price") not in (None, "") else None,
        ),
    }
    fe_path = Path("data/options_snapshots") / f"FE_SNAP_{stamp}.jsonl.gz"
    fe_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(fe_path, "ab") as handle:
        handle.write((json.dumps(_safe(snapshot), ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))

    news_rows = []
    for item in parsed.get("news_context") or []:
        if not isinstance(item, dict):
            continue
        news_rows.append({
            "news_uid": item.get("news_uid") or item.get("news_id") or item.get("external_id"),
            "observed_at_utc": observed,
            "source": item.get("source"),
            "title": item.get("headline") or item.get("title"),
            "published_at_utc": item.get("published_at_utc") or item.get("published_at"),
            "scheduled_at_utc": item.get("scheduled_at_utc") or item.get("event_time"),
            "impact": item.get("impact_tier") or item.get("impact"),
            "actual": item.get("actual"),
            "forecast": item.get("forecast"),
            "previous": item.get("previous"),
            "m15_range_pts": item.get("m15_range_pts"),
        })
    news_added = _append_unique_jsonl(
        Path("data/news/news_history.jsonl"),
        news_rows,
        key_fields=("news_uid", "title", "published_at_utc"),
    )

    return {
        "plans_added": plan_added,
        "news_added": news_added,
        "fe_snapshot": str(fe_path),
    }
