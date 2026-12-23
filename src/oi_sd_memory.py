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


def _lock_version() -> str:
    """Differs by window shape so a stored skewed lock is never reused as symmetric."""
    if os.environ.get("OI_SD_DIRECTIONAL_SKEW") == "1":
        return "oi-sd-lock-v3-live-asymmetric"
    return "oi-sd-lock-v4-symmetric"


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

    # Directional expected range is anchored to the live CFD price. The base
    # 1SD magnitude must match the chart's implied-volatility SD calculation;
    # OI dispersion is only a fallback when IV/DTE are unavailable. This is
    # display/risk context, not dealer inventory.
    state = raw.get("market_state") or {}
    decision = state.get("decision") or state.get("decision_framework") or {}
    structural = str(
        decision.get("structural_bias")
        or decision.get("bias")
        or ""
    ).upper()
    technical = parsed.get("technical_context") or {}
    h1_trend = str(((technical.get("timeframes") or {}).get("h1") or {}).get("trend") or "").upper()
    h4_trend = str(((technical.get("timeframes") or {}).get("h4") or {}).get("trend") or "").upper()
    if structural not in {"BULLISH", "BEARISH"}:
        structural = h1_trend if h1_trend in {"BULLISH", "BEARISH"} else h4_trend
    live = _n(parsed.get("cfd_price")) or _n(parsed.get("spot_price")) or _n(parsed.get("future_price"))
    if live is None:
        return None

    iv_pct = _n(parsed.get("vol"))
    dte_days = _n(parsed.get("dte"))
    base_iv_1sd = None
    if live > 0 and iv_pct is not None and iv_pct > 0 and dte_days is not None and dte_days > 0:
        eff_dte = max(dte_days, 2.0 / 24.0)
        base_iv_1sd = live * (iv_pct / 100.0) * (eff_dte / 365.0) ** 0.5
    if base_iv_1sd is None or base_iv_1sd <= 0:
        base_iv_1sd = std

    # A 1SD window is symmetric. 65/35 applies only with OI_SD_DIRECTIONAL_SKEW=1.
    total_1sd_span = 2.0 * base_iv_1sd
    if os.environ.get("OI_SD_DIRECTIONAL_SKEW") != "1":
        w_up = w_down = 0.50
        direction = structural if structural in {"BULLISH", "BEARISH"} else "SIDEWAYS"
    elif structural == "BULLISH":
        w_up, w_down, direction = 0.65, 0.35, "BULLISH"
    elif structural == "BEARISH":
        w_up, w_down, direction = 0.35, 0.65, "BEARISH"
    else:
        w_up = w_down = 0.50
        direction = "SIDEWAYS"

    up_span = total_1sd_span * w_up
    down_span = total_1sd_span * w_down
    expected_lower = live - down_span
    expected_upper = live + up_span
    return {
        "-3SD": round(live - 3.0 * down_span, 5),
        "-2SD": round(live - 2.0 * down_span, 5),
        "-1SD": round(expected_lower, 5),
        "mean": round(live, 5),
        "+1SD": round(expected_upper, 5),
        "+2SD": round(live + 2.0 * up_span, 5),
        "+3SD": round(live + 3.0 * up_span, 5),
        "expected_range_lower": round(expected_lower, 5),
        "expected_range_upper": round(expected_upper, 5),
        "direction": direction,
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

        preview_levels = _compute_levels(parsed)
        current_direction = str((preview_levels or {}).get("direction") or "").upper()
        if previous and not force_refresh and str(previous.get("contract") or "").strip() == contract:
            locked_at = _parse_ts(previous.get("locked_at"))
            levels = previous.get("levels")
            previous_direction = str(previous.get("direction") or (levels or {}).get("direction") or "").upper()
            anchor = _n(previous.get("anchor_price"))
            live = _n(parsed.get("cfd_price")) or _n(parsed.get("spot_price")) or _n(parsed.get("future_price"))
            same_anchor = anchor is not None and live is not None and abs(anchor - live) <= 0.25
            if (
                locked_at
                and str(previous.get("version") or "") == _lock_version()
                and isinstance(levels, dict)
                and observed_at - locked_at <= timedelta(hours=max_age_hours)
                and same_anchor
                and previous_direction == current_direction
            ):
                return previous

        levels = preview_levels
        if not levels:
            return previous

        lock = {
            "version": _lock_version(),
            "status": "LOCKED",
            "source": "oi_weighted_current_snapshot",
            "data_quality": "OBSERVED_PAIRED_OI",
            "contract": contract,
            "basis_used": _n((parsed.get("price_conversion") or {}).get("used_diff"))
            or _n(parsed.get("basis_diff")),
            "locked_at": observed_at.isoformat(),
            "levels": levels,
            "anchor_price": levels.get("mean"),
            "expected_range_lower": levels.get("expected_range_lower"),
            "expected_range_upper": levels.get("expected_range_upper"),
            "direction": levels.get("direction", "NEUTRAL"),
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
