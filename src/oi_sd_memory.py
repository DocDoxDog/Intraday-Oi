"""Stable OI-weighted 3SD snapshot for the market-story chart.

The chart should not redraw its distribution window from scratch every scrape.
We lock the snapshot for a bounded period and refresh when the option contract
identity changes or the lock expires. The calculation is deterministic and
uses the current stabilized CFD basis exactly once.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _n(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def state_path() -> Path:
    return Path(os.environ.get("OI_SD_LOCK_STATE_PATH", ".runtime/oi_sd_lock.json"))


def _contract(parsed: dict[str, Any]) -> str:
    return str(parsed.get("expiration_code") or parsed.get("contract") or "").strip()


def _compute_levels(parsed: dict[str, Any]) -> dict[str, float] | None:
    raw = parsed.get("raw_series") or {}
    rows = raw.get("strike_rows") or []
    basis = _n((parsed.get("price_conversion") or {}).get("used_diff"))
    if basis is None:
        basis = _n(parsed.get("basis_diff"))
    if basis is None:
        return None

    weighted = []
    for row in rows:
        strike = _n(row.get("strike"))
        call = _n(row.get("oiCall"))
        put = _n(row.get("oiPut"))
        if strike is None:
            continue
        total = (call or 0.0) + (put or 0.0)
        if total <= 0:
            continue
        strike_cfd = strike - basis
        weighted.append((strike_cfd, total))
    if len(weighted) < 3:
        return None

    weight_sum = sum(w for _, w in weighted)
    mean = sum(price * weight for price, weight in weighted) / weight_sum
    variance = sum(((price - mean) ** 2) * weight for price, weight in weighted) / weight_sum
    std = variance ** 0.5
    return {
        "-3SD": round(mean - 3.0 * std, 5),
        "-2SD": round(mean - 2.0 * std, 5),
        "-1SD": round(mean - std, 5),
        "mean": round(mean, 5),
        "+1SD": round(mean + std, 5),
        "+2SD": round(mean + 2.0 * std, 5),
        "+3SD": round(mean + 3.0 * std, 5),
    }


def load_lock(path: str | os.PathLike[str] | None = None) -> dict[str, Any] | None:
    target = Path(path) if path else state_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


def save_lock(lock: dict[str, Any], path: str | os.PathLike[str] | None = None) -> None:
    target = Path(path) if path else state_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(lock, ensure_ascii=False, indent=2), encoding="utf-8")


def build_oi_sd_lock(
    parsed: dict[str, Any],
    *,
    max_age_hours: float = 4.0,
    force_refresh: bool = False,
) -> dict[str, Any] | None:
    contract = _contract(parsed)
    observed_at = _parse_ts(parsed.get("observed_at") or parsed.get("retrieved_at")) or datetime.now(timezone.utc)
    previous = load_lock()

    if (
        previous
        and not force_refresh
        and str(previous.get("contract") or "").strip() == contract
    ):
        locked_at = _parse_ts(previous.get("locked_at"))
        levels = previous.get("levels")
        if locked_at and isinstance(levels, dict) and observed_at - locked_at <= timedelta(hours=max_age_hours):
            return previous

    levels = _compute_levels(parsed)
    if not levels:
        return previous

    lock = {
        "version": "oi-sd-lock-v1",
        "status": "LOCKED",
        "source": "oi_weighted_current_snapshot",
        "contract": contract,
        "basis_used": _n((parsed.get("price_conversion") or {}).get("used_diff")) or _n(parsed.get("basis_diff")),
        "locked_at": observed_at.isoformat(),
        "levels": levels,
    }
    try:
        save_lock(lock)
    except Exception:
        # The live snapshot still remains usable even when local persistence is unavailable.
        pass
    return lock


__all__ = ["build_oi_sd_lock", "load_lock", "save_lock", "state_path"]
