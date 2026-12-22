"""Point-in-time analog retrieval and thesis hysteresis."""
from __future__ import annotations

import math
from datetime import datetime
from statistics import median, pstdev
from typing import Any


def _time(value: Any) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return parsed


def find_analogs(current: dict[str, float], history: list[dict[str, Any]], *,
                 as_of: str, k: int = 20, min_matches: int = 15) -> dict[str, Any]:
    """Nearest past states. A row counts only if its outcome was known before as_of.

    history rows: {"features": {...}, "outcome_known_at": iso, "forward_return": float}
    """
    now, keys = _time(as_of), sorted(current)
    usable = [
        row for row in history
        if _time(row["outcome_known_at"]) <= now
        and all(math.isfinite(float(row["features"].get(key, math.nan))) for key in keys)
    ]
    if not keys or len(usable) < min_matches:
        return {"status": "INSUFFICIENT_HISTORY", "n": len(usable)}
    scale = {key: pstdev([row["features"][key] for row in usable]) or 1.0 for key in keys}
    near = sorted(usable, key=lambda row: sum(
        ((row["features"][key] - current[key]) / scale[key]) ** 2 for key in keys))[:k]
    returns = [row["forward_return"] for row in near]
    return {"status": "OK", "n": len(near), "median_return": median(returns),
            "share_up": sum(x > 0 for x in returns) / len(returns)}


def resolve_continuity(prev_bias: str | None, prev_kill: float | None, bars_held: int,
                       score: float, closed_price: float, *, open_at: float = 0.55,
                       flip_at: float = 0.65, min_hold: int = 4) -> tuple[str, str]:
    """(bias, action). Use closed-bar prices only."""
    if not (math.isfinite(score) and math.isfinite(closed_price)):
        return prev_bias or "NEUTRAL", "HOLD_THESIS" if prev_bias else "DEGRADE_TO_TRAP"
    if prev_bias not in ("BULL", "BEAR"):
        if score >= open_at:
            return "BULL", "INIT_NEW"
        if score <= -open_at:
            return "BEAR", "INIT_NEW"
        return "NEUTRAL", "DEGRADE_TO_TRAP"
    sign = 1 if prev_bias == "BULL" else -1
    aligned = sign * score
    killed = prev_kill is not None and sign * (closed_price - prev_kill) < 0
    if killed or (aligned <= -flip_at and bars_held >= min_hold):
        other = "BEAR" if prev_bias == "BULL" else "BULL"
        return (other if aligned <= -open_at else "NEUTRAL"), "INVALIDATED_FLIP"
    if aligned >= open_at + 0.15:
        return prev_bias, "UPGRADE_CONVICTION"
    if aligned < 0.15:
        return prev_bias, "DEGRADE_TO_TRAP"
    return prev_bias, "HOLD_THESIS"
