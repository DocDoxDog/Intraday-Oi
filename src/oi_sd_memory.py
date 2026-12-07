"""Stable OI-weighted 3SD snapshot for the market-story chart.

The store is stateful and keeps persistence separate from the calculation so
the lock lifecycle can be tested or replaced without changing chart logic.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .options_data_quality import assess_options_data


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

    quality = assess_options_data(rows)
    if not quality["gates"]["oi_sd"]:
        return None

    weighted = []
    for row in rows:
        strike = _n(row.get("strike"))
        call = _n(row.get("oiCall"))
        put = _n(row.get("oiPut"))
        if strike is None or call is None or put is None:
            continue
        total = call + put
        if total <= 0:
            continue
        weighted.append((strike - basis, total))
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


class OISDLockStore:
    """Persistence-aware lock manager for the OI-weighted standard-deviation window."""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = Path(path) if path else state_path()

    def load(self) -> dict[str, Any] | None:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return None
        return payload if isinstance(payload, dict) else None

    def save(self, lock: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(lock, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def build(
        self,
        parsed: dict[str, Any],
        *,
        max_age_hours: float = 4.0,
        force_refresh: bool = False,
    ) -> dict[str, Any] | None:
        contract = _contract(parsed)
        observed_at = (
            _parse_ts(parsed.get("observed_at") or parsed.get("retrieved_at"))
            or datetime.now(timezone.utc)
        )
        previous = self.load()

        if previous and not force_refresh and str(previous.get("contract") or "").strip() == contract:
            locked_at = _parse_ts(previous.get("locked_at"))
            levels = previous.get("levels")
            if (
                locked_at
                and isinstance(levels, dict)
                and observed_at - locked_at <= timedelta(hours=max_age_hours)
            ):
                return previous

        levels = _compute_levels(parsed)
        if not levels:
            return previous

        lock = {
            "version": "oi-sd-lock-v1",
            "status": "LOCKED",
            "source": "oi_weighted_current_snapshot",
            "data_quality": "OBSERVED_PAIRED_OI",
            "contract": contract,
            "basis_used": _n((parsed.get("price_conversion") or {}).get("used_diff"))
            or _n(parsed.get("basis_diff")),
            "locked_at": observed_at.isoformat(),
            "levels": levels,
        }
        try:
            self.save(lock)
        except Exception:
            # Runtime analysis can continue even if the local cache is unwritable.
            pass
        return lock


def load_lock(path: str | os.PathLike[str] | None = None) -> dict[str, Any] | None:
    return OISDLockStore(path).load()


def save_lock(lock: dict[str, Any], path: str | os.PathLike[str] | None = None) -> None:
    OISDLockStore(path).save(lock)


def build_oi_sd_lock(
    parsed: dict[str, Any],
    *,
    max_age_hours: float = 4.0,
    force_refresh: bool = False,
) -> dict[str, Any] | None:
    return OISDLockStore().build(
        parsed,
        max_age_hours=max_age_hours,
        force_refresh=force_refresh,
    )


__all__ = [
    "OISDLockStore",
    "build_oi_sd_lock",
    "load_lock",
    "save_lock",
    "state_path",
]
